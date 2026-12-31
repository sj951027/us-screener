# -*- coding: utf-8 -*-
"""424B5 2단계 초안의 단위 시험 — 네트워크 0 · 운영 DB 0. 수집기와 배지는 diff 를 적용한 사본, 세계(World)는 수집기 시험의 것을 그대로 쓴다.
사용: python test_stage2.py [시험 묶음 …]"""
import collections
import contextlib
import io
import json
import os
import runpy
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import patched

L, S, B = patched.use()
sys.path.insert(1, str(patched.ROOT / "research"))
import test_event_ledger_20261229 as E                                   # noqa: E402 — World · started
sys.path.insert(1, str(patched.ROOT / "research" / "m4_ledger_consumer_20261229"))
import test_mine_badges as T                                             # noqa: E402 — Base(원장 만들기)

OLD_L = patched.original(patched.COLLECTOR, "old_collector")
OLD_B = patched.original(patched.BADGES, "old_badges")
MON, TUE_RUN, WED_RUN, THU_RUN, FRI_RUN = E.MON, E.TUE_RUN, E.WED_RUN, E.THU_RUN, "2027-01-01 03:45"
FILLER = "<p>" + "This prospectus supplement describes the terms of the offering and other matters. " * 80 + "</p>"
DOCS = {
    "debt": "<p>$500,000,000</p><p>5.250% Senior Notes due 2036</p>",
    "common": "<p>12,500,000 Shares</p><p>Common Stock</p><p>We are offering 12,500,000 shares of our common stock.</p>",
    "atm": "<p>Up to $150,000,000</p><p>Common Stock</p><p>We have entered into an at-the-market sales agreement with the agent.</p>",
    "preferred": "<p>4,000,000 Shares</p><p>6.50% Series A Cumulative Preferred Stock</p>",
}


def page(kind, pad=FILLER):
    return f"<html><head><title>424B5</title></head><body>{DOCS[kind]}{pad}</body></html>".encode()


def offer(w, n, day=MON, kind="debt", cik=1, body=None, **k):
    return w.file(cik, f"0000000099-26-{n:06d}", "424B5", day, xml=body if body is not None else page(kind), **k)


def kinds(w):
    return {a: json.loads(c)["kind"] for a, c in w.q("SELECT accession_no, content FROM event_text WHERE kind='sensor'")}


class Flow(unittest.TestCase):
    """대기열 → 받기 → 판정."""

    def test_four_kinds_stored_and_queue_emptied(self):
        w = E.started()
        w.day(MON)
        accs = {offer(w, i, kind=k): k for i, k in enumerate(DOCS, 1)}
        _, out, flag = w.run(TUE_RUN)
        self.assertEqual((kinds(w), flag, w.q("SELECT COUNT(*) FROM fetch_queue")), (accs, "", [(0,)]), out)
        self.assertEqual(w.q("SELECT kind, producer, producer_ver, source_doc, COUNT(*) FROM event_text GROUP BY 1,2,3,4"),
                         [("raw_snippet", "html_head", "1", "main.htm", 4), ("sensor", "rules_424b5", S.PRODUCER_VER, "main.htm", 4)])
        self.assertEqual(sum("000000009926" in p for p in w.xml_paths()), 4)
        dil = {a for a, c in w.q("SELECT accession_no, content FROM event_text WHERE kind='sensor'") if json.loads(c)["dilutive"]}
        self.assertEqual({accs[a] for a in dil}, {"common", "atm"})
        done, left, failed, note = w.q("SELECT done, left_cnt, failed, note FROM ledger_run_step WHERE step='mine_doc' ORDER BY run_id DESC LIMIT 1")[0]
        self.assertEqual((done, left, failed, json.loads(note)["requests"]), (4, 0, 0, 4))
        self.assertEqual(w.q("SELECT COUNT(*) FROM event_text t JOIN event_ledger e USING (accession_no) WHERE t.created_at < e.first_seen_at"), [(0,)])      # known_at 이 처음 본 시각보다 앞설 수 없다

    def test_reads_only_the_head(self):
        w = E.started()
        big = page("common") + b"<p>Senior Notes due 2040 " + b"x" * 5_000_000
        pulled = []

        class Reply(E.Reply):
            def iter_content(self, chunk_size):
                for b in super().iter_content(chunk_size):
                    pulled.append(len(b))
                    yield b
        acc = offer(w, 1, body=big)
        w.faults[f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm"] = [Reply(200, big)]
        w.day(MON)
        w.run(TUE_RUN)
        self.assertLessEqual(sum(pulled), S.HEAD + (1 << 14))
        meta = json.loads(w.q("SELECT meta FROM event_text WHERE kind='raw_snippet'")[0][0])
        self.assertEqual((meta["head_bytes"], meta["more"], meta["chars"] <= S.SNIPPET, kinds(w)[acc]), (S.HEAD, True, True, "common"))

    def test_exactly_128kb_is_not_more(self):
        for n, more in ((S.HEAD - 1, False), (S.HEAD, False), (S.HEAD + 1, True)):
            sec = mock.Mock(mono=lambda: 0.0)
            sec.get.return_value = E.Reply(200, b"a" * n)
            kind, body, got = S.get_head(sec, "/x")
            self.assertEqual((kind, len(body), got), ("ok", min(n, S.HEAD), more))

    def test_cut_inside_tag_or_character(self):
        body = page("debt", "") + "<p>가나다</p>".encode()
        for cut in range(len(body) - 14, len(body)):
            self.assertEqual(S.verdict(S.snippet(body[:cut]))["kind"], "debt")

    def test_outside_universe_is_not_fetched_until_it_enters(self):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1, cik=2, kind="atm")
        w.run(TUE_RUN)
        self.assertEqual((kinds(w), w.q("SELECT COUNT(*) FROM fetch_queue")), ({}, [(0,)]))
        o = sqlite3.connect(w.dir / "us_ohlcv.db")
        o.execute("INSERT INTO score_daily VALUES ('us_mus_v0','20261223','BBB')")
        o.commit()
        o.close()
        w.day("2026-12-29")
        w.run(WED_RUN)
        self.assertEqual(kinds(w), {acc: "atm"})

    def test_baseline_rows_are_filled_too(self):
        w = E.World()
        for d in ("2026-12-21", "2026-12-22", "2026-12-23"):
            w.day(d)
        acc = offer(w, 1, day="2026-12-22", kind="preferred")
        w.run("2026-12-24 03:45")
        self.assertEqual(kinds(w), {acc: "preferred"})

    def test_second_run_asks_nothing_again(self):
        w = E.started()
        w.day(MON)
        offer(w, 1)
        w.run(TUE_RUN)
        before = w.q("SELECT * FROM event_text")
        w.run("2026-12-29 09:00", "2026-12-29 03:01")
        self.assertEqual((w.q("SELECT * FROM event_text"), [p for p in w.xml_paths() if "000000009926" in p]), (before, []))

    def test_one_filing_in_two_companies_is_one_request(self):
        w = E.started(universe=("AAA", "BBB"))
        w.day(MON)
        offer(w, 1)
        offer(w, 1, cik=2)
        w.run(TUE_RUN)
        self.assertEqual((len(kinds(w)), sum("000000009926" in p for p in w.xml_paths())), (1, 1))

    def test_new_rules_rejudge_without_network(self):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1)
        w.run(TUE_RUN)
        w.day("2026-12-29")
        with mock.patch.object(S, "PRODUCER_VER", "v2"), mock.patch.object(S.R, "classify", lambda t, n=5000: ("other", True, "새 규칙")):
            w.run(WED_RUN)
        self.assertEqual([p for p in w.xml_paths() if "000000009926" in p], [])
        self.assertEqual(sorted(w.q("SELECT producer_ver, json_extract(content,'$.kind') FROM event_text WHERE kind='sensor'")), sorted([(S.PRODUCER_VER, "debt"), ("v2", "other")]))
        con = L.open_ro(w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual(B.offer_kind(con, acc), "other")                  # 배지는 가장 늦은 판정을 쓴다

    def test_rules_file_is_the_frozen_one(self):
        frozen = dict(reversed(x.split()) for x in (patched.ROOT / "research/m4_8k_sensor_20261227/FROZEN.sha256").read_text().splitlines())
        self.assertTrue(frozen["rules_424b5.py"].startswith(S.RULES_SHA) and S.PRODUCER_VER.startswith(S.RULES_SHA))

    def test_empty_universe_adds_nothing_but_finishes_the_queue(self):
        w = E.started()
        w.day(MON)
        a = offer(w, 1)
        w.faults[f"/Archives/edgar/data/1/{a.replace('-', '')}/main.htm"] = [503, 503]
        w.run(TUE_RUN)
        w.day("2026-12-29")
        offer(w, 2, day="2026-12-29")
        with mock.patch.object(L, "load_universe", lambda p: set()):
            out = w.run(WED_RUN)[1]
        self.assertIn("유니버스가 비어", out)
        self.assertEqual(kinds(w), {a: "debt"})
        w.day("2026-12-30")
        w.run(THU_RUN)
        self.assertEqual(len(kinds(w)), 2)


    def test_new_text_version_is_fetched_and_judged_again(self):
        """글자 변환을 고치면 다시 받고, 다시 판정하고, 배지도 새 판정을 쓴다."""
        w = E.started()
        w.day(MON)
        acc = offer(w, 1, kind="common")
        with mock.patch.object(S, "html_to_text", lambda b: "5.00% Senior Notes due 2030"):
            w.run(TUE_RUN)
        self.assertEqual(kinds(w), {acc: "debt"})
        w.day("2026-12-29")
        with mock.patch.object(S, "TEXT_VER", "2"), mock.patch.object(S, "PRODUCER_VER", "규칙-t2"):
            w.run(WED_RUN)
        con = L.open_ro(w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual((B.offer_kind(con, acc), w.q("SELECT COUNT(*) FROM event_text")), ("common", [(4,)]))
        self.assertIn(f"-t{S.TEXT_VER}", S.PRODUCER_VER)

    def test_snippet_is_the_first_5000_characters(self):
        body = page("common", "".join(f"<p>line {i} of the offering terms</p>" for i in range(900)))
        self.assertEqual((S.SNIPPET, S.snippet(body)), (5000, S.html_to_text(body)[:5000]))

    def test_head_is_128kb(self):
        self.assertEqual(S.HEAD, 131072)


GAP = "<p>" + "The proceeds will be used for general corporate purposes and working capital. " * 12 + "</p>"


class Doubts(unittest.TestCase):
    """확신을 낮추는 장치 — 증자가 '확실한 채권'으로 묻히거나 남의 주식 매도가 '증자'로 올라가지 않게."""
    HTML = {
        "채권 뒤에 보통주도 판다": "<p>Senior Secured Notes due 2028</p>" + GAP + "<p>We are also offering 5,000,000 shares of our common stock.</p>",
        "보통주로 바뀌는 채권": "<p>$50,000,000</p><p>6.00% Senior Notes due 2029</p><p>The notes are convertible into shares of our common stock at $4.00 per share.</p>",
        "채권을 설명하는 회사의 ATM": "<p>We originate senior secured commercial mortgage loans and mortgage-backed bonds.</p>" + GAP + "<p>Up to $150,000,000</p><p>Common Stock</p><p>at-the-market offering</p>",
        "채권과 맞바꾸는 주식": "<p>Issued in exchange for 5.00% Senior Notes due 2027</p>" + GAP + "<p>4,500,000 Shares of Common Stock</p>",
        "우선주 ATM": "<p>Up to $50,000,000</p><p>6.50% Series B Cumulative Preferred Stock</p><p>at-the-market sales agreement. Our common stock is listed on the NYSE.</p>",
        "우선주와 보통주": "<p>2,000,000 Shares 6.00% Series A Cumulative Preferred Stock</p><p>15,000,000 Shares of Common Stock</p>",
        "줄이 끊긴 기존 주주 매도": "<p>Up to 3,966,300 Shares of Class A Common Stock</p><p>offered by the selling securityholders. We will not receive any of\nthe proceeds.</p>",
    }

    def test_each_is_unsure(self):
        for name, h in self.HTML.items():
            with self.subTest(name):
                text = S.snippet(f"<html><body>{h}{FILLER}</body></html>".encode())
                self.assertIs(S.R.classify(text)[1], True, "장치가 없어도 불확실이면 시험이 뜻이 없다")
                self.assertIs(S.verdict(text)["sure"], False)

    def test_plain_ones_stay_sure(self):
        for k in DOCS:
            self.assertEqual((S.verdict(S.snippet(page(k)))["kind"], S.verdict(S.snippet(page(k)))["sure"]), (k, True))
        coco = S.snippet(b"<html><body><p>5.0% Senior Notes due 2030</p><p>The notes are not convertible into shares of our common stock. Our common stock is listed on the NYSE.</p></body></html>")
        self.assertIsNone(S.doubts("debt", coco))

    def test_from_document_to_line(self):
        w = E.started()
        w.day(MON)
        offer(w, 1, body=f"<html><body>{self.HTML['채권 뒤에 보통주도 판다']}{FILLER}</body></html>".encode())
        offer(w, 2)
        w.run(TUE_RUN)
        ranks = {"AAA": 5}
        r = B.load(w.dir / "us_events.db", ranks)
        self.assertEqual(B.lines(r, ranks), ["📄 증권 발행 설명서(424B5, 상위 200): 채권(불확실) AAA"])


class Trouble(unittest.TestCase):
    """실패해도 목록 · Form 4 는 그대로, 잃는 것 없이 다음 실행이 잇는다."""

    def one(self, **k):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1, **k)
        return w, acc, f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm"

    def form4_ok(self, w):
        self.assertEqual(w.q("SELECT COUNT(*) FROM fetch_queue WHERE kind='form4_xml'"), [(0,)])
        self.assertGreater(w.q("SELECT COUNT(*) FROM form4_filing")[0][0], 0)

    def test_404_three_strikes(self):
        w, acc, path = self.one()
        w.xml.pop(acc)
        for i, d in enumerate((None, "2026-12-29", "2026-12-30", "2026-12-31")):
            if d:
                w.day(d)
            ok = offer(w, 10 + i, day=d or MON)                             # 다른 것은 잘 받아진다
            out = w.run((TUE_RUN, WED_RUN, THU_RUN, FRI_RUN)[i])[1]
            self.assertIn(ok, kinds(w), out)
        self.assertEqual(w.q("SELECT accession_no, attempts, status FROM fetch_queue"), [(acc, 3, "failed")])
        self.assertNotIn(path, w.xml_paths())                               # 네 번째 실행은 묻지 않는다
        self.form4_ok(w)

    def test_all_refused_is_a_wrong_address_rule(self):
        w = E.started()
        w.day(MON)
        for i in range(L.WRONG_URL_N):
            w.xml.pop(offer(w, i))
        out = w.run(TUE_RUN)[1]
        self.assertEqual(w.q("SELECT DISTINCT attempts, status FROM fetch_queue"), [(0, "pending")])
        self.assertIn("받기 거절 5", out)

    def test_403_stops_at_once_and_waits(self):
        w, acc, path = self.one()
        offer(w, 2)
        w.faults[path] = 403
        w.faults[path.replace("26000001", "26000002")] = 403
        out = w.run(TUE_RUN)[1]
        self.assertEqual(sum("000000009926" in p for p in w.xml_paths()), 1)
        self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(0, "pending")] * 2)
        self.assertIn("424B5 본문 요청을 막음", out)
        self.form4_ok(w)

    def test_429_stops_like_403(self):
        w, acc, path = self.one()
        offer(w, 2)
        w.faults[path] = w.faults[path.replace("26000001", "26000002")] = 429
        self.assertIn("멈춤 blocked", w.run(TUE_RUN)[1])
        self.assertEqual(sum("000000009926" in p for p in w.xml_paths()), 1)

    def test_broken_parser_burns_no_attempts_and_alerts(self):
        """해석기가 통째로 깨지면 문서를 포기하지 않는다 — 고치면 이어 받는다."""
        w = E.started()
        w.day(MON)
        for i in range(6):
            offer(w, i)
        with mock.patch.object(S, "html_to_text", side_effect=RuntimeError("해석기")):
            for d, r in ((None, TUE_RUN), ("2026-12-29", WED_RUN), ("2026-12-30", THU_RUN)):
                if d:
                    w.day(d)
                self.assertIn(E.FLAG, w.run(r)[2])
        self.assertEqual(w.q("SELECT DISTINCT attempts, status FROM fetch_queue"), [(0, "pending")])
        w.day("2026-12-31")
        w.run(FRI_RUN)
        self.assertEqual(len(kinds(w)), 6)

    def test_one_hanging_document_does_not_cost_the_rest(self):
        w = E.started()
        w.day(MON)
        accs = [offer(w, i) for i in range(1, 7)]
        slow = f"/Archives/edgar/data/1/{accs[0].replace('-', '')}/main.htm"

        def hang(path):
            if path == slow:
                w.mono += w.calls[-1][1]                                    # 요청에 준 시간 한도를 다 쓴다
                raise E.requests.ReadTimeout()
        w.on_xml = hang
        out = w.run(TUE_RUN)[1]
        self.assertEqual((set(kinds(w)), w.xml_paths().count(slow)), (set(accs[1:]), 2), out)

    def test_old_failure_gets_its_turn(self):
        """날마다 멈추는 새 문서가 하루 503 이던 옛 문서의 차례를 빼앗지 않는다."""
        w, acc, path = self.one()
        w.faults[path] = [503, 503]
        w.run(TUE_RUN)
        w.day("2026-12-29")
        bad = offer(w, 2, day="2026-12-29")
        w.faults[f"/Archives/edgar/data/1/{bad.replace('-', '')}/main.htm"] = 503
        order = [p for p in (w.run(WED_RUN), w)[1].xml_paths() if "000000009926" in p]
        self.assertEqual(kinds(w), {acc: "debt"})
        self.assertEqual(len(order), 3)
        w.day("2026-12-30")
        third = offer(w, 3, day="2026-12-30")
        w.run(THU_RUN)
        self.assertIn(third, kinds(w))

    def test_block_page_with_200(self):
        w, acc, path = self.one(body=b"<html>Your Request Originates from an Undeclared Automated Tool</html>")
        w.run(TUE_RUN)
        self.assertEqual((kinds(w), w.q("SELECT last_error LIKE '차단%' FROM fetch_queue")), ({}, [(1,)]))

    def test_one_blocked_document_does_not_starve_the_rest(self):
        w, acc, path = self.one()
        w.faults[path] = 403
        w.run(TUE_RUN)
        for d, r in (("2026-12-29", WED_RUN), ("2026-12-30", THU_RUN), ("2026-12-31", FRI_RUN)):
            w.day(d)
            ok = offer(w, int(d[-2:]), day=d)
            w.run(r)
            self.assertIn(ok, kinds(w))
        self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(3, "failed")])

    def test_skipped_when_form4_was_blocked(self):
        w, acc, path = self.one()
        w.faults["xml"] = 403
        w.run(TUE_RUN)
        self.assertNotIn(path, w.xml_paths())
        w.faults.clear()
        w.day("2026-12-29")
        w.run(WED_RUN)
        self.assertEqual(kinds(w), {acc: "debt"})                           # 하루 거른 것을 창으로 따라잡는다

    def test_empty_document(self):
        w, acc, _ = self.one(body=b"<html><body> </body></html>")
        out = w.run(TUE_RUN)[1]
        self.assertEqual(w.q("SELECT attempts, last_error FROM fetch_queue"), [(1, "해석 실패: ValueError: 글자가 없는 문서")])
        self.assertIn("해석 실패 1", out)

    def test_bad_name_makes_no_request(self):
        for doc in ("", "../../x.htm"):
            w, acc, _ = self.one(doc=doc)
            w.run(TUE_RUN)
            self.assertEqual((w.q("SELECT attempts FROM fetch_queue"), [p for p in w.xml_paths() if "000000009926" in p]), ([(1,)], []))

    def test_death_between_text_and_queue_leaves_both(self):
        w, acc, _ = self.one()
        real = json.dumps
        with mock.patch.object(S.json, "dumps", side_effect=lambda v, **k: (_ for _ in ()).throw(MemoryError("뜻밖")) if isinstance(v, dict) and "head_bytes" in v else real(v, **k)):
            w.run(TUE_RUN)
        self.assertEqual((w.q("SELECT COUNT(*) FROM event_text"), w.q("SELECT kind FROM fetch_queue")), ([(0,)], [("mine_doc",)]))

    def test_judge_crash_keeps_text_and_next_run_judges(self):
        w, acc, path = self.one()
        with mock.patch.object(S.R, "classify", side_effect=RuntimeError("규칙 오류")):
            _, out, flag = w.run(TUE_RUN)
        self.assertEqual((w.rc, E.FLAG in flag, w.q("SELECT kind FROM event_text")), (0, True, [("raw_snippet",)]))
        w.day("2026-12-29")
        w.run(WED_RUN)
        self.assertEqual((kinds(w), path in w.xml_paths()), ({acc: "debt"}, False))

    def test_missing_module_only_fails_this_step(self):
        w, acc, _ = self.one()
        with mock.patch.dict(sys.modules, {"draft_424b5_stage2": None}):
            res, out, flag = w.run(TUE_RUN)
        self.assertEqual((w.rc, E.FLAG in flag, "424B5 본문 단계 실패" in out, res["weekly"] is None), (0, True, True, True))
        self.form4_ok(w)
        self.assertTrue(verify(OLD_L, w.dir))

    def test_time_budget(self):
        w = E.started()
        for i in range(5):
            offer(w, i)
        w.day(MON, n4=0)
        w.latency = 9.0
        with mock.patch.object(S, "BUDGET_S", 25):
            out = w.run(TUE_RUN)[1]
        self.assertIn("멈춤 budget", out)
        self.assertEqual((len(kinds(w)), w.q("SELECT COUNT(*) FROM fetch_queue")), (3, [(2,)]))
        w.latency = 0.0
        w.run("2026-12-29 09:00", "2026-12-29 03:01")
        self.assertEqual(len(kinds(w)), 5)

    def test_outside_the_window_gives_up(self):
        w, acc, path = self.one()
        w.faults[path] = 503
        w.run(TUE_RUN)
        self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(0, "pending")])
        w.day("2027-01-11")
        w.run("2027-01-12 03:45")
        self.assertEqual(w.q("SELECT status, last_error LIKE '기한 지남%' FROM fetch_queue"), [("failed", 1)])


class Overdue(unittest.TestCase):
    """밀린 424B5 본문이 Form 4 경고에 섞이지 않는다."""

    def three_runs(self, w, path):
        outs = []
        for i, d in enumerate((None, "2026-12-29", "2026-12-30")):
            if d:
                w.day(d)
            w.faults[path] = [503, 503]
            outs.append(w.run((TUE_RUN, WED_RUN, THU_RUN)[i])[1])
        return outs

    def test_mine_doc_is_told_apart(self):
        w = E.started()
        w.day(MON)
        acc = offer(w, 1)
        outs = self.three_runs(w, f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm")
        self.assertEqual([("원문 대기열이 밀림" in x, "424B5 본문이 밀림" in x) for x in outs], [(False, False), (False, False), (False, True)])
        con = L.open_ro(w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual((OLD_L.queue_overdue(con), L.queue_overdue(con), L.queue_overdue(con, "mine_doc")), (1, 0, 1))      # 고치기 전에는 섞인다

    def test_form4_still_warns_as_before(self):
        w = E.started()
        acc = w.file(1, "0000000001-26-000777", "4", MON)
        w.day(MON)
        outs = self.three_runs(w, f"/Archives/edgar/data/1/{acc.replace('-', '')}/form4.xml")
        self.assertEqual([("원문 대기열이 밀림" in x, "424B5 본문이 밀림" in x) for x in outs], [(False, False), (False, False), (True, False)])

    def test_notify_line(self):
        """알림(us_notify_test.ledger_health)은 고치지 않아도 기본값 덕에 Form 4 만 센다."""
        w = E.started()
        w.day(MON)
        acc = offer(w, 1)
        self.three_runs(w, f"/Archives/edgar/data/1/{acc.replace('-', '')}/main.htm")
        N = patched.original("us_notify_test.py", "notify")
        with mock.patch.object(N, "DATA_DIR", w.dir), mock.patch.dict(os.environ, {"US_SESSION_DATE": "20261228"}):
            self.assertEqual(N.ledger_health()[1], [])
            with mock.patch.dict(sys.modules, {"us_event_ledger_collector": OLD_L}):
                self.assertEqual(N.ledger_health()[1], ["공시원장 원문 1건이 두 실행 넘게 밀림"])


def verify(mod, d):
    with contextlib.redirect_stdout(io.StringIO()):
        return mod.verify(d)


class Schema(unittest.TestCase):
    """스키마 무변경 — 고치지 않은 수집기 · 원장 점검 · 무결성 게이트가 2단계가 쓴 원장을 그대로 받아들인다."""

    def setUp(self):
        self.w = E.started()
        self.w.day(MON)
        for i, k in enumerate(DOCS, 1):
            offer(self.w, i, kind=k)
        self.w.run(TUE_RUN)

    def test_same_tables_locks_and_audit(self):
        con = OLD_L.open_ro(self.w.dir / "us_events.db")
        self.addCleanup(con.close)
        self.assertEqual(OLD_L.schema_of(con), OLD_L.expected_schema())
        self.assertEqual((OLD_L.audit(con), OLD_L.counts(con)["event_text"]), ([], 8))
        self.assertTrue(verify(OLD_L, self.w.dir))
        self.assertEqual((OLD_L.TABLES, OLD_L.lock_ddl()), (L.TABLES, L.lock_ddl()))

    def test_old_collector_reopens_and_goes_on(self):
        """2단계를 넣었다가 빼도 원장이 이어진다."""
        self.w.day("2026-12-29")
        offer(self.w, 9, day="2026-12-29")
        with mock.patch.dict(sys.modules, {"draft_424b5_stage2": None}):
            self.assertTrue(self.w.run(WED_RUN)[0])
        con, _ = OLD_L.open_ledger(self.w.dir / "us_events.db")
        con.close()
        self.assertTrue(verify(OLD_L, self.w.dir))

    def test_locks_hold_for_our_rows(self):
        con = sqlite3.connect(self.w.dir / "us_events.db")
        self.addCleanup(con.close)
        for sql in ("UPDATE event_text SET content='x'", "DELETE FROM event_text"):
            self.assertRaises(sqlite3.IntegrityError, con.execute, sql)

    def test_guard_and_integrity_gate(self):
        G, I = patched.original("us_ledger_guard.py", "guard"), patched.original("us_integrity.py", "integrity")
        self.assertIsNone(G.broken(self.w.dir / "us_events.db", {"us_events.db:event_text": 8}))
        self.assertIn("행 감소", G.broken(self.w.dir / "us_events.db", {"us_events.db:event_text": 9}))
        self.assertIn("event_text", I.TABLES["us_events.db"])

    def test_other_databases_untouched(self):
        before = self.w.hashes()
        self.w.day("2026-12-29")
        offer(self.w, 9, day="2026-12-29")
        self.w.run(WED_RUN)
        self.assertEqual(self.w.hashes(), before)

    def test_as_a_script(self):
        """실제 실행은 `python us_event_ledger_collector.py` — __main__ 과 2단계가 부르는 us_event_ledger_collector 는 서로 다른 모듈 객체다."""
        w = self.w
        w.day("2026-12-29")
        acc = offer(w, 9, day="2026-12-29", kind="atm")
        w.built = E.et("2026-12-30 03:01")
        z = w.dir / "src.zip"
        L.fixture_zip(z, w.filers)
        w.payload = z.read_bytes()
        real_now = E.et(WED_RUN)
        sec_get = lambda self_, url, **k: w.get("https://sec.test" + url.split("www.sec.gov", 1)[1], **k)

        class Clock(E.dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return real_now.astimezone(tz)
        env = {"SEC_USER_AGENT": "test-agent", "US_DATA_DIR": str(w.dir), "RUNNER_TEMP": str(w.dir), "GITHUB_ENV": str(w.dir / "env2"), "US_SESSION_DATE": "20261229"}
        with mock.patch.dict(os.environ, env), mock.patch("requests.Session.get", sec_get), mock.patch.object(E.dt, "datetime", Clock), mock.patch.object(sys, "argv", ["x"]), \
                mock.patch.object(L, "REQ_GAP_S", 0), contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as done:
            runpy.run_path(L.__file__, run_name="__main__")
        self.assertEqual((done.exception.code, kinds(w).get(acc), (w.dir / "env2").exists()), (0, "atm", False), out.getvalue()[-2000:])


class Badges(T.Base):
    """판정 → 배지 문구."""

    def offers(self, rows, ranks=T.RANKS):
        """rows = [(종목, 판정 | None)] 을 한 실행에 넣는다. 판정 = (종류, 확신) 또는 글자 그대로의 content. → (결과, 알림 줄)"""
        self.run_("2026-12-28")
        accs = self.run_("2026-12-29", [("424B5", "2026-12-29", {"cik": 10 + i, "tk": t}) for i, (t, _) in enumerate(rows)], session="S2")
        con = self.open()
        for a, (_, v) in zip(accs, rows):
            if v is not None:
                self.sensor(con, a, v if isinstance(v, str) else json.dumps({"kind": v[0], "sure": v[1]}))
        con.close()
        r = self.load(ranks)
        return r, B.lines(r, ranks)

    @staticmethod
    def sensor(con, acc, content, ver="1", at="2027-01-01T01:00:00Z"):
        con.execute("INSERT INTO event_text (accession_no, kind, producer, producer_ver, source_doc, content, created_at, run_id) VALUES (?,'sensor','rules_424b5',?,'a.htm',?,?,'R0002')", (acc, ver, content, at))

    def level(self, r, t="AAA"):
        return r["badges"][t][0]["level"]

    def test_before_and_after(self):
        self.assertEqual(self.offers([("AAA", None), ("BBB", None)])[1], ["📄 증권 발행 설명서(424B5, 상위 200 · 채권/증자 미구분): AAA, BBB"])

    def test_each_kind(self):
        r, x = self.offers([("AAA", ("atm", True)), ("BBB", ("common", True)), ("BRK-B", ("preferred", True))])
        self.assertEqual(x, ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 BBB · ATM AAA · 우선주 BRK-B"])
        self.assertEqual([self.level(r, t) for t in ("AAA", "BBB", "BRK-B")], ["watch", "watch", "info"])
        self.assertEqual(r["badges"]["AAA"][0]["text"], "증권 발행 설명서(424B5) · ATM 1건")

    def test_debt_only_day_is_silent_but_in_json(self):
        r, x = self.offers([("AAA", ("debt", True)), ("BBB", ("debt", True))])
        self.assertEqual((x, self.level(r), r["badges"]["AAA"][0]["kinds"]), ([], "info", {"debt": 1}))

    def test_debt_is_left_out_of_a_mixed_day_and_unknown_is_kept(self):
        self.assertEqual(self.offers([("AAA", ("debt", True)), ("BBB", None), ("BRK-B", ("common", True))])[1], ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 BRK-B · 미구분 BBB"])

    def test_unsure_is_marked_and_never_dropped_or_raised(self):
        r, x = self.offers([("AAA", ("debt", False)), ("BBB", ("common", False)), ("BRK-B", ("other", False))])
        self.assertEqual(x, ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자(불확실) BBB · 채권(불확실) AAA · 미구분 BRK-B"])
        self.assertEqual([self.level(r, t) for t in ("AAA", "BBB")], ["info", "info"])

    def test_unreadable_verdict_is_unknown(self):
        for bad in ("", "{", "[]", "null", "7", '{"kind":"stock","sure":true}', '{"kind":null}', '{"kind":["debt"],"sure":true}', '{"kind":"debt?","sure":true}', '{"kind":"unknown","sure":true}'):
            with self.subTest(bad):
                self.setUp()
                self.assertEqual(self.offers([("AAA", bad)])[1], ["📄 증권 발행 설명서(424B5, 상위 200 · 채권/증자 미구분): AAA"])

    def test_one_company_many_filings(self):
        r, x = self.offers([("AAA", ("debt", True))])
        self.run_("2026-12-30", [("424B5", "2026-12-30", {"cik": 10}) for _ in range(3)], session="S3")
        con = self.open()
        for a, k in zip([a for (a,) in con.execute("SELECT accession_no FROM event_ledger WHERE filing_date='2026-12-30' ORDER BY 1")], ("common", "common", "debt")):
            self.sensor(con, a, json.dumps({"kind": k, "sure": True}))
        con.close()
        r = self.load()
        self.assertEqual(B.lines(r, T.RANKS), ["📄 증권 발행 설명서(424B5, 상위 200): 보통주 증자 AAA 2건"])
        self.assertEqual(r["badges"]["AAA"][0]["text"], "증권 발행 설명서(424B5) · 보통주 증자 2건 · 채권 2건")

    def test_latest_verdict_wins(self):
        self.run_("2026-12-28")
        acc, = self.run_("2026-12-29", [("424B5", "2026-12-29", {})])
        con = self.open()
        self.sensor(con, acc, '{"kind":"debt","sure":true}', "z", "2027-01-01T01:00:00Z")
        self.sensor(con, acc, '{"kind":"atm","sure":true}', "a", "2027-01-02T01:00:00Z")
        con.close()
        self.assertEqual(B.lines(self.load(), T.RANKS), ["📄 증권 발행 설명서(424B5, 상위 200): ATM AAA"])

    def test_other_producers_are_ignored_and_other_kinds_are_shown(self):
        r, x = self.offers([("AAA", ("resale", True)), ("BBB", ("convertible", True)), ("BRK-B", ("other", True))])
        self.assertEqual(x, ["📄 증권 발행 설명서(424B5, 상위 200): 전환사채 BBB · 기존 주주 매도 AAA · 신주인수권·유닛 BRK-B"])
        con = self.open()
        con.execute("INSERT INTO event_text (accession_no, kind, producer, producer_ver, source_doc, content, created_at, run_id) SELECT accession_no, kind, 'some-llm', '1', source_doc, '{\"kind\":\"debt\",\"sure\":true}', '2027-02-01T00:00:00Z', run_id FROM event_text")
        con.close()
        self.assertEqual(B.lines(self.load(), T.RANKS), x)

    def test_rank_limit_still_holds(self):
        self.assertEqual(self.offers([("CCC", ("common", True))])[1], [])

    def test_stage2_and_badges_agree_on_names(self):
        self.assertEqual((B.SENSOR, S.WINDOW_DAYS), (S.PRODUCER, B.KEEP_DAYS["OFFER"]))
        self.assertEqual(B.DILUTIVE, {k for k in B.OFFER_NAME if S.R.dilutive(k)})

    def test_without_verdicts_everything_equals_the_old_module(self):
        """2단계가 없으면(event_text 0행) 고친 배지 = 원래 배지. 알림 줄과 JSON 을 바이트로 견준다."""
        self.run_("2026-12-24", [("NT 10-Q", "2026-11-10", {"cik": 5, "tk": "BBB", "period": "2026-09-30"})])
        self.run_("2026-12-28", [("424B5", "2026-12-28", {"cik": 1}), ("424B5", "2026-12-28", {"cik": 1}), ("424B5", "2026-12-28", {"cik": 2, "tk": "BBB"}), ("S-3", "2026-12-28", {"cik": 3, "tk": "CCC"}), ("8-K", "2026-12-28", {"items": "4.02"})])
        a, b = OLD_B.load(self.db, T.RANKS), self.load()
        self.assertEqual(OLD_B.lines(a, T.RANKS), B.lines(b, T.RANKS))
        self.assertTrue(OLD_B.write_json(a, self.dir / "a.json") and B.write_json(b, self.dir / "b.json"))
        self.assertEqual((self.dir / "a.json").read_bytes(), (self.dir / "b.json").read_bytes())


def load_tests(loader, tests, pattern):
    """기존 배지 시험 54개를 고친 배지로 다시 돌린다."""
    tests.addTests(loader.loadTestsFromModule(T))
    return tests


if __name__ == "__main__":
    unittest.main()
