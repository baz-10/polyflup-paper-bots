import json
import random
from datetime import date, timedelta

import pytest

from share_test import crypto as c


def test_trade_cost_and_tax():
    p = [100.0] * c.WARMUP + [100.0, 200.0]
    levels, trades = c.simulate(p, lambda x: True, False)
    assert levels == [pytest.approx(.995), pytest.approx(2 * .995 * .995)] and trades == 2
    taxed, _ = c.simulate(p, lambda x: True, True)
    end = 2 * .995 * .995
    assert taxed[-1] == pytest.approx(end - (end - 1) * c.TAX)


def test_signal_only_sees_earlier_days():
    seen = []
    c.simulate(list(range(1, c.WARMUP + 6)), lambda x: seen.append(x[-1]) or False, False)
    assert seen == [c.WARMUP + i for i in range(5)]  # yesterday's price, never today's


def test_loader_converts_to_aud(tmp_path, monkeypatch):
    monkeypatch.setattr(c, "DATA", tmp_path)
    (tmp_path / "btc.json").write_text(json.dumps({"data": [
        {"asset": "btc", "time": "2020-01-03T00:00:00.000000000Z", "PriceUSD": "70"},
        {"asset": "btc", "time": "2020-01-04T00:00:00.000000000Z", "PriceUSD": "140"}]}))
    (tmp_path / "audusd.csv").write_text("observation_date,DEXUSAL\n2020-01-02,.\n2020-01-03,0.70\n")
    assert c.load("btc") == (["2020-01-03", "2020-01-04"], [pytest.approx(100), pytest.approx(200)])


def test_random_prices_do_not_pass_and_long_waves_do():
    days = [str(date(2014, 1, 1) + timedelta(i)) for i in range(4300)]
    rng, p, w = random.Random(2), [100.0], [100.0]
    for i in range(4299):
        p.append(p[-1] * (1 + rng.gauss(.0005, .035)))
        w.append(w[-1] * (1.004 if (i // 300) % 2 else .9965))
    assert c.run({"btc": (days, p)})["beats_holding"] == []
    assert "btc: above 100-day average" in c.run({"btc": (days, w)})["beats_holding"]
