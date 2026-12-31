# -*- coding: utf-8 -*-
"""lib_px.py — 시세 행렬 · 가드 · 비교군 · 수익(SPEC §1). DB 는 mode=ro."""
import hashlib
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

CUT, START, HS = "20230713", "20231101", (20, 40, 60)
WIN = {20: 0.30, 40: 0.40, 60: 0.50}
LOSS = {20: -0.25, 40: -0.33, 60: -0.40}


def ro(src, name):
    return sqlite3.connect(f"file:{(Path(src) / name).as_posix()}?mode=ro", uri=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while b := fh.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def quint(v, ok):
    """ok 인 종목 안에서 floor(5·rank/n). 동률은 자리 순서(= 종목코드 오름차순)."""
    out = np.full(len(v), -1, dtype=np.int8)
    j = np.flatnonzero(ok)
    order = j[np.argsort(v[j], kind="stable")]
    out[order] = np.floor(5 * np.arange(len(j)) / len(j)).astype(np.int8)
    return out


class Market:
    def __init__(self, src, log=print):
        c = ro(src, "us_ohlcv.db")
        cnt = pd.read_sql_query("SELECT date, COUNT(*) n FROM daily_ohlcv WHERE date>=? GROUP BY date ORDER BY date", c, params=(CUT,))
        keep = cnt.n >= 0.10 * cnt.n.max()
        self.D = D = cnt.date[keep].tolist()
        log(f"거래일 {len(D)}일 {D[0]} ~ {D[-1]} · 행수 10% 미만으로 뺀 날 {cnt.date[~keep].tolist()}")
        df = pd.read_sql_query("SELECT symbol, date, close, volume FROM daily_ohlcv NOT INDEXED WHERE date>=? AND close>0", c, params=(CUT,))
        c.close()
        df = df[df.date.isin(set(D))]
        self.syms = syms = sorted(df.symbol.unique())
        self.sj, self.di = {s: j for j, s in enumerate(syms)}, {d: i for i, d in enumerate(D)}
        nd, ns = len(D), len(syms)
        C, V = np.full((nd, ns), np.nan), np.zeros((nd, ns))
        i, j = df.date.map(self.di).to_numpy(), df.symbol.map(self.sj).to_numpy()
        C[i, j], V[i, j] = df.close.to_numpy(float), df.volume.fillna(0).to_numpy(float)
        has = ~np.isnan(C)
        self.C, self.has, self.nd, self.ns = C, has, nd, ns

        def roll(x, k):
            cs = np.vstack([np.zeros((1, ns)), np.cumsum(x, axis=0)])
            hi = np.arange(nd) + 1
            return cs[hi] - cs[np.maximum(hi - k, 0)]
        n20 = roll(has.astype(float), 20)
        with np.errstate(invalid="ignore", divide="ignore"):
            self.A20 = np.where(n20 > 0, roll(np.where(has, C * V, 0.0), 20) / n20, np.nan)
            lr = np.vstack([np.full((1, ns), np.nan), np.log(C[1:] / C[:-1])])
        # 변동성: 21봉 자리 안의 이웃한 두 날 수익 20개, 표본 표준편차
        ok = ~np.isnan(lr)
        m = roll(ok.astype(float), 20)
        s1, s2 = roll(np.where(ok, lr, 0.0), 20), roll(np.where(ok, lr * lr, 0.0), 20)
        with np.errstate(invalid="ignore", divide="ignore"):
            var = (s2 - s1 * s1 / m) / (m - 1)
        self.VOL = np.where(m >= 10, np.sqrt(np.maximum(var, 0)), np.nan)
        s = ro(src, "us_seed.db")
        first = dict(s.execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"))
        s.close()
        fl = np.array([first.get(x, "00000000") for x in syms])
        late = fl > "20260712"
        self.G = np.zeros((nd, ns), bool)
        for i in range(1, nd):
            g = i - 1
            with np.errstate(invalid="ignore"):
                q = C[i] / C[g]
                self.G[i] = has[g] & (C[g] >= 5) & (n20[g] >= 15) & (self.A20[g] >= 1_000_000) & ~(late & (D[i] < fl)) & has[i] & (q >= 0.2) & (q <= 5)
        g = self.di[START] - 1
        base = has[g] & (C[g] >= 5) & (np.nan_to_num(self.A20[g]) >= 1_000_000)
        share = has[g - 20, base].mean()
        log(f"첫 진입일 {START} 점검: 가드 전 종목 {base.sum()} 중 21거래일 앞 봉 있음 {share:.2%} · 가드 통과 {self.G[g + 1].sum()}")
        if share < 0.90:
            raise SystemExit("90% 미만 — 멈춤(SPEC §1)")
        self.Cff = pd.DataFrame(C).ffill().to_numpy()
        mk = ro(src, "us_market.db")
        spx = pd.read_sql_query("SELECT * FROM market_daily WHERE series='SPX'", mk)
        mk.close()
        col = next(x for x in ("close", "value") if x in spx.columns)
        self.spx = pd.Series(spx[col].to_numpy(float), index=spx.date.astype(str)).reindex(D).ffill().to_numpy()
        self.i0 = self.di[START]
        self.build()

    def build(self):
        nd, ns = self.nd, self.ns
        self.cell = np.full((nd, ns), -1, np.int16)
        self.R, self.Rw, self.agg = {}, {}, {}
        for i in range(self.i0, nd):
            v = self.VOL[i - 1]
            ok = self.G[i] & ~np.isnan(v)
            a, b = quint(self.A20[i - 1], ok), quint(v, ok)
            self.cell[i, ok] = a[ok] * 5 + b[ok]
        for h in HS:
            R, Rw = np.full((nd, ns), np.nan), np.full((nd, ns), np.nan)
            u = {k: np.full(nd, np.nan) for k in ("U", "Uw", "pW", "pL", "q5", "q25", "q50", "q75", "q95", "spx")}
            m = {k: np.full((nd, 25), np.nan) for k in ("U", "Uw", "pW", "pL")}
            for i in range(self.i0, nd - h):
                j = np.flatnonzero(self.G[i])
                r = self.Cff[i + h, j] / self.C[i, j] - 1
                lo, hi = np.percentile(r, [1, 99])
                w = np.clip(r, lo, hi)
                R[i, j], Rw[i, j] = r, w
                W, L = r >= WIN[h], r <= LOSS[h]
                u["U"][i], u["Uw"][i], u["pW"][i], u["pL"][i] = r.mean(), w.mean(), W.mean(), L.mean()
                u["q5"][i], u["q25"][i], u["q50"][i], u["q75"][i], u["q95"][i] = np.percentile(r, [5, 25, 50, 75, 95])
                u["spx"][i] = self.spx[i + h] / self.spx[i] - 1
                c = self.cell[i, j]
                k = c >= 0
                n = np.bincount(c[k], minlength=25)
                with np.errstate(invalid="ignore", divide="ignore"):
                    for name, x in (("U", r), ("Uw", w), ("pW", W), ("pL", L)):
                        m[name][i] = np.bincount(c[k], x[k].astype(float), 25) / n
            self.R[h], self.Rw[h], self.agg[h] = R, Rw, (u, m)
