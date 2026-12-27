# -*- coding: utf-8 -*-
"""k06_tables.py — 보고서용 표를 out/ 의 CSV 에서 만든다."""
import sys
import pandas as pd, k02_core as K
sys.stdout.reconfigure(encoding="utf-8"); O = K.OUT; f = lambda x, d=1: f"{100 * x:+.{d}f}".replace("-", "−"); g = lambda x, d=2: f"{x:+.{d}f}".replace("-", "−")
NM = dict(P1="변동성 맞춤", P2="동적(D&M 단순판)", P3="하락장이면 끔", P4="하락장+고변동이면 끔", P5="200일선 아래면 끔", P6="자기 변동성 높으면 끔", P7="하락장 반등 시작하면 끔", P8="VIX ≥ 30 이면 끔(1990~)", P9="VIX 정점 뒤 끔(1990~)", P10="VIX 역전이면 끔(2007-12~)")
R = pd.read_csv(O / "30_rules.csv")
for X in ("WML", "HM"):
    print(f"\n| {X} 규칙 | 샤프 고정 → 규칙 | ΔSharpe [95%] | 보정 구간 | 앞반 / 뒤반 | 판정 | 크래시 달 비중 − 평균 (변동성만의 몫) | p_vol(A) |\n|---|---|---|---|---|---|---|---|")
    for _, r in R[R["X"] == X].iterrows():
        print(f"| {r.rule} {NM[r.rule]} | {r.sharpe_p0:.2f} → {r.sharpe:.2f} | {g(r.dS)} [{g(r.lo)}, {g(r.hi)}] | [{g(r.blo)}, {g(r.bhi)}] | {g(r.H1)} / {g(r.H2)} | {'**' + r.verdict + '**' if r.verdict in ('통과', '후보') else r.verdict} | {g(r.A)} ({g(r.A_null)}) | {r.p_volA:.2f} |")
C = pd.read_csv(O / "11_cells.csv"); C = C[C.period == "전체"]; print("\n| 직전 24개월 | 그달 시장 | 개월 | WML 평균 [95%] | 상위 − 시장 [95%] | 상위 자체 | WML ≤ −10% 비율 | 최악 WML |\n|---|---|---|---|---|---|---|---|")
for _, r in C.iterrows():
    print(f"| {'하락장' if r.B else '하락장 아님'} | {r.bucket}{'' if r.bucket == '모두' else '%' if not r.bucket.endswith('%') else ''} | {r.n} | {f(r.wml)} [{f(r.wlo)}, {f(r.whi)}] | {f(r.hm)} [{f(r.hlo)}, {f(r.hhi)}] | {f(r.hi)} | {100 * r.crash:.0f}% | {f(r.worst, 0)} |")
S = pd.read_csv(O / "20_signals.csv"); print("\n신호표"); w = S[S.y == "WML"].set_index("signal"); c = S[S.y == "WML≤−10%"].set_index("signal")
for k in [f"S{i}" for i in range(1, 11)]:
    print(f"| {k} | {100 * w.on[k] / w.n[k]:.0f}% · {w.spells[k]} | {f(w.mean_on[k])} / {f(w.mean_off[k])} | {f(w.D[k])} [{f(w.lo[k])}, {f(w.hi[k])}] | {100 * c.recall[k]:.0f}% | {100 * c.precision[k]:.0f}% / {100 * c.base[k]:.0f}% |")
