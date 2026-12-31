# -*- coding: utf-8 -*-
"""알림 전체 문구(us_notify_test.build_message)로 견준다: 배지 없음 / 고치기 전 배지 / 고친 배지. 네트워크 0 · 전송 0 · 운영 파일 무변경.
사용: python p04_zero_diff.py <정본 사본 폴더> <버리는 작업 폴더> <재생한 us_events.db(p03 의 결과)> → out_zero_diff.txt
앞 단계의 m03_zero_diff.py(사본에 배지를 붙여 돌리는 도구)를 그대로 쓴다. 판정 없음 = 재생한 원장에서 event_text 를 비운 것(2단계를 붙이기 전의 원장)."""
import hashlib
import re
import shutil
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import patched

SRC, WORK, LEDGER = map(Path, sys.argv[1:4])
M03 = "research/m4_ledger_consumer_20261229/m03_zero_diff.py"
CASES = ("absent", "broken", "baseline_only", "stale", "live", "live2")
DAYS = {"live": "20260814", "live2": "20260915"}      # 채권만이라 줄이 사라지는 날 · 줄이 새 문구로 바뀌는 날
plain = lambda s: re.sub(r"<[^>]+>", "", s)


def tool(name, ledger, badges):
    """m03 를 이 원장 · 이 배지 모듈로 돌리는 사본."""
    sys.argv[1:4] = [str(SRC), str(WORK / name), str(ledger)]
    m = patched.original(M03, name)
    m.HERE = badges
    cut = m.cut
    m.cut = lambda path, session: cut(path, session and DAYS.get(Path(path).parents[1].name, session))      # m03 는 소식 있는 날을 하나만 안다
    return m


def main():
    code = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in patched.ROOT.glob("us_*.py")}
    before, new_dir = code(), patched.build()
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    bare = WORK / "bare.db"
    shutil.copyfile(LEDGER, bare)
    con = sqlite3.connect(bare)
    con.execute("DROP TRIGGER event_text_no_delete")
    con.execute("DELETE FROM event_text")
    con.commit()
    con.close()
    old_dir = patched.ROOT / "research" / "m4_ledger_consumer_20261229"
    T = {"전": tool("before", LEDGER, old_dir), "후": tool("after", LEDGER, new_dir), "후·판정 없음": tool("after_bare", bare, new_dir)}
    first = next(iter(T.values()))
    (first.WORK / "small").mkdir(parents=True)
    first.small(first.WORK / "small" / "us_ohlcv.db")
    for m in list(T.values())[1:]:
        (m.WORK / "small").mkdir(parents=True)
        (m.WORK / "small" / "us_ohlcv.db").hardlink_to(first.WORK / "small" / "us_ohlcv.db")
    with ThreadPoolExecutor(6) as ex:
        got = dict(zip([(k, c) for k in T for c in CASES], ex.map(lambda x: T[x[0]].case(x[1])[1], [(k, c) for k in T for c in CASES])))
    ok = True
    with open(patched.HERE / "out_zero_diff.txt", "w", encoding="utf-8", newline="\n") as fh:
        def say(*a):
            print(*a)
            print(*a, file=fh)
        for c in CASES:
            none, old, new, bare_ = got["전", c][0], got["전", c][1], got["후", c][1], got["후·판정 없음", c][1]
            same = new == old == bare_ == none if c not in DAYS else bare_ == old != none and new != old
            ok &= same
            say(f"{c:14s} 배지 없음 {len(plain(none)):,}자 · 전 {len(plain(old)):,}자 · 후 {len(plain(new)):,}자 · " + ("넷이 바이트까지 같음" if c not in DAYS and same else "판정이 없으면 전과 바이트까지 같음" if same else "다름!"))
            if c in DAYS:
                a, b = plain(old).split("\n"), plain(new).split("\n")
                for x in [x for x in a if x not in b]:
                    say("    - " + x)
                for x in [x for x in b if x not in a]:
                    say("    + " + x)
                only = [x for x in set(a) ^ set(b) if x and not x.startswith("📄")]
                ok &= not only
                say(f"    424B5 줄 말고 달라진 줄 {len(only)}")
        ok &= code() == before
        say(f"운영 코드 해시 {'앞뒤 같음' if code() == before else '달라짐!'}\n판정: {'통과' if ok else '실패'}")
    return 0 if ok else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
