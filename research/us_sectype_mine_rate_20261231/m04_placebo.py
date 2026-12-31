# -*- coding: utf-8 -*-
"""m04_placebo.py — SPEC §5: 보통주에서 아무 종목이나 뽑은 가짜 묶음 300개로 95% 구간이 0 을 벗어나는 비율(명목 5%). → out/placebo.csv"""
import numpy as np
import pandas as pd

from lib_data import OUT, Data
from lib_ret import HS, LOSS, WIN, returns, winsor
from lib_stats import ci

X = Data()
com = X.G & (X.T == 0)
rng = np.random.default_rng(20270101)
rows = []
for h in HS:
    days = np.arange(X.k0, X.nd - 1 - h)
    R, _ = returns(X, h)
    c = (com & ~np.isnan(R))[days]
    pool = np.flatnonzero(c.any(0))
    V = {"L": R[days] <= LOSS, "W": R[days] >= WIN, "xw": winsor(R, X.G, days)[days]}
    for size in (34, 260):
        Z = np.zeros((X.ns, 300))
        for i in range(300):
            Z[rng.choice(pool, size, replace=False), i] = 1
        n = c.astype(float) @ Z
        for k, v in V.items():
            v = np.where(c, np.nan_to_num(v.astype(float)), 0)
            d = np.where(c, v - (v.sum(1) / c.sum(1))[:, None], 0)
            lo, hi = ci(d @ Z, n, reps=2000)[:2]
            rows.append(dict(h=h, size=size, stat=k, below=(hi < 0).mean(), above=(lo > 0).mean(), sd=((d @ Z).sum(0) / n.sum(0)).std(), half=((hi - lo) / 2).mean()))
T = pd.DataFrame(rows)
T.to_csv(OUT / "placebo.csv", index=False, encoding="utf-8", float_format="%.5f", lineterminator="\n")
print(T.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
