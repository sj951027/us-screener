# -*- coding: utf-8 -*-
"""실적 8-K(Item 2.02) 층화 표본 추출. 사용: python s01_sample_8k.py <DB 폴더>  → sample_8k.csv

모집단: 접수(accepted, UTC) 2024-12-22 ~ 2026-12-21(24개월) 의 form '8-K' 중 items 에 2.02, CIK 가 최신 us_mus_v0 유니버스에 있는 것.
  → '지금 목록'이라 그 사이 상장폐지·탈락한 회사가 없다(문서 모양 측정용이지 수익 검증용이 아니다).
층: 시총 3단(대형 ≥ 100억 달러 · 중형 20억~100억 · 소형 < 20억, 가장 최근 값) × 업종 11개. 시총 층마다 60건, 층 안에서는 업종을 돌아가며 뽑는다.
회사당 1건. 개발(dev) 80 · 채점(test) 100 은 뽑힌 뒤 시총 층별로 무작위로 가른다 — 규칙은 dev 만 보고 쓴다.
"""
import collections as C
import csv
import os
import random
import sys

from common import HERE, ro

D0, D1, SEED, PER = "2024-12-22", "2026-12-21", 20261228, 60
N_TEST = {"L": 33, "M": 33, "S": 34}


def tier(x):
    return "L" if x >= 1e10 else "M" if x >= 2e9 else "S"


def population(d):
    o, f = ro(os.path.join(d, "us_ohlcv.db")), ro(os.path.join(d, "us_fundamentals.db"))
    md = o.execute("select max(date) from score_daily where model='us_mus_v0'").fetchone()[0]
    uni = {r[0] for r in o.execute("select symbol from score_daily where model='us_mus_v0' and date=?", (md,))}
    cap = dict(o.execute("select symbol,market_cap from (select symbol,market_cap,max(date) from valuation_rotate "
                         "where market_cap>0 group by symbol)"))
    sec = dict(o.execute("select symbol,sector from sector_cache"))
    c2t = C.defaultdict(list)
    for c, t in f.execute("select cik,ticker from cik_ticker"):
        if t in uni:
            c2t[c].append(t)
    pop, seen = [], set()
    for c, accn, filed, acc, items in f.execute(
            "select cik,accn,filed,accepted,items from earnings_events where form='8-K' and is_earnings=1 "
            "and substr(accepted,1,10)>=? and substr(accepted,1,10)<=?", (D0, D1)):
        if c not in c2t or accn in seen:
            continue
        t = max(c2t[c], key=lambda s: (cap.get(s, 0), s))
        if t not in cap or t not in sec:
            continue
        seen.add(accn)
        pop.append(dict(cik=c, accn=accn, ticker=t, filed=filed, accepted=acc, items=items, cap=cap[t], tier=tier(cap[t]), sector=sec[t]))
    return md, len(uni), pop


def main():
    md, nu, pop = population(sys.argv[1])
    print("유니버스 %s %d종목 · 모집단 2.02 8-K %d건(24개월)" % (md, nu, len(pop)), dict(C.Counter(p["tier"] for p in pop)))
    rnd = random.Random(SEED)
    pop.sort(key=lambda p: p["accn"])
    out = []
    for tr in "LMS":
        by = C.defaultdict(list)
        for p in pop:
            if p["tier"] == tr:
                by[p["sector"]].append(p)
        for v in by.values():
            rnd.shuffle(v)
        used, pick, secs = set(), [], sorted(by)
        while len(pick) < PER:
            rnd.shuffle(secs)
            for s in secs:
                while by[s] and by[s][-1]["cik"] in used:
                    by[s].pop()
                if by[s] and len(pick) < PER:
                    p = by[s].pop()
                    used.add(p["cik"])
                    pick.append(p)
        rnd.shuffle(pick)
        for i, p in enumerate(pick):
            p["split"] = "test" if i < N_TEST[tr] else "dev"
        out += pick
    out.sort(key=lambda p: (p["split"], p["tier"], p["accn"]))
    for sp in ("dev", "test"):
        for i, p in enumerate([p for p in out if p["split"] == sp], 1):
            p["id"] = "%s%03d" % (sp[0].upper(), i)
    with open(os.path.join(HERE, "sample_8k.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["id", "split", "tier", "sector", "ticker", "cik", "accn", "filed", "accepted", "items", "cap"])
        w.writeheader()
        w.writerows(out)
    print("표본", len(out), C.Counter((p["split"], p["tier"]) for p in out), C.Counter(p["sector"] for p in out))
    with open(os.path.join(HERE, "population_8k.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["tier", "n_202_24m"])
        w.writerows(sorted(C.Counter(p["tier"] for p in pop).items()))


if __name__ == "__main__":
    main()
