# -*- coding: utf-8 -*-
"""DB 조회 도우미(읽기 전용): 유니버스 · CIK↔티커 · 접수일 당시 가드 어림."""
import collections as C
import csv
import datetime as dt
import glob
import os

from common import WORK, ro


GUARD_FROM = "20230815"      # 2023-07-13 + 20거래일


def _d(s):
    return dt.datetime.strptime(s, "%Y%m%d")


class DB:
    def __init__(self, d):
        self.o, self.f = ro(os.path.join(d, "us_ohlcv.db")), ro(os.path.join(d, "us_fundamentals.db"))
        self.md = self.o.execute("select max(date) from score_daily where model='us_mus_v0'").fetchone()[0]
        self.uni = {r[0] for r in self.o.execute("select symbol from score_daily where model='us_mus_v0' and date=?", (self.md,))}
        self.c2t = C.defaultdict(set)
        for c, t in self.f.execute("select cik,ticker from cik_ticker"):
            self.c2t[c].add(t)
        self.ucik = {c for c, t in self.c2t.items() if t & self.uni}
        self._g = {}
        # 거래소 목록(2026-07-12~)에 한 번이라도 있던 티커 — cik_ticker 에는 장외 종목이 많다. 점·대시 표기 차이는 맞춘다
        z = lambda s: s.replace(".", "-").replace("$", "-P")
        sd = ro(os.path.join(d, "us_seed.db"))
        ls = {z(r[0]) for r in sd.execute("select distinct symbol from listing_daily")}
        self.xcik = {c for c, t in self.c2t.items() if {z(x) for x in t} & ls}

    def guard(self, cik, ymd):
        """접수일(당일 포함) 앞 20거래일 평균 거래대금 ≥ $1M 이고 마지막 종가 ≥ $5 인 티커가 하나라도 있나.
        종가는 분할 반영값이라 '당시 가격'의 어림이고, 티커 대응은 지금 것이다. 시세가 없으면 False."""
        k = (cik, ymd)
        if ymd < GUARD_FROM:
            raise ValueError("가드 어림은 %s 이후만 — 그 앞 시세는 재수집된 배당 종목 위주다(정본 §3-3, 이슈 #18)" % GUARD_FROM)
        if k not in self._g:
            ok = False
            for t in self.c2t.get(cik, ()):
                r = self.o.execute("select date,close,volume from daily_ohlcv where symbol=? and date<=? order by date desc limit 20", (t, ymd)).fetchall()
                if len(r) == 20 and (_d(ymd) - _d(r[0][0])).days <= 10 and r[0][1] and r[0][1] >= 5 \
                        and sum((a or 0) * (b or 0) for _, a, b in r) / 20 >= 1e6:
                    ok = True
                    break
            self._g[k] = ok
        return self._g[k]


def load_idx(forms, y0=2019):
    out, seen = [], set()
    for p in sorted(glob.glob(os.path.join(WORK, "idx", "*.csv"))):
        if int(os.path.basename(p)[:4]) < y0:
            continue
        for r in csv.DictReader(open(p, encoding="utf-8")):
            k = (r["accn"], r["cik"])
            if r["form"] in forms and k not in seen:
                seen.add(k)
                r["cik"] = int(r["cik"])
                out.append(r)
    return out
