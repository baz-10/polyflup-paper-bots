#!/usr/bin/env python3
"""Report open native Betfair paper positions by expected close window and strategy type."""

from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import betfairlightweight

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / ".env"
DB_FILE = BASE / "betfair_native_paper.db"
OUT_JSON = BASE / "reports" / "betfair_native_open_positions_latest.json"


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def _chunked(items: list[str], n: int) -> list[list[str]]:
    return [items[i : i + n] for i in range(0, len(items), n)]


def _bucket(delta_hours: float | None) -> str:
    if delta_hours is None:
        return "unknown"
    if delta_hours < 0:
        return "started_or_overdue"
    if delta_hours <= 2:
        return "starts_in_0_2h"
    if delta_hours <= 8:
        return "starts_in_2_8h"
    if delta_hours <= 24:
        return "starts_in_8_24h"
    return "starts_in_24h_plus"


def run() -> dict:
    with sqlite3.connect(DB_FILE) as conn:
        rows = conn.execute(
            """
            SELECT id, market_id, market_name, selection_name, side, price, size, ts_utc, note
            FROM native_paper_trades
            WHERE status='OPEN'
            ORDER BY ts_utc ASC
            """
        ).fetchall()

    now = datetime.now(timezone.utc)

    strategy_counter = Counter()
    for r in rows:
        note = (r[8] or "").lower()
        strategy_counter["arb" if "native_betfair_arb" in note else "directional"] += 1

    market_ids = sorted({r[1] for r in rows})
    market_start = {}

    if market_ids:
        _load_env_file(ENV_FILE)
        username = os.getenv("BETFAIR_USERNAME")
        password = os.getenv("BETFAIR_PASSWORD")
        app_key = os.getenv("BETFAIR_APP_KEY_DELAY") or os.getenv("BETFAIR_APP_KEY_LIVE")
        if username and password and app_key:
            client = betfairlightweight.APIClient(username=username, password=password, app_key=app_key)
            client.login_interactive()
            for chunk in _chunked(market_ids, 50):
                filt = betfairlightweight.filters.market_filter(market_ids=chunk)
                cats = client.betting.list_market_catalogue(
                    filter=filt,
                    max_results=len(chunk),
                    market_projection=["MARKET_START_TIME", "EVENT", "RUNNER_DESCRIPTION"],
                )
                for c in cats:
                    mst = getattr(c, "market_start_time", None)
                    if mst is not None:
                        dt = mst if isinstance(mst, datetime) else datetime.fromisoformat(str(mst).replace("Z", "+00:00"))
                        market_start[c.market_id] = dt.astimezone(timezone.utc)

    bucket_counter = Counter()
    by_market = defaultdict(lambda: {"trades": 0, "notional": 0.0, "arb": 0, "directional": 0, "market_name": "", "market_start_utc": None, "bucket": "unknown"})

    for r in rows:
        _id, market_id, market_name, _sel, _side, _price, size, _ts, note = r
        strat = "arb" if "native_betfair_arb" in (note or "").lower() else "directional"
        ms = market_start.get(market_id)
        dh = ((ms - now).total_seconds() / 3600.0) if ms else None
        b = _bucket(dh)
        bucket_counter[b] += 1

        m = by_market[market_id]
        m["trades"] += 1
        m["notional"] += float(size or 0.0)
        m[strat] += 1
        m["market_name"] = market_name or m["market_name"]
        m["market_start_utc"] = ms.isoformat() if ms else None
        m["bucket"] = b

    top_markets = sorted(
        [
            {
                "market_id": k,
                "market_name": v["market_name"],
                "market_start_utc": v["market_start_utc"],
                "bucket": v["bucket"],
                "trades": v["trades"],
                "notional": round(v["notional"], 2),
                "arb": v["arb"],
                "directional": v["directional"],
            }
            for k, v in by_market.items()
        ],
        key=lambda x: x["trades"],
        reverse=True,
    )[:20]

    payload = {
        "as_of_utc": now.isoformat(),
        "open_trades": len(rows),
        "open_notional": round(sum(float(r[6] or 0.0) for r in rows), 2),
        "strategy_mix": {
            "arb": int(strategy_counter.get("arb", 0)),
            "directional": int(strategy_counter.get("directional", 0)),
        },
        "expected_close_windows": {
            "started_or_overdue": int(bucket_counter.get("started_or_overdue", 0)),
            "starts_in_0_2h": int(bucket_counter.get("starts_in_0_2h", 0)),
            "starts_in_2_8h": int(bucket_counter.get("starts_in_2_8h", 0)),
            "starts_in_8_24h": int(bucket_counter.get("starts_in_8_24h", 0)),
            "starts_in_24h_plus": int(bucket_counter.get("starts_in_24h_plus", 0)),
            "unknown": int(bucket_counter.get("unknown", 0)),
        },
        "top_open_markets": top_markets,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
