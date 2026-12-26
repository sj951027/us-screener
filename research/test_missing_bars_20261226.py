"""v48 회귀 테스트 — 이슈 #23(완전성 게이트는 통과하지만 일부 종목의 당일 봉이 없는 날의 표시). 네트워크 0 · 정본 불필요.
`python research/test_missing_bars_20261226.py`"""
import contextlib
import io
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import us_notify_test as notify  # noqa: E402

N = 400          # 가드 통과 종목 수 — 0.5% = 2종목
# v47 코드가 같은 합성 DB 에서 낸 상위 10. 한 묶음 = 점수가 똑같은 종목 — 동점끼리의 순서는 정렬 구현(판다스 판·CPU)에 따라 달라지므로 정하지 않는다
TOP10 = [{"S370"}, {"S383", "S384"}, {"S382"}, {"S377"}, {"S385"}, {"S378"}, {"S376"}, {"S371", "S386"}]
CHEAP = "CHEAP"  # 종가 $5 미만이라 유니버스 밖


class Rule(unittest.TestCase):
    """missing_bars() 의 경계."""

    prev = [f"S{k:04}" for k in range(1, 1001)]

    def run_rule(self, gone, nan=()):
        close = pd.Series(10.0, index=[s for s in self.prev if s not in gone])
        close[list(nan)] = np.nan
        return notify.missing_bars(self.prev, close)

    def test_below_threshold_is_silent(self):
        self.assertEqual(self.run_rule(self.prev[-4:]), ("", []))                       # 0.4%

    def test_at_threshold_writes_health_line_only(self):
        self.assertEqual(self.run_rule(self.prev[-5:]), (" · 당일 봉 없음 5종목(0.5%)", []))

    def test_nan_close_counts_as_no_bar(self):
        self.assertEqual(self.run_rule((), nan=self.prev[-5:])[0], " · 당일 봉 없음 5종목(0.5%)")

    def test_rank_boundary_and_name(self):
        note, warn = self.run_rule(["S0200", "S0201"])
        self.assertEqual(note, "")                                                      # 0.2% — 비율은 기준 아래지만
        self.assertEqual(len(warn), 1)                                                  # 200위 안 종목이 빠지면 경고
        self.assertIn("1종목", warn[0])
        self.assertIn("S0200(200위)", warn[0])
        self.assertNotIn("S0201", warn[0])

    def test_long_list_is_cut(self):
        warn = self.run_rule(self.prev[:35])[1][0]
        self.assertIn("35종목", warn)
        self.assertIn(f"외 {35 - notify.TOP_N}", warn)
        self.assertEqual(warn.count("위)"), notify.TOP_N)

    def test_no_previous_universe(self):
        self.assertEqual(notify.missing_bars([], pd.Series(dtype=float)), ("", []))


def synth(root, drop=(), periods=270):
    """270 거래일 · N종목(+가드 밖 1종목). drop = {(종목, 뒤에서 몇 번째 날)} 의 봉을 지운다. 점수 기록은 마지막 날 하나."""
    db = root / "us_ohlcv.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE daily_ohlcv(symbol TEXT,date TEXT,close REAL,adj_close REAL,volume REAL)")
    dates = pd.bdate_range(end="2026-12-18", periods=periods).strftime("%Y%m%d").tolist()
    gone = {(s, dates[-k]) for s, k in drop}
    rows = []
    for i, d in enumerate(dates):
        for s in range(N):
            v = 20 + i * .01 * (1 + s / 25) + np.sin(i + s) * .5      # 번호가 클수록 오래 많이 오름 → 순위가 높다
            rows.append((f"S{s:03}", d, v, v, 1e9 if s == 370 and i == periods - 20 else 1e6))   # 20일 거래대금 창의 첫날에만 튄다 — 창이 하루 줄면 S370 이 1위에서 11위로 내려간다
        rows.append((CHEAP, d, 2 + np.sin(i) * .1, 2 + np.sin(i) * .1, 1e7))
    c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?)", [r for r in rows if (r[0], r[1]) not in gone])
    c.execute("CREATE TABLE score_daily(model TEXT, date TEXT, symbol TEXT, rank INTEGER, score REAL, industry TEXT)")
    c.execute("INSERT INTO score_daily VALUES ('us_mus_v0', ?, 'S001', 1, 3, NULL)", (dates[-1],))
    c.commit()
    c.close()
    return db, dates


def message(db, dates, health=("🗄 줄", []), **patches):
    out = io.StringIO()
    with contextlib.ExitStack() as st:
        for k, v in {"OHLCV_DB": db, "SEED_DB": db.parent / "absent.db", **patches}.items():
            st.enter_context(patch.object(notify, k, v))
        st.enter_context(patch.object(notify, "index_dates_for", return_value=set(dates)))
        st.enter_context(patch.object(notify, "db_health", return_value=(health[0], list(health[1]))))
        st.enter_context(contextlib.redirect_stdout(out))
        msg, day, partial = notify.build_message()
    assert not partial and day == dates[-1]
    return msg.splitlines(), out.getvalue()


class InMessage(unittest.TestCase):
    """build_message() 끝까지 — 순위 줄은 그대로이고 건강 줄 · 맨 위 줄만 달라진다."""

    def build(self, drop=(), **kw):
        with tempfile.TemporaryDirectory() as f:
            return message(*synth(pathlib.Path(f), drop), **kw)

    def test_full_day_is_unchanged(self):
        lines, _ = self.build()
        self.assertEqual(lines[0], "✅ 수집·기록 점검 이상 없음")
        self.assertIn("🗄 줄", lines)                                                  # 덧붙는 말 없음(줄 전체가 같다)
        got = [l.split("<b>")[1].split("</b>")[0] for l in lines if l[:3].strip().rstrip(".").isdigit()]
        self.assertEqual(len(got), sum(map(len, TOP10)))
        for tied in TOP10:
            self.assertEqual(set(got[:len(tied)]), tied)
            got = got[len(tied):]

    def test_guard_failing_symbol_is_not_counted(self):
        self.assertIn("🗄 줄", self.build([(CHEAP, 1)])[0])

    def test_low_ranked_missing_goes_to_health_line_only(self):
        lines, _ = self.build([("S000", 1), ("S001", 1)])                               # 400 중 2 = 0.5%, 최하위권
        self.assertIn("🗄 줄 · 당일 봉 없음 2종목(0.5%)", lines)
        self.assertEqual(lines[0], "✅ 수집·기록 점검 이상 없음")

    def test_top_ranked_missing_is_warned_with_name(self):
        lines, _ = self.build([("S399", 1)])                                            # 0.25% — 건강 줄에는 안 적힘
        self.assertIn("🗄 줄", lines)
        self.assertRegex(lines[0], r"^⚠️ <b>점검 필요</b>: 직전 순위 200 안 1종목 당일 봉 없음: S399\((23|24)위\)")   # 직전 세션(i-1)의 순위(S390 과 동점) — 오늘 순위라면 26~27위

    def test_second_day_in_a_row_is_still_warned(self):
        """이틀째 빠진 종목 — 전날 봉은 이번 실행의 7일 창이 채웠고 전날 점수 기록에는 없다(기록의 종목은 S001 하나뿐)."""
        lines, _ = self.build([("S399", 1), ("S398", 1)])
        self.assertIn("S399(", lines[0])
        self.assertIn("S398(", lines[0])

    def test_previous_bar_also_absent_is_not_counted(self):
        """전날 봉도 아직 없는 종목은 직전 유니버스에 없으므로 세지 않는다(알려진 한계 — 첫날에만 표시)."""
        self.assertEqual(self.build([("S399", 1), ("S399", 2)])[0][0], "✅ 수집·기록 점검 이상 없음")

    def test_existing_warnings_are_kept(self):
        lines, _ = self.build([("S399", 1)], health=("🗄 줄", ["먼저 있던 경고"]))
        self.assertTrue(lines[0].startswith("⚠️ <b>점검 필요</b>: 먼저 있던 경고 · 직전 순위 200 안"), lines[0])

    def test_failure_does_not_drop_the_message(self):
        def boom(*_):
            raise RuntimeError("x")
        lines, log = self.build(missing_bars=boom)
        self.assertEqual(lines[0], "✅ 수집·기록 점검 이상 없음")
        self.assertIn("🗄 줄", lines)
        self.assertIn("::warning::당일 봉 없는 종목 점검 실패(비치명): x", log)

    def test_short_history_skips_the_check(self):
        """직전 세션의 252거래일 전이 없으면 재지 않는다(음수 위치가 뒤쪽 날짜로 돌아가지 않게)."""
        with tempfile.TemporaryDirectory() as f:
            db, dates = synth(pathlib.Path(f), [("S399", 1)], periods=250)
            lines, _ = message(db, dates)
        self.assertEqual(lines[0], "✅ 수집·기록 점검 이상 없음")


if __name__ == "__main__":
    unittest.main()
