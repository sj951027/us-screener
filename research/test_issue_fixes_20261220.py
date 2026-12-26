"""v32~v35 회귀 테스트 — 이슈 #8(끝난 라운드의 OOS 진행 표시) · #4(수동 실행 표시·주간 백업) · #6(외부 크론 감시 워크플로). 네트워크 0.
수집기 쪽(#4 옵션 건너뛰기 · #5 수집 시각 열)은 각 모듈의 --self-test 에 있다.
`python research/test_issue_fixes_20261220.py`"""
import contextlib
import os
import pathlib
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import us_cron_watch as watch  # noqa: E402
import us_notify_test as notify  # noqa: E402


def synth(root, score_days, periods=270):
    """알림 계산이 돌아가는 최소 합성 DB(270 거래일 · 100종목) + 마지막 score_days 거래일의 두 모델 점수 기록."""
    db = root / "us_ohlcv.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE daily_ohlcv(symbol TEXT,date TEXT,close REAL,adj_close REAL,volume REAL)")
    dates = pd.bdate_range(end="2026-12-18", periods=periods).strftime("%Y%m%d").tolist()
    rows = []
    for i, d in enumerate(dates):
        for s in range(100):
            v = 20 + i * .01 * (1 + s / 25) + s * .05 + np.sin(i + s) * .5
            rows.append((f"S{s:03}", d, v, v, 1e6))
    c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?)", rows)
    c.execute("CREATE TABLE score_daily(model TEXT NOT NULL, date TEXT NOT NULL, symbol TEXT NOT NULL, rank INTEGER, score REAL, "
              "industry TEXT, PRIMARY KEY (model, date, symbol))")
    for d in dates[-score_days:]:
        for m in ("us_mus_v0", "us_mus_v1_ind", "us_rvdtc_a"):
            c.executemany("INSERT INTO score_daily (model,date,symbol,rank,score) VALUES (?,?,?,?,?)",
                          [(m, d, f"S{s:03}", s + 1, 3 - s * .01) for s in range(20)])
    c.commit()
    c.close()
    return db, dates


def message(db, dates, **consts):
    with contextlib.ExitStack() as st:
        st.enter_context(patch.object(notify, "OHLCV_DB", db))
        st.enter_context(patch.object(notify, "SEED_DB", db.parent / "absent.db"))
        st.enter_context(patch.object(notify, "index_dates_for", return_value=set(dates)))
        st.enter_context(patch.object(notify, "db_health", return_value=("", [])))
        for k, v in consts.items():   # 판정 상수(OOS_VERDICT·OOS_D0)를 테스트마다 정한다 — 다음 라운드 등록으로 상수가 바뀌어도 테스트는 그대로
            st.enter_context(patch.object(notify, k, v))
        msg, day, partial = notify.build_message()
    assert not partial and day == dates[-1]
    return msg


class Issue8(unittest.TestCase):
    """판정이 끝난 라운드는 진행 표시(D51/40) 대신 결과 한 줄 — 실측 2026-12-12 알림."""

    def test_verdict_line_replaces_progress(self):
        with tempfile.TemporaryDirectory() as f:
            db, dates = synth(pathlib.Path(f), score_days=51)
            msg = message(db, dates, OOS_VERDICT="1라운드 판정 완료(11-28) — 채택 없음 · 지금은 전부 관측")
        self.assertIn("1라운드 판정 완료(11-28) — 채택 없음", msg)
        self.assertNotIn("OOS D", msg)
        self.assertNotRegex(msg, r"/40")
        for m in ("us_mus_v0", "us_mus_v1_ind", "us_rvdtc_a"):   # 세 모델 모두 같은 모양의 관측 줄
            self.assertRegex(msg, rf"  {m} 관측 51일")

    def test_running_round_keeps_progress_and_stops_at_len(self):
        with tempfile.TemporaryDirectory() as f:
            db, dates = synth(pathlib.Path(f), score_days=51)
            run = message(db, dates, OOS_VERDICT="", OOS_D0=dates[-25])      # 진행 중인 라운드(25일째)
            over = message(db, dates, OOS_VERDICT="", OOS_D0=dates[-51])     # 판정 전인데 40일을 넘긴 경우
        self.assertIn(f"OOS D25/{notify.OOS_LEN}", run)
        self.assertIn("판정 후보 2개는 D0", run)
        self.assertRegex(run, r"  us_rvdtc_a 관측 51일")                      # 판정 후보가 아닌 모델은 종전대로
        self.assertIn(f"OOS D{notify.OOS_LEN}/{notify.OOS_LEN} 완료(판정 대기)", over)
        self.assertNotIn("D51/", over)

    def test_tag_boundaries(self):
        n = notify.OOS_LEN
        self.assertEqual(notify.oos_tag(n), f"OOS D{n}/{n}")                  # 마지막 날은 종전 표기 그대로
        self.assertEqual(notify.oos_tag(n + 1), f"OOS D{n}/{n} 완료(판정 대기)")
        self.assertIn("시작 전", notify.oos_tag(0))


class Issue4(unittest.TestCase):
    def label(self, **env):
        with patch.dict(os.environ, env, clear=False):
            for k in ("TELEGRAM_FORCE", "RUN_SRC"):
                if k not in env:
                    os.environ.pop(k, None)
            return notify.run_label()

    def test_manual_rerun_is_marked(self):
        self.assertEqual(self.label(RUN_SRC="external-cron"), "")                         # 정기 실행
        self.assertIn("(수동 실행)", self.label(RUN_SRC="manual"))                         # Actions 탭에서 다시 돌림
        self.assertIn("(수동 실행)", self.label(RUN_SRC="workflow_dispatch"))              # 입력 없이 불린 경우의 기본값
        self.assertIn("(수동 실행 · 재전송)", self.label(RUN_SRC="manual", TELEGRAM_FORCE="1"))
        self.assertIn("(수동 실행 · 재전송)", self.label(RUN_SRC="external-cron", TELEGRAM_FORCE="1"))   # force_notify 의 뜻은 그대로
        self.assertEqual(self.label(), "")                                                # 로컬 실행(출처 없음)

    def test_label_reaches_rank_message(self):
        with tempfile.TemporaryDirectory() as f:
            db, dates = synth(pathlib.Path(f), score_days=5)
            with patch.dict(os.environ, {"RUN_SRC": "manual", "TELEGRAM_FORCE": ""}):
                title = next(l for l in message(db, dates).splitlines() if "오늘의 상위 10" in l)   # 첫 줄은 점검 상태줄(v19)
        self.assertTrue(title.endswith("오늘의 상위 10 <i>(수동 실행)</i>"), title)

    def test_weekly_backup_only_on_external_cron(self):
        wf = (ROOT / ".github" / "workflows" / "collect-data.yml").read_text(encoding="utf-8")
        self.assertEqual(wf.count("gh release upload data-store us-data-weekly.tar.gz"), 1)
        block = wf[wf.index('if [ "${RUN_DOW:-'):wf.index("주간 백업 건너뜀")]
        cond, upload = block.index('"${RUN_SRC:-}" = "external-cron"'), block.index("us-data-weekly.tar.gz --clobber")
        self.assertLess(cond, upload)                       # 주간 백업 업로드는 출처 조건 안쪽에만 있다
        self.assertEqual(notify.RUN_SRC_CRON, "external-cron")
        # 'Re-run' 으로 다시 돌린 실행은 입력(source)을 물려받으므로 출처를 rerun 으로 바꾼다 — 정기 실행으로 세지 않게
        self.assertIn("RUN_SOURCE: ${{ github.run_attempt != '1' && 'rerun' || github.event.inputs.source || github.event_name }}", wf)
        self.assertIn('"source":"external-cron"', (ROOT / "US_PROJECT_KNOWLEDGE.md").read_text(encoding="utf-8"))   # 문서의 외부 크론 본문과 같은 값


class Issue6(unittest.TestCase):
    """감시 워크플로는 조회만 하고, GitHub schedule 이 제때 오든 늦게 오든 '예정 + 유예' 뒤 · 스냅샷 한계 앞에 도는 예약이 있어야 한다."""

    def setUp(self):
        self.wf = (ROOT / ".github" / "workflows" / "watch-cron.yml").read_text(encoding="utf-8")

    def test_read_only(self):
        self.assertRegex(self.wf, r"permissions:\n  actions: read\n  contents: read\n")
        body = "\n".join(l for l in self.wf.splitlines() if not l.lstrip().startswith("#"))
        for bad in ("contents: write", "gh workflow run", "dispatches", "gh release", "git push"):
            self.assertNotIn(bad, body, bad)

    def test_schedule_after_grace_and_before_limit(self):
        crons = re.findall(r"- cron: '(\d+) (\d+) \* \* ([\d-]+)'", self.wf)
        self.assertGreaterEqual(len(crons), 1)
        exp_min = watch.EXPECT_UTC[0] * 60 + watch.EXPECT_UTC[1]
        summer_limit = watch.rescue_deadline(watch.parse_time("2026-07-14T08:17:00Z"))   # 여름이 더 이르다(13:00 UTC)
        limit = summer_limit.hour * 60 + summer_limit.minute if summer_limit is not None else 13 * 60
        at = [int(hh) * 60 + int(mm) for mm, hh, _ in crons]
        for _, _, dow in crons:
            lo, hi = (int(x) for x in dow.split("-"))                                     # 수집과 같은 요일(화~토)
            self.assertEqual(tuple(range(lo, hi + 1)), watch.EXPECT_ISO_DOW)
        self.assertLess(max(at), limit)
        # v52: 예약이 모두 유예 뒤일 필요는 없다 — 늦게 오는 만큼 앞당긴 예약을 더했다. 대신 지연이 0 일 때와 실측 최소 · 최대(12-22 ~ 12-25 의 8회)일 때
        #   각각 두 번 이상 '예정 + 유예' ~ 여름 한계 안에 돌아야 한다(한 번이 빠져도 다른 한 번이 본다 — v35).
        for delay in (0, 6 * 60 + 33, 7 * 60 + 27):
            hit = [a for a in at if exp_min + watch.GRACE_MIN <= a + delay < limit]
            self.assertGreaterEqual(len(hit), 2, f"지연 {delay}분")

    def test_expected_time_matches_documented_cron(self):
        kn = (ROOT / "US_PROJECT_KNOWLEDGE.md").read_text(encoding="utf-8")
        self.assertIn("`17 17 * * 2-6`", kn)          # 문서에 적힌 cron-job.org 잡 일정(Asia/Seoul 17:17 화~토) = 08:17 UTC 화~토
        self.assertIn("08:17 UTC 화~토", kn)           # 문장을 다듬어도 깨지지 않게 두 조각만 본다
        self.assertEqual(watch.EXPECT_UTC, (8, 17))
        self.assertEqual(watch.EXPECT_ISO_DOW, (2, 3, 4, 5, 6))


if __name__ == "__main__":
    unittest.main()
