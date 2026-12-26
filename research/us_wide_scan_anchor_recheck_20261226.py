# -*- coding: utf-8 -*-
"""
us_wide_scan_anchor_recheck_20261226.py — 이슈 #18: 넓은 스캔 E1 을 같은 정의 그대로 두고 앵커 범위만 바꿔 1회 재집계 (읽기 전용)
=====================================================================================================================
새 특징·새 임계값·새 조합을 보는 스캔이 아니다. us_wide_scan_20261128.py 의 특징·가드·집계 함수를 **수정 없이 불러 쓰고** 앵커 범위만 나눈다.

■ 잠금 — 수익 수치를 보기 전에 고정(2026-12-26). 실행 뒤 이 절을 고치지 않는다.
  자료      정본 12-24 판(us_ohlcv.db sha256 1e9710d1…56063, 시세 ~20261223).
  날짜 목록 20221104 ~ 20261127 로 자른다 — 11-28 스캔이 쓴 목록. 자르지 않으면 그 뒤 번진 이력(지금 20220610~) 때문에 앵커 격자가 통째로 밀린다.
            이렇게 하면 앵커는 11-28 과 같은 5거래일 격자(20231107 → 20261118)가 된다.
  범위 둘   ALL = 전체 앵커 / CUT = 앵커 ≥ 20240801. 다른 경계는 시험하지 않는다(이슈 #18 제안값 · 사용자 지정).
            참고로 앞 구간(FRONT = ALL − CUT)의 평균을 함께 적는다 — 두 값의 차이를 산수로 푼 것이고 판정에 쓰지 않는다.
  대상      E1 표(IC h5·h20·h60 · 상/하위 50) · E5 과거 구간(5분위 · 최상−가운데 · 상위 N · 하위 20% 빼기) · E6 과거 구간(H2f · H1s) ·
            E3 전진 검증의 IC 가중 합(E5 의 최하 5분위 범위 '−2.9' 가 이 행이라 포함). CUT 의 E3 는 CUT 앵커로만 학습하고,
            ALL 학습분을 같은 채점 앵커로 맞춘 값을 나란히 적는다(학습 재료만의 차이를 보기 위해).
            기록 구간(E2)·애널리스트(E4)·부스팅 모형은 대상이 아니다.
  통계      원 스크립트의 boot_ci(블록 = h/5 앵커, 5,000회, Bonferroni 69 는 50,000회) 그대로. 난수는 항목마다 같은 시드로 새로 연다.
  '유지' 기준(항목별, CUT 값으로 판정):
     Q1  최하 5분위가 뚜렷이 부진하다    — mus·hi52·upratio63·roa·cfo_assets·cfoy·bm·IC 합: 95% CI 상한 < 0
     Q2  크기 −1.7~−2.9%p/20일          — 위 8개 점추정의 최소·최대를 다시 적는다(범위가 바뀌면 문장을 고친다)
     Q3  최상 − 가운데는 대부분 0 포함   — 11개 기준 + IC 합의 0 포함 여부가 ALL 과 같은가(바뀐 기준을 전부 적는다)
     Q4  상위 50 은 0 과 구분되지 않는다  — 같은 12개의 상위 50(원 수익) 95% CI(rv63 은 11-28 에도 유의한 음이라 제외)
     Q5  H1s 하위 20% 빼기 20일은 CI 하한 > 0
     Q6  H2f 상위 200 20일은 CI 가 0 을 포함
  재현 점검 ALL 을 11-28 에 저장한 CSV 와 비교해 자료 판이 바뀐 영향(이력 번짐 · 분할 재수집)을 따로 적는다.

    python research/us_wide_scan_anchor_recheck_20261226.py prep    --data-dir <정본 폴더> --work-dir <임시 폴더>
    python research/us_wide_scan_anchor_recheck_20261226.py panel   --work-dir <임시 폴더> --part 0 --parts 3     (0·1·2 를 동시에)
    python research/us_wide_scan_anchor_recheck_20261226.py compare --work-dir <임시 폴더>
"""
import argparse
import io
import pickle
import sys
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import us_wide_scan_20261128 as W  # noqa: E402  (원 스크립트 — 수정 없음)

DATE_LO, DATE_HI, CUT = "20221104", "20261127", "20240801"
SHAPE = ["mus", "hi52", "upratio63", "rv63", "size_amt", "roa", "cfo_assets", "ep", "cfoy", "bm", "sue"]
Q1SET = ["mus", "hi52", "upratio63", "roa", "cfo_assets", "cfoy", "bm", "IC 합"]


def prep(D, work):
    dat = W.Data(D)
    keep = [d for d in dat.ds if DATE_LO <= d <= DATE_HI]
    dat.C, dat.RC, dat.V = dat.C[keep], dat.RC[keep], dat.V[keep]
    dat.ds, dat.pos = keep, {d: k for k, d in enumerate(keep)}
    dat.Cf = dat.C.ffill(axis=1, limit=max(W.HS) + 1)
    dat.R = dat.C.pct_change(axis=1, fill_method=None)
    for k in dat.t:                                    # 쓰지 않는 열만 덜어 메모리를 줄인다(값·순서 그대로)
        dat.t[k] = dat.t[k][["cik", "tag", "val", "filed8", "end8"]]
    dat.rec = dat.vr = dat.opt = dat.eps = None        # 기록 구간 전용
    (work / "data.pkl").write_bytes(pickle.dumps(dat, protocol=5))
    W.log("날짜 목록", len(keep), keep[0], "→", keep[-1], "· 내부자 공시 최신", dat.ins_max)


def anchors(ds):
    return list(range(252, len(ds) - min(W.HS), W.STEP))


def panel(work, part, parts):
    dat = pickle.loads((work / "data.pkl").read_bytes())
    ix = anchors(dat.ds)[part::parts]
    out = pd.concat([dat.feats(i, dat.guard(i)) for i in ix]).rename_axis("symbol").reset_index()
    out.to_pickle(work / f"panel_{part}of{parts}.pkl")
    W.log(f"part {part}/{parts}: 앵커 {len(ix)}개 · {len(out):,}행")


def rng():
    return np.random.default_rng(W.SEED)


def quiet(fn, *a, **k):
    with redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def ic_composite(H):
    """원 composite() 의 IC 가중 합 부분과 같은 계산(부스팅·기록 구간·CSV 저장만 뺐다)."""
    feats = [f for f in W.PRICE + W.FUND + W.EVENT if f != "mus"]
    ts = sorted(H["t"].unique())
    R = H.copy()
    R[feats] = R.groupby("t")[feats].rank(pct=True) - 0.5
    R["y"] = R.groupby("t")["fwd20"].rank(pct=True) - 0.5
    ic = {}
    for t, g in R.groupby("t"):
        row = {}
        for f in feats:
            m = g[f].notna() & g["y"].notna()
            row[f] = np.corrcoef(g[f][m], g["y"][m])[0, 1] if m.sum() > 30 and g[f][m].std() > 0 else np.nan
        ic[t] = row
    IC, X, keep = pd.DataFrame(ic).T.reindex(ts), R[feats].fillna(0.0), []
    for k, t in enumerate(ts):
        train = ts[:max(0, k - 20 // W.STEP)]
        g = R[R["t"] == t]
        if len(train) < W.MIN_TRAIN or g["fwd20"].notna().sum() < 4 * W.TOP_N:
            continue
        s = (X.loc[g.index] * IC.loc[train].mean().fillna(0)).sum(axis=1)
        keep.append(pd.DataFrame({"t": t, "score": s, "fwd20": g["fwd20"], "fwd60": g["fwd60"]}))
    return pd.concat(keep)


def one_range(H):
    """한 앵커 범위의 E1 · E5 · E6 — 전부 원 스크립트 함수로."""
    f = W.PRICE + W.FUND + W.EVENT
    res = W.per_anchor(H, f, W.HS)
    e1 = quiet(W.table, res, f, W.HS, W.STEP, rng(), "", len(f) * len(W.HS)).set_index("feature")
    e1["n20"] = pd.Series({x: res[(x, 20)]["n"].mean() for x in f if (x, 20) in res})
    st = []
    for c in SHAPE:
        quiet(W.shape, H, c, rng(), 4, c, store=st)
    e6 = quiet(W.fixed_designs, H, rng(), lambda h: h / W.STEP, "")
    return e1, st, e6


def ci(x, block):
    x = pd.Series(x).dropna()
    lo, hi = W.boot_ci(x, block, rng())
    return x.mean(), lo, hi, len(x)


def compare(work):
    parts = sorted(work.glob("panel_*of*.pkl"))
    H = pd.concat([pd.read_pickle(p) for p in parts]).sort_values(["t", "symbol"], kind="stable").reset_index(drop=True)
    ts = sorted(H["t"].unique())
    done20 = [t for t in ts if H.loc[H["t"] == t, "fwd20"].notna().any()]
    HC = H[H["t"] >= CUT].reset_index(drop=True)
    HF = H[H["t"] < CUT].reset_index(drop=True)
    print(f"앵커 ALL {len(ts)}개 {ts[0]}→{ts[-1]} (h20 채점 {len(done20)}) · CUT {HC.t.nunique()}개 {HC.t.min()}→ (h20 {sum(t >= CUT for t in done20)}) · FRONT {HF.t.nunique()}개 {HF.t.min()}→{HF.t.max()}")
    out = {}
    for name, P in (("ALL", H), ("CUT", HC), ("FRONT", HF)):
        out[name] = one_range(P)
    compA, compC = ic_composite(H), ic_composite(HC)
    same = compA[compA["t"].isin(compC["t"].unique())]
    for nm, S in (("ALL", compA), ("CUT", compC), ("ALLsame", same)):
        st = out[nm][1] if nm in out else out.setdefault(nm, (None, [], None))[1]
        quiet(W.shape, S, "score", rng(), 4, "IC 합", store=st)
    pct = lambda r, c: f"{r[c] * 100:+.2f} [{r[c + '_lo'] * 100:+.2f},{r[c + '_hi'] * 100:+.2f}]"

    pub = pd.read_csv(HERE / "us_wide_scan_hist_20261128.csv").set_index("feature")
    pubs = pd.read_csv(HERE / "us_wide_scan_shape_20261128.csv").set_index("label").rename(index={"IC 가중 합(전진 검증)": "IC 합"})
    S = {k: pd.DataFrame(v[1]).set_index("label") for k, v in out.items() if v[1]}
    A, C, F = out["ALL"][0], out["CUT"][0], out["FRONT"][0]

    print("\n[재현 점검] ALL(정본 12-24 판) − 11-28 저장값")
    j = A.index.intersection(pub.index)
    for c in ("ic5", "ic20", "ic60"):
        d = (A.loc[j, c] - pub.loc[j, c]).abs()
        print(f"  {c}: 절대차 최대 {d.max():.4f} ({d.idxmax()}) · 중앙값 {d.median():.4f}")
    js = [x for x in SHAPE + ["IC 합"]]
    for c in ("q1", "q5_q3", "top50", "ex_q1"):
        d = (S["ALL"].loc[js, c] - pubs.loc[js, c]).abs() * 100
        print(f"  {c}: 절대차 최대 {d.max():.2f}%p ({d.idxmax()}) · 중앙값 {d.median():.2f}%p")

    print("\n[E1] 순위 IC — 11-28 저장값 | ALL | CUT | FRONT (h20 [95% CI], ** = Bonferroni 69)")

    def star(r, h):
        if r[f"ic{h}_bonf_lo"] > 0 or r[f"ic{h}_bonf_hi"] < 0:
            return "**"
        return "*" if r[f"ic{h}_lo"] > 0 or r[f"ic{h}_hi"] < 0 else ""
    fx = lambda r, h: f"{r[f'ic{h}']:+.3f} [{r[f'ic{h}_lo']:+.3f},{r[f'ic{h}_hi']:+.3f}]{star(r, h)}"
    for f in A.index:
        print(f"  {f:<11} {fx(pub.loc[f], 20):<27}| {fx(A.loc[f], 20):<27}| {fx(C.loc[f], 20):<27}| {F.loc[f, 'ic20']:+.3f} | h5 {A.loc[f, 'ic5']:+.3f}{star(A.loc[f], 5)}→{C.loc[f, 'ic5']:+.3f}{star(C.loc[f], 5)}"
              f" h60 {A.loc[f, 'ic60']:+.3f}{star(A.loc[f], 60)}→{C.loc[f, 'ic60']:+.3f}{star(C.loc[f], 60)} | 상50 {A.loc[f, 'hi20'] * 100:+.2f}→{C.loc[f, 'hi20'] * 100:+.2f} 하50 {A.loc[f, 'lo20'] * 100:+.2f}→{C.loc[f, 'lo20'] * 100:+.2f}"
              f" | 종목 F {F.loc[f, 'n20']:.0f} C {C.loc[f, 'n20']:.0f}")

    print("\n[E5] 과거 구간 5분위 %p/20일 (윈저) — 최하1 · 최상−가운데 · 상위50(원) · 하위20%빼기(원)")
    for lab in js:
        for nm, T in (("11-28", pubs), ("ALL", S["ALL"]), ("CUT", S["CUT"]), ("FRONT", S["FRONT"]), ("ALLsame", S["ALLsame"])):
            if lab not in T.index:
                continue
            r = T.loc[lab]
            print(f"  {lab:<11}{nm:<8}n={int(r['anchors']):<4} 5분위 " + "/".join(f"{r[f'q{k}'] * 100:+.2f}{'*' if r[f'q{k}_lo'] > 0 or r[f'q{k}_hi'] < 0 else ''}" for k in range(1, 6))
                  + f" | Q1 {pct(r, 'q1')} | Q5−Q3 {pct(r, 'q5_q3')} | 상50 {pct(r, 'top50')} | 상200 {pct(r, 'top200')} | 빼기 {pct(r, 'ex_q1')}")

    print("\n[E6] 다음 날 진입 · 원 수익 %p")
    rows6 = []
    for c, lab, h in (("h2f_20", "H2f 상위200 20일", 20), ("h2f_u_20", "(참고) roa 있는 종목 − 전체", 20), ("h1s_20", "H1s 하위20% 빼기 20일", 20), ("h1s_top_20", "H1s 최상−가운데 20일", 20),
                      ("h2f_60", "H2f 60일", 60), ("h1s_60", "H1s 60일", 60)):
        line = f"  {lab:<26}"
        for nm in ("ALL", "CUT", "FRONT"):
            T = out[nm][2]
            m, lo, hi, n = ci(T[c], h / W.STEP)
            pos = (T[c].dropna() > 0).mean()
            line += f" | {nm} {m * 100:+.2f} [{lo * 100:+.2f},{hi * 100:+.2f}] 양 {pos:.0%} n={n}"
            rows6.append({"item": c, "range": nm, "mean": m, "lo": lo, "hi": hi, "pos": pos, "anchors": n})
        print(line)
    print("  H1s 대상 종목 수 평균: " + " · ".join(f"{nm} {out[nm][2]['n_h1s'].mean():.0f}" for nm in ("ALL", "CUT", "FRONT")))

    print("\n[판정 — 잠근 기준]")
    c = S["CUT"]
    bad = [x for x in Q1SET if not c.loc[x, "q1_hi"] < 0]
    print(f"  Q1 최하 5분위 CI 상한 < 0: {len(Q1SET) - len(bad)}/{len(Q1SET)}" + (f" · 벗어남 {bad}" if bad else ""))
    for nm in ("ALL", "CUT"):
        v = S[nm].loc[Q1SET, "q1"] * 100
        print(f"  Q2 점추정 범위 {nm}: {v.max():+.2f} ({v.idxmax()}) ~ {v.min():+.2f} ({v.idxmin()})")
    zero = lambda T, k: {x: bool(T.loc[x, k + "_lo"] <= 0 <= T.loc[x, k + "_hi"]) for x in js}
    zp, za, zc = zero(pubs, "q5_q3"), zero(S["ALL"], "q5_q3"), zero(c, "q5_q3")
    print(f"  Q3 최상−가운데 0 포함: 11-28 {sum(zp.values())}/12 · ALL {sum(za.values())}/12 · CUT {sum(zc.values())}/12 · ALL→CUT 바뀐 기준 {[x for x in js if za[x] != zc[x]]} · 0 을 벗어난 기준 CUT {[x for x in js if not zc[x]]}")
    tc = zero(c, "top50")
    print(f"  Q4 상위 50 0 포함(rv63 제외): CUT {sum(v for x, v in tc.items() if x != 'rv63')}/11 · 벗어남 {[x for x in js if not tc[x] and x != 'rv63']}")
    E = pd.DataFrame(rows6).set_index(["item", "range"])
    print(f"  Q5 H1s CUT CI 하한 > 0: {E.loc[('h1s_20', 'CUT'), 'lo'] > 0} · Q6 H2f CUT 0 포함: {E.loc[('h2f_20', 'CUT'), 'lo'] <= 0 <= E.loc[('h2f_20', 'CUT'), 'hi']}")

    e1 = pd.concat({k: out[k][0] for k in ("ALL", "CUT", "FRONT")}, names=["range"]).reset_index()
    e1.to_csv(HERE / "us_wide_scan_anchor_recheck_e1_20261226.csv", index=False, encoding="utf-8-sig", float_format="%.5f")
    sh = pd.concat(S, names=["range"]).reset_index()
    sh.to_csv(HERE / "us_wide_scan_anchor_recheck_shape_20261226.csv", index=False, encoding="utf-8-sig", float_format="%.5f")
    pd.DataFrame(rows6).to_csv(HERE / "us_wide_scan_anchor_recheck_designs_20261226.csv", index=False, encoding="utf-8-sig", float_format="%.5f")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "panel", "compare"])
    ap.add_argument("--data-dir")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--parts", type=int, default=3)
    a = ap.parse_args()
    wd = Path(a.work_dir)
    wd.mkdir(parents=True, exist_ok=True)
    if a.cmd == "prep":
        prep(Path(a.data_dir), wd)
    elif a.cmd == "panel":
        panel(wd, a.part, a.parts)
    else:
        compare(wd)
