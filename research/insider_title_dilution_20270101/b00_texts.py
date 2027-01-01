# -*- coding: utf-8 -*-
"""b00_texts.py — 이미 받아 둔 424B5 원문 250건을 한곳에 모으고(네트워크 0) 판독용 발췌를 만든다. 원문은 커밋하지 않는다.
사용: python b00_texts.py <원본 저장소의 research 폴더> <원장 28건의 발췌가 든 us_events.db> <작업 폴더> → 작업 폴더/texts.json · batch_*.txt"""
import csv
import json
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent)]
sys.dont_write_bytecode = True
import us_offer_docs as Q                    # noqa: E402  글자 변환은 운영 것 그대로

R, LEDGER, WORK = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
WORK.mkdir(exist_ok=True)
out = []
full = json.load(open(R / "m4_8k_sensor_20261227/work/424b5/all.json", encoding="utf-8"))
for g in csv.DictReader(open(R / "m4_8k_sensor_20261227/golden_424b5.csv", encoding="utf-8-sig")):
    out.append(dict(id=g["id"], set={"test": "T", "dev": "D", "test_outside": "X"}[g["split"]], accn=g["accn"], kind0=g["golden"], text=full[g["id"]]["text"]))
meta = {s["id"]: s for s in csv.DictReader(open(R / "m4_8k_sensor_20261227/sample_424b5.csv", encoding="utf-8-sig"))}
con = sqlite3.connect(f"file:{Path(LEDGER).as_posix()}?mode=ro", uri=True)
snip = dict(con.execute("SELECT accession_no, content FROM event_text WHERE kind='raw_snippet'"))
led = {a: (c, f.replace("-", "")) for a, c, f in con.execute("SELECT accession_no, MIN(cik), MIN(filing_date) FROM event_ledger GROUP BY 1")}
for g in csv.DictReader(open(R / "m4_424b5_stage2_20261231/labels_fresh60.csv", encoding="utf-8-sig")):
    if g["set"] == "real":
        out.append(dict(id=g["id"], set="L", accn=g["accn"], kind0=g["reader_a"], text=snip[g["accn"]], cik=led[g["accn"]][0], filed=led[g["accn"]][1]))
    else:
        f = [p for p in (R / "m4_424b5_stage2_20261231/raw" / g["accn"]).iterdir()][0]
        out.append(dict(id=g["id"], set="R", accn=g["accn"], kind0=g["reader_a"], text=Q.html_to_text(f.read_bytes())[:60000]))
for x in out:
    if x["id"] in meta:
        x["cik"], x["filed"] = int(meta[x["id"]]["cik"]), meta[x["id"]]["filed"]


def excerpt(t):
    s = t[:3500]
    use = next((m.start() for m in re.finditer(r"use of proceeds", t, re.I) if re.search(r"(?:we|the company|the issuer|our)\b.{0,160}(?:intend|expect|estimate|will use|plan|receive)", t[m.start():m.start() + 700], re.I | re.S)), None)
    if use and use > 3000:
        s += "\n[...자금 용도...]\n" + t[use:use + 900]
    cut = [t[max(0, m.start() - 150):m.end() + 200] for m in re.finditer(r"(?:terminat|suspend|reduc|decreas|no longer|will not (?:make|sell))[^.]{0,160}(?:sales agreement|prospectus|at[- ]the[- ]market|offering)", t[3500:12000], re.I)][:2]
    return s + "".join("\n[...축소 · 중단 문구 후보...]\n" + c for c in cut)


json.dump(out, open(WORK / "texts.json", "w", encoding="utf-8"), ensure_ascii=False)
order = sorted(out, key=lambda x: x["accn"][::-1])                # 표본 구분이 드러나지 않게 접수번호 끝자리 순으로 섞고 새 번호를 준다
key = {}
n = 4
for b in range(n):
    with open(WORK / f"batch_{b}.txt", "w", encoding="utf-8") as fh:
        for i, x in enumerate(order):
            if i % n == b:
                key[f"Q{i:03d}"] = x["id"]
                fh.write(f"\n######## Q{i:03d}\n" + excerpt(x["text"]) + "\n")
json.dump(key, open(WORK / "key.json", "w"))
print(len(out), {k: sum(x["set"] == k for x in out) for k in "TDXRL"}, "cik 있음", sum("cik" in x for x in out), [(WORK / f"batch_{b}.txt").stat().st_size for b in range(n)])
