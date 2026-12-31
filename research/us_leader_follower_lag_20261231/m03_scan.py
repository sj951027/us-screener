# -*- coding: utf-8 -*-
"""m03_scan.py — 본 측정 · 판정 · 참고표(SPEC §4~8). m02_blind.py 의 넓힘 배수를 읽는다.
→ out/main.csv · verdict.csv · verdict.txt · reference.csv(참고, 판정 안 함)"""
import warnings

import numpy as np
import pandas as pd

from lib_data import HS, LEAD, NAMED, OUT, Panel, base
from lib_judge import SIDE, judge, measure, pt
from lib_stats import weights
from m02b_rates import series

warnings.filterwarnings("ignore", category=RuntimeWarning)


def main():
    X = Panel()
    S, EV, CL, F, D, mon = series(X)
    k = np.arange(X.k0, X.nd)
    T = measure(S, EV, CL, F, D, mon, weights(mon.max() + 1))
    out = T.copy()
    pc = [c for c in T.columns if c[:2] in ("x_", "d_", "c_") or c in ("x", "d", "c", "평소")]
    out[pc] = (100 * out[pc]).round(3)
    out.to_csv(OUT / "main.csv", index=False, encoding="utf-8")
    V, G, tot = judge(T)
    V.round(3).to_csv(OUT / "verdict.csv", index=False, encoding="utf-8")
    t = f"{V.round(2).to_string()}\n\n{G.to_string()}\n\n전체 판정: {tot}\n"
    (OUT / "verdict.txt").write_text(t, encoding="utf-8")
    print(t)

    # ---- 참고(판정 안 함) ----
    ref = []
    add = lambda what, item, g, nm, h, q: ref.append(dict(표=what, 항목=item, 군=g, 방향=nm, 보유=h, n=q[2], x=100 * q[0], d=100 * q[1]))
    A, nan1 = X.Aff, np.full((1, X.ns), np.nan)
    ret1 = np.where(X.bad, np.nan, np.vstack([nan1, A[1:] / A[:-1] - 1]))
    leg = {"당일(이미 움직인 몫)": ret1, "밤사이(다음 날 시가까지)": np.vstack([np.where(X.bad[1:], np.nan, X.OA[1:] / A[:-1] - 1), nan1])}
    c = base.ro("us_market.db")
    spx = dict(c.execute("SELECT date, close FROM market_daily WHERE series='SPX'"))
    c.close()
    sp = pd.Series([spx.get(d, np.nan) for d in X.D]).ffill().pct_change().abs().to_numpy()[k]
    top = np.zeros_like(X.G)
    for t in k:
        j = np.flatnonzero(X.G[t])
        top[t, j[np.argsort(-X.AMT[t, j])[:500]]] = True
    for g in "AB":
        full, jj = X.events(g), [X.sj[s] for s in NAMED[g]]
        for nm, side in SIDE.items():
            e = EV[g]
            for kind, names in (("지정군", NAMED[g]), ("규칙군", X.rule_group(g))):
                for a, R in leg.items():
                    add("움직임 나누기", f"{kind} {a}", g, nm, 0, pt(X.excess(R, names)[k], e, side))
            iso = np.array([9 if full[t] == side and np.isin(full[t - 10:t], (side, 9)).any() else full[t] for t in k])
            pick = np.zeros_like(X.G)                              # 당일 덜 움직인 절반(상승이면 덜 오른, 하락이면 덜 내린 종목)
            for t in k:
                pick[t, np.array(jj)[np.argsort(side * ret1[t, jj])[:len(jj) // 2]]] = True
            for h in HS:
                R, x = X.window(h, "open"), S["open", h, g, "지정군"]
                Rg = np.where(X.G, R, np.nan)[k]
                add("앞 10일에 같은 방향 사건이 없던 날만", "", g, nm, h, pt(x, iso, side))
                for a, m in (("S&P 500 1.5% 이상", sp >= 0.015), ("S&P 500 1.5% 미만", sp < 0.015)):
                    add("시장 전체가 움직인 날", a, g, nm, h, pt(x, np.where((e == side) & ~m, 9, e), side))
                add("비교군 바꾸기", "거래대금 상위 500 평균 대비", g, nm, h, pt(X.excess(R, NAMED[g], top)[k], e, side))
                lo, hi = np.nanpercentile(Rg, [1, 99], axis=1)
                add("비교군 바꾸기", "1·99% 로 자른 유니버스 평균 대비", g, nm, h, pt(np.nanmean(Rg[:, jj], axis=1) - np.nanmean(np.clip(Rg, lo[:, None], hi[:, None]), axis=1), e, side))
                add("덜 움직인 후행 종목만", "", g, nm, h, pt(np.nanmean(np.where(pick[k], Rg, np.nan), axis=1) - np.nanmean(Rg, axis=1), e, side))
                for s in LEAD[g]:                                  # 평소는 군 전체에 사건이 없던 날
                    es = X.events(g, [s])[k]
                    add("대장주별", s, g, nm, h, pt(x, np.where((es == side) & (e == side), side, np.where(e == 0, 0, 9)), side))
                for s in NAMED[g]:
                    add("후행 종목별", s, g, nm, h, pt(X.excess(R, [s])[k], e, side))
    pd.DataFrame(ref).round(3).to_csv(OUT / "reference.csv", index=False, encoding="utf-8")


if __name__ == "__main__":
    main()
