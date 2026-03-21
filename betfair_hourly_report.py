#!/usr/bin/env python3
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB = Path(__file__).resolve().parent / "paper_trades.db"
OUT_JSON = Path(__file__).resolve().parent / "reports" / "betfair_hourly_latest.json"
OUT_MD = Path(__file__).resolve().parent / "reports" / "betfair_hourly_latest.md"


def fetch(profile: str):
    with sqlite3.connect(DB) as conn:
        cur = conn.execute(
            """
            SELECT trade_size, resolved_pnl
            FROM arb_trades
            WHERE status='DRY_RUN' AND dry_run=1 AND resolved=1 AND profile=?
            """,
            (profile,),
        )
        return cur.fetchall()


def adjusted(rows, commission: float, slippage_bps: float):
    raw = sum(float(r[1] or 0.0) for r in rows)
    wins = sum(1 for r in rows if float(r[1] or 0.0) > 0)
    losses = len(rows) - wins
    adj = 0.0
    for stake, pnl in rows:
        stake = float(stake or 5.0)
        pnl = float(pnl or 0.0)
        if pnl > 0:
            pnl *= 1.0 - commission
        pnl -= stake * (slippage_bps / 10000.0) * 2.0
        adj += pnl
    return {
        "trades": len(rows),
        "wins": wins,
        "losses": losses,
        "win_rate": (wins / len(rows) * 100.0) if rows else 0.0,
        "raw_pnl": raw,
        "adjusted_pnl": adj,
        "delta": adj - raw,
    }


def run_scenario(comm: float, slip: float):
    data = {}
    for p in ("A", "B"):
        data[p] = adjusted(fetch(p), comm, slip)
    return data


def main():
    scenarios = {
        "optimistic": {"commission": 0.02, "slippage_bps": 10.0},
        "baseline": {"commission": 0.05, "slippage_bps": 20.0},
        "conservative": {"commission": 0.08, "slippage_bps": 30.0},
    }
    out = {
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_scope": "polymarket_dry_run_resolved_from_arb_trades",
        "note": "Betfair standalone paper assumptions; source data is PolyMarket DRY_RUN history for transfer testing only.",
        "scenarios": {},
    }
    for name, cfg in scenarios.items():
        out["scenarios"][name] = {
            "config": cfg,
            "profiles": run_scenario(cfg["commission"], cfg["slippage_bps"]),
        }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")

    base = out["scenarios"]["baseline"]
    md = [
        f"# Betfair Hourly Paper Snapshot\n",
        f"As of (UTC): {out['as_of_utc']}\n",
        "Source dataset: PolyMarket DRY_RUN resolved trades (transfer-test input only).\n",
        "## Baseline assumptions\n",
        f"- Commission: {base['config']['commission']*100:.1f}%",
        f"- Slippage: {base['config']['slippage_bps']:.0f} bps round-turn\n",
    ]
    for p in ("A", "B"):
        s = base["profiles"][p]
        md.extend(
            [
                f"### Profile {p}",
                f"- Trades: {s['trades']}",
                f"- Win rate: {s['win_rate']:.2f}% ({s['wins']}W/{s['losses']}L)",
                f"- Raw PnL: {s['raw_pnl']:.4f}",
                f"- Betfair-adjusted PnL: {s['adjusted_pnl']:.4f}",
                f"- Delta: {s['delta']:.4f}\n",
            ]
        )
    OUT_MD.write_text("\n".join(md), encoding="utf-8")
    print(json.dumps(out, indent=2))
    print(f"Saved: {OUT_JSON}")
    print(f"Saved: {OUT_MD}")


if __name__ == "__main__":
    main()
