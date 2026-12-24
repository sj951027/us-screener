"""
verify_v43_crumb_wait_20261224.py — v43(이슈 #19: 크럼 확인 · 새 세션으로 다시 받기 · 대기) 오프라인 확인. 네트워크 0 · 실제 대기 0 · 정본 무수정.

정본의 us_analyst.db 를 임시 폴더에 복사해 run() 전체를 종전 코드와 새 코드로 각각 돌린다. yfinance 는 가짜(값이 정해진 표)이고,
'크럼 거부'는 가짜가 빈 표를 주는 것으로 흉내 낸다 — 새 세션으로 바꾼 횟수가 정해진 수에 닿으면 통한다.
  S0 정상일            : 새 코드 = 종전 코드(전 표 0-diff). 달라지는 것은 확인 요청 1회뿐.
  S1 새 세션 3회째에 통함: 종전은 0종목 + 알림, 새 코드는 대기 2번 뒤 S0 과 같은 스냅샷. 다른 날짜 행 0-diff.
  S2 끝내 거부          : 새 코드 = 종전 코드(전 표 0-diff · 알림 한 줄), 대기 5번.
  S3 휴장일 가드         : 거부 상태여도 확인·대기 없음 · 새 코드 = 종전 코드.
  S4 이미 받은 세션 재실행: 확인·대기 없음 · 스냅샷 0-diff.

※ v45(2026-12-24) 뒤의 코드로 다시 돌리면 S3 · S4 가 실패한다 — 그 두 경우(휴장일 가드 · 이미 받은 세션 재실행)는 v45 가 일부러 바꾼 동작이고
  research/verify_v45_history_wait_20261224.py 의 B · C 가 대신한다. 이 스크립트는 v43 커밋(66688fb)의 코드에 대한 기록이다.

사용:  git show <종전 커밋>:us_analyst_collector.py > <폴더>/analyst_old.py
       python research/verify_v43_crumb_wait_20261224.py --data <us_analyst.db · us_ohlcv.db 폴더> --old <폴더>/analyst_old.py
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pandas as pd  # noqa: E402
import us_analyst_collector as new  # noqa: E402

IDX = ["0q", "+1q", "0y", "+1y"]
EPS = (pd.DataFrame({"current": [9.9] * 4, "7daysAgo": [9.9] * 4, "30daysAgo": [9.9] * 4, "60daysAgo": [9.9] * 4, "90daysAgo": [9.9] * 4}, index=IDX),
       pd.DataFrame({"upLast7days": [9] * 4, "upLast30days": [9] * 4, "downLast30days": [9] * 4, "downLast7Days": [9] * 4}, index=IDX),
       pd.DataFrame({"numberOfAnalysts": [99] * 4}, index=IDX))
UD = pd.DataFrame({"Firm": ["검증용"], "ToGrade": ["Buy"], "FromGrade": ["Hold"], "Action": ["up"], "priceTargetAction": ["Raises"],
                   "currentPriceTarget": [10.0], "priorPriceTarget": [9.0]}, index=pd.to_datetime(["2026-12-01 10:00:00"]))
TABLES = ["eps_snapshot", "rating_changes", "history_done"]
FAILS = []


def check(label, cond):
    print(f"  {'OK ' if cond else 'FAIL'} {label}")
    if not cond:
        FAILS.append(label)


def digest(db, sql, args=()):
    con = sqlite3.connect(db)
    h, n = hashlib.sha256(), 0
    for row in con.execute(sql, args):
        h.update(repr(row).encode())
        n += 1
    con.close()
    return n, h.hexdigest()[:16]


def state(db):
    d = {t: digest(db, f"SELECT * FROM {t} ORDER BY 1, 2, 3") for t in TABLES}
    d["run_log"] = digest(db, "SELECT date, snap_ok, snap_fail, hist_ok, hist_fail, started_utc FROM run_log ORDER BY 1")   # seconds 는 실행마다 다르다
    return d


def run(m, db, ohlcv, session, ok_after, budget=None):
    """run() 한 번 → dict(로그 · 요청 수 · 새 세션 횟수 · 대기 목록). ok_after: 새 세션 몇 번째부터 통하나(0 = 처음부터, None = 끝내 안 됨)."""
    st = {"resets": 0, "eps": 0, "ud": 0}
    live = lambda: ok_after is not None and st["resets"] >= ok_after   # noqa: E731

    class Ticker:
        def __init__(self, s):
            self.s = s

        @property
        def eps_trend(self):
            st["eps"] += 1
            return EPS[0] if live() else pd.DataFrame()

        eps_revisions = property(lambda self: EPS[1] if live() else None)
        earnings_estimate = property(lambda self: EPS[2] if live() else None)

        @property
        def upgrades_downgrades(self):
            st["ud"] += 1
            return UD if live() else pd.DataFrame()

    sleeps, buf, clock, stamps = [], io.StringIO(), {"t": 1.8e9}, []

    def fake_sleep(s):   # 가짜 시계: 대기한 만큼만 시간이 흐른다(수집 자체는 0초)
        if s:
            sleeps.append(s)
            clock["t"] += s

    def fake_stamp():    # 부를 때마다 다른 값 — 수집 시작 시각이 대기 뒤에 다시 찍히는지 본다
        stamps.append(1)
        return f"U{len(stamps)}@{int(clock['t'] - 1.8e9)}s"

    patches = [mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)}), mock.patch.dict(os.environ, {"GITHUB_ENV": ""}),
               mock.patch.multiple(m, DB=Path(db), OHLCV_DB=Path(ohlcv), PAUSE_SEC=0), mock.patch("us_calendar.session_date", lambda: session),
               mock.patch("us_options_collector.utc_stamp", fake_stamp), mock.patch("time.sleep", fake_sleep), mock.patch("time.time", lambda: clock["t"]),
               contextlib.redirect_stdout(buf)]
    if budget is not None:
        patches.append(mock.patch.object(m, "BUDGET_SEC", budget))
    if hasattr(m, "reset_yahoo_session"):
        patches.append(mock.patch.object(m, "reset_yahoo_session", lambda: st.__setitem__("resets", st["resets"] + 1)))
    with contextlib.ExitStack() as es:
        for p in patches:
            es.enter_context(p)
        m.run()
    return {"log": buf.getvalue(), "eps": st["eps"], "ud": st["ud"], "resets": st["resets"], "sleeps": sleeps}


ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True)
ap.add_argument("--old", required=True)
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("analyst_old", a.old)
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
data = Path(a.data)
ohlcv = data / "us_ohlcv.db"
oc = sqlite3.connect(f"file:{ohlcv.as_posix()}?mode=ro", uri=True)
SESSION = oc.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
oc.close()
W = [new.CRUMB_RETRY_SEC]

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    def fresh(name):
        p = Path(tmp) / f"{name}.db"
        shutil.copyfile(data / "us_analyst.db", p)
        return p

    base = state(fresh("base"))
    other = lambda db: digest(db, "SELECT * FROM eps_snapshot WHERE date<>? ORDER BY 1, 2, 3", (SESSION,))   # noqa: E731
    n_sess = lambda db: digest(db, "SELECT * FROM eps_snapshot WHERE date=? ORDER BY 1, 2, 3", (SESSION,))   # noqa: E731
    print(f"세션 {SESSION} · 정본 eps_snapshot {base['eps_snapshot'][0]:,}행 · 그 세션 {n_sess(Path(tmp) / 'base.db')[0]}행")

    print("== S0 정상일 ==")
    o0, n0 = fresh("o0"), fresh("n0")
    ro, rn = run(old, o0, ohlcv, SESSION, 0), run(new, n0, ohlcv, SESSION, 0)
    check(f"전 표 0-diff(종전 대비) — 스냅샷 {n_sess(n0)[0]:,}행 추가", state(o0) == state(n0) and n_sess(n0)[0] > 0)
    check(f"요청: 추정치 {rn['eps']} = 종전 {ro['eps']} · 등급 이력 {rn['ud']} = 종전 {ro['ud']} + 1(확인 요청)", rn["eps"] == ro["eps"] and rn["ud"] == ro["ud"] + 1)
    check("새 세션 0 · 대기 0 · 로그가 종전과 같다(시간 표기 제외)", (rn["resets"], rn["sleeps"]) == (0, [])
          and [ln.split(" (")[0] for ln in rn["log"].splitlines()] == [ln.split(" (")[0] for ln in ro["log"].splitlines()])

    print("== S1 새 세션 3회째에 통함 ==")
    o1, n1 = fresh("o1"), fresh("n1")
    ro, rn = run(old, o1, ohlcv, SESSION, 3), run(new, n1, ohlcv, SESSION, 3, budget=300)   # 예산을 대기 합계(420초)보다 작게 — 대기 뒤부터 재지 않으면 잘린다
    check("종전: 그 세션 0행 · 알림 한 줄", n_sess(o1)[0] == 0 and ro["log"].count("::error::") == 1)
    check(f"v43: 대기 {rn['sleeps']} 뒤 스냅샷이 S0 과 같다 · 알림 없음", rn["sleeps"] == W * 2 and rn["resets"] == 3 and n_sess(n1) == n_sess(n0) and "::error::" not in rn["log"])
    check("v43: 다른 날짜 행 0-diff · 등급 이력·받은 종목 표는 S0 과 같다", other(n1) == other(fresh("b1")) and all(state(n1)[t] == state(n0)[t] for t in TABLES))
    row = sqlite3.connect(n1).execute("SELECT snap_ok, seconds, started_utc FROM run_log WHERE date=?", (SESSION,)).fetchone()
    check(f"v43: 시간 예산과 수집 시작 시각은 대기 뒤부터(예산 300초 < 대기 420초인데 안 잘림 · run_log {row})",
          "시간 예산" not in rn["log"] and row[1] == 420 and row[2] == "U2@420s")
    print("    " + " / ".join(ln.strip() for ln in rn["log"].splitlines() if "세션" in ln and "스냅샷" not in ln)[:400])

    print("== S2 끝내 거부 ==")
    o2, n2 = fresh("o2"), fresh("n2")
    ro, rn = run(old, o2, ohlcv, SESSION, None), run(new, n2, ohlcv, SESSION, None)
    cmp2 = lambda db: {k: v for k, v in state(db).items() if k != "run_log"}   # noqa: E731  (수집 시작 시각은 대기 뒤 값이라 run_log 는 따로 본다)
    rl = lambda db: sqlite3.connect(db).execute("SELECT snap_ok, snap_fail, hist_ok, hist_fail FROM run_log WHERE date=?", (SESSION,)).fetchone()   # noqa: E731
    check("전 표 0-diff(종전 대비) · 정본 대비 스냅샷·등급 이력 0-diff · run_log 수치 같음", cmp2(o2) == cmp2(n2) and all(state(n2)[t] == base[t] for t in TABLES) and rl(o2) == rl(n2))
    check(f"v43: 새 세션 {new.CRUMB_RETRY_MAX + 1}회 · 대기 {new.CRUMB_RETRY_MAX}번 · 알림은 종전과 같은 한 줄",
          (rn["resets"], rn["sleeps"]) == (new.CRUMB_RETRY_MAX + 1, W * new.CRUMB_RETRY_MAX) and rn["log"].count("::error::") == ro["log"].count("::error::") == 1)

    print("== S3 휴장일 가드(세션 ≠ 시세 최신일) ==")
    o3, n3 = fresh("o3"), fresh("n3")
    ro, rn = run(old, o3, ohlcv, "20991231", None), run(new, n3, ohlcv, "20991231", None)
    norm = lambda r: [ln.split(" (")[0] for ln in r["log"].splitlines()]   # noqa: E731
    check(f"확인·대기 없음(새 세션 {rn['resets']} · 대기 {rn['sleeps']} · 등급 요청 {rn['ud']} = 종전 {ro['ud']})", (rn["resets"], rn["sleeps"], rn["ud"]) == (0, [], ro["ud"]))
    check("전 표 0-diff(종전 대비) · 로그 같음(시간 표기 제외)", state(o3) == state(n3) and norm(rn) == norm(ro))

    print("== S4 이미 받은 세션을 거부 상태에서 다시 돌림 ==")
    before = n_sess(n0), other(n0)
    rn = run(new, n0, ohlcv, SESSION, None)
    check("확인·대기 없음 · 추정치 요청 0 · 스냅샷 0-diff", (rn["resets"], rn["sleeps"], rn["eps"]) == (0, [], 0) and before == (n_sess(n0), other(n0)) and "이미 있음" in rn["log"])

print("❌ 실패 " + str(len(FAILS)) if FAILS else "✅ 확인 통과")
sys.exit(1 if FAILS else 0)
