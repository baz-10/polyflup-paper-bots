import csv
import itertools
import random
import zipfile
from collections import Counter

import pytest

from betfair_paper import racing

COLS = sorted(racing.NEEDED)


def row(market, sel, back, win, place, date="2025-03-01", bsp=None, pbsp=2.0, state="VIC", **kw):
    r = {"LOCAL_MEETING_DATE": date, "STATE_CODE": state, "WIN_MARKET_ID": market, "SELECTION_ID": sel,
         "WIN_RESULT": "WINNER" if win else "LOSER", "WIN_BSP": bsp or back, "PLACE_RESULT": "WINNER" if place else "LOSER",
         "PLACE_BSP": pbsp, "WIN_BSP_VOLUME": 500, "PLACE_BSP_VOLUME": 500,
         "BEST_AVAIL_BACK_AT_SCHEDULED_OFF": back, "BEST_AVAIL_LAY_AT_SCHEDULED_OFF": round(back * 1.02, 2)}
    r.update(kw)
    return r


def race(**kw):
    prices = [2.5, 4.0, 8.0, 10.0, 25.0, 25.0]
    return [row("264000001", i, p, i == 0, i < 3, **kw) for i, p in enumerate(prices)]


def bets(rows, ratings=None):
    return {i.split(": ")[1]: (pnl, n) for i, pnl, _, n in racing.race_bets(rows, "harness", ratings or {}, Counter())}


def test_place_probs_match_brute_force():
    win = [0.4, 0.25, 0.2, 0.1, 0.05]
    want = [0.0] * 5
    for i, j, k in itertools.permutations(range(5), 3):
        q = win[j] ** 0.81 / sum(win[x] ** 0.81 for x in range(5) if x != i)
        r = win[k] ** 0.65 / sum(win[x] ** 0.65 for x in range(5) if x not in (i, j))
        for x in (i, j, k):
            want[x] += win[i] * q * r
    assert racing.place_probs(win, 3) == pytest.approx(want)
    assert sum(racing.place_probs(win, 2)) == pytest.approx(2)


def test_win_bets_and_commission():
    b = bets(race())
    assert b["back short favourites"] == (pytest.approx((2.5 * 0.99 - 1) * 0.92), 1)
    assert b["lay outsiders"][1] == 2
    assert bets(race(state="NSW"))["back short favourites"][0] == pytest.approx((2.5 * 0.99 - 1) * 0.90)


def test_ratings_need_a_good_enough_starting_price():
    assert "published ratings" not in bets(race(), {("264000001", "0"): 2.4})
    assert bets(race(), {("264000001", "0"): 2.0})["published ratings"][1] == 1


def test_bad_or_thin_data_is_skipped():
    rows = race()
    rows[1]["BEST_AVAIL_LAY_AT_SCHEDULED_OFF"] = 1.02
    assert bets(rows) == {}
    assert bets(race(WIN_BSP_VOLUME=20, PLACE_BSP_VOLUME=20)) == {}
    rows = race()
    rows[1]["WIN_RESULT"] = "WINNER"  # dead heat
    assert "back short favourites" not in bets(rows)


def write(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, COLS)
        w.writeheader()
        w.writerows(rows)


def world(folder, fair_bonus):
    """Fair races where every starting price is `fair_bonus` times the fair price."""
    rng = random.Random(7)
    probs = [0.4, 0.2, 0.15, 0.1, 0.08, 0.07]
    for year in (2025, 2026):
        rows = []
        for n in range(6000):
            date = f"{year}-{n % 11 + 1:02d}-{n % 28 + 1:02d}"
            order = sorted(range(6), key=lambda i: rng.random() ** (1 / probs[i]), reverse=True)
            for i, p in enumerate(probs):
                rows.append(row(f"{year}{n:05d}", i, round(1 / p, 2), order[0] == i, i in order[:3], date=date,
                                bsp=round(fair_bonus / p, 2), PLACE_BSP_VOLUME=0))
        write(folder / f"ANZ_Harness_{year}.csv", rows)
    with zipfile.ZipFile(folder / "ANZ_Harness_2025.zip", "w") as z:
        z.write(folder / "ANZ_Harness_2025.csv", "h.csv")
    (folder / "ANZ_Harness_2025.csv").unlink()


def test_fair_market_fails_and_generous_market_passes(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    world(tmp_path / "a", 1.0)
    r = racing.run(tmp_path / "a")
    assert r["verdict"] == "NOTHING HOLDS UP"
    assert r["races_read"] == {"harness 2025": 6000, "harness 2026": 6000}
    world(tmp_path / "b", 1.4)
    assert "harness: back short favourites" in racing.run(tmp_path / "b")["passed_both"]


def test_dates_are_day_first_and_checked_against_the_file():
    f = "ANZ_Greyhounds_2020.zip/ANZ_Greyhounds_2020_02.csv"
    assert racing.race_date("1/02/2020", f) == "2020-02-01"
    assert racing.race_date("2020-02-01", f) == "2020-02-01"
    assert racing.race_date("2/01/2020", f) is None  # month-first would be misread, so it is refused
    assert racing.race_date("31/02/2020", f) is None
    assert racing.race_date("rubbish", f) is None
