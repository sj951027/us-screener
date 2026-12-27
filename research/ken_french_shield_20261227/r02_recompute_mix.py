# -*- coding: utf-8 -*-
"""독립 재계산(B 섞기 · §4 회귀). SPEC.md 와 DB/CSV 만 보고 작성. 수익은 전부 소수."""
import csv, itertools, os, sqlite3, time
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.dirname(HERE)
OUT = os.path.join(HERE, 'out')
SEED, NB, NP, L = 20261227, 50000, 10000, 24
QB = 100 * 0.05 / 18
T0 = time.time()


def load(db, table, vcol, file, block):
    con = sqlite3.connect('file:' + os.path.join(RES, db).replace('\\', '/') + '?mode=ro', uri=True)
    d = pd.read_sql(f'select date,col,{vcol} v from {table} where file=? and block=?', con, params=(file, block))
    con.close()
    return d.pivot(index='date', columns='col', values='v').sort_index()


S = lambda f, b: load('ken_french_shield.db', 'ret', 'v', f, b)
ff3 = S('F-F_Research_Data_Factors', 'main') / 100
ff5 = S('F-F_Research_Data_5_Factors_2x3', 'main') / 100
P1 = '10_Portfolios_Prior_12_2'
Mm = lambda b: load('ken_french_mom.db', 'daily', 'ret', P1, b)
mom = Mm('Value Weight Returns -- Monthly') / 100
nf, sz = Mm('Number of Firms in Portfolios'), Mm('Average Firm Size')
AV = 'Average Value Weight Returns -- Monthly'
be = S('Portfolios_Formed_on_BE-ME', 'Value Weight Returns -- Monthly') / 100
op = S('Portfolios_Formed_on_OP', AV) / 100
inv = S('Portfolios_Formed_on_INV', AV) / 100
me = S('Portfolios_Formed_on_ME', AV) / 100
var = S('Portfolios_Formed_on_VAR', 'Value Weighted Returns -- Monthly') / 100

D = pd.DataFrame(index=ff3.index)
D['x'], D['RF'] = ff3['Mkt-RF'], ff3['RF']
D['Mkt'] = D.x + D.RF
D['Hi'], D['WML'] = mom['Hi PRIOR'], mom['Hi PRIOR'] - mom['Lo PRIOR']
cap = nf * sz
wh = cap['Hi PRIOR'] / cap.sum(axis=1)
D['Mx'] = (D.Mkt - wh * D.Hi) / (1 - wh)
D['HM'] = (D.Hi - D.Mkt).round(6)
D['LO_VAL'], D['LO_PROF'], D['LO_INV'] = be['Hi 20'], op['Hi 20'], inv['Lo 20']
D['LO_SIZE'], D['LO_LVOL'] = me['Lo 20'], var['Lo 20']
D['LS_VAL'], D['LS_PROF'], D['LS_INV'], D['LS_SIZE'] = ff5.HML, ff5.RMW, ff5.CMA, ff5.SMB
D['LS_LVOL'] = var['Lo 20'] - var['Hi 20']
D['HML3'], D['SMB3'] = ff3.HML, ff3.SMB
lg = np.log1p(D.Mkt)
D['B'] = (lg.rolling(24).sum().shift(1) < 0).astype(float).where(lg.rolling(24).sum().shift(1).notna())
main = D.loc['196307':'202610']
assert len(main) == 760 and main.drop(columns=['B']).notna().all().all()
thr = round(float(np.quantile(main.HM.values, 0.10)), 6)
KALL = (main.HM.values <= thr) & (main.B.values == 0)

SLE = ['MOM', 'VAL', 'PROF', 'INV', 'SIZE', 'LVOL']
TT = np.array([.75, .06, .06, .06, .06, .50])
FOUR = [0, 1, 2, 5]
RULES = [f'R{i}' for i in range(1, 10)]


def dyn_weights(R, kind, win=60, lag=0):
    """R: T x 4. h 의 비중은 h-win-lag … h-1-lag 로."""
    T = len(R); W = np.full((T, 4), np.nan)
    subs = [list(s) for k in range(1, 5) for s in itertools.combinations(range(4), k)]
    for h in range(win + lag, T):
        X = R[h - win - lag:h - lag]
        if kind == 'iv':
            v = 1 / X.std(axis=0, ddof=1); W[h] = v / v.sum(); continue
        C = np.cov(X, rowvar=False, ddof=1); best = None
        for s in subs:
            y = np.linalg.solve(C[np.ix_(s, s)], np.ones(len(s))); y = y / y.sum()
            if (y >= -1e-12).all():
                w = np.zeros(4); w[s] = y; vv = w @ C @ w
                if best is None or vv < best[0]: best = (vv, w)
        w = np.where(best[1] < 0, 0, best[1]); W[h] = w / w.sum()
    return W


def targets(rule, R, lag=0):
    """T x 6 목표 비중(첫 유효 달 전은 nan)."""
    T = len(R); W = np.zeros((T, 6))
    k = int(rule[1])
    if k <= 5: W[:, 0] = .5; W[:, k] = .5
    elif k == 6: W[:, 0] = .5; W[:, [1, 2, 5]] = 1 / 6
    elif k == 7: W[:, FOUR] = .25
    else:
        w = dyn_weights(R[:, FOUR], 'iv' if k == 8 else 'mv', lag=lag)
        W[:, FOUR] = w; W[np.isnan(w).any(axis=1)] = np.nan
    return W


def run(R, W, Lv, months, freq, c, tv=None):
    """순수익, 실제 비중, 총수익(비용 전). R,W: n x k (첫 유효 달부터)."""
    n = len(R); H = np.zeros_like(R); net = np.zeros(n); G = np.zeros(n); wm = None
    reb = {'M': range(1, 13), 'Q': (1, 4, 7, 10), 'Y': (1,)}[freq]
    for h in range(n):
        cost = 0.0
        if h == 0: w = W[0].copy()
        elif months[h] in reb:
            w = W[h].copy(); cost = c * float(np.sum(Lv * np.abs(w - wm)))
        else: w = wm
        if tv is not None: cost += 0.0025 * float(np.sum(w * Lv * tv))
        G[h] = w @ R[h]; net[h] = G[h] - cost; H[h] = w
        wm = w * (1 + R[h]) / (1 + G[h])
    return net, H, G


class Case:
    """한 판 × 규칙 × 주기 × 비용. 모든 배열은 첫 유효 달부터."""
    def __init__(s, df, panel, rule, freq='M', c=0.0025, tcost=False, lag=0, cols=None):
        cols = cols or [('Hi' if panel == 'LO' else 'WML')] + [f'{panel}_{z}' for z in SLE[1:]]
        R = np.column_stack([df[z].values if z else np.zeros(len(df)) for z in cols])
        W = targets(rule, R, lag); i0 = int(np.argmax(~np.isnan(W[:, 0])))
        R, W = R[i0:], W[i0:]; d = df.iloc[i0:]
        mo = [int(z[4:]) for z in d.index]
        l1 = 1.0 if panel == 'LO' else 2.0
        s.net, H, G = run(R, W, np.full(6, l1), mo, freq, c, TT if tcost else None)
        s.H = H; s.idx = d.index.values; s.panel = panel
        rest = d.Mkt.values if panel == 'LO' else np.zeros(len(d))
        s.c1, _, _ = run(np.column_stack([R[:, 0], rest]), np.column_stack([W[:, 0], 1 - W[:, 0]]),
                         np.array([l1, 1.0 if panel == 'LO' else 0.0]), mo, freq, c,
                         np.array([.75, 0.]) if tcost else None)
        s.c0 = R[:, 0] - (0.0025 * l1 * .75 if tcost else 0)
        s.rf = d.RF.values if panel == 'LO' else np.zeros(len(d))
        s.mkt, s.x, s.wM = d.Mkt.values, d.x.values, H[:, 0]
        defr = (H[:, 1:] * R[:, 1:]).sum(axis=1)
        assert (s.wM < 1).all()
        s.q = defr / (1 - s.wM) - s.rf
        s.a, s.b = s.wM * (R[:, 0] - s.rf), (1 - s.wM) * s.x       # C2 초과 = a + beta*b
        s.cush = (1 - s.wM) * (s.q + (s.rf - d.Mx.values if panel == 'LO' else 0))
        s.K = ((d.HM.values <= thr) & (d.B.values == 0)).astype(float)

    def cut(s, period):
        i = s.idx
        return {'all': np.ones(len(i), bool), 'H1': i <= '199412', 'H2': i >= '199501', 'y2013': i >= '201301'}[period]


def sharpe(e): return e.mean() / e.std(ddof=1) * np.sqrt(12)


def c2ex(o, m):
    x, q = o.x[m], o.q[m]
    beta = ((x - x.mean()) * (q - q.mean())).sum() / ((x - x.mean()) ** 2).sum()
    return o.a[m] + beta * o.b[m]


def dS(o, m):
    f = sharpe(o.net[m] - o.rf[m]); r = {'dS0': f - sharpe(o.c0[m] - o.rf[m]), 'dS1': f - sharpe(o.c1[m] - o.rf[m])}
    if o.panel == 'LO': r['dS2'] = f - sharpe(c2ex(o, m))
    r['S_C1_minus_C0'] = sharpe(o.c1[m] - o.rf[m]) - sharpe(o.c0[m] - o.rf[m])
    return r


def path_metrics(r, e):
    """r 총수익, e 초과수익: (B x n). 낙폭은 음수."""
    n = r.shape[1]
    eq = np.concatenate([np.ones((len(r), 1)), np.cumprod(1 + r, axis=1)], axis=1)
    o = {'ann': eq[:, -1] ** (12 / n) - 1, 'mdd': (eq / np.maximum.accumulate(eq, axis=1) - 1).min(axis=1)}
    o['calmar'] = o['ann'] / np.abs(o['mdd'])
    for k in (1, 3, 12): o[f'worst{k}'] = (eq[:, k:] / eq[:, :-k] - 1).min(axis=1)
    k = -(-n // 20)
    o['es5'] = np.partition(e, k - 1, axis=1)[:, :k].mean(axis=1)
    return o


_draw = {}
def draw(n, reps, l=L):
    if (n, l, reps) not in _draw:
        _draw[n, l, reps] = np.random.default_rng(SEED).integers(0, n, (reps, -(-n // l)))
    return _draw[n, l, reps]


def bsum(cols, n, reps=NB, l=L):
    """열마다 재표본 합(원형 블록, 마지막 블록 자름)."""
    st = draw(n, reps, l); k = st.shape[1]; last = n - l * (k - 1); out = []
    for v in cols:
        P = np.concatenate([[0.], np.cumsum(np.concatenate([v, v[:l]]))])
        f, g = P[l:l + n] - P[:n], P[last:last + n] - P[:n]
        out.append(f[st[:, :-1]].sum(axis=1) + g[st[:, -1]])
    return out


def bidx(n, reps, l=L):
    st = draw(n, reps, l)
    return ((st[:, :, None] + np.arange(l)) % n).reshape(reps, -1)[:, :n]


def sh_from(s1, s2, n): return s1 / n / np.sqrt((s2 - s1 ** 2 / n) / (n - 1)) * np.sqrt(12)
def bsh(e): return sh_from(*bsum([e, e * e], len(e)), len(e))


def bC2(o, m):
    a, b, q, x = o.a[m], o.b[m], o.q[m], o.x[m]; n = len(a)
    sa, sb, saa, sbb, sab, sq, sx, sqx, sxx = bsum([a, b, a * a, b * b, a * b, q, x, q * x, x * x], n)
    be_ = (sqx - sq * sx / n) / (sxx - sx * sx / n)
    return sh_from(sa + be_ * sb, saa + 2 * be_ * sab + be_ ** 2 * sbb, n)


def ci(b): return [float(b.std(ddof=1))] + [float(z) for z in np.percentile(b, [2.5, 97.5, QB, 100 - QB])]
def write(name, head, rows):
    with open(os.path.join(OUT, name), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(head)
        w.writerows([[repr(float(z)) if isinstance(z, (float, np.floating)) else z for z in r] for r in rows])


def main_run():
    # ---------- 1. 지표
    PER = ['all', 'H1', 'H2', 'y2013']; rows = []; cases = {}
    def add(key, r, rf, mkt, m, panel):
        rr, e = r[m], (r - rf)[m]; pm = path_metrics(rr[None], e[None])
        v = {'ann': pm['ann'][0], 'vol': rr.std(ddof=1) * np.sqrt(12), 'sharpe': sharpe(e)}
        v.update({k: pm[k][0] for k in ('mdd', 'calmar', 'worst1', 'worst3', 'worst12', 'es5')})
        if panel == 'LO':
            a = rr - mkt[m]
            v['ir'] = sharpe(a) if a.std() > 0 else np.nan
        rows.extend([*key, k, float(z)] for k, z in v.items())
    for p in ('LO', 'LS'):
        for rule in RULES:
            for fq in 'MQY':
                for bp in (0, 10, 25, 50):
                    o = Case(main, p, rule, fq, bp / 1e4); cases[p, rule, fq, bp] = o
                    for per in PER:
                        m = o.cut(per); key = (p, rule, fq, bp, per)
                        add(key, o.net, o.rf, o.mkt, m, p)
                        rows.extend([*key, k, float(z)] for k, z in dS(o, m).items() if k != 'S_C1_minus_C0')
        for nm, rl in (('C0_fixed', 'R1'), ('C0_dyn', 'R8')):
            o = cases[p, rl, 'M', 0]
            for per in PER: add((p, nm, 'M', 0, per), o.c0, o.rf, o.mkt, o.cut(per), p)
    write('r02_metrics.csv', ['panel', 'rule', 'freq', 'cost', 'period', 'metric', 'point'], rows)
    print('metrics', time.time() - T0)

    # ---------- 2. CI
    crow = []; CI = {}
    for p in ('LO', 'LS'):
        for rule in RULES:
            o = cases[p, rule, 'M', 25]
            for per in ('all', 'y2013'):
                m = o.cut(per); pt = dS(o, m)
                f, s0, s1 = (bsh((z - o.rf)[m]) for z in (o.net, o.c0, o.c1))
                bs = {'dS0': f - s0, 'dS1': f - s1}
                if per == 'all':
                    if p == 'LO': bs['dS2'] = f - bC2(o, m)
                    bs['S_C1_minus_C0'] = s1 - s0
                    sk, sc = bsum([o.K, o.K * o.cush], len(o.K)); ok = sk > .5
                    bs['cushion'] = sc[ok] / sk[ok]; pt['cushion'] = o.cush[o.K > 0].mean()
                    if not ok.all(): print('cushion 버린 재표본', p, rule, 1 - ok.mean())
                for k, b in bs.items():
                    CI[p, rule, per, k] = [float(pt[k])] + ci(b); crow.append([p, rule, per, k] + CI[p, rule, per, k])
        o7 = cases[p, 'R7', 'M', 25]; m7 = o7.idx >= '196807'; e7 = (o7.net - o7.rf)[m7]
        for r in ('R8', 'R9'):
            o = cases[p, r, 'M', 25]; assert (o.idx == o7.idx[m7]).all(); e = o.net - o.rf
            crow.append([p, r + '-R7', 'all', 'dSharpe', float(sharpe(e) - sharpe(e7))] + ci(bsh(e) - bsh(e7)))
    write('r02_ci.csv', ['panel', 'rule', 'period', 'metric', 'point', 'sd', 'lo95', 'hi95', 'loB', 'hiB'], crow)
    print('ci', time.time() - T0)

    # ---------- 3. 경로 CI
    prow = []
    def pack(r, c0, rf):
        e, e0 = r - rf, c0 - rf
        lam = e0.std(axis=1, ddof=1, keepdims=True) / e.std(axis=1, ddof=1, keepdims=True)
        A, Z, V = path_metrics(r, e), pack.c0 if pack.c0 is not None else path_metrics(c0, e0), path_metrics(rf + lam * e, lam * e)
        pack.last = Z
        d = {'d_' + k: A[k] - Z[k] for k in ('mdd', 'calmar', 'worst1', 'worst3', 'worst12', 'es5')}
        d.update({'vm_' + k: V[k] - Z[k] for k in ('mdd', 'es5', 'worst1', 'worst3', 'worst12')})
        return d
    for p in ('LO', 'LS'):
        for grp in (RULES[:7], RULES[7:]):
            o = cases[p, grp[0], 'M', 25]; ix = bidx(len(o.c0), NP); c0b, rfb = o.c0[ix], o.rf[ix]
            z0 = path_metrics(c0b, c0b - rfb)
            for rule in grp:
                o = cases[p, rule, 'M', 25]
                pack.c0 = None; pt = pack(o.net[None], o.c0[None], o.rf[None])
                pack.c0 = z0; bt = pack(o.net[ix], c0b, rfb)
                for k in pt: prow.append([p, rule, k, float(pt[k][0])] + [float(z) for z in np.percentile(bt[k], [2.5, 97.5])])
    write('r02_path_ci.csv', ['panel', 'rule', 'metric', 'point', 'lo95', 'hi95'], prow)
    print('path', time.time() - T0)

    # ---------- 4. 이름
    lrow = []
    for p in ('LO', 'LS'):
        for rule in RULES:
            o = cases[p, rule, 'M', 25]; n = len(o.net); G = lambda k: CI[p, rule, 'all', k]   # pt,sd,lo,hi,loB,hiB
            masks = {'H1': o.cut('H1'), 'H2': o.cut('H2')}
            for j in range(0, n, 60): mm = np.ones(n, bool); mm[j:j + 60] = False; masks[f'ex{o.idx[j]}'] = mm
            bad = [k for k, mm in masks.items() if min(dS(o, mm)['dS0'], dS(o, mm)['dS1']) <= 0]
            stable = not bad; d0, d1 = G('dS0'), G('dS1'); lo = p == 'LO'
            fixed_ls = (not lo) and int(rule[1]) <= 7
            if (d0[5] if lo else d0[3]) < 0: lab = (1, '악화')
            elif lo and d0[4] > 0 and d1[4] > 0 and stable: lab = (2, '샤프 개선 확인')
            elif d0[2] > 0 and d1[2] > 0: lab = (3, '샤프 개선 후보') if stable else (4, '기간에 따라 흔들림')
            elif lo and d1[2] > 0 and G('dS2')[2] > 0: lab = (5, '재료가 시장보다 나음')
            elif not fixed_ls and d1[2] > 0: lab = (6, '저베타 효과')
            elif not fixed_ls and G('S_C1_minus_C0')[2] > 0 and d1[2] <= 0 <= d1[3]: lab = (7, '모멘텀을 줄인 효과')
            else: lab = (8, '근거 없음')
            wz = float((o.wM <= 1e-12).mean())
            lrow.append([p, rule, lab[0], lab[1], stable, float(o.wM.mean()), wz])
            y = CI[p, rule, 'y2013', 'dS0']
            print(p, rule, lab, 'stable', stable, bad, 'wM %.4f zero %.4f' % (o.wM.mean(), wz), '2013CI0', y[2] <= 0 <= y[3])
            for k in ('dS0', 'dS1', 'dS2', 'S_C1_minus_C0'):
                if (p, rule, 'all', k) in CI:
                    z = G(k)
                    for nm, i in (('lo95', 2), ('hi95', 3), ('loB', 4), ('hiB', 5)):
                        if abs(z[i]) < .1 * z[1]: print('   경계', k, nm, z[i], 'sd', z[1])
            if abs(y[2]) < .1 * y[1] or abs(y[3]) < .1 * y[1]: print('   경계 y2013 dS0', y)
    write('r02_labels.csv', ['panel', 'rule', 'label_no', 'label', 'stable', 'mean_mom_weight', 'share_zero_mom'], lrow)

    # ---------- 5. 덧붙임
    ex = []
    early = D.loc['192701':'196306']; assert len(early) == 438
    for p in ('LO', 'LS'):
        cols = (['Hi', 'LO_VAL', '', '', 'LO_SIZE', ''] if p == 'LO' else ['WML', 'HML3', '', '', 'SMB3', ''])
        for rule in ('R1', 'R4'):
            o = Case(early, p, rule, cols=cols); m = np.ones(438, bool); pt = dS(o, m)
            f, s0, s1 = (bsh(z - o.rf) for z in (o.net, o.c0, o.c1))
            for k, b in (('dS0', f - s0), ('dS1', f - s1)): ex.append([f'early|{p}|{rule}|{k}', float(pt[k])] + ci(b)[1:3])
        for rule in ('R8', 'R9'):
            o = Case(main, p, rule, lag=1); assert o.idx[0] == '196808'
            e = o.net - o.rf; ex.append([f'lag1|{p}|{rule}|sharpe', float(sharpe(e))] + ci(bsh(e))[1:3])
        for rule in RULES:
            o = Case(main, p, rule, tcost=True)
            ex.append([f'Tcost|{p}|{rule}|dS0', float(dS(o, o.cut('all'))['dS0']), '', ''])
    # §4 회귀
    f5 = S('F-F_Research_Data_5_Factors_2x3_daily', 'main') / 100
    f3 = load('ken_french_mom.db', 'daily', 'ret', 'F-F_Research_Data_Factors_daily', 'main') / 100
    hi = load('ken_french_mom.db', 'daily', 'ret', '10_Portfolios_Prior_12_2_Daily', 'Average Value Weighted Returns -- Daily')['Hi PRIOR'] / 100
    d = pd.DataFrame({'Hi': hi, 'Mkt': f3['Mkt-RF'] + f3['RF'], 'HML': f5.HML, 'RMW': f5.RMW, 'SMB': f5.SMB}).loc['20240101':]
    assert d.notna().all().all()
    def fac(z):
        g = (1 + z).prod() - 1; return [g.Hi - g.Mkt, g.HML, g.RMW, g.SMB]
    for ym in ('202607', '202610'): print('HM 일별', ym, fac(d[d.index.str[:6] == ym])[0], 'Mx-Mkt', main.Mx[ym] - main.Mkt[ym])
    an = pd.read_csv(os.path.join(RES, 'out_macro_10y', '30_screener_anchors.csv'), dtype={'date': str})
    pos = {z: i for i, z in enumerate(d.index)}; X, y = [], []; miss = 0
    for a, t, e in zip(an.date, an.top50, an.ew):
        if a not in pos: miss += a <= '20261030'; continue
        i = pos[a]
        if i + 21 >= len(d) : continue
        assert np.isfinite(t - e); X.append([1.] + fac(d.iloc[i + 2:i + 22])); y.append(t - e)
    X, y = np.array(X), np.array(y); n = len(y); print('reg n', n, '달력에 없는 앵커', miss)
    b = np.linalg.solve(X.T @ X, X.T @ y); ix = bidx(n, NP, 8)
    Xb, yb = X[ix], y[ix]; bb = np.linalg.solve(np.einsum('bij,bik->bjk', Xb, Xb), np.einsum('bij,bi->bj', Xb, yb)[..., None])[..., 0]
    for j, k in enumerate(('const', 'HM', 'HML', 'RMW', 'SMB')):
        ex.append([f'reg|{k}', float(b[j])] + [float(z) for z in np.percentile(bb[:, j], [2.5, 97.5])])
    ex.append(['reg|n', n, '', ''])
    write('r02_extra.csv', ['key', 'point', 'lo95', 'hi95'], ex)

    # ---------- 6. 자체 점검
    print('문턱', thr, 'K', int(KALL.sum()), 'HM K10 전체', int((main.HM <= thr).sum()), '하락장', int(main.B.sum()))
    o = cases['LO', 'R9', 'M', 25]; ix = bidx(700, 300)
    e = (o.net - o.rf)[ix]; alt = e.mean(1) / e.std(1, ddof=1) * np.sqrt(12) - np.array([sharpe(np.array(
        o.a[i] + np.polyfit(o.x[i], o.q[i], 1)[0] * o.b[i])) for i in ix])
    print('dS2 직접 재표본과 최대 차', np.abs(alt - (bsh(o.net - o.rf) - bC2(o, np.ones(700, bool)))[:300]).max())
    print('뽑기 앞부분 일치', (draw(760, NB)[:NP] == draw(760, NP)).all())
    z = main.Hi.values * .5 + main.LO_VAL.values * .5; q = cases['LO', 'R1', 'M', 0].net; print('R1 닫힌식 차', np.abs(z - q).max())
    r1, r2 = main.Hi.values, main.LO_VAL.values
    to = np.abs(.5 * (1 + r1) / (1 + z) - .5) + np.abs(.5 * (1 + r2) / (1 + z) - .5)
    z2 = z.copy(); z2[1:] -= .0025 * to[:-1]; print('R1 25bp 닫힌식 차', np.abs(z2 - cases['LO', 'R1', 'M', 25].net).max())
    for rl in ('R1', 'R9'):  # 모호 정의의 크기
        o = cases['LO', rl, 'M', 25]; e = o.net - o.rf; k = -(-len(e) // 20); s = np.argsort(e, kind='stable')[:k]
        print(rl, 'vol 총/초과', o.net.std(ddof=1) * 12 ** .5, e.std(ddof=1) * 12 ** .5, 'es5 초과/총', e[s].mean(), o.net[s].mean())
    print('끝', time.time() - T0)


if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True); main_run()
