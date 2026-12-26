# -*- coding: utf-8 -*-
"""
us_anchor_coverage_20261226.py — 이슈 #18: 앵커별 '252거래일 전 가격 보유율' 재실측 (읽기 전용)
=============================================================================================
시세 백필은 2023-07-13 부터였고, 그보다 앞선 이력은 배당·분할 등으로 전체 재수집된 종목에만 있다.
이 스크립트는 수익률을 보지 않는다 — 날짜별 자료 유무만 센다.

날짜 목록: us_wide_scan_20261128.py 와 같은 규칙(adj_close 행수가 최대의 10% 이상인 날).
모집단 두 가지:
  A (이슈 #18 표와 같은 정의)  종가 ≥ $5 이고 당일 거래대금(종가 × 거래량) ≥ $1M
  B (넓은 스캔의 실제 가드)     종가 ≥ $5 · 20일 평균 거래대금 ≥ $1M · 63일 중 60일 이상 가격 · 무변동 제외
'배당 재수집' = event_checked 에 kind='div' 기록이 있는 종목.  '앞선 이력' = 2023-07-13 이전 행이 하나라도 있는 종목.

    python research/us_anchor_coverage_20261226.py --data-dir <정본 tar 를 푼 폴더>
"""
import argparse
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
BACKFILL0 = "20230713"
LO, HI = "20231101", "20250131"
ISSUE_DATES = ["20231107", "20240102", "20240402", "20240701", "20240801", "20250102"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    con = sqlite3.connect(f"file:{(Path(a.data_dir) / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
    cnt = pd.read_sql_query("SELECT date, COUNT(adj_close) n FROM daily_ohlcv GROUP BY date ORDER BY date", con).set_index("date")["n"]
    ds = list(cnt.index[cnt >= 0.1 * cnt.max()])
    print(f"날짜 목록 {len(ds)}일 {ds[0]} → {ds[-1]} · {BACKFILL0} 이전 {sum(d < BACKFILL0 for d in ds)}일")
    df = pd.read_sql_query("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv WHERE date <= ?", con, params=(HI,))
    df = df[df["date"].isin(set(ds))]
    P = {c: df.pivot(index="symbol", columns="date", values=c) for c in ("adj_close", "close", "volume")}
    C, RC, V = P["adj_close"], P["close"], P["volume"]
    div = set(r[0] for r in con.execute("SELECT DISTINCT symbol FROM event_checked WHERE kind='div'"))
    is_div = C.index.isin(div)
    early = C[[d for d in ds if d < BACKFILL0]].notna().any(axis=1).to_numpy()
    print(f"종목 {len(C):,} · {BACKFILL0} 이전 행 있음 {early.sum():,} (그중 배당 재수집 {np.mean(is_div[early]):.1%}) · 배당 재수집 {is_div.sum():,}")
    has = C.notna().to_numpy()
    amt = (RC * V).to_numpy()
    rc, c = RC.to_numpy(), C.to_numpy()
    cols = list(C.columns)
    rows = []
    for d in [d for d in ds if LO <= d <= HI]:
        i = cols.index(d)
        with np.errstate(all="ignore"):
            A = (rc[:, i] >= 5) & (amt[:, i] >= 1e6)
            w = c[:, i - 62:i + 1]
            n63 = np.isfinite(w).sum(axis=1)
            sd = pd.DataFrame(w).std(axis=1, ddof=1).to_numpy()
            amt20 = pd.DataFrame(amt[:, i - 19:i + 1]).mean(axis=1).to_numpy()
            B = (rc[:, i] >= 5) & (amt20 >= 1e6) & (n63 >= 60) & (sd > 0)
        h252, h126 = has[:, i - 252], has[:, i - 126]
        win = has[:, i - 251:i + 1].sum(axis=1)
        rec = {"anchor": d, "d252": cols[i - 252], "d126": cols[i - 126]}
        for k, U in (("A", A), ("B", B)):
            n, m = int(U.sum()), int((U & h252).sum())
            rec.update({f"{k}_n": n, f"{k}_has252": m, f"{k}_cov252": m / n, f"{k}_div_in_has252": (U & h252 & is_div).sum() / m,
                        f"{k}_div_in_all": (U & is_div).sum() / n, f"{k}_cov126": (U & h126).sum() / n})
        rec["B_mom12"] = float((B & h252 & has[:, i - 21]).sum() / B.sum())      # mom12 가 계산되는 비율
        rec["B_hi52_full"] = float((B & (win >= 240)).sum() / B.sum())            # 52주 고점 창(252일)에 가격이 240일 이상 있는 비율
        rec["B_hi52_med_days_nodiv"] = float(np.median(win[B & ~is_div]))         # 배당 재수집이 아닌 종목의 창 길이 중앙값
        rows.append(rec)
    T = pd.DataFrame(rows)
    T.to_csv(HERE / "us_anchor_coverage_20261226.csv", index=False, encoding="utf-8-sig", float_format="%.5f")
    pd.set_option("display.width", 220, "display.max_columns", 30)
    show = lambda t: print(t.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    print("\n[이슈 #18 표의 여섯 날짜]")
    show(T[T["anchor"].isin(ISSUE_DATES)])
    print("\n[달의 첫 거래일]")
    show(T.groupby(T["anchor"].str[:6]).head(1)[["anchor", "d252", "A_n", "A_cov252", "A_div_in_has252", "A_div_in_all", "B_n", "B_cov252", "B_div_in_has252", "B_div_in_all", "B_cov126", "B_mom12", "B_hi52_full", "B_hi52_med_days_nodiv"]])
    print("\n[전환 구간 — 252번째 전 날짜가 20230713 을 넘는 앵커 앞뒤]")
    k = T.index[T["d252"] >= BACKFILL0][0]
    show(T.loc[k - 3:k + 14, ["anchor", "d252", "A_cov252", "B_cov252", "B_div_in_has252", "B_mom12", "B_hi52_full"]])


if __name__ == "__main__":
    main()
