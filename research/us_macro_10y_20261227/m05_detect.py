# -*- coding: utf-8 -*-
"""m05_detect.py — SPEC §5·§6: 감지기 22개의 통계량과 판정.  `main` = 본 결과, `noise` = §6-1 가짜 수익 기준선, `sens` = §6-2 민감도."""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
from scipy.stats import norm
sys.path.insert(0, str(Path(__file__).resolve().parent))
import m03_signals as G, m04_stats as T
BINS = [13, 15, 17.5, 20, 22.5, 25, 30, 35, 45]; NB = 10
M_RET, M_TAIL = 22, 16
CAL, POS = None, None


def pvix(v):
    """T20 확률이 VIX 로만 정해진다고 둘 때의 근사(반사 원리)."""
    return np.minimum(1, 2 * norm.cdf(np.log(.95) / (.8 * v / 100 * np.sqrt(20 / 252))))


def daily_p(pos, s, y0, r):
    """일수익 검정. pos = 전체 세션 축 위치, s = 1/0, r = 전체 축 로그 일수익(없으면 NaN). y0 = 표본 표시."""
    w = np.zeros(len(r)); n1, n0 = (s == 1).sum(), (s == 0).sum(); w[pos] = np.where(s == 1, 1 / n1, -1 / n0)
    c, reach = np.zeros(len(r)), np.zeros(len(r), bool); m = np.zeros(len(r), bool); m[pos] = True
    for i in range(2, 22):
        c[i:] += w[:-i]; reach[i:] |= m[:-i]
    q = reach & np.isfinite(r); x = r[q]; d = (c[q] * x).sum(); se = np.sqrt((c[q] ** 2 * (x - x.mean()) ** 2).sum())
    return 2 * (1 - norm.cdf(abs(d / se))), d


def events(sfull, lo, hi, gap=20):
    o = G.onsets(sfull, gap); return o[(o >= lo) & (o <= hi)]


def run_len(s):
    b = c = 0
    for q in s:
        c = c + 1 if q == 1 else 0; b = max(b, c)
    return b


def drops(ev, pos, s, f, sign):
    """사건마다 s=1 날을 빼고 f(k) 를 다시 구해 기대 방향으로 가장 불리한 값."""
    bad, at = np.nan, None
    for i, a in enumerate(ev):
        b = ev[i + 1] if i + 1 < len(ev) else 10 ** 9; k = ~((pos >= a) & (pos < b) & (s == 1))
        if not (s[k] == 1).any():
            return np.nan, a
        d = f(k)
        if at is None or sign * d < sign * bad:
            bad, at = d, a
    return bad, at


def evaluate(id_, yn, sfull, yfull, vfull, rfull, ctrl=None, B=20000, seed=1, m=None, light=False):
    ok = np.isfinite(sfull) & np.isfinite(yfull); pos = np.flatnonzero(ok); s, y, v = sfull[ok], yfull[ok], vfull[ok]; n = len(s); h = n // 2
    vb = np.digitize(v, BINS).astype(float); ret = yn[0] == "R"; alarm = id_[0] in "AW"; sign = (-1 if alarm else 1) if ret else (1 if alarm else -1)
    al = .05 / (m or (M_RET if ret else M_TAIL))
    d, dv, disc = T.boot(s, y, B=B, seed=seed, vbin=vb if yn == "T20" else None, nb=NB); D = T.diff(s, y)
    ev, mid = events(sfull, pos[0], pos[-1]), pos[h]; e1 = int((ev < mid).sum()); lr = run_len(s)
    r = dict(id=id_, y=yn, i0=pos[0], i1=pos[-1], n=n, on=int(s.sum()), pct=s.mean(), events=len(ev), events_H1=e1, events_H2=len(ev) - e1, indep126=len(events(sfull, pos[0], pos[-1], 126)),
             longest_on_run=lr, mean_on=y[s == 1].mean(), mean_off=y[s == 0].mean(), mean_all=y.mean(), D=D, se=np.nanstd(d), discarded=disc)
    r["lo"], r["hi"] = T.ci(d); r["blo"], r["bhi"] = T.ci(d, al)
    half = lambda f: [f(slice(0, h)), f(slice(h, n))]
    fd = lambda k: T.diff(s[k], y[k]) if 0 < s[k].sum() < len(s[k]) else np.nan
    r["H1"], r["H2"] = half(fd); r["drop1"], at = drops(ev, pos, s, fd, sign * (1 if ret else 1)); r["drop1_at"] = at
    few = len(ev) < 10 or min(e1, len(ev) - e1) < 4
    out = lambda lo, hi, g, k=0.: (lo > k) if g > 0 else (hi < -k)
    if ret:
        if yn == "R20":
            r["p_d"] = daily_p(pos, s, ok, rfull)[0]
        if not light:
            r["p_s"] = T.shift_p(s, y)[0]
            for L in (63, 252):
                r[f"lo{L}"], r[f"hi{L}"] = T.ci(T.boot(s, y, L=L, B=20000, seed=seed + 7)[0])
        elif lr > 126:
            r["lo252"], r["hi252"] = T.ci(T.boot(s, y, L=252, B=B, seed=seed + 7)[0])
        if ctrl is not None:      # 반등: 같은 스트레스 상태의 안 켜진 날과 비교
            q = (s == 1) | (ctrl[ok] == 1); ds, _, _ = _boot_mask(s, y, q, B, seed + 13); r["n_ctrl"] = int((ctrl[ok] == 1).sum())
            r["Dstate"] = y[s == 1].mean() - y[(ctrl[ok] == 1) & (s == 0)].mean(); r["slo"], r["shi"] = T.ci(ds); r["sblo"], r["sbhi"] = T.ci(ds, al)

        def passes(g, a):
            c = out(*((r["lo"], r["hi"]) if a == .05 else (r["blo"], r["bhi"])), g) and r.get("p_d", 0) < a and g * r["H1"] > 0 and g * r["H2"] > 0 and g * drops(ev, pos, s, fd, g)[0] > 0
            c = c and (lr <= 126 or out(r["lo252"], r["hi252"], g)); st = ctrl is None or out(*((r["slo"], r["shi"]) if a == .05 else (r["sblo"], r["sbhi"])), g)
            return c, c and st
        if yn == "R20":
            c, cs = passes(sign, .05); cb = passes(sign, al)[1] and r["indep126"] >= 10
            r["verdict"] = "사례 부족" if few else "통과" if cb else "후보" if cs else "스트레스 뒤 프리미엄" if c else "역방향" if passes(-sign, .05)[0] else "근거 없음"
    elif yn == "T20":
        fv = lambda k: T.diff_vix(s[k], y[k], vb[k], NB); r["Dvix"] = fv(slice(None)); r["vlo"], r["vhi"] = T.ci(dv); r["vblo"], r["vbhi"] = T.ci(dv, al)
        r["Dvix_H1"], r["Dvix_H2"] = half(fv); r["Dvix_drop1"] = drops(ev, pos, s, fv, 1)[0]
        c = [((vb == b) & (s == 1)).sum() for b in range(NB) if ((vb == b) & (s == 0)).any()]; r["overlap"] = sum(c) / s.sum(); r["bias_vix"] = T.diff_vix(s, pvix(v), vb, NB)
        k = max(0, r["bias_vix"]) if np.isfinite(r["bias_vix"]) else 0
        g = r["Dvix_H1"] > 0 and r["Dvix_H2"] > 0 and r["Dvix_drop1"] > 0 and r["overlap"] >= .8 and id_ != "A03"
        r["verdict"] = "판정 대상 아님" if not alarm else "사례 부족" if few else "VIX 너머 — 통과" if g and r["vblo"] > k and r["indep126"] >= 10 else "VIX 너머 — 후보" if g and r["vlo"] > k else "VIX 재포장" if r["lo"] > 0 else "근거 없음"
    r["mde_cand"] = 2.8 * r["se"]; r["mde_pass"] = (norm.ppf(1 - al / 2) + .84) * r["se"]
    return r


def _boot_mask(s, y, q, B, seed):
    """표본의 일부(q)만 두 집단으로 쓰되 블록은 원래 순서에서 뽑는다."""
    a, b = ((s == 1) & q).astype(float), ((s == 0) & q).astype(float); n = len(s); rng = np.random.default_rng(seed); M = np.column_stack([a, b, a * y, b * y])
    Z = np.vstack([T._block_sums(M, rng.integers(0, n, (min(10000, B - i), int(np.ceil(n / 126)))), 126, n) for i in range(0, B, 10000)])
    with np.errstate(all="ignore"):
        return np.where((Z[:, 0] > .5) & (Z[:, 1] > .5), Z[:, 2] / Z[:, 0] - Z[:, 3] / Z[:, 1], np.nan), None, 0


def ctx():
    X = G.load(); F = G.features(X); S = G.signals(X, F); return X, F, S, G.outcomes(X.SPY), G.stress_controls(X, F, S), np.log(X.SPY).diff().to_numpy()


def _ev(a):
    return evaluate(*a[0], **a[1])


def job(k, yn, s, y, X, r, C, **kw):
    return ((k, yn, s.to_numpy(float), y.to_numpy(float), X.VIX.to_numpy(float), r, C[k].to_numpy(float) if k in C and yn == "R20" else None), kw)


def noise(a):
    """§6-1: 방향 정보가 없는 수익(변동성만 VIX 를 따름)."""
    S, C, v, i0, seed, reps = a; g = np.random.default_rng(seed); n = len(v); out = []
    idx = pd.RangeIndex(n)
    for q in range(reps):
        e = g.standard_t(5, n) / np.sqrt(5 / 3); sd = .8 * np.r_[v[0], v[:-1]] / 100 / np.sqrt(252); r = .08 / 252 + sd * e; r[:i0 + 1] = 0
        p = np.cumprod(1 + r); p[:i0] = np.nan; P = pd.Series(p, index=idx); Y = G.outcomes(P); lr = np.log(P).diff().to_numpy()
        for j, k in enumerate(S):
            for yn in (("R20", "T20") if k[0] == "A" else ("R20",)):
                c = C[k] if k in C else None
                out.append((seed * 1000 + q, k, yn, evaluate(k, yn, S[k], Y[yn].to_numpy(), v, lr, c if yn == "R20" else None, B=2000, seed=int(g.integers(1 << 30)), light=True)["verdict"]))
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); pd.set_option("display.width", 280, "display.max_columns", 60); mode = sys.argv[1]
    X, F, S, Y, C, r = ctx(); ds = np.array(X.index)
    with ProcessPoolExecutor(8) as ex:
        if mode == "main":
            S.to_csv(G.OUT / "20_signals.csv"); Y.to_csv(G.OUT / "21_outcomes.csv")
            jobs = [job(k, yn, S[k], Y[yn], X, r, C, B=100000 if yn in ("R20", "T20") else 20000, seed=20261227) for k in S for yn in ("R20", "T20", "R5", "R60", "T60", "V20")]
            R = pd.DataFrame(ex.map(_ev, jobs)); R["first"], R["last"] = ds[R.i0], ds[R.i1]; R["drop1_at"] = [ds[int(a)] if a == a and a is not None else None for a in R.drop1_at]
            R.drop(columns=["i0", "i1"]).to_csv(G.OUT / "22_detector_tests.csv", index=False)
            print(R[R.y == "R20"][["id", "first", "pct", "events", "indep126", "mean_on", "mean_off", "D", "lo", "hi", "blo", "bhi", "p_d", "p_s", "H1", "H2", "drop1", "Dstate", "slo", "shi", "mde_cand", "verdict"]].round(4).to_string())
            print(R[(R.y == "T20")][["id", "pct", "mean_on", "mean_off", "D", "lo", "hi", "Dvix", "vlo", "vhi", "vblo", "bias_vix", "Dvix_H1", "Dvix_H2", "Dvix_drop1", "overlap", "verdict"]].round(3).to_string())
        elif mode == "noise":
            i0 = int(np.flatnonzero(X.SPY.notna())[0]); SS, CC = {k: S[k].to_numpy(float) for k in S}, {k: C[k].to_numpy(float) for k in C}
            o = pd.DataFrame([q for z in ex.map(noise, [(SS, CC, X.VIX.to_numpy(float), i0, 100 + i, 25) for i in range(8)]) for q in z], columns="sim id y verdict".split())
            c = o[o.verdict.str.contains("후보|통과|역방향")]; c = c.assign(k=np.where(c.y == "T20", "T20 VIX 너머(후보+통과)", np.where(c.verdict == "역방향", "R20 역방향", "R20 후보+통과")))
            z = c.groupby(["k", "sim"]).size().unstack(fill_value=0).reindex(columns=o.sim.unique(), fill_value=0); z = pd.DataFrame({"평균": z.mean(axis=1), **{f"P(≥{i})": (z >= i).mean(axis=1) for i in (1, 2, 3, 4)}})
            z.to_csv(G.OUT / "11c_noise_counts.csv"); print(z.round(3).to_string()); q = o[(o.y == "T20") & o.id.isin(["A13", "A14"]) & o.verdict.str.contains("너머")]; print("A13·A14 동시:", (q.groupby("sim").size() == 2).sum() / o.sim.nunique())
            t = o.groupby(["y", "verdict", "sim"]).size().unstack(fill_value=0); t = pd.DataFrame(dict(mean=t.mean(axis=1), p_any=(t > 0).mean(axis=1), p95=t.quantile(.95, axis=1))).reset_index()
            t.to_csv(G.OUT / "11_noise_baseline.csv", index=False); o.groupby(["id", "y"]).verdict.value_counts(normalize=True).unstack(fill_value=0).round(3).to_csv(G.OUT / "11b_noise_by_detector.csv"); print(o.sim.nunique(), "회"); print(t.round(3).to_string())
        else:
            K, J = [], []

            def add(tag, k, s, Xx=X):
                for yn in ("R20",) + (("T20",) if k[0] == "A" else ()):
                    K.append((k, tag, yn)); J.append(job(k, yn, s, Y[yn], X, r, {}, B=5000, seed=5, light=True))
            V = {"A01": [("a01", .95), ("a01", 1.05)], "A02": [("a02", .95), ("a02", 1.05)], "A03": [("a03", 25), ("a03", 35)], **{k: [("q", .85), ("q", .95)] for k in ("A04", "A05", "A06", "A09", "A12", "A16")},
                 "A07": [("a07", .25), ("a07", -.25)], "A08": [("a08", 10), ("a08", 42)], "A10": [("a10", -.08), ("a10", -.12)], "A11": [("a11", -.12), ("a11", -.20)], "A13": [("a13", .02), ("a13", -.02)], "A14": [("a14", 10), ("a14", 40)],
                 "A15": [("a15", 2), ("a15", 5)], "A17": [("a17", 2), ("a17", 4)], "B01": [("b01", 5), ("b01", 20)], "B02": [("b02", .65), ("b02", .85)], "B03": [("b03", -.08), ("b03", -.12)], "B04": [("b04", 10), ("b04", 40)], "B05": [("b05", (8, 2)), ("b05", (9, 0))]}
            for k, vs in V.items():
                for a, b in vs:
                    add(f"{a}={b}", k, G.signals(X, F, **{a: b})[k])
            for k in S:
                add("공통 20080508~", k, S[k].where(S.index >= "20080508"))
            for k in ("A01", "A17", "B01"):
                add("20071204~", k, S[k].where(S.index >= "20071204"))
            add("20131001~", "A02", S.A02.where(S.index >= "20131001"))
            import sqlite3
            con = sqlite3.connect(f"file:{G.DB.as_posix()}?mode=ro", uri=True); q = lambda s: pd.read_sql("SELECT date,close FROM price_daily WHERE source='FRED' AND symbol=?", con, params=(s,)).set_index("date").close.reindex(X.index).ffill(limit=5)
            X2 = X.copy(); X2["BAA"] = q("BAA10Y").shift(1); add("BAA 1세션", "A06", G.signals(X2, G.features(X2)).A06)
            Z = G.signals(X, F, slope=q("T10Y3M").shift(2)); add("T10Y3M", "A07", Z.A07); add("T10Y3M", "A08", Z.A08)
            R = pd.DataFrame(ex.map(_ev, J)); R.insert(1, "variant", [a[1] for a in K]); keep = ["id", "variant", "y", "n", "pct", "events", "D", "lo", "hi", "p_d", "H1", "H2", "Dvix", "vlo", "vhi", "bias_vix", "verdict"]
            R[keep].to_csv(G.OUT / "29_sensitivity.csv", index=False); print(R[keep].round(4).to_string())
