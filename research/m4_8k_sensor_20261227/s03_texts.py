# -*- coding: utf-8 -*-
"""표본 텍스트를 읽기용 파일로 풀고(work/8k/<id>.txt 전체 · work/8k_read/<id>.txt 는 판독·규칙이 쓰는 본문 + EX-99.1) 구획별 글자 수를 lengths_8k.csv 로. 사용: python s03_texts.py"""
import csv
import json
import os

from common import HERE, WORK, split_tables

DST, READ = os.path.join(WORK, "8k"), os.path.join(WORK, "8k_read")


def pick991(parts):
    """실적 보도자료 = EX-99.1(없으면 EX-99, 그것도 없으면 첫 EX-99.x)."""
    ex = [p for p in parts if p["type"].startswith("EX-99") and p["text"]]
    for want in ("EX-99.1", "EX-99", "EX-99.01"):
        for p in ex:
            if p["type"] == want:
                return p
    return ex[0] if ex else None


def main():
    A = json.load(open(os.path.join(DST, "all.json"), encoding="utf-8"))
    os.makedirs(READ, exist_ok=True)
    rows = []
    for s in csv.DictReader(open(os.path.join(HERE, "sample_8k.csv"), encoding="utf-8")):
        parts = A[s["id"]]["parts"]
        p = pick991(parts)
        main_ = "\n".join(x["text"] for x in parts if x["type"].startswith("8-K") and x["text"])
        other = [x for x in parts if x["type"].startswith("EX-99") and x["text"] and x is not p]
        t = p["text"] if p else ""
        body, tab = split_tables(t)
        rows.append(dict(id=s["id"], split=s["split"], tier=s["tier"], sector=s["sector"], main_chars=len(main_), ex991_type=p["type"] if p else "",
                         ex991_bytes=p["bytes"] if p else 0, ex991_chars=len(t), ex991_body=len(body), ex991_table=len(tab),
                         other_ex99=len(other), other_chars=sum(len(x["text"]) for x in other), nontext_ex99=sum(x["text"] is None for x in parts)))
        with open(os.path.join(READ, s["id"] + ".txt"), "w", encoding="utf-8") as f:
            f.write("<<<8-K>>>\n%s\n\n<<<EX-99.1>>>\n%s\n" % (main_, t))
        with open(os.path.join(DST, s["id"] + ".txt"), "w", encoding="utf-8") as f:
            f.write("<<<8-K>>>\n%s\n" % main_)
            for x in ([p] if p else []) + other:
                f.write("\n<<<%s>>>\n%s\n" % (x["type"], x["text"]))
    with open(os.path.join(HERE, "lengths_8k.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    q = lambda k, p, z=rows: sorted(r[k] for r in z)[min(len(z) - 1, int(p * len(z)))]
    for k in ("main_chars", "ex991_bytes", "ex991_chars", "ex991_body", "ex991_table", "other_chars"):
        print("%-12s 중앙 %7d p75 %7d p90 %7d 최대 %8d" % (k, q(k, .5), q(k, .75), q(k, .9), max(r[k] for r in rows)))
    print("EX-99.1 없음", [r["id"] for r in rows if not r["ex991_chars"]], "· 짧음(<1500자)", [(r["id"], r["ex991_chars"]) for r in rows if 0 < r["ex991_chars"] < 1500],
          "· 다른 EX-99 있는 문서", sum(r["other_ex99"] > 0 for r in rows), "· 텍스트 아닌 EX-99", sum(r["nontext_ex99"] > 0 for r in rows))


if __name__ == "__main__":
    main()
