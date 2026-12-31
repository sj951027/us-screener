# -*- coding: utf-8 -*-
"""m01_mix.py — SPEC §3: 혼입 비중 · 업종 공백 · 시세 누락. 수익은 계산하지 않는다. → out/mix.csv · out/gaps.csv · out/mix_log.txt"""
import numpy as np
import pandas as pd

from lib_data import NONE, OUT, TYPES, Data, groups, ro

LOG = open(OUT / "mix_log.txt", "w", encoding="utf-8", newline="\n")


def log(*a):
    print(*a)
    print(*a, file=LOG)


X = Data(log)
com, g, ref = groups(X)
REC, recd, IND = X.recorded()
allg = {"보통주": com, **g, **ref}
v40 = X.D.index("20261222")
views = {"다시 계산(2024-08-01 ~ 2026-12-30)": (X.rank, list(range(X.k0, X.nd))), "실제 기록(2026-07-13 ~ 12-30)": (REC, recd), "실제 기록(v40 뒤 2026-12-22 ~)": (REC, [k for k in recd if k >= v40])}

# 실제 기록에는 X.G(다시 계산한 가드) 밖의 종목이 조금 있다 → 종류는 T 로, 새 상장은 시세 첫 봉으로, 거래대금 하위 10% 는 다시 계산한 가드 기준(X.LOW)으로 본다
rows = []
for vn, (rk, days) in views.items():
    k = np.array(days)
    for pn, n in (("상위 50", 50), ("상위 200", 200), ("점수 있음", NONE - 1), ("가드 통과", None)):
        if n is None and rk is REC:
            continue
        P = X.G[k] if n is None else rk[k] <= n
        tot = P.sum(1)
        F = {"보통주": X.T[k] == 0, "ADR": X.T[k] == 1, "LP·MLP": X.T[k] == 2, "우선주·채권형": (X.T[k] == 3) | (X.T[k] == 4), "펀드·ETN": X.T[k] == 5, "신탁 지분": X.T[k] == 6, "이름 없음": X.T[k] < 0,
             "상장 1년 미만": X.fb[None, :] > (k - 252)[:, None], "거래대금 하위 10%": X.LOW[k]}
        for gn, m in F.items():
            c = (P & m).sum(1)
            rows.append(dict(view=vn, pop=pn, group=gn, days=len(k), avg_n=c.mean(), share=(c / tot).mean(), max_n=c.max(), days_with=(c > 0).mean(), n_symbols=int((P & m).any(0).sum()), last_day=c[-1]))
mix = pd.DataFrame(rows)
mix.to_csv(OUT / "mix.csv", index=False, encoding="utf-8", float_format="%.5f", lineterminator="\n")
for (v, p), q in mix.groupby(["view", "pop"], sort=False):
    log(f"\n[{v} · {p}] 날 {q.days.iloc[0]}\n" + q.drop(columns=["view", "pop", "days"]).to_string(index=False, float_format=lambda x: f"{x:.4f}"))
log(f"\n다시 계산 vs 실제 기록 상위 50 겹침 {np.mean([((X.rank[k] <= 50) & (REC[k] <= 50)).sum() / 50 for k in recd]):.1%} · 상위 200 {np.mean([((X.rank[k] <= 200) & (REC[k] <= 200)).sum() / 200 for k in recd]):.1%}")
for t in (1, 2, 3, 4, 5, 6):
    for n in (50, 200):
        m = (X.rank[X.k0:] <= n) & (X.T[X.k0:] == t)
        c = m.sum(0)
        o = np.argsort(-c)[:15]
        log(f"{TYPES[t]} 상위 {n} 에 든 날 수: " + (", ".join(f"{X.syms[j]} {c[j]}" for j in o if c[j]) or "없음"))
m = X.NEW[X.k0:] & (X.rank[X.k0:] < NONE)
log(f"상장 1년 미만인데 점수가 있는 종목-일 {int(m.sum())} (mom12 는 252거래일 전 가격이 필요하다)")
w = X.G[X.k0:] & (X.rank[X.k0:] == NONE)
log(f"가드 통과인데 mom12 가 없어 점수가 없는 종목-일 {int(w.sum()):,} / {int(X.G[X.k0:].sum()):,} · 그중 상장 1년 미만 {(w & X.NEW[X.k0:]).sum() / w.sum():.1%}")

# 업종 공백 · 시세 누락
c = ro("us_ohlcv.db")
sec = {s for s, i in c.execute("SELECT symbol, industry FROM sector_cache") if i}
c.close()
blank = ~np.array([s in sec for s in X.syms])
has = ~np.isnan(X.A)
last = X.nd - 1 - has[::-1].argmax(0)
days = np.arange(X.k0, X.nd - 20)
gap = np.zeros((X.nd, X.ns)); miss1 = np.zeros((X.nd, X.ns), bool)
cs = np.vstack([np.zeros((1, X.ns)), np.cumsum(has, axis=0)])
for k in days:
    e = np.minimum(k + 20, last)                                   # 사라진 종목은 마지막 봉까지만 본다(누락과 끊김을 가른다)
    gap[k] = np.where(e > k, (e - k) - (cs[e + 1, np.arange(X.ns)] - cs[k + 1]), 0)
ended = last < X.nd - 5                                             # 마지막 며칠만 빈 것은 늦게 들어온 봉일 수 있어 끊김으로 세지 않는다
TOPN = {"상위 50": 50, "상위 200": 200, "가드 통과": NONE - 1}


def kind(gn):
    """실제 기록용 표시(다시 계산한 가드를 거치지 않는다)."""
    t = {"보통주": [0], "ADR": [1], "LP·MLP": [2], "우선주·채권형": [3, 4], "우선주만": [3], "채권형만": [4], "펀드·ETN": [5], "신탁 지분": [6]}
    return np.isin(X.T, t[gn]) if gn in t else np.ones_like(X.G) if gn == "전체" else allg[gn]


rows = []
for pn, P in (("상위 50", X.rank <= 50), ("상위 200", X.rank <= 200), ("가드 통과", X.G)):
    for gn, m in {"전체": X.G, **allg}.items():
        q = P & m
        a, b = q[days], q[X.k0:]
        if not b.any():
            continue
        old = b & ~X.NEW[X.k0:]
        k_ = np.arange(X.k0, X.nd)
        ref_miss = ~has[k_ - 252] | ~has[k_ - 21]
        r = dict(pop=pn, group=gn, stock_days=int(b.sum()), industry_blank_now=(b & blank).sum() / b.sum(), next20_missing=gap[days][a].sum() / (20 * max(a.sum(), 1)),
                 mom_ref_missing=(old & ref_miss).sum() / max(old.sum(), 1), n_symbols=int(b.any(0).sum()), n_ended=int((b.any(0) & ended).sum()))
        m0 = kind(gn)
        z = [IND.get((k, j), "") == "" for k in recd if X.D[k] >= "20260928" for j in np.flatnonzero((REC[k] <= TOPN[pn]) & m0[k])]
        r["industry_blank_recorded"], r["recorded_stock_days"] = (np.mean(z) if z else np.nan), len(z)
        rows.append(r)
# 당일 결손: 앞 · 뒤 세션 기록에는 있고 그날 기록에만 없는 것(지금은 봉이 있는지)
lost = []
for a, k, b in zip(recd, recd[1:], recd[2:]):
    if b - a == 2:
        for j in np.flatnonzero((REC[a] <= 200) & (REC[b] < NONE) & (REC[k] == NONE)):
            lost.append((X.D[k], X.syms[j], TYPES[X.T[k, j]], int(REC[a, j]), bool(has[k, j]), bool(has[k - 252, j] and has[k - 21, j])))
gp = pd.DataFrame(rows)
gp.to_csv(OUT / "gaps.csv", index=False, encoding="utf-8", float_format="%.6f", lineterminator="\n")
log("\n업종 공백 · 시세 누락\n" + gp.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
log(f"\n실제 기록 상위 200 이던 종목이 하루만 빠진 것 {len(lost)}건(날짜 · 종목 · 종류 · 전날 순위 · 지금 그날 봉 있음 · 모멘텀 기준일 봉 있음): {lost}")
k = X.nd - 1
log("마지막 날 업종 공백(상위 200, 실제 기록): " + ", ".join(f"{X.syms[j]}({TYPES[X.T[k, j]]})" for j in np.flatnonzero(REC[k] <= 200) if not IND.get((k, j), "")))
# 첫 수집 때의 누락: 채워지지 않은 상태로 볼 수 있는 것은 마지막 날뿐이다. 지난 날은 '앞뒤 세션 점수에는 있고 그날만 없는' 비율로 어림한다(가드 경계를 오간 것도 섞인다)
f0 = has[k - 5:k].all(0) & X.G[k - 1]
log(f"마지막 날 {X.D[k]} 봉 없음(전날 가드 통과 · 앞 5일 봉 있음 중): " + " · ".join(f"{n} {int((f0 & kind(n)[k - 1] & ~has[k]).sum())}/{int((f0 & kind(n)[k - 1]).sum())}" for n in ("전체", *allg)))
num, den = {n: 0 for n in ("전체", *allg)}, {n: 0 for n in ("전체", *allg)}
for a, m_, b in zip(recd, recd[1:], recd[2:]):
    if b - a == 2:
        both = (REC[a] < NONE) & (REC[b] < NONE)
        for n in num:
            q = both & kind(n)[m_ if n in ("전체", "보통주", "ADR", "LP·MLP", "우선주·채권형", "우선주만", "채권형만", "펀드·ETN", "신탁 지분") else a]
            num[n] += int((q & (REC[m_] == NONE)).sum()); den[n] += int(q.sum())
log("실제 기록에서 하루만 점수가 빠진 비율(2026-07-13 ~): " + " · ".join(f"{n} {num[n]}/{den[n]} = {num[n] / max(den[n], 1):.2%}" for n in num))
# 사라진 종목(2026-07-13 뒤에만 보인다)
r0 = X.D.index("20260713")
u = X.G[r0:].any(0)
log("2026-07-13 뒤 가드를 통과한 적 있는 종목 중 시세가 끊긴 수: " + " · ".join(f"{n} {int((ended & (X.G[r0:] & m[r0:]).any(0)).sum())}/{int((X.G[r0:] & m[r0:]).any(0).sum())}" for n, m in allg.items()))
log(f"2026-07-13 전에 끊긴 가드 통과 종목 {int((X.G.any(0) & (last < r0)).sum())} (상장폐지가 자료에 없다 = 생존편향)")
LOG.close()
