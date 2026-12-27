# -*- coding: utf-8 -*-
"""k02_core.py — SPEC §1·§3·§4 의 자료 · 보유월 · 신호 · 비중. 실행하면 신호·비중의 빈도만 출력한다(수익 없음)."""
import hashlib, sqlite3, sys
from pathlib import Path
import numpy as np, pandas as pd
HERE = Path(__file__).resolve().parent; OUT = HERE / "out"
KF, MACRO = HERE.parent / "ken_french_mom.db", HERE.parent / "us_macro_10y.db"
P10, F3, MOM = "10_Portfolios_Prior_12_2_Daily", "F-F_Research_Data_Factors_daily", "F-F_Momentum_Factor_daily"
VW, EW = "Average Value Weighted Returns -- Daily", "Average Equal Weighted Returns -- Daily"
RULES, RULES90, SIG = [f"P{i}" for i in range(1, 8)], ["P8", "P9", "P10"], [f"S{i}" for i in range(1, 11)]
ro = lambda p: sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


SHA = {KF: "bb273b0de4244ebe7ba81f7c8700966d58692b3e976c4224cd46b9b05fbd4975", MACRO: "d252719bde21165b08c207fcfccd243bba78e7e015c49893ec80f98a12ba5f86"}


def load():
    """세션 축의 일수익 표(소수). 모멘텀 자료가 없는 첫 넉 달은 NaN."""
    for f, h in SHA.items():
        assert hashlib.sha256(f.read_bytes()).hexdigest() == h, f"자료 판이 다름: {f}"
    c = ro(KF); q = pd.read_sql("SELECT file,block,col,date,ret FROM daily WHERE length(date)=8 AND file IN(?,?,?)", c, params=(P10, F3, MOM)); q["ret"] /= 100
    f = q[q.file == F3].pivot(index="date", columns="col", values="ret"); D = pd.DataFrame(index=f.index); D["RF"], D["Mkt"] = f["RF"], f["Mkt-RF"] + f["RF"]
    for b, t in ((VW, ""), (EW, "e")):
        p = q[(q.file == P10) & (q.block == b)].pivot(index="date", columns="col", values="ret").reindex(D.index); D["Hi" + t], D["Lo" + t] = p["Hi PRIOR"], p["Lo PRIOR"]
        if t:
            D["Ue"] = p.mean(axis=1, skipna=False)
    D["Mom"] = q[q.file == MOM].set_index("date").ret.reindex(D.index); D["WML"], D["HM"], D["WMLe"] = D.Hi - D.Lo, D.Hi - D.Mkt, D.Hie - D.Loe
    m = pd.read_sql("SELECT source||':'||symbol k,date,close FROM price_daily WHERE symbol IN('VIX','VIXCLS','^VIX','VIX3M','VXVCLS','^VIX3M')", ro(MACRO)).pivot(index="date", columns="k", values="close").reindex(D.index)
    D["VIX"] = m["CBOE:VIX"].fillna(m["FRED:VIXCLS"]).fillna(m["YAHOO:^VIX"]); D["VIX3M"] = m["CBOE:VIX3M"].fillna(m["FRED:VXVCLS"]).fillna(m["YAHOO:^VIX3M"])
    return D


def months(D):
    """e_m 의 위치(달력 월 마지막 세션)와 월 이름."""
    ym = pd.Series(D.index.str[:6], index=range(len(D))); return ym.drop_duplicates(keep="last").index.to_numpy(), ym.drop_duplicates(keep="last").to_numpy()


def prior_q(x, q=.8, minn=60):
    """그 달을 뺀 앞 월말 값들의 확장 분위."""
    v = x.to_numpy(float); out = np.full(len(v), np.nan)
    for i in range(len(v)):
        p = v[:i][np.isfinite(v[:i])]
        if len(p) >= minn:
            out[i] = np.quantile(p, q)
    return pd.Series(out, index=x.index)


def sd126(x):
    return x.rolling(126).std(ddof=1)


def flag(c, *need):
    ok = np.logical_and.reduce([np.asarray(pd.notna(n)) for n in need]); return np.where(ok, np.asarray(c, float), np.nan)


def signals(D, s10_from="200712"):
    e, ym = months(D); at = lambda s: pd.Series(s.to_numpy()[e], index=ym); I = (1 + D.Mkt).cumprod(); S = pd.DataFrame(index=ym)
    i = at(I); r24 = i / i.shift(24) - 1; sm, sw = at(sd126(D.Mkt)), at(sd126(D.WML)); q1, q2 = prior_q(sm), prior_q(sw)
    S["S1"] = flag(r24 < 0, r24); S["S2"] = flag(sm >= q1, sm, q1); S["S3"] = flag((r24 < 0) & (sm >= q1), r24, q1)
    ma = at(I.rolling(200).mean()); S["S4"] = flag(i < ma, ma); S["S5"] = flag(sw >= q2, sw, q2)
    r21 = at(I / I.shift(21) - 1); S["S6"] = flag((r24 < 0) & (r21 >= .05), r24, r21); mx = at(I.rolling(252).max()); S["S7"] = flag(i <= .8 * mx, mx)
    v, v20 = at(D.VIX), at(D.VIX.rolling(20).max()); S["S8"] = flag(v >= 30, v); S["S9"] = flag((v20 >= 30) & (v <= .75 * v20), v20); t = at(D.VIX / D.VIX3M); S["S10"] = flag(t >= 1, t); S.loc[S.index < s10_from, "S10"] = np.nan
    return S, dict(r24=r24, sm=sm, sw=sw)


def hold(D, x, lag=2):
    """보유월(e_m+lag … e_{m+1}+lag−1) 일수익 묶음의 (시작, 끝+1) 위치와 Π(1+x)−1."""
    e, ym = months(D); a, b = e[:-1] + lag, e[1:] + lag; ok = b <= len(D); a, b = a[ok], b[ok]; v = x.to_numpy(float)
    return pd.Series([np.prod(1 + v[i:j]) - 1 for i, j in zip(a, b)], index=ym[:-1][ok]), a, b


def weights(D, S, X):
    """X('WML'·'HM' 등 일수익 열)에 대한 규칙별 비중. 월 이름은 판단한 달."""
    e, ym = months(D); s = pd.Series(sd126(D[X]).to_numpy()[e], index=ym); W = pd.DataFrame(index=ym); W["P0"] = np.where(s.notna(), 1., np.nan)
    n = s.notna().cumsum().shift(1); W["P1"] = (s.expanding().mean().shift(1).where(n >= 60) / s).clip(upper=2)
    m2 = pd.Series(sd126(D.Mkt).to_numpy()[e], index=ym) ** 2; z = (S.S1 * m2).to_numpy(); y = hold(D, D[X])[0].reindex(ym).to_numpy(); raw = np.full(len(ym), np.nan)
    for i in range(len(ym)):
        g = np.isfinite(z[:max(i - 1, 0)]) & np.isfinite(y[:max(i - 1, 0)])                       # j ≤ i−2
        if g.sum() >= 120 and np.isfinite(z[i]) and np.isfinite(s.iloc[i]):
            zz, yy = z[:i - 1][g], y[:i - 1][g]; b = ((zz - zz.mean()) * (yy - yy.mean())).sum() / ((zz - zz.mean()) ** 2).sum(); raw[i] = (yy.mean() + b * (z[i] - zz.mean())) / s.iloc[i] ** 2
    raw = pd.Series(raw, index=ym); W["P2"] = (raw / raw.abs().expanding().mean().shift(1).where(raw.notna().cumsum().shift(1) >= 12)).clip(-1, 2)
    for p, k in zip(["P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10"], ["S1", "S3", "S4", "S5", "S6", "S8", "S9", "S10"]):
        W[p] = 1 - S[k]
    return W.where(s.notna())


def spells(s, gap=12):
    """켜진 묶음 수: 앞 gap 개월에 켜진 달이 없으면 새 묶음."""
    on = np.flatnonzero(np.asarray(s) == 1); return int((np.diff(on, prepend=-999) > gap).sum())


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); D = load(); S, _ = signals(D); e, ym = months(D); print("세션", len(D), "월말", len(ym), ym[0], ym[-1], "보유월", len(hold(D, D.Mkt)[0]))
    print(pd.DataFrame({k: dict(first=S[k].first_valid_index(), n=int(S[k].notna().sum()), on=int((S[k] == 1).sum()), spells=spells(S[k]), nan_after=int(S[k][S[k].first_valid_index():].isna().sum()), now=S[k].iloc[-1]) for k in S}).T.to_string())
    for X in ("WML", "HM"):
        W = weights(D, S, X); print(X); print(pd.DataFrame({k: dict(first=W[k].first_valid_index(), n=int(W[k].notna().sum()), mean=round(W[k].mean(), 4), turn=round(W[k].dropna().diff().abs().sum(), 3), min=round(W[k].min(), 3), max=round(W[k].max(), 3)) for k in W}).T.to_string())
