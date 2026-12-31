# -*- coding: utf-8 -*-
"""통합 회귀 — 버리는 사본에 통합 패치를 적용하고 ① 새 시험 ② 저장소의 모든 시험(tests.yml 과 같은 목록) ③ 앞 두 초안의 시험 원본(모듈 이름만 바꿔) ④ 끄는 패치 뒤의 시험을 나란히 돌린다. 네트워크 0 · 저장소 무변경.
사용: python run_regression.py [--save]   (약 3분. --save 면 out_regression.txt 도 새로 쓴다)
실패한 묶음은 다른 것이 다 끝난 뒤 혼자 한 번 더 돌리고, 그래도 실패하면 패치를 넣지 않은 사본에서도 돌려 견준다."""
import os
import re
import subprocess
import sys
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor

import apply_copy as A

# 앞 연구의 test_stage2.py(109개)를 고치지 않고 통합본에 돌린다: 그 시험이 쓰는 도우미 patched 를 통합본의 모듈을 돌려주는 것으로 바꾼다
SHIM = textwrap.dedent('''
    import importlib.util, sys, types
    from pathlib import Path
    ROOT, REPO = Path(sys.argv[1]), Path(sys.argv[2])
    HERE = REPO / "research/m4_424b5_stage2_20261231"
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(ROOT), str(HERE)]
    import us_event_ledger_collector as L, us_offer_docs as S, us_mine_badges as B
    def original(rel, name):
        spec = importlib.util.spec_from_file_location(name, REPO / rel)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m
    p = types.ModuleType("patched")
    p.HERE, p.ROOT, p.COLLECTOR, p.BADGES, p.use, p.original = HERE, REPO, "us_event_ledger_collector.py", "research/m4_ledger_consumer_20261229/draft_mine_badges.py", lambda: (L, S, B), original
    sys.modules["patched"], sys.modules["draft_mine_badges"] = p, B
    src = (HERE / "test_stage2.py").read_text(encoding="utf-8")
    assert src.count('"draft_424b5_stage2"') == 2
    m = types.ModuleType("stage2"); m.__file__ = str(HERE / "test_stage2.py"); sys.modules["stage2"] = m
    exec(compile(src.replace('"draft_424b5_stage2"', '"us_offer_docs"'), m.__file__, "exec"), m.__dict__)
    import unittest
    names = [c.strip() for c in sys.argv[3].split(",")]
    load = unittest.defaultTestLoader
    s = load.loadTestsFromModule(m.T) if names == ["T"] else unittest.TestSuite(load.loadTestsFromTestCase(getattr(m, c)) for c in names)
    sys.exit(not unittest.TextTestRunner(verbosity=0).run(s).wasSuccessful())
''')


def main():
    t0 = time.time()
    base, new, off = A.head_copy(), A.patched(), A.patched("HEAD", A.UNHOOK)
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ENV", "SEC_USER_AGENT", "US_DATA_DIR", "US_SESSION_DATE", "RUN_SRC")} | {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    me = "research/test_mine_badges_20261231.py"
    jobs = [("새 시험", new, [me, *c.split()]) for c in ("NoLedger ReadOnly Item402 Late", "Offer Runs Output Verdicts Cik", "Flow Doubts Wired", "Trouble", "Overdue Schema")]
    jobs += [("앞 초안의 시험 원본", new, ["-c", SHIM, str(new), str(base), c]) for c in ("T", "Flow,Doubts,Overdue", "Trouble", "Schema,Badges")]
    selfs = re.search(r"for m in (.*?); do", (new / ".github/workflows/tests.yml").read_text(encoding="utf-8"), re.S)[1].replace("\\", " ").split()
    big = "research/test_event_ledger_20261229.py"
    parts = re.findall(r"^class (\w+)\(unittest\.TestCase\)", (new / big).read_text(encoding="utf-8"), re.M)
    for tag, tree in (("저장소 시험", new), ("끈 뒤의 시험", off)):
        rest = sorted(p.relative_to(tree).as_posix() for p in tree.glob("research/test_*.py"))
        if tag == "끈 뒤의 시험":
            assert me not in rest
            rest = [f for f in rest if "ledger" in f or "silent" in f]
        jobs += [(tag, tree, [f]) for f in rest if f not in (me, big)] + [(tag, tree, [big, c]) for c in parts]
    jobs += [("자체 시험", new, [f"{m}.py", "--self-test"]) for m in selfs]

    def one(job):
        tag, tree, args = job
        r = subprocess.run([sys.executable, *args], cwd=tree, env=env, capture_output=True)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        n = re.search(r"Ran (\d+) tests?", text)
        return tag, "앞 초안 " + args[-1] if args[0] == "-c" else " ".join(args), r.returncode, int(n[1]) if n else None, text
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(one, jobs))
    say, bad = A.Tee("out_regression.txt", "--save" in sys.argv), 0
    say(f"기준 커밋 {A.git(['log', '-1', '--format=%h']).stdout.decode().strip()} + 00_combined_apply.diff · Python {sys.version.split()[0]}")
    for tag in dict.fromkeys(g[0] for g in got):
        z = [g for g in got if g[0] == tag]
        say(f"{tag}: 묶음 {len(z)}개 · 시험 {sum(g[3] or 0 for g in z)}개 · 처음에 실패한 묶음 {sum(g[2] != 0 for g in z)}")
        for _, name, rc, n, text in z:
            if rc:
                job = next(j for j in jobs if j[0] == tag and " ".join(j[2]) == name) if not name.startswith("앞 초안") else None
                again = one(job)[2] if job else rc
                before = one((tag, base, job[2]))[2] if again and job and (base / job[2][0]).exists() else None
                bad += bool(again) and not before
                why = re.findall(r"^(?:FAIL|ERROR): (\w+)", text, re.M)
                say(f"  {name} {why}: " + ("혼자 다시 돌리니 통과" if not again else "패치를 넣지 않은 사본에서도 실패 — 패치와 무관" if before else "실패!\n" + textwrap.indent(text[-3000:], "    ")))
    say(f"판정: {'통과' if not bad else '실패'}")
    print(f"{time.time() - t0:.0f}초")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
