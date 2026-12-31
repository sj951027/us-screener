from common import *
import logging
os.environ["US_SESSION_DATE"]="20261229"
syms=[f"S{i:04d}" for i in range(1200)]
c=sqlite3.connect(TMP/"us_seed.db"); c.execute("CREATE TABLE listing_daily(date,symbol,name,exchange,etf,financial_status)")
c.executemany("INSERT INTO listing_daily VALUES('20261229',?,'Co Common Stock','NYSE','N','N')",[(s,) for s in syms]); c.commit(); c.close()
c=sqlite3.connect(TMP/"us_ohlcv.db"); c.execute("CREATE TABLE daily_ohlcv(symbol,date,close)")
c.executemany("INSERT INTO daily_ohlcv VALUES(?,'20261229',10.0)",[(s,) for s in syms])
c.execute("CREATE TABLE sector_cache(symbol TEXT PRIMARY KEY, sector TEXT, industry TEXT, updated TEXT)")
c.executemany("INSERT INTO sector_cache VALUES(?,'Tech','Software','20260901')",[(s,) for s in syms[:530]]); c.commit(); c.close()
MODE={"ok":set(syms)}
class T:   # yfinance 1.x: 401 이면 예외 없이 logger.error 뒤 info 가 {'trailingPegRatio': None}
    def __init__(s,x): s.x=x
    @property
    def fast_info(s):
        ok=s.x in MODE["ok"]; return types.SimpleNamespace(market_cap=1e9 if ok else None,shares=1e8 if ok else None)
    @property
    def info(s): MODE["n"]=MODE.get("n",0)+1; return {"trailingPegRatio":None}
m=types.ModuleType("yfinance"); m.Ticker=T; sys.modules["yfinance"]=m
import us_calendar, us_rotate_collector as R
class D(dt.date):
    @classmethod
    def today(cls): return cls(2026,12,30)
R.dt.date=D
print("[1] 섹터 조회가 전부 401(예외 없음)"); run(R,tail=1); print("    섹터 조회 시도",MODE["n"],"· 받은 것",len(q("us_ohlcv.db","SELECT 1 FROM sector_cache WHERE updated!='20260901'")))
print("[2] 배치 600 중 1종목만 시총이 옴"); MODE["ok"]={syms[600]}; run(R,tail=2)
print("    위치/정체 상태",q("us_ohlcv.db","SELECT * FROM rotate_state"),"· 20261229 시총 행",q("us_ohlcv.db","SELECT COUNT(*) FROM valuation_rotate WHERE symbol>='S0600'"),"· STALE 이 보는 MAX(date)",q("us_ohlcv.db","SELECT MAX(date) FROM valuation_rotate"))
