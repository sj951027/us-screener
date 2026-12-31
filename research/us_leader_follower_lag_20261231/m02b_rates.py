# -*- coding: utf-8 -*-
"""m02b_rates.py — 신호가 없는 가짜 달력(6거래일 간격으로 민 97개)에 판정 규칙을 그대로 적용해 잘못된 채택 · 닫음 비율을 센다 → out/rates.txt"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from lib_data import HS, NAMED, OUT, Panel
from lib_judge import judge, measure
from lib_stats import weights


def series(X):
    k = np.arange(X.k0, X.nd)
    D = np.array(X.D)[k]
    ym, mon = np.unique([d[:6] for d in D], return_inverse=True)
    EV = {g: X.events(g) for g in "AB"}
    S = {(en, h, g, kd): X.excess(R, nm)[k] for en in ("open", "close") for h in HS for R in [X.window(h, en)]
         for g in "AB" for kd, nm in (("지정군", NAMED[g]), ("규칙군", X.rule_group(g)))}
    F = pd.read_csv(OUT / "blind.csv").set_index(["진입", "보유", "군", "구분", "방향"]).sort_index()
    return S, {g: EV[g][k] for g in "AB"}, {(g, h): X.clean(EV[g], h)[k] for g in "AB" for h in HS}, F, D, mon


def one(a):
    s, (S, EV, CL, F, D, mon) = a
    V, G, tot = judge(measure(S, {g: np.roll(v, s) for g, v in EV.items()}, {q: np.roll(v, s) for q, v in CL.items()}, F, D, mon, weights(mon.max() + 1, 8000)))
    return tot, G.판정.tolist(), G.index.tolist()


if __name__ == "__main__":
    q = series(Panel())
    with ProcessPoolExecutor(8) as ex:
        R = list(ex.map(one, [(s, q) for s in range(15, len(q[4]) - 14, 6)]))
    t = f"가짜 달력 {len(R)}개\n전체 판정: {pd.Series([r[0] for r in R]).value_counts().to_dict()}\n"
    for i, nm in enumerate(R[0][2]):
        t += f"{nm}: {pd.Series([r[1][i] for r in R]).value_counts().to_dict()}\n"
    (OUT / "rates.txt").write_text(t, encoding="utf-8")
    print(t)
