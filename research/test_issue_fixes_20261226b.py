"""v49 회귀 테스트 — 이슈 #22(표별 멈춤 알림 · 행수 표시 · 반쪽 상장 목록) · #21/#20 의 알림 쪽. 네트워크 0 · 정본 불필요.
`python research/test_issue_fixes_20261226b.py`
수집기 안쪽은 각 `--self-test` 에 있다(us_seed_collector · us_xbrl_collector · us_ohlcv_collector · us_integrity)."""
import contextlib
import io
import pathlib
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import us_integrity  # noqa: E402
import us_notify_test as notify  # noqa: E402

TD = pd.bdate_range("2026-11-02", "2026-12-24").strftime("%Y%m%d").tolist()
# 표 → (만드는 문장, 넣는 문장). 값은 '최신 날짜' 하나
TABLES = {
    "상장목록": ("us_seed.db", "listing_daily(date TEXT, symbol TEXT)", "INSERT INTO listing_daily VALUES (?, 'A')"),
    "SP500 구성": ("us_seed.db", "index_membership(date TEXT, idx TEXT)", "INSERT INTO index_membership VALUES (?, 'SP500')"),
    "NDX100 구성": ("us_seed.db", "index_membership(date TEXT, idx TEXT)", "INSERT INTO index_membership VALUES (?, 'NDX100')"),
    "시총 순환": ("us_ohlcv.db", "valuation_rotate(date TEXT)", "INSERT INTO valuation_rotate VALUES (?)"),
    "일별공매도": ("us_shortvol.db", "short_volume_daily(date TEXT)", "INSERT INTO short_volume_daily VALUES (?)"),
    "옵션": ("us_options.db", "option_daily(date TEXT)", "INSERT INTO option_daily VALUES (?)"),
    "저녁 옵션": ("us_options.db", "option_term(date TEXT)", "INSERT INTO option_term VALUES (?)"),
    "추정치": ("us_analyst.db", "eps_snapshot(date TEXT)", "INSERT INTO eps_snapshot VALUES (?)"),
    "재무": ("us_fundamentals.db", "xbrl_facts(filed TEXT)", "INSERT INTO xbrl_facts VALUES (?)"),
    "실적공표": ("us_fundamentals.db", "earnings_events(filed TEXT, is_earnings INTEGER)", "INSERT INTO earnings_events VALUES (?, 1)"),
    "내부자": ("us_fundamentals.db", "insider_tx(quarter TEXT)", "INSERT INTO insider_tx VALUES (?)"),
    "공시원장": ("us_events.db", "event_ledger(filing_date TEXT)", "INSERT INTO event_ledger VALUES (?)"),
}
FRESH = {k: "20261224" for k in TABLES} | {"재무": "2026-12-21", "실적공표": "2026-12-21", "내부자": "2026q3", "공시원장": "2026-12-23"}


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = pathlib.Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def build(self, values):
        for f in self.dir.glob("*.db"):
            f.unlink()
        for name, v in values.items():
            db, ddl, ins = TABLES[name]
            with contextlib.closing(sqlite3.connect(self.dir / db)) as c, c:
                c.execute(f"CREATE TABLE IF NOT EXISTS {ddl}")
                if v:
                    c.execute(ins, (v,))

    def stale(self, td=TD, **over):
        self.build(FRESH | over)
        with mock.patch.object(notify, "DATA_DIR", self.dir):
            return notify.stale_tables(td)


class Stale(Base):
    def test_rules_and_fixture_cover_the_same_tables(self):
        self.assertEqual([r[0] for r in notify.STALE_RULES], list(TABLES))

    def test_fresh_is_silent(self):
        latest, warn = self.stale()
        self.assertEqual(warn, [])
        self.assertEqual((latest["재무"], latest["내부자"], latest["옵션"]), ("20261221", "20260930", "20261224"))

    def test_daily_tables_alert_on_second_missed_session(self):
        for name in ("상장목록", "SP500 구성", "NDX100 구성", "시총 순환", "옵션", "저녁 옵션", "추정치"):
            self.assertEqual(self.stale(**{name: TD[-2]})[1], [], name)                      # 한 번 놓침
            self.assertEqual(self.stale(**{name: TD[-3]})[1], [f"{name} 최신 {TD[-3]} 에서 2거래일째 그대로(기준 1)"], name)

    def test_short_volume_has_one_more_day(self):
        self.assertEqual(self.stale(일별공매도=TD[-3])[1], [])
        self.assertEqual(len(self.stale(일별공매도=TD[-4])[1]), 1)

    def test_ledger_has_one_more_day(self):      # v55: EDGAR 만 쉬는 날
        self.assertEqual(self.stale(공시원장="2026-12-22")[1], [])
        self.assertEqual(len(self.stale(공시원장="2026-12-21")[1]), 1)

    def test_weekend_and_holiday_do_not_count(self):
        self.assertEqual(self.stale(상장목록="20261218", td=[d for d in TD if d <= "20261221"])[1], [])     # 금 → 월
        self.assertEqual(self.stale(옵션="20261125", td=[d for d in TD if d <= "20261127" and d != "20261126"])[1], [])   # 추수감사절

    def test_sec_weekly_boundary(self):
        self.assertEqual(self.stale(재무="2026-12-13")[1], [])                                # 11일 = 7 + 4
        self.assertEqual(self.stale(재무="2026-12-12")[1], ["재무 최신 20261212 에서 12일째 그대로(기준 11)"])
        self.assertEqual(len(self.stale(실적공표="2026-08-01")[1]), 1)                         # 8월 SEC 403 모양

    def test_insider_quarter_boundary(self):
        self.assertEqual(self.stale(내부자="2026q2")[1], ["내부자 최신 20260630 에서 177일째 그대로(기준 152)"])
        td = pd.bdate_range("2026-12-01", "2027-03-01").strftime("%Y%m%d").tolist()
        self.assertEqual([w for w in self.stale(td=td)[1] if w.startswith("내부자")], [])          # q3 말 + 152일
        self.assertEqual(len([w for w in self.stale(td=td + ["20270302"])[1] if w.startswith("내부자")]), 1)

    def test_empty_table_is_reported_missing_table_is_not(self):
        self.assertEqual(self.stale(**{"NDX100 구성": None})[1], ["NDX100 구성 자료 없음(0행)"])        # 9월 NDX100 40일 0행 모양
        self.build({k: v for k, v in FRESH.items() if k != "저녁 옵션"})
        with mock.patch.object(notify, "DATA_DIR", self.dir):
            self.assertEqual(notify.stale_tables(TD)[1], [])

    def test_unreadable_db_is_reported(self):
        self.build(FRESH)
        (self.dir / "us_options.db").write_bytes(b"not a database" * 100)
        with mock.patch.object(notify, "DATA_DIR", self.dir):
            warn = notify.stale_tables(TD)[1]
        self.assertEqual(len(warn), 2)
        self.assertTrue(all("확인 실패" in w for w in warn))


class HealthLine(Base):
    def test_exact_counts_latest_dates_and_warning_reach_the_message(self):
        """재무가 멈추면 ① 건강 줄의 날짜 ② 맨 위 경고 둘 다로 보인다. 행수는 반올림하지 않는다."""
        self.build(FRESH | {"재무": "2026-11-20"})
        with contextlib.closing(sqlite3.connect(self.dir / "us_ohlcv.db")) as c, c:
            c.execute("CREATE TABLE daily_ohlcv(symbol TEXT, date TEXT, close REAL)")
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,1)", [(f"S{i}", d) for d in TD for i in range(3)])
        with contextlib.closing(sqlite3.connect(self.dir / "us_fundamentals.db")) as c, c:
            c.executemany("INSERT INTO xbrl_facts VALUES (?)", [("2026-11-20",)] * 12_344)
        with mock.patch.multiple(notify, DATA_DIR=self.dir, OHLCV_DB=self.dir / "us_ohlcv.db"):
            line, warn = notify.db_health()
        self.assertIn("재무 12,345(~11-20)", line)
        self.assertIn("내부자 1(~09-30)", line)
        self.assertNotRegex(line, r"\d만|\dk")
        self.assertIn("재무 최신 20261120 에서 34일째 그대로(기준 11)", warn)


class Delivery(Base):
    """경고가 실제로 사용자에게 닿는가."""

    def prices(self, last_n):
        with contextlib.closing(sqlite3.connect(self.dir / "us_ohlcv.db")) as c, c:
            c.execute("CREATE TABLE daily_ohlcv(symbol TEXT, date TEXT, close REAL, adj_close REAL, volume REAL)")
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,1,1,1)", [(f"S{i}", d) for d in TD for i in range(last_n if d == TD[-1] else 10)])

    def early(self, idx, last_n=10):
        self.build(FRESH | {"NDX100 구성": "20261201"})
        self.prices(last_n)
        with mock.patch.multiple(notify, DATA_DIR=self.dir, OHLCV_DB=self.dir / "us_ohlcv.db"), mock.patch.object(notify, "index_dates_for", return_value=idx):
            return notify.build_message()

    def test_partial_and_empty_price_days_still_carry_stale_tables(self):
        msg, _, partial = self.early(set(TD), last_n=6)
        self.assertTrue(partial)
        self.assertIn("⚠️ 멈춘 표: NDX100 구성 최신 20261201 에서", msg)
        msg, day, partial = self.early(set(TD) | {"20261228"})          # 지수 봉은 있는데 시세 0행
        self.assertEqual((day, partial), ("20261228", True))
        self.assertIn("NDX100 구성 최신 20261201 에서 18거래일째", msg)     # 비어 있는 그 세션도 센다

    def send(self, ok):
        env = self.dir / "env"
        env.write_text("", encoding="utf-8")
        reply = mock.Mock(ok=ok, status_code=200 if ok else 400, text="Bad Request")
        out = io.StringIO()
        with mock.patch("requests.post", return_value=reply), mock.patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c", "GITHUB_ENV": str(env)}), contextlib.redirect_stdout(out):
            return notify.send("x"), env.read_text(encoding="utf-8"), out.getvalue().count("::error::")

    def test_rejected_message_is_a_failure(self):
        self.assertEqual(self.send(True), (True, "", 0))
        self.assertEqual(self.send(False), (False, "SOFT_FAIL_NOTIFY=1\n", 1))

    def test_warning_text_is_escaped_for_html(self):
        with mock.patch.object(notify, "stale_tables", return_value=({}, ["옵션 최신일 확인 실패(a < b & c)"])):
            self.assertEqual(notify.stale_line(TD), ["⚠️ 멈춘 표: 옵션 최신일 확인 실패(a &lt; b &amp; c)"])
        self.assertIn('html.escape(" · ".join(h_warn), quote=False)', (ROOT / "us_notify_test.py").read_text(encoding="utf-8"))


class Delisted(Base):
    """유예 수집이 사라진 날의 봉을 나중에 채워도 '당일 봉 없음' 경고는 사라진 날 한 번만."""

    def test_only_symbols_still_absent_and_on_or_before_day(self):
        with contextlib.closing(sqlite3.connect(self.dir / "us_seed.db")) as c, c:
            c.execute("CREATE TABLE listing_daily(date TEXT, symbol TEXT)")
            c.execute("CREATE TABLE listing_events(date TEXT, symbol TEXT, event TEXT)")
            c.executemany("INSERT INTO listing_daily VALUES ('20261224',?)", [("STAY",), ("BACK",)])
            c.executemany("INSERT INTO listing_events VALUES (?,?,?)", [("20261222", "BRK.X", "DISAPPEARED"), ("20261222", "ABR$D", "DISAPPEARED"), ("20261221", "BACK", "DISAPPEARED"),
                                                                     ("20261223", "BACK", "NEW"), ("20261223", "LATE", "DISAPPEARED")])
        with mock.patch.object(notify, "SEED_DB", self.dir / "us_seed.db"):
            self.assertEqual(notify.delisted_by("20261222"), {"BRK-X", "ABR-PD"})
            self.assertEqual(notify.delisted_by("20261223"), {"BRK-X", "ABR-PD", "LATE"})
        with mock.patch.object(notify, "SEED_DB", self.dir / "absent.db"):
            self.assertEqual(notify.delisted_by("20261222"), set())


class Wiring(unittest.TestCase):
    def test_integrity_covers_event_tables(self):
        self.assertLessEqual({"listing_events", "membership_events"}, set(us_integrity.TABLES["us_seed.db"]))
        self.assertIn("split_events", us_integrity.TABLES["us_ohlcv.db"])

    def test_no_code_deletes_from_gated_tables(self):
        """추가 전용이라는 전제 — 운영 코드가 이벤트 표를 지우거나 고치면 게이트가 업로드를 막게 된다."""
        for p in ROOT.glob("us_*.py"):
            src = p.read_text(encoding="utf-8")
            src = src.split("def self_test")[0]
            self.assertIsNone(re.search(r"(DELETE FROM|DROP TABLE|INSERT OR REPLACE INTO)\s+(listing_events|membership_events|split_events)\b", src), p.name)
            self.assertIsNone(re.search(r"UPDATE\s+(listing_events|membership_events)\b", src), p.name)

    def test_workflow_passes_acceptance_date_as_env(self):
        wf = (ROOT / ".github" / "workflows" / "collect-data.yml").read_text(encoding="utf-8")
        self.assertIn("accept_listing_drop:", wf[:wf.index("permissions:")])
        step = wf[wf.index("- name: Run collectors"):wf.index("- name: Repair missing prices")]
        self.assertIn("ACCEPT_LISTING_DROP: ${{ github.event.inputs.accept_listing_drop }}", step[:step.index("run: |")])
        self.assertNotIn("accept_listing_drop", step[step.index("run: |"):])       # 입력값을 명령 줄에 직접 끼워 넣지 않는다
        self.assertIn('os.environ.get("ACCEPT_LISTING_DROP"', (ROOT / "us_seed_collector.py").read_text(encoding="utf-8"))

    def test_seed_self_test_runs_in_ci(self):
        self.assertIn("us_seed_collector; do", (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
