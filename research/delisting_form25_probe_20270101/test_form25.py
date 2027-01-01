# -*- coding: utf-8 -*-
"""Form 25 · 15 시제품 시험. 네트워크 0 · 지어낸 서류만 쓴다.   python -m pytest research/delisting_form25_probe_20270101 -q"""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import form25 as F             # noqa: E402
import sec_polite as P         # noqa: E402
import sidecar as S            # noqa: E402


def wrap(form, body, cik="0000000123", name="EXAMPLE CORP", filed="20300105"):
    return (f"<SEC-HEADER>x\nACCESSION NUMBER:\t\t0000000001-30-000001\nCONFORMED SUBMISSION TYPE:\t{form}\nFILED AS OF DATE:\t\t{filed}\n\nSUBJECT COMPANY:\n\n\tCOMPANY DATA:\n"
            f"\t\tCOMPANY CONFORMED NAME:\t\t\t{name}\n\t\tCENTRAL INDEX KEY:\t\t\t{cik}\n\nFILED BY:\n\n\tCOMPANY DATA:\n\t\tCOMPANY CONFORMED NAME:\t\t\tNasdaq Stock Market LLC\n\t\tCENTRAL INDEX KEY:\t\t\t0001354457\n"
            f"</SEC-HEADER>\n<DOCUMENT>\n<TYPE>{form}\n<SEQUENCE>1\n<TEXT>\n{body}\n</TEXT>\n</DOCUMENT>\n")


def nse(title, rule):
    return wrap("25-NSE", f"<XML><notificationOfRemoval><exchange><cik>0001354457</cik><entityName>Nasdaq Stock Market LLC</entityName></exchange><issuer><cik>0000000123</cik><entityName>EXAMPLE CORP</entityName></issuer>"
                f"<descriptionClassSecurity>{title}</descriptionClassSecurity><ruleProvision>17 CFR 240.12d2-2{rule}</ruleProvision></notificationOfRemoval></XML>")


def form25(title, on, x="&#9746;", o="&#9744;"):
    rows = "".join(f"<p>{x if r == on else o} 17 CFR 240.12d2-2{r}</p>" for r in ("(a)(1)", "(a)(2)", "(a)(3)", "(a)(4)"))
    rows += f"<p>{x if on == '(b)' else o} Pursuant to 17 CFR 240.12d2-2(b), the Exchange has complied with its rules</p>"
    rows += f"<p>{x if on == '(c)' else o} Pursuant to 17 CFR 240.12d2-2(c), the Issuer has complied with the requirements of 17 CFR 240.12d2-2(c) governing voluntary withdrawal</p>"
    return wrap("25", f"<html><p>(Address of Issuer's principal executive offices)</p><p>{title}</p><p>(Description of class of securities)</p><p>Please place an X in the box</p>{rows}</html>")


def form15(title, on, holders="37", x="x", tail=""):
    rules = ("Rule 12g-4(a)(1)", "Rule 12g-4(a)(2)", "Rule 12h-3(b)(1)(i)", "Rule 12h-3(b)(1)(ii)", "Rule 15d-6", "Rule 15d-22(b)")
    rows = "".join(f"<tr><td>{r}</td><td>{x if r in on else '&#168;'}</td></tr>" for r in rules)
    return wrap("15-12G", f"<html><p>(Address, including telephone number, of registrant's principal\nexecutive offices)</p><p>{title}</p><p>(Title of each class of securities covered by this Form)</p><p>None</p><table>{rows}</table>"
                f"<p>Approximate number of holders of record as of the certification or notice date: {holders}</p><p>{tail}</p></html>")


@pytest.mark.parametrize("rule,reason", [("(a)(1)", "redeemed"), ("(a)(2)", "redeemed"), ("(a)(3)", "converted"), ("(a)(4)", "extinguished"), ("(b)", "struck"), ("(c)", "voluntary")])
def test_reason_from_exchange_and_issuer_forms(rule, reason):
    for text in (nse("Common Stock", rule), form25("Common Stock, $0.01 par value", rule), form25("Common Stock", rule, "x", "&#168;")):
        p = F.parse(text)
        assert (p["cik"], p["rules"], p["reason"], p["kinds"]) == (123, [rule], reason, ["common"])


def test_unreadable_boxes_are_not_guessed():
    p = F.parse(form25("Common Stock", "없음"))
    assert p["rules"] == [] and p["reason"] is None
    assert F.parse(wrap("25", "<html>nothing here</html>"))["title"] is None
    with pytest.raises(ValueError):
        F.parse(wrap("8-K", ""))


def test_form15_marks_after_the_rule():
    p = F.parse(form15("Common Stock, par value $0.001", {"Rule 12g-4(a)(1)", "Rule 12h-3(b)(1)(i)"}, tail="merged with and into Parent"))
    assert p["rules"] == ["12g-4(a)(1)", "12h-3(b)(1)(i)"] and p["holders"] == 37 and p["merger"] is True and p["reason"] is None
    assert [F.parse(form15("Common Stock", set(), h))["holders"] for h in ("None", "One", "1,204", "see note")] == [0, 1, 1204, None]


@pytest.mark.parametrize("title,want", [
    ("Common Stock", {"common"}), ("Class A Ordinary Shares", {"common"}), ("American Depositary Shares, each representing ten ordinary shares", {"common"}), ("Common Units representing limited partner interests", {"common"}),
    ("Warrants to purchase Common Stock", {"warrant"}), ("Redeemable warrants, each exercisable for one share of Class A common stock", {"warrant"}), ("Preferred Stock Purchase Rights", {"right"}),
    ("Depositary Shares, each representing a 1/40th interest in a share of Preferred Stock", {"preferred"}), ("4.5% Senior Notes due 2035", {"debt"}), ("Units, each consisting of one share of common stock and one warrant", {"unit"}),
    ("Class A common stock; Warrants; Units", {"common", "warrant", "unit"}), (None, set())])
def test_kinds(title, want):
    assert F.kinds(title) == want


def row(form, company, cik, accn="0000000001-30-000001", filed="2030-01-05"):
    return f"{form:<17}{company:<62}{cik:<12}{filed}  edgar/data/{cik}/{accn}.txt         \n"


def test_index_keeps_the_company_not_the_exchange():
    a, b = row("25-NSE", "Nasdaq Stock Market LLC", 1354457), row("25-NSE", "EXAMPLE CORP", 123)
    for lines in ([a, b], [b, a]):
        got = F.companies(F.index_rows(["Form Type   Company Name\n", "-----\n", *lines, row("253G2", "OTHER", 9, "0000000002-30-000001"), row("8-K", "OTHER", 9, "0000000003-30-000001")]))
        assert [(r["cik"], r["form"]) for r in got] == [(123, "25-NSE")]


def test_index_keeps_every_co_filer():
    got = F.companies(F.index_rows([row("15-12G", "SUB LLC", 5), row("15-12G", "PARENT INC", 6), row("15-12G", "PARENT INC", 6)]))
    assert [r["cik"] for r in got] == [5, 6]


@pytest.mark.parametrize("x,o", [("X", "___"), ("(X)", "( )"), ("&#10003;", ""), ("[X]", "[ ]"), ("&#254;", "&#168;")])
@pytest.mark.parametrize("rule,reason", [("(a)(1)", "redeemed"), ("(a)(3)", "converted"), ("(b)", "struck"), ("(c)", "voluntary")])
def test_mark_is_not_shifted_to_the_neighbour(x, o, rule, reason):
    p = F.parse(form25("Common Stock", rule, x, o))
    assert (p["rules"], p["reason"]) == ([rule], reason)


def test_symbols():
    assert [F.clean_symbol(s) for s in ('"ABC"', "NYSE: ABC", "brk.b", "$FEED", "ABC, ABCW", "NONE", "N/A", "", None, "TOOLONGNAME")] == ["ABC", "ABC", "BRK-B", "FEED", "ABC", None, None, None, None, None]
    assert [F.clean_symbol(s) for s in ("TSX: ABC", "NASDAQ GS: ABC", "(NYSE) ABC", "NYSEAMERICAN: ABC", "AMEX", "NOT APPLICABLE")] == ["ABC", "ABC", "ABC", "ABC", None, None]
    assert F.link([("ABC", "2029-06-01"), ("ABC", "2030-01-09")], "2030-01-05") == "ABC"      # 접수 앞뒤로 모두 신고가 있는 회사
    hist = [("OLD", "2028-01-01"), ("MID", "2029-12-01"), ("NEXT", "2030-02-01")]
    assert F.link(hist, "2030-01-05") == "MID"          # 접수 뒤에 나온 코드는 쓰지 않는다
    assert F.link(hist, "2027-01-05") is None


class Fake:
    def __init__(self, status=200, body=b"ok"):
        self.status, self.body, self.calls = status, body, []

    def get(self, url, headers, timeout, stream):
        self.calls.append((url, headers))
        f = self

        class R:
            status_code = f.status
            __enter__ = lambda s: s
            __exit__ = lambda s, *a: None
            iter_content = lambda s, n: iter([f.body])
        return R()


def polite(tmp_path, fake, **k):
    now, naps = [0.0], []

    def sleep(s):
        naps.append(s)
        now[0] += s
    return P.Polite(tmp_path / "w", session=fake, sleep=sleep, mono=lambda: now[0], agent="secret-agent", **k), naps


def test_polite_cap_cache_gap_and_no_identity_on_disk(tmp_path):
    fake = Fake()
    p, naps = polite(tmp_path, fake, cap=2)
    p.get("/a", "a"), p.get("/a", "a"), p.get("/b", "b")
    assert len(fake.calls) == 2 and sum(naps) >= P.GAP_S >= 0.5          # 같은 것은 다시 묻지 않고, 초당 2회를 넘지 않는다
    with pytest.raises(P.Stop):
        p.get("/c", "c")
    with pytest.raises(P.Stop):                                          # 상한은 실행을 나눠도 이어진다
        polite(tmp_path, fake, cap=2)[0].get("/c", "c")
    assert not any(b"secret-agent" in f.read_bytes() for f in (tmp_path / "w").rglob("*") if f.is_file())


@pytest.mark.parametrize("fake", [Fake(403), Fake(429), Fake(200, b"Your Request Originates from an Undeclared Automated Tool")])
def test_polite_stops_when_blocked(tmp_path, fake):
    p, _ = polite(tmp_path, fake)
    with pytest.raises(P.Stop):
        p.get("/a", "a")
    assert not (tmp_path / "w/a").exists()


def test_no_request_without_identity(tmp_path):
    fake = Fake()
    with pytest.raises(P.Stop):
        P.Polite(tmp_path, session=fake, agent="").get("/a", "a")
    assert not fake.calls


def test_sidecar_never_touches_the_main_db(tmp_path):
    for name in [*S.MAIN, "US_EVENTS.DB", "us_events.db."]:
        with pytest.raises(ValueError):
            S.build(tmp_path / name, [])
    ev = tmp_path / "data/us_events.db"
    ev.parent.mkdir()
    con = sqlite3.connect(ev)
    con.execute("CREATE TABLE event_ledger (accession_no TEXT, cik INTEGER)")
    con.execute("INSERT INTO event_ledger VALUES ('x', 123)")
    con.commit()
    con.close()
    with pytest.raises(ValueError):                                      # 운영 DB 옆 폴더에도 만들지 않는다(러너에서는 통째로 공개 Release 에 올라간다)
        S.build(ev.parent / "us_delist.db", [])
    with pytest.raises(ValueError):
        S.build(ev.parent / "sub/us_delist.db", [])
    before = ev.read_bytes()
    (tmp_path / "side").mkdir()
    dest = tmp_path / "side/us_delist.db"
    S.build(dest, [F.parse(nse("Common Stock", "(b)"))])
    with pytest.raises(ValueError):                                      # 이미 있는 DB 에는 손대지 않는다
        S.build(dest, [])
    twin = F.parse(nse("Common Stock", "(b)"))
    with pytest.raises(sqlite3.IntegrityError):
        S.build(tmp_path / "side/bad.db", [twin, twin])
    assert sorted(f.name for f in dest.parent.iterdir()) == ["us_delist.db"]      # 도중에 실패하면 아무것도 남기지 않는다
    con = S.attach(dest, ev)
    assert con.execute("SELECT x.reason, x.has_common, x.effective_est FROM event_ledger e JOIN d.delist_filing x USING (cik)").fetchall() == [("struck", 1, "2030-01-15")]
    for q in ("DELETE FROM event_ledger", "DELETE FROM d.delist_filing"):
        with pytest.raises(sqlite3.OperationalError):
            con.execute(q)
    con.close()
    assert ev.read_bytes() == before
