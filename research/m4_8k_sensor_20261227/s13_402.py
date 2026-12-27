# -*- coding: utf-8 -*-
"""8-K Item 4.02: 연 건수 · 유니버스 겹침 · 정정(8-K/A) · 접수 시각 · 본문으로 본 혼입.
사용: python s13_402.py <DB 폴더> [fetch]   fetch: 최근 24개월 상장 회사 건의 본문을 받는다(work/402/)
전체 신고인 건수는 검색 API(items=4.02), 상장 회사 건수·접수 시각은 DB earnings_events."""
import collections as C
import csv
import datetime as dt
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from common import RAW, WORK, accepted_of, bucket, fetch, folder, html_to_text, index_docs, norm, to_et
from dbx import DB, load_idx

M0 = "2024-12-22"


def events(db):
    out = []
    for c, a, form, fl, acc, it in db.f.execute("select cik,accn,form,filed,accepted,items from earnings_events where form in ('8-K','8-K/A') and items like '%4.02%'"):
        out.append(dict(cik=c, accn=a, form=form, filed=fl, accepted=acc, items=it))
    return sorted(out, key=lambda r: r["accepted"])


def efts(y):
    js, frm = [], 0
    while True:
        p = dict(q="", forms="8-K", items="4.02", dateRange="custom", startdt="%d-01-01" % y, enddt="%d-12-31" % y)
        if frm:
            p["from"] = frm
        j = json.loads(fetch("https://efts.sec.gov/LATEST/search-index", os.path.join(RAW, "efts402", "%d_%d.json" % (y, frm)), p))
        h = j["hits"]["hits"]
        js += h
        frm += 100
        if frm >= j["hits"]["total"]["value"] or not h:
            return j["hits"]["total"]["value"], js


def page_time(r):
    """접수 시각은 색인 페이지에서 — DB accepted 는 2026-10 접수분 일부가 4시간 늦다(실측)."""
    return accepted_of(open(os.path.join(RAW, "402", r["accn"], "index.htm"), "rb").read()) or to_et(r["accepted"])


def section(t):
    """본문에서 Item 4.02 구획만."""
    t = norm(t)
    m = list(re.finditer(r"item\s*4\.02", t, re.I)) or list(re.finditer(r"non-reliance on previously issued financial statements", t, re.I))     # 제목 번호를 잘못 적은 공시 대비
    if not m:
        return ""
    s = t[m[0].start():]
    e = re.search(r"\n\s*(item\s*(?!4\.02)\d\.\d\d|signatures?\b)", s[20:], re.I)
    return s[: e.start() + 20] if e else s


def stats(db, ev):
    print("== 1. 연 건수 — 전체 신고인(검색 API: 전체, 그중 8-K/A) / SEC 티커 목록(장외 포함) / 거래소 목록 / 지금 유니버스 / 접수일 가드 통과 어림 ==")
    for y in range(2019, 2027):
        n, h = efts(y)
        fa = sum(x["_source"]["form"] == "8-K/A" for x in h)
        miss = sum("4.02" not in x["_source"]["items"] for x in h)
        s = [r for r in ev if r["filed"][:4] == str(y)]
        a = lambda c: len({r["accn"] for r in s if c(r)})
        print("  %d  전체 %3d (8-K/A %2d = %.1f%%, 항목 불일치 %d) | 티커 목록 %3d (8-K/A %d) | 거래소 %3d | 유니버스 %2d | 가드 %s" % (
            y, n, fa, 100 * fa / max(1, len(h)), miss, a(lambda r: 1), a(lambda r: r["form"] == "8-K/A"), a(lambda r: r["cik"] in db.xcik), a(lambda r: r["cik"] in db.ucik),
            a(lambda r: db.guard(r["cik"], r["filed"].replace("-", ""))) if y >= 2024 else "-"))
    print("== 2. 접수 시각(동부, SEC 색인 페이지 값), 2024-12-22 ~ ==")
    s = [r for r in ev if r["accepted"][:10] >= M0]
    for nm, z in (("티커 목록", s), ("거래소", [r for r in s if r["cik"] in db.xcik]), ("유니버스", [r for r in s if r["cik"] in db.ucik])):
        b = C.Counter(bucket(page_time(r)) for r in z)
        print("  ", nm, len(z), {k: "%d (%.0f%%)" % (v, 100 * v / len(z)) for k, v in sorted(b.items())})
    print("== 3. 같이 실린 항목 ==", C.Counter(x for r in s for x in r["items"].replace(" ", "").split(",") if x != "4.02").most_common(8))
    print("== 4. 뒤따른 정정 보고서(10-K/A · 10-Q/A) 180일 안 ==")
    am = C.defaultdict(list)
    for r in load_idx({"10-K/A", "10-Q/A", "10-KT/A"}):
        am[r["cik"]].append(r["filed"])
    z = [r for r in ev if "2022-01-01" <= r["filed"] <= "2026-06-26" and r["form"] == "8-K"]
    def after(r):
        f = dt.datetime.strptime(r["filed"], "%Y-%m-%d")
        v = [(dt.datetime.strptime(x, "%Y%m%d") - f).days for x in am.get(r["cik"], [])]
        v = [x for x in v if 0 <= x <= 180]
        return min(v) if v else None
    d = [after(r) for r in z]
    k = sorted(x for x in d if x is not None)
    print("   2022-01~2026-06 원본 8-K %d건 중 %d건(%.0f%%) · 첫 정정까지 중앙 %d일 · 당일 %d건" % (len(z), len(k), 100 * len(k) / len(z), k[len(k) // 2], sum(x == 0 for x in k)))
    seen, rep = C.defaultdict(list), 0
    for r in ev:
        if r["form"] == "8-K":
            f = dt.datetime.strptime(r["filed"], "%Y-%m-%d")
            rep += r["filed"] >= "2022-01-01" and any((f - g).days <= 365 for g in seen[r["cik"]])
            seen[r["cik"]].append(f)
    print("   같은 회사가 365일 안에 다시 낸 4.02 원본(2022~): %d건" % rep)


def get(db, ev):
    dst = os.path.join(WORK, "402")
    os.makedirs(dst, exist_ok=True)
    s, err = [r for r in ev if r["accepted"][:10] >= M0], []

    def one(r):
        try:
            base, d = folder(r["cik"], r["accn"]), os.path.join(RAW, "402", r["accn"])
            idx = fetch(base + r["accn"] + "-index.htm", os.path.join(d, "index.htm"))
            m = [x for x in index_docs(idx) if x[1] in ("8-K", "8-K/A")][0]
            return dict(r, uni=r["cik"] in db.ucik, guard=db_guard[r["accn"]], section=section(html_to_text(fetch(base + m[2], os.path.join(d, m[2])))))
        except Exception as e:
            err.append((r["accn"], repr(e)[:150]))
    db_guard = {r["accn"]: db.guard(r["cik"], r["filed"].replace("-", "")) for r in s}
    db = type("U", (), {"ucik": db.ucik})
    with ThreadPoolExecutor(6) as ex:
        res = [x for x in ex.map(one, s) if x]
    json.dump(res, open(os.path.join(dst, "all.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("받음 %d/%d 오류 %s · 구획 못 찾음 %d" % (len(res), len(s), err[:4], sum(not r["section"] for r in res)))


if __name__ == "__main__":
    DBX = DB(sys.argv[1])
    E = events(DBX)
    get(DBX, E) if "fetch" in sys.argv else stats(DBX, E)
