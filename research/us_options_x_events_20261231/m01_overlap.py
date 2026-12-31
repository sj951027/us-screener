# -*- coding: utf-8 -*-
"""m01_overlap.py — 공시 사건 × 같은 시점 IV · 스큐의 겹치는 표본 수와 관문 판정(SPEC.md + SPEC_ADDENDUM.md). 읽기 전용 · 네트워크 0 · 수익 계산 없음.
다시 재기: python -B m01_overlap.py <정본 DB 폴더> [출력 폴더]   (필요한 DB: us_options · us_events · us_fundamentals · us_ohlcv · us_market)"""
import bisect
import csv
import datetime as dt
import math
import sqlite3
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from us_calendar import exchange_holidays, index_dates_for, trading_dates      # noqa: E402
from us_options_collector import session_term_metrics           # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SRC = Path(sys.argv[1])
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "out"
OUT.mkdir(parents=True, exist_ok=True)
NY = ZoneInfo("America/New_York")
START = "20260831"                                   # 첫 옵션 세션
EARLY = {"20261127", "20261224"}                     # 조기 폐장 13:00 — 다시 잴 때 새 날짜를 더한다
TOP, IV_REAL, GOOD, MIN_SYMS, NEW_MIN = 0.2, 0.08, 0.90, 300, 800
NEED, MONTHS24, FULL, UP = {20: 480, 5: 120}, 504, 900, 0.9
BAD = {"3.01", "3.02", "3.03", "4.02", "5.03"}
STATES = ("IV높음", "스큐큼", "역전", "IV급등", "스큐급등")
K8, LED = ("K101", "K801", "KBAD", "KOTH"), ("OFFER", "LATE", "SHELF", "F4", "F4P")
GROUPS = K8 + LED + ("F4Pq", "K202")
_log = open(OUT / "run_log.txt", "w", encoding="utf-8", newline="\n")


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    _log.write(s + "\n")


def ro(n):
    return sqlite3.connect(f"file:{(SRC / n).as_posix()}?mode=ro", uri=True)


def save(name, head, rows):
    with open(OUT / name, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(head)
        w.writerows(rows)


# ── 거래일 ──
px = ro("us_ohlcv.db")
cnt = dict(px.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE close>0 AND date>='20260501' GROUP BY date ORDER BY date"))      # 90일 규칙에 쓸 만큼만 — 전체를 세면 1분 넘게 걸린다
D, _ = trading_dates(px, counts=cnt, index_dates=index_dates_for(SRC / "us_ohlcv.db"))
di, LAST = {d: i for i, d in enumerate(D)}, len(D) - 1
closes = [dt.datetime(int(d[:4]), int(d[4:6]), int(d[6:]), 13 if d in EARLY else 16, tzinfo=NY) for d in D]


def utc(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def s1_of(t):
    """접수 시각 뒤에 정규장이 끝나는 첫 거래일 번호. 자료 끝을 넘으면 LAST+1."""
    return bisect.bisect_left(closes, t)


# ── 옵션 값: {세션: {종목: (iv, skew, slope)}} ──
op = ro("us_options.db")
new, quoted = {}, {}
for (d,) in op.execute("SELECT DISTINCT date FROM option_term ORDER BY 1").fetchall():
    m = session_term_metrics(op, d)
    new[d] = {s: (v["iv30"], v["skew30"], v["slope"]) if (v["iv30"] or 0) >= IV_REAL else (None, None, None) for s, v in m.items()}
    q = [v["quoted"] for v in m.values() if v["quoted"] is not None]
    quoted[d] = sum(x == 1 for x in q) / len(q)
rows = defaultdict(lambda: defaultdict(list))
for d, s, dte, c, p, k in op.execute("SELECT date, symbol, dte, atm_iv_call, atm_iv_put, skew_iv FROM option_daily ORDER BY date, symbol, dte"):
    rows[d][s].append((dte, c, p, k))
have = {d: set(v) for d, v in rows.items()}
old = {}
for d, by in rows.items():
    p = [x[2] for v in by.values() for x in v if x[2] is not None]
    if len(by) < MIN_SYMS or not p or sum(x >= IV_REAL for x in p) / len(p) < GOOD:
        continue
    old[d] = {}
    for s, v in by.items():
        iv = [(x[0], (x[1] + x[2]) / 2 if (x[1] or 0) >= IV_REAL and (x[2] or 0) >= IV_REAL else None, x[3] if (x[2] or 0) >= IV_REAL and x[3] else None) for x in v]
        near = min(iv, key=lambda x: abs(x[0] - 30))
        slope = iv[-1][1] - iv[0][1] if len(iv) == 2 and iv[0][1] is not None and iv[1][1] is not None else None
        old[d][s] = (near[1], near[2], slope)
orphan = sorted(d for d in set(have) | set(new) if d not in di)       # 시세가 안 온 세션 — 거래일 번호가 없어 쓸 수 없다
for t in (new, old, have):
    for d in orphan:
        t.pop(d, None)
good_new = [d for d in sorted(new) if sum(v[0] is not None for v in new[d].values()) >= NEW_MIN]
OPT = {"새": {d: new[d] for d in good_new}, "옛": old}
uni = defaultdict(set)
for d, s in px.execute("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0' AND date>=?", (START,)):
    uni[d].add(s)


def top(vals, low=False):
    """상위(또는 하위) 20% 종목. 동률은 종목코드 순."""
    v = sorted(((x if low else -x), s) for s, x in vals.items() if x is not None)
    return {s for _, s in v[:round(TOP * len(v))]}


def states(kind, d):
    """→ (S1 값 있는 종목, S0 · S1 둘 다 있는 종목, {상태: 종목 집합}) — 세션 d 가 없으면 None."""
    T = OPT[kind]
    if d not in T:
        return None
    a = {s: v for s, v in T[d].items() if s in uni[d]}
    st = {n: top({s: v[k] for s, v in a.items()}, low) for n, k, low in (("IV높음", 0, False), ("스큐큼", 1, False), ("역전", 2, True))}
    b, both = T.get(D[di[d] - 1]), set()
    st["IV급등"] = st["스큐급등"] = set()
    if b:
        both = {s for s, v in a.items() if v[0] and b.get(s, (None,))[0]}
        st["IV급등"] = top({s: math.log(a[s][0] / b[s][0]) for s in both})
        st["스큐급등"] = top({s: v[1] - b[s][1] for s, v in a.items() if v[1] is not None and s in b and b[s][1] is not None})
    return {s for s, v in a.items() if v[0]}, both, st


ST = {(k, d): states(k, d) for k in OPT for d in OPT[k]}

# ── 사건: {묶음: {(cik, S1 번호)}} ──
fu, ev = ro("us_fundamentals.db"), ro("us_events.db")
tick, owners = defaultdict(set), defaultdict(set)
for c, t in fu.execute("SELECT cik, ticker FROM cik_ticker"):
    tick[c].add(t.strip().upper())
led = ev.execute("SELECT accession_no, cik, event_type, form, tickers, accepted_at, item_codes, seen_mode FROM event_ledger").fetchall()
for _, c, _, _, t, *_ in led:
    tick[c] |= {x.strip().upper() for x in (t or "").split(",") if x.strip()}
for c, ts in tick.items():
    for t in ts:
        owners[t].add(c)
tick = {c: {t for t in ts if len(owners[t]) == 1} for c, ts in tick.items()}
sym2cik = {t: next(iter(c)) for t, c in owners.items() if len(c) == 1}

E = {g: set() for g in GROUPS}
live = {g: set() for g in GROUPS}
live8 = {(a, c) for a, c, ty, *_, mode in led if ty == "8K" and mode == "live"}
k8 = {(a, c): (c, t, i) for c, a, t, i in fu.execute("SELECT cik, accn, accepted, items FROM earnings_events WHERE form='8-K' AND accepted>='2026-05-15'") if t}
n_week = len(k8)
k8.update({(a, c): (c, t, i) for a, c, ty, f, _, t, i, _ in led if ty == "8K" and f == "8-K" and t and (a, c) not in k8})
for key, (c, t, items) in k8.items():
    it, k = {x.strip() for x in (items or "").split(",")} - {""}, (c, s1_of(utc(t)))
    if "2.02" in it:
        E["K202"].add(k)
        continue
    g = ["K101"] * ("1.01" in it) + ["K801"] * ("8.01" in it) + ["KBAD"] * bool(it & BAD)
    for x in g or (["KOTH"] if it - {"9.01"} else []):
        E[x].add(k)
        if key in live8:
            live[x].add(k)
for g in K8:
    E[g] -= E["K202"]
buys = {a for (a,) in ev.execute("""SELECT DISTINCT t.accession_no FROM form4_tx t JOIN form4_owner o USING(accession_no)
    WHERE t.code='P' AND t.acq_disp='A' AND t.shares>0 AND t.price>0 AND (o.is_director=1 OR o.is_officer=1)""")}
for a, c, ty, f, _, t, _, mode in led:
    for g in [ty] * (ty in LED) + ["F4P"] * (a in buys):
        if t:
            E[g].add((c, s1_of(utc(t))))
            if mode == "live":
                live[g].add((c, s1_of(utc(t))))
for c, f in fu.execute("SELECT DISTINCT issuer_cik, filed FROM insider_tx WHERE code='P' AND shares>0 AND price>0 AND (is_officer=1 OR is_director=1) AND filed>='2026-08-28'"):
    E["F4Pq"].add((c, bisect.bisect_right(D, f.replace("-", ""))))


def cool(ks):
    """같은 회사의 90일 안 재공시 제거 — 앞 연구와 같은 규칙(남긴 사건 기준)."""
    last, keep = {}, set()
    for c, i in sorted(ks, key=lambda x: x[1]):
        t = closes[min(i, LAST)].date()
        if c not in last or (t - last[c]).days > 90:
            last[c] = t
            keep.add((c, i))
    return keep


def windows(idx, h):
    """창(진입 i+1 ~ i+1+h)이 서로 겹치지 않게 고를 수 있는 최대 개수."""
    n, end = 0, -1
    for i in sorted(set(idx)):
        if i + 1 >= end:
            n, end = n + 1, i + 1 + h
    return n


# ── 세션 현황 ──
i0 = di[START]
log(f"자료: 마지막 세션 {D[LAST]} · 옵션 세션 {len(have)}개 · 옛 정의 정상(300종목↑) {len(old)}개 · 새 정의 {len(new)}개 중 정상 {len(good_new)}개 · 시세가 없어 뺀 옵션 세션 {orphan}")
log(f"옛 정의 정상 세션: {' '.join(sorted(old))}")
adj = {k: [d for d in sorted(T) if D[di[d] - 1] in T] for k, T in OPT.items()}
log(f"앞 거래일도 정상인 세션(S0 · S1 쌍): 옛 {len(adj['옛'])} · 새 {len(adj['새'])}")
rs = []
for d in sorted(new):
    n = [sum(v[k] is not None for v in new[d].values()) for k in range(3)]
    rs.append((d, len(have.get(d, ())), len(new[d]), *n, round(quoted[d], 3), int(n[0] >= NEW_MIN)))
    log(f"  새 {d}: 옵션 {rs[-1][1]} · 저녁분 {rs[-1][2]} · iv30 {n[0]} · skew30 {n[1]} · slope {n[2]} · 호가가 다 있는 종목 {quoted[d]:.1%}")
save("sessions_new.csv", ["session", "option_symbols", "evening_symbols", "iv30", "skew30", "slope", "all_quoted_share", "good"], rs)

# ── 겹침 ──
log(f"\n8-K {len(k8):,}건(주간 {n_week:,} + 원장에만 {len(k8) - n_week}) · 매수 공시 {len(buys)}건")
head = ["group", "def", "events", "ticker", "option_any", "universe", "option", "s1_value", "s0s1", *STATES, "closed5", "closed20", "s1_sessions", "windows20"]
funnel, detail = [], []
for g in GROUPS:
    for tag, ks in [("", E[g])] + ([("90일제거", cool(E[g]))] if g in K8 else []):
        ks = [(c, i) for c, i in ks if i0 <= i <= LAST]
        a = [(c, i) for c, i in ks if tick.get(c)]
        b = [(c, i, tick[c] & uni[D[i]]) for c, i in a if tick[c] & uni[D[i]]]
        o = [(c, i, s & have.get(D[i], set())) for c, i, s in b if s & have.get(D[i], set())]
        oa = sum(bool(tick[c] & have.get(D[i], set())) for c, i in a)      # 유니버스를 따지지 않은 옵션 종목
        for kind in OPT:
            v, both, n, days = [], 0, dict.fromkeys(STATES, 0), []
            for c, i, s in o:
                st = ST.get((kind, D[i]))
                if not st or not s & st[0]:
                    continue
                v.append(i)
                both += bool(s & st[1])
                hit = [x for x in STATES if s & st[2][x]]
                for x in hit:
                    n[x] += 1
                if not tag:
                    detail.append((g, kind, D[i], c, "/".join(sorted(s & st[0])), int(bool(s & st[1])), "|".join(hit), int((c, i) in live[g])))
            funnel.append((g + tag, kind, len(ks), len(a), oa, len(b), len(o), len(v), both, *n.values(),
                           sum(i + 6 <= LAST for i in v), sum(i + 21 <= LAST for i in v), len(set(v)), windows([i for i in v if i + 21 <= LAST], 20)))
save("funnel.csv", head, funnel)
save("events_matched.csv", ["group", "def", "s1", "cik", "symbols", "s0s1", "states", "live"], sorted(detail))
for kind in ("새", "옛"):
    log(f"\n[{kind} 정의] " + " | ".join(head[:1] + head[2:]))
    for r in funnel:
        if r[1] == kind:
            log("  " + " | ".join(str(x) for x in r[:1] + r[2:]))
log("\nlive(처음 본 시각이 있는) 사건 중 새 정의 S1 값까지 있는 것:", {g: sum(1 for r in detail if r[0] == g and r[1] == "새" and r[-1]) for g in K8 + LED})

# ── 하루 흐름(IV 품질과 무관하게 '옵션 종목이면서 유니버스'인 사건) ──
rate = []


def flow(name, ks, lo, hi):
    ses = [i for i in range(lo, hi + 1) if len(have.get(D[i], ())) >= FULL and D[i] in uni]
    n = sum(1 for c, i in ks if i in set(ses) and tick.get(c, set()) & uni[D[i]] & have[D[i]])
    add_rate(name, len(ses), n)


def add_rate(name, days, n):
    r = n / days if days else 0
    need = [math.ceil(NEED[h] / (r * TOP)) if r else "" for h in (5, 20)]
    rate.append((name, days, n, round(r, 2), round(r * TOP, 2), *need, *("예" if x != "" and x <= MONTHS24 else "아니오" for x in need)))


for g in K8:
    flow(g, E[g], i0, LAST)
    flow(g + "90일제거", cool(E[g]), i0, LAST)
flow("K202", E["K202"], i0, LAST)
for g in LED:
    flow(g, E[g], di["20261230" if g == "F4P" else "20261221"], LAST)
# 매수는 철을 타서 한 달로 못 잰다 → 1년치. 옵션 종목은 2026-09-11 세션 목록으로 근사하고 유니버스는 안 건다(= 많게 잡은 값)
ref, by = have["20260911"], defaultdict(int)
yr = {(c, f) for c, f in fu.execute("SELECT DISTINCT issuer_cik, filed FROM insider_tx WHERE code='P' AND shares>0 AND price>0 AND (is_officer=1 OR is_director=1) AND filed>='2025-10-01' AND filed<='2026-09-30'") if tick.get(c, set()) & ref}
for _, f in yr:
    by[f[:7]] += 1
add_rate("F4P 1년", 251, len(yr))
keep, last = 0, {}
for c, f in sorted(yr, key=lambda x: x[1]):
    t = dt.date.fromisoformat(f)
    if c not in last or (t - last[c]).days > 90:
        keep, last[c] = keep + 1, t
add_rate("F4P 1년 90일제거", 251, keep)
save("flow.csv", ["group", "sessions", "events", "per_session", "per_session_in_state", "sessions_to_n1_h5", "sessions_to_n1_h20", "within24m_h5", "within24m_h20"], rate)
log("\n[하루 흐름 — 옵션 900종목 이상 세션 · 값이 비는 몫과 결손 세션을 빼기 전] 묶음 | 센 세션 | 옵션 종목 사건 | 세션당 | 상태 켜짐(×0.2) | n₁ 에 닿는 세션 수 5일 · 20일 | 24개월(504세션) 안 5일 · 20일")
for r in rate:
    log("  " + " | ".join(str(x) for x in r))
log(f"임원 · 이사 매수 공시 달마다(2026-09-11 옵션 종목 {len(ref)}개 안, 회사-날): {dict(sorted(by.items()))}")

# ── G2 가 쓰는 칸별 흐름: 90일 재공시 제거 × 값이 있는 비율 × 정상 세션 비율 × 20% ──
got = defaultdict(lambda: [0, 0])
for d in good_new:
    a, b = {s: new[d].get(s, (None,) * 3) for s in have[d] & uni[d]}, OPT["새"].get(D[di[d] - 1])
    for x, k in (("IV높음", 0), ("스큐큼", 1), ("역전", 2)):
        got[x][0] += sum(v[k] is not None for v in a.values())
        got[x][1] += len(a)
    for x, k in (("IV급등", 0), ("스큐급등", 1)):
        if b:
            got[x][0] += sum(v[k] is not None and b.get(s, (None,) * 3)[k] is not None for s, v in a.items())
            got[x][1] += len(a)
avail = {x: n / m if m else 0 for x, (n, m) in got.items()}
log("[값이 있는 종목 비율 — 새 정의 정상 세션]", {x: round(v, 3) for x, v in avail.items()})
log("[G2 칸별 흐름] 묶음 | 상태 | 세션당 켜짐 | 필요한 세션 5일 · 20일 | 24개월 안 5일 · 20일")
cells = []
for r in rate:
    if "90일제거" in r[0] and not r[0].startswith("KOTH"):
        for x in STATES:
            q = r[2] / r[1] * avail.get(x, 0) * TOP * (UP ** 2 if "급등" in x else UP)
            need = [math.ceil(NEED[h] / q) if q else "" for h in (5, 20)]
            cells.append((r[0], x, round(q, 3), *need, *("닿음" if v != "" and v <= MONTHS24 else "못 닿음" for v in need)))
            log("  " + " | ".join(str(v) for v in cells[-1]))
save("cells_g2.csv", ["group", "state", "per_session", "sessions_h5", "sessions_h20", "within24m_h5", "within24m_h20"], cells)

# ── 점검 1: 저녁 세션의 현물가 = 그날 종가? ──
log("\n[점검 1] 옵션 표 현물가와 그날 종가(0.1% 안) — 저녁에 받은 세션")
for d in sorted(new) + ["20260831", "20260901", "20260902", "20260903", "20260904"]:
    cl = dict(px.execute("SELECT symbol, close FROM daily_ohlcv WHERE date=? AND close>0", (d,)))
    sp = dict(op.execute(f"SELECT symbol, spot FROM {'option_term' if d in new else 'option_daily'} WHERE date=?", (d,)))
    x = [abs(sp[s] / cl[s] - 1) for s in sp if s in cl and cl[s] and sp[s]]
    log(f"  {d}: {len(x)}종목 중 {sum(v <= 0.001 for v in x) / len(x) if x else 0:.1%}")

# ── 점검 2: 실적 공시 뒤 IV 가 꺼지는 세션 ──
log("\n[점검 2] 실적(2.02) 공시 앞뒤의 IV 변화(log, 중앙값) — S1 = 접수 뒤 정규장이 끝나는 첫 거래일")
med = lambda v: statistics.median(v) if v else float("nan")
after = {}
for c, t, items in k8.values():
    if "2.02" in (items or ""):
        a = utc(t).astimezone(NY)
        after[(c, s1_of(a))] = a.strftime("%Y%m%d") in di and a > closes[di[a.strftime("%Y%m%d")]]
for lab, want in (("장 마감 뒤 접수", True), ("개장 전 · 장중 접수", False)):
    for nm, k in (("S0-1 → S0", -1), ("S0 → S1", 0), ("S1 → S1+1", 1)):
        v, nn = [], 0
        for (c, i), aft in after.items():
            j = i + k
            if aft != want or not 1 <= j <= LAST:
                continue
            for kd, T in OPT.items():
                x, y = T.get(D[j - 1]), T.get(D[j])
                if x and y:
                    ss = sorted(s for s in tick.get(c, ()) if x.get(s, (0,))[0] and y.get(s, (0,))[0])
                    if ss:
                        v.append(math.log(y[ss[0]][0] / x[ss[0]][0]))
                        nn += kd == "새"
                        break
        log(f"  {lab} · {nm}: n={len(v)}(새 정의 {nn}) 중앙 {med(v):+.3f} · 떨어진 비율 {sum(x < 0 for x in v) / len(v) if v else float('nan'):.0%}")

# ── 관문 ──
runs = ev.execute("SELECT COUNT(DISTINCT session_date) FROM ledger_run WHERE status IN ('ok','edgar_closed')").fetchone()[0]
flags = [D[i] in good_new for i in range(di[good_new[0]], LAST + 1)] if good_new else []


def g1_ok(fl, n_run):
    return sum(fl) >= 20 and sum(fl[-20:]) >= 18 and n_run >= 20


def ahead(n):
    """마지막 세션 뒤 n 번째 거래일(정기 휴장일만 뺀다)."""
    d = dt.date(int(D[LAST][:4]), int(D[LAST][4:6]), int(D[LAST][6:]))
    while n > 0:
        d += dt.timedelta(days=1)
        n -= d.weekday() < 5 and d not in exchange_holidays(d.year)
    return d


def eta(good, miss):
    """G1 을 채우고 정상 세션이 good 개가 되는 가장 이른 세션 — miss 번에 한 번 빠진다고 볼 때(0 = 안 빠짐)."""
    fl = list(flags)
    for n in range(1, 2000):
        fl.append(not (miss and n % miss == 0))
        if g1_ok(fl, runs + n) and sum(fl) >= good:
            return ahead(n)
    return "닿지 않음"


g1 = g1_ok(flags, runs)
log(f"\n[관문 G1] 새 정의 정상 세션 {len(good_new)}/20 · 최근 20거래일 중 정상 {sum(flags[-20:])}/18 · 원장 세션 {runs}/20 → {'통과 — 건수와 흐름을 다시 읽는다' if g1 else '미달 — 수익을 재지 않는다'}")
if not g1:
    log(f"  가장 이른 세션: 모두 정상이면 {eta(20, 0)} · 10번에 1번 빠지면 {eta(20, 10)}")
g2 = g1 and len(good_new) >= 60
log(f"[관문 G2] 정상 세션 {len(good_new)}/60 → " + ("칸별 판정: 5일로 닿는 칸 " + str([f"{c[0]}×{c[1]}" for c in cells if c[5] == "닿음"]) + " · 나머지는 닫는다" if g2 else f"아직 판정하지 않는다(위 칸별 흐름은 미리보기) · 가장 이른 세션 {eta(60, 0)} · 10번에 1번 빠지면 {eta(60, 10)}"))
log("[관문 G3] 사전등록이 없어 재지 않는다. 이 스크립트에는 수익 계산이 없다.")
_log.close()
