# -*- coding: utf-8 -*-
"""운영 파일은 그대로 두고, 버리는 폴더의 사본에 diff 3개를 적용해 불러 온다. 시험 · 재생이 함께 쓴다."""
import atexit
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
COLLECTOR, BADGES = "us_event_ledger_collector.py", "research/m4_ledger_consumer_20261229/draft_mine_badges.py"
DIFFS = ("01_queue_overdue.diff", "02_collect_hook.diff", "03_mine_badges.diff")


def build(dst=None, diffs=DIFFS):
    """→ 고친 collector 와 draft_mine_badges 가 나란히 든 폴더."""
    if dst is None:
        dst = tempfile.mkdtemp(prefix="stage2_")
        atexit.register(shutil.rmtree, dst, ignore_errors=True)
    dst = Path(dst)
    for f in (COLLECTOR, BADGES):
        (dst / f).parent.mkdir(parents=True, exist_ok=True)
        (dst / f).write_bytes((ROOT / f).read_bytes().replace(b"\r\n", b"\n"))
    for d in diffs:
        r = subprocess.run(["git", "apply", "-p1", "--whitespace=nowarn", "-"], cwd=dst, input=(HERE / d).read_bytes().replace(b"\r\n", b"\n"), capture_output=True)
        if r.returncode:
            raise RuntimeError(f"{d} 를 적용하지 못함 — 원본이 바뀌었다: {r.stderr.decode('utf-8', 'replace')}")
    shutil.copyfile(dst / BADGES, dst / "draft_mine_badges.py")
    return dst


def use():
    """고친 두 모듈과 2단계 모듈을 먼저 불러 둔다 → (수집기, 2단계, 배지). 뒤에 같은 이름을 부르는 코드(기존 시험 포함)는 모두 이것을 쓴다."""
    sys.dont_write_bytecode = True
    d = build()
    sys.path[:0] = [str(d), str(HERE)]
    import us_event_ledger_collector as L
    import draft_424b5_stage2 as S
    import draft_mine_badges as B
    assert Path(L.__file__).parent == d == Path(B.__file__).parent and S.L is L
    return L, S, B


def original(rel, name):
    """고치지 않은 원본을 다른 이름으로 — 견줄 때 쓴다."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
