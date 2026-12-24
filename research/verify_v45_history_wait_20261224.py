"""
verify_v45_history_wait_20261224.py — v45(이슈 #7: 등급 이력만 받는 실행의 크럼 대기 · 오류 줄 문구) 오프라인 확인. 네트워크 0 · 실제 대기 0 · 정본 무수정.

정본의 us_analyst.db 를 임시 폴더에 복사해 run() 전체를 종전 코드(v43)와 새 코드로 각각 돌린다. yfinance 는 가짜이고 '크럼 거부'는 가짜가 빈 표를 주는 것으로
흉내 낸다 — 새 세션으로 바꾼 횟수가 정해진 수에 닿으면 통한다. 시계도 가짜다(대기한 만큼만 흐른다).
  A. 스냅샷을 받는 날(S0 정상 · S1 새 세션 3회째에 통함 · S2 끝내 거부 · S3 등급 이력만 끝내 빔 · S4 스냅샷 뒤에 이력 확인이 빔): 새 코드 = v43 — 전 표 · 로그 · 요청 수 · 대기 횟수가 같아야 한다(한 실행에서 두 번 기다리지 않는다).
  B. 휴장일 가드(등급 이력만): H0 정상 → v43 과 같다 / H1 새 세션 2회째에 통함 → v43 은 0종목 + 알림, 새 코드는 대기 1번 뒤 H0 과 같은 이력 /
     H2 끝내 거부 → v43 과 같은 결과 · 알림 한 줄 / H3 확인 종목이 없는 DB → 문구만 다르다.
  C. 이미 받은 세션의 재실행(--held 폴더의 DB — 그 세션 스냅샷이 차 있는 판): 새 세션으로 바꾸자마자 통하면 기다리지 않고 이력을 받는다 · 스냅샷 0-diff.

사용:  git show <v43 커밋>:us_analyst_collector.py > <폴더>/analyst_v43.py
       python research/verify_v45_history_wait_20261224.py --data <us_analyst.db · us_ohlcv.db 폴더> --held <세션 스냅샷이 있는 us_analyst.db 폴더> --old <폴더>/analyst_v43.py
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


def run(m, db, ohlcv, session, ok_after, budget=None, ud_ok_after="same", ud_dead_after_eps=False):
    """run() 한 번 → dict(로그 · 요청 수 · 새 세션 횟수 · 대기 목록). ok_after: 새 세션 몇 번째부터 통하나(0 = 처음부터, None = 끝내 안 됨)."""
    st = {"resets": 0, "eps": 0, "ud": 0}
    live = lambda: ok_after is not None and st["resets"] >= ok_after   # noqa: E731
    ud_k = ok_after if ud_ok_after == "same" else ud_ok_after   # v45: 등급 이력의 생사를 추정치와 따로 줄 수 있다
    ud_live = lambda: ud_k is not None and st["resets"] >= ud_k and not (ud_dead_after_eps and st["eps"] > 0)   # noqa: E731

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
            return UD if ud_live() else pd.DataFrame()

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
ap.add_argument("--held", required=True)
ap.add_argument("--old", required=True)
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("analyst_old", a.old)
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
data, held = Path(a.data), Path(a.held)
ohlcv = data / "us_ohlcv.db"
oc = sqlite3.connect(f"file:{ohlcv.as_posix()}?mode=ro", uri=True)
SESSION = oc.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
oc.close()
W = [new.CRUMB_RETRY_SEC]
HOLIDAY = "20991231"

# 대상 고르기(시세 DB 조회)는 두 코드가 같은 함수를 쓰고 느리다 — 한 번만 계산해 같이 쓴다
import us_options_collector as _uoc  # noqa: E402
_pick, _memo = _uoc.pick_universe, {}


def _cached(key, fn):
    if key not in _memo:
        _memo[key] = fn()
    return _memo[key]


_uoc.pick_universe = lambda con, n: _cached(("pick", n), lambda: _pick(con, n))   # 두 코드가 부르는 같은 함수
check("가드 유니버스: v43 과 새 코드가 같은 목록을 준다(뒤에서 한 번 계산한 값을 같이 쓴다)", old.guard_universe.__code__.co_code == new.guard_universe.__code__.co_code)
for _m in (old, new):   # 키에 시세 DB 경로를 넣는다 — run() 이 모듈의 OHLCV_DB 를 사본 경로로 바꾼 뒤에 불린다
    _m.guard_universe = (lambda g, m: (lambda: _cached(("guard", str(m.OHLCV_DB)), g)))(_m.guard_universe, _m)

import re  # noqa: E402
norm = lambda r: [re.sub(r" \(\d+s\)", "", ln) for ln in r["log"].splitlines()]   # noqa: E731  (걸린 초만 지운다 — 가짜 시계라 사실은 같다)
same_run = lambda x, y: (x["eps"], x["ud"], x["resets"], x["sleeps"]) == (y["eps"], y["ud"], y["resets"], y["sleeps"]) and norm(x) == norm(y)   # noqa: E731

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    def fresh(name, src=data):
        p = Path(tmp) / f"{name}.db"
        shutil.copyfile(src / "us_analyst.db", p)
        return p

    base = state(fresh("base"))
    n_sess = lambda db: digest(db, "SELECT * FROM eps_snapshot WHERE date=? ORDER BY 1, 2, 3", (SESSION,))   # noqa: E731
    print(f"세션 {SESSION} · 정본 eps_snapshot {base['eps_snapshot'][0]:,}행 · rating_changes {base['rating_changes'][0]:,}행")
    _probe = run(new, fresh("probe"), ohlcv, HOLIDAY, 0)
    check(f"틀 점검: 가드 유니버스가 비어 있지 않고 휴장일 정상 실행이 등급 이력을 받는다(요청 {_probe['ud']}회)", len(_memo.get(("guard", str(ohlcv)), [])) > 1000 and _probe["ud"] > 50)

    print("== A. 스냅샷을 받는 날 — v43 과 같아야 한다 ==")
    for name, k in (("S0 정상", 0), ("S1 새 세션 3회째", 3), ("S2 끝내 거부", None)):
        o, n = fresh("ao"), fresh("an")
        ro, rn = run(old, o, ohlcv, SESSION, k), run(new, n, ohlcv, SESSION, k)
        check(f"{name}: 전 표 0-diff · 로그 · 요청 수 · 대기 {rn['sleeps']} 가 v43 과 같다(스냅샷 {n_sess(n)[0]:,}행)", state(o) == state(n) and same_run(ro, rn))
    err = lambda r: [ln for ln in r["log"].splitlines() if "::error::" in ln]   # noqa: E731
    # '한 실행에 한 번만 기다린다' — 스냅샷 쪽에서 이미 확인·대기한 실행의 이력 시작 확인이 비는 두 경우
    o, n = fresh("ao"), fresh("an")
    ro, rn = run(old, o, ohlcv, SESSION, 0, ud_ok_after=None), run(new, n, ohlcv, SESSION, 0, ud_ok_after=None)
    check(f"S3 추정치는 오고 등급 이력만 끝내 빔: v43 과 같다 — 새 세션 {rn['resets']}회 · 대기 {len(rn['sleeps'])}번(두 번 기다리지 않는다) · 알림 한 줄 · 스냅샷 {n_sess(n)[0]:,}행",
          state(o) == state(n) and same_run(ro, rn) and (rn["resets"], rn["sleeps"]) == (new.CRUMB_RETRY_MAX + 1, W * new.CRUMB_RETRY_MAX)
          and len(err(rn)) == 1 and "시작 확인 종목 빈 응답" in err(rn)[0] and n_sess(n)[0] > 0)
    o, n = fresh("ao"), fresh("an")
    ro, rn = run(old, o, ohlcv, SESSION, 0, ud_dead_after_eps=True), run(new, n, ohlcv, SESSION, 0, ud_dead_after_eps=True)
    check("S4 스냅샷 전 확인은 통했는데 이력 시작 확인이 빔: v43 과 같다 — 새 세션 0 · 대기 0 · 알림 한 줄",
          state(o) == state(n) and same_run(ro, rn) and (rn["resets"], rn["sleeps"]) == (0, []) and len(err(rn)) == 1 and "시작 확인 종목 빈 응답" in err(rn)[0])

    print("== B. 휴장일 가드(등급 이력만 받는 실행) ==")
    o, h0 = fresh("bo"), fresh("h0")
    ro, rn = run(old, o, ohlcv, HOLIDAY, 0), run(new, h0, ohlcv, HOLIDAY, 0)
    check(f"H0 정상: 전 표 0-diff · 로그 · 요청 수가 v43 과 같다(등급 요청 {rn['ud']} · 대기 없음)", state(o) == state(h0) and same_run(ro, rn) and rn["sleeps"] == [] and rn["ud"] > 3)
    o, n = fresh("bo"), fresh("h1")
    ro, rn = run(old, o, ohlcv, HOLIDAY, 2), run(new, n, ohlcv, HOLIDAY, 2, budget=100)   # 예산을 대기(210초)보다 작게 — 대기 뒤부터 재지 않으면 잘린다
    check("H1 v43: 이력 0종목 · 정본 대비 0-diff · 알림 한 줄", all(state(o)[t] == base[t] for t in TABLES) and ro["log"].count("::error::") == 1 and "시작 확인 종목 빈 응답" in ro["log"])
    check(f"H1 v45: 새 세션 {rn['resets']}회 · 대기 {rn['sleeps']} 뒤 H0 과 같은 이력 · 알림 없음 · 시간 예산에 안 잘림",
          (rn["resets"], rn["sleeps"]) == (2, W) and all(state(n)[t] == state(h0)[t] for t in TABLES) and "::error::" not in rn["log"] and "시간 예산" not in rn["log"])
    check("H1 v45: 확인 요청은 처음 3종목 + 새 세션마다 1종목(처음 확인을 되풀이하지 않는다)", rn["ud"] == run(new, fresh("h1b"), ohlcv, HOLIDAY, 0)["ud"] - 1 + 3 + 2)
    print("    " + " / ".join(ln.strip() for ln in rn["log"].splitlines() if "세션" in ln and "스냅샷" not in ln)[:330])
    o, n = fresh("bo"), fresh("h2")
    ro, rn = run(old, o, ohlcv, HOLIDAY, None), run(new, n, ohlcv, HOLIDAY, None)
    check(f"H2 끝내 거부: 전 표 0-diff(v43 대비) · 알림 줄이 같다 · 새 세션 {rn['resets']}회 · 대기 {len(rn['sleeps'])}번",
          state(o) == state(n) and err(ro) == err(rn) and len(err(rn)) == 1 and (rn["resets"], rn["sleeps"]) == (new.CRUMB_RETRY_MAX + 1, W * new.CRUMB_RETRY_MAX)
          and "이력 수집은 하지 않는다" in rn["log"] and "그대로 수집을 시도" not in rn["log"])
    # 확인 종목이 하나도 없는 DB(등급 이력을 비운 사본) — 문구만 달라지고 동작은 같다
    o, n = fresh("bo"), fresh("h3")
    for db_ in (o, n):
        c_ = sqlite3.connect(db_)
        c_.execute("DELETE FROM rating_changes")
        c_.commit()
        c_.close()
    ro, rn = run(old, o, ohlcv, HOLIDAY, None), run(new, n, ohlcv, HOLIDAY, None)
    check("H3 확인 종목 없는 DB: 전 표 0-diff · 요청 수 같음 · 대기 없음 · 알림 한 줄씩 — 문구만 '확인할 종목 없음'으로",
          state(o) == state(n) and (ro["ud"], ro["sleeps"]) == (rn["ud"], rn["sleeps"]) == (rn["ud"], []) and len(err(ro)) == len(err(rn)) == 1
          and "확인 종목도 빈 응답(확인 종목 없음)" in err(ro)[0] and "확인할 종목 없음 — 야후 차단 의심" in err(rn)[0] and "(확인 종목" not in err(rn)[0])

    print("== C. 이미 받은 세션의 재실행 ==")
    hb = state(fresh("hbase", held))
    o2, n2 = fresh("co2", held), fresh("cn2", held)
    ro2, rn2 = run(old, o2, ohlcv, SESSION, 0), run(new, n2, ohlcv, SESSION, 0)
    check("정상(거부 없음) 재실행: 전 표 0-diff · 로그 · 요청 수가 v43 과 같다", state(o2) == state(n2) and same_run(ro2, rn2))
    o, n = fresh("co", held), fresh("cn", held)
    ro, rn = run(old, o, ohlcv, SESSION, 1), run(new, n, ohlcv, SESSION, 1)
    check("v43: 이력 0종목 · 알림 한 줄", all(state(o)[t] == hb[t] for t in TABLES) and len(err(ro)) == 1)
    check(f"v45: 새 세션 1회째에 통함 → 대기 {rn['sleeps']} · 추정치 요청 {rn['eps']} · 스냅샷 0-diff · 이력 {rn['ud']}회 요청 · 알림 없음",
          (rn["resets"], rn["sleeps"], rn["eps"]) == (1, [], 0) and state(n)["eps_snapshot"] == hb["eps_snapshot"]
          and all(state(n)[t] == state(n2)[t] for t in TABLES) and state(n)["history_done"] != hb["history_done"] and not err(rn) and "이미 있음" in rn["log"])

print("❌ 실패 " + str(len(FAILS)) if FAILS else "✅ 확인 통과")
sys.exit(1 if FAILS else 0)
