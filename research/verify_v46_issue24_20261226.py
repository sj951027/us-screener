"""
verify_v46_issue24_20261226.py — v46(이슈 #24) 오프라인 확인. 네트워크 0 · 정본은 읽기 전용으로만 연다(쓰는 표는 메모리 DB 에 옮겨 놓고 쓴다).

  --part A  분할일 행이 없는 분할: judge_idle → requeue_unadjusted 를 종전·새 코드로 돌려 달라지는 행을 센다.
            분할일 행이 있는 분할은 인접 비율·상태가 전부 같아야 한다. 두 번 돌려도 같아야 한다.
  --part B  process_queue 재생(가짜 응답 = 저장된 가격 + split_events 의 비율): 저장 가격 0-diff, 다르게 끝나는 종목은 A 의 것뿐.
  --part C  시총 순환: 정본의 날짜별 시세로 정상일(종전과 전 표 0-diff) · 12-16 실행 · 12-23 실행 · 휴장일 실행을 재생한다.
  --part D  분기 매출 성장: 종전 식과 새 식의 차이를 다시 센다.

사용:  git show <종전 커밋>:us_ohlcv_collector.py > <폴더>/ohlcv_old.py ;  git show <종전 커밋>:us_rotate_collector.py > <폴더>/rotate_old.py
       git show <종전 커밋>:research/us_bigwin_scan_20260916.py > <폴더>/bigwin_old.py
       python research/verify_v46_issue24_20261226.py --data <정본을 푼 폴더> --old <폴더> --part A|B|C|D
"""
import argparse
import ast
import contextlib
import datetime as dt
import importlib.util
import io
import math
import os
import sqlite3
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import us_ohlcv_collector as new  # noqa: E402
import us_rotate_collector as rot_new  # noqa: E402

FAILS = []
SMALL = ["split_events", "adjust_queue", "event_checked", "cliff_checked"]


def check(label, cond):
    print(f"  {'OK ' if cond else 'FAIL'} {label}")
    if not cond:
        FAILS.append(label)


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def ro(p):
    return f"file:{Path(p).as_posix()}?mode=ro"


def attach(data):
    """작은 표 4개는 메모리에 복사하고 daily_ohlcv 는 읽기 전용으로 붙인다 — 시세·점수 표에는 쓸 수 없다."""
    c = sqlite3.connect("file::memory:", uri=True)
    c.execute("ATTACH ? AS src", (ro(data / "us_ohlcv.db"),))
    for t in SMALL:
        c.execute(c.execute("SELECT sql FROM src.sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0])
        c.execute(f"INSERT INTO main.{t} SELECT * FROM src.{t}")
    c.commit()
    return c


def ev(c):
    return {(s, d): tuple(r) for s, d, *r in c.execute("SELECT * FROM split_events")}


def rows(c, t):
    return sorted(c.execute(f"SELECT * FROM {t}").fetchall(), key=repr)


def part_a(data, old):
    seed = sqlite3.connect(ro(data / "us_seed.db"), uri=True)
    listed = [s.replace(".", "-").replace("$", "-P") for (s,) in seed.execute("SELECT symbol FROM listing_daily WHERE date=(SELECT MAX(date) FROM listing_daily)")]
    m_old = load(old / "ohlcv_old.py", "ohlcv_old")
    now, cut = "2026-12-26T08:20:00Z", "2026-12-19T08:20:00Z"
    out = {}
    for name, m in (("종전", m_old), ("v46", new)):
        c = attach(data)
        n, k = m.judge_idle(c, now), m.requeue_unadjusted(c, listed, now[:19], cut)
        out[name] = (n, k, ev(c), rows(c, "adjust_queue"), c)
    c0 = attach(data)
    e0 = ev(c0)
    print(f"== A. 분할 {len(e0)}건 ==")
    for name in out:
        print(f"  {name}: 상태를 적은 행 {out[name][0]} · 큐 등록 {out[name][1]}종목")
    norow = {k for k in e0 if not c0.execute("SELECT 1 FROM daily_ohlcv WHERE symbol=? AND date=? AND adj_close>0", k).fetchone()}
    check(f"분할일 행이 있는 {len(e0) - len(norow)}건: 인접 비율이 종전과 같다",
          all(new._adjacent_ratio(c0, *k) == m_old._adjacent_ratio(c0, *k) for k in e0 if k not in norow))
    a, b = out["종전"][2], out["v46"][2]
    diff = sorted(k for k in e0 if a[k][2] != b[k][2])
    big = 0
    print(f"  분할일 행이 없는 분할 {len(norow)}건:")
    for k in sorted(norow):
        r = new._adjacent_ratio(c0, *k)
        step = r is not None and abs(math.log(r)) >= math.log(new.SPLIT_JUDGE_MIN)
        big += step
        print(f"    {k[0]:6s}{k[1]} 비율 {e0[k][0]} · 앞뒤 비율 {'—' if r is None else format(r, '.3f')} · {e0[k][2]} → {b[k][2]} · 상장 {'예' if k[0] in set(listed) else '아니오'}")
    print(f"  그중 {new.SPLIT_JUDGE_MIN}배 이상 단차 {big}건")
    check("상태가 달라진 것은 분할일 행이 없는 분할뿐", set(diff) <= norow)
    check("단차가 남은 것은 전부 unadjusted 가 됐다", all(b[k][2] == "unadjusted" for k in norow if new.step_left(c0, *k)))
    qa, qb = set(map(tuple, out["종전"][3])), set(map(tuple, out["v46"][3]))
    print(f"  큐에 늘어난 것: {sorted((r[0], r[1], r[2], r[4]) for r in qb - qa)}")
    check("기존 큐 행은 그대로 · 늘어난 종목은 상태가 달라진 분할뿐", qa <= qb and {r[0] for r in qb - qa} <= {s for s, _ in diff})
    c = out["v46"][4]
    check("event_checked · cliff_checked 0-diff", all(rows(c, t) == rows(c0, t) for t in ("event_checked", "cliff_checked")))
    check("한 번 더 돌려도 바뀌지 않는다", new.judge_idle(c, now) == 0 and new.requeue_unadjusted(c, listed, now[:19], cut) == 0 and ev(c) == b)


def part_b(data, old):
    src = sqlite3.connect(ro(data / "us_ohlcv.db"), uri=True)
    evs = src.execute("SELECT symbol, date, ratio FROM split_events").fetchall()
    sp = sorted({s for s, _, _ in evs})
    cliffs = [r for r in src.execute("SELECT symbol, detail FROM adjust_queue WHERE reason='cliff'") if r[0] not in sp]
    used = set(sp) | {s for s, _ in cliffs}
    divs = [r for r in src.execute("SELECT symbol, MAX(date) FROM event_checked WHERE kind='div' GROUP BY symbol ORDER BY symbol") if r[0] not in used][:60]
    px, frames = {}, {}
    for s in [*sp, *(c[0] for c in cliffs), *(d[0] for d in divs)]:
        px[s] = src.execute("SELECT * FROM daily_ohlcv WHERE symbol=? ORDER BY date", (s,)).fetchall()
        rt = {d: r for s2, d, r in evs if s2 == s and r}
        have = {r[1] for r in px[s]}
        # 분할일 행이 없는 분할은 야후처럼 '종가 NaN + Stock Splits 값' 행으로 돌려준다
        full = sorted([*(r[1:] for r in px[s]), *((d, *[float("nan")] * 6) for d in rt if d not in have)])
        df = pd.DataFrame([r[1:] for r in full], columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"], index=pd.to_datetime([r[0] for r in full]))
        df["Dividends"] = 0.0
        df["Stock Splits"] = [rt.get(r[0], 0.0) for r in full]
        frames[s] = df
    out = {}
    for name, m in (("old", load(old / "ohlcv_old.py", "ohlcv_old")), ("new", new)):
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
        with mock.patch.multiple(m, fetch_chunk=lambda syms, **k: pd.concat({s: frames[s] for s in syms}, axis=1), SLEEP_BETWEEN=0, utc_stamp=lambda: "U"), \
                mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(io.StringIO()):
            m.process_queue(c, cap=100000)
        out[name] = c
    a, b = out["old"], out["new"]
    print(f"== B. process_queue 재생 — split {len(sp)}종목 · cliff {len(cliffs)} · div {len(divs)} ==")
    pa, pb = (c.execute("SELECT * FROM daily_ohlcv ORDER BY symbol, date").fetchall() for c in (a, b))
    check(f"daily_ohlcv {len(pa):,}행 0-diff(종전 코드 대비 · 행 수 = 저장된 행 수)", pa == pb and len(pb) == sum(map(len, px.values())))
    check("cliff_checked 0-diff", rows(a, "cliff_checked") == rows(b, "cliff_checked"))
    norow = {(s, d) for s, d, _ in evs if d not in {r[1] for r in px[s]}}
    ea, eb = ev(a), ev(b)
    diff = {k for k in ea if ea[k] != eb[k]}
    print(f"  상태가 달라진 분할: {sorted((s, d, ea[(s, d)][2], eb[(s, d)][2]) for s, d in diff)}")
    check("상태가 달라진 것은 분할일 행이 없는 분할뿐", diff <= norow)
    left = {r[0] for r in b.execute("SELECT symbol FROM adjust_queue")} - {r[0] for r in a.execute("SELECT symbol FROM adjust_queue")}
    check("새로 큐에 남은 종목 = 새로 미반영으로 판정된 종목", left == {s for s, d in diff if eb[(s, d)][2] == "unadjusted"})
    ca, cb = set(rows(a, "event_checked")), set(rows(b, "event_checked"))
    check("event_checked 는 새로 남은 종목의 행만 빠진다", cb <= ca and {r[0] for r in ca - cb} == left)


def part_c(data, old):
    src = sqlite3.connect(ro(data / "us_ohlcv.db"), uri=True)
    rot_old = load(old / "rotate_old.py", "rotate_old")
    px = src.execute("SELECT * FROM daily_ohlcv WHERE date>='20261201' AND close>0").fetchall()
    close = {(r[0], r[1]): r[5] for r in px}

    def replay(m, session, keep, today, price_day):
        """keep(symbol, date) 인 시세만 있는 DB 에서 순환 1회. 시총 = 100주 × price_day 종가(그날 종가가 없으면 응답 없음)."""
        class D(dt.date):
            @classmethod
            def today(cls):
                return cls(*today)

        class Ticker:
            def __init__(self, s):
                p = close.get((s, price_day))
                self.fast_info = types.SimpleNamespace(market_cap=p and p * 100, shares=p and 100.0)
                self.info = {}
        ns = types.SimpleNamespace(date=D, datetime=dt.datetime, timedelta=dt.timedelta)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = Path(tmp) / "us_ohlcv.db"
            c = sqlite3.connect(db)
            c.execute(new.DDL[0])
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)", [r for r in px if keep(r[0], r[1])])
            for d in rot_new.DDL:
                c.execute(d)
            c.execute("INSERT INTO rotate_state VALUES ('pos', 1200)")
            c.commit()
            c.close()
            buf = io.StringIO()
            with mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)}), mock.patch.dict(os.environ, {"US_SESSION_DATE": session}), \
                    mock.patch.multiple(m, DATA_DIR=Path(tmp), SEED_DB=data / "us_seed.db", DB=db, dt=ns), mock.patch.object(m.time, "sleep", lambda s: None), \
                    mock.patch.object(sys, "argv", ["x"]), contextlib.redirect_stdout(buf):
                m.main()
            c = sqlite3.connect(db)
            res = {t: rows(c, t) for t in ("valuation_rotate", "rotate_state", "sector_cache")}
            c.close()
        return res, buf.getvalue()

    print("== C. 시총 순환 재생 ==")
    few = {s for s in sorted({s for s, d in close if d == "20261215"})[:40]}
    few22 = {s for s in sorted({s for s, d in close if d == "20261222"})[:110]}
    cases = [("정상일(12-19 실행 · 세션 12-18)", "20261218", lambda s, d: d <= "20261218", (2026, 12, 19), "20261218"),
             ("12-16 실행(세션 12-15 · 그날 시세 40행)", "20261215", lambda s, d: d < "20261215" or (d == "20261215" and s in few), (2026, 12, 16), "20261215"),
             ("12-23 실행(세션 12-22 · 그날 시세 110행)", "20261222", lambda s, d: d < "20261222" or (d == "20261222" and s in few22), (2026, 12, 23), "20261222"),
             ("휴장일 실행(세션 12-25 · 시세 최신일 12-24)", "20261225", lambda s, d: d <= "20261224", (2026, 12, 26), "20261224")]
    for i, (label, session, keep, today, pday) in enumerate(cases):
        (a, la), (b, lb) = (replay(m, session, keep, today, pday) for m in (rot_old, rot_new))
        labels = {k: sorted({r[1] for r in x["valuation_rotate"]}) for k, x in (("종전", a), ("v46", b))}
        print(f"  {label}: 종전 {len(a['valuation_rotate'])}행 {labels['종전']} · v46 {len(b['valuation_rotate'])}행 {labels['v46']}")
        if i == 0:
            check("정상일: valuation_rotate · rotate_state · sector_cache · 로그가 종전과 같다", a == b and la == lb and len(a["valuation_rotate"]) > 0)
        else:
            check("v46 은 저장 0행 · 순환 위치 그대로 · 이유 한 줄", not b["valuation_rotate"] and ("pos", 1200) in b["rotate_state"] and "시총 순환 생략" in lb)
        if i in (1, 2):
            check("종전 코드는 그 실행의 시총에 전날 라벨을 붙인다(결함 재현)", labels["종전"] != [session] and len(a["valuation_rotate"]) > 0)


def part_d(data, old):
    fc = sqlite3.connect(ro(data / "us_fundamentals.db"), uri=True)
    tags = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"]
    xb = pd.read_sql("SELECT cik, tag, end, val, fy, fp, form, filed, accn FROM xbrl_facts WHERE tag IN (?,?,?)", fc, params=tags)
    xb["filed8"], xb["end8"] = xb.filed.str.replace("-", "", regex=False), xb["end"].str.replace("-", "", regex=False)
    xb = xb.sort_values("filed8")

    def growth(path):
        fn = [n for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef) and n.name == "quarterly"]
        ns = {"xb": xb, "pd": pd, "np": np}
        exec(compile(ast.Module(body=fn, type_ignores=[]), str(path), "exec"), ns)
        q = ns["quarterly"](tags)
        p = q[["cik", "fy", "qn", "q"]].rename(columns={"q": "q_prev"})
        p["fy"] += 1
        q = q.merge(p, on=["cik", "fy", "qn"], how="left")
        q["rev_g"] = np.where(q.q_prev > 0, q.q / q.q_prev - 1, np.nan)
        return q
    a, b = growth(old / "bigwin_old.py"), growth(ROOT / "research" / "us_bigwin_scan_20260916.py")
    print("== D. 분기 매출 성장(공시일 2023-11-01 이후) ==")
    ga, gb = (x[np.isfinite(x.rev_g) & (x.filed8 >= "20231101")] for x in (a, b))
    m = ga.merge(gb, on=["cik", "fy", "qn"], how="outer", suffixes=("_o", "_n"), indicator=True)
    both = m[m._merge == "both"]
    d = (both.rev_g_o - both.rev_g_n).abs()
    print(f"  종전 {len(ga):,}행 · 새 식 {len(gb):,}행(새로 생김 {(m._merge == 'right_only').sum()} · 없어짐 {(m._merge == 'left_only').sum()}) · 회사 {ga.cik.nunique():,}")
    print(f"  1%p 넘게 다름 {(d > .01).sum()}행({(d > .01).mean():.2%}) · 회사 {both[d > .01].cik.nunique()} / 50%p 넘게 {(d > .5).sum()}행({(d > .5).mean():.2%})")
    na, nb = (x[(x.filed8 >= "20231101") & (x.q < 0)] for x in (a, b))
    print(f"  분기 매출이 음수인 행: 종전 {len(na)} → 새 식 {len(nb)}")
    bmi = b[(b.cik == 9092) & (b.fy == 2025) & (b.qn == 4)]
    check("BMI 2025 4분기: 종료일 20251231 · 220,706,000", bmi[["end8", "q"]].values.tolist() == [["20251231", 220706000.0]])


ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True, type=Path)
ap.add_argument("--old", required=True, type=Path)
ap.add_argument("--part", choices=list("ABCD"), required=True)
args = ap.parse_args()
{"A": part_a, "B": part_b, "C": part_c, "D": part_d}[args.part](args.data, args.old)
print("❌ 실패 " + str(len(FAILS)) if FAILS else "✅ 확인 통과")
sys.exit(1 if FAILS else 0)
