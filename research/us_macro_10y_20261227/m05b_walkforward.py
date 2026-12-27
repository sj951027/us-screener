# -*- coding: utf-8 -*-
"""m05b_walkforward.py — SPEC §7: WF1(문턱을 매년 과거로만 고름) · WF2(급락 확률 모형, VIX 만 vs 축 추가)."""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import m03_signals as G, m04_stats as T, m05_detect as M
QS = [.70, .80, .85, .90, .95]


def axes(F):
    return {"W01 VIX/VIX3M": F.ts, "W02 VIX": F.VIX, "W03 rv20": F.rv20, "W04 -HYG/LQD20": -F.cr20, "W05 BAA20": F.baa20, "W06 -DD": -F.dd, "W07 -SMA200gap": -F.gap200}


def wf1(x, r20, fixed=None):
    x = x.round(6)
    ds = np.array(x.index); pos = np.arange(len(ds)); v, y = x.to_numpy(), r20.to_numpy(); sig = np.full(len(ds), np.nan); log = []
    ok = np.isfinite(v) & np.isfinite(y)
    for Y in range(1994, 2027):
        yr = np.flatnonzero(np.char.startswith(ds.astype(str), str(Y))); f = yr[0]
        tr = ok & (pos + 21 < f)
        if tr.sum() < 1008:
            continue
        c = np.quantile(v[tr], QS); D = [T.diff((v[tr] >= t).astype(float), y[tr]) for t in c]; b = int(np.argmin(D)) if fixed is None else QS.index(fixed)
        sig[yr] = np.where(np.isfinite(v[yr]), (v[yr] >= c[b]).astype(float), np.nan); log.append((Y, QS[b], c[b], D[b]))
    return pd.Series(sig, index=x.index), log


def auc(p, t):
    r = pd.Series(p).rank().to_numpy(); a = t.sum(); return (r[t == 1].sum() - a * (a + 1) / 2) / (a * (len(t) - a))


def wf2(F, Y):
    from sklearn.linear_model import LogisticRegression
    Z = pd.DataFrame(dict(lv=np.log(F.VIX), lrv=np.log(F.rv20), ts=F.ts, cr=F.cr20, baa=F.baa20, slope=F.slope, dd=F.dd, gap=F.gap200, w=F.W200))
    ok = Z.notna().all(axis=1) & Y.T20.notna(); ds = np.array(Z.index); pos = np.arange(len(ds)); out = []
    sets = {"M1": ["lv"], "M2": ["lv", "lrv"], "M3": list(Z)}; coef = []
    for yr in range(2012, 2027):
        te = ok.to_numpy() & np.char.startswith(ds.astype(str), str(yr)); f = np.flatnonzero(np.char.startswith(ds.astype(str), str(yr)))[0]
        tr = ok.to_numpy() & (pos + 21 < f); t = Y.T20.to_numpy()
        o = pd.DataFrame(dict(date=ds[te], y=t[te], M0=t[tr].mean()))
        for m, c in sets.items():
            A = Z[c].to_numpy(); mu, sd = A[tr].mean(0), A[tr].std(0)
            q = LogisticRegression(C=1.0, max_iter=10000, tol=1e-8).fit((A[tr] - mu) / sd, t[tr]); o[m] = q.predict_proba((A[te] - mu) / sd)[:, 1]
            if m == "M3":
                coef.append(dict(year=yr, n_train=int(tr.sum()), **dict(zip(c, q.coef_[0]))))
        out.append(o)
    return pd.concat(out, ignore_index=True), pd.DataFrame(coef)


def met(o):
    t = o.y.to_numpy(); b0 = ((o.M0 - t) ** 2).mean(); r = {}
    for m in ("M1", "M2", "M3"):
        r[m + "_auc"], r[m + "_bss"] = auc(o[m].to_numpy(), t), 1 - ((o[m] - t) ** 2).mean() / b0
    r["M0_auc"] = auc(o.M0.to_numpy(), t)
    for a, b in (("M2", "M1"), ("M3", "M2"), ("M3", "M1")):
        for q in ("auc", "bss"):
            r[f"{a}-{b}_{q}"] = r[f"{a}_{q}"] - r[f"{b}_{q}"]
    return r


def bt(a):
    o, seed, B = a; n = len(o); r = np.random.default_rng(seed); res = []
    for _ in range(B):
        ix = (r.integers(0, n, int(np.ceil(n / 126)))[:, None] + np.arange(126)).ravel()[:n] % n
        q = o.iloc[ix]
        if 0 < q.y.sum() < n:
            res.append(met(q))
    return pd.DataFrame(res)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    X = G.load(); F = G.features(X); Y = G.outcomes(X.SPY); jobs, logs, sig = [], [], {}
    rr = np.log(X.SPY).diff().to_numpy(); tag = []
    for k, x in axes(F).items():
        for fx in (None, .90):
            s, lg = wf1(x, Y.R20, fx)
            if fx is None:
                sig[k] = s; logs += [(k, *q) for q in lg]
            for yn in ("R20", "T20"):
                tag.append("매년 고름" if fx is None else "0.90 고정"); jobs.append(M.job(k, yn, s, Y[yn], X, rr, {}, B=100000 if fx is None else 20000, seed=777, m=14))
    o, coef = wf2(F, Y); o.to_csv(G.OUT / "25_wf2_predictions.csv", index=False); coef.to_csv(G.OUT / "26_wf2_coef.csv", index=False)
    with ProcessPoolExecutor(6) as ex:
        R = pd.DataFrame(ex.map(M._ev, jobs)); BB = pd.concat(ex.map(bt, [(o, 9000 + i, 417) for i in range(12)]))
    R.insert(1, "rule", tag); R["first"] = np.array(X.index)[R.i0]; R.to_csv(G.OUT / "23_wf1_tests.csv", index=False); pd.DataFrame(sig).to_csv(G.OUT / "23b_wf1_signals.csv")
    pd.DataFrame(logs, columns="axis year q thr train_D".split()).to_csv(G.OUT / "24_wf1_choices.csv", index=False)
    al = .05 / 4; pt = met(o); wy = {m + "_auc": np.nanmean([auc(g[m].to_numpy(), g.y.to_numpy()) if 0 < g.y.sum() < len(g) else np.nan for _, g in o.groupby(o.date.str[:4])]) for m in ("M1", "M2", "M3")}; E = pd.DataFrame([dict(metric=k, value=v, lo=BB[k].quantile(.025), hi=BB[k].quantile(.975), blo=BB[k].quantile(al / 2), bhi=BB[k].quantile(1 - al / 2)) for k, v in pt.items()]); E["within_year"] = E.metric.map(wy); E["n"] = len(o); E["base"] = o.y.mean()
    for a, b in (("2012-2019", o[o.date < "2020"]), ("2020-2026", o[o.date >= "2020"])):
        q = met(b); E[a] = E.metric.map(q)
    E.to_csv(G.OUT / "27_wf2_metrics.csv", index=False)
    pd.set_option("display.width", 250, "display.max_columns", 50)
    print(R[["id", "rule", "y", "first", "pct", "events", "mean_on", "mean_off", "D", "lo", "hi", "blo", "bhi", "p_d", "events", "H1", "H2", "drop1", "Dvix", "vlo", "vhi", "vblo", "bias_vix", "verdict"]].round(4).to_string()); print(E.round(4).to_string())
