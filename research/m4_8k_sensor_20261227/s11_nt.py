# -*- coding: utf-8 -*-
"""NT 10-K / NT 10-Q: 연 건수 · 유니버스 겹침 · 지연 해소 일수. 사용: python s11_nt.py <DB 폴더>  → out_nt.txt

해소 = 같은 CIK 가 NT 접수일 당일 또는 그 뒤에 낸 첫 정기보고서(NT 10-Q → 10-Q/10-QT, NT 10-K → 10-K/10-KT, 정정본 제외).
대상 기간까지 맞춘 값은 DB(earnings_events.report_date, 지금 상장 회사만)로 따로 잰다 — 색인에는 대상 기간이 없다.
"""
import bisect
import collections as C
import datetime as dt
import sys

from common import wilson
from dbx import DB, GUARD_FROM, load_idx

LAST = "20261223"


def d(s):
    return dt.datetime.strptime(s.replace("-", ""), "%Y%m%d")


def q(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(p * len(v)))] if v else None


def limit(filed, grace):
    """NT 접수일 + 연장일수(주말이면 다음 월요일)까지의 일수. 실제 기한은 '원래 마감일' 기준이라 NT 를 마감 다음 날 낸 건은 하루쯤 후하다."""
    e = d(filed) + dt.timedelta(days=grace)
    return grace + {5: 2, 6: 1}.get(e.weekday(), 0)


def summ(name, rows, grace):
    """rows: [(일수 또는 None(미해소), 관찰 가능 일수, 연장기한까지 일수)]"""
    n = len(rows)
    if not n:
        print("   %-34s n=0" % name)
        return
    done = [(x, m) for x, _, m in rows if x is not None]
    ob = [(x, o) for x, o, _ in rows if o >= 180]
    late = sum(1 for x, o in ob if x is None or x > 180)
    ing = sum(x <= m for x, m in done)
    inf = [x if x is not None else 10 ** 6 for x, _, _ in rows]
    f = lambda x: "미해소" if x is None or x >= 10 ** 6 else str(x)
    print("   %-34s n=%5d 연장기한(+%d일·주말 미룸) 안 %5.1f%% [%.1f, %.1f] · 중앙 %s일 · p75 %s · p90 %s · 180일 넘거나 미해소 %.1f%% (180일 이상 지켜본 %d건 중)" % (
        name, n, grace, 100 * ing / n, 100 * wilson(ing, n)[0], 100 * wilson(ing, n)[1], f(q(inf, .5)), f(q(inf, .75)), f(q(inf, .9)),
        100 * late / len(ob) if ob else float("nan"), len(ob)))


def main():
    db = DB(sys.argv[1])
    nt = load_idx({"NT 10-K", "NT 10-Q", "NT 10-K/A", "NT 10-Q/A"})
    per = load_idx({"10-K", "10-KT", "10-Q", "10-QT"})
    idx = C.defaultdict(list)
    for r in per:
        idx[r["cik"], r["form"][:4]].append(r["filed"])
    for v in idx.values():
        v.sort()
    print("유니버스 %s CIK %d · 색인 마지막 %s" % (db.md, len(db.ucik), LAST))
    print("\n== 1. 연 건수(고유 접수번호) — 전체 / SEC 티커 목록(장외 포함) / 거래소 목록 / 지금 유니버스 / 접수일 가드 통과 어림 ==")
    for form in ("NT 10-K", "NT 10-Q", "NT 10-K/A", "NT 10-Q/A"):
        for y in range(2019, 2027):
            s = [r for r in nt if r["form"] == form and r["filed"][:4] == str(y)]
            a = {r["accn"] for r in s}
            l = {r["accn"] for r in s if r["cik"] in db.c2t}
            u = {r["accn"] for r in s if r["cik"] in db.ucik}
            x = {r["accn"] for r in s if r["cik"] in db.xcik}
            g = {r["accn"] for r in s if r["cik"] in db.c2t and db.guard(r["cik"], r["filed"])} if y >= 2024 else None
            print("   %-9s %d  %5d %5d %5d %4d %s" % (form, y, len(a), len(l), len(x), len(u), "-" if g is None else len(g)))
    print("\n== 2. 월 분포(2024~2026, 전체) ==")
    for form in ("NT 10-K", "NT 10-Q"):
        c = C.Counter(r["filed"][4:6] for r in nt if r["form"] == form and r["filed"] >= "20240101")
        print("  ", form, dict(sorted(c.items())))
        dd = C.Counter(r["filed"] for r in nt if r["form"] == form and r["filed"] >= "20260101")
        print("     2026 가장 몰린 날", dd.most_common(5))
    print("\n== 3. 해소까지 일수(달력일, NT 접수일 → 첫 정기보고서 접수일) 2022-01 ~ ==")
    acc = {}
    for c, a, form, fl, rp in db.f.execute("select cik,accn,form,filed,report_date from earnings_events where form in ('10-K','10-Q')"):
        acc.setdefault((c, form), []).append((fl.replace("-", ""), (rp or "").replace("-", "")))
    for v in acc.values():
        v.sort()
    for form, base, grace in (("NT 10-Q", "10-Q", 5), ("NT 10-K", "10-K", 15)):
        G = C.defaultdict(list)
        cmpn = [0, 0, 0]
        for r in nt:
            if r["form"] != form or r["filed"] < "20220101" or r["filed"] > LAST:
                continue
            v = idx.get((r["cik"], base), [])
            i = bisect.bisect_left(v, r["filed"])
            x = (d(v[i]) - d(r["filed"])).days if i < len(v) else None
            o, lim = (d(LAST) - d(r["filed"])).days, limit(r["filed"], grace)
            G["전체 신고인"].append((x, o, lim))
            G["  %s년" % r["filed"][:4]].append((x, o, lim))
            if r["cik"] in db.c2t:
                G["SEC 티커 목록"].append((x, o, lim))
                # 대상 기간 맞춤: NT 접수일 앞 20~120일 안에 끝난 기간의 보고서
                lo, hi = (d(r["filed"]) - dt.timedelta(days=135)).strftime("%Y%m%d"), (d(r["filed"]) - dt.timedelta(days=20)).strftime("%Y%m%d")
                m = [fl for fl, rp in acc.get((r["cik"], base), []) if fl >= r["filed"] and lo <= rp <= hi]
                y = (d(m[0]) - d(r["filed"])).days if m else None
                G["SEC 티커 목록 · 기간 일치"].append((y, o, lim))
                cmpn[0] += 1
                cmpn[1] += x == y
                cmpn[2] += (x is not None and y is None)
                if r["filed"] >= GUARD_FROM and db.guard(r["cik"], r["filed"]):
                    G["접수일 가드 통과 어림(2023-08-15~) · 기간 일치"].append((y, o, lim))
            if r["cik"] in db.ucik:
                G["지금 유니버스 · 기간 일치"].append((y, o, lim))
        print("  [%s]" % form)
        for k in sorted(G, key=lambda k: (k.startswith("  "), k)):
            summ(k, G[k], grace)
        print("   두 방식 비교(지금 상장 %d건): 값이 같음 %d · '첫 보고서'는 있는데 기간이 안 맞음 %d" % tuple(cmpn))
    rep = C.Counter(r["cik"] for r in nt if r["form"] in ("NT 10-K", "NT 10-Q") and r["filed"] >= "20240101")
    print("\n== 4. 되풀이(2024~2026): 회사 %d · 1회 %d · 2~3회 %d · 4회 이상 %d" % (
        len(rep), sum(v == 1 for v in rep.values()), sum(2 <= v <= 3 for v in rep.values()), sum(v >= 4 for v in rep.values())))


if __name__ == "__main__":
    main()
