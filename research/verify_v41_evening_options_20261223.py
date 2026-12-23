"""
verify_v41_evening_options_20261223.py — v41(옵션 저녁 분리 수집) 오프라인 대조. 네트워크 0, 정본은 사본에서만 만진다.

  python research/verify_v41_evening_options_20261223.py --data <정본 DB 폴더(us_ohlcv.db · us_market.db · us_options.db)>

야후 대신 12-22 저녁 · 12-23 새벽에 저장한 실제 체인 6종목(research/optquote_probe/)을 대상 약 1,000종목에 돌려 가며 먹인다.
  ① 저녁 파일이 없을 때: v40 코드(4f58a8a)와 새 코드의 결과 0-diff — 호가 0 인 행사가의 IV 만 NULL 로 바뀌는지
  ② 저녁 → 합치기 → 새벽: 기존 행 0-diff · 두 번 합쳐도 같음 · 저녁 100%면 요청 0 · 70%면 나머지만 · us_integrity 통과
  ③ 저녁 파일 크기(정본이 하루에 얼마나 느는지)
"""
import argparse
import contextlib
import gzip
import importlib.util
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
PROBE = ROOT / "research" / "optquote_probe"
EVE, DAWN = PROBE / "20261223T010234Z_eve_tue_session.csv", PROBE / "20261223T082759Z_dawn_wed_after_tue_session.csv"
EXPS = ("2026-12-28", "2027-01-04", "2027-01-15", "2027-01-22", "2027-02-19", "2027-03-19")
fails = 0


def check(label, cond):
    global fails
    fails += not cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label}", flush=True)


def load(path):
    df = pd.read_csv(path)
    df["lastTradeDate"] = pd.to_datetime(df["lastTradeDate"], utc=True) - pd.Timedelta(days=1)   # 12-22 체결분을 정본의 최신 세션(12-21)에 맞춘다
    out = []
    for _, g in df.groupby("symbol"):
        out.append((float(g["spot"].iloc[0]), *(g[g.side == s].reset_index(drop=True) for s in ("call", "put"))))
    return out


def fake_yf(chains, order, limit=None):
    m = types.ModuleType("yfinance")
    idx, m.asked = {s: i for i, s in enumerate(order)}, set()

    class Ticker:
        def __init__(self, s):
            self.i, self.s = idx.get(s, 0), s
            self.options = EXPS if limit is None or self.i >= len(order) - limit else ()   # 못 받는 쪽은 목록 앞머리(실제 결손 모양)
            self.spot, self.c, self.p = chains[self.i % len(chains)]
            self.fast_info = {"lastPrice": self.spot}

        def option_chain(self, e):
            m.asked.add(self.s)
            return types.SimpleNamespace(calls=self.c, puts=self.p)
    m.Ticker = Ticker
    return m


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def go(mod, data, yf, day, argv=()):
    import us_calendar
    buf = io.StringIO()
    with mock.patch.multiple(mod, DATA_DIR=data, DB=data / "us_options.db", SLEEP_SEC=0, EMPTY_RETRY_PAUSE_SEC=0, et_today=lambda: day), \
            mock.patch.object(us_calendar, "last_complete_date", lambda: "99991231"), mock.patch.dict(sys.modules, {"yfinance": yf}), \
            mock.patch.object(sys, "argv", ["x", "--max-symbols", "1000", *argv]), contextlib.redirect_stdout(buf):
        mod.main()
    return buf.getvalue()


def table(db, t, where="1=1"):
    con = sqlite3.connect(db)
    r = con.execute(f"SELECT * FROM {t} WHERE {where} ORDER BY 1,2,3").fetchall()
    con.close()
    return r


def finish():
    print("✅ 전부 통과" if not fails else f"❌ {fails}건 실패")
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--part", choices=("1", "2"), help="① 만 / ②③ 만 — 둘을 동시에 돌려 시간을 줄일 때")
    args = ap.parse_args()
    src = Path(args.data)
    os.environ.pop("GITHUB_ENV", None)
    tmp = Path(tempfile.mkdtemp())
    old_py = tmp / "old_opt.py"
    old_py.write_bytes(subprocess.run(["git", "show", "4f58a8a:us_options_collector.py"], cwd=ROOT, capture_output=True, check=True).stdout)
    new, old = module("new_opt", ROOT / "us_options_collector.py"), module("old_opt", old_py)
    for m in (new, old):
        m.OHLCV_DB = src / "us_ohlcv.db"
    con = sqlite3.connect(f"file:{(src / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
    uni, day = new.pick_universe(con, 1000)
    con.close()
    for m in (new, old):   # 대상 고르기는 v41 이 바꾸지 않은 부분 — 한 번만 읽어 시간을 아낀다
        m.pick_universe = lambda _c, n, _d=day: ((uni if n == 1000 else uni[-n:]), _d)
    print(f"세션 {day} · 대상 {len(uni)}종목")
    base = tmp / "base.db"
    shutil.copy(src / "us_options.db", base)
    con = sqlite3.connect(base)     # 그 세션을 처음 받는 상태로 — 사본에서만 지운다
    con.execute("DELETE FROM option_daily WHERE date=?", (day,))
    con.execute("DELETE FROM snapshot_log WHERE date=?", (day,))
    con.commit()
    con.close()

    def fresh(name):
        d = tmp / name
        d.mkdir()
        shutil.copy(base, d / "us_options.db")
        return d

    past, chains = table(base, "option_daily"), {"저녁": load(EVE), "새벽": load(DAWN)}
    print("① 저녁 파일이 없을 때 — v40 대 v41")
    for lab, ch in chains.items() if args.part != "2" else ():
        a, b = fresh(f"old_{lab}"), fresh(f"new_{lab}")
        go(old, a, fake_yf(ch, uni), day)
        go(new, b, fake_yf(ch, uni), day, ["--merge-evening", str(tmp / "none.db")])
        ra, rb = table(a / "us_options.db", "option_daily"), table(b / "us_options.db", "option_daily")
        iv = (9, 10, 11)
        rest = [[v for i, v in enumerate(r) if i not in iv] for r in ra] == [[v for i, v in enumerate(r) if i not in iv] for r in rb]
        changed = [(x[i], y[i]) for x, y in zip(ra, rb) for i in iv if x[i] != y[i]]
        now = len(ra) - len(past)
        check(f"{lab} 체인: IV·스큐를 뺀 모든 열 0-diff ({len(ra):,}행, 이 세션 {now:,}행)", rest and now > 1500)
        check(f"{lab} 체인: 바뀐 IV·스큐 {len(changed):,}칸은 전부 NULL 로" + (" (0칸이어야 함)" if lab == "저녁" else ""),
              all(y is None for _, y in changed) and (lab == "새벽" or not changed))
        if lab == "새벽":
            check("새벽 체인: 이 세션의 IV 는 전부 NULL", all(r[9] is None and r[10] is None and r[11] is None for r in rb if r[0] == day))
        la, lb = (table(x / "us_options.db", "snapshot_log") for x in (a, b))
        check(f"{lab} 체인: snapshot_log 는 초·시작 시각만 다름", [r[:4] + r[5:7] for r in la] == [r[:4] + r[5:7] for r in lb])

    if args.part == "1":
        shutil.rmtree(tmp, ignore_errors=True)
        return finish()
    import us_integrity
    for frac, limit in (("100%", None), ("70%", int(len(uni) * 0.7))):
        print(f"② 저녁 {frac} → 새벽")
        d, ev = fresh(f"ev{frac[:-1]}"), tmp / f"evening{frac[:-1]}.db"
        out = go(new, d, fake_yf(chains["저녁"], uni, limit), day, ["--evening", str(ev)])
        print("    " + "\n    ".join(x for x in out.splitlines() if x.startswith(("💾", "   풋", "::"))))
        check("저녁 실행 동안 정본 0-diff", table(d / "us_options.db", "option_daily") == past)
        eve_rows, before = table(ev, "option_daily"), us_integrity.counts(d)
        yf = fake_yf(chains["새벽"], uni)
        out = go(new, d, yf, day, ["--merge-evening", str(ev)])
        got = table(d / "us_options.db", "option_daily")
        check(f"저녁에 받은 종목 {len({r[1] for r in eve_rows})}", len({r[1] for r in eve_rows}) == (limit or len(uni)))
        check(f"지난 세션 {len(past):,}행 0-diff", [r for r in got if r[0] != day] == past)
        have = {r[1] for r in eve_rows}
        check(f"저녁 {len(eve_rows):,}행이 그대로 들어감", [r for r in got if r[0] == day and r[1] in have] == eve_rows)
        want = set() if limit is None else set(uni) - have
        check(f"새벽에 요청한 종목 = 저녁에 없는 {len(want)}종목", yf.asked == want)
        n_done = table(d / "us_options.db", "snapshot_log", f"date='{day}'")[0][1:3]
        check(f"세션 기록 {n_done[1]}/{n_done[0]}", n_done == (len(uni), len(uni)))
        snap = {t: table(d / "us_options.db", t) for t in ("option_daily", "option_term", "snapshot_log")}
        go(new, d, fake_yf(chains["새벽"], uni), day, ["--merge-evening", str(ev)])
        check("한 번 더 돌려도 세 표 모두 0-diff", all(table(d / "us_options.db", t) == v for t, v in snap.items()))
        with contextlib.redirect_stdout(io.StringIO()):
            bad = us_integrity.quick_check(d)
        check("us_integrity: 손상 없음 · 행수 감소 없음", not bad and not us_integrity.shrunk(before, us_integrity.counts(d)))
    raw = (tmp / "evening100.db").stat().st_size
    print(f"③ 저녁 파일 한 세션 {len(table(tmp / 'evening100.db', 'option_term')):,}행: {raw / 1e6:.2f}MB · 압축 {len(gzip.compress((tmp / 'evening100.db').read_bytes(), 6)) / 1e6:.2f}MB (6종목 체인을 되풀이한 모의라 압축 크기는 실제보다 작다)")
    shutil.rmtree(tmp, ignore_errors=True)
    return finish()


if __name__ == "__main__":
    sys.exit(main())
