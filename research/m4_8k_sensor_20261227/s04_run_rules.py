# -*- coding: utf-8 -*-
"""규칙 실행. 사용: python s04_run_rules.py dev|test  → work/rules_<split>.json (test 는 규칙을 얼린 뒤 한 번만)"""
import csv
import json
import os
import sys

from common import HERE, WORK
from rules import extract

if __name__ == "__main__":
    sp = sys.argv[1]
    out = {}
    for r in csv.DictReader(open(os.path.join(HERE, "sample_8k.csv"), encoding="utf-8")):
        if r["split"] == sp:
            out[r["id"]] = extract(open(os.path.join(WORK, "8k_read", r["id"] + ".txt"), encoding="utf-8").read(), r["filed"])
    json.dump(out, open(os.path.join(WORK, "rules_%s.json" % sp), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    import collections as C
    print(sp, len(out), C.Counter((v["guidance"], v["guidance_sure"]) for v in out.values()), C.Counter((v["buyback"], v["buyback_sure"]) for v in out.values()))
