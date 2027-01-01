# PolyFlup Paper Bots

Clean local repo containing the PolyFlup paper-trading / research bot scripts, separated from runtime clutter and live-trading state.

## Betfair paper bot (`betfair_paper/`)

Paper only. It has no code to place bets, and every Betfair betting call except the two that read markets is blocked.
It replaces `betfair_native_paper.py`, which counted every bet as fully matched at the price shown.

**No edge is proven.** The bot tests one idea: back a soccer team when Betfair's price beats the average view of several
bookmakers by at least 2% after commission. Basketball can't appear, because only soccer is requested.

**First history test (2026-12-30): no support for the idea.** 3,599 matches gave only 42 bets. They returned +64%, but the
cautious estimate was -0.5%, and against Betfair's final price they were worth about -3% each after commission. Season
2026/27 gave no usable matches, because its files had too few of the bookmakers used here. Don't use this strategy with
real money.

**Racing history test (2026-12-30): nothing holds up.** Fourteen fixed ideas were tested on about 530,000 AU/NZ races from
2020 to November 2026. None passed the 2020-2025 stage. The best, backing underpriced places in harness racing, made +2.2%
(cautious estimate -0.4%), then lost 0.9% in 2026. Betfair's published ratings lost 8-10%. Adjusting these rules to fit the
results would make 2026 useless as a check.

A paper bet counts only if:

- a second price check, 5 seconds later, still shows the price (half the money shown is assumed to be gone)
- both checks used live data. A delayed key is fine for practice, but none of its bets count
- commission for that market is taken off

Setup: put these in `.env` (never in chat or git), then `pip install betfairlightweight`.

    BETFAIR_USERNAME=
    BETFAIR_PASSWORD=
    BETFAIR_APP_KEY_LIVE=     # or BETFAIR_APP_KEY_DELAY for practice
    ODDS_API_KEY=             # the-odds-api.com; settings assume 500 credits a month

| Command | What it does |
|---|---|
| `python -m betfair_paper markets` | Lists upcoming matches and whether each competition is covered. Check these names first: they were set without a login |
| `python -m betfair_paper run` | Runs the bot. Create `data/STOP` to stop new bets |
| `python -m betfair_paper report` | Shows the verdict |
| `python -m betfair_paper resolve --ref REF --outcome VOID` | Settles a bet whose result was unclear |
| `python -m betfair_paper download-history` then `backtest` | Tests the idea on past matches. This can rule it out, not prove it |
| `python -m betfair_paper download-racing` then `backtest-racing` | Tests 14 fixed racing ideas on Betfair's free AU/NZ results |

The verdict needs 300 settled bets, a profit after commission, and prices that reliably beat Betfair's final pre-match
price. Changing `config.json` starts a new test, so results from different settings never mix. Loss limits are enforced
from the bet log and assume every open bet loses.

Each bet stores its order books, delay, bookmaker prices and a `ref`, so a real bet can be compared with it later.

Tests: `python -m pytest tests`

## Share and crypto history tests (`share_test/`)

Rules were fixed before results were seen. Returns are in Australian dollars, after trading costs and an estimate of tax.

- **Shares, 1976-2023: none of six strategies beat simply holding.** All earned less after tax. Some trend rules had
  smaller falls, but not in both halves of the history. 2024 onward is untested, because the bank bill data stops there.
- **Crypto, 2014-2026: none of ten trend tests passed.** The closest was holding Bitcoin only above its 200-day average:
  43.0% a year after tax against 42.6% for holding, with a worst fall of 66% against 83%. The lead could be luck.

The crypto test charged 0.5% a trade. Kraken's entry fee is 0.8% since July 2026, which would probably erase that lead.

Run with `python -m share_test download` then `run`, and `python -m share_test.crypto download` then `run`.

### Bitcoin trend paper bot

`share_test/paper_btc.py` holds pretend Bitcoin only while its last daily close is above its 200-day average, starting
with a pretend $1,000. Buys and sells use Kraken's live Australian-dollar order book and its 0.8% fee. It has no account,
keys or order code.

GitHub runs it daily at about 10:20 am Brisbane time once it is on the main branch. Results go to the `paper-log` branch,
whose README shows the current position beside simply holding. To pause it, disable "Bitcoin paper bot" under Actions.

## US company news paper test (`news_test/`)

Tests whether AI, reading small US companies' evening announcements, can pick shares to buy, and
poor ones to short, that beat the market after costs. Pretend trades only, with no order code. The rules and the pass mark were fixed first: see `news_test/RULES.md`.

GitHub collects filings and works out finished trades each night, and Claude scores the filings before the market opens.
Results go to the `news-log` branch. It needs three repository secrets: `ALPACA_KEY_ID` and
`ALPACA_SECRET_KEY` from a free Alpaca paper-only account, and `SEC_USER_AGENT`, a contact name and email that the US
regulator requires from scripts. To pause it, disable "US news paper test" under Actions.

## What’s in here

- Betfair paper trading runners and settlement scripts
- Reporting / evaluation scripts
- Signal scanning helpers
- Minimal supporting scripts and selected notes

## What’s intentionally excluded

- Secrets (`.env`)
- Local databases (`*.db`, `*.sqlite`)
- Logs and transient outputs
- UI app and unrelated runtime clutter
- Existing upstream git history/remote

## Source

Extracted from the local working tree at `~/clawd/polyflup` so Claude can work in a cleaner repo and push it to GitHub later.

## Next sensible steps

1. Review file selection
2. Add a proper project structure / tests
3. Create a new GitHub repo
4. Add that repo as `origin`
5. Commit and push
