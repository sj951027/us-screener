# -*- coding: utf-8 -*-
"""판정 규칙과 요청 모듈 시험 — 지어낸 자료만 쓴다(네트워크 0 · 실제 키 0)."""
import datetime as dt

import pytest

import p01_tickers_match as p
from vendor_polite import Polite, Stop

FAKE_KEY = "k" * 32


def row(**kw):
    base = dict(table="stocks", permaticker="1", ticker="ABC", category="Domestic Common Stock", isdelisted="Y", figi="",
                firstpricedate="2020-01-02", lastpricedate="2024-05-10", relatedtickers="",
                secfilings="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000012345")
    return dict(base, **kw)


def test_cik_of():
    assert p.cik_of(row()["secfilings"]) == 12345
    assert p.cik_of("") is None and p.cik_of(None) is None


def test_base_ticker():
    assert p.base_ticker("AXNX1") == "AXNX" and p.base_ticker("AXNX") == "AXNX" and p.base_ticker("") == ""


def test_judge_gap_and_early_end():
    fs, ls = dt.date(2023, 7, 31), dt.date(2024, 4, 30)
    assert p.judge(row(), fs, ls) == (True, 10)
    assert p.judge(row(lastpricedate="2024-03-01"), fs, ls)[0] is False          # 끝부분이 빔
    assert p.judge(row(firstpricedate="2024-06-01", lastpricedate="2026-01-02"), fs, ls)[0] is False   # 우리 기간 뒤에 시작 = 남의 종목
    assert p.judge(row(lastpricedate=""), fs, ls) == (False, None)


def test_pick_prefers_our_symbol_then_common():
    ls = dt.date(2024, 4, 30)
    a, b, c = row(ticker="ABC1"), row(ticker="ABC.P", category="Domestic Preferred Stock"), row(ticker="XYZ")
    assert p.pick([c, b, a], "ABC", ls) is a
    assert p.pick([], "ABC", ls) is None


def test_measure_counts_match_and_reuse():
    missing = [dict(cik="12345", symbol="ABC", first_seen="2023-07-31", last_seen="2024-04-30", guard_est="1"),
               dict(cik="777", symbol="ZZZ", first_seen="2023-07-31", last_seen="2024-04-30", guard_est="0")]
    tickers = [row(ticker="ABC1"), row(ticker="ABC", permaticker="2", isdelisted="N", firstpricedate="2025-01-02", lastpricedate="2026-12-31",
                                       secfilings="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000099999"),
               row(table="fundamentals", ticker="ZZZ", secfilings="...CIK=0000000777")]
    res, detail = p.measure(missing, tickers)
    S = res["S"]
    assert (S["all"], S["guard"], S["ok"], S["ok_guard"], S["suffixed"], S["sym_other_co_live"]) == (2, 1, 1, 1, 1, 1)
    assert detail[1]["cik_hit"] == 0                                              # 가격 표가 아닌 행은 이음이 아니다
    text, passed = p.report(res, "시험")
    assert passed and "1/2 = 50.0%" in text


class Resp:
    def __init__(self, status, content=b"", location=None):
        self.status_code, self.content, self.headers = status, content, ({"Location": location} if location else {})


class Sess:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=None):
        self.calls.append((url, dict(params or {}), dict(headers or {}), allow_redirects))
        return self.answers.pop(0)


def polite(tmp_path, answers, key=FAKE_KEY, cap=10):
    s = Sess(answers)
    return Polite(tmp_path / "work", cap=cap, session=s, sleep=lambda x: None, key=key), s


def test_polite_redirect_without_key_and_log_has_no_key(tmp_path):
    pl, s = polite(tmp_path, [Resp(302, location="https://files.example/t.zip?sig=1"), Resp(200, b"ZIP")])
    dest = pl.get("/data/tickers", "t.zip", {"years": "full", "api_key": "should-be-dropped"})
    assert dest.read_bytes() == b"ZIP" and pl.used() == 2
    assert s.calls[0][2] == {"x-api-key": FAKE_KEY} and "api_key" not in s.calls[0][1] and s.calls[0][3] is False
    assert s.calls[1][2] == {} and s.calls[1][1] == {}                            # 파일 주소에는 키를 보내지 않는다
    log = pl.log.read_text(encoding="utf-8")
    assert FAKE_KEY not in log and "files.example" not in log and FAKE_KEY not in repr(pl)
    assert pl.get("/data/tickers", "t.zip") == dest and pl.used() == 2             # 이미 있으면 다시 묻지 않는다


def test_polite_stops(tmp_path):
    with pytest.raises(Stop):
        polite(tmp_path / "a", [], key="")[0].get("/data/tickers", "t.zip")       # 키 없음
    with pytest.raises(Stop):
        polite(tmp_path / "b", [Resp(403)])[0].get("/data/tickers", "t.zip")       # 무료 범위 밖
    pl, s = polite(tmp_path / "c", [Resp(401), Resp(401)])
    with pytest.raises(Stop):
        pl.get("/data/tickers", "t.zip")                                          # 헤더 → 인자 한 번만 재시도 뒤 멈춤
    assert len(s.calls) == 2 and s.calls[1][1].get("api_key") == FAKE_KEY and FAKE_KEY not in pl.log.read_text(encoding="utf-8")
    pl, s = polite(tmp_path / "d", [Resp(500), Resp(200, b"x")], cap=1)
    assert pl.get("/data/tickers", "t.zip") is None
    with pytest.raises(Stop):
        pl.get("/data/tickers", "t.zip")                                          # 상한
