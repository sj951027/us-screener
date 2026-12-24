import sqlite3, sys, pandas as pd, numpy as np
D = sys.argv[1]
ro = lambda f: sqlite3.connect('file:%s/%s?mode=ro' % (D, f), uri=True)
o = ro('us_options.db'); px = ro('us_ohlcv.db')
pd.set_option('display.width', 250); pd.set_option('display.max_rows', 500)
od = pd.read_sql('select date,symbol,expiry,dte,call_oi,put_oi,atm_iv_call,atm_iv_put,skew_iv from option_daily', o)
od['date'] = od['date'].astype(str)
print('option_daily rows', len(od), 'date', od.date.min(), od.date.max(), 'sessions', od.date.nunique(), 'symbols', od.symbol.nunique())
g = od.groupby('date')
s = pd.DataFrame({'rows': g.size(), 'syms': g.symbol.nunique(),
                  'put_ok': g.atm_iv_put.apply(lambda x: (x >= 0.08).mean()),
                  'put_nn': g.atm_iv_put.apply(lambda x: x.notna().mean()),
                  'oi0': g.apply(lambda d: ((d.call_oi.fillna(0) + d.put_oi.fillna(0)) == 0).mean()),
                  'skew0': g.skew_iv.apply(lambda x: (x == 0).sum())})
s['good'] = s.put_ok >= 0.90
print('syms/session quantiles', s.syms.quantile([0, .05, .25, .5, .75, .95, 1]).round(0).tolist())
print('sessions syms<800:', int((s.syms < 800).sum()), ' <100:', int((s.syms < 100).sum()))
print('good sessions', int(s.good.sum()), 'bad', int((~s.good).sum()))
print('bad max put_ok', round(s[~s.good].put_ok.max(), 4), 'good min put_ok', round(s[s.good].put_ok.min(), 4))
s['ym'] = s.index.str[:6]
m = s.groupby('ym').agg(sessions=('rows', 'size'), good=('good', 'sum'), rows=('rows', 'sum'), syms_med=('syms', 'median'),
                        put_ok_med=('put_ok', 'median'), put_ok_min=('put_ok', 'min'), put_ok_max=('put_ok', 'max'), skew0=('skew0', 'sum'))
od['ym'] = od.date.str[:6]
m['oi0_rowshare'] = od.groupby('ym').apply(lambda d: ((d.call_oi.fillna(0) + d.put_oi.fillna(0)) == 0).mean())
print(m.round(3).to_string()); print(s[s.good][['syms']].T.to_string())
print('skew_iv=0 rows total', int((od.skew_iv == 0).sum()), 'skew notnull', int(od.skew_iv.notna().sum()))
print('oi0 rows total share', round(((od.call_oi.fillna(0) + od.put_oi.fillna(0)) == 0).mean(), 4))
print('--- sessions >= 20261201'); print(s[s.index >= '20261201'][['rows', 'syms', 'put_ok', 'put_nn', 'oi0', 'good']].round(3))
print('--- good session list'); print(' '.join(s[s.good].index))
print('good sessions with syms>=800:', int((s.good & (s.syms >= 800)).sum()))
# calendar
cal = pd.read_sql("select date, count(*) n from daily_ohlcv where date>='20260801' group by date", px)
cal['date'] = cal['date'].astype(str)
print('ohlcv date fmt sample', cal.date.head(2).tolist(), 'n median', cal.n.median())
big = cal[cal.n >= 0.5 * cal.n.median()]
tdays = [d for d in big.date if s.index.min() <= d <= s.index.max()]
print('trading days in range (>=50% of median rows)', len(tdays), ' thin days excluded:', cal[(cal.n < 0.5 * cal.n.median()) & (cal.date >= s.index.min())].values.tolist())
print('trading days w/o option snapshot', [d for d in tdays if d not in s.index])
print('option sessions not in trading days', [d for d in s.index if d not in set(big.date)])
# option_term
ot = pd.read_sql('select * from option_term', o); ot['date'] = ot['date'].astype(str)
print('option_term rows', len(ot))
for d, x in ot.groupby('date'):
    ne = x.groupby('symbol').size()
    print(d, 'rows', len(x), 'syms', x.symbol.nunique(), 'expiries/sym dist', ne.value_counts().sort_index().to_dict(), 'dte range', x.dte.min(), x.dte.max())
    print('   near_n dist', x.near_n.value_counts(dropna=False).sort_index().to_dict())
    print('   near_quoted dist', x.near_quoted.value_counts(dropna=False).sort_index().to_dict())
    print('   near_quoted/near_n mean', round((x.near_quoted / x.near_n).mean(), 3), ' rows ==1.0:', round(((x.near_quoted / x.near_n) == 1).mean(), 3))
# ported from us_options_collector.py L294-299 (_at_strike), L302-312 (const_maturity), L315-333 (term_metrics); constants below
SKEW_MONEYNESS = float(sys.argv[2]); TERM_TARGETS = (30, 60)
def at(r, leg, target):
    k0, v0, k1, v1 = (r[f"{leg}_{c}"] for c in ("k_lo", "iv_lo", "k_hi", "iv_hi"))
    if any(v is None or v != v for v in (k0, v0, k1, v1)): return None
    return v0 if k1 == k0 else v0 + (v1 - v0) * (target - k0) / (k1 - k0)
def cm(points, days):
    pts = [(d, v) for d, v in points if v is not None]
    lo = max((p for p in pts if p[0] <= days), default=None); hi = min((p for p in pts if p[0] >= days), default=None)
    if not lo or not hi: return None
    if lo[0] == hi[0]: return lo[1]
    w = (days - lo[0]) / (hi[0] - lo[0])
    return ((lo[1] ** 2 * lo[0] * (1 - w) + hi[1] ** 2 * hi[0] * w) / days) ** 0.5
def tm(rows):
    atm, put, otm = [], [], []
    for r in rows:
        c, p = at(r, 'c', r['spot']), at(r, 'p', r['spot'])
        atm.append((r['dte'], (c + p) / 2 if c is not None and p is not None else None))
        q = at(r, 'q', r['spot'] * SKEW_MONEYNESS)
        if q is not None and p is not None and (r['q_k_lo'], r['q_k_hi']) != (r['p_k_lo'], r['p_k_hi']):
            put.append((r['dte'], p)); otm.append((r['dte'], q))
    iv30, iv60 = (cm(atm, t) for t in TERM_TARGETS)
    a, b = cm(otm, 30), cm(put, 30)
    return {'iv30': iv30, 'skew30': a - b if a is not None and b is not None else None,
            'slope': iv60 - iv30 if iv30 is not None and iv60 is not None else None}
ot = ot.astype(object).where(ot.notna(), None)
for d, x in ot.sort_values(['symbol', 'dte']).groupby('date'):
    res = pd.DataFrame([tm(v.to_dict('records')) for _, v in x.groupby('symbol')]).astype(float)
    n = len(res)
    print(d, 'syms', n, '| iv30', int(res.iv30.notna().sum()), round(res.iv30.notna().mean(), 3), '| skew30', int(res.skew30.notna().sum()), round(res.skew30.notna().mean(), 3),
          '| slope', int(res.slope.notna().sum()), round(res.slope.notna().mean(), 3), '| all3', int(res.notna().all(axis=1).sum()))
    sl = res.slope.dropna()
    print('   slope<0 share (of computed)', round((sl < 0).mean(), 3), 'n', int((sl < 0).sum()), '| iv30 q5/50/95', res.iv30.quantile([.05, .5, .95]).round(3).tolist(),
          '| skew30 q5/50/95', res.skew30.quantile([.05, .5, .95]).round(3).tolist(), '| slope q5/50/95', sl.quantile([.05, .5, .95]).round(3).tolist(), '| skew30<=0 share', round((res.skew30.dropna() <= 0).mean(), 3))
print('--- snapshot_log last 20')
print(pd.read_sql('select date,planned,done,fail,empty,cut,seconds,started_utc from snapshot_log order by date desc limit 20', o).to_string())
