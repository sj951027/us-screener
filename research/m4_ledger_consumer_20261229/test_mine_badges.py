# -*- coding: utf-8 -*-
"""draft_mine_badges.py 오프라인 시험 — 네트워크 0, 원장은 임시 폴더에 수집기의 실제 표 정의로 만든다. 실행: python test_mine_badges.py"""
import contextlib
import hashlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import draft_mine_badges as B                  # noqa: E402
import us_event_ledger_collector as L          # noqa: E402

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
        src = (HERE / "draft_mine_badges.py").read_text(encoding="utf-8")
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


if __name__ == "__main__":
    unittest.main(verbosity=1)
