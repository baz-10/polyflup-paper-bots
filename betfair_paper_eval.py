#!/usr/bin/env python3
"""Betfair-style paper evaluation on existing Polyflup DRY_RUN resolved trades.

No Betfair API required: this applies configurable commission/slippage assumptions
on already-settled paper trades to approximate transfer performance.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean


@dataclass
class EvalConfig:
    commission_rate: float = 0.05
    slippage_bps: float = 20.0
    round_turn: bool = True


@dataclass
class ProfileStats:
    trades: int
    wins: int
    losses: int
    win_rate: float
    raw_pnl: float
    adjusted_pnl: float
    avg_raw_per_trade: float
    avg_adjusted_per_trade: float
    pnl_delta: float


def _fetch_rows(conn: sqlite3.Connection, profile: str) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        """
        SELECT id, profile, trade_size, resolved_pnl
        FROM arb_trades
        WHERE status = 'DRY_RUN'
          AND dry_run = 1
          AND resolved = 1
          AND profile = ?
        ORDER BY id ASC
        """,
        (profile,),
    )
    return cur.fetchall()


def _adjust_trade_pnl(raw_pnl: float, stake: float, cfg: EvalConfig) -> float:
    pnl = raw_pnl
    if raw_pnl > 0:
        pnl = raw_pnl * (1.0 - cfg.commission_rate)

    turns = 2.0 if cfg.round_turn else 1.0
    slip_cost = stake * (cfg.slippage_bps / 10_000.0) * turns
    pnl -= slip_cost
    return pnl


def _stats(rows: list[sqlite3.Row], cfg: EvalConfig) -> ProfileStats:
    raw = [float(r["resolved_pnl"] or 0.0) for r in rows]
    stakes = [float(r["trade_size"] or 5.0) for r in rows]
    adj = [_adjust_trade_pnl(p, s, cfg) for p, s in zip(raw, stakes)]

    wins = sum(1 for p in raw if p > 0)
    losses = sum(1 for p in raw if p <= 0)
    trades = len(raw)

    raw_total = sum(raw)
    adj_total = sum(adj)

    return ProfileStats(
        trades=trades,
        wins=wins,
        losses=losses,
        win_rate=(wins / trades * 100.0) if trades else 0.0,
        raw_pnl=raw_total,
        adjusted_pnl=adj_total,
        avg_raw_per_trade=(mean(raw) if raw else 0.0),
        avg_adjusted_per_trade=(mean(adj) if adj else 0.0),
        pnl_delta=adj_total - raw_total,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="paper_trades.db")
    parser.add_argument("--commission", type=float, default=0.05)
    parser.add_argument("--slippage-bps", type=float, default=20.0)
    parser.add_argument("--out", default="reports/betfair_paper_baseline.json")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = Path(__file__).resolve().parent / db_path

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = Path(__file__).resolve().parent / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cfg = EvalConfig(commission_rate=args.commission, slippage_bps=args.slippage_bps)

    with sqlite3.connect(db_path) as conn:
        profiles = {}
        for profile in ("A", "B"):
            rows = _fetch_rows(conn, profile)
            profiles[profile] = asdict(_stats(rows, cfg))

    payload = {
        "dataset_scope": "polymarket_dry_run_resolved_from_arb_trades",
        "note": "Betfair-style friction overlay report only. Does not modify PolyMarket strategy logic.",
        "config": asdict(cfg),
        "profiles": profiles,
    }

    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    print(f"\nSaved: {out_path}")


if __name__ == "__main__":
    main()
