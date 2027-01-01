# -*- coding: utf-8 -*-
"""b02_score.py — 424B5 세부 라벨로 v59 판정의 오탐 · 놓침을 세고, 접수 뒤 발행주식수가 실제로 늘었는지 대조한다(SPEC §B). 수익 없음 · 네트워크 0.
사용: python b02_score.py <DB 폴더> <b00 작업 폴더> → out/b02_score.txt · out/b02_shares.csv"""
import bisect
import collections as C
import csv
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parent.parent)]
import us_offer_docs as Q                     # noqa: E402  v59 의 판정을 그대로 부른다
import rules_v2 as V2                         # noqa: E402
from lib_f4 import pc                         # noqa: E402

SRC, WORK, OUT = sys.argv[1], Path(sys.argv[2]), HERE / "out"
fh = open(OUT / "b02_score.txt", "w", encoding="utf-8", newline="\n")
NEW = {"atm_open", "common", "common_warrant", "warrant_ex", "mixed"}      # 회사가 보통주를 새로 판다
COND = {"convertible"}                          # 조건부 — 주 오탐률에서는 오탐으로 세지 않고 병기한다. "other" 는 뺀다
KNOWN = {"T021", "T053", "X001"}              # 앞 보고서가 이미 적은 오판(골든)
KNOWN_ACC = {"0001493152-26-058162", "0001193125-26-503476", "0001213900-26-132970", "0001213900-26-131624", "0001493152-26-058356", "0000950103-26-013664"}


def say(*a):
    print(*a)
    print(*a, file=fh)


T = {x["id"]: x for x in json.load(open(WORK / "texts.json", encoding="utf-8"))}
G = list(csv.DictReader(open(HERE / "labels_250.csv", encoding="utf-8")))
for g in G:
    x = T[g["id"]]
    g.update(set=x["set"], accn=x["accn"], text=x["text"], v1=Q.verdict(x["text"][:5000]), v2=V2.verdict(x["text"][:5000]), known=g["id"] in KNOWN or x["accn"] in KNOWN_ACC, kind0=x["kind0"])
SETS = {"T": "유니버스 무작위 100", "L": "원장 12-21 ~ 12-29 전부 28", "R": "재생 상위 200 의 32", "X": "유니버스 밖 30", "D": "규칙 개발 60"}
say("== 1. 두 판독의 일치", pc(sum(g["a"] == g["b"] for g in G), len(G)), "· 셋째가 정한 것", sum(g["a"] != g["b"] for g in G))
for s, n in SETS.items():
    say(f"   {n:26s}", dict(C.Counter(g["what"] for g in G if g["set"] == s).most_common()))
say("   자금 용도가 기존 빚 상환인 비율(용도를 읽을 수 있는 것)")
for nm, ks in (("채권", {"debt"}), ("새 주식", NEW), ("전환 · 우선주", {"convertible", "preferred"})):
    z = [g for g in G if g["what"] in ks and g["use"] != "unknown"]
    say(f"      {nm:10s}", pc(sum(g["use"] == "refi" for g in z), len(z)))


def loud(v):
    return not (v["kind"] == "debt" and v["sure"])


def watch(v):
    return v["kind"] in ("atm", "common") and v["sure"] and not V2.has(v, "atm_cut")


def table(key, rows, tag):
    rows = [g for g in rows if g["what"] != "other"]
    a = [g for g in rows if loud(g[key])]
    w = [g for g in rows if watch(g[key])]
    bad, badw = [g for g in a if g["what"] not in NEW | COND], [g for g in w if g["what"] not in NEW | COND]
    cond = sum(g["what"] in COND for g in a)
    miss = [g for g in rows if g["what"] in NEW and not loud(g[key])]
    missw = [g for g in rows if g["what"] in NEW and not watch(g[key])]
    say(f"   {tag:30s} 알림 {len(a)}/{len(rows)} · 오탐(알림 중 새 주식 아님) {pc(len(bad), len(a))} {dict(C.Counter(g['what'] for g in bad))} · 조건부(전환)까지 세면 {pc(len(bad) + cond, len(a))}")
    say(f"   {'':30s} watch 안의 오탐 {pc(len(badw), len(w))} {dict(C.Counter(g['what'] for g in badw))} · 놓침(알림에서 빠진 새 주식) {len(miss)}/{sum(g['what'] in NEW for g in rows)} · watch 에 못 든 새 주식 {len(missw)}")
    return bad, badw, missw


for key, nm in (("v1", "v59 지금 규칙"), ("v2", "개선안 rules_v2")):
    say(f"\n== 2. {nm}: 오탐과 놓침")
    for s, n in SETS.items():
        table(key, [g for g in G if g["set"] == s], n + (" *만들 때 봄" if s == "D" or key == "v2" and s == "X" else ""))
    table(key, [g for g in G if g["set"] in "TRL"], "T+R+L 160")
    table(key, [g for g in G if g["set"] in "TRL" and not g["known"]], "T+R+L, 이미 알던 오판 제외")
base = [g for g in G if g["set"] == "T"]
say("\n== 3. 배지가 없을 때와 견줌 — 424B5 를 모두 알렸다면 새 주식이 아닌 것(유니버스 무작위)", pc(sum(g["what"] not in NEW for g in base), len(base)))
say("\n== 4. 지금 규칙의 watch 오탐 · 종류가 틀린 것(유형)")
for g in G:
    if g["set"] != "D" and (watch(g["v1"]) and g["what"] not in NEW or g["what"] in NEW and not watch(g["v1"])):
        say(f"   {g['set']} {g['accn']} 라벨 {g['what']} · v59 {g['v1']['kind']}{'' if g['v1']['sure'] else '(불확실)'} → v2 {g['v2']['kind']}{'' if g['v2']['sure'] else '(불확실)'} {g['v2'].get('tag', '')}")
say("   알림에 떴지만 새 주식이 아닌 것 전부(무작위 · 원장 · 재생)")
for g in G:
    if g["set"] in "TLR" and loud(g["v1"]) and g["what"] not in NEW | COND | {"other"}:
        say(f"      {g['set']} {g['accn']} 라벨 {g['what']} · v59 {g['v1']['kind']}{'' if g['v1']['sure'] else '(불확실)'}")
say("   ATM 인데 v59 가 '보통주 증자'로 부른 것", pc(sum(g["what"] in ("atm_open", "atm_cut") and g["v1"]["kind"] == "common" for g in G if g["set"] != "D"), sum(g["what"] in ("atm_open", "atm_cut") for g in G if g["set"] != "D")))
say("   개선안의 세부 꼬리표")
for tag, ks in (("warrant", {"common_warrant", "warrant_ex"}), ("atm_cut", {"atm_cut"}), ("resale", {"resale"})):
    z = [g for g in G if g["set"] in "TRL"]
    p = [g for g in z if V2.has(g["v2"], tag)]
    say(f"      {tag:8s} 붙인 것 중 맞음 {pc(sum(g['what'] in ks for g in p), len(p))} · 있는 것 중 찾음 {pc(sum(V2.has(g['v2'], tag) for g in z if g['what'] in ks), sum(g['what'] in ks for g in z))}")

# ── 접수 뒤 발행주식수
con = sqlite3.connect(f"file:{(Path(SRC) / 'us_fundamentals.db').as_posix()}?mode=ro", uri=True)
H = C.defaultdict(dict)
for cik, end, val, filed in con.execute("SELECT cik, end, val, filed FROM xbrl_facts WHERE tag='EntityCommonStockSharesOutstanding' AND end>='2024-12-01' AND val>0 ORDER BY filed"):
    H[cik].setdefault(end.replace("-", ""), val)
cik_t = C.defaultdict(set)
for c, t in con.execute("SELECT cik, ticker FROM cik_ticker"):
    cik_t[c].add(t.upper().replace(".", "-"))
con.close()
o = sqlite3.connect(f"file:{(Path(SRC) / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
SP = C.defaultdict(list)
for s, d in o.execute("SELECT symbol, date FROM split_events UNION SELECT symbol, date FROM event_checked WHERE kind='split'"):
    SP[s].append(d)
uni = {s for s, in o.execute("SELECT DISTINCT symbol FROM score_daily WHERE model='us_mus_v0'")}
o.close()
D8 = lambda s: dt.datetime.strptime(s, "%Y%m%d").date()


def change(cik, filed):
    h = H.get(cik)
    if not h:
        return None
    e, f = sorted(h), D8(filed)
    a = [x for x in e if x < filed and (f - D8(x)).days <= 200]
    b = [x for x in e if 5 <= (D8(x) - f).days <= 200]
    if not a or not b or any(a[-1] <= d <= b[0] for t in cik_t[cik] for d in SP.get(t, ())):
        return None
    return h[b[0]] / h[a[-1]] - 1, (D8(b[0]) - D8(a[-1])).days


say("\n== 5. 접수 앞뒤 발행주식수(표지 주식수) 변화 — 접수일 앞 마지막 값 → 뒤 첫 값, 분할 종목 제외")
rows = []
for g in G:
    x = T[g["id"]]
    if "cik" in x and g["set"] != "L":            # L 은 12월 하순 접수라 뒤 값이 있을 수 없다
        ch = change(x["cik"], x["filed"])
        if ch:
            rows.append(dict(id=g["id"], set=g["set"], cik=x["cik"], filed=x["filed"], what=g["what"], chg=ch[0], days=ch[1]))
have = C.Counter(g["what"] for g in G if "cik" in T[g["id"]] and g["set"] != "L")


def line(nm, v, extra=""):
    v = np.array(v)
    say(f"   {nm:30s} n={len(v):4d} 중앙 {100 * np.median(v):+.2f}% · 1% 이상 늘어난 비율 {pc(int((v >= .01).sum()), len(v))} · 5% 이상 {pc(int((v >= .05).sum()), len(v))}{extra}")


for nm, ks in (("ATM 개설 · 증액", {"atm_open"}), ("보통주 공모(워런트 포함)", {"common", "common_warrant", "mixed"}), ("새 주식 전체", NEW), ("채권", {"debt"}), ("우선주 · 전환", {"preferred", "convertible"})):
    v = [r["chg"] for r in rows if r["what"] in ks]
    if v:
        line(nm, v, f" · 값이 있는 비율 {len(v)}/{sum(have[k] for k in ks)}")
filed = sorted({r["filed"] for r in rows if r["set"] == "T"})
rng, bg = np.random.default_rng(20270101), []
U = sorted(c for c in H if cik_t[c] & uni)
for c in U:
    ch = change(c, filed[int(rng.integers(len(filed)))])
    if ch:
        bg.append(ch[0])
line("배경: 유니버스 회사, 같은 날짜들", bg)
with open(OUT / "b02_shares.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows({k: f"{v:.5g}" if isinstance(v, float) else v for k, v in r.items()} for r in rows)

say("\n== 6. S-3 — 원장에는 양식명만 있다")
e = sqlite3.connect(f"file:{(Path(SRC) / 'us_events.db').as_posix()}?mode=ro", uri=True)
for r in e.execute("SELECT form, COUNT(DISTINCT accession_no), SUM(primary_doc IS NOT NULL), MIN(filing_date), MAX(filing_date) FROM event_ledger WHERE event_type IN ('SHELF','OFFER') GROUP BY 1"):
    say("  ", r)
say("   본문 · 판정이 든 행", e.execute("SELECT COUNT(*) FROM event_text").fetchone()[0], "· 12-30 접수 424B5", e.execute("SELECT GROUP_CONCAT(tickers) FROM event_ledger WHERE event_type='OFFER' AND filing_date='2026-12-30'").fetchone()[0])
e.close()
fh.close()
