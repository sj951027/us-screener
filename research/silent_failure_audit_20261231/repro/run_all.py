# -*- coding: utf-8 -*-
"""재현 스크립트를 모두 돌려 ../out_repro.txt 한 파일로 모은다. 가짜 야후·SEC·FINRA 응답 · 임시 폴더 · 네트워크 0(127.0.0.1 가짜 서버 제외) · 운영 파일 무변경.
사용: python repro/run_all.py            파일 이름 앞 글자 = 감사 묶음(A 시세 · B 옵션·추정치 · C 시총·공매도·SEC · D 원장·감시·워크플로 · E 점수·알림)"""
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = [("A_partial.py",), ("A_market.py", "^VIX,^TNX"), ("A_market.py", "^GSPC"), ("A_div.py",), *[("B_opt_repro.py", x) for x in "ABCDEFGHI"], ("B_ana_repro.py", "J", "K", "L", "M"),
        ("B_closed_repro.py",), ("B_up7_repro.py",), ("C_r1_rotate.py",), ("C_r2_short.py",), ("C_r3_sec.py",), ("C_r4_seed.py",), ("C_r7_base.py",), ("C_v_xb.py",), ("C_v_repair.py",),
        ("D_watch.py",), ("D_curl.py",), ("D_push.sh",), ("D_ledger.py",), ("D_integrity.py",), ("E_page.py",)]


def run(job):
    exe = [shutil.which("bash")] if job[0].endswith(".sh") else [sys.executable, "-B", "-W", "ignore"]
    r = subprocess.run([*exe, (HERE / job[0]).as_posix(), *job[1:]], cwd=HERE, capture_output=True, env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    text = re.sub(r"[A-Za-z]:[\\/][^\s'\"]*?(silent_|tmp)[^\s'\"\\/]*", "<임시>", r.stdout.decode("utf-8", "replace").replace("\r\n", "\n"))
    err = "" if r.returncode == 0 else "\n(오류) " + r.stderr.decode("utf-8", "replace").strip().split("\n")[-1]
    return f"===== {' '.join(job)} · 종료 코드 {r.returncode} =====\n{text.rstrip()}{err}\n"


if __name__ == "__main__":
    with ThreadPoolExecutor(4) as ex:
        out = list(ex.map(run, JOBS))
    (HERE.parent / "out_repro.txt").write_text("\n".join(out), encoding="utf-8", newline="\n")
    bad = [o.split("\n")[0] for o in out if "종료 코드 0 " not in o.split("\n")[0]]
    print(f"{len(out)}개 실행 · 종료 코드가 0 이 아닌 것 {bad}")
