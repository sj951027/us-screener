# -*- coding: utf-8 -*-
"""lib_stats.py — SPEC §5: 날 블록 재표본(원형) 구간 · 종목 재추출 구간. 통계량 = 합(num) ÷ 합(den) (종목-일 가중)."""
import numpy as np

BLOCKS, REPS, SEED = (63, 126), 10_000, 20261231


def _draw(n, b, reps, seed):
    nb = -(-n // b)
    st = np.random.default_rng(seed).integers(0, n, (reps, nb))
    ln = np.full(nb, b)
    ln[-1] = n - b * (nb - 1)
    return st, ln


def boot(num, den, b, reps=REPS, seed=SEED):
    """num · den: 날(× 칸). 재표본마다 합의 비율."""
    st, ln = _draw(len(num), b, reps, seed)
    out = []
    for x in (num, den):
        x = x.reshape(len(x), -1).astype(float)
        cs = np.vstack([np.zeros((1, x.shape[1])), np.cumsum(np.vstack([x, x[:b]]), axis=0)])
        out.append((cs[st + ln] - cs[st]).sum(1))
    with np.errstate(invalid="ignore", divide="ignore"):
        return out[0] / out[1]


def ci(num, den, m=1, reps=REPS):
    """95% 하 · 상, 보정(m칸) 하 · 상 — 두 블록 길이의 바깥쪽. 칸이 여럿이면 배열."""
    q = np.stack([np.nanpercentile(boot(num, den, b, reps), [2.5, 97.5, 2.5 / m, 100 - 2.5 / m], axis=0) for b in BLOCKS])
    r = np.stack([q[:, 0].min(0), q[:, 1].max(0), q[:, 2].min(0), q[:, 3].max(0)])
    return r[:, 0] if num.ndim == 1 else r


def ci_symbol(num, den, reps=4000):
    """종목별 합(num · den)을 종목 단위로 다시 뽑은 95% 구간 — 소수 종목에 기대는지 본다."""
    k = den > 0
    num, den = num[k], den[k]
    if len(num) < 2:
        return np.nan, np.nan
    w = np.random.default_rng(SEED).multinomial(len(num), np.full(len(num), 1 / len(num)), reps)
    return tuple(np.percentile((w @ num) / (w @ den), [2.5, 97.5]))
