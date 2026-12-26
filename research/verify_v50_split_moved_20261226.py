# -*- coding: utf-8 -*-
"""
verify_v50_split_moved_20261226.py — v50(이슈 #17) 오프라인 확인. 네트워크 0 · 정본은 읽기 전용으로만 연다.

  --part A  정본 사본(파일 복사)에 v50 의 '표 만들기 → 큐 등록 단계'를 돌려 기존 표 전부를 해시로 대조한다. 달라져도 되는 것은 adjust_queue · split_events 의 상태 열 · 새 표 cliff_recheck 뿐.
  --part B  종전 코드(HEAD)와 v50 의 process_queue 를 같은 가짜 응답(= 저장된 값 + 저장된 비율)으로 재생: 저장 가격 0-diff, 다르게 끝난 분할은 옮겨 간 단차가 있는 것뿐.
  --part C  연구용 복원 헬퍼: 고치는 종목 전부를 구본(2026-07-12) 종가 ÷ (그 뒤 분할 비율의 곱)과 견준다. 저장 이력이 이미 맞는 종목(고치지 않은 것 포함)을 망가뜨리지 않는지도 본다.

사용:  git show <종전 커밋>:us_ohlcv_collector.py > <폴더>/ohlcv_old.py
       python research/verify_v50_split_moved_20261226.py --data <정본을 푼 폴더> --old <폴더> --part A|B|C [--july <구본 us_ohlcv.db>]
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import math
import shutil
import sqlite3
import statistics
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import us_ohlcv_collector as new  # noqa: E402

FAILS = []
NOW, UTC, CUT = "2026-12-28T08:20:00", "2026-12-28T08:20:00Z", "2026-12-21T08:20:00Z"
SEAL_CUT = "2026-11-28T08:20:00Z"


def check(label, cond):
    print(f"  {'OK ' if cond else 'FAIL'} {label}")
    if not cond:
        FAILS.append(label)


def ro(p):
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True, check_same_thread=False)


def load_old(folder):
    spec = importlib.util.spec_from_file_location("ohlcv_old", Path(folder) / "ohlcv_old.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["ohlcv_old"] = m
    spec.loader.exec_module(m)
    return m


def listed(data):
    with mock.patch.object(new, "SEED_DB", data / "us_seed.db"):
        return new.load_symbols()


def digest(job):
    """(파일, 표, rowid 구간)의 (행 수, 해시). 사본은 파일을 그대로 복사한 것이라 rowid 도 같아야 한다 — 정렬 없이 저장 순서대로 훑는다."""
    path, table, lo, hi = job
    con = ro(path)
    h, n = hashlib.sha256(), 0
    cur = con.execute(f"SELECT rowid, * FROM {table} WHERE rowid >= ? AND rowid < ?", (lo, hi))
    while rows := cur.fetchmany(20000):
        h.update(repr(rows).encode())
        n += len(rows)
    con.close()
    return n, h.hexdigest()


def digest_jobs(path, tables, parts=6):
    con = ro(path)
    out = []
    for t in tables:
        top = (con.execute(f"SELECT MAX(rowid) FROM {t}").fetchone()[0] or 0) + 1
        k = parts if top > 500_000 else 1
        out += [(str(path), t, top * i // k if i else -(2 ** 62), top * (i + 1) // k if i < k - 1 else 2 ** 62) for i in range(k)]
    return out


def part_a(data, old):
    src = data / "us_ohlcv.db"
    c0 = ro(src)
    tables = [t for (t,) in c0.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    schema0 = dict(c0.execute("SELECT name, sql FROM sqlite_master WHERE type='table'"))
    syms = listed(data)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "us_ohlcv.db"
        shutil.copyfile(src, db)
        db.chmod(0o644)
        con = sqlite3.connect(db)
        for d in new.DDL:
            con.execute(d)
        q0, e0 = con.execute("SELECT * FROM adjust_queue").fetchall(), {r[:2]: r[2:] for r in con.execute("SELECT * FROM split_events")}
        mig = new.migrate_legacy_splits(con, NOW, UTC)
        cl = new.scan_cliffs(con)
        by = {}
        for s, d, _ in cl:
            by.setdefault(s, []).append(d)
        for s, ds in by.items():
            con.execute("INSERT OR IGNORE INTO adjust_queue VALUES (?,?,?,?,0)", (s, "cliff", ",".join(sorted(ds)), NOW))
        n_idle = new.judge_idle(con, UTC)
        n_un, n_leg = new.requeue_unadjusted(con, syms, NOW, CUT), new.requeue_legacy(con, syms, NOW)
        n_seal = new.requeue_sealed(con, syms, NOW, UTC, SEAL_CUT)
        con.commit()
        e1 = {r[:2]: r[2:] for r in con.execute("SELECT * FROM split_events")}
        q1 = con.execute("SELECT * FROM adjust_queue").fetchall()
        n_re = con.execute("SELECT COUNT(*) FROM cliff_recheck").fetchone()[0]
        schema1 = dict(con.execute("SELECT name, sql FROM sqlite_master WHERE type='table'"))
        first = (con.execute("SELECT * FROM split_events ORDER BY 1,2").fetchall(), sorted(q1))
        new.judge_idle(con, UTC), new.requeue_unadjusted(con, syms, NOW, CUT)
        check("같은 실행 안에서 판정을 다시 불러도 같다", first == (con.execute("SELECT * FROM split_events ORDER BY 1,2").fetchall(), sorted(con.execute("SELECT * FROM adjust_queue").fetchall())))
        con.close()
        same = [t for t in tables if t not in ("adjust_queue", "split_events")]
        jobs = digest_jobs(src, same)   # 구간은 원본에서 정하고 마지막 구간은 끝을 열어 둔다(사본에만 있는 행도 잡힌다)
        with ProcessPoolExecutor(6) as ex:
            res = list(ex.map(digest, jobs + [(str(db), *j[1:]) for j in jobs]))
        for t in same:
            ix = [i for i, j in enumerate(jobs) if j[1] == t]
            check(f"{t}: {sum(res[i][0] for i in ix):,}행 0-diff", all(res[i] == res[i + len(jobs)] for i in ix))
    check("기존 표의 정의 그대로 · 새 표는 cliff_recheck 하나", all(schema1[t] == schema0[t] for t in tables) and set(schema1) - set(schema0) == {"cliff_recheck"})
    check("split_events: 행 수 · 비율 · 처음 본 시각 그대로(바뀌는 것은 상태 · 판정 시각)", set(e0) == set(e1) and all(e0[k][:2] == e1[k][:2] and e0[k][3] == e1[k][3] for k in e0))
    diff = {k: (e0[k][2], e1[k][2]) for k in e0 if e0[k][2] != e1[k][2]}
    print(f"  옮기기 {mig} · 상태가 바뀐 분할 {len(diff)}(judge_idle {n_idle}): {sorted((*k, *v) for k, v in diff.items())}")
    c = ro(src)
    check("상태가 바뀐 분할은 전부 옮겨 간 단차가 있고 adjusted → unadjusted", all(v == ("adjusted", "unadjusted") and new.moved_step(c, *k, e0[k][0]) for k, v in diff.items()))
    check("adjust_queue: 기존 행 그대로", set(q0) <= set(q1))
    print(f"  첫 실행 큐: {len(q0)} → {len(q1)}종목 · 새 절벽 {len(cl)}건/{len(by)}종목 · 미반영 재확인 {n_un} · legacy 비율 채우기 {n_leg} · 봉인 재확인 {n_seal} · 봉인 대상 {n_re}건 · 사유 {dict(Counter(r[1] for r in q1))}")
    left_leg = c.execute("SELECT COUNT(DISTINCT symbol) FROM split_events WHERE ratio IS NULL AND status='legacy' AND symbol IN (%s)" % ",".join("?" * len(syms)), syms).fetchone()[0]
    print(f"  legacy 비율 채우기 대상 상장 종목 {left_leg} → 약 {math.ceil(left_leg / new.LEGACY_FILL_CAP)}회 실행에 끝남")
    check(f"한 번에 처리할 수 있는 양(상한 {new.REPAIR_CAP}종목 안)", len(q1) <= new.REPAIR_CAP)


def part_b(data, old_dir):
    old, src = load_old(old_dir), ro(data / "us_ohlcv.db")
    evs = src.execute("SELECT symbol, date, ratio FROM split_events").fetchall()
    sp = sorted({s for s, _, _ in evs})
    cliffs = [(s, d) for s, d in src.execute("SELECT symbol, detail FROM adjust_queue WHERE reason='cliff'") if s not in sp]
    sealed = {}
    for s, d in src.execute("SELECT symbol, date FROM cliff_checked ORDER BY symbol, date"):
        if s not in sp and new.cliff_still(src, s, d) and (s in sealed or len(sealed) < 40):
            sealed.setdefault(s, []).append(d)
    cliffs += [(s, ",".join(ds)) for s, ds in sealed.items() if s not in {c[0] for c in cliffs}]
    used = set(sp) | {s for s, _ in cliffs}
    divs = [r for r in src.execute("SELECT symbol, MAX(date) FROM event_checked WHERE kind='div' GROUP BY symbol ORDER BY symbol") if r[0] not in used][:60]
    px, frames = {}, {}
    for s in [*sp, *(c[0] for c in cliffs), *(d[0] for d in divs)]:
        px[s] = src.execute("SELECT * FROM daily_ohlcv WHERE symbol=? ORDER BY date", (s,)).fetchall()
        rt = {d: r for s2, d, r in evs if s2 == s and r}
        have = {r[1] for r in px[s]}
        full = sorted([*(r[1:] for r in px[s]), *((d, *[float("nan")] * 6) for d in rt if d not in have)])   # 분할일 행이 없으면 야후처럼 '종가 NaN + 비율'
        df = pd.DataFrame([r[1:] for r in full], columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"], index=pd.to_datetime([r[0] for r in full]))
        df["Dividends"], df["Stock Splits"] = 0.0, [rt.get(r[0], 0.0) for r in full]
        frames[s] = df
    out = {}
    for name, m in (("old", old), ("new", new)):
        c = sqlite3.connect(":memory:")
        for d in m.DDL:
            c.execute(d)
        for r in px.values():
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)", r)
        c.executemany("INSERT INTO split_events (symbol, date, ratio, status) VALUES (?,?,?,'pending')", evs)
        for s in sp:
            c.execute("INSERT INTO adjust_queue VALUES (?,'split',?,'t',0)", (s, ",".join(sorted(d for s2, d, _ in evs if s2 == s))))
        c.executemany("INSERT INTO adjust_queue VALUES (?,'cliff',?,'t',0)", cliffs)
        c.executemany("INSERT INTO adjust_queue VALUES (?,'div',?,'t',0)", divs)
        buf = io.StringIO()
        with mock.patch.multiple(m, fetch_chunk=lambda syms, **k: pd.concat({s: frames[s] for s in syms}, axis=1), SLEEP_BETWEEN=0, utc_stamp=lambda: "U", QUEUE_BUDGET_S=10 ** 6), \
                mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(buf):
            m.process_queue(c, cap=100000)
        out[name] = (c, buf.getvalue())
    (a, _), (b, log) = out["old"], out["new"]
    rows = lambda c, t: c.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall()
    print(f"  재생: split {len(sp)}종목 · cliff {len(cliffs)} · div {len(divs)}")
    stored = [r for s in sorted(px) for r in px[s]]
    check(f"daily_ohlcv {len(stored):,}행 0-diff(종전 코드 대비 · 저장값 대비)", rows(a, "daily_ohlcv") == rows(b, "daily_ohlcv") == stored)
    ea, eb = ({(s, d): st for s, d, st in c.execute("SELECT symbol, date, status FROM split_events")} for c in (a, b))
    diff = {k: (ea[k], eb[k]) for k in ea if ea[k] != eb[k]}
    ratio = {(s, d): r for s, d, r in evs}
    print(f"  상태가 달라진 분할 {len(diff)}: {sorted((*k, *v) for k, v in diff.items())}")
    check("상태가 달라진 것은 옮겨 간 단차가 있는 분할뿐(adjusted → unadjusted)", all(v == ("adjusted", "unadjusted") and new.moved_step(src, *k, ratio[k]) for k, v in diff.items()))
    left = {r[0] for r in rows(b, "adjust_queue")} - {r[0] for r in rows(a, "adjust_queue")}
    check("큐에 더 남은 종목 = 그 종목들", left == {s for s, _ in diff} - {r[0] for r in rows(a, "adjust_queue")})
    lost = set(rows(a, "event_checked")) - set(rows(b, "event_checked"))
    check("event_checked: 더 적힌 것 없음 · 빠진 것은 그 종목들뿐", set(rows(b, "event_checked")) <= set(rows(a, "event_checked")) and {r[0] for r in lost} == left)
    check("cliff_checked 0-diff", rows(a, "cliff_checked") == rows(b, "cliff_checked"))
    print("  로그 예: " + " | ".join(x.strip() for x in log.splitlines() if "앞 이력이 옛 기준" in x)[:400])


def part_c(data, july):
    """기대값 = 구본 종가 ÷ (구본에 아직 없던 분할의 비율 곱). 구본에 그 분할이 이미 반영됐는지는 분할일이 구본 마지막 날보다 뒤인지로 본다."""
    import us_split_restore as rs
    con, old = ro(data / "us_ohlcv.db"), ro(july)
    end = old.execute("SELECT MAX(date) FROM daily_ohlcv").fetchone()[0]
    bad = rs.residual_symbols(con)
    fixed = {s: f for s, (f, _) in bad.items() if f}
    print(f"  단차가 남은 종목 {len(bad)}: 고치는 종목 {len(fixed)}(단차 {sum(map(len, fixed.values()))}건) · 고치지 않고 알리는 단차가 있는 종목 {sum(bool(u) for _, u in bad.values())}")
    known = {("CPOP", "20260713")}   # 구본(일요일 07-12 수집)이 월요일 07-13 분할을 이미 반영해 받았다(정본 ÷ 구본이 15배 · 150배가 아니다)
    wrong, broke, skip, missed, n = [], [], [], [], 0
    judged = [s for (s,) in con.execute("SELECT DISTINCT symbol FROM split_events WHERE ratio IS NOT NULL ORDER BY 1")]
    for s in judged:
        o = dict(old.execute("SELECT date, close FROM daily_ohlcv WHERE symbol=? AND close>0", (s,)))
        raw = pd.read_sql_query("SELECT date, close FROM daily_ohlcv WHERE symbol=? AND adj_close>0 ORDER BY date", con, params=(s,))
        k = math.prod(1.0 / r for d, r in con.execute("SELECT date, ratio FROM split_events WHERE symbol=? AND date>? AND ratio IS NOT NULL", (s, end)) if (s, d) not in known)
        df = rs.restored(con, s)[0]
        cmp = [(d, a / (o[d] * k), b / (o[d] * k)) for d, a, b in zip(raw.date, raw.close, df.close) if d in o]
        if not cmp or any(x[1] <= end and x[1] in o for x in fixed.get(s, []) if x[1] != "20260102"):
            if s in fixed:
                skip.append(s)   # 구본에 없거나, 단차가 구본 때부터 있어 구본이 정답지가 아니다
            continue
        n += 1
        off = lambda i: max(abs(math.log(c[i])) for c in cmp)
        if s in fixed:
            print(f"    {s}: {fixed[s]} — 저장값/기대 {min(c[1] for c in cmp):.4f}~{max(c[1] for c in cmp):.4f} → 복원값/기대 {min(c[2] for c in cmp):.4f}~{max(c[2] for c in cmp):.4f}")
            if statistics.median(abs(math.log(c[2])) for c in cmp) > 0.01 or off(2) > 0.02:
                wrong.append(s)
        else:
            if any(a != b for _, a, b in cmp):
                broke.append(s)
            if off(1) > math.log(1.4):   # 비율을 아는 분할이 있는데 저장 이력 어딘가가 기대와 1.4배 넘게 다르다
                missed.append((s, round(min(c[1] for c in cmp), 4), round(max(c[1] for c in cmp), 4), [r[0] for r in con.execute("SELECT status FROM split_events WHERE symbol=? AND date>?", (s, end))]))
    print(f"  구본과 견준 종목 {n} · 고쳤지만 견줄 수 없는 종목 {skip}")
    print(f"  고치지 않았는데 구본 기대값과 다른 종목 {len(missed)}(저장값/기대 최소 · 최대, 구본 뒤 분할의 상태): {missed}")
    check("고친 종목은 전부 구본 기대값과 맞는다(중앙 1% · 최대 2%)", not wrong and len(fixed) > len(skip))
    check("고치지 않은 종목의 값은 저장값 그대로", not broke)
    doubt = {s: u for s, (f, u) in bad.items() if s in ("GCTK", "SMX", "MGN", "PPCB")}
    check("이미 맞는 GCTK · SMX · MGN · PPCB 는 고치지 않는다", not any(s in fixed for s in doubt))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--old", default="")
    ap.add_argument("--july", default="")
    ap.add_argument("--part", required=True, choices="ABC")
    g = ap.parse_args()
    print(f"== {g.part} ==")
    {"A": lambda: part_a(g.data, g.old), "B": lambda: part_b(g.data, g.old), "C": lambda: part_c(g.data, g.july)}[g.part]()
    print("❌ 실패 " + str(FAILS) if FAILS else "✅ 통과")
    sys.exit(bool(FAILS))
