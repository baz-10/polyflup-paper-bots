"""Paper test: AI scores small US companies' evening announcements. Rules are in RULES.md.

    python -m news_test.bot nightly LOG_FOLDER            settle finished trades, then collect tonight's filings
    python -m news_test.bot score LOG_FOLDER DATE SCORES  save scores ({"filing number": [score, "reason"], ...})
    python -m news_test.bot check-sec                     read a few real filings and print them, saving nothing
    python -m news_test.bot check-prices                  read a few real prices, saving nothing

It has no order code. Prices need a free Alpaca paper-only key in ALPACA_KEY_ID and ALPACA_SECRET_KEY,
and the US regulator needs a contact name and email in SEC_USER_AGENT.
Only percentages are logged, never the prices themselves, because the log is public.
"""
from __future__ import annotations

import csv
import hashlib
import html
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
MIN_PRICE, MIN_TRADED, MAX_TRADED = 2.0, 1e6, 25e6
MAX_FILINGS, MAX_CHARS = 30, 6000
MIN_SCORE, MAX_BUYS = 60, 3
STAKE, FEE, SLIP, MAX_SPREAD = 650.0, 1.0, 0.0005, 0.015
HOLD_DAYS, EXIT_TRIES = 5, 10
NEED_BUYS, NEED_EVENINGS, TIME_LIMIT = 150, 60, timedelta(days=274)
FIELDS = ["evening", "filing", "ticker", "score", "buy", "status", "net_pct", "iwm_pct", "excess_pct", "spread_pct"]


# ---- fetching ----

def fetch(url: str, headers: dict, limit: int | None = None) -> bytes:
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                return r.read(limit) if limit else r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(5 * 2 ** attempt)
    raise AssertionError("unreachable")


class Sec:
    """The US regulator's public filings. Its limit is 10 requests a second; this stays near 5."""
    def __init__(self):
        contact = os.environ.get("SEC_USER_AGENT")
        if not contact:
            raise SystemExit("SEC_USER_AGENT is not set. The regulator refuses scripts that don't give a name and email")
        self.headers = {"User-Agent": contact}
        self.last = 0.0

    def get(self, url: str, limit: int | None = None) -> bytes:
        time.sleep(max(0.0, self.last + 0.2 - time.monotonic()))
        self.last = time.monotonic()
        return fetch(url, self.headers, limit)

    def companies(self) -> dict[str, tuple[int, str]]:
        """Ticker -> (company number, name). Uses the first plain ticker for each company."""
        body = json.loads(self.get("https://www.sec.gov/files/company_tickers_exchange.json"))
        col = {name: i for i, name in enumerate(body["fields"])}
        out, seen = {}, set()
        for row in body["data"]:
            cik, ticker = row[col["cik"]], row[col["ticker"]] or ""
            if row[col["exchange"]] in ("Nasdaq", "NYSE") and cik not in seen and re.fullmatch(r"[A-Z]{1,5}", ticker):
                seen.add(cik)
                out[ticker] = (cik, row[col["name"]])
        return out

    def recent(self, cik: int) -> dict:
        return json.loads(self.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))["filings"]["recent"]

    def filing(self, cik: int, number: str) -> str:
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{number.replace('-', '')}/{number}.txt"
        return self.get(url, 3_000_000).decode("utf-8", "replace")


class Prices:
    """Alpaca's free history of all US exchanges. It must be at least 15 minutes old, which suits a nightly job."""
    def __init__(self):
        key, secret = os.environ.get("ALPACA_KEY_ID"), os.environ.get("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise SystemExit("ALPACA_KEY_ID and ALPACA_SECRET_KEY are not set, so there are no prices to use")
        self.headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}

    def get(self, kind: str, **params) -> dict:
        out: dict[str, list] = {}
        pages = params.pop("pages", True)
        params["feed"] = "sip"
        while True:
            time.sleep(0.35)  # the free limit is 200 requests a minute
            body = json.loads(fetch(f"https://data.alpaca.markets/v2/stocks/{kind}?" + urllib.parse.urlencode(params),
                                    self.headers))
            for symbol, rows in (body.get(kind) or {}).items():
                out.setdefault(symbol, []).extend(rows)
            if not pages or not body.get("next_page_token"):
                return out
            params["page_token"] = body["next_page_token"]

    def daily(self, symbols: list[str], start: date, end: datetime, adjustment: str = "raw") -> dict[str, dict[date, dict]]:
        out = {}
        for i in range(0, len(symbols), 200):
            got = self.get("bars", symbols=",".join(symbols[i:i + 200]), timeframe="1Day", start=start.isoformat(),
                           end=stamp(end), adjustment=adjustment, limit=10000)
            for symbol, bars in got.items():
                out[symbol] = {parse_time(b["t"]).astimezone(NY).date(): b for b in bars}
        return out

    def quote(self, symbol: str, at: datetime) -> tuple[float, float] | None:
        """Best bid and offer across exchanges standing at that moment, or None if there wasn't a two-sided market."""
        rows = self.get("quotes", symbols=symbol, start=stamp(at - timedelta(minutes=30)), end=stamp(at),
                        sort="desc", limit=100, pages=False).get(symbol, [])
        return next(((q["bp"], q["ap"]) for q in rows if 0 < q["bp"] < q["ap"]), None)


def stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---- collecting ----

def target_evening(now: datetime) -> date:
    """The latest weekday whose 10 pm in New York has passed."""
    local = now.astimezone(NY)
    day = local.date() if local.hour >= 22 else local.date() - timedelta(days=1)
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day


def small_companies(bars: dict[str, dict[date, dict]], today: date) -> list[str]:
    out = []
    for symbol, days in bars.items():
        if len(days) < 10 or max(days) < today - timedelta(days=5):
            continue
        traded = statistics.median(b["c"] * b["v"] for b in days.values())
        if days[max(days)]["c"] >= MIN_PRICE and MIN_TRADED <= traded <= MAX_TRADED:
            out.append(symbol)
    return sorted(out)


def possible_filings(recent: dict, evening: date) -> list[str]:
    """8-Ks that could fall in the window. The listed time's zone is unclear, so the filing itself is checked later."""
    low = datetime.combine(evening, datetime.min.time()) + timedelta(hours=15)
    high = low + timedelta(hours=13)
    return [number for number, form, accepted in zip(recent["accessionNumber"], recent["form"], recent["acceptanceDateTime"])
            if form == "8-K" and low <= datetime.fromisoformat(accepted[:19]) <= high]


def read_filing(text: str) -> tuple[datetime, str] | None:
    """(New York acceptance time, press release text), or None without a readable release."""
    accepted = re.search(r"<ACCEPTANCE-DATETIME>\s*(\d{14})", text)
    if not accepted:
        return None
    for doc in text.split("<DOCUMENT>")[1:]:
        kind = re.search(r"<TYPE>([^\s<]+)", doc)
        body = re.search(r"<TEXT>(.*?)(</TEXT>|$)", doc, re.S)
        if not kind or not kind[1].upper().startswith("EX-99") or not body or body[1].lstrip().startswith("<PDF>"):
            continue
        plain = re.sub(r"(?is)<(script|style|ix:header)\b.*?</\1>", " ", body[1])
        plain = re.sub(r"(?i)</?(p|div|tr|br|li|h\d)\b[^>]*>", "\n", plain)
        plain = html.unescape(re.sub(r"<[^>]+>", " ", plain))
        plain = re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", plain)).strip()
        if len(plain) >= 300:
            return datetime.strptime(accepted[1], "%Y%m%d%H%M%S"), plain[:MAX_CHARS]
    return None


def collect(folder: Path, now: datetime, sec: Sec, prices: Prices) -> str:
    evening = target_evening(now)
    name = f"{evening}.json"
    if (folder / "pending" / name).exists() or (folder / "scored" / name).exists():
        return f"{evening}: already collected"
    companies = sec.companies()
    bars = prices.daily(list(companies), evening - timedelta(days=30), min(now - timedelta(minutes=20),
                        datetime(evening.year, evening.month, evening.day, 22, tzinfo=NY)))
    small = small_companies(bars, evening)
    found, failed = [], 0
    for ticker in small:
        cik, company = companies[ticker]
        try:
            found += [(number, ticker, cik, company) for number in possible_filings(sec.recent(cik), evening)]
        except (urllib.error.HTTPError, KeyError, ValueError):
            failed += 1
    if not small or failed > len(small) * 0.05:
        raise RuntimeError(f"filings could not be read for {failed} of {len(small)} companies, so nothing was collected")
    found.sort(key=lambda f: hashlib.sha256(f[0].encode()).hexdigest())
    filings = []
    for number, ticker, cik, company in found:
        if len(filings) == MAX_FILINGS:
            break
        got = read_filing(sec.filing(cik, number))
        if got and got[0].date() == evening and 16 <= got[0].hour < 22:
            filings.append({"filing": number, "ticker": ticker, "company": company,
                            "accepted": got[0].isoformat(), "text": got[1]})
    save(folder / "pending" / name, {"evening": str(evening), "collected_at": stamp(now),
                                     "companies_checked": len(small), "filings": filings})
    return f"{evening}: {len(filings)} filings from {len(small)} small companies"


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


# ---- scoring ----

def score(folder: Path, evening: str, scores: dict, now: datetime) -> str:
    date.fromisoformat(evening)
    source = folder / "pending" / f"{evening}.json"
    filings = json.loads(source.read_text(encoding="utf-8"))["filings"]
    if set(scores) != {f["filing"] for f in filings}:
        raise SystemExit("the scores must cover exactly the filings that are waiting")
    rows = []
    for f in filings:
        value, reason = scores[f["filing"]]
        if type(value) is not int or not -100 <= value <= 100:
            raise SystemExit(f"{f['filing']}: a score must be a whole number from -100 to 100")
        rows.append({"filing": f["filing"], "ticker": f["ticker"], "score": value, "reason": str(reason)[:200]})
    order = sorted(rows, key=lambda r: (-r["score"], hashlib.sha256(r["filing"].encode()).hexdigest()))
    buys = {r["filing"] for r in order[:MAX_BUYS] if r["score"] >= MIN_SCORE}
    for r in rows:
        r["buy"] = r["filing"] in buys
    save(folder / "scored" / f"{evening}.json", {"evening": evening, "scored_at": stamp(now), "filings": rows})
    source.unlink()
    return f"{evening}: scored {len(rows)}, pretend buys: {', '.join(r['ticker'] for r in rows if r['buy']) or 'none'}"


# ---- settling ----

def ten_am(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 10, tzinfo=NY)


def settle_one(row: dict, scored_at: datetime, days: list[date], now: datetime, prices: Prices) -> dict | None:
    """The finished result for one filing, or None while it's still running. `days` are trading days after the evening."""
    ready = [d for d in days if ten_am(d) <= now - timedelta(minutes=20)]
    if not ready:
        return None
    if scored_at > ten_am(ready[0]) - timedelta(minutes=10):
        return {"status": "scored too late"}
    if len(ready) <= HOLD_DAYS:
        return None
    ticker, start = row["ticker"], ready[0]
    entry = prices.quote(ticker, ten_am(start))
    if not entry:
        return {"status": "no price to buy at"}
    bid, ask = entry
    spread = (ask - bid) / ((ask + bid) / 2)
    if spread > MAX_SPREAD:
        return {"status": "gap too wide", "spread_pct": round(spread * 100, 3)}
    tries = ready[HOLD_DAYS:HOLD_DAYS + EXIT_TRIES]
    end, leave = next(((d, q) for d in tries if (q := prices.quote(ticker, ten_am(d)))), (None, None))
    if not leave and len(tries) < EXIT_TRIES:
        return None
    shares = (STAKE - FEE) / (ask * (1 + SLIP))
    if leave:
        money = shares * share_split(ticker, start, end, now, prices) * leave[0] * (1 - SLIP) - FEE
    else:
        end, money = tries[-1], 0.0
    fund = [prices.quote("IWM", ten_am(d)) for d in (start, end)]
    if not all(fund):
        raise RuntimeError(f"no IWM price for {start} or {end}")
    iwm = sum(fund[1]) / sum(fund[0]) - 1
    net = money / STAKE - 1
    return {"status": "finished" if leave else "no buyers, total loss", "net_pct": round(net * 100, 3),
            "iwm_pct": round(iwm * 100, 3), "excess_pct": round((net - iwm) * 100, 3),
            "spread_pct": round(spread * 100, 3)}


def share_split(ticker: str, start: date, end: date, now: datetime, prices: Prices) -> float:
    """How many shares one share became between the two days."""
    until = min(now - timedelta(minutes=20), ten_am(end) + timedelta(hours=12))
    raw, adjusted = (prices.daily([ticker], start, until, a).get(ticker, {}) for a in ("raw", "split"))
    if any(d not in b for d in (start, end) for b in (raw, adjusted)):
        raise RuntimeError(f"{ticker}: can't check for a share split between {start} and {end}")
    return (raw[start]["c"] / adjusted[start]["c"]) / (raw[end]["c"] / adjusted[end]["c"])


def settle(folder: Path, now: datetime, prices: Prices) -> int:
    log = folder / "results.csv"
    rows = read_results(folder)
    done = {r["filing"] for r in rows}
    waiting = []
    for path in sorted((folder / "scored").glob("*.json")):
        batch = json.loads(path.read_text(encoding="utf-8"))
        waiting += [(batch, f) for f in batch["filings"] if f["filing"] not in done]
    if not waiting:
        return 0
    first = date.fromisoformat(waiting[0][0]["evening"])
    days = sorted(prices.daily(["SPY"], first, now - timedelta(minutes=20)).get("SPY", {}))
    new = []
    for batch, f in waiting:
        evening = date.fromisoformat(batch["evening"])
        try:
            result = settle_one(f, parse_time(batch["scored_at"]), [d for d in days if d > evening], now, prices)
        except RuntimeError as e:
            print(f"will retry: {e}")
            continue
        if result:
            new.append({**dict.fromkeys(FIELDS, ""), "evening": batch["evening"], "filing": f["filing"],
                        "ticker": f["ticker"], "score": f["score"], "buy": "yes" if f["buy"] else "no", **result})
    if new:
        folder.mkdir(parents=True, exist_ok=True)
        with open(log, "a", newline="", encoding="utf-8") as out:
            w = csv.DictWriter(out, FIELDS)
            if not rows:
                w.writeheader()
            w.writerows(new)
    return len(new)


def read_results(folder: Path) -> list[dict]:
    log = folder / "results.csv"
    if not log.exists():
        return []
    with open(log, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---- reporting ----

def t_score(values: list[float]) -> float:
    if len(values) < 2 or not (spread := statistics.stdev(values)):
        return 0.0
    return statistics.mean(values) / (spread / len(values) ** 0.5)


def verdict(results: list[dict], evenings: list[str], today: date) -> str:
    """Judged once, on the trades up to the first evening that meets both minimums, whatever happens later."""
    buys = sorted((r for r in results if r["buy"] == "yes" and r["excess_pct"] != ""), key=lambda r: r["evening"])
    for evening in sorted(evenings):
        group = [r for r in buys if r["evening"] <= evening]
        if len(group) >= NEED_BUYS and sum(e <= evening for e in evenings) >= NEED_EVENINGS:
            if date.fromisoformat(evening) - date.fromisoformat(min(evenings)) > TIME_LIMIT:
                break
            excess = [float(r["excess_pct"]) for r in group]
            weeks: dict[tuple, list[float]] = {}
            for r, x in zip(group, excess):
                weeks.setdefault(date.fromisoformat(r["evening"]).isocalendar()[:2], []).append(x)
            t = t_score([statistics.mean(w) for w in weeks.values()])
            without_best = statistics.mean(sorted(excess)[:-3])
            passed = statistics.mean(excess) > 0 and t >= 2 and without_best > 0
            return (f"**{'PASSED' if passed else 'FAILED'}** on {len(group)} buys: {statistics.mean(excess):+.2f}% a trade "
                    f"against IWM, t-score {t:.1f}, {without_best:+.2f}% without the three best")
    if evenings and today - date.fromisoformat(min(evenings)) > TIME_LIMIT + timedelta(days=30):
        return "**Ended without a pass:** not enough trades in nine months"
    return f"too early to say ({len(buys)} of {NEED_BUYS} finished buys, {len(evenings)} of {NEED_EVENINGS} finished evenings)"


def status(folder: Path, today: date) -> str:
    results = read_results(folder)
    scored = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((folder / "scored").glob("*.json"))}
    priced = [r for r in results if r["excess_pct"] != ""]
    buys = [r for r in priced if r["buy"] == "yes"]
    done = {r["filing"] for r in results}
    running = [(e, f["ticker"], f["score"]) for e, b in scored.items() for f in b["filings"]
               if f["buy"] and f["filing"] not in done]
    settled = [e for e, b in scored.items() if all(f["filing"] in done for f in b["filings"])]
    lines = ["# US company news paper test", "", "Pretend money only. Nothing here is a real trade.", "",
             f"- **Verdict:** {verdict(results, settled, today)}"]
    if buys:
        lines += [f"- **Average finished buy:** {statistics.mean(float(r['net_pct']) for r in buys):+.2f}% after costs, "
                  f"{statistics.mean(float(r['excess_pct']) for r in buys):+.2f}% against the IWM fund",
                  f"- **Buys that beat IWM:** {sum(float(r['excess_pct']) > 0 for r in buys)} of {len(buys)}"]
    for label, low, high in (("60 or more", 60, 100), ("1 to 59", 1, 59), ("0 or less", -100, 0)):
        group = [float(r["excess_pct"]) for r in priced if low <= int(r["score"]) <= high]
        if group:
            lines.append(f"- **All filings scored {label}:** {statistics.mean(group):+.2f}% against IWM ({len(group)})")
    skipped = len(results) - len(priced)
    lines += [f"- **Left out:** {skipped} (scored too late, no price, or too wide a gap between bid and offer)", "",
              "Averages are after trading costs, and before tax and currency conversion.", ""]
    if running:
        lines += ["| Evening | Still holding | Score |", "|---|---|---|"]
        lines += [f"| {e} | {t} | {s} |" for e, t, s in running] + [""]
    return "\n".join(lines)


def main(args: list[str]) -> None:
    now = datetime.now(timezone.utc)
    if args == ["check-sec"]:
        sec = Sec()
        companies = sec.companies()
        print(len(companies), "listed companies")
        for ticker in ("AAPL", "KO"):
            recent = sec.recent(companies[ticker][0])
            releases = [(n, a) for n, form, a, items in zip(recent["accessionNumber"], recent["form"],
                        recent["acceptanceDateTime"], recent["items"]) if form == "8-K" and "2.02" in items]
            got = read_filing(sec.filing(companies[ticker][0], releases[0][0]))
            if not got:
                raise SystemExit(f"{ticker}: no press release found in {releases[0][0]}")
            print(ticker, releases[0], "| accepted", got[0], "|", got[1][:200].replace("\n", " "))
        return
    if args == ["check-prices"]:
        prices = Prices()
        days = sorted(prices.daily(["SPY"], now.date() - timedelta(days=14), now - timedelta(minutes=20))["SPY"])
        days = [d for d in days if ten_am(d) <= now - timedelta(minutes=20)]
        for ticker in ("IWM", "KO"):
            if not prices.quote(ticker, ten_am(days[-1])) or share_split(ticker, days[0], days[-1], now, prices) != 1:
                raise SystemExit(f"{ticker}: prices for {days[-1]} don't look right")
        print("prices work, latest day", days[-1])
        return
    if len(args) == 2 and args[0] == "nightly":
        folder, prices = Path(args[1]), Prices()
        print("finished:", settle(folder, now, prices))
        print(collect(folder, now, Sec(), prices))
    elif len(args) == 4 and args[0] == "score":
        folder = Path(args[1])
        print(score(folder, args[2], json.loads(Path(args[3]).read_text(encoding="utf-8")), now))
    else:
        raise SystemExit(__doc__)
    (folder / "README.md").write_text(status(folder, now.date()), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
