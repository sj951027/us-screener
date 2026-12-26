# -*- coding: utf-8 -*-
"""이슈 #17 연구용 복원 헬퍼(us_split_restore) — 네트워크 0, 메모리 DB."""
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import us_split_restore as r  # noqa: E402


def db(series, splits):
    c = sqlite3.connect(":memory:")
    for d in r.oc.DDL:
        c.execute(d)
    for s, rows in series.items():
        c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,0,0,0,?,?,?)", [(s, d, p, p, v) for d, p, v in rows])
    c.executemany("INSERT INTO split_events (symbol, date, ratio) VALUES (?,?,?)", splits)
    c.commit()
    return c


class Restore(unittest.TestCase):
    def test_moved_plain_double_and_untouched(self):
        c = db({"MOV": [("20251231", 1.0, 5000), ("20260102", 50.0, 100), ("20260914", 40.0, 100), ("20260915", 41.0, 100)],   # 1:50, 20260102 이후만 조정
                "RAW": [("20261117", 0.1, 3500), ("20261118", 4.2, 100), ("20261119", 3.8, 100)],                            # 1:35 미반영 + 그날 실제 +20%
                "DBL": [("20260907", 120.0, 100), ("20260908", 3.0, 4000), ("20260909", 3.1, 4000)],                               # 1:40 두 번 반영
                "FWD": [("20261113", 80.0, 100), ("20261116", 19.0, 400)],                                                    # 4:1 미반영
                "GOOD": [("20261117", 3.5, 100), ("20261118", 4.2, 100)]},
               [("MOV", "20260914", 0.02), ("RAW", "20261118", 1 / 35), ("DBL", "20260908", 1 / 40), ("FWD", "20261116", 4.0), ("GOOD", "20261118", 1 / 35)])
        want = {"MOV": ([50.0, 50.0, 40.0, 41.0], [100, 100, 100, 100]), "RAW": ([3.5, 4.2, 3.8], [100, 100, 100]),
                "DBL": ([3.0, 3.0, 3.1], [4000, 4000, 4000]), "FWD": ([20.0, 19.0], [400, 400]), "GOOD": ([3.5, 4.2], [100, 100])}
        before = c.execute("SELECT * FROM daily_ohlcv ORDER BY symbol, date").fetchall()
        for s, (px, vol) in want.items():
            df, fixes, left = r.restored(c, s)
            for col in ("close", "adj_close"):
                for a, b in zip(df[col], px):
                    self.assertAlmostEqual(a, b, places=9, msg=s)
            for a, b in zip(df["volume"], vol):
                self.assertAlmostEqual(a, b, places=6, msg=s)
            self.assertEqual((len(fixes), left), (0 if s == "GOOD" else 1, []), s)
        self.assertEqual(before, c.execute("SELECT * FROM daily_ohlcv ORDER BY symbol, date").fetchall())   # DB 는 그대로
        self.assertEqual(set(r.residual_symbols(c)), {"MOV", "RAW", "DBL", "FWD"})

    def test_unknown_ratio_is_reported_not_fixed(self):
        c = db({"NOR": [("20261117", 0.1, 3500), ("20261118", 4.2, 100)], "NOE": [("20261216", 0.02, 9000), ("20261218", 1.14, 100)],
                "FAR": [("20250128", 0.0001, 100), ("20250129", 6.25, 100)]}, [("NOR", "20261118", None), ("FAR", "20250129", 0.5)])   # FAR: 62,500배는 1:2 로 설명되지 않는다
        for s, d in (("NOR", "20261118"), ("NOE", "20261218"), ("FAR", "20250129")):
            df, fixes, left = r.restored(c, s)
            self.assertEqual((fixes, [x[0] for x in left]), ([], [d]))
            self.assertEqual(list(df["close"]), [x[0] for x in c.execute("SELECT close FROM daily_ohlcv WHERE symbol=? ORDER BY date", (s,))])

    def test_correct_history_is_left_alone(self):
        """실측에서 헬퍼 초안이 망가뜨린 모양: 실제 급등(GCTK) · 거래량 0 인 자리표시 행(MGN · DFSC)."""
        c = db({"GCTK": [("20261023", 8.0, 1000), ("20261026", 16.0, 95000), ("20261027", 15.0, 50000)],
                "MGN": [("20260904", 120.0, 2247), ("20260908", 3.0, 0), ("20260909", 8.28, 9597620)],
                "DFSC": [("20250422", 4.557, 137033), ("20250423", 0.217, 0), ("20250424", 6.0, 1479400)]},
               [("GCTK", "20261026", 0.5), ("MGN", "20260908", 1 / 40), ("DFSC", "20250423", 1 / 21)])
        for s, d in (("GCTK", "20261026"), ("MGN", "20260908"), ("DFSC", "20250423")):
            df, fixes, left = r.restored(c, s)
            self.assertEqual((fixes, [x[0] for x in left]), ([], [d]), s)
            self.assertEqual(list(df["close"]), [x[0] for x in c.execute("SELECT close FROM daily_ohlcv WHERE symbol=? ORDER BY date", (s,))])

    def test_one_step_is_fixed_once(self):
        """같은 비율의 분할 둘 · 효력일 행이 없는 분할 · 크기가 다른 둘이 함께 빠진 단차 — 한 단차에 배수는 한 번."""
        tail = [(d, 10.0, 1000) for d in ("20260602", "20260901", "20260902")]
        c = db({"EQ": [("20251231", 1.0, 10000), ("20260102", 10.0, 1000), *tail], "GAPD": [("20260601", 1.0, 10000), ("20260604", 10.0, 1000), ("20260902", 10.0, 1000)],
                "SUM": [("20251231", 0.04, 250000), ("20260102", 10.0, 1000), *tail]},
               [("EQ", "20260602", 0.1), ("EQ", "20260902", 0.1), ("GAPD", "20260602", 0.1), ("GAPD", "20260902", 0.1), ("SUM", "20260602", 0.2), ("SUM", "20260902", 0.02)])
        for s in ("EQ", "GAPD"):
            df, fixes, left = r.restored(c, s)
            self.assertEqual((len(fixes), left), (1, []), s)
            self.assertAlmostEqual(df["close"][0], 10.0)
        df, fixes, left = r.restored(c, "SUM")
        self.assertEqual((len(fixes), [(d, round(k, 6)) for d, k in left]), (1, [("20260102", 5.0)]))   # 남은 5배를 알린다

    def test_no_write_statements(self):
        src = Path(r.__file__).read_text(encoding="utf-8").upper()
        for verb in ("INSERT INTO", "UPDATE ", "DELETE FROM", "REPLACE INTO", "DROP ", "ALTER "):
            self.assertNotIn(verb, src)


if __name__ == "__main__":
    unittest.main()
