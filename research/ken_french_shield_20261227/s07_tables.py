# -*- coding: utf-8 -*-
"""s07_tables.py — 보고서 표(마크다운)를 out/*.csv 에서 찍는다. 숫자를 손으로 옮기지 않기 위한 것."""
import sys
import pandas as pd
from s02_core import OUT
from s03_shield import SHN, KO
sys.stdout.reconfigure(encoding="utf-8"); C = pd.read_csv(OUT / "10_cells.csv").set_index(["panel", "X", "scope", "shield", "stat"]).sort_index(); L = pd.read_csv(OUT / "11_labels.csv").set_index(["panel", "X", "scope", "shield"]).sort_index(); X = pd.concat([pd.read_csv(OUT / f) for f in ("12_extra.csv", "25_extra.csv", "40_posthoc.csv")]).set_index("key")
p = lambda v: f"{v * 100:+.1f}"; pi = lambda r: f"{r.point * 100:+.1f} [{r.lo95 * 100:+.1f}, {r.hi95 * 100:+.1f}]"; x = lambda k: X.loc[k].point
print("### 주 판정"); print("| 판 | 방패 | M 급락 달 평균 [95%] | 평소 평균 | D 평소 대비 [95%] | G 시장 몫 뺌 [95%] | 이긴 비율 | 최악 | 메운 비율 | U 모멘텀이 크게 오른 달 | 판정 |\n|---|---|---|---|---|---|---|---|---|---|---|")
for pn in ("LS", "LO"):
    for s in SHN:
        g = C.loc[(pn, "HM", "nonbear", s)]; print(f"| {pn} | {KO[s]} | {pi(g.loc['M'])} | {p(g.loc['EF'].point)} | {pi(g.loc['D'])} | {pi(g.loc['G'])} | {g.loc['win'].point:.0%} | {p(g.loc['worst'].point)} | {g.loc['cover'].point:.0%} | {p(g.loc['U'].point)} | {L.loc[(pn, 'HM', 'nonbear', s)].label} |")
print("\n### 표준편차로 나눈 M (LS)", {KO[s]: round(C.loc[("LS", "HM", "nonbear", s, "M")].point / C.loc[("LS", "HM", "nonbear", s, "sdF")].point, 2) for s in SHN})
print("\n### T·c"); [print(pn, KO[s], pi(C.loc[(pn, "HM", "nonbear", s, "T")]), "c", f"{C.loc[(pn, 'HM', 'nonbear', s, 'c')].point:+.2f}", L.loc[(pn, "HM", "nonbear", s)].tags) for pn in ("LS", "LO") for s in SHN]
print("\n### 보조 이름"); print("| 판 · 방패 | HM 전체 | WML 비하락장 | WML 전체 |\n|---|---|---|---|")
for pn in ("LS", "LO"):
    for s in SHN: print(f"| {pn} {KO[s]} | " + " | ".join(f"{p(C.loc[(pn, a, b, s, 'M')].point)} {L.loc[(pn, a, b, s)].label}" for a, b in (("HM", "all"), ("WML", "nonbear"), ("WML", "all"))) + " |")
print("\n### 롱/숏"); print("| 요인 | 사는 쪽 − 나머지 시장 | 나머지 시장 − 파는 쪽 | 2026-07 사는/파는 | 2026-10 |\n|---|---|---|---|---|")
for s in ("VAL", "PROF", "INV", "LVOL"): print(f"| {KO[s]} | {pi(X.loc[f'leg|{s}|long-Mx|M'])} | {pi(X.loc[f'leg|{s}|Mx-short|M'])} | {p(x(f'leg|{s}|long-Mx|202607'))} / {p(x(f'leg|{s}|Mx-short|202607'))} | {p(x(f'leg|{s}|long-Mx|202610'))} / {p(x(f'leg|{s}|Mx-short|202610'))} |")
print("\n### 2026"); print("| | " + " | ".join(f"{a} {b}" for a in ("LS",) for b in map(KO.get, SHN)) + " | " + " | ".join(f"LO {KO[s]}(총수익)" for s in SHN) + " |")
for m in ("202607", "202608", "202609", "202610"): print(f"| {m} | " + " | ".join(f"{p(x(f'm{m}|LS|{s}'))} ({x(f'rank{m}|LS|{s}'):.0f}위)" for s in SHN) + " | " + " | ".join(f"{p(x(f'm{m}|LO|{s}'))} ({p(x(f'abs|{s}|{m}'))})" for s in SHN) + f" | Hi {p(x(f'abs|MOM|{m}'))} Mkt {p(x(f'abs|Mkt|{m}'))} Mx {p(x(f'abs|Mx|{m}'))} |")
print("\n### 닮은 달 · 2013~ · 크기별 · 앞 구간")
for pn in ("LS", "LO"):
    for s in SHN: print(pn, KO[s], "| 닮은44 M", pi(X.loc[f"quietEx2|{pn}|{s}|M"]), "D", pi(X.loc[f"quietEx2|{pn}|{s}|D"]), f"승률 {x(f'quietEx2|{pn}|{s}|win'):.0%}", "| 2013~ M", pi(X.loc[f"y2013|{pn}|{s}|M"]), "| 앞/뒷반 D", p(x(f"H1|{pn}|{s}|D")), p(x(f"H2|{pn}|{s}|D")), "| −8이하", p(x(f"size|{pn}|{s}|c:<=-8")), "양수", int(x(f"size|{pn}|{s}|c:<=-8|pos/n")), "/11 | 2025까지 M", p(x(f"to2025|{pn}|{s}|M")), "| 과거1년 이김/짐", p(x(f"past|{pn}|{s}|up")), p(x(f"past|{pn}|{s}|down")), "| 상위5", f"{x(f'top5share|{pn}|{s}'):.0%}")
[print(k, pi(X.loc[k])) for k in X.index if k.startswith("early|") and k.split("|")[-1] in ("M", "D")]; [print("abs", s, pi(X.loc[f"abs|{s}|M"]), f"{x(f'abs|{s}|win'):.0%}") for s in ["MOM", "Mkt", "Mx"] + SHN]; print("N", pi(X.loc["N|HM|nonbear|M"]))
M = pd.read_csv(OUT / "20_metrics.csv"); I = pd.read_csv(OUT / "21_ci.csv").set_index(["panel", "rule", "period", "metric"]).sort_index(); B = pd.read_csv(OUT / "23_labels.csv").set_index(["panel", "rule"]); P = pd.read_csv(OUT / "22_path_ci.csv").set_index(["panel", "rule", "metric"]).sort_index(); f2 = lambda r: f"{r.point:+.2f} [{r.lo95:+.2f}, {r.hi95:+.2f}]"
NM = {"R1": "50/50 가치", "R2": "50/50 수익성", "R3": "50/50 투자", "R4": "50/50 소형", "R5": "50/50 저변동", "R6": "모멘텀 50 + 셋", "R7": "넷 동일가중", "R8": "넷 역변동성", "R9": "넷 최소분산"}
for pn in ("LO", "LS"):
    print("\n### 섞기", pn); print("| 규칙 | 연수익 | 변동성 | 샤프 | 최대낙폭 | 칼마 | 최악 1/3/12개월 | 최악 5% 달 | ΔS0 [95%] | ΔS1 [95%] | 앞반/뒷반 ΔS0 | 2013~ ΔS0 [95%] | 판정 |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    g = lambda ru, pe, co: M[(M.panel == pn) & (M.rule == ru) & (M.period == pe) & (M.freq == "M") & (M.cost == co)].set_index("metric").point
    for ru in ["C0_fixed", "Mkt_fixed", "C0_dyn", "Mkt_dyn"] + list(NM):
        if pn == "LS" and ru[:3] == "Mkt": continue
        a = g(ru, "all", 25 if ru in NM else 0); t = f"| {NM.get(ru, ru)} | {a.ann:.1%} | {a.vol:.1%} | {a.sharpe:.2f} | {a.mdd:.0%} | {a.calmar:.2f} | {a.worst1:.0%} / {a.worst3:.0%} / {a.worst12:.0%} | {a.es5:.1%} |"
        print(t + (f" {f2(I.loc[(pn, ru, 'all', 'dS0')])} | {f2(I.loc[(pn, ru, 'all', 'dS1')])} | {g(ru, 'H1', 25).dS0:+.2f} / {g(ru, 'H2', 25).dS0:+.2f} | {f2(I.loc[(pn, ru, 'y2013', 'dS0')])} | {B.loc[(pn, ru)].label} |" if ru in NM else " | | | | |"))
    print("\n낙폭 차"); [print(NM[r], "| MDD", pi(P.loc[(pn, r, "d_mdd")]), "| 변동성 맞춘 MDD", pi(P.loc[(pn, r, "vm_mdd")]), "| ES5", pi(P.loc[(pn, r, "d_es5")]), "| 맞춘 ES5", pi(P.loc[(pn, r, "vm_es5")]), "| 버팀 몫", pi(I.loc[(pn, r, "all", "cushion")])) for r in NM]
print("\n고정 대 동적", {k: f2(I.loc[(k[0], k[1], "all", "dSharpe")]) for k in [(a, b) for a in ("LO", "LS") for b in ("R8-R7", "R9-R7")]}); print("dIR", {k: f2(X.loc[k]) for k in X.index if k.startswith("dIR") and k.split("|")[2] in ("all", "H2", "y2013")}); print("Tcost", {k: round(x(k), 2) for k in X.index if k.startswith("Tcost|LO")})
print("\n### 비용×되맞춤 ΔS0 (LO)"); q = M[(M.panel == "LO") & (M.period == "all") & (M.metric == "dS0")]; print(q.pivot_table(index="rule", columns=["freq", "cost"], values="point").round(3).to_string()); q = q.pivot_table(index="rule", columns=["freq", "cost"], values="point"); print("규칙별 최대−최소", (q.max(axis=1) - q.min(axis=1)).round(3).to_dict())
