# -*- coding: utf-8 -*-
"""저장소는 그대로 두고, 버리는 폴더에 HEAD 를 풀어 통합 패치를 적용한 사본을 만든다. 이 폴더의 다른 스크립트가 함께 쓴다."""
import atexit
import importlib.util
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
COMBINED, UNHOOK = HERE / "00_combined_apply.diff", HERE / "90_unhook.diff"
NEW = ("us_mine_badges.py", "us_offer_docs.py", "us_rules_424b5.py", "research/test_mine_badges_20261231.py")

for s in (sys.stdout, sys.stderr):
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="utf-8", errors="replace")


def git(args, cwd=ROOT, data=None):
    return subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True)


def rmtree(p):
    def again(fn, path, _):
        os.chmod(path, stat.S_IWRITE)
        fn(path)
    shutil.rmtree(p, onerror=again)


def head_copy(ref="HEAD", *only):
    """ref 의 파일만 푼 폴더(git 저장소 아님, 줄바꿈은 LF). only 를 주면 그 파일만."""
    d = Path(tempfile.mkdtemp(prefix="m4int_"))
    atexit.register(lambda: d.exists() and rmtree(d))
    r = git(["-c", "core.autocrlf=false", "archive", ref, *only])
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as t:
        t.extractall(d)
    return d


def apply(d, diff, *flags):
    """→ (되었나, git 의 말)"""
    r = git(["-c", "core.autocrlf=false", "apply", "--whitespace=nowarn", *flags, "-"], d, Path(diff).read_bytes().replace(b"\r\n", b"\n"))
    return r.returncode == 0, r.stderr.decode("utf-8", "replace").strip()


def patched(ref="HEAD", *more):
    d = head_copy(ref)
    if (d / NEW[0]).exists():
        sys.exit("이미 적용된 커밋이다 — 적용 전 커밋을 넘긴다: patched('<커밋>')")
    for x in (COMBINED, *more):
        ok, why = apply(d, x)
        assert ok, why
    return d


def load(path, name):
    """파일을 다른 이름의 모듈로."""
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def use(ref="HEAD"):
    """적용한 사본의 모듈들 → (폴더, 수집기, 본문, 배지)"""
    sys.dont_write_bytecode = True
    d = patched(ref)
    sys.path.insert(0, str(d))
    import us_event_ledger_collector as L
    import us_mine_badges as B
    import us_offer_docs as S
    assert {Path(m.__file__).parent for m in (L, B, S)} == {d} and S.L is L
    return d, L, S, B


class Tee:
    """화면에 적고, save 면 out_*.txt 에도 적는다."""
    def __init__(self, name, save=True):
        self.fh = open(HERE / name if save else os.devnull, "w", encoding="utf-8", newline="\n")

    def __call__(self, *a):
        print(*a, flush=True)
        print(*a, file=self.fh, flush=True)
