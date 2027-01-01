# -*- coding: utf-8 -*-
"""s01_counts.py — 보통주만 유니버스에서 RT-1 종목 수(건수만). 시세를 읽지 않는다: 유니버스는 score_daily 기록, 종류는 상장 목록의 이름, 잔고는 short_interest 뿐이다.
사용: python s01_counts.py <DB 폴더> → out/s01_counts.txt"""
import datetime as dt
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE.parent / "us_sectype_mine_rate_20261231")]
from lib_data import kind_of, ysym                # noqa: E402  12-31 에 바로잡은 분류(같은 폴더 SPEC.md §2)

SRC = sys.argv[1]
LOADED = {"20260915": "20261024", "20260930": "20261024", "20261015": "20261103", "20261030": "20261117", "20261113": "20261126", "20261130": "20261215", "20261215": "20261229"}      # 실행 로그(PR #26)


def ro(n):
    return sqlite3.connect(f"file:{(Path(SRC) / n).as_posix()}?mode=ro", uri=True)


c = ro("us_ohlcv.db")
rec = {}
for d, s in c.execute("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0'"):
    rec.setdefault(d, set()).add(s)
D = sorted(rec)
si = pd.read_sql_query("SELECT settlement_date s, symbol k, short_qty q, days_to_cover d FROM short_interest WHERE settlement_date>='20260601' AND settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND short_qty>0 AND avg_daily_vol>0 AND days_to_cover>0", c)
split = {}
for s, d in c.execute("SELECT symbol, date FROM split_events UNION SELECT symbol, date FROM event_checked WHERE kind='split'"):
    split.setdefault(s, []).append(d)
c.close()
z = ro("us_seed.db")
names = {}
for s, n, a in z.execute("SELECT symbol, name, MIN(date) FROM listing_daily GROUP BY symbol, name ORDER BY 3"):
    names.setdefault(ysym(s), []).append((a, s, n))
z.close()
S = sorted(si.s.unique())
T0 = {}
for s in S:
    i = int(np.searchsorted(D, (dt.datetime.strptime(s, "%Y%m%d") + dt.timedelta(days=14)).strftime("%Y%m%d")))
    if s in LOADED:
        i = max(i, int(np.searchsorted(D, LOADED[s])) - 1)
    T0[s] = D[i] if i < len(D) else None


def common(s, t):
    h = names.get(s)
    if not h:
        return False
    x = [y for y in h if y[0] <= t] or h[:1]
    return kind_of(x[-1][1], x[-1][2]) == 0


out = []
for s1, s0 in zip(S, S[1:]):
    t = T0[s0]
    if not t or s1 < "20260615" or any(T0[x] == t for x in S if x > s0):
        continue
    a, b = (si[si.s == x].drop_duplicates("k").set_index("k") for x in (s0, s1))
    row = [s0, t]
    for U in (rec[t], {x for x in rec[t] if common(x, t)}):
        k = {x: x.replace("-P", "PR").replace("-", "") for x in U}
        d = pd.Series({x: a.d[v] for x, v in k.items() if v in a.index})
        hi = [x for x in d.index[d.rank(pct=True) > .8] if k[x] in b.index and not any(s1 <= y <= t for y in split.get(x, ()))]
        row += [len(U), len(d), sum(a.q[k[x]] < b.q[k[x]] for x in hi)]
    out.append(row)
T = pd.DataFrame(out, columns=["결제일", "T0", "전체", "잔고있음", "RT1", "보통주", "보통주_잔고있음", "RT1_보통주"])
with open(HERE / "out/s01_counts.txt", "w", encoding="utf-8", newline="\n") as f:
    for line in (T.to_string(index=False), "", f"앵커 {len(T)}개 · 보통주 비중 중앙 {(T.보통주 / T.전체).median():.1%} · RT-1 종목 수 중앙(최소~최대) 전체 {T.RT1.median():.0f}({T.RT1.min()}~{T.RT1.max()}) → 보통주만 {T.RT1_보통주.median():.0f}({T.RT1_보통주.min()}~{T.RT1_보통주.max()})"):
        print(line)
        print(line, file=f)
