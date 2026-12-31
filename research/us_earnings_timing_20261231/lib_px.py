# -*- coding: utf-8 -*-
"""lib_px.py — 정본 시세 → 날 × 종목 행렬 · 당시 가격 $5 가드 · us_mus_v0 식 순위. DB 는 전부 mode=ro. 정의는 SPEC.md §1.
us_sector_macro_regime_20261231/lib_data.py 의 Stocks 를 옮겨 와 시가(open)를 더하고 거시 자료를 뺐다. 환경변수 US_DATA = 정본 폴더, PX_CACHE = 행렬을 남길 폴더(선택)."""
import hashlib
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
SRC = Path(os.environ["US_DATA"])
CUT, START = "20230713", "20240801"


def ro(p):
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while b := fh.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def _read():
    c = ro(SRC / "us_ohlcv.db")
    cnt = c.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE date>=? GROUP BY date ORDER BY date", (CUT,)).fetchall()
    top = max(n for _, n in cnt)
    D = [d for d, n in cnt if n >= 0.10 * top]
    di, sj, ns = {d: i for i, d in enumerate(D)}, {}, 9000
    X = np.full((4, len(D), ns), np.nan)                              # close · adj_close · open · volume
    cur = c.execute("SELECT symbol, date, close, adj_close, open, volume FROM daily_ohlcv NOT INDEXED WHERE date>=? AND close>0 AND adj_close>0", (CUT,))
    while rows := cur.fetchmany(50000):
        for s, d, x, a, o, v in rows:
            i = di.get(d)
            if i is not None:
                X[:, i, sj.setdefault(s, len(sj))] = x, a, o if o and o > 0 else np.nan, v or 0
    syms = sorted(sj)
    X = X[:, :, [sj[s] for s in syms]]
    si = pd.read_sql_query("SELECT settlement_date s, symbol k, avg_daily_vol a FROM short_interest "
                           "WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND avg_daily_vol>0", c)
    c.close()
    return D, syms, X, si


class Stocks:
    def __init__(self, log=print):
        cache = os.environ.get("PX_CACHE")
        f = Path(cache) / "px_earn.npz" if cache else None
        if f and f.exists():
            z = np.load(f)
            D, syms, X = z["D"].tolist(), z["syms"].tolist(), z["X"]
            si = pd.DataFrame(dict(s=z["ss"], k=z["sk"], a=z["sa"]))
        else:
            D, syms, X, si = _read()
            if f:
                np.savez(f, D=np.array(D), syms=np.array(syms), X=X, ss=si.s.to_numpy(str), sk=si.k.to_numpy(str), sa=si.a.to_numpy(float))
        self.D, self.syms = D, syms
        self.C, self.A, self.O, self.V = X
        self.di, self.sj = {d: i for i, d in enumerate(D)}, {s: j for j, s in enumerate(syms)}
        self.NOM = self.C / self._factor(si)                          # 당시 가격(정본 §3-3 의 방법)
        self.R = np.vstack([np.full((1, len(syms)), np.nan), self.A[1:] / self.A[:-1] - 1])
        self.Aff = pd.DataFrame(self.A).ffill().to_numpy()            # 사라진 종목은 마지막 값 유지
        self.CV = self.C * self.V
        c = ro(SRC / "us_seed.db")
        first = {}
        for s, d in c.execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"):
            s = s.replace(".", "-").replace("$", "-P")
            first[s] = min(d, first.get(s, d))
        c.close()
        self.born = np.array([first.get(s, "0") for s in syms])
        self.born[self.born <= "20260712"] = "0"
        log(f"거래일 {len(D)}일 {D[0]} ~ {D[-1]} · 종목 {len(syms):,}")

    def _factor(self, si):
        D, ns = np.array(self.D), len(self.syms)
        has = ~np.isnan(self.C)
        key = {s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(self.syms)}
        si = si.assign(j=si.k.map(key)).dropna(subset=["j"])
        F, prev, blocks = np.ones(self.C.shape), "00000000", []
        for e, q in si.groupby("s"):
            ix = np.flatnonzero((D > prev) & (D <= e))
            prev = e
            if not len(ix):
                continue
            n = has[ix].sum(0)
            a = np.full(ns, np.nan)
            a[q.j.astype(int)] = q.a
            with np.errstate(invalid="ignore", divide="ignore"):
                yv = np.nansum(self.V[ix], axis=0) / n
                r = np.where((n >= 5) & (yv > 0), a / yv, np.nan)
            blocks.append((ix, np.where((r >= 0.8) & (r <= 1.25), 1.0, r)))
        nxt = np.ones(ns)
        for ix, r in reversed(blocks):
            nxt = np.where(np.isfinite(r), r, nxt)
            F[ix] = nxt
        return F

    def rank_at(self, k):
        """us_page_data 의 가드 · 점수식. $5 만 당시 가격으로 본다. → 점수 높은 순 종목 자리, 252세션 전 가격 보유율."""
        w, w63 = self.R[k - 20:k + 1], self.R[k - 62:k + 1]
        n = (~np.isnan(w)).sum(0)
        with np.errstate(invalid="ignore", divide="ignore"), np.testing.suppress_warnings() as sw:
            sw.filter(RuntimeWarning)
            amt = np.nanmean(self.CV[k - 19:k + 1], axis=0)
            liquid = (self.NOM[k] >= 5) & (amt >= 1e6)
            ok = liquid & (np.nanstd(w, axis=0, ddof=1) >= 0.003) & ((w == 0).sum(0) / n <= 0.5) & ~(self.born > self.D[k])
            mom = self.A[k - 21] / self.A[k - 252] - 1
            up = (w63 > 0).sum(0) / (~np.isnan(w63)).sum(0)
        F = pd.DataFrame({"m": mom, "u": up, "s": np.log10(np.where(amt > 0, amt, np.nan))})[ok]
        rk = F.rank(pct=True)
        sc = (rk.m + rk.u.fillna(.5) + rk.s.fillna(.5)).dropna().sort_values(ascending=False, kind="stable")
        return sc.index.to_numpy(), float((~np.isnan(self.A[k - 252]))[liquid].mean())

    def ranks(self):
        """START ~ 끝의 모든 세션 → {세션 자리: 점수 순 종목 자리}. 첫 앵커 보유율 90% 미만이면 멈춘다(정본 §3-3 앵커 규칙)."""
        cache = os.environ.get("PX_CACHE")
        f = Path(cache) / "ranks_earn.npz" if cache else None
        if f and f.exists():
            z = np.load(f)
            return {int(k): z[k] for k in z.files if k != "cov"}, float(z["cov"])
        out, cov = {}, None
        for k in range(self.di[START], len(self.D)):
            idx, c = self.rank_at(k)
            if cov is None:
                cov = c
                if c < 0.90:
                    raise SystemExit(f"첫 앵커 보유율 {c:.1%} < 90% — 멈춤")
            out[k] = idx
        if f:
            np.savez(f, cov=cov, **{str(k): v for k, v in out.items()})
        return out, cov
