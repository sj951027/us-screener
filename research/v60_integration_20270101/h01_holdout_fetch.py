# -*- coding: utf-8 -*-
"""h01_holdout_fetch.py — ATM 축소 규칙(GUARD_VER 3)을 얼린 뒤 처음 보는 424B5 를 받는다. 두 묶음:
  N  원장의 2026-12-30 ~ 12-31 접수 전부(8건 안팎) — PR 26 의 라벨 250건 뒤에 나온 것
  H  SEC 전문 검색에서 '줄임 · 종료 · 중단' 문구가 든 424B5(2025-01 ~ 2026-11)를 무작위 12건 — 일부러 어려운 것만 모았으므로 여기서 나온 비율은 평소 비율이 아니다
사용: python h01_holdout_fetch.py <us_events.db> <PR 26 의 labels_250.csv> → work/holdout.json(원문은 커밋하지 않는다). 요청은 옆 폴더의 장부와 상한을 함께 쓴다."""
import csv
import json
import random
import sqlite3
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE.parent.parent), str(HERE.parent / "delisting_form25_probe_20270101")]
import us_offer_docs as Q                # noqa: E402  글자 변환은 운영 것 그대로
from sec_polite import Polite            # noqa: E402

PHRASES = ("reduce the amount of shares", "decrease the aggregate offering", "terminated the sales agreement", "suspending the offering", "terminating the offering", "no longer offering", "reducing the aggregate")
N_HARD = 12


def main():
    sec = Polite(HERE.parent / "delisting_form25_probe_20270101/work")
    con = sqlite3.connect(f"file:{Path(sys.argv[1]).as_posix()}?mode=ro", uri=True)
    seen = {r["accn"] for r in csv.DictReader(open(sys.argv[2], encoding="utf-8"))}
    new = [("N", a, c, d, f) for a, c, d, f in con.execute("SELECT accession_no, MIN(cik), MAX(primary_doc), MIN(filing_date) FROM event_ledger WHERE form='424B5' AND filing_date>='2026-12-30' GROUP BY 1 ORDER BY 1") if a not in seen]
    q = urllib.parse.urlencode({"q": " OR ".join(f'"{p}"' for p in PHRASES), "forms": "424B5", "dateRange": "custom", "startdt": "2025-01-01", "enddt": "2026-11-30"})
    hits = json.loads(sec.get("/LATEST/search-index?" + q, "holdout/search.json", host="efts").read_text(encoding="utf-8"))["hits"]
    pool = {}
    for h in hits["hits"]:
        acc, doc = h["_id"].split(":")
        if acc not in seen and doc.lower().endswith((".htm", ".html", ".txt")):
            pool.setdefault(h["_source"]["ciks"][0], ("H", acc, int(h["_source"]["ciks"][0]), doc, h["_source"]["file_date"]))      # 회사마다 하나
    hard = random.Random(20270101).sample(sorted(pool.values()), min(N_HARD, len(pool)))
    out = []
    for grp, acc, cik, doc, filed in new + hard:
        p = sec.get(f"/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}", f"holdout/{acc}.htm", head=Q.HEAD)
        if p:
            out.append(dict(set=grp, accn=acc, cik=cik, filed=filed, text=Q.html_to_text(p.read_bytes())))
    (HERE / "work").mkdir(exist_ok=True)
    (HERE / "work/holdout.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print("검색", hits["total"], "· 회사", len(pool), "· 받음", {g: sum(x["set"] == g for x in out) for g in "NH"}, "· 요청 장부", sec.used())


if __name__ == "__main__":
    main()
