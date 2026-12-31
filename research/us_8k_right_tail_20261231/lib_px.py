# -*- coding: utf-8 -*-
"""lib_px.py — 시세 행렬 · 당시 가격 복원 · 가드 · 비교군 · 수익(SPEC §1). DB 는 mode=ro. form4_cluster_buy_20261231/lib_px.py 를 바탕으로 고쳤다."""
import hashlib
import os
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

CUT, START, HS = "20230713", "20231101", (20, 40, 60)
WIN, LOSS = 0.50, -0.40                                   # 주 문턱 — 세 기간 모두 같다
WIN_S, LOSS_S = {20: 0.30, 40: 0.40, 60: 0.50}, {20: -0.25, 40: -0.33, 60: -0.40}      # 참고: 기간에 맞춰 줄인 문턱(Form 4 연구와 같은 값)
KEYS = ("U", "Uw", "pW", "pL", "pWs", "pLs")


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


def load(src, log):
    """시세를 날 × 종목 행렬로 흘려 넣는다(표로 한꺼번에 올리지 않는다). 환경변수 PX_CACHE 가 있으면 그 폴더에 남겨 다시 쓴다(값은 같다)."""
    cache = os.environ.get("PX_CACHE")
    f = Path(cache) / "px.npz" if cache else None
    if f and f.exists():
        z = np.load(f)
        D, syms, C, V = z["D"].tolist(), z["syms"].tolist(), z["C"], z["V"]
        si = pd.DataFrame(dict(s=z["ss"], k=z["sk"], a=z["sa"]))
    else:
        c = ro(src, "us_ohlcv.db")
        cnt = c.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE date>=? GROUP BY date ORDER BY date", (CUT,)).fetchall()
        top = max(n for _, n in cnt)
        D = [d for d, n in cnt if n >= 0.10 * top]
        log(f"행수 10% 미만으로 뺀 날 {[d for d, n in cnt if n < 0.10 * top]}")
        di, sj, ns = {d: i for i, d in enumerate(D)}, {}, 12000
        C, V = np.full((len(D), ns), np.nan), np.zeros((len(D), ns))
        cur = c.execute("SELECT symbol, date, close, volume FROM daily_ohlcv NOT INDEXED WHERE date>=? AND close>0", (CUT,))
        while rows := cur.fetchmany(50000):
            for s, d, x, v in rows:
                i = di.get(d)
                if i is not None:
                    j = sj.setdefault(s, len(sj))
                    C[i, j], V[i, j] = x, v or 0
        syms = sorted(sj)
        order = [sj[s] for s in syms]
        C, V = C[:, order], V[:, order]
        si = pd.read_sql_query("SELECT settlement_date s, symbol k, avg_daily_vol a FROM short_interest WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND avg_daily_vol>0", c)
        c.close()
        if f:
            np.savez(f, D=np.array(D), syms=np.array(syms), C=C, V=V, ss=si.s.to_numpy(str), sk=si.k.to_numpy(str), sa=si.a.to_numpy(float))
    log(f"거래일 {len(D)}일 {D[0]} ~ {D[-1]} · 종목 {len(syms):,}")
    return D, syms, C, V, si


class Market:
    def __init__(self, src, log=print, returns=True):
        self.D, self.syms, C, V, si = load(src, log)
        D, syms = self.D, self.syms
        self.sj, self.di = {s: j for j, s in enumerate(syms)}, {d: i for i, d in enumerate(D)}
        nd, ns = C.shape
        has = ~np.isnan(C)
        self.C, self.has, self.nd, self.ns = C, has, nd, ns
        self.FAC = FAC = self.factor(si, V)

        def roll(x, k):
            cs = np.vstack([np.zeros((1, ns)), np.cumsum(x, axis=0)])
            hi = np.arange(nd) + 1
            return cs[hi] - cs[np.maximum(hi - k, 0)]
        n20 = roll(has.astype(float), 20)
        with np.errstate(invalid="ignore", divide="ignore"):
            self.A20 = np.where(n20 > 0, roll(np.where(has, C * V, 0.0), 20) / n20, np.nan)
            lr = np.vstack([np.full((1, ns), np.nan), np.log(C[1:] / C[:-1])])
            self.NOM = C / FAC                             # 당시 가격(복원)
        ok = ~np.isnan(lr)                                 # 변동성: 21봉 자리 안의 이웃한 두 날 수익 20개, 표본 표준편차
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
        self.G, self.Gold = np.zeros((nd, ns), bool), np.zeros((nd, ns), bool)      # Gold = 분할 반영 종가로 $5 를 보던 옛 가드(모양 점검용)
        for i in range(1, nd):
            g = i - 1
            with np.errstate(invalid="ignore"):
                q = C[i] / C[g]
                base = has[g] & (n20[g] >= 15) & (self.A20[g] >= 1_000_000) & ~(late & (D[i] < fl)) & has[i] & (q >= 0.2) & (q <= 5)
                self.G[i], self.Gold[i] = base & (self.NOM[g] >= 5), base & (C[g] >= 5)
        g = self.di[START] - 1
        base = has[g] & (self.NOM[g] >= 5) & (np.nan_to_num(self.A20[g]) >= 1_000_000)
        share = has[g - 20, base].mean()
        log(f"첫 진입일 {START} 점검: 가드 전 종목 {base.sum()} 중 21거래일 앞 봉 있음 {share:.2%} · 가드 통과 {self.G[g + 1].sum()}(옛 가드 {self.Gold[g + 1].sum()})")
        if share < 0.90:
            raise SystemExit("90% 미만 — 멈춤(SPEC §1)")
        self.i0 = self.di[START]
        self.month = np.array([d[:6] for d in D])
        if not returns:
            return
        self.Cff = pd.DataFrame(C).ffill().to_numpy()
        mk = ro(src, "us_market.db")
        spx = pd.read_sql_query("SELECT * FROM market_daily WHERE series='SPX'", mk)
        mk.close()
        col = next(x for x in ("close", "value") if x in spx.columns)
        self.spx = pd.Series(spx[col].to_numpy(float), index=spx.date.astype(str)).reindex(D).ffill().to_numpy()
        self.build(self.G)

    def factor(self, si, V):
        """당시 주수 ÷ 분할 반영 주수 = (FINRA 그 결제 기간 평균거래량) ÷ (같은 기간 야후 평균거래량). 0.8 ~ 1.25 는 1 로. 못 구한 기간은 그 종목의 뒤쪽으로 가장 가까운 구한 배수, 뒤에 없으면 1."""
        D, ns = np.array(self.D), self.ns
        key = {s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(self.syms)}
        si = si.assign(j=si.k.map(key)).dropna(subset=["j"])
        ends = sorted(si.s.unique())
        F, self.fac_known = np.ones((self.nd, ns)), np.zeros((self.nd, ns), bool)
        prev, blocks = "00000000", []
        for e in ends:
            ix = np.flatnonzero((D > prev) & (D <= e))
            prev = e
            if not len(ix):
                continue
            n = self.has[ix].sum(0)
            with np.errstate(invalid="ignore", divide="ignore"):
                yv = V[ix].sum(0) / n
            a = np.full(ns, np.nan)
            q = si[si.s == e]
            a[q.j.astype(int)] = q.a
            with np.errstate(invalid="ignore", divide="ignore"):
                r = np.where((n >= 5) & (yv > 0), a / yv, np.nan)
            known = np.isfinite(r)
            blocks.append((ix, np.where((r >= 0.8) & (r <= 1.25), 1.0, r), known))
        nxt = np.ones(ns)
        for ix, r, known in reversed(blocks):
            nxt = np.where(known, r, nxt)
            F[ix], self.fac_known[ix] = nxt, known
        return F

    def cells(self, G, lag):
        """거래대금 × 변동성 5분위 칸. lag=1 이면 진입 전날, 0 이면 진입일 값으로 나눈다."""
        out = np.full((self.nd, self.ns), -1, np.int16)
        for i in range(self.i0, self.nd):
            v = self.VOL[i - lag]
            ok = G[i] & ~np.isnan(v)
            a, b = quint(self.A20[i - lag], ok), quint(v, ok)
            out[i, ok] = a[ok] * 5 + b[ok]
        return out

    def build(self, G):
        nd, ns = self.nd, self.ns
        self.cell, self.cellD = self.cells(G, 1), self.cells(G, 0)
        self.R, self.Rw, self.agg = {}, {}, {}
        for h in HS:
            R, Rw = np.full((nd, ns), np.nan), np.full((nd, ns), np.nan)
            u = {k: np.full(nd, np.nan) for k in KEYS + ("q5", "q25", "q50", "q75", "q95", "spx")}
            m, md = ({k: np.full((nd, 25), np.nan) for k in KEYS} for _ in range(2))
            for i in range(self.i0, nd - h):
                j = np.flatnonzero(G[i])
                r = self.Cff[i + h, j] / self.C[i, j] - 1
                lo, hi = np.percentile(r, [1, 99])
                w = np.clip(r, lo, hi)
                R[i, j], Rw[i, j] = r, w
                val = dict(U=r, Uw=w, pW=r >= WIN, pL=r <= LOSS, pWs=r >= WIN_S[h], pLs=r <= LOSS_S[h])
                for k, x in val.items():
                    u[k][i] = x.mean()
                u["q5"][i], u["q25"][i], u["q50"][i], u["q75"][i], u["q95"][i] = np.percentile(r, [5, 25, 50, 75, 95])
                u["spx"][i] = self.spx[i + h] / self.spx[i] - 1
                for cell, t in ((self.cell, m), (self.cellD, md)):
                    c = cell[i, j]
                    k = c >= 0
                    n = np.bincount(c[k], minlength=25)
                    with np.errstate(invalid="ignore", divide="ignore"):
                        for name, x in val.items():
                            t[name][i] = np.bincount(c[k], x[k].astype(float), 25) / n
            self.R[h], self.Rw[h], self.agg[h] = R, Rw, (u, m, md)
