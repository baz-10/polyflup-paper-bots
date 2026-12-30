import csv
from datetime import datetime, timedelta, timezone

import pytest

from share_test import paper_btc as b

NOW = datetime(2027, 1, 5, 0, 20, tzinfo=timezone.utc)


def candles(now, last, before=100.0):
    today = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    days = [int((today - timedelta(days=d)).timestamp()) for d in range(250, -1, -1)]
    # The unfinished candle for today carries a wild price that must be ignored.
    return [[t, 0, 0, 0, str(before), 0, 1, 1] for t in days[:-2]] + [
        [days[-2], 0, 0, 0, str(last), 0, 1, 1], [days[-1], 0, 0, 0, "999999", 0, 1, 1]]


def feed(now, last, price=100.0):
    book = {"asks": [[str(price), "2", 0], [str(price * 1.1), "50", 0]], "bids": [[str(price * .99), "50", 0]]}
    return lambda path: candles(now, last) if path.startswith("OHLC") else book


def rows(p):
    with open(p / "btc.csv", newline="") as f:
        return list(csv.DictReader(f))


def test_buy_hold_sell_and_log(tmp_path):
    b.check(tmp_path, NOW, feed(NOW, 120))
    r = rows(tmp_path)[0]
    spend = 1000 / 1.008
    coins = 2 + (spend - 200) / 110  # first offer runs out, the rest costs more
    assert r["action"] == "buy" and float(r["btc"]) == pytest.approx(coins) and float(r["cash"]) == 0
    assert float(r["value"]) == pytest.approx(coins * 99 * .992, abs=.01) and r["value"] == r["hold_value"]
    assert b.check(tmp_path, NOW, feed(NOW, 120)) == "already checked today"
    d2, d3 = NOW + timedelta(days=1), NOW + timedelta(days=3)
    b.check(tmp_path, d2, feed(d2, 121))
    text = b.check(tmp_path, d3, feed(d3, 80, price=90))
    log = rows(tmp_path)
    assert [x["action"] for x in log] == ["buy", "none", "sell"]
    assert float(log[2]["cash"]) == pytest.approx(coins * 90 * .99 * .992) and float(log[2]["btc"]) == 0
    assert "missed 1 of 4 days" in text and "Now holding:** cash" in text


def test_starts_in_cash_when_trend_is_down(tmp_path):
    b.check(tmp_path, NOW, feed(NOW, 80))
    r = rows(tmp_path)[0]
    assert r["action"] == "none" and float(r["value"]) == 1000 and float(r["hold_value"]) < 1000


def test_old_or_gappy_prices_stop_it(tmp_path):
    late = NOW + timedelta(days=2)
    with pytest.raises(RuntimeError, match="missing or out of date"):
        b.check(tmp_path, late, feed(NOW, 120))
    c = candles(NOW, 120)
    del c[100]
    with pytest.raises(RuntimeError, match="missing or out of date"):
        b.finished_closes(c, NOW)
    assert not (tmp_path / "btc.csv").exists()


def test_thin_book_stops_it():
    with pytest.raises(RuntimeError):
        b.buy([["100", "1", 0]], 1000)
    with pytest.raises(RuntimeError):
        b.sell([["100", "1", 0]], 5)
