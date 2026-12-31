# -*- coding: utf-8 -*-
"""r01_recompute.py — 실적 발표 회피 타이밍 측정(SPEC.md, 2026-12-31 고정)의 독립 재계산.
원본 코드(lib_px · lib_ev · m01 · m02)를 보지 않고 명세만으로 새로 짰다. DB 는 mode=ro, 저장소에는 쓰지 않는다.
환경: US_DATA=DB 폴더 · OUT=내 산출물 · 캐시 폴더(약 240MB, 저장소 밖으로 꼭 지정) · RES=비교할 cells.csv · events.csv · run_log.txt 폴더(없으면 비교 생략).
원본을 본 뒤 바꾼 것: 비교 함수 · 어림일 적중 집계의 속도 · 원본 방식 재현('원본식') · 순위 캐시와 boot 의 축 인자(기본값은 그대로)뿐이고, 셀 계산은 그대로다.
수익 단위는 비율(0.01 = 1%p). 표본 안 · 생존편향 미보정 · 종가 체결 가정."""
import os
import sqlite3
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
SRC, OUT = Path(os.environ["US_DATA"]), Path(os.environ["OUT"])
START, FIRST, SEED, B = "20230713", "20240801", 20261231, 10000
XS, KS, IDLE, CS = (3, 1), (1, 2, 3), ("현금", "유니버스", "동료"), (0.002, 0.005)


def ro(n):
    return sqlite3.connect(f"file:{(SRC / n).as_posix()}?mode=ro", uri=True)


def prices():
    f = OUT / "px_cache.npz"
    if not f.exists():
        c = ro("us_ohlcv.db")
        cnt = pd.Series(dict(c.execute("SELECT date,COUNT(*) FROM daily_ohlcv WHERE date>=? GROUP BY 1", (START,))))
        D = sorted(cnt.index[cnt >= 0.1 * cnt.max()])
        S = [r[0] for r in c.execute("SELECT DISTINCT symbol FROM daily_ohlcv WHERE date>=? ORDER BY 1", (START,))]
        di, sj = {d: i for i, d in enumerate(D)}, {s: j for j, s in enumerate(S)}
        M = {k: np.full((len(D), len(S)), np.nan) for k in "OCAV"}
        cur = c.execute("SELECT date,symbol,open,close,adj_close,volume FROM daily_ohlcv WHERE date>=? AND close>0 AND adj_close>0", (START,))
        while rows := cur.fetchmany(400000):
            t = pd.DataFrame(rows, columns=["d", "s", *"OCAV"])
            i = t.d.map(di)
            t, i = t[i.notna()], i.dropna().astype(int).to_numpy()
            j = t.s.map(sj).to_numpy()
            for k in "OCAV":
                M[k][i, j] = pd.to_numeric(t[k], errors="coerce")
        np.savez(f, D=np.array(D), S=np.array(S), **M)
    z = np.load(f)
    return [z[k] for k in ("D", "S", *"OCAV")]


def factor(D, S, V, has):
    """당시 가격 배수 = FINRA 평균거래량 ÷ 같은 결제 기간 야후 평균거래량(정본 §3-3)."""
    c = ro("us_ohlcv.db")
    si = pd.read_sql("SELECT settlement_date e,symbol k,avg_daily_vol a FROM short_interest WHERE avg_daily_vol>0", c)
    si = si[si.e.str.fullmatch(r"\d{8}")]
    si["j"] = si.k.map({s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(S)})
    si = si.dropna(subset=["j"])
    F, cur, ends = np.ones(V.shape), np.ones(len(S)), sorted(si.e.unique())
    for p, e in reversed(list(zip(["0"] + ends[:-1], ends))):
        ix = np.flatnonzero((D > p) & (D <= e))
        if not len(ix):
            continue
        a, q, n = np.full(len(S), np.nan), si[si.e == e], has[ix].sum(0)
        a[q.j.astype(int)] = q.a
        with np.errstate(all="ignore"):
            r = np.where(n >= 5, a / (np.nansum(V[ix], 0) / n), np.nan)
        r = np.where((r >= 0.8) & (r <= 1.25), 1.0, r)
        cur = np.where(np.isfinite(r), r, cur)
        F[ix] = cur
    return F


def ranks(D, S, C, A, V, has):
    """us_mus_v0 점수 순위 행렬(0 = 점수 없음)."""
    P, AMT = C / factor(D, S, V, has), C * V
    R = np.full(A.shape, np.nan)
    R[1:] = A[1:] / A[:-1] - 1
    s = ro("us_seed.db")
    lst = {k.replace(".", "-").replace("$", "-P"): d for k, d in s.execute("SELECT symbol,MIN(date) FROM listing_daily GROUP BY 1")}
    born = np.array([lst.get(x, "0") for x in S])
    born[born <= "20260712"] = "0"
    RK, i0 = np.zeros(A.shape, np.int32), int(np.searchsorted(D, FIRST))
    import warnings
    warnings.simplefilter("ignore")
    for i in range(i0, len(D)):
        w, w63 = R[i - 20:i + 1], R[i - 62:i + 1]
        n, amt = np.isfinite(w).sum(0), np.nanmean(AMT[i - 19:i + 1], 0)
        base = (P[i] >= 5) & (amt >= 1e6) & (D[i] >= born)
        if i == i0:
            print(f"첫 순위일 {D[i]} · 252세션 전 보유율 {has[i - 252][base].mean():.3f} (n={base.sum():,})")
            assert has[i - 252][base].mean() >= 0.9
        ok = np.flatnonzero(base & (np.nanstd(w, 0, ddof=1) >= 0.003) & ((w == 0).sum(0) / n <= 0.5))
        f = pd.DataFrame({"m": A[i - 21, ok] / A[i - 252, ok] - 1,
                          "u": (w63[:, ok] > 0).sum(0) / np.isfinite(w63[:, ok]).sum(0), "z": np.log10(amt[ok])})
        r = f.rank(pct=True)
        sc = (r.m + r.u.fillna(.5) + r.z.fillna(.5)).dropna().sort_values(ascending=False, kind="stable")
        RK[i, ok[sc.index]] = np.arange(1, len(sc) + 1)
    return RK


def events(D, S, RK, has, O):
    """2.02 문서 → 정기 · 예비 · 짝없음, 종목 · 순위 붙이기."""
    c = ro("us_fundamentals.db")
    e = pd.read_sql("SELECT cik,accn,form,accepted,items,report_date FROM earnings_events WHERE form IN ('8-K','10-Q','10-K')", c)
    t = pd.to_datetime(e.accepted, utc=True, format="ISO8601").dt.tz_convert("America/New_York")
    e["t"], e["day"] = t, t.dt.tz_localize(None).dt.normalize()
    q = e[e.form != "8-K"].sort_values(["t", "accn"])
    filers = set(q.cik[q.day >= "2024-06-01"])
    q = q.drop_duplicates(["cik", "report_date"])
    k = e[(e.form == "8-K") & e["items"].fillna("").str.split(",").map(lambda v: "2.02" in [x.strip() for x in v])].sort_values(["t", "accn"]).reset_index(drop=True)
    qd = {a: (g.day.to_numpy(), pd.to_datetime(g.report_date).to_numpy(), g.accn.to_numpy()) for a, g in q.groupby("cik")}
    doc, gap, qe = [], [], []
    for cik, d in zip(k.cik, k.day.to_numpy()):
        a = qd.get(cik)
        i = np.flatnonzero((a[0] >= d - np.timedelta64(3, "D")) & (a[0] <= d + np.timedelta64(45, "D"))) if a else []
        ok = len(i) > 0 and a[1][i[0]] < d
        doc.append(a[2][i[0]] if ok else ""), gap.append(abs((a[0][i[0]] - d).astype("timedelta64[D]").astype(int)) if ok else -1)
        qe.append(a[1][i[0]] if ok else np.datetime64("NaT"))
    k["doc"], k["gap"], k["qe"] = doc, gap, qe
    k["kind"] = np.where(k.doc == "", "짝없음", "예비")
    m = k[k.doc != ""].sort_values(["gap", "t", "accn"], ascending=[True, False, False]).drop_duplicates(["cik", "doc"])
    k.loc[m.index, "kind"] = "정기"
    ds = k.day.dt.strftime("%Y%m%d").to_numpy()
    k["i0"] = np.searchsorted(D, ds)
    k["trade"] = np.isin(ds, D)
    k["R"] = k.i0 + ((k.t.dt.hour >= 16) & k.trade).astype(int)
    ct = pd.read_sql("SELECT DISTINCT cik,ticker FROM cik_ticker", c)
    ct = ct[~ct.ticker.duplicated(keep=False)]
    sj = {s: j for j, s in enumerate(S)}
    ct["j"] = ct.ticker.map(sj)
    ct = ct.dropna(subset=["j"]).astype({"j": int})
    by = ct.groupby("cik").j.apply(np.array).to_dict()
    # 동료 자격: 회사가 하나 · 10-Q/10-K 제출사 · D0 앞뒤 7세션 안에 2.02 없음
    is_filer = np.zeros(len(S), bool)
    is_filer[ct.j[ct.cik.isin(filers)]] = True
    near = np.zeros((len(D), len(S)), bool)
    for cik, i in zip(k.cik, k.i0):
        if cik in by and START <= D[min(i, len(D) - 1)] and i < len(D) + 7:
            near[max(i - 7, 0):i + 8, by[cik]] = True
    rows = []
    for r in k[(k.i0 < len(D) - 20) & (k.i0 > 4)].itertuples():
        i, js = r.i0, by.get(r.cik)
        if js is None or not (RK[i - 4, js] > 0).any():
            continue
        js = js[RK[i - 4, js] > 0]
        j = js[np.argmin(RK[i - 4, js])]
        if RK[i - 4, j] <= 200:
            rows.append((r.cik, r.accn, S[j], j, i, r.R, RK[i - 4, j], r.kind, r.qe, r.t, D[i]))
    ev = pd.DataFrame(rows, columns=["cik", "accn", "sym", "j", "i0", "R", "rank", "kind", "qe", "t", "D0"])
    ev = ev.assign(o=(ev.kind != "정기")).sort_values(["i0", "cik", "o", "t"]).drop_duplicates(["cik", "i0"])
    good = has[ev.i0 - 3, ev.j] & has[ev.i0 - 1, ev.j] & has[ev.R, ev.j] & (O[ev.R, ev.j] > 0)
    print(f"상위 200 문서 {len(ev)} {ev.kind.value_counts().to_dict()} · 봉 부족 제외 {int((~good).sum())}")
    ev = ev[good].drop(columns="o").reset_index(drop=True)
    return ev, k, by, near, is_filer


STARTS = {}


def boot(i, v, alphas=(0.05, 0.05 / 12), axis=None):
    """세션 축 원형 블록 재표본, 21 · 63 가운데 바깥쪽 구간. axis = (첫 자리, 끝 자리), 없으면 그 표본의 첫 D0 ~ 끝 D0."""
    i, v = np.asarray(i), np.asarray(v, float)
    a0, a1 = axis or (i.min(), i.max())
    n = a1 - a0 + 1
    s, c = (np.bincount(i - a0, w, n) for w in (v, np.ones(len(v))))
    cs, cc = (np.concatenate([[0], np.cumsum(np.tile(x, 2))]) for x in (s, c))
    q = np.array([p for a in alphas for p in (50 * a, 100 - 50 * a)])
    r = []
    for b in (21, 63):
        m = -(-n // b)
        if (n, b) not in STARTS:           # 블록마다 같은 씨앗으로 새로 뽑으므로 축 길이가 같으면 같은 시작점
            STARTS[n, b] = np.random.default_rng(SEED).integers(0, n, (B, m))
        st = STARTS[n, b]
        en = st + np.r_[np.full(m - 1, b), n - b * (m - 1)]
        r.append(np.percentile((cs[en] - cs[st]).sum(1) / (cc[en] - cc[st]).sum(1), q))
    lo, hi = np.minimum(*r), np.maximum(*r)
    return [lo[0], hi[1], lo[2], hi[3]]


def main():
    D, S, O, C, A, V = prices()
    has = np.isfinite(A)
    print(f"거래일 {len(D)} ({D[0]}~{D[-1]}) · 종목 {len(S):,}")
    f = OUT / "rank_cache.npy"
    if not f.exists():
        np.save(f, ranks(D, S, C, A, V, has))
    RK = np.load(f)
    AF, OA = pd.DataFrame(A).ffill().to_numpy(), O * A / C
    ev, k, by, near, filer = events(D, S, RK, has, O)
    ev = ev[ev.kind == "정기"].reset_index(drop=True)
    print(f"정기: 상위 50 {int((ev['rank'] <= 50).sum())} · 상위 200 {len(ev)} · {ev.D0.min()}~{ev.D0.max()}")

    def base(i, rank, a, b, drop=False):
        """(유니버스 1 · 99% 절단 평균, 동료 평균): 순위는 i-4, 구간 a→b. drop = 판 날 봉이 없는 종목을 유니버스에서 뺌(원본식)."""
        u = np.flatnonzero((RK[i - 4] > 0) & (has[a] | (not drop)))
        r = AF[b, u] / AF[a, u] - 1
        p = (RK[i - 4] > 0) & filer & ~near[i]
        g = p & (RK[i - 4] <= (50 if rank <= 50 else 200))
        g = g if g.sum() >= 5 else p & (RK[i - 4] <= 200)
        return np.clip(r, *np.nanpercentile(r, [1, 99])).mean(), (AF[b, g] / AF[a, g] - 1).mean()

    i, j, R, n = ev.i0.to_numpy(), ev.j.to_numpy(), ev.R.to_numpy(), len(ev)
    rk, yr = ev["rank"].to_numpy(), ev.D0.str[:4].to_numpy()
    ret = lambda a, b: AF[b, j] / AF[a, j] - 1
    bs = lambda a, b, drop=False: np.array([base(i[e], rk[e], a[e], b[e], drop) for e in range(n)]).T
    prev = AF[R - 1, j]
    flag, W, Z = {}, {}, {}
    for kk in range(1, 5):
        hold = np.array([(AF[R[e]:i[e] + kk + 1, j[e]] > prev[e]).all() for e in range(n)])
        flag["F", kk] = hold & (OA[R, j] > prev)
        flag["G", kk] = (OA[R, j] / prev - 1 >= 0.03) & np.array([(AF[R[e]:i[e] + kk + 1, j[e]] >= OA[R[e], j[e]]).all() for e in range(n)])
    for x in XS:
        Z[x] = (ret(i - x, i + 20), np.zeros(n), *bs(i - x, i + 20))
        for kk in range(1, 5):
            W[x, kk] = (ret(i - x, i + kk), np.zeros(n), *bs(i - x, i + kk))
    val = {}
    for x in XS:
        for kk in KS:
            for h, idle in enumerate(IDLE):
                w, z = W[x, kk][1 + h] - W[x, kk][0], Z[x][1 + h] - Z[x][0]
                val["N", x, kk, idle] = w
                for g in "FG":
                    val[g, x, kk, idle] = np.where(flag[g, kk], w, z)
                val["F늦춤", x, kk, idle] = np.where(flag["F", kk], W[x, kk + 1][1 + h] - W[x, kk + 1][0], z)
    band = {"50": rk <= 50, "200": rk <= 200, "51-200": rk > 50}
    rows = []
    for (g, x, kk, idle), v in val.items():
        for b, m in band.items():
            y = v[m] - CS[0]
            ci = boot(i[m], y)
            t = np.clip(y, *np.percentile(y, [1, 99])).mean()
            rows.append((b, g, x, kk, idle, m.sum(), v[m].mean(), y.mean(), v[m].mean() - CS[1], *ci, t,
                         *[y[yr[m] == c].mean() for c in ("2024", "2025", "2026")], flag[g, kk][m].mean() if g in "FG" else np.nan))
    T = pd.DataFrame(rows, columns="band rule x k idle n gross net net05 lo hi lo_adj hi_adj trim y2024 y2025 y2026 back".split())
    T.to_csv(OUT / "my_cells.csv", index=False, encoding="utf-8", lineterminator="\n")
    pd.set_option("display.width", 250, "display.max_rows", 500, "display.max_columns", 50)
    pc = T.copy()
    pc[T.columns[6:-1]] *= 100
    print(pc[(pc.band != "51-200") & pc.rule.isin(["N", "F"])].round(2).to_string(index=False))

    verdict = {}
    for g in "NF":
        t = T[T.rule == g].set_index(["band", "idle", "x", "k"]).sort_index()
        cand, rel = False, t[t.index.get_level_values("idle") != "현금"]
        for x in XS:
            for kk in KS:
                a = t.loc[("50", "현금", x, kk)]
                cand |= bool(a.lo_adj > 0 and a.net05 > 0 and a.trim > 0 and min(a.y2024, a.y2025, a.y2026) > 0
                             and t.loc[("200", "현금", x, kk)].net > 0 and all(t.loc[("50", h, x, kk)].lo > 0 for h in IDLE[1:]))
        r5, r2 = rel.loc[["50"]], rel.loc[["200"]]
        lean = bool((r5.lo > 0).any() or (r2.lo > 0).any())
        c = [not lean, bool((r5.net <= 0).all()), bool((r5.hi < .01).all()), bool((r2.hi < .005).all())]
        verdict[g] = "채택 후보" if cand else "닫음" if all(c) else "보류 ㉠ 기움" if lean else "보류 ㉡"
        print(f"판정 {g}: {verdict[g]} · 닫음 조건 ①~④ {c} · 현금판만 95% 하한 > 0 칸 {int((t.loc['50'].loc['현금'].lo > 0).sum())}(50) {int((t.loc['200'].loc['현금'].lo > 0).sum())}(200)")
    print("전체:", "채택 후보" if "채택 후보" in verdict.values() else "닫음" if set(verdict.values()) == {"닫음"} else "보류")

    f = lambda i, v: "{:+.2f} [{:+.2f}, {:+.2f}]".format(100 * np.mean(v), *(100 * np.array(boot(i, v)[:2])))
    print("\n§4-1 보유 쪽 w 의 분포 · §4-2 발표 몫 w − p(비용 없음)")
    for b in ("50", "200"):
        m = band[b]
        for x in XS:
            for kk in KS:
                w, _, _, p = (q[m] for q in W[x, kk])
                print(f"  상위 {b} −{x}→+{kk}: 평균 {w.mean()*100:+.2f} 중앙 {np.median(w)*100:+.2f} 표준편차 {w.std(ddof=1)*100:.1f} | ≤−20% {np.mean(w<=-.2):.3f} ≤−10% {np.mean(w<=-.1):.3f} ≥10% {np.mean(w>=.1):.3f} ≥20% {np.mean(w>=.2):.3f} | w−p {f(i[m], w-p)}")
    print("§4-3 D0+k → D0+20 수익: 되산 종목 / 되사지 않은 종목 (원 · 유니버스 대비 · 동료 대비)")
    for kk in KS:
        r, (u, p) = ret(i + kk, i + 20), bs(i + kk, i + 20)
        for b in ("50", "200"):
            for nm, m in (("되삼", band[b] & flag["F", kk]), ("안 되삼", band[b] & ~flag["F", kk])):
                print(f"  상위 {b} k={kk} {nm} n={m.sum()}: " + " · ".join(f(i[m], v[m]) for v in (r, r - u, r - p)))
    print("§4-4 F 하루 늦춘 체결(순, 0.2) / 차이(늦춤 − 원래)")
    for b in ("50", "200"):
        m = band[b]
        for x in XS:
            print(f"  상위 {b} −{x}: " + " | ".join(f"k={kk} " + " ".join(f"{h} {100*(val['F늦춤',x,kk,h][m].mean()-CS[0]):+.2f}({100*(val['F늦춤',x,kk,h]-val['F',x,kk,h])[m].mean():+.2f})" for h in IDLE) for kk in KS))
    # §4-7 어림일
    g = k[k.kind == "정기"]
    es = (g.day + pd.Timedelta(days=364)).dt.strftime("%Y%m%d")
    est = pd.DataFrame({"cik": g.cik, "ii": np.searchsorted(D, es), "qe": g.qe})[(es >= D[0]).to_numpy()]
    act = {c: (h.qe.to_numpy(), h.i0.to_numpy(), h.R.to_numpy()) for c, h in g.groupby("cik")}
    hit, L = [], []
    for c, ii, q in est[(est.ii > 4) & (est.ii < len(D) - 20)].drop_duplicates(["cik", "ii"]).itertuples(index=False):
        js = by.get(c)
        js = js[RK[ii - 4, js] > 0] if js is not None else []
        if not len(js):
            continue
        jj = js[np.argmin(RK[ii - 4, js])]
        rr = RK[ii - 4, jj]
        if rr <= 200 and has[ii - 3, jj]:
            u, p = base(ii, rr, ii - 3, ii + 3)
            L.append((ii, rr, AF[ii + 3, jj] / AF[ii - 3, jj] - 1, u, p))
            L[-1] += (bool(((act[c][2] > ii - 3) & (act[c][2] <= ii + 3)).any()),)
            m = abs((act[c][0] - np.datetime64(q)) / np.timedelta64(1, "D") - 365) < 20
            if rr <= 50 and m.any():
                hit.append(act[c][1][m][0] - ii)
    L = pd.DataFrame(L, columns=["i", "r", "w", "u", "p", "in"])
    print("§4-7 어림일 −3 → +3 회피(순, 0.2)")
    for b in (50, 200):
        q = L[L.r <= b]
        print(f"  상위 {b} n={len(q)} · 실제 반응이 안에 든 비율 {q['in'].mean():.1%}: 현금 {f(q.i, -q.w-CS[0])} · 유니버스 {f(q.i, q.u-q.w-CS[0])} · 동료 {f(q.i, q.p-q.w-CS[0])}")
    hit = np.array(hit)
    print(f"  상위 50 어림일 − 실제 D0: 같은 세션 {np.mean(hit == 0):.2f} · ±3세션 안 {np.mean(abs(hit) <= 3):.2f} (n={len(hit)})")

    print("\n강건성 (a) 상위 50 순 0.2%p 점추정 N · F 36칸:")
    q = T[(T.band == "50") & T.rule.isin(["N", "F"])]
    print(f"  음수 {int((q.net < 0).sum())}/{len(q)} · 범위 {q.net.min()*100:+.2f} ~ {q.net.max()*100:+.2f}; 음수 아닌 칸:", q.loc[q.net >= 0, ["rule", "x", "k", "idle", "net"]].round(4).values.tolist())
    m = band["50"]
    qt = pd.PeriodIndex(pd.to_datetime(ev.D0[m]), freq="Q").astype(str).to_numpy()
    for h in ("동료", "현금"):
        y = val["N", 1, 1, h][m] - CS[0]
        lo = {c: 100 * y[qt != c].mean() for c in sorted(set(qt))}
        print(f"  (b) −1→+1 N {h}: 전체 {y.mean()*100:+.3f} · 한 분기씩 뺀 범위 {min(lo.values()):+.3f}({min(lo, key=lo.get)} 뺌) ~ {max(lo.values()):+.3f}({max(lo, key=lo.get)} 뺌) · 분기별 " + " ".join(f"{c} {100*y[qt==c].mean():+.2f}(n={sum(qt==c)})" for c in lo))
        o, sy = np.argsort(y), (ev.sym + " " + ev.D0)[m].to_numpy()
        one = (y.sum() - y) / (len(y) - 1) * 100
        print(f"  (c) {h}: 한 건씩 뺀 범위 {one.min():+.3f} ~ {one.max():+.3f} · 양(+) 상위 5건 뺌 {y[o[:-5]].mean()*100:+.3f} · 음(−) 상위 5건 뺌 {y[o[5:]].mean()*100:+.3f} · 양쪽 5건씩 뺌 {y[o[5:-5]].mean()*100:+.3f}")
        print("      음(−) 5:", [f"{sy[a]} {y[a]*100:+.0f}" for a in o[:5]], "양(+) 5:", [f"{sy[a]} {y[a]*100:+.0f}" for a in o[:-6:-1]])
    E = ev.assign(R=D[R])
    for x in XS:
        E[f"z{x}"], _, E[f"uz{x}"], E[f"pz{x}"] = Z[x]
        for kk in KS:
            E[f"w{x}{kk}"], _, E[f"u{x}{kk}"], E[f"p{x}{kk}"] = W[x, kk]
    for (g, kk), v in flag.items():
        E[f"{g}{kk}"] = v
    E.to_csv(OUT / "my_events.csv", index=False, encoding="utf-8", lineterminator="\n")
    if not os.environ.get("RES"):
        return
    # ── 원본 산출물과 비교 ──
    res, ax = Path(os.environ["RES"]), (i.min(), i.max())
    key = ["band", "x", "k", "rule", "idle"]
    o = pd.read_csv(res / "cells.csv", dtype={"top": str}).rename(columns={"top": "band", "exit": "x"})
    q = o.merge(T, on=key, how="outer", suffixes=("_o", ""), indicator=True)
    print(f"\n[비교] cells.csv {len(o)}칸 · 내 표 {int((T.rule != 'F늦춤').sum())}칸 · 짝 맞은 칸 {int((q._merge == 'both').sum())}")
    q = q[q._merge == "both"]
    pair = {"n": q.n_o - q.n, "재진입": (q.reenter - q.back)[q.rule != "N"], "gross": q.gross_o - q.gross, "win_mean": q.win_mean - CS[0] - q.trim}
    pair |= {a: q[a] - CS[0] - q[b] for a, b in (("lo95", "lo"), ("hi95", "hi"))}
    pair |= {a: q[a + "_o"] - CS[0] - q[a] for a in ("lo_adj", "hi_adj", "y2024", "y2025", "y2026")}
    for a, d in pair.items():
        print(f"  {a}: 최대 |차이| {d.abs().max():.2e} · 1e-6 넘는 칸 {int((d.abs() > 1e-6).sum())}/{len(d)}")
    print("  1e-6 넘는 칸의 노는 돈 종류:", q.idle[(pd.DataFrame(pair).abs() > 1e-6).any(axis=1)].value_counts().to_dict())
    zu = {x: bs(i - x, i + 20, True)[0] for x in XS}
    alt, W2, dif, nu = {}, {}, [], 0
    for x in XS:
        nu += sum(int((~has[a, RK[d - 4] > 0]).sum() > 0) for a, d in zip(i - x, i))
        for kk in KS:
            W2[x, kk] = bs(i - x, i + kk, True)[0]
            for g in "NFG":
                a = W2[x, kk] - W[x, kk][0]
                alt[g, x, kk] = a if g == "N" else np.where(flag[g, kk], a, zu[x] - Z[x][0])
    for t in q[q.idle == "유니버스"].itertuples():
        y = alt[t.rule, t.x, t.k][band[t.band]]
        dif += [abs(y.mean() - t.gross_o), *np.abs(np.array(boot(i[band[t.band]], y)) - [t.lo95, t.hi95, t.lo_adj_o, t.hi_adj_o])]
    print(f"  원본식(판 날 봉이 없는 종목을 유니버스에서 뺌, 해당 사건-판날 {nu}/{2 * n})으로 다시 재면 유니버스판 54칸의 평균 · 구간 최대 |차이| {max(dif):.2e}")
    v = pd.read_csv(res / "events.csv", dtype={"D0": str, "R": str})
    m = v.merge(E, on=["sym", "cik", "D0"], how="outer", suffixes=("_o", ""), indicator="_m")
    print(f"[비교] events.csv {len(v)}행 · 내 {len(E)}행 · {m._m.value_counts().to_dict()}")
    m = m[m._m == "both"]
    print("  R · 순위 · 플래그가 다른 행:", {c: int((m[c + "_o"] != m[c]).sum()) for c in ["R", "rank"] + [g + str(kk) for g in "FG" for kk in KS + (4,)]})
    num = [c for c in v.columns if c[0] in "wupz" and c[-1].isdigit()]
    d = pd.DataFrame({c: (m[c + "_o"] - m[c]).abs() for c in num}).max()
    print("  수익 열 최대 |차이|(원본은 유효숫자 6자리로 저장):", {k: f"{d[[c for c in num if c.rstrip('0123456789') in v]].max():.1e}" for k, v in {"w · z": ("w", "z"), "p · pz": ("p", "pz"), "u · uz": ("u", "uz")}.items()})
    log = (res / "run_log.txt").read_text(encoding="utf-8")
    ff = lambda t, y, axis=ax, c=0.0: "{:+.2f} [{:+.2f}, {:+.2f}]".format(100 * (y.mean() - c), *(100 * (np.array(boot(t, y, axis=axis)[:2]) - c)))
    sec = {n: log.split(f"[{n}]")[1].split(f"[{n + 1}]")[0] for n in range(3, 9)}
    bad, tot = [], 0

    def chk(n, name, text):
        nonlocal tot
        tot += 1
        if text not in sec[n]:
            bad.append(f"[{n}] {name}: 내 값 {text}")
    for b in ("50", "200"):
        s = band[b]
        for x, kk in ((3, 1), (1, 1), (1, 3)):
            w, _, _, p = (y[s] for y in W[x, kk])
            chk(3, "분포", f"상위 {b} D-{x}→D+{kk}: 평균 {w.mean()*100:+.2f} · 중앙 {np.median(w)*100:+.2f} · 표준편차 {w.std(ddof=1)*100:.1f} · ≤−20% {np.mean(w<=-.2):.1%} · ≤−10% {np.mean(w<=-.1):.1%} · ≥+10% {np.mean(w>=.1):.1%} · ≥+20% {np.mean(w>=.2):.1%}")
            chk(4, "발표 몫", f"상위 {b} D-{x}→D+{kk}: 동료 {p.mean()*100:+.2f} · 차이 {ff(i[s], w - p)}")
        for kk in KS:                       # 원본식 = 비교 기준을 (1+u(D−1→D+20))/(1+u(D−1→D+k))−1 로 나눠 만들고, 축은 전체 표본의 첫 D0 ~ 끝 D0
            t = [(1 + a) / (1 + c) - 1 for a, c in ((Z[1][0], W[1, kk][0]), (zu[1], W2[1, kk]), (Z[1][3], W[1, kk][3]))]
            for nm, m2 in (("되삼", s & flag["F", kk]), ("안 되삼", s & ~flag["F", kk])):
                y = [ff(i[m2], z[m2]) for z in (t[0], t[0] - t[1], t[0] - t[2])]
                chk(5, "필터의 몫(원본식)", f"상위 {b} k={kk} {nm} n={m2.sum()}: 수익 {y[0]} · 유니버스 대비 {y[1]} · 동료 대비 {y[2]}")
        for x in XS:
            chk(6, "하루 늦춤", f"상위 {b} D-{x}: " + " · ".join(f"k={kk} {ff(i[s], val['F늦춤', x, kk, '현금'][s], ax, CS[0])}" for kk in KS))
        q = L[L.r <= int(b)]
        chk(8, "어림일", f"상위 {b}: n={len(q)} · 실제 반응이 안에 든 비율 {q['in'].mean():.1%} · 회피 − 보유(0.2 뺀 뒤) " + ff(q.i, -q.w.to_numpy(), (min(ax[0], q.i.min()), max(ax[1], q.i.max())), CS[0]))
    print(f"[비교] run_log.txt §4 항목 {tot}줄 가운데 글자까지 같은 줄 {tot - len(bad)}", *bad, sep="\n  ")


main()
