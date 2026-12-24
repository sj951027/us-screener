# 읽기 전용. 수익 계산 없음 — z 와 이미 잰 svr 변수의 겹침(순위상관·구성원 겹침)과 앵커 건수만.
import sqlite3, sys, numpy as np, pandas as pd, warnings
warnings.filterwarnings('ignore'); sys.stdout.reconfigure(encoding='utf-8')
base = sys.argv[1]
ro = lambda n: sqlite3.connect('file:' + base + '/' + n + '?mode=ro', uri=True)
oh, sv = ro('us_ohlcv.db'), ro('us_shortvol.db')
px = pd.read_sql("select symbol,date,close,volume from daily_ohlcv", oh)
dc = px.groupby('date').size(); cal = sorted(dc[dc >= 300].index)
D = {d: i for i, d in enumerate(cal)}; T = len(cal)
syms = sorted(px.symbol.unique()); S = {s: j for j, s in enumerate(syms)}; N = len(syms)
px = px[px.date.isin(D)]
C = np.full((T, N), np.nan); V = np.full((T, N), np.nan)
C[px.date.map(D).values, px.symbol.map(S).values] = px.close.values
V[px.date.map(D).values, px.symbol.map(S).values] = px.volume.values
C[C <= 0] = np.nan; del px
sh = pd.read_sql("select date,symbol,short_vol,total_vol from short_volume_daily where total_vol>0", sv)
sh = sh[sh.date.isin(D) & sh.symbol.isin(S)]
R = np.full((T, N), np.nan); R[sh.date.map(D).values, sh.symbol.map(S).values] = (sh.short_vol / sh.total_vol).values; del sh
def rsum(A, w, lag=0):
    ok = np.isfinite(A)
    cs = np.vstack([np.zeros((1, A.shape[1])), np.cumsum(np.where(ok, A, 0.0), axis=0)])
    cn = np.vstack([np.zeros((1, A.shape[1]), dtype=np.int32), np.cumsum(ok, axis=0, dtype=np.int32)])
    s = np.full(A.shape, np.nan); n = np.zeros(A.shape, dtype=np.int32)
    hi = np.arange(A.shape[0]) - lag + 1; lo = hi - w; m = lo >= 0
    s[m] = cs[hi[m]] - cs[lo[m]]; n[m] = cn[hi[m]] - cn[lo[m]]; return s, n
a_s, a_n = rsum(C * V, 20); amt20 = np.where(a_n >= 15, a_s / np.maximum(a_n, 1), np.nan)
_, c63 = rsum(C, 63); G = (C >= 5) & (amt20 >= 1e6) & (c63 >= 60)
s5, k5 = rsum(R, 5, lag=1); svr5 = np.where(k5 >= 4, s5 / np.maximum(k5, 1), np.nan)
s20, k20 = rsum(R, 20, lag=1); svr20 = np.where(k20 >= 15, s20 / np.maximum(k20, 1), np.nan)
dsvr = svr5 - svr20
b_s, b_n = rsum(R, 60, lag=6); b_q, _ = rsum(R * R, 60, lag=6)
mu = b_s / np.maximum(b_n, 1); var = (b_q - b_n * mu * mu) / np.maximum(b_n - 1, 1)
Z = np.where(b_n >= 45, (svr5 - mu) / np.sqrt(np.where(var > 1e-12, var, np.nan)), np.nan)
i0 = min(D[d] for d in cal if d >= '20240801'); iend = max(D[d] for d in cal if d <= '20260813')
anchors = [a for a in range(i0, T, 5)]
A1 = [a for a in anchors if a <= iend]
print('주간 앵커(20240801~, 5거래일 간격):', len(anchors), ' 그중 ≤20260813:', len(A1), cal[A1[0]], cal[A1[-1]])
print('f_60 닫힌 앵커(진입 a+1, a+61<T):', sum(a + 61 < T for a in anchors), ' ≤20260813 중:', sum(a + 61 < T for a in A1), ' f_120 닫힘(≤20260813):', sum(a + 121 < T for a in A1))
rk = lambda x: pd.Series(x).rank(pct=True).values
rc = {'dsvr': [], 'svr5': [], 'svr20': []}; ov = {'dsvr_D1': 0, 'svr5_D1': 0, 'svr20_Q1': 0, 'dsvr_Q1': 0}; nz = 0; per = []; perp = []
for a in A1:
    m = G[a] & np.isfinite(Z[a]) & np.isfinite(dsvr[a]) & np.isfinite(svr20[a])
    z, d, s5_, s20_ = Z[a][m], dsvr[a][m], svr5[a][m], svr20[a][m]
    rz = rk(z)
    for k, x in (('dsvr', d), ('svr5', s5_), ('svr20', s20_)): rc[k].append(np.corrcoef(rz, rk(x))[0, 1])
    f = z <= -2; nz += f.sum(); per.append(int(f.sum()))
    ov['dsvr_D1'] += (f & (rk(d) <= 0.1)).sum(); ov['dsvr_Q1'] += (f & (rk(d) <= 0.2)).sum()
    ov['svr5_D1'] += (f & (rk(s5_) <= 0.1)).sum(); ov['svr20_Q1'] += (f & (rk(s20_) <= 0.2)).sum()
    perp.append(int((rz <= 0.1).sum()))
per = np.array(per)
print('앵커별 순위상관(스피어만) 평균: z~dsvr', round(np.mean(rc['dsvr']), 3), ' z~svr5', round(np.mean(rc['svr5']), 3), ' z~svr20', round(np.mean(rc['svr20']), 3))
print('z<=-2 종목·앵커 수', int(nz), ' 앵커당 평균', round(per.mean(), 1), '중앙', np.median(per), '최소', per.min(), '최대', per.max(), ' 10종목 미만 앵커', int((per < 10).sum()), '/', len(per))
for k, v in ov.items(): print(' z<=-2 중', k, '에 드는 비율', round(100 * v / nz, 1), '%')
print('같은 날 z 하위 10% 그룹 크기 앵커당 평균', round(np.mean(perp), 1))
# 같은 종목 반복: 연속 앵커에서 다시 z<=-2 인 비율
rep = 0; tot = 0
for a, b in zip(A1[:-1], A1[1:]):
    fa = G[a] & (Z[a] <= -2); fb = G[b] & (Z[b] <= -2); tot += fa.sum(); rep += (fa & fb).sum()
print('z<=-2 종목이 다음 주간 앵커에도 z<=-2 인 비율', round(100 * rep / tot, 1), '%')
thin = [d for d in cal if '20240801' <= d and dc[d] < 1000]
print('본 구간(20240801~) 행 1,000개 미만 거래일:', len(thin), thin[:20])
yr = {}
for a, n in zip(A1, per): yr.setdefault(cal[a][:4], []).append(n)
print('연도별 앵커 수·앵커당 평균 z<=-2:', {y: (len(v), round(np.mean(v), 1)) for y, v in yr.items()})
