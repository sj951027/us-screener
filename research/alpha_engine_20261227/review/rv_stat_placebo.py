# -*- coding: utf-8 -*-
"""rv_stat_placebo.py — SPEC.md 판정 틀의 가짜 사건 모의(통계 검토용).

실제 파일럿 사건의 사건 뒤 수익은 계산하지 않는다. 실제 사건에서 가져오는 것은
'진입일별 건수'와 '가드일 거래대금 10분위(구성 변수)'뿐이고, 수익은 그날 가드 통과
종목에서 무작위로 뽑은 가짜 종목의 것만 쓴다.

사용: python -I rv_stat_placebo.py <DB 폴더> [반복수=300]
출력: review/rv_stat_placebo_summary.csv, review/rv_stat_placebo_reps.csv, 표준출력
"""
import math
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

DB = sys.argv[1]
NREP = int(sys.argv[2]) if len(sys.argv) > 2 else 300
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "out")
START, FIRST_ENTRY, SNAP0 = "20230713", "20231101", "20260712"
GPX, GAMT, GWIN, GMIN = 5.0, 1e6, 20, 15
HS = (20, 60)
COST = 0.5          # %p, 왕복 50bp
NBOOT = 2000
QS = [0.41667, 2.5, 97.5, 99.58333]
rows_out = []


def ro(name):
    return sqlite3.connect(f"file:{DB}/{name}?mode=ro", uri=True)


def say(*a):
    print(*a, flush=True)


# ---------- 1. 가격 행렬 · 거래일 · 가드 (SPEC §1) ----------
c = ro("us_ohlcv.db")
px = pd.read_sql("SELECT symbol, date, close, volume FROM daily_ohlcv WHERE date >= ?", c, params=(START,))
c.close()
cnt = px.groupby("date").size()
D = np.array(sorted(cnt.index[cnt >= 0.1 * cnt.max()]))
say(f"dates all={len(cnt)} D={len(D)} dropped={sorted(set(cnt.index) - set(D))}")
px.loc[~(px.close > 0), "close"] = np.nan
px = px.dropna(subset=["close"])
Call = px.pivot(index="date", columns="symbol", values="close").sort_index()
Vall = px.pivot(index="date", columns="symbol", values="volume").reindex(index=Call.index, columns=Call.columns)
SYM = np.array(Call.columns)
sidx = {s: k for k, s in enumerate(SYM)}
Cff = Call.ffill().reindex(D).to_numpy(dtype=float)       # d 이후 마지막 봉(없으면 d 의 종가)
C = Call.reindex(D).to_numpy(dtype=float)
V = Vall.reindex(D).to_numpy(dtype=float)
del px, Call, Vall
has = ~np.isnan(C)
T, S = C.shape
didx = {d: k for k, d in enumerate(D)}

amt = np.where(has, C * V, np.nan)
cs_n = np.vstack([np.zeros((1, S)), np.cumsum(has, axis=0)])
cs_a = np.vstack([np.zeros((1, S)), np.cumsum(np.nan_to_num(amt), axis=0)])


def win_stat(j):  # 창 D[j-19..j]
    lo = max(0, j - GWIN + 1)
    n = cs_n[j + 1] - cs_n[lo]
    a = (cs_a[j + 1] - cs_a[lo]) / np.where(n > 0, n, np.nan)
    return n, a


c = ro("us_seed.db")
fl = pd.read_sql("SELECT symbol, MIN(date) AS f FROM listing_daily GROUP BY symbol", c)
c.close()
first = np.full(S, "", dtype=object)
for s, f in zip(fl.symbol, fl.f):
    if s in sidx:
        first[sidx[s]] = f
late = np.array([f > SNAP0 for f in first])   # 첫 스냅샷 뒤에 처음 나온 코드

i0 = int(np.searchsorted(D, FIRST_ENTRY))
# 첫 진입일 90% 점검
g = i0 - 1
n_, a_ = win_stat(g)
base = (C[g] >= GPX) & (a_ >= GAMT)
cover = has[g - GWIN + 1][base].mean()
say(f"first entry {D[i0]} guard day {D[g]}: base n={base.sum()} share with bar at window start={cover:.4f}")

G = np.zeros((T, S), dtype=bool)
A = np.full((T, S), np.nan)
for i in range(i0, T):
    n_, a_ = win_stat(i - 1)
    ok = (C[i - 1] >= GPX) & (n_ >= GMIN) & (a_ >= GAMT) & has[i]
    ok &= ~(late & (first > D[i]))
    G[i] = ok
    A[i] = a_
say(f"guard pass per day: min={G[i0:].sum(1).min()} median={np.median(G[i0:].sum(1)):.0f} max={G[i0:].sum(1).max()}")

# 초과수익 행렬(원 · 윈저화), %p 단위
X, XW, ext = {}, {}, {}
for h in HS:
    x = np.full((T, S), np.nan, dtype=np.float32)
    xw = np.full((T, S), np.nan, dtype=np.float32)
    mx = []
    for i in range(i0, T - h):
        m = G[i]
        r = (Cff[i + h, m] / C[i, m] - 1.0) * 100
        x[i, m] = r - r.mean()
        lo, hi = np.percentile(r, [1, 99])
        rw = np.clip(r, lo, hi)
        xw[i, m] = rw - rw.mean()
        mx.append((r.max(), r.min(), np.sort(r)[-5:].mean(), r.std(), np.sum(r > 300), len(r), hi, lo))
    X[h], XW[h] = x, xw
    e = np.array(mx)
    ext[h] = e
    say(f"h{h}: days={len(e)} cross-section sd median={np.median(e[:,3]):.1f}%p  max r median={np.median(e[:,0]):.0f}% "
        f"max r overall={e[:,0].max():.0f}%  days with any r>300%={np.mean(e[:,4]>0):.3f} "
        f"cells r>300% total={int(e[:,4].sum())}  p99 median={np.median(e[:,6]):.1f}% p1 median={np.median(e[:,7]):.1f}%")
    rows_out.append(("universe", f"h{h}", "xsec_sd_median_pp", float(np.median(e[:, 3]))))
    rows_out.append(("universe", f"h{h}", "max_r_overall_pct", float(e[:, 0].max())))
    rows_out.append(("universe", f"h{h}", "share_days_any_r_gt_300pct", float(np.mean(e[:, 4] > 0))))

# 가드 통과 종목의 거래대금 10분위(그날 안)
DEC = np.full((T, S), -1, dtype=np.int8)
for i in range(i0, T):
    m = np.where(G[i])[0]
    rk = np.argsort(np.argsort(A[i, m]))
    DEC[i, m] = (rk * 10 // len(m)).astype(np.int8)

MON = np.array([d[:6] for d in D])
mons = sorted(set(MON[i0:]))
mid = {m: k for k, m in enumerate(mons)}
MIDX = np.array([mid.get(m, -1) for m in MON])
YB = np.array([0 if m < "202501" else (1 if m < "202601" else 2) for m in mons])


def next_td(datestr):  # datestr 보다 뒤인 첫 거래일의 위치
    return int(np.searchsorted(D, datestr, side="right"))


# ---------- 2. 사건 꼴(건수 · 날짜 · 거래대금 10분위만) ----------
rng0 = np.random.default_rng(777)
# P1: r0_recheck_events(2024-08~, 가드 통과 공시일) 에서 nb30>=2 + 90일 규칙 → 진입일
e = pd.read_csv(os.path.join(OUT, "r0_recheck_events.csv"))
e = e[e.nb30 >= 2].sort_values(["symbol", "filed"])
e["fd"] = pd.to_datetime(e.filed)
keep, last = [], {}
for s, fd in zip(e.symbol, e.fd):
    if s in last and (fd - last[s]).days <= 90:
        keep.append(False)
    else:
        keep.append(True)
        last[s] = fd
n_before = len(e)
e = e[np.array(keep)]
ratio = len(e) / n_before
p1 = []
for s, f in zip(e.symbol, e.filed):
    i = next_td(f.replace("-", ""))
    if i < T and s in sidx and G[i, sidx[s]]:
        p1.append((i, int(DEC[i, sidx[s]])))
dec_emp = np.bincount([d for _, d in p1], minlength=10) / len(p1)
say(f"P1 real-shape events 2024-08~: nb30>=2 {n_before} -> after 90d rule {len(e)} (ratio {ratio:.3f}) -> guard at entry {len(p1)}")
say("P1 amt20 decile share (0=lowest):", np.round(dec_emp, 3))
am = pd.read_csv(os.path.join(OUT, "a01_events_month.csv"), encoding="utf-8-sig")
for ym, k in zip(am.month, am.buyers30_ge2):
    m = ym.replace("-", "")
    if "202311" <= m <= "202407":
        days = np.where(MON == m)[0]
        days = days[days >= i0]
        kk = int(round(k * ratio * len(p1) / len(e)))
        for i in rng0.choice(days, kk):
            p1.append((int(i), int(rng0.choice(10, p=dec_emp))))
# P2: a02_pilot_events 의 가드 통과 사건(전체 실적 공시) → 다음 거래일 진입, 20% / 6% 로 솎음
a2 = pd.read_csv(os.path.join(OUT, "a02_pilot_events.csv"), encoding="utf-8-sig",
                 usecols=["symbol", "rdate", "guard", "rule4_excl"], dtype={"rdate": str})
a2 = a2[(a2.guard.astype(str) == "True") & (a2.rule4_excl.astype(str) != "True")].drop_duplicates(["symbol", "rdate"])
p2 = []
for s, r in zip(a2.symbol, a2.rdate):
    i = didx.get(r, -1) + 1
    if i >= max(i0, 1) and i < T and s in sidx and G[i, sidx[s]]:
        p2.append((i, int(DEC[i, sidx[s]])))
p2 = np.array(p2)
say(f"P2 all guard-pass earnings events with entry>= {FIRST_ENTRY}: {len(p2)}; decile share:",
    np.round(np.bincount(p2[:, 1], minlength=10) / len(p2), 3))
SHAPES = {
    "P1": np.array(p1),
    "P2A": p2[rng0.random(len(p2)) < 0.20],
    "P2B": p2[rng0.random(len(p2)) < 0.20 * 0.29],
}
for k, ev in SHAPES.items():
    nm = np.bincount(MIDX[ev[:, 0]], minlength=len(mons))
    say(f"shape {k}: events={len(ev)} months>0={np.sum(nm>0)} n_m min/med/max={nm[nm>0].min()}/{np.median(nm[nm>0]):.0f}/{nm.max()} "
        f"months n_m<5={np.sum((nm>0)&(nm<5))} days={len(set(ev[:,0]))}")
    say("   n_m:", dict(zip(mons, nm.tolist())))

# 날짜별 표본 풀
POOL = {}
for i in range(i0, T):
    m = np.where(G[i])[0]
    POOL[i] = (m, DEC[i, m])


def draw(ev, mode, rng):
    """가짜 사건: 진입일 · 건수는 그대로, 종목만 무작위. mode: all / low(거래대금 하위 반) / high / match(실제 사건과 같은 10분위)"""
    di, si = [], []
    order = np.argsort(ev[:, 0], kind="stable")
    evs = ev[order]
    bounds = np.flatnonzero(np.diff(evs[:, 0])) + 1
    for blk in np.split(evs, bounds):
        i = int(blk[0, 0])
        m, dec = POOL[i]
        if mode == "all":
            pick = rng.choice(m, len(blk), replace=len(blk) > len(m))
        elif mode == "low":
            mm = m[dec <= 4]
            pick = rng.choice(mm, len(blk), replace=len(blk) > len(mm))
        elif mode == "high":
            mm = m[dec >= 5]
            pick = rng.choice(mm, len(blk), replace=len(blk) > len(mm))
        else:
            pick = []
            for dv in np.unique(blk[:, 1]):
                k = int(np.sum(blk[:, 1] == dv))
                mm = m[dec == dv]
                pick.extend(rng.choice(mm, k, replace=k > len(mm)))
            pick = np.array(pick)
        di.extend([i] * len(pick))
        si.extend(pick)
    return np.array(di), np.array(si)


def boot(xm, L, rng, B=NBOOT):
    n = len(xm)
    nb = math.ceil(n / L)
    st = rng.integers(0, n, size=(B, nb))
    idx = ((st[:, :, None] + np.arange(L)) % n).reshape(B, -1)[:, :n]
    mm = xm[idx].mean(axis=1)
    return np.percentile(mm, QS), mm.std()


def month_means(x, mi, nmin=5):
    ok = ~np.isnan(x)
    x, mi = x[ok], mi[ok]
    n = np.bincount(mi, minlength=len(mons))
    s = np.bincount(mi, weights=x, minlength=len(mons))
    keep = n >= nmin
    return s[keep] / n[keep], n[keep], np.where(keep)[0], int(np.sum((n > 0) & ~keep))


# ---------- 3. 모의 ----------
recs = []
for shape, ev in SHAPES.items():
    for mode in ("all", "low", "high", "match"):
        for k in range(NREP):
            rng = np.random.default_rng(20261228 + k)
            di, si = draw(ev, mode, rng)
            mi = MIDX[di]
            liq = A[di, si]
            for h in HS:
                x = X[h][di, si].astype(float)
                xw = XW[h][di, si].astype(float)
                xm, nm, km, ndrop = month_means(x, mi)
                xmw, _, _, _ = month_means(xw, mi)
                rb = np.random.default_rng(20261227)
                q3, sd3 = boot(xm, 3, rb)
                rb = np.random.default_rng(20261227)
                q3w, sd3w = boot(xmw, 3, rb)
                q1, sd1 = boot(xm, 1, np.random.default_rng(20261227))
                q6, sd6 = boot(xm, 6, np.random.default_rng(20261227))
                yb = [xm[YB[km] == b].mean() if np.any(YB[km] == b) else np.nan for b in range(3)]
                ok = ~np.isnan(x)
                top = ok & (liq >= np.median(liq[ok]))
                xt, _, _, _ = month_means(np.where(top, x, np.nan), mi)
                x1, _, _, _ = month_means(x, mi, 1)
                x10, _, _, _ = month_means(x, mi, 10)
                d0 = xm - xm.mean()
                ac = [float(np.sum(d0[l:] * d0[:-l]) / np.sum(d0 * d0)) for l in (1, 2, 3)]
                recs.append(dict(
                    shape=shape, mode=mode, h=h, rep=k, n_ev=int(ok.sum()), n_mon=len(xm), n_drop=ndrop,
                    M=xm.mean(), Mw=xmw.mean(), pooled=np.nanmean(x), pooled_w=np.nanmean(xw),
                    bl=q3[0], lo=q3[1], hi=q3[2], bh=q3[3], sd3=sd3,
                    blw=q3w[0], low=q3w[1], hiw=q3w[2], bhw=q3w[3], sd3w=sd3w,
                    lo1=q1[1], hi1=q1[2], sd1=sd1, lo6=q6[1], hi6=q6[2], sd6=sd6,
                    y0=yb[0], y1=yb[1], y2=yb[2], Mtop=xt.mean() if len(xt) else np.nan,
                    M_n1=x1.mean(), M_n10=x10.mean(), nmon_n1=len(x1), nmon_n10=len(x10),
                    sd_xm=xm.std(ddof=1), ac1=ac[0], ac2=ac[1], ac3=ac[2],
                    maxabs_x=np.nanmax(np.abs(x)), max_xm_minus_w=np.max(np.abs(xm - xmw))))
        say(f"done {shape} {mode}")
R = pd.DataFrame(recs)
R.to_csv(os.path.join(HERE, "rv_stat_placebo_reps.csv"), index=False, float_format="%.6g")


def ladder(r, delta=0.0, cost=COST):
    """§4 를 대조 조건 없이. 반환 1 해로움 / 2 후보 / 3 기움 / 4 비용 전 양 / 6 근거 없음 / 9 사다리 틈"""
    sh = delta - cost
    if r.hi + sh < 0 and r.hiw + sh < 0:
        return 1
    lean = r.lo + sh > 0 and r.low + sh > 0
    if (r.bl + sh > 0 and r.blw + sh > 0 and min(r.y0, r.y1, r.y2) + sh > 0 and r.Mtop + sh > 0):
        return 2
    if lean:
        return 3
    g = r.lo + delta > 0 and r.low + delta > 0
    if g and (r.lo + sh <= 0 <= r.hi + sh):
        return 4
    if g:
        return 9          # 비용 전 양(+)인데 원 순 구간이 0 을 포함하지 않아 4 에도 못 드는 경우
    return 6


def put(*a):
    rows_out.append(a)


say("\n===== 요약 (단위 %p) =====")
for (shape, mode, h), g in R.groupby(["shape", "mode", "h"], sort=False):
    lab = np.array([ladder(r) for r in g.itertuples()])
    cov = np.mean((g.lo <= 0) & (g.hi >= 0))
    covw = np.mean((g.low <= 0) & (g.hiw >= 0))
    cov1 = np.mean((g.lo1 <= 0) & (g.hi1 >= 0))
    cov6 = np.mean((g.lo6 <= 0) & (g.hi6 >= 0))
    covb = np.mean((g.bl <= 0) & (g.bh >= 0))
    minlo = np.minimum(g.lo, g.low).to_numpy()
    grid = np.arange(0, 8.0001, 0.05)
    p_lean = np.array([np.mean(minlo + d - COST > 0) for d in grid])
    d80 = grid[np.argmax(p_lean >= 0.8)] if np.any(p_lean >= 0.8) else np.nan
    cand = lambda d: np.mean([ladder(r, d) == 2 for r in g.itertuples()])
    p_c = np.array([cand(d) for d in grid[::5]])
    d80c = grid[::5][np.argmax(p_c >= 0.8)] if np.any(p_c >= 0.8) else np.nan
    p_g = np.array([np.mean(minlo + d > 0) for d in grid])
    d80g = grid[np.argmax(p_g >= 0.8)] if np.any(p_g >= 0.8) else np.nan
    st = dict(
        n_ev=g.n_ev.mean(), n_mon=g.n_mon.mean(), n_drop=g.n_drop.mean(),
        M_mean=g.M.mean(), M_sd=g.M.std(), Mw_mean=g.Mw.mean(), Mw_sd=g.Mw.std(),
        pooled_mean=g.pooled.mean(), pooled_sd=g.pooled.std(),
        boot_sd3=g.sd3.mean(), boot_sd1=g.sd1.mean(), boot_sd6=g.sd6.mean(), boot_sd3w=g.sd3w.mean(),
        cover95_b3=cov, cover95_b3_w=covw, cover95_b1=cov1, cover95_b6=cov6, cover_bonf=covb,
        gross_lo_gt0=np.mean((g.lo > 0) & (g.low > 0)), gross_hi_lt0=np.mean((g.hi < 0) & (g.hiw < 0)),
        r_harm=np.mean(lab == 1), r_cand=np.mean(lab == 2), r_lean=np.mean(lab == 3),
        r_lean_or_better=np.mean((lab == 2) | (lab == 3)), r_grosspos=np.mean(lab == 4), r_gap=np.mean(lab == 9),
        r_none=np.mean(lab == 6),
        harm_25bp=np.mean((g.hi - 0.25 < 0) & (g.hiw - 0.25 < 0)),
        delta80_lean_gross=d80, delta80_lean_net=d80 - COST, delta80_cand_gross=d80c, delta80_grosspos=d80g,
        M_n1_sd=g.M_n1.std(), M_n10_sd=g.M_n10.std(), nmon_n1=g.nmon_n1.mean(), nmon_n10=g.nmon_n10.mean(),
        absdiff_M_Mw_mean=(g.M - g.Mw).abs().mean(), absdiff_M_Mw_max=(g.M - g.Mw).abs().max(),
        corr_M_Mw=np.corrcoef(g.M, g.Mw)[0, 1], maxabs_x_median=g.maxabs_x.median(), maxabs_x_max=g.maxabs_x.max(),
        max_xm_minus_w_median=g.max_xm_minus_w.median(), max_xm_minus_w_max=g.max_xm_minus_w.max(),
        y0=g.y0.mean(), y1=g.y1.mean(), y2=g.y2.mean(), y0_sd=g.y0.std(), y1_sd=g.y1.std(), y2_sd=g.y2.std(),
        Mtop_mean=g.Mtop.mean(), Mtop_sd=g.Mtop.std(),
        ac1=g.ac1.mean(), ac2=g.ac2.mean(), ac3=g.ac3.mean(), sd_xm=g.sd_xm.mean(),
        p_years_all_pos_net_at_d80=np.mean(np.minimum(np.minimum(g.y0, g.y1), g.y2) + d80 - COST > 0) if d80 == d80 else np.nan,
    )
    for kk, v in st.items():
        put(shape, mode, f"h{h}", kk, float(v))
    say(f"\n[{shape} {mode} h{h}] ev={st['n_ev']:.0f} months={st['n_mon']:.1f} dropped(n<5)={st['n_drop']:.1f}")
    say(f"  M mean={st['M_mean']:+.3f} sd={st['M_sd']:.3f} | Mw mean={st['Mw_mean']:+.3f} sd={st['Mw_sd']:.3f} | pooled mean={st['pooled_mean']:+.3f} sd={st['pooled_sd']:.3f}")
    say(f"  boot sd: b1={st['boot_sd1']:.3f} b3={st['boot_sd3']:.3f} b6={st['boot_sd6']:.3f} (w b3={st['boot_sd3w']:.3f}) | xm sd={st['sd_xm']:.2f} ac1..3={st['ac1']:+.2f},{st['ac2']:+.2f},{st['ac3']:+.2f}")
    say(f"  cover95(0): b1={cov1:.3f} b3={cov:.3f} b6={cov6:.3f} w-b3={covw:.3f} bonf={covb:.3f} | gross lo>0 both={st['gross_lo_gt0']:.3f} gross hi<0 both={st['gross_hi_lt0']:.3f}")
    say(f"  ladder(50bp): harm={st['r_harm']:.3f} cand={st['r_cand']:.3f} lean={st['r_lean']:.3f} grosspos={st['r_grosspos']:.3f} gap={st['r_gap']:.3f} none={st['r_none']:.3f} | harm@25bp={st['harm_25bp']:.3f}")
    say(f"  delta for 80%: lean gross={d80:.2f} (net {d80-COST:.2f}) | cand(no control) gross={d80c:.2f} | gross-pos={d80g:.2f} | P(3 years net>0 | d80)={st['p_years_all_pos_net_at_d80']:.2f}")
    say(f"  n_m rule: sd(M) n>=1 {st['M_n1_sd']:.3f} ({st['nmon_n1']:.1f} mo) / n>=5 {st['M_sd']:.3f} / n>=10 {st['M_n10_sd']:.3f} ({st['nmon_n10']:.1f} mo)")
    say(f"  raw vs winsor: |M-Mw| mean={st['absdiff_M_Mw_mean']:.3f} max={st['absdiff_M_Mw_max']:.3f} corr={st['corr_M_Mw']:.2f} | max|x| median={st['maxabs_x_median']:.0f} max={st['maxabs_x_max']:.0f} | max month |xm-xmw| median={st['max_xm_minus_w_median']:.2f} max={st['max_xm_minus_w_max']:.2f}")
    say(f"  years mean(sd): {st['y0']:+.2f}({st['y0_sd']:.2f}) {st['y1']:+.2f}({st['y1_sd']:.2f}) {st['y2']:+.2f}({st['y2_sd']:.2f}) | liq-top M={st['Mtop_mean']:+.3f}({st['Mtop_sd']:.3f})")

pd.DataFrame([r if len(r) == 5 else (r[0], "", r[1], r[2], r[3]) for r in rows_out],
             columns=["shape", "mode", "h", "stat", "value"]).to_csv(
    os.path.join(HERE, "rv_stat_placebo_summary.csv"), index=False, float_format="%.6g")
say("\nsaved.")
