# -*- coding: utf-8 -*-
"""k04_compare.py — 본 계산(k03)과 블라인드 재계산(r01 · r02) 대조. 점추정 1e-6, CI 끝값은 표준오차의 10%."""
import sys
import numpy as np, pandas as pd
import k02_core as K
sys.stdout.reconfigure(encoding="utf-8"); O = K.OUT; rows = []; rd = lambda f: pd.read_csv(O / f)


def cmp(nm, a, b, tol=1e-6, se=None):
    a, b = np.asarray(a, float), np.asarray(b, float); e = np.abs(a - b) / (1 if se is None else np.asarray(se, float)); ok = (np.isnan(a) & np.isnan(b)) | (e < (tol if se is None else .1)); rows.append((nm, len(a), int(ok.sum()), float(np.nanmax(np.r_[0, e])), "점추정" if se is None else "CI/표준오차"))


m = rd("11_cells.csv"); r = rd("50_re_cells.csv"); mk = ["≤−5%", "−5~0", "0~+5", ">+5%", "모두"]; r["bucket"] = r.bucket.map(dict(zip(sorted(r.bucket.unique(), key=lambda s: ["<=-5%", "-5~0%", "-5~0", "0~5%", "0~+5%", "0~5", "0~+5", ">+5%", ">5%"].index(s) if s in ["<=-5%", "-5~0%", "-5~0", "0~5%", "0~+5%", "0~5", "0~+5", ">+5%", ">5%"] else 99), mk))); print("구간 이름 대응", r.bucket.unique()); r["period"] = r.period.where(~r.period.str.startswith("1990"), "1990~2026")
j = m.merge(r, on=["period", "B", "bucket"], suffixes=("", "_r")); se = lambda lo, hi: (hi - lo) / 3.92
print("칸", len(j)); cmp("칸: n", j.n, j.n_r); cmp("칸: WML 평균", j.wml, j.WML_mean); cmp("칸: HM 평균", j.hm, j.HM_mean); cmp("칸: 크래시 비율", j.crash, j.crash_WML10); cmp("칸: 최악", j.worst, j.worst_WML); cmp("칸: WML CI", j.wlo, j.WML_lo, se=se(j.wlo, j.whi)); cmp("칸: WML CI 위", j.whi, j.WML_hi, se=se(j.wlo, j.whi)); cmp("칸: HM CI", j.hlo, j.HM_lo, se=se(j.hlo, j.hhi))
m, r = rd("12_regression.csv"), rd("51_re_regression.csv"); m = m[m.period == "전체"].reset_index(drop=True); cmp("회귀 계수", m.est, r.estimate[:10], 1e-5); cmp("회귀 CI", m.lo, r.lo[:10], se=se(m.lo, m.hi)); cmp("회귀 CI 위", m.hi, r.hi[:10], se=se(m.lo, m.hi))
m, r = rd("10_freq.csv"), rd("52_re_freq.csv"); print(list(r.period)); r = r.iloc[[list(r.period).index(p) if p in list(r.period) else i for i, p in enumerate(m.period)]]
for a, b in (("n", "n"), ("wml", "WML_mean"), ("hm", "HM_mean"), ("wml_le10", "WML_le10"), ("wml_le20", "WML_le20"), ("hm_le5", "HM_le5"), ("hm_le10", "HM_le10"), ("alt_le10", "ref_HiLo_le10")):
    cmp("빈도: " + a, m[a], r[b])
m, r = rd("20_signals.csv"), rd("53_re_signals.csv"); m = m[m.signal.isin([f"S{i}" for i in range(1, 11)])].copy(); m["k"] = m.groupby("signal").cumcount(); r["k"] = r.groupby("signal").cumcount(); j = m.merge(r, on=["signal", "k"], suffixes=("", "_r")); print("신호", len(j), sorted(zip(j.y, j.Y))[::10])
for c in ("n", "on", "D", "recall", "precision", "base"):
    cmp("신호: " + c, j[c], j[c + "_r"])
for c in ("lo", "hi", "blo", "bhi"):
    cmp("신호: " + c, j[c], j[c + "_r"], se=se(j.lo, j.hi))
m, r = rd("15_Z_summary.csv"), rd("54_re_Z.csv"); m["w"] = m.weight.map({"동일가중": "EW", "가치가중": "VW"}); m["p"] = m.period.str.replace("~", "-"); r["p"] = r.period.str.replace("~", "-"); j = m.merge(r, left_on=["w", "p", "thr"], right_on=["weighting", "p", "threshold"], suffixes=("", "_r")); print("Z", len(j)); cmp("Z: 비율", j.share, j.share_r); cmp("Z: 사례", j.cases, j.cases_r)
j = rd("30_rules.csv").merge(rd("55_re_rules.csv"), on=["X", "rule"], suffixes=("", "_r"))
for c in ("first", "n", "mean_w", "sharpe", "sharpe_p0", "dS", "alpha", "H1", "H2", "pre90", "post90", "min_leave60", "drop_two", "dropped_months", "dES5", "mdd_volmatched", "worst_volmatched", "A", "spells", "dS_T075"):
    cmp("규칙: " + c, j[c], j[c + "_r"])
for c in ("lo", "hi", "blo", "bhi"):
    cmp("규칙: " + c, j[c], j[c + "_r"], se=se(j.lo, j.hi))
cmp("규칙: dES5 lo", j.dES5_lo, j.dES5_lo_r, se=se(j.dES5_lo, j.dES5_hi)); d = (j.p_volA - j.p_volA_r).abs(); rows.append(("규칙: p_vol(A) (난수) 차", len(d), int((d < .03).sum()), d.max(), "0.03 안")); d = (j.p_volD - j.p_volD_r).abs(); rows.append(("규칙: p_vol(Δ) (난수) 차", len(d), int((d < .03).sum()), d.max(), "0.03 안")); print("판정 같음", (j.verdict == j.verdict_r).sum(), "/", len(j)); print(j[j.verdict != j.verdict_r][["X", "rule", "verdict", "verdict_r"]])
j = rd("31_costs.csv").merge(rd("56_re_costs.csv"), on=["X", "rule", "cost_bp", "T"], suffixes=("", "_r")); cmp("비용표: ΔSharpe", j.dS, j.dS_r); cmp("비용표: 연수익", j.ann_mean, j.ann_mean_r)
j = rd("32_on_top_of_P1.csv").merge(rd("57_re_combo.csv"), on=["X", "rule"], suffixes=("", "_r")); cmp("P1 위 스위치", j.dS, j.dS_r)
R = pd.DataFrame(rows, columns="항목 개수 맞음 최대차 기준".split()); R.to_csv(O / "60_compare.csv", index=False, encoding="utf-8-sig"); print(R[R.개수 != R.맞음].to_string()); print("전부 맞은 항목", (R.개수 == R.맞음).sum(), "/", len(R))
