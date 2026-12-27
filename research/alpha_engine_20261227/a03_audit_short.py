# -*- coding: utf-8 -*-
"""
a03_audit_short.py — short_interest(us_ohlcv.db) · short_volume_daily(us_shortvol.db) 전수 감사 (건수만)

사용:  python a03_audit_short.py <DB 폴더>
  - DB 는 sqlite URI 'file:...?mode=ro' 로만 연다(읽기 전용).
  - 산출: 이 스크립트 옆 out/a03_*.csv (다시 돌리면 같은 파일).
  - **사건 뒤 수익은 계산하지 않는다.** 가격은 가드 판정(결제일까지의 종가·거래대금)과
    결제일 사이 구간의 거래량 평균(분할 진단)에만 쓴다.
  - RT-1(DTC 상위 20% ∩ 잔고 감소) 정의 자체의 건수는 세지 않는다
    (research/DESIGN_us_right_tail_20261221.md §9-5 '건수 확인 1회'를 대신하지 않기 위해).

날짜 형식(이 스크립트가 본 것): short_interest.settlement_date · short_files_done.date ·
  daily_ohlcv.date · split_events.date · event_checked.date · valuation_rotate.date ·
  short_volume_daily.date · shortvol_files_done.date · listing_daily.date 모두 YYYYMMDD 문자열.
  shortvol_files_done.fetched_at 만 ISO(YYYY-MM-DDTHH:MM:SS). split_events.detected_utc 는 ISO+Z.
"""
import calendar
import datetime as dt
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

if len(sys.argv) < 2:
    sys.exit("usage: python a03_audit_short.py <DB folder>")
DB_DIR = Path(sys.argv[1])
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(parents=True, exist_ok=True)

# ── 상수(출처) ───────────────────────────────────────────────────────────────
DATE8 = "[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]"   # us_short_collector.py 의 형식 판정(v23)
HIST_START = "20230713"      # CLAUDE.md 앵커 규칙 ①: 그 앞 가격은 재수집 종목에만 있다
ANCHOR_63 = "20231101"       # 앵커 규칙 ②: 가장 긴 과거 창 ≤ 63일 → 20231101 부터
THIN_DAY = 0.10              # 행수가 최대의 10% 미만인 날(휴장일 잔행) 제외
GUARD_PX = 5.0               # 가드: 종가 ≥ $5
GUARD_AMT = 1e6              # 가드: 20거래일 평균 거래대금 ≥ $1M (us_page_data.py: 당일 포함 20일)
GUARD_N = 20
FIRST_LISTING = "20260712"   # listing_daily 첫 스냅샷 (앵커 규칙 ④)
DROP_CUTS = (-0.30, -0.50)   # 과제에서 지정한 '급감' 문턱
SPLIT_SHIFT = 1.5            # 진단용: FINRA 평균거래량/야후 거래량 비가 결제일 사이에 1.5배 넘게 움직이면 '분할 의심'
SI_SHARE_CUTS = (0.05, 0.10) # 진단용: 직전 잔고/발행주식수 ≥ 5% · ≥ 10%


def ro(name):
    p = (DB_DIR / name).resolve().as_posix()
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True)


def finra_key(sym):          # us_page_data.py 와 같은 식(BRK-B→BRKB, BAC-PB→BACPRB)
    return sym.replace("-P", "PR").replace("-", "")


def save(df, name, index=False):
    df.to_csv(OUT / name, index=index, encoding="utf-8-sig", lineterminator="\n", float_format="%.6g")
    print(f"  -> out/{name} ({len(df)}행)")


def d8(s):
    return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def busdays(a, b):
    """a 다음 날부터 b 까지의 평일 수(공휴일 미반영)."""
    return int(np.busday_count(d8(a) + dt.timedelta(days=1), d8(b) + dt.timedelta(days=1)))


summary = []


def note(k, v, how=""):
    summary.append({"key": k, "value": v, "how": how})
    print(f"[{k}] {v}  ({how})")


# ═════════════════════════════════════════════════════════════════════════════
# 0. 적재
# ═════════════════════════════════════════════════════════════════════════════
con = ro("us_ohlcv.db")
si_all = pd.read_sql_query(
    "SELECT settlement_date, symbol, short_qty, avg_daily_vol, days_to_cover, market FROM short_interest", con)
si_all["fmt_ok"] = si_all["settlement_date"].str.fullmatch(r"\d{8}")
n_glob_bad = con.execute(f"SELECT COUNT(*) FROM short_interest WHERE NOT settlement_date GLOB '{DATE8}'").fetchone()[0]
files_done = pd.read_sql_query("SELECT date, rows FROM short_files_done ORDER BY date", con)
fd_cols = [r[1] for r in con.execute("PRAGMA table_info(short_files_done)")]
px = pd.read_sql_query("SELECT symbol, date, close, volume FROM daily_ohlcv WHERE date >= '20230401'", con)
splits = pd.read_sql_query("SELECT symbol, date, ratio, status, detected_utc FROM split_events", con)
evsplit = pd.read_sql_query("SELECT symbol, date FROM event_checked WHERE kind='split'", con)
val = pd.read_sql_query("SELECT symbol, date, shares FROM valuation_rotate WHERE shares > 0", con)
con.close()
con = ro("us_seed.db")
first_list = pd.read_sql_query("SELECT symbol, MIN(date) AS first FROM listing_daily GROUP BY symbol", con)
con.close()
first_list = first_list.set_index("symbol")["first"]

note("si_rows_total", len(si_all), "short_interest 전체 행")
note("si_distinct_settlement_values", si_all["settlement_date"].nunique(), "서로 다른 settlement_date 값(형식 불량 포함)")

# ═════════════════════════════════════════════════════════════════════════════
# 1. 형식 불량 행 (정의: us_short_collector.py requeue_malformed — NOT settlement_date GLOB 8자리)
# ═════════════════════════════════════════════════════════════════════════════
bad = si_all[~si_all["fmt_ok"]]
si = si_all[si_all["fmt_ok"]].copy()
note("si_malformed_rows", len(bad), "NOT settlement_date GLOB 8자리 숫자 (pandas)")
note("si_malformed_rows_sql", n_glob_bad, "같은 조건을 SQL GLOB 로")
mal = (bad.groupby("settlement_date")
       .agg(rows=("symbol", "size"),
            symbol_quoted=("symbol", lambda s: int(s.str.startswith('"').sum())),
            short_qty_null=("short_qty", lambda s: int(s.isna().sum())),
            avg_daily_vol_null=("avg_daily_vol", lambda s: int(s.isna().sum())),
            days_to_cover_null=("days_to_cover", lambda s: int(s.isna().sum())),
            market_quoted=("market", lambda s: int(s.fillna("").str.startswith('"').sum())))
       .reset_index())
# 같은 결제일의 정상 행이 따로 있는가(재수집 여부) — '"2026091' → 202609 로 시작하는 8자리 결제일
good_dates = sorted(si["settlement_date"].unique())
mal["good_dates_same_prefix"] = [
    " ".join(d for d in good_dates if d.startswith(v.strip('"')[:7])) for v in mal["settlement_date"]]
mal["good_rows_same_prefix"] = [
    int(si["settlement_date"].str.startswith(v.strip('"')[:7]).sum()) for v in mal["settlement_date"]]
# RT-1 설계의 '쓸 수 있는 행' 조건(short_qty>0 · avg_daily_vol>0 · days_to_cover>0)에 형식 불량 행이 몇 개 남는가
mal["rows_passing_qty_adv_dtc_positive"] = [
    int(((g["short_qty"] > 0) & (g["avg_daily_vol"] > 0) & (g["days_to_cover"] > 0)).sum())
    for _, g in bad.groupby("settlement_date")]
save(mal, "a03_si_malformed.csv")

# ═════════════════════════════════════════════════════════════════════════════
# 2. 거래일 달력 · 가격 행렬
# ═════════════════════════════════════════════════════════════════════════════
cnt = px.groupby("date").size()
thin_cut = THIN_DAY * cnt.max()
cal_all = sorted(cnt[cnt >= thin_cut].index)                 # 20230401 이후, 잔행 날 제외
cal = [d for d in cal_all if d >= HIST_START]                # 가드에 쓰는 날짜 목록
note("px_thin_days_removed", int((cnt < thin_cut).sum()), f"daily_ohlcv 20230401 이후 행수 < 최대({int(cnt.max())})의 10% 인 날")
px = px[px["date"].isin(cal_all)]
C = px.pivot(index="date", columns="symbol", values="close").sort_index()
V = px.pivot(index="date", columns="symbol", values="volume").sort_index()
AMT = C * V
cal_idx = {d: i for i, d in enumerate(C.index)}
i_hist = cal_idx[cal[0]]
fkey = pd.Series({s: finra_key(s) for s in C.columns})
dup_keys = int(fkey.duplicated(keep=False).sum())
note("finra_key_collisions", dup_keys, "daily_ohlcv 심볼 중 finra_key 가 겹치는 심볼 수")


def last_trading_day(s):
    c = [d for d in C.index if d <= s]
    return c[-1] if c else None


def guard(s):
    """결제일 s 의 가드 유니버스(종가 ≥ $5 · 당일 포함 20거래일 평균 거래대금 ≥ $1M). 63일 이력 조건은 걸지 않는다.
    앵커 규칙 ④: listing_daily 첫 등장일이 20260712 보다 뒤인 종목은 그 날짜 전에는 뺀다."""
    t = last_trading_day(s)
    if t is None:
        return None, t, 0
    i = cal_idx[t]
    if i - (GUARD_N - 1) < i_hist:
        return None, t, 0
    amt20 = AMT.iloc[i - GUARD_N + 1: i + 1].mean(axis=0)
    ok = (C.iloc[i] >= GUARD_PX) & (amt20 >= GUARD_AMT)
    syms = ok[ok].index
    fl = first_list.reindex(syms)
    late = (fl > FIRST_LISTING) & (fl > t)
    return syms[~late.fillna(False).values], t, int(late.fillna(False).sum())


# ═════════════════════════════════════════════════════════════════════════════
# 3. 결제일 목록 · 간격 · 빠진 결제일
# ═════════════════════════════════════════════════════════════════════════════
def expected_dates(first, last):
    """FINRA 격주 결제일의 달력 근사: 매월 15일(주말이면 앞 평일)과 말일(주말이면 앞 평일). 공휴일은 모른다."""
    out = []
    y, m = int(first[:4]), int(first[4:6])
    while f"{y:04d}{m:02d}" <= last[:6]:
        for day in (15, calendar.monthrange(y, m)[1]):
            d = dt.date(y, m, day)
            while d.weekday() >= 5:
                d -= dt.timedelta(days=1)
            out.append(d.strftime("%Y%m%d"))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return [d for d in out if first <= d <= last]


exp = expected_dates(good_dates[0], good_dates[-1])
gset = set(good_dates)
rows = []
for e in exp:
    hit = e in gset
    near = ""
    if not hit:   # 공휴일 조정으로 ±3일 안에 실제 결제일이 있는가
        c = [g for g in good_dates if abs((d8(g) - d8(e)).days) <= 3]
        near = " ".join(c)
    rows.append({"expected_date": e, "present_exact": int(hit), "actual_within_3d": near,
                 "missing": int((not hit) and near == "")})
exp_df = pd.DataFrame(rows)
extra = [g for g in good_dates if g not in set(exp) and
         not any(abs((d8(g) - d8(e)).days) <= 3 for e in exp)]
save(exp_df, "a03_si_expected_dates.csv")
note("si_good_settlement_dates", len(good_dates), f"8자리 결제일 수, {good_dates[0]}~{good_dates[-1]}")
note("si_expected_dates_calendar", len(exp), "매월 15일·말일(주말이면 앞 평일) 달력 근사")
note("si_expected_missing", int(exp_df["missing"].sum()),
     "기대 날짜 ±3일 안에 실제 결제일이 없는 수: " + " ".join(exp_df.loc[exp_df["missing"] == 1, "expected_date"]))
note("si_expected_shifted", int(((exp_df["present_exact"] == 0) & (exp_df["missing"] == 0)).sum()),
     "정확히는 안 맞지만 ±3일 안에 있는 수(공휴일 조정): " +
     " ".join(f"{a}->{b}" for a, b in exp_df.loc[(exp_df["present_exact"] == 0) & (exp_df["missing"] == 0),
                                                 ["expected_date", "actual_within_3d"]].values))
note("si_unexpected_extra_dates", len(extra), " ".join(extra))
fd_set = set(files_done["date"])
note("files_done_n", len(files_done), f"short_files_done 행, {files_done['date'].min()}~{files_done['date'].max()}")
note("files_done_not_in_si", len(fd_set - gset), " ".join(sorted(fd_set - gset)))
note("si_not_in_files_done", len(gset - fd_set), " ".join(sorted(gset - fd_set)))
note("files_done_columns", ",".join(fd_cols), "적재 시각 열이 있는가 — PRAGMA table_info")

asof_px = C.index[-1]
note("si_latest_vs_px", f"최신 결제일 {good_dates[-1]} · 시세 최신일 {asof_px} · 그 사이 평일 {busdays(good_dates[-1], asof_px)}일",
     "다음 결제분(달력상 12-15)이 이 판에 없다 — 12-15 뒤 시세 최신일까지 평일 "
     f"{busdays('20261215', asof_px) if asof_px > '20261215' else 0}일")

per = []
prev = None
fd_map = dict(zip(files_done["date"], files_done["rows"]))
guards = {}
for s in good_dates:
    g = si[si["settlement_date"] == s]
    gsyms, t, n_late = guard(s)
    guards[s] = gsyms
    r = {"settlement_date": s, "weekday": d8(s).strftime("%a"),
         "cal_days_since_prev": (d8(s) - d8(prev)).days if prev else "",
         "weekdays_since_prev": busdays(prev, s) if prev else "",
         "rows": len(g), "symbols": g["symbol"].nunique(), "files_done_rows": fd_map.get(s, ""),
         "short_qty_null": int(g["short_qty"].isna().sum()), "short_qty_zero": int((g["short_qty"] == 0).sum()),
         "adv_null": int(g["avg_daily_vol"].isna().sum()), "adv_zero": int((g["avg_daily_vol"] == 0).sum()),
         "dtc_null": int(g["days_to_cover"].isna().sum()),
         "dtc_eq_1": int((g["days_to_cover"] == 1.0).sum()), "dtc_eq_999_99": int((g["days_to_cover"] == 999.99).sum()),
         "otc_rows": int((g["market"] == "OTC").sum()),
         "guard_asof": t or "", "guard_n": "", "guard_with_row": "", "guard_with_qty_pos": "",
         "guard_cover_pct": "", "guard_qty_pos_pct": "", "guard_late_listing_removed": n_late,
         "anchor_rule_ok": int(s >= ANCHOR_63)}
    if gsyms is not None and len(gsyms):
        q = g.set_index("symbol")["short_qty"]
        keys = fkey.reindex(gsyms)
        has = keys.isin(q.index)
        pos = keys.map(q).fillna(0) > 0
        r.update({"guard_n": len(gsyms), "guard_with_row": int(has.sum()), "guard_with_qty_pos": int(pos.sum()),
                  "guard_cover_pct": round(100 * has.mean(), 2), "guard_qty_pos_pct": round(100 * pos.mean(), 2)})
    per.append(r)
    prev = s
per = pd.DataFrame(per)
save(per, "a03_si_settlement_dates.csv")
gaps = pd.to_numeric(per["cal_days_since_prev"], errors="coerce").dropna().astype(int)
note("si_gap_cal_days", f"min {gaps.min()} / median {int(gaps.median())} / max {gaps.max()}", "연속 결제일 사이 달력일")
note("si_rows_per_date", f"min {per['rows'].min()} / median {int(per['rows'].median())} / max {per['rows'].max()}", "정상 결제일별 행수")
note("si_dup_symbol_within_date", int((per["rows"] != per["symbols"]).sum()), "행수 ≠ 종목 수인 결제일 수(PK 라 0 이어야 함)")
note("si_files_done_rows_mismatch", int((pd.to_numeric(per["files_done_rows"], errors="coerce") != per["rows"]).sum()),
     "short_files_done.rows ≠ 실제 행수인 결제일 수: " +
     " ".join(f"{a}({b} vs {c})" for a, b, c in per.loc[
         pd.to_numeric(per["files_done_rows"], errors="coerce") != per["rows"],
         ["settlement_date", "files_done_rows", "rows"]].values))
note("si_good_qty_null", int(si["short_qty"].isna().sum()), "정상 결제일 행 중 short_qty NULL")
note("si_good_qty_zero", int((si["short_qty"] == 0).sum()), "정상 결제일 행 중 short_qty = 0")
note("si_good_adv_zero", int((si["avg_daily_vol"] == 0).sum()), "정상 결제일 행 중 avg_daily_vol = 0")
mk = si.groupby("market").size().sort_values(ascending=False)
note("si_market_rows", " ".join(f"{k}:{v}" for k, v in mk.items()), "정상 결제일 행의 market 분포")
last = per.iloc[-1]
note("guard_latest", f"{last['settlement_date']}: 가드 {last['guard_n']} 중 잔고 행 {last['guard_with_row']}"
     f"({last['guard_cover_pct']}%) · short_qty>0 {last['guard_with_qty_pos']}({last['guard_qty_pos_pct']}%)",
     "최근 결제일의 가드(종가≥5·20일 평균 거래대금≥$1M, 63일 조건 없음) × finra_key 조인")
gs_last = guards[good_dates[-1]]
qlast = si[si["settlement_date"] == good_dates[-1]].set_index("symbol")["short_qty"]
note("guard_latest_cover_raw_symbol", round(100 * pd.Index(gs_last).isin(qlast.index).mean(), 2),
     "finra_key 없이 심볼 그대로 조인했을 때의 보유율(%)")
miss = [s for s in gs_last if finra_key(s) not in qlast.index]
pd.DataFrame({"symbol": miss, "finra_key": [finra_key(s) for s in miss]}).pipe(save, "a03_si_guard_latest_missing.csv")
ok_per = per[(per["anchor_rule_ok"] == 1)]
note("guard_cover_range_anchor_ok",
     f"min {ok_per['guard_cover_pct'].astype(float).min()} / median {ok_per['guard_cover_pct'].astype(float).median()} / "
     f"max {ok_per['guard_cover_pct'].astype(float).max()} (n={len(ok_per)})", "결제일 ≥ 20231101 의 가드 보유율(%)")

# ═════════════════════════════════════════════════════════════════════════════
# 4. days_to_cover 가 원천 값인가 계산 값인가
#    수집기는 파일의 daystocover 칸을 그대로 넣는다(parse_file g("dtc")). 값의 모양을 qty/adv 와 대조.
# ═════════════════════════════════════════════════════════════════════════════
x = si.copy()
ratio = x["short_qty"] / x["avg_daily_vol"].where(x["avg_daily_vol"] > 0)
cat = np.select(
    [x["days_to_cover"].isna(),
     x["avg_daily_vol"].fillna(0) == 0,
     (ratio < 1) & (x["days_to_cover"] == 1.0),
     (ratio - x["days_to_cover"]).abs() <= 0.0051,
     (ratio >= 999.99) & (x["days_to_cover"] == 999.99)],
    ["dtc NULL", "adv=0", "qty/adv<1 → dtc=1.00(바닥)", "dtc = round(qty/adv,2)", "qty/adv≥999.99 → dtc=999.99(천장)"],
    default="그 밖(불일치)")
x["cat"] = cat
dt_tab = x.groupby("cat").agg(rows=("symbol", "size"),
                              dtc_min=("days_to_cover", "min"), dtc_max=("days_to_cover", "max")).reset_index()
dt_tab["pct"] = (100 * dt_tab["rows"] / len(x)).round(3)
adv0 = x[x["avg_daily_vol"].fillna(0) == 0]
dt_tab2 = adv0.groupby(adv0["days_to_cover"].round(2)).size().rename("rows").reset_index()
dt_tab2.insert(0, "cat", "adv=0 안의 dtc 값")
dt_tab2 = dt_tab2.rename(columns={"days_to_cover": "dtc_min"}).sort_values("rows", ascending=False).head(10)
save(pd.concat([dt_tab, dt_tab2], ignore_index=True), "a03_si_dtc_origin.csv")
oth = x[x["cat"] == "그 밖(불일치)"]
note("dtc_mismatch_rows", len(oth), "dtc 가 round(qty/adv,2)·바닥 1.00·천장 999.99·adv=0 어느 것으로도 설명 안 되는 행")
note("dtc_floor_rows", int((x["cat"] == "qty/adv<1 → dtc=1.00(바닥)").sum()),
     f"전체 정상 행 {len(x)} 중 qty/adv<1 인데 dtc=1.00 인 행")
gl = si[(si["settlement_date"] == good_dates[-1])].set_index("symbol")
gk = fkey.reindex(gs_last)
gl_g = gl.reindex(gk.values)
note("dtc_floor_in_guard_latest",
     f"{int((gl_g['days_to_cover'] == 1.0).sum())} / {int(gl_g['days_to_cover'].notna().sum())}",
     "최근 결제일 가드 종목 중 dtc = 1.00 인 수 / dtc 가 있는 수")

# ═════════════════════════════════════════════════════════════════════════════
# 5. 분할 전후 잔고 주식수의 단차 — split_events 비율이 있는 종목
#    r(s) = FINRA avg_daily_vol(s) / 야후 거래량 평균((s−1, s] 거래일). 야후 거래량은 분할 반영값이라
#    FINRA 가 원천(당시) 주식수면 분할 '전' 결제일에서 r ≈ 1/ratio, '후'에서 r ≈ 1 이 된다.
# ═════════════════════════════════════════════════════════════════════════════
known_by_sym_all = pd.concat([splits[["symbol", "date"]], evsplit[["symbol", "date"]]]).drop_duplicates().groupby("symbol")["date"].apply(list).to_dict()
Vc = V.fillna(0).cumsum()
Vn = V.notna().cumsum()
sd_trading = {s: last_trading_day(s) for s in good_dates}


def yahoo_mean_vol(s_prev, s):
    a, b = sd_trading.get(s_prev), sd_trading.get(s)
    if a is None or b is None or a == b:
        return None
    return (Vc.loc[b] - Vc.loc[a]) / (Vn.loc[b] - Vn.loc[a]).where(lambda z: z > 0)


qty_w = si.pivot(index="settlement_date", columns="symbol", values="short_qty")
adv_w = si.pivot(index="settlement_date", columns="symbol", values="avg_daily_vol")
R = {}
for a, b in zip(good_dates[:-1], good_dates[1:]):
    ym = yahoo_mean_vol(a, b)
    if ym is None:
        continue
    f_adv = adv_w.loc[b].reindex(fkey.values)
    f_adv.index = fkey.index
    R[b] = (f_adv / ym.where(ym > 0))
R = pd.DataFrame(R).T            # index 결제일, columns daily_ohlcv 심볼
note("adv_ratio_guard_latest_median",
     round(float(R.loc[good_dates[-1]].reindex(gs_last).median()), 4),
     "최근 결제일·가드 종목: FINRA avg_daily_vol / 야후 평균 거래량((s−1,s]) 의 중앙값")
rr = R.loc[good_dates[-1]].reindex(gs_last).dropna()
note("adv_ratio_guard_latest_p10_p90", f"{rr.quantile(.1):.3f} ~ {rr.quantile(.9):.3f} (n={len(rr)})", "같은 비의 10~90 백분위")

# 결제일별: 가드 통과 종목 중 r 이 1 에서 크게 벗어난 종목 = 그 뒤에 분할·병합이 있었던 종목
#   (r > 1.5 → 뒤에 병합: 당시 명목 종가는 지금 DB 종가보다 낮았다 = $5 가드 오염 후보)
crow = []
for s_ in good_dates:
    gsy = guards.get(s_)
    if gsy is None or s_ not in R.index:
        continue
    rv = R.loc[s_].reindex(gsy).astype(float)
    rv = rv[np.isfinite(rv) & (rv > 0)]
    cl = C.loc[sd_trading[s_]].reindex(rv.index)
    raw_px = cl / rv                       # 당시 명목 종가의 근사(진단용)
    hi = rv > SPLIT_SHIFT
    crow.append({"settlement_date": s_, "anchor_rule_ok": int(s_ >= ANCHOR_63), "guard_with_ratio": len(rv),
                 "ratio_median": rv.median(), "n_ratio_gt_1_5": int(hi.sum()),
                 "n_ratio_lt_0_667": int((rv < 1 / SPLIT_SHIFT).sum()),
                 "pct_ratio_gt_1_5": round(100 * hi.mean(), 2),
                 "n_gt_1_5_and_implied_raw_close_lt_5": int((hi & (raw_px < GUARD_PX)).sum()),
                 "n_gt_1_5_known_in_split_events": int(sum(1 for x_ in rv.index[hi] if any(d_ > s_ for d_ in known_by_sym_all.get(x_, ()))))})
crow = pd.DataFrame(crow)
save(crow, "a03_si_guard_later_split.csv")
ca = crow[crow["anchor_rule_ok"] == 1]
note("guard_later_reverse_split",
     f"결제일당 중앙값 {ca['n_ratio_gt_1_5'].median():.0f}종목({ca['pct_ratio_gt_1_5'].median():.2f}%) · 최대 {ca['n_ratio_gt_1_5'].max()} · "
     f"그중 '종가/r < $5' 중앙값 {ca['n_gt_1_5_and_implied_raw_close_lt_5'].median():.0f} · "
     f"split_events 에 뒤 분할 기록이 있는 종목 합 {int(ca['n_gt_1_5_known_in_split_events'].sum())}/{int(ca['n_ratio_gt_1_5'].sum())}",
     "가드 통과 종목 중 FINRA adv/야후 거래량 > 1.5 (뒤에 병합이 있었던 종목 — 진단용), s ≥ 20231101")
sp = splits[splits["ratio"].notna() & (splits["ratio"] > 0) & (splits["ratio"] != 1)].copy()
rows = []
for _, e in sp.iterrows():
    sym, d, ratio_ = e["symbol"], e["date"], float(e["ratio"])
    k = finra_key(sym)
    if k not in qty_w.columns:
        rows.append({"symbol": sym, "split_date": d, "ratio": ratio_, "status": e["status"], "note": "short_interest 에 없음"})
        continue
    before = [s for s in good_dates if s < d]
    after = [s for s in good_dates if s >= d]
    sb = before[-1] if before else None
    sa = after[0] if after else None
    qb = qty_w.at[sb, k] if sb else np.nan
    qa = qty_w.at[sa, k] if sa else np.nan
    rb = R.at[sb, sym] if (sb in R.index and sym in R.columns) else np.nan
    # 분할 뒤 두 번째 결제일의 r (첫 결제일은 분할 전후가 섞인 구간)
    sa2 = after[1] if len(after) > 1 else None
    ra2 = R.at[sa2, sym] if (sa2 in R.index and sym in R.columns) else np.nan
    rows.append({"symbol": sym, "split_date": d, "ratio": ratio_, "status": e["status"],
                 "settle_before": sb or "", "settle_after": sa or "",
                 "qty_before": qb, "qty_after": qa,
                 "qty_after_over_before": qa / qb if (qb and qb > 0 and pd.notna(qa)) else np.nan,
                 "qty_change_over_split_ratio": (qa / qb) / ratio_ if (qb and qb > 0 and pd.notna(qa)) else np.nan,
                 "finra_adv_over_yahoo_vol_before": rb,
                 "that_times_ratio": rb * ratio_ if pd.notna(rb) else np.nan,
                 "finra_adv_over_yahoo_vol_after2": ra2, "note": ""})
spl = pd.DataFrame(rows).sort_values(["split_date", "symbol"])
# 같은 종목에 더 뒤의 분할 기록이 없는 사건만(연속 병합 종목은 뒤 분할의 배수가 r 에 겹친다)
last_split = sp.groupby("symbol")["date"].max().to_dict()
spl["is_last_split_of_symbol"] = [int(last_split.get(s) == d) for s, d in zip(spl["symbol"], spl["split_date"])]
save(spl, "a03_si_split_step.csv")
note("split_events_with_ratio", len(sp), "split_events 중 ratio 가 있고 1 이 아닌 사건")
ok = spl[spl["qty_change_over_split_ratio"].notna()]
note("split_step_pairs", len(ok), "분할일 앞·뒤 결제일에 잔고가 모두 있는 사건")
if len(ok):
    lq = np.log(ok["qty_after_over_before"].astype(float).replace(0, np.nan)).dropna()
    lr = np.log(ok.loc[lq.index, "ratio"].astype(float))
    note("split_step_qty_median_log_ratio",
         f"잔고 after/before 중앙값 {np.exp(lq.median()):.4f} · 분할 비율 중앙값 {np.exp(lr.median()):.4f} · "
         f"(after/before)/ratio 중앙값 {np.exp((lq - lr).median()):.3f} · 로그 상관 {np.corrcoef(lq, lr)[0, 1]:.3f} (n={len(lq)})",
         "원천 주식수(분할 미반영)면 after/before ≈ ratio, 즉 (after/before)/ratio ≈ 1")
    within2 = ((np.exp(lq - lr) > 0.5) & (np.exp(lq - lr) < 2)).sum()
    note("split_step_within_2x_of_ratio", f"{int(within2)} / {len(lq)}", "(after/before)/ratio 가 0.5~2 사이인 사건")
    within2_raw = ((np.exp(lq) > 0.5) & (np.exp(lq) < 2)).sum()
    note("split_step_within_2x_of_one", f"{int(within2_raw)} / {len(lq)}", "after/before 자체가 0.5~2 사이인 사건(분할 반영값이면 대부분 여기)")
tb = spl["that_times_ratio"].dropna().astype(float)
tb = tb[np.isfinite(tb) & (tb > 0)]
if len(tb):
    note("split_adv_check_before",
         f"중앙값 {tb.median():.3f} · 0.5~2 사이 {int(((tb > .5) & (tb < 2)).sum())}/{len(tb)}",
         "분할 직전 결제일: (FINRA adv/야후 거래량) × ratio — 원천 주식수면 ≈ 1")
ta = spl["finra_adv_over_yahoo_vol_after2"].dropna().astype(float)
ta = ta[np.isfinite(ta) & (ta > 0)]
if len(ta):
    note("split_adv_check_after",
         f"중앙값 {ta.median():.3f} · 0.5~2 사이 {int(((ta > .5) & (ta < 2)).sum())}/{len(ta)}",
         "분할 뒤 두 번째 결제일: FINRA adv/야후 거래량 — ≈ 1")
for lab, sub in (("마지막 분할만", spl[spl["is_last_split_of_symbol"] == 1]),):
    t1 = sub["that_times_ratio"].dropna().astype(float); t1 = t1[np.isfinite(t1) & (t1 > 0)]
    t2 = sub["finra_adv_over_yahoo_vol_after2"].dropna().astype(float); t2 = t2[np.isfinite(t2) & (t2 > 0)]
    rb_ = sub["finra_adv_over_yahoo_vol_before"].dropna().astype(float); rb_ = rb_[np.isfinite(rb_) & (rb_ > 0)]
    note("split_adv_check_last_only",
         f"직전 결제일 (adv비 × ratio) 중앙값 {t1.median():.3f} · 0.8~1.25 사이 {int(((t1 > .8) & (t1 < 1.25)).sum())}/{len(t1)} | "
         f"직전 결제일 adv비 자체가 0.8~1.25 사이 {int(((rb_ > .8) & (rb_ < 1.25)).sum())}/{len(rb_)} | "
         f"뒤 두 번째 결제일 adv비 중앙값 {t2.median():.3f} · 0.8~1.25 사이 {int(((t2 > .8) & (t2 < 1.25)).sum())}/{len(t2)}",
         f"{lab}: 같은 종목에 더 뒤의 split_events 기록이 없는 사건 {len(sub)}건")
    o2 = sub[sub["qty_change_over_split_ratio"].notna() & (sub["qty_after_over_before"] > 0)]
    if len(o2):
        note("split_step_qty_last_only",
             f"after/before 중앙값 {o2['qty_after_over_before'].median():.4f} · ratio 중앙값 {o2['ratio'].median():.4f} · "
             f"after/before 가 0.5~2 사이 {int(((o2['qty_after_over_before'] > .5) & (o2['qty_after_over_before'] < 2)).sum())}/{len(o2)} · "
             f"병합(ratio<1) {int((o2['ratio'] < 1).sum())}건 중 잔고 감소 {int(((o2['ratio'] < 1) & (o2['qty_after_over_before'] < 1)).sum())}건",
             f"{lab}: 분할일 앞·뒤 결제일 잔고 주식수")
spy = splits.assign(year=splits["date"].str[:4]).groupby("year").agg(
    events=("symbol", "size"), with_ratio=("ratio", lambda s: int(s.notna().sum()))).reset_index()
save(spy, "a03_split_events_by_year.csv")
note("event_checked_split_range", f"{evsplit['date'].min()}~{evsplit['date'].max()} ({len(evsplit)}행)",
     "event_checked kind='split' 의 날짜 범위 — 그 앞 구간은 분할 사건 기록이 없다")

# ═════════════════════════════════════════════════════════════════════════════
# 6. 건수 확인 — 연속 두 결제일 사이 잔고 주식수 변화율(가드 통과 종목). 수익 없음.
# ═════════════════════════════════════════════════════════════════════════════
known = pd.concat([splits[["symbol", "date"]], evsplit[["symbol", "date"]]]).drop_duplicates()
known_by_sym = known.groupby("symbol")["date"].apply(list).to_dict()
val = val.sort_values(["symbol", "date"])
val_by_sym = {s: (g["date"].values, g["shares"].values) for s, g in val.groupby("symbol")}


def shares_asof(sym, d):
    v = val_by_sym.get(sym)
    if v is None:
        return np.nan
    i = np.searchsorted(v[0], d, side="right") - 1
    return v[1][i] if i >= 0 else np.nan


pairs = []
for a, b in zip(good_dates[:-1], good_dates[1:]):
    gsyms = guards.get(b)
    if gsyms is None or len(gsyms) == 0:
        continue
    k = fkey.reindex(gsyms)
    q0 = qty_w.loc[a].reindex(k.values).values
    q1 = qty_w.loc[b].reindex(k.values).values
    df = pd.DataFrame({"s_prev": a, "s0": b, "symbol": gsyms, "q_prev": q0, "q0": q1})
    df["has_both"] = df["q_prev"].notna() & df["q0"].notna()
    df = df[df["has_both"] & (df["q_prev"] > 0)].copy()
    df["chg"] = df["q0"] / df["q_prev"] - 1
    df["known_split"] = [any(a < d <= b for d in known_by_sym.get(s, ())) for s in df["symbol"]]
    if b in R.index and a in R.index:
        sh = (R.loc[b].reindex(df["symbol"]).values / R.loc[a].reindex(df["symbol"]).values)
        df["adv_ratio_shift"] = sh
        df["suspect_split"] = (sh > SPLIT_SHIFT) | (sh < 1 / SPLIT_SHIFT)
    else:
        df["adv_ratio_shift"] = np.nan
        df["suspect_split"] = False
    df["shares_prev"] = [shares_asof(s, a) for s in df["symbol"]]
    df["si_over_shares_prev"] = df["q_prev"] / df["shares_prev"]
    pairs.append(df)
P = pd.concat(pairs, ignore_index=True)
P["anchor_ok"] = P["s0"] >= ANCHOR_63
P["clean"] = ~(P["known_split"] | P["suspect_split"].fillna(False))
PA = P[P["anchor_ok"]]
note("pairs_guard_total", len(PA), f"가드(s0 기준) 통과 · 두 결제일 모두 잔고 있고 직전 잔고>0 인 (종목, 결제일쌍), s0 ≥ {ANCHOR_63}")
note("pairs_known_split", int(PA["known_split"].sum()), "그중 구간 (s−1, s0] 에 split_events·event_checked(split) 기록이 있는 쌍")
note("pairs_suspect_split", int(PA["suspect_split"].sum()),
     f"그중 FINRA adv/야후 거래량 비가 두 결제일 사이 {SPLIT_SHIFT}배 넘게 움직인 쌍(진단용 — 분할 외의 이유도 섞임)")
note("pairs_known_and_suspect", int((PA["known_split"] & PA["suspect_split"]).sum()), "둘 다인 쌍")
kn = PA[PA["known_split"]]
note("known_split_pairs_by_period",
     f"s0<20260827: {int((kn['s0'] < '20260827').sum())} · s0≥20260827: {int((kn['s0'] >= '20260827').sum())}",
     "분할 기록이 있는 쌍의 시기 — event_checked 는 20260827 부터")

qs = [0.001, 0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99, 0.999]


def dist(df, label):
    c = df["chg"]
    r = {"group": label, "n": len(c), "mean": c.mean(), "share_decrease": (c < 0).mean(), "share_zero_change": (c == 0).mean()}
    for cut in DROP_CUTS:
        r[f"n_le_{int(cut * 100)}pct"] = int((c <= cut).sum())
        r[f"share_le_{int(cut * 100)}pct"] = (c <= cut).mean()
    r["n_ge_+100pct"] = int((c >= 1.0).sum())
    for q in qs:
        r[f"q{q}"] = c.quantile(q)
    return r


drows = [dist(PA, "전체(가드, s0≥20231101)"), dist(PA[PA["clean"]], "분할 기록·의심 제외"),
         dist(PA[PA["known_split"]], "분할 기록 있는 쌍만"), dist(PA[PA["suspect_split"] & ~PA["known_split"]], "분할 의심(기록 없음)만")]
for y in sorted(PA["s0"].str[:4].unique()):
    drows.append(dist(PA[PA["clean"] & (PA["s0"].str[:4] == y)], f"분할 제외 · {y}"))
drows.append(dist(P[~P["anchor_ok"] & P["clean"]], "참고: s0<20231101(앵커 규칙 밖) · 분할 제외"))
save(pd.DataFrame(drows), "a03_si_change_dist.csv")

ev = []
for s0, g in P.groupby("s0"):
    gc = g[g["clean"]]
    r = {"s0": s0, "s_prev": g["s_prev"].iloc[0], "anchor_ok": int(s0 >= ANCHOR_63),
         "pairs": len(g), "known_split": int(g["known_split"].sum()), "suspect_split": int(g["suspect_split"].sum()),
         "pairs_clean": len(gc), "with_shares_prev": int(gc["shares_prev"].notna().sum())}
    for cut in DROP_CUTS:
        t = f"le{int(-cut * 100)}"
        d_all = g[g["chg"] <= cut]
        d = gc[gc["chg"] <= cut]
        r[f"drop_{t}_all"] = len(d_all)
        r[f"drop_{t}_clean"] = len(d)
        r[f"drop_{t}_clean_with_shares"] = int(d["shares_prev"].notna().sum())
        for sc in SI_SHARE_CUTS:
            r[f"drop_{t}_clean_si_ge_{int(sc * 100)}pct_shares"] = int((d["si_over_shares_prev"] >= sc).sum())
    ev.append(r)
ev = pd.DataFrame(ev)
save(ev, "a03_si_drop_events_by_date.csv")
eva = ev[ev["anchor_ok"] == 1]
for cut in DROP_CUTS:
    t = f"le{int(-cut * 100)}"
    c = eva[f"drop_{t}_clean"]
    note(f"drop_{t}_per_settlement", f"합 {int(c.sum())} · 결제일당 min {c.min()} / median {c.median():.0f} / max {c.max()} (결제일쌍 {len(c)})",
         f"변화율 ≤ {int(cut * 100)}% · 가드 · 분할 기록·의심 제외 · s0 ≥ {ANCHOR_63}")
    c2 = eva[f"drop_{t}_all"]
    note(f"drop_{t}_per_settlement_no_exclusion", f"합 {int(c2.sum())} · median {c2.median():.0f}", "분할 제외 없이")
evs = eva[eva["with_shares_prev"] > 0]
note("shares_available_from", f"{val['date'].min()} (s0 {evs['s0'].min() if len(evs) else '-'} 부터 {len(evs)}개 결제일쌍)",
     "valuation_rotate.shares 가 s−1 이전 날짜에 있는 쌍이 생기는 첫 s0")
if len(evs):
    note("shares_coverage_in_those", f"{int(evs['with_shares_prev'].sum())} / {int(evs['pairs_clean'].sum())}"
         f" ({100 * evs['with_shares_prev'].sum() / evs['pairs_clean'].sum():.1f}%)", "그 결제일쌍들에서 직전 발행주식수가 있는 쌍")
    for cut in DROP_CUTS:
        t = f"le{int(-cut * 100)}"
        note(f"drop_{t}_with_shares_period",
             f"급감 {int(evs[f'drop_{t}_clean'].sum())} 중 주식수 있음 {int(evs[f'drop_{t}_clean_with_shares'].sum())} · "
             + " · ".join(f"직전 잔고/주식수 ≥ {int(sc * 100)}%: {int(evs[f'drop_{t}_clean_si_ge_{int(sc * 100)}pct_shares'].sum())}"
                          for sc in SI_SHARE_CUTS)
             + f" (결제일쌍 {len(evs)}개, 결제일당 중앙값 "
             + "/".join(f"{evs[f'drop_{t}_clean_si_ge_{int(sc * 100)}pct_shares'].median():.0f}" for sc in SI_SHARE_CUTS) + ")",
             "valuation_rotate 가 있는 구간만")
vr = val.groupby("symbol")["date"].agg(["min", "max", "size"])
note("valuation_rotate_rows_per_symbol", f"종목 {len(vr)} · 종목당 행 중앙값 {int(vr['size'].median())} · 첫 행 날짜 중앙값 {vr['min'].sort_values().iloc[len(vr) // 2]}",
     "valuation_rotate(shares>0) — 순환 수집이라 종목마다 첫 날짜가 다르다")

# ═════════════════════════════════════════════════════════════════════════════
# 7. short_volume_daily
# ═════════════════════════════════════════════════════════════════════════════
con = ro("us_shortvol.db")
sv = pd.read_sql_query("SELECT date, symbol, short_vol, short_exempt_vol, total_vol, market FROM short_volume_daily", con)
svf = pd.read_sql_query("SELECT date, rows, fetched_at FROM shortvol_files_done ORDER BY date", con)
con.close()
note("sv_rows", len(sv), f"short_volume_daily 전체 행, {sv['date'].min()}~{sv['date'].max()}, 날짜 {sv['date'].nunique()}개, 종목 {sv['symbol'].nunique()}개")
note("sv_date_format_bad", int((~sv["date"].str.fullmatch(r"\d{8}")).sum()), "date 가 8자리 숫자가 아닌 행")
sv_dates = sorted(sv["date"].unique())
cal_sv = [d for d in cal_all if sv_dates[0] <= d <= sv_dates[-1]]
missing = [d for d in cal_sv if d not in set(sv_dates)]
extra_sv = [d for d in sv_dates if d not in set(cal_all)]
note("sv_trading_days_expected", len(cal_sv), "daily_ohlcv 거래일(잔행 날 제외) 중 short_volume_daily 범위 안")
note("sv_missing_days", len(missing), " ".join(missing))
note("sv_extra_days", len(extra_sv), "daily_ohlcv 거래일 목록에 없는데 short_volume_daily 에 있는 날: " + " ".join(extra_sv))
svd = sv.groupby("date").agg(rows=("symbol", "size"), total_vol_null=("total_vol", lambda s: int(s.isna().sum())),
                             total_vol_zero=("total_vol", lambda s: int((s == 0).sum())),
                             short_vol_null=("short_vol", lambda s: int(s.isna().sum()))).reset_index()
svd = svd.merge(svf.rename(columns={"rows": "files_done_rows"}), on="date", how="outer")
svd["ohlcv_rows"] = svd["date"].map(cnt)
save(svd, "a03_shortvol_dates.csv")
note("sv_rows_per_day", f"min {int(svd['rows'].min())} ({svd.loc[svd['rows'].idxmin(), 'date']}) / median {int(svd['rows'].median())} / max {int(svd['rows'].max())}", "날짜별 행수")
low = svd[svd["rows"] < 0.8 * svd["rows"].rolling(21, center=True, min_periods=5).median()]
note("sv_low_row_days", len(low), "행수가 주변 21일 중앙값의 80% 미만인 날: " + " ".join(f"{a}({int(b)})" for a, b in low[["date", "rows"]].values))
note("sv_files_done_mismatch", int((svd["rows"] != svd["files_done_rows"]).sum()), "shortvol_files_done.rows ≠ 실제 행수인 날")
note("sv_fetched_at_range", f"{svf['fetched_at'].min()} ~ {svf['fetched_at'].max()}", "shortvol_files_done.fetched_at (ISO)")
fa = pd.to_datetime(svf["fetched_at"]).dt.strftime("%Y%m%d")
lag = [(d8(f) - d8(d)).days for d, f in zip(svf["date"], fa)]
svf["lag_cal_days"] = lag
fa_top = fa.value_counts().sort_values(ascending=False).head(4)
note("sv_fetch_lag", f"적재 달력일 지연 ≤3일인 날 {int((svf['lag_cal_days'] <= 3).sum())} · 4일 이상 {int((svf['lag_cal_days'] > 3).sum())}"
     f" · 한 날짜에 몰아 받은 날(파일 수 상위): " + " ".join(f"{k}:{v}" for k, v in fa_top.items()), "fetched_at 날짜 − 거래일")
svf_inc = svf[svf["lag_cal_days"] <= 5]
note("sv_fetch_lag_incremental", " ".join(f"{k}일:{v}" for k, v in svf_inc["lag_cal_days"].value_counts().sort_index().items()),
     "지연 5일 이하(일일 증분으로 받은 날)의 달력일 지연 분포")
note("sv_short_gt_total", int((sv["short_vol"] > sv["total_vol"]).sum()), "short_vol > total_vol 인 행")
note("sv_total_vol_zero_or_null", int((sv["total_vol"].fillna(0) == 0).sum()), "total_vol 0 또는 NULL")
note("sv_fractional_total", int((sv["total_vol"] != sv["total_vol"].round()).sum()), "total_vol 이 정수가 아닌 행(소수 주식)")
mkv = sv.groupby("market").size().sort_values(ascending=False)
note("sv_market", " ".join(f"{k}:{v}" for k, v in mkv.items()), "market 칸 분포(B·Q·N = 보고 시설)")

# total_vol 대 daily_ohlcv.volume
vl = px[["symbol", "date", "volume"]]
m = sv.merge(vl, on=["date", "symbol"], how="left")
note("sv_rows_no_ohlcv_match", int(m["volume"].isna().sum()), "같은 (날짜, 심볼)의 daily_ohlcv 행이 없는 short_volume_daily 행")
mm = m[(m["volume"] > 0) & (m["total_vol"] > 0)].copy()
mm["ratio"] = mm["total_vol"] / mm["volume"]
mm["ym"] = mm["date"].str[:6]
mon = mm.groupby("ym").agg(rows=("ratio", "size"), ratio_p10=("ratio", lambda s: s.quantile(.1)),
                           ratio_median=("ratio", "median"), ratio_p90=("ratio", lambda s: s.quantile(.9)),
                           share_ratio_gt_1=("ratio", lambda s: (s > 1).mean()),
                           share_ratio_gt_2=("ratio", lambda s: (s > 2).mean()),
                           sum_total_vol=("total_vol", "sum"), sum_ohlcv_volume=("volume", "sum")).reset_index()
mon["sum_ratio"] = mon["sum_total_vol"] / mon["sum_ohlcv_volume"]
save(mon, "a03_shortvol_vs_ohlcv_monthly.csv")
note("sv_ratio_overall", f"행별 중앙값 {mm['ratio'].median():.4f} · p10 {mm['ratio'].quantile(.1):.4f} · p90 {mm['ratio'].quantile(.9):.4f} · "
     f"합계비 {mm['total_vol'].sum() / mm['volume'].sum():.4f} · 비>1 {100 * (mm['ratio'] > 1).mean():.2f}% (n={len(mm)})",
     "total_vol / daily_ohlcv.volume (둘 다 > 0 인 행). 야후 거래량은 분할 반영값")
# 가드 종목만(최근 거래일의 가드) · 최근 60거래일 — 분할 영향이 적은 창
recent = cal[-60:]
g_recent, _, _ = guard(cal[-1])
mr = mm[mm["date"].isin(recent) & mm["symbol"].isin(set(g_recent))]
note("sv_ratio_recent_guard", f"행별 중앙값 {mr['ratio'].median():.4f} · p10 {mr['ratio'].quantile(.1):.4f} · p90 {mr['ratio'].quantile(.9):.4f} · "
     f"합계비 {mr['total_vol'].sum() / mr['volume'].sum():.4f} · 비>1 {100 * (mr['ratio'] > 1).mean():.2f}% (n={len(mr)})",
     f"최근 60거래일({recent[0]}~{recent[-1]}) · {cal[-1]} 가드 종목만")
cov = []
for d in recent[-5:]:
    gd, _, _ = guard(d)
    have = set(sv.loc[sv["date"] == d, "symbol"])
    cov.append(f"{d}:{100 * np.mean([s in have for s in gd]):.1f}%")
note("sv_guard_coverage_last5", " ".join(cov), "최근 5거래일 가드 종목 중 short_volume_daily 행이 있는 비율")
mm["svr"] = mm["short_vol"] / mm["total_vol"]
note("sv_svr_median", f"{mm['svr'].median():.4f} (p10 {mm['svr'].quantile(.1):.4f} · p90 {mm['svr'].quantile(.9):.4f})", "short_vol/total_vol 행별 분포")

save(pd.DataFrame(summary), "a03_summary.csv")
print("done")
