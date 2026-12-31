# -*- coding: utf-8 -*-
"""lib_stats.py — SPEC §5: 달(月) 블록 재표본. 통계량 = 사건일 평균(x), 사건일 평균 − 평소(사건 없는 날) 평균(d)."""
import numpy as np

REPS, SEED = 50_000, 20261231


def month_sums(x, on, mon):
    """달별 [합, 개수]. x: 날, on: 쓸 날 표시."""
    k = on & ~np.isnan(x)
    n = mon.max() + 1
    return np.stack([np.bincount(mon[k], x[k], n), np.bincount(mon[k], minlength=n)], 1)


def weights(n, reps=REPS, seed=SEED):
    return np.random.default_rng(seed).multinomial(n, np.full(n, 1 / n), reps).astype(float)


def boot(E, N, W):
    """→ 점추정 (x, d), 재표본 (x*, d*). 사건이 하나도 안 뽑힌 재표본은 결측."""
    with np.errstate(invalid="ignore", divide="ignore"):
        e, n = W @ E, W @ N
        xs = e[:, 0] / e[:, 1]
        ds = xs - n[:, 0] / n[:, 1]
    x = E[:, 0].sum() / E[:, 1].sum()
    return x, x - N[:, 0].sum() / N[:, 1].sum(), xs, ds


def ci(p, s, f=1.0, m=1):
    """백분위 구간(m칸 보정). f = 달력 밀기로 잰 넓힘 배수(1 이상) — 점추정에서 양끝까지의 거리에 곱한다."""
    lo, hi = np.nanpercentile(s, [2.5 / m, 100 - 2.5 / m])
    return p + f * (lo - p), p + f * (hi - p)
