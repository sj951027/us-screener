# -*- coding: utf-8 -*-
"""SEC 분기 전체 색인(form.idx)에서 필요한 양식만 추려 work/idx/<YYYYqN>.csv 로. 사용: python s10_index.py [시작해=2019]
색인 원본은 남기지 않는다(분기당 수십 MB). 색인에는 접수'일'만 있고 시·분은 없다."""
import csv
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from common import ARCH, WORK, _slot, user_agent

OUT = os.path.join(WORK, "idx")
KEEP = re.compile(r"^(NT 10-K|NT 10-Q|NT 10-K/A|NT 10-Q/A|NTN 10K|NTN 10Q|10-K|10-K/A|10-KT|10-KT/A|10-Q|10-Q/A|10-QT|424B5|8-K|8-K/A)$")
LINE = re.compile(r"^(.+?)\s{2,}(.*?)\s{2,}(\d{1,10})\s+(\d{4}-?\d{2}-?\d{2})\s+(edgar/\S+)\s*$")


def parse(text):
    out = []
    for ln in text.split("\n"):
        m = LINE.match(ln)
        if m and KEEP.match(m.group(1)):
            f, nm, cik, d, path = m.groups()
            out.append((f, nm, int(cik), d.replace("-", ""), path.split("/")[-1].replace(".txt", "")))
    return out


def one(yq):
    y, q = yq
    dst = os.path.join(OUT, "%dq%d.csv" % yq)
    if os.path.exists(dst):
        return yq, "cache"
    import requests
    _slot()
    r = requests.get(ARCH + "full-index/%d/QTR%d/form.idx" % yq, headers={"User-Agent": user_agent(), "Accept-Encoding": "gzip"}, timeout=180)
    r.raise_for_status()
    rows = parse(r.content.decode("latin-1"))
    with open(dst + ".tmp", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["form", "name", "cik", "filed", "accn"])
        w.writerows(rows)
    os.replace(dst + ".tmp", dst)
    m = re.search(r"Last Data Received:\s*(.+)", r.text[:2000])
    return yq, len(rows), m.group(1).strip() if m else ""


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    y0 = int(sys.argv[1]) if len(sys.argv) > 1 else 2019
    with ThreadPoolExecutor(6) as ex:
        for r in ex.map(one, [(y, q) for y in range(y0, 2027) for q in (1, 2, 3, 4)]):
            print(*r)
