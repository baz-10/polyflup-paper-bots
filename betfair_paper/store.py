"""SQLite log and the loss limits, which are worked out from it so restarts can't reset them."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

DAY = 86400
BRISBANE = 10 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  ref TEXT PRIMARY KEY, config_id TEXT NOT NULL, created REAL NOT NULL,
  market_id TEXT NOT NULL UNIQUE, event TEXT, competition TEXT, start REAL NOT NULL,
  selection_id INTEGER NOT NULL, selection TEXT, limit_price REAL NOT NULL,
  requested REAL NOT NULL, matched REAL NOT NULL DEFAULT 0,
  state TEXT NOT NULL,            -- PENDING, OPEN, SETTLED, VOID, REVIEW
  fill_reason TEXT, fill_lag REAL,
  model_prob REAL, model_edge REAL, commission REAL NOT NULL,
  evidence INTEGER NOT NULL DEFAULT 0, evidence_note TEXT,
  signal_book TEXT, fill_book TEXT, odds TEXT,
  close_at REAL, close_book TEXT, close_prob REAL,
  outcome TEXT, pnl REAL, settled_at REAL
);
CREATE TABLE IF NOT EXISTS decisions (
  ts REAL, market_id TEXT, event TEXT, selection TEXT, price REAL, edge REAL, reason TEXT
);
CREATE TABLE IF NOT EXISTS credits (ts REAL, sport TEXT);
"""


def connect(path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def config_id(cfg: dict) -> str:
    """Changing any setting starts a new test, so old and new results never mix."""
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:10]


def day_start(now: float) -> float:
    return (now + BRISBANE) // DAY * DAY - BRISBANE


def week_start(now: float) -> float:
    d = day_start(now)
    weekday = int((d + BRISBANE) // DAY + 3) % 7  # 1970-01-01 was a Thursday; Monday = 0
    return d - weekday * DAY


def risk_block(db: sqlite3.Connection, cfg: dict, stake: float, now: float) -> str | None:
    """Reason a new bet is not allowed, or None.

    Loss limits assume every open bet loses, so they can't be passed by bets already placed.
    """
    r, bank = cfg["risk"], cfg["bankroll_aud"]

    def pnl(since: float) -> float:
        return db.execute("SELECT COALESCE(SUM(pnl),0) FROM orders WHERE settled_at>=?", (since,)).fetchone()[0]

    settled = [x[0] for x in db.execute(
        "SELECT pnl FROM orders WHERE state='SETTLED' AND matched>0 ORDER BY settled_at, created")]
    equity = low = bank
    for p in settled:
        equity += p
        low = min(low, equity)
    open_risk = db.execute(
        "SELECT COALESCE(SUM(CASE state WHEN 'PENDING' THEN requested ELSE matched END),0) "
        "FROM orders WHERE state IN ('PENDING','OPEN','REVIEW')").fetchone()[0]
    worst = open_risk + stake
    floor = bank * (1 - r["max_total_loss_pct"] / 100)
    eps = 1e-9
    if low <= floor + eps or equity - worst < floor - eps:
        return "total_loss_limit"
    if stake > equity * r["max_risk_per_trade_pct"] / 100 + eps:
        return "per_trade_limit"
    if worst > equity * r["max_open_exposure_pct"] / 100 + eps:
        return "open_exposure_limit"
    if worst - pnl(day_start(now)) > bank * r["max_daily_loss_pct"] / 100 + eps:
        return "daily_loss_limit"
    if worst - pnl(week_start(now)) > bank * r["max_weekly_loss_pct"] / 100 + eps:
        return "weekly_loss_limit"
    today = [x[0] for x in db.execute(
        "SELECT pnl FROM orders WHERE state='SETTLED' AND matched>0 AND settled_at>=? "
        "ORDER BY settled_at DESC, created DESC LIMIT ?", (day_start(now), r["max_consecutive_losses"]))]
    if len(today) == r["max_consecutive_losses"] and all(p < 0 for p in today):
        return "losing_streak_pause"
    return None
