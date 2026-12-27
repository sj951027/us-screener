# -*- coding: utf-8 -*-
"""SPEC.md §1~3 독립 재계산(블라인드). SPEC.md 와 두 DB 만 읽는다. 표본 안 측정 · 조회 전용."""
import sys, sqlite3, time
from pathlib import Path
import numpy as np, pandas as pd
from scipy import stats

sys.stdout.reconfigure(encoding="utf-8")
T0 = time.time()
HERE = Path(__file__).resolve().parent
OUT = HERE / "out"; OUT.mkdir(exist_ok=True)
SEED, NB, BL = 20261227, 50_000, 24
ro = lambda p: sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)

# ---------- 자료 ----------
kf, mac = ro(HERE.parent / "ken_french_mom.db"), ro(HERE.parent / "us_macro_10y.db")
def wide(file, block):
    d = pd.read_sql("select date,col,ret from daily where file=? and block=?", kf, params=(file, block))
    return d.pivot(index="date", columns="col", values="ret") / 100
F = wide("F-F_Research_Data_Factors_daily", "main").sort_index()
ax = F.index; N = len(ax)
VW = wide("10_Portfolios_Prior_12_2_Daily", "Average Value Weighted Returns -- Daily")
EW = wide("10_Portfolios_Prior_12_2_Daily", "Average Equal Weighted Returns -- Daily")
print("포트폴리오 날짜 중 세션 축에 없는 날", len(VW.index.difference(ax)), "· 첫날 뒤 빠진 세션",
      int(VW.reindex(ax).loc[VW.index.min():].isna().any(axis=1).sum()))
VW, EW = VW.reindex(ax), EW.reindex(ax)
RF = F["RF"].to_numpy(); mkt = (F["Mkt-RF"] + F["RF"]).to_numpy()
hi, lo = VW["Hi PRIOR"].to_numpy(), VW["Lo PRIOR"].to_numpy()
wml, hm = hi - lo, hi - mkt

def vix(chain):
    s = pd.Series(np.nan, index=ax)
    for src, sym in chain:
        d = pd.read_sql("select date,close from price_daily where source=? and symbol=?", mac, params=(src, sym))
        s = s.fillna(d.set_index("date")["close"].reindex(ax))
    return s.to_numpy()
V = vix([("CBOE", "VIX"), ("FRED", "VIXCLS"), ("YAHOO", "^VIX")])
V3 = vix([("CBOE", "VIX3M"), ("FRED", "VXVCLS"), ("YAHOO", "^VIX3M")])

# ---------- 월 축 · 보유월 ----------
ym = np.array([d[:6] for d in ax])
e = np.r_[np.flatnonzero(ym[1:] != ym[:-1]), N - 1]
M = ym[e]; nm = len(e)
Hlab = np.array([str(pd.Period(m, "M") + 1).replace("-", "") for m in M])   # h = m+1
def hold(x):
    r = np.full(nm, np.nan)
    for i in range(nm - 1):
        a, b = e[i] + 2, e[i + 1] + 1
        if b < N: r[i] = np.prod(1 + x[a:b + 1]) - 1
    return r
WML, HM, HI, LO, MK, RFm = map(hold, (wml, hm, hi, lo, mkt, RF))

# ---------- 신호 ----------
idx = np.cumprod(1 + mkt)
def win(x, i, n): return x[i - n + 1:i + 1] if i - n + 1 >= 0 else np.full(n, np.nan)
def sig126(x): return np.array([np.std(win(x, i, 126), ddof=1) for i in e])
sM, sW, sH = sig126(mkt), sig126(wml), sig126(hm)
def prior(v, f, k=60):
    r = np.full(nm, np.nan)
    for i in range(nm):
        p = v[:i]; p = p[~np.isnan(p)]
        if len(p) >= k: r[i] = f(p)
    return r
q80 = lambda p: np.quantile(p, .8)
def flag(c, *need):
    ok = np.all([~np.isnan(x) for x in need], axis=0)
    return np.where(ok, np.asarray(c, float), np.nan)
b24 = np.full(nm, np.nan); b24[24:] = idx[e[24:]] / idx[e[:-24]] - 1
ma200 = np.array([win(idx, i, 200).mean() for i in e]); mx252 = np.array([win(idx, i, 252).max() for i in e])
r21 = np.array([np.prod(1 + win(mkt, i, 21)) - 1 for i in e])
v, v3, vmx = V[e], V3[e], np.array([win(V, i, 20).max() for i in e])
with np.errstate(invalid="ignore"):
    S = {}
    S["S1"] = flag(b24 < 0, b24)
    q = prior(sM, q80); S["S2"] = flag(sM >= q, sM, q)
    S["S3"] = flag((S["S1"] == 1) & (S["S2"] == 1), S["S1"], S["S2"])
    S["S4"] = flag(idx[e] < ma200, ma200)
    q = prior(sW, q80); S["S5"] = flag(sW >= q, sW, q)
    S["S6"] = flag((S["S1"] == 1) & (r21 >= .05), S["S1"], r21)
    S["S7"] = flag(idx[e] <= .8 * mx252, mx252)
    S["S8"] = flag(v >= 30, v)
    S["S9"] = flag((vmx >= 30) & (v <= .75 * vmx), vmx, v)
    s10 = flag(v / v3 >= 1, v, v3)
S["S10"] = np.where(M >= "200712", s10, np.nan)
B = S["S1"]

# ---------- 부록 대조 ----------
def spells(s):
    on = np.flatnonzero(s == 1); return 0 if len(on) == 0 else 1 + int((np.diff(on) > 12).sum())
APX_S = """S1 192807 1180 191 11 0 0|S2 193112 1139 192 13 0 0|S3 193112 1139 81 6 0 0|S4 192703 1196 331 28 0 0
S5 193204 1135 231 12 0 1|S6 192807 1180 38 8 0 0|S7 192705 1194 116 14 0 0|S8 199001 442 33 7 0 0
S9 199001 442 29 11 0 0|S10 200712 227 26 8 0 0""".replace("\n", "|").split("|")
nbad = 0
print(f"세션 {N} 월말 {nm} {M[0]} {M[-1]} 보유월(시장) {int((~np.isnan(MK)).sum())} · WML 보유월 {int((~np.isnan(WML)).sum())} 첫 판단월 {M[~np.isnan(WML)][0]}")
for line in APX_S:
    k, *ref = line.split(); s = S[k]; ok = np.flatnonzero(~np.isnan(s))
    got = [M[ok[0]], len(ok), int(np.nansum(s)), spells(s), int(np.isnan(s[ok[0]:]).sum()), int(s[-1])]
    same = [str(x) for x in got] == ref; nbad += not same
    print("신호", k, got, "일치" if same else f"불일치 부록={ref}")

def weights(X, sX):
    P = {"P0": np.where(np.isnan(sX), np.nan, 1.)}
    P["P1"] = np.minimum(2, prior(sX, np.mean) / sX)
    x = B * sM ** 2; raw = np.full(nm, np.nan)
    for i in range(nm):
        if i < 2: continue
        j = slice(0, i - 1); y_, x_ = X[j], x[j]; ok = ~np.isnan(y_ + x_)      # j <= m-2
        if ok.sum() >= 120 and not np.isnan(x[i] + sX[i]):
            g = np.linalg.lstsq(np.c_[np.ones(ok.sum()), x_[ok]], y_[ok], rcond=None)[0]
            raw[i] = (g[0] + g[1] * x[i]) / sX[i] ** 2
    P["P2"] = np.clip(raw / prior(np.abs(raw), np.mean, 12), -1, 2)
    for p, s in dict(P3="S1", P4="S3", P5="S4", P6="S5", P7="S6", P8="S8", P9="S9", P10="S10").items():
        P[p] = np.where(np.isnan(sX), np.nan, 1 - S[s])
    return P
SW = """P3 192807 1180 .8381 42 0 1|P4 193112 1139 .9289 21 0 1|P5 192704 1195 .723 146 0 1|P6 193204 1135 .7965 28 0 1
P7 192807 1180 .9678 54 0 1|P8 199001 442 .9253 34 0 1|P9 199001 442 .9344 46 0 1|P10 200712 227 .8855 38 0 1""".replace("\n", "|")
APX_W = {"WML": "P0 192704 1195 1 0 1 1|P1 193204 1135 1.3244 80.969 .2 2|P2 193908 1047 1.0664 110.473 -.068 2|" + SW,
         "HM": "P0 192704 1195 1 0 1 1|P1 193204 1135 1.2866 86.033 .192 2|P2 193908 1047 .9377 112.875 -.535 2|" + SW}
for nme, X, sX in (("WML", WML, sW), ("HM", HM, sH)):
    P = weights(X, sX)
    for line in APX_W[nme].split("|"):
        k, first, *ref = line.split(); w = P[k]; ok = np.flatnonzero(~np.isnan(w)); u = w[ok]
        got = [len(ok), round(u.mean(), 4), round(np.abs(np.diff(u)).sum(), 3), round(u.min(), 3), round(u.max(), 3)]
        same = M[ok[0]] == first and np.allclose(got, [float(r) for r in ref], atol=1.01e-4); nbad += not same
        print("비중", nme, k, M[ok[0]], [float(g) for g in got], "일치" if same else f"불일치 부록={first, ref}")
print("부록 불일치 줄 수:", nbad)

# ---------- 원형 블록 재표본(누적합) ----------
_st = {}
def bsum(A, nb=NB, bl=BL):
    """A (n,k) → 재표본별 열 합 (nb,k). 같은 n 이면 같은 시작점(짝지어 뽑음)."""
    A = np.asarray(A, float); n = len(A); k = -(-n // bl); last = n - bl * (k - 1)
    if n not in _st: _st[n] = np.random.default_rng(SEED).integers(0, n, (nb, k))
    st = _st[n]; C = np.vstack([np.zeros((1, A.shape[1])), np.cumsum(np.vstack([A, A[:bl]]), axis=0)])
    out = np.empty((nb, A.shape[1]))
    for j in range(A.shape[1]):
        c = C[:, j]; out[:, j] = (c[st[:, :-1] + bl] - c[st[:, :-1]]).sum(1) + c[st[:, -1] + last] - c[st[:, -1]]
    return out
pct = lambda x, a: np.nanquantile(x, [a / 2, 1 - a / 2])
def div(a, b):
    b = np.round(b); return np.where(b > 0, a / np.where(b > 0, b, 1), np.nan)

base = ~np.isnan(WML) & ~np.isnan(HM) & ~np.isnan(MK)
PER = {"전체": ("000000", "999999"), "1926-1989": ("000000", "198912"), "1990-2026": ("199001", "999999"), "2013-": ("201301", "999999")}
inper = lambda p: (Hlab >= PER[p][0]) & (Hlab <= PER[p][1])

# ---------- 50 B × 반등 칸 ----------
BK = [("<=-5%", lambda x: x <= -.05), ("-5~0%", lambda x: (x > -.05) & (x <= 0)),
      ("0~+5%", lambda x: (x > 0) & (x <= .05)), (">+5%", lambda x: x > .05), ("전부", lambda x: np.ones(len(x), bool))]
rows = []
for per in ("전체", "1990-2026"):
    u = base & ~np.isnan(B) & inper(per); W, H, I, K, b = WML[u], HM[u], HI[u], MK[u], B[u]
    for bv in (0, 1):
        for name, f in BK:
            g = (b == bv) & f(K); n = int(g.sum())
            s = bsum(np.c_[g, g * W, g * H, g * I])
            cw, ch, ci = (pct(div(s[:, j], s[:, 0]), .05) for j in (1, 2, 3))
            rows.append(dict(period=per, B=bv, bucket=name, n=n, WML_mean=W[g].mean(), WML_lo=cw[0], WML_hi=cw[1],
                HM_mean=H[g].mean(), HM_lo=ch[0], HM_hi=ch[1], Hi_mean=I[g].mean(), Hi_lo=ci[0], Hi_hi=ci[1],
                crash_WML10=(W[g] <= -.10).mean(), crash_HM5=(H[g] <= -.05).mean(), worst_WML=W[g].min(), worst_HM=H[g].min(),
                drop_share=float((np.round(s[:, 0]) == 0).mean())))
    g, r = (b == 1) & (K > .05), (b == 1) & (K <= .05)
    s = bsum(np.c_[g, g * W, r, r * W]); d = div(s[:, 1], s[:, 0]) - div(s[:, 3], s[:, 2])
    print(f"[{per}] B 안 WML 평균차 [시장>+5% − 나머지] {W[g].mean()-W[r].mean():+.4f} 95% {pct(d,.05).round(4)}")
cells = pd.DataFrame(rows); cells.to_csv(OUT / "50_re_cells.csv", index=False, encoding="utf-8-sig")

# ---------- 51 회귀 ----------
u = base & ~np.isnan(B); x = (MK - RFm)[u]; b = B[u]; U = (x > 0) * 1.
X = np.c_[np.ones(u.sum()), b, x, b * x, b * U * x]; names = ["a", "a_B", "b", "b_B", "b_BU"]; p = 5
Y = np.c_[WML[u], HM[u]]
est = np.linalg.lstsq(X, Y, rcond=None)[0]
iu = [(i, j) for i in range(p) for j in range(i, p)]
s = bsum(np.c_[np.column_stack([X[:, i] * X[:, j] for i, j in iu]), np.column_stack([X[:, i] * Y[:, k] for k in (0, 1) for i in range(p)])])
XX = np.empty((NB, p, p))
for c, (i, j) in enumerate(iu): XX[:, i, j] = XX[:, j, i] = s[:, c]
XY = s[:, len(iu):].reshape(NB, 2, p).transpose(0, 2, 1)
bad = np.linalg.cond(XX) > 1e14
bt = np.full((NB, p, 2), np.nan); bt[~bad] = np.linalg.solve(XX[~bad], XY[~bad])
reg = pd.DataFrame([dict(y=y, coef=names[i], estimate=est[i, k], lo=pct(bt[:, i, k], .05)[0], hi=pct(bt[:, i, k], .05)[1], n=int(u.sum()), drop_share=float(bad.mean()))
                    for k, y in enumerate(("WML", "HM")) for i in range(p)])
reg.to_csv(OUT / "51_re_regression.csv", index=False, encoding="utf-8-sig")

# ---------- 52 빈도 ----------
rows = []
for per in PER:
    u = base & inper(per); W, H = WML[u], HM[u]; D2 = (HI - LO)[u]
    rows.append(dict(period=per, n=int(u.sum()), first_h=Hlab[u][0], last_h=Hlab[u][-1], WML_mean=W.mean(), HM_mean=H.mean(),
        WML_le10=int((W <= -.1).sum()), WML_le20=int((W <= -.2).sum()), HM_le5=int((H <= -.05).sum()), HM_le10=int((H <= -.1).sum()),
        ref_HiLo_le10=int((D2 <= -.1).sum()), ref_HiLo_le20=int((D2 <= -.2).sum())))
freq = pd.DataFrame(rows); freq.to_csv(OUT / "52_re_freq.csv", index=False, encoding="utf-8-sig")

# ---------- 53 사전 신호 ----------
rows = []
def do(sname, s, K):
    u = base & ~np.isnan(s); g = s[u] == 1; W, H = WML[u], HM[u]
    Ys = {"WML": W, "HM": H, "WML<=-10%": (W <= -.1) * 1., "HM<=-5%": (H <= -.05) * 1.}
    bs = bsum(np.c_[g, ~g, np.column_stack([np.c_[g * y, ~g * y] for y in Ys.values()])])
    for i, (yn, y) in enumerate(Ys.items()):
        d = div(bs[:, 2 + 2 * i], bs[:, 0]) - div(bs[:, 3 + 2 * i], bs[:, 1]); l, h_ = pct(d, .05); bl_, bh = pct(d, .05 / K); cr = "<=" in yn
        rows.append(dict(signal=sname, Y=yn, n=int(u.sum()), on=int(g.sum()), D=y[g].mean() - y[~g].mean(), lo=l, hi=h_, blo=bl_, bhi=bh,
            recall=g[y == 1].mean() if cr else np.nan, precision=y[g].mean() if cr else np.nan, base=y.mean() if cr else np.nan,
            n_crash=int(y.sum()) if cr else np.nan, mean_on=y[g].mean(), mean_off=y[~g].mean(),
            welch_p=stats.ttest_ind(y[g], y[~g], equal_var=False).pvalue, drop_share=float(np.isnan(d).mean())))
for k, s_ in S.items(): do(k, s_, 28 if int(k[1:]) <= 7 else 12)
for k in ("S8", "S9"): do(k + "_200309~", np.where(M >= "200309", S[k], np.nan), 12)
do("S10_200607~", np.where(M >= "200607", s10, np.nan), 12)
sg = pd.DataFrame(rows); sg.to_csv(OUT / "53_re_signals.csv", index=False, encoding="utf-8-sig")

# ---------- 54 Z ----------
rows = []; yr = np.array([d[:4] for d in ax]).astype(int)
ZP = {"1927-1989": (1927, 1989), "1990-2012": (1990, 2012), "2013-": (2013, 9999), "전체(1927~)": (1927, 9999)}
for wn, D in (("EW", EW), ("VW", VW)):
    cols = ["Lo PRIOR"] + [f"PRIOR {i}" for i in range(2, 10)] + ["Hi PRIOR"]
    A = D[cols].to_numpy(); sw = np.lib.stride_tricks.sliding_window_view(1 + A, 20, axis=0).prod(-1) - 1   # sw[i] = 세션 i..i+19
    f = np.full(N, np.nan); r = sw[2:]; f[:len(r)] = r[:, -1] - r.mean(1)     # 앵커 a → a+2..a+21
    zz = np.lib.stride_tricks.sliding_window_view(f, 20).mean(1); Z = np.full(N, np.nan); Z[:len(zz)] = zz
    for per, (a, b_) in ZP.items():
        t = np.flatnonzero((yr >= a) & (yr <= b_) & ~np.isnan(Z))
        for th in (-.05, -.10, -.1542):
            hit = t[Z[t] <= th]; last, c, ds = -10**9, 0, []
            for i in hit:
                if i - last > 40: c += 1; last = i; ds.append(ax[i])
            rows.append(dict(weighting=wn, period=per, threshold=th, share=len(hit) / len(t), cases=c, n=len(t), n_hit=len(hit),
                             mean_Z=Z[t].mean(), min_Z=Z[t].min(), case_dates=" ".join(ds)))
ztab = pd.DataFrame(rows); ztab.to_csv(OUT / "54_re_Z.csv", index=False, encoding="utf-8-sig")

pd.set_option("display.width", 250, "display.max_columns", 40, "display.max_rows", 200, "display.float_format", "{:.4f}".format)
for t_, d_ in (("50", cells), ("51", reg), ("52", freq), ("53", sg), ("54", ztab.drop(columns="case_dates"))): print(f"\n== {t_}\n", d_.to_string(index=False))
for nme, X_ in (("WML", WML), ("HM", HM)):
    o = np.argsort(np.where(base, X_, 9))[:15]
    print(f"\n최악 15 {nme}"); print(pd.DataFrame({"h": Hlab[o], nme: X_[o], "Mkt": MK[o], "Hi": HI[o], "Lo": LO[o], **{k: S[k][o] for k in S}}).to_string(index=False))
print(f"\n{time.time()-T0:.1f}s")
