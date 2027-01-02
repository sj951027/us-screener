# -*- coding: utf-8 -*-
"""p01_tickers_match.py — Sharadar 무료 종목표가 우리 '빠진 영업회사' 명단과 CIK 로 이어지는지 잰다(결제 전 확인).

요청은 종목표 일괄 파일 한 번(302 + 파일 = 2회)뿐이다. 가격 · 수익은 받지도 계산하지도 않는다.
받은 종목표와 종목별 대조 표는 work/ 에만 둔다(.gitignore — Sharadar 자료는 재배포 금지). out/match.txt 에는 건수 · 비율만 쓴다.

'이음'의 뜻(REPORT.md §2-1 의 1 ~ 3번을 종목표만으로 볼 수 있는 데까지):
  CIK 이음   = 종목표의 가격 표(stocks) 행 중 secfilings 주소의 CIK 가 우리 CIK 와 같은 것이 있다
  기간 이음  = 그 행의 가격 기간 [firstpricedate, lastpricedate] 이 우리가 그 코드를 거래소에서 본 기간과 겹치고,
               마지막 가격일이 '마지막으로 본 결제일'보다 END_EARLY_D 일 넘게 이르지 않다(= 우리가 메울 끝부분이 있다)
판정선은 기간 이음 기준이다. 거래량 지문(§2-1 의 4번)은 가격을 받아야 볼 수 있어 여기서는 못 본다."""
import csv
import datetime as dt
import io
import re
import statistics
import sys
import zipfile
from collections import Counter
from pathlib import Path

from vendor_polite import Polite, Stop

HERE = Path(__file__).resolve().parent
MISSING = HERE.parent / "delisting_quarters_20270102" / "out" / "missing_companies.csv"
WORK, OUT = HERE / "work", HERE / "out"

TODAY = dt.date(2027, 1, 2)             # 이 측정의 기준일(5년 구간 계산용) — 실행일이 아니라 고정값
GUARD_FROM = "2023-11"                  # '가드 통과 추정 427곳' = 2023-11 이후에 마지막으로 보인 영업회사 중 guard_est = 1 (REPORT.md §1)
GATE = 0.90                             # REPORT.md §5-3 의 멈춤 기준
END_EARLY_D = 20                        # 결제일은 격주라, 마지막 가격일이 마지막 결제일보다 이만큼(달력일) 넘게 이르면 끝부분이 빈 것으로 본다
TIER_YEARS = 5
PRICE_TABLE = "stocks"
CIK_RE = re.compile(r"CIK=0*(\d+)")
SUFFIX_RE = re.compile(r"^(.*?)(\d+)$")   # 재사용된 코드의 옛 회사에 Sharadar 가 붙이는 숫자


def cik_of(secfilings):
    m = CIK_RE.search(secfilings or "")
    return int(m.group(1)) if m else None


def day(s):
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def base_ticker(t):
    """AXNX1 → AXNX. 숫자가 없으면 그대로."""
    m = SUFFIX_RE.match(t or "")
    return m.group(1) if m and m.group(1) else (t or "")


def pick(cands, symbol, last_seen):
    """같은 CIK 의 가격 행 여럿 중 우리 코드에 해당하는 것 하나. 코드(숫자 뗀 것)가 같은 행 → 보통주 → 마지막 가격일이 가까운 행 순."""
    def key(r):
        lp = day(r["lastpricedate"])
        return (base_ticker(r["ticker"]) != symbol and r["ticker"] != symbol,
                "Common Stock" not in r["category"],
                abs((lp - last_seen).days) if lp and last_seen else 10 ** 6)
    return min(cands, key=key) if cands else None


def judge(row, first_seen, last_seen):
    """기간 이음인가. (참/거짓, 마지막 가격일 − 마지막 결제일[일])"""
    fp, lp = day(row["firstpricedate"]), day(row["lastpricedate"])
    if not (fp and lp and first_seen and last_seen):
        return False, None
    gap = (lp - last_seen).days
    return (fp <= last_seen and lp >= first_seen and gap >= -END_EARLY_D), gap


def load_tickers(zpath):
    with zipfile.ZipFile(zpath) as z, z.open(z.namelist()[0]) as fh:
        return list(csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8")))


def pct(a, b):
    return f"{a}/{b} = {100 * a / b:.1f}%" if b else f"{a}/0"


def quantiles(xs):
    xs = sorted(xs)
    if not xs:
        return "없음"
    q = lambda p: xs[min(len(xs) - 1, int(p * len(xs)))]
    return f"5% {q(.05)} · 25% {q(.25)} · 중앙 {statistics.median(xs):g} · 75% {q(.75)} · 95% {q(.95)} (일, n={len(xs)})"


def measure(missing, tickers):
    """건수만 든 dict 와, 종목별 대조 행(비공개용)을 준다."""
    price = [r for r in tickers if r["table"] == PRICE_TABLE]
    by_cik, by_ticker = {}, {}
    for r in price:
        c = cik_of(r["secfilings"])
        if c is not None:
            by_cik.setdefault(c, []).append(r)
        by_ticker.setdefault(r["ticker"], []).append(r)
    tier_from = TODAY.replace(year=TODAY.year - TIER_YEARS)
    detail, S = [], Counter()
    gaps, gaps_guard = [], []
    for m in missing:
        cik, sym = int(m["cik"]), m["symbol"]
        fs, ls = day(m["first_seen"]), day(m["last_seen"])
        guard = m["guard_est"] == "1" and m["last_seen"] >= GUARD_FROM
        S["all"] += 1
        S["guard"] += guard
        row = pick(by_cik.get(cik, []), sym, ls)
        same_sym_other = [r for r in by_ticker.get(sym, []) if cik_of(r["secfilings"]) != cik]   # 우리 코드를 지금 다른 회사가 쓰는가
        S["sym_other_co"] += bool(same_sym_other)
        S["sym_other_co_live"] += any(r["isdelisted"] == "N" for r in same_sym_other)
        d = {"cik": cik, "symbol": sym, "guard": int(guard), "cik_hit": int(row is not None), "ok": 0}
        if row is None:
            by_sym = [r for r in by_ticker.get(sym, []) + [x for t, xs in by_ticker.items() if base_ticker(t) == sym and t != sym for x in xs]
                      if judge(r, fs, ls)[0] and abs(judge(r, fs, ls)[1]) <= 45]
            S["nocik_sym_date"] += bool(by_sym)
            S["nocik_sym_date_guard"] += bool(by_sym) and guard
            detail.append(d)
            continue
        ok, gap = judge(row, fs, ls)
        suffixed = row["ticker"] != sym and base_ticker(row["ticker"]) == sym
        renamed = base_ticker(row["ticker"]) != sym
        in_tier = bool(day(row["lastpricedate"]) and day(row["lastpricedate"]) >= tier_from)
        S["cik_hit"] += 1
        S["cik_hit_guard"] += guard
        S["ok"] += ok
        S["ok_guard"] += ok and guard
        S["suffixed"] += ok and suffixed
        S["suffixed_guard"] += ok and suffixed and guard
        S["other_ticker"] += ok and renamed
        S["other_ticker_related"] += ok and renamed and sym in row["relatedtickers"].split()
        S["delisted_flag"] += ok and row["isdelisted"] == "Y"
        S["tier"] += ok and in_tier
        S["tier_guard"] += ok and in_tier and guard
        S["tier_full_window"] += ok and in_tier and bool(fs and fs >= tier_from)
        S["no_figi"] += ok and not row["figi"]
        S["cat:" + row["category"]] += ok
        if ok:
            gaps.append(gap)
            if guard:
                gaps_guard.append(gap)
        elif gap is not None:
            S["early_end" if gap < -END_EARLY_D else "no_overlap"] += 1
        d.update(ok=int(ok), permaticker=row["permaticker"], ticker=row["ticker"], gap=gap, lastpricedate=row["lastpricedate"], in_tier=int(in_tier))
        detail.append(d)
    return dict(S=S, gaps=gaps, gaps_guard=gaps_guard, n_price=len(price), n_price_cik=sum(len(v) for v in by_cik.values()), tier_from=tier_from), detail


def report(res, status_line):
    S, L = res["S"], []
    a, g = S["all"], S["guard"]
    passed = g and S["ok_guard"] / g >= GATE
    L += [f"== Sharadar 무료 종목표 이음률 (기준일 {TODAY}, 가격 · 수익 미계산)",
          f"   {status_line}",
          f"   종목표의 가격 표 행 {res['n_price']} · 그중 CIK 가 읽히는 행 {res['n_price_cik']}",
          "",
          f"① 빠진 영업회사 전체: 기간 이음 {pct(S['ok'], a)}   (CIK 만 이음 {pct(S['cik_hit'], a)})",
          f"② 가드 통과 추정({GUARD_FROM} 이후 · guard_est=1): 기간 이음 {pct(S['ok_guard'], g)}   (CIK 만 이음 {pct(S['cik_hit_guard'], g)})",
          f"   판정선 {GATE:.0%} → {'통과' if passed else '미달'}",
          "",
          "③ 마지막 가격일 − 마지막으로 본 FINRA 결제일",
          f"   전체 이음: {quantiles(res['gaps'])}",
          f"   가드 이음: {quantiles(res['gaps_guard'])}",
          f"   이음 중 30일 넘게 더 이어진 것(장외 봉 · 늦은 상폐 후보) {sum(x > 30 for x in res['gaps'])} · 90일 넘게 {sum(x > 90 for x in res['gaps'])}",
          f"   코드 재사용: 옛 회사 코드에 숫자가 붙은 이음 {S['suffixed']}(가드 {S['suffixed_guard']}) · 우리 코드를 다른 회사 행이 쓰는 것 {S['sym_other_co']}(그중 지금 상장 {S['sym_other_co_live']})",
          f"   코드가 아예 다른 이음(장외 코드 · 개명 · 승계) {S['other_ticker']}(그중 Sharadar 의 옛 코드 칸에 우리 코드가 있는 것 {S['other_ticker_related']}) · 이음 중 상폐 표시 {S['delisted_flag']} · FIGI 빈 것 {S['no_figi']}",
          "",
          f"④ {TIER_YEARS}년 구간({res['tier_from']} 이후로 가정 — 구간 정의는 업체 문서에서 확인 못 함)",
          f"   마지막 가격일이 구간 안: 전체 {pct(S['tier'], S['ok'])} · 가드 {pct(S['tier_guard'], S['ok_guard'])}   (처음 본 결제일까지 구간 안 {S['tier_full_window']})",
          "",
          "== 이어지지 않은 것",
          f"   CIK 없음 {a - S['cik_hit']}(가드 {g - S['cik_hit_guard']}) — 그중 코드와 날짜로는 맞는 행이 있는 것 {S['nocik_sym_date']}(가드 {S['nocik_sym_date_guard']}, 이음에 넣지 않음)",
          f"   CIK 는 있으나 끝부분이 빔(마지막 가격일이 {END_EARLY_D}일 넘게 이름) {S['early_end']} · 기간이 안 겹침 {S['no_overlap']}",
          "",
          "== 이음의 증권 종류: " + " · ".join(f"{k[4:]} {v}" for k, v in sorted(S.items(), key=lambda kv: -kv[1]) if k.startswith("cat:")),
          "",
          "한계: 종목표만 봤다. 이어진 종목에 실제 일봉이 빠짐없이 있는지 · 거래량 지문 · 5년 구간에 상폐 종목이 실리는지는 가격을 받아야 안다."]
    return "\n".join(L) + "\n", passed


def main():
    polite = Polite(WORK)
    try:
        z = polite.get("/data/tickers", "tickers.csv.zip", {"years": "full"})
    except Stop as e:
        print("멈춤:", e)
        return 2
    if z is None:
        print("종목표를 받지 못함(200 아님)")
        return 2
    with open(MISSING, encoding="utf-8", newline="") as fh:
        missing = [r for r in csv.DictReader(fh) if r["sort"].startswith("영업")]
    res, detail = measure(missing, load_tickers(z))
    text, passed = report(res, f"명단 {MISSING.name} 의 영업회사 {len(missing)}곳 · Sharadar 요청 누계 {polite.used()}회(상한 {polite.cap})")
    OUT.mkdir(exist_ok=True)
    (OUT / "match.txt").write_text(text, encoding="utf-8", newline="\n")
    cols = ["cik", "symbol", "guard", "cik_hit", "ok", "permaticker", "ticker", "gap", "lastpricedate", "in_tier"]
    with open(WORK / "match_detail.csv", "w", encoding="utf-8", newline="") as fh:     # 비공개(Sharadar 열이 들어 있다)
        w = csv.DictWriter(fh, cols, lineterminator="\n")
        w.writeheader()
        w.writerows(detail)
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
