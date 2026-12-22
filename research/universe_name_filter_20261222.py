"""
universe_name_filter_20261222.py — 이슈 #16 A(이름 필터가 잘못 빼는 종목): 필터 변경안의 전후 대조 (읽기 전용 · 네트워크 0 · 코드·DB 무수정)

지금 필터(us_ohlcv_collector.load_symbols · us_rotate_collector 같은 줄): 증권명에 부분 문자열
  ("WARRANT", " UNIT", "UNITS", " RIGHT", "RIGHTS") 가 있으면 제외 → "Common Units"(MLP) · "BrightSpring"(RIGHTS) · "United"( UNIT) 가 같이 걸린다.
변경안(이슈 #16 댓글 2026-12-22 의 초안 + 사용자 결정 12-22: 우선 지분 `$` 심볼은 계속 제외):
  - WARRANT: 단어 WARRANT(S) 면 제외.
  - UNIT: 단어 UNIT(S) 면 제외. 단 지분 꼴("Common / Limited Partner(ship) / Depositary / Preferred / Preference / Class X … Units",
          "Units representing …", "Units of Beneficial Interest")은 통과. "Units … consisting / warrant / right" 는 항상 제외.
  - RIGHT: 단어 RIGHTS 면 제외. 단수 RIGHT 는 "right to receive / purchase / acquire"(ADR 설명문)면 통과, 아니면 제외.
  - 지분 꼴이어도 이름에 PREFERRED / PREFERENCE 가 있으면(우선 지분) 계속 뺀다 — `$` 심볼 14개와 나스닥 표기 4개(BPYPM·N·O·P), 합쳐 18개.
  - 댓글 초안에 없던 통과 꼴 넷을 더했다: "Depositary Shares, each representing N Units"(KOF · BSBR) · "L.P. Units"(AB) ·
    "Trust Units"(BSRT) · "Beneficial Unit Certificates"(GHI). 이슈 본문이 잘못 빠진 종목으로 든 AB · KOF · BSBR 가 초안 규칙으로는 안 살아났다.
이 파일의 excluded_new() 는 초안이다 — 수집기에 넣을 때 판정 함수 하나로 옮겨 us_ohlcv_collector · us_rotate_collector 가 같이 쓴다.

사용:  python research/universe_name_filter_20261222.py --data <us_seed.db·us_ohlcv.db 가 있는 폴더> [--csv research/universe_name_filter_revived_20261222.csv]
"""
import argparse
import csv
import re
import sqlite3
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BAD_OLD = ("WARRANT", " UNIT", "UNITS", " RIGHT", "RIGHTS")
RE_WARRANT = re.compile(r"\bWARRANTS?\b")
RE_UNIT = re.compile(r"\bUNITS?\b")
RE_UNIT_BUNDLE = re.compile(r"\bUNITS?\b.*\b(CONSISTING|WARRANTS?|RIGHTS?)\b")
RE_UNIT_EQUITY = re.compile(r"\b(COMMON|LIMITED PARTNER(SHIP)?|DEPOSITARY|CLASS [A-Z])\b[^,]*\bUNITS?\b"
                            r"|\bUNITS? REPRESENTING\b|\bUNITS? OF BENEFICIAL INTEREST\b"
                            # 아래 넷은 댓글 초안에 없던 꼴(12-22 대조에서 추가): ADR 설명문 · 'L.P. Units' · 신탁 지분 · 수익 지분 증서
                            r"|\bDEPOSITARY SHARES?\b.*\bUNITS?\b|\bL\.?P\.?\s+UNITS?\b|\bTRUST UNITS?\b|\bBENEFICIAL UNIT\b")
RE_PREF = re.compile(r"\b(PREFERRED|PREFERENCE)\b")
RE_RIGHTS = re.compile(r"\bRIGHTS\b")
RE_RIGHT = re.compile(r"\bRIGHT\b")
RE_RIGHT_ADR = re.compile(r"\bRIGHT TO (RECEIVE|PURCHASE|ACQUIRE)\b")
PRICE_MIN, AMT_MIN, WIN = 5.0, 1e6, 20   # 가드의 종가·거래대금 기준과 같은 값(이슈 본문의 대조 조건)


def excluded_old(name):
    n = (name or "").upper()
    return any(b in n for b in BAD_OLD)


def excluded_new(symbol, name):
    n = (name or "").upper()
    if RE_WARRANT.search(n):
        return True
    if RE_UNIT.search(n):
        if RE_UNIT_BUNDLE.search(n) or not RE_UNIT_EQUITY.search(n):
            return True
        if RE_PREF.search(n):   # 사용자 결정(2026-12-22): 우선 지분은 계속 제외 — `$` 심볼 14 + 나스닥 표기 4(BPYPM·N·O·P)
            return True
    if RE_RIGHTS.search(n):
        return True
    if RE_RIGHT.search(n) and not RE_RIGHT_ADR.search(n):
        return True
    return False


def kind_of(symbol, name):
    n = (name or "").upper()
    if "$" in symbol or "PREFERRED" in n or "PREFERENCE" in n:
        return "우선 지분"
    if "DEPOSITARY SHARE" in n or "ADS" in n.split() or "ADR" in n.split():
        return "ADR"
    if RE_UNIT.search(n):
        return "신탁 지분" if "TRUST" in n or "BENEFICIAL" in n else "MLP·파트너십 지분"
    return "보통주"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--csv", default="")
    a = ap.parse_args()
    seed = sqlite3.connect(f"file:{(Path(a.data) / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    px = sqlite3.connect(f"file:{(Path(a.data) / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)

    dates = [d for (d,) in seed.execute("SELECT DISTINCT date FROM listing_daily ORDER BY date")]
    last = dates[-1]
    newly, revived_any = 0, set()
    for d in dates:
        for s, n in seed.execute("SELECT symbol, name FROM listing_daily WHERE date=? AND (etf IS NULL OR etf!='Y')", (d,)):
            o, w = excluded_old(n), excluded_new(s, n)
            if w and not o:
                newly += 1
            if o and not w:
                revived_any.add(s)
    rows = seed.execute("SELECT symbol, name FROM listing_daily WHERE date=? AND (etf IS NULL OR etf!='Y')", (last,)).fetchall()
    old_ex = [(s, n) for s, n in rows if excluded_old(n)]
    new_ex = [(s, n) for s, n in rows if excluded_new(s, n)]
    revived = [(s, n) for s, n in old_ex if not excluded_new(s, n)]
    dollar_kept_out = [(s, n) for s, n in old_ex if excluded_new(s, n) and RE_PREF.search((n or "").upper())
                       and RE_UNIT_EQUITY.search((n or "").upper()) and not RE_UNIT_BUNDLE.search((n or "").upper())]
    print(f"상장 목록 {len(dates)}일({dates[0]}~{last}) · 최신일 비ETF {len(rows):,}종목")
    print(f"제외: 지금 {len(old_ex)} → 변경안 {len(new_ex)} · 되살아남 {len(revived)} · 새로 빠짐(전 날짜 합) {newly} · 전 날짜에서 한 번이라도 되살아나는 종목 {len(revived_any)}")
    print(f"계속 빼는 우선 지분: {len(dollar_kept_out)} — " + " ".join(s for s, _ in dollar_kept_out))

    out, n_guard = [], 0
    for s, n in sorted(revived):
        ysym = s.replace(".", "-").replace("$", "-P")
        cnt, d_last = px.execute("SELECT COUNT(*), MAX(date) FROM daily_ohlcv WHERE symbol=?", (ysym,)).fetchone()
        tail = px.execute("SELECT close, close*volume FROM daily_ohlcv WHERE symbol=? ORDER BY date DESC LIMIT ?", (ysym, WIN)).fetchall()
        c_avg = sum(r[0] for r in tail) / len(tail) if tail else None
        a_avg = sum(r[1] for r in tail) / len(tail) if tail else None
        guard = bool(tail) and len(tail) == WIN and c_avg >= PRICE_MIN and a_avg >= AMT_MIN
        n_guard += guard
        out.append((s, kind_of(s, n), cnt, d_last or "", round(c_avg, 2) if c_avg else "", round(a_avg / 1e6, 1) if a_avg else "", int(guard), n))
    by_kind = {}
    for r in out:
        by_kind.setdefault(r[1], [0, 0])
        by_kind[r[1]][0] += 1
        by_kind[r[1]][1] += r[6]
    print("되살아나는 종목 종류(종목 수 / 그중 마지막 20거래일 평균 종가 $5 · 거래대금 $1M 이상): "
          + " · ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(by_kind.items(), key=lambda kv: -kv[1][0])))
    print(f"가격·거래대금 기준 통과 {n_guard} · 시세 200행 이상 {sum(1 for r in out if r[2] >= 200)} · 시세 0행 {sum(1 for r in out if r[2] == 0)}"
          f" · 마지막 시세일 분포 {sorted({r[3] for r in out if r[3]})[:3]} …")
    top = sorted((r for r in out if r[6]), key=lambda r: -r[5])
    print("기준 통과 종목(거래대금 순, $M/일): " + " · ".join(f"{r[0]} {r[5]}" for r in top))
    still = [(s, n) for s, n in new_ex if RE_UNIT.search((n or "").upper()) and not RE_UNIT_BUNDLE.search((n or "").upper())
             and not re.search(r"- UNITS?$", (n or "").upper().strip())]
    print(f"계속 제외되는 UNIT 꼴 가운데 SPAC 꼴이 아닌 것 {len(still)}: " + " | ".join(f"{s}: {(n or '')[:60]}" for s, n in still[:40]))
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["symbol", "kind", "price_rows", "last_price_date", "close_avg20", "amount_avg20_musd", "passes_price_amount", "name"])
            w.writerows(out)
        print(f"→ {a.csv}")


if __name__ == "__main__":
    main()
