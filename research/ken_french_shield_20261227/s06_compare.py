# -*- coding: utf-8 -*-
"""s06_compare.py — 본 계산과 독립 재계산(r01 · r02) 대조 → out/60_compare.csv. 점추정 1e-6, CI 끝값은 표준오차의 10%."""
import sys
import numpy as np, pandas as pd
from s02_core import OUT
sys.stdout.reconfigure(encoding="utf-8"); rd = lambda f: pd.read_csv(OUT / f); rows = []


def cmp(name, a, b, keys, ci=("lo95", "hi95", "loB", "hiB"), sd=None):
    m = a.merge(b, on=keys, suffixes=("_s", "_r")); e = (m.point_s - m.point_r).abs(); n_ci = bad_ci = 0; mx = 0.
    for q in ci:
        if q + "_s" in m and q + "_r" in m:
            s = m[sd] if sd else (m.hi95_s - m.lo95_s) / 3.92; d = ((m[q + "_s"] - m[q + "_r"]).abs() / s).dropna(); d = d[np.isfinite(d)]; n_ci += len(d); bad_ci += int((d > .1).sum()); mx = max(mx, d.max() if len(d) else 0)
    rows.append(dict(table=name, matched=len(m), only_recompute=len(b) - len(m), point_mismatch=int((e > 1e-6).sum()), max_point_diff=e.max(), ci_checked=n_ci, ci_mismatch=bad_ci, max_ci_diff_se=mx)); bad = m[e > 1e-6]; return bad


b1 = cmp("A 칸(10 vs r01_cells)", rd("10_cells.csv"), rd("r01_cells.csv"), ["panel", "X", "scope", "shield", "stat"])
x, y = rd("12_extra.csv"), rd("r01_extra.csv"); y["key"] = y.key.str.replace(r"^(H1|H2)\|(LS|LO)\|HM\|nonbear\|", r"\1|\2|", regex=True); b2 = cmp("A 덧붙임(12 vs r01_extra)", x, y, ["key"]); miss = sorted(set(y.key) - set(x.key)); print("재계산에만 있는 키", len(miss), miss[:12])
m1, m2 = rd("20_metrics.csv"), rd("r02_metrics.csv"); K = ["panel", "rule", "freq", "cost", "period", "metric"]; b3 = cmp("B 지표(20 vs r02_metrics)", m1, m2, K)
b4 = cmp("B 구간(21 vs r02_ci)", rd("21_ci.csv"), rd("r02_ci.csv"), ["panel", "rule", "period", "metric"]); b5 = cmp("B 경로 구간(22 vs r02_path)", rd("22_path_ci.csv"), rd("r02_path_ci.csv"), ["panel", "rule", "metric"]); b6 = cmp("B 덧붙임(25 vs r02_extra)", rd("25_extra.csv"), rd("r02_extra.csv"), ["key"])
l1, l2 = rd("11_labels.csv"), rd("r01_labels.csv"); j = l1.merge(l2, on=["panel", "X", "scope", "shield"]); d = j[j.label_no_x != j.label_no_y]; rows.append(dict(table="A 이름 40칸", matched=len(j), point_mismatch=len(d))); print(d[["panel", "X", "scope", "shield", "label_no_x", "label_no_y"]].to_string() if len(d) else "A 이름 전부 일치")
l1, l2 = rd("23_labels.csv"), rd("r02_labels.csv"); j = l1.merge(l2, on=["panel", "rule"]); d = j[(j.label_no_x != j.label_no_y) | (j.stable_x != j.stable_y)]; rows.append(dict(table="B 이름 18개", matched=len(j), point_mismatch=len(d))); print(d.to_string() if len(d) else "B 이름 전부 일치")
R = pd.DataFrame(rows); R.to_csv(OUT / "60_compare.csv", index=False, encoding="utf-8-sig"); print(R.to_string())
for b in (b1, b2, b3, b4, b5, b6):
    if len(b): print(b.head(30).to_string())
