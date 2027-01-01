# -*- coding: utf-8 -*-
"""s01_sample.py — 분기 색인 3개(2026Q3 · 2026Q4 · 2024Q4)에서 Form 25 · 15 표본 30건을 무작위로 뽑아 받는다(요청 3 + 30, 받은 것은 다시 묻지 않는다).
층: 25-NSE 14 · 25 6 · 15-12G/12B 6 · 15-15D 2 · 15F 2. 앞 12건(dev)만 보고 파서를 쓰고 나머지 18건(test)으로 채점한다. 사용: python s01_sample.py → work/ · out/sample_30.csv"""
import csv
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import form25 as F                       # noqa: E402
from sec_polite import Polite            # noqa: E402

QUARTERS = ((2026, 3), (2026, 4), (2024, 4))
STRATA = ((("25-NSE",), 14), (("25",), 6), (("15-12G", "15-12B"), 6), (("15-15D",), 2), (("15F-12B", "15F-12G", "15F-15D"), 2))


def index(sec, y, q):
    return F.read_index(sec.get(f"/Archives/edgar/full-index/{y}/QTR{q}/form.gz", f"idx/form_{y}Q{q}.gz"))


def main():
    sec = Polite(HERE / "work")
    every = {}
    for y, q in QUARTERS:
        for r in index(sec, y, q):
            every.setdefault(r["accn"], {**r, "quarter": f"{y}Q{q}"})       # 거래소가 낸 25-NSE 는 회사와 거래소 양쪽에 실린다 → 접수번호로 한 번
    rng, out = random.Random(20270101), []
    for forms, n in STRATA:
        pool = sorted((r for r in every.values() if r["form"] in forms), key=lambda r: r["accn"])
        out += rng.sample(pool, n)
    rng.shuffle(out)
    for i, r in enumerate(out):
        r["split"] = "dev" if i < 12 else "test"
        sec.get("/Archives/" + r["path"], f"doc/{r['accn']}.txt")
    with open(HERE / "out/sample_30.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, ["split", "quarter", "form", "filed", "accn", "cik", "company", "path"], lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print("표본", len(out), "· 요청 장부", sec.used())


if __name__ == "__main__":
    main()
