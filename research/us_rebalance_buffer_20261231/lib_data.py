# -*- coding: utf-8 -*-
"""lib_data.py — 정본 시세로 us_mus_v0 식 순위 · 배당 분리 수익 지수 · 환율을 만든다(SPEC §1~2). DB 는 전부 mode=ro.
순위 계산은 research/us_sector_macro_regime_20261231/lib_data.py 와 같은 정의(운영 us_page_data.py 식 + 당시 가격 $5 가드).
환경변수: US_DATA = 정본 폴더(us_ohlcv.db · us_seed.db · us_market.db), PX_CACHE = 중간 행렬을 남길 폴더(repo 밖)."""
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
CUT, START, END = "20230713", "20240801", "20261230"
WHT = 0.15                                                        # 미국 배당 원천징수
NONE = 30000                                                      # 순위 없음


def ro(name):
    return sqlite3.connect(f"file:{(Path(os.environ['US_DATA']) / name).as_posix()}?mode=ro", uri=True)


def _load():
    c = ro("us_ohlcv.db")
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
    for s, d, q in c.execute("SELECT symbol, date, ratio FROM split_events WHERE status='unadjusted' AND ratio>0 AND date>=? AND date<=?", (CUT, END)).fetchall():
        j, i = sj.get(s), int(np.searchsorted(D, d))              # 정본이 '미반영'으로 판정한 분할: 단차가 비율과 맞으면 앞 이력을 나눈다
        if j is None or i == 0 or i >= len(D):
            continue
        a, b = np.flatnonzero(~np.isnan(C[:i, j])), np.flatnonzero(~np.isnan(C[i:, j]))
        if len(a) and len(b) and 0.75 <= C[i + b[0], j] / C[a[-1], j] * q <= 1.33:
            C[:i, j], A[:i, j], V[:i, j] = C[:i, j] / q, A[:i, j] / q, V[:i, j] * q
            print(f"분할 보정 {s} {d} 비율 {q}")
    syms = sorted(sj)
    o = [sj[s] for s in syms]
    si = pd.read_sql_query("SELECT settlement_date s, symbol k, avg_daily_vol a FROM short_interest "
                           "WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND avg_daily_vol>0", c)
    c.close()
    return D, syms, C[:, o], A[:, o], V[:, o], si


def _factor(D, syms, C, V, si):
    """당시 가격 복원 배수(정본 §3-3)."""
    D, ns, has = np.array(D), len(syms), ~np.isnan(C)
    key = {s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(syms)}
    si = si.assign(j=si.k.map(key)).dropna(subset=["j"])
    F, prev, blocks = np.ones(C.shape), "00000000", []
    for e in sorted(si.s.unique()):
        ix = np.flatnonzero((D > prev) & (D <= e))
        prev = e
        if not len(ix):
            continue
        n, a, q = has[ix].sum(0), np.full(ns, np.nan), si[si.s == e]
        a[q.j.astype(int)] = q.a
        with np.errstate(invalid="ignore", divide="ignore"):
            yv = np.nansum(V[ix], axis=0) / n
            r = np.where((n >= 5) & (yv > 0), a / yv, np.nan)
        blocks.append((ix, np.where((r >= 0.8) & (r <= 1.25), 1.0, r)))
    nxt = np.ones(ns)
    for ix, r in reversed(blocks):
        nxt = np.where(np.isfinite(r), r, nxt)
        F[ix] = nxt
    return F


def _ranks(D, syms, C, A, V, NOM, born):
    """앵커마다 점수 높은 순 종목 자리. 점수식 = mom12 · upratio63 · log10(20일 거래대금) 백분위 합."""
    R, CV, k0 = np.vstack([np.full((1, len(syms)), np.nan), A[1:] / A[:-1] - 1]), C * V, D.index(START)
    order, cov = np.full((len(D), 400), -1, np.int32), None
    rank = np.full((len(D), len(syms)), NONE, np.int16)
    for k in range(k0, len(D)):
        w, w63 = R[k - 20:k + 1], R[k - 62:k + 1]
        n = (~np.isnan(w)).sum(0)
        with np.errstate(invalid="ignore", divide="ignore"), np.testing.suppress_warnings() as sw:
            sw.filter(RuntimeWarning)
            amt = np.nanmean(CV[k - 19:k + 1], axis=0)
            liquid = (NOM[k] >= 5) & (amt >= 1e6)
            ok = liquid & (np.nanstd(w, axis=0, ddof=1) >= 0.003) & ((w == 0).sum(0) / n <= 0.5) & ~(born > D[k])
            mom, up = A[k - 21] / A[k - 252] - 1, (w63 > 0).sum(0) / (~np.isnan(w63)).sum(0)
            F = pd.DataFrame({"m": mom, "u": up, "s": np.log10(np.where(amt > 0, amt, np.nan))})[ok]
        rk = F.rank(pct=True)
        idx = (rk.m + rk.u.fillna(.5) + rk.s.fillna(.5)).dropna().sort_values(ascending=False, kind="stable").index.to_numpy()
        order[k], rank[k, idx] = idx[:400], np.arange(1, len(idx) + 1)
        if k == k0:
            cov = float((~np.isnan(A[k - 252]))[liquid].mean())
            if cov < 0.90:
                raise SystemExit(f"첫 앵커 보유율 {cov:.1%} < 90% — 멈춤")
    return order, rank, cov


class Data:
    """D 거래일 · syms · A(배당 포함) · C(종가) · 앞값 채운 Aff · Q(배당 15% 원천징수 뒤 재투자 지수) · E(순배당 누적) · order · rank · fx · spx."""
    KEYS = ("A", "order", "rank", "Aff", "Q", "E", "fx", "spx", "ew", "ewr", "n_all", "n_uni")

    def __init__(self, log=print, recorded=False):
        f = Path(os.environ["PX_CACHE"]) / "buffer.npz"
        if not f.exists():
            D, syms, C, A, V, si = _load()
            NOM = C / _factor(D, syms, C, V, si)
            c, first = ro("us_seed.db"), {}
            for s, d in c.execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol"):
                s = s.replace(".", "-").replace("$", "-P")
                first[s] = min(d, first.get(s, d))
            c.close()
            born = np.array([first.get(s, "0") for s in syms])
            born[born <= "20260712"] = "0"
            order, rank, cov = _ranks(D, syms, C, A, V, NOM, born)
            Aff, Cff = pd.DataFrame(A).ffill().to_numpy(), pd.DataFrame(C).ffill().to_numpy()
            with np.errstate(invalid="ignore"):
                ra = np.nan_to_num(np.vstack([np.ones((1, len(syms))), Aff[1:] / Aff[:-1]]) - 1)
                rc = np.nan_to_num(np.vstack([np.ones((1, len(syms))), Cff[1:] / Cff[:-1]]) - 1)
            dv = np.where((ra - rc > 0.0003) & (ra - rc < 0.25), ra - rc, 0.0)          # 그날 배당률. 0.03% 미만은 반올림 잡음
            Q = np.cumprod(1 + ra - WHT * dv, axis=0)
            E = np.cumsum(np.vstack([np.ones((1, len(syms))), Q[:-1]]) * (1 - WHT) * dv, axis=0)
            m = ro("us_market.db")
            mk = pd.read_sql_query("SELECT series, date, close FROM market_daily WHERE series IN ('USDKRW','SPX')", m)
            m.close()
            s = lambda k: mk[mk.series == k].set_index("date").close.astype(float)
            allD = sorted(set(D) | set(mk.date.astype(str)))
            fx, spx = (s(k).reindex(allD).ffill().reindex(D).to_numpy() for k in ("USDKRW", "SPX"))
            ew, ewr = np.full(len(D), np.nan), np.full(len(D), np.nan)                          # 유니버스 동일가중 일수익(전날 순위가 있는 종목, 매일 다시 맞춤, 1 · 99% 로 자름)
            for k in range(D.index(START) + 2, len(D)):
                u = (rank[k - 2] < NONE) & ~np.isnan(A[k - 1])
                x = ra[k, u]
                ew[k], ewr[k] = np.clip(x, *np.percentile(x, [1, 99])).mean(), x.mean()
            c = ro("us_ohlcv.db")                                 # 한 번이라도 400위 안(계산 또는 실제 기록)이던 종목만 남긴다 — 메모리 절약, 값은 같다
            rec = {s for s, in c.execute("SELECT DISTINCT symbol FROM score_daily WHERE model='us_mus_v0' AND rank<=400")}
            c.close()
            keep = np.array(sorted(set(order[order >= 0].tolist()) | {j for j, s in enumerate(syms) if s in rec}))
            order = np.where(order >= 0, np.searchsorted(keep, order), -1)
            np.savez(f, D=np.array(D), syms=np.array(syms)[keep], cov=cov, order=order, fx=fx, spx=spx, ew=ew, ewr=ewr,
                     n_all=len(syms), n_uni=(rank[D.index(START):] < NONE).sum(1),
                     **{k: x[:, keep] for k, x in dict(A=A, rank=rank, Aff=Aff, Q=Q, E=E).items()})
        z = np.load(f)
        self.D, self.syms, self.cov = z["D"].tolist(), z["syms"].tolist(), float(z["cov"])
        for k in self.KEYS:
            setattr(self, k, z[k])
        self.has = ~np.isnan(self.A)
        self.k0 = self.D.index(START)
        if recorded:
            self._splice(log)
        log(f"거래일 {len(self.D)} ({self.D[0]} ~ {self.D[-1]}) · 종목 {int(self.n_all):,} · 유니버스 {self.n_uni.min():,} ~ {self.n_uni.max():,} · 첫 앵커 {START} 252세션 전 보유율 {self.cov:.1%}")

    def _splice(self, log):
        """score_daily 의 실제 기록이 있는 날은 그 순위로 바꾼다(민감도용)."""
        c = ro("us_ohlcv.db")
        q = pd.read_sql_query("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0'", c)
        c.close()
        sj, di, n, ov = {s: j for j, s in enumerate(self.syms)}, {d: i for i, d in enumerate(self.D)}, 0, []
        for d, g in q.groupby("date"):
            if d not in di:
                continue
            k, g = di[d], g.assign(j=g.symbol.map(sj)).dropna(subset=["j"]).sort_values("rank")
            j = g.j.to_numpy(int)
            ov.append(len(set(j[:50]) & set(self.order[k, :50])) / 50)
            self.rank[k] = NONE
            self.rank[k, j] = np.arange(1, len(j) + 1)
            self.order[k] = j[:400]
            n += 1
        log(f"실제 기록으로 바꾼 날 {n} · 상위 50 겹침 평균 {np.mean(ov):.1%}")
