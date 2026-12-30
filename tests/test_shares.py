import random

import pytest

from share_test import __main__ as s


def flat(n, au=0.0, us=0.0, cash=0.0):
    return {"AU": [au] * n, "US": [us] * n, "CASH": [cash] * n}


def test_parsers():
    us = s.parse_us("notes\n,Mkt-RF,SMB,HML,RF\n192607,  2.96, -2.5, -2.4, 0.22\n\n Annual\n1927, 29, 1, 1, 3\n")
    assert us == {"192607": pytest.approx(0.0318)}
    d, l = s.parse_country("  Value-Weight Dollar Returns   All 4 Data Items Not Reqd\n   Mkt High Low\n"
                           "197501 10.00 1 2\n197502 -99.99 1 2\n  Value-Weight Local Returns\n  Mkt High\n197501  8.00 1\n"
                           "  Equal-Weight Dollar Returns\n197501 50.0 1\n  Annual\n1975 9 9\n")
    assert d == {"197501": 0.10} and l == {"197501": 0.08}
    assert s.parse_bills("observation_date,X\n1970-01-01,6.0\n1970-02-01,.\n") == {"197001": pytest.approx(0.005)}


def test_costs_and_tax_when_holding():
    r, after_tax, trades = s.simulate(s.hold("AU"), flat(13, au=0.10), 1000)
    bought = 997 * 0.999
    assert r == [pytest.approx(bought * 1.1 / 1000 - 1)] and trades == 2
    end = bought * 1.1
    assert after_tax == pytest.approx(end * 0.999 - 3 - (end - 1000) * 0.32)


def test_rules_never_see_the_future():
    seen = []
    rets = {a: [i / 1000 for i in range(20)] for a in s.ASSETS}
    s.simulate(lambda h, n: seen.append((n, len(h["AU"]))) or {"CASH": 1}, rets, 1000)
    assert seen[:8] == [(n, n + 12) for n in range(8)]


def test_rules():
    up, down = [0.02] * 12, [-0.02] * 12
    h = {"AU": down, "US": up, "CASH": [0.001] * 12}
    assert s.trend("AU")(h, 0) == {"CASH": 1} and s.trend("US")(h, 0) == {"US": 1}
    assert s.strongest(h, 0) == {"US": 1} and s.dual(h, 0) == {"US": 1}
    assert s.dual({**h, "US": down}, 0) == {"CASH": 1}
    assert s.both_trend(h, 0) == {"US": .5, "CASH": .5}


def test_random_market_beats_nothing_and_strong_trends_do():
    rng = random.Random(5)
    months = [f"{y}{m:02d}" for y in range(1980, 2026) for m in range(1, 13)]
    rand = {"AU": [rng.gauss(.007, .04) for _ in months], "US": [rng.gauss(.007, .04) for _ in months],
            "CASH": [.004] * len(months)}
    assert s.run(months, rand, 10000)["beats_holding"] == []
    waves = [(.03 if (i // 24) % 2 else -.025) for i in range(len(months))]
    r = s.run(months, {"AU": waves, "US": waves, "CASH": [.002] * len(months)}, 10000)
    assert "Australian shares, only while trending up" in r["beats_holding"]
