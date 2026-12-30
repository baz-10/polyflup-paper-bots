import json
import random
from pathlib import Path

import pytest

from betfair_paper import backtest, bot, feeds, fills, model, report, store

CFG = json.loads((Path(bot.__file__).parent / "config.json").read_text())
T0 = 1_800_000_000.0
START = T0 + 3600


def book(price=2.2, size=100.0, at=T0, **kw):
    b = {"requested_at": at, "received_at": at + 0.1, "elapsed": 0.1, "delayed": False, "status": "OPEN",
         "inplay": False, "version": 1,
         "runners": {i: {"status": "ACTIVE", "back": [(p, size)], "lay": [(round(p + 0.02, 2), size)]}
                     for i, p in ((1, price), (2, 3.5), (3, 3.6))}}
    b.update(kw)
    return b


def sim(signal, later, stake=5, limit=2.2):
    return fills.simulate(limit, stake, 1, signal, later, T0, CFG)


# --- fills ---

def test_full_fill_needs_second_check():
    assert sim(book(), book(at=T0 + 5)) == (5, "full")
    assert sim(book(), book(at=T0 + 1))[1] == "checked_too_early"
    assert sim(book(), book(at=T0 + 60))[1] == "checked_too_late"
    assert sim(book(), None) == (0.0, "no_book")


def test_missed_when_price_drops_or_market_changes():
    assert sim(book(), book(price=2.18, at=T0 + 5)) == (0.0, "price_gone")
    assert sim(book(), book(at=T0 + 5, status="SUSPENDED")) == (0.0, "not_open")
    assert sim(book(), book(at=T0 + 5, inplay=True)) == (0.0, "in_play")
    assert sim(book(), book(at=T0 + 5, inplay=None)) == (0.0, "in_play")


def test_partial_uses_smaller_depth_and_haircut():
    assert sim(book(size=100), book(size=6, at=T0 + 5)) == (3.0, "partial")
    assert sim(book(size=4), book(size=100, at=T0 + 5)) == (2.0, "partial")


def test_only_clearly_live_data_counts():
    assert fills.data_quality(book(), "LIVE", CFG) == "LIVE"
    assert fills.data_quality(book(), "DELAYED", CFG) == "DELAYED_KEY"
    assert fills.data_quality(book(), "UNKNOWN", CFG) == "DELAYED_KEY"
    assert fills.data_quality(book(delayed=True), "LIVE", CFG) == "DELAYED_DATA"
    assert fills.data_quality(book(delayed=None), "LIVE", CFG) == "DELAYED_DATA"
    assert fills.data_quality(book(elapsed=9), "LIVE", CFG) == "SLOW_RESPONSE"


# --- model ---

def test_devig_and_commission():
    p = model.devig([1.5, 4.2, 7.0])
    assert sum(p) == pytest.approx(1)
    raw = [1 / 1.5, 1 / 4.2, 1 / 7.0]
    assert p[2] < raw[2] / sum(raw)  # outsider marked down more than plain rescaling
    assert model.ev(0.5, 2.0, 0.05) == pytest.approx(-0.025)
    assert bot.profit(10, 3.0, 0.05, True) == 19
    assert bot.profit(10, 3.0, 0.05, False) == -10


def test_event_matching_is_cautious():
    ev = {"home": "Manchester United", "away": "Wolverhampton Wanderers", "start": START, "books": {}}
    assert model.match_event("Man Utd", "Wolves", START, [ev]) is ev
    assert model.match_event("Man City", "Wolves", START, [ev]) is None
    assert model.match_event("Man Utd", "Wolves", START + 7200, [ev]) is None
    assert model.match_event("Man Utd", "Wolves", START, [ev, dict(ev)]) is None


# --- feeds ---

class Session:
    """Stands in for the network under the real betfairlightweight client."""

    def __init__(self, results):
        self.results, self.sent = results, []

    def post(self, url, data=None, headers=None, timeout=None):
        req = json.loads(data)
        self.sent.append(req)
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": self.results[req["method"].split("/")[-1]]})
        return type("R", (), {"status_code": 200, "content": body.encode(), "text": body})()


def real_client(results):
    import betfairlightweight

    s = Session(results)
    c = betfairlightweight.APIClient("u", "p", app_key="k", lightweight=True, session=s)
    c.set_session_token("t")
    return c, s


def test_real_client_cannot_bet():
    c, s = real_client({"placeOrders": {"status": "SUCCESS"}, "listMarketBook": []})
    feeds.Betfair(c, "LIVE")
    for call in (lambda: c.betting.place_orders("1.1", [{}]), lambda: c.betting.cancel_orders("1.1"),
                 lambda: c.betting.replace_orders("1.1", [{}]), lambda: c.betting.update_orders("1.1", [{}])):
        with pytest.raises(feeds.PaperOnlyError):
            call()
    assert s.sent == []


def test_real_client_parsing():
    c, s = real_client({
        "listMarketCatalogue": [{
            "marketId": "1.1", "marketStartTime": "2027-01-15T09:00:00.000Z",
            "description": {"marketBaseRate": 5.0}, "event": {"name": "Arsenal v Everton"},
            "competition": {"id": "1", "name": "English Premier League"},
            "runners": [{"runnerName": n, "selectionId": i} for i, n in ((1, "Arsenal"), (3, "Everton"), (2, "The Draw"))]}],
        "listMarketBook": [{
            "marketId": "1.1", "isMarketDataDelayed": True, "status": "OPEN", "inplay": False, "version": 7,
            "runners": [{"selectionId": 1, "status": "ACTIVE", "ex": {
                "availableToBack": [{"price": 2.2, "size": 50}], "availableToLay": []}}]}],
    })
    bf = feeds.Betfair(c, "LIVE")
    m = bf.markets(T0, 60)[0]
    assert m["commission"] == 0.05 and m["selections"] == {"home": 1, "draw": 2, "away": 3}
    b = bf.books(["1.1"])["1.1"]
    assert b["delayed"] is True and b["runners"][1]["back"] == [(2.2, 50)]
    assert s.sent[0]["params"]["filter"]["eventTypeIds"] == ["1"]
    assert s.sent[1]["params"]["priceProjection"]["virtualise"] is False


def test_odds_parser_drops_exchanges():
    mk = lambda k: {"key": k, "markets": [{"key": "h2h", "last_update": "2027-01-15T07:59:00Z", "outcomes": [
        {"name": "A", "price": 2}, {"name": "B", "price": 4}, {"name": "Draw", "price": 3.5}]}]}
    e = feeds.parse_odds([{"home_team": "A", "away_team": "B", "commence_time": "2027-01-15T09:00:00Z",
                           "bookmakers": [mk("pinnacle"), mk("betfair_ex_au"), mk("smarkets")]}])[0]
    assert list(e["books"]) == ["pinnacle"] and e["books"]["pinnacle"]["prices"] == [2, 3.5, 4]


# --- whole loop ---

class World:
    key_kind = "LIVE"

    def __init__(self, n=1, competition="English Premier League"):
        self.now, self.n, self.comp = T0, n, competition
        self.make = lambda mid: book(at=self.now)
        self.fetches = 0

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def markets(self, now, ahead):
        return [{"market_id": f"1.{i}", "event": f"Arsenal{i} v Everton{i}", "home": f"Arsenal{i}",
                 "away": f"Everton{i}", "competition": self.comp, "start": START, "commission": 0.05,
                 "selections": {"home": 1, "draw": 2, "away": 3}} for i in range(self.n)]

    def books(self, ids, prices=True):
        return {i: self.make(i) for i in ids}

    def events(self, sport):
        self.fetches += 1
        odds = [2.03, 3.75, 3.85]
        return [{"home": f"Arsenal{i}", "away": f"Everton{i}", "start": START,
                 "books": {k: {"prices": odds, "updated": self.now} for k in "abcd"}} for i in range(self.n)]


def make_bot(w, db=None, cfg=CFG, **kw):
    return bot.Bot(cfg, db or store.connect(":memory:"), w, w, clock=w.clock, sleep=w.sleep, **kw)


def one(b):
    return b.db.execute("SELECT * FROM orders").fetchone()


def closed(winner):
    b = book(status="CLOSED")
    for i, r in b["runners"].items():
        r["status"] = "WINNER" if i == winner else "LOSER"
    return b


def test_bet_close_and_settle():
    w = World()
    b = make_bot(w)
    b.cycle()
    o = one(b)
    assert (o["state"], o["matched"], o["evidence"], o["selection"]) == ("OPEN", 5, 1, "home")
    assert 5 <= o["fill_lag"] < 6
    b.cycle()
    assert b.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1  # never bets a market twice
    w.now = START - 60
    w.make = lambda mid: book(price=2.0, at=w.now)
    b.cycle()
    assert one(b)["close_prob"] is not None
    before = one(b)["close_at"]
    w.now = START + 60
    w.make = lambda mid: book(price=1.2, at=w.now, inplay=True)
    b.cycle()
    assert one(b)["close_at"] == before  # in-play prices never replace the final price
    w.now = START + 7000
    w.make = lambda mid: closed(1)
    b.cycle()
    o = one(b)
    assert (o["state"], o["outcome"], o["pnl"]) == ("SETTLED", "WIN", pytest.approx(5 * 1.2 * 0.95))


def test_delayed_data_is_never_evidence():
    w = World()
    w.make = lambda mid: book(at=w.now, delayed=True)
    b = make_bot(w)
    b.cycle()
    assert one(b)["matched"] == 5 and one(b)["evidence"] == 0
    r = report.build(b.db, CFG, b.cid)
    assert r["ignored_not_live_data"] == 1 and r["settled_bets"] == 0


def test_skips_uncovered_competition_and_stop_file(tmp_path):
    w = World(competition="Euroleague Basketball")
    b = make_bot(w)
    b.cycle()
    assert one(b) is None and w.fetches == 0
    stop = tmp_path / "STOP"
    stop.touch()
    b = make_bot(World(), stop_file=stop)
    b.cycle()
    assert one(b) is None


def test_restart_does_not_invent_a_fill():
    w = World()
    b = make_bot(w)
    b.sleep = lambda s: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        b.cycle()
    o = one(make_bot(w, db=b.db))
    assert (o["state"], o["matched"], o["evidence"]) == ("OPEN", 0, 0)


def test_unclear_result_goes_to_review_then_resolves():
    w = World()
    b = make_bot(w)
    b.cycle()
    w.now = START + 7000
    w.make = lambda mid: closed(winner=None)
    b.cycle()
    assert one(b)["state"] == "REVIEW"
    assert bot.resolve(b.db, one(b)["ref"], "VOID")
    assert one(b)["state"] == "VOID" and one(b)["pnl"] == 0


def test_odds_credit_cap():
    w = World()
    w.make = lambda mid: book(price=1.9, at=w.now)  # no value, so it keeps looking
    cfg = {**CFG, "odds_api": {**CFG["odds_api"], "daily_credits": 2, "min_refetch_seconds": 1}}
    b = make_bot(w, cfg=cfg)
    for _ in range(5):
        b.cycle()
        w.now += 10
    assert w.fetches == 2 and one(b) is None


# --- loss limits ---

def test_open_risk_capped_by_daily_limit():
    w = World(n=12)
    b = make_bot(w)
    b.cycle()
    at_risk = b.db.execute("SELECT SUM(matched) FROM orders").fetchone()[0]
    assert at_risk == 30  # 3% of $1,000, even if every bet loses
    assert b.db.execute("SELECT 1 FROM decisions WHERE reason='daily_loss_limit'").fetchone()


def add(db, i, pnl, at, state="SETTLED", stake=5, evidence=1, price=2.0, close=0.5, cid="c", matched=None):
    db.execute("INSERT INTO orders (ref,config_id,created,market_id,start,selection_id,limit_price,requested,matched,"
               "state,commission,evidence,close_prob,outcome,pnl,settled_at) VALUES (?,?,?,?,?,1,?,?,?,?,0.05,?,?,?,?,?)",
               (str(i), cid, at, str(i), at, price, stake, stake if matched is None else matched, state, evidence,
                close, "WIN" if pnl > 0 else "LOSS", pnl, at))


@pytest.mark.parametrize("losses,days_ago,reason", [
    ([-5] * 4, 0, "losing_streak_pause"), ([-5] * 4, 1, None),
    ([-30], 0, "daily_loss_limit"), ([-200], 30, "total_loss_limit"),
])
def test_limits(losses, days_ago, reason):
    db = store.connect(":memory:")
    now = store.day_start(T0) + 40000
    for i, p in enumerate(losses):
        add(db, i, p, now - days_ago * 86400 - i)
    assert store.risk_block(db, CFG, 5, now) == reason


def test_weekly_limit_and_total_stop_stays_on():
    db = store.connect(":memory:")
    monday = store.week_start(T0)
    now = monday + 3 * 86400 + 100
    for i in range(4):
        add(db, i, -19.5, monday + 100 + i)
    assert store.risk_block(db, CFG, 5, now) == "weekly_loss_limit"
    add(db, "x", -200, monday - 30 * 86400)
    add(db, "y", 500, monday - 29 * 86400)
    assert store.risk_block(db, CFG, 5, now + 30 * 86400) == "total_loss_limit"


# --- report ---

def test_no_edge_does_not_pass():
    db, rng = store.connect(":memory:"), random.Random(3)
    for i in range(1500):
        add(db, i, 4.75 if rng.random() < 0.5 else -5, T0 + i, close=0.5 + rng.gauss(0, 0.01))
    r = report.build(db, CFG, "c")
    assert r["verdict"].startswith("FAIL") and not r["checks"]["beats_final_price_after_commission"]


def test_real_edge_passes_and_settings_do_not_mix():
    db, rng = store.connect(":memory:"), random.Random(4)
    for i in range(400):
        add(db, i, 4.75 if rng.random() < 0.62 else -5, T0 + i, close=0.55 + rng.gauss(0, 0.02))
    assert report.build(db, CFG, "c")["verdict"].startswith("PASS")
    assert report.build(db, CFG, "other")["verdict"] == "NOT ENOUGH EVIDENCE"


def test_naive_result_shown_beside_real_one():
    db = store.connect(":memory:")
    add(db, 1, 0.0, T0, matched=0)
    db.execute("UPDATE orders SET outcome='WIN'")
    add(db, 2, -5, T0)
    r = report.build(db, CFG, "c")
    assert r["roi"] == -1 and r["naive_roi_if_every_bet_filled"] == pytest.approx(-0.025)
    assert "easy paper bot" in report.text(r)


def test_backtest_reads_csv(tmp_path):
    cols = ["FTR"] + [b + x for b in ("PS", "B365", "BW", "WH", "BFE", "BFEC") for x in "HDA"]
    books = ["2.03", "3.75", "3.85"] * 4
    rows = [["H", *books, "2.2", "3.6", "3.7", "2.1", "3.7", "3.8"], ["A", *books, "", "", "", "", "", ""]]
    (tmp_path / "x.csv").write_text("\n".join(",".join(r) for r in [cols, *rows]))
    r = backtest.run(tmp_path, CFG)
    assert (r["matches"], r["bets"]) == (1, 1)
    assert r["roi_at_listed_price"] == pytest.approx(1.128) and r["roi_at_final_price"] == pytest.approx(1.034)
