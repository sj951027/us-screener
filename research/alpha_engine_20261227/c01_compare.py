# -*- coding: utf-8 -*-
"""c01_compare.py — 파일럿 실측(s01_pilot.py)과 독립 재계산(r01_recompute.py) 대조.

읽기: out/p_cells.csv, out/r_cells.csv, out/p_events_P1.csv, out/r_events_P1.csv,
      out/p_monthly.csv, out/r_monthly.csv
쓰기: out/c_compare.csv (cell, stat, main, recompute, abs_diff, match, kind)
      out/c_events_diff.csv ((종목, 진입일) 집합의 차와 사건별 값 차이)
기준: SPEC.md 머리말 — 점추정 · 구간 끝값 모두 1e-9.
DB 는 열지 않는다. 수익을 다시 계산하지 않는다(두 출력 파일만 견준다).
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
TOL = 1e-9

# SPEC §8 의 통계량 이름
CELL_STATS = (
    "n_events, n_months, dropped_months, M_raw, M_win, M10_win, ME_win, pooled_raw, pooled_win, "
    "hit_raw, median_raw, spx_raw, ci95_lo_win, ci95_hi_win, bonf_lo_win, bonf_hi_win, ci95_lo_raw, "
    "ci95_hi_raw, ci95_lo_M10_win, ci95_hi_M10_win, ci95_lo_ME_win, ci95_hi_ME_win, b1_lo_win, "
    "b1_hi_win, b6_lo_win, b6_hi_win, yr2324_win, yr2025_win, yr2026_win, ac1_win"
).replace(" ", "").split(",")
DIFF_STATS = "diff_win, diff_raw, d95_lo_win, d95_hi_win, dbonf_lo_win, dbonf_hi_win, n_months".replace(" ", "").split(",")


def rd(name):
    return pd.read_csv(os.path.join(OUT, name), dtype=str, keep_default_na=False, encoding="utf-8-sig")


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cmp_val(a, b):
    """(abs_diff, match) — 둘 다 숫자면 1e-9, 아니면 문자열 그대로."""
    if a is None or b is None:
        return (np.nan, False)
    fa, fb = num(a), num(b)
    if fa is not None and fb is not None:
        d = abs(fa - fb)
        return (d, bool(d <= TOL))
    return (np.nan, str(a).strip() == str(b).strip())


def main():
    rows = []

    # ---------- 1. 사건 집합 ----------
    pe = rd("p_events_P1.csv")
    re_ = rd("r_events_P1.csv")
    for df in (pe, re_):
        df["symbol"] = df["symbol"].str.strip()
        df["entry"] = df["entry"].str.strip()
    kp = set(zip(pe["symbol"], pe["entry"]))
    kr = set(zip(re_["symbol"], re_["entry"]))
    only_p = sorted(kp - kr)
    only_r = sorted(kr - kp)
    both = sorted(kp & kr)
    dup_p = int(pe.duplicated(["symbol", "entry"]).sum())
    dup_r = int(re_.duplicated(["symbol", "entry"]).sum())
    print(f"[사건 집합 P1] 실측 {len(pe)}행(고유 {len(kp)}, 중복 {dup_p}) · 재계산 {len(re_)}행(고유 {len(kr)}, 중복 {dup_r})")
    print(f"  양쪽 {len(both)} · 실측에만 {len(only_p)} · 재계산에만 {len(only_r)}")
    print(f"  실측에만 예: {only_p[:5]}")
    print(f"  재계산에만 예: {only_r[:5]}")
    for nm, a, b in [("n_event_rows", len(pe), len(re_)), ("n_event_keys", len(kp), len(kr)),
                     ("only_in_main", len(only_p), 0), ("only_in_recompute", 0, len(only_r))]:
        d, m = cmp_val(a, b)
        rows.append(("P1|events", nm, a, b, d, m, "event_set"))

    # 사건별 값(같은 이름 열) — 최대 절대 차이
    ev_rows = [("only_main", s, e, "", "", "", "") for s, e in only_p] + \
              [("only_recompute", s, e, "", "", "", "") for s, e in only_r]
    pi = pe.drop_duplicates(["symbol", "entry"]).set_index(["symbol", "entry"])
    ri = re_.drop_duplicates(["symbol", "entry"]).set_index(["symbol", "entry"])
    common_cols = [c for c in pi.columns if c in ri.columns]
    idx = pd.MultiIndex.from_tuples(both, names=["symbol", "entry"])
    for c in common_cols:
        a = pi.loc[idx, c]
        b = ri.loc[idx, c]
        fa = pd.to_numeric(a, errors="coerce")
        fb = pd.to_numeric(b, errors="coerce")
        if c == "filed":
            bad = (a.values != b.values)
            nbad = int(bad.sum())
            maxd = np.nan
        else:
            both_nan = fa.isna().values & fb.isna().values
            one_nan = fa.isna().values ^ fb.isna().values
            d = np.abs(fa.values - fb.values)
            d[both_nan] = 0.0
            bad = one_nan | (np.nan_to_num(d, nan=np.inf) > TOL)
            nbad = int(bad.sum())
            maxd = float(np.nanmax(np.where(one_nan, np.nan, d))) if len(d) else 0.0
        rows.append(("P1|events", f"col:{c}:n_mismatch", nbad, 0, maxd, nbad == 0, "event_value"))
        for (s, e), va, vb in list(zip(idx[bad], a.values[bad], b.values[bad]))[:50]:
            ev_rows.append(("value", s, e, c, va, vb, ""))
    # 이름이 다른 같은 뜻의 열: liq_upper(0/1) 대 upper_half(True/False)
    if "liq_upper" in pi.columns and "upper_half" in ri.columns:
        a = pi.loc[idx, "liq_upper"].astype(str).str.strip().isin(["1", "True", "true", "1.0"]).values
        b = ri.loc[idx, "upper_half"].astype(str).str.strip().isin(["1", "True", "true", "1.0"]).values
        nbad = int((a != b).sum())
        rows.append(("P1|events", "col:liq_upper~upper_half:n_mismatch", nbad, 0, np.nan, nbad == 0, "event_value"))
    pd.DataFrame(ev_rows, columns=["kind", "symbol", "entry", "col", "main", "recompute", "note"]).to_csv(
        os.path.join(OUT, "c_events_diff.csv"), index=False, encoding="utf-8-sig")

    # ---------- 2. 칸 통계량 ----------
    pc = rd("p_cells.csv")
    rc = rd("r_cells.csv")
    dp = {(c, s): v for c, s, v in zip(pc["cell"], pc["stat"], pc["value"])}
    dr = {(c, s): v for c, s, v in zip(rc["cell"], rc["stat"], rc["value"])}
    cells = sorted({c for c, _ in dp} | {c for c, _ in dr})
    for c in cells:
        names = DIFF_STATS if "-" in c.split("|")[0] else CELL_STATS
        extra = sorted({s for cc, s in list(dp) + list(dr) if cc == c} - set(names))
        for s in names:
            a, b = dp.get((c, s)), dr.get((c, s))
            d, m = cmp_val(a, b)
            rows.append((c, s, a, b, d, m, "spec8"))
        for s in extra:  # §8 밖 이름: 양쪽에 다 있을 때만 값 비교, 아니면 참고
            a, b = dp.get((c, s)), dr.get((c, s))
            if a is not None and b is not None:
                d, m = cmp_val(a, b)
                rows.append((c, s, a, b, d, m, "extra_both"))
            else:
                rows.append((c, s, a, b, np.nan, True, "extra_one_side"))

    # ---------- 2-1. ac1_win 두 정의의 교차 확인 ----------
    # 명세 §1 은 '달 평균의 1 ~ 3차 자기상관'이라고만 적었다. 실측은 표준 자기상관식(전체 평균 · 전체 제곱합),
    # 재계산은 시차 피어슨 상관을 ac1_win 에 넣고 서로 다른 쪽 정의를 병기 이름으로 냈다. 같은 정의끼리 견준다.
    ps = rd("p_shape.csv")
    dsh = {(c, s): v for c, s, v in zip(ps["cell"], ps["stat"], ps["value"])}
    for c in cells:
        if "-" in c.split("|")[0]:
            continue
        for nm, a, b in [("ac1[acf식]: main.ac1_win ~ recompute.ac1_win_acf", dp.get((c, "ac1_win")), dr.get((c, "ac1_win_acf"))),
                         ("ac1[피어슨]: main(p_shape).ac1_pearson_win ~ recompute.ac1_win", dsh.get((c, "ac1_pearson_win")), dr.get((c, "ac1_win")))]:
            d, m = cmp_val(a, b)
            rows.append((c, nm, a, b, d, m, "ac1_same_definition"))

    # ---------- 3. 달 평균 ----------
    pm = rd("p_monthly.csv")
    rm = rd("r_monthly.csv")
    mp = {(c, m): (n, xr, xw) for c, m, n, xr, xw in zip(pm["cell"], pm["month"], pm["n_m"], pm["xbar_raw"], pm["xbar_win"])}
    mr = {(c, m): (n, xr, xw) for c, m, n, xr, xw in zip(rm["cell"], rm["month"], rm["n_m"], rm["xbar_raw"], rm["xbar_win"])}
    for c in sorted({k[0] for k in mp} | {k[0] for k in mr}):
        ks_p = {k for k in mp if k[0] == c}
        ks_r = {k for k in mr if k[0] == c}
        rows.append((c, "monthly:n_rows", len(ks_p), len(ks_r), abs(len(ks_p) - len(ks_r)), ks_p == ks_r, "monthly"))
        for j, nm in enumerate(["n_m", "xbar_raw", "xbar_win"]):
            ds = [abs(float(mp[k][j]) - float(mr[k][j])) for k in sorted(ks_p & ks_r)]
            mx = max(ds) if ds else 0.0
            nb = sum(1 for x in ds if x > TOL)
            rows.append((c, f"monthly:{nm}:n_mismatch", nb, 0, mx, nb == 0 and ks_p == ks_r, "monthly"))

    out = pd.DataFrame(rows, columns=["cell", "stat", "main", "recompute", "abs_diff", "match", "kind"])
    out.to_csv(os.path.join(OUT, "c_compare.csv"), index=False, encoding="utf-8-sig")

    s8 = out[out["kind"] == "spec8"]
    print(f"[§8 통계량] 비교 {len(s8)} · 일치 {int(s8['match'].sum())} · 불일치 {int((~s8['match']).sum())}"
          f" · 최대 차이 {s8['abs_diff'].max():.3e}")
    bad = out[~out["match"]]
    print(f"[전체] 비교 {len(out)} · 불일치 {len(bad)}")
    if len(bad):
        print(bad.to_string(index=False))
    for k, g in out.groupby("kind"):
        print(f"  {k}: {len(g)}행 · 불일치 {int((~g['match']).sum())} · 최대 차이 {g['abs_diff'].max()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
