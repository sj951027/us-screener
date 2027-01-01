# -*- coding: utf-8 -*-
"""s02_measure.py — 색인만으로 '사라진 종목'을 얼마나 잇나(정본은 mode=ro 로만 연다 · 네트워크 0 · 수익 계산 없음).
  1. 정답이 있는 구간: 2026-07-13 ~ 12-30 에 상장 목록에서 사라져 돌아오지 않은 종목 → Form 25 · 15 가 있나, 날짜는 얼마나 어긋나나
  2. 정본이 못 본 구간: 2024Q4 에 Form 25 를 낸 회사 → 종목코드로 이어지나, 시세가 있나
사용: python s02_measure.py <정본 폴더> → out/measure.txt · out/gone_common_2026.csv · out/form25_2024q4.csv"""
import collections as C
import csv
import datetime as dt
import re
import sqlite3
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import form25 as F                        # noqa: E402
from us_mine_badges import same_house     # noqa: E402  회사 이름 둘이 한 집안인가

SRC = Path(sys.argv[1])
fh = open(HERE / "out/measure.txt", "w", encoding="utf-8", newline="\n")
day = lambda s: dt.date.fromisoformat(s if "-" in s else f"{s[:4]}-{s[4:6]}-{s[6:]}")


def say(*a):
    print(*a)
    print(*a, file=fh)


def ro(name):
    return sqlite3.connect(f"{(SRC / name).resolve().as_uri()}?mode=ro", uri=True)


def pc(k, n):
    return f"{k}/{n}" + (f" = {100 * k / n:.0f}%" if n else "")


def common_name(n, s=""):
    """상장 목록의 이름이 보통주인가 — 워런트 · 유닛 · 권리 · 우선주 · 채권 · 발행 전 거래(when-issued)를 뺀다. 이름이 회사명뿐이면(ARI · TWO 꼴) 코드에 꼬리가 없을 때만 보통주로 본다."""
    k = F.kinds(re.sub(r"(?i)when[- ]issued.*", "warrant", n or ""))
    return k == {"common"} or not k and bool(re.fullmatch(r"[A-Z]{1,5}", s))


yahoo = lambda s: s.replace("$", "-P").replace(".", "-")
SPAC = re.compile(r"ACQUI|FINTECH ECOSYSTEM|DISRUPTIVE TECH|PERCEPTION CAPITAL|LEARN CW|BLANK CHECK", re.I)
FUND = re.compile(r"\bFUNDS?\b|\bETF\b|INCOME|MUNICIPAL|TORTOISE|\bTERM\b|STRATEGIC|HIGH YIELD|ALCENTRA|INFRASTRUCTURE FUND", re.I)      # 이름으로만 가른 어림


# ── 종목코드 이력: cik → [(코드, 마지막으로 본 날)] ───────────────
con = ro("us_fundamentals.db")
now_cik = C.defaultdict(set)              # 지금 SEC 표
hist = C.defaultdict(dict)
top = con.execute("SELECT MAX(updated) FROM cik_ticker").fetchone()[0]
for c, t, u in con.execute("SELECT cik, ticker, updated FROM cik_ticker"):
    t = t.upper().replace(".", "-")
    if u == top:
        now_cik[c].add(t)
    hist[c][t] = max(hist[c].get(t, ""), u)
IT = C.defaultdict(set)
CLEAN = {s: F.clean_symbol(s) for s, in con.execute("SELECT DISTINCT symbol FROM insider_tx WHERE symbol IS NOT NULL")}
NAME = {c: n for c, n in con.execute("SELECT cik, name FROM cik_ticker ORDER BY updated")}
for c, s, d in con.execute("SELECT DISTINCT issuer_cik, symbol, filed FROM insider_tx WHERE symbol IS NOT NULL AND filed IS NOT NULL"):
    s = CLEAN[s]
    if s:
        IT[c].add((s, d))                                             # 신고한 날을 모두 남긴다
        hist[c][s] = max(hist[c].get(s, ""), d)
N301 = C.defaultdict(list)               # 8-K 항목 3.01(상장요건 통지). 합병 완료 때도 2.01 과 함께 적히므로 2.01 이 있는 것은 뺀다
for c, f in con.execute("SELECT cik, filed FROM earnings_events WHERE items LIKE '%3.01%' AND items NOT LIKE '%2.01%' AND filed>='2025-06-01'"):
    N301[c].append(f)
con.close()
by_sym = C.defaultdict(set)
for c, v in hist.items():
    for s in v:
        by_sym[s].add(c)

# ── 색인 ──────────────────────────────────────────────────────────
Q = {q: F.read_index(HERE / f"work/idx/form_{q}.gz") for q in ("2026Q3", "2026Q4", "2024Q4")}
say("== 0. 색인(분기마다 요청 1회) — 접수번호로 한 번씩 센 건수")
for q, rows in Q.items():
    n = C.Counter("25-NSE" if r["form"].startswith("25-NSE") else "25" if r["form"] in F.FORM25 else "15(12b·12g)" if r["form"].startswith("15-12") else "15-15D" if r["form"].startswith("15-15D") else "15F" for r in {r["accn"]: r for r in rows}.values())
    say(f"   {q}: {dict(n)} · 회사 둘 이상이 함께 낸 접수 {sum(v > 1 for v in C.Counter(r['accn'] for r in rows).values())} · 회사 {len({r['cik'] for r in rows})} · 파일 {(HERE / f'work/idx/form_{q}.gz').stat().st_size / 1e6:.1f}MB")

# ── 1. 상장 목록에서 사라진 것 ────────────────────────────────────
con = ro("us_seed.db")
last = con.execute("SELECT MAX(date) FROM listing_daily").fetchone()[0]
gone = con.execute("SELECT symbol, MAX(date), name, etf FROM listing_daily GROUP BY symbol HAVING MAX(date)<?", (last,)).fetchall()
sessions = [d for d, in con.execute("SELECT DISTINCT date FROM listing_daily ORDER BY 1")]
now_list = con.execute("SELECT symbol, name, etf FROM listing_daily WHERE date=?", (last,)).fetchall()
live = {yahoo(s) for s, n, e in now_list if e != "Y" and common_name(n, s)}      # 지금 상장된 보통주
listed = {yahoo(s) for s, n, e in now_list}                                       # 지금 거래소에 있는 모든 코드
con.close()
com = [(s.replace(".", "-"), d, n) for s, d, n, etf in gone if etf != "Y" and common_name(n, s)]
say(f"\n== 1. 2026-07-13 ~ {last}: 상장 목록에서 사라진 {len(gone)}종목 중 ETF {sum(g[3] == 'Y' for g in gone)} · 보통주 {len(com)}")
by_cik = C.defaultdict(list)
for r in Q["2026Q3"] + Q["2026Q4"]:
    by_cik[r["cik"]].append(r)
out, lag, cls = [], [], C.Counter()
for s, d, n in sorted(com, key=lambda x: x[1]):
    near = lambda r: -60 <= (day(r["filed"]) - day(d)).days <= 180      # 거래소가 내쫓은 종목은 이의 절차가 끝난 뒤에야 Form 25 가 나온다
    ciks = by_sym.get(s, set())
    f25 = sorted((r for c in ciks for r in by_cik.get(c, ()) if r["form"] in F.FORM25 and near(r)), key=lambda r: abs((day(r["filed"]) - day(d)).days))
    f15 = [r for c in ciks for r in by_cik.get(c, ()) if r["form"].startswith("15") and -30 <= (day(r["filed"]) - day(d)).days <= 120]
    other = sorted({t for c in ciks for t in now_cik.get(c, ()) if t != s and t in live})      # 워런트만 남은 회사는 살아 있는 것으로 세지 않는다
    what = "CIK 모름" if not ciks else "다른 코드로 살아 있음" if other else "form25+15" if f25 and f15 else "form25" if f25 else "form15" if f15 else "서류 없음"
    cls[what] += 1
    warned = any(-400 <= (day(x) - day(d)).days < -10 for c in ciks for x in N301.get(c, ()))
    if f25 and not other:
        lag.append((day(f25[0]["filed"]) - day(d)).days)
    out.append(dict(symbol=s, last_listed=d, name=n[:60], what=what, form25_filed=f25[0]["filed"] if f25 else "", lag_days=(day(f25[0]["filed"]) - day(d)).days if f25 else "", form15_filed=min(r["filed"] for r in f15) if f15 else "", now_codes=" ".join(other[:3]), notice_301=int(warned)))
say("   가른 결과", dict(cls.most_common()), "· 살아 있는데도 Form 25 를 낸 것(거래소 옮김 등)", sum(x["what"] == "다른 코드로 살아 있음" and bool(x["form25_filed"]) for x in out))
hit = sum(v for k, v in cls.items() if k.startswith("form"))
dead_n = len(com) - cls["다른 코드로 살아 있음"]
say(f"   살아 있는 것을 뺀 {dead_n}종목 중 Form 25 또는 15 로 잡힘 {pc(hit, dead_n)} · CIK 를 아는 것만 {pc(hit, dead_n - cls['CIK 모름'])}")
say(f"   Form 25 접수일 − 목록에 마지막으로 보인 날(달력일): 중앙 {st.median(lag):.0f} · 5~95% {sorted(lag)[int(.05 * len(lag))]} ~ {sorted(lag)[int(.95 * len(lag))]} · 7일 안 {pc(sum(abs(x) <= 7 for x in lag), len(lag))}")
late = [x for x in out if x["last_listed"] > "20260819"]                # cik_ticker 를 모으기 시작한 날 뒤
z = C.Counter(x["what"] for x in late)
k = sum(v for a, v in z.items() if a.startswith("form"))
say(f"   2026-08-20 뒤에 사라진 {len(late)}종목만: {dict(z.most_common())} → 살아 있는 것을 빼고 {pc(k, len(late) - z['다른 코드로 살아 있음'])}")
early = [x for x in out if x["last_listed"] <= "20261001" and x["what"] != "다른 코드로 살아 있음"]
got, unk = sum(x["what"].startswith("form") for x in early), sum(x["what"] == "CIK 모름" for x in early)
say(f"   10-01 까지 사라져 석 달 넘게 지난 것: 잡힘 {pc(got, len(early))} · CIK 를 아는 것만 {pc(got, len(early) - unk)}")
none, have = [x for x in out if x["what"] == "서류 없음"], [x for x in out if x["what"].startswith("form25")]
say(f"   사라지기 10일 넘게 전(400일 안)에 상장요건 통지(8-K 3.01, 2.01 없음)가 있던 것: 서류 없음 {pc(sum(x['notice_301'] for x in none), len(none))} · Form 25 있음 {pc(sum(x['notice_301'] for x in have), len(have))}")
for nm, z in (("7일 안에 접수", [x for x in have if abs(x["lag_days"]) <= 7]), ("7일 넘게 어긋남", [x for x in have if abs(x["lag_days"]) > 7])):
    say(f"   Form 25 가 {nm}: Form 15 도 낸 것 {pc(sum(x['what'] == 'form25+15' for x in z), len(z))}")
# 반대 방향: 색인만 보고 '죽었다'고 부르면 얼마나 맞나
for nm, want in (("Form 25 만 보고", lambda c, r: True), ("Form 25 뒤 120일 안에 같은 회사의 Form 15(12b·12g)", lambda c, r: any(x["form"].startswith("15-12") and 0 <= (day(x["filed"]) - day(r["filed"])).days <= 120 for x in by_cik[c]))):
    k = [c for c, v in by_cik.items() if hist.get(c) and any(r["form"] in F.FORM25 and "2026-07-20" <= r["filed"] <= "2026-11-30" and want(c, r) for r in v)]
    say(f"   {nm} → 종목코드를 아는 회사 {len(k)}곳 중 SEC 종목표에 없음 {pc(sum(c not in now_cik for c in k), len(k))} · 거래소 목록에 없음 {pc(sum(not now_cik.get(c, set()) & listed for c in k), len(k))}")
with open(HERE / "out/gone_common_2026.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, list(out[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(out)

# ── 2. 정본이 못 본 구간 ──────────────────────────────────────────
con = ro("us_ohlcv.db")
span = {s: (a, b) for s, a, b in con.execute("SELECT symbol, MIN(date), MAX(date) FROM daily_ohlcv GROUP BY symbol")}
con.close()
say("\n== 2. 2024Q4 에 Form 25 를 낸 회사 — 정본 시세에 있나")
v24 = C.defaultdict(list)
for r in Q["2024Q4"]:
    v24[r["cik"]].append(r)
rows, n = [], C.Counter()
for c, v in sorted(v24.items()):
    f = sorted((r for r in v if r["form"] in F.FORM25), key=lambda r: r["filed"])
    if not f:
        continue
    filed = f[0]["filed"]
    sym_it, sym_ct = F.link(IT.get(c, ()), filed), sorted(now_cik.get(c, ()))
    has15 = any(r["form"].startswith("15-12") and r["filed"] >= filed for r in v)
    px = span.get(sym_it) if sym_it else None
    around = bool(px and px[0] <= filed.replace("-", "") and px[1] >= filed.replace("-", ""))
    heirs = [x for x, t in now_cik.items() if sym_it in t and x != c]                       # 그 코드를 지금 쓰는 다른 회사. 개편으로 CIK 만 바뀐 한 집안이면 제 시세다
    alien = bool(heirs) and not any(same_house(f[0]["company"], NAME.get(x)) for x in heirs)
    k = "지금도 거래소에 있음" if now_cik.get(c, set()) & listed else "코드 모름" if not sym_it else "시세 있음" if around and not alien else "시세 없음"
    sort = "스팩" if SPAC.search(f[0]["company"]) else "펀드" if FUND.search(f[0]["company"]) else "영업회사 등"
    n[k] += 1
    rows.append(dict(cik=c, company=f[0]["company"], filed=filed, form=f[0]["form"], form15=int(has15), symbol=sym_it or "", now=" ".join(sym_ct[:3]), status=k, sort=sort, sec_table=int(c in now_cik), reused=int(alien), px_first=px[0] if px else "", px_last=px[1] if px else ""))
say(f"   회사 {len(rows)}곳: {dict(n.most_common())}")
lost = [r for r in rows if r["status"] == "시세 없음"]
say(f"   코드를 되찾았는데 정본 시세가 없는 곳 {len(lost)}: {dict(C.Counter(r['sort'] for r in lost).most_common())}(이름으로 가름) · 같은 분기 Form 15 까지 낸 곳 {sum(r['form15'] for r in lost)} · 장외 등으로 SEC 종목표에는 남은 곳 {sum(r['sec_table'] for r in lost)}")
for k in ("영업회사 등", "스팩", "펀드"):
    say(f"     {k}: {[r['symbol'] for r in lost if r['sort'] == k]}")
say(f"   같은 코드를 지금 남이 쓰는 것(코드만으로 이으면 틀림): {[r['symbol'] for r in rows if r['reused']]}")
unk = [r for r in rows if r["status"] == "코드 모름"]
say(f"   코드 모름 {len(unk)}곳 예: {[r['company'][:32] for r in unk[:12]]}")
with open(HERE / "out/form25_2024q4.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
fh.close()
