# -*- coding: utf-8 -*-
"""SPEC.md 1·2절 독립 재계산(다른 스크립트·산출물을 보지 않고 작성). 단위는 전부 소수."""
import csv, math, os, sqlite3, sys
import numpy as np
import pandas as pd
from scipy import stats

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.dirname(HERE)
OUT = os.path.join(HERE, "out")
NB, SEED, L0 = 50_000, 20261227, 24
SH = ["VAL", "PROF", "INV", "SIZE", "LVOL"]


def con(name):
    p = os.path.join(RES, name).replace("\\", "/")
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True)


DBS, DBM = con("ken_french_shield.db"), con("ken_french_mom.db")
IDX = pd.period_range("1926-07", "2026-10", freq="M")


def pull(db, tab, val, file, block):
    d = pd.read_sql(f"select col,date,{val} v from {tab} where file=? and block=?", db, params=(file, block))
    w = d.pivot(index="date", columns="col", values="v")
    w.index = pd.PeriodIndex([f"{s[:4]}-{s[4:]}" for s in w.index], freq="M")
    return w.reindex(IDX)


def S(file, block="main"):
    return pull(DBS, "ret", "v", file, block) / 100.0


VW = "Value Weight Returns -- Monthly"
AVW = "Average Value Weight Returns -- Monthly"
VWD = "Value Weighted Returns -- Monthly"
f3 = S("F-F_Research_Data_Factors")
f5 = S("F-F_Research_Data_5_Factors_2x3")
bm = S("Portfolios_Formed_on_BE-ME", VW)
op = S("Portfolios_Formed_on_OP", AVW)
inv = S("Portfolios_Formed_on_INV", AVW)
me = S("Portfolios_Formed_on_ME", AVW)
var = S("Portfolios_Formed_on_VAR", VWD)
P = "10_Portfolios_Prior_12_2"
mom = pull(DBM, "daily", "ret", P, VW) / 100.0
nf = pull(DBM, "daily", "ret", P, "Number of Firms in Portfolios")
sz = pull(DBM, "daily", "ret", P, "Average Firm Size")

x = f3["Mkt-RF"]
mkt = x + f3["RF"]
hi, lo = mom["Hi PRIOR"], mom["Lo PRIOR"]
cap = nf * sz
w = cap["Hi PRIOR"] / cap.sum(axis=1, min_count=10)
mx = (mkt - w * hi) / (1 - w)
XS = {"HM": hi - mkt, "WML": hi - lo}
B = pd.Series(np.nan, index=IDX)
gm = (1 + mkt).to_numpy()
for i in range(24, len(IDX)):
    B.iloc[i] = float(np.prod(gm[i - 24:i]) - 1 < 0)

F = {("LS", "VAL"): f5["HML"], ("LS", "PROF"): f5["RMW"], ("LS", "INV"): f5["CMA"], ("LS", "SIZE"): f5["SMB"],
     ("LS", "LVOL"): var["Lo 20"] - var["Hi 20"]}
LONG = {"VAL": bm["Hi 20"], "PROF": op["Hi 20"], "INV": inv["Lo 20"], "SIZE": me["Lo 20"], "LVOL": var["Lo 20"]}
for s in SH:
    F["LO", s] = LONG[s] - mx
    F["LOmkt", s] = LONG[s] - mkt
DEC = {("LS", "VAL"): bm["Hi 10"] - bm["Lo 10"], ("LS", "PROF"): op["Hi 10"] - op["Lo 10"],
       ("LS", "INV"): inv["Lo 10"] - inv["Hi 10"], ("LS", "SIZE"): me["Lo 10"] - me["Hi 10"],
       ("LS", "LVOL"): var["Lo 10"] - var["Hi 10"],
       ("LO", "VAL"): bm["Hi 10"] - mx, ("LO", "PROF"): op["Hi 10"] - mx, ("LO", "INV"): inv["Lo 10"] - mx,
       ("LO", "SIZE"): me["Lo 10"] - mx, ("LO", "LVOL"): var["Lo 10"] - mx}

r6 = lambda a: np.round(np.asarray(a, float), 6)
MAIN = (IDX >= pd.Period("1963-07")) & (IDX <= pd.Period("2026-10"))
EARLY = (IDX >= pd.Period("1927-01")) & (IDX <= pd.Period("1963-06"))
assert MAIN.sum() == 760 and EARLY.sum() == 438
Xr = {k: r6(v) for k, v in XS.items()}
THR = {k: round(float(np.quantile(Xr[k][MAIN], .1)), 6) for k in XS}
THRU = {k: round(float(np.quantile(Xr[k][MAIN], .9)), 6) for k in XS}
THRE = {k: round(float(np.quantile(Xr[k][EARLY], .1)), 6) for k in XS}
KSV = {"HM": -.05, "WML": -.10}
K = {k: Xr[k] <= THR[k] for k in XS}
KS = {k: Xr[k] <= KSV[k] for k in XS}
KE = {k: Xr[k] <= THRE[k] for k in XS}
SC = {"all": np.ones(len(IDX), bool), "nonbear": (B == 0).to_numpy()}
QUIET = np.abs(r6(mkt)) <= .05
xv = x.to_numpy(); xp = np.maximum(xv, 0)
MNO = np.arange(len(IDX))
P2 = np.array([str(p) in ("2026-07", "2026-10") for p in IDX])


# ------------------------------------------------------------------ 재표본: 개월별 뽑힌 횟수 행렬
def counts(n, L=L0, nb=NB):
    k = math.ceil(n / L)
    st = np.random.default_rng(SEED).integers(0, n, (nb, k))
    last = n - (k - 1) * L
    out = np.zeros((nb, n))
    r = np.arange(nb)[:, None]
    lens = np.full(k, L); lens[-1] = last
    d = np.zeros((nb, 2 * n + 1))
    for j in range(k):          # 원형: 두 배 길이 차분 배열에 쌓고 접는다
        d[r[:, 0], st[:, j]] += 1
        d[r[:, 0], st[:, j] + lens[j]] -= 1
    c = np.cumsum(d, axis=1)
    out = c[:, :n] + c[:, n:2 * n]
    assert (out.sum(axis=1) == n).all()
    return out


_C = {}
def C(n):
    if n not in _C:
        _C[n] = counts(n)
    return _C[n]


DISC = {}
def ols(Z, Y):
    return np.linalg.lstsq(Z, Y, rcond=None)[0]


def points(sel, k, f, Xs=None):
    """sel=범위(전체 축 불리언), k=급락 표시, f=(축 × 요인)"""
    a, b = sel & k, sel & ~k
    M = f[a].mean(0); D = M - f[b].mean(0)
    Z = np.column_stack([np.ones(sel.sum()), k[sel], xv[sel], xp[sel]])
    r = {"M": M, "D": D, "G": ols(Z, f[sel])[1]}
    if Xs is not None:
        be = ols(np.column_stack([Z, Xs[sel]]), f[sel]); r["T"], r["c"] = be[1], be[4]
    return r


def boot(axis, sel, k, f, stats_="MDG", Xs=None, tag=""):
    """axis=재표본할 달력 구간(이어 붙인 축), sel=그 안에서 쓸 달. 반환 stat -> (회차 × 요인), 버린 회차는 제외"""
    ii = np.flatnonzero(axis); W = C(len(ii))
    s = sel[ii].astype(float); kk = k[ii].astype(float); ff = np.where(sel[ii][:, None], f[ii], 0.0)
    nk, nn = W @ (s * kk), W @ (s * (1 - kk))
    ok = (nk > 0) & (nn > 0)
    DISC[tag] = 1 - ok.mean()
    sk, sn = W @ (ff * (s * kk)[:, None]), W @ (ff * (s * (1 - kk))[:, None])
    r = {}
    with np.errstate(all="ignore"):
        r["M"] = (sk / nk[:, None])[ok]
        r["D"] = r["M"] - (sn / nn[:, None])[ok]
    if "G" in stats_:
        cols = [np.ones(len(ii)), kk, xv[ii], xp[ii]] + ([Xs[ii]] if Xs is not None else [])
        Z = np.nan_to_num(np.column_stack(cols)) * s[:, None]; p = Z.shape[1]
        XtX = np.empty((len(W), p, p))
        for i in range(p):
            for j in range(i, p):
                XtX[:, i, j] = XtX[:, j, i] = W @ (Z[:, i] * Z[:, j])
        XtF = np.stack([W @ (ff * Z[:, [i]]) for i in range(p)], axis=1)
        XtX, XtF = XtX[ok], XtF[ok]
        r["G"] = np.linalg.solve(XtX[:, :4, :4], XtF[:, :4])[:, 1]
        if Xs is not None:
            be = np.linalg.solve(XtX, XtF); r["T"], r["c"] = be[:, 1], be[:, 4]
    return r


def ci(a, qs=(2.5, 97.5)):
    return np.percentile(a, qs, axis=0)


def mat(d, keys):
    return np.column_stack([np.asarray(d[k], float) for k in keys])


def spells(k):
    m = MNO[k]
    return int(1 + (np.diff(m) > 12).sum())


def g(v):
    return "" if v is None else repr(float(v))


# ------------------------------------------------------------------ 주 구간 칸
keys = [(p, s) for p in ("LS", "LO", "LOmkt") for s in SH]
FM = mat(F, keys)
cells, labels, extra = [], [], []
def ex(key, pt, l=None, h=None):
    extra.append([key, g(pt), g(l), g(h)])


def per(a, b):
    return (IDX >= pd.Period(a)) & (IDX <= pd.Period(b))
H1, H2, Y13, T25 = per("1963-07", "1994-12"), per("1995-01", "2026-10"), per("2013-01", "2026-10"), per("1963-07", "2025-12")
DOT = MAIN & ~per("1998-07", "2003-06")
i0 = np.flatnonzero(MAIN)[0]
CH = [(MNO >= i0 + 60 * j) & (MNO < i0 + 60 * (j + 1)) & MAIN for j in range(13)]
assert CH[-1].sum() == 40
report = []
for Xn in ("HM", "WML"):
    Xs = XS[Xn].to_numpy(); k = K[Xn]
    for sc in ("all", "nonbear"):
        prim = Xn == "HM" and sc == "nonbear"
        sel = MAIN & SC[sc]; a = sel & k
        pt = points(sel, k, FM, Xs); bt = boot(MAIN, sel, k, FM, "MDG", Xs, f"main|{Xn}|{sc}")
        q = {s: ci(v, (2.5, 97.5, .25, 99.75)) for s, v in bt.items()}
        sd = {s: v.std(0, ddof=1) for s, v in bt.items()}
        up = sel & (Xr[Xn] >= THRU[Xn])
        ks = points(sel, KS[Xn], FM)
        h1, h2 = points(sel & H1, k, FM), points(sel & H2, k, FM)
        h1b = ci(boot(H1, sel & H1, k, FM, "MD", tag=f"H1|{Xn}|{sc}")["D"])
        h2b = ci(boot(H2, sel & H2, k, FM, "MD", tag=f"H2|{Xn}|{sc}")["D"])
        loo = np.array([points(sel & ~c, k, FM)["D"] for c in CH])
        dp = points(sel & DOT, k, FM)["D"]
        db = ci(boot(DOT, sel & DOT, k, FM, "MD", tag=f"exDotcom|{Xn}|{sc}")["D"])
        db760 = ci(boot(MAIN, sel & DOT, k, FM, "MD", tag=f"exDotcom760|{Xn}|{sc}")["D"])
        y = points(sel & Y13, k, FM); yb = boot(Y13, sel & Y13, k, FM, "MD", tag=f"y2013|{Xn}|{sc}")
        yq = {s: ci(yb[s]) for s in "MD"}
        nsp = spells(a); tcrit = stats.t.ppf(1 - .05 / 10 / 2, nsp - 1)
        exm = Xs[a].mean()
        if prim:
            t25 = points(sel & T25, k, FM); t25b = boot(T25, sel & T25, k, FM, "MDG", tag="to2025")
        for j, (pn, s) in enumerate(keys):
            if pn == "LOmkt":
                continue
            base = [pn, Xn, sc, s]
            for st in "MDGTc":
                cells.append(base + [st, g(pt[st][j]), g(sd[st][j])] + [g(q[st][i, j]) for i in range(4)])
            fk = FM[a, j]; cover = -pt["M"][j] / exm
            for st, v in (("U", FM[up, j].mean()), ("EF", FM[sel, j].mean()), ("win", (r6(fk) > 0).mean()),
                          ("median", np.median(fk)), ("worst", fk.min()), ("cover", cover),
                          ("n_crash", int(a.sum())), ("n_spell", nsp)):
                cells.append(base + [st, str(v) if isinstance(v, int) else g(v)] + [""] * 5)
            # ---- 이름
            lo95 = {st: q[st][0, j] for st in "MDGTc"}; hi95 = {st: q[st][1, j] for st in "MDGTc"}
            loB = {st: q[st][2, j] for st in "MDG"}; hiB = {st: q[st][3, j] for st in "MDG"}
            tr = {st: pt[st][j] / sd[st][j] for st in "MDG"}
            fails = [f"KS {st}" for st in "MDG" if not ks[st][j] > 0]
            fails += [n for n, h in (("앞반", h1), ("뒷반", h2)) if not h["D"][j] > 0]
            if not loo[:, j].min() > 0:
                fails.append("60개월 빼기")
            c95 = {st: lo95[st] > 0 for st in "MDG"}
            cB = {st: loB[st] > 0 and tr[st] > tcrit for st in "MDG"}
            tags = []
            if (hiB if prim else hi95)["M"] < 0:
                no, nm = 1, "함께 무너짐"
                if (loB if prim else lo95)["D"] > 0:
                    tags.append("평소보다는 나음")
            elif prim and all(cB.values()) and not fails:
                no, nm = 2, "방패 확인"
            elif all(c95.values()) and not fails:
                no, nm = 3, "방패 후보"
            elif all(c95.values()):
                no, nm = 4, "방패 모양이나 불안정"; tags.append("탈락: " + ", ".join(fails))
            elif c95["M"] and c95["D"]:
                no, nm = 5, "벌었음, 시장 몫과 구분 안 됨"
            elif c95["M"] and c95["G"]:
                no, nm = 6, "벌었음, 시장을 빼면 더 뚜렷"
            elif c95["M"]:
                no, nm = 7, "벌었음, 원래 평균과 구분 안 됨"
            elif c95["D"] and c95["G"]:
                no, nm = 8, "평소보다 나았으나 벌었다고는 못 함"
            elif hi95["D"] < 0 and hi95["G"] < 0:
                no, nm = 9, "평소보다 더 나빴음"
            else:
                no, nm = 10, "근거 없음"
            if no in (5, 7) and hi95["D"] < .005:
                tags.append("평균 몫으로 볼 수 있다")
            if pn == "LO" and not c95["M"] and q["M"][0, keys.index(("LOmkt", s))] > 0:
                tags.append("모멘텀 상위를 안 들고 있었을 뿐")
            if lo95["T"] > 0:
                tags.append("무너질 때 특히 버팀")
            elif lo95["T"] <= 0 <= hi95["T"] and hi95["c"] < 0:
                tags.append("모멘텀과 늘 거꾸로 움직인 결과")
            else:
                tags.append("구분 안 됨")
            if loo[:, j].min() < pt["D"][j] / 2 or db[0, j] <= 0:
                tags.append("한 시기에 의존")
            if yq["D"][0, j] <= 0 <= yq["D"][1, j]:
                tags.append("2013년 뒤 확인 안 됨")
            if cover < .10:
                tags.append("크기 작음")
            labels.append(base + [nm, no, " · ".join(tags)])
            # ---- 경계 점검(0 에서 표준편차 10% 안)
            edge = [f"{st}.{nm2}" for st in "MDGTc" for nm2, e in zip(("lo95", "hi95", "loB", "hiB"), q[st][:, j])
                    if abs(e) < .1 * sd[st][j]]
            report.append((base, no, nm, " · ".join(tags), {st: (pt[st][j], *q[st][:, j]) for st in "MDGTc"},
                           fails, edge, {st: round(v, 2) for st, v in tr.items()}, round(tcrit, 3),
                           (db[0, j], db760[0, j]), loo[:, j].min() / pt["D"][j]))
            for st in "MDG":
                ex(f"KS|{pn}|{Xn}|{sc}|{s}|{st}", ks[st][j])
            if prim:
                ex(f"H1|{pn}|{Xn}|{sc}|{s}|D", h1["D"][j], *h1b[:, j])
                ex(f"H2|{pn}|{Xn}|{sc}|{s}|D", h2["D"][j], *h2b[:, j])
                ex(f"LOOmin|{pn}|{s}", loo[:, j].min())
                ex(f"exDotcom|{pn}|{s}|D", dp[j], *db[:, j])
                for st in "MD":
                    ex(f"y2013|{pn}|{s}|{st}", y[st][j], *yq[st][:, j])
                for st in "MDG":
                    ex(f"to2025|{pn}|{s}|{st}", t25[st][j], *ci(t25b[st][:, j]))

# ------------------------------------------------------------------ 덧붙임 (주 판정 칸)
kH = K["HM"]; nbm = MAIN & SC["nonbear"]
sq = nbm & QUIET
qp = points(sq, kH, FM); qb = boot(MAIN, sq, kH, FM, "MD", tag="quiet")
s2 = sq & ~P2
q2 = points(s2, kH, FM); q2b = boot(MAIN, s2, kH, FM, "MD", tag="quietEx2")
mi = np.flatnonzero(MAIN); Z = np.column_stack([np.ones(760), xv[mi], xp[mi]])
Rz = FM[mi] - Z @ ols(Z, FM[mi]); a = (nbm & kH)[mi]; b = (nbm & ~kH)[mi]
stat = lambda R: R[a].mean(0) - R[b].mean(0)
act = stat(Rz); sh = np.array([stat(np.roll(Rz, kk, axis=0)) for kk in range(60, 701)]); assert len(sh) == 641
ptime = (1 + (sh >= act).sum(0)) / 642
ref = np.column_stack([(mx - mkt).to_numpy(), xv])
rp = points(nbm, kH, ref); rb = boot(MAIN, nbm, kH, ref, "MDG", tag="N")
FD = mat(DEC, keys[:10]); dpnt = points(nbm, kH, FD); dbt = boot(MAIN, nbm, kH, FD, "MDG", tag="dec")
for j, (pn, s) in enumerate(keys[:10]):
    for st in "MD":
        ex(f"quiet|{pn}|{s}|{st}", qp[st][j], *ci(qb[st][:, j]))
        ex(f"quietEx2|{pn}|{s}|{st}", q2[st][j], *ci(q2b[st][:, j]))
    ex(f"ptime|{pn}|{s}", ptime[j])
    e = np.sort(FM[nbm & kH, j] - FM[nbm, j].mean())[::-1]
    ex(f"top5share|{pn}|{s}", e[:5].sum() / e.sum())
    for ym in ("2026-07", "2026-10"):
        ex(f"m{ym.replace('-', '')}|{pn}|{s}", FM[IDX.get_loc(pd.Period(ym)), j])
    for st in "MDG":
        ex(f"dec|{pn}|{s}|{st}", dpnt[st][j], *ci(dbt[st][:, j]))
for st in "MDG":
    ex(f"N|HM|nonbear|{st}", rp[st][0], *ci(rb[st][:, 0]))
ex("mktx|HM|nonbear|M", rp["M"][1], *ci(rb["M"][:, 1]))

ek = [("LS", "VAL"), ("LS", "SIZE"), ("LO", "VAL"), ("LO", "SIZE")]
FE = np.column_stack([f3["HML"], f3["SMB"], bm["Hi 20"] - mx, me["Lo 20"] - mx])
for sc in ("all", "nonbear"):
    se = EARLY & SC[sc]; ep = points(se, KE["HM"], FE); eb = boot(EARLY, se, KE["HM"], FE, "MDG", tag=f"early|{sc}")
    print("early", sc, "n_crash", (se & KE["HM"]).sum(), "spell", spells(se & KE["HM"]))
    for j, (pn, s) in enumerate(ek):
        for st in "MDG":
            ex(f"early|{pn}|{s}|{sc}|{st}", ep[st][j], *ci(eb[st][:, j]))


def dump(name, head, rows):
    with open(os.path.join(OUT, name), "w", encoding="utf-8", newline="") as fh:
        cw = csv.writer(fh); cw.writerow(head); cw.writerows(rows)
dump("r01_cells.csv", "panel,X,scope,shield,stat,point,sd,lo95,hi95,loB,hiB".split(","), cells)
dump("r01_labels.csv", "panel,X,scope,shield,label,label_no,tags".split(","), labels)
dump("r01_extra.csv", "key,point,lo95,hi95".split(","), extra)

# ------------------------------------------------------------------ 화면 점검
print("문턱", THR, THRU, "앞구간", THRE)
for Xn in XS:
    for n, kk in (("K10", K), ("KS", KS)):
        t = MAIN & kk[Xn]; u = t & SC["nonbear"]
        print(Xn, n, t.sum(), spells(t), "비하락장", u.sum(), spells(u), "|시장|<=5%", (u & QUIET).sum(),
              "~94", (t & H1).sum(), "95~", (t & H2).sum(), "2013~", (t & Y13).sum())
print("하락장 달", int((B[MAIN] == 1).sum()), IDX[(B == 1).to_numpy()][-1], "첫 B", IDX[B.notna()][0], "quietEx2", (s2 & kH).sum())
print("w 평균", w[MAIN].mean(), "NaN", np.isnan(FM[MAIN]).sum(), np.isnan(FE[EARLY]).sum(), np.isnan(FD[MAIN]).sum())
print("버린 재표본 비율", {k: v for k, v in DISC.items() if v > 0})
for r in report:
    print("|".join(r[0]), r[1], r[2], "[", r[3], "]", "실패:", r[5], "경계:", r[6], "t:", r[7], r[8],
          "닷컴 하한 700/760:", [round(v, 5) for v in r[9]], "LOO비", round(r[10], 2))
    print("     ", {k: " ".join(f"{z:+.5f}" for z in v) for k, v in r[4].items()})
for e in extra:
    if not e[0].startswith("KS"):
        print(e[0], *[f"{float(z):+.5f}" if z else "-" for z in e[1:]])
