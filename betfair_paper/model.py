"""Pricing: a fair price from bookmaker consensus, compared with Betfair after commission.

This is a hypothesis to be tested, not a proven edge.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from statistics import median

EXCHANGES = ("betfair_ex", "matchbook", "smarkets")


def devig(prices: list[float]) -> list[float]:
    """Remove the bookmaker margin with the power method.

    Plain rescaling overrates outsiders, which would create false "value" on them.
    """
    if len(prices) < 2 or any(p <= 1 for p in prices):
        raise ValueError("need two or more decimal prices above 1")
    raw = [1 / p for p in prices]
    lo, hi = 0.1, 10.0
    for _ in range(80):
        k = (lo + hi) / 2
        if sum(r**k for r in raw) > 1:
            lo = k
        else:
            hi = k
    out = [r**k for r in raw]
    return [o / sum(out) for o in out]


def consensus(books: list[list[float]]) -> list[float]:
    """Median de-margined probability per outcome, rescaled to sum to 1."""
    fair = [devig(b) for b in books]
    mids = [median(col) for col in zip(*fair)]
    return [m / sum(mids) for m in mids]


def ev(prob: float, price: float, commission: float) -> float:
    """Expected profit per $1 backed, after commission on winnings."""
    return prob * (price - 1) * (1 - commission) - (1 - prob)


def midpoint_probs(book: dict) -> dict[int, float] | None:
    """Probabilities implied by the middle of Betfair's own back/lay prices."""
    raw = {}
    for sid, r in book["runners"].items():
        if r["status"] != "ACTIVE":
            continue
        if not r["back"] or not r["lay"]:
            return None
        raw[sid] = (1 / r["back"][0][0] + 1 / r["lay"][0][0]) / 2
    total = sum(raw.values())
    return {s: p / total for s, p in raw.items()} if total else None


ALIASES = {
    "man utd": "manchester united", "man united": "manchester united",
    "man city": "manchester city", "spurs": "tottenham hotspur",
    "wolves": "wolverhampton wanderers", "nottm forest": "nottingham forest",
    "sheff utd": "sheffield united", "sheff wed": "sheffield wednesday",
    "qpr": "queens park rangers", "west brom": "west bromwich albion",
    "psg": "paris saint germain", "paris st g": "paris saint germain",
    "inter": "inter milan", "mgladbach": "borussia monchengladbach",
    "dortmund": "borussia dortmund", "leverkusen": "bayer leverkusen",
}
NOISE = {"fc", "afc", "cf", "sc", "ac", "as", "ssc", "sv", "vfb", "vfl", "tsg", "rc", "ud", "cd", "and"}


def norm_team(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", "", s.replace("-", " "))
    s = " ".join(s.split())
    s = ALIASES.get(s, s)
    return " ".join(w for w in s.split() if w not in NOISE) or s


def team_score(a: str, b: str) -> float:
    a, b = norm_team(a), norm_team(b)
    if a == b:
        return 1.0
    ta, tb = set(a.split()), set(b.split())
    if ta <= tb or tb <= ta:
        return 0.9
    return SequenceMatcher(None, a, b).ratio()


def match_event(home: str, away: str, start: float, events: list[dict]) -> dict | None:
    """Find the same match in the odds feed. Ambiguous or weak matches return None."""
    scored = []
    for e in events:
        if abs(e["start"] - start) > 600:
            continue
        s = min(team_score(home, e["home"]), team_score(away, e["away"]))
        if s >= 0.88:  # "manchester city" v "manchester united" scores about 0.8
            scored.append((s, e))
    scored.sort(key=lambda x: -x[0])
    if not scored or (len(scored) > 1 and scored[0][0] - scored[1][0] < 0.05):
        return None
    return scored[0][1]
