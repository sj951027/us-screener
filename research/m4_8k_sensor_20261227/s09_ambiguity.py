# -*- coding: utf-8 -*-
"""'규칙으로 충분한 것 vs 읽어야 아는 것' 비율: 채점용 100건의 전망 문장과 문서. → out_ambiguity.txt. 사용: python s09_ambiguity.py"""
import collections as C
import csv
import datetime as dt
import json
import os
import re

import rules as R
from common import HERE, WORK, wilson
from s07_score_8k import golden

# 규칙(v1)이 틀린 25건을 원문을 직접 읽고 나눈 것
FIXABLE = "T006 T032 T040 T046 T051 T053 T054 T058 T062 T065 T067 T069 T080 T083 T085 T095".split()     # 표 머리·줄바꿈·면책 문구·'작년 대비' 같은 모양 문제
BORDER = "T008 T014 T015 T017 T025 T053 T085 T095".split()                                                # 어느 쪽으로도 볼 수 있는 경계 건
MEANING = "T003 T008 T014 T015 T017 T020 T025 T035 T063".split()                                       # 지표 사이 경중·지난 발표 회상·말 없이 바뀐 전망 등 뜻을 읽어야 함
SOFT = re.compile(r"\b(?:updat\w+|revis\w+|adjusting|now (?:expects?|anticipates?|projects?|estimates?|expected)|to now be)\b", re.I)


def kind(s, filed):
    g = re.search(r"\b" + R.G + r"\b", s, re.I)
    if R.BOILER.search(s) or R.RATING.search(s):
        return None
    num = bool(re.search(r"\d", s) and (R.spans(s) or R.singles(s)))
    if not g and not (num and R.ACT.search(s) and R.fut_period(s, filed) and (R.PROFIT.search(s) or R.COST.search(s)) and not R.PASTQ.search(s)):
        return None
    if re.search(r"dividend|repurchase", s, re.I):
        return None
    if g and R.PASTCMP.search(s):
        return "지난 기간 실적을 전망과 견줌"
    t = R.PASTCMP.sub(" ", s)
    d = [k for k in ("up", "down", "same", "wd") if R.P[k].search(t)]
    if len(d) == 1 or R.cmp_pairs(s):
        return "방향 말·이전/새 숫자가 한 문장에"
    if len(d) > 1:
        return "방향 말이 둘 이상 섞임"
    if SOFT.search(s):
        return "'updated/now expects' — 바뀌었으나 방향이 안 적힘"
    if num:
        return "숫자 전망만(비교 없음)"
    return "숫자도 방향도 없는 언급"


def main():
    G = golden()
    X = json.load(open(os.path.join(WORK, "rules_test.json"), encoding="utf-8"))
    F = {r["id"]: dt.date.fromisoformat(r["filed"]) for r in csv.DictReader(open(os.path.join(HERE, "sample_8k.csv"), encoding="utf-8"))}
    c, tot, docs = C.Counter(), 0, C.defaultdict(set)
    for i in G:
        for s, tab in R.sentences(open(os.path.join(WORK, "8k_read", i + ".txt"), encoding="utf-8").read()):
            tot += not tab
            k = None if tab or len(s) > 900 else kind(s, F[i])
            if k:
                c[k] += 1
                docs[k].add(i)
    n = sum(c.values())
    print("== 문장 단위: 채점용 100건 본문 문장 %d개 중 전망 관련 %d개(%.1f%%)" % (tot, n, 100 * n / tot))
    for k, v in c.most_common():
        print("   %-44s %4d (%.0f%%) · 문서 %d건" % (k, v, 100 * v / n, len(docs[k])))
    k0 = "방향 말·이전/새 숫자가 한 문장에"
    print("   그 종류의 문장이 있는 문서 %d건 중 규칙의 문서 방향이 맞은 것 %d" % (len(docs[k0]), sum(G[i]["guidance"] == X[i]["guidance"] for i in docs[k0])))
    wrong = [i for i in G if G[i]["guidance"] != X[i]["guidance"]]
    assert sorted(wrong) == sorted(FIXABLE + MEANING), sorted(set(wrong) ^ set(FIXABLE + MEANING))
    w = lambda k, m=100: "%d/%d = %.0f%% [%.0f, %.0f]" % (k, m, 100 * k / m, 100 * wilson(k, m)[0], 100 * wilson(k, m)[1])
    print("== 문서 단위(가이던스 방향)")
    print("   지금 규칙이 맞힘", w(100 - len(wrong)))
    lo, hi = len(set(MEANING) - set(BORDER)), len(set(MEANING) | set(BORDER))
    print("   틀림 — 뜻을 읽어야 함 %d건(경계 건을 옮기면 %d~%d) · 모양 문제 %d건(%d~%d) — 작성자 1명의 사후 분류" % (len(MEANING), lo, hi, len(FIXABLE), len(wrong) - hi, len(wrong) - lo))
    s = lambda i: X[i]["guidance_sure"]
    print("   '자신 있음'인데 틀림(스스로 걸러 내지 못하는 오류)", w(sum(s(i) for i in wrong), sum(s(i) for i in G)))
    n0 = [i for i in G if X[i]["guidance"] == "none"]
    print("   규칙이 '가이던스 없음'이라 한 문서", w(len(n0)), "· 그중 실제로 있던 것", w(sum(G[i]["guidance"] != "none" for i in n0), len(n0)),
          "· 놓친 것의 정답", dict(C.Counter(G[i]["guidance"] for i in n0 if G[i]["guidance"] != "none")))
    print("   판독자가 'high' 로 적지 않은 문서(사람도 애매)", w(sum(G[i]["cert"] != "high" for i in G)), "· 두 판독자가 갈림", w(sum(not G[i]["agree"] for i in G)))
    bb = [i for i in G if X[i]["buyback"] != "none" or not X[i]["buyback_sure"]]
    print("== 자사주: 규칙이 '승인 있음' 또는 '자신 없음'이라 한 문서", w(len(bb)), "· 나머지 %d건 중 틀림 %d" % (100 - len(bb), sum(G[i]["buyback"] != "none" for i in G if i not in bb)))


if __name__ == "__main__":
    main()
