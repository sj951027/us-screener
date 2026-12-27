# -*- coding: utf-8 -*-
"""s03_shield.py — SPEC §1·§2: 급락 달의 방패. 본 판정 표와 덧붙임을 out/1*.csv 로 쓴다."""
import sys, warnings
import numpy as np, pandas as pd
from scipy import stats
import s02_core as c
from s02_core import OUT
warnings.filterwarnings("ignore", category=RuntimeWarning); SEED, LB = 20261227, 24
SHN = ["VAL", "PROF", "INV", "SIZE", "LVOL"]; KO = dict(VAL="가치", PROF="수익성", INV="투자", SIZE="소형", LVOL="저변동")
r6 = lambda s: np.round(np.asarray(s, float), 6)


# ── 재표본: 원형 블록의 합으로 충분통계량을 만든다 ──────────────────────────
class Boot:
    def __init__(s, n, reps=50000, L=LB, seed=SEED):
        s.n, s.L, k = n, L, int(np.ceil(n / L)); s.st = np.random.default_rng(seed).integers(0, n, (reps, k)); s.last = n - L * (k - 1)

    def sums(s, Z):
        """Z (n×p) → 재표본별 열 합 (reps×p)."""
        Z = np.asarray(Z, float); P = np.vstack([np.zeros((1, Z.shape[1])), np.cumsum(np.vstack([Z, Z[:s.L]]), axis=0)])
        full = P[np.arange(s.n) + s.L] - P[:s.n]; tail = P[np.arange(s.n) + s.last] - P[:s.n]; return full[s.st[:, :-1]].sum(axis=1) + tail[s.st[:, -1]]

    def path(s):
        """앞 n 개월의 위치 (reps×n)."""
        return ((s.st[:, :, None] + np.arange(s.L)) % s.n).reshape(len(s.st), -1)[:, :s.n]


_B = {}
def boot(n, reps=50000, L=LB):
    return _B.setdefault((n, reps, L), Boot(n, reps, L))


def gram(cols):
    """열 목록의 곱(위 삼각)과 자리표."""
    p = len(cols); ix = [(i, j) for i in range(p) for j in range(i, p)]; return np.column_stack([cols[i] * cols[j] for i, j in ix]), ix


def unpack(S, ix, p):
    A = np.zeros((len(S), p, p))
    for q, (i, j) in enumerate(ix):
        A[:, i, j] = A[:, j, i] = S[:, q]
    return A


def ests(A):
    """A: [1, K, x, x+, X, F] 의 곱합 행렬(범위 안). → M, D, G, T, c, G1(기울기 하나)."""
    n, k, F, KF = A[:, 0, 0], A[:, 0, 1], A[:, 0, 5], A[:, 1, 5]; M = KF / k; o = np.full((len(A), 6), np.nan); o[:, 0] = M; o[:, 1] = M - (F - KF) / (n - k); ok = (k > 0) & (k < n)
    def sol(ii):
        B, y = A[np.ix_(ok, ii, ii)], A[ok][:, ii, 5]; r = np.full((len(A), len(ii)), np.nan)
        try:
            r[ok] = np.linalg.solve(B, y[..., None])[..., 0]
        except np.linalg.LinAlgError:
            r[ok] = np.stack([np.linalg.lstsq(b, v, rcond=None)[0] for b, v in zip(B, y)])
        return r
    o[:, 2] = sol([0, 1, 2, 3])[:, 1]; q = sol([0, 1, 2, 3, 4]); o[:, 3], o[:, 4] = q[:, 1], q[:, 4]; o[:, 5] = sol([0, 1, 2])[:, 1]; return o


ST = ["M", "D", "G", "T", "c", "G1"]
def cell(F, X, K, x, mask, a=.05 / 10, reps=50000, L=LB, ci=True):
    """점추정과 CI. mask = 범위(비하락장 등), 재표본은 원래 축에서 하고 mask 만 남긴다."""
    m = np.asarray(mask, float); k = np.asarray(K, float) * m; F, X, x = (np.asarray(v, float) for v in (F, X, x)); Z, ix = gram([m, k, x * m, np.maximum(x, 0) * m, X * m, F * m]); pt = ests(unpack(Z.sum(0)[None], ix, 6))[0]
    r = pd.DataFrame({"point": pt}, index=ST)
    if ci:
        b = ests(unpack(boot(len(F), reps, L).sums(Z), ix, 6)); r["drop"] = np.isnan(b[:, 1]).mean(); r["sd"] = np.nanstd(b, axis=0, ddof=1)
        for nm, q in (("lo95", .025), ("hi95", .975), ("loB", a / 2), ("hiB", 1 - a / 2)):
            r[nm] = np.nanquantile(b, q, axis=0)
    return r


# ── 자료 ───────────────────────────────────────────────────────────────
def data():
    c.verify(); f3, f5, mom = c.factors(); p = c.prior(); con = c.ro(c.KF); T = "10_Portfolios_Prior_12_2"; w = c.block(con, "daily", "ret", T, "Number of Firms in Portfolios") * c.block(con, "daily", "ret", T, "Average Firm Size"); w = w["Hi PRIOR"] / w.sum(axis=1)
    D = pd.DataFrame(index=f3.index); D["x"], D["RF"] = f3["Mkt-RF"], f3.RF; D["Mkt"] = D.x + D.RF; D["Hi"], D["Lo"] = p["Hi PRIOR"], p["Lo PRIOR"]; D["Mx"] = (D.Mkt - w * D.Hi) / (1 - w); D["HM"], D["WML"], D["N"], D["Mom"], D["B"] = D.Hi - D.Mkt, D.Hi - D.Lo, D.Mx - D.Mkt, mom, c.bear(D.Mkt)
    U = {}
    for t, (h, l) in {"": ("Hi 20", "Lo 20"), "10": ("Hi 10", "Lo 10")}.items():
        for e in ("", "e"):
            q = {k: c.port(k, ew=e == "e") for k in ("BE-ME", "OP", "INV", "ME", "VAR", "RESVAR", "BETA")}
            U[t + e] = pd.DataFrame({"VAL": q["BE-ME"][h], "PROF": q["OP"][h], "INV": q["INV"][l], "SIZE": q["ME"][l], "LVOL": q["VAR"][l], "HVOL": q["VAR"][h], "RES": q["RESVAR"][l], "RESh": q["RESVAR"][h], "BET": q["BETA"][l], "BETh": q["BETA"][h]}).reindex(D.index)
    v = c.block(c.ro(c.SH), "ret", "v", "25_Portfolios_ME_VAR_5x5", "Average Value Weighted Returns -- Monthly"); lo, hi = ["SMALL LoVAR", "ME2 VAR1", "ME3 VAR1", "ME4 VAR1", "BIG LoVAR"], ["SMALL HiVAR", "ME2 VAR5", "ME3 VAR5", "ME4 VAR5", "BIG HiVAR"]
    LS = pd.DataFrame({"VAL": f5.HML, "PROF": f5.RMW, "INV": f5.CMA, "SIZE": f5.SMB, "LVOL": U[""].LVOL - U[""].HVOL}).reindex(D.index); LSe = pd.DataFrame({"VAL": f3.HML, "SIZE": f3.SMB}); neutral = (v[lo].mean(axis=1) - v[hi].mean(axis=1)).reindex(D.index)
    return D, U, LS, LSe, neutral


NAMES = {1: "함께 무너짐", 2: "방패 확인", 3: "방패 후보", 4: "방패 모양이나 불안정", 5: "벌었음, 시장 몫과 구분 안 됨", 6: "벌었음, 시장을 빼면 더 뚜렷", 7: "벌었음, 원래 평균과 구분 안 됨", 8: "평소보다 나았으나 벌었다고는 못 함", 9: "평소보다 더 나빴음", 10: "근거 없음"}


def label(r, stable, primary, spells, a=.05 / 10):
    m, d, g = (r.loc[k] for k in "MDG"); p95 = [z.lo95 > 0 for z in (m, d, g)]; tc = stats.t.ppf(1 - a / 2, spells - 1); pB = [z.loB > 0 and z.point / z.sd > tc for z in (m, d, g)]
    if (m.hiB if primary else m.hi95) < 0:
        return 1
    if primary and all(pB) and stable:
        return 2
    if all(p95):
        return 3 if stable else 4
    return {(True, True, False): 5, (True, False, True): 6, (True, False, False): 7, (False, True, True): 8}.get(tuple(p95), 9 if d.hi95 < 0 and g.hi95 < 0 else 10)


def main():
    D, U, LS, LSe, neutral = data(); I = D.index[D.index >= "196307"]; d = D.loc[I]; n = len(I); x = d.x.to_numpy(); nb = (d.B == 0).to_numpy(); al = np.ones(n, bool); Xs = {"HM": d.HM, "WML": d.WML}
    q = {k: np.quantile(v, .1) for k, v in Xs.items()}; q9 = {k: np.quantile(v, .9) for k, v in Xs.items()}; K = {k: r6(v) <= round(q[k], 6) for k, v in Xs.items()}; KS = {"HM": r6(d.HM) <= -.05, "WML": r6(d.WML) <= -.10}; K5w = r6(d.WML) <= -.05
    LO = {k: U[""][k].loc[I] - d.Mx for k in SHN}; P = {"LS": {k: LS[k].loc[I] for k in SHN}, "LO": LO}; LOm = {k: U[""][k].loc[I] - d.Mkt for k in SHN}
    ch = np.arange(n) // 60; h1 = I <= "199412"; dot = (I >= "199807") & (I <= "200306"); y13 = I >= "201301"; quiet = r6(d.Mkt.abs()) <= .05; two = I.isin(["202607", "202610"]); rows, lab, ex = [], [], []; add = lambda k, p, lo=np.nan, hi=np.nan: ex.append((k, p, lo, hi))
    Dpt = lambda F, k, m: F[k & m].mean() - F[~k & m].mean()
    for pn in ("LS", "LO"):
        for xn in ("HM", "WML"):
            for sc, m in (("all", al), ("nonbear", nb)):
                k = K[xn] & m; sp = c.spells(k); prim = xn == "HM" and sc == "nonbear"
                for s in SHN:
                    F = P[pn][s].to_numpy(); r = cell(F, Xs[xn], K[xn], x, m); ks = cell(F, Xs[xn], KS[xn], x, m, ci=False).point; loo = np.array([Dpt(F, K[xn], m & (ch != j)) for j in range(ch.max() + 1)]); halves = (Dpt(F, K[xn], m & h1), Dpt(F, K[xn], m & ~h1))
                    fail = [t for t, b in (("심한 급락", (ks[["M", "D", "G"]] > 0).all()), ("앞반", halves[0] > 0), ("뒷반", halves[1] > 0), ("60개월 빼기", (loo > 0).all())) if not b]; L = label(r, not fail, prim, sp); cov = -r.point.M / Xs[xn][k].mean()
                    for st in ("M", "D", "G", "T", "c", "G1"):
                        rows.append(dict(panel=pn, X=xn, scope=sc, shield=s, stat=st, **r.loc[st].drop("drop").to_dict()))
                    up = (Xs[xn].to_numpy() >= q9[xn]) & m
                    for st, v in dict(U=F[up].mean(), EF=F[m].mean(), sdF=F.std(ddof=1), win=(r6(F[k]) > 0).mean(), median=np.median(F[k]), worst=F[k].min(), cover=cov, n_crash=k.sum(), n_spell=sp, drop=r["drop"].max()).items():
                        rows.append(dict(panel=pn, X=xn, scope=sc, shield=s, stat=st, point=v))
                    if xn == "WML":
                        rows.append(dict(panel=pn, X=xn, scope=sc, shield=s, stat="M_le5", point=F[K5w & m].mean()))
                    tags = []; t, cc = r.loc["T"], r.loc["c"]; tags.append("무너질 때 특히 버팀" if t.lo95 > 0 else "모멘텀과 늘 거꾸로 움직인 결과" if t.lo95 <= 0 <= t.hi95 and cc.hi95 < 0 else "구분 안 됨"); xd = cell(F, Xs[xn], K[xn], x, m & ~dot).loc["D"]
                    if loo.min() < r.point.D / 2 or xd.lo95 <= 0:
                        w = int(np.argmin(loo)); tags.append(f"한 시기에 의존(D 최소 {loo.min() * 100:+.2f}, 뺀 창 {I[w * 60]}~; 닷컴 뺀 하한 {xd.lo95 * 100:+.2f})")
                    s13 = slice(int(np.argmax(y13)), n); z = cell(F[s13], Xs[xn][s13], K[xn][s13], x[s13], m[s13])
                    if z.lo95.D <= 0 <= z.hi95.D:
                        tags.append("2013년 뒤 확인 안 됨")
                    if cov < .1:
                        tags.append("크기 작음")
                    if pn == "LO" and r.lo95.M <= 0 and cell(LOm[s], Xs[xn], K[xn], x, m).lo95.M > 0:
                        tags.append("모멘텀 상위를 안 들고 있었을 뿐")
                    if r.hi95.D < .005:
                        tags.append("D 상한 < 0.5%p")
                    edge = [f"{a}.{b}" for a in "MDG" for b in (("lo95", "loB") if prim else ("lo95",)) if abs(r.loc[a, b]) < .1 * r.loc[a, "sd"]]; lab.append(dict(panel=pn, X=xn, scope=sc, shield=s, label_no=L, label=NAMES[L], fail="·".join(fail), edge="·".join(edge), tags=" · ".join(tags)))
                    for st in "MDG":
                        add(f"KS|{pn}|{xn}|{sc}|{s}|{st}", ks[st])
                    if not prim:
                        continue
                    add(f"H1|{pn}|{s}|D", halves[0]); add(f"H2|{pn}|{s}|D", halves[1]); add(f"LOOmin|{pn}|{s}", loo.min()); add(f"exDotcom|{pn}|{s}|D", xd.point, xd.lo95, xd.hi95)
                    for st in "MD":
                        add(f"y2013|{pn}|{s}|{st}", *z.loc[st, ["point", "lo95", "hi95"]])
                    j = I <= "202512"; z = cell(F[j], Xs[xn][j], K[xn][j], x[j], m[j])
                    for st in "MDG":
                        add(f"to2025|{pn}|{s}|{st}", *z.loc[st, ["point", "lo95", "hi95"]])
                    for nm, mm in (("quiet", m & quiet), ("quietEx2", m & quiet & ~two)):
                        z = cell(F, Xs[xn], K[xn], x, mm)
                        for st in "MD":
                            add(f"{nm}|{pn}|{s}|{st}", *z.loc[st, ["point", "lo95", "hi95"]])
                        add(f"{nm}|{pn}|{s}|win", (r6(F[k & mm]) > 0).mean())
                    A = np.column_stack([np.ones(n), x, np.maximum(x, 0)]); u = F - A @ np.linalg.lstsq(A, F, rcond=None)[0]; stt = lambda v: v[..., k].mean(-1) - v[..., m & ~K[xn]].mean(-1); sh = np.stack([np.roll(u, i) for i in range(60, 701)]); add(f"ptime|{pn}|{s}", (1 + (stt(sh) >= stt(u)).sum()) / (1 + len(sh)))
                    e = F[k] - F[m].mean(); add(f"top5share|{pn}|{s}", np.sort(e)[-5:].sum() / e.sum()); add(f"medD|{pn}|{s}", np.median(F[k]) - np.median(F[m & ~K[xn]]))
                    hm = Xs[xn].to_numpy()
                    for nm, a, b in (("a:문턱~-5", -.05, 9), ("b:-5~-8", -.08, -.05), ("c:<=-8", -9, -.08)):
                        z = k & (r6(hm) > a) & (r6(hm) <= b) if nm[0] != "c" else k & (r6(hm) <= -.08); add(f"size|{pn}|{s}|{nm}", F[z].mean()); add(f"size|{pn}|{s}|{nm}|pos/n", (F[z] > 0).sum() + z.sum() / 1000)
                    for h in ("202607", "202608", "202609", "202610"):
                        i = I.get_loc(h); add(f"m{h}|{pn}|{s}", F[i]); add(f"rank{h}|{pn}|{s}", (F > F[i]).sum() + 1)
                    lf = np.log1p(P[pn][s] if pn == "LS" else pd.Series(U[""][s] - D.Mx, D.index)).reindex(D.index); pr = lf.rolling(11).sum().shift(2).loc[I].to_numpy(); add(f"past|{pn}|{s}|up", F[k & (pr > 0)].mean()); add(f"past|{pn}|{s}|down", F[k & (pr <= 0)].mean()); add(f"past|{pn}|{s}|n_up", (k & (pr > 0)).sum()); add(f"past|{pn}|{s}|n_down", (k & (pr <= 0)).sum())
                    for h in ("202607", "202610"):
                        add(f"past|{pn}|{s}|{h}", np.expm1(pr[I.get_loc(h)]))
                    # 견고성
                    alt = {"dec": U["10"][s].loc[I] - d.Mx if pn == "LO" else (U["10"].LVOL - U["10"].HVOL).loc[I] if s == "LVOL" else None, "ew": U["e"][s].loc[I] - d.Mx if pn == "LO" else None, "vsMkt": LOm[s] if pn == "LO" else None}
                    if s == "LVOL":
                        b = U[""].loc[I]; alt.update(RESVAR=b.RES - b.RESh if pn == "LS" else b.RES - d.Mx, BETA=b.BET - b.BETh if pn == "LS" else b.BET - d.Mx, sizeneutral=neutral.loc[I] if pn == "LS" else None)
                    for nm, G in alt.items():
                        if G is not None:
                            z = cell(G, Xs[xn], K[xn], x, m); [add(f"{nm}|{pn}|{s}|{st}", *z.loc[st, ["point", "lo95", "hi95"]]) for st in "MDG"]
                    mo = d.Mom; z = cell(F, mo, r6(mo) <= round(np.quantile(mo, .1), 6), x, m); [add(f"Mom2x3|{pn}|{s}|{st}", *z.loc[st, ["point", "lo95", "hi95"]]) for st in "MDG"]
                    for bl in (12, 60):
                        z = cell(F, Xs[xn], K[xn], x, m, L=bl); [add(f"block{bl}|{pn}|{s}|{st}", *z.loc[st, ["point", "lo95", "hi95"]]) for st in "MDG"]
    for nm, F in (("N", d.N), ("mktx", d.x), ("RF-Mkt", d.RF - d.Mkt), ("HM", d.HM), ("WML", d.WML), ("Hi", d.Hi), ("Lo-Mkt", d.Lo - d.Mkt)):
        for xn in ("HM", "WML"):
            z = cell(F, Xs[xn], K[xn], x, nb); [add(f"{nm}|{xn}|nonbear|{st}", *z.loc[st, ["point", "lo95", "hi95"]]) for st in ("MDG" if nm not in ("mktx", "RF-Mkt", "HM", "WML") else "MD")]
    for h in ("202607", "202610"):
        [add(f"m{h}|{k}", d.loc[h, k]) for k in ("Hi", "Lo", "Mkt", "HM", "WML", "Mx", "N")]
    # 앞 구간 재현
    E = D.index[(D.index >= "192701") & (D.index <= "196306")]; e = D.loc[E]; ke = r6(e.HM) <= round(np.quantile(e.HM, .1), 6)
    for pn, S in (("LS", LSe), ("LO", U[""].sub(D.Mx, axis=0))):
        for s in ("VAL", "SIZE"):
            for sc, m in (("all", np.ones(len(E), bool)), ("nonbear", (e.B == 0).to_numpy())):
                z = cell(S[s].loc[E], e.HM, ke, e.x, m); [add(f"early|{pn}|{s}|{sc}|{st}", *z.loc[st, ["point", "lo95", "hi95"]]) for st in "MDG"]
    pd.DataFrame(rows).to_csv(OUT / "10_cells.csv", index=False, encoding="utf-8-sig"); pd.DataFrame(lab).to_csv(OUT / "11_labels.csv", index=False, encoding="utf-8-sig"); pd.DataFrame(ex, columns=["key", "point", "lo95", "hi95"]).to_csv(OUT / "12_extra.csv", index=False, encoding="utf-8-sig")


def noise():
    """우연 기준선: X 와 K 를 원형 이동. 주 판정 10칸의 '후보 이상' 개수."""
    from concurrent.futures import ProcessPoolExecutor
    ks = np.random.default_rng(SEED + 1).choice(np.arange(60, 701), 200, replace=False)
    with ProcessPoolExecutor(12) as ex:
        r = np.concatenate(list(ex.map(_noise, np.array_split(ks, 12))))
    o = pd.DataFrame(r, columns=["k", "후보이상", "확인"]); o.to_csv(OUT / "13_noise.csv", index=False, encoding="utf-8-sig"); print("우연 기준선: 후보 이상 평균", o.후보이상.mean(), "1개 이상", (o.후보이상 > 0).mean(), "분포", o.후보이상.value_counts().sort_index().to_dict(), "| 확인 평균", o.확인.mean(), "1개 이상", (o.확인 > 0).mean())


def _noise(ks):
    D, U, LS, _, _ = data(); I = D.index[D.index >= "196307"]; d = D.loc[I]; x = d.x.to_numpy(); nb = (d.B == 0).to_numpy(); ch = np.arange(len(I)) // 60; h1 = np.asarray(I <= "199412"); hm = d.HM.to_numpy(); q = np.quantile(hm, .1); out = []
    FF = [LS[s].loc[I].to_numpy() for s in SHN] + [(U[""][s].loc[I] - d.Mx).to_numpy() for s in SHN]
    for k in ks:
        X = np.roll(hm, k); K, Ks = r6(X) <= round(q, 6), r6(X) <= -.05; a = b = 0
        for F in FF:
            Dp = lambda m: F[K & m].mean() - F[~K & m].mean(); r = cell(F, X, K, x, nb, reps=2000); s = (cell(F, X, Ks, x, nb, ci=False).point[["M", "D", "G"]] > 0).all() and Dp(nb & h1) > 0 and Dp(nb & ~h1) > 0 and all(Dp(nb & (ch != j)) > 0 for j in range(13)); L = label(r, s, True, c.spells(K & nb)); a += L in (2, 3); b += L == 2
        out.append((k, a, b))
    return np.array(out)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); noise() if "noise" in sys.argv else main()
