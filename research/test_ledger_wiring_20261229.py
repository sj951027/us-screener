# -*- coding: utf-8 -*-
"""v55 공시 원장을 정기 실행에 잇는 부분의 시험 — 네트워크 0. 수집기 자체는 test_event_ledger_20261229.py 가 본다.
① collect-data.yml 의 스텝 자리 · 격리 · 비밀값 ② us_ledger_guard.py 를 고장 상황마다 명령 줄로 실행한 뒤 무결성 게이트가 통과하는지 ③ 알림 문구."""
import contextlib
import io
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import us_event_ledger_collector as L  # noqa: E402
import us_integrity  # noqa: E402
import us_notify_test as notify  # noqa: E402

TEXT = (ROOT / ".github" / "workflows" / "collect-data.yml").read_text(encoding="utf-8")
STEPS = ["      - " + s for s in TEXT.split("    steps:\n", 1)[1].split("\n      - ")]      # 러너에 yaml 모듈이 없을 수 있어 글자로 자른다(requirements.txt 에 없다)


def key(step, k):
    """스텝 바로 아래 칸의 값(주석 뺌). 없으면 ''."""
    m = re.search(rf"^(?:      - |        ){k}: *(.*?)(?: +#.*)?$", step, re.M)
    return m.group(1) if m else ""


def script(step):
    """run: 의 셸."""
    if key(step, "run") != "|":
        return key(step, "run") + "\n"
    out = []
    for line in step.split("        run: |\n", 1)[1].splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        out.append(line)
    return textwrap.dedent("\n".join(out)).strip() + "\n"


BY_ID = {key(s, "id"): s for s in STEPS if key(s, "id")}
T0, T1 = "2026-12-29T08:40:00Z", "2026-12-30T08:40:00Z"


def add_run(con, run_id, at, n=2, session="20261228", note=None, n_new=None, day="2026-12-28"):
    with L.transaction(con):
        for i in range(n):
            con.execute("INSERT INTO event_ledger (accession_no,cik,event_type,form,filing_date,first_seen_at,seen_mode,run_id) VALUES (?,?,?,?,?,?,?,?)", (f"{run_id}-{i}", 1, "8K", "8-K", day, at, "live", run_id))
        con.execute("INSERT INTO ledger_run VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (run_id, session, at, "ok", at, 1, 1, 1, day, day, json.dumps(n_new or {"8K": {"live": n}}), 0, 0, json.dumps(note or {})))


class Tmp(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = pathlib.Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()


class Wiring(unittest.TestCase):
    def test_place_and_isolation(self):
        names = [key(s, "id") or key(s, "name") for s in STEPS]
        i = names.index("ledger")
        self.assertEqual(names[i - 1:i + 2], ["pages", "ledger", "ledger_check"])
        self.assertTrue(names[i + 2].startswith("Integrity gate"))
        for k in ("ledger", "ledger_check"):
            self.assertEqual(key(BY_ID[k], "continue-on-error"), "true")

    def test_collector_is_stopped_before_the_step_limit(self):
        """스텝 한도로 끊기면 셸만 죽고 수집기가 남을 수 있다 — exec 로 자리를 넘기고 더 짧은 한도로 직접 멈춘다."""
        m = re.search(r"^exec timeout --signal=INT --kill-after=(\d+) (\d+) python us_event_ledger_collector\.py$", script(BY_ID["ledger"]), re.M)
        self.assertLess(int(m[1]) + int(m[2]), int(key(BY_ID["ledger"], "timeout-minutes")) * 60)
        self.assertGreater(int(m[2]), L.STEP_LIMIT_S)                                    # 수집기가 스스로 멈출 시간은 준다

    def test_secret_only_where_needed(self):
        self.assertRegex(BY_ID["ledger"], r"\n          SEC_USER_AGENT: \$\{\{ secrets\.SEC_USER_AGENT \}\}")
        self.assertEqual(TEXT.count("secrets.SEC_USER_AGENT"), 1)
        self.assertNotIn("SEC_USER_AGENT", script(BY_ID["ledger"]))                      # 명령 줄에 끼워 넣지 않는다

    def test_guard_gets_the_files_the_job_really_makes(self):
        prev, rows, tar = re.search(r'us_ledger_guard\.py check "(.+?)" "(.+?)" (\S+)$', script(BY_ID["ledger_check"]), re.M).groups()
        run = script(BY_ID["ledger"])
        self.assertLess(run.index(f'us_ledger_guard.py save "{prev}"'), run.index("us_event_ledger_collector.py"))
        self.assertIn(f'us_integrity.py snapshot "{rows}"', TEXT)
        self.assertIn(f"cp us-data.tar.gz {tar}", TEXT)
        self.assertIn("tar czf us-data.tar.gz us-screener-data", TEXT)                   # tar 안의 자리(us_ledger_guard.MEMBER)

    def test_alert_covers_every_way_to_fail(self):
        a = next(s for s in STEPS if key(s, "name").startswith("Failure alert"))
        cond = a[a.index("if: >-"):a.index("env:")]
        for c in ("steps.ledger.outcome == 'failure'", "steps.ledger_check.outcome == 'failure'", "env.SOFT_FAIL_LEDGER == '1'"):
            self.assertIn(c, cond)
        for c in ("${{ env.SOFT_FAIL_LEDGER && '공시원장' || '' }}${{ env.LEDGER_GUARD && format('({0})', env.LEDGER_GUARD) || '' }}", "공시원장 ${{ steps.ledger.outcome || '-' }}/${{ steps.ledger_check.outcome || '-' }}"):
            self.assertIn(c, a)

    def test_integrity_covers_append_only_tables(self):
        self.assertEqual(sorted(us_integrity.TABLES["us_events.db"]), sorted(L.APPEND_ONLY))

    @unittest.skipUnless(sys.platform == "linux", "러너와 같은 리눅스에서만")
    def test_exec_timeout_really_ends_the_child(self):
        with tempfile.TemporaryDirectory() as td:
            mark = pathlib.Path(td) / "alive"
            code = f"import time,pathlib\nwhile True: pathlib.Path({str(mark)!r}).write_text(str(time.time())); time.sleep(.05)"
            r = subprocess.run(["bash", "-e", "-c", 'exec timeout --signal=INT --kill-after=2 1 "$0" -c "$1"', sys.executable, code], capture_output=True)
            self.assertNotEqual(r.returncode, 0)
            last = mark.read_text()
            time.sleep(.5)
            self.assertEqual(mark.read_text(), last)


class Guard(Tmp):
    """정본에 r1 이 든 원장이 있고(실행 전 행수 · 직전 정본 tar), 이번 실행이 r2 를 더한 상황에서 하나씩 고장 낸다."""

    def setUp(self):
        super().setUp()
        self.data = self.dir / "us-screener-data"
        self.db, self.prev = self.data / "us_events.db", self.dir / "tmp" / "ledger_prev" / "us_events.db"
        self.rows, self.tar, self.env = self.dir / "rows_before.json", self.dir / "us-data-prev.tar.gz", self.dir / "env"
        self.data.mkdir()
        self.env.write_text("")

    def make(self, path, runs, extra=None):
        con, _ = L.open_ledger(path)
        for r, at in runs:
            add_run(con, r, at)
        if extra:
            con.execute(extra)
        con.close()

    def published(self, extra=None):
        self.make(self.db, [("r1", T0)], extra)
        self.snapshot()
        with tarfile.open(self.tar, "w:gz") as t:
            t.add(self.data, arcname="us-screener-data")

    def snapshot(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.rows.write_text(json.dumps(us_integrity.counts(self.data)), encoding="utf-8")

    def cli(self, *args):
        r = subprocess.run([sys.executable, str(ROOT / "us_ledger_guard.py"), *map(str, args)], capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, "US_DATA_DIR": str(self.data), "GITHUB_ENV": str(self.env), "PYTHONIOENCODING": "utf-8"})
        self.assertNotIn("Traceback", r.stderr)
        return r

    def save(self):
        return self.cli("save", self.prev).returncode

    def second_run(self):
        con, _ = L.open_ledger(self.db)
        add_run(con, "r2", T1)
        con.close()

    def check(self):
        r = self.cli("check", self.prev, self.rows, self.tar)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.out = r.stdout
        return "SOFT_FAIL_LEDGER=1" in self.env.read_text(encoding="utf-8")

    def gate(self):
        """진짜 게이트 → 통과했나."""
        with mock.patch.object(us_integrity, "DATA_DIR", self.data), contextlib.redirect_stdout(io.StringIO()):
            return us_integrity.main(["check", str(self.rows)]) == 0

    def runs(self):
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            return [r for (r,) in c.execute("SELECT run_id FROM ledger_run ORDER BY 1")]

    def after(self, runs, alarm):
        self.assertEqual(self.check(), alarm, self.out)
        self.assertEqual(self.runs(), runs, self.out)
        self.assertTrue(self.gate(), self.out)
        self.assertEqual([p.name for p in self.data.iterdir()], ["us_events.db"])        # 저널 · 임시 파일이 정본 tar 에 섞이지 않는다

    def kill_mid_write(self, n=20000):
        code = ("import sqlite3,os,sys; c=sqlite3.connect(sys.argv[1],isolation_level=None); c.execute('PRAGMA cache_size=%d'); c.execute('BEGIN IMMEDIATE')\n" % (1 if n > 1000 else 2000) +
                f"for i in range({n}): c.execute(\"INSERT INTO fetch_queue(accession_no,kind,cik,queued_at) VALUES (?,'form4_xml',1,'x')\",(str(i),))\nos._exit(9)")
        subprocess.run([sys.executable, "-c", code, str(self.db)])
        self.assertTrue(self.db.with_name("us_events.db-journal").exists(), "저널이 남아야 이 시험이 뜻이 있다")

    def test_good_file_is_kept(self):
        self.published(), self.save(), self.second_run()
        self.after(["r1", "r2"], False)

    def test_killed_mid_write_keeps_what_was_committed(self):
        self.published(), self.save(), self.second_run(), self.kill_mid_write()
        self.after(["r1", "r2"], False)

    def test_killed_in_a_small_transaction(self):
        """아직 파일에 안 쓴 채 죽으면 SQLite 는 남은 저널을 되감지도 지우지도 않는다 — 그대로 두면 정본 tar 에 섞인다."""
        self.published(), self.save(), self.second_run(), self.kill_mid_write(50)
        self.after(["r1", "r2"], False)

    def test_damaged(self):
        self.published(), self.save()
        self.db.write_bytes(b"not a database" * 1000)
        self.after(["r1"], True)

    def test_missing(self):
        self.published(), self.save()
        self.db.unlink()
        self.after(["r1"], True)

    def test_fewer_rows_but_consistent(self):
        """자체 검사는 통과하지만 게이트가 막는 모양 — 원장이 통째로 새로 만들어짐."""
        self.published(), self.save()
        self.db.unlink()
        self.make(self.db, [])
        self.after(["r1"], True)

    def test_damaged_and_copy_missing_uses_the_tar(self):
        self.published()
        self.db.write_bytes(b"x" * 9000)
        self.after(["r1"], True)

    def test_damaged_and_copy_truncated_uses_the_tar(self):
        self.published(), self.save()
        self.prev.write_bytes(self.prev.read_bytes()[:30000])
        self.db.write_bytes(b"x" * 9000)
        self.after(["r1"], True)

    def test_intact_file_is_never_dropped_without_a_good_copy(self):
        self.published(), self.second_run()
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            c.execute("CREATE INDEX extra ON event_ledger(form)")                       # 자체 검사에만 걸린다
        self.tar.unlink()
        self.after(["r1", "r2"], True)

    def test_published_file_itself_fails_the_self_check(self):
        self.published("CREATE INDEX extra ON event_ledger(form)"), self.save()
        self.after(["r1"], True)
        self.assertIn("사람이 봐야 한다", self.out)
        self.assertIn("LEDGER_GUARD=직전본도 이상-확인 필요\n", self.env.read_text(encoding="utf-8"))

    def test_first_run_ever(self):
        self.snapshot()
        self.assertEqual(self.save(), 0)
        self.assertFalse(self.check(), self.out)                                         # 묶음을 못 받아 파일도 없음
        self.make(self.db, [("r1", T0)])
        self.after(["r1"], False)

    def test_first_run_damaged_leaves_nothing(self):
        self.snapshot(), self.save()
        self.db.write_bytes(b"x" * 5000)
        self.assertTrue(self.check(), self.out)
        self.assertEqual(list(self.data.iterdir()), [])
        self.assertTrue(self.gate())

    def test_save_refuses_to_go_on_without_a_good_copy(self):
        self.published()
        self.db.write_bytes(b"x" * 9000)
        self.assertEqual(self.save(), 1)                                                 # bash -e 라 수집기를 부르지 않는다
        self.assertFalse(self.prev.exists())
        self.assertIn("SOFT_FAIL_LEDGER=1", self.env.read_text(encoding="utf-8"))


class Notify(Tmp):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(notify, "DATA_DIR", self.dir)
        p.start(), self.addCleanup(p.stop)

    def ledger(self, *runs):
        con, _ = L.open_ledger(self.dir / "us_events.db")
        for kw in runs:
            add_run(con, **kw)
        return con

    def health(self, session="20261228"):
        with mock.patch.dict(os.environ, {"US_SESSION_DATE": session}):
            return notify.ledger_health()

    NOTE = dict(run_id="r1", at=T0, note={"created": True, "warnings": ["2026-12-28 8-K 접수 시각 이상"]}, n_new={"8K": {"live": 1, "lagged": 1}})
    WARN = ["공시원장 새로 만듦 — 첫 도입이 아니면 앞의 처음 본 시각이 사라진 것", "공시원장 늦게 나타난 공시 1건", "공시원장 원문 2건 포기(3회 실패)", "공시원장 2026-12-28 8-K 접수 시각 이상"]

    def noted(self):
        con = self.ledger(self.NOTE)
        L.add_step(con, "r1", "form4_xml", lambda: L.from_iso(T0), 1, 0, 2, {"new_failed": 2})
        con.close()

    def test_no_file_no_change(self):
        self.assertEqual((self.health(), notify.ledger_line()), (("", []), []))

    def test_quiet_day(self):
        self.ledger(dict(run_id="r1", at=T0)).close()
        self.assertEqual(self.health(), ("공시원장 2(~12-28)", []))

    def test_warnings_only_from_this_session(self):
        self.noted()
        self.assertEqual(self.health(), ("공시원장 2(~12-28)", self.WARN))
        self.assertEqual(self.health("20261229"), ("공시원장 2(~12-28)", []))            # 다음 날 원장이 실패해 새 기록이 없으면 되풀이하지 않는다

    def test_queue_older_than_two_runs(self):
        con = self.ledger(*(dict(run_id=f"r{i}", at=f"2026-12-2{i}T08:40:00Z") for i in (6, 7, 8)))
        con.execute("INSERT INTO fetch_queue(accession_no,kind,cik,queued_at) VALUES ('a','form4_xml',1,'2026-12-26T08:40:00Z')")
        con.close()
        self.assertEqual(self.health()[1], ["공시원장 원문 1건이 두 실행 넘게 밀림"])

    def test_reaches_the_health_line(self):
        self.noted()
        with mock.patch.dict(os.environ, {"US_SESSION_DATE": "20261228"}):
            line, warn = notify.db_health()
        self.assertIn(" · 공시원장 2(~12-28)", line)
        self.assertEqual([w for w in warn if w.startswith("공시원장")], self.WARN)

    def test_reaches_the_messages_without_ranking(self):
        """부분 수집 · 시세 0행 · 휴장일 — 순위를 안 보내는 세 갈래가 모두 원장 경고 줄을 붙인다."""
        self.noted()
        with mock.patch.dict(os.environ, {"US_SESSION_DATE": "20261228"}):
            self.assertEqual(notify.ledger_line(), ["⚠️ " + " · ".join(self.WARN)])
        src = (ROOT / "us_notify_test.py").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"\+ ledger_line\(\)", src)), 3)

    def test_unreadable_is_a_warning_not_a_crash(self):
        (self.dir / "us_events.db").write_bytes(b"x" * 5000)
        self.assertEqual((self.health()[0], len(self.health()[1])), ("공시원장 ?", 1))

    def test_bad_note_is_a_warning_not_a_crash(self):
        con = self.ledger(dict(run_id="r1", at=T0))
        con.execute("INSERT INTO ledger_run SELECT 'r2', session_date, listed_at, status, zip_built_at, zip_bytes, ciks_known, ciks_read, max_filing_date, settled_date, n_new, n_seen, n_old_skipped, '{bad' FROM ledger_run")
        con.close()
        self.assertEqual((self.health()[0], len(self.health()[1])), ("공시원장 ?", 1))


if __name__ == "__main__":
    unittest.main()
