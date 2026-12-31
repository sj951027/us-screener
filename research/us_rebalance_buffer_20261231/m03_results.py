# -*- coding: utf-8 -*-
"""m03_results.py — SPEC §5~7: 판정 칸 24개 · 전체 격자 · 종목 수 · 세금 · 순위대별 이후 수익. 결과는 out/. (m01_run.py 를 drift · even · recorded 로 먼저 돌린다)"""
import os
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

import lib_data as LD
import lib_sim as LS
import lib_stats as T

O = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s); O.append(s)
def show(df, f="{:+.2f}"):
    log(df.to_string(index=False, float_format=lambda x: f.format(x)))

RULES = [(2, 20), (3, 20), (2, 5), (3, 5), (1, 40), (1, 60)]
NS, KS, PS, C2 = (5, 10, 20, 50), (1, 2, 3, 5), (1, 5, 10, 20, 40, 60), LS.COSTS.index(0.002)
get = lambda k: pickle.load(open(Path(os.environ["PX_CACHE"]) / f"runs_{k}.pkl", "rb"))
Z = get("drift"); R, dates, n = Z["R"], np.array(Z["dates"]), len(Z["dates"])
RE, RR = get("even")["R"], get("recorded")["R"]
d = LD.Data(log); yrs = n / 252
h1 = np.arange(n) < n // 2
yr = np.array([x[:4] for x in dates])
sc = {s: i for i, s in enumerate(LS.SCEN)}
tx = lambda c, cap: sc[(c, float(cap), LS.TAX, True)] if (c, float(cap), LS.TAX, True) in sc else sc[(c, cap, LS.TAX, True)]
ann = lambda x: 100 * (np.asarray(x) ** (1 / yrs) - 1)            # 원화 총배수 → 연 %
D = lambda Q, N, k, P, c: Q[(N, k, P)]["ret"][:, c] - Q[(N, 1, 20)]["ret"][:, c]

cagr = lambda r: ann(r['nav'][:, -1, C2].astype(float) / r['nav'][:, 0, C2]).mean()      # 어긋남별 복리 연수익의 평균(달러)

# ── 1. 판정 칸 ───────────────────────────────────────────────
cells = [(k, P, N) for k, P in RULES for N in NS]
X = np.stack([D(R, N, k, P, C2) for k, P, N in cells], 1)
ci, (pq, nq) = T.ci(X, len(cells)) * 25200, T.p_quarter(X, dates)
rows = []
for i, (k, P, N) in enumerate(cells):
    x, base = X[:, i], R[(N, 1, 20)]
    est, (lo, hi, lb, hb) = x.mean() * 25200, ci[i]
    a, b = x[h1].mean() * 25200, x[~h1].mean() * 25200
    lab = ("통과" if lb > 0 and pq[i] < .05 and min(a, b) > 0 else "기움") if lo > 0 and pq[i] < .05 else "거꾸로" if hi < 0 and pq[i] < .05 else "근거 없음"
    r = dict(k=k, P=P, N=N, est=est, lo=lo, hi=hi, lob=lb, hib=hb, p_q=pq[i], label=lab, first=a, second=b, **{f"y{y}": x[yr == y].mean() * 25200 for y in ("2024", "2025", "2026")},
             **{f"cost{c * 100:.1f}": D(R, N, k, P, j).mean() * 25200 for j, c in enumerate(LS.COSTS)}, turn=R[(N, k, P)]["turn"].mean(), turn0=base["turn"].mean(),
             even=D(RE, N, k, P, C2).mean() * 25200, rec=D(RR, N, k, P, C2).mean() * 25200,
             live=D(RR, N, k, P, C2)[dates > '20260714'].mean() * 25200, comp=cagr(R[(N, k, P)]) - cagr(base))
    for cap in LS.CAPS:
        s = tx(0.002, cap)
        r[f"tax{cap // 10_000_000}천만"] = ann(R[(N, k, P)]["liq"][:, s]).mean() - ann(base["liq"][:, s]).mean()
    rows.append(r)
J = pd.DataFrame(rows); J.to_csv(LD.OUT / "judged_cells.csv", index=False, float_format="%.4f")
log(f"일수익 {n}일 {dates[0]} ~ {dates[-1]} · 분기 {nq}개 · 기준 = 같은 N 의 k=1(퇴출 = 진입 순위), P=20")
log("\n[판정 칸 — 기준과의 차이 %p/년, 왕복 0.2% 뒤]"); show(J[["k", "P", "N", "est", "lo", "hi", "lob", "hib", "p_q", "label", "first", "second", "y2024", "y2025", "y2026"]])
log("\n[같은 칸 — 비용별 · 민감도 · 양도세 뒤(전량 매도 기준, 왕복 0.2%)]"); show(J[["k", "P", "N", "turn", "turn0"] + [c for c in J if c.startswith(("cost", "even", "rec", "live", "comp", "tax"))]])
tcol = [c for c in J if c.startswith("tax")]
grade = {}
for (k, P), g in J.groupby(["k", "P"], sort=False):
    good = g[(g.label == "통과") & (g[tcol].min(axis=1) > 0) & (g.even > 0) & (g.rec > 0)]
    big = g[g.N >= 20]
    grade[(k, P)] = "채택 후보" if len(good) and (g.est > 0).all() else "닫음" if not g.label.isin(["통과", "기움"]).any() and (big.hib < 1.0).all() else "보류"
log("\n[규칙 등급]", grade)
final = "채택 후보(교체 규칙 개선)" if "채택 후보" in grade.values() else "닫음" if set(grade.values()) == {"닫음"} else "보류"
log("[전체 결론]", final)

# ── 2. 격자 전체 ─────────────────────────────────────────────
rows = []
for (N, k, P), r in R.items():
    nav = r["nav"][:, :, C2].astype(float); q = nav[:, -1] / nav[:, 0]; rr = nav[:, 1:] / nav[:, :-1] - 1
    mdd = (nav / np.maximum.accumulate(nav, axis=1) - 1).min(1)
    w = dict(N=N, k=k, P=P, 어긋남=len(q), 교체율=r["turn"].mean(), 바꾼수=r["swaps"].mean(), 연수익=ann(q).mean(), 연수익_최저=ann(q).min(), 연수익_최고=ann(q).max(),
             변동성=100 * (rr.std(1, ddof=1) * 252 ** .5).mean(), 최대낙폭=100 * mdd.mean(), 최대낙폭_최악=100 * mdd.min(), 최대비중=100 * r["maxw"].mean(),
             **{f"차이{c * 100:.1f}": D(R, N, k, P, j).mean() * 25200 for j, c in enumerate(LS.COSTS)})
    for c in LS.COSTS[1:]:
        s0 = sc[(c, 1e8, 0.0, True)]
        w[f"원화세전{c * 100:.1f}"] = ann(r["pre"][:, s0]).mean()
        for cap in LS.CAPS:
            s = tx(c, cap); m = f"{c * 100:.1f}_{cap // 10_000_000}천만"
            w[f"세후{m}"], w[f"세후보유{m}"], w[f"낸세금{m}"] = ann(r["liq"][:, s]).mean(), ann(r["hold"][:, s]).mean(), 100 * r["taxp"][:, s].mean()
    rows.append(w)
G = pd.DataFrame(rows); G.to_csv(LD.OUT / "grid.csv", index=False, float_format="%.4f")
log("\n[격자 — 달러 · 왕복 0.2% 뒤(첫 매수 · 마지막 매도 비용 제외) · 세전]"); show(G[["N", "k", "P", "교체율", "연수익", "연수익_최저", "연수익_최고", "변동성", "최대낙폭", "최대낙폭_최악", "최대비중", "차이0.0", "차이0.2", "차이0.5"]], "{:.2f}")
log("\n[양도세 — 원화 연수익 %, 전량 매도 기준]"); show(G[G.P.isin([5, 20, 60]) & G.k.isin([1, 2, 3])][["N", "k", "P", "원화세전0.2"] + [f"세후0.2_{c // 10_000_000}천만" for c in LS.CAPS] + ["세후보유0.2_10천만", "세후0.5_3천만", "세후0.5_10천만"]], "{:.2f}")
log("\n[해마다 확정 손익(원금 대비 %, 1억 · 0.2%) — 2026 은 끝날 전량 매도 포함]")
for N in NS:
    for k, P in [(1, 20)] + RULES:
        g = 100 * R[(N, k, P)]["G"][:, tx(0.002, 1e8)].mean(0); log(f"N={N:<3}k={k} P={P:<3}", "  ".join(f"{y} {v:+.1f}" for y, v in zip(("2024", "2025", "2026"), g)))

# ── 3. 종목 수(참고) ──────────────────────────────────────────
pairs = [(N, k, P) for k, P in [(1, 20), (2, 20), (3, 20)] for N in (5, 10, 20)]
Y = np.stack([R[(N, k, P)]["ret"][:, C2] - R[(50, k, P)]["ret"][:, C2] for N, k, P in pairs], 1)
c = T.ci(Y, len(pairs)) * 25200; p, _ = T.p_quarter(Y, dates)
log("\n[종목 수: N − 50종목, %p/년(산술), 왕복 0.2% 뒤 — 판정 없음]")
NC = pd.DataFrame([dict(N=N, k=k, P=P, est=Y[:, i].mean() * 25200, lo=c[i, 0], hi=c[i, 1], p_q=p[i]) for i, (N, k, P) in enumerate(pairs)]); show(NC); NC.to_csv(LD.OUT / "n_compare.csv", index=False, float_format="%.4f")

# ── 4. 견줌 ─────────────────────────────────────────────────
sp, ew = d.spx[d.k0 + 2:] / d.spx[d.k0 + 1:-1] - 1, d.ew[d.k0 + 2:]
log(f"\n[견줌] S&P 500 지수(배당 없음) 연 {ann(np.prod(1 + sp)):.1f}% · 유니버스 동일가중(매일 맞춤 · 1/99% 자름 · 비용 없음) 연 {ann(np.prod(1 + ew)):.1f}%(안 자르면 {ann(np.prod(1 + d.ewr[d.k0 + 2:])):.1f}%) · 원/달러 {d.fx[d.k0 + 1]:.0f} → {d.fx[-1]:.0f}")
B = np.stack([R[(N, 1, 20)]["ret"][:, C2] - z for N in NS for z in (sp, ew)], 1); c = T.ci(B, 8) * 25200
for i, (N, z) in enumerate([(N, z) for N in NS for z in ("S&P 500", "유니버스 EW")]):
    log(f"기준 규칙 N={N:<3} − {z}: {B[:, i].mean() * 25200:+.1f} [{c[i, 0]:+.1f}, {c[i, 1]:+.1f}] %p/년")

# ── 5. 순위대별 이후 수익(참고) ─────────────────────────────────
E = [(1, 5), (6, 10), (11, 20), (21, 50), (51, 100), (101, 150), (151, 250)]
log("\n[순위대별 다음 20 · 60세션 수익 − 1~50위 평균(%p, 배당 포함, 그 앵커 1~250위의 1 · 99% 로 자름) — 참고]")
rows = []
for h in (20, 60):
    M = []
    for k in range(d.k0, len(d.D) - 1 - h):
        o = d.order[k, :250]
        x = np.where(d.has[k + 1, o], d.Aff[k + 1 + h, o] / d.Aff[k + 1, o] - 1, np.nan)
        x = np.clip(x, *np.nanpercentile(x, [1, 99]))
        M.append([np.nanmean(x[a - 1:b]) - np.nanmean(x[:50]) for a, b in E])
    M = np.array(M); c = T.ci(M, len(E)) * 100
    for i, (a, b) in enumerate(E):
        rows.append(dict(보유=h, 순위=f"{a}~{b}", 앵커=len(M), est=M[:, i].mean() * 100, lo=c[i, 0], hi=c[i, 1]))
W = pd.DataFrame(rows); show(W); W.to_csv(LD.OUT / "rank_buckets.csv", index=False, float_format="%.4f")
pd.DataFrame({"date": dates, "SPX": sp, "EW": ew, **{f"N{N}_k{k}_P{P}": R[(N, k, P)]["ret"][:, C2] for N in NS for k, P in [(1, 20)] + RULES}}).to_csv(LD.OUT / "daily_returns.csv", index=False, float_format="%.6f")
(LD.OUT / "results_log.txt").write_text("\n".join(O), encoding="utf-8")
