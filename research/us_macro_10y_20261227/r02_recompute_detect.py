# -*- coding: utf-8 -*-
"""독립 재계산 A — SPEC.md 1~6절(6-1 · 6-2 제외). SPEC.md 와 us_macro_10y.db(읽기 전용)만 보고 새로 썼다.
출력: research/out_macro_10y/50_recompute_detect.csv (감지기 x 결과 한 줄)
"""
import bisect, math, os, re, sqlite3, sys, time
from multiprocessing import Pool
import numpy as np
import pandas as pd
from scipy.stats import norm

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(os.path.dirname(HERE), "us_macro_10y.db").replace("\\", "/")
OUT = os.path.join(os.path.dirname(HERE), "out_macro_10y", "50_recompute_detect.csv")
SPEC = os.path.join(HERE, "SPEC.md")
BLOCK, NB_MAIN, NB_SUB, SEED = 126, 100_000, 20_000, 20261227
VIX_EDGES = np.array([13, 15, 17.5, 20, 22.5, 25, 30, 35, 45.0])
SECT = "XLK XLF XLE XLV XLI XLP XLY XLU XLB".split()
ALARMS = [f"A{i:02d}" for i in range(1, 18)]
REBS = [f"B{i:02d}" for i in range(1, 6)]
A_R, A_T = 0.05 / 22, 0.05 / 16
COLS = ("id,y,n,on,events,events_H1,events_H2,indep126,longest_on_run,mean_on,mean_off,D,lo,hi,blo,bhi,lo252,hi252,p_d,p_s,"
        "H1,H2,drop1,Dvix,vlo,vhi,vblo,vbhi,overlap,bias_vix,Dvix_H1,Dvix_H2,Dvix_drop1,Dstate,slo,shi,sblo,sbhi,verdict").split(",")


# ---------- 자료 ----------
def load():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    def ser(src, sym, col="close"):
        d = con.execute(f"select date,{col} from price_daily where source=? and symbol=?", (src, sym)).fetchall()
        assert d, (src, sym)
        return pd.Series([r[1] for r in d], index=[str(r[0]).replace("-", "") for r in d], dtype=float).sort_index()
    S = ser("YAHOO", "^GSPC").index
    al = lambda s: s.reindex(S)
    pick = lambda *k: (lambda L: L[0] if len(L) == 1 else (L[0].combine_first(L[1]) if len(L) == 2
                       else L[0].combine_first(L[1]).combine_first(L[2])))([al(ser(*q)) for q in k])
    d = {"S": np.array(S)}
    for e in ["SPY", "IWM", "HYG", "LQD"] + SECT:
        d[e] = al(ser("YAHOO", e, "adj_close")).to_numpy()
    d["VIX"] = pick(("CBOE", "VIX"), ("FRED", "VIXCLS"), ("YAHOO", "^VIX")).to_numpy()
    d["VIX3M"] = pick(("CBOE", "VIX3M"), ("FRED", "VXVCLS"), ("YAHOO", "^VIX3M")).to_numpy()
    d["VIX9D"] = pick(("CBOE", "VIX9D"),).to_numpy()
    for k, sym in (("TNX", "^TNX"), ("IRX", "^IRX"), ("DXY", "DX-Y.NYB")):
        d[k] = al(ser("YAHOO", sym)).ffill(limit=3).to_numpy()
    d["BAA"] = al(ser("FRED", "BAA10Y")).ffill(limit=5).shift(2).to_numpy()
    con.close()
    return d


# ---------- 도구 ----------
def lag(x, k):
    o = np.full(len(x), np.nan); o[k:] = x[:-k]; return o

def roll(x, n, f):
    o = np.full(len(x), np.nan)
    o[n - 1:] = f(np.lib.stride_tricks.sliding_window_view(x, n), axis=1)   # 결측이 있으면 결측
    return o

mean = lambda x, n: roll(x, n, np.mean)
rmax = lambda x, n: roll(x, n, np.max)
rmin = lambda x, n: roll(x, n, np.min)
rsum = lambda x, n: roll(x, n, np.sum)

def expq(x, q):
    """t-1 까지의 유효값 q 분위(linear). x 는 이미 6자리 반올림. 결과도 6자리 반올림."""
    o, buf = np.full(len(x), np.nan), []
    for t, v in enumerate(x):
        m = len(buf)
        if m >= 252:
            p = q * (m - 1); i = int(math.floor(p)); g = p - i
            a = buf[i]; b = buf[min(i + 1, m - 1)]
            o[t] = round(a + (b - a) * g if g < 0.5 else b - (b - a) * (1 - g), 6)
        if v == v:
            bisect.insort(buf, v)
    return o

def flag(cond, *need):
    """재료가 하나라도 결측이면 신호 결측."""
    ok = np.ones(len(cond), bool)
    for z in need:
        ok &= ~np.isnan(z)
    return np.where(ok, cond.astype(float), np.nan)

def hi_q(x, q):
    x = np.round(x, 6); Q = expq(x, q); return flag(x >= Q, x, Q)

def lo_q(x, q):
    x = np.round(x, 6); Q = expq(x, q); return flag(x <= Q, x, Q)


def signals(d):
    np.seterr(invalid="ignore", divide="ignore")
    spy, iwm, vix = d["SPY"], d["IWM"], d["VIX"]
    r = np.full(len(spy), np.nan); r[1:] = np.log(spy[1:] / spy[:-1])
    rv20 = roll(r, 20, lambda w, axis: np.std(w, axis=axis, ddof=1)) * math.sqrt(252)
    dd = lambda x: x / rmax(x, 252) - 1
    def breadth(n):
        sm = [mean(d[e], n) for e in SECT]
        ok = ~np.any([np.isnan(m) for m in sm], axis=0)
        return np.where(ok, np.sum([d[e] > m for e, m in zip(SECT, sm)], axis=0), np.nan)
    W200, W20 = breadth(200), breadth(20)
    cr = (d["HYG"] / lag(d["HYG"], 20)) / (d["LQD"] / lag(d["LQD"], 20)) - 1
    slope = d["TNX"] - d["IRX"]
    r3, r9 = vix / d["VIX3M"], d["VIX9D"] / vix
    dspy, diwm = dd(spy), dd(iwm)
    s50, s200 = mean(spy, 50), mean(spy, 200)
    s = {}
    s["A01"] = flag(r3 >= 1, r3)
    s["A02"] = flag(r9 >= 1, r9)
    s["A03"] = flag(vix >= 30, vix)
    s["A04"] = hi_q(rv20, 0.90)
    s["A05"] = lo_q(cr, 0.10)
    s["A06"] = hi_q(d["BAA"] - lag(d["BAA"], 20), 0.90)
    s["A07"] = flag(slope < 0, slope)
    inv = lag(rsum(s["A07"], 126), 1)
    s["A08"] = flag((slope >= 0) & (inv >= 21), slope, inv)
    s["A09"] = hi_q(d["TNX"] - lag(d["TNX"], 20), 0.90)
    s["A10"] = flag(dspy <= -0.10, dspy)
    s["A11"] = flag(diwm <= -0.15, diwm)
    s["A12"] = lo_q((iwm / lag(iwm, 60)) / (spy / lag(spy, 60)) - 1, 0.10)
    s["A13"] = flag(spy < s200, spy, s200)
    s["A14"] = flag(s200 < lag(s200, 20), s200, lag(s200, 20))
    s["A15"] = flag(W200 <= 3, W200)
    s["A16"] = hi_q(d["DXY"] / lag(d["DXY"], 60) - 1, 0.90)
    five = [s[k] for k in ("A01", "A04", "A05", "A13", "A15")]
    s["A17"] = flag(np.nansum(five, axis=0) >= 3, *five)
    m10 = lag(rmax(r3, 10), 1)
    s["B01"] = flag((r3 < 1) & (m10 >= 1), r3, m10)
    v20 = rmax(vix, 20)
    s["B02"] = flag((v20 >= 30) & (vix <= 0.75 * v20), v20, vix)
    d60 = rmin(dspy, 60)
    s["B03"] = flag((d60 <= -0.10) & (spy > s50), d60, spy, s50)
    a20 = lag(rmax(s["A05"], 20), 1)
    s["B04"] = flag((cr > 0) & (a20 == 1), cr, a20)
    w10 = lag(rmin(W20, 10), 1)
    s["B05"] = flag((W20 == 9) & (w10 <= 1), W20, w10)
    ctl = {"B01": r3 >= 1, "B02": (v20 >= 30) & (vix > 0.75 * v20), "B03": (d60 <= -0.10) & (spy <= s50),
           "B04": (a20 == 1) & (cr <= 0), "B05": (w10 <= 1) & (W20 < 9)}
    return s, ctl, r


def outcomes(d, r):
    P, N = d["SPY"], len(d["SPY"])
    o = {}
    def fwd(h):
        R = np.full(N, np.nan); M = np.full(N, np.nan)
        T = N - 1 - h
        R[:T] = P[1 + h:] / P[1:T + 1] - 1
        w = np.lib.stride_tricks.sliding_window_view(P, h)       # w[i] = P[i..i+h-1]
        M[:T] = w[2:2 + T].min(axis=1) / P[1:T + 1] - 1
        return R, M
    R20, M20 = fwd(20); R60, _ = fwd(60)
    o["R20"], o["R60"] = R20, R60
    o["T20"] = np.where(np.isnan(M20), np.nan, (M20 <= -0.05).astype(float))
    V = np.full(N, np.nan); T = N - 21
    V[:T] = np.std(np.lib.stride_tricks.sliding_window_view(r, 20)[2:2 + T], axis=1, ddof=1) * math.sqrt(252)
    o["V20"] = V
    return o


def onsets(s, gap):
    on = (s == 1); c = np.concatenate([[0], np.cumsum(on)])
    i = np.arange(len(s)); lo = np.maximum(0, i - gap)
    return np.flatnonzero(on & (c[i] - c[lo] == 0))

def longest(s):
    m = k = 0
    for v in (s == 1):
        k = k + 1 if v else 0; m = max(m, k)
    return m


# ---------- 통계 ----------
def Dstat(y, s):
    n1 = s.sum(); n0 = len(s) - n1
    return np.nan if n1 == 0 or n0 == 0 else y[s].mean() - y[~s].mean()

def Dbins(y, s, b):
    a = w = 0.0
    for k in range(10):
        i, j = (b == k) & s, (b == k) & ~s
        if i.any() and j.any():
            a += i.sum() * (y[i].mean() - y[j].mean()); w += i.sum()
    return (a / w if w else np.nan), (w / s.sum() if s.any() else np.nan)

def block_sums(X, L):
    n = len(X); reps = 1 + int(math.ceil(L / n))
    c = np.vstack([np.zeros((1, X.shape[1])), np.cumsum(np.tile(X, (reps, 1)), axis=0)])
    return c[L:L + n] - c[:n]

def boot(X, L, B, rng, fn):
    """X: 행별 합산 재료. 원형 블록 L, ceil(n/L)개, 앞 n 개만 → 마지막 블록은 잘린 길이."""
    n = len(X); nb = -(-n // L); last = n - L * (nb - 1)
    full, tail = block_sums(X, L), block_sums(X, last)
    out = []
    for a in range(0, B, 2000):
        m = min(2000, B - a)
        st = rng.integers(0, n, size=(m, nb))
        tot = tail[st[:, -1]].copy()
        for k in range(nb - 1):
            tot += full[st[:, k]]
        out.append(fn(tot))
    v = np.concatenate(out); ok = np.isfinite(v)
    return v[ok], 1 - ok.mean()

def fD(t):                       # 열: n1, n0, sum1, sum0
    n1, n0 = np.rint(t[:, 0]), np.rint(t[:, 1])
    return np.where((n1 > 0) & (n0 > 0), t[:, 2] / np.where(n1 > 0, n1, 1) - t[:, 3] / np.where(n0 > 0, n0, 1), np.nan)

def fDv(t):
    n1, n0, a, b = np.rint(t[:, :10]), np.rint(t[:, 10:20]), t[:, 20:30], t[:, 30:40]
    ok = (n1 > 0) & (n0 > 0)
    d = np.where(ok, a / np.where(ok, n1, 1) - b / np.where(ok, n0, 1), 0) * n1
    w = (n1 * ok).sum(1)
    return np.where(w > 0, d.sum(1) / np.where(w > 0, w, 1), np.nan)

def matD(y, s, use=None):
    a = s.astype(float); b = (~s).astype(float)
    if use is not None:
        a = a * use; b = b * use
    return np.column_stack([a, b, a * y, b * y])

def matV(y, s, b):
    H = (b[:, None] == np.arange(10)).astype(float); a = s[:, None] * H; c = (~s)[:, None] * H
    return np.hstack([a, c, a * y[:, None], c * y[:, None]])

def pct(v, a):
    return tuple(np.quantile(v, [a / 2, 1 - a / 2])) if len(v) else (np.nan, np.nan)

def p_daily(tidx, s, r):
    N = len(r); w = np.zeros(N + 25); smp = np.zeros(N + 25)
    n1 = s.sum(); n0 = len(s) - n1
    w[tidx] = np.where(s, 1 / n1, -1 / n0); smp[tidx] = 1
    c = np.zeros(N); can = np.zeros(N)
    for i in range(2, 22):
        c[i:] += w[:N - i]; can[i:] += smp[:N - i]
    j = can > 0; cj, rj = c[j], r[j]
    assert not np.isnan(rj).any()
    z = (cj * rj).sum() / math.sqrt((cj ** 2 * (rj - rj.mean()) ** 2).sum())
    return 2 * (1 - norm.cdf(abs(z))), z

def p_shift(y, s, D):
    n = len(y); n1 = s.sum(); n0 = n - n1
    sx = s.astype(float)
    cc = np.fft.irfft(np.fft.rfft(y) * np.conj(np.fft.rfft(sx)), n)   # cc[k] = Σ y[t] s[t-k]
    Dk = cc / n1 - (y.sum() - cc) / n0
    assert abs(Dk[0] - D) < 1e-9
    Dk = Dk[126:n - 126 + 1]; m = Dk.mean()
    return (1 + (np.abs(Dk - m) >= abs(D - m) - 1e-12).sum()) / (1 + len(Dk))


G = {}
def init():
    d = load(); s, ctl, r = signals(d)
    G.update(d=d, s=s, ctl=ctl, r=r, o=outcomes(d, r))

def job(a):
    det, yn = a
    d, r = G["d"], G["r"]; sig, Y = G["s"][det], G["o"][yn]
    S = d["S"]; main = yn in ("R20", "T20"); B = NB_MAIN if main else NB_SUB
    alarm = det[0] == "A"
    rng = np.random.default_rng([SEED, (ALARMS + REBS).index(det), ("R20", "T20", "R60", "V20").index(yn)])
    t = np.flatnonzero(~np.isnan(sig) & ~np.isnan(Y) & (S >= "19930128"))
    s, y = sig[t] == 1, Y[t]; n = len(t); h = n // 2
    row = dict.fromkeys(COLS, np.nan); note = []
    insmp = np.zeros(len(S), bool); insmp[t] = True
    ons = onsets(sig, 20); ev = ons[insmp[ons]]; o126 = onsets(sig, 126)
    row.update(id=det, y=yn, n=n, on=int(s.sum()), events=len(ev), events_H1=int((ev < t[h]).sum()), events_H2=int((ev >= t[h]).sum()),
               indep126=int(insmp[o126].sum()), longest_on_run=longest(sig), mean_on=y[s].mean(), mean_off=y[~s].mean(), verdict="")
    D = Dstat(y, s); row["D"] = D
    alpha = A_R if yn == "R20" else A_T
    v, bad = boot(matD(y, s), BLOCK, B, rng, fD)
    row["lo"], row["hi"] = pct(v, .05)
    if bad: note.append(f"버린 재표본 D {bad:.4%}")
    if not main:
        return row, note
    row["blo"], row["bhi"] = pct(v, alpha); note.append(f"SE={v.std(ddof=1):.5f}")
    v252, bad = boot(matD(y, s), 252, B, rng, fD)
    row["lo252"], row["hi252"] = pct(v252, .05); b252 = pct(v252, alpha)
    row["H1"], row["H2"] = Dstat(y[:h], s[:h]), Dstat(y[h:], s[h:])
    row["p_s"] = p_shift(y, s, D)
    # 한 사건 빼기: 시작이 표본 안인 사건만
    evid = np.searchsorted(ons, t, side="right") - 1
    loo, loov = [], []
    b = np.searchsorted(VIX_EDGES, d["VIX"][t], side="right")
    assert not np.isnan(d["VIX"][t]).any()
    orphan = int((s & ~insmp[ons[np.maximum(evid, 0)]]).sum())
    if orphan: note.append(f"시작이 표본 밖인 켜진 날 {orphan}")
    for e in np.flatnonzero(insmp[ons]):
        k = ~(s & (evid == e))
        loo.append(Dstat(y[k], s[k]))
        if yn == "T20": loov.append(Dbins(y[k], s[k], b[k])[0])
    loo = np.array(loo)
    want = -1 if (yn == "R20" and alarm) else 1
    row["drop1"] = (loo * want).min() * want
    few = row["events"] < 10 or min(row["events_H1"], row["events_H2"]) < 4
    longrun = row["longest_on_run"] > 126
    if yn == "R20":
        row["p_d"], z = p_daily(t, s, r)
        sD = None
        if not alarm:
            c = G["ctl"][det][t]; assert not (c & s).any()
            u = s | c
            row["Dstate"] = Dstat(y[u], s[u])
            vs, bad = boot(matD(y[u], s[u]), BLOCK, B, rng, fD)
            row["slo"], row["shi"] = pct(vs, .05); row["sblo"], row["sbhi"] = pct(vs, alpha)
            vf, _ = boot(matD(y, s, u.astype(float)), BLOCK, B, rng, fD)
            q = pct(vf, .05); note.append(f"Dstate 대조 {int(c.sum())}일, 날짜축 유지 블록이면 95% [{q[0]:+.4f},{q[1]:+.4f}] 버림 {bad:.2%}")
        def ok(sg, a95, needstate=True):
            out = lambda p: min(sg * p[0], sg * p[1]) > 0
            ci = (row["lo"], row["hi"]) if a95 else (row["blo"], row["bhi"])
            c2 = (row["lo252"], row["hi252"]) if a95 else b252
            cs = (row["slo"], row["shi"]) if a95 else (row["sblo"], row["sbhi"])
            L = {"CI": out(ci), "p_d": row["p_d"] < (.05 if a95 else alpha) and sg * z > 0,
                 "앞뒤": sg * row["H1"] > 0 and sg * row["H2"] > 0, "빼기": (sg * loo).min() > 0}
            if longrun: L["252"] = out(c2)
            if not alarm and needstate: L["D_state"] = out(cs)
            return all(L.values()), [k for k, g in L.items() if not g]
        if ok(want, False)[0] and row["indep126"] >= 10: vd = "통과"
        elif ok(want, True)[0]: vd = "후보"
        elif ok(-want, True)[0]: vd = "역방향"
        elif not alarm and ok(want, True, False)[0]: vd = "스트레스 뒤 프리미엄"
        else: vd = "근거 없음"
        note.append("후보 미충족: " + ",".join(ok(want, True)[1]) + f" | 규칙만 적용={vd}")
        if not few and vd == "후보": note.append("통과 미충족: " + ",".join(ok(want, False)[1]) + f" 독립 {row['indep126']}")
    else:
        row["Dvix"], row["overlap"] = Dbins(y, s, b)
        pv = 2 * norm.cdf(math.log(.95) / (.8 * d["VIX"][t] / 100 * math.sqrt(20 / 252)))
        row["bias_vix"] = Dbins(pv, s, b)[0]
        row["Dvix_H1"], row["Dvix_H2"] = Dbins(y[:h], s[:h], b[:h])[0], Dbins(y[h:], s[h:], b[h:])[0]
        row["Dvix_drop1"] = np.min(loov) if np.isfinite(loov).any() else np.nan
        if np.isfinite(row["Dvix"]):
            vv, bad = boot(matV(y, s, b), BLOCK, B, rng, fDv)
            row["vlo"], row["vhi"] = pct(vv, .05); row["vblo"], row["vbhi"] = pct(vv, alpha)
            if bad: note.append(f"버린 재표본 Dvix {bad:.4%}")
        bar = max(0, row["bias_vix"]) if np.isfinite(row["bias_vix"]) else np.nan
        side = row["Dvix_H1"] > 0 and row["Dvix_H2"] > 0 and row["Dvix_drop1"] > 0 and row["overlap"] >= .8 and det != "A03"
        if side and row["vblo"] > bar: vd = "VIX 너머 통과"
        elif side and row["vlo"] > bar: vd = "VIX 너머 후보"
        elif row["lo"] > 0: vd = "VIX 재포장"
        else: vd = "근거 없음"
        note.append(f"규칙만 적용={vd}")
    row["verdict"] = "사례 부족" if few else vd
    return row, note


def appendix(d, s):
    txt = open(SPEC, encoding="utf-8").read()
    bad = 0
    for m in re.finditer(r"^([AB]\d\d)\s+(\d{8})\s+(\d{8})\s+(\d+)\s+(\d+)\s+([\d.]+)\s+(\d+)\s+([\d.]+)\s*$", txt, re.M):
        x = s[m[1]]; v = np.flatnonzero(~np.isnan(x)); on = int((x == 1).sum())
        me = (d["S"][v[0]], d["S"][v[-1]], str(len(v)), str(on), f"{100 * on / len(v):.1f}", str(len(onsets(x, 20))), f"{x[v[-1]]:.1f}")
        if me != m.groups()[1:]:
            bad += 1; print("부록 A 불일치", m[1], "스펙", m.groups()[1:], "재계산", me)
    print(f"부록 A: 22개 중 불일치 {bad}개 (첫날·끝날·n·켜짐·%·시작수·현재값)")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.time(); init()
    d = G["d"]
    print("세션", len(d["S"]), d["S"][0], d["S"][-1], "VIX 결측", int(np.isnan(d["VIX"]).sum()))
    appendix(d, G["s"])
    jobs = [(a, y) for y in ("T20", "R20") for a in ALARMS + REBS if y == "R20" or a in ALARMS]
    jobs += [(a, y) for y in ("R60", "V20") for a in ALARMS + REBS]
    with Pool(6, initializer=init) as p:
        res = p.map(job, jobs, chunksize=1)
    order = {y: i for i, y in enumerate(("R20", "T20", "R60", "V20"))}
    res.sort(key=lambda q: (order[q[0]["y"]], q[0]["id"]))
    pd.DataFrame([q[0] for q in res])[COLS].to_csv(OUT, index=False, encoding="utf-8", float_format="%.8g")
    for q, nt in res:
        if q["y"] in ("R20", "T20"): print(q["id"], q["y"], q["verdict"], "|", "; ".join(nt))
    print(f"{time.time() - t0:.0f}초")


if __name__ == "__main__":
    main()
