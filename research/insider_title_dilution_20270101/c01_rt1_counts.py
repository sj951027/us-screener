# -*- coding: utf-8 -*-
"""c01_rt1_counts.py — RT-1(DTC 상위 20% ∩ 잔고 감소)의 앵커별 건수 · 보유율 · 겹침 · 적재 시각 열(SPEC §C1 · C2).
**수익을 계산하지 않는다.** 시세는 앵커 하루의 종가와 그날까지 20거래일의 평균 거래대금만 읽고, 두 날의 가격을 견주지 않는다.
사용: python c01_rt1_counts.py <DB 폴더> → out/c01_rt1_counts.txt · c01_anchors.csv"""
import csv
import datetime as dt
import sqlite3
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent)]
from sec_type_classify_20261222 import KO, classify, ysym    # noqa: E402

SRC, OUT = sys.argv[1], HERE / "out"
# 실행 로그의 '✓ <결제일>: N행' 줄에서 읽은 적재 실행(UTC). 9-15 · 9-30 은 첫 적재가 형식 불량이라 다시 받은 것(v23). 그 앞은 로그 보존 기간이 지났다.
LOADED = {"20260915": "20261024", "20260930": "20261024", "20261015": "20261103", "20261030": "20261117", "20261113": "20261126", "20261130": "20261215", "20261215": "20261229"}


def ro(n):
    return sqlite3.connect(f"file:{(Path(SRC) / n).as_posix()}?mode=ro", uri=True)


def fkey(s):
    return s.replace("-P", "PR").replace("-", "")            # us_page_data.finra_key 와 같은 식


c = ro("us_ohlcv.db")
cnt = c.execute("SELECT date, COUNT(*) FROM daily_ohlcv GROUP BY date ORDER BY date").fetchall()
D = [d for d, n in cnt if d >= "20230713" and n >= .1 * max(n for _, n in cnt)]
di, sj, first = {d: i for i, d in enumerate(D)}, {}, {}
CL, VO = np.full((len(D), 9000), np.nan), np.full((len(D), 9000), np.nan)      # 표에 날짜 색인이 없어 한 번만 훑는다. 아래에서 쓰는 것은 한 날의 종가 · 20일 평균 거래대금 · 결제 기간 평균거래량뿐
cur = c.execute("SELECT symbol, date, close, volume FROM daily_ohlcv NOT INDEXED WHERE close>0")
while part := cur.fetchmany(50000):
    for s, d, x, v in part:
        if d < first.get(s, "99999999"):
            first[s] = d
        i = di.get(d)
        if i is not None:
            j = sj.setdefault(s, len(sj))
            CL[i, j], VO[i, j] = x, v or 0
SY = sorted(sj, key=sj.get)
CL, VO = CL[:, :len(SY)], VO[:, :len(SY)]
si = pd.read_sql_query("SELECT settlement_date s, symbol k, short_qty q, avg_daily_vol v, days_to_cover d FROM short_interest WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]'", c)
bad = c.execute("SELECT COUNT(*), SUM(short_qty>0 AND avg_daily_vol>0 AND days_to_cover>0) FROM short_interest WHERE NOT settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]'").fetchone()
cols = [r[1] for r in c.execute("PRAGMA table_info(short_files_done)")], [r[1] for r in c.execute("PRAGMA table_info(short_interest)")]
split = {}
for s, d in c.execute("SELECT symbol, date FROM split_events UNION SELECT symbol, date FROM event_checked WHERE kind='split'"):
    split.setdefault(s, []).append(d)
rec = {}
for d, s in c.execute("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0'"):
    rec.setdefault(d, set()).add(s)
z = ro("us_seed.db")
kind = {ysym(s): KO[classify(s, n)[0]] for s, n in z.execute("SELECT symbol, name FROM listing_daily GROUP BY symbol HAVING date=MAX(date)")}
z.close()
S = sorted(si.s.unique())
good = {s: g[(g.q > 0) & (g.v > 0) & (g.d > 0)].set_index("k") for s, g in si.groupby("s")}


def session(s0):
    """T0 = 결제일 + 14일과 적재 실행의 세션 중 늦은 쪽. 적재 실행의 세션 = 실행일 앞의 마지막 거래일."""
    a = (dt.datetime.strptime(s0, "%Y%m%d") + dt.timedelta(days=14)).strftime("%Y%m%d")
    i = int(np.searchsorted(D, a))
    if s0 in LOADED:
        i = max(i, int(np.searchsorted(D, LOADED[s0])) - 1)
    return D[i] if i < len(D) else None


def amount(i):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return dict(zip(SY, np.nanmean(CL[i - 19:i + 1] * VO[i - 19:i + 1], axis=0)))


def approx(t0, s0, s1):
    """근사 유니버스: 그날 종가 ÷ 거래량 배수 ≥ 5 · 20일 평균 거래대금 ≥ 1M · 첫 봉이 252거래일 앞 이전"""
    i = D.index(t0)
    px = {s: x for s, x in zip(SY, CL[i]) if x == x}
    amt = amount(i)
    w = VO[np.searchsorted(D, s1, "right"):np.searchsorted(D, s0, "right")]
    n = (~np.isnan(w)).sum(0)
    yv = {s: x / k for s, x, k in zip(SY, np.nansum(w, axis=0), n) if k >= 5}
    fv, old, u, young = good[s0].v, D[i - 252], set(), 0
    for s, p in px.items():
        k = fkey(s)
        r = fv.get(k, np.nan) / yv[s] if yv.get(s) else np.nan
        if not (r == r) or .8 <= r <= 1.25:
            r = 1.0
        if p / r >= 5 and amt.get(s, 0) >= 1e6:
            if first[s] <= old:
                u.add(s)
            else:
                young += 1
    return u, young


rows, members, top5, late = [], {}, {}, []
T0 = {s: session(s) for s in S}
for s1, s0 in zip(S, S[1:]):
    t0 = T0[s0]
    if t0 and any(T0[s] == t0 for s in S if s > s0):       # 더 늦은 결제분이 같은 날 들어왔으면 앞 것은 앵커가 아니다(지연 적재 결손)
        late.append(s0)
        continue
    if t0 is None or t0 < "20240801":
        continue
    sets = {"근사": approx(t0, s0, s1)}
    if t0 in rec:
        old = D[D.index(t0) - 252]
        sets["기록"] = (rec[t0], sum(first.get(s, "0") > old for s in rec[t0]))
    for name, (U, young) in sets.items():
        have = [s for s in sorted(U) if fkey(s) in good[s0].index]
        d = good[s0].d.reindex([fkey(s) for s in have])
        d.index = have
        d = d[~d.index.duplicated()]
        hi = set(d.index[d.rank(pct=True) > .8])
        q0, q1 = good[s0].q, good[s1].q
        sp = {s for s in hi if any(s1 <= x <= t0 for x in split.get(s, []))}
        no_prev = {s for s in hi if fkey(s) not in q1.index}
        down = {s for s in hi - sp - no_prev if q0[fkey(s)] < q1[fkey(s)]}
        small = sum(q0[fkey(s)] >= .99 * q1[fkey(s)] for s in down)
        a = pd.Series(amount(D.index(t0))).reindex(sorted(U)).rank(pct=True)
        ter = [float(np.mean([lo < a[s] <= hi_ for s in down])) for lo, hi_ in ((0, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 1))]
        com = lambda X: float(np.mean([kind.get(s) == "보통주" for s in X]))
        members[name, s0], top5[name, s0] = down, hi
        rows.append(dict(universe=name, settle=s0, t0=t0, n_univ=len(U), young=young, n_si=len(d), cover=len(d) / len(U), dtc_floor=float((d == 1).mean()), dtc_cut=float(d[sorted(hi)].min()), n_hi=len(hi), split_out=len(sp), no_prev=len(no_prev), n_rt1=len(down), small_drop=small,
                         amt_lo=ter[0], amt_mid=ter[1], amt_hi=ter[2], com_univ=com(U), com_rt1=com(down)))
c.close()
T = pd.DataFrame(rows)
T.to_csv(OUT / "c01_anchors.csv", index=False, encoding="utf-8", lineterminator="\n", float_format="%.5g")
fh = open(OUT / "c01_rt1_counts.txt", "w", encoding="utf-8", newline="\n")


def say(*a):
    print(*a)
    print(*a, file=fh)


say(f"결제분 {len(S)}개 {S[0]} ~ {S[-1]} · 형식 불량 행 {bad[0]:,}개 중 RT-1 의 행 조건을 통과하는 것 {bad[1] or 0}개")
say("short_files_done 의 열", cols[0], "· short_interest 의 열", cols[1], "→ 적재 시각 열", "있음" if any(x in " ".join(sum(cols, [])) for x in ("fetched", "loaded", "_at", "utc")) else "없음")
say("\n적재 세션(실행 로그에서 복원, 적재 실행일 UTC)")
for s, r in LOADED.items():
    say(f"   {s} → {r} 적재 · 달력 {(dt.datetime.strptime(r, '%Y%m%d') - dt.datetime.strptime(s, '%Y%m%d')).days}일 뒤 · T0 {session(s)}")
say(f"\n결손 앵커: 지연 적재(같은 T0 에 더 늦은 결제분이 있음) {late} · 기록 구간의 결제분 {sum(1 for s in S[1:] if T0[s] and T0[s] >= min(rec))}개 중 {len([s for s in late if T0[s] >= min(rec)])}개 · 직전 결제분이 통째로 없음 0 · 그 세션 기록 없음 {sum(1 for s in S[1:] if T0[s] and T0[s] >= min(rec) and T0[s] not in rec)}")
for name, g in T.groupby("universe"):
    say(f"\n== 유니버스 {name}: 앵커 {len(g)}개 T0 {g.t0.min()} ~ {g.t0.max()}")
    for k, lab, m in (("n_univ", "유니버스 종목", 1), ("cover", "잔고 자료 보유율 %", 100), ("n_hi", "DTC 상위 20%", 1), ("n_rt1", "RT-1 종목 수", 1), ("small_drop", "  그중 1% 미만 감소", 1), ("split_out", "분할로 뺀 것", 1), ("no_prev", "직전 결제분 없음", 1), ("young", "상장 1년 미만(근사: 뺀 수 · 기록: 남은 수)", 1),
                      ("dtc_cut", "상위 20% 문턱 DTC", 1), ("dtc_floor", "DTC = 1.00 비율 %", 100), ("amt_lo", "RT-1 거래대금 하위 1/3 %", 100), ("amt_mid", "  가운데 %", 100), ("amt_hi", "  상위 %", 100), ("com_univ", "보통주 비중 유니버스 %", 100), ("com_rt1", "보통주 비중 RT-1 %", 100)):
        say(f"   {lab:38s} 중앙 {m * g[k].median():8.1f} · 최소 {m * g[k].min():8.1f} · 최대 {m * g[k].max():8.1f}")
    say(f"   10종목 미만 앵커 {int((g.n_rt1 < 10).sum())}/{len(g)} · 고 DTC 중 감소 비율 {g.n_rt1.sum() / g.n_hi.sum():.1%}")
    ks = [s for n, s in members if n == name]
    for lag in (1, 2, 6, 12):
        v = [len(members[name, a] & members[name, b]) / len(members[name, a]) for a, b in zip(ks, ks[lag:])]
        w = [len(top5[name, a] & top5[name, b]) / len(top5[name, a]) for a, b in zip(ks, ks[lag:])]
        if v:
            say(f"   {lag:2d}앵커 뒤에도 남는 비율: RT-1 {np.mean(v):.1%} · DTC 상위 20% {np.mean(w):.1%}")
    say(f"   한 번이라도 든 종목 {len(set().union(*[members[name, k] for k in ks])):,}")
fh.close()
