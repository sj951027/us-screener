# -*- coding: utf-8 -*-
"""알림 0-diff — us_notify_test.build_message() 원본과 '배지 줄을 붙인 사본'을 같은 자료로 돌려 문구를 바이트로 견준다. 네트워크 0 · 전송 0 · 운영 파일 무변경.
사용: python m03_zero_diff.py <정본 사본 폴더> <버리는 작업 폴더> <재생한 us_events.db(m02 의 결과)> [full]   → out_zero_diff.txt
기본은 실제 시세에서 종목만 약 500개로 줄인 DB 로 다섯 경우를 돈다. full = 전체 DB 로 baseline_only 한 경우(화면 출력만, 약 1분)."""
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC, WORK, LEDGER = map(Path, sys.argv[1:4])
FULL = sys.argv[4:] == ["full"]
NEWS_DAY = "20260814"                       # 재생 구간에서 NT 와 424B5 소식이 함께 있던 세션
MARK = '    lines += ["", "⚠️ <b>매수신호 아님</b>'
HOOK = '''    try:   # 지뢰 공시 배지(관측) — 원장이 없거나 깨졌으면 줄이 0개
        import draft_mine_badges as M
        rk = {s: r for r, s in enumerate(score.index, 1)}
        mine = M.lines(M.load(DATA_DIR / "us_events.db", rk, os.environ.get("US_SESSION_DATE", "").strip() or None), rk)
        lines += [""] + mine if mine else []
    except Exception as e:
        print(f"::warning::지뢰 배지 실패(비치명): {e}")
'''
GET = "import sys, us_notify_test as N; m = N.build_message()[0]; sys.stdout.flush(); sys.stdout.buffer.write(b'@@' + m.encode() + b'@@')"      # 로그와 섞이지 않게 문구만 떼어 낸다


def small(dst):
    """실제 시세에서 종목 약 500개만 옮긴 us_ohlcv.db — 순위 · 완전성 판정이 실제로 돌 만큼은 남긴다."""
    led = sqlite3.connect(f"file:{LEDGER.as_posix()}?mode=ro", uri=True)
    named = {t for (x,) in led.execute("SELECT DISTINCT tickers FROM event_ledger WHERE event_type IN ('LATE','OFFER') AND tickers IS NOT NULL") for t in x.split(",")}
    led.close()
    con = sqlite3.connect(dst)
    src = sqlite3.connect(f"file:{(SRC / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
    top = [x for (x,) in src.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=(SELECT MAX(date) FROM score_daily) ORDER BY rank")]
    pick = sorted(set(top[::12]) | set([x for x in top if x in named][:250]))
    con.execute("PRAGMA synchronous=OFF")
    for t, where in (("daily_ohlcv", "symbol=? AND date>='20251101'"), ("score_daily", "symbol=?")):
        con.execute(src.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0])
        n = len(src.execute(f"PRAGMA table_info({t})").fetchall())
        for x in pick:
            con.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * n)})", src.execute(f"SELECT * FROM {t} WHERE {where}", (x,)))
    con.commit()
    con.close()
    src.close()


def cut(path, session):
    """원장을 그 세션의 실행까지만 남긴다(None = 첫 실행만)."""
    con = sqlite3.connect(path)
    last = con.execute("SELECT MIN(run_id) FROM ledger_run WHERE ? IS NULL OR session_date=?", (session, session)).fetchone()[0]
    for t in ("event_ledger", "ledger_run", "ledger_change", "ledger_run_step", "ledger_cik"):
        con.execute(f"DROP TRIGGER {t}_no_delete")
        con.execute(f"DELETE FROM {t} WHERE run_id>?", (last,))
    con.commit()
    got = con.execute("SELECT session_date FROM ledger_run ORDER BY run_id DESC LIMIT 1").fetchone()[0]
    con.close()
    return got


def case(name):
    d = WORK / ("full_" * FULL + name)
    shutil.rmtree(d, ignore_errors=True)
    (d / "data").mkdir(parents=True)
    for p in SRC.glob("*.db") if FULL else [WORK / "small" / "us_ohlcv.db"]:
        (d / "data" / p.name).hardlink_to(p)                # 알림 코드는 mode=ro 로만 연다
    ev, session = d / "data" / "us_events.db", "20261224"
    if name != "absent":
        shutil.copyfile(LEDGER, ev)
        if name != "stale":
            session = cut(ev, None if name == "baseline_only" else NEWS_DAY)      # baseline_only = 12-30 첫 실행 뒤의 모습
    if name == "broken":
        b = ev.read_bytes()
        ev.write_bytes(b[: len(b) // 3])
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ENV", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")} | {"US_DATA_DIR": str(d / "data"), "US_SESSION_DATE": session, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    res = []
    for kind in ("old", "new"):
        app = d / kind
        app.mkdir()
        for f in ROOT.glob("us_*.py"):
            shutil.copyfile(f, app / f.name)
        if kind == "new":
            shutil.copyfile(HERE / "draft_mine_badges.py", app / "draft_mine_badges.py")
            t = (app / "us_notify_test.py").read_text(encoding="utf-8")
            assert t.count(MARK) == 1
            (app / "us_notify_test.py").write_text(t.replace(MARK, HOOK + MARK), encoding="utf-8")
        r = subprocess.run([sys.executable, "-c", GET], cwd=app, env=env, capture_output=True)
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-1500:]
        res.append(r.stdout.split(b"@@", 1)[1].decode("utf-8"))
    return name, res


if __name__ == "__main__":
    stat = lambda: {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in SRC.iterdir()}
    code = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in ROOT.glob("us_*.py")}
    before, ok = (stat(), code()), True
    if not FULL:
        shutil.rmtree(WORK / "small", ignore_errors=True)
        (WORK / "small").mkdir(parents=True)
        small(WORK / "small" / "us_ohlcv.db")
    with open(os.devnull if FULL else HERE / "out_zero_diff.txt", "w", encoding="utf-8", newline="\n") as fh, ThreadPoolExecutor(5) as ex:
        say = lambda *a: (print(*a), print(*a, file=fh))
        for name, (a, b) in ex.map(case, ("baseline_only",) if FULL else ("absent", "broken", "baseline_only", "stale", "live")):
            plain = lambda s: re.sub(r"<[^>]+>", "", s)
            added = [x for x in b.split("\n") if x not in a.split("\n")]
            say(f"{name:14s} 종전 {len(plain(a)):,}자 → {len(plain(b)):,}자 · {'바이트까지 같음' if a == b else '더해진 줄 %d' % len(added)}")
            for x in added:
                say("    + " + plain(x))
            ok &= bool(added) and b.replace("\n\n" + "\n".join(added), "", 1) == a if name == "live" else a == b
        same = (stat(), code()) == before
        say(f"정본 사본의 크기 · 수정 시각과 운영 코드 해시: {'앞뒤 같음' if same else '달라짐!'}")
        say(f"판정: {'통과' if ok and same else '실패'}")
    sys.exit(0 if ok and same else 1)
