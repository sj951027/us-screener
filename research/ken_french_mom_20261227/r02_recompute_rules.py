# -*- coding: utf-8 -*-
"""SPEC §4~5 규칙 비교의 독립 재계산 (SPEC.md 와 두 DB 만 보고 새로 짬. 우연 기준선 2종은 제외).
출력: out/55_re_rules.csv, out/56_re_costs.csv, out/57_re_combo.csv"""
import sys, sqlite3, math, time
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE / 'out'
SEED, NB, NES, NPERM, BLK = 20261227, 50_000, 10_000, 5_000, 24
SW = {'P3': 'S1', 'P4': 'S3', 'P5': 'S4', 'P6': 'S5', 'P7': 'S6', 'P8': 'S8', 'P9': 'S9', 'P10': 'S10'}
RULES = [f'P{i}' for i in range(1, 11)]
CRASH = {'WML': -0.10, 'HM': -0.05}
LEG = {'WML': 2, 'HM': 1}


def ro(name):
    return sqlite3.connect(f'file:{(HERE.parent / name).as_posix()}?mode=ro', uri=True)


def build():
    c = ro('ken_french_mom.db')
    f = pd.read_sql("select date,col,ret from daily where file='F-F_Research_Data_Factors_daily' and block='main'", c)
    f = f.pivot(index='date', columns='col', values='ret').sort_index() / 100
    d = pd.read_sql("select date,col,ret from daily where file='10_Portfolios_Prior_12_2_Daily' "
                    "and block='Average Value Weighted Returns -- Daily' and col in ('Hi PRIOR','Lo PRIOR')", c)
    d = d.pivot(index='date', columns='col', values='ret').sort_index() / 100
    assert d.index.isin(f.index).all()
    d = d.reindex(f.index)
    s = pd.DataFrame({'Mkt': f['Mkt-RF'] + f['RF'], 'RF': f['RF'], 'Hi': d['Hi PRIOR'], 'Lo': d['Lo PRIOR']})
    s['WML'], s['HM'] = s.Hi - s.Lo, s.Hi - s.Mkt
    m = ro('us_macro_10y.db')

    def coalesce(src):
        r = pd.Series(np.nan, index=s.index)
        for so, sy in src:
            q = pd.read_sql('select date,close from price_daily where source=? and symbol=?', m, params=(so, sy))
            assert len(q), (so, sy)
            r = r.fillna(q.set_index('date').close.reindex(s.index))
        return r
    s['VIX'] = coalesce([('CBOE', 'VIX'), ('FRED', 'VIXCLS'), ('YAHOO', '^VIX')])
    s['VIX3M'] = coalesce([('CBOE', 'VIX3M'), ('FRED', 'VXVCLS'), ('YAHOO', '^VIX3M')])

    n = len(s)
    ym = np.array([x[:6] for x in s.index])
    e = np.r_[np.flatnonzero(ym[1:] != ym[:-1]), n - 1]
    months = ym[e]
    M = len(e)
    at = lambda x: np.asarray(x, float)[e]
    sig = {k: at(s[k].rolling(126, min_periods=126).std(ddof=1)) for k in ('Mkt', 'WML', 'HM')}
    idx = (1 + s.Mkt).cumprod()
    I = at(idx)

    def qflag(v):
        o = np.full(M, np.nan)
        for i in range(M):
            p = v[:i][np.isfinite(v[:i])]
            if np.isfinite(v[i]) and len(p) >= 60:
                o[i] = v[i] >= np.quantile(p, 0.8)
        return o

    def flag(cond, *need):
        ok = np.all([np.isfinite(x) for x in need], axis=0)
        return np.where(ok, cond.astype(float), np.nan)
    np.seterr(invalid='ignore')
    S = {}
    I24 = np.r_[np.full(24, np.nan), I[:-24]]
    S['S1'] = flag(I / I24 - 1 < 0, I24)
    S['S2'] = qflag(sig['Mkt'])
    S['S3'] = flag((S['S1'] == 1) & (S['S2'] == 1), S['S1'], S['S2'])
    a200 = at(idx.rolling(200, min_periods=200).mean())
    S['S4'] = flag(I < a200, a200)
    S['S5'] = qflag(sig['WML'])
    r21 = at(idx / idx.shift(21) - 1)
    S['S6'] = flag((S['S1'] == 1) & (r21 >= 0.05), S['S1'], r21)
    h252 = at(idx.rolling(252, min_periods=252).max())
    S['S7'] = flag(I / h252 - 1 <= -0.20, h252)
    v, v3, mx = at(s.VIX), at(s.VIX3M), at(s.VIX.rolling(20, min_periods=20).max())
    S['S8'] = flag(v >= 30, v)
    S['S9'] = flag((mx >= 30) & (v <= 0.75 * mx), v, mx)
    S['S10'] = flag(v / v3 >= 1, v, v3)
    for k in ('S8', 'S9'):
        S[k][months < '199001'] = np.nan
    S['S10'][months < '200712'] = np.nan

    # 보유월 m = 세션 e_m+2 .. e_{m+1}+1
    slot = [(e[i] + 2, e[i + 1] + 1) if i + 1 < M and e[i + 1] + 1 < n else None for i in range(M)]
    hold = np.array([x is not None for x in slot])

    def hret(x, w=None):
        x = np.asarray(x, float)
        w = np.ones(M) if w is None else w
        return np.array([np.prod(1 + w[i] * x[slot[i][0]:slot[i][1] + 1]) - 1 if hold[i] else np.nan for i in range(M)])
    R = {k: hret(s[k]) for k in ('WML', 'HM', 'Mkt')}

    W = {}
    for X in ('WML', 'HM'):
        sx = sig[X]
        w = {'P0': np.where(np.isfinite(sx), 1.0, np.nan)}
        p1 = np.full(M, np.nan)
        for i in range(M):
            p = sx[:i][np.isfinite(sx[:i])]
            if np.isfinite(sx[i]) and len(p) >= 60:
                p1[i] = min(2.0, p.mean() / sx[i])
        w['P1'] = p1
        z = S['S1'] * sig['Mkt'] ** 2
        raw = np.full(M, np.nan)
        for i in range(M):
            if not (np.isfinite(z[i]) and np.isfinite(sx[i])):
                continue
            zz, yy = z[:max(i - 1, 0)], R[X][:max(i - 1, 0)]          # j <= m-2
            ok = np.isfinite(zz) & np.isfinite(yy)
            if ok.sum() < 120:
                continue
            zz, yy = zz[ok], yy[ok]
            g1 = ((zz - zz.mean()) * (yy - yy.mean())).sum() / ((zz - zz.mean()) ** 2).sum()
            raw[i] = (yy.mean() - g1 * zz.mean() + g1 * z[i]) / sx[i] ** 2
        p2 = np.full(M, np.nan)
        for i in range(M):
            p = np.abs(raw[:i][np.isfinite(raw[:i])])
            if np.isfinite(raw[i]) and len(p) >= 12:
                p2[i] = np.clip(raw[i] / p.mean(), -1, 2)
        w['P2'] = p2
        for r, k in SW.items():
            w[r] = np.where(np.isfinite(sx), 1 - S[k], np.nan)       # 부록 첫 달(192704)이 σ126(X) 유효를 뜻함
        W[X] = w
    return dict(s=s, months=months, e=e, n=n, M=M, S=S, sig=sig, R=R, W=W, hold=hold, hret=hret)


def nspell(on):
    k = np.flatnonzero(on)
    return 0 if len(k) == 0 else 1 + int((np.diff(k) > 12).sum())


def turn(w):
    d = np.abs(np.diff(w, prepend=np.nan))
    d[np.flatnonzero(np.isfinite(w))[0]] = 0
    return d


APX = """S1 192807 1180 191 11 0 0.0|S2 193112 1139 192 13 0 0.0|S3 193112 1139 81 6 0 0.0|S4 192703 1196 331 28 0 0.0|S5 193204 1135 231 12 0 1.0|S6 192807 1180 38 8 0 0.0|S7 192705 1194 116 14 0 0.0|S8 199001 442 33 7 0 0.0|S9 199001 442 29 11 0 0.0|S10 200712 227 26 8 0 0.0"""
APW = {'WML': """P0 192704 1195 1.0 0.0 1.0 1.0|P1 193204 1135 1.3244 80.969 0.2 2.0|P2 193908 1047 1.0664 110.473 -0.068 2.0|P3 192807 1180 0.8381 42.0 0.0 1.0|P4 193112 1139 0.9289 21.0 0.0 1.0|P5 192704 1195 0.723 146.0 0.0 1.0|P6 193204 1135 0.7965 28.0 0.0 1.0|P7 192807 1180 0.9678 54.0 0.0 1.0|P8 199001 442 0.9253 34.0 0.0 1.0|P9 199001 442 0.9344 46.0 0.0 1.0|P10 200712 227 0.8855 38.0 0.0 1.0"""}
APW['HM'] = APW['WML'].replace('1.3244 80.969 0.2 2.0', '1.2866 86.033 0.192 2.0').replace('1.0664 110.473 -0.068 2.0', '0.9377 112.875 -0.535 2.0')


def appendix(D):
    mo, bad = D['months'], []
    head = (D['n'], D['M'], mo[0], mo[-1], int(D['hold'].sum()))
    print('세션/월말/처음/끝/보유월', head)
    if head != (26360, 1204, '192607', '202610', 1202):
        bad.append(('head', head))
    for l in APX.split('|'):
        k, *a = l.split()
        x = D['S'][k]; g = np.flatnonzero(np.isfinite(x))
        got = [mo[g[0]], str(len(g)), str(int(np.nansum(x))), str(nspell(x == 1)), str(int(np.isnan(x[g[0]:]).sum())), str(x[-1])]
        if got != a: bad.append((k, got, a))
        print(k, *got, '' if got == a else f'  <-- 부록 {a}')
    for X in APW:
        for l in APW[X].split('|'):
            k, *a = l.split()
            x = D['W'][X][k]; g = np.flatnonzero(np.isfinite(x))
            got = [mo[g[0]], len(g), round(x[g].mean(), 4), round(np.nansum(turn(x)), 3), round(x[g].min(), 3), round(x[g].max(), 3)]
            aa = [a[0], int(a[1])] + [float(v) for v in a[2:]]
            same = got[:2] == aa[:2] and np.allclose(got[2:], aa[2:], atol=1e-9)
            if not same: bad.append((X, k, got, aa))
            print(X, k, *got, '' if same else f'  <-- 부록 {aa}')
    print('부록 불일치:', bad if bad else '없음')
    return bad


def sharpe(r):
    return r.mean() / r.std(ddof=1) * math.sqrt(12)


def dsh(r, p):
    return sharpe(r) - sharpe(p)


def boot(r, p, B=NB, es=False):
    """원형 블록 재표본의 ΔSharpe(누적합), 앞 NES 개로 ΔES5."""
    n = len(r); k = math.ceil(n / BLK); last = n - BLK * (k - 1)
    st = np.random.default_rng(SEED).integers(0, n, size=(B, k))
    L = np.full(k, BLK); L[-1] = last

    def mom(x):
        c = x.mean(); y = x - c
        y2 = np.r_[y, y[:BLK]]
        a, b = np.r_[0, np.cumsum(y2)], np.r_[0, np.cumsum(y2 ** 2)]
        s1 = (a[st + L] - a[st]).sum(1); s2 = (b[st + L] - b[st]).sum(1)
        return s1 / n + c, np.sqrt((s2 - s1 ** 2 / n) / (n - 1))
    mr, sr = mom(r); mp, sp = mom(p)
    ds = (mr / sr - mp / sp) * math.sqrt(12)
    if not es:
        return ds, None
    q = math.ceil(0.05 * n); out = []
    off = np.concatenate([np.arange(x) for x in L]); rep = np.repeat(np.arange(k), L)
    for i in range(0, NES, 2000):
        ix = (st[i:i + 2000][:, rep] + off) % n
        a = np.partition(r[ix], q - 1, axis=1)[:, :q].mean(1)
        b = np.partition(p[ix], q - 1, axis=1)[:, :q].mean(1)
        out.append(a * (sp / sr)[i:i + 2000] - b)
    return ds, np.concatenate(out)


def mdd(r):
    v = np.r_[1.0, np.cumprod(1 + r)]
    return (v / np.maximum.accumulate(v) - 1).min()


def es5(r):
    q = math.ceil(0.05 * len(r))
    return np.sort(r)[:q].mean()


def job(a):
    X, rule, hm, w, cost0, r, p, xm, sg, r75, p75, on = a
    n = len(r)
    out = dict(X=X, rule=rule, first=hm[0], n=n, mean_w=w.mean(), sharpe=sharpe(r), sharpe_p0=sharpe(p), dS=dsh(r, p))
    ds, de = boot(r, p, es=True)
    al = 0.05 / (14 if rule in RULES[:7] else 6)
    out['lo'], out['hi'], out['blo'], out['bhi'] = np.quantile(ds, [.025, .975, al / 2, 1 - al / 2])
    beta = np.cov(r, p, ddof=1)[0, 1] / p.var(ddof=1)
    out['alpha'] = (r.mean() - beta * p.mean()) * 12
    h = n // 2
    out['H1'], out['H2'] = dsh(r[:h], p[:h]), dsh(r[h:], p[h:])
    # hm = 판단 월말 m, 수익 달 h=m+1
    lab = np.array([str(int(x) + 1) if x[4:] != '12' else f'{int(x[:4]) + 1}01' for x in hm])
    pre = lab < '199001'
    both = pre.sum() >= 120 and (~pre).sum() >= 120
    out['pre90'] = dsh(r[pre], p[pre]) if both else np.nan
    out['post90'] = dsh(r[~pre], p[~pre]) if both else np.nan
    g = np.arange(n) // 60
    lv = np.array([dsh(r[g != j], p[g != j]) for j in range(g.max() + 1)])
    out['min_leave60'] = lv.min()
    dr = ((lab >= '193201') & (lab <= '193312')) | ((lab >= '200901') & (lab <= '200912'))
    out['drop_two'], out['dropped_months'] = dsh(r[~dr], p[~dr]), int(dr.sum())
    k = p.std(ddof=1) / r.std(ddof=1); rs = k * r
    out['dES5'] = es5(rs) - es5(p)
    out['dES5_lo'], out['dES5_hi'] = np.quantile(de, [.025, .975])
    out['mdd_volmatched'], out['mdd_p0'], out['worst_volmatched'], out['worst_p0'] = mdd(rs), mdd(p), rs.min(), p.min()
    cr = xm <= CRASH[X]
    A = w[cr].mean() - w.mean(); out['A'] = A
    # 변동성만 있는 기준선
    sc = sg * math.sqrt(21); z = xm / sc
    Zp = np.random.default_rng(SEED + 1).permuted(np.broadcast_to(z, (NPERM, n)), axis=1)
    Xs = np.maximum(sc * Zp, -0.95)
    c = Xs <= CRASH[X]; nc = c.sum(1)
    As = np.where(nc > 0, (c * w).sum(1) / np.maximum(nc, 1) - w.mean(), np.nan)
    rr = w * Xs - cost0
    dstar = (rr.mean(1) / rr.std(1, ddof=1) - Xs.mean(1) / Xs.std(1, ddof=1)) * math.sqrt(12)
    dact = dsh(w * xm - cost0, xm)
    okA = np.isfinite(As)
    out['p_volA'] = (1 + (As[okA] <= A + 1e-12).sum()) / (1 + okA.sum())
    out['p_volD'] = (1 + (dstar >= dact - 1e-12).sum()) / (1 + NPERM)
    out['spells'] = nspell(on) if on is not None else np.nan
    out['dS_T075'] = dsh(r75, p75)
    side = [out['H1'], out['H2'], out['min_leave60']] + ([out['pre90'], out['post90']] if both else [])
    cond = all(v > 0 for v in side)
    v = '통과' if out['blo'] > 0 and cond else '후보' if out['lo'] > 0 and cond else '역방향' if out['bhi'] < 0 else '근거 없음'
    if on is not None:
        if out['spells'] < 5: v = '사례 부족'
        elif out['spells'] < 10 and v == '통과': v = '후보'
    if out['drop_two'] <= 0: v += '|두 사건에 의존'
    if out['dS_T075'] <= 0: v += '|교체 비용을 넣으면 사라짐'
    out['verdict'] = v
    extra = dict(X=X, rule=rule, n_crash=int(cr.sum()), nan_Astar=int((~okA).sum()), mean_Astar=np.nanmean(As), dS_month=dact,
                 med_dstar=np.median(dstar), se=ds.std(), leave60_full_only=lv[:n // 60].min(), last_blk=n % 60)
    return out, extra


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    t0 = time.time()
    D = build()
    appendix(D)
    if '--appendix' in sys.argv:
        return
    mo, hold = D['months'], D['hold']
    jobs, cost, combo = [], [], []
    for X in ('WML', 'HM'):
        xd, xm, sx, L = D['s'][X], D['R'][X], D['sig'][X], LEG[X]
        g1 = None
        for rule in RULES:
            w = D['W'][X][rule]; tn = turn(w); g = D['hret'](xd, w)
            u = np.isfinite(w) & hold
            assert np.isfinite(g[u]).all()
            net = lambda c, T: (g - c / 1e4 * (2 * tn + L * T * np.abs(w)))[u]
            p0 = lambda c, T: (xm - c / 1e4 * L * T)[u]
            for c, T in [(0, 0), (10, 0), (25, 0), (50, 0), (25, .5), (25, .75), (25, 1.)]:
                r, p = net(c, T), p0(c, T)
                cost.append(dict(X=X, rule=rule, cost_bp=c, T=T, dS=dsh(r, p), sharpe=sharpe(r), ann_mean=r.mean() * 12))
            on = (1 - w[u] == 1) if rule in SW else None
            jobs.append((X, rule, mo[u], w[u], (25 / 1e4 * 2 * tn)[u], net(25, 0), p0(25, 0), xm[u], sx[u], net(25, .75), p0(25, .75), on))
            if rule == 'P1':
                w1, base = w, g - 25 / 1e4 * 2 * tn                 # P1 전체에서 낸 비용을 자르기만 함
            if rule in SW:
                wc = w1 * w; uc = np.isfinite(wc) & hold
                rc = (D['hret'](xd, wc) - 25 / 1e4 * 2 * turn(wc))[uc]; b = base[uc]
                q = np.quantile(boot(rc, b)[0], [.025, .975])
                combo.append(dict(X=X, rule=rule, first=mo[uc][0], n=int(uc.sum()), sharpe_combo=sharpe(rc), sharpe_P1=sharpe(b), dS=dsh(rc, b), lo=q[0], hi=q[1]))
    with ProcessPoolExecutor(6) as ex:
        res = list(ex.map(job, jobs))
    R = pd.DataFrame([a for a, _ in res]); E = pd.DataFrame([b for _, b in res])
    OUT.mkdir(exist_ok=True)
    R.to_csv(OUT / '55_re_rules.csv', index=False, encoding='utf-8-sig')
    C = pd.DataFrame(cost); C.to_csv(OUT / '56_re_costs.csv', index=False, encoding='utf-8-sig')
    K = pd.DataFrame(combo); K.to_csv(OUT / '57_re_combo.csv', index=False, encoding='utf-8-sig')
    pd.set_option('display.width', 250, 'display.max_columns', 60, 'display.max_rows', 200)
    print(R.iloc[:, :20].round(3).to_string()); print(R.iloc[:, [0, 1] + list(range(20, R.shape[1]))].round(4).to_string())
    print(E.round(4).to_string()); print(K.round(3).to_string())
    print(C.assign(k=C.cost_bp.astype(str) + '/' + C['T'].astype(str)).pivot_table(index=['X', 'rule'], columns='k', values='dS', sort=False).round(3).to_string())
    for X, grp in [('P1~P7', RULES[:7]), ('P8~P10', RULES[7:])]:
        q = R[R.rule.isin(grp)].sort_values('p_volA').reset_index(drop=True); m = len(q)
        q['holm'] = np.minimum(1, np.maximum.accumulate(q.p_volA.values * (m - np.arange(m))))
        print(X, 'Holm'); print(q[['X', 'rule', 'p_volA', 'holm', 'verdict']].round(4).to_string())
    print('걸린 시간', round(time.time() - t0, 1))


if __name__ == '__main__':
    main()
