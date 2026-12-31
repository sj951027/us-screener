# -*- coding: utf-8 -*-
"""lib_ev.py — earnings_events 의 8-K → 네 묶음의 신호(SPEC §2). 가드 · 기간은 여기서 걸지 않는다."""
import datetime as dt
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

from lib_px import ro

NY = ZoneInfo("America/New_York")
GROUPS = ("A", "AK", "B", "O")
FIN = {"2.03", "3.02", "3.03", "5.03"}      # 자금 조달 · 증권 조건 변경 항목
COOL = 90


def kinds(items):
    s = {x.strip() for x in (items or "").split(",")} - {""}
    if not s or "2.02" in s:
        return ()
    g = ["A"] * ("1.01" in s) + ["AK"] * ("1.01" in s and not s & FIN) + ["B"] * ("8.01" in s)
    return tuple(g) or (("O",) if s != {"9.01"} else ())


def signals(src, log=print):
    """→ {묶음: [(cik, 동부 접수일 'YYYYMMDD')]} — 같은 날 실적(2.02) 공시가 있는 회사 제외 · 대조는 같은 날 신호 공시가 있는 회사도 제외 · 회사별 90일 중복 제거까지. (접수일 순)"""
    c = ro(src, "us_fundamentals.db")
    raw = c.execute("SELECT cik, accepted, items FROM earnings_events WHERE form='8-K' AND accepted>='2023-01-01'").fetchall()
    c.close()
    per, earn, bad, self_ab = defaultdict(set), set(), 0, set()
    for cik, acc, items in raw:
        try:
            a = dt.datetime.fromisoformat(acc.replace("Z", "+00:00")).astimezone(NY).strftime("%Y%m%d")
        except (ValueError, AttributeError):
            bad += 1
            continue
        if "2.02" in {x.strip() for x in (items or "").split(",")}:
            earn.add((cik, a))
        for g in kinds(items):
            per[g].add((a, cik))
            if g != "O":
                self_ab.add((cik, a))
    log(f"8-K {len(raw):,}건(접수 2023-01-01 ~) · 시각을 못 읽은 것 {bad} · 실적(2.02) 공시일 {len(earn):,}")
    out = {}
    day = lambda s: dt.date(int(s[:4]), int(s[4:6]), int(s[6:]))
    for g in GROUPS:
        last, keep, n = {}, [], Counter()
        for a, cik in sorted(per[g]):
            if (cik, a) in earn:
                n["같은날실적"] += 1
                continue
            if g == "O" and (cik, a) in self_ab:
                n["같은날신호"] += 1
                continue
            if cik in last and (day(a) - last[cik]).days <= COOL:
                n["90일안"] += 1
                continue
            last[cik] = day(a)
            keep.append((cik, a))
        out[g] = keep
        log(f"{g}: 회사-날 {len(per[g]):,} → 신호 {len(keep):,} · 버린 것 {dict(n)}")
    return out


def filers(src, mk, tk, back=250):
    """날 × 종목: 진입일 i 의 앞 back 거래일 안(진입일로 옮긴 자리 i-back+1 … i)에 8-K(항목 무관)를 낸 회사의 종목인가."""
    import numpy as np
    c = ro(src, "us_fundamentals.db")
    raw = c.execute("SELECT cik, accepted FROM earnings_events WHERE form='8-K' AND accepted>='2022-09-01'").fetchall()
    c.close()
    F, Da = np.zeros((mk.nd + 1, mk.ns), np.int32), np.array(mk.D)
    first = np.datetime64(f"{mk.D[0][:4]}-{mk.D[0][4:6]}-{mk.D[0][6:]}")
    for cik, acc in raw:
        a = dt.datetime.fromisoformat(acc.replace("Z", "+00:00")).astimezone(NY)
        i = int(np.searchsorted(Da, a.strftime("%Y%m%d"), side="right"))
        if i == 0:                                    # D 가 시작하기 전 공시 — 평일 수로 거슬러 센다
            i = -int(np.busday_count(a.date(), first)) + 1
        for j in tk.get(cik, ()):
            if i < mk.nd and i + back > 0:
                F[max(i, 0), j] += 1
                F[min(i + back, mk.nd), j] -= 1
    return np.cumsum(F, axis=0)[:-1] > 0


def tickers(src, sj):
    """→ {cik: [시세 열 번호]} — 회사가 둘 이상 붙은 종목코드는 뺀다."""
    c = ro(src, "us_fundamentals.db")
    rows = [(k, t.strip().upper()) for k, t in c.execute("SELECT cik, ticker FROM cik_ticker") if t]
    c.close()
    n = Counter(t for _, t in set(rows))
    out = defaultdict(list)
    for k, t in sorted(set(rows)):
        if n[t] == 1 and t in sj:
            out[k].append(sj[t])
    return out
