# -*- coding: utf-8 -*-
"""앞 diff 3개(01 ~ 03)와 통합 패치가 지금 커밋 · 지금 작업 폴더에 부딪히지 않는지 본다. 저장소에는 쓰지 않는다(버리는 사본에서만).
사용: python check_conflicts.py          화면에만 적는다 — 적용 직전(Pull 뒤)에 한 번 더 돌린다
      python check_conflicts.py --save   out_conflicts.txt 도 새로 쓴다"""
import difflib
import itertools
import shutil
import sys
import tempfile
from pathlib import Path

import apply_copy as A

STAGE2 = A.ROOT / "research/m4_424b5_stage2_20261231"
DIFFS = {n[:2]: STAGE2 / n for n in ("01_queue_overdue.diff", "02_collect_hook.diff", "03_mine_badges.diff")}
OLD_BADGES = "research/m4_ledger_consumer_20261229/draft_mine_badges.py"
TOUCHED = ("us_event_ledger_collector.py", "us_notify_test.py", "requirements.txt", "research/test_event_ledger_20261229.py")
files = lambda d: {p.relative_to(d).as_posix(): p.read_bytes().replace(b"\r\n", b"\n") for p in Path(d).rglob("*") if p.is_file() and ".git" not in p.parts}


def main():
    say, ok = A.Tee("out_conflicts.txt", "--save" in sys.argv), True
    head = A.git(["log", "-1", "--format=%h %cs"]).stdout.decode().strip()
    say(f"기준 커밋 {head}")
    base = A.head_copy()
    if (base / A.NEW[0]).exists():
        sys.exit("이미 적용된 커밋이다")

    say("\n== 1. 01 ~ 03 이 지금 커밋에 적용되나")
    for k, p in DIFFS.items():
        good, why = A.apply(base, p, "--check")
        ok &= good
        say(f"  {p.name}: {'그대로 적용됨' if good else '충돌! ' + why}")
    ends = set()
    for order in itertools.permutations(DIFFS):
        d = A.head_copy("HEAD", TOUCHED[0], OLD_BADGES)
        good = all(A.apply(d, DIFFS[k])[0] for k in order)
        ends.add((good, tuple(sorted((f, b) for f, b in files(d).items() if f in (TOUCHED[0], OLD_BADGES)))))
    ok &= len(ends) == 1 and next(iter(ends))[0]
    say(f"  여섯 순서로 모두 적용: {'결과가 같음 — 서로 부딪히지 않음' if len(ends) == 1 and next(iter(ends))[0] else '다름!'}")

    say("\n== 2. 통합 패치 00")
    one, three = A.head_copy(), A.head_copy("HEAD", TOUCHED[0], OLD_BADGES)
    good, why = A.apply(one, A.COMBINED)
    ok &= good
    say(f"  지금 커밋에 적용: {'됨' if good else '충돌! ' + why}")
    was, now = files(base), files(one)
    say(f"  새 파일 {sorted(set(now) - set(was))}")
    say(f"  고치는 파일 {sorted(f for f in was if now.get(f) != was[f])} · 지우는 파일 {sorted(set(was) - set(now))}")
    ok &= not any(f.startswith((".github/", "docs/", "patch_note/")) or f.startswith("research/m4_") for f in set(now) ^ set(was) | {f for f in was if now.get(f) != was[f]})
    say(f"  워크플로 · 페이지 · 앞 두 연구 폴더는 건드리지 않음: {'예' if ok else '아니오!'}")
    for p in DIFFS.values():
        assert A.apply(three, p)[0]
    after3 = files(three)

    def lines(a, b):
        return [x for x in difflib.unified_diff(a.decode().splitlines(), b.decode().splitlines(), lineterm="", n=0) if x[:1] in "+-" and x[:3] not in ("+++", "---")]
    say("  01 ~ 03 을 차례로 넣은 것과 견주면(= 통합하며 더 고친 줄):")
    for f, a, b in ((TOUCHED[0], after3[TOUCHED[0]], now[TOUCHED[0]]), (f"{A.NEW[0]} ← 01~03 뒤의 draft_mine_badges.py", after3[OLD_BADGES], now[A.NEW[0]]), (f"{A.NEW[1]} ← draft_424b5_stage2.py", was["research/m4_424b5_stage2_20261231/draft_424b5_stage2.py"], now[A.NEW[1]])):
        x = lines(a, b)
        say(f"    {f}: +{sum(l[0] == '+' for l in x)} −{sum(l[0] == '-' for l in x)}")
    same = now[A.NEW[2]] == was["research/m4_8k_sensor_20261227/rules_424b5.py"]
    ok &= same
    say(f"    {A.NEW[2]}: 얼린 규칙과 {'바이트까지 같음' if same else '다름!'}")
    qo = lambda b: b.decode().split("def queue_overdue", 1)[1].split("\n\n\n", 1)[0]
    ok &= qo(after3[TOUCHED[0]]) == qo(now[TOUCHED[0]])
    say(f"    01 의 queue_overdue(): {'그대로 들어 있음' if qo(after3[TOUCHED[0]]) == qo(now[TOUCHED[0]]) else '다름!'}")

    say("\n== 3. 작업 폴더의 줄바꿈 그대로 — 실제 적용 명령과 같은 조건(core.autocrlf=true, CRLF 와 LF 가 섞여 있다)")
    d = Path(tempfile.mkdtemp(prefix="m4int_"))
    try:
        assert A.git(["clone", "-q", "-c", "core.autocrlf=true", str(A.ROOT), str(d)], d).returncode == 0
        for f in TOUCHED:
            shutil.copyfile(A.ROOT / f, d / f)
        A.git(["status"], d)
        eol = {f: "CRLF" if b"\r\n" in (d / f).read_bytes() else "LF" for f in TOUCHED}
        shutil.copyfile(A.COMBINED, d / "00.diff")
        shutil.copyfile(A.UNHOOK, d / "90.diff")
        r = A.git(["apply", "--check", "00.diff"], d)
        r2 = A.git(["apply", "00.diff"], d)
        same = all((d / f).read_bytes().replace(b"\r\n", b"\n") == now[f] for f in (*TOUCHED, *A.NEW))
        mixed = [f for f in (*TOUCHED, *A.NEW) if 0 < (d / f).read_bytes().count(b"\r\n") < (d / f).read_bytes().count(b"\n")]
        good = r.returncode == r2.returncode == 0 and same and not mixed
        ok &= good
        say(f"  {eol}\n  git apply {'됨 — 내용이 2번과 같고 한 파일 안에서 줄바꿈이 섞이지 않음' if good else '실패! ' + (r.stderr + r2.stderr).decode('utf-8', 'replace') + str(mixed)}")
        r = A.git(["apply", "90.diff"], d)
        good = r.returncode == 0
        gone = b"mine_lines()" not in (d / TOUCHED[1]).read_bytes() and b"us_offer_docs" not in (d / TOUCHED[0]).read_bytes().split(b"def collect(", 1)[1] and b'kind="form4_xml"' in (d / TOUCHED[0]).read_bytes()
        ok &= good and gone
        say(f"  끄는 패치 90: {'됨 — 부르는 곳만 빠지고 01(queue_overdue)은 남음' if good and gone else '실패! ' + r.stderr.decode('utf-8', 'replace')}")
    finally:
        A.rmtree(d)
    say(f"\n판정: {'통과' if ok else '실패'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
