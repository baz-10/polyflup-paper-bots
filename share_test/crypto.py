"""Test holding Bitcoin or Ether only while the price is rising, against simply holding.

    python -m share_test.crypto download
    python -m share_test.crypto run

Rules were fixed before any result was seen. Prices are in Australian dollars. A signal at one day's
close is traded at the next day's close, so a trade never uses a price from before its signal.
"""
from __future__ import annotations

import csv
import io
import json
import sys
import urllib.request
from bisect import bisect_right
from math import sqrt
from statistics import mean, stdev

from .__main__ import DATA, TAX, cautious_gap

SOURCES = {
    "btc.json": "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc&metrics=PriceUSD&frequency=1d&page_size=10000",
    "eth.json": "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=eth&metrics=PriceUSD&frequency=1d&page_size=10000",
    "audusd.csv": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXUSAL",
}
START = {"btc": "2014-01-01", "eth": "2016-06-01"}  # before this, markets were tiny
SPLIT = "2021-01-01"
COST = 0.005      # each way: exchange fee plus spread. Cash is assumed to earn nothing
WARMUP = 210
RULES = {
    "above 50-day average": lambda p: p[-1] > mean(p[-50:]),
    "above 100-day average": lambda p: p[-1] > mean(p[-100:]),
    "above 200-day average": lambda p: p[-1] > mean(p[-200:]),
    "up over 28 days": lambda p: p[-1] > p[-29],
    "up over 90 days": lambda p: p[-1] > p[-91],
}


def load(coin: str) -> tuple[list[str], list[float]]:
    body = json.loads((DATA / f"{coin}.json").read_text())
    if body.get("next_page_token"):
        raise SystemExit(f"{coin}.json is only the first page")
    usd = {r["time"][:10]: float(r["PriceUSD"]) for r in body["data"] if r.get("PriceUSD")}
    fx = {r[0]: float(r[1]) for r in list(csv.reader(io.StringIO((DATA / "audusd.csv").read_text())))[1:]
          if len(r) == 2 and r[1] not in ("", ".")}
    fx_days, days = sorted(fx), sorted(d for d in usd if d >= START[coin])
    return days, [usd[d] / fx[fx_days[bisect_right(fx_days, d) - 1]] for d in days]


def simulate(prices: list[float], rule, tax: bool) -> tuple[list[float], int]:
    """Daily money, starting at 1. `rule` sees prices up to the day before the trade."""
    cash, coins, paid, losses, trades, out = 1.0, 0.0, 0.0, 0.0, 0, []

    def sell(price):
        nonlocal cash, coins, losses, trades
        got = coins * price * (1 - COST)
        taxable = got - paid - losses
        losses = max(0.0, -taxable)
        cash, coins, trades = got - (max(0.0, taxable) * TAX if tax else 0), 0.0, trades + 1

    for i in range(WARMUP, len(prices)):
        want = rule(prices[:i])
        if want and not coins:
            paid, coins, cash, trades = cash, cash * (1 - COST) / prices[i], 0.0, trades + 1
        elif not want and coins:
            sell(prices[i])
        out.append(cash + coins * prices[i])
    if coins:
        sell(prices[-1])
        out[-1] = cash
    return out, trades


def stats(levels: list[float]) -> dict:
    r = [b / a - 1 for a, b in zip(levels, levels[1:])]
    peak, worst = levels[0], 0.0
    for x in levels:
        peak = max(peak, x)
        worst = min(worst, x / peak - 1)
    return {"yearly_return": round((levels[-1] / levels[0]) ** (365 / len(r)) - 1, 4), "worst_fall": round(worst, 4),
            "return_per_risk": round(mean(r) / stdev(r) * sqrt(365), 2) if stdev(r) else None}


def run(data: dict) -> dict:
    tests, out, beats, safer = len(RULES) * len(data), {}, [], []
    for coin, (days, prices) in data.items():
        live = days[WARMUP:]
        cut = bisect_right(live, SPLIT)
        res = {}
        for name, rule in {"just hold": lambda p: True, **RULES}.items():
            levels, trades = simulate(prices, rule, False)
            taxed, _ = simulate(prices, rule, True)
            res[name] = {"levels": levels, "trades_per_year": round(trades / len(levels) * 365, 1),
                         "after_tax_yearly": round(taxed[-1] ** (365 / len(taxed)) - 1, 4),
                         "all": stats(levels), "early": stats(levels[:cut]), "late": stats(levels[cut:])}
        h = res["just hold"]
        for name in RULES:
            a = res[name]
            ra, rh = ([y / x - 1 for x, y in zip(d["levels"], d["levels"][1:])] for d in (a, h))
            a["cautious_yearly_gain_over_holding"] = round(
                cautious_gap(ra, rh, 1 - .05 / tests, n=2000, block=90, per_year=365), 4)
            if (a["cautious_yearly_gain_over_holding"] > 0 and a["after_tax_yearly"] > h["after_tax_yearly"]
                    and all(a[p]["yearly_return"] > h[p]["yearly_return"] for p in ("early", "late"))):
                beats.append(f"{coin}: {name}")
            if all(a[p]["worst_fall"] > h[p]["worst_fall"] * 2 / 3 and
                   (a[p]["return_per_risk"] or 0) > (h[p]["return_per_risk"] or 0) for p in ("early", "late")):
                safer.append(f"{coin}: {name}")
        for d in res.values():
            del d["levels"]
        out[coin] = {"from": live[0], "to": live[-1], "days": len(live), "first_price": round(prices[0], 2),
                     "last_price": round(prices[-1], 2), "results": res}
    return {"beats_holding": beats, "better_return_for_risk_and_smaller_falls": safer, "coins": out}


def main() -> None:
    if sys.argv[1:] == ["download"]:
        DATA.mkdir(parents=True, exist_ok=True)
        for name, url in SOURCES.items():
            with urllib.request.urlopen(url, timeout=60) as r:
                (DATA / name).write_bytes(r.read())
    elif sys.argv[1:] == ["run"]:
        print(json.dumps(run({c: load(c) for c in START}), indent=2))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
