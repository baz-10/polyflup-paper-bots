#!/usr/bin/env python3
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
SRC_DB = BASE / "paper_trades.db"
DST_DB = BASE / "betfair_paper_trades.db"

COMMISSION = 0.05
SLIPPAGE_BPS = 20.0


def _adj_pnl(raw_pnl: float, stake: float) -> float:
    pnl = raw_pnl * (1.0 - COMMISSION) if raw_pnl > 0 else raw_pnl
    slip = stake * (SLIPPAGE_BPS / 10000.0) * 2.0
    return pnl - slip


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS betfair_paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_trade_id INTEGER NOT NULL UNIQUE,
            source_profile TEXT NOT NULL,
            symbol TEXT,
            market_slug TEXT,
            source_status TEXT,
            source_resolved_at TEXT,
            stake REAL NOT NULL,
            raw_pnl REAL NOT NULL,
            adjusted_pnl REAL NOT NULL,
            commission_rate REAL NOT NULL,
            slippage_bps REAL NOT NULL,
            ingested_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS stream_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )


def get_last_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM stream_state WHERE key='last_source_trade_id'").fetchone()
    return int(row[0]) if row else 0


def set_last_id(conn: sqlite3.Connection, trade_id: int) -> None:
    conn.execute(
        "INSERT INTO stream_state(key,value) VALUES('last_source_trade_id', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(trade_id),),
    )


def fetch_new_source_rows(last_id: int) -> list[sqlite3.Row]:
    with sqlite3.connect(SRC_DB) as src:
        src.row_factory = sqlite3.Row
        cur = src.execute(
            """
            SELECT id, profile, symbol, market_slug, status, resolved_at,
                   COALESCE(trade_size, 5.0) as trade_size,
                   COALESCE(resolved_pnl, 0.0) as resolved_pnl
            FROM arb_trades
            WHERE status='DRY_RUN'
              AND dry_run=1
              AND resolved=1
              AND id > ?
            ORDER BY id ASC
            """,
            (last_id,),
        )
        return cur.fetchall()


def run() -> dict:
    with sqlite3.connect(DST_DB) as dst:
        ensure_schema(dst)
        last_id = get_last_id(dst)
        rows = fetch_new_source_rows(last_id)
        inserted = 0
        max_id = last_id

        for r in rows:
            stake = float(r["trade_size"] or 5.0)
            raw = float(r["resolved_pnl"] or 0.0)
            adj = _adj_pnl(raw, stake)

            dst.execute(
                """
                INSERT OR IGNORE INTO betfair_paper_trades (
                    source_trade_id, source_profile, symbol, market_slug,
                    source_status, source_resolved_at,
                    stake, raw_pnl, adjusted_pnl,
                    commission_rate, slippage_bps, ingested_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(r["id"]),
                    r["profile"],
                    r["symbol"],
                    r["market_slug"],
                    r["status"],
                    r["resolved_at"],
                    stake,
                    raw,
                    adj,
                    COMMISSION,
                    SLIPPAGE_BPS,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            if dst.total_changes > inserted:
                inserted += 1
            max_id = max(max_id, int(r["id"]))

        if max_id != last_id:
            set_last_id(dst, max_id)
        dst.commit()

        totals = dst.execute(
            "SELECT source_profile, COUNT(*), ROUND(SUM(adjusted_pnl),4) FROM betfair_paper_trades GROUP BY source_profile"
        ).fetchall()

    return {
        "inserted": inserted,
        "last_source_trade_id": max_id,
        "totals": [{"profile": t[0], "trades": t[1], "adjusted_pnl": t[2]} for t in totals],
    }


if __name__ == "__main__":
    import json

    print(json.dumps(run(), indent=2))
