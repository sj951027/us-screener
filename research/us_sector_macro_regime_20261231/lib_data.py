# -*- coding: utf-8 -*-
"""lib_data.py — 정본 시세 · 섹터 ETF · 거시 계열을 읽어 가드 · us_mus_v0 식 점수 · 신호를 만든다. DB 는 전부 mode=ro. 정의는 SPEC.md §1~3.
환경변수 US_DATA = 정본 폴더(us_ohlcv.db · us_seed.db), MACRO_DB = us_macro_10y.db, PX_CACHE = 시세 행렬을 남길 폴더(없으면 매번 읽음)."""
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
MACRO = Path(os.environ.get("MACRO_DB", HERE.parent / "us_macro_10y.db"))
CUT, START, END = "20230713", "20240801", "20261224"
SECTOR_ETF = {"Technology": "XLK", "Energy": "XLE", "Financial Services": "XLF", "Healthcare": "XLV", "Industrials": "XLI", "Consumer Cyclical": "XLY",
              "Consumer Defensive": "XLP", "Utilities": "XLU", "Basic Materials": "XLB", "Real Estate": "XLRE", "Communication Services": "XLC"}
ETFS = list(SECTOR_ETF.values())


def ro(p):
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while b := fh.read(1 << 22):
            h.update(b)
    return h.hexdigest()


# ── 거시 · ETF ────────────────────────────────────────────────────────────
def macro():
    """세션 축 S = ^GSPC 날짜. ETF 는 adj_close, 지수 · 금리는 close."""
    c = ro(MACRO)
    q = pd.read_sql_query("SELECT source, symbol, date, close, adj_close FROM price_daily WHERE source IN ('YAHOO','CBOE') OR symbol='VIXCLS'", c)
    c.close()
    S = sorted(q[(q.source == "YAHOO") & (q.symbol == "^GSPC")].date)
    S = [d for d in S if d <= END]

    def one(src, sym, col="adj_close"):
        x = q[(q.source == src) & (q.symbol == sym)]
        return pd.Series(x[col].to_numpy(float), index=x.date.to_numpy()).reindex(S)
    M = pd.DataFrame({t: one("YAHOO", t) for t in ETFS + ["SPY", "HYG", "IEF"]})
    M["VIX"] = one("CBOE", "VIX", "close").fillna(one("FRED", "VIXCLS", "close")).fillna(one("YAHOO", "^VIX", "close"))
    M["TNX"] = one("YAHOO", "^TNX", "close").ffill(limit=3)
    return M


def expanding_q(x, q, minn=252):
    """x 의 첫 유효값부터 t−1 까지의 q 분위(소수 6자리 반올림). 유효값 252개 미만이면 결측."""
    v = x.round(6)
    return v.expanding(min_periods=minn).quantile(q).shift(1).round(6)


def thermo(M, q=0.80):
    """거시 온도계 4개. 1 = 위험 켜짐, 0 = 꺼짐, NaN = 재료 결측."""
    x = pd.DataFrame({"VIX": M.VIX, "TNX": M.TNX - M.TNX.shift(20), "HYGIEF": -((M.HYG / M.IEF) / (M.HYG / M.IEF).shift(20) - 1)})
    s = pd.DataFrame(index=M.index)
    for k in x:
        t = expanding_q(x[k], q)
        s[k] = (x[k].round(6) >= t).astype(float).where(x[k].notna() & t.notna())
    s["COMBO"] = (s.sum(axis=1) >= 2).astype(float).where(s.notna().all(axis=1))
    return s, x


def sector_rank(M, L):
    """ETF 의 L세션 수익률 순위(1 = 가장 강함). SPY 대비로 빼도 순위는 같다. 그날 값이 있는 ETF 끼리만."""
    r = M[ETFS] / M[ETFS].shift(L) - 1
    return r.rank(axis=1, ascending=False, method="first"), r


# ── 종목 ─────────────────────────────────────────────────────────────────
class Stocks:
    def __init__(self, log=print):
        src = Path(os.environ["US_DATA"])
        cache = os.environ.get("PX_CACHE")
        f = Path(cache) / "px_sector.npz" if cache else None
        if f and f.exists():
            z = np.load(f)
            D, syms, C, A, V = z["D"].tolist(), z["syms"].tolist(), z["C"], z["A"], z["V"]
            si = pd.DataFrame(dict(s=z["ss"], k=z["sk"], a=z["sa"]))
        else:
            c = ro(src / "us_ohlcv.db")
            cnt = c.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE date>=? AND date<=? GROUP BY date ORDER BY date", (CUT, END)).fetchall()
            top = max(n for _, n in cnt)
            D = [d for d, n in cnt if n >= 0.10 * top]
            di, sj = {d: i for i, d in enumerate(D)}, {}
            C, A, V = (np.full((len(D), 12000), np.nan) for _ in range(3))
            cur = c.execute("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv NOT INDEXED WHERE date>=? AND date<=? AND close>0 AND adj_close>0", (CUT, END))
            while rows := cur.fetchmany(50000):
                for s, d, x, a, v in rows:
                    i = di.get(d)
                    if i is not None:
                        j = sj.setdefault(s, len(sj))
                        C[i, j], A[i, j], V[i, j] = x, a, v or 0
            syms = sorted(sj)
            o = [sj[s] for s in syms]
            C, A, V = C[:, o], A[:, o], V[:, o]
            si = pd.read_sql_query("SELECT settlement_date s, symbol k, avg_daily_vol a FROM short_interest "
                                   "WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND avg_daily_vol>0", c)
            c.close()
            if f:
                np.savez(f, D=np.array(D), syms=np.array(syms), C=C, A=A, V=V, ss=si.s.to_numpy(str), sk=si.k.to_numpy(str), sa=si.a.to_numpy(float))
        self.D, self.syms, self.C, self.A, self.V = D, syms, C, A, V
        self.di = {d: i for i, d in enumerate(D)}
        self.NOM = C / self._factor(si)
        self.R = np.vstack([np.full((1, len(syms)), np.nan), A[1:] / A[:-1] - 1])
        self.Aff = pd.DataFrame(A).ffill().to_numpy()                 # 사라진 종목은 마지막 값 유지
        c = ro(src / "us_ohlcv.db")
        sec = dict(c.execute("SELECT symbol, sector FROM sector_cache WHERE sector IS NOT NULL"))
        self.rec = pd.read_sql_query("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0' AND rank<=200", c)
        c.close()
        self.etf = np.array([ETFS.index(SECTOR_ETF[sec[s]]) if sec.get(s) in SECTOR_ETF else -1 for s in syms])
        c = ro(src / "us_seed.db")
        first = {}
        for s, d in c.execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"):
            s = s.replace(".", "-").replace("$", "-P")
            first[s] = min(d, first.get(s, d))
        c.close()
        self.born = np.array([first.get(s, "0") for s in syms])
        self.born[self.born <= "20260712"] = "0"
        log(f"거래일 {len(D)}일 {D[0]} ~ {D[-1]} · 종목 {len(syms):,} · 섹터 있음 {(self.etf >= 0).sum():,}")

    def _factor(self, si):
        """당시 가격 복원 배수(정본 §3-3 의 방법, us_8k_right_tail_20261231/lib_px.py 와 같은 정의)."""
        D, ns = np.array(self.D), len(self.syms)
        has = ~np.isnan(self.C)
        key = {s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(self.syms)}
        si = si.assign(j=si.k.map(key)).dropna(subset=["j"])
        F, prev, blocks = np.ones(self.C.shape), "00000000", []
        for e in sorted(si.s.unique()):
            ix = np.flatnonzero((D > prev) & (D <= e))
            prev = e
            if not len(ix):
                continue
            n = has[ix].sum(0)
            a = np.full(ns, np.nan)
            q = si[si.s == e]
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
        """us_page_data 의 가드 · 점수식. $5 만 당시 가격(NOM)으로 본다. 돌려주는 것: 점수 높은 순 종목 자리, 252세션 전 가격 보유율."""
        w, w63 = self.R[k - 20:k + 1], self.R[k - 62:k + 1]
        n = (~np.isnan(w)).sum(0)
        with np.errstate(invalid="ignore", divide="ignore"), np.testing.suppress_warnings() as sw:
            sw.filter(RuntimeWarning)
            amt = np.nanmean((self.C * self.V)[k - 19:k + 1] if not hasattr(self, "_CV") else self._CV[k - 19:k + 1], axis=0)
            liquid = (self.NOM[k] >= 5) & (amt >= 1e6)
            ok = liquid & (np.nanstd(w, axis=0, ddof=1) >= 0.003) & ((w == 0).sum(0) / n <= 0.5) & ~(self.born > self.D[k])
            mom = self.A[k - 21] / self.A[k - 252] - 1
            up = (w63 > 0).sum(0) / (~np.isnan(w63)).sum(0)
        F = pd.DataFrame({"m": mom, "u": up, "s": np.log10(np.where(amt > 0, amt, np.nan))})[ok]
        rk = F.rank(pct=True)
        sc = (rk.m + rk.u.fillna(.5) + rk.s.fillna(.5)).dropna().sort_values(ascending=False, kind="stable")
        return sc.index.to_numpy(), float((~np.isnan(self.A[k - 252]))[liquid].mean())

    def ranks(self):
        """START ~ END 의 모든 세션."""
        self._CV = self.C * self.V
        k0 = self.di[START]
        out, cov = {}, None
        for k in range(k0, len(self.D)):
            idx, c = self.rank_at(k)
            if k == k0:
                cov = c
                if c < 0.90:
                    raise SystemExit(f"첫 앵커 보유율 {c:.1%} < 90% — 멈춤")
            out[k] = idx
        return out, cov
