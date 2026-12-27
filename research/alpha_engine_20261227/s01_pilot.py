# -*- coding: utf-8 -*-
"""s01_pilot.py — SPEC.md(2026-12-27 확정본) 사건 기준 파일럿 1회 실측.

사용: python s01_pilot.py <DB 폴더> --pilots P1 --out <out 폴더>
- DB 는 sqlite URI mode=ro 로만 연다(조회 전용).
- 이번 판은 P1(임원·이사 매수 클러스터)만 구현한다. P2(§3)는 사용자 확인 전이라
  EAR·VR·사건 수익 코드를 넣지 않았다(--pilots 에 P2 를 주면 멈춘다).
  비교군 UE(§1)의 모집단(종목 규칙 + 8-K 2.02 행 보유)은 P1 에도 필요해 만든다.
- 전부 표본 안(in-sample) 측정. 윈저화 수익은 실제로 얻을 수 있는 수익이 아니다.
"""
import argparse
import datetime as dt
import hashlib
import math
import os
import re
import sqlite3
import sys
from collections import defaultdict

import numpy as np
import pandas as pd

CUT = '20230713'
START = '20231101'
HS = (20, 60)
COST = 0.0050
COST2 = 0.0025
SEED = 20261227
PSEED = 20261228
NB = 20000
NB_PLACEBO = 2000
NK = 200
BONF_Q = (0.41667, 99.58333)
MIN_NM = 5

LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    print(s, flush=True)
    LOG.append(s)


def ro(base, name):
    p = os.path.join(base, name).replace('\\', '/')
    return sqlite3.connect('file:%s?mode=ro' % p, uri=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 22), b''):
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- 재표본
def boot_means(x, L, B):
    x = np.asarray(x, float)
    n = len(x)
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0, n, size=(B, math.ceil(n / L)))
    idx = ((starts[:, :, None] + np.arange(L)[None, None, :]) % n).reshape(B, -1)[:, :n]
    return x[idx].mean(axis=1)


def ci(x, L=3, B=NB, q=(2.5, 97.5)):
    m = boot_means(x, L, B)
    return tuple(float(v) for v in np.percentile(m, list(q)))


def acf(x, k):
    x = np.asarray(x, float)
    n = len(x)
    if n <= k + 1:
        return float('nan')
    m = x.mean()
    den = ((x - m) ** 2).sum()
    if den == 0:
        return float('nan')
    return float(((x[:-k] - m) * (x[k:] - m)).sum() / den)


def acf_pearson(x, k):
    x = np.asarray(x, float)
    if len(x) <= k + 2:
        return float('nan')
    return float(np.corrcoef(x[:-k], x[k:])[0, 1])


# ---------------------------------------------------------------- 시세
def load_prices(base):
    c = ro(base, 'us_ohlcv.db')
    cnt = pd.read_sql_query(
        "select date, count(*) n from daily_ohlcv where date >= ? group by date order by date", c, params=(CUT,))
    mx = cnt.n.max()
    D = cnt.date[cnt.n >= 0.10 * mx].tolist()
    dropped = cnt.date[cnt.n < 0.10 * mx].tolist()
    log('거래일 목록 D: %d일 (%s ~ %s), 10%% 미만으로 빠진 날: %s' % (len(D), D[0], D[-1], dropped))
    df = pd.read_sql_query(
        "select symbol, date, close, volume from daily_ohlcv where date >= ?", c, params=(CUT,))
    all_syms = set(r[0] for r in c.execute("select distinct symbol from daily_ohlcv"))
    pre = set(r[0] for r in c.execute(
        "select distinct symbol from daily_ohlcv where date < ? and close is not null and close > 0", (CUT,)))
    c.close()
    df = df[df.date.isin(set(D))]
    df = df[df.close.notna() & (df.close > 0)]
    df['volume'] = df.volume.fillna(0).astype(float)
    syms = sorted(df.symbol.unique())
    sidx = {s: j for j, s in enumerate(syms)}
    didx = {d: i for i, d in enumerate(D)}
    nd, ns = len(D), len(syms)
    C = np.full((nd, ns), np.nan)
    V = np.full((nd, ns), np.nan)
    ii = df.date.map(didx).values
    jj = df.symbol.map(sidx).values
    C[ii, jj] = df.close.values
    V[ii, jj] = df.volume.values
    log('봉(close>0) %d개, 종목 %d개(행렬 %d×%d)' % (len(df), ns, nd, ns))
    return D, syms, sidx, didx, C, V, all_syms, pre


def build_guard(base, D, syms, C, V):
    nd, ns = C.shape
    has = ~np.isnan(C)
    dv = np.where(has, C * V, 0.0)
    cs_dv = np.vstack([np.zeros((1, ns)), np.cumsum(dv, axis=0)])
    cs_n = np.vstack([np.zeros((1, ns), dtype=np.int64), np.cumsum(has.astype(np.int64), axis=0)])
    # 창 D[g-19 .. g]
    lo = np.maximum(np.arange(nd) - 19, 0)
    hi = np.arange(nd) + 1
    sum20 = cs_dv[hi] - cs_dv[lo]
    n20 = cs_n[hi] - cs_n[lo]
    with np.errstate(invalid='ignore', divide='ignore'):
        A20 = np.where(n20 > 0, sum20 / np.maximum(n20, 1), np.nan)   # 판정일 g 기준
    # 규칙 ③: listing_daily 첫 등장일
    c = ro(base, 'us_seed.db')
    first = dict(c.execute("select symbol, min(date) from listing_daily group by symbol").fetchall())
    c.close()
    never = [s for s in syms if s not in first]
    log('listing_daily 에 한 번도 없는 시세 종목: %d개(규칙 ③ 통과 처리)' % len(never))
    fl = np.array([first.get(s, '00000000') for s in syms])
    late = fl > '20260712'
    Darr = np.array(D)
    G = np.zeros((nd, ns), dtype=bool)
    for i in range(1, nd):
        g = i - 1
        ok = has[g] & (C[g] >= 5)
        ok &= (n20[g] >= 15) & (A20[g] >= 1_000_000)
        ok &= ~(late & (Darr[i] < fl))
        with np.errstate(invalid='ignore'):
            ratio = C[i] / C[g]
            ok &= has[i] & (ratio >= 0.2) & (ratio <= 5)
        G[i] = ok
    return G, A20, n20, has


def ue_population(base, syms, all_syms):
    """§3 종목 규칙 + 그 CIK 에 form='8-K'·2.02 행이 하나 이상. 사건 수익이 아니다."""
    c = ro(base, 'us_fundamentals.db')
    ct = c.execute("select cik, ticker from cik_ticker").fetchall()
    t2c = defaultdict(set)
    c2t = defaultdict(set)
    for cik, t in ct:
        t2c[t].add(cik)
        if t in all_syms:
            c2t[cik].add(t)
    ciks202 = set()
    for cik, items in c.execute("select cik, items from earnings_events where form = '8-K'"):
        if items and '2.02' in [x.strip() for x in items.split(',')]:
            ciks202.add(cik)
    c.close()
    ue = set()
    for cik, ts in c2t.items():
        if len(ts) != 1:
            continue
        t = next(iter(ts))
        if len(t2c[t]) != 1:
            continue
        if cik in ciks202:
            ue.add(t)
    mask = np.array([s in ue for s in syms])
    log('UE 모집단(종목 규칙 + 8-K 2.02 행 보유): 종목 %d개, 시세 행렬 안 %d개' % (len(ue), int(mask.sum())))
    return mask


def build_returns(D, C, G, A20, ue_mask, spx):
    """(d,h) 마다 G 통과 종목의 r, U·U10·UE(원/윈저화)."""
    nd, ns = C.shape
    Cff = pd.DataFrame(C).ffill().values
    i0 = D.index(START) if START in D else int(np.searchsorted(np.array(D), START))
    BK = np.full((nd, ns), -1, dtype=np.int8)
    med_a20 = np.full(nd, np.nan)
    sym_order = np.arange(ns)
    for i in range(i0, nd):
        gm = np.flatnonzero(G[i])
        a = A20[i - 1, gm]
        order = np.lexsort((sym_order[gm], a))
        rank = np.empty(len(gm), dtype=np.int64)
        rank[order] = np.arange(len(gm))
        BK[i, gm] = np.floor(10 * rank / len(gm)).astype(np.int8)
        med_a20[i] = np.median(a)
    out = {}
    for h in HS:
        R = np.full((nd, ns), np.nan)
        Rw = np.full((nd, ns), np.nan)
        U = np.full(nd, np.nan); Uw = np.full(nd, np.nan)
        UE = np.full(nd, np.nan); UEw = np.full(nd, np.nan)
        U10 = np.full((nd, 10), np.nan); U10w = np.full((nd, 10), np.nan)
        SP = np.full(nd, np.nan)
        for i in range(i0, nd):
            e = i + h
            if e >= nd:
                break
            gm = np.flatnonzero(G[i])
            r = Cff[e, gm] / C[i, gm] - 1.0
            lo, hi = np.percentile(r, [1, 99])
            rw = np.clip(r, lo, hi)
            R[i, gm] = r; Rw[i, gm] = rw
            U[i] = r.mean(); Uw[i] = rw.mean()
            um = ue_mask[gm]
            if um.any():
                UE[i] = r[um].mean(); UEw[i] = rw[um].mean()
            b = BK[i, gm]
            for q in range(10):
                m = b == q
                if m.any():
                    U10[i, q] = r[m].mean(); U10w[i, q] = rw[m].mean()
            SP[i] = spx[e] / spx[i] - 1.0
        out[h] = dict(R=R, Rw=Rw, U=U, Uw=Uw, UE=UE, UEw=UEw, U10=U10, U10w=U10w, SP=SP)
    return out, BK, med_a20, i0


# ---------------------------------------------------------------- P1 사건
DATE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})$')


def pdate(s):
    if not isinstance(s, str):
        return None
    m = DATE_RE.match(s.strip())
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def p1_signals(base):
    c = ro(base, 'us_fundamentals.db')
    rows = c.execute(
        "select issuer_cik, symbol, owner_cik, is_officer, is_director, trans_date, shares, price, filed "
        "from insider_tx where code = 'P'").fetchall()
    c.close()
    log('insider_tx code=P 행: %d' % len(rows))
    # 정례 판정용: (issuer, owner, Y, M) 에 P·shares>0 행(플래그·단가 무관)
    hist = set()
    for ic, sym, oc, io, idr, td, sh, pr, fl in rows:
        if sh is not None and sh > 0:
            m = DATE_RE.match(td.strip()) if isinstance(td, str) else None
            if m:
                hist.add((ic, oc, int(m.group(1)), int(m.group(2))))
    per = defaultdict(list)
    n_q = n_rt = n_badfiled = 0
    for ic, sym, oc, io, idr, td, sh, pr, fl in rows:
        if not ((io == 1 or idr == 1) and sh is not None and sh > 0 and pr is not None and pr > 0):
            continue
        n_q += 1
        m = DATE_RE.match(td.strip()) if isinstance(td, str) else None
        if m:
            y, mo = int(m.group(1)), int(m.group(2))
            if all((ic, oc, y - k, mo) in hist for k in (1, 2, 3)):
                n_rt += 1
                continue
        F = pdate(fl)
        if F is None:
            n_badfiled += 1
            continue
        s = (sym or '').strip().upper()
        per[s].append((F, oc, td, sh, pr, pdate(td)))
    log('P1 대상 행(임원·이사·shares>0·price>0): %d, 정례 제외 %d(%.1f%%), filed 해석 불가 %d'
        % (n_q, n_rt, 100.0 * n_rt / max(n_q, 1), n_badfiled))
    cand = []   # (sym, F, N, n_same, amount, late30)
    for s, rs in per.items():
        rs.sort(key=lambda t: t[0])
        fs = sorted(set(t[0] for t in rs))
        j0 = 0
        for F in fs:
            lo = F - dt.timedelta(days=29)
            while rs[j0][0] < lo:
                j0 += 1
            owners = set(); same = set(); seen = set(); amt = 0.0; late = False
            j = j0
            while j < len(rs) and rs[j][0] <= F:
                f, oc, td, sh, pr, tdd = rs[j]
                owners.add(oc)
                if f == F:
                    same.add(oc)
                key = (oc, td, sh, pr)
                if key not in seen:
                    seen.add(key)
                    amt += sh * pr
                if tdd is not None and (f - tdd).days > 30:
                    late = True
                j += 1
            cand.append((s, F, len(owners), len(same), amt, late))
    cd = pd.DataFrame(cand, columns=['symbol', 'F', 'N', 'n_same', 'amount', 'late30'])
    cd = cd.sort_values(['symbol', 'F']).reset_index(drop=True)
    log('공시일 (종목,F): %d, N>=2: %d, N=1: %d' % (len(cd), int((cd.N >= 2).sum()), int((cd.N == 1).sum())))

    def dedup(sub):
        keep = []
        last = {}
        for idx, s, F in zip(sub.index, sub.symbol, sub.F):
            lf = last.get(s)
            if lf is not None and 1 <= (F - lf).days <= 90:
                continue
            last[s] = F
            keep.append(idx)
        return sub.loc[keep].copy()

    raw2 = cd[cd.N >= 2]
    p1 = dedup(raw2)
    c1 = dedup(cd[cd.N == 1])
    # C1-단독: 공시일 뒤 30일 안([F+1, F+30])에 같은 종목의 N>=2 성립일(중복 제거 전)이 없는 C1
    est = defaultdict(list)
    for s, F in zip(raw2.symbol, raw2.F):
        est[s].append(F)
    solo = []
    for s, F in zip(c1.symbol, c1.F):
        solo.append(not any(1 <= (f2 - F).days <= 30 for f2 in est.get(s, ())))
    c1['solo'] = solo
    p1['solo'] = False
    log('신호 단위 중복 제거 뒤: P1 %d, C1 %d (가드·기간 전)' % (len(p1), len(c1)))
    return p1, c1


def attach(sig, D, sidx, G, A20, BK, med_a20, RET, nd):
    Darr = np.array(D)
    rows = []
    n_noentry = n_period = n_nosym = n_guard = 0
    for t in sig.itertuples(index=False):
        fk = t.F.strftime('%Y%m%d')
        i = int(np.searchsorted(Darr, fk, side='right'))
        if i >= nd:
            n_noentry += 1; continue
        d = D[i]
        if d < START:
            n_period += 1; continue
        j = sidx.get(t.symbol)
        if j is None:
            n_nosym += 1; continue
        if not G[i, j]:
            n_guard += 1; continue
        a20 = A20[i - 1, j]
        b = int(BK[i, j])
        row = dict(symbol=t.symbol, filed=t.F.isoformat(), entry=d, N=t.N, n_same=t.n_same,
                   amount=t.amount, late30=int(t.late30), solo=int(t.solo), A20=a20, decile=b,
                   liq_upper=int(a20 >= med_a20[i]), di=i, sj=j)
        for h in HS:
            x = RET[h]
            r = x['R'][i, j]; rw = x['Rw'][i, j]
            row['r_h%d' % h] = r
            row['x_h%d' % h] = r - x['U'][i]
            row['xw_h%d' % h] = rw - x['Uw'][i]
            row['x10_h%d' % h] = r - x['U10'][i, b]
            row['x10w_h%d' % h] = rw - x['U10w'][i, b]
            row['xE_h%d' % h] = r - x['UE'][i]
            row['xEw_h%d' % h] = rw - x['UEw'][i]
            row['xspx_h%d' % h] = r - x['SP'][i]
        rows.append(row)
    ev = pd.DataFrame(rows).sort_values(['entry', 'symbol']).reset_index(drop=True)
    info = dict(signals=len(sig), no_entry=n_noentry, before_start=n_period, no_symbol=n_nosym,
                guard_fail=n_guard, events=len(ev))
    return ev, info


# ---------------------------------------------------------------- 칸 통계
def monthly(ev, h):
    v = ev[ev['r_h%d' % h].notna()].copy()
    v['month'] = v.entry.str[:6]
    g = v.groupby('month')
    n = g.size()
    keep = sorted(n.index[n >= MIN_NM])
    drop = sorted(n.index[n < MIN_NM])
    cols = ['x', 'xw', 'x10', 'x10w', 'xE', 'xEw', 'xspx']
    mm = g[['%s_h%d' % (c, h) for c in cols]].mean()
    mm.columns = cols
    mm['n'] = n
    vk = v[v.month.isin(keep)]
    return v, vk, mm.loc[keep], drop


def cell_stats(ev, h):
    """반환: (stats dict, extra dict, 월 표). 달이 없으면 값은 nan."""
    v, vk, mm, drop = monthly(ev, h)
    S = {}; X = {}
    S['n_events'] = len(vk)
    S['n_months'] = len(mm)
    S['dropped_months'] = ';'.join(drop)
    X['n_events_defined'] = len(v)
    if len(mm) == 0:
        return S, X, mm
    xw = mm.xw.values; xr = mm.x.values
    S['M_raw'] = float(xr.mean()); S['M_win'] = float(xw.mean())
    S['M10_win'] = float(mm.x10w.mean()); S['ME_win'] = float(mm.xEw.mean())
    S['pooled_raw'] = float(vk['x_h%d' % h].mean()); S['pooled_win'] = float(vk['xw_h%d' % h].mean())
    S['hit_raw'] = float((vk['x_h%d' % h] > 0).mean())
    S['median_raw'] = float(vk['x_h%d' % h].median())
    S['spx_raw'] = float(mm.xspx.mean())
    S['ci95_lo_win'], S['ci95_hi_win'] = ci(xw)
    S['bonf_lo_win'], S['bonf_hi_win'] = ci(xw, q=BONF_Q)
    S['ci95_lo_raw'], S['ci95_hi_raw'] = ci(xr)
    S['ci95_lo_M10_win'], S['ci95_hi_M10_win'] = ci(mm.x10w.values)
    S['ci95_lo_ME_win'], S['ci95_hi_ME_win'] = ci(mm.xEw.values)
    S['b1_lo_win'], S['b1_hi_win'] = ci(xw, L=1)
    S['b6_lo_win'], S['b6_hi_win'] = ci(xw, L=6)
    yr = np.array([m[:4] for m in mm.index])
    for nm, ys in (('yr2324', ('2023', '2024')), ('yr2025', ('2025',)), ('yr2026', ('2026',))):
        k = np.isin(yr, ys)
        S[nm + '_win'] = float(xw[k].mean()) if k.any() else float('nan')
        X[nm + '_raw'] = float(xr[k].mean()) if k.any() else float('nan')
        X[nm + '_n_months'] = int(k.sum())
    S['ac1_win'] = acf(xw, 1)
    # 병기
    X['ac2_win'] = acf(xw, 2); X['ac3_win'] = acf(xw, 3)
    X['ac1_pearson_win'] = acf_pearson(xw, 1)
    X['M10_raw'] = float(mm.x10.mean()); X['ME_raw'] = float(mm.xE.mean())
    X['bonf_lo_raw'], X['bonf_hi_raw'] = ci(xr, q=BONF_Q)
    X['hit_win'] = float((vk['xw_h%d' % h] > 0).mean())
    X['median_win'] = float(vk['xw_h%d' % h].median())
    X['spx_pooled_raw'] = float(vk['xspx_h%d' % h].mean())
    X['net50_M_win'] = S['M_win'] - COST; X['net50_M_raw'] = S['M_raw'] - COST
    X['net25_M_win'] = S['M_win'] - COST2; X['net25_M_raw'] = S['M_raw'] - COST2
    X['net50_ci95_lo_win'] = S['ci95_lo_win'] - COST; X['net50_ci95_hi_win'] = S['ci95_hi_win'] - COST
    X['net50_bonf_lo_win'] = S['bonf_lo_win'] - COST; X['net50_bonf_hi_win'] = S['bonf_hi_win'] - COST
    pd_ = vk.groupby('entry').size().values
    X['events_per_day_median'] = float(np.median(pd_))
    X['events_per_day_p90'] = float(np.percentile(pd_, 90))
    X['events_per_day_max'] = int(pd_.max())
    X['first_entry'] = vk.entry.min(); X['last_entry'] = vk.entry.max()
    X['month_first'] = mm.index[0]; X['month_last'] = mm.index[-1]
    return S, X, mm


def diff_stats(evA, evB, h):
    _, _, ma, _ = monthly(evA, h)
    _, _, mb, _ = monthly(evB, h)
    common = sorted(set(ma.index) & set(mb.index))
    S = {'n_months': len(common)}
    if not common:
        return S
    dw = (ma.loc[common, 'xw'] - mb.loc[common, 'xw']).values
    dr = (ma.loc[common, 'x'] - mb.loc[common, 'x']).values
    S['diff_win'] = float(dw.mean()); S['diff_raw'] = float(dr.mean())
    S['d95_lo_win'], S['d95_hi_win'] = ci(dw)
    S['dbonf_lo_win'], S['dbonf_hi_win'] = ci(dw, q=BONF_Q)
    S['d95_lo_raw'], S['d95_hi_raw'] = ci(dr)
    return S


def shape_min(ev, h):
    """모양 칸: M 과 95% 구간(판정 없음)."""
    S, X, mm = cell_stats(ev, h)
    keys = ['n_events', 'n_months', 'dropped_months', 'M_win', 'ci95_lo_win', 'ci95_hi_win',
            'M_raw', 'ci95_lo_raw', 'ci95_hi_raw', 'M10_win', 'ME_win', 'pooled_win', 'pooled_raw']
    return {k: S.get(k, float('nan')) for k in keys}


# ---------------------------------------------------------------- 판정
def verdict(S, DS):
    """§4. 반환 (번호, 이름, 빠진 조건, 꼬리표)."""
    lo, hi = S['ci95_lo_win'], S['ci95_hi_win']
    netM_raw = S['M_raw'] - COST
    yrs = [S['yr2324_win'] - COST, S['yr2025_win'] - COST, S['yr2026_win'] - COST]
    c_bonf = S['bonf_lo_win'] - COST > 0
    c_raw = netM_raw > 0
    c_diff = DS.get('d95_lo_win', float('nan')) > 0
    c_yrs = all(y > 0 for y in yrs)
    c3 = (lo - COST > 0) and c_raw
    missing = []
    if hi < 0:
        v = (1, '해로움')
    elif c_bonf and c_raw and c_diff and c_yrs:
        v = (2, '전방 기록 검토 대상')
    elif c3:
        v = (3, '기움')
        if not c_bonf: missing.append('50bp 순 M 보정 하한 > 0')
        if not c_diff: missing.append('대조(C1)와의 차이 95% 하한 > 0')
        if not c_yrs: missing.append('세 연도 묶음 순 평균 모두 > 0')
    elif lo > 0:
        v = (4, '비용 전에는 양(+), 비용 뒤 구분 안 됨')
    elif hi - COST < 0:
        v = (5, '비용 뒤 음(-), 비용 전 구분 안 됨')
    elif c_diff:
        v = (6, '대조보다는 나음, 유니버스 대비로는 구분 안 됨')
    else:
        v = (7, '근거 없음')
    tags = []
    if v[0] in (2, 3, 4):
        m10 = (S['ci95_lo_M10_win'] - COST, S['ci95_hi_M10_win'] - COST)
        mE = (S['ci95_lo_ME_win'] - COST, S['ci95_hi_ME_win'] - COST)
        if (m10[0] <= 0 <= m10[1]) or (mE[0] <= 0 <= mE[1]):
            tags.append('규모/모집단 구성 효과와 구분 안 됨')
        if (S['b6_hi_win'] - S['b6_lo_win']) > 1.2 * (S['ci95_hi_win'] - S['ci95_lo_win']):
            tags.append('달 사이 겹침 영향')
    return v, missing, tags


def verdict_raw_level(S):
    """원 수익 판의 구간으로 같은 사다리(1·3·4·5, 대조·연도 조건 제외)를 돌린 참고 값."""
    lo, hi = S['ci95_lo_raw'], S['ci95_hi_raw']
    if hi < 0: return 1
    if lo - COST > 0 and S['M_raw'] - COST > 0: return 3
    if lo > 0: return 4
    if hi - COST < 0: return 5
    return 7


def ladder_win(lo, hi, m_raw):
    if hi < 0: return 1
    if lo - COST > 0 and m_raw - COST > 0: return 3
    if lo > 0: return 4
    if hi - COST < 0: return 5
    return 7


# ---------------------------------------------------------------- 가짜 사건
def placebo(ev, h, G, BK, RET, cellname):
    v = ev[ev['r_h%d' % h].notna()].sort_values(['entry', 'symbol'])
    months_all = v.entry.str[:6]
    nmon = months_all.value_counts()
    keep = sorted(nmon.index[nmon >= MIN_NM])
    mid = {m: k for k, m in enumerate(keep)}
    R = RET[h]
    Xr = R['R'] - R['U'][:, None]
    Xw = R['Rw'] - R['Uw'][:, None]
    days = []
    for di, grp in v.groupby('di', sort=True):
        m = D_GLOBAL[di][:6]
        gm = np.flatnonzero(G[di])                     # 코드 오름차순(열 순서)
        bks = [int(b) for b in grp.sort_values('symbol').decile.values]
        barr = {b: gm[BK[di, gm] == b] for b in set(bks)}
        days.append((di, len(grp), gm, bks, barr, mid.get(m, -1)))
    nm = len(keep)
    out = []
    for mode in ('all', 'matched'):
        for k in range(NK):
            rng = np.random.default_rng(PSEED + k)
            sw = np.zeros(nm); sr = np.zeros(nm); cn = np.zeros(nm)
            for di, n_d, gm, bks, barr, mi in days:
                if mode == 'all':
                    pick = rng.choice(gm, size=n_d, replace=False)
                else:
                    pick = np.array([rng.choice(barr[b]) for b in bks])
                if mi < 0:
                    continue
                sw[mi] += Xw[di, pick].sum(); sr[mi] += Xr[di, pick].sum(); cn[mi] += n_d
            mw = sw / cn; mr = sr / cn
            lo, hi = ci(mw, B=NB_PLACEBO)
            Mw, Mr = float(mw.mean()), float(mr.mean())
            out.append(dict(cell=cellname, mode=mode, k=k, M_win=Mw, M_raw=Mr, ci95_lo_win=lo, ci95_hi_win=hi,
                            verdict=ladder_win(lo, hi, Mr), covers0=int(lo <= 0 <= hi)))
    return pd.DataFrame(out)


D_GLOBAL = None


def main():
    global D_GLOBAL
    ap = argparse.ArgumentParser()
    ap.add_argument('db')
    ap.add_argument('--pilots', default='P1')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    pilots = [p.strip() for p in a.pilots.split(',') if p.strip()]
    if pilots != ['P1']:
        sys.exit('이번 판은 P1 만 실행한다(P2 는 SPEC §0·§3 — 사용자 확인 전). --pilots P1')
    os.makedirs(a.out, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    log('s01_pilot.py 실행 %s · 파일럿 %s · 전부 표본 안(in-sample)' % (dt.datetime.now().isoformat(timespec='seconds'), pilots))
    spec = os.path.join(here, 'SPEC.md')
    log('SPEC.md sha256 %s' % sha256(spec))
    want = {}
    p = os.path.join(here, 'DB.sha256')
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            m = re.match(r'^([0-9a-f]{64})\s+\*?(\S+)', line.strip())
            if m:
                want[m.group(2)] = m.group(1)
    for name in ('us_ohlcv.db', 'us_fundamentals.db', 'us_seed.db', 'us_market.db'):
        got = sha256(os.path.join(a.db, name))
        log('정본 판 %s sha256 %s %s' % (name, got, ('일치' if want.get(name) == got else '불일치/기준 없음')))

    D, syms, sidx, didx, C, V, all_syms, pre = load_prices(a.db)
    D_GLOBAL = D
    nd = len(D)
    G, A20, n20, has = build_guard(a.db, D, syms, C, V)

    # ---- §1 90% 점검
    i1 = didx[START]; g = i1 - 1
    base_m = has[g] & (C[g] >= 5) & (A20[g] >= 1_000_000)
    cov = float(has[g - 20][base_m].mean())
    pre_mask = np.array([s in pre for s in syms])
    parts = []
    for dd in (START, '20240801'):
        ii = didx[dd]
        gp = G[ii]
        parts.append('%s G 통과 %d종목 · 20230713 전 봉 있는 비율 %.2f%%' % (dd, int(gp.sum()), 100 * pre_mask[gp].mean()))
    log('[90%% 점검] 첫 진입일 %s 판정일 %s: close>=5·20일 평균 거래대금>=$1M 종목 %d개 중 %s(=D[i(g)-20]) 에 봉 있는 비율 %.2f%% | %s'
        % (START, D[g], int(base_m.sum()), D[g - 20], 100 * cov, ' | '.join(parts)))
    if cov < 0.90:
        log('90% 미만 — 멈춘다')
        open(os.path.join(a.out, 'p_run_log.txt'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')
        sys.exit(2)

    # SPX
    c = ro(a.db, 'us_market.db')
    sp = dict(c.execute("select date, close from market_daily where series = 'SPX'").fetchall())
    c.close()
    spx = pd.Series([sp.get(d, np.nan) for d in D], dtype=float)
    log('SPX: D 중 값 없는 날 %d일(직전 값으로 채움)' % int(spx.isna().sum()))
    spx = spx.ffill().values

    ue_mask = ue_population(a.db, syms, all_syms)
    RET, BK, med_a20, i0 = build_returns(D, C, G, A20, ue_mask, spx)
    gcnt = G[i0:].sum(axis=1)
    log('G 통과 종목 수(진입일 %s~): 최소 %d · 중앙 %d · 최대 %d' % (D[i0], gcnt.min(), int(np.median(gcnt)), gcnt.max()))

    # ---- P1
    p1s, c1s = p1_signals(a.db)
    P1, inf1 = attach(p1s, D, sidx, G, A20, BK, med_a20, RET, nd)
    C1, infc = attach(c1s, D, sidx, G, A20, BK, med_a20, RET, nd)
    log('P1 깔때기: %s' % inf1)
    log('C1 깔때기: %s' % infc)
    log('P1 사건 %d건(진입 %s ~ %s) · C1 사건 %d건(진입 %s ~ %s) · C1-단독 %d건'
        % (len(P1), P1.entry.min(), P1.entry.max(), len(C1), C1.entry.min(), C1.entry.max(), int(C1.solo.sum())))
    keyp = set(zip(P1.symbol, P1.entry)); keyc = set(zip(C1.symbol, C1.entry))
    log('같은 (종목, 진입일)이 P1·C1 양쪽에 있는 건수: %d' % len(keyp & keyc))

    evcols = [c_ for c_ in P1.columns if c_ not in ('di', 'sj')]
    P1[evcols].to_csv(os.path.join(a.out, 'p_events_P1.csv'), index=False, encoding='utf-8-sig')
    C1[evcols].to_csv(os.path.join(a.out, 'p_events_C1.csv'), index=False, encoding='utf-8-sig')

    cells = []; shape = []; mon = []; verd = []
    SETS = {'P1': P1, 'C1': C1}
    main_stats = {}
    for name, ev in SETS.items():
        for h in HS:
            cell = '%s|h%d' % (name, h)
            S, X, mm = cell_stats(ev, h)
            main_stats[cell] = S
            for k, v in S.items(): cells.append((cell, k, v))
            for k, v in X.items(): shape.append((cell, k, v))
            for m, r in mm.iterrows():
                mon.append((cell, m, int(r['n']), r['x'], r['xw'], r['x10w'], r['xEw']))
            log('%s: 사건 %d · 달 %d(빠진 달 %s) · M_win %+.4f [%+.4f, %+.4f] 보정 [%+.4f, %+.4f] · M_raw %+.4f [%+.4f, %+.4f] · M10_win %+.4f · ME_win %+.4f'
                % (cell, S['n_events'], S['n_months'], S['dropped_months'] or '없음', S['M_win'], S['ci95_lo_win'], S['ci95_hi_win'],
                   S['bonf_lo_win'], S['bonf_hi_win'], S['M_raw'], S['ci95_lo_raw'], S['ci95_hi_raw'], S['M10_win'], S['ME_win']))
            # 유동성 반분(병기)
            for half, lab in ((1, 'liq_upper'), (0, 'liq_lower')):
                sm = shape_min(ev[ev.liq_upper == half], h)
                for k, v in sm.items(): shape.append(('%s[%s]|h%d' % (name, lab, h), k, v))
    diffs = {}
    for h in HS:
        cell = 'P1-C1|h%d' % h
        DS = diff_stats(P1, C1, h)
        diffs[h] = DS
        for k in ('diff_win', 'diff_raw', 'd95_lo_win', 'd95_hi_win', 'dbonf_lo_win', 'dbonf_hi_win', 'n_months'):
            cells.append((cell, k, DS.get(k, float('nan'))))
        shape.append((cell, 'd95_lo_raw', DS.get('d95_lo_raw'))); shape.append((cell, 'd95_hi_raw', DS.get('d95_hi_raw')))
        log('%s: 달 %d · 차이 win %+.4f [%+.4f, %+.4f] 보정 [%+.4f, %+.4f] · raw %+.4f'
            % (cell, DS['n_months'], DS['diff_win'], DS['d95_lo_win'], DS['d95_hi_win'], DS['dbonf_lo_win'], DS['dbonf_hi_win'], DS['diff_raw']))

    # ---- 모양 칸(판정 없음)
    SH = {
        'P1[N>=3]': P1[P1.N >= 3],
        'P1[amt>=500k]': P1[P1.amount >= 500_000],
        'P1[same_day]': P1[P1.n_same >= 2],
        'P1[sequential]': P1[P1.n_same < 2],
        'P1[filed>=2026-04-01]': P1[P1.filed >= '2026-04-01'],
        'P1[no_late30]': P1[P1.late30 == 0],
        'C1[solo]': C1[C1.solo == 1],
    }
    for nm, sub in SH.items():
        for h in HS:
            sm = shape_min(sub, h)
            for k, v in sm.items(): shape.append(('%s|h%d' % (nm, h), k, v))
            log('모양 %s|h%d: 사건 %s · 달 %s · M_win %s [%s, %s] · M_raw %s' % (
                nm, h, sm['n_events'], sm['n_months'],
                *['%+.4f' % sm[k] if isinstance(sm[k], float) and not math.isnan(sm[k]) else 'nan'
                  for k in ('M_win', 'ci95_lo_win', 'ci95_hi_win', 'M_raw')]))
    for an, bn, A_, B_ in (('P1', 'C1[solo]', P1, SH['C1[solo]']),
                           ('P1[same_day]', 'P1[sequential]', SH['P1[same_day]'], SH['P1[sequential]'])):
        for h in HS:
            DSs = diff_stats(A_, B_, h)
            for k, v in DSs.items(): shape.append(('%s-%s|h%d' % (an, bn, h), k, v))
            if DSs['n_months']:
                log('모양 차이 %s-%s|h%d: 달 %d · win %+.4f [%+.4f, %+.4f] · raw %+.4f' % (
                    an, bn, h, DSs['n_months'], DSs['diff_win'], DSs['d95_lo_win'], DSs['d95_hi_win'], DSs['diff_raw']))

    # ---- §4 판정(주 판정 칸 = P1 × h20·h60)
    for h in HS:
        cell = 'P1|h%d' % h
        S = main_stats[cell]
        v, missing, tags = verdict(S, diffs[h])
        rawlv = verdict_raw_level(S)
        winlv = ladder_win(S['ci95_lo_win'], S['ci95_hi_win'], S['M_raw'])
        pos = (3, 4)
        if v[0] in (2, 3, 4) and rawlv not in pos:
            tags.append('윈저화만 통과(원 수익 구간으로는 %d번)' % rawlv)
        note = ''
        if v[0] not in (2, 3, 4) and rawlv in pos:
            note = '원 수익 구간으로만 통과(%d번) — 판정은 윈저화 판' % rawlv
        verd.append((cell, '%d. %s' % v, '; '.join(missing), '; '.join(tags), note))
        shape.append((cell, 'verdict_no', v[0])); shape.append((cell, 'ladder_raw_ci_no', rawlv))
        log('판정 %s: %d. %s | 빠진 조건: %s | 꼬리표: %s %s' % (cell, v[0], v[1], '; '.join(missing) or '-', '; '.join(tags) or '-', note))

    # ---- §5 가짜 사건
    pl = []
    for h in HS:
        pl.append(placebo(P1, h, G, BK, RET, 'P1|h%d' % h))
    pl = pd.concat(pl, ignore_index=True)
    pl.to_csv(os.path.join(a.out, 'p_placebo.csv'), index=False, encoding='utf-8-sig')
    names = {1: '해로움', 3: '기움', 4: '비용 전 양(+)', 5: '비용 뒤 음(-)', 7: '그 밖'}
    psum = []
    for (cell, mode), gq in pl.groupby(['cell', 'mode'], sort=False):
        row = dict(cell=cell, mode=mode, n_k=len(gq), M_win_mean=gq.M_win.mean(), M_win_sd=gq.M_win.std(ddof=1),
                   M_raw_mean=gq.M_raw.mean(), M_raw_sd=gq.M_raw.std(ddof=1), covers0=gq.covers0.mean())
        for kk in (1, 3, 4, 5, 7):
            row['share_v%d' % kk] = float((gq.verdict == kk).mean())
        psum.append(row)
        for k_, v_ in row.items():
            if k_ not in ('cell', 'mode'):
                shape.append(('placebo:%s:%s' % (cell, mode), k_, v_))
        log('가짜 사건 %s (%s, k=%d): M_win 평균 %+.4f sd %.4f · M_raw 평균 %+.4f sd %.4f · 95%% 구간이 0 포함 %.1f%% · 판정 비율 %s'
            % (cell, '전체' if mode == 'all' else '맞춤', len(gq), row['M_win_mean'], row['M_win_sd'], row['M_raw_mean'], row['M_raw_sd'],
               100 * row['covers0'], ' / '.join('%s %.1f%%' % (names[kk], 100 * row['share_v%d' % kk]) for kk in (1, 3, 4, 5, 7))))
    pd.DataFrame(psum).to_csv(os.path.join(a.out, 'p_placebo_summary.csv'), index=False, encoding='utf-8-sig')

    pd.DataFrame(cells, columns=['cell', 'stat', 'value']).to_csv(
        os.path.join(a.out, 'p_cells.csv'), index=False, encoding='utf-8-sig')
    pd.DataFrame(shape, columns=['cell', 'stat', 'value']).to_csv(
        os.path.join(a.out, 'p_shape.csv'), index=False, encoding='utf-8-sig')
    pd.DataFrame(mon, columns=['cell', 'month', 'n_m', 'xbar_raw', 'xbar_win', 'x10bar_win', 'xEbar_win']).to_csv(
        os.path.join(a.out, 'p_monthly.csv'), index=False, encoding='utf-8-sig')
    pd.DataFrame(verd, columns=['cell', 'verdict', '빠진 조건', '꼬리표', '비고']).to_csv(
        os.path.join(a.out, 'p_verdict.csv'), index=False, encoding='utf-8-sig')
    log('P2 는 실행하지 않았다(SPEC §0 — 사용자 확인 전). p_events_P2.csv 는 만들지 않는다.')
    log('끝 %s' % dt.datetime.now().isoformat(timespec='seconds'))
    open(os.path.join(a.out, 'p_run_log.txt'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')


if __name__ == '__main__':
    main()
