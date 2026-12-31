# -*- coding: utf-8 -*-
"""v58 회귀 시험 — 업종 채우기(us_rotate_collector.fill_sectors) · 이력 안쪽 빈 봉 재수집(us_ohlcv_collector.register_holes). 네트워크 0.
`python research/test_sector_holes_20261231.py`"""
import contextlib
import datetime as dt
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import us_analyst_collector as analyst  # noqa: E402
import us_notify_test as notify  # noqa: E402
import us_ohlcv_collector as ohlcv  # noqa: E402
import us_rotate_collector as rotate  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
TODAY = dt.date(2026, 12, 31)
FULL = {"maxAge": 86400, "quoteType": "EQUITY", "sector": "Energy", "industry": "Oil & Gas Midstream"}


class Box(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="v58_"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.out = io.StringIO()

    def seed(self, symbols, members=()):
        c = sqlite3.connect(self.d / "us_seed.db")
        c.execute("CREATE TABLE listing_daily (date, symbol, name, exchange, etf, financial_status)")
        c.executemany("INSERT INTO listing_daily VALUES ('20261230',?,'X Inc. - Common Stock','Q','N','N')", [(s,) for s in symbols])
        c.execute("CREATE TABLE index_membership (date, idx, symbol)")
        c.executemany("INSERT INTO index_membership VALUES ('20261230','SP500',?)", [(s,) for s in members])
        c.commit()
        c.close()


class Sectors(Box):
    def setUp(self):
        super().setUp()
        self.seed(["INSW", "BTSG", "OKTA", "ZETN", "NEWCO", "AAA"])
        c = sqlite3.connect(self.d / "us_ohlcv.db")
        for x in rotate.DDL:
            c.execute(x)
        c.execute("CREATE TABLE score_daily (model, date, symbol, rank, industry)")
        c.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261230',?,?,NULL)", [("OKTA", 1), ("BTSG", 109), ("INSW", 158), ("ZETN", 160), ("GONE", 170)])
        c.execute("INSERT INTO sector_cache VALUES ('OKTA','Technology','Software','20260801')")
        c.commit()
        c.close()

    alive = True

    def fill(self, reply, today=TODAY):
        asked = []

        def fetch(s):
            asked.append(s)
            v = FULL if s == "OKTA" and self.alive else reply(s)            # OKTA = 업종이 이미 있는 확인 종목
            if isinstance(v, Exception):
                raise v
            return v
        with contextlib.redirect_stdout(self.out):
            got = rotate.fill_sectors(self.d / "us_ohlcv.db", fetch, "20261230", today, pause=0)
        self.assertEqual(asked[:1], ["OKTA"] if asked else [])
        return got, [s for s in asked if s != "OKTA"]

    def rows(self, sql):
        c = sqlite3.connect(self.d / "us_ohlcv.db")
        try:
            return c.execute(sql).fetchall()
        finally:
            c.close()

    def test_scored_first_then_the_rest_and_existing_untouched(self):
        got, asked = self.fill(lambda s: FULL)
        self.assertEqual(asked, ["BTSG", "INSW", "ZETN", "AAA", "NEWCO"])      # 순위순 → 나머지. 목록에 없는 GONE · 이미 있는 OKTA 제외
        self.assertEqual(got, (5, 0, 0, 0))
        self.assertIn(("OKTA", "Technology", "Software", "20260801"), self.rows("SELECT * FROM sector_cache"))
        self.assertEqual(self.fill(lambda s: FULL), ((0, 0, 0, 0), []))

    def test_no_sector_is_remembered_only_when_profile_answered(self):
        reply = {"ZETN": {"maxAge": 86400, "quoteType": "ETF"}, "AAA": {"quoteType": "EQUITY"}, "NEWCO": {}}   # AAA = 시세만 오고 회사 정보가 없음, NEWCO = 거부
        got, _ = self.fill(lambda s: reply.get(s, FULL))
        self.assertEqual(got, (2, 1, 1, 1))
        self.assertEqual(self.rows("SELECT * FROM sector_asked ORDER BY 1"), [("AAA", "2026-12-31", "partial"), ("ZETN", "2026-12-31", "none")])
        self.assertEqual(self.fill(lambda s: {})[1], ["NEWCO"])                 # 거부는 다음 실행이 다시 묻는다
        self.assertEqual(self.fill(lambda s: {}, TODAY + dt.timedelta(8))[1], ["NEWCO", "AAA"])                 # 전에 물은 것은 뒤로
        self.assertEqual(self.fill(lambda s: {}, TODAY + dt.timedelta(31))[1], ["NEWCO", "ZETN", "AAA"])

    def test_dead_profile_request_records_nothing(self):
        self.alive = False
        self.assertEqual(self.fill(lambda s: {"quoteType": "EQUITY"}), ((0, 0, 0, 0), []))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM sector_asked"), [(0,)])
        self.assertIn("::warning::업종 채우기 — 확인 종목 OKTA", self.out.getvalue())

    def test_symbols_without_profile_do_not_block_the_queue(self):
        """회사 정보가 늘 없는 종목이 여럿이어도 며칠 안에 나머지를 모두 묻는다(검토에서 찾은 멈춤)."""
        syms = [f"P{i:02d}" for i in range(40)] + [f"Z{i:02d}" for i in range(60)]
        c = sqlite3.connect(self.d / "us_seed.db")
        c.executemany("INSERT INTO listing_daily VALUES ('20261230',?,'X Inc. - Common Stock','Q','N','N')", [(s,) for s in syms])
        c.commit()
        c.close()
        kind = {}
        with patch.object(rotate, "SECTOR_FILL_CAP", 30):
            for k in range(6):
                kind = [{"quoteType": "EQUITY"}, {}][k % 2]                    # 시세만 오는 날 · 아무 답도 없는 날
                self.fill(lambda s: kind if s[0] == "P" else FULL, TODAY + dt.timedelta(k))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM sector_cache WHERE symbol LIKE 'Z__'"), [(60,)])

    def test_refused_midway_stops_early(self):
        n = []

        def reply(s):                                   # 첫 확인만 통과하고 그 뒤로는 전부 막힘
            n.append(s)
            self.alive = False
            return TypeError("argument of type 'NoneType' is not iterable")
        with patch.object(rotate, "SECTOR_REFUSED_STOP", 3):
            got, asked = self.fill(reply)
        self.assertEqual((got, len(asked)), ((0, 0, 0, 3), 3))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM sector_asked"), [(0,)])

    def test_cap(self):
        with patch.object(rotate, "SECTOR_FILL_CAP", 2):
            self.assertEqual(self.fill(lambda s: FULL)[1], ["BTSG", "INSW"])

    def test_notify_skips_symbols_answered_without_sector(self):
        with patch.object(notify, "OHLCV_DB", self.d / "us_ohlcv.db"):
            self.assertIn("업종 없음 5종목", notify.industry_gaps("20261230")[0])
            c = sqlite3.connect(self.d / "us_ohlcv.db")
            c.execute("INSERT INTO sector_asked VALUES ('ZETN','2026-12-31','none')")
            c.commit()
            c.close()
            self.assertNotIn("ZETN", notify.industry_gaps("20261230")[0])


class AnalystHook(Box):
    """us_analyst_collector.run() 이 크럼이 살아 있을 때만 채우고, 채우기가 실패해도 추정치 저장은 남는다."""
    def go(self, ud_ok=True, info=lambda s: FULL, seed=True):
        syms = [f"S{i:02d}" for i in range(12)]
        if seed:
            self.seed(syms)
        c = sqlite3.connect(self.d / "us_ohlcv.db")
        c.execute("CREATE TABLE daily_ohlcv (symbol, date, open, high, low, close, adj_close, volume)")
        c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,1,1,1,10,10,1000000)", [(s, d) for s in syms for d in ("20261229", "20261230")])
        c.execute("CREATE TABLE score_daily (model, date, symbol, rank, industry)")
        c.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261230',?,?,NULL)", [(s, k) for k, s in enumerate(syms, 1)])
        c.commit()
        c.close()
        a = sqlite3.connect(self.d / "us_analyst.db")
        analyst.apply_ddl(a)
        a.execute("INSERT INTO rating_changes (symbol, ts, firm) VALUES ('S00','2026-12-29T00:00:00','F')")
        a.executemany("INSERT INTO history_done VALUES (?,?,1)", [(s, dt.date.today().isoformat()) for s in syms])
        a.commit()
        a.close()
        per = ["0q", "+1q", "0y", "+1y"]
        trend = pd.DataFrame({"current": 1.0, "7daysAgo": 1.0, "30daysAgo": 1.0, "60daysAgo": 1.0, "90daysAgo": 1.0}, index=per)
        ud = pd.DataFrame({"Firm": ["F"]}, index=pd.to_datetime(["2026-12-29"]))
        asked = []

        class Ticker:
            def __init__(self, s):
                self.s, self.eps_trend, self.eps_revisions, self.earnings_estimate = s, trend, None, None
                self.upgrades_downgrades = ud if ud_ok else pd.DataFrame()

            @property
            def info(self):
                asked.append(self.s)
                return info(self.s)
        ge = self.d / "env"
        ge.write_text("", encoding="utf-8")
        with patch.multiple(analyst, DATA_DIR=self.d, DB=self.d / "us_analyst.db", OHLCV_DB=self.d / "us_ohlcv.db", PAUSE_SEC=0, CRUMB_RETRY_SEC=0, reset_yahoo_session=lambda: True), \
                patch("us_options_collector.OHLCV_DB", self.d / "us_ohlcv.db"), patch.multiple(rotate, DB=Path("쓰면_안_되는_경로"), SEED_DB=Path("쓰면_안_되는_경로")), \
                patch.dict(sys.modules, yfinance=types.SimpleNamespace(Ticker=Ticker)), patch.dict(os.environ, US_SESSION_DATE="20261230", GITHUB_ENV=str(ge)), \
                contextlib.redirect_stdout(self.out):
            analyst.run()
        c, a = sqlite3.connect(self.d / "us_ohlcv.db"), sqlite3.connect(self.d / "us_analyst.db")
        with contextlib.suppress(sqlite3.OperationalError):
            n = c.execute("SELECT COUNT(*), MIN(updated) FROM sector_cache").fetchone()
        eps = a.execute("SELECT COUNT(*) FROM eps_snapshot").fetchone()[0]
        c.close()
        a.close()
        return asked, locals().get("n"), eps, ge.read_text(encoding="utf-8")

    def test_fills_after_crumb(self):
        asked, n, eps, env = self.go()
        self.assertEqual((len(asked), n, eps, env), (12, (12, "20261230"), 48, ""))

    def test_not_called_when_blocked(self):
        self.assertEqual(self.go(ud_ok=False)[0], [])

    def test_no_listing_db_is_skipped(self):
        self.assertEqual(self.go(seed=False)[0], [])
        self.assertNotIn("업종 채우기", self.out.getvalue())

    def test_failure_keeps_estimates(self):
        with patch.object(rotate, "fill_sectors", side_effect=sqlite3.OperationalError("database is locked")):
            asked, _, eps, env = self.go()
        self.assertEqual((asked, eps, env), ([], 48, ""))
        self.assertIn("::warning::업종 채우기 실패", self.out.getvalue())

    def test_history_is_saved_before_filling(self):
        """채우는 도중 끊겨도 실행 기록은 이미 저장돼 있다."""
        seen = []

        def peek(*a, **k):
            c = sqlite3.connect(self.d / "us_analyst.db")
            seen.append(c.execute("SELECT COUNT(*) FROM run_log").fetchone()[0])
            c.close()
        with patch.object(rotate, "fill_sectors", peek):
            self.go()
        self.assertEqual(seen, [1])
        self.assertIn("✅ 애널리스트", self.out.getvalue())


class Holes(Box):
    NOW = "2026-12-31T08:20:00"

    def setUp(self):
        super().setUp()
        days, x = [], dt.date(2026, 12, 30)
        while len(days) < 300:
            if x.weekday() < 5:
                days.append(x.strftime("%Y%m%d"))
            x -= dt.timedelta(1)
        self.days = days[::-1]
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        for x in ohlcv.DDL:
            self.con.execute(x)
        self.con.execute("CREATE TABLE score_daily (model, date, symbol)")
        self.syms = [f"S{i:02d}" for i in range(30)] + ["SNDK", "FISV", "IPO", "UNRANKED"]
        self.gap = {"SNDK": {self.days[-21], self.days[-20]}, "FISV": {self.days[-252]}, "UNRANKED": {self.days[-30]}}
        self.fill([(s, d) for s in self.syms for d in self.days if d not in self.gap.get(s, ()) and not (s == "IPO" and d < self.days[-40])])
        self.con.executemany("INSERT INTO score_daily VALUES ('us_mus_v0',?,?)", [(self.days[-1], s) for s in self.syms if s not in ("UNRANKED", "SNDK")])
        self.con.execute("INSERT INTO score_daily VALUES ('us_mus_v0',?,'SNDK')", (self.days[-3],))    # 구멍 때문에 최신 점수에는 없다
        p = patch.object(ohlcv, "OHLCV_DB", self.d / "none.db")
        p.start()
        self.addCleanup(p.stop)

    def fill(self, rows):
        self.con.executemany("INSERT OR REPLACE INTO daily_ohlcv VALUES (?,?,1,1,1,10,10,1000)", rows)

    def reg(self, now=NOW, **k):
        return ohlcv.register_holes(self.con, self.syms, now, **k)

    def test_finds_inner_holes_only(self):
        self.assertEqual(self.reg(), {"SNDK": [self.days[-21], self.days[-20]], "FISV": [self.days[-252]]})      # IPO 는 첫 봉 앞이라 구멍이 아니다
        self.assertEqual(self.con.execute("SELECT symbol, reason, detail FROM adjust_queue ORDER BY 1").fetchall(), [("FISV", "hole", "20261231"), ("SNDK", "hole", "20261231")])
        self.assertEqual(self.reg(), {})                                       # 이미 큐에 있다

    def test_index_members_are_included(self):
        self.assertIn("UNRANKED", self.reg(members={"UNRANKED", "NOTLISTED"}))

    def test_recent_week_and_partial_days_are_not_holes(self):
        for s in ("S00", "S01"):
            self.con.execute("DELETE FROM daily_ohlcv WHERE symbol=? AND date=?", (s, self.days[-2]))            # 증분 창 안
        for s in self.syms[:12]:
            self.con.execute("DELETE FROM daily_ohlcv WHERE symbol=? AND date=?", (s, self.days[-60]))            # 시장 전체가 덜 온 날
        self.assertEqual(set(self.reg()), {"SNDK", "FISV"})

    def test_refetch_fills_and_stops_or_retries_weekly(self):
        self.reg()

        def reply(syms, **k):       # 야후가 SNDK 는 채워 주고 FISV 는 여전히 비어 있다
            idx = pd.to_datetime(self.days)
            f = {}
            for s in syms:
                x = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 10.0, "Adj Close": 10.0, "Volume": 1000, "Dividends": 0.0, "Stock Splits": 0.0}, index=idx)
                f[s] = x.drop(pd.to_datetime([self.days[-252]])) if s == "FISV" else x
            return pd.concat(f, axis=1)
        with patch.multiple(ohlcv, fetch_chunk=reply, SLEEP_BETWEEN=0), contextlib.redirect_stdout(self.out):
            ohlcv.process_queue(self.con)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM daily_ohlcv WHERE symbol='SNDK'").fetchone()[0], len(self.days))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0], 0)
        self.assertEqual(self.reg("2027-01-05T08:20:00"), {})                  # 7일 안에는 다시 받지 않는다
        self.assertEqual(set(self.reg("2027-01-08T08:20:00")), {"FISV"})

    def test_gives_up_after_tries(self):
        tries = [(dt.date(2026, 10, 1) + dt.timedelta(7 * k)).strftime("%Y%m%d") for k in range(ohlcv.HOLE_TRIES)]
        self.con.executemany("INSERT INTO event_checked VALUES ('FISV',?,'hole')", [(t,) for t in tries])
        self.assertEqual(set(self.reg()), {"SNDK"})
        self.con.execute("DELETE FROM event_checked WHERE date=?", (tries[0],))
        self.con.execute("DELETE FROM adjust_queue")
        self.assertEqual(set(self.reg()), {"SNDK", "FISV"})

    def test_no_answer_is_recorded_when_given_up(self):
        self.con.execute("INSERT INTO adjust_queue VALUES ('S05','hole','20261231','t',?)", (ohlcv.GIVE_UP_ATTEMPTS - 1,))
        with contextlib.redirect_stdout(self.out):
            with patch.object(ohlcv, "utc_stamp", lambda: "2027-01-08T08:20:00Z"):
                ohlcv._queue_fail(self.con, "S05", "hole", "20261231")
        self.assertEqual(self.con.execute("SELECT * FROM event_checked").fetchall(), [("S05", "20270108", "hole")])    # 등록한 날이 아니라 포기한 날

    def test_cap_prefers_dates_about_to_be_used(self):
        with patch.object(ohlcv, "HOLE_CAP", 1):
            self.con.execute("DELETE FROM daily_ohlcv WHERE symbol='S00' AND date=?", (self.days[-100],))         # 이름은 앞이지만 당장 안 쓰는 날
            self.assertEqual(set(self.reg()), {"FISV"})

    def test_empty_db(self):
        c = sqlite3.connect(":memory:")
        for x in ohlcv.DDL:
            c.execute(x)
        self.assertEqual(ohlcv.register_holes(c, ["A"], self.NOW), {})
        c.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
