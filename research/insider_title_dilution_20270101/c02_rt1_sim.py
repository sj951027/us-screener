# -*- coding: utf-8 -*-
"""c02_rt1_sim.py — RT-1 구간 추정과 검정력의 모의 점검(SPEC §C3). **실제 시세 · 수익을 하나도 읽지 않는다**(DB 를 열지 않는다).
모의 종목의 흔들림은 설계 문서에 이미 적힌 기준 비율(W60 3.88% · W120 2.29% · L60 4.08%)에, 묶음 공통 충격은 이미 적힌 부트스트랩 구간의 폭(DTC 상위 20% W60 [+0.46, +1.67], 약 1.9년)에 맞춘다.
사용: python c02_rt1_sim.py [벌 수=1600] [프로세스=8] → out/c02_rt1_sim.txt · c02_cover.csv · c02_power.csv"""
import csv
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy import stats

OUT = Path(__file__).resolve().parent / "out"
NS, A, H60, H120 = 2900, 144, 6, 12                 # 종목 · 앵커 · 60일 · 120일(걸음 = 앵커 간격 약 10거래일)
BASE = dict(W60=.0388, W120=.0229, L60=.0408)
MKT = .035                                          # 10거래일 시장 충격(가정)
DOWN, NDOF, SPREAD = .444, 5, .5                    # 고 DTC 중 잔고 감소 비율(C1) · 꼬리 두께(가정) · 종목 변동성의 로그 퍼짐(가정)
EFF = {"개발 값 그대로": (1.02, .77, -.50), "두 배": (2.04, 1.54, -1.0), "절반": (.51, .385, -.25), "효과 0": (0, 0, 0), "보통주 구성만(신호 없음)": (.32, .19, .34), "급등만(급락 같음)": (1.02, .77, 0)}
TILT = (.15, .47, -.62)                             # 3분위별 고 DTC 성향(36 · 49 · 15% 가 나오게 고른 값)
WIDTH = 1.21                                        # 적힌 95% 구간의 폭(%p)
B, ALPHA = 2000, .025                               # 재표본 · 97.5% 구간(설계 §9-1 의 8번: 후보 1 × 타깃 2)


def tdraw(rng, shape):
    return rng.standard_t(NDOF, shape).astype(np.float32) * np.float32(np.sqrt((NDOF - 2) / NDOF))


def panel(rng, par, c, steps):
    """→ 로그수익(걸음 × 종목), 고 DTC 표시, RT-1 표시"""
    mu, med, _, _ = par
    sg = (med * np.exp(SPREAD * rng.standard_normal(NS))).astype(np.float32)
    u, z, hi = rng.standard_normal(NS), rng.standard_normal(NS), np.zeros((steps, NS), bool)
    ter = rng.integers(0, 3, NS)                     # 거래대금 3분위. 묶음 안 비중을 C1 의 36 · 49 · 15% 에 맞춘다
    u = u + np.array(TILT)[ter]
    for t in range(steps):                          # 고 DTC 는 오래간다: 고정 성분 + AR(1). 유지율을 C1 의 72%(1앵커) · 56%(12앵커)에 맞춤
        z = .90 * z + np.sqrt(1 - .81) * rng.standard_normal(NS)
        x = np.sqrt(.62) * u + np.sqrt(.30) * z + np.sqrt(.08) * rng.standard_normal(NS)
        hi[t] = x > np.quantile(x, .8)
    e = tdraw(rng, (steps, NS))
    s = tdraw(rng, (steps, 1))
    e = np.where(np.vstack([hi[:1], hi[:-1]]), np.float32(np.sqrt(1 - c * c)) * e + np.float32(c) * s, e)      # 전 걸음에 고 DTC 였으면 이번 걸음의 공통 충격을 함께 받는다
    return sg, ter, mu + MKT * rng.standard_normal((steps, 1)).astype(np.float32) + sg * e, hi, hi & (rng.random((steps, NS)) < DOWN)


def rates(sg, ter, r, G, na, par):
    """앵커별 (묶음 비율, 유니버스 비율) — W60 · W120 · L60. 묶음 쪽에서 변동성 구성 차이(종목별 기대 적중률의 차이)를 빼 '효과 0' 의 참값을 0 으로 맞춘다"""
    cs = np.vstack([np.zeros((1, NS), np.float32), np.cumsum(r, axis=0)])
    f60, f120 = cs[H60:H60 + na] - cs[:na], cs[H120:H120 + na] - cs[:na]
    hit = {"W60": f60 >= np.log(1.5), "W120": f120 >= np.log(2.0), "L60": f60 <= np.log(.6)}
    grid, tab = par[2], par[3]
    out = {}
    for k, v in hit.items():
        p = np.interp(np.log(sg / par[1]), grid, tab[k])
        g, n = G[:na], G[:na].sum(1)
        pg = (v & g).sum(1) / n
        ctl = sum((g[:, ter == q].sum(1) / n) * (v[:, ter == q].mean(1) + (g[:, ter == q] @ p[ter == q]) / np.maximum(g[:, ter == q].sum(1), 1) - p[ter == q].mean()) for q in range(3))
        out[k] = (pg - ((g @ p) / n - p.mean()), v.mean(1), pg - ctl)                # 묶음 · 유니버스 · 3분위 대조군과의 차이
    return out


def calibrate():
    """→ (mu, med, 격자, 격자별 기대 적중률). mu · med 는 W60 · L60 에 맞추고 W120 은 따라 나온 값을 적는다(퍼짐 · 꼬리 · 시장은 가정)"""
    from scipy.optimize import minimize
    rng = np.random.default_rng(1)
    K = 60000
    n, e, m = rng.standard_normal(K), tdraw(rng, (12, K)), MKT * rng.standard_normal((12, K))
    E, Mk = np.cumsum(e, axis=0), np.cumsum(m, axis=0)

    def q(p, x):
        sg = np.exp(p[1] + x)
        r6, r12 = 6 * p[0] + Mk[5] + sg * E[5], 12 * p[0] + Mk[11] + sg * E[11]
        return dict(W60=(r6 >= np.log(1.5)).mean(), W120=(r12 >= np.log(2)).mean(), L60=(r6 <= np.log(.6)).mean())
    o = minimize(lambda p: sum((np.log(q(p, SPREAD * n)[k] + 1e-6) - np.log(BASE[k])) ** 2 for k in ("W60", "L60")), [0, np.log(.07)], method="Nelder-Mead", options=dict(maxiter=120))
    grid = np.linspace(-4 * SPREAD, 4 * SPREAD, 33)
    tab = [q(o.x, g) for g in grid]
    return float(o.x[0]), float(np.exp(o.x[1])), grid, {k: np.array([x[k] for x in tab]) for k in BASE}


def work(a):
    seed, n, par, c, na = a
    out, mix, keep = [], [], []
    for k in range(n):
        rng = np.random.default_rng([20270101, seed, k])
        sg, ter, r, hi, rt = panel(rng, par, c, na + H120)
        out.append([rates(sg, ter, r, g, na, par) for g in (rt, hi)])
        mix.append([(rt & (ter == q)).sum() / rt.sum() for q in range(3)])
        keep.append([np.mean([(x[t] & x[t + g]).sum() / x[t].sum() for t in range(na - 1)]) for x in (rt, hi) for g in (1, 2, 6, 12)])
    ret = np.r_[np.mean(mix, 0), np.mean(keep, 0)]
    return {(g, k, w): np.array([o[i][k][j] for o in out]) for i, g in enumerate(("RT1", "DTC")) for k in BASE for j, w in enumerate(("g", "u", "d"))}, ret


def run(pool, n, procs, par, c, na, off=0):
    parts = list(pool.map(work, [(off + i, n // procs, par, c, na) for i in range(procs)]))
    return {k: np.vstack([p[0][k] for p in parts]) for k in parts[0][0]}, np.mean([p[1] for p in parts], axis=0)


def weights(rng, n, b):
    """고정 난수로 만든 정상(stationary) 블록 부트스트랩의 가중치 행렬(B × n). b = 평균 블록 길이, 원형"""
    new = rng.random((B, n)) < 1 / b
    new[:, 0] = True
    st, ix = rng.integers(0, n, (B, n)), np.zeros((B, n), int)
    for j in range(n):
        ix[:, j] = np.where(new[:, j], st[:, j], (ix[:, j - 1] + 1) % n)
    W = np.zeros((B, n), np.float32)
    for j in range(n):
        W[np.arange(B), ix[:, j]] += 1
    return W / n


def lower_upper(D, W):
    m = D.astype(np.float32) @ W.T
    return np.quantile(m, [ALPHA / 2, 1 - ALPHA / 2], axis=1)


def calibrated(D, W, one=ALPHA / 2):
    """평균 − q × 부트스트랩 표준편차. q 는 앞 절반의 벌에서 한쪽 오경보가 명목(1.25%)이 되게 고른 값 → (하한, q). 평가는 뒤 절반으로 한다"""
    se, mu, h = (D.astype(np.float32) @ W.T).std(1, ddof=1), D.mean(1), len(D) // 2
    q = float(np.quantile(mu[:h] / se[:h], 1 - one))
    return mu - q * se, q


def batch_t(D, k):
    """겹침을 줄인 묶음 평균 t 구간: 시간순으로 k 묶음, 자유도 k−1"""
    M = np.stack([x.mean(1) for x in np.array_split(D, k, axis=1)], 1)
    h = stats.t.ppf(1 - ALPHA / 2, k - 1) * M.std(1, ddof=1) / np.sqrt(k)
    return M.mean(1) - h, M.mean(1) + h


def main():
    n, procs = int(sys.argv[1]) if len(sys.argv) > 1 else 1600, int(sys.argv[2]) if len(sys.argv) > 2 else 8
    only = sys.argv[3] if len(sys.argv) > 3 else None                  # main | bad — 나눠 돌릴 때
    suf = f"_{only}" if only else ""
    fh = open(OUT / f"c02_rt1_sim{suf}.txt", "w", encoding="utf-8", newline="\n")

    def say(*a):
        print(*a, flush=True)
        print(*a, file=fh)
    par = calibrate()
    say(f"모의 {n}벌 · 종목 {NS} · 앵커 최대 {A} · 맞춘 값 mu {par[0]:.4f} · 10일 변동성 중앙 {par[1]:.3f} · 퍼짐 {SPREAD} · 시장 {MKT}")
    with ProcessPoolExecutor(procs) as pool:
        say("묶음 공통 충격 c 를 고르는 표: 앵커 50개(약 1.9년) · 블록 6(W120 은 12) 95% 부트스트랩 구간의 평균 폭(%p). 적힌 값 DTC W60 1.21 · W120 1.44 · L60 1.34. 괄호 = 평균 차이의 참 표준편차")
        grid, g120 = {}, {}
        for c in (0, .15, .3, .45, .6):
            X, _ = run(pool, 480, procs, par, c, 50, 9000)
            sd, wd = {}, {}
            for g in ("DTC", "RT1"):
                for k in BASE:
                    dd = 100 * (X[g, k, "g"] - X[g, k, "u"])
                    q = np.quantile(dd.astype(np.float32) @ weights(np.random.default_rng(3), 50, 12 if k == "W120" else 6).T, [.025, .975], axis=1)
                    sd[g, k], wd[g, k] = dd.mean(1).std(ddof=1), (q[1] - q[0]).mean()
            grid[c], g120[c] = wd["DTC", "W60"], wd["DTC", "W120"]
            say(f"   c={c:.2f} · " + " · ".join(f"{g} {k} {wd[g, k]:.2f}({sd[g, k]:.2f})" for g in ("DTC", "RT1") for k in BASE))
        cs = sorted(grid)
        c0 = float(np.interp(WIDTH, [grid[c] for c in cs], cs))
        c1 = min(.95, 1.5 * c0)
        k120 = 1.44 / float(np.interp(c0, cs, [g120[c] for c in cs]))      # 모의의 W120 이 적힌 것보다 덜 흔들려 벗어난 정도를 키운다
        say(f"   → 주 c = {c0:.3f} (폭 1.21 에 맞춤) · 나쁜 경우 c = {c1:.3f} (1.5배) · W120 키움 {k120:.2f}배")
        cov, powr = [], []
        for tag, c in (("주", c0), ("나쁜 경우", c1)):
            if only and (only == "main") != (tag == "주"):
                continue
            X, ret = run(pool, n, procs, par, c, A, 0)
            say(f"\n== {tag}(c={c:.3f}) · 유니버스 비율 " + " · ".join(f"{k} {100 * X['RT1', k, 'u'].mean():.2f}%" for k in BASE))
            say(f"   묶음 점검(실측은 C1): RT-1 거래대금 하 · 중 · 상 {ret[0]:.0%} · {ret[1]:.0%} · {ret[2]:.0%}(36 · 49 · 15) · 1 · 2 · 6 · 12앵커 유지율 RT-1 " + " · ".join(f"{x:.0%}" for x in ret[3:7]) + "(36 · 33 · 30 · 26) · 고 DTC " + " · ".join(f"{x:.0%}" for x in ret[7:11]) + "(73 · 68 · 62 · 56)")
            Dm = {k: 100 * (X["RT1", k, "g"] - X["RT1", k, "u"]) for k in BASE}
            for k in Dm:
                say(f"   RT-1 {k} 효과 0 의 평균 차이 {Dm[k].mean():+.3f}%p(아래에서 뺌) · 앵커 하나의 표준편차 {Dm[k].std():.2f}%p")
                X["RT1", k, "g"] = X["RT1", k, "g"] - Dm[k].mean() / 100
                X["RT1", k, "d"] = X["RT1", k, "d"] - X["RT1", k, "d"].mean()
                Dm[k] = (Dm[k] - Dm[k].mean()) * (k120 if k == "W120" else 1)
                if k == "W120":
                    X["RT1", k, "d"] = X["RT1", k, "d"] * k120
            rng = np.random.default_rng(7)
            LU = {}
            say("   [점검 1] 97.5% 구간이 참값을 덮는 비율 / 한쪽 오경보(하한 > 0, 명목 1.25%)")
            for k in ("W60", "W120"):
                for m in (24, 48, 72, 96, 144):
                    line = []
                    for b in (1, 3, 6, 9, 12, 18, 24):
                        lo, hi = lower_upper(Dm[k][:, :m], weights(rng, m, b))
                        LU[k, m, f"b{b}"] = lo
                        cov.append(dict(case=tag, target=k, anchors=m, method=f"block{b}", cover=np.mean((lo <= 0) & (hi >= 0)), false_pos=np.mean(lo > 0)))
                        line.append(f"b{b} {100 * cov[-1]['cover']:.1f}/{100 * cov[-1]['false_pos']:.1f}")
                    q = max(3, m // (12 if k == "W60" else 24))
                    lo, hi = batch_t(Dm[k][:, :m], q)
                    LU[k, m, "t"] = lo
                    cov.append(dict(case=tag, target=k, anchors=m, method=f"batch_t{q}", cover=np.mean((lo <= 0) & (hi >= 0)), false_pos=np.mean(lo > 0)))
                    lo, q1 = calibrated(Dm[k][:, :m], weights(rng, m, 6 if k == "W60" else 12))
                    LU[k, m, "cal"] = lo
                    cov.append(dict(case=tag, target=k, anchors=m, method="calibrated", cover=float("nan"), false_pos=np.mean(lo[len(lo) // 2:] > 0)))
                    if k == "W60":
                        LU[k, m, "cal95"] = calibrated(Dm[k][:, :m], weights(rng, m, 6), .025)[0]
                    calq = f" · 보정 블록(표준편차의 {q1:.2f}배) 오경보 {100 * cov[-1]['false_pos']:.1f}"
                    cov[-1], cov[-2] = cov[-2], cov[-1]
                    say(f"      {k:4s} 앵커 {m:3d}: " + " · ".join(line) + f" · 묶음t({q}) {100 * cov[-1]['cover']:.1f}/{100 * cov[-1]['false_pos']:.1f}" + calq)
            say("   [점검 2] 판독 확률(%): (a) W60 하한>0 · (b) W120 하한>0 · (c) L60 배율≤1.0 · 모두 = (a)(b)(c) + 3분위 대조군 점추정>0 + 전반·후반 W60>0")
            for name, (e6, e12, el) in EFF.items():
                for m in (24, 48, 72, 96, 144):
                    Lg, Lu = X["RT1", "L60", "g"][:, :m].mean(1) + el / 100, X["RT1", "L60", "u"][:, :m].mean(1)
                    okc = Lg <= Lu
                    h = Dm["W60"][:, :m] + e6
                    okd = (100 * X["RT1", "W60", "d"][:, :m].mean(1) + e6 > 0) & (100 * X["RT1", "W120", "d"][:, :m].mean(1) + e12 > 0) & (h[:, :m // 2].mean(1) > 0) & (h[:, m // 2:].mean(1) > 0)
                    for meth, ka, kb in (("설계 블록 6·12", "b6", "b12"), ("블록 12·24", "b12", "b24"), ("묶음 t", "t", "t"), ("보정 블록", "cal", "cal")):
                        a, b = LU["W60", m, ka] + e6 > 0, LU["W120", m, kb] + e12 > 0
                        okc, kd = Lg <= Lu, okd
                        if meth == "보정 블록":
                            a, b, okc, kd = (x[len(x) // 2:] for x in (a, b, okc, kd))
                        powr.append(dict(case=tag, effect=name, anchors=m, method=meth, a=a.mean(), b=b.mean(), c=okc.mean(), all=(a & b & okc & kd).mean(), ab=(a & b).mean()))
                    okc = Lg <= Lu
                    h2 = len(okc) // 2                    # 탐색(결과를 본 뒤 덧붙임, 판정에 안 씀): 주 타깃을 W60 하나로 줄이고 95% 보정 구간
                    a = LU["W60", m, "cal95"][h2:] + e6 > 0
                    d1 = ((100 * X["RT1", "W60", "d"][:, :m].mean(1) + e6 > 0) & (h[:, :m // 2].mean(1) > 0) & (h[:, m // 2:].mean(1) > 0))[h2:]
                    powr.append(dict(case=tag, effect=name, anchors=m, method="W60 단독(보정 95%)", a=a.mean(), b=float("nan"), c=okc[h2:].mean(), all=(a & okc[h2:] & d1).mean(), ab=float("nan")))
                say(f"      {name:14s} " + " | ".join(f"{p['anchors']}개 a {100 * p['a']:.0f} b {100 * p['b']:.0f} c {100 * p['c']:.0f} 모두 {100 * p['all']:.1f}" for p in powr if p["case"] == tag and p["effect"] == name and p["method"] == "설계 블록 6·12"))
                say(f"      {'':12s} 모두(블록 12·24) " + " ".join(f"{p['anchors']}:{100 * p['all']:.1f}" for p in powr if p["case"] == tag and p["effect"] == name and p["method"] == "블록 12·24") + " · 모두(묶음 t) " + " ".join(f"{p['anchors']}:{100 * p['all']:.1f}" for p in powr if p["case"] == tag and p["effect"] == name and p["method"] == "묶음 t") + " · 모두(보정 블록) " + " ".join(f"{p['anchors']}:{100 * p['all']:.1f}" for p in powr if p["case"] == tag and p["effect"] == name and p["method"] == "보정 블록") + " · (탐색) W60 단독·보정 95% " + " ".join(f"{p['anchors']}:{100 * p['all']:.1f}" for p in powr if p["case"] == tag and p["effect"] == name and p["method"] == "W60 단독(보정 95%)"))
            say("   검정력 80% 에 필요한 효과(설계 블록, 배수 · 개발 값 = 1): " + " · ".join(f"{m}개 {need(LU, X, m)}" for m in (24, 48, 72, 96, 144)) + " | 보정 블록: " + " · ".join(f"{m}개 {need(LU, X, m, 'cal', 'cal')}" for m in (24, 48, 72, 96, 144)))
    for f, rows in ((f"c02_cover{suf}.csv", cov), (f"c02_power{suf}.csv", powr)):
        with open(OUT / f, "w", encoding="utf-8", newline="") as g:
            w = csv.DictWriter(g, list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows({k: f"{v:.4f}" if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    fh.close()


def need(LU, X, m, ka="b6", kb="b12"):
    """효과를 개발 값의 몇 배로 키워야 판독 확률이 80% 가 되나"""
    g, u = X["RT1", "L60", "g"][:, :m].mean(1), X["RT1", "L60", "u"][:, :m].mean(1)
    d = 100 * (X["RT1", "W60", "g"] - X["RT1", "W60", "u"])[:, :m]
    h = np.minimum(d[:, :m // 2].mean(1), d[:, m // 2:].mean(1))
    t6, t12 = 100 * X["RT1", "W60", "d"][:, :m].mean(1), 100 * X["RT1", "W120", "d"][:, :m].mean(1)
    for x in np.arange(0, 8.01, .1):
        ok = (LU["W60", m, ka] + 1.02 * x > 0) & (LU["W120", m, kb] + .77 * x > 0) & (g - .005 * x <= u) & (h + 1.02 * x > 0) & (t6 + 1.02 * x > 0) & (t12 + .77 * x > 0)
        if ok.mean() >= .8:
            return f"{x:.1f}배"
    return ">8배"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
