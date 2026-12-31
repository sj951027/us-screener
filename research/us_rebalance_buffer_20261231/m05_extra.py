# -*- coding: utf-8 -*-
"""m05_extra.py — 결과를 본 뒤 보고서 검토에서 요청된 참고값(판정 없음, 다중비교 미보정). out/extra.txt
버퍼 없는 교체 주기별 차이 · 왕복 0.5% 구간 · 같은 5세션끼리의 버퍼 차이 · 끝날의 낙폭 · 큰 등락의 거래량 · 도중에 끊긴 종목."""
import os
import pickle
from pathlib import Path

import numpy as np

import lib_data as LD
import lib_sim as LS
import lib_stats as T

O = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s); O.append(s)
Z = pickle.load(open(Path(os.environ["PX_CACHE"]) / "runs_drift.pkl", "rb")); R, NS = Z["R"], (5, 10, 20, 50)
d = LD.Data(log); C2, C5 = LS.COSTS.index(0.002), LS.COSTS.index(0.005)
def row(pairs, c):
    X = np.stack([R[a]["ret"][:, c] - R[b]["ret"][:, c] for a, b in pairs], 1); q = T.ci(X, 1) * 25200
    return " · ".join(f"{X[:, i].mean() * 25200:+.1f} [{q[i, 0]:+.1f}, {q[i, 1]:+.1f}]" for i in range(len(pairs))), int(((q[:, 0] > 0) | (q[:, 1] < 0)).sum())
log("\n[버퍼 없음(k=1): 주기 P − 20세션, %p/년, N=5 · 10 · 20 · 50. 매일은 시작일이 1벌뿐]")
for c, t in ((C2, "0.2%"), (C5, "0.5%")):
    for P in (1, 5, 10, 40, 60):
        log(f"왕복 {t} P={P:<3}", row([((N, 1, P), (N, 1, 20)) for N in NS], c)[0])
log("\n[판정 칸 24개를 왕복 0.5% 로]"); z = 0
for k, P in ((2, 20), (3, 20), (2, 5), (3, 5), (1, 40), (1, 60)):
    s, n = row([((N, k, P), (N, 1, 20)) for N in NS], C5); z += n; log(f"k={k} P={P:<3}", s)
log("95% 구간이 0 을 포함하지 않는 칸:", z)
log("\n[같은 5세션끼리: 버퍼 − 버퍼 없음, 왕복 0.2%]")
for k in (2, 3):
    log(f"k={k}", row([((N, k, 5), (N, 1, 5)) for N in NS], C2)[0])
log("\n[끝날(20261230)의 전고점 대비 낙폭 — 기준 규칙, 시작일별 일수익 평균으로 만든 경로]")
def under(nav):
    pk = np.maximum.accumulate(nav); u = nav < pk; run = best = 0
    for x in u:
        run = run + 1 if x else 0; best = max(best, run)
    return nav[-1] / pk[-1] - 1, int(np.argmax(nav)), best
D = d.D[d.k0 + 1:]
for name, r in [(f"N={N}", R[(N, 1, 20)]["ret"][:, C2]) for N in NS] + [("S&P 500", d.spx[d.k0 + 2:] / d.spx[d.k0 + 1:-1] - 1), ("유니버스 EW", d.ew[d.k0 + 2:])]:
    e, i, b = under(np.r_[1, np.cumprod(1 + r)]); log(f"{name}: 끝날 {e:+.1%} · 최고점 {D[i]} · 전고점 아래 최장 {b}거래일")
log("\n[250위 안 종목 중 끝까지 봉이 없는 것]")
last = np.array([np.flatnonzero(d.has[:, j]).max() for j in range(len(d.syms))]); top = (d.rank[d.k0:] <= 250).any(0); g = np.flatnonzero(top & (last < len(d.D) - 1))
log(f"250위 안에 든 적 있는 종목 {top.sum():,} · 끊긴 종목 {len(g)}:", " · ".join(f"{d.syms[j]} {d.D[last[j]]}" for j in sorted(g, key=lambda x: last[x])))
log("\n[하루 +60% 초과 · −45% 미만 종목의 그날 거래량 ÷ 앞 20거래일 평균]")
c, w = LD.ro("us_ohlcv.db"), []
for b in (LD.OUT / "blind.txt").read_text(encoding="utf-8").split("건]")[1].strip().split(" · "):
    day, s, x = b.split()
    v = [q or 0 for q, in c.execute("SELECT volume FROM daily_ohlcv WHERE symbol=? AND date<=? ORDER BY date DESC LIMIT 21", (s, day))]
    w.append((v[0] / max(np.mean(v[1:]), 1), f"{day} {s} {x} {v[0] / max(np.mean(v[1:]), 1):.1f}배"))
log(f"{len(w)}건 · 가장 낮은 배수 {min(w)[0]:.1f}:", " · ".join(x for _, x in sorted(w)))
(LD.OUT / "extra.txt").write_text("\n".join(O), encoding="utf-8")
