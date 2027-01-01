# -*- coding: utf-8 -*-
"""q02_count 의 판정 규칙 시험. 지어낸 DB 만 쓴다 · 네트워크 0.   python -m pytest research/delisting_quarters_20270102 -q"""
import datetime as dt
import random
import sqlite3
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import q01_fetch as Q1         # noqa: E402
import q02_count as Q          # noqa: E402

DAYS = [d.strftime("%Y%m%d") for d in (dt.date(2023, 7, 17) + dt.timedelta(days=i) for i in range(400)) if d.weekday() < 5]
SETTLE = DAYS[9::10]


@pytest.fixture
def D(tmp_path):
    f, o, rng = sqlite3.connect(tmp_path / "us_fundamentals.db"), sqlite3.connect(tmp_path / "us_ohlcv.db"), random.Random(1)
    f.execute("CREATE TABLE cik_ticker (cik INTEGER, ticker TEXT, name TEXT, updated TEXT)")
    f.execute("CREATE TABLE insider_tx (issuer_cik INTEGER, symbol TEXT, filed TEXT, code TEXT, price REAL)")
    f.executemany("INSERT INTO cik_ticker VALUES (?,?,?,'2026-12-29')", [(1, "AAPL", "Apple"), (11, "NEW", "Renamed Corp"), (21, "OIL", "OilCo Holdings"), (31, "COIN", "Coin Inc"), (41, "HEIR", "Other Name Corp"), (51, "IPO", "Ipo Inc")])
    f.executemany("INSERT INTO insider_tx VALUES (?,?,?,?,?)", [
        (11, "OLD", "2023-08-01", "S", 20), (12, "DEAD", "2023-08-01", "S", 20), (12, "DEAD", "2024-06-05", "M", 1), (20, "OIL", "2023-08-01", "S", 90), (30, "COIN", "2023-08-01", "S", 10),
        (40, "GONE", "2023-08-01", "S", 9), (51, "IPO", "2024-07-20", "S", 9), (60, "QUIET", "2020-01-05", "S", 9)])
    o.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume INTEGER)")
    o.execute("CREATE TABLE short_interest (settlement_date TEXT, symbol TEXT, avg_daily_vol REAL, market TEXT)")
    vol = {s: [rng.randint(10**5, 10**7) for _ in DAYS] for s in ("AAPL", "NEW", "OIL", "COIN", "HEIR", "IPO")}
    for s, v in vol.items():
        o.executemany("INSERT INTO daily_ohlcv VALUES (?,?,10,?)", [(s, d, x) for d, x in zip(DAYS, v) if s != "IPO" or d >= "20240701"])

    def si(code, source, times=1.0, market="NYSE"):            # source 의 거래량으로 FINRA 행을 만든다. None 이면 무관한 거래량
        for i, d in enumerate(SETTLE):
            v = vol[source][10 * i:10 * i + 10] if source else [rng.randint(10**5, 10**7)]
            o.execute("INSERT INTO short_interest VALUES (?,?,?,?)", (d, code, times * sum(v) / len(v), market))
    si("AAPL", "AAPL"), si("OLD", "NEW"), si("DEAD", None), si("OIL", "OIL"), si("COIN", None), si("GONE", "HEIR", 4.0), si("IPO", None), si("QUIET", None), si("PINK", None, market="OTC")
    o.execute("INSERT INTO short_interest VALUES ('\"2026091','BAD',1,'NYSE')")
    for c in (f, o):
        c.commit()
        c.close()
    return Q.Data(tmp_path)


@pytest.mark.parametrize("code,cik,want", [
    ("OLD", 11, "NEW"),        # 코드만 바뀐 회사
    ("DEAD", 12, None),        # 사라진 회사
    ("OIL", 20, "OIL"),        # 지주회사 전환: 회사 번호는 바뀌었지만 거래량이 같다
    ("COIN", 30, None),        # 남이 가져간 코드: 거래량이 다르다
    ("GONE", 40, "HEIR")])     # 번호 · 코드 · 이름이 모두 바뀐 승계. 분할로 비가 4배여도 일정하면 같은 증권이다
def test_same_security_by_volume(D, code, cik, want):
    assert D.who(code, "2024-01-15") == cik
    assert D.find(cik, code, sorted(D.si[code])) == want


def test_short_history_is_not_searched_freely(D):
    assert D.find(40, "GONE", [3, 4, 5, 6]) is None and D.find(40, "GONE", list(range(3, 11))) == "HEIR" and D.find(20, "OIL", [3, 4, 5]) == "OIL"


def test_who(D):
    assert D.who("DEAD", "2022-09-01") == 12 and D.who("DEAD", "2022-01-01") is None and D.who("DEAD", "2027-01-01") is None and D.who("ZZZ", "2024-01-15") is None
    assert D.who("IPO", "2024-01-15") is None and D.who("IPO", "2024-07-15") == 51      # 상장 전의 그 코드는 남의 것이다
    assert D.who("QUIET", "2024-01-15") is None
    D.exit[60] = "2024-05-01"                                                            # 신고가 끊긴 지 오래여도 뒤에 Form 25 를 냈으면 잇는다
    assert D.who("QUIET", "2024-01-15") == 60 and D.who("QUIET", "2024-06-01") is None


def test_list_excludes_otc_and_broken_dates(D):
    assert "PINK" not in D.si and "BAD" not in D.si and len(D.dates) == len(SETTLE)


def test_price_hint_ignores_option_exercise_and_old_prices(D):
    assert D.last_price(12, "2024-07-31") == 20 and D.last_price(12, "2025-07-31") is None


def test_sort_and_quarters():
    assert [Q.sort_of(n) for n in ("Example Acquisition Corp. II", "Tortoise Energy Fund", "MARATHON OIL CORP", None)] == ["스팩", "펀드", "영업회사 등", "이름 모름"]
    assert len(Q1.QUARTERS) == 14 and Q1.QUARTERS[0] == (2023, 3) and Q1.QUARTERS[-1] == (2026, 4)


def test_counts_end_to_end(D):
    table, comp, lost = Q.by_finra(D, {}, lambda *a: None)
    assert {r["symbol"] for r in comp} == {"DEAD", "COIN"} and table[0]["빠짐"] == 2 and table[0]["정본에 있음"] == 3      # AAPL 은 내부자 신고가 없어 분모에도 없다
