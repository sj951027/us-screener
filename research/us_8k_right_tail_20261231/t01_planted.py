# -*- coding: utf-8 -*-
"""t01_planted.py — 수익을 열기 전 시험: 봉이 있는 자리와 거래량은 그대로 두고 가격만 난수로 바꾼 뒤, 1.01(AK) 신호의 1/8 에 진입 5거래일 뒤 +80% 를 심는다.
사용: PX_CACHE=<폴더> 로 m02_scan.py --dry 를 돌려 px.npz 를 만든 뒤
      python t01_planted.py <px.npz 폴더> <정본 DB 폴더>
      SYNTHETIC=1 PX_CACHE=<폴더>/syn_tail OUT_DIR=<폴더>/syn_tail python m02_scan.py <정본 DB 폴더>     → verdict.csv (out/planted_verdict.csv 가 그 결과)"""
import sys
from pathlib import Path

import numpy as np

import lib_ev

base, src = Path(sys.argv[1]), sys.argv[2]
z = dict(np.load(base / "px.npz"))
C, D, sj = z["C"], z["D"], {s: j for j, s in enumerate(z["syms"].tolist())}
rng = np.random.default_rng(1)
nd, ns = C.shape
vol = np.exp(rng.normal(np.log(.025), .5, ns))
X = 30 * np.exp(np.cumsum(rng.normal(0, 1, (nd, ns)) * vol - vol ** 2 / 2, 0))
tk = lib_ev.tickers(src, sj)
for k, (cik, a) in enumerate(lib_ev.signals(src)["AK"]):
    i = np.searchsorted(D, a, side="right")
    if k % 8 == 0 and i + 5 < nd:
        for j in tk.get(cik, ()):
            X[i + 5:, j] *= 1.8
z["C"] = np.where(np.isnan(C), np.nan, X)
out = base / "syn_tail"
out.mkdir(exist_ok=True)
np.savez(out / "px.npz", **z)
