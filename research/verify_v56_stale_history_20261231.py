"""verify_v56_stale_history_20261231.py — v56(이슈 #3: 옛 등급 이력을 주는 서버면 이력 순환만 건너뜀) 오프라인 확인. 네트워크 0.

정본 us_analyst.db 를 임시 폴더에 복사해 run() 전체를 종전 코드와 새 코드로 각각 돌린다. yfinance 는 가짜(시각은 지금 기준 며칠 전).
이력 큐가 실제처럼 300종목이 되도록 사본에서 12-03 · 12-04 에 받은 종목의 history_done 을 지운다. 정본 파일은 읽기만 한다.
  N 최신 서버 · 정상일   — 표 4개 · 로그 · 실패 표시 0-diff, 요청은 확인 1회만 많다
  H 최신 서버 · 휴장일   — 위와 같다(등급 이력만 받는 실행)
  B 야후 차단(전부 빔)   — 요청 수까지 0-diff
  P 확인 종목 하나가 빔  — 옛 서버라도 판단하지 않고 종전대로(표 0-diff)
  S 옛 서버 · 정상일     — 추정치 0-diff · 등급 이력과 history_done 은 받기 전 그대로 · 로그는 안내 줄과 이력 요약 줄만 다르다 · 실패 표시 없음
  T 옛 서버 · 휴장일     — 위와 같다

사용:  git show 16ee8eb:us_analyst_collector.py > <폴더>/analyst_old.py
       python research/verify_v56_stale_history_20261231.py --data <us_analyst.db · us_ohlcv.db 폴더> --old <폴더>/analyst_old.py
       (--only NH 처럼 나눠 동시에 돌릴 수 있다)
"""
import argparse
import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import us_analyst_collector as new  # noqa: E402
import us_options_collector as uoc  # noqa: E402

IDX = ["0q", "+1q", "0y", "+1y"]
EPS = pd.DataFrame({k: [1.5, 1.7, 7.4, 8.2] for k in ("current", "7daysAgo", "30daysAgo", "60daysAgo", "90daysAgo")}, index=IDX)
TABLES = {"eps_snapshot": "SELECT * FROM eps_snapshot ORDER BY 1,2,3", "rating_changes": "SELECT * FROM rating_changes ORDER BY 1,2,3",
          "history_done": "SELECT * FROM history_done ORDER BY 1", "run_log": "SELECT date,snap_ok,snap_fail,hist_ok,hist_fail FROM run_log ORDER BY 1"}
FAILS = []


def check(label, cond):
    print(f"  {'OK ' if cond else 'FAIL'} {label}")
    if not cond:
        FAILS.append(label)


def state(db):
    out = {}
    with contextlib.closing(sqlite3.connect(db)) as con:
        for t, q in TABLES.items():
            h, n = hashlib.sha256(), 0
            for row in con.execute(q):
                h.update(repr(row).encode())
                n += 1
            out[t] = (n, h.hexdigest()[:16])
    return out


ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True)
ap.add_argument("--old", required=True)
ap.add_argument("--only", default="NHBPST")
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("analyst_old", a.old)
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
data = Path(a.data)
ohlcv = data / "us_ohlcv.db"
with contextlib.closing(sqlite3.connect(f"file:{ohlcv.as_posix()}?mode=ro", uri=True)) as oc:
    SESSION = oc.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
    picked = uoc.pick_universe(oc, new.SNAP_TOP_N)   # 느린 조회 — 두 코드가 같은 함수를 부르므로 한 번만 센다
new.OHLCV_DB = ohlcv
universe = new.guard_universe()
FRESH = (dt.datetime.utcnow() - dt.timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
STALE = (dt.datetime.utcnow() - dt.timedelta(days=22)).strftime("%Y-%m-%d %H:%M:%S")


def run(m, db, session, stamp, blank=()):
    n = {"eps": 0, "ud": 0}

    class Ticker:
        def __init__(self, s):
            self.s = s

        @property
        def eps_trend(self):
            n["eps"] += 1
            return pd.DataFrame() if blank == "all" else EPS

        eps_revisions = earnings_estimate = None

        @property
        def upgrades_downgrades(self):
            n["ud"] += 1
            if blank == "all" or self.s in blank:
                return pd.DataFrame()
            return pd.DataFrame({"Firm": ["V56"], "currentPriceTarget": [10.0]}, index=pd.to_datetime([stamp]))

    env, buf = Path(str(db) + ".env"), io.StringIO()
    env.write_text("", encoding="utf-8")
    with mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)}), \
            mock.patch.dict(os.environ, {"US_SESSION_DATE": session, "GITHUB_ENV": str(env)}), \
            mock.patch.multiple(m, DB=Path(db), OHLCV_DB=ohlcv, PAUSE_SEC=0, CRUMB_RETRY_SEC=0, reset_yahoo_session=lambda: True, guard_universe=lambda: list(universe)), \
            mock.patch.object(uoc, "pick_universe", lambda con, k: picked), mock.patch.object(uoc, "utc_stamp", lambda: "U"), contextlib.redirect_stdout(buf):
        m.run()
    log = [re.sub(r" \(\d+s\)", "", ln) for ln in buf.getvalue().splitlines()]
    return {"n": n, "log": log, "env": env.read_text(encoding="utf-8"), "db": state(db)}


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    base = Path(tmp) / "base.db"
    shutil.copyfile(data / "us_analyst.db", base)
    with contextlib.closing(sqlite3.connect(base)) as con:
        real_max = con.execute("SELECT MAX(ts) FROM rating_changes").fetchone()[0]
        new.apply_ddl(con)
        con.execute("DELETE FROM history_done WHERE fetched IN ('2026-12-03','2026-12-04')")
        con.execute("DELETE FROM eps_snapshot WHERE date=?", (SESSION,))
        con.commit()
        probes = new.probe_symbols(con, universe, new.FRESH_PROBE_N)
        queue = new.history_queue(con, universe, dt.date.today())
    b0 = state(base)
    print(f"세션 {SESSION} · 정본 MAX(ts) {real_max} · 등급 이력 {b0['rating_changes'][0]:,}행 · 확인 종목 {probes} · 큐 {len(queue)}종목 · 추정치 대상 {len(picked[0])}")
    check("틀 점검: 큐 300종목 · 확인 종목 5개", len(queue) == new.HIST_PER_RUN and len(probes) == new.FRESH_PROBE_N)

    def pair(name, *args, **kw):
        out = []
        for tag, m in (("old", old), ("new", new)):
            p = Path(tmp) / f"{name}_{tag}.db"
            shutil.copyfile(base, p)
            out.append(run(m, p, *args, **kw))
            p.unlink()
        return out

    HOLIDAY = "20991231"
    for name, args, kw, extra in (("N 최신 서버 · 정상일", (SESSION, FRESH), {}, 1), ("H 최신 서버 · 휴장일", (HOLIDAY, FRESH), {}, 1),
                                  ("B 야후 차단", (SESSION, FRESH), {"blank": "all"}, 0), ("P 확인 종목 하나가 빔", (SESSION, STALE), {"blank": probes[4:]}, 5)):
        if name[0] not in a.only:
            continue
        o, n = pair(name[0], *args, **kw)
        moved = [t for t in TABLES if n["db"][t] != b0[t]]
        check(f"{name}: 표 0-diff(바뀐 표 {len(moved)}개) · 로그 {len(n['log'])}줄과 실패 표시 {n['env'].strip() or '없음'} 같음 · 등급 이력 요청 {o['n']['ud']} → {n['n']['ud']}",
              o["db"] == n["db"] and o["log"] == n["log"] and o["env"] == n["env"] and n["n"]["ud"] - o["n"]["ud"] == extra and o["n"]["eps"] == n["n"]["eps"]
              and (bool(n["env"]) if name[0] == "B" else "rating_changes" in moved))
    for name, session in (("S 옛 서버 · 정상일", SESSION), ("T 옛 서버 · 휴장일", HOLIDAY)):
        if name[0] not in a.only:
            continue
        o, n = pair(name[0], session, STALE)
        check(f"{name}: 추정치 0-diff({n['db']['eps_snapshot'][0]:,}행) · 등급 이력 · history_done 은 받기 전 그대로 · 요청 {o['n']['ud']} → {n['n']['ud']} · 실패 표시 없음",
              n["db"]["eps_snapshot"] == o["db"]["eps_snapshot"] and all(n["db"][t] == b0[t] for t in ("rating_changes", "history_done"))
              and o["db"]["history_done"] != b0["history_done"] and n["env"] == o["env"] == "" and o["n"]["eps"] == n["n"]["eps"] and n["n"]["ud"] < 10)
        only_old, only_new = [x for x in o["log"] if x not in n["log"]], [x for x in n["log"] if x not in o["log"]]
        check("  로그: 다른 줄은 안내 1줄 · 이력 요약 1줄(종전에만 있는 것: 요약 1줄 · 최신 이벤트 1줄)",
              len(only_new) == 2 and "생략" in only_new[0] and only_new[1].startswith("💾 rating_changes") and len(only_old) == 2)
        for x in only_new:
            print("    +", x)
print("✅ 전부 통과" if not FAILS else f"❌ 실패 {len(FAILS)}")
sys.exit(1 if FAILS else 0)
