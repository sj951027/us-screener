# -*- coding: utf-8 -*-
"""m02_blind.py — 수익 방향을 보지 않는 사전 점검: 교체율 · 비용 절감 · 짝 차이의 흔들림(평균을 뺀 표준편차)과 그로부터 잡을 수 있는 크기. out/blind.txt"""
import os
import pickle
from pathlib import Path

import numpy as np

import lib_data as LD

d = LD.Data()
O = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s); O.append(s)

Z = pickle.load(open(Path(os.environ["PX_CACHE"]) / "runs_drift.pkl", "rb"))
R, n = Z["R"], len(Z["dates"])
log(f"일수익 {n}일 {Z['dates'][0]} ~ {Z['dates'][-1]} · 첫 앵커 보유율 {d.cov:.1%} · 환율 결측 {np.isnan(d.fx[d.k0:]).sum()}")
log("\n[연 교체율(편도, 배) — 어긋남 평균]  k = M/N")
for N in (5, 10, 20, 50):
    for k in (1, 2, 3, 5):
        log(f"N={N:<3} k={k} " + "  ".join(f"P{P}: {R[(N, k, P)]['turn'].mean():5.2f}" for P in (1, 5, 10, 20, 40, 60)))
log("\n[판정 칸: 기준(k=1, P=20)과의 짝 차이 — 평균은 보지 않음]  흔들림 = 63일 블록 합의 표준오차를 연으로 환산(%p) · 비용 절감 = 교체율 차 × 왕복 0.2%")
for k, P in ((2, 20), (3, 20), (2, 5), (3, 5), (1, 40), (1, 60)):
    for N in (5, 10, 20, 50):
        x = R[(N, k, P)]["ret"][:, 1] - R[(N, 1, 20)]["ret"][:, 1]
        x = x - x.mean()
        b = [x[i:i + 63].sum() for i in range(0, n - 62, 21)]
        se = np.std(b, ddof=1) / np.sqrt(63) / np.sqrt(n) * 252 * 100
        dt = R[(N, 1, 20)]["turn"].mean() - R[(N, k, P)]["turn"].mean()
        log(f"k={k} P={P:<3} N={N:<3} 표준오차 {se:5.2f}  95% 로 잡히는 크기(1.96배) {1.96 * se:5.1f}  비용 절감 {dt * 0.2:+.2f}%p/년")
bad = []
ra = d.Aff[1:] / d.Aff[:-1] - 1
for k in range(d.k0 + 1, len(d.D)):
    j = np.flatnonzero((d.rank[max(d.k0, k - 60):k].min(0) <= 250) & ((ra[k - 1] > .6) | (ra[k - 1] < -.45)))
    bad += [f"{d.D[k]} {d.syms[x]} {ra[k - 1, x]:+.0%}" for x in j]
log(f"\n[하루 +60% 초과 · −45% 미만(직전 60세션 안에 250위 이내였던 종목) {len(bad)}건]", " · ".join(bad))
(LD.OUT / "blind.txt").write_text("\n".join(O), encoding="utf-8")
