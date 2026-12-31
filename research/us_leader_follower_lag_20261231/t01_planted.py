# -*- coding: utf-8 -*-
"""t01_planted.py — 가짜 시세로 코드 시험: 손계산과 맞는지, 심은 효과를 찾는지, 미래를 보지 않는지."""
import numpy as np

from lib_data import HS, LEAD, NAMED, Panel
from lib_stats import boot, month_sums, weights

rng = np.random.default_rng(1)
X = Panel.__new__(Panel)
names = LEAD["A"] + NAMED["A"] + [f"Z{i}" for i in range(400)]
X.nd, X.ns, X.k0, X.syms = 400, len(names), 20, names
X.sj = {s: i for i, s in enumerate(names)}
r = rng.normal(0, 0.01, (X.nd, X.ns))
r[:, :3] = np.clip(r[:, :3], -0.04, 0.04)
ev = np.arange(40, 380, 12)
r[ev, 0] = 0.06
gap = rng.normal(0, 0.002, (X.nd, X.ns))                          # 밤사이 몫
fol = [X.sj[s] for s in NAMED["A"]]
for t in ev:                                                       # 심은 효과: 사건 다음 날 장중 +1%, 3일째 +0.5%. 밤사이 +2% 는 시가 진입이 못 먹어야 한다
    gap[t + 1, fol] += 0.02
    r[t + 1, fol] = (1 + gap[t + 1, fol]) * 1.01 - 1
    r[t + 3, fol] += 0.005
X.A = 100 * np.cumprod(1 + r, axis=0)
X.OA = np.vstack([X.A[:1], X.A[:-1] * (1 + gap[1:])])
X.Aff, X.G, X.cb = X.A, np.ones_like(X.A, bool), np.zeros(X.A.shape, int)
e = X.events("A")
assert (np.flatnonzero(e) == ev).all() and (e[ev] == 1).all()
mon = np.arange(X.nd) // 21
for entry in ("open", "close"):
    for h in HS:
        R = X.window(h, entry)
        t = 40
        a, b = (t + 1, t + h) if entry == "open" else (t + 1, t + 1 + h)
        P = X.OA if entry == "open" else X.A
        hand = np.mean([X.A[b, j] / P[a, j] - 1 for j in fol]) - np.mean([X.A[b, j] / P[a, j] - 1 for j in range(X.ns)])
        x = X.excess(R, NAMED["A"])
        assert abs(x[t] - hand) < 1e-12
        px, d, *_ = boot(month_sums(x, e == 1, mon), month_sums(x, e == 0, mon), weights(mon.max() + 1, 2000))
        print(f"{entry:5s} {h:2d}일: 사건일 {100 * px:+.2f}%p · 평소 대비 {100 * d:+.2f}%p")
Y = X.A.copy()
X.A = np.where(np.arange(X.nd)[:, None] > 200, np.nan, Y)          # 200일 뒤를 지워도 그 앞 사건 판정이 같아야 한다
with np.errstate(invalid="ignore"):
    assert (X.events("A")[:201] == e[:201]).all()
print("모두 통과")
