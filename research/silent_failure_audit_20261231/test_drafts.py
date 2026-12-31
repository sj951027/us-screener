# -*- coding: utf-8 -*-
"""diff 5개의 재현 시험 — 같은 상황을 '지금 코드'와 '고친 사본'에 똑같이 넣어 견준다. 네트워크 0 · 전송 0 · 운영 파일 무변경.
`python research/silent_failure_audit_20261231/test_drafts.py`"""
import contextlib
import datetime as dt
import http.server
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pandas as pd  # noqa: E402

import patched  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
NEW = patched.build()
SIDES = {"전": patched.ROOT, "후": NEW}
MOD = {(s, m): patched.load(d, m, "old" if s == "전" else "new") for s, d in SIDES.items()
       for m in ("us_analyst_collector", "us_rotate_collector", "us_notify_test", "us_cron_watch", "us_options_collector", "us_ohlcv_collector")}
BASH = shutil.which("bash")


@contextlib.contextmanager
def runner(**env):
    """러너 흉내: 임시 GITHUB_ENV. → (임시 폴더, 화면 출력, GITHUB_ENV 읽는 함수)"""
    d = Path(tempfile.mkdtemp(prefix="silent_t_"))
    ge = d / "github_env"
    ge.write_text("", encoding="utf-8")
    out = io.StringIO()
    try:
        with patch.dict(os.environ, {"GITHUB_ENV": str(ge), **env}), contextlib.redirect_stdout(out):
            yield d, out, lambda: ge.read_text(encoding="utf-8")
    finally:
        shutil.rmtree(d, ignore_errors=True)


class T03AnalystFreshness(unittest.TestCase):
    SYMS = [f"S{i:03d}" for i in range(400)]

    def days(self, side, *moved):
        """첫 세션 뒤로 세션마다 moved[k] 종목만 현재 추정이 바뀐 응답을 준다 → (마지막 세션의 출력, GITHUB_ENV, 저장된 표)."""
        m, val = MOD[side, "us_analyst_collector"], {s: 1.0 for s in self.SYMS}
        per = ["0q", "+1q", "0y", "+1y"]

        trend = {}                                                        # 같은 값의 표는 한 번만 만든다(시험을 빠르게)
        rev, est = pd.DataFrame({"upLast7days": 1, "upLast30days": 2, "downLast7Days": 0, "downLast30days": 1}, index=per), pd.DataFrame({"numberOfAnalysts": 9}, index=per)

        def fetch(s):
            v = val[s]
            if v not in trend:
                trend[v] = pd.DataFrame({"current": v, "7daysAgo": 1.0, "30daysAgo": 1.0, "60daysAgo": 1.0, "90daysAgo": 1.0}, index=per)
            return trend[v], rev, est
        import time
        with runner() as (_, out, env), patch.object(m, "PAUSE_SEC", 0):
            con = sqlite3.connect(":memory:")
            m.apply_ddl(con)
            for k, n in enumerate((0, *moved)):
                for s in self.SYMS[:n]:
                    val[s] += 0.01
                out.truncate(0), out.seek(0)
                m.snapshot_step(con, self.SYMS, fetch, f"202612{21 + k}", time.time(), None, "t")
            return out.getvalue(), env(), con.execute("SELECT * FROM eps_snapshot ORDER BY 1,2,3").fetchall()

    def test_two_still_days_are_reported(self):
        old, new = self.days("전", 12, 10), self.days("후", 12, 10)      # 3.0% · 2.5% = 12-24 · 12-28 세션의 모양
        self.assertIn("성공 400", old[0])
        self.assertEqual(old[1], "")                                      # 지금: 정상과 구별되지 않는다
        self.assertIn("::error::❌ 애널리스트 스냅샷 20261223 — 현재 추정이 이틀째 거의 그대로(2.5%", new[0])
        self.assertEqual(new[1], "SOFT_FAIL_ANALYST=1\n")
        self.assertEqual(old[2], new[2])                                  # 저장 값은 같다

    def test_one_still_day_or_normal_day_only_adds_a_line(self):
        for moved in ((160, 10), (10, 160), (160, 160)):
            with self.subTest(moved):
                old, new = self.days("전", *moved), self.days("후", *moved)
                self.assertEqual(new[1], "")
                self.assertEqual(old[0], "".join(x for x in new[0].splitlines(True) if "[추정치 변화]" not in x))
                self.assertEqual(old[2], new[2])

    def test_first_session_and_small_overlap_do_not_judge(self):
        with patch.object(self, "SYMS", self.SYMS[:200]):                 # 800행 < 1,000행
            self.assertEqual(self.days("후", 0, 0)[1], "")
        self.assertNotIn("[추정치 변화]", self.days("후")[0])


class T01Sector(unittest.TestCase):
    def rotate(self, side, info):
        """업종이 없는 40종목을 순환한다. info(s) = t.info 의 응답(예외 가능)."""
        m = MOD[side, "us_rotate_collector"]

        class Ticker:
            def __init__(self, s):
                self.s = s
                self.fast_info = types.SimpleNamespace(market_cap=1e9, shares=1e7)

            @property
            def info(self):
                return info(self.s)
        with runner(US_SESSION_DATE="20261229") as (d, out, env):
            for name, sql in (("us_seed.db", "CREATE TABLE listing_daily (date, symbol, name, exchange, etf, financial_status)"),
                              ("us_ohlcv.db", "CREATE TABLE daily_ohlcv (symbol, date, close)")):
                c = sqlite3.connect(d / name)
                c.execute(sql)
                if "seed" in name:
                    c.executemany("INSERT INTO listing_daily VALUES ('20261229',?,?,'Q','N','N')", [(f"S{i:02d}", "X Inc. - Common Stock") for i in range(40)])
                else:
                    c.executemany("INSERT INTO daily_ohlcv VALUES (?,'20261229',10)", [(f"S{i:02d}",) for i in range(40)])
                c.commit()
                c.close()
            today = dt.date(2026, 12, 30)

            class D(dt.date):
                @classmethod
                def today(cls):
                    return today
            with patch.multiple(m, SEED_DB=d / "us_seed.db", DB=d / "us_ohlcv.db", DATA_DIR=d), patch.object(m.dt, "date", D), \
                    patch.dict(sys.modules, yfinance=types.SimpleNamespace(Ticker=Ticker)), patch.object(sys, "argv", ["x"]), patch.object(m.time, "sleep", lambda s: None):
                m.main()
            c = sqlite3.connect(d / "us_ohlcv.db")
            rows = [c.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ("valuation_rotate", "sector_cache", "rotate_state")]
            c.close()
            return out.getvalue(), rows

    def test_all_refused(self):
        def refused(s):
            raise TypeError("argument of type 'NoneType' is not iterable")      # yfinance 가 401 두 번 뒤에 내는 모양
        old, new = self.rotate("전", refused), self.rotate("후", refused)
        self.assertIn("완료: 성공 40 · 실패 0", old[0])
        self.assertNotIn("::", old[0])                          # 지금: 거부됐다는 말이 어디에도 없다
        self.assertIn("::warning::업종 조회 40종목 전부 거부", new[0])
        self.assertEqual(old[1], new[1])

    def test_answered_without_sector_is_not_refused(self):
        new = self.rotate("후", lambda s: {"quoteType": "EQUITY"})   # 우선주·펀드처럼 원래 업종이 없는 종목
        self.assertNotIn("::warning::", new[0])
        self.assertIn("업종 조회 40종목 중 응답 40", new[0])

    def test_answered_with_sector_same_rows(self):
        def good(s):
            return {"quoteType": "EQUITY", "sector": "Energy", "industry": "Oil & Gas Midstream"}
        old, new = self.rotate("전", good), self.rotate("후", good)
        self.assertEqual(old[1], new[1])
        self.assertEqual(len(new[1][1]), 40)

    def test_notify_names_top_ranked_gaps(self):
        m = MOD["후", "us_notify_test"]
        self.assertFalse(hasattr(MOD["전", "us_notify_test"], "industry_gaps"))
        with runner() as (d, _, _env):
            c = sqlite3.connect(d / "x.db")
            c.execute("CREATE TABLE score_daily (model, date, symbol, rank, industry)")
            c.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261229',?,?,?)", [("OKTA", 1, "Software"), ("BTSG", 109, None), ("INSW", 158, ""), ("MSGK", 289, None)])
            with patch.object(m, "OHLCV_DB", d / "x.db"):
                self.assertEqual(m.industry_gaps("20261229"), [])          # sector_cache 표가 아직 없는 DB
                c.execute("CREATE TABLE sector_cache (symbol, sector, industry, updated)")
                c.execute("INSERT INTO sector_cache VALUES ('OKTA','T','S','20261117')")
                c.commit()
                got = m.industry_gaps("20261229")
                self.assertEqual(m.industry_gaps("20261228"), [])
            c.close()
        self.assertEqual(len(got), 1)
        self.assertIn("업종 없음 2종목(순위 200 안): BTSG(109위), INSW(158위)", got[0])
        self.assertIn("마지막 갱신 20261117", got[0])


class T04CronWatch(unittest.TestCase):
    def watch(self, side, now, *runs):
        """runs = (만든 시각, status, conclusion) → (종료 코드, 출력, 보낸 문구)."""
        m = MOD[side, "us_cron_watch"]
        t = dt.datetime.fromisoformat(now).replace(tzinfo=dt.timezone.utc)

        class D(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return t
        body = json.dumps({"workflow_runs": [dict(created_at=c, run_started_at=c, status=s, conclusion=k) for c, s, k in runs]}).encode()
        sent = []
        fake = types.SimpleNamespace(datetime=D, timedelta=dt.timedelta, timezone=dt.timezone)
        with runner(GITHUB_REPOSITORY="o/r") as (_, out, _e), patch.object(m, "dt", fake), patch.object(m, "send", sent.append), \
                patch.object(m.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body)), patch.object(sys, "argv", ["x"]):
            return m.main(), out.getvalue(), sent

    T0, NOW = "2026-12-30T08:17:08Z", "2026-12-30T10:52:00"

    def test_runs_that_never_reached_the_alert_step(self):
        for status, concl, now, why in (("completed", "startup_failure", self.NOW, "startup_failure"), ("completed", "cancelled", self.NOW, "cancelled"),
                                        ("completed", "failure", self.NOW, "failure"), ("queued", None, "2026-12-30T16:59:00", "queued 8시간째")):
            with self.subTest(why):
                old = self.watch("전", now, (self.T0, status, concl))
                new = self.watch("후", now, (self.T0, status, concl))
                self.assertEqual((old[0], old[2]), (0, []))
                self.assertIn("✅ 외부 크론 정상", old[1])       # 지금: 한 스텝도 못 돈 실행도 정상
                self.assertEqual(new[0], 1)
                self.assertIn(why, new[2][0])

    def test_unchanged_cases(self):
        ok = (self.T0, "completed", "success")
        for name, runs in (("성공", [ok]), ("도는 중", [(self.T0, "in_progress", None)]), ("실패 뒤 수동 성공", [(self.T0, "completed", "failure"), ("2026-12-30T09:30:00Z", "completed", "success")]),
                           ("무응답", [("2026-12-29T08:17:07Z", "completed", "success")])):
            with self.subTest(name):
                self.assertEqual(self.watch("전", self.NOW, *runs), self.watch("후", self.NOW, *runs))


@unittest.skipUnless(BASH and shutil.which("curl"), "bash · curl 필요")
class T04AlertDelivery(unittest.TestCase):
    def alert(self, side, name, status):
        """워크플로에서 떼어 온 알림 명령을 가짜 서버(127.0.0.1)에 보낸다 → 스텝 종료 코드."""
        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                body = b'{"ok":true}' if status == 200 else b'{"ok":false}'
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        y = (SIDES[side] / ".github" / "workflows" / name).read_text(encoding="utf-8")
        cmd = re.sub(r"\$\{\{.*?\}\}", "x", y[re.search(r"curl [^\n]*-X POST", y).start():]).replace("https://api.telegram.org", f"http://127.0.0.1:{srv.server_port}")
        try:
            r = subprocess.run([BASH, "-e"], input=("TELEGRAM_BOT_TOKEN=t TELEGRAM_CHAT_ID=1\n" + cmd).encode(), capture_output=True, timeout=40)
        finally:
            srv.shutdown()
            srv.server_close()
        return r.returncode

    def test_refused_alert_turns_the_step_red(self):
        for name in ("collect-data.yml", "collect-options-evening.yml"):
            with self.subTest(name):
                self.assertEqual([self.alert(s, name, c) for s in ("전", "후") for c in (200, 401)], [0, 0, 0, 1])

    def test_page_pull(self):
        """페이지 커밋 줄을 그대로 떼어 와 임시 저장소에서 돌린다: 진짜 충돌은 종전대로 0, 원격에 못 닿으면 1."""
        def run(side, broken):
            y = (SIDES[side] / ".github" / "workflows" / "collect-data.yml").read_text(encoding="utf-8")
            line = next(x.strip() for x in y.splitlines() if x.strip().startswith("git diff --cached --quiet || (git commit"))
            d = Path(tempfile.mkdtemp(prefix="silent_g_"))
            env = {**os.environ, "GIT_CONFIG_GLOBAL": (d / "gc").as_posix(), "GIT_TERMINAL_PROMPT": "0"}
            sh = ("git config --global user.name t; git config --global user.email t@localhost; git config --global init.defaultBranch main; git config --global core.autocrlf false\n"
                  "git init -q --bare o.git; git clone -q o.git a 2>/dev/null; cd a; echo 1 > f; git add f; git commit -qm i; git push -q -u origin main; cd ..\n"
                  "git clone -q o.git b; cd b; echo 5 > f; git commit -qam other; git push -q; cd ../a; echo 2 > f; git add f\n"
                  + ("git remote set-url origin ../nothere.git\n" if broken else ""))
            try:
                subprocess.run([BASH], input=sh.encode(), cwd=d, env=env, capture_output=True, timeout=60)
                r = subprocess.run([BASH, "-e"], input=line.encode(), cwd=d / "a", env=env, capture_output=True, timeout=60)
                return r.returncode, "다른 실행이 먼저" in r.stdout.decode("utf-8", "replace")
            finally:
                shutil.rmtree(d, ignore_errors=True)
        self.assertEqual(run("전", False), (0, True))
        self.assertEqual(run("후", False), (0, True))
        self.assertEqual(run("전", True), (0, True))            # 지금: 원격에 못 닿아도 '다른 실행이 먼저 갱신' · 성공
        self.assertEqual(run("후", True), (1, False))


class T05OptionsSkip(unittest.TestCase):
    def dawn(self, side, got, planned=100):
        """저녁에 앞머리(모델 종목)부터 planned-got 종목이 빈 세션 → 새벽 실행. → (새벽이 요청한 종목, 표에 있는 종목 수, GITHUB_ENV)"""
        m = MOD[side, "us_options_collector"]
        uni = [f"S{i:03d}" for i in range(planned)]
        asked = []

        def snap(yf, con, sym, today8, term=False):
            asked.append(sym)
            con.execute("INSERT OR REPLACE INTO option_daily (date, symbol, expiry) VALUES (?,?,'2027-01-15')", (today8, sym))
            return 1
        with runner(US_SESSION_DATE="20261229") as (d, _, env), patch.multiple(m, DB=d / "o.db", OHLCV_DB=d / "p.db", DATA_DIR=d, SLEEP_SEC=0, EMPTY_RETRY_PAUSE_SEC=0,
                                                                               pick_universe=lambda c, n: (uni, "20261229"), snapshot_symbol=snap), \
                patch.dict(sys.modules, yfinance=types.SimpleNamespace()):
            sqlite3.connect(d / "p.db").execute("CREATE TABLE t (x)").connection.close()
            con = sqlite3.connect(d / "o.db")
            m.apply_ddl(con)
            for s in uni[planned - got:]:
                con.execute("INSERT INTO option_daily (date, symbol, expiry) VALUES ('20261229',?,'2027-01-15')", (s,))
                con.execute("INSERT INTO option_term (date, symbol, expiry) VALUES ('20261229',?,'2027-01-15')", (s,))
            con.execute("INSERT INTO snapshot_log (date, planned, done, fail, seconds, cut, empty) VALUES ('20261229',?,?,0,1,0,?)", (planned, got, planned - got))
            con.commit()
            con.close()
            m.run(max_symbols=planned)
            con = sqlite3.connect(d / "o.db")
            n = con.execute("SELECT COUNT(DISTINCT symbol) FROM option_daily").fetchone()[0]
            con.close()
            return asked, n, env()

    def test_band_80_to_95_is_topped_up(self):
        self.assertEqual(self.dawn("전", 86), ([], 86, ""))       # 지금: 86% 로 '완주' — 앞머리 14종목은 비어 있고 알림도 없다
        asked, n, env = self.dawn("후", 86)
        self.assertEqual((asked, n, env), ([f"S{i:03d}" for i in range(14)], 100, ""))

    def test_normal_and_low_days_unchanged(self):
        for got in (99, 95, 63):
            with self.subTest(got):
                self.assertEqual(self.dawn("전", got), self.dawn("후", got))


class T02Dropped(unittest.TestCase):
    DAYS = [(dt.date(2025, 12, 1) + dt.timedelta(k)).strftime("%Y%m%d") for k in range(260)]

    def test_second_day_missing_is_counted(self):
        """SNDK · HUBB 는 이틀째 봉이 없고, 우선주 하나는 오늘만 없다."""
        res = {}
        for side in SIDES:
            m = MOD[side, "us_ohlcv_collector"]
            con = sqlite3.connect(":memory:")
            con.execute("CREATE TABLE daily_ohlcv (symbol, date, close)")
            for k, d in enumerate(self.DAYS[-6:]):
                con.executemany("INSERT INTO daily_ohlcv VALUES (?,?,10)", [(s, d) for s in [f"S{i:02d}" for i in range(40)] + ["SNDK", "HUBB", "X-PA"]
                                                                           if not (s in ("SNDK", "HUBB") and k >= 4) and not (s == "X-PA" and k == 5)])
            res[side] = m.missing_latest(con, [f"S{i:02d}" for i in range(40)] + ["SNDK", "HUBB", "X-PA"])
        self.assertEqual(res["전"][2:], (["X-PA"], 41))          # 지금: 이틀째 빠진 둘은 분모에서도 사라진다
        self.assertEqual(res["후"][2:], (["HUBB", "SNDK", "X-PA"], 43))
        self.assertEqual(res["전"][:2], res["후"][:2])

    def test_notify_names_dropped_index_members(self):
        m, ds = MOD["후", "us_notify_test"], self.DAYS
        self.assertFalse(hasattr(MOD["전", "us_notify_test"], "dropped_members"))
        i, nan = len(ds) - 1, float("nan")
        names = ["OKTA", "SNDK", "HUBB", "PTC", "ANT", "SMALL"]
        C = pd.DataFrame(10.0, index=names, columns=ds)
        C.loc["SNDK", ds[i - 21]] = nan                          # 당일 봉은 있고 기준일 봉만 빔
        C.loc["HUBB", ds[i - 1:]] = nan                          # 이틀째 빔
        C.loc["SMALL", ds[i]] = nan                              # 지수 밖 — missing_bars 가 맡는다
        with runner() as (d, out, _):
            s, c = sqlite3.connect(d / "s.db"), sqlite3.connect(d / "p.db")
            s.execute("CREATE TABLE index_membership (date, idx, symbol)")
            s.executemany("INSERT INTO index_membership VALUES (?,?,?)", [(ds[i], "SP500", x) for x in ("OKTA", "SNDK", "HUBB", "PTC", "ANT")])
            c.execute("CREATE TABLE score_daily (model, date, symbol, rank)")
            for k in range(i - 7, i + 1):
                gone = {"ANT"} | ({"HUBB"} if k >= i - 1 else set()) | ({"SNDK", "PTC", "SMALL"} if k == i else set())   # ANT = 신규 상장(점수가 있던 적 없음), PTC = 가드
                c.executemany("INSERT INTO score_daily VALUES ('us_mus_v0',?,?,?)", [(ds[k], x, 100 + n) for n, x in enumerate(names) if x not in gone])
            s.commit(), c.commit()
            with patch.multiple(m, SEED_DB=d / "s.db", OHLCV_DB=d / "p.db"):
                got = m.dropped_members(C, ds, i)
                calm = m.dropped_members(C, ds, i - 3)
            s.close(), c.close()
        self.assertEqual(got, ["지수 구성 종목 2개가 오늘 점수에서 빠짐: SNDK(101위 · 21거래일 전 봉 없음), HUBB(102위 · 당일 봉 없음)"])
        self.assertEqual(calm, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
