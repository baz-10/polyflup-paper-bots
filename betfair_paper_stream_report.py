#!/usr/bin/env python3
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "betfair_paper_trades.db"
OUT = BASE / "reports" / "betfair_stream_latest.json"


def run() -> dict:
    now = datetime.now(timezone.utc)
    window_start = (now - timedelta(minutes=10)).isoformat()

    with sqlite3.connect(DB) as conn:
        all_rows = conn.execute(
            "SELECT source_profile, COUNT(*), ROUND(SUM(adjusted_pnl),4), "
            "ROUND(SUM(raw_pnl),4) FROM betfair_paper_trades GROUP BY source_profile"
        ).fetchall()
        win_rows = conn.execute(
            "SELECT source_profile, COUNT(*), ROUND(SUM(adjusted_pnl),4), "
            "ROUND(SUM(raw_pnl),4) "
            "FROM betfair_paper_trades WHERE ingested_at_utc >= ? GROUP BY source_profile",
            (window_start,),
        ).fetchall()

    return {
        "as_of_utc": now.isoformat(),
        "window_minutes": 10,
        "window": [
            {"profile": r[0], "trades": r[1], "adjusted_pnl": r[2] or 0.0, "raw_pnl": r[3] or 0.0}
            for r in win_rows
        ],
        "cumulative": [
            {"profile": r[0], "trades": r[1], "adjusted_pnl": r[2] or 0.0, "raw_pnl": r[3] or 0.0}
            for r in all_rows
        ],
        "note": "Standalone Betfair paper stream fed from resolved PolyMarket DRY_RUN trades with Betfair friction assumptions.",
    }


if __name__ == "__main__":
    payload = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    print(f"Saved: {OUT}")
