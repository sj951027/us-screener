# -*- coding: utf-8 -*-
"""P2 대조: 파일럿(s02_pilot_p2.py) 대 독립 재계산(r01_recompute_P2.py).

읽는 것: out/p_cells_P2.csv · out/p_shape_P2.csv · out/p_events_P2.csv
        out/r_cells_P2.csv · out/r_events_P2.csv
쓰는 것: out/c_compare_P2.csv (cell, stat, main, recompute, absdiff, status, main_src)
        out/c_events_diff_P2.csv (한쪽에만 있는 (종목, 진입일))
        out/c_events_fields_P2.csv (공통 사건의 열별 최대 차이)
DB 는 열지 않는다. P1 산출물은 읽지 않는다.
"""
import os
import sys
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
TOL = 1e-9  # SPEC 머리말: 점추정 · CI 끝값 1e-9


def norm_cell(c):
    # 칸 이름 표기만 맞춘다: 재계산 'P2-A' · 'P2-B' -> 파일럿 'P2A' · 'P2B'
    return str(c).replace("P2-A", "P2A").replace("P2-B", "P2B")


def load_cells(name):
    df = pd.read_csv(os.path.join(OUT, name), dtype=str, keep_default_na=False,
                     encoding="utf-8-sig")
    df["cell"] = df["cell"].map(norm_cell)
    return df


def to_num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cmp_val(a, b):
    """-> (absdiff or nan, status)"""
    fa, fb = to_num(a), to_num(b)
    if fa is not None and fb is not None:
        if np.isnan(fa) and np.isnan(fb):
            return 0.0, "match"
        d = abs(fa - fb)
        return d, ("match" if d <= TOL else "MISMATCH")
    sa, sb = str(a).strip(), str(b).strip()
    return float("nan"), ("match" if sa == sb else "MISMATCH")


def main():
    pc = load_cells("p_cells_P2.csv")
    ps = load_cells("p_shape_P2.csv")
    rc = load_cells("r_cells_P2.csv")

    # 파일럿 쪽: p_cells 가 먼저, p_shape 는 p_cells 에 없는 (cell, stat) 만 보탠다
    pm = {}
    for src, df in (("p_cells", pc), ("p_shape", ps)):
        for c, s, v in zip(df["cell"], df["stat"], df["value"]):
            k = (c, s)
            if k in pm:
                if src == "p_shape":
                    d, st = cmp_val(pm[k][0], v)
                    if st != "match":
                        print("[경고] p_cells 와 p_shape 의 같은 키 값이 다름:", k, pm[k][0], v)
                    continue
                print("[경고] 파일럿 중복 키:", k)
            pm[k] = (v, src)
    rm = {}
    for c, s, v in zip(rc["cell"], rc["stat"], rc["value"]):
        k = (c, s)
        if k in rm:
            print("[경고] 재계산 중복 키:", k)
        rm[k] = v

    rows = []
    for k in sorted(set(pm) | set(rm)):
        a = pm.get(k)
        b = rm.get(k)
        if a is not None and b is not None:
            d, st = cmp_val(a[0], b)
            rows.append((k[0], k[1], a[0], b, d, st, a[1]))
        elif a is not None:
            rows.append((k[0], k[1], a[0], "", float("nan"), "main_only", a[1]))
        else:
            rows.append((k[0], k[1], "", b, float("nan"), "recompute_only", ""))
    res = pd.DataFrame(rows, columns=["cell", "stat", "main", "recompute", "absdiff",
                                      "status", "main_src"])
    res.to_csv(os.path.join(OUT, "c_compare_P2.csv"), index=False, encoding="utf-8-sig")

    both = res[res["status"].isin(["match", "MISMATCH"])]
    spec_cells = both[both["main_src"] == "p_cells"]
    print("[칸 대조] 양쪽에 있는 (cell, stat) %d개 (그중 p_cells 기준 %d개, p_shape 기준 %d개)"
          % (len(both), len(spec_cells), len(both) - len(spec_cells)))
    print("  일치 %d · 불일치 %d · 최대 절대차 %.3e"
          % ((both["status"] == "match").sum(), (both["status"] == "MISMATCH").sum(),
             both["absdiff"].max(skipna=True)))
    print("  p_cells(명세 §8 이름) 기준: 일치 %d · 불일치 %d"
          % ((spec_cells["status"] == "match").sum(), (spec_cells["status"] == "MISMATCH").sum()))
    mo = res[(res["status"] == "main_only") & (res["main_src"] == "p_cells")]
    ro = res[res["status"] == "recompute_only"]
    print("  p_cells 에만 있는 키 %d · 재계산에만 있는 키 %d (p_shape 에만 있는 키 %d — 모양 칸, 재계산 범위 밖)"
          % (len(mo), len(ro), ((res["status"] == "main_only") & (res["main_src"] == "p_shape")).sum()))
    if len(mo):
        print(mo[["cell", "stat", "main"]].to_string(index=False))
    if len(ro):
        print(ro[["cell", "stat", "recompute"]].to_string(index=False))
    mm = both[both["status"] == "MISMATCH"]
    if len(mm):
        print(mm.to_string(index=False))

    # ---- 사건 집합 ----
    pe = pd.read_csv(os.path.join(OUT, "p_events_P2.csv"), dtype={"symbol": str},
                     keep_default_na=False, na_values=[""])
    re_ = pd.read_csv(os.path.join(OUT, "r_events_P2.csv"), dtype={"symbol": str},
                      keep_default_na=False, na_values=[""])
    pe["entry"] = pe["d"].astype(int)
    re_["entry"] = re_["entry"].astype(int)
    pk = set(zip(pe["symbol"], pe["entry"]))
    rk = set(zip(re_["symbol"], re_["entry"]))
    print("[사건 집합] 파일럿 %d행(유일 키 %d) · 재계산 %d행(유일 키 %d) · 공통 %d · 파일럿에만 %d · 재계산에만 %d"
          % (len(pe), len(pk), len(re_), len(rk), len(pk & rk), len(pk - rk), len(rk - pk)))
    dd = [(s, e, "main_only") for s, e in sorted(pk - rk)] + \
         [(s, e, "recompute_only") for s, e in sorted(rk - pk)]
    pd.DataFrame(dd, columns=["symbol", "entry", "side"]).to_csv(
        os.path.join(OUT, "c_events_diff_P2.csv"), index=False, encoding="utf-8-sig")
    for x in dd[:5]:
        print("  예:", x)

    m = pe.merge(re_, on=["symbol", "entry"], suffixes=("_p", "_r"), how="inner")
    frows = []
    # 같은 이름 열(접미사 붙은 것)
    names = [c[:-2] for c in m.columns if c.endswith("_p") and (c[:-2] + "_r") in m.columns]
    for nme in names:
        a, b = m[nme + "_p"], m[nme + "_r"]
        if pd.api.types.is_bool_dtype(a) or pd.api.types.is_bool_dtype(b) or a.dtype == object \
                or b.dtype == object:
            sa = a.astype(str).str.strip()
            sb = b.astype(str).str.strip()
            neq = int((sa != sb).sum())
            frows.append((nme, "exact", len(m), neq, float("nan"), float("nan")))
        else:
            fa, fb = a.astype(float), b.astype(float)
            nan_mis = int((fa.isna() != fb.isna()).sum())
            ok = fa.notna() & fb.notna()
            ad = (fa[ok] - fb[ok]).abs()
            rel = ad / fb[ok].abs().clip(lower=1e-300)
            # 파일럿 사건 파일은 유효숫자 12자리로 적혀 있다 -> 상대 1e-9 로 본다
            neq = int((rel > 1e-9).sum()) + nan_mis
            frows.append((nme, "rel1e-9", len(m), neq, float(ad.max()) if len(ad) else 0.0,
                          float(rel.max()) if len(rel) else 0.0))
    fr = pd.DataFrame(frows, columns=["field", "how", "n_common", "n_diff", "max_abs", "max_rel"])
    fr.to_csv(os.path.join(OUT, "c_events_fields_P2.csv"), index=False, encoding="utf-8-sig")
    print("[공통 사건의 열별 차이]")
    print(fr.to_string(index=False))

    n_bad = int((both["status"] == "MISMATCH").sum()) + len(mo) + len(dd) + int(fr["n_diff"].sum())
    print("[결과] 어긋남 합계 %d" % n_bad)
    return 0 if n_bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
