"""Test slow share-market strategies against simply holding, for a small Australian account.

    python -m share_test download
    python -m share_test run

The rules were fixed before any result was seen, and use standard published settings (10-month average,
12-month momentum), not tuned ones. Prices are monthly total returns in Australian dollars.
"""
from __future__ import annotations

import csv
import io
import json
import random
import re
import sys
import urllib.request
import zipfile
from math import log, sqrt
from pathlib import Path
from statistics import mean, stdev

DATA = Path(__file__).resolve().parent.parent / "data" / "shares"
FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
SOURCES = {
    "us.zip": FRENCH + "F-F_Research_Data_Factors_CSV.zip",
    "countries.zip": FRENCH + "F-F_International_Countries.zip",
    "au_bills.csv": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=IR3TBB01AUM156N",
}
SPLIT = "200101"      # results must hold both before and from this month
SPREAD = 0.001        # buying or selling costs this much on top of brokerage
BROKERAGE = 3.0       # dollars a trade
TAX = 0.32            # 30% bracket plus Medicare levy, with no discount for holding longer
ASSETS = ("AU", "US", "CASH")


def download() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    for name, url in SOURCES.items():
        with urllib.request.urlopen(url, timeout=60) as r:
            (DATA / name).write_bytes(r.read())


# --- reading the files ---

def parse_us(text: str) -> dict[str, float]:
    """Monthly US market return: (market - bills) + bills, in percent in the file."""
    out = {}
    for line in text.splitlines():
        p = [x.strip() for x in line.split(",")]
        if re.fullmatch(r"\d{6}", p[0]) and len(p) >= 5:
            out[p[0]] = (float(p[1]) + float(p[4])) / 100
        elif out:
            break  # annual figures follow
    return out


def parse_country(text: str) -> tuple[dict[str, float], dict[str, float]]:
    """Monthly value-weighted market return in US dollars and in local currency."""
    found: dict[str, dict[str, float]] = {"dollar": {}, "local": {}}
    section = None
    for line in text.splitlines():
        low = line.lower()
        if "returns" in low or "firms" in low and not re.match(r"\s*\d", line):
            kind = "dollar" if "dollar" in low else "local" if "local" in low else None
            ok = kind and "value" in low and "equal" not in low and not found[kind]
            section = kind if ok else None
            continue
        p = line.replace(",", " ").split()
        if section and len(p) >= 2 and re.fullmatch(r"\d{6}", p[0]):
            v = float(p[1])
            if v > -99:
                found[section][p[0]] = v / 100
    return found["dollar"], found["local"]


def parse_bills(text: str) -> dict[str, float]:
    """Monthly return on 90-day bank bills, from a yearly percentage."""
    out = {}
    for r in list(csv.reader(io.StringIO(text)))[1:]:
        if len(r) == 2 and re.match(r"\d{4}-\d\d", r[0]) and r[1] not in ("", "."):
            out[r[0][:4] + r[0][5:7]] = float(r[1]) / 1200
    return out


def load() -> tuple[list[str], dict[str, list[float]]]:
    with zipfile.ZipFile(DATA / "us.zip") as z:
        us = parse_us(z.read(z.namelist()[0]).decode("latin-1"))
    with zipfile.ZipFile(DATA / "countries.zip") as z:
        name = next(n for n in z.namelist() if re.search(r"austrl", n, re.I))
        dollar, local = parse_country(z.read(name).decode("latin-1"))
    bills = parse_bills((DATA / "au_bills.csv").read_text())
    months = sorted(set(us) & set(dollar) & set(local) & set(bills))
    if not months:
        raise SystemExit("the files have no months in common")
    y, m = int(months[0][:4]), int(months[0][4:])
    for got in months:
        if got != f"{y}{m:02d}":
            raise SystemExit(f"gap in the data at {y}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    # Australian return in A$ divided by the same return in US$ gives the currency move.
    return months, {
        "AU": [local[t] for t in months],
        "US": [(1 + us[t]) * (1 + local[t]) / (1 + dollar[t]) - 1 for t in months],
        "CASH": [bills[t] for t in months],
    }


# --- strategies: past returns in, target weights out ---

def grow(xs: list[float]) -> float:
    g = 1.0
    for x in xs:
        g *= 1 + x
    return g


def above_average(xs: list[float]) -> bool:
    level, levels = 1.0, []
    for x in xs[-10:]:
        level *= 1 + x
        levels.append(level)
    return levels[-1] > mean(levels)


def half(h, n):
    return {"AU": .5, "US": .5} if n % 12 == 0 else None  # None = leave it alone


def hold(asset):
    return lambda h, n: {asset: 1.0} if n == 0 else None


def trend(asset):
    return lambda h, n: {asset if above_average(h[asset]) else "CASH": 1.0}


def strongest(h, n):
    return {max(("AU", "US"), key=lambda a: grow(h[a][-12:])): 1.0}


def dual(h, n):
    best = max(("AU", "US"), key=lambda a: grow(h[a][-12:]))
    return {best if grow(h[best][-12:]) > grow(h["CASH"][-12:]) else "CASH": 1.0}


def both_trend(h, n):
    w = {a: .5 for a in ("AU", "US") if above_average(h[a])}
    return {**w, "CASH": 1 - sum(w.values())}


def calm(h, n):
    risk = stdev([(a + b) / 2 for a, b in zip(h["AU"][-12:], h["US"][-12:])]) * sqrt(12)
    s = min(1.0, .10 / risk) if risk else 1.0
    return {"AU": s / 2, "US": s / 2, "CASH": 1 - s}


STRATEGIES = {
    "Australian shares, only while trending up": (trend("AU"), "hold Australian shares"),
    "US shares, only while trending up": (trend("US"), "hold US shares"),
    "whichever market was stronger last year": (strongest, "hold half and half"),
    "stronger market, or cash if both weak": (dual, "hold half and half"),
    "half and half, each only while trending up": (both_trend, "hold half and half"),
    "half and half, less when markets are rough": (calm, "hold half and half"),
}
HOLD = {"hold Australian shares": hold("AU"), "hold US shares": hold("US"), "hold half and half": half}
WARMUP = 12


def simulate(rule, returns: dict, start_money: float) -> tuple[list[float], float, int]:
    """Return (monthly returns after costs, final money after also paying tax, trades).

    Cash is a savings account, so moving it costs nothing. Trades under $20 are not worth doing.
    """
    n_months = len(returns["AU"])

    def go(tax: bool):
        value = {a: 0.0 for a in ASSETS}
        cost = {a: 0.0 for a in ASSETS}
        value["CASH"] = start_money
        losses, trades, out = 0.0, 0, []

        def sell(asset, amount):
            nonlocal losses, trades
            share = amount / value[asset]
            gain = amount - cost[asset] * share
            value[asset] -= amount
            cost[asset] *= 1 - share
            got = amount * (1 - SPREAD) - BROKERAGE
            trades += 1
            if tax:
                taxable = gain - losses
                losses = max(0.0, -taxable)
                got -= max(0.0, taxable) * TAX
            value["CASH"] += got

        for i in range(WARMUP, n_months):
            before = sum(value.values())
            target = rule({a: returns[a][:i] for a in ASSETS}, i - WARMUP)
            if target is not None:
                total = before
                for a in ("AU", "US"):
                    extra = value[a] - total * target.get(a, 0)
                    if extra > 20 or (value[a] > 0 and target.get(a, 0) == 0):
                        sell(a, min(extra, value[a]))
                for a in ("AU", "US"):
                    want = min(total * target.get(a, 0) - value[a], value["CASH"])
                    if want > 20:
                        value["CASH"] -= want
                        bought = (want - BROKERAGE) * (1 - SPREAD)
                        value[a] += bought
                        cost[a] += want
                        trades += 1
            for a in ASSETS:
                value[a] *= 1 + returns[a][i]
            out.append(sum(value.values()) / before - 1)
        for a in ("AU", "US"):
            if value[a] > 0:
                sell(a, value[a])
        return out, sum(value.values()), trades

    before_tax, _, trades = go(False)
    return before_tax, go(True)[1], trades


# --- judging ---

def stats(r: list[float], cash: list[float]) -> dict:
    level = peak = 1.0
    worst = 0.0
    for x in r:
        level *= 1 + x
        peak = max(peak, level)
        worst = min(worst, level / peak - 1)
    extra = [a - b for a, b in zip(r, cash)]
    return {"yearly_return": round(level ** (12 / len(r)) - 1, 4), "worst_fall": round(worst, 4),
            "return_per_risk": round(mean(extra) / stdev(extra) * sqrt(12), 2) if stdev(extra) else None}


def cautious_gap(a: list[float], b: list[float], confidence: float, n=5000, block=12, seed=1, per_year=12) -> float:
    """Low-side estimate of yearly outperformance, resampling whole years to keep trends intact."""
    d = [log(1 + x) - log(1 + y) for x, y in zip(a, b)]
    rng, size = random.Random(seed), len(d)
    sums = [sum(d[i:i + block]) if i + block <= size else sum(d[i:]) + sum(d[:i + block - size]) for i in range(size)]
    k = size // block
    means = sorted(sum(rng.choice(sums) for _ in range(k)) / (k * block) for _ in range(n))
    return means[int((1 - confidence) * n)] * per_year


def run(months, returns, money: float) -> dict:
    live = months[WARMUP:]
    cut = next((i for i, m in enumerate(live) if m >= SPLIT), len(live) // 2)
    cash = returns["CASH"][WARMUP:]
    parts = {"all": slice(None), "early": slice(0, cut), "late": slice(cut, None)}
    done = {}
    for name, rule in {**HOLD, **{k: v[0] for k, v in STRATEGIES.items()}}.items():
        r, after_tax, trades = simulate(rule, returns, money)
        done[name] = {"r": r, "after_tax_yearly": round((after_tax / money) ** (12 / len(r)) - 1, 4),
                      "trades_per_year": round(trades / len(r) * 12, 1),
                      **{p: stats(r[s], cash[s]) for p, s in parts.items()}}
    beats, safer = [], []
    for name, (_, bench) in STRATEGIES.items():
        a, b = done[name], done[bench]
        a["compared_with"] = bench
        a["cautious_yearly_gain_over_holding"] = round(cautious_gap(a["r"], b["r"], 1 - .05 / len(STRATEGIES)), 4)
        if (a["cautious_yearly_gain_over_holding"] > 0 and a["after_tax_yearly"] > b["after_tax_yearly"]
                and all(a[p]["yearly_return"] > b[p]["yearly_return"] for p in ("early", "late"))):
            beats.append(name)
        if all(a[p]["worst_fall"] > b[p]["worst_fall"] * 2 / 3
               and a[p]["yearly_return"] > b[p]["yearly_return"] - .01 for p in ("early", "late")):
            safer.append(name)
    years = {}
    for name in HOLD:
        by = {}
        for m, x in zip(live, done[name]["r"]):
            by.setdefault(m[:4], []).append(x)
        full = [grow(v) - 1 for v in by.values() if len(v) == 12]
        if full:
            years[name] = {"years": len(full), "losing_years": sum(y < 0 for y in full),
                           "worst_year": round(min(full), 4), "middle_year": round(sorted(full)[len(full) // 2], 4)}
    for d in done.values():
        del d["r"]
    return {"starting_money": money, "beats_holding": beats, "smaller_falls_for_similar_return": safer,
            "from": live[0], "to": live[-1], "calendar_years": years, "results": done}


def main() -> None:
    if sys.argv[1:] == ["download"]:
        download()
    elif sys.argv[1:] == ["run"]:
        months, returns = load()
        check = {a: {"months": len(v), "yearly": round(grow(v) ** (12 / len(v)) - 1, 4),
                     "best_month": max(v), "worst_month": min(v)} for a, v in returns.items()}
        print(json.dumps({"data": {"from": months[0], "to": months[-1], **check},
                          "runs": [run(months, returns, m) for m in (1000, 10000)]}, indent=2))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
