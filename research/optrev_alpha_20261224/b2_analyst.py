import sqlite3, sys, pandas as pd, numpy as np, datetime as dt
D = sys.argv[1]
ro = lambda f: sqlite3.connect('file:%s/%s?mode=ro' % (D, f), uri=True)
a = ro('us_analyst.db'); o = ro('us_options.db'); px = ro('us_ohlcv.db'); fu = ro('us_fundamentals.db'); sv = ro('us_shortvol.db')
pd.set_option('display.width', 250); pd.set_option('display.max_rows', 500); pd.set_option('display.max_columns', 50)
e = pd.read_sql('select * from eps_snapshot', a); e['date'] = e['date'].astype(str)
print('eps rows', len(e), 'date', e.date.min(), e.date.max(), 'sessions', e.date.nunique(), 'symbols ever', e.symbol.nunique())
ns = e.groupby('date').symbol.nunique()
print('syms/session q', ns.quantile([0, .05, .5, .95, 1]).tolist(), ' sessions <480:', ns[ns < 480].to_dict())
print('periods', e.period.value_counts().to_dict())
cols = ['eps_cur', 'eps_7d', 'eps_30d', 'eps_60d', 'eps_90d', 'up7', 'up30', 'down7', 'down30', 'n_analysts']
print('non-null share by period'); print(e.groupby('period')[cols].agg(lambda x: x.notna().mean()).round(3).to_string())
y = e[e.period == '0y'].copy()
print('n_analysts 0y q5/25/50/75/95', y.n_analysts.quantile([.05, .25, .5, .75, .95]).tolist(), ' <3 share', round((y.n_analysts < 3).mean(), 3))
y['d'] = pd.to_datetime(y.date)
cur = y.set_index(['symbol', 'd']).eps_cur
def match(col, lags):
    for k in lags:
        t = y[['symbol', 'd', col]].dropna().copy(); t['d0'] = t.d - pd.Timedelta(days=k)
        t = t.join(cur.rename('old'), on=['symbol', 'd0']).dropna()
        if len(t): print('   %s vs eps_cur at session D-%d cal days: n=%d match(|diff|<=0.005)=%.3f  median|diff|=%.4f' % (col, k, len(t), ((t[col] - t.old).abs() <= 0.005).mean(), (t[col] - t.old).abs().median()))
print('yahoo-lagged vs own snapshots (0y)'); match('eps_7d', range(4, 10)); match('eps_30d', range(27, 34)); match('eps_60d', range(58, 63))
# day-to-day
sess = sorted(y.date.unique()); nxt = dict(zip(sess[1:], sess[:-1]))
y['prev'] = y.date.map(nxt)
p0 = y.set_index(['symbol', 'date']).eps_cur.rename('prev0y')
p1 = e[e.period == '+1y'].set_index(['symbol', 'date']).eps_cur.rename('prev1y')
t = y.join(p0, on=['symbol', 'prev']).join(p1, on=['symbol', 'prev']).dropna(subset=['eps_cur', 'prev0y'])
t['chg'] = (t.eps_cur - t.prev0y).abs() > 1e-9
print('share of symbols whose 0y eps_cur changed vs previous session: median over sessions %.3f, q5 %.3f, q95 %.3f (n sessions %d)' % (t.groupby('date').chg.mean().median(), t.groupby('date').chg.mean().quantile(.05), t.groupby('date').chg.mean().quantile(.95), t.date.nunique()))
big = t[(t.prev0y.abs() > 0.05) & ((t.eps_cur / t.prev0y - 1).abs() >= 0.30)]
print('0y jumps >=30%% (|prev|>0.05): %d symbol-days, %d symbols' % (len(big), big.symbol.nunique()))
roll = big[big.prev1y.notna() & ((big.eps_cur - big.prev1y).abs() <= np.maximum(0.05 * big.prev1y.abs(), 0.02))]
print('  of which close to prev-day +1y (<=5%% or 0.02): %d symbol-days, %d symbols; by month %s' % (len(roll), roll.symbol.nunique(), roll.date.str[:6].value_counts().sort_index().to_dict()))
# looser: any size, 0y today == +1y yesterday and differs from 0y yesterday
r2 = t[t.prev1y.notna() & ((t.eps_cur - t.prev1y).abs() <= 0.005) & ((t.eps_cur - t.prev0y).abs() > 0.02)]
print('  loose rollover (0y today within 0.005 of +1y yesterday, and >0.02 away from 0y yesterday): %d symbol-days, %d symbols; by month %s' % (len(r2), r2.symbol.nunique(), r2.date.str[:6].value_counts().sort_index().to_dict()))
# acceleration counts
y['rev30'] = (y.eps_cur - y.eps_30d) / y.eps_30d.abs(); y['revp'] = (y.eps_30d - y.eps_60d) / y.eps_60d.abs()
ok = y.eps_cur.notna() & y.eps_30d.notna() & y.eps_60d.notna()
small = ok & ((y.eps_30d.abs() < 0.05) | (y.eps_60d.abs() < 0.05))
print('rows with all three (0y) %d; share with |eps_30d|<0.05 or |eps_60d|<0.05: %.4f ; eps_30d<0 share %.3f' % (ok.sum(), small.sum() / ok.sum(), (y[ok].eps_30d < 0).mean()))
y['acc'] = ok & ~small & (y.rev30 > 0) & (y.rev30 > y.revp)
y['acc2'] = y.acc & ((y.up30 - y.down30) > 0)
y['pos'] = ok & ~small & (y.rev30 > 0)
g = y.groupby('date')[['pos', 'acc', 'acc2']].sum(); g['n'] = y.groupby('date').size()
full = g[g.n >= 480]
print('per session (full sessions n>=480, %d): rev30>0 median %d | accel median %d (min %d max %d) | accel & up30>down30 median %d (min %d max %d)' % (len(full), full.pos.median(), full.acc.median(), full.acc.min(), full.acc.max(), full.acc2.median(), full.acc2.min(), full.acc2.max()))
print('  share of session: accel %.3f, accel2 %.3f' % ((full.acc / full.n).median(), (full.acc2 / full.n).median()))
first = y[y.acc2].sort_values('date').groupby('symbol').date.first()
print('  distinct symbols ever in accel2: %d; ever in accel: %d' % (y[y.acc2].symbol.nunique(), y[y.acc].symbol.nunique()))
# new entries into accel2 (not in accel2 at previous session)
y['prev_acc2'] = pd.Series(list(zip(y.symbol, y.prev))).map(y.set_index(['symbol', 'date']).acc2.to_dict()).values
newin = y[y.acc2 & (y.prev_acc2 == False)]
print('  new entries into accel2 (was present & not accel2 previous session): total %d, per session median %.0f' % (len(newin), newin.groupby('date').size().reindex(full.index, fill_value=0).median()))
# ---- ratings
r = pd.read_sql('select symbol, ts, firm, action from rating_changes', a)
print('rating rows', len(r), 'ts', r.ts.min(), r.ts.max(), 'symbols', r.symbol.nunique(), 'firms', r.firm.nunique())
print('action', r.action.value_counts(dropna=False).to_dict())
r['ym'] = r.ts.str[:7]
print('2026 monthly', r[r.ts >= '2026'].groupby('ym').size().to_dict())
print('2026 monthly up only', r[(r.ts >= '2026') & (r.action == 'up')].groupby('ym').size().to_dict())
print('yearly up', r[r.action == 'up'].groupby(r.ts.str[:4]).size().loc['2019':].to_dict())
h = pd.read_sql('select * from history_done', a)
print('history_done symbols', len(h), 'n==0', int((h.n == 0).sum()), 'fetched range', h.fetched.min(), h.fetched.max(), 'sample', h.fetched.iloc[0])
h['fd'] = pd.to_datetime(h.fetched.astype(str).str[:10].str.replace('-', ''), format='%Y%m%d', errors='coerce')
mx = h.fd.max(); print('fetched within 30d of max(%s): %d ; by month %s' % (mx.date(), int((h.fd > mx - pd.Timedelta(days=30)).sum()), h.fd.dt.strftime('%Y%m').value_counts().sort_index().to_dict()))
print('fetched >= 2026-12-22:', int((h.fd >= '2026-12-22').sum()))
up = r[r.action == 'up'].copy(); up['d'] = pd.to_datetime(up.ts.str[:10]); up = up[up.d >= '2022-11-01'].sort_values(['symbol', 'd'])
def clusters(k):
    ev = []
    for s, x in up.groupby('symbol'):
        ds = x.d.values; fs = x.firm.values; last = None
        for i in range(len(ds)):
            w = ds[i] - ds[:i + 1] <= np.timedelta64(20, 'D')   # trailing 20 calendar days incl. today
            if len(set(fs[:i + 1][w])) >= k:
                if last is None or ds[i] - last > np.timedelta64(60, 'D'):
                    ev.append((s, ds[i]))
                    last = ds[i]
    return pd.DataFrame(ev, columns=['symbol', 'd'])
sc = pd.read_sql("select date, symbol from score_daily where model='us_mus_v0' and date=(select max(date) from score_daily where model='us_mus_v0')", px)
U = set(sc.symbol); print('latest us_mus_v0 session', sc.date.iloc[0], 'symbols', len(U))
elast = e.date.max(); E = set(e[e.date == elast].symbol)
olast = pd.read_sql('select max(date) m from option_daily', o).m.iloc[0]; O = set(pd.read_sql('select distinct symbol from option_daily where date=?', o, params=(olast,)).symbol)
for k in (2, 3):
    c = clusters(k); c['y'] = c.d.dt.year
    print('up-cluster >=%d firms/20d (60d collapse): by year' % k, c[c.y >= 2023].groupby('y').size().to_dict(),
          '| in latest universe', c[(c.y >= 2023) & c.symbol.isin(U)].groupby('y').size().to_dict(),
          '| in eps targets', c[(c.y >= 2023) & c.symbol.isin(E)].groupby('y').size().to_dict(),
          '| in option targets', c[(c.y >= 2023) & c.symbol.isin(O)].groupby('y').size().to_dict())
    c26 = c[c.y == 2026]; print('   2026 by month', c26.d.dt.strftime('%m').value_counts().sort_index().to_dict(), ' distinct symbols 2023+:', c[c.y >= 2023].symbol.nunique())
    print('   since 2026-09-28 (eps era):', int((c.d >= '2026-09-28').sum()), 'in eps targets', int(((c.d >= '2026-09-28') & c.symbol.isin(E)).sum()))
# ---- overlaps
lim = (pd.to_datetime(r.ts.max()[:10]) - pd.Timedelta(days=365)).strftime('%Y-%m-%d')
R = set(r[r.ts >= lim].symbol)
print('latest sessions: option', olast, len(O), '| eps', elast, len(E), '| score', sc.date.iloc[0], len(U), '| rating symbols last 365d (>=%s)' % lim, len(R))
print('O∩E', len(O & E), 'O∩U', len(O & U), 'E∩U', len(E & U), 'O∩E∩U', len(O & E & U), 'O∩E∩U∩R', len(O & E & U & R), 'O∩E∩R', len(O & E & R), 'E-O', len(E - O), 'E-U', len(E - U), 'O∩U∩R', len(O & U & R), 'U∩R', len(U & R))
T = set(pd.read_sql('select distinct date from option_term', o).date.astype(str)); print('sessions with both option_term & eps_snapshot:', sorted(T & set(e.date)))
gs = sys.argv[2].split(','); print('good option sessions ∩ eps sessions:', len(set(gs) & set(e.date)), ' good&>=800syms handled in b1')
# ---- earnings
ct = pd.read_sql('select cik, ticker from cik_ticker', fu); print('cik_ticker rows', len(ct), 'tickers', ct.ticker.nunique(), 'ciks', ct.cik.nunique())
OE = O & E
m = ct[ct.ticker.isin(E)]; print('eps targets matched in cik_ticker: %d / %d ; unmatched sample %s' % (m.ticker.nunique(), len(E), sorted(E - set(m.ticker))[:15]))
ev = pd.read_sql("select cik, filed, accepted from earnings_events where is_earnings=1 and filed>='2025-10-01'", fu)
if len(ev) == 0: ev = pd.read_sql("select cik, filed, accepted from earnings_events where is_earnings=1 and filed>='20251001'", fu)
print('earnings filed sample', ev.filed.iloc[0], 'max', ev.filed.max(), 'rows', len(ev))
ev['q'] = pd.PeriodIndex(pd.to_datetime(ev.filed.astype(str)), freq='Q').astype(str)
for name, S in (('eps targets', E), ('option∩eps', OE), ('latest universe', U)):
    x = ev.merge(ct[ct.ticker.isin(S)].drop_duplicates('cik'), on='cik')
    print(name, 'earnings 8-K 2.02 by quarter', x.groupby('q').size().to_dict(), '| distinct cik', x.groupby('q').cik.nunique().to_dict())
x = ev.merge(ct[ct.ticker.isin(E)].drop_duplicates('cik'), on='cik')
print('eps-target earnings events since 2026-09-28:', int((pd.to_datetime(x.filed.astype(str)) >= '2026-09-28').sum()), ' since 2026-12-23:', int((pd.to_datetime(x.filed.astype(str)) >= '2026-12-23').sum()))
# ---- shortvol coverage
d20 = [str(v[0]) for v in sv.execute('select distinct date from short_volume_daily order by date desc limit 20')][::-1]
print('shortvol last 20 dates', d20[0], d20[-1])
q = pd.read_sql('select date, symbol, total_vol from short_volume_daily where date>=?', sv, params=(d20[0],)); q['date'] = q['date'].astype(str)
for name, S in (('option∩eps', OE), ('option targets', O), ('O∩E∩U', O & E & U)):
    x = q[q.symbol.isin(S) & (q.total_vol > 0)]
    per = x.groupby('symbol').size().reindex(sorted(S), fill_value=0)
    print(name, 'n', len(S), 'symbol-day coverage %.4f' % (len(x) / (len(S) * 20)), ' symbols with 20/20: %d, >=15: %d, 0: %d' % ((per == 20).sum(), (per >= 15).sum(), (per == 0).sum()), 'zero sample', per[per == 0].index[:10].tolist())
print(pd.read_sql('select * from run_log order by date desc limit 6', a).to_string())
