# -*- coding: utf-8 -*-
"""r0_recheck_misc.py — a04 감사(비가격 자료) 핵심 수치의 독립 재계산.

사용: python r0_recheck_misc.py <DB 폴더>
DB 는 읽기 전용(mode=ro)으로만 연다. 사건 뒤 수익은 계산하지 않는다(건수·보유율·결손만).
출력: research/alpha_engine_20261227/out/r0_recheck_misc.csv (name, value)
"""
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

D = sys.argv[1]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
START = "20230713"
PRICE_MIN = 5.0
AMT_MIN = 1e6
WIN = 20
HOLIDAY_FRAC = 0.10
RES = []


def con(n):
    return sqlite3.connect("file:%s/%s?mode=ro" % (D.replace("\\", "/"), n), uri=True)


def put(name, value):
    RES.append((name, str(value)))
    print("%-58s %s" % (name, value))


# ───────── 1. 거래일 · 가드 ─────────
o = con("us_ohlcv.db")
px = pd.read_sql("select symbol,date,close,volume from daily_ohlcv order by symbol,date", o)
cnt = px.groupby("date").size()
cnt = cnt[cnt.index >= START]
drop = sorted(cnt[cnt < HOLIDAY_FRAC * cnt.max()].index)
tdays = sorted(cnt[cnt >= HOLIDAY_FRAC * cnt.max()].index)
put("tdays_n", len(tdays))
put("tdays_first_last", "%s~%s" % (tdays[0], tdays[-1]))
put("tdays_dropped", ",".join(drop))

# 휴장일 잔행을 뺀 뒤 종목별 행 기준 20개 평균(당일 포함) / 직전 20개(당일 제외)
allcnt = px.groupby("date").size()
bad = set(allcnt[allcnt < HOLIDAY_FRAC * cnt.max()].index)  # 20230713 전의 얇은 날도 같은 기준으로 표시만
px["amt"] = px["close"] * px["volume"]
pv = px[~px["date"].isin(set(drop))].copy()
g = pv.groupby("symbol", sort=False)["amt"]
pv["a20_incl"] = g.transform(lambda s: s.rolling(WIN, min_periods=WIN).mean())
pv["a20_excl"] = g.transform(lambda s: s.shift(1).rolling(WIN, min_periods=WIN).mean())
pv["g_incl"] = (pv["close"] >= PRICE_MIN) & (pv["a20_incl"] >= AMT_MIN)
pv["g_excl"] = (pv["close"] >= PRICE_MIN) & (pv["a20_excl"] >= AMT_MIN)
pt = pv[pv["date"] >= START]
for k in ("g_incl", "g_excl"):
    n = pt.groupby("date")[k].sum().reindex(tdays)
    put("guard_%s_min_med_max_last" % k, "%d / %d / %d / %d" % (n.min(), n.median(), n.max(), n.iloc[-1]))
guard = set(zip(pt.loc[pt["g_incl"], "symbol"], pt.loc[pt["g_incl"], "date"]))
has_px = set(px["symbol"].unique())
td = np.array(tdays)


def prev_td(d8):
    """d8 보다 앞선 마지막 거래일(없으면 None)."""
    i = np.searchsorted(td, d8, side="left") - 1
    return td[i] if i >= 0 else None


def guard_prev(sym, d8):
    p = prev_td(d8)
    return p is not None and (sym, p) in guard


# ───────── 2. rating_changes ─────────
a = con("us_analyst.db")
rc = pd.read_sql("select symbol,ts,firm,to_grade,from_grade,action,pt_action,pt_current from rating_changes", a)
put("rc_rows_symbols", "%d / %d" % (len(rc), rc["symbol"].nunique()))
put("rc_ts_format", "len=%s sample=%s" % (sorted(rc["ts"].str.len().unique()), rc["ts"].iloc[0]))
rc["d10"] = rc["ts"].str[:10]
post = rc[rc["d10"] > "2026-11-12"]
put("rc_after_1112_rows_symbols", "%d / %d" % (len(post), post["symbol"].nunique()))
put("rc_after_1209_rows", int((rc["d10"] > "2026-12-09").sum()))
hd = pd.read_sql("select symbol,fetched from history_done", a).set_index("symbol")["fetched"]
put("rc_after_1112_min_fetched", post["symbol"].map(hd).min())
last = rc.groupby("symbol")["d10"].max()
bins = [("<2026", last < "2026-01-01"), ("2026H1", (last >= "2026-01-01") & (last < "2026-07-01")),
        ("0701~1012", (last >= "2026-07-01") & (last <= "2026-10-12")),
        ("1013~1112", (last >= "2026-10-13") & (last <= "2026-11-12")), ("1113~1209", last > "2026-11-12")]
put("rc_last_event_bins", " · ".join("%s %d" % (k, int(m.sum())) for k, m in bins))
ne = lambda c: float((rc[c].notna() & (rc[c].astype(str).str.strip() != "")).mean())
put("rc_fill", "firm %.4f to %.4f from %.4f pt_cur %.4f pt_act %.4f" % (
    ne("firm"), ne("to_grade"), ne("from_grade"), float((rc["pt_current"].notna() & (rc["pt_current"] > 0)).mean()), ne("pt_action")))
put("rc_pt_current_notnull_incl0", "%.4f" % float(rc["pt_current"].notna().mean()))
r = rc[rc["d10"] >= "2023-07-13"].copy()
put("rc_since_rows_symbols", "%d / %d" % (len(r), r["symbol"].nunique()))
put("rc_since_action", dict(r["action"].value_counts()))
# 시간대: ts 의 시각 분포(UTC 로 보이면 12~17시에 몰림). ET 날짜와 UTC 날짜가 다른 행 수
tsd = pd.to_datetime(r["ts"]).dt.tz_localize("UTC")
r["et8"] = tsd.dt.tz_convert("America/New_York").dt.strftime("%Y%m%d")
r["utc8"] = r["d10"].str.replace("-", "")
put("rc_utc_hour_mode", int(tsd.dt.hour.mode()[0]))
put("rc_et_hour_dist_0-3/4-8/9-15/16-23", "%d / %d / %d / %d" % tuple(
    int(x) for x in np.histogram(tsd.dt.tz_convert("America/New_York").dt.hour, bins=[0, 4, 9, 16, 24])[0]))
put("rc_rows_utcdate!=etdate", int((r["et8"] != r["utc8"]).sum()))
for dcol in ("utc8", "et8"):
    sd = r.groupby(["symbol", dcol]).agg(up=("action", lambda s: (s == "up").any()),
                                         down=("action", lambda s: (s == "down").any()),
                                         nf=("firm", "nunique")).reset_index()
    sd["gp"] = [guard_prev(s, d) for s, d in zip(sd["symbol"], sd[dcol])]
    put("rc_symdays_%s" % dcol, "all %d · firms>=2 %d · up %d · down %d · both %d · up&guard %d · down&guard %d" % (
        len(sd), int((sd["nf"] >= 2).sum()), int(sd["up"].sum()), int(sd["down"].sum()), int((sd["up"] & sd["down"]).sum()),
        int((sd["up"] & sd["gp"]).sum()), int((sd["down"] & sd["gp"]).sum())))
# 중복 의심: 같은 종목·같은 회사·같은 날 2행 이상
dup = r.groupby(["symbol", "firm", "utc8"]).size()
put("rc_same_symbol_firm_day_multi", "%d 묶음 / %d 행" % (int((dup > 1).sum()), int(dup[dup > 1].sum())))
# 주말·휴장일(UTC 날짜가 거래일이 아닌) 상향·하향 행
tdset = set(tdays)
ud = r[r["action"].isin(["up", "down"])]
put("rc_updown_rows_on_non_tday", int((~ud["utc8"].isin(tdset)).sum()))
# 사건 시각이 장중·장후인 비율(ET 09:30 이후) — 당일 종가를 가드에 쓰면 미래 참조가 되는 몫
eth = tsd.dt.tz_convert("America/New_York")
put("rc_updown_et>=0930_share", "%.3f" % float(((eth.dt.hour * 60 + eth.dt.minute) >= 570)[r["action"].isin(["up", "down"])].mean()))

# ───────── 3. eps_snapshot · 옵션 ─────────
ep = pd.read_sql("select date,count(distinct symbol) n,count(*) r from eps_snapshot group by 1 order by 1", a)
put("eps_rows_sessions_format", "%d / %d / %s~%s" % (ep["r"].sum(), len(ep), ep["date"].iloc[0], ep["date"].iloc[-1]))
med = ep["n"].rolling(11, center=True, min_periods=1).median()
part = ep[ep["n"] / med < 0.95]
put("eps_partial_days", " · ".join("%s(%d)" % (d, n) for d, n in zip(part["date"], part["n"])))
put("eps_dates_not_tday", ",".join(sorted(set(ep["date"]) - tdset)))
miss_e = [d for d in tdays if ep["date"].iloc[0] <= d <= ep["date"].iloc[-1] and d not in set(ep["date"])]
put("eps_missing_tdays", ",".join(miss_e))
op = con("us_options.db")
od = pd.read_sql("""select date,count(distinct symbol) ns,count(*) r,
    avg(case when atm_iv_put>=0.08 then 1.0 else 0.0 end) f from option_daily group by 1 order by 1""", op)
put("opt_sessions_range", "%d / %s~%s" % (len(od), od["date"].iloc[0], od["date"].iloc[-1]))
miss_o = [d for d in tdays if od["date"].iloc[0] <= d <= od["date"].iloc[-1] and d not in set(od["date"])]
put("opt_missing_tdays", ",".join(miss_o))
put("opt_dates_not_tday", ",".join(sorted(set(od["date"]) - tdset)))
fake = od[od["f"] < 0.5]
good = od[od["f"] >= 0.5]
put("opt_fake_sessions", "%d (%s~%s) f %.3f~%.3f" % (len(fake), fake["date"].min(), fake["date"].max(), fake["f"].min(), fake["f"].max()))
put("opt_good_sessions", "%d f>=%.3f · ns>=800: %d" % (len(good), good["f"].min(), int((good["ns"] >= 800).sum())))
put("opt_fake_before_20260921_or_after_1221", ",".join(fake[(fake["date"] < "20260921") | (fake["date"] > "20261221")]["date"]))
put("opt_sessions_in_0921_1221", int(((od["date"] >= "20260921") & (od["date"] <= "20261221")).sum()))

# ───────── 4. split_events ─────────
sp = pd.read_sql("select * from split_events", o)
put("split_status", dict(sp["status"].value_counts()))
put("split_ratio_null", "%d/%d · detected null %d" % (sp["ratio"].isna().sum(), len(sp), sp["detected_utc"].isna().sum()))
w = sp[(sp["date"] >= START) & sp["ratio"].notna()]
put("split_since_with_ratio", "%d · ratio<1 %d · ratio>1 %d · ==1 %d · symbols %d" % (
    len(w), int((w["ratio"] < 1).sum()), int((w["ratio"] > 1).sum()), int((w["ratio"] == 1).sum()), w["symbol"].nunique()))
sp["gp"] = [guard_prev(s, d) for s, d in zip(sp["symbol"], sp["date"])]
put("split_guard_prev_all456", int(sp["gp"].sum()))
put("split_guard_prev_since_with_ratio", int(sp.loc[w.index, "gp"].sum()))
dd = sp.dropna(subset=["detected_utc"]).copy()
lag = (pd.to_datetime(dd["detected_utc"].str[:10]) - pd.to_datetime(dd["date"])).dt.days
put("split_detect_lag<=3d", "%d (효력일 %s~%s) · lag<0 %d" % (
    int((lag <= 3).sum()), dd.loc[lag <= 3, "date"].min(), dd.loc[lag <= 3, "date"].max(), int((lag < 0).sum())))
put("split_dup_symbol_within_5d", int((sp.sort_values(["symbol", "date"]).groupby("symbol")["date"].apply(
    lambda s: (pd.to_datetime(s).diff().dt.days <= 5).sum())).sum()))

# ───────── 5. listing_events · membership_events ─────────
s = con("us_seed.db")
le = pd.read_sql("select * from listing_events", s)
put("le_counts", dict(le["event"].value_counts()))
put("le_by_month", le.groupby(["event", le["date"].str[:6]]).size().to_dict())
ld = pd.read_sql("select date,symbol,etf from listing_daily", s)
ldd = sorted(ld["date"].unique())
put("ld_dates", "%d / %s~%s" % (len(ldd), ldd[0], ldd[-1]))
first_row = ld.sort_values("date").groupby("symbol").agg(first=("date", "first"), last=("date", "last"),
                                                        etf_first=("etf", "first"), etf_last=("etf", "last"))
# ETF 판정: NEW 는 그 종목의 첫 행, DISAPPEARED 는 사건일 앞 마지막 행
ldi = ld.set_index(["symbol", "date"])["etf"].sort_index()


def etf_at(sym, d8, ev):
    try:
        x = ldi.loc[sym]
    except KeyError:
        return None
    x = x[x.index >= d8] if ev == "NEW" else x[x.index < d8]
    if len(x) == 0:
        return None
    return x.iloc[0] if ev == "NEW" else x.iloc[-1]


le["etf"] = [etf_at(a_, b_, c_) for a_, b_, c_ in zip(le["symbol"], le["date"], le["event"])]
le["px"] = le["symbol"].isin(has_px)
le["gp"] = [guard_prev(a_, b_) for a_, b_ in zip(le["symbol"], le["date"])]
for ev in ("NEW", "DISAPPEARED"):
    x = le[le["event"] == ev]
    put("le_%s" % ev, "all %d · etf Y %d · N %d · unknown %d · nonETF&px %d · nonETF&px&guard %d · guard(any) %d" % (
        len(x), int((x["etf"] == "Y").sum()), int((x["etf"] == "N").sum()), int(x["etf"].isna().sum()),
        int(((x["etf"] != "Y") & x["px"]).sum()), int(((x["etf"] != "Y") & x["px"] & x["gp"]).sum()), int(x["gp"].sum())))
# 같은 종목이 NEW·DISAPPEARED 를 여러 번(깜빡임)
put("le_symbols_with_multi_events", int((le.groupby("symbol").size() > 1).sum()))
put("le_event_dates_not_tday", "%d행" % int((~le["date"].isin(tdset)).sum()))
me = pd.read_sql("select * from membership_events", s)
put("me_counts", me.groupby(["idx", "event"]).size().to_dict())
put("me_dates", me.groupby("idx")["date"].nunique().to_dict())
put("me_range", "%s~%s" % (me["date"].min(), me["date"].max()))
me["gp"] = [guard_prev(a_, b_) for a_, b_ in zip(me["symbol"], me["date"])]
put("me_guard_prev", me.groupby("event")["gp"].sum().to_dict())
me["px"] = me["symbol"].isin(has_px)
put("me_has_px", me.groupby("event")["px"].sum().to_dict())

# ───────── 6. sector_cache · valuation_rotate ─────────
lastd = tdays[-1]
gl = set(pt.loc[(pt["date"] == lastd) & pt["g_incl"], "symbol"])
sc = pd.read_sql("select symbol,sector from sector_cache", o)
sc_ok = set(sc.loc[sc["sector"].notna() & (sc["sector"].astype(str).str.strip() != ""), "symbol"])
vr = pd.read_sql("select symbol,max(date) d,market_cap from valuation_rotate group by symbol", o)
put("sector_cover_last_guard", "%d/%d (행 있음 %d)" % (len(gl & sc_ok), len(gl), len(gl & set(sc["symbol"]))))
put("valrot_cover_last_guard", "%d/%d (market_cap 있음 %d)" % (
    len(gl & set(vr["symbol"])), len(gl), len(gl & set(vr.loc[vr["market_cap"].notna(), "symbol"]))))

os.makedirs(OUT, exist_ok=True)
pd.DataFrame(RES, columns=["name", "value"]).to_csv(os.path.join(OUT, "r0_recheck_misc.csv"), index=False, encoding="utf-8-sig")
