# -*- coding: utf-8 -*-
"""
a02_audit_earnings_xbrl.py — earnings_events · xbrl_facts · cik_ticker 전수 감사 + 8-K 2.02 파일럿 '건수' 확인
====================================================================================================
사용:  python research/alpha_engine_20261227/a02_audit_earnings_xbrl.py <DB 폴더>
  <DB 폴더> 안의 us_fundamentals.db · us_ohlcv.db · us_seed.db 를 sqlite URI mode=ro 로만 연다(쓰기 없음).
  표는 이 스크립트 옆 out/a02_*.csv 로 쓴다. 난수·현재 시각을 쓰지 않으므로 같은 DB 면 같은 CSV 가 나온다.

이 단계의 금지 사항: 사건 뒤 수익(forward return)은 계산하지 않는다. 세는 것은 건수·기간·보유율·결손·분포뿐이다.
  사건 '전' 값(가드용 종가·거래대금)과 사건 당일 거래량 배수만 쓴다. SUE 는 '붙는지'만 세고 값은 쓰지 않는다.

고정한 정의(결과를 보기 전에 정함):
  - accepted 는 UTC 로 읽는다(근거 표: a02_ee_accepted_tz_evidence.csv). 미국 동부 시각 = America/New_York(서머타임 반영).
  - 시간대: 장전 < 09:30 / 장중 09:30 ~ 15:59:59 / 장후 >= 16:00 (동부). 조기 폐장일(13:00)은 따로 다루지 않는다.
  - 거래일 목록: daily_ohlcv 날짜 중 20230713 이후 · 행수가 최대의 10% 이상인 날.
  - 반응일: 동부 접수일이 거래일이고 16:00 전 접수 → 그날, 그 밖(장후 · 주말 · 휴장일) → 그 뒤 첫 거래일. 그 종목 봉이 그 날짜에 있어야 한다.
  - 가드: 반응일 직전 거래일의 종가 >= 5 · 직전 20거래일(그날 포함) 평균 close*volume >= 1e6 (20일 중 15일 이상 봉이 있어야 함).
  - 티커 유일: cik_ticker(대문자) 중 daily_ohlcv 에 있는 티커가 그 CIK 에 정확히 1개이고, 그 티커의 CIK 도 1개.
  - 거래량 배수: 반응일 거래량 / 직전 20거래일 평균 거래량(15일 이상 봉).
"""
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

if len(sys.argv) < 2:
    sys.exit("usage: a02_audit_earnings_xbrl.py <DB folder>")
DBDIR = Path(sys.argv[1])
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(parents=True, exist_ok=True)

CAL_START = "20230713"
ANCHOR_START = "20231101"
FIRST_SNAPSHOT = "20260712"
GUARD_PX, GUARD_AMT, WIN, MINP = 5.0, 1e6, 20, 15
Q_ORDER = {"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4}


def ro(name):
    return sqlite3.connect(f"file:{(DBDIR / name).as_posix()}?mode=ro", uri=True)


def save(df, name, index=False):
    p = OUT / f"a02_{name}.csv"
    df.to_csv(p, index=index, encoding="utf-8-sig", float_format="%.6g", lineterminator="\n")
    print(f"  -> {p.name} ({len(df)} rows)", flush=True)


def qtiles(s, qs=(0.01, 0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99)):
    s = pd.Series(s).dropna()
    d = {"n": len(s)}
    for q in qs:
        d[f"p{int(q*100):02d}"] = s.quantile(q) if len(s) else np.nan
    d["mean"] = s.mean() if len(s) else np.nan
    return d


SUMMARY = []


def note(section, key, value, how=""):
    SUMMARY.append((section, key, value, how))
    print(f"  [{section}] {key} = {value}", flush=True)


# ════════════════════════════════════════════════════════════════════ 1. earnings_events
print("== 1. earnings_events", flush=True)
fc = ro("us_fundamentals.db")
ee = pd.read_sql("select cik, accn, form, filed, accepted, items, report_date, is_earnings from earnings_events", fc)
ee = ee.sort_values(["cik", "accn"], kind="stable").reset_index(drop=True)
ee["items"] = ee["items"].fillna("")
ee["year"] = ee.filed.str[:4]
note("ee", "rows", len(ee), "count(*)")
note("ee", "distinct_cik", ee.cik.nunique(), "")
note("ee", "filed_min", ee.filed.min(), "형식 YYYY-MM-DD")
note("ee", "filed_max", ee.filed.max(), "")
note("ee", "filed_before_2019_rows", int((ee.filed < "2019-01-01").sum()), "수집기 MIN_FILED=2019-01-01")
note("ee", "filed_len_values", ",".join(map(str, sorted(ee.filed.str.len().unique()))), "len(filed)")
note("ee", "accepted_len_values", ",".join(map(str, sorted(ee.accepted.fillna("").str.len().unique()))), "len(accepted) — 24 = YYYY-MM-DDTHH:MM:SS.000Z")
note("ee", "accepted_missing_rows", int((ee.accepted.fillna("") == "").sum()), "NULL 또는 빈 문자열")
note("ee", "accepted_endswith_Z_rows", int(ee.accepted.fillna("").str.endswith("Z").sum()), "")
note("ee", "report_date_empty_rows", int((ee.report_date.fillna("") == "").sum()), "")
note("ee", "accepted_min", ee.accepted.min(), "")
note("ee", "accepted_max", ee.accepted.max(), "")
for k, v in pd.read_sql("select key, value from xbrl_meta order by key", fc).itertuples(index=False):
    note("meta", k, v, "xbrl_meta")

# 1-1 form × 연도
fy_tab = ee.pivot_table(index="form", columns="year", values="accn", aggfunc="count", fill_value=0)
fy_tab["total"] = fy_tab.sum(axis=1)
save(fy_tab.reset_index(), "ee_form_year")

# 1-2 items 형식
code_re = re.compile(r"^\d\.\d\d$")


def items_class(s):
    if s == "":
        return "empty"
    parts = s.split(",")
    if all(code_re.match(p) for p in parts):
        return "codes_comma_no_space"
    if all(code_re.match(p.strip()) for p in parts):
        return "codes_comma_with_space"
    return "other"


ee["items_class"] = ee["items"].map(items_class)
save(ee.groupby(["form", "items_class"]).size().rename("rows").reset_index(), "ee_items_format")
oth = ee[ee.items_class == "other"]
if len(oth):
    save(oth.groupby(["form", "items"]).size().rename("rows").reset_index().sort_values("rows", ascending=False).head(50),
         "ee_items_format_other_top")

# 1-3 항목 코드 × 연도 (8-K · 8-K/A)
k8 = ee[ee.form.isin(["8-K", "8-K/A"])].copy()
ex = k8[["form", "year", "items"]].assign(code=k8["items"].str.split(",")).explode("code")
ex["code"] = ex.code.str.strip()
ex.loc[ex.code == "", "code"] = "(none)"
ct = ex.pivot_table(index=["form", "code"], columns="year", values="items", aggfunc="count", fill_value=0)
ct["total"] = ct.sum(axis=1)
save(ct.reset_index(), "ee_item_code_year")
n_items = k8["items"].map(lambda s: 0 if s == "" else len(s.split(",")))
save(k8.assign(n_items=n_items).groupby(["form", "n_items"]).size().rename("rows").reset_index(), "ee_items_per_filing")

# 2.02 와 함께 나온 항목 조합
e202 = ee[(ee.form == "8-K") & ee["items"].str.contains("2.02", regex=False)].copy()
combo = e202.groupby("items").size().rename("rows").reset_index().sort_values(["rows", "items"], ascending=[False, True])
combo["share"] = combo.rows / len(e202)
save(combo.head(40), "ee_202_item_combo_top")

# 1-4 is_earnings 정의 대조
calc = (ee.form.str.startswith("8-K") & ee["items"].str.contains("2.02", regex=False)).astype(int)
chk = pd.crosstab([ee.form, ee.is_earnings.fillna(-1).astype(int)], calc.rename("calc_8K_and_202")).reset_index()
save(chk, "ee_is_earnings_check")
note("ee", "is_earnings_mismatch_rows", int((ee.is_earnings.fillna(-1).astype(int) != calc).sum()),
     "is_earnings != (form 이 8-K 로 시작 and items 에 '2.02' 포함)")
note("ee", "is_earnings_1_rows", int((ee.is_earnings == 1).sum()), "")
note("ee", "is_earnings_1_form_8K", int(((ee.is_earnings == 1) & (ee.form == "8-K")).sum()), "")
note("ee", "is_earnings_1_form_8KA", int(((ee.is_earnings == 1) & (ee.form == "8-K/A")).sum()), "")
has202_only_substr = ee["items"].str.contains("2.02", regex=False) & ~ex.assign(h=ex.code == "2.02").groupby(level=0).h.any().reindex(ee.index, fill_value=False)
note("ee", "items_contains_202_but_no_exact_code_rows", int(has202_only_substr.sum()), "부분 문자열 일치가 코드 일치와 다른 행(8-K 계열)")

# 1-5 8-K/A 비율
r = []
for y, g in k8.groupby("year"):
    a = (g.form == "8-K/A").sum()
    g2 = g[g["items"].str.contains("2.02", regex=False)]
    a2 = (g2.form == "8-K/A").sum()
    r.append((y, len(g), a, a / len(g), len(g2), a2, a2 / max(len(g2), 1)))
a = (k8.form == "8-K/A").sum()
k202 = k8[k8["items"].str.contains("2.02", regex=False)]
a2 = (k202.form == "8-K/A").sum()
r.append(("all", len(k8), a, a / len(k8), len(k202), a2, a2 / len(k202)))
save(pd.DataFrame(r, columns=["year", "n_8K_family", "n_8KA", "share_8KA", "n_202_family", "n_202_8KA", "share_202_8KA"]),
     "ee_8ka_ratio")

# 1-6 같은 CIK · 같은 filed 날짜 여러 8-K
r = []
for label, g in (("8-K all items", ee[ee.form == "8-K"]), ("8-K with 2.02", e202),
                 ("8-K family(8-K+8-K/A) with 2.02", k202)):
    for y, gy in list(g.groupby("year")) + [("all", g)]:
        sz = gy.groupby(["cik", "filed"]).size()
        r.append((label, y, len(gy), len(sz), int((sz >= 2).sum()), (sz >= 2).mean(),
                  int(sz[sz >= 2].sum()), sz[sz >= 2].sum() / len(gy), int(sz.max())))
save(pd.DataFrame(r, columns=["set", "year", "filings", "cik_days", "cik_days_with_2plus", "share_cik_days_2plus",
                              "filings_in_2plus_days", "share_filings_in_2plus_days", "max_per_cik_day"]),
     "ee_same_day_multi")

# 1-7 accepted: UTC 인가 ET 인가
print("== 1-7 accepted 시간대 판단", flush=True)
acc = pd.to_datetime(ee.accepted, format="%Y-%m-%dT%H:%M:%S.%fZ", errors="coerce")
note("ee", "accepted_parse_fail_rows", int(acc.isna().sum()), "")
ee["acc_naive"] = acc
ee["acc_et"] = acc.dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None)
ee["et_offset_h"] = ((ee.acc_naive - ee.acc_et).dt.total_seconds() / 3600).round().astype("Int64")   # 4 = 서머타임, 5 = 표준시
ev = []
# (a) 문자열 시(hour) 분포 — 8-K 2.02, 서머타임 구간 / 표준시 구간
e202 = ee[(ee.form == "8-K") & ee["items"].str.contains("2.02", regex=False)].copy()
for off, lab in ((4, "DST(Mar~Nov)"), (5, "standard(Nov~Mar)")):
    g = e202[e202.et_offset_h == off]
    h = g.acc_naive.dt.hour.value_counts().reindex(range(24), fill_value=0)
    for hh, n in h.items():
        ev.append(("a_raw_hour_hist_8K_202", lab, f"{hh:02d}", int(n), n / max(len(g), 1)))
# (b) EDGAR 접수 창(동부 06:00~22:00) 안에 드는 비율 — 두 가설
for lab, t in (("as_UTC_converted_to_ET", ee.acc_et), ("as_ET_literal", ee.acc_naive)):
    hm = t.dt.hour * 60 + t.dt.minute
    inside = ((hm >= 360) & (hm <= 22 * 60)).mean()
    ev.append(("b_share_inside_edgar_window_0600_2200_all_forms", lab, "", int(len(ee)), inside))
    wk = (t.dt.dayofweek >= 5).mean()
    ev.append(("b_share_weekend_all_forms", lab, "", int(len(ee)), wk))
# (c) filed 날짜 규칙: 17:30(동부) 이전 접수 → filed = 접수일, 이후 → 다음 영업일. 두 가설에서 'filed == 접수일' 비율
filed_d = pd.to_datetime(ee.filed)
for lab, t in (("as_UTC_converted_to_ET", ee.acc_et), ("as_ET_literal", ee.acc_naive)):
    hm = t.dt.hour * 60 + t.dt.minute
    same = (t.dt.normalize() == filed_d)
    later = (filed_d > t.dt.normalize())
    early = hm <= 17 * 60 + 30
    ev.append(("c_filed_eq_accept_date | accepted<=17:30", lab, "", int(early.sum()), same[early].mean()))
    ev.append(("c_filed_gt_accept_date | accepted>17:30", lab, "", int((~early).sum()), later[~early].mean()))
    ev.append(("c_filed_lt_accept_date (불가능해야 함)", lab, "", int(len(ee)), (filed_d < t.dt.normalize()).mean()))
# (d) 8-K 2.02 의 동부 변환 시각 최빈 시 — 서머타임/표준시에서 같은 현지 시각에 몰리는지
for off, lab in ((4, "DST(Mar~Nov)"), (5, "standard(Nov~Mar)")):
    g = e202[e202.et_offset_h == off]
    h = g.acc_et.dt.hour.value_counts().reindex(range(24), fill_value=0)
    for hh, n in h.items():
        ev.append(("d_ET_hour_hist_8K_202", lab, f"{hh:02d}", int(n), n / max(len(g), 1)))
save(pd.DataFrame(ev, columns=["test", "group", "bucket", "n", "share"]), "ee_accepted_tz_evidence")

# 1-8 시간대 분포(동부)
hm = ee.acc_et.dt.hour * 60 + ee.acc_et.dt.minute
ee["session"] = np.where(hm < 570, "pre", np.where(hm < 960, "intraday", "post"))
ee["et_date"] = ee.acc_et.dt.strftime("%Y%m%d")
ee["et_wkend"] = ee.acc_et.dt.dayofweek >= 5
ee["grp"] = np.where((ee.form == "8-K") & ee["items"].str.contains("2.02", regex=False), "8-K 2.02",
             np.where(ee.form == "8-K", "8-K other", ee.form))
r = []
for (gname, y), g in list(ee.groupby(["grp", "year"])) + [((gn, "all"), g) for gn, g in ee.groupby("grp")]:
    n = len(g)
    vc = g.session.value_counts()
    hmg = g.acc_et.dt.hour * 60 + g.acc_et.dt.minute
    r.append((gname, y, n, vc.get("pre", 0), vc.get("intraday", 0), vc.get("post", 0),
              vc.get("pre", 0) / n, vc.get("intraday", 0) / n, vc.get("post", 0) / n,
              int(g.et_wkend.sum()),
              int(((hmg >= 955) & (hmg < 960)).sum()), int(((hmg >= 960) & (hmg < 965)).sum()),
              int(((hmg >= 565) & (hmg < 570)).sum()), int(((hmg >= 570) & (hmg < 575)).sum())))
save(pd.DataFrame(r, columns=["group", "year", "n", "pre", "intraday", "post", "share_pre", "share_intraday",
                              "share_post", "n_weekend_et", "n_1555_1559", "n_1600_1604", "n_0925_0929", "n_0930_0934"])
     .sort_values(["group", "year"], kind="stable"), "ee_session")
# 30분 단위 히스토그램 (8-K 2.02, 동부)
g = ee[ee.grp == "8-K 2.02"]
hb = ((g.acc_et.dt.hour * 60 + g.acc_et.dt.minute) // 30)
hh = hb.value_counts().sort_index()
save(pd.DataFrame({"et_halfhour_start": [f"{int(b)//2:02d}:{'30' if int(b) % 2 else '00'}" for b in hh.index],
                   "n": hh.values, "share": hh.values / len(g)}), "ee_202_et_halfhour")

# 1-9 최신 구간 · 수집 지연
tail = ee[ee.filed >= "2026-12-01"].groupby(["filed", "grp"]).size().unstack(fill_value=0)
save(tail.reset_index(), "ee_tail_filed_daily")
note("ee", "8K_202_filed_max", e202.filed.max(), "")
note("ee", "8K_202_rows", len(e202), "form='8-K' and items like '%2.02%'")
note("ee", "8K_202_distinct_cik", e202.cik.nunique(), "")
gap = (pd.to_datetime(ee.filed) - ee.acc_et.dt.normalize()).dt.days
save(gap.value_counts().sort_index().rename("rows").rename_axis("filed_minus_et_accept_date_days").reset_index(),
     "ee_filed_minus_accept_days")

# ════════════════════════════════════════════════════════════════════ 2. cik_ticker
print("== 2. cik_ticker", flush=True)
ctk = pd.read_sql("select cik, ticker, name, updated from cik_ticker", fc)
ctk["T"] = ctk.ticker.str.upper()
oc = ro("us_ohlcv.db")
syms = set(r[0] for r in oc.execute("select distinct symbol from daily_ohlcv"))
note("map", "cik_ticker_rows", len(ctk), "")
note("map", "cik_ticker_distinct_cik", ctk.cik.nunique(), "")
note("map", "cik_ticker_distinct_ticker", ctk["T"].nunique(), "대문자 기준")
note("map", "ticker_not_upper_rows", int((ctk.ticker != ctk["T"]).sum()), "")
note("map", "updated_values", ";".join(f"{k}:{v}" for k, v in ctk.updated.value_counts().sort_index().items()), "현재 스냅샷(이력 없음)")
tk_n = ctk.groupby("T").cik.nunique()
ck_n = ctk.groupby("cik")["T"].nunique()
note("map", "tickers_with_2plus_cik", int((tk_n >= 2).sum()), "")
note("map", "ciks_with_2plus_ticker", int((ck_n >= 2).sum()), "")
note("map", "ciks_with_2plus_ticker_max", int(ck_n.max()), "")
ee_ciks = set(ee.cik.unique())
note("map", "ee_cik_not_in_cik_ticker", len(ee_ciks - set(ctk.cik)), "티커 없는 CIK(earnings_events 기준)")
note("map", "ee_rows_cik_not_in_cik_ticker", int((~ee.cik.isin(set(ctk.cik))).sum()), "")
note("map", "cik_ticker_cik_without_ee_rows", len(set(ctk.cik) - ee_ciks), "")
note("map", "cik_ticker_cik_without_8K_202", len(set(ctk.cik) - set(e202.cik)), "")
note("map", "ohlcv_symbols", len(syms), "daily_ohlcv distinct symbol")
note("map", "ohlcv_symbols_in_cik_ticker", len(syms & set(ctk["T"])), "대문자 정확 일치")
norm = lambda s: re.sub(r"[^A-Z0-9]", "", s)
ct_norm = set(map(norm, ctk["T"]))
miss = [s for s in syms if s not in set(ctk["T"])]
note("map", "ohlcv_symbols_matched_only_after_punct_strip", sum(1 for s in miss if norm(s) in ct_norm), "'.'·'-' 제거 뒤에만 일치")
note("map", "cik_ticker_tickers_in_ohlcv", int(ctk["T"].isin(syms).sum()), "")
cto = ctk[ctk["T"].isin(syms)]
ck_no = cto.groupby("cik")["T"].nunique()
note("map", "ciks_with_ohlcv_ticker", len(ck_no), "")
note("map", "ciks_with_exactly1_ohlcv_ticker", int((ck_no == 1).sum()), "")
note("map", "ciks_with_2plus_ohlcv_ticker", int((ck_no >= 2).sum()), "")
multi_t = set(tk_n[tk_n >= 2].index)
uniq = cto[cto.cik.isin(ck_no[ck_no == 1].index) & ~cto["T"].isin(multi_t)]
cik2sym = dict(zip(uniq.cik, uniq["T"]))
note("map", "ciks_unique_ticker_main_rule", len(cik2sym), "ohlcv 티커 1개 and 그 티커의 CIK 1개")
mp = pd.DataFrame({"n_tickers_per_cik": ck_n.value_counts().sort_index()}).rename_axis("k").reset_index()
mp2 = pd.DataFrame({"n_ciks_per_ticker": tk_n.value_counts().sort_index()}).rename_axis("k").reset_index()
save(mp.merge(mp2, on="k", how="outer").sort_values("k"), "cik_ticker_multiplicity")
ex_multi = ctk[ctk["T"].isin(multi_t)].sort_values(["T", "cik"])[["T", "cik", "name"]]
save(ex_multi, "cik_ticker_multi_cik_tickers")
exm = ctk[ctk.cik.isin(ck_no[ck_no >= 2].index) & ctk["T"].isin(syms)].sort_values(["cik", "T"])
exm = exm.groupby("cik").agg(n=("T", "size"), tickers=("T", lambda s: " ".join(s)), name=("name", "first")).reset_index()
n202 = e202.groupby("cik").size()
exm["n_8K_202"] = exm.cik.map(n202).fillna(0).astype(int)
save(exm.sort_values(["n_8K_202", "cik"], ascending=[False, True]), "cik_ticker_multi_ticker_ciks")

# ════════════════════════════════════════════════════════════════════ 3. xbrl_facts
print("== 3. xbrl_facts", flush=True)
xf = pd.read_sql("select cik, tag, unit, end, val, fy, fp, form, filed from xbrl_facts", fc)
note("xbrl", "rows", len(xf), "")
note("xbrl", "distinct_cik", xf.cik.nunique(), "")
note("xbrl", "end_len_values", ",".join(map(str, sorted(xf["end"].str.len().unique()))), "형식 YYYY-MM-DD")
note("xbrl", "filed_len_values", ",".join(map(str, sorted(xf.filed.str.len().unique()))), "")
note("xbrl", "cik_not_in_cik_ticker", len(set(xf.cik) - set(ctk.cik)), "")
note("xbrl", "cik_8K202_without_any_xbrl", len(set(e202.cik) - set(xf.cik)), "")
xf["lag"] = (pd.to_datetime(xf.filed) - pd.to_datetime(xf["end"])).dt.days

r = []
for tag, g in xf.groupby("tag"):
    key = g.groupby(["cik", "end"])
    nf = key.filed.nunique()
    nv = key.val.nunique()
    first = g.sort_values("filed", kind="stable").drop_duplicates(["cik", "end"], keep="first")
    q = qtiles(first.lag, (0.05, 0.25, 0.5, 0.75, 0.95))
    av = g.val.abs()
    r.append(dict(tag=tag, rows=len(g), ciks=g.cik.nunique(), units="|".join(sorted(g.unit.unique())),
                  end_min=g["end"].min(), end_max=g["end"].max(), filed_min=g.filed.min(), filed_max=g.filed.max(),
                  forms="|".join(f"{k}:{v}" for k, v in g.form.value_counts().sort_index().items()),
                  fp="|".join(f"{k}:{v}" for k, v in g.fp.fillna("(null)").value_counts().sort_index().items()),
                  keys_cik_end=len(nf), keys_refiled=int((nf >= 2).sum()), share_refiled=(nf >= 2).mean(),
                  keys_val_changed=int((nv >= 2).sum()), share_val_changed=(nv >= 2).mean(),
                  first_lag_p05=q["p05"], first_lag_p25=q["p25"], first_lag_p50=q["p50"], first_lag_p75=q["p75"],
                  first_lag_p95=q["p95"], lag_max=g.lag.max(), lag_min=g.lag.min(),
                  val_null=int(g.val.isna().sum()), val_neg=int((g.val < 0).sum()), val_zero=int((g.val == 0).sum()),
                  abs_p50=av.quantile(0.5), abs_p99=av.quantile(0.99), abs_max=av.max()))
save(pd.DataFrame(r), "xbrl_tag")

# 단위·값 이상
an = []
eps = xf[xf.tag.isin(["EarningsPerShareDiluted", "EarningsPerShareBasic"])]
for tag, g in eps.groupby("tag"):
    for th in (100, 1000, 10000):
        an.append((tag, f"abs(val) > {th}", int((g.val.abs() > th).sum()), g[g.val.abs() > th].cik.nunique()))
for tag in ("CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding"):
    g = xf[xf.tag == tag]
    an.append((tag, "val <= 0", int((g.val <= 0).sum()), g[g.val <= 0].cik.nunique()))
    an.append((tag, "0 < val < 1000", int(((g.val > 0) & (g.val < 1000)).sum()), g[(g.val > 0) & (g.val < 1000)].cik.nunique()))
    an.append((tag, "val > 5e10", int((g.val > 5e10).sum()), g[g.val > 5e10].cik.nunique()))
    # 같은 회사 안에서 직전 값 대비 1000배 이상 튐(단위 표기 실수 의심)
    gs = g.sort_values(["cik", "end", "filed"], kind="stable")
    ratio = gs.val / gs.groupby("cik").val.shift(1)
    bad = (ratio >= 1000) | ((ratio <= 0.001) & (ratio > 0))
    an.append((tag, "jump x1000 or x0.001 vs previous row (same cik)", int(bad.sum()), gs[bad].cik.nunique()))
for tag in ("Assets",):
    g = xf[xf.tag == tag]
    an.append((tag, "val <= 0", int((g.val <= 0).sum()), g[g.val <= 0].cik.nunique()))
    an.append((tag, "0 < val < 1000 (USD)", int(((g.val > 0) & (g.val < 1000)).sum()), g[(g.val > 0) & (g.val < 1000)].cik.nunique()))
for tag in ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"):
    g = xf[xf.tag == tag]
    an.append((tag, "val < 0", int((g.val < 0).sum()), g[g.val < 0].cik.nunique()))
an.append(("(all)", "unit not in {USD, USD/shares, shares}", int((~xf.unit.isin(["USD", "USD/shares", "shares"])).sum()), 0))
tu = xf.groupby("tag").unit.nunique()
an.append(("(all)", "tags with 2+ units", int((tu >= 2).sum()), 0))
an.append(("(all)", "fp is null", int(xf.fp.isna().sum()), xf[xf.fp.isna()].cik.nunique()))
an.append(("(all)", "fp not in Q1/Q2/Q3/FY and not null", int((~xf.fp.isin(["Q1", "Q2", "Q3", "FY"]) & xf.fp.notna()).sum()), 0))
an.append(("(all)", "fy is null", int(xf.fy.isna().sum()), 0))
an.append(("(all)", "filed < end (lag<0)", int((xf.lag < 0).sum()), 0))
an.append(("(all)", "lag > 400d", int((xf.lag > 400).sum()), 0))
# 같은 (cik, tag, end, filed) 가 양식만 달라 두 줄(10-Q 와 10-K 등)
dd = xf.groupby(["cik", "tag", "end", "filed"]).size()
an.append(("(all)", "same (cik,tag,end,filed) in 2+ forms", int((dd >= 2).sum()), 0))
save(pd.DataFrame(an, columns=["tag", "check", "rows", "ciks"]), "xbrl_unit_anomaly")

# 분기 보유율 — end 의 달력 분기별, 분모 = 그 분기에 Assets(10-Q/10-K 계열) 가 있는 CIK
print("  분기 보유율 ...", flush=True)
xf["cq"] = xf["end"].str[:4] + "Q" + ((xf["end"].str[5:7].astype(int) - 1) // 3 + 1).astype(str)
dom = xf[xf.form.isin(["10-Q", "10-K", "10-Q/A", "10-K/A"])]
CONCEPTS = {
    "eps_diluted": ["EarningsPerShareDiluted"], "eps_basic": ["EarningsPerShareBasic"],
    "eps_any": ["EarningsPerShareDiluted", "EarningsPerShareBasic"],
    "revenue_any": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    "op_income": ["OperatingIncomeLoss"], "net_income": ["NetIncomeLoss"], "assets": ["Assets"],
    "equity": ["StockholdersEquity"], "ocf": ["NetCashProvidedByUsedInOperatingActivities"],
    "shares_bs": ["CommonStockSharesOutstanding"], "shares_dei": ["EntityCommonStockSharesOutstanding"],
    "shares_any": ["CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding"],
}
base = dom[dom.tag == "Assets"].groupby("cq").cik.agg(lambda s: set(s))
rows = []
for cq, bset in base.items():
    d = {"end_calendar_quarter": cq, "ciks_with_assets_10QK": len(bset)}
    sub = dom[dom.cq == cq]
    for cname, tags in CONCEPTS.items():
        have = set(sub[sub.tag.isin(tags)].cik)
        d[cname] = len(have & bset) / len(bset)
    rows.append(d)
save(pd.DataFrame(rows).sort_values("end_calendar_quarter"), "xbrl_quarter_cover")
# 유일 티커로 붙는 CIK 만(파일럿 대상에 가까운 분모)
rows = []
ucik = set(cik2sym)
for cq, bset in base.items():
    bset = bset & ucik
    if not bset:
        continue
    d = {"end_calendar_quarter": cq, "ciks_with_assets_10QK": len(bset)}
    sub = dom[(dom.cq == cq) & dom.cik.isin(bset)]
    for cname, tags in CONCEPTS.items():
        d[cname] = sub[sub.tag.isin(tags)].cik.nunique() / len(bset)
    rows.append(d)
save(pd.DataFrame(rows).sort_values("end_calendar_quarter"), "xbrl_quarter_cover_unique_ticker")

# filed − end 지연 분포(양식별, 최초 공시 행)
first_all = xf.sort_values("filed", kind="stable").drop_duplicates(["cik", "tag", "end"], keep="first")
r = []
for (tag, form), g in first_all.groupby(["tag", "form"]):
    d = {"tag": tag, "form_of_first_filing": form}
    d.update(qtiles(g.lag, (0.05, 0.25, 0.5, 0.75, 0.95)))
    d["share_lag_gt_100d"] = (g.lag > 100).mean()
    r.append(d)
save(pd.DataFrame(r), "xbrl_filed_lag")
# 재공시 간격
k = xf.groupby(["cik", "tag", "end"]).filed.agg(["min", "max", "nunique"])
k["span"] = (pd.to_datetime(k["max"]) - pd.to_datetime(k["min"])).dt.days
r = []
for tag, g in k.groupby(level="tag"):
    re_ = g[g["nunique"] >= 2]
    d = {"tag": tag, "keys": len(g), "refiled_keys": len(re_), "share": len(re_) / len(g),
         "filings_per_key_mean": g["nunique"].mean(), "filings_per_key_max": int(g["nunique"].max())}
    d.update({f"span_{kk}": vv for kk, vv in qtiles(re_.span, (0.25, 0.5, 0.75, 0.95)).items() if kk != "n"})
    r.append(d)
save(pd.DataFrame(r), "xbrl_refile")

# ════════════════════════════════════════════════════════════════════ 4. 파일럿 건수 (수익 계산 없음)
print("== 4. 파일럿: 8-K 2.02 → 티커 → 반응일 → 가드", flush=True)
px = pd.read_sql(f"select symbol, date, close, volume from daily_ohlcv where date >= '{CAL_START}'", oc)
note("ohlcv", "date_len_values", ",".join(map(str, sorted(px.date.str.len().unique()))), "형식 YYYYMMDD")
dcnt = px.groupby("date").size()
cal = sorted(dcnt[dcnt >= 0.1 * dcnt.max()].index)
note("ohlcv", "dates_ge_20230713", len(dcnt), "")
note("ohlcv", "trading_days_kept", len(cal), "행수 >= 최대의 10%")
note("ohlcv", "dropped_dates", ";".join(f"{d}:{n}" for d, n in dcnt[dcnt < 0.1 * dcnt.max()].items()), "휴장일 잔행")
note("ohlcv", "cal_first", cal[0], "")
note("ohlcv", "cal_last", cal[-1], "")
px = px[px.date.isin(set(cal))]
Cl = px.pivot(index="date", columns="symbol", values="close").reindex(cal)
Vo = px.pivot(index="date", columns="symbol", values="volume").reindex(cal)
del px
amt20 = (Cl * Vo).rolling(WIN, min_periods=MINP).mean()
vol20_prev = Vo.rolling(WIN, min_periods=MINP).mean().shift(1)
cal_arr = np.array(cal)
cal_idx = {d: i for i, d in enumerate(cal)}
col_idx = {s: j for j, s in enumerate(Cl.columns)}
Cl_v, Vo_v, A_v, V20_v = Cl.values, Vo.values.astype(float), amt20.values, vol20_prev.values

sc = ro("us_seed.db")
first_list = dict(sc.execute("select symbol, min(date) from listing_daily group by symbol").fetchall())
note("seed", "listing_daily_date_len", ",".join(map(str, sorted({len(v) for v in first_list.values()}))), "형식 YYYYMMDD")

P = e202[["cik", "accn", "filed", "accepted", "items", "report_date"]].merge(
    ee[["cik", "accn", "acc_et", "session", "et_date"]], on=["cik", "accn"], how="left")
P = P.sort_values(["cik", "accn"], kind="stable").reset_index(drop=True)
funnel = [("0_8K_with_202_all_years", len(P), P.cik.nunique())]
P["in_ct"] = P.cik.isin(set(ctk.cik))
P["n_ohlcv_tk"] = P.cik.map(ck_no).fillna(0).astype(int)
P["symbol"] = P.cik.map(cik2sym)
P["w"] = P.et_date >= CAL_START
W = P[P.w]
funnel.append(("1_et_accept_date_ge_20230713", len(W), W.cik.nunique()))
funnel.append(("1a_  cik has no ticker in daily_ohlcv", int((W.n_ohlcv_tk == 0).sum()), W[W.n_ohlcv_tk == 0].cik.nunique()))
funnel.append(("1b_  cik has 2+ tickers in daily_ohlcv (dropped)", int((W.n_ohlcv_tk >= 2).sum()), W[W.n_ohlcv_tk >= 2].cik.nunique()))
funnel.append(("1c_  cik has 1 ticker but ticker has 2+ ciks (dropped)",
               int(((W.n_ohlcv_tk == 1) & W.symbol.isna()).sum()), W[(W.n_ohlcv_tk == 1) & W.symbol.isna()].cik.nunique()))
W = W[W.symbol.notna()].copy()
funnel.append(("2_unique_ticker", len(W), W.symbol.nunique()))

# 반응일
pos = np.searchsorted(cal_arr, W.et_date.values, side="left")          # et_date 이상인 첫 거래일
is_td = np.array([p < len(cal) and cal_arr[p] == d for p, d in zip(pos, W.et_date.values)])
after = (W.session.values == "post") | ~is_td
ri = np.where(is_td & (W.session.values != "post"), pos, np.where(is_td, pos + 1, pos))
W["ri"] = ri
W["nontrading_accept_day"] = ~is_td
W = W.assign(has_cal=W.ri < len(cal))
funnel.append(("2a_  reaction day beyond last ohlcv date (dropped)", int((~W.has_cal).sum()), W[~W.has_cal].symbol.nunique()))
funnel.append(("2b_  accepted on non-trading ET date (-> next trading day)", int(W.nontrading_accept_day.sum()), 0))
W = W[W.has_cal].copy()
W["rdate"] = cal_arr[W.ri.values]
cj = W.symbol.map(col_idx).values
W["bar"] = ~np.isnan(Cl_v[W.ri.values, cj])
funnel.append(("3_reaction_day_bar_exists", int(W.bar.sum()), W[W.bar].symbol.nunique()))
funnel.append(("3a_  no bar on reaction day (dropped)", int((~W.bar).sum()), W[~W.bar].symbol.nunique()))
W = W[W.bar].copy()
cj = W.symbol.map(col_idx).values
pi = W.ri.values - 1
okp = pi >= 0
pc = np.where(okp, Cl_v[np.maximum(pi, 0), cj], np.nan)
pa = np.where(okp, A_v[np.maximum(pi, 0), cj], np.nan)
W["prev_close"] = pc
W["prev_amt20"] = pa
W["g_px"] = pc >= GUARD_PX
W["g_amt"] = pa >= GUARD_AMT
W["guard"] = W.g_px & W.g_amt
W["volratio"] = Vo_v[W.ri.values, cj] / V20_v[W.ri.values, cj]
W["first_list"] = W.symbol.map(first_list)
W["rule4_excl"] = W.first_list.notna() & (W.first_list > FIRST_SNAPSHOT) & (W.rdate < W.first_list)
W["never_listed"] = W.first_list.isna()
funnel.append(("3b_  prev-day close missing", int(np.isnan(pc).sum()), 0))
funnel.append(("3c_  prev-day amt20 missing (<15 bars in 20d)", int(np.isnan(pa).sum()), 0))
funnel.append(("3d_  fail price guard (close<5, incl. missing)", int((~W.g_px).sum()), 0))
funnel.append(("3e_  fail amount guard (amt20<1M, incl. missing)", int((~W.g_amt).sum()), 0))
G = W[W.guard].copy()
funnel.append(("4_guard_pass (rdate>=20230713)", len(G), G.symbol.nunique()))
funnel.append(("4a_  of which symbol first seen in listing_daily after 20260712 and rdate before it (rule 4)",
               int(G.rule4_excl.sum()), G[G.rule4_excl].symbol.nunique()))
funnel.append(("4b_  of which symbol never in listing_daily (gone before 20260712)", int(G.never_listed.sum()),
               G[G.never_listed].symbol.nunique()))
G2 = G[G.rdate >= ANCHOR_START]
funnel.append(("5_guard_pass and rdate>=20231101", len(G2), G2.symbol.nunique()))
funnel.append(("5a_  and not rule4-excluded", int((~G2.rule4_excl).sum()), G2[~G2.rule4_excl].symbol.nunique()))
u = G2[~G2.rule4_excl].drop_duplicates(["symbol", "rdate"])
funnel.append(("5b_  unique (symbol, reaction day)", len(u), u.symbol.nunique()))
save(pd.DataFrame(funnel, columns=["step", "events", "ciks_or_symbols"]), "pilot_funnel")

# 연·분기 / 월
W["yq"] = W.rdate.str[:4] + "Q" + ((W.rdate.str[4:6].astype(int) - 1) // 3 + 1).astype(str)
W["ym"] = W.rdate.str[:6]


def period_table(col):
    r = []
    for k, g in W.groupby(col):
        gg = g[g.guard]
        r.append({col: k, "events_with_bar": len(g), "symbols_with_bar": g.symbol.nunique(),
                  "guard_pass": len(gg), "guard_pass_symbols": gg.symbol.nunique(),
                  "guard_pass_ge_20231101": int((gg.rdate >= ANCHOR_START).sum()),
                  "guard_pass_rule4_excl": int(gg.rule4_excl.sum()),
                  "guard_pass_unique_symbol_day": len(gg.drop_duplicates(["symbol", "rdate"])),
                  "share_guard": len(gg) / len(g),
                  "pre": int((gg.session == "pre").sum()), "intraday": int((gg.session == "intraday").sum()),
                  "post": int((gg.session == "post").sum()),
                  "trading_days_in_period": int(sum(1 for d in cal if (d[:6] == k if col == "ym" else
                                                   d[:4] + "Q" + str((int(d[4:6]) - 1) // 3 + 1) == k)))})
    return pd.DataFrame(r)


save(period_table("yq"), "pilot_by_quarter")
save(period_table("ym"), "pilot_by_month")
# 반응일별 사건 수 분포(쏠림)
perday = W[W.guard & (W.rdate >= ANCHOR_START)].groupby("rdate").size().reindex([d for d in cal if d >= ANCHOR_START], fill_value=0)
d = qtiles(perday, (0.1, 0.25, 0.5, 0.75, 0.9, 0.99))
d.update({"max": int(perday.max()), "days_with_0": int((perday == 0).sum()),
          "share_events_on_top10pct_days": perday.sort_values(ascending=False).head(max(1, len(perday) // 10)).sum() / perday.sum()})
save(pd.DataFrame([d]), "pilot_events_per_day")

# 종목당 연 사건 수
r = []
for label, g in (("with_bar", W), ("guard_pass", W[W.guard])):
    g = g.assign(y=g.rdate.str[:4])
    for y, gy in g.groupby("y"):
        c = gy.groupby("symbol").size()
        vc = c.clip(upper=8).value_counts().sort_index()
        d = {"set": label, "year": y, "symbols": len(c), "events": int(c.sum()), "mean": c.mean(), "median": c.median()}
        for kk in range(1, 9):
            d[f"n_{kk}{'plus' if kk == 8 else ''}"] = int(vc.get(kk, 0))
        d["share_3to5"] = ((c >= 3) & (c <= 5)).mean()
        d["share_eq4"] = (c == 4).mean()
        r.append(d)
save(pd.DataFrame(r), "pilot_per_symbol_year")

# 같은 종목 60일 안 중복
r = []
for label, g in (("with_bar", W), ("guard_pass", W[W.guard]), ("guard_pass_ge_20231101", W[W.guard & (W.rdate >= ANCHOR_START)])):
    g = g.sort_values(["symbol", "rdate", "accn"], kind="stable")
    rd = pd.to_datetime(g.rdate)
    gapd = (rd - rd.groupby(g.symbol).shift(1)).dt.days
    has_prev = gapd.notna()
    bins = [("same_reaction_day", gapd == 0), ("1_7d", (gapd >= 1) & (gapd <= 7)), ("8_30d", (gapd >= 8) & (gapd <= 30)),
            ("31_59d", (gapd >= 31) & (gapd <= 59)), ("60_80d", (gapd >= 60) & (gapd <= 80)),
            ("81_100d", (gapd >= 81) & (gapd <= 100)), ("101_135d", (gapd >= 101) & (gapd <= 135)), ("136d_plus", gapd >= 136)]
    d = {"set": label, "events": len(g), "events_with_prev": int(has_prev.sum()),
         "lt60d": int((gapd < 60).sum()), "share_lt60d_of_all": (gapd < 60).sum() / len(g)}
    for nm, m in bins:
        d[nm] = int(m.sum())
    r.append(d)
save(pd.DataFrame(r), "pilot_gap60")
# 60일 안 중복 사건의 항목 조합(무엇이 중복인지)
g = W[W.guard & (W.rdate >= ANCHOR_START)].sort_values(["symbol", "rdate", "accn"], kind="stable")
rd = pd.to_datetime(g.rdate)
gapd = (rd - rd.groupby(g.symbol).shift(1)).dt.days
dup = g[gapd < 60]
dc = dup.groupby("items").size().rename("rows").reset_index().sort_values(["rows", "items"], ascending=[False, True])
dc["share"] = dc.rows / max(len(dup), 1)
save(dc.head(25), "pilot_gap60_item_combo")

# 반응일 거래량 배수
r = []
for label, g in (("with_bar", W), ("guard_pass", W[W.guard]), ("guard_pass_ge_20231101", W[W.guard & (W.rdate >= ANCHOR_START)]),
                 ("guard_pass_ge_20231101_pre", W[W.guard & (W.rdate >= ANCHOR_START) & (W.session == "pre")]),
                 ("guard_pass_ge_20231101_intraday", W[W.guard & (W.rdate >= ANCHOR_START) & (W.session == "intraday")]),
                 ("guard_pass_ge_20231101_post", W[W.guard & (W.rdate >= ANCHOR_START) & (W.session == "post")])):
    v = g.volratio.replace([np.inf, -np.inf], np.nan)
    d = {"set": label, "events": len(g), "ratio_missing": int(v.isna().sum())}
    d.update(qtiles(v))
    for th in (1.0, 1.5, 2.0, 3.0, 5.0):
        d[f"share_ge_{th}"] = (v >= th).sum() / v.notna().sum()
    r.append(d)
save(pd.DataFrame(r), "pilot_volratio")
# 대조: 사건이 아닌 날의 같은 배수(가드 통과 종목·날 전체) — 분포만
gm = ((Cl.shift(1) >= GUARD_PX) & (amt20.shift(1) >= GUARD_AMT)).values
allr = (Vo_v / V20_v)
mask = gm & np.isfinite(allr)
mask[: cal_idx[ANCHOR_START] if ANCHOR_START in cal_idx else 0, :] = False
base_v = allr[mask]
d = {"set": "all guard-pass symbol-days ge 20231101 (baseline)", "events": int(mask.sum()), "ratio_missing": 0}
d.update(qtiles(base_v))
for th in (1.0, 1.5, 2.0, 3.0, 5.0):
    d[f"share_ge_{th}"] = float((base_v >= th).mean())
save(pd.DataFrame([d]), "pilot_volratio_baseline")

# ── SUE 를 붙일 수 있는 비율 (us_sue_scan_20260830.py 의 정의 그대로: 값은 쓰지 않고 유무만)
print("== 4-2. SUE 부착률", flush=True)
E = xf[xf.tag.isin(["EarningsPerShareDiluted", "EarningsPerShareBasic"])
       & ((xf.form.str.startswith("10-Q") & xf.fp.isin(["Q1", "Q2", "Q3"])) | (xf.form.str.startswith("10-K") & (xf.fp == "FY")))].copy()
E["filed8"] = E.filed.str.replace("-", "", regex=False)
E["end8"] = E["end"].str.replace("-", "", regex=False)
E = E.sort_values(["filed8", "cik", "tag", "end8", "form"], kind="stable")       # 원본은 filed8 만 정렬(동률 순서 미정) — 여기선 고정
dil = E[E.tag == "EarningsPerShareDiluted"].drop_duplicates(["cik", "end8"], keep="first")
bas = E[E.tag == "EarningsPerShareBasic"].drop_duplicates(["cik", "end8"], keep="first")
bas = bas.merge(dil[["cik", "end8"]].assign(_h=1), on=["cik", "end8"], how="left")
bas = bas[bas._h.isna()].drop(columns="_h")
E2 = pd.concat([dil, bas], ignore_index=True)
E2["qn"] = E2.fp.map(Q_ORDER)
rows = []
for (cik, fy), g in E2.groupby(["cik", "fy"]):
    g = g.sort_values("qn", kind="stable").drop_duplicates("qn", keep="first")
    ytd = dict(zip(g.qn, g.val))
    for qn, e8, f8 in zip(g.qn, g.end8, g.filed8):
        if qn == 1:
            q = ytd[1]
        elif (qn - 1) in ytd:
            q = ytd[qn] - ytd[qn - 1]
        else:
            continue
        rows.append((cik, fy, qn, e8, f8, q))
Q = pd.DataFrame(rows, columns=["cik", "fy", "qn", "end8", "filed8", "q_eps"])
Q = Q.sort_values(["cik", "end8"], kind="stable")
prev = Q[["cik", "fy", "qn", "q_eps"]].rename(columns={"q_eps": "q_prev"})
prev["fy"] = prev.fy + 1
Q = Q.merge(prev, on=["cik", "fy", "qn"], how="left")
Q["dq"] = Q.q_eps - Q.q_prev
Q = Q.sort_values(["cik", "end8"], kind="stable")
Q["sd8"] = Q.groupby("cik")["dq"].transform(lambda s: s.shift(1).rolling(8, min_periods=4).std(ddof=1))
with np.errstate(divide="ignore", invalid="ignore"):
    Q["sue_ok"] = np.isfinite(Q.dq / Q.sd8.replace(0, np.nan))
note("sue", "eps_ytd_rows_after_first_filed_dedup", len(E2), "")
note("sue", "recovered_quarter_rows", len(Q), "")
note("sue", "recovered_quarter_rows_with_sue", int(Q.sue_ok.sum()), "유한한 SUE 가 나오는 분기 수")
note("sue", "sue_filed_min", Q[Q.sue_ok].filed8.min(), "")
note("sue", "sue_filed_max", Q[Q.sue_ok].filed8.max(), "")
note("sue", "ciks_with_any_sue", Q[Q.sue_ok].cik.nunique(), "")

ev = W[["cik", "accn", "symbol", "filed", "rdate", "guard", "session"]].copy()
ev["filed8"] = ev.filed.str.replace("-", "", regex=False)
ev["f_dt"] = pd.to_datetime(ev.filed8)
ev["r_dt"] = pd.to_datetime(ev.rdate)
Qd = Q.assign(end_dt=pd.to_datetime(Q.end8), qf_dt=pd.to_datetime(Q.filed8))
# (1) 사건에 해당하는 분기: 그 CIK 의 복원 분기 중 end < 8-K filed 이고 가장 늦은 것, 단 filed − end <= 120일
ev = ev.sort_values("f_dt", kind="stable")
m = pd.merge_asof(ev, Qd[["cik", "end_dt", "qf_dt", "sue_ok", "qn"]].sort_values("end_dt", kind="stable"),
                  left_on="f_dt", right_on="end_dt", by="cik", direction="backward", allow_exact_matches=False)
m["q_matched"] = m.end_dt.notna() & ((m.f_dt - m.end_dt).dt.days <= 120)
m["sue_hind"] = m.q_matched & m.sue_ok.fillna(False).astype(bool)
m["lag10q"] = (m.qf_dt - m.f_dt).dt.days
m["sue_by_filed"] = m.sue_hind & (m.qf_dt <= m.f_dt)
m["sue_before_rdate"] = m.sue_hind & (m.qf_dt < m.r_dt)
# (2) 스캔 규칙 그대로: 반응일 r 기준 filed8 < r 이고 r − 120일 이상인 SUE 중 마지막 것
S = Qd[Qd.sue_ok][["cik", "qf_dt", "end_dt"]].rename(columns={"end_dt": "s_end"}).sort_values("qf_dt", kind="stable")
m = m.sort_values("r_dt", kind="stable")
m2 = pd.merge_asof(m, S, left_on="r_dt", right_on="qf_dt", by="cik", direction="backward", allow_exact_matches=False,
                   suffixes=("", "_s"))
m2["scan_attach"] = m2.qf_dt_s.notna() & ((m2.r_dt - m2.qf_dt_s).dt.days <= 120)
m2["scan_attach_is_this_quarter"] = m2.scan_attach & m2.q_matched & (m2.s_end == m2.end_dt)
m2["scan_attach_is_older_quarter"] = m2.scan_attach & ~m2.scan_attach_is_this_quarter
r = []
for label, g in (("with_bar", m2), ("guard_pass", m2[m2.guard]), ("guard_pass_ge_20231101", m2[m2.guard & (m2.rdate >= ANCHOR_START)])):
    for y, gy in list(g.groupby(g.rdate.str[:4])) + [("all", g)]:
        n = len(gy)
        if n == 0:
            continue
        hl = gy[gy.sue_hind].lag10q
        r.append({"set": label, "year": y, "events": n,
                  "has_any_xbrl_eps_quarter": gy.cik.isin(set(Q.cik)).mean(),
                  "quarter_matched(end<8K filed<=end+120d)": gy.q_matched.mean(),
                  "sue_exists_for_that_quarter(hindsight)": gy.sue_hind.mean(),
                  "sue_10QK_filed<=8K_filed_date": gy.sue_by_filed.mean(),
                  "sue_10QK_filed<reaction_day(scan PIT rule)": gy.sue_before_rdate.mean(),
                  "scan_rule_attach_any(120d window)": gy.scan_attach.mean(),
                  "scan_rule_attach_this_quarter": gy.scan_attach_is_this_quarter.mean(),
                  "scan_rule_attach_older_quarter": gy.scan_attach_is_older_quarter.mean(),
                  "lag_10QK_minus_8K_days_p10": hl.quantile(0.1) if len(hl) else np.nan,
                  "lag_p50": hl.quantile(0.5) if len(hl) else np.nan,
                  "lag_p90": hl.quantile(0.9) if len(hl) else np.nan,
                  "share_lag_eq0": (hl == 0).mean() if len(hl) else np.nan,
                  "share_lag_1to3": ((hl >= 1) & (hl <= 3)).mean() if len(hl) else np.nan,
                  "share_lag_gt30": (hl > 30).mean() if len(hl) else np.nan,
                  "share_lag_negative": (hl < 0).mean() if len(hl) else np.nan})
save(pd.DataFrame(r), "pilot_sue_attach")
# 부착 실패 사유(가드 통과 · 20231101 이후)
g = m2[m2.guard & (m2.rdate >= ANCHOR_START)]
has_x = g.cik.isin(set(xf.cik))
has_eps = g.cik.isin(set(E2.cik))
has_q = g.cik.isin(set(Q.cik))
reasons = [("events", len(g)),
           ("cik has no xbrl_facts row at all", int((~has_x).sum())),
           ("cik has xbrl but no EPS row (10-Q/10-K, fp Q1-Q3/FY)", int((has_x & ~has_eps).sum())),
           ("cik has EPS rows but no recoverable quarter", int((has_eps & ~has_q).sum())),
           ("has quarters but none matched to this 8-K (no end within 120d before filed)", int((has_q & ~g.q_matched).sum())),
           ("quarter matched but SUE not finite (history < 4 prior yoy diffs, or sd=0, or no prior-year quarter)",
            int((g.q_matched & ~g.sue_hind).sum())),
           ("SUE exists (hindsight)", int(g.sue_hind.sum())),
           ("  of which 10-Q/K filed on or before the 8-K filed date", int(g.sue_by_filed.sum())),
           ("  of which 10-Q/K filed after the 8-K filed date", int((g.sue_hind & ~g.sue_by_filed).sum()))]
save(pd.DataFrame(reasons, columns=["bucket", "events"]), "pilot_sue_attach_reasons")

# 사건 목록(수익 없음) — 뒤 단계가 같은 표본을 다시 만들지 않도록
keep = W[["cik", "accn", "symbol", "filed", "accepted", "session", "et_date", "rdate", "items", "prev_close", "prev_amt20",
          "g_px", "g_amt", "guard", "rule4_excl", "never_listed", "volratio"]].sort_values(["rdate", "symbol", "accn"], kind="stable")
save(keep, "pilot_events")

save(pd.DataFrame(SUMMARY, columns=["section", "key", "value", "how"]), "summary")
print("done.", flush=True)
