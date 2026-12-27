# -*- coding: utf-8 -*-
"""m05c_overlay_cycles.py — SPEC §8(덧씌우기) · §9(급락·반등 사이클, 사후 라벨)."""
import sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import m03_signals as G, m04_stats as T


def perf(r, cash):
    v = np.cumprod(1 + r); yrs = len(r) / 252; ex = r - cash
    return dict(cagr=v[-1] ** (1 / yrs) - 1, vol=r.std(ddof=1) * 252 ** .5, sharpe=ex.mean() / ex.std(ddof=1) * 252 ** .5, mdd=(v / np.maximum.accumulate(np.r_[1, v])[1:] - 1).min())


def overlay(s, X, cost=5e-4, seed=1, B=10000):
    w = 1 - s.shift(2); r = X.SPY.pct_change(); c = X.IRX.shift(1) / 100 / 252
    d = pd.DataFrame(dict(w=w, r=r, c=c)).dropna(); d = d[d.index >= "19930201"]; w, r, c = d.w.to_numpy(), d.r.to_numpy(), d.c.to_numpy()
    sw = np.abs(np.diff(np.r_[w[0], w])); o = w * r + (1 - w) * c - cost * sw; m = w.mean(); k = m * r + (1 - m) * c; e = o - k
    # 재표본마다 평균 비중을 다시 구해 비교(비중 추정 오차 포함)
    n = len(e); g = np.random.default_rng(seed); st = g.integers(0, n, (B, int(np.ceil(n / 126)))); x = r - c
    q = w * x - cost * sw; Z = T._block_sums(np.column_stack([q, w, x, q * q, x * x]), st, 126, n) / n; b = (Z[:, 0] - Z[:, 1] * Z[:, 2]) * 252
    sh = lambda a, a2: a / np.sqrt((a2 - a * a) * n / (n - 1)) * 252 ** .5
    db = sh(Z[:, 0], Z[:, 3]) - sh(Z[:, 2], Z[:, 4]); al = .05 / 24
    out = dict(first=d.index[0], n=n, exposure=m, switches=int(sw.sum()), skill=e.mean() * 252, skill_lo=T.ci(b)[0], skill_hi=T.ci(b)[1], skill_blo=T.ci(b, al)[0], skill_bhi=T.ci(b, al)[1], dsharpe=q.mean() / q.std(ddof=1) * 252 ** .5 - x.mean() / x.std(ddof=1) * 252 ** .5,
               ds_lo=T.ci(db)[0], ds_hi=T.ci(db)[1], ds_blo=T.ci(db, al)[0], ds_bhi=T.ci(db, al)[1])
    for nm, q in (("hold", r), ("const", k), ("det", o)):
        out |= {f"{nm}_{a}": v for a, v in perf(q, c).items()}
    return out


def cycles(p, thr=-.10):
    """신고가 → −10% 이상 하락 → 신고가 회복."""
    v, ds = p.to_numpy(), list(p.index); out = []; pk = 0
    for i in range(1, len(v) + 1):
        if i == len(v) or v[i] >= v[pk]:
            if i - pk > 1:
                tr = pk + int(np.argmin(v[pk:i])); dd = v[tr] / v[pk] - 1
                if dd <= thr:
                    out.append(dict(peak=ds[pk], trough=ds[tr], recover=ds[i] if i < len(v) else None, dd=dd, down_days=tr - pk, up_days=i - tr if i < len(v) else None, pk=pk, tr=tr, end=i))
            pk = i
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); pd.set_option("display.width", 250, "display.max_columns", 50)
    X = G.load(); S = pd.read_csv(G.OUT / "20_signals.csv", index_col=0, dtype={0: str}); S.index = S.index.astype(str)
    W = pd.read_csv(G.OUT / "23b_wf1_signals.csv", index_col=0); W.index = W.index.astype(str); Y = G.outcomes(X.SPY)
    rows = []
    for i, (k, s) in enumerate([(k, S[k]) for k in G.ALARM] + [(k, W[k]) for k in W]):
        for cost in (5e-4, 0.):
            rows.append(dict(id=k, cost_bp=cost * 1e4, **overlay(s, X, cost, seed=50 + i)))
    O = pd.DataFrame(rows); O.to_csv(G.OUT / "28_overlay.csv", index=False)
    print(O[O.cost_bp == 5][["id", "first", "exposure", "switches", "skill", "skill_lo", "skill_hi", "dsharpe", "ds_lo", "ds_hi", "ds_blo", "hold_cagr", "const_cagr", "det_cagr", "hold_sharpe", "det_sharpe", "hold_mdd", "const_mdd", "det_mdd"]].round(3).to_string())
    cy = cycles(X.GSPC); C = pd.DataFrame(cy); C.drop(columns=["pk", "tr", "end"]).to_csv(G.OUT / "40_cycles.csv", index=False); print(C.round(3).to_string())
    g = X.GSPC.to_numpy(); L = []
    for c in cy:
        for k in S:
            s = S[k].to_numpy(); a, b, e = c["pk"], c["tr"], c["end"]
            if np.isnan(s[a:b + 1]).any():
                continue
            q = dict(cycle=c["peak"], id=k, depth=c["dd"])
            if k[0] == "A":
                f = np.flatnonzero(s[a:b + 1] == 1)
                q |= dict(already_on=bool(s[a] == 1), fired=len(f) > 0, days_after_peak=int(f[0]) if len(f) else None, dd_at_fire=g[a + f[0]] / g[a] - 1 if len(f) else None, left_to_trough=g[b] / g[a + f[0]] - 1 if len(f) else None)
            else:
                on = [i for i in G.onsets(S[k]) if a < i < b]; f = np.flatnonzero(s[b:e] == 1)
                q |= dict(false_before_trough=len(on), fired=len(f) > 0, days_after_trough=int(f[0]) if len(f) else None, missed_gain=g[b + f[0]] / g[b] - 1 if len(f) else None)
            L.append(q)
    L = pd.DataFrame(L); L.to_csv(G.OUT / "41_cycle_leadlag.csv", index=False)
    r = []
    for k in S:
        on = G.onsets(S[k]); t6 = Y.T60.to_numpy()[on]; r20 = Y.R20.to_numpy()[on]; r60 = Y.R60.to_numpy()[on]; u = S[k].notna() & Y.T60.notna()
        q = L[L.id == k]; m = lambda c: q[c].median() if c in q else np.nan
        r.append(dict(id=k, onsets=len(on), hit60=np.nanmean(t6), base60=Y.T60[u].mean(), r20_onset=np.nanmean(r20), r20_all=Y.R20[u].mean(), r60_onset=np.nanmean(r60), r60_all=Y.R60[u].mean(), cycles=len(q), fired=int(q.fired.sum()),
                      med_days_after_peak=m("days_after_peak"), med_dd_at_fire=m("dd_at_fire"), med_left=m("left_to_trough"), false_before_trough=q.false_before_trough.sum() if k[0] == "B" else np.nan, med_days_after_trough=m("days_after_trough"), med_missed=m("missed_gain")))
    r = pd.DataFrame(r); r.to_csv(G.OUT / "42_onset_summary.csv", index=False); print(r.round(3).to_string())
