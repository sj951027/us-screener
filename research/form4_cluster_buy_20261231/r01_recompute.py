# -*- coding: utf-8 -*-
"""SPEC.md 만 보고 쓴 독립 재계산. python r01_recompute.py <DB dir> <out dir>"""
import sys, os, sqlite3, bisect, csv, math, datetime as dt
from collections import defaultdict
import numpy as np

DBDIR, OUT = os.path.abspath(sys.argv[1]).replace('\\', '/'), sys.argv[2]
H = (20, 40, 60)
WTH = {20: .30, 40: .40, 60: .50}
LTH = {20: -.25, 40: -.33, 60: -.40}
GROUPS = ('S1', 'K2', 'K3', 'KO')
COST, ALPHA_CELLS = .0050, 24
START, ENTRY0, LISTED0 = '20230713', '20231101', '20260712'


def ro(name):
    return sqlite3.connect(f'file:{DBDIR}/{name}?mode=ro', uri=True)


# ---------------------------------------------------------------- 시세 행렬 (종목 x 거래일)
def load_prices():
    cache = os.path.join(OUT, '_px.npz')
    if os.path.exists(cache):
        z = np.load(cache, allow_pickle=False)
        return list(z['days']), list(z['syms']), z['C'], z['V']
    con = ro('us_ohlcv.db')
    per_day, rec = defaultdict(int), []
    for s, d, c, v in con.execute(
            'SELECT symbol,date,close,volume FROM daily_ohlcv NOT INDEXED WHERE date>=?', (START,)):
        per_day[d] += 1
        if c is not None and c > 0:
            rec.append((s, d, c, v or 0))
    top = max(per_day.values())
    days = sorted(d for d, n in per_day.items() if n >= .10 * top)
    syms = sorted({r[0] for r in rec})
    di, si = {d: i for i, d in enumerate(days)}, {s: i for i, s in enumerate(syms)}
    C = np.full((len(syms), len(days)), np.nan)
    V = np.zeros_like(C)
    for s, d, c, v in rec:
        j = di.get(d)
        if j is not None:
            C[si[s], j], V[si[s], j] = c, v
    np.savez(cache, days=np.array(days), syms=np.array(syms), C=C, V=V)
    return days, syms, C, V


days, syms, C, V = load_prices()
nS, nD = C.shape
di, si = {str(d): i for i, d in enumerate(days)}, {str(s): i for i, s in enumerate(syms)}
days, syms = [str(x) for x in days], [str(x) for x in syms]
has = ~np.isnan(C)
FF = np.empty_like(C)                       # 마지막 봉으로 채운 종가
run = np.full(nS, np.nan)
for j in range(nD):
    run = np.where(has[:, j], C[:, j], run)
    FF[:, j] = run
first_listed = dict(ro('us_seed.db').execute('SELECT symbol,min(date) FROM listing_daily GROUP BY symbol'))
FL = np.array([first_listed.get(s, '') for s in syms])
spx = dict(ro('us_market.db').execute("SELECT date,close FROM market_daily WHERE series='SPX' AND close IS NOT NULL"))
miss = [d for d in days if d >= ENTRY0 and d not in spx]
print('D', len(days), days[0], days[-1], '종목', nS, 'SPX 없는 거래일', miss)


def spx_at(j):                              # 없으면 직전 값
    while days[j] not in spx:
        j -= 1
    return spx[days[j]]


class Day:
    """진입일 하나의 가드 통과 종목 · 칸 · 비교군"""

    def __init__(self, j):
        g = j - 1
        C20, V20 = C[:, g - 19:g + 1], V[:, g - 19:g + 1]
        cnt = has[:, g - 19:g + 1].sum(1)
        with np.errstate(all='ignore'):
            a20 = np.nansum(C20 * V20, 1) / cnt
            jump = C[:, j] / C[:, g]
            ok = has[:, g] & (C[:, g] >= 5) & (cnt >= 15) & (a20 >= 1e6) & has[:, j] & (jump >= .2) & (jump <= 5)
        ok &= ~((FL > LISTED0) & (days[j] < FL))
        self.idx = np.flatnonzero(ok)
        self.pos = {int(k): p for p, k in enumerate(self.idx)}
        lr = np.diff(np.log(C[self.idx, g - 20:g + 1]), axis=1)
        m = (~np.isnan(lr)).sum(1)
        vol = np.full(len(self.idx), np.nan)
        good = m >= 10
        vol[good] = np.nanstd(lr[good], axis=1, ddof=1)
        keep = [p for p in range(len(self.idx)) if good[p]]
        self.cell = np.full(len(self.idx), -1)
        self.vq = np.full(len(self.idx), -1)
        qa = self.quint(keep, a20[self.idx])
        qv = self.quint(keep, vol)
        for p in keep:
            self.cell[p] = qa[p] * 5 + qv[p]
            self.vq[p] = qv[p]
        self.h = {}
        for h in H:
            if j + h >= nD:
                continue
            r = FF[self.idx, j + h] / C[self.idx, j] - 1
            lo, hi = np.percentile(r, [1, 99])
            rw = np.minimum(np.maximum(r, lo), hi)
            self.h[h] = dict(r=r, rw=rw, up=(r >= WTH[h]).astype(float), dn=(r <= LTH[h]).astype(float),
                             spx=spx_at(j + h) / spx_at(j) - 1)

    def quint(self, keep, val):
        order = sorted(keep, key=lambda p: (val[p], syms[self.idx[p]]))
        n = len(order)
        return {p: 5 * k // n for k, p in enumerate(order)}

    def event(self, s, h):
        z = self.h.get(h)
        if z is None:
            return None
        p = self.pos[s]
        mates = np.flatnonzero(self.cell == self.cell[p]) if self.cell[p] >= 0 else None
        r, rw = z['r'][p], z['rw'][p]
        e = dict(r=r, U=z['r'].mean(), spx=z['spx'], vq=int(self.vq[p]), up=z['up'][p], dn=z['dn'][p])
        e['M_raw'] = r - e['U']
        e['M_win'] = rw - z['rw'].mean()
        e['spx_raw'] = r - z['spx']
        e['W'] = z['up'][p] - z['up'].mean()
        e['L'] = z['dn'][p] - z['dn'].mean()
        e['A'] = e['W'] - e['L']
        if mates is not None:
            e['pW'], e['pL'] = z['up'][mates].mean(), z['dn'][mates].mean()
            e['MM_win'] = rw - z['rw'][mates].mean()
            e['W_M'], e['L_M'] = z['up'][p] - e['pW'], z['dn'][p] - e['pL']
            e['A_M'] = e['W_M'] - e['L_M']
        return e


# ---------------------------------------------------------------- 앵커 점검 (§1 기간)
j0 = bisect.bisect_left(days, ENTRY0)
g0 = j0 - 1
liq = np.nansum(C[:, g0 - 19:g0 + 1] * V[:, g0 - 19:g0 + 1], 1) / np.maximum(has[:, g0 - 19:g0 + 1].sum(1), 1)
base = has[:, g0] & (np.nan_to_num(C[:, g0]) >= 5) & (liq >= 1e6)
share = has[base, g0 - 20].mean()
print('첫 진입일', days[j0], '과거 창 시작 봉 비율 %.4f (분모 %d)' % (share, base.sum()))
if share < .90:
    sys.exit('90% 미만 — 멈춤')

# ---------------------------------------------------------------- 내부자 사건 (§2)
con = ro('us_fundamentals.db')
bought = set()                              # (issuer, owner, 해, 달) — 플래그·단가 무관
for ic, oc, td in con.execute("SELECT issuer_cik,owner_cik,trans_date FROM insider_tx WHERE code='P' AND shares>0"):
    try:
        bought.add((ic, oc, int(td[:4]), int(td[5:7])))
    except (TypeError, ValueError):
        pass
rows = defaultdict(list)
for sym, ic, oc, off, td, code, sh, px, sa, fl in con.execute(
        "SELECT symbol,issuer_cik,owner_cik,is_officer,trans_date,code,shares,price,shares_after,filed FROM insider_tx "
        "WHERE (is_officer=1 OR is_director=1) AND shares>0 AND price>0 AND code IN ('P','S') AND symbol IS NOT NULL"):
    try:
        f = dt.date.fromisoformat(fl).toordinal()
    except (TypeError, ValueError):
        continue
    if code == 'P':
        try:
            y, m = int(td[:4]), int(td[5:7])
            if all((ic, oc, y - k, m) in bought for k in (1, 2, 3)):
                continue
        except (TypeError, ValueError):
            pass
    rows[sym.strip().upper()].append((f, code, oc, off, td, sh, px, sa))


def clusters(win):
    """창 안의 행 → (N, 임원 있음, 단가 중앙)"""
    net, buys = defaultdict(list), defaultdict(list)
    for f, code, oc, off, td, sh, px, sa in win:
        net[oc].append(sh * px if code == 'P' else -sh * px)
        if code == 'P':
            buys[oc].append((off, td, sh, px, sa))
    who = [o for o in buys if round(math.fsum(net[o]), 2) > 0]
    owner_of, parent = {}, {o: o for o in who}

    def root(o):
        while parent[o] != o:
            o = parent[o]
        return o
    for o in who:
        for off, *key in buys[o]:
            if key[3] is None:
                continue
            k = tuple(key)
            if k in owner_of:
                parent[root(o)] = root(owner_of[k])
            else:
                owner_of[k] = o
    prices = sorted(b[3] for o in who for b in buys[o])
    return (len({root(o) for o in who}), any(b[0] == 1 for o in who for b in buys[o]),
            prices[len(prices) // 2] if prices else None)


raw_events = defaultdict(list)
for sym in sorted(rows):
    L = sorted(rows[sym], key=lambda t: t[0])
    fs = [t[0] for t in L]
    last = {}
    for F in sorted({t[0] for t in L if t[1] == 'P'}):
        N, off, med = clusters(L[bisect.bisect_left(fs, F - 29):bisect.bisect_right(fs, F)])
        for grp, hit in zip(GROUPS, (N == 1, N >= 2, N >= 3, N >= 2 and off)):
            if hit and not (grp in last and F - last[grp] <= 90):
                last[grp] = F
                raw_events[grp].append((sym, F, N, med))

memo, events = {}, defaultdict(list)
for grp in GROUPS:
    c = defaultdict(int)
    for sym, F, N, med in raw_events[grp]:
        fd = dt.date.fromordinal(F)
        j = bisect.bisect_right(days, fd.strftime('%Y%m%d'))
        if j >= nD or days[j] < ENTRY0:
            continue
        c['기간 안'] += 1
        if sym not in si or not has[si[sym], j]:
            c['시세 없음'] += 1
        if j not in memo:
            memo[j] = Day(j)
        if sym not in si or si[sym] not in memo[j].pos:
            continue
        c['가드 통과'] += 1
        if med < 5:
            c['단가<5'] += 1
            continue
        s = si[sym]
        events[grp].append(dict(symbol=sym, filed=fd.isoformat(), entry=days[j], N=N, s=s, j=j,
                                h={h: memo[j].event(s, h) for h in H}))
    print(grp, '중복 제거 뒤', len(raw_events[grp]), dict(c), '최종', len(events[grp]))

# ---------------------------------------------------------------- 통계 (§4)
IDX = {}


def boot(series):
    """월평균 배열 → 블록 3 · 6 별 (2.5, 97.5, 보정 하 · 상) 의 바깥쪽"""
    a = np.asarray(series, float)
    n = len(a)
    if n < 12:
        return None
    out = []
    for b in (3, 6):
        if (n, b) not in IDX:
            st = np.random.default_rng(20261231).integers(0, n, size=(20000, math.ceil(n / b)))
            IDX[n, b] = ((st[:, :, None] + np.arange(b)) % n).reshape(20000, -1)[:, :n]
        q = 2.5 / ALPHA_CELLS
        out.append(np.percentile(a[IDX[n, b]].mean(1), [2.5, 97.5, q, 100 - q]))
    lo, hi = np.minimum(*out), np.maximum(*out)
    return lo[0], hi[1], lo[2], hi[3]


STATS = ('M_win', 'M_raw', 'MM_win', 'W', 'L', 'A', 'W_M', 'L_M', 'A_M', 'spx_raw')
cells, monthly = {}, {}
for grp in GROUPS:
    for h in H:
        ev = [(e['entry'][:6], e['h'][h]) for e in events[grp] if e['h'][h]]
        bym = defaultdict(list)
        for m, z in ev:
            bym[m].append(z)
        months = sorted(m for m in bym if len(bym[m]) >= 5)
        put = lambda k, v: cells.__setitem__((grp, h, k), v)
        put('n_events', len(ev))
        put('n_months', len(months))
        for st in STATS:
            ser = {}
            for m in months:
                xs = [z[st] for z in bym[m] if st in z]
                if xs:
                    ser[m] = float(np.mean(xs))
            monthly[grp, h, st] = ser
            put(st, np.mean(list(ser.values())))
            ci = boot(list(ser.values()))
            if ci:
                put(st + '_lo95', ci[0]); put(st + '_hi95', ci[1])
                if st in ('M_win', 'A_M'):
                    put(st + '_lob', ci[2]); put(st + '_hib', ci[3])
        put('hit0', np.mean([z['r'] > 0 for _, z in ev]))
        put('hitU', np.mean([z['r'] > z['U'] for _, z in ev]))
        put('hitS', np.mean([z['r'] > z['spx'] for _, z in ev]))
        put('pooled_raw', np.mean([z['M_raw'] for _, z in ev]))
        put('pooled_win', np.mean([z['M_win'] for _, z in ev]))
        for nm, a, b in (('yr2324', '202311', '202412'), ('yr2025', '202501', '202512'), ('yr2026', '202601', '202612')):
            v = [x for m, x in monthly[grp, h, 'M_win'].items() if a <= m <= b]
            put(nm, np.mean(v) if v else float('nan'))
for grp in GROUPS[1:]:
    for h in H:
        for st in ('M_win', 'W_M', 'L_M', 'A_M'):
            a, b = monthly[grp, h, st], monthly['S1', h, st]
            d = [a[m] - b[m] for m in sorted(a.keys() & b.keys())]
            key = (grp + '-S1', h)
            cells[(*key, st)] = np.mean(d) if d else float('nan')
            ci = boot(d)
            if ci:
                cells[(*key, st + '_lo95')], cells[(*key, st + '_hi95')] = ci[:2]

# ---------------------------------------------------------------- 판정 (§5)
NAN = float('nan')
verdict = []
for grp in GROUPS:
    for h in H:
        g = lambda k: cells.get((grp, h, k), NAN)
        d = lambda k: cells.get((grp + '-S1', h, k), NAN)
        clus = grp != 'S1'
        net_raw = g('M_raw') - COST > 0
        if g('M_win_hi95') < 0:
            mean = '해로움'
        elif (g('M_win_lob') - COST > 0 and net_raw and min(g('yr2324'), g('yr2025'), g('yr2026')) - COST > 0
              and (not clus or d('M_win_lo95') > 0)):
            mean = '통과'
        elif g('M_win_lo95') - COST > 0:
            mean = '기움' if net_raw else '원 수익과 어긋남'
        elif g('M_win_lo95') > 0:
            mean = '비용 전에만 양(+)'
        elif g('M_win_hi95') - COST < 0:
            mean = '비용 뒤 음(−)'
        else:
            mean = '근거 없음'
        if g('A_M_hi95') < 0:
            tail = '거꾸로'
        elif g('W_M_lo95') > 0 and g('L_M') > 0:
            tail = '복권형'
        elif g('A_M_lob') > 0 and g('W_M_lo95') > 0 and g('L_M') <= 0 and (not clus or d('A_M_lo95') > 0):
            tail = '통과'
        elif g('A_M_lo95') > 0 and g('W_M_lo95') > 0 and g('L_M') <= 0:
            tail = '기움'
        elif g('A_M_lo95') > 0:
            tail = '급락이 적음(우측 꼬리 아님)'
        else:
            tail = '근거 없음'
        draft = (clus and mean in ('통과', '기움') and tail in ('통과', '기움') and g('MM_win_lo95') > 0
                 and d('M_win') > 0 and d('A_M') > 0)
        tags = []
        if mean in ('통과', '기움', '원 수익과 어긋남', '비용 전에만 양(+)'):
            if not g('MM_win_lo95') > 0: tags.append('규모 · 변동성 구성과 구분 안 됨')
            if clus and not d('M_win_lo95') > 0: tags.append('단독 매수와 구분 안 됨')
        if clus and tail in ('통과', '기움', '급락이 적음(우측 꼬리 아님)') and not d('A_M_lo95') > 0:
            tags.append('꼬리: 단독 매수와 구분 안 됨')
        verdict.append((grp, h, mean, tail, int(bool(draft))))
        print(grp, h, mean, '|', tail, '| draft', draft, '|', '; '.join(tags))


def dump(name, head, it):
    with open(os.path.join(OUT, name), 'w', newline='', encoding='utf-8-sig') as fp:
        w = csv.writer(fp); w.writerow(head); w.writerows(it)


dump('r_cells.csv', ['group', 'h', 'stat', 'value'], [(*k, repr(float(v))) for k, v in cells.items()])
dump('r_events.csv', ['group', 'symbol', 'filed', 'entry', 'N', 'r20', 'r40', 'r60'],
     [(g, e['symbol'], e['filed'], e['entry'], e['N'], *[repr(float(e['h'][h]['r'])) if e['h'][h] else '' for h in H])
      for g in GROUPS for e in sorted(events[g], key=lambda e: (e['entry'], e['symbol']))])
dump('r_verdict.csv', ['group', 'h', 'mean', 'tail', 'draft'], verdict)

# ---------------------------------------------------------------- 산출물 밖 확인 셋
k2 = [e for e in events['K2'] if e['h'][60]]
print('\n(1) K2 r60 상위 10')
for e in sorted(k2, key=lambda e: -e['h'][60]['r'])[:10]:
    p = C[e['s'], e['j']:e['j'] + 61]
    d_ = [days[k] for k in range(e['j'], e['j'] + 61) if has[e['s'], k]]
    q = p[~np.isnan(p)]; ratio = q[1:] / q[:-1]; k = int(np.argmax(ratio)); kk = int(np.argmin(ratio))
    v = V[e['s'], e['j']:e['j'] + 61]
    print(e['symbol'], e['entry'], 'r60 %.3f' % e['h'][60]['r'], '종가 %.3f→%.3f' % (q[0], q[-1]), '봉', len(q),
          '최대 하루비율 %.2f@%s 최소 %.2f@%s' % (ratio[k], d_[k + 1], ratio[kk], d_[kk + 1]),
          '거래대금 중앙 %.1fM' % (np.nanmedian(p * v) / 1e6))
print('5배/1/5 점프 사건:')
for g in GROUPS:
    for h in H:
        bad = []
        for e in events[g]:
            if e['h'][h]:
                q = C[e['s'], e['j']:e['j'] + h + 1]; q = q[~np.isnan(q)]; ra = q[1:] / q[:-1]
                if len(ra) and (ra.max() >= 5 or ra.min() <= .2): bad.append((e['symbol'], e['entry'], round(e['h'][h]['r'], 3)))
        print(' ', g, h, bad)
up = defaultdict(int); al = defaultdict(int)
for e in k2:
    al[e['entry'][:6]] += 1; up[e['entry'][:6]] += int(e['h'][60]['up'])
tot = sum(up.values()); t3 = sorted(up.items(), key=lambda t: -t[1])[:3]
print('(2) K2 h60 우측 적중', tot, '/', len(k2), [(m, n, al[m], round(n / tot, 4)) for m, n in t3])
print('(3) 변동성 5분위(0=낮음) h60: n, W, 칸 pW, L, 칸 pL')
for g in ('K2', 'S1'):
    for q in range(-1, 5):
        z = [e['h'][60] for e in events[g] if e['h'][60] and e['h'][60]['vq'] == q]
        if z:
            f = lambda k: np.mean([x.get(k, np.nan) for x in z])
            print(g, q, len(z), 'W %.4f base %.4f | L %.4f base %.4f' % (f('up'), f('pW'), f('dn'), f('pL')))
