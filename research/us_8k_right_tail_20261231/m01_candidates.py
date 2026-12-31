# -*- coding: utf-8 -*-
"""m01_candidates.py — 후보별로 '지금 과거를 잴 수 있나'를 센다 + 당시 가격 복원의 정확도. 사건 뒤 수익은 계산하지 않는다. DB 는 mode=ro.
사용: python m01_candidates.py <정본 DB 폴더>   → out/candidates.txt"""
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

import lib_ev
import lib_px
from lib_px import ro

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SRC, OUT = Path(sys.argv[1]), open(Path(__file__).resolve().parent / "out" / "candidates.txt", "w", encoding="utf-8", newline="\n")


def say(*a):
    print(*a, flush=True)
    print(*a, file=OUT, flush=True)


mk = lib_px.Market(SRC, say, returns=False)
D, nd = mk.D, mk.nd
last = {h: D[nd - 1 - h] for h in lib_px.HS}
say("결과가 다 나온 마지막 진입일:", last)

say("\n== 1. 격주 공매도 잔고 (us_ohlcv.db short_interest — us_short.db 라는 파일은 없다) ==")
c = ro(SRC, "us_ohlcv.db")
si = pd.read_sql_query("SELECT settlement_date s, symbol k, short_qty q, days_to_cover dtc FROM short_interest WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND short_qty>0", c)
ends = sorted(si.s.unique())
say(f"결제일 {len(ends)}개 {ends[0]} ~ {ends[-1]} · 행 {len(si):,} · 형식 불량 결제일 행 {c.execute('SELECT COUNT(*) FROM short_interest').fetchone()[0] - c.execute(chr(83) + 'ELECT COUNT(*) FROM short_interest WHERE settlement_date GLOB ' + chr(39) + '20[0-9][0-9][0-9][0-9][0-9][0-9]' + chr(39)).fetchone()[0]:,}")
key = {s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(mk.syms)}
P = si.assign(j=si.k.map(key)).dropna(subset=["j"]).pivot_table(index="s", columns="j", values="q", aggfunc="first")
n30, n50 = [], []
for a, b in zip(ends, ends[1:]):
    i = int(np.searchsorted(D, b))
    if b < "20231031" or i + 1 >= nd:
        continue
    ch = (P.loc[b] / P.loc[a] - 1).dropna()
    j = ch.index.astype(int)
    f = mk.FAC[min(i, nd - 1), j] / mk.FAC[max(int(np.searchsorted(D, a, side='right')) - 1, 0), j]
    ok = mk.G[i + 1, j] & (np.abs(f - 1) < 0.25)
    n30.append(int((ch.to_numpy()[ok] <= -0.30).sum()))
    n50.append(int((ch.to_numpy()[ok] <= -0.50).sum()))
say(f"가드 통과 종목 중 직전 결제일보다 잔고 −30% 이하: 결제일당 중앙 {np.median(n30):.0f} (결제일 {len(n30)}개, 합 {sum(n30):,}) · −50% 이하: 중앙 {np.median(n50):.0f} (합 {sum(n50):,})")

say("\n== 2. 일별 공매도 거래 비중 (us_shortvol.db) ==")
s = ro(SRC, "us_shortvol.db")
say("행 · 날 · 처음 · 끝:", s.execute("SELECT COUNT(*), COUNT(DISTINCT date), MIN(date), MAX(date) FROM short_volume_daily").fetchone())

say("\n== 3. 옵션 IV · 스큐 (us_options.db) ==")
o = ro(SRC, "us_options.db")
op = pd.read_sql_query("SELECT date, COUNT(DISTINCT symbol) sym, AVG(coalesce(atm_iv_put,0)>=0.08) good, AVG(atm_iv_put IS NULL) nul FROM option_daily GROUP BY date ORDER BY date", o)
g = op[op.good >= 0.9]
say(f"세션 {len(op)}개 {op.date.min()} ~ {op.date.max()} · 풋 IV 0.08 이상 행이 90% 이상인 정상 세션 {len(g)}개 · 정상이고 800종목 이상 {(g.sym >= 800).sum()}개")
for h in lib_px.HS:
    say(f"  정상 세션 가운데 다음 거래일 진입 뒤 {h}거래일이 닫힌 것 {sum(1 for d in g.date if d in mk.di and mk.di[d] + 1 + h < nd)}개")
say("option_term:", o.execute("SELECT COUNT(*), COUNT(DISTINCT date), MIN(date), MAX(date) FROM option_term").fetchone())

say("\n== 4. 일별 공시 원장 (us_events.db) ==")
e = ro(SRC, "us_events.db")
for r in e.execute("SELECT event_type, seen_mode, COUNT(*), MIN(filing_date), MAX(filing_date) FROM event_ledger WHERE event_type IN ('8K','OFFER','SHELF','LATE') GROUP BY 1,2"):
    say(" ", r)

say("\n== 5. 8-K 항목 (us_fundamentals.db earnings_events) ==")
f = ro(SRC, "us_fundamentals.db")
say("8-K 건수 · 처음 · 끝:", f.execute("SELECT COUNT(*), MIN(filed), MAX(filed) FROM earnings_events WHERE form='8-K'").fetchone(), "· items 빈 것", f.execute("SELECT COUNT(*) FROM earnings_events WHERE form='8-K' AND coalesce(items,'')=''").fetchone()[0])
tk, Da = lib_ev.tickers(SRC, mk.sj), np.array(D)
raw = f.execute("SELECT cik, substr(accepted,1,10), items FROM earnings_events WHERE form='8-K' AND accepted>='2023-10-31'").fetchall()
n = Counter()
for cik, a, items in raw:
    i = int(np.searchsorted(Da, a.replace("-", ""), side="right"))
    if i < mk.i0 or i >= nd - 60 or not any(mk.G[i, j] for j in tk.get(cik, ())):
        continue
    its = {x.strip() for x in (items or "").split(",")}
    n.update(its)
    n["1.01(2.02 없이)"] += "1.01" in its and "2.02" not in its
    n["8.01(2.02 없이)"] += "8.01" in its and "2.02" not in its
say("가드 통과 종목의 8-K, 60거래일이 닫힌 것(UTC 날짜 어림):", dict(sorted(n.items(), key=lambda x: -x[1])))

say("\n== 6. 당시 가격 복원이 맞나 (FINRA 평균거래량 ÷ 야후 평균거래량) ==")
i0 = mk.i0
pool = mk.Gold[i0:]                       # 진입일 i 의 판정일은 i-1
fac, kn = mk.FAC[i0 - 1:-1], mk.fac_known[i0 - 1:-1]
say(f"옛 가드 통과 종목-일 {pool.sum():,}: 비율을 구한 것 {kn[pool].mean():.2%} · 0.8 ~ 1.25 라 1 로 본 것 {((fac[pool] == 1) & kn[pool]).mean():.2%} · 2.5배 이상(뒤에 병합) {(fac[pool] >= 2.5).mean():.2%} · 0.6배 이하(뒤에 분할) {(fac[pool] <= 0.6).mean():.2%}")
new = mk.G[i0:]
yr = np.array([d[:4] for d in D[i0:]])
for y in sorted(set(yr)):
    m = yr == y
    say(f"  {y}: 옛 가드 일평균 {pool[m].sum(1).mean():.0f} → 새 가드 {new[m].sum(1).mean():.0f} · 옛 가드에만 {(pool[m] & ~new[m]).sum(1).mean():.0f} · 새 가드에만 {(new[m] & ~pool[m]).sum(1).mean():.0f}")
sp = pd.read_sql_query("SELECT symbol, date, ratio, status FROM split_events WHERE ratio>0 AND status='adjusted' AND date>='20231101'", c)
rows = []
for r in sp.itertuples():
    j, i = mk.sj.get(r.symbol), int(np.searchsorted(Da, r.date))
    if j is None or i < 25 or i + 25 >= nd:
        continue
    after = mk.FAC[min(i + 22, nd - 1), j]          # 뒤에 또 있는 분할의 몫은 나눠 뺀다
    rows.append((r.symbol, r.date, r.ratio, mk.FAC[i - 22, j] / after, mk.fac_known[i - 22, j] and mk.fac_known[i + 22, j]))
q = pd.DataFrame(rows, columns=["symbol", "date", "ratio", "est", "known"])
q["err"] = q.est * q.ratio
say(f"알려진 분할 {len(q)}건(조정 끝난 것, 앞뒤 22거래일이 있는 것) 중 비율을 구한 것 {q.known.sum()} · (추정 × 실제) 가 0.8 ~ 1.25 {q.err[q.known].between(.8, 1.25).mean():.1%} · 0.5 ~ 2 {q.err[q.known].between(.5, 2).mean():.1%}")
sc = pd.read_sql_query("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0'", c)
A = Counter()
for d, x in sc.groupby("date"):
    if d not in mk.di or mk.di[d] + 1 >= nd or d > "20261215":
        continue
    i, rec = mk.di[d] + 1, set(x.symbol)
    o_, n_ = ({mk.syms[j] for j in np.flatnonzero(G[i])} for G in (mk.Gold, mk.G))
    A["세션"] += 1
    A["옛가드"] += len(o_)
    A["옛가드_기록에없음"] += len(o_ - rec)
    A["새가드"] += len(n_)
    A["새가드_기록에없음"] += len(n_ - rec)
    bad = o_ - n_
    A["옛가드에만"] += len(bad)
    A["옛가드에만_기록에있음"] += len(bad & rec)
    A["새가드에만"] += len(n_ - o_)
    A["새가드에만_기록에있음"] += len((n_ - o_) & rec)
say("그날 실제 기록(score_daily us_mus_v0)과 대조, 종목-일 합:", dict(A))
OUT.close()
