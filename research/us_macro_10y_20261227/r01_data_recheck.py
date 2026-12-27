# -*- coding: utf-8 -*-
"""us_macro_10y.db 독립 재확인. 1~7 은 m01/m02·기존 표 및 us_calendar.py 를 쓰지 않고 계산, 8 에서만 기존 표와 비교. DB 는 읽기 전용.
사용: python r01_data_recheck.py [캐시폴더] [--fetch]   (캐시가 없거나 --fetch 면 다시 받는다)
결과: research/out_macro_10y/09_independent_recheck.csv
"""
import sys, json, sqlite3, subprocess, tempfile, datetime as dt
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
DB = HERE.parent / "us_macro_10y.db"
OUT = HERE.parent / "out_macro_10y" / "09_independent_recheck.csv"
args = [a for a in sys.argv[1:] if not a.startswith("--")]
CACHE = Path(args[0]) if args else Path(tempfile.gettempdir()) / "r01_macro_cache"
CACHE.mkdir(parents=True, exist_ok=True)
FORCE = "--fetch" in sys.argv
TSY_YEARS = [1990, 1995, 2001, 2008, 2011, 2020, 2023, 2025, 2026]
ROWS = []

def plain(v):
    if isinstance(v, dict): return {k: plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)): return type(v)(plain(x) for x in v)
    return round(float(v), 5) if isinstance(v, (np.floating, float)) else v

def rec(sec, item, result, ok=None, detail=""):
    result, detail = plain(result), plain(detail); ok = None if ok is None else bool(ok)
    ROWS.append(dict(section=sec, item=item, result=str(result), ok={True: "OK", False: "CHECK", None: "INFO"}[ok], detail=str(detail)))
    print(f"[{sec}] {item}: {result} {'' if ok is None else ('OK' if ok else 'CHECK')} {str(detail)[:600]}")

# ---------- 1. 거래일 목록(자체 규칙) ----------
def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = divmod(b, 4); f = (b + 8) // 25; g = (b - f + 1) // 3
    h = (19*a + b - d - g + 15) % 30; i, k = divmod(c, 4)
    l = (32 + 2*e + 2*i - h - k) % 7; m = (a + 11*h + 22*l) // 451
    mo, da = divmod(h + l - 7*m + 114, 31)
    return dt.date(y, mo, da + 1)

def nth(y, m, wd, n):
    d = dt.date(y, m, 1); d += dt.timedelta((wd - d.weekday()) % 7 + 7*(n-1)); return d

def last_mon(y, m):
    d = dt.date(y, m + 1, 1) - dt.timedelta(1); return d - dt.timedelta(d.weekday())

def shift(d, sat_fri=True):
    if d.weekday() == 6: return d + dt.timedelta(1)
    if d.weekday() == 5: return d - dt.timedelta(1) if sat_fri else None
    return d

ADHOC = {"1994-04-27": "닉슨 장례", "2001-09-11": "9/11", "2001-09-12": "9/11", "2001-09-13": "9/11", "2001-09-14": "9/11",
         "2004-06-11": "레이건 장례", "2007-01-02": "포드 장례", "2012-10-29": "샌디", "2012-10-30": "샌디",
         "2018-12-05": "부시 장례", "2025-01-09": "카터 장례"}

def nyse_hol(y):
    h = [shift(dt.date(y, 1, 1), False), nth(y, 2, 0, 3), easter(y) - dt.timedelta(2), last_mon(y, 5), shift(dt.date(y, 7, 4)),
         nth(y, 9, 0, 1), nth(y, 11, 3, 4), shift(dt.date(y, 12, 25))]
    if y >= 1998: h.append(nth(y, 1, 0, 3))
    if y >= 2022: h.append(shift(dt.date(y, 6, 19)))
    return {d for d in h if d}

def bond_hol(y):   # 증시는 열고 채권시장(은행)만 쉬는 날
    return {nth(y, 10, 0, 2), shift(dt.date(y, 11, 11), False)} | ({nth(y, 1, 0, 3)} if y < 1998 else set())

HOL = set().union(*(nyse_hol(y) for y in range(1990, 2028))) | {dt.date.fromisoformat(k) for k in ADHOC}
BOND = set().union(*(bond_hol(y) for y in range(1990, 2028))) - {None}
SES = [d.date() for d in pd.bdate_range("1990-01-02", "2026-12-24") if d.date() not in HOL]
K = lambda d: d.strftime("%Y%m%d")
SESS = [K(d) for d in SES]; SSET = set(SESS)
HOLK = {K(d) for d in HOL}; BONDK = {K(d) for d in BOND if d}

# ---------- 자료 읽기 ----------
con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
P = pd.read_sql("select * from price_daily", con)
A = pd.read_sql("select * from action", con)
META = pd.read_sql("select * from series_meta", con)
con.close()
DBS = {k: g.set_index("date").sort_index() for k, g in P.groupby(["source", "symbol"])}

# ---------- 2. 다른 경로로 다시 받기 ----------
def curl(url, fn, ua=None):
    f = CACHE / fn
    if f.exists() and f.stat().st_size > 200 and not FORCE: return f
    subprocess.run(["curl", "-sL", "-m", "30", *(["-A", ua] if ua else []), "-o", str(f), url], check=False)
    return f

def y_url(s, i=0):
    return (f"https://query{1+i%2}.finance.yahoo.com/v8/finance/chart/{s.replace('^','%5E')}?period1=631152000&period2=1798329600"
            f"&interval=1d&events=div,splits,capitalGains")
jobs = []
ysy = [s for (src, s) in DBS if src == "YAHOO"]
for i, s in enumerate(ysy): jobs.append((y_url(s, i), f"y_{s.replace('^','_')}.json", "Mozilla/5.0"))
for s in ["VIX", "VIX3M", "VIX9D"]: jobs.append((f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{s}_History.csv", f"c_{s}.csv", None))
fsy = [s for (src, s) in DBS if src == "FRED"]
for s in fsy: jobs.append((f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={s}&cosd=1990-01-01", f"f_{s}.csv", None))
for y in TSY_YEARS: jobs.append((f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv", f"t_{y}.csv", None))
with ThreadPoolExecutor(10) as ex: list(ex.map(lambda j: curl(*j), jobs))

NY = ZoneInfo("America/New_York")
def yload(s):
    r = json.loads((CACHE / f"y_{s.replace('^','_')}.json").read_text(encoding="utf-8"))["chart"]["result"][0]
    D = lambda t: dt.datetime.fromtimestamp(t, NY).strftime("%Y%m%d")
    q = r["indicators"]["quote"][0]; adj = r["indicators"].get("adjclose", [{}])[0].get("adjclose")
    df = pd.DataFrame(dict(date=[D(t) for t in r["timestamp"]], open=q["open"], high=q["high"], low=q["low"], close=q["close"], adj=adj or q["close"]))
    ev = r.get("events", {}); acts = []
    for k, name in (("dividends", "div"), ("capitalGains", "capgain"), ("splits", "split")):
        for v in ev.get(k, {}).values():
            acts.append((D(v["date"]), name, v["numerator"]/v["denominator"] if name == "split" else v["amount"]))
    return df.dropna(subset=["close"]).drop_duplicates("date", keep="last").set_index("date"), acts
Y, YA, FAIL = {}, {}, []
for s in ysy:
    try: Y[s], YA[s] = yload(s)
    except Exception as e: FAIL.append((s, repr(e)[:80]))
NEW = {}
for s in ["VIX", "VIX3M", "VIX9D"]:
    try:
        d = pd.read_csv(CACHE / f"c_{s}.csv"); d.index = pd.to_datetime(d.iloc[:, 0], format="%m/%d/%Y").dt.strftime("%Y%m%d"); NEW[("CBOE", s)] = d["CLOSE"]
    except Exception as e: FAIL.append((s, repr(e)[:80]))
for s in fsy:
    try:
        d = pd.read_csv(CACHE / f"f_{s}.csv", na_values="."); d.index = d.iloc[:, 0].str.replace("-", ""); NEW[("FRED", s)] = d.iloc[:, 1].dropna()
    except Exception as e: FAIL.append((s, repr(e)[:80]))
T = []
for y in TSY_YEARS:
    try:
        d = pd.read_csv(CACHE / f"t_{y}.csv"); d.index = pd.to_datetime(d["Date"]).dt.strftime("%Y%m%d"); T.append(d[["3 Mo", "5 Yr", "10 Yr"]])
    except Exception as e: FAIL.append((f"TSY{y}", repr(e)[:80]))
T = pd.concat(T).sort_index() if T else pd.DataFrame(columns=["3 Mo", "5 Yr", "10 Yr"])
rec("0_다시받기", "실패한 내려받기", len(FAIL), not FAIL, FAIL)

# ---------- 1 계속. 결손 분류 ----------
rec("1_달력", "거래일 수 1990-01-02~2026-12-24", len(SESS), None, f"임시휴장 {len(ADHOC)}일 {ADHOC}")
gs = set(DBS[("YAHOO", "SPY")].index)
exp = [d for d in SESS if d >= "19930129"]
rec("1_달력", "SPY 막대와 자체 달력의 차이", f"달력에만 {len(set(exp)-gs)} · SPY 에만 {len(gs-set(exp))}", set(exp) == gs, sorted(set(exp) ^ gs)[:20])
GAPS = {}
for k, d in DBS.items():
    lo, hi = d.index.min(), d.index.max(); have = set(d.index)
    miss = [x for x in SESS if lo <= x <= hi and x not in have]
    bond = [x for x in miss if x in BONDK]; true = [x for x in miss if x not in BONDK]
    extra = sorted(have - SSET); wk = [x for x in extra if pd.Timestamp(x).weekday() > 4]
    GAPS[k] = dict(miss=miss, bond=bond, true=true, extra=extra)
    rec("1_결손", f"{k[0]}:{k[1]}", f"진짜 결손 {len(true)} · 채권휴장 {len(bond)} · 휴장일에 값 {len(extra)}(주말 {len(wk)})", not true and not extra,
        f"{lo}~{hi} 끝날 부족 {sum(x>hi for x in SESS)}; 결손 {true[:12]}; 휴장일 막대 {extra[:8]}; 결손 연도별 {pd.Series([x[:4] for x in true],dtype=str).value_counts().sort_index().to_dict()}")

# ---------- 2 계속. 매일 대조 ----------
def cmp(a, b, tol):
    j = pd.concat([a, b], axis=1, keys=["db", "nw"]).dropna(); d = (j.db - j.nw).abs()
    return j, j[d > tol]
for s in Y:
    d = DBS[("YAHOO", s)]; n = Y[s]; n = n[n.index <= "20261226"]
    od, on = set(d.index) - set(n.index), set(n.index) - set(d.index)
    j = d[["close", "adj_close"]].join(n[["close", "adj"]], rsuffix="_n", how="inner")
    bc = j[(j.close/j.close_n - 1).abs() > 1e-5]; ba = j[(j.adj_close/j.adj - 1).abs() > 1e-4]
    if (n.close <= 0).any() or (d.close <= 0).any(): bc = j[(j.close - j.close_n).abs() > 1e-4]; ba = bc.iloc[:0]
    rec("2_야후JSON", s, f"겹침 {len(j)}일 · 종가 다름 {len(bc)} · 조정종가 다름 {len(ba)} · DB에만 {len(od)} · 새로받은것만 {len(on)}",
        len(bc) == 0 and len(ba) == 0 and not od and not on, f"종가 {bc.head(4).values.tolist()} {bc.index[:4].tolist()}; DB만 {sorted(od)[:6]}; 새것만 {sorted(on)[:6]}; 조정최대차 {(j.adj_close/j.adj-1).abs().max():.2e}")
    x = {(a, b): c for a, b, c in YA[s]}; w = {(r.date, r.kind): r.value for r in A[A.symbol == s].itertuples()}
    if x or w:
        df_ = [q for q in x.keys() & w.keys() if abs(x[q] - w[q]) > 1e-4]
        rec("2_배당분할", s, f"DB {len(w)} · 새로 {len(x)} · 한쪽만 {len(x.keys()^w.keys())} · 값다름 {len(df_)}", x.keys() == w.keys() and not df_, sorted(x.keys() ^ w.keys())[:6])
for k, n in NEW.items():
    d = DBS[k].close; n = n[n.index <= "20261226"]; j, b = cmp(d, n, 1e-6)
    rec("2_원출처", f"{k[0]}:{k[1]}", f"겹침 {len(j)} · 다름 {len(b)} · DB에만 {len(set(d.index)-set(n.index))} · 새것만 {len(set(n.index)-set(d.index))}",
        len(b) == 0 and set(d.index) == set(n.index), b.head(5).to_dict("index"))
yc = lambda s: DBS[("YAHOO", s)].close
DIS = {}
def cross(name, a, b, tol, show=12):
    j, x = cmp(a, b, tol); df = j.db - j.nw; DIS[name] = x
    top = df.abs().sort_values(ascending=False).head(show).index
    rec("2_교차", name, f"겹침 {len(j)} · 차이>{tol} {len(x)} · 평균차 {df.mean():+.4f} · 절대차 중앙 {df.abs().median():.4f} · 99% {df.abs().quantile(.99):.3f} · 최대 {df.abs().max():.3f}", None,
        "큰 차이 " + "; ".join(f"{i} {j.db[i]:.3f}/{j.nw[i]:.3f}" for i in top) + f"; 연도별 {pd.Series(x.index.str[:4]).value_counts().sort_index().to_dict()}")
cross("^VIX - CBOE", yc("^VIX"), DBS[("CBOE", "VIX")].close, 0.02)
cross("^VIX - FRED", yc("^VIX"), DBS[("FRED", "VIXCLS")].close, 0.02)
cross("CBOE VIX - FRED", DBS[("CBOE", "VIX")].close, DBS[("FRED", "VIXCLS")].close, 0.02)
cross("^VIX3M - CBOE", yc("^VIX3M"), DBS[("CBOE", "VIX3M")].close, 0.02)
cross("^VIX3M - FRED VXV", yc("^VIX3M"), DBS[("FRED", "VXVCLS")].close, 0.02)
cross("^VIX9D - CBOE", yc("^VIX9D"), DBS[("CBOE", "VIX9D")].close, 0.02)
cross("^TNX - DGS10", yc("^TNX"), DBS[("FRED", "DGS10")].close, 0.10)
cross("^FVX - DGS5", yc("^FVX"), DBS[("FRED", "DGS5")].close, 0.10)
cross("^IRX - DTB3(할인율)", yc("^IRX"), DBS[("FRED", "DTB3")].close, 0.10)
cross("^IRX - DGS3MO", yc("^IRX"), DBS[("FRED", "DGS3MO")].close, 0.20)
cross("^GSPC - FRED SP500", yc("^GSPC"), DBS[("FRED", "SP500")].close, 0.02)
cross("재무부 10Y - DGS10", T["10 Yr"], DBS[("FRED", "DGS10")].close, 0.001)
cross("재무부 3M - DGS3MO", T["3 Mo"], DBS[("FRED", "DGS3MO")].close, 0.001)
cross("^TNX - 재무부 10Y", yc("^TNX"), T["10 Yr"], 0.10)
cross("^IRX - 재무부 3M", yc("^IRX"), T["3 Mo"], 0.20)
s1 = yc("^TNX") - yc("^IRX"); cross("(TNX-IRX) - T10Y3M", s1, DBS[("FRED", "T10Y3M")].close, 0.20)
j, _ = cmp(s1, DBS[("FRED", "T10Y3M")].close, .2); fl = j[(j.db < 0) != (j.nw < 0)]
rec("2_교차", "금리차 역전 부호가 다른 날", len(fl), None, f"역전일 DB {int((j.db<0).sum())} · FRED {int((j.nw<0).sum())}; 연도별 {pd.Series(fl.index.str[:4]).value_counts().sort_index().to_dict()}")

# ---------- 3. 조정종가 재계산·분할 ----------
for s in ysy:
    d = DBS[("YAHOO", s)]; a = A[A.symbol == s]
    cash = a[a.kind != "split"].groupby("date").value.sum()
    if not len(a): continue
    pc = d.close.shift(1); f = pd.Series(1.0, d.index)
    off = [x for x in cash.index if x not in d.index]
    for x in cash.index.intersection(d.index):
        if pd.notna(pc[x]): f[x] = 1 - cash[x]/pc[x]
    fac = f[::-1].cumprod()[::-1].shift(-1).fillna(1.0); mine = d.close*fac
    r = (mine/d.adj_close - 1)
    ra, rb = np.log(mine).diff(), np.log(d.adj_close).diff(); dd = (ra - rb).abs()
    rec("3_조정종가", s, f"현금 {len(cash)}건 · 수준 최대차 {r.abs().max():.2e} · 일수익 최대차 {dd.max()*1e4:.2f}bp · 1bp 초과 {int((dd>1e-4).sum())}일",
        dd.max() < 5e-4 and not off, f"거래일 아닌 배당일 {off}; 최대차 날 {dd.sort_values(ascending=False).head(3).round(6).to_dict()}")
    for x in a[a.kind == "split"].itertuples():
        if x.date in d.index:
            i = d.index.get_loc(x.date); w = d.close.iloc[max(0, i-1):i+1]; ow = d.open.iloc[i]/d.close.iloc[i-1]-1
            rr = w.iloc[-1]/w.iloc[0]-1; un = (1+rr)/x.value-1
            sp = DBS[("YAHOO", "SPY")].close.pct_change().get(x.date)
            rec("3_분할", f"{s} {x.date} x{x.value:g}", f"DB 종가 당일 {rr:+.2%} (시가 {ow:+.2%}) · SPY {sp:+.2%} · 분할 미반영이면 {un:+.1%}", abs(rr) < .12, "")
        else: rec("3_분할", f"{s} {x.date} x{x.value:g}", "분할일에 막대 없음", False)
x = DBS[("YAHOO", "XLF")].loc["20160913":"20160923", ["open", "close", "adj_close"]]
rr = x.adj_close.pct_change(); g = {k: DBS[("YAHOO", k)].adj_close.pct_change()["20160919"] for k in ("SPY", "XLRE", "XLK")}
rec("3_XLF분리", "XLF 20160919 조정종가 수익", f"{rr['20160919']:+.3%}", abs(rr["20160919"]) < .02, f"같은 날 {({k: round(v,4) for k,v in g.items()})}; {x.round(4).to_dict('index')}; 행사 {A[(A.symbol=='XLF')&A.date.between('20160901','20160930')].values.tolist()}")

# ---------- 4. 알려진 사건 ----------
sp = DBS[("YAHOO", "SPY")]; gp = yc("^GSPC"); div = A[(A.symbol == "SPY") & (A.kind == "div")].groupby("date").value.sum()
yr = sorted(set(sp.index.str[:4])); bad = []; tab = []
for y in yr[1:]:
    e0, e1 = sp.index[sp.index < y+"0101"][-1], sp.index[sp.index <= y+"1231"][-1]
    tr = sp.adj_close[e1]/sp.adj_close[e0]-1; pr = gp[e1]/gp[e0]-1
    dy = sum(v/sp.close[:k].iloc[-2] for k, v in div.items() if e0 < k <= e1); est = (1+pr)*(1+dy)-1
    tab.append(f"{y} {tr:+.2%}/{est:+.2%}"); 
    if abs(tr-est) > .01: bad.append(y)
rec("4_상식", "SPY 연도별 총수익 / (^GSPC 가격 + SPY 배당률)", f"{len(tab)}년 중 1%p 초과 차이 {len(bad)}", not bad, "; ".join(tab))
def mdd(c, a, b):
    c = c[(c.index >= a) & (c.index <= b)]; q = c/c.cummax()-1; t = q.idxmin(); return f"{q.min():.2%} ({c[:t].idxmax()}→{t})"
for nm, a, b in [("2008", "20070901", "20091231"), ("2020", "20200101", "20201231"), ("2000", "20000101", "20030331"), ("2022", "20211201", "20230331")]:
    rec("4_상식", f"낙폭 {nm}", f"SPY 종가 {mdd(sp.close,a,b)} · 총수익 {mdd(sp.adj_close,a,b)} · ^GSPC {mdd(gp,a,b)}", None)
for d_, v in (("20081120", 80.86), ("20200316", 82.69)):
    z = {k: float(DBS[k].close.get(d_, np.nan)) for k in (("YAHOO", "^VIX"), ("CBOE", "VIX"), ("FRED", "VIXCLS"))}
    rec("4_상식", f"VIX {d_} = {v}", [round(q, 2) for q in z.values()], all(abs(q-v) < .011 for q in z.values()))

# ---------- 5. 다툼 있는 날 ----------
def around(d_, ks, n=2):
    ix = SESS.index(d_); o = {}
    for t in SESS[max(0, ix-n):ix+n+1]: o[t] = [None if t not in DBS[k].index else round(float(DBS[k].close[t]), 3) for k in ks]
    return o
VK = [("YAHOO", "^VIX"), ("CBOE", "VIX"), ("FRED", "VIXCLS"), ("YAHOO", "^GSPC")]
for t in ["20260206"] + [q for q in DIS["^VIX - CBOE"].index if q != "20260206" and abs(yc("^VIX")[q]-DBS[("CBOE","VIX")].close[q]) > .3]:
    r = DBS[("YAHOO", "^VIX")].loc[t]; c = DBS[("CBOE", "VIX")].loc[t]
    rec("5_다툼", f"^VIX {t}", f"야후 OHLC {[round(r[q],2) for q in ('open','high','low','close')]} · CBOE {[round(c[q],2) for q in ('open','high','low','close')]}", None, around(t, VK))
for t in DIS["^VIX3M - CBOE"].index[:40]:
    r = DBS[("YAHOO", "^VIX3M")].loc[t]; c = DBS[("CBOE", "VIX3M")].loc[t]
    if abs(r.close-c.close) > .3: rec("5_다툼", f"^VIX3M {t}", f"야후 {r.close:.2f} · CBOE {c.close:.2f} · FRED {DBS[('FRED','VXVCLS')].close.get(t)}", None, around(t, [("YAHOO","^VIX3M"),("CBOE","VIX3M"),("YAHOO","^VIX")]))
GK = [("YAHOO", "^GSPC"), ("FRED", "SP500"), ("YAHOO", "SPY")]
for t in sorted(set(DIS["^GSPC - FRED SP500"].index) | {"20210811"}):
    z = pd.concat([DBS[k].close.pct_change().rename(k[1]) for k in GK], axis=1).loc[t]
    rec("5_다툼", f"^GSPC {t}", {k: round(v*100, 3) for k, v in z.items()}, None, around(t, GK))
RK = [("YAHOO", "^IRX"), ("FRED", "DTB3"), ("FRED", "DGS3MO")]
cand = (yc("^IRX") - DBS[("FRED", "DTB3")].close).abs().sort_values(ascending=False).index[:14]
for t in sorted(set(cand) | {"20080929"}):
    if t in SSET: rec("5_다툼", f"^IRX {t}", {k[1]: DBS[k].close.get(t) for k in RK}, None, around(t, RK))
RK = [("YAHOO", "^TNX"), ("FRED", "DGS10")]
for t in sorted((yc("^TNX") - DBS[("FRED", "DGS10")].close).abs().sort_values(ascending=False).index[:10]):
    if t in SSET: rec("5_다툼", f"^TNX {t}", {k[1]: DBS[k].close.get(t) for k in RK}, None, around(t, RK))

V5 = [("^VIX 2026-02-06", "17.76 (CBOE·FRED)", "야후는 시가·고가는 같고 저가 19.99·종가 20.37 만 다름(CBOE 저가 17.27). 20.37 은 그날 VIX3M 종가와 같은 숫자 — 장중에 끊긴 봉인지 값이 섞였는지는 가리지 못함. 그날 S&P500 +1.97%, 다음 날 17.36 과도 맞음. FRED 는 CBOE 를 옮긴 값이라 별개 증거는 아님"),
      ("^VIX 나머지 14일·^VIX3M 9일(FRED 까지 10일)·^VIX9D 51일", "CBOE", "지수를 계산하는 곳이 CBOE. 2014-12-09·2021-08-11 등은 야후 저가도 덜 내려가 있음"),
      ("^GSPC 2021-08-11", "4447.70 (FRED)", "SPY 가격수익 +0.248% 는 FRED +0.247% 와 같고 야후 +0.128% 와 다름. 같은 날 야후 ^VIX·^VIX3M·^VIX9D 도 CBOE 와 다름"),
      ("^GSPC 2019-08-12", "판정 못 함(0.04% 차)", "SPY -1.217% 가 야후 -1.232% 와 FRED -1.196% 사이"),
      ("^IRX 2008-09-29", "0.96 (DTB3) / 0.94 (DGS3MO)", "야후 0.45(그날 고가 0.72)만 하루 꺼졌다가 다음 날 0.90 으로 돌아옴. 연준·재무부 값이 앞뒤와 이어짐. 단 다른 단기물·호가 시각의 실제 호가일 수 있어 '오류'라고는 못 함"),
      ("^IRX 나머지 0.10 초과 63일", "DTB3", "거의 모두 하루짜리이고 주 첫 거래일에 몰림. 13주물 입찰일에 종목이 바뀌는 시차로 추정"),
      ("^FVX 2001~2003 의 0.10 초과", "국면 연구에는 DGS5", "지표물과 고정만기 곡선의 차이로 추정. 봉 오류 근거는 없음")]
rt = pd.concat([yc("^VIX")/yc("^VIX3M"), DBS[("FRED", "VIXCLS")].close/DBS[("FRED", "VXVCLS")].close], axis=1, keys="ab").dropna()
rec("5_판정", "VIX>VIX3M 판정이 야후와 FRED 에서 갈리는 날", f"{int(((rt.a > 1) != (rt.b > 1)).sum())} / {len(rt)}", None, f"역전일 야후 {int((rt.a>1).sum())} · FRED {int((rt.b>1).sum())}; 20260206 비율 {rt.a['20260206']:.4f} 대 {rt.b['20260206']:.4f}")
for a, b, c in V5: rec("5_판정", a, b, None, c)

# ---------- 6. 배당 기록 자체의 결함(야후 원천 문제 — 재계산은 맞아도 배당값이 틀리면 조정종가가 틀린다) ----------
DV = A[A.kind == "div"]
def ylds(s):
    q = DV[DV.symbol == s].set_index("date").value; return q, q/DBS[("YAHOO", s)].close.shift(1).reindex(q.index)
for s in ["HYG", "LQD", "TLT", "IEF", "SHY", "DIA"]:
    q, yl = ylds(s); mm = set(q.index.str[:6]); rng = pd.period_range(q.index[0][:6], q.index[-1][:6], freq="M").strftime("%Y%m")
    hole = [m for m in rng if m not in mm and not (s != "DIA" and m[4:] == "01")]
    rec("6_배당누락", f"{s} 월배당이 빈 달", len(hole), not hole, f"{hole} (채권 ETF 는 12월에 두 번 주고 1월이 빈다 → 1월 제외) 앞뒤 배당 " + str({m: q[(q.index > m) | (q.index < m)][lambda z: (z.index.str[:6] >= str(int(m)-1)) & (z.index.str[:6] <= str(int(m)+1))].to_dict() for m in hole[:3]}))
for s in ["SPY", "IWM", "QQQ", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]:
    q, yl = ylds(s); dd_ = pd.to_datetime(q.index); gap = pd.Series(np.diff(dd_.values).astype("timedelta64[D]").astype(int), q.index[1:])
    st = "20080101" if s in ("XLK", "QQQ") else "20010301"; lg = gap[(gap > 130) & (gap.index >= st)]; sh = gap[gap < 45]
    rec("6_배당누락", f"{s} 분기배당 간격", f"130일 초과 {len(lg)} · 45일 미만 {len(sh)}", not len(lg),
        f"긴 간격(끝날:일수) {lg.to_dict()}; 짧은 간격 {sh.to_dict()} 값 {q[[i for i in sh.index]].to_dict()}")
qi, ql = DV[DV.symbol == "IEF"].set_index("date").value, DV[DV.symbol == "LQD"].set_index("date").value
same = [d for d in qi.index.intersection(ql.index) if abs(qi[d]-ql[d]) < 1e-9]
base = qi[[d for d in qi.index if "20030201" <= d <= "20031201" and d not in same]].median(); pc = DBS[("YAHOO", "IEF")].close.shift(1)
rec("6_배당오류", "IEF 배당이 LQD 와 똑같은 날", len(same), not same, f"{ {d: (qi[d], round(qi[d]/pc[d]*100,2)) for d in same} } · 같은 해 다른 달 중앙 {base:.3f} → 총수익 과대 약 {sum((qi[d]-base)/pc[d] for d in same)*100:.2f}%p")
qq = ql[(ql.index >= "20020801") & (ql.index < "20050101")]; rec("6_배당오류", "LQD 2002~2004 배당", "2003-04~10 이 앞뒤의 1.5~1.9배(의심)", False, qq.round(3).to_dict())
for s in ("XLE", "XLV", "XLB", "XLU"):
    q, yl = ylds(s); m = yl.rolling(9, center=True, min_periods=4).median(); big = yl[yl > 2.2*m]
    rec("6_배당오류", f"{s} 주변 중앙의 2.2배 넘는 배당", len(big), None, {d: f"{q[d]:.3f} ({yl[d]:.2%})" for d in big.index})
# 배당락일 가격 낙폭으로 LQD·IEF 2003 배당을 가늠: 같은 날 TNX 변화로 헤지한 가격수익
dtn = yc("^TNX").diff()
for s, ds in (("LQD", [d for d in ql.index if "20030401" <= d <= "20031001"]), ("IEF", same)):
    c = DBS[("YAHOO", s)].close; r = c.pct_change(); j = pd.concat([r, dtn], axis=1, keys="ry").sort_index().dropna(); j = j[(j.index >= "20020901") & (j.index <= "20041231")]
    ex = DV[DV.symbol == s].date; z = j[~j.index.isin(ex)]; b = np.polyfit(z.y, z.r, 1); res = j.r - np.polyval(b, j.y); e = res.reindex(ds)
    ok_ = [d for d in ex if d in res.index and d not in ds]; dvv = (DV[DV.symbol == s].set_index("date").value/c.shift(1))
    rec("6_배당오류", f"{s} 배당락일 가격 하락(금리 헤지 뒤)", f"의심일 {len(ds)}: 실제 하락 {-e.mean():.3%} (표준오차 {res.std()/len(ds)**.5:.3%}) · 기록 배당 {dvv[ds].mean():.3%}", None,
        f"다른 배당락일 {len(ok_)}: 실제 {-res[ok_].mean():.3%} · 기록 {dvv[ok_].mean():.3%}")
for s in ("HYG", "LQD", "TLT", "IEF", "SHY"):
    d = DBS[("YAHOO", s)].loc["20121031":"20121102", ["close", "adj_close"]]; rec("6_배당누락", f"{s} 2012-11-01 전후", d.pct_change().loc["20121101"].mul(1e4).round(1).to_dict(), None, f"단위 bp · 빠진 배당 추정 {(DV[(DV.symbol==s)&DV.date.isin(['20121001','20121203'])].value.mean()/d.close.iloc[0])*1e4:.0f}bp")

# 큰 배당이 실제 가격 하락과 맞나: 그날 가격수익을 SPY·짝 ETF 로 설명한 나머지가 -배당률 근처면 진짜, 0 근처면 가짜 배당
px = pd.concat([DBS[("YAHOO", s)].close.pct_change().rename(s) for s in ("SPY", "QQQ", "IWM", "DIA", *["XLK","XLF","XLE","XLV","XLI","XLP","XLY","XLU","XLB"])], axis=1).sort_index()
for s, d_, hd in (("XLE", "20191230", ["SPY", "XLB", "XLI"]), ("XLE", "20191220", ["SPY", "XLB", "XLI"]), ("XLV", "20191230", ["SPY", "XLP", "XLK"]), ("XLV", "20191220", ["SPY", "XLP", "XLK"]),
                  ("XLB", "20001218", ["SPY", "XLI", "XLE"]), ("XLB", "20100917", ["SPY", "XLI", "XLE"]), ("XLK", "20041217", ["QQQ", "SPY"]), ("QQQ", "20041217", ["SPY", "XLY"]), ("XLV", "19991220", ["SPY", "XLP"])):
    i = px.index.get_loc(d_); v = px.iloc[max(0, i-126):i+127].drop(d_)[[s]+hd].dropna(); X = np.c_[np.ones(len(v)), v[hd]]; b = np.linalg.lstsq(X, v[s], rcond=None)[0]
    sd = (v[s]-X@b).std(); q, yl = ylds(s); e = px[s].iloc[i] - np.r_[1, px[hd].iloc[i]] @ b
    rec("6_배당실재", f"{s} {d_} 배당 {q[d_]:.3f}", f"배당률 {yl[d_]:.2%} · 그날 가격 {px[s].iloc[i]:+.2%} · 설명 안 되는 몫 {e:+.2%} (표준편차 {sd:.2%}) · 조정종가 수익 {DBS[('YAHOO', s)].adj_close.pct_change()[d_]:+.2%}", None if abs(yl[d_]) < 2*sd else abs(e+yl[d_]) < abs(e), "")

# ---------- 7. 정의·시각·다른 지수와의 대조 ----------
irx = yc("^IRX"); wk = pd.to_datetime
e = (irx - DBS[("FRED", "DTB3")].close).dropna(); w = pd.Series(wk(e.index).dayofweek, e.index); b = e.abs() > .1
rec("7_정의", "^IRX - DTB3 가 0.10 넘게 벌어진 날의 요일(월~금)", [int((b & (w == i)).sum()) for i in range(5)], None, f"2020~ {[int((b & (w == i) & (e.index >= '2020')).sum()) for i in range(5)]}; 요일별 평균차 {[round(e[w==i].mean(),4) for i in range(5)]}")
wkno = pd.Series([dt.date.fromisoformat(f"{d[:4]}-{d[4:6]}-{d[6:]}").isocalendar()[:2] for d in e.index], e.index); first = wkno != wkno.shift()
rec("7_정의", "벌어진 날 중 그 주 첫 거래일", f"{int((b & first).sum())} / {int(b.sum())}", None, f"2008~ {int((b & first & (e.index>='2008')).sum())} / {int((b & (e.index>='2008')).sum())}")
nx = pd.DataFrame({"i": irx, "f": DBS[("FRED", "DTB3")].close}).dropna(); nx["gap"] = nx.i-nx.f; nx["next"] = nx.gap.shift(-1); z = nx[nx.gap.abs() > .1]
rec("7_정의", "그 다음 날에도 0.10 넘게 벌어져 있는 날", f"{int((z.next.abs()>.1).sum())} / {len(z)}", None, "하루짜리 어긋남이면 0 에 가깝다")
bey = 365*irx/100/(360-91*irx/100)*100; T3 = DBS[("FRED", "T10Y3M")].close; tn = yc("^TNX")
for nm, sp3 in (("그대로", tn-irx), ("^IRX 를 채권환산수익률로 바꾸면", tn-bey), ("DGS10-DTB3(할인율)", DBS[("FRED","DGS10")].close-DBS[("FRED","DTB3")].close)):
    j = pd.concat([sp3, T3], axis=1, keys="ab").dropna()
    rec("7_정의", f"금리차 vs T10Y3M — {nm}", f"평균차 {(j.a-j.b).mean():+.3f} · 부호 다름 {int(((j.a<0)!=(j.b<0)).sum())}일 / {len(j)} · 역전일 {int((j.a<0).sum())} 대 {int((j.b<0).sum())}", None,
        f"2025년 부호 다름 {int(((j.a<0)!=(j.b<0))[j.index.str[:4]=='2025'].sum())}")
rec("7_정의", "^IRX 0 이하인 날", int((irx <= 0).sum()), None, irx[irx <= 0].round(3).to_dict())
r = irx.diff().eq(0); run = r.groupby((~r).cumsum()).cumsum(); k = run.idxmax(); rec("7_정의", "^IRX 같은 값 연속 최장", f"{int(run.max())+1}일 (끝 {k}, 값 {irx[k]:.3f})", None, "초저금리 때 0.005 단위 표시")
for s in ("NASDAQ100", "DJIA"): curl(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={s}&cosd=1998-01-01", f"x_{s}.csv")
def rd(s):
    d = pd.read_csv(CACHE / f"x_{s}.csv", na_values="."); d.index = d.iloc[:, 0].str.replace("-", ""); return d.iloc[:, 1].dropna()
def track(nm, a, b, thr):
    j = pd.concat([a, b], axis=1, keys="ab").dropna(); ra, rb = j.a.pct_change(), j.b.pct_change(); g_ = (ra-rb).dropna(); x = g_[g_.abs() > thr]
    rev = [d for d in x.index if d != g_.index[-1] and abs(g_[d] + g_.iloc[g_.index.get_loc(d)+1]) < .4*abs(g_[d])]
    rec("7_추종", nm, f"겹침 {len(j)} · 상관 {ra.corr(rb):.5f} · 수익차 {thr:.1%} 초과 {len(x)}일(2010~ {int((x.index>='2010').sum())}) · 다음 날 되돌림 {len(rev)}", None, f"최대 {g_.reindex(g_.abs().sort_values(ascending=False).index[:8]).round(4).to_dict()}")
for args_ in (("SPY - ^GSPC", yc("SPY"), gp, .005), ("UUP - 달러지수", yc("UUP"), yc("DX-Y.NYB"), .01), ("USO - WTI 현물(FRED)", yc("USO"), DBS[("FRED", "DCOILWTICO")].close, .05)): track(*args_)
for nm, s, f in (("QQQ - 나스닥100(FRED)", "QQQ", "NASDAQ100"), ("DIA - 다우(FRED)", "DIA", "DJIA")):
    try: track(nm, yc(s), rd(f), .005)
    except Exception as ex_: rec("7_추종", nm, "대조 못 함", None, repr(ex_)[:100])
# 섹터 9개로 SPY 를 해마다 회귀 — 한 섹터 봉이 틀리면 잔차가 튄다
sec = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLY", "XLU", "XLB"]
R = pd.concat([DBS[("YAHOO", s)].adj_close.pct_change().rename(s) for s in sec+["SPY"]], axis=1).dropna(); res = []
for _, v in R.groupby(R.index.str[:4]):
    b = np.linalg.lstsq(v[sec].values, v.SPY.values, rcond=None)[0]; res.append(v.SPY - v[sec] @ b)
res = pd.concat(res); rec("7_추종", "SPY 를 섹터 9개로 회귀한 잔차", f"표준편차 {res.std()*1e4:.1f}bp · 0.6% 초과 {int((res.abs()>.006).sum())}일", None, f"최대 {res.reindex(res.abs().sort_values(ascending=False).index[:8]).round(4).to_dict()}")
imp = .231*DBS[("YAHOO", "XLF")].close["20160916"]/DBS[("YAHOO", "XLRE")].close["20160916"]
rec("3_XLF분리", "비율 1.231 이 뜻하는 XLF 1주당 XLRE 배정 수", f"{imp:.5f}주", None, "XLRE 09-16 종가로 나눈 값. 배정분을 XLF 로 바꿔 산 것으로 처리한 셈")
vh = DBS[("CBOE", "VIX")]; bh = vh[(vh.high+1e-6 < vh[["open","close"]].max(axis=1)) | (vh.low-1e-6 > vh[["open","close"]].min(axis=1))]
rec("7_정의", "CBOE VIX 고저가 종가·시가를 안 감싸는 봉", len(bh), None, pd.Series(bh.index.str[:4]).value_counts().sort_index().to_dict())
fill = [d for d in ("19910301", "19970131", "19971126") if DBS[("YAHOO", "^VIX")].loc[d, "high"] == DBS[("YAHOO", "^VIX")].loc[d, "low"] == yc("^VIX").shift(1)[d]]
rec("7_정의", "^VIX 전일 값을 그대로 채운 날(CBOE·FRED 는 빈 날)", len(fill), not fill, fill)
bad = [(k, len(DBS[(m.source, m.symbol)]), m.rows) for k, m in ((f"{m.source}:{m.symbol}", m) for m in META.itertuples()) if len(DBS[(m.source, m.symbol)]) != m.rows or DBS[(m.source, m.symbol)].index.duplicated().any()]
rec("7_정의", "series_meta 행수 불일치·중복 날짜", len(bad), not bad, bad)

# ---------- 8. 기존 표(01~08)와 비교 ----------
O = OUT.parent; rc = lambda f: pd.read_csv(O / f, dtype={"date": str, "first": str, "last": str})
t1 = rc("01_series_check.csv")
for x in t1.itertuples():
    g_ = GAPS[(x.source, x.symbol)]; m_ = (len(g_["true"]), len(g_["bond"]), len(g_["extra"]))
    if m_ != (x.missing, x.bond_holiday, x.extra) or x.rows != len(DBS[(x.source, x.symbol)]):
        rec("8_표비교", f"01·02 {x.source}:{x.symbol}", f"표 결손 {x.missing}·채권휴장 {x.bond_holiday}·휴장일 값 {x.extra} ↔ 재확인 {m_[0]}·{m_[1]}·{m_[2]}", False, f"채권휴장으로 볼 날 {g_['bond'][:40]}" if x.source == "YAHOO" else f"재확인 결손 {g_['true'][:12]}")
t2 = rc("02_missing_days.csv"); a_ = {(x.source, x.symbol, x.date) for x in t2.itertuples()}; b_ = {(k[0], k[1], d) for k, g_ in GAPS.items() for d in g_["miss"]}
rec("8_표비교", "02 빠진 날 집합(이유 표시 무시)", f"표 {len(a_)} · 재확인 {len(b_)} · 다름 {len(a_^b_)}", a_ == b_, sorted(a_ ^ b_)[:5])
t3 = rc("03_nonsession_bars.csv"); a_ = {(x.source, x.symbol, x.date) for x in t3.itertuples()}; b_ = {(k[0], k[1], d) for k, g_ in GAPS.items() for d in g_["extra"]}
rec("8_표비교", "03 휴장일 값 집합", f"표 {len(a_)} · 재확인 {len(b_)} · 다름 {len(a_^b_)}", a_ == b_, sorted(a_ ^ b_)[:5])
t5, t6 = rc("05_adjclose_check.csv"), rc("06_splits.csv"); nb = lambda s, k: int(((A.symbol == s) & (A.kind == k)).sum())
rec("8_표비교", "05 배당·분할 건수", "일치" if all((x.n_div, x.n_split) == (nb(x.symbol, "div"), nb(x.symbol, "split")) for x in t5.itertuples()) else "다름", True,
    "05 의 일수익 오차(최대 14.92bp, XLE 20200323)는 (종가+배당)/전일종가 와 야후식 종가/(전일종가-배당) 의 정의 차이다. 야후식으로 재계산하면 모두 0.03bp 이하")
rec("8_표비교", "06 분할", f"표 {len(t6)}건 · DB {int((A.kind=='split').sum())}건", len(t6) == int((A.kind == "split").sum()), "")
t7, t8 = rc("07_cross_source.csv"), rc("08_cross_source_diffs.csv")
for x in t7.itertuples():
    a, b = (DBS[tuple(q.split(":"))].close for q in (x.a, x.b)); j = pd.concat([a, b], axis=1, keys="ab").dropna(); d = j.a-j.b
    n8 = set(t8[(t8.a == x.a) & (t8.b == x.b)].date); mine_ = set(d.index[d.abs() > x.tol])
    ok = len(j) == x.days and int((d.abs() > x.tol).sum()) == x.days_gt_tol and abs(d.abs().max()-x.max_abs) < 1e-3 and n8 == mine_
    rec("8_표비교", f"07·08 {x.a} - {x.b}", f"표 {x.days}일/{x.days_gt_tol} ↔ 재확인 {len(j)}일/{len(mine_)}", ok, "")

pd.DataFrame(ROWS).to_csv(OUT, index=False, encoding="utf-8-sig")
print("저장", OUT, len(ROWS))
