# 읽기 전용. 앞으로의 수익은 계산하지 않는다(특징·건수만).
import sqlite3, sys, datetime as dt
import numpy as np, pandas as pd, warnings
warnings.filterwarnings('ignore'); sys.stdout.reconfigure(encoding='utf-8')
base = sys.argv[1]
def ro(n): return sqlite3.connect('file:' + base + '/' + n + '?mode=ro', uri=True)
oh = ro('us_ohlcv.db'); sv = ro('us_shortvol.db'); fu = ro('us_fundamentals.db'); mk = ro('us_market.db')
pct = lambda a, b: f'{100.0*a/b:.1f}%' if b else 'n/a'

print('market series:', mk.execute("select series,count(*),min(date),max(date) from market_daily group by series").fetchall())
px = pd.read_sql("select symbol,date,close,volume from daily_ohlcv", oh)
dc = px.groupby('date').size()
print('ohlcv dates', len(dc), 'rows/date quantiles', dc.quantile([0, .01, .05, .5, 1]).tolist())
print('dates with <1000 rows:', dc[dc < 1000].to_dict() if (dc < 1000).sum() < 40 else (dc < 1000).sum())
print('rows/date at selected:', {d: int(dc.get(d, 0)) for d in ['20211130','20220104','20220617','20230103','20230712','20230713','20230801','20240801','20261215','20261222','20261223']})
cal = sorted(dc[dc >= 300].index)
spx = [r[0] for r in mk.execute("select date from market_daily where series in ('SPX','^GSPC','GSPC') order by date")]
if spx:
    s1, s2 = set(cal), set(d for d in spx if d >= cal[0])
    print('cal', len(cal), cal[0], 'spx', len(s2), 'cal-spx(>=20230718)', [d for d in sorted(s1 - s2) if d >= '20230718'][:10], 'spx-cal', sorted(s2 - s1)[:10], 'cal days>=20230501', sum(d >= '20230501' for d in cal))
D = {d: i for i, d in enumerate(cal)}; T = len(cal)
syms = sorted(px.symbol.unique()); S = {s: j for j, s in enumerate(syms)}; N = len(syms)
px = px[px.date.isin(D)]
ri = px.date.map(D).values; ci = px.symbol.map(S).values
C = np.full((T, N), np.nan); V = np.full((T, N), np.nan)
C[ri, ci] = px.close.values; V[ri, ci] = px.volume.values
C[C <= 0] = np.nan
del px

sh = pd.read_sql("select date,symbol,short_vol,short_exempt_vol,total_vol from short_volume_daily", sv)
sh['svr'] = sh.short_vol / sh.total_vol
print('\n## 2 svr 전체 행', len(sh), 'quantiles 5/25/50/75/95:', sh.svr.quantile([.05, .25, .5, .75, .95]).round(4).tolist(), 'mean', round(sh.svr.mean(), 4))
print('svr==0 rows', int((sh.svr == 0).sum()), 'svr==1 rows', int((sh.svr >= 1).sum()))
print('exempt: sum(exempt)/sum(short)=', round(sh.short_exempt_vol.sum() / sh.short_vol.sum(), 5), ' sum(exempt)/sum(total)=', round(sh.short_exempt_vol.sum() / sh.total_vol.sum(), 5),
      ' 행별 exempt/total 중앙·95%·99%:', (sh.short_exempt_vol / sh.total_vol).quantile([.5, .95, .99]).round(5).tolist(), ' exempt>0 행 비율', pct((sh.short_exempt_vol > 0).sum(), len(sh)))
print('shortvol symbols not in ohlcv:', len(set(sh.symbol) - set(syms)), ' dates not in cal:', sorted(set(sh.date) - set(cal)))
sh = sh[sh.date.isin(D) & sh.symbol.isin(S)]
ri = sh.date.map(D).values; ci = sh.symbol.map(S).values
R = np.full((T, N), np.nan); TV = np.full((T, N), np.nan)
R[ri, ci] = sh.svr.values; TV[ri, ci] = sh.total_vol.values
del sh

def rsum(A, w, lag=0):
    """행 i 에 대해 i-lag-w+1 .. i-lag 의 (합, 유효 개수)"""
    ok = np.isfinite(A)
    cs = np.vstack([np.zeros((1, A.shape[1])), np.cumsum(np.where(ok, A, 0.0), axis=0)])
    cn = np.vstack([np.zeros((1, A.shape[1]), dtype=np.int32), np.cumsum(ok, axis=0, dtype=np.int32)])
    out_s = np.full(A.shape, np.nan); out_n = np.zeros(A.shape, dtype=np.int32)
    hi = np.arange(A.shape[0]) - lag + 1; lo = hi - w
    m = lo >= 0
    out_s[m] = cs[hi[m]] - cs[lo[m]]; out_n[m] = cn[hi[m]] - cn[lo[m]]
    return out_s, out_n

# 가드: 그날 종가>=5, 앵커일 포함 직전 20거래일 평균 거래대금>=1e6(유효 15일 이상), 앵커일 포함 직전 63거래일 중 종가 60일 이상
AMT = C * V
a_s, a_n = rsum(AMT, 20); amt20 = np.where(a_n >= 15, a_s / np.maximum(a_n, 1), np.nan)
_, c63 = rsum(C, 63)
G = (C >= 5) & (amt20 >= 1e6) & (c63 >= 60)
_, n20 = rsum(R, 20, lag=1); _, n60 = rsum(R, 60, lag=1)

# 분모 비교
ratio = TV / V
m = np.isfinite(ratio) & (V > 0)
print('\n## 2b total_vol / daily_ohlcv.volume (같은 날·심볼, volume>0) n=', int(m.sum()))
print(' 전체 분위 5/25/50/75/95:', np.round(np.nanquantile(ratio[m], [.05, .25, .5, .75, .95]), 3).tolist(), ' >1 비율', pct((ratio[m] > 1).sum(), m.sum()))
mg = m & G
print(' 가드 통과 종목·날 n=', int(mg.sum()), '분위 5/25/50/75/95:', np.round(np.nanquantile(ratio[mg], [.05, .25, .5, .75, .95]), 3).tolist(), ' >1 비율', pct((ratio[mg] > 1).sum(), mg.sum()))
for y in ['2023', '2024', '2025', '2026']:
    rows = [i for i, d in enumerate(cal) if d[:4] == y]
    mm = mg[rows]
    print('  ', y, 'n', int(mm.sum()), '가드 중앙값', round(float(np.nanmedian(ratio[rows][mm])), 3))
print(' 가드 통과 종목·날 svr 분위 5/25/50/75/95:', np.round(np.nanquantile(R[G & np.isfinite(R)], [.05, .25, .5, .75, .95]), 4).tolist())
print(' 가드 통과 종목·날 중 svr 있는 비율(20230502~):', pct((G & np.isfinite(R))[D['20230502']:].sum(), G[D['20230502']:].sum()))

# 3 월초 앵커 표
print('\n## 3 월초 앵커 | 가드N | 21d | 63d | 126d | 252d 전 종가 보유 | svr20>=15 | svr60>=45')
months = sorted(set(d[:6] for d in cal if '202308' <= d[:6] <= '202612'))
for mth in months:
    i = min(D[d] for d in cal if d[:6] == mth); g = G[i]; n = int(g.sum())
    cells = [pct((g & np.isfinite(C[i - k])).sum(), n) if i - k >= 0 else 'n/a' for k in (21, 63, 126, 252)]
    print(f'| {cal[i]} | {n} | ' + ' | '.join(cells) + f' | {pct((g & (n20[i] >= 15)).sum(), n)} | {pct((g & (n60[i] >= 45)).sum(), n)} |')

# 5 z
s5, k5 = rsum(R, 5, lag=1); svr5 = np.where(k5 >= 4, s5 / np.maximum(k5, 1), np.nan)
b_s, b_n = rsum(R, 60, lag=6); b_q, _ = rsum(R * R, 60, lag=6)
mu = b_s / np.maximum(b_n, 1); var = (b_q - b_n * mu * mu) / np.maximum(b_n - 1, 1)
sd = np.sqrt(np.where(var > 1e-12, var, np.nan))
Z = np.where(b_n >= 45, (svr5 - mu) / sd, np.nan)
ZV = G & np.isfinite(Z)
i0 = min(D[d] for d in cal if d >= '20240801'); i1 = T
ret5 = np.full((T, N), np.nan); ret5[5:] = C[5:] / C[:-5] - 1   # 앵커일까지의 직전 5거래일 수익(특징)
LOG = np.full((T, N), np.nan); LOG[1:] = np.log(C[1:] / C[:-1])
l_s, l_n = rsum(LOG, 63); l_q, _ = rsum(LOG * LOG, 63)
lm = l_s / np.maximum(l_n, 1); rv63 = np.sqrt(np.maximum((l_q - l_n * lm * lm) / np.maximum(l_n - 1, 1), 0)); rv63[l_n < 40] = np.nan

def fold(F, lo, hi, gap=20):
    tot = 0
    for j in np.where(F[lo:hi].any(axis=0))[0]:
        last = -10**9
        for i in np.where(F[lo:hi, j])[0]:
            if i - last > gap: tot += 1; last = i
    return tot
def block(name, lo, hi):
    anchors = list(range(lo, hi, 5))
    zv = ZV[lo:hi]
    print(f'\n### {name}: {cal[lo]}~{cal[hi-1]} 거래일 {hi-lo} · 주간 앵커 {len(anchors)}')
    print(' 가드 통과 종목·날', int(G[lo:hi].sum()), ' 그중 z 유효', int(zv.sum()), pct(zv.sum(), G[lo:hi].sum()), ' 하루 평균 z 유효 종목', round(zv.sum() / (hi - lo)))
    flags = {'z<=-2': ZV & (Z <= -2), 'z<=-1.5': ZV & (Z <= -1.5), 'z>=+2': ZV & (Z >= 2),
             'z<=-2 & ret5>0': ZV & (Z <= -2) & (ret5 > 0), 'z<=-1.5 & ret5>0': ZV & (Z <= -1.5) & (ret5 > 0)}
    for k, F in flags.items():
        per = np.array([F[a].sum() for a in anchors])
        print(f' {k}: 종목·날 {int(F[lo:hi].sum())} ({pct(F[lo:hi].sum(), zv.sum())}) · 서로 다른 종목 {int(F[lo:hi].any(axis=0).sum())} · 앵커당 평균 {per.mean():.1f} 중앙 {np.median(per):.0f} 최소 {per.min()} 최대 {per.max()} · 10종목 미만 앵커 {int((per < 10).sum())}/{len(anchors)} · 20거래일 접기 {fold(F, lo, hi)}')
    r5 = ZV[lo:hi] & np.isfinite(ret5[lo:hi])
    print(' (참고) z 유효 종목·날 중 ret5>0 비율', pct((r5 & (ret5[lo:hi] > 0)).sum(), r5.sum()), ' z<=-2 중 ret5>0 비율', pct((flags['z<=-2 & ret5>0'][lo:hi]).sum(), (flags['z<=-2'][lo:hi] & np.isfinite(ret5[lo:hi])).sum()))
    return flags
block('참고(앞 구간)', min(D[d] for d in cal if d >= '20230901'), i0)
flags = block('본 구간', i0, i1)
for y in ['2024', '2025', '2026']:
    rows = [i for i in range(i0, i1) if cal[i][:4] == y]
    print('  ', y, '거래일', len(rows), 'z<=-2', int(flags['z<=-2'][rows].sum()), 'z<=-1.5', int(flags['z<=-1.5'][rows].sum()), 'z>=2', int(flags['z>=+2'][rows].sum()), 'z<=-2&ret5>0', int(flags['z<=-2 & ret5>0'][rows].sum()))
print(' z 분위(본 구간, 가드) 1/5/25/50/75/95/99:', np.round(np.nanquantile(Z[i0:i1][ZV[i0:i1]], [.01, .05, .25, .5, .75, .95, .99]), 2).tolist())

# 구성
def rankpct(X, mask):
    df = pd.DataFrame(np.where(mask, X, np.nan)); return df.rank(axis=1, pct=True).values
Gz = ZV.copy(); Gz[:i0] = False
ra = rankpct(amt20, Gz); rr = rankpct(rv63, Gz)
for k in ['z<=-2', 'z<=-2 & ret5>0', 'z>=+2']:
    F = flags[k].copy(); F[:i0] = False; n = F.sum()
    print(f'\n### 구성 {k} (n={int(n)}) — 비교 기준 = 같은 날 가드·z 유효 종목')
    print('  종가 $10 미만:', pct((F & (C < 10)).sum(), n), ' (유니버스', pct((Gz & (C < 10)).sum(), Gz.sum()), ')  종가 중앙값', round(float(np.nanmedian(C[F])), 2), '(유니버스', round(float(np.nanmedian(C[Gz])), 2), ')')
    print('  20일 거래대금 3분위 하/중/상:', [pct((F & (ra > a) & (ra <= b)).sum(), n) for a, b in ((0, 1/3), (1/3, 2/3), (2/3, 1))])
    q = [(F & (rr > a / 5) & (rr <= (a + 1) / 5)).sum() for a in range(5)]
    print('  63일 일수익 표준편차 5분위 Q1(낮음)~Q5(높음):', [pct(x, sum(q)) for x in q], ' rv 결측', int(n - sum(q)))

# 6 실적 공시
print('\n## 6 실적 공시 × svr 급락')
latest = [r[0] for r in oh.execute("select symbol from score_daily where model='us_mus_v0' and date=(select max(date) from score_daily where model='us_mus_v0')")]
ct = pd.read_sql("select cik,ticker from cik_ticker", fu); ct['t'] = ct.ticker.str.upper().str.replace('.', '-', regex=False).str.replace('/', '-', regex=False)
print(' 최신 us_mus_v0 종목', len(latest), ' cik_ticker 에 붙는 종목', len(set(latest) & set(ct.t)), ' (원 표기 그대로면', len(set(latest) & set(ct.ticker)), ')')
ev = pd.read_sql("select cik,filed,accepted from earnings_events where is_earnings=1 and filed>='2023-07-01'", fu)
ev['fd'] = ev.filed.str.replace('-', '', regex=False)
ev = ev.merge(ct[['cik', 't']], on='cik')
print(' is_earnings=1 (filed>=2023-07) × 티커 행', len(ev), ' 서로 다른 (cik,filed)', ev.drop_duplicates(['cik', 'fd']).shape[0])
cut = (dt.date(2026, 12, 23) - dt.timedelta(days=365)).strftime('%Y%m%d')
has = set(ev[ev.fd >= cut].t)
print(f' 최신 유니버스 중 최근 365일({cut}~) 실적 공시 1건 이상:', len(set(latest) & has), '/', len(latest), pct(len(set(latest) & has), len(latest)))
cnt4 = ev[(ev.fd >= cut) & ev.t.isin(set(latest))].drop_duplicates(['t', 'fd']).groupby('t').size()
print('  그 종목들의 365일 공시 건수 분포:', cnt4.value_counts().sort_index().to_dict())
e = ev[ev.t.isin(S) & (ev.fd >= '20240801') & (ev.fd <= cal[-1])].drop_duplicates(['t', 'fd']).copy()
calarr = np.array(cal)
e['f'] = np.searchsorted(calarr, e.fd.values)          # 공시일(filed) 이상인 첫 거래일
e['j'] = e.t.map(S)
e = e[e.f + 5 < T]
f = e.f.values; j = e.j.values
gp = G[f, j]
Fm2 = flags['z<=-2']; Fm15 = flags['z<=-1.5']; Fp2 = flags['z>=+2']
def win(F, a, b): return np.any(np.stack([F[f + k, j] for k in range(a, b + 1)]), axis=0)
zvw = np.any(np.stack([ZV[f + k, j] for k in range(1, 6)]), axis=0)
print(' 2024-08-01 이후 실적 공시(티커·공시일 중복 제거, 뒤 5거래일 있는 것):', len(e), ' 공시일 가드 통과:', int(gp.sum()), ' 그중 f+1~f+5 에 z 유효일 있음:', int((gp & zvw).sum()))
for nm, F in (('z<=-2', Fm2), ('z<=-1.5', Fm15), ('z>=+2', Fp2)):
    w = win(F, 1, 5) & gp; w6 = F[f + 5, j] & gp   # f+5 앵커의 svr5 = f..f+4
    print(f'  f+1~f+5 앵커 중 하루라도 {nm}: {int(w.sum())} ({pct(w.sum(), (gp & zvw).sum())}) · 서로 다른 종목 {len(set(j[w]))}')
    for y in ('2024', '2025', '2026'):
        my = np.array([d[:4] == y for d in e.fd.values]); print(f'     {y}: 공시 {int((gp & zvw & my).sum())} · 겹침 {int((w & my).sum())}')
w = win(Fm2, 1, 5) & gp & (ret5[np.minimum(f + 5, T - 1), j] > -9)
r1 = C[np.minimum(f + 1, T - 1), j] / C[np.maximum(f - 1, 0), j] - 1   # 공시 반응(특징): 공시 전 거래일 종가 -> 공시 다음 거래일 종가
w2 = win(Fm2, 2, 5) & gp & (r1 > 0)
print('  (특징 교집합) 공시 반응 C[f+1]/C[f-1]-1 > 0 이고 f+2~f+5 앵커에 z<=-2:', int(w2.sum()), ' / 반응>0 인 가드 공시', int((gp & (r1 > 0)).sum()))
# 무조건 비교: 임의의 가드 종목·날에서 뒤 5거래일 안에 z<=-2 가 하루라도 있는 비율
any5 = np.zeros((T, N), bool)
for k in range(1, 6): any5[:T - k] |= Fm2[k:]
den = G[i0:T - 5]; print('  (비교) 본 구간 임의 가드 종목·날에서 뒤 5거래일 앵커 중 z<=-2 하루 이상:', pct((any5[i0:T - 5] & den).sum(), den.sum()))

# 8 격주 잔고
print('\n## 8 격주 잔고(short_interest) 겹침')
si = pd.read_sql("select settlement_date sd,symbol,short_qty,days_to_cover dtc from short_interest where settlement_date glob '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'", oh)
print(' 형식 정상 행', len(si), ' 결제분', si.sd.nunique(), si.sd.min(), si.sd.max())
sds = sorted(si.sd.unique()); last = si[si.sd == sds[-1]].set_index('symbol')
L = set(latest); inl = last[last.index.isin(L)]
print(f' 최신 결제분 {sds[-1]}: 최신 us_mus_v0 {len(L)}종목 중 행 있음 {len(inl)} ({pct(len(inl), len(L))}) · days_to_cover 값 있음 {int(inl.dtc.notna().sum())} ({pct(inl.dtc.notna().sum(), len(L))}) · dtc>0 {int((inl.dtc > 0).sum())}')
si = si[si.symbol.isin(S)]
K = len(sds); SK = {s: k for k, s in enumerate(sds)}
DT = np.full((K, N), np.nan); SQ = np.full((K, N), np.nan)
DT[si.sd.map(SK).values, si.symbol.map(S).values] = si.dtc.values; SQ[si.sd.map(SK).values, si.symbol.map(S).values] = si.short_qty.values
avail = [(dt.datetime.strptime(s, '%Y%m%d') + dt.timedelta(days=14)).strftime('%Y%m%d') for s in sds]   # 결제일+14일 지연
top = np.zeros((T, N), bool); rt1 = np.zeros((T, N), bool); hasd = np.zeros((T, N), bool)
for i in range(i0, T):
    k = np.searchsorted(avail, cal[i], side='right') - 1
    if k < 1: continue
    d = DT[k]; m = G[i] & np.isfinite(d)
    if m.sum() < 50: continue
    thr = np.nanquantile(d[m], 0.8)
    hasd[i] = m; top[i] = m & (d >= thr); rt1[i] = top[i] & (SQ[k] < SQ[k - 1])
for nm in ('z<=-2', 'z<=-2 & ret5>0', 'z>=+2'):
    F = flags[nm].copy(); F[:i0] = False
    print(f' {nm}: 종목·날 {int(F.sum())} · DTC 값 있음 {int((F & hasd).sum())} · DTC 상위 20% {int((F & top).sum())} ({pct((F & top).sum(), (F & hasd).sum())}) · RT-1 꼴(상위 20% ∩ 직전 결제분 대비 short_qty 감소) {int((F & rt1).sum())} ({pct((F & rt1).sum(), (F & hasd).sum())})')
gd = G & hasd; print(' (비교) 가드·DTC 있는 종목·날 중 RT-1 꼴 비율', pct(rt1[i0:].sum(), gd[i0:].sum()), ' 상위20%', pct(top[i0:].sum(), gd[i0:].sum()))
