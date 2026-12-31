# -*- coding: utf-8 -*-
"""
us_rotate_collector.py — 시총·주식수 '순환 스냅샷' → us_ohlcv.db `valuation_rotate`
==============================================================================
왜: 시총·주식수는 **백필 불가**(yfinance는 현재값만) + 시총 팩터(한국판 big)의 재료.
전 종목 매일은 무리(티커당 1요청)라 **하루 BATCH(기본 600)종목씩 순환** — 전체
~7천 종목을 약 12일에 한 바퀴. 포인트-인-타임 시총 히스토리가 2주 해상도로 쌓인다.
(주가×주식수로 일별 시총 보간은 분석 단계에서 — 주식수는 천천히 변하므로 유효.)

저장: valuation_rotate(symbol, date, market_cap, shares) PK(symbol,date)
상태: rotate_state(k='pos') — 유니버스 내 다음 시작 위치(재실행 안전).
사용: python us_rotate_collector.py [--batch 600]   (run_us_seed.bat 가 매일 호출)
원칙: 심볼별 실패 무시(다음 바퀴 재시도)·idempotent·비치명.
"""
import argparse
import datetime as dt
import os
import sqlite3
import sys
import time

from us_calendar import STRAY_FRAC   # v16: 휴장일 잔행 판정 기준 — v18: 공용 정의
from us_calendar import session_date as et_today   # v17: 시세 DB 가 비었을 때의 대체 날짜(공용 세션 규칙)

ROTATE_MAX_STALL = 3   # v16: 배치 전부 실패가 이 횟수 연속이면 그 구간을 건너뛰고 전진(순환 전체가 멈추지 않게)
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
SEED_DB = DATA_DIR / "us_seed.db"
DB = DATA_DIR / "us_ohlcv.db"

DDL = [
    """CREATE TABLE IF NOT EXISTS valuation_rotate (
        symbol TEXT NOT NULL, date TEXT NOT NULL,
        market_cap REAL, shares REAL, PRIMARY KEY (symbol, date))""",
    "CREATE TABLE IF NOT EXISTS rotate_state (k TEXT PRIMARY KEY, v INTEGER)",
    # 섹터 캐시(2026-07-12) — 페이지 판단축용. 섹터는 거의 안 변하므로 캐시에 없는
    # 심볼만 1회 조회(첫 바퀴 ~12일에 채워짐, 이후 요청 0 수렴). 점수 미포함 관측.
    """CREATE TABLE IF NOT EXISTS sector_cache (
        symbol TEXT PRIMARY KEY, sector TEXT, industry TEXT, updated TEXT)""",
    # v58: 물었는데 업종을 못 받은 종목과 물어본 날. state = none(회사 정보는 왔는데 업종이 없음 — 우선주 · 채권 · ETN 류, SECTOR_RECHECK_DAYS 뒤 다시) ·
    #   partial(시세 응답만 오고 회사 정보가 없음, SECTOR_PARTIAL_DAYS 뒤 다시)
    "CREATE TABLE IF NOT EXISTS sector_asked (symbol TEXT PRIMARY KEY, asked TEXT, state TEXT)",
]
# v58: 업종 채우기(us_analyst_collector 가 크럼을 확보한 뒤 부른다). 시총 순환 단계에서는 2026-11-18 부터 업종 요청이 전부 거부됐다
SECTOR_FILL_CAP = 150       # 회당 종목 수 — 12-30 판에서 업종 없는 대상 458종목 = 3 ~ 4회, 점수 종목 87개는 첫 회에 다 든다
SECTOR_FILL_SEC = 300       # 시간 상한(초) — 추정치 스텝 한도 45분 안(크럼 대기 17.5분 + 수집 20분 + 5분)
SECTOR_RECHECK_DAYS = 30
SECTOR_PARTIAL_DAYS = 7
SECTOR_REFUSED_STOP = 10    # 연속 이만큼 거부되면 그만둔다


def load_symbols(seed=None):
    seed = seed or SEED_DB
    if not seed.exists():
        raise SystemExit(f"us_seed.db 없음({seed}) — 먼저 python us_seed_collector.py")
    con = sqlite3.connect(f"file:{seed}?mode=ro", uri=True)
    last = con.execute("SELECT MAX(date) FROM listing_daily").fetchone()[0]
    rows = con.execute(
        "SELECT symbol, name FROM listing_daily WHERE date=? AND (etf IS NULL OR etf!='Y')",
        (last,)).fetchall()
    con.close()
    from us_ohlcv_collector import name_excluded   # v40: 이름 필터는 시세 수집기와 같은 함수(종전엔 같은 부분 문자열 목록의 복사본)
    syms = [s for s, n in rows if not name_excluded(n)]
    return sorted({s.replace(".", "-").replace("$", "-P") for s in syms if s.isascii()})


def session_anchor(con):
    """v16: 스냅샷 날짜 = 시세 DB 의 최근 미국 거래일. CLAUDE.md '미국 거래일(ET) 앵커' — 주말·휴장일 수동 실행이
    비거래일 라벨을 찍지 않게(실측 09-27 일요일 러너 #68 이 20260926(토) 에 542행). 휴장일 잔행(1~2행)은 건너뛴다."""
    since = (dt.date.today() - dt.timedelta(days=14)).strftime("%Y%m%d")
    try:
        counts = con.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE date >= ? GROUP BY date ORDER BY date",
                             (since,)).fetchall()
    except sqlite3.OperationalError:
        counts = []
    if counts:
        top = max(n for _, n in counts)
        for d, n in reversed(counts):
            if n >= STRAY_FRAC * top:
                return d
    return et_today()


def snapshot_label(con):
    """v46(이슈 #24 C): 이번 실행의 시총에 붙일 날짜. 시세 최신일이 이번 세션과 다르면 None — 저장하지 않는다.
    시총은 '지금 가격'이라 그날 시세가 거의 안 들어온 실행(12-16 · 12-23)에서는 다음 거래일 가격에 전날 날짜가 붙었고(1거래일 룩어헤드),
    미국 장중에 돈 실행도 같다. 휴장일 실행도 None 이 된다(지수 봉으로는 '휴장'과 '그날 시세가 안 옴'을 못 가른다 — 12-16 에는 지수도 안 왔다).
    주말 세션은 직전 금요일로 본다."""
    want = dt.datetime.strptime(et_today(), "%Y%m%d").date()
    while want.weekday() >= 5:
        want -= dt.timedelta(days=1)
    label = session_anchor(con)
    return label if label == want.strftime("%Y%m%d") else None


def recently_asked(con, today):
    """v58: 업종을 다시 물을 때가 아직 안 된 종목."""
    ago = lambda n: (today - dt.timedelta(days=n)).isoformat()   # noqa: E731
    return {s for (s,) in con.execute("SELECT symbol FROM sector_asked WHERE asked >= CASE state WHEN 'none' THEN ? ELSE ? END",
                                      (ago(SECTOR_RECHECK_DAYS), ago(SECTOR_PARTIAL_DAYS)))}


def sector_queue(con, symbols, today):
    """v58: 업종을 물을 종목 — 최신 us_mus_v0 점수 종목(순위순) 먼저, 그다음 나머지 수집 대상. 업종이 이미 있거나 최근에 물어본 종목은 뺀다.
    전에 물었던 종목은 맨 뒤(오래전에 물은 것부터) — 답이 없는 종목이 앞자리를 차지해 새 종목을 가로막지 않게."""
    have = {s for (s,) in con.execute("SELECT symbol FROM sector_cache WHERE sector IS NOT NULL")} | recently_asked(con, today)
    asked = dict(con.execute("SELECT symbol, asked FROM sector_asked"))
    try:
        scored = [s for (s,) in con.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date="
                                            "(SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0') ORDER BY rank")]
    except sqlite3.OperationalError:
        scored = []
    listed = set(symbols)
    first = [s for s in scored if s in listed]
    out = [s for s in first + sorted(listed - set(first)) if s not in have]
    return [s for s in out if s not in asked] + sorted((s for s in out if s in asked), key=asked.get)


def fill_sectors(db, fetch, label, today=None, pause=0.3):
    """v58: 업종 없는 종목을 물어 sector_cache 를 채운다. db = us_ohlcv.db 경로(같은 폴더의 us_seed.db 에서 수집 대상을 읽는다),
    fetch(s) → yfinance 의 info 사전, label = 갱신일로 적을 거래일. → (채운 수, 업종 없음, 회사 정보 안 옴, 응답 없음). 이미 있는 업종은 건드리지 않는다.
    먼저 업종이 이미 있는 종목 하나(확인 종목)를 물어 회사 정보 요청이 살아 있는지 본다 — 막혀 있으면 아무것도 적지 않고 끝낸다.
    '업종 없음'(none)은 회사 정보(quoteSummary)가 온 경우만이다. 그 응답에만 있는 maxAge 로 가른다. 시세 응답만 온 종목은 partial 로 적고 더 일찍 다시 묻는다."""
    today = today or dt.date.today()
    symbols = load_symbols(db.with_name("us_seed.db"))

    def ask(s):
        try:
            info = fetch(s) or {}
        except Exception:
            info = {}
        time.sleep(pause)
        return info, (info.get("sector") or "").strip(), (info.get("industry") or "").strip()
    con = sqlite3.connect(db)
    try:
        for d in DDL:
            con.execute(d)
        todo = sector_queue(con, symbols, today)
        if not todo:
            return 0, 0, 0, 0
        probe = next((s for (s,) in con.execute("SELECT c.symbol FROM sector_cache c JOIN score_daily d ON d.symbol=c.symbol AND d.model='us_mus_v0' "
                                                "AND d.date=(SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0') WHERE c.sector IS NOT NULL ORDER BY d.rank LIMIT 1")), None)
        if probe and not ask(probe)[1]:
            print(f"::warning::업종 채우기 — 확인 종목 {probe} 의 회사 정보가 오지 않아 건너뜀(업종 없는 {len(todo)}종목, 다음 실행이 다시 묻는다)")
            return 0, 0, 0, 0
        got, asked, silent, refused, t0 = [], [], [], 0, time.monotonic()   # silent = 아무 답도 없던 종목(뒤에서 다른 응답이 오면 그 종목만의 문제로 보고 partial 로 적는다)
        for s in todo[:SECTOR_FILL_CAP]:
            if time.monotonic() - t0 > SECTOR_FILL_SEC:
                break
            info, sec, ind = ask(s)
            answered = bool(sec or "maxAge" in info or info.get("quoteType"))
            if not answered:
                refused += 1
                silent.append((s, today.isoformat(), "partial"))
                if len(silent) < SECTOR_REFUSED_STOP:
                    continue
                if not (probe and ask(probe)[1]):
                    break                       # 중간에 막혔다 — 답이 없던 종목은 적지 않는다
            asked += silent
            silent = []
            if sec:
                got.append((s, sec, ind, label))
            elif answered:
                asked.append((s, today.isoformat(), "none" if "maxAge" in info else "partial"))
        con.executemany("INSERT OR IGNORE INTO sector_cache VALUES (?,?,?,?)", got)
        con.executemany("INSERT OR REPLACE INTO sector_asked VALUES (?,?,?)", asked)
        con.commit()
        n = con.execute("SELECT COUNT(*) FROM sector_cache").fetchone()[0]
    finally:
        con.close()
    none, part = sum(r[2] == "none" for r in asked), sum(r[2] == "partial" for r in asked)
    print(f"[업종 채우기] 업종 없는 {len(todo)}종목 중 채움 {len(got)} · 업종 없음 {none}({SECTOR_RECHECK_DAYS}일 뒤 다시) · 회사 정보 안 옴 {part}({SECTOR_PARTIAL_DAYS}일 뒤 다시) · "
          f"응답 없음 {refused} · 업종 캐시 {n:,}" + (f" (예: {', '.join(f'{s}={i}' for s, _, i, _ in got[:5])})" if got else ""))
    return len(got), none, part, refused


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=600)
    args = ap.parse_args()
    try:
        import yfinance as yf
    except ImportError:
        print("⚠️ yfinance 없음 — 생략(비치명). pip install yfinance")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    for d in DDL:
        con.execute(d)
    symbols = load_symbols()
    pos_row = con.execute("SELECT v FROM rotate_state WHERE k='pos'").fetchone()
    pos = pos_row[0] % len(symbols) if pos_row else 0
    batch = [symbols[(pos + i) % len(symbols)] for i in range(min(args.batch, len(symbols)))]
    today = snapshot_label(con)   # v46: 세션과 시세 최신일이 같을 때만
    if today is None:
        print(f"⏭  시총 순환 생략: 세션 {et_today()} 인데 시세 최신일은 {session_anchor(con)} — 휴장일이거나, 그날 시세가 덜 들어왔거나, 그 세션이 아직 안 끝난 시각(미국 낮)의 실행. "
              f"날짜가 어긋난 시총을 남기지 않는다(위치 {pos} 유지, 다음 실행이 같은 구간을 받는다)")
        con.commit()
        con.close()
        return
    # v16: 최근 거래일 앵커. 라벨 2026-08-27~09-26 행은 러너 UTC 날짜라 +1일 라벨, 09-26(토) 1,066행 잔존
    print(f"[순환] 위치 {pos}/{len(symbols)} 부터 {len(batch)}종목 "
          f"(전체 한 바퀴 ≈ {len(symbols)//args.batch + 1}일)")

    have_sector = {s for (s,) in con.execute(
        "SELECT symbol FROM sector_cache WHERE sector IS NOT NULL")}
    have_sector |= recently_asked(con, dt.date.today())   # v58: 얼마 전에 물어본 종목은 묻지 않는다
    ok = fail = n_sec = 0
    n_ask = n_ans = 0   # v57: 업종을 물은 종목 수 · 야후가 답한 수(quoteType 이 있으면 답한 것 — 우선주·펀드처럼 업종이 원래 없는 종목과 거부를 가른다)
    rows, sec_rows = [], []
    for s in batch:
        try:
            t = yf.Ticker(s)
            fi = t.fast_info
            mc = getattr(fi, "market_cap", None)
            sh = getattr(fi, "shares", None)
            if mc or sh:
                rows.append((s, today,
                             float(mc) if mc else None,
                             float(sh) if sh else None))
                ok += 1
            else:
                fail += 1
            # 섹터: 캐시에 없는 심볼만 1회 조회 (실패는 다음 바퀴 재시도)
            if s not in have_sector:
                n_ask += 1
                try:
                    info = t.info
                    n_ans += bool(info.get("quoteType"))
                    sec = (info.get("sector") or "").strip()
                    ind = (info.get("industry") or "").strip()
                    if sec:
                        sec_rows.append((s, sec, ind, today))
                        n_sec += 1
                except Exception:
                    pass
        except Exception:
            fail += 1
        if (ok + fail) % 100 == 0:
            print(f"  … {ok+fail}/{len(batch)} (성공 {ok} · 섹터 +{n_sec})")
            time.sleep(1.0)
    if rows:
        con.executemany(
            "INSERT OR IGNORE INTO valuation_rotate VALUES (?,?,?,?)", rows)
    if sec_rows:
        con.executemany(
            "INSERT OR REPLACE INTO sector_cache VALUES (?,?,?,?)", sec_rows)
    stall_row = con.execute("SELECT v FROM rotate_state WHERE k='stall'").fetchone()
    stall = stall_row[0] if stall_row else 0
    if batch and ok == 0 and stall + 1 < ROTATE_MAX_STALL:
        # v15: 전부 실패(레이트리밋 등)면 위치를 옮기지 않는다 — 스냅샷은 소급 불가라 그 구간이 한 바퀴 빈다
        con.execute("INSERT OR REPLACE INTO rotate_state VALUES ('stall', ?)", (stall + 1,))
        print(f"⚠️ 배치 {len(batch)}종목 전부 실패 — 순환 위치 {pos} 유지(연속 {stall + 1}/{ROTATE_MAX_STALL}, 다음 실행 재시도)")
    else:
        if batch and ok == 0:   # v16: 연속 상한 도달 — 이 구간만 비우고 나머지 순환은 계속
            print(f"⚠️ {ROTATE_MAX_STALL}회 연속 전부 실패 — 이 구간을 건너뛰고 전진(순환 전체 정지 방지)")
        con.execute("INSERT OR REPLACE INTO rotate_state VALUES ('pos', ?)",
                    ((pos + len(batch)) % len(symbols),))
        con.execute("INSERT OR REPLACE INTO rotate_state VALUES ('stall', 0)")
        if 0 < ok < fail:
            print(f"⚠️ 실패 {fail} > 성공 {ok} — 이 구간 시총 결손 큼(다음 바퀴 재시도)")
    con.commit()
    n, nd = con.execute(
        "SELECT COUNT(*), COUNT(DISTINCT symbol) FROM valuation_rotate").fetchone()
    nsec, sec_last = con.execute("SELECT COUNT(*), MAX(updated) FROM sector_cache").fetchone()
    if n_ask and not n_ans:   # 전부 거부 — 종전엔 '섹터 캐시 …(+0)' 로만 남아 새로 받을 업종이 없는 날과 같아 보였다(실측 2026-11-18 ~ 12-30)
        print(f"::warning::업종 조회 {n_ask}종목 전부 거부(야후 크럼 의심) — 업종 캐시는 {sec_last or '-'} 뒤로 그대로. 업종이 빈 종목은 us_mus_v1_ind 후보에서 빠진다")
    con.close()
    print(f"완료: 성공 {ok} · 실패 {fail}(다음 바퀴 재시도). "
          f"누적 {n:,}행/{nd:,}심볼 · 섹터 캐시 {nsec:,}(+{n_sec}) · 업종 조회 {n_ask}종목 중 응답 {n_ans}.")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        print(e)
    except Exception as e:
        print(f"❌ 실패(비치명): {e}")
        sys.exit(0)
