# -*- coding: utf-8 -*-
"""test_drafts.py 의 시험 묶음을 나눠 동시에 돌리고 결과를 out_tests.txt 에 남긴다."""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

T = Path(__file__).with_name("test_drafts.py")
names = re.findall(r"^class (T\d\w+)", T.read_text(encoding="utf-8"), re.M)
with ThreadPoolExecutor(3) as ex:
    res = list(ex.map(lambda n: subprocess.run([sys.executable, "-B", str(T), n], capture_output=True, encoding="utf-8", errors="replace"), names))
out = "\n".join("\n".join([f"[{n}] 종료 코드 {r.returncode}"] + [x for x in r.stderr.splitlines() if re.search(r"\.\.\. |^Ran|^OK|FAIL|ERROR|Error", x)]) for n, r in zip(names, res))
Path(__file__).with_name("out_tests.txt").write_text(re.sub(r" in [\d.]+s", "", out) + "\n", encoding="utf-8", newline="\n")
print(out)
sys.exit(any(r.returncode for r in res))
