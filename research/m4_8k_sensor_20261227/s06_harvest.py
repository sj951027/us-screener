# -*- coding: utf-8 -*-
"""판독자(하위 에이전트) 기록에서 라벨을 모은다. 사용: python s06_harvest.py <workflow 기록 폴더> <라벨 접두어=저장이름> ...
라벨 내용은 출력하지 않는다(채점 전 노출 방지)."""
import glob
import json
import os
import sys

from common import LABELS


def harvest(d):
    lab = {}
    for ln in open(os.path.join(d, "journal.jsonl"), encoding="utf-8"):
        x = json.loads(ln)
        if x["type"] == "started":
            lab[x["agentId"]] = x["label"]
    out = {}
    for p in glob.glob(os.path.join(d, "agent-*.jsonl")):
        a = os.path.basename(p)[6:-6]
        last = None
        for ln in open(p, encoding="utf-8"):
            x = json.loads(ln)
            c = (x.get("message") or {}).get("content")
            if isinstance(c, list):
                for b in c:
                    if b.get("type") == "tool_use" and b.get("name") == "StructuredOutput":
                        last = b["input"]
        out[lab.get(a, a)] = last
    return out


if __name__ == "__main__":
    H = harvest(sys.argv[1])
    for spec in sys.argv[2:]:
        pre, name = spec.split("=")
        L = [r for k in sorted(H) if k.startswith(pre) for r in (H[k] or {}).get("labels", [])]
        json.dump(L, open(os.path.join(LABELS, "read_%s.json" % name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(name, "행", len(L), "고유", len({r["id"] for r in L}))
