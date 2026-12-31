# -*- coding: utf-8 -*-
"""m03_filters.py — SPEC §6: 그 종류를 유니버스에서 빼고 순위를 다시 매겨 채웠을 때 상위 50 · 200 의 평균 · 지뢰 · 우측 꼬리가 달라지나. → out/filters.csv"""
import sys

import numpy as np
import pandas as pd

from lib_data import OUT, Data, groups, rank_day
from lib_ret import HS, LOSS, WIN, returns, winsor
from lib_stats import ci

BLIND = "--blind" in sys.argv
X = Data()
com, g, ref = groups(X)
F = {**g, "우선주·채권형·펀드·신탁": g["우선주·채권형"] | ref["펀드·ETN"] | ref["신탁 지분"], "보통주만 남김": X.G & ~com}
S = np.log10(np.where(X.AMT > 0, X.AMT, 1))
TOP = {}
for fn, m in {"그대로": np.zeros_like(X.G), **F}.items():
    o = np.zeros((X.nd, 200), int)
    for k in range(X.k0, X.nd):
        o[k] = rank_day(X.M[k], X.U[k], S[k], X.G[k] & ~m[k])[:200]
    TOP[fn] = o
assert all((X.rank[k, TOP["그대로"][k]] == np.arange(1, 201)).all() for k in range(X.k0, X.nd))
sh = np.random.default_rng(1).permutation(X.ns) if BLIND else None
O4 = np.argsort(X.rank, axis=1, kind="stable")[:, :400]              # 그대로 순위의 앞 400 — 아래 간이 계산(백분위를 다시 매기지 않고 다음 순위로 채움)에 쓴다


def quick(ex, v, days, n):
    """ex(종목 표시)를 빼고 앞에서부터 n 개를 채운 목록의 날별 평균."""
    o = O4[days]
    keep = ~(ex[o] if ex.ndim == 1 else ex[days[:, None], o])
    keep &= np.cumsum(keep, 1) <= n
    x = np.where(keep, v[days[:, None], o], np.nan)
    return np.nanmean(x, 1)


top200 = (X.rank <= 200)
adr_j = np.flatnonzero((top200 & g["ADR"]).any(0))
cj = np.flatnonzero((top200 & com).any(0) & ~(top200 & g["ADR"]).any(0))
cnt = top200.sum(0)
cj = cj[np.argsort(cnt[cj], kind="stable")]
rng = np.random.default_rng(20270101)
SETS = []
for _ in range(200):                                              # 가짜 필터: ADR 과 상위 200 에 든 날 수가 비슷한 보통주로 짝을 지은 묶음
    e = np.zeros(X.ns, bool)
    for j in adr_j:
        p = np.searchsorted(cnt[cj], cnt[j]) + rng.integers(-15, 16)
        e[cj[np.clip(p, 0, len(cj) - 1)]] = True
    SETS.append(e)
rows, plc, loo = [], [], []
for h in HS:
    days = np.arange(X.k0, X.nd - 1 - h)
    R, _ = returns(X, h, sh)
    W = winsor(R, X.G, days)
    with np.errstate(invalid="ignore"):
        V = {"x": R, "xw": W, "L": np.where(np.isnan(R), np.nan, R <= LOSS), "W": np.where(np.isnan(R), np.nan, R >= WIN)}
    for n in (50, 200):
        def port(o, v):
            return np.nanmean(v[days[:, None], o[days, :n]], axis=1)
        b = {k: port(TOP["그대로"], v) for k, v in V.items()}
        b0, one = quick(np.zeros(X.ns, bool), R, days, n), np.ones(len(days))
        P = np.stack([quick(e, R, days, n) - b0 for e in SETS], 1)
        lo, hi = ci(P, np.ones_like(P), reps=2000)[:2]
        q = np.quantile(np.abs(P.mean(0)), .95)
        plc.append(dict(N=n, h=h, sets=len(SETS), false_alarm=((lo > 0) | (hi < 0)).mean(), abs95=q, half=((hi - lo) / 2).mean(), widen=max(1.0, q / ((hi - lo) / 2).mean())))
        a = X.G & g["ADR"]
        c_ = (a & (X.rank <= n))[days].sum(0)
        for j in [-1, *np.argsort(-c_, kind="stable")[:5]]:         # 가장 많이 든 5종목을 하나씩 필터에서 빼 본다
            ex = a.copy()
            if j >= 0:
                ex[:, j] = False
            loo.append(dict(N=n, h=h, kept=X.syms[j] if j >= 0 else "(없음)", days_in=int(c_[j]) if j >= 0 else 0, x_diff=(quick(ex, R, days, n) - b0).mean()))
        for fn in F:
            rep = np.mean([len(set(TOP[fn][k, :n]) - set(TOP["그대로"][k, :n])) for k in days])
            r = dict(filter=fn, N=n, h=h, days=len(days), replaced=rep)
            for k, v in V.items():
                d = port(TOP[fn], v) - b[k]
                r[f"{k}_base"], r[f"{k}_diff"] = b[k].mean(), d.mean()
                r[f"{k}_lo"], r[f"{k}_hi"], r[f"{k}_blo"], r[f"{k}_bhi"] = ci(d, np.ones(len(d)), 20)
            rows.append(r)
T = pd.DataFrame(rows)
if BLIND:
    T["half_x"] = (T.x_hi - T.x_lo) * 50
    print(T[["filter", "N", "h", "replaced", "half_x"]].to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    sys.exit()
for nm, q in (("filter_placebo", plc), ("filter_loo", loo)):
    pd.DataFrame(q).to_csv(OUT / f"{nm}.csv", index=False, encoding="utf-8", float_format="%.6f", lineterminator="\n")
    print(pd.DataFrame(q).to_string(index=False))
T.to_csv(OUT / "filters.csv", index=False, encoding="utf-8", float_format="%.6f", lineterminator="\n")
p = T.copy()
for c in p.columns[5:]:
    p[c] *= 100
print(p[["filter", "N", "h", "replaced", "x_base", "x_diff", "x_lo", "x_hi", "xw_diff", "xw_lo", "xw_hi", "L_base", "L_diff", "L_lo", "L_hi", "W_diff", "W_lo", "W_hi"]].to_string(index=False, float_format=lambda x: f"{x:.2f}"))
