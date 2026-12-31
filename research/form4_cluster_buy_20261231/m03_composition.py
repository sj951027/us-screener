# -*- coding: utf-8 -*-
"""m03_composition.py — 사건이 어떤 종목 · 어떤 매수로 이루어졌는지 센다(결과를 본 뒤 덧붙인 설명용). 사건 뒤 수익은 쓰지 않는다. DB 는 mode=ro.
업종은 지금 분류(sector_cache)라 당시 값이 아니다.   사용: python m03_composition.py <정본 DB 폴더>   → out/composition.txt"""
import re
import sys
from pathlib import Path

import pandas as pd

from lib_px import ro

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SRC, HERE = sys.argv[1], Path(__file__).resolve().parent
OUT = open(HERE / "out" / "composition.txt", "w", encoding="utf-8", newline="\n")


def say(*a):
    print(*a)
    print(*a, file=OUT)


ev = pd.read_csv(HERE / "out" / "events.csv", dtype={"entry": str}, usecols=["group", "symbol", "filed", "entry", "N", "usd", "px"], keep_default_na=False)
P, S, F = ro(SRC, "us_ohlcv.db"), ro(SRC, "us_seed.db"), ro(SRC, "us_fundamentals.db")
sec = pd.read_sql_query("SELECT symbol, sector, industry FROM sector_cache", P).set_index("symbol")
last = P.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
uni = pd.Series([x for (x,) in P.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=?", (last,))])
cols = [r[1] for r in S.execute("PRAGMA table_info(listing_daily)")]
nm = next(c for c in cols if "name" in c.lower())
name = dict(S.execute(f"SELECT symbol, {nm} FROM listing_daily"))


def kind(s):
    x, y = sec.sector.get(s), str(sec.industry.get(s) or "")
    if re.search(r"\bFund\b|Municipal|Income Trust|Closed.?End", name.get(s) or "", re.I) and not (x or ""):
        return "펀드(이름으로 추정)"
    return "은행" if "Bank" in y else x or "분류 없음"


g = {k: v.symbol.map(kind).value_counts(normalize=True) for k, v in ev.groupby("group", sort=False)}
g[f"점수 유니버스({last})"] = uni.map(kind).value_counts(normalize=True)
t = pd.DataFrame(g).fillna(0).sort_values("K2", ascending=False)
say("[업종 구성, %] — 은행은 금융에서 따로 뗌\n" + (100 * t).round(1).to_string())
say("\n[창 매수금액 $]\n" + ev.groupby("group", sort=False).usd.quantile([.1, .25, .5, .75, .9]).unstack().round(0).to_string())
say("\n[군집에서 같은 날 · 같은 단가로 산 사람이 2명 이상인 사건 — 증자 참여 · 회사 배정 매수가 섞였다는 간접 표시]")
tx = pd.read_sql_query("SELECT UPPER(TRIM(symbol)) symbol, owner_cik, trans_date, shares, price, filed FROM insider_tx WHERE code='P' AND (is_officer=1 OR is_director=1) AND shares>0 AND price>0 AND filed>='2023-09-01'", F)
by = {s: d for s, d in tx.groupby("symbol")}
for k in ("K2", "K3", "KO"):
    n = tot = 0
    for r in ev[ev.group == k].itertuples():
        d = by.get(r.symbol)
        a = (pd.Timestamp(r.filed) - pd.Timedelta(days=29)).strftime("%Y-%m-%d")
        w = d[(d.filed >= a) & (d.filed <= r.filed)]
        tot += 1
        n += bool((w.groupby(["trans_date", "price"]).owner_cik.nunique() >= 2).any())
    say(f"{k}: {n}/{tot} = {n / tot:.1%}")
say("\n[한 달 사건 수 중앙]", ev.groupby(["group", ev.entry.str[:6]]).size().groupby("group").median().to_dict())
OUT.close()
