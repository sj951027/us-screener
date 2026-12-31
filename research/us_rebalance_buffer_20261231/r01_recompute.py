"""독립 재계산 — SPEC.md 와 고정 판 DB 만 보고 새로 쓴 코드(lib_*.py · m0*.py 를 쓰지 않는다).

구조: 신호일마다 단면을 직접 계산해 순위를 매기고, 종목별 주식 수를 들고 하루씩 평가하는 방식.
세금 쪽은 종목별 주식 수 · 원화 취득 원가를 들고 교체일 · 납부일 · 끝날만 밟는다.
실행: US_DATA=<DB 폴더> [PX_CACHE=<캐시 폴더>] python r01_recompute.py   (조회 전용)
SPEC 에 없어 정한 것은 '해석:' 주석으로 표시했다.

두 가지로 읽어 둘 다 낸다. '가' = 원본을 열기 전에 정한 읽기(첫 실행의 값, 판정은 이것으로 한다).
'나' = 첫 실행을 저장하고 원본과 대조해 어긋남의 원인을 찾은 뒤 덧붙인 원본의 읽기. 넷이 다르다:
  1) 그날 판 종목을 되살 수 있나(가: 못 산다 · 나: 순위가 닿으면 되산다)
  2) 비중 맞춤 판의 비용(가: 사고판 금액을 상계한 한 번 · 나: 먼저 바꿔 담고 그다음에 맞추는 두 번)
  3) 달러 복리 차이(가: 어긋남을 평균한 일수익의 복리 · 나: 어긋남별 복리의 평균)
  4) 계속 보유 기준 원화 결과(가: 확정된 세금만 뺌 · 나: 끝날 전량 매도 비용도 뺌). 판정에는 안 쓰인다
"""
import os
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.stdout.reconfigure(encoding="utf-8")
DATA = Path(os.environ["US_DATA"])
HERE = Path(__file__).resolve().parent
CACHE = os.environ.get("PX_CACHE", "").strip()
START, END, SIG0, SNAP0, REC0 = "20230713", "20261230", "20240801", "20260712", "20260713"
NS = (5, 10, 20, 50)
RULES = ((2, 20), (3, 20), (2, 5), (3, 5), (1, 40), (1, 60))
BASE = (1, 20)
COSTS = np.array([0.0, 0.2, 0.3, 0.5]) / 100
CAPS = np.array([1e7, 3e7, 1e8, 3e8])
J = 1                      # COSTS 안에서 판정 비용(0.2%p)의 자리
NORANK = 10 ** 6
REC_SQL = "SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date>=?"


def ro(name):
    return sqlite3.connect(f"file:{(DATA / name).as_posix()}?mode=ro", uri=True)


# ── 1. 자료 ───────────────────────────────────────────────────────────
def load():
    con = ro("us_ohlcv.db")
    cnt = pd.read_sql("SELECT date, COUNT(*) n FROM daily_ohlcv WHERE date BETWEEN ? AND ? GROUP BY date",
                      con, params=(START, END)).set_index("date")["n"]
    days = sorted(cnt[cnt >= 0.1 * cnt.max()].index)
    syms = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM daily_ohlcv ORDER BY symbol")]
    di, si = {d: i for i, d in enumerate(days)}, {s: i for i, s in enumerate(syms)}
    C, A, V = (np.full((len(days), len(syms)), np.nan) for _ in range(3))
    for ch in pd.read_sql("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv NOT INDEXED WHERE date BETWEEN ? AND ?",
                          con, params=(START, END), chunksize=500_000):
        ch = ch[ch["date"].isin(di) & (ch["close"] > 0) & (ch["adj_close"] > 0)]
        r, c = ch["date"].map(di).to_numpy(), ch["symbol"].map(si).to_numpy()
        C[r, c], A[r, c], V[r, c] = ch["close"], ch["adj_close"], ch["volume"]
    # 분할 보정: 단차가 비율과 맞는 unadjusted 만
    fixed = []
    for s, d, q in con.execute("SELECT symbol, date, ratio FROM split_events WHERE status='unadjusted' AND ratio > 0 "
                               "ORDER BY symbol, date"):
        j = si.get(s)
        if j is None:
            continue
        k = int(np.searchsorted(days, d))
        bars = np.flatnonzero(~np.isnan(C[:, j]))
        a, b = bars[bars < k], bars[bars >= k]
        if len(a) and len(b) and 0.75 <= C[b[0], j] / C[a[-1], j] * q <= 1.33:
            C[:b[0], j] /= q
            A[:b[0], j] /= q
            V[:b[0], j] *= q
            fixed.append(f"{s} {d} {q:g}")
    # 당시 가격 배수: 결제 기간별 FINRA 하루 평균 거래량 ÷ 같은 기간 야후 평균 거래량
    sd = [r[0] for r in con.execute("SELECT DISTINCT settlement_date FROM short_interest ORDER BY 1")
          if len(r[0]) == 8 and r[0].isdigit()]
    fk = {s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(syms)}
    D = np.array(days)
    M = np.ones_like(C)
    nxt = np.full(len(syms), np.nan)                # 뒤쪽에서 가장 가까운 '구한 값'
    for p, d in reversed(list(zip([""] + sd[:-1], sd))):
        rows = np.flatnonzero((D > p) & (D <= d))
        if not len(rows):
            continue
        fin = np.full(len(syms), np.nan)
        for s, v in con.execute("SELECT symbol, avg_daily_vol FROM short_interest WHERE settlement_date=?", (d,)):
            if s in fk and v:
                fin[fk[s]] = v
        vv = V[rows]
        n = (~np.isnan(vv)).sum(0)
        with np.errstate(all="ignore"):
            m = fin / (np.nansum(vv, 0) / n)
        m[(n < 5) | ~np.isfinite(m) | (m <= 0)] = np.nan
        m[(m >= 0.8) & (m <= 1.25)] = 1.0
        nxt = np.where(np.isnan(m), nxt, m)
        M[rows] = np.where(np.isnan(nxt), 1.0, nxt)
    rec = pd.read_sql(REC_SQL, con, params=(REC0,))
    con.close()
    first = {}
    for s, d in ro("us_seed.db").execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"):
        s = s.replace(".", "-").replace("$", "-P")  # 목록 표기 → 시세 표기(첫 실행 뒤 추가. 순위에 든 종목 중 걸린 것 0개)
        first[s] = min(d, first.get(s, d))
    late = np.array([first.get(s, "") if first.get(s, "") > SNAP0 else "" for s in syms])
    fx = pd.read_sql("SELECT date, close FROM market_daily WHERE series='USDKRW' ORDER BY date", ro("us_market.db")).dropna()
    fxd = fx["date"].to_numpy(str)
    FX = fx["close"].to_numpy(float)[np.searchsorted(fxd, D.astype(str), side="right") - 1]
    return D, np.array(syms), C, A, V, M, late, rec, FX, fixed


# ── 2. 순위 ───────────────────────────────────────────────────────────
def ranks(D, syms, C, A, V, M, late):
    k0 = int(np.flatnonzero(D == SIG0)[0])
    R = np.full_like(A, np.nan)
    R[1:] = A[1:] / A[:-1] - 1                      # 운영과 같이 이웃한 세션 둘 다 봉이 있을 때만
    amt = C * V
    RK = np.full((len(D), len(syms)), NORANK, np.int32)
    ORD = []
    for t in range(k0, len(D) - 1):
        w = R[t - 20:t + 1]
        with np.errstate(all="ignore"):
            n = (~np.isnan(w)).sum(0)
            mu = np.nansum(w, 0) / n
            sd = np.sqrt(np.nansum((w - mu) ** 2, 0) / np.where(n > 1, n - 1, np.nan))
            a = amt[t - 19:t + 1]
            a20 = np.nansum(a, 0) / (~np.isnan(a)).sum(0)
            px = C[t] / M[t]
            base = (px >= 5) & (a20 >= 1e6)
            if t == k0:
                cov = (~np.isnan(A[t - 252, base])).mean()
                print(f"첫 신호일 {D[t]} · 252세션 전 보유율 {cov:.1%} (분모 {base.sum():,})")
                assert cov >= 0.9, "보유율 90% 미만 — 중단"
            ok = base & (sd >= 0.003) & ((w == 0).sum(0) / n <= 0.5) & (late <= D[t])
            w63 = R[t - 62:t + 1]
            up = (w63 > 0).sum(0) / (~np.isnan(w63)).sum(0)
            mom = A[t - 21] / A[t - 252] - 1
            lg = np.log10(a20)
        ix = np.flatnonzero(ok)
        sc = 0
        for f in (mom, up, lg):
            sc = sc + pd.Series(f[ix]).rank(pct=True).fillna(0.5).to_numpy()
        has = ~np.isnan(mom[ix])
        ix, sc = ix[has], sc[has]
        o = ix[np.lexsort((ix, -sc))]               # syms 는 오름차순이라 번호 순서 = 종목코드 순서
        RK[t, o] = np.arange(1, len(o) + 1)
        ORD.append(o[:400])
    return k0, RK, dict(zip(range(k0, len(D) - 1), ORD))


def recorded(D, syms, RK, ORD, rec):
    RK, ORD, si, n = RK.copy(), dict(ORD), {s: j for j, s in enumerate(syms)}, 0
    for d, g in rec.groupby("date"):
        t = int(np.searchsorted(D, d))
        if t >= len(D) or D[t] != d or t not in ORD:
            continue
        g = g[g["symbol"].isin(si)].sort_values("rank")
        ix = g["symbol"].map(si).to_numpy()
        RK[t] = NORANK
        RK[t, ix] = g["rank"].to_numpy()
        ORD[t] = ix[:400]
        n += 1
    print(f"실제 기록 순위로 바꾼 날 {n}일")
    return RK, ORD


# ── 3. 바꿔 담기 ──────────────────────────────────────────────────────
def offsets(P):
    return np.round(np.linspace(1, P, min(P, 20))).astype(int)


def plan(N, k, P, off, k0, L, RK, ORD, bar, literal=False):
    """첫 보유 종목과 {거래일: (파는 자리, 새 종목)}. 비용 · 세금과 무관하다."""
    def pick(s, ban, m):
        return [j for j in ORD[s] if bar[s + 1, j] and j not in ban][:m]
    cur = np.array(pick(k0, (), N))
    first, tr = cur.copy(), {}
    for s in range(k0 + off, L - 1, P):
        out = np.flatnonzero(RK[s, cur] > k * N)
        # 해석(가): 방금 판 종목을 그 자리에서 되사지는 않는다('들고 있지 않은' = 팔기 전 보유 기준)
        ban = set((np.delete(cur, out) if literal else cur).tolist())
        new = np.array(pick(s, ban, len(out)), int)
        tr[s + 1] = (out, new)
        cur[out] = new
    return first, tr


def daily(first, tr, k0, L, P, costs, even=False, literal=False):
    """종목별 주식 수로 하루씩 평가. 돌려주는 것: 비용별 일수익 (세션, 비용)."""
    h = costs[:, None] / 2
    cur, t0 = first.copy(), k0 + 1
    sh = np.ones((len(costs), 1)) / len(cur) / P[t0, cur]
    nav = np.ones((L - t0 + 1, len(costs)))
    for t in range(t0 + 1, L + 1):
        val = sh * P[t, cur]
        if t in tr:
            out, new = tr[t]
            if even:                                # 전 종목을 같은 금액으로: N·x = 총액 − 비용(판 금액 + 산 금액)
                old = val.copy()
                old[:, out] = 0
                sold = val[:, out].sum(1, keepdims=True)
                if literal and len(out):            # (나): 판 돈으로 새 종목을 산 뒤, 그 상태에서 다시 맞춘다
                    val[:, out] = old[:, out] = sold * (1 - h) / (1 + h) / len(out)
                    sold = 0.0
                x = val.mean(1, keepdims=True)
                for _ in range(30):
                    x = (val.sum(1, keepdims=True) - h * (sold + np.abs(x - old).sum(1, keepdims=True))) / len(cur)
                cur[out] = new
                val = np.repeat(x, len(cur), 1)
                sh = val / P[t, cur]
            elif len(out):
                cash = val[:, out].sum(1, keepdims=True) * (1 - h)
                val[:, out] = cash / len(out) / (1 + h)      # 해석: 산 금액 × (1 + c/2) = 쓴 돈
                cur[out] = new
                sh[:, out] = val[:, out] / P[t, new]
        nav[t - t0] = val.sum(1)
    return nav[1:] / nav[:-1] - 1


def taxed(first, tr, k0, L, NI, CG, FX, yr, pay, c, literal=False):
    """시작 자금 넷의 (전량 매도, 계속 보유) 원화 총배수. 취득 원가는 이동평균(원화)."""
    h, t0, cur = c / 2, k0 + 1, first.copy()
    N, last = len(cur), k0 + 1
    usd = CAPS[:, None] / FX[t0]
    sh = np.repeat(usd / N, N, 1) / (1 + h) / NI[t0, cur]
    cost = np.repeat(CAPS[:, None] / N, N, 1)       # 수수료 포함 매수 대금(원화)
    gain = {}

    def due(y):
        return 0.22 * np.maximum(gain.get(y, 0.0) - 2.5e6, 0) * np.ones((len(CAPS), 1))

    def book(t, g):
        gain[yr[t]] = gain.get(yr[t], 0.0) + g.sum(1, keepdims=True)
    for t in sorted(set(tr) | set(pay) | {L}):
        cost += sh * (CG[t, cur] - CG[last, cur]) * FX[t]   # 재투자한 배당 → 취득 원가
        last = t
        if t in tr and len(tr[t][0]):                       # 해석: 교체와 납부가 같은 날이면 교체 먼저
            out, new = tr[t]
            got = sh[:, out] * NI[t, cur[out]] * (1 - h)
            book(t, got * FX[t] - cost[:, out])
            each = got.sum(1, keepdims=True) / len(out)
            cur[out] = new
            sh[:, out] = each / (1 + h) / NI[t, new]
            cost[:, out] = each * FX[t]
        if t in pay:
            net = sh * NI[t, cur] * (1 - h) * FX[t]
            f = due(pay[t]) / net.sum(1, keepdims=True)
            book(t, f * (net - cost))
            sh, cost = sh * (1 - f), cost * (1 - f)
    val = sh * NI[L, cur] * FX[L]
    hold = val.sum(1, keepdims=True) * (1 - h * literal) - due(yr[L])
    book(L, val * (1 - h) - cost)
    liq = val.sum(1, keepdims=True) * (1 - h) - due(yr[L])
    return (liq / CAPS[:, None])[:, 0], (hold / CAPS[:, None])[:, 0]


# ── 4. 통계 · 판정 ────────────────────────────────────────────────────
def boot_index(n):
    for b in (63, 126):
        st = np.random.default_rng(20261231).integers(0, n, (10000, -(-n // b)))
        yield ((st[:, :, None] + np.arange(b)) % n).reshape(10000, -1)[:, :n].astype(np.int32)


def ci(d, idx, alpha):
    q = np.array([np.percentile(d[i].mean(1), [50 * alpha, 100 - 50 * alpha]) for i in idx]) * 252 * 100
    return q[:, 0].min(), q[:, 1].max()


def label(r):
    if r.lo_c > 0 and r.p_q < 0.05 and r.h1 > 0 and r.h2 > 0:
        return "통과"
    if r.lo95 > 0 and r.p_q < 0.05:
        return "기움"
    return "거꾸로" if r.hi95 < 0 and r.p_q < 0.05 else "근거 없음"


def prepare():
    T = time.time()
    f = Path(CACHE) / "r01_load.npz" if CACHE else None
    if f and f.exists():                            # DB 를 바꾸면 이 파일을 지우고 돌린다
        with np.load(f) as z:
            D, syms, C, A, V, M, late, FX, fixed = (z[f"arr_{i}"] for i in range(9))
        with ro("us_ohlcv.db") as con:
            rec = pd.read_sql(REC_SQL, con, params=(REC0,))
    else:
        D, syms, C, A, V, M, late, rec, FX, fixed = load()
        if f:
            np.savez(f, D, syms, C, A, V, M, late, FX, np.array(fixed))
    print(f"거래일 {len(D)} · 종목 {len(syms):,} · 분할 보정 {len(fixed)}건 ({', '.join(fixed)}) · {time.time() - T:.0f}초")
    k0, RK, ORD = ranks(D, syms, C, A, V, M, late)
    L = len(D) - 1
    RK2, ORD2 = recorded(D, syms, RK, ORD, rec)
    print(f"순위 끝 · {time.time() - T:.0f}초")
    # 상위 400 안에 든 적 있는 종목만 남긴다
    use = np.unique(np.concatenate([*ORD.values(), *ORD2.values()]))
    pos = np.full(len(syms), -1)
    pos[use] = np.arange(len(use))
    RK, RK2 = RK[:, use], RK2[:, use]
    ORD, ORD2 = ({t: pos[o] for t, o in x.items()} for x in (ORD, ORD2))
    C, A = C[:, use], A[:, use]
    bar = ~np.isnan(C)
    P, PC = pd.DataFrame(A).ffill().to_numpy(), pd.DataFrame(C).ffill().to_numpy()
    ra, rc = np.zeros_like(P), np.zeros_like(P)
    ra[1:], rc[1:] = np.nan_to_num(P[1:] / P[:-1] - 1), np.nan_to_num(PC[1:] / PC[:-1] - 1)
    dv = np.where((ra - rc > 0.0003) & (ra - rc < 0.25), ra - rc, 0.0)
    NI = np.cumprod(1 + ra - 0.15 * dv, 0)          # 해석: 띠 밖의 차이는 떼지 않고 adj_close 수익 그대로 둔다
    CG = np.zeros_like(NI)
    CG[1:] = np.cumsum(NI[:-1] * 0.85 * dv[1:], 0)
    # 귀속 연도 = 다음 거래일의 해(마지막 날은 20261231 이 다음 거래일이라 2026)
    yr = np.array([int(d[:4]) for d in D[1:]] + [2026])
    pay = {int(np.flatnonzero(np.char.startswith(D.astype(str), f"{y}05"))[-1]): y - 1 for y in (2025, 2026)}
    print(f"준비 끝 · {time.time() - T:.0f}초")
    return D, k0, L, RK, ORD, RK2, ORD2, bar, P, NI, CG, FX, yr, pay


def compute(Z, literal):
    T = time.time()
    D, k0, L, RK, ORD, RK2, ORD2, bar, P, NI, CG, FX, yr, pay = Z
    ret, even, reco, liq, hold, usd = {}, {}, {}, {}, {}, {}
    ann = 252 / (L - k0 - 1)
    cagr = lambda r: (np.prod(1 + r, 0) ** ann - 1) * 100
    for N in NS:
        for k, Pd in (BASE,) + RULES:
            a, b, c, d = [], [], [], []
            for off in offsets(Pd):
                f, tr = plan(N, k, Pd, off, k0, L, RK, ORD, bar, literal)
                a.append(daily(f, tr, k0, L, P, COSTS))
                b.append(daily(f, tr, k0, L, P, COSTS[J:J + 1], True, literal)[:, 0])
                d.append([taxed(f, tr, k0, L, NI, CG, FX, yr, pay, c_, literal) for c_ in COSTS[1:]])
                f, tr = plan(N, k, Pd, off, k0, L, RK2, ORD2, bar, literal)
                c.append(daily(f, tr, k0, L, P, COSTS[J:J + 1])[:, 0])
            key = (N, k, Pd)
            ret[key], even[key], reco[key] = np.mean(a, 0), np.mean(b, 0), np.mean(c, 0)
            z = ((np.array(d) ** ann - 1) * 100).mean(0)    # (비용 0.2 · 0.3 · 0.5, 전량/보유, 자금)
            liq[key], hold[key] = z[:, 0], z[:, 1]
            usd[key] = np.mean([cagr(x[:, J]) for x in a]) if literal else cagr(ret[key][:, J])
    print(f"모의 끝 · 일수익 {L - k0 - 1}일 ({D[k0 + 2]} ~ {D[L]}) · {time.time() - T:.0f}초")
    n = L - k0 - 1
    idx = list(boot_index(n))
    qtr = np.array([d[:4] + str((int(d[4:6]) - 1) // 3 + 1) for d in D[k0 + 2:]])
    rows = []
    for N in NS:
        b = (N,) + BASE
        for k, Pd in RULES:
            key = (N, k, Pd)
            dc = ret[key] - ret[b]
            d = dc[:, J]
            qm = pd.Series(d).groupby(qtr).mean()
            r = dict(k=k, P=Pd, N=N, diff=d.mean() * 25200, cagr=usd[key] - usd[b])
            r["lo95"], r["hi95"] = ci(d, idx, 0.05)
            r["lo_c"], r["hi_c"] = ci(d, idx, 0.05 / 24)
            r.update(p_q=stats.ttest_1samp(qm, 0).pvalue, h1=d[:302].mean() * 25200, h2=d[302:].mean() * 25200)
            for c, x in zip(("c0", "c02", "c03", "c05"), dc.mean(0) * 25200):
                r[c] = x
            r["even"] = (even[key] - even[b]).mean() * 25200
            r["rec"] = (reco[key] - reco[b]).mean() * 25200
            for i, w in enumerate(("1천만", "3천만", "1억", "3억")):
                r["세후_" + w] = liq[key][0, i] - liq[b][0, i]
                r["보유_" + w] = hold[key][0, i] - hold[b][0, i]
            r["label"] = label(pd.Series(r))
            rows.append(r)
    J_ = pd.DataFrame(rows)
    lv = pd.DataFrame([dict(N=N, k=k, P=Pd, 연수익=usd[N, k, Pd],
                            **{f"{m}{c}_{w}": v[N, k, Pd][ci_, i] for m, v in (("세후", liq), ("세후보유", hold))
                               for ci_, c in enumerate(("0.2", "0.3", "0.5"))
                               for i, w in enumerate(("1천만", "3천만", "10천만", "30천만"))}) for N, k, Pd in ret])
    print(f"통계 끝 · {time.time() - T:.0f}초 · 분기 {len(set(qtr))}개")
    return J_, lv


def grade(J_):
    out = {}
    tax = [c for c in J_.columns if c.startswith("세후_")]
    for k, Pd in RULES:
        g = J_[(J_.k == k) & (J_.P == Pd)].set_index("N")
        ps = g[g.label == "통과"]
        cand = any((r[tax] > 0).all() and r["even"] > 0 and r["rec"] > 0 for _, r in ps.iterrows()) and (g["diff"] > 0).all()
        shut = not g.label.isin(["통과", "기움"]).any() and g.loc[20, "hi_c"] < 1 and g.loc[50, "hi_c"] < 1
        out[(k, Pd)] = "채택 후보" if cand else "닫음" if shut else "보류"
    v = set(out.values())
    return out, "채택 후보(교체 규칙 개선)" if "채택 후보" in v else "닫음" if v == {"닫음"} else "보류"


def show(J_, lv, name):
    print(f"\n══ 읽기 {name} ══\n[칸 24개] 연 %p, 왕복 0.2% · (규칙 − 같은 N 의 k=1·P=20)")
    print(J_[["k", "P", "N", "diff", "cagr", "lo95", "hi95", "lo_c", "hi_c", "p_q", "h1", "h2", "label"]].round(3).to_string(index=False))
    print("\n[비용 0 · 0.3 · 0.5% · 비중 맞춤 판 · 실제 기록 판 · 양도세 뒤(전량 매도)]")
    print(J_[["k", "P", "N", "c0", "c03", "c05", "even", "rec", "세후_1천만", "세후_3천만", "세후_1억", "세후_3억"]].round(3).to_string(index=False))
    g, total = grade(J_)
    print("\n[규칙 등급] " + " · ".join(f"(k={k},P={p}) {v}" for (k, p), v in g.items()) + f"\n[전체 결론] {total}")
    return ["규칙 등급: " + " · ".join(f"(k={k},P={p}) {v}" for (k, p), v in g.items()), f"전체 결론: {total}"]


# ── 5. 원본 산출물과 대조 ─────────────────────────────────────────────
def compare(res):
    MAP = dict(diff="est", cagr="comp", lo95="lo", hi95="hi", lo_c="lob", hi_c="hib", p_q="p_q", h1="first", h2="second",
               c0="cost0.0", c02="cost0.2", c03="cost0.3", c05="cost0.5", even="even", rec="rec",
               세후_1천만="tax1천만", 세후_3천만="tax3천만", 세후_1억="tax10천만", 세후_3억="tax30천만")
    oj, og = (pd.read_csv(HERE / "out" / f) for f in ("judged_cells.csv", "grid.csv"))
    out = ["r01_recompute.py(독립 재계산) 대 원본 out/judged_cells.csv · out/grid.csv — 최대 절대 차이",
           "단위 %p/년(p_q 는 p 값). 원본 CSV 는 소수 4자리라 0.00005 까지는 반올림이다.",
           "가 = 원본을 열기 전에 정한 읽기 · 나 = 원본의 읽기(차이 넷은 r01_recompute.py 머리말)", ""]
    for name, (J_, lv, gr) in res.items():
        m = J_.merge(oj, on=["k", "P", "N"], suffixes=("", "_o"), validate="1:1")
        assert len(m) == len(oj) == 24
        out.append(f"── 읽기 {name} · 판정 칸 {len(m)}개 ──")
        for a, b in MAP.items():
            d = (m[a] - m[b + "_o" if b in J_.columns else b]).abs()
            w = m.loc[d.idxmax()]
            out.append(f"{b:<10} 최대 {d.max():.5f} (k={w.k} P={w.P} N={w.N}) · 0.0001 넘는 칸 {(d > 1e-4).sum()}")
        bad = m[m.label != m.label_o]
        out.append(f"라벨 불일치 {len(bad)}개" + "".join(f" (k={r.k},P={r.P},N={r.N}) {r.label}/{r.label_o}" for r in bad.itertuples()))
        g = lv.merge(og, on=["N", "k", "P"], suffixes=("", "_o"), validate="1:1")
        out.append(f"grid.csv {len(g)}행(규칙 6 + 기준, N 4)")
        for pre in ("연수익", "세후0.2", "세후0.3", "세후0.5", "세후보유0.2", "세후보유0.3", "세후보유0.5"):
            cs = [c for c in lv if c == pre or c.startswith(pre + "_")]
            d = np.abs(g[cs].to_numpy() - g[[c + "_o" for c in cs]].to_numpy())
            out.append(f"{pre:<10} 최대 {d.max():.5f} · 값 {d.size}개 중 0.0001 넘는 것 {(d > 1e-4).sum()}")
        out += gr + [""]
    log = (HERE / "out" / "results_log.txt").read_text(encoding="utf-8").splitlines()
    out += ["── 원본 results_log.txt ──"] + [x for x in log if x.startswith(("[규칙 등급]", "[전체 결론]"))]
    out += ["", "대조하지 않은 것: judged_cells 의 해별 차이 · 교체율(turn) · live 열, grid 의 나머지 규칙 68개와 변동성 · 낙폭 · 비중 · 낸 세금, 종목 수 · 순위대 표."]
    (HERE / "out" / "compare_r01.txt").write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    print("\n" + "\n".join(out))


def main():
    Z, res = prepare(), {}
    for name in ("가", "나"):
        J_, lv = compute(Z, name == "나")
        res[name] = (J_, lv, show(J_, lv, name))
        if CACHE:
            J_.to_pickle(Path(CACHE) / f"r01_cells_{name}.pkl")
    if (HERE / "out" / "judged_cells.csv").exists():
        compare(res)


if __name__ == "__main__":
    main()
