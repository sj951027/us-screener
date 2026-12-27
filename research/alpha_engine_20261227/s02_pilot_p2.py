# -*- coding: utf-8 -*-
"""s02_pilot_p2.py - SPEC.md(2026-12-27 확정본)의 P2(실적 공시 반응 뒤 지속) 1회 실측.

사용: python s02_pilot_p2.py <DB 폴더> --pilots P2 --out <out 폴더>
조회 전용(sqlite mode=ro). 표본 안(in-sample) 측정. 결과를 본 뒤 정의를 바꿔 다시 돌리지 않는다.
P1 은 이 스크립트가 다루지 않는다(공통 부분도 여기서 직접 구현).
"""
import argparse
import datetime as dt
import hashlib
import math
import os
import sqlite3
import sys
import time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

D_START = '20230713'
ENTRY_START = '20231101'
FIRST_SNAPSHOT = '20260712'
HS = (20, 60)
COST = 0.005
COST2 = 0.0025
SEED = 20261227
B_MAIN = 20000
B_PLACEBO = 2000
BONF_LO = 0.41667
BONF_HI = 99.58333
EAR_CUT = 0.05
VR_CUT = 3.0
MIN_NM = 5
N_PLACEBO = 200
PLACEBO_SEED = 20261228

LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    print(s, flush=True)
    LOG.append(s)


def ro(path):
    p = os.path.abspath(path).replace('\\', '/')
    return sqlite3.connect('file:' + p + '?mode=ro', uri=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 22), b''):
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------ bootstrap
def boot_means(x, block, B, seed=SEED):
    """SPEC §1 구간: 원형 블록 재표본. 호출마다 rng 를 새로 연다."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    rng = np.random.default_rng(seed)
    k = math.ceil(n / block)
    starts = rng.integers(0, n, size=(B, k))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % n
    idx = idx.reshape(B, -1)[:, :n]
    return x[idx].mean(axis=1)


def ci(x, block=3, B=B_MAIN, qs=(2.5, 97.5)):
    if len(x) == 0:
        return (np.nan,) * len(qs)
    bm = boot_means(x, block, B)
    return tuple(np.percentile(bm, list(qs)))


def acf(x, lag):
    x = np.asarray(x, dtype=float)
    if len(x) <= lag:
        return np.nan
    m = x.mean()
    den = ((x - m) ** 2).sum()
    if den == 0:
        return np.nan
    return ((x[:-lag] - m) * (x[lag:] - m)).sum() / den


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('db')
    ap.add_argument('--pilots', default='P2')
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    if args.pilots.strip().upper() != 'P2':
        sys.exit('이 스크립트는 P2 만 잰다(--pilots P2).')
    os.makedirs(args.out, exist_ok=True)
    t0 = time.time()
    here = os.path.dirname(os.path.abspath(__file__))
    log('s02_pilot_p2.py 실행', dt.datetime.now().isoformat(timespec='seconds'))
    log('표본 안(in-sample) 측정 · 비용 0 기준 값(소수) · 윈저화 수익은 실제 수익이 아니다')
    try:
        log('SPEC.md sha256', sha256(os.path.join(here, 'SPEC.md')))
    except OSError:
        pass
    for f in ('us_ohlcv.db', 'us_fundamentals.db', 'us_seed.db', 'us_market.db'):
        log('DB sha256', f, sha256(os.path.join(args.db, f)))

    # ---------------- 시세
    con = ro(os.path.join(args.db, 'us_ohlcv.db'))
    cnt = pd.read_sql("select date, count(*) n from daily_ohlcv where date >= ? group by date order by date",
                      con, params=(D_START,))
    mx = cnt['n'].max()
    D = cnt.loc[cnt['n'] >= 0.1 * mx, 'date'].tolist()
    dropped_dates = cnt.loc[cnt['n'] < 0.1 * mx, 'date'].tolist()
    T = len(D)
    log(f'거래일 D: {T}일 {D[0]}~{D[-1]} · 빠진 날짜 {dropped_dates} · 최대 행수 {mx}')
    all_syms = set(r[0] for r in con.execute("select distinct symbol from daily_ohlcv"))
    pre_syms = set(r[0] for r in con.execute(
        "select distinct symbol from daily_ohlcv where date < ? and close is not null and close > 0", (D_START,)))
    df = pd.read_sql("select symbol, date, close, volume from daily_ohlcv where date >= ?", con, params=(D_START,))
    con.close()
    dpos = {d: i for i, d in enumerate(D)}
    df = df[df['date'].isin(dpos)]
    df = df[df['close'].notna() & (df['close'] > 0)]
    syms = sorted(df['symbol'].unique())
    spos = {s: j for j, s in enumerate(syms)}
    N = len(syms)
    C = np.full((T, N), np.nan)
    V = np.full((T, N), np.nan)
    ii = df['date'].map(dpos).to_numpy()
    jj = df['symbol'].map(spos).to_numpy()
    C[ii, jj] = df['close'].to_numpy(dtype=float)
    V[ii, jj] = df['volume'].fillna(0).to_numpy(dtype=float)
    del df
    bar = ~np.isnan(C)
    log(f'봉 행렬 {T}x{N} · 봉 {int(bar.sum())}개 · daily_ohlcv 전체 종목 {len(all_syms)}개')

    # 이월 종가(청산가 P): d 에 봉이 있을 때 Cff[e] = (d, e] 의 마지막 봉, 없으면 close(d)
    Cff = pd.DataFrame(C).ffill().to_numpy()

    # A20 (g 기준 20거래일 창)
    barf = bar.astype(float)
    cv = np.where(bar, C * V, 0.0)
    cs_n = np.vstack([np.zeros((1, N)), np.cumsum(barf, axis=0)])
    cs_v = np.vstack([np.zeros((1, N)), np.cumsum(cv, axis=0)])
    vol0 = np.where(bar, V, 0.0)
    cs_vol = np.vstack([np.zeros((1, N)), np.cumsum(vol0, axis=0)])
    idx = np.arange(T)
    lo = np.maximum(idx - 19, 0)
    n20 = cs_n[idx + 1] - cs_n[lo]
    s20 = cs_v[idx + 1] - cs_v[lo]
    with np.errstate(invalid='ignore', divide='ignore'):
        A20 = np.where(n20 > 0, s20 / n20, np.nan)

    # 앵커 규칙 4: listing_daily 처음 나온 날
    con = ro(os.path.join(args.db, 'us_seed.db'))
    first = dict(con.execute("select symbol, min(date) from listing_daily group by symbol").fetchall())
    con.close()
    fdate = np.array([first.get(s, '') for s in syms])
    never_listed = int((fdate == '').sum())
    late = fdate > FIRST_SNAPSHOT
    Darr = np.array(D)
    log(f'listing_daily 에 한 번도 없는 시세 종목 {never_listed}개 · 처음 나온 날이 {FIRST_SNAPSHOT} 뒤인 종목 {int(late.sum())}개')

    # 가드 G[i] (진입일 D[i], 판정일 g = D[i-1])
    G = np.zeros((T, N), dtype=bool)
    with np.errstate(invalid='ignore', divide='ignore'):
        for i in range(1, T):
            g = i - 1
            ok = bar[g] & (C[g] >= 5) & (n20[g] >= 15) & (A20[g] >= 1_000_000)
            ok &= ~(late & (Darr[i] < fdate))
            ratio = C[i] / C[g]
            ok &= bar[i] & (ratio >= 0.2) & (ratio <= 5)
            G[i] = ok

    # ---------------- 90% 점검
    i0 = dpos[ENTRY_START]
    g0 = i0 - 1
    with np.errstate(invalid='ignore'):
        base = bar[g0] & (C[g0] >= 5) & (A20[g0] >= 1_000_000)
    cover = bar[g0 - 20][base].mean()
    is_pre = np.array([s in pre_syms for s in syms])
    parts = []
    for dd in (ENTRY_START, '20240801'):
        k = dpos[dd]
        parts.append(f'{dd}: G 통과 {int(G[k].sum())}종목 · {D_START} 전 봉 있는 비율 {is_pre[G[k]].mean():.4f}')
    log(f'[90% 점검] 첫 진입일 {D[i0]} 판정일 g={D[g0]}: close>=5 · 20일 평균 거래대금>=$1M 종목 {int(base.sum())}개 중 '
        f'D[i(g)-20]={D[g0 - 20]} 에 봉 있는 비율 {cover:.4%} | ' + ' | '.join(parts))
    if cover < 0.90:
        log('90% 미만 → 멈춘다')
        open(os.path.join(args.out, 'p_run_log_P2.txt'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')
        sys.exit(2)

    # ---------------- SPX
    con = ro(os.path.join(args.db, 'us_market.db'))
    spx_d = dict(con.execute("select date, close from market_daily where series='SPX'").fetchall())
    con.close()
    SPX = np.array([spx_d.get(d, np.nan) if spx_d.get(d) is not None else np.nan for d in D], dtype=float)
    log(f'SPX 가 없는 D 날짜 {int(np.isnan(SPX).sum())}일: {[D[i] for i in np.where(np.isnan(SPX))[0]]}')

    # ---------------- 실적 8-K, 종목 붙이기
    con = ro(os.path.join(args.db, 'us_fundamentals.db'))
    ee = pd.read_sql("select cik, accn, accepted, items from earnings_events where form='8-K'", con)
    ct = pd.read_sql("select cik, ticker from cik_ticker", con)
    con.close()
    has202 = ee['items'].fillna('').map(lambda s: '2.02' in [c.strip() for c in s.split(',')])
    ee = ee[has202].copy()
    log(f'8-K 2.02 행 {len(ee)}개 · CIK {ee["cik"].nunique()}개')
    tick_ncik = ct.groupby('ticker')['cik'].nunique()
    ct_in = ct[ct['ticker'].isin(all_syms)]
    n_in = ct_in.groupby('cik')['ticker'].nunique()
    one = ct_in[ct_in['cik'].map(n_in) == 1]
    one = one[one['ticker'].map(tick_ncik) == 1]
    cik2sym = dict(zip(one['cik'], one['ticker']))
    ciks_202 = set(ee['cik'])
    # UE 모집단: CIK 가 유일하게 붙고 그 CIK 에 8-K 2.02 행이 하나 이상 있는 종목
    e_syms = set(s for c, s in cik2sym.items() if c in ciks_202)
    isE = np.array([s in e_syms for s in syms])
    log(f'CIK 유일 대응 종목 {len(cik2sym)}개 · 그중 2.02 행 있는 종목(UE 모집단) {len(e_syms)}개 · 시세 행렬 안 {int(isE.sum())}개')

    ny = ZoneInfo('America/New_York')
    ts = pd.to_datetime(ee['accepted'], utc=True).dt.tz_convert(ny)
    ee['a'] = ts.dt.strftime('%Y%m%d')
    ee['t'] = ts.dt.strftime('%H:%M:%S')
    funnel = [('8-K 2.02 전체', len(ee))]
    ee = ee[ee['a'] >= D[0]].copy()
    funnel.append((f'a >= {D[0]}', len(ee)))
    n_notick = int((~ee['cik'].isin(set(ct_in['cik']))).sum())
    ee['symbol'] = ee['cik'].map(cik2sym)
    funnel.append(('  시세에 티커 없는 CIK', n_notick))
    ee = ee[ee['symbol'].notna()].copy()
    funnel.append(('종목 유일 대응', len(ee)))

    # 반응일 R
    Dnp = np.array(D)
    a = ee['a'].to_numpy()
    in_d = np.isin(a, Dnp)
    pos_right = np.searchsorted(Dnp, a, side='right')  # a 보다 뒤인 첫 거래일 위치
    pos_same = np.searchsorted(Dnp, a, side='left')
    early = in_d & (ee['t'].to_numpy() < '16:00:00')
    iR = np.where(early, pos_same, pos_right)
    ee['iR'] = iR
    ee = ee[ee['iR'] < T].copy()
    funnel.append(('R 이 D 안', len(ee)))
    ee['j'] = ee['symbol'].map(spos)
    ee = ee[ee['j'].notna()].copy()
    ee['j'] = ee['j'].astype(int)
    iR = ee['iR'].to_numpy()
    j = ee['j'].to_numpy()
    okbar = (iR >= 1) & bar[iR, j] & bar[np.maximum(iR - 1, 0), j]
    ee = ee[okbar].copy()
    funnel.append(('R 과 전날 봉 있음', len(ee)))

    # 중복 제거(신호 단위, 가드 · 기간 조건보다 먼저)
    ee['R'] = Dnp[ee['iR'].to_numpy()]
    ee = ee.sort_values(['R', 'accepted', 'accn'], kind='mergesort').reset_index(drop=True)
    Rdate = pd.to_datetime(ee['R'], format='%Y%m%d').to_numpy()
    last = {}
    keep = np.zeros(len(ee), dtype=bool)
    symv = ee['symbol'].to_numpy()
    for k in range(len(ee)):
        s = symv[k]
        r = Rdate[k]
        p = last.get(s)
        if p is not None and (r - p) <= np.timedelta64(45, 'D'):
            continue
        keep[k] = True
        last[s] = r
    ee = ee[keep].copy()
    funnel.append(('45일 중복 제거 뒤', len(ee)))

    # EAR · VR · 진입일
    iR = ee['iR'].to_numpy()
    j = ee['j'].to_numpy()
    with np.errstate(invalid='ignore', divide='ignore'):
        R1 = C[1:] / C[:-1] - 1
    UR = np.full(T, np.nan)
    for i in range(1, T):
        if G[i].any():
            UR[i] = R1[i - 1][G[i]].mean()
    ee['ret1'] = C[iR, j] / C[iR - 1, j] - 1
    ee['UR'] = UR[iR]
    ee['EAR'] = ee['ret1'] - ee['UR']
    lo20 = np.maximum(iR - 20, 0)
    nb = cs_n[iR, j] - cs_n[lo20, j]
    sv = cs_vol[iR, j] - cs_vol[lo20, j]
    with np.errstate(invalid='ignore', divide='ignore'):
        den = np.where(nb >= 15, sv / np.where(nb > 0, nb, np.nan), np.nan)
        vr = np.where((den > 0), V[iR, j] / den, np.nan)
    ee['VR'] = vr
    ee['id'] = iR + 1
    ee = ee[ee['id'] < T].copy()
    funnel.append(('진입일이 D 안', len(ee)))
    ee['d'] = Dnp[ee['id'].to_numpy()]
    ee = ee[ee['d'] >= ENTRY_START].copy()
    funnel.append((f'진입일 >= {ENTRY_START}', len(ee)))
    ee = ee[G[ee['id'].to_numpy(), ee['j'].to_numpy()]].copy()
    funnel.append(('G(s,d) 통과 = P2 사건 전체', len(ee)))
    ee = ee[ee['EAR'].notna()].copy()
    funnel.append(('EAR 있음', len(ee)))
    for nm, v in funnel:
        log(f'[건수] {nm}: {v}')

    ee['P2A'] = ee['EAR'] >= EAR_CUT
    ee['P2B'] = ee['P2A'] & (ee['VR'] >= VR_CUT)
    ee['C2'] = ee['EAR'] < EAR_CUT
    ee['MID'] = (ee['EAR'] >= -0.01) & (ee['EAR'] < 0.01)
    log(f'[건수] P2-A {int(ee.P2A.sum())} · P2-B {int(ee.P2B.sum())} · C2 {int(ee.C2.sum())} · MID {int(ee.MID.sum())} '
        f'· VR 없음 {int(ee.VR.isna().sum())} · 사건 중 VR>=3 비율 {float((ee.VR >= VR_CUT).mean()):.4f}')
    log(f'첫 진입일 {ee.d.min()} · 끝 진입일 {ee.d.max()} · 진입일 수 {ee.d.nunique()} · 종목 {ee.symbol.nunique()}')

    # ---------------- 날짜별 비교군
    day = {}  # (i,h) -> dict
    ent_days = sorted(ee['id'].unique())
    rank_cache = {}
    for i in ent_days:
        p = np.where(G[i])[0]  # 종목코드 오름차순
        a20 = A20[i - 1, p]
        order = np.lexsort((p, a20))
        rank = np.empty(len(p), dtype=int)
        rank[order] = np.arange(len(p))
        dec = (10 * rank) // len(p)
        rank_cache[i] = (p, a20, dec)
        for h in HS:
            if i + h >= T:
                continue
            r = Cff[i + h, p] / C[i, p] - 1
            q1, q99 = np.percentile(r, [1, 99])
            rw = np.clip(r, q1, q99)
            e = isE[p]
            cntd = np.bincount(dec, minlength=10)
            day[(i, h)] = dict(
                r=r, rw=rw, U=r.mean(), Uw=rw.mean(),
                U10=np.bincount(dec, weights=r, minlength=10) / cntd,
                U10w=np.bincount(dec, weights=rw, minlength=10) / cntd,
                UE=r[e].mean(), UEw=rw[e].mean(), q1=q1, q99=q99)

    # ---------------- 사건별 값
    ee = ee.sort_values(['d', 'symbol']).reset_index(drop=True)
    idv = ee['id'].to_numpy()
    jv = ee['j'].to_numpy()
    a20e = np.empty(len(ee))
    dece = np.empty(len(ee), dtype=int)
    liqhi = np.empty(len(ee), dtype=bool)
    loc = np.empty(len(ee), dtype=int)
    for k in range(len(ee)):
        p, a20, dec = rank_cache[idv[k]]
        q = np.searchsorted(p, jv[k])
        loc[k] = q
        a20e[k] = a20[q]
        dece[k] = dec[q]
        liqhi[k] = a20[q] >= np.median(a20)
    ee['A20'] = a20e
    ee['decile'] = dece
    ee['liq_hi'] = liqhi
    for h in HS:
        cols = {c: np.full(len(ee), np.nan) for c in
                ('r', 'x', 'xw', 'x10', 'x10w', 'xE', 'xEw', 'rw', 'xspx')}
        for k in range(len(ee)):
            i = idv[k]
            dd = day.get((i, h))
            if dd is None:
                continue
            q = loc[k]
            r = dd['r'][q]
            rw = dd['rw'][q]
            cols['r'][k] = r
            cols['rw'][k] = rw
            cols['x'][k] = r - dd['U']
            cols['xw'][k] = rw - dd['Uw']
            cols['x10'][k] = r - dd['U10'][dece[k]]
            cols['x10w'][k] = rw - dd['U10w'][dece[k]]
            cols['xE'][k] = r - dd['UE']
            cols['xEw'][k] = rw - dd['UEw']
            cols['xspx'][k] = r - (SPX[i + h] / SPX[i] - 1)
        for c, v in cols.items():
            ee[f'{c}_h{h}'] = v
    ee['month'] = ee['d'].str[:6]
    ee['year'] = ee['d'].str[:4]
    ee['quarter'] = ee['year'] + 'Q' + ((ee['d'].str[4:6].astype(int) - 1) // 3 + 1).astype(str)

    out_cols = ['symbol', 'cik', 'accn', 'accepted', 'a', 't', 'R', 'd', 'EAR', 'VR', 'ret1', 'UR', 'A20', 'decile',
                'liq_hi', 'P2A', 'P2B', 'C2', 'MID']
    for h in HS:
        out_cols += [f'{c}_h{h}' for c in ('r', 'x', 'xw', 'x10', 'x10w', 'xE', 'xEw', 'xspx')]
    ee[out_cols].to_csv(os.path.join(args.out, 'p_events_P2.csv'), index=False, float_format='%.12g')

    # ---------------- 칸 통계
    cells_rows = []
    shape_rows = []
    monthly_rows = []

    def month_table(sub, h, cols):
        """그 h 에서 수익이 정의되는 사건 → 달별 평균. n_m < 5 인 달은 뺀다."""
        s = sub[sub[f'x_h{h}'].notna()]
        g = s.groupby('month')
        mt = g[[f'{c}_h{h}' for c in cols]].mean()
        mt.columns = cols
        mt['n'] = g.size()
        mt = mt.sort_index()
        kept = mt[mt['n'] >= MIN_NM]
        dropped = mt[mt['n'] < MIN_NM]
        s_kept = s[s['month'].isin(kept.index)]
        return s_kept, kept, dropped

    def full_stats(name, sub, h, record_monthly=True):
        cell = f'{name}|h{h}'
        s, kept, dropped = month_table(sub, h, ['x', 'xw', 'x10w', 'xEw', 'x10', 'xE', 'xspx'])
        st = {}
        st['n_events'] = len(s)
        st['n_months'] = len(kept)
        st['dropped_months'] = ';'.join(dropped.index) if len(dropped) else ''
        if record_monthly:
            for m, row in pd.concat([kept, dropped]).sort_index().iterrows():
                monthly_rows.append((cell, m, int(row['n']), row['x'], row['xw'], int(row['n'] >= MIN_NM)))
        if len(kept) == 0:
            return st, kept
        xm, xw = kept['x'].to_numpy(), kept['xw'].to_numpy()
        st['M_raw'] = xm.mean()
        st['M_win'] = xw.mean()
        st['M10_win'] = kept['x10w'].mean()
        st['ME_win'] = kept['xEw'].mean()
        st['pooled_raw'] = s[f'x_h{h}'].mean()
        st['pooled_win'] = s[f'xw_h{h}'].mean()
        st['hit_raw'] = float((s[f'x_h{h}'] > 0).mean())
        st['median_raw'] = s[f'x_h{h}'].median()
        st['spx_raw'] = kept['xspx'].mean()
        st['ci95_lo_win'], st['ci95_hi_win'], st['bonf_lo_win'], st['bonf_hi_win'] = \
            ci(xw, qs=(2.5, 97.5, BONF_LO, BONF_HI))
        st['ci95_lo_raw'], st['ci95_hi_raw'] = ci(xm)
        st['ci95_lo_M10_win'], st['ci95_hi_M10_win'] = ci(kept['x10w'].to_numpy())
        st['ci95_lo_ME_win'], st['ci95_hi_ME_win'] = ci(kept['xEw'].to_numpy())
        st['b1_lo_win'], st['b1_hi_win'] = ci(xw, block=1)
        st['b6_lo_win'], st['b6_hi_win'] = ci(xw, block=6)
        yr = pd.Series(kept.index.str[:4], index=kept.index)
        grp = {'yr2324': yr.isin(['2023', '2024']), 'yr2025': yr == '2025', 'yr2026': yr == '2026'}
        for kname, msk in grp.items():
            st[f'{kname}_win'] = kept.loc[msk.to_numpy(), 'xw'].mean() if msk.any() else np.nan
        st['ac1_win'] = acf(xw, 1)
        # ---- 병기(모양 파일로)
        extra = {}
        for kname, msk in grp.items():
            extra[f'{kname}_n_months'] = int(msk.sum())
            extra[f'{kname}_raw'] = kept.loc[msk.to_numpy(), 'x'].mean() if msk.any() else np.nan
        extra['ac2_win'] = acf(xw, 2)
        extra['ac3_win'] = acf(xw, 3)
        extra['ac1_raw'] = acf(xm, 1)
        extra['ac1_win_pearson'] = float(np.corrcoef(xw[:-1], xw[1:])[0, 1]) if len(xw) > 2 else np.nan
        extra['M10_raw'] = kept['x10'].mean()
        extra['ME_raw'] = kept['xE'].mean()
        extra['bonf_lo_raw'], extra['bonf_hi_raw'] = ci(xm, qs=(BONF_LO, BONF_HI))
        extra['b1_lo_raw'], extra['b1_hi_raw'] = ci(xm, block=1)
        extra['b6_lo_raw'], extra['b6_hi_raw'] = ci(xm, block=6)
        extra['net50_M_win'] = st['M_win'] - COST
        extra['net50_M_raw'] = st['M_raw'] - COST
        extra['net25_M_win'] = st['M_win'] - COST2
        extra['net25_M_raw'] = st['M_raw'] - COST2
        extra['net50_ci95_lo_win'] = st['ci95_lo_win'] - COST
        extra['net50_ci95_hi_win'] = st['ci95_hi_win'] - COST
        extra['net50_bonf_lo_win'] = st['bonf_lo_win'] - COST
        extra['net50_M10_win'] = st['M10_win'] - COST
        extra['net50_ME_win'] = st['ME_win'] - COST
        extra['hit_win'] = float((s[f'xw_h{h}'] > 0).mean())
        extra['median_win'] = s[f'xw_h{h}'].median()
        extra['spx_pooled_raw'] = s[f'xspx_h{h}'].mean()
        extra['spx_n_events'] = int(s[f'xspx_h{h}'].notna().sum())
        extra['mean_r_raw_pooled'] = s[f'r_h{h}'].mean()
        per_day = s.groupby('d').size()
        extra['events_per_day_median'] = float(per_day.median())
        extra['events_per_day_p90'] = float(np.percentile(per_day.to_numpy(), 90))
        extra['events_per_day_max'] = int(per_day.max())
        extra['n_entry_days'] = int(len(per_day))
        extra['first_entry'] = s['d'].min()
        extra['last_entry'] = s['d'].max()
        extra['first_month'] = kept.index[0]
        extra['last_month'] = kept.index[-1]
        extra['n_m_min'] = int(kept['n'].min())
        extra['n_m_max'] = int(kept['n'].max())
        extra['sign_flip_M_vs_pooled_win'] = int(np.sign(st['M_win']) != np.sign(st['pooled_win']))
        extra['sign_flip_M_vs_pooled_raw'] = int(np.sign(st['M_raw']) != np.sign(st['pooled_raw']))
        # 달력 분기 묶음
        qg = s.groupby('quarter')
        extra['quarter_mean_win'] = qg[f'xw_h{h}'].mean().mean()
        extra['quarter_mean_raw'] = qg[f'x_h{h}'].mean().mean()
        extra['n_quarters'] = int(qg.ngroups)
        for kk, vv in extra.items():
            shape_rows.append((cell, kk, vv))
        return st, kept

    def brief_stats(name, sub, h):
        """모양 칸: 판정 없음, M 과 95% 구간."""
        cell = f'{name}|h{h}'
        s, kept, dropped = month_table(sub, h, ['x', 'xw'])
        shape_rows.append((cell, 'n_events', len(s)))
        shape_rows.append((cell, 'n_months', len(kept)))
        shape_rows.append((cell, 'dropped_months', ';'.join(dropped.index)))
        for m, row in pd.concat([kept, dropped]).sort_index().iterrows():
            monthly_rows.append((cell, m, int(row['n']), row['x'], row['xw'], int(row['n'] >= MIN_NM)))
        if len(kept) == 0:
            return None
        xw, xm = kept['xw'].to_numpy(), kept['x'].to_numpy()
        l, u = ci(xw)
        lr, ur = ci(xm)
        vals = dict(M_win=xw.mean(), M_raw=xm.mean(), ci95_lo_win=l, ci95_hi_win=u, ci95_lo_raw=lr, ci95_hi_raw=ur,
                    pooled_win=s[f'xw_h{h}'].mean(), pooled_raw=s[f'x_h{h}'].mean(),
                    sign_flip_M_vs_pooled_win=int(np.sign(xw.mean()) != np.sign(s[f'xw_h{h}'].mean())))
        for kk, vv in vals.items():
            shape_rows.append((cell, kk, vv))
        return kept

    def diff_stats(na, ka, nb_, kb, h):
        cell = f'{na}-{nb_}|h{h}'
        common = ka.index.intersection(kb.index)
        dw = (ka.loc[common, 'xw'] - kb.loc[common, 'xw']).to_numpy()
        dr = (ka.loc[common, 'x'] - kb.loc[common, 'x']).to_numpy()
        st = dict(diff_win=dw.mean(), diff_raw=dr.mean())
        st['d95_lo_win'], st['d95_hi_win'], st['dbonf_lo_win'], st['dbonf_hi_win'] = \
            ci(dw, qs=(2.5, 97.5, BONF_LO, BONF_HI))
        st['n_months'] = len(common)
        for kk, vv in st.items():
            cells_rows.append((cell, kk, vv))
        l, u = ci(dr)
        shape_rows.append((cell, 'd95_lo_raw', l))
        shape_rows.append((cell, 'd95_hi_raw', u))
        return st

    sets = {'P2A': ee[ee.P2A], 'P2B': ee[ee.P2B], 'C2': ee[ee.C2], 'MID': ee[ee.MID]}
    STATS = {}
    KEPT = {}
    DIFF = {}
    for h in HS:
        for nm, sub in sets.items():
            st, kept = full_stats(nm, sub, h)
            STATS[(nm, h)] = st
            KEPT[(nm, h)] = kept
            for kk, vv in st.items():
                cells_rows.append((f'{nm}|h{h}', kk, vv))
        for a_ in ('P2A', 'P2B'):
            for b_ in ('C2', 'MID'):
                DIFF[(a_, b_, h)] = diff_stats(a_, KEPT[(a_, h)], b_, KEPT[(b_, h)], h)

        # ---- 모양 칸
        bins = [('EAR_lt_m5', ee.EAR < -0.05), ('EAR_m5_m1', (ee.EAR >= -0.05) & (ee.EAR < -0.01)),
                ('EAR_m1_p1', (ee.EAR >= -0.01) & (ee.EAR < 0.01)), ('EAR_p1_p5', (ee.EAR >= 0.01) & (ee.EAR < 0.05)),
                ('EAR_ge_p5', ee.EAR >= 0.05)]
        for nm, msk in bins:
            brief_stats(nm, ee[msk], h)
        brief_stats('P2A.VR_lt3', ee[ee.P2A & (ee.VR < VR_CUT)], h)
        brief_stats('P2A.VR_ge3', ee[ee.P2A & (ee.VR >= VR_CUT)], h)
        brief_stats('P2A.VR_none', ee[ee.P2A & ee.VR.isna()], h)
        pa = ee[ee.P2A].sort_values(['d', 'A20', 'symbol'], ascending=[True, False, True])
        brief_stats('P2A.cap5', pa.groupby('d').head(5), h)
        for nm in ('P2A', 'P2B'):
            brief_stats(f'{nm}.liq_hi', sets[nm][sets[nm].liq_hi], h)
            brief_stats(f'{nm}.liq_lo', sets[nm][~sets[nm].liq_hi], h)
        brief_stats('ALL_P2', ee, h)

    # ---------------- 판정(§4)
    verdict_rows = []
    names = {1: '1 해로움', 2: '2 전방 기록 검토 대상', 3: '3 기움', 4: '4 비용 전에는 양(+), 비용 뒤 구분 안 됨',
             5: '5 비용 뒤 음(-), 비용 전 구분 안 됨', 6: '6 대조보다는 나음, 유니버스 대비로는 구분 안 됨', 7: '7 근거 없음'}
    for nm in ('P2A', 'P2B'):
        for h in HS:
            st = STATS[(nm, h)]
            dC, dM = DIFF[(nm, 'C2', h)], DIFF[(nm, 'MID', h)]
            c = {}
            c['보정 하한(50bp 순, 윈저화) > 0'] = st['bonf_lo_win'] - COST > 0
            c['원 수익 순 M > 0'] = st['M_raw'] - COST > 0
            c['C2 와의 차이 95% 하한 > 0'] = dC['d95_lo_win'] > 0
            c['MID 와의 차이 95% 하한 > 0'] = dM['d95_lo_win'] > 0
            yrs = [st['yr2324_win'] - COST, st['yr2025_win'] - COST, st['yr2026_win'] - COST]
            c['세 연도 묶음 순 평균 모두 > 0'] = all(v > 0 for v in yrs)
            r1 = st['ci95_hi_win'] < 0
            r2 = all(c.values())
            r3 = (st['ci95_lo_win'] - COST > 0) and (st['M_raw'] - COST > 0)
            r4 = st['ci95_lo_win'] > 0
            r5 = st['ci95_hi_win'] - COST < 0
            r6 = c['C2 와의 차이 95% 하한 > 0'] and c['MID 와의 차이 95% 하한 > 0']
            v = 1 if r1 else 2 if r2 else 3 if r3 else 4 if r4 else 5 if r5 else 6 if r6 else 7
            missing = [k for k, ok in c.items() if not ok] if v in (3, 4, 5, 6, 7) else []
            if v in (4, 5, 6, 7):
                if not (st['ci95_lo_win'] - COST > 0):
                    missing.insert(0, '50bp 순 M 의 95% 하한 > 0')
            tags = []
            if v in (2, 3, 4):
                m10_0 = (st['ci95_lo_M10_win'] - COST) <= 0 <= (st['ci95_hi_M10_win'] - COST)
                me_0 = (st['ci95_lo_ME_win'] - COST) <= 0 <= (st['ci95_hi_ME_win'] - COST)
                if m10_0 or me_0:
                    tags.append('규모/모집단 구성 효과와 구분 안 됨(' + '·'.join(
                        t for t, f in (('순 M10', m10_0), ('순 ME', me_0)) if f) + ' 95% 구간이 0 포함)')
                if (st['b6_hi_win'] - st['b6_lo_win']) > 1.2 * (st['ci95_hi_win'] - st['ci95_lo_win']):
                    tags.append('달 사이 겹침 영향')
                raw_pass = {2: None, 3: st['ci95_lo_raw'] - COST > 0, 4: st['ci95_lo_raw'] > 0}[v]
                if raw_pass is False:
                    tags.append('윈저화만 통과(원 수익 판 95% 하한은 같은 조건 미달)')
            else:
                raw3 = (st['ci95_lo_raw'] - COST > 0) and (st['M_raw'] - COST > 0)
                raw4 = st['ci95_lo_raw'] > 0
                if raw3 or raw4:
                    tags.append('참고: 원 수익 판만 ' + ('3번' if raw3 else '4번') + ' 조건 통과(꼬리표 대상 판정 아님)')
            if dC['d95_lo_win'] > 0 and not dM['d95_lo_win'] > 0:
                tags.append('참고: C2 와의 차이만 양(+) - 나쁜 반응 종목 대비로만 나음')
            if v == 6:
                tags.append(f"보정 하한 C2 {dC['dbonf_lo_win']:.6f} · MID {dM['dbonf_lo_win']:.6f}")
            verdict_rows.append((f'{nm}|h{h}', names[v], ' / '.join(missing), ' / '.join(tags)))
            log(f'[판정] {nm}|h{h}: {names[v]} | 빠진 조건: {" / ".join(missing) or "-"} | 꼬리표: {" / ".join(tags) or "-"}')

    # ---------------- 가짜 사건(§5)
    idx_cache = {}

    def boot_idx(n):
        if n not in idx_cache:
            rng = np.random.default_rng(SEED)
            k = math.ceil(n / 3)
            starts = rng.integers(0, n, size=(B_PLACEBO, k))
            idx_cache[n] = ((starts[:, :, None] + np.arange(3)[None, None, :]) % n).reshape(B_PLACEBO, -1)[:, :n]
        return idx_cache[n]

    def placebo_verdict(xw_m, xr_m):
        bm = xw_m[boot_idx(len(xw_m))].mean(axis=1)
        lo_, hi_ = np.percentile(bm, [2.5, 97.5])
        Mw, Mr = xw_m.mean(), xr_m.mean()
        if hi_ < 0:
            return 1, Mw, Mr
        if lo_ - COST > 0 and Mr - COST > 0:
            return 3, Mw, Mr
        if lo_ > 0:
            return 4, Mw, Mr
        if hi_ - COST < 0:
            return 5, Mw, Mr
        return 7, Mw, Mr

    placebo_rows = []
    for nm in ('P2A', 'P2B'):
        for h in HS:
            sub = sets[nm]
            sub = sub[sub[f'x_h{h}'].notna()].sort_values(['d', 'symbol'])
            days = []
            for i, grp in sub.groupby('id', sort=True):
                p, a20, dec = rank_cache[i]
                dd = day[(i, h)]
                xr_all = dd['r'] - dd['U']
                xw_all = dd['rw'] - dd['Uw']
                ev_dec = grp['decile'].to_numpy()  # 종목코드 오름차순
                buckets = [np.where(dec == b)[0] for b in range(10)]
                days.append((D[i][:6], len(grp), np.arange(len(p)), xr_all, xw_all, ev_dec, buckets))
            months = sorted(set(d_[0] for d_ in days))
            mpos = {m: q for q, m in enumerate(months)}
            mid_ev = np.concatenate([np.full(d_[1], mpos[d_[0]]) for d_ in days])
            nmth = np.bincount(mid_ev, minlength=len(months))
            keepm = nmth >= MIN_NM
            for method in ('전체', '맞춤'):
                res = []
                for k in range(N_PLACEBO):
                    rng = np.random.default_rng(PLACEBO_SEED + k)
                    xr_l, xw_l = [], []
                    for (_m, nd, arr, xr_all, xw_all, ev_dec, buckets) in days:
                        if method == '전체':
                            pick = rng.choice(arr, size=nd, replace=False)
                        else:
                            pick = np.array([rng.choice(buckets[b]) for b in ev_dec])
                        xr_l.append(xr_all[pick])
                        xw_l.append(xw_all[pick])
                    xr_ = np.concatenate(xr_l)
                    xw_ = np.concatenate(xw_l)
                    mr = (np.bincount(mid_ev, weights=xr_, minlength=len(months)) / np.maximum(nmth, 1))[keepm]
                    mw = (np.bincount(mid_ev, weights=xw_, minlength=len(months)) / np.maximum(nmth, 1))[keepm]
                    res.append(placebo_verdict(mw, mr))
                res = np.array(res)
                cell = f'{nm}|h{h}'
                row = dict(cell=cell, method=method, k=N_PLACEBO, n_events=len(sub), n_months=int(keepm.sum()),
                           share_v1_harm=float((res[:, 0] == 1).mean()), share_v3_lean=float((res[:, 0] == 3).mean()),
                           share_v4_pos_precost=float((res[:, 0] == 4).mean()),
                           share_v5_neg_postcost=float((res[:, 0] == 5).mean()),
                           share_v7_none=float((res[:, 0] == 7).mean()),
                           M_win_mean=res[:, 1].mean(), M_win_sd=res[:, 1].std(ddof=1),
                           M_raw_mean=res[:, 2].mean(), M_raw_sd=res[:, 2].std(ddof=1),
                           M_win_actual=STATS[(nm, h)]['M_win'], M_raw_actual=STATS[(nm, h)]['M_raw'],
                           share_fake_M_win_ge_actual=float((res[:, 1] >= STATS[(nm, h)]['M_win']).mean()),
                           share_fake_M_raw_ge_actual=float((res[:, 2] >= STATS[(nm, h)]['M_raw']).mean()))
                placebo_rows.append(row)
                log(f'[가짜 사건] {cell} {method}: 해로움 {row["share_v1_harm"]:.3f} · 기움 {row["share_v3_lean"]:.3f} · '
                    f'비용 전 양 {row["share_v4_pos_precost"]:.3f} · 비용 뒤 음 {row["share_v5_neg_postcost"]:.3f} · '
                    f'근거 없음 {row["share_v7_none"]:.3f} | M 윈저화 평균 {row["M_win_mean"]:+.5f} sd {row["M_win_sd"]:.5f} · '
                    f'원 평균 {row["M_raw_mean"]:+.5f} sd {row["M_raw_sd"]:.5f} | 실제 M 윈저화 {row["M_win_actual"]:+.5f} '
                    f'(가짜 >= 실제 비율 {row["share_fake_M_win_ge_actual"]:.3f})')

    # ---------------- 쓰기
    def fmt(v):
        if isinstance(v, str):
            return v
        if isinstance(v, (int, np.integer)):
            return str(int(v))
        return repr(float(v))

    pd.DataFrame([(c, s, fmt(v)) for c, s, v in cells_rows], columns=['cell', 'stat', 'value']).to_csv(
        os.path.join(args.out, 'p_cells_P2.csv'), index=False)
    pd.DataFrame([(c, s, fmt(v)) for c, s, v in shape_rows], columns=['cell', 'stat', 'value']).to_csv(
        os.path.join(args.out, 'p_shape_P2.csv'), index=False)
    pd.DataFrame(monthly_rows, columns=['cell', 'month', 'n_m', 'xbar_raw', 'xbar_win', 'kept']).to_csv(
        os.path.join(args.out, 'p_monthly_P2.csv'), index=False, float_format='%.12g')
    pd.DataFrame(placebo_rows).to_csv(os.path.join(args.out, 'p_placebo_P2.csv'), index=False, float_format='%.10g')
    pd.DataFrame(verdict_rows, columns=['cell', 'verdict', '빠진 조건', '꼬리표']).to_csv(
        os.path.join(args.out, 'p_verdict_P2.csv'), index=False, encoding='utf-8-sig')

    for (nm, h), st in STATS.items():
        if 'M_win' not in st:
            continue
        log(f'[칸] {nm}|h{h}: 사건 {st["n_events"]} · 달 {st["n_months"]} (빠진 달: {st["dropped_months"] or "없음"}) · '
            f'M 윈저화 {st["M_win"]:+.5f} 95% [{st["ci95_lo_win"]:+.5f}, {st["ci95_hi_win"]:+.5f}] '
            f'보정 [{st["bonf_lo_win"]:+.5f}, {st["bonf_hi_win"]:+.5f}] · M 원 {st["M_raw"]:+.5f} '
            f'[{st["ci95_lo_raw"]:+.5f}, {st["ci95_hi_raw"]:+.5f}] · M10 {st["M10_win"]:+.5f} · ME {st["ME_win"]:+.5f} · '
            f'연도 {st["yr2324_win"]:+.5f}/{st["yr2025_win"]:+.5f}/{st["yr2026_win"]:+.5f}')
    for (a_, b_, h), st in DIFF.items():
        log(f'[차이] {a_}-{b_}|h{h}: 윈저화 {st["diff_win"]:+.5f} 95% [{st["d95_lo_win"]:+.5f}, {st["d95_hi_win"]:+.5f}] '
            f'보정 [{st["dbonf_lo_win"]:+.5f}, {st["dbonf_hi_win"]:+.5f}] · 원 {st["diff_raw"]:+.5f} · 달 {st["n_months"]}')
    log(f'끝 · {time.time() - t0:.0f}초')
    open(os.path.join(args.out, 'p_run_log_P2.txt'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')


if __name__ == '__main__':
    main()
