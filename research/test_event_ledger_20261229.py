# -*- coding: utf-8 -*-
"""일별 공시 사건 원장 수집기 초안의 단위 시험 + 결함 주입 시험 — 외부 네트워크 0(127.0.0.1 과 가짜 응답만), 운영 DB 0.
사용: python test_event_ledger.py [시험 묶음 이름 …]        예: Listing Forms. 이름을 안 주면 전부. 시험 수와 결과를 끝에 찍는다"""
import atexit
import collections
import contextlib
import datetime as dt
import hashlib
import http.server
import importlib.util
import io
import itertools
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import requests

HERE = Path(__file__).resolve().parent
# 지금 자리(impl/)와 적용한 뒤의 자리(시험은 research/ · 수집기는 저장소 루트) 어디서든 돈다
CODE = next(d for d in (HERE, HERE.parent) if (d / "us_event_ledger_collector.py").exists())
DRAFT = next(d for d in (HERE.parent, HERE / "event_ledger_20261227") if (d / "schema_v1.sql").exists())      # schema_v1.sql · draft_*.py 가 있는 폴더
sys.path[:0] = [str(CODE), str(HERE)]
import us_event_ledger_collector as L  # noqa: E402

UTC = dt.timezone.utc
TMP = Path(tempfile.mkdtemp(prefix="ledger_test_"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
D = dt.date.fromisoformat


def load(name):
    spec = importlib.util.spec_from_file_location(name, DRAFT / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def et(s):
    """'2026-12-29 03:45'(동부) → UTC 시각."""
    return dt.datetime.fromisoformat(s).replace(tzinfo=L.NY).astimezone(UTC)


class Reply:
    """requests.Response 흉내 — 수집기가 쓰는 부분만."""

    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self.content, self.headers = status, body, headers or {}

    def iter_content(self, chunk_size):
        yield from (self.content[i:i + chunk_size] for i in range(0, len(self.content), chunk_size))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


class World:
    """하루하루 돌려 보는 작은 세계: 회사 · 공시 · 원문 · 시계 · SEC 응답."""

    def __init__(self, companies=((1, "AAA"), (2, "BBB"), (3, "CCC")), universe=("AAA",)):
        self.dir = Path(tempfile.mkdtemp(dir=TMP))
        self.filers = {c: [] for c, _ in companies}
        self.xml, self.faults, self.requests, self.sleeps, self.calls = {}, collections.defaultdict(list), [], [], []
        self.mono, self.latency, self.knows_built, self.on_xml = 0.0, 0.0, True, None
        self.zip_bytes = None                      # 정해 두면 이 바이트를 그대로 준다(손상 시험)
        f = sqlite3.connect(self.dir / "us_fundamentals.db")
        f.executescript("CREATE TABLE cik_ticker (cik INTEGER NOT NULL, ticker TEXT NOT NULL, name TEXT, updated TEXT, PRIMARY KEY (cik, ticker));"
                        "CREATE TABLE xbrl_meta (key TEXT PRIMARY KEY, value TEXT);"
                        "CREATE TABLE earnings_events (cik INTEGER NOT NULL, accn TEXT NOT NULL, form TEXT, filed TEXT, accepted TEXT, items TEXT, report_date TEXT, is_earnings INTEGER, PRIMARY KEY (cik, accn));")
        f.executemany("INSERT INTO cik_ticker VALUES (?,?,'x','2026-12-22')", companies)
        f.commit()
        f.close()
        o = sqlite3.connect(self.dir / "us_ohlcv.db")
        o.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT)")
        o.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261223',?)", [(s,) for s in universe])
        o.commit()
        o.close()

    # 자료 만들기
    def fund(self, sql, *rows):
        c = sqlite3.connect(self.dir / "us_fundamentals.db")
        c.executemany(sql, rows or [()])
        c.commit()
        c.close()

    def add_company(self, cik, ticker, updated="2026-12-22"):
        self.filers.setdefault(cik, [])
        self.fund("INSERT INTO cik_ticker VALUES (?,?,'x',?)", (cik, ticker, updated))

    def file(self, cik, acc, form, day, accepted=None, items="", doc=None, xml=None):
        doc = doc if doc is not None else ("xslF345X06/form4.xml" if form in ("4", "4/A", "5", "5/A") else "main.htm")
        self.filers[cik].append((acc, form, day, accepted if accepted is not None else f"{day}T21:10:00.000Z", items, doc))
        if xml is not None or form in ("4", "4/A", "5", "5/A"):
            self.xml.setdefault(acc, xml if xml is not None else L.fixture_xml(issuer=cik))
        return acc

    def day(self, day, n4=1, n8=1, cik=1):
        """평범한 영업일 하루 — Form 4 n4 건, 8-K n8 건."""
        k = day.replace("-", "")
        return [self.file(cik, f"{k}{cik:02d}-26-{i:06d}", "4", day) for i in range(1, n4 + 1)] + [self.file(cik, f"{k}{cik:02d}-26-{500 + i:06d}", "8-K", day, items="2.02,9.01") for i in range(1, n8 + 1)]

    # SEC 흉내
    def get(self, url, headers=None, timeout=None, stream=False, allow_redirects=False):
        path = url.split("sec.test", 1)[1]
        self.requests.append((self.mono, path))
        self.calls.append((path, timeout, stream, allow_redirects))
        self.headers = headers
        self.mono += self.latency
        kind = "zip" if path == L.ZIP_PATH else "index" if "daily-index" in path else "xml"
        if kind == "xml" and self.on_xml:
            self.on_xml(path)
        for key in (path, kind):
            if self.faults[key]:
                f = self.faults[key].pop(0) if isinstance(self.faults[key], list) else self.faults[key]
                if isinstance(f, Exception):
                    raise f
                if f is not None:
                    return Reply(f) if isinstance(f, int) else f
        if kind == "zip":
            h = {"Content-Length": str(len(self.payload))}
            if self.knows_built:
                h["Last-Modified"] = self.built.astimezone(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")
            return Reply(200, self.payload, h)
        if kind == "index":
            return Reply(200, self.index.encode())
        acc = path.split("/")[-2]
        body = self.xml.get(f"{acc[:10]}-{acc[10:12]}-{acc[12:]}")
        return Reply(200, body) if body is not None else Reply(404)

    def sleep(self, s):
        self.sleeps.append(s)
        self.mono += s

    def xml_paths(self):
        return [p for _, p in self.requests if p.startswith("/Archives/edgar/data/")]

    def run(self, now, built=None, visible=None, **kw):
        """now(동부)에 한 번 돌린다. built 를 안 주면 그날 새벽 3시. visible(행) 이 거짓인 공시는 이번 묶음에 없다. → (결과, 출력, 실패 표시)"""
        now = et(now) if isinstance(now, str) else now
        self.built = et(built) if built else now.astimezone(L.NY).replace(hour=3, minute=1).astimezone(UTC)
        z = self.dir / "src.zip"
        L.fixture_zip(z, {c: [r for r in rows if visible is None or visible(r)] for c, rows in self.filers.items()})
        self.payload = self.zip_bytes if self.zip_bytes is not None else z.read_bytes()
        z.unlink()
        self.requests, self.sleeps, self.calls, tick = [], [], [], itertools.count()
        t0 = self.mono
        clock = lambda: now + dt.timedelta(seconds=next(tick) + int(self.mono - t0))  # noqa: E731 — 부를 때마다 1초 + 요청 · 대기에 쓴 시간
        env, out = self.dir / "github_env", io.StringIO()
        env.unlink(missing_ok=True)
        real = L.collect
        with mock.patch.dict(os.environ, {"GITHUB_ENV": str(env), "RUNNER_TEMP": str(self.dir), "SEC_USER_AGENT": "test-agent", "US_SESSION_DATE": "20261228"}), \
                mock.patch.object(L, "DATA_DIR", self.dir), contextlib.redirect_stdout(out), \
                mock.patch.object(L, "Sec", lambda ua: Sec(ua, self)), mock.patch.object(L, "collect", lambda *a, **k: self.__dict__.__setitem__("result", real(*a, clock=clock, **{**k, **kw}))):
            self.result = None
            self.rc = L.main([])
        return self.result, out.getvalue(), env.exists() and env.read_text() or ""

    def q(self, sql, *a):
        c = sqlite3.connect(self.dir / "us_events.db")
        try:
            return c.execute(sql, a).fetchall()
        finally:
            c.close()

    def hashes(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.dir.glob("*.db") if p.name != "us_events.db"}


RealSec = L.Sec


def Sec(ua, world):
    return RealSec(ua, base="https://sec.test", session=world, sleep=world.sleep, mono=lambda: world.mono)


def started(**kw):
    """기준선까지 돌린 세계 — 12-28(월) 새벽... 이 아니라 12-23(수) 접수분까지 본 상태(12-24 새벽 실행)."""
    w = World(**kw)
    for d in ("2026-12-21", "2026-12-22", "2026-12-23"):
        w.day(d)
    w.run("2026-12-24 03:45")
    return w


FLAG = "SOFT_FAIL_LEDGER=1"
MON, TUE_RUN, WED_RUN, THU_RUN = "2026-12-28", "2026-12-29 03:45", "2026-12-30 03:45", "2026-12-31 03:45"


class Schema(unittest.TestCase):
    def test_same_as_schema_v1(self):
        m = sqlite3.connect(":memory:")
        m.executescript((DRAFT / "schema_v1.sql").read_text(encoding="utf-8"))
        self.assertEqual(L.schema_of(m), L.expected_schema())
        self.assertEqual(sum(k[0] == "trigger" for k in L.expected_schema()), 27)
        self.assertEqual(sum(k[0] == "table" for k in L.expected_schema()), 10)

    def test_locks_block_update_delete_replace_upsert_on_every_table(self):
        with tempfile.TemporaryDirectory() as td:
            con, _ = L.open_ledger(Path(td) / "e.db")
            ts = "2026-12-29T08:00:00Z"
            vals = {"event_ledger": ("a", 1, "F4", "4", None, None, "2026-12-28", None, "", None, None, None, ts, "live", "r"), "ledger_cik": (1, ts, "r"), "form4_filing": ("a", 1, None, None, None, None, None, None, 1, "", ts, "1", "r"),
                    "form4_owner": ("a", 1, 0, 0, 0, 0, None), "form4_tx": ("a", 1, None, "P", "A", 1, 1, 1, "D", None), "event_text": ("a", "summary", "x", "1", "d", "", "c", None, ts, "r"),
                    "ledger_run": ("r", None, ts, "ok", None, 1, 1, 1, None, "2026-12-28", "{}", 0, 0, None), "ledger_run_step": ("r", "s", ts, 0, 0, 0, None), "ledger_change": ("a", 1, "f", None, None, ts, "r")}
            self.assertEqual(set(vals), set(L.APPEND_ONLY))
            for t, v in vals.items():
                with self.subTest(t):
                    cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]      # 계산 칸(source_url)은 여기 안 나온다
                    ins = f"INTO {t} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
                    self.assertEqual(con.execute("INSERT " + ins, v).rowcount, 1)
                    before = con.execute(f"SELECT * FROM {t}").fetchall()
                    last = cols[-1]
                    for sql, args in ((f"UPDATE {t} SET {last}='zz'", ()), (f"DELETE FROM {t}", ())):
                        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                            con.execute(sql, args)
                    changed = v[:-1] + ("zz",)
                    con.execute("INSERT OR REPLACE " + ins, changed)
                    con.execute("INSERT " + ins + f" ON CONFLICT DO UPDATE SET {last}='zz'", changed)
                    self.assertEqual(con.execute("INSERT " + ins, changed).rowcount, 0)
                    self.assertEqual(con.execute(f"SELECT * FROM {t}").fetchall(), before)
            con.close()

    def test_any_missing_lock_stops_writing(self):
        w = started()
        w.day(MON)
        for name in sorted(n for t, n in L.expected_schema() if t == "trigger"):
            with self.subTest(name):
                c = sqlite3.connect(w.dir / "us_events.db")
                sql = c.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
                c.execute(f"DROP TRIGGER {name}")
                c.commit()
                n = w.q("SELECT COUNT(*) FROM event_ledger")
                _, out, flag = w.run(TUE_RUN)
                self.assertIn("schema_v1 과 다름", out)
                self.assertIn(name, out)
                self.assertIn(FLAG, flag)
                self.assertEqual(w.requests, [])               # SEC 도 두드리지 않는다
                self.assertEqual(w.q("SELECT COUNT(*) FROM event_ledger"), n)
                c.execute(sql)
                c.commit()
                c.close()
        self.assertEqual(w.run(TUE_RUN)[2], "")

    def test_extra_or_altered_objects_rejected(self):
        for sql in ("CREATE TRIGGER t2 AFTER INSERT ON event_ledger BEGIN SELECT 1; END", "ALTER TABLE event_ledger ADD COLUMN x", "DROP INDEX ix_ledger_cik_date"):
            with self.subTest(sql):
                w = started()
                c = sqlite3.connect(w.dir / "us_events.db")
                c.execute(sql)
                c.commit()
                c.close()
                self.assertIn(FLAG, w.run(TUE_RUN)[2])

    def test_bad_values_are_errors_not_silence(self):
        with tempfile.TemporaryDirectory() as td:
            con, _ = L.open_ledger(Path(td) / "e.db")
            good = dict(accession_no="a", cik=1, event_type="F4", form="4", filing_date="2026-12-28", first_seen_at="2026-12-29T08:00:00Z", seen_mode="live", run_id="r")
            for k, v in (("filing_date", None), ("filing_date", "20261228"), ("filing_date", ""), ("cik", "x"), ("event_type", "8-K"), ("seen_mode", "late"), ("first_seen_at", "2026-12-29T08:00:00"), ("run_id", None)):
                with self.subTest(k=k, v=v), self.assertRaises(sqlite3.IntegrityError):
                    r = {**good, k: v}
                    con.execute(f"INSERT INTO event_ledger ({','.join(r)}) VALUES ({','.join('?' * len(r))})", tuple(r.values()))
            con.close()

    def test_source_has_no_silent_insert_and_no_contact(self):
        src = Path(L.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(src, r"(?i)insert\s+or\s+(ignore|replace)")
        self.assertNotRegex(src, r"[\w.]+@[\w.]+\.\w+")


class SeenRules(unittest.TestCase):
    def test_judge_and_mode_equal_draft_on_grid(self):
        R = load("draft_seen_rules")
        run0, n = dt.datetime(2026, 12, 18, 3, 45), 0
        hol = L.federal_holidays(2026) | L.federal_holidays(2027)
        for day, hour in itertools.product(range(20), (3, 14, 23)):
            run = run0.replace(hour=hour) + dt.timedelta(days=day)
            for back in (None, 0, 1, 5, 6, 7, 13, 30, 80):
                built = None if back is None else run - dt.timedelta(hours=back)
                for prev in (None, 1, 2, 5, 12):
                    p = None if prev is None else run.date() - dt.timedelta(days=prev)
                    for types in (set(), {"8K"}, {"F4"}, {"OFFER"}, {"F4", "8K"}, {"F4", "8K", "OFFER"}):
                        n += 1
                        self.assertEqual(L.judge(built, run, p, hol, lambda d: types), R.judge(built, run, p, hol, lambda d: types), (built, run, p, types))
        self.assertGreater(n, 10000)
        for fd, cik, prev in itertools.product((D("2026-12-22"), D("2026-12-23"), D("2026-12-28")), (1, 9), (None, D("2026-12-23"))):
            self.assertEqual(L.seen_mode(fd, cik, prev, {1}), R.seen_mode(fd, cik, prev, {1}))

    def test_draft_scenarios_through_the_real_collector(self):
        """초안이 여러 날을 이어 돌린 상황을 가짜 묶음 · 실제 DB 로 끝까지 돌려 같은 판정이 나오는지."""
        R = load("draft_seen_rules")
        N = lambda d, b=None, k=True: (f"2027-01-{d:02d} 03:45", b or f"2027-01-{d:02d} 03:01", k)  # noqa: E731
        late = lambda row, built: row[2] == "F4" and row[0] == (built + dt.timedelta(hours=2)).date() - dt.timedelta(days=1)  # noqa: E731
        cases = {"한 주": ([N(5), N(6), N(7), N(8), N(9), N(12)], None), "하루 거름": ([N(5), N(6), N(8)], None), "같은 날 두 번": ([N(5), N(6), ("2027-01-06 05:45", "2027-01-06 03:01", True)], None),
                 "낮 묶음이 남음": ([N(5), N(6), N(7, "2027-01-06 14:00"), N(8)], None), "갱신 시각 모름": ([N(5), N(6), N(7, "2027-01-06 03:01", False), N(8, "2027-01-06 03:01", False), N(9, k=False)], None),
                 "Form 4 가 하루 늦음": ([N(5), N(6), N(7)], lambda r, b: late(r, b) and b.day > 5)}
        for name, (days, hide) in cases.items():
            with self.subTest(name):
                want = R.play(days, **({"hide": hide} if hide else {}))
                w = World()
                got = []
                for run, built, knows in days:
                    b = dt.datetime.fromisoformat(built)
                    last = (b + dt.timedelta(hours=2)).date() - dt.timedelta(days=1)
                    rows = {(last - dt.timedelta(days=i), t) for i in range(30) for t in ("F4", "8K") if (last - dt.timedelta(days=i)).weekday() < 5}
                    if b.hour in range(8, 18):
                        rows |= {(b.date(), "8K")}
                    rows = {r for r in rows if not (hide and hide((r[0], 1, r[1]), b))}
                    w.filers[1] = []
                    for d, t in sorted(rows):
                        w.file(1, f"{d:%Y%m%d}00-27-{1 if t == 'F4' else 2:06d}", "4" if t == "F4" else "8-K", d.isoformat())
                    w.knows_built = knows
                    res, out, _ = w.run(run, built)
                    got.append((res["info"]["status"], res["info"]["settled"].isoformat(), res["info"]["n_mode"]))
                self.assertEqual(got, want)

    def test_federal_holidays(self):
        self.assertEqual(sorted(d.isoformat() for d in L.federal_holidays(2026)), ["2026-01-01", "2026-01-19", "2026-02-16", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26", "2026-12-25"])
        self.assertIn(D("2027-07-05"), L.federal_holidays(2027))
        self.assertIn(D("2027-12-31"), L.federal_holidays(2028))   # 2028-01-01 이 토요일 → 전년 말 금요일(해를 넘는 경우)

    def test_constants_are_the_agreed_ones(self):
        self.assertEqual((L.WINDOW_DAYS, L.READ_MIN, L.REQ_GAP_S, L.XML_BUDGET_S, L.XML_RETRY_WAIT_S, L.ZIP_WAITS_S, L.MAX_ATTEMPTS, L.QUEUE_MAX_RUNS, L.ZIP_LIMIT_S, L.XML_LIMIT_S), (10, 0.9, 0.2, 600, 2, (30, 120), 3, 2, 240, 60))
        self.assertLess(L.STEP_LIMIT_S, 20 * 60)

    def test_missing_day_is_not_settled_later(self):
        """월요일 Form 4 가 통째로 없으면, 화요일분이 다 온 뒤에도 · 하루를 걸러도 · 같은 묶음을 다시 받아도 월요일을 확정하지 않는다."""
        w = started()                                                            # ① 다음 날에도 여전히 없음
        w.day(MON, n4=0)
        self.assertEqual(w.run(TUE_RUN)[0]["info"]["status"], "form_missing")
        w.day("2026-12-29")
        res, out, flag = w.run(WED_RUN)
        self.assertEqual((res["info"]["status"], res["info"]["settled"], FLAG in flag), ("form_missing", D("2026-12-27"), True))
        self.assertIn(f"{MON} 접수분에", out)
        w.file(1, "0000000001-26-000777", "4", MON)                              # 뒤늦게 온 것은 lagged 가 아니라 live 다
        w.day("2026-12-30")
        res, _, flag = w.run(THU_RUN)
        self.assertEqual((res["info"]["status"], res["info"]["settled"], res["info"]["n_mode"], flag), ("ok", D("2026-12-30"), {"live": 3}, ""))
        w = started()                                                            # ② 같은 묶음을 다시 받음
        w.day(MON, n4=0)
        w.run(TUE_RUN)
        res, _, flag = w.run(WED_RUN, "2026-12-29 03:01")
        self.assertEqual((res["info"]["status"], res["info"]["settled"] < D(MON), FLAG in flag), ("stale_source", True, True))
        w = started()                                                            # ③ 화요일 실행을 거름
        w.day(MON, n4=0)
        w.day("2026-12-29")
        res, _, flag = w.run(WED_RUN)
        self.assertEqual((res["info"]["status"], res["info"]["settled"], FLAG in flag), ("form_missing", D("2026-12-27"), True))

    def test_missing_day_is_released_after_the_window(self):
        """끝내 안 채워지는 날 하나가 원장을 영영 붙잡지는 않는다."""
        types = lambda d: {"8K"} if d == D(MON) else L.CORE  # noqa: E731
        out = []
        for run, prev in (("2027-01-07T03:45", "2026-12-27"), ("2027-01-08T03:45", "2026-12-27"), ("2027-01-12T03:45", "2026-12-27")):
            t = dt.datetime.fromisoformat(run)
            out.append(L.settle(t, t, D(prev), L.federal_holidays(2026) | L.federal_holidays(2027), types))
        self.assertEqual(out, [("form_missing", D("2026-12-27"), D(MON), []), ("form_missing", D("2026-12-27"), D(MON), []), ("ok", D("2027-01-11"), None, [D(MON)])])

    def test_giving_up_on_a_missing_day_is_said_once(self):
        """오래 쉰 뒤 처음 본 빈 날도, 붙잡다 놓아준 날도 조용히 넘어가지 않는다."""
        w = started()
        w.day(MON, n4=0)
        for d in ("2027-01-15", "2027-01-19"):
            w.day(d)
        res, out, flag = w.run("2027-01-20 03:45")
        self.assertEqual((res["info"]["status"], res["info"]["settled"], FLAG in flag), ("ok", D("2027-01-19"), True))
        self.assertIn(f"{MON} 접수분에", out)
        w.day("2027-01-20")
        self.assertEqual(w.run("2027-01-21 03:45")[2], "")

    def test_unknown_bundle_time_after_a_long_weekend(self):
        """갱신 시각을 모르는 화요일(월요일 휴일) 실행 — 마지막 영업일(금)을 확정하지 않는다."""
        t = dt.datetime.fromisoformat("2027-01-19T03:45")
        self.assertEqual(L.settle(None, t, D("2027-01-13"), L.federal_holidays(2027), lambda d: L.CORE)[:2], ("ok", D("2027-01-14")))

    def test_first_run_with_unknown_old_bundle_makes_no_baseline(self):
        w = World()
        w.day("2026-12-10")
        w.knows_built = False
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res, FLAG in flag, w.q("SELECT COUNT(*) FROM ledger_run")), (None, True, [(0,)]))
        w.knows_built = True
        w.day("2026-12-23")
        w.day(MON)
        w.day("2026-12-29")
        self.assertEqual(set(w.run(WED_RUN)[0]["info"]["n_mode"]), {"baseline"})

    def test_dst_changeover_runs(self):
        """서머타임이 바뀌는 주에도 전날이 확정된다(러너 시각은 08:17 UTC 고정)."""
        for utc, want in (("2027-03-16T08:17", "2027-03-15"), ("2027-11-09T08:17", "2027-11-08")):
            t = dt.datetime.fromisoformat(utc).replace(tzinfo=UTC)
            st, s = L.judge((t - dt.timedelta(hours=1)).astimezone(L.NY), t.astimezone(L.NY), None, L.federal_holidays(2027), lambda d: L.CORE)
            self.assertEqual((st, s.isoformat()), ("ok", want))


class Listing(unittest.TestCase):
    def test_first_run_is_baseline_and_second_is_live(self):
        w = World()
        w.day("2026-12-01")                          # 창(확정일 10일 전)보다 오래된 것
        for d in ("2026-12-21", "2026-12-22", "2026-12-23"):
            w.day(d)
        res, out, flag = w.run("2026-12-24 03:45")
        self.assertEqual((res["info"]["n_mode"], flag, w.rc), ({"baseline": 6}, "", 0))
        self.assertEqual((w.xml_paths(), w.q("SELECT COUNT(*) FROM fetch_queue")), ([], [(0,)]))
        self.assertIn("새로 만듦", out)
        self.assertEqual(w.q("SELECT n_old_skipped, session_date, settled_date FROM ledger_run"), [(2, "20261228", "2026-12-23")])
        self.assertEqual(w.q("SELECT COUNT(*) FROM ledger_cik"), [(3,)])        # 공시가 없는 회사도 '읽은 회사'다
        w.day(MON)
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["n_mode"], res["info"]["status"], flag), ({"live": 2}, "ok", ""))
        self.assertNotIn("새로 만듦", out)
        self.assertEqual((len(w.xml_paths()), res["forms"]["done"], res["forms"]["left"]), (1, 1, 0))

    def test_same_bundle_twice_changes_nothing(self):
        w = started()
        w.day(MON)
        w.run(TUE_RUN)
        snap = [w.q(f"SELECT * FROM {t}") for t in ("event_ledger", "ledger_cik", "form4_filing", "form4_owner", "form4_tx")]
        res, _, flag = w.run("2026-12-29 09:00", "2026-12-29 03:01")
        self.assertEqual((res["info"]["n_mode"], res["info"]["n_seen"] > 0, flag, w.xml_paths()), ({}, True, "", []))
        self.assertEqual([w.q(f"SELECT * FROM {t}") for t in ("event_ledger", "ledger_cik", "form4_filing", "form4_owner", "form4_tx")], snap)

    def test_two_listed_companies_one_filing(self):
        """한 Form 4 가 신고인(상장사 2)과 발행사(상장사 1) 이력에 함께 실림 → 원장 2행 · 대기열 1행 · 원문 1번 · 회사는 발행사."""
        w = started()
        w.day(MON)
        acc = "0000000002-26-000777"
        for cik in (2, 1):
            w.file(cik, acc, "4", MON, xml=L.fixture_xml(issuer=1, owners=(2,), tx=(("P", 100, "10.5"), ("P", 7, "11"))))
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((flag, res["info"]["queued"]), ("", 2))
        self.assertEqual(w.q("SELECT cik, tickers, seen_mode FROM event_ledger WHERE accession_no=? ORDER BY cik", acc), [(1, "AAA", "live"), (2, "BBB", "live")])
        self.assertEqual(sum("000000000226000777" in p for p in w.xml_paths()), 1)
        self.assertEqual(w.q("SELECT issuer_cik, n_owners, codes FROM form4_filing WHERE accession_no=?", acc), [(1, 1, "P2")])
        self.assertEqual(w.q("SELECT COUNT(*) FROM form4_tx WHERE accession_no=?", acc), [(2,)])

    def test_second_company_shows_up_a_day_later(self):
        w = started()
        w.day(MON)
        acc = w.file(1, "0000000001-26-000777", "4", MON)
        w.run(TUE_RUN)
        snap = w.q("SELECT * FROM form4_filing WHERE accession_no=?", acc)
        w.file(2, acc, "4", MON)
        w.day("2026-12-29")
        res, out, flag = w.run(WED_RUN)
        self.assertEqual(w.q("SELECT cik, seen_mode FROM event_ledger WHERE accession_no=? ORDER BY cik", acc), [(1, "live"), (2, "lagged")])
        self.assertEqual((flag, sum("000000000126000777" in p for p in w.xml_paths())), ("", 0))
        self.assertEqual(w.q("SELECT * FROM form4_filing WHERE accession_no=?", acc), snap)
        self.assertIn("뒤늦게 나타남", out)

    def test_joint_8k_in_two_companies(self):
        w = started()
        w.day(MON)
        for cik in (1, 2):
            w.file(cik, "0000000009-26-000001", "8-K", MON, items="1.01")
        res, _, flag = w.run(TUE_RUN)
        self.assertEqual((flag, res["info"]["n_new"]["8K"], res["info"]["queued"]), ("", {"live": 3}, 1))
        self.assertEqual(w.q("SELECT COUNT(*), COUNT(DISTINCT accession_no) FROM event_ledger WHERE event_type='8K' AND filing_date=?", MON), [(3, 2)])

    def test_duplicate_accession_inside_one_company(self):
        w = started()
        a, b = w.day(MON)
        w.filers[1] += [r for r in w.filers[1] if r[0] in (a, b)]           # 같은 접수번호가 한 파일에 두 번
        w.file(1, a, "4", MON, accepted=f"{MON}T23:59:00.000Z")             # 값이 다른 셋째
        res, _, flag = w.run(TUE_RUN)
        self.assertEqual((flag, res["info"]["n_mode"], len(w.xml_paths())), ("", {"live": 2}, 1))
        self.assertEqual(w.q("SELECT accepted_at FROM event_ledger WHERE accession_no=?", a), [(f"{MON}T21:10:00.000Z",)])

    def test_424b5_is_offer_only(self):
        """원장의 묶음은 OFFER 하나고 Form 4 원문 단계는 424B5 를 받지 않는다. v59 부터 424B5 앞부분은 다른 종류(mine_doc)로 따로 받는다(test_mine_badges_*.py)."""
        w = started()
        w.day(MON)
        w.file(1, "0000000001-26-000901", "424B5", MON, doc="d1.htm")
        w.file(1, "0000000001-26-000902", "424B5", MON, doc="xslF345X06/form4.xml")     # 파일명이 Form 4 처럼 생겨도
        for i, f in enumerate(("424B2", "424B3", "424B5/A", "8-K12B", "3", "S-8", "SC 13D", "10-KT", "FWP", "144A", "")):
            w.file(1, f"0000000001-26-0091{i:02d}", f, MON)
        res, _, flag = w.run(TUE_RUN)
        self.assertEqual((flag, res["info"]["n_new"]), ("", {"F4": {"live": 1}, "8K": {"live": 1}, "OFFER": {"live": 2}}))
        self.assertEqual(w.q("SELECT DISTINCT event_type, form, item_codes FROM event_ledger WHERE event_type='OFFER'"), [("OFFER", "424B5", "")])
        self.assertEqual(w.q("SELECT accession_no FROM form4_filing WHERE accession_no LIKE '0000000001-26-0009%'"), [])
        self.assertEqual(w.q("SELECT kind, COUNT(*) FROM fetch_queue GROUP BY 1"), [("mine_doc", 2)])      # 본문이 없어(404) 남은 것. Form 4 대기열에는 없다

    def test_424b5_does_not_hide_missing_forms(self):
        """직전 영업일에 424B5 만 있고 Form 4 · 8-K 가 없으면 '휴무'도 '정상'도 아니다."""
        w = started()
        w.file(1, "0000000001-26-000901", "424B5", MON)
        res, _, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["status"], res["info"]["settled"], FLAG in flag), ("form_missing", D("2026-12-23"), True))
        self.assertEqual(w.q("SELECT COUNT(*) FROM event_ledger WHERE event_type='OFFER'"), [(1,)])

    def test_form_types(self):
        want = {"4": "F4", "4/A": "F4", "5": "F5", "8-K/A": "8K", "424B5": "OFFER", "S-3ASR": "SHELF", "NT 20-F/A": "LATE", "6-K": "OTHER", "SCHEDULE 13D/A": "OTHER", "144": "OTHER"}
        self.assertEqual({k: L.FORM_TYPE.get(k) for k in want}, want)
        self.assertEqual(len(L.FORM_TYPE), 26)
        w = started()
        w.day(MON)
        for i, f in enumerate(sorted(L.FORM_TYPE)):
            w.file(2, f"0000000002-26-{i:06d}", f, MON)
        res, _, flag = w.run(TUE_RUN)
        self.assertEqual((flag, sum(res["info"]["n_mode"].values())), ("", 2 + len(L.FORM_TYPE)))

    def test_one_core_form_missing_saves_and_alerts(self):
        w = started()
        w.day(MON, n4=0)
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["status"], res["info"]["n_mode"], res["info"]["settled"]), ("form_missing", {"live": 1}, D("2026-12-23")))
        self.assertIn(FLAG, flag)
        w.day("2026-12-29")
        w.file(1, "0000000001-26-000400", "4", MON)                          # 빠졌던 것이 다음 날 온다
        res, out, flag = w.run(WED_RUN)
        self.assertEqual((res["info"]["status"], res["info"]["n_mode"], flag), ("ok", {"live": 3}, ""))

    def test_every_ledger_column(self):
        w = started()
        w.day(MON)
        f, real = {}, L.fixture_zip

        def rich(path, filers):                                                  # 보고 대상일 · 크기까지 서로 다른 값으로
            real(path, filers)
            with zipfile.ZipFile(path) as z:
                docs = {n: json.loads(z.read(n)) for n in z.namelist()}
            rec = docs["CIK0000000001.json"]["filings"]["recent"]
            rec["reportDate"] = [f"2026-11-{i + 1:02d}" for i in range(len(rec["form"]))]
            rec["size"] = [7000 + i for i in range(len(rec["form"]))]
            f.update({a: (rec["reportDate"][i], rec["size"][i]) for i, a in enumerate(rec["accessionNumber"])})
            with zipfile.ZipFile(path, "w") as z:
                for n, d in docs.items():
                    z.writestr(n, json.dumps(d))
        acc = w.file(1, "0000000001-26-000901", "8-K", MON, accepted="2026-12-28T13:00:00.000Z", items="1.01,9.01", doc="a8k.htm")
        w.file(1, "0000000001-26-000902", "10-Q", MON, items="이상한 항목", accepted="")
        with mock.patch.object(L, "fixture_zip", rich):
            w.run(TUE_RUN)
        c = sqlite3.connect(w.dir / "us_events.db")
        c.row_factory = sqlite3.Row
        row = dict(c.execute("SELECT * FROM event_ledger WHERE accession_no=?", (acc,)).fetchone())
        run, listed = c.execute("SELECT run_id, listed_at FROM ledger_run ORDER BY run_id DESC LIMIT 1").fetchone()
        q = dict(c.execute("SELECT * FROM event_ledger WHERE form='10-Q'").fetchone())
        c.close()
        seen = row.pop("first_seen_at")
        self.assertEqual(row, dict(accession_no=acc, cik=1, event_type="8K", form="8-K", tickers="AAA", ticker_map_date="2026-12-22", filing_date=MON, accepted_at="2026-12-28T13:00:00.000Z", item_codes="1.01,9.01",
                                   report_date=f[acc][0], primary_doc="a8k.htm", size_bytes=f[acc][1], seen_mode="live", run_id=run, source_url="https://www.sec.gov/Archives/edgar/data/1/000000000126000901/a8k.htm"))
        self.assertLessEqual(seen, listed)
        self.assertEqual((q["item_codes"], q["accepted_at"]), ("", None))

    def test_first_seen_is_after_reading_not_run_start(self):
        w = started()
        w.day(MON)
        real = L.scan_zip

        def slow(*a, **k):
            out = real(*a, **k)
            w.mono += 40                                                         # 읽는 데 40초
            return out
        with mock.patch.object(L, "scan_zip", slow):
            w.run(TUE_RUN)
        run, seen = w.q("SELECT run_id, first_seen_at FROM event_ledger WHERE filing_date=? LIMIT 1", MON)[0]
        self.assertGreaterEqual(L.from_iso(seen) - dt.datetime.strptime(run, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC), dt.timedelta(seconds=40))

    def test_form5_and_amendments_are_fetched_too(self):
        w = started()
        w.day(MON, n4=0)
        want = {w.file(2, f"0000000002-26-{i:06d}", f, MON) for i, f in enumerate(("4", "4/A", "5", "5/A"))}
        for i, f in enumerate(("8-K/A", "424B5", "NT 10-K", "144", "SCHEDULE 13D")):
            w.file(2, f"0000000002-26-{50 + i:06d}", f, MON)
        w.run(TUE_RUN)
        self.assertEqual({a for (a,) in w.q("SELECT accession_no FROM form4_filing")}, want)
        self.assertEqual(len(w.xml_paths()), 4)

    def test_second_company_while_first_is_still_queued(self):
        w = started()
        w.day(MON)
        acc = w.file(1, "0000000001-26-000777", "4", MON, xml=b"<x/>")
        w.run(TUE_RUN)
        w.file(2, acc, "4", MON)
        w.day("2026-12-29")
        res, _, _ = w.run(WED_RUN)
        self.assertEqual((res["info"]["n_mode"], w.q("SELECT COUNT(*) FROM fetch_queue WHERE accession_no=?", acc)), ({"live": 2, "lagged": 1}, [(1,)]))

    def test_odd_secondary_values_do_not_cancel_the_day(self):
        for name, i, v in (("접수 시각이 숫자", 3, 5), ("접수 시각이 배열", 3, ["x"]), ("접수 시각이 1년", 3, "0001-01-01T00:00:00.000Z"), ("항목이 숫자", 4, 2.02), ("파일명에 저장 못 할 글자", 5, "\ud800.xml"), ("파일명이 사전", 5, {"a": 1})):
            with self.subTest(name):
                w = started()
                w.day(MON)
                r = [*w.filers[1][-1]]
                r[0], r[i] = "0000000001-26-000999", v
                w.filers[1].append(tuple(r))
                res, _, flag = w.run(TUE_RUN)
                self.assertEqual((res["info"]["n_mode"], flag), ({"live": 3}, ""))

    def test_impossible_or_non_ascii_dates_are_quarantined(self):
        w = started()
        w.day(MON)
        for i, d in enumerate(("2026-12-32", "２０２６-12-28")):
            w.file(1, f"0000000001-26-00088{i}", "8-K", d, accepted="")
        res, _, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["n_mode"], len(res["info"]["bad_new"]), FLAG in flag), ({"live": 2}, 2, True))

    def test_many_malformed_rows_are_told_once(self):
        w = started()
        for d, run, hit in ((MON, TUE_RUN, True), ("2026-12-29", WED_RUN, False)):
            w.day(d)
            if hit:
                for i in range(130):
                    w.file(1, f"0000000001-26-{i:06d}", "8-K", "2026-02-31", accepted="")
            self.assertEqual(FLAG in w.run(run)[2], hit)

    def test_unread_known_company_warns_and_is_not_vanished(self):
        w = started(companies=tuple((i, f"T{i}") for i in range(1, 21)))
        w.day(MON)
        w.file(19, "0000000019-26-000001", "8-K", MON)
        w.run(TUE_RUN)
        keep = w.filers.pop(19)
        w.day("2026-12-29")
        _, out, flag = w.run(WED_RUN)
        self.assertIn("알던 회사 1곳의 이력을 못 읽음(CIK [19])", out)
        w.filers[19] = keep
        w.day("2026-12-30")
        w.run(THU_RUN)
        self.assertEqual((flag, w.q("SELECT * FROM ledger_change")), ("", []))

    def test_recreated_ledger_is_announced_even_after_a_failed_first_try(self):
        w = started()
        (w.dir / "us_events.db").unlink()
        w.day(MON)
        w.faults["zip"] = [403]
        self.assertIn("새로 만듦", w.run(TUE_RUN)[1])
        w.day("2026-12-29")
        res, out, _ = w.run(WED_RUN)
        self.assertIn("새로 만듦", out)
        self.assertEqual([json.loads(n)["created"] for (n,) in w.q("SELECT note FROM ledger_run")], [True])

    def test_clock_stepping_back_inside_a_run_does_not_poison_the_ledger(self):
        w = started()
        w.day(MON)
        real = L.store_listing
        with mock.patch.object(L, "store_listing", lambda con, scan, meta, mapping, run_id, run_at, clock, sd: real(con, scan, meta, mapping, run_id, run_at, lambda: clock() - dt.timedelta(minutes=5), sd)):
            _, _, flag = w.run(TUE_RUN)
        w.day("2026-12-29")
        res, _, flag2 = w.run(WED_RUN)
        self.assertEqual((flag, flag2, res["info"]["n_mode"]), ("", "", {"live": 2}))

    def test_edgar_holiday_zero_filings(self):
        """12-24 는 증시만 열린 EDGAR 휴무 — 0건이어도 실패가 아니고 확정일은 나아간다. 그 뒤도 이어진다."""
        w = started()
        res, out, flag = w.run("2026-12-25 03:45")
        self.assertEqual((res["info"]["status"], res["info"]["settled"], res["info"]["n_mode"], flag), ("edgar_closed", D("2026-12-24"), {}, ""))
        self.assertIn("EDGAR 휴무", out)
        self.assertNotIn("::warning::", out)
        res, out, flag = w.run("2026-12-26 03:45")
        self.assertEqual((res["info"]["status"], flag), ("edgar_closed", ""))
        w.day(MON)
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["status"], res["info"]["n_mode"], flag), ("ok", {"live": 2}, ""))

    def test_holiday_vs_stale_when_bundle_time_unknown(self):
        w = started()
        w.knows_built = False
        res, _, flag = w.run("2026-12-25 03:45")
        self.assertEqual((res["info"]["status"], res["info"]["settled"], FLAG in flag), ("stale_source", D("2026-12-23"), True))

    def test_stale_bundle_saves_rows_and_alerts(self):
        w = started()
        w.day(MON)
        res, _, flag = w.run(TUE_RUN, "2026-12-28 14:00")
        self.assertEqual((res["info"]["status"], res["info"]["n_mode"], res["info"]["settled"], FLAG in flag), ("stale_source", {"live": 2}, D("2026-12-27"), True))

    def test_new_company_past_filings_are_backfill(self):
        w = started()
        w.day(MON)
        w.add_company(9, "NEW")
        w.file(9, "0000000009-26-000001", "4", "2026-12-22")
        w.file(9, "0000000009-26-000002", "4", MON)
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["n_mode"], flag), ({"live": 3, "backfill": 1}, ""))
        self.assertEqual(sum("000000000926" in p for p in w.xml_paths()), 1)      # 지난 공시의 원문은 받지 않는다
        self.assertNotIn("뒤늦게", out)

    def test_known_company_late_filing_is_lagged_and_fetched(self):
        w = started()
        w.day(MON)
        w.file(1, "0000000001-26-000777", "4", "2026-12-22")
        res, out, _ = w.run(TUE_RUN)
        self.assertEqual(res["info"]["n_mode"], {"live": 2, "lagged": 1})
        self.assertEqual(len(w.xml_paths()), 2)
        self.assertIn("lagged", out)

    def test_older_than_window_only_counted(self):
        w = started()
        w.day(MON)
        w.file(1, "0000000001-26-000111", "4", "2026-12-12")                # 확정일 12-23 − 10일 = 12-13
        w.file(1, "0000000001-26-000112", "4", "2026-12-13")
        w.run(TUE_RUN)
        self.assertEqual(w.q("SELECT filing_date FROM event_ledger WHERE accession_no LIKE '0000000001-26-00011%'"), [("2026-12-13",)])
        self.assertEqual(w.q("SELECT n_old_skipped FROM ledger_run ORDER BY run_id DESC LIMIT 1"), [(1,)])

    def test_read_share_threshold(self):
        for missing, saved in ((2, True), (3, False)):                       # 20곳 중 18곳 = 90% 는 통과, 17곳은 멈춤
            with self.subTest(missing=missing):
                w = started(companies=tuple((i, f"T{i}") for i in range(1, 21)))
                w.day(MON)
                for c in range(20, 20 - missing, -1):
                    del w.filers[c]
                n = w.q("SELECT COUNT(*) FROM event_ledger")[0][0]
                res, out, flag = w.run(TUE_RUN)
                self.assertEqual((w.q("SELECT COUNT(*) FROM event_ledger")[0][0] - n, FLAG in flag, "검사 2" in out), (2, False, False) if saved else (0, True, True))
                self.assertEqual(w.q("SELECT COUNT(*) FROM ledger_run")[0][0], 1 + saved)

    def test_first_run_with_a_mostly_empty_bundle_is_refused(self):
        w = World(companies=tuple((i, f"T{i}") for i in range(1, 21)))
        w.day("2026-12-23")
        for c in range(2, 21):
            del w.filers[c]
        _, out, flag = w.run("2026-12-24 03:45")
        self.assertIn("검사 2", out)
        self.assertEqual((FLAG in flag, w.q("SELECT COUNT(*) FROM ledger_run")), (True, [(0,)]))

    def test_broken_company_file_is_skipped_not_registered(self):
        w = started(companies=tuple((i, f"T{i}") for i in range(1, 21)))
        w.day(MON)
        real = L.fixture_zip

        def broken(path, filers):
            real(path, {c: r for c, r in filers.items() if c not in (19, 21)})
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("CIK0000000019.json", '{"cik": "19", "filings": {"recent": {"accessionNumber": ["x"], "form": [], "filingDate": []}}}')
                z.writestr("CIK0000000021.json", "{깨진")
        w.add_company(21, "T21")
        with mock.patch.object(L, "fixture_zip", broken):
            res, _, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["n_mode"], flag), ({"live": 2}, ""))
        self.assertEqual(w.q("SELECT COUNT(*) FROM ledger_cik WHERE cik=21"), [(0,)])
        w.file(21, "0000000021-26-000001", "4", "2026-12-22")
        self.assertEqual(w.run(WED_RUN)[0]["info"]["n_mode"], {"backfill": 1})     # 못 읽은 날 '읽은 회사'로 적었으면 lagged 가 된다

    def test_clock_going_back_is_refused(self):
        w = started()
        w.day(MON)
        n = w.q("SELECT COUNT(*) FROM event_ledger")
        _, out, flag = w.run("2026-12-23 03:45")
        self.assertIn("검사 1", out)
        self.assertEqual((FLAG in flag, w.q("SELECT COUNT(*) FROM event_ledger"), w.q("SELECT COUNT(*) FROM ledger_run")), (True, n, [(1,)]))

    def test_malformed_rows_are_quarantined_and_alerted(self):
        w = started()
        w.day(MON)
        for i, (acc, day) in enumerate((("0000000001-26-00099", MON), ("0000000001-26-000992", "20261228"), ("0000000001-26-000993", ""), ("0000000001-26-000994", "2099-01-01"))):
            w.file(1, acc, "4", day, accepted=f"{MON}T21:00:00.000Z")
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["n_mode"], FLAG in flag), ({"live": 2}, True))
        self.assertIn("형식이 틀린 목록 행 4개", out)
        w.day("2026-12-29")
        self.assertEqual(w.run(WED_RUN)[2], "")                                # 같은 행을 매일 다시 알리지 않는다
        self.assertEqual(w.q("SELECT max_filing_date FROM ledger_run ORDER BY run_id DESC LIMIT 1"), [("2026-12-29",)])

    def test_next_business_day_filing_date_is_live(self):
        """금요일 저녁 접수분에 붙은 다음 월요일 접수일(실행일보다 미래)은 정상 자료다."""
        w = started()
        w.day(MON)
        w.file(1, "0000000001-26-000800", "8-K", "2026-12-30", accepted="2026-12-29T23:00:00.000Z")
        self.assertEqual(w.run(TUE_RUN)[0]["info"]["n_mode"], {"live": 3})

    def test_acceptance_time_warnings(self):
        w = started()
        w.day(MON, n8=0)
        for i in range(60):                                                  # 동부 20시대로 밀린 접수 시각
            w.file(1, f"0000000001-26-{i:06d}", "8-K", MON, accepted="2026-12-29T01:10:00.000Z")
        res, out, flag = w.run(TUE_RUN)
        self.assertIn("접수 시각 이상 의심", out)
        for n16, hit in ((60, False), (6, False), (5, True)):                    # 16:10 접수가 평소처럼 있으면 조용하다 · 경계 10%
            w3 = started()
            w3.day(MON, n8=0)
            for i in range(60):
                w3.file(1, f"0000000001-26-{i:06d}", "8-K", MON, accepted=f"{MON}T{'21:10' if i < n16 else '14:00'}:00.000Z")
            self.assertEqual("접수 시각 이상 의심" in w3.run(TUE_RUN)[1], hit, n16)
        self.assertEqual(flag, "")
        w2 = started()
        w2.day(MON)
        w2.file(1, "0000000001-26-000801", "8-K", MON, accepted="2026-12-30T00:00:00.000Z")
        w2.file(1, "0000000001-26-000802", "8-K", MON, accepted="이상한 값")
        res, out, flag = w2.run(TUE_RUN)
        self.assertEqual((res["info"]["late"], res["info"]["n_mode"], flag), (1, {"live": 4}, ""))

    def test_sudden_drop_warns(self):
        w = World()
        d, n = D("2026-12-23"), 0
        while n < 24:
            if d.weekday() < 5 and d not in L.federal_holidays(2026):
                w.day(d.isoformat(), n4=9, n8=9)
                n += 1
            d -= dt.timedelta(days=1)
        w.run("2026-12-24 03:45")
        for n4, hit in ((3, False), (2, True)):                               # 9 의 1/3 = 3 은 통과, 2 는 경고
            w.filers[1] = [r for r in w.filers[1] if r[2] != MON]
            w.day(MON, n4=n4, n8=9)
            _, out, flag = w.run("2026-12-29 03:45" if n4 == 3 else "2026-12-29 05:45")
            self.assertEqual(("1/3 미만" in out, flag), (hit, ""))

    def test_ticker_snapshot_uses_latest_mapping_only(self):
        w = started()
        w.fund("INSERT INTO cik_ticker VALUES (?,?,'x',?)", (1, "OLD", "2026-08-19"), (1, "AAA-W", "2026-12-22"))
        w.day(MON)
        w.run(TUE_RUN)
        self.assertEqual(w.q("SELECT DISTINCT tickers, ticker_map_date FROM event_ledger WHERE filing_date=?", MON), [("AAA,AAA-W", "2026-12-22")])

    def test_failure_inside_listing_leaves_nothing(self):
        w = started()
        w.day(MON)
        snap = [w.q(f"SELECT * FROM {t}") for t in (*L.APPEND_ONLY, "fetch_queue")]
        with mock.patch.object(L, "seen_mode", lambda *a: "이상한 값"):
            _, out, flag = w.run(TUE_RUN)
        self.assertIn("CHECK constraint failed", out)
        self.assertEqual((w.rc, FLAG in flag), (0, True))
        self.assertEqual([w.q(f"SELECT * FROM {t}") for t in (*L.APPEND_ONLY, "fetch_queue")], snap)
        res, _, flag = w.run(WED_RUN)                                          # 다음 실행이 더 늦은 시각으로 채운다
        self.assertEqual(w.q("SELECT DISTINCT substr(first_seen_at,1,10), seen_mode FROM event_ledger WHERE filing_date=?", MON), [("2026-12-30", "live")])

    def test_kill_after_listing_commit(self):
        """원문 단계에서 강제 종료돼도 목록 · 확정일 · 대기열이 남고, 다음 실행이 이어 간다."""
        w = started()
        w.day(MON, n4=3)
        code = ("import sys, os, pickle, importlib; sys.path.insert(0, sys.argv[1]); T = importlib.import_module(sys.argv[4]); w = T.World.__new__(T.World); w.__dict__.update(pickle.load(open(sys.argv[2], 'rb')))\n"
                "w.on_xml = lambda p: os._exit(9) if len(w.xml_paths()) == 2 else None\nw.run(sys.argv[3])")
        import pickle
        state = w.dir / "state.pkl"
        state.write_bytes(pickle.dumps(w.__dict__))
        p = subprocess.run([sys.executable, "-c", code, str(HERE), str(state), TUE_RUN, Path(__file__).stem], capture_output=True, timeout=120)
        self.assertEqual(p.returncode, 9, p.stderr.decode("utf-8", "replace"))
        self.assertEqual(w.q("SELECT settled_date FROM ledger_run ORDER BY run_id DESC LIMIT 1"), [(MON,)])
        self.assertEqual(w.q("SELECT COUNT(*) FROM fetch_queue"), [(3,)])
        w.add_company(9, "NEW")
        w.file(9, "0000000009-26-000001", "4", "2026-12-22")
        w.day("2026-12-29")
        res, _, flag = w.run(WED_RUN)
        self.assertEqual((res["info"]["n_mode"], res["forms"]["done"], res["forms"]["left"], flag), ({"live": 2, "backfill": 1}, 4, 0, ""))

    def test_kill_in_first_run_second_is_not_baseline(self):
        w = World()
        w.day("2026-12-23")
        with mock.patch.object(L, "fetch_forms", side_effect=RuntimeError("끊김")):
            _, _, flag = w.run("2026-12-24 03:45")
        self.assertIn(FLAG, flag)
        w.day(MON)
        self.assertEqual(w.run(TUE_RUN)[0]["info"]["n_mode"], {"live": 2})


class Changes(unittest.TestCase):
    def change(self, w):
        return w.q("SELECT accession_no, field, old_value, new_value FROM ledger_change ORDER BY seen_at, field")

    def edit(self, w, acc, i, v):
        w.filers[1] = [tuple(v if j == i and r[0] == acc else x for j, x in enumerate(r)) for r in w.filers[1]]

    def test_changes_logged_once_and_ledger_untouched(self):
        w = started()
        f4, k8 = w.day(MON)
        w.run(TUE_RUN)
        row = w.q("SELECT * FROM event_ledger WHERE accession_no=?", k8)
        self.edit(w, k8, 3, f"{MON}T17:10:00.000Z")
        self.edit(w, k8, 4, "2.02,8.01")
        w.day("2026-12-29")
        _, _, flag = w.run(WED_RUN)
        want = [(k8, "accepted_at", f"{MON}T21:10:00.000Z", f"{MON}T17:10:00.000Z"), (k8, "item_codes", "2.02,9.01", "2.02,8.01")]
        self.assertEqual((self.change(w), flag), (want, ""))
        w.day("2026-12-30")
        w.run(THU_RUN)
        self.assertEqual(self.change(w), want)                                # 같은 변경을 매일 다시 적지 않는다
        self.assertEqual(w.q("SELECT * FROM event_ledger WHERE accession_no=?", k8), row)
        self.edit(w, k8, 3, f"{MON}T21:10:00.000Z")                           # 되돌아가면 그것도 한 번
        w.run("2027-01-01 03:45")
        self.assertEqual(self.change(w)[2:], [(k8, "accepted_at", f"{MON}T17:10:00.000Z", f"{MON}T21:10:00.000Z")])

    def test_vanished_and_back(self):
        w = started()
        f4, k8 = w.day(MON)
        w.run(TUE_RUN)
        w.day("2026-12-29")
        gone = lambda r: r[0] != k8  # noqa: E731
        w.run(WED_RUN, visible=gone)
        w.day("2026-12-30")
        w.run(THU_RUN, visible=gone)
        self.assertEqual(self.change(w), [(k8, "vanished", MON, None)])
        w.run("2027-01-01 03:45")
        self.assertEqual(self.change(w)[1:], [(k8, "reappeared", None, MON)])
        self.assertEqual(w.q("SELECT COUNT(*) FROM event_ledger WHERE accession_no=?", k8), [(1,)])

    def test_filing_date_moved_out_of_window_is_a_change_not_vanished(self):
        w = started()
        f4, k8 = w.day(MON)
        w.run(TUE_RUN)
        self.edit(w, k8, 2, "2026-11-02")
        w.day("2026-12-29")
        w.run(WED_RUN)
        self.assertEqual(self.change(w), [(k8, "filing_date", MON, "2026-11-02")])

    def test_filing_date_moved_into_window_does_not_break_the_run(self):
        """창 밖에 있던 원장 행의 접수일이 창 안으로 옮겨 오면, 새 행으로 잘못 세지 않는다."""
        w = started()
        f4, k8 = w.day(MON)
        w.run(TUE_RUN)
        days = ["2026-12-29", "2026-12-30", "2026-12-31", "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08", "2027-01-11"]
        for d in days:
            w.day(d)
        w.run("2027-01-12 03:45")
        self.edit(w, k8, 2, "2027-01-11")
        res, _, flag = w.run("2027-01-13 03:45", "2027-01-12 03:01")
        self.assertNotEqual(res, None)
        self.assertEqual(res["info"]["n_mode"], {})

    def test_form_relabelled_is_one_change(self):
        w = started()
        f4, k8 = w.day(MON)
        w.run(TUE_RUN)
        self.edit(w, k8, 1, "8-K12B")
        for d, run in (("2026-12-29", WED_RUN), ("2026-12-30", THU_RUN)):
            w.day(d)
            w.run(run)
        self.assertEqual(self.change(w), [(k8, "form", "8-K", "8-K12B")])

    def test_reappeared_only_once(self):
        w = started()
        f4, k8 = w.day(MON)
        w.run(TUE_RUN)
        w.day("2026-12-29")
        w.run(WED_RUN, visible=lambda r: r[0] != k8)
        for d, run in (("2026-12-30", THU_RUN), ("2026-12-31", "2027-01-01 03:45")):
            w.day(d)
            w.run(run)
        self.assertEqual([c[1] for c in self.change(w)], ["vanished", "reappeared"])

    def test_moved_dates_are_followed(self):
        """창 밖이던 행이 창 안 접수일로 옮겨 오면 변경으로 한 번 적고, 그 뒤 사라지는 것도 본다."""
        w = started()
        f4, k8 = w.day(MON)
        w.run(TUE_RUN)
        for d in ("2026-12-29", "2026-12-30", "2026-12-31", "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08", "2027-01-11"):
            w.day(d)
        w.run("2027-01-12 03:45")
        self.edit(w, k8, 2, "2027-01-11")
        for d, run in (("2027-01-12", "2027-01-13 03:45"), ("2027-01-13", "2027-01-14 03:45")):
            w.day(d)
            res, _, flag = w.run(run)
            self.assertEqual((res["info"]["n_mode"], flag), ({"live": 2}, ""))
        self.assertEqual(self.change(w), [(k8, "filing_date", MON, "2027-01-11")])
        w.day("2027-01-14")
        w.run("2027-01-15 03:45", visible=lambda r: r[0] != k8)
        self.assertEqual(self.change(w)[1:], [(k8, "vanished", "2027-01-11", None)])

    def test_older_or_unknown_bundle_does_not_report_vanished(self):
        for built, knows in (("2026-12-28 03:01", True), (None, False)):
            with self.subTest(built=built):
                w = started()
                f4, k8 = w.day(MON)
                w.run(TUE_RUN)
                w.knows_built = knows
                w.run(WED_RUN, built, visible=lambda r: r[2] != MON)
                self.assertEqual(self.change(w), [])


class Forms(unittest.TestCase):
    def one(self, xml=None, **kw):
        w = started(**kw)
        w.day(MON)
        acc = w.file(1, "0000000001-26-000777", "4", MON, xml=xml)
        return w, acc, "/Archives/edgar/data/1/000000000126000777/form4.xml"

    def test_broken_xml_three_strikes(self):
        for name, body in (("잘림", L.fixture_xml()[:200]), ("빈 응답", b""), ("HTML", b"<html><body>Not here</body></html>"), ("DOCTYPE", b"<!DOCTYPE x [<!ENTITY a 'b'>]><ownershipDocument>&a;</ownershipDocument>"),
                           ("발행사 없음", L.fixture_xml().replace(b"issuerCik", b"other")), ("신고인 없음", L.fixture_xml(owners=())), ("CIK 가 글자", L.fixture_xml().replace(b"0000001111", b"abc")),
                           ("CIK 가 너무 큼", L.fixture_xml().replace(b"0000001111", b"9" * 30)), ("모르는 인코딩", b"<?xml version='1.0' encoding='nope'?><ownershipDocument/>"), ("이진 자료", bytes(range(256)))):
            with self.subTest(name):
                w, acc, path = self.one(xml=body)
                res, out, flag = w.run(TUE_RUN)
                self.assertEqual((res["forms"]["done"], res["forms"]["parse_fail"], res["forms"]["left"]), (1, 1, 1))      # 옆 공시는 받는다
                self.assertIn(FLAG, flag)                                      # 2건 중 1건 = 1% 이상
                self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(1, "pending")])
                w.run("2026-12-29 09:00", "2026-12-29 03:01")
                w.run("2026-12-29 10:00", "2026-12-29 03:01")
                self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(3, "failed")])
                w.run("2026-12-29 11:00", "2026-12-29 03:01")
                self.assertEqual(w.xml_paths(), [])                            # failed 는 다시 두드리지 않는다
                self.assertEqual(w.q("SELECT COUNT(*) FROM form4_filing WHERE accession_no=?", acc), [(0,)])

    FULL = b"""<?xml version='1.0'?><ownershipDocument><documentType>4/A</documentType><periodOfReport>2026-12-21</periodOfReport><dateOfOriginalSubmission>2026-12-18</dateOfOriginalSubmission>
<notSubjectToSection16>0</notSubjectToSection16><issuer><issuerCik>0000000001</issuerCik><issuerTradingSymbol>aaa</issuerTradingSymbol></issuer>
<reportingOwner><reportingOwnerId><rptOwnerCik>0000000222</rptOwnerCik></reportingOwnerId><reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>1</isOfficer><isTenPercentOwner>0</isTenPercentOwner><isOther>1</isOther><officerTitle>CFO</officerTitle></reportingOwnerRelationship></reportingOwner>
<aff10b5One>1</aff10b5One><nonDerivativeTable>
<nonDerivativeHolding><securityTitle><value>Held</value></securityTitle><postTransactionAmounts><sharesOwnedFollowingTransaction><value>9</value></sharesOwnedFollowingTransaction></postTransactionAmounts></nonDerivativeHolding>
<nonDerivativeTransaction><securityTitle><value>Class A</value></securityTitle><transactionDate><value>2026-12-20</value></transactionDate><transactionCoding><transactionCode>P</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>1,500</value></transactionShares><transactionPricePerShare><value>7.6389</value></transactionPricePerShare><transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>4000</value></sharesOwnedFollowingTransaction></postTransactionAmounts><ownershipNature><directOrIndirectOwnership><value>I</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction></nonDerivativeTable>
<derivativeTable><derivativeTransaction><transactionCoding><transactionCode>P</transactionCode></transactionCoding></derivativeTransaction></derivativeTable></ownershipDocument>"""

    def test_every_detail_column_and_no_derivative_trades(self):
        """칸이 뒤바뀌면 덧붙이기 전용이라 고칠 수 없다 — 저장된 값을 이름으로 하나씩 본다. 보유 행과 파생 거래는 P · S 에 섞이지 않는다."""
        w, acc, _ = self.one(xml=self.FULL)
        w.run(TUE_RUN)
        c = sqlite3.connect(w.dir / "us_events.db")
        c.row_factory = sqlite3.Row
        got = {t: [dict(r) for r in c.execute(f"SELECT * FROM {t} WHERE accession_no=?", (acc,))] for t in ("form4_filing", "form4_owner", "form4_tx")}
        c.close()
        f = got["form4_filing"][0]
        run, fetched = f.pop("run_id"), f.pop("fetched_at")
        self.assertEqual(f, dict(accession_no=acc, issuer_cik=1, issuer_symbol="AAA", doc_type="4/A", period_of_report="2026-12-21", orig_filed="2026-12-18", not_sec16=0, aff10b5one=1, n_owners=1, codes="P1", parser_ver="1"))
        self.assertEqual(got["form4_owner"], [dict(accession_no=acc, owner_cik=222, is_director=0, is_officer=1, is_tenpct=0, is_other=1, officer_title="CFO")])
        self.assertEqual(got["form4_tx"], [dict(accession_no=acc, seq=1, trans_date="2026-12-20", code="P", acq_disp="A", shares=1500.0, price=7.6389, shares_after=4000.0, direct_indirect="I", security_title="Class A")])

    def test_fetched_at_is_per_filing_and_after_the_listing(self):
        w = started()
        w.day(MON, n4=5)
        w.latency = 3.0
        w.run(TUE_RUN)
        t = [L.from_iso(x) for (x,) in w.q("SELECT fetched_at FROM form4_filing ORDER BY 1")]
        listed = L.from_iso(w.q("SELECT MAX(listed_at) FROM ledger_run")[0][0])
        self.assertEqual(len(set(t)), 5)
        self.assertGreaterEqual(t[0] - listed, dt.timedelta(seconds=3))          # 응답이 온 뒤의 시각
        self.assertGreaterEqual(t[-1] - t[0], dt.timedelta(seconds=12))

    def test_odd_transaction_codes_do_not_stop_the_ledger_forever(self):
        for code in ("X,P", "P1", "S²", "PS"):
            with self.subTest(code):
                w, acc, _ = self.one(xml=L.fixture_xml(issuer=1, tx=((code, 1, "1"),)))
                self.assertEqual(w.run(TUE_RUN)[0]["forms"]["parse_fail"], 1)
                w.day("2026-12-29")
                self.assertEqual(w.run(WED_RUN)[0]["info"]["n_mode"], {"live": 2})

    def test_wrong_address_rule_alerts_and_gives_up_nothing(self):
        """원문 주소 규칙이 틀려 전부 404 · 302 — 매번 실패로 알리고, 시도 횟수를 올려 전부 포기해 버리지 않는다."""
        for code in (404, 302):
            with self.subTest(code):
                w = started()
                w.day(MON, n4=20)
                for i in range(4):
                    w.faults["xml"] = [code] * 20
                    _, _, flag = w.run(TUE_RUN if not i else f"2026-12-29 {8 + i:02d}:00", None if not i else "2026-12-29 03:01")
                    self.assertIn(FLAG, flag)
                self.assertEqual(w.q("SELECT status, attempts, COUNT(*) FROM fetch_queue GROUP BY 1, 2"), [("pending", 0, 20)])
                self.assertEqual(w.run("2026-12-29 13:00", "2026-12-29 03:01")[0]["forms"]["done"], 20)

    def test_one_document_always_blocked_does_not_starve_the_rest(self):
        w, acc, path = self.one()
        w.file(1, "0000000001-26-000888", "4", MON)
        w.faults[path] = [403] * 9
        w.run(TUE_RUN)
        w.day("2026-12-29", n4=3)
        for i, run in enumerate((WED_RUN, THU_RUN, "2027-01-01 03:45")):
            res, out, _ = w.run(run)
            self.assertEqual((w.xml_paths()[-1], res["forms"]["stop"], "막음" in out), (path, None, False))      # 다른 것은 받았으니 '우리가 막힌 것'이 아니다
            w.day(("2026-12-30", "2026-12-31", "2027-01-04")[i])
        self.assertEqual(w.q("SELECT attempts, status FROM fetch_queue"), [(3, "failed")])

    def test_documents_that_always_time_out_do_not_starve_the_rest(self):
        w = started()
        w.day(MON, n4=10)
        w.faults["xml"] = [requests.ReadTimeout("x")] * 20
        real = w.sleep
        w.sleep = lambda s: real(s * 30 if s == 2 else s)                        # 한 건에 60초 넘게 쓴다
        self.assertEqual(w.run(TUE_RUN)[0]["forms"]["done"], 0)
        w.day("2026-12-29", n4=5)
        w.faults["xml"] = [None] * 5 + [requests.ReadTimeout("x")] * 20
        self.assertEqual(w.run(WED_RUN)[0]["forms"]["done"], 5)

    def test_block_phrase_inside_a_real_filing_is_not_a_block(self):
        w, acc, _ = self.one(xml=L.fixture_xml(issuer=1).replace(b"</ownershipDocument>", b"<remarks>Request Rate Threshold Exceeded</remarks></ownershipDocument>"))
        self.assertEqual(w.run(TUE_RUN)[0]["forms"]["done"], 2)

    def test_slow_drip_and_oversized_documents(self):
        w, acc, path = self.one()

        class Drip(Reply):
            def iter_content(self, chunk_size):
                for _ in range(1000):
                    w.mono += 5
                    yield b" "
        w.faults[path] = [Drip(), Drip()]
        t0 = w.mono
        res, _, _ = w.run(TUE_RUN)
        self.assertEqual((res["forms"]["retry"], res["forms"]["done"]), (1, 1))
        self.assertLess(w.mono - t0, 150)
        w.faults[path] = [Reply(200, b" " * (L.XML_MAX_BYTES + 1))]
        self.assertEqual(w.run("2026-12-29 09:00", "2026-12-29 03:01")[0]["forms"]["bad"], 1)

    def test_no_second_try_after_the_budget(self):
        w = started()
        w.day(MON)
        w.latency = 9.0
        w.faults["xml"] = [503]
        w.run(TUE_RUN, budget=10)
        self.assertEqual(len(w.xml_paths()), 1)

    def test_long_download_shrinks_the_document_budget(self):
        w = started()
        w.day(MON, n4=100)
        real = w.get

        def get(url, **kw):
            if url.endswith(L.ZIP_PATH):
                w.mono += 1000                                                   # 받기에만 1000초
            else:
                w.mono += 10
            return real(url, **kw)
        w.get = get
        with mock.patch.object(L, "ZIP_LIMIT_S", 9999):
            res, _, _ = w.run(TUE_RUN)
        self.assertEqual((res["forms"]["stop"], res["forms"]["done"]), ("budget", 8))

    def test_commits_every_hundred(self):
        w = started()
        w.day(MON, n4=150)
        most = []
        w.on_xml = lambda p: most.append(w.q("SELECT COUNT(*) FROM form4_filing")[0][0])
        w.run(TUE_RUN)
        self.assertEqual((max(most), w.q("SELECT COUNT(*) FROM form4_filing")), (100, [(150,)]))

    def test_oldest_filing_first_within_one_run(self):
        w = started()
        w.day("2026-12-29", n4=0)
        new = w.file(1, "0000000001-26-000001", "4", "2026-12-29")
        old = w.file(1, "0009999999-26-000001", "4", MON)
        w.file(1, "0000000001-26-000500", "8-K", MON)
        w.run(WED_RUN)
        self.assertEqual([p.split("/")[-2] for p in w.xml_paths()], [old.replace("-", ""), new.replace("-", "")])

    def test_universe_is_latest_date_of_the_model(self):
        w = World()
        c = sqlite3.connect(w.dir / "us_ohlcv.db")
        c.executemany("INSERT INTO score_daily VALUES (?,?,?)", [("us_mus_v0", "20261201", "OLD"), ("us_rvdtc_a", "20261224", "OTHER")])
        c.commit()
        c.close()
        self.assertEqual(L.load_universe(w.dir / "us_ohlcv.db"), {"AAA"})

    def test_doctype_is_refused_in_any_encoding(self):
        good = L.fixture_xml().decode()
        evil = good.replace("<ownershipDocument>", "<!DOCTYPE x [<!ENTITY a '1'>]><ownershipDocument>")
        for body in (evil.encode(), evil.replace("<?xml version='1.0'?>", "<?xml version='1.0' encoding='UTF-16'?>").encode("utf-16")):
            with self.assertRaisesRegex(ValueError, "DOCTYPE"):
                L.parse_form4(body)

    def test_broken_xml_recovers_next_run(self):
        w, acc, _ = self.one(xml=b"<ownershipDocument>")
        w.run(TUE_RUN)
        w.xml[acc] = L.fixture_xml(issuer=1)
        res, _, _ = w.run("2026-12-29 09:00", "2026-12-29 03:01")
        self.assertEqual((res["forms"]["done"], w.q("SELECT COUNT(*) FROM fetch_queue")), (1, [(0,)]))
        seen, got = w.q("SELECT first_seen_at, fetched_at FROM event_ledger JOIN form4_filing USING (accession_no) WHERE accession_no=?", acc)[0]
        self.assertLess(seen, got)                                             # 거래 내용을 안 시각은 원문을 받은 시각이다

    def test_parse_alert_threshold(self):
        for n_bad, n_ok, hit in ((1, 100, False), (1, 98, True), (5, 600, True), (4, 600, False)):
            with self.subTest(bad=n_bad, ok=n_ok):
                w = started()
                w.day(MON, n4=n_ok)
                for i in range(n_bad):
                    w.file(1, f"0000000001-26-{700 + i:06d}", "4", MON, xml=b"<x/>")
                self.assertEqual(FLAG in w.run(TUE_RUN)[2], hit)

    def test_404_three_strikes(self):
        w, acc, path = self.one()
        del w.xml[acc]
        for i, (t, b) in enumerate(((TUE_RUN, None), ("2026-12-29 09:00", "2026-12-29 03:01"), ("2026-12-29 10:00", "2026-12-29 03:01")), 1):
            res, out, flag = w.run(t, b)
            self.assertEqual((w.q("SELECT attempts, last_error, status FROM fetch_queue"), w.xml_paths().count(path), FLAG in flag, "포기함" in out), ([(i, "HTTP 404", "failed" if i == 3 else "pending")], 1, True, i == 3))

    def test_5xx_and_timeout_retry_once(self):
        for name, faults, done, tries in (("503 뒤 성공", [503], 2, 2), ("시간 초과 뒤 성공", [requests.ReadTimeout("느림")], 2, 2), ("연결 끊김 뒤 503", [requests.ConnectionError("끊김"), 503], 1, 2)):
            with self.subTest(name):
                w, acc, path = self.one()
                w.faults[path] = list(faults)
                res, _, flag = w.run(TUE_RUN)
                self.assertEqual((res["forms"]["done"], w.xml_paths().count(path), w.sleeps.count(L.XML_RETRY_WAIT_S), flag), (done, tries, 1, ""))
                if done == 1:                                                  # 일시 장애는 횟수에 넣지 않는다
                    self.assertEqual(w.q("SELECT attempts, status, last_error FROM fetch_queue"), [(0, "pending", "HTTP 503")])
                    self.assertEqual(w.run("2026-12-29 09:00", "2026-12-29 03:01")[0]["forms"]["done"], 1)

    def test_403_429_and_block_page_stop_immediately(self):
        page = Reply(200, b"<!DOCTYPE html><html><title>SEC.gov | Request Rate Threshold Exceeded</title></html>")
        page2 = Reply(200, b"<html><h1>Your Request Originates from an Undeclared Automated Tool</h1></html>")
        for f in (403, 429, page, page2):
            with self.subTest(f if isinstance(f, int) else "안내 페이지"):
                w = started()
                accs = w.day(MON, n4=10)
                w.faults["xml"] = [None, None, None, f]
                res, out, flag = w.run(TUE_RUN, with_index=True)
                self.assertEqual((len(w.xml_paths()), res["forms"]["done"], res["forms"]["left"], res["forms"]["stop"]), (4, 3, 7, "blocked"))
                self.assertEqual(w.q("SELECT MAX(attempts) FROM fetch_queue"), [(0,)])
                self.assertEqual(w.q("SELECT COUNT(*) FROM event_ledger WHERE filing_date=?", MON), [(11,)])     # 목록은 남는다
                self.assertFalse(any("daily-index/20" in p for _, p in w.requests))      # 막힌 뒤 색인도 두드리지 않는다
                self.assertIn("SEC 가 원문 요청을 막음", out)
                self.assertEqual(w.run("2026-12-29 09:00", "2026-12-29 03:01")[0]["forms"]["done"], 7)

    def test_budget_carries_over(self):
        w = started()
        w.day(MON, n4=30)
        w.latency = 1.0
        res, _, flag = w.run(TUE_RUN, budget=10)
        self.assertEqual((res["forms"]["stop"], res["forms"]["done"], res["forms"]["left"], flag), ("budget", 10, 20, ""))
        res, _, _ = w.run("2026-12-29 09:00", "2026-12-29 03:01")
        self.assertEqual((res["forms"]["done"], res["forms"]["left"]), (20, 0))

    def test_order_universe_first_then_oldest(self):
        w = started(universe=("BBB",))
        w.day(MON, n4=0)
        a_old = w.file(1, "0000000001-26-000001", "4", MON)
        b_old = w.file(2, "0000000002-26-000001", "4", MON)
        with mock.patch.object(L, "fetch_forms", side_effect=RuntimeError("끊김")):
            w.run(TUE_RUN)
        w.day("2026-12-29", n4=0)
        a_new = w.file(1, "0000000001-26-000000", "4", "2026-12-29")
        b_new = w.file(2, "0000000002-26-000000", "4", "2026-12-29")
        w.run(WED_RUN)
        order = [f"{p.split('/')[-2][:10]}-26-{p.split('/')[-2][12:]}" for p in w.xml_paths()]
        self.assertEqual(order, [b_old, b_new, a_old, a_new])

    def test_universe_member_through_either_company(self):
        """대기열에는 회사 하나만 적히지만, 함께 실린 회사 중 하나라도 유니버스면 먼저 받는다. 점(.)과 붙임표(-) 표기도 맞춘다."""
        w = started(companies=((1, "AAA"), (2, "BRK-B")), universe=("BRK.B",))
        w.day(MON, n4=0)
        w.file(1, "0000000001-26-000001", "4", MON)
        both = [w.file(c, "0000000009-26-000009", "4", MON) for c in (1, 2)][0]
        w.run(TUE_RUN)
        self.assertIn(both.replace("-", ""), w.xml_paths()[0])

    def test_missing_universe_db_only_changes_order(self):
        w = started()
        w.day(MON, n4=2)
        (w.dir / "us_ohlcv.db").unlink()
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["forms"]["done"], flag), (2, ""))
        self.assertIn("점수 유니버스를 읽지 못함", out)

    def test_rate_never_above_five_per_second(self):
        for latency in (0.0, 0.05, 0.19, 0.5):
            with self.subTest(latency=latency):
                w = started()
                w.day(MON, n4=40)
                w.latency = latency
                w.faults["xml"] = [None, 503, None, requests.ReadTimeout("x")]        # 재시도도 간격을 지킨다
                w.run(TUE_RUN)
                t = [a for a, _ in w.requests]
                self.assertGreaterEqual(min(b - a for a, b in zip(t, t[1:])), 0.2 - 1e-9)
                self.assertGreater(len(t), 41)

    def test_known_details_never_rewritten(self):
        """이미 해석한 접수번호가 대기열에 다시 들어와도(결함 주입) 상세 표는 그대로다."""
        w, acc, _ = self.one()
        w.run(TUE_RUN)
        snap = [w.q(f"SELECT * FROM {t}") for t in ("form4_filing", "form4_owner", "form4_tx")]
        c = sqlite3.connect(w.dir / "us_events.db")
        c.execute("INSERT INTO fetch_queue (accession_no, kind, cik, primary_doc, queued_at) VALUES (?,'form4_xml',1,'form4.xml','2026-12-29T09:00:00Z')", (acc,))
        c.commit()
        c.close()
        w.xml[acc] = L.fixture_xml(issuer=1, owners=(5, 6), tx=(("S", 1, "1"),) * 3)
        res, _, flag = w.run(WED_RUN)
        self.assertEqual([w.q(f"SELECT * FROM {t}") for t in ("form4_filing", "form4_owner", "form4_tx")], snap)
        self.assertEqual((w.q("SELECT COUNT(*) FROM fetch_queue"), res["forms"]["done"]), ([(0,)], 0))

    def test_detail_rows_are_all_or_nothing(self):
        w, acc, _ = self.one()
        real = L.parse_form4

        def bad(body):
            f, o, t = real(body)
            return f, o, [(None, *t[0][1:])]                                   # 거래 행이 DB 제약에 걸린다
        with mock.patch.object(L, "parse_form4", bad):
            res, _, flag = w.run(TUE_RUN)
        self.assertEqual((res["forms"]["done"], res["forms"]["parse_fail"], FLAG in flag), (0, 2, True))
        self.assertEqual([w.q(f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("form4_filing", "form4_owner", "form4_tx", "fetch_queue")], [0, 0, 0, 2])

    def test_unexpected_error_keeps_finished_items(self):
        w = started()
        w.day(MON, n4=5)
        w.faults["xml"] = [None, None, MemoryError("뜻밖")]
        _, out, flag = w.run(TUE_RUN)
        self.assertEqual((w.rc, FLAG in flag, w.q("SELECT COUNT(*) FROM form4_filing"), w.q("SELECT COUNT(*) FROM fetch_queue")), (0, True, [(2,)], [(3,)]))
        self.assertEqual(w.run("2026-12-29 09:00", "2026-12-29 03:01")[0]["forms"]["done"], 3)

    def test_overdue_queue_warns_after_two_runs(self):
        w, acc, path = self.one()
        hits = []
        for i, d in enumerate((None, "2026-12-29", "2026-12-30")):
            if d:
                w.day(d)
            w.faults[path] = [503, 503]
            hits.append("대기열이 밀림" in w.run((TUE_RUN, WED_RUN, THU_RUN)[i])[1])
        self.assertEqual(hits, [False, False, True])

    def test_bad_document_name_makes_no_request(self):
        for doc in ("", "xslF345X06/", "../../x.xml"):
            with self.subTest(doc):
                w = started()
                w.day(MON, n4=0)
                w.file(1, "0000000001-26-000777", "4", MON, doc=doc)
                w.run(TUE_RUN)
                self.assertEqual(w.q("SELECT attempts FROM fetch_queue"), [(1,)])
                self.assertEqual(w.xml_paths(), [])

    def test_parser_equals_draft_and_details(self):
        P = load("draft_form4_parser")
        for x in (P.sample(), P.sample(plan=""), P.sample(owners=1), L.fixture_xml(), L.fixture_xml(owners=(1, 2, 3), tx=(("S", 5, None), ("A", 1, "0"), ("P", 2, "3")))):
            self.assertEqual(L.parse_form4(x), P.parse(x))
        f, _, t = L.parse_form4(L.fixture_xml().replace(b"2026-12-22", b"2026-12-22-05:00"))
        self.assertEqual((f["period_of_report"], t[0][1]), ("2026-12-22", "2026-12-22"))      # 시간대가 붙은 날짜
        self.assertIsNone(L.parse_form4(L.fixture_xml(tx=(("P", "NaN", "inf"),)))[2][0][4])
        self.assertEqual(L.raw_path("xslF345X06/form4.xml"), "form4.xml")
        self.assertEqual(L.raw_path("form4.xml"), "form4.xml")
        self.assertEqual(L.xml_url_path(320193, "0001140361-26-049485", "xslF345X06/form4.xml"), "/Archives/edgar/data/320193/000114036126049485/form4.xml")


class Download(unittest.TestCase):
    def go(self, *faults, **kw):
        w = started()
        w.day(MON)
        w.faults["zip"] = list(faults)
        for k, v in kw.items():
            setattr(w, k, v)
        res, out, flag = w.run(TUE_RUN)
        self.assertFalse(list(w.dir.glob("*.tmp")))                            # 임시 파일이 남지 않는다
        self.assertEqual(w.rc, 0)
        return w, res, out, flag, sum(p == L.ZIP_PATH for _, p in w.requests)

    def test_transient_then_ok(self):
        w, res, _, flag, n = self.go(503, requests.ConnectTimeout("x"))
        self.assertEqual((n, w.sleeps[:2], res["info"]["n_mode"], flag), (3, [30, 120], {"live": 2}, ""))

    def test_gives_up_after_three(self):
        w, res, out, flag, n = self.go(503, 500, 502)
        self.assertEqual((n, res, FLAG in flag), (3, None, True))
        self.assertEqual(w.q("SELECT COUNT(*) FROM ledger_run"), [(1,)])
        self.assertEqual(w.run(WED_RUN)[0]["info"]["n_mode"], {"live": 2})      # 다음 실행이 채운다

    def test_refusals_not_retried(self):
        for code in (403, 429, 404, 400):
            with self.subTest(code):
                w, res, out, flag, n = self.go(code)
                self.assertEqual((n, res, FLAG in flag), (1, None, True))
                self.assertIn(f"HTTP {code}", out)

    def test_wrong_size_and_corrupt_zip_are_retried(self):
        w, res, _, flag, n = self.go(Reply(200, b"PK", {"Content-Length": "999"}), Reply(200, b"not a zip", {"Content-Length": "9"}))
        self.assertEqual((n, res["info"]["n_mode"], flag), (3, {"live": 2}, ""))

    def test_size_and_encoding_headers(self):
        w = started()
        w.day(MON)
        L.fixture_zip(w.dir / "x.zip", w.filers)
        body = (w.dir / "x.zip").read_bytes()
        for headers, tries in (({"Content-Length": str(len(body) + 5)}, 2), ({"Content-Length": "7", "Content-Encoding": "gzip"}, 1), ({"Content-Length": "9, 9"}, 1), ({}, 1)):
            with self.subTest(headers):
                w, res, _, _, n = self.go(Reply(200, body, headers))
                self.assertEqual((n, res["info"]["n_mode"]), (tries, {"live": 2}))

    def test_timeouts_and_redirect_flags(self):
        w = self.go()[0]
        got = {("zip" if p == L.ZIP_PATH else "xml"): (t, s, rd) for p, t, s, rd in w.calls}
        self.assertEqual(got, {"zip": (120, True, True), "xml": (30, True, False)})

    def test_block_page_instead_of_bundle_is_not_retried(self):
        w, res, out, flag, n = self.go(Reply(200, b"<html>Request Rate Threshold Exceeded</html>"))
        self.assertEqual((n, res, FLAG in flag), (1, None, True))
        self.assertIn("차단 안내 페이지", out)

    def test_slow_bundle_is_cut_and_retried(self):
        class Slow(Reply):
            def iter_content(self, chunk_size):
                while True:
                    self.w.mono += 100
                    yield b"x"
        slow = Slow()
        w = started()
        slow.w = w
        w.day(MON)
        w.faults["zip"] = [slow]
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["info"]["n_mode"], flag), ({"live": 2}, ""))
        self.assertIn("안에 다 받지 못함", out)

    def test_damaged_directory_in_any_place_is_retried(self):
        """목차가 깨지면 파이썬은 자리에 따라 BadZipFile 이 아닌 오류를 낸다 — 어느 쪽이든 다시 받는다."""
        import random
        w = started()
        L.fixture_zip(w.dir / "x.zip", w.filers)
        body, rnd, kinds = (w.dir / "x.zip").read_bytes(), random.Random(1), set()
        at = body.index(b"PK\x01\x02")
        for _ in range(400):
            b = bytearray(body)
            b[rnd.randrange(at, len(b))] = rnd.randrange(256)
            try:
                zipfile.ZipFile(io.BytesIO(bytes(b)))
            except Exception as e:
                if type(e).__name__ not in kinds:
                    kinds.add(type(e).__name__)
                    _, res, _, _, n = self.go(Reply(200, bytes(b)))
                    self.assertEqual((n, res["info"]["n_mode"]), (2, {"live": 2}), type(e).__name__)
        self.assertGreater(len(kinds), 1)

    def test_filer_file_guards(self):
        doc = {"cik": "1", "filings": {"recent": {"accessionNumber": ["a", "b"], "form": ["4", "8-K"], "filingDate": [MON, MON], "items": ["2.02"]}}}
        self.assertEqual(L.filer_columns(1, json.dumps(doc))["items"], [None, None])       # 짧은 배열을 옆 공시에 붙이지 않는다
        with self.assertRaises(ValueError):
            L.filer_columns(2, json.dumps(doc))

    def test_damaged_member_stops_at_read_share(self):
        """목차는 멀쩡한데 속이 깨진 묶음 — 읽힌 회사 비율(검사 2)에 걸려 아무것도 저장하지 않는다."""
        w = started()
        w.day(MON)
        L.fixture_zip(w.dir / "x.zip", w.filers)
        b = bytearray((w.dir / "x.zip").read_bytes())
        with zipfile.ZipFile(io.BytesIO(bytes(b))) as z:
            for i in z.infolist():
                at = i.header_offset + 30 + len(i.filename) + 5
                b[at:at + 20] = b"\x00" * 20
        w.zip_bytes = bytes(b)
        _, out, flag = w.run(TUE_RUN)
        self.assertIn("검사 2", out)
        self.assertEqual((FLAG in flag, w.q("SELECT COUNT(*) FROM ledger_run")), (True, [(1,)]))

    def test_future_or_unreadable_modified_time_is_unknown(self):
        body = started()
        body.day(MON)
        for value in ("Fri, 01 Jan 2038 00:00:00 GMT", "어제쯤"):
            with self.subTest(value):
                w = started()
                w.day(MON)
                real = w.get

                def get(url, **kw):
                    r = real(url, **kw)
                    if url.endswith(L.ZIP_PATH):
                        r.headers["Last-Modified"] = value
                    return r
                w.get = get
                res, out, _ = w.run(TUE_RUN)
                self.assertEqual((res["info"]["status"], res["info"]["settled"], w.q("SELECT zip_built_at FROM ledger_run ORDER BY run_id DESC LIMIT 1")), ("ok", D("2026-12-27"), [(None,)]))

    def test_time_limits_against_a_real_slow_server(self):
        """진짜 requests · 진짜 소켓: 조금씩 흘려 보내는 응답이 전체 시간 한도에서 끊긴다. gzip · 도중 끊김도 함께."""
        import gzip
        good, stop = L.fixture_xml(), threading.Event()

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                gz = self.path.startswith("/gzip")
                body = gzip.compress(good) if gz else good
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                if gz:
                    self.send_header("Content-Encoding", "gzip")
                self.end_headers()
                if self.path.startswith("/slow") or self.path == L.ZIP_PATH:
                    with contextlib.suppress(OSError):
                        for b in body[:200]:
                            self.wfile.write(bytes([b]))
                            self.wfile.flush()
                            if stop.wait(0.05):
                                return
                    return
                self.wfile.write(body[:50] if self.path.startswith("/cut") else body)
                self.close_connection = self.path.startswith("/cut")

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            sec = RealSec("t", base=f"http://127.0.0.1:{srv.server_port}", sleep=lambda s: None)
            with mock.patch.object(L, "XML_LIMIT_S", 0.4), mock.patch.object(L, "ZIP_LIMIT_S", 0.4), mock.patch.object(L, "ZIP_WAITS_S", (0,)), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual([L.get_xml(sec, p, float("inf")) for p in ("/plain", "/gzip", "/plain")], [("ok", good)] * 3)
                t0 = sec.mono()
                self.assertEqual(L.get_xml(sec, "/slow", float("inf")), ("retry", "0.4초 안에 다 받지 못함"))
                self.assertEqual(L.get_xml(sec, "/cut", float("inf"))[0], "retry")
                with tempfile.TemporaryDirectory(dir=TMP) as td, self.assertRaisesRegex(L.LedgerError, "안에 다 받지 못함"):
                    L.download_zip(sec, Path(td) / "z", L.utcnow)
                self.assertLess(sec.mono() - t0, 6)                              # 끊지 않으면 한 번에 10초
        finally:
            stop.set()
            srv.shutdown()
            srv.server_close()

    def test_over_real_http(self):
        """진짜 requests 로 127.0.0.1 에서: 도중에 끊긴 받기 → 다시 받아 성공, 원문 503 → 성공, 이름표 전달."""
        w = started()
        w.day(MON, n4=2)
        L.fixture_zip(w.dir / "x.zip", w.filers)
        payload, seen, fails = (w.dir / "x.zip").read_bytes(), [], {"zip": 1, "xml": 1}

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers["User-Agent"], self.headers["Accept-Encoding"]))
                kind = "zip" if self.path == L.ZIP_PATH else "xml"
                acc = self.path.split("/")[-2]
                body = payload if kind == "zip" else w.xml.get(f"{acc[:10]}-{acc[10:12]}-{acc[12:]}", b"")
                fail, fails[kind] = fails[kind], 0
                self.send_response(503 if fail and kind == "xml" else 200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Last-Modified", "Tue, 29 Dec 2026 08:01:00 GMT")
                self.end_headers()
                self.wfile.write(body[:len(body) // 2] if fail and kind == "zip" else body)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            tick, out = itertools.count(), io.StringIO()
            sec = RealSec("test-agent", base=f"http://127.0.0.1:{srv.server_port}", sleep=lambda s: None)
            with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {"GITHUB_ENV": ""}):
                res = L.collect(w.dir, sec, clock=lambda: et(TUE_RUN) + dt.timedelta(seconds=next(tick)), tmp_dir=w.dir)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual((res["info"]["n_mode"], res["forms"]["done"], len(seen)), ({"live": 3}, 2, 2 + 3))
        self.assertEqual({s[1:] for s in seen}, {("test-agent", "gzip, deflate")})
        self.assertIn("다시(2회째", out.getvalue())


class Integrity(unittest.TestCase):
    def two_days(self):
        w = started()
        w.day(MON, n4=3)
        w.run(TUE_RUN)
        w.day("2026-12-29")
        return w

    def test_tampering_behind_the_locks_is_caught(self):
        """잠금을 떼고 고친 뒤 다시 달아 표 정의는 멀쩡해 보이는 경우 — 내용 검사가 잡고, 그 실행은 아무것도 쓰지 않는다."""
        for name, table, sql in (
            ("원장 행 삭제", "event_ledger", "DELETE FROM event_ledger WHERE rowid IS NULL OR accession_no=(SELECT MIN(accession_no) FROM event_ledger)"),
            ("한 실행분 전체 삭제", "event_ledger", "DELETE FROM event_ledger WHERE seen_mode='live'"),
            ("처음 본 시각 앞당김", "event_ledger", "UPDATE event_ledger SET first_seen_at='2026-12-01T00:00:00Z' WHERE accession_no=(SELECT MAX(accession_no) FROM event_ledger)"),
            ("처음 본 시각 전부 늦춤", "event_ledger", "UPDATE event_ledger SET first_seen_at='2026-12-29T23:00:00Z' WHERE seen_mode='live'"),
            ("실행 기록 삭제", "ledger_run", "DELETE FROM ledger_run WHERE run_id=(SELECT MAX(run_id) FROM ledger_run)"),
            ("거래 행 삭제", "form4_tx", "DELETE FROM form4_tx WHERE accession_no=(SELECT MAX(accession_no) FROM form4_tx)"),
            ("신고인 행 삭제", "form4_owner", "DELETE FROM form4_owner WHERE accession_no=(SELECT MAX(accession_no) FROM form4_owner)"),
            ("공시 상세만 삭제", "form4_filing", "DELETE FROM form4_filing WHERE accession_no=(SELECT MAX(accession_no) FROM form4_filing)"),
        ):
            with self.subTest(name):
                w = self.two_days()
                sql = sql.replace("rowid IS NULL OR ", "")
                c = sqlite3.connect(w.dir / "us_events.db")
                locks = c.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)).fetchall()
                for n, _ in locks:
                    c.execute(f"DROP TRIGGER {n}")
                self.assertGreater(c.execute(sql).rowcount, 0)
                for _, s in locks:
                    c.execute(s)
                c.commit()
                c.close()
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertFalse(L.verify(w.dir))
                n = w.q("SELECT COUNT(*) FROM event_ledger")
                _, out, flag = w.run(WED_RUN)
                self.assertIn("무결성 검사 실패", out)
                self.assertEqual((FLAG in flag, w.q("SELECT COUNT(*) FROM event_ledger"), w.requests), (True, n, []))

    def test_clean_ledger_verifies(self):
        w = self.two_days()
        w.run(WED_RUN)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(L.verify(w.dir))

    def test_corrupt_file_is_not_overwritten(self):
        w = self.two_days()
        p = w.dir / "us_events.db"
        p.write_bytes(b"garbage" * 1000)
        _, out, flag = w.run(WED_RUN)
        self.assertEqual((FLAG in flag, p.read_bytes()), (True, b"garbage" * 1000))

    def test_ignored_insert_is_noticed(self):
        """잠금이 조용히 무시한 행이 있으면(코드의 '새 행' 계산이 틀렸으면) 전체를 되돌린다."""
        w = started()
        w.day(MON)
        real = L.counts
        calls = itertools.count()
        with mock.patch.object(L, "counts", lambda con: {**real(con), "event_ledger": real(con)["event_ledger"] + next(calls)}):
            _, out, flag = w.run(TUE_RUN)
        self.assertIn("넣은 행수가 안 맞음", out)
        self.assertEqual((FLAG in flag, w.q("SELECT COUNT(*) FROM ledger_run")), (True, [(1,)]))

    def test_existing_dbs_byte_identical_and_read_only(self):
        w = self.two_days()
        before = w.hashes()
        w.run(WED_RUN, with_index=False)
        self.assertEqual(w.hashes(), before)
        self.assertEqual(sorted(p.name for p in w.dir.glob("*.db*")), ["us_events.db", "us_fundamentals.db", "us_ohlcv.db"])
        con = L.open_ro(w.dir / "us_fundamentals.db")
        with self.assertRaises(sqlite3.OperationalError):
            con.execute("DELETE FROM cik_ticker")
        con.close()

    def test_no_fundamentals_db_creates_nothing(self):
        w = World()
        (w.dir / "us_fundamentals.db").unlink()
        w.day("2026-12-23")
        _, _, flag = w.run("2026-12-24 03:45")
        self.assertEqual((FLAG in flag, w.requests, (w.dir / "us_events.db").exists()), (True, [], False))

    def test_empty_mapping_creates_nothing(self):
        w = World(companies=())
        _, out, flag = w.run("2026-12-24 03:45")
        self.assertEqual((FLAG in flag, w.requests, (w.dir / "us_events.db").exists()), (True, [], False))

    def test_user_agent_required(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as td:
            env = Path(td) / "e"
            with mock.patch.dict(os.environ, {"SEC_USER_AGENT": " ", "GITHUB_ENV": str(env)}), mock.patch.object(L, "collect") as c, contextlib.redirect_stdout(out):
                self.assertEqual(L.main([]), 0)
                c.assert_not_called()
            self.assertIn(FLAG, env.read_text())

    def test_multiline_user_agent_is_refused_without_echo(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"SEC_USER_AGENT": "secret-name\nsecond-line", "GITHUB_ENV": ""}), mock.patch.object(L, "collect") as c, contextlib.redirect_stdout(out):
            self.assertEqual(L.main([]), 0)
        c.assert_not_called()
        self.assertNotIn("secret-name", out.getvalue())

    def test_command_line_switches(self):
        with mock.patch.dict(os.environ, {"SEC_USER_AGENT": "x"}), mock.patch.object(L, "collect") as c, mock.patch.object(L, "verify", side_effect=[True, False]):
            for argv, want in ((["--check-index"], True), ([], False)):
                self.assertEqual(L.main(argv), 0)
                self.assertEqual(c.call_args.kwargs["with_index"], want)
            self.assertEqual((L.main(["--verify"]), L.main(["--verify"])), (0, 1))

    def test_later_stages_run_after_a_stage_fails(self):
        w = started()
        w.day(MON)
        w.fund("INSERT INTO xbrl_meta VALUES ('earnings_last_success','2026-12-29')")
        with mock.patch.object(L, "fetch_forms", side_effect=RuntimeError("끊김")):
            res, out, flag = w.run(TUE_RUN)
        self.assertEqual((res["forms"], res["weekly"] is not None, FLAG in flag), (None, True, True))
        self.assertIn("공시원장 8행", out)

    def test_error_lines_stay_on_one_line(self):
        """SEC 가 준 글자가 로그 명령(::…)으로 새 줄에 찍히지 않는다."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {"GITHUB_ENV": ""}):
            L.soft_fail("a\n::set-output name=x::y")
            L.warn("b\r\n::error::z")
        self.assertEqual(len(out.getvalue().splitlines()), 2)


class CrossChecks(unittest.TestCase):
    def weekly(self, w, last="2026-12-29"):
        rows = {(c, r[0], r[1], r[2], r[3], r[4]) for c, rs in w.filers.items() for r in rs if r[1].startswith("8-K")}
        w.fund("INSERT INTO earnings_events VALUES (?,?,?,?,?,?,'',0)", *rows)
        w.fund("INSERT INTO xbrl_meta VALUES ('earnings_last_success',?)", (last,))

    def test_weekly_8k_matches(self):
        w = started()
        w.day(MON)
        self.weekly(w)
        w.file(1, "0000000001-26-000888", "8-K", MON)                          # 주간 자료에는 없다
        w.fund("INSERT INTO earnings_events VALUES (3,'0000000003-26-000001','8-K','2026-12-28','','','',0)")      # 원장에는 없다
        res, out, flag = w.run(TUE_RUN)
        self.assertEqual({k: res["weekly"][k] for k in ("same", "only_ledger", "only_weekly", "hi")}, {"same": 4, "only_ledger": 1, "only_weekly": 1, "hi": MON})
        self.assertEqual(flag, "")
        self.assertEqual(w.q("SELECT done, left_cnt, failed FROM ledger_run_step WHERE step='check_weekly'"), [(4, 1, 1)])

    def test_weekly_compares_only_days_both_have(self):
        w = started()
        self.weekly(w, "2026-12-22")                                            # 주간 자료는 12-21 접수분까지만 온전하다
        w.day(MON)
        res, _, _ = w.run(TUE_RUN)
        self.assertEqual((res["weekly"]["hi"], res["weekly"]["only_ledger"], res["weekly"]["only_weekly"]), ("2026-12-21", 0, 0))

    def test_weekly_on_a_stale_bundle_and_amendments(self):
        """옛 묶음인 날은 우리가 다 읽지 못한 접수일을 견주지 않는다. 8-K/A 도 같은 묶음으로 센다."""
        w = started()
        w.file(1, "0000000001-26-000301", "8-K/A", "2026-12-23")
        w.day(MON)
        self.weekly(w)
        w.fund("INSERT INTO earnings_events VALUES (3,'0000000003-26-000001','8-K','2026-12-28','','','',0)")
        res, _, _ = w.run(TUE_RUN, "2026-12-28 14:00")
        self.assertEqual({k: res["weekly"][k] for k in ("same", "only_ledger", "only_weekly", "hi")}, {"same": 4, "only_ledger": 0, "only_weekly": 0, "hi": "2026-12-27"})

    def test_unparseable_index_is_not_recorded_as_zero(self):
        for body in ("", "<html>maintenance</html>", "4  A  1  20261228  edgar/data/1/x.txt"):
            w = started()
            w.day(MON)
            w.index = body
            _, out, _ = w.run(TUE_RUN, with_index=True)
            self.assertIn("읽은 줄이 없음", out)
            self.assertEqual(w.q("SELECT COUNT(*) FROM ledger_run_step WHERE step='check_index'"), [(0,)])

    def test_block_page_instead_of_index(self):
        w = started()
        w.day(MON)
        w.index = "<html>Request Rate Threshold Exceeded</html>"
        _, out, flag = w.run(TUE_RUN, with_index=True)
        self.assertEqual((flag, w.q("SELECT COUNT(*) FROM ledger_run_step WHERE step='check_index'")), ("", [(0,)]))
        self.assertIn("일별 색인을 받지 못함", out)

    def test_daily_index(self):
        w = started()
        w.day(MON, n4=2)
        w.index = ("Description: Master Index\n\nCIK|Company Name|Form Type|Date Filed|File Name\n----\n"
                   "1|A|4|20261228|edgar/data/1/2026122801-26-000001.txt\n222|신고인|4|20261228|edgar/data/222/2026122801-26-000001.txt\n1|A|4|20261228|edgar/data/1/2026122801-26-000099.txt\n"
                   "1|A|8-K|20261228|edgar/data/1/2026122801-26-000501.txt\n1|A|424B2|20261228|edgar/data/1/0000000001-26-000003.txt\n")
        _, _, flag = w.run(TUE_RUN, with_index=True)
        note = json.loads(w.q("SELECT note FROM ledger_run_step WHERE step='check_index'")[0][0])
        self.assertEqual((note["F4"], note["8K"], note["day"], flag), ({"ledger": 2, "index": 2, "both": 1}, {"ledger": 1, "index": 1, "both": 1}, MON, ""))
        self.assertIn("/Archives/edgar/daily-index/2026/QTR4/master.20261228.idx", [p for _, p in w.requests])

    def test_daily_index_missing_is_only_a_warning(self):
        w = started()
        w.day(MON)
        w.faults["index"] = [404]
        res, out, flag = w.run(TUE_RUN, with_index=True)
        self.assertEqual((flag, res["forms"]["done"]), ("", 1))
        self.assertIn("일별 색인을 받지 못함", out)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    me, load_all = sys.modules["__main__"], unittest.defaultTestLoader
    suite = load_all.loadTestsFromNames(sys.argv[1:], me) if len(sys.argv) > 1 else load_all.loadTestsFromModule(me)
    r = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
    print(f"시험 {r.testsRun}개 · 실패 {len(r.failures)} · 오류 {len(r.errors)} · 건너뜀 {len(r.skipped)}")
    sys.exit(0 if r.wasSuccessful() else 1)
