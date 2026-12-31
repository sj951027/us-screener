# -*- coding: utf-8 -*-
"""운영 파일은 그대로 두고, 버리는 폴더에 저장소 사본을 만들어 diff 를 적용한다. 시험과 0-diff 점검이 함께 쓴다."""
import atexit
import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DIFFS = sorted(p.name for p in HERE.glob("0*.diff"))


def build(diffs=None):
    """→ us_*.py 와 워크플로의 사본에 diff 를 적용한 폴더(끝나면 지운다)."""
    dst = Path(tempfile.mkdtemp(prefix="silent_"))
    atexit.register(shutil.rmtree, dst, ignore_errors=True)
    for f in [*ROOT.glob("us_*.py"), *(ROOT / ".github" / "workflows").glob("*.yml")]:
        to = dst / f.relative_to(ROOT)
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(f.read_bytes().replace(b"\r\n", b"\n"))
    for d in DIFFS if diffs is None else diffs:
        r = subprocess.run(["git", "apply", "-p1", "--whitespace=nowarn", "-"], cwd=dst, input=(HERE / d).read_bytes().replace(b"\r\n", b"\n"), capture_output=True)
        if r.returncode:
            raise RuntimeError(f"{d} 를 적용하지 못함 — 원본이 바뀌었다: {r.stderr.decode('utf-8', 'replace')}")
    return dst


def load(folder, module, tag):
    """folder 의 모듈을 다른 이름(module_tag)으로 불러온다. 그 모듈이 부르는 us_* 모듈은 저장소 것을 쓴다(이번 diff 들은 서로 부르지 않는다)."""
    sys.dont_write_bytecode = True
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location(f"{module}_{tag}", Path(folder) / f"{module}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
