# -*- coding: utf-8 -*-
"""lib_stats.py — SPEC §7 · §8: 원형 블록 재표본 · 일수익 검정 · 칸 판정."""
import numpy as np
from math import erf, sqrt

B, REPS, SEED = (63, 126), 10_000, 20261231
VBINS = np.array([13, 15, 17.5, 20, 22.5, 25, 30, 35, 45])


def boot_sums(X, b, reps=REPS):
    """X(n×c)의 원형 블록 재표본 합(reps×c)."""
    n, c = X.shape
    nb = -(-n // b)
    st = np.random.default_rng(SEED).integers(0, n, (reps, nb))
    ln = np.full(nb, b); ln[-1] = n - b * (nb - 1)
    cs = np.vstack([np.zeros((1, c)), np.cumsum(np.vstack([X, X[:b]]), axis=0)])
    return np.column_stack([(cs[st + ln, j] - cs[st, j]).sum(1) for j in range(c)])


def ci(draws, m):
    """draws = 블록별 재표본 통계 목록. (95% 하·상, 보정 하·상) — 두 블록의 바깥쪽."""
    q = np.array([np.percentile(d[np.isfinite(d)], [2.5, 97.5, 2.5 / m, 100 - 2.5 / m]) for d in draws])
    return q[:, 0].min(), q[:, 1].max(), q[:, 2].min(), q[:, 3].max()


def mean_ci(x, m):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    if len(x) < 126:
        return (np.nan,) * 4
    return ci([boot_sums(x[:, None], b)[:, 0] / len(x) for b in B], m)


def diff(y, s):
    return y[s == 1].mean() - y[s == 0].mean()


def diff_ci(y, s, m):
    X = np.column_stack([y * s, s, y * (1 - s), 1 - s])
    out = []
    for b in B:
        z = boot_sums(X, b)
        with np.errstate(invalid="ignore", divide="ignore"):
            out.append(z[:, 0] / z[:, 1] - z[:, 2] / z[:, 3])
    return ci(out, m)


def _dv(S1, N1, S0, N0):
    with np.errstate(invalid="ignore", divide="ignore"):
        ok = (N1 > .5) & (N0 > .5)
        d = np.where(ok, S1 / N1 - S0 / N0, 0.0)
        w = np.where(ok, N1, 0.0)
        return (d * w).sum(-1) / w.sum(-1)


def vix_cols(y, s, v):
    o = np.eye(10)[np.digitize(v, VBINS)]
    return [o * (y * s)[:, None], o * s[:, None], o * (y * (1 - s))[:, None], o * (1 - s)[:, None]]


def diff_vix(y, s, v):
    return float(_dv(*[c.sum(0) for c in vix_cols(y, s, v)]))


def diff_vix_ci(y, s, v, m):
    X = np.column_stack(vix_cols(y, s, v)); out = []
    for b in B:
        z = boot_sums(X, b)
        out.append(_dv(z[:, :10], z[:, 10:20], z[:, 20:30], z[:, 30:]))
    return ci(out, m)


def p_daily(sig, ok, r, h):
    """일수익 검정. sig · ok · r 은 세션 축 전체 길이(ok = 표본에 든 세션)."""
    n1, n0 = (ok & (sig == 1)).sum(), (ok & (sig == 0)).sum()
    w = np.where(ok & (sig == 1), 1 / n1, 0) - np.where(ok & (sig == 0), 1 / n0, 0)
    k = np.zeros(h + 2); k[2:] = 1
    c = np.convolve(w, k)[:len(r)]
    reach = np.convolve(ok.astype(float), k)[:len(r)] > 0
    use = reach & np.isfinite(r)
    x = r[use]
    z = (c[use] * x).sum() / sqrt((c[use] ** 2 * (x - x.mean()) ** 2).sum())
    return 2 * (1 - .5 * (1 + erf(abs(z) / sqrt(2))))


def onsets(s):
    """직전 20세션에 켜진 날이 없는 켜짐 시작 위치."""
    on = np.flatnonzero(s == 1)
    return np.array([i for i in on if not (s[max(0, i - 20):i] == 1).any()], int)


def label(est, c, p, pdir, parts, want):
    """want = +1/−1(기대 방향). c = (95 하, 상, 보정 하, 상). pdir = 두 번째 검정의 방향 부호."""
    lo, hi, lb, hb = c
    if not np.isfinite(lo):
        return "구간 없음"
    side = lambda a, b: 1 if a > 0 else (-1 if b < 0 else 0)
    s95, sb = side(lo, hi), side(lb, hb)
    if sb == want and p < .05 and pdir == want and all(np.sign(x) == want for x in parts):
        return "통과"
    if s95 == want:
        return "기움" if (p < .05 and pdir == want) else "구간만"
    if s95 == -want and p < .05 and pdir == -want:
        return "거꾸로"
    return "근거 없음"
