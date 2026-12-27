# -*- coding: utf-8 -*-
"""m10_summary.py — 감지기별 한 줄 요약(summary_detectors.csv)과 보고서 표(마크다운)를 만든다."""
import sys
import numpy as np, pandas as pd
import m03_signals as G
sys.stdout.reconfigure(encoding="utf-8"); O = G.OUT
NM = dict(A01="VIX/VIX3M ≥ 1(역전)", A02="VIX9D/VIX ≥ 1", A03="VIX ≥ 30", A04="SPY 실현변동성 90% 분위↑", A05="HYG/LQD 20일 급락", A06="회사채 스프레드 20일 급등", A07="10년−3개월 < 0", A08="금리 역전 해소 직후", A09="10년 금리 20일 급등", A10="SPY 낙폭 ≤ −10%", A11="IWM 낙폭 ≤ −15%",
          A12="IWM/SPY 60일 약세", A13="SPY < 200일선", A14="200일선 하락", A15="섹터 9개 중 3개 이하만 200일선 위", A16="달러 60일 급등", A17="복합(5개 중 3개)", B01="VIX 역전 해소", B02="VIX 정점 뒤 25% 하락", B03="−10% 뒤 50일선 회복", B04="HYG/LQD 회복", B05="섹터 폭 급반전")
T = pd.read_csv(O / "22_detector_tests.csv").set_index(["y", "id"]); V = pd.read_csv(O / "28_overlay.csv"); V = V[V.cost_bp == 5].set_index("id"); H = pd.read_csv(O / "42_onset_summary.csv").set_index("id"); rows = []
for k in NM:
    r, t, v = T.loc[("R20", k)], T.loc[("T20", k)], T.loc[("V20", k)]
    rows.append(dict(id=k, name=NM[k], first=int(r["first"]), on_pct=r.pct, events=int(r.events), r20_on=r.mean_on, r20_off=r.mean_off, D_r20=r.D, D_lo=r.lo, D_hi=r.hi, p_daily=r.p_d, mde_pass=r.mde_pass, verdict_return=r.verdict, crash_on=t.mean_on, crash_off=t.mean_off, D_crash=t.D, crash_lo=t.lo, crash_hi=t.hi, Dvix=t.Dvix, Dvix_lo=t.vlo, Dvix_hi=t.vhi,
                     verdict_crash=t.verdict, D_vol=v.D, vol_lo=v.lo, vol_hi=v.hi, false_alarm60=1 - H.hit60[k], false_base60=1 - H.base60[k], overlay_skill=V.skill.get(k), overlay_lo=V.skill_lo.get(k), overlay_hi=V.skill_hi.get(k), overlay_dsharpe=V.dsharpe.get(k), overlay_mdd=V.det_mdd.get(k), const_mdd=V.const_mdd.get(k)))
S = pd.DataFrame(rows); S.to_csv(G.HERE / "summary_detectors.csv", index=False, encoding="utf-8-sig"); p = lambda x, d=1: f"{100 * x:+.{d}f}"
print("| id | 감지기 | 켜진 비율 · 사건 | 뒤 20일 수익 켜짐/꺼짐 | 차이 [95%] | 수익 판정 | 급락 확률 켜짐/꺼짐 | VIX 맞춘 차이 [95%] | 급락 판정 |\n|---|---|---|---|---|---|---|---|---|")
for _, r in S.iterrows():
    a = r.id[0] == "A"; print(f"| {r.id} | {r['name']} | {100 * r.on_pct:.0f}% · {r.events} | {p(r.r20_on)} / {p(r.r20_off)} | {p(r.D_r20)} [{p(r.D_lo)}, {p(r.D_hi)}] | {r.verdict_return} | " + (f"{100 * r.crash_on:.0f} / {100 * r.crash_off:.0f}% | " + ("해당 없음" if r.id == "A03" else f"{p(r.Dvix)} [{p(r.Dvix_lo)}, {p(r.Dvix_hi)}]") + f" | {r.verdict_crash} |" if a else "— | — | — |"))
