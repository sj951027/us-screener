# -*- coding: utf-8 -*-
"""424B5 분류기 채점(골든 = 독립 판독 2벌) → out_score_424b5.txt, golden_424b5.csv · 4.02/NT 판독 집계 → out_noise.txt. 사용: python s15_score_mines.py <DB 폴더>"""
import collections as C
import csv
import datetime as dt
import json
import os
import re
import sys

from common import HERE, LABELS, WORK, bucket, to_et, wilson
from dbx import DB, load_idx
from rules_424b5 import classify

# 판독자가 빠뜨린 1건(0001726978-26-000072)은 원문을 직접 읽고 달았다: 회사 결론 · 수수료 인식 오류 · 재작성 · 비용이 줄고 이익이 는다고 적음
# N231(0001871638-26-000094)은 제목 번호를 'Item 5.02'로 잘못 적은 진짜 4.02 — 첫 추출에서 빈 구획으로 넘어가 '잘못 붙임'으로 라벨됐던 것을 원문을 읽고 고쳤다
MANUAL = {"N231": dict(id="N231", who="company_4_02a", cause="misconduct_or_investigation", noise="real", restates=True, income_effect="mixed_or_unknown", quote="", note="직접 판독"),
          "N215": dict(id="N215", who="company_4_02a", cause="accounting_error", noise="real", restates=True, income_effect="earnings_understated", quote="", note="직접 판독")}

KIND = ["debt", "atm", "common", "preferred", "convertible", "resale", "other"]


def load(n):
    return {r["id"]: r for r in json.load(open(os.path.join(LABELS, "read_%s.json" % n), encoding="utf-8"))}


def f(k, n):
    lo, hi = wilson(k, n)
    return "%3d/%-3d %5.1f%% [%.0f, %.0f]" % (k, n, 100 * k / n, 100 * lo, 100 * hi) if n else "0/0 -"


def naive(t):
    """비교용 단순 규칙: 앞 5,000자에서 notes/debentures 가 common stock/shares 보다 많으면 채권."""
    t = t[:5000]
    return len(re.findall(r"\bnotes?\b|\bdebentures?\b", t, re.I)) > len(re.findall(r"common (?:stock|shares?)|ordinary shares|\bshares\b", t, re.I))


def s424(out):
    A, B, D = load("F_A"), load("F_B"), load("F_D")
    S = {r["id"]: r for r in csv.DictReader(open(os.path.join(HERE, "sample_424b5.csv"), encoding="utf-8"))}
    J = json.load(open(os.path.join(WORK, "424b5", "all.json"), encoding="utf-8"))
    T = {i: J[i]["text"] for i in J}
    p = lambda *a: print(*a, file=out)
    dil = lambda k: k in ("atm", "common")
    rows = []
    for name, ids in (("유니버스 채점용", [i for i in sorted(A) if i[0] == "T"]), ("유니버스 밖 채점용(참고)", [i for i in sorted(A) if i[0] == "X"])):
        g = {i: A[i]["kind"] for i in ids}
        p("== %s n=%d · 두 판독 일치 %s · 정답 구성 %s" % (name, len(ids), f(sum(A[i]["kind"] == B[i]["kind"] for i in ids), len(ids)), dict(C.Counter(g.values()).most_common())))
        for n in (1500, 3000, 5000, 10000):
            P = {i: classify(T[i], n)[0] for i in ids}
            p("   앞 %5d자: 7종 일치 %s · 보통주 희석 정밀도 %s · 재현율 %s" % (n, f(sum(P[i] == g[i] for i in ids), len(ids)), f(sum(dil(P[i]) and dil(g[i]) for i in ids), sum(dil(P[i]) for i in ids)), f(sum(dil(P[i]) and dil(g[i]) for i in ids), sum(dil(g[i]) for i in ids))))
        P = {i: classify(T[i]) for i in ids}
        for k in KIND:
            np_, ng, tp = sum(P[i][0] == k for i in ids), sum(g[i] == k for i in ids), sum(P[i][0] == k == g[i] for i in ids)
            if np_ or ng:
                p("     %-11s 정밀도 %s · 재현율 %s" % (k, f(tp, np_), f(tp, ng)))
        bd = [i for i in ids if g[i] == "debt" or dil(g[i])]
        p("   채권 vs 보통주(ATM 포함)만 %d건: 우리 규칙 %s · 단순 규칙 %s" % (len(bd), f(sum(dil(P[i][0]) == dil(g[i]) and (P[i][0] == "debt") == (g[i] == "debt") for i in bd), len(bd)), f(sum(naive(T[i]) == (g[i] == "debt") for i in bd), len(bd))))
        su = [i for i in ids if P[i][1]]
        p("   '자신 있음' %d건 중 맞음 %s · 틀린 건: %s" % (len(su), f(sum(P[i][0] == g[i] for i in su), len(su)), [(i, g[i], P[i]) for i in ids if P[i][0] != g[i]]))
        debt = [i for i in ids if g[i] == "debt"]
        sn = [i for i in debt if re.search(r"autocall|barrier|buffer|contingent coupon|market[- ]linked|linked to|callable", T[i][:4000], re.I)]
        p("   채권 중 구조화·콜러블 노트로 보이는 것 %d/%d · 발행사 상위 %s" % (len(sn), len(debt), C.Counter(S[i]["name"] for i in debt).most_common(3)))
        b = C.Counter(bucket(dt.datetime.fromisoformat(J[i]["accepted_et"])) for i in ids)
        p("   접수 시각(동부) 전체", dict(sorted(b.items())), "· 희석만", dict(sorted(C.Counter(bucket(dt.datetime.fromisoformat(J[i]["accepted_et"])) for i in ids if dil(g[i])).items())))
        rows += [(i, S[i]["split"], S[i]["accn"], S[i]["name"], g[i], P[i][0], int(P[i][1]), A[i]["certainty"], A[i]["quote"][:200]) for i in ids]
    rows += [(i, "dev", S[i]["accn"], S[i]["name"], D[i]["kind"], classify(T[i])[0], int(classify(T[i])[1]), D[i]["certainty"], D[i]["quote"][:200]) for i in sorted(D)]
    with open(os.path.join(HERE, "golden_424b5.csv"), "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "split", "accn", "name", "golden", "rule", "rule_sure", "certainty", "quote"])
        w.writerows(rows)


def noise(out, db):
    p = lambda *a: print(*a, file=out)
    pc = lambda c, n: {k: "%d (%.0f%%)" % (v, 100 * v / n) for k, v in c.most_common()}
    E = sorted(json.load(open(os.path.join(WORK, "402", "all.json"), encoding="utf-8")), key=lambda r: r["accepted"])
    L = dict(load("402"), **MANUAL)
    J = [dict(E[int(i[1:])], **L[i]) for i in sorted(L)]
    miss = [i for i in range(len(E)) if "N%03d" % i not in L]
    p("== 4.02 본문 판독(2024-12-22 ~ 2026-12-21, 상장 회사) %d건 중 %d건 라벨 · 라벨 빠짐 %s" % (len(E), len(J), miss))
    for nm, z in (("상장 전체", J), ("유니버스 또는 접수일 가드 통과", [r for r in J if r["uni"] or r["guard"]])):
        n = len(z)
        p("  [%s] n=%d (8-K/A %d)" % (nm, n, sum(r["form"] == "8-K/A" for r in z)))
        for k in ("who", "cause", "noise", "income_effect"):
            p("     %-13s %s" % (k, pc(C.Counter(r[k] for r in z), n)))
        p("     재작성한다고 적음 %s" % f(sum(r["restates"] for r in z), n))
        p("     양식×노이즈", dict(C.Counter((r["form"], r["noise"]) for r in z).most_common(8)))
    N = sorted(json.load(open(os.path.join(WORK, "nt", "all.json"), encoding="utf-8")), key=lambda r: (r["filed"], r["accn"]))
    L = load("NT")
    J = [dict(N[int(i[1:])], **L[i]) for i in sorted(L)]
    p("\n== NT 본문 판독(2024-12-22 ~ 2026-12-23, 유니버스 또는 접수일 가드 통과) %d건 · 회사 %d" % (len(J), len({r["cik"] for r in J})))
    for nm, z in (("전체", J), ("NT 10-Q", [r for r in J if r["form"] == "NT 10-Q"]), ("NT 10-K", [r for r in J if r["form"] == "NT 10-K"]), ("접수일 가드 통과 · 사업회사", [r for r in J if r["guard"] and r["entity"] == "operating"])):
        n = len(z)
        p("  [%s] n=%d" % (nm, n))
        for k in ("entity", "reason", "results_change", "expects_in_extension"):
            p("     %-20s %s" % (k, pc(C.Counter(r[k] for r in z), n)))
        p("     접수 시각", pc(C.Counter(bucket(dt.datetime.fromisoformat(r["accepted_et"])) for r in z), n))
    per, ix = load_idx({"10-K", "10-KT", "10-Q", "10-QT"}, 2024), C.defaultdict(list)
    for r in per:
        ix[r["cik"], r["form"][:4]].append(r["filed"])
    for v in ix.values():
        v.sort()
    d = lambda s: dt.datetime.strptime(s, "%Y%m%d")
    rep = C.defaultdict(list)                          # 대상 기간을 맞춘다: NT 앞 20~135일에 끝난 기간의 보고서. DB 가 끝난 뒤 접수분만 색인으로 보충
    for c, form, fl, rp in db.f.execute("select cik,form,filed,report_date from earnings_events where form in ('10-K','10-Q')"):
        rep[c, form].append((fl.replace("-", ""), (rp or "").replace("-", "")))
    last = max(x[0] for v in rep.values() for x in v)
    day = lambda f, n: (d(f) - dt.timedelta(days=n)).strftime("%Y%m%d")
    G, firms = C.defaultdict(list), C.defaultdict(set)
    for r in J:
        k = (r["cik"], r["form"][3:])
        v = sorted([a for a, b in rep.get(k, []) if a >= r["filed"] and day(r["filed"], 135) <= b <= day(r["filed"], 20)] or [x for x in ix.get(k, []) if x >= r["filed"] and x > last])
        n = (d(v[0]) - d(r["filed"])).days if v else 9999
        heavy = "무거운 사유(재작성·조사)" if r["reason"] in ("restatement_or_error", "investigation") else "그 밖"
        G[r["form"], heavy].append(n)
        firms[r["form"], heavy].add(r["cik"])
        G[r["form"], "회사가 '연장기한 안 제출'을 예상함" if r["expects_in_extension"] == "yes" else "예상한다고 적지 않음"].append(n)
    p("  [사유별 해소 일수 — NT 접수일 → 대상 기간이 맞는 정기보고서]")
    for k in sorted(G):
        v = sorted(G[k])
        w7 = sum(x <= 7 for x in v)
        p("     %-8s %-26s n=%3d 중앙 %s일 · p75 %s일 · 30일 넘거나 미해소 %s · 7일 안 %d%s" % (k[0], k[1], len(v), v[len(v) // 2], v[int(.75 * len(v))] if v[int(.75 * len(v))] < 9999 else "미해소", f(sum(x > 30 for x in v), len(v)), w7, " · 회사 %d" % len(firms[k]) if k in firms else ""))
    json.dump([{k: r[k] for k in ("cik", "accn", "form", "filed", "reason", "entity", "guard", "uni", "expects_in_extension")} for r in J], open(os.path.join(WORK, "nt", "labeled.json"), "w"))


if __name__ == "__main__":
    with open(os.path.join(HERE, "out_score_424b5.txt"), "w", encoding="utf-8") as fh:
        s424(fh)
    with open(os.path.join(HERE, "out_noise.txt"), "w", encoding="utf-8") as fh:
        noise(fh, DB(sys.argv[1]))
