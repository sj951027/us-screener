# -*- coding: utf-8 -*-
"""a03 감사(short_interest · short_volume_daily)의 핵심 수치 독립 재계산.

사용: python r0_recheck_short.py <DB 폴더>
출력: research/alpha_engine_20261227/out/r0_short_*.csv
읽기 전용(mode=ro). 사건 뒤 수익은 계산하지 않는다 — 건수·분포만.
감사 스크립트(a03_audit_short.py)를 읽기 전에 쓴 정의:
  - 형식 불량 = settlement_date 가 8자리 숫자가 아닌 행
  - 거래일 = daily_ohlcv 날짜 중 >= 20230713 이고 행수가 최대의 10% 이상인 날
  - 가드(결제일 s) = s 이하 마지막 거래일 t 에서 종가 >= 5, t 포함 20거래일 평균(close*volume) >= 1e6
    (20일이 다 있어야 함). 대조용: t 를 뺀 직전 20거래일(g_prev)
  - FINRA 키 = 야후 심볼에서 '-P' 뒤 글자가 있으면 'PR'+글자, 그 밖의 '-' 는 삭제
  - 쌍 = 연속 두 정상 결제일(s_1 -> s0), s0 >= 20231101, 가드는 s0 기준, 직전 잔고 > 0, 둘 다 행 있음
  - 변화율 = short_qty(s0) / short_qty(s_1) - 1
"""
import csv
import os
import re
import sqlite3
import sys

import numpy as np
import pandas as pd

DB = sys.argv[1]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)

MIN_DATE = "20230713"
FIRST_S0 = "20231101"
GUARD_PX = 5.0
GUARD_AMT = 1e6
WIN = 20
SUSPECT_X = 1.5  # 감사와 같은 진단용 문턱(FINRA adv / 야후 평균 거래량 비가 움직인 배수)


def con(name):
    return sqlite3.connect("file:%s/%s?mode=ro" % (DB.replace("\\", "/"), name), uri=True)


def fkey(sym):
    m = re.match(r"^(.+)-P([A-Z]?)$", sym)
    if m:
        return m.group(1) + "PR" + m.group(2)
    return sym.replace("-", "").replace(".", "")


rows = []  # (name, value)


def rec(name, value):
    rows.append((name, value))
    print(name, "=", value)


c = con("us_ohlcv.db")

# ---------- 1. 형식 ----------
tot = c.execute("select count(*) from short_interest").fetchone()[0]
bad = c.execute(
    "select settlement_date, count(*) from short_interest "
    "where not settlement_date glob '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' group by 1"
).fetchall()
nbad = sum(b[1] for b in bad)
rec("si_rows_total", tot)
rec("si_rows_bad", nbad)
rec("si_rows_ok", tot - nbad)
rec("si_bad_values", "; ".join("%r:%d" % (a, b) for a, b in bad))

si = pd.read_sql(
    "select settlement_date s, symbol, short_qty q, avg_daily_vol adv, days_to_cover dtc, market "
    "from short_interest where settlement_date glob '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'",
    c,
)
sdates = sorted(si.s.unique())
rec("si_dates_n", len(sdates))
rec("si_dates_first_last", "%s~%s" % (sdates[0], sdates[-1]))
dd = pd.to_datetime(pd.Series(sdates))
gaps = dd.diff().dt.days.dropna()
rec("si_gap_days_min_med_max", "%d/%d/%d" % (gaps.min(), gaps.median(), gaps.max()))
# 달마다 2개씩인지
permonth = pd.Series([d[:6] for d in sdates]).value_counts()
rec("si_months_not_2", "; ".join("%s:%d" % (k, v) for k, v in sorted(permonth[permonth != 2].items())))
rec("si_dup_key", int(si.duplicated(["s", "symbol"]).sum()))
rec("si_qty_null", int(si.q.isna().sum()))
rec("si_qty_zero", int((si.q == 0).sum()))

# ---------- 2. dtc 출처 ----------
x = si.copy()
adv0 = (x.adv == 0) | x.adv.isna()
calc = (x.q / x.adv.where(~adv0)).round(2)
is_calc = (~adv0) & ((x.dtc - x.q / x.adv.where(~adv0)).abs() <= 0.0051)
is_floor = (~adv0) & (~is_calc) & (x.dtc == 1.0)
is_cap = (~adv0) & (~is_calc) & (x.dtc == 999.99)
rec("dtc_adv0", int(adv0.sum()))
rec("dtc_eq_calc", int(is_calc.sum()))
rec("dtc_floor1", int(is_floor.sum()))
rec("dtc_cap999", int(is_cap.sum()))
rec("dtc_unexplained", int(((~adv0) & ~is_calc & ~is_floor & ~is_cap).sum()))
rec("dtc_floor1_all_have_q_lt_adv", int(((x.q < x.adv) & is_floor).sum()))

# ---------- 3. 가격·가드 ----------
px = pd.read_sql("select symbol, date, close, volume from daily_ohlcv where date >= '20230101'", c)
cnt = px.groupby("date").size()
tdays = sorted(cnt[(cnt.index >= MIN_DATE) & (cnt >= 0.1 * cnt.max())].index)
rec("tdays_n", len(tdays))
rec("tdays_dropped_thin", "; ".join(sorted(cnt[(cnt.index >= MIN_DATE) & (cnt < 0.1 * cnt.max())].index)))
px = px[px.date.isin(tdays)].copy()
px["amt"] = px.close * px.volume
close = px.pivot(index="date", columns="symbol", values="close")
amt = px.pivot(index="date", columns="symbol", values="amt")
vol = px.pivot(index="date", columns="symbol", values="volume")
amt20 = amt.rolling(WIN, min_periods=WIN).mean()       # t 포함
amt20p = amt.shift(1).rolling(WIN, min_periods=WIN).mean()  # t 제외(직전 20일)
tarr = np.array(tdays)


def tday_le(s):
    i = np.searchsorted(tarr, s, side="right") - 1
    return tarr[i] if i >= 0 else None


keys = {sym: fkey(sym) for sym in close.columns}
# 키 충돌(다대일)
inv = {}
for sym, k in keys.items():
    inv.setdefault(k, []).append(sym)
coll = {k: v for k, v in inv.items() if len(v) > 1}
rec("fkey_collisions_all_symbols", len(coll))


def guard(s, prev=False):
    t = tday_le(s)
    a = (amt20p if prev else amt20).loc[t]
    cl = close.loc[t]
    g = cl.index[(cl >= GUARD_PX) & (a >= GUARD_AMT)]
    return t, list(g)


sset = {s: g for s, g in si.groupby("s")}
last = sdates[-1]
t, g = guard(last)
sl = sset[last].set_index("symbol")
have_raw = sum(1 for sym in g if sym in sl.index)
have = [sym for sym in g if keys[sym] in sl.index]
rec("guard_latest_tday", t)
rec("guard_latest_n", len(g))
rec("guard_latest_have_si_rawsym", "%d (%.2f%%)" % (have_raw, 100.0 * have_raw / len(g)))
rec("guard_latest_have_si_fkey", "%d (%.2f%%)" % (len(have), 100.0 * len(have) / len(g)))
rec("guard_latest_qty_pos", sum(1 for sym in have if sl.q[keys[sym]] > 0))
rec("guard_latest_dtc_eq_1", sum(1 for sym in have if sl.dtc[keys[sym]] == 1.0))
_, gp = guard(last, prev=True)
rec("guard_latest_n_prev20_excl_day", len(gp))
rec("guard_latest_sym_diff_incl_vs_excl", len(set(g) ^ set(gp)))
# 가드 종목 키 충돌
kk = pd.Series([keys[s_] for s_ in g])
rec("guard_latest_fkey_dups", int(kk.duplicated().sum()))
# 결제일이 거래일인지
rec("si_dates_not_tday(>=20230713)", "; ".join(s for s in sdates if s >= MIN_DATE and s not in set(tdays)))

cov = []
for s in sdates:
    if s < FIRST_S0:
        continue
    t, g = guard(s)
    idx = set(sset[s].symbol)
    h = sum(1 for sym in g if keys[sym] in idx)
    cov.append((s, t, len(g), h, round(100.0 * h / len(g), 2)))
cov = pd.DataFrame(cov, columns=["s", "tday", "guard_n", "have_si", "pct"])
cov.to_csv(os.path.join(OUT, "r0_short_guard_cover.csv"), index=False)
rec("guard_cover_n_dates", len(cov))
rec("guard_cover_min_med_max", "%.2f/%.2f/%.2f" % (cov.pct.min(), cov.pct.median(), cov.pct.max()))

# ---------- 4. 연속 결제일 쌍 ----------
sp = pd.read_sql("select symbol, date, ratio, status from split_events", c)
ec = pd.read_sql("select symbol, date from event_checked where kind='split'", c)
spl = pd.concat([sp[["symbol", "date"]], ec]).drop_duplicates()
spl_by = spl.groupby("symbol").date.apply(list).to_dict()

# 결제일 창의 야후 평균 거래량: (직전 결제일, s] 거래일 평균
volcs = vol.fillna(0).cumsum()
voln = vol.notna().cumsum()


def yavg(s_prev, s):
    t1 = tday_le(s)
    t0 = tday_le(s_prev)
    if t0 is None:
        return None
    return (volcs.loc[t1] - volcs.loc[t0]) / (voln.loc[t1] - voln.loc[t0]).replace(0, np.nan)


qty_w = si.pivot(index="s", columns="symbol", values="q")
adv_w = si.pivot(index="s", columns="symbol", values="adv")
seed = con("us_seed.db")
first_list = pd.read_sql("select symbol, min(date) first from listing_daily group by symbol", seed).set_index("symbol")["first"]
FIRST_LISTING = first_list.min()
rec("listing_daily_first_snapshot", FIRST_LISTING)
ipos = {d: i for i, d in enumerate(close.index)}


def guard_op(s):
    """감사 스크립트·us_page_data.py 식: 20일 창 평균을 있는 값만으로(skipna) 낸다 + 앵커 규칙 ④(새 코드 등장일 전 제외)."""
    t = tday_le(s)
    i = ipos[t]
    a = amt.iloc[i - WIN + 1: i + 1].mean(axis=0)
    n = amt.iloc[i - WIN + 1: i + 1].notna().sum(axis=0)
    cl = close.loc[t]
    g = cl.index[(cl >= GUARD_PX) & (a >= GUARD_AMT)]
    fl = first_list.reindex(g)
    late = ((fl > FIRST_LISTING) & (fl > t)).fillna(False).values
    return t, list(g[~late]), n


def build_pairs(mode):
    out = []
    for i in range(1, len(sdates)):
        s1, s0 = sdates[i - 1], sdates[i]
        if s0 < FIRST_S0:
            continue
        if mode == "strict":
            t, g = guard(s0)
            nd = None
        else:
            t, g, nd = guard_op(s0)
        _, gp = guard(s0, prev=True)
        k = [keys[x_] for x_ in g]
        df = pd.DataFrame({"s1": s1, "s0": s0, "symbol": g, "fkey": k,
                           "q1": qty_w.loc[s1].reindex(k).values, "q0": qty_w.loc[s0].reindex(k).values,
                           "adv1": adv_w.loc[s1].reindex(k).values, "adv0": adv_w.loc[s0].reindex(k).values})
        df["n20"] = WIN if nd is None else nd.reindex(g).values
        df["ya0"] = yavg(s1, s0).reindex(g).values
        df["ya1"] = yavg(sdates[i - 2], s1).reindex(g).values if i >= 2 else np.nan
        df = df[df.q1.notna() & df.q0.notna() & (df.q1 > 0)].copy()
        df["chg"] = df.q0 / df.q1 - 1.0
        df["rec_split"] = [any(s1 < d <= s0 for d in spl_by.get(x_, ())) for x_ in df.symbol]
        df["g_prev"] = df.symbol.isin(set(gp))
        out.append(df)
    P = pd.concat(out, ignore_index=True)
    r0 = P.adv0 / P.ya0.where(P.ya0 > 0)
    r1 = P.adv1 / P.ya1.where(P.ya1 > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        sh = (r0 / r1).values
    # 감사 식: 0 이나 inf 도 '의심'(FINRA adv = 0 인 결제분이 끼면 걸린다)
    P["suspect_audit"] = (sh > SUSPECT_X) | (sh < 1 / SUSPECT_X)
    # 내 식: 두 비가 모두 양수·유한일 때만
    okr = np.isfinite(sh) & (sh > 0)
    P["suspect"] = okr & ((sh > SUSPECT_X) | (sh < 1 / SUSPECT_X))
    P["adv_zero_any"] = (P.adv0 == 0) | (P.adv1 == 0)
    return P


def report(P, tag):
    rec(tag + "pairs_n", len(P))
    rec(tag + "pairs_n_datepairs", P.s0.nunique())
    rec(tag + "pairs_dup_(s0,fkey)", int(P.duplicated(["s0", "fkey"]).sum()))
    rec(tag + "pairs_window_lt20days", int((P.n20 < WIN).sum()))
    rec(tag + "pairs_rec_split", int(P.rec_split.sum()))
    rec(tag + "pairs_rec_split_s0_lt_20260827", int((P.rec_split & (P.s0 < "20260827")).sum()))
    rec(tag + "pairs_suspect_auditdef", int(P.suspect_audit.sum()))
    rec(tag + "pairs_suspect_positive_only", int(P.suspect.sum()))
    rec(tag + "pairs_suspect_auditdef_due_to_adv0", int((P.suspect_audit & ~P.suspect).sum()))
    rec(tag + "pairs_rec_and_suspect_auditdef", int((P.rec_split & P.suspect_audit).sum()))
    rec(tag + "drop30_noexcl", int((P.chg <= -0.30).sum()))
    rec(tag + "drop50_noexcl", int((P.chg <= -0.50).sum()))
    rec(tag + "drop30_in_lt20days", int(((P.chg <= -0.30) & (P.n20 < WIN)).sum()))
    alld = sorted(P.s0.unique())
    for ex, C in (("exA", P[~P.rec_split & ~P.suspect_audit]), ("exM", P[~P.rec_split & ~P.suspect])):
        t2 = tag + ex + "_"
        rec(t2 + "pairs_after_excl", len(C))
        qs = C.chg.quantile([0.001, 0.01, 0.05, 0.10, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99])
        rec(t2 + "chg_q(p0.1,1,5,10,25,50,75,90,95,99)", "/".join("%.4f" % v for v in qs))
        rec(t2 + "chg_neg_share", "%.4f" % (C.chg < 0).mean())
        for thr, nm in ((-0.30, "30"), (-0.50, "50")):
            e = C[C.chg <= thr]
            per = e.groupby("s0").size().reindex(alld, fill_value=0)
            rec(t2 + "drop%s" % nm, len(e))
            rec(t2 + "drop%s_per_date_min_med_max" % nm, "%d/%.0f/%d" % (per.min(), per.median(), per.max()))
            rec(t2 + "drop%s_last10" % nm, " ".join(str(v) for v in per.tail(10)))
            rec(t2 + "drop%s_guard_prev20_too" % nm, int(e.g_prev.sum()))
    per = pd.DataFrame({"pairs": P.groupby("s0").size(),
                        "drop30_noexcl": P[P.chg <= -0.3].groupby("s0").size(),
                        "drop50_noexcl": P[P.chg <= -0.5].groupby("s0").size(),
                        "drop30_exA": P[(P.chg <= -0.3) & ~P.rec_split & ~P.suspect_audit].groupby("s0").size(),
                        "drop50_exA": P[(P.chg <= -0.5) & ~P.rec_split & ~P.suspect_audit].groupby("s0").size(),
                        "drop30_exM": P[(P.chg <= -0.3) & ~P.rec_split & ~P.suspect].groupby("s0").size(),
                        "drop50_exM": P[(P.chg <= -0.5) & ~P.rec_split & ~P.suspect].groupby("s0").size()}).fillna(0).astype(int)
    per.to_csv(os.path.join(OUT, "r0_short_drop_by_date_%s.csv" % tag.strip("_")))
    rec(tag + "pairs_per_date_min_max", "%d/%d" % (per.pairs.min(), per.pairs.max()))


t_, g_op, n_op = guard_op(last)
rec("guard_op_latest_n", len(g_op))
rec("guard_op_latest_have_si", sum(1 for x_ in g_op if keys[x_] in sl.index))
rec("guard_op_latest_window_lt20", int((n_op.reindex(g_op) < WIN).sum()))
rec("guard_op_latest_dtc_eq_1", sum(1 for x_ in g_op if keys[x_] in sl.index and sl.dtc[keys[x_]] == 1.0))
rec("guard_strict_only_latest", " ".join(sorted(set(guard(last)[1]) - set(g_op))))
PS = build_pairs("strict")
report(PS, "strict_")
P = build_pairs("op")
report(P, "op_")
C = P[~P.rec_split & ~P.suspect_audit]

# ---------- 5. 급감 ∩ 직전 잔고/발행주식수 ----------
vr = pd.read_sql("select symbol, date, shares from valuation_rotate where shares > 0", c)
vr = vr.sort_values(["symbol", "date"])
vr_by = {k: (v.date.values, v.shares.values) for k, v in vr.groupby("symbol")}


def shares_asof(sym, d):
    z = vr_by.get(sym)
    if z is None:
        return np.nan
    i = np.searchsorted(z[0], d, side="right") - 1
    return z[1][i] if i >= 0 else np.nan


C = C.copy()
C["sh"] = [shares_asof(a_, b_) for a_, b_ in zip(C.symbol, C.s1)]
C["sir"] = C.q1 / C.sh
rec("shares_first_s0_with_any", C[C.sh.notna()].s0.min())
rec("shares_datepairs_with_any", int(C[C.sh.notna()].s0.nunique()))
W = C[C.s0 >= C[C.sh.notna()].s0.min()]
rec("shares_cover_all_pairs_in_window", "%.3f" % W.sh.notna().mean())
for thr, nm in ((-0.30, "30"), (-0.50, "50")):
    e = W[W.chg <= thr]
    rec("drop%s_window_n" % nm, len(e))
    rec("drop%s_window_has_shares" % nm, int(e.sh.notna().sum()))
    for lv in (0.05, 0.10):
        ee = e[e.sir >= lv]
        pe = ee.groupby("s0").size().reindex(sorted(W.s0.unique()), fill_value=0)
        rec("drop%s_sir_ge_%.2f" % (nm, lv), "%d (per-date median %.0f)" % (len(ee), pe.median()))

# ---------- 6. 분할 전후(비율 있는 사건) ----------
spr = sp[sp.ratio.notna() & (sp.ratio > 0)].copy()
rec("split_events_with_ratio", len(spr))
sarr = np.array(sdates)
res = []
for _, r in spr.iterrows():
    later = spr[(spr.symbol == r.symbol) & (spr.date > r.date)]
    i = np.searchsorted(sarr, r.date, side="left")  # 첫 결제일 >= 분할일
    if i <= 0 or i >= len(sarr):
        continue
    sb, sa = sarr[i - 1], sarr[i]
    k = keys.get(r.symbol, fkey(r.symbol))
    b = sset[sb].set_index("symbol")
    a = sset[sa].set_index("symbol")
    if k in b.index and k in a.index and b.q[k] > 0:
        res.append((r.symbol, r.date, r.ratio, len(later) == 0, sb, sa, b.q[k], a.q[k], a.q[k] / b.q[k]))
R = pd.DataFrame(res, columns=["symbol", "date", "ratio", "is_last", "s_before", "s_after", "q_before", "q_after", "after_over_before"])
R.to_csv(os.path.join(OUT, "r0_short_split_step.csv"), index=False)
rec("split_step_pairs_all", len(R))
rec("split_step_med_after_over_before_all", "%.4f" % R.after_over_before.median())
L = R[R.is_last]
rec("split_step_pairs_last", len(L))
rec("split_step_med_after_over_before_last", "%.4f" % L.after_over_before.median())
rec("split_step_ratio_field_median_last", "%.4f" % L.ratio.median())
rec("split_step_last_within_0.5_2", int(((L.after_over_before >= 0.5) & (L.after_over_before <= 2)).sum()))

# ---------- 7. short_volume_daily ----------
c2 = con("us_shortvol.db")
sv = pd.read_sql("select date, symbol, total_vol from short_volume_daily", c2)
rec("sv_rows", len(sv))
rec("sv_symbols", int(sv.symbol.nunique()))
svd = sorted(sv.date.unique())
rec("sv_dates", "%s~%s n=%d" % (svd[0], svd[-1], len(svd)))
rec("sv_date_format_bad", int((~sv.date.str.fullmatch(r"\d{8}")).sum()))
allt = sorted(cnt[(cnt >= 0.1 * cnt.max())].index)
exp = [d for d in allt if svd[0] <= d <= svd[-1]]
rec("sv_expected_tdays", len(exp))
rec("sv_missing_days", "; ".join(d for d in exp if d not in set(svd)))
rec("sv_extra_days", "; ".join(d for d in svd if d not in set(exp)))
pxa = pd.read_sql("select symbol, date, close, volume from daily_ohlcv where date >= '20230501'", c)
m = sv.merge(pxa, on=["date", "symbol"])
m = m[(m.total_vol > 0) & (m.volume > 0)]
rr = m.total_vol / m.volume
rec("sv_ratio_n", len(m))
rec("sv_ratio_median", "%.4f" % rr.median())
rec("sv_ratio_sum", "%.4f" % (m.total_vol.sum() / m.volume.sum()))
rec("sv_ratio_gt1_share", "%.4f" % (rr > 1).mean())
# 최근 60거래일 · 가드(각 날짜 기준, 당일 포함 20일)
l60 = tdays[-60:]
gm = ((close.loc[l60] >= GUARD_PX) & (amt20.loc[l60] >= GUARD_AMT)).stack()
gm = gm[gm].reset_index()
gm.columns = ["date", "symbol", "g"]
m2 = m.merge(gm[["date", "symbol"]], on=["date", "symbol"])
r2 = m2.total_vol / m2.volume
rec("sv60_guard_n", len(m2))
rec("sv60_guard_median", "%.4f" % r2.median())
rec("sv60_guard_sum", "%.4f" % (m2.total_vol.sum() / m2.volume.sum()))
rec("sv60_guard_gt1_share", "%.4f" % (r2 > 1).mean())

with open(os.path.join(OUT, "r0_short_summary.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["name", "value"])
    w.writerows(rows)
