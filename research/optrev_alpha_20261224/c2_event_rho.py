# -*- coding: utf-8 -*-
"""(b-ii) 보충: 같은 주 사건 상관 가정에 대한 민감도. 수익 자료 없음. python -I c2_event_rho.py"""
import math, sys
import numpy as np
from statistics import NormalDist
sys.stdout.reconfigure(encoding='utf-8')
ND = NormalDist(); Z = ND.inv_cdf(1 - 0.00625) + ND.inv_cdf(0.8)
EVQ = 500; WK = np.array([0.05, 0.15, 0.30, 0.25, 0.15, 0.10])
def se(nq, q, sd, rho, h):
    n_w = nq * WK
    lag = np.abs(np.arange(6)[:, None] - np.arange(6)[None, :])
    ov = np.clip(1 - lag * 5 / h, 0, None)
    v = sd ** 2 * (nq * (1 - rho) + rho * float(n_w @ ov @ n_w)) * q / (nq * q) ** 2
    return math.sqrt(v + sd ** 2 / ((EVQ - nq) * q))
for h, sd in ((20, 0.12), (20, 0.15), (5, 0.06), (5, 0.08)):
    print(f"h{h} sd {sd:.0%} | 분기 50건 | 열: 상관 0 / 0.02 / 0.05 / 0.1 / 0.3")
    for q in (2, 4, 8):
        print(f"  {q}철: " + " / ".join(f"{100 * Z * se(50, q, sd, r, h):.2f}" for r in (0, 0.02, 0.05, 0.1, 0.3)))
