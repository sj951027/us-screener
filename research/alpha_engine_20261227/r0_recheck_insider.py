# -*- coding: utf-8 -*-
"""r0_recheck_insider.py — a01(insider_tx 감사) 핵심 수치의 독립 재계산.

a01_audit_insider.py 를 읽기 전에 따로 짠 것. 사건 뒤 수익은 계산하지 않는다
(가격은 공시일 '직전' 거래일까지의 가드 값과, 거래일 당일 종가 대조에만 쓴다).

사용: python r0_recheck_insider.py <DB 폴더>
출력: research/alpha_engine_20261227/out/r0_recheck_insider.csv (name,value)
      research/alpha_engine_20261227/out/r0_recheck_events.csv (가드 통과 사건)
날짜 형식(실측): insider_tx.filed · trans_date = 'YYYY-MM-DD' (시각 없음),
                 daily_ohlcv.date = 'YYYYMMDD', insider_files_done.done_at = 'YYYY-MM-DD'.
"""
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

DB = sys.argv[1]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
START = "20230713"          # 정본 §3-3: 이 앞 가격은 재수집 종목에만 있다
PILOT = "2024-08-01"
GUARD_PX, GUARD_AMT, WIN = 5.0, 1e6, 20
res = []


def put(k, v):
    res.append((k, v))
    print(f"{k} = {v}")


def ro(name):
    return sqlite3.connect(f"file:{DB}/{name}?mode=ro", uri=True)


f = ro("us_fundamentals.db")
tx = pd.read_sql("SELECT rowid AS rid, * FROM insider_tx", f)
done = pd.read_sql("SELECT * FROM insider_files_done", f)
f.close()

# ---------- 1. 기본 ----------
put("rows", len(tx))
put("filed_min", tx.filed.min()); put("filed_max", tx.filed.max())
put("quarters", tx.quarter.nunique())
put("filed_format_bad", int((~tx.filed.fillna("").str.match(r"^\d{4}-\d{2}-\d{2}$")).sum()))
put("trans_format_bad", int((~tx.trans_date.fillna("").str.match(r"^\d{4}-\d{2}-\d{2}$")).sum()))
for c, n in tx.code.value_counts().sort_index().items():
    put(f"code_{c}", int(n))
for c in ("is_officer", "is_director", "is_tenpct"):
    put(f"pct_{c}", round(100 * (tx[c] == 1).mean(), 2))
put("pct_noflag", round(100 * ((tx.is_officer != 1) & (tx.is_director != 1) & (tx.is_tenpct != 1)).mean(), 2))

fd = pd.to_datetime(tx.filed, errors="coerce")
td = pd.to_datetime(tx.trans_date, errors="coerce")
lag = (fd - td).dt.days
put("lag_n", int(lag.notna().sum()))
for q in (50, 90, 95, 99):
    put(f"lag_p{q}", float(np.nanpercentile(lag, q)))
put("lag_neg", int((lag < 0).sum())); put("lag_gt365", int((lag > 365).sum()))
put("lag_0_4_pct", round(100 * ((lag >= 0) & (lag <= 4)).sum() / lag.notna().sum(), 2))
od = (tx.code == "P") & ((tx.is_officer == 1) | (tx.is_director == 1))
put("odP_rows", int(od.sum()))
for q in (50, 90, 95):
    put(f"odP_lag_p{q}", float(np.nanpercentile(lag[od], q)))
put("odP_lag_gt30_pct", round(100 * (lag[od] > 30).sum() / lag[od].notna().sum(), 2))

# 중복: 5개 키
key = ["accn", "owner_cik", "trans_date", "shares", "price"]
dup = tx.duplicated(key, keep="first")
put("dup_excess_rows", int(dup.sum()))
put("dup_excess_rows_odP", int((dup & od).sum()))
dupn = tx.fillna({"price": -1, "shares": -1, "trans_date": ""}).groupby(key, dropna=False).size()
put("dup_excess_rows_groupby", int((dupn - 1).sum()))
put("price_zero", int((tx.price == 0).sum())); put("price_null", int(tx.price.isna().sum()))
put("price_neg", int((tx.price < 0).sum()))

# 금액
amt = (tx.shares * tx.price)[od & (tx.price > 0) & (tx.shares > 0)]
for q in (50, 75, 90, 99):
    put(f"odP_amt_p{q}", round(float(np.percentile(amt, q)), 0))
put("odP_amt_ge100k_pct", round(100 * (amt >= 1e5).mean(), 2))
put("odP_amt_ge500k_pct", round(100 * (amt >= 5e5).mean(), 2))

# 게시 지연 2026q3
d3 = done.set_index("quarter").done_at
q3 = tx[tx.quarter == "2026q3"]
pl = (pd.to_datetime(d3["2026q3"][:10]) - pd.to_datetime(q3.filed)).dt.days
put("2026q3_done_at", d3["2026q3"]); put("2026q3_publag_min", int(pl.min()))
put("2026q3_publag_med", float(pl.median())); put("2026q3_publag_max", int(pl.max()))
put("done_at_distinct", "|".join(sorted(done.done_at.str[:10].unique())))

# ---------- 2. 가격 ----------
o = ro("us_ohlcv.db")
put("ohlcv_date_max", o.execute("SELECT MAX(date) FROM daily_ohlcv").fetchone()[0])
allsym = {r[0] for r in o.execute("SELECT DISTINCT symbol FROM daily_ohlcv")}
put("symbol_null_or_empty", int((tx.symbol.isna() | (tx.symbol.fillna("").str.strip() == "")).sum()))
put("symbol_in_ohlcv_pct", round(100 * tx.symbol.isin(allsym).mean(), 2))
put("symbol_in_ohlcv_pct_upper", round(100 * tx.symbol.fillna("").str.upper().str.strip().isin(allsym).mean(), 2))
put("pubdate_gap_days", (pd.to_datetime(o.execute("SELECT MAX(date) FROM daily_ohlcv").fetchone()[0])
                         - pd.to_datetime(tx.filed.max())).days)

px = pd.read_sql("SELECT symbol, date, close, volume FROM daily_ohlcv", o)
o.close()

# 거래일 당일 종가 대비 단가 (전 기간 — 당일 종가가 있는 행)
tx["td8"] = tx.trans_date.fillna("").str.replace("-", "", regex=False)
m = tx.merge(px[["symbol", "date", "close"]], left_on=["symbol", "td8"], right_on=["symbol", "date"], how="left")
assert len(m) == len(tx)
has = m.close.notna() & (m.close > 0) & m.price.notna() & (m.price > 0)
ratio = m.price / m.close
off = has & ((ratio < 0.5) | (ratio > 2))
put("px_cmp_rows", int(has.sum())); put("px_off_rows", int(off.sum()))
put("px_off_pct", round(100 * off.sum() / has.sum(), 2))
for c in ("P", "S"):
    put(f"px_off_pct_{c}", round(100 * (off & (m.code == c)).sum() / (has & (m.code == c)).sum(), 2))
tx["off_px"] = off.values
tx["bad_px"] = (off | m.price.isna() | (m.price <= 0)).values

# 거래일 목록: START 이후, 행수가 최대의 10% 미만인 날 제외
cnt = px[px.date >= START].groupby("date").size()
days = cnt[cnt >= 0.1 * cnt.max()].index.sort_values().tolist()
put("trading_days_n", len(days)); put("trading_days_dropped", int((cnt < 0.1 * cnt.max()).sum()))
put("trading_day_first", days[0]); put("trading_day_last", days[-1])
dpos = {d: i for i, d in enumerate(days)}
darr = np.array(days)

p2 = px[px.date.isin(dpos)].copy()
p2["pos"] = p2.date.map(dpos)
p2["amt"] = p2.close * p2.volume
p2 = p2.sort_values(["symbol", "pos"]).reset_index(drop=True)
g = p2.groupby("symbol", sort=False)
# 직전 20개 '자기 행' 평균 + 그 20행이 달력상 연속 20거래일인지
p2["amt20"] = g.amt.rolling(WIN, min_periods=WIN).mean().reset_index(level=0, drop=True)
p2["pos_lag19"] = g.pos.shift(WIN - 1)
p2["full20"] = (p2.pos - p2.pos_lag19) == (WIN - 1)
gd = p2.set_index(["symbol", "pos"])[["close", "amt20", "full20"]]

# ---------- 3. 사건 ----------
P = tx[od & tx.symbol.notna() & (tx.symbol.str.strip() != "")].copy()
P["amt"] = np.where((P.price > 0) & (P.shares > 0), P.shares * P.price, 0.0)
ev = P.groupby(["symbol", "filed"]).agg(
    rows=("rid", "size"), buyers=("owner_cik", "nunique"), amt=("amt", "sum"),
    issuers=("issuer_cik", "nunique"), any_off=("off_px", "any"), any_bad=("bad_px", "any"),
    any_officer=("is_officer", "max"), maxlag=("trans_date", "min"),
    px_med=("price", "median")).reset_index()
put("events_all", len(ev))
put("events_ge20230713", int((ev.filed >= "2023-07-13").sum()))
put("events_multi_issuer_cik", int((ev.issuers > 1).sum()))
put("odP_rows_symbol_missing", int(od.sum() - len(P)))

ev["f8"] = ev.filed.str.replace("-", "", regex=False)
# 직전 거래일 = 공시일보다 '엄격히 앞선' 마지막 거래일
ev["ppos"] = np.searchsorted(darr, ev.f8.values, side="left") - 1
# 사건의 거래일 위치 = 공시일(휴장이면 다음 거래일)
ev["epos"] = np.searchsorted(darr, ev.f8.values, side="left")
ev = ev[ev.filed >= "2023-07-13"].copy()
j = ev.join(gd, on=["symbol", "ppos"])
ev["g_close"] = j.close.values; ev["g_amt20"] = j.amt20.values; ev["g_full"] = j.full20.values
ev["has_prev"] = ev.g_close.notna()
ev["guard_strict"] = (ev.g_close >= GUARD_PX) & (ev.g_amt20 >= GUARD_AMT) & (ev.g_full == True)
ev["guard_ownrows"] = (ev.g_close >= GUARD_PX) & (ev.g_amt20 >= GUARD_AMT)
put("ev_ge0713_has_prev_close", int(ev.has_prev.sum()))
put("ev_filed_not_trading_day", int((~ev.f8.isin(dpos)).sum()))
G = ev[ev.guard_strict].copy()
put("guard_events_ge20230713", len(G)); put("guard_symbols_ge20230713", G.symbol.nunique())
put("guard_events_ownrows_ge20230713", int(ev.guard_ownrows.sum()))
put("guard_first_filed", G.filed.min())
for y, n in G.filed.str[:4].value_counts().sort_index().items():
    put(f"guard_events_{y}", int(n))
G2 = G[G.filed >= PILOT].copy()
N = len(G2)
put("guard_events_ge20240801", N); put("guard_symbols_ge20240801", G2.symbol.nunique())
put("guard_events_ownrows_ge20240801", int((ev.guard_ownrows & (ev.filed >= PILOT)).sum()))

# (대조) 가드에 공시일 당일 값을 쓰면 몇 건인지 — 미래 참조가 섞였는지 가늠용
j0 = ev.join(gd, on=["symbol", "epos"], rsuffix="_d0")
g0 = (j0.close >= GUARD_PX) & (j0.amt20 >= GUARD_AMT) & (j0.full20 == True)
put("guard_events_if_sameday_ge20240801", int((g0 & (ev.filed >= PILOT)).sum()))

# ① 30일 안 서로 다른 매수자 (같은 symbol, filed ∈ [F-30일, F])
P["fdt"] = pd.to_datetime(P.filed)
bys = {s: (d.fdt.values, d.owner_cik.values) for s, d in P.groupby("symbol")}
nb = []
for s, F in zip(G2.symbol.values, pd.to_datetime(G2.filed).values):
    a, b = bys[s]
    mk = (a <= F) & (a >= F - np.timedelta64(30, "D"))
    nb.append(len(set(b[mk])))
G2["nb30"] = nb
put("nb30_ge2", int((G2.nb30 >= 2).sum())); put("nb30_ge3", int((G2.nb30 >= 3).sum()))
put("sameday_buyers_ge2", int((G2.buyers >= 2).sum()))
# ② 금액
put("amt_ge100k", int((G2.amt >= 1e5).sum())); put("amt_ge500k", int((G2.amt >= 5e5).sum()))
put("amt_median", round(float(G2.amt.median()), 0))
put("nb2_and_100k", int(((G2.nb30 >= 2) & (G2.amt >= 1e5)).sum()))
put("nb3_and_500k", int(((G2.nb30 >= 3) & (G2.amt >= 5e5)).sum()))
put("any_officer", int((G2.any_officer == 1).sum()))
put("ev_any_off_price", int(G2.any_off.sum())); put("ev_no_bad_price", int((~G2.any_bad).sum()))
put("ev_px_med_lt5", int((G2.px_med < 5).sum()))
ml = (pd.to_datetime(G2.filed) - pd.to_datetime(G2.maxlag, errors="coerce")).dt.days
put("ev_maxlag_gt4", int((ml > 4).sum())); put("ev_maxlag_gt30", int((ml > 30).sum()))

# ③ 정례 매수자: 같은 (issuer_cik, owner_cik) 가 거래월 기준 직전 3개 연도 같은 달에 모두 P
allP = tx[(tx.code == "P") & td.notna()].copy()
allP["y"] = td[allP.index].dt.year; allP["mth"] = td[allP.index].dt.month
have = set(zip(allP.issuer_cik, allP.owner_cik, allP.y, allP.mth))
ymin = int(tx[td.notna()].assign(y=td.dt.year).query("y>=2015").groupby("y").size().loc[lambda s: s > 5000].index.min())
put("first_full_trans_year", ymin)
Pg = P.merge(G2[["symbol", "filed"]], on=["symbol", "filed"])
Pg["y"] = pd.to_datetime(Pg.trans_date, errors="coerce").dt.year
Pg["mth"] = pd.to_datetime(Pg.trans_date, errors="coerce").dt.month
Pg["routine"] = [all((i, w, y - k, mm) in have for k in (1, 2, 3))
                 for i, w, y, mm in zip(Pg.issuer_cik, Pg.owner_cik, Pg.y, Pg.mth)]
firstP = allP.groupby(["issuer_cik", "owner_cik"]).y.min().rename("y0")
Pg = Pg.join(firstP, on=["issuer_cik", "owner_cik"])
Pg["classifiable"] = Pg.routine | (Pg.y0 <= Pg.y - 3)   # CMP: 직전 3개 연도에 거래 이력이 있어야 분류
e3 = Pg.groupby(["symbol", "filed"]).agg(all_r=("routine", "all"), any_c=("classifiable", "any"))
put("routine_all_events", int(e3.all_r.sum()))
put("routine_classifiable_events_any", int(e3.any_c.sum()))
put("routine_unclassifiable_pct", round(100 * (1 - e3.any_c.mean()), 1))

# ④ 60거래일 겹침 (가드 통과 사건끼리 — 2023-07-13 이후 전부를 앞 사건 후보로)
G = G.sort_values(["symbol", "epos"])
G["prev_gap"] = G.epos - G.groupby("symbol").epos.shift(1)
G["next_gap"] = G.groupby("symbol").epos.shift(-1) - G.epos
H = G[G.filed >= PILOT]
put("prev_within60", int((H.prev_gap <= 60).sum())); put("prev_within60_pct", round(100 * (H.prev_gap <= 60).mean(), 1))
put("prev_within20_pct", round(100 * (H.prev_gap <= 20).mean(), 1))
put("prev_within5_pct", round(100 * (H.prev_gap <= 5).mean(), 1))
put("either_within60_pct", round(100 * ((H.prev_gap <= 60) | (H.next_gap <= 60)).mean(), 1))
put("first_in60", int((~(H.prev_gap <= 60)).sum()))

# ⑤ 월별
mo = G2.filed.str[:7].value_counts().sort_index()
put("months_n", len(mo)); put("month_min", f"{int(mo.min())} ({mo.idxmin()})")
put("month_median", float(mo.median())); put("month_max", f"{int(mo.max())} ({mo.idxmax()})")
mo2 = G2[G2.nb30 >= 2].filed.str[:7].value_counts()
put("month_nb2_min_med_max", f"{int(mo2.min())}/{float(mo2.median())}/{int(mo2.max())}")

# 티커 다대다: 가드 통과 사건의 symbol 이 그 기간 insider_tx 에서 issuer_cik 몇 개에 걸리는지
sc = P[P.filed >= PILOT].groupby("symbol").issuer_cik.nunique()
put("symbols_with_multi_issuer_cik_ge20240801", int((sc > 1).sum()))
put("guard_events_on_multi_cik_symbols", int(G2.symbol.isin(sc[sc > 1].index).sum()))

# ---------- 6. 추가 의심 점검 (a01 을 읽은 뒤 덧붙임) ----------
# (a) 한 공시(accn)에 owner_cik 가 여럿인가 — 공동 신고인이 빠져 있는지
put("accn_with_multi_owner", int((tx.groupby("accn").owner_cik.nunique() > 1).sum()))
# (b) 가드 통과 사건의 issuer_cik 가 지금 cik_ticker 의 그 티커 CIK 와 맞는가 (티커 재사용·변경)
f = ro("us_fundamentals.db")
ct = pd.read_sql("SELECT cik, ticker FROM cik_ticker", f); f.close()
ctset = set(zip(ct.ticker, ct.cik)); cttick = set(ct.ticker)
ei = P.merge(G2[["symbol", "filed"]], on=["symbol", "filed"]).groupby(["symbol", "filed"]).issuer_cik.agg(lambda s: tuple(sorted(set(s))))
put("guard_ev_multi_issuer_cik", int(ei.map(len).gt(1).sum()))
inmap = ei.reset_index().apply(lambda r: any((r.symbol, c) in ctset for c in r.issuer_cik), axis=1)
known = ei.reset_index().symbol.isin(cttick)
put("guard_ev_symbol_not_in_cik_ticker", int((~known).sum()))
put("guard_ev_issuer_cik_mismatch_cik_ticker", int((known & ~inmap).sum()))
put("cik_ticker_tickers_with_multi_cik", int((ct.groupby("ticker").cik.nunique() > 1).sum()))
# (c) 정정 공시 의심: 사건의 모든 행이 더 이른 filed 의 다른 accn 에 같은 (issuer, owner, trans_date, shares, price) 로 이미 있다
k6 = ["issuer_cik", "owner_cik", "trans_date", "shares", "price"]
first = P.groupby(k6, dropna=False).filed.min().rename("first_filed")
Pk = P.join(first, on=k6)
Pk["refiled"] = Pk.first_filed < Pk.filed
er = Pk.groupby(["symbol", "filed"]).refiled.agg(["all", "any"]).reset_index().merge(G2[["symbol", "filed"]], on=["symbol", "filed"])
put("guard_ev_all_rows_refiled_earlier", int(er["all"].sum())); put("guard_ev_any_row_refiled_earlier", int(er["any"].sum()))
# (d) 가드 차이 1건: 자기 행 20개가 달력상 20거래일보다 길게 걸친 사건
dd = ev[ev.guard_ownrows & ~ev.guard_strict][["symbol", "filed"]]
put("guard_ownrows_not_contiguous", ";".join(f"{a}@{b}" for a, b in dd.values))
# (e) 공시일이 주말·휴장일인 가드 통과 사건
put("guard_ev_filed_not_trading_day", int((~G2.f8.isin(dpos)).sum()))
# (f) 금액 0(단가 없음) 사건, 금액 중앙(>0 만), 단가 중앙(>0 만) < 5
put("guard_ev_amt_zero", int((G2.amt <= 0).sum()))
put("amt_median_pos_only", round(float(G2.amt[G2.amt > 0].median()), 0))
pm = P[P.price > 0].groupby(["symbol", "filed"]).price.median().rename("pm")
put("ev_px_med_pos_lt5", int((G2.join(pm, on=["symbol", "filed"]).pm < 5).sum()))
# (g) CMP 식(직전 3개 연도 각각 P 1건 이상) 분류 가능
yy = set(zip(allP.issuer_cik, allP.owner_cik, allP.y))
Pg["cmp"] = [all((i, w, y - k) in yy for k in (1, 2, 3)) for i, w, y in zip(Pg.issuer_cik, Pg.owner_cik, Pg.y)]
put("routine_cmp_classifiable_events", int(Pg.groupby(["symbol", "filed"]).cmp.any().sum()))
# (h) 임원·이사 P 안에서만 본 5개 키 중복
put("dup_excess_rows_within_odP", int(tx[od].duplicated(key, keep="first").sum()))

os.makedirs(OUT, exist_ok=True)
pd.DataFrame(res, columns=["name", "value"]).to_csv(os.path.join(OUT, "r0_recheck_insider.csv"), index=False, encoding="utf-8")
G2.sort_values(["filed", "symbol"])[["symbol", "filed", "rows", "buyers", "nb30", "amt", "g_close", "g_amt20"]].to_csv(
    os.path.join(OUT, "r0_recheck_events.csv"), index=False, encoding="utf-8", float_format="%.6g")
