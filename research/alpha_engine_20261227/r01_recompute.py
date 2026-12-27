# -*- coding: utf-8 -*-
"""독립 재계산 (SPEC.md 2026-12-27 확정본만 보고 구현). P1 / C1 / P1-C1 주 판정 칸만.

사용: python r01_recompute.py <DB 폴더> --pilots P1
DB 는 sqlite URI mode=ro 로만 연다. P2(§3)의 사건·EAR·VR·수익 코드는 없다.
UE 모집단(§1: 종목 규칙 + 8-K 2.02 행 보유)은 P1 의 비교군에 필요해 만든다.
"""
import argparse
import math
import os
import sqlite3
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

HS = (20, 60)
SEED = 20261227
NBOOT = 20000
COST = 0.005
START = '20231101'
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    print(s)
    LOG.append(s)


def ro(folder, name):
    p = os.path.join(folder, name).replace('\\', '/')
    return sqlite3.connect('file:' + p + '?mode=ro', uri=True)


# ---------------------------------------------------------------- 가격 행렬
def load_prices(folder):
    con = ro(folder, 'us_ohlcv.db')
    cnt = pd.read_sql_query(
        "select date, count(*) n from daily_ohlcv where date >= '20230713' group by date order by date", con)
    mx = cnt['n'].max()
    D = cnt.loc[cnt['n'] >= 0.1 * mx, 'date'].tolist()
    dropped = cnt.loc[cnt['n'] < 0.1 * mx, 'date'].tolist()
    log('D: %d일 %s~%s, 10%% 미만으로 빠진 날: %s (최대 행수 %d)' % (len(D), D[0], D[-1], dropped, mx))
    df = pd.read_sql_query(
        "select symbol, date, close, volume from daily_ohlcv where date >= '20230713'", con)
    pre = set(r[0] for r in con.execute("select distinct symbol from daily_ohlcv where date < '20230713'"))
    allsym = set(r[0] for r in con.execute("select distinct symbol from daily_ohlcv"))
    con.close()
    df = df[df['date'].isin(set(D))]
    df = df[df['close'].notna() & (df['close'] > 0)]
    syms = sorted(df['symbol'].unique().tolist())
    sidx = {s: j for j, s in enumerate(syms)}
    didx = {d: i for i, d in enumerate(D)}
    T, S = len(D), len(syms)
    C = np.full((T, S), np.nan)
    V = np.zeros((T, S))
    ii = df['date'].map(didx).to_numpy()
    jj = df['symbol'].map(sidx).to_numpy()
    C[ii, jj] = df['close'].to_numpy(dtype=float)
    V[ii, jj] = df['volume'].fillna(0).to_numpy(dtype=float)
    log('가격 행렬 %d x %d, 봉 %d개' % (T, S, len(df)))
    return D, syms, C, V, pre, allsym


def first_listing(folder):
    con = ro(folder, 'us_seed.db')
    d = dict(con.execute("select symbol, min(date) from listing_daily group by symbol").fetchall())
    con.close()
    return d


def ue_population(folder, allsym):
    con = ro(folder, 'us_fundamentals.db')
    ct = con.execute("select cik, ticker from cik_ticker").fetchall()
    ev = con.execute("select distinct cik, items from earnings_events where form = '8-K'").fetchall()
    con.close()
    cik_has = set()
    for cik, items in ev:
        if items and '2.02' in [x.strip() for x in str(items).split(',')]:
            cik_has.add(cik)
    by_cik, by_tk = {}, {}
    for cik, tk in ct:
        by_tk.setdefault(tk, set()).add(cik)
        if tk in allsym:
            by_cik.setdefault(cik, []).append(tk)
    ue = set()
    for cik, tks in by_cik.items():
        if len(tks) == 1 and len(by_tk[tks[0]]) == 1 and cik in cik_has:
            ue.add(tks[0])
    return ue


# ---------------------------------------------------------------- 가드
class Panel:
    def __init__(self, D, syms, C, V, first, ue):
        self.D, self.syms, self.C = D, syms, C
        self.didx = {d: i for i, d in enumerate(D)}
        self.sidx = {s: j for j, s in enumerate(syms)}
        T, S = C.shape
        bar = ~np.isnan(C)
        cv = np.where(bar, C * V, 0.0)
        cs = np.vstack([np.zeros((1, S)), np.cumsum(cv, axis=0)])
        cn = np.vstack([np.zeros((1, S), dtype=np.int64), np.cumsum(bar, axis=0)])
        self.bar = bar
        self.sum20 = np.empty((T, S))
        self.n20 = np.empty((T, S), dtype=np.int64)
        for i in range(T):
            lo = max(0, i - 19)
            self.sum20[i] = cs[i + 1] - cs[lo]
            self.n20[i] = cn[i + 1] - cn[lo]
        # 청산가용: 마지막 봉 종가(앞 채움)
        F = C.copy()
        for i in range(1, T):
            m = np.isnan(F[i])
            F[i, m] = F[i - 1, m]
        self.F = F
        self.first = np.array([first.get(s, '') for s in syms], dtype=object)
        self.late = np.array([(f != '' and f > '20260712') for f in self.first])
        self.ue = np.array([s in ue for s in syms])
        self.cache = {}

    def a20(self, g):
        with np.errstate(invalid='ignore', divide='ignore'):
            return self.sum20[g] / self.n20[g]

    def guard(self, i):
        """진입일 위치 i 의 G 통과 마스크와 A20."""
        g = i - 1
        C = self.C
        a = self.a20(g)
        ok = self.bar[g] & (np.nan_to_num(C[g]) >= 5)
        ok &= (self.n20[g] >= 15) & (np.nan_to_num(a) >= 1_000_000)
        d = self.D[i]
        ok &= ~(self.late & (self.first > d))
        with np.errstate(invalid='ignore', divide='ignore'):
            ratio = C[i] / C[g]
        ok &= self.bar[i] & (np.nan_to_num(ratio, nan=-1.0) >= 0.2) & (np.nan_to_num(ratio, nan=99.0) <= 5)
        return ok, a

    def day(self, i):
        if i in self.cache:
            return self.cache[i]
        ok, a = self.guard(i)
        idx = np.flatnonzero(ok)           # 종목코드 오름차순
        av = a[idx]
        n = len(idx)
        order = np.argsort(av, kind='stable')   # 동률은 종목코드 오름차순
        rank = np.empty(n, dtype=np.int64)
        rank[order] = np.arange(n)
        dec = (10 * rank) // n
        med = np.median(av) if n else np.nan
        res = {'idx': idx, 'a20': av, 'dec': dec, 'pos': {int(j): k for k, j in enumerate(idx)},
               'med': med, 'n': n, 'h': {}}
        uem = self.ue[idx]
        T = len(self.D)
        for h in HS:
            if i + h > T - 1:
                continue
            r = self.F[i + h, idx] / self.C[i, idx] - 1
            lo, hi = np.percentile(r, [1, 99])
            rw = np.clip(r, lo, hi)
            o = {}
            for tag, rr in (('raw', r), ('win', rw)):
                U = rr.mean()
                U10 = np.array([rr[dec == k].mean() if (dec == k).any() else np.nan for k in range(10)])
                UE = rr[uem].mean() if uem.any() else np.nan
                o[tag] = (rr, U, U10, UE)
            res['h'][h] = o
        self.cache[i] = res
        return res


# ---------------------------------------------------------------- P1 / C1 신호
def insider_signals(folder):
    con = ro(folder, 'us_fundamentals.db')
    allp = pd.read_sql_query(
        "select issuer_cik, owner_cik, trans_date from insider_tx where code = 'P' and shares > 0", con)
    rows = pd.read_sql_query(
        "select symbol, issuer_cik, owner_cik, trans_date, filed from insider_tx "
        "where code = 'P' and (is_officer = 1 or is_director = 1) and shares > 0 and price > 0", con)
    con.close()

    def ym(s):
        try:
            return int(s[0:4]), int(s[5:7])
        except Exception:
            return None

    hist = set()
    for ic, oc, td in allp.itertuples(index=False):
        k = ym(td) if td else None
        if k:
            hist.add((ic, oc, k[0], k[1]))
    routine = []
    for ic, oc, td in zip(rows['issuer_cik'], rows['owner_cik'], rows['trans_date']):
        k = ym(td) if td else None
        routine.append(bool(k) and all((ic, oc, k[0] - j, k[1]) in hist for j in (1, 2, 3)))
    rows['routine'] = routine
    log('P · 임원/이사 · shares>0 · price>0 행 %d, 그중 정례 %d (%.1f%%)' % (
        len(rows), sum(routine), 100.0 * sum(routine) / len(rows)))
    rows = rows[~rows['routine']].copy()
    rows['symbol'] = rows['symbol'].astype(str).str.strip().str.upper()
    rows['ford'] = [date.fromisoformat(x).toordinal() for x in rows['filed']]

    form2, form1 = [], []          # (symbol, F ordinal, N)
    for s, g in rows.groupby('symbol', sort=True):
        fo = g['ford'].to_numpy()
        ow = g['owner_cik'].to_numpy()
        for F in np.unique(fo):
            m = (fo >= F - 29) & (fo <= F)
            n = len(set(ow[m].tolist()))
            if n >= 2:
                form2.append((s, int(F), n))
            elif n == 1:
                form1.append((s, int(F), n))

    def dedup(lst):
        out, last = [], {}
        for s, F, n in sorted(lst, key=lambda t: (t[0], t[1])):
            la = last.get(s)
            if la is not None and F - 90 <= la <= F - 1:
                continue
            last[s] = F
            out.append((s, F, n))
        return out

    p1, c1 = dedup(form2), dedup(form1)
    log('성립일(N>=2) %d → 90일 중복 제거 뒤 %d / 단독(N=1) %d → %d' % (len(form2), len(p1), len(form1), len(c1)))
    return p1, c1


def to_events(sig, P, name):
    D = P.D
    Darr = np.array(D)
    ev = []
    n_nosym = n_before = n_noday = n_guard = 0
    for s, F, n in sig:
        Fs = date.fromordinal(F).strftime('%Y%m%d')
        i = int(np.searchsorted(Darr, Fs, side='right'))
        if i >= len(D):
            n_noday += 1
            continue
        d = D[i]
        if d < START:
            n_before += 1
            continue
        j = P.sidx.get(s)
        if j is None:
            n_nosym += 1
            continue
        day = P.day(i)
        k = day['pos'].get(j)
        if k is None:
            n_guard += 1
            continue
        e = {'symbol': s, 'filed': date.fromordinal(F).isoformat(), 'entry': d, 'N': n,
             'A20': day['a20'][k], 'decile': int(day['dec'][k]),
             'upper_half': bool(day['a20'][k] >= day['med']), 'i': i}
        for h in HS:
            o = day['h'].get(h)
            if o is None:
                for c in ('r', 'x', 'xw', 'x10', 'x10w', 'xE', 'xEw', 'xspx'):
                    e['%s_h%d' % (c, h)] = np.nan
                continue
            rr, U, U10, UE = o['raw']
            rw, Uw, U10w, UEw = o['win']
            dc = day['dec'][k]
            e['r_h%d' % h] = rr[k]
            e['x_h%d' % h] = rr[k] - U
            e['xw_h%d' % h] = rw[k] - Uw
            e['x10_h%d' % h] = rr[k] - U10[dc]
            e['x10w_h%d' % h] = rw[k] - U10w[dc]
            e['xE_h%d' % h] = rr[k] - UE
            e['xEw_h%d' % h] = rw[k] - UEw
            e['xspx_h%d' % h] = rr[k] - P.spx_ret(i, h)
        ev.append(e)
    log('%s: 신호 %d → 사건 %d (진입일 없음 %d · 20231101 전 %d · 시세에 종목 없음 %d · 가드 탈락 %d)' % (
        name, len(sig), len(ev), n_noday, n_before, n_nosym, n_guard))
    df = pd.DataFrame(ev)
    df['month'] = df['entry'].str[:6]
    return df


# ---------------------------------------------------------------- 통계
def boot_means(x, block):
    x = np.asarray(x, dtype=float)
    n = len(x)
    rng = np.random.default_rng(SEED)
    k = int(math.ceil(n / block))
    starts = rng.integers(0, n, size=(NBOOT, k))
    idx = ((starts[:, :, None] + np.arange(block)[None, None, :]) % n).reshape(NBOOT, k * block)[:, :n]
    return x[idx].mean(axis=1)


def ci(x, block=3, q=(2.5, 97.5)):
    b = boot_means(x, block)
    lo, hi = np.percentile(b, list(q))
    return float(lo), float(hi)


BONF = (0.41667, 99.58333)


def monthly(df, h):
    sub = df[df['r_h%d' % h].notna()]
    g = sub.groupby('month')
    nm = g.size()
    keep = sorted(nm[nm >= 5].index.tolist())
    dropped = sorted(nm[nm < 5].index.tolist())
    sub = sub[sub['month'].isin(keep)]
    cols = ['x', 'xw', 'x10w', 'xEw', 'xspx']
    mm = sub.groupby('month')[['%s_h%d' % (c, h) for c in cols]].mean().sort_index()
    mm.columns = cols
    mm['n'] = sub.groupby('month').size().sort_index()
    return sub, mm, dropped


def acf(x, lag=1):
    x = np.asarray(x, dtype=float)
    return float(np.corrcoef(x[:-lag], x[lag:])[0, 1])


def acf_std(x, lag=1):
    x = np.asarray(x, dtype=float)
    z = x - x.mean()
    return float((z[:-lag] * z[lag:]).sum() / (z * z).sum())


def cell_stats(df, h, name, cells, monthly_out):
    sub, mm, dropped = monthly(df, h)
    cell = '%s|h%d' % (name, h)
    xc = 'x_h%d' % h
    st = []
    A = lambda k, v: st.append((cell, k, v))
    A('n_events', len(sub))
    A('n_months', len(mm))
    A('dropped_months', ';'.join(dropped))
    A('M_raw', mm['x'].mean())
    A('M_win', mm['xw'].mean())
    A('M10_win', mm['x10w'].mean())
    A('ME_win', mm['xEw'].mean())
    A('pooled_raw', sub[xc].mean())
    A('pooled_win', sub['xw_h%d' % h].mean())
    A('hit_raw', float((sub[xc] > 0).mean()))
    A('median_raw', float(sub[xc].median()))
    A('spx_raw', mm['xspx'].mean())
    lo, hi = ci(mm['xw']); A('ci95_lo_win', lo); A('ci95_hi_win', hi)
    lo, hi = ci(mm['xw'], q=BONF); A('bonf_lo_win', lo); A('bonf_hi_win', hi)
    lo, hi = ci(mm['x']); A('ci95_lo_raw', lo); A('ci95_hi_raw', hi)
    lo, hi = ci(mm['x10w']); A('ci95_lo_M10_win', lo); A('ci95_hi_M10_win', hi)
    lo, hi = ci(mm['xEw']); A('ci95_lo_ME_win', lo); A('ci95_hi_ME_win', hi)
    lo, hi = ci(mm['xw'], block=1); A('b1_lo_win', lo); A('b1_hi_win', hi)
    lo, hi = ci(mm['xw'], block=6); A('b6_lo_win', lo); A('b6_hi_win', hi)
    yr = mm.index.str[:4]
    for tag, ys in (('yr2324', ('2023', '2024')), ('yr2025', ('2025',)), ('yr2026', ('2026',))):
        m = yr.isin(ys)
        A(tag + '_win', mm.loc[m, 'xw'].mean() if m.any() else np.nan)
        A(tag + '_n_months', int(m.sum()))            # 추가(명세 이름 밖)
    A('ac1_win', acf(mm['xw'], 1))
    # ---- 아래는 명세 이름 밖의 추가 병기
    A('ac2_win', acf(mm['xw'], 2)); A('ac3_win', acf(mm['xw'], 3))
    A('ac1_win_acf', acf_std(mm['xw'], 1))
    A('spx_pooled_raw', sub['xspx_h%d' % h].mean())
    A('n_events_all', len(df)); A('n_events_h', int(df['r_h%d' % h].notna().sum()))
    A('first_entry', sub['entry'].min()); A('last_entry', sub['entry'].max())
    per = sub.groupby('entry').size()
    A('per_day_median', float(per.median())); A('per_day_p90', float(np.percentile(per, 90))); A('per_day_max', int(per.max()))
    cells.extend(st)
    for m, r in mm.iterrows():
        monthly_out.append((cell, m, int(r['n']), r['x'], r['xw']))
    return mm


def diff_stats(mmA, mmB, cell, cells):
    common = sorted(set(mmA.index) & set(mmB.index))
    dw = (mmA.loc[common, 'xw'] - mmB.loc[common, 'xw']).to_numpy()
    dr = (mmA.loc[common, 'x'] - mmB.loc[common, 'x']).to_numpy()
    A = lambda k, v: cells.append((cell, k, v))
    A('diff_win', dw.mean()); A('diff_raw', dr.mean())
    lo, hi = ci(dw); A('d95_lo_win', lo); A('d95_hi_win', hi)
    lo, hi = ci(dw, q=BONF); A('dbonf_lo_win', lo); A('dbonf_hi_win', hi)
    A('n_months', len(common))


def verdict(c, d):
    """§4. c: 주 칸 통계 dict, d: 차이 칸 dict."""
    net = lambda v: v - COST
    yrs = [c['yr2324_win'], c['yr2025_win'], c['yr2026_win']]
    if c['ci95_hi_win'] < 0:
        return '1 해로움', []
    c2 = {'보정 하한(순)>0': net(c['bonf_lo_win']) > 0, '원 순 M>0': net(c['M_raw']) > 0,
          '대조 차이 95% 하한>0': d['d95_lo_win'] > 0, '세 연도 순 평균>0': all(net(y) > 0 for y in yrs)}
    if all(c2.values()):
        return '2 전방 기록 검토 대상', []
    if net(c['ci95_lo_win']) > 0 and net(c['M_raw']) > 0:
        return '3 기움', [k for k, v in c2.items() if not v]
    if c['ci95_lo_win'] > 0:
        return '4 비용 전에는 양(+), 비용 뒤 구분 안 됨', []
    if net(c['ci95_hi_win']) < 0:
        return '5 비용 뒤 음(-), 비용 전 구분 안 됨', []
    if d['d95_lo_win'] > 0:
        return '6 대조보다는 나음, 유니버스 대비로는 구분 안 됨', []
    return '7 근거 없음', []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('db')
    ap.add_argument('--pilots', default='P1')
    a = ap.parse_args()
    if a.pilots.strip().upper() != 'P1':
        sys.exit('이 스크립트는 P1 만 돌린다(P2 는 사용자 확인 전).')
    os.makedirs(OUT, exist_ok=True)
    log('r01_recompute  DB=%s  pilots=P1  numpy %s pandas %s' % (a.db, np.__version__, pd.__version__))

    D, syms, C, V, pre, allsym = load_prices(a.db)
    first = first_listing(a.db)
    ue = ue_population(a.db, allsym)
    log('listing_daily 에 없는 시세 종목 %d개 · UE 모집단 티커 %d개(시세 행렬 안 %d개)' % (
        sum(1 for s in syms if s not in first), len(ue), sum(1 for s in syms if s in ue)))
    P = Panel(D, syms, C, V, first, ue)

    con = ro(a.db, 'us_market.db')
    spx = dict(con.execute("select date, close from market_daily where series = 'SPX'").fetchall())
    con.close()
    sp = pd.Series([spx.get(d, np.nan) for d in D], index=D, dtype=float)
    miss = [d for d in D if d >= START and not (sp[d] > 0)]
    log('SPX: D(>=20231101) 중 값 없는 날 %d개 %s' % (len(miss), miss[:5]))
    spv = sp.ffill().to_numpy()
    P.spx_ret = lambda i, h: spv[i + h] / spv[i] - 1

    # ---- 90% 점검 (§1 기간)
    i0 = P.didx[START]
    g0 = i0 - 1
    a0 = P.a20(g0)
    base = P.bar[g0] & (np.nan_to_num(C[g0]) >= 5) & (np.nan_to_num(a0) >= 1_000_000)
    cov = P.bar[g0 - 20][base].mean()
    parts = []
    presym = np.array([s in pre for s in syms])
    for dd in (START, '20240801'):
        ok, _ = P.guard(P.didx[dd])
        parts.append('%s G 통과 %d · 20230713 전 봉 있는 비율 %.2f%%' % (dd, ok.sum(), 100 * presym[ok].mean()))
    cov_line = '90%% 점검: 판정일 %s 분모 %d종목 중 %s 에 봉이 있는 비율 %.2f%% | %s' % (
        D[g0], base.sum(), D[g0 - 20], 100 * cov, ' | '.join(parts))
    log(cov_line)
    if cov < 0.90:
        log('90% 미만 — 멈춤')
        open(os.path.join(OUT, 'r_run_log.txt'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')
        sys.exit(2)

    p1s, c1s = insider_signals(a.db)
    p1 = to_events(p1s, P, 'P1')
    c1 = to_events(c1s, P, 'C1')
    log('P1 진입일 %s~%s · C1 진입일 %s~%s' % (p1['entry'].min(), p1['entry'].max(), c1['entry'].min(), c1['entry'].max()))

    cells, mon = [], []
    mm = {}
    for name, df in (('P1', p1), ('C1', c1)):
        for h in HS:
            mm[(name, h)] = cell_stats(df, h, name, cells, mon)
    for h in HS:
        diff_stats(mm[('P1', h)], mm[('C1', h)], 'P1-C1|h%d' % h, cells)

    cd = pd.DataFrame(cells, columns=['cell', 'stat', 'value'])
    cd.to_csv(os.path.join(OUT, 'r_cells.csv'), index=False, encoding='utf-8')
    pd.DataFrame(mon, columns=['cell', 'month', 'n_m', 'xbar_raw', 'xbar_win']).to_csv(
        os.path.join(OUT, 'r_monthly.csv'), index=False, encoding='utf-8')
    p1.drop(columns=['i']).to_csv(os.path.join(OUT, 'r_events_P1.csv'), index=False, encoding='utf-8')

    get = lambda cell: {k: v for c, k, v in cells if c == cell}
    for h in HS:
        c = get('P1|h%d' % h); d = get('P1-C1|h%d' % h); k = get('C1|h%d' % h)
        v, missing = verdict(c, d)
        tags = []
        if v[0] in '234':
            if (c['ci95_lo_M10_win'] - COST <= 0 <= c['ci95_hi_M10_win'] - COST) or \
               (c['ci95_lo_ME_win'] - COST <= 0 <= c['ci95_hi_ME_win'] - COST):
                tags.append('규모/모집단 구성 효과와 구분 안 됨')
            if (c['b6_hi_win'] - c['b6_lo_win']) > 1.2 * (c['ci95_hi_win'] - c['ci95_lo_win']):
                tags.append('달 사이 겹침 영향')
        log('--- P1|h%d: 사건 %d · 달 %d (빠진 달 %s)' % (h, c['n_events'], c['n_months'], c['dropped_months'] or '없음'))
        log('    M_win %+.4f%%p 95%% [%+.4f, %+.4f] 보정 [%+.4f, %+.4f] | M_raw %+.4f 95%% [%+.4f, %+.4f]' % (
            100 * c['M_win'], 100 * c['ci95_lo_win'], 100 * c['ci95_hi_win'], 100 * c['bonf_lo_win'],
            100 * c['bonf_hi_win'], 100 * c['M_raw'], 100 * c['ci95_lo_raw'], 100 * c['ci95_hi_raw']))
        log('    M10_win %+.4f [%+.4f, %+.4f] · ME_win %+.4f [%+.4f, %+.4f] · 연도(win) %+.4f / %+.4f / %+.4f' % (
            100 * c['M10_win'], 100 * c['ci95_lo_M10_win'], 100 * c['ci95_hi_M10_win'], 100 * c['ME_win'],
            100 * c['ci95_lo_ME_win'], 100 * c['ci95_hi_ME_win'], 100 * c['yr2324_win'], 100 * c['yr2025_win'], 100 * c['yr2026_win']))
        log('    C1 M_win %+.4f [%+.4f, %+.4f] (사건 %d · 달 %d) · P1-C1 win %+.4f 95%% [%+.4f, %+.4f] 보정 [%+.4f, %+.4f] 달 %d' % (
            100 * k['M_win'], 100 * k['ci95_lo_win'], 100 * k['ci95_hi_win'], k['n_events'], k['n_months'],
            100 * d['diff_win'], 100 * d['d95_lo_win'], 100 * d['d95_hi_win'], 100 * d['dbonf_lo_win'], 100 * d['dbonf_hi_win'], d['n_months']))
        log('    판정(§4, 윈저화 · U 대비 · 50bp): %s %s %s' % (v, ('빠진 조건: ' + ', '.join(missing)) if missing else '', ('꼬리표: ' + ', '.join(tags)) if tags else ''))
    log('전부 표본 안(in-sample) 측정. 윈저화 수익은 실제로 얻을 수 있는 수익이 아니다.')
    open(os.path.join(OUT, 'r_run_log.txt'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')


if __name__ == '__main__':
    main()
