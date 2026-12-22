"""
verify_v38_snapshot_resume_20261222.py — v38(이슈 #19) 오프라인 확인: 정본 사본에서 '이미 있는 세션'을 다시 돌려도 기존 행이 안 바뀌는지.

네트워크 0 · 정본 무수정(us_analyst.db 를 임시 폴더에 복사해 그 사본에만 쓴다). 수집 함수는 가짜(야후 값이 달라졌다고 가정한 표)를 쓴다.
보는 것:
  A. run_log 대조 — 날짜별로 (표에서 센 종목 수) 와 run_log.snap_ok 가 다른 날. v38 뒤 run_log 는 표에서 센 값이므로,
     여기서 '같은' 날은 v38 로 다시 돌려도 수치가 그대로다.
  B. 최신 세션(시세 최신 거래일)을 다시 돌림 — 대상은 실제 pick_universe. 요청 0회 · eps_snapshot 전체 0-diff 여야 한다.
  C. 부분 수집일(20261113)을 이어받는 모의 — 대상 = 전 세션 보유 종목 ∪ 그날 보유 종목. 없는 종목만 요청하고,
     그날 이미 있던 행과 다른 날짜의 모든 행이 0-diff 여야 한다. (모의다 — 지난 날짜는 실제로는 되살릴 수 없다.)
  D. 수집 시각 열(v34, 이슈 #5) — 최근 세션의 started_utc 가 채워져 있는지.

사용:  python research/verify_v38_snapshot_resume_20261222.py --data <us_analyst.db·us_ohlcv.db·us_options.db 가 있는 폴더>
"""
import argparse
import contextlib
import hashlib
import io
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pandas as pd  # noqa: E402
import us_analyst_collector as ac  # noqa: E402
from us_options_collector import pick_universe  # noqa: E402

IDX = ["0q", "+1q", "0y", "+1y"]
FAKE = (pd.DataFrame({"current": [9.9] * 4, "7daysAgo": [9.9] * 4, "30daysAgo": [9.9] * 4, "60daysAgo": [9.9] * 4, "90daysAgo": [9.9] * 4}, index=IDX),
        pd.DataFrame({"upLast7days": [9] * 4, "upLast30days": [9] * 4, "downLast30days": [9] * 4, "downLast7Days": [9] * 4}, index=IDX),
        pd.DataFrame({"numberOfAnalysts": [99] * 4}, index=IDX))


def digest(con, where="1=1", args=()):
    h, n = hashlib.sha256(), 0
    for row in con.execute(f"SELECT * FROM eps_snapshot WHERE {where} ORDER BY date, symbol, period", args):
        h.update(repr(row).encode())
        n += 1
    return n, h.hexdigest()[:16]


def step(con, target, day):
    asked = []

    def fetch(s):
        asked.append(s)
        return FAKE

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = ac.snapshot_step(con, target, fetch, day, time.time(), lambda: True, "2099-01-01T00:00:00Z")
    return out, asked, buf.getvalue().strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    data = Path(a.data)
    ac.PAUSE_SEC = 0
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= bool(cond)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "us_analyst.db"
        shutil.copyfile(data / "us_analyst.db", db)
        con = sqlite3.connect(db)
        ac.apply_ddl(con)

        print("== A. run_log 와 표 대조 ==")
        held = dict(con.execute("SELECT date, COUNT(DISTINCT symbol) FROM eps_snapshot GROUP BY date"))
        log = {d: (o, f, st) for d, o, f, st in con.execute("SELECT date, snap_ok, snap_fail, started_utc FROM run_log")}
        diff = [(d, held[d], log.get(d)) for d in sorted(held) if d not in log or log[d][0] != held[d]]
        print(f"  스냅샷 {len(held)}일 · 종목 수 최소 {min(held.values())} · 최대 {max(held.values())} · run_log.snap_ok 와 다른 날 {len(diff)}일")
        for d, n, lg in diff:
            print(f"    {d}: 표 {n}종목 · run_log {lg[:2] if lg else '행 없음'}")
        low = [(d, held[d], log[d][0] + log[d][1]) for d in sorted(held)
               if d in log and (log[d][0] + log[d][1]) and held[d] / (log[d][0] + log[d][1]) < ac.SNAP_COMPLETE_MIN]
        print(f"  보유율 {ac.SNAP_COMPLETE_MIN:.0%} 미만(run_log 의 대상 수 기준): " + (" · ".join(f"{d} {n}/{t}={n / t:.3f}" for d, n, t in low) or "없음"))

        print("== B. 최신 세션 재실행(실제 대상) ==")
        oc = sqlite3.connect(f"file:{(data / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
        target, last = pick_universe(oc, ac.SNAP_TOP_N)
        oc.close()
        before = digest(con)
        out, asked, text = step(con, target, last)
        print(f"  세션 {last} · 대상 {len(target)} · 로그: {text}")
        check(f"요청 0회 · eps_snapshot 전체 0-diff({before[0]:,}행)", asked == [] and digest(con) == before)
        check(f"run_log 에 적을 값 {out['ok']}/{out['fail']} = 정본 run_log {log.get(last, ('-', '-'))[:2]} · started_utc 는 넘기지 않음(앞선 값 유지)",
              last in log and (out["ok"], out["fail"]) == log[last][:2] and out["snap_started"] is None)

        print("== C. 부분 수집일 이어받기 모의(20261113) ==")
        day = "20261113"
        prev = con.execute("SELECT MAX(date) FROM eps_snapshot WHERE date<?", (day,)).fetchone()[0]
        had = ac.snap_held(con, day)
        tgt = sorted(ac.snap_held(con, prev) | had)
        missing = [s for s in tgt if s not in had]
        others, mine = digest(con, "date<>?", (day,)), digest(con, "date=?", (day,))
        out, asked, text = step(con, tgt, day)
        print(f"  전 세션 {prev} · 대상 {len(tgt)} · 그날 보유 {len(had)} · 없는 종목 {len(missing)} · 로그: {text.splitlines()[0]}")
        check("없는 종목만 요청", asked == missing)
        ph = ",".join("?" * len(asked)) or "''"
        check(f"그날 이미 있던 {mine[0]:,}행 0-diff · 다른 날짜 {others[0]:,}행 0-diff",
              digest(con, f"date=? AND symbol NOT IN ({ph})", (day, *asked)) == mine and digest(con, "date<>?", (day,)) == others)
        check(f"run_log 에 적을 값 {out['ok']}/{out['fail']} = 대상 전부 보유", (out["ok"], out["fail"]) == (len(tgt), 0))
        st0 = log.get(day, (None, None, None))[2]
        check(f"started_utc: 앞선 값이 {'있어 유지(None 을 넘김)' if st0 else '없어(NULL) 이번 시각을 적는다'}",
              (out["snap_started"] is None) == bool(st0))
        out2, asked2, text2 = step(con, tgt, day)
        check("한 번 더 돌리면 건너뜀(요청 0회)", asked2 == [] and "이미 있음" in text2)
        con.close()

    print("== D. 수집 시각 열(v34) ==")
    for name, q in (("us_analyst.db run_log", "SELECT date, started_utc FROM run_log ORDER BY date DESC LIMIT 6"),
                    ("us_options.db snapshot_log", "SELECT date, started_utc FROM snapshot_log ORDER BY date DESC LIMIT 6")):
        c = sqlite3.connect(f"file:{(data / name.split()[0]).as_posix()}?mode=ro", uri=True)
        print(f"  {name}: " + " · ".join(f"{d} {s or 'NULL'}" for d, s in c.execute(q)))
        c.close()
    print("✅ 확인 통과" if ok else "❌ 확인 실패")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
