# -*- coding: utf-8 -*-
"""m06_extra.py — 보고서 검토에서 요청된 참고값(결과를 본 뒤 더한 것, 판정에 쓰지 않음, 수익 없음). → out/extra.txt
① 실제 기록에서 빠진 비율: 다시 계산한 순위에는 있는데 그날 score_daily 에 없는 종목(며칠 이어 빠진 것까지) ② 바로잡기 전 분류의 ADR 비중 ③ 우선주·채권형의 하루 수"""
import numpy as np

from lib_data import FIX, NONE, OUT, Data, ysym

X = Data(lambda *a: None)
REC, recd, _ = X.recorded()
f = open(OUT / "extra.txt", "w", encoding="utf-8", newline="\n")


def log(*a):
    print(*a)
    print(*a, file=f)


k = np.array(recd)
for n, m in (("보통주", X.T == 0), ("ADR", X.T == 1), ("우선주", X.T == 3), ("채권형", X.T == 4), ("펀드·ETN", X.T == 5), ("상위 200(전체)", X.rank <= 200), ("상위 50(전체)", X.rank <= 50)):
    a = (X.rank[k] < NONE) & m[k]
    b = a & (REC[k] == NONE)
    r = b.sum(1) / np.maximum(a.sum(1), 1)
    log(f"① {n}: 기록에 없음 {b.sum():,}/{a.sum():,} = {b.sum() / a.sum():.2%} · 하루 최대 {r.max():.0%}({X.D[k[r.argmax()]]}) · 10% 넘은 날 {(r > .1).sum()}/{len(k)}")
    if n == "우선주":
        log("   10% 넘은 날: " + " ".join(f"{X.D[i]}({q:.0%})" for i, q in zip(k, r) if q > .1))
        z = b & (r > .1)[:, None]
        log(f"   그 날들에 빠진 종목 중 지금 DB 에는 그날 봉이 있는 비율 {(~np.isnan(X.A[k]) & z).sum() / z.sum():.1%}")
T0 = X.T.copy()
for s, t in FIX.items():
    if t == 1 and s != "YPF" and ysym(s) in X.sj:
        T0[:, X.sj[ysym(s)]] = 0
d = np.arange(X.k0, X.nd)
for n in (50, 200):
    log(f"② 이름에 ADR 표기가 없는 43종목을 보통주로 두면 상위 {n} 의 ADR 비중 {((X.rank[d] <= n) & (T0[d] == 1)).sum(1).mean() / n:.2%} (바로잡은 뒤 {((X.rank[d] <= n) & (X.T[d] == 1)).sum(1).mean() / n:.2%})")
log("③ 가드 통과 우선주·채권형 하루 수(마지막 9일): " + " ".join(f"{X.D[i]} {int((X.G[i] & np.isin(X.T[i], (3, 4))).sum())}" for i in d[-9:]))
f.close()
