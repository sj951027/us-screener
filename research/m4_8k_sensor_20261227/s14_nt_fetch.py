# -*- coding: utf-8 -*-
"""NT 본문·접수 시각: 2024-12-22 이후, 지금 유니버스이거나 접수일 가드 통과 어림인 건. 사용: python s14_nt_fetch.py <DB 폴더> → work/nt/all.json"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

from common import RAW, WORK, accepted_of, fetch, folder, html_to_text, index_docs
from dbx import DB, load_idx

if __name__ == "__main__":
    db = DB(sys.argv[1])
    rows, seen = [], set()
    for r in load_idx({"NT 10-K", "NT 10-Q"}, 2024):
        if r["filed"] >= "20241222" and r["accn"] not in seen and (r["cik"] in db.ucik or db.guard(r["cik"], r["filed"])):
            seen.add(r["accn"])
            rows.append(dict(r, uni=r["cik"] in db.ucik, guard=db.guard(r["cik"], r["filed"]), ticker=sorted(db.c2t.get(r["cik"], ["-"]))[0]))
    err = []

    def one(r):
        try:
            base, d = folder(r["cik"], r["accn"]), os.path.join(RAW, "nt", r["accn"])
            idx = fetch(base + r["accn"] + "-index.htm", os.path.join(d, "index.htm"))
            m = [x for x in index_docs(idx) if x[1].startswith("NT")][0]
            t = html_to_text(fetch(base + m[2], os.path.join(d, m[2])))
            return dict(r, accepted_et=accepted_of(idx).isoformat(), text=t[:15000])
        except Exception as e:
            err.append((r["accn"], repr(e)[:120]))
    with ThreadPoolExecutor(6) as ex:
        res = [x for x in ex.map(one, rows) if x]
    os.makedirs(os.path.join(WORK, "nt"), exist_ok=True)
    json.dump(res, open(os.path.join(WORK, "nt", "all.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("NT 받음 %d/%d (유니버스 %d · 가드 %d) 오류 %s" % (len(res), len(rows), sum(r["uni"] for r in rows), sum(r["guard"] for r in rows), err[:3]))
