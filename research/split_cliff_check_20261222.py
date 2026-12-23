"""
split_cliff_check_20261222.py — 감사 1위: 절벽 사유로 봉인된 정수배 단차를 야후 분할 이력·지금 시세와 대조 (읽기 전용 · DB 무수정 · 야후 조회만)

대상: cliff_checked 중 분할 기록(event_checked kind='split')이 없는 (종목 · 날짜)에서, 지금 DB 의 인접 수정 종가 비율이 1.9배 이상이고 정수배(±3%)인 것. + SNDK 전체 이력.
종목마다 야후에서 그 날짜 앞뒤 시세(분할 반영 종가)와 분할 이력을 받아 가른다:
  DB_STALE   야후는 그날 단차가 없다(1.5배 미만)       → DB 쪽 행이 조정 전·후로 섞였거나 미조정
  REAL_MOVE  야후도 같은 단차(±15%) · 근처에 분할 없음  → 실제 급변(또는 야후도 모르는 병합)
  YH_SPLIT   야후도 같은 단차 · 근처에 그 배수와 맞는 분할 기록 → 야후 자체가 미조정(병합이 종가에 반영 안 됨)
  OTHER      야후 단차가 있으나 크기가 다르다
  NO_DATA    야후에 그 구간 시세가 없다(상장폐지 등)
사용:  python research/split_cliff_check_20261222.py --data <DB 폴더> [--csv research/split_cliff_check_20261222.csv]
"""
import argparse
import math
import sqlite3
import sys
import time
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

UP_MIN, INT_TOL = 1.9, 0.03       # 보고서 §3 1위의 집계 기준 그대로
FLAT = 1.5                        # v39 SPLIT_JUDGE_MIN 과 같은 값 — 이 아래면 '단차 없음'
SAME = 0.15                       # 야후 비율과 DB 비율이 같다고 보는 로그 거리
NEAR_D = 8                        # 분할 기록을 찾는 달력일 범위(±5거래일 안팎)
SLEEP = 0.25


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--csv", default="")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    import yfinance as yf

    con = sqlite3.connect(f"file:{(Path(a.data) / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
    cc = pd.read_sql("SELECT c.symbol, c.date FROM cliff_checked c LEFT JOIN event_checked e ON e.symbol=c.symbol AND e.date=c.date AND e.kind='split' "
                     "WHERE e.symbol IS NULL", con)
    px = pd.read_sql("SELECT symbol, date, close, adj_close FROM daily_ohlcv WHERE symbol IN (SELECT DISTINCT symbol FROM cliff_checked) OR symbol='SNDK'", con)
    px = px.sort_values(["symbol", "date"])
    px["prev_date"] = px.groupby("symbol")["date"].shift(1)
    px["r_adj"] = px["adj_close"] / px.groupby("symbol")["adj_close"].shift(1)
    px["r_close"] = px["close"] / px.groupby("symbol")["close"].shift(1)
    m = cc.merge(px, on=["symbol", "date"])
    tgt = m[(m["r_adj"] >= UP_MIN) & ((m["r_adj"] / m["r_adj"].round() - 1).abs() < INT_TOL)].copy()
    sc_syms = {r[0] for r in con.execute("SELECT DISTINCT symbol FROM score_daily WHERE model='us_mus_v0'")}
    top200 = {r[0] for r in con.execute("SELECT DISTINCT symbol FROM score_daily WHERE model='us_mus_v0' AND rank<=200")}
    syms = sorted(tgt["symbol"].unique())
    if a.limit:
        syms = syms[:a.limit]
    print(f"대상 {len(tgt)}건 · 종목 {len(syms)} · 점수 유니버스에 든 적 있는 종목의 것 {int(tgt['symbol'].isin(sc_syms).sum())}", flush=True)

    out, fails = [], 0
    for k, s in enumerate(syms):
        rows = tgt[tgt["symbol"] == s]
        try:
            t = yf.Ticker(s)
            h = t.history(start="2019-01-01", auto_adjust=False, actions=True)
        except Exception as e:      # 조회 실패는 NO_DATA 로 남긴다
            h, fails = None, fails + 1
        if h is None or len(h) == 0:
            for r in rows.itertuples():
                out.append(dict(symbol=s, date=r.date, db_ratio=r.r_adj, yh_ratio=None, split_near="", verdict="NO_DATA"))
            time.sleep(SLEEP)
            continue
        h.index = h.index.strftime("%Y%m%d")
        yc = h["Close"]
        sp = h["Stock Splits"][h["Stock Splits"] != 0] if "Stock Splits" in h else pd.Series(dtype=float)
        for r in rows.itertuples():
            y1, y0 = yc.get(r.date), yc.get(r.prev_date)
            near = [(d, float(v)) for d, v in sp.items()
                    if abs((pd.Timestamp(d) - pd.Timestamp(r.date)).days) <= NEAR_D]
            if y1 is None or y0 is None or not y0 or y1 != y1 or y0 != y0:
                v, yr = "NO_DATA", None
            else:
                yr = float(y1 / y0)
                if max(yr, 1 / yr) < FLAT:
                    v = "DB_STALE"
                elif abs(math.log(yr / r.r_adj)) <= SAME:
                    # 병합 1:N 은 야후 표기 1/N — 미조정이면 종가가 N배 뛴다. 비율이 단차와 맞는 분할만 센다
                    hit = [x for _, x in near if x > 0 and abs(math.log((1 / x) / r.r_adj)) <= SAME]
                    v = "YH_SPLIT" if hit else "REAL_MOVE"
                else:
                    v = "OTHER"
            out.append(dict(symbol=s, date=r.date, db_ratio=round(r.r_adj, 3), yh_ratio=round(yr, 3) if yr else None,
                            split_near=";".join(f"{d}:{x:g}" for d, x in near), verdict=v))
        if (k + 1) % 50 == 0:
            print(f"  {k + 1}/{len(syms)}", flush=True)
        time.sleep(SLEEP)
    df = pd.DataFrame(out)
    df["in_universe"] = df["symbol"].isin(sc_syms).astype(int)
    df["ever_top200"] = df["symbol"].isin(top200).astype(int)
    print(f"\n조회 종목 {len(syms)} · 조회 예외 {fails}")
    print("판정(전체): " + " · ".join(f"{k} {v}" for k, v in df["verdict"].value_counts().items()))
    u = df[df["in_universe"] == 1]
    print(f"판정(점수 유니버스에 든 적 있는 종목 {u['symbol'].nunique()}개 · {len(u)}건): " + " · ".join(f"{k} {v}" for k, v in u["verdict"].value_counts().items()))
    u2 = u[u["date"] >= "20250701"]
    print(f"  그중 2025-07 이후 {len(u2)}건: " + " · ".join(f"{k} {v}" for k, v in u2["verdict"].value_counts().items()))
    for v in ("DB_STALE", "YH_SPLIT", "OTHER"):
        sub = df[df["verdict"] == v].sort_values(["in_universe", "date"], ascending=[False, False])
        print(f"\n{v} {len(sub)}건 · 종목 {sub['symbol'].nunique()} — 예: "
              + " | ".join(f"{r.symbol} {r.date} DB×{r.db_ratio:g} 야후×{r.yh_ratio:g} [{r.split_near}]{'*' if r.in_universe else ''}" for r in sub.head(40).itertuples()))
    st = df[df["verdict"] == "DB_STALE"]
    print(f"\nDB_STALE 가운데 근처에 야후 분할 기록이 있는 것 {int((st['split_near'] != '').sum())} / {len(st)} · 순위 200 안에 든 적 있는 종목: "
          + " ".join(sorted(st[st["ever_top200"] == 1]["symbol"].unique())))

    # ── SNDK: DB 종가 ÷ 야후 종가를 날짜별로 ──
    print("\n[SNDK]")
    try:
        t = yf.Ticker("SNDK")
        h = t.history(start="2025-01-01", auto_adjust=False, actions=True)
        h.index = h.index.strftime("%Y%m%d")
        sp = h["Stock Splits"][h["Stock Splits"] != 0]
        print("  야후 분할 기록:", [(d, float(v)) for d, v in sp.items()] or "없음")
        d = px[px["symbol"] == "SNDK"].set_index("date")
        j = d.join(h[["Close", "Adj Close"]], how="inner")
        j["k"] = j["close"] / j["Close"]
        grp = (j["k"].round(3) != j["k"].round(3).shift()).cumsum()
        seg = j.groupby(grp).agg(a=("k", lambda s: s.index[0]), b=("k", lambda s: s.index[-1]), k=("k", "mean"), n=("k", "size"))
        print(f"  DB 행 {len(d)}({d.index[0]}~{d.index[-1]}) · 야후와 겹치는 날 {len(j)} · DB 종가 ÷ 야후 종가가 같은 값으로 이어지는 구간:")
        for r in seg.itertuples():
            if r.n >= 3:
                print(f"    {r.a}~{r.b} ({r.n}일) ×{r.k:.3f}")
        print(f"  짧은 구간(3일 미만) {int((seg['n'] < 3).sum())}개")
        big = d[(d["r_adj"] >= FLAT) | (d["r_adj"] <= 1 / FLAT)]
        print("  DB 인접 수정 종가 1.5배 이상 단차:", [(i, round(v, 2)) for i, v in big["r_adj"].items()] or "없음")
        yb = h["Close"] / h["Close"].shift(1)
        print("  야후 인접 종가 1.5배 이상 단차:", [(i, round(v, 2)) for i, v in yb[(yb >= FLAT) | (yb <= 1 / FLAT)].items()] or "없음")
        sd = pd.read_sql("SELECT date, rank, mom12 FROM score_daily WHERE model='us_mus_v0' AND symbol='SNDK' ORDER BY date", con).set_index("date")
        hc = h["Adj Close"]
        idx = list(hc.index)
        chk = []
        for dd in list(sd.index[:1]) + list(sd.index[38:40]) + list(sd.index[-1:]):
            if dd in hc.index and idx.index(dd) >= 252:
                i = idx.index(dd)
                chk.append((dd, int(sd.loc[dd, "rank"]), round(float(sd.loc[dd, "mom12"]), 2), round(float(hc.iloc[i - 21] / hc.iloc[i - 252] - 1), 2), round(float(hc.iloc[i] / hc.iloc[i - 252] - 1), 2)))
        print("  (날짜 · 기록된 순위 · 기록된 mom12 · 지금 야후로 본 252→21일 전 수익 · 252일 전→당일 수익):", chk)
        print(f"  야후 시세 시작일 {idx[0]} · 행 {len(idx)}")
    except Exception as e:
        print("  조회 실패:", repr(e))

    if a.csv:
        df.to_csv(a.csv, index=False, encoding="utf-8")
        print(f"\n→ {a.csv} ({len(df)}행)")


if __name__ == "__main__":
    main()
