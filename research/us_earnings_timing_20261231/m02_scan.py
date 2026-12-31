# -*- coding: utf-8 -*-
"""m02_scan.py — 상위권 종목의 실적 발표: 그대로 보유 vs 직전 회피 뒤 재진입(SPEC.md). 사용: US_DATA=<정본 폴더> python m02_scan.py [--power]
--power = 평균을 가리고 표준편차 · 구간 폭 · 통과 비율만 찍는다(명세를 고정하기 전에 쓴 것). 결과: out/run_log.txt · cells.csv · events.csv"""
import sys

import numpy as np
import pandas as pd

import lib_ev
from lib_px import OUT, SRC, Stocks, ro

POWER = "--power" in sys.argv
EXITS, KS, H, COSTS, BLOCKS, REPS, SEED, M, USEFUL = (3, 1), (1, 2, 3), 20, (0.002, 0.005), (21, 63), 10_000, 20261231, 12, (0.010, 0.005)
BANDS = {"50": (1, 50), "200": (1, 200), "51-200": (51, 200)}
IDLES = ("현금", "유니버스", "동료")
fh = None


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    if fh:
        fh.write(s + "\n")


def boot(i0, X, lo, hi):
    """세션 축 [lo, hi] 의 원형 블록 재표본 → 열마다 사건 평균의 재표본(블록별 reps × 열)."""
    n = hi - lo + 1
    Z = np.zeros((n, X.shape[1] + 1))
    np.add.at(Z, i0 - lo, np.column_stack([X, np.ones(len(X))]))
    out = []
    for b in BLOCKS:
        nb = -(-n // b)
        st = np.random.default_rng(SEED).integers(0, n, (REPS, nb))
        ln = np.full(nb, b)
        ln[-1] = n - b * (nb - 1)
        cs = np.vstack([np.zeros((1, Z.shape[1])), np.cumsum(np.vstack([Z, Z[:b]]), axis=0)])
        s = np.zeros((REPS, Z.shape[1]))
        for q in range(nb):
            s += cs[st[:, q] + ln[q]] - cs[st[:, q]]
        out.append(s[:, :-1] / s[:, -1:])
    return out


def ci(draws, col, m=1):
    q = np.array([np.percentile(d[:, col], [2.5 / m, 100 - 2.5 / m]) for d in draws])
    return q[:, 0].min(), q[:, 1].max()


def peers_of(R, e, j2c, filers, d, N, cache={}):
    """D0−4 에 상위 N 이고, 10-Q · 10-K 를 내는 회사이며, D0 앞뒤 7세션 안에 2.02 문서가 없는 종목. 5개 미만이면 상위 200 에서 고른다."""
    if "near" not in cache:
        cache["near"] = {k: g.i0.to_numpy() for k, g in e[e.i0 >= 0].groupby("cik")}
    if (d, N) not in cache:
        q = [j for j in R[d - 4][:N] if j in j2c and j2c[j] in filers and not (np.abs(cache["near"].get(j2c[j], np.array([-99])) - d) <= 7).any()]
        cache[(d, N)] = np.array(q) if len(q) >= 5 or N == 200 else peers_of(R, e, j2c, filers, d, 200)
    return cache[(d, N)]


def paths(S, R, v, peer):
    """사건마다 두 경로의 재료. w = 판 종가 → 되산 종가 수익, z = 판 종가 → D0+20 종가 수익. u · uz = 같은 구간의 유니버스 평균, p · pz = 같은 구간의 발표 없는 같은 순위대 종목 평균."""
    A, j, i0, r = S.Aff, v.j.to_numpy(), v.i0.to_numpy(), v.iR.to_numpy()
    adj = S.A[r, j] / S.C[r, j]
    gap = S.O[r, j] * adj / A[r - 1, j] - 1
    T = {"gap": gap}
    uni = {}

    def ew(a, b, d):                                           # 유니버스 평균: D0−4 에 점수가 나온 종목, 1 · 99% 로 자름
        if (a, b, d) not in uni:
            q = R[d - 4]
            q = q[~np.isnan(S.A[a, q])]
            x = A[b, q] / A[a, q] - 1
            uni[(a, b, d)] = np.clip(x, *np.percentile(x, [1, 99])).mean()
        return uni[(a, b, d)]

    def pe(a, b, d, N):
        q = peer(d, N)
        return np.nanmean(A[b, q] / A[a, q] - 1)
    N = np.where(v["rank"] <= 50, 50, 200)                     # 동료는 그 사건의 순위대(50위 안이면 상위 50)에서
    for x in EXITS:
        X = i0 - x
        T[f"z{x}"] = A[i0 + H, j] / A[X, j] - 1
        T[f"uz{x}"] = np.array([ew(a, d + H, d) for a, d in zip(X, i0)])
        T[f"pz{x}"] = np.array([pe(a, d + H, d, n) for a, d, n in zip(X, i0, N)])
        for k in KS:
            T[f"w{x}{k}"] = A[i0 + k, j] / A[X, j] - 1
            T[f"u{x}{k}"] = np.array([ew(a, d + k, d) for a, d in zip(X, i0)])
            T[f"p{x}{k}"] = np.array([pe(a, d + k, d, n) for a, d, n in zip(X, i0, N)])
    for k in KS + (4,):                                        # 갭업 유지: 시가 > 직전 종가, R ~ D0+k 모든 종가 > 직전 종가. F2 = 갭 +3% 이상이고 종가가 모두 시가 이상
        mn = np.array([A[a:d + k + 1, c].min() for a, d, c in zip(r, i0, j)])
        T[f"F{k}"] = (gap > 0) & (mn > A[r - 1, j])
        T[f"G{k}"] = (gap >= 0.03) & (mn >= S.O[r, j] * adj)
        T[f"e{k}"] = A[i0 + k, j] / A[i0 - 1, j] - 1
    return pd.DataFrame(T, index=v.index)


def deltas(T, x, k, rule, c):
    """회피 − 보유(판 날 자본 기준). 노는 돈 순서 = IDLES(현금 0% · 유니버스 평균 · 동료 평균)."""
    w, z = T[f"w{x}{k}"], T[f"z{x}"]
    ok = pd.Series(True, T.index) if rule == "N" else T[rule + str(k)]
    return [(a - w).where(ok, b - z) - c for a, b in ((0, 0), (T[f"u{x}{k}"], T[f"uz{x}"]), (T[f"p{x}{k}"], T[f"pz{x}"]))]


def main():
    global fh
    fh = None if POWER else open(OUT / "run_log.txt", "w", encoding="utf-8", newline="\n")
    S = Stocks(log)
    R, cov = S.ranks()
    D = S.D
    e, p = lib_ev.load()
    e = lib_ev.classify(lib_ev.session(e, D), p)
    j2c, _, _ = lib_ev.ticker_maps(S.sj)
    allev = lib_ev.events(S, R, e, j2c)
    ev = allev[(allev.kind == "정기") & (allev.iR >= 0) & (allev.i0 + H < len(D))].copy()
    n0 = len(ev)
    good = np.isfinite(S.A[ev.i0 - 3, ev.j]) & np.isfinite(S.A[ev.i0 - 1, ev.j]) & np.isfinite(S.A[ev.iR, ev.j]) & np.isfinite(S.O[ev.iR, ev.j])
    ev = ev[good].reset_index(drop=True)
    log(f"정기 발표 {n0} → 봉 · 시가 점검 뒤 {len(ev)} · D0 {ev.D0.min()} ~ {ev.D0.max()} · 첫 앵커 보유율 {cov:.1%}")
    filers = set(p[p.day >= "2024-06-01"].cik)
    peer = lambda d, n: peers_of(R, e, j2c, filers, d, n)
    sz = [len([j for j in R[d - 4][:50] if j in set(peer(d, 50))]) for d in ev.i0[ev["rank"] <= 50]]
    log(f"상위 50 사건의 동료 수(상위 50 안): 중앙 {np.median(sz):.0f} · 하위 5% {np.percentile(sz, 5):.0f} · 5개 미만이라 상위 200 에서 고른 사건 {np.mean(np.array(sz) < 5):.1%}")
    T = paths(S, R, ev, peer)
    lo, hi = int(ev.i0.min()), int(ev.i0.max())
    lag = (ev.day - ev.rep).dt.days
    sure = (lag == 0) & ~((ev.D0 >= "20260928") & (ev.D0 <= "20261023"))
    yr = ev.D0.str[:4]
    rows = []
    for N, (r1, r2) in BANDS.items():
        s = ev["rank"].between(r1, r2).to_numpy()
        cols, names = [], []
        for x in EXITS:
            for k in KS:
                for rule in ("N", "F", "G"):
                    names += [(x, k, rule, q) for q in IDLES]
                    cols += deltas(T, x, k, rule, 0.0)
        X = np.column_stack(cols)[s]
        dr = boot(ev.i0.to_numpy()[s], X, lo, hi)
        if POWER:
            sd = X.std(0, ddof=1)
            for q, (x, k, rule, idle) in enumerate(names):
                a, b = ci(dr, q)
                a2, b2 = ci(dr, q, M)
                ps = T[("F" if rule == "F" else "G") + str(k)][s].mean() if rule != "N" else 1
                log(f"상위 {N} D-{x}→D+{k} {rule} {idle}: n={s.sum()} sd {100 * sd[q]:.1f} · 95% 구간 폭의 반 {50 * (b - a):.2f}%p · 보정 {50 * (b2 - a2):.2f}%p · 재진입 비율 {ps:.0%}")
            continue
        for q, (x, k, rule, idle) in enumerate(names):
            m = X[:, q].mean()
            a, b = ci(dr, q)
            a2, b2 = ci(dr, q, M)
            y = pd.Series(X[:, q]).groupby(yr[s].to_numpy()).mean()
            wz = np.clip(X[:, q], *np.percentile(X[:, q], [1, 99])).mean()
            rows.append(dict(top=N, exit=x, k=k, rule=rule, idle=idle, n=int(s.sum()), reenter=1.0 if rule == "N" else float(T[("F" if rule == "F" else "G") + str(k)][s].mean()),
                             gross=m, lo95=a, hi95=b, lo_adj=a2, hi_adj=b2, win_mean=wz, median=np.median(X[:, q]), better=float((X[:, q] - 0.002 > 0).mean()),
                             sure=X[sure.to_numpy()[s], q].mean(), n_sure=int(sure[s].sum()), y2024=y.get("2024"), y2025=y.get("2025"), y2026=y.get("2026")))
    if POWER:
        return
    C = pd.DataFrame(rows)
    C.to_csv(OUT / "cells.csv", index=False, encoding="utf-8", float_format="%.8g", lineterminator="\n")
    report(S, R, e, j2c, ev, T, C, lo, hi, allev, peer)
    out = pd.concat([ev[["sym", "cik", "rank", "D0", "R", "slot", "gap"]].rename(columns={"gap": "days_to_10q"}), T], axis=1)
    out.to_csv(OUT / "events.csv", index=False, encoding="utf-8", float_format="%.6g", lineterminator="\n")


def verdict(C):
    """SPEC §5. 모두 비용 0.2%p 를 뺀 값으로 본다(따로 적은 0.5 하나 빼고)."""
    t = C.set_index(["top", "exit", "k", "rule", "idle"])
    g, c = {}, COSTS[0]
    for rule in ("N", "F"):
        cand, lean, cash, pt, up50, up200 = [], [], [], [], [], []
        for x in EXITS:
            for k in KS:
                q = {(n, i): t.loc[(n, x, k, rule, i)] for n in ("50", "200") for i in IDLES}
                a = q["50", "현금"]
                if (a.lo_adj > c and a.gross > COSTS[1] and a.win_mean > c and min(a.y2024, a.y2025, a.y2026) > c and q["200", "현금"].gross > c
                        and q["50", "유니버스"].lo95 > c and q["50", "동료"].lo95 > c):
                    cand.append((x, k))
                rel = [q[n, i] for n in ("50", "200") for i in IDLES[1:]]
                if max(r.lo95 for r in rel) > c:
                    lean.append((x, k))
                if max(a.lo95, q["200", "현금"].lo95) > c:
                    cash.append((x, k))
                pt.append(max(q["50", i].gross for i in IDLES[1:]) - c)
                up50.append(max(q["50", i].hi95 for i in IDLES[1:]) - c)
                up200.append(max(q["200", i].hi95 for i in IDLES[1:]) - c)
        close = not lean and max(pt) <= 0 and max(up50) < USEFUL[0] and max(up200) < USEFUL[1]
        g[rule] = dict(등급="채택 후보" if cand else "닫음" if close else "보류", 후보=cand, 기움=lean, 현금판만=[q for q in cash if q not in lean],
                       상위50_점추정_최대=100 * max(pt), 상위50_상한_최대=100 * max(up50), 상위200_상한_최대=100 * max(up200))
    return g


def report(S, R, e, j2c, ev, T, C, lo, hi, allev, peer):
    pc = lambda v: f"{100 * v:+.2f}"
    log("\n[1] 회피 − 보유 (%p, 사건 1건당, 판 날 자본 기준). 비용 0 → 0.2 → 0.5. 구간은 비용 0.2%p 를 뺀 값")
    for N in BANDS:
        for r in C[C.top == N].itertuples():
            log(f"  상위 {N} D-{r.exit}→D+{r.k} {r.rule} {r.idle:2s} n={r.n} 재진입 {r.reenter:.0%} | {pc(r.gross)} → {pc(r.gross - .002)} → {pc(r.gross - .005)} | 95% [{pc(r.lo95 - .002)}, {pc(r.hi95 - .002)}] 보정 [{pc(r.lo_adj - .002)}, {pc(r.hi_adj - .002)}]"
                f" | 0.2 뺀 뒤 회피가 나은 비율 {r.better:.0%} · 중앙(비용 전) {pc(r.median)} · 극단 자름 {pc(r.win_mean)} · 날짜 확실 {pc(r.sure)}(n={r.n_sure}) | 연도 {pc(r.y2024)} {pc(r.y2025)} {pc(r.y2026)}")
    g = verdict(C)
    log("\n[2] 판정(값은 비용 0.2 뺀 뒤 %p)")
    for k, v in g.items():
        log(" ", k, {a: round(float(b), 2) if isinstance(b, float) else b for a, b in v.items()})
    log("  같은 구간의 비교 기준 평균(상위 50 사건, %p):", " · ".join(f"D-{x}→D+{k} 유니버스 {pc(T.loc[ev['rank'] <= 50, f'u{x}{k}'].mean())} 동료 {pc(T.loc[ev['rank'] <= 50, f'p{x}{k}'].mean())}" for x in EXITS for k in (1, 3)),
        "|", " · ".join(f"D-{x}→D+20 보유 {pc(T.loc[ev['rank'] <= 50, f'z{x}'].mean())} 유니버스 {pc(T.loc[ev['rank'] <= 50, f'uz{x}'].mean())} 동료 {pc(T.loc[ev['rank'] <= 50, f'pz{x}'].mean())}" for x in EXITS))
    q = ev.sym == "SION"
    if q.any():
        m = (~q).to_numpy()
        log("  SION(2026-08-06, 순위 167, 하루 배율 5배 밖)을 뺀 상위 200, 비용 0.2 뺀 뒤:", " · ".join(f"D-{x}→D+{k} {r} " + "/".join(pc(d[m].mean() - .002) for d in deltas(T, x, k, r, 0.0)) for x in EXITS for k in (1, 3) for r in "NF"))

    log("\n[3] 보유 쪽 발표 구간 수익의 분포(회피가 피하는 것)")
    for N in (50, 200):
        s = ev["rank"] <= N
        for x, k in ((3, 1), (1, 1), (1, 3)):
            w = T.loc[s, f"w{x}{k}"]
            log(f"  상위 {N} D-{x}→D+{k}: 평균 {pc(w.mean())} · 중앙 {pc(w.median())} · 표준편차 {100 * w.std():.1f} · ≤−20% {np.mean(w <= -.2):.1%} · ≤−10% {np.mean(w <= -.1):.1%} · ≥+10% {np.mean(w >= .1):.1%} · ≥+20% {np.mean(w >= .2):.1%} · 최저 {pc(w.min())} · 최고 {pc(w.max())}")

    log("\n[4] 발표 몫: 보유 쪽 w − 동료(발표 없는 같은 순위대) 평균")
    for N in (50, 200):
        s = (ev["rank"] <= N).to_numpy()
        for x, k in ((3, 1), (1, 1), (1, 3)):
            y = (T[f"w{x}{k}"] - T[f"p{x}{k}"]).to_numpy()[s]
            log(f"  상위 {N} D-{x}→D+{k}: 동료 {pc(T.loc[s, f'p{x}{k}'].mean())} · 차이 {pc(y.mean())} [{', '.join(pc(q) for q in ci(boot(ev.i0.to_numpy()[s], y[:, None], lo, hi), 0))}]")

    log("\n[5] 필터의 몫: 되사지 않은 종목의 D+k → D+20 수익(상위 50 / 200)")
    for N in (50, 200):
        s = (ev["rank"] <= N).to_numpy()
        for k in KS:
            tail = (1 + T["z1"]) / (1 + T[f"w1{k}"]) - 1
            utail = (1 + T["uz1"]) / (1 + T[f"u1{k}"]) - 1
            ptail = (1 + T["pz1"]) / (1 + T[f"p1{k}"]) - 1
            for nm, m in (("되삼", T[f"F{k}"]), ("안 되삼", ~T[f"F{k}"])):
                y = np.column_stack([tail, tail - utail, tail - ptail])[s & m.to_numpy()]
                dr = boot(ev.i0.to_numpy()[s & m.to_numpy()], y, lo, hi)
                log(f"  상위 {N} k={k} {nm} n={len(y)}: 수익 {pc(y[:, 0].mean())} [{', '.join(pc(q) for q in ci(dr, 0))}] · 유니버스 대비 {pc(y[:, 1].mean())} [{', '.join(pc(q) for q in ci(dr, 1))}] · 동료 대비 {pc(y[:, 2].mean())} [{', '.join(pc(q) for q in ci(dr, 2))}]")

    log("\n[6] 필터 판단 하루 뒤 체결(D+k 종가로 판단 → D+k+1 종가에 되삼, 현금)")
    for N in (50, 200):
        s = (ev["rank"] <= N).to_numpy()
        for x in EXITS:
            y = np.column_stack([np.where(T[f"F{k}"], -(S.Aff[ev.i0 + k + 1, ev.j] / S.Aff[ev.i0 - x, ev.j] - 1), -T[f"z{x}"]) for k in KS])[s]
            dr = boot(ev.i0.to_numpy()[s], y, lo, hi)
            log(f"  상위 {N} D-{x}: " + " · ".join(f"k={k} {pc(y[:, q].mean() - .002)} [{', '.join(pc(c - .002) for c in ci(dr, q))}]" for q, k in enumerate(KS)))

    log("\n[7] 시간대별(상위 200, D-1→D+1, 회피 − 보유, 비용 0.2 뺀 뒤)")
    for sl, g in ev.groupby(ev.slot.mask((ev.D0 >= "20260928") & (ev.D0 <= "20261023"), "시각 불명(9-28~10-23)")):
        log(f"  {sl} n={len(g)}: {pc(-T.loc[g.index, 'w11'].mean() - .002)}")

    log("\n[8] 발표일을 미리 몰랐을 때: 지난해 같은 분기 발표일 + 364일(어림일)로 −3 → +3 을 피함(그때 알 수 있는 정보만)")
    Da = np.array(S.D)
    g = e[(e.kind == "정기") & (e.day >= "2023-07-01")]
    h = np.searchsorted(Da, (g.day + pd.Timedelta(days=364)).dt.strftime("%Y%m%d").to_numpy(), "left")
    real = {k: v.iR.to_numpy() for k, v in e[(e.kind == "정기") & (e.iR >= 0)].groupby("cik")}
    top = {}
    for N in (50, 200):
        a = []
        for c, i in sorted(set(zip(g.cik, h))):
            if i - 4 not in R or i + H >= len(S.D):
                continue
            if (i, N) not in top:
                m = {}
                for j in R[i - 4][:N]:
                    if j in j2c:
                        m.setdefault(j2c[j], j)
                top[(i, N)] = m
            j = top[(i, N)].get(c)
            if j is None or not np.isfinite(S.A[i - 3, j]):
                continue
            q = real.get(c, np.array([-99]))
            a.append((i, S.Aff[i + 3, j] / S.Aff[i - 3, j] - 1, ((q > i - 3) & (q <= i + 3)).any()))
        a = np.array(a, float)
        dr = boot(a[:, 0].astype(int), -a[:, 1:2], min(lo, int(a[:, 0].min())), max(hi, int(a[:, 0].max())))
        log(f"  상위 {N}: n={len(a)} · 실제 반응이 안에 든 비율 {a[:, 2].mean():.1%} · 회피 − 보유(0.2 뺀 뒤) {pc(-a[:, 1].mean() - .002)} [{', '.join(pc(c - .002) for c in ci(dr, 0))}]")

    log("\n[9] 예비 발표(일정에 없어 피할 수 없는 것): 상위 50 · 200 의 R 당일 등락 절댓값")
    for N in (50, 200):
        for kd in ("정기", "예비"):
            v = allev[(allev["rank"] <= N) & (allev.kind == kd) & (allev.iR >= 1)]
            q = np.abs(S.R[v.iR, v.j])
            log(f"  상위 {N} {kd} n={len(v)}: 중앙 {100 * np.nanmedian(q):.1f}% · 10% 넘게 움직인 비율 {np.nanmean(q >= .1):.1%}")

    log("\n[10] 재구성한 순위와 실제 기록(score_daily us_mus_v0, 2026-07-13 ~)의 상위 50 겹침")
    c = ro(SRC / "us_ohlcv.db")
    rec = pd.read_sql_query("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0' AND rank<=50", c)
    c.close()
    o = [len({S.syms[j] for j in R[S.di[d]][:50]} & set(q.symbol)) for d, q in rec.groupby("date") if d in S.di]
    log(f"  세션 {len(o)} · 겹침 중앙 {np.median(o):.0f}/50 · 최소 {min(o)}")
    y = len(ev[ev['rank'] <= 50]) / ((hi - lo + 1) / 252)
    log(f"\n[11] 상위 50 한 바구니에서 1년에 만나는 정기 발표 {y:.0f}건(자리 하나당 {y / 50:.1f}번) — 사건당 1%p 는 바구니 전체로 1년에 약 {y / 50:.1f}%p")


if __name__ == "__main__":
    main()
