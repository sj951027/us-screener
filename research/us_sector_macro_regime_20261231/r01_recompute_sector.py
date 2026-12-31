# -*- coding: utf-8 -*-
"""독립 재계산 A — SPEC.md §2~§5 · §8 의 섹터 쪽(S1~S4 16칸 · E1·E2 8칸 · 병기 일부 · 등급)을 본 코드(lib_*.py · m0*.py)를 쓰지 않고 다시 계산해 ./out 의 CSV 와 대조한다.

실행: US_DATA=<us_ohlcv.db · us_seed.db 폴더> python r01_recompute_sector.py
  거시 DB 는 저장소 research/us_macro_10y.db(US_MACRO 로 바꿀 수 있음). 시세 행렬 캐시는 US_CACHE(기본 임시 폴더)에 둔다.
  화면에 출력하고, REC_OUT 을 주면 그 폴더에 compare_A.txt 와 재계산값 CSV 를 남긴다. DB 는 mode=ro. 약 40초(시세 캐시가 없는 첫 실행은 약 3분).

p(§5)는 두 가지로 낸다. 본 코드를 보기 전에 짠 것은 '섞은 뒤 짝이 없는 ETF 는 평균에서 빼기만 함'(p_norerank),
대조하면서 더한 것은 '빼고 순위를 다시 매겨 항상 3개를 채움'(p). SPEC §7 문장만으로는 어느 쪽인지 정해지지 않는다. 그 밖에 본 코드를 본 뒤 바꾼 것은 둘뿐이다: '거른 상위 50 의 SPY 대비'를 원 수익 판으로도
맞춘 것(처음에는 윈저화 판만 냈다), 묶음 계산을 행렬 곱으로 빠르게 한 것(값 같음).
"""
import csv, os, sqlite3, sys, tempfile
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ["US_DATA"])
MACRO = Path(os.environ.get("US_MACRO", HERE.parent / "us_macro_10y.db"))
CACHE = Path(os.environ.get("US_CACHE", tempfile.gettempdir()))
END, D0, ANCHOR0, SNAP0 = "20261224", "20230713", "20240801", "20260712"
SECT = [("Technology", "XLK"), ("Energy", "XLE"), ("Financial Services", "XLF"), ("Healthcare", "XLV"),
        ("Industrials", "XLI"), ("Consumer Cyclical", "XLY"), ("Consumer Defensive", "XLP"), ("Utilities", "XLU"),
        ("Basic Materials", "XLB"), ("Real Estate", "XLRE"), ("Communication Services", "XLC")]
LS, HS = (20, 60), (20, 60)
NB, NPERM = 10000, 500


def ro(p):
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


# ───────────────────────── 시세 행렬 (종목 × 거래일)
def load_px():
    src = DATA / "us_ohlcv.db"
    f = CACHE / f"r01_px_{src.stat().st_size}_{END}.npz"
    if not f.exists():
        con = ro(src)
        parts = [c for c in pd.read_sql("SELECT symbol,date,close,adj_close,volume FROM daily_ohlcv WHERE date>=? AND date<=?",
                                        con, params=(D0, END), chunksize=1_000_000)]
        df = pd.concat(parts)
        cnt = df["date"].value_counts()
        D = np.array(sorted(cnt[cnt >= 0.10 * cnt.max()].index))
        df = df[df["date"].isin(set(D))]
        for c in ("close", "adj_close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df[(df["close"] > 0) & (df["adj_close"] > 0)]
        sy = np.array(sorted(df["symbol"].unique()))
        r, c = np.searchsorted(sy, df["symbol"].to_numpy(str)), np.searchsorted(D, df["date"].to_numpy(str))
        M = {}
        for k, col in (("C", "close"), ("A", "adj_close"), ("V", "volume")):
            M[k] = np.full((len(sy), len(D)), np.nan)
            M[k][r, c] = df[col].to_numpy(float)
        np.savez(f, D=D.astype(str), sy=sy.astype(str), **M)
    z = np.load(f)
    return z["D"], z["sy"], z["C"], z["A"], z["V"]


def factor(D, sy, C, V):
    """FINRA 거래량 ÷ 야후 거래량(결제 기간별) — 8-K SPEC §1 의 '당시 가격 복원'."""
    con = ro(DATA / "us_ohlcv.db")
    si = pd.read_sql("SELECT settlement_date e, symbol s, avg_daily_vol v FROM short_interest", con)
    si = si[si["e"].str.fullmatch(r"\d{8}") & (si["e"] <= END)]
    es = np.array(sorted(si["e"].unique()))
    piv = si.pivot(index="s", columns="e", values="v").reindex(columns=es)
    piv = piv.reindex([s.replace("-P", "PR").replace("-", "") for s in sy]).to_numpy(float)
    F = np.ones_like(C)
    nxt = np.ones(len(sy))
    bar = np.isfinite(C)
    v = np.where(np.isfinite(V), V, 0.0) * bar
    for j in range(len(es) - 1, -1, -1):
        lo = es[j - 1] if j else ""
        k = np.flatnonzero((D > lo) & (D <= es[j]))
        if not len(k):
            continue
        n = bar[:, k].sum(1)
        with np.errstate(all="ignore"):
            m = piv[:, j] / (v[:, k].sum(1) / n)
        ok = (n >= 5) & (v[:, k].sum(1) > 0) & (piv[:, j] > 0) & np.isfinite(m)
        m = np.where((m >= 0.8) & (m <= 1.25), 1.0, m)
        nxt = np.where(ok, m, nxt)
        F[:, k] = nxt[:, None]
    return F


def pct_rank(x):
    return pd.Series(x).rank(pct=True).to_numpy()


# ───────────────────────── 구간
def boot(x, alphas):
    """원형 블록 재표본 평균의 백분위 — 블록 63 · 126 중 바깥쪽."""
    x = np.asarray(x, float)
    n = len(x)
    cs = np.concatenate([[0.0], np.cumsum(np.concatenate([x, x]))])
    out = {a: [np.inf, -np.inf] for a in alphas}
    for b in (63, 126):
        k = int(np.ceil(n / b))
        st = np.random.default_rng(20261231).integers(0, n, (NB, k))
        ln = np.full(k, b); ln[-1] = n - b * (k - 1)
        m = (cs[st + ln] - cs[st]).sum(1) / n
        for a in alphas:
            lo, hi = np.percentile(m, [50 * a, 100 - 50 * a])
            out[a] = [min(out[a][0], lo), max(out[a][1], hi)]
    return out


def perms():
    g, o = np.random.default_rng(20270101), []
    while len(o) < NPERM:
        p = g.permutation(11)
        if (p != np.arange(11)).any():
            o.append(p)
    return np.array(o)


def perm_p(x, xp):
    c = np.mean(xp)
    return (1 + np.sum(np.abs(xp - c) >= abs(x - c))) / (len(xp) + 1), np.sign(x - c), c


def label(sign, est, c95, cb, p, dirn, pieces):
    pos = lambda c: (c[0] > 0) if sign > 0 else (c[1] < 0)
    neg = lambda c: (c[1] < 0) if sign > 0 else (c[0] > 0)
    good = p < 0.05 and dirn == sign
    if pos(cb) and good and all(np.sign(v) == sign for v in pieces):
        return "통과"
    if pos(c95) and good:
        return "기움"
    if pos(c95):
        return "구간만"
    if neg(c95) and p < 0.05:
        return "거꾸로"
    return "근거 없음"


# ───────────────────────── 거시(ETF)
def load_etf():
    con = ro(MACRO)
    g = lambda s: dict(con.execute("SELECT date, adj_close FROM price_daily WHERE source='YAHOO' AND symbol=? AND date<=? AND adj_close>0", (s, END)))
    S = np.array(sorted(g("^GSPC")))
    P = np.array([[d.get(t, np.nan) for t in S] for d in (g(e) for _, e in SECT)])
    sp = g("SPY")
    return S, P, np.array([sp.get(t, np.nan) for t in S])


def fwd(P, h):
    R = np.full_like(P, np.nan)
    n = P.shape[-1]
    R[..., :n - 1 - h] = P[..., 1 + h:] / P[..., 1:n - h] - 1
    return R


def sw_masks(P, L):
    """날짜마다 강한 3 · 약한 3 (11 × 날짜 bool). 동률은 표 순서."""
    RS = np.full_like(P, np.nan)
    RS[:, L:] = P[:, L:] / P[:, :-L] - 1
    st, wk = np.zeros(P.shape, bool), np.zeros(P.shape, bool)
    for j in range(P.shape[1]):
        k = np.flatnonzero(np.isfinite(RS[:, j]))
        if len(k) < 6:
            continue
        o = k[np.argsort(-RS[k, j], kind="stable")]
        st[o[:3], j] = True
        wk[o[-3:], j] = True
    return st, wk


def etf_cells(S, P, SPY, PM):
    rows = []
    for L in LS:
        st, wk = sw_masks(P, L)
        RS = np.full_like(P, np.nan)
        RS[:, L:] = P[:, L:] / P[:, :-L] - 1
        for h in HS:
            R, Rs = fwd(P, h), fwd(SPY, h)

            def series(Rx):
                v = np.isfinite(Rx)
                Z = np.where(v, Rx, 0)
                with np.errstate(all="ignore"):
                    a = (Z * st).sum(0) / (v & st).sum(0)
                    b = (Z * wk).sum(0) / (v & wk).sum(0)
                return a, b
            a, b = series(R)
            use = st.any(0) & np.isfinite(a) & np.isfinite(b) & np.isfinite(Rs)
            RSu, Ru, Tn = RS[:, use], R[:, use], np.arange(use.sum())

            def rerank(p):
                """ETF i 가 p[i] 의 상대강도를 빌린다. 신호와 수익이 다 있는 ETF 끼리 다시 순위를 매긴다."""
                z = np.where(np.isfinite(RSu[p]) & np.isfinite(Ru), RSu[p], np.nan)
                m = np.isfinite(z).sum(0)
                o = np.argsort(np.where(np.isfinite(z), -z, np.inf), axis=0, kind="stable")
                return sum(Ru[o[q], Tn] for q in range(3)) / 3, sum(Ru[o[m - 1 - q, Tn], Tn] for q in range(3)) / 3
            pa = [series(R[p]) for p in PM]                      # 섞기: 순위 자리 i 의 수익을 ETF p[i] 의 것으로
            pb = [rerank(p) for p in PM]
            for k, x, cost, xs, xb in (("E1", a - b, 0, [u - w for u, w in pa], [u - w for u, w in pb]),
                                       ("E2", a - Rs, .001, [u - Rs for u, _ in pa], [u - Rs[use] for u, _ in pb])):
                y = x[use]
                p0, d0, c0 = perm_p(y.mean(), np.array([np.nanmean(q[use]) for q in xs]))
                p, d, c = perm_p(y.mean(), np.array([q.mean() for q in xb]))
                n = len(y); y = y - cost
                ci = boot(y, (.05, .05 / 8))
                pc = (y[:n // 2].mean(), y[n // 2:].mean())
                rows.append(dict(stat=k, L=L, h=h, n=n, first=S[use][0], last=S[use][-1], est=y.mean(), lo95=ci[.05][0], hi95=ci[.05][1],
                                 lob=ci[.05 / 8][0], hib=ci[.05 / 8][1], p=p, dir=d, pmean=c, half1=pc[0], half2=pc[1],
                                 label=label(1, y.mean(), ci[.05], ci[.05 / 8], p, d, pc),
                                 p_norerank=p0, label_norerank=label(1, y.mean(), ci[.05], ci[.05 / 8], p0, d0, pc)))
    return pd.DataFrame(rows)


# ───────────────────────── 종목
def stock_panel(S, P, SPY):
    D, sy, C, A, V = load_px()
    F = factor(D, sy, C, V)
    con = ro(DATA / "us_seed.db")
    first = dict(con.execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"))
    con = ro(DATA / "us_ohlcv.db")
    sec = dict(con.execute("SELECT symbol, sector FROM sector_cache"))
    sid = {s: i for i, (s, _) in enumerate(SECT)}
    secid = np.array([sid.get(sec.get(s), 11) for s in sy])       # 11 = 섹터 없음
    f0 = np.array([first.get(s, "") for s in sy])
    late = f0 > SNAP0
    n, m = C.shape
    R = np.full_like(A, np.nan); R[:, 1:] = A[:, 1:] / A[:, :-1] - 1
    AMT = C * V
    AF = pd.DataFrame(A.T).ffill().to_numpy().T
    assert set(D) <= set(S) and set(S[(S >= D[0]) & (S <= END)]) == set(D), "세션 축과 종목 거래일이 다르다"
    s_of = {d: j for j, d in enumerate(S)}
    out, ties = [], 0
    i0 = int(np.searchsorted(D, ANCHOR0))
    for i in range(i0, m):
        t = D[i]
        with np.errstate(all="ignore"):
            import warnings
            warnings.simplefilter("ignore")
            amt = np.nanmean(AMT[:, i - 19:i + 1], 1)
            nom5 = C[:, i] / F[:, i] >= 5
            if i == i0:
                den = nom5 & (amt >= 1e6)
                share = np.isfinite(A[den, i - 252]).mean()
                print(f"첫 앵커 {t} · 252세션 전 가격 보유율 {share:.4f} (n={den.sum()})")
                assert share >= .9
            w = R[:, i - 20:i + 1]
            nn = np.isfinite(w).sum(1)
            ok = (np.nanstd(w, 1, ddof=1) >= .003) & ((w == 0).sum(1) / nn <= .5) & nom5 & (amt >= 1e6)
            ok &= ~(late & (f0 > t))
            w6 = R[:, i - 62:i + 1]
            up = (w6 > 0).sum(1) / np.isfinite(w6).sum(1)
            mom = A[:, i - 21] / A[:, i - 252] - 1
        g = np.flatnonzero(ok)
        sc = pct_rank(mom[g]) + np.nan_to_num(pct_rank(up[g]), nan=.5) + np.nan_to_num(pct_rank(np.log10(amt[g])), nan=.5)
        keep = np.isfinite(sc)
        g, sc = g[keep], sc[keep]
        o = np.argsort(-sc, kind="stable")                       # 동점은 종목코드 순
        ties += sc[o][49] == sc[o][50]
        out.append((i, t, s_of[t], g[o]))
    print(f"앵커 {len(out)} ({out[0][1]}~{out[-1][1]}) · 유니버스 중앙값 {np.median([len(q[3]) for q in out]):.0f} · 50/51위 동점 {ties}일")
    return D, sy, A, AF, secid, out


def sector_cells(S, P, SPY, PM):
    from itertools import combinations
    D, sy, A, AF, secid, anc = stock_panel(S, P, SPY)
    m = len(D)
    trip = list(combinations(range(11), 3)); tid = {c: k for k, c in enumerate(trip)}
    inT = np.zeros((len(trip), 12), bool)
    for k, c in enumerate(trip):
        inT[k, list(c)] = True
    masks = {L: sw_masks(P, L) for L in LS}
    rows, side, daily = [], [], {}
    for h in HS:
        an = [q for q in anc if q[0] + 1 + h < m]
        T = len(an)
        f50 = {k: np.full((T, len(trip)), np.nan) for k in ("rw", "raw", "L20", "L40", "W50", "chg")}
        o50 = {k: np.zeros(T) for k in ("rw", "raw", "L20", "L40", "W50", "EWw", "EWr", "SPY")}
        s2 = {k: np.zeros((T, 12)) for k in ("n", "rw", "L20", "L40")}
        for q, (i, t, js, g) in enumerate(an):
            r = AF[g, i + 1 + h] / A[g, i + 1] - 1                # t+1 봉이 없으면 결측 → 뽑힌 뒤 빠짐
            v = np.isfinite(r)
            lo, hi = np.percentile(r[v], [1, 99])
            X = dict(rw=np.clip(r, lo, hi), raw=r, L20=np.where(v, r <= -.2, np.nan), L40=np.where(v, r <= -.4, np.nan), W50=np.where(v, r >= .5, np.nan))
            for k in X:
                o50[k][q] = np.nanmean(X[k][:50])
            o50["EWw"][q], o50["EWr"][q] = X["rw"][v].mean(), r[v].mean()
            o50["SPY"][q] = SPY[js + 1 + h] / SPY[js + 1] - 1
            sg = secid[g]
            top = sg[:700]
            kp = ~inT[:, top]
            pk = (kp & (np.cumsum(kp, 1) <= 50)).astype(float)
            assert (pk.sum(1) == 50).all()
            for kk in X:
                f50[kk][q] = pk @ np.nan_to_num(X[kk][:700]) / (pk @ v[:700])
            f50["chg"][q] = pk[:, 50:].sum(1)
            z = v[:200]
            s2["n"][q] = np.bincount(sg[:200][z], minlength=12)
            for kk in ("rw", "L20", "L40"):
                s2[kk][q] = np.bincount(sg[:200][z], X[kk][:200][z], minlength=12)
        yr = np.array([q[1][:4] for q in an])
        jj = np.array([q[2] for q in an])
        net = o50["rw"] - o50["SPY"] - .002
        for k, x in (("top50-SPY(rw,비용뒤)", net), ("top50-SPY(raw,비용뒤)", o50["raw"] - o50["SPY"] - .002),
                     ("top50-EW(rw)", o50["rw"] - o50["EWw"]), ("top50-EW(raw)", o50["raw"] - o50["EWr"]),
                     ("top50 L20", o50["L20"]), ("top50 L40", o50["L40"]), ("top50 W50", o50["W50"])):
            ci = boot(x, (.05,))[.05]
            side.append(dict(what=k, L=0, h=h, n=T, est=x.mean(), lo95=ci[0], hi95=ci[1]))
        for L in LS:
            st, wk = masks[L][0][:, jj], masks[L][1][:, jj]       # ETF 자리 × 앵커
            assert (st.sum(0) == 3).all() and (wk.sum(0) == 3).all()
            ar = np.arange(T)

            def calc(p):
                """섹터 i 가 ETF p[i] 의 순위를 빌려 쓴다 (p = 항등이면 실제)."""
                s_, w_ = st[p], wk[p]
                wi = np.where(w_.T)[1].reshape(T, 3)
                k = np.array([tid[tuple(c)] for c in wi])
                d = {kk: f50[kk][ar, k] - o50[kk] for kk in ("rw", "raw", "L20", "L40", "W50")}
                r = dict(S1=d["rw"], S2=d["L20"], S1raw=d["raw"], S2_L40=d["L40"], S1_W50=d["W50"], chg=f50["chg"][ar, k])
                ns, nw = (s2["n"][:, :11] * s_.T).sum(1), (s2["n"][:, :11] * w_.T).sum(1)
                with np.errstate(all="ignore"):
                    for nm, kk in (("S3", "rw"), ("S4", "L20"), ("S4_L40", "L40")):
                        r[nm] = (s2[kk][:, :11] * s_.T).sum(1) / ns - (s2[kk][:, :11] * w_.T).sum(1) / nw
                r["k"] = k
                return r
            z = calc(np.arange(11))
            zp = [calc(p) for p in PM]
            for nm in ("S1", "S2", "S3", "S4"):
                daily[L, h, nm] = pd.Series(z[nm] - (.002 * z["chg"] / 50 if nm == "S1" else 0), index=[q[1] for q in an])
            for nm, sg in (("S1", 1), ("S2", -1), ("S3", 1), ("S4", -1)):
                fin = np.isfinite(z[nm])
                gross = z[nm][fin]
                xp = np.array([np.nanmean(q[nm]) for q in zp])
                p, d, c = perm_p(gross.mean(), xp)
                y = gross - (.002 * z["chg"] / 50 if nm == "S1" else 0)
                ci = boot(y, (.05, .05 / 16))
                pc = [y[yr[fin] == a].mean() for a in ("2024", "2025", "2026")]
                rows.append(dict(stat=nm, L=L, h=h, n=len(y), est=y.mean(), lo95=ci[.05][0], hi95=ci[.05][1], lob=ci[.05 / 16][0], hib=ci[.05 / 16][1],
                                 p=p, dir=d, pmean=c, y2024=pc[0], y2025=pc[1], y2026=pc[2], label=label(sg, y.mean(), ci[.05], ci[.05 / 16], p, d, pc)))
            x5 = z["S1"] - .005 * z["chg"] / 50
            fs = f50["raw"][ar, z["k"]] - o50["SPY"] - .002
            fe = f50["rw"][ar, z["k"]] - o50["EWw"]
            for k, x in (("S1 비용 전", z["S1"]), ("S1 0.5%p", x5), ("S1 원 수익(비용 전)", z["S1raw"]), ("교체율", z["chg"] / 50), ("S2 L40 판", z["S2_L40"]), ("S1 W50 판", z["S1_W50"]),
                         ("S4 L40 판", z["S4_L40"]), ("거른50-SPY(raw,비용뒤)", fs), ("거른50-EW(rw)", fe),
                         ("거른50 L20", f50["L20"][ar, z["k"]]), ("거른50 L40", f50["L40"][ar, z["k"]])):
                x = x[np.isfinite(x)]
                ci = boot(x, (.05,))[.05]
                side.append(dict(what=k, L=L, h=h, n=len(x), est=x.mean(), lo95=ci[0], hi95=ci[1]))
    return pd.DataFrame(rows), pd.DataFrame(side), daily


# ───────────────────────── §8 등급
def grade(sc, et, side):
    g = lambda d, k, L, h: d[(d.stat == k) & (d.L == L) & (d.h == h)].iloc[0]
    why, cand = [], False
    for L in LS:
        for h in HS:
            s = {k: g(sc, k, L, h) for k in ("S1", "S2", "S3", "S4")}
            e1, e2 = g(et, "E1", L, h), g(et, "E2", L, h)
            a = s["S1"].label == "통과" or (s["S2"].label == "통과" and s["S1"].est >= 0)
            b, c = s["S3"].est > 0 and s["S4"].est < 0, e1.est > 0 and e2.est > 0
            cand |= a and b and c
            why.append(f"후보 L{L} h{h}: S1/S2 통과 조건 {a} · S3/S4 부호 {b} · E1/E2 부호 {c}")
    up = [f"{r.stat} L{r.L} h{r.h} {r.label}" for d in (sc, et[et.stat == "E1"]) for r in d.itertuples() if r.label in ("통과", "기움")]
    c1 = not up
    why.append(f"닫음①(S1~S4·E1 에 기움 이상 없음): {c1} {up}")
    c2, c3 = True, True
    for L in LS:
        for h in HS:
            u, lim = g(sc, "S1", L, h).hib, {20: .005, 60: .015}[h]
            q = side[(side.what == "top50 L20") & (side.h == h)].est.iloc[0]
            lo = g(sc, "S2", L, h).lob
            c2 &= u < lim; c3 &= lo > -q / 4
            why.append(f"닫음②③ L{L} h{h}: S1 보정 상한 {u*100:+.3f}%p < {lim*100}? {u < lim} · S2 보정 하한 {lo*100:+.3f}%p > {-q*25:+.3f}? {lo > -q/4}")
    gr = "채택 후보" if cand else "닫음" if c1 and c2 and c3 else "보류"
    why.append(f"닫음 조건 ① {c1} ② {c2} ③ {c3} → 등급 {gr}")
    return gr, why


# ───────────────────────── 대조 (여기서 처음 ./out 을 연다)
def compare(sc, et, side, daily, gr, why):
    O = HERE / "out"
    a, e = pd.read_csv(O / "sector_cells.csv"), pd.read_csv(O / "sector_etf_cells.csv")
    an = pd.read_csv(O / "sector_anchors.csv", dtype={"date": str})
    g0 = (O / "sector_grade.txt").read_text(encoding="utf-8").strip()
    T, tol = [], 1.5e-6
    tot = {"n": 0, "bad": 0, "mx": 0.0, "lab": 0, "labbad": 0}

    def line(head, base, mine, cols, lab=True):
        out, w = [], 0.0
        for c0, c1 in cols:
            x, y = float(base[c0]), float(mine[c1])
            pc = c0 in ("p", "n")
            df = abs(x - y); w = max(w, df)
            tot["n"] += 1; tot["bad"] += df > tol; tot["mx"] = max(tot["mx"], df)
            f = (lambda q: f"{q:.4f}") if c0 == "p" else (lambda q: f"{q:.0f}") if c0 == "n" else (lambda q: f"{q * 100:+.3f}")
            out.append(f"{c0} {f(x)}/{f(y)}" + (" ★" if df > tol else ""))
        s = f"{head}: " + " · ".join(out)
        if lab:
            tot["lab"] += 1; tot["labbad"] += base["label"] != mine["label"]
            s += f" · 라벨 {base['label']}/{mine['label']}" + (" ★" if base["label"] != mine["label"] else "")
        T.append(s + f" | 최대 차이 {w:.1e}")
    T.append("독립 재계산 A 대조 — 섹터(SPEC §2~§5 · §8). '본값/재계산값', 수익 · 비율은 %p(%), 차이는 비율 단위(본값은 소수 6자리 반올림). ★ = 차이 > 1.5e-6 또는 라벨 다름")
    T.append("\n[1] §4 S1~S4 16칸")
    com = [(c, c) for c in ("n", "est", "lo95", "hi95", "lob", "hib", "y2024", "y2025", "y2026", "p")]
    for r in sc.to_dict("records"):
        line(f"{r['stat']} L{r['L']} h{r['h']}", a[(a.stat == r["stat"]) & (a.L == r["L"]) & (a.h == r["h"])].iloc[0], r, com)
    mx = 0.0
    for (L, h, k), x in daily.items():
        q = an[(an.L == L) & (an.h == h)].set_index("date")[k]
        assert list(q.index) == list(x.index)
        mx = max(mx, float((q - x).abs().max()))
        assert (q.isna() == x.isna()).all()
    T.append(f"앵커별 값(sector_anchors.csv 의 S1~S4, {sum(map(len, daily.values()))}개): 최대 차이 {mx:.1e}")
    T.append("\n[2] §5 E1 · E2 8칸 — p 는 섞은 뒤 순위를 다시 매긴 판")
    com = [(c, c) for c in ("n", "est", "lo95", "hi95", "lob", "hib", "half1", "half2", "p")]
    for r in et.to_dict("records"):
        line(f"{r['stat']} L{r['L']} h{r['h']}", e[(e.stat == r["stat"]) & (e.L == r["L"]) & (e.h == r["h"])].iloc[0], r, com)
    T.append("  순위를 다시 매기지 않은 판(본 코드를 보기 전에 짠 것, 명세의 빈틈):")
    for r in et.to_dict("records"):
        b = e[(e.stat == r["stat"]) & (e.L == r["L"]) & (e.h == r["h"])].iloc[0]
        T.append(f"  {r['stat']} L{r['L']} h{r['h']}: p 본 {b['p']:.4f} / 재순위 없음 {r['p_norerank']:.4f} · 라벨 {b['label']} / {r['label_norerank']}" + (" ★라벨 다름" if b["label"] != r["label_norerank"] else ""))
    T.append("\n[3] 병기")
    com = [(c, c) for c in ("n", "est", "lo95", "hi95")]
    for k, w, per in (("top50-SPY(raw,비용뒤)", "base_spy", 0), ("top50-EW(rw)", "base_ew", 0), ("top50 L20", "base_L20", 0), ("top50 L40", "base_L40", 0), ("top50 W50", "base_W50", 0),
                      ("거른50-SPY(raw,비용뒤)", "fil_spy", 1), ("거른50-EW(rw)", "fil_ew", 1), ("거른50 L20", "fil_L20", 1), ("거른50 L40", "fil_L40", 1),
                      ("교체율", "chg", 1), ("S1 비용 전", "S1_gross", 1), ("S1 0.5%p", "S1_50bp", 1), ("S1 원 수익(비용 전)", "S1_raw", 1),
                      ("S2 L40 판", "S2_L40", 1), ("S1 W50 판", "S2_W50", 1), ("S4 L40 판", "S4_L40", 1)):
        for r in side[side.what == k].to_dict("records"):
            line(f"{w} " + (f"L{r['L']} " if per else "") + f"h{r['h']}", a[(a.stat == w) & (a.h == r["h"]) & ((a.L == r["L"]) | (not per))].iloc[0], r, com, lab=False)
    for r in side[side.what == "top50-SPY(rw,비용뒤)"].to_dict("records"):
        T.append(f"  참고(명세의 빈틈): SPY 대비를 윈저화 수익으로 재면 h{r['h']} {r['est']*100:+.2f}%p [{r['lo95']*100:+.2f}, {r['hi95']*100:+.2f}] — 본값은 원 수익")
    T.append(f"\n[4] 등급: 본 {g0} / 재계산 {gr}" + ("" if g0 == gr else " ★"))
    T += ["  " + w for w in why]
    T.append("""
[5] 처음 대조에서 어긋난 칸의 원인 (본 코드를 보기 전 값 기준, 2026-12-31 확인)
  - E1 · E2 의 p 8칸과 라벨 1칸(E2 L20 h20): 명세의 빈틈. '섞인 짝이 없는 날은 그 ETF 를 뺀다'가 뺀 뒤 순위를 다시 매기는지(본 코드: 항상 3개) 빼기만 하는지(재계산: 0~3개 평균) 말하지 않는다.
    다시 매기면 8칸 모두 소수 6자리까지 같다. 빼기만 하면 섞은 짝의 표준편차가 커져 p 가 커진다. 섞는 방향(본: ETF i 가 p[i] 의 순위를 빌림 / 재계산: 그 반대)도 명세에 없고 차이에 보탠다.
    E2 L20 h20 의 p: 본 0.0259 → 재순위만 안 하면 0.0499 → 방향까지 반대면 0.0539. E1 L60 h20: 0.0319 → 0.0539 → 0.0878. L60 칸은 두 몫이 비슷하다.
    E2 L20 h20 의 '거꾸로'는 이 선택에 따라 바뀌는 경계값이다. 등급에는 쓰이지 않는다(E2 는 점추정 부호만 본다).
  - 상위 50 의 SPY 대비: 명세가 원 수익 · 윈저화를 정하지 않았다(본값은 원 수익). h20 은 부호가 갈리나 둘 다 0 을 포함하고, 판정에 쓰지 않는다.
  - 상장 목록의 종목 표기($ · . → -P · -)를 본 코드는 바꿔 맞추고 재계산은 바꾸지 않았다. 등장일 판정이 갈리는 종목은 우선주 14개, 값의 차이는 없다. 명세에는 적혀 있지 않다.""")
    T.append(f"\n[합계] 수치 {tot['n']}개 중 어긋남 {tot['bad']}개(최대 차이 {tot['mx']:.1e}) · 라벨 {tot['lab']}개 중 어긋남 {tot['labbad']}개 · 등급 {'일치' if g0 == gr else '불일치'}")
    return "\n".join(T)


def main():
    S, P, SPY = load_etf()
    PM = perms()
    et = etf_cells(S, P, SPY, PM)
    sc, side, daily = sector_cells(S, P, SPY, PM)
    gr, why = grade(sc, et, side)
    txt = compare(sc, et, side, daily, gr, why)
    print(txt)
    if os.environ.get("REC_OUT"):
        o = Path(os.environ["REC_OUT"])
        (o / "compare_A.txt").write_text(txt + "\n", encoding="utf-8", newline="\n")
        for n, d in (("sector", sc), ("etf", et), ("side", side)):
            d.to_csv(o / f"rec_{n}.csv", index=False)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
