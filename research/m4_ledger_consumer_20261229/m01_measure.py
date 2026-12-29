# -*- coding: utf-8 -*-
"""지뢰 배지 설계용 실측 — 네트워크 0, DB 는 mode=ro, 수익률은 재지 않는다.
사용: python m01_measure.py <정본 사본 폴더> [counts|bytes]   → out_counts.txt · out_bytes.txt
재료: 정본 사본(earnings_events · score_daily · cik_ticker) + m4_8k_sensor_20261227 의 색인 캐시(work/idx) · 받아 둔 원문(raw/). 뒤의 둘은 .gitignore 대상이라 이 PC 에만 있다."""
import collections as C
import csv
import datetime as dt
import glob
import gzip
import json
import os
import re
import statistics as st
import sys
from concurrent.futures import ProcessPoolExecutor

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
M4 = os.path.join(HERE, "..", "m4_8k_sensor_20261227")
sys.dont_write_bytecode = True
sys.path[:0] = [M4, HERE]
import draft_mine_badges as B                                            # noqa: E402
from common import RAW, WORK, html_to_text, index_docs, ro, wilson      # noqa: E402
from dbx import load_idx                                                 # noqa: E402
from rules_424b5 import classify, dilutive                               # noqa: E402

D = lambda s: dt.datetime.strptime(s.replace("-", "")[:8], "%Y%m%d").date()
Y0, Y1 = "20251224", "20261223"          # 최근 12개월(색인 캐시의 끝에 맞춤)


def pct(v, *ps):
    v = sorted(v)
    return " · ".join("p%d %s" % (p, format(v[min(len(v) - 1, int(p / 100 * len(v)))], ",")) for p in ps) + " · 최대 " + format(v[-1], ",")


def ci(k, n):
    a, b = wilson(k, n)
    return "%d/%d = %.0f%% [%.0f, %.0f]" % (k, n, 100 * k / max(n, 1), 100 * a, 100 * b)


def counts(src, p):
    f, o = ro(os.path.join(src, "us_fundamentals.db")), ro(os.path.join(src, "us_ohlcv.db"))
    c2t = C.defaultdict(set)
    for c, t in f.execute("select cik,ticker from cik_ticker"):
        c2t[c].add(t.replace(".", "-"))
    rank = C.defaultdict(dict)
    for d, s, r in o.execute("select date,symbol,rank from score_daily where model='us_mus_v0'"):
        rank[d][s] = r
    days = sorted(rank)
    uni = {c for c, t in c2t.items() if t & set(rank[days[-1]])}
    idx_days = sorted({r["filed"] for r in load_idx({"8-K"}, 2025) if Y0 <= r["filed"] <= Y1})
    p("유니버스 %s = %d종목 · CIK %d · 접수가 있던 날 %d일(%s ~ %s) · 점수 기록 %s ~ %s (%d일)" % (days[-1], len(rank[days[-1]]), len(uni), len(idx_days), Y0, Y1, days[0], days[-1], len(days)))

    n, e = f.execute("select count(*), sum(items is null or trim(items)='') from earnings_events where form in ('8-K','8-K/A') and filed>='2025-01-01'").fetchone()
    p("\n== 1. 8-K 항목 코드 — 원장과 같은 원천(submissions.zip 의 items) ==\n   2025-01 이후 8-K · 8-K/A %s행 중 항목이 빈 것 %d" % (format(n, ","), e))
    ev = [dict(cik=c, accn=a, form=fm, filed=fl.replace("-", "")) for c, a, fm, fl in f.execute("select cik,accn,form,filed from earnings_events where form in ('8-K','8-K/A') and (','||replace(items,' ','')||',') like '%,4.02,%'")]
    F = {"8-K 4.02": ev, "NT": load_idx({"NT 10-K", "NT 10-Q", "NT 10-K/A", "NT 10-Q/A"}, 2024), "424B5": load_idx({"424B5"}, 2024)}

    p("\n== 2. 하루 건수(고유 접수번호, 최근 12개월) ==")
    for k, rows in F.items():
        for nm, ok in (("상장 매핑", lambda c: c in c2t), ("지금 유니버스", lambda c: c in uni)):
            by = C.defaultdict(set)
            for r in rows:
                if Y0 <= r["filed"] <= Y1 and ok(r["cik"]):
                    by[r["filed"]].add(r["accn"])
            v = [len(by.get(d, ())) for d in idx_days]
            p("   %-9s %-6s 연 %5d · 하루 평균 %.2f · 0건인 날 %d · %s · 가장 몰린 날 %s" % (k, nm, sum(v), sum(v) / len(v), v.count(0), pct(v, 50, 90, 99), max(by, key=lambda d: len(by[d])) if by else "-"))

    p("\n== 3. 그날의 점수로 본 겹침(직전 점수일의 us_mus_v0, %s 이후 접수분) — 생존편향 없음 ==" % days[0])
    import bisect
    for k, rows in F.items():
        hit, seen = C.Counter(), set()
        for r in rows:
            i = bisect.bisect_left(days, r["filed"]) - 1
            if i < 0 or r["filed"] > Y1 or r["accn"] in seen:
                continue
            rk = [rank[days[i]][t] for t in c2t.get(r["cik"], ()) if t in rank[days[i]]]
            if rk:
                seen.add(r["accn"])
                hit["유니버스"] += 1
                hit["상위 200"] += min(rk) <= 200
                hit["상위 50"] += min(rk) <= 50
        nd = sum(days[0] < d <= Y1 for d in idx_days)
        p("   %-9s %d접수일: %s" % (k, nd, " · ".join("%s %d건(하루 %.2f)" % (a, hit[a], hit[a] / nd) for a in ("유니버스", "상위 200", "상위 50"))))

    p("\n== 4. 중복 — 같은 접수번호가 여러 회사에 / 같은 회사가 되풀이(상장 매핑, 최근 12개월) ==")
    for k, rows in F.items():
        a, cd, cc = C.defaultdict(set), C.Counter(), C.Counter()
        for r in rows:
            if Y0 <= r["filed"] <= Y1 and r["cik"] in c2t:
                a[r["accn"]].add(r["cik"])
                cd[r["cik"], r["filed"]] += 1
                cc[r["cik"]] += 1
        p("   %-9s 접수 %d · 두 회사 이상 %d · 같은 회사 같은 날 2건 이상 %d회사일 · 회사 %d곳 · 회사당 최다 %s" % (k, len(a), sum(len(v) > 1 for v in a.values()), sum(v > 1 for v in cd.values()), len(cc), [v for _, v in cc.most_common(5)]))

    p("\n== 5. NT 가 원장만으로 닫히나(OTHER 묶음의 10-K · 10-Q 와 대상 기간을 맞춤) ==")
    per, blank = C.defaultdict(list), 0
    for c, a, fm, fl, rp in f.execute("select cik,accn,form,filed,report_date from earnings_events where form in ('10-K','10-Q')"):
        per[c, fm].append((fl.replace("-", ""), (rp or "").replace("-", "")))
        blank += not rp
    p("   정본 10-K · 10-Q 의 대상 기간(report_date) 빈 행 %d" % blank)
    lab = {r["accn"]: r for r in json.load(open(os.path.join(WORK, "nt", "all.json"), encoding="utf-8"))}
    J, bad = [], C.Counter()
    for a, r in lab.items():
        h = open(os.path.join(RAW, "nt", a, "index.htm"), encoding="utf-8", errors="replace").read()
        m = re.search(r"Period of Report</div>\s*<div class=\"info\">([\d-]+)<", h)
        bad["NT 대상 기간 있음" if m else "NT 대상 기간 없음"] += 1
        if not m:
            continue
        q, kind = m.group(1).replace("-", ""), r["form"][3:]
        same = sorted(x for x, y in per[r["cik"], kind] if y == q)
        # 비교 기준(M4): NT 접수일 앞 20~135일에 끝난 기간의 보고서
        near = sorted((x, y) for x, y in per[r["cik"], kind] if x >= r["filed"] and 20 <= (D(r["filed"]) - D(y or "19000101")).days <= 135)
        J.append((r, q, same, near))
    p("   유니버스 · 가드 통과 NT 원문 %d건(2024-12-22 ~): %s" % (len(lab), dict(bad)))
    ex = sum(bool(s) for _, _, s, _ in J)
    nr = sum(bool(n) for _, _, _, n in J)
    p("   대상 기간이 글자까지 같은 보고서가 있음 %d · M4 방식(기간 20~135일 앞)으로 있음 %d" % (ex, nr))
    diff = [(r, q, n) for r, q, s, n in J if n and not s]
    p("   M4 방식으로만 찾는 것 %d: 기간 차이(일) %s" % (len(diff), sorted((D(n[0][1]) - D(q)).days for _, q, n in diff)))
    p("   기간이 같은데 NT 보다 먼저 접수된 보고서 %d" % sum(bool(s) and s[0] < r["filed"] for r, _, s, _ in J))
    for tol in (0, 3, 7, 10):
        k = sum(any(x >= r["filed"] and y and abs((D(y) - D(q)).days) <= tol for x, y in per[r["cik"], r["form"][3:]]) for r, q, _, _ in J)
        p("     기간 차이 ±%d일까지 허용하면 %d건 닫힘" % (tol, k))

    gap = C.Counter((D(r["filed"]) - D(q)).days for r, q, _, _ in J if not 20 <= (D(r["filed"]) - D(q)).days <= 135)
    p("   기간 말 → NT 접수일이 20 ~ 135일을 벗어난 것 %d건: 간격(일)별 %s" % (sum(gap.values()), dict(sorted(gap.items()))))

    # 초안의 규칙을 그대로 부른다
    I = lambda s: "%s-%s-%s" % (s[:4], s[4:6], s[6:8]) if s else None
    period = {r["accn"]: I(q) for r, q, _, _ in J}
    rep = C.defaultdict(list)
    for c, fm, fl, rp in f.execute("select cik,form,filed,report_date from earnings_events where form in ('10-K','10-Q','10-K/A','10-Q/A') and filed>='2024-01-01'"):
        rep[c].append(dict(form=fm, filed=fl, period=rp))
    as_row = lambda r: dict(acc=r["accn"], cik=r["cik"], form=r["form"], filed=I(r["filed"]), period=period.get(r["accn"]))
    mine = differ = old_false = late = 0
    for r, q, _, near in J:
        g = [as_row(r)]
        z = B.closing_report(g, rep[r["cik"]])
        mine += bool(z)
        differ += bool(z) and bool(near) and z.replace("-", "") != near[0][0]
        if z and B.period_of(g[0]):
            base, grace = B.LATE[r["form"]]
            simple, better = B.due(D(r["filed"]), grace), B.due(D(r["filed"]), grace, B.period_of(g[0]), base)
            late += D(z) > simple
            old_false += simple < D(z) <= better
    p("   초안의 규칙으로 닫힘 %d · M4 방식과 닫힌 날이 다른 것 %d" % (mine, differ))
    p("   'NT 접수일 + 연장일수'를 넘겨 닫힌 것 %d건 중 원래 마감일부터 세면 기한 안인 것 %d건(잘못된 '넘김' 알림이 될 뻔한 것)" % (late, old_false))

    p("\n== 6. 하루에 '열려 있는' NT 배지 수(지금 유니버스 회사 · 초안의 묶기 · 닫기 · 연장기한 규칙 · 365일이면 내림) ==")
    gs = C.defaultdict(list)
    for r in sorted((r for r in F["NT"] if r["cik"] in uni), key=lambda r: (r["filed"], r["form"].endswith("/A"))):
        x = as_row(r)
        g = next((g for g in reversed(gs[r["cik"]]) if B.same_case("LATE", g, x)), None)
        g.append(x) if g else gs[r["cik"]].append([x])
    sp = []
    for c, v in gs.items():
        for g in v:
            z, (base, grace) = B.closing_report(g, rep[c]), B.LATE[g[0]["form"].removesuffix("/A")]
            sp.append((B.day(g[0]["filed"]), B.day(z) if z else None, B.due(B.day(g[0]["filed"]), grace, B.period_of(g[0]), base)))
    A, O = [], []
    for d in idx_days:
        x = D(d)
        op = [u for a, z, u in sp if a <= x and (z is None or z > x) and (x - a).days <= B.KEEP_DAYS["LATE"]]
        A.append(len(op))
        O.append(sum(x > u for u in op))
    p("   사건 %d개(대상 기간을 모르는 NT %d건은 예비 규칙) · 열림: %s\n   그중 연장기한을 넘긴 것: %s" % (len(sp), sum(r["cik"] in uni and r["accn"] not in period for r in F["NT"]), pct(A, 10, 50, 90), pct(O, 10, 50, 90)))

    p("\n== 7. 목록만 보고 424B5 의 종류를 가를 수 있나(M4 라벨 160건: 유니버스 채점용 100 + 개발용 60 — 탐색, 표본 안) ==")
    G = [r for r in csv.DictReader(open(os.path.join(M4, "golden_424b5.csv"), encoding="utf-8-sig")) if r["split"] in ("test", "dev")]
    S = {r["accn"]: r for r in csv.DictReader(open(os.path.join(M4, "sample_424b5.csv"), encoding="utf-8"))}
    n12 = C.Counter(r["cik"] for r in F["424B5"] if Y0 <= r["filed"] <= Y1)
    k8 = C.defaultdict(set)
    for c, fl, it in f.execute("select cik,filed,items from earnings_events where form='8-K' and filed>='2025-12-20'"):
        k8[c, fl.replace("-", "")] |= set((it or "").replace(" ", "").split(","))
    T = C.defaultdict(C.Counter)
    for r in G:
        s = S[r["accn"]]
        c, dl = int(s["cik"]), dilutive(r["golden"])
        it = k8.get((c, s["filed"]), set())
        T["전체"][dl] += 1
        T["회사의 12개월 424B5 %s" % ("1~2건" if n12[c] <= 2 else "3~9건" if n12[c] <= 9 else "10건 이상")][dl] += 1
        T["같은 날 8-K %s" % ("없음" if not it else "있음 · 1.01 포함" if "1.01" in it else "있음 · 1.01 없음")][dl] += 1
    for k in sorted(T):
        p("   %-28s 보통주가 느는 발행 %s" % (k, ci(T[k][True], sum(T[k].values()))))


def nbytes(p):
    def show(nm, v, g):
        p("   %-34s n=%3d · 원본 중앙 %s · %s · 평균 %s | 압축 전송(gzip 어림) 중앙 %s · p90 %s" % (nm, len(v), format(int(st.median(v)), ","), pct(v, 90), format(int(st.mean(v)), ","), format(int(st.median(g)), ","), format(sorted(g)[int(.9 * len(g))], ",")))
    p("== 1. 본 문서 크기(바이트, 받아 둔 원문) ==")
    docs = {}
    for kind, pre in (("424b5", "424B5"), ("nt", "NT"), ("402", "8-K")):
        v, g = [], []
        for d in sorted(glob.glob(os.path.join(RAW, kind, "*"))):
            x = [z for z in index_docs(open(os.path.join(d, "index.htm"), "rb").read()) if z[1].startswith(pre)]
            fp = os.path.join(d, x[0][2]) if x else ""
            if x and os.path.exists(fp):
                b = open(fp, "rb").read()
                v.append(len(b))
                g.append(len(gzip.compress(b, 6)))
                docs[kind, os.path.basename(d)] = b
        show({"424b5": "424B5 본 문서", "nt": "NT 본 문서", "402": "4.02 가 든 8-K 본 문서"}[kind], v, g)
    p("\n== 2. 424B5: 앞부분만 받아도 분류가 같은가(골든 190건: 유니버스 채점 100 · 밖 30 · 개발 60) ==")
    G = {r["accn"]: r for r in csv.DictReader(open(os.path.join(M4, "golden_424b5.csv"), encoding="utf-8-sig"))}
    g = sorted(len(gzip.compress(docs[k][: 128 * 1024], 6)) for k in docs if k[0] == "424b5")
    p("   앞 128KB 의 압축 전송 어림: 중앙 %s · p90 %s바이트" % (format(int(st.median(g)), ","), format(g[int(.9 * len(g))], ",")))
    todo = [(kb, a) for kb in CUTS for a in G if ("424b5", a) in docs]
    with ProcessPoolExecutor(8) as ex:
        got = dict(zip(todo, ex.map(cut_one, [(docs["424b5", a], kb) for kb, a in todo], chunksize=8)))
    for kb in CUTS:
        z = [(G[a], *got[k, a]) for k, a in todo if k == kb]
        p("   %-7s 규칙 결과가 전문과 같음 %d/%d · 골든과 7종 일치 %d · 희석 여부 일치 %d · 글자 5,000자가 안 나온 문서 %d" % (
            "%dKB" % kb if kb else "전문", sum(k == r["rule"] for r, k, _ in z), len(z), sum(k == r["golden"] for r, k, _ in z), sum(dilutive(k) == dilutive(r["golden"]) for r, k, _ in z), sum(x for _, _, x in z)))
    p("\n== 3. 4.02 구획 · NT 사유가 앞 128KB 안에 있나 ==")
    hit = [len(re.findall(r"item\s*4\.02|non-reliance on previously issued", html_to_text(docs[k][: 128 * 1024]), re.I)) > 0 for k in docs if k[0] == "402"]
    p("   4.02 제목이 앞 128KB 안에 있음 %d/%d · NT 본 문서가 128KB 이하 %d/%d" % (sum(hit), len(hit), sum(len(docs[k]) <= 128 * 1024 for k in docs if k[0] == "nt"), sum(k[0] == "nt" for k in docs)))


CUTS = (32, 64, 128, 256, None)


def cut_one(job):
    b, kb = job
    t = html_to_text(b[: kb * 1024] if kb else b)
    return classify(t)[0], len(t) < 5000 and bool(kb) and len(b) > kb * 1024


if __name__ == "__main__":
    what = sys.argv[2] if len(sys.argv) > 2 else "both"
    for nm, fn in (("counts", lambda p: counts(sys.argv[1], p)), ("bytes", nbytes)):
        if what in (nm, "both"):
            with open(os.path.join(HERE, "out_%s.txt" % nm), "w", encoding="utf-8", newline="\n") as fh:
                fn(lambda *a: (print(*a), print(*a, file=fh)))
