# -*- coding: utf-8 -*-
"""m02_types.py — SPEC §4~5: 종류별 지뢰율 · 우측 꼬리 · 초과수익(같은 날 · 같은 모집단의 보통주 대비). → out/types.csv · years.csv · mines.csv · types_log.txt"""
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from lib_data import OUT, TYPES, Data, groups
from lib_ret import HS, LOSS, WIN, returns, winsor
from lib_stats import ci, ci_symbol

BLIND = "--blind" in sys.argv                                      # 종목 자리를 섞어 결과를 가린 채 코드만 돌려 본다(파일은 쓰지 않는다)
def run(h):
    X = Data()
    com, g, ref = groups(X)
    allg = {**g, **ref}
    pops = {"가드 통과": X.G, "상위 200": X.rank <= 200, "상위 50": X.rank <= 50}
    sh = np.random.default_rng(1).permutation(X.ns) if BLIND else None
    yr = np.array([d[:4] for d in X.D])
    rows, yrs, mines = [], [], []
    days = np.arange(X.k0, X.nd - 1 - h)
    R, J = returns(X, h, sh)
    W = winsor(R, X.G, days)
    ok = ~np.isnan(R)
    S = {"L": np.where(ok, R <= LOSS, np.nan), "W": np.where(ok, R >= WIN, np.nan), "x": R, "xw": W}
    for pn, P in pops.items():
        if pn == "가드 통과":                                      # 참고: 60일 변동성 5분위가 같은 보통주와의 비교
            Q = np.full(X.G.shape, -1, np.int8)
            for k in days:
                j = np.flatnonzero(X.G[k] & ~np.isnan(X.VOL[k]))
                Q[k, j] = np.argsort(np.argsort(X.VOL[k, j], kind="stable"), kind="stable") * 5 // len(j)
        for tag, use in (("주", ok), ("단차 뺌", ok & ~J)):
            c = P & com & use
            base = {k: np.nansum(np.where(c, v, 0), 1)[days] / c.sum(1)[days] for k, v in S.items()}
            if tag == "주":
                r = dict(pop=pn, group="보통주", h=h, cut=tag, n_days=len(days), stock_days=int(c[days].sum()), n_symbols=int(c[days].any(0).sum()))
                for k, v in S.items():
                    r[f"{k}_rate"] = np.nansum(np.where(c, v, 0)[days]) / c[days].sum()
                r["L_symbols"], r["W_symbols"] = (int((c & (S[k] == 1))[days].any(0).sum()) for k in "LW")
                rows.append(r)
            for gn, m in allg.items():
                q = (P & m & use)[days]
                n = q.sum(1).astype(float)
                if not n.any():
                    continue
                r = dict(pop=pn, group=gn, h=h, cut=tag, n_days=int((n > 0).sum()), stock_days=int(n.sum()), n_symbols=int(q.any(0).sum()))
                for k, v in S.items():
                    z = np.where(q, np.nan_to_num(v[days]), 0)
                    d = np.where(q, z - base[k][:, None], 0)
                    num = d.sum(1)
                    r[f"{k}_rate"], r[f"{k}_base"], r[f"{k}_diff"] = z.sum() / n.sum(), (base[k] * n).sum() / n.sum(), num.sum() / n.sum()
                    r[f"{k}_lo"], r[f"{k}_hi"], r[f"{k}_blo"], r[f"{k}_bhi"] = ci(num, n, 10)
                    r[f"{k}_slo"], r[f"{k}_shi"] = ci_symbol(d.sum(0), q.sum(0).astype(float))
                    if r["n_symbols"] < 10 or r["n_days"] < 63:      # 몇 종목뿐인 칸의 구간은 뜻이 없다
                        for e in ("lo", "hi", "blo", "bhi", "slo", "shi"):
                            r[f"{k}_{e}"] = np.nan
                    if pn == "가드 통과" and tag == "주" and k != "x":
                        a = b_ = 0
                        for u in range(5):
                            cu, qu = (c & (Q == u))[days], q & (Q[days] == u)
                            m0 = np.where(cu, np.nan_to_num(v[days]), 0).sum(1) / np.maximum(cu.sum(1), 1)
                            a, b_ = a + np.where(qu, z - m0[:, None], 0).sum(1), b_ + qu.sum(1)
                        r[f"{k}_vdiff"] = a.sum() / b_.sum()
                        r[f"{k}_vlo"], r[f"{k}_vhi"] = ci(a, b_.astype(float))[:2]
                    if tag == "주":
                        for y in ("2024", "2025", "2026"):
                            t = yr[days] == y
                            if n[t].sum():
                                yrs.append(dict(pop=pn, group=gn, h=h, year=y, stat=k, stock_days=int(n[t].sum()), diff=num[t].sum() / n[t].sum()))
                r["L_symbols"], r["W_symbols"] = (int((q & (S[k][days] == 1)).any(0).sum()) for k in "LW")
                rows.append(r)
                if tag == "주" and gn in ("ADR", "LP·MLP", "우선주·채권형"):
                    hit = q & (S["L"][days] == 1)
                    for j in np.flatnonzero(hit.any(0)):
                        i = np.flatnonzero(hit[:, j])
                        mines.append(dict(pop=pn, group=gn, h=h, symbol=X.syms[j], type=TYPES[X.T[days[i[0]], j]], days=len(i), first=X.D[days[i[0]]], last=X.D[days[i[-1]]], worst=R[days[i], j].min()))
    return rows, yrs, mines, (X.D[X.k0], X.D[X.nd - 2 - h])


if __name__ == "__main__":
    with ProcessPoolExecutor(2) as ex:
        res = list(ex.map(run, HS))
    rows, yrs, mines = (sum((r[i] for r in res), []) for i in range(3))
    T = pd.DataFrame(rows)
    if BLIND:
        print("가림 점검 — 묶음의 구간 반폭(%p)만:")
        for k in ("L", "W", "xw"):
            T[k + "_half"] = (T[k + "_hi"] - T[k + "_lo"]) * 50
        print(T[(T.cut == "주") & (T.group != "보통주")][["pop", "group", "h", "stock_days", "n_symbols", "L_half", "W_half", "xw_half"]].to_string(index=False, float_format=lambda x: f"{x:.2f}"))
        sys.exit()
    T.to_csv(OUT / "types.csv", index=False, encoding="utf-8", float_format="%.6f", lineterminator="\n")
    pd.DataFrame(yrs).to_csv(OUT / "years.csv", index=False, encoding="utf-8", float_format="%.6f", lineterminator="\n")
    pd.DataFrame(mines).to_csv(OUT / "mines.csv", index=False, encoding="utf-8", float_format="%.4f", lineterminator="\n")
    with open(OUT / "types_log.txt", "w", encoding="utf-8", newline="\n") as f:
        f.write(f"신호일(첫 · 끝) 20일 {res[0][3]} · 60일 {res[1][3]}\n")
        f.write((T.set_index(["pop", "group", "h", "cut"]) * 1).to_string(float_format=lambda x: f"{x:.4f}") + "\n")
    print(T[T.cut == "주"][["pop", "group", "h", "stock_days", "n_symbols", "L_rate", "L_diff", "L_lo", "L_hi", "W_rate", "W_diff", "W_lo", "W_hi", "xw_diff", "xw_lo", "xw_hi", "x_diff"]].to_string(index=False, float_format=lambda x: f"{x * 100:.2f}"))
