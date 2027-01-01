# -*- coding: utf-8 -*-
"""s02_sim.py — RT-1 개정안의 오경보와 판독 확률(CRITERIA.md). **DB 를 열지 않는다 · 실제 수익 없음.** 종목 모의 구조는 PR #26 의 c02_rt1_sim.py 와 같다(종목 수 · 퍼짐 · 꼬리 · 시장 충격은 가정).
사용: python s02_sim.py <main|bad|slow> [벌 수=3000] [프로세스=5] → out/sim_<이름>.npz(벌마다 앵커별 값, 커밋 안 함). 셋을 다 만든 뒤 python s02_sim.py report → out/s02_report.txt · s02_power.csv"""
import csv
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent / "out"
NS, A, H = 2900, 120, 6                       # 종목 · 앵커 최대 · 60거래일(걸음 = 앵커 간격 약 10거래일)
MU, MED, SPREAD, MKT, NDOF, DOWN = -.0108, .0834, .5, .035, 5, .444       # PR #26 이 기준 비율(W60 3.88% · L60 4.08%)에 맞춘 값
TILT = (.15, .47, -.62)
C0 = .321                                     # 공통 충격 — 적힌 구간 폭 1.21%p 에 맞춘 값(PR #26)
CASE = {"main": (C0, 0), "bad": (1.5 * C0, 0), "slow": (C0, .30)}         # (충격 크기, 그중 천천히 바뀌는 몫)
NSET, B = (48, 72, 96, 120), 2000
EFF = {"개발 값 그대로": (1.02, -.50), "보통주 몫을 최대로 뺌": (.70, -.84), "절반": (.51, -.25), "효과 0": (0, 0)}


def tdraw(rng, shape):
    return rng.standard_t(NDOF, shape).astype(np.float32) * np.float32(np.sqrt((NDOF - 2) / NDOF))


def expect(sg):
    """종목 변동성별 기대 적중률 — 묶음과 유니버스의 변동성 구성 차이를 빼는 데 쓴다"""
    rng = np.random.default_rng(1)
    e, m = tdraw(rng, (H, 60000)).sum(0), MKT * rng.standard_normal((H, 60000)).sum(0)
    g = np.linspace(-2, 2, 33)
    r = [H * MU + m + MED * np.exp(x) * e for x in g]
    return g, np.array([(x >= np.log(1.5)).mean() for x in r]), np.array([(x <= np.log(.6)).mean() for x in r])


def work(a):
    case, seed, n = a
    c, slow = CASE[case]
    g, pw, pl = expect(None)
    T, out = A + H, []
    for k in range(n):
        rng = np.random.default_rng([20270101, list(CASE).index(case), seed, k])
        z0 = rng.standard_normal(NS)
        sg = (MED * np.exp(SPREAD * z0)).astype(np.float32)
        ter = rng.integers(0, 3, NS)
        u, z, hi = rng.standard_normal(NS) + np.array(TILT)[ter], rng.standard_normal(NS), np.zeros((T, NS), bool)
        for t in range(T):
            z = .9 * z + np.sqrt(.19) * rng.standard_normal(NS)
            x = np.sqrt(.62) * u + np.sqrt(.30) * z + np.sqrt(.08) * rng.standard_normal(NS)
            hi[t] = x > np.quantile(x, .8)
        s = tdraw(rng, T)
        if slow:                              # 반감기 25걸음(약 1년)의 느린 성분
            rho, w = .5 ** (1 / 25), np.zeros(T)
            w[0] = rng.standard_normal()
            for t in range(1, T):
                w[t] = rho * w[t - 1] + np.sqrt(1 - rho * rho) * rng.standard_normal()
            s = np.sqrt(1 - slow) * s + np.sqrt(slow) * w
        e = tdraw(rng, (T, NS))
        on = np.vstack([hi[:1], hi[:-1]])
        e = np.where(on, np.float32(np.sqrt(1 - c * c)) * e + np.float32(c) * s[:, None].astype(np.float32), e)
        r = MU + MKT * rng.standard_normal((T, 1)).astype(np.float32) + sg * e
        cs = np.vstack([np.zeros((1, NS), np.float32), np.cumsum(r, axis=0)])
        f = cs[H:H + A] - cs[:A]
        G = (hi & (rng.random((T, NS)) < DOWN))[:A]
        m = G.sum(1)
        W, L = f >= np.log(1.5), f <= np.log(.6)
        ew, el = np.interp(SPREAD * z0, g, pw), np.interp(SPREAD * z0, g, pl)
        dW = (W & G).sum(1) / m - W.mean(1) - ((G @ ew) / m - ew.mean())
        dL = (L & G).sum(1) / m - L.mean(1) - ((G @ el) / m - el.mean())
        ctl = sum((G[:, ter == q].sum(1) / m) * (W[:, ter == q].mean(1) + (G[:, ter == q] @ ew[ter == q]) / np.maximum(G[:, ter == q].sum(1), 1) - ew[ter == q].mean()) for q in range(3))
        out.append(np.stack([dW, dL, (W & G).sum(1) / m - ctl]))
    return 100 * np.array(out, np.float32)


def weights(rng, n, b):
    new = rng.random((B, n)) < 1 / b
    new[:, 0] = True
    st, ix = rng.integers(0, n, (B, n)), np.zeros((B, n), int)
    for j in range(n):
        ix[:, j] = np.where(new[:, j], st[:, j], (ix[:, j - 1] + 1) % n)
    W = np.zeros((B, n), np.float32)
    for j in range(n):
        W[np.arange(B), ix[:, j]] += 1
    return W / n


def report():
    X = {k: np.load(OUT / f"sim_{k}.npz")["x"] for k in CASE}
    X = {k: v - v.mean((0, 2), keepdims=True) for k, v in X.items()}         # 벌 · 앵커 평균을 0 으로(효과 0 의 참값)
    fh, rows = open(OUT / "s02_report.txt", "w", encoding="utf-8", newline="\n"), []

    def say(*a):
        print(*a)
        print(*a, file=fh)
    n = len(X["main"])
    say(f"모의 {n}벌씩 · q 는 main 의 앞 절반에서 고르고 오경보 · 판독 확률은 뒤 절반(main) 또는 전체(bad · slow)로 낸다")
    W = {m: weights(np.random.default_rng(7), m, 6) for m in NSET}
    st = {k: {m: (v[:, 0, :m].mean(1), (v[:, 0, :m] @ W[m].T).std(1, ddof=1)) for m in NSET} for k, v in X.items()}
    Q, h = {}, n // 2
    for m in NSET:
        mu, se = st["main"][m]
        r, l = np.quantile(mu[:h] / se[:h], .975), np.quantile(-mu[:h] / se[:h], .975)
        Q[m] = max(r, l)
        say(f"\\n== 앵커 {m}개 · q = {Q[m]:.2f} (오른쪽 치우침 {r:.2f} · 뒤집은 경우 {l:.2f}, 정규 기준 1.96)".replace("\\n", "\n"))
        for k in CASE:
            mu, se = st[k][m]
            s_ = slice(h, None) if k == "main" else slice(None)
            say(f"   오경보 {k:4s}: {100 * np.mean(mu[s_] > Q[m] * se[s_]):.1f}% · 뒤집은 경우 {100 * np.mean(-mu[s_] > Q[m] * se[s_]):.1f}% · (고치지 않은 구간 1.96배면 {100 * np.mean(mu[s_] > 1.96 * se[s_]):.1f} · {100 * np.mean(-mu[s_] > 1.96 * se[s_]):.1f})")
        for name, (ew, el) in EFF.items():
            line = []
            for k in CASE:
                for sgn, lab in ((1, "그대로"), (-1, "뒤집음")):
                    v = X[k][h:] if k == "main" else X[k]
                    mu, se = (y[h:] if k == "main" else y for y in st[k][m])
                    d = sgn * v[:, 0, :m] + ew
                    ok = np.array([(sgn * mu + ew > Q[m] * se), sgn * v[:, 1, :m].mean(1) + el <= 0, sgn * v[:, 2, :m].mean(1) + ew > 0, d[:, :m // 2].mean(1) > 0, d[:, m // 2:].mean(1) > 0])
                    rows.append(dict(case=k, skew=lab, anchors=m, effect=name, q=Q[m], lower_gt0=ok[0].mean(), l60_ok=ok[1].mean(), tercile_ok=ok[2].mean(), halves_ok=(ok[3] & ok[4]).mean(), all=ok.all(0).mean()))
                    line.append(f"{k} {lab} {100 * rows[-1]['all']:.0f}")
            say(f"   판독 확률 {name:12s} " + " · ".join(line))
        # 대조(결과를 본 뒤 덧붙임 · 기준에 안 씀): PR #26 의 탐색처럼 오른쪽 치우침만 가정한 q 를 쓰면
        mu, se = (y[h:] for y in st["main"][m])
        v, out = X["main"][h:], []
        for name in ("개발 값 그대로", "보통주 몫을 최대로 뺌", "절반"):
            ew, el = EFF[name]
            d = v[:, 0, :m] + ew
            ok = (mu + ew > r * se) & (v[:, 1, :m].mean(1) + el <= 0) & (v[:, 2, :m].mean(1) + ew > 0) & (d[:, :m // 2].mean(1) > 0) & (d[:, m // 2:].mean(1) > 0)
            out.append(f"{name} {100 * ok.mean():.0f}%")
        say(f"   (대조) q = {r:.2f} 만 쓰면: " + " · ".join(out) + f" · 오경보 {100 * np.mean(mu > r * se):.1f}%, 치우침이 반대면 {100 * np.mean(-mu > r * se):.1f}%")
    say("\n== 모의 오차 점검(덧붙임): q 를 고르는 절반과 재는 절반을 맞바꾸면 — 개발 값 그대로, main 그대로 · 뒤집음".replace("\\n", "\n"))
    for m in NSET:
        mu, se = st["main"][m]
        q, out = max(np.quantile(mu[h:] / se[h:], .975), np.quantile(-mu[h:] / se[h:], .975)), []
        for sgn in (1, -1):
            v = sgn * X["main"][:h]
            d = v[:, 0, :m] + 1.02
            ok = (sgn * mu[:h] + 1.02 > q * se[:h]) & (v[:, 1, :m].mean(1) - .5 <= 0) & (v[:, 2, :m].mean(1) + 1.02 > 0) & (d[:, :m // 2].mean(1) > 0) & (d[:, m // 2:].mean(1) > 0)
            out.append(f"{100 * ok.mean():.0f}%")
        say(f"   앵커 {m}개 q = {q:.2f} · " + " · ".join(out))
    with open(OUT / "s02_power.csv", "w", encoding="utf-8", newline="") as g:
        w = csv.DictWriter(g, list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows({k: f"{v:.4f}" if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    fh.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "report":
        report()
    else:
        n, p = int(sys.argv[2]) if len(sys.argv) > 2 else 3000, int(sys.argv[3]) if len(sys.argv) > 3 else 5
        with ProcessPoolExecutor(p) as pool:
            np.savez(OUT / f"sim_{sys.argv[1]}.npz", x=np.vstack(list(pool.map(work, [(sys.argv[1], i, n // p) for i in range(p)]))))
