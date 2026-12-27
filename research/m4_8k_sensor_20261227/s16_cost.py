# -*- coding: utf-8 -*-
"""토큰 길이 분포(실측 환산)와 연 비용 재산출. 사용: python s16_cost.py <DB 폴더>  → out_cost.txt, tokens_8k.csv
단가: platform.claude.com/docs/en/about-claude/pricing (2026-12-28 확인, 100만 토큰당 USD)."""
import collections as C
import csv
import glob
import json
import os
import statistics as st
import sys

from common import HERE, LABELS, WORK, split_tables
from dbx import DB
from s03_texts import pick991
from s08_tokens import tokens

# 입력, 출력, 캐시 읽기 — Haiku 5.5 는 프롬프트 10만 토큰 초과면 5배
PRICE = {"Haiku 5.5": (0.10, 0.50, 0.01), "Sonnet 5.6": (2, 10, 0.10), "Opus 5.6": (4, 20, 0.20)}
OLD_N, OLD_D, OLD_S, OLD_O = 48000, 8000, 3000, 600


def cost(m, fixed, doc, out, batch, cache):
    a, b, c = PRICE[m]
    k = (0.5 if batch else 1) * (5 if m.startswith("Haiku") and fixed + doc > 100000 else 1)
    return k * (fixed * (c if cache else a) + doc * a + out * b) / 1e6


def main():
    K = json.load(open(os.path.join(HERE, "token_fit.json")))
    A = json.load(open(os.path.join(WORK, "8k", "all.json"), encoding="utf-8"))
    S = list(csv.DictReader(open(os.path.join(HERE, "sample_8k.csv"), encoding="utf-8")))
    rows = []
    for s in S:
        ps = A[s["id"]]["parts"]
        e = pick991(ps)
        m = "\n".join(x["text"] for x in ps if x["type"].startswith("8-K") and x["text"])
        t = e["text"] if e else ""
        o = [x["text"] for x in ps if x["type"].startswith("EX-99") and x["text"] and x is not e]
        T = lambda z: round(tokens(z, K)) if z else 0
        rows.append(dict(id=s["id"], tier=s["tier"], sector=s["sector"], main=T(m), ex991=T(t), ex991_prose=T(split_tables(t)[0]), other=sum(map(T, o)), full=T(m) + T(t)))
    with open(os.path.join(HERE, "tokens_8k.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    q = lambda v, p: sorted(v)[min(len(v) - 1, int(p * len(v)))]
    pop = dict((a, int(b)) for a, b in list(csv.reader(open(os.path.join(HERE, "population_8k.csv"))))[1:])
    W = {r["id"]: pop[r["tier"]] / sum(x["tier"] == r["tier"] for x in rows) for r in rows}
    wm = lambda k: sum(r[k] * W[r["id"]] for r in rows) / sum(W.values())
    print("== 토큰 길이(180건, 신형 토크나이저 환산) — 중앙 / p75 / p90 / 최대 / 평균(시총 층 비중으로 가중)")
    for k, n in (("ex991", "EX-99.1 전체"), ("ex991_prose", "EX-99.1 표 뺀 본문"), ("main", "8-K 본문"), ("full", "8-K 본문 + EX-99.1"), ("other", "그 밖의 EX-99.x(발표 자료 등)")):
        v = [r[k] for r in rows if k != "ex991" or r[k]]
        print("   %-26s %6d %6d %6d %7d %7.0f   n=%d%s" % (n, q(v, .5), q(v, .75), q(v, .9), max(v), wm(k), len(v), " · 있는 문서 %d건, 있는 것만 중앙 %d" % (sum(x > 0 for x in v), q([x for x in v if x], .5)) if k == "other" else ""))
    for t in "LMS":
        v = [r["full"] for r in rows if r["tier"] == t]
        print("     시총 %s: 중앙 %d · p90 %d (n=%d)" % (t, q(v, .5), q(v, .9), len(v)))
    chars = {r["id"]: sum(len(x["text"]) for x in A[r["id"]]["parts"] if x["text"] and (x["type"].startswith("8-K") or x is pick991(A[r["id"]]["parts"]))) for r in rows}
    print("   글자당: 전체 %.2f글자/토큰 ('글자÷4' 어림은 실제의 %.0f%%)" % (sum(chars.values()) / sum(r["full"] for r in rows), 100 * sum(chars.values()) / 4 / sum(r["full"] for r in rows)))

    fixed = round(tokens(open(os.path.join(HERE, "sensor_prompt.txt"), encoding="utf-8").read(), K) + tokens(open(os.path.join(HERE, "sensor_schema.json"), encoding="utf-8").read(), K))
    outs = []
    for n in "AB":                                     # 이 스키마로 옮겨 적은 답의 크기: 판독 답(지표별 항목 + 인용)으로 어림
        for r in json.load(open(os.path.join(LABELS, "read_%s.json" % n), encoding="utf-8")):
            d = dict(schema_version="m4_guidance_buyback_v1", doc_id=r["id"] + "x" * 17, guidance=dict(direction=r["guidance"], changed_but_direction_unstated=False, basis=r["guidance_basis"], items=[
                dict(metric=m["metric"], period=m["period"], prior_low="1.60", prior_high="1.65", new_low="1.66", new_high="1.69", unit="USD billions", direction=m["direction"],
                     quote=(r["guidance_quotes"] or [""])[min(i, len(r["guidance_quotes"]) - 1)]) for i, m in enumerate(r["guidance_metrics"])]),
                buyback=dict(action=r["buyback"], amount=None, total_after=None, shares=None, approved_date_text=None, quote=(r["buyback_quotes"] or [None])[0] if r["buyback"] != "none" else None))
            outs.append(tokens(json.dumps(d), K))
    out = round(st.mean(outs))
    print("\n== 고정 프롬프트(지시문 + 스키마) %d 토큰 · 답 평균 %d · p90 %d 토큰(JSON 기호가 많아 계수 오차가 본문보다 클 수 있음 · 생각 토큰 제외)" % (fixed, out, q(outs, .9)))
    db = DB(sys.argv[1])
    day, N = C.Counter(), set()
    for c, a, f in db.f.execute("select cik,accn,filed from earnings_events where form='8-K' and is_earnings=1 and filed>='2025-12-22' and filed<='2026-12-21'"):
        if c in db.ucik and a not in N:
            N.add(a)
            day[f] += 1
    n = len(N)
    print("== 유니버스 실적 8-K(2.02) 12개월(2025-12-22 ~ 2026-12-21): %d건 · 가장 많은 날 %s" % (n, day.most_common(2)))
    X = [(r["full"], W[r["id"]] / sum(W.values())) for r in rows]
    R = json.load(open(os.path.join(WORK, "rules_test.json"), encoding="utf-8"))
    keep = sum(not (v["guidance"] == "none" and v["buyback"] == "none" and v["buyback_sure"]) for v in R.values()) / len(R)      # 가이던스도 자사주 후보도 없는 문서만 뺀다
    over = sum(w for d, w in X if d + fixed > 100000)
    ann = lambda m, b, c, o, s=1.0: n * s * sum(w * cost(m, fixed, d, o, b, c) for d, w in X)
    print("   프롬프트가 10만 토큰을 넘는 비율(Haiku 5배 구간) %.2f%%" % (100 * over))
    print("\n== 연 비용(USD) — 실적 8-K 전량, 본문 + EX-99.1 전체 입력, 문서별 실제 길이로 합산")
    print("   %-11s %8s %8s %10s | %14s %14s | %12s | %10s" % ("모델", "그대로", "배치", "배치+캐시", "생각 +1,000", "생각 +3,000", "규칙이 거른 뒤", "3년 백필"))
    for m in PRICE:
        print("   %-11s %8.2f %8.2f %10.2f | %14.2f %14.2f | %12.2f | %10.2f" % (m, ann(m, 0, 0, out), ann(m, 1, 0, out), ann(m, 1, 1, out), ann(m, 1, 0, out + 1000), ann(m, 1, 0, out + 3000), ann(m, 1, 0, out, keep), 3 * ann(m, 1, 0, out)))
    print("   ('생각'·'거른 뒤'·'백필'은 배치만 적용 · 거른 뒤 = 규칙이 가이던스도 자사주 후보도 없다고 한 %d%%를 뺌 · 가장 많은 날 하루: %s)" % (round(100 - 100 * keep), ", ".join("%s $%.2f" % (m, ann(m, 1, 0, out) / n * day.most_common(1)[0][1]) for m in PRICE)))
    print("\n== 옛 가정(12_llm_sensor_cost.md: 연 48,000건 × 문서 8,000 × 고정 3,000 × 답 600)과 비교 — 배치만")
    for m in PRICE:
        o = OLD_N * cost(m, OLD_S, OLD_D, OLD_O, 1, 0)
        print("   %-11s 옛 표 연 $%.0f → 이번 $%.0f · 문서 1건 $%.5f → $%.5f (%.2f배)" % (m, o, ann(m, 1, 0, out), o / OLD_N, ann(m, 1, 0, out) / n, ann(m, 1, 0, out) / n / (o / OLD_N)))


if __name__ == "__main__":
    main()
