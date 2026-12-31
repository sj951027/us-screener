# -*- coding: utf-8 -*-
"""lib_ret.py — SPEC §4: 다음 거래일 종가에 사서 h 거래일 뒤 종가에 파는 배당 포함 수익."""
import numpy as np
import pandas as pd

from lib_data import HERE

HS, LOSS, WIN = (20, 60), -0.40, 0.50


def returns(X, h, shuffle=None):
    """R[k, j] = 신호일 k 의 수익(진입 k+1, 청산 k+1+h, 청산일 봉이 없으면 마지막 봉). 진입일 봉이 없거나 가짜 단차(X.fake · DB_STALE)가 낀 창은 NaN.
    J[k, j] = 창 안에 하루 5배 이상 또는 1/5 이하로 뛴 날이 있음(민감도용). shuffle = 종목 자리를 섞은 배열(결과를 가리는 사전 점검용)."""
    A = X.A if shuffle is None else X.A[:, shuffle]
    Aff = pd.DataFrame(A).ffill().to_numpy()
    bad = X.fake.copy() if shuffle is None else X.fake[:, shuffle]
    q = pd.read_csv(HERE.parent / "split_cliff_check_20261222.csv", dtype=str)
    for s, d in q[q.verdict == "DB_STALE"][["symbol", "date"]].values:
        if s in X.sj and d in X.D:
            bad[X.D.index(d), X.sj[s] if shuffle is None else np.flatnonzero(shuffle == X.sj[s])[0]] = True
    with np.errstate(invalid="ignore"):
        st = np.vstack([np.ones((1, X.ns)), Aff[1:] / Aff[:-1]])
        jump = (st >= 5) | (st <= 0.2)
    cb, cj = np.cumsum(bad, axis=0), np.cumsum(jump, axis=0)
    R, J = np.full(A.shape, np.nan), np.zeros(A.shape, bool)
    for k in range(X.k0, X.nd - 1 - h):
        e, x = k + 1, k + 1 + h
        R[k] = np.where(cb[x] > cb[e], np.nan, Aff[x] / A[e] - 1)
        J[k] = cj[x] > cj[e]
    return R, J


def winsor(R, G, days):
    """날마다 가드 통과 종목 수익의 1 · 99% 로 자른 판(평균에만 쓴다)."""
    W = R.copy()
    for k in days:
        x = R[k, G[k]]
        lo, hi = np.nanpercentile(x, [1, 99])
        W[k] = np.clip(R[k], lo, hi)
    return W
