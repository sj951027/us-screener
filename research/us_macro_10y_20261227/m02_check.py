# -*- coding: utf-8 -*-
"""m02_check.py — 매크로 DB 점검 표를 research/out_macro_10y/ 에 쓴다(DB 는 읽기 전용).

거래일 기준: us_calendar.is_scheduled_session(정기 휴장) − 임시 휴장(AD_HOC). 단 us_calendar 는 해마다 같은 규칙이라
  마틴 루서 킹의 날(뉴욕증권거래소는 1998년부터 휴장)이 1990~1997년에도 휴장으로 나온다 → 그 8일은 거래일로 되돌린다.
FRED 금리(DGS*·DTB3·T10Y3M·BAA10Y·DTWEXBGS)는 채권 시장·연준 달력이라 콜럼버스 데이·재향군인의 날이 빈다 — 결손과 따로 센다.
"""
import sqlite3, sys
import datetime as dt
from pathlib import Path
import numpy as np, pandas as pd
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import us_calendar as UC  # noqa: E402
DB, OUT = HERE.parent / "us_macro_10y.db", HERE.parent / "out_macro_10y"
AD_HOC = {"19940427": "닉슨 장례", "20010911": "9·11", "20010912": "9·11", "20010913": "9·11", "20010914": "9·11", "20040611": "레이건 장례",
          "20070102": "포드 장례", "20121029": "허리케인 샌디", "20121030": "허리케인 샌디", "20181205": "부시 장례", "20250109": "카터 장례"}
BOND_CAL = {"^TNX", "^IRX", "^FVX", "DX-Y.NYB"}      # FRED 전체와 이 야후 계열은 채권·연준 달력을 따른다


def sessions(lo="19900101", hi="20261224"):
    out, d, e = [], dt.date(int(lo[:4]), int(lo[4:6]), int(lo[6:])), dt.date(int(hi[:4]), int(hi[4:6]), int(hi[6:]))
    while d <= e:
        k = d.strftime("%Y%m%d")
        mlk = d.year < 1998 and d == UC._nth_weekday(d.year, 1, 0, 3)
        if (UC.is_scheduled_session(k) or mlk) and k not in AD_HOC:
            out.append(k)
        d += dt.timedelta(days=1)
    return out


def bond_holiday(k):
    d = dt.date(int(k[:4]), int(k[4:6]), int(k[6:]))
    vet = UC._observed(dt.date(d.year, 11, 11))
    mlk = d.year < 1998 and d == UC._nth_weekday(d.year, 1, 0, 3)            # 뉴욕증권거래소는 1998년부터 휴장, 채권은 그 전부터
    return mlk or d == UC._nth_weekday(d.year, 10, 0, 2) or d in (vet, dt.date(d.year, 11, 11))


def main():
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    P = pd.read_sql("SELECT * FROM price_daily", con)
    A = pd.read_sql("SELECT * FROM action", con)
    M = pd.read_sql("SELECT * FROM series_meta", con).set_index(["source", "symbol"])
    S = sessions(); Sset = set(S)
    g = {k: v.sort_values("date").set_index("date") for k, v in P.groupby(["source", "symbol"])}
    # 1) 계열별 점검
    rows, miss_rows, extra_rows, jump_rows = [], [], [], []
    for (src, s), d in g.items():
        lo, hi = d.index[0], d.index[-1]
        exp = [k for k in S if lo <= k <= hi]
        miss = [k for k in exp if k not in d.index]
        bh = [k for k in miss if (src == "FRED" or s in BOND_CAL) and bond_holiday(k)]
        real = [k for k in miss if k not in bh]
        extra = [k for k in d.index if k not in Sset]
        miss_rows += [(src, s, k, "채권 휴장" if k in bh else "결손") for k in miss]
        extra_rows += [(src, s, k, dt.datetime.strptime(k, "%Y%m%d").strftime("%a"), AD_HOC.get(k, "정기 휴장·주말"), d.at[k, "close"]) for k in extra]
        c = d["close"]; r = c.pct_change()
        same = (c == c.shift()).astype(int); run = same.groupby((same == 0).cumsum()).cumsum().max()
        ohlc = d[["open", "high", "low"]].notna().all(axis=1)
        eps = 1e-4 * c.abs() + 1e-6
        badhl = int((ohlc & ((d.high + eps < d[["open", "close"]].max(axis=1)) | (d.low - eps > d[["open", "close"]].min(axis=1)))).sum())
        # 하루 튀었다 되돌아온 봉(오류 의심): 앞뒤 날은 비슷한데 그날만 벗어남
        lr = np.log(c.where(c > 0)); dev = lr - (lr.shift() + lr.shift(-1)) / 2
        sd = lr.diff().rolling(63, min_periods=20).std().shift(2)
        spike = d.index[(dev.abs() > 6 * sd) & (dev.abs() > 0.05)]
        jump_rows += [(src, s, k, "하루 튐", round(float(dev[k]), 4)) for k in spike]
        rows.append(dict(source=src, symbol=s, grp=M.loc[(src, s), "grp"], first=lo, last=hi, rows=len(d), expected=len(exp), missing=len(real),
                         bond_holiday=len(bh), extra=len(extra), raw_dups=int(M.loc[(src, s), "raw_dups"]), raw_null=int(M.loc[(src, s), "raw_null_close"]),
                         nonpos=int((c <= 0).sum()), hl_bad=badhl, same_close_run=int(run), spikes=len(spike),
                         max_up=round(float(r.max()) * 100, 1), max_dn=round(float(r.min()) * 100, 1)))
    R = pd.DataFrame(rows); R.to_csv(OUT / "01_series_check.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(miss_rows, columns="source symbol date why".split()).to_csv(OUT / "02_missing_days.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(extra_rows, columns="source symbol date dow why close".split()).to_csv(OUT / "03_nonsession_bars.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(jump_rows, columns="source symbol date kind logdev".split()).to_csv(OUT / "04_spikes.csv", index=False, encoding="utf-8-sig")
    # 2) 분할과 조정종가 재구성
    rows, srows = [], []
    for (src, s), d in g.items():
        if src != "YAHOO" or s.startswith("^") or s == "DX-Y.NYB":
            continue
        a = A[A.symbol == s]
        dv = a[a.kind.isin(["div", "capgain"])].groupby("date").value.sum().reindex(d.index).fillna(0)
        f = 1 - dv / d.close.shift()
        cum = f[::-1].cumprod()[::-1].shift(-1).fillna(1)
        err = (d.close * cum / d.adj_close - 1).abs()
        ret_err = ((d.close + dv) / d.close.shift() - 1 - d.adj_close.pct_change()).abs()
        rows.append(dict(symbol=s, n_div=int((a.kind == "div").sum()), n_capgain=int((a.kind == "capgain").sum()), n_split=int((a.kind == "split").sum()),
                         adj_level_maxerr_pct=round(err.max() * 100, 3), adj_ret_maxerr_bp=round(ret_err.max() * 1e4, 2), adj_ret_maxerr_date=ret_err.idxmax(),
                         days_ret_err_gt5bp=int((ret_err > 5e-4).sum())))
        for _, x in a[a.kind == "split"].iterrows():
            i = d.index.get_loc(x.date) if x.date in d.index else None
            r1 = d.close.iloc[i] / d.close.iloc[i - 1] - 1 if i else np.nan
            srows.append((s, x.date, x.value, round(r1 * 100, 2), "반영됨" if abs(r1) < 0.25 else "단차 확인 필요"))
    pd.DataFrame(rows).to_csv(OUT / "05_adjclose_check.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(srows, columns="symbol date ratio close_ret_pct verdict".split()).to_csv(OUT / "06_splits.csv", index=False, encoding="utf-8-sig")
    # 3) 출처 교차 대조
    Y, C, F = "YAHOO", "CBOE", "FRED"
    pairs = [((Y, "^VIX"), (C, "VIX"), .05), ((Y, "^VIX"), (F, "VIXCLS"), .05), ((C, "VIX"), (F, "VIXCLS"), .05), ((Y, "^VIX3M"), (C, "VIX3M"), .05),
             ((Y, "^VIX3M"), (F, "VXVCLS"), .05), ((C, "VIX3M"), (F, "VXVCLS"), .05), ((Y, "^VIX9D"), (C, "VIX9D"), .05), ((Y, "^TNX"), (F, "DGS10"), .10),
             ((Y, "^FVX"), (F, "DGS5"), .10), ((Y, "^IRX"), (F, "DTB3"), .10), ((Y, "^GSPC"), (F, "SP500"), .05)]
    rows, big = [], []
    for a, b, tol in pairs:
        j = pd.concat([g[a].close, g[b].close], axis=1, join="inner").dropna(); j.columns = ["a", "b"]; e = j.a - j.b
        rows.append(dict(a=":".join(a), b=":".join(b), days=len(j), first=j.index[0], mean_diff=round(e.mean(), 4), mean_abs=round(e.abs().mean(), 4),
                         max_abs=round(e.abs().max(), 3), max_date=e.abs().idxmax(), tol=tol, days_gt_tol=int((e.abs() > tol).sum()),
                         corr_level=round(j.a.corr(j.b), 6), corr_diff=round(j.a.diff().corr(j.b.diff()), 4)))
        big += [(":".join(a), ":".join(b), k, x.a, x.b, round(x.a - x.b, 4)) for k, x in j[e.abs() > tol].iterrows()]
    X = pd.DataFrame(rows); X.to_csv(OUT / "07_cross_source.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(big, columns="a b date va vb diff".split()).to_csv(OUT / "08_cross_source_diffs.csv", index=False, encoding="utf-8-sig")
    # 4) SPY 가격수익 vs S&P500 지수, 달력 자체 확인
    e = (g[(Y, "SPY")].close.pct_change() - g[(Y, "^GSPC")].close.pct_change()).dropna()
    gs = set(g[(Y, "^GSPC")].index)
    pd.set_option("display.width", 250, "display.max_columns", 40, "display.max_rows", 99)
    print(R.drop(columns=["grp"]).to_string()); print(X.to_string())
    print(pd.read_csv(OUT / "05_adjclose_check.csv").to_string()); print(pd.read_csv(OUT / "06_splits.csv").to_string())
    print("SPY−GSPC 일수익 차: 평균절대 %.2fbp, 최대 %.1fbp (%s), 상관 %.5f" % (e.abs().mean() * 1e4, e.abs().max() * 1e4, e.abs().idxmax(),
          g[(Y, "SPY")].close.pct_change().corr(g[(Y, "^GSPC")].close.pct_change())))
    print("달력 거래일인데 GSPC 봉 없음:", [k for k in S if k not in gs], "| GSPC 봉이 있는데 달력 휴장:", sorted(gs - Sset))


if __name__ == "__main__":
    main()
