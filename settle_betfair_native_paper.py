#!/usr/bin/env python3
"""Settle Betfair-native paper trades using live Betfair market outcomes."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import betfairlightweight

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / ".env"
DB_FILE = BASE / "betfair_native_paper.db"
REPORT_FILE = BASE / "reports" / "betfair_native_settlement_latest.json"
COMMISSION = 0.05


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
    conn.execute(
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
        )
        """
    )

    cols = {r[1] for r in conn.execute("PRAGMA table_info(native_paper_trades)").fetchall()}
    if "settled_utc" not in cols:
        conn.execute("ALTER TABLE native_paper_trades ADD COLUMN settled_utc TEXT")
    if "outcome" not in cols:
        conn.execute("ALTER TABLE native_paper_trades ADD COLUMN outcome TEXT")
    if "pnl" not in cols:
        conn.execute("ALTER TABLE native_paper_trades ADD COLUMN pnl REAL")


def _chunked(items: list[str], n: int) -> list[list[str]]:
    return [items[i : i + n] for i in range(0, len(items), n)]


def _trade_pnl(side: str, price: float, size: float, won: bool) -> float:
    side = side.upper()
    if side != "BACK":
        return 0.0
    if won:
        gross_win = (price - 1.0) * size
        return gross_win * (1.0 - COMMISSION)
    return -size


def run_once(limit_markets: int | None = None) -> dict:
    _load_env_file(ENV_FILE)

    username = os.getenv("BETFAIR_USERNAME")
    password = os.getenv("BETFAIR_PASSWORD")
    app_key = os.getenv("BETFAIR_APP_KEY_DELAY") or os.getenv("BETFAIR_APP_KEY_LIVE")
    if not (username and password and app_key):
        raise RuntimeError("Missing Betfair credentials/app key in env")

    with sqlite3.connect(DB_FILE) as conn:
        _ensure_db(conn)

        open_rows = conn.execute(
            """
            SELECT id, market_id, selection_id, side, price, size
            FROM native_paper_trades
            WHERE status='OPEN'
            ORDER BY ts_utc ASC
            """
        ).fetchall()

        if not open_rows:
            payload = {
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
                "open_before": 0,
                "markets_checked": 0,
                "markets_closed": 0,
                "trades_settled": 0,
                "pnl_settled_now": 0.0,
                "cumulative_settled": 0,
                "cumulative_pnl": 0.0,
            }
            REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
            REPORT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return payload

        market_ids = sorted({r[1] for r in open_rows})
        if limit_markets and limit_markets > 0:
            market_ids = market_ids[:limit_markets]

        client = betfairlightweight.APIClient(username=username, password=password, app_key=app_key)
        client.login_interactive()

        by_market: dict[str, list[tuple]] = {}
        for row in open_rows:
            by_market.setdefault(row[1], []).append(row)

        markets_checked = 0
        markets_closed = 0
        trades_settled = 0
        pnl_settled_now = 0.0
        now = datetime.now(timezone.utc).isoformat()

        for chunk in _chunked(market_ids, 40):
            books = client.betting.list_market_book(market_ids=chunk)
            for b in books:
                markets_checked += 1
                if str(getattr(b, "status", "")) != "CLOSED":
                    continue

                runner_status = {int(r.selection_id): str(getattr(r, "status", "")) for r in (b.runners or [])}
                if not runner_status:
                    continue

                markets_closed += 1
                for trade in by_market.get(b.market_id, []):
                    trade_id, _market_id, selection_id, side, price, size = trade
                    sel_status = runner_status.get(int(selection_id), "")
                    won = sel_status == "WINNER"
                    lost = sel_status == "LOSER"
                    if not (won or lost):
                        continue

                    pnl = _trade_pnl(str(side), float(price), float(size), won)
                    outcome = "WIN" if won else "LOSS"

                    cur = conn.execute(
                        """
                        UPDATE native_paper_trades
                        SET status='SETTLED', settled_utc=?, outcome=?, pnl=?
                        WHERE id=? AND status='OPEN'
                        """,
                        (now, outcome, pnl, int(trade_id)),
                    )
                    if cur.rowcount:
                        trades_settled += 1
                        pnl_settled_now += pnl

        conn.commit()

        cumulative = conn.execute(
            """
            SELECT
              SUM(CASE WHEN status='SETTLED' THEN 1 ELSE 0 END) as settled_count,
              COALESCE(SUM(CASE WHEN status='SETTLED' THEN pnl ELSE 0 END),0) as settled_pnl,
              SUM(CASE WHEN status='OPEN' THEN 1 ELSE 0 END) as open_count
            FROM native_paper_trades
            """
        ).fetchone()

    payload = {
        "as_of_utc": now,
        "open_before": len(open_rows),
        "markets_checked": markets_checked,
        "markets_closed": markets_closed,
        "trades_settled": trades_settled,
        "pnl_settled_now": round(float(pnl_settled_now), 4),
        "cumulative_settled": int(cumulative[0] or 0),
        "cumulative_pnl": round(float(cumulative[1] or 0.0), 4),
        "open_after": int(cumulative[2] or 0),
    }

    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit-markets", type=int, default=0, help="Optional cap for market IDs checked")
    args = ap.parse_args()

    out = run_once(limit_markets=args.limit_markets or None)
    print(json.dumps(out, indent=2))
