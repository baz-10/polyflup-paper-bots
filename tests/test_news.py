import json
from datetime import date, datetime, timedelta, timezone

import pytest

from news_test import bot

NOW = datetime(2027, 2, 1, 4, 0, tzinfo=timezone.utc)
DAYS = [date(2027, 1, 5) + timedelta(days=i) for i in range(25) if (date(2027, 1, 5) + timedelta(days=i)).weekday() < 5]
IN_TIME = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)  # 7 am in New York
ROW = {"filing": "a", "ticker": "ABC", "score": 80, "side": "buy"}
SHORT = {**ROW, "score": -80, "side": "short"}


class FakePrices:
    def __init__(self, quotes, split_on=None, ratio=1.0, restricted=False):
        self.restricted = restricted
        self.quotes, self.split_on, self.ratio = quotes, split_on, ratio

    def quote(self, symbol, at):
        assert at.astimezone(bot.NY).hour == 10
        day = at.astimezone(bot.NY).date()
        return (99.99, 100.01) if symbol == "IWM" else self.quotes.get(day)

    def short_restricted(self, symbol, day):
        assert day == DAYS[0]
        return self.restricted

    def daily(self, symbols, start, end, adjustment="raw"):
        if symbols == ["SPY"]:
            return {"SPY": {d: {} for d in DAYS}}
        def close(d):
            before = self.split_on and d < self.split_on
            return {"c": 10 * (1 / self.ratio if before and adjustment == "split" else 1)}
        return {s: {d: close(d) for d in DAYS} for s in symbols}


def test_target_evening():
    at = lambda *a: bot.target_evening(datetime(*a, tzinfo=timezone.utc))
    assert at(2027, 1, 6, 3, 17) == date(2027, 1, 5)    # 10:17 pm Tuesday in New York
    assert at(2027, 1, 6, 9, 30) == date(2027, 1, 5)    # the same job six hours late
    assert at(2027, 1, 6, 2, 30) == date(2027, 1, 4)    # Tuesday's filings are still coming in
    assert at(2027, 1, 10, 12, 0) == date(2027, 1, 8)   # Sunday looks back to Friday
    assert at(2027, 7, 7, 3, 17) == date(2027, 7, 6)    # summer time


def test_small_companies():
    bars = lambda c, v: {date(2027, 1, 5) - timedelta(days=i): {"c": c, "v": v} for i in range(20)}
    got = bot.small_companies({"OK": bars(5, 1e6), "CHEAP": bars(1, 5e6), "BIG": bars(100, 1e7), "QUIET": bars(5, 100),
                               "NEW": dict(list(bars(5, 1e6).items())[:3])}, date(2027, 1, 5))
    assert got == ["OK"]


def test_read_filing():
    release = "<html><style>x{}</style><p>Acme &amp; Co wins</p>" + "<div>Big order.</div>" * 1000
    text = ("<ACCEPTANCE-DATETIME>20270105163000\n<DOCUMENT>\n<TYPE>8-K\n<TEXT>cover</TEXT></DOCUMENT>"
            f"<DOCUMENT>\n<TYPE>EX-99.1\n<TEXT>{release}</TEXT></DOCUMENT>")
    when, plain = bot.read_filing(text)
    assert when == datetime(2027, 1, 5, 16, 30)
    assert plain.startswith("Acme & Co wins\nBig order.") and len(plain) == bot.MAX_CHARS and "x{}" not in plain
    assert bot.read_filing(text.replace("EX-99.1", "EX-10.1")) is None


@pytest.mark.parametrize("listed", ["2027-01-05T16:30:00.000Z", "2027-01-05T21:30:00.000Z"])
def test_possible_filings_either_time_zone(listed):
    recent = {"accessionNumber": ["x", "y"], "form": ["8-K", "10-Q"], "acceptanceDateTime": [listed] * 2}
    assert bot.possible_filings(recent, date(2027, 1, 5)) == ["x"]
    assert bot.possible_filings(recent, date(2027, 1, 7)) == []


class FakeSec:
    def companies(self):
        return {"ABC": (1, "Abc Inc")}

    def recent(self, cik):
        return {"accessionNumber": ["in", "early"], "form": ["8-K"] * 2, "acceptanceDateTime": ["2027-01-05T17:00:00.000Z"] * 2}

    def filing(self, cik, number):
        when = "20270105170000" if number == "in" else "20270105155900"
        return f"<ACCEPTANCE-DATETIME>{when}<DOCUMENT><TYPE>EX-99.1\n<TEXT>{'Good news. ' * 50}</TEXT>"


def test_collect_then_score(tmp_path):
    class P:
        def easy_to_borrow(self):
            return {"ABC"}

        def daily(self, *a):
            return {"ABC": {date(2027, 1, 5) - timedelta(days=i): {"c": 5, "v": 1e6} for i in range(20)}}
    now = datetime(2027, 1, 6, 9, 0, tzinfo=timezone.utc)
    assert "1 filings" in bot.collect(tmp_path, now, FakeSec(), P())
    assert "already" in bot.collect(tmp_path, now, FakeSec(), P())
    batch = json.loads((tmp_path / "pending/2027-01-05.json").read_text())
    assert [f["filing"] for f in batch["filings"]] == ["in"]
    assert batch["filings"][0]["easy_to_borrow"]
    for bad in ({}, {"in": [101, ""]}, {"in": [True, ""]}):
        with pytest.raises(SystemExit):
            bot.score(tmp_path, "2027-01-05", bad, now)
    assert "ABC" in bot.score(tmp_path, "2027-01-05", {"in": [75, "order win"]}, now)
    assert not (tmp_path / "pending/2027-01-05.json").exists()
    assert "already" in bot.collect(tmp_path, now, FakeSec(), P())


def test_picks_three_each_side(tmp_path):
    marks = {"a": 90, "b": 59, "c": 60, "d": 70, "e": 80, "f": -95, "g": -59, "h": -60, "i": -70, "j": -80, "k": -90}
    bot.save(tmp_path / "pending/2027-01-05.json", {"filings": [
        {"filing": k, "ticker": k, "easy_to_borrow": k != "f"} for k in marks]})
    bot.score(tmp_path, "2027-01-05", {k: [v, ""] for k, v in marks.items()}, NOW)
    rows = json.loads((tmp_path / "scored/2027-01-05.json").read_text())["filings"]
    picked = lambda side: {r["filing"] for r in rows if r["side"] == side}
    assert picked("buy") == {"a", "d", "e"} and picked("short") == {"i", "j", "k"}


def test_flat_price_loses_the_costs():
    got = bot.settle_one(ROW, IN_TIME, DAYS, NOW, FakePrices({d: (9.95, 10.05) for d in DAYS}))
    shares = 649 / (10.05 * 1.0005)
    assert got["status"] == "finished" and got["iwm_pct"] == 0
    assert got["net_pct"] == pytest.approx((shares * 9.95 * 0.9995 - 1) / 650 * 100 - 100, abs=0.001)
    assert got["net_pct"] < -1.3


def test_settle_edge_cases():
    good = {d: (9.99, 10.01) for d in DAYS}
    run = lambda quotes, at=IN_TIME, days=DAYS: bot.settle_one(ROW, at, days, NOW, FakePrices(quotes))
    assert run(good, days=DAYS[:5]) is None                       # not five trading days yet
    assert run(good, at=datetime(2027, 1, 5, 14, 51, tzinfo=timezone.utc))["status"] == "scored too late"
    assert run({})["status"] == "no price to trade at"
    assert run({d: (9, 11) for d in DAYS})["status"] == "gap too wide"
    halted = {DAYS[0]: (9.99, 10.01)}
    assert run(halted, days=DAYS[:10]) is None                    # keep trying to sell
    assert run(halted)["net_pct"] == -100
    assert run({**halted, DAYS[7]: (19.99, 20.01)})["net_pct"] > 95


def test_short_results():
    run = lambda quotes, **k: bot.settle_one(SHORT, IN_TIME, DAYS, NOW, FakePrices(quotes, **k))
    flat = run({d: (9.95, 10.05) for d in DAYS})
    shares = 650 / (9.95 * 0.9995)
    assert flat["net_pct"] == pytest.approx((650 - shares * 10.05 * 1.0005 - 2 - 65 * 7 / 365) / 6.5, abs=0.001)
    ends_at = lambda p: run({d: (9.99, 10.01) if d == DAYS[0] else (p - 0.01, p + 0.01) for d in DAYS})
    assert 48 < ends_at(5)["net_pct"] < 50 and ends_at(5)["move_pct"] == -50
    assert ends_at(25)["net_pct"] < -150                           # losses aren't capped at the stake
    assert run({DAYS[0]: (9.99, 10.01)})["net_pct"] == -100
    blocked = run({d: (9.99, 10.01) for d in DAYS}, restricted=True)
    assert blocked["status"] == "short sale restricted" and "net_pct" not in blocked and blocked["move_pct"] == 0


def test_excess_compares_with_the_same_trade_in_the_fund():
    class Rising(FakePrices):
        def quote(self, symbol, at):
            if symbol == "IWM" and at.astimezone(bot.NY).date() > DAYS[0]:
                return 109.99, 110.01
            return super().quote(symbol, at)
    flat = Rising({d: (9.99, 10.01) for d in DAYS})
    buy, short, other = (bot.settle_one({**ROW, "side": s}, IN_TIME, DAYS, NOW, flat) for s in ("buy", "short", "none"))
    assert buy["excess_pct"] == pytest.approx(buy["net_pct"] - 10, abs=0.01)
    assert short["excess_pct"] == pytest.approx(short["net_pct"] + 10, abs=0.01)
    assert other["move_pct"] == -10 and "net_pct" not in other


@pytest.mark.parametrize("daily, morning, want", [
    ([(10, 9.8), (10, 9.8)], [9.5], False), ([(10, 9.8), (10, 9.8)], [9.5, 9.0], True),
    ([(10, 9.8), (9.5, 8.9)], [9.4], True), ([(10, 9.8), (10, 9.8)], [], False), ([(10, 9.8)], [9.9], True)])
def test_short_restriction(monkeypatch, daily, morning, want):
    monkeypatch.setenv("ALPACA_KEY_ID", "x")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "y")
    prices = bot.Prices()
    def get(kind, timeframe, end, **_):
        if timeframe == "1Day":
            assert end < "2027-01-05T05:00"                         # must not see the trade's own day
            return {"ABC": [{"c": c, "l": low} for c, low in daily]}
        assert end == "2027-01-05T14:59:00Z"                        # nor anything after 10 am
        return {"ABC": [{"l": low} for low in morning]}
    monkeypatch.setattr(prices, "get", get)
    assert prices.short_restricted("ABC", date(2027, 1, 5)) is want


def test_reverse_split_is_not_a_gain():
    quotes = {d: (9.99, 10.01) if d < DAYS[3] else (99.9, 100.1) for d in DAYS}
    got = bot.settle_one(ROW, IN_TIME, DAYS, NOW, FakePrices(quotes, split_on=DAYS[3], ratio=0.1))
    assert -1 < got["net_pct"] < 0


def test_settle_writes_once(tmp_path):
    bot.save(tmp_path / "scored/2027-01-04.json", {"evening": "2027-01-04", "scored_at": "2027-01-05T12:00:00Z", "filings": [ROW]})
    prices = FakePrices({d: (9.99, 10.01) for d in DAYS})
    assert (bot.settle(tmp_path, NOW, prices), bot.settle(tmp_path, NOW, prices)) == (1, 0)
    text = bot.status(tmp_path, NOW.date())
    assert text.count("too early") == 2 and "scored 60 or more" in text and "finished buy" in text


def results(n_days, excess):
    days = [d for i in range(400) if (d := date(2027, 1, 4) + timedelta(days=i)).weekday() < 5][:n_days]
    return [str(d) for d in days], [{"evening": str(d), "side": "buy", "excess_pct": str(excess(i, j))}
                                    for i, d in enumerate(days) for j in range(3)]


def test_verdict():
    today = date(2027, 5, 1)
    judge = lambda n, f: bot.verdict(*reversed(results(n, f)), today, "buy")
    assert "too early" in judge(59, lambda i, j: 1)
    assert "PASSED" in judge(60, lambda i, j: 1 + i % 7 * 0.1)
    assert "FAILED" in judge(60, lambda i, j: -0.1 * (i % 7))
    assert "FAILED" in judge(60, lambda i, j: 400 if i == 5 else -0.5)           # one lucky day
    assert "PASSED on 180" in judge(80, lambda i, j: (1 + i % 7 * 0.1) if i < 60 else -50).replace("**", "")


def test_next_day_result_is_separate(tmp_path):
    bot.save(tmp_path / "scored/2027-01-04.json", {"evening": "2027-01-04", "scored_at": "2027-01-05T12:00:00Z", "filings": [ROW]})
    prices = FakePrices({d: (9.99, 10.01) if d == DAYS[0] else (10.99, 11.01) for d in DAYS})
    after_one_day = datetime(2027, 1, 6, 16, 0, tzinfo=timezone.utc)
    done = {name: bot.settle(tmp_path, after_one_day, prices, name) for name in bot.LOGS}
    assert done == {"results.csv": 0, "next_day.csv": 1}
    assert 9 < float(bot.read_results(tmp_path, "next_day.csv")[0]["net_pct"]) < 10
    text = bot.status(tmp_path, after_one_day.date())
    assert "0 of 150 finished buys" in text and "Early read" in text and "| ABC | buy | 80 |" in text
