"""
verify_v42_split_judge_20261224.py — v42(이슈 #17: 비율 없는 분할 · 두 번 조정된 이력) 오프라인 확인. 네트워크 0 · 정본 무수정(사본에만 쓴다).

  --part A  정본 사본에서 실행 순서 그대로 judge_idle → requeue_unadjusted 를 종전 코드와 새 코드로 각각 돌린다.
            기존 표는 0-diff, 달라지는 것은 split_events 의 상태(되돌린 행)와 adjust_queue 에 늘어난 종목뿐이어야 한다.
  --part B  process_queue 를 종전·새 코드로 각각 돌린다(가짜 응답 = 저장된 가격 + split_events 의 비율). 대상은 분할 이력이 있는 전 종목
            (split 사유)과 지금 대기 중인 절벽, 배당 사유 표본. 저장 가격은 완전히 같고, 다르게 끝나는 종목은 A 에서 되돌린 것뿐이어야 한다.

사용:  git show <종전 커밋>:us_ohlcv_collector.py > <폴더>/ohlcv_old.py
       python research/verify_v42_split_judge_20261224.py --data <us_ohlcv.db · us_seed.db 폴더> --old <폴더>/ohlcv_old.py --part A|B
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import us_ohlcv_collector as new  # noqa: E402

FAILS = []


def check(label, cond):
    print(f"  {'OK ' if cond else 'FAIL'} {label}")
    if not cond:
        FAILS.append(label)


def load_old(path):
    spec = importlib.util.spec_from_file_location("ohlcv_old", path)
    m = importlib.util.module_from_spec(spec)
    sys.modules["ohlcv_old"] = m
    spec.loader.exec_module(m)
    return m


def digest(con, table):
    info = con.execute(f"PRAGMA table_info({table})").fetchall()
    order = ", ".join(r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]) or "rowid"
    h, n = hashlib.sha256(), 0
    for row in con.execute(f"SELECT * FROM {table} ORDER BY {order}"):
        h.update(repr(row).encode())
        n += 1
    return n, h.hexdigest()[:16]


def ev(con):
    return {(s, d): r for s, d, *r in con.execute("SELECT * FROM split_events")}


def part_a(data, old):
    seed = sqlite3.connect(f"file:{(data / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    listed = [s for (s,) in seed.execute("SELECT symbol FROM listing_daily WHERE date=(SELECT MAX(date) FROM listing_daily)")]
    cutoff = "2026-12-17T00:00:00Z"   # 실행 시각 − 7일
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "us_ohlcv.db"
        shutil.copyfile(data / "us_ohlcv.db", db)
        con = sqlite3.connect(db)
        tables = [t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                  if t not in ("split_events", "adjust_queue")]
        before = {t: digest(con, t) for t in tables}
        e0 = ev(con)
        q0 = set(con.execute("SELECT * FROM adjust_queue"))
        res = {}
        for name, m in (("종전", old), ("v42", new)):   # 종전은 되감고, v42 는 남긴다
            n = m.judge_idle(con, "2026-12-24T12:00:00Z")
            k = m.requeue_unadjusted(con, listed, "2026-12-24T12:00:00", cutoff)
            res[name] = (n, k, ev(con), set(con.execute("SELECT * FROM adjust_queue")))
            con.rollback() if name == "종전" else con.commit()
        print("== A. judge_idle → requeue_unadjusted ==")
        for name, (n, k, e, q) in res.items():
            print(f"  {name}: 다시 판정 {n} · 큐 등록 {k}")
        flips = {key: (e0[key], r) for key, r in res["v42"][2].items() if r != res["종전"][2][key]}
        for (s, d), (a, b) in sorted(flips.items()):
            r = new._adjacent_ratio(con, s, d)
            print(f"    {s}@{d} 인접 비율 {r:.3f} · 비율 {a[0]} · {a[2]} → {b[2]} · 상장 {'예' if s in set(listed) else '아니오'}")
        check("되돌린 행은 비율·처음 본 시각·시도 수가 그대로(상태와 확인 시각만 바뀜)",
              all(a[0] == b[0] and a[1] == b[1] and a[3] == b[3] and b[2] == "unadjusted" and b[4] is None for a, b in flips.values()))
        add = res["v42"][3] - res["종전"][3]
        print(f"  큐에 새로 들어간 것: {sorted((r[0], r[1], r[2], r[4]) for r in add)}")
        check("기존 큐 행은 그대로 · 늘어난 종목은 되돌린 종목뿐", q0 <= res["v42"][3] and {r[0] for r in add} <= {s for s, _ in flips})
        check("알려진 5건(SNTI · YFOR · GNS · LRHC · MGN)이 전부 들어 있다",
              {("SNTI", "20261119"), ("YFOR", "20261119"), ("GNS", "20261120"), ("LRHC", "20260908"), ("MGN", "20260908")} <= set(flips))
        for t in tables:
            check(f"{t}: {before[t][0]:,}행 0-diff", before[t] == digest(con, t))
        con.close()


def part_b(data, old):
    import pandas as pd
    src = sqlite3.connect(f"file:{(data / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
    evs = src.execute("SELECT symbol, date, ratio FROM split_events").fetchall()
    sp = sorted({s for s, _, _ in evs})
    cliffs = [r for r in src.execute("SELECT symbol, detail FROM adjust_queue WHERE reason='cliff'") if r[0] not in sp]
    used = set(sp) | {s for s, _ in cliffs}
    divs = [r for r in src.execute("SELECT symbol, MAX(date) FROM event_checked WHERE kind='div' GROUP BY symbol ORDER BY symbol") if r[0] not in used][:60]
    px, frames = {}, {}
    for s in [*sp, *(c[0] for c in cliffs), *(d[0] for d in divs)]:
        px[s] = src.execute("SELECT * FROM daily_ohlcv WHERE symbol=? ORDER BY date", (s,)).fetchall()
        rt = {d: r for s2, d, r in evs if s2 == s and r}
        df = pd.DataFrame([r[2:] for r in px[s]], columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"],
                          index=pd.to_datetime([r[1] for r in px[s]]))
        df["Dividends"] = 0.0
        df["Stock Splits"] = [rt.get(r[1], 0.0) for r in px[s]]
        frames[s] = df
    out = {}
    for name, m in (("old", old), ("new", new)):
        c = sqlite3.connect(":memory:")
        for d in m.DDL:
            c.execute(d)
        for rows in px.values():
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)", rows)
        for s, d, r in evs:
            c.execute("INSERT INTO split_events (symbol, date, ratio, status) VALUES (?,?,?,'pending')", (s, d, r))
        for s in sp:
            c.execute("INSERT INTO adjust_queue VALUES (?,'split',?,'t',0)", (s, ",".join(sorted(d for s2, d, _ in evs if s2 == s))))
        c.executemany("INSERT INTO adjust_queue VALUES (?,'cliff',?,'t',0)", cliffs)
        c.executemany("INSERT INTO adjust_queue VALUES (?,'div',?,'t',0)", divs)
        with mock.patch.multiple(m, fetch_chunk=lambda syms, **k: pd.concat({s: frames[s] for s in syms}, axis=1), SLEEP_BETWEEN=0, utc_stamp=lambda: "U"), \
                mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(io.StringIO()):
            m.process_queue(c, cap=100000)
        out[name] = c
    print(f"== B. process_queue 재생 — split {len(sp)}종목 · cliff {len(cliffs)} · div {len(divs)} ==")
    a, b = out["old"], out["new"]
    check(f"daily_ohlcv {digest(a, 'daily_ohlcv')[0]:,}행 0-diff(종전 코드 대비)", digest(a, "daily_ohlcv") == digest(b, "daily_ohlcv"))
    check("재생이 저장 가격을 바꾸지 않았다(가짜 응답 = 저장값)", digest(b, "daily_ohlcv")[0] == sum(len(v) for v in px.values()))
    check("cliff_checked 0-diff", digest(a, "cliff_checked") == digest(b, "cliff_checked"))
    qa, qb = (set(x.execute("SELECT symbol, reason, detail, attempts FROM adjust_queue")) for x in (a, b))
    ea, eb = ev(a), ev(b)
    diff = sorted(k for k in ea if ea[k] != eb[k])
    print(f"  미완료로 큐에 남은 종목: 종전 {len(qa)} · v42 {len(qb)} · 새로 남은 것 {sorted(r[0] for r in qb - qa)}")
    print(f"  상태가 달라진 분할: {[(s, d, ea[(s, d)][2], eb[(s, d)][2]) for s, d in diff]}")
    check("종전에 남던 종목은 v42 에서도 남는다", {r[0] for r in qa} <= {r[0] for r in qb})
    check("새로 남은 종목 = 상태가 달라진 분할의 종목", {r[0] for r in qb - qa} == {s for s, _ in diff})
    ca, cb = (set(x.execute("SELECT * FROM event_checked")) for x in (a, b))
    check("event_checked 는 새로 남은 종목의 행만 빠진다", cb <= ca and {r[0] for r in ca - cb} == {r[0] for r in qb - qa})


ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True)
ap.add_argument("--old", required=True)
ap.add_argument("--part", choices=["A", "B"], required=True)
args = ap.parse_args()
(part_a if args.part == "A" else part_b)(Path(args.data), load_old(args.old))
print("❌ 실패 " + str(len(FAILS)) if FAILS else "✅ 확인 통과")
sys.exit(1 if FAILS else 0)
