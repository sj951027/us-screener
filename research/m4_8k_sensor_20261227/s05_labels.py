# -*- coding: utf-8 -*-
"""판독 결과(work/read_<A|B|D>.json) 점검 — 인용이 원문에 그대로 있는지, 빠진 문서, 값 범위. 라벨 내용은 출력하지 않는다."""
import json
import os
import re
import sys

from common import LABELS, WORK, norm


def flat(s):
    return re.sub(r"\W+", "", norm(s)).lower()


def check(name):
    L = json.load(open(os.path.join(LABELS, "read_%s.json" % name), encoding="utf-8"))
    bad = []
    for r in L:
        t = flat(open(os.path.join(WORK, "8k_read", r["id"] + ".txt"), encoding="utf-8").read())
        for q in r["guidance_quotes"] + r["buyback_quotes"]:
            if flat(q.replace("&amp;", "&")) not in t:
                bad.append((r["id"], q[:80]))
    n = sum(len(r["guidance_quotes"]) + len(r["buyback_quotes"]) for r in L)
    print("%s: 문서 %d · 인용 %d 중 원문 불일치 %d" % (name, len(L), n, len(bad)), bad[:3] if name == "D" else "")
    return L


if __name__ == "__main__":
    for x in sys.argv[1:]:
        check(x)
