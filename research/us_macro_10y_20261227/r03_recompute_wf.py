# -*- coding: utf-8 -*-
"""독립 재계산(과제 B): SPEC.md 7 · 8 · 9절. 입력은 SPEC.md 와 research/us_macro_10y.db(읽기 전용)뿐이다.
다른 분석 스크립트·결과표는 보지 않고 썼다.  실행: python r03_recompute_wf.py [appendix]"""
import bisect, math, sqlite3, sys, time, warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view as swv
from scipy.stats import norm, rankdata

ROOT = Path(__file__).resolve().parents[1]
DB, OUT = ROOT / 'us_macro_10y.db', ROOT / 'out_macro_10y'
NAN = np.nan
SECT = 'XLK XLF XLE XLV XLI XLP XLY XLU XLB'.split()
ALARM = [f'A{i:02d}' for i in range(1, 18)]
REB = [f'B{i:02d}' for i in range(1, 6)]
AX = ['VIX/VIX3M', 'VIX', 'rv20', '-cr20', 'dBAA20', '-DD(SPY)', '-(SPY/SMA200-1)']
QS = [0.70, 0.80, 0.85, 0.90, 0.95]
EDGES = np.array([13, 15, 17.5, 20, 22.5, 25, 30, 35, 45.])
APPX = """A01 20060717 5144 564 51|A02 20110104 4018 1073 52|A03 19900102 9314 737 36|A04 19940225 8263 1302 36
A05 20080508 4688 244 30|A06 19910131 9040 891 61|A07 19900102 9314 925 9|A08 19900702 9188 444 6|A09 19910129 9042 833 81
A10 19940126 8284 1543 20|A11 20010525 6434 1185 17|A12 20010822 6373 1020 37|A13 19931111 8336 1893 31|A14 19931210 8316 1605 12
A15 19991007 6846 1205 32|A16 19910327 9002 726 32|A17 20080508 4688 507 16|B01 20060731 5134 885 49|B02 19900129 9295 571 39
B03 19940421 8225 1493 31|B04 20080606 4668 339 28|B05 19990204 7016 265 62"""

# ---------- 기본 도구 ----------
def lag(x, k):
    o = np.full(len(x), NAN); o[k:] = x[:-k] if k else x; return o

def roll(x, n, f):                       # 창 안에 결측이 있으면 결측
    o = np.full(len(x), NAN); o[n - 1:] = f(swv(x, n), axis=1); return o

def ffill(x, lim):
    return pd.Series(x).ffill(limit=lim).to_numpy(copy=True)

def flag(cond, *mats):                   # 재료가 하나라도 결측이면 신호 결측
    o = np.asarray(cond, float).copy()
    for m in mats: o[np.isnan(m)] = NAN
    return o

def expq(x, q):                          # t-1 까지 유효값의 분위, 252개 이상
    xr = np.round(x, 6); o = np.full(len(x), NAN); s = []
    for i, v in enumerate(xr):
        n = len(s)
        if n >= 252:
            h = (n - 1) * q; k = int(h); a = s[k]; b = s[min(k + 1, n - 1)]
            o[i] = a + (b - a) * (h - k)
        if v == v: bisect.insort(s, v)
    return xr, np.round(o, 6)

def onsets(s, gap=20):
    out, last = [], -10**9
    for t in np.flatnonzero(s == 1):
        if t - last > gap: out.append(t)
        last = t
    return np.array(out, int)

# ---------- 자료와 신호 ----------
def build():
    con = sqlite3.connect(f'file:{DB.as_posix()}?mode=ro', uri=True)
    df = pd.read_sql('select source,symbol,date,close,adj_close from price_daily', con); con.close()
    g = {k: v.set_index('date') for k, v in df.groupby(['source', 'symbol'])}
    S = np.array(sorted(g['YAHOO', '^GSPC'].index))
    def get(src, sym, col='close'): return g[src, sym][col].reindex(S).to_numpy(float)
    def first(*ks):
        o = get(*ks[0])
        for k in ks[1:]: o = np.where(np.isnan(o), get(*k), o)
        return o
    e = lambda s: get('YAHOO', s, 'adj_close')
    S = S.astype(object); d = dict(S=S, GSPC=get('YAHOO', '^GSPC'))
    vix = first(('CBOE', 'VIX'), ('FRED', 'VIXCLS'), ('YAHOO', '^VIX'))
    v3 = first(('CBOE', 'VIX3M'), ('FRED', 'VXVCLS'), ('YAHOO', '^VIX3M'))
    v9 = get('CBOE', 'VIX9D')
    tnx, irx, dxy = (ffill(get('YAHOO', s), 3) for s in ('^TNX', '^IRX', 'DX-Y.NYB'))
    baa = lag(ffill(get('FRED', 'BAA10Y'), 5), 2)
    P, iwm, hyg, lqd = e('SPY'), e('IWM'), e('HYG'), e('LQD')
    slope = tnx - irx
    lr = np.full(len(S), NAN); lr[1:] = np.log(P[1:] / P[:-1])
    sd = lambda a, axis: a.std(axis=axis, ddof=1)
    rv = roll(lr, 20, sd) * math.sqrt(252)
    sma50, sma200 = roll(P, 50, np.mean), roll(P, 200, np.mean)
    dd = lambda x: x / roll(x, 252, np.max) - 1
    ddS, ddI = dd(P), dd(iwm)
    cr = (hyg / lag(hyg, 20)) / (lqd / lag(lqd, 20)) - 1
    db = baa - lag(baa, 20)
    def width(n):
        a, ok = np.zeros(len(S)), np.ones(len(S), bool)
        for s in SECT:
            p = e(s); m = roll(p, n, np.mean); a += p > m; ok &= ~np.isnan(m)
        return np.where(ok, a, NAN)
    W200, W20 = width(200), width(20)
    ts = vix / v3; r9 = v9 / vix
    sg = {}
    sg['A01'] = flag(ts >= 1, ts); sg['A02'] = flag(r9 >= 1, r9); sg['A03'] = flag(vix >= 30, vix)
    def qs(x, q, hi=True):
        a, b = expq(x, q); return flag(a >= b if hi else a <= b, a, b)
    sg['A04'] = qs(rv, .9); sg['A05'] = qs(cr, .1, False); sg['A06'] = qs(db, .9)
    neg = flag(slope < 0, slope)
    sg['A07'] = neg
    c126 = lag(roll(neg, 126, np.sum), 1); sg['A08'] = flag((slope >= 0) & (c126 >= 21), slope, c126)
    sg['A09'] = qs(tnx - lag(tnx, 20), .9)
    sg['A10'] = flag(ddS <= -.10, ddS); sg['A11'] = flag(ddI <= -.15, ddI)
    sg['A12'] = qs((iwm / lag(iwm, 60)) / (P / lag(P, 60)) - 1, .1, False)
    sg['A13'] = flag(P < sma200, sma200); l = lag(sma200, 20); sg['A14'] = flag(sma200 < l, sma200, l)
    sg['A15'] = flag(W200 <= 3, W200); sg['A16'] = qs(dxy / lag(dxy, 60) - 1, .9)
    five = [sg[k] for k in ('A01', 'A04', 'A05', 'A13', 'A15')]; sg['A17'] = flag(sum(five) >= 3, *five)
    m = lag(roll(ts, 10, np.max), 1); sg['B01'] = flag((ts < 1) & (m >= 1), ts, m)
    m = roll(vix, 20, np.max); sg['B02'] = flag((m >= 30) & (vix <= .75 * m), m)
    m = roll(ddS, 60, np.min); sg['B03'] = flag((m <= -.10) & (P > sma50), m, sma50)
    m = lag(roll(sg['A05'], 20, np.max), 1); sg['B04'] = flag((cr > 0) & (m == 1), cr, m)
    m = lag(roll(W20, 10, np.min), 1); sg['B05'] = flag((W20 == 9) & (m <= 1), W20, m)
    n = len(S); R20, M20, M60 = (np.full(n, NAN) for _ in range(3))
    R20[:n - 21] = P[21:] / P[1:n - 20] - 1
    for h, M in ((20, M20), (60, M60)):
        M[:n - 1 - h] = swv(P[2:], h).min(1) / P[1:n - h] - 1    # 창 안 결측이면 min 이 nan
    d.update(P=P, lr=lr, irx=irx, vix=vix, rv=rv, sg=sg, R20=R20, M60=M60,
             T20=np.where(np.isnan(M20), NAN, (M20 <= -.05) * 1.0),
             X={k: np.round(v, 6) for k, v in zip(AX, (ts, vix, rv, -cr, db, -ddS, -(P / sma200 - 1)))},
             F=np.column_stack([np.log(vix), np.log(rv), ts, cr, db, slope, ddS, P / sma200 - 1, W200]))
    return d

def appendix(d):
    bad = []
    for it in APPX.replace('\n', '|').split('|'):
        k, f, n, on, o = it.split(); s = d['sg'][k]; v = np.flatnonzero(~np.isnan(s))
        got = (d['S'][v[0]], len(v), int(np.nansum(s)), len(onsets(s)))
        if got != (f, int(n), int(on), int(o)) or d['S'][v[-1]] != '20261224': bad.append((k, (f, n, on, o), got))
    return bad

# ---------- 부트스트랩 ----------
def boot_sums(Z, B, L=126, seed=0, chunk=4000):
    """Z(n,K) 열별 합을 원형 블록 재표본마다 구한다(누적합)."""
    n, K = Z.shape; nb = -(-n // L); tail = n - (nb - 1) * L
    C = np.vstack([np.zeros((1, K)), np.cumsum(np.vstack([Z, Z[:L]]), 0)]); i = np.arange(n)
    full, last = C[i + L] - C[i], C[i + tail] - C[i]
    rng = np.random.default_rng(seed); out = np.empty((B, K))
    for a in range(0, B, chunk):
        b = min(B, a + chunk); st = rng.integers(0, n, (b - a, nb))
        for k in range(K):
            out[a:b, k] = full[:, k][st[:, :-1]].sum(1) + last[:, k][st[:, -1]]
    return out

def ci(x, a): return np.nanquantile(x, [a / 2, 1 - a / 2])

def dvix_from(A):                        # A(...,40): 칸별 n1, y1, n0, y0
    n1, y1, n0, y0 = (A[..., i * 10:(i + 1) * 10] for i in range(4))
    ok = (n1 > .5) & (n0 > .5)
    with np.errstate(all='ignore'):
        db = np.where(ok, y1 / n1 - y0 / n0, 0.0); w = np.where(ok, n1, 0.0)
        return (db * w).sum(-1) / w.sum(-1)

def dvix_cols(s, y, v):
    b = np.searchsorted(EDGES, v, side='right'); H = np.eye(10)[b]
    return np.hstack([H * (s * 1.)[:, None], H * (s * y)[:, None], H * (1. - s)[:, None], H * ((1 - s) * y)[:, None]])

def diff(s, y):
    return y[s == 1].mean() - y[s == 0].mean() if 0 < s.sum() < len(s) else NAN

def p_daily(t, s, lr):
    w = np.zeros(len(lr)); w[t] = s / s.sum() - (1 - s) / (1 - s).sum()
    c = np.zeros(len(lr)); m = np.zeros(len(lr), bool)
    for i in range(2, 22):
        c[i:] += w[:-i]; m[t + i] = True
    r = lr[m]; c = c[m]; se = math.sqrt((c**2 * (r - r.mean())**2).sum())
    return 2 * (1 - norm.cdf(abs((c * r).sum()) / se))

# ---------- 7절 WF1 ----------
def wf1_signal(d, ax, thr_round=False):
    S, x, R = d['S'], d['X'][ax], d['R20']; yr = np.array([int(s[:4]) for s in S])
    valid = ~np.isnan(x) & ~np.isnan(R); idx = np.arange(len(S))
    sel, fix = np.full(len(S), NAN), np.full(len(S), NAN); rows = []
    for Y in range(yr[0], yr[-1] + 1):
        f = np.flatnonzero(yr == Y)[0]; tr = valid & (idx + 21 < f)
        if tr.sum() < 1008: continue
        th = np.quantile(x[tr], QS)
        if thr_round: th = np.round(th, 6)
        D = [diff((x[tr] >= h) * 1., R[tr]) for h in th]; j = int(np.argmin(D))
        te = (yr == Y) & ~np.isnan(x)
        sel[te] = x[te] >= th[j]; fix[te] = x[te] >= th[QS.index(.9)]
        rows.append(dict(axis=ax, year=Y, train_n=int(tr.sum()), chosen_q=QS[j], chosen_thr=th[j], thr_q90=th[3],
                         **{f'trainD_q{int(q*100)}_pct': 100 * v for q, v in zip(QS, D)},
                         on_days_chosen=int(np.nansum(sel[te])), on_days_q90=int(np.nansum(fix[te])), valid_days=int(te.sum())))
    return sel, fix, rows

def measure(job):
    ax, mode, s, d, seed = job; B = 100_000
    t = np.flatnonzero(~np.isnan(s) & ~np.isnan(d['R20'])); s1 = s[t]; R, T, v = d['R20'][t], d['T20'][t], d['vix'][t]
    n = len(t); on = onsets(s); on_s = np.intersect1d(on, t); r = dict(axis=ax, mode=mode, first_year=int(d['S'][t[0]][:4]), n=n,
        n_on=int(s1.sum()), onsets=len(on_s), onsets_gap126=len(np.intersect1d(onsets(s, 126), t)))
    bs = boot_sums(np.column_stack([s1, s1 * R, (1 - s1) * R, s1 * T, (1 - s1) * T]), B, seed=seed)
    n1 = bs[:, 0]; n1 = np.where((n1 < .5) | (n1 > n - .5), NAN, n1); n0 = n - n1
    Z = dvix_cols(s1, T, v); bv = np.concatenate([dvix_from(boot_sums(Z, 20_000, seed=seed + 1 + i)) for i in range(5)])
    pv = 2 * norm.cdf(math.log(.95) / (.8 * v / 100 * math.sqrt(20 / 252)))
    bins = np.searchsorted(EDGES, v, side='right'); okb = [b for b in range(10) if 0 < s1[bins == b].sum() < (bins == b).sum()]
    def loo(fn, worst):
        ev = np.searchsorted(on, t, side='right') - 1; o = []
        for e in np.unique(ev[s1 == 1]):
            k = ~((s1 == 1) & (ev == e)); o.append(fn(k))
        return worst(o)
    h = np.arange(n) < n // 2; a14 = .05 / 14
    def put(nm, D, b, k):
        for a, l in ((.05, '95'), (a14, 'bonf14')):
            lo, hi = ci(b, a); r[f'{nm}_ci{l}_lo'], r[f'{nm}_ci{l}_hi'] = lo * k, hi * k
        r[nm + '_se'] = np.nanstd(b) * k
    r['D_R20_pct'] = 100 * diff(s1, R); put('D_R20_pct', 0, bs[:, 1] / n1 - bs[:, 2] / n0, 100); r['p_d'] = p_daily(t, s1, d['lr'])
    r['D_R20_half1_pct'], r['D_R20_half2_pct'] = 100 * diff(s1[h], R[h]), 100 * diff(s1[~h], R[~h])
    r['D_R20_worst_drop1event_pct'] = 100 * loo(lambda k: diff(s1[k], R[k]), np.nanmax)
    r['D_T20_pp'] = 100 * diff(s1, T); put('D_T20_pp', 0, bs[:, 3] / n1 - bs[:, 4] / n0, 100)
    r['Dvix_T20_pp'] = 100 * dvix_from(Z.sum(0)); put('Dvix_T20_pp', 0, bv, 100)
    r['Dvix_half1_pp'], r['Dvix_half2_pp'] = 100 * dvix_from(Z[h].sum(0)), 100 * dvix_from(Z[~h].sum(0))
    r['Dvix_worst_drop1event_pp'] = 100 * loo(lambda k: dvix_from(Z[k].sum(0)), np.nanmin)
    r['Dvix_leftover_bias_pp'] = 100 * dvix_from(dvix_cols(s1, pv, v).sum(0))
    r['vix_overlap_pct'] = 100 * np.isin(bins[s1 == 1], okb).mean()
    r['discard_pct'] = 100 * np.isnan(n1).mean()
    return r

# ---------- 7절 WF2 ----------
def auc_counts(p, y, W):                 # W(B,n) 재표본 횟수, 동점은 절반
    u, inv = np.unique(p, return_inverse=True); o = np.argsort(inv, kind='stable'); st = np.flatnonzero(np.r_[True, np.diff(inv[o]) > 0])
    pos = np.add.reduceat(W[:, o] * y[o], st, axis=1); neg = np.add.reduceat(W[:, o] * (1 - y[o]), st, axis=1)
    cn = np.cumsum(neg, 1) - neg
    with np.errstate(all='ignore'): return (pos * (cn + neg / 2)).sum(1) / (pos.sum(1) * neg.sum(1))

def wf2(d):
    from sklearn.linear_model import LogisticRegression
    F, T, S = d['F'], d['T20'], d['S']; yr = np.array([int(s[:4]) for s in S]); idx = np.arange(len(S))
    ok = ~np.isnan(F).any(1) & ~np.isnan(T); pr = {m: np.full(len(S), NAN) for m in ('M0', 'M1', 'M2', 'M3')}
    for Y in range(2012, 2027):
        tr = ok & (idx + 21 < np.flatnonzero(yr == Y)[0]); te = ok & (yr == Y); pr['M0'][te] = T[tr].mean()
        for m, k in (('M1', 1), ('M2', 2), ('M3', 9)):
            mu, sd = F[tr, :k].mean(0), F[tr, :k].std(0)
            c = LogisticRegression(C=1.0, solver='lbfgs', tol=1e-8, max_iter=10000).fit((F[tr, :k] - mu) / sd, T[tr].astype(int))
            pr[m][te] = c.predict_proba((F[te, :k] - mu) / sd)[:, 1]
    t = np.flatnonzero(~np.isnan(pr['M0'])); y = T[t]; n = len(t); Q = {m: pr[m][t] for m in pr}
    one = np.ones((1, n)); auc = {m: auc_counts(Q[m], y, one)[0] for m in Q}; e2 = {m: (Q[m] - y)**2 for m in Q}
    bss = {m: 1 - e2[m].mean() / e2['M0'].mean() for m in Q}
    B, L = 5000, 126; nb = -(-n // L); rng = np.random.default_rng(72); A = {m: [] for m in Q}; K = {m: [] for m in Q}
    for a in range(0, B, 500):
        i = ((rng.integers(0, n, (500, nb))[:, :, None] + np.arange(L)) % n).reshape(500, -1)[:, :n]
        W = np.bincount((i + n * np.arange(500)[:, None]).ravel(), minlength=500 * n).reshape(500, n).astype(float)
        for m in Q: A[m].append(auc_counts(Q[m], y, W)); K[m].append(1 - (W @ e2[m]) / (W @ e2['M0']))
    A, K = ({m: np.concatenate(v) for m, v in q.items()} for q in (A, K)); rows = []; ya = {}
    for m in Q:
        ya[m] = {Y: auc_counts(Q[m][yr[t] == Y], y[yr[t] == Y], np.ones((1, (yr[t] == Y).sum())))[0] for Y in range(2012, 2027)}
    def row(name, a, b, ba, bb, w):
        r = dict(item=name, n=n, crash_days=int(y.sum()), auc=a, brier_skill=b, mean_within_year_auc=w)
        for nm, z in (('auc', ba), ('brier_skill', bb)):
            for al, l in ((.05, '95'), (.05 / 4, 'bonf4')): r[f'{nm}_ci{l}_lo'], r[f'{nm}_ci{l}_hi'] = ci(z, al)
        rows.append(r)
    for m in ('M1', 'M2', 'M3'): row(m, auc[m], bss[m], A[m], K[m], np.nanmean(list(ya[m].values())))
    for a, b in (('M2', 'M1'), ('M3', 'M2')):
        row(f'{a}-{b}', auc[a] - auc[b], bss[a] - bss[b], A[a] - A[b], K[a] - K[b], np.nanmean([ya[a][Y] - ya[b][Y] for Y in ya[a]]))
    df = pd.DataFrame(rows); df['years_with_auc'] = int(np.sum(~np.isnan(list(ya['M3'].values()))))
    df['first_scored'], df['last_scored'] = S[t[0]], S[t[-1]]; df['M0_auc'] = auc['M0']; df['first_common'] = S[np.flatnonzero(ok)[0]]
    return df

# ---------- 8절 ----------
def overlay(job):
    name, s, u0, d, seed = job; S, P, irx = d['S'], d['P'], d['irx']; u = np.arange(u0, len(S))
    w = 1 - s[u - 2]; miss = int(np.isnan(w).sum()); w = np.where(np.isnan(w), 1.0, w)
    ret, c = P[u] / P[u - 1] - 1, irx[u - 1] / 100 / 252; N = len(u); dw = np.abs(np.diff(w, prepend=w[0])); wb = w.mean(); out = []
    def st(r):
        eq = np.r_[1, np.cumprod(1 + r)]; e = r - c
        return dict(cagr=100 * (eq[-1]**(252 / N) - 1), vol=100 * r.std(ddof=1) * math.sqrt(252), sharpe=e.mean() / e.std(ddof=1) * math.sqrt(252),
                    mdd=100 * (eq / np.maximum.accumulate(eq) - 1).min())
    hold, const = ret, wb * ret + (1 - wb) * c
    for bp in (5, 0):
        det = w * ret + (1 - w) * c - bp / 1e4 * dw
        r = dict(overlay=name, cost_bp=bp, start=S[u0], end=S[-1], days=N, missing_signal_days=miss, exposure=wb, switches=int((dw > 0).sum()))
        for nm, x in (('hold', hold), ('const', const), ('det', det)): r.update({f'{nm}_{k}': v for k, v in st(x).items()})
        eh, ed = hold - c, det - c
        b = boot_sums(np.column_stack([w, ret, c, det, eh, eh**2, ed, ed**2]), 10_000, seed=seed) / N
        dirb = 252 * (b[:, 3] - b[:, 0] * b[:, 1] - (1 - b[:, 0]) * b[:, 2])
        sh = lambda m, q: m / np.sqrt((q - m * m) * N / (N - 1)) * math.sqrt(252)
        with np.errstate(all='ignore'): sb = sh(b[:, 6], b[:, 7]) - sh(b[:, 4], b[:, 5])
        for nm, v, bb in (('direction_pp', 252 * (det - const).mean() * 100, dirb * 100), ('sharpe_diff', r['det_sharpe'] - r['hold_sharpe'], sb)):
            r[nm] = v
            for a, l in ((.05, '95'), (.05 / 24, 'bonf24')): r[f'{nm}_ci{l}_lo'], r[f'{nm}_ci{l}_hi'] = ci(bb, a)
            r[nm + '_label'] = '있음' if r[f'{nm}_cibonf24_lo'] > 0 else '보정 전 후보' if r[f'{nm}_ci95_lo'] > 0 else '없음'
        out.append(r)
    return out

# ---------- 9절 ----------
def cycles(d):
    S, G = d['S'], d['GSPC']; n = len(S); out = []; pk = 0; t = 1
    while t < n:
        if G[t] >= G[pk]: pk = t
        elif G[t] / G[pk] - 1 <= -.10:
            q = t
            while q < n and G[q] < G[pk]: q += 1
            tr = pk + int(np.argmin(G[pk:q])); out.append((pk, tr, q if q < n else None))
            if q == n: break
            pk = t = q
        t += 1
    return out

def sec9(d):
    S, G = d['S'], d['GSPC']; cy = cycles(d); rows, det = [], []
    for i, (p, b, q) in enumerate(cy, 1):
        rows.append(dict(cycle=i, peak=S[p], trough=S[b], recovery=S[q] if q else '미회복', peak_close=G[p], trough_close=G[b],
            drawdown_pct=100 * (G[b] / G[p] - 1), sessions_peak_to_trough=b - p, sessions_trough_to_recovery=q - b if q else None,
            days_peak_to_trough=(pd.Timestamp(S[b]) - pd.Timestamp(S[p])).days,
            days_trough_to_recovery=(pd.Timestamp(S[q]) - pd.Timestamp(S[b])).days if q else None, left_cut='왼쪽 잘림' if p == 0 else ''))
        for k in ALARM + REB:
            s = d['sg'][k]; r = dict(cycle=i, peak=S[p], trough=S[b], detector=k); det.append(r)
            if np.isnan(s[p:b + 1]).any(): r['status'] = ''; continue
            seg = p + 1 + np.flatnonzero(s[p + 1:b + 1] == 1)
            if k in ALARM:
                r['already_on_at_peak'] = int(s[p] == 1)
                if not len(seg): r['status'] = '저점까지 안 켜짐'; continue
                f = seg[0]; r.update(status='켜짐', first_on=S[f], lag_sessions=f - p, dd_at_first_on_pct=100 * (G[f] / G[p] - 1), left_to_trough_pct=100 * (G[b] / G[f] - 1))
            else:
                r['false_onsets_gap20'] = int(((onsets(s) > p) & (onsets(s) <= b)).sum())
                r['false_runs_0to1'] = int(sum(s[x - 1] != 1 for x in seg)); a = b + 1 + np.flatnonzero(s[b + 1:] == 1)
                if not len(a): r['status'] = '저점 뒤 안 켜짐'; continue
                f = a[0]; r.update(status='켜짐', first_on=S[f], lag_sessions=f - b, missed_rebound_pct=100 * (G[f] / G[b] - 1), after_recovery=int(q is not None and f > q))
    dt = pd.DataFrame(det); M = d['M60']; ons = []
    allv = ~np.isnan(M)
    for k in ALARM + REB:
        s = d['sg'][k]; v = ~np.isnan(s) & allv; o = onsets(s); o = o[v[o]]; g = dt[dt.detector == k]; f = g[g.status == '켜짐']
        r = dict(detector=k, onsets=len(o), false_onsets=int((M[o] > -.10).sum()), false_alarm_pct=100 * (M[o] > -.10).mean(),
                 base_rate_pct_same_sample=100 * (M[v] > -.10).mean(), base_rate_pct_all_SPY=100 * (M[allv] > -.10).mean(),
                 off_days_rate_pct=100 * (M[v & (s == 0)] > -.10).mean(), cycles_measurable=int((g.status != '').sum()), cycles_fired=len(f),
                 median_lag_sessions=f.lag_sessions.median())
        if k in ALARM:
            r.update(cycles_already_on=int((g.already_on_at_peak == 1).sum()), median_dd_at_first_on_pct=f.dd_at_first_on_pct.median(), median_left_to_trough_pct=f.left_to_trough_pct.median())
        else: r.update(false_onsets_before_trough=int(g.false_onsets_gap20.sum()), false_runs_before_trough=int(g.false_runs_0to1.sum()), median_missed_rebound_pct=f.missed_rebound_pct.median(), cycles_fired_only_after_recovery=int((f.after_recovery == 1).sum()))
        ons.append(r)
    return pd.DataFrame(rows), dt, pd.DataFrame(ons)

def save(df, nm): df.to_csv(OUT / nm, index=False, encoding='utf-8-sig', float_format='%.6f')

def main():
    sys.stdout.reconfigure(encoding='utf-8'); warnings.filterwarnings('ignore', category=RuntimeWarning); t0 = time.time()
    d = build(); bad = appendix(d); print('부록 A 불일치:', bad or '없음(22개 모두 일치)')
    P = d['P']; f = np.flatnonzero(~np.isnan(P))[0]; print('SPY 첫날', d['S'][f], '뒤 결측', int(np.isnan(P[f:]).sum()))
    if 'appendix' in sys.argv: return
    core = {k: d[k] for k in ('S', 'P', 'lr', 'irx', 'vix', 'R20', 'T20')}; S = d['S']
    jobs, ov, ch = [], [], []; i93 = int(np.searchsorted(S, '19930201'))
    for a, k in enumerate(ALARM): ov.append((k, d['sg'][k], max(int(np.flatnonzero(~np.isnan(d['sg'][k]))[0]) + 2, i93), core, 800 + a))
    for a, ax in enumerate(AX):
        sel, fx, r = wf1_signal(d, ax); ch += r; s2, f2, _ = wf1_signal(d, ax, True)
        print(ax, '문턱을 6자리로 반올림하면 달라지는 날(고른/0.90):', int(np.nansum(sel != s2) - np.isnan(sel).sum()), int(np.nansum(fx != f2) - np.isnan(fx).sum()))
        jobs += [(ax, 'chosen', sel, core, 100 + 20 * a), (ax, 'fixed_q0.90', fx, core, 110 + 20 * a)]
        u1 = int(np.flatnonzero([s[:4] == str(r[0]['year']) for s in S])[0]) + 2; ov.append(('WF1 ' + ax, sel, u1, core, 900 + a))
    with ProcessPoolExecutor(6) as ex:
        w1 = pd.DataFrame(ex.map(measure, jobs)); o = pd.DataFrame([r for q in ex.map(overlay, ov) for r in q])
    save(w1, '51_recompute_wf1.csv'); save(pd.DataFrame(ch), '51b_recompute_wf1_choices.csv'); save(o, '53_recompute_overlay.csv')
    w2 = wf2(d); save(w2, '52_recompute_wf2.csv'); c, dt, on = sec9(d)
    save(c, '54_recompute_cycles.csv'); save(dt, '54b_recompute_cycle_detectors.csv'); save(on, '55_recompute_onsets.csv')
    print('끝', round(time.time() - t0, 1), '초')

if __name__ == '__main__': main()
