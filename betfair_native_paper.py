#!/usr/bin/env python3
"""True Betfair-native paper pipeline (read Betfair markets, simulate paper fills).

v2 additions:
- Native Betfair arbitrage scan on MATCH_ODDS (3-way dutching)
- Cooldown to avoid repeat entries on same market
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import betfairlightweight

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / ".env"
DB_FILE = BASE / "betfair_native_paper.db"
REPORT_FILE = BASE / "reports" / "betfair_native_paper_latest.json"

EVENT_TYPE_IDS = {
    "SOCCER": "1",
    "TENNIS": "2",
    "POLITICS": "2378961",
}

COMMISSION = 0.05
COOLDOWN_MINUTES = 60


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def _ensure_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS native_paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts_utc TEXT NOT NULL,
            market_id TEXT NOT NULL,
            market_name TEXT,
            event_type_id TEXT,
            selection_id INTEGER NOT NULL,
            selection_name TEXT,
            side TEXT NOT NULL,
            price REAL NOT NULL,
            size REAL NOT NULL,
            spread REAL,
            total_matched REAL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            note TEXT,
            UNIQUE(market_id, selection_id, side, ts_utc)
        );
        """
    )


def _tick_spread(back: float | None, lay: float | None) -> float | None:
    if not back or not lay or back <= 0:
        return None
    return round((lay - back) / back, 6)


def _cooldown_block(conn: sqlite3.Connection, market_id: str, now: datetime) -> bool:
    cutoff = (now - timedelta(minutes=COOLDOWN_MINUTES)).isoformat()
    row = conn.execute(
        "SELECT 1 FROM native_paper_trades WHERE market_id=? AND ts_utc >= ? LIMIT 1",
        (market_id, cutoff),
    ).fetchone()
    return row is not None


def _runner_name(cat, selection_id: int) -> str:
    for rc in cat.runners or []:
        if rc.selection_id == selection_id:
            return rc.runner_name
    return f"selection_{selection_id}"


def _best_back(runner) -> tuple[float | None, float | None]:
    backs = runner.ex.available_to_back or []
    if not backs:
        return None, None
    p = float(backs[0]["price"] if isinstance(backs[0], dict) else backs[0].price)
    s = float(backs[0]["size"] if isinstance(backs[0], dict) else backs[0].size)
    return p, s


def _best_lay(runner) -> float | None:
    lays = runner.ex.available_to_lay or []
    if not lays:
        return None
    return float(lays[0]["price"] if isinstance(lays[0], dict) else lays[0].price)


def _build_single_leg_entries(book, cat, stake: float, remaining: int) -> list[dict]:
    entries: list[dict] = []
    total_matched = float(book.total_matched or 0.0)
    if total_matched < 1000:
        return entries

    runners = sorted(book.runners or [], key=lambda r: r.last_price_traded or 9999)
    if not runners:
        return entries

    r = runners[0]
    best_back, back_size = _best_back(r)
    if not best_back:
        return entries
    best_lay = _best_lay(r)
    spread = _tick_spread(best_back, best_lay)
    if spread is not None and spread > 0.03:
        return entries
    if (back_size or 0) < 50:
        return entries

    entries.append(
        {
            "market_id": book.market_id,
            "market_name": cat.market_name,
            "event_type_id": str(cat.event_type.id) if cat.event_type else "",
            "selection_id": int(r.selection_id),
            "selection_name": _runner_name(cat, int(r.selection_id)),
            "side": "BACK",
            "price": best_back,
            "size": float(stake),
            "spread": spread,
            "total_matched": total_matched,
            "status": "OPEN",
            "note": "native_betfair_directional_v2",
        }
    )
    return entries[:remaining]


def _build_arb_entries(book, cat, total_stake: float, remaining_legs: int) -> list[dict]:
    """3-way MATCH_ODDS dutching arb when implied probs < 1."""
    entries: list[dict] = []
    if cat.market_name != "Match Odds":
        return entries
    runners = book.runners or []
    if len(runners) != 3:
        return entries

    prices = []
    for r in runners:
        p, s = _best_back(r)
        l = _best_lay(r)
        sp = _tick_spread(p, l)
        if not p or not s or s < 50:
            return entries
        if sp is not None and sp > 0.03:
            return entries
        prices.append((r, p, sp))

    inv_sum = sum(1.0 / p for _, p, _ in prices)
    if inv_sum >= 0.995:  # need margin before fees
        return entries

    k = total_stake / inv_sum
    legs = []
    for r, p, sp in prices:
        stake_i = k / p
        legs.append((r, p, sp, stake_i))

    # net outcome by winner i after commission on winnings
    nets = []
    for i, (_ri, _pi, _si, stake_i) in enumerate(legs):
        gross = k - total_stake
        commission = max(0.0, (k - stake_i) * COMMISSION)
        net = gross - commission
        nets.append(net)
    min_net = min(nets)
    if min_net <= 0:
        return entries

    total_matched = float(book.total_matched or 0.0)
    for r, p, sp, stake_i in legs[:remaining_legs]:
        entries.append(
            {
                "market_id": book.market_id,
                "market_name": cat.market_name,
                "event_type_id": str(cat.event_type.id) if cat.event_type else "",
                "selection_id": int(r.selection_id),
                "selection_name": _runner_name(cat, int(r.selection_id)),
                "side": "BACK",
                "price": p,
                "size": round(float(stake_i), 2),
                "spread": sp,
                "total_matched": total_matched,
                "status": "OPEN",
                "note": f"native_betfair_arb_v2|min_net={min_net:.4f}",
            }
        )

    return entries


def run_once(stake: float = 10.0, max_trades: int = 3) -> dict:
    _load_env_file(ENV_FILE)

    username = os.getenv("BETFAIR_USERNAME")
    password = os.getenv("BETFAIR_PASSWORD")
    app_key = os.getenv("BETFAIR_APP_KEY_DELAY") or os.getenv("BETFAIR_APP_KEY_LIVE")

    if not (username and password and app_key):
        raise RuntimeError("Missing Betfair credentials/app key in env")

    client = betfairlightweight.APIClient(username=username, password=password, app_key=app_key)
    client.login_interactive()

    market_filter = betfairlightweight.filters.market_filter(
        event_type_ids=list(EVENT_TYPE_IDS.values()),
        market_type_codes=["MATCH_ODDS", "OVER_UNDER_25", "SET_BETTING", "WINNER"],
        market_start_time={
            "from": datetime.now(timezone.utc).isoformat(),
            "to": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        },
    )

    catalogue = client.betting.list_market_catalogue(
        filter=market_filter,
        max_results=100,
        market_projection=["RUNNER_DESCRIPTION", "EVENT", "MARKET_START_TIME"],
    )

    market_ids = [m.market_id for m in catalogue]
    books = []
    if market_ids:
        pp = betfairlightweight.filters.price_projection(price_data=["EX_BEST_OFFERS"])
        chunk_size = 20
        for i in range(0, len(market_ids), chunk_size):
            chunk = market_ids[i : i + chunk_size]
            books.extend(client.betting.list_market_book(market_ids=chunk, price_projection=pp))

    cat_by_id = {m.market_id: m for m in catalogue}
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    entries: list[dict] = []
    arb_markets = 0

    with sqlite3.connect(DB_FILE) as conn:
        _ensure_db(conn)

        for book in books:
            if len(entries) >= max_trades:
                break
            cat = cat_by_id.get(book.market_id)
            if not cat:
                continue

            if _cooldown_block(conn, book.market_id, now_dt):
                continue

            remaining = max_trades - len(entries)

            # Try arb first on 3-way match odds
            arb_entries = _build_arb_entries(book, cat, total_stake=stake * 3, remaining_legs=remaining)
            if arb_entries:
                arb_markets += 1
                entries.extend(arb_entries)
                continue

            # Fallback directional entry
            entries.extend(_build_single_leg_entries(book, cat, stake=stake, remaining=remaining))

        inserted = 0
        for e in entries:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO native_paper_trades (
                    ts_utc, market_id, market_name, event_type_id,
                    selection_id, selection_name, side, price, size,
                    spread, total_matched, status, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    e["market_id"],
                    e["market_name"],
                    e["event_type_id"],
                    e["selection_id"],
                    e["selection_name"],
                    e["side"],
                    e["price"],
                    e["size"],
                    e["spread"],
                    e["total_matched"],
                    e["status"],
                    e["note"],
                ),
            )
            if cur.rowcount:
                inserted += 1
        conn.commit()

        totals = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size),0) FROM native_paper_trades WHERE status='OPEN'"
        ).fetchone()

    payload = {
        "as_of_utc": now,
        "discovered_markets": len(catalogue),
        "paper_entries_attempted": len(entries),
        "paper_entries_inserted": inserted,
        "arb_markets_used": arb_markets,
        "open_positions": int(totals[0]),
        "open_notional": float(totals[1]),
        "sample_entries": entries[:3],
    }

    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return payload


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stake", type=float, default=10.0)
    ap.add_argument("--max-trades", type=int, default=3)
    args = ap.parse_args()

    out = run_once(stake=args.stake, max_trades=args.max_trades)
    print(json.dumps(out, indent=2))
