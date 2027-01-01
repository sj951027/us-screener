# -*- coding: utf-8 -*-
"""'[내 보유] 점검' 시험 — 가짜 티커(FAKE…)만 쓴다. 네트워크 0 · 운영 DB 0 · 저장소 무변경.
적용 전: 버리는 사본에 us_watchlist.py 와 01_hook.diff 를 넣고 돈다. 적용 뒤: 저장소의 코드로 돈다.
사용: python research/us_watchlist_alert_20261231/test_watchlist.py [묶음 …]     묶음(Parse Rules Filings Size Leak Whole Hook)은 서로 무관해 나눠 돌려도 된다"""
import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "us_notify_test.py").exists())
FOLDER = next(p for p in (HERE, HERE / "us_watchlist_alert_20261231") if (p / "01_hook.diff").exists())
DIFF = (FOLDER / "01_hook.diff").read_bytes().replace(b"\r\n", b"\n")
TMP = Path(tempfile.mkdtemp(prefix="watch_"))
unittest.addModuleCleanup(shutil.rmtree, TMP, ignore_errors=True)


def code_root():
    if (REPO / "us_watchlist.py").exists():
        return REPO
    d = TMP / "code"
    for p in [*REPO.glob("us_*.py"), REPO / ".github/workflows/collect-data.yml", REPO / "research/test_missing_bars_20261226.py", REPO / "research/test_event_ledger_20261229.py"]:
        q = d / p.relative_to(REPO)
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
    r = subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "-"], cwd=d, input=DIFF, capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    shutil.copy(FOLDER / "us_watchlist.py", d)
    return d


ROOT = code_root()
sys.path[:0] = [str(ROOT), str(ROOT / "research")]
import test_missing_bars_20261226 as Q         # noqa: E402 — synth(합성 시세 270일)
import us_event_ledger_collector as L          # noqa: E402
import us_mine_badges as M                     # noqa: E402
import us_notify_test as N                     # noqa: E402
import us_watchlist as W                       # noqa: E402

DAY, PREV = "20261230", "20261229"


def unhooked():
    """01_hook.diff 를 넣기 전의 us_notify_test — 넣은 줄을 뺀 줄로 되돌린 원문을 모듈로 만든다."""
    part = DIFF.decode("utf-8").split("+++ b/us_notify_test.py\n")[1]
    new = "".join(x[1:] + "\n" for x in part.split("\n") if x.startswith("+"))
    old = "".join(x[1:] + "\n" for x in part.split("\n") if x.startswith("-"))
    src = (ROOT / "us_notify_test.py").read_text(encoding="utf-8")
    assert src.count(new) == 1
    p = TMP / "notify_before.py"
    p.write_text(src.replace(new, old), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("notify_before", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def flat(n, last=(), base=100.0):
    """n 일 가운데 끝만 정한 종가. 앞은 오르내림을 반복한다(RSI 약 50)."""
    return [base + (i % 2) for i in range(n - len(last))] + list(last)


class Data(unittest.TestCase):
    """가짜 자료 한 벌: 시세 · 순위 · 상장 목록 · 회사 표 · 실적 공시 · 공시 원장."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=TMP))
        self.days = [d.strftime("%Y%m%d") for d in (dt.date(2026, 12, 30) - dt.timedelta(days=k) for k in range(420, -1, -1)) if d.weekday() < 5]
        self.csv = self.dir / "us_latest.csv"
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.multiple(W, RANKS_CSV=self.csv, LOCAL=self.dir / "none.txt"))
        self.stack.enter_context(mock.patch.dict(os.environ, {"US_WATCHLIST": "", "GITHUB_ACTIONS": ""}))
        self.stack.enter_context(mock.patch.object(socket, "socket", side_effect=AssertionError("네트워크를 썼다")))
        self.build()

    def db(self, name, script=""):
        con = sqlite3.connect(self.dir / name, isolation_level=None)
        self.addCleanup(con.close)
        con.executescript("PRAGMA synchronous=OFF;" + script)              # 시험용 파일 — 디스크를 기다리지 않는다
        return con

    def build(self):
        self.px = self.db("us_ohlcv.db", "CREATE TABLE daily_ohlcv(symbol TEXT, date TEXT, close REAL, adj_close REAL, volume REAL, PRIMARY KEY(symbol, date));"
                          "CREATE TABLE score_daily(model TEXT, date TEXT, symbol TEXT, rank INTEGER); CREATE TABLE adjust_queue(symbol TEXT, reason TEXT);")
        self.seed = self.db("us_seed.db", "CREATE TABLE listing_daily(date TEXT, symbol TEXT, etf TEXT)")
        self.fund = self.db("us_fundamentals.db", "CREATE TABLE cik_ticker(cik INTEGER, ticker TEXT, name TEXT, updated TEXT);"
                            "CREATE TABLE earnings_events(cik INTEGER, accn TEXT, form TEXT, filed TEXT, is_earnings INTEGER);")
        self.led = self.db("us_events.db", "BEGIN;" + ";".join(L.TABLES + [s + ";" for s in L.lock_ddl()]) + "COMMIT;")
        self.n = 0
        for k in (1, 2, 3):
            self.stock(f"FAKE{k}", k, flat(120), rank=k * 10, prev=k * 10)
        self.run_("R1", "20261229", "2026-12-29")
        self.run_("R2", "20261230", "2026-12-30")

    def stock(self, s, cik=None, close=None, rank=None, prev=None, etf="N", listed=True, last=None):
        """last = 마지막 봉의 날짜(기본은 오늘)."""
        self.px.execute("DELETE FROM daily_ohlcv WHERE symbol=?", (s,))
        self.px.execute("DELETE FROM score_daily WHERE symbol=?", (s,))
        self.seed.execute("DELETE FROM listing_daily WHERE symbol=?", (s,))
        ds = [d for d in self.days if d <= (last or DAY)]
        close = close or []
        self.px.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,1)", [(s, d, c, c) for d, c in zip(ds[len(ds) - len(close):], close)])
        for d, r in ((DAY, rank), (PREV, prev)):
            if r:
                self.px.execute("INSERT INTO score_daily VALUES ('us_mus_v0',?,?,?)", (d, s, r))
        if listed:
            self.seed.execute("INSERT INTO listing_daily VALUES (?,?,?)", (DAY, s, etf))
        if cik:
            self.fund.execute("DELETE FROM cik_ticker WHERE cik=?", (cik,))
            self.fund.execute("INSERT INTO cik_ticker VALUES (?,?,?,'2026-12-28')", (cik, s, f"{s} Inc"))
        rows = self.px.execute("SELECT symbol, rank FROM score_daily WHERE date=?", (DAY,)).fetchall()
        self.csv.write_text("rank,symbol,date\n" + "".join(f"{r},{x},{DAY}\n" for x, r in rows), encoding="utf-8-sig")

    def run_(self, rid, session, settled):
        self.led.execute("INSERT INTO ledger_run VALUES (?,?,'2026-12-31T00:00:00Z','ok',NULL,1,1,1,NULL,?,'{}',0,0,'{}')", (rid, session, settled))

    def file_(self, form, cik=1, filed="2026-12-30", items="", run="R2", mode="live", codes=None, issuer=None):
        self.n += 1
        acc = f"{self.n:010d}-26-{self.n:06d}"
        self.led.execute("INSERT INTO event_ledger (accession_no, cik, event_type, form, tickers, filing_date, item_codes, primary_doc, first_seen_at, seen_mode, run_id) VALUES (?,?,?,?,'FAKE',?,?,'a.htm','2026-12-31T00:00:00Z',?,?)",
                         (acc, cik, L.FORM_TYPE[form], form, filed, items, mode, run))
        if codes is not None:
            self.led.execute("INSERT INTO form4_filing (accession_no, issuer_cik, n_owners, codes, fetched_at, parser_ver, run_id) VALUES (?,?,1,?,'2026-12-31T00:00:00Z','1',?)", (acc, issuer or cik, codes, run))
        return acc

    def text(self, raw="my:FAKE1,FAKE2,FAKE3", day=DAY):
        return W.section(*W.parse(raw), self.dir, day)

    def line(self, head, **k):
        """그 이름의 줄(없으면 빈 문자열)."""
        return next((x for x in self.text(**k).split("\n") if head in x), "")


class Parse(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(W.parse("my:FAKE1, fake2;FAKE3 FAKE1,"), (["FAKE1", "FAKE2", "FAKE3"], 0, False))
        self.assertEqual(W.parse(" MY : FAKE.B,FAKE/C,FAKE$D")[0], ["FAKE-B", "FAKE-C", "FAKE-PD"])
        self.assertEqual(W.parse("my:")[:2], ([], 0))
        self.assertEqual(W.parse("my:FAKE1,<b>x,가짜")[:2], (["FAKE1"], 2))

    def test_shape_that_mask_would_reveal(self):
        """GitHub 는 값 전체와 각 줄을 가린다 → 종목만 적은 줄은 로그의 공개 종목 나열과 겹치면 *** 로 드러난다."""
        for raw, risky in (("FAKE1", True), ("FAKE1,", True), ("FAKE1\nFAKE2", True), ("my:FAKE1,FAKE2\r\nFAKE3", True), ("FAKE1,FAKE2", True), ("FAKE1, FAKE2", True), ("my:\nFAKE1,FAKE2", True), ("my:FAKE1", False), ("my:FAKE1,FAKE2\n", False), (" MY: FAKE1", False), ("", False)):
            self.assertEqual(W.parse(raw)[2], risky, raw)


class Rules(Data):
    def test_nothing_new(self):
        t = self.text().split("\n")
        self.assertEqual(len(t), 2)
        self.assertIn("3종목 · 12-30", t[0])
        self.assertNotIn("⚠️", t[0])
        self.assertTrue(t[1].startswith("▫️ 새로 걸린 항목 없음: FAKE1 10위 10"), t[1])

    def test_rank(self):
        for s, prev, rank in (("FAKE1", 180, 231), ("FAKE2", 20, 125), ("FAKE3", 900, 950)):
            self.stock(s, None, flat(120), rank=rank, prev=prev)
        self.stock("FAKE4", None, flat(120), rank=1300, prev=1000)
        self.stock("FAKE5", None, flat(120), rank=119, prev=20)
        self.stock("FAKE6", None, flat(120), prev=40, last=PREV)
        got = self.line("📉", raw="my:FAKE3,FAKE1,FAKE2,FAKE4,FAKE5,FAKE6")
        self.assertEqual(got.split(": ", 1)[1].split(" · "), ["FAKE6 순위에서 빠짐(직전 40위)(12-29 봉)", "FAKE1 231위 새로 200위 밖(직전 180)", "FAKE2 125위 급락(직전 20)", "FAKE4 1,300위 급락(직전 1,000)", "FAKE3 950위(직전 900)"])

    def test_rank_file_of_another_day(self):
        """us_latest.csv 가 지난 날짜면 score_daily 의 오늘 순위를 쓴다. 둘 다 없으면 없다고 적는다."""
        self.stock("FAKE1", None, flat(120), rank=231, prev=180)
        self.csv.write_text(f"rank,symbol,date\n5,FAKE1,{PREV}\n", encoding="utf-8-sig")
        self.assertIn("FAKE1 231위", self.line("📉"))
        self.px.execute("DELETE FROM score_daily WHERE date=?", (DAY,))
        t = self.text()
        self.assertIn("오늘 순위 기록 없음", t)
        self.assertNotIn("빠짐", t)
        self.assertIn("FAKE1 순위 기록 없음", t)

    def test_rsi(self):
        self.assertIsNone(W.rsi([1] * 14))
        self.assertEqual(W.rsi([1] * 15), 50)
        self.assertEqual(W.rsi(list(range(1, 40))), 100)
        self.assertEqual(W.rsi(list(range(40, 1, -1))), 0)
        # 손으로 확인할 수 있는 값: 첫 14일 오름 7 · 내림 7(각 1) 뒤 하루 +1 → 오름 (0.5×13+1)/14, 내림 (0.5×13)/14
        self.assertAlmostEqual(W.rsi([1 + (i % 2) for i in range(15)] + [2]), 100 * 7.5 / 14)

    def test_heat(self):
        self.stock("FAKE1", None, flat(120, range(101, 121)), rank=1, prev=1)
        self.stock("FAKE2", None, flat(120, range(99, 79, -1)), rank=2, prev=2)
        self.stock("FAKE3", None, flat(120, [101, 90]), rank=3, prev=3)
        self.stock("FAKE4", None, flat(120, [101, 90, 89, 88, 87]), rank=4, prev=4)
        got = self.line("🌡", raw="my:FAKE1,FAKE2,FAKE3,FAKE4")
        self.assertRegex(got, r"FAKE1 RSI \d+ 과열 · FAKE2 RSI \d+ 침체 · FAKE3 RSI \d+ 침체·20일선 이탈·60일선 이탈")
        self.assertRegex(got, r"FAKE4 RSI \d+ 침체$")                          # 나흘 전에 내려간 것은 '이탈'이 아니다

    def test_break_of_last_days(self):
        """순위를 못 보낸 날의 이탈이 사라지지 않게 최근 3봉까지 보고, 도로 올라왔으면 적지 않는다."""
        for tail, want in (([101, 90, 95], "이탈(12-29)"), ([101, 90, 95, 95], "이탈(12-28)"), ([101, 90, 95, 95, 95], None), ([101, 90, 102], None)):
            self.stock("FAKE1", None, flat(120, tail), rank=1, prev=1)
            got = self.line("🌡")
            self.assertEqual("이탈" in got, bool(want), tail)
            self.assertIn(want or "", got)
        self.stock("FAKE1", None, flat(20, [101, 90]), rank=1, prev=1)         # 봉 20개 — 전날의 20일 평균을 모른다
        self.assertNotIn("이탈", self.text().split("과열·이탈:")[-1])

    def test_boundaries(self):
        self.stock("FAKE1", None, flat(120), rank=200, prev=101)
        self.stock("FAKE2", None, flat(120), rank=1200, prev=1000)
        self.assertNotIn("FAKE1", self.line("📉"))
        self.assertIn("FAKE2 1,200위(직전 1,000)", self.line("📉"))
        for v in (70.0, 30.0):
            with mock.patch.object(W, "rsi", return_value=v):
                self.assertEqual(self.line("🌡"), "")

    def test_split_waiting(self):
        self.stock("FAKE1", None, flat(120, [10]), rank=1, prev=1)
        self.px.execute("INSERT INTO adjust_queue VALUES ('FAKE1','split')")
        got = self.line("🌡")
        self.assertIn("FAKE1 분할 반영 의심", got)
        self.assertNotIn("침체", got)
        self.px.execute("UPDATE adjust_queue SET reason='gap'")                 # 분할과 무관한 대기
        self.assertIn("침체", self.line("🌡"))
        self.px.execute("CREATE TABLE split_events(symbol TEXT, date TEXT, status TEXT)")
        for date, status, held in (("20261201", "unadjusted", True), ("20261201", "done", False), ("20251201", "unadjusted", False)):
            self.px.execute("DELETE FROM split_events")
            self.px.execute("INSERT INTO split_events VALUES ('FAKE1',?,?)", (date, status))
            self.assertEqual("분할 반영 의심" in self.line("🌡"), held, (date, status))

    def test_outside(self):
        self.stock("FAKEF", etf="Y")
        self.stock("FAKE4", None, flat(120, base=2.0))
        got = self.line("⏭", raw="my:FAKE1,FAKEF,FAKE4,FAKE9")
        self.assertRegex(got, r"^⏭ 유니버스 밖: FAKEF ETF 시세 없음 · FAKE4 순위 대상 아님 3\.00 RSI \d+ · FAKE9 상장 목록에 없음$")

    def test_only_etf(self):
        self.stock("FAKEF", etf="Y")
        t = self.text("my:FAKEF")
        self.assertEqual(len(t.split("\n")), 2)
        self.assertNotIn("⚠️", t)


class Filings(Data):
    def test_window_and_escape(self):
        self.file_("S-3", filed="2026-12-27", run="R1")
        self.file_("S-3", cik=2, filed="2026-12-26", run="R1")
        self.file_("8-K", items="<b>")
        self.assertEqual(self.line("🧨").split(": ", 1)[1], "FAKE1 S-3(12-27)")
        self.assertIn("8-K &lt;b&gt;", self.text())

    def test_offer_and_shelf(self):
        a = self.file_("424B5")
        self.file_("S-3", cik=2, filed="2026-12-29", run="R1", mode="baseline")
        self.file_("NT 10-K", cik=3)
        self.file_("424B5", cik=3, filed="2026-12-20", run="R1")               # 창 밖
        self.assertEqual(self.line("🧨").split(": ", 1)[1], "FAKE1 424B5 미구분(12-30 새로) · FAKE2 S-3(12-29) · FAKE3 NT 10-K(12-30 새로)")
        for kind, sure, want in (("common", "true", "424B5 보통주 증자"), ("debt", "false", "424B5 채권(불확실)"), ("debt", "true", None)):
            with self.subTest(kind=kind, sure=sure), mock.patch.object(M, "offer_kind", lambda con, acc, k=kind + ("" if sure == "true" else "?"): k if acc == a else "unknown"):
                self.assertEqual("FAKE1" in self.line("🧨"), bool(want))        # 확실한 채권은 v59 결정대로 뺀다
                self.assertIn(want or "", self.line("🧨"))

    def test_8k_and_form4(self):
        self.file_("8-K", items="1.01,9.01")
        self.file_("8-K", cik=2, items="4.02")
        self.file_("4", codes="P1")
        self.file_("4", codes="P2,A1")
        self.file_("4", codes="F1", filed="2026-12-29", run="R1")
        self.file_("4", cik=3, codes="S1", issuer=999)                         # FAKE3 가 신고인 — 남의 주식
        self.file_("4", cik=2)
        t = self.text()
        self.assertIn("📄 8-K·Form 4: FAKE1 8-K 주요 계약(12-30 새로)·Form 4 매수 2건(12-30 새로)·Form 4 매매 아님 1건(12-29) · FAKE2 Form 4 내용 미수집 1건(12-30 새로)", t)
        self.assertIn("🧨 증권 발행·제출 지연·재무제표 신뢰: FAKE2 8-K 재무제표 신뢰 불가(12-30 새로)", t)
        self.assertIn("▫️ 새로 걸린 항목 없음: FAKE3", t)

    def test_vanished_filing(self):
        a = self.file_("8-K", items="1.01")
        self.led.execute("INSERT INTO ledger_change VALUES (?,1,'vanished',NULL,NULL,'2026-12-31T00:00:01Z','R2')", (a,))
        self.assertEqual(self.line("📄"), "")

    def test_code_taken_over_by_another_company(self):
        self.fund.execute("INSERT INTO cik_ticker VALUES (77,'FAKE1','Zeta Corp','2026-11-02')")
        self.file_("8-K", cik=77, items="1.03")
        self.assertNotIn("파산", self.text())

    def test_earnings(self):
        def past(cik, *days):
            self.fund.executemany("INSERT INTO earnings_events VALUES (?,?,'8-K',?,1)", [(cik, str(k), d) for k, d in enumerate(days)])
        d0 = dt.date(2026, 12, 30)
        day = lambda k: (d0 - dt.timedelta(days=364) + dt.timedelta(days=k)).isoformat()
        past(1, day(3), "2026-10-01")
        past(2, day(8))                                                       # 창 밖
        past(3, day(0), (d0 - dt.timedelta(days=5)).isoformat())               # 이미 발표함
        self.assertEqual(self.line("📅").split(": ", 1)[1], "FAKE1 01-02경")
        self.file_("8-K", items="2.02,9.01")                                   # 주간 자료보다 먼저 원장에 나타난 발표
        t = self.text()
        self.assertNotIn("📅", t)
        self.assertIn("FAKE1 8-K 실적(12-30 새로)", t)
        past(2, day(7))
        self.assertEqual(self.line("📅"), "")                                  # 바로 뒤에 또 있던 발표(day(8))의 예비 발표로 본다
        self.fund.execute("DELETE FROM earnings_events WHERE cik=2 AND filed=?", (day(8),))
        self.assertIn("FAKE2 01-06경", self.line("📅"))

    def test_expected(self):
        """작년의 예비 발표는 어림에 쓰지 않고, 올해의 예비 발표를 본 발표로 보지 않는다."""
        D = dt.date
        old = {D(2025, 1, 15), D(2025, 1, 23)}                                 # 예비 · 본 발표
        self.assertIsNone(W.expected(old, D(2026, 1, 8)))                      # 01-14(예비 + 364일)는 적지 않는다
        self.assertEqual(W.expected(old | {D(2026, 1, 14)}, D(2026, 1, 20)), D(2026, 1, 22))
        self.assertIsNone(W.expected(old | {D(2026, 1, 14), D(2026, 1, 21)}, D(2026, 1, 21)))
        self.assertEqual(W.expected(old, D(2026, 1, 29)), D(2026, 1, 22))
        self.assertIsNone(W.expected(old, D(2026, 1, 30)))
        self.assertIsNone(W.expected(set(), D(2026, 1, 30)))

    def test_earnings_after_reorganisation(self):
        """개편으로 CIK 가 바뀐 회사: 옛 CIK 의 작년 발표와 새 CIK 의 올해 발표를 합쳐 본다."""
        self.fund.execute("INSERT INTO cik_ticker VALUES (71,'FAKE1','FAKE1 Inc','2026-11-02')")
        self.fund.execute("INSERT INTO earnings_events VALUES (71,'a','8-K','2025-12-31',1)")
        self.assertIn("FAKE1 12-30경", self.line("📅"))
        self.file_("8-K", items="2.02", filed="2026-12-29", run="R1")
        self.assertEqual(self.line("📅"), "")

    def test_company_number_unknown(self):
        self.stock("FAKE8", None, flat(120), rank=8, prev=8)
        for raw in ("my:FAKE1,FAKE8", "my:FAKE8"):
            self.assertIn("공시를 못 보는 종목: FAKE8", self.text(raw), raw)
        self.fund.execute("DELETE FROM cik_ticker")
        self.assertIn("공시를 못 보는 종목: FAKE1, FAKE2", self.text("my:FAKE1,FAKE2"))

    def test_old_ledger(self):
        for (name,) in self.led.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():      # 원장은 지우지 못하게 잠겨 있다
            self.led.execute(f"DROP TRIGGER {name}")
        self.led.execute("DELETE FROM ledger_run WHERE run_id='R2'")
        self.assertIn("공시는 12-29 접수분까지", self.text())

    def test_warning_goes_to_telegram(self):
        self.assertIn("my:", self.text("FAKE1").split("\n")[0])
        self.assertIn("못 읽은 항목 1개", self.text("my:FAKE1,가짜"))
        self.assertNotIn("가짜", self.text("my:FAKE1,가짜"))


class Size(Data):
    def test_eight_lines_and_one_message(self):
        """종목이 아무리 많아도 8줄 · 4,096자 안."""
        many = [f"FAKE{k}" for k in range(1000, 1200)]
        self.px.execute("BEGIN")
        for k, s in enumerate(many):
            tail = [90] if k % 3 == 0 else ()
            self.px.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,1)", [(s, d, c, c) for d, c in zip(self.days[-70:], flat(70, tail))])
            self.px.executemany("INSERT INTO score_daily VALUES ('us_mus_v0',?,?,?)", [(d, s, r) for d, r in ((DAY, 5 if k % 5 else 500), (PREV, 5)) if k % 7])
        self.px.execute("COMMIT")
        self.csv.unlink()
        self.seed.executemany("INSERT INTO listing_daily VALUES (?,?,'N')", [(DAY, s) for s in many])
        self.fund.executemany("INSERT INTO cik_ticker VALUES (?,?,?,'2026-12-28')", [(k, s, s) for k, s in enumerate(many, 100)])
        self.fund.executemany("INSERT INTO earnings_events VALUES (?,'x','8-K','2026-01-02',1)", [(k,) for k in range(100, 200)])
        for k in range(100, 180):
            self.file_("8-K", cik=k, items="1.01")
            self.file_("424B5", cik=k)
        raw = "\n".join(many) + "\n가짜"
        t = self.text(raw)
        self.assertEqual(len(t.split("\n")), 8)
        self.assertLessEqual(W.size(t), W.TELEGRAM_MAX)
        self.assertIn(" 외 ", t)
        self.fund.execute("DELETE FROM cik_ticker")
        t = self.text(raw)
        self.assertRegex(t.split("\n")[0], r"FAKE1009 외 190$")
        self.assertLessEqual(W.size(t), W.TELEGRAM_MAX)

    def test_long_item_is_marked(self):
        for _ in range(40):
            self.file_("424B5")
        self.assertTrue(self.line("🧨").endswith("…"))
        self.assertLessEqual(len(self.line("🧨")), W.LINE_MAX)

    def test_split_when_too_long(self):
        with mock.patch.dict(os.environ, {"US_WATCHLIST": "my:FAKE1,FAKE2"}), contextlib.redirect_stdout(io.StringIO()):
            short, long = W.attach("본문", self.dir, DAY), W.attach("가" * 4000, self.dir, DAY)
        self.assertEqual(len(short), 1)
        self.assertTrue(short[0].startswith("본문\n\n👜"))
        self.assertEqual((len(long), long[0]), (2, "가" * 4000))


class Leak(Data):
    """공개 로그 · 파일로 종목이 나가지 않는다."""
    RAW = "my:FAKE1,FAKE2,FAKEF,FAKE9"

    def attach(self, raw=RAW):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"US_WATCHLIST": raw}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return W.attach("본문", self.dir, DAY), out.getvalue()

    def test_log_has_count_only(self):
        got, log = self.attach()
        self.assertIn("FAKE1", got[0])
        self.assertEqual(log, "보유 점검: 4종목\n")

    def test_risky_shape_is_not_in_log(self):
        got, log = self.attach("FAKE1")
        self.assertIn("공개 로그", got[0])
        self.assertEqual(log, "보유 점검: 1종목\n")

    def test_every_source_broken(self):
        """자료가 없거나 깨져도 알림은 가고, 로그에는 종목이 없다."""
        for how in ("없음", "깨짐", "표 없음"):
            with self.subTest(how):
                bad = Path(tempfile.mkdtemp(dir=TMP))
                for n in ("us_ohlcv.db", "us_seed.db", "us_fundamentals.db", "us_events.db"):
                    if how == "깨짐":
                        (bad / n).write_bytes(b"FAKE1 " * 999)
                    elif how == "표 없음":
                        sqlite3.connect(bad / n).close()
                with mock.patch.object(W, "RANKS_CSV", bad / "x.csv"), mock.patch.object(self, "dir", bad):
                    got, log = self.attach()
                self.assertIn("확인 실패", got[0])
                self.assertNotIn("FAKE", log)
                if how == "없음":
                    self.assertEqual(list(bad.iterdir()), [])                  # 읽기 전용으로 연다 — 빈 DB 를 만들지 않는다
                self.assertTrue(got[0].startswith("본문\n\n"))

    def test_one_source_broken_keeps_the_rest(self):
        self.led.close()
        (self.dir / "us_events.db").unlink()
        got, _ = self.attach("my:FAKE1")
        self.assertIn("공시 확인 실패", got[0])
        self.assertIn("FAKE1 10위", got[0])

    def test_exception_text_is_hidden(self):
        for where in ("section", "watchlist"):
            with self.subTest(where), mock.patch.object(W, where, side_effect=ValueError("FAKE1 이 문제")):
                got, log = self.attach()
                self.assertNotIn("FAKE", log + got[0])
                self.assertIn("ValueError", log)
                self.assertIn("점검</b> 실패", got[0])

    def test_warning_survives_failure(self):
        with mock.patch.object(W, "section", side_effect=ValueError):
            self.assertIn("my:", self.attach("FAKE1")[0][0])

    def test_nothing_is_written(self):
        env = self.dir / "github_env"
        env.write_text("")
        self.file_("8-K", items="1.01")
        snap = lambda d: {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(d).rglob("*") if p.is_file()}
        a, b = snap(self.dir), snap(ROOT) if ROOT != REPO else None
        with mock.patch.dict(os.environ, {"GITHUB_ENV": str(env), "GITHUB_STEP_SUMMARY": str(env), "GITHUB_OUTPUT": str(env)}):
            self.attach()
        self.assertEqual(snap(self.dir), a)
        self.assertEqual(snap(ROOT) if ROOT != REPO else None, b)

    def test_refuses_on_runner(self):
        r = subprocess.run([sys.executable, str(ROOT / "us_watchlist.py")], capture_output=True, env={**os.environ, "GITHUB_ACTIONS": "true", "US_WATCHLIST": self.RAW, "US_DATA_DIR": str(self.dir)})
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn(b"FAKE", r.stdout + r.stderr)

    def test_local_file(self):
        p = self.dir / "list.txt"
        p.write_text("FAKE1\nFAKE2\n", encoding="utf-8")
        with mock.patch.object(W, "LOCAL", p):
            self.assertEqual(W.watchlist(), (["FAKE1", "FAKE2"], 0, False))
            with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                self.assertEqual(W.watchlist(), ([], 0, False))

    def test_local_file_name_is_ignored_by_git(self):
        r = subprocess.run(["git", "check-ignore", "-q", "_t_us_watchlist.txt"], cwd=REPO)
        self.assertEqual(r.returncode, 0)
        r = subprocess.run(["git", "ls-files", "*_t_us_watchlist*"], cwd=REPO, capture_output=True)
        self.assertEqual(r.stdout, b"")

    def test_source_has_no_mask_or_network(self):
        code = re.sub(r'""".*?"""', "", (ROOT / "us_watchlist.py").read_text(encoding="utf-8"), flags=re.S)
        self.assertNotRegex(code, r"add-mask|requests|urllib|yfinance|GITHUB_ENV|open\([^)]*[\"'][wax]")


class Whole(unittest.TestCase):
    """us_notify_test.main() 을 끝까지 — 합성 시세 270일, 텔레그램은 가짜."""
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(dir=TMP))
        cls.db, cls.days = Q.synth(cls.dir)
        with contextlib.closing(sqlite3.connect(cls.db)) as con:
            con.executemany("INSERT INTO daily_ohlcv VALUES ('FAKE1',?,3,3,1)", [(d,) for d in cls.days])      # 5달러 미만 = 순위 밖
            con.commit()
        cls.before = unhooked()
        cls.want = cls.go(cls, cls.before, None)                               # 넣기 전 코드가 보낸 글 · 로그

    def go(self, mod, watch, reply=(True, 200, "{}"), argv=(), force="1"):
        sent, out = [], io.StringIO()

        class Reply:
            ok, status_code, text = reply

        def post(url, json=None, **k):
            sent.append(json["text"])
            return Reply
        env = {"US_WATCHLIST": watch, "TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c", "TELEGRAM_FORCE": force, "GITHUB_ENV": "", "RUN_SRC": "", "US_SESSION_DATE": "20261225"}
        if watch is None:
            env.pop("US_WATCHLIST")
        with mock.patch.multiple(mod, OHLCV_DB=self.db, SEED_DB=self.dir / "no.db", DATA_DIR=self.dir, index_dates_for=lambda p: set(self.days)), \
                mock.patch.object(W, "LOCAL", self.dir / "none.txt"), mock.patch.dict(os.environ, env), mock.patch("requests.post", post), \
                mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            if watch is None:
                os.environ.pop("US_WATCHLIST", None)
            mod.main()
        return sent, out.getvalue()

    def test_empty_is_byte_identical(self):
        """목록이 없거나 비어 있으면(Secret 미등록 = 빈 문자열) 보낸 글도 로그도 넣기 전과 같다."""
        self.assertEqual(len(self.want[0]), 1)
        for watch in (None, ""):
            self.assertEqual(self.go(N, watch), self.want, repr(watch))
        for watch in ("  \n", "my:", ","):
            with mock.patch.object(W, "LOCAL", self.dir / "none.txt"), mock.patch.dict(os.environ, {"US_WATCHLIST": watch}), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual((W.attach("본문", self.dir, "20261218"), out.getvalue()), (["본문"], ""), repr(watch))

    def test_section_reaches_telegram_not_the_log(self):
        want, log0 = self.want
        got, log = self.go(N, "my:FAKE1,FAKE2")
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].startswith(want[0] + "\n\n👜"))                 # 원래 메시지는 그대로, 맨 아래에만
        self.assertIn("FAKE1 순위 대상 아님 3.00", got[0])
        self.assertNotIn("FAKE", log)
        self.assertEqual(log.replace("보유 점검: 2종목\n", ""), log0)

    def test_telegram_refuses(self):
        got, log = self.go(N, "my:FAKE1", reply=(False, 400, '{"description":"Bad Request: message is too long"}'))
        self.assertIn("FAKE1", got[0])
        self.assertNotIn("FAKE", log)

    def test_dry_run_does_not_show(self):
        got, log = self.go(N, "my:FAKE1", argv=("--dry-run",))
        self.assertEqual((got, "FAKE" in log), ([], False))

    def test_day_without_quotes(self):
        """순위를 안 보내는 날의 알림은 그대로다."""
        self.assertEqual(self.go(N, "my:FAKE1", force=""), self.go(self.before, None, force=""))

    def test_partial_day(self):
        part = lambda: ("⚠️ 부분 수집", self.days[-1], True)
        with mock.patch.object(N, "build_message", part), mock.patch.object(self.before, "build_message", part):
            got = self.go(N, "my:FAKE1")
            self.assertEqual(got, self.go(self.before, None))
        self.assertEqual(got[0], ["⚠️ 부분 수집 <i>(수동 실행 · 재전송)</i>"])

    def test_module_missing(self):
        with mock.patch.dict(sys.modules, {"us_watchlist": None}):
            got, log = self.go(N, "my:FAKE1")
        self.assertEqual(got, self.want[0])
        self.assertIn("::warning::보유 점검 실패", log)


class Hook(unittest.TestCase):
    def test_small(self):
        added = [x for x in DIFF.decode("utf-8").split("\n") if x.startswith("+") and not x.startswith("+++")]
        self.assertLessEqual(len(added), 9)                                    # 알림 8줄 + 워크플로 1줄

    def test_secret_goes_to_one_step_only(self):
        y = (ROOT / ".github/workflows/collect-data.yml").read_text(encoding="utf-8")
        self.assertEqual(y.count("secrets.US_WATCHLIST"), 1)
        step = next(s for s in re.split(r"\n      - ", y) if "secrets.US_WATCHLIST" in s)
        self.assertIn("run: python us_notify_test.py", step)


if __name__ == "__main__":
    unittest.main()
