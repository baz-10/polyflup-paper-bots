"""Paper bot: hold pretend Bitcoin only while its last daily close is above its 200-day average.

    python -m share_test.paper_btc LOG_FOLDER      check once and add a line to the log
    python -m share_test.paper_btc --dry-run       check prices and print, writing nothing

It reads public Kraken prices in Australian dollars. It has no account, no keys and no order code.
Pretend trades use the live order book, not the last price, and pay Kraken's entry-level fee.
"""
from __future__ import annotations

import csv
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = "https://api.kraken.com/0/public/"
START_MONEY = 1000.0
FEE = 0.008        # Kraken entry-level taker fee since July 2026
AVERAGE_DAYS = 200
FIELDS = ["date", "checked_at_utc", "close", "average", "signal", "action", "price", "bid", "ask",
          "cash", "btc", "value", "hold_btc", "hold_value"]


def get(path: str) -> dict:
    req = urllib.request.Request(API + path, headers={"User-Agent": "paper-bot"})
    with urllib.request.urlopen(req, timeout=20) as r:
        body = json.load(r)
    if body.get("error"):
        raise RuntimeError(f"Kraken: {body['error']}")
    return next(v for k, v in body["result"].items() if k != "last")


def finished_closes(candles: list, now: datetime) -> list[float]:
    """Closes of finished UTC days. Stops if yesterday is missing or there is a gap."""
    today = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    done = [c for c in candles if c[0] < today.timestamp()]
    recent = done[-AVERAGE_DAYS:]
    want = [int((today - timedelta(days=d)).timestamp()) for d in range(AVERAGE_DAYS, 0, -1)]
    if [int(c[0]) for c in recent] != want:
        raise RuntimeError("daily prices are missing or out of date, so nothing was traded")
    return [float(c[4]) for c in recent]


def buy(asks: list, money: float) -> tuple[float, float]:
    """Spend `money` including the fee, taking the cheapest offers first. Returns (coins, average price)."""
    left = spend = money / (1 + FEE)
    coins = 0.0
    for price, size, *_ in asks:
        take = min(left, float(price) * float(size))
        coins += take / float(price)
        left -= take
        if left <= 1e-9:
            return coins, spend / coins
    raise RuntimeError("not enough for sale to fill the trade")


def sell(bids: list, coins: float) -> tuple[float, float]:
    """Sell into the best bids first. Returns (money after the fee, average price)."""
    left, got = coins, 0.0
    for price, size, *_ in bids:
        take = min(left, float(size))
        got += take * float(price)
        left -= take
        if left <= 1e-12:
            return got * (1 - FEE), got / coins
    raise RuntimeError("not enough buyers to fill the trade")


def step(last: dict | None, closes: list[float], book: dict, now: datetime) -> dict:
    average, close = sum(closes) / len(closes), closes[-1]
    up = close > average
    asks, bids = book["asks"], book["bids"]
    if last:
        cash, btc, hold = float(last["cash"]), float(last["btc"]), float(last["hold_btc"])
    else:
        cash, btc, hold = START_MONEY, 0.0, buy(asks, START_MONEY)[0]
    action, price = "none", ""
    if up and btc == 0:
        btc, price = buy(asks, cash)
        cash, action = 0.0, "buy"
    elif not up and btc > 0:
        cash, price = sell(bids, btc)
        btc, action = 0.0, "sell"
    # Values are what each side would get by selling now, fee included.
    return dict(zip(FIELDS, [
        now.date().isoformat(), now.strftime("%Y-%m-%d %H:%M"), round(close, 2), round(average, 2),
        "up" if up else "down", action, round(price, 2) if price else "", bids[0][0], asks[0][0],
        repr(cash), repr(btc), round(cash + (sell(bids, btc)[0] if btc else 0), 2),
        repr(hold), round(sell(bids, hold)[0], 2)]))


def status(rows: list[dict]) -> str:
    first, r = rows[0], rows[-1]
    trades = [x for x in rows if x["action"] != "none"]
    span = (datetime.fromisoformat(r["date"]) - datetime.fromisoformat(first["date"])).days + 1
    lines = [
        "# Bitcoin trend paper bot", "", "Pretend money only. Nothing here is a real trade.", "",
        f"- **Last check:** {r['date']} (missed {span - len(rows)} of {span} days)",
        f"- **Now holding:** {'Bitcoin' if float(r['btc']) else 'cash'}. The last close was ${float(r['close']):,.0f} "
        f"and the 200-day average is ${float(r['average']):,.0f}",
        f"- **Trend rule:** ${float(r['value']):,.2f} from ${START_MONEY:,.0f}",
        f"- **Just holding Bitcoin:** ${float(r['hold_value']):,.2f} from ${START_MONEY:,.0f}",
        f"- **Trades so far:** {len(trades)}", "",
        "Values are after trading fees and before tax. A few trades can't show whether the rule works.", ""]
    if trades:
        lines += ["| Date | Trade | Price |", "|---|---|---|"]
        lines += [f"| {t['date']} | {t['action']} | ${float(t['price']):,.0f} |" for t in trades[-20:]] + [""]
    return "\n".join(lines)


def check(folder: Path | None, now: datetime, fetch=get) -> str:
    log = folder / "btc.csv" if folder else None
    rows = []
    if log and log.exists():
        with open(log, newline="") as f:
            rows = list(csv.DictReader(f))
    if rows and rows[-1]["date"] >= now.date().isoformat():
        return "already checked today"
    closes = finished_closes(fetch("OHLC?pair=XBTAUD&interval=1440"), now)
    row = step(rows[-1] if rows else None, closes, fetch("Depth?pair=XBTAUD&count=100"), now)
    if log:
        folder.mkdir(parents=True, exist_ok=True)
        with open(log, "a", newline="") as f:
            w = csv.DictWriter(f, FIELDS)
            if not rows:
                w.writeheader()
            w.writerow(row)
        (folder / "README.md").write_text(status(rows + [row]), encoding="utf-8")
    return status(rows + [row])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(check(None if sys.argv[1] == "--dry-run" else Path(sys.argv[1]), datetime.now(timezone.utc)))
