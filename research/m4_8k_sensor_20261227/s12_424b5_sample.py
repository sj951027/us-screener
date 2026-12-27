# -*- coding: utf-8 -*-
"""424B5 표본: 최근 12개월(2025-12-24 ~ 2026-12-23). 사용: python s12_424b5_sample.py <DB 폴더> [fetch]
  유니버스(지금 목록 CIK) 채점용 100 · 개발용 60, 유니버스 밖 채점용 30(참고). 접수번호 단위 단순 무작위, 회사 중복 허용(발행 건 기준 비율을 재려고).
fetch 를 붙이면 본문을 받아 work/424b5/<id>.txt(앞 60,000자)로 쓴다."""
import collections as C
import csv
import json
import os
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from common import HERE, RAW, WORK, accepted_of, fetch, folder, html_to_text, index_docs
from dbx import DB, load_idx

D0, D1, SEED = "20251224", "20261223", 424
CSVP = os.path.join(HERE, "sample_424b5.csv")


def sample(d):
    db = DB(d)
    rows = load_idx({"424B5"})
    print("연 건수(고유 접수번호) 전체 / 지금 상장 / 지금 유니버스")
    for y in range(2019, 2027):
        s = [r for r in rows if r["filed"][:4] == str(y)]
        print("  ", y, len({r["accn"] for r in s}), len({r["accn"] for r in s if r["cik"] in db.c2t}), len({r["accn"] for r in s if r["cik"] in db.ucik}))
    by = C.defaultdict(list)
    for r in rows:
        if D0 <= r["filed"] <= D1:
            by[r["accn"]].append(r)
    U, X = [], []
    for a, v in sorted(by.items()):
        u = [r for r in v if r["cik"] in db.ucik]
        (U if u else X).append((u or v)[0])
    ng = sum(db.guard(r["cik"], r["filed"]) for r in U)
    print("12개월 %s~%s: 전체 %d · 유니버스 %d(접수일 가드 통과 어림 %d, 회사 %d) · 밖 %d" % (D0, D1, len(by), len(U), ng, len({r["cik"] for r in U}), len(X)))
    rnd = random.Random(SEED)
    rnd.shuffle(U)
    rnd.shuffle(X)
    out = []
    for pre, part in (("T", U[:100]), ("D", U[100:160]), ("X", X[:30])):
        for i, r in enumerate(part, 1):
            out.append(dict(id="%s%03d" % (pre, i), split={"T": "test", "D": "dev", "X": "test_outside"}[pre], cik=r["cik"], accn=r["accn"], filed=r["filed"], name=r["name"]))
    with open(CSVP, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(out[0]))
        w.writeheader()
        w.writerows(out)


def one(r):
    base, d = folder(r["cik"], r["accn"]), os.path.join(RAW, "424b5", r["accn"])
    idx = fetch(base + r["accn"] + "-index.htm", os.path.join(d, "index.htm"))
    docs = [x for x in index_docs(idx) if x[1].startswith("424B5") and re.search(r"\.(htm|html|txt)$", x[2], re.I)]
    a = accepted_of(idx)
    if not docs:
        return r["id"], dict(id=r["id"], n_chars=0, accepted_et=a and a.isoformat(), text="", docs=[x[1:3] for x in index_docs(idx)])
    t = html_to_text(fetch(base + docs[0][2], os.path.join(d, docs[0][2])))
    return r["id"], dict(id=r["id"], n_chars=len(t), accepted_et=a and a.isoformat(), text=t[:60000])


def get():
    dst = os.path.join(WORK, "424b5")
    os.makedirs(dst, exist_ok=True)
    rows, err = list(csv.DictReader(open(CSVP, encoding="utf-8"))), []

    def safe(r):
        try:
            return one(r)
        except Exception as e:
            err.append((r["id"], repr(e)[:160]))
    with ThreadPoolExecutor(6) as ex:
        res = dict(x for x in ex.map(safe, rows) if x)
    json.dump(res, open(os.path.join(dst, "all.json"), "w", encoding="utf-8"), ensure_ascii=False)
    for k, v in res.items():
        open(os.path.join(dst, k + ".txt"), "w", encoding="utf-8").write(v["text"])
    print("받음 %d/%d 오류 %s · 본문 없음 %s" % (len(res), len(rows), err, [k for k, v in res.items() if not v["n_chars"]]))


if __name__ == "__main__":
    get() if "fetch" in sys.argv else sample(sys.argv[1])
