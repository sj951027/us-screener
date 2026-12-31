# -*- coding: utf-8 -*-
"""r01_recompute.py — SPEC.md 만 보고 처음부터 다시 짠 독립 재계산(이 폴더의 lib_* · m0* 를 불러 쓰지 않는다).
규칙군 · 사건일 · 64칸(진입 2 × 보유 4 × 군 2 × 지정군/규칙군 × 상승/하락)의 n · 달 · x · d · c 와 넓히기 전 95% 구간을 다시 재고 out/ 의 CSV 와 맞춰 본다.
환경변수: US_DATA = 정본 DB 폴더(조회 전용으로 연다), PX_CACHE = 중간 행렬 폴더(repo 밖). 결과 = out/compare_r01.txt"""
import os
import re
import sqlite3
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
OUT = Path(__file__).resolve().parent / "out"
CACHE = Path(os.environ["PX_CACHE"])
START, LAST = "20240801", "20261230"
REPS, SEED = 20000, 7310
PAIR = {"A": ("NVDA TSM ASML", "AMAT KLAC LRCX MU STX WDC VRT", ["Semiconductor Equipment & Materials", "Computer Hardware"]),
        "B": ("MSFT META GOOGL AMZN", "GEV ETN PWR GLW", ["Specialty Industrial Machinery", "Electrical Equipment & Parts",
                                                          "Engineering & Construction", "Utilities - Independent Power Producers"])}


def db(name):
    return sqlite3.connect(f"file:{(Path(os.environ['US_DATA']) / name).as_posix()}?mode=ro", uri=True)


def bad_name(n):
    """수집기 v40 의 이름 필터: 워런트 · 묶음 유닛 · 우선 지분 유닛 · 라이츠."""
    n = (n or "").upper()
    has = lambda p: re.search(p, n) is not None
    if has(r"\bWARRANTS?\b") or has(r"\bRIGHTS\b") or (has(r"\bRIGHT\b") and not has(r"\bRIGHT TO (RECEIVE|PURCHASE|ACQUIRE)\b")):
        return True
    if not has(r"\bUNITS?\b"):
        return False
    equity = has(r"\b(COMMON|LIMITED PARTNER(SHIP)?|DEPOSITARY|CLASS [A-Z])\b[^,]*\bUNITS?\b") or has(r"\bUNITS? (REPRESENTING|OF BENEFICIAL INTEREST)\b") \
        or has(r"\bDEPOSITARY SHARES?\b.*\bUNITS?\b") or has(r"\bL\.?P\.?\s+UNITS?\b") or has(r"\bTRUST UNITS?\b") or has(r"\bBENEFICIAL UNIT\b")
    return has(r"\bUNITS?\b.*\b(CONSISTING|WARRANTS?|RIGHTS?)\b") or has(r"\b(PREFERRED|PREFERENCE)\b") or not equity


def load_raw():
    """DB → 날×종목 행렬(open high low close adj volume). 봉 = close>0 · adj_close>0."""
    f = CACHE / "r01_raw.npz"
    if f.exists():
        z = np.load(f)
        return z["D"], z["S"], z["X"]
    c = db("us_ohlcv.db")
    parts = [p.assign(symbol=p.symbol.astype("category"), date=p.date.astype(int).astype(np.int32)) for p in pd.read_sql_query(
        "SELECT symbol, date, open, high, low, close, adj_close, volume FROM daily_ohlcv NOT INDEXED WHERE date BETWEEN '20230713' AND ?", c, params=(LAST,), chunksize=400000)]
    c.close()
    cnt = pd.concat([p.groupby("date").size() for p in parts]).groupby(level=0).sum()
    D = cnt.index[cnt >= 0.1 * cnt.max()].to_numpy()
    S = np.array(sorted({s for p in parts for s in p.symbol.cat.categories}))
    X = np.full((6, len(D), len(S)), np.nan)
    for p in parts:
        p = p[(p.close > 0) & (p.adj_close > 0) & p.date.isin(D)]
        i, j = np.searchsorted(D, p.date), np.searchsorted(S, p.symbol.astype(str).to_numpy(dtype=S.dtype))
        for k, n in enumerate(("open", "high", "low", "close", "adj_close", "volume")):
            X[k, i, j] = p[n].fillna(0).to_numpy(float) if n == "volume" else pd.to_numeric(p[n]).to_numpy(float)
    D = D.astype(str)
    np.savez(f, D=D, S=S, X=X)
    return D, S, X


def build():
    """→ D, S, 수정 종가 A · 수정 시가 O · 가드 G · 거래대금 AMT · 가짜 단차 FK · 분할 보정 수."""
    f = CACHE / "r01_mat.npz"
    if f.exists():
        z = np.load(f)
        return [z[k] for k in ("D", "S", "A", "O", "G", "AMT", "FK")]
    D, S, X = load_raw()
    op, hi, lo, C, A, V = X
    pos = {s: j for j, s in enumerate(S)}
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = np.where((op > 0) & (V > 0) & ~(op > hi * 1.01) & ~(op < lo * 0.99), op / C, np.nan)     # 분할 보정은 비율에 영향이 없다
    c = db("us_ohlcv.db")

    def rescale(j, i, q):
        C[:i, j] /= q
        A[:i, j] /= q
        V[:i, j] *= q
    nfix = 0
    for s, d, q in c.execute("SELECT symbol, date, ratio FROM split_events WHERE status='unadjusted' AND ratio>0 ORDER BY symbol, date").fetchall():
        i = np.searchsorted(D, d)
        if s in pos and 0 < i < len(D):
            b, a = pd.Series(C[:i, pos[s]]).dropna(), pd.Series(C[i:, pos[s]]).dropna()
            if len(b) and len(a) and 0.75 <= a.iloc[0] / b.iloc[-1] * q <= 1.33:
                rescale(pos[s], i, q)
                nfix += 1
    rescale(pos["CDLR"], np.searchsorted(D, "20261105"), 4.0)
    rescale(pos["IGR"], np.searchsorted(D, "20260102"), 1 / 3)
    for m in (C, A, V, ratio):
        m[np.searchsorted(D, "20250110"), pos["SCE-PN"]] = np.nan
    # 당시 가격 배수: 결제 기간마다 FINRA 평균거래량 ÷ 야후 평균거래량(봉 5개 이상), 0.8~1.25 는 1, 못 재면 뒤 기간 값
    si = pd.read_sql_query("SELECT settlement_date e, symbol k, avg_daily_vol a FROM short_interest WHERE avg_daily_vol>0", c)
    si = si[si.e.str.fullmatch(r"20\d{6}")]
    si["j"] = si.k.map({s.replace("-P", "PR").replace("-", ""): j for s, j in pos.items()})
    W = si.dropna(subset=["j"]).pivot_table(index="e", columns="j", values="a", aggfunc="last").reindex(index=sorted(si.e.unique()), columns=range(len(S)))
    per = np.searchsorted(W.index.to_numpy(str), D)                               # 날 → 그날을 덮는 결제 기간
    M = np.full((len(W) + 1, len(S)), np.nan)
    M[-1] = 1.0
    for p in np.unique(per[per < len(W)]):
        v = V[per == p]
        n = (~np.isnan(C[per == p])).sum(0)
        with np.errstate(invalid="ignore", divide="ignore"):
            r = W.iloc[p].to_numpy(float) / (np.nansum(v, 0) / n)
        r[(n < 5) | ~np.isfinite(r)] = np.nan
        M[p] = np.where((r >= 0.8) & (r <= 1.25), 1.0, r)
    NOM = C / pd.DataFrame(M).bfill().to_numpy()[per]
    c.close()
    # 운영 수집 대상 · 새 코드 등장일
    c = db("us_seed.db")
    L = pd.read_sql_query("SELECT symbol, name, etf, MAX(date) z FROM listing_daily GROUP BY symbol", c)
    B = pd.read_sql_query("SELECT symbol, MIN(date) a FROM listing_daily GROUP BY symbol", c)
    c.close()
    y = lambda s: s.replace(".", "-").replace("$", "-P")
    skip = {y(s) for s, n, e in zip(L.symbol, L.name, L.etf) if e == "Y" or bad_name(n)}
    born = {y(s): a for s, a in zip(B.symbol, B.a) if a > "20260712"}
    oper = np.array([s not in skip for s in S])
    since = np.array([born.get(s, "0") for s in S])
    R = np.full_like(A, np.nan)
    R[1:] = A[1:] / A[:-1] - 1
    AMT, G = np.full_like(A, np.nan), np.zeros(A.shape, bool)
    for t in range(np.searchsorted(D, START), len(D)):
        AMT[t] = np.nanmean(C[t - 19:t + 1] * V[t - 19:t + 1], axis=0)
        r = R[t - 20:t + 1]
        n = (~np.isnan(r)).sum(0)
        G[t] = (NOM[t] >= 5) & (AMT[t] >= 1e6) & (np.nanstd(r, axis=0, ddof=1) >= 0.003) & ((r == 0).sum(0) <= 0.5 * n) & (n > 0) & oper & (since <= D[t])
    F = pd.DataFrame(A).ffill()
    step = (F / F.shift(1)).to_numpy()
    v20 = pd.DataFrame(V).rolling(20, min_periods=5).mean().shift(1).to_numpy()
    FK = ((step >= 2.2) | (step <= 0.42)) & (V <= 0.5 * v20)
    np.savez(f, D=D, S=S, A=A, O=A * ratio, G=G, AMT=AMT, FK=FK)
    print("분할 보정", nfix, "+ 손 2 · 가짜 단차", int(FK.sum()))
    return D, S, A, A * ratio, G, AMT, FK


def fwd(entry, h, A, O, FK, incl_entry_day):
    """신호일마다의 종목 수익. 진입 t+1, 청산 = 시가 진입 t+h 종가 · 종가 진입 t+1+h 종가(봉이 없으면 마지막 봉), 가짜 단차가 낀 창은 결측."""
    nd, F, K = len(A), pd.DataFrame(A).ffill().to_numpy(), np.cumsum(FK, 0)
    e = h if entry == "open" else h + 1
    Y = np.full(A.shape, np.nan)
    p = (O if entry == "open" else A)[1:nd - e + 1]
    Y[:nd - e] = F[e:] / p - 1
    first = 0 if entry == "open" and incl_entry_day else 1                        # 단차를 세는 첫 구간의 앞 경계(신호일 / 진입일)
    Y[:nd - e][K[e:] - K[first:nd - e + first] > 0] = np.nan
    return Y


def study(D, S, A, O, G, AMT, FK, rule, need_guard=False, incl_entry_day=True, seed=SEED, reps=REPS):
    pos = {s: j for j, s in enumerate(S)}
    k0, nd = int(np.searchsorted(D, START)), len(D)
    days = np.arange(k0, nd)
    mon = pd.factorize(np.array([d[:6] for d in D[days]]))[0]
    W = np.random.default_rng(seed).multinomial(mon.max() + 1, np.full(mon.max() + 1, 1 / (mon.max() + 1)), size=reps).astype(float)
    rows, ev = [], {}
    for g, (lead, fol, _) in PAIR.items():
        r = np.full((nd, len(lead.split())), np.nan)
        L = A[:, [pos[s] for s in lead.split()]]
        r[1:] = L[1:] / L[:-1] - 1
        up, dn = (r >= 0.05).any(1), (r <= -0.05).any(1)
        ev[g] = (up, dn)
    for entry in ("open", "close"):
        for h in (1, 3, 5, 10):
            Y = fwd(entry, h, A, O, FK, incl_entry_day)
            U = np.where(G, Y, np.nan)
            uni = np.nanmean(U[days], axis=1)
            for g, (lead, fol, _) in PAIR.items():
                up, dn = ev[g]
                any_ = up | dn
                near = np.array([any_[t - h:t + 1].any() for t in days])
                for kind, names in (("지정군", fol.split()), ("규칙군", rule[g])):
                    j = [pos[s] for s in names]
                    x = np.nanmean((U if need_guard else Y)[np.ix_(days, j)], axis=1) - uni
                    ok = np.isfinite(x)
                    x0 = np.where(ok, x, 0.0)
                    agg = lambda m: (W @ np.bincount(mon, x0 * (m & ok), W.shape[1]), W @ np.bincount(mon, (m & ok) * 1.0, W.shape[1]))
                    base, clean = ~any_[days], ~near
                    b, cl = (np.divide(*agg(m)) for m in (base, clean))
                    for way, m in (("상승", (up & ~dn)[days]), ("하락", (dn & ~up)[days])):
                        e = np.divide(*agg(m))
                        mu = lambda q: x[q & ok].mean()
                        q = [v for z in (e, e - b, e - cl) for v in np.percentile(z, [2.5, 97.5])]
                        rows.append((entry, h, g, kind, way, int((m & ok).sum()), len(set(mon[m & ok])), *(100 * np.array([mu(m), mu(m) - mu(base), mu(m) - mu(clean), mu(base), *q]))))
    cols = "진입 보유 군 구분 방향 n 달 x d c 평소 x_lo x_hi d_lo d_hi c_lo c_hi".split()
    return pd.DataFrame(rows, columns=cols), ev


def main():
    D, S, A, O, G, AMT, FK = build()
    pos, k0 = {s: j for j, s in enumerate(S)}, int(np.searchsorted(D, START))
    c = db("us_ohlcv.db")
    ind = dict(c.execute("SELECT symbol, industry FROM sector_cache"))
    c.close()
    rule = {}
    for g, (lead, _, inds) in PAIR.items():
        q = [(-AMT[k0, j], s) for s, j in pos.items() if G[k0, j] and ind.get(s) in inds and s not in lead.split()]
        rule[g] = [s for _, s in sorted(q)[:15]]
    # 명세에 안 적혀 갈린 곳: 처음 읽기 = 후행군에 가드 요구 없음 · 단차는 §1 정의만(진입일 포함). 맞춘 읽기 = 후행군도 신호일 가드 통과 · 12-22 단차 표(DB_STALE) 추가 · 진입일 단차는 세지 않음
    FK2 = FK.copy()
    t = pd.read_csv(OUT.parents[1] / "split_cliff_check_20261222.csv", dtype=str)
    for s, d in t.loc[t.verdict == "DB_STALE", ["symbol", "date"]].to_numpy():
        if s in pos and d in D:
            FK2[np.searchsorted(D, d), pos[s]] = True
    T0, ev = study(D, S, A, O, G, AMT, FK, rule)
    fit = lambda seed: study(D, S, A, O, G, AMT, FK2, rule, need_guard=True, incl_entry_day=False, seed=seed)[0]
    T, T2 = fit(SEED), fit(SEED + 1)
    T0.to_csv(CACHE / "r01_table_first.csv", index=False, encoding="utf-8-sig")
    T.to_csv(CACHE / "r01_table.csv", index=False, encoding="utf-8-sig")
    say, key = [], ["진입", "보유", "군", "구분", "방향"]
    P = lambda s: (print(s), say.append(s))
    P("독립 재계산 대조 (r01_recompute.py — SPEC.md 만 보고 새로 짠 코드, 재표본 20,000회 · 원본과 다른 난수. 원본 CSV 는 소수 셋째 자리 반올림)")
    gr = pd.read_csv(OUT / "groups.csv")
    for g in PAIR:
        w = gr[(gr.군 == g) & (gr.구분 == "규칙군")].종목.tolist()
        P(f"규칙군 {g}: 15종목 이름과 순서 {'일치' if w == rule[g] else '불일치 ' + str(set(w) ^ set(rule[g]))}")
    j = gr.종목.map(pos)
    P(f"groups.csv {len(gr)}행: 거래대금(백만달러, 정수 반올림) 최대 차이 {np.nanmax(np.abs(AMT[k0, j] / 1e6 - gr.거래대금_백만달러_20240801)):.2f} · 가드통과일 최대 차이 {np.abs(G[k0:, j].sum(0) - gr.가드통과일).max()}")
    e0 = pd.read_csv(OUT / "events.csv", dtype=str)
    mine = {(g, D[t], "상승" if u[t] and not d[t] else "하락" if d[t] and not u[t] else "양쪽") for g, (u, d) in ev.items() for t in range(k0, len(D)) if u[t] or d[t]}
    his = {(a, b, x if x in ("상승", "하락") else "양쪽") for a, b, x in zip(e0.군, e0.신호일, e0.방향)}
    P(f"사건일: 이쪽 {len(mine)} · 원본 {len(his)} · 어긋남 {len(mine ^ his)}")
    pt, iv = ["x", "d", "c"], ["x_lo", "x_hi", "d_lo", "d_hi", "c_lo", "c_hi"]
    m0 = pd.read_csv(OUT / "main.csv")
    P(f"main.csv {len(m0)}칸 × 10 = 값 {len(m0) * 10}개(n {len(m0)} · 점추정 {len(m0) * 3} · 구간 끝 {len(m0) * 6}), 따로 '달' · '평소' {len(m0) * 2}개")

    def against(title, Q):
        m = m0.merge(Q, on=key, suffixes=("", "_r"), validate="1:1")
        e = {k: (m[k + "_r"] - m[k]).abs() for k in ["n", "달", "평소"] + pt + iv}
        P(f"[{title}] n 어긋남 {int((e['n'] > 0).sum())}칸 · 달 어긋남 {int((e['달'] > 0).sum())}칸 · 평소 최대 차이 {e['평소'].max():.4f}%p")
        for name, ks in (("점추정", pt), ("구간 끝", iv)):
            k = max(ks, key=lambda q: e[q].max())
            i = e[k].idxmax()
            P(f"  {name} 최대 차이(%p): " + " · ".join(f"{q} {e[q].max():.4f}" for q in ks) + f" — 가장 큰 칸 {' '.join(str(m.loc[i, q]) for q in key)} {k}: 원본 {m.loc[i, k]:.3f} · 이쪽 {m.loc[i, k + '_r']:.4f}")
        big = m[pd.concat([e[k] for k in pt], axis=1).max(axis=1) > 0.003]
        P(f"  점추정이 0.003%p 넘게 다른 칸 {len(big)}개" + (f"(전부 {' · '.join(sorted(set(big.군 + ' ' + big.구분)))})" if len(big) else ""))
        flip = int(((m.x > 0.2) != (m.x_r > 0.2)).sum() + ((m.d > 0) != (m.d_r > 0)).sum())
        P(f"  부호가 갈린 구간 끝 {sum(int(((m[k] > 0) != (m[k + '_r'] > 0)).sum()) for k in iv)}개 · 'x > 0.20' 또는 'd > 0' 이 갈린 점추정 {flip}개")
        return m
    against("처음 읽기: 명세에 적힌 대로만", T0)
    m = against("맞춘 읽기: 후행군도 가드 통과 + DB_STALE 단차 + 진입일 단차 제외 — 처음 읽기로 숫자를 낸 뒤 원본 코드를 열어 확인하고 맞춤", T)
    half = np.concatenate([np.repeat((m[a + "_hi"] - m[a + "_lo"]).to_numpy() / 2, 2) for a in pt])
    ends = lambda q, z="": np.concatenate([q[[a + "_lo" + z, a + "_hi" + z]].to_numpy().ravel() for a in pt])
    a, b = np.abs(ends(m) - ends(m, "_r")), np.abs(ends(T2) - ends(T))
    P(f"맞춘 읽기의 구간 끝 차이 ÷ 반폭: 원본과 최대 {np.max(a / half):.3f}(평균 {np.mean(a / half):.4f}) · 이쪽끼리 난수만 바꿨을 때 최대 {np.max(b / half):.3f}(평균 {np.mean(b / half):.4f}), 그때 최대 {b.max():.4f}%p")
    for t, F_, kw in (("후행군 가드만", FK, dict(need_guard=True)), ("후행군 가드 + DB_STALE", FK2, dict(need_guard=True))):
        q = m0.merge(study(D, S, A, O, G, AMT, F_, rule, reps=10, **kw)[0], on=key, suffixes=("", "_r"))
        P(f"원인 나누기 — 처음 읽기에 {t}: 점추정 최대 차이 {max((q[k + '_r'] - q[k]).abs().max() for k in pt):.4f}%p")
    j = pos["SERV"]
    off = [d for d, g in zip(D[k0:], G[k0:, j]) if not g]
    P(f"규칙군 B 의 SERV 는 {off[0]} ~ {off[-1]} 사이 {len(off)}일 가드 탈락(종가가 $5 아래로 내려간 때) — 두 읽기의 차이는 대부분 여기서 나온다")
    (OUT / "compare_r01.txt").write_text("\n".join(say) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    warnings.simplefilter("ignore", RuntimeWarning)
    main()
