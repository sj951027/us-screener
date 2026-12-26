# -*- coding: utf-8 -*-
"""
us_xbrl_collector.py — SEC XBRL 재무(companyfacts 벌크) → us_fundamentals.db
==============================================================================
[2026-07-26 신설 · 데이터 확장 1차] 저평가/리레이팅·PEAD(SUE)·재무 모멘텀 검증의
재료. 지금은 **수집만**(관측 원칙) — 어떤 점수에도 넣지 않는다. 검증은 9월 본구축
때 PREREGISTER 후.

소스(전부 무료·공식):
  - https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip
    (전 filer 의 XBRL 사실관계 벌크, 매일 갱신, ~1.2GB)
  - https://www.sec.gov/files/company_tickers.json  (CIK↔티커 매핑)

포인트-인-타임 원칙(한국판 §계승 — 백테스트 정직성의 핵심):
  filed(공시일)를 함께 저장하고 **절대 덮어쓰지 않는다**(INSERT OR IGNORE, append).
  재무 정정(10-K/A 등)은 새 filed 행으로 쌓임 → 분석 시 "filed ≤ 기준일 중 최신"
  으로 조회하면 룩어헤드가 원천 차단된다.

무게 관리:
  - 주간 가드: 마지막 성공 후 6일 미만이면 스킵(--force 로 무시). 재무는 분기 단위라
    주 1회면 충분 — 매일 1.2GB 받을 이유 없음.
  - 태그 화이트리스트(가치·수익성·현금흐름·EPS·주식수 ~12종)·end>=2019·
    본보고서 form 만 적재 → DB 수백MB 선에서 억제.
  - 상장 티커 매핑에 있는 CIK 만 파싱(펀드·SPV 등 비상장 filer 스킵).

비치명: 네트워크 실패 시 경고 후 exit 0 (일일 파이프라인을 막지 않음). 가드 시각은
  '성공 시에만' 갱신 → 실패하면 다음날 자동 재시도.
  v49(2026-12-26, 이슈 #22): 삼킨 실패(DB 열기 · 내려받기 · 0개 파싱 · 이미 있던 회사의 PARSE_OK_MIN 미만만 읽힘)는 `::error::` 한 줄 + SOFT_FAIL_XBRL 로
  워크플로 실패 알림에 닿는다. 종료 코드는 그대로 0. 주간 가드로 건너뛴 실행은 실패가 아니다.

사용:
    python us_xbrl_collector.py               # 주간 가드 하에 벌크 적재
    python us_xbrl_collector.py --force       # 가드 무시
    python us_xbrl_collector.py --self-test   # 오프라인 파서 검증(네트워크 0)
"""
import argparse
import datetime as dt
import io
import json
import os
import sqlite3
import sys
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
DB = DATA_DIR / "us_fundamentals.db"
ZIP_URL = "https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
# SEC 요구사항: 식별 가능한 UA(이름/연락처). 필요 시 SEC_USER_AGENT 환경변수로 교체.
UA = {"User-Agent": os.environ.get(
    "SEC_USER_AGENT", "us-screener research (github.com/sj951027; seok5139@gmail.com)")}

GUARD_DAYS = 6
# v49: 이미 재무가 있고 지금 상장 매핑에도 있는 회사 중 이번 파일에서 행이 나온 비율이 이보다 낮으면 실패로 본다(파싱 예외뿐 아니라 태그·단위가 바뀌어 0행이 되는 경우까지).
#   근거: 2026-12-22 실행은 6,391/6,391 = 100%(정본 12-26 판으로 되짚음). 0.9 는 시세 완전성 게이트와 같은 값.
PARSE_OK_MIN = 0.9
MIN_END = "2019-01-01"
MAX_FILED_LAG_DAYS = 400   # filed ≤ end+400일 만 적재 — 후속 보고서의 '전년동기 비교재수록'
                           # 중복을 걸러 DB 를 1/3 수준으로 다이어트(원공시+근접 정정은 보존).
FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "40-F", "6-K"}
UNITS = {"USD", "USD/shares", "shares"}
# 가치(EQ·Assets)·수익성(REV·OP·NI)·현금흐름(OCF)·EPS·주식수 — 분석 시 동의어 통합.
GAAP_TAGS = {
    "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
    "NetIncomeLoss", "OperatingIncomeLoss",
    "StockholdersEquity", "Assets",
    "NetCashProvidedByUsedInOperatingActivities",
    "EarningsPerShareDiluted", "EarningsPerShareBasic",
    "CommonStockSharesOutstanding",
}
DEI_TAGS = {"EntityCommonStockSharesOutstanding"}

DDL = [
    """CREATE TABLE IF NOT EXISTS xbrl_facts (
        cik INTEGER NOT NULL, tag TEXT NOT NULL, unit TEXT NOT NULL,
        end TEXT NOT NULL, val REAL, fy INTEGER, fp TEXT, form TEXT,
        filed TEXT NOT NULL, accn TEXT,
        PRIMARY KEY (cik, tag, unit, end, filed, form))""",
    """CREATE TABLE IF NOT EXISTS cik_ticker (
        cik INTEGER NOT NULL, ticker TEXT NOT NULL, name TEXT, updated TEXT,
        PRIMARY KEY (cik, ticker))""",
    "CREATE TABLE IF NOT EXISTS xbrl_meta (key TEXT PRIMARY KEY, value TEXT)",
    "CREATE INDEX IF NOT EXISTS ix_xbrl_cik_end ON xbrl_facts(cik, end)",
]


def _soft_fail(tag):
    """v21 과 같은 패턴: 비치명으로 삼킨 실패를 워크플로 실패 알림에 알린다(GITHUB_ENV 에 SOFT_FAIL_<tag>=1). 로컬 실행에선 아무것도 안 함."""
    p = os.environ.get("GITHUB_ENV")
    if p:
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"SOFT_FAIL_{tag}=1\n")


def report_fail(msg):
    """v49: 삼킨 실패 한 건 — `::error::` 한 줄 + SOFT_FAIL_XBRL. 종료 코드는 건드리지 않는다(비치명)."""
    print(f"::error::❌ {msg}")
    _soft_fail("XBRL")


def extract_rows(cik, facts):
    """companyfacts 한 회사 JSON → 화이트리스트 행 리스트.
    (cik, tag, unit, end, val, fy, fp, form, filed, accn)"""
    rows = []
    for taxonomy, tags in (("us-gaap", GAAP_TAGS), ("dei", DEI_TAGS)):
        src = (facts.get("facts") or {}).get(taxonomy) or {}
        for tag in tags:
            units = (src.get(tag) or {}).get("units") or {}
            for unit, items in units.items():
                if unit not in UNITS:
                    continue
                # v18: 기본키(cik,tag,unit,end,filed,form)에 기간 시작일이 없어 같은 10-Q 의 3개월치와 누적치가 충돌하고
                #   JSON 에서 먼저 나온 쪽이 남았다(실측: 99.7% 누적 · 0.3% 3개월치 혼재). 같은 키 안에서는 가장 이른 start
                #   (= 가장 긴 기간, 누적치)를 고른다 — 연구는 누적 차분을 쓴다. 기존 행은 IGNORE 라 그대로(새 적재분부터).
                best = {}
                for it in items:
                    end = it.get("end") or ""
                    form = it.get("form") or ""
                    filed = it.get("filed") or ""
                    val = it.get("val")
                    if end < MIN_END or form not in FORMS or not filed or val is None:
                        continue
                    try:   # 비교재수록 컷: 원공시·근접 정정만 (PIT 는 그대로 성립)
                        lag = (dt.date.fromisoformat(filed) - dt.date.fromisoformat(end)).days
                        if lag > MAX_FILED_LAG_DAYS or lag < 0:
                            continue
                    except ValueError:
                        continue
                    key, start = (end, filed, form), it.get("start") or ""
                    prev = best.get(key)
                    if prev is None or (start and (not prev[0] or start < prev[0])):
                        best[key] = (start, it)
                for (end, filed, form), (_start, it) in best.items():
                    rows.append((cik, tag, unit, end, float(it.get("val")),
                                 it.get("fy"), it.get("fp"), form, filed,
                                 it.get("accn")))
    return rows


def ensure_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    for ddl in DDL:
        con.execute(ddl)
    con.commit()
    return con


def load_ticker_map(con, session):
    r = session.get(TICKERS_URL, headers=UA, timeout=60)
    r.raise_for_status()
    data = r.json()
    today = dt.date.today().isoformat()
    rows = [(int(v["cik_str"]), str(v["ticker"]).upper(), v.get("title", ""), today)
            for v in data.values()]
    con.executemany("INSERT OR REPLACE INTO cik_ticker VALUES (?,?,?,?)", rows)
    con.commit()
    print(f"  CIK↔티커 매핑 {len(rows):,}건 갱신")
    return {r[0] for r in rows}


def run_bulk(con, force=False):
    import requests
    # v14: 성공일과 '시도일' 중 늦은 쪽으로 가드 — 0개 파싱 실패가 매일 1.3GB 재다운로드로 번지지 않게(주 1회 재시도)
    last = con.execute(
        "SELECT MAX(value) FROM xbrl_meta WHERE key IN ('last_success', 'last_attempt')").fetchone()
    if last and last[0] and not force:
        gap = (dt.date.today() - dt.date.fromisoformat(last[0])).days
        if gap < GUARD_DAYS:
            print(f"⏭  XBRL 스킵 — 마지막 성공/시도 {last[0]} 이후 {gap}일 < {GUARD_DAYS}일 (주간 가드)")
            return
    s = requests.Session()
    ciks = load_ticker_map(con, s)

    # ⚠️ 임시파일은 데이터 폴더 밖(시스템 temp)에 — 실패 잔재가 tar/Release 에
    #    섞여 자산 한도(2GB)를 위협하는 사고 방지. finally 에서 반드시 정리.
    import tempfile
    tmp = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "companyfacts.zip.tmp"
    print(f"▶ companyfacts.zip 다운로드 (~1.2GB) ...")
    try:
        with s.get(ZIP_URL, headers=UA, timeout=120, stream=True) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    f.write(chunk)
        print(f"  다운로드 완료 {tmp.stat().st_size/1e9:.2f}GB")
        _parse_zip(con, tmp, ciks)
    finally:
        tmp.unlink(missing_ok=True)


def _parse_zip(con, tmp, ciks):
    n_ent = n_parsed = n_bad = 0
    known, got = {r[0] for r in con.execute("SELECT DISTINCT cik FROM xbrl_facts")} & set(ciks), set()   # v49
    with zipfile.ZipFile(tmp) as zf:
        names = zf.namelist()
        print(f"  zip 내 filer {len(names):,}개 · 상장 매핑 {len(ciks):,}개만 파싱")
        for name in names:
            n_ent += 1
            if not name.startswith("CIK") or not name.endswith(".json"):
                continue
            try:
                cik = int(name[3:-5])
            except ValueError:
                continue
            if cik not in ciks:
                continue
            try:
                facts = json.loads(zf.read(name))
                rows = extract_rows(cik, facts)
            except Exception:
                n_bad += 1         # v49: 세어 둔다
                continue           # 개별 filer 파싱 실패는 건너뜀(비치명)
            if rows:
                con.executemany(
                    "INSERT OR IGNORE INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
                n_parsed += 1
                got.add(cik)
            if n_parsed and n_parsed % 1000 == 0:
                con.commit()
                print(f"  [{n_parsed:,} 상장사 파싱] zip {n_ent:,}/{len(names):,}")
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM xbrl_facts").fetchone()[0]
    n_cik = con.execute("SELECT COUNT(DISTINCT cik) FROM xbrl_facts").fetchone()[0]
    today = dt.date.today().isoformat()
    con.execute("INSERT OR REPLACE INTO xbrl_meta VALUES ('last_attempt', ?)", (today,))
    if n_parsed == 0:   # v14: 0개 파싱은 성공이 아니다 — last_success 는 두고 시도일만 남겨 다음 주 재시도, ✅ 문구 생략
        con.commit()
        report_fail(f"XBRL 파싱 0개(실패 {n_bad:,}개) — last_success 미갱신(누적 {total:,}행 그대로). zip 내부 경로·형식 변경 의심, 다음 주 재시도")
        return
    if len(known & got) < PARSE_OK_MIN * len(known):   # v49: 성공으로 적지 않는다(받은 행은 남긴다 — 추가 전용)
        con.commit()
        report_fail(f"XBRL 이미 있던 회사 {len(known):,}개 중 {len(known & got):,}개만 읽힘(파싱 예외 {n_bad:,}개) — last_success 미갱신. 형식 변경 의심, 다음 주 재시도")
        return
    con.execute("INSERT OR REPLACE INTO xbrl_meta VALUES ('last_success', ?)", (today,))
    con.commit()
    print(f"💾 xbrl_facts 누적 {total:,}행 · {n_cik:,}개 회사 (파싱 {n_parsed:,}개" + (f" · 실패 {n_bad:,}개" if n_bad else "") + ")")
    print("✅ XBRL 벌크 적재 완료 — 관측 전용(점수 미투입). PIT 조회는 filed ≤ 기준일.")


FIXTURE = {
    "cik": 320193,
    "facts": {
        "us-gaap": {
            "NetIncomeLoss": {"units": {"USD": [
                {"end": "2025-12-27", "val": 1e9, "fy": 2026, "fp": "Q1",
                 "form": "10-Q", "filed": "2026-01-30", "accn": "a1"},
                {"end": "2025-12-27", "val": 1.1e9, "fy": 2026, "fp": "Q1",
                 "form": "10-Q/A", "filed": "2026-03-02", "accn": "a2"},   # 정정 = 새 filed 행
                {"end": "2018-09-29", "val": 5e8, "fy": 2018, "fp": "FY",
                 "form": "10-K", "filed": "2018-11-05", "accn": "a3"},     # end<2019 → 제외
                {"end": "2025-12-27", "val": 9e8, "fy": 2026, "fp": "Q1",
                 "form": "8-K", "filed": "2026-01-28", "accn": "a4"},      # form 비대상 → 제외
                {"end": "2023-12-30", "val": 8e8, "fy": 2026, "fp": "Q1",
                 "form": "10-Q", "filed": "2026-01-30", "accn": "a5"},     # 비교재수록(lag>400d) → 제외
            ]}},
            "EarningsPerShareDiluted": {"units": {"USD/shares": [
                {"end": "2025-12-27", "val": 2.4, "fy": 2026, "fp": "Q1",
                 "form": "10-Q", "filed": "2026-01-30", "accn": "a1"}]}},
            "NotWhitelisted": {"units": {"USD": [
                {"end": "2025-12-27", "val": 1, "form": "10-Q", "filed": "2026-01-30"}]}},
        },
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2026-01-15", "val": 1.5e10, "fy": 2026, "fp": "Q1",
             "form": "10-Q", "filed": "2026-01-30", "accn": "a1"}]}}},
    },
}


def self_test():
    print("== self-test (오프라인) ==")
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= cond

    rows = extract_rows(320193, FIXTURE)
    tags = sorted({r[1] for r in rows})
    check("화이트리스트만 추출 (비대상 태그 제외)", "NotWhitelisted" not in tags)
    check("end<2019 제외 · form 비대상(8-K) 제외",
          all(r[3] >= MIN_END and r[7] in FORMS for r in rows))
    ni = [r for r in rows if r[1] == "NetIncomeLoss"]
    check("정정 재공시 = 별도 filed 행 2개(PIT 보존)", len(ni) == 2
          and {r[8] for r in ni} == {"2026-01-30", "2026-03-02"})
    check("비교재수록(filed>end+400일) 제외", not any(r[3] == "2023-12-30" for r in rows))
    check("EPS·주식수(dei) 포함 총 4행", len(rows) == 4)
    dur = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {"start": "2026-01-01", "end": "2026-03-28", "val": 95.0, "fy": 2026, "fp": "Q2", "form": "10-Q", "filed": "2026-05-01", "accn": "q"},
        {"start": "2025-09-28", "end": "2026-03-28", "val": 254.9, "fy": 2026, "fp": "Q2", "form": "10-Q", "filed": "2026-05-01", "accn": "q"},
    ]}}}}}
    r2 = [r for r in extract_rows(320193, dur) if r[1] == "Revenues"]
    check("v18: 같은 공시의 3개월치(먼저)·누적치 → 누적치 1행", len(r2) == 1 and r2[0][4] == 254.9)

    con = sqlite3.connect(":memory:")
    for ddl in DDL:
        con.execute(ddl)
    con.executemany("INSERT OR IGNORE INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    con.executemany("INSERT OR IGNORE INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    n = con.execute("SELECT COUNT(*) FROM xbrl_facts").fetchone()[0]
    check("idempotent: 2회 적재 후에도 4행", n == 4)
    pit = con.execute(
        "SELECT val FROM xbrl_facts WHERE tag='NetIncomeLoss' AND end='2025-12-27' "
        "AND filed <= '2026-02-15' ORDER BY filed DESC LIMIT 1").fetchone()[0]
    check("PIT 조회: 2/15 기준 정정 전 값(1.0e9)", pit == 1e9)

    # ── v49(이슈 #22): 삼킨 실패 표시 — main() 을 끝까지 돌려 종료 코드 0 · SOFT_FAIL_XBRL · `::error::` 줄 수를 본다(네트워크 0) ──
    import contextlib
    import tempfile
    from unittest import mock
    me = sys.modules[__name__]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)

        def trial(files=None, boom=False, last=None, db_dir=None, known=0):
            """→ (종료 코드 0 인가, ::error:: 줄 수, GITHUB_ENV, last_success). files = zip 안의 {이름: 내용} · known = 이미 재무가 있는 회사 수."""
            for f in tmp.glob("us_fundamentals.db*"):
                f.unlink()
            envf = tmp / "github_env"
            envf.write_text("", encoding="utf-8")
            if last:
                c = sqlite3.connect(tmp / "us_fundamentals.db")
                c.execute(DDL[2])
                c.execute("INSERT INTO xbrl_meta VALUES ('last_success', ?)", (last,))
                c.commit()
                c.close()
            if known:
                c = sqlite3.connect(tmp / "us_fundamentals.db")
                c.execute(DDL[0])
                c.executemany("INSERT INTO xbrl_facts (cik, tag, unit, end, filed, form) VALUES (?,'Assets','USD','2020-01-01','2020-02-01','10-Q')",
                              [(i,) for i in range(1, known + 1)])
                c.commit()
                c.close()
            body = io.BytesIO()
            with zipfile.ZipFile(body, "w") as zf:
                for name, text in (files or {}).items():
                    zf.writestr(name, text)

            class Session:
                def get(self, url, **kw):
                    if boom:
                        raise OSError("403 Forbidden")
                    r = mock.MagicMock()
                    r.json.return_value = {str(i): {"cik_str": i, "ticker": f"T{i}", "title": "x"} for i in range(1, 11)}
                    r.iter_content.return_value = [body.getvalue()]
                    r.__enter__.return_value = r
                    return r
            buf, code = io.StringIO(), 0
            with mock.patch("requests.Session", Session), mock.patch.multiple(me, DATA_DIR=db_dir or tmp, DB=(db_dir or tmp) / "us_fundamentals.db"), \
                    mock.patch.dict(os.environ, {"GITHUB_ENV": str(envf), "RUNNER_TEMP": str(tmp)}), mock.patch.object(sys, "argv", ["x"]), contextlib.redirect_stdout(buf):
                try:
                    main()
                except SystemExit as e:
                    code = e.code
            got = None
            if (tmp / "us_fundamentals.db").exists():
                c = sqlite3.connect(tmp / "us_fundamentals.db")
                row = c.execute("SELECT value FROM xbrl_meta WHERE key='last_success'").fetchone()
                c.close()
                got = row and row[0]
            return code in (0, None), buf.getvalue().count("::error::"), envf.read_text(encoding="utf-8"), got

        good, today, flag = json.dumps(FIXTURE), dt.date.today().isoformat(), "SOFT_FAIL_XBRL=1\n"

        def named(n_good, n_bad, broken="{깨짐"):
            return {f"CIK{i:010d}.json": good if i <= n_good else broken for i in range(1, n_good + n_bad + 1)}
        check("v49 최초 실행: 견줄 회사가 없으면 개별 파싱 실패가 있어도 성공", trial(named(3, 2)) == (True, 0, "", today))
        check("v49 정상: 있던 회사 10개 중 9개(90% 경계)가 읽히면 성공 · last_success 갱신", trial(named(9, 1), known=10) == (True, 0, "", today))
        check("v49 내려받기 실패(8월 SEC 403 모양): 종료 0 · ::error:: 한 줄 · SOFT_FAIL_XBRL", trial(boom=True) == (True, 1, flag, None))
        check("v49 0개 파싱(내부 경로 변경): 실패 표시 · last_success 미갱신", trial({"data/x.json": good}) == (True, 1, flag, None))
        check("v49 있던 회사 10개 중 8개만 읽힘(파싱 예외): 실패 표시 · last_success 미갱신", trial(named(8, 2), known=10) == (True, 1, flag, None))
        check("v49 예외 없이 0행이 된 회사(태그 이름 변경)도 같은 기준으로 센다", trial(named(8, 2, broken='{"facts": {}}'), known=10) == (True, 1, flag, None))
        check("v49 주간 가드로 건너뜀: 실패가 아니다", trial(boom=True, last=today) == (True, 0, "", today))
        (tmp / "file").write_text("x", encoding="utf-8")
        check("v49 DB 를 못 여는 경우: 실패 표시", trial(db_dir=tmp / "file")[:3] == (True, 1, flag))
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description="SEC XBRL 재무 벌크 수집(관측 전용)")
    ap.add_argument("--force", action="store_true", help="주간 가드 무시")
    ap.add_argument("--self-test", action="store_true", help="오프라인 파서 검증")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    try:   # v19: DB 잠김·손상도 비치명 — try 밖이면 exit 1 로 'Run collectors' 스텝(뒤 수집기·점수·업로드)이 통째로 멈춘다
        con = ensure_db()
    except Exception as e:
        report_fail(f"XBRL: us_fundamentals.db 열기 실패(비치명 — 다음 실행 재시도): {e}")
        return
    try:
        run_bulk(con, force=args.force)
    except Exception as e:
        report_fail(f"XBRL 수집 실패(비치명 — 다음 실행에서 재시도): {e}")
    finally:
        con.close()


if __name__ == "__main__":
    main()
