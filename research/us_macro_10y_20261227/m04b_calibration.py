# -*- coding: utf-8 -*-
"""m04b_calibration.py — '아무 정보 없는' 신호에 95% CI 와 섞기 검정이 얼마나 자주 유의라고 하는지(모의실험).
결과 열은 실제가 아니라 만든 자료: 변동성이 뭉치는 일수익(GARCH 모양)에서 겹치는 20세션 수익·급락 표시를 만든다. 신호는 실제 감지기 열.
  null1: 신호와 독립인 자료.  null2: 신호가 켜졌을 때 변동성만 2배이고 평균 수익은 같은 자료(수익 D 의 참값 0)."""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import m03_signals as G, m04_stats as T
IDS = ["A01", "A04", "A05", "A07", "A08", "A10", "A13", "A17", "B02", "B05"]


def sim(a):
    k, s, null, seed, reps = a
    r = np.random.default_rng(seed); n = len(s); hit = np.zeros(4); nn = 0
    for q in range(reps):
        z = r.standard_t(6, n + 300) / np.sqrt(1.5); h = 1.; e = np.empty(n + 300)
        for i in range(n + 300):
            e[i] = np.sqrt(h) * z[i]; h = .03 + .09 * e[i] ** 2 + .88 * h
        e = e[300:] * .011
        if null == 2:
            e = e * np.where(np.r_[0, 0, s[:-2]] == 1, 2, 1)
        c = np.r_[0, np.cumsum(e)]
        m = n - 21; y = np.exp(c[21:21 + m] - c[1:1 + m]) - 1; ss = s[:m]
        pth = np.min(np.stack([c[1 + j:1 + j + m] - c[1:1 + m] for j in range(1, 21)]), axis=0); t = (pth <= np.log(.95)).astype(float)
        for j, yy in enumerate((y, t)):
            if j == 1 and null == 2:
                continue
            d, _, _ = T.boot(ss, yy, B=600, seed=int(r.integers(1 << 30))); lo, hi = T.ci(d)
            hit[2 * j] += lo > 0 or hi < 0; hit[2 * j + 1] += T.shift_p(ss, yy)[0] < .05
    return k, null, reps, *(hit / reps)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    X = G.load(); S = G.signals(X, G.features(X))
    jobs = [(k, S[k].dropna().to_numpy(), nu, 100 * i + nu + 1000 * p, 40) for i, k in enumerate(IDS) for nu in (1, 2) for p in range(5)]
    with ProcessPoolExecutor(12) as ex:
        R = pd.DataFrame(ex.map(sim, jobs), columns="id null reps ret_ci ret_shift crash_ci crash_shift".split())
    R = R.groupby(["id", "null"]).agg(reps=("reps", "sum"), ret_ci=("ret_ci", "mean"), ret_shift=("ret_shift", "mean"), crash_ci=("crash_ci", "mean"), crash_shift=("crash_shift", "mean")).reset_index()
    R.loc[R.null == 2, ["crash_ci", "crash_shift"]] = np.nan
    R.to_csv(G.OUT / "10_test_calibration.csv", index=False); print(R.round(3).to_string()); print(R.groupby("null").mean(numeric_only=True).round(3))
