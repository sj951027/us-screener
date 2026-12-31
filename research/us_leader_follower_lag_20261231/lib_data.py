# -*- coding: utf-8 -*-
"""lib_data.py — 시세 · 가드 · 짝 · 사건일 · 수익(SPEC §1~4). DB 는 전부 mode=ro.
시세 읽기 · 분할 보정 · 당시 가격 $5 가드는 research/us_sectype_mine_rate_20261231/lib_data.py 의 Data 를 그대로 불러 쓴다.
환경변수: US_DATA = 정본 폴더(us_ohlcv.db · us_seed.db · us_market.db), PX_CACHE = 중간 행렬을 남길 폴더(repo 밖)."""
import importlib.util
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
_s = importlib.util.spec_from_file_location("sectype_lib", HERE.parent / "us_sectype_mine_rate_20261231" / "lib_data.py")
base = importlib.util.module_from_spec(_s)
_s.loader.exec_module(base)
sys.stdout.reconfigure(encoding="utf-8")

LEAD = {"A": ["NVDA", "TSM", "ASML"], "B": ["MSFT", "META", "GOOGL", "AMZN"]}
NAMED = {"A": ["AMAT", "KLAC", "LRCX", "MU", "STX", "WDC", "VRT"], "B": ["GEV", "ETN", "PWR", "GLW"]}
RULE_IND = {"A": ["Semiconductor Equipment & Materials", "Computer Hardware"],
            "B": ["Specialty Industrial Machinery", "Electrical Equipment & Parts", "Engineering & Construction", "Utilities - Independent Power Producers"]}
RULE_N, MOVE, HS = 15, 0.05, (1, 3, 5, 10)


class Panel(base.Data):
    """base.Data(D · syms · A 배당 포함 종가 · C · AMT · G 가드 통과 · fake 가짜 단차 · k0) + OA(배당 · 분할 맞춘 시가) · bad."""

    def __init__(self, log=print):
        super().__init__(log)
        f = Path(os.environ["PX_CACHE"]) / "open.npy"
        if not f.exists():
            np.save(f, self._open())
        q = np.load(f)                                            # 시가 ÷ 종가(같은 날) — 분할 보정과 무관한 비율
        self.OA = np.where(np.isnan(self.A), np.nan, self.A * q)
        self.Aff = pd.DataFrame(self.A).ffill().to_numpy()
        bad = self.fake.copy()
        t = pd.read_csv(HERE.parent / "split_cliff_check_20261222.csv", dtype=str)
        for s, d in t[t.verdict == "DB_STALE"][["symbol", "date"]].values:
            if s in self.sj and d in self.D:
                bad[self.D.index(d), self.sj[s]] = True
        self.bad, self.cb = bad, np.cumsum(bad, axis=0)
        c = base.ro("us_ohlcv.db")
        self.ind = dict(c.execute("SELECT symbol, industry FROM sector_cache"))
        c.close()
        log(f"가드 통과 종목-일 중 시가를 못 쓰는 비율 {np.isnan(self.OA[self.k0:])[self.G[self.k0:]].mean():.4%}")

    def _open(self):
        """시가 ÷ 종가. 시가가 없거나 0 이하, 거래량 0, 그날 고저 범위를 1% 넘게 벗어나면 결측."""
        c = base.ro("us_ohlcv.db")
        di, q = {d: i for i, d in enumerate(self.D)}, np.full(self.A.shape, np.nan)
        cur = c.execute("SELECT symbol, date, open, high, low, close, volume FROM daily_ohlcv NOT INDEXED WHERE date>=? AND open>0 AND close>0 AND volume>0", (self.D[self.k0 - 1],))
        while rows := cur.fetchmany(50000):
            for s, d, o, h, l, x, _ in rows:
                if d in di and s in self.sj and h and l and l * 0.99 <= o <= h * 1.01:
                    q[di[d], self.sj[s]] = o / x
        c.close()
        return q

    def rule_group(self, g):
        """규칙군: 첫 신호일(20240801)에 가드를 통과한 해당 업종 종목 중 20일 평균 거래대금 상위 15 (대장주 제외)."""
        lead = {s for v in LEAD.values() for s in v}
        j = [j for j, s in enumerate(self.syms) if self.G[self.k0, j] and self.ind.get(s) in RULE_IND[g] and s not in lead]
        return [self.syms[i] for i in sorted(j, key=lambda i: -self.AMT[self.k0, i])[:RULE_N]]

    def events(self, g, leads=None):
        """날마다 +1(대장주 하나라도 +5% 이상) · −1(하나라도 −5% 이하) · 0. 같은 날 둘 다면 9(버림)."""
        j = [self.sj[s] for s in (leads or LEAD[g])]
        r = np.full((self.nd, len(j)), np.nan)
        r[1:] = self.A[1:, j] / self.A[:-1, j] - 1
        u, d = (r >= MOVE).any(1), (r <= -MOVE).any(1)
        e = np.where(u & d, 9, np.where(u, 1, np.where(d, -1, 0)))
        return e

    def clean(self, e, h):
        """깨끗한 평소: 사건이 없고, 앞 h 거래일에도 사건(방향 무관)이 없던 날 — 앞 사건의 여파가 평소에 섞이지 않게."""
        c = np.r_[0, np.cumsum(e != 0)]
        t = np.arange(len(e))
        return (c[t + 1] - c[np.maximum(t - h, 0)]) == 0

    def window(self, h, entry):
        """R[t, j]: 신호일 t(종가로 확정) → 진입 t+1 시가(entry='open') 또는 종가('close').
        청산: 시가 진입은 t+h 종가(진입일을 1일째로 센다), 종가 진입은 t+1+h 종가. 청산일 봉이 없으면 마지막 봉. 가짜 단차가 낀 창은 결측."""
        n, R = self.nd, np.full(self.A.shape, np.nan)
        off = h if entry == "open" else h + 1
        t = np.arange(self.k0, n - off)
        P = self.OA if entry == "open" else self.A
        R[t] = self.Aff[t + off] / P[t + 1] - 1
        R[t] = np.where(self.cb[t + off] > self.cb[t + 1], np.nan, R[t])
        return R

    def excess(self, R, names, mask=None):
        """후행군 단순평균 − 같은 날 가드 통과 종목 단순평균(같은 진입 · 청산). 후행군 종목은 신호일에 가드를 통과한 것만."""
        U = np.where(self.G if mask is None else mask, R, np.nan)
        F = np.where(self.G, R, np.nan)[:, [self.sj[s] for s in names]]
        with np.testing.suppress_warnings() as sw:
            sw.filter(RuntimeWarning)
            return np.nanmean(F, axis=1) - np.nanmean(U, axis=1)
