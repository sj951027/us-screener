"""v46 회귀 테스트 — 이슈 #24. 네트워크 0 · 정본 불필요. `python research/test_issue_fixes_20261226.py`
A(분할일에 가격 행이 없는 분할)의 세부 경우는 `us_ohlcv_collector.py --self-test` 에 있고, 여기서는 실측 모양(EMBJ) 하나를 큐 끝까지 돌린다.
B 는 research/us_bigwin_scan_20260916.py 의 quarterly() 를 소스에서 꺼내 합성 자료로 돌린다(스크립트를 import 하면 정본을 읽으며 스캔이 시작되므로).
C 는 us_rotate_collector.main() 을 가짜 yfinance 로 돌린다."""
import ast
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
from unittest import mock

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import us_ohlcv_collector as oh  # noqa: E402
import us_rotate_collector as rot  # noqa: E402

PX_INS = "INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)"


class SplitDayWithoutRow(unittest.TestCase):
    """A. EMBJ 20261116: 분할일 종가가 NaN 이라 행이 저장되지 않고, 앞 이력은 4배 높은 채."""

    def test_embj_shape_is_not_completed(self):
        con = sqlite3.connect(":memory:")
        for d in oh.DDL:
            con.execute(d)
        days, px = ["20261112", "20261113", "20261116", "20261117"], [79.38, 78.63, float("nan"), 18.88]
        con.executemany(PX_INS, [("EMBJ", d, 0, 0, 0, p, p, 1) for d, p in zip(days, px) if p == p])
        oh.register_event(con, "EMBJ", "split", "20261116", "t")
        frame = pd.DataFrame({"Open": px, "High": px, "Low": px, "Close": px, "Adj Close": px, "Volume": 1, "Dividends": 0.0,
                              "Stock Splits": [0.0, 0.0, 4.0, 0.0]}, index=pd.to_datetime(days))
        with mock.patch.multiple(oh, fetch_chunk=lambda syms, **k: pd.concat({s: frame for s in syms}, axis=1), SLEEP_BETWEEN=0), \
                mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(io.StringIO()):
            oh.process_queue(con)
        self.assertEqual(con.execute("SELECT status, ratio FROM split_events").fetchall(), [("unadjusted", 4.0)])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM event_checked").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT reason, attempts FROM adjust_queue").fetchall(), [("split", 1)])


def load_quarterly(facts):
    """스캔 스크립트의 quarterly() 만 꺼내 xb=facts 로 실행할 수 있게 한다."""
    src = (ROOT / "research" / "us_bigwin_scan_20260916.py").read_text(encoding="utf-8")
    fn = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "quarterly"]
    assert len(fn) == 1
    ns = {"xb": facts, "pd": pd, "np": np}
    exec(compile(ast.Module(body=fn, type_ignores=[]), "quarterly", "exec"), ns)
    return ns["quarterly"]


REV, REV2 = "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"


def fact(end, val, fy, fp, form, filed, accn, tag=REV):
    return dict(cik=1, tag=tag, end=end, val=float(val), fy=fy, fp=fp, form=form, filed=filed, accn=accn,
                end8=end.replace("-", ""), filed8=filed.replace("-", ""))


def ten_q(y, prior=None):
    """그 해 10-Q 3건(누계 100 · 210 · 330). prior 를 주면 전년 같은 기간 비교값도 같이 싣는다."""
    out = []
    for q, (md, ytd, filed) in enumerate([("03-31", 100, "04-20"), ("06-30", 210, "07-20"), ("09-30", 330, "10-20")], 1):
        if prior:
            out.append(fact(f"{y - 1}-{md}", prior[q - 1], y, f"Q{q}", "10-Q", f"{y}-{filed}", f"q{q}-{y}"))
        out.append(fact(f"{y}-{md}", ytd, y, f"Q{q}", "10-Q", f"{y}-{filed}", f"q{q}-{y}"))
    return out


def q4(facts):
    # 원본 순서에 기대지 않는지 보려고 앞뒤 순서 둘 다 돌린다(스캔은 filed8 만으로 정렬해 같은 공시 안의 순서가 정해져 있지 않다)
    out = []
    for df in (pd.DataFrame(facts), pd.DataFrame(facts[::-1])):
        r = load_quarterly(df.sort_values("filed8", kind="stable").reset_index(drop=True))([REV, REV2])
        out.append({(int(a.fy), int(a.qn)): (a.end8, a.q) for a in r.itertuples()})
    return out


class AnnualValueFromTenK(unittest.TestCase):
    """B. 분기 매출을 함께 싣는 10-K — 3·6·9월 말 값도 fp=FY 로 들어온다(실측 BMI 2025)."""

    def test_quarters_inside_10k_are_not_taken_as_annual(self):
        k = [fact(f"2025-{md}", v, 2025, "FY", "10-K", "2026-02-17", "k-2025") for md, v in
             [("03-31", 100), ("06-30", 110), ("09-30", 120), ("12-31", 470)]]
        for r in q4(ten_q(2025) + k):
            self.assertEqual(r, {(2025, 1): ("20250331", 100.0), (2025, 2): ("20250630", 110.0),
                                 (2025, 3): ("20250930", 120.0), (2025, 4): ("20251231", 140.0)})

    def test_annual_value_in_lower_priority_tag(self):
        # 우선 태그에는 분기 값만, 연간 값은 다음 태그에만 있는 10-K — 종료일은 공시 전체에서 본다
        k = [fact("2025-03-31", 100, 2025, "FY", "10-K", "2026-02-17", "k-2025"),
             fact("2025-12-31", 470, 2025, "FY", "10-K", "2026-02-17", "k-2025", tag=REV2)]
        for r in q4(ten_q(2025) + k):
            self.assertEqual(r[(2025, 4)], ("20251231", 140.0))

    def test_prior_year_comparatives_do_not_replace_current(self):
        # 전년 공시가 자료에 없어 전년 비교값이 '최초 공시'로 남는 경우(자료 시작 구간 · 신규 등록사)
        k = [fact("2024-12-31", 400, 2025, "FY", "10-K", "2026-02-17", "k-2025"), fact("2025-12-31", 470, 2025, "FY", "10-K", "2026-02-17", "k-2025")]
        for r in q4(ten_q(2025, prior=(90, 180, 280)) + k):
            self.assertEqual({key: v[1] for key, v in r.items()}, {(2025, 1): 100.0, (2025, 2): 110.0, (2025, 3): 120.0, (2025, 4): 140.0})

    def test_plain_filings_unchanged(self):
        k = [fact("2025-12-31", 470, 2025, "FY", "10-K", "2026-02-17", "k-2025")]
        for r in q4(ten_q(2025) + k):
            self.assertEqual([v[1] for _, v in sorted(r.items())], [100.0, 110.0, 120.0, 140.0])


SYMS = [f"S{i:03d}" for i in range(30)]


class FakeDate(dt.date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 16)


class RotateLabel(unittest.TestCase):
    """C. 시총 라벨 — 세션 날짜와 시세 최신일이 다른 실행은 저장하지 않는다(12-16 · 12-23 실행)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = pathlib.Path(self.tmp.name)
        with contextlib.closing(sqlite3.connect(self.dir / "us_seed.db")) as s, s:
            s.execute("CREATE TABLE listing_daily (symbol TEXT, name TEXT, date TEXT, etf TEXT)")
            s.executemany("INSERT INTO listing_daily VALUES (?,'X Common Stock','20261215','N')", [(x,) for x in SYMS])

    def tearDown(self):
        self.tmp.cleanup()

    def prices(self, rows):
        """rows = {날짜: 그날 시세가 들어온 종목 수}"""
        with contextlib.closing(sqlite3.connect(self.dir / "us_ohlcv.db")) as c, c:
            for d in oh.DDL:
                c.execute(d)
            c.executemany("INSERT OR IGNORE INTO daily_ohlcv VALUES (?,?,1,1,1,10,10,1)", [(s, d, ) for d, n in rows.items() for s in SYMS[:n]])

    def run_main(self, session, price=11.0):
        asked = []

        class Ticker:
            def __init__(self, s):
                asked.append(s)
                self.fast_info = types.SimpleNamespace(market_cap=price * 100, shares=100.0)
                self.info = {"sector": "T", "industry": "T"}
        buf = io.StringIO()
        ns = types.SimpleNamespace(date=FakeDate, datetime=dt.datetime, timedelta=dt.timedelta)
        with mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)}), mock.patch.dict(os.environ, {"US_SESSION_DATE": session}), \
                mock.patch.multiple(rot, DATA_DIR=self.dir, SEED_DB=self.dir / "us_seed.db", DB=self.dir / "us_ohlcv.db", dt=ns), \
                mock.patch.object(rot.time, "sleep", lambda s: None), mock.patch.object(sys, "argv", ["x", "--batch", "10"]), contextlib.redirect_stdout(buf):
            rot.main()
        with contextlib.closing(sqlite3.connect(self.dir / "us_ohlcv.db")) as c:
            return (asked, c.execute("SELECT symbol, date FROM valuation_rotate ORDER BY symbol, date").fetchall(),
                    dict(c.execute("SELECT k, v FROM rotate_state")).get("pos", 0), buf.getvalue())

    def test_partial_session_stores_nothing_and_next_run_takes_same_segment(self):
        self.prices({"20261211": 30, "20261214": 30, "20261215": 2})      # 12-15 시세가 거의 안 들어온 실행
        asked, rows, pos, log = self.run_main("20261215")
        self.assertEqual((asked, rows, pos), ([], [], 0))
        self.assertIn("시총 순환 생략", log)
        self.assertIn("20261214", log)
        self.prices({"20261215": 30})                                      # 뒤에 시세가 들어온 같은 세션 재실행
        asked, rows, pos, _ = self.run_main("20261215")
        self.assertEqual((asked, rows, pos), (SYMS[:10], [(s, "20261215") for s in SYMS[:10]], 10))

    def test_normal_day_labels_session(self):
        self.prices({"20261214": 30, "20261215": 29})
        asked, rows, pos, _ = self.run_main("20261215")
        self.assertEqual((len(asked), {d for _, d in rows}, len(rows), pos), (10, {"20261215"}, 10, 10))

    def test_half_collected_session_is_still_labelled_session(self):
        self.prices({"20261214": 30, "20261215": 15})                      # 잔행 기준(10%)은 넘은 부분 수집일 — 라벨은 그날이 맞다
        self.assertEqual({d for _, d in self.run_main("20261215")[1]}, {"20261215"})

    def test_market_hours_run_is_skipped(self):
        self.prices({"20261214": 30, "20261215": 30})                      # 12-16 미국 장중 실행: 세션 12-16, 시세 최신일 12-15
        self.assertEqual(self.run_main("20261216")[1:3], ([], 0))

    def test_weekend_session_uses_friday(self):
        self.prices({"20261210": 30, "20261211": 30})
        self.assertEqual({d for _, d in self.run_main("20261212")[1]}, {"20261211"})


if __name__ == "__main__":
    unittest.main()
