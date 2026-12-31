# -*- coding: utf-8 -*-
"""m01_capability.py — 지금 가진 Form 4 자료로 무엇이 구분되고 무엇이 안 되는지 센다. 사건 뒤 수익은 계산하지 않는다. DB 는 mode=ro.
사용: python m01_capability.py <정본 DB 폴더>   → out/capability.txt"""
import re
import sqlite3
import sys
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SRC, HERE = Path(sys.argv[1]), Path(__file__).resolve().parent
OUT = open(HERE / "out" / "capability.txt", "w", encoding="utf-8", newline="\n")


def say(*a):
    print(*a)
    print(*a, file=OUT)


def ro(name):
    return sqlite3.connect(f"file:{(SRC / name).as_posix()}?mode=ro", uri=True)


def table(con, sql, args=()):
    say(pd.read_sql_query(sql, con, params=args).to_string(index=False), "\n")


F, E, P, S = ro("us_fundamentals.db"), ro("us_events.db"), ro("us_ohlcv.db"), ro("us_seed.db")

say("== A. 분기 묶음 insider_tx (us_fundamentals.db) ==")
say("열:", ", ".join(r[1] for r in F.execute("PRAGMA table_info(insider_tx)")))
table(F, "SELECT COUNT(*) 행, COUNT(DISTINCT accn) 공시, COUNT(DISTINCT quarter) 분기, MIN(filed) 첫공시일, MAX(filed) 끝공시일, SUM(code='P') P행, SUM(code='S') S행 FROM insider_tx")
table(F, """SELECT substr(filed,1,4) 연도, COUNT(*) P행, SUM(is_officer) 임원, SUM(is_director) 이사, SUM(is_officer=0 AND is_director=0 AND is_tenpct=1) 대주주만,
 SUM(is_officer=0 AND is_director=0 AND is_tenpct=0) 표시없음, SUM(price IS NULL OR price<=0) 단가없음, SUM(shares IS NULL OR shares<=0) 주수없음, COUNT(DISTINCT owner_cik) 신고인
 FROM insider_tx WHERE code='P' GROUP BY 1""")
p = pd.read_sql_query("SELECT accn, issuer_cik, UPPER(TRIM(symbol)) symbol, owner_cik, is_officer, is_director, is_tenpct, trans_date, code, shares, price, shares_after, filed FROM insider_tx WHERE filed>='2023-07-13'", F)
say(f"공시 하나에 owner_cik 가 둘 이상 붙은 공시: {(p.groupby('accn').owner_cik.nunique() > 1).sum()}건 / {p.accn.nunique()}건 → 공동 신고의 둘째 신고인부터는 버려져 있다")
q = p[(p.code == "P") & ((p.is_officer == 1) | (p.is_director == 1)) & (p.shares > 0) & (p.price > 0)].copy()
say(f"2023-07-13 이후 임원·이사 P행(주수·단가 있음) {len(q):,} · 공시 {q.accn.nunique():,} · 종목 {q.symbol.nunique():,}")
k = ["symbol", "trans_date", "shares", "price", "shares_after"]
g = q.groupby(k).owner_cik.nunique()
say(f"서로 다른 신고인이 '거래일·주수·단가·거래 뒤 보유'까지 똑같이 적은 거래(같은 거래의 중복 신고로 봄): {(g > 1).sum()}건 / {len(g):,}건")
g2 = q.groupby(k[:-1]).owner_cik.nunique()
say(f"  보유 주수를 빼고 같은 것: {(g2 > 1).sum()}건(증자 참여처럼 여러 사람이 같은 수량을 산 것이 섞임)")
q["usd"] = q.shares * q.price
a = q.groupby("accn").usd.sum()
say("공시당 매수 금액($) 분위:", {f"{x:.0%}": round(v) for x, v in a.quantile([.05, .25, .5, .75, .95, .99]).items()})
lag = (pd.to_datetime(q.filed, errors="coerce") - pd.to_datetime(q.trans_date, errors="coerce")).dt.days
say("공시 지연(일) 분위:", {f"{x:.0%}": v for x, v in lag.quantile([.5, .9, .95, .99]).items()}, f"· 30일 초과 {(lag > 30).mean():.2%}")

say("\n== B. 일별 원장 us_events.db ==")
for t in ("event_ledger", "form4_filing", "form4_owner", "form4_tx", "fetch_queue", "ledger_run", "ledger_change"):
    say(f"{t}: {E.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:,}행 · 열 " + ", ".join(r[1] for r in E.execute(f"PRAGMA table_info({t})")))
table(E, "SELECT run_id, session_date, listed_at, status, settled_date, n_new FROM ledger_run")
table(E, "SELECT * FROM ledger_run_step")
table(E, "SELECT event_type, form, seen_mode, COUNT(*) n, MIN(filing_date) 첫, MAX(filing_date) 끝, SUM(tickers IS NULL) 코드없음 FROM event_ledger WHERE event_type IN ('F4','F5') GROUP BY 1,2,3")
table(E, "SELECT status, COUNT(*) n, MIN(queued_at) 첫 FROM fetch_queue GROUP BY 1")
n = E.execute("SELECT COUNT(*) FROM form4_filing").fetchone()[0]
if n:
    table(E, "SELECT doc_type, aff10b5one, COUNT(*) n FROM form4_filing GROUP BY 1,2")
    table(E, "SELECT t.code, f.aff10b5one, COUNT(*) 거래, COUNT(DISTINCT t.accession_no) 공시 FROM form4_tx t JOIN form4_filing f USING(accession_no) GROUP BY 1,2")
    table(E, "SELECT is_officer, COUNT(*) n, SUM(officer_title IS NOT NULL AND officer_title<>'') 직함있음 FROM form4_owner GROUP BY 1")

say("\n== C. 과거 사건에 직함을 붙일 수 있나 ==")
CEO = re.compile(r"\b(ceo|chief executive|cfo|chief financial|principal executive|principal financial)\b", re.I)
titles = E.execute("SELECT owner_cik, officer_title FROM form4_owner WHERE officer_title IS NOT NULL AND officer_title<>''").fetchall()
own = set(q.owner_cik.dropna().astype(int))
linked = {o for o, _ in titles}
say(f"원장에 직함이 있는 신고인 {len(linked):,}명, 그중 CEO·CFO {len({o for o, t in titles if CEO.search(t)}):,}명 · 2023-07-13 이후 임원·이사 매수자 {len(own):,}명 중 원장에서 직함이 붙는 사람 {len(own & linked):,}명")

say("\n== D. 시세에 없는 매수 종목(생존편향의 크기) ==")
have = {x for (x,) in P.execute("SELECT DISTINCT symbol FROM daily_ohlcv")}
d = q.drop_duplicates(["symbol", "filed"]).assign(yr=lambda x: x.filed.str[:4], ok=lambda x: x.symbol.isin(have))
say(d.groupby("yr").ok.agg(공시일="size", 시세있음="mean").round(3).to_string())
say("\nlisting_daily 첫날", S.execute("SELECT MIN(date) FROM listing_daily").fetchone()[0], "· 시세 마지막 날", P.execute("SELECT MAX(date) FROM daily_ohlcv").fetchone()[0])
OUT.close()
