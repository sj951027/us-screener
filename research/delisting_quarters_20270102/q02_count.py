# -*- coding: utf-8 -*-
"""q02_count.py — 과거 연구에서 빠진 회사를 두 길로 센다. 정본은 mode=ro 로만 열고 네트워크 0 · 수익 계산 없음(가격은 $5 · 거래대금 기준을 어림하는 데만 쓴다).
  가) Form 25 길: 14개 분기 색인 → 회사(CIK) → 그때의 종목코드(insider_tx) → 정본 시세가 있나
  나) 공매도 잔고 길: FINRA 결제일마다 거래소에 있던 코드 전부(short_interest) → 정본 시세가 있나. 서류와 무관한 명단이라 가) 의 명단을 대조한다
같은 증권인지는 이름이 아니라 거래량 기록으로 가린다: FINRA 평균거래량 ÷ 같은 기간의 정본 거래량이 늘 일정하면 같은 증권이다(tapes · find).
사용: python q02_count.py <정본 폴더> → out/count.txt · out/form25_companies.csv · out/missing_by_date.csv · out/missing_companies.csv (약 1분)"""
import bisect
import collections as C
import csv
import datetime as dt
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parent / "delisting_form25_probe_20270101"), str(HERE.parents[1])]
import form25 as F                        # noqa: E402
from q01_fetch import QUARTERS            # noqa: E402
from us_mine_badges import same_house     # noqa: E402

SPAC = re.compile(r"ACQUI[SR]|DISRUPTIVE TECH|PERCEPTION CAPITAL|LEARN CW|FINTECH ECOSYSTEM|BLANK CHECK|MERGER (?:CORP|SUB)|\bSPAC\b", re.I)
FUND = re.compile(r"\bFUNDS?\b|\bETFS?\b|INCOME TRUST|MUNICIPAL|TORTOISE|TERM TRUST|STRATEGIC INCOME|HIGH YIELD|HIGH INCOME|ALCENTRA|CLOSED[- ]END|\bETN\b|ISHARES|PROSHARES|INVESCO .*TRUST", re.I)
SAME_TAPE = 0.06                          # 거래량 비(로그)가 이 폭 안에서만 흔들리면 같은 증권
FREE_SEARCH = 8                           # 결제일이 이만큼은 겹쳐야 다른 코드까지 뒤진다. 적으면 6천여 코드 가운데 우연히 맞는 것이 나온다(ATVI 가 남의 코드에 붙었다)
FREE_RANGE = 0.12                         # 다른 코드로 이을 때는 겹친 기간 '전부'에서 비가 이 폭 안이어야 한다
COLUMNS = ("기준일", "거래소 회사(코드를 이은 것)", "정본에 있음", "빠짐", "빠진 비율%", "빠짐: 영업회사 등", "빠짐: 스팩 · 펀드", "빠짐 중 가드 통과 추정", "정본의 가드 통과(영업회사 등)", "종류 모르는 코드")
OPERATING = ("영업회사 등", "이름 모름")
STUDIES = (("큰 승자 스캔(09-16)", "2024-06-17", "2026-08-13"), ("아키텍처 · 직교 스캔(09-06)", "2024-05-06", "2026-08-07"), ("넓은 스캔 v2(11-28)", "2023-11-07", "2026-11-18"), ("넓은 스캔 v2, 앵커 규칙 뒤", "2024-08-01", "2026-11-18"),
           ("이벤트 스캔(11-28), 앵커 규칙 뒤", "2023-11-01", "2026-10-22"), ("Form 4 군집 매수(12-31)", "2023-11-01", "2026-10-01"), ("8-K 1.01 · 8.01(12-31)", "2023-11-01", "2026-11-30"), ("증권 종류별 필터(12-31)", "2024-08-01", "2026-11-30"))


def iso(s):
    return s if "-" in s else f"{s[:4]}-{s[4:6]}-{s[6:]}"


def num(s):
    return s.replace("-", "")


def shift(d, n):
    return (dt.date.fromisoformat(d) + dt.timedelta(days=n)).isoformat()


def gap(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def sort_of(name):
    return "이름 모름" if not name else "스팩" if SPAC.search(name) else "펀드" if FUND.search(name) else "영업회사 등"


class Data:
    def __init__(self, src):
        def ro(n):
            return sqlite3.connect(f"{(Path(src) / n).resolve().as_uri()}?mode=ro", uri=True)
        con = ro("us_fundamentals.db")
        self.name, self.now, self.seen = {}, C.defaultdict(set), C.defaultdict(set)      # 회사 이름 · 지금 SEC 표의 코드 · (코드, 본 날)
        top = con.execute("SELECT MAX(updated) FROM cik_ticker").fetchone()[0]
        for c, t, n, u in con.execute("SELECT cik, ticker, name, updated FROM cik_ticker ORDER BY updated"):
            t = t.upper().replace(".", "-")
            self.name[c] = n
            self.seen[c].add((t, u))
            if u == top:
                self.now[c].add(t)
        clean = {s: F.clean_symbol(s) for s, in con.execute("SELECT DISTINCT symbol FROM insider_tx WHERE symbol IS NOT NULL")}
        self.owner = C.defaultdict(list)                       # 코드 → [(신고일, CIK)]. 내부자 신고만 쓴다 — 2026-08 에 생긴 cik_ticker 를 섞으면 그 무렵부터 분모가 갑자기 커진다
        self.price = C.defaultdict(list)                       # 내부자 거래 신고에 적힌 시장 가격(매수 · 매도 · 세금 원천) — 시세가 없는 회사의 가격대를 어림한다
        for c, s, d, code, p in con.execute("SELECT issuer_cik, symbol, filed, code, MAX(price) FROM insider_tx WHERE symbol IS NOT NULL AND filed IS NOT NULL GROUP BY 1,2,3,4"):
            if clean[s]:
                self.seen[c].add((clean[s], d))
                self.owner[clean[s]].append((d, c))
                if code in ("P", "S", "F") and p and p > 0:
                    self.price[c].append((d, p))
        for v in (*self.price.values(), *self.owner.values()):
            v.sort()
        con.close()
        self.con = ro("us_ohlcv.db")
        self.span = {s: (iso(a), iso(b)) for s, a, b in self.con.execute("SELECT symbol, MIN(date), MAX(date) FROM daily_ohlcv GROUP BY symbol")}
        self.holder = {t: c for c, v in self.now.items() for t in v}
        self.memo = {}
        self.exit = {}                                         # CIK → 마지막 Form 25 접수일(by_form25 가 채운다)
        self.tapes()

    def tapes(self):
        """결제 기간마다의 평균거래량 두 벌: FINRA 가 적은 것(si)과 정본 시세로 계산한 것(px). 분할이 있었으면 비가 1 이 아닌 값에서 일정하다."""
        con = self.con
        self.dates = [d for d, in con.execute("SELECT DISTINCT settlement_date FROM short_interest WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND settlement_date>='20230715' ORDER BY 1")]
        x = pd.read_sql("SELECT symbol, date, close, volume, close*volume AS amt FROM daily_ohlcv WHERE date>='20230301' ORDER BY symbol, date", con)
        x["k"] = np.searchsorted(self.dates, x.date)
        v = x[(x.k < len(self.dates)) & (x.date > "20230714")].groupby(["symbol", "k"]).volume.mean().unstack().reindex(columns=range(len(self.dates)))
        self.px_codes, self.px_log = list(v.index), np.log(v.where(v > 0).to_numpy(float))
        self.row, self.plain = {u: i for i, u in enumerate(self.px_codes)}, np.array([bool(re.fullmatch(r"[A-Z]{1,5}", u)) for u in self.px_codes])
        g = x.groupby("symbol", sort=False)
        x["ok"] = (x.close >= 5) & (g.amt.transform(lambda a: a.rolling(20).mean()) >= 1e6) & (g.cumcount() >= 62)
        cal, by = sorted(x.date[x.symbol == "AAPL"]), {d: set(a) for d, a in x[x.ok].groupby("date").symbol}
        self.passed = [by.get(cal[bisect.bisect_right(cal, d) - 1], set()) if cal else set() for d in self.dates]      # 가드: 종가 ≥ $5 · 20일 평균 거래대금 ≥ $1M · 63봉(분할 반영 종가라 당시 가격은 아니다)
        self.si, at = C.defaultdict(dict), {d: i for i, d in enumerate(self.dates)}      # 코드 → {결제일 번호: 평균거래량}. 장외와 꼬리표 붙은 코드(우선주 · 워런트)는 뺀다
        for d, s, a in con.execute("SELECT settlement_date, symbol, avg_daily_vol FROM short_interest WHERE market<>'OTC' AND settlement_date>='20230715'"):
            if d in at and re.fullmatch(r"[A-Z]{1,5}", s):
                self.si[s][at[d]] = float(a or 0)

    def who(self, s, t, back=730, ahead=365):
        """t 무렵 코드 s 를 쓰던 회사. t 앞에서 가장 가까운 신고, 없으면 바로 뒤 신고.
        신고가 2년 넘게 끊겼어도 그 회사가 지금도 그 코드를 쓰거나 t 뒤에 Form 25 를 냈으면 잇는다(신고가 뜸한 큰 회사가 빠지지 않게)."""
        v = self.owner.get(s, ())
        i = bisect.bisect_right(v, (t, 1 << 60)) - 1
        if i >= 0 and (gap(v[i][0], t) <= back or s in self.now.get(v[i][1], ()) or self.exit.get(v[i][1], "") >= t):
            return v[i][1]
        if i + 1 < len(v) and gap(t, v[i + 1][0]) <= ahead:
            a = self.span.get(s)
            return None if a and gap(t, a[0]) > 30 and self.holder.get(s) == v[i + 1][1] else v[i + 1][1]      # 상장하기 전이면 그때의 코드는 남의 것이다
        return None

    def spread(self, s, ks):
        """FINRA 의 코드 s(결제일 ks)와 정본의 모든 코드의 거래량 비가 얼마나 흔들리나 → (80% 점 − 20% 점, 최대 − 최소) | None(결제일이 셋 미만). 겹친 기간이 모자란 코드는 9."""
        ks = [k for k in ks if self.si.get(s, {}).get(k, 0) > 0]
        if len(ks) < 3:
            return None
        key = (s, ks[0], ks[-1], len(ks))
        if key not in self.memo:
            d = np.sort(self.px_log[:, ks] - np.log([self.si[s][k] for k in ks]), axis=1)      # 빈칸(nan)은 맨 뒤로 간다
            n, row = np.isfinite(d).sum(1), np.arange(len(d))
            at = lambda q: d[row, np.maximum(np.rint(q * (n - 1)).astype(int), 0)]              # 80% 점 − 20% 점
            enough = n >= max(3, 0.6 * len(ks))
            self.memo[key] = np.where(enough, at(.8) - at(.2), 9.0), np.where(enough & (n >= FREE_SEARCH) & self.plain, at(1) - at(0), 9.0)
        return self.memo[key]

    def find(self, c, s, ks):
        """회사 c 가 결제일 ks 에 코드 s 로 거래되던 증권이 정본의 어느 코드에 있나 → 코드 | None.
        c 가 지금 쓰거나 아무도 안 쓰는 코드면 믿는다. 남의 것이면(지주회사 전환 · 합병 승계 · 코드 재사용) 거래량 기록이 겹칠 때만 같은 증권으로 본다."""
        t0, t1 = iso(self.dates[min(ks)]), iso(self.dates[max(ks)])
        mine = [u for u in {u for u, _ in self.seen.get(c, ())} if u in self.span and self.holder.get(u) in (c, None)
                and self.span[u][0] <= t1 and self.span[u][1] >= max(shift(t1, -45), t0)]      # 시세가 45일 안에서 끝난 것은 '사라진 것까지 아는' 회사라 빠진 것이 아니다
        if mine:
            return max(mine, key=lambda u: (u == s, self.span[u][1]))
        w = self.spread(s, ks)
        if w is None:                                          # 결제일이 셋이 안 되면 이름으로 볼 수밖에 없다
            return s if s in self.span and self.span[s][0] <= t0 and same_house(self.name.get(c), self.name.get(self.holder.get(s))) else None
        if s in self.row and w[0][self.row[s]] <= SAME_TAPE:
            return s
        i = int(np.argmin(w[1]))
        return self.px_codes[i] if w[1][i] <= FREE_RANGE else None

    def last_price(self, cik, t, days=365):
        v = self.price.get(cik, ())
        i = bisect.bisect_right(v, (t, 1e18)) - 1
        return v[i][1] if i >= 0 and gap(v[i][0], t) <= days else None


def by_form25(D, say):
    """→ {CIK: dict(company, filed=마지막 Form 25, form15, symbol, status …)}"""
    rows = C.defaultdict(list)
    for y, q in QUARTERS:
        for r in F.read_index(HERE / f"work/idx/form_{y}Q{q}.gz"):
            rows[r["cik"]].append({**r, "q": f"{y}Q{q}"})
    out = {}
    for c, v in rows.items():
        f25 = sorted((r for r in v if r["form"] in F.FORM25), key=lambda r: r["filed"])
        if not f25:
            continue
        last = f25[-1]
        D.exit[c] = last["filed"]
        D.name.setdefault(c, last["company"])
        f15 = [r["filed"] for r in v if r["form"].startswith("15-12") and r["filed"] >= f25[0]["filed"]]
        sym = F.link(D.seen.get(c, ()), last["filed"]) or next((u for u in sorted(D.now.get(c, ())) if u in D.span), None)
        k1 = max(0, bisect.bisect_right(D.dates, num(last["filed"])) - 1)      # 시세는 2023-07-13 부터라 첫 결제일(07-31)보다 앞은 보지 않는다
        ks = [k for k in range(max(0, k1 - 24), k1 + 1) if k in D.si.get(sym, ())] or [k1]
        at = D.find(c, sym, ks) if sym else None
        st = "코드 모름" if not sym else "시세 없음" if not at else "지금도 SEC 표 · 시세 있음" if c in D.now else "시세 있음"
        out[c] = dict(cik=c, company=last["company"], quarter=last["q"], filed=last["filed"], n25=len({r["accn"] for r in f25}), form15=min(f15) if f15 else "", symbol=sym or "", price_code=at or "", status=st, sort=sort_of(last["company"]))
    say(f"== 가. Form 25 를 낸 회사 {len(out)}곳(2023Q3 ~ 2026Q4, 마지막 접수 분기로 셈): {dict(C.Counter(r['status'] for r in out.values()).most_common())}")
    lost = [r for r in out.values() if r["status"] == "시세 없음"]
    say(f"   시세 없음 {len(lost)}: {dict(C.Counter(r['sort'] for r in lost).most_common())}(이름으로 가름) · Form 15 까지 낸 곳 {sum(bool(r['form15']) for r in lost)}")
    say("   분기별 시세 없음(영업회사 등 / 스팩 · 펀드) · 코드 모름")
    for y, q in QUARTERS:
        z = [r for r in out.values() if r["quarter"] == f"{y}Q{q}"]
        a = [r for r in z if r["status"] == "시세 없음"]
        say(f"     {y}Q{q}: {sum(r['sort'] == '영업회사 등' for r in a):3d} / {sum(r['sort'] != '영업회사 등' for r in a):3d} · {sum(r['status'] == '코드 모름' for r in z):3d}")
    return out


def by_finra(D, form25, say):
    """→ (기준일별 표, 빠진 회사 목록, {CIK: [(기준일, 코드, 가드 통과 추정)]})"""
    dates = [iso(d) for d in D.dates]
    gone = {c: shift(r["filed"], 60) for c, r in form25.items() if r["form15"] and c not in D.now}      # 등록까지 말소한 회사의 코드가 그 뒤에 보이면 남이 다시 쓰는 것
    runs, unk = C.defaultdict(list), C.Counter()               # (회사, 코드) → 결제일 번호들
    for s, v in D.si.items():
        for k in sorted(v):
            c = D.who(s, dates[k])
            if c is None or dates[k] > gone.get(c, "9"):
                unk[k] += s not in D.span
            else:
                runs[c, s].append(k)
    at = {cs: D.find(*cs, ks) for cs, ks in runs.items()}
    have, lost, kept, guard_ok = C.defaultdict(set), C.defaultdict(dict), C.Counter(), C.defaultdict(set)
    op = {c: sort_of(D.name.get(c)) in OPERATING for c, _ in runs}
    for (c, s), ks in runs.items():
        for k in ks if at[c, s] else ():
            have[k].add(c)
    for (c, s), ks in runs.items():
        for k in ks:
            p = D.last_price(c, dates[k])
            big = bool(p and p >= 5 and p * D.si[s][k] >= 1e6)
            if at[c, s]:
                real = at[c, s] in D.passed[k]
                if real and op[c]:
                    guard_ok[k].add(c)
                kept[bool(p), big, real] += 1                  # 어림 가드가 맞는지 시세가 있는 회사로 확인한다
            elif c not in have[k]:                             # 같은 회사의 다른 종류 주식에 시세가 있으면 빠진 회사가 아니다
                lost[c][k] = (s, big or lost[c].get(k, ("", False))[1])
    last_code = {c: v[max(v)][0] for c, v in lost.items()}
    for s in [x for x, n in C.Counter(last_code.values()).items() if n > 1]:      # 회사 번호만 둘인 한 회사: 같은 코드로 이어지면 뒤의 번호로 합친다
        a = sorted((c for c, x in last_code.items() if x == s), key=lambda c: min(lost[c]))
        for x, y in zip(a, a[1:]):
            if 0 <= min(lost[y]) - max(lost[x]) <= 3:
                lost[y] = {**lost.pop(x), **lost[y]}
    table = []
    for k, d in enumerate(dates):
        miss = [c for c, v in lost.items() if k in v]
        mo = [c for c in miss if op[c]]
        tot = len(have[k]) + len(miss)
        table.append(dict(zip(COLUMNS, (d, tot, len(have[k]), len(miss), f"{100 * len(miss) / tot:.1f}", len(mo), len(miss) - len(mo), sum(lost[c][k][1] for c in mo), len(guard_ok[k]), unk[k]))))
    comp = []
    for c, v in lost.items():
        f = form25.get(c, {})
        comp.append(dict(cik=c, symbol=v[max(v)][0], company=D.name.get(c, ""), sort=sort_of(D.name.get(c)), first_seen=dates[min(v)], last_seen=dates[max(v)], n_dates=len(v), guard_est=int(any(b for _, b in v.values())), form25=f.get("filed", ""), form15=f.get("form15", "")))
    say(f"\n== 나. FINRA 결제일 {len(dates)}개({dates[0]} ~ {dates[-1]}): 거래소에 있었는데 정본 시세가 없는 회사")
    picks = {max((d for d in dates if d <= x), default="") for x in ("2023-11-01", "2024-02-01", "2024-08-01", "2025-02-01", "2025-08-01", "2026-02-01", "2026-06-30", "2026-07-15", "2026-12-15")}
    for r in table:
        if r["기준일"] in picks:
            say("   " + " · ".join(f"{k} {v}" for k, v in r.items()))
    late = [r["빠짐: 영업회사 등"] for r in table if r["기준일"] >= "2026-07-15"]
    say(f"   정본이 상장 목록을 쫓기 시작한 2026-07-15 뒤의 빠짐(영업회사 등): {min(late, default=0)} ~ {max(late, default=0)}")
    heir = sorted({(s, u) for (c, s), u in at.items() if u and D.holder.get(u) not in (c, None)})
    say(f"   거래량 기록 · 이름으로 이은 승계(회사 번호가 다름) {len(heir)}건: {[f'{s}→{u}' for s, u in heir]}")
    a, b, c1, c2 = kept[True, True, True], kept[True, True, False], kept[True, False, True], kept[False, False, True]
    say(f"   어림 가드 확인(시세가 있는 회사 · 날짜 쌍): 넘었다고 한 것 중 맞음 {100 * a / (a + b):.0f}% · 실제로 넘은 것 중 찾음 — 가격이 적힌 신고가 있으면 {100 * a / (a + c1):.0f}%, 모두 넣으면 {100 * a / (a + c1 + c2):.0f}%")
    o = [r for r in comp if r["sort"] in OPERATING]
    say(f"   한 번이라도 빠진 회사 {len(comp)}: {dict(C.Counter(r['sort'] for r in comp).most_common())} · 영업회사 등과 이름 모름 {len(o)} 중 가드 통과 추정 {sum(r['guard_est'] for r in o)}")
    w = [float(x[1].min()) for (c, s), ks in runs.items() if not at[c, s] and len(ks) >= FREE_SEARCH for x in [D.spread(s, ks)] if x is not None]
    if w:
        say(f"   빠졌다고 한 것(결제일 {FREE_SEARCH}개 이상)과 가장 비슷한 정본 코드의 비 폭: 최소 {min(w):.2f} · 1% {np.percentile(w, 1):.2f} · 5% {np.percentile(w, 5):.2f} · 중앙 {np.median(w):.2f}(같은 증권 기준 {FREE_RANGE})")
    say(f"   빠졌다고 한 것 중 결제일이 {FREE_SEARCH}개가 안 돼 다른 코드를 뒤지지 못한 것 {sum(len(ks) < FREE_SEARCH for cs, ks in runs.items() if not at[cs])}")
    return table, comp, {c: [(dates[k], s, g) for k, (s, g) in sorted(v.items())] for c, v in lost.items()}


def main():
    fh = open(HERE / "out/count.txt", "w", encoding="utf-8", newline="\n")

    def say(*a):
        print(*a)
        print(*a, file=fh)
    D = Data(sys.argv[1])
    f25 = by_form25(D, say)
    table, comp, lost = by_finra(D, f25, say)
    say("\n== 다. 두 명단의 대조(FINRA 쪽에서 빠진 영업회사 등 · 이름 모름, 2023-08 ~ 2026-06 에 마지막으로 보인 것)")
    z = [r for r in comp if r["sort"] in OPERATING and "2023-08-01" <= r["last_seen"] <= "2026-06-15"]
    say(f"   {len(z)}곳 중 Form 25 가 있는 것 {sum(bool(r['form25']) for r in z)}")
    a = {c for c, r in f25.items() if r["status"] == "시세 없음" and r["sort"] == "영업회사 등"}
    say(f"   거꾸로, Form 25 길의 '시세 없음' 영업회사 {len(a)}곳 중 FINRA 에서도 거래소 종목으로 보인 것 {len(a & set(lost))}")
    say("\n== 라. 연구마다 그 구간에 한 번이라도 빠진 회사(FINRA 길)")
    say("   연구 | 구간 | 빠진 영업회사 등(이름 모름 포함) | 그중 가드 통과 추정 | 기준일 평균: 빠진 비율 · 가드 통과 추정 빠짐 / (빠짐 + 정본)")
    ok = {r["cik"] for r in comp if r["sort"] in OPERATING}
    for nm, a, b in STUDIES:
        m = {c for c, v in lost.items() if c in ok and any(a <= t <= b for t, _, _ in v)}
        g = {c for c in m if any(a <= t <= b and big for t, _, big in lost[c])}
        rows = [r for r in table if a <= r["기준일"] <= b]
        miss = sum(float(r["빠진 비율%"]) for r in rows) / len(rows)
        share = 100 * sum(r["빠짐 중 가드 통과 추정"] / (r["빠짐 중 가드 통과 추정"] + r["정본의 가드 통과(영업회사 등)"]) for r in rows) / len(rows)
        say(f"   {nm} | {a} ~ {b} | {len(m)} | {len(g)} | {miss:.1f}% · {share:.1f}%")
    for f, rows in (("form25_companies.csv", sorted(f25.values(), key=lambda r: (r["filed"], r["cik"]))), ("missing_by_date.csv", table), ("missing_companies.csv", sorted(comp, key=lambda r: (r["last_seen"], r["cik"])))):
        with open(HERE / "out" / f, "w", encoding="utf-8", newline="") as h:
            w = csv.DictWriter(h, list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    fh.close()


if __name__ == "__main__":
    main()
