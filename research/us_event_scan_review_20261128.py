# -*- coding: utf-8 -*-
"""
us_event_scan_review_20261128.py — 이벤트 스캔 보고서에 대한 외부 검토(Codex, 2026-11-28) 지적의 자료 확인 (in-sample, 관측 전용)
=====================================================================================================
검토가 짚은 것 중 자료로 확인할 수 있는 다섯 가지만 본다. 새 신호를 찾는 스캔이 아니다(정의는 원 보고서 것 그대로).
  1. 가드 차이 분해: '지금 가격 가드 종목의 6.7% 가 그날 유니버스에 없었다'는 분할 오염률이 아니다 — 스캔 가드와 운영 가드의 정의가 다르다.
     기록 구간(score_daily) 앵커에서 A = 그날 기록, B = 운영과 같은 가드를 지금 DB 에 적용, S = 스캔 가드를 지금 DB 에 적용 으로 나눠
     (S−B = 가드 정의 차이, B−A·A−B = 같은 가드인데 자료가 달라진 것) 크기·분할 흔적·수익을 본다. 증자·병합류 묶음도 A·B·S 각각에서 계산.
  2. 진짜 공시 전 수익: 원 보고서의 '직전 5일'은 앵커 직전이라 공시 뒤 며칠이 섞였다. 공시일 전날까지의 5거래일 수익과, 공시 전날→앵커 수익을 따로 잰다
     (시장 = 전 종목 일수익 중앙값 누적).
  3. 애널리스트 '다루는 종목 대비'에 CI 를 붙인다. 비교군에서 그 주의 이벤트 종목을 뺀 값도 같이.
  4. top50 제외 필터를 보고서가 제안한 묶음(3.01·3.02·3.03·5.03)으로: 과거 구간(스캔 가드·us_mus_v0 식)과 기록 구간(저장된 순위에서 빼고 다음 순위로 채움).
  5. 항목 간 겹침: 주간 그룹의 종목이 다른 항목 그룹에도 들어 있는 비율.
정직성: 원 스캔과 같음(in-sample·생존편향 미보정·현재 cik 매핑·종가 체결·비용 0). 분할 '흔적'은 event_checked(2026-08~ 처리한 분할)뿐이라 비율·방향은 모른다.

    python research/us_event_scan_review_20261128.py --data-dir <정본 tar 를 푼 폴더>
"""
import argparse
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

H, STEP, NBOOT, SEED = 20, 5, 10_000, 20261128
BLOCK = H // STEP
ITEMS = ["3.02", "5.03", "1.01", "5.07", "8.01", "7.01", "2.03", "5.02"]
DILUTE = ["3.01", "3.02", "3.03", "5.03"]
COVER_DAYS = 365
TOP_N = 50
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:5.0f}s]", *a, flush=True)


def ro(path):
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


def boot_ci(x, rng, alpha=0.05):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 2 * BLOCK:
        return (np.nan, np.nan)
    nblk = int(np.ceil(n / BLOCK))
    starts = rng.integers(0, n, (NBOOT, nblk))
    sel = (starts[:, :, None] + np.arange(BLOCK)[None, None, :]).reshape(NBOOT, -1)[:, :n] % n
    m = x[sel].mean(axis=1)
    return (float(np.quantile(m, alpha / 2)), float(np.quantile(m, 1 - alpha / 2)))


def pp(v):
    return f"{v * 100:+.2f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    D = Path(ap.parse_args().data_dir)
    rng = np.random.default_rng(SEED)

    con = ro(D / "us_ohlcv.db")
    df = pd.read_sql_query("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv", con)
    C = df.pivot(index="symbol", columns="date", values="adj_close")
    RC = df.pivot(index="symbol", columns="date", values="close")
    V = df.pivot(index="symbol", columns="date", values="volume")
    del df
    cnt = C.notna().sum()
    keep = cnt >= 0.1 * cnt.max()
    C, RC, V = C.loc[:, keep], RC.loc[:, keep], V.loc[:, keep]
    ds = sorted(C.columns)
    pos = {d: k for k, d in enumerate(ds)}
    Cf = C.ffill(axis=1, limit=H)
    R = C.pct_change(axis=1, fill_method=None)
    Cn = C.to_numpy()
    row = {s: k for k, s in enumerate(C.index)}
    M = np.concatenate([[1.0], np.cumprod(1 + np.nan_to_num(R.median(axis=0).to_numpy()[1:]))])   # 시장 = 전 종목 일수익 중앙값 누적
    log("시세", C.shape)

    sd = pd.read_sql_query("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0'", con)
    rec = {d: g.sort_values("rank") for d, g in sd.groupby("date")}
    splits = pd.read_sql_query("SELECT symbol, date FROM event_checked WHERE kind='split'", con)
    split_dates = splits.groupby("symbol")["date"].apply(list).to_dict()
    log("분할 처리 기록", len(splits), "건", splits["date"].min() if len(splits) else "", "→", splits["date"].max() if len(splits) else "")

    fc = ro(D / "us_fundamentals.db")
    ct = pd.read_sql_query("SELECT cik, ticker FROM cik_ticker", fc)
    ct["ticker"] = ct["ticker"].str.upper()
    ct = ct[ct["ticker"].isin(C.index)]
    ev = pd.read_sql_query("SELECT cik, accepted, filed, items FROM earnings_events WHERE form='8-K' AND is_earnings=0 AND items!=''", fc)
    ev["d8"] = ev["accepted"].where(ev["accepted"].fillna("") != "", ev["filed"]).str.slice(0, 10).str.replace("-", "", regex=False)
    ev = ev.merge(ct, on="cik")
    ev["item"] = ev["items"].str.split(",")
    ev = ev.explode("item")
    ev["item"] = ev["item"].str.strip()
    ev = ev[ev["d8"] >= ds[0]][["ticker", "d8", "item"]].drop_duplicates().sort_values("d8").reset_index(drop=True)
    ed = ev["d8"].to_numpy()

    def win(lo, hi):
        return ev.iloc[np.searchsorted(ed, lo, "left"):np.searchsorted(ed, hi, "left")]

    def scan_guard(i):
        t = ds[i]
        c63 = C[ds[i - 62:i + 1]]
        amt20 = (RC[ds[i - 19:i + 1]] * V[ds[i - 19:i + 1]]).mean(axis=1)
        ok = (RC[t] >= 5) & (amt20 >= 1e6) & (c63.notna().sum(axis=1) >= 60) & (c63.std(axis=1, ddof=1) > 0)
        return ok[ok].index, amt20

    def live_guard(i):
        """us_page_data.py 의 가드·mom12 조건을 지금 DB 에 그대로 적용(rv ≥ 0.003 · 21일 무변동 ≤ 50% · 종가 ≥ $5 · 거래대금 ≥ $1M · mom12 존재)."""
        w = R[ds[i - 20:i + 1]]
        n = w.notna().sum(axis=1)
        amt20 = (RC[ds[i - 19:i + 1]] * V[ds[i - 19:i + 1]]).mean(axis=1)
        ok = (w.std(axis=1, ddof=1) >= 0.003) & ((w == 0).sum(axis=1) / n.where(n > 0) <= 0.5) & (RC[ds[i]] >= 5.0) & (amt20 >= 1e6)
        mom = C[ds[i - 21]] / C[ds[i - 252]] - 1
        return (ok & mom.notna())[lambda x: x].index

    def fwd_at(i):
        return Cf[ds[i + H]] / C[ds[i]] - 1

    def mus_rank(i, idx, amt20):
        w63 = C[ds[i - 62:i + 1]].loc[idx].pct_change(axis=1, fill_method=None)
        F = pd.DataFrame(index=idx)
        F["mom12"] = C.loc[idx, ds[i - 21]] / C.loc[idx, ds[i - 252]] - 1
        F["upratio63"] = (w63 > 0).sum(axis=1) / w63.notna().sum(axis=1)
        F["size_amt"] = np.log10(amt20.reindex(idx).where(amt20.reindex(idx) > 0))
        sc = None
        for j, f in enumerate(["mom12", "upratio63", "size_amt"]):
            rk = F[f].rank(pct=True)
            core = rk.notna() if j == 0 else core
            sc = rk if sc is None else sc + rk.fillna(0.5)
        return sc.where(core).dropna().sort_values(ascending=False)

    # ── 1. 가드 차이 분해(기록 구간) ──
    d0 = min(rec)
    rec_anchors = [i for i in range(max(pos[d0], 252), len(ds) - H, STEP) if ds[i] in rec]
    acc = {k: [] for k in ("nA", "nB", "nS", "S_not_A", "S_not_B", "B_not_A", "A_not_B", "sp_BnA", "sp_SnB", "sp_A",
                           "x_BnA", "x_SnB", "x_AnB", "x_BnA_split", "x_BnA_nosplit", "dil_A", "dil_B", "dil_S", "nd_A", "nd_B", "nd_S",
                           "t50_d", "t50_k")}
    for i in rec_anchors:
        t = ds[i]
        f = fwd_at(i)
        A = set(rec[t]["symbol"])
        B = set(live_guard(i))
        S = set(scan_guard(i)[0])
        fA = f.reindex(list(A)).dropna()
        has_split = {s for s in (A | B | S) if any(x > t for x in split_dates.get(s, ()))}
        BnA, AnB, SnB = B - A, A - B, S - B
        for k, v in (("nA", len(A)), ("nB", len(B)), ("nS", len(S)), ("S_not_A", len(S - A) / len(S)), ("S_not_B", len(SnB) / len(S)),
                     ("B_not_A", len(BnA) / len(B)), ("A_not_B", len(AnB) / len(A)),
                     ("sp_BnA", len(BnA & has_split) / max(len(BnA), 1)), ("sp_SnB", len(SnB & has_split) / max(len(SnB), 1)),
                     ("sp_A", len(A & has_split) / len(A))):
            acc[k].append(v)
        for k, g in (("x_BnA", BnA), ("x_SnB", SnB), ("x_AnB", AnB), ("x_BnA_split", BnA & has_split), ("x_BnA_nosplit", BnA - has_split)):
            m = f.reindex(list(g)).dropna()
            acc[k].append(m.mean() - fA.mean() if len(m) else np.nan)
        dil = set(win(ds[i - H], t)[lambda x: x["item"].isin(DILUTE)]["ticker"])
        for k, U in (("A", A), ("B", B), ("S", S)):
            fu = f.reindex(list(U)).dropna()
            m = fu.reindex([s for s in dil if s in fu.index])
            acc[f"dil_{k}"].append(m.mean() - fu.mean() if len(m) else np.nan)
            acc[f"nd_{k}"].append(len(m))
        order = [s for s in rec[t]["symbol"] if s in fA.index]                 # 저장된 순위 순서
        base, filt = order[:TOP_N], [s for s in order if s not in dil][:TOP_N]
        acc["t50_d"].append(fA[filt].mean() - fA[base].mean())
        acc["t50_k"].append(len([s for s in base if s in dil]))
    a = {k: np.array(v, dtype=float) for k, v in acc.items()}
    print(f"\n[1] 가드 차이 분해 — 기록 구간 앵커 {len(rec_anchors)}개 {ds[rec_anchors[0]]}→{ds[rec_anchors[-1]]}")
    print(f"  유니버스 크기: A 그날 기록 {a['nA'].mean():,.0f} · B 운영 가드를 지금 DB 에 {a['nB'].mean():,.0f} · S 스캔 가드를 지금 DB 에 {a['nS'].mean():,.0f}")
    print(f"  S 중 A 에 없는 비율 {a['S_not_A'].mean():.1%} (원 보고서의 6.7% 에 해당)  =  가드 정의 차이(S 중 B 에 없는) {a['S_not_B'].mean():.1%} + 나머지")
    print(f"  같은 가드인데 다른 종목: B 중 A 에 없는 {a['B_not_A'].mean():.1%} · A 중 B 에 없는 {a['A_not_B'].mean():.1%}")
    print(f"  앵커 뒤 분할 처리 기록이 있는 비율: B−A {a['sp_BnA'].mean():.1%} · S−B {a['sp_SnB'].mean():.1%} · A 전체 {a['sp_A'].mean():.1%}")
    print(f"  h20 초과(A 평균 대비, %p): B−A {pp(np.nanmean(a['x_BnA']))} (그중 분할 기록 있음 {pp(np.nanmean(a['x_BnA_split']))} · 없음 {pp(np.nanmean(a['x_BnA_nosplit']))})"
          f" · S−B(가드 정의 차이) {pp(np.nanmean(a['x_SnB']))} · A−B {pp(np.nanmean(a['x_AnB']))}")
    print(f"  증자·병합류 묶음 h20 초과(%p, 각 유니버스 평균 대비): A {pp(np.nanmean(a['dil_A']))} (n {a['nd_A'].mean():.0f}) · "
          f"B {pp(np.nanmean(a['dil_B']))} (n {a['nd_B'].mean():.0f}) · S {pp(np.nanmean(a['dil_S']))} (n {a['nd_S'].mean():.0f})")
    print(f"[4b] 기록 구간 top50 에서 묶음 종목을 빼고 다음 순위로 채움: Δ {pp(np.nanmean(a['t50_d']))}%p (앵커 {len(rec_anchors)}개, 해당 종목 평균 {a['t50_k'].mean():.2f}개 — CI 없음)")

    # ── 2·4a·5. 과거 구간(스캔 가드) ──
    anchors = list(range(63, len(ds) - H, STEP))
    pre = {it: {"pre5": [], "post": [], "n": 0} for it in ITEMS + DILUTE}
    t50, overlap = [], {it: [] for it in ITEMS}
    for i in anchors:
        t = ds[i]
        idx, amt20 = scan_guard(i)
        f = fwd_at(i).reindex(idx).dropna()
        e = win(ds[i - STEP], t)
        e = e[e["ticker"].isin(f.index)]
        groups = {it: set(e[e["item"] == it]["ticker"]) for it in ITEMS}
        for it in ITEMS:
            others = set().union(*[g for k, g in groups.items() if k != it])
            overlap[it].append(len(groups[it] & others) / len(groups[it]) if groups[it] else np.nan)
        for it in pre:
            for s, d8 in e[e["item"] == it][["ticker", "d8"]].drop_duplicates("ticker").itertuples(index=False):
                k = int(np.searchsorted(ds, d8, "left"))        # 공시일(UTC) 이상인 첫 거래일 — 그 전날까지가 '공시 전'
                if k - 6 < 0 or k - 1 >= i:
                    continue
                r = row[s]
                p0, p1, pt = Cn[r, k - 6], Cn[r, k - 1], Cn[r, i]
                if np.isfinite(p0) and np.isfinite(p1) and p0 > 0 and p1 > 0:
                    pre[it]["pre5"].append(p1 / p0 - M[k - 1] / M[k - 6])
                    if np.isfinite(pt):
                        pre[it]["post"].append(pt / p1 - M[i] / M[k - 1])
        if i >= 252:
            score = mus_rank(i, idx, amt20)
            score = score[score.index.isin(f.index)]
            dil = set(win(ds[i - H], t)[lambda x: x["item"].isin(DILUTE)]["ticker"])
            base, filt = list(score.index[:TOP_N]), [s for s in score.index if s not in dil][:TOP_N]
            t50.append((f[filt].mean() - f[base].mean(), len([s for s in base if s in dil])))
    print(f"\n[2] 진짜 공시 전 수익(시장 중앙값 대비 %p) — 공시일 전날까지 5거래일 / 공시 전날 → 앵커일")
    for it in pre:
        x, y = np.array(pre[it]["pre5"]), np.array(pre[it]["post"])
        print(f"  {it}  공시 전 5일: 평균 {pp(x.mean())} 중앙값 {pp(np.median(x))} · 공시 전날→앵커: 평균 {pp(y.mean())} 중앙값 {pp(np.median(y))}  (건수 {len(x):,})")
    d = np.array([x for x, _ in t50])
    ci = boot_ci(d, rng)
    print(f"\n[4a] 과거 구간 top50 에서 묶음({'·'.join(DILUTE)}, 직전 {H}거래일) 종목을 빼고 다음 순위로 채움 — 앵커 {len(t50)}개")
    print(f"  Δ {np.nanmean(d) * 100:+.3f}%p, 95% CI [{ci[0] * 100:+.3f}, {ci[1] * 100:+.3f}] · top50 중 해당 종목 평균 {np.mean([k for _, k in t50]):.2f}개")
    print("\n[5] 항목 간 겹침 — 주간 그룹 종목 중 다른 검정 항목 그룹에도 있는 비율: " + " · ".join(f"{it} {np.nanmean(v):.0%}" for it, v in overlap.items()))

    # ── 3. 애널리스트: 다루는 종목 대비 CI ──
    ac = ro(D / "us_analyst.db")
    rc = pd.read_sql_query("SELECT symbol, ts, action, pt_current, pt_prior FROM rating_changes", ac)
    rc["d8"] = rc["ts"].str.slice(0, 10).str.replace("-", "", regex=False)
    rc = rc[rc["symbol"].isin(C.index)].sort_values("d8").reset_index(drop=True)
    okp = (rc["pt_current"] > 0) & (rc["pt_prior"] > 0)
    rc["pt_chg"] = np.where(okp, np.log(rc["pt_current"].where(okp, 1) / rc["pt_prior"].where(okp, 1)), np.nan)
    rd = rc["d8"].to_numpy()
    names = ["등급 상향", "등급 하향", "목표가 상향", "목표가 하향", "신규 커버", "상향 − 하향"]
    xs = {n: {"cov": [], "cov_ex": []} for n in names}
    for i in anchors:
        t = ds[i]
        idx, _ = scan_guard(i)
        f = fwd_at(i).reindex(idx).dropna()
        r = rc.iloc[np.searchsorted(rd, ds[i - STEP], "left"):np.searchsorted(rd, t, "left")]
        lo = (pd.Timestamp(t) - pd.Timedelta(days=COVER_DAYS)).strftime("%Y%m%d")
        cov = f[f.index.isin(set(rc.iloc[np.searchsorted(rd, lo, "left"):np.searchsorted(rd, t, "left")]["symbol"]))]
        ups, downs = set(r[r["action"] == "up"]["symbol"]), set(r[r["action"] == "down"]["symbol"])
        pt = r.groupby("symbol")["pt_chg"].mean().dropna()
        g = {"등급 상향": ups - downs, "등급 하향": downs - ups, "목표가 상향": set(pt[pt > 0].index), "목표가 하향": set(pt[pt < 0].index),
             "신규 커버": set(r[r["action"] == "init"]["symbol"])}
        week = set(r["symbol"])
        cov_ex = cov[~cov.index.isin(week)]
        m = {n: f.reindex(list(s)).dropna() for n, s in g.items()}
        for n in g:
            xs[n]["cov"].append(m[n].mean() - cov.mean() if len(m[n]) else np.nan)
            xs[n]["cov_ex"].append(m[n].mean() - cov_ex.mean() if len(m[n]) else np.nan)
        both = len(m["등급 상향"]) and len(m["등급 하향"])
        xs["상향 − 하향"]["cov"].append(m["등급 상향"].mean() - m["등급 하향"].mean() if both else np.nan)
        xs["상향 − 하향"]["cov_ex"].append(np.nan)
    print(f"\n[3] 애널리스트 — '다루는 종목' 평균 대비 h20 초과(%p)와 95% CI, 앵커 {len(anchors)}개")
    for n in names:
        x = np.array(xs[n]["cov"], dtype=float)
        ci = boot_ci(x, rng)
        line = f"  {n:<10} {pp(np.nanmean(x))} [{pp(ci[0])}, {pp(ci[1])}]"
        if n != "상향 − 하향":
            y = np.array(xs[n]["cov_ex"], dtype=float)
            cy = boot_ci(y, rng)
            line += f"   · 그 주 이벤트 종목을 비교군에서 빼면 {pp(np.nanmean(y))} [{pp(cy[0])}, {pp(cy[1])}]"
        print(line)


if __name__ == "__main__":
    main()
