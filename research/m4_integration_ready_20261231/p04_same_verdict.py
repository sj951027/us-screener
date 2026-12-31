# -*- coding: utf-8 -*-
"""루트로 옮긴 us_offer_docs 가 앞 연구의 초안(draft_424b5_stage2)과 같은 글자를 내고, 판정은 어디서 달라졌나 — 받아 둔 424B5 문서 전부. 네트워크 0.
사용: python p04_same_verdict.py → out_same_verdict.txt   (앞 두 연구의 raw/ 가 있어야 한다)"""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import apply_copy as A

RAWS = (A.ROOT / "research/m4_8k_sensor_20261227/raw/424b5", A.ROOT / "research/m4_424b5_stage2_20261231/raw")


def pair(job):
    tree, path = job
    sys.dont_write_bytecode = True
    if tree not in sys.path:
        sys.path.insert(0, tree)
        sys.path.append(str(A.ROOT / "research/m4_424b5_stage2_20261231"))
    import draft_424b5_stage2 as OLD
    import us_offer_docs as S
    head = Path(path).read_bytes()[:S.HEAD]
    a, b = OLD.snippet(head), S.snippet(head)
    return a == b, OLD.verdict(a), S.verdict(b), OLD.RULES_SHA == S.RULES_SHA, Path(path).parent.name


def main():
    d = A.patched()
    docs = [next(p for p in sorted(x.iterdir()) if p.name != "index.htm") for r in RAWS for x in sorted(r.iterdir()) if x.is_dir() and any(p.name != "index.htm" for p in x.iterdir())]
    with ProcessPoolExecutor(6) as ex:
        got = list(ex.map(pair, [(str(d), str(p)) for p in docs], chunksize=8))
    say = A.Tee("out_same_verdict.txt")
    n = len(got)
    debt = lambda v: v["kind"] == "debt" and v["sure"]
    say(f"문서 {n}건 · 글자 같음 {sum(g[0] for g in got)} · 규칙 파일 {'같음' if all(g[3] for g in got) else '다름!'} · 종류 같음 {sum(g[1]['kind'] == g[2]['kind'] for g in got)} · 확신까지 같음 {sum(g[1] == g[2] for g in got)}")
    say(f"확실한 채권 {sum(debt(g[1]) for g in got)} → {sum(debt(g[2]) for g in got)}(보통주가 딸린 문구를 더 넓게 잡는다 — GUARD_VER 2)")
    for g in got:
        if g[1] != g[2]:
            say(f"  {g[4]} {g[1]['kind']}{'' if g[1]['sure'] else '?'} → {g[2]['kind']}{'' if g[2]['sure'] else '?'} · {g[2].get('doubt')}")
    worse = [g[4] for g in got if g[2]["sure"] and not g[1]["sure"]]
    say(f"확신이 올라간 문서 {len(worse)}")
    return 0 if all(g[0] and g[3] and g[1]["kind"] == g[2]["kind"] for g in got) and not worse else 1


if __name__ == "__main__":
    sys.exit(main())
