"""v51 회귀 테스트 — 이슈 #10(시세 미수신을 휴장일로 읽던 것) · #3(등급 이력 수신 한계 줄). 네트워크 0.
옵션 수집기 쪽은 us_options_collector.py --self-test 의 v51 항목에 있다.
`python research/test_issue_fixes_20261226c.py`"""
import contextlib
import datetime as dt
import io
import os
import pathlib
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import us_analyst_collector as analyst  # noqa: E402
import us_calendar as cal  # noqa: E402
import us_market_series as market  # noqa: E402
import us_notify_test as notify  # noqa: E402
import us_options_collector as options  # noqa: E402
import us_price_repair as repair  # noqa: E402

IDX = ["0q", "+1q", "0y", "+1y"]


def settled(d8):
    return patch.object(cal, "last_complete_date", lambda: d8)


class Calendar(unittest.TestCase):
    def test_2026_2027_holidays(self):
        """거래소가 쉬는 날(2026 · 2027). 2027-06-19 · 12-25 는 토요일 → 앞 금요일, 07-04 는 일요일 → 뒤 월요일."""
        for y, want in {2026: "0101 0119 0216 0403 0525 0619 0703 0907 1126 1225", 2027: "0101 0118 0215 0326 0531 0618 0705 0906 1125 1224"}.items():
            self.assertEqual(sorted(d.strftime("%m%d") for d in cal.exchange_holidays(y)), want.split())

    def test_new_year_on_saturday_is_not_observed(self):
        self.assertTrue(cal.is_scheduled_session("20211231"))    # 2022-01-01 = 토 — 앞 금요일은 거래일이었다
        self.assertFalse(cal.is_scheduled_session("20230102"))   # 2023-01-01 = 일 → 월요일 휴장
        self.assertTrue(cal.is_scheduled_session("20210618"))    # 준틴스는 2022년부터

    def test_quotes_late(self):
        with settled("20261222"):
            self.assertTrue(cal.quotes_late("20261222", "20261221"))
            self.assertFalse(cal.quotes_late("20261222", "20261222"))   # 시세가 왔다
            self.assertFalse(cal.quotes_late("20261223", "20261222"))   # 아직 안 끝난 세션(장중 수동 실행)
            self.assertFalse(cal.quotes_late("20261222", None))
        with settled("20261222"), patch.dict(os.environ, {"US_SETTLED_DATE": "20261221"}):   # 잡이 16:30 ET 전에 시작했다
            self.assertFalse(cal.quotes_late("20261222", "20261221"))
        with settled("20261226"):
            self.assertFalse(cal.quotes_late("20261225", "20261224"))   # 성탄절
            self.assertFalse(cal.quotes_late("20261226", "20261224"))   # 토요일


class Notice(unittest.TestCase):
    def test_three_reasons(self):
        with settled("20261222"):
            m = notify.no_quote_notice("20261222", "20261221", {"20261218", "20261221"})
            self.assertTrue(m.startswith("⚠️") and "시세 미수신" in m and "휴장일" not in m)
            m = notify.no_quote_notice("20261222", "20261221", {"20261221", "20261222"})
            self.assertIn("시세 수집 실패", m)
            m = notify.no_quote_notice("20261223", "20261222", {"20261222"})
            self.assertIn("아직 끝나지 않은", m)
        with settled("20261225"):
            m = notify.no_quote_notice("20261225", "20261224", None)
            self.assertTrue(m.startswith("⏭") and "정기 휴장일" in m)
        self.assertNotRegex(m, "[<>&]")   # HTML 모드로 보낸다

    def test_earlier_session_also_missing(self):
        """휴장일·장중 실행이어도 그 앞 거래일이 비어 있으면 '정상'이라고 하지 않는다."""
        for session, latest, done, gap in (("20261225", "20261223", "20261225", "20261224"), ("20261223", "20261221", "20261222", "20261222")):
            with settled(done):
                m = notify.no_quote_notice(session, latest, {latest})
            self.assertTrue(m.startswith("⚠️") and gap in m and "정상" not in m)

    def test_manual_label_on_every_message(self):
        sent = []
        for src, partial, want in (("manual", True, "제목 <i>(수동 실행)</i>\n본문"), ("external-cron", True, "제목\n본문"), ("manual", False, "(수동 실행)</i>"), ("external-cron", False, "임시 휴장이면 정상")):
            with settled("20261222"), patch.dict(os.environ, {"RUN_SRC": src, "US_SESSION_DATE": "20261222", "TELEGRAM_FORCE": ""}), \
                    patch.object(notify, "build_message", lambda: ("제목\n본문", "20261221", partial)), patch.object(notify, "send", sent.append), \
                    patch.object(notify, "OHLCV_DB", pathlib.Path(__file__)), patch.object(notify, "index_dates_for", lambda p: {"20261221"}), \
                    patch.object(sys, "argv", ["x"]), contextlib.redirect_stdout(io.StringIO()):
                notify.main()
            self.assertTrue(sent[-1] == want if partial else sent[-1].endswith(want), sent[-1])


class Market(unittest.TestCase):
    def run_series(self, session, last):
        df = pd.DataFrame({"Close": [1.0]}, index=pd.to_datetime([last]))
        fake = types.SimpleNamespace(download=lambda *a, **k: df)
        buf = io.StringIO()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, settled(session), patch.dict(os.environ, {"US_SESSION_DATE": session}), \
                patch.dict(sys.modules, {"yfinance": fake}), patch.multiple(market, DATA_DIR=pathlib.Path(tmp), DB=pathlib.Path(tmp) / "m.db"), \
                patch.object(market.time, "sleep", lambda s: None), contextlib.redirect_stdout(buf):
            market.main()
        return buf.getvalue()

    def test_warning_only_when_session_bar_is_missing(self):
        self.assertIn("::warning::지수 미수신 — 세션 20261222", self.run_series("20261222", "20261221"))
        self.assertNotIn("지수 미수신", self.run_series("20261222", "20261222"))
        self.assertNotIn("지수 미수신", self.run_series("20261225", "20261224"))   # 휴장일


class Audit(unittest.TestCase):
    def audit(self, day, prev):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = pathlib.Path(tmp) / "us_ohlcv.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL)")
            con.executemany("INSERT INTO daily_ohlcv VALUES (?,?,1.0)", [(f"S{i}", prev) for i in range(100)] + [("S0", day), ("S1", day)])
            con.commit()
            con.close()
            import us_ohlcv_collector as ohlcv
            buf = io.StringIO()
            with patch.object(ohlcv, "OHLCV_DB", db), patch.object(sys, "argv", ["x", "--audit"]), contextlib.redirect_stdout(buf):
                repair.main()
            return buf.getvalue()

    def test_wording(self):
        self.assertIn("::warning::시세 점검 20261222: 2행 · 지수 봉도 없음", self.audit("20261222", "20261221"))
        self.assertIn("::notice::시세 점검 20261225: 2행 — 휴장일 잔행 추정", self.audit("20261225", "20261224"))


class Analyst(unittest.TestCase):
    """run() 전체를 가짜 야후로 — 시세 최신일은 20261221 로 고정."""

    def go(self, session, done, blocked=False):
        eps = (pd.DataFrame({k: [1.0] * 4 for k in ("current", "7daysAgo", "30daysAgo", "60daysAgo", "90daysAgo")}, index=IDX), None, None)
        ud = pd.DataFrame({"Firm": ["A", "A"], "currentPriceTarget": [1.0, 2.0]}, index=pd.to_datetime(["2026-12-09 19:29:03", "2026-11-12 19:53:12"]))

        class Ticker:
            def __init__(self, s):
                self.eps_trend, self.eps_revisions, self.earnings_estimate = eps
                self.upgrades_downgrades = ud
        buf = io.StringIO()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = pathlib.Path(tmp)
            con = sqlite3.connect(tmp / "us_ohlcv.db")
            con.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume REAL)")
            con.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT, rank INT)")
            con.executemany("INSERT INTO daily_ohlcv VALUES (?,'20261221',50,1e6)", [(f"S{i}",) for i in range(5)])
            con.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261221',?,1)", [(f"S{i}",) for i in range(5)])
            con.commit()
            con.close()
            with settled(done), patch.dict(os.environ, {"US_SESSION_DATE": session}), patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)}), \
                    patch.multiple(analyst, DATA_DIR=tmp, DB=tmp / "us_analyst.db", OHLCV_DB=tmp / "us_ohlcv.db", PAUSE_SEC=0), \
                    patch.object(options, "OHLCV_DB", tmp / "us_ohlcv.db"), contextlib.redirect_stdout(buf):
                analyst.run()
            con = sqlite3.connect(tmp / "us_analyst.db")
            snap = con.execute("SELECT date, COUNT(DISTINCT symbol) FROM eps_snapshot GROUP BY 1").fetchall()
            log = con.execute("SELECT date, snap_ok, started_utc IS NOT NULL FROM run_log").fetchall()
            con.close()
        return snap, log, buf.getvalue()

    def test_collects_when_quotes_are_late(self):
        snap, log, out = self.go("20261222", "20261222")
        self.assertEqual((snap, log), ([("20261222", 5)], [("20261222", 5, 1)]))
        self.assertIn("시세 미수신", out)

    def test_holiday_and_unfinished_session_still_skip(self):
        for session, done in (("20261225", "20261225"), ("20261222", "20261221")):
            snap, log, out = self.go(session, done)
            self.assertEqual((snap, log), ([], [(session, 0, 0)]))
            self.assertIn("애널리스트 스냅샷 생략", out)

    def test_normal_day_unchanged_and_frontier_line(self):
        snap, _, out = self.go("20261221", "20261221")
        self.assertEqual(snap, [("20261221", 5)])
        self.assertNotIn("시세 미수신", out)
        self.assertIn("[등급 이력 최신 이벤트] 이번에 받은 5종목 중 가장 늦은 것 2026-12-09T19:29:03Z", out)


class Workflow(unittest.TestCase):
    def test_fingerprint_only_looks_up_the_address(self):
        y = (ROOT / ".github/workflows/collect-data.yml").read_text(encoding="utf-8")
        step = y[y.index("- name: Runner fingerprint"):y.index("- name: Run collectors")]
        self.assertLess(y.index("US_SETTLED_DATE="), y.index("- name: Run collectors"))
        self.assertIn("getent ahostsv4", step)
        self.assertIn("continue-on-error: true", step)
        for bad in ("/etc/hosts", "--resolve", "RESOLVE"):   # 접속 주소를 고정하지 않는다(이슈 #3 의 결정)
            self.assertNotIn(bad, step)


if __name__ == "__main__":
    unittest.main()
