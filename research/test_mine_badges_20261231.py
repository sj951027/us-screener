# -*- coding: utf-8 -*-
"""v59 통합 회귀 시험 — 지뢰 배지(us_mine_badges) · 424B5 본문(us_offer_docs) · 수집기와 알림의 연결. 네트워크 0 · 운영 DB 0.
앞 두 초안의 시험(research/m4_ledger_consumer_20261229/test_mine_badges.py · research/m4_424b5_stage2_20261231/test_stage2.py)을 옮기고 CIK 매칭 · 채권 제외 결정 · 알림 연결 · us_mines.json 을 더했다.
사용: python test_mine_badges_20261231.py [시험 묶음 …]"""
import collections
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import re
import runpy
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(HERE)]
import test_event_ledger_20261229 as E         # noqa: E402 — World · started(가짜 SEC 로 수집기를 하루씩 돌린다)
import test_missing_bars_20261226 as Q         # noqa: E402 — synth · message(합성 시세로 순위 메시지를 끝까지 만든다)
import us_event_ledger_collector as L          # noqa: E402
import us_integrity                            # noqa: E402
import us_ledger_guard                         # noqa: E402
import us_mine_badges as B                     # noqa: E402
import us_notify_test as N                     # noqa: E402
import us_offer_docs as S                      # noqa: E402

RANKS = {"AAA": 1, "BBB": 50, "CCC": 201, "BRK-B": 3}
MSG = ["✅ 수집·기록 점검 이상 없음", "1. AAA"]        # 원장이 없을 때의 알림 — 여기에 lines() 를 더한 것이 최종 문구다


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="mine_"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db, self.n, self.runs = self.dir / "us_events.db", 0, 0

    def make(self):
        con = self.open()
        con.executescript("BEGIN;" + ";".join(L.TABLES + [s + ";" for s in L.lock_ddl()]) + "COMMIT;")
        return con

    def open(self):
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("PRAGMA synchronous=OFF")          # 시험용 파일 — 디스크를 기다리지 않는다
        return con

    def run_(self, settled, rows=(), changes=(), session=None, mode="live"):
        """실행 한 번. rows = [(양식, 접수일, {칸})] → 접수번호 목록."""
        con = self.open() if self.db.exists() else self.make()
        con.execute("BEGIN")
        self.runs += 1
        rid, ts, accs = f"R{self.runs:04d}", f"2027-01-01T00:{self.runs // 60:02d}:{self.runs % 60:02d}Z", []
        for form, filed, k in rows:
            self.n += 1
            acc = k.get("acc") or f"{self.n:010d}-26-{self.n:06d}"
            accs.append(acc)
            con.execute("INSERT INTO event_ledger (accession_no, cik, event_type, form, tickers, ticker_map_date, filing_date, item_codes, report_date, primary_doc, first_seen_at, seen_mode, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (acc, k.get("cik", 1), L.FORM_TYPE[form], form, k.get("tk", "AAA"), k.get("map"), filed, k.get("items", ""), k.get("period"), k.get("doc", "a.htm"), ts, k.get("mode", mode), rid))
        for acc, field, new in changes:
            con.execute("INSERT INTO ledger_change VALUES (?,?,?,?,?,?,?)", (acc, 1, field, None, new, ts, rid))
        con.execute("INSERT INTO ledger_run VALUES (?,?,?,'ok',NULL,1,1,1,NULL,?,'{}',0,0,'{}')", (rid, session or f"S{self.runs}", ts, settled))
        con.execute("COMMIT")
        con.close()
        return accs

    def load(self, ranks=RANKS, session=None):
        r = B.load(self.db, ranks, session)
        self.assertEqual(r["status"], "ok", r)
        return r

    def kinds(self, symbol="AAA", **k):
        return [(b["kind"], b["level"]) for b in self.load(**k)["badges"].get(symbol, [])]

    def news(self):
        return [(b["symbol"], b["kind"], b["why"]) for b in self.load()["news"]]


class NoLedger(Base):
    """원장이 없거나 깨져도 0-diff · 무중단."""
    def same_as_before(self, status):
        page = self.dir / "page.json"
        page.write_text("그대로", encoding="utf-8")
        before = {p.name: p.read_bytes() for p in self.dir.iterdir() if p.is_file()}
        with contextlib.redirect_stdout(io.StringIO()):
            r = B.load(self.db, RANKS, "S1")
            self.assertEqual(r["status"], status, r)
            self.assertEqual(MSG + B.lines(r, RANKS), MSG)
            self.assertFalse(B.write_json(r, page))
            self.assertEqual(B.main([str(self.db), str(self.dir / "none.csv"), "--json", str(page)]), 0)
        self.assertEqual({p.name: p.read_bytes() for p in self.dir.iterdir() if p.is_file()}, before, "폴더의 파일이 바뀌었다")

    def quiet(self, ranks=RANKS):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            r = B.load(self.db, ranks)
        self.assertIn("::warning::", out.getvalue())          # 문구는 그대로여도 로그에는 남는다
        return r

    def test_any_damaged_page(self):
        """한 쪽만 깨져도 배지를 내지 않는다 — 질의가 그 쪽을 안 읽으면 quick_check 만이 잡는다."""
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"items": "4.02"})])
        good = self.db.read_bytes()
        size = int.from_bytes(good[16:18], "big")
        for i in range(1, len(good) // size):
            self.db.write_bytes(good[: i * size] + b"\xff" * size + good[(i + 1) * size:])
            self.assertEqual(self.quiet()["status"], "broken", f"{i + 1}쪽")

    def filled(self):
        self.run_("2026-12-28", [("424B5", "2026-12-28", {"cik": i, "tk": f"T{i}"}) for i in range(1, 1500)])

    def test_absent(self):
        self.same_as_before("absent")

    def test_folder_in_its_place(self):
        self.db.mkdir()
        self.same_as_before("absent")

    def test_zero_bytes(self):
        self.db.write_bytes(b"")
        self.same_as_before("broken")

    def test_not_a_database(self):
        self.db.write_bytes(b"<html>blocked</html>" * 500)
        self.same_as_before("broken")

    def test_truncated(self):
        self.filled()
        self.db.write_bytes(self.db.read_bytes()[: self.db.stat().st_size // 2])
        self.same_as_before("broken")

    def test_damaged_middle(self):
        self.filled()
        b = bytearray(self.db.read_bytes())
        b[len(b) // 4: len(b) * 3 // 4] = b"\xff" * (len(b) * 3 // 4 - len(b) // 4)
        self.db.write_bytes(b)
        self.same_as_before("broken")

    def test_no_runs_yet(self):
        self.make().close()
        self.same_as_before("empty")

    def test_table_missing(self):
        self.filled()
        con = sqlite3.connect(self.db)
        con.execute("DROP TABLE ledger_change")
        con.close()
        self.same_as_before("broken")

    def test_column_renamed(self):
        con = sqlite3.connect(self.db)
        con.executescript("CREATE TABLE ledger_run (run_id, session_date, settled_date); INSERT INTO ledger_run VALUES ('R','S1','2026-12-28'); CREATE TABLE event_ledger (accession_no); CREATE TABLE ledger_change (x)")
        con.close()
        self.same_as_before("broken")

    def test_bad_settled_date(self):
        con = sqlite3.connect(self.db)
        con.executescript("CREATE TABLE ledger_run (run_id, session_date, settled_date); INSERT INTO ledger_run VALUES ('R','S1','이상')")
        con.close()
        self.same_as_before("broken")

    def test_killed_mid_write(self):
        """쓰다가 죽은 파일(되감을 저널이 남음)은 읽기 전용으로 되감을 수 없다 — 반쪽 자료를 쓰지 않는다."""
        self.filled()
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("PRAGMA cache_size=1")
        con.execute("BEGIN IMMEDIATE")
        con.executemany("INSERT INTO ledger_cik VALUES (?,'2027-01-01T00:00:00Z','X')", [(i,) for i in range(1, 40000)])
        dead = self.dir / "dead"
        dead.mkdir()
        for p in list(self.dir.glob("us_events.db*")):
            shutil.copyfile(p, dead / p.name)
        con.execute("ROLLBACK")
        con.close()
        self.assertTrue((dead / "us_events.db-journal").stat().st_size > 0)
        self.dir, self.db = dead, dead / "us_events.db"
        self.same_as_before("broken")

    def test_locked_by_writer(self):
        self.filled()
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute("BEGIN EXCLUSIVE")
        real = sqlite3.connect
        try:
            with mock.patch.object(B.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.05})):
                self.assertEqual(self.quiet()["status"], "broken")
        finally:
            con.execute("ROLLBACK")
            con.close()

    def test_time_limit(self):
        self.filled()
        with mock.patch.object(B, "TIME_LIMIT_S", -1), mock.patch.object(B, "build", lambda con, *a: con.execute("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT MAX(i) FROM n").fetchone()):
            self.assertIn("interrupted", self.quiet()["why"])

    def test_bug_in_consumer_stays_inside(self):
        self.filled()
        with mock.patch.object(B, "make_badge", side_effect=RuntimeError("x")):
            self.assertEqual(self.quiet({})["status"], "broken")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(B.lines({"status": "ok"}, RANKS), [])
            self.assertFalse(B.write_json({"status": "ok"}, self.dir / "x.json"))
            self.assertEqual(B.lines(None, RANKS), [])

    def test_no_ranks_no_lines(self):
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"items": "4.02"})])
        page = self.dir / "page.json"
        page.write_text("그대로", encoding="utf-8")
        self.assertEqual(B.lines(self.load(ranks={}), {}), [])
        with contextlib.redirect_stdout(io.StringIO()):
            B.main([str(self.db), str(self.dir / "none.csv"), "--json", str(page)])
        self.assertEqual(page.read_text(encoding="utf-8"), "그대로")


class ReadOnly(Base):
    def test_ledger_untouched_and_cannot_be_written(self):
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"items": "4.02"})])
        h = hashlib.sha256(self.db.read_bytes()).digest()
        self.load()
        con = B.open_ro(self.db)
        with self.assertRaises(sqlite3.OperationalError):
            con.execute("DELETE FROM fetch_queue")
        con.close()
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).digest(), h)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["us_events.db"])

    def test_no_network_modules(self):
        src = (ROOT / "us_mine_badges.py").read_text(encoding="utf-8")
        for w in ("import requests", "urllib.request", "http.client", "import socket", "us_event_ledger_collector as"):
            self.assertNotIn(w, src)

    def test_collector_still_records_these_forms(self):
        """원장이 담는 양식이 바뀌면 여기서 드러난다."""
        self.assertEqual({f for f, t in L.FORM_TYPE.items() if t == "LATE" and not f.endswith("/A")}, set(B.LATE))
        self.assertEqual([L.FORM_TYPE[f] for f in ("424B5", "S-3", "S-3ASR", "10-K", "10-Q", "10-K/A", "10-Q/A")], ["OFFER", "SHELF", "SHELF", "OTHER", "OTHER", "OTHER", "OTHER"])
        self.assertFalse({"20-F", "10-KT", "10-QT"} & set(L.FORM_TYPE), "20-F 가 원장에 들어오면 NT 20-F 도 닫을 수 있다")


class Item402(Base):
    def test_new(self):
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"items": "2.02, 4.02,9.01"}), ("8-K", "2026-12-28", {"cik": 2, "tk": "BBB", "items": "2.02,14.02,4.01"})])
        self.assertEqual((self.kinds(), self.kinds("BBB"), self.news()), ([("402", "alert")], [], [("AAA", "402", "new")]))

    def test_amendment_joins_original(self):
        self.run_("2026-12-01", [("8-K", "2026-12-01", {"items": "4.02"})])
        self.run_("2026-12-08", [("8-K/A", "2026-12-08", {"items": "4.02"})])
        b, = self.load()["badges"]["AAA"]
        self.assertEqual((b["n"], b["filed"], b["last"], self.news()), (2, "2026-12-01", "2026-12-08", []))

    def test_amendment_alone_and_second_original(self):
        self.run_("2026-12-01", [("8-K/A", "2026-12-01", {"items": "4.02"})])
        self.assertEqual(self.news(), [("AAA", "402", "new")])
        self.run_("2026-12-08", [("8-K", "2026-12-08", {"items": "4.02"})])
        self.assertEqual((len(self.kinds()), self.news()), (2, [("AAA", "402", "new")]))

    def test_restated_report_is_noted_not_lowered(self):
        self.run_("2026-12-15", [("8-K", "2026-12-01", {"items": "4.02"}), ("10-Q/A", "2026-11-30", {}), ("10-Q/A", "2026-12-10", {})])
        b, = self.load()["badges"]["AAA"]
        self.assertEqual((b["restated"], b["level"]), ("2026-12-10", "alert"))

    def test_expires(self):
        self.run_("2026-06-01", [("8-K", "2026-06-01", {"items": "4.02"})])
        self.run_("2026-11-28")
        self.assertEqual(len(self.kinds()), 1)
        self.run_("2026-11-29")
        self.assertEqual(self.kinds(), [])

    def test_item_added_later_by_sec(self):
        acc, = self.run_("2026-12-01", [("8-K", "2026-12-01", {"items": "8.01"})], mode="baseline")
        self.assertEqual(self.kinds(), [])
        self.run_("2026-12-02", changes=[(acc, "item_codes", "4.02,8.01")])
        self.assertEqual((self.kinds(), self.news()), ([("402", "alert")], [("AAA", "402", "new")]))
        self.run_("2026-12-03", changes=[(acc, "item_codes", "8.01")])
        self.assertEqual(self.kinds(), [])

    def test_date_and_form_changed_by_sec(self):
        a, b = self.run_("2026-12-01", [("8-K", "2026-12-01", {"items": "4.02"}), ("NT 10-Q", "2026-12-01", {"period": "2026-09-30"})])
        self.run_("2026-12-03", changes=[(a, "filing_date", "2026-12-02"), (b, "form", "NT 10-K")])
        self.assertEqual([(x["kind"], x["form"], x["filed"]) for x in self.load()["badges"]["AAA"]], [("402", "8-K", "2026-12-02"), ("LATE", "NT 10-K", "2026-12-01")])

    def test_late_amendment(self):
        """원본의 보일 기간이 끝난 뒤 180일 안의 정정본이 새 사건으로 되살아나지 않는다. 181일째 정정은 새 사건이다."""
        self.run_("2026-01-05", [("8-K", "2026-01-05", {"items": "4.02"})])
        self.run_("2026-07-04", [("8-K/A", "2026-06-30", {"items": "4.02"})])
        self.assertEqual(len(self.kinds()), 1)
        for d in ("2026-07-05", "2026-07-12", "2026-12-20"):
            self.run_(d)
            self.assertEqual(self.kinds(), [], d)
        self.run_("2026-07-06", [("8-K", "2026-01-05", {"cik": 2, "tk": "BBB", "items": "4.02"}), ("8-K/A", "2026-07-05", {"cik": 2, "tk": "BBB", "items": "4.02"})])
        self.assertEqual([b["n"] for b in B.load(self.db, RANKS)["badges"].get("BBB", [])], [1])


class Late(Base):
    NT = ("NT 10-Q", "2026-11-10", {"period": "2026-09-30"})      # 연장기한 11-15(일) → 11-16(월)

    def test_watch_then_overdue_once(self):
        self.run_("2026-11-10", [self.NT])
        self.assertEqual((self.kinds(), self.news()), ([("LATE", "watch")], [("AAA", "LATE", "new")]))
        self.run_("2026-11-16")
        self.assertEqual((self.kinds(), self.news()), ([("LATE", "watch")], []))
        self.run_("2026-11-17")
        self.assertEqual((self.kinds(), self.news()), ([("LATE", "alert")], [("AAA", "LATE", "overdue")]))
        r = self.load()
        self.assertRegex(B.lines(r, RANKS)[0], r"지연 연장기한 넘김 .*>AAA</a>\(10-Q\)$")
        self.assertIn("연장기한 넘김(7일째)", r["badges"]["AAA"][0]["text"])
        self.run_("2026-11-18")
        self.assertEqual((self.kinds(), self.news()), ([("LATE", "alert")], []))

    def test_closed_by_matching_report(self):
        self.run_("2026-11-10", [self.NT])
        self.run_("2026-11-16", [("10-Q", "2026-11-16", {"period": "2026-10-03"})])      # 52주 회계연도 — 기간 말이 며칠 다르다
        self.assertEqual((self.kinds(), self.news()), ([], []))

    def test_baseline_nt_is_told_when_overdue(self):
        self.run_("2026-11-10", [self.NT], mode="baseline")
        self.assertEqual(self.news(), [])
        self.run_("2026-11-17")
        self.assertEqual(self.news(), [("AAA", "LATE", "overdue")])

    def test_nt_filed_before_the_deadline(self):
        """연장은 원래 마감일부터 센다 — 11-02 에 낸 NT(기간 10-04)의 마감은 11-13(40일) 또는 11-18(45일)이다."""
        self.assertEqual(B.due(B.day("2026-11-02"), 5, B.day("2026-10-04"), "10-Q").isoformat(), "2026-11-18")
        self.assertEqual(B.due(B.day("2026-11-02"), 5).isoformat(), "2026-11-09")
        self.run_("2026-11-02", [("NT 10-Q", "2026-11-02", {"period": "2026-10-04"})])
        self.run_("2026-11-18")
        self.assertEqual((self.kinds(), self.news()), ([("LATE", "watch")], []))

    def test_original_came_before_nt(self):
        """원본 10-Q 를 낸 뒤 NT 를 낸 회사(실측 2건) — 앞의 원본이 아니라 뒤의 정정본이 닫는다."""
        self.run_("2026-11-10", [("10-Q", "2026-11-09", {"period": "2026-09-30"}), self.NT])
        self.assertEqual((self.kinds(), self.news()), ([("LATE", "watch")], [("AAA", "LATE", "new")]))
        self.run_("2026-11-13", [("10-Q/A", "2026-11-13", {"period": "2026-09-30"})])
        self.assertEqual(self.kinds(), [])

    def test_not_closed_by_others(self):
        for form, filed, period in (("10-Q", "2026-11-12", "2026-06-30"), ("10-Q/A", "2026-11-12", "2026-09-30"), ("10-K", "2026-11-12", "2026-09-30"), ("10-Q", "2026-11-09", "2026-09-30"), ("10-Q", "2026-11-12", None)):
            self.setUp()
            self.run_("2026-11-10", [self.NT])
            self.run_("2026-11-12", [(form, filed, {"period": period})])
            self.assertEqual(self.kinds(), [("LATE", "watch")], (form, filed, period))

    def test_wrong_period_on_nt(self):
        """대상 기간 칸에 접수일을 적은 NT(실측 6%) — 접수일 20 ~ 135일 앞에 끝난 기간의 보고서로 닫는다."""
        self.run_("2026-11-10", [("NT 10-Q", "2026-11-10", {"period": "2026-11-10"})])
        self.run_("2026-11-12", [("10-Q", "2026-11-12", {"period": "2026-03-31"})])
        self.assertEqual(len(self.kinds()), 1)
        self.run_("2026-11-13", [("10-Q", "2026-11-13", {"period": "2026-09-30"})])
        self.assertEqual(self.kinds(), [])

    def test_vanished_report_reopens(self):
        self.run_("2026-11-10", [self.NT])
        acc, = self.run_("2026-11-12", [("10-Q", "2026-11-12", {"period": "2026-09-30"})])
        self.assertEqual(self.kinds(), [])
        self.run_("2026-11-13", changes=[(acc, "vanished", None)])
        self.assertEqual(len(self.kinds()), 1)

    def test_amendment_and_duplicate(self):
        self.run_("2026-11-10", [self.NT])
        self.run_("2026-11-12", [("NT 10-Q/A", "2026-11-12", {"period": "2026-09-30"}), self.NT])
        b, = self.load()["badges"]["AAA"]
        self.assertEqual((b["n"], b["due"], self.news()), (3, "2026-11-16", []))      # 연장기한은 처음 것 기준

    def test_next_quarter_is_new_case(self):
        self.run_("2026-08-12", [("NT 10-Q", "2026-08-12", {"period": "2026-06-30"})])
        self.run_("2026-11-09")                                        # 앞 분기 것은 이미 연장기한을 넘겼다
        self.run_("2026-11-10", [self.NT])
        self.assertEqual((len(self.kinds()), self.news()), (2, [("AAA", "LATE", "new")]))

    def test_first_seen_already_closed_or_overdue(self):
        self.run_("2026-11-10", [self.NT, ("10-Q", "2026-11-10", {"period": "2026-09-30"})])
        self.assertEqual((self.kinds(), self.news()), ([], []))
        self.run_("2026-12-28", [("NT 10-Q", "2026-11-10", {"cik": 2, "tk": "BBB", "period": "2026-09-30", "mode": "lagged"})])
        self.assertEqual(self.news(), [("BBB", "LATE", "new")])      # 한 번만

    def test_20f_cannot_be_closed(self):
        self.run_("2026-05-01", [("NT 20-F", "2026-05-01", {"period": "2025-12-31"})])
        self.run_("2026-05-31")
        b, = self.load()["badges"]["AAA"]
        self.assertEqual((b["level"], "overdue" in b), ("watch", False))
        self.run_("2026-06-01")
        self.assertEqual(self.kinds(), [])

    def test_10k_grace(self):
        self.assertEqual(B.due(B.day("2026-03-31"), 15).isoformat(), "2026-04-15")
        self.assertEqual(B.due(B.day("2026-04-03"), 15).isoformat(), "2026-04-20")      # 4-18 토 → 월


class Offer(Base):
    def test_grouped_counted_expired(self):
        self.run_("2026-12-10", [("424B5", "2026-12-10", {}), ("424B5", "2026-12-10", {})])
        self.assertEqual([b["n_new"] for b in self.load()["news"]], [2])
        self.assertTrue(B.lines(self.load(), RANKS)[0].endswith("AAA 2건"))
        self.run_("2026-12-18", [("424B5", "2026-12-18", {})])
        b, = self.load()["badges"]["AAA"]
        self.assertEqual((b["n"], b["level"], self.load()["news"][0]["n_new"]), (3, "info", 1))
        self.run_("2026-12-21")
        self.assertEqual(self.load()["badges"]["AAA"][0]["n"], 1)      # 12-10 것은 10일이 지나 빠진다
        self.run_("2026-12-29")
        self.assertEqual(self.kinds(), [])

    def test_rank_limit_only_in_lines(self):
        self.run_("2026-12-28", [("424B5", "2026-12-28", {}), ("424B5", "2026-12-28", {"cik": 3, "tk": "CCC"}), ("424B5", "2026-12-28", {"cik": 9, "tk": "OTC"})])
        r = self.load()
        self.assertEqual(sorted(r["badges"]), ["AAA", "CCC"])
        self.assertEqual(B.lines(r, RANKS), ["📄 증권 발행 설명서(424B5, 상위 200 · 채권/증자 미구분): AAA"])

    def test_shelf_never_in_lines(self):
        self.run_("2026-12-28", [("S-3ASR", "2026-12-28", {}), ("S-3/A", "2026-12-28", {"cik": 2, "tk": "BBB"})])
        r = self.load()
        self.assertEqual((self.kinds(), self.kinds("BBB"), B.lines(r, RANKS)), ([("SHELF", "info")], [], []))


class Runs(Base):
    ROW = [("8-K", "2026-12-28", {"items": "4.02"})]

    def test_baseline_and_backfill_are_not_news(self):
        for mode, n in (("baseline", 0), ("backfill", 0), ("live", 1), ("lagged", 1)):
            with self.subTest(mode):
                self.setUp()
                self.run_("2026-12-28", self.ROW, mode=mode)
                self.assertEqual((len(self.kinds()), len(self.news())), (1, n))

    def test_told_once(self):
        self.run_("2026-12-28", self.ROW)
        self.run_("2026-12-29")
        self.assertEqual((len(self.kinds()), self.news()), (1, []))

    def test_second_run_of_same_session_keeps_news(self):
        self.run_("2026-12-28", self.ROW, session="20261228")
        self.run_("2026-12-28", session="20261228")
        self.assertEqual(len(self.news()), 1)

    def test_ledger_did_not_run_today(self):
        self.run_("2026-12-28", self.ROW, session="20261228")
        r = B.load(self.db, RANKS, "20261229")
        self.assertEqual((r["status"], r["news"], B.lines(r, RANKS), B.write_json(r, self.dir / "x.json")), ("stale", [], [], False))

    def test_vanished_and_back(self):
        acc, = self.run_("2026-12-28", self.ROW)
        self.run_("2026-12-29", changes=[(acc, "vanished", None)])
        self.assertEqual(self.kinds(), [])
        self.run_("2026-12-30", changes=[(acc, "reappeared", "2026-12-28")])
        self.assertEqual((len(self.kinds()), self.news()), (1, []))

    def test_tickers(self):
        self.run_("2026-12-01", [("8-K", "2026-12-01", {"cik": 7, "tk": "BRK.B,BRK.A", "items": "4.02"}), ("8-K", "2026-12-01", {"cik": 8, "tk": "OLD", "items": "4.02"}), ("8-K", "2026-12-01", {"cik": 9, "tk": None, "items": "4.02"})])
        self.assertEqual(sorted(self.load()["badges"]), ["BRK-B"])
        self.assertEqual(self.load(ranks={"BRK-B": 9, "BRK-A": 2})["news"][0]["symbol"], "BRK-A")      # 순위가 가장 높은 코드로 알린다
        self.run_("2026-12-02", [("4", "2026-12-02", {"cik": 8, "tk": "BBB"})])      # 코드가 바뀐 회사 — 가장 늦게 본 행의 코드를 쓴다
        self.assertEqual(sorted(self.load()["badges"]), ["BBB", "BRK-B"])

    def test_one_company_with_two_ciks(self):
        """개편으로 CIK 가 둘인 회사 — 같은 접수번호는 한 번만. 옛 CIK 에만 있는 공시는 남는다."""
        both = [("8-K", "2026-12-28", {"cik": c, "acc": "0000000001-26-000001", "items": "4.02", "map": m}) for c, m in ((1, "2026-12-15"), (2, "2026-12-22"))]
        self.run_("2026-12-28", both + [("NT 10-K", "2026-12-28", {"cik": 1, "map": "2026-12-15", "period": "2026-09-30"})])
        r = self.load()
        self.assertEqual([(b["kind"], "/data/2/" in b["docs"][0]) for b in r["badges"]["AAA"]], [("402", True), ("LATE", False)])
        self.assertEqual(B.lines(r, RANKS)[0].count("AAA"), 2)


class Output(Base):
    def test_links_are_newest(self):
        accs = self.run_("2026-12-28", [("424B5", f"2026-12-2{i}", {"doc": f"d{i}.htm"}) for i in range(4, 8)])
        b, = self.load()["badges"]["AAA"]
        self.assertEqual((len(b["docs"]), b["docs"][-1]), (3, f"https://www.sec.gov/Archives/edgar/data/1/{accs[-1].replace('-', '')}/d7.htm"))

    def test_lines(self):
        many = {f"T{i:02d}": i for i in range(1, 12)}
        self.run_("2026-12-28", [("NT 10-K", "2026-12-28", {"cik": i, "tk": t, "period": "2026-09-30"}) for t, i in many.items()] + [("8-K", "2026-12-28", {"cik": 99, "tk": "A<B", "items": "4.02", "doc": 'x"><b>.htm'})])
        text, = B.lines(self.load(ranks={**many, "A<B": 12}), {**many, "A<B": 12})
        self.assertIn(">A&lt;B</a>", text)
        self.assertNotIn("<b>", text)
        self.assertEqual(text.count("(10-K)"), B.SHOW_MAX)
        self.assertTrue(text.endswith(" 외 3"))
        self.assertIn("https://www.sec.gov/Archives/edgar/data/1/", text)

    def test_json_is_stable_and_atomic(self):
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"items": "4.02"}), ("424B5", "2026-12-28", {"cik": 2, "tk": "BBB"})])
        p = self.dir / "mines.json"
        self.assertTrue(B.write_json(self.load(), p))
        self.assertFalse(B.write_json(self.load(), p))      # 같은 내용이면 쓰지 않는다 → 페이지 커밋이 생기지 않는다
        j = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual((j["as_of"], j["records_from"], sorted(j["badges"])), ("2026-12-28", "2026-12-28", ["AAA", "BBB"]))
        self.assertIn("안전하다는 뜻이 아니다", j["note"])
        self.assertEqual(sorted(x.name for x in self.dir.iterdir()), ["mines.json", "us_events.db"])
        p.write_bytes(b"\xff\xfe bad")
        self.assertTrue(B.write_json(self.load(), p))        # 읽을 수 없는 옛 파일도 갈아 끼운다
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(B.os, "replace", side_effect=OSError("disk")):
            (old := p.read_bytes(), self.run_("2026-12-29"))
            self.assertFalse(B.write_json(self.load(), p))
        self.assertEqual((p.read_bytes(), list(self.dir.glob("*.tmp"))), (old, []))

    def test_ranks_file(self):
        p = self.dir / "r.csv"
        p.write_text("rank,symbol\n1,AAA\n2,BRK.B\n", encoding="utf-8-sig")
        self.assertEqual(B.read_ranks(p), {"AAA": 1, "BRK-B": 2})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(B.read_ranks(self.dir / "none.csv"), {})


MON, TUE_RUN, WED_RUN, THU_RUN, FRI_RUN = E.MON, E.TUE_RUN, E.WED_RUN, E.THU_RUN, "2027-01-01 03:45"
FILLER = "<p>" + "This prospectus supplement describes the terms of the offering and other matters. " * 80 + "</p>"
DOCS = {
    "debt": "<p>$500,000,000</p><p>5.250% Senior Notes due 2036</p>",
    "common": "<p>12,500,000 Shares</p><p>Common Stock</p><p>We are offering 12,500,000 shares of our common stock.</p>",
    "atm": "<p>Up to $150,000,000</p><p>Common Stock</p><p>We have entered into an at-the-market sales agreement with the agent.</p>",
    "preferred": "<p>4,000,000 Shares</p><p>6.50% Series A Cumulative Preferred Stock</p>",
}


def page(kind, pad=FILLER):
    return f"<html><head><title>424B5</title></head><body>{DOCS[kind]}{pad}</body></html>".encode()


def offer(w, n, day=MON, kind="debt", cik=1, body=None, **k):
    return w.file(cik, f"0000000099-26-{n:06d}", "424B5", day, xml=body if body is not None else page(kind), **k)


def kinds(w):
    return {a: json.loads(c)["kind"] for a, c in w.q("SELECT accession_no, content FROM event_text WHERE kind='sensor'")}


class Flow(unittest.TestCase):
    """대기열 → 받기 → 판정."""

    def test_four_kinds_stored_and_queue_emptied(self):
        w = E.started()
        w.day(MON)
        accs = {offer(w, i, kind=k): k for i, k in enumerate(DOCS, 1)}
        _, out, flag = w.run(TUE_RUN)
        self.assertEqual((kinds(w), flag, w.q("SELECT COUNT(*) FROM fetch_queue")), (accs, "", [(0,)]), out)
        self.assertEqual(w.q("SELECT kind, producer, producer_ver, source_doc, COUNT(*) FROM event_text GROUP BY 1,2,3,4"),
                         [("raw_snippet", "html_head", "1", "main.htm", 4), ("sensor", "rules_424b5", S.PRODUCER_VER, "main.htm", 4)])
        self.assertEqual(sum("000000009926" in p for p in w.xml_paths()), 4)
        dil = {a for a, c in w.q("SELECT accession_no, content FROM event_text WHERE kind='sensor'") if json.loads(c)["dilutive"]}
        self.assertEqual({accs[a] for a in dil}, {"common", "atm"})
        done, left, failed, note = w.q("SELECT done, left_cnt, failed, note FROM ledger_run_step WHERE step='mine_doc' ORDER BY run_id DESC LIMIT 1")[0]
        self.assertEqual((done, left, failed, json.loads(note)["requests"]), (4, 0, 0, 4))
        self.assertEqual(w.q("SELECT COUNT(*) FROM event_text t JOIN event_ledger e USING (accession_no) WHERE t.created_at < e.first_seen_at"), [(0,)])      # known_at 이 처음 본 시각보다 앞설 수 없다

    def test_reads_only_the_head(self):
        w = E.started()
        big = page("common") + b"<p>Senior Notes due 2040 " + b"x" * 5_000_000
        pulled = []

        class Reply(E.Reply):
            def iter_content(self, chunk_size):
                for b in super().iter_content(chunk_size):
                    pulled.append(len(b))
                    yield b
        acc = offer(w, 1, body=big)
        w.faults[f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm"] = [Reply(200, big)]
        w.day(MON)
        w.run(TUE_RUN)
        self.assertLessEqual(sum(pulled), S.HEAD + (1 << 14))
        meta = json.loads(w.q("SELECT meta FROM event_text WHERE kind='raw_snippet'")[0][0])
        self.assertEqual((meta["head_bytes"], meta["more"], meta["chars"] <= S.SNIPPET, kinds(w)[acc]), (S.HEAD, True, True, "common"))

    def test_exactly_128kb_is_not_more(self):
        for n, more in ((S.HEAD - 1, False), (S.HEAD, False), (S.HEAD + 1, True)):
            sec = mock.Mock(mono=lambda: 0.0)
            sec.get.return_value = E.Reply(200, b"a" * n)
            kind, body, got = S.get_head(sec, "/x")
            self.assertEqual((kind, len(body), got), ("ok", min(n, S.HEAD), more))

    def test_cut_inside_tag_or_character(self):
        body = page("debt", "") + "<p>가나다</p>".encode()
        for cut in range(len(body) - 14, len(body)):
            self.assertEqual(S.verdict(S.snippet(body[:cut]))["kind"], "debt")

    def test_outside_universe_is_not_fetched_until_it_enters(self):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1, cik=2, kind="atm")
        w.run(TUE_RUN)
        self.assertEqual((kinds(w), w.q("SELECT COUNT(*) FROM fetch_queue")), ({}, [(0,)]))
        o = sqlite3.connect(w.dir / "us_ohlcv.db")
        o.execute("INSERT INTO score_daily VALUES ('us_mus_v0','20261223','BBB')")
        o.commit()
        o.close()
        w.day("2026-12-29")
        w.run(WED_RUN)
        self.assertEqual(kinds(w), {acc: "atm"})

    def test_baseline_rows_are_filled_too(self):
        w = E.World()
        for d in ("2026-12-21", "2026-12-22", "2026-12-23"):
            w.day(d)
        acc = offer(w, 1, day="2026-12-22", kind="preferred")
        w.run("2026-12-24 03:45")
        self.assertEqual(kinds(w), {acc: "preferred"})

    def test_second_run_asks_nothing_again(self):
        w = E.started()
        w.day(MON)
        offer(w, 1)
        w.run(TUE_RUN)
        before = w.q("SELECT * FROM event_text")
        w.run("2026-12-29 09:00", "2026-12-29 03:01")
        self.assertEqual((w.q("SELECT * FROM event_text"), [p for p in w.xml_paths() if "000000009926" in p]), (before, []))

    def test_one_filing_in_two_companies_is_one_request(self):
        w = E.started(universe=("AAA", "BBB"))
        w.day(MON)
        offer(w, 1)
        offer(w, 1, cik=2)
        w.run(TUE_RUN)
        self.assertEqual((len(kinds(w)), sum("000000009926" in p for p in w.xml_paths())), (1, 1))

    def test_new_rules_rejudge_without_network(self):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1)
        w.run(TUE_RUN)
        w.day("2026-12-29")
        with mock.patch.object(S, "PRODUCER_VER", "v2"), mock.patch.object(S.R, "classify", lambda t, n=5000: ("other", True, "새 규칙")):
            w.run(WED_RUN)
        self.assertEqual([p for p in w.xml_paths() if "000000009926" in p], [])
        self.assertEqual(sorted(w.q("SELECT producer_ver, json_extract(content,'$.kind') FROM event_text WHERE kind='sensor'")), sorted([(S.PRODUCER_VER, "debt"), ("v2", "other")]))
        con = L.open_ro(w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual(B.offer_kind(con, acc), "other")                  # 배지는 가장 늦은 판정을 쓴다

    def test_rules_file_is_the_frozen_one(self):
        frozen = dict(reversed(x.split()) for x in (ROOT / "research/m4_8k_sensor_20261227/FROZEN.sha256").read_text().splitlines())
        self.assertTrue(frozen["rules_424b5.py"].startswith(S.RULES_SHA) and S.PRODUCER_VER.startswith(S.RULES_SHA))

    def test_empty_universe_adds_nothing_but_finishes_the_queue(self):
        w = E.started()
        w.day(MON)
        a = offer(w, 1)
        w.faults[f"/Archives/edgar/data/1/{a.replace('-', '')}/main.htm"] = [503, 503]
        w.run(TUE_RUN)
        w.day("2026-12-29")
        offer(w, 2, day="2026-12-29")
        with mock.patch.object(L, "load_universe", lambda p: set()):
            out = w.run(WED_RUN)[1]
        self.assertIn("유니버스가 비어", out)
        self.assertEqual(kinds(w), {a: "debt"})
        w.day("2026-12-30")
        w.run(THU_RUN)
        self.assertEqual(len(kinds(w)), 2)

    def test_new_text_version_is_fetched_and_judged_again(self):
        """글자 변환을 고치면 다시 받고, 다시 판정하고, 배지도 새 판정을 쓴다."""
        w = E.started()
        w.day(MON)
        acc = offer(w, 1, kind="common")
        with mock.patch.object(S, "html_to_text", lambda b: "5.00% Senior Notes due 2030"):
            w.run(TUE_RUN)
        self.assertEqual(kinds(w), {acc: "debt"})
        w.day("2026-12-29")
        with mock.patch.object(S, "TEXT_VER", "2"), mock.patch.object(S, "PRODUCER_VER", "규칙-t2"):
            w.run(WED_RUN)
        con = L.open_ro(w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual((B.offer_kind(con, acc), w.q("SELECT COUNT(*) FROM event_text")), ("common", [(4,)]))
        self.assertIn(f"-t{S.TEXT_VER}", S.PRODUCER_VER)

    def test_snippet_is_the_first_5000_characters(self):
        body = page("common", "".join(f"<p>line {i} of the offering terms</p>" for i in range(900)))
        self.assertEqual((S.SNIPPET, S.snippet(body)), (5000, S.html_to_text(body)[:5000]))

    def test_head_is_128kb(self):
        self.assertEqual(S.HEAD, 131072)


GAP = "<p>" + "The proceeds will be used for general corporate purposes and working capital. " * 12 + "</p>"


class Doubts(unittest.TestCase):
    """확신을 낮추는 장치 — 증자가 '확실한 채권'으로 묻히거나 남의 주식 매도가 '증자'로 올라가지 않게."""
    HTML = {
        "채권 뒤에 보통주도 판다": "<p>Senior Secured Notes due 2028</p>" + GAP + "<p>We are also offering 5,000,000 shares of our common stock.</p>",
        "보통주로 바뀌는 채권": "<p>$50,000,000</p><p>6.00% Senior Notes due 2029</p><p>The notes are convertible into shares of our common stock at $4.00 per share.</p>",
        "채권을 설명하는 회사의 ATM": "<p>We originate senior secured commercial mortgage loans and mortgage-backed bonds.</p>" + GAP + "<p>Up to $150,000,000</p><p>Common Stock</p><p>at-the-market offering</p>",
        "채권과 맞바꾸는 주식": "<p>Issued in exchange for 5.00% Senior Notes due 2027</p>" + GAP + "<p>4,500,000 Shares of Common Stock</p>",
        "우선주 ATM": "<p>Up to $50,000,000</p><p>6.50% Series B Cumulative Preferred Stock</p><p>at-the-market sales agreement. Our common stock is listed on the NYSE.</p>",
        "우선주와 보통주": "<p>2,000,000 Shares 6.00% Series A Cumulative Preferred Stock</p><p>15,000,000 Shares of Common Stock</p>",
        "보유자가 바꿀 수 있는 채권": "<p>$40,000,000</p><p>8.00% Senior Notes due 2027</p>" + GAP + "<p>The notes are convertible at the option of the holder into shares of our common stock.</p>",
        "신주인수권이 붙은 채권": "<p>$40,000,000</p><p>8.00% Senior Notes due 2027</p>" + GAP + "<p>We are also issuing warrants to purchase 5,000,000 shares of our common stock.</p>",
        "수수료로 주식을 주는 채권": "<p>$40,000,000</p><p>8.00% Senior Notes due 2027</p>" + GAP + "<p>We are issuing 2,000,000 shares of our common stock as a commitment fee.</p>",
        "전환하면 나올 주식": "<p>$40,000,000</p><p>8.00% Senior Notes due 2027</p>" + GAP + "<p>This prospectus also covers the shares of common stock issuable upon conversion of the notes.</p>",
        "줄이 끊긴 기존 주주 매도": "<p>Up to 3,966,300 Shares of Class A Common Stock</p><p>offered by the selling securityholders. We will not receive any of\nthe proceeds.</p>",
    }

    def test_each_is_unsure(self):
        for name, h in self.HTML.items():
            with self.subTest(name):
                text = S.snippet(f"<html><body>{h}{FILLER}</body></html>".encode())
                self.assertIs(S.R.classify(text)[1], True, "장치가 없어도 불확실이면 시험이 뜻이 없다")
                self.assertIs(S.verdict(text)["sure"], False)

    def test_plain_ones_stay_sure(self):
        for k in DOCS:
            self.assertEqual((S.verdict(S.snippet(page(k)))["kind"], S.verdict(S.snippet(page(k)))["sure"]), (k, True))
        coco = S.snippet(b"<html><body><p>5.0% Senior Notes due 2030</p><p>The notes are not convertible into shares of our common stock. Our common stock is listed on the NYSE.</p></body></html>")
        self.assertIsNone(S.doubts("debt", coco))
        for x in ("The notes will not be convertible into common stock.", "Issuance of Bearer Securities | 17 | Common Units | 19", "all of the issued and outstanding ordinary shares of the Bank"):
            self.assertIsNone(S.doubts("debt", "5.0% Senior Notes due 2030. " + x), x)

    def test_from_document_to_line(self):
        w = E.started()
        w.day(MON)
        offer(w, 1, body=f"<html><body>{self.HTML['채권 뒤에 보통주도 판다']}{FILLER}</body></html>".encode())
        offer(w, 2)
        w.run(TUE_RUN)
        ranks = {"AAA": 5}
        r = B.load(w.dir / "us_events.db", ranks)
        self.assertEqual(B.lines(r, ranks), ["📄 증권 발행 설명서(424B5, 상위 200): 채권(불확실) AAA"])


class Trouble(unittest.TestCase):
    """실패해도 목록 · Form 4 는 그대로, 잃는 것 없이 다음 실행이 잇는다."""

    def one(self, **k):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1, **k)
        return w, acc, f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm"

    def form4_ok(self, w):
        self.assertEqual(w.q("SELECT COUNT(*) FROM fetch_queue WHERE kind='form4_xml'"), [(0,)])
        self.assertGreater(w.q("SELECT COUNT(*) FROM form4_filing")[0][0], 0)

    def test_404_three_strikes(self):
        w, acc, path = self.one()
        w.xml.pop(acc)
        for i, d in enumerate((None, "2026-12-29", "2026-12-30", "2026-12-31")):
            if d:
                w.day(d)
            ok = offer(w, 10 + i, day=d or MON)                             # 다른 것은 잘 받아진다
            out = w.run((TUE_RUN, WED_RUN, THU_RUN, FRI_RUN)[i])[1]
            self.assertIn(ok, kinds(w), out)
        self.assertEqual(w.q("SELECT accession_no, attempts, status FROM fetch_queue"), [(acc, 3, "failed")])
        self.assertNotIn(path, w.xml_paths())                               # 네 번째 실행은 묻지 않는다
        self.form4_ok(w)

    def test_all_refused_is_a_wrong_address_rule(self):
        w = E.started()
        w.day(MON)
        for i in range(L.WRONG_URL_N):
            w.xml.pop(offer(w, i))
        out = w.run(TUE_RUN)[1]
        self.assertEqual(w.q("SELECT DISTINCT attempts, status FROM fetch_queue"), [(0, "pending")])
        self.assertIn("받기 거절 5", out)

    def test_403_stops_at_once_and_waits(self):
        w, acc, path = self.one()
        offer(w, 2)
        w.faults[path] = 403
        w.faults[path.replace("26000001", "26000002")] = 403
        out = w.run(TUE_RUN)[1]
        self.assertEqual(sum("000000009926" in p for p in w.xml_paths()), 1)
        self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(0, "pending")] * 2)
        self.assertIn("424B5 본문 요청을 막음", out)
        self.form4_ok(w)

    def test_429_stops_like_403(self):
        w, acc, path = self.one()
        offer(w, 2)
        w.faults[path] = w.faults[path.replace("26000001", "26000002")] = 429
        self.assertIn("멈춤 blocked", w.run(TUE_RUN)[1])
        self.assertEqual(sum("000000009926" in p for p in w.xml_paths()), 1)

    def test_broken_parser_burns_no_attempts_and_alerts(self):
        """해석기가 통째로 깨지면 문서를 포기하지 않는다 — 고치면 이어 받는다."""
        w = E.started()
        w.day(MON)
        for i in range(6):
            offer(w, i)
        with mock.patch.object(S, "html_to_text", side_effect=RuntimeError("해석기")):
            for d, r in ((None, TUE_RUN), ("2026-12-29", WED_RUN), ("2026-12-30", THU_RUN)):
                if d:
                    w.day(d)
                self.assertIn(E.FLAG, w.run(r)[2])
        self.assertEqual(w.q("SELECT DISTINCT attempts, status FROM fetch_queue"), [(0, "pending")])
        w.day("2026-12-31")
        w.run(FRI_RUN)
        self.assertEqual(len(kinds(w)), 6)

    def test_one_hanging_document_does_not_cost_the_rest(self):
        w = E.started()
        w.day(MON)
        accs = [offer(w, i) for i in range(1, 7)]
        slow = f"/Archives/edgar/data/1/{accs[0].replace('-', '')}/main.htm"

        def hang(path):
            if path == slow:
                w.mono += w.calls[-1][1]                                    # 요청에 준 시간 한도를 다 쓴다
                raise E.requests.ReadTimeout()
        w.on_xml = hang
        out = w.run(TUE_RUN)[1]
        self.assertEqual((set(kinds(w)), w.xml_paths().count(slow)), (set(accs[1:]), 2), out)

    def test_old_failure_gets_its_turn(self):
        """날마다 멈추는 새 문서가 하루 503 이던 옛 문서의 차례를 빼앗지 않는다."""
        w, acc, path = self.one()
        w.faults[path] = [503, 503]
        w.run(TUE_RUN)
        w.day("2026-12-29")
        bad = offer(w, 2, day="2026-12-29")
        w.faults[f"/Archives/edgar/data/1/{bad.replace('-', '')}/main.htm"] = 503
        order = [p for p in (w.run(WED_RUN), w)[1].xml_paths() if "000000009926" in p]
        self.assertEqual(kinds(w), {acc: "debt"})
        self.assertEqual(len(order), 3)
        w.day("2026-12-30")
        third = offer(w, 3, day="2026-12-30")
        w.run(THU_RUN)
        self.assertIn(third, kinds(w))

    def test_block_page_with_200(self):
        w, acc, path = self.one(body=b"<html>Your Request Originates from an Undeclared Automated Tool</html>")
        w.run(TUE_RUN)
        self.assertEqual((kinds(w), w.q("SELECT last_error LIKE '차단%' FROM fetch_queue")), ({}, [(1,)]))

    def test_one_blocked_document_does_not_starve_the_rest(self):
        w, acc, path = self.one()
        w.faults[path] = 403
        w.run(TUE_RUN)
        for d, r in (("2026-12-29", WED_RUN), ("2026-12-30", THU_RUN), ("2026-12-31", FRI_RUN)):
            w.day(d)
            ok = offer(w, int(d[-2:]), day=d)
            w.run(r)
            self.assertIn(ok, kinds(w))
        self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(3, "failed")])

    def test_skipped_when_form4_was_blocked(self):
        w, acc, path = self.one()
        w.faults["xml"] = 403
        w.run(TUE_RUN)
        self.assertNotIn(path, w.xml_paths())
        w.faults.clear()
        w.day("2026-12-29")
        w.run(WED_RUN)
        self.assertEqual(kinds(w), {acc: "debt"})                           # 하루 거른 것을 창으로 따라잡는다

    def test_empty_document(self):
        w, acc, _ = self.one(body=b"<html><body> </body></html>")
        out = w.run(TUE_RUN)[1]
        self.assertEqual(w.q("SELECT attempts, last_error FROM fetch_queue"), [(1, "해석 실패: ValueError: 글자가 없는 문서")])
        self.assertIn("해석 실패 1", out)

    def test_bad_name_makes_no_request(self):
        for doc in ("", "../../x.htm"):
            w, acc, _ = self.one(doc=doc)
            w.run(TUE_RUN)
            self.assertEqual((w.q("SELECT attempts FROM fetch_queue"), [p for p in w.xml_paths() if "000000009926" in p]), ([(1,)], []))

    def test_death_between_text_and_queue_leaves_both(self):
        w, acc, _ = self.one()
        real = json.dumps
        with mock.patch.object(S.json, "dumps", side_effect=lambda v, **k: (_ for _ in ()).throw(MemoryError("뜻밖")) if isinstance(v, dict) and "head_bytes" in v else real(v, **k)):
            w.run(TUE_RUN)
        self.assertEqual((w.q("SELECT COUNT(*) FROM event_text"), w.q("SELECT kind FROM fetch_queue")), ([(0,)], [("mine_doc",)]))

    def test_judge_crash_keeps_text_and_next_run_judges(self):
        w, acc, path = self.one()
        with mock.patch.object(S.R, "classify", side_effect=RuntimeError("규칙 오류")):
            _, out, flag = w.run(TUE_RUN)
        self.assertEqual((w.rc, E.FLAG in flag, w.q("SELECT kind FROM event_text")), (0, True, [("raw_snippet",)]))
        w.day("2026-12-29")
        w.run(WED_RUN)
        self.assertEqual((kinds(w), path in w.xml_paths()), ({acc: "debt"}, False))

    def test_missing_module_only_fails_this_step(self):
        w, acc, _ = self.one()
        with mock.patch.dict(sys.modules, {"us_offer_docs": None}):
            res, out, flag = w.run(TUE_RUN)
        self.assertEqual((w.rc, E.FLAG in flag, "424B5 본문 단계 실패" in out, res["weekly"] is None), (0, True, True, True))
        self.form4_ok(w)
        self.assertTrue(verify(L, w.dir))

    def test_time_budget(self):
        w = E.started()
        for i in range(5):
            offer(w, i)
        w.day(MON, n4=0)
        w.latency = 9.0
        with mock.patch.object(S, "BUDGET_S", 25):
            out = w.run(TUE_RUN)[1]
        self.assertIn("멈춤 budget", out)
        self.assertEqual((len(kinds(w)), w.q("SELECT COUNT(*) FROM fetch_queue")), (3, [(2,)]))
        w.latency = 0.0
        w.run("2026-12-29 09:00", "2026-12-29 03:01")
        self.assertEqual(len(kinds(w)), 5)

    def test_outside_the_window_gives_up(self):
        w, acc, path = self.one()
        w.faults[path] = 503
        w.run(TUE_RUN)
        self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(0, "pending")])
        w.day("2027-01-11")
        w.run("2027-01-12 03:45")
        self.assertEqual(w.q("SELECT status, last_error LIKE '기한 지남%' FROM fetch_queue"), [("failed", 1)])


class Overdue(unittest.TestCase):
    """밀린 424B5 본문이 Form 4 경고에 섞이지 않는다."""

    def three_runs(self, w, path):
        outs = []
        for i, d in enumerate((None, "2026-12-29", "2026-12-30")):
            if d:
                w.day(d)
            w.faults[path] = [503, 503]
            outs.append(w.run((TUE_RUN, WED_RUN, THU_RUN)[i])[1])
        return outs

    def test_mine_doc_is_told_apart(self):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1)
        outs = self.three_runs(w, f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm")
        self.assertEqual([("원문 대기열이 밀림" in x, "424B5 본문이 밀림" in x) for x in outs], [(False, False), (False, False), (False, True)])
        con = L.open_ro(w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual((L.queue_overdue(con), L.queue_overdue(con, "mine_doc")), (0, 1))

    def test_form4_still_warns_as_before(self):
        w = E.started()
        acc = w.file(1, "0000000001-26-000777", "4", MON)
        w.day(MON)
        outs = self.three_runs(w, f"/Archives/edgar/data/1/{acc.replace('-', '')}/form4.xml")
        self.assertEqual([("원문 대기열이 밀림" in x, "424B5 본문이 밀림" in x) for x in outs], [(False, False), (False, False), (True, False)])

    def test_notify_line(self):
        """알림(us_notify_test.ledger_health)은 고치지 않아도 기본값 덕에 Form 4 만 센다."""
        w = E.started()
        w.day(MON)
        acc = offer(w, 1)
        self.three_runs(w, f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm")
        with mock.patch.object(N, "DATA_DIR", w.dir), mock.patch.dict(os.environ, {"US_SESSION_DATE": "20261228"}):
            self.assertEqual(N.ledger_health()[1], [])


def verify(mod, d):
    with contextlib.redirect_stdout(io.StringIO()):
        return mod.verify(d)


class Schema(unittest.TestCase):
    """스키마 무변경 — 원장 점검 · 무결성 게이트가 424B5 본문까지 든 원장을 그대로 받아들인다."""

    def setUp(self):
        self.w = E.started()
        self.w.day(MON)
        for i, k in enumerate(DOCS, 1):
            offer(self.w, i, kind=k)
        self.w.run(TUE_RUN)

    def test_same_tables_locks_and_audit(self):
        con = L.open_ro(self.w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual(L.schema_of(con), L.expected_schema())      # schema_v1.sql 과 같은지는 test_event_ledger 가 본다
        self.assertEqual((L.audit(con), L.counts(con)["event_text"]), ([], 8))
        self.assertTrue(verify(L, self.w.dir))

    def test_goes_on_without_the_module(self):
        """2단계를 넣었다가 빼도 원장이 이어진다."""
        self.w.day("2026-12-29")
        offer(self.w, 9, day="2026-12-29")
        with mock.patch.dict(sys.modules, {"us_offer_docs": None}):
            self.assertTrue(self.w.run(WED_RUN)[0])
        self.assertTrue(verify(L, self.w.dir))

    def test_locks_hold_for_our_rows(self):
        con = sqlite3.connect(self.w.dir / "us_events.db")
        self.addCleanup(con.close)
        for sql in ("UPDATE event_text SET content='x'", "DELETE FROM event_text"):
            self.assertRaises(sqlite3.IntegrityError, con.execute, sql)

    def test_guard_and_integrity_gate(self):
        self.assertIsNone(us_ledger_guard.broken(self.w.dir / "us_events.db", {"us_events.db:event_text": 8}))
        self.assertIn("행 감소", us_ledger_guard.broken(self.w.dir / "us_events.db", {"us_events.db:event_text": 9}))
        self.assertIn("event_text", us_integrity.TABLES["us_events.db"])

    def test_other_databases_untouched(self):
        before = self.w.hashes()
        self.w.day("2026-12-29")
        offer(self.w, 9, day="2026-12-29")
        self.w.run(WED_RUN)
        self.assertEqual(self.w.hashes(), before)

    def test_as_a_script(self):
        """실제 실행은 `python us_event_ledger_collector.py` — __main__ 과 2단계가 부르는 us_event_ledger_collector 는 서로 다른 모듈 객체다."""
        w = self.w
        w.day("2026-12-29")
        acc = offer(w, 9, day="2026-12-29", kind="atm")
        w.built = E.et("2026-12-30 03:01")
        z = w.dir / "src.zip"
        L.fixture_zip(z, w.filers)
        w.payload = z.read_bytes()
        real_now = E.et(WED_RUN)
        sec_get = lambda self_, url, **k: w.get("https://sec.test" + url.split("www.sec.gov", 1)[1], **k)

        class Clock(E.dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return real_now.astimezone(tz)
        env = {"SEC_USER_AGENT": "test-agent", "US_DATA_DIR": str(w.dir), "RUNNER_TEMP": str(w.dir), "GITHUB_ENV": str(w.dir / "env2"), "US_SESSION_DATE": "20261229"}
        with mock.patch.dict(os.environ, env), mock.patch("requests.Session.get", sec_get), mock.patch.object(E.dt, "datetime", Clock), mock.patch.object(sys, "argv", ["x"]), \
                mock.patch.object(L, "REQ_GAP_S", 0), contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as done:
            runpy.run_path(L.__file__, run_name="__main__")
        self.assertEqual((done.exception.code, kinds(w).get(acc), (w.dir / "env2").exists()), (0, "atm", False), out.getvalue()[-2000:])


class Verdicts(Base):
    """판정 → 배지 문구."""

    def offers(self, rows, ranks=RANKS):
        """rows = [(종목, 판정 | None)] 을 한 실행에 넣는다. 판정 = (종류, 확신) 또는 글자 그대로의 content. → (결과, 알림 줄)"""
        self.run_("2026-12-28")
        accs = self.run_("2026-12-29", [("424B5", "2026-12-29", {"cik": 10 + i, "tk": t}) for i, (t, _) in enumerate(rows)], session="S2")
        con = self.open()
        for a, (_, v) in zip(accs, rows):
            if v is not None:
                self.sensor(con, a, v if isinstance(v, str) else json.dumps({"kind": v[0], "sure": v[1]}))
        con.close()
        r = self.load(ranks)
        return r, B.lines(r, ranks)

    @staticmethod
    def sensor(con, acc, content, ver="1", at="2027-01-01T01:00:00Z"):
        con.execute("INSERT INTO event_text (accession_no, kind, producer, producer_ver, source_doc, content, created_at, run_id) VALUES (?,'sensor','rules_424b5',?,'a.htm',?,?,'R0002')", (acc, ver, content, at))

    def level(self, r, t="AAA"):
        return r["badges"][t][0]["level"]

    def test_before_and_after(self):
        self.assertEqual(self.offers([("AAA", None), ("BBB", None)])[1], ["📄 증권 발행 설명서(424B5, 상위 200 · 채권/증자 미구분): AAA, BBB"])

    def test_each_kind(self):
        r, x = self.offers([("AAA", ("atm", True)), ("BBB", ("common", True)), ("BRK-B", ("preferred", True))])
        self.assertEqual(x, ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 BBB · ATM AAA · 우선주 BRK-B"])
        self.assertEqual([self.level(r, t) for t in ("AAA", "BBB", "BRK-B")], ["watch", "watch", "info"])
        self.assertEqual(r["badges"]["AAA"][0]["text"], "증권 발행 설명서(424B5) · ATM 1건")

    def test_debt_only_day_is_silent_but_in_json(self):
        r, x = self.offers([("AAA", ("debt", True)), ("BBB", ("debt", True))])
        self.assertEqual((x, self.level(r), r["badges"]["AAA"][0]["kinds"]), ([], "info", {"debt": 1}))

    def test_debt_is_left_out_of_a_mixed_day_and_unknown_is_kept(self):
        self.assertEqual(self.offers([("AAA", ("debt", True)), ("BBB", None), ("BRK-B", ("common", True))])[1], ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 BRK-B · 미구분 BBB"])

    def test_unsure_is_marked_and_never_dropped_or_raised(self):
        r, x = self.offers([("AAA", ("debt", False)), ("BBB", ("common", False)), ("BRK-B", ("other", False))])
        self.assertEqual(x, ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자(불확실) BBB · 채권(불확실) AAA · 미구분 BRK-B"])
        self.assertEqual([self.level(r, t) for t in ("AAA", "BBB")], ["info", "info"])

    def test_unreadable_verdict_is_unknown(self):
        for bad in ("", "{", "[]", "null", "7", '{"kind":"stock","sure":true}', '{"kind":null}', '{"kind":["debt"],"sure":true}', '{"kind":"debt?","sure":true}', '{"kind":"unknown","sure":true}'):
            with self.subTest(bad):
                self.setUp()
                self.assertEqual(self.offers([("AAA", bad)])[1], ["📄 증권 발행 설명서(424B5, 상위 200 · 채권/증자 미구분): AAA"])

    def test_one_company_many_filings(self):
        r, x = self.offers([("AAA", ("debt", True))])
        self.run_("2026-12-30", [("424B5", "2026-12-30", {"cik": 10}) for _ in range(3)], session="S3")
        con = self.open()
        for a, k in zip([a for (a,) in con.execute("SELECT accession_no FROM event_ledger WHERE filing_date='2026-12-30' ORDER BY 1")], ("common", "common", "debt")):
            self.sensor(con, a, json.dumps({"kind": k, "sure": True}))
        con.close()
        r = self.load()
        self.assertEqual(B.lines(r, RANKS), ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 AAA 2건"])
        self.assertEqual(r["badges"]["AAA"][0]["text"], "증권 발행 설명서(424B5) · 보통주 증자 2건 · 채권 2건")

    def test_latest_verdict_wins(self):
        self.run_("2026-12-28")
        acc, = self.run_("2026-12-29", [("424B5", "2026-12-29", {})])
        con = self.open()
        self.sensor(con, acc, '{"kind":"debt","sure":true}', "z", "2027-01-01T01:00:00Z")
        self.sensor(con, acc, '{"kind":"atm","sure":true}', "a", "2027-01-02T01:00:00Z")
        con.close()
        self.assertEqual(B.lines(self.load(), RANKS), ["📄 증권 발행 설명서(424B5, 상위 200): ATM AAA"])

    def test_other_producers_are_ignored_and_other_kinds_are_shown(self):
        r, x = self.offers([("AAA", ("resale", True)), ("BBB", ("convertible", True)), ("BRK-B", ("other", True))])
        self.assertEqual(x, ["📄 증권 발행 설명서(424B5, 상위 200): 전환사채 BBB · 기존 주주 매도 AAA · 신주인수권·유닛 BRK-B"])
        con = self.open()
        con.execute("INSERT INTO event_text (accession_no, kind, producer, producer_ver, source_doc, content, created_at, run_id) SELECT accession_no, kind, 'some-llm', '1', source_doc, '{\"kind\":\"debt\",\"sure\":true}', '2027-02-01T00:00:00Z', run_id FROM event_text")
        con.close()
        self.assertEqual(B.lines(self.load(), RANKS), x)

    def test_rank_limit_still_holds(self):
        self.assertEqual(self.offers([("CCC", ("common", True))])[1], [])

    def test_stage2_and_badges_agree_on_names(self):
        self.assertEqual((B.SENSOR, S.WINDOW_DAYS), (S.PRODUCER, B.KEEP_DAYS["OFFER"]))
        self.assertEqual(B.DILUTIVE, {k for k in B.OFFER_NAME if S.R.dilutive(k)})


# ── v59 에서 더한 것 ──────────────────────────────────────────────
def company_table(path, rows):
    """cik_ticker 만 든 us_fundamentals.db. rows = [(CIK, 종목, 갱신일[, 회사 이름])]"""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE cik_ticker (cik INTEGER NOT NULL, ticker TEXT NOT NULL, name TEXT, updated TEXT, PRIMARY KEY (cik, ticker))")
    con.executemany("INSERT INTO cik_ticker VALUES (?,?,?,?)", [(c, t, n[0] if n else f"Company{c} Inc", u) for c, t, u, *n in rows])
    con.commit()
    con.close()
    return path


class Cik(Base):
    """종목은 CIK 로 잇는다. 회사 표를 못 쓰면 원장의 티커."""

    def table(self, *rows):
        p = self.dir / "us_fundamentals.db"
        p.unlink(missing_ok=True)
        return company_table(p, rows)

    def both(self, ranks=RANKS):
        """→ (티커로 이은 종목, CIK 로 이은 종목)"""
        own = B.read_owners(self.dir / "us_fundamentals.db", ranks)
        a, b = B.load(self.db, ranks), B.load(self.db, ranks, None, own)
        self.assertEqual((a["status"], b["status"], a["by_cik"], b["by_cik"]), ("ok", "ok", False, True))
        return sorted(a["badges"]), sorted(b["badges"])

    def test_renamed_after_the_filing(self):
        """원장 행은 옛 코드인데 SEC 표와 순위는 새 코드 — 티커로는 빠지고 CIK 로는 붙는다."""
        self.run_("2026-12-01", [("8-K", "2026-12-01", {"cik": 8, "tk": "OLD", "items": "4.02"})])
        self.table((8, "OLD", "2026-12-08"), (8, "BBB", "2026-12-22"))
        self.assertEqual(self.both(), ([], ["BBB"]))

    def test_exchange_still_uses_the_old_code(self):
        """SEC 표가 먼저 새 코드로 바뀐 사이 — 순위는 아직 옛 코드."""
        self.run_("2026-12-28", [("424B5", "2026-12-28", {"cik": 8, "tk": "NEW"})])
        self.table((8, "BBB", "2026-12-15"), (8, "NEW", "2026-12-22"))
        self.assertEqual(self.both(), ([], ["BBB"]))

    def test_old_code_expires(self):
        """코드를 바꾼 회사 — 물려받은 곳이 없으면 옛 코드로는 마지막으로 확인된 날 + 30일까지만."""
        self.table((8, "BBB", "2026-10-01"), (8, "GONE", "2026-12-22"))
        for filed, got in (("2026-10-31", ["BBB"]), ("2026-11-01", [])):
            with self.subTest(filed):
                self.db.unlink(missing_ok=True)
                self.run_("2026-12-01", [("8-K", filed, {"cik": 8, "tk": "GONE", "items": "4.02"})])
                self.assertEqual(self.both()[1], got)

    def test_reused_code_does_not_inherit_a_strangers_filing(self):
        """회사 8 이 BBB 를 버리고 CCC 로, 남남인 회사 9 가 BBB 를 받았다. 8 의 공시는 순위가 더 나쁜 CCC 로만 나간다."""
        self.table((8, "BBB", "2026-12-08", "Alpha Corp"), (8, "CCC", "2026-12-22", "Alpha Corp"), (9, "BBB", "2026-12-22", "Beta Inc"))
        self.run_("2026-12-10", [("8-K", "2026-12-10", {"cik": 8, "tk": "CCC", "items": "4.02"})])
        r = B.load(self.db, RANKS, None, B.read_owners(self.dir / "us_fundamentals.db", RANKS))
        self.assertEqual((sorted(r["badges"]), [n["symbol"] for n in r["news"]]), (["CCC"], ["CCC"]))

    def test_code_of_a_vanished_company(self):
        """SEC 표에서 사라진 회사의 마지막 코드 — 남이 물려받으면 30일까지, 한 집안이거나 물려받은 곳이 없으면 끝없이."""
        heir = lambda name: (9, "BBB", "2026-12-22", name)
        rest = (5, "AAA", "2026-12-22", "Other")
        for name, rows, until in (("남", [heir("Beta Inc")], dt.date(2026, 10, 31)), ("한 집안", [heir("ALPHA Holdings, Inc.")], None), ("없음", [], None)):
            with self.subTest(name):
                self.table((8, "BBB", "2026-10-01", "Alpha Corp"), rest, *rows)
                self.assertEqual(B.read_owners(self.dir / "us_fundamentals.db", RANKS)[8], ("2026-10-01", {"BBB": until}))

    def test_same_house(self):
        for a, b, same in (("SYSCO CORP", "Sysco Holdings Corp", True), ("BROOKFIELD Corp /ON/", "Brookfield Corp Ltd.", True), ("Armada Acquisition Corp. II", "Evernorth Holdings Inc.", False),
                           ("First Bank", "First Solar", False), ("First Bank", "First Bank Holdings", True), ("", "", False), (None, "x", False)):
            self.assertEqual(B.same_house(a, b), same, (a, b))

    def test_two_ciks_one_symbol(self):
        """개편 — 두 CIK 에 실린 같은 접수번호는 한 번, 옛 CIK 에만 있는 공시는 남는다(SYY · BN 꼴)."""
        self.table((1, "AAA", "2026-12-15", "Sys Corp"), (2, "AAA", "2026-12-22", "Sys Holdings"))
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"cik": c, "acc": "0000000001-26-000001", "items": "4.02"}) for c in (1, 2)] + [("NT 10-K", "2026-12-28", {"cik": 1, "period": "2026-09-30"})])
        r = B.load(self.db, RANKS, None, B.read_owners(self.dir / "us_fundamentals.db", RANKS))
        self.assertEqual([(b["kind"], "/data/2/" in b["docs"][0]) for b in r["badges"]["AAA"]], [("402", True), ("LATE", False)])

    def test_two_ciks_share_one_of_two_symbols(self):
        """BEP 꼴 — 옛 CIK 는 BEP 와 채권 BEPJ, 새 CIK 는 BEP. 함께 실린 공시는 종목마다 배지 하나, 소식은 하나."""
        self.table((1, "BEP", "2026-12-15", "Brook LP"), (1, "BEPJ", "2026-12-22", "Brook LP"), (2, "BEP", "2026-12-22", "Brook Inc"))
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"cik": c, "acc": "0000000001-26-000001", "items": "4.02"}) for c in (1, 2)])
        for ranks in ({"BEP": 1, "BEPJ": 2}, {"BEP": 2, "BEPJ": 1}):
            with self.subTest(ranks):
                r = B.load(self.db, ranks, None, B.read_owners(self.dir / "us_fundamentals.db", ranks))
                self.assertEqual(({t: len(b) for t, b in r["badges"].items()}, len(r["news"])), ({"BEP": 1, "BEPJ": 1}, 1))

    def test_report_under_the_new_cik_closes_the_old_notice(self):
        """NT 는 옛 CIK, 밀린 10-Q 는 개편된 새 CIK — '연장기한 넘김'이라고 잘못 알리지 않는다."""
        self.table((1, "AAA", "2026-11-10", "Sys Corp"), (2, "AAA", "2026-12-22", "Sys Holdings"))
        self.run_("2026-11-10", [("NT 10-Q", "2026-11-10", {"cik": 1, "period": "2026-09-30"})])
        self.run_("2026-11-13", [("10-Q", "2026-11-13", {"cik": 2, "period": "2026-09-30"})])
        self.run_("2026-11-20")
        r = B.load(self.db, RANKS, None, B.read_owners(self.dir / "us_fundamentals.db", RANKS))
        self.assertEqual((r["badges"], r["news"]), ({}, []))

    def test_symbol_spelling_and_best_rank(self):
        self.table((7, "BRK.A", "2026-12-22"), (7, "BRK/B", "2026-12-22"))
        ranks = {"BRK-A": 2, "BRK-B": 9}
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"cik": 7, "tk": None, "items": "4.02"})])
        r = B.load(self.db, ranks, None, B.read_owners(self.dir / "us_fundamentals.db", ranks))
        self.assertEqual((sorted(r["badges"]), r["news"][0]["symbol"]), (["BRK-A", "BRK-B"], "BRK-A"))

    def test_same_answer_when_nothing_was_renamed(self):
        rows = [("8-K", "2026-12-28", {"cik": 1, "items": "4.02"}), ("424B5", "2026-12-28", {"cik": 2, "tk": "BBB"}), ("NT 10-Q", "2026-12-28", {"cik": 3, "tk": "CCC", "period": "2026-11-30"}), ("424B5", "2026-12-28", {"cik": 4, "tk": "ZZZ"})]
        self.run_("2026-12-28", rows)
        self.table((1, "AAA", "2026-12-22"), (2, "BBB", "2026-12-22"), (3, "CCC", "2026-12-22"), (4, "ZZZ", "2026-12-22"))
        own = B.read_owners(self.dir / "us_fundamentals.db", RANKS)
        a, b = B.load(self.db, RANKS), B.load(self.db, RANKS, None, own)
        self.assertTrue(B.write_json(a, self.dir / "a.json") and B.write_json(b, self.dir / "b.json"))
        self.assertEqual((B.lines(a, RANKS), (self.dir / "a.json").read_bytes()), (B.lines(b, RANKS), (self.dir / "b.json").read_bytes()))

    def test_unusable_table_falls_back_to_tickers(self):
        self.run_("2026-12-28", [("8-K", "2026-12-28", {"items": "4.02"})])
        want = B.lines(self.load(), RANKS)
        self.assertEqual(len(want), 1)
        for name, make in (("없음", lambda p: None), ("깨짐", lambda p: p.write_bytes(b"x" * 5000)), ("표 없음", lambda p: sqlite3.connect(p).close()), ("하나도 안 이어짐", lambda p: company_table(p, [(5, "QQQQ", "2026-12-22")]))):
            with self.subTest(name), contextlib.redirect_stdout(io.StringIO()) as out:
                p = self.dir / f"{len(name)}{name[:1]}.db"
                make(p)
                own = B.read_owners(p, RANKS)
                self.assertEqual((own, B.lines(B.load(self.db, RANKS, None, own), RANKS)), ({}, want))
                self.assertIn("::warning::", out.getvalue())

    def test_document_step_follows_the_cik_too(self):
        """원장 행의 티커가 유니버스에 없어도 CIK 가 이어지면 본문을 받는다."""
        w = E.World()
        w.fund("UPDATE cik_ticker SET ticker='OLD2' WHERE cik=2")
        for d in ("2026-12-21", "2026-12-22", "2026-12-23"):
            w.day(d)
        acc = offer(w, 1, day="2026-12-23", cik=2, kind="atm")
        w.run("2026-12-24 03:45")
        self.assertEqual((kinds(w), w.q("SELECT tickers FROM event_ledger WHERE accession_no=?", acc)), ({}, [("OLD2",)]))
        w.add_company(2, "BBB", "2026-12-29")
        o = sqlite3.connect(w.dir / "us_ohlcv.db")
        o.execute("INSERT INTO score_daily VALUES ('us_mus_v0','20261223','BBB')")
        o.commit()
        o.close()
        w.day(MON)
        w.run(TUE_RUN)
        self.assertEqual(kinds(w), {acc: "atm"})


class Wired(unittest.TestCase):
    """수집기 → 원장 → 알림 문구와 us_mines.json 까지. 결정(2026-12-31): 확실한 채권은 텔레그램에서 빼고 JSON 에는 남긴다."""

    def world(self, *docs, universe=("AAA", "BBB")):
        """docs = [(CIK, 종류 | 본문)] 을 월요일에 낸 세계를 한 번 돌린다."""
        w = E.started(universe=universe)
        o = sqlite3.connect(w.dir / "us_ohlcv.db")
        o.execute("ALTER TABLE score_daily ADD COLUMN rank INTEGER")
        o.execute("UPDATE score_daily SET rank=rowid")
        o.commit()
        o.close()
        w.day(MON)
        for i, (cik, d) in enumerate(docs, 1):
            offer(w, i, cik=cik, **({"kind": d} if d in DOCS else {"body": d}))
        self.out = w.run(TUE_RUN)[1]
        return w

    def tail(self, w, ranked=("AAA", "BBB"), session="20261228"):
        with mock.patch.object(N, "DATA_DIR", w.dir), mock.patch.object(N, "OHLCV_DB", w.dir / "us_ohlcv.db"), mock.patch.dict(os.environ, {"US_SESSION_DATE": session}), contextlib.redirect_stdout(io.StringIO()) as out:
            got = N.mine_lines(ranked)
        self.log = out.getvalue()
        return got

    def page(self, w):
        return json.loads((w.dir / "us_mines.json").read_text(encoding="utf-8"))["badges"]

    def test_sure_debt_is_silent_in_telegram_and_kept_in_json(self):
        w = self.world((1, "debt"))
        self.assertEqual(self.tail(w), [])
        b, = self.page(w)["AAA"]
        self.assertEqual((b["kind"], b["kinds"], b["level"], b["text"], len(b["docs"])), ("OFFER", {"debt": 1}, "info", "증권 발행 설명서(424B5) · 채권 1건", 1))
        self.assertEqual(kinds(w), {"0000000099-26-000001": "debt"})          # 판정 원본도 원장에 남는다
        self.assertIn("CIK 매칭", self.log)

    def test_debt_beside_common(self):
        w = self.world((1, "debt"), (2, "common"))
        self.assertEqual(self.tail(w), ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 BBB"])
        self.assertEqual({t: b[0]["kinds"] for t, b in self.page(w).items()}, {"AAA": {"debt": 1}, "BBB": {"common": 1}})

    def test_one_company_debt_and_atm(self):
        w = self.world((1, "debt"), (1, "atm"))
        self.assertEqual(self.tail(w), ["📄 증권 발행 설명서(424B5, 상위 200): ATM AAA"])
        self.assertEqual(self.page(w)["AAA"][0]["kinds"], {"debt": 1, "atm": 1})

    def test_doubtful_debt_is_not_hidden(self):
        body = f"<html><body>{Doubts.HTML['채권 뒤에 보통주도 판다']}{FILLER}</body></html>".encode()
        w = self.world((1, body))
        self.assertEqual(self.tail(w), ["📄 증권 발행 설명서(424B5, 상위 200): 채권(불확실) AAA"])
        self.assertEqual(self.page(w)["AAA"][0]["kinds"], {"debt?": 1})

    def test_unread_document_is_not_hidden(self):
        """본문을 못 받은 날은 채권인지 모르므로 '미구분'으로 알린다."""
        w = E.started()
        w.day(MON)
        a = offer(w, 1)
        w.faults[f"/Archives/edgar/data/1/{a.replace('-', '')}/main.htm"] = 503
        w.run(TUE_RUN)
        self.assertEqual(self.tail(w, ("AAA",)), ["📄 증권 발행 설명서(424B5, 상위 200 · 채권/증자 미구분): AAA"])

    def test_only_debt_is_quiet(self):
        self.assertEqual(B.QUIET, {"debt"})

    def test_no_change_without_ledger_or_news(self):
        w = self.world((1, "common"))
        self.assertEqual(self.tail(w, session="20261229"), [])                # 오늘 원장이 돌지 않았다
        (w.dir / "us_events.db").write_bytes(b"x" * 5000)
        self.assertEqual(self.tail(w), [])
        self.assertIn("::warning::", self.log)
        (w.dir / "us_events.db").unlink()
        self.assertEqual((self.tail(w), self.log), ([], ""))

    def test_missing_module_does_not_stop_the_notice(self):
        w = self.world((1, "common"))
        with mock.patch.dict(sys.modules, {"us_mine_badges": None}):
            self.assertEqual(self.tail(w), [])
        self.assertIn("::warning::지뢰 배지 실패(비치명)", self.log)

    def test_day_without_ranking_uses_the_stored_ranks(self):
        w = self.world((1, "common"))
        self.assertEqual(self.tail(w, None), ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 AAA"])
        src = (ROOT / "us_notify_test.py").read_text(encoding="utf-8")
        self.assertEqual((len(re.findall(r"\+ ledger_line\(\) \+ mine", src)), src.count("+ ledger_line()"), src.count("mine_lines(score.index)")), (3, 3, 1))      # 순위 없는 세 갈래 + 순위 메시지(문구 전체는 research/m4_integration_ready_20261231/p03_zero_diff.py 가 견줬다)

    def test_notice_on_a_day_without_quotes(self):
        """시세가 없는 날의 한 줄 알림 — 평일은 늘 보내고, 주말 세션은 새 공시가 있을 때만."""
        line = "📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 AAA"
        for kind, day, sent in (("common", 28, [True]), ("common", 26, [True]), ("debt", 28, [False]), ("debt", 26, [])):      # 12-28 월 · 12-26 토
            with self.subTest((kind, day)):
                w, out = self.world((1, kind)), []
                with mock.patch.object(N, "DATA_DIR", w.dir), mock.patch.object(N, "OHLCV_DB", w.dir / "us_ohlcv.db"), mock.patch.object(N, "build_message", lambda: ("순위", "20261223", False)), \
                        mock.patch.object(N, "index_dates_for", lambda p: []), mock.patch.object(N, "send", out.append), mock.patch("us_calendar.session_now", lambda: dt.datetime(2026, 12, day)), \
                        mock.patch.object(sys, "argv", ["x"]), mock.patch.dict(os.environ, {"US_SESSION_DATE": "20261228", "TELEGRAM_FORCE": ""}), contextlib.redirect_stdout(io.StringIO()):
                    N.main()
                self.assertEqual([x.endswith(line) for x in out], sent)
                self.assertFalse([x for x in out if "순위\n" in x])

    def test_in_the_daily_message(self):
        """순위 메시지 끝까지 — 배지 줄은 '매수신호 아님' 바로 앞에 들어가고, 원장이 없으면 나머지 문구는 그대로다."""
        w = self.world((1, "common"))
        w.fund("UPDATE cik_ticker SET ticker='S370' WHERE cik=1")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.dict(os.environ, {"US_SESSION_DATE": "20261228"}):
            db, dates = Q.synth(Path(td))
            a, _ = Q.message(db, dates, DATA_DIR=w.dir)
            (w.dir / "us_events.db").unlink()
            b, _ = Q.message(db, dates, DATA_DIR=w.dir)
        i = next(k for k, x in enumerate(a) if "매수신호 아님" in x and x.startswith("⚠️"))
        self.assertEqual(a[i - 3:i], ["", "📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 S370", ""])
        self.assertEqual(a[:i - 3] + a[i - 1:], b)

    def test_json_and_stored_ranks_use_the_latest_day_of_the_right_model(self):
        """종목코드가 바뀐 회사도 JSON 에 새 코드로 — 다른 모델과 옛 날짜의 순위는 섞이지 않는다."""
        w = self.world((1, "debt"))
        o = sqlite3.connect(w.dir / "us_ohlcv.db")
        o.execute("DELETE FROM score_daily")
        o.executemany("INSERT INTO score_daily (model, date, symbol, rank) VALUES (?,?,?,?)", [("us_mus_v0", "20261229", "NEWA", 7), ("us_mus_v0", "20261223", "AAA", 1), ("us_rvdtc_a", "20261230", "CCC", 2)])
        o.commit()
        o.close()
        self.assertEqual(B.ranks_from_db(w.dir / "us_ohlcv.db"), {"NEWA": 7})
        w.add_company(1, "NEWA", "2026-12-29")
        w.day("2026-12-29", cik=2)                                            # 이 회사의 새 공시는 없다 — 원장에는 옛 코드만 적혀 있다
        w.run(WED_RUN)
        self.assertEqual({t: b[0]["kinds"] for t, b in self.page(w).items()}, {"NEWA": {"debt": 1}})

    def test_blocked_at_424b5_stops_further_requests(self):
        w = E.started()
        w.day(MON)
        a = offer(w, 1)
        w.faults[f"/Archives/edgar/data/1/{a.replace('-', '')}/main.htm"] = 403
        out = w.run(TUE_RUN, with_index=True)[1]
        self.assertIn("일별 색인 대조 생략", out)
        self.assertFalse([p for _, p in w.requests if "master." in p])

    def test_no_time_left_skips_documents_and_json(self):
        """묶음과 Form 4 에 시간을 다 쓴 날 — 본문을 묻지 않고 배지 기록도 건너뛴다. 다음 실행이 잇는다."""
        w = self.world()
        (w.dir / "us_mines.json").unlink()
        w.day("2026-12-29")
        a = offer(w, 1, day="2026-12-29")
        with mock.patch.object(L, "STEP_LIMIT_S", 0):
            out = w.run(WED_RUN)[1]
        self.assertEqual((kinds(w), [p for p in w.xml_paths() if "000000009926" in p], (w.dir / "us_mines.json").exists()), ({}, [], False), out)
        w.day("2026-12-30")
        w.run(THU_RUN)
        self.assertEqual((kinds(w), (w.dir / "us_mines.json").exists()), ({a: "debt"}, True))

    def test_json_step_failure_is_contained(self):
        w = E.started()
        w.day(MON)
        with mock.patch.dict(sys.modules, {"us_mine_badges": None}):
            res, out, flag = w.run(TUE_RUN)
        self.assertEqual((w.rc, E.FLAG in flag, res["weekly"] is None, w.q("SELECT COUNT(*) FROM fetch_queue WHERE kind='form4_xml'")), (0, True, True, [(0,)]))
        self.assertIn("지뢰 배지 기록 실패", out)
        self.assertIn("💾 공시원장", out)

    def test_json_is_not_touched_when_ranks_are_unreadable(self):
        w = E.started()                                                       # 이 세계의 점수표에는 순위 칸이 없다
        w.day(MON)
        (w.dir / "us_mines.json").write_text("그대로", encoding="utf-8")
        self.assertEqual(w.run(TUE_RUN)[2], "")
        self.assertEqual((w.dir / "us_mines.json").read_text(encoding="utf-8"), "그대로")

    def test_dependency_is_pinned(self):
        self.assertRegex((ROOT / "requirements.txt").read_text(encoding="utf-8"), r"(?m)^beautifulsoup4==")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    unittest.main()
