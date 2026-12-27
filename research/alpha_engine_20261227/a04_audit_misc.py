# -*- coding: utf-8 -*-
"""a04 — 나머지 비가격 자료 전수 감사 (2026-12-27, alpha_engine 준비 단계).

쓰는 법:  python research/alpha_engine_20261227/a04_audit_misc.py <DB 폴더>
  - DB 는 sqlite URI 'file:...?mode=ro' 로만 연다(읽기 전용). 네트워크 호출 없음.
  - 건수·기간·보유율·결손·분포만 센다. **사건 뒤 수익은 계산하지 않는다.**
  - 표는 research/alpha_engine_20261227/out/a04_*.csv (다시 돌리면 같은 파일).

기준(정본 US_PROJECT_KNOWLEDGE.md §3-3 에서 가져온 값 — 이 스크립트가 고른 값이 아님):
  START        = 20230713   과거 구간 날짜 목록의 시작
  HOLIDAY_FRAC = 0.10       행수가 최대의 10% 미만인 날은 휴장일 잔행
  가드          = 종가 >= 5 · 20거래일(당일 포함) 평균 거래대금(close*volume) >= 1e6
                  (research/us_anchor_batch_recheck_20261226.py 160행과 같은 식)
  RATING_CUT   = 2026-11-12  등급 변경 '못 받음' 경계
  IV_REAL_MIN  = 0.08        풋 IV 실질 채움 기준(이슈 #11)
  SNAP_MIN     = 0.95        추정치 스냅샷 보유율 기준(v38 SNAP_COMPLETE_MIN) — 여기서는 앞뒤 5세션 중앙값 대비
"""
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

START = "20230713"
HOLIDAY_FRAC = 0.10
PX_MIN = 5.0
AMT_MIN = 1e6
AMT_WIN = 20
RATING_CUT = "2026-11-12"
IV_REAL_MIN = 0.08
SNAP_MIN = 0.95
FIRST_LISTING = "20260712"

if len(sys.argv) < 2:
    sys.exit("usage: a04_audit_misc.py <DB folder>")
DB = sys.argv[1].replace("\\", "/").rstrip("/")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)


def con(name):
    return sqlite3.connect("file:" + DB + "/" + name + "?mode=ro", uri=True)


def rd(c, sql, params=()):
    return pd.read_sql_query(sql, c, params=params)


def save(df, name):
    df.to_csv(os.path.join(OUT, name), index=False, encoding="utf-8-sig", lineterminator="\n")
    print("  ->", name, len(df), "rows")


def ymd(s):   # 'YYYY-MM-DD...' -> 'YYYYMMDD'
    return s.str.slice(0, 4) + s.str.slice(5, 7) + s.str.slice(8, 10)


A, O, H, S, M = con("us_analyst.db"), con("us_options.db"), con("us_ohlcv.db"), con("us_seed.db"), con("us_market.db")

# ───────────────────────── 1. 거래일 목록 · 가드 유니버스 ─────────────────────────
print("[1] daily_ohlcv 거래일 · 가드 유니버스")
px = rd(H, "SELECT symbol, date, close, volume FROM daily_ohlcv WHERE date >= ?", (START,))
nrow = px.groupby("date").size()
keep = nrow[nrow >= HOLIDAY_FRAC * nrow.max()].index
dropped = nrow[nrow < HOLIDAY_FRAC * nrow.max()]
px = px[px["date"].isin(keep)]
cc = px.pivot(index="date", columns="symbol", values="close").sort_index()
vv = px.pivot(index="date", columns="symbol", values="volume").sort_index()
# (재검 r0 수정) 처음 판은 rolling(20, min_periods=1) 이라 가격이 1~19일뿐인 종목(새 상장 · 20230713 직후 전 종목)이
# '20일 평균' 없이 가드를 통과했다. a01 과 같은 식으로 맞춘다: 종목별 자기 행 기준 당일 포함 20개가 다 있어야 한다.
# 창을 채우려고 20230713 앞 행도 읽는다(그 앞 이력은 재수집 종목에만 있다 → 첫 19거래일은 그 종목들만 통과).
pa = rd(H, "SELECT symbol, date, close, volume FROM daily_ohlcv ORDER BY symbol, date")
pa = pa[~pa["date"].isin(set(dropped.index))]
pa["amt"] = pa["close"] * pa["volume"]
pa["amt20"] = pa.groupby("symbol", sort=False)["amt"].transform(lambda s: s.rolling(AMT_WIN, min_periods=AMT_WIN).mean())
pa["g"] = (pa["close"] >= PX_MIN) & (pa["amt20"] >= AMT_MIN)
guard = pa[pa["date"] >= START].pivot(index="date", columns="symbol", values="g").reindex(index=cc.index, columns=cc.columns)
guard = guard.where(guard.notna(), False).astype(bool)
amt1 = (cc * vv).rolling(AMT_WIN, min_periods=1).mean()     # 처음 판의 식(비교용으로만 남긴다)
guard_minp1 = (cc >= PX_MIN) & (amt1 >= AMT_MIN)
TD = list(cc.index)                                          # 거래일 목록
uni = pd.DataFrame({"date": TD, "n_rows": nrow.reindex(TD).values, "n_guard": guard.sum(axis=1).values})
save(uni, "a04_universe_by_date.csv")
save(pd.DataFrame({"date": TD, "n_guard": guard.sum(axis=1).values, "n_guard_minp1": guard_minp1.sum(axis=1).values}),
     "a04_universe_guard_def_compare.csv")
save(dropped.rename("n_rows").reset_index(), "a04_ohlcv_dropped_dates.csv")
first_seen_px = px.groupby("symbol")["date"].min()
last_seen_px = px.groupby("symbol")["date"].max()
guard_last = set(guard.columns[guard.iloc[-1].values])
print("   거래일", len(TD), TD[0], "~", TD[-1], "| 뺀 날", list(dropped.index), "| 마지막 날 가드", len(guard_last))


def guard_on(sym, d):
    """사건일 d(YYYYMMDD) 직전 거래일에 가드 통과였는가 — 사건 '전' 값만 쓴다."""
    i = np.searchsorted(TD, d) - 1
    if i < 0 or sym not in guard.columns:
        return False
    return bool(guard.iat[i, guard.columns.get_loc(sym)])


def td_between(a, b):
    return [d for d in TD if a <= d <= b]


summary, perdate = [], []


def add_summary(table, db, date_col, date_fmt, rows, n_sym, counts, note="", key=None):
    """counts: Series(index=YYYYMMDD 날짜, 값=그 날 종목 수) 또는 None."""
    row = {"table": table, "db": db, "date_col": date_col, "date_format": date_fmt, "rows": rows, "n_symbols": n_sym}
    if counts is not None and len(counts):
        counts = counts.sort_index()
        lo, hi = counts.index.min(), counts.index.max()
        tds = td_between(lo, hi)
        miss = [d for d in tds if d not in counts.index]
        extra = [d for d in counts.index if d not in set(TD) and d <= TD[-1] and d >= TD[0]]
        after = [d for d in counts.index if d > TD[-1]]
        row.update({"date_min": lo, "date_max": hi, "n_dates": len(counts),
                    "sym_per_date_min": int(counts.min()), "sym_per_date_median": float(counts.median()),
                    "sym_per_date_max": int(counts.max()),
                    "n_trading_days_in_range": len(tds), "n_missing_trading_days": len(miss),
                    "missing_trading_days": " ".join(miss),
                    "n_non_trading_labels": len(extra), "non_trading_labels": " ".join(extra),
                    "labels_after_last_price_day": " ".join(after)})
        for d, n in counts.items():
            perdate.append({"table": key or table, "date": d, "n_symbols": int(n)})
    row["note"] = note
    summary.append(row)


# ───────────────────────── 2. us_analyst.db ─────────────────────────
print("[2] rating_changes")
rc = rd(A, "SELECT symbol, ts, firm, to_grade, from_grade, action, pt_action, pt_current, pt_prior FROM rating_changes")
rc["d"] = ymd(rc["ts"])
hd = rd(A, "SELECT symbol, fetched, n FROM history_done")
add_summary("rating_changes", "us_analyst.db", "ts", "YYYY-MM-DDTHH:MM:SS (len 19, 시간대 표기 없음)", len(rc), rc["symbol"].nunique(),
            rc[rc["d"] >= START].groupby("d")["symbol"].nunique(),
            note="종목별 사건 이력(스냅샷 아님) — 날짜별 종목 수·빈 거래일은 20230713 이후 사건이 있는 날 기준. history_done %d종목(n=0 %d)" % (len(hd), int((hd["n"] == 0).sum())))

last = rc.groupby("symbol")["ts"].max().rename("last_ts").reset_index().merge(hd, on="symbol", how="left")
last["last_month"] = last["last_ts"].str.slice(0, 7)
last["fetched_bucket"] = np.where(last["fetched"].isna(), "no_history_done",
                                  np.where(last["fetched"] >= "2026-12-22", "fetched>=2026-12-22", "fetched<2026-12-22"))
last["last_bucket"] = np.select(
    [last["last_ts"].str.slice(0, 10) > "2026-12-09", last["last_ts"].str.slice(0, 10) > RATING_CUT,
     last["last_ts"].str.slice(0, 10) >= "2026-10-13", last["last_ts"].str.slice(0, 10) >= "2026-07-01",
     last["last_ts"].str.slice(0, 10) >= "2026-01-01"],
    ["after_2026-12-09", "2026-11-13~12-09", "2026-10-13~11-12", "2026-07-01~10-12", "2026-01-01~06-30"], default="before_2026")
dist = last.groupby(["last_bucket", "fetched_bucket"]).size().rename("n_symbols").reset_index()
save(dist, "a04_rating_last_event_dist.csv")
save(last.groupby("last_month").size().rename("n_symbols").reset_index().tail(24), "a04_rating_last_event_by_month.csv")

post = rc[rc["ts"].str.slice(0, 10) > RATING_CUT]
post_by_day = post.groupby("d").agg(n_events=("symbol", "size"), n_symbols=("symbol", "nunique")).reset_index()
save(post_by_day, "a04_rating_after_cut_by_day.csv")
# 직전 같은 길이 창과 비교(받아진 정도) — 9~11월 월별 건수
rc["ym"] = rc["ts"].str.slice(0, 7)
by_month = rc[rc["d"] >= START].groupby(["ym", "action"]).size().unstack(fill_value=0)
by_month["all"] = by_month.sum(axis=1)
by_month["n_symbols"] = rc[rc["d"] >= START].groupby("ym")["symbol"].nunique()
save(by_month.reset_index(), "a04_rating_by_month.csv")

hd_new = set(hd.loc[hd["fetched"] >= "2026-12-22", "symbol"])
rs = rc[rc["d"] >= START]
checks = [
    ("ts_min", rc["ts"].min()), ("ts_max", rc["ts"].max()),
    ("rows", len(rc)), ("symbols", rc["symbol"].nunique()), ("firms_distinct", rc["firm"].nunique()),
    ("firm_nonempty_share", round(float((rc["firm"].fillna("").str.strip() != "").mean()), 6)),
    ("to_grade_nonempty_share", round(float((rc["to_grade"].fillna("").str.strip() != "").mean()), 6)),
    ("from_grade_nonempty_share", round(float((rc["from_grade"].fillna("").str.strip() != "").mean()), 6)),
    ("pt_current_nonnull_share", round(float(rc["pt_current"].notna().mean()), 6)),
    ("pt_current_positive_share", round(float((rc["pt_current"] > 0).mean()), 6)),   # (재검 r0) 0 은 값 없음 표시 — NULL 은 없다
    ("pt_prior_nonnull_share", round(float(rc["pt_prior"].notna().mean()), 6)),
    ("pt_action_nonnull_share", round(float(rc["pt_action"].notna().mean()), 6)),
    ("events_after_%s" % RATING_CUT, len(post)), ("symbols_with_event_after_cut", post["symbol"].nunique()),
    ("events_after_2026-12-09", int((rc["ts"].str.slice(0, 10) > "2026-12-09").sum())),
    ("history_done_symbols", len(hd)), ("history_done_fetched>=2026-12-22", len(hd_new)),
    ("history_done_fetched<2026-12-22", int((hd["fetched"] < "2026-12-22").sum())),
    ("history_done_n0", int((hd["n"] == 0).sum())),
    ("post_cut_events_in_symbols_fetched>=12-22", int(post["symbol"].isin(hd_new).sum())),
    ("post_cut_events_in_symbols_fetched<12-22", int((~post["symbol"].isin(hd_new)).sum())),
    ("symbols_fetched>=12-22_with_any_event", int(rc.loc[rc["symbol"].isin(hd_new), "symbol"].nunique())),
    ("symbols_fetched>=12-22_with_post_cut_event", int(post.loc[post["symbol"].isin(hd_new), "symbol"].nunique())),
    ("events_since_%s" % START, len(rs)), ("symbols_since_%s" % START, rs["symbol"].nunique()),
    ("events_since_START_to_cut", int((rs["ts"].str.slice(0, 10) <= RATING_CUT).sum())),
]
for a in ["up", "down", "init", "reit", "main"]:
    checks.append(("since_START_action_%s" % a, int((rs["action"] == a).sum())))
for p in ["Raises", "Lowers", "Announces", "Maintains"]:
    checks.append(("since_START_pt_%s" % p, int((rs["pt_action"].fillna("").str.lower() == p.lower()).sum())))
sd = rs.groupby(["symbol", "d"]).agg(n=("firm", "size"), ups=("action", lambda x: (x == "up").sum()), downs=("action", lambda x: (x == "down").sum()))
checks += [("since_START_symbol_days", len(sd)), ("since_START_symbol_days_with_2plus_firms", int((sd["n"] >= 2).sum())),
           ("since_START_symbol_days_with_upgrade", int((sd["ups"] > 0).sum())),
           ("since_START_symbol_days_with_downgrade", int((sd["downs"] > 0).sum())),
           ("since_START_symbol_days_with_both", int(((sd["ups"] > 0) & (sd["downs"] > 0)).sum()))]
# 사건 전날 가드 통과 여부(상향·하향 종목일)
ud = sd[(sd["ups"] > 0) | (sd["downs"] > 0)].reset_index()
ud["guard_prev"] = [guard_on(s, d) for s, d in zip(ud["symbol"], ud["d"])]
checks += [("since_START_updown_symbol_days_guard_prev_day", int(ud["guard_prev"].sum())),
           ("since_START_upgrade_symbol_days_guard_prev_day", int((ud["guard_prev"] & (ud["ups"] > 0)).sum())),
           ("since_START_downgrade_symbol_days_guard_prev_day", int((ud["guard_prev"] & (ud["downs"] > 0)).sum()))]
cov = len(set(rc["symbol"]) & guard_last)
checks += [("last_day_guard_universe", len(guard_last)), ("last_day_guard_symbols_with_any_rating_row", cov),
           ("last_day_guard_symbols_in_history_done", len(set(hd["symbol"]) & guard_last))]
save(pd.DataFrame(checks, columns=["key", "value"]), "a04_rating_checks.csv")

print("[2] eps_snapshot · run_log")
ep = rd(A, "SELECT date, symbol, period, eps_cur, eps_7d, eps_30d, eps_60d, eps_90d, up7, up30, down7, down30, n_analysts FROM eps_snapshot")
epc = ep.groupby("date")["symbol"].nunique()
add_summary("eps_snapshot", "us_analyst.db", "date", "YYYYMMDD", len(ep), ep["symbol"].nunique(), epc,
            note="종목×기간 4개(0q·+1q·0y·+1y). 날짜 = 세션 라벨")
rl = rd(A, "SELECT * FROM run_log ORDER BY date")
e = epc.sort_index().rename("n_symbols").reset_index()
e["neighbor_median"] = e["n_symbols"].rolling(11, center=True, min_periods=3).median()
e["ratio"] = (e["n_symbols"] / e["neighbor_median"]).round(4)
e["partial"] = (e["ratio"] < SNAP_MIN).astype(int)
e = e.merge(rl[["date", "snap_ok", "snap_fail", "started_utc"]], on="date", how="left")
fill = ep.groupby("date").agg(eps_cur_null=("eps_cur", lambda x: round(float(x.isna().mean()), 4)),
                              eps_30d_null=("eps_30d", lambda x: round(float(x.isna().mean()), 4)),
                              up30_null=("up30", lambda x: round(float(x.isna().mean()), 4)),
                              n_analysts_null=("n_analysts", lambda x: round(float(x.isna().mean()), 4))).reset_index()
e = e.merge(fill, on="date", how="left")
save(e, "a04_eps_by_date.csv")
add_summary("run_log", "us_analyst.db", "date", "YYYYMMDD", len(rl), None, pd.Series(1, index=rl["date"]),
            note="실행 기록. snap_ok=0 행 %d · started_utc NULL %d/%d · 표에 없는데 eps 가 있는 날 %d" % (
                int((rl["snap_ok"] == 0).sum()), int(rl["started_utc"].isna().sum()), len(rl), len(set(epc.index) - set(rl["date"]))))
rl2 = rl.merge(epc.rename("eps_symbols_in_table").reset_index(), on="date", how="outer").sort_values("date")
rl2["is_trading_day"] = rl2["date"].isin(TD).astype(int)
save(rl2, "a04_analyst_run_log.csv")

# ───────────────────────── 3. us_options.db ─────────────────────────
print("[3] option_daily · option_term · snapshot_log")
od = rd(O, "SELECT date, symbol, expiry, dte, spot, call_oi, put_oi, call_vol, put_vol, atm_iv_call, atm_iv_put, skew_iv, n_strikes FROM option_daily")
sl = rd(O, "SELECT * FROM snapshot_log ORDER BY date")
odc = od.groupby("date")["symbol"].nunique()
add_summary("option_daily", "us_options.db", "date", "YYYYMMDD (expiry 는 YYYY-MM-DD)", len(od), od["symbol"].nunique(), odc,
            note="종목×만기(종목당 만기 수 중앙 %.1f). spot 은 그날 명목가" % od.groupby(["date", "symbol"]).size().median())
od["iv_put_real"] = od["atm_iv_put"] >= IV_REAL_MIN
od["iv_call_real"] = od["atm_iv_call"] >= IV_REAL_MIN
od["oi0"] = (od["call_oi"].fillna(0) + od["put_oi"].fillna(0)) == 0
g = od.groupby("date")
ses = pd.DataFrame({
    "n_symbols": g["symbol"].nunique(), "n_rows": g.size(),
    "iv_put_null_share": g["atm_iv_put"].apply(lambda x: x.isna().mean()).round(4),
    "iv_put_real_share": g["iv_put_real"].mean().round(4),
    "iv_call_real_share": g["iv_call_real"].mean().round(4),
    "skew_null_share": g["skew_iv"].apply(lambda x: x.isna().mean()).round(4),
    "skew_zero_rows": g["skew_iv"].apply(lambda x: int((x == 0).sum())),
    "oi_zero_share": g["oi0"].mean().round(4),
    "iv_put_median_nonnull": g["atm_iv_put"].median().round(4),
}).reset_index()
symreal = od.groupby(["date", "symbol"])["iv_put_real"].any().groupby("date").mean().round(4).rename("sym_any_real_put_iv_share").reset_index()
ses = ses.merge(symreal, on="date").merge(sl[["date", "planned", "done", "fail", "cut", "empty", "started_utc"]], on="date", how="left")
ses["next_cal_day_is_trading_day"] = [int((pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y%m%d") in set(TD)) for d in ses["date"]]
ses["weekday"] = [pd.Timestamp(d).day_name()[:3] for d in ses["date"]]
ses["lt800"] = (ses["n_symbols"] < 800).astype(int)
save(ses, "a04_option_sessions.csv")

ot = rd(O, "SELECT * FROM option_term")
otc = ot.groupby("date")["symbol"].nunique()
ivcols = [c for c in ot.columns if "_iv_" in c]
add_summary("option_term", "us_options.db", "date", "YYYYMMDD (expiry 는 YYYY-MM-DD)", len(ot), ot["symbol"].nunique(), otc,
            note="v41 저녁 수집분부터. IV 열 비NULL 비율(열 평균) %.3f · 0.08 이상 %.3f · near_quoted>0 %.3f" % (
                float(ot[ivcols].notna().mean().mean()), float((ot[ivcols] >= IV_REAL_MIN).mean().mean()), float((ot["near_quoted"] > 0).mean())))
add_summary("snapshot_log", "us_options.db", "date", "YYYYMMDD", len(sl), None, pd.Series(sl["done"].values, index=sl["date"]),
            note="실행 기록(n_symbols 칸 = done). started_utc NULL %d/%d · done=0 행 %d · cut>0 행 %d" % (
                int(sl["started_utc"].isna().sum()), len(sl), int((sl["done"] == 0).sum()), int((sl["cut"].fillna(0) > 0).sum())))
save(sl, "a04_option_snapshot_log.csv")

# ───────────────────────── 4. us_ohlcv.db 의 비가격 표 ─────────────────────────
print("[4] split_events · event_checked · valuation_rotate · sector_cache")
se = rd(H, "SELECT * FROM split_events")
se["det_d"] = ymd(se["detected_utc"].fillna(""))
se["lag_days"] = [(pd.Timestamp(b) - pd.Timestamp(a)).days if b else np.nan for a, b in zip(se["date"], se["det_d"])]
se["direction"] = np.select([se["ratio"].isna(), se["ratio"] > 1, se["ratio"] < 1], ["ratio_null", "forward(>1)", "reverse(<1)"], default="ratio=1")
se["in_window"] = (se["date"] >= START).astype(int)
se["guard_prev"] = [guard_on(s, d) for s, d in zip(se["symbol"], se["date"])]
st = se.groupby("status").agg(n=("symbol", "size"), n_symbols=("symbol", "nunique"), ratio_null=("ratio", lambda x: int(x.isna().sum())),
                              detected_null=("detected_utc", lambda x: int(x.isna().sum())),
                              date_min=("date", "min"), date_max=("date", "max"),
                              lag_days_median=("lag_days", "median"), lag_le3=("lag_days", lambda x: int((x <= 3).sum())),
                              guard_prev_day=("guard_prev", "sum")).reset_index()
tot = pd.DataFrame([{"status": "ALL", "n": len(se), "n_symbols": se["symbol"].nunique(), "ratio_null": int(se["ratio"].isna().sum()),
                     "detected_null": int(se["detected_utc"].isna().sum()), "date_min": se["date"].min(), "date_max": se["date"].max(),
                     "lag_days_median": se["lag_days"].median(), "lag_le3": int((se["lag_days"] <= 3).sum()),
                     "guard_prev_day": int(se["guard_prev"].sum())}])
save(pd.concat([st, tot], ignore_index=True), "a04_split_status.csv")
sy = se.assign(year=se["date"].str.slice(0, 4)).groupby(["year", "direction"]).size().unstack(fill_value=0).reset_index()
save(sy, "a04_split_by_year_direction.csv")
save(se.assign(ym=se["date"].str.slice(0, 6)).groupby(["ym", "status"]).size().unstack(fill_value=0).reset_index(), "a04_split_by_month_status.csv")
add_summary("split_events", "us_ohlcv.db", "date", "YYYYMMDD (detected_utc·checked_utc 는 YYYY-MM-DDTHH:MM:SSZ)", len(se), se["symbol"].nunique(),
            se.groupby("date")["symbol"].nunique(),
            note="사건 표(스냅샷 아님 — 빈 거래일은 의미 없음). ratio NULL %d/%d(%.1f%%) · detected_utc NULL %d · 효력일 뒤 3일 안에 처음 본 것 %d" % (
                int(se["ratio"].isna().sum()), len(se), 100 * se["ratio"].isna().mean(), int(se["detected_utc"].isna().sum()), int((se["lag_days"] <= 3).sum())))

ec = rd(H, "SELECT symbol, date, kind FROM event_checked")
ek = ec.groupby("kind").agg(n=("symbol", "size"), n_symbols=("symbol", "nunique"), date_min=("date", "min"), date_max=("date", "max"),
                            n_dates=("date", "nunique")).reset_index()
ecs = ec[ec["kind"] == "split"].merge(se[["symbol", "date", "status"]], on=["symbol", "date"], how="left")
ek["in_split_events"] = [int(ecs["status"].notna().sum()) if k == "split" else np.nan for k in ek["kind"]]
ek["split_events_not_in_event_checked"] = [int(len(se.merge(ec[ec["kind"] == "split"], on=["symbol", "date"], how="left", indicator=True).query("_merge=='left_only'"))) if k == "split" else np.nan for k in ek["kind"]]
save(ek, "a04_event_checked_kinds.csv")
save(ec.assign(ym=ec["date"].str.slice(0, 6)).groupby(["ym", "kind"]).size().unstack(fill_value=0).reset_index(), "a04_event_checked_by_month.csv")
add_summary("event_checked", "us_ohlcv.db", "date", "YYYYMMDD", len(ec), ec["symbol"].nunique(), ec.groupby("date")["symbol"].nunique(),
            note="수집기의 '이 사건은 재수집 확인함' 표시(kind=div/split/gap). 사건 값(배당액·비율)은 없다 — 사건 표가 아니라 처리 기록")

vr = rd(H, "SELECT symbol, date, market_cap, shares FROM valuation_rotate")
vrc = vr.groupby("date")["symbol"].nunique()
per_sym = vr.groupby("symbol")["date"].agg(["size", "min", "max"])
gaps = vr.sort_values(["symbol", "date"]).assign(dt=lambda x: pd.to_datetime(x["date"])).groupby("symbol")["dt"].diff().dt.days.dropna()
add_summary("valuation_rotate", "us_ohlcv.db", "date", "YYYYMMDD", len(vr), vr["symbol"].nunique(), vrc,
            note="돌아가며 받는 시총·주식수(전 종목 매일 아님). 종목당 관측 수 최소 %d·중앙 %.0f·최대 %d · 관측 간격(달력일) 중앙 %.0f · market_cap NULL %.4f · shares NULL %.4f · 마지막 날 가드 유니버스 중 1행 이상 %d/%d" % (
                per_sym["size"].min(), per_sym["size"].median(), per_sym["size"].max(), gaps.median(),
                vr["market_cap"].isna().mean(), vr["shares"].isna().mean(), len(set(vr["symbol"]) & guard_last), len(guard_last)))

sc = rd(H, "SELECT symbol, sector, industry, updated FROM sector_cache")
add_summary("sector_cache", "us_ohlcv.db", "updated", "YYYYMMDD", len(sc), sc["symbol"].nunique(), None,
            note="종목당 1행(현재 분류 — 이력 없음, PIT 아님). updated %s~%s · 빈 sector %d · 빈 industry %d · 섹터 %d개·업종 %d개 · 마지막 날 가드 유니버스 보유 %d/%d" % (
                sc["updated"].min(), sc["updated"].max(), int((sc["sector"].fillna("") == "").sum()), int((sc["industry"].fillna("") == "").sum()),
                sc["sector"].nunique(), sc["industry"].nunique(), len(set(sc["symbol"]) & guard_last), len(guard_last)))
save(sc.assign(ym=sc["updated"].str.slice(0, 6)).groupby("ym").size().rename("n_symbols").reset_index(), "a04_sector_cache_updated.csv")
save(sc.groupby("sector").size().rename("n_symbols").reset_index(), "a04_sector_cache_sectors.csv")

# ───────────────────────── 5. us_seed.db ─────────────────────────
print("[5] listing_daily · listing_events · index_membership · membership_events")
ld = rd(S, "SELECT date, symbol, exchange, etf, financial_status FROM listing_daily")
ldc = ld.groupby("date")["symbol"].nunique()
ld_last = ld[ld["date"] == ld["date"].max()]
add_summary("listing_daily", "us_seed.db", "date", "YYYYMMDD", len(ld), ld["symbol"].nunique(), ldc,
            note="전 상장목록 스냅샷. 마지막 날 ETF=Y %d · N %d · financial_status 비정상(D/E/H 등 N·빈칸 아님) %d" % (
                int((ld_last["etf"] == "Y").sum()), int((ld_last["etf"] == "N").sum()), int((~ld_last["financial_status"].fillna("").isin(["", "N"])).sum())))
fs = ld.groupby(["symbol", "financial_status"])["date"].min().reset_index()   # 상태 표시가 처음 붙은 날(사건 후보)
first_ld = ld["date"].min()
fs_ev = fs[(~fs["financial_status"].fillna("").isin(["", "N"])) & (fs["date"] > first_ld)]
save(fs_ev.assign(ym=fs_ev["date"].str.slice(0, 6)).groupby(["ym", "financial_status"]).size().unstack(fill_value=0).reset_index(), "a04_listing_status_first_seen_by_month.csv")

le = rd(S, "SELECT date, symbol, event, exchange FROM listing_events")
ld_s = ld.sort_values(["symbol", "date"])
etf_first = ld_s.groupby("symbol")["etf"].first()
etf_lastv = ld_s.groupby("symbol")["etf"].last()
le["etf"] = np.where(le["event"] == "NEW", le["symbol"].map(etf_lastv), le["symbol"].map(etf_first))
# 그 사건 시점의 값으로: NEW 는 사건일 행, DISAPPEARED 는 직전 행
ld_idx = ld.set_index(["symbol", "date"])["etf"]
prev_date = dict(zip(sorted(ldc.index)[1:], sorted(ldc.index)[:-1]))


def etf_at(sym, d, ev):
    k = (sym, d) if ev == "NEW" else (sym, prev_date.get(d, ""))
    return ld_idx.get(k, None)


le["etf"] = [etf_at(s, d, ev) if etf_at(s, d, ev) is not None else e0 for s, d, ev, e0 in zip(le["symbol"], le["date"], le["event"], le["etf"])]
le["has_price_rows"] = le["symbol"].isin(first_seen_px.index).astype(int)
le["guard_prev"] = [int(guard_on(s, d)) for s, d in zip(le["symbol"], le["date"])]
le["price_first"] = le["symbol"].map(first_seen_px)
le["price_last"] = le["symbol"].map(last_seen_px)
le["new_with_prior_price_history"] = ((le["event"] == "NEW") & (le["price_first"] < le["date"])).astype(int)
both = le.groupby("symbol")["event"].nunique()
flick = set(both[both > 1].index)
le["symbol_has_both_events"] = le["symbol"].isin(flick).astype(int)
le["ym"] = le["date"].str.slice(0, 6)
lm = le.groupby(["ym", "event"]).agg(n=("symbol", "size"), n_etf=("etf", lambda x: int((x == "Y").sum())),
                                     n_non_etf=("etf", lambda x: int((x == "N").sum())),
                                     n_has_price_rows=("has_price_rows", "sum"), n_guard_prev_day=("guard_prev", "sum"),
                                     n_symbol_has_both=("symbol_has_both_events", "sum"),
                                     n_new_with_prior_price=("new_with_prior_price_history", "sum"),
                                     n_event_dates=("date", "nunique")).reset_index()
tl = le.groupby("event").agg(n=("symbol", "size"), n_etf=("etf", lambda x: int((x == "Y").sum())), n_non_etf=("etf", lambda x: int((x == "N").sum())),
                             n_has_price_rows=("has_price_rows", "sum"), n_guard_prev_day=("guard_prev", "sum"),
                             n_symbol_has_both=("symbol_has_both_events", "sum"), n_new_with_prior_price=("new_with_prior_price_history", "sum"),
                             n_event_dates=("date", "nunique")).reset_index().assign(ym="ALL")
save(pd.concat([lm, tl], ignore_index=True), "a04_listing_events_monthly.csv")
save(le.groupby(["event", "exchange"]).size().rename("n").reset_index(), "a04_listing_events_by_exchange.csv")
save(le.groupby(["date", "event"]).size().unstack(fill_value=0).reset_index(), "a04_listing_events_by_date.csv")
add_summary("listing_events", "us_seed.db", "date", "YYYYMMDD", len(le), le["symbol"].nunique(), le.groupby("date")["symbol"].nunique(),
            note="사건 표(스냅샷 diff 로 본 날짜 — 공시일 아님). NEW %d · DISAPPEARED %d · 두 사건이 다 있는 종목 %d · 비ETF 중 가격 행이 있는 것 NEW %d · DISAPPEARED %d" % (
                int((le["event"] == "NEW").sum()), int((le["event"] == "DISAPPEARED").sum()), len(flick),
                int(((le["event"] == "NEW") & (le["etf"] == "N") & (le["has_price_rows"] == 1)).sum()),
                int(((le["event"] == "DISAPPEARED") & (le["etf"] == "N") & (le["has_price_rows"] == 1)).sum())))

im = rd(S, "SELECT date, idx, symbol FROM index_membership")
for ix, sub in im.groupby("idx"):
    add_summary("index_membership[%s]" % ix, "us_seed.db", "date", "YYYYMMDD", len(sub), sub["symbol"].nunique(), sub.groupby("date")["symbol"].nunique(),
                note="지수 구성 스냅샷(위키피디아 표)")
me = rd(S, "SELECT date, idx, symbol, event FROM membership_events ORDER BY date, idx, event, symbol")
snap_dates = {ix: sorted(sub["date"].unique()) for ix, sub in im.groupby("idx")}
memset = {(r.date, r.idx, r.symbol) for r in im.itertuples()}


def prev_snap(ix, d):
    L = snap_dates[ix]
    i = np.searchsorted(L, d) - 1
    return L[i] if i >= 0 else ""


me["weekday"] = [pd.Timestamp(d).day_name()[:3] for d in me["date"]]
me["is_trading_day"] = me["date"].isin(TD).astype(int)
me["prev_snapshot"] = [prev_snap(i, d) for i, d in zip(me["idx"], me["date"])]
me["gap_days_from_prev_snapshot"] = [(pd.Timestamp(d) - pd.Timestamp(p)).days if p else np.nan for d, p in zip(me["date"], me["prev_snapshot"])]
me["in_idx_on_date"] = [int((d, i, s) in memset) for d, i, s in zip(me["date"], me["idx"], me["symbol"])]
me["in_idx_on_prev"] = [int((p, i, s) in memset) for p, i, s in zip(me["prev_snapshot"], me["idx"], me["symbol"])]
me["has_price_rows"] = me["symbol"].isin(first_seen_px.index).astype(int)
me["guard_prev"] = [int(guard_on(s, d)) for s, d in zip(me["symbol"], me["date"])]
me["price_last"] = me["symbol"].map(last_seen_px)
save(me, "a04_membership_events.csv")
save(me.groupby(["idx", "event"]).agg(n=("symbol", "size"), n_dates=("date", "nunique"), date_min=("date", "min"), date_max=("date", "max"),
                                      has_price_rows=("has_price_rows", "sum"), guard_prev_day=("guard_prev", "sum")).reset_index(), "a04_membership_events_summary.csv")
add_summary("membership_events", "us_seed.db", "date", "YYYYMMDD", len(me), me["symbol"].nunique(), me.groupby("date")["symbol"].nunique(),
            note="사건 표. 날짜 = 구성표가 달라진 것을 본 스냅샷 날짜(us_seed_collector 의 직전 스냅샷 대비 diff) — 발표일 열 없음. 직전 스냅샷과의 간격(달력일) 최대 %d" % int(me["gap_days_from_prev_snapshot"].max()))

# ───────────────────────── 6. us_market.db ─────────────────────────
print("[6] market_daily")
md = rd(M, "SELECT series, date, close FROM market_daily")
mrows = []
for sname, sub in md.groupby("series"):
    ds = set(sub["date"])
    tds = td_between(sub["date"].min(), sub["date"].max())
    miss = [d for d in tds if d not in ds]
    extra = sorted(d for d in ds if d not in set(TD))
    mrows.append({"series": sname, "date_format": "YYYYMMDD", "date_min": sub["date"].min(), "date_max": sub["date"].max(), "rows": len(sub),
                  "close_null": int(sub["close"].isna().sum()), "n_trading_days_in_range": len(tds),
                  "n_missing_trading_days": len(miss), "missing_trading_days": " ".join(miss),
                  "n_non_trading_dates": len(extra), "non_trading_dates_head": " ".join(extra[:15])})
save(pd.DataFrame(mrows), "a04_market_daily_series.csv")
add_summary("market_daily", "us_market.db", "date", "YYYYMMDD", len(md), md["series"].nunique(), md.groupby("date")["series"].nunique(),
            note="시리즈 7개(n_symbols·날짜별 수 = 시리즈 수). 시리즈별 결손은 a04_market_daily_series.csv")

# ───────────────────────── 7. 묶음 저장 ─────────────────────────
cols = ["table", "db", "date_col", "date_format", "date_min", "date_max", "rows", "n_symbols", "n_dates",
        "sym_per_date_min", "sym_per_date_median", "sym_per_date_max", "n_trading_days_in_range",
        "n_missing_trading_days", "missing_trading_days", "n_non_trading_labels", "non_trading_labels",
        "labels_after_last_price_day", "note"]
save(pd.DataFrame(summary).reindex(columns=cols), "a04_table_summary.csv")
pdc = pd.DataFrame(perdate)
pdc = pdc[~pdc["table"].isin(["rating_changes", "split_events", "event_checked", "listing_events", "membership_events", "run_log", "snapshot_log"])]
save(pdc, "a04_per_date_counts.csv")
print("done")
