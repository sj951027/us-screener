# -*- coding: utf-8 -*-
"""lib_stats.py — SPEC §5: 원형 블록 재표본 구간 · 분기 평균 t 검정."""
import numpy as np
from scipy import stats

BLOCKS, REPS, SEED = (63, 126), 10_000, 20261231


def boot(X, b):
    """X(날 × 칸)의 재표본 평균(REPS × 칸). 칸끼리 같은 날을 뽑는다."""
    n, c = X.shape
    nb = -(-n // b)
    st = np.random.default_rng(SEED).integers(0, n, (REPS, nb))
    ln = np.full(nb, b); ln[-1] = n - b * (nb - 1)
    cs = np.vstack([np.zeros((1, c)), np.cumsum(np.vstack([X, X[:b]]), axis=0)])
    return np.stack([(cs[st + ln, j] - cs[st, j]).sum(1) for j in range(c)], 1) / n


def ci(X, m):
    """칸마다 (95% 하, 상, 보정 하, 상) — 두 블록의 바깥쪽."""
    q = np.stack([np.percentile(boot(X, b), [2.5, 97.5, 2.5 / m, 100 - 2.5 / m], axis=0) for b in BLOCKS])
    return np.stack([q[:, 0].min(0), q[:, 1].max(0), q[:, 2].min(0), q[:, 3].max(0)], 1)


def p_quarter(X, dates):
    """달력 분기 평균값들이 0 인지 보는 t 검정(양쪽). 분기 = 독립 표본으로 친다."""
    d = np.array([x[:4] + str((int(x[4:6]) - 1) // 3) for x in dates])
    Y = np.stack([X[d == q].mean(0) for q in np.unique(d)])
    return stats.ttest_1samp(Y, 0).pvalue, len(Y)
