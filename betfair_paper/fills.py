"""Decide how much of a paper bet would really have been matched."""
from __future__ import annotations


def data_quality(book: dict, key_kind: str, cfg: dict) -> str:
    """LIVE only when everything says so. Anything unclear is not evidence."""
    if key_kind != "LIVE":
        return "DELAYED_KEY"
    if book.get("delayed") is not False:
        return "DELAYED_DATA"
    if book["elapsed"] > cfg["max_response_seconds"]:
        return "SLOW_RESPONSE"
    return "LIVE"


def tradeable(book: dict | None) -> str | None:
    """Reason the market can't be bet pre-match, or None if it can."""
    if not book:
        return "no_book"
    if book["status"] != "OPEN":
        return "not_open"
    if book["inplay"] is not False:
        return "in_play"
    return None


def simulate(limit: float, stake: float, sid: int, signal: dict, later: dict | None,
             ordered_at: float, cfg: dict) -> tuple[float, str]:
    """Return (matched stake, reason).

    Harsh on purpose:
    - uses a second price check made after the delay, never the one that gave the signal
    - only a share of the money shown counts, in case others take it or it is pulled
    - money must have been there at both checks
    - no credit for a better price, and no credit for queueing: the rest is cancelled
    """
    bad = tradeable(later)
    if bad:
        return 0.0, bad
    lag = later["requested_at"] - ordered_at
    if lag < cfg["fill_delay_seconds"]:
        return 0.0, "checked_too_early"
    if lag > cfg["fill_delay_seconds"] + cfg["max_fill_check_lag_seconds"]:
        return 0.0, "checked_too_late"
    runner = later["runners"].get(sid)
    if not runner or runner["status"] != "ACTIVE":
        return 0.0, "runner_not_active"

    def depth(book: dict) -> float:
        return sum(size for price, size in book["runners"][sid]["back"] if price >= limit)

    usable = min(depth(signal), depth(later)) * cfg["depth_haircut"]
    matched = int(min(stake, usable) * 100 + 1e-6) / 100
    if matched <= 0:
        return 0.0, "price_gone"
    return matched, "full" if matched >= stake else "partial"
