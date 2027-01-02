"""등급 이력 정체 감지기(v61 초안) 시험 — 네트워크 0 · 정본 DB 불필요.

`python research/rating_changes_guard_20270102/test_rating_guard.py`
저장소에 아직 적용되지 않았으면 임시 폴더에 코드를 복사하고 같은 폴더의 apply.diff 를 입혀 시험한다. 이미 적용됐으면 저장소 코드를 그대로 시험한다.
"""
import atexit
import contextlib
import datetime as dt
import io
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]


def patched_root():
    if "RATING_LAG_MAX" in (REPO / "us_analyst_collector.py").read_text(encoding="utf-8"):
        return REPO
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="rating_guard_"))
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    (tmp / "research").mkdir()
    (tmp / "patch_note").mkdir()
    for f in [*REPO.glob("us_*.py"), *(REPO / "research").glob("test_*.py")]:
        # 줄 끝을 LF 로 맞춘다 — Windows 체크아웃이 CRLF 여도 같은 diff 가 붙게
        (tmp / f.relative_to(REPO)).write_bytes(f.read_bytes().replace(b"\r\n", b"\n"))
    diff = tmp / "apply.diff"
    diff.write_bytes((HERE / "apply.diff").read_bytes().replace(b"\r\n", b"\n"))
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    subprocess.run(["git", "apply", "--whitespace=nowarn", str(diff)], cwd=tmp, check=True)
    return tmp


ROOT = patched_root()
sys.path[:0] = [str(ROOT), str(ROOT / "research")]
import test_issue_fixes_20261226b as t26b  # noqa: E402
import test_issue_fixes_20261231 as t31  # noqa: E402
import us_analyst_collector as analyst  # noqa: E402
import us_notify_test as notify  # noqa: E402

NOW = dt.datetime(2027, 1, 5, 8, 35)
H0 = {"ok": 0, "fail": 0, "empty": 0, "stop": ""}


def db(*rows):
    con = sqlite3.connect(":memory:")
    analyst.apply_ddl(con)
    add(con, *rows)
    return con


def add(con, *rows):
    con.executemany("INSERT OR IGNORE INTO rating_changes (symbol, ts, firm) VALUES (?,?,'F')", rows)


class Check(unittest.TestCase):
    """rating_check — 수집 앞뒤의 DB 상태만으로 판정."""

    def go(self, first, then=(), session="20270104", h=H0, tail=""):
        con = db(*first)
        before = analyst.rating_mark(con, NOW)
        add(con, *then)
        return analyst.rating_check(con, before, session, h, tail, NOW)

    def test_normal_update(self):
        bad, line = self.go([("A", "2026-12-30T15:00:00")], [("A", "2027-01-04T14:00:00"), ("B", "2027-01-04T18:00:00"), ("B", "2026-12-31T10:00:00")],
                            h=H0 | {"ok": 300, "empty": 40, "fail": 2}, tail="2027-01-04T18:00:00")
        self.assertFalse(bad)
        for part in ("정상", "2027-01-04T18:00:00Z(0거래일 뒤처짐, 기준 11)", "더해진 행 3(종전 최신 뒤 3건/2종목)", "받은 종목 300(그중 빈 응답 40) · 실패 2", "이번 응답의 끝 2027-01-04T18:00:00Z"):
            self.assertIn(part, line)

    def test_zero_rows_stalled(self):
        """1월 4일 세션에 정본이 그대로라면 — 12-09 에서 16거래일."""
        bad, line = self.go([("A", "2026-12-09T19:29:03")], h=H0 | {"stop": "옛 자료를 주는 서버 — 이력 생략"}, tail="2026-11-12T18:17:25")
        self.assertTrue(bad)
        for part in ("⚠️ WARN 정체", "(16거래일 뒤처짐, 기준 11)", "이번 응답의 끝 2026-11-12T18:17:25Z", "더해진 행 0(종전 최신 뒤 0건/0종목)", "중단: 옛 자료를 주는 서버"):
            self.assertIn(part, line)

    def test_old_rows_only_is_not_an_update(self):
        """이슈 #3 의 핵심: 12-08 실행은 행이 310건 늘었지만 전부 11-12 이전이었다."""
        old = [("B", f"2026-{m:02d}-{d:02d}T12:00:00") for m in range(1, 11) for d in range(1, 29)]
        bad, line = self.go([("A", "2026-11-12T19:53:12")], old, session="20261207", h=H0 | {"ok": 300})
        self.assertTrue(bad)
        self.assertIn("더해진 행 280(종전 최신 뒤 0건/0종목 — 옛 날짜 보충뿐)", line)

    def test_old_rows_while_db_is_fresh_is_not_a_warning(self):
        bad, line = self.go([("A", "2027-01-04T10:00:00")], [("NEW", "2020-01-01T00:00:00")], h=H0 | {"ok": 1})
        self.assertFalse(bad)
        self.assertIn("옛 날짜 보충뿐", line)

    def test_max_moved_but_still_old(self):
        """12-22 실행: MAX 가 11-12 → 12-09 로 늘었다. 늘었다는 것만으로 정상이라고 하지 않는다 — 오래된 정도로 본다."""
        bad, line = self.go([("A", "2026-11-12T19:53:12")], [("A", "2026-12-09T19:29:03")], session="20261221")
        self.assertFalse(bad)                       # 8거래일 — 정상 구간에도 있던 폭
        self.assertIn("(8거래일 뒤처짐", line)
        self.assertTrue(self.go([("A", "2026-11-12T19:53:12")], [("A", "2026-12-09T19:29:03")], session="20261229")[0])   # 늘었어도 13거래일

    def test_boundary_and_holidays(self):
        """11-12 뒤 추수감사절(11-26)은 세지 않는다 — 11-30 이 11거래일째, 12-01 이 12거래일째."""
        one = [("A", "2026-11-12T19:53:12")]
        self.assertEqual([self.go(one, session=s)[0] for s in ("20261126", "20261130", "20261201")], [False, False, True])
        for s, n in (("20261112", 0), ("20261113", 1), ("20261114", 1), ("20261125", 9), ("20261126", 9), ("20261127", 10)):
            self.assertIn(f"({n}거래일 뒤처짐", self.go(one, session=s)[1], s)

    def test_future_row_does_not_hide_a_stall(self):
        bad, line = self.go([("A", "2026-11-12T19:53:12"), ("AMR", "2027-10-05T18:26:09")])
        self.assertTrue(bad)
        self.assertIn("2026-11-12T19:53:12Z", line)
        self.assertIn("(종전 최신 뒤 0건/0종목)", line)

    def test_event_after_the_session_is_zero_days_behind(self):
        """실행은 세션 다음 날 08:35 UTC 라 최신 이벤트가 세션 날짜보다 뒤일 수 있다."""
        self.assertIn("(0거래일 뒤처짐", self.go([("A", "2027-01-05T01:00:00")])[1])

    def test_first_run(self):
        bad, line = self.go([], h=H0 | {"ok": 3, "empty": 3})
        self.assertFalse(bad)
        self.assertIn("등급 이력이 아직 없음", line)
        bad, line = self.go([], [("A", "2027-01-04T18:00:00")], h=H0 | {"ok": 1})
        self.assertFalse(bad)
        self.assertIn("더해진 행 1(종전 최신 뒤 1건/1종목)", line)


class Run(unittest.TestCase):
    """run() 전체(가짜 야후). 틀은 v56 시험의 것 — DB 의 처음 MAX(ts) 는 2026-01-19."""
    session = dt.date.today().strftime("%Y%m%d")

    def line(self, log):
        got = [x for x in log.splitlines() if "[등급 이력 점검]" in x]
        self.assertEqual(len(got), 1)
        return got[0]

    def test_fresh_server(self):
        _, _, log = t31.Run().go(1, session=self.session)
        self.assertTrue(self.line(log).startswith("  [등급 이력 점검] 정상"))
        self.assertIn("/10종목)", self.line(log))

    def test_stale_server_skipped(self):
        out, asked, log = t31.Run().go(40, session=self.session)
        end = (dt.datetime.utcnow() - dt.timedelta(days=40)).strftime("%Y-%m-%d")
        self.assertEqual((asked, out["env"]), ([], ""))                 # v56 그대로: 순환 생략 · 실패 표시 없음
        self.assertTrue(self.line(log).startswith("::warning::[등급 이력 점검] ⚠️ WARN 정체"))
        self.assertIn(f"이번 응답의 끝 {end}", self.line(log))           # 저장하지 않은 확인 종목의 끝도 보인다
        self.assertIn("더해진 행 0(", self.line(log))

    def test_rows_grow_with_old_dates_only(self):
        """확인 종목 하나가 비어 v56 이 판단하지 않고 순환한 날 — 10종목이 2024-07-01 이벤트만 준다(DB 의 처음 최신보다 늘 앞)."""
        out, asked, log = t31.Run().go((dt.date.today() - dt.date(2024, 7, 1)).days, session=self.session, blank=("AAPL",))
        self.assertEqual((len(asked), out["new"]), (10, 10))
        self.assertIn("새 이력 10건", log)                               # 종전 요약 줄만 보면 늘어난 것처럼 보인다
        self.assertTrue(self.line(log).startswith("::warning::"))
        self.assertIn("더해진 행 10(종전 최신 뒤 0건/0종목 — 옛 날짜 보충뿐)", self.line(log))

    def test_blocked(self):
        _, _, log = t31.Run().go(40, session=self.session, blank=t31.SYMS)
        self.assertIn("중단: 시작 확인 종목 빈 응답", self.line(log))
        self.assertIn("이번 응답의 끝 확인 안 함", self.line(log))

    def test_tail_is_the_later_of_probes_and_history(self):
        """확인 종목과 순환 종목 중 더 늦은 쪽이 '이번 응답의 끝' 이다."""
        real = analyst.collect_history
        probe_day = (dt.datetime.utcnow() - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        for faked, want in (("2000-01-01T00:00:00", probe_day), ("2099-01-01T00:00:00", "2099-01-01")):
            with mock.patch.object(analyst, "collect_history", lambda *a, f=faked: real(*a) | {"last_ts": f}):
                _, _, log = t31.Run().go(1, session=self.session)
            self.assertIn(f"이번 응답의 끝 {want}", self.line(log))

    def test_failure_before_the_snapshot_does_not_lose_it(self):
        """수집 전 확인이 실패해도(예: ts 색인만 손상) 소급이 안 되는 추정치는 받는다."""
        with mock.patch.object(analyst, "rating_mark", side_effect=sqlite3.DatabaseError("malformed")):
            out, _, log = t31.Run().go(1)
        self.assertEqual(out["snap"], 15)
        self.assertEqual(self.line(log), "::warning::[등급 이력 점검] 점검 실패(비치명): DatabaseError: malformed")

    def test_failure_inside_the_check_does_not_break_the_run(self):
        with mock.patch.object(analyst, "rating_check", side_effect=sqlite3.OperationalError("boom")):
            out, _, log = t31.Run().go(1, session=self.session)
        self.assertEqual((out["new"], out["done"]), (10, 10))
        self.assertEqual(self.line(log), "::warning::[등급 이력 점검] 점검 실패(비치명): OperationalError: boom")
        self.assertIn("✅ 애널리스트", log)

    def bare(self, tmp):
        buf = io.StringIO()
        with mock.patch.multiple(analyst, DATA_DIR=tmp, DB=tmp / "us_analyst.db", OHLCV_DB=tmp / "us_ohlcv.db", PAUSE_SEC=0), \
                mock.patch.dict(os.environ, {"US_SESSION_DATE": self.session}), \
                mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=None)}), contextlib.redirect_stdout(buf):
            analyst.run()
        return buf.getvalue()

    def test_missing_db_is_a_first_run(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            self.assertIn("  [등급 이력 점검] 등급 이력이 아직 없음", self.bare(pathlib.Path(t)))

    def test_damaged_db_stops_loudly(self):
        """손상된 DB 를 '정상'으로 넘기지 않는다 — 예외로 스텝이 실패하고, 워크플로의 실패 알림 조건(steps.analyst.outcome)이 받는다."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            (pathlib.Path(t) / "us_analyst.db").write_bytes(b"not a database" * 500)
            with self.assertRaises(sqlite3.DatabaseError):
                self.bare(pathlib.Path(t))
        self.assertIn("steps.analyst.outcome == 'failure'", (REPO / ".github/workflows/collect-data.yml").read_text(encoding="utf-8"))


class Telegram(t26b.Base):
    """us_notify_test — 기존 '멈춘 표' 경로."""
    TD = pd.bdate_range("2026-11-02", "2027-02-26").strftime("%Y%m%d").tolist()

    def warn(self, last, td):
        fresh = {k: td[-1] for k in t26b.FRESH} | {k: f"{td[-1][:4]}-{td[-1][4:6]}-{td[-1][6:]}" for k in ("재무", "실적공표", "공시원장")} | {"내부자": "2026q4", "등급변경": last}
        self.build(fresh)
        with mock.patch.object(notify, "DATA_DIR", self.dir):
            return notify.stale_tables(td)[1]

    def test_same_limit_as_the_collector(self):
        rule = next(r for r in notify.STALE_RULES if r[0] == "등급변경")
        self.assertEqual((rule[3], rule[4] + rule[5]), ("session", analyst.RATING_LAG_MAX))

    def test_two_sessions_out_of_every_five(self):
        i = self.TD.index("20261112")
        days = [n for n in range(0, 30) if self.warn("2026-11-12T19:53:12", self.TD[:i + n + 1])]
        self.assertEqual(days, [12, 13, 17, 18, 22, 23, 27, 28])
        self.assertEqual(self.warn("2026-11-12T19:53:12", self.TD[:i + 13]), ["등급변경 최신 20261112 에서 12거래일째 그대로(기준 11)"])

    def test_replay_of_the_november_stall(self):
        """실제 실행 순서: 12-01 실행은 시세가 11-30 까지(11거래일), 그다음 12-03 실행은 12-02 까지(13거래일) — 12 를 건너뛰어도 바로 알린다."""
        td = [d for d in self.TD if d != "20261126"]
        self.assertEqual(self.warn("2026-11-12T19:53:12", [d for d in td if d <= "20261130"]), [])
        self.assertEqual(self.warn("2026-11-12T19:53:12", [d for d in td if d <= "20261202"]), ["등급변경 최신 20261112 에서 13거래일째 그대로(기준 11)"])

    def test_other_tables_still_alert_every_day(self):
        for n in range(2, 9):
            self.assertEqual(len(self.stale(옵션=t26b.TD[-1 - n])[1]), 1)

    def test_future_row_does_not_hide_a_stall(self):
        self.build(t26b.FRESH | {"등급변경": "2026-12-07T10:00:00"})          # 12-24 까지 평일 13일 — 아래에서 12일로 자른다
        with contextlib.closing(sqlite3.connect(self.dir / "us_analyst.db")) as c, c:
            c.execute("INSERT INTO rating_changes VALUES ('2999-01-01T00:00:00')")
        with mock.patch.object(notify, "DATA_DIR", self.dir):
            latest, _ = notify.stale_tables(t26b.TD)
        self.assertEqual(latest["등급변경"], "20261207")

    def test_missing_empty_and_damaged(self):
        self.build({k: v for k, v in t26b.FRESH.items() if k not in ("등급변경", "추정치")})
        with mock.patch.object(notify, "DATA_DIR", self.dir):
            self.assertEqual(notify.stale_tables(t26b.TD)[1], [])                 # DB 없음 = 최초 실행
        self.assertEqual(self.stale(등급변경=None)[1], ["등급변경 자료 없음(0행)"])
        self.build(t26b.FRESH)
        (self.dir / "us_analyst.db").write_bytes(b"not a database" * 100)
        with mock.patch.object(notify, "DATA_DIR", self.dir):
            warn = notify.stale_tables(t26b.TD)[1]
        self.assertTrue(any(w.startswith("등급변경 최신일 확인 실패") for w in warn))

    def test_health_line_shows_the_latest_event_date_every_day(self):
        line, warn = self.health("2026-12-09T19:29:03")                            # 11거래일(평일 기준) — 기준 안
        self.assertRegex(line, r"등급변경 1\(~12-09\)( |$)")
        self.assertEqual([w for w in warn if "등급변경" in w], [])

    def test_health_line_counts_the_days_while_the_warning_rests(self):
        line, warn = self.health("2026-12-02T19:29:03")                            # 16거래일 — 경고를 쉬는 날
        self.assertIn("등급변경 1(~12-02)⏸16거래일째", line)
        self.assertEqual([w for w in warn if "등급변경" in w], [])

    def health(self, last):
        self.build(t26b.FRESH | {"등급변경": last})
        with contextlib.closing(sqlite3.connect(self.dir / "us_ohlcv.db")) as c, c:
            c.execute("CREATE TABLE daily_ohlcv(symbol TEXT, date TEXT, close REAL)")
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,1)", [(f"S{i}", d) for d in t26b.TD for i in range(3)])
        with mock.patch.multiple(notify, DATA_DIR=self.dir, OHLCV_DB=self.dir / "us_ohlcv.db"):
            return notify.db_health()

    def test_top_line_does_not_say_all_clear_while_stalled(self):
        """경고를 쉬는 날에도 맨 위 줄이 '이상 없음'이라고 하지 않는다. 기준 안이면 종전 문구 그대로."""
        for line, want in (("🗄 등급변경 1(~12-02)⏸16거래일째", "✅ 수집·기록 점검 — 새 이상 없음(계속 멈춘 표는 아래 ⏸)"), ("🗄 등급변경 1(~12-24)", "✅ 수집·기록 점검 이상 없음")):
            self.assertEqual(self.message(line).splitlines()[0], want)

    def message(self, health):
        days = pd.bdate_range("2025-11-03", periods=262).strftime("%Y%m%d").tolist()
        with contextlib.closing(sqlite3.connect(self.dir / "us_ohlcv.db")) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS daily_ohlcv(symbol TEXT, date TEXT, close REAL, adj_close REAL, volume REAL)")
            c.execute("DELETE FROM daily_ohlcv")
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,1e6)", [(f"S{i}", d, 50 + i + k / 9, 50 + i + k / 9) for k, d in enumerate(days) for i in range(12)])
        with mock.patch.multiple(notify, DATA_DIR=self.dir, OHLCV_DB=self.dir / "us_ohlcv.db", SEED_DB=self.dir / "us_seed.db"), \
                mock.patch.object(notify, "db_health", return_value=(health, [])), mock.patch.object(notify, "industry_gaps", return_value=[]), \
                mock.patch.object(notify, "dropped_members", return_value=[]), contextlib.redirect_stdout(io.StringIO()):
            return notify.build_message()[0]


if __name__ == "__main__":
    unittest.main()
