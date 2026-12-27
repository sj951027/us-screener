# -*- coding: utf-8 -*-
"""s04_mix.py — SPEC §3 섞기 · §4 회귀. out/2*.csv · 30_link.csv."""
import itertools, sys
import numpy as np, pandas as pd
import s02_core as c, s03_shield as s3
from s03_shield import Boot, boot, r6, OUT, SHN
A9 = .05 / 9; SL = ["MOM"] + SHN; R = {"R1": {"MOM": .5, "VAL": .5}, "R2": {"MOM": .5, "PROF": .5}, "R3": {"MOM": .5, "INV": .5}, "R4": {"MOM": .5, "SIZE": .5}, "R5": {"MOM": .5, "LVOL": .5}, "R6": {"MOM": .5, "VAL": 1 / 6, "PROF": 1 / 6, "LVOL": 1 / 6}, "R7": dict(MOM=.25, VAL=.25, PROF=.25, LVOL=.25)}
F4 = ["MOM", "VAL", "PROF", "LVOL"]; RL = list(R) + ["R8", "R9"]; TT = dict(MOM=.75, LVOL=.5, VAL=.06, PROF=.06, INV=.06, SIZE=.06, REST=0.)
NM = {1: "악화", 2: "샤프 개선 확인", 3: "샤프 개선 후보", 4: "기간에 따라 흔들림", 5: "재료가 시장보다 나음(모멘텀 단독보다 낫다는 근거는 없음)", 6: "저베타 효과", 7: "모멘텀을 줄인 효과", 8: "근거 없음"}
REB = {"M": lambda m: True, "Q": lambda m: m % 3 == 1, "Y": lambda m: m == 1}


def minvar(S):
    best = None
    for k in range(1, 5):
        for q in itertools.combinations(range(4), k):
            q = list(q); w = np.linalg.solve(S[np.ix_(q, q)], np.ones(k)); w = w / w.sum()
            if (w >= -1e-12).all():
                v = w @ S[np.ix_(q, q)] @ w
                if best is None or v < best[0]:
                    z = np.zeros(4); z[q] = np.maximum(w, 0); best = (v, z / z.sum())
    return best[1]


def targets(X, rule, win=60, lag=0, start="196807"):
    """목표 비중표(열 = 슬리브). R8 · R9 는 h−win−lag … h−1−lag 의 수익으로."""
    if rule in R:
        return pd.DataFrame(R[rule], index=X.index)
    V = X[F4].to_numpy(); o = np.full((len(X), 4), np.nan)
    for i in range(win + lag, len(X)):
        z = V[i - win - lag:i - lag]; o[i] = (lambda s: (1 / s) / (1 / s).sum())(z.std(axis=0, ddof=1)) if rule == "R8" else minvar(np.cov(z.T))
    return pd.DataFrame(o, X.index, F4).loc[start:]


def run(r, W, L, freq="M", cost=0., T=None):
    """SPEC 회계. → 순수익, 실제 비중(그달 초)."""
    r, tg, L = r[W.columns].loc[W.index].to_numpy(), W.to_numpy(), np.asarray(L, float); mon = [int(h[4:]) for h in W.index]; n = len(tg); out, act = np.empty(n), np.empty_like(tg); w = tg[0]
    for i in range(n):
        k = 0.
        if i and REB[freq](mon[i]):
            k = cost * (L * np.abs(tg[i] - w)).sum(); w = tg[i]
        act[i] = w; G = w @ r[i]; out[i] = G - k - (0 if T is None else .0025 * (w * L * T).sum()); w = w * (1 + r[i]) / (1 + G)
    return pd.Series(out, W.index), pd.DataFrame(act, W.index, W.columns)


sh = lambda e: e.mean() / e.std(ddof=1) * 12 ** .5


def path(r, ex):
    """r: (…×n) 총수익(또는 요인판 수익), ex: 초과수익. → 연수익, MDD, 칼마, 최악1·3·12, ES5."""
    n = r.shape[-1]; lg = np.cumsum(np.log1p(r), axis=-1); z = np.zeros(lg.shape[:-1] + (1,), lg.dtype); L0 = np.concatenate([z, lg], axis=-1); mdd = np.expm1((L0 - np.maximum.accumulate(L0, axis=-1)).min(-1)); ann = np.expm1(lg[..., -1] * 12 / n); wk = lambda k: np.expm1((L0[..., k:] - L0[..., :-k]).min(-1)); m = -(-n // 20)
    return dict(ann=ann, mdd=mdd, calmar=ann / -mdd, worst1=r.min(-1), worst3=wk(3), worst12=wk(12), es5=np.partition(ex, m - 1, axis=-1)[..., :m].mean(-1))


def point(r, rf, mkt=None):
    ex = r - rf; o = path(r.to_numpy(), ex.to_numpy()); o.update(vol=r.std(ddof=1) * 12 ** .5, sharpe=sh(ex))
    if mkt is not None:
        o["ir"] = sh(r - mkt)
    return o


class Panel:
    def __init__(s, pn, D, S, start="196307", end="202610"):
        s.pn, I = pn, D.index[(D.index >= start) & (D.index <= end)]; s.X = S.loc[I].copy(); s.D = D.loc[I]; s.rf = s.D.RF if pn == "LO" else s.D.RF * 0; s.X["REST"] = s.D.Mkt if pn == "LO" else 0.; s.lg = 1. if pn == "LO" else 2.

    def L(s, cols):
        return [s.lg if k != "REST" or s.pn == "LO" else 0. for k in cols]

    def rule(s, W, freq="M", cost=.0025, T=False):
        t = lambda cols: np.array([TT[k] for k in cols]) if T else None; r, a = run(s.X, W, s.L(W.columns), freq, cost, t(W.columns)); W1 = pd.DataFrame({"MOM": W.MOM, "REST": 1 - W.MOM}); r1, _ = run(s.X, W1, s.L(W1.columns), freq, cost, t(W1.columns)); c0 = s.X.MOM.loc[W.index] - (.0025 * s.lg * TT["MOM"] if T else 0)
        return r, a, c0, r1

    def parts(s, r, a, c0, r1):
        """C2 재료: a·(M−RF), (1−a)·x, q."""
        d = s.D.loc[r.index]; w = a.MOM; oth = [k for k in a.columns if k != "MOM"]; q = (a[oth] * s.X.loc[r.index, oth]).sum(axis=1) / (1 - w) - s.rf.loc[r.index]
        return pd.DataFrame(dict(r=r - s.rf.loc[r.index], c0=c0 - s.rf.loc[r.index], c1=r1 - s.rf.loc[r.index], u=w * (s.X.MOM.loc[r.index] - s.rf.loc[r.index]), v=(1 - w) * d.x, q=q, x=d.x)), w


def sharpes(P, b=None, C2=True):
    """충분통계량으로 샤프들. b=None 이면 점추정. → dict of arrays: r, c0, c1, c2."""
    V = P.to_numpy(); n = len(V); cols = list(P); pr = [(i, i) for i in range(5)] + [(3, 4), (5, 6), (6, 6)]; Z = np.column_stack([V] + [V[:, i] * V[:, j] for i, j in pr]); S = Z.sum(0)[None] if b is None else b.sums(Z); m = S[:, :7] / n; q = {p: (S[:, 7 + k] / n - m[:, p[0]] * m[:, p[1]]) * n / (n - 1) for k, p in enumerate(pr)}; f = 12 ** .5
    o = {nm: m[:, i] / np.sqrt(np.where(q[(i, i)] > 0, q[(i, i)], np.nan)) * f for i, nm in enumerate(("r", "c0", "c1"))}
    if C2:
        be = q[(5, 6)] / q[(6, 6)]; o["c2"] = (m[:, 3] + be * m[:, 4]) / np.sqrt(q[(3, 3)] + be ** 2 * q[(4, 4)] + 2 * be * q[(3, 4)]) * f
    return o


def ci(b, a=A9):
    return dict(sd=np.nanstd(b, ddof=1), lo95=np.nanquantile(b, .025), hi95=np.nanquantile(b, .975), loB=np.nanquantile(b, a / 2), hiB=np.nanquantile(b, 1 - a / 2))


def deltas(P, lo, b=None):
    o = sharpes(P, b); d = {"dS0": o["r"] - o["c0"], "dS1": o["r"] - o["c1"], "S_C1_minus_C0": o["c1"] - o["c0"]}
    if lo:
        d["dS2"] = o["r"] - o["c2"]
    return d


def load():
    D, U, LS, LSe, _ = s3.data(); lo = U[""][SHN].copy(); lo.insert(0, "MOM", D.Hi); ls = LS.copy(); ls.insert(0, "MOM", D.WML); return D, U, LSe, {"LO": lo, "LS": ls}


def main():
    D, U, LSe, S = load(); met, cis, lab, pth, wgt, ex = [], [], [], [], [], []; add = lambda k, p, lo=np.nan, hi=np.nan: ex.append((k, float(p), lo, hi)); q10 = round(np.quantile(D.HM["196307":], .1), 6); keep = {}
    A = pd.read_csv(OUT / "11_labels.csv"); A = A[(A.X == "HM") & (A.scope == "nonbear")].set_index(["panel", "shield"]).label_no; per = {"all": ("0", "9"), "H1": ("0", "199412"), "H2": ("199501", "9"), "y2013": ("201301", "9")}
    for pn in ("LO", "LS"):
        p = Panel(pn, D, S[pn]); lo = pn == "LO"; mk = p.D.Mkt if lo else None
        for nm, st in (("C0_fixed", "196307"), ("C0_dyn", "196807")):
            for pe, (a, b) in per.items():
                r = p.X.MOM.loc[st:][lambda z: (z.index >= a) & (z.index <= b)]; met += [dict(panel=pn, rule=nm, freq="M", cost=0, period=pe, metric=k, point=float(v)) for k, v in point(r, p.rf.loc[r.index], None if mk is None else mk.loc[r.index]).items()]
                if lo:
                    r = mk.loc[r.index]; met += [dict(panel=pn, rule=nm.replace("C0", "Mkt"), freq="M", cost=0, period=pe, metric=k, point=float(v)) for k, v in point(r, p.rf.loc[r.index]).items()]
        for ru in RL:
            W = targets(p.X, ru)
            for fr in "MQY":
                for co in (0, 10, 25, 50):
                    r, a, c0, r1 = p.rule(W, fr, co / 1e4); Q, w = p.parts(r, a, c0, r1)
                    for pe, (x, y) in per.items():
                        m = (r.index >= x) & (r.index <= y); z = point(r[m], p.rf.loc[r.index[m]], None if mk is None else mk.loc[r.index[m]]); z.update({k: v[0] for k, v in deltas(Q[m], lo).items() if k[0] == "d"}); met += [dict(panel=pn, rule=ru, freq=fr, cost=co, period=pe, metric=k, point=float(v)) for k, v in z.items()]
                        if fr == "M" and co == 25 or pe == "all":
                            pass
                    if (fr, co) != ("M", 25):
                        if pe == "y2013" and co == 25:
                            pt, bs = deltas(Q, lo), deltas(Q, lo, boot(len(Q))); cis += [dict(panel=pn, rule=ru, period=f"all_{fr}", metric=k, point=pt[k][0], **ci(bs[k])) for k in pt]
                        continue
                    # ── 주 설정: 매월 · 25bp ──
                    keep[pn, ru] = (r, Q); pt, bs = deltas(Q, lo), deltas(Q, lo, boot(len(Q))); g = {k: ci(v) for k, v in bs.items()}; cis += [dict(panel=pn, rule=ru, period="all", metric=k, point=pt[k][0], **g[k]) for k in pt]
                    for pe in ("H1", "H2", "y2013"):
                        z = Q[(Q.index >= per[pe][0]) & (Q.index <= per[pe][1])]; pz, bz = deltas(z, lo), deltas(z, lo, boot(len(z))); cis += [dict(panel=pn, rule=ru, period=pe, metric=k, point=pz[k][0], **ci(bz[k])) for k in pz]
                    ch = np.arange(len(Q)) // 60; bad = []
                    for nm, m in [("앞반", Q.index <= "199412"), ("뒷반", Q.index >= "199501")] + [(f"{Q.index[j * 60]}~ 빼기", ch != j) for j in range(ch.max() + 1)]:
                        z = deltas(Q[m], lo); bad += [f"{nm} {k}" for k in ("dS0", "dS1") if z[k][0] <= 0]
                    l0, l1 = g["dS0"], g["dS1"]; ok = not bad
                    if (l0["hiB"] if lo else l0["hi95"]) < 0: n = 1
                    elif lo and l0["loB"] > 0 and l1["loB"] > 0 and ok: n = 2
                    elif l0["lo95"] > 0 and l1["lo95"] > 0: n = 3 if ok else 4
                    elif lo and l1["lo95"] > 0: n = 5 if g["dS2"]["lo95"] > 0 else 6
                    elif lo and g["S_C1_minus_C0"]["lo95"] > 0 and l1["lo95"] <= 0 <= l1["hi95"]: n = 7
                    else: n = 8
                    tg = []; un = [k for k in W.columns if k != "MOM" and A[pn, k] not in (2, 3)]
                    if un: tg.append("방패로 확인되지 않은 재료(" + "·".join(s3.KO[k] for k in un) + ")")
                    z = [q for q in cis if q["panel"] == pn and q["rule"] == ru and q["period"] == "y2013" and q["metric"] == "dS0"][0]
                    if z["lo95"] <= 0 <= z["hi95"]: tg.append("2013년 뒤 확인 안 됨")
                    if a.MOM.mean() < .1: tg.append("모멘텀을 사실상 버린 규칙")
                    edge = [k for k in ("dS0", "dS1") for e in ("lo95", "loB") if abs(g[k][e]) < .1 * g[k]["sd"]]; lab.append(dict(panel=pn, rule=ru, label_no=n, label=NM[n], stable=ok, fail=" · ".join(bad), edge="·".join(edge), tags=" · ".join(tg), mean_mom_weight=a.MOM.mean(), share_zero_mom=(W.MOM <= 0).mean()))
                    G = (a * p.X.loc[a.index, a.columns]).sum(axis=1); wgt += [dict(panel=pn, rule=ru, sleeve=k, mean_w=a[k].mean(), min_w=a[k].min(), max_w=a[k].max(), risk_share=(a[k] * p.X.loc[a.index, k]).cov(G) / G.var()) for k in a]
                    # 버팀 몫: 주 급락 달에 모멘텀 아닌 쪽이 보탠 크기
                    d = p.D.loc[Q.index]; K = ((r6(d.HM) <= q10) & (d.B == 0)).to_numpy().astype(float); cu = ((1 - w) * (Q.q + (d.RF - d.Mx if lo else 0))).to_numpy(); s = boot(len(Q)).sums(np.column_stack([K, K * cu])); cis.append(dict(panel=pn, rule=ru, period="all", metric="cushion", point=(K * cu).sum() / K.sum(), **ci(s[:, 1] / s[:, 0])))
                    # 경로 지표 1만 회
                    bp = _path_boot(len(Q)); rr, cc, rf = (np.asarray(v, float) for v in (r, c0, p.rf.loc[r.index])); f = lambda R_, C_, F_: _pd(R_, C_, F_); pp = f(rr[None], cc[None], rf[None]); acc = {k: [] for k in pp}
                    for ix in np.array_split(bp, 10):
                        for k, v in f(rr[ix], cc[ix], rf[ix]).items(): acc[k].append(v)
                    pth += [dict(panel=pn, rule=ru, metric=k, point=float(v[0]), lo95=np.quantile(np.concatenate(acc[k]), .025), hi95=np.quantile(np.concatenate(acc[k]), .975)) for k, v in pp.items()]
            # 견고성
            r, a, c0, r1 = p.rule(W, "M", .0025, T=True); Q, _ = p.parts(r, a, c0, r1); z = deltas(Q, lo); add(f"Tcost|{pn}|{ru}|dS0", z["dS0"][0]); add(f"Tcost|{pn}|{ru}|dS1", z["dS1"][0]); add(f"Tcost|{pn}|{ru}|sharpe", sharpes(Q)["r"][0]); add(f"Tcost|{pn}|{ru}|C0", sharpes(Q)["c0"][0])
            if ru in ("R8", "R9"):
                for nm, kw in (("lag1", dict(lag=1, start="196808")), ("win36", dict(win=36))):
                    Q, _ = p.parts(*p.rule(targets(p.X, ru, **kw))); z = deltas(Q, lo); add(f"{nm}|{pn}|{ru}|sharpe", sharpes(Q)["r"][0]); [add(f"{nm}|{pn}|{ru}|{k}", z[k][0]) for k in ("dS0", "dS1")]
        if lo:
            t = U["10"][SHN].copy(); t.insert(0, "MOM", D.Hi); p10 = Panel(pn, D, t)
            for ru in RL:
                Q, _ = p10.parts(*p10.rule(targets(p10.X, ru))); z, b = deltas(Q, True), deltas(Q, True, boot(len(Q))); [add(f"dec|{pn}|{ru}|{k}", z[k][0], *np.quantile(b[k], [.025, .975])) for k in ("dS0", "dS1")]
        else:
            for ru in list(R)[:5]:
                k2 = [k for k in R[ru]]; sd = p.X[k2].rolling(60).std(ddof=1).shift(1); W = (1 / sd).div((1 / sd).sum(axis=1), axis=0).loc["196807":]; Q, w = p.parts(*p.rule(W)); z, b = deltas(Q, False), deltas(Q, False, boot(len(Q))); [add(f"ivpair|{pn}|{ru}|{k}", z[k][0], *np.quantile(b[k], [.025, .975])) for k in ("dS0", "dS1")]; add(f"ivpair|{pn}|{ru}|w_mom", w.mean()); add(f"ivpair|{pn}|{ru}|sharpe", sharpes(Q)["r"][0])
        r7 = keep[pn, "R7"][1].loc["196807":].r
        for ru in ("R8", "R9"):
            z = pd.DataFrame(dict(a=keep[pn, ru][1].r, b=r7)); V = z.to_numpy(); n = len(z); fS = lambda S_: (lambda m, v: m / np.sqrt(v) * 12 ** .5)(S_[:, :2] / n, (S_[:, 2:] / n - (S_[:, :2] / n) ** 2) * n / (n - 1)); Z = np.column_stack([V, V ** 2]); g = fS(Z.sum(0)[None]); b = fS(boot(n).sums(Z)); cis.append(dict(panel=pn, rule=f"{ru}-R7", period="all", metric="dSharpe", point=(g[0, 0] - g[0, 1]), **ci(b[:, 0] - b[:, 1])))
        E = S[pn].copy()
        if not lo:
            E["VAL"], E["SIZE"] = LSe.VAL, LSe.SIZE
        pe = Panel(pn, D, E, "192701", "196306")
        for ru in ("R1", "R4"):
            Q, _ = pe.parts(*pe.rule(targets(pe.X, ru))); z, b = deltas(Q, lo), deltas(Q, lo, boot(len(Q))); [add(f"early|{pn}|{ru}|{k}", z[k][0], *np.quantile(b[k], [.025, .975])) for k in z]; add(f"early|{pn}|{ru}|sharpe", sharpes(Q)["r"][0]); add(f"early|{pn}|{ru}|C0", sharpes(Q)["c0"][0])
    # 두 급락 달의 혼합 수익
    for (pn, ru), (r, _) in keep.items():
        for h in ("202607", "202610"): add(f"m{h}|{pn}|{ru}", r[h])
    link(add); sv = lambda x, f: pd.DataFrame(x).to_csv(OUT / f, index=False, encoding="utf-8-sig"); sv(met, "20_metrics.csv"); sv(cis, "21_ci.csv"); sv(pth, "22_path_ci.csv"); sv(lab, "23_labels.csv"); sv(wgt, "24_weights.csv"); pd.DataFrame(ex, columns=["key", "point", "lo95", "hi95"]).to_csv(OUT / "25_extra.csv", index=False, encoding="utf-8-sig")


_pb = {}
def _path_boot(n):
    return _pb.setdefault(n, Boot(n, 10000).path())


def _pd(r, c0, rf):
    e, e0 = r - rf, c0 - rf; a, b = path(r, e), path(c0, e0); lam = e0.std(-1, ddof=1) / e.std(-1, ddof=1); v = lam[..., None] * e; vm = path(rf + v, v); o = {f"d_{k}": a[k] - b[k] for k in ("mdd", "calmar", "worst1", "worst3", "worst12", "es5")}; o.update({f"vm_{k}": vm[k] - b[k] for k in ("mdd", "es5", "worst1", "worst3", "worst12")}); return o


def link(add):
    d = lambda t, u, f, b: c.block(c.ro(t), u[0], u[1], f, b); f3 = d(c.KF, ("daily", "ret"), "F-F_Research_Data_Factors_daily", "main"); f5 = d(c.SH, ("ret", "v"), "F-F_Research_Data_5_Factors_2x3_daily", "main"); hi = d(c.KF, ("daily", "ret"), "10_Portfolios_Prior_12_2_Daily", "Average Value Weighted Returns -- Daily")["Hi PRIOR"]; mk = f3["Mkt-RF"] + f3.RF
    cum = lambda s: float((1 + s).prod() - 1)
    for h in ("202607", "202608", "202609", "202610"):
        g = lambda s: s[s.index.str[:6] == h]; add(f"daily|{h}|HM", cum(g(hi)) - cum(g(mk))); [add(f"daily|{h}|{k}", cum(g(f5[k]))) for k in ("HML", "RMW", "CMA", "SMB")]; z = pd.concat([g(hi) - g(mk), g(f5[["HML", "RMW", "CMA", "SMB"]])], axis=1); [add(f"dailycorr|{h}|HM~{k}", z.corr().iloc[0][k]) for k in ("HML", "RMW", "CMA", "SMB")]
    a = pd.read_csv(c.R / "out_macro_10y" / "30_screener_anchors.csv", dtype={"date": str}); ses = f3.index; ro = []
    for q in a.itertuples():
        i = ses.get_loc(q.date) if q.date in ses else None
        if i is None or i + 21 >= len(ses): continue
        w = ses[i + 2:i + 22]; ro.append((q.top50 - q.ew, 1., cum(hi[w]) - cum(mk[w]), cum(f5.HML[w]), cum(f5.RMW[w]), cum(f5.SMB[w])))
    Z = np.array(ro); y, X = Z[:, 0], Z[:, 1:]; b = np.linalg.lstsq(X, y, rcond=None)[0]; ix = Boot(len(Z), 10000, 8).path(); G = np.einsum("bni,bnj->bij", X[ix], X[ix]); bb = np.linalg.solve(G, np.einsum("bni,bn->bi", X[ix], y[ix])[..., None])[..., 0]; add("reg|n", len(Z)); [add(f"reg|{k}", b[j], *np.quantile(bb[:, j], [.025, .975])) for j, k in enumerate(("const", "HM", "HML", "RMW", "SMB"))]; add("reg|R2", 1 - ((y - X @ b) ** 2).sum() / ((y - y.mean()) ** 2).sum()); [add(f"corr|top50-ew~{k}", np.corrcoef(y, X[:, j])[0, 1]) for j, k in enumerate(("const", "HM", "HML", "RMW", "SMB")) if j]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); main()
