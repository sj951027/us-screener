# -*- coding: utf-8 -*-
"""독립 재계산(SPEC.md 만 보고 작성). 사용: python r01_recompute.py load|signal|stats|check"""
import os, re, sqlite3, sys, csv
from pathlib import Path
import numpy as np, pandas as pd
REPO = Path(__file__).resolve().parents[2]
REL = Path(os.environ["US_DATA"])
W = Path(os.environ["PX_CACHE"])
sys.path.insert(0, str(REPO)); sys.path.insert(0, str(REPO / "research"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
START, END, SIG0, SNAP0 = "20230713", "20261230", "20240801", "20260712"
T = ["common", "adr", "mlp", "pref", "debt", "fund", "trust"]
TI = {k: i for i, k in enumerate(T)}
FIX = {
 "common": "BNS OPI PFBC UHT",
 "adr": "TSM BCS HSBC RIO UMC BP EQNR HMY NVS BVN YPF BBVA EMBJ SQM MUFG ING HDB NVO PAM SKM E IBN GGB TM HMC DEO PUK KB KT KEP CHT TLK TEO RDY WIT FMX ASR PAC CCU AKO.B PSO SNN TGS TKC",
 "mlp": "EPD SPH SGU NRP AB", "debt": "EAI ELC", "trust": "MSB NRT",
 "fund": "BAR JPC PTA RNP FFC LDP FPF NPFD DFP HPS HPI PSF HPF BME NXP BGR ASA BKT SOR BCX BST EIC ETO GAB GUT HQH HQL LEO RMT RVT VGM VTN"}
RE_ETN = re.compile(r"\bETNS?\b")

def ro(n): return sqlite3.connect(f"file:{(REL / n).as_posix()}?mode=ro", uri=True)

def finra(y):
    m = re.match(r"^(.+)-P([A-Z]?)$", y)
    return m.group(1) + "PR" + m.group(2) if m else y.replace("-", "")

def load():
    from sec_type_classify_20261222 import classify, ysym
    from us_ohlcv_collector import name_excluded
    fix = {ysym(s): k for k, v in FIX.items() for s in v.split()}
    c, s = ro("us_ohlcv.db"), ro("us_seed.db")
    cnt = pd.read_sql("select date,count(*) n from daily_ohlcv where date>=? and date<=? group by date", c, params=(START, END))
    D = cnt[cnt.n >= 0.1 * cnt.n.max()].date.astype(str).to_numpy()
    print("거래일", len(D), D[0], D[-1], "뺀 날", list(cnt[cnt.n < 0.1 * cnt.n.max()].date))
    L = pd.read_sql("select date,symbol,name,etf from listing_daily order by date", s)
    L = L[L.symbol.map(str.isascii)]
    L["y"] = L.symbol.map(ysym)
    last = L.groupby("y").tail(1).drop_duplicates("y", keep="last").set_index("y")
    ops = last[(last.etf != "Y") & ~last.name.map(name_excluded)].index
    first = L.groupby("y").date.min()
    px = pd.read_sql("select symbol,date,close,adj_close,volume from daily_ohlcv where date>=? and date<=?", c, params=(START, END))
    print("시세 행", len(px), "종목", px.symbol.nunique(), "운영 대상", len(ops), "목록에 없는 시세 종목", len(set(px.symbol) - set(last.index)))
    px = px[px.date.isin(set(D)) & px.symbol.isin(set(ops))]
    px = px[(px.close > 0) & (px.adj_close > 0)]
    syms = np.array(sorted(px.symbol.unique())); si = {x: i for i, x in enumerate(syms)}; di = {d: i for i, d in enumerate(D)}
    n, m = len(D), len(syms)
    C, A, V = (np.full((n, m), np.nan) for _ in range(3))
    r, k = px.date.map(di).to_numpy(), px.symbol.map(si).to_numpy()
    C[r, k], A[r, k], V[r, k] = px.close, px.adj_close, pd.to_numeric(px.volume)
    def scale(j, i, q):
        C[:i, j] /= q; A[:i, j] /= q; V[:i, j] *= q
    # 손 보정
    scale(si["CDLR"], di["20261105"], 4.0); scale(si["IGR"], di["20260102"], 1 / 3)
    for M in (C, A, V): M[di["20250110"], si["SCE-PN"]] = np.nan
    sp = pd.read_sql("select symbol,date,ratio from split_events where status='unadjusted' and ratio is not null order by symbol,date", c)
    for x, d, q in sp.itertuples(index=False):
        if x not in si: print("  분할", x, d, "운영 대상 아님"); continue
        j = si[x]; i = int(np.searchsorted(D, d)); ix = np.flatnonzero(np.isfinite(C[:, j]))
        a, b = ix[ix >= i], ix[ix < i]
        if not len(a) or not len(b): print("  분할", x, d, "앞뒤 봉 없음"); continue
        g = C[a[0], j] / C[b[-1], j] * q
        ok = 0.75 <= g <= 1.33
        if ok: scale(j, a[0], q)
        print("  분할", x, d, round(q, 4), f"{g:.3f}", "적용" if ok else "-")
    # 배수
    SI = pd.read_sql("select settlement_date d,symbol,avg_daily_vol v from short_interest", c)
    SI = SI[SI.d.str.fullmatch(r"\d{8}")]
    sd = sorted(SI.d.unique()); fs = {finra(x): i for i, x in enumerate(syms)}
    if len(fs) < m: print("  FINRA 표기 충돌", m - len(fs))
    SI = SI[SI.symbol.isin(fs.keys())]
    F = np.full((len(sd), m), np.nan)
    F[SI.d.map({d: i for i, d in enumerate(sd)}).to_numpy(), SI.symbol.map(fs).to_numpy()] = SI.v
    K = np.full((len(sd), m), np.nan)
    for p in range(1, len(sd)):
        rows = (D > sd[p - 1]) & (D <= sd[p])
        v = V[rows]; nb = np.isfinite(v).sum(0)
        with np.errstate(all="ignore"): q = F[p] / (np.nansum(v, 0) / nb)
        K[p] = np.where((nb >= 5) & np.isfinite(q) & (q > 0), q, np.nan)
    print("  배수 구한 비율(결제일 × 종목)", np.isfinite(K[1:]).mean().round(3))
    K = np.where((K >= 0.8) & (K <= 1.25), 1.0, K)
    K = pd.DataFrame(K).bfill().fillna(1.0).to_numpy()
    K = np.vstack([K, np.ones(m)])
    fac = K[np.searchsorted(sd, D)]
    # 종류: 그날 이름
    cls = np.zeros((n, m), np.int8); cache = {}
    L = L[L.y.isin(si)]
    for y, g in L.groupby("y"):
        j = si[y]
        if y in fix: cls[:, j] = TI[fix[y]]; continue
        nm = g.name.to_numpy(); dt = g.date.to_numpy(); sy = g.symbol.to_numpy()
        ch = [0] + [q for q in range(1, len(nm)) if nm[q] != nm[q - 1]]
        for z, q in enumerate(ch):
            key = (sy[q], nm[q])
            if key not in cache:
                cache[key] = TI["fund"] if RE_ETN.search((nm[q] or "").upper()) else TI[classify(*key)[0]]
            cls[(0 if z == 0 else int(np.searchsorted(D, dt[q]))):, j] = cache[key]
    fst = np.array([0 if first[y] <= SNAP0 else int(np.searchsorted(D, first[y])) for y in syms])
    names = np.array([str(last.name[y]) for y in syms])
    np.savez(W / "mat.npz", D=D.astype("U8"), syms=syms.astype("U12"), C=C, A=A, V=V, fac=fac, cls=cls, fst=fst, names=names.astype("U160"))
    print("종류 수(마지막 날)", {T[i]: int((cls[-1] == i).sum()) for i in range(7)})

def rmean(X, k, minp=1):
    return pd.DataFrame(X).rolling(k, min_periods=minp).mean().to_numpy()

def signal():
    z = np.load(W / "mat.npz"); D, syms, C, A, V, fac, cls, fst = (z[k] for k in "D syms C A V fac cls fst".split())
    n, m = C.shape
    R = np.full((n, m), np.nan); R[1:] = A[1:] / A[:-1] - 1
    amt = rmean(C * V, 20)
    rv = pd.DataFrame(R).rolling(21, min_periods=2).std().to_numpy()
    zero = rmean(np.where(np.isfinite(R), (R == 0) * 1.0, np.nan), 21)
    price = C / fac
    base = (price >= 5) & (amt >= 1e6)
    G = base & (rv >= 0.003) & (zero <= 0.5) & (np.arange(n)[:, None] >= fst[None, :])
    up = rmean(np.where(np.isfinite(R), (R > 0) * 1.0, np.nan), 63)
    mom = np.full((n, m), np.nan); mom[252:] = A[252 - 21:n - 21] / A[:n - 252] - 1
    i0 = int(np.searchsorted(D, SIG0)); b = base[i0]
    cov = np.isfinite(A[i0 - 252, b]).mean(); print(f"첫 신호일 {D[i0]} 252일 전 가격 보유율 {cov:.3f} (n={b.sum()})")
    assert cov >= 0.9
    # 가짜 단차
    Af = pd.DataFrame(A).ffill().to_numpy()
    pr = np.full((n, m), np.nan); pr[1:] = A[1:] / Af[:-1]
    pv = np.full((n, m), np.nan); pv[1:] = rmean(V, 20, 5)[:-1]
    fake = ((pr >= 2.2) | (pr <= 0.42)) & (V <= 0.5 * pv)
    for i, j in zip(*np.nonzero(fake)):
        if G[max(0, i - 65):i, j].any(): print("  가짜 단차(가드 통과 이력)", syms[j], D[i], round(pr[i, j], 3))
    print("가짜 단차", int(fake.sum()))
    bad = fake.copy(); st = pd.read_csv(REPO / "research/split_cliff_check_20261222.csv", dtype=str); st = st[st.verdict == "DB_STALE"]
    si = {x: j for j, x in enumerate(syms)}; miss = []
    for x, d in zip(st.symbol, st.date):
        i = int(np.searchsorted(D, d))
        if x in si and d >= D[0] and i < n: bad[i, si[x]] = True
        else: miss.append((x, d))
    print("DB_STALE", len(st), "밖", miss)
    fb = np.where(np.isfinite(A).any(0), np.isfinite(A).argmax(0), n)
    young = fb[None, :] > (np.arange(n)[:, None] - 252)
    low = np.zeros((n, m), bool)
    for i in range(i0, n):
        g = G[i]; low[i] = g & (amt[i] <= np.quantile(amt[i, g], 0.1))
    np.savez(W / "sig.npz", G=G, amt=amt, up=up, mom=mom, bad=bad, young=young, low=low, i0=i0)
    print("가드 통과 하루 평균", G[i0:].sum(1).mean())

def rets(A, bad, h):
    n, m = A.shape; Af = pd.DataFrame(A).ffill().to_numpy(); cb = np.vstack([np.zeros(m), np.cumsum(bad, 0)])
    X = np.full((n, m), np.nan)
    for t in range(n - 1 - h):
        e, x = t + 1, t + 1 + h
        r = np.where(np.isfinite(A[e]), Af[x] / A[e] - 1, np.nan)
        r[(cb[x + 1] - cb[e + 1]) > 0] = np.nan
        X[t] = r
    return X

def pct(x):
    return pd.Series(x).rank(pct=True).to_numpy()

def ranking(u, mom, up, amt):
    """u: 후보 종목 번호(코드순). → 순위순 종목 번호"""
    a, b, c = pct(mom[u]), pct(up[u]), pct(np.log10(amt[u]))
    s = np.round(a + np.where(np.isfinite(b), b, .5) + np.where(np.isfinite(c), c, .5), 12)
    k = np.isfinite(a); u, s = u[k], s[k]
    return u[np.argsort(-s, kind="stable")]

def boot(num, den, seed=20261231, nb=10000):
    n = len(num); lo, hi = [], []
    for L in (63, 126):
        rng = np.random.default_rng(seed + L); k = int(np.ceil(n / L)); lens = np.full(k, L); lens[-1] = n - L * (k - 1)
        st = rng.integers(0, n, (nb, k))
        cs = [np.concatenate([[0], np.cumsum(np.concatenate([v, v]))]) for v in (num, den)]
        q = (cs[0][st + lens] - cs[0][st]).sum(1); w = (cs[1][st + lens] - cs[1][st]).sum(1)
        with np.errstate(all="ignore"): r = q / w
        a, b = np.nanpercentile(r, [2.5, 97.5]); lo.append(a); hi.append(b)
    return min(lo), max(hi)

def stats():
    z = np.load(W / "mat.npz"); A, cls, D, syms = z["A"], z["cls"], z["D"], z["syms"]
    s = np.load(W / "sig.npz"); G, amt, up, mom, bad, young, low = (s[k] for k in "G amt up mom bad young low".split()); i0 = int(s["i0"])
    n, m = A.shape; out = []
    def add(*a): out.append(a)
    grp = {"ADR": cls == TI["adr"], "LP·MLP": cls == TI["mlp"], "우선주·채권형": (cls == TI["pref"]) | (cls == TI["debt"]), "상장 1년 미만": young, "거래대금 하위 10%": low}
    pft = np.isin(cls, [TI[k] for k in ("pref", "debt", "fund", "trust")])
    filt = {"ADR": grp["ADR"], "우선주·채권형·펀드·ETN·신탁": pft}
    top = {}; ftop = {}
    for i in range(i0, n):
        u = np.flatnonzero(G[i]); top[i] = ranking(u, mom[i], up[i], amt[i])
        for k, M in filt.items(): ftop[k, i] = ranking(u[~M[i, u]], mom[i], up[i], amt[i])
    pops = {"가드 통과": G.copy(), "상위 200": np.zeros((n, m), bool), "상위 50": np.zeros((n, m), bool)}
    pops["가드 통과"][:i0] = False
    for i in range(i0, n): pops["상위 200"][i, top[i][:200]] = True; pops["상위 50"][i, top[i][:50]] = True
    for p in ("상위 50", "상위 200", "가드 통과"):
        for g, M in grp.items(): add("mix", p, g, 0, "share", ((pops[p] & M)[i0:].sum(1) / pops[p][i0:].sum(1)).mean())
    for h in (20, 60):
        X = rets(A, bad, h); days = np.arange(i0, n - 1 - h); print("h", h, "신호일", len(days), D[days[0]], D[days[-1]])
        Xw = np.full_like(X, np.nan)
        for i in days:
            v = X[i, G[i]]; a, b = np.nanquantile(v, [.01, .99]); Xw[i] = np.clip(X[i], a, b)
        ok = np.isfinite(X); vals = {"L": np.where(ok, X <= -.4, np.nan), "W": np.where(ok, X >= .5, np.nan), "xw": Xw, "x": X}
        com = cls == TI["common"]
        for p, P in pops.items():
            Pc = P & com & ok
            add("types", p, "보통주", h, "stock_days", int(Pc[days].sum()))
            for k in "LW": add("types", p, "보통주", h, k + "_rate", vals[k][days][Pc[days]].mean())
            cm = {k: np.array([np.nanmean(v[i, Pc[i]]) if Pc[i].any() else np.nan for i in days]) for k, v in vals.items()}
            for g, M in grp.items():
                Q = (P & M & ok)[days]; cn = Q.sum(1); N = int(cn.sum())
                if not N: continue
                add("types", p, g, h, "stock_days", N)
                r0, _ = np.nonzero(Q); ns = int(Q.any(0).sum()); nd = int((cn > 0).sum())
                add("types", p, g, h, "n_symbols", ns); add("types", p, g, h, "n_days", nd)
                for k, v in vals.items():
                    vv = v[days][Q]
                    if k in "LW": add("types", p, g, h, k + "_rate", vv.mean())
                    num = np.bincount(r0, vv - cm[k][r0], minlength=len(days))
                    add("types", p, g, h, k + "_diff", num.sum() / N)
                    if k != "x" and ns >= 10 and nd >= 63:
                        a, b = boot(num, cn.astype(float)); add("types", p, g, h, k + "_diff_lo", a); add("types", p, g, h, k + "_diff_hi", b)
        for g in filt:
            for N in (50, 200):
                d = {k: [] for k in vals}; rep = []
                for i in days:
                    a, b = top[i][:N], ftop[g, i][:N]; rep.append(len(np.setdiff1d(a, b)))
                    for k, v in vals.items(): d[k].append(np.nanmean(v[i, b]) - np.nanmean(v[i, a]))
                p = f"상위 {N}"; d = {k: np.array(v) for k, v in d.items()}
                add("filters", p, g, h, "x_diff", d["x"].mean()); a, b = boot(d["x"], np.ones(len(days)))
                add("filters", p, g, h, "x_lo", a); add("filters", p, g, h, "x_hi", b)
                for k in ("xw", "L", "W"): add("filters", p, g, h, k + "_diff", d[k].mean())
                add("filters", p, g, h, "replaced", np.mean(rep))
    pd.DataFrame(out, columns="table pop group h stat value".split()).to_csv(Path(__file__).resolve().parent / "out" / "r01_results.csv", index=False, encoding="utf-8-sig")

def check():
    z = np.load(W / "mat.npz"); A, C, cls, D, syms, names, fac = (z[k] for k in "A C cls D syms names fac".split())
    s = np.load(W / "sig.npz"); G, amt, up, mom, bad = (s[k] for k in "G amt up mom bad".split()); i0 = int(s["i0"]); n = len(D)
    c = ro("us_ohlcv.db"); ov = []
    sc = pd.read_sql("select date,symbol,rank from score_daily where model='us_mus_v0'", c)
    P200 = np.zeros_like(G)
    for i in range(i0, n):
        o = ranking(np.flatnonzero(G[i]), mom[i], up[i], amt[i]); P200[i, o[:200]] = True
        r = sc[sc.date == D[i]]
        if len(r): ov.append((D[i], len(set(syms[o[:50]]) & set(r[r["rank"] <= 50].symbol)) / 50, len(set(syms[o[:200]]) & set(r[r["rank"] <= 200].symbol)) / 200, len(o) / len(r)))
    ov = pd.DataFrame(ov); print("실기록과 겹침 평균(50 · 200 · 종목 수 비)", ov[[1, 2, 3]].mean().round(3).tolist(), "최저", ov[[1, 2]].min().tolist())
    for k in T[1:]:
        q = (P200 & (cls == TI[k])).sum(0); o = np.argsort(-q)[:25]; print(k, "상위200 일수:", " ".join(f"{syms[j]}({q[j]})" for j in o if q[j]))
    for h in (20, 60):
        X = rets(A, bad, h); Y = np.where(G, X, np.nan)
        for lab, sgn in (("최고", -1), ("최저", 1)):
            b = np.nanmin(np.where(np.isfinite(Y), sgn * Y, np.inf), 0); o = np.argsort(b)[:25]
            print(h, lab, " ".join(f"{syms[j]}:{T[cls[-1, j]]}:{sgn * b[j]:.2f}@{D[np.nanargmin(np.where(np.isfinite(Y[:, j]), sgn * Y[:, j], np.inf))]}" for j in o))
        for k in ("adr", "mlp", "pref", "debt"):
            M = G & (cls == TI[k]) & np.isfinite(X); hit = (M & (X <= -.4)).sum(0); w = (M & (X >= .5)).sum(0)
            print(h, k, "지뢰 종목", int((hit > 0).sum()), " ".join(f"{syms[j]}({hit[j]})" for j in np.argsort(-hit)[:15] if hit[j]), "| 급등", int((w > 0).sum()), " ".join(f"{syms[j]}({w[j]})" for j in np.argsort(-w)[:15] if w[j]))
    q = (G[i0:] & (cls[i0:] == 0)).any(0)
    pat = re.compile(r"\b(TRUST|FUND|PARTNERS|L\.?P\.?|SPONSORED|DEPOSIT\w+|%|UNITS?|NOTES?)\b", re.I)
    print("보통주로 분류됐는데 이름이 의심스러운 것:", " | ".join(f"{syms[j]}:{names[j][:45]}" for j in np.flatnonzero(q) if pat.search(names[j]) and not re.search("REIT|Realty|Propert|Bancorp|Bank", names[j], re.I))[:7000])
    ra = np.full_like(A, np.nan); ra[1:] = A[1:] / A[:-1]; g1 = np.zeros_like(G); g1[1:] = G[:-1]
    J = ((ra >= 3) | (ra <= 1 / 3)) & g1; J[:i0] = False
    print("가드 통과 다음 날 3배 뛴 것:", " ".join(f"{syms[j]}@{D[i]}:{ra[i, j]:.2f}{'*' if bad[i, j] else ''}" for i, j in zip(*np.nonzero(J))))

def audit():
    z=np.load(W/"mat.npz");A,C,V,cls,D,syms,names,fac=(z[k] for k in "A C V cls D syms names fac".split())
    s=np.load(W/"sig.npz");G,amt,up,mom,bad,young,low=(s[k] for k in "G amt up mom bad young low".split());i0=int(s["i0"]);n=len(D)
    di={d:i for i,d in enumerate(D)};si={x:i for i,x in enumerate(syms)}
    for x,d in (("CDLR","20261105"),("IGR","20260102"),("IGR","20260908"),("SCE-PN","20250110"),("EMBJ","20261116"),("DFSC","20250423")):
        i=int(np.searchsorted(D,d));print(x,d,[(str(D[k]),round(float(A[k,si[x]]),3),float(V[k,si[x]])) for k in range(i-2,i+3)])
    P=np.zeros_like(G);P50=np.zeros_like(G)
    for i in range(i0,n):
        o=ranking(np.flatnonzero(G[i]),mom[i],up[i],amt[i]);P[i,o[:200]]=True;P50[i,o[:50]]=True
    g=G[i0:].any(0);com=(cls[-1]==0)&g;days=G[i0:].sum(0);p2=P.sum(0)
    bare=re.compile(r"COMMON|ORDINARY|CLASS|SHARES|STOCK|VOTING",re.I)
    print("종류 표기 없는 보통주:"," | ".join(f"{syms[j]}:{names[j][:32]}({p2[j]})" for j in np.flatnonzero(com) if not bare.search(names[j])))
    sp=re.compile(r"%|SERIES|PERPETUAL|CUMULATIVE|DEPOSIT|CLOSED|\bFUND|INCOME|MUNICIPAL|STRATEG|INVESTORS|ROYCE|NUVEEN|GABELLI|BLACKROCK|EATON|ABRDN|TEKLA|MACQUARIE|TRI-CONT|CONVERTIBLE|EQUITY TR|MEXICO|KOREA|INDIA|TAIWAN|REPRESENT|TRUST UNIT|ADAMS|SOURCE CAP|CENTRAL SEC|LIBERTY ALL",re.I)
    print("보통주 안의 펀드·우선주 꼴:"," | ".join(f"{syms[j]}:{names[j][:55]}({days[j]},{p2[j]})" for j in np.flatnonzero(com) if sp.search(names[j])))
    chk="SONY TEVA NTES BABA INFY VOD GSK SAP SHG WF PHI LPL SID CIG BAK BBD ITUB ABEV ELP SUZ VIV TIMB TV KOF AMX LYG NMR MFG SMFG TAK SNY UL HLN TTE AZN NGG RELX WPP BIDU JD PDD NOK ERIC TEF ORAN WDS BHP MBT CHA EC GFI AU SBSW DRD SSL IHG CRH LOGI RYAAY TX ENIC CX CIB BSBR BSAC BCH VLRS OMAB PKX TRMD FMS GRFS ARGX STLA SPOT PAGP HESM BIP BEP".split()
    print("보통주로 남은 외국 종목",{x:names[si[x]][-40:] for x in chk if x in si and cls[-1,si[x]]==0})
    i=di["20260713"];print("20260713 G 종류",{T[k]:int((G[i]&(cls[i]==k)).sum()) for k in range(7)},"young",int((G[i]&young[i]).sum()),"low",int(low[i].sum()))
    Q=G[i0:]&(cls[i0:]==0);print("보통주 중 young/low",(Q&young[i0:]).sum()/Q.sum(),(Q&low[i0:]).sum()/Q.sum(),"low 중 보통주",(Q&low[i0:]).sum()/low[i0:].sum())
    for h in (20,60):
        X=rets(A,bad,h);M=P50&(cls==1)&np.isfinite(X);c=M.sum(0);hit=(M&(X<=-.4)).sum(0)
        print(h,"상위50 ADR"," ".join(f"{syms[j]}({c[j]})" for j in np.argsort(-c)[:12]),"지뢰"," ".join(f"{syms[j]}({v})" for j,v in enumerate(hit) if v))
        E=G[i0:n-1-h]&~np.isfinite(X[i0:n-1-h]);ent=np.isfinite(A[i0+1:n-h]);print("수익 결측 종목-일",int(E.sum()),"단차 때문",int((E&ent).sum()))
    c=ro("us_ohlcv.db");r=pd.read_sql("select date,symbol,rank from score_daily where model='us_mus_v0'",c);r=r[r.symbol.isin(syms[(cls==2).any(0)])]
    print("실기록 LP 첫날",r.groupby("symbol").date.min().to_dict())
    print("기간 중 종류 바뀐 종목",[(str(syms[j]),T[cls[0,j]],T[cls[-1,j]],[str(D[k]) for k in range(1,n) if cls[k,j]!=cls[k-1,j]]) for j in range(len(syms)) if (cls[:,j]!=cls[0,j]).any()])

def audit2():
    z=np.load(W/"mat.npz");A,cls,D,syms,names=(z[k] for k in "A cls D syms names".split());s=np.load(W/"sig.npz");G,bad,amt,up,mom=(s[k] for k in "G bad amt up mom".split());i0=int(s["i0"]);n=len(D);si={x:i for i,x in enumerate(syms)}
    com=(cls[-1]==0)&G[i0:].any(0)
    pat=re.compile(r"S\.A\.|S\.A\b|N\.V\.|S\.A\.B|\bAG\b|\bSE\b|\bA/S\b|\bASA\b|COMPANIA|GRUPO|BANCO|BANK OF|TELECOM|CEMENT|KOREA|HOLDINGS LIMITED|LIMITED -? ?COMMON|LTD\.? COMMON STOCK|TRUST AUTHORITY|ZONES|AUTHORITY",re.I)
    print(" | ".join(f"{syms[j]}:{names[j][:50]}" for j in np.flatnonzero(com) if pat.search(names[j]) and not re.search("ORDINARY|COMMON SHARE",names[j],re.I)))
    sc=ro("us_seed.db")
    for x in ("PBT","TV","SID","NTZ","QH","CDLR"): print(x,sc.execute("select name,min(date),max(date) from listing_daily where symbol=? group by name",(x,)).fetchall())
    for h in (20,60):
        X=rets(A,bad,h)
        for x in ("UMC","ASX","VNET","GDS","ABVX","HPE-PC","NFEGP","XIFR"):
            j=si[x];g=G[:,j]&np.isfinite(X[:,j]);k=np.where(g,X[:,j],np.nan);print(h,x,T[cls[-1,j]],"min",round(float(np.nanmin(k)),3),D[np.nanargmin(k)],"max",round(float(np.nanmax(k)),3),D[np.nanargmax(k)])
        days=np.arange(i0,n-1-h);d=[]
        for i in days:
            u=np.flatnonzero(G[i]);a=ranking(u,mom[i],up[i],amt[i])[:50];b=ranking(u[cls[i,u]!=1],mom[i],up[i],amt[i])[:50];d.append(np.nanmean(X[i,b])-np.nanmean(X[i,a]))
        for sd in range(5): print("ADR 필터 N50 구간 시드별",h,sd,[round(float(v),5) for v in boot(np.array(d),np.ones(len(d)),seed=sd)])
if __name__ == "__main__": globals()[sys.argv[1]]()
