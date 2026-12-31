# -*- coding: utf-8 -*-
"""기준값의 근거를 정본 사본에서 잰다(읽기 전용 · 네트워크 0 · 종목명은 찍지 않는다).
① 순위 변동 분포(RANK_DROP) ② '작년 발표일 + 364일' 어림이 실제 실적 발표를 얼마나 미리 잡나(EARN_*).
사용: python measure_basis.py <us-screener-data 폴더>     수 초 걸린다"""
import collections
import datetime as dt
import sqlite3
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import us_watchlist as W      # noqa: E402 — 실제로 쓰는 규칙 그대로 잰다

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
D = sys.argv[1]


def ro(name):
    return sqlite3.connect(f"file:{D}/{name}?mode=ro", uri=True)


o = ro("us_ohlcv.db")
by = collections.defaultdict(dict)
for d, s, r in o.execute("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0'"):
    by[d][s] = r
days = sorted(by)
print(f"[순위] us_mus_v0 {len(days)}세션 {days[0]} ~ {days[-1]} · 전일 대비 하락 폭(양수 = 밀림)")
for lo, hi in ((1, 200), (201, 500), (501, 1500), (1501, 9999)):
    x = [by[b][s] - r for a, b in zip(days, days[1:]) for s, r in by[a].items() if lo <= r <= hi and s in by[b]]
    print(f"  전일 {lo:>4} ~ {hi:<4}: n={len(x):>7,} · 100 이상 {sum(v >= 100 for v in x) / len(x):6.1%} · 300 이상 {sum(v >= 300 for v in x) / len(x):6.1%}")

f = ro("us_fundamentals.db")
uni = set(by[days[-1]])
ciks = {c for c, t in f.execute("SELECT cik, ticker FROM cik_ticker") if t.upper().replace(".", "-") in uni}
ev = collections.defaultdict(set)
for c, d in f.execute("SELECT cik, filed FROM earnings_events WHERE is_earnings=1 AND form='8-K'"):
    if c in ciks:
        ev[c].add(dt.date.fromisoformat(d))
last, start = max(max(v) for v in ev.values()), dt.date(2025, 7, 1)
end = last - dt.timedelta(days=14)                     # 표시 뒤 14일 안에 발표가 있었나를 볼 수 있는 마지막 날
print(f"[실적] 지금 순위 유니버스 회사 {len(ciks):,} 중 8-K 2.02 기록이 있는 회사 {len(ev):,} · 평가 {start} ~ {end} · 회사는 넷에 하나씩")
near = lambda v, a, lo, hi: any(lo <= (x - a).days <= hi for x in v)
# 본 발표 = 뒤 EARN_PRE 일 안에 2.02 가 또 없는 것(정기보고서와 대조한 것이 아니라 간격으로 정한 뜻이다)
days_all = [start + dt.timedelta(days=k) for k in range((end - start).days + 1)]
seen = total = shown = soon = 0
err = []
for c, v in ev.items():
    if c % 4:
        continue
    body = [a for a in v if not near(v, a, 1, W.EARN_PRE)]
    est = {a + dt.timedelta(days=W.EARN_LAG) for a in v}
    on = {}
    for d in days_all:
        if near(est, d, -W.EARN_WINDOW, W.EARN_WINDOW):   # 어림한 날 근처가 아니면 물을 것도 없다
            e = W.expected({x for x in v if x <= d}, d)       # 그날까지 아는 것만 준다
            if e:
                on[d] = e
    shown += len(on)
    soon += sum(near(body, d, 1, 14) for d in on)
    for e in set(on.values()):
        if e <= end:
            err.append(min(((a - e).days for a in body), key=abs, default=999))
    for a in body:
        if start + dt.timedelta(days=3) <= a <= end:
            total += 1
            seen += any(a - dt.timedelta(days=k) in on for k in (1, 2, 3))
print(f"  어림한 날과 가장 가까운 본 발표의 차이(n={len(err):,}): " + " · ".join(f"{w}일 안 {sum(abs(e) <= w for e in err) / len(err):.0%}" for w in (0, 1, 3, 7)))
print(f"  본 발표 {total:,}건 중 D-3 ~ D-1 에 한 번이라도 보인 것 {seen / total:.0%}")
print(f"  표시한 날(회사 × 날) {shown:,} 중 그 뒤 14일 안에 본 발표가 있은 것 {soon / shown:.0%}")
