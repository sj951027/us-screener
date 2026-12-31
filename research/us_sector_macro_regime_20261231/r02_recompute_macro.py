# -*- coding: utf-8 -*-
"""거시 온도계(SPEC §3 · §6 · §7 · §8)를 SPEC.md 만 보고 따로 짠 코드로 다시 계산해 ./out 의 macro_* 파일과 맞춰 본다(본 코드 lib_*.py · m0*.py 를 부르지 않는다).

명세가 정하지 않은 두 곳은 두 정의를 다 내고 어느 쪽이 본값과 맞는지 적는다(첫 계산은 앞쪽 정의였고 뒤쪽은 본 코드를 본 뒤 더했다).
  ① 상위 50 − SPY 의 상위 50 평균: 윈저화 rw / 원 수익   ② 회피 실력 구간의 평균 비중: 전체 표본 값으로 고정 / 재표본마다 다시 냄

실행: US_DATA=<us_ohlcv.db · us_seed.db 폴더> python r02_recompute_macro.py [대조 결과를 쓸 폴더]
  거시 DB 는 이 파일의 윗폴더(research/)에서 찾는다. 다른 데서 돌리면 US_RESEARCH 로 알려 준다.
  US_CACHE 를 주면 시세 행렬을 그 폴더에 npz 로 남겨 다시 쓴다(시험용). 모두 읽기 전용(mode=ro).
"""
import csv, math, os, sqlite3, sys, time
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("US_DATA", "")
RES = os.environ.get("US_RESEARCH") or os.path.dirname(HERE)
CACHE = os.environ.get("US_CACHE")
OUT = os.path.join(HERE, "out")
END, KF_END, D0, A0, LIST0 = "20261224", "20261030", "20230713", "20240801", "20260712"
GAUGES, HS, STATS = ["VIX", "TNX", "HYGIEF", "COMBO"], [20, 60], ["M1", "M2", "M3"]
NB, BLOCKS, SEED, NCELL = 10000, (63, 126), 20261231, 24
EDGES = np.array([13, 15, 17.5, 20, 22.5, 25, 30, 35, 45.0])
T0 = time.time()


def say(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def ro(path):
    return sqlite3.connect("file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro", uri=True)


# ── 거시 자료 ─────────────────────────────────────────────────────────────
def load_macro():
    c = ro(os.path.join(RES, "us_macro_10y.db"))

    def get(src, sym, col="adj_close"):
        r = c.execute(f"SELECT date,{col} FROM price_daily WHERE source=? AND symbol=? AND date<=? ORDER BY date", (src, sym, END)).fetchall()
        return pd.Series({d: v for d, v in r}, dtype=float)
    S = list(get("YAHOO", "^GSPC", "close").index)
    on = lambda s: s.reindex(S)
    vix = on(get("CBOE", "VIX", "close"))
    for src, sym in (("FRED", "VIXCLS"), ("YAHOO", "^VIX")):
        vix = vix.fillna(on(get(src, sym, "close")))
    m = {"vix": vix, "tnx": on(get("YAHOO", "^TNX", "close")).ffill(limit=3), "irx": on(get("YAHOO", "^IRX", "close")).ffill(limit=3),
         "spy": on(get("YAHOO", "SPY")), "hyg": on(get("YAHOO", "HYG")), "ief": on(get("YAHOO", "IEF"))}
    c.close()
    k = ro(os.path.join(RES, "ken_french_mom.db"))

    def kf(file, block, col):
        r = k.execute("SELECT date,ret FROM daily WHERE file=? AND block=? AND col=? AND date>='19900101' AND date<=?", (file, block, col, KF_END)).fetchall()
        return pd.Series(dict(r), dtype=float).reindex(S) / 100
    m["hi"] = kf("10_Portfolios_Prior_12_2_Daily", "Average Value Weighted Returns -- Daily", "Hi PRIOR")
    f = "F-F_Research_Data_Factors_daily"
    m["mkt"] = kf(f, "main", "Mkt-RF") + kf(f, "main", "RF")
    k.close()
    return S, {a: b.to_numpy() for a, b in m.items()}


def lagdiff(x, L, f):
    y = np.full(len(x), np.nan)
    y[L:] = f(x[L:], x[:-L])
    return y


def signals(m, q):
    ratio = m["hyg"] / m["ief"]
    raw = {"VIX": m["vix"], "TNX": lagdiff(m["tnx"], 20, lambda a, b: a - b), "HYGIEF": lagdiff(ratio, 20, lambda a, b: -(a / b - 1))}
    s = {}
    for g, x in raw.items():
        x = np.round(x, 6)
        v = np.full(len(x), np.nan)
        hist = []                                     # t−1 까지의 유효값(정렬 유지)
        for t in range(len(x)):
            if np.isnan(x[t]):
                continue
            if len(hist) >= 252:
                p = q * (len(hist) - 1); lo = int(math.floor(p)); hi = min(lo + 1, len(hist) - 1)
                v[t] = float(x[t] >= round(hist[lo] + (p - lo) * (hist[hi] - hist[lo]), 6))
            hist.insert(int(np.searchsorted(hist, x[t])) if hist else 0, x[t])
        s[g] = v
    tot = s["VIX"] + s["TNX"] + s["HYGIEF"]
    s["COMBO"] = np.where(np.isnan(tot), np.nan, (tot >= 2).astype(float))
    return s


def fwd(level, h):
    y = np.full(len(level), np.nan)
    y[:-(h + 1)] = level[h + 1:] / level[1:-h] - 1
    return y


def outcomes(m):
    Y, spy = {}, m["spy"]
    lv = lambda r: np.where(np.isnan(r), np.nan, np.cumprod(1 + np.nan_to_num(r)))
    for h in HS:
        Y["M1", h] = fwd(spy, h)
        Y["M2", h] = fwd(lv(m["hi"]), h) - fwd(lv(m["mkt"]), h)
        cut, y = {20: -0.05, 60: -0.10}[h], np.full(len(spy), np.nan)
        for t in range(len(spy) - h - 1):
            if not np.isnan(spy[t + 1]):
                y[t] = float((spy[t + 2:t + h + 2] / spy[t + 1] - 1).min() <= cut)
        Y["M3", h] = y
    return Y


# ── 통계 ──────────────────────────────────────────────────────────────────
def starts(n, b):
    return np.random.default_rng(SEED).integers(0, n, (NB, math.ceil(n / b)))


def boot_sums(cols, b):
    """열마다 원형 블록 재표본 합 (NB, 열수). 마지막 블록은 남는 길이만."""
    n = len(cols)
    P = np.vstack([np.zeros(cols.shape[1]), np.cumsum(np.vstack([cols, cols]), axis=0)])
    st = starts(n, b)
    out = np.zeros((NB, cols.shape[1]))
    for j in range(st.shape[1]):
        ln = min(b, n - j * b)
        out += P[st[:, j] + ln] - P[st[:, j]]
    return out


def design(s, y, bins):
    """칸(bin)마다 켜짐 수 · 켜짐 합 · 꺼짐 수 · 꺼짐 합."""
    ks = np.unique(bins)
    return np.column_stack([v for k in ks for v in ((bins == k) * s, (bins == k) * s * y, (bins == k) * (1 - s), (bins == k) * (1 - s) * y)])


def dstat(c):
    """합 → D. 칸이 여럿이면 켜짐 · 꺼짐이 모두 있는 칸의 차를 켜진 날 수로 가중."""
    c = np.atleast_2d(c)
    c = c.reshape(len(c), -1, 4)
    n1, y1, n0, y0 = np.round(c[..., 0]), c[..., 1], np.round(c[..., 2]), c[..., 3]
    ok = (n1 > 0) & (n0 > 0)
    with np.errstate(all="ignore"):
        d = np.where(ok, y1 / n1 - y0 / n0, 0)
        return (d * n1 * ok).sum(1) / (n1 * ok).sum(1)


def outer(samples, a):
    """두 블록 구간의 바깥쪽."""
    q = [np.percentile(x[~np.isnan(x)], [100 * a / 2, 100 * (1 - a / 2)]) for x in samples]
    return min(v[0] for v in q), max(v[1] for v in q)


def onsets(s, idx):
    """켜짐 시작의 위치(표본 안 순번). s 는 전체 축, 직전 20세션에 켜진 날이 없어야 한다."""
    on = np.nan_to_num(s) == 1
    return [k for k, t in enumerate(idx) if on[t] and not on[max(0, t - 20):t].any()]


def p_daily(s, idx, r, h, d):
    n1, n0 = s.sum(), (1 - s).sum()
    w = np.zeros(len(r)); w[idx] = s / n1 - (1 - s) / n0
    c, hit, here = np.zeros(len(r)), np.zeros(len(r), bool), np.zeros(len(r), bool)
    here[idx] = True
    for i in range(2, h + 2):
        c[i:] += w[:-i]; hit[i:] |= here[:-i]
    rr, cc = r[hit], c[hit]
    z = abs((cc * rr).sum()) / math.sqrt((cc ** 2 * (rr - rr.mean()) ** 2).sum())
    return math.erfc(z / math.sqrt(2)), np.sign(d)


def p_shift(s, y, bins, d):
    n = len(s)
    x = np.array([dstat(design(np.roll(s, k), y, bins).sum(0))[0] for k in range(126, n - 126 + 1, 7)])
    x = x[~np.isnan(x)]
    return (1 + (np.abs(x - x.mean()) >= abs(d - x.mean())).sum()) / (1 + len(x)), np.sign(d - x.mean()), len(x), x.mean()


def cell(g, st, h, s_all, Y, m):
    y_all = Y[st, h]
    match = st == "M3" and g != "VIX"
    ok = ~np.isnan(s_all) & ~np.isnan(y_all) & (~np.isnan(m["vix"]) if match else True)
    idx = np.flatnonzero(ok)
    s, y = s_all[idx], y_all[idx]
    bins = np.searchsorted(EDGES, m["vix"][idx], side="right") if match else np.zeros(len(idx), int)
    X = design(s, y, bins)
    r = {"gauge": g, "stat": st, "h": h, "n": len(idx), "n_on": int(s.sum()), "i0": idx[0], "i1": idx[-1], "D": dstat(X.sum(0))[0]}
    half = len(idx) // 2
    r["H1"], r["H2"] = dstat(X[:half].sum(0))[0], dstat(X[half:].sum(0))[0]
    ev = onsets(s_all, idx)
    r["ev"], r["ev1"], r["ev2"] = len(ev), sum(k < half for k in ev), sum(k >= half for k in ev)
    bs = [dstat(boot_sums(X, b)) for b in BLOCKS]
    r["lo95"], r["hi95"] = outer(bs, 0.05)
    r["loB"], r["hiB"] = outer(bs, 0.05 / NCELL)
    if st == "M3":
        r["p"], r["pdir"], r["K"], r["xbar"] = p_shift(s, y, bins, r["D"])
    else:
        lr = np.full(len(m["spy"]), np.nan)
        lr[1:] = np.log(m["spy"][1:] / m["spy"][:-1])
        r["p"], r["pdir"] = p_daily(s, idx, lr if st == "M1" else m["hi"] - m["mkt"], h, r["D"])
    e = 1 if st == "M3" else -1                          # 기대 방향
    lo, hi = (r["lo95"], r["hi95"]) if e > 0 else (-r["hi95"], -r["lo95"])
    lob = r["loB"] if e > 0 else -r["hiB"]
    sig = r["p"] < 0.05
    if lob > 0 and sig and r["pdir"] == e and e * r["H1"] > 0 and e * r["H2"] > 0:
        r["label"] = "통과"
    elif lo > 0:
        r["label"] = "기움" if sig and r["pdir"] == e else "구간만"
    elif hi < 0 and sig and r["pdir"] == -e:
        r["label"] = "거꾸로"
    else:
        r["label"] = "근거 없음"
    r["few"] = r["ev"] < 10 or min(r["ev1"], r["ev2"]) < 4
    return r


def overlay(s, r, irx):
    """현금 회피: w(u)=1−s(u−2)."""
    n = len(r)
    w, cash = np.full(n, np.nan), np.full(n, np.nan)
    w[2:] = 1 - s[:-2]
    cash[1:] = irx[:-1] / 100 / 252
    ok = ~np.isnan(w) & ~np.isnan(r) & ~np.isnan(cash)
    w, r, cash = w[ok], r[ok], cash[ok]
    dw = np.abs(np.diff(w, prepend=w[0]))
    rule = w * r + (1 - w) * cash - 0.001 * dw
    diff = rule - (w.mean() * r + (1 - w.mean()) * cash)
    lo, hi = outer([boot_sums(diff[:, None], b)[:, 0] / len(diff) for b in BLOCKS], 0.05)
    ex = r - cash                                        # ② 재표본마다 평균 비중을 다시 내면: 평균(w·ex − 비용) − 평균(w)·평균(ex)
    z = [boot_sums(np.column_stack([w * ex - 0.001 * dw, w, ex]), b) / len(r) for b in BLOCKS]
    lo2, hi2 = outer([x[:, 0] - x[:, 1] * x[:, 2] for x in z], 0.05)

    def perf(x):
        v = np.cumprod(1 + x)
        return v[-1] ** (252 / len(x)) - 1, (v / np.maximum.accumulate(np.r_[1, v])[1:] - 1).min()
    u = np.flatnonzero(ok)
    a = {"i0": u[0], "i1": u[-1], "n": len(r), "wbar": w.mean(), "sw": int((dw > 0).sum()), "skill": 252 * diff.mean(), "lo": 252 * lo, "hi": 252 * hi, "lo_re": 252 * lo2, "hi_re": 252 * hi2}
    a["cagr"], a["mdd"] = perf(rule)
    a["cagr_bh"], a["mdd_bh"] = perf(r)
    a["cagr_const"], a["mdd_const"] = perf(rule - diff)
    a["ann_arith"], a["ann_bh_arith"] = 252 * rule.mean(), 252 * r.mean()
    return a


# ── 종목 쪽: us_mus_v0 상위 50 ────────────────────────────────────────────
def load_px():
    f = os.path.join(CACHE, "r02_px.npz") if CACHE else None
    if f and os.path.exists(f):
        z = np.load(f, allow_pickle=True)
        return list(z["dd"]), list(z["sy"]), z["C"], z["A"], z["V"]
    c = ro(os.path.join(DATA, "us_ohlcv.db"))
    df = pd.read_sql("SELECT symbol,date,close,adj_close,volume FROM daily_ohlcv WHERE date>=? AND date<=?", c, params=(D0, END))
    c.close()
    n = df["date"].value_counts()
    dd = sorted(n.index[n >= 0.1 * n.max()])
    df = df[df["date"].isin(dd)]
    sy = sorted(df["symbol"].unique())
    a, b = pd.Categorical(df["symbol"], sy).codes, pd.Categorical(df["date"], dd).codes
    M = []
    for col in ("close", "adj_close", "volume"):
        x = np.full((len(sy), len(dd)), np.nan)
        x[a, b] = pd.to_numeric(df[col], errors="coerce").to_numpy(float)
        M.append(x)
    C, A, V = M
    bad = ~((C > 0) & (A > 0))
    C[bad], A[bad], V[bad] = np.nan, np.nan, np.nan
    if f:
        np.savez(f, dd=np.array(dd), sy=np.array(sy, object), C=C, A=A, V=V)
    return dd, sy, C, A, V


def split_factor(dd, sy, C, V):
    """당시 가격 배수(8-K 연구 SPEC §1): FINRA 평균거래량 ÷ 같은 결제 기간 야후 평균거래량."""
    c = ro(os.path.join(DATA, "us_ohlcv.db"))
    fin = pd.read_sql("SELECT settlement_date e, symbol, avg_daily_vol v FROM short_interest", c)
    c.close()
    fin = fin[fin["e"].str.fullmatch(r"\d{8}")]
    es = sorted(fin["e"].unique())
    pos = {}
    key = [s.replace("-P", "PR").replace("-", "") for s in sy]
    F = np.full((len(sy), len(es)), np.nan)
    D = np.array(dd)
    bar, vol = ~np.isnan(C), np.nan_to_num(V)
    for j, e in enumerate(es):
        lo = np.searchsorted(D, es[j - 1], side="right") if j else 0
        hi = np.searchsorted(D, e, side="right")
        pos[j] = (lo, hi)
        if hi <= lo:
            continue
        g = fin[fin["e"] == e].dropna(subset=["v"])
        x = pd.Series(key).map(dict(zip(g["symbol"], g["v"]))).to_numpy(float)
        nb = bar[:, lo:hi].sum(1); sv = vol[:, lo:hi].sum(1)
        with np.errstate(all="ignore"):
            f = x / (sv / nb)
        f[(nb < 5) | (sv <= 0) | ~(x > 0)] = np.nan
        f[(f >= 0.8) & (f <= 1.25)] = 1.0
        F[:, j] = f
    out = np.ones_like(C)
    nxt = np.ones(len(sy))
    for j in range(len(es) - 1, -1, -1):
        nxt = np.where(np.isnan(F[:, j]), nxt, F[:, j])
        lo, hi = pos[j]
        out[:, lo:hi] = nxt[:, None]
    return out


def stock_side():
    dd, sy, C, A, V = load_px()
    say("시세 행렬", C.shape, dd[0], dd[-1])
    nom = C / split_factor(dd, sy, C, V)
    c = ro(os.path.join(DATA, "us_seed.db"))
    first = {}
    for s, d in c.execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"):
        s = s.replace(".", "-").replace("$", "-P")       # 목록 표기(BRK.B · PSA$T)를 시세 표기(BRK-B · PSA-PT)로
        first[s] = min(d, first.get(s, d))
    c.close()
    fst = np.array([first.get(s, "0") for s in sy])
    late = np.where(fst > LIST0, fst, "0")
    R = np.full_like(A, np.nan)
    R[:, 1:] = A[:, 1:] / A[:, :-1] - 1
    AMT, AF = C * V, pd.DataFrame(A).ffill(axis=1).to_numpy()
    out = {h: [] for h in HS}
    N = len(dd)
    sleeves = {}                                        # 앵커 → 뽑힌 종목(진입일 봉 있는 것)
    for i in range(dd.index(min(d for d in dd if d >= A0)), N):
        w = pd.DataFrame(R[:, i - 20:i + 1])
        n = w.notna().sum(axis=1)
        amt20 = pd.DataFrame(AMT[:, i - 19:i + 1]).mean(axis=1).to_numpy()
        base = (nom[:, i] >= 5) & (amt20 >= 1e6)
        if not sleeves:
            cov = np.isfinite(A[base, i - 252]).mean()
            say(f"첫 앵커 {dd[i]} 252세션 전 보유율 {cov:.1%} (분모 {base.sum():,})")
            assert cov >= 0.9
        ok = (w.std(axis=1, ddof=1) >= 0.003).to_numpy() & (((w == 0).sum(axis=1) / n.where(n > 0)) <= 0.5).to_numpy() & base & (late <= dd[i])
        k = np.flatnonzero(ok)
        w63 = R[k, i - 62:i + 1]
        with np.errstate(all="ignore"):
            F = [A[k, i - 21] / A[k, i - 252] - 1, (w63 > 0).sum(1) / np.isfinite(w63).sum(1), np.log10(amt20[k])]
        rk = [pd.Series(x).rank(pct=True) for x in F]
        sc = (rk[0] + rk[1].fillna(0.5) + rk[2].fillna(0.5)).dropna().sort_values(ascending=False, kind="stable")
        uni = k[sc.index.to_numpy()]                    # 점수 순
        if i + 1 >= N:
            break
        has = np.isfinite(A[:, i + 1])
        top = uni[:50]; top = top[has[top]]
        sleeves[i] = top
        uh = uni[has[uni]]
        for h in HS:
            if i + 1 + h >= N:
                continue
            r = AF[uh, i + 1 + h] / A[uh, i + 1] - 1
            lo, hi = np.percentile(r, [1, 99])
            rt = AF[top, i + 1 + h] / A[top, i + 1] - 1
            out[h].append((dd[i], len(uni), np.clip(rt, lo, hi).mean(), np.clip(r, lo, hi).mean(), (rt <= -0.2).mean(), (rt <= -0.4).mean(), rt.mean()))
    out = {h: pd.DataFrame(v, columns=["t", "nuni", "top", "ew", "L20", "L40", "top_raw"]) for h, v in out.items()}
    # 20등분 묶음: 세션 u 에 앵커 u−21 … u−2 의 묶음 20개를 든다. 묶음 안은 사서 그대로 보유.
    pr = np.full(N, np.nan); i0 = min(sleeves)
    for u in range(i0 + 21, N):
        pr[u] = np.mean([(AF[sleeves[a], u] / A[sleeves[a], a + 1]).mean() / (AF[sleeves[a], u - 1] / A[sleeves[a], a + 1]).mean() - 1 for a in range(u - 21, u - 1)])
    return dd, out, pd.Series(pr, index=dd)


def grade(cells, ov):
    G, L = {}, {}
    for g in GAUGES:                                     # 회피 실력 상한은 비중 고정 판으로 본다(재추정 판이면 달라지는 등급이 있는지 함께 확인)
        c = {(r["stat"], r["h"]): r for r in cells if r["gauge"] == g}
        o = {"M1": ov[g, "SPY"], "M2": ov[g, "HI10"]}
        lean = [k for k, r in c.items() if r["label"] in ("통과", "기움")]
        count = [k for k in lean if not (g == "VIX" and k[0] == "M3")]
        few = [k for k, r in c.items() if r["few"]]
        cand = [k for k, r in c.items() if r["label"] == "통과" and not r["few"] and ((k[0] in o and o[k[0]]["lo"] > 0) or (k[0] == "M3" and g != "VIX"))]
        low = [f"{st}/h{h}" for st in ("M1", "M2") for h in HS if c[st, h]["lo95"] <= {20: -0.01, 60: -0.03}[h]]
        up = [k for k, x in o.items() if x["hi"] >= 0.01]
        assert up == [k for k, x in o.items() if x["hi_re"] >= 0.01] and all((x["lo"] > 0) == (x["lo_re"] > 0) for x in o.values())
        narrow = not low and not up
        why = []
        if cand:
            G[g] = "채택 후보"
        elif not count and narrow and not few:
            G[g] = "닫음"
        else:
            G[g] = "보류"
            if count: why.append("㉠ 기움 이상 " + " ".join(f"{a}/h{b}" for a, b in count))
            if not count and not narrow: why.append("㉡ 배제 못 함:" + (" 하한 문턱 아래 " + ",".join(low) if low else "") + (" 회피 실력 상한 ≥ +1%p " + ",".join({"M1": "SPY", "M2": "MOM10"}[k] for k in up) if up else ""))
            if few: why.append("㉢ 사례 부족 " + " ".join(f"{a}/h{b}" for a, b in few))
        L[g] = why
    top = next(x for x in ("채택 후보", "보류", "닫음") if x in G.values())
    return G, L, top


def compute():
    S, m = load_macro()
    say("세션", len(S), S[0], S[-1])
    Y = outcomes(m)
    sig = {q: signals(m, q) for q in (0.8, 0.9)}
    cells = []
    for g in GAUGES:
        for st in STATS:
            for h in HS:
                r = cell(g, st, h, sig[0.8][g], Y, m)
                r["q90"] = z = cell(g, st, h, sig[0.9][g], Y, m)
                r["D90"], r["n_on90"] = z["D"], z["n_on"]
                r["first"], r["last"] = S[r["i0"]], S[r["i1"]]
                cells.append(r)
                say(f"{g:6s} {st} h{h} n={r['n']} 켜짐={r['n_on']} {r['first']}~{r['last']} D={r['D']:+.4%} 95%[{r['lo95']:+.4%},{r['hi95']:+.4%}] 보정[{r['loB']:+.4%},{r['hiB']:+.4%}] "
                    f"p={r['p']:.4f} 반[{r['H1']:+.4%},{r['H2']:+.4%}] 시작={r['ev']}({r['ev1']}/{r['ev2']}) {r['label']} | 90% D={r['D90']:+.4%} 켜짐={r['n_on90']} {z['label']}")
    dd, top, pr = stock_side()
    say("상위 50 앵커", {h: (len(v), v['t'].iloc[0], v['t'].iloc[-1], round(v['nuni'].mean())) for h, v in top.items()})
    loc = {d: i for i, d in enumerate(S)}
    T50 = []
    for g in GAUGES:
        for h in HS:
            v = top[h]; ix = np.array([loc[d] for d in v["t"]])
            for q in (0.8, 0.9):
                s = sig[q][g][ix]
                for name, y in (("top50_spy", v["top"].to_numpy() - Y["M1", h][ix]), ("top50_spy_raw", v["top_raw"].to_numpy() - Y["M1", h][ix]), ("top50_ew", (v["top"] - v["ew"]).to_numpy()), ("L20", v["L20"].to_numpy()), ("L40", v["L40"].to_numpy())):
                    ok = ~np.isnan(s) & ~np.isnan(y)
                    a, b = y[ok & (s == 1)], y[ok & (s == 0)]
                    T50.append({"gauge": g, "h": h, "q": q, "stat": name, "n": int(ok.sum()), "n_on": len(a), "on": a.mean() if len(a) else np.nan, "off": b.mean(), "D": a.mean() - b.mean() if len(a) else np.nan,
                                "ev": len(onsets(sig[q][g], ix[ok]))})
    for r in T50:
        if r["q"] == 0.8:
            say(f"상위50 {r['gauge']:6s} h{r['h']} {r['stat']:9s} n={r['n']} 켜짐={r['n_on']} 시작={r['ev']} on={r['on']:+.4%} off={r['off']:+.4%} D={r['D']:+.4%}")
    spyr = np.full(len(S), np.nan); spyr[1:] = m["spy"][1:] / m["spy"][:-1] - 1
    tgt = {"SPY": spyr, "HI10": m["hi"], "TOP50": pr.reindex(S).to_numpy()}
    ov = {}
    for g in GAUGES:
        for k, r in tgt.items():
            o = ov[g, k] = overlay(sig[0.8][g], r, m["irx"])
            say(f"회피 {g:6s} {k:5s} n={o['n']} {S[o['i0']]}~{S[o['i1']]} 비중={o['wbar']:.4f} 전환={o['sw']} 실력={o['skill']:+.4%} [{o['lo']:+.4%},{o['hi']:+.4%}] (비중 재추정 [{o['lo_re']:+.4%},{o['hi_re']:+.4%}]) 연 {o['cagr']:+.4%}(산술 {o['ann_arith']:+.4%}) 낙폭 {o['mdd']:+.4%} | "
                f"보유 연 {o['cagr_bh']:+.4%} 낙폭 {o['mdd_bh']:+.4%} | 같은비중 연 {o['cagr_const']:+.4%} 낙폭 {o['mdd_const']:+.4%}")
    G, L, best = grade(cells, ov)
    for g in GAUGES:
        say("등급", g, G[g], " · ".join(L[g]))
    say("모듈 등급", best)
    return cells, T50, ov, (G, L, best)


# ── 대조 ──────────────────────────────────────────────────────────────────
def compare(cells, T50, ov, gr):
    """./out 의 값(소수 6자리)과 칸별로 맞춘다. |차이| ≤ 0.000001 이면 같음."""
    L, bad = [], {}
    rd = lambda f: list(csv.DictReader(open(os.path.join(OUT, f), encoding="utf-8")))
    tol = 1.0000001e-6

    def nums(tag, pairs):
        """pairs = (이름, 본값, 재계산값). 어긋난 이름의 목록."""
        off = [k for k, a, b in pairs if not (abs(float(a) - b) <= tol)]
        if off:
            bad[tag] = off
        return off
    line = lambda tag, pairs, off, tail="": L.append(f"{tag:26s} " + " · ".join(f"{k} {float(a):+.6f}/{b:+.6f}" for k, a, b in pairs) + f" | 최대 차 {max(abs(float(a) - b) for _, a, b in pairs):.1e} | " + ("어긋남 " + ",".join(off) if off else "같음") + tail)
    ref = {(round(float(r["q"]), 2), r["thermo"], r["stat"], int(r["h"])): r for r in rd("macro_cells.csv")}
    nc = {}
    for q in (0.8, 0.9):
        L.append(f"\n■ macro_cells.csv — {q:.0%} 분위 24칸 (본값/재계산값)")
        for c in cells:
            r = c if q == 0.8 else c["q90"]
            a = ref[q, r["gauge"], r["stat"], r["h"]]
            tag = f"{q:.0%} {r['gauge']} {r['stat']} h{r['h']}"
            pr = [("D", a["est"], r["D"]), ("95하", a["lo95"], r["lo95"]), ("95상", a["hi95"], r["hi95"]), ("보정하", a["lob"], r["loB"]), ("보정상", a["hib"], r["hiB"]), ("p", a["p"], r["p"]), ("앞반", a["half1"], r["H1"]), ("뒤반", a["half2"], r["H2"])]
            off = nums(tag, pr)
            for k, x, y in (("n", int(a["n"]), r["n"]), ("시작수", int(a["onsets"]), r["ev"]), ("라벨", a["label"], "사례 부족" if r["few"] else r["label"])):
                if x != y:
                    off.append(k); bad[tag] = off
            line(tag, pr, off, f" | n {a['n']}/{r['n']} 시작 {a['onsets']}/{r['ev']} 라벨 {a['label']}/{r['label']}")
            nc[q] = nc.get(q, 0) + (not off)
    L.append(f"   → 전부 같은 칸: 80% {nc[0.8]}/24 · 90% {nc[0.9]}/24")
    L.append("\n■ macro_top50.csv (본값/재계산값, 80% 분위)")
    mine = {(r["gauge"], r["h"], r["stat"]): r for r in T50 if r["q"] == 0.8}
    for a in rd("macro_top50.csv"):
        g, h, st = a["thermo"], int(a["h"]), a["stat"]
        for key in ([st, "top50_spy_raw"] if st == "top50_spy" else [st] if st != "top50" else []):
            r = mine[g, h, key]
            pr = [("켜짐", a["y_on"], r["on"]), ("꺼짐", a["y_off"], r["off"]), ("D", a["est"], r["D"])]
            tag = f"상위50 {g} h{h} " + {"top50_spy": "SPY(rw)", "top50_spy_raw": "SPY(원 수익)"}.get(key, key)
            line(tag, pr, nums(tag, pr), f" | n {a['n']}/{r['n']} 켜진 날 {a['on_days']}/{r['n_on']} 시작 {a['onsets']}/{r['ev']}")
    L.append("\n■ macro_overlay.csv (본값/재계산값)")
    for a in rd("macro_overlay.csv"):
        o = ov[a["thermo"], {"MOM10": "HI10"}.get(a["target"], a["target"])]
        tag = f"회피 {a['thermo']} {a['target']}"
        pr = [("실력", a["skill"], o["skill"]), ("비중", a["weight"], o["wbar"]), ("연 규칙", a["ann_rule"], o["cagr"]), ("연 같은비중", a["ann_same"], o["cagr_const"]), ("연 보유", a["ann_hold"], o["cagr_bh"]),
              ("낙폭 규칙", a["mdd_rule"], o["mdd"]), ("낙폭 같은비중", a["mdd_same"], o["mdd_const"]), ("낙폭 보유", a["mdd_hold"], o["mdd_bh"])]
        line(tag, pr, nums(tag, pr), f" | n {a['n']}/{o['n']} 전환 {a['switches']}/{o['sw']}")
        for nm, x, y in (("구간(비중 고정)", "lo", "hi"), ("구간(비중 재추정)", "lo_re", "hi_re")):
            pr = [("하", a["lo95"], o[x]), ("상", a["hi95"], o[y])]
            line("  " + nm, pr, nums(tag + " " + nm, pr))
    G, why, best = gr
    txt = open(os.path.join(OUT, "macro_grade.txt"), encoding="utf-8").read().split("\n")
    L.append("\n■ macro_grade.txt")
    L.append(f"모듈: 본 {txt[0]} / 재계산 {best}")
    if txt[0] != best:
        bad["모듈 등급"] = [best]
    for x in txt[1:]:
        if x.strip():
            g, lab, *w = x.split(" ", 2)
            L.append(f"{g}: 본 {lab} ({' '.join(w).strip()}) / 재계산 {G[g]} ({' · '.join(why[g])})")
            if lab != G[g]:
                bad["등급 " + g] = [G[g]]
    alt = [k for k in bad if "SPY(rw)" in k or "비중 고정" in k]     # 명세가 정하지 않은 두 곳(머리말 ① · ②)의 다른 정의
    rest = [k for k in bad if k not in alt]
    L.append(f"\n■ 본 코드와 같은 정의로도 어긋난 줄: {len(rest)}개" + "".join(f"\n  {k}: {', '.join(bad[k])}" for k in rest))
    L.append(f"■ 명세가 정하지 않은 곳을 다르게 읽어 어긋난 줄: {len(alt)}개 — 상위 50 − SPY 를 윈저화로 {sum('rw' in k for k in alt)} · 회피 구간을 비중 고정으로 {sum('고정' in k for k in alt)}")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    res = compute()
    if os.path.exists(os.path.join(OUT, "macro_cells.csv")):
        text = compare(*res)
        print(text)
        if len(sys.argv) > 1:
            with open(os.path.join(sys.argv[1], "compare_r02.txt"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
    else:
        print("./out 에 macro_cells.csv 가 없어 대조는 건너뜀")
