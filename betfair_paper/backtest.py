"""Test the pricing rule on past matches from football-data.co.uk.

This has no order book, so it can rule the idea out but cannot prove it.
"""
from __future__ import annotations

import csv
import urllib.request
from pathlib import Path
from statistics import mean

from .bot import profit
from .model import consensus, ev
from .report import lower_bound

LEAGUES = ["E0", "E1", "D1", "SP1", "I1", "F1"]
BOOKS = ["PS", "B365", "BW", "WH", "BV", "CL", "LB", "BMGM", "IW", "VC"]
COMMISSION = 0.06  # Betfair AU sports rate since March 2025


def download(folder: Path, seasons: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for s in seasons:
        for lg in LEAGUES:
            url = f"https://www.football-data.co.uk/mmz4281/{s}/{lg}.csv"
            with urllib.request.urlopen(url, timeout=30) as r:
                (folder / f"{s}_{lg}.csv").write_bytes(r.read())


def trio(row: dict, prefix: str) -> list[float] | None:
    try:
        p = [float(row[prefix + x]) for x in "HDA"]
    except (KeyError, TypeError, ValueError):
        return None
    return p if all(x > 1 for x in p) else None


def run(folder: Path, cfg: dict) -> dict:
    early, late, closing_edge, matches = [], [], [], 0
    for f in sorted(folder.glob("*.csv")):
        with open(f, encoding="utf-8-sig", errors="replace", newline="") as fh:
            for row in csv.DictReader(fh):
                bf, close, res = trio(row, "BFE"), trio(row, "BFEC"), row.get("FTR")
                books = [t for b in BOOKS if (t := trio(row, b))]
                if not bf or not close or res not in ("H", "D", "A") or len(books) < cfg["min_books"]:
                    continue
                matches += 1
                probs = consensus(books)
                options = [(ev(p, o, COMMISSION), i) for i, (p, o) in enumerate(zip(probs, bf))
                           if cfg["min_price"] <= o <= cfg["max_price"]]
                if not options:
                    continue
                edge, i = max(options)
                if not cfg["min_edge"] <= edge <= cfg["max_edge"]:
                    continue
                won = "HDA"[i] == res
                early.append(profit(1, bf[i], COMMISSION, won))
                late.append(profit(1, close[i], COMMISSION, won))
                total = sum(1 / c for c in close)
                closing_edge.append(ev(1 / close[i] / total, bf[i], COMMISSION))
    return {
        "matches": matches, "bets": len(early),
        "roi_at_listed_price": mean(early) if early else None, "roi_lower_bound": lower_bound(early),
        "roi_at_final_price": mean(late) if late else None,
        "edge_vs_final_price": mean(closing_edge) if closing_edge else None,
        "edge_vs_final_price_lower_bound": lower_bound(closing_edge),
        "warning": "No order-book depth, and prices may not be from the same moment. Can disprove, not prove.",
    }
