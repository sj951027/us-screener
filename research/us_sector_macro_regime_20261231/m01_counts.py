# -*- coding: utf-8 -*-
"""m01_counts.py — 수익을 계산하지 않는 사전 점검: 자료 범위 · 신호 빈도 · 상위 50/200 의 섹터 구성 · 기록과의 일치."""
import os
from pathlib import Path
import numpy as np
import pandas as pd
import lib_data as L

lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); lines.append(s)

M = L.macro()
log("## 거시 · ETF 계열(첫날 ~ 끝날, 첫날 뒤 빈 날)")
for c in M:
    v = M[c].dropna(); log(f"{c:5s} {v.index[0]} ~ {v.index[-1]} n={len(v)} 빈 날 {M[c].loc[v.index[0]:].isna().sum()}")
for q in (0.80, 0.90):
    s, x = L.thermo(M, q)
    log(f"\n## 온도계 켜진 비율 · 켜짐 시작 수(직전 20세션에 없음) q={q}")
    for k in s:
        z = s[k].dropna(); p = z.loc[L.START:]
        on = lambda y: int(((y == 1) & (y.shift(1).rolling(20, min_periods=1).max().fillna(0) == 0)).sum())
        log(f"{k:7s} 전체 {z.index[0]}~ n={len(z)} 켜짐 {z.mean():.1%} 시작 {on(z)} | 종목 구간 {len(p)}일 켜짐 {p.mean():.1%} 시작 {on(p)}")
if os.environ.get("US_DATA"):
    K = L.Stocks(log); rk, cov = K.ranks()
    log(f"\n## 종목 구간: 세션 {len(rk)} · 첫 앵커 252세션 전 가격 보유율 {cov:.1%} · 유니버스 중앙 {np.median([len(v) for v in rk.values()]):.0f}")
    for n in (50, 200, 10**6):
        e = np.concatenate([K.etf[v[:n]] for v in rk.values()])
        log(f"상위 {n if n < 10**6 else '전체'}: 섹터 없음 {np.mean(e < 0):.1%} · " + " ".join(f"{t} {np.mean(e == i):.1%}" for i, t in enumerate(L.ETFS)))
    for LB in (20, 60):
        r, _ = L.sector_rank(M, LB)
        for n in (50, 200):
            h, c, hot3, cold3 = [], [], 0, 0
            for k, v in rk.items():
                z = r.loc[K.D[k]].to_numpy(); e = K.etf[v[:n]]; e = e[e >= 0]
                h.append((z[e] <= 3).sum()); c.append((z[e] >= 9).sum())
            h, c = np.array(h), np.array(c)
            log(f"RS{LB} 상위{n}: 강한 3섹터 종목 수 중앙 {np.median(h):.0f} · 약한 3섹터 {np.median(c):.0f} · 둘 다 ≥3 {np.mean((h>=3)&(c>=3)):.1%} · 둘 다 ≥5 {np.mean((h>=5)&(c>=5)):.1%} · 섹터 묶음 바뀌는 비율(20세션 뒤 약한 3 유지) "
                + f"{np.mean([len(set(np.argsort(r.iloc[i])[-3:]) & set(np.argsort(r.iloc[i-20])[-3:]))/3 for i in range(len(r)-500, len(r))]):.0%}")
    ov = []
    for d, g in K.rec[K.rec["rank"] <= 50].groupby("date"):
        if d in K.di and K.di[d] in rk:
            mine = {K.syms[j] for j in rk[K.di[d]][:50]}; ov.append(len(mine & set(g.symbol)) / 50)
    log(f"실제 기록 상위 50 과 겹침: {len(ov)}세션 평균 {np.mean(ov):.1%} · 최소 {np.min(ov):.0%}")
(L.OUT / "counts.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
