"""Test racing ideas on Betfair's free AU/NZ results files.

The rules were fixed before any result was seen:
- Every choice uses only prices known by the scheduled start, or a "take the starting price only if
  it is at least X" order, which Betfair supports. Bets settle at Betfair's Starting Price (BSP).
- 2020-2025 is used to look for an idea, 2026 to confirm it. An idea must pass both, and each bar is
  raised for the number of ideas tried.
- Nothing is tuned. Changing a rule after seeing results makes 2026 useless as a check.
"""
from __future__ import annotations

import csv
import io
import re
import urllib.parse
import urllib.request
import zipfile
from collections import Counter, defaultdict
from datetime import date
from math import sqrt
from pathlib import Path
from statistics import NormalDist

from .model import ev

LISTING = "https://betfair-datascientists.github.io/data/dataListing"
RACES = re.compile(r"ANZ_(Thoroughbreds|Greyhounds|Harness)_20\d\d", re.I)
RATINGS = re.compile(r"(Kash_Model|Iggy_Model)", re.I)
CONFIRM_FROM = "2026"
MIN_EDGE = 0.05
MIN_BSP_VOLUME = 100   # a $5 bet stays a small part of the pool
WORSE = 0.01           # assume a starting price 1% worse than recorded
FAVOURITE_MAX = 3.0
LONGSHOT = (20.0, 100.0)
NEEDED = {"LOCAL_MEETING_DATE", "STATE_CODE", "WIN_MARKET_ID", "SELECTION_ID", "WIN_RESULT", "WIN_BSP",
          "PLACE_RESULT", "PLACE_BSP", "WIN_BSP_VOLUME", "PLACE_BSP_VOLUME",
          "BEST_AVAIL_BACK_AT_SCHEDULED_OFF", "BEST_AVAIL_LAY_AT_SCHEDULED_OFF"}
IDEAS = [f"{code}: {idea}" for code in ("thoroughbreds", "greyhounds", "harness") for idea in
         ("back short favourites", "lay outsiders", "back underpriced places", "lay overpriced places")]
IDEAS += ["thoroughbreds: published ratings", "greyhounds: published ratings"]


def download(folder: Path) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(LISTING, timeout=30) as r:
        html, base = r.read().decode("utf-8", "replace"), r.url
    links = {urllib.parse.urljoin(base, h) for h in re.findall(r'href="?([^"\s>]+\.(?:csv|zip))', html)}
    got = []
    for url in sorted(links):
        name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
        if not url.startswith("https://betfair-datascientists.github.io/") or not (
                RACES.search(name) or RATINGS.search(name)):
            continue
        with urllib.request.urlopen(url, timeout=120) as r:
            (folder / name).write_bytes(r.read())
        got.append(name)
    return got


def tables(folder: Path, pattern: re.Pattern):
    """Yield (name, open text file) for each matching CSV, inside zips too."""
    for f in sorted(folder.iterdir()):
        if not pattern.search(f.name):
            continue
        if f.suffix == ".zip":
            with zipfile.ZipFile(f) as z:
                for n in sorted(z.namelist()):
                    if n.lower().endswith(".csv") and "__MACOSX" not in n:
                        with z.open(n) as raw:
                            yield f"{f.name}/{n}", io.TextIOWrapper(raw, "utf-8-sig", errors="replace", newline="")
        elif f.suffix == ".csv":
            with open(f, encoding="utf-8-sig", errors="replace", newline="") as fh:
                yield f.name, fh


def num(x) -> float | None:
    try:
        v = float(str(x).replace(",", ""))
    except ValueError:
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def ident(x) -> str:
    s = str(x).strip()
    s = s[2:] if re.fullmatch(r"1\.\d{6,}", s) else s
    return s[:-2] if s.endswith(".0") else s


def race_date(text: str, filename: str) -> str | None:
    """ISO date from 2023-01-31 or Australian 31/01/2023. Must agree with the month in the file name."""
    s = text.strip()
    m = re.match(r"(20\d\d)-(\d\d)-(\d\d)(?!\d)", s)
    if m:
        y, mo, d = m.groups()
    else:
        m = re.match(r"(\d{1,2})/(\d{1,2})/(20\d\d)(?!\d)", s)
        if not m:
            return None
        d, mo, y = m.groups()
    try:
        iso = date(int(y), int(mo), int(d)).isoformat()
    except ValueError:
        return None
    named = re.search(r"_(20\d\d)_(\d\d)\D*$", filename)
    return None if named and iso[:7] != "-".join(named.groups()) else iso


def commission(state: str) -> float:
    """Current Betfair AU rates, used for every year."""
    return 0.10 if state.strip().upper() in ("NSW", "ACT") else 0.08


def lay_ev(prob: float, price: float, rate: float) -> float:
    """Expected profit per $1 at risk when laying."""
    return ((1 - prob) * (1 - rate) - prob * (price - 1)) / (price - 1)


def place_probs(win: list[float], places: int) -> list[float]:
    """Chance of finishing in the places, from win chances.

    Uses the Harville method with the usual published adjustment (0.81 for 2nd, 0.65 for 3rd),
    because favourites run 2nd and 3rd less often than plain Harville says.
    """
    q, r = [p**0.81 for p in win], [p**0.65 for p in win]
    Q, R, n = sum(q), sum(r), len(win)
    out = list(win)
    total, row, col = 0.0, [0.0] * n, [0.0] * n
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            w = win[i] * q[j] / (Q - q[i])
            out[j] += w
            if places == 3:
                s = w / (R - r[i] - r[j])
                total += s
                row[i] += s
                col[j] += s
    if places == 3:
        out = [o + r[k] * (total - row[k] - col[k]) for k, o in enumerate(out)]
    return out


def bet_pnl(side: str, price: float, won: bool) -> float:
    """Profit before commission for $1 at risk."""
    if side == "back":
        return price - 1 if won else -1.0
    return -1.0 if won else 1 / (price - 1)


def race_bets(rows: list[dict], code: str, ratings: dict, skipped: Counter) -> list[tuple]:
    """Return (idea, profit after commission, amount at risk, bets) for one race."""
    rate = commission(rows[0]["STATE_CODE"])
    runners = []
    for r in rows:
        if str(r["WIN_RESULT"]).strip().upper() not in ("WINNER", "LOSER"):
            continue  # scratched
        back, lay = num(r["BEST_AVAIL_BACK_AT_SCHEDULED_OFF"]), num(r["BEST_AVAIL_LAY_AT_SCHEDULED_OFF"])
        if not back or back <= 1 or not lay or lay < back:
            skipped["races with missing or crossed prices"] += 1
            return []
        runners.append((r, back, 0.5 / back + 0.5 / lay))
    total = sum(m for _, _, m in runners)
    if len(runners) < 4 or not 0.9 <= total <= 1.1:
        skipped["races with odd field or market total"] += 1
        return []

    def flag(r, col):
        return str(r[col]).strip().upper() == "WINNER"

    def price(r, market):
        bsp, vol = num(r[f"{market}_BSP"]), num(r[f"{market}_BSP_VOLUME"])
        return bsp if bsp and bsp > 1.02 and vol and vol >= MIN_BSP_VOLUME else None

    bets = defaultdict(list)
    if sum(flag(r, "WIN_RESULT") for r, _, _ in runners) == 1:
        for r, back, _ in runners:
            bsp = price(r, "WIN")
            if not bsp:
                continue
            won, b, l = flag(r, "WIN_RESULT"), bsp * (1 - WORSE), bsp * (1 + WORSE)
            if back <= FAVOURITE_MAX:
                bets["back short favourites"].append(bet_pnl("back", b, won))
            if LONGSHOT[0] <= back <= LONGSHOT[1]:
                bets["lay outsiders"].append(bet_pnl("lay", l, won))
            rated = ratings.get((ident(r["WIN_MARKET_ID"]), ident(r["SELECTION_ID"])))
            if rated and 1 < rated <= 20 and ev(1 / rated, b, rate) >= MIN_EDGE:
                bets["published ratings"].append(bet_pnl("back", b, won))
    else:
        skipped["races with a dead heat or no winner"] += 1
    places = sum(flag(r, "PLACE_RESULT") for r, _, _ in runners)
    if places in (2, 3) and len(runners) > places + 1:
        for (r, _, _), p in zip(runners, place_probs([m / total for _, _, m in runners], places)):
            bsp = price(r, "PLACE")
            if not bsp or not 0.05 <= p <= 0.95:
                continue
            won, b, l = flag(r, "PLACE_RESULT"), bsp * (1 - WORSE), bsp * (1 + WORSE)
            if ev(p, b, rate) >= MIN_EDGE:
                bets["back underpriced places"].append(bet_pnl("back", b, won))
            elif lay_ev(p, l, rate) >= MIN_EDGE:
                bets["lay overpriced places"].append(bet_pnl("lay", l, won))
    out = []
    for idea, pnls in bets.items():
        net = sum(pnls)
        out.append((f"{code}: {idea}", net * (1 - rate) if net > 0 else net, len(pnls), len(pnls)))
    return out


def load_ratings(folder: Path, skipped: Counter) -> dict:
    out = {}
    for name, fh in tables(folder, RATINGS):
        rd = csv.DictReader(fh)
        cols = {re.sub(r"[^a-z]", "", (c or "").lower()): c for c in rd.fieldnames or []}
        market = cols.get("market") or cols.get("marketid")
        sel = cols.get("selection") or cols.get("selectionid")
        rated = cols.get("rp") or cols.get("ratedprice")
        if not (market and sel and rated):
            skipped[f"ratings file with unknown columns: {name}"] += 1
            continue
        for r in rd:
            p = num(r[rated])
            if p:
                out[(ident(r[market]), ident(r[sel]))] = p
    return out


def summary(days: dict, confidence: float) -> dict:
    """Return on money at risk. Bets on one day are treated as linked, not independent."""
    pnl, risk = sum(d[0] for d in days.values()), sum(d[1] for d in days.values())
    bets = sum(d[2] for d in days.values())
    if len(days) < 30:
        return {"bets": bets, "days": len(days), "return": pnl / risk if risk else None, "cautious_return": None}
    roi, n = pnl / risk, len(days)
    se = sqrt(n / (n - 1) * sum((d[0] - roi * d[1]) ** 2 for d in days.values())) / risk
    return {"bets": bets, "days": n, "return": round(roi, 4),
            "cautious_return": round(roi - NormalDist().inv_cdf(confidence) * se, 4)}


def run(folder: Path) -> dict:
    skipped, files = Counter(), Counter()
    ratings = load_ratings(folder, skipped)
    results = {p: defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0])) for p in ("find", "confirm")}
    years, seen = defaultdict(lambda: [0.0, 0.0]), set()
    for name, fh in tables(folder, RACES):
        code = RACES.search(name).group(1).lower()
        rd = csv.DictReader(fh)
        if not NEEDED <= set(rd.fieldnames or []):
            skipped[f"race file missing {sorted(NEEDED - set(rd.fieldnames or []))}: {name}"] += 1
            continue
        races = defaultdict(list)
        for r in rd:
            if None in r or None in r.values():
                skipped["rows with the wrong number of columns"] += 1
                races[ident(r["WIN_MARKET_ID"])].append(None)
            else:
                races[ident(r["WIN_MARKET_ID"])].append(r)
        for market, rows in races.items():
            if market in seen or None in rows:
                skipped["races duplicated or with a broken row"] += 1
                continue
            seen.add(market)
            day = race_date(rows[0]["LOCAL_MEETING_DATE"], name)
            if not day:
                skipped[f"races with an unreadable date: {name}"] += 1
                continue
            files[f"{code} {day[:4]}"] += 1
            period = "confirm" if day >= CONFIRM_FROM else "find"
            for idea, pnl, risk, n in race_bets(rows, code, ratings, skipped):
                d = results[period][idea][day]
                d[0] += pnl
                d[1] += risk
                d[2] += n
                y = years[f"{idea} {day[:4]}"]
                y[0] += pnl
                y[1] += risk
    found = {i: summary(results["find"][i], 1 - 0.05 / len(IDEAS)) for i in IDEAS}
    passed = [i for i, s in found.items() if (s["cautious_return"] or -1) > 0]
    checked = {i: summary(results["confirm"][i], 1 - 0.05 / max(1, len(passed))) for i in IDEAS}
    survivors = [i for i in passed if (checked[i]["cautious_return"] or -1) > 0]
    return {
        "verdict": f"HOLDS UP ON PAST DATA: {', '.join(survivors)}" if survivors else "NOTHING HOLDS UP",
        "passed_2020_2025": passed, "passed_both": survivors,
        "look_2020_2025": found, "check_2026": checked,
        "return_by_year": {k: round(v[0] / v[1], 4) for k, v in sorted(years.items()) if v[1]},
        "races_read": dict(sorted(files.items())), "ratings_loaded": len(ratings), "skipped": dict(skipped),
    }
