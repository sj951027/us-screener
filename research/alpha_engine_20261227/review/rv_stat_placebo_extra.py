# -*- coding: utf-8 -*-
"""rv_stat_placebo_extra.py — rv_stat_placebo.py 의 보조 집계(가짜 사건 · 유니버스만).
(1) reps.csv 에서 사다리 빈틈 · 한쪽 꼬리 비율  (2) 유니버스 극단 수익이 비교군 평균 U 를 얼마나 올리는지.
사용: python -I rv_stat_placebo_extra.py <DB 폴더>
"""
import os, sqlite3, sys
import numpy as np, pandas as pd
HERE = os.path.dirname(os.path.abspath(__file__))
R = pd.read_csv(os.path.join(HERE, "rv_stat_placebo_reps.csv"))
C = 0.5
print("== (1) 사다리: 모드 all, δ(비용 전 진짜 효과)별 ==")
for (s, h), g in R[R["mode"] == "all"].groupby(["shape", "h"], sort=False):
    print(f"[{s} h{h}] bonf lo>0 raw={np.mean(g.bl>0):.3f} both={np.mean((g.bl>0)&(g.blw>0)):.3f} | bonf hi<0 raw={np.mean(g.bh<0):.3f} | "
          f"95 lo>0 raw={np.mean(g.lo>0):.3f} w={np.mean(g.low>0):.3f} | 95 hi<0 raw={np.mean(g.hi<0):.3f} w={np.mean(g.hiw<0):.3f}")
    for d in (0.0, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0):
        sh = d - C
        harm = (g.hi + sh < 0) & (g.hiw + sh < 0)
        lean = (g.lo + sh > 0) & (g.low + sh > 0)
        gp = (g.lo + d > 0) & (g.low + d > 0)
        four = gp & ~harm & ~lean & (g.lo + sh <= 0)
        gap = gp & ~harm & ~lean & (g.lo + sh > 0)
        raw_only = (g.lo + sh > 0) & ~(g.low + sh > 0)
        w_only = ~(g.lo + sh > 0) & (g.low + sh > 0)
        yrs = (np.minimum(np.minimum(g.y0, g.y1), g.y2) + sh > 0)
        print(f"   δ={d:.2f}: harm={harm.mean():.3f} (그중 비용 전 하한>0: {(harm&gp).mean():.3f}) lean+={lean.mean():.3f} "
              f"rule4={four.mean():.3f} gap={gap.mean():.3f} | 순 하한>0 원만={raw_only.mean():.3f} 윈저만={w_only.mean():.3f} | 3연도 순>0={yrs.mean():.3f} liqtop 순>0={np.mean(g.Mtop+sh>0):.3f}")

print("\n== (2) 유니버스 극단 수익과 U ==")
DB = sys.argv[1]
c = sqlite3.connect(f"file:{DB}/us_ohlcv.db?mode=ro", uri=True)
px = pd.read_sql("SELECT symbol, date, close, volume FROM daily_ohlcv WHERE date >= '20230713' AND close > 0", c)
c.close()
cnt = px.groupby("date").size()
D = np.array(sorted(cnt.index[cnt >= 0.1 * cnt.max()]))
Call = px.pivot(index="date", columns="symbol", values="close").sort_index()
V = px.pivot(index="date", columns="symbol", values="volume").reindex(index=D, columns=Call.columns).to_numpy(float)
Cff = Call.ffill().reindex(D).to_numpy(float); Cm = Call.reindex(D).to_numpy(float); SYM = np.array(Call.columns)
has = ~np.isnan(Cm); T, S = Cm.shape
amt = np.nan_to_num(np.where(has, Cm * V, 0.0))
cn = np.vstack([np.zeros((1, S)), np.cumsum(has, 0)]); ca = np.vstack([np.zeros((1, S)), np.cumsum(amt, 0)])
i0 = int(np.searchsorted(D, "20231101"))
for h in (20, 60):
    rec, top = [], []
    for i in range(i0, T - h):
        j = i - 1; lo = max(0, j - 19); n = cn[j + 1] - cn[lo]
        a = (ca[j + 1] - ca[lo]) / np.where(n > 0, n, np.nan)
        m = (Cm[j] >= 5) & (n >= 15) & (a >= 1e6) & has[i]     # 규칙 ③(새 코드)은 생략 — 영향 미미
        r = (Cff[i + h, m] / Cm[i, m] - 1) * 100
        u = r.mean(); nn = len(r)
        rec.append((u, np.median(r), r[r <= 300].sum() / nn, r[r <= 1000].sum() / nn, np.clip(r, *np.percentile(r, [1, 99])).mean()))
        k = np.argmax(r); top.append((r[k], SYM[m][k], D[i], D[i + h], Cm[i, m][k], Cff[i + h, m][k]))
    e = np.array(rec)
    print(f"h{h}: U 평균={e[:,0].mean():.3f}%  중앙값의 평균={e[:,1].mean():.3f}%  r>300% 를 0 기여로 뺀 U 와의 차 평균={np.mean(e[:,0]-e[:,2]):.3f}%p (최대 {np.max(e[:,0]-e[:,2]):.2f}) "
          f" r>1000% 만 뺀 차 평균={np.mean(e[:,0]-e[:,3]):.3f}%p (최대 {np.max(e[:,0]-e[:,3]):.2f})  U - 윈저화 U 평균={np.mean(e[:,0]-e[:,4]):.3f}%p")
    t = pd.DataFrame(top, columns=["r_pct", "symbol", "d", "exit", "close_d", "close_exit"]).sort_values("r_pct", ascending=False)
    print(t.drop_duplicates("symbol").head(12).to_string(index=False))
