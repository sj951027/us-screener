# -*- coding: utf-8 -*-
"""골든 라벨 확정 → golden_8k.csv, 규칙 채점 → out_score_8k.txt. 사용: python s07_score_8k.py
정답 = 판독자 A·B 가 같으면 그 값, 다르면 ADJ(직접 읽고 정함). 규칙은 FROZEN.sha256 의 v1(rules.py) · v0(rules_v0_frozen.py)."""
import collections as C
import csv
import importlib
import json
import os

from common import HERE, LABELS, WORK, wilson

# 판독자 둘이 갈린 건 — 매출·이익 지표에 비교가 없고 설비투자·비용만 '유지'면 new_only, 이미 발표한 투자 계획 소개는 가이던스가 아님
ADJ = {"T014": "new_only", "T039": "none", "T081": "new_only"}
# 판독 완료 알림에 라벨이 보였던 채점용 문서(v0 를 쓴 뒤, v1 을 고치기 전)
EXPOSED = "T001 T003 T004 T010 T020 T029 T032 T041 T042 T043 T052 T054 T057 T058 T072 T085".split()
DIRS = ["raised", "maintained", "lowered", "mixed", "withdrawn", "new_only", "none"]


def load(n):
    return {r["id"]: r for r in json.load(open(os.path.join(LABELS, "read_%s.json" % n), encoding="utf-8"))}


def golden():
    A, B, out = load("A"), load("B"), {}
    for i in sorted(A):
        a, b = A[i], B[i]
        g = a["guidance"] if a["guidance"] == b["guidance"] else ADJ[i]
        s = a if a["guidance"] == g else b
        assert a["buyback"] == b["buyback"]
        out[i] = dict(guidance=g, basis=s["guidance_basis"], agree=a["guidance"] == b["guidance"], cert=min(a["certainty"], b["certainty"], key=["low", "medium", "high"].index),
                      buyback=a["buyback"], bb_amount=a["buyback_amount_musd"], bb_total=a["buyback_total_musd"], bb_shares=a["buyback_shares_m"], bb_basis=a["buyback_basis"],
                      mention=a["buyback_mention"] or b["buyback_mention"], quote=(s["guidance_quotes"] or [""])[0], bb_quote=(a["buyback_quotes"] or [""])[0] if a["buyback"] != "none" else "")
    return out


def prf(P, G, cls):
    tp = sum(p == cls and g == cls for p, g in zip(P, G))
    return tp, sum(p == cls for p in P), sum(g == cls for g in G)


def fmt(k, n):
    lo, hi = wilson(k, n)
    return "%3d/%-3d %5.1f%% [%.0f, %.0f]" % (k, n, 100 * k / n, 100 * lo, 100 * hi) if n else "  0/0     -"


def main():
    G = golden()
    S = {r["id"]: r for r in csv.DictReader(open(os.path.join(HERE, "sample_8k.csv"), encoding="utf-8")) if r["split"] == "test"}
    with open(os.path.join(HERE, "golden_8k.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["id", "ticker", "tier", "sector", "accn", "guidance", "guidance_basis", "readers_agree", "certainty", "buyback", "buyback_amount_musd", "buyback_total_musd", "buyback_shares_m", "buyback_basis", "guidance_quote", "buyback_quote"])
        for i, g in G.items():
            s = S[i]
            w.writerow([i, s["ticker"], s["tier"], s["sector"], s["accn"], g["guidance"], g["basis"], int(g["agree"]), g["cert"], g["buyback"], g["bb_amount"], g["bb_total"], g["bb_shares"], g["bb_basis"], g["quote"][:300], g["bb_quote"][:300]])
    ids = list(G)
    texts = {i: open(os.path.join(WORK, "8k_read", i + ".txt"), encoding="utf-8").read() for i in ids}
    print("골든 100건 · 가이던스", dict(C.Counter(g["guidance"] for g in G.values())), "· 자사주", dict(C.Counter(g["buyback"] for g in G.values())))
    for ver, mod in (("v1(개발용으로 고친 최종)", "rules"), ("v0(채점 라벨 일부 노출 전에 얼린 초판)", "rules_v0_frozen")):
        m = importlib.import_module(mod)
        R = {i: m.extract(texts[i], S[i]["filed"]) for i in ids}
        if mod == "rules":
            json.dump(R, open(os.path.join(WORK, "rules_test.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        P, T = [R[i]["guidance"] for i in ids], [G[i]["guidance"] for i in ids]
        print("\n==== 규칙 %s ====" % ver)
        ok = [p == t for p, t in zip(P, T)]
        print("가이던스 7종 정확 일치 ", fmt(sum(ok), 100))
        gd = [i for i in ids if G[i]["guidance"] != "none"]
        print("  가이던스가 있는 문서만", fmt(sum(R[i]["guidance"] == G[i]["guidance"] for i in gd), len(gd)))
        rest = [i for i in ids if i not in EXPOSED]
        print("  노출된 %d건을 뺀 정확 일치" % len(EXPOSED), fmt(sum(R[i]["guidance"] == G[i]["guidance"] for i in rest), len(rest)))
        for c in DIRS:
            tp, np_, ng = prf(P, T, c)
            print("  %-10s 정밀도 %s · 재현율 %s" % (c, fmt(tp, np_), fmt(tp, ng)))
        chg = lambda x: x in ("raised", "lowered", "mixed", "withdrawn")
        print("  [묶음] 가이던스 있음/없음 정밀도 %s · 재현율 %s" % (fmt(sum(p != "none" and t != "none" for p, t in zip(P, T)), sum(p != "none" for p in P)), fmt(sum(p != "none" and t != "none" for p, t in zip(P, T)), sum(t != "none" for t in T))))
        print("  [묶음] 바뀜(상향·하향·혼합·철회) 정밀도 %s · 재현율 %s" % (fmt(sum(chg(p) and chg(t) for p, t in zip(P, T)), sum(map(chg, P))), fmt(sum(chg(p) and chg(t) for p, t in zip(P, T)), sum(map(chg, T)))))
        su = [i for i in ids if R[i]["guidance_sure"]]
        un = [i for i in ids if not R[i]["guidance_sure"]]
        e = lambda z: sum(R[i]["guidance"] == G[i]["guidance"] for i in z)
        print("  규칙이 '자신 있음'이라 한 %d건 중 맞음 %s · '자신 없음' %d건 중 맞음 %s" % (len(su), fmt(e(su), len(su)), len(un), fmt(e(un), len(un))))
        PB, TB = [R[i]["buyback"] for i in ids], [G[i]["buyback"] for i in ids]
        yes = lambda x: x != "none"
        print("자사주 승인·증액 있음: 정밀도 %s · 재현율 %s" % (fmt(sum(yes(p) and yes(t) for p, t in zip(PB, TB)), sum(map(yes, PB))), fmt(sum(yes(p) and yes(t) for p, t in zip(PB, TB)), sum(map(yes, TB)))))
        print("  신규/증액 구분까지 일치", fmt(sum(p == t for p, t in zip(PB, TB) if yes(t)), sum(map(yes, TB))))
        am = [i for i in ids if yes(G[i]["buyback"]) and yes(R[i]["buyback"])]
        eq = lambda i: any(a is not None and b is not None and abs(a - b) < 0.006 * max(a, 1) for a, b in ((G[i]["bb_amount"], R[i]["amount_musd"]), (G[i]["bb_shares"], R[i]["shares_m"]))) or \
            (G[i]["bb_amount"] is None and G[i]["bb_total"] is not None and R[i]["total_musd"] == G[i]["bb_total"] and R[i]["amount_musd"] is None)
        print("  금액(또는 주식 수) 일치", fmt(sum(map(eq, am)), len(am)))
        sb = [i for i in ids if R[i]["buyback_sure"]]
        print("  자신 있음 %d건 중 맞음 %s · 자신 없음 %d건" % (len(sb), fmt(sum(R[i]["buyback"] == G[i]["buyback"] for i in sb), len(sb)), 100 - len(sb)))
        if mod == "rules":
            print("  시총 층별 가이던스 일치:", {k: fmt(sum(R[i]["guidance"] == G[i]["guidance"] for i in ids if S[i]["tier"] == k), sum(S[i]["tier"] == k for i in ids)) for k in "LMS"})
            print("  정답 근거 종류별 일치:", {k: "%d/%d" % (sum(R[i]["guidance"] == G[i]["guidance"] for i in ids if G[i]["basis"] == k), n) for k, n in C.Counter(g["basis"] for g in G.values()).items()})
            print("  혼동(정답→규칙):", dict(C.Counter("%s→%s" % (G[i]["guidance"], R[i]["guidance"]) for i in ids if G[i]["guidance"] != R[i]["guidance"])))


if __name__ == "__main__":
    main()
