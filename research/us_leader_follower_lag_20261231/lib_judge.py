# -*- coding: utf-8 -*-
"""lib_judge.py — 한 달력(진짜 또는 민 것)에 대한 표(measure)와 판정(judge). SPEC §5 · §7."""
import numpy as np
import pandas as pd

from lib_data import HS
from lib_stats import boot, ci, month_sums

COST, COST2, M = 0.0020, 0.0050, 16
WORTH = {1: 0.0030, 3: 0.0050, 5: 0.0070, 10: 0.0100}
SIDE = {"상승": 1, "하락": -1}


def pt(x, e, side, keep=None):
    """점추정만: 사건일 평균, 평소와의 차이, 사건일 수."""
    k = np.ones(len(x), bool) if keep is None else keep
    a, b = x[(e == side) & k], x[(e == 0) & k]
    a, b = a[~np.isnan(a)], b[~np.isnan(b)]
    return (a.mean(), a.mean() - b.mean(), len(a)) if len(a) else (np.nan, np.nan, 0)


def measure(S, EV, CL, F, D, mon, W):
    """S[진입, 보유, 군, 구분] = 날별 초과수익, EV[군] = 사건, CL[군, 보유] = 깨끗한 평소. d = 평소 대비, c = 깨끗한 평소 대비."""
    rows, y = [], D < "20260101"
    for (en, h, g, kind), x in S.items():
        for nm, side in SIDE.items():
            f = F.loc[(en, h, g, kind, nm)]
            E = month_sums(x, EV[g] == side, mon)
            px, pd_, xs, ds = boot(E, month_sums(x, EV[g] == 0, mon), W)
            _, pc, _, cs = boot(E, month_sums(x, CL[g, h], mon), W)
            r = dict(진입=en, 보유=h, 군=g, 구분=kind, 방향=nm, n=int(E[:, 1].sum()), 달=int((E[:, 1] > 0).sum()), x=px, d=pd_, c=pc, 평소=px - pd_)
            for a, p, s, fa in (("x", px, xs, f.f_x), ("d", pd_, ds, f.f_d), ("c", pc, cs, f.f_c)):
                r[f"{a}_lo"], r[f"{a}_hi"] = ci(p, s)
                r[f"{a}_wlo"], r[f"{a}_whi"] = ci(p, s, fa)
                r[f"{a}_blo"], r[f"{a}_bhi"] = ci(p, s, fa, M)
            r["x_2425"], r["d_2425"], r["n_2425"] = pt(x, EV[g], side, y)
            r["x_2026"], r["d_2026"], r["n_2026"] = pt(x, EV[g], side, ~y)
            b = [pt(x, EV[g], side, mon != m)[:2] for m in range(len(W[0])) if E[m, 1]]
            for j, a in enumerate("xd"):
                r[f"{a}_빼기최소"], r[f"{a}_빼기최대"] = min(q[j] for q in b), max(q[j] for q in b)
            rows.append(r)
    return pd.DataFrame(rows)


def judge(T):
    """판정 16칸(매수) + 참고 8칸(하락 뒤 공매도, 채택 · 닫음 표시 없음)."""
    I, V = T.set_index(["진입", "보유", "군", "구분", "방향"]).sort_index(), []
    for g in "AB":
        for tr, nm, sg in (("상승 뒤 매수", "상승", 1), ("하락 뒤 매수", "하락", 1), ("(참고) 하락 뒤 공매도", "하락", -1)):
            for h in HS:
                a, b, c = (I.loc[(en, h, g, kd, nm)] for en, kd in (("open", "지정군"), ("open", "규칙군"), ("close", "지정군")))
                lo, hi = (lambda p: a[f"{p}lo"], lambda p: a[f"{p}hi"]) if sg > 0 else (lambda p: -a[f"{p}hi"], lambda p: -a[f"{p}lo"])
                r = dict(군=g, 거래=tr, 보유=h, n=a.n, 달=a.달, 순초과_02=100 * (sg * a.x - COST), 하=100 * (lo("x_w") - COST), 상=100 * (hi("x_w") - COST),
                         순초과_05=100 * (sg * a.x - COST2), 평소대비=100 * sg * a.d, d하=100 * lo("d_w"), d상=100 * hi("d_w"),
                         깨끗한평소대비=100 * sg * a.c, c하=100 * lo("c_w"), c상=100 * hi("c_w"))
                if sg > 0:
                    ok = lambda x, d: x - COST > 0 and d > 0
                    cond = {"①보정하한-0.2%": a.x_blo - COST > 0, "②95%하한-0.5%": a.x_wlo - COST2 > 0, "③평소대비보정하한": a.d_blo > 0, "④규칙군": ok(b.x, b.d),
                            "⑤종가진입": ok(c.x, c.d), "⑥두기간": ok(a.x_2425, a.d_2425) and ok(a.x_2026, a.d_2026),
                            "⑦한달빼기·건수": ok(a.x_빼기최소, a.d_빼기최소) and a.n >= 20 and a.달 >= 8}
                    r |= {**cond, "채택": all(cond.values()), "닫음": max(a.d_whi, a.c_whi) - COST < WORTH[h], "닫음기준": 100 * (WORTH[h] + COST)}
                V.append(r)
    V = pd.DataFrame(V)
    G = V[V.채택.notna()].groupby(["군", "거래"], sort=False).agg(채택=("채택", "any"), 닫음=("닫음", "all"))
    G["판정"] = np.where(G.채택, "채택 후보", np.where(G.닫음, "닫음", "보류"))
    return V, G, "채택 후보" if G.채택.any() else "닫음" if G.닫음.all() else "보류(표본 부족)"
