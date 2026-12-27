# -*- coding: utf-8 -*-
"""m04_stats.py — SPEC §5 의 통계 함수(원형 블록 부트스트랩 · 시점 섞기 · VIX 맞춤 · 사건 빼기)."""
import numpy as np


def diff(s, y):
    return y[s == 1].mean() - y[s == 0].mean()


def _block_sums(M, starts, L, n):
    """M(n×k) 의 원형 블록 합 — 누적합으로 계산. 마지막 블록은 n 에 맞춰 자른다."""
    P = np.vstack([np.zeros(M.shape[1]), np.cumsum(np.vstack([M, M]), axis=0)])
    nb = starts.shape[1]; last = n - L * (nb - 1)
    tot = np.zeros((starts.shape[0], M.shape[1]))
    for j in range(nb):
        ln = L if j < nb - 1 else last
        tot += P[starts[:, j] + ln] - P[starts[:, j]]
    return tot


def boot(s, y, L=126, B=20000, seed=20261227, vbin=None, nb=5):
    """D(와 VIX 를 맞춘 D)의 부트스트랩 값. 반환: D 배열, D_vix 배열, 버린 비율."""
    n = len(s); rng = np.random.default_rng(seed)
    cols = [s, 1 - s, s * y, (1 - s) * y]
    if vbin is not None:
        for b in range(nb):
            m = (vbin == b).astype(float); cols += [s * m, (1 - s) * m, s * y * m, (1 - s) * y * m]
    M = np.column_stack(cols); nblk = int(np.ceil(n / L))
    T = np.vstack([_block_sums(M, rng.integers(0, n, (min(10000, B - i), nblk)), L, n) for i in range(0, B, 10000)])
    n1, n0 = T[:, 0], T[:, 1]
    ok = (n1 > .5) & (n0 > .5)
    with np.errstate(all="ignore"):
        d = np.where(ok, T[:, 2] / n1 - T[:, 3] / n0, np.nan)
        dv = None
        if vbin is not None:
            num = den = 0
            for b in range(nb):
                a1, a0, y1, y0 = T[:, 4 + 4 * b:8 + 4 * b].T
                g = (a1 > .5) & (a0 > .5)
                num = num + np.where(g, a1 * (y1 / a1 - y0 / a0), 0); den = den + np.where(g, a1, 0)
            dv = np.where(den > 0, num / den, np.nan)
    return d, dv, 1 - ok.mean()


def diff_vix(s, y, vbin, nb=5):
    num = den = 0
    for b in range(nb):
        i1, i0 = (vbin == b) & (s == 1), (vbin == b) & (s == 0)
        if i1.any() and i0.any():
            num += i1.sum() * (y[i1].mean() - y[i0].mean()); den += i1.sum()
    return num / den if den else np.nan


def shift_all(s, y, lo=126):
    """신호를 k = lo … n−lo 만큼 원형으로 민 D_k 전부(FFT)."""
    n = len(s); S = s.sum()
    sy = np.fft.irfft(np.conj(np.fft.rfft(s)) * np.fft.rfft(y), n)      # sy[k] = Σ s(t) y(t+k)
    dk = sy / S - (y.sum() - sy) / (n - S)
    return dk[lo:n - lo + 1]


def shift_p(s, y, lo=126):
    dk = shift_all(s, y, lo); d, m = diff(s, y), dk.mean()
    return (1 + (np.abs(dk - m) >= abs(d - m) - 1e-15).sum()) / (1 + len(dk)), m, dk.std()


def ci(a, alpha=.05):
    a = a[np.isfinite(a)]
    return np.quantile(a, [alpha / 2, 1 - alpha / 2]) if len(a) else np.array([np.nan, np.nan])


if __name__ == "__main__":      # 자체 점검: 느린 정의와 대조
    r = np.random.default_rng(1); n = 1500; s = (r.random(n) < .2).astype(float); y = r.normal(size=n); v = r.integers(0, 5, n)
    dk = shift_all(s, y); k = 300
    assert abs(dk[k - 126] - diff(s, np.roll(y, -k))) < 1e-10
    st = np.random.default_rng(20261227).integers(0, n, (3, int(np.ceil(n / 126))))
    d, dv, _ = boot(s, y, B=3, vbin=v)
    for i in range(3):
        ix = (st[i][:, None] + np.arange(126)).ravel()[:n] % n
        assert abs(diff(s[ix], y[ix]) - d[i]) < 1e-9 and abs(diff_vix(s[ix], y[ix], v[ix]) - dv[i]) < 1e-9
    print("자체 점검 통과")
