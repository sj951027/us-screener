"""apply.diff 를 입힌 수집기와 지금 수집기를 정본 사본에서 나란히 돌려 비교한다. 네트워크 0 · 정본 파일은 읽기만 한다.

사용: python zero_diff.py --data <us_analyst.db · us_ohlcv.db 폴더> --new <패치를 입힌 저장소 폴더> [--only N]
  N 최신 서버(300종목 순환) · S 옛 서버(순환 생략) · O 옛 날짜만 보충(확인 종목 하나가 빔) · B 차단(전부 빈 응답) · H 휴장일
기대: 표 4개 · 야후 요청 순서 · 실패 표시가 같고, 로그는 [등급 이력 점검] 한 줄만 늘어난다.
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

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True)
ap.add_argument("--new", required=True)
ap.add_argument("--only", default="NSOBH")
a = ap.parse_args()
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import us_options_collector as uoc  # noqa: E402


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


old, new = load(REPO / "us_analyst_collector.py", "ana_old"), load(Path(a.new) / "us_analyst_collector.py", "ana_new")
assert not hasattr(old, "RATING_LAG_MAX") and hasattr(new, "RATING_LAG_MAX"), "비교할 두 코드가 맞지 않다"
ohlcv = Path(a.data) / "us_ohlcv.db"
with contextlib.closing(sqlite3.connect(f"file:{ohlcv.as_posix()}?mode=ro", uri=True)) as oc:
    SESSION = oc.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
    universe = [s for (s,) in oc.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=? ORDER BY rank", (SESSION,))]
picked = (universe[:500], SESSION)   # 추정치 대상 고르기는 이번 변경과 무관 — 두 코드에 같은 목록을 준다
EPS = pd.DataFrame({k: [1.5, 1.7, 7.4, 8.2] for k in ("current", "7daysAgo", "30daysAgo", "60daysAgo", "90daysAgo")}, index=["0q", "+1q", "0y", "+1y"])
TABLES = {"eps_snapshot": "1,2,3", "rating_changes": "1,2,3", "history_done": "1", "run_log": "1"}


def state(db):
    with contextlib.closing(sqlite3.connect(db)) as con:
        out = {}
        for t, k in TABLES.items():
            cols = "date,snap_ok,snap_fail,hist_ok,hist_fail,started_utc" if t == "run_log" else "*"   # 걸린 시간은 뺀다
            h = hashlib.sha256()
            for row in con.execute(f"SELECT {cols} FROM {t} ORDER BY {k}"):
                h.update(repr(row).encode())
            out[t] = h.hexdigest()
        return out


def run(m, db, session, days, blank=()):
    asked, stamp = [], (dt.datetime.utcnow() - dt.timedelta(days=days)).strftime("%Y-%m-%d %H:00:00")

    class Ticker:
        eps_revisions = earnings_estimate = None

        def __init__(self, s):
            self.s = s

        @property
        def eps_trend(self):
            asked.append(("eps", self.s))
            return pd.DataFrame() if blank == "all" else EPS

        @property
        def upgrades_downgrades(self):
            asked.append(("ud", self.s))
            return pd.DataFrame() if blank == "all" or self.s in blank else pd.DataFrame({"Firm": ["ZD"], "currentPriceTarget": [1.0]}, index=pd.to_datetime([stamp]))

    env, buf = Path(f"{db}.env"), io.StringIO()
    env.write_text("", encoding="utf-8")
    with mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)}), mock.patch.dict(os.environ, {"US_SESSION_DATE": session, "GITHUB_ENV": str(env)}), \
            mock.patch.multiple(m, DATA_DIR=Path(db).parent, DB=Path(db), OHLCV_DB=ohlcv_link, PAUSE_SEC=0, CRUMB_RETRY_SEC=0, reset_yahoo_session=lambda: True, guard_universe=lambda: list(universe)), \
            mock.patch.object(uoc, "pick_universe", lambda con, k: picked), mock.patch.object(uoc, "utc_stamp", lambda: "U"), contextlib.redirect_stdout(buf):
        m.run()
    return {"asked": asked, "log": [re.sub(r" \(\d+s\)", "", x) for x in buf.getvalue().splitlines()], "env": env.read_text(encoding="utf-8"), "db": state(db)}


bad = 0
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp)
    ohlcv_link = tmp / "us_ohlcv.db"          # run() 은 이 파일이 있는지만 본다(내용은 위 목록으로 대신) — 업종 채우기는 us_seed.db 가 없어 돌지 않는다
    sqlite3.connect(ohlcv_link).close()
    base = tmp / "base.db"
    shutil.copyfile(Path(a.data) / "us_analyst.db", base)
    with contextlib.closing(sqlite3.connect(base)) as con:
        con.execute("DELETE FROM history_done WHERE fetched IN ('2026-12-03','2026-12-04')")   # 큐를 300종목으로
        con.execute("DELETE FROM eps_snapshot WHERE date=?", (SESSION,))
        con.commit()
        probes = new.probe_symbols(con, universe, new.FRESH_PROBE_N)
        print(f"세션 {SESSION} · 큐 {len(new.history_queue(con, universe, dt.date.today()))}종목 · 확인 종목 {probes}")
    for key, name, session, days, blank in (("N", "최신 서버", SESSION, 1, ()), ("S", "옛 서버", SESSION, 40, ()), ("O", "옛 날짜만 보충", SESSION, 900, probes[4:]),
                                            ("B", "차단", SESSION, 1, "all"), ("H", "휴장일 · 옛 서버", "20270101", 40, ())):
        if key not in a.only:
            continue
        got = []
        for m in (old, new):
            p = tmp / f"{key}.db"
            shutil.copyfile(base, p)
            got.append(run(m, p, session, days, blank))
        o, n = got
        extra = [x for x in n["log"] if "[등급 이력 점검]" in x]
        ok = o["db"] == n["db"] and o["asked"] == n["asked"] and o["env"] == n["env"] and len(extra) == 1 and [x for x in n["log"] if x not in extra] == o["log"]
        bad += not ok
        print(f"{'OK ' if ok else 'FAIL'} {key} {name}: 표 0-diff · 요청 {len(o['asked'])} = {len(n['asked'])} · 실패 표시 {n['env'].strip() or '없음'} · 늘어난 로그:\n      {extra[0] if extra else '없음'}")
sys.exit(bad)
