# -*- coding: utf-8 -*-
"""m03_signals.py — SPEC.md §1~§4 의 재료·결과 변수·감지기 22개. DB 는 읽기 전용."""
import sqlite3, sys
from bisect import insort
from pathlib import Path
import numpy as np, pandas as pd
HERE = Path(__file__).resolve().parent
DB, OUT = HERE.parent / "us_macro_10y.db", HERE.parent / "out_macro_10y"
SECT9 = "XLK XLF XLE XLV XLI XLP XLY XLU XLB".split()
ALARM, REBOUND = [f"A{i:02d}" for i in range(1, 18)], [f"B{i:02d}" for i in range(1, 6)]


def load():
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    P = pd.read_sql("SELECT source||':'||symbol k, date, close, adj_close FROM price_daily", con)
    con.close()
    C, A = P.pivot(index="date", columns="k", values="close"), P.pivot(index="date", columns="k", values="adj_close")
    S = C.index[C["YAHOO:^GSPC"].notna()]
    raw = C
    C, A = C.reindex(S), A.reindex(S)
    X = pd.DataFrame(index=S)
    for s in "SPY IWM HYG LQD".split() + SECT9:
        X[s] = A["YAHOO:" + s]
    X["VIX"] = C["CBOE:VIX"].fillna(C["FRED:VIXCLS"]).fillna(C["YAHOO:^VIX"])   # 메우는 날 4일
    X["VIX3M"] = C["CBOE:VIX3M"].fillna(C["FRED:VXVCLS"]).fillna(C["YAHOO:^VIX3M"])
    X["VIX9D"] = C["CBOE:VIX9D"]
    for a, b in (("TNX", "^TNX"), ("IRX", "^IRX"), ("DXY", "DX-Y.NYB")):
        X[a] = C["YAHOO:" + b].ffill(limit=3)
    X["BAA"] = C["FRED:BAA10Y"].ffill(limit=5).shift(2)          # 다음 영업일 17시 ET 무렵 발표
    X["GSPC"] = C["YAHOO:^GSPC"]
    return X


def expq(x, q, minn=252):
    """t−1 까지의 유효값 분위(확장 창). 유효값이 minn 개 미만이면 결측."""
    v, buf, out = x.to_numpy(float), [], np.full(len(x), np.nan)
    for i, a in enumerate(v):
        n = len(buf)
        if n >= minn:
            h = (n - 1) * q; lo = int(h); hi = min(lo + 1, n - 1)
            out[i] = buf[lo] + (h - lo) * (buf[hi] - buf[lo])
        if a == a:
            insort(buf, a)
    return pd.Series(out, index=x.index)


def tri(cond, *need):
    """조건을 1/0 으로, 재료가 하나라도 결측이면 NaN."""
    ok = np.logical_and.reduce([pd.Series(n).notna().to_numpy() for n in need])
    return pd.Series(np.where(ok, np.asarray(cond, float), np.nan), index=need[0].index)


def features(X):
    F = pd.DataFrame(index=X.index)
    r = np.log(X.SPY).diff()
    F["VIX"], F["ts"], F["ts9"] = X.VIX, X.VIX / X.VIX3M, X.VIX9D / X.VIX
    F["rv20"] = r.rolling(20).std(ddof=1) * np.sqrt(252)
    F["cr20"] = (X.HYG / X.HYG.shift(20)) / (X.LQD / X.LQD.shift(20)) - 1
    F["baa20"] = X.BAA - X.BAA.shift(20)
    F["slope"] = X.TNX - X.IRX
    F["tnx20"] = X.TNX - X.TNX.shift(20)
    F["dd"] = X.SPY / X.SPY.rolling(252).max() - 1
    F["ddiwm"] = X.IWM / X.IWM.rolling(252).max() - 1
    F["rel60"] = (X.IWM / X.IWM.shift(60)) / (X.SPY / X.SPY.shift(60)) - 1
    F["sma200"], F["sma50"] = X.SPY.rolling(200).mean(), X.SPY.rolling(50).mean()
    F["gap200"] = X.SPY / F.sma200 - 1
    for n in (200, 20):
        m = X[SECT9].rolling(n).mean()
        F[f"W{n}"] = (X[SECT9] > m).sum(axis=1).where(m.notna().all(axis=1) & X[SECT9].notna().all(axis=1)).astype(float)
    F["dxy60"] = X.DXY / X.DXY.shift(60) - 1
    return F


BASE = dict(a01=1., a02=1., a03=30, q=.9, a07=0., a08=21, a10=-.10, a11=-.15, a13=0., a14=20, a15=3, a17=3, b01=10, b02=.75, b03=-.10, b04=20, b05=(9, 1))


def signals(X, F, slope=None, **kw):
    k = {**BASE, **kw}; q0 = k["q"]; sl = F.slope if slope is None else slope
    s = pd.DataFrame(index=X.index)
    s["A01"] = tri(F.ts >= k["a01"], F.ts)
    s["A02"] = tri(F.ts9 >= k["a02"], F.ts9)
    s["A03"] = tri(F.VIX >= k["a03"], F.VIX)
    for a, x, q, up in (("A04", F.rv20, q0, 1), ("A05", F.cr20, round(1 - q0, 4), 0), ("A06", F.baa20, q0, 1), ("A09", F.tnx20, q0, 1), ("A12", F.rel60, round(1 - q0, 4), 0), ("A16", F.dxy60, q0, 1)):
        x = x.round(6); Q = expq(x, q).round(6)                  # 동률이 부동소수 찌꺼기로 갈리지 않게
        s[a] = tri(x >= Q if up else x <= Q, x, Q)
    s["A07"] = tri(sl < k["a07"], sl)
    neg = tri(sl < 0, sl).rolling(126).sum().shift(1)
    s["A08"] = tri((sl >= 0) & (neg >= k["a08"]), sl, neg)
    s["A10"] = tri(F.dd <= k["a10"], F.dd)
    s["A11"] = tri(F.ddiwm <= k["a11"], F.ddiwm)
    s["A13"] = tri(X.SPY < F.sma200 * (1 + k["a13"]), F.sma200)
    s["A14"] = tri(F.sma200 < F.sma200.shift(k["a14"]), F.sma200, F.sma200.shift(k["a14"]))
    s["A15"] = tri(F.W200 <= k["a15"], F.W200)
    five = s[["A01", "A04", "A05", "A13", "A15"]]
    s["A17"] = (five.sum(axis=1) >= k["a17"]).astype(float).where(five.notna().all(axis=1))
    m = F.ts.rolling(k["b01"]).max().shift(1)
    s["B01"] = tri((F.ts < 1) & (m >= 1), F.ts, m)
    m = F.VIX.rolling(20).max()
    s["B02"] = tri((m >= 30) & (F.VIX <= k["b02"] * m), m)
    m = F.dd.rolling(60).min()
    s["B03"] = tri((m <= k["b03"]) & (X.SPY > F.sma50), m, F.sma50)
    m = s.A05.rolling(k["b04"]).max().shift(1)
    s["B04"] = tri((F.cr20 > 0) & (m >= 1), F.cr20, m)
    m = F.W20.rolling(10).min().shift(1)
    s["B05"] = tri((F.W20 >= k["b05"][0]) & (m <= k["b05"][1]), F.W20, m)
    return s[ALARM + REBOUND]


def stress_controls(X, F, S):
    """SPEC §5 D_state: 같은 스트레스 상태인데 아직 안 켜진 날(1/0)."""
    ts, v20, d60 = F.ts, F.VIX.rolling(20).max(), F.dd.rolling(60).min()
    a5, w = S.A05.rolling(20).max().shift(1), F.W20.rolling(10).min().shift(1)
    return pd.DataFrame(dict(B01=ts >= 1, B02=(v20 >= 30) & (F.VIX > .75 * v20), B03=(d60 <= -.10) & (X.SPY <= F.sma50),
                             B04=(a5 >= 1) & (F.cr20 <= 0), B05=(w <= 1) & (F.W20 < 9))).astype(float)


def outcomes(P):
    v, n = P.to_numpy(float), len(P)
    Y = pd.DataFrame(index=P.index)
    e = np.r_[v[1:], np.nan]                                  # t+1 종가
    for h in (5, 20, 60):
        f = np.full((n, h), np.nan)
        for k in range(1, h + 1):
            f[:n - 1 - k, k - 1] = v[1 + k:]
        rel = f / e[:, None] - 1
        Y[f"R{h}"], Y[f"M{h}"] = rel[:, -1], np.where(np.isnan(rel).any(axis=1), np.nan, np.min(rel, axis=1))
    Y["T20"] = (Y.M20 <= -.05).astype(float).where(Y.M20.notna())
    Y["T60"] = (Y.M60 <= -.10).astype(float).where(Y.M60.notna())
    lr = np.log(P).diff()
    Y["V20"] = lr.rolling(20).std(ddof=1).shift(-21) * np.sqrt(252)
    return Y


def onsets(s, gap=20):
    """켜짐 시작 위치: s=1 이고 직전 gap 세션이 전부 0(또는 결측)."""
    on = np.asarray(s) == 1
    c = np.r_[0, np.cumsum(on)]
    i = np.arange(len(on))
    return np.flatnonzero(on & (c[i] - c[np.maximum(i - gap, 0)] == 0))


if __name__ == "__main__":      # 신호 빈도만 출력(수익은 계산하지 않는다)
    sys.stdout.reconfigure(encoding="utf-8")
    X = load(); F = features(X); s = signals(X, F)
    print(pd.DataFrame({k: dict(first=s[k].first_valid_index(), last=s[k].last_valid_index(), n=int(s[k].notna().sum()), on=int((s[k] == 1).sum()),
          pct=round(100 * s[k].mean(), 1), onsets=len(onsets(s[k])), now=s[k].iloc[-1]) for k in s}).T.to_string())
