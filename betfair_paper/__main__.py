from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path

from betfairlightweight.exceptions import LoginError

from . import backtest, racing, report, store
from .bot import Bot, resolve
from .feeds import Betfair, OddsApi, load_env

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def main() -> None:
    ap = argparse.ArgumentParser(prog="betfair_paper", description="Paper-only Betfair bot")
    ap.add_argument("command", choices=["run", "report", "markets", "download-history", "backtest", "download-racing", "backtest-racing", "resolve"])
    ap.add_argument("--config", type=Path, default=Path(__file__).with_name("config.json"))
    ap.add_argument("--db", type=Path, default=DATA / "betfair_paper.db")
    ap.add_argument("--history", type=Path, default=DATA / "history")
    ap.add_argument("--seasons", nargs="+", default=["2425", "2526", "2627"])
    ap.add_argument("--ref", help="bet to resolve by hand")
    ap.add_argument("--outcome", choices=["WIN", "LOSS", "VOID"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cfg = json.loads(a.config.read_text(encoding="utf-8"))
    load_env(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    if a.command == "download-history":
        backtest.download(a.history, a.seasons)
    elif a.command == "backtest":
        print(json.dumps(backtest.run(a.history, cfg), indent=2))
    elif a.command == "download-racing":
        print("\n".join(racing.download(DATA / "racing")))
    elif a.command == "backtest-racing":
        print(json.dumps(racing.run(DATA / "racing"), indent=2))
    elif a.command == "report":
        r = report.build(store.connect(a.db), cfg, store.config_id(cfg))
        print(json.dumps(r, indent=2) if a.json else report.text(r))
    elif a.command == "resolve":
        if not (a.ref and a.outcome):
            ap.error("resolve needs --ref and --outcome")
        print("updated" if resolve(store.connect(a.db), a.ref, a.outcome) else "no bet with that ref needs review")
    elif a.command == "markets":
        for m in Betfair().markets(time.time(), 24 * 60):
            print("yes" if m["competition"] in cfg["competitions"] else "no ", m["competition"], "|", m["event"])
    else:
        bf = Betfair()
        if bf.key_kind != "LIVE":
            logging.warning("Delayed key: this is practice only. No result will count as evidence.")
        bot = Bot(cfg, store.connect(a.db), bf, OddsApi(cfg["odds_api"]["bookmakers"]), DATA / "STOP")
        failures = 0
        while True:
            try:
                bot.cycle()
                failures = 0
            except LoginError:  # retrying a bad login could lock the account
                raise SystemExit("Betfair refused the login. Check the details in .env, then start again.") from None
            except Exception as e:  # type only, so no key or password reaches the log
                failures += 1
                logging.error("cycle failed: %s", type(e).__name__)
                bf.client.client_logout()
            time.sleep(min(30 * 2**failures, 900))


if __name__ == "__main__":
    main()
