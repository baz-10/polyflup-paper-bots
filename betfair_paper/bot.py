"""The paper-trading loop."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from . import fills, model, store


class Bot:
    def __init__(self, cfg: dict, db, betfair, odds, stop_file: Path | None = None,
                 clock=time.time, sleep=time.sleep):
        self.cfg, self.db, self.bf, self.odds = cfg, db, betfair, odds
        self.stop_file, self.clock, self.sleep = stop_file, clock, sleep
        self.cid = store.config_id(cfg)
        self.cache: dict[str, tuple[float, list[dict]]] = {}
        self.catalogue: tuple[float, list[dict]] = (0.0, [])
        # A bet interrupted by a crash was never checked, so it was never matched.
        db.execute("UPDATE orders SET state='OPEN', fill_reason='interrupted', "
                   "evidence_note='interrupted' WHERE state='PENDING'")
        db.commit()

    def cycle(self) -> None:
        self.settle()
        self.record_closing()
        if not (self.stop_file and self.stop_file.exists()):
            self.enter()

    # --- entering bets -------------------------------------------------

    def _note(self, m, sel, price, edge, reason) -> None:
        self.db.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?,?)",
                        (self.clock(), m["market_id"], m["event"], sel, price, edge, reason))
        self.db.commit()

    def _bookmaker_events(self, sport: str) -> list[dict]:
        now, o = self.clock(), self.cfg["odds_api"]
        fetched, events = self.cache.get(sport, (0.0, []))
        if now - fetched < o["min_refetch_seconds"]:
            return events
        used = self.db.execute("SELECT COUNT(*) FROM credits WHERE ts>=?", (store.day_start(now),)).fetchone()[0]
        if used >= o["daily_credits"]:
            return events
        self.db.execute("INSERT INTO credits VALUES (?,?)", (now, sport))
        self.db.commit()
        self.cache[sport] = (now, events)  # a failed call still waits before retrying
        events = self.odds.events(sport)
        self.cache[sport] = (now, events)
        return events

    def enter(self) -> None:
        now, cfg = self.clock(), self.cfg
        lo, hi = cfg["entry_window_minutes"]
        if now - self.catalogue[0] > 300:
            self.catalogue = (now, self.bf.markets(now, hi + 5))
        done = {r[0] for r in self.db.execute("SELECT market_id FROM orders")}
        todo = [m for m in self.catalogue[1]
                if lo * 60 <= m["start"] - now <= hi * 60
                and m["competition"] in cfg["competitions"] and m["market_id"] not in done]
        priced = []
        for m in todo:
            events = self._bookmaker_events(cfg["competitions"][m["competition"]])
            e = model.match_event(m["home"], m["away"], m["start"], events)
            if not e:
                self._note(m, None, None, None, "no_bookmaker_match")
                continue
            fresh = {k: b for k, b in e["books"].items()
                     if 0 <= self.clock() - b["updated"] <= cfg["max_odds_age_seconds"]}
            if len(fresh) < cfg["min_books"]:
                self._note(m, None, None, None, "too_few_fresh_bookmakers")
                continue
            priced.append((m, fresh))
        books = self.bf.books([m["market_id"] for m, _ in priced]) if priced else {}
        orders = [o for m, fresh in priced if (o := self._signal(m, fresh, books.get(m["market_id"])))]
        if orders:
            self._fill(orders)

    def _signal(self, m: dict, fresh: dict, book: dict | None) -> dict | None:
        cfg = self.cfg
        bad = fills.tradeable(book)
        if bad:
            self._note(m, None, None, None, bad)
            return None
        probs = model.consensus([b["prices"] for b in fresh.values()])
        commission = m["commission"] if m["commission"] is not None else cfg["fallback_commission"]
        best = None
        for sel, prob in zip(("home", "draw", "away"), probs):
            r = book["runners"].get(m["selections"][sel])
            if not r or r["status"] != "ACTIVE" or not r["back"]:
                continue
            price = r["back"][0][0]
            edge = model.ev(prob, price, commission)
            if cfg["min_price"] <= price <= cfg["max_price"] and (best is None or edge > best[3]):
                best = (sel, price, prob, edge)
        if not best:
            self._note(m, None, None, None, "no_price_in_range")
            return None
        sel, price, prob, edge = best
        now = self.clock()
        reason = None
        if edge < cfg["min_edge"]:
            reason = "edge_too_small"
        elif edge > cfg["max_edge"]:
            reason = "edge_too_big_probably_bad_data"
        else:
            reason = store.risk_block(self.db, cfg, cfg["stake_aud"], now)
        if reason:
            self._note(m, sel, price, edge, reason)
            return None
        o = {"ref": "paper-" + uuid.uuid4().hex[:20], "sid": m["selections"][sel], "market_id": m["market_id"],
             "price": price, "book": book, "at": now}
        self.db.execute(
            "INSERT INTO orders (ref,config_id,created,market_id,event,competition,start,selection_id,selection,"
            "limit_price,requested,state,model_prob,model_edge,commission,signal_book,odds) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,'PENDING',?,?,?,?,?)",
            (o["ref"], self.cid, now, m["market_id"], m["event"], m["competition"], m["start"], o["sid"], sel,
             price, cfg["stake_aud"], prob, edge, commission, json.dumps(book), json.dumps(fresh)))
        self.db.commit()
        self._note(m, sel, price, edge, "order")
        return o

    def _fill(self, orders: list[dict]) -> None:
        cfg = self.cfg
        wait = max(o["at"] for o in orders) + cfg["fill_delay_seconds"] - self.clock()
        if wait > 0:
            self.sleep(wait + 0.05)
        later = self.bf.books([o["market_id"] for o in orders])
        for o in orders:
            b = later.get(o["market_id"])
            matched, reason = fills.simulate(o["price"], cfg["stake_aud"], o["sid"], o["book"], b, o["at"], cfg)
            quality = [fills.data_quality(x, self.bf.key_kind, cfg) if x else "NO_DATA" for x in (o["book"], b)]
            bad = next((q for q in quality if q != "LIVE"), None)
            self.db.execute(
                "UPDATE orders SET state='OPEN', matched=?, fill_reason=?, fill_lag=?, fill_book=?, evidence=?, "
                "evidence_note=? WHERE ref=?",
                (matched, reason, b["requested_at"] - o["at"] if b else None, json.dumps(b), int(bad is None),
                 bad or "LIVE", o["ref"]))
        self.db.commit()

    # --- after the bet ---------------------------------------------------

    def record_closing(self) -> None:
        """Keep the last pre-match price for every bet, including missed ones."""
        now, window = self.clock(), self.cfg["closing_window_minutes"] * 60
        rows = self.db.execute(
            "SELECT ref, market_id, selection_id FROM orders WHERE state='OPEN' AND start-?<=? AND start+1800>?",
            (now, window, now)).fetchall()
        if not rows:
            return
        books = self.bf.books([r["market_id"] for r in rows])
        for r in rows:
            b = books.get(r["market_id"])
            if fills.tradeable(b) or fills.data_quality(b, self.bf.key_kind, self.cfg) != "LIVE":
                continue
            probs = model.midpoint_probs(b)
            if probs and r["selection_id"] in probs:
                self.db.execute("UPDATE orders SET close_at=?, close_book=?, close_prob=? WHERE ref=?",
                                (b["received_at"], json.dumps(b), probs[r["selection_id"]], r["ref"]))
        self.db.commit()

    def settle(self) -> None:
        now = self.clock()
        rows = self.db.execute("SELECT * FROM orders WHERE state='OPEN' AND start+5400<?", (now,)).fetchall()
        if not rows:
            return
        books = self.bf.books([r["market_id"] for r in rows], prices=False)
        for r in rows:
            b = books.get(r["market_id"])
            if not b or b["status"] != "CLOSED":
                if now - r["start"] > 3 * store.DAY:
                    self._finish(r, "REVIEW", None, None, now)
                continue
            statuses = {s: x["status"] for s, x in b["runners"].items()}
            mine = statuses.get(r["selection_id"])
            if all(s == "REMOVED" for s in statuses.values()) or mine == "REMOVED":
                self._finish(r, "VOID", "VOID", 0.0, now)
            elif list(statuses.values()).count("WINNER") != 1 or mine not in ("WINNER", "LOSER"):
                self._finish(r, "REVIEW", None, None, now)
            else:
                won = mine == "WINNER"
                self._finish(r, "SETTLED", "WIN" if won else "LOSS",
                             profit(r["matched"], r["limit_price"], r["commission"], won), now)
        self.db.commit()

    def _finish(self, r, state, outcome, pnl, now) -> None:
        self.db.execute("UPDATE orders SET state=?, outcome=?, pnl=?, settled_at=? WHERE ref=?",
                        (state, outcome, pnl, now, r["ref"]))


def profit(stake: float, price: float, commission: float, won: bool) -> float:
    return round(stake * (price - 1) * (1 - commission) if won else -stake, 4)


def resolve(db, ref: str, outcome: str) -> bool:
    """Settle a bet by hand after its market closed without a clear result."""
    r = db.execute("SELECT * FROM orders WHERE ref=? AND state='REVIEW'", (ref,)).fetchone()
    if not r:
        return False
    pnl = 0.0 if outcome == "VOID" else profit(r["matched"], r["limit_price"], r["commission"], outcome == "WIN")
    db.execute("UPDATE orders SET state=?, outcome=?, pnl=? WHERE ref=?",
               ("VOID" if outcome == "VOID" else "SETTLED", outcome, pnl, ref))
    db.commit()
    return True
