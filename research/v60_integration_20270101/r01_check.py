# -*- coding: utf-8 -*-
"""r01_check.py — 버리는 사본에 이 폴더의 diff 를 적용해 점검한다. 저장소 무변경 · 네트워크 0 · 실제 보유 목록 불필요(시험은 가짜 티커만 쓴다).
  1. 따로 · 함께 · 순서를 바꿔 적용되나, v59 를 끄는 90_unhook.diff 가 그 위에서도 적용되나
  2. 저장소의 모든 시험(tests.yml 목록) + 새 시험 2개. 실패한 것은 혼자 한 번 더, 그래도 실패하면 적용 전 사본에서도 돌려 견준다
사용: python r01_check.py [--save] → out/check.txt (약 2분)"""
import atexit
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
D = {k: HERE / f for k, f in (("보유 점검", "01_watchlist.diff"), ("ATM 축소", "02_atm_cut.diff"), ("문서", "03_docs.diff")) if (HERE / f).stat().st_size}
UNHOOK = ROOT / "research/m4_integration_ready_20261231/90_unhook.diff"
BIG = ("research/test_event_ledger_20261229.py", "research/test_mine_badges_20261231.py", "research/test_watchlist_20261231.py")      # 오래 걸려 묶음(클래스)마다 나눠 돌린다
OUT = []


def say(*a):
    print(*a)
    OUT.append(" ".join(map(str, a)))


def tree():
    d = Path(tempfile.mkdtemp(prefix="v60_"))
    atexit.register(lambda: shutil.rmtree(d, onerror=lambda f, p, _: (os.chmod(p, stat.S_IWRITE), f(p))))
    r = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "archive", "HEAD"], cwd=ROOT, capture_output=True, check=True)
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as t:
        t.extractall(d)
    subprocess.run(["git", "init", "-q"], cwd=d, check=True)          # '보유 목록 파일이 .gitignore 에 걸리나' 시험이 git 에 묻는다
    return d


def apply(d, diff, *flags):
    r = subprocess.run(["git", "apply", *flags, "-"], cwd=d, input=diff.read_bytes(), capture_output=True)
    return "" if r.returncode == 0 else r.stderr.decode("utf-8", "replace").strip()[:300]


def main():
    t0, bad = time.time(), 0
    head = subprocess.run(["git", "log", "-1", "--format=%h"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    say(f"기준 커밋 {head} · Python {sys.version.split()[0]}")
    with ThreadPoolExecutor(2) as ex:
        base, new = ex.map(lambda _: tree(), range(2))
    for k, p in D.items():                                   # 하나씩 따로
        err = apply(base, p, "--check")
        bad += bool(err)
        say(f"{k} 만 적용: {err or '됨'}")
    for p in reversed(D.values()):                           # 거꾸로 쌓아도 된다 = 서로 기대지 않는다
        err = apply(new, p)
        bad += bool(err)
    err = apply(new, UNHOOK, "--check")
    bad += bool(err)
    say(f"셋을 함께 적용: {'됨' if not bad else '실패'} · 그 위에서 v59 끄기(90_unhook.diff): {err or '됨'}")
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ENV", "GITHUB_ACTIONS", "SEC_USER_AGENT", "US_WATCHLIST", "US_DATA_DIR", "US_SESSION_DATE", "RUN_SRC")} | {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    selfs = re.search(r"for m in (.*?); do", (new / ".github/workflows/tests.yml").read_text(encoding="utf-8"), re.S)[1].replace("\\", " ").split()
    jobs = [[f"{m}.py", "--self-test"] for m in selfs] + [[p.relative_to(new).as_posix()] for p in sorted(new.glob("research/test_*.py")) if p.relative_to(new).as_posix() not in BIG]
    for f in BIG:
        names = re.findall(r"^class (\w+)\([\w.]*TestCase\)|^class (\w+)\((?!object)\w+\)", (new / f).read_text(encoding="utf-8"), re.M)
        jobs += [[f, n] for n in (a or b for a, b in names) if re.search(rf"^class {n}\b.*?\n    def test_", (new / f).read_text(encoding="utf-8"), re.M | re.S)]

    def one(args, where=new):
        r = subprocess.run([sys.executable, *args], cwd=where, env=env, capture_output=True)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        m = re.search(r"Ran (\d+) tests?", text)
        return args, r.returncode, int(m[1]) if m else 0, text
    with ThreadPoolExecutor(12) as ex:
        got = list(ex.map(one, jobs))
    say(f"시험 묶음 {len(got)}개 · 시험 {sum(g[2] for g in got)}개 + 자체 시험 {len(selfs)}묶음 · 처음에 실패 {sum(g[1] != 0 for g in got)}")
    for args, rc, _, text in got:
        if rc:
            again = one(args)[1]
            before = one(args, base)[1] if again and (base / args[0]).exists() else 0
            bad += bool(again) and not before
            say("  " + " ".join(args), re.findall(r"^(?:FAIL|ERROR): (\w+)", text, re.M), "혼자 다시 돌리니 통과" if not again else "적용 전 사본에서도 실패(무관)" if before else "실패!\n" + text[-1500:])
    say(f"판정: {'통과' if not bad else '실패'}")
    if "--save" in sys.argv:
        (HERE / "out/check.txt").write_text("\n".join(OUT) + "\n", encoding="utf-8", newline="\n")
    print(f"{time.time() - t0:.0f}초")
    return int(bool(bad))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
