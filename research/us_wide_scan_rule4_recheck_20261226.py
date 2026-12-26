# -*- coding: utf-8 -*-
"""
us_wide_scan_rule4_recheck_20261226.py — 넓은 스캔 과거 구간(E1·E5·E6)에 규칙 ④ 를 더하고, 앞선 재집계에서 뺀 부스팅 모형(E3)까지 잰다 (읽기 전용)
=====================================================================================================================================
us_wide_scan_anchor_recheck_20261226.py(12-26 오전 재집계)가 ≥ 20240801 까지 했다. 남은 것은 두 가지뿐이다.
  1) 규칙 ④(새 코드의 등장일 전 앵커 제외)를 가드에 더했을 때 같은 값이 유지되는가
  2) E3 부스팅 모형 — 앞 구간 앵커를 학습에서 뺐을 때
함수는 원 스크립트(us_wide_scan_20261128.py)와 그 재집계 스크립트의 것을 그대로 부른다. 판정 기준은 재집계 스크립트의 Q1~Q6 을 그대로 쓴다(새 기준 없음).
부스팅은 원 composite() 의 과거 구간 부분만 쓴다(기록 구간 적용·CSV 저장 줄은 메모리에서 잘라 낸다).

    … prep --data-dir <정본> --work-dir <임시>  →  panel --rule4 0|1 --part k --parts 3  →  compare
"""
import argparse
import inspect
import pickle
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import us_wide_scan_20261128 as W  # noqa: E402
import us_wide_scan_anchor_recheck_20261226 as RR  # noqa: E402

CUT = RR.CUT


def panel(D, work, r4, part, parts):
    dat = pickle.loads((work / "data.pkl").read_bytes())
    con = sqlite3.connect(f"file:{(D / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    f = pd.read_sql_query("SELECT symbol, MIN(date) f FROM listing_daily GROUP BY symbol", con).set_index("symbol")["f"]
    late = f[f > f.min()]
    out, dropped = [], []
    for i in RR.anchors(dat.ds)[part::parts]:
        idx = dat.guard(i)
        if r4:
            bad = idx.isin(late[late > dat.ds[i]].index)
            dropped.append(int(bad.sum()))
            idx = idx[~bad]
        out.append(dat.feats(i, idx))
    P = pd.concat(out).rename_axis("symbol").reset_index()
    P.to_pickle(work / f"w{r4}_{part}of{parts}.pkl")
    print(f"④={r4} part {part}/{parts}: {len(P):,}행 · 앵커당 ④ 로 빠진 종목 평균 {np.mean(dropped) if dropped else 0:.1f}")


def gbm_hist(H):
    """원 composite() 의 과거 구간 전진 검증(IC 가중 합 · 부스팅 · 기존 식). 반환 = 앵커별 상위 50 초과."""
    src = inspect.getsource(W.composite)
    a, b = src.index('    cut = sorted(L["t"].unique())[0]'), src.index("    T.to_csv(")
    src = src[:a] + "    return T\n"
    assert b > a
    g = dict(W.__dict__)
    exec(src, g)
    return RR.quiet(g["composite"], H, None, RR.rng())


def compare(work, parts):
    load = lambda r: pd.concat([pd.read_pickle(work / f"w{r}_{k}of{parts}.pkl") for k in range(parts)]).sort_values(["t", "symbol"], kind="stable").reset_index(drop=True)
    H0, H4 = load(0), load(1)
    R = {"ALL": H0, "CUT(④ 없음)": H0[H0.t >= CUT].reset_index(drop=True), "CUT+④": H4[H4.t >= CUT].reset_index(drop=True)}
    pct = lambda r, c: f"{r[c] * 100:+.2f} [{r[c + '_lo'] * 100:+.2f},{r[c + '_hi'] * 100:+.2f}]"
    rows, E1 = [], {}
    for nm, H in R.items():
        e1, st, e6 = RR.one_range(H)
        C = RR.ic_composite(H)
        RR.quiet(W.shape, C, "score", RR.rng(), 4, "IC 합", store=st)
        S = pd.DataFrame(st).set_index("label")
        E1[nm] = e1
        bonf = [x for x in e1.index if e1.loc[x, "ic20_bonf_lo"] > 0 or e1.loc[x, "ic20_bonf_hi"] < 0]
        q1 = S.loc[RR.Q1SET]
        t50 = [x for x in S.index if x != "rv63" and not (S.loc[x, "top50_lo"] <= 0 <= S.loc[x, "top50_hi"])]
        q53 = [x for x in S.index if not (S.loc[x, "q5_q3_lo"] <= 0 <= S.loc[x, "q5_q3_hi"])]
        print(f"\n== {nm}: 앵커 {H.t.nunique()} · 행 {len(H):,}")
        print(f"  h20 IC Bonferroni 통과 {len(bonf)}개: {bonf}")
        print(f"  Q1 최하 5분위 CI 상한<0: {(q1.q1_hi < 0).sum()}/{len(q1)} · Q2 {q1.q1.max() * 100:+.2f}({q1.q1.idxmax()}) ~ {q1.q1.min() * 100:+.2f}({q1.q1.idxmin()})")
        print(f"  Q3 최상−가운데가 0 을 벗어난 기준: {q53} · sue {pct(S.loc['sue'], 'q5_q3')} · size_amt {pct(S.loc['size_amt'], 'q5_q3')}")
        print(f"  Q4 상위 50 이 0 을 벗어난 기준(rv63 제외): {t50} · mus {pct(S.loc['mus'], 'top50')}")
        for c, lab in (("h1s_20", "Q5 H1s 20일"), ("h2f_20", "Q6 H2f 20일")):
            m, lo, hi, n = RR.ci(e6[c], 4)
            print(f"  {lab} {m * 100:+.2f} [{lo * 100:+.2f},{hi * 100:+.2f}] n={n}")
            rows.append(dict(range=nm, item=c, mean=m, lo=lo, hi=hi, n=n))
        T = gbm_hist(H)
        for c, lab in (("icw", "E3 IC 가중 합 상위 50"), ("gbm", "E3 부스팅 상위 50"), ("mus", "E3 기존 식 상위 50"), ("gbm_n", "E3 부스팅 · 다음 날 진입")):
            m, lo, hi, n = RR.ci(T[c], 4)
            print(f"  {lab} {m * 100:+.2f} [{lo * 100:+.2f},{hi * 100:+.2f}] n={n} {T.t.iloc[0]}→{T.t.iloc[-1]}")
            rows.append(dict(range=nm, item="E3 " + c, mean=m, lo=lo, hi=hi, n=n))
        m, lo, hi, n = RR.ci(T["gbm"] - T["mus"], 4)
        print(f"  E3 부스팅 − 기존 식 {m * 100:+.2f} [{lo * 100:+.2f},{hi * 100:+.2f}]")
        rows.append(dict(range=nm, item="E3 gbm-mus", mean=m, lo=lo, hi=hi, n=n))
        T["range"] = nm
        R[nm] = T
        for x in S.index:
            for c in ("q1", "q5_q3", "top50", "ex_q1"):
                rows.append(dict(range=nm, item=f"{x} {c}", mean=S.loc[x, c], lo=S.loc[x, c + "_lo"], hi=S.loc[x, c + "_hi"], n=S.loc[x, "anchors"]))
    A, B, C = (R[k].set_index("t") for k in ("ALL", "CUT(④ 없음)", "CUT+④"))
    pub = pd.read_csv(HERE / "us_wide_scan_composite_20261128.csv", dtype={"t": str}).set_index("t")
    k = A.index.intersection(pub.index)
    print(f"\n[재현 점검] ALL 대 11-28 저장값 — 앵커 {len(A)}/{len(pub)} · 공통 {len(k)}: " + " · ".join(
        f"{c} {pub.loc[k, c].mean() * 100:+.2f}→{A.loc[k, c].mean() * 100:+.2f}(상관 {pub.loc[k, c].corr(A.loc[k, c]):.3f})" for c in ("icw", "gbm", "mus")))
    j = C.index
    for c in ("gbm", "icw"):
        m, lo, hi, n = RR.ci(A.loc[j, c], 4)
        m1, lo1, hi1, _ = RR.ci(B.loc[j, c], 4)
        m2, lo2, hi2, _ = RR.ci(C[c], 4)
        print(f"같은 채점 앵커 {n}개: {c} 원 학습 {m * 100:+.2f} [{lo * 100:+.2f},{hi * 100:+.2f}] · 제외 학습(④ 없음) {m1 * 100:+.2f} [{lo1 * 100:+.2f},{hi1 * 100:+.2f}] · 제외+④ {m2 * 100:+.2f} [{lo2 * 100:+.2f},{hi2 * 100:+.2f}] — 학습 범위와 재학습 시점이 함께 바뀐 차이")
        rows.append(dict(range="ALL(같은 채점 앵커)", item="E3 " + c, mean=m, lo=lo, hi=hi, n=n))
    a, b = E1["CUT(④ 없음)"]["ic20"], E1["CUT+④"]["ic20"]
    print(f"\n④ 를 더했을 때 h20 IC 변화 최대 {(a - b).abs().max():.4f} ({(a - b).abs().idxmax()})")
    pd.DataFrame(rows).to_csv(HERE / "us_wide_scan_rule4_recheck_20261226.csv", index=False, encoding="utf-8-sig", float_format="%.5f")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "panel", "compare"])
    ap.add_argument("--data-dir")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--rule4", type=int, default=1)
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--parts", type=int, default=3)
    a = ap.parse_args()
    wd = Path(a.work_dir)
    wd.mkdir(parents=True, exist_ok=True)
    if a.cmd == "prep":
        RR.prep(Path(a.data_dir), wd)
    elif a.cmd == "panel":
        panel(Path(a.data_dir), wd, a.rule4, a.part, a.parts)
    else:
        compare(wd, a.parts)
