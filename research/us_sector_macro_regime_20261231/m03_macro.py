# -*- coding: utf-8 -*-
"""m03_macro.py — SPEC §6: 거시 온도계(VIX · 10년 금리 · HYG/IEF · 셋의 합)와 SPY · 모멘텀 상위 10% · us_mus_v0 상위 50. NOISE=씨앗 이면 난수 수익으로 틀만 시험."""
import os
import numpy as np
import pandas as pd
import lib_data as L
import lib_stats as T

NOISE = os.environ.get("NOISE"); OUT = L.OUT if not NOISE else L.Path(os.environ["PX_CACHE"])
KF = L.Path(os.environ.get("KF_DB", L.HERE.parent / "ken_french_mom.db"))
lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); lines.append(s)

M = L.macro(); S = M.index; n = len(S); D8 = S.to_numpy()
c = L.ro(L.MACRO); irx = pd.Series(dict(c.execute("SELECT date, close FROM price_daily WHERE source='YAHOO' AND symbol='^IRX'"))).reindex(S).ffill(limit=3).to_numpy(float); c.close()
c = L.ro(KF); k = pd.read_sql_query("SELECT file, col, date, ret FROM daily WHERE date>='19900101' AND length(date)=8 AND ((file='10_Portfolios_Prior_12_2_Daily' AND block='Average Value Weighted Returns -- Daily' AND col='Hi PRIOR') "
                                    "OR (file='F-F_Research_Data_Factors_daily' AND col IN ('Mkt-RF','RF')))", c); c.close()
k = k.pivot(index="date", columns="col", values="ret").reindex(S) / 100
hi, mk = k["Hi PRIOR"].to_numpy(), (k["Mkt-RF"] + k["RF"]).to_numpy()
spy = M.SPY.to_numpy(); vix = M.VIX.to_numpy()
if NOISE:
    rg = np.random.default_rng(int(NOISE)); vol = .8 * np.concatenate([[vix[0]], vix[:-1]]) / 100 / np.sqrt(252); t5 = lambda: rg.standard_t(5, n) / np.sqrt(5 / 3) * vol + .0003
    spy = np.where(np.isfinite(spy), np.cumprod(1 + t5()), np.nan); mk = np.where(np.isfinite(mk), t5(), np.nan); hi = np.where(np.isfinite(hi), mk + t5() * .5, np.nan)
log(f"세션 {n} {S[0]}~{S[-1]} · 모멘텀 자료 끝 {D8[np.isfinite(hi)][-1]}")


def fwd(x, h):
    o = np.full(n, np.nan); o[:n - 1 - h] = x[1 + h:] / x[1:n - h] - 1; return o


def touch(x, h, thr):
    o = np.full(n, np.nan); w = np.lib.stride_tricks.sliding_window_view(x, h + 1); m = w[:, 1:].min(1) / w[:, 0] - 1     # w[i] = x[i..i+h]
    o[:n - 1 - h] = np.where(np.isfinite(m[1:]), m[1:] <= thr, np.nan); return o


def comp(r):
    q = np.where(np.isfinite(r), np.log1p(np.nan_to_num(r)), np.nan); return np.concatenate([[1.0], np.exp(np.cumsum(np.nan_to_num(q[1:])))]) * np.where(np.isfinite(r), 1, np.nan)


PH, PM = comp(hi), comp(mk)
lspy = np.concatenate([[np.nan], np.diff(np.log(spy))]); dhm = hi - mk
Y = {}
for h in (20, 60):
    Y["M1", h] = fwd(spy, h); Y["M2", h] = fwd(PH, h) - fwd(PM, h); Y["M3", h] = touch(spy, h, {20: -.05, 60: -.10}[h])
WANT = dict(M1=-1, M2=-1, M3=1)
rows = []
for q in (.80, .90):
    TH = L.thermo(M, q)[0]
    for name in TH:
        s = TH[name].to_numpy()
        for (st, h), y in Y.items():
            ok = np.isfinite(s) & np.isfinite(y); a, z, v = s[ok], y[ok], vix[ok]; half = len(a) // 2
            matched = st == "M3" and name != "VIX"
            f = (lambda yy, ss, vv: T.diff_vix(yy, ss, vv)) if matched else (lambda yy, ss, vv: T.diff(yy, ss))
            est = f(z, a, v); c = T.diff_vix_ci(z, a, v, 24) if matched else T.diff_ci(z, a, 24)
            on = T.onsets(s); on = on[ok[on]]; e1, e2 = int((np.cumsum(ok)[on] <= half).sum()), int((np.cumsum(ok)[on] > half).sum())
            parts = [f(z[:half], a[:half], v[:half]), f(z[half:], a[half:], v[half:])]
            if st == "M3":
                sh = np.array([f(z, np.roll(a, j), v) for j in range(126, len(a) - 125, 7)]); d = est - np.nanmean(sh); p = (1 + (np.abs(sh - np.nanmean(sh)) >= abs(d)).sum()) / (1 + len(sh)); pdir = np.sign(d)
            else:
                p, pdir = T.p_daily(s, ok, lspy if st == "M1" else dhm, h), np.sign(est)
            lab = "사례 부족" if e1 + e2 < 10 or min(e1, e2) < 4 else T.label(est, c, p, pdir, parts, WANT[st])
            rows.append(dict(q=q, thermo=name, stat=st, h=h, first=D8[ok][0], last=D8[ok][-1], n=len(a), on=a.mean(), onsets=e1 + e2, y_on=z[a == 1].mean(), y_off=z[a == 0].mean(), est=est, lo95=c[0], hi95=c[1], lob=c[2], hib=c[3],
                             p=p, half1=parts[0], half2=parts[1], label=lab, unmatched=T.diff(z, a)))
R = pd.DataFrame(rows)

# ── us_mus_v0 상위 50 (참고) ──
K = L.Stocks(log); RK, cov = K.ranks(); ks = np.array(sorted(RK)); off = n - len(K.D); assert list(S[off:]) == K.D
TH = L.thermo(M)[0]; pr = []
nd = len(K.D); PV = np.full((nd, nd), np.nan)                                       # PV[k, u] = 앵커 k 묶음의 u 일 가치(진입 = 1)
rgp = np.random.default_rng(int(NOISE)) if NOISE else None
for h in (20, 60):
    a = ks[ks + 1 + h < nd]; o = {x: np.empty(len(a)) for x in ("top50_spy", "top50_ew", "L20", "L40", "top50")}
    for i, k0 in enumerate(a):
        u = RK[k0]; r = K.Aff[k0 + 1 + h, u] / K.A[k0 + 1, u] - 1
        if NOISE:
            r = np.where(np.isfinite(r), rgp.standard_t(4, len(r)) * .1, np.nan)
        g = np.isfinite(r); lo, hi9 = np.percentile(r[g], [1, 99]); w = np.clip(r, lo, hi9); t = r[:50][g[:50]]
        o["top50"][i], o["top50_spy"][i] = t.mean(), t.mean() - (spy[off + k0 + 1 + h] / spy[off + k0 + 1] - 1)
        o["top50_ew"][i], o["L20"][i], o["L40"][i] = np.nanmean(w[:50]) - w[g].mean(), (t <= -.2).mean(), (t <= -.4).mean()
    for name in TH:
        full = TH[name].to_numpy(); s = full[off + a]
        for x, y in o.items():
            d = T.diff(y, s); B = []
            for j in range(0, off + a[0] - len(a), 5):
                b = full[j:j + len(a)]
                if np.isfinite(b).all() and 10 <= (b == 1).sum() <= len(a) - 10:
                    B.append(T.diff(y, b))
            B = np.array(B); c = T.diff_ci(y, s, 1)
            pr.append(dict(thermo=name, h=h, stat=x, n=len(a), on_days=int((s == 1).sum()), onsets=len(T.onsets(s)), y_on=y[s == 1].mean(), y_off=y[s == 0].mean(), est=d, lo95=c[0], hi95=c[1],
                           p_b=(1 + (np.abs(B - B.mean()) >= abs(d - B.mean())).sum()) / (1 + len(B)), borrowed=len(B), label="사례 부족"))
PR = pd.DataFrame(pr)

# ── 현금 회피 ──
for k0 in ks:                                                                      # 20등분 묶음: k 의 진입 k+1, 보유 k+2 … k+21
    u = RK[k0][:50]
    if k0 + 1 < nd:
        u = u[np.isfinite(K.A[k0 + 1, u])]; e = min(k0 + 21, nd - 1); PV[k0, k0 + 1:e + 1] = (K.Aff[k0 + 1:e + 1, u] / K.A[k0 + 1, u]).mean(1)
with np.errstate(invalid="ignore"):
    tr = np.vstack([np.full(nd, np.nan), (PV[:, 1:] / PV[:, :-1] - 1).T])                   # tr[u, k]
if NOISE:
    tr = np.where(np.isfinite(tr), rgp.standard_t(5, (nd, 1)) * .012, np.nan)              # 난수 시험에서는 실제 수익을 보지 않는다
cnt = np.isfinite(tr).sum(1); p50 = np.full(n, np.nan); fullday = np.flatnonzero(cnt == 20); p50[off + fullday] = np.nanmean(tr[fullday], axis=1)
rs = {"SPY": np.concatenate([[np.nan], spy[1:] / spy[:-1] - 1]), "MOM10": hi, "TOP50": p50}
cash = np.concatenate([[np.nan], irx[:-1]]) / 100 / 252
ann = lambda r: np.prod(1 + r) ** (252 / len(r)) - 1
def mdd(r):
    v = np.concatenate([[1.0], np.cumprod(1 + r)]); return (v / np.maximum.accumulate(v) - 1).min()
ov = []
for name in TH:
    s = TH[name].to_numpy(); w = 1 - np.concatenate([[np.nan, np.nan], s[:-2]])
    for tgt, r in rs.items():
        ok = np.flatnonzero(np.isfinite(w) & np.isfinite(r) & np.isfinite(cash)); ok = np.arange(ok[0], ok[-1] + 1); assert np.isfinite(w[ok] + r[ok] + cash[ok]).all()
        ww, rr, cc = w[ok], r[ok], cash[ok]; x = rr - cc; cost = .001 * np.abs(np.diff(ww, prepend=ww[0]))
        g = ww * rr + (1 - ww) * cc - cost; wb = ww.mean(); f = wb * rr + (1 - wb) * cc
        X = np.column_stack([ww * x, ww, x, cost]); dr = []
        for b in T.B:
            z = T.boot_sums(X, b) / len(ok); dr.append(252 * (z[:, 0] - z[:, 1] * z[:, 2] - z[:, 3]))
        c = T.ci(dr, 8)
        ov.append(dict(thermo=name, target=tgt, first=D8[ok[0]], last=D8[ok[-1]], n=len(ok), weight=wb, switches=int((np.diff(ww) != 0).sum()), ann_rule=ann(g), ann_same=ann(f), ann_hold=ann(rr), ann_spy=ann(rs["SPY"][ok]) if np.isfinite(rs["SPY"][ok]).all() else np.nan,
                       skill=252 * (g - f).mean(), lo95=c[0], hi95=c[1], mdd_rule=mdd(g), mdd_same=mdd(f), mdd_hold=mdd(rr)))
OV = pd.DataFrame(ov)

# ── §8 등급 ──
gr, why = {}, {}
Q = R[R.q == .80]
for name in TH:
    z = Q[Q.thermo == name]; m12 = z[z.stat.isin(["M1", "M2"])]; o = OV[(OV.thermo == name) & OV.target.isin(["SPY", "MOM10"])].set_index("target")
    cand = any((x.label == "통과") and o.loc["SPY" if x.stat == "M1" else "MOM10", "lo95"] > 0 for x in m12.itertuples()) or (name != "VIX" and (z[z.stat == "M3"].label == "통과").any())
    good = z.label.isin(["통과", "기움"])
    if name == "VIX":
        good &= z.stat != "M3"                                                        # VIX 의 M3 는 '변동성이 이어진다'는 말이라 세지 않는다
    close = not good.any() and not (z.label == "사례 부족").any() and all(x.lo95 > {20: -.01, 60: -.03}[x.h] for x in m12.itertuples()) and (o.hi95 < .01).all()
    gr[name] = "채택 후보" if cand else ("닫음" if close else "보류")
    why[name] = [t for t, b in (("㉠ 기움 이상 칸 있음", good.any()), ("㉢ 사례 부족 칸 있음", (z.label == "사례 부족").any()), ("㉡ M1·M2 하한이 문턱 아래", any(x.lo95 <= {20: -.01, 60: -.03}[x.h] for x in m12.itertuples())), ("㉡ 회피 실력 상한 ≥ +1%p", (o.hi95 >= .01).any())) if b]
order = ["닫음", "보류", "채택 후보"]; grade = max(gr.values(), key=order.index)
pd.set_option("display.width", 260, "display.max_rows", 300, "display.max_columns", 40)
log("\n## §6 판정 칸 (q=0.80) · 민감도(q=0.90)"); log(R.round(4).to_string(index=False))
log("\n## us_mus_v0 상위 50 (참고, 2024-08~)"); log(PR.round(4).to_string(index=False))
log("\n## 현금 회피"); log(OV.round(4).to_string(index=False))
log(f"\n온도계 등급: {gr} → {grade}\n사유: {why}")
kw = dict(index=False, float_format="%.6f", lineterminator="\n")
R.to_csv(OUT / "macro_cells.csv", **kw); PR.to_csv(OUT / "macro_top50.csv", **kw); OV.to_csv(OUT / "macro_overlay.csv", **kw)
(OUT / "macro_grade.txt").write_text(grade + "\n" + "\n".join(f"{a} {b} {' / '.join(why[a])}" for a, b in gr.items()) + "\n", encoding="utf-8", newline="\n")
(OUT / "macro_log.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
