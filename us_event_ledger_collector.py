# -*- coding: utf-8 -*-
"""
us_event_ledger_collector.py — 일별 공시 사건 원장(us_events.db) 수집기 — 관측 전용. collect-data.yml 의 'SEC event ledger' 스텝이 부른다(v55)
==============================================================================
정의: research/SPEC_daily_event_ledger_20261227.md · 변경안: research/DESIGN_form4_8k_daily_collector_20261227.md

하는 일(관측 전용 — 점수·순위에 닿지 않는다):
  1) submissions.zip(전 회사 제출 이력 묶음)을 받아 상장 회사의 대상 양식 목록을 '처음 본 시각'과 함께 덧붙인다.
  2) 새로 본 Form 4 · 5 의 원문(XML)을 대기열에서 꺼내 받는다 — 점수 유니버스 종목 먼저, 초당 5회, 예산 600초.
  3) 유니버스 회사의 424B5 앞 128KB 를 받아 종류를 적고(us_offer_docs, v59), 지뢰 배지를 us_mines.json 에 남긴다(us_mine_badges, v59).
  4) 주간 earnings_events 와 8-K 목록을 대조한다.
  하지 않는 것: 분기 묶음(insider_tx)과의 분기 대조(SPEC §5-1) — 2026q4 파일이 나올 때 research/ 스크립트로 한다. insider_tx 의 주식수 · 단가는 소수 둘째 자리까지라 반올림해 견줘야 한다.
SPEC 보다 엄하게 한 것(2026-12-27 독립 검토에서 재현된 구멍): settle() 의 확정일 규칙 둘 · 원문을 못 받은 것(404 등)도 실패 알림에 넣음 · 형식이 틀린 목록 행은 그 행만 빼고 알림.

지키는 것:
  - 기존 DB(us_fundamentals.db · us_ohlcv.db)는 mode=ro 로만 연다. 쓰는 DB 는 us_events.db 하나다(us_mines.json 은 거기서 다시 만들 수 있는 사본이다).
  - 목록 · 실행 기록 · 대기열은 한 트랜잭션이다. 원문 단계에서 죽어도 처음 본 시각과 확정일이 남는다.
  - 덧붙이기 전용 표 9개는 DB 잠금 27개로 지키고, 매 실행 시작 때 표 정의 · 잠금 · 지난 실행의 행수를 검사한다(audit).
  - 중복은 DB 잠금이 무시하고 형식 위반은 오류로 드러난다 — 그래서 평범한 INSERT 만 쓴다.
  - 비치명: 실패해도 종료 코드 0. `::error::` 한 줄 + SOFT_FAIL_LEDGER 로 알린다.

사용:
    python us_event_ledger_collector.py                # 목록 → 원문 → 대조
    python us_event_ledger_collector.py --check-index  # + SEC 일별 색인 1개와 건수 대조(도입 초기용, 요청 +1)
    python us_event_ledger_collector.py --verify       # 원장 무결성 검사만(읽기 전용, 네트워크 0). 문제면 종료 코드 1
    python us_event_ledger_collector.py --self-test    # 오프라인 검증(네트워크 0)
환경: US_DATA_DIR · SEC_USER_AGENT(필수 — 코드에 연락처 기본값을 두지 않는다) · US_SESSION_DATE · RUNNER_TEMP · GITHUB_ENV
"""
import argparse
import collections
import datetime as dt
import email.utils
import hashlib
import json
import math
import os
import re
import sqlite3
import statistics
import sys
import tempfile
import time
import traceback
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import urllib3

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
SEC_BASE = "https://www.sec.gov"
ZIP_PATH = "/Archives/edgar/daily-index/bulkdata/submissions.zip"
NY, UTC, DAY = ZoneInfo("America/New_York"), dt.timezone.utc, dt.timedelta(days=1)

PARSER_VER = "1"
UNIVERSE_MODEL = "us_mus_v0"      # 점수 유니버스 = 이 모델의 최신일 종목(원문을 먼저 받는 순서에만 쓴다)
WINDOW_DAYS = 10                  # 직전 확정일 이 날수 전부터의 접수분만 원장에 넣는다(SPEC §2-2)
FUTURE_DAYS = 10                  # 접수일이 실행일보다 이만큼 넘게 뒤면 SEC 쪽 오류로 보고 넣지 않는다(최신 접수일이 미래로 튀면 멈춤 알림이 영영 안 울린다)
CLOSE_H = 22                      # EDGAR 접수 마감(동부 22시)
READ_MIN = 0.9                    # 검사 2: 알던 회사 중 이번 묶음에서 읽힌 비율
DROP_FRAC, DROP_WINDOW = 1 / 3, 20      # 검사 4: 직전 20영업일 중앙값의 1/3 미만
ACC_MIN_N, ACC_MIN_SHARE = 50, 0.10     # 검사 5: 8-K 50건 이상인 날 동부 16시대 접수가 10% 미만
REQ_GAP_S = 0.2                   # 요청 '시작' 간격 — 초당 5회(SEC 한도 10회)
XML_BUDGET_S = 600
XML_RETRY_WAIT_S = 2
XML_LIMIT_S, XML_MAX_BYTES = 60, 10_000_000     # 원문 한 건의 전체 시간 · 크기 — requests 의 timeout 은 '한 번 읽기'에만 걸려 조금씩 흘려 보내는 응답을 못 끊는다
ZIP_WAITS_S = (30, 120)           # 묶음: 모두 3회
ZIP_LIMIT_S = 240                 # 묶음 한 번 받기의 전체 시간(러너 실측은 읽기까지 22 ~ 45초)
STEP_LIMIT_S = 1080               # 워크플로 스텝 한도 20분보다 짧게 — 묶음에 오래 걸린 날은 원문 예산을 줄인다
WRONG_URL_N = 5                   # 하나도 못 받고 이만큼 거절(404 등)되면 문서가 아니라 주소 규칙이 틀린 것 — 시도 횟수를 올리지 않는다
MAX_ATTEMPTS = 3                  # 원문: 404 · 해석 실패가 이 횟수면 failed
COMMIT_EVERY = 100
QUEUE_MAX_RUNS = 2                # 대기열에서 이 횟수의 실행을 넘기면 ⚠️
PARSE_FAIL_N, PARSE_FAIL_FRAC = 5, 0.01  # 원문 해석 실패 알림(초기값 — 2주 실측 뒤 조정)

FORM_TYPE = {f: t for t, forms in {
    "F4": ("4", "4/A"), "F5": ("5", "5/A"), "8K": ("8-K", "8-K/A"),
    "OFFER": ("424B5",), "SHELF": ("S-3", "S-3/A", "S-3ASR"),
    "LATE": ("NT 10-K", "NT 10-K/A", "NT 10-Q", "NT 10-Q/A", "NT 20-F", "NT 20-F/A"),
    "OTHER": ("6-K", "6-K/A", "10-K", "10-K/A", "10-Q", "10-Q/A", "144", "144/A", "SCHEDULE 13D", "SCHEDULE 13D/A"),
}.items() for f in forms}
CORE = {"F4", "8K"}               # 영업일이면 반드시 있어야 하는 묶음
XML_TYPES = {"F4", "F5"}          # 이 파일이 원문까지 받는 묶음(424B5 는 us_offer_docs 가 유니버스 회사의 앞부분만)

_DATE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
_TS = _DATE + "T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z"
RE_ACC = re.compile(r"\d{10}-\d{2}-\d{6}", re.ASCII)
RE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
# SEC 가 200 으로 돌려주는 차단 안내 문구 — 해석 실패로 세면 사흘 만에 대기열 전체가 failed 가 된다
BLOCK_PAGE = (b"undeclared automated tool", b"request rate threshold exceeded")

# ── 표 정의(schema_v1) — research/event_ledger_20261227/schema_v1.sql 과 같은지 시험이 견준다 ──
TABLES = [
    f"""CREATE TABLE IF NOT EXISTS event_ledger (
    accession_no TEXT NOT NULL, cik INTEGER NOT NULL CHECK (typeof(cik)='integer'),
    event_type TEXT NOT NULL CHECK (event_type IN ('F4','F5','8K','OFFER','SHELF','LATE','OTHER')),
    form TEXT NOT NULL, tickers TEXT, ticker_map_date TEXT,
    filing_date TEXT NOT NULL CHECK (filing_date GLOB '{_DATE}'),
    accepted_at TEXT, item_codes TEXT, report_date TEXT, primary_doc TEXT, size_bytes INTEGER,
    first_seen_at TEXT NOT NULL CHECK (first_seen_at GLOB '{_TS}'),
    seen_mode TEXT NOT NULL CHECK (seen_mode IN ('baseline','live','lagged','backfill')),
    run_id TEXT NOT NULL,
    source_url TEXT GENERATED ALWAYS AS (
        'https://www.sec.gov/Archives/edgar/data/' || cik || '/' || replace(accession_no,'-','') || '/' || coalesce(primary_doc,'')) VIRTUAL,
    PRIMARY KEY (accession_no, cik)
) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS ix_ledger_cik_date ON event_ledger(cik, filing_date)",
    "CREATE INDEX IF NOT EXISTS ix_ledger_type_date ON event_ledger(event_type, filing_date)",
    f"""CREATE TABLE IF NOT EXISTS ledger_cik (
    cik INTEGER PRIMARY KEY, first_read_at TEXT NOT NULL CHECK (first_read_at GLOB '{_TS}'), run_id TEXT NOT NULL
) WITHOUT ROWID""",
    f"""CREATE TABLE IF NOT EXISTS form4_filing (
    accession_no TEXT PRIMARY KEY NOT NULL,
    issuer_cik INTEGER NOT NULL, issuer_symbol TEXT,
    doc_type TEXT, period_of_report TEXT, orig_filed TEXT,
    not_sec16 INTEGER, aff10b5one INTEGER,
    n_owners INTEGER, codes TEXT,
    fetched_at TEXT NOT NULL CHECK (fetched_at GLOB '{_TS}'), parser_ver TEXT NOT NULL, run_id TEXT NOT NULL
) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS form4_owner (
    accession_no TEXT NOT NULL, owner_cik INTEGER NOT NULL,
    is_director INTEGER, is_officer INTEGER, is_tenpct INTEGER, is_other INTEGER, officer_title TEXT,
    PRIMARY KEY (accession_no, owner_cik)
) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS form4_tx (
    accession_no TEXT NOT NULL, seq INTEGER NOT NULL,
    trans_date TEXT, code TEXT, acq_disp TEXT, shares REAL, price REAL, shares_after REAL,
    direct_indirect TEXT, security_title TEXT,
    PRIMARY KEY (accession_no, seq)
) WITHOUT ROWID""",
    f"""CREATE TABLE IF NOT EXISTS event_text (
    accession_no TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('raw_snippet','summary','sensor')),
    producer TEXT NOT NULL, producer_ver TEXT NOT NULL,
    source_doc TEXT NOT NULL, part TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL, meta TEXT,
    created_at TEXT NOT NULL CHECK (created_at GLOB '{_TS}'), run_id TEXT NOT NULL,
    PRIMARY KEY (accession_no, kind, producer, producer_ver, source_doc, part)
) WITHOUT ROWID""",
    f"""CREATE TABLE IF NOT EXISTS ledger_run (
    run_id TEXT PRIMARY KEY NOT NULL,
    session_date TEXT, listed_at TEXT NOT NULL CHECK (listed_at GLOB '{_TS}'),
    status TEXT NOT NULL CHECK (status IN ('ok','edgar_closed','stale_source','form_missing')),
    zip_built_at TEXT, zip_bytes INTEGER, ciks_known INTEGER, ciks_read INTEGER,
    max_filing_date TEXT, settled_date TEXT NOT NULL CHECK (settled_date GLOB '{_DATE}'),
    n_new TEXT, n_seen INTEGER, n_old_skipped INTEGER, note TEXT
) WITHOUT ROWID""",
    f"""CREATE TABLE IF NOT EXISTS ledger_run_step (
    run_id TEXT NOT NULL, step TEXT NOT NULL,
    finished_at TEXT NOT NULL CHECK (finished_at GLOB '{_TS}'), done INTEGER, left_cnt INTEGER, failed INTEGER, note TEXT,
    PRIMARY KEY (run_id, step)
) WITHOUT ROWID""",
    f"""CREATE TABLE IF NOT EXISTS ledger_change (
    accession_no TEXT NOT NULL, cik INTEGER NOT NULL, field TEXT NOT NULL,
    old_value TEXT, new_value TEXT, seen_at TEXT NOT NULL CHECK (seen_at GLOB '{_TS}'), run_id TEXT NOT NULL,
    PRIMARY KEY (accession_no, cik, field, seen_at)
) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS fetch_queue (
    accession_no TEXT NOT NULL, kind TEXT NOT NULL,
    cik INTEGER NOT NULL, primary_doc TEXT, queued_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, last_try_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','failed')),
    PRIMARY KEY (accession_no, kind)
) WITHOUT ROWID""",
]
# 덧붙이기 전용 표와 기본키 — 표마다 잠금 셋(고치기 · 지우기 · 같은 키 다시 넣기)
APPEND_ONLY = {
    "event_ledger": ("accession_no", "cik"), "ledger_cik": ("cik",), "form4_filing": ("accession_no",),
    "form4_owner": ("accession_no", "owner_cik"), "form4_tx": ("accession_no", "seq"),
    "event_text": ("accession_no", "kind", "producer", "producer_ver", "source_doc", "part"),
    "ledger_run": ("run_id",), "ledger_run_step": ("run_id", "step"),
    "ledger_change": ("accession_no", "cik", "field", "seen_at"),
}


def lock_ddl():
    out = []
    for t, keys in APPEND_ONLY.items():
        same = " AND ".join(f"{k}=NEW.{k}" for k in keys)
        out += [f"CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT,'append-only: {t}'); END",
                f"CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT,'append-only: {t}'); END",
                f"CREATE TRIGGER IF NOT EXISTS {t}_no_replace BEFORE INSERT ON {t} WHEN EXISTS (SELECT 1 FROM {t} WHERE {same}) BEGIN SELECT RAISE(IGNORE); END"]
    return out


class LedgerError(Exception):
    """알고 멈추는 실패 — 메시지 한 줄로 알리고 끝낸다."""


class Transient(Exception):
    """다시 해 볼 만한 실패."""


# ── 알림 ──────────────────────────────────────────────────────────
def one_line(s):
    return " ".join(str(s).split())[:500]


def warn(msg):
    print(f"::warning::⚠️ 공시원장: {one_line(msg)}")


def soft_fail(msg):
    """삼킨 실패 한 건 — `::error::` 한 줄 + SOFT_FAIL_LEDGER(워크플로 실패 알림). 종료 코드는 건드리지 않는다."""
    print(f"::error::❌ 공시원장: {one_line(msg)}")
    p = os.environ.get("GITHUB_ENV", "").strip()
    if p:
        with open(p, "a", encoding="utf-8") as fh:
            fh.write("SOFT_FAIL_LEDGER=1\n")


# ── 시각 ──────────────────────────────────────────────────────────
def utcnow():
    return dt.datetime.now(UTC)


def iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def federal_holidays(year):
    """연방 공휴일(대체일 포함) — EDGAR 가 쉬는 날. 증시 휴장일(us_calendar)과 다르다: 콜럼버스데이·재향군인의 날은 쉬고 성금요일은 연다."""
    def nth(m, wd, n):
        first = dt.date(year, m, 1)
        return first + DAY * ((wd - first.weekday()) % 7 + 7 * (n - 1))

    def observed(d):
        return d + DAY * {5: -1, 6: 1}.get(d.weekday(), 0)
    out = {observed(dt.date(year, m, d)) for m, d in ((1, 1), (6, 19), (7, 4), (11, 11), (12, 25))}
    return out | {nth(1, 0, 3), nth(2, 0, 3), nth(6, 0, 1) - 7 * DAY, nth(9, 0, 1), nth(10, 0, 2), nth(11, 3, 4)}   # nth(6)−7일 = 5월 마지막 월요일


def expected_day(run_et, holidays):
    """다 들어와 있어야 하는 접수일 = 실행 날짜 앞의 마지막 평일(연방 공휴일 제외)."""
    d = run_et.date() - DAY
    while d.weekday() > 4 or d in holidays:
        d -= DAY
    return d


def judge(built_et, run_et, prev, holidays, types_on):
    """→ (status, 확정일). draft_seen_rules.py 와 같은 규칙(시험이 두 구현을 견준다).
    built_et = 묶음 갱신 시각(모르면 None) · prev = 직전 확정일(첫 실행이면 None) · types_on(날짜) = 그 접수일로 이번 묶음에 있는 event_type 집합."""
    want = expected_day(run_et, holidays)
    types = types_on(want)
    if built_et:        # 이 묶음만으로 본 확정일 — 옛 묶음 판정은 뒤로 가지 않게 보정하기 전의 이 값으로 한다
        raw = (built_et + dt.timedelta(hours=24 - CLOSE_H)).date() - DAY
        st = "stale_source" if raw < want else "edgar_closed" if not types else "ok" if CORE <= types else "form_missing"
    else:               # 갱신 시각을 모르면 휴무와 옛 묶음을 못 가른다 → 0건이면 알리고, 확정은 하루 더 물린다
        raw = run_et.date() - 2 * DAY
        st = "stale_source" if not types else "ok" if CORE <= types else "form_missing"
    if st == "form_missing" or (st == "stale_source" and not built_et):
        return st, prev or min(raw, want - DAY)
    return st, max(raw, prev) if prev else raw


def settle(built_et, run_et, prev, holidays, types_on):
    """judge() 의 판정을 두 군데 더 엄하게 한다 → (status, 확정일, 비어 있던 날 | None, 더 기다리지 않고 확정한 빈 날들).
    ① judge 는 직전 영업일 하루만 본다. 하루 거르거나 같은 묶음을 다시 받으면 그 앞 영업일의 Form 4 가 통째로 없어도 확정돼 버린다 → 확정하려는 영업일을 모두 본다.
       과거에 없던 일이지만 끝내 안 채워지면 WINDOW_DAYS 동안 알리고, 놓아줄 때 한 번 더 알린다.
    ② 갱신 시각을 모를 때 '실행일 이틀 전'은 연휴 뒤에 마지막 영업일보다 뒤가 된다 → 마지막 영업일의 하루 전을 넘지 않는다."""
    st, s = judge(built_et, run_et, prev, holidays, types_on)
    want = expected_day(run_et, holidays)
    if not built_et:
        s = min(s, want - DAY)
    d = prev + DAY if prev else expected_day(dt.datetime.combine(s + DAY, dt.time()), holidays)
    hole, given_up = None, []
    while d <= s:
        if d.weekday() < 5 and d not in holidays and types_on(d) and not CORE <= types_on(d):
            if d < want - WINDOW_DAYS * DAY:
                given_up.append(d)
            else:
                st, s, hole = st if st == "stale_source" else "form_missing", d - DAY, d
        d += DAY
    return st, max(s, prev) if prev else s, hole or (want if st == "form_missing" else None), given_up


def seen_mode(filing_date, cik, prev, known_ciks):
    if prev is None:
        return "baseline"
    if filing_date > prev:
        return "live"
    return "lagged" if cik in known_ciks else "backfill"


# ── SEC 요청 ──────────────────────────────────────────────────────
def usable_agent(ua):
    """줄바꿈 등이 든 값은 requests 가 오류 문구에 그대로 되뱉어 연락처가 공개 로그에 찍힌다 — 보내기 전에 거른다."""
    return bool(ua) and ua.isascii() and ua.isprintable()


class Sec:
    """www.sec.gov 요청 한 줄 — 요청 '시작' 간격을 지킨다. 이름표(User-Agent)는 환경변수에서만 온다."""

    def __init__(self, user_agent, base=SEC_BASE, session=None, sleep=time.sleep, mono=time.monotonic):
        self.base, self.session, self.sleep, self.mono = base, session or requests.Session(), sleep, mono
        self.headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
        self.last, self.n = None, 0

    def get(self, path, timeout, stream=False, redirects=False):
        if self.last is not None:
            gap = REQ_GAP_S - (self.mono() - self.last)
            if gap > 0:
                self.sleep(gap)
        self.last, self.n = self.mono(), self.n + 1
        return self.session.get(self.base + path, headers=self.headers, timeout=timeout, stream=stream, allow_redirects=redirects)


def pieces(r, size):
    """응답 본문을 '도착한 만큼씩' 준다. iter_content 는 조각이 다 찰 때까지 안에서 기다려, 조금씩 흘려 보내는 응답을 전체 시간 한도로 끊을 수 없다(실측 — 127.0.0.1)."""
    read1 = getattr(getattr(r, "raw", None), "read1", None)
    if read1 is None:                        # 시험의 가짜 응답
        yield from r.iter_content(chunk_size=size)
        return
    try:
        while b := read1(size, decode_content=True):
            yield b
    except (urllib3.exceptions.HTTPError, OSError) as e:
        raise Transient(f"받는 중 끊김: {type(e).__name__}") from None


def is_block_page(body):
    head = body[:20000].lower()
    return b"<ownershipdocument" not in head and any(p in head for p in BLOCK_PAGE)      # 신고인이 쓴 비고에 같은 문구가 있어도 정상 원문이다


def download_zip(sec, dest, now):
    """묶음을 dest 에 받아 연다 → (ZipFile, {built, bytes, seconds}). 시간 초과 · 5xx · 크기 다름 · 손상은 모두 3회, 그 밖의 거절은 바로 실패."""
    err, t0 = None, sec.mono()
    for i in range(len(ZIP_WAITS_S) + 1):
        if i:
            print(f"  ↻ 묶음 받기 다시({i + 1}회째, {ZIP_WAITS_S[i - 1]}초 뒤): {one_line(err)}")
            sec.sleep(ZIP_WAITS_S[i - 1])
        try:
            with sec.get(ZIP_PATH, timeout=120, stream=True, redirects=True) as r:
                if r.status_code >= 500 or r.status_code == 408:
                    raise Transient(f"HTTP {r.status_code}")
                if r.status_code != 200:     # 403 · 429 는 다시 두드리면 제한이 길어지고, 404 는 주소가 바뀐 것이다
                    raise LedgerError(f"묶음 받기 거절 HTTP {r.status_code} — 다시 시도하지 않음")
                size, t1 = 0, sec.mono()
                with open(dest, "wb") as fh:
                    for chunk in pieces(r, 1 << 20):
                        fh.write(chunk)
                        size += len(chunk)
                        if sec.mono() - t1 > ZIP_LIMIT_S:
                            raise Transient(f"{ZIP_LIMIT_S}초 안에 다 받지 못함({size:,}바이트)")
                want = r.headers.get("Content-Length") or ""
                if want.isdigit() and not r.headers.get("Content-Encoding") and int(want) != size:
                    raise Transient(f"받은 크기 {size:,} ≠ 알려 준 크기 {int(want):,}")
                modified = r.headers.get("Last-Modified")
            try:
                zf = zipfile.ZipFile(dest)
            except Exception as e:           # 손상 자리에 따라 BadZipFile 이 아닌 오류도 난다(NotImplementedError · UnicodeDecodeError)
                with open(dest, "rb") as fh:
                    if is_block_page(fh.read(20000)):
                        raise LedgerError("묶음 대신 SEC 차단 안내 페이지가 옴(HTTP 200) — 다시 시도하지 않음") from None
                raise Transient(f"묶음 손상: {type(e).__name__}: {e}") from None
        except (Transient, requests.RequestException) as e:
            err = f"{type(e).__name__}: {e}"
            continue
        built = None
        try:
            built = email.utils.parsedate_to_datetime(modified).astimezone(UTC) if modified else None
        except (TypeError, ValueError):
            warn(f"묶음 갱신 시각을 읽지 못함: {modified}")
        if built and built > now() + dt.timedelta(minutes=5):    # 미래 시각을 믿으면 확정일이 앞서가 실제 공시가 '늦은 것'이 된다
            warn(f"묶음 갱신 시각이 미래({iso(built)}) — 모르는 것으로 다룬다")
            built = None
        return zf, {"built": built, "bytes": size, "seconds": round(sec.mono() - t0, 1)}
    raise LedgerError(f"묶음 받기 {len(ZIP_WAITS_S) + 1}회 실패 — {err}")


# ── 목록 읽기 ─────────────────────────────────────────────────────
def filer_columns(cik, raw):
    """CIK##########.json → {칸: 배열}. 형식이 다르면 ValueError(읽히지 않은 회사로 센다)."""
    d = json.loads(raw)
    rec = d["filings"]["recent"]
    n = len(rec["accessionNumber"])
    if d.get("cik") not in (None, "") and int(d["cik"]) != cik:
        raise ValueError(f"파일의 CIK {d['cik']} ≠ {cik}")
    if len(rec["form"]) != n or len(rec["filingDate"]) != n:
        raise ValueError("필수 배열의 길이가 다름")
    if not all(type(x) is str for k in ("accessionNumber", "form", "filingDate") for x in rec[k]):
        raise ValueError("필수 칸에 글자가 아닌 값")
    out = {k: rec.get(k) or [] for k in ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "items", "reportDate", "primaryDocument", "size")}
    return {k: v if len(v) == n else [None] * n for k, v in out.items()}      # 곁가지 칸은 길이가 안 맞으면 통째로 '모름' — 옆 공시의 값을 붙이지 않는다


def clean(v):
    """곁가지 칸의 값 — 저장할 수 있는 글자만. 한 회사의 이상한 값 하나가 그날 목록 전체를 취소시키지 않게 '모름'으로 둔다."""
    if not isinstance(v, str) or not v:
        return None
    try:
        v.encode("utf-8")
        return v
    except UnicodeEncodeError:
        return None


def row_hash(s):
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:10]


def real_date(s):
    try:
        return bool(RE_DATE.fullmatch(s)) and dt.date.fromisoformat(s) is not None
    except ValueError:
        return False


def scan_zip(zf, ciks, floor, count_floor, last_ok, watch):
    """상장 회사의 주 파일만 읽는다.
    → dict(rows={(접수번호, CIK): 행}, read={CIK}, unread, n_old, bad=[형식 위반], day_acc={묶음: {접수일: {접수번호}}}, found={감시 중인 키: 지금 값})
    floor 이전 접수분은 건수만 센다. watch = 이미 원장에 있어 값이 바뀌었는지 볼 키(접수일 · 양식이 바뀌어도 찾도록 거르기 전에 본다)."""
    rows, read, unread, n_old, bad, found = {}, set(), [], 0, [], {}
    day_acc = collections.defaultdict(lambda: collections.defaultdict(set))
    for cik in sorted(ciks):
        try:
            c = filer_columns(cik, zf.read(f"CIK{cik:010d}.json"))
        except Exception as e:               # 없음 · 깨짐 · 형식 다름 — 이 회사만 '못 읽음'으로 센다(너무 많으면 검사 2 가 막는다)
            unread.append((cik, type(e).__name__))
            continue
        read.add(cik)
        for acc, form, filed, accepted, items, report, doc, size in zip(*c.values()):
            key, etype = (acc, cik), FORM_TYPE.get(form)
            row = dict(event_type=etype, form=clean(form) or "", filing_date=clean(filed), accepted_at=clean(accepted),
                       item_codes=(clean(items) or "") if form.startswith("8-K") else "", report_date=clean(report),
                       primary_doc=clean(doc), size_bytes=size if type(size) is int and 0 <= size < 1 << 62 else None) if etype or key in watch else None
            if key in watch and key not in found:
                found[key] = row
            if not etype:
                continue
            if not real_date(filed) or filed > last_ok or filed >= floor and not RE_ACC.fullmatch(acc):
                bad.append(one_line(f"{cik} {acc!a} {form} {filed!a}"))
                continue
            if filed >= count_floor:
                day_acc[etype][filed].add(acc)
            if filed < floor:
                n_old += 1
            else:
                rows.setdefault(key, row)
    return dict(rows=rows, read=read, unread=unread, n_old=n_old, bad=bad, day_acc=day_acc, found=found)


# ── 원장 DB ───────────────────────────────────────────────────────
def norm_sql(s):
    """주석과 빈칸 차이를 없앤 정의문 — 표 정의 비교용."""
    s = re.sub(r"--[^\n]*", " ", s or "")
    s = re.sub(r"\s+", " ", s).replace("IF NOT EXISTS ", "")
    return re.sub(r"\s*([(),])\s*", r"\1", s).strip()


def schema_of(con):
    return {(t, n): norm_sql(s) for t, n, s in con.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}


def expected_schema():
    m = sqlite3.connect(":memory:", isolation_level=None)
    try:
        for s in TABLES + lock_ddl():
            m.execute(s)
        return schema_of(m)
    finally:
        m.close()


def open_ro(path):
    return sqlite3.connect(f"file:{urllib.parse.quote(Path(path).resolve().as_posix())}?mode=ro", uri=True)


def open_ledger(path):
    """us_events.db 를 연다 → (con, 실행 기록이 하나도 없나). 표 정의나 잠금이 다르면 쓰지 않고 실패한다.
    '표를 이번에 만들었나'로 보면 안 된다 — 만든 실행이 받기에서 실패하면 다음 실행이 알림 없이 새 기준선을 만든다."""
    con = sqlite3.connect(path, isolation_level=None)       # 트랜잭션은 아래 코드가 직접 연다
    try:
        have, want = schema_of(con), expected_schema()
        if not have:
            with transaction(con):
                for s in TABLES + lock_ddl():
                    con.execute(s)
            have = schema_of(con)
        diff = sorted(f"{t} {n}" for t, n in set(have) ^ set(want) | {k for k in set(have) & set(want) if have[k] != want[k]})
        if diff:
            raise LedgerError(f"표 정의 · 잠금이 schema_v1 과 다름 — 쓰지 않음: {', '.join(diff[:6])}{' …' if len(diff) > 6 else ''}")
        return con, con.execute("SELECT 1 FROM ledger_run LIMIT 1").fetchone() is None
    except BaseException:
        con.close()
        raise


class transaction:
    """BEGIN IMMEDIATE … COMMIT, 예외면 ROLLBACK."""

    def __init__(self, con):
        self.con = con

    def __enter__(self):
        self.con.execute("BEGIN IMMEDIATE")

    def __exit__(self, et, ev, tb):
        self.con.execute("COMMIT" if et is None else "ROLLBACK")


def audit(con):
    """덧붙이기 전용이 지켜졌나 — 지난 실행이 적어 둔 건수와 지금 행을 맞춘다. → 문제 목록(비면 정상).
    잠금은 실수를 막을 뿐이라(표를 지우고 다시 만들기 · 파일 교체는 못 막는다) 내용으로 한 번 더 본다."""
    bad = []
    runs = {r: (listed, sum(k for m in json.loads(n or "{}").values() for k in m.values())) for r, listed, n in con.execute("SELECT run_id, listed_at, n_new FROM ledger_run")}
    got = {r: (n, a, b) for r, n, a, b in con.execute("SELECT run_id, COUNT(*), MIN(first_seen_at), MAX(first_seen_at) FROM event_ledger GROUP BY run_id")}
    for r in sorted(set(runs) | set(got)):
        n, a, b = got.get(r, (0, None, None))
        if r not in runs:
            bad.append(f"실행 기록이 없는 원장 행 {n}개(run_id {r})")
        elif n != runs[r][1]:
            bad.append(f"{r} 실행의 원장 행 {runs[r][1]} → {n}")
        elif n and (a != b or b > runs[r][0]):
            bad.append(f"{r} 실행의 처음 본 시각이 하나가 아니거나 커밋 시각보다 늦음({a} ~ {b}, 커밋 {runs[r][0]})")
    for label, sql in (
        ("실행 기록이 없는 회사 등록", "SELECT COUNT(*) FROM ledger_cik WHERE run_id NOT IN (SELECT run_id FROM ledger_run)"),
        ("원장에 없는 Form 4 상세", "SELECT COUNT(*) FROM form4_filing f WHERE NOT EXISTS (SELECT 1 FROM event_ledger e WHERE e.accession_no=f.accession_no)"),
        ("공시 없는 신고인 행", "SELECT COUNT(*) FROM form4_owner WHERE accession_no NOT IN (SELECT accession_no FROM form4_filing)"),
        ("공시 없는 거래 행", "SELECT COUNT(*) FROM form4_tx WHERE accession_no NOT IN (SELECT accession_no FROM form4_filing)"),
        ("신고인 수가 다른 공시", "SELECT COUNT(*) FROM form4_filing f WHERE n_owners <> (SELECT COUNT(*) FROM form4_owner o WHERE o.accession_no=f.accession_no)"),
    ):
        n = con.execute(sql).fetchone()[0]
        if n:
            bad.append(f"{label} {n}개")
    n_tx = dict(con.execute("SELECT accession_no, COUNT(*) FROM form4_tx GROUP BY 1"))
    off = sum(sum(int(n) for n in re.findall(r"(?:^|,)[PS]([0-9]+)(?=,|$)", codes or "")) != n_tx.get(a, 0) for a, codes in con.execute("SELECT accession_no, codes FROM form4_filing"))
    if off:
        bad.append(f"P · S 거래 수가 다른 공시 {off}개")
    return bad


def counts(con):
    return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in APPEND_ONLY}


def load_mapping(fund):
    """cik_ticker → {CIK: (쉼표로 이은 종목코드, 갱신일)}. 지난 코드가 지워지지 않고 남으므로 그 회사의 가장 최근 갱신분만 쓴다."""
    by = collections.defaultdict(lambda: collections.defaultdict(set))
    for cik, ticker, updated in fund.execute("SELECT cik, ticker, updated FROM cik_ticker"):
        by[int(cik)][updated or ""].add(ticker)
    return {c: (",".join(sorted(m[max(m)])), max(m) or None) for c, m in by.items()}


def norm_sym(s):
    return s.strip().upper().replace(".", "-").replace("/", "-")


def load_universe(ohlcv_path):
    """점수 유니버스(최신 점수일의 종목). 못 읽으면 빈 집합 — 받는 순서만 달라진다."""
    try:
        con = open_ro(ohlcv_path)
        try:
            return {norm_sym(s) for (s,) in con.execute("SELECT symbol FROM score_daily WHERE model=? AND date=(SELECT MAX(date) FROM score_daily WHERE model=?)", (UNIVERSE_MODEL, UNIVERSE_MODEL))}
        finally:
            con.close()
    except sqlite3.Error as e:
        warn(f"점수 유니버스를 읽지 못함({e}) — 원문을 오래된 순으로만 받는다")
        return set()


def last_state(con, lo, keys=()):
    """창(lo 이후 접수분) 안 원장 행의 '마지막으로 기록한 값' → {키: {칸: 값, 'gone': 사라진 상태인가}}. 같은 변경을 매일 다시 적지 않게 한다.
    접수일이 SEC 쪽에서 창 안으로 옮겨 온 행도 본다: 이미 기록한 이동은 ledger_change 로, 이번에 처음 본 것은 keys 로."""
    cols = "e.accession_no, e.cik, e.form, e.filing_date, e.accepted_at, e.item_codes"
    rows = con.execute(f"SELECT {cols} FROM event_ledger e WHERE e.filing_date>=?", (lo,)).fetchall()
    rows += con.execute(f"SELECT {cols} FROM event_ledger e JOIN (SELECT DISTINCT accession_no, cik FROM ledger_change WHERE field='filing_date' AND new_value>=?) c USING (accession_no, cik)", (lo,)).fetchall()
    for k in keys:
        rows += con.execute(f"SELECT {cols} FROM event_ledger e WHERE accession_no=? AND cik=?", k).fetchall()
    st = {(a, c): dict(form=f, filing_date=d, accepted_at=t, item_codes=i, gone=False) for a, c, f, d, t, i in rows}
    for a, c, field, new in con.execute("SELECT accession_no, cik, field, new_value FROM ledger_change ORDER BY seen_at"):
        if (a, c) in st:
            if field in ("vanished", "reappeared"):
                st[a, c]["gone"] = field == "vanished"
            else:
                st[a, c][field] = new
    return st


def find_changes(state, found, read):
    """→ [(접수번호, CIK, 칸, 옛 값, 새 값)]. 이번에 읽힌 회사의 행만 본다."""
    out = []
    for (acc, cik), old in sorted(state.items()):
        if cik not in read:
            continue
        cur = found.get((acc, cik))
        if cur is None:
            if not old["gone"]:
                out.append((acc, cik, "vanished", old["filing_date"], None))
            continue
        if old["gone"]:
            out.append((acc, cik, "reappeared", None, cur["filing_date"]))
        out += [(acc, cik, k, old[k], cur[k]) for k in ("form", "filing_date", "accepted_at", "item_codes") if cur[k] != old[k]]
    return out


def day_checks(scan, want, seen_at):
    """검사 4 · 5 · 6 → (경고 목록, 접수 시각이 처음 본 시각보다 뒤인 행 수)."""
    msgs = []
    for t in sorted(CORE):
        days = scan["day_acc"].get(t, {})
        prior = [len(days[d]) for d in sorted(days) if d < want][-DROP_WINDOW:]
        n = len(days.get(want, ()))
        if len(prior) == DROP_WINDOW and 0 < n < DROP_FRAC * statistics.median(prior):
            msgs.append(f"{want} {t} {n}건 — 직전 {DROP_WINDOW}영업일 중앙값 {statistics.median(prior):.0f}의 1/3 미만")
    k8, late = {}, 0
    for (acc, _), r in scan["rows"].items():
        try:
            t = from_iso(r["accepted_at"]) if r["accepted_at"] else None
            t = t and (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(NY)
        except (ValueError, OverflowError):          # OverflowError = 0001-01-01 같은 자리 채움 값
            t = None
        late += t is not None and t > seen_at
        if r["event_type"] == "8K" and r["filing_date"] == want:
            k8[acc] = t is not None and t.hour == 16
    if len(k8) >= ACC_MIN_N and sum(k8.values()) < ACC_MIN_SHARE * len(k8):
        msgs.append(f"{want} 8-K {len(k8)}건 중 동부 16시대 접수 {sum(k8.values())}건 — SEC 접수 시각 이상 의심")
    return msgs, late


def store_listing(con, scan, meta, mapping, run_id, run_at, clock, session_date=None):
    """읽은 목록을 판정해 한 트랜잭션으로 넣는다 → 요약 dict. 검사 1 · 2 위반은 LedgerError(아무것도 저장되지 않음)."""
    run_et, seen_at = run_at.astimezone(NY), scan["seen_at"]
    known = {c for (c,) in con.execute("SELECT cik FROM ledger_cik")}
    prev = con.execute("SELECT MAX(settled_date), MAX(zip_built_at) FROM ledger_run").fetchone()
    last_note = con.execute("SELECT note FROM ledger_run ORDER BY run_id DESC LIMIT 1").fetchone()
    prev_day, prev_built = (dt.date.fromisoformat(prev[0]) if prev[0] else None), prev[1]

    last_clock = max((v for (v,) in con.execute("SELECT MAX(listed_at) FROM ledger_run UNION ALL SELECT MAX(finished_at) FROM ledger_run_step UNION ALL SELECT MAX(fetched_at) FROM form4_filing") if v), default="")
    if iso(seen_at) < last_clock:
        raise LedgerError(f"검사 1: 우리 시계({iso(seen_at)})가 앞 실행({last_clock})보다 뒤로 감 — 저장 안 함")
    base = known or set(mapping)            # 첫 실행은 견줄 '알던 회사'가 없어 상장 매핑 전체로 본다
    share = len(base & scan["read"]) / len(base) if base else 0
    if share < READ_MIN:
        raise LedgerError(f"검사 2: {'알던' if known else '상장 매핑의'} 회사 {len(base):,}곳 중 {len(base & scan['read']):,}곳({share:.1%})만 읽힘 — 저장 안 함")

    hol = set().union(*(federal_holidays(y) for y in (run_et.year - 1, run_et.year, run_et.year + 1)))
    want = expected_day(run_et, hol)
    built = meta["built"]
    status, settled, hole, given_up = settle(built.astimezone(NY) if built else None, run_et, prev_day, hol,
                                             lambda d: {t for t, days in scan["day_acc"].items() if days.get(d.isoformat())})
    if not prev_day and not built and status == "stale_source":      # 얼마나 옛것인지 모르는 묶음으로 기준선을 세우면 도입 전 공시가 다음 실행에서 '새 것'이 된다
        raise LedgerError(f"첫 실행인데 묶음의 갱신 시각을 모르고 {want} 접수분이 0건 — 기준선을 만들지 않음")
    lo = ((prev_day or settled) - WINDOW_DAYS * DAY).isoformat()
    rows = {k: r for k, r in scan["rows"].items() if r["filing_date"] >= lo}
    n_old = scan["n_old"] + len(scan["rows"]) - len(rows)
    warns, n_late_accept = day_checks(scan, want.isoformat(), seen_at)
    inside = {k for k in rows if k in scan["state"]}
    # 원장에는 있는데 창 밖 접수일로 적힌 행 — 접수일이 SEC 쪽에서 옮겨 온 것이다. 새 행이 아니라 변경이다
    moved = [k for k in sorted(set(rows) - inside) if con.execute("SELECT 1 FROM event_ledger WHERE accession_no=? AND cik=?", k).fetchone()]
    changes = []
    if built and (not prev_built or iso(built) >= prev_built):
        changes = find_changes(scan["state"], scan["found"], scan["read"]) + find_changes({k: v for k, v in last_state(con, "9999", moved).items() if k in moved}, rows, scan["read"])
    new = sorted(set(rows) - inside - set(moved))
    unread_known = sorted(known & (set(mapping) - scan["read"]))
    told = set(json.loads(last_note[0] or "{}").get("bad_keys", []) if last_note else [])
    bad_new = [b for b in scan["bad"] if row_hash(b) not in told]

    first_seen, prev_s = iso(seen_at), prev_day.isoformat() if prev_day else None
    with transaction(con):
        before = counts(con)
        n_new, n_mode = collections.defaultdict(collections.Counter), collections.Counter()
        for k in new:
            r, mode = rows[k], seen_mode(rows[k]["filing_date"], k[1], prev_s, known)
            tickers, map_date = mapping.get(k[1], (None, None))
            con.execute("INSERT INTO event_ledger (accession_no, cik, event_type, form, tickers, ticker_map_date, filing_date, accepted_at, item_codes, report_date, primary_doc, size_bytes, first_seen_at, seen_mode, run_id) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (*k, r["event_type"], r["form"], tickers, map_date, r["filing_date"], r["accepted_at"], r["item_codes"], r["report_date"], r["primary_doc"], r["size_bytes"], first_seen, mode, run_id))
            n_new[r["event_type"]][mode] += 1
            n_mode[mode] += 1
        fresh = sorted(scan["read"] - known)
        con.executemany("INSERT INTO ledger_cik VALUES (?,?,?)", [(c, first_seen, run_id) for c in fresh])
        con.executemany("INSERT INTO ledger_change VALUES (?,?,?,?,?,?,?)", [(*c, first_seen, run_id) for c in changes])
        # 대기열은 잠금이 없는 상태표다 — 두 상장사에 실린 공시를 그대로 넣으면 오류로 목록 전체가 취소되므로 접수번호로 묶고, 이미 있는 것은 뺀다
        marks = ",".join("?" * len(XML_TYPES))
        con.execute(f"INSERT INTO fetch_queue (accession_no, kind, cik, primary_doc, queued_at) SELECT accession_no, 'form4_xml', MIN(cik), primary_doc, ? FROM event_ledger e "
                    f"WHERE run_id=? AND filing_date>=? AND event_type IN ({marks}) AND seen_mode IN ('live','lagged') "
                    "AND NOT EXISTS (SELECT 1 FROM form4_filing f WHERE f.accession_no=e.accession_no) "
                    "AND NOT EXISTS (SELECT 1 FROM fetch_queue q WHERE q.accession_no=e.accession_no AND q.kind='form4_xml') GROUP BY accession_no", (first_seen, run_id, lo, *sorted(XML_TYPES)))
        queued = con.execute("SELECT changes()").fetchone()[0]
        note = {"created": prev_day is None, "window_from": lo, "expected_day": want.isoformat(), "zip_seconds": meta.get("seconds"), "unread": len(scan["unread"]), "unread_known": unread_known[:20], "bad_rows": len(scan["bad"]), "bad_rows_sample": scan["bad"][:5], "bad_keys": [row_hash(b) for b in scan["bad"]],
                "accepted_after_seen": n_late_accept, "changes": len(changes), "queued": queued, "warnings": warns}
        # 커밋 시각이 처음 본 시각보다 앞서면 다음 실행부터 audit 이 영영 막는다 — 그 사이 러너 시계가 뒤로 맞춰진 경우를 받아 준다
        con.execute("INSERT INTO ledger_run VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, session_date, max(iso(clock()), first_seen), status, iso(built) if built else None, meta["bytes"], len(known), len(scan["read"]),
                     max((r["filing_date"] for r in rows.values()), default=None), settled.isoformat(), json.dumps(n_new), len(rows) - len(new), n_old, json.dumps(note, ensure_ascii=False)))
        after = counts(con)
        grew = {t: after[t] - before[t] for t in after}
        want_grew = {**dict.fromkeys(after, 0), "event_ledger": len(new), "ledger_cik": len(fresh), "ledger_change": len(changes), "ledger_run": 1}
        if grew != want_grew:     # 잠금이 조용히 무시한 행이 있다 = 새 행 계산이나 run_id 가 틀렸다
            raise LedgerError(f"넣은 행수가 안 맞음 — 되돌림: {({t: (want_grew[t], grew[t]) for t in grew if grew[t] != want_grew[t]})}")
    return dict(status=status, settled=settled, want=want, lo=lo, n_new={t: dict(m) for t, m in n_new.items()}, n_mode=dict(n_mode), n_seen=len(rows) - len(new), changes=changes, queued=queued, warns=warns, late=n_late_accept, hole=hole, given_up=given_up, unread_known=unread_known, bad_new=bad_new)


# ── Form 4 원문 ───────────────────────────────────────────────────
KEEP = {"P", "S"}                  # insider_tx 와 같은 범위(공개시장 매수 · 매도)


def _txt(node, path):
    """<칸><value>…</value></칸> 과 <칸>…</칸> 을 모두 읽는다. 비었거나 없으면 None."""
    x = node.find(path) if node is not None else None
    if x is None:
        return None
    v = x.find("value")
    return ((v if v is not None else x).text or "").strip() or None


def _num(s):
    try:
        v = float(s.replace(",", "")) if s else None
    except ValueError:
        return None
    return v if v is not None and math.isfinite(v) else None


def _flag(s):
    """명세: 참은 '1' 또는 'true'. 칸이 없으면 None — '아니오'와 '표시 없음'을 가른다."""
    return None if s is None else int(s.lower() in ("1", "true"))


def _day(s):
    """XML 날짜에는 시간대가 붙을 수 있다('2026-12-22-05:00') — 날짜만 남긴다. 다른 꼴은 받은 그대로."""
    return s[:10] if s and RE_DATE.match(s) else s


def raw_path(primary_doc):
    """제출 이력의 primaryDocument 는 화면용('xslF345X06/form4.xml') — 원문 XML 은 앞 폴더를 뗀 이름이다 [추정, 러너 시험에서 확인]."""
    head, _, tail = primary_doc.partition("/")
    return tail if tail and head.lower().startswith("xsl") else primary_doc


def xml_url_path(cik, acc, primary_doc):
    doc = raw_path(primary_doc or "")
    if not doc or doc.endswith("/") or ".." in doc:
        raise ValueError(f"원문 파일명이 없거나 이상함: {primary_doc!r}")
    return f"/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{urllib.parse.quote(doc)}"


def parse_form4(xml_bytes):
    """→ (공시 칸, [신고인], [P · S 거래]). 필수 칸이 없으면 ValueError — 추측하지 않는다."""
    if b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes or b"\x00" in xml_bytes:     # 소유권 XML 에는 없는 것 — 안내 페이지(HTML)이거나 엔티티 확장 공격이다(\x00 = UTF-16 으로 숨긴 것)
        raise ValueError("DOCTYPE · ENTITY 가 있거나 UTF-8 이 아닌 문서")
    try:
        root = ET.fromstring(xml_bytes)
    except (ET.ParseError, LookupError) as e:                     # LookupError = 모르는 인코딩 선언
        raise ValueError(f"XML 이 깨짐: {e}") from None
    if root.tag != "ownershipDocument":
        raise ValueError(f"뿌리 태그가 다름: {root.tag}")
    issuer = _txt(root, "issuer/issuerCik")
    if not issuer:
        raise ValueError("발행사 CIK 없음")
    owners, seen = [], set()
    for o in root.findall("reportingOwner"):
        k = _txt(o, "reportingOwnerId/rptOwnerCik")
        if not k or int(k) in seen:
            continue
        seen.add(int(k))
        r = o.find("reportingOwnerRelationship")
        owners.append((int(k), *(_flag(_txt(r, t)) or 0 for t in ("isDirector", "isOfficer", "isTenPercentOwner", "isOther")), _txt(r, "officerTitle")))
    if not owners:
        raise ValueError("신고인 없음")
    codes, tx = collections.Counter(), []
    for seq, t in enumerate(root.findall("nonDerivativeTable/nonDerivativeTransaction"), 1):
        code = (_txt(t, "transactionCoding/transactionCode") or "?").upper()
        if not re.fullmatch(r"[A-Z?]", code):                     # 명세에 없는 꼴 — 그대로 담으면 codes 의 건수를 다시 읽을 수 없다
            raise ValueError(f"거래 코드가 이상함: {code!a}")
        codes[code] += 1
        if code in KEEP:
            a = "transactionAmounts/"
            tx.append((seq, _day(_txt(t, "transactionDate")), code, _txt(t, a + "transactionAcquiredDisposedCode"), _num(_txt(t, a + "transactionShares")), _num(_txt(t, a + "transactionPricePerShare")),
                       _num(_txt(t, "postTransactionAmounts/sharesOwnedFollowingTransaction")), _txt(t, "ownershipNature/directOrIndirectOwnership"), _txt(t, "securityTitle")))
    filing = dict(issuer_cik=int(issuer), issuer_symbol=(_txt(root, "issuer/issuerTradingSymbol") or "").upper() or None, doc_type=_txt(root, "documentType"),
                  period_of_report=_day(_txt(root, "periodOfReport")), orig_filed=_day(_txt(root, "dateOfOriginalSubmission")), not_sec16=_flag(_txt(root, "notSubjectToSection16")),
                  aff10b5one=_flag(_txt(root, "aff10b5One")), n_owners=len(owners), codes=",".join(f"{k}{n}" for k, n in sorted(codes.items())))
    return filing, owners, tx


def store_form4(con, acc, parsed, fetched_at, run_id):
    """공시 · 신고인 · 거래를 한 덩어리로 넣고 대기열에서 지운다. 공시 행이 실제로 들어갔을 때만 상세를 넣는다 — 아니면 새 거래가 옛 fetched_at 을 물려받는다."""
    f, owners, tx = parsed
    con.execute("SAVEPOINT one")
    try:
        n = con.execute("INSERT INTO form4_filing (accession_no, issuer_cik, issuer_symbol, doc_type, period_of_report, orig_filed, not_sec16, aff10b5one, n_owners, codes, fetched_at, parser_ver, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (acc, *f.values(), fetched_at, PARSER_VER, run_id)).rowcount
        if n == 1:
            con.executemany("INSERT INTO form4_owner VALUES (?,?,?,?,?,?,?)", [(acc, *o) for o in owners])
            con.executemany("INSERT INTO form4_tx VALUES (?,?,?,?,?,?,?,?,?,?)", [(acc, *t) for t in tx])
        con.execute("DELETE FROM fetch_queue WHERE accession_no=? AND kind='form4_xml'", (acc,))
    except BaseException:
        con.execute("ROLLBACK TO one")
        raise
    finally:
        con.execute("RELEASE one")
    return n == 1


def get_xml(sec, path, deadline):
    """→ ('ok', 본문) · ('blocked' | 'retry' | 'bad', 이유). 시간 초과 · 5xx 는 2초 뒤 한 번만 더."""
    err = None
    for i in range(2):
        if i:
            sec.sleep(XML_RETRY_WAIT_S)
            if sec.mono() >= deadline:
                break
        try:
            t0 = sec.mono()
            with sec.get(path, timeout=30, stream=True) as r:
                if r.status_code >= 500 or r.status_code == 408:
                    err = f"HTTP {r.status_code}"
                    continue
                if r.status_code in (403, 429):
                    return "blocked", f"HTTP {r.status_code}"
                if r.status_code != 200:
                    return "bad", f"HTTP {r.status_code}"
                body = bytearray()
                for chunk in pieces(r, 1 << 16):
                    body += chunk
                    if len(body) > XML_MAX_BYTES:
                        return "bad", f"{XML_MAX_BYTES:,}바이트가 넘는 문서"
                    if sec.mono() - t0 > XML_LIMIT_S:
                        raise Transient(f"{XML_LIMIT_S}초 안에 다 받지 못함")
        except Transient as e:
            err = str(e)
            continue
        except requests.RequestException as e:
            err = type(e).__name__
            continue
        if is_block_page(bytes(body[:20000])):
            return "blocked", "200 이지만 차단 안내 페이지"
        return "ok", bytes(body)
    return "retry", err


def fetch_forms(con, sec, run_id, universe, clock, budget=XML_BUDGET_S):
    """대기열의 Form 4 · 5 원문을 받는다 — 유니버스 종목 먼저, 그 안에서 접수일이 오래된 것부터. → 결과 dict(ledger_run_step 에도 적는다)."""
    tick, filed = collections.defaultdict(set), {}
    for acc, t, d in con.execute("SELECT q.accession_no, e.tickers, e.filing_date FROM fetch_queue q JOIN event_ledger e USING (accession_no) WHERE q.kind='form4_xml' AND q.status='pending'"):
        tick[acc] |= {norm_sym(x) for x in (t or "").split(",") if x}
        filed[acc] = min(d, filed.get(acc, d))
    pending = con.execute("SELECT accession_no, cik, primary_doc, attempts, queued_at, last_error IS NOT NULL, coalesce(last_error,'') LIKE '차단%' FROM fetch_queue WHERE kind='form4_xml' AND status='pending'").fetchall()
    # 지난번에 실패한 문서는 뒤로 — 늘 막히거나 늘 시간 초과인 몇 건이 앞에 있으면 매 실행 거기서 멈추거나 예산을 다 써 나머지를 영영 못 받는다
    todo = sorted(pending, key=lambda r: (r[5], not tick[r[0]] & universe, filed.get(r[0], ""), r[4], r[0]))
    res, stop, errors, refused = collections.Counter(), None, collections.Counter(), []
    n0, t0 = sec.n, sec.mono()
    deadline = t0 + budget
    failed0 = con.execute("SELECT COUNT(*) FROM fetch_queue WHERE kind='form4_xml' AND status='failed'").fetchone()[0]

    def note_error(acc, tries, why):
        con.execute("UPDATE fetch_queue SET attempts=?, last_error=?, last_try_at=?, status=? WHERE accession_no=? AND kind='form4_xml'",
                    (tries, why, iso(clock()), "failed" if tries >= MAX_ATTEMPTS else "pending", acc))
    con.execute("BEGIN IMMEDIATE")
    try:
        for i, (acc, cik, doc, attempts, queued_at, _, was_blocked) in enumerate(todo):
            if i and i % COMMIT_EVERY == 0:
                con.execute("COMMIT")
                con.execute("BEGIN IMMEDIATE")
            if sec.mono() >= deadline:
                stop = "budget"
                break
            try:
                kind, body = get_xml(sec, xml_url_path(cik, acc, doc), deadline)
            except ValueError as e:
                kind, body = "bad", str(e)
            if kind == "blocked" and was_blocked and res["done"]:       # 이번에 다른 것은 잘 받았는데 지난번에 막힌 그 문서만 또 막힘 = 우리가 아니라 문서가 막힌 것
                kind, body = "bad", f"차단: {body}"
            if kind == "blocked":
                stop = "blocked"
                errors[body] += 1
                note_error(acc, attempts, f"차단: {body}")
                break
            if kind == "ok":
                try:       # 목록을 본 시각보다 앞선 fetched_at 은 있을 수 없다(그 사이 시계가 뒤로 맞춰진 경우)
                    res["done" if store_form4(con, acc, parse_form4(body), max(iso(clock()), queued_at), run_id) else "already"] += 1
                    continue
                except (ValueError, OverflowError, sqlite3.IntegrityError) as e:
                    kind, body = "parse", f"해석 실패: {e}"
            res[kind] += 1
            why = one_line(body)
            errors[why[:80]] += 1
            if kind == "bad":
                refused.append((acc, attempts, why))
            note_error(acc, attempts + (kind == "parse"), why)      # SEC 쪽 일시 장애는 횟수에 넣지 않는다 — 며칠 이어지면 멀쩡한 공시가 failed 로 굳는다
        if res["done"] or len(refused) < WRONG_URL_N:               # 하나도 못 받고 모두 거절이면 주소 규칙이 틀린 것이라 횟수를 올리지 않는다
            for acc, attempts, why in refused:
                note_error(acc, attempts + 1, why)
    finally:
        if con.in_transaction:
            con.execute("COMMIT")      # 여기까지 받은 것은 건별로 온전하다 — 예상 못 한 오류로 끝나도 남긴다
    secs = sec.mono() - t0
    left, failed = con.execute("SELECT COUNT(CASE WHEN status='pending' THEN 1 END), COUNT(CASE WHEN status='failed' THEN 1 END) FROM fetch_queue WHERE kind='form4_xml'").fetchone()
    out = dict(done=res["done"], left=left, failed=failed, new_failed=failed - failed0, parse_fail=res["parse"], bad=res["bad"], retry=res["retry"], stop=stop, requests=sec.n - n0, seconds=round(secs, 1), errors=dict(errors.most_common(5)))
    add_step(con, run_id, "form4_xml", clock, out["done"], left, failed, {k: out[k] for k in ("new_failed", "parse_fail", "bad", "retry", "stop", "requests", "seconds", "errors")})
    return out


def add_step(con, run_id, step, clock, done, left, failed, note):
    with transaction(con):
        con.execute("INSERT INTO ledger_run_step VALUES (?,?,?,?,?,?,?)", (run_id, step, iso(clock()), done, left, failed, json.dumps(note, ensure_ascii=False)))


def queue_overdue(con, kind="form4_xml"):
    """아직 시도 중인 그 종류의 원문 가운데 넣은 실행까지 세어 QUEUE_MAX_RUNS 번을 넘긴 것의 수. 종류를 가르지 않으면 밀린 424B5 본문(mine_doc)이 Form 4 경고로 섞인다."""
    runs = sorted(r for (r,) in con.execute("SELECT listed_at FROM ledger_run"))
    if len(runs) <= QUEUE_MAX_RUNS:
        return 0
    return con.execute("SELECT COUNT(*) FROM fetch_queue WHERE kind=? AND status='pending' AND queued_at<=?", (kind, runs[-QUEUE_MAX_RUNS - 1])).fetchone()[0]


# ── 대조 ──────────────────────────────────────────────────────────
def check_weekly(con, fund, info, run_id, clock):
    """검사 8: 8-K 를 주간 earnings_events 와 (접수번호 × 회사)로 견준다 — 두 자료가 모두 다 들어온 접수일만. 기대값 0."""
    got = fund.execute("SELECT value FROM xbrl_meta WHERE key='earnings_last_success'").fetchone()
    if not got:
        return None
    hi = min(info["settled"], dt.date.fromisoformat(got[0]) - DAY).isoformat()
    if hi < info["lo"]:
        return None
    ours = set(con.execute("SELECT accession_no, cik FROM event_ledger WHERE event_type='8K' AND filing_date BETWEEN ? AND ?", (info["lo"], hi)))
    theirs = set(fund.execute("SELECT accn, cik FROM earnings_events WHERE form IN ('8-K','8-K/A') AND filed BETWEEN ? AND ?", (info["lo"], hi)))
    a, b = sorted(ours - theirs), sorted(theirs - ours)
    add_step(con, run_id, "check_weekly", clock, len(ours & theirs), len(a), len(b), {"from": info["lo"], "to": hi, "only_ledger": a[:5], "only_weekly": b[:5]})
    return dict(lo=info["lo"], hi=hi, same=len(ours & theirs), only_ledger=len(a), only_weekly=len(b))


def parse_master_index(text, ciks):
    """일별 색인 master.YYYYMMDD.idx('CIK|회사|양식|접수일|파일') → {묶음: {접수번호}}. 상장 매핑 회사만, 고유 접수번호로."""
    out = collections.defaultdict(set)
    for line in text.splitlines():
        p = line.split("|")
        if len(p) == 5 and p[0].strip().isdigit() and int(p[0]) in ciks and p[2].strip() in FORM_TYPE:
            m = RE_ACC.search(p[4])
            if m:
                out[FORM_TYPE[p[2].strip()]].add(m.group())
    return out


def index_path(day):
    return f"/Archives/edgar/daily-index/{day.year}/QTR{(day.month - 1) // 3 + 1}/master.{day:%Y%m%d}.idx"


def check_index(con, sec, ciks, info, run_id, clock):
    """직전 영업일의 SEC 일별 색인과 묶음별 고유 접수번호 수를 견준다(요청 1번)."""
    try:
        r = sec.get(index_path(info["want"]), timeout=60)
        if r.status_code != 200 or is_block_page(r.content):
            raise Transient(f"HTTP {r.status_code}" + (" 차단 안내 페이지" if r.status_code == 200 else ""))
    except (Transient, requests.RequestException) as e:       # 대조용 자료라 실패 알림까지는 올리지 않는다
        warn(f"일별 색인을 받지 못함({e}) — 이번 실행의 색인 대조 생략")
        return None
    theirs = parse_master_index(r.content.decode("latin-1"), ciks)
    if not any(theirs.values()):                     # 200 인데 읽을 줄이 없다 — '색인 0건'으로 적으면 대조 기록이 더러워진다
        warn("일별 색인에서 읽은 줄이 없음(형식이 바뀌었거나 빈 응답) — 이번 실행의 색인 대조 생략")
        return None
    ours = collections.defaultdict(set)
    for acc, t in con.execute("SELECT accession_no, event_type FROM event_ledger WHERE filing_date=?", (info["want"].isoformat(),)):
        ours[t].add(acc)
    note = {t: {"ledger": len(ours[t]), "index": len(theirs[t]), "both": len(ours[t] & theirs[t])} for t in sorted(set(ours) | set(theirs))}
    a, b = (set().union(*x.values()) if x else set() for x in (ours, theirs))
    add_step(con, run_id, "check_index", clock, len(a & b), len(a - b), len(b - a), {"day": info["want"].isoformat(), **note})
    return note


# ── 실행 ──────────────────────────────────────────────────────────
def read_listing(con, zf, meta, mapping, run_at, clock):
    """묶음을 읽어 store_listing 이 쓸 재료로 만든다. seen_at = 목록을 다 읽은 실제 시각."""
    run_day = run_at.astimezone(NY).date()
    prev = con.execute("SELECT MAX(settled_date) FROM ledger_run").fetchone()[0]
    if prev:
        floor = dt.date.fromisoformat(prev) - WINDOW_DAYS * DAY
    else:               # 첫 실행: 확정일은 읽은 뒤에 정해지므로 넉넉히 읽고 store_listing 이 자른다
        floor = min(run_day, meta["built"].astimezone(NY).date() if meta["built"] else run_day) - (WINDOW_DAYS + 20) * DAY
    state = last_state(con, floor.isoformat())
    scan = scan_zip(zf, set(mapping), floor.isoformat(), (run_day - 45 * DAY).isoformat(), (run_day + FUTURE_DAYS * DAY).isoformat(), state)
    scan["state"], scan["seen_at"] = state, clock()
    return scan


def report_listing(info, scan):
    n = sum(info["n_mode"].values())
    print(f"  목록: 새 {n:,}행 · 이미 있던 {info['n_seen']:,}행 · 상태 {info['status']} · 확정일 {info['settled']} · 회사 {len(scan['read']):,}곳(못 읽음 {len(scan['unread'])}) · 대기열 +{info['queued']}")
    print("  " + (" · ".join(f"{t} " + "/".join(f"{m} {k}" for m, k in sorted(v.items())) for t, v in sorted(info["n_new"].items())) or "새 행 없음"))
    for w in info["warns"]:
        warn(w)
    if info["late"]:
        print(f"  접수 시각이 처음 본 시각보다 뒤인 행 {info['late']}개(SEC 쪽 값 — 저장은 함)")
    if info["n_mode"].get("lagged"):
        warn(f"이미 읽던 회사의 공시 {info['n_mode']['lagged']}건이 뒤늦게 나타남(lagged)")
    if info["changes"]:
        print(f"  SEC 쪽 값 변경 {len(info['changes'])}건 기록: {dict(collections.Counter(c[2] for c in info['changes']))}")
    if info["unread_known"]:
        warn(f"알던 회사 {len(info['unread_known'])}곳의 이력을 못 읽음(CIK {info['unread_known'][:5]}) — {WINDOW_DAYS}일 넘게 이어지면 그 사이 공시는 원장에 들어오지 못한다")
    if info["bad_new"]:                  # 같은 행을 매일 다시 알리지 않는다(지난 실행이 적어 둔 것은 뺀다)
        soft_fail(f"형식이 틀린 목록 행 {len(info['bad_new'])}개를 넣지 않음(나머지는 저장): {info['bad_new'][:3]}")
    if info["given_up"]:
        soft_fail(f"{', '.join(map(str, info['given_up'][:5]))} 접수분에 Form 4 나 8-K 가 0건인 채 {WINDOW_DAYS}일이 지남 — 더 기다리지 않고 확정한다(뒤에 와도 원장에 들어오지 못한다)")
    if info["status"] == "form_missing":
        soft_fail(f"{info['hole']} 접수분에 Form 4 나 8-K 가 0건 — 받은 행은 저장, 확정일은 {info['settled']} 그대로")
    elif info["status"] == "stale_source":
        soft_fail(f"묶음이 옛것 — {info['want']} 접수분이 다 들어오지 않음. 받은 행은 저장, 확정일 {info['settled']}")
    elif info["status"] == "edgar_closed":
        print(f"  {info['want']} 접수분 0건 — EDGAR 휴무로 봄")


def report_forms(x):
    print(f"  원문: 받음 {x['done']:,} · 남음 {x['left']:,} · 포기 {x['failed']} · 요청 {x['requests']:,}회 {x['seconds']}초" + (f" · 멈춤 {x['stop']}" if x["stop"] else "") + (f" · 오류 {x['errors']}" if x["errors"] else ""))
    if x["stop"] == "blocked":
        warn(f"SEC 가 원문 요청을 막음({x['errors']}) — 이번 실행의 원문 받기를 멈춤, 남은 {x['left']:,}건은 다음 실행")
    lost, tried = x["parse_fail"] + x["bad"], x["done"] + x["parse_fail"] + x["bad"]
    if lost >= PARSE_FAIL_N or lost and lost >= PARSE_FAIL_FRAC * tried:
        soft_fail(f"Form 4 원문 {tried}건 중 해석 실패 {x['parse_fail']} · 받기 거절 {x['bad']} — {x['errors']}")
    if x["new_failed"]:
        warn(f"Form 4 원문 {x['new_failed']}건을 {MAX_ATTEMPTS}번 실패해 포기함 — 거래 내용이 비어 있게 된다")


def collect(data_dir, sec, clock=utcnow, tmp_dir=None, with_index=False, budget=XML_BUDGET_S):
    """한 실행 전체. 목록 단계의 실패는 LedgerError 로 올라가고, 그 뒤 단계의 실패는 따로 알리고 이어 간다."""
    run_at, t0 = clock(), sec.mono()
    run_id = run_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    fund = open_ro(data_dir / "us_fundamentals.db")          # 없으면 여기서 실패 — 엉뚱한 폴더에 빈 원장을 만들지 않는다
    con, tmp = None, Path(tmp_dir or os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "ledger_submissions.zip.tmp"
    try:
        mapping = load_mapping(fund)
        if not mapping:
            raise LedgerError("상장 매핑(cik_ticker)이 비어 있음")
        con, created = open_ledger(data_dir / "us_events.db")
        if created:
            warn("us_events.db 에 실행 기록이 없음(새로 만듦) — 첫 도입이 아니면 앞의 처음 본 시각이 사라진 것이다")
        problems = audit(con)
        if problems:
            raise LedgerError("원장 무결성 검사 실패 — 쓰지 않음: " + " · ".join(problems[:5]))
        print(f"▶ 공시원장 {run_id} — submissions.zip 받기")
        try:
            zf, meta = download_zip(sec, tmp, clock)
            with zf:
                print(f"  묶음 {meta['bytes'] / 1e9:.2f}GB · {meta['seconds']}초 · 갱신 {iso(meta['built']) if meta['built'] else '모름'}")
                scan = read_listing(con, zf, meta, mapping, run_at, clock)
        finally:
            tmp.unlink(missing_ok=True)
        info = store_listing(con, scan, meta, mapping, run_id, run_at, clock, os.environ.get("US_SESSION_DATE", "").strip() or None)
        report_listing(info, scan)

        blocked = False

        def stage(name, fn):
            try:
                return fn()
            except Exception as e:                            # 목록은 이미 저장됐다 — 뒤 단계 하나의 실패로 나머지를 버리지 않는다
                traceback.print_exc(file=sys.stdout)
                soft_fail(f"{name} 실패: {type(e).__name__}: {e}")
        x = stage("Form 4 원문 단계", lambda: fetch_forms(con, sec, run_id, load_universe(data_dir / "us_ohlcv.db"), clock, max(0, min(budget, STEP_LIMIT_S - (sec.mono() - t0)))))
        if x:
            report_forms(x)
            blocked = x["stop"] == "blocked"

        def offer_docs():       # 424B5 앞 128KB → 발췌 · 판정(event_text). 여기서 부르면 모듈이 없거나 깨져도 이 단계만 실패한다
            import us_mine_badges as B
            import us_offer_docs as S
            return S.run(con, sec, run_id, B.owners(fund, load_universe(data_dir / "us_ohlcv.db")), info["settled"], clock, max(0, min(S.BUDGET_S, STEP_LIMIT_S - (sec.mono() - t0))))
        y = None if blocked else stage("424B5 본문 단계", offer_docs)
        blocked = blocked or bool(y) and y["stop"] == "blocked"
        old = queue_overdue(con)
        if old:
            warn(f"원문 대기열이 밀림 — {old}건이 실행 {QUEUE_MAX_RUNS}번을 넘김")
        w = stage("주간 대조", lambda: check_weekly(con, fund, info, run_id, clock))
        if w:
            print(f"  주간 8-K 대조 {w['lo']} ~ {w['hi']}: 같음 {w['same']:,} · 원장에만 {w['only_ledger']} · 주간에만 {w['only_weekly']}(기대값 0)")
        if with_index and blocked:
            print("  일별 색인 대조 생략 — SEC 가 요청을 막은 실행")
        elif with_index:
            print(f"  일별 색인 대조: {stage('일별 색인 대조', lambda: check_index(con, sec, set(mapping), info, run_id, clock))}")

        def badges():           # 알림에서 빠지는 확실한 채권까지 모두 남기는 기록 — 정본 tar 에 함께 올라간다
            import us_mine_badges as B
            ranks = B.ranks_from_db(data_dir / "us_ohlcv.db")
            res = B.load(data_dir / "us_events.db", ranks, None, B.read_owners(data_dir / "us_fundamentals.db", ranks))
            wrote = B.write_json(res, data_dir / "us_mines.json")
            print(f"  지뢰 배지 {res['status']}: 종목 {len(res.get('badges', ()))} · us_mines.json {'씀' if wrote else '그대로'}")
        if sec.mono() - t0 < STEP_LIMIT_S:
            stage("지뢰 배지 기록", badges)
        total = counts(con)
        print(f"💾 공시원장 {total['event_ledger']:,}행 · Form 4 상세 {total['form4_filing']:,}건 · 관측 전용(점수 미투입)")
        return dict(run_id=run_id, info=info, forms=x, weekly=w)
    finally:
        fund.close()
        if con is not None:
            con.close()


def verify(data_dir):
    """--verify: 읽기 전용으로 표 정의 · 잠금 · 행수 · 파일 손상을 본다."""
    con = open_ro(data_dir / "us_events.db")
    try:
        bad = [] if schema_of(con) == expected_schema() else ["표 정의 · 잠금이 schema_v1 과 다름"]
        bad += [f"파일 손상: {r}" for (r,) in con.execute("PRAGMA quick_check(1)") if r != "ok"]
        bad += audit(con)
        print(f"공시원장 무결성: {'정상' if not bad else '문제 ' + ' · '.join(bad)} · {counts(con)}")
        return not bad
    finally:
        con.close()


# ── 오프라인 자체 시험 ────────────────────────────────────────────
def fixture_zip(path, filers):
    """{CIK: [(접수번호, 양식, 접수일, 접수 시각, 항목, 파일명)]} → submissions.zip 모양."""
    with zipfile.ZipFile(path, "w") as z:
        for cik, rows in filers.items():
            col = list(zip(*rows)) if rows else [[]] * 6
            rec = {k: list(v) for k, v in zip(("accessionNumber", "form", "filingDate", "acceptanceDateTime", "items", "primaryDocument"), col)}
            z.writestr(f"CIK{cik:010d}.json", json.dumps({"cik": f"{cik:010d}", "filings": {"recent": {**rec, "reportDate": [""] * len(rows), "size": [1000] * len(rows)}, "files": []}}))


def fixture_xml(issuer=1111, owners=(222,), tx=(("P", 100, "10.5"),), doc_type="4"):
    note = '<footnoteId id="F1"/>'          # 단가가 각주로만 적힌 거래
    own = "".join(f"<reportingOwner><reportingOwnerId><rptOwnerCik>{o:010d}</rptOwnerCik></reportingOwnerId><reportingOwnerRelationship><isDirector>1</isDirector></reportingOwnerRelationship></reportingOwner>" for o in owners)
    t = "".join(f"<nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle><transactionDate><value>2026-12-22</value></transactionDate><transactionCoding><transactionCode>{c}</transactionCode></transactionCoding>"
                f"<transactionAmounts><transactionShares><value>{n}</value></transactionShares><transactionPricePerShare>{f'<value>{p}</value>' if p else note}</transactionPricePerShare>"
                "<transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts></nonDerivativeTransaction>" for c, n, p in tx)
    return (f"<?xml version='1.0'?><ownershipDocument><documentType>{doc_type}</documentType><periodOfReport>2026-12-22</periodOfReport><issuer><issuerCik>{issuer:010d}</issuerCik>"
            f"<issuerTradingSymbol>abc</issuerTradingSymbol></issuer>{own}<nonDerivativeTable>{t}</nonDerivativeTable></ownershipDocument>").encode()


def self_test():
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= bool(cond)
    print("== self-test (오프라인) ==")
    f, o, t = parse_form4(fixture_xml(owners=(222, 333), tx=(("P", 100, "10.5"), ("M", 5, "0"), ("S", 30, None))))
    check("Form 4: P · S 만, 순서 번호는 XML 자리, 각주뿐인 단가는 빈칸", [(x[0], x[2], x[5]) for x in t] == [(1, "P", 10.5), (3, "S", None)] and f["codes"] == "M1,P1,S1" and len(o) == 2)
    T, D = (lambda s: dt.datetime.fromisoformat(s)), dt.date.fromisoformat
    check("새벽 3시 묶음 → 전날 확정", judge(T("2026-12-29T03:01"), T("2026-12-29T03:45"), D("2026-12-23"), federal_holidays(2026), lambda d: CORE) == ("ok", D("2026-12-28")))
    check("낮 묶음이 남음 → 옛 묶음", judge(T("2026-12-28T14:00"), T("2026-12-29T03:45"), D("2026-12-23"), federal_holidays(2026), lambda d: CORE)[0] == "stale_source")
    check("잠금 27개", sum(k[0] == "trigger" for k in expected_schema()) == 27)
    with tempfile.TemporaryDirectory() as td:
        con, created = open_ledger(Path(td) / "us_events.db")
        try:
            sql = "INSERT INTO ledger_cik VALUES (1, ?, 'r')"
            con.execute(sql, ("2026-12-29T08:00:00Z",))
            con.execute(sql.replace("INSERT", "INSERT OR " + "REPLACE"), ("2027-01-01T08:00:00Z",))
            check("덮어쓰기가 막혀 처음 값이 남는다", created and con.execute("SELECT first_read_at FROM ledger_cik").fetchall() == [("2026-12-29T08:00:00Z",)])
            check("실행 기록 없는 행은 무결성 검사에 걸린다", len(audit(con)) == 1)
        finally:
            con.close()
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="일별 공시 사건 원장 수집(관측 전용)")
    ap.add_argument("--check-index", action="store_true", help="SEC 일별 색인 1개와 건수 대조(요청 +1)")
    ap.add_argument("--verify", action="store_true", help="원장 무결성 검사만(읽기 전용)")
    ap.add_argument("--self-test", action="store_true", help="오프라인 검증")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.verify:
        return 0 if verify(DATA_DIR) else 1
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not usable_agent(ua):
        soft_fail("SEC_USER_AGENT 가 비어 있거나 한 줄 영문이 아님 — SEC 는 이름표 없는 요청을 막는다. 워크플로 스텝의 env 를 확인")
        return 0
    try:
        collect(DATA_DIR, Sec(ua), with_index=a.check_index)
    except LedgerError as e:
        soft_fail(e)
    except Exception as e:                     # 비치명 — 시세 · 점수 · 정본 업로드를 막지 않는다
        traceback.print_exc(file=sys.stdout)
        soft_fail(f"{type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
