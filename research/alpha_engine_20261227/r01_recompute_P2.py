# -*- coding: utf-8 -*-
"""독립 재계산 — SPEC.md(2026-12-27 확정본) 의 P2 (실적 공시 반응 뒤 지속) 만.
SPEC.md 와 정본 DB 만 보고 처음부터 구현. 조회 전용(mode=ro). 표본 안(in-sample) 1회 측정.
사용: python r01_recompute_P2.py <DB 폴더> --pilots P2
"""
import argparse, math, os, sqlite3, sys, datetime as dt
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd

HS = (20, 60)
SEED = 20261227
NB = 20000
COST = 0.005
START = '20231101'
CUT0 = '20230713'


def ro(path):
    return sqlite3.connect('file:' + path.replace('\\', '/') + '?mode=ro', uri=True)


def boot(vals, L=3, qs=(2.5, 97.5)):
    v = np.asarray(vals, float)
    n = len(v)
    if n == 0:
        return [float('nan')] * len(qs)
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0, n, size=(NB, math.ceil(n / L)))
    idx = ((starts[:, :, None] + np.arange(L)[None, None, :]) % n).reshape(NB, -1)[:, :n]
    means = v[idx].mean(axis=1)
    return [float(np.percentile(means, q)) for q in qs]


def acf(v, k):
    v = np.asarray(v, float)
    if len(v) <= k + 1:
        return float('nan')
    m = v.mean()
    den = ((v - m) ** 2).sum()
    return float(((v[:-k] - m) * (v[k:] - m)).sum() / den) if den > 0 else float('nan')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dbdir')
    ap.add_argument('--pilots', default='P2')
    a = ap.parse_args()
    if a.pilots != 'P2':
        sys.exit('이 스크립트는 P2 만 잰다')
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(here, 'out')
    os.makedirs(out, exist_ok=True)
    log = []

    def P(*x):
        s = ' '.join(str(i) for i in x)
        print(s)
        log.append(s)

    P('r01_recompute_P2 — 독립 재계산(P2), 표본 안 1회 측정, DB:', a.dbdir)

    # ---------- 시세 ----------
    c = ro(os.path.join(a.dbdir, 'us_ohlcv.db'))
    df = pd.read_sql_query("select symbol, date, close, volume from daily_ohlcv where date >= ?", c, params=(CUT0,))
    pre = set(r[0] for r in c.execute("select distinct symbol from daily_ohlcv where date < ?", (CUT0,)))
    allsym_ohlcv = set(r[0] for r in c.execute("select distinct symbol from daily_ohlcv"))
    c.close()
    cnt = df.groupby('date').size()
    D = sorted(cnt.index[cnt >= 0.1 * cnt.max()])
    P('거래일 수', len(D), '첫', D[0], '끝', D[-1], '빠진 날', sorted(set(cnt.index) - set(D)))
    df = df[df['date'].isin(set(D))]
    df = df[df['close'].notna() & (df['close'] > 0)]
    df['volume'] = df['volume'].fillna(0).astype(float)
    syms = sorted(df['symbol'].unique())
    T, S = len(D), len(syms)
    di = {d: i for i, d in enumerate(D)}
    si = {s: j for j, s in enumerate(syms)}
    ri = df['date'].map(di).values
    cj = df['symbol'].map(si).values
    C = np.full((T, S), np.nan)
    V = np.zeros((T, S))
    C[ri, cj] = df['close'].values
    V[ri, cj] = df['volume'].values
    del df
    has = ~np.isnan(C)
    P('행렬', T, 'x', S)

    # 20일 창(끝 = 그날) 봉 수 · 거래대금 평균
    def roll(x, w):
        cs = np.vstack([np.zeros((1, x.shape[1])), np.cumsum(x, axis=0)])
        lo = np.maximum(np.arange(T) + 1 - w, 0)
        return cs[np.arange(T) + 1] - cs[lo]

    dv = np.where(has, C * V, 0.0)
    n20 = roll(has.astype(float), 20)
    with np.errstate(invalid='ignore', divide='ignore'):
        a20 = roll(dv, 20) / n20          # 판정일 g 기준 A20

    # 목록 첫 등장일
    c = ro(os.path.join(a.dbdir, 'us_seed.db'))
    first = dict(c.execute("select symbol, min(date) from listing_daily group by symbol"))
    c.close()
    fdate = np.array([first.get(s, '') for s in syms])
    late = fdate > '20260712'          # 목록에 없는 종목('')은 False → 통과
    P('목록에 한 번도 없는 시세 종목 수(D 안 봉 있는 종목 기준)', int((fdate == '').sum()))
    Darr = np.array(D)

    # 가드 G[i] (진입일 i, 판정일 i-1), A20d[i] = a20[i-1]
    G = np.zeros((T, S), bool)
    with np.errstate(invalid='ignore', divide='ignore'):
        for i in range(1, T):
            g = i - 1
            ratio = C[i] / C[g]
            ok = has[g] & (C[g] >= 5) & (n20[g] >= 15) & (a20[g] >= 1e6)
            ok &= ~(late & (Darr[i] < fdate))
            ok &= has[i] & (ratio >= 0.2) & (ratio <= 5)
            G[i] = ok
    ff = pd.DataFrame(C).ffill().values   # 청산가: e 이하 마지막 봉(진입일 봉이 있으므로 항상 정의)

    # ---------- 90% 점검 ----------
    i0 = di[START]
    g0 = i0 - 1
    with np.errstate(invalid='ignore'):
        den = has[g0] & (C[g0] >= 5) & (a20[g0] >= 1e6)
    cov = float(has[g0 - 20][den].mean())
    presym = np.array([s in pre for s in syms])
    parts = []
    for dd in (START, '20240801'):
        k = di[dd]
        parts.append('%s G통과 %d · 20230713 전 봉 있는 비율 %.2f%%' % (dd, int(G[k].sum()), 100 * presym[G[k]].mean()))
    cov_line = '90%% 점검: 판정일 %s 분모 %d종목 중 %s(D[i(g)-20]) 봉 있는 비율 %.2f%% | %s' % (
        D[g0], int(den.sum()), D[g0 - 20], 100 * cov, ' | '.join(parts))
    P(cov_line)
    if cov < 0.9:
        P('90% 미만 — 멈춤')
        open(os.path.join(out, 'r_run_log_P2.txt'), 'w', encoding='utf-8').write('\n'.join(log) + '\n')
        sys.exit(1)

    # ---------- 실적 8-K 행 · 종목 붙이기 ----------
    c = ro(os.path.join(a.dbdir, 'us_fundamentals.db'))
    ct = pd.read_sql_query("select cik, ticker from cik_ticker", c)
    ee = pd.read_sql_query("select cik, accn, accepted, items from earnings_events where form = '8-K'", c)
    c.close()
    ee = ee[ee['items'].fillna('').map(lambda s: '2.02' in [t.strip() for t in s.split(',')])]
    P('8-K 2.02 행', len(ee))
    ncik_of_ticker = ct.groupby('ticker')['cik'].nunique()
    ct_in = ct[ct['ticker'].isin(allsym_ohlcv)]
    n_in = ct_in.groupby('cik')['ticker'].nunique()
    one = ct_in[ct_in['cik'].map(n_in) == 1]
    one = one[one['ticker'].map(ncik_of_ticker) == 1]
    cik2sym = dict(zip(one['cik'], one['ticker']))
    P('종목이 유일하게 붙는 CIK 수', len(cik2sym))
    ee['symbol'] = ee['cik'].map(cik2sym)
    P('  티커(시세에 있는 것) 없는 CIK 의 행', int((~ee['cik'].isin(set(ct_in['cik']))).sum()),
      '· 유일 조건 탈락 행', int((ee['symbol'].isna() & ee['cik'].isin(set(ct_in['cik']))).sum()))
    # UE 모집단: 유일하게 붙고 그 CIK 에 8-K 2.02 행이 하나 이상(날짜 조건 없음)
    ue_syms = set(ee['symbol'].dropna())
    UEm = np.array([s in ue_syms for s in syms])
    P('UE 모집단 종목 수(D 안 봉 있는 것)', int(UEm.sum()))
    ee = ee[ee['symbol'].notna() & ee['accepted'].notna() & (ee['accepted'] != '')].copy()
    ny = pd.to_datetime(ee['accepted'], utc=True).dt.tz_convert(ZoneInfo('America/New_York'))
    ee['a'] = ny.dt.strftime('%Y%m%d')
    ee['t'] = ny.dt.strftime('%H:%M:%S')
    ee = ee[ee['a'] >= D[0]]
    P('종목 붙고 a >= D[0] 인 행', len(ee))
    # R
    pos = np.searchsorted(Darr, ee['a'].values, side='left')
    inD = (pos < T) & (Darr[np.minimum(pos, T - 1)] == ee['a'].values)
    same = inD & (ee['t'].values < '16:00:00')
    nxt = np.searchsorted(Darr, ee['a'].values, side='right')
    iR = np.where(same, pos, nxt)
    ee['iR'] = iR
    ee = ee[ee['iR'] < T]
    ee = ee[ee['symbol'].isin(si)]
    ee['j'] = ee['symbol'].map(si).astype(int)
    ee = ee[ee['iR'] >= 1]
    ee = ee[has[ee['iR'].values, ee['j'].values] & has[ee['iR'].values - 1, ee['j'].values]]
    ee['R'] = Darr[ee['iR'].values]
    P('R 과 전날 봉이 있는 행', len(ee))
    ee = ee.sort_values(['R', 'accepted', 'accn'], kind='mergesort')
    lastR = {}
    keep = []
    for s, R in zip(ee['symbol'].values, ee['R'].values):
        Rd = dt.date(int(R[:4]), int(R[4:6]), int(R[6:]))
        p = lastR.get(s)
        if p is not None and (Rd - p).days <= 45:     # 같은 R(0일) 포함
            keep.append(False)
        else:
            keep.append(True)
            lastR[s] = Rd
    ee = ee[np.array(keep)].copy()
    P('중복 제거 뒤 신호', len(ee))

    # EAR · VR
    with np.errstate(invalid='ignore', divide='ignore'):
        ret1 = np.full((T, S), np.nan)
        ret1[1:] = C[1:] / C[:-1] - 1
    UR = np.array([ret1[i][G[i]].mean() if G[i].any() else np.nan for i in range(T)])
    iRv, jv = ee['iR'].values, ee['j'].values
    ee['EAR'] = ret1[iRv, jv] - UR[iRv]
    hv = has.astype(float)
    volb = np.where(has, V, 0.0)
    csn = np.vstack([np.zeros((1, S)), np.cumsum(hv, axis=0)])
    csv_ = np.vstack([np.zeros((1, S)), np.cumsum(volb, axis=0)])
    lo = np.maximum(iRv - 20, 0)
    nb = csn[iRv, jv] - csn[lo, jv]
    sv = csv_[iRv, jv] - csv_[lo, jv]
    with np.errstate(invalid='ignore', divide='ignore'):
        mv = sv / nb
        vr = np.where((nb >= 15) & (iRv >= 20) & (mv > 0), V[iRv, jv] / mv, np.nan)
    ee['VR'] = vr
    # 진입
    ee['id'] = ee['iR'] + 1
    ee = ee[ee['id'] < T]
    ee['d'] = Darr[ee['id'].values]
    n_before = len(ee)
    ee = ee[ee['d'] >= START]
    P('진입일 있는 신호', n_before, '· d >= 20231101', len(ee))
    ee = ee[G[ee['id'].values, ee['j'].values]].copy()
    P('가드 통과 사건(P2 전체)', len(ee), '첫 진입일', ee['d'].min(), '끝 진입일', ee['d'].max())
    ee['A20'] = a20[ee['id'].values - 1, ee['j'].values]

    # ---------- 비교군 · 수익 ----------
    c = ro(os.path.join(a.dbdir, 'us_market.db'))
    spx = dict(c.execute("select date, close from market_daily where series='SPX'"))
    c.close()
    spxv = np.array([spx.get(d, np.nan) for d in D], float)
    P('SPX 가 없는 거래일 수(D 안)', int(np.isnan(spxv).sum()))

    days = sorted(set(ee['id'].values))
    dec_of = {}
    for i in days:
        idx = np.where(G[i])[0]                       # 종목코드 오름차순
        order = np.argsort(a20[i - 1, idx], kind='stable')
        n = len(idx)
        dec = np.empty(n, int)
        dec[order] = (10 * np.arange(n)) // n
        dec_of[i] = (idx, dec)
    idv, jv = ee['id'].values, ee['j'].values
    edec = np.empty(len(ee), int)
    for k, (i, j) in enumerate(zip(idv, jv)):
        idx, dec = dec_of[i]
        edec[k] = dec[np.searchsorted(idx, j)]
    ee['decile'] = edec
    for h in HS:
        cols = {n_: np.full(len(ee), np.nan) for n_ in ('r', 'x', 'x10', 'xE', 'rw', 'xw', 'x10w', 'xEw', 'xspx')}
        for i in days:
            if i + h >= T:
                continue
            idx, dec = dec_of[i]
            r = ff[i + h, idx] / C[i, idx] - 1
            lo_, hi_ = np.percentile(r, [1, 99])
            rw = np.clip(r, lo_, hi_)
            uem = UEm[idx]
            m = np.where(idv == i)[0]
            p = np.searchsorted(idx, jv[m])
            for (rr, sfx) in ((r, ''), (rw, 'w')):
                U = rr.mean()
                U10 = np.array([rr[dec == q].mean() if (dec == q).any() else np.nan for q in range(10)])
                UE = rr[uem].mean() if uem.any() else np.nan
                cols['r' + sfx][m] = rr[p]
                cols['x' + sfx][m] = rr[p] - U
                cols['x10' + sfx][m] = rr[p] - U10[dec[p]]
                cols['xE' + sfx][m] = rr[p] - UE
            cols['xspx'][m] = r[p] - (spxv[i + h] / spxv[i] - 1)
        for n_, v in cols.items():
            ee['%s_h%d' % (n_, h)] = v

    ee['P2A'] = ee['EAR'] >= 0.05
    ee['P2B'] = ee['P2A'] & (ee['VR'] >= 3.0)
    ee['C2'] = ee['EAR'] < 0.05
    ee['MID'] = (ee['EAR'] >= -0.01) & (ee['EAR'] < 0.01)
    ee['month'] = ee['d'].str[:6]
    P('사건 수: P2-A %d · P2-B %d · C2 %d · MID %d · VR 없음 %d' % (
        ee['P2A'].sum(), ee['P2B'].sum(), ee['C2'].sum(), ee['MID'].sum(), ee['VR'].isna().sum()))
    ev = ee[['symbol', 'R', 'd', 'a', 't', 'accn', 'cik', 'EAR', 'VR', 'A20', 'decile', 'P2A', 'P2B', 'C2', 'MID'] +
            [c_ for c_ in ee.columns if c_.endswith('_h20') or c_.endswith('_h60')]].rename(columns={'d': 'entry'})
    ev.sort_values(['entry', 'symbol']).to_csv(os.path.join(out, 'r_events_P2.csv'), index=False)

    # ---------- 칸 ----------
    rows = []
    monthly = {}
    info = {}
    sets = [('P2-A', 'P2A'), ('P2-B', 'P2B'), ('C2', 'C2'), ('MID', 'MID')]
    for name, col in sets:
        for h in HS:
            cell = '%s|h%d' % (name, h)
            e = ee[ee[col] & ee['r_h%d' % h].notna()]
            nm = e.groupby('month').size()
            keepm = sorted(nm.index[nm >= 5])
            dropped = sorted(nm.index[nm < 5])
            e = e[e['month'].isin(keepm)]
            g = e.groupby('month')
            mm = pd.DataFrame({k: g['%s_h%d' % (k, h)].mean() for k in ('x', 'xw', 'x10', 'x10w', 'xE', 'xEw', 'xspx')}).loc[keepm]
            mm['n'] = g.size()
            monthly[cell] = mm
            xw, xr = mm['xw'].values, mm['x'].values
            st = {}
            st['n_events'] = len(e)
            st['n_months'] = len(keepm)
            st['dropped_months'] = ';'.join(dropped)
            st['M_raw'] = xr.mean(); st['M_win'] = xw.mean()
            st['M10_win'] = mm['x10w'].mean(); st['ME_win'] = mm['xEw'].mean()
            st['M10_raw'] = mm['x10'].mean(); st['ME_raw'] = mm['xE'].mean()
            st['pooled_raw'] = e['x_h%d' % h].mean(); st['pooled_win'] = e['xw_h%d' % h].mean()
            st['hit_raw'] = float((e['x_h%d' % h] > 0).mean()); st['median_raw'] = e['x_h%d' % h].median()
            st['spx_raw'] = mm['xspx'].mean()
            st['spx_pooled_raw'] = e['xspx_h%d' % h].mean()
            st['ci95_lo_win'], st['ci95_hi_win'], st['bonf_lo_win'], st['bonf_hi_win'] = boot(xw, 3, (2.5, 97.5, 0.41667, 99.58333))
            st['ci95_lo_raw'], st['ci95_hi_raw'] = boot(xr)
            st['ci95_lo_M10_win'], st['ci95_hi_M10_win'] = boot(mm['x10w'].values)
            st['ci95_lo_ME_win'], st['ci95_hi_ME_win'] = boot(mm['xEw'].values)
            st['b1_lo_win'], st['b1_hi_win'] = boot(xw, 1)
            st['b6_lo_win'], st['b6_hi_win'] = boot(xw, 6)
            yrs = np.array([m[:4] for m in keepm])
            for lab, ys in (('yr2324', ('2023', '2024')), ('yr2025', ('2025',)), ('yr2026', ('2026',))):
                msk = np.isin(yrs, ys)
                st[lab + '_win'] = xw[msk].mean() if msk.any() else float('nan')
                st[lab + '_raw'] = xr[msk].mean() if msk.any() else float('nan')
                st[lab + '_n_months'] = int(msk.sum())
            st['ac1_win'] = acf(xw, 1); st['ac2_win'] = acf(xw, 2); st['ac3_win'] = acf(xw, 3)
            st['ac1_win_pearson'] = float(np.corrcoef(xw[:-1], xw[1:])[0, 1]) if len(xw) > 2 else float('nan')
            st['net25_M_win'] = st['M_win'] - 0.0025; st['net50_M_win'] = st['M_win'] - COST
            st['net50_M_raw'] = st['M_raw'] - COST
            pd_ = e.groupby('d').size()
            st['events_per_day_median'] = float(pd_.median()); st['events_per_day_p90'] = float(np.percentile(pd_, 90)); st['events_per_day_max'] = int(pd_.max())
            st['first_entry'] = e['d'].min(); st['last_entry'] = e['d'].max()
            info[cell] = st
            for k, v in st.items():
                rows.append((cell, k, v))
    diffs = {}
    for A in ('P2-A', 'P2-B'):
        for B in ('C2', 'MID'):
            for h in HS:
                ma, mb = monthly['%s|h%d' % (A, h)], monthly['%s|h%d' % (B, h)]
                common = sorted(set(ma.index) & set(mb.index))
                dw = (ma.loc[common, 'xw'] - mb.loc[common, 'xw']).values
                dr = (ma.loc[common, 'x'] - mb.loc[common, 'x']).values
                cell = '%s-%s|h%d' % (A, B, h)
                st = {'diff_win': dw.mean(), 'diff_raw': dr.mean(), 'n_months': len(common)}
                st['d95_lo_win'], st['d95_hi_win'], st['dbonf_lo_win'], st['dbonf_hi_win'] = boot(dw, 3, (2.5, 97.5, 0.41667, 99.58333))
                diffs[cell] = st
                for k, v in st.items():
                    rows.append((cell, k, v))
    with open(os.path.join(out, 'r_cells_P2.csv'), 'w', encoding='utf-8', newline='') as f:
        f.write('cell,stat,value\n')
        for cell, k, v in rows:
            f.write('%s,%s,%s\n' % (cell, k, repr(float(v)) if isinstance(v, (float, np.floating)) else v))

    # ---------- 보고 · 판정(§4) ----------
    pc = lambda v: '%+.3f' % (100 * v)
    P('')
    P('칸별 값(%p, 비용 0, U 대비; 윈저화 먼저 · 원 수익 병기; 표본 안)')
    for cell, st in info.items():
        P('%-9s 사건 %5d 달 %2d(빠진 달: %s) | M_win %s 95%% [%s, %s] 보정 [%s, %s] | M_raw %s [%s, %s] | M10_win %s [%s, %s] ME_win %s [%s, %s] | 풀 win %s raw %s 적중 %.3f 중앙 %s SPX대비 %s | 연도(win) 23-24 %s(%d) 25 %s(%d) 26 %s(%d) | b1 [%s, %s] b6 [%s, %s] ac1 %.2f' % (
            cell, st['n_events'], st['n_months'], st['dropped_months'] or '없음', pc(st['M_win']), pc(st['ci95_lo_win']), pc(st['ci95_hi_win']),
            pc(st['bonf_lo_win']), pc(st['bonf_hi_win']), pc(st['M_raw']), pc(st['ci95_lo_raw']), pc(st['ci95_hi_raw']),
            pc(st['M10_win']), pc(st['ci95_lo_M10_win']), pc(st['ci95_hi_M10_win']), pc(st['ME_win']), pc(st['ci95_lo_ME_win']), pc(st['ci95_hi_ME_win']),
            pc(st['pooled_win']), pc(st['pooled_raw']), st['hit_raw'], pc(st['median_raw']), pc(st['spx_raw']),
            pc(st['yr2324_win']), st['yr2324_n_months'], pc(st['yr2025_win']), st['yr2025_n_months'], pc(st['yr2026_win']), st['yr2026_n_months'],
            pc(st['b1_lo_win']), pc(st['b1_hi_win']), pc(st['b6_lo_win']), pc(st['b6_hi_win']), st['ac1_win']))
    for cell, st in diffs.items():
        P('%-13s 달 %2d | 차이 win %s 95%% [%s, %s] 보정 [%s, %s] | raw %s' % (
            cell, st['n_months'], pc(st['diff_win']), pc(st['d95_lo_win']), pc(st['d95_hi_win']), pc(st['dbonf_lo_win']), pc(st['dbonf_hi_win']), pc(st['diff_raw'])))
    P('')
    P('판정(§4, 윈저화 판 · U 대비, 위에서부터 처음 맞는 것)')
    for A in ('P2-A', 'P2-B'):
        for h in HS:
            st = info['%s|h%d' % (A, h)]
            dC, dM = diffs['%s-C2|h%d' % (A, h)], diffs['%s-MID|h%d' % (A, h)]
            lo, hi = st['ci95_lo_win'], st['ci95_hi_win']
            raw_ok = st['M_raw'] - COST > 0
            ctrl = dC['d95_lo_win'] > 0 and dM['d95_lo_win'] > 0
            yrs_ok = all(st[k] - COST > 0 for k in ('yr2324_win', 'yr2025_win', 'yr2026_win'))
            miss = []
            if hi < 0:
                v = '1 해로움'
            elif st['bonf_lo_win'] - COST > 0 and raw_ok and ctrl and yrs_ok:
                v = '2 전방 기록 검토 대상'
            elif lo - COST > 0 and raw_ok:
                v = '3 기움'
                if not st['bonf_lo_win'] - COST > 0: miss.append('보정 하한')
                if not ctrl: miss.append('대조 차이(C2 %s, MID %s)' % (dC['d95_lo_win'] > 0, dM['d95_lo_win'] > 0))
                if not yrs_ok: miss.append('연도 묶음 순 평균')
            elif lo > 0:
                v = '4 비용 전에는 양(+), 비용 뒤 구분 안 됨'
            elif hi - COST < 0:
                v = '5 비용 뒤 음(-), 비용 전 구분 안 됨'
            elif dC['d95_lo_win'] > 0 or dM['d95_lo_win'] > 0:
                v = '6 대조보다는 나음, 유니버스 대비로는 구분 안 됨 (C2 하한>0 %s 보정 %s / MID 하한>0 %s 보정 %s)' % (
                    dC['d95_lo_win'] > 0, pc(dC['dbonf_lo_win']), dM['d95_lo_win'] > 0, pc(dM['dbonf_lo_win']))
            else:
                v = '7 근거 없음'
            tags = []
            if v[0] in '234':
                if st['ci95_lo_M10_win'] - COST <= 0 or st['ci95_lo_ME_win'] - COST <= 0:
                    tags.append('규모/모집단 구성 효과와 구분 안 됨')
                if (st['b6_hi_win'] - st['b6_lo_win']) > 1.2 * (hi - lo):
                    tags.append('달 사이 겹침 영향')
                raw_pass = st['ci95_lo_raw'] - COST > 0
                win_pass = lo - COST > 0
                if raw_pass != win_pass:
                    tags.append('원만 통과' if raw_pass else '윈저화만 통과')
            P('%s|h%d → %s%s%s' % (A, h, v, (' · 2 에서 빠진 조건: ' + ', '.join(miss)) if miss else '', (' · 꼬리표: ' + ' / '.join(tags)) if tags else ''))
            rows.append(('%s|h%d' % (A, h), 'verdict', v))
    open(os.path.join(out, 'r_run_log_P2.txt'), 'w', encoding='utf-8').write('\n'.join(log) + '\n')


if __name__ == '__main__':
    main()
