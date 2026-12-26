# -*- coding: utf-8 -*-
"""
us_seed_collector.py — 미국판 '씨앗' 수집기 (백필 불가 데이터만, 2026-07-11)
==============================================================================
us-screener repo 의 첫 번째 수집기. "지금 안 찍으면 영영 없는" 데이터만 매일 적재한다.
   시세(OHLCV)·과거 팩터는 yfinance 백필 가능이라 여기서 안 모음 — 본구축(9월) 때 일괄.

지금부터 쌓는 것 (전부 백필 불가):
  1. listing_daily  — 미국 전체 상장 목록(NASDAQ+NYSE/AMEX, ~9천) 일일 스냅샷.
     소스: NASDAQ Trader 공식 심볼 디렉터리(안정적 공개 텍스트, 인증 불필요).
  2. listing_events — 목록 diff: NEW(신규상장)·DISAPPEARED(상폐/이전) — 생존편향 전진 차단.
  3. index_membership — S&P500·NASDAQ100 구성종목 일일 기록(위키피디아) + 편출입 diff.
     lxml 미설치 등으로 실패하면 그 부분만 건너뜀(비치명 단위 분리).

저장: ../us-screener-data/us_seed.db (repo 밖 격리 — 한국판 dh-q7m3k-data 패턴).
원칙: 증분·idempotent(PK date+symbol)·비치명(실패해도 한국판 파이프라인 안 막음)·조회 전용.
사용:
    python us_seed_collector.py            # 오늘(ET 기준) 스냅샷 적재
실행: run_us_seed.bat (매일 아무 때나 1회 — 목록/멤버십 스냅샷이라 시점 민감도 낮음.
정식 시세 수집은 본구축 때 아침 07:30 스케줄로).
    python us_seed_collector.py --self-test   # 오프라인 검증(네트워크 0)

[v49 2026-12-26 반쪽 목록 차단 + 삼킨 실패를 알림으로 — patch_note/v49, 이슈 #22]
  ① 상장 목록 파일마다 끝줄(File Creation Time)이 있는지 본다 — 없으면 내려받다 잘린 파일이다. 종전 검증은 '1,000행 이상'뿐이라 절반만 와도 통과했다.
  ② 직전 스냅샷에 있던 종목이 한 파일에서 LISTING_GONE_MAX 넘게 한꺼번에 빠지면 저장하지 않는다(listing_events 는 추가 전용이라 가짜 DISAPPEARED 를 되돌릴 수 없다).
     진짜 대량 폐지로 확인되면 워크플로 입력 accept_listing_drop 에 로그에 찍힌 날짜를 넣어 한 번 통과시킨다. 막힌 동안에도 시세 수집은 직전 목록으로 계속된다.
     지수 구성도 직전 구성원의 MEMBER_GONE_MAX 넘게 한꺼번에 빠지면 저장하지 않는다(위키 표가 잘리거나 다른 표가 잡힌 경우).
  ③ 목록·지수 구성을 못 받거나 통째로 실패하면 `::error::` 한 줄 + SOFT_FAIL_SEED(텔레그램 실패 알림). 종료 코드는 종전대로 0(비치명).
"""
import datetime as dt
import io
import os
import sqlite3
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DB = Path(os.environ.get("US_SEED_DB", "").strip()
          or (HERE / ".." / "us-screener-data" / "us_seed.db"))

MIN_ROWS_PER_FILE = 1000   # v08: nasdaqlisted ~5천·otherlisted ~7천 — 이보다 작으면 절단/빈 본문
# v49: 직전 스냅샷에 있던 종목이 한 파일에서 이 비율 넘게 빠지면 이상으로 본다.
#   근거(정본 12-26 판, 스냅샷 117일 × 파일 2개): 하루 이탈률 최대 0.34%(20261214 NASDAQ 19/5,596). 실행이 한 주(5세션) 멈췄다 이어져도 최대치의 5배 = 1.7%.
LISTING_GONE_MAX = 0.02
FOOTER = "File Creation Time"
# v49: 지수 구성에서 직전 구성원이 이 비율 넘게 빠지면 이상으로 본다. 실측 하루 최대 5/101 = 5%(NDX100 20261221 연례 재구성), SP500 3/503.
MEMBER_GONE_MAX = 0.10
NASDAQ_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
WIKI = {"SP500": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
        # v15: 구성종목 표가 별도 문서로 이동(실측 09-27: Nasdaq-100 문서에는 표 18개 중 종목표 없음 → 40일+ 0행)
        "NDX100": "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies"}

DDL = [
    """CREATE TABLE IF NOT EXISTS listing_daily (
        date TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT, exchange TEXT,
        etf TEXT, financial_status TEXT, PRIMARY KEY (date, symbol))""",
    """CREATE TABLE IF NOT EXISTS listing_events (
        date TEXT NOT NULL, symbol TEXT NOT NULL, event TEXT NOT NULL,
        exchange TEXT, PRIMARY KEY (date, symbol, event))""",
    """CREATE TABLE IF NOT EXISTS index_membership (
        date TEXT NOT NULL, idx TEXT NOT NULL, symbol TEXT NOT NULL,
        PRIMARY KEY (date, idx, symbol))""",
    """CREATE TABLE IF NOT EXISTS membership_events (
        date TEXT NOT NULL, idx TEXT NOT NULL, symbol TEXT NOT NULL,
        event TEXT NOT NULL, PRIMARY KEY (date, idx, symbol, event))""",
]


def et_today():
    """미국 동부 기준 세션 날짜(YYYYMMDD). 규칙은 us_calendar 한 곳(v17 — v11 의 ET 06시 롤오버)."""
    from us_calendar import session_date
    return session_date()


def parse_symdir(text, is_nasdaq):
    """NASDAQ Trader 심볼 디렉터리 파싱 → [(symbol,name,exchange,etf,finstat)].
    포맷: 파이프 구분, 첫 줄 헤더, 마지막 'File Creation Time' 푸터. Test Issue=Y 제외."""
    rows = []
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return rows
    header = lines[0].split("|")
    idx = {h: i for i, h in enumerate(header)}
    sym_col = "Symbol" if is_nasdaq else "ACT Symbol"
    for line in lines[1:]:
        if line.startswith(FOOTER):
            break
        f = line.split("|")
        if len(f) < len(header):
            continue
        if f[idx.get("Test Issue", 3)].strip() == "Y":
            continue
        symbol = f[idx[sym_col]].strip()
        if not symbol:
            continue
        name = f[idx["Security Name"]].strip()
        etf = f[idx["ETF"]].strip() if "ETF" in idx else ""
        finstat = f[idx["Financial Status"]].strip() if "Financial Status" in idx else ""
        exch = "NASDAQ" if is_nasdaq else \
            {"N": "NYSE", "A": "AMEX", "P": "ARCA", "Z": "BATS", "V": "IEX"}.get(
                f[idx["Exchange"]].strip() if "Exchange" in idx else "", "OTHER")
        rows.append((symbol, name, exch, etf, finstat))
    return rows


def file_group(exchange):
    """거래소 → 어느 파일에서 온 종목인가(nasdaqlisted / otherlisted)."""
    return "nasdaqlisted" if exchange == "NASDAQ" else "otherlisted"


def gone_check(prev, now, accept=False):
    """v49: 직전 스냅샷 {종목: 거래소} 와 오늘 종목 집합을 견줘, 한 파일에서 LISTING_GONE_MAX 넘게 빠졌으면 그 설명 목록(비면 통과).
    거래소를 옮긴 종목은 다른 파일에 있으므로 빠진 것으로 세지 않는다. accept=True 면 사람이 확인한 것으로 보고 통과."""
    total, gone = {}, {}
    for s, e in prev.items():
        g = file_group(e)
        total[g] = total.get(g, 0) + 1
        gone[g] = gone.get(g, 0) + (s not in now)
    bad = [f"{g} {gone[g]:,}/{total[g]:,}종목({gone[g] / total[g]:.1%})" for g in sorted(total) if gone[g] / total[g] > LISTING_GONE_MAX]
    if bad and accept:
        print(f"::warning::상장목록 급감을 확인된 것으로 받아들임(accept_listing_drop): {' · '.join(bad)}")
        return []
    return bad


def accepted(prev_date, today):
    """v49: 사람이 급감을 확인했나 — ACCEPT_LISTING_DROP 의 날짜가 마지막으로 저장된 스냅샷 뒤이고 오늘 세션 이하면 참.
    막힌 날 로그에 찍힌 날짜를 다음 날 넣어도 통하고, 스냅샷이 저장되면 그 날짜는 더 이상 통하지 않는다(한 번용)."""
    v = os.environ.get("ACCEPT_LISTING_DROP", "").strip()
    return len(v) == 8 and v.isdigit() and (prev_date or "") < v <= today


def _soft_fail(tag):
    """v21 과 같은 패턴: 비치명으로 삼킨 실패를 워크플로 실패 알림에 알린다(GITHUB_ENV 에 SOFT_FAIL_<tag>=1). 로컬 실행에선 아무것도 안 함."""
    p = os.environ.get("GITHUB_ENV")
    if p:
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"SOFT_FAIL_{tag}=1\n")


def report_fail(msg):
    """v49: 삼킨 실패 한 건 — `::error::` 한 줄 + SOFT_FAIL_SEED. 종료 코드는 건드리지 않는다(비치명)."""
    print(f"::error::❌ {msg}")
    _soft_fail("SEED")


def fetch_listings():
    import requests
    out = []
    for url, is_nq in ((NASDAQ_URL, True), (OTHER_URL, False)):
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        part = parse_symdir(r.text, is_nq)
        lines = [l for l in r.text.splitlines() if l.strip()]
        if not lines or not lines[-1].startswith(FOOTER):   # v49: 정상 파일은 항상 이 줄로 끝난다
            raise RuntimeError(f"상장목록 파일 잘림: {url.rsplit('/',1)[-1]} 끝줄({FOOTER})이 없음({len(part)}행) — 오늘 스냅샷 생략")
        # v08 리뷰 L3: 한 파일이 빈 본문/절단이면 그날 스냅샷이 반쪽이 되고 수천 건 가짜
        #   DISAPPEARED/NEW 이벤트가 영구 기록된다(IGNORE 라 정정 불가) → 파일당 최소 행수 검증
        if len(part) < MIN_ROWS_PER_FILE:
            raise RuntimeError(f"상장목록 파일 이상: {url.rsplit('/',1)[-1]} {len(part)}행 < {MIN_ROWS_PER_FILE} — 오늘 스냅샷 생략")
        out += part
    # 심볼 중복(복수 거래소) 제거 — 첫 항목 유지
    seen, uniq = set(), []
    for row in out:
        if row[0] not in seen:
            seen.add(row[0])
            uniq.append(row)
    return uniq


def fetch_membership():
    """위키피디아에서 S&P500·NDX100 구성종목. 실패 시 빈 dict(비치명)."""
    import requests
    import pandas as pd
    res = {}
    for idx_name, url in WIKI.items():
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            tables = pd.read_html(io.StringIO(r.text))
            syms = None
            for t in tables:
                cols = [str(c).lower() for c in t.columns]
                for cand in ("symbol", "ticker"):
                    if any(cand in c for c in cols):
                        col = t.columns[[cand in c for c in cols].index(True)]
                        s = t[col].astype(str).str.strip()
                        if 80 < len(s) < 600:      # 구성종목 표 크기 검증
                            syms = sorted(set(s))
                            break
                if syms:
                    break
            if syms:
                res[idx_name] = syms
            else:   # v08 리뷰 M9: NDX100 이 40일째 0행인데 경고가 없었음(표 구조 변경 추정) · v49: 실패 알림
                report_fail(f"{idx_name} 멤버십: 구성종목 표를 못 찾음(표 {len(tables)}개 중 80~600행 symbol/ticker 열 없음) — 건너뜀")
        except Exception as e:
            report_fail(f"{idx_name} 멤버십 수집 실패 건너뜀: {e}")
    return res


def main():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    for d in DDL:
        con.execute(d)
    today = et_today()

    # 1) 상장 목록 스냅샷 + diff 이벤트
    rows = None
    if con.execute("SELECT 1 FROM listing_daily WHERE date=? LIMIT 1", (today,)).fetchone():
        print(f"listing {today} 이미 적재 — 건너뜀(idempotent).")
    else:
        try:
            rows = fetch_listings()
        except Exception as e:   # v08: 상장목록 실패는 오늘 스냅샷만 생략(멤버십 수집은 계속)
            report_fail(f"상장목록 수집 실패 — 오늘 스냅샷·이벤트 생략(다음 실행 재시도): {e}")
            rows = None
    if rows is not None and not con.execute("SELECT 1 FROM listing_daily WHERE date=? LIMIT 1", (today,)).fetchone():
        prev_date = con.execute(
            "SELECT MAX(date) FROM listing_daily WHERE date<?", (today,)).fetchone()[0]
        prev = {s: e for s, e in con.execute("SELECT symbol, exchange FROM listing_daily WHERE date=?", (prev_date,))} if prev_date else {}
        now = {r[0]: r[2] for r in rows}
        bad = gone_check(prev, now, accept=accepted(prev_date, today))
        if bad:   # v49: 아무것도 쓰기 전에 멈춘다 — 다음 실행은 같은 직전 스냅샷과 다시 견준다
            report_fail(f"상장목록 급감 — {prev_date} 대비 {' · '.join(bad)} 이 빠짐(기준 {LISTING_GONE_MAX:.0%}). 스냅샷·이벤트 저장 안 함(시세 수집은 {prev_date} 목록으로 계속). "
                        f"파일 이상이면 다음 실행이 다시 받고, 진짜면 수동 실행의 accept_listing_drop 에 {today}")
            rows = None
    if rows is not None and not con.execute("SELECT 1 FROM listing_daily WHERE date=? LIMIT 1", (today,)).fetchone():
        con.executemany(
            "INSERT OR IGNORE INTO listing_daily VALUES (?,?,?,?,?,?)",
            [(today, *r) for r in rows])
        n_ev = 0
        if prev_date:
            ev = [(today, s, "DISAPPEARED", prev[s]) for s in prev.keys() - now.keys()]
            ev += [(today, s, "NEW", now[s]) for s in now.keys() - prev.keys()]
            cur = con.executemany(
                "INSERT OR IGNORE INTO listing_events VALUES (?,?,?,?)", ev)
            n_ev = cur.rowcount
        con.commit()
        print(f"  ✓ listing {today}: {len(rows)}종목 스냅샷, 이벤트 {n_ev}건")

    # 2) 지수 멤버십 + diff (실패해도 listing은 이미 저장됨)
    mem = fetch_membership()
    for idx_name, syms in mem.items():
        if con.execute("SELECT 1 FROM index_membership WHERE date=? AND idx=? LIMIT 1",
                       (today, idx_name)).fetchone():
            print(f"  {idx_name} {today} 이미 적재 — 건너뜀.")
            continue
        prev_date = con.execute(
            "SELECT MAX(date) FROM index_membership WHERE idx=? AND date<?",
            (idx_name, today)).fetchone()[0]
        if prev_date:   # v49: 구성표가 잘렸으면 가짜 REMOVED 가 굳는다(membership_events 도 추가 전용)
            before = {s for (s,) in con.execute("SELECT symbol FROM index_membership WHERE date=? AND idx=?", (prev_date, idx_name))}
            out = len(before - set(syms))
            if out > MEMBER_GONE_MAX * len(before) and not accepted(prev_date, today):
                report_fail(f"{idx_name} 구성 급감 — {prev_date} 대비 {out}/{len(before)}종목이 빠짐(기준 {MEMBER_GONE_MAX:.0%}). 저장 안 함. 진짜면 수동 실행의 accept_listing_drop 에 {today}")
                continue
        con.executemany("INSERT OR IGNORE INTO index_membership VALUES (?,?,?)",
                        [(today, idx_name, s) for s in syms])
        n_ev = 0
        if prev_date:
            prev = {s for (s,) in con.execute(
                "SELECT symbol FROM index_membership WHERE date=? AND idx=?",
                (prev_date, idx_name))}
            now = set(syms)
            ev = [(today, idx_name, s, "REMOVED") for s in prev - now]
            ev += [(today, idx_name, s, "ADDED") for s in now - prev]
            cur = con.executemany(
                "INSERT OR IGNORE INTO membership_events VALUES (?,?,?,?)", ev)
            n_ev = cur.rowcount
        con.commit()
        print(f"  ✓ {idx_name} {today}: {len(syms)}종목, 편출입 {n_ev}건")

    n = con.execute("SELECT COUNT(DISTINCT date) FROM listing_daily").fetchone()[0]
    con.close()
    print(f"완료: us_seed.db 누적 {n}일. (9월 us-screener 독립 시 이사)")


def self_test():
    """오프라인 검증 — 네트워크 0(requests.get 을 가짜로 바꿔 main() 을 끝까지 돌린다)."""
    import contextlib
    import tempfile
    import types
    from unittest import mock
    me, ok = sys.modules[__name__], True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= bool(cond)

    print("== self-test (오프라인) ==")
    nq_h = "Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares"
    ot_h = "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol"

    def listing(n_nq=2000, n_ot=3000, extra=(), foot=(True, True)):
        nq = [nq_h] + [f"Q{i:04d}|Co {i} - Common Stock|Q|N|N|100|N|N" for i in range(n_nq)] + [f"{s}|X - Common Stock|Q|N|N|100|N|N" for s in extra]
        ot = [ot_h] + [f"N{i:04d}|Co {i} Common Stock|N|N{i:04d}|N|100|N|N{i:04d}" for i in range(n_ot)]
        return ["\r\n".join(x + ([f"{FOOTER}: 1226202621:30|||||||"] if f else [])) + "\r\n" for x, f in zip((nq, ot), foot)]

    wiki = "<table><tr><th>Symbol</th></tr>" + "".join(f"<tr><td>W{i:03d}</td></tr>" for i in range(100)) + "</table>"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db, envf = Path(tmp) / "us_seed.db", Path(tmp) / "github_env"

        def run(day, files, wiki_text=wiki, accept="", boom=False):
            """main() 한 번 → (이번에 쓴 GITHUB_ENV, ::error:: 줄 수, 로그)."""
            envf.write_text("", encoding="utf-8")

            def get(url, **kw):
                if boom:
                    raise OSError("연결 실패")
                text = files[0] if url == NASDAQ_URL else files[1] if url == OTHER_URL else wiki_text
                return types.SimpleNamespace(text=text, raise_for_status=lambda: None)
            buf = io.StringIO()
            with mock.patch("requests.get", get), mock.patch.object(me, "DB", db), \
                    mock.patch.dict(os.environ, {"US_SESSION_DATE": day, "GITHUB_ENV": str(envf), "ACCEPT_LISTING_DROP": accept}), contextlib.redirect_stdout(buf):
                main()
            return envf.read_text(encoding="utf-8"), buf.getvalue().count("::error::"), buf.getvalue()

        def rows(sql):
            with contextlib.closing(sqlite3.connect(db)) as c:
                return c.execute(sql).fetchall()

        flag = "SOFT_FAIL_SEED=1\n"
        check("첫 스냅샷: 비교 대상이 없으면 그대로 저장 · 실패 표시 없음", run("20261221", listing())[:2] == ("", 0)
              and rows("SELECT COUNT(*) FROM listing_daily") == [(5000,)] and rows("SELECT COUNT(*) FROM listing_events") == [(0,)])
        check("평소 변동(NASDAQ −40 = 2.0% 경계 · 신규 1): 저장 · 이벤트 41건", run("20261222", listing(n_nq=1960, extra=["NEWCO"]))[:2] == ("", 0)
              and rows("SELECT event, COUNT(*) FROM listing_events GROUP BY event ORDER BY 1") == [("DISAPPEARED", 40), ("NEW", 1)])
        before = rows("SELECT date, COUNT(*) FROM listing_daily GROUP BY date"), rows("SELECT * FROM listing_events ORDER BY 1,2,3")

        def unchanged():
            return (rows("SELECT date, COUNT(*) FROM listing_daily GROUP BY date"), rows("SELECT * FROM listing_events ORDER BY 1,2,3")) == before
        r = run("20261223", listing(n_nq=1960, n_ot=1500, extra=["NEWCO"]))
        check("한 파일이 절반만 옴(끝줄은 있음 · 최소 행수 통과): 스냅샷·이벤트 0행 · 실패 표시", r[:2] == (flag, 1) and unchanged() and "1,500/3,000종목(50.0%)" in r[2])
        check("그 실행에서도 지수 구성은 저장된다", rows("SELECT COUNT(*) FROM index_membership WHERE date='20261223'") == [(200,)])
        r = run("20261223", listing(n_nq=1919, extra=["NEWCO"]))
        check("기준 바로 위(NASDAQ −41/1,961 = 2.09%)는 막는다", r[:2] == (flag, 1) and unchanged())
        r = run("20261223", listing(n_nq=1960, extra=["NEWCO"], foot=(True, False)))
        check("끝줄 없는 파일(잘림): 행수가 같아도 저장 안 함 · 실패 표시", r[:2] == (flag, 1) and unchanged() and "끝줄" in r[2])
        r = run("20261224", listing(n_nq=1960, extra=["NEWCO"]))
        check("다음 실행에 정상 파일이 오면 막히기 전 스냅샷과 견줘 가짜 이벤트 0건", r[:2] == ("", 0) and rows("SELECT * FROM listing_events ORDER BY 1,2,3") == before[1]
              and rows("SELECT COUNT(*) FROM listing_daily WHERE date='20261224'") == [(4961,)])
        for bad_date in ("20261224", "20261226", "yes"):   # 이미 저장된 세션 · 오지 않은 날 · 날짜가 아닌 값
            check(f"accept_listing_drop={bad_date} 는 통과시키지 않는다", run("20261225", listing(n_ot=1500, extra=["NEWCO"]), accept=bad_date)[0] == flag)
        r = run("20261228", listing(n_nq=1960, n_ot=1500, extra=["NEWCO"]), accept="20261225")
        check("막힌 날(12-25) 로그의 날짜를 다음 세션에 넣어도 저장한다(경고 줄은 남는다)", r[:2] == ("", 0) and "::warning::" in r[2]
              and rows("SELECT COUNT(*) FROM listing_events WHERE date='20261228' AND event='DISAPPEARED'") == [(1500,)])
        short = "<table><tr><th>Symbol</th></tr>" + "".join(f"<tr><td>W{i:03d}</td></tr>" for i in range(89)) + "</table>"
        r = run("20261229", listing(n_nq=1960, n_ot=1500, extra=["NEWCO"]), wiki_text=short)
        check("지수 구성이 11% 빠짐(100 → 89): 저장 안 함 · 실패 표시 · 가짜 REMOVED 0건", r[:2] == (flag * 2, 2) and rows("SELECT COUNT(*) FROM membership_events") == [(0,)]
              and rows("SELECT COUNT(*) FROM index_membership WHERE date='20261229'") == [(0,)])
        r = run("20261229", listing(), wiki_text=short.replace("</table>", "<tr><td>W089</td></tr></table>"))
        check("지수 구성이 10% 빠짐(경계)은 저장한다", r[:2] == ("", 0) and rows("SELECT event, COUNT(*) FROM membership_events GROUP BY event") == [("REMOVED", 20)])
        check("거래소를 옮긴 종목은 사라진 것으로 세지 않는다", gone_check({f"S{i}": "NYSE" for i in range(100)}, {f"S{i}": "NASDAQ" for i in range(100)}) == [])
        r = run("20261230", listing(), boom=True)
        check("네트워크 실패: 목록·지수 2개 각각 ::error:: · 실패 표시", r[0] == flag * 3 and r[1] == 3 and "상장목록 수집 실패" in r[2])
        r = run("20261230", listing(n_nq=1960, n_ot=1500, extra=["NEWCO"]), wiki_text="<table><tr><th>Name</th></tr><tr><td>x</td></tr></table>")
        check("지수 구성 표를 못 찾음(NDX100 40일 0행 사고 모양): 실패 표시", r[0] == flag * 2 and r[1] == 2 and "NDX100 멤버십: 구성종목 표를 못 찾음" in r[2])
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    try:
        main()
    except Exception as e:
        report_fail(f"상장목록·지수 구성 수집 실패(비치명 — 파이프라인 계속): {e}")   # v49
        sys.exit(0)
