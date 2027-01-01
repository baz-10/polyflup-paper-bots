"""Copy-trading history test. Rules: RULES.md. Run: python -I copy_test.py OUTDIR [--root PATH] [--months 2025-07,...]"""
import argparse, json, os, time
import duckdb, numpy as np

ROOT = "hf://datasets/vgregoire/polymarket-users"
MONTHS = ["2025-07","2025-08","2025-09","2025-10","2025-11","2025-12","2026-01","2026-02","2026-03"]
DAYS = [3, 8, 13, 18, 23, 28]
DELAYS = [5, 30, 120, 3600]
STAKE, TRIGGER, WINDOW = 20.0, 100.0, 600
FEES = {"Crypto": .07, "Sports": .05, "Finance": .04, "Politics": .04, "Culture": .05,
        "Weather": .05, "Tech": .04}   # anything else 0.05

def shift(m, k):
    y, mo = map(int, m.split("-")); n = y * 12 + mo - 1 + k
    return f"{n//12}-{n%12+1:02d}"

def pick(con, month):
    """pnl(u, m 'YYYY-MM', v) must already exist. Uses only months before `month`."""
    a3, a6, b = shift(month, -3), shift(month, -6), shift(month, -1)
    return con.execute(f"""
      with p3 as (select u, sum(v) s from pnl where m between '{a3}' and '{b}' group by u),
      p6 as (select u, sum(v) s, count(*) n, avg(v)/nullif(stddev(v),0)*sqrt(count(*)) t
             from pnl where m between '{a6}' and '{b}' and v<>0 group by u)
      select * from (select 'top_pnl' g,u from p3 order by s desc, u limit 20)
      union all select * from (select 'worst',u from p3 order by s, u limit 20)
      union all select * from (select 'steady',u from p6 where n>=5 and s>=10000 and t is not null order by t desc, u limit 20)
      union all select * from (select 'random',u from p3 where abs(s)>=10000 order by md5(u||'{month}'), u limit 100)
    """).fetchall()

def run_day(con, path, month, day):
    """Expects view mapping in `t`: ts(epoch s), pid, eid, cat, win(bool/null), p, q, buyer, seller, tb(taker bought)."""
    con.execute(f"""create or replace temp table t as select
      epoch(timestamp)::bigint ts, prediction_id::varchar pid, event_id::varchar eid, category cat,
      {WIN} win, price::double p, quantity::double q,
      lower(case when taker_bought then taker_address else maker_address end) buyer,
      lower(case when taker_bought then maker_address else taker_address end) seller,
      taker_bought tb, trade_id tid from read_parquet('{path}') where price>0 and price<1""")
    con.execute("""create or replace temp table sig as
      with b as (select g,u,pid,ts,p,tb,
                   sum(p*q) over (partition by g,u,pid order by ts,tid rows unbounded preceding) c
                 from t join sel on sel.u=t.buyer),
      f as (select * from b where c>=? qualify row_number() over (partition by g,u,pid order by ts,c)=1)
      select row_number() over () id, * from f qualify row_number() over (partition by g,pid order by ts,u)=1""", [TRIGGER])
    con.execute("create or replace temp table info as select pid, any_value(eid) eid, any_value(cat) cat, any_value(win) win from t where pid in (select pid from sig) group by pid")
    out = []
    for d in DELAYS:
        out += con.execute(f"""
          with j as (select s.id, t.p, t.p*t.q n,
                 sum(t.p*t.q) over (partition by s.id order by t.ts,t.tid rows unbounded preceding) c
               from sig s join t on t.pid=s.pid and t.tb and t.ts>=s.ts+{d} and t.ts<s.ts+{d}+{WINDOW}),
          k as (select id, p, least(n, {STAKE}-(c-n)) usd, c from j where c-n<{STAKE}),
          fill as (select id, sum(usd) usd, sum(usd/p) sh from k group by id)
          select '{month}',{day},s.g,s.u,s.pid,i.eid,i.cat,i.win,s.p,s.tb,{d},
                 case when f.usd>={STAKE}-1e-6 then f.sh end
          from sig s join info i using(pid) left join fill f using(id)""").fetchall()
    prof = con.execute(f"""
      with x as (select g,u,ts,p*q n,cat,win,p,q,true b, tb taker, pid from t join sel on u=buyer
           union all select g,u,ts,p*q,cat,win,p,q,false, not tb, pid from t join sel on u=seller)
      select '{month}',{day},g,u,count(*),sum(n),sum(case when taker then n else 0 end),
        count(distinct pid), mode(cat),
        sum(case when b then n else 0 end),
        sum(case when win is null then 0 when b then q*(win::int-p) else q*(p-win::int) end),
        sum(case when win is null or taker then 0 when b then q*(win::int-p) else q*(p-win::int) end)
      from x group by g,u""").fetchall()
    return out, prof

def pnl_of(win, price_or_none, shares, cat, fee=True):
    p = STAKE / shares
    return shares * bool(win) - STAKE - (shares * FEES.get(cat, .05) * p * (1 - p) if fee else 0)

def summarise(rows, seed=1):
    """rows: list of (event, month, pnl)."""
    if not rows: return {"n": 0}
    ev = {}
    for e, m, x in rows:
        a = ev.setdefault(e, [0., 0]); a[0] += x; a[1] += 1
    A = np.array(list(ev.values())); rng = np.random.default_rng(seed); k = len(A)
    bs = []
    for _ in range(2000):
        s = A[rng.integers(0, k, k)].sum(0); bs.append(s[0] / (s[1] * STAKE))
    halves = [[x for _, m, x in rows if (m < "2025-12") == h] for h in (True, False)]
    o = A[np.argsort(-A[:, 0])][3:]
    r = lambda v, n: round(100 * float(v) / (n * STAKE), 2) if n else None
    return {"n": len(rows), "events": k, "ret_pct": r(A[:, 0].sum(), len(rows)),
            "ci95": [round(100 * float(np.percentile(bs, q)), 2) for q in (2.5, 97.5)],
            "half1": r(sum(halves[0]), len(halves[0])), "half2": r(sum(halves[1]), len(halves[1])),
            "without_best3": r(o[:, 0].sum(), o[:, 1].sum()) if len(o) else None}

def report(rows, prof, persist):
    R = {"persistence": persist, "copy": {}, "profiles": {}}
    for g in ("top_pnl", "steady", "random", "worst"):
        G = [r for r in rows if r[2] == g]; c = R["copy"][g] = {}
        base = [r for r in G if r[10] == 30]
        c["signals"] = len(base); c["unresolved"] = sum(r[7] is None for r in base)
        res = [r for r in base if r[7] is not None]
        c["leader_price_no_fee"] = summarise([(r[5], r[0], pnl_of(r[7], 0, STAKE / r[8], r[6], False)) for r in res])
        for d in DELAYS:
            f = [r for r in G if r[10] == d and r[7] is not None and r[11]]
            c[f"delay_{d}s"] = summarise([(r[5], r[0], pnl_of(r[7], 0, r[11], r[6])) for r in f])
            c[f"delay_{d}s_no_fee"] = summarise([(r[5], r[0], pnl_of(r[7], 0, r[11], r[6], False)) for r in f])
            if d == 30:
                c["avg_price_slip_30s"] = round(float(np.mean([STAKE / r[11] - r[8] for r in f])), 4) if f else None
                for cat in sorted({str(r[6]) for r in f}):
                    c[f"30s_{cat}"] = summarise([(r[5], r[0], pnl_of(r[7], 0, r[11], r[6])) for r in f if str(r[6]) == cat])
                c["30s_by_month"] = {m: summarise([(r[5], r[0], pnl_of(r[7], 0, r[11], r[6])) for r in f if r[0] == m]).get("ret_pct") for m in sorted({r[0] for r in f})}
        m = c["delay_30s"]
        c["PASS"] = bool(m["n"] and m["ci95"][0] > 0 and (m["half1"] or -1) > 0 and (m["half2"] or -1) > 0 and (m["without_best3"] or -1) > 0)
        P = [p for p in prof if p[2] == g]
        if P:
            w = {}
            for p in P:
                a = w.setdefault(p[3], [0] * 7 + [{}])
                for i, j in enumerate((4, 5, 6, 7, 9, 10, 11)): a[i] += p[j] or 0
                a[0 + 7][p[8]] = a[7].get(p[8], 0) + (p[5] or 0)
            days = {}
            for p in P: days[p[3]] = days.get(p[3], 0) + 1
            V = sum(a[1] for a in w.values())
            R["profiles"][g] = {"wallets": len(w), "median_trades_per_active_day": float(np.median([a[0] / days[u] for u, a in w.items()])),
              "maker_share_of_volume_pct": round(100 * (1 - sum(a[2] for a in w.values()) / V), 1),
              "median_wallet_maker_share_pct": round(100 * float(np.median([1 - a[2] / a[1] for a in w.values() if a[1]])), 1),
              "edge_pct_of_volume": round(100 * sum(a[5] for a in w.values()) / V, 2), "pnl_sampled_days": round(sum(a[5] for a in w.values())),
              "pnl_from_maker_side": round(sum(a[6] for a in w.values())),
              "top": [{"wallet": u, "volume": round(a[1]), "pnl": round(a[5]), "trades_per_day": round(a[0] / days[u]), "maker_pct": round(100 * (1 - a[2] / a[1])) if a[1] else None,
                       "outcomes": a[3], "main": max(a[7], key=a[7].get)} for u, a in sorted(w.items(), key=lambda z: -z[1][1])[:15]]}
    return R

def persistence(con, months):
    """Share of each group's wallets in profit in the following month, and their median profit."""
    out = {}
    for m in months:
        for g, u in pick(con, m):
            out.setdefault(g, []).append((con.execute("select coalesce(sum(v),0) from pnl where u=? and m=?", [u, m]).fetchone()[0]))
    return {g: {"wallet_months": len(v), "profit_pct": round(100 * float(np.mean(np.array(v) > 0)), 1),
                "flat_pct": round(100 * float(np.mean(np.array(v) == 0)), 1), "median": round(float(np.median(v)))} for g, v in out.items()}

# Encodings below are the ONLY lines to change if the real schema differs (confirm with --schema).
WIN = "winner::boolean"
PNL_SQL = "select lower(user_address) u, strftime(month,'%Y-%m') m, pnl_change::double v from read_parquet('{root}/pnl_change_monthly.parquet')"

def main():
    a = argparse.ArgumentParser(); a.add_argument("out"); a.add_argument("--root", default=ROOT)
    a.add_argument("--months"); a.add_argument("--days"); a.add_argument("--schema", action="store_true"); a = a.parse_args()
    os.makedirs(a.out, exist_ok=True); con = duckdb.connect(os.path.join(a.out, "work.duckdb"))
    months = a.months.split(",") if a.months else MONTHS; days = [int(x) for x in a.days.split(",")] if a.days else DAYS
    path = lambda m, d: f"{a.root}/trades/year={m[:4]}/month={m[5:]}/day={d:02d}/data.parquet"
    if a.schema:
        for p in (path(months[0], days[0]), a.root + "/pnl_change_monthly.parquet", a.root + "/predictions.parquet"):
            print(p); print(con.execute(f"describe select * from read_parquet('{p}')").fetchall())
            for r in con.execute(f"select * from read_parquet('{p}') limit 3").fetchall(): print("  ", r)
        return
    if not con.execute("select count(*) from information_schema.tables where table_name='pnl'").fetchone()[0]:
        con.execute("create table pnl as " + PNL_SQL.format(root=a.root))
    cache = os.path.join(a.out, "days"); os.makedirs(cache, exist_ok=True); rows, prof = [], []
    for m in months:
        con.execute("create or replace temp table sel(g varchar,u varchar)"); con.executemany("insert into sel values(?,?)", pick(con, m))
        for d in days:
            f = os.path.join(cache, f"{m}-{d:02d}.json"); t0 = time.time()
            if not os.path.exists(f):
                r = run_day(con, path(m, d), m, d); json.dump(r, open(f + ".tmp", "w"), default=str); os.replace(f + ".tmp", f)
            r = json.load(open(f)); rows += r[0]; prof += r[1]
            print(m, d, "signals", len(r[0]) // len(DELAYS), f"{time.time()-t0:.0f}s", flush=True)
    R = report(rows, prof, persistence(con, months)); json.dump(R, open(os.path.join(a.out, "results.json"), "w"), indent=1)
    print(json.dumps(R, indent=1))

if __name__ == "__main__": main()
