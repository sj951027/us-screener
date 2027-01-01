# -*- coding: utf-8 -*-
"""a01_form4_counts.py — Form 4 직함 · 10b5-1 · 보유 대비 매수 비중의 분포와 건수(수익 없음). 사용: python a01_form4_counts.py <DB 폴더> → out/a01_form4_counts.txt"""
import collections as C
import sys
from pathlib import Path

import numpy as np

import lib_f4 as L

sys.stdout.reconfigure(encoding="utf-8")
SRC, OUT = sys.argv[1], Path(__file__).resolve().parent / "out"
fh = open(OUT / "a01_form4_counts.txt", "w", encoding="utf-8", newline="\n")


def say(*a):
    print(*a)
    print(*a, file=fh)


e = L.ro(SRC, "us_events.db")
say("== 1. 원장에 상세(직함 · 10b5-1)가 있는 범위")
for r in e.execute("SELECT seen_mode, COUNT(*), SUM(accession_no IN (SELECT accession_no FROM form4_filing)), MIN(filing_date), MAX(filing_date) FROM (SELECT DISTINCT accession_no, seen_mode, filing_date FROM event_ledger WHERE event_type IN ('F4','F5')) GROUP BY 1"):
    say("  ", r)
O = e.execute("SELECT f.accession_no, f.issuer_symbol, f.doc_type, f.aff10b5one, o.owner_cik, o.is_officer, o.is_director, o.is_tenpct, o.officer_title FROM form4_filing f JOIN form4_owner o USING(accession_no)").fetchall()
T = C.defaultdict(list)
for a, seq, td, code, sh, pr, af, di, ti in e.execute("SELECT accession_no, seq, trans_date, code, shares, price, shares_after, direct_indirect, security_title FROM form4_tx ORDER BY 1, 2"):
    T[a].append((code, sh, pr, af, di, ti))
R = {(a, oc): L.role(io, idr, it, t) for a, _, _, _, oc, io, idr, it, t in O}
say("\n== 2. 신고인 구분(신고인 × 공시)", dict(C.Counter(R.values()).most_common()))
off = [x for x in O if x[5]]
say("   임원 중 직함을 못 읽는 비율(See Remarks · 빈 칸)", L.pc(sum(L.role(*x[5:9]) == "직함 모름" for x in off), len(off)))
say("   CXO 세부", dict(C.Counter(n for x in off for n, p in (("CEO", L.CEO), ("CFO", L.CFO), ("COO", L.COO)) if p.search(x[8] or ""))))

ORD = ["CXO", "직함 모름", "그 밖의 임원", "이사(임원 아님)", "10% 주주만", "그 밖"]
say("\n== 3. 공시 단위: 누가 샀나 · 팔았나(함께 신고한 사람이 여럿이면 표의 앞쪽 구분 하나로) · 10b5-1 표시")
F, sym, plan = {}, {}, {}
for a, s, _, p, oc, *_ in O:
    F[a] = min(F.get(a, 99), ORD.index(R[a, oc]))
    sym[a], plan[a] = s, p
u = L.ro(SRC, "us_ohlcv.db")
last = u.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
uni = {s for s, in u.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=?", (last,))}
for code, name in (("P", "매수"), ("S", "매도")):
    A = [a for a in F if any(t[0] == code for t in T[a])]
    say(f"   {name} 공시 {len(A)}건 · 10b5-1 표시 {L.pc(sum(plan[a] == 1 for a in A), len(A))} · 점수 유니버스({last}) 종목 {sum(sym[a] in uni for a in A)}건")
    for i, r in enumerate(ORD):
        z = [a for a in A if F[a] == i]
        if z:
            say(f"      {r:10s} {L.pc(len(z), len(A))} · 10b5-1 {sum(plan[a] == 1 for a in z)} · 유니버스 {sum(sym[a] in uni for a in z)}")
say("\n== 4. 매수 공시: 산 주수 ÷ 산 뒤 보유(한 공시 안, 가장 큰 계좌 기준 f) — 직접 · 간접 계좌를 가른 값과 견줌")
cnt, same, n2, multi = C.Counter(), 0, 0, 0
for a in F:
    P = [t for t in T[a] if t[0] == "P" and t[1] and t[3]]
    if not P:
        continue
    f = min(1, sum(t[1] for t in P) / max(t[3] for t in P))
    acct, cur = [], {}
    for _, sh, _, af, di, _ in P:                      # 계좌 사슬: 직전 보유 + 산 주수 = 뒤 보유면 같은 계좌
        k = next((k for k, v in cur.items() if abs(v[0] + sh - af) < 1 and k[0] == di), None)
        if k is None:
            k = (di, len(cur))
            cur[k] = [af, sh]
        else:
            cur[k] = [af, cur[k][1] + sh]
    g = sum(v[1] for v in cur.values()) / sum(v[0] for v in cur.values())
    multi += len(cur) > 1
    n2 += 1
    same += L.bucket(f) == L.bucket(g)
    cnt[ORD[F[a]], L.bucket(f)] += 1
say(f"   공시 {n2}건 · 계좌가 둘 이상으로 보이는 것 {multi} · 칸이 같은 비율 {L.pc(same, n2)}")
for r in ORD:
    if any(k[0] == r for k in cnt):
        say(f"      {r:10s}", {b: cnt[r, b] for b in ("<5%", "5~20%", "20~50%", "50~99%", "100%")})
say("\n== 5. 과거 자료에서 쓸 대용: '임원이면서 이사'(OD)가 CXO 를 얼마나 가려내나(원장의 임원, 직함을 읽을 수 있는 사람만, 신고인 단위)")
seen = {x[4]: x for x in off if L.role(*x[5:9]) != "직함 모름"}
W = [(x[6] == 1, L.role(*x[5:9]) == "CXO", bool(L.CEO.search(x[8] or ""))) for x in seen.values()]
say("   OD 중 CXO", L.pc(sum(c for d, c, _ in W if d), sum(d for d, *_ in W)), " · O(이사 아님) 중 CXO", L.pc(sum(c for d, c, _ in W if not d), sum(not d for d, *_ in W)))
say("   CXO 중 OD", L.pc(sum(d for d, c, _ in W if c), sum(c for _, c, _ in W)), " · CEO 중 OD", L.pc(sum(d for d, _, c in W if c), sum(c for *_, c in W)))

buy = {oc for a, oc in R if any(t[0] == "P" for t in T[a])}
W = [(x[6] == 1, L.role(*x[5:9]) == "CXO") for k, x in seen.items() if k in buy]
say("   매수한 신고인만: OD 중 CXO", L.pc(sum(c for d, c in W if d), sum(d for d, _ in W)), " · O 중 CXO", L.pc(sum(c for d, c in W if not d), sum(not d for d, _ in W)))
say("\n== 6. 과거(분기 묶음 insider_tx): 단독 매수 신호의 구분 × 보유 대비 비중(가드 전, 공시일 2024-07-31 ~ 2026-09-30)")
S = [(s, d, x) for s, d, x in L.solo_signals(SRC, say) if "2024-07-31" <= d.isoformat() <= "2026-09-30"]
for w in ("OD", "O", "D"):
    z = [x for _, _, x in S if x["who"] == w]
    b = C.Counter(L.bucket(x["f"]) for x in z)
    say(f"   {w:2s} n={len(z):5d}", {k: f"{b[k]} ({100 * b[k] / len(z):.0f}%)" for k in ("<5%", "5~20%", "20~50%", "50~99%", "100%", None)}, f"· 금액 중앙 ${np.median([x['usd'] for x in z]):,.0f} · 10% 주주 겸함 {L.pc(sum(x['ten'] for x in z), len(z))}")
fh.close()
