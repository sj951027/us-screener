# -*- coding: utf-8 -*-
"""k03_analyze.py — SPEC §2~§7.  모드: q1 q2 rules noise robust link  (서로 독립이라 동시에 돌릴 수 있다)"""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
from scipy import stats
sys.path.insert(0, str(Path(__file__).resolve().parent))
import k02_core as K
SEED, B, L = 20261227, 50000, 24
nxt = lambda ym: pd.Index([f"{int(m[:4]) + (m[4:] == '12')}{int(m[4:]) % 12 + 1:02d}" for m in ym])     # 판단월 → 수익이 나는 달 h
ci = lambda a, al=.05: np.nanquantile(a, [al / 2, 1 - al / 2], axis=0)
two = lambda h: ((h >= "193201") & (h <= "193312")) | ((h >= "200901") & (h <= "200912"))
PER = {"전체": ("0", "9"), "1926~1989": ("0", "198912"), "1990~2026": ("199001", "9"), "2013~": ("201301", "9")}


def bsum(M, L=L, B=B, seed=SEED):
    n, k = M.shape; r = np.random.default_rng(seed); nb = int(np.ceil(n / L)); P = np.vstack([np.zeros(k), np.cumsum(np.vstack([M, M]), 0)]); T = np.zeros((B, k)); st = r.integers(0, n, (B, nb))
    for j in range(nb):
        ln = L if j < nb - 1 else n - L * (nb - 1); T += P[st[:, j] + ln] - P[st[:, j]]
    return T / n


def bidx(n, B, L=L, seed=SEED):
    r = np.random.default_rng(seed); return ((r.integers(0, n, (B, int(np.ceil(n / L))))[:, :, None] + np.arange(L)).reshape(B, -1)[:, :n]) % n


sh = lambda m, m2, n: m / np.sqrt((m2 - m * m) * n / (n - 1)) * 12 ** .5
S1 = lambda x: x.mean() / x.std(ddof=1) * 12 ** .5
mdd = lambda r: (lambda q: (q / np.maximum.accumulate(np.r_[1, q])[1:] - 1).min())(np.cumprod(1 + np.asarray(r)))


def dsharpe(r, p, **k):
    n = len(r); f = lambda q: (sh(q[..., 0], q[..., 1], n) - sh(q[..., 2], q[..., 3], n), 12 * (q[..., 0] - (q[..., 4] - q[..., 0] * q[..., 2]) / (q[..., 3] - q[..., 2] ** 2) * q[..., 2]))
    M = np.column_stack([r, r * r, p, p * p, r * p]); return f(M.mean(0)), f(bsum(M, **k))


def strat(D, x, w, lag=2):
    """유효 보유월 표: g=비용 전 규칙 수익, p=P0, w, dw(첫 유효 달 0). x = 일수익 배열."""
    e, ym = K.months(D); a, b = e[:-1] + lag, e[1:] + lag; ok = b <= len(D); w = w.reindex(ym).to_numpy(float); rows = []
    for m in np.flatnonzero(ok):
        v = x[a[m]:b[m]]
        if np.isfinite(w[m]) and np.isfinite(v).all():
            rows.append((ym[m], np.prod(1 + w[m] * v) - 1, np.prod(1 + v) - 1, w[m]))
    q = pd.DataFrame(rows, columns=["m", "g", "p", "w"]).set_index("m"); q["dw"] = q.w.diff().abs().fillna(0); q["h"] = nxt(q.index); return q


def net(q, c, T=0., LT=2):
    k = c / 1e4; return (q.g - k * (2 * q.dw + LT * T * q.w.abs())).to_numpy(), (q.p - k * LT * T).to_numpy()


def verdict(r, p, h, rule, spells, al, B=B, seed=SEED):
    (d, a), (bd, ba) = dsharpe(r, p, B=B, seed=seed); n = len(r); i = np.arange(n); f = lambda m: S1(r[m]) - S1(p[m]); pre = h < "199001"; sp = pre.sum() >= 120 and (~pre).sum() >= 120
    o = dict(dS=d, H1=f(i < n // 2), H2=f(i >= n // 2), pre90=f(pre) if sp else np.nan, post90=f(~pre) if sp else np.nan, min_leave60=min(f((i < s) | (i >= s + 60)) for s in range(0, n, 60)))
    lo, hi = ci(bd); blo, bhi = ci(bd, al); good = all(v > 0 for k, v in o.items() if k != "dS" and np.isfinite(v)); sw = rule not in ("P1", "P2")
    v = "사례 부족" if sw and spells < 5 else "통과" if good and blo > 0 and not (sw and spells < 10) else "후보" if good and lo > 0 else "역방향" if bhi < 0 else "근거 없음"
    return dict(o, lo=lo, hi=hi, blo=blo, bhi=bhi, alpha=a, alo=ci(ba)[0], ahi=ci(ba)[1], verdict=v)


es5 = lambda x: np.sort(x, axis=-1)[..., :int(np.ceil(.05 * x.shape[-1]))].mean(-1)


def crash_side(r, p, cr):
    """변동성을 맞춘 뒤 최악 5% 평균 · 크래시 달 · 나머지 달의 차."""
    f = r * p.std(ddof=1) / r.std(ddof=1); n = len(r); ix = bidx(n, 10000); R, P = r[ix], p[ix]; b = es5(R * (P.std(1, ddof=1) / R.std(1, ddof=1))[:, None]) - es5(P); lo, hi = ci(b)
    return dict(dES5=es5(f) - es5(p), dES5_lo=lo, dES5_hi=hi, crash_gain=(f - p)[cr].sum(), other_gain=(f - p)[~cr].sum(), mdd_volmatched=mdd(f), mdd_p0=mdd(p), worst_volmatched=f.min(), worst_p0=p.min())


def approx(q, s, c=25):
    """변동성만 있는 기준선의 재료: z, σ√21, 비용."""
    v = s.reindex(q.index).to_numpy() * 21 ** .5; return q.p.to_numpy() / v, v, 2 * c / 1e4 * q.dw.to_numpy()


def volnull(q, s, thr, B=5000, seed=SEED):
    z, v, k = approx(q, s); w, x = q.w.to_numpy(), q.p.to_numpy(); r = np.random.default_rng(seed); A = lambda X: (w * (X <= thr)).sum(-1) / np.maximum((X <= thr).sum(-1), 1) - w.mean()
    dS = lambda X: (lambda Y: Y.mean(-1) / Y.std(-1, ddof=1) - X.mean(-1) / X.std(-1, ddof=1))(w * X - k) * 12 ** .5
    Xs = np.maximum(v * r.permuted(np.broadcast_to(z, (B, len(z))), axis=1), -.95); As, Ds = A(Xs), dS(Xs); a, d = A(x), dS(x); sh_ = np.array([(np.roll(w, j) * (x <= thr)).sum() for j in range(12, len(w) - 11)]) / max((x <= thr).sum(), 1) - w.mean()
    return dict(A=a, p_volA=(1 + (As <= a + 1e-12).sum()) / (B + 1), A_null=As.mean(), p_volD=(1 + (Ds >= d - 1e-12).sum()) / (B + 1), dS_null=Ds.mean(), p_shiftA=(1 + (sh_ <= a + 1e-12).sum()) / (len(sh_) + 1), n_crash=int((x <= thr).sum()))


THR = {"WML": -.10, "HM": -.05}; SW = dict(P3="S1", P4="S3", P5="S4", P6="S5", P7="S6", P8="S8", P9="S9", P10="S10")


def setup():
    D = K.load(); S, a = K.signals(D); e, ym = K.months(D); W = {X: K.weights(D, S, X) for X in ("WML", "HM")}; s = {X: pd.Series(K.sd126(D[X]).to_numpy()[e], index=ym) for X in W}; return D, S, a, W, s


def rule_job(a):
    X, k, q, s, sp, c1, mk = a; al = .05 / (14 if k in K.RULES else 6); r, p = net(q, 25); h = q.h.to_numpy(str); o = dict(X=X, rule=k, first=q.index[0], n=len(q), mean_w=q.w.mean(), dw=q.dw.sum(), sharpe=S1(r), sharpe_p0=S1(p), ann=12 * r.mean(), ann_p0=12 * p.mean(), vol=r.std(ddof=1) * 12 ** .5, vol_p0=p.std(ddof=1) * 12 ** .5, spells=sp)
    o |= verdict(r, p, h, k, sp, al); t = two(h); o |= dict(drop_two=S1(r[~t]) - S1(p[~t]), dropped_months=int(t.sum())); o |= crash_side(r, p, q.p.to_numpy() <= THR[X]); o |= volnull(q, s, THR[X])
    for LL in (12, 60):
        o[f"lo{LL}"], o[f"hi{LL}"] = ci(dsharpe(r, p, L=LL, B=20000)[1][0]) if LL == 12 or k in K.RULES else (np.nan, np.nan)
    cost = []
    for c, T in ((0, 0), (10, 0), (25, 0), (50, 0), (25, .5), (25, .75), (25, 1.)):
        r2, p2 = net(q, c, T, 2 if X == "WML" else 1); cost.append(dict(X=X, rule=k, cost_bp=c, T=T, dS=S1(r2) - S1(p2), sharpe=S1(r2), sharpe_p0=S1(p2), ann_mean=12 * r2.mean()))
    o["dS_T075"] = cost[5]["dS"]; cb = None
    if c1 is not None:
        j = c1[0].index.intersection(c1[1].index); u, v = net(c1[0].loc[j], 25)[0], net(c1[1].loc[j], 25)[0]; (d, _), (bd, _) = dsharpe(u, v); cb = dict(X=X, rule=k, n=len(j), dS=d, lo=ci(bd)[0], hi=ci(bd)[1])
    if X == "HM":
        m = mk.reindex(q.index).to_numpy(); tt = lambda z: (S1(m + z), mdd(m + z)); Z = np.column_stack([np.ones(len(r)), p, m]); o |= dict(tot_sharpe=tt(r)[0], tot_sharpe_p0=tt(p)[0], tot_mdd=tt(r)[1], tot_mdd_p0=tt(p)[1], alpha_mkt=12 * np.linalg.lstsq(Z, r, rcond=None)[0][0])
    return o, cost, cb


def main(mode):
    pd.set_option("display.width", 260, "display.max_columns", 60); D, S, aux, W, sg = setup(); O = K.OUT; H = lambda c: K.hold(D, D[c])[0]
    M = pd.DataFrame({c: H(c) for c in ("WML", "HM", "Mkt", "RF", "Hi", "Lo")}); M["h"] = nxt(M.index); M["B"] = S.S1.reindex(M.index); M["mx"] = M.Mkt - M.RF
    if mode == "q1":
        V = M.dropna(subset=["WML"]); R = []
        for nm, (a, b) in PER.items():
            q = V[(V.h >= a) & (V.h <= b)]; R.append(dict(period=nm, n=len(q), wml=q.WML.mean(), hm=q.HM.mean(), hi_sharpe=S1(q.Hi - q.RF), wml_le10=int((q.WML <= -.1).sum()), wml_le20=int((q.WML <= -.2).sum()), hm_le5=int((q.HM <= -.05).sum()), hm_le10=int((q.HM <= -.1).sum()), wml_worst=q.WML.min(), hm_worst=q.HM.min(), wml_skew=stats.skew(q.WML), alt_le10=int(((q.Hi - q.Lo) <= -.1).sum())))
        R = pd.DataFrame(R); R.to_csv(O / "10_freq.csv", index=False); print(R.round(4).to_string()); C = []; bk = lambda m: np.digitize(m, [-.05, 0, .05], right=True)
        for nm in ("전체", "1926~1989", "1990~2026"):
            q = V.dropna(subset=["B"]); q = q[(q.h >= PER[nm][0]) & (q.h <= PER[nm][1])]; g = bk(q.Mkt.to_numpy())
            for b in (0, 1):
                for k in (0, 1, 2, 3, 9):
                    m = ((q.B == b) & ((g == k) | (k == 9))).to_numpy().astype(float); o = dict(period=nm, B=b, bucket=["≤−5%", "−5~0", "0~+5", ">+5%", "", "", "", "", "", "모두"][k], n=int(m.sum()))
                    if m.sum():
                        T = bsum(np.column_stack([m, m * q.WML, m * q.HM]))
                        with np.errstate(all="ignore"):
                            w, hh = T[:, 1] / T[:, 0], T[:, 2] / T[:, 0]; w[T[:, 0] < 1e-9] = hh[T[:, 0] < 1e-9] = np.nan
                        z = q[m == 1]; o |= dict(wml=z.WML.mean(), wlo=ci(w)[0], whi=ci(w)[1], hm=z.HM.mean(), hlo=ci(hh)[0], hhi=ci(hh)[1], hi=z.Hi.mean(), crash=(z.WML <= -.1).mean(), hcrash=(z.HM <= -.05).mean(), worst=z.WML.min(), hworst=z.HM.min())
                    C.append(o)
        C = pd.DataFrame(C); C.to_csv(O / "11_cells.csv", index=False); print(C.round(4).to_string())
        q = V.dropna(subset=["B"]); E = []
        for y in ("WML", "HM"):
            for nm in ("전체", "1926~1989", "1990~2026"):
                z = q[(q.h >= PER[nm][0]) & (q.h <= PER[nm][1])]; Z = np.column_stack([np.ones(len(z)), z.B, z.mx, z.B * z.mx, z.B * (z.mx > 0) * z.mx]); yy = z[y].to_numpy(); P = np.column_stack([Z[:, i] * Z[:, j] for i in range(5) for j in range(5)] + [Z[:, i] * yy for i in range(5)])
                f = lambda T: np.linalg.solve(T[..., :25].reshape(-1, 5, 5) + 1e-14 * np.eye(5), T[..., 25:, None])[..., 0]; be, bb = f(P.mean(0)[None])[0], f(bsum(P)); E += [dict(y=y, period=nm, coef=c, est=be[i], lo=ci(bb[:, i])[0], hi=ci(bb[:, i])[1]) for i, c in enumerate(["a", "a_B", "b", "b_B", "b_BU"])]
        E = pd.DataFrame(E); E.to_csv(O / "12_regression.csv", index=False); print(E.round(4).to_string())
        m1, m0 = ((q.B == 1) & (q.Mkt > .05)).to_numpy().astype(float), ((q.B == 1) & (q.Mkt <= .05)).to_numpy().astype(float); T = bsum(np.column_stack([m1, m0, m1 * q.WML, m0 * q.WML])); d = T[:, 2] / T[:, 0] - T[:, 3] / T[:, 1]; print("B 안 급반등−나머지 WML", round(q.WML[m1 == 1].mean() - q.WML[m0 == 1].mean(), 4), ci(d).round(4))
        sig = S.reindex(V.index); lab = sig.apply(lambda r: " ".join(k for k in S if r[k] == 1), axis=1)
        for y in ("WML", "HM"):
            t = V.assign(signals=lab).sort_values(y).head(15)[["h", "WML", "HM", "Hi", "Lo", "Mkt", "B", "signals"]]; t.to_csv(O / f"13_worst_{y}.csv"); print(t.round(3).to_string())
        I = np.r_[1, np.cumprod(1 + V.WML.to_numpy())]; hh = np.r_[["시작"], V.h.to_numpy(str)]; pk, ep = 0, []
        for i in range(1, len(I) + 1):
            if i == len(I) or I[i] >= I[pk]:
                if i - pk > 1:
                    tr = pk + int(np.argmin(I[pk:i])); ep.append(dict(peak=hh[pk], trough=hh[tr], recover=hh[i] if i < len(I) else "미회복", dd=I[tr] / I[pk] - 1, down_m=tr - pk, total_m=i - pk))
                pk = i
        ep = pd.DataFrame(ep).sort_values("dd").head(8); ep.to_csv(O / "14_wml_drawdowns.csv", index=False); print(ep.round(3).to_string()); Z = []
        c = K.ro(K.KF)
        for b, nm in ((K.EW, "동일가중"), (K.VW, "가치가중")):
            P = pd.read_sql("SELECT date,col,ret/100 r FROM daily WHERE file=? AND block=?", c, params=(K.P10, b)).pivot(index="date", columns="col", values="r"); G = np.cumprod(1 + P, axis=0); R20 = G.shift(-21) / G.shift(-1) - 1; x = R20["Hi PRIOR"] - R20.mean(axis=1, skipna=False); z = x[::-1].rolling(20).mean()[::-1]
            pd.DataFrame(dict(x20=x, Z=z)).to_csv(O / f"15_Z_{'ew' if b == K.EW else 'vw'}.csv")
            for pn, (a, bb) in {"전체": ("0", "9"), "1927~1989": ("1927", "1990"), "1990~2012": ("1990", "2013"), "2013~": ("2013", "9")}.items():
                u = z[(z.index >= a) & (z.index < bb)].dropna()
                for th in (-.05, -.10, -.1542):
                    f = np.flatnonzero(u.to_numpy() <= th); n, last = 0, -999
                    for i in f:
                        if i - last > 40:
                            n, last = n + 1, i
                    Z.append(dict(weight=nm, period=pn, thr=th, n=len(u), share=len(f) / len(u), cases=n, min=u.min(), min_at=u.idxmin()))
        Z = pd.DataFrame(Z); Z.to_csv(O / "15_Z_summary.csv", index=False); print(Z.round(4).to_string())
    elif mode == "q2":
        R = []; vs = {k: S[k] for k in S}; S0, _ = K.signals(D, s10_from="0"); vs["S10(2006-07~)"] = S0.S10; vs["S8(2003-09~)"] = S.S8.where(S.index >= "200309"); vs["S9(2003-09~)"] = S.S9.where(S.index >= "200309"); vs["사후: B·반등(>0)"] = (S.S1 * (M.Mkt.reindex(S.index) > 0)).where(M.Mkt.reindex(S.index).notna())
        for k, s in vs.items():
            q = M.assign(s=s.reindex(M.index)).dropna(subset=["s", "WML"]); al = .05 / (28 if k in SIG17 else 12)
            for y, v in (("WML", q.WML), ("HM", q.HM), ("WML≤−10%", (q.WML <= -.1).astype(float)), ("HM≤−5%", (q.HM <= -.05).astype(float))):
                o, v = q.s.to_numpy(), v.to_numpy(); T = bsum(np.column_stack([o, 1 - o, o * v, (1 - o) * v])); bad = (T[:, 0] < 1e-9) | (T[:, 1] < 1e-9)
                with np.errstate(all="ignore"):
                    d = np.where(bad, np.nan, T[:, 2] / T[:, 0] - T[:, 3] / T[:, 1])
                r = dict(signal=k, y=y, n=len(q), on=int(o.sum()), spells=K.spells(s), mean_on=v[o == 1].mean(), mean_off=v[o == 0].mean(), D=v[o == 1].mean() - v[o == 0].mean(), lo=ci(d)[0], hi=ci(d)[1], blo=ci(d, al)[0], bhi=ci(d, al)[1], discarded=bad.mean(), welch_p=stats.ttest_ind(v[o == 1], v[o == 0], equal_var=False).pvalue)
                if "≤" in y:
                    r |= dict(recall=o[v == 1].mean(), precision=v[o == 1].mean(), base=v.mean(), crashes=int(v.sum()))
                R.append(r)
        R = pd.DataFrame(R); R.to_csv(O / "20_signals.csv", index=False); print(R.round(4).to_string())
        sh_on = pd.DataFrame({k: {pn: S[k].reindex(M.index)[(M.h >= a) & (M.h <= b)].mean() for pn, (a, b) in PER.items()} for k in S}).T; sh_on.to_csv(O / "21_signal_share.csv"); print(sh_on.round(3).to_string())
    elif mode == "rules":
        Q = {(X, k): strat(D, D[X].to_numpy(), W[X][k]) for X in W for k in K.RULES + K.RULES90}; J = []
        for (X, k), q in Q.items():
            c1 = None if k in ("P1", "P2") else (strat(D, D[X].to_numpy(), W[X].P1 * W[X][k]), Q[(X, "P1")]); J.append((X, k, q, sg[X], K.spells(S[SW[k]]) if k in SW else np.nan, c1, M.mx))
        with ProcessPoolExecutor(8) as ex:
            Z = list(ex.map(rule_job, J))
        R = pd.DataFrame([z[0] for z in Z]); C = pd.DataFrame([x for z in Z for x in z[1]]); CB = pd.DataFrame([z[2] for z in Z if z[2]]); R["tag"] = np.where(R.drop_two <= 0, "두 사건에 의존 ", "") + np.where(R.dS_T075 <= 0, "교체 비용을 넣으면 사라짐", "")
        for X in W:      # 묶음 안 Holm
            for f in (K.RULES, K.RULES90):
                g = R[(R["X"] == X) & R.rule.isin(f)].index if False else R[R.rule.isin(f)].index; pv = R.loc[g, "p_volA"].sort_values(); R.loc[pv.index, "p_volA_holm"] = np.minimum(1, np.maximum.accumulate(pv.to_numpy() * np.arange(len(pv), 0, -1)))
        R.to_csv(O / "30_rules.csv", index=False); C.to_csv(O / "31_costs.csv", index=False); CB.to_csv(O / "32_on_top_of_P1.csv", index=False); cm = []
        for X in W:
            for k in K.RULES:
                q = Q[(X, k)]; q = q[q.index >= "193908"]; r, p = net(q, 25); cm.append(dict(X=X, rule=k, n=len(q), sharpe=S1(r), sharpe_p0=S1(p), dS=S1(r) - S1(p), mdd_vm=mdd(r * p.std(ddof=1) / r.std(ddof=1)), mdd_p0=mdd(p)))
            for k in ("P1", "P2"):      # w 를 [0,1] 로 자른 판
                q = strat(D, D[X].to_numpy(), W[X][k].clip(0, 1)); r, p = net(q, 25); cm.append(dict(X=X, rule=k + " [0,1]", n=len(q), sharpe=S1(r), sharpe_p0=S1(p), dS=S1(r) - S1(p), mdd_vm=mdd(r * p.std(ddof=1) / r.std(ddof=1)), mdd_p0=mdd(p)))
            o = (1 - S.S1 * (M.Mkt.reindex(S.index) > 0)).where(S.S1.notna() & M.Mkt.reindex(S.index).notna()); q = strat(D, D[X].to_numpy(), o); r, p = net(q, 25); cm.append(dict(X=X, rule="사후(실행 불가)", n=len(q), sharpe=S1(r), sharpe_p0=S1(p), dS=S1(r) - S1(p), mdd_vm=mdd(r * p.std(ddof=1) / r.std(ddof=1)), mdd_p0=mdd(p)))
        cm = pd.DataFrame(cm); cm.to_csv(O / "33_common_and_oracle.csv", index=False)
        print(R[["X", "rule", "first", "n", "mean_w", "spells", "sharpe_p0", "sharpe", "dS", "lo", "hi", "blo", "bhi", "H1", "H2", "pre90", "post90", "min_leave60", "drop_two", "dS_T075", "verdict"]].round(3).to_string()); print(R[["X", "rule", "n_crash", "A", "A_null", "p_volA", "p_volA_holm", "p_shiftA", "p_volD", "dS_null", "dES5", "dES5_lo", "dES5_hi", "crash_gain", "other_gain", "worst_p0", "worst_volmatched", "mdd_p0", "mdd_volmatched", "tag"]].round(3).to_string()); print(CB.round(3).to_string()); print(cm.round(3).to_string()); print(C.pivot_table(index=["X", "rule"], columns=["T", "cost_bp"], values="dS").round(3).to_string()); print(R[R["X"] == "HM"][["rule", "tot_sharpe_p0", "tot_sharpe", "tot_mdd_p0", "tot_mdd", "alpha_mkt"]].round(3).to_string())
    elif mode == "noise":
        J = [(X, k, strat(D, D[X].to_numpy(), W[X][k]), sg[X], K.spells(S[SW[k]]) if k in SW else 0) for X in W for k in K.RULES + K.RULES90]
        with ProcessPoolExecutor(8) as ex:
            Z = pd.DataFrame([x for z in ex.map(noise_job, [(J, i) for i in range(8)]) for x in z], columns=["base", "rep", "X", "rule", "verdict"])
        Z.to_csv(O / "40_chance_raw.csv", index=False); R = pd.read_csv(O / "30_rules.csv") if (O / "30_rules.csv").exists() else None; o = []
        for b in ("가짜 시점", "변동성만"):
            for nm, f in (("P1~P7", K.RULES), ("P8~P10", K.RULES90)):
                z = Z[(Z.base == b) & Z.rule.isin(f)]; c = z.verdict.isin(["후보", "통과"]).groupby(z.rep).sum(); act = int(R[R.rule.isin(f)].verdict.isin(["후보", "통과"]).sum()) if R is not None else -1; o.append(dict(base=b, family=nm, mean=c.mean(), p_any=(c >= 1).mean(), q95=c.quantile(.95), actual=act, p_ge_actual=(c >= act).mean(), reps=len(c)))
        o = pd.DataFrame(o); o.to_csv(O / "41_chance.csv", index=False); print(o.round(3).to_string()); print(Z.groupby(["base", "X", "rule"]).verdict.apply(lambda v: v.isin(["후보", "통과"]).mean()).unstack().round(3).to_string())
    elif mode == "robust":
        R = []; add = lambda nm, k, q: (lambda r, p: R.append(dict(case=nm, rule=k, n=len(q), sharpe_p0=S1(p), sharpe=S1(r), dS=S1(r) - S1(p), lo=ci(dsharpe(r, p, B=20000)[1][0])[0], hi=ci(dsharpe(r, p, B=20000)[1][0])[1])))(*net(q, 25)); wm = K.weights(D, S, "Mom")
        pm = pd.read_sql("SELECT block,col,date,ret/100 r FROM daily WHERE file='10_Portfolios_Prior_12_2' AND col IN('Hi PRIOR','Lo PRIOR') AND block LIKE '%Returns%'", K.ro(K.KF)).pivot(index=["block", "date"], columns="col", values="r")
        for k in ("P1", "P2", "P4"):
            q = strat(D, D.WML.to_numpy(), W["WML"][k]); add("본 측정", k, q); add("2013~", k, q[q.h >= "201301"]); add("공식 Mom(2×3)", k, strat(D, D.Mom.to_numpy(), wm[k])); add("체결 하루 더 늦춤", k, strat(D, D.WML.to_numpy(), W["WML"][k], lag=3))
            for b in pm.index.levels[0]:
                x = pm.loc[b]; x = x["Hi PRIOR"] - x["Lo PRIOR"]
                for j, nm in ((1, "바로 체결(실행 불가)"), (2, "한 달 늦춤")):
                    w = W["WML"][k].dropna(); hh = nxt(w.index) if j == 1 else nxt(nxt(w.index)); w2 = pd.DataFrame(dict(w=w.to_numpy()), index=hh); w2["p"] = x.reindex(hh); w2 = w2.dropna(); w2["g"] = w2.w * w2.p; w2["dw"] = w2.w.diff().abs().fillna(0); add(f"월별 구성 {'동일' if 'Equal' in b else '가치'}가중 · {nm}", k, w2)
        R = pd.DataFrame(R); R.to_csv(O / "35_robust.csv", index=False); print(R.round(3).to_string())
    elif mode == "link":
        P = pd.read_csv(K.HERE.parent / "out_macro_10y" / "30_screener_anchors.csv", dtype={"date": str}).set_index("date"); xe, xv = [pd.read_csv(O / f"15_Z_{t}.csv", dtype={"date": str}).set_index("date").x20 for t in ("ew", "vw")]; i = {d: k for k, d in enumerate(D.index)}; hm = D.HM.to_numpy(); hv = {d: np.prod(1 + hm[i[d] + 2:i[d] + 22]) - 1 for d in P.index if d in i and i[d] + 22 <= len(D)}
        J = pd.DataFrame(dict(xs=P.top50 - P.ew, xs_w=P.top50_w - P.ew_w, hi_ew=xe, hi_vw=xv, hm=pd.Series(hv))).reindex(P.index).dropna(subset=["xs", "hm", "hi_ew"]); J.to_csv(O / "50_link_anchors.csv"); print(len(J), J.index[0], J.index[-1]); print(J.corr().round(3).to_string()); print(J.mean().round(4).to_dict()); b = np.polyfit(J["hi_ew"], J["xs"], 1); print("top50초과 = %.3f + %.2f × Hi초과" % (b[1], b[0]))
        T = M[M.h >= "202408"].join(S)[["h", "WML", "HM", "Hi", "Mkt"] + list(S)]; T.to_csv(O / "51_recent_months.csv"); print(T.round(3).to_string())


SIG17 = [f"S{i}" for i in range(1, 8)]


def noise_job(a):
    J, w = a; out = []
    for rep in range(w, 200, 8):
        g = np.random.default_rng([SEED, rep]); u = g.random(); perm = g.random(3000)
        for X, k, q, s, sp in J:
            al = .05 / (14 if k in K.RULES else 6); n = len(q); h = q.h.to_numpy(str); x = q.p.to_numpy(); j = 60 + int(u * (n - 119)); wv = np.roll(q.w.to_numpy(), j); dw = np.abs(np.diff(wv, prepend=wv[0])); xd = DAILY[X]
            r = np.array([np.prod(1 + ww * xd[m]) - 1 for ww, m in zip(wv, q.index)]) - 5e-3 * dw; out.append(("가짜 시점", rep, X, k, verdict(r, x, h, k, sp, al, B=2000, seed=rep)["verdict"]))
            z, v, c = approx(q, s); o = np.argsort(perm[[POS[m] for m in q.index]]); y = np.maximum(v * z[o], -.95); out.append(("변동성만", rep, X, k, verdict(q.w.to_numpy() * y - c, y, h, k, sp, al, B=2000, seed=rep)["verdict"]))
    return out


def _daily():
    D = K.load(); e, ym = K.months(D); return {X: {m: D[X].to_numpy()[a + 2:b + 2] for m, a, b in zip(ym[:-1], e[:-1], e[1:])} for X in THR}, {m: i for i, m in enumerate(ym)}


if len(sys.argv) > 1 and "noise" in sys.argv or __name__ == "__mp_main__":
    DAILY, POS = _daily()
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); main(sys.argv[1])
