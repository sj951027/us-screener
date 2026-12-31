# -*- coding: utf-8 -*-
"""m01_run.py — 모든 규칙을 굴려 PX_CACHE/runs_<판>.pkl 에 남긴다. 수익은 출력하지 않는다. 인자: drift | even | recorded"""
import os
import pickle
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import lib_data as LD
import lib_sim as LS

NS, KS, PS = (5, 10, 20, 50), (1, 2, 3, 5), (1, 5, 10, 20, 40, 60)


def offs(P):
    """시작 어긋남 최대 20개(고르게). 1 ~ P."""
    return sorted({int(round(x)) for x in np.linspace(1, P, min(P, 20))})


def work(a):
    kind, N, k = a
    S = LS.Sim(LD.Data(log=lambda *x: None, recorded=kind == "recorded"))
    r = {}
    for P in PS:
        x = [S.run(N, N * k, P, o, reweight=kind == "even") for o in offs(P)]
        nav = np.stack([y.pop("nav") for y in x])                 # 어긋남 × 날 × 비용
        ret = nav[:, S.d.k0 + 2:] / nav[:, S.d.k0 + 1:-1] - 1
        r[(N, k, P)] = dict(ret=ret.mean(0), nav=nav[:, S.d.k0 + 1:].astype(np.float32), **{q: np.array([y[q] for y in x]) for q in x[0]})
    return r


if __name__ == "__main__":
    kind, t0 = sys.argv[1], time.time()
    d = LD.Data()                                                 # 캐시를 먼저 만든다
    with ProcessPoolExecutor(8) as ex:
        R = {k: v for r in ex.map(work, [(kind, N, k) for N in NS for k in KS]) for k, v in r.items()}
    pickle.dump(dict(R=R, dates=d.D[d.k0 + 2:], scen=LS.SCEN), open(Path(os.environ["PX_CACHE"]) / f"runs_{kind}.pkl", "wb"))
    print(f"{kind}: 규칙 {len(R)}개 · {time.time() - t0:.0f}초")
