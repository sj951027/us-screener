# -*- coding: utf-8 -*-
"""m04_power.py — 판정 틀의 힘: 짝 차이에서 평균을 뺀 뒤 63일 블록으로 다시 섞고 효과 δ 를 심어 라벨이 나오는 비율을 센다. 실제 평균은 출력하지 않는다. out/power.txt"""
import os
import pickle
from pathlib import Path

import numpy as np

import lib_data as LD
import lib_stats as T

Z = pickle.load(open(Path(os.environ["PX_CACHE"]) / "runs_drift.pkl", "rb")); R, dates = Z["R"], np.array(Z["dates"])
cells = [(k, P, N) for k, P in [(2, 20), (3, 20), (2, 5), (3, 5), (1, 40), (1, 60)] for N in (5, 10, 20, 50)]
X = np.stack([R[(N, k, P)]["ret"][:, 1] - R[(N, 1, 20)]["ret"][:, 1] for k, P, N in cells], 1); X = X - X.mean(0)
n, G, T.REPS = len(X), 200, 2000
rng, DEL = np.random.default_rng(7), (-5, 0, 1, 3, 5, 10)
hit = np.zeros((len(DEL), 2, len(cells))); cov = np.zeros(len(cells)); fin = np.zeros((len(DEL), 4))
for g in range(G):
    ix = (rng.integers(0, n, (-(-n // 63), 1)) + np.arange(63)).ravel()[:n] % n
    Y = X[ix]; c = T.ci(Y, len(cells)) * 25200
    cov += (c[:, 0] <= 0) & (c[:, 1] >= 0)
    for i, e in enumerate(DEL):
        p, _ = T.p_quarter(Y + e / 25200, dates); m = n // 2
        half = np.minimum(Y[:m].mean(0), Y[m:].mean(0)) * 25200 + e > 0
        a, b = (c[:, 0] + e > 0) & (p < .05), (c[:, 2] + e > 0) & (p < .05) & half
        hit[i, 0] += a; hit[i, 1] += b
        pos = Y.mean(0) * 25200 + e > 0
        cand = any(b[4 * r:4 * r + 4].any() and pos[4 * r:4 * r + 4].all() for r in range(6))
        shut = not a.any() and (c[:, 3] + e < 1).reshape(6, 4)[:, 2:].all()
        fin[i] += [cand, shut, not cand and not shut, a.any()]
O = [f"가짜 {G}벌 · 재표본 {T.REPS}회 · 95% 구간이 실제로 덮은 비율: 중앙값 {np.median(cov / G):.0%} (최저 {cov.min() / G:.0%})", "진짜 효과(%p/년)별 '기움 이상' / '통과' 비율 — 여섯 규칙 평균"]
for i, e in enumerate(DEL):
    O.append(f"δ={e:<3}" + "  ".join(f"N={N}: {hit[i, 0, j::4].mean() / G:.0%} / {hit[i, 1, j::4].mean() / G:.0%}" for j, N in enumerate((5, 10, 20, 50))))
O.append("전체 결론이 나올 비율(세금 · 민감도 조건은 넣지 않음 — 채택 후보는 상한): 채택 후보 / 닫음 / 보류 · 어느 칸이든 기움 이상")
O += [f"δ={e:<3} {fin[i, 0] / G:.0%} / {fin[i, 1] / G:.0%} / {fin[i, 2] / G:.0%} · {fin[i, 3] / G:.0%}" for i, e in enumerate(DEL)]
print("\n".join(O)); (LD.OUT / "power.txt").write_text("\n".join(O), encoding="utf-8")
