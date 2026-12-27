# -*- coding: utf-8 -*-
"""m06_panel.py — SPEC §10: 정본 사본(읽기 전용)에서 앵커별 유니버스 EW · us_mus_v0 식 상위 50 의 이후 20세션 수익을 뽑는다.
    python m06_panel.py <정본 us-screener-data 폴더>
가드·점수식은 us_notify_test.rank_at 과 같다. 다음 거래일 종가 진입. 중간에 사라진 종목은 마지막 종가를 유지(ffill 21).
"""
import hashlib, sqlite3, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.stdout.reconfigure(encoding="utf-8")
D, OUT = Path(sys.argv[1]), Path(__file__).resolve().parent.parent / "out_macro_10y"
SHA = "1e9710d12e6c88c381382ee1d81c60f8b744d95f6891700f7d5dd57252e56063"
got = hashlib.sha256((D / "us_ohlcv.db").read_bytes()).hexdigest()
if got != SHA:
    sys.exit(f"정본 판이 다름 {got}")
con = sqlite3.connect(f"file:{(D / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
df = pd.read_sql("SELECT symbol,date,close,adj_close,volume FROM daily_ohlcv WHERE date>='20230713'", con)
rec = pd.read_sql("SELECT date,symbol,rank FROM score_daily WHERE model='us_mus_v0' AND rank<=50", con)
seed = sqlite3.connect(f"file:{(D / 'us_seed.db').as_posix()}?mode=ro", uri=True)
first = pd.read_sql("SELECT symbol,MIN(date) f FROM listing_daily GROUP BY symbol", seed)
first["symbol"] = first.symbol.str.replace(".", "-", regex=False)
born = first.groupby("symbol").f.min(); born = born[born > "20260712"]
C, RAW, V = (df.pivot(index="date", columns="symbol", values=c).astype("float64") for c in ("adj_close", "close", "volume"))
cnt = C.notna().sum(axis=1); keep = cnt >= .1 * cnt.max()
C, RAW, V = C[keep], RAW[keep], V[keep]
ds = list(C.index); R = C.pct_change(fill_method=None); AMT = RAW * V; Cf = C.ffill(limit=21)
print("시세", C.shape, ds[0], ds[-1], "새 코드", len(born))


def rank_at(k, d):
    w = R.iloc[k - 20:k + 1]; n = w.notna().sum(); amt = AMT.iloc[k - 19:k + 1].mean()
    liquid = (RAW.iloc[k] >= 5) & (amt >= 1e6)
    ok = liquid & (w.std(ddof=1) >= .003) & ((w == 0).sum() / n.where(n > 0) <= .5)
    ok &= ~ok.index.isin(born.index[born > d])
    w63 = R.iloc[k - 62:k + 1]
    F = pd.DataFrame({"m": C.iloc[k - 21] / C.iloc[k - 252] - 1, "u": (w63 > 0).sum() / w63.notna().sum(), "s": np.log10(amt.where(amt > 0))})[ok]
    rk = F.rank(pct=True)
    sc = (rk.m + rk.u.fillna(.5) + rk.s.fillna(.5)).dropna().sort_values(ascending=False)
    return sc, float(C.iloc[k - 252][liquid[liquid].index].notna().mean())


wins = lambda y: y.clip(y.quantile(.01), y.quantile(.99))
k0 = next(i for i, d in enumerate(ds) if d >= "20240801")
rows = []
for k in range(k0, len(ds), 5):
    d = ds[k]; sc, cov = rank_at(k, d)
    if k == k0:
        print(f"첫 앵커 {d}: 252세션 전 가격 보유율 {cov:.1%} · 가드 통과 {len(sc)}")
        if cov < .9:
            sys.exit("보유율 90% 미만 — 중단")
    row = dict(date=d, n=len(sc), cover252=round(cov, 4), breadth200=float((C.iloc[k] > C.iloc[k - 199:k + 1].mean())[sc.index].mean()))
    if k + 21 < len(ds):
        y = (Cf.iloc[k + 21] / Cf.iloc[k + 1] - 1)[sc.index].dropna()
        yw = wins(y); top = [s for s in sc.index[:50] if s in y.index]
        row.update(ew=y.mean(), ew_w=yw.mean(), top50=y[top].mean(), top50_w=yw[top].mean(), med=y.median(), p_dn=(y <= -.2).mean())
    rows.append(row)
P = pd.DataFrame(rows); P.to_csv(OUT / "30_screener_anchors.csv", index=False)
r = []                                              # 실제 기록 상위 50(20260713~)
for d, g in rec.groupby("date"):
    if d in C.index and ds.index(d) + 21 < len(ds):
        k = ds.index(d); r.append((d, float((Cf.iloc[k + 21] / Cf.iloc[k + 1] - 1).reindex(g.symbol).mean())))
pd.DataFrame(r, columns=["date", "rec_top50"]).to_csv(OUT / "31_recorded_top50.csv", index=False)
print("앵커", len(P), P.date.iloc[0], P.date.iloc[-1], "수익 있는 앵커", int(P.ew.notna().sum()), "기록 날짜", len(r))
