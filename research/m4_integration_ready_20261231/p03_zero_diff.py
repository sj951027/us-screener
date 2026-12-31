# -*- coding: utf-8 -*-
"""알림 0-diff — 지금 커밋의 us_notify_test.py 와 통합본을 같은 자료로 돌려 보낼 문구를 바이트로 견준다. 네트워크 0 · 전송 0.
사용: python p03_zero_diff.py <정본 사본 폴더> <버리는 작업 폴더> <재생한 원장(p02 의 us_events.db)> → out_zero_diff.txt   (약 1분)
real 만 정본 12-30 판 전체(시세 947MB)로 돌고, 나머지는 종목을 약 500개로 줄인 시세를 쓴다(순위와 종목이 실제와 다르다)."""
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import apply_copy as A

SRC, WORK, REPLAY = map(Path, sys.argv[1:4])
ro = lambda p: sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)
plain = lambda s: re.sub(r"<[^>]+>", "", s)
# 이름: (원장, 원장을 자를 세션, 실행 세션, 시세, 어떤 문구, 기대)
CASES = {
    "real": ("real", None, "20261229", "full", "순위", "same"),             # 12-30 실제 실행의 자료 그대로
    "absent": (None, None, "20261229", "small", "순위", "same"),
    "broken": ("broken", None, "20261229", "small", "순위", "same"),
    "stale": ("replay", None, "20261229", "small", "순위", "same"),         # 원장이 오늘 돌지 않았다
    "debt_only": ("replay", "20260814", "20260814", "small", "순위", "news"),   # NT 가 있고 424B5 는 채권뿐인 날
    "mixed": ("replay", "20260915", "20260915", "small", "순위", "news"),
    "no_quote": ("replay", "20260814", "20260814", "small", "시세 없음", "news"),      # 휴장 · 시세 미수신 날의 한 줄 알림
    "partial": ("replay", "20260814", "20260814", "thin", "순위", "news"),   # 부분 수집 경고
}
GET = {"순위": "import sys, us_notify_test as N; m = N.build_message()[0]; sys.stdout.flush(); sys.stdout.buffer.write(b'@@' + m.encode() + b'@@')",
       "시세 없음": "import sys, us_notify_test as N; sys.argv = ['x']; N.send = lambda m: (sys.stdout.flush(), sys.stdout.buffer.write(b'@@' + m.encode() + b'@@')); N.main()"}


def small(dst, thin=False):
    named = {t for (x,) in ro(REPLAY).execute("SELECT DISTINCT tickers FROM event_ledger WHERE event_type IN ('LATE','OFFER') AND tickers IS NOT NULL") for t in x.split(",")}
    src, con = ro(SRC / "us_ohlcv.db"), sqlite3.connect(dst)
    top = [x for (x,) in src.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=(SELECT MAX(date) FROM score_daily) ORDER BY rank")]
    pick = sorted(set(top[::12]) | set([x for x in top if x in named][:250]))
    con.execute("PRAGMA synchronous=OFF")
    for t, where in (("daily_ohlcv", "symbol=? AND date>='20251101'"), ("score_daily", "symbol=?")):
        con.execute(src.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0])
        n = len(src.execute(f"PRAGMA table_info({t})").fetchall())
        for x in pick:
            con.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * n)})", src.execute(f"SELECT * FROM {t} WHERE {where}", (x,)))
    if thin:
        con.execute("DELETE FROM daily_ohlcv WHERE date=(SELECT MAX(date) FROM daily_ohlcv) AND rowid % 2")
    con.commit()
    con.close()


def cut(path, session):
    """재생한 원장을 그 세션의 실행까지만 남긴다."""
    con = sqlite3.connect(path)
    last, = con.execute("SELECT MIN(run_id) FROM ledger_run WHERE session_date=?", (session,)).fetchone()
    for t in ("event_ledger", "ledger_run", "ledger_change", "ledger_run_step", "ledger_cik", "event_text"):
        con.execute(f"DROP TRIGGER {t}_no_delete")
        con.execute(f"DELETE FROM {t} WHERE run_id>?", (last,))
    con.commit()
    con.close()


def case(name, trees):
    ledger, upto, session, quotes, what, _ = CASES[name]
    data = WORK / name
    data.mkdir()
    for p in SRC.glob("*.db"):
        if p.name != "us_events.db" and (quotes == "full" or p.name == "us_fundamentals.db"):
            (data / p.name).hardlink_to(p)                    # 알림 코드는 mode=ro 로만 연다
    if quotes != "full":
        (data / "us_ohlcv.db").hardlink_to(WORK / f"{quotes}.db")
    if ledger:
        shutil.copyfile(SRC / "us_events.db" if ledger == "real" else REPLAY, data / "us_events.db")
        if upto:
            cut(data / "us_events.db", upto)
        if ledger == "broken":
            b = (data / "us_events.db").read_bytes()
            (data / "us_events.db").write_bytes(b[:len(b) // 3])
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ENV", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "RUN_SRC")} | {"US_DATA_DIR": str(data), "US_SESSION_DATE": session, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}

    def one(tree):
        r = subprocess.run([sys.executable, "-c", GET[what]], cwd=tree, env=env, capture_output=True)
        assert r.returncode == 0 and r.stdout.count(b"@@") == 2, r.stderr.decode("utf-8", "replace")[-1500:] + r.stdout.decode("utf-8", "replace")[-500:]
        log, msg, _ = r.stdout.split(b"@@")
        return msg.decode(), [x for x in log.decode().splitlines() if "지뢰" in x]
    with ThreadPoolExecutor(2) as ex:
        return list(ex.map(one, trees))


def main():
    stat = lambda: {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in SRC.iterdir()}
    before, sha = stat(), hashlib.sha256((SRC / "us_events.db").read_bytes()).hexdigest()
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    trees = A.head_copy(), A.patched()
    with ThreadPoolExecutor(2) as ex:
        list(ex.map(lambda a: small(*a), ((WORK / "small.db", False), (WORK / "thin.db", True))))
    with ThreadPoolExecutor(4) as ex:
        got = dict(zip(CASES, ex.map(lambda n: case(n, trees), CASES)))
    say, ok = A.Tee("out_zero_diff.txt"), True
    for name, ((old, _), (new, log)) in got.items():
        want = CASES[name][5]
        a, b = old.split("\n"), new.split("\n")
        added = [x for x in b if x not in a]
        if want == "same":
            good = old == new
        else:                                                    # 배지 줄(순위 메시지는 앞의 빈 줄까지) 말고는 그대로
            block = "\n".join(added)
            good = bool(added) and all(x.startswith(("🧨", "📄")) for x in added) and old in (new.replace("\n\n" + block, "", 1), new.replace("\n" + block, "", 1))
        ok &= good
        say(f"{name:10s} {len(plain(old)):>5,}자 → {len(plain(new)):>5,}자 · {'바이트까지 같음' if old == new else f'배지 줄 {len(added)}개만 늘어남' if good else '다름!'}{'' if good else '  ← 기대와 다름!'}")
        for x in added:
            say("    + " + plain(x))
        for x in log:
            say("    로그: " + x)
    same = stat() == before and hashlib.sha256((SRC / "us_events.db").read_bytes()).hexdigest() == sha
    say(f"정본 사본 {'앞뒤 같음' if same else '달라짐!'}\n판정: {'통과' if ok and same else '실패'}")
    return 0 if ok and same else 1


if __name__ == "__main__":
    sys.exit(main())
