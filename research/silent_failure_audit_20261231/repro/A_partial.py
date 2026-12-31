"""수집기 main() 을 가짜 야후로 돌린다: 100종목 중 SNDK·HUBB 는 마지막 이틀 봉이 NaN, 5종목은 이틀째 행이 없음, 상장 목록에만 있는 1종목."""
import sys, os, types, tempfile, sqlite3
sys.path.insert(0, __import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
import pandas as pd
T=tempfile.mkdtemp(); os.environ["US_DATA_DIR"]=T; os.environ["GITHUB_ENV"]=T+"/env"; open(T+"/env","w").close(); os.environ["US_SESSION_DATE"]="20261223"
syms=["SNDK","HUBB"]+[f"AA{i:02}" for i in range(97)]+["NEVR"]
s=sqlite3.connect(T+"/us_seed.db"); s.execute("create table listing_daily(date,symbol,name,exchange,etf,financial_status)"); s.execute("create table listing_events(date,symbol,event,exchange)")
s.executemany("insert into listing_daily values('20261223',?,'X Common Stock','N','N','')",[(x,) for x in syms]); s.commit(); s.close()
D=pd.to_datetime(["2026-12-17","2026-12-18","2026-12-21","2026-12-22","2026-12-23"])
def dl(chunk,**k):
    f={}
    for x in chunk:
        p=[10.]*5
        if x in("SNDK","HUBB"): p[3]=p[4]=float("nan")
        if x=="NEVR": p=[float("nan")]*5
        f[x]=pd.DataFrame({"Open":p,"High":p,"Low":p,"Close":p,"Adj Close":p,"Volume":[0 if v!=v else 100 for v in p],"Dividends":0.,"Stock Splits":0.},index=D)
        if x=="NEVR": f[x]=f[x]*float("nan")
    return pd.concat(f,axis=1)
yf=types.ModuleType("yfinance"); yf.download=dl; yf.__version__="stub"; sys.modules["yfinance"]=yf
import us_ohlcv_collector as o; o.SLEEP_BETWEEN=0
c=sqlite3.connect(o.OHLCV_DB); [c.execute(d) for d in o.DDL]
c.executemany("insert into daily_ohlcv values(?,?,1,1,1,10,10,1)",[(x,d) for x in syms[:-1] for d in("20261218","20261221")]); c.commit(); c.close()
sys.argv=["x"]; o.main(); print("GITHUB_ENV:",repr(open(T+"/env").read()))
c=sqlite3.connect(o.OHLCV_DB); print("실제 12-23 봉:",c.execute("select count(*) from daily_ohlcv where date='20261223'").fetchone()[0],"/ 유니버스",len(syms),"· SNDK 최신",c.execute("select max(date) from daily_ohlcv where symbol='SNDK'").fetchone()[0])
