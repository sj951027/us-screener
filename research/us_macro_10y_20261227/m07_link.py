# -*- coding: utf-8 -*-
"""m07_link.py — SPEC §10: 2024-08~ 앵커를 감지기 켜짐/꺼짐으로 나눈 참고 표. CI·판정 없음(창이 겹치고 사건이 몇 개뿐)."""
import sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import m03_signals as G
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); pd.set_option("display.width", 250, "display.max_columns", 50)
    X = G.load(); F = G.features(X); S = G.signals(X, F); Y = G.outcomes(X.SPY)
    P = pd.read_csv(G.OUT / "30_screener_anchors.csv", dtype={"date": str}).set_index("date"); P["spy"] = Y.R20.reindex(P.index); P["xs"] = P.top50 - P.ew
    P["xs_w"] = P.top50_w - P.ew_w; P = P[P.ew.notna()]; lo, hi = P.index[0], P.index[-1]; pos = {d: i for i, d in enumerate(X.index)}; rows = []
    base = dict(id="전체", anchors_on=len(P), ew=P.ew.mean(), ew_w=P.ew_w.mean(), spy=P.spy.mean(), top50=P.top50.mean(), xs=P["xs"].mean(), xs_w=P.xs_w.mean(), breadth=P.breadth200.mean())
    for k in S:
        s = S[k].reindex(P.index); ev = [X.index[i] for i in G.onsets(S[k]) if lo <= X.index[i] <= hi]; w = S[k][lo:hi]; r = dict(id=k, days_on=int((w == 1).sum()), days=len(w), events=len(ev), event_dates=" ".join(ev[:12]))
        for t, q in (("on", P[s == 1]), ("off", P[s == 0])):
            r[f"anchors_{t}"] = len(q)
            for c in ("ew", "spy", "top50", "xs", "xs_w"):
                r[f"{c}_{t}"] = q[c].mean() if len(q) else np.nan
        r["note"] = "사건 5건 미만 — 해석 안 함" if len(ev) < 5 else "참고"
        rows.append(r)
    R = pd.DataFrame(rows); R.to_csv(G.OUT / "32_screener_by_regime.csv", index=False)
    print(f"앵커 {lo}~{hi} {len(P)}개 · 전체:", {k: round(v, 4) if isinstance(v, float) else v for k, v in base.items()}); print(R[["id", "days_on", "events", "anchors_on", "anchors_off", "ew_on", "ew_off", "spy_on", "spy_off", "xs_on", "xs_off", "xs_w_on", "xs_w_off", "note"]].round(4).to_string())
    q = S["20240801":].groupby(lambda d: f"{d[:4]}Q{(int(d[4:6]) + 2) // 3}").mean().round(2); q.insert(0, "SPY수익", X.SPY["20240731":].pct_change().dropna().groupby(lambda d: f"{d[:4]}Q{(int(d[4:6]) + 2) // 3}").apply(lambda a: (1 + a).prod() - 1).round(3))
    q["EW20평균"] = P.ew.groupby(lambda d: f"{d[:4]}Q{(int(d[4:6]) + 2) // 3}").mean().round(4); q["top50초과"] = P["xs"].groupby(lambda d: f"{d[:4]}Q{(int(d[4:6]) + 2) // 3}").mean().round(4); q.to_csv(G.OUT / "33_regime_share_by_quarter.csv"); print(q.to_string())
    rec = pd.read_csv(G.OUT / "31_recorded_top50.csv", dtype={"date": str}).set_index("date").rec_top50; rec = rec - Y.R20.reindex(rec.index); print("실제 기록 상위50 − SPY, 20세션:", round(rec.mean(), 4), len(rec), rec.index[0], rec.index[-1])
