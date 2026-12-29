"""v36·v37 회귀 테스트 — 이슈 #13(옵션 스냅샷의 삼킨 실패를 실패 알림에 연결) · #14(`us_page_data.py --asof` 는 최신 거래일이어도 쓰지 않는다). 네트워크 0.
옵션 수집기 안쪽(완주율 경계·휴장일 가드·같은 세션 건너뛰기)은 `us_options_collector.py --self-test` 에 있다 — 여기서는 워크플로 문구와 실제 종료 코드를 본다.
#14 는 스크립트를 임시 폴더에 복사해 명령줄 그대로 돌린다(출력 폴더가 스크립트 옆 docs/data 라서 저장소의 docs/data 를 건드리지 않게).
`python research/test_issue_fixes_20261221.py`"""
import hashlib
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
N_SYM, N_DAYS, LAST = 30, 270, "2026-12-18"


def run_py(script, *args, cwd, env_extra):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", **env_extra}
    for k in ("GITHUB_ACTIONS", "US_SESSION_DATE"):   # 러너에서 돌 때도 로컬과 같은 경로를 타게
        env.pop(k, None) if k not in env_extra else None
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8")


class Issue13(unittest.TestCase):
    """옵션 수집기는 예외를 삼키고 exit 0 으로 끝난다 — 그 실패가 SOFT_FAIL_OPTIONS 로 실패 알림 조건·문구에 닿아야 한다."""

    def setUp(self):
        self.wf = (ROOT / ".github" / "workflows" / "collect-data.yml").read_text(encoding="utf-8")
        self.alert = self.wf[self.wf.index("- name: Failure alert"):]

    def test_alert_condition_includes_options(self):
        cond = self.alert[self.alert.index("if: >-"):self.alert.index("env:")]
        for tag in ("PAGE", "NOTIFY", "ANALYST", "OPTIONS", "SEED", "XBRL", "LEDGER"):     # v49: SEED · XBRL · v55: LEDGER
            self.assertIn(f"env.SOFT_FAIL_{tag} == '1'", cond, tag)
        self.assertIn("steps.options.outcome == 'failure'", cond)      # 스텝 자체가 죽는 경우(시간 초과 등)는 종전 조건 그대로

    def test_alert_text_names_options(self):
        text = next(l for l in self.alert.splitlines() if "삼킨 실패" in l and "-d text=" in l)
        swallowed = text[text.index("삼킨 실패"):text.index("시세 복구")]
        self.assertIn("${{ env.SOFT_FAIL_OPTIONS && '옵션 ' || '' }}", swallowed)
        self.assertEqual(swallowed.count("env.SOFT_FAIL_"), 7)          # 점수·페이지 · 알림 · 옵션 · 애널리스트 · v49: 상장목록·지수구성 · 재무 · v55: 공시원장
        self.assertIn("· 옵션 ${{ steps.options.outcome || '-' }}", text)   # 스텝 결과 표시는 그대로 둔다

    def test_collector_writes_the_same_tag(self):
        src = (ROOT / "us_options_collector.py").read_text(encoding="utf-8")
        self.assertIn('_soft_fail("OPTIONS")', src)
        self.assertIn("continue-on-error: true", self.wf[self.wf.index("id: options"):self.wf.index("id: analyst")])   # 비치명 스텝이라는 전제

    def test_swallowed_exception_keeps_exit_zero_and_flags(self):
        """시세 DB 가 없어 run() 이 예외로 끝나는 실행 — 종료 코드 0, GITHUB_ENV 에 SOFT_FAIL_OPTIONS=1, 로그에 `::error::` 한 줄."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as f:
            tmp = pathlib.Path(f)
            (tmp / "fake").mkdir()
            (tmp / "fake" / "yfinance.py").write_text("", encoding="utf-8")   # 네트워크 0 — 설치 여부와 무관하게 빈 모듈을 먼저 잡게 한다
            env_file = tmp / "github_env"
            env_file.write_text("", encoding="utf-8")
            r = run_py(ROOT / "us_options_collector.py", cwd=tmp, env_extra={
                "US_DATA_DIR": str(tmp / "data"), "GITHUB_ENV": str(env_file), "PYTHONPATH": str(tmp / "fake")})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(env_file.read_text(encoding="utf-8"), "SOFT_FAIL_OPTIONS=1\n")
            self.assertEqual(r.stdout.count("::error::"), 1, r.stdout)
            self.assertIn("옵션 스냅샷 실패(비치명", r.stdout)                 # 종전 줄도 그대로 남는다


def synth(data_dir):
    """us_page_data 가 끝까지 도는 최소 합성 DB — 270 거래일 × 30종목 + 공매도 잔고 한 결제일(틸트 계산용)."""
    data_dir.mkdir(parents=True)
    c = sqlite3.connect(data_dir / "us_ohlcv.db")
    c.execute("CREATE TABLE daily_ohlcv(symbol TEXT,date TEXT,close REAL,adj_close REAL,volume REAL)")
    dates = pd.bdate_range(end=LAST, periods=N_DAYS).strftime("%Y%m%d").tolist()
    rows = []
    for i, d in enumerate(dates):
        for s in range(N_SYM):
            v = 20 + i * .01 * (1 + s / 25) + s * .05 + np.sin(i + s) * .5
            rows.append((f"S{s:03}", d, v, v, 1e6))
    c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?)", rows)
    c.execute("CREATE TABLE short_interest(symbol TEXT, settlement_date TEXT, days_to_cover REAL)")
    c.executemany("INSERT INTO short_interest VALUES (?,?,?)", [(f"S{s:03}", dates[-40], 1 + s * .1) for s in range(N_SYM)])
    c.commit()
    c.close()
    return dates


class Issue14(unittest.TestCase):
    """`--asof` 는 점검용(쓰기 없음). 최신 거래일을 줘도 CSV·히스토리·틸트 CSV·score_daily 를 건드리지 않는다. 최신일 갱신은 일반 실행과 --repair 뿐."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.tmp = pathlib.Path(cls._tmp.name)
        cls.app = cls.tmp / "app"
        cls.app.mkdir()
        for name in ("us_page_data.py", "us_calendar.py"):
            shutil.copy(ROOT / name, cls.app / name)
        cls.dates = synth(cls.tmp / "data")
        cls.latest, cls.past = cls.dates[-1], cls.dates[-2]
        cls.out = cls.app / "docs" / "data"

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def page(self, *args):
        r = run_py(self.app / "us_page_data.py", *args, cwd=self.app, env_extra={"US_DATA_DIR": str(self.tmp / "data")})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("us_page_data 실패", r.stdout, r.stdout)
        return r.stdout

    def files(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(self.out.glob("*"))} if self.out.exists() else {}

    def scores(self):
        c = sqlite3.connect(f"file:{self.tmp / 'data' / 'us_ohlcv.db'}?mode=ro", uri=True)
        try:
            return c.execute("SELECT model, date, symbol, rank, score FROM score_daily ORDER BY 1,2,3").fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            c.close()

    def test_1_asof_latest_on_empty_day_writes_nothing(self):
        """그날 score_daily 가 비어 있을 때가 종전 문제였다 — 파일 3개와 점수·틸트 행이 생겼다."""
        log = self.page("--asof", self.latest)
        self.assertEqual(self.files(), {})
        self.assertEqual(self.scores(), [])
        self.assertIn(f"(--asof {self.latest}: CSV 미저장", log)
        self.assertIn(f"(--asof {self.latest}: score_daily 미적재 — --repair 로만 씀)", log)
        self.assertNotIn("저장:", log)
        self.assertNotIn("REPAIR", log)

    def test_2_normal_run_and_catchup_still_write(self):
        log = self.page()
        self.assertEqual(sorted(self.files()), ["us_history.json", "us_latest.csv", "us_tilt.csv"])
        days = {(m, d) for m, d, *_ in self.scores()}
        self.assertIn(("us_mus_v0", self.latest), days)
        self.assertIn(("us_rvdtc_a", self.latest), days)
        self.assertIn(("us_mus_v0", self.past), days)                    # 자동 보충(v09)은 종전처럼 적재하고
        self.assertIn(f"(자동 보충 {self.past}: CSV 미저장", log)          # CSV 는 최신일만 쓴다
        self.assertIn(f"기준일 {self.latest}", log)

    def test_3_asof_leaves_files_and_scores_untouched(self):
        before = (self.files(), self.scores())
        self.assertTrue(before[0] and before[1])                         # test_2 가 만든 상태에서 시작
        for d in (self.latest, self.past):
            log = self.page("--asof", d)
            self.assertEqual((self.files(), self.scores()), before, d)
            self.assertIn(f"(--asof {d}: score_daily 미적재 — --repair 로만 씀)", log)
            self.assertNotIn("저장:", log)

    def test_4_repair_latest_rewrites_as_before(self):
        before = (self.files(), self.scores())
        for p in self.out.glob("*"):
            p.unlink()                                                   # 지워 두고 --repair 가 다시 만드는지 본다
        log = self.page("--repair", self.latest)
        self.assertIn(f"🛠 REPAIR {self.latest}: score_daily(us_mus_v0) 기존 {N_SYM}행 삭제 → 재적재 {N_SYM}행 (감사 로그)", log)
        self.assertIn(f"🛠 REPAIR {self.latest}: us_rvdtc_a 기존", log)
        self.assertIn(f"us_latest.csv · {N_SYM}종목 · 기준일 {self.latest}", log)
        self.assertEqual((self.files(), self.scores()), before)          # 같은 자료라 내용은 같다(삭제 → 재적재)

    def test_5_repair_past_does_not_touch_csv(self):
        before = self.files()
        log = self.page("--repair", self.past)
        self.assertIn(f"🛠 REPAIR {self.past}:", log)
        self.assertEqual(self.files(), before)                           # 과거 날짜 재계산은 CSV(현재 표시)를 건드리지 않는다 — 종전 그대로


if __name__ == "__main__":
    unittest.main()
