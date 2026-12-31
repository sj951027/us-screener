"""v56 회귀 테스트 — 이슈 #3: 옛 등급 이력을 주는 야후 서버에 붙은 실행은 이력 순환만 건너뛴다. 네트워크 0.
`python research/test_issue_fixes_20261231.py`"""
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
import us_options_collector as options  # noqa: E402

NOW = dt.datetime(2026, 12, 31, 8, 30)
SYMS = ["GOOGL", "TSLA", "AMZN", "NVDA", "AAPL"]
IDX = ["0q", "+1q", "0y", "+1y"]


def ud(*stamps):
    return pd.DataFrame({"Firm": ["A"] * len(stamps), "currentPriceTarget": [1.0] * len(stamps)}, index=pd.to_datetime(list(stamps)))


# 서버별 확인 종목의 최신 이벤트. NVDA · AMZN 의 세 값은 12-26 실측(patch_note/v51), use1 의 나머지는 12-13 러너 실측(이슈 #3), usw2 의 나머지는 가정
USE1 = {"GOOGL": "2026-11-02 14:40:07", "TSLA": "2026-11-05 21:25:25", "AMZN": "2026-11-03 19:59:46", "NVDA": "2026-11-12 18:17:25", "AAPL": "2026-11-11 13:02:36"}
USW2 = {"GOOGL": "2026-12-08 10:00:00", "TSLA": "2026-12-08 18:01:52", "AMZN": "2026-12-08 12:50:21", "NVDA": "2026-12-09 15:32:00", "AAPL": "2026-11-11 13:02:36"}
SG3 = {**USW2, "AMZN": "2026-12-14 16:27:00", "NVDA": "2026-12-23 18:33:00"}


class StaleHistory(unittest.TestCase):
    def ask(self, table, symbols=SYMS, now=NOW):
        """→ (판정, 요청한 종목, 예외 집계). table 값: 시각 문자열 · None(빈 응답) · 예외."""
        asked, exc = [], {}

        def fetch(s):
            asked.append(s)
            v = table[s]
            if isinstance(v, Exception):
                raise v
            return pd.DataFrame() if v is None else ud(v, "2020-01-02 00:00:00")
        with patch.object(analyst, "PAUSE_SEC", 0):
            return analyst.stale_history(fetch, symbols, exc, now), asked, exc

    def test_three_servers(self):
        self.assertEqual(self.ask(USE1)[:2], ("2026-11-12T18:17:25", SYMS))
        self.assertEqual(self.ask(USW2)[:2], ("2026-12-09T15:32:00", SYMS))
        self.assertEqual(self.ask(SG3)[:2], ("", SYMS[:4]))   # 12-23 이벤트가 나온 데서 끝낸다

    def test_normal_day_costs_one_request(self):
        self.assertEqual(self.ask({**SG3, "GOOGL": "2026-12-30 12:00:00"})[:2], ("", ["GOOGL"]))

    def test_boundary(self):
        edge = NOW - dt.timedelta(days=analyst.STALE_DAYS)
        old = {s: "2026-11-01 00:00:00" for s in SYMS}
        self.assertEqual(self.ask({**old, "AAPL": str(edge)})[0], "")
        just = edge - dt.timedelta(seconds=1)
        self.assertEqual(self.ask({**old, "AAPL": str(just)})[0], just.isoformat())

    def test_cannot_tell_means_not_stale(self):
        """빈 응답 · 예외 · 모자란 확인 종목 — 멈춤으로 보지 않는다(종전대로 순환하고, 차단 판정은 collect_history 가 한다)."""
        self.assertEqual(self.ask({**USE1, "TSLA": None})[:2], ("", ["GOOGL", "TSLA"]))
        self.assertEqual(self.ask({**USE1, "TSLA": RuntimeError("x")}), ("", ["GOOGL", "TSLA"], {"RuntimeError": 1}))
        self.assertEqual(self.ask(USE1, SYMS[:4])[:2], ("", []))
        self.assertEqual(self.ask(USE1, [])[:2], ("", []))

    def test_future_event_does_not_hide_a_stale_server(self):
        """수집 시각보다 뒤의 이벤트(실측 AMR 2026-10-05)는 parse_ud 가 버린다 — 신선한 것으로 세지 않는다."""
        with patch.object(analyst, "PAUSE_SEC", 0):
            got = analyst.stale_history(lambda s: ud(USE1[s], "2027-03-01 00:00:00"), SYMS, {}, NOW)
        self.assertEqual(got, "2026-11-12T18:17:25")


class Run(unittest.TestCase):
    """run() 전체를 가짜 야후로. 확인 종목 5개는 history_done 이 오늘이라 큐에 없고, S0~S9 가 이력 큐다."""

    def go(self, age_days, session="20261221", blank=(), gone=(), queued=True):
        """age_days: 야후가 주는 가장 늦은 이벤트가 며칠 전인가. gone: 유니버스에 없는데 이력이 가장 많은 종목. queued=False: 이력 큐가 빈 날."""
        today = dt.datetime.utcnow()
        stamp = (today - dt.timedelta(days=age_days)).strftime("%Y-%m-%d %H:%M:%S")
        eps = pd.DataFrame({k: [1.0] * 4 for k in ("current", "7daysAgo", "30daysAgo", "60daysAgo", "90daysAgo")}, index=IDX)
        asked, buf, work = [], io.StringIO(), [f"S{i}" for i in range(10)]

        class Ticker:
            def __init__(self, s):
                self.s, self.eps_trend, self.eps_revisions, self.earnings_estimate = s, eps, None, None

            @property
            def upgrades_downgrades(self):
                asked.append(self.s)
                return pd.DataFrame() if self.s in blank else ud(stamp)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = pathlib.Path(tmp)
            con = sqlite3.connect(tmp / "us_ohlcv.db")
            con.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume REAL)")
            con.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT, rank INT)")
            con.executemany("INSERT INTO daily_ohlcv VALUES (?,'20261221',50,1e6)", [(s,) for s in SYMS + work])
            con.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261221',?,1)", [(s,) for s in SYMS + work])
            con.commit()
            con.close()
            con = sqlite3.connect(tmp / "us_analyst.db")
            analyst.apply_ddl(con)
            for k, s in enumerate(SYMS):   # 이력이 많은 순 = SYMS 순
                con.executemany("INSERT INTO rating_changes (symbol, ts, firm) VALUES (?,?,'F')", [(s, f"2026-01-{d:02d}T00:00:00") for d in range(1, 20 - k)])
            con.executemany("INSERT INTO history_done VALUES (?,?,1)", [(s, dt.date.today().isoformat()) for s in SYMS + ([] if queued else work)])
            for s in gone:
                con.executemany("INSERT INTO rating_changes (symbol, ts, firm) VALUES (?,?,'F')", [(s, f"2025-01-{d:02d}T00:00:00") for d in range(1, 29)])
            con.commit()
            con.close()
            env = tmp / "github_env"
            env.write_text("", encoding="utf-8")
            with patch.object(cal, "last_complete_date", lambda: "20261221"), \
                    patch.dict(os.environ, {"US_SESSION_DATE": session, "GITHUB_ENV": str(env)}), \
                    patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)}), \
                    patch.multiple(analyst, DATA_DIR=tmp, DB=tmp / "us_analyst.db", OHLCV_DB=tmp / "us_ohlcv.db", PAUSE_SEC=0,
                                   reset_yahoo_session=lambda: True, CRUMB_RETRY_SEC=0), \
                    patch.object(options, "OHLCV_DB", tmp / "us_ohlcv.db"), contextlib.redirect_stdout(buf):
                analyst.run()
            con = sqlite3.connect(tmp / "us_analyst.db")
            out = {"snap": con.execute("SELECT COUNT(DISTINCT symbol) FROM eps_snapshot").fetchone()[0],
                   "new": con.execute("SELECT COUNT(DISTINCT symbol) FROM rating_changes WHERE symbol LIKE 'S_'").fetchone()[0],
                   "done": con.execute("SELECT COUNT(*) FROM history_done WHERE symbol LIKE 'S_'").fetchone()[0],
                   "log": con.execute("SELECT snap_ok, hist_ok, hist_fail FROM run_log").fetchall()}
            con.close()
            out["env"] = env.read_text(encoding="utf-8")
        return out, [s for s in asked if s in work], buf.getvalue()

    def test_stale_server_skips_only_the_history(self):
        out, asked, log = self.go(40)
        self.assertEqual(asked, [])
        self.assertEqual(out, {"snap": 15, "new": 0, "done": 0, "log": [(15, 0, 0)], "env": ""})   # 추정치는 전부 · 실패 표시 없음
        lines = [ln for ln in log.splitlines() if "등급 이력 10종목 생략" in ln]
        self.assertEqual(len(lines), 1)
        for part in (", ".join(SYMS), "(40일 전, 기준 14일)", "DB 의 MAX(ts) 2026-01-19T00:00:00Z("):
            self.assertIn(part, lines[0])
        self.assertIn("중단: 옛 자료를 주는 서버 — 이력 생략", log)
        self.assertNotIn("::", log)
        self.assertNotIn("[등급 이력 최신 이벤트]", log)

    def test_stale_server_on_a_holiday_run(self):
        out, asked, log = self.go(40, session="20261225")   # 등급 이력만 받는 실행
        self.assertEqual((asked, out["snap"], out["done"], out["env"]), ([], 0, 0, ""))
        self.assertIn("등급 이력 10종목 생략", log)

    def test_fresh_server_collects_as_before(self):
        out, asked, log = self.go(3)
        self.assertEqual((len(asked), out["new"], out["done"], out["log"], out["env"]), (10, 10, 10, [(15, 10, 0)], ""))
        self.assertNotIn("등급 이력 10종목 생략", log)
        self.assertIn("[등급 이력 최신 이벤트] 이번에 받은 10종목", log)

    def test_unreadable_probe_collects_as_before(self):
        out, asked, log = self.go(40, blank=("AAPL",))
        self.assertEqual((len(asked), out["done"]), (10, 10))
        self.assertNotIn("종목 생략", log)

    def test_probes_come_from_the_current_universe(self):
        """상장폐지 등으로 유니버스에서 빠진 종목이 확인 종목이 되면 늘 빈 응답이라 건너뛰기가 영영 안 걸린다."""
        out, asked, log = self.go(40, blank=("GONE",), gone=("GONE",))
        self.assertEqual((asked, out["done"]), ([], 0))
        self.assertIn("등급 이력 10종목 생략", log)

    def test_empty_queue_says_nothing(self):
        out, asked, log = self.go(40, queued=False)
        self.assertEqual((asked, out["done"], out["log"], out["env"]), ([], 10, [(15, 0, 0)], ""))
        self.assertNotIn("종목 생략", log)

    def test_blocked_day_still_alerts(self):
        out, asked, log = self.go(40, blank=SYMS)   # 확인 종목이 전부 빔 = 차단 — 종전 알림 그대로
        self.assertEqual((asked, out["env"]), ([], "SOFT_FAIL_ANALYST=1\n"))
        self.assertIn("::error::❌ 등급 이력 시작 확인 종목 빈 응답", log)


if __name__ == "__main__":
    unittest.main()
