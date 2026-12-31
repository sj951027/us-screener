# -*- coding: utf-8 -*-
"""m01_events.py — 짝과 사건일 확정(수익 계산 없음) → out/groups.csv · events.csv"""
import pandas as pd

from lib_data import LEAD, NAMED, OUT, RULE_IND, Panel

X = Panel()
rows = []
for g in "AB":
    for kind, names in (("대장주", LEAD[g]), ("지정군", NAMED[g]), ("규칙군", X.rule_group(g))):
        for s in names:
            j = X.sj[s]
            rows.append((g, kind, s, X.ind.get(s), round(X.AMT[X.k0, j] / 1e6), int(X.G[X.k0:, j].sum()), X.nd - X.k0))
q = pd.DataFrame(rows, columns="군 구분 종목 업종 거래대금_백만달러_20240801 가드통과일 거래일".split())
q.to_csv(OUT / "groups.csv", index=False, encoding="utf-8")
print(q.to_string())
ev = []
for g in "AB":
    e = X.events(g)
    for t in range(X.k0, X.nd):
        if e[t]:
            who = [f"{s} {100 * (X.A[t, X.sj[s]] / X.A[t - 1, X.sj[s]] - 1):+.1f}%" for s in LEAD[g] if abs(X.A[t, X.sj[s]] / X.A[t - 1, X.sj[s]] - 1) >= 0.05]
            ev.append((g, X.D[t], {1: "상승", -1: "하락", 9: "양쪽(버림)"}[int(e[t])], " · ".join(who)))
ev = pd.DataFrame(ev, columns="군 신호일 방향 대장주".split())
ev.to_csv(OUT / "events.csv", index=False, encoding="utf-8")
print(ev.groupby(["군", "방향"]).신호일.agg(["size", lambda s: s.str[:6].nunique()]))
print("규칙군 업종", RULE_IND)
