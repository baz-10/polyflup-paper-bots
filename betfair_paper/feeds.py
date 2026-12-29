"""Read-only data feeds: Betfair prices and The Odds API bookmaker prices."""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ALLOWED = {"SportsAPING/v1.0/listMarketCatalogue", "SportsAPING/v1.0/listMarketBook"}


def load_env(path: Path) -> None:
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def epoch(iso: str) -> float:
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


class PaperOnlyError(RuntimeError):
    pass


def lock_read_only(client):
    """Refuse every Betfair betting call except the two that read markets."""
    real = client.betting.request

    def guarded(method=None, params=None, session=None):
        if method not in ALLOWED:
            raise PaperOnlyError(f"paper-only bot: {method} is blocked")
        return real(method, params, session)

    client.betting.request = guarded
    return client


class Betfair:
    def __init__(self, client=None, key_kind: str | None = None):
        if client is None:
            import betfairlightweight

            user, pw = os.getenv("BETFAIR_USERNAME"), os.getenv("BETFAIR_PASSWORD")
            live, delay = os.getenv("BETFAIR_APP_KEY_LIVE"), os.getenv("BETFAIR_APP_KEY_DELAY")
            if not (user and pw and (live or delay)):
                raise RuntimeError("Set BETFAIR_USERNAME, BETFAIR_PASSWORD and an app key in .env")
            client = betfairlightweight.APIClient(user, pw, app_key=live or delay, lightweight=True)
            key_kind = "LIVE" if live else "DELAYED"
        self.client = lock_read_only(client)
        self.key_kind = key_kind or "UNKNOWN"

    def _login(self) -> None:
        if self.client.session_expired:
            self.client.login_interactive()

    def markets(self, now: float, minutes_ahead: float) -> list[dict]:
        """Upcoming soccer Match Odds markets. Soccer only, so basketball can't appear."""
        self._login()

        def iso(t):
            return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        rows = self.client.betting.list_market_catalogue(
            filter={
                "eventTypeIds": ["1"], "marketTypeCodes": ["MATCH_ODDS"],
                "marketStartTime": {"from": iso(now), "to": iso(now + minutes_ahead * 60)},
            },
            market_projection=["RUNNER_DESCRIPTION", "EVENT", "MARKET_START_TIME",
                               "COMPETITION", "MARKET_DESCRIPTION"],
            sort="FIRST_TO_START", max_results=100, lightweight=True,
        )
        out = []
        for m in rows:
            runners = {r["runnerName"]: r["selectionId"] for r in m.get("runners", [])}
            draw = runners.pop("The Draw", None)
            teams = m.get("event", {}).get("name", "").split(" v ")
            if draw is None or len(runners) != 2 or len(teams) != 2:
                continue
            home, away = (t.strip() for t in teams)
            if home not in runners or away not in runners:
                continue
            rate = (m.get("description") or {}).get("marketBaseRate")
            out.append({
                "market_id": m["marketId"], "event": m["event"]["name"], "home": home, "away": away,
                "competition": (m.get("competition") or {}).get("name", ""),
                "start": epoch(m["marketStartTime"]),
                "commission": rate / 100 if rate is not None else None,
                "selections": {"home": runners[home], "draw": draw, "away": runners[away]},
            })
        return out

    def books(self, market_ids: list[str], prices: bool = True) -> dict[str, dict]:
        """Snapshots with real money only (no Betfair-derived 'virtual' prices)."""
        out = {}
        for i in range(0, len(market_ids), 20):
            self._login()
            sent = time.time()
            kw = {}
            if prices:
                kw["price_projection"] = {"priceData": ["EX_BEST_OFFERS"], "virtualise": False,
                                          "rolloverStakes": False}
            rows = self.client.betting.list_market_book(market_ids[i:i + 20], lightweight=True, **kw)
            got = time.time()
            for b in rows:
                out[b["marketId"]] = {
                    "requested_at": sent, "received_at": got, "elapsed": got - sent,
                    "delayed": b.get("isMarketDataDelayed"), "status": b.get("status"),
                    "inplay": b.get("inplay"), "version": b.get("version"),
                    "runners": {
                        r["selectionId"]: {
                            "status": r.get("status"),
                            "back": [(x["price"], x["size"]) for x in r.get("ex", {}).get("availableToBack", [])],
                            "lay": [(x["price"], x["size"]) for x in r.get("ex", {}).get("availableToLay", [])],
                        } for r in b.get("runners", [])
                    },
                }
        return out


class OddsApi:
    URL = "https://api.the-odds-api.com/v4/sports/{}/odds?{}"

    def __init__(self, bookmakers: list[str], key: str | None = None):
        self.key = key or os.getenv("ODDS_API_KEY")
        if not self.key:
            raise RuntimeError("Set ODDS_API_KEY in .env")
        self.bookmakers = bookmakers

    def events(self, sport: str) -> list[dict]:
        q = urllib.parse.urlencode({"bookmakers": ",".join(self.bookmakers), "markets": "h2h",
                                    "oddsFormat": "decimal", "dateFormat": "iso"})
        req = urllib.request.Request(self.URL.format(sport, q), headers={"x-api-key": self.key})
        with urllib.request.urlopen(req, timeout=15) as r:
            return parse_odds(json.load(r))


def parse_odds(rows: list[dict]) -> list[dict]:
    from .model import EXCHANGES

    out = []
    for e in rows:
        books = {}
        for b in e.get("bookmakers", []):
            if b["key"].startswith(EXCHANGES):
                continue  # Betfair must not be used to judge Betfair
            for m in b.get("markets", []):
                p = {o["name"]: float(o["price"]) for o in m.get("outcomes", [])}
                trio = [p.get(e["home_team"]), p.get("Draw"), p.get(e["away_team"])]
                updated = m.get("last_update") or b.get("last_update")
                if m["key"] == "h2h" and updated and all(x and x > 1 for x in trio):
                    books[b["key"]] = {"prices": trio, "updated": epoch(updated)}
        out.append({"home": e["home_team"], "away": e["away_team"],
                    "start": epoch(e["commence_time"]), "books": books})
    return out
