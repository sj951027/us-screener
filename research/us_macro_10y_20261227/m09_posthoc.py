# -*- coding: utf-8 -*-
"""m09_posthoc.py — 결과를 본 **뒤에** 더한 점검(판정에 쓰지 않음).
 ① A13·A14·A10 의 급락 확률 초과분이 '방향'인지 '뒤 변동성'인지: VIX 칸을 맞춘 V20(뒤 20세션 실현변동성) · R20
 ② 하락 사이클 빼기: 2000-02 · 2007-09 · 2020 · 2022 를 하나씩 뺀 D_vix(T20)
 ③ 야후가 빠뜨린 2012-11 HYG·LQD 배당(독립 재확인이 찾음)을 앞달 값으로 메운 A05
 ④ 지금 상태: 마지막 세션의 재료 값과 켜진 감지기"""
import sys
import numpy as np, pandas as pd
import m03_signals as G, m04_stats as T, m05_detect as M
sys.stdout.reconfigure(encoding="utf-8"); X, F, S, Y, C, r = M.ctx(); v = X.VIX.to_numpy(); vb = np.digitize(v, M.BINS).astype(float); rows = []
for k in ("A10", "A13", "A14"):
    for yn in ("V20", "R20", "T20"):
        ok = (S[k].notna() & Y[yn].notna()).to_numpy(); s, y = S[k].to_numpy()[ok], Y[yn].to_numpy()[ok]; _, dv, _ = T.boot(s, y, B=20000, seed=3, vbin=vb[ok], nb=10); rows.append((k, "VIX 맞춤 " + yn, T.diff_vix(s, y, vb[ok], 10), *T.ci(dv)))
    for nm, a, b in (("2000-03~2002-10", "20000324", "20021009"), ("2007-10~2009-03", "20071009", "20090309"), ("2020-02~03", "20200219", "20200323"), ("2022", "20220103", "20221012")):
        ok = (S[k].notna() & Y.T20.notna()).to_numpy() & ~((X.index >= a) & (X.index <= b)); s, y = S[k].to_numpy()[ok], Y.T20.to_numpy()[ok]; _, dv, _ = T.boot(s, y, B=20000, seed=3, vbin=vb[ok], nb=10); rows.append((k, f"T20, {nm} 빼고", T.diff_vix(s, y, vb[ok], 10), *T.ci(dv)))
R = pd.DataFrame(rows, columns="id what D lo hi".split()); R.to_csv(G.OUT / "34_posthoc.csv", index=False); print(R.round(4).to_string())
import sqlite3
con = sqlite3.connect(f"file:{G.DB.as_posix()}?mode=ro", uri=True); X2 = X.copy()
for s in ("HYG", "LQD"):
    d, c = [con.execute(q, (s,)).fetchone()[0] for q in ("SELECT value FROM action WHERE symbol=? AND kind='div' AND date<'20121101' ORDER BY date DESC LIMIT 1", "SELECT close FROM price_daily WHERE source='YAHOO' AND symbol=? AND date='20121031'")]; X2.loc[X2.index < "20121101", s] *= 1 - d / c; print(s, "2012-11 메운 배당", d)
a = G.signals(X2, G.features(X2)); print("A05 달라진 날", int((a.A05 != S.A05).where(S.A05.notna()).sum()), "· B04", int((a.B04 != S.B04).where(S.B04.notna()).sum()))
print("마지막 세션", X.index[-1], F.iloc[-1].round(4).to_dict(), "켜짐:", [k for k in S if S[k].iloc[-1] == 1])
w = S["20261006":]; print("2026-10-06 고점 뒤 켜진 날:", {k: (int(w[k].sum()), w.index[w[k] == 1][0]) for k in w if w[k].sum()})
print("전체 T20 기저율", round(Y.T20.mean(), 4), "R20", round(Y.R20.mean(), 4))
# ── 보고서 검토(2026-12-27) 뒤에 더한 확인 — 역시 판정에 쓰지 않음 ──
import m05c_overlay_cycles as OV
out = []
for k in ("A10", "A13", "A14"):
    ok = (S[k].notna() & Y.R20.notna()).to_numpy(); s, y, b = S[k].to_numpy()[ok], Y.R20.to_numpy()[ok], vb[ok]; h = len(s) // 2; dv = T.boot(s, y, B=50000, seed=3, vbin=b, nb=10)[1]
    out.append((k, "VIX 맞춤 R20: 앞반/뒤반", T.diff_vix(s[:h], y[:h], b[:h], 10), T.diff_vix(s[h:], y[h:], b[h:], 10))); out.append((k, "VIX 맞춤 R20: 0.05/22 구간", *T.ci(dv, .05 / 22)))
w = 1 - S.A13.shift(2); q = pd.DataFrame(dict(w=w, r=X.SPY.pct_change(), c=X.IRX.shift(1) / 100 / 252)).dropna()
for a, b in (("20000101", "20091231"), ("20100101", "20261224")):
    z = q[(q.index >= a) & (q.index <= b)]; m = z.w.mean(); o = z.w * z.r + (1 - z.w) * z.c - 5e-4 * z.w.diff().abs().fillna(0)
    for nm, x in (("규칙", o), ("같은 비중", m * z.r + (1 - m) * z.c), ("보유", z.r)):
        p = OV.perf(x.to_numpy(), z.c.to_numpy()); out.append(("A13", f"덧씌우기 {a[:4]}~{b[:4]} {nm}: 연수익/최대낙폭", p["cagr"], p["mdd"]))
lam = np.linalg.eigvalsh(S.dropna().corr().to_numpy()); pr = lam[lam > 1e-12] / lam.sum(); out.append(("전체", "실질 감지기 수: 제곱합식/엔트로피식", lam.sum() ** 2 / (lam ** 2).sum(), np.exp(-(pr * np.log(pr)).sum())))
con = sqlite3.connect(f"file:{G.DB.as_posix()}?mode=ro", uri=True); pc = pd.read_sql("SELECT date,close FROM price_daily WHERE source='YAHOO' AND symbol='SPY'", con).set_index("date").close.reindex(X.index)
a13p = (pc < pc.rolling(200).mean()).astype(float).where(pc.rolling(200).mean().notna()); j = a13p.notna() & S.A13.notna(); out.append(("A13", "배당 뺀 종가 200일선: 켜진 날/달라진 날", a13p[j].sum(), (a13p[j] != S.A13[j]).sum()))
P = pd.read_csv(G.OUT / "30_screener_anchors.csv", dtype={"date": str}).set_index("date"); P = P[P.ew.notna()]; q = P[~P.index.str.startswith("202504")]
for k in ("A01", "A13", "A17", "A09"):
    a, b = P[S[k].reindex(P.index) == 1], q[S[k].reindex(q.index) == 1]; out.append((k, f"보유 구간 켜진 앵커 {len(a)}→{len(b)}개(2025-04 빼기): 동일가중", a.ew.mean(), b.ew.mean())); out.append((k, "  〃 상위50−동일가중", (a.top50 - a.ew).mean(), (b.top50 - b.ew).mean()))
E2 = pd.DataFrame(out, columns="id what v1 v2".split()); E2.to_csv(G.OUT / "35_posthoc_review.csv", index=False, encoding="utf-8-sig"); print(E2.round(4).to_string())
