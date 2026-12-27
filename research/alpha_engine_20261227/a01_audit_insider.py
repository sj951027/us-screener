# -*- coding: utf-8 -*-
"""
a01_audit_insider.py — insider_tx(Form 4 P/S) 전수 감사 + '임원·이사 매수 공시일' 사건 건수 확인.

사용:  python a01_audit_insider.py <DB 폴더>      (기본값 없음 · 읽기 전용 mode=ro)
출력:  research/alpha_engine_20261227/out/a01_*.csv   (다시 돌리면 같은 파일)

** 사건 뒤 수익은 계산하지 않는다. ** 건수·기간·결손·분포만 센다.
가드 판정에는 공시일 '직전' 거래일의 종가·20일 평균 거래대금만 쓴다.

날짜 형식(실측): insider_tx.filed / trans_date = 'YYYY-MM-DD', insider_files_done.done_at = 'YYYY-MM-DD',
                 daily_ohlcv.date = 'YYYYMMDD'.

정의(이 스크립트 안에서 고정):
  CUT            = 20230713 (그 앞 가격 이력은 재수집 종목에만 있다)
  거래일 목록     = daily_ohlcv 의 CUT 이후 날짜 중 행수가 최대의 10% 이상인 날
  가드            = 공시일 직전 거래일(목록에서 filed 보다 앞선 마지막 날)에 그 종목 행이 있고
                    종가 >= 5 · 그 날까지 그 종목의 20거래일(CUT 이후 행만, 20개 다 있어야 함) 평균 close*volume >= 1e6
  사건            = code='P' 이고 (is_officer=1 또는 is_director=1) 인 행을 (symbol, filed) 로 묶은 것
  30일 매수자 수  = 같은 symbol 에서 filed 가 [F-30일, F](달력일, 양끝 포함) 인 임원·이사 P 행의 서로 다른 owner_cik 수
  금액            = 그 사건(그 공시일) 임원·이사 P 행의 shares*price 합 (price>0 · shares>0 인 행만)
  정례 매수자     = 같은 (issuer_cik, owner_cik) 가 거래 연도 Y 의 같은 달에 Y-1 · Y-2 · Y-3 모두 P 거래(trans_date 기준, 관계 플래그 무관)
  자료상 판정 가능 = Y-3 >= 2019 (자료는 2019q1 공시분부터)  →  Y >= 2022
  CMP 식 분류 가능 = 그 owner 가 Y-1 · Y-2 · Y-3 각 해에 P 거래가 1건 이상(달 무관)
  60거래일 겹침   = 같은 종목의 가드 통과 사건끼리, 거래일 목록 위치 차이 <= 60
"""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

if len(sys.argv) < 2:
    sys.exit("usage: python a01_audit_insider.py <DB folder>")
DBDIR = Path(sys.argv[1])
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(parents=True, exist_ok=True)

CUT = "20230713"
ANCHOR252 = "20240801"
PRICE_MIN, AMT_MIN, AMT_WIN = 5.0, 1_000_000.0, 20
RATIO_LO, RATIO_HI = 0.5, 2.0
CLUSTER_DAYS = 30
OVERLAP_TD = 60
ROUTINE_YEARS = 3
DATA_START_YEAR = 2019


def ro(name):
    return sqlite3.connect(f"file:{(DBDIR / name).as_posix()}?mode=ro", uri=True)


def save(df, name, index=False):
    p = OUT / name
    df.to_csv(p, index=index, encoding="utf-8-sig", float_format="%.6g", lineterminator="\n")
    print(f"  -> {p.name} ({len(df)} rows)")


def qtiles(s, qs=(0.01, 0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99)):
    s = pd.Series(s).dropna()
    d = {"n": len(s)}
    for q in qs:
        d[f"p{int(q * 100):02d}"] = s.quantile(q) if len(s) else np.nan
    d["min"] = s.min() if len(s) else np.nan
    d["max"] = s.max() if len(s) else np.nan
    d["mean"] = s.mean() if len(s) else np.nan
    return d


# ───────────────────────── load
fc = ro("us_fundamentals.db")
tx = pd.read_sql_query(
    "SELECT rowid AS rid, quarter, accn, issuer_cik, symbol, owner_cik, is_officer, is_director, is_tenpct,"
    " trans_date, code, shares, price, shares_after, filed FROM insider_tx", fc)
done = pd.read_sql_query("SELECT quarter, rows, done_at FROM insider_files_done ORDER BY quarter", fc)
meta = dict(fc.execute("SELECT key, value FROM xbrl_meta").fetchall())
fc.close()

oc = ro("us_ohlcv.db")
px = pd.read_sql_query("SELECT symbol, date, close, volume FROM daily_ohlcv", oc)
oc.close()
print(f"insider_tx {len(tx):,} rows · daily_ohlcv {len(px):,} rows")

tx["filed_dt"] = pd.to_datetime(tx["filed"], errors="coerce")
tx["trans_dt"] = pd.to_datetime(tx["trans_date"], errors="coerce")   # 0023-.. 같은 값은 NaT
tx["filed_ymd"] = tx["filed"].str.replace("-", "", regex=False)
tx["trans_ymd"] = tx["trans_date"].str.replace("-", "", regex=False)
tx["filed_year"] = tx["filed"].str[:4]
tx["sym_blank"] = tx["symbol"].isna() | (tx["symbol"].str.strip() == "")
tx["amount"] = np.where((tx["price"] > 0) & (tx["shares"] > 0), tx["shares"] * tx["price"], np.nan)
tx["od"] = ((tx["is_officer"] == 1) | (tx["is_director"] == 1)).astype(int)
tx["lag"] = (tx["filed_dt"] - tx["trans_dt"]).dt.days
ohlc_syms = set(px["symbol"].unique())
tx["sym_in_ohlcv"] = tx["symbol"].isin(ohlc_syms)
tx["noflag"] = ((tx.is_officer + tx.is_director + tx.is_tenpct) == 0).astype(int)

# ───────────────────────── 1. 분기별
g = tx.groupby("quarter")
qt = pd.DataFrame({
    "rows": g.size(),
    "n_P": g["code"].apply(lambda s: (s == "P").sum()),
    "n_S": g["code"].apply(lambda s: (s == "S").sum()),
    "n_accn": g["accn"].nunique(),
    "filed_min": g["filed"].min(), "filed_max": g["filed"].max(),
    "pct_officer": g["is_officer"].mean() * 100, "pct_director": g["is_director"].mean() * 100,
    "pct_tenpct": g["is_tenpct"].mean() * 100,
    "pct_no_flag": g["noflag"].mean() * 100,
    "pct_symbol_blank": g["sym_blank"].mean() * 100,
    "pct_symbol_in_ohlcv": g["sym_in_ohlcv"].mean() * 100,
    "pct_price_null": g["price"].apply(lambda s: s.isna().mean() * 100),
    "pct_price_zero": g["price"].apply(lambda s: (s == 0).mean() * 100),
}).reset_index()
qt = qt.merge(done.rename(columns={"rows": "files_done_rows"}), on="quarter", how="outer")
qt["rows_match_files_done"] = (qt["rows"] == qt["files_done_rows"]).astype(int)
qend = pd.PeriodIndex(qt["quarter"].str.upper(), freq="Q").end_time.normalize()
qt["quarter_end"] = qend.strftime("%Y-%m-%d")
qt["done_minus_quarter_end_days"] = (pd.to_datetime(qt["done_at"]) - qend).dt.days
qt["done_minus_filed_max_days"] = (pd.to_datetime(qt["done_at"]) - pd.to_datetime(qt["filed_max"])).dt.days
qt["done_minus_filed_min_days"] = (pd.to_datetime(qt["done_at"]) - pd.to_datetime(qt["filed_min"])).dt.days
save(qt, "a01_quarter.csv")

# ───────────────────────── 2. code × 관계 플래그
rel = (tx.groupby(["code", "is_officer", "is_director", "is_tenpct"]).size().rename("rows").reset_index())
rel["pct_of_code"] = rel["rows"] / rel.groupby("code")["rows"].transform("sum") * 100
save(rel, "a01_code_rel.csv")

# ───────────────────────── 3. filed − trans_date 지연
rows = []
for label, d in [("ALL", tx)] + [(y, d) for y, d in tx.groupby("filed_year")] + \
                [("P_officer_or_director", tx[(tx.code == "P") & (tx.od == 1)]), ("P_all", tx[tx.code == "P"]),
                 ("S_all", tx[tx.code == "S"])]:
    lag = d["lag"]
    r = {"group": label, "rows": len(d), "trans_date_unparseable": int(d["trans_dt"].isna().sum()),
         "lag_median": lag.median(), "lag_p75": lag.quantile(0.75), "lag_p90": lag.quantile(0.9),
         "lag_p95": lag.quantile(0.95), "lag_p99": lag.quantile(0.99),
         "n_negative": int((lag < 0).sum()), "n_0to2": int(((lag >= 0) & (lag <= 2)).sum()),
         "n_3to4": int(((lag >= 3) & (lag <= 4)).sum()),
         "n_5to30": int(((lag >= 5) & (lag <= 30)).sum()), "n_31to365": int(((lag > 30) & (lag <= 365)).sum()),
         "n_over365": int((lag > 365).sum())}
    r["pct_0to4"] = (r["n_0to2"] + r["n_3to4"]) / max(len(d), 1) * 100
    r["pct_over30"] = (r["n_31to365"] + r["n_over365"]) / max(len(d), 1) * 100
    rows.append(r)
save(pd.DataFrame(rows), "a01_lag.csv")

# ───────────────────────── 4. 중복
key5 = ["accn", "owner_cik", "trans_date", "shares", "price"]
key6 = key5 + ["code"]
keyx = ["issuer_cik", "owner_cik", "trans_date", "code", "shares", "price"]
dup_rows = []
for nm, key, d in [("accn,owner,trans_date,shares,price", key5, tx),
                   ("accn,owner,trans_date,shares,price,code", key6, tx),
                   ("P only: accn,owner,trans_date,shares,price", key5, tx[tx.code == "P"]),
                   ("P officer/director: accn,owner,trans_date,shares,price", key5, tx[(tx.code == "P") & (tx.od == 1)])]:
    sz = d.groupby(key, dropna=False).size()
    dup_rows.append({"key": nm, "rows": len(d), "distinct_keys": len(sz), "extra_rows": int((sz - 1).sum()),
                     "keys_with_dup": int((sz > 1).sum()), "max_group": int(sz.max()),
                     "pct_extra_rows": (sz - 1).sum() / len(d) * 100})
# 다른 accn 에 같은 거래가 또 있는 경우(정정 공시 4/A 의심 — 양식 종류는 저장돼 있지 않다)
for nm, d in [("cross-accn ALL: issuer,owner,trans_date,code,shares,price", tx),
              ("cross-accn P officer/director", tx[(tx.code == "P") & (tx.od == 1)])]:
    gg = d.groupby(keyx, dropna=False)["accn"].nunique()
    n_keys = int((gg > 1).sum())
    m = d.merge(gg[gg > 1].rename("n_accn").reset_index(), on=keyx, how="inner")
    dup_rows.append({"key": nm, "rows": len(d), "distinct_keys": len(gg), "extra_rows": int((gg[gg > 1] - 1).sum()),
                     "keys_with_dup": n_keys, "max_group": int(gg.max()),
                     "pct_extra_rows": len(m) / len(d) * 100})
save(pd.DataFrame(dup_rows), "a01_dups.csv")
# 사건 집계용: 5개 키가 완전히 같은 행은 금액을 두 번 세지 않도록 표시(행은 지우지 않고 민감도로만 쓴다)
tx["dup5_extra"] = tx.duplicated(key5 + ["code"], keep="first").astype(int)

# ───────────────────────── 5. 거래일 목록 · 가드용 가격
cnt_all = px.groupby("date").size()
cnt_cut = cnt_all[cnt_all.index >= CUT]
cal = np.array(sorted(cnt_cut[cnt_cut >= 0.1 * cnt_cut.max()].index))
dropped_days = sorted(cnt_cut[cnt_cut < 0.1 * cnt_cut.max()].index)
print(f"거래일 {len(cal)}개 ({cal[0]}~{cal[-1]}) · 뺀 날 {len(dropped_days)}개 {dropped_days[:10]}")
calset = set(cal)
pg = px[px["date"].isin(calset)].sort_values(["symbol", "date"]).reset_index(drop=True)
pg["amt"] = pg["close"] * pg["volume"]
pg["amt20"] = pg.groupby("symbol")["amt"].rolling(AMT_WIN, min_periods=AMT_WIN).mean().reset_index(level=0, drop=True)
pg["n_hist"] = pg.groupby("symbol").cumcount() + 1

# ───────────────────────── 6. symbol 맞춤(공시일 기준 연도별)
def prev_td(ymd_series):
    """filed(YYYYMMDD) 보다 앞선 마지막 거래일. 없으면 None."""
    idx = np.searchsorted(cal, ymd_series.values, side="left") - 1
    return np.where(idx >= 0, cal[np.clip(idx, 0, len(cal) - 1)], None), idx


tx["prev_td"], _ = prev_td(tx["filed_ymd"])
pxkey = pd.MultiIndex.from_frame(px[["symbol", "date"]])
tx["has_px_trans_day"] = pd.MultiIndex.from_frame(tx[["symbol", "trans_ymd"]]).isin(pxkey)
pgkey = pd.MultiIndex.from_frame(pg[["symbol", "date"]])
tx["has_px_prev_td"] = pd.MultiIndex.from_frame(tx[["symbol", "prev_td"]].fillna("")).isin(pgkey)
sm = tx.groupby("filed_year").agg(
    rows=("rid", "size"), symbols=("symbol", "nunique"),
    pct_symbol_blank=("sym_blank", lambda s: s.mean() * 100),
    pct_symbol_in_ohlcv=("sym_in_ohlcv", lambda s: s.mean() * 100),
    pct_px_on_trans_day=("has_px_trans_day", lambda s: s.mean() * 100)).reset_index()
after = tx[tx.filed_ymd >= CUT]
sm2 = after.groupby("filed_year").agg(
    rows_filed_ge_cut=("rid", "size"),
    pct_px_on_prev_trading_day=("has_px_prev_td", lambda s: s.mean() * 100)).reset_index()
sm = sm.merge(sm2, on="filed_year", how="left")
tot = pd.DataFrame([{
    "filed_year": "ALL", "rows": len(tx), "symbols": tx.symbol.nunique(),
    "pct_symbol_blank": tx.sym_blank.mean() * 100, "pct_symbol_in_ohlcv": tx.sym_in_ohlcv.mean() * 100,
    "pct_px_on_trans_day": tx.has_px_trans_day.mean() * 100, "rows_filed_ge_cut": len(after),
    "pct_px_on_prev_trading_day": after.has_px_prev_td.mean() * 100}])
save(pd.concat([sm, tot], ignore_index=True), "a01_symbol_match.csv")

# 한 symbol 에 issuer_cik 여러 개 / 한 issuer_cik 에 symbol 여러 개
s_multi = tx.groupby("symbol")["issuer_cik"].nunique()
c_multi = tx.groupby("issuer_cik")["symbol"].nunique()
unmatched = (tx[~tx.sym_in_ohlcv].groupby("symbol").size().sort_values(ascending=False).head(40)
             .rename("rows").reset_index())
save(unmatched, "a01_symbol_unmatched_top.csv")

# ───────────────────────── 7. price 0/NULL/종가 대비 비정상
m = tx.merge(px[["symbol", "date", "close"]].rename(columns={"date": "trans_ymd", "close": "close_td"}),
             on=["symbol", "trans_ymd"], how="left")
m["ratio"] = np.where((m["price"] > 0) & (m["close_td"] > 0), m["price"] / m["close_td"], np.nan)
m["off"] = ((m["ratio"] < RATIO_LO) | (m["ratio"] > RATIO_HI)).astype(int)
m["off_tight"] = ((m["ratio"] < 0.8) | (m["ratio"] > 1.25)).astype(int)
m["trans_year"] = m["trans_date"].str[:4]
# 벗어난 행 중 '정수 배수 꼴'(1/비율 또는 비율이 2 이상 정수의 ±8% 안) — 분할·병합 반영 종가나 ADR 비율(1 ADR = N주)일 때 나오는 모양
_k = np.where(m["ratio"] < 1, 1 / m["ratio"], m["ratio"])
m["int_like"] = ((m["off"] == 1) & (np.abs(_k - np.round(_k)) / _k <= 0.08) & (np.round(_k) >= 2)).astype(int)


def price_block(label, d):
    has = d["ratio"].notna()
    return {"group": label, "rows": len(d), "price_null": int(d.price.isna().sum()), "price_zero": int((d.price == 0).sum()),
            "price_negative": int((d.price < 0).sum()), "shares_le0": int((d.shares <= 0).sum()),
            "pct_price_null_or_zero": (d.price.isna() | (d.price == 0)).mean() * 100,
            "rows_with_close": int(has.sum()), "pct_with_close": has.mean() * 100,
            "n_off_0.5_2": int(d.loc[has, "off"].sum()),
            "pct_off_0.5_2": d.loc[has, "off"].mean() * 100 if has.any() else np.nan,
            "n_below_0.5": int((d.ratio < RATIO_LO).sum()), "n_above_2": int((d.ratio > RATIO_HI).sum()),
            "pct_off_0.8_1.25": d.loc[has, "off_tight"].mean() * 100 if has.any() else np.nan,
            "n_off_integer_multiple_like": int(d["int_like"].sum()),
            "ratio_median": d["ratio"].median()}


pr = [price_block("ALL", m), price_block("P", m[m.code == "P"]), price_block("S", m[m.code == "S"]),
      price_block("P officer/director", m[(m.code == "P") & (m.od == 1)]),
      price_block("P tenpct only", m[(m.code == "P") & (m.od == 0) & (m.is_tenpct == 1)]),
      price_block("P no flag", m[(m.code == "P") & (m.od == 0) & (m.is_tenpct == 0)]),
      price_block("P trans>=CUT", m[(m.code == "P") & (m.trans_ymd >= CUT)]),
      price_block("P officer/director trans>=CUT", m[(m.code == "P") & (m.od == 1) & (m.trans_ymd >= CUT)]),
      price_block("S trans>=CUT", m[(m.code == "S") & (m.trans_ymd >= CUT)])]
for y, d in m[(m.trans_year >= "2021") & (m.trans_year <= "2026")].groupby("trans_year"):
    for c in ("P", "S"):
        pr.append(price_block(f"{c} trans_year={y}", d[d.code == c]))
save(pd.DataFrame(pr), "a01_price_check.csv")
tx = tx.merge(m[["rid", "ratio", "off", "int_like"]], on="rid", how="left")

# ───────────────────────── 8. 게시 지연(이 DB 에서 며칠 뒤에 쓸 수 있었나)
tx = tx.merge(done[["quarter", "done_at"]], on="quarter", how="left")
tx["avail_lag"] = (pd.to_datetime(tx["done_at"]) - tx["filed_dt"]).dt.days
pl = tx.groupby("quarter").agg(rows=("rid", "size"), filed_min=("filed", "min"), filed_max=("filed", "max"),
                               done_at=("done_at", "first"), avail_lag_min=("avail_lag", "min"),
                               avail_lag_median=("avail_lag", "median"), avail_lag_max=("avail_lag", "max")).reset_index()
pl["note"] = np.where(pl["done_at"] < "2026-09-15", "backfill(2026-09) — not the SEC posting date",
                      np.where(pl["quarter"] == "2026q2", "delayed by URL path change (v24), loaded 2026-11-28",
                               "first-time load"))
save(pl, "a01_publish_lag.csv")

# ───────────────────────── 9. 거래 금액 분포
am = []
for label, d in [("P all", tx[tx.code == "P"]), ("S all", tx[tx.code == "S"]),
                 ("P officer/director", tx[(tx.code == "P") & (tx.od == 1)]),
                 ("P officer", tx[(tx.code == "P") & (tx.is_officer == 1)]),
                 ("P director only", tx[(tx.code == "P") & (tx.is_officer == 0) & (tx.is_director == 1)]),
                 ("P tenpct, not officer/director", tx[(tx.code == "P") & (tx.od == 0) & (tx.is_tenpct == 1)]),
                 ("P officer/director filed>=CUT", tx[(tx.code == "P") & (tx.od == 1) & (tx.filed_ymd >= CUT)]),
                 ("S officer/director", tx[(tx.code == "S") & (tx.od == 1)])]:
    r = {"group": label, "rows": len(d), "amount_missing": int(d.amount.isna().sum())}
    r.update(qtiles(d.amount))
    a = d.amount.dropna()
    for th in (1_000, 10_000, 100_000, 500_000, 1_000_000, 10_000_000):
        r[f"pct_ge_{th}"] = (a >= th).mean() * 100 if len(a) else np.nan
    am.append(r)
save(pd.DataFrame(am), "a01_amount_dist.csv")

# ───────────────────────── 10. 사건: 임원·이사 P 를 (symbol, filed) 로
P = tx[(tx.code == "P")].copy()
P["ty"] = pd.to_numeric(P["trans_date"].str[:4], errors="coerce")
P["tm"] = pd.to_numeric(P["trans_date"].str[5:7], errors="coerce")
ok_year = P["ty"].between(DATA_START_YEAR - 1, 2026)
# 정례 매수자 판정 재료: (issuer, owner, 연, 월) · (issuer, owner, 연)
ym = set(map(tuple, P.loc[ok_year, ["issuer_cik", "owner_cik", "ty", "tm"]].dropna().astype(int).values))
yy = set(map(tuple, P.loc[ok_year, ["issuer_cik", "owner_cik", "ty"]].dropna().astype(int).values))

PO = P[P.od == 1].copy()
arr = PO[["issuer_cik", "owner_cik", "ty", "tm"]].values
routine, cmp_ok, data_ok = [], [], []
for ic, ow, y, mth in arr:
    if any(pd.isna(v) for v in (ic, ow, y, mth)) or not (DATA_START_YEAR - 1 <= y <= 2026):
        routine.append(0); cmp_ok.append(0); data_ok.append(0); continue
    ic, ow, y, mth = int(ic), int(ow), int(y), int(mth)
    data_ok.append(1 if y - ROUTINE_YEARS >= DATA_START_YEAR else 0)
    routine.append(1 if all((ic, ow, y - k, mth) in ym for k in range(1, ROUTINE_YEARS + 1)) else 0)
    cmp_ok.append(1 if all((ic, ow, y - k) in yy for k in range(1, ROUTINE_YEARS + 1)) else 0)
PO["routine"], PO["cmp_ok"], PO["data_ok"] = routine, cmp_ok, data_ok
PO["bad_price"] = (PO.price.isna() | (PO.price <= 0)).astype(int)
PO["off"] = PO["off"].fillna(0).astype(int)
PO["has_ratio"] = PO["ratio"].notna().astype(int)
PO["price_pos"] = PO["price"].where(PO["price"] > 0)
PO["ratio_lo"] = (PO["ratio"] < RATIO_LO).astype(int)
PO["amount_nodup"] = np.where(PO.dup5_extra == 1, np.nan, PO.amount)

# 정례 매수자: 행 기준 연도별
rt = PO[PO.ty.between(2019, 2026)].groupby("ty").agg(
    rows=("rid", "size"), owners=("owner_cik", "nunique"),
    pct_data_judgeable=("data_ok", lambda s: s.mean() * 100),
    n_routine=("routine", "sum"), pct_routine=("routine", lambda s: s.mean() * 100),
    n_cmp_classifiable=("cmp_ok", "sum"), pct_cmp_classifiable=("cmp_ok", lambda s: s.mean() * 100)).reset_index()
rt["ty"] = rt["ty"].astype(int)
rt = rt.rename(columns={"ty": "trans_year"})
save(rt, "a01_routine_rows_by_year.csv")

ev = PO[~PO.sym_blank].groupby(["symbol", "filed"]).agg(
    filed_ymd=("filed_ymd", "first"), n_rows=("rid", "size"), n_buyers_day=("owner_cik", "nunique"),
    n_accn=("accn", "nunique"), n_issuer=("issuer_cik", "nunique"),
    amount=("amount", lambda s: s.sum(min_count=1)), amount_nodup=("amount_nodup", lambda s: s.sum(min_count=1)),
    n_bad_price=("bad_price", "sum"), n_off=("off", "sum"), n_ratio=("has_ratio", "sum"),
    n_ratio_lo=("ratio_lo", "sum"), price_med=("price_pos", "median"),
    all_routine=("routine", "min"), any_routine=("routine", "max"),
    any_cmp_ok=("cmp_ok", "max"), all_cmp_ok=("cmp_ok", "min"), data_ok=("data_ok", "min"),
    any_officer=("is_officer", "max"), any_tenpct=("is_tenpct", "max"),
    max_lag=("lag", "max"), min_lag=("lag", "min")).reset_index()
ev["amount"] = ev["amount"].fillna(0.0)
ev["amount_nodup"] = ev["amount_nodup"].fillna(0.0)
ev["filed_dt"] = pd.to_datetime(ev["filed"])
n_blank_po = int(PO.sym_blank.sum())

# 30일 안의 서로 다른 매수자 수 (같은 symbol, filed 가 [F-30일, F])
PO_s = PO[~PO.sym_blank][["symbol", "filed_dt", "owner_cik"]].drop_duplicates().sort_values(["symbol", "filed_dt"])
grp = {s: (d["filed_dt"].values, d["owner_cik"].values) for s, d in PO_s.groupby("symbol")}
nb = []
for s, f in zip(ev["symbol"].values, ev["filed_dt"].values):
    fd, ow = grp[s]
    lo = np.searchsorted(fd, f - np.timedelta64(CLUSTER_DAYS, "D"), side="left")
    hi = np.searchsorted(fd, f, side="right")
    nb.append(len(set(ow[lo:hi])))
ev["n_buyers_30d"] = nb

# 가드
ev["prev_td"], pidx = prev_td(ev["filed_ymd"])
ev = ev.merge(pg[["symbol", "date", "close", "amt20", "n_hist"]].rename(
    columns={"date": "prev_td", "close": "g_close", "amt20": "g_amt20", "n_hist": "g_nhist"}),
    on=["symbol", "prev_td"], how="left")
ev["in_ohlcv"] = ev["symbol"].isin(ohlc_syms)
ev["after_cut"] = ev["filed_ymd"] >= CUT
ev["g_reason"] = np.select(
    [~ev.after_cut, ~ev.in_ohlcv, ev.prev_td.isna(), ev.g_close.isna(), ev.g_amt20.isna(),
     ev.g_close < PRICE_MIN, ev.g_amt20 < AMT_MIN],
    ["before_cut", "symbol_not_in_ohlcv", "no_prev_trading_day", "no_price_row_prev_day", "lt20_days_history",
     "close_lt_5", "amt20_lt_1M"], default="pass")
ev["guard"] = (ev.g_reason == "pass").astype(int)
ev["year"] = ev["filed"].str[:4]
ev["ti"] = np.searchsorted(cal, ev["filed_ymd"].values, side="left")

# 60거래일 겹침(가드 통과 사건끼리)
ev = ev.sort_values(["symbol", "filed"]).reset_index(drop=True)
gp = ev[ev.guard == 1].copy()
gp["prev_ti"] = gp.groupby("symbol")["ti"].shift(1)
gp["next_ti"] = gp.groupby("symbol")["ti"].shift(-1)
gp["ov_prev"] = ((gp.ti - gp.prev_ti) <= OVERLAP_TD).astype(int)
gp["ov_any"] = (((gp.ti - gp.prev_ti) <= OVERLAP_TD) | ((gp.next_ti - gp.ti) <= OVERLAP_TD)).astype(int)
gp["ov_prev_20"] = ((gp.ti - gp.prev_ti) <= 20).astype(int)
gp["ov_prev_5"] = ((gp.ti - gp.prev_ti) <= 5).astype(int)
ev = ev.merge(gp[["symbol", "filed", "ov_prev", "ov_any", "ov_prev_20", "ov_prev_5"]], on=["symbol", "filed"], how="left")

# 가드 탈락 사유(공시 연도별)
gr = ev.groupby(["year", "g_reason"]).size().unstack(fill_value=0).reset_index()
save(gr, "a01_events_guard_reason.csv")


def ev_block(label, d, with_overlap=True):
    n = len(d)
    r = {"group": label, "events": n, "symbols": d.symbol.nunique(), "rows": int(d.n_rows.sum())}
    if n == 0:
        return r
    r.update({
        "buyers30_ge2": int((d.n_buyers_30d >= 2).sum()), "buyers30_ge3": int((d.n_buyers_30d >= 3).sum()),
        "buyers_sameday_ge2": int((d.n_buyers_day >= 2).sum()),
        "amt_ge_100k": int((d.amount >= 100_000).sum()), "amt_ge_500k": int((d.amount >= 500_000).sum()),
        "amt_ge_100k_nodup": int((d.amount_nodup >= 100_000).sum()),
        "amt_zero_or_missing": int((d.amount <= 0).sum()),
        "amt_median": d.loc[d.amount > 0, "amount"].median(),
        "buyers30_ge2_and_amt_ge_100k": int(((d.n_buyers_30d >= 2) & (d.amount >= 100_000)).sum()),
        "buyers30_ge3_and_amt_ge_500k": int(((d.n_buyers_30d >= 3) & (d.amount >= 500_000)).sum()),
        "data_judgeable": int(d.data_ok.sum()),
        "all_routine": int(d.all_routine.sum()), "any_routine": int(d.any_routine.sum()),
        "cmp_classifiable_any_buyer": int(d.any_cmp_ok.sum()),
        "cmp_unclassifiable": int((d.any_cmp_ok == 0).sum()),
        "pct_cmp_unclassifiable": (d.any_cmp_ok == 0).mean() * 100,
        "nonroutine_any_buyer": int((d.all_routine == 0).sum()),
        "any_officer": int(d.any_officer.sum()), "director_only": int((d.any_officer == 0).sum()),
        "any_tenpct": int(d.any_tenpct.sum()),
        "any_bad_price_row": int((d.n_bad_price > 0).sum()),
        "any_off_price_row": int((d.n_off > 0).sum()), "all_rows_off_price": int(((d.n_off == d.n_rows)).sum()),
        "events_with_close_on_trans_day": int((d.n_ratio > 0).sum()),
        "late_filing_gt4d": int((d.max_lag > 4).sum()), "late_filing_gt30d": int((d.max_lag > 30).sum()),
        "multi_issuer_cik": int((d.n_issuer > 1).sum()),
    })
    r.update({
        # 신고 단가(당시 명목가)가 $5 미만인데 가드(분할 반영 종가 >= $5)를 통과한 사건 — 병합 뒤 종가로 통과했거나 ADR 의 원주 단가
        "trade_price_median_lt5": int((d.price_med < PRICE_MIN).sum()),
        "trade_price_lt5_and_below_half_close": int(((d.price_med < PRICE_MIN) & (d.n_ratio_lo > 0)).sum()),
        "any_row_below_half_close": int((d.n_ratio_lo > 0).sum()),
    })
    if with_overlap and "ov_prev" in d and d.ov_prev.notna().any():
        r.update({"overlap60_prev": int(d.ov_prev.sum()), "pct_overlap60_prev": d.ov_prev.mean() * 100,
                  "pct_overlap60_any": d.ov_any.mean() * 100, "pct_overlap20_prev": d.ov_prev_20.mean() * 100,
                  "pct_overlap5_prev": d.ov_prev_5.mean() * 100})
    return r


blocks = []
for y, d in ev.groupby("year"):
    blocks.append(ev_block(f"all events (no guard) {y}", d, False))
blocks.append(ev_block("all events (no guard) 2019~2026", ev, False))
G = ev[ev.guard == 1]
for y, d in G.groupby("year"):
    blocks.append(ev_block(f"guard pass {y}", d))
blocks.append(ev_block(f"guard pass filed>={CUT}", G))
blocks.append(ev_block(f"guard pass filed>={ANCHOR252}", G[G.filed_ymd >= ANCHOR252]))
blocks.append(ev_block(f"guard pass filed>={ANCHOR252} · non-routine only", G[(G.filed_ymd >= ANCHOR252) & (G.all_routine == 0)]))
blocks.append(ev_block(f"guard pass filed>={ANCHOR252} · no off/bad price row",
                       G[(G.filed_ymd >= ANCHOR252) & (G.n_off == 0) & (G.n_bad_price == 0)]))
blocks.append(ev_block(f"guard pass filed>={ANCHOR252} · filing lag<=4d",
                       G[(G.filed_ymd >= ANCHOR252) & (G.max_lag <= 4) & (G.min_lag >= 0)]))
save(pd.DataFrame(blocks), "a01_events.csv")

# 월별 사건 수(가드 통과)
G = G.assign(month=G["filed"].str[:7])
months = pd.period_range(G["month"].min(), G["month"].max(), freq="M").strftime("%Y-%m")
mt = pd.DataFrame({"month": months})
defs = {"events": G, "buyers30_ge2": G[G.n_buyers_30d >= 2], "buyers30_ge3": G[G.n_buyers_30d >= 3],
        "amt_ge_100k": G[G.amount >= 100_000], "amt_ge_500k": G[G.amount >= 500_000],
        "nonroutine": G[G.all_routine == 0], "first_in_60td": G[G.ov_prev == 0]}
for k, d in defs.items():
    mt[k] = mt["month"].map(d.groupby("month").size()).fillna(0).astype(int)
mt["symbols"] = mt["month"].map(G.groupby("month")["symbol"].nunique()).fillna(0).astype(int)
# 가드가 처음 가능한 날(CUT 뒤 20번째 거래일)이 든 달은 부분월
first_guard_day = cal[AMT_WIN - 1]
mt["partial_month"] = (mt["month"] <= f"{first_guard_day[:4]}-{first_guard_day[4:6]}").astype(int)
save(mt, "a01_events_month.csv")

ms = []
for label, d in [(f"full months >= {first_guard_day[:6]}+1", mt[mt.partial_month == 0]),
                 ("months >= 2024-08", mt[mt.month >= "2024-08"])]:
    for k in list(defs) + ["symbols"]:
        ms.append({"period": label, "series": k, "n_months": len(d), "min": int(d[k].min()),
                   "median": float(d[k].median()), "max": int(d[k].max()), "sum": int(d[k].sum()),
                   "min_month": d.loc[d[k].idxmin(), "month"], "max_month": d.loc[d[k].idxmax(), "month"]})
save(pd.DataFrame(ms), "a01_events_month_stats.csv")

# 사건 금액·매수자 수 분포(가드 통과, >= ANCHOR252)
G2 = G[G.filed_ymd >= ANCHOR252]
dist = []
for label, d in [(f"guard pass filed>={CUT}", G), (f"guard pass filed>={ANCHOR252}", G2)]:
    r = {"group": label, "var": "amount(>0)"}; r.update(qtiles(d.loc[d.amount > 0, "amount"])); dist.append(r)
    r = {"group": label, "var": "n_buyers_30d"}; r.update(qtiles(d.n_buyers_30d)); dist.append(r)
    r = {"group": label, "var": "events_per_symbol"}; r.update(qtiles(d.groupby("symbol").size())); dist.append(r)
    r = {"group": label, "var": "max filed-trans lag (days)"}; r.update(qtiles(d.max_lag)); dist.append(r)
save(pd.DataFrame(dist), "a01_events_dist.csv")

# 종가 대비 벗어난 P 행(가드 통과 사건에 든 임원·이사 P 행, trans>=CUT)
POg = PO.merge(G[["symbol", "filed"]], on=["symbol", "filed"], how="inner")
offp = []
for label, d in [("rows in guard-pass events", POg), (f"rows in guard-pass events filed>={ANCHOR252}", POg[POg.filed_ymd >= ANCHOR252]),
                 ("rows in guard-pass events filed>=20260101", POg[POg.filed_ymd >= "20260101"])]:
    has = d.has_ratio == 1
    offp.append({"group": label, "rows": len(d), "rows_with_close": int(has.sum()),
                 "price_null_or_le0": int(d.bad_price.sum()),
                 "n_off_0.5_2": int(d.loc[has, "off"].sum()), "pct_off_0.5_2": d.loc[has, "off"].mean() * 100,
                 "n_below_0.5": int((d.ratio < RATIO_LO).sum()), "n_above_2": int((d.ratio > RATIO_HI).sum()),
                 "n_off_integer_multiple_like": int(d["int_like"].fillna(0).sum()),
                 "amount_share_off_pct": d.loc[d.off == 1, "amount"].sum() / d["amount"].sum() * 100})
save(pd.DataFrame(offp), "a01_events_offprice.csv")

# ───────────────────────── 11. 요약
lag = tx["lag"]
summ = [
    ("insider_tx rows", len(tx)), ("distinct accn", tx.accn.nunique()), ("quarters", tx.quarter.nunique()),
    ("code P rows", int((tx.code == "P").sum())), ("code S rows", int((tx.code == "S").sum())),
    ("filed min", tx.filed.min()), ("filed max", tx.filed.max()),
    ("insider_last_probe(meta)", meta.get("insider_last_probe")),
    ("ohlcv max date", px.date.max()),
    ("days from filed max to ohlcv max date", (pd.to_datetime(px.date.max()) - pd.to_datetime(tx.filed.max())).days),
    ("pct officer", tx.is_officer.mean() * 100), ("pct director", tx.is_director.mean() * 100),
    ("pct tenpct", tx.is_tenpct.mean() * 100),
    ("pct no flag", ((tx.is_officer + tx.is_director + tx.is_tenpct) == 0).mean() * 100),
    ("P rows officer or director", int(((tx.code == "P") & (tx.od == 1)).sum())),
    ("pct of P rows officer or director", tx.loc[tx.code == "P", "od"].mean() * 100),
    ("lag median", lag.median()), ("lag p90", lag.quantile(0.9)), ("lag negative rows", int((lag < 0).sum())),
    ("lag > 365 rows", int((lag > 365).sum())), ("trans_date unparseable rows", int(tx.trans_dt.isna().sum())),
    ("trans_date year outside 2018~2026 rows", int((~tx.trans_date.str[:4].between("2018", "2026")).sum())),
    ("symbol blank rows", int(tx.sym_blank.sum())), ("pct rows symbol in ohlcv", tx.sym_in_ohlcv.mean() * 100),
    ("distinct symbols", tx.symbol.nunique()), ("distinct symbols in ohlcv", int(tx.loc[tx.sym_in_ohlcv, "symbol"].nunique())),
    ("symbols with >1 issuer_cik", int((s_multi > 1).sum())), ("issuer_cik with >1 symbol", int((c_multi > 1).sum())),
    ("owner_cik null rows", int(tx.owner_cik.isna().sum())),
    ("price null rows", int(tx.price.isna().sum())), ("price zero rows", int((tx.price == 0).sum())),
    ("shares <= 0 rows", int((tx.shares <= 0).sum())),
    ("trading days in calendar", len(cal)), ("calendar first", cal[0]), ("calendar last", cal[-1]),
    ("calendar days dropped (<10% rows)", len(dropped_days)), ("first guard-eligible day", first_guard_day),
    ("officer/director P rows with blank symbol", n_blank_po),
    ("events all (2019~)", len(ev)), ("events filed>=CUT", int(ev.after_cut.sum())),
    ("events guard pass filed>=CUT", int(ev.guard.sum())),
    (f"events guard pass filed>={ANCHOR252}", int(((ev.guard == 1) & (ev.filed_ymd >= ANCHOR252)).sum())),
]
save(pd.DataFrame(summ, columns=["name", "value"]), "a01_summary.csv")
print("done")
