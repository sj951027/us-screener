# -*- coding: utf-8 -*-
"""받아 둔 골든 190건을 2단계 모듈의 길(앞 128KB → 글자 → 5,000자 → 판정)로 그대로 돌린다 — 네트워크 0. 사용: python m01_golden.py → out_golden.txt
M4 채점은 전문을 글자로 바꾼 뒤의 값이다. 여기서는 끊긴 HTML 로도 같은 판정이 나오는지, 확신 표시(sure)를 어떻게 믿을지, 한 건에 CPU 를 얼마나 쓰는지 본다."""
import collections as C
import csv
import statistics as st
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
import draft_424b5_stage2 as S            # noqa: E402
from common import wilson                  # noqa: E402

M4 = S.HERE.parent / "m4_8k_sensor_20261227"


def one(job):
    r, path = job
    head = Path(path).read_bytes()[:S.HEAD]
    t0 = time.process_time()
    text = S.snippet(head)
    v = S.verdict(text)
    return r, v, len(text), time.process_time() - t0


def main():
    G = {r["accn"]: r for r in csv.DictReader(open(M4 / "golden_424b5.csv", encoding="utf-8-sig"))}
    jobs = [(G[d.name], str(next(p for p in d.iterdir() if p.name != "index.htm"))) for d in sorted((M4 / "raw" / "424b5").iterdir()) if d.name in G]
    with ProcessPoolExecutor(6) as ex:
        res = list(ex.map(one, jobs, chunksize=4))
    with open(S.HERE / "out_golden.txt", "w", encoding="utf-8", newline="\n") as fh:
        def say(*a):
            print(*a)
            print(*a, file=fh)
        ci = lambda k, n: "%d/%d [%.0f, %.0f]" % (k, n, *(100 * x for x in wilson(k, n)))
        say(f"규칙 {S.PRODUCER}/{S.PRODUCER_VER} · 앞 {S.HEAD:,}바이트 · {len(res)}건")
        say(f"전문으로 채점한 M4 의 판정과 같음(종류 · 확신) {sum(v['kind'] == r['rule'] and str(int(v['sure'])) == r['rule_sure'] for r, v, _, _ in res)}/{len(res)} · 5,000자가 안 나온 문서 {sum(n < S.SNIPPET for _, _, n, _ in res)}")
        for name, sp in (("유니버스 채점용", {"test"}), ("유니버스 밖 채점용", {"test_outside"}), ("개발용(규칙을 만들 때 본 것)", {"dev"})):
            z = [(r, v) for r, v, _, _ in res if r["split"] in sp]
            say(f"== {name} n={len(z)}")
            for lab, w in (("확신", [x for x in z if x[1]["sure"]]), ("불확실", [x for x in z if not x[1]["sure"]])):
                say(f"   {lab:4s} 종류가 정답과 같음 {ci(sum(v['kind'] == r['golden'] for r, v in w), len(w))} · 틀린 것 {[(r['id'], '정답 ' + r['golden'], '판정 ' + v['kind']) for r, v in w if v['kind'] != r['golden']]}")
            quiet = [(r, v) for r, v in z if v["kind"] == "debt" and v["sure"]]
            say(f"   알림에서 빠지는 것(확실한 채권) {len(quiet)}건 중 정답이 채권 아닌 것 {sum(r['golden'] != 'debt' for r, v in quiet)} · 증자·ATM 인데 watch 가 아닌 것 {sum(r['golden'] in ('common', 'atm') and not (v['sure'] and v['dilutive']) for r, v in z)} · 증자·ATM 이 아닌데 watch 인 것 {sum(r['golden'] not in ('common', 'atm') and v['sure'] and v['dilutive'] for r, v in z)}")
        say(f"불확실한 판정의 종류 {dict(C.Counter((v['kind'], '정답 ' + r['golden']) for r, v, _, _ in res if not v['sure']))}")
        say(f"글자 변환 + 판정 CPU 중앙 {1000 * st.median(t for *_, t in res):.0f}ms · 최대 {1000 * max(t for *_, t in res):.0f}ms")


if __name__ == "__main__":
    main()
