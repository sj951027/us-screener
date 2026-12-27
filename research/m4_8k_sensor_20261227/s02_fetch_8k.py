# -*- coding: utf-8 -*-
"""표본 8-K 의 색인·본문·EX-99.x 를 받아 raw/8k/ 에 두고 텍스트를 work/8k/<id>.txt 로 쓴다. 사용: python s02_fetch_8k.py"""
import csv
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

from common import HERE, RAW, WORK, accepted_of, fetch, folder, html_to_text, index_docs

DST = os.path.join(WORK, "8k")


def one(p):
    base, d = folder(p["cik"], p["accn"]), os.path.join(RAW, "8k", p["accn"])
    idx = fetch(base + p["accn"] + "-index.htm", os.path.join(d, "index.htm"))
    parts = []
    for seq, typ, fn, size, desc in index_docs(idx):
        if not re.match(r"(8-K|EX-99)", typ) or not re.search(r"\.(htm|html|txt)$", fn, re.I):
            if typ.startswith("EX-99"):
                parts.append(dict(type=typ, file=fn, bytes=size, text=None))     # PDF 등 — 텍스트 없음
            continue
        raw = fetch(base + fn, os.path.join(d, fn))
        parts.append(dict(type=typ, file=fn, bytes=len(raw), text=html_to_text(raw)))
    a = accepted_of(idx)
    return p["id"], dict(id=p["id"], accn=p["accn"], accepted_et=a.isoformat() if a else None, parts=parts)


def main():
    os.makedirs(DST, exist_ok=True)
    rows = list(csv.DictReader(open(os.path.join(HERE, "sample_8k.csv"), encoding="utf-8")))
    err = []

    def safe(p):
        try:
            return one(p)
        except Exception as e:
            err.append((p["id"], repr(e)[:200]))
    with ThreadPoolExecutor(8) as ex:
        res = dict(r for r in ex.map(safe, rows) if r)
    json.dump(res, open(os.path.join(DST, "all.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("받음 %d / %d, 오류 %d" % (len(res), len(rows), len(err)), err[:5])


if __name__ == "__main__":
    main()
