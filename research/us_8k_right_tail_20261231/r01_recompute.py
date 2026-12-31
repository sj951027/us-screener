"""독립 재계산 — SPEC.md 와 정본 DB 만 보고 새로 짠 것(다른 스크립트를 옮기지 않았다).

사용: python r01_recompute.py <정본 DB 폴더> <결과 폴더>            계산 · 저장 · sha256
      python r01_recompute.py <정본 DB 폴더> <결과 폴더> --compare   저장해 둔 결과를 out/ 과 대조(계산하지 않음)
가짜 사건(SPEC §6)은 계산하지 않는다. DB 는 mode=ro 로만 연다.
"""
import bisect
import csv
import hashlib
import math
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

H = (20, 40, 60)
D0, ENTRY0, LIST0 = "20230713", "20231101", "20260712"
W_TH, L_TH = 0.50, -0.40
REF = {20: (0.30, -0.25), 40: (0.40, -0.33), 60: (0.50, -0.40)}
COST, NB, SEED, NCELL = 0.005, 20000, 20261231, 18
SIG = ("A", "AK", "B")
GROUPS = SIG + ("O",)
YEARS = (("2324", "202311", "202412"), ("2025", "202501", "202512"), ("2026", "202601", "202612"))
SERIES = ("M_win", "M_raw", "MM_win", "MD_win", "W", "L", "A", "W_M", "L_M", "A_M", "W_D", "L_D", "A_D",
          "Ws_M", "Ls_M", "As_M", "spx_raw")


def ro(folder, name):
    return sqlite3.connect("file:%s/%s?mode=ro" % (folder.replace("\\", "/"), name), uri=True)


# ---------- 시세 행렬 ----------
def load_prices(db, out):
    cache = os.path.join(out, "r01_px.npz")
    if os.path.exists(cache):
        z = np.load(cache)
        return [str(x) for x in z["D"]], [str(x) for x in z["S"]], z["C"], z["V"]
    con = ro(db, "us_ohlcv.db")
    cnt = dict(con.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE date>=? GROUP BY date", (D0,)))
    top = max(cnt.values())
    D = sorted(d for d, n in cnt.items() if n >= 0.10 * top)
    print("거래일", len(D), D[0], D[-1], "버린 날", sorted(set(cnt) - set(D)), flush=True)
    pos = {d: i for i, d in enumerate(D)}
    cap = 9000
    C = np.full((len(D), cap), np.nan)
    V = np.zeros((len(D), cap))
    sidx = {}
    cur = con.execute("SELECT symbol, date, close, volume FROM daily_ohlcv")
    while True:
        rows = cur.fetchmany(20000)
        if not rows:
            break
        for s, d, c, v in rows:
            i = pos.get(d)
            if i is None:
                continue
            j = sidx.setdefault(s, len(sidx))
            if c is not None and c > 0:
                C[i, j] = c
                V[i, j] = v or 0
    con.close()
    names = sorted(sidx)
    order = [sidx[s] for s in names]
    C, V = C[:, order], V[:, order]
    np.savez(cache, D=np.array(D), S=np.array(names), C=C, V=V)
    return D, names, C, V


def price_multiple(db, D, S, C, V):
    """그 기간 FINRA 평균 거래량 ÷ 야후 평균 거래량."""
    con = ro(db, "us_ohlcv.db")
    settle = sorted(e for (e,) in con.execute("SELECT DISTINCT settlement_date FROM short_interest")
                    if len(e) == 8 and e.isdigit())
    col = defaultdict(list)
    for j, s in enumerate(S):
        col[s.replace("-P", "PR").replace("-", "")].append(j)
    K, N = len(settle), len(S)
    m = np.full((K, N), np.nan)
    span = []
    prev = ""
    for k, e in enumerate(settle):
        a, b = bisect.bisect_right(D, prev), bisect.bisect_right(D, e)
        span.append((a, b))
        prev = e
        if b - a < 5:
            continue
        nb = np.isfinite(C[a:b]).sum(0)
        with np.errstate(all="ignore"):
            yav = V[a:b].sum(0) / nb
        fin = np.full(N, np.nan)
        for s, v in con.execute("SELECT symbol, avg_daily_vol FROM short_interest WHERE settlement_date=?", (e,)):
            if s in col and v is not None:
                fin[col[s]] = v
        ok = (nb >= 5) & (yav > 0) & (fin > 0)
        m[k, ok] = fin[ok] / yav[ok]
    con.close()
    m[(m >= 0.8) & (m <= 1.25)] = 1.0
    nxt = np.full(N, np.nan)
    for k in range(K - 1, -1, -1):
        nxt = np.where(np.isfinite(m[k]), m[k], nxt)
        m[k] = np.where(np.isfinite(nxt), nxt, 1.0)
    R = np.ones(C.shape)
    for k, (a, b) in enumerate(span):
        R[a:b] = m[k]
    return R


# ---------- 사건 ----------
def load_filings(db):
    con = ro(db, "us_fundamentals.db")
    ny = ZoneInfo("America/New_York")
    rows = []
    for cik, acc, items in con.execute(
            "SELECT cik, accepted, items FROM earnings_events WHERE form='8-K' AND accepted>='2023-01-01'"):
        t = datetime.strptime(acc[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        codes = frozenset(x.strip() for x in (items or "").split(",") if x.strip())
        rows.append((cik, t.astimezone(ny).date(), codes))
    by_t = defaultdict(set)
    for cik, tk in con.execute("SELECT cik, ticker FROM cik_ticker"):
        by_t["".join(tk.upper().split())].add(cik)
    con.close()
    by_c = defaultdict(list)
    for tk, cs in by_t.items():
        if len(cs) == 1:
            by_c[next(iter(cs))].append(tk)
    return rows, {c: sorted(v) for c, v in by_c.items()}


def build_events(rows):
    earn = {(c, a) for c, a, i in rows if "2.02" in i}
    base = [(c, a, i) for c, a, i in rows if (c, a) not in earn]
    sigday = {(c, a) for c, a, i in base if "1.01" in i or "8.01" in i}
    fin = {"2.03", "3.02", "3.03", "5.03"}
    cand = {
        "A": {(c, a) for c, a, i in base if "1.01" in i},
        "AK": {(c, a) for c, a, i in base if "1.01" in i and not (i & fin)},
        "B": {(c, a) for c, a, i in base if "8.01" in i},
        "O": {(c, a) for c, a, i in base if "1.01" not in i and "8.01" not in i and (i - {"9.01"})
              and (c, a) not in sigday},
    }
    out = {}
    for g, st in cand.items():
        keep, last = [], {}
        for c, a in sorted(st):
            if c in last and (a - last[c]).days <= 90:
                continue
            last[c] = a
            keep.append((c, a))
        out[g] = keep
    return out


def filed_window(db, D, col, tick, shape):
    """'8-K 내는 회사'의 두 번째 읽기(대조에서 나온 차이의 원인 확인용, 2026-12-31 첫 대조 뒤에 넣음):
    공시를 진입 자리(접수일 뒤 첫 거래일)로 옮겨 i−249 … i 안에 있으면 참. 창이 D 앞으로 넘어가면 평일 수로 거슬러 세고 2022-09 부터의 공시를 쓴다."""
    con = ro(db, "us_fundamentals.db")
    ny = ZoneInfo("America/New_York")
    ok = np.zeros(shape, dtype=bool)
    d0 = np.datetime64("%s-%s-%s" % (D[0][:4], D[0][4:6], D[0][6:]))
    for cik, acc in con.execute("SELECT cik, accepted FROM earnings_events WHERE form='8-K' AND accepted>='2022-09-01'"):
        cols = [col[t] for t in tick.get(cik, ()) if t in col]
        if not cols:
            continue
        a = datetime.strptime(acc[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).astimezone(ny).date()
        k = bisect.bisect_right(D, a.strftime("%Y%m%d"))
        if k == 0:
            k = 1 - int(np.busday_count(np.datetime64(a), d0))
        if k + 250 > 0:
            for j in cols:
                ok[max(k, 0):k + 250, j] = True
    con.close()
    return ok


# ---------- 하루 계산 ----------
def ranks5(x):
    """rank 0 부터, 동률은 종목코드(=열) 오름차순."""
    n = len(x)
    rk = np.empty(n, dtype=np.int64)
    rk[np.argsort(x, kind="stable")] = np.arange(n)
    return (5 * rk) // n


def amt_vol(C, V, k):
    c, v = C[k - 19:k + 1], V[k - 19:k + 1]
    bar = np.isfinite(c)
    nb = bar.sum(0)
    with np.errstate(all="ignore"):
        a = np.where(bar, c * v, 0.0).sum(0) / nb
        lr = np.log(C[k - 19:k + 1] / C[k - 20:k])
        n = np.isfinite(lr).sum(0)
        mu = np.where(np.isfinite(lr), lr, 0).sum(0) / n
        sd = np.sqrt((np.where(np.isfinite(lr), lr - mu, 0) ** 2).sum(0) / (n - 1))
    sd[n < 10] = np.nan
    return nb, a, sd


def cell_mean(cell, vals, want):
    """want 칸들의 평균(칸 번호 −1 은 NaN)."""
    ok = cell >= 0
    n = np.bincount(cell[ok], minlength=25)
    s = np.bincount(cell[ok], weights=vals[ok].astype(float), minlength=25)
    with np.errstate(all="ignore"):
        m = s / n
    return np.where(want >= 0, m[want], np.nan)


def run_variant(kind, D, S, C, V, F, R, first, spx, day_ev, lastfile, filed):
    recs = []
    i0 = bisect.bisect_left(D, ENTRY0)
    T = len(D)
    late = np.array([first.get(s, "") if first.get(s, "") > LIST0 else "" for s in S])
    for i in range(i0, T - min(H)):
        d, g = D[i], i - 1
        nb, a20, vol = amt_vol(C, V, g)
        px = C[g] if kind == "oldguard" else C[g] / R[g]
        with np.errstate(all="ignore"):
            mv = C[i] / C[g]
            ok = (np.isfinite(C[g]) & (px >= 5) & (nb >= 15) & (a20 >= 1e6) & np.isfinite(C[i])
                  & (mv >= 0.2) & (mv <= 5) & ~((late != "") & (d < late)))
        if kind == "filers":
            ok &= (lastfile[i] > 0) & (lastfile[i] >= (int(D[i - 250]) if i >= 250 else 0))
        if kind == "filers2":
            ok &= filed[i]
        idx = np.flatnonzero(ok)
        where = np.full(len(S), -1)
        where[idx] = np.arange(len(idx))
        # 사건 종목 고르기
        ev = []
        for grp, cik, a, cols in day_ev.get(i, ()):
            c2 = [j for j in cols if ok[j]]
            if c2:
                ev.append((grp, cik, a, min(c2, key=lambda j: (-a20[j], S[j]))))
        if not ev:
            continue
        e = np.array([where[x[3]] for x in ev])

        def cells(am, vl):
            q = np.full(len(idx), -1)
            has = np.flatnonzero(np.isfinite(vl[idx]))
            qa, qv = ranks5(am[idx][has]), ranks5(vl[idx][has])
            q[has] = qa * 5 + qv
            return q
        qM = cells(a20, vol)
        _, a20d, vold = amt_vol(C, V, i)
        qD = cells(a20d, vold)
        out = [dict(g=x[0], cik=x[1], a=x[2], sym=S[x[3]], i=i, d=d, mult=R[g, x[3]], cell=int(qM[e[k]]),
                    celld=int(qD[e[k]])) for k, x in enumerate(ev)]
        for h in H:
            if i + h >= T:
                continue
            r = F[i + h, idx] / C[i, idx] - 1
            lo, hi = np.percentile(r, [1, 99])
            rw = np.clip(r, lo, hi)
            sp = spx[i + h] / spx[i] - 1
            res = {"r": r[e], "sp": np.full(len(e), sp), "U": np.full(len(e), r.mean()),
                   "x": r[e] - r.mean(), "xw": rw[e] - rw.mean(),
                   "xM": r[e] - cell_mean(qM, r, qM[e]), "xMw": rw[e] - cell_mean(qM, rw, qM[e]),
                   "xDw": rw[e] - cell_mean(qD, rw, qD[e])}
            for nm, th in (("", (W_TH, L_TH)), ("s", REF[h])):
                w, l = (r >= th[0]).astype(float), (r <= th[1]).astype(float)
                for tag, q in (("", None), ("_M", qM), ("_D", qD)):
                    if nm == "s" and tag != "_M":
                        continue
                    bw = np.full(len(e), w.mean()) if q is None else cell_mean(q, w, q[e])
                    bl = np.full(len(e), l.mean()) if q is None else cell_mean(q, l, q[e])
                    res["pW" + nm + tag], res["pL" + nm + tag] = bw, bl
                    res["W" + nm + tag], res["L" + nm + tag] = w[e] - bw, l[e] - bl
            uq = np.percentile(r, [5, 25, 50, 75, 95])
            for k in range(len(ev)):
                q = {n: float(v[k]) for n, v in res.items()}
                q["uq"] = uq
                seg = F[i:i + h + 1, ev[k][3]]
                z = seg[1:] / seg[:-1]
                q["jump"] = bool((z >= 5).any() or (z <= 0.2).any())
                out[k][h] = q
        recs += out
    return recs


# ---------- 통계 ----------
_CNT = {}


def boot_counts(n):
    if n not in _CNT:
        res = []
        for b in (3, 6):
            rng = np.random.default_rng(SEED)
            st = rng.integers(0, n, size=(NB, math.ceil(n / b)))
            ix = ((st[:, :, None] + np.arange(b)) % n).reshape(NB, -1)[:, :n]
            w = np.zeros((NB, n))
            for c in range(n):
                np.add.at(w, (np.arange(NB), ix[:, c]), 1.0)
            res.append(w / n)
        _CNT[n] = res
    return _CNT[n]


def interval(vec, bonf):
    n = len(vec)
    if n < 12 or not np.isfinite(vec).all():
        return (np.nan,) * 4
    p = [2.5, 97.5, 2.5 / NCELL, 100 - 2.5 / NCELL]
    q = np.array([np.percentile(w @ vec, p) for w in boot_counts(n)])
    lo, hi = q.min(0), q.max(0)
    return lo[0], hi[1], (lo[2] if bonf else np.nan), (hi[3] if bonf else np.nan)


def month_table(recs, h, months):
    by = defaultdict(list)
    for x in recs:
        if h in x and x["d"][:6] in months:
            by[x["d"][:6]].append(x)
    keep = sorted(m for m, v in by.items() if len(v) >= 5)
    tab = {s: np.full(len(keep), np.nan) for s in SERIES}

    def avg(v):
        v = np.array(v, float)
        v = v[np.isfinite(v)]
        return v.mean() if len(v) else np.nan
    for k, m in enumerate(keep):
        q = [x[h] for x in by[m]]
        for s, f in (("M_win", "xw"), ("M_raw", "x"), ("MM_win", "xMw"), ("MD_win", "xDw")):
            tab[s][k] = avg([y[f] for y in q])
        tab["spx_raw"][k] = avg([y["r"] - y["sp"] for y in q])
        for t in ("", "_M", "_D", "s_M"):
            w, l = [y["W" + t] for y in q], [y["L" + t] for y in q]
            tab["W" + t][k], tab["L" + t][k] = avg(w), avg(l)
            tab["A" + t][k] = avg([a - b for a, b in zip(w, l)])
    return keep, tab, [x for m in keep for x in by[m]]


def summarize(keep, tab, evs, h):
    o = {"n_months": len(keep)}
    for s in SERIES:
        o[s] = tab[s].mean() if len(keep) else np.nan
        lo, hi, lb, hb = interval(tab[s], s in ("M_win", "A_M"))
        o[s + "_lo95"], o[s + "_hi95"] = lo, hi
        if s in ("M_win", "A_M"):
            o[s + "_lob"], o[s + "_hib"] = lb, hb
    if evs is None:
        return o
    q = [x[h] for x in evs]
    o["n_events"] = len(q)
    if not q:
        return o
    for tag, a, b in YEARS:
        sel = [k for k, m in enumerate(keep) if a <= m <= b]
        for pre, s in (("yr", "M_win"), ("yrA", "A_M")):
            o[pre + tag] = tab[s][sel].mean() if sel else np.nan
    f = {k: np.array([y[k] for y in q]) for k in ("r", "sp", "U", "x", "xw", "pW", "pL", "pW_M", "pL_M")}
    r = f["r"]
    o["hit0"], o["hitU"], o["hitS"] = (r > 0).mean(), (r > f["U"]).mean(), (r > f["sp"]).mean()
    o["pooled_raw"], o["pooled_win"] = f["x"].mean(), f["xw"].mean()
    o["pooled_raw_ex5"] = np.sort(f["x"])[:-5].mean() if len(r) > 5 else np.nan
    o["pooled_raw_ex5_by_r"] = f["x"][np.argsort(r)[:-5]].mean() if len(r) > 5 else np.nan
    o["W_n"], o["L_n"] = int((r >= W_TH).sum()), int((r <= L_TH).sum())
    o["W_rate"], o["L_rate"] = (r >= W_TH).mean(), (r <= L_TH).mean()
    a, b = REF[h]
    o["Ws_rate"], o["Ls_rate"] = (r >= a).mean(), (r <= b).mean()
    o["Ws_baseM"], o["Ls_baseM"] = np.nanmean([y["pWs_M"] for y in q]), np.nanmean([y["pLs_M"] for y in q])
    o["W_baseM"], o["L_baseM"] = np.nanmean(f["pW_M"]), np.nanmean(f["pL_M"])
    o["W_baseU"], o["L_baseU"] = f["pW"].mean(), f["pL"].mean()
    uq = np.mean([y["uq"] for y in q], axis=0)
    for k, p in enumerate((5, 25, 50, 75, 95)):
        o["q%02d" % p], o["uq%02d" % p] = np.percentile(r, p), uq[k]
    o["n_jump"] = sum(y["jump"] for y in q)
    return o


def verdicts(c, dif, signal):
    """평균 칸 · 꼬리 칸 · 꼬리표 · 초안 조건 7개."""
    net = c["M_raw"] - COST
    yrs = [c["yr" + y[0]] - COST for y in YEARS]
    yrA = [c["yrA" + y[0]] for y in YEARS]
    dm = dif["M_win_lo95"] if signal else np.inf
    da = dif["A_M_lo95"] if signal else np.inf
    if c["M_win_hi95"] < 0:
        v = "해로움"
    elif c["M_win_lob"] - COST > 0 and net > 0 and all(y > 0 for y in yrs) and dm > 0:
        v = "통과"
    elif c["M_win_lo95"] - COST > 0 and net > 0:
        v = "기움"
    elif c["M_win_lo95"] - COST > 0:
        v = "원 수익과 어긋남"
    elif c["M_win_lo95"] > 0:
        v = "비용 전에만 양(+)"
    elif c["M_win_hi95"] - COST < 0:
        v = "비용 뒤 음(−)"
    else:
        v = "근거 없음"
    if c["A_M_hi95"] < 0:
        t = "거꾸로"
    elif c["W_M_lo95"] > 0 and c["L_M_lo95"] > 0:
        t = "복권형"
    elif c["A_M_lob"] > 0 and c["W_M_lo95"] > 0 and da > 0:
        t = "통과"
    elif c["A_M_lo95"] > 0 and c["W_M_lo95"] > 0:
        t = "기움"
    elif c["A_M_lo95"] > 0:
        t = "급락이 적음(우측 꼬리 아님)"
    elif c["W_M_lo95"] > 0:
        t = "급등만 늘고 비대칭은 구분 안 됨"
    else:
        t = "근거 없음"
    tags = []
    if v in ("통과", "기움", "원 수익과 어긋남", "비용 전에만 양(+)"):
        if c["MM_win_lo95"] <= 0:
            tags.append("규모 · 변동성 구성과 구분 안 됨")
        if signal and dm <= 0:
            tags.append("다른 8-K 와 구분 안 됨")
    ttags = []
    if signal and t in ("통과", "기움", "급락이 적음(우측 꼬리 아님)") and da <= 0:
        ttags.append("다른 8-K 와 구분 안 됨")
    cond = None
    if signal:
        cond = [v in ("통과", "기움"), t in ("통과", "기움"), c["MM_win_lo95"] > 0,
                dif["M_win"] > 0 and da > 0, c["W_D_lo95"] > 0, c["spx_raw"] - COST > 0,
                all(y > 0 for y in yrs) and all(y > 0 for y in yrA)]
    return v, t, tags, ttags, cond


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def compute(db, out):
    os.makedirs(out, exist_ok=True)
    D, S, C, V = load_prices(db, out)
    print("행렬", C.shape, D[0], D[-1], flush=True)
    R = price_multiple(db, D, S, C, V)
    F = C.copy()
    for i in range(1, len(D)):
        F[i] = np.where(np.isfinite(F[i]), F[i], F[i - 1])
    con = ro(db, "us_seed.db")
    first = dict(con.execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"))
    con.close()
    con = ro(db, "us_market.db")
    sx = sorted((d, c) for d, c in con.execute("SELECT date, close FROM market_daily WHERE series='SPX'")
                if c is not None and c > 0)
    con.close()
    sd = [d for d, _ in sx]
    spx = np.array([sx[k - 1][1] if (k := bisect.bisect_right(sd, d)) else np.nan for d in D])
    con = ro(db, "us_ohlcv.db")
    scored = set(con.execute("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0'"))
    con.close()
    # 첫 진입일 점검
    i0 = bisect.bisect_left(D, ENTRY0)
    g = i0 - 1
    nb, a20, _ = amt_vol(C, V, g)
    with np.errstate(all="ignore"):
        den = (C[g] / R[g] >= 5) & (a20 >= 1e6)
    share = np.isfinite(C[g - 20][den]).mean()
    print("첫 진입일 %s 판정일 %s 분모 %d 가격 있음 %.4f" % (D[i0], D[g], den.sum(), share), flush=True)
    if share < 0.90:
        raise SystemExit("90% 미만 — 멈춤")

    rows, tick = load_filings(db)
    evs = build_events(rows)
    col = {s: j for j, s in enumerate(S)}
    day_ev = defaultdict(list)
    funnel = {}
    for grp in GROUPS:
        n_in = n_t = 0
        for cik, a in evs[grp]:
            i = bisect.bisect_right(D, a.strftime("%Y%m%d"))
            if i >= len(D) or D[i] < ENTRY0:
                continue
            n_in += 1
            cols = [col[t] for t in tick.get(cik, ()) if t in col]
            if cols:
                n_t += 1
                day_ev[i].append((grp, cik, a.strftime("%Y%m%d"), cols))
        funnel[grp] = (len(evs[grp]), n_in, n_t)
    lastfile = np.zeros(C.shape, dtype=np.int32)
    for cik, a, _ in rows:
        ds = a.strftime("%Y%m%d")
        k = bisect.bisect_left(D, ds)
        if k < len(D):
            for t in tick.get(cik, ()):
                if t in col:
                    lastfile[k, col[t]] = max(lastfile[k, col[t]], int(ds))
    np.maximum.accumulate(lastfile, axis=0, out=lastfile)

    filed = filed_window(db, D, col, tick, C.shape)

    closed = {}
    for h in H:
        n = defaultdict(int)
        for i in range(i0, len(D) - h):
            n[D[i][:6]] += 1
        closed[h] = {m for m, k in n.items() if k >= 10}

    cellrows, verrows = [], []
    for kind in ("base", "filers", "filers2", "oldguard"):
        recs = run_variant(kind, D, S, C, V, F, R, first, spx, day_ev, lastfile, filed)
        print(kind, {g: sum(x["g"] == g for x in recs) for g in GROUPS}, funnel, flush=True)
        subs = [(kind, lambda x: True)]
        if kind == "base":
            subs += [("liq", lambda x: x["cell"] >= 15), ("scored", lambda x: (D[x["i"] - 1], x["sym"]) in scored)]
            for h in H:
                subs.append(("nojump%d" % h, lambda x, h=h: h in x and not x[h]["jump"]))
            with open(os.path.join(out, "r01_events.csv"), "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["group", "cik", "symbol", "accepted_et", "entry", "mult", "cell", "celld"]
                           + ["%s_%d" % (n, h) for h in H for n in ("r", "x", "xw", "xM", "xMw", "xDw", "xspx", "jump")])
                for x in sorted(recs, key=lambda x: (GROUPS.index(x["g"]), x["d"], x["sym"])):
                    row = [x["g"], x["cik"], x["sym"], x["a"], x["d"], repr(float(x["mult"])), x["cell"], x["celld"]]
                    for h in H:
                        y = x.get(h)
                        row += [""] * 8 if y is None else [repr(y[n]) for n in ("r", "x", "xw", "xM", "xMw", "xDw")] + \
                            [repr(y["r"] - y["sp"]), int(y["jump"])]
                    w.writerow(row)
        for sub, fn in subs:
            sel = [x for x in recs if fn(x)]
            for h in H:
                if sub.startswith("nojump") and sub != "nojump%d" % h:
                    continue
                nm = "nojump" if sub.startswith("nojump") else sub
                tb, su = {}, {}
                for grp in GROUPS:
                    keep, tab, ee = month_table([x for x in sel if x["g"] == grp], h, closed[h])
                    tb[grp] = (keep, tab)
                    su[grp] = summarize(keep, tab, ee, h)
                    cellrows += [(nm, grp, h, k, v) for k, v in su[grp].items()]
                for grp in GROUPS:
                    dif = None
                    if grp != "O":
                        ka, ta = tb[grp]
                        ko, to = tb["O"]
                        both = sorted(set(ka) & set(ko))
                        ia, io = [ka.index(m) for m in both], [ko.index(m) for m in both]
                        dif = summarize(both, {s: ta[s][ia] - to[s][io] for s in SERIES}, None, h)
                        cellrows += [(nm, grp + "-O", h, k, v) for k, v in dif.items()]
                    if su[grp]["n_events"] == 0:
                        continue
                    v, t, tg, ttg, cond = verdicts(su[grp], dif, grp != "O")
                    verrows.append((nm, grp, h, v, t, " / ".join(tg), " / ".join(ttg),
                                    "" if cond is None else "".join("1" if x else "0" for x in cond),
                                    "" if cond is None else int(all(cond))))
        del recs
    with open(os.path.join(out, "r01_cells.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["variant", "group", "h", "stat", "value"])
        for a, b, c, d, v in cellrows:
            w.writerow([a, b, c, d, repr(float(v))])
    with open(os.path.join(out, "r01_verdict.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["variant", "group", "h", "mean", "tail", "mean_tag", "tail_tag", "cond1to7", "draft"])
        w.writerows(verrows)
    with open(os.path.join(out, "r01_saved.txt"), "a", encoding="utf-8") as fh:
        for f in ("r01_events.csv", "r01_cells.csv", "r01_verdict.csv"):
            line = "%s  %s  %s" % (datetime.now().isoformat(timespec="seconds"), sha(os.path.join(out, f)), f)
            print(line)
            fh.write(line + "\n")


def compare(out):
    """저장해 둔 r01_* 와 out/ 의 본 측정을 대조한다(계산은 다시 하지 않는다)."""
    ref = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")

    def rd(p):
        with open(p, encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))
    saved = open(os.path.join(out, "r01_saved.txt"), encoding="utf-8").read().split("\n")
    for f in ("r01_events.csv", "r01_cells.csv", "r01_verdict.csv"):
        h = sha(os.path.join(out, f))
        print("내 결과", f, h, "저장 기록과 같음" if any(h in x for x in saved) else "저장 기록과 다름!")
    for f in ("events.csv", "cells.csv", "verdict.csv"):
        print("본 측정", f, sha(os.path.join(ref, f)))
    # 1. 사건
    key = lambda x, e: (x["group"], x["cik"], x["symbol"], x[e], x["entry"])
    mine = {key(x, "accepted_et"): x for x in rd(os.path.join(out, "r01_events.csv"))}
    ther = {key(x, "accepted"): x for x in rd(os.path.join(ref, "events.csv"))}
    for g in GROUPS:
        a, b = {k for k in mine if k[0] == g}, {k for k in ther if k[0] == g}
        b20 = {k for k in b if ther[k]["r20"] != ""}
        print("사건", g, "나", len(a), "본", len(b), "본(h20 닫힘)", len(b20), "나만", len(a - b20), "본만(h20)", len(b20 - a),
              sorted(a - b20)[:5], sorted(b20 - a)[:5])
        ex = sorted({k[4] for k in b - b20})
        if ex:
            print("   h20 이 안 닫힌 본 측정 사건의 진입일", ex[0], "~", ex[-1])
    print("본 측정 events.csv 는 유효숫자 5자리 반올림 → 상대차 5e-5 안이면 같은 값. xM 은 내 원 수익 판(xM) · 윈저화 판(xMw) 둘 다와 대조한다")
    for n, mn in (("fac", "mult"), ("r", "r"), ("x", "x"), ("xw", "xw"), ("xM", "xM"), ("xM", "xMw"), ("xspx", "xspx")):
        for h in ((0,) if n == "fac" else H):
            mx, cnt, bad, one, rel = 0.0, 0, 0, 0, 0.0
            for k in mine.keys() & ther.keys():
                u, v = (mine[k]["mult"], ther[k]["fac"]) if n == "fac" else (mine[k]["%s_%d" % (mn, h)], ther[k]["%s%d" % (n, h)])
                u, v = (float(u) if u else np.nan), (float(v) if v else np.nan)
                if math.isnan(u) or math.isnan(v):
                    one += math.isnan(u) != math.isnan(v)
                    continue
                df = abs(u - v)
                cnt, mx, rel = cnt + 1, max(mx, df), max(rel, df / max(abs(v), 1e-3))
                bad += df > 5.01e-5 * abs(v) + 1e-12
            print("사건값", n if n == mn else n + "<-" + mn, h or "", "수", cnt, "최대차 %.2e 상대 %.2e" % (mx, rel), "반올림 넘는 차이", bad, "한쪽만 있음", one)
    # 2. 칸
    vmap = {"8-K 내는 회사끼리": "filers", "거래대금 상위 40%": "liq", "그날 기록 유니버스": "scored", "옛 가드": "oldguard"}
    smap = {"q5": "q05", "uq5": "uq05", "pooled_ex5": "pooled_raw_ex5", "W_base": "W_baseU", "L_base": "L_baseU"}
    me = {(x["variant"], x["group"], x["h"], x["stat"]): float(x["value"]) for x in rd(os.path.join(out, "r01_cells.csv"))}
    agg, miss = {}, defaultdict(int)
    todo = []
    for x in rd(os.path.join(ref, "cells.csv")):
        todo.append((x, None))
        if "8-K 내는" in x["group"]:
            todo.append((x, "filers2"))
    for x, force in todo:
        g, var = x["group"], "base"
        if "[" in g:
            g, lab = g.rstrip("]").split("[")
            var = force or vmap[lab]
        st = smap.get(x["stat"], x["stat"])
        if g.endswith("-O") and st.endswith("_n_months"):
            st = "n_months"
        k = (var, g, x["h"], st)
        if k not in me:
            miss[(var, "차이" if g.endswith("-O") else "칸", x["stat"])] += 1
            continue
        u, v = me[k], float(x["value"]) if x["value"] not in ("", "None") else np.nan
        base = st
        for suf in ("_lo95", "_hi95", "_lob", "_hib"):
            base = base.replace(suf, "")
        kind = "개수" if st.startswith("n_") or st in ("W_n", "L_n") else "구간" if base != st else \
            "연도" if st.startswith("yr") else "점추정" if st in SERIES else "병기"
        a = agg.setdefault((var, "차이" if "-O" in g else "칸", kind), [0, 0.0, 0, 0, []])
        a[0] += 1
        if math.isnan(u) and math.isnan(v):
            a[2] += 1
        elif math.isnan(u) != math.isnan(v):
            a[3] += 1
            a[4].append((k, u, v))
        else:
            a[1] = max(a[1], abs(u - v))
            if abs(u - v) > 1e-6:
                a[4].append((k, u, v))
    for k, a in sorted(agg.items()):
        print("칸값", *k, "수", a[0], "최대차 %.2e" % a[1], "둘 다 없음", a[2], "한쪽만", a[3], "1e-6 초과/한쪽만", len(a[4]))
        for z in a[4][:12]:
            print("     ", z)
    print("내 결과에 없는 값", dict(miss))
    # 2-1. 가격 오류 점검 줄(로그에만 있다)
    jump = defaultdict(set)
    for k, x in mine.items():
        for h in H:
            if x["jump_%d" % h] == "1":
                jump[k[0], h].add((k[2], k[4]))
    on = False
    for ln in open(os.path.join(ref, "run_log.txt"), encoding="utf-8"):
        on = ln.startswith("[가격 오류 점검]") or (on and ln.strip() != "")
        m = re.match(r"(\w+) h(\d+): (\[.*?\]) → 빼면 M_raw (\S+) · M_win (\S+) \[(\S+), (\S+)\] · W_M (\S+) \[(\S+), (\S+)\] · A_M (\S+) \[(\S+), (\S+)\]", ln) if on else None
        if m:
            g, h = m[1], int(m[2])
            names = set(re.findall(r"\('([^']+)', '(\d+)'", m[3]))
            st = ["M_raw"] + [a + b for a in ("M_win", "W_M", "A_M") for b in ("", "_lo95", "_hi95")]
            dv = [abs(100 * me["nojump", g, str(h), s] - float(m[4 + i])) for i, s in enumerate(st)]
            print("가격 오류", g, h, "본", len(names), "나", len(jump[g, h]), "목록", "같음" if names == jump[g, h] else (names ^ jump[g, h]),
                  "뺀 값 최대차 %.4f%%p(로그는 소수 둘째 자리)" % max(dv))
    # 3. 판정
    norm = lambda s: s.replace("−", "-").strip()
    mv = {(x["group"], x["h"]): x for x in rd(os.path.join(out, "r01_verdict.csv")) if x["variant"] == "base"}
    for x in rd(os.path.join(ref, "verdict.csv")):
        m = mv[(x["group"], x["h"])]
        same = all(norm(m[c]) == norm(x[c]) for c in ("mean", "tail", "mean_tag", "tail_tag"))
        print("판정", x["group"], x["h"], m["mean"], "|", m["tail"], "| 조건", m["cond1to7"] or "-", "| 본:", x["mean"], "|", x["tail"],
              "| 초안", x["draft"], "->", "같음" if same and (m["draft"] == "1") == (x["draft"] == "True") else "다름")


if __name__ == "__main__":
    if "--compare" in sys.argv:
        compare(sys.argv[2])
    else:
        compute(sys.argv[1], sys.argv[2])
