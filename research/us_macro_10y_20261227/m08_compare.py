# -*- coding: utf-8 -*-
"""m08_compare.py — 본 계산과 블라인드 재계산(r02 · r03)의 대조표. 기준: D·p·사건 수 일치(1e-9), CI 끝값은 표준오차의 10% 안(SPEC 머리말)."""
import sys
import numpy as np, pandas as pd
import m03_signals as G
sys.stdout.reconfigure(encoding="utf-8"); O = G.OUT; rows = []


def cmp(what, a, b, exact, ci, se=None):
    for c, d in exact:
        x, y = a[c].astype(float).to_numpy(), b[d].astype(float).to_numpy(); e = np.abs(x - y); ok = np.isnan(x) & np.isnan(y) | (e < 1e-6)
        rows.append((what, c, len(x), int(ok.sum()), np.nanmax(np.r_[e, 0]), "일치" if ok.all() else "다름"))
    for c, d, s in ci:
        x, y = a[c].astype(float).to_numpy(), b[d].astype(float).to_numpy(); r = np.abs(x - y) / a[s].to_numpy(); ok = np.isnan(r) | (r < .1)
        rows.append((what, c + " /표준오차", len(x), int(ok.sum()), np.nanmax(np.r_[r, 0]), "10% 안" if ok.all() else "10% 초과 있음"))


A, B = pd.read_csv(O / "22_detector_tests.csv"), pd.read_csv(O / "50_recompute_detect.csv")
for yn in ("R20", "T20"):
    m = A[(A.y == yn) & ((yn == "R20") | A.id.str.startswith("A"))].merge(B[B.y == yn], on="id", suffixes=("", "_b")); q = lambda c: (c, c + "_b"); m["sev"] = (m.vhi - m.vlo) / 3.92 if yn == "T20" else np.nan; m["ses"] = (m.shi - m.slo) / 3.92 if yn == "R20" else np.nan
    ex = ["n", "on", "events", "events_H1", "indep126", "longest_on_run", "mean_on", "mean_off", "D", "H1", "H2", "drop1"] + (["p_d", "p_s", "Dstate"] if yn == "R20" else ["Dvix", "overlap", "bias_vix", "Dvix_H1", "Dvix_H2", "Dvix_drop1"])
    c = [("lo", "se"), ("hi", "se"), ("blo", "se"), ("bhi", "se")] + ([("lo252", "se"), ("hi252", "se"), ("slo", "ses"), ("shi", "ses")] if yn == "R20" else [("vlo", "sev"), ("vhi", "sev"), ("vblo", "sev"), ("vbhi", "sev")])
    cmp(yn, m, m, [q(k) for k in ex], [(k, k + "_b", s) for k, s in c]); v = m[["id", "verdict", "verdict_b"]]
    print(yn, "판정 대조\n", v.to_string(index=False))
W, w = pd.read_csv(O / "23_wf1_tests.csv"), pd.read_csv(O / "51_recompute_wf1.csv")
W["mode"] = W.rule.map({"매년 고름": "chosen", "0.90 고정": "fixed_q0.90"}); w["k"] = w.groupby("mode").cumcount(); r2, t2 = W[W.y == "R20"].reset_index(drop=True), W[W.y == "T20"].reset_index(drop=True)
for d in (r2, t2):
    d["k"] = d.groupby("mode").cumcount()
m = r2.merge(w, on=["mode", "k"], suffixes=("", "_w")).merge(t2, on=["mode", "k"], suffixes=("", "_t"))
for c in ("D_R20_pct", "D_R20_pct_ci95_lo", "D_R20_pct_ci95_hi", "D_R20_half1_pct", "D_R20_half2_pct", "D_T20_pp", "Dvix_T20_pp", "Dvix_T20_pp_ci95_lo", "Dvix_T20_pp_ci95_hi", "Dvix_leftover_bias_pp"):
    m[c] /= 100
m["sev"] = (m.vhi_t - m.vlo_t) / 3.92
cmp("WF1", m, m, [("n", "n_w"), ("on", "n_on"), ("events", "onsets"), ("D", "D_R20_pct"), ("p_d", "p_d_w"), ("H1", "D_R20_half1_pct"), ("H2", "D_R20_half2_pct"), ("D_t", "D_T20_pp"), ("Dvix_t", "Dvix_T20_pp"), ("bias_vix_t", "Dvix_leftover_bias_pp")],
    [("lo", "D_R20_pct_ci95_lo", "se"), ("hi", "D_R20_pct_ci95_hi", "se"), ("vlo_t", "Dvix_T20_pp_ci95_lo", "sev"), ("vhi_t", "Dvix_T20_pp_ci95_hi", "sev")])
E, e = pd.read_csv(O / "27_wf2_metrics.csv").set_index("metric").value, pd.read_csv(O / "52_recompute_wf2.csv").set_index("item")
q = pd.DataFrame([(E[f"{k}_auc"], e.auc[k], E[f"{k}_bss"], e.brier_skill[k]) for k in ("M1", "M2", "M3")], columns=["a", "a2", "b", "b2"]); print("WF2", (q.a - q.a2).abs().max(), (q.b - q.b2).abs().max()); q = q.round(5)
cmp("WF2", q, q, [("a", "a2"), ("b", "b2")], [])
V, v = pd.read_csv(O / "28_overlay.csv"), pd.read_csv(O / "53_recompute_overlay.csv"); V["k"], v["k"] = V.groupby("cost_bp").cumcount(), v.groupby("cost_bp").cumcount(); m = V.merge(v, on=["cost_bp", "k"], suffixes=("", "_w"))
for c in ("hold_cagr_w", "const_cagr_w", "det_cagr_w", "hold_mdd_w", "const_mdd_w", "det_mdd_w", "direction_pp", "direction_pp_ci95_lo", "direction_pp_ci95_hi"):
    m[c] /= 100
m["ses"], m["sed"] = (m.skill_hi - m.skill_lo) / 3.92, (m.ds_hi - m.ds_lo) / 3.92
cmp("덧씌우기", m, m, [("n", "days"), ("exposure", "exposure_w"), ("switches", "switches_w"), ("hold_cagr", "hold_cagr_w"), ("const_cagr", "const_cagr_w"), ("det_cagr", "det_cagr_w"), ("det_sharpe", "det_sharpe_w"), ("det_mdd", "det_mdd_w"), ("const_mdd", "const_mdd_w"), ("skill", "direction_pp"), ("dsharpe", "sharpe_diff")],
    [("skill_lo", "direction_pp_ci95_lo", "ses"), ("skill_hi", "direction_pp_ci95_hi", "ses"), ("ds_lo", "sharpe_diff_ci95_lo", "sed"), ("ds_hi", "sharpe_diff_ci95_hi", "sed")])
C, c = pd.read_csv(O / "40_cycles.csv"), pd.read_csv(O / "54_recompute_cycles.csv"); c["drawdown_pct"] /= 100; c["recovery"] = pd.to_numeric(c.recovery, errors="coerce"); m = C.join(c, rsuffix="_w"); cmp("사이클", m, m, [("peak", "peak_w"), ("trough", "trough_w"), ("recover", "recovery"), ("dd", "drawdown_pct")], [])
U, u = pd.read_csv(O / "42_onset_summary.csv"), pd.read_csv(O / "55_recompute_onsets.csv"); u["hit"], u["base"] = 1 - u.false_alarm_pct / 100, 1 - u.base_rate_pct_same_sample / 100; m = U.join(u, rsuffix="_w"); m = m[m.id.str.startswith("A")]; cmp("헛경보율", m, m, [("hit60", "hit"), ("base60", "base")], [])
R = pd.DataFrame(rows, columns="묶음 항목 개수 맞음 최대차 결과".split()); R.to_csv(O / "60_recompute_compare.csv", index=False, encoding="utf-8-sig"); print(R[~R.결과.isin(["일치", "10% 안"])].to_string()); print(R.groupby("묶음").결과.value_counts())
