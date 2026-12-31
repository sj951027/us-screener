# -*- coding: utf-8 -*-
"""m04_tables.py — REPORT.md 표를 CSV 에서 그대로 뽑는다(새 계산 없음) → out/tables.md"""
import pandas as pd

from lib_data import OUT

T, V = pd.read_csv(OUT / "main.csv"), pd.read_csv(OUT / "verdict.csv")
f = lambda x: f"{x:+.2f}".replace("-", "−")
b = lambda p, l, h: f"{f(p)} [{f(l)}, {f(h)}]"
o = []
for g, tr in V.groupby(["군", "거래"], sort=False).groups:
    o += [f"\n### {g} {tr}\n", "| 보유 | n (달) | 비용 0.20% 뺀 초과 [95%] | 비용 0.50% 뺀 초과 [95%] | 사건 없던 날에 샀을 때(비용 전) | 평소 대비 [95%] | 깨끗한 평소 대비 [95%] |", "|---|---|---|---|---|---|---|"]
    for r in V[(V.군 == g) & (V.거래 == tr)].itertuples():
        m = T[(T.진입 == "open") & (T.구분 == "지정군") & (T.군 == g) & (T.보유 == r.보유) & (T.방향 == ("상승" if "상승" in tr else "하락"))].iloc[0]
        s = -1 if "공매도" in tr else 1
        o.append(f"| {r.보유}일 | {r.n:.0f} ({r.달:.0f}) | {b(r.순초과_02, r.하, r.상)} | {b(r.순초과_05, r.하 - .3, r.상 - .3)} | {f(s * m.평소)} | {b(r.평소대비, r.d하, r.d상)} | {b(r.깨끗한평소대비, r.c하, r.c상)} |")
o += ["\n### 규칙군 · 종가 진입\n", "| 군 · 방향 | 보유 | 규칙군 시가 진입: 0.20% 뺀 초과 | 평소 대비 [95%] | 지정군 종가 진입: 0.20% 뺀 초과 | 평소 대비 [95%] |", "|---|---|---|---|---|---|"]
for g in "AB":
    for s in ("상승", "하락"):
        for h in (1, 3, 5, 10):
            p, q = (T[(T.진입 == e) & (T.구분 == k) & (T.군 == g) & (T.보유 == h) & (T.방향 == s)].iloc[0] for e, k in (("open", "규칙군"), ("close", "지정군")))
            o.append(f"| {g} {s} | {h}일 | {f(p.x - .2)} | {b(p.d, p.d_wlo, p.d_whi)} | {f(q.x - .2)} | {b(q.d, q.d_wlo, q.d_whi)} |")
(OUT / "tables.md").write_text("\n".join(o) + "\n", encoding="utf-8")
print("\n".join(o))
