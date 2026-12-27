# -*- coding: utf-8 -*-
"""러너 시험(probe_sec.py · probe-sec.yml)의 시험 — 가짜 SEC, 네트워크 0. 적용 뒤에도 impl/ 에 남는다(시험을 마치면 쓸 일이 없다).
사용: python test_probe_sec.py"""
import collections
import contextlib
import datetime as dt
import io
import itertools
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import probe_sec  # noqa: E402
from test_event_ledger import HERE, MON, TMP, TUE_RUN, L, Reply, Sec, World, et  # noqa: E402


class Workflow(unittest.TestCase):
    """러너 시험용 워크플로 초안 — 버튼으로만, 읽기 권한만, 아무것도 올리지 않는다."""
    text = (HERE / "probe-sec.yml").read_text(encoding="utf-8")
    code = "\n".join(re.sub(r"(^|\s)#.*", "", x) for x in text.splitlines())

    def test_button_only_and_read_only(self):
        on = self.code.split("\non:")[1].split("\npermissions:")[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_dispatch"])
        perms = re.search(r"^permissions:\n((?:  .+\n)+)", self.code, re.M).group(1)
        self.assertEqual(sorted(x.split(":")[0].strip() + ":" + x.split(":")[1].strip() for x in perms.splitlines()), ["actions:read", "contents:read"])

    def test_cannot_displace_or_overlap_the_production_run(self):
        self.assertRegex(self.code, r"group: probe-sec\b")                       # collect-us 에 끼면 대기 중인 정기 실행이 취소될 수 있다
        self.assertNotIn("collect-us\n", self.code)
        steps = re.split(r"^      - ", self.code, flags=re.M)[1:]
        self.assertIn("gh run list", steps[0])                                   # 맨 첫 단계에서 확인한다
        self.assertIn("for wf in collect-data.yml probe-runner.yml", steps[0])
        lo, hi = (int(re.search(rf'"\$hm" -{op} (\d+)', steps[0]).group(1)) for op in ("ge", "lt"))
        limit = int(re.search(r"^    timeout-minutes: (\d+)", self.code, re.M).group(1))
        self.assertLess((lo // 100 * 60 + lo % 100) - 1 + limit, 8 * 60 + 17)     # 가장 늦게 시작해도 정기 실행 전에 끝난다
        self.assertGreaterEqual(hi, 817)

    def test_uploads_nothing_and_carries_no_contact(self):
        for bad in ("release upload", "release create", "release delete", "git push", "git commit", "upload-artifact", "sendMessage", "TELEGRAM", "--clobber"):
            self.assertNotIn(bad, self.code)
        self.assertNotRegex(self.text, r"[\w.]+@[\w-]+\.\w+")

    def test_files_it_runs_exist(self):
        for p in re.findall(r"python (?:-\w )?(\S+\.py)", self.code):
            self.assertTrue((HERE / Path(p).name).exists(), p)


class Probe(unittest.TestCase):
    """러너 시험 스크립트를 가짜 SEC 로 끝까지 돌려 본다."""

    def world(self):
        w = World()
        for d in ("2026-12-21", "2026-12-22", "2026-12-23"):
            w.day(d)
        w.day(MON, n4=3)
        w.file(1, "0000000001-26-000700", "4", MON, accepted="2026-12-29T00:30:00.000Z")       # 동부 19:30 접수
        a = w.file(1, "0000000001-26-000901", "4", "2026-09-10", xml=L.fixture_xml(issuer=1, tx=(("P", 100, "10.5"), ("P", 100, "10.5"))))
        b = w.file(1, "0000000001-26-000902", "4", "2026-09-10", xml=L.fixture_xml(issuer=1, tx=(("S", 5, None),)))
        w.fund("CREATE TABLE insider_tx (quarter TEXT, accn TEXT, issuer_cik INTEGER, trans_date TEXT, code TEXT, shares REAL, price REAL)")
        w.fund("INSERT INTO insider_tx VALUES ('2026q3',?,1,'2026-12-22',?,?,?)", (a, "P", 100, 10.5), (a, "P", 100, 10.5), (b, "S", 5, 0))      # b: 빈 단가와 0 은 다르다
        c = w.file(1, "0000000001-26-000903", "4", "2026-09-10", xml=L.fixture_xml(issuer=1, tx=(("P", 100, "7.6389"),)))
        d = w.file(1, "0000000001-26-000904", "4", "2026-09-10", xml=L.fixture_xml(issuer=1, tx=(("P", 9, "1"), ("P", 9, "1"))))
        w.fund("INSERT INTO insider_tx VALUES ('2026q3',?,?,'2026-12-22',?,?,?)", (c, 1, "P", 100, 7.64), (d, 1, "P", 9, 1), ("0000000999-26-000001", 999, "P", 1, 1))      # c: 분기 묶음은 둘째 자리 · d: 건수가 다름 · 999: 상장 매핑 밖
        w.index = "1|A|4|20261228|edgar/data/1/0000000001-26-000700.txt\n"
        w.built = et("2026-12-29 03:01")
        L.fixture_zip(w.dir / "x.zip", w.filers)
        w.payload = (w.dir / "x.zip").read_bytes()
        return w

    def go(self, w, now=TUE_RUN):
        tick, out, work = itertools.count(), io.StringIO(), Path(tempfile.mkdtemp(dir=TMP))
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {"GITHUB_ENV": ""}):
            ok = probe_sec.run(w.dir, work, Sec("test-agent", w), clock=lambda: et(now) + dt.timedelta(seconds=next(tick)))
        return ok, out.getvalue(), work

    def test_all_items(self):
        w = self.world()
        before = w.hashes()
        ok, out, work = self.go(w)
        self.assertTrue(ok, out)
        for s in ("접수 Form 4 4건 중 당일 17:30 뒤 1건 — 저녁분이 새벽 묶음에 있다", "견준 것 4/4", "'같음': 1", "'반올림하면 같음': 1", "'다름': 2", "모든 항목을 쟀다", "무결성 검사: 정상", "HTTP 200", "원문: 받음 4"):
            self.assertIn(s, out)
        self.assertEqual((w.hashes(), (w.dir / "us_events.db").exists(), list(work.glob("*.tmp"))), (before, False, []))

    def test_blocked_stops_everything(self):
        w = self.world()
        w.faults["xml"] = [None, 403]
        ok, out, _ = self.go(w)
        self.assertFalse(ok)
        self.assertEqual((len(w.xml_paths()), any("daily-index/20" in p for _, p in w.requests)), (2, False))

    def test_evening_verdict_only_when_it_can_be_known(self):
        for name, now, built, want in (("낮에 다시 만든 묶음", "2026-12-29 15:00", "2026-12-29 14:00", "판정 불가: 다음 날 아침 뒤에"), ("옛 묶음", TUE_RUN, "2026-12-28 14:00", "판정 불가: 2026-12-28 접수 마감 전에"),
                                       ("주말", "2026-12-27 03:45", "2026-12-27 03:01", "판정 불가")):
            with self.subTest(name):
                w = self.world()
                w.built = et(built)
                ok, out, _ = self.go(w, now)
                self.assertIn(want, out)
                self.assertFalse(ok)

    def test_evening_verdict_reasons(self):
        T = lambda s: et(s).astimezone(L.NY)  # noqa: E731
        want = dt.date(2026, 12, 28)

        def say(f4, k8=(), built="2026-12-29 03:01", now=TUE_RUN):
            rows = {(f"{t}{i}", 1): dict(filing_date=MON, event_type=t, form="4" if t == "F4" else "8-K", accepted_at=L.iso(et(a)), primary_doc="x") for t, v in (("F4", f4), ("8K", k8)) for i, a in enumerate(v)}
            with contextlib.redirect_stdout(io.StringIO()):
                return probe_sec.show_listing({"rows": rows}, want, et(built), T(now))
        noon, night = "2026-12-28 12:00", "2026-12-28 19:30"
        self.assertEqual(say([noon, night]), "저녁분이 새벽 묶음에 있다")
        self.assertEqual(say([noon, "2026-12-25 19:30"]), "저녁분이 새벽 묶음에 없다")      # 앞날 저녁에 접수된 것은 그날 저녁분이 아니다
        self.assertIn("통째로 0건", say([], [noon]))
        self.assertIn("다음 날이 아님", say([noon, night], now="2026-12-30 03:45"))
        self.assertIn("접수 시각이 밀린", say([night] * 3, ["2026-12-28 20:10"] * 60))
        self.assertIn("있다", say([night], ["2026-12-28 16:10"] * 60))

    def test_rounded_comparison(self):
        C = lambda *t: collections.Counter(("2026-12-22", "P", *x) for x in t)  # noqa: E731
        for a, b, want in (((100.0, 7.6389), (100.0, 7.64), True), ((100.0, 7.6489), (100.0, 7.64), True), ((100.0, 10.50), (100.0, 10.51), False), ((100.0, 0.0), (100.0, 0.01), False),
                           ((100.0, None), (100.0, 0.0), False), ((100.0, None), (100.0, None), True), ((100.0, 5.0), (100.01, 5.0), False)):
            self.assertEqual(probe_sec.same_rounded(C(a), C(b)), want, (a, b))
        self.assertTrue(probe_sec.same_rounded(C((100.001, 5.0), (100.002, 3.0)), C((100.0, 5.0), (100.0, 3.0))))
        self.assertFalse(probe_sec.same_rounded(C((1.0, 1.0), (1.0, 1.0)), C((1.0, 1.0))))

    def test_response_time_is_measured_without_the_gap(self):
        w = self.world()
        w.latency = 0.05
        self.assertIn("[3] 응답 시간(머리말까지): 평균 50ms", self.go(w)[1])

    def test_nothing_compared_is_not_a_success(self):
        w = self.world()
        w.xml = {}                                                               # 원문 주소 규칙이 틀려 전부 404
        ok, out, _ = self.go(w)
        self.assertFalse(ok)
        for s in ("[3] 원문을 하나도 받지 못함", "[5] 200건 대조(0% 만 견줌)", "404: "):
            self.assertIn(s, out)

    def test_index_failures_are_reported(self):
        for f in (requests.ReadTimeout("느림"), 404, Reply(200, b""), Reply(200, b"<html>maintenance</html>"), Reply(200, b"<html>Request Rate Threshold Exceeded</html>")):
            w = self.world()
            w.faults["index"] = [f]
            ok, out, _ = self.go(w)
            self.assertFalse(ok)
            self.assertIn("재지 못한 것: [4] 일별 색인.", out)

    def test_sample_has_a_time_limit(self):
        w = self.world()
        w.latency = 200.0
        ok, out, _ = self.go(w)
        self.assertFalse(ok)
        self.assertIn("시간 한도 300초", out)

    def test_filing_text_cannot_start_a_log_command(self):
        w = self.world()
        w.file(1, "0000000001-26-000710", "8-K", MON, doc="a\n::error::zz")
        _, out, _ = self.go(w)
        self.assertFalse([x for x in out.splitlines() if x.startswith("::error::zz")])


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules["__main__"]))
    print(f"시험 {r.testsRun}개 · 실패 {len(r.failures)} · 오류 {len(r.errors)} · 건너뜀 {len(r.skipped)}")
    sys.exit(0 if r.wasSuccessful() else 1)
