# -*- coding: utf-8 -*-
"""s03_grade.py — 파서를 판독 라벨(labels_30.csv: 파서를 모르는 Claude 하위 에이전트 하나가 원문을 읽고 단 것, 사람의 판독 아님)로 채점한다. 네트워크 0. 사용: python s03_grade.py → out/grade.txt"""
import collections as C
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import form25 as F                        # noqa: E402

lab = {r["accn"]: r for r in csv.DictReader(open(HERE / "labels_30.csv", encoding="utf-8"))}
ok, n, out = C.Counter(), C.Counter(), []
for s in csv.DictReader(open(HERE / "out/sample_30.csv", encoding="utf-8")):
    p, g = F.parse((HERE / f"work/doc/{s['accn']}.txt").read_text(encoding="utf-8", errors="replace")), lab[s["accn"]]
    got = {"회사(CIK)": p["cik"] == int(g["issuer_cik"]), "표시된 규칙": sorted(p["rules"]) == sorted(g["rules"].split()), "보통주가 든 서류인가": ("common" in p["kinds"]) == ("common" in g["class_kinds"].split()),
           "증권 종류 전부": set(p["kinds"]) == set(g["class_kinds"].split()) - {"other"}, "주주 수": (-1 if p["holders"] is None else p["holders"]) == int(g["holders"])}
    for k, v in got.items():
        ok[s["split"], k] += v
        n[s["split"], k] += 1
    if not all(got.values()):
        out.append(f"   어긋남 {s['split']} {s['form']} {s['accn']} {[k for k, v in got.items() if not v]} 파서 {p['kinds']} · {p['holders']} / 판독 {g['class_kinds']} · {g['holders']}")
head = [f"{k}: 처음 보는 18건 {ok['test', k]}/{n['test', k]} · 만들 때 본 12건 {ok['dev', k]}/{n['dev', k]}" for s, k in n if s == "dev"]
z = [lab[r["accn"]] for r in csv.DictReader(open(HERE / "out/sample_30.csv", encoding="utf-8")) if r["form"] in F.FORM25]
mix = C.Counter(("보통주" if "common" in r["class_kinds"].split() else "보통주 아님") + " " + r["rules"] for r in z)
text = "\n".join(head + out + [f"Form 25 계열 {len(z)}건의 구성: {dict(mix.most_common())}"])
print(text)
(HERE / "out/grade.txt").write_text(text + "\n", encoding="utf-8", newline="\n")
