# -*- coding: utf-8 -*-
"""m05_verdict.py — SPEC §7 판정을 CSV 만 보고 기계적으로 매긴다. → out/verdict.csv"""
import pandas as pd

from lib_data import OUT

T, F, P, L, M = (pd.read_csv(OUT / f"{n}.csv") for n in ("types", "filters", "filter_placebo", "filter_loo", "mix"))
MARGIN = {20: 0.0020, 60: 0.0060}
F = F.merge(P[["N", "h", "widen"]], on=["N", "h"])
F["wlo"], F["whi"] = F.x_diff - F.widen * (F.x_diff - F.x_lo), F.x_diff + F.widen * (F.x_hi - F.x_diff)
F["wblo"] = F.x_diff - F.widen * (F.x_diff - F.x_blo)
rows = []
for g in ("ADR", "LP·MLP", "우선주·채권형", "상장 1년 미만", "거래대금 하위 10%"):
    m = M[M.view.str.startswith("다시") & (M.group == g)].set_index("pop").share
    t = T[(T["pop"] == "가드 통과") & (T.group == g) & (T.cut == "주")]
    f = F[F["filter"] == g]
    l = L[L.kept != "(없음)"]
    more = (t.L_lo > 0).all() and (t.L_slo > 0).all()
    c = {"지뢰 많음": more, "급등은 안 많음": (t.W_lo <= 0).all(), "초과수익 음": (t.xw_diff < 0).all() and (t.x_diff < 0).all() and (t.xw_hi < 0).any(),
         "빼면 나아짐": (f.x_diff > 0).all() and (f.xw_diff > 0).all() and (f.wblo > 0).any(), "빼면 지뢰 안 늘어남": (f.L_diff <= 0).all(), "한 종목에 안 기댐": g != "ADR" or (l.x_diff > 0).all()}
    if m["상위 50"] < 0.005 and m["상위 200"] < 0.005:
        v, why = "유지", "상위 목록에 없음 — 비중만으로 정해짐"
    elif all(c.values()):
        v, why = "채택 후보", ""
    elif all(r.whi < MARGIN[r.h] and r.wlo <= 0 for r in f.itertuples()):
        v, why = "유지", "빼도 목록 전체 수익이 뜻있게 달라지지 않음"
    elif (f.wlo > 0).any():
        v, why = "보류", "근거가 엇갈림"
    elif more and (t.W_lo > 0).all():
        v, why = "보류", "지뢰 · 급등이 둘 다 많음"
    else:
        v, why = "보류", "구간이 넓어 못 가름(표본 부족)"
    rows.append(dict(group=g, share50=m["상위 50"], share200=m["상위 200"], verdict=v, why=why, **c, max_whi20=f[f.h == 20].whi.max(), max_whi60=f[f.h == 60].whi.max(), max_wlo=f.wlo.max()))
V = pd.DataFrame(rows)
total = "채택 후보" if (V.verdict == "채택 후보").any() else "보류(표본 부족)" if (V.verdict == "보류").any() else "유지(건드리지 않음)"
V.to_csv(OUT / "verdict.csv", index=False, encoding="utf-8", float_format="%.5f", lineterminator="\n")
print(V.T.to_string(), "\n전체 결론:", total)
F.to_csv(OUT / "filters_widened.csv", index=False, encoding="utf-8", float_format="%.6f", lineterminator="\n")
