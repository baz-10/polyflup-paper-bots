"""Honest results: evidence-only, after commission, against the final pre-match price."""
from __future__ import annotations

import random
from statistics import mean

from .bot import profit
from .model import ev


def lower_bound(values: list[float], seed: int = 1, n: int = 2000) -> float | None:
    """One-sided 97.5% bootstrap lower bound of the mean."""
    if len(values) < 2:
        return None
    rng = random.Random(seed)
    means = sorted(mean(rng.choices(values, k=len(values))) for _ in range(n))
    return means[int(0.025 * n)]


def build(db, cfg: dict, cid: str) -> dict:
    rows = db.execute("SELECT * FROM orders WHERE config_id=? AND state<>'PENDING'", (cid,)).fetchall()
    good = [r for r in rows if r["evidence"]]
    done = [r for r in good if r["state"] == "SETTLED"]
    bets = [r for r in done if r["matched"] > 0]
    staked = sum(r["matched"] for r in bets)
    pnl = sum(r["pnl"] for r in bets)
    clv = [ev(r["close_prob"], r["limit_price"], r["commission"]) for r in bets if r["close_prob"] is not None]
    asked = sum(r["requested"] for r in good)
    # What an easy-going paper bot would have claimed: every bet fully matched.
    naive = sum(profit(r["requested"], r["limit_price"], r["commission"], r["outcome"] == "WIN") for r in done)
    naive_staked = sum(r["requested"] for r in done)
    g = cfg["gate"]
    low = lower_bound(clv)
    fill_rate = sum(r["matched"] for r in good) / asked if asked else None
    checks = {
        "enough_settled_bets": len(bets) >= g["min_settled_bets"],
        "profit_after_commission": pnl > 0,
        "beats_final_price_after_commission": low is not None and low > 0,
        "fill_rate_ok": fill_rate is not None and fill_rate >= g["min_fill_rate"],
        "final_price_recorded_often_enough": bool(bets) and len(clv) / len(bets) >= g["min_closing_coverage"],
        "nothing_needs_review": not any(r["state"] == "REVIEW" for r in good),
    }
    if not checks["enough_settled_bets"]:
        verdict = "NOT ENOUGH EVIDENCE"
    else:
        verdict = "PASS: compare tiny real bets next" if all(checks.values()) else "FAIL: do not use real money"
    return {
        "verdict": verdict, "config_id": cid, "checks": checks,
        "orders": len(rows), "ignored_not_live_data": len(rows) - len(good),
        "settled_bets": len(bets), "staked": round(staked, 2), "pnl_after_commission": round(pnl, 2),
        "roi": pnl / staked if staked else None,
        "roi_lower_bound": lower_bound([r["pnl"] / r["matched"] for r in bets]),
        "fill_rate": fill_rate,
        "edge_vs_final_price": mean(clv) if clv else None, "edge_vs_final_price_lower_bound": low,
        "needs_review": [r["ref"] for r in rows if r["state"] == "REVIEW"],
        "naive_roi_if_every_bet_filled": naive / naive_staked if naive_staked else None,
    }


def text(r: dict) -> str:
    def pct(x):
        return "n/a" if x is None else f"{x:+.2%}"

    lines = [
        f"Verdict: {r['verdict']}",
        f"Settled bets that count: {r['settled_bets']} (ignored, not live data: {r['ignored_not_live_data']})",
        f"Profit after commission: ${r['pnl_after_commission']:.2f} on ${r['staked']:.2f} staked, "
        f"return {pct(r['roi'])} (cautious estimate {pct(r['roi_lower_bound'])})",
        f"Edge against final price, after commission: {pct(r['edge_vs_final_price'])} "
        f"(cautious estimate {pct(r['edge_vs_final_price_lower_bound'])})",
        f"Share of stake matched: {pct(r['fill_rate'])}",
        f"Return an easy paper bot would have claimed: {pct(r['naive_roi_if_every_bet_filled'])}",
    ]
    lines += [f"  [{'x' if ok else ' '}] {name.replace('_', ' ')}" for name, ok in r["checks"].items()]
    lines += [f"  needs review: {ref}" for ref in r["needs_review"]]
    return "\n".join(lines)
