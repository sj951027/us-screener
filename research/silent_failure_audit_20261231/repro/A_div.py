import sys, sqlite3, types, io, contextlib
sys.path.insert(0, __import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
import pandas as pd, us_ohlcv_collector as o, us_calendar
us_calendar.last_complete_date=lambda:"20991231"; o.time.sleep=lambda *_:None
c=sqlite3.connect(":memory:"); [c.execute(d) for d in o.DDL]
d=["2026-12-24","2026-12-28","2026-12-29"]; ix=pd.to_datetime(d)
def fr(adj,div): return pd.DataFrame(dict(Open=100.,High=100.,Low=100.,Close=[100.,100.,95.],Volume=1000,Dividends=div,**{"Stock Splits":[0.,0,0],"Adj Close":adj}),index=ix)
raw=fr([100.,100.,95.],[0.,0,5.])   # 배당락 당일: 배당은 찍혔는데 앞 이력은 아직 조정 전
o.store(c,raw,"DIV"); ev=o.detect_events(raw); print("이벤트",ev); o.register_event(c,"DIV",*ev,"t")
o.fetch_chunk=lambda s,**k: pd.concat({x:raw for x in s},axis=1)
o.process_queue(c)
print("event_checked",c.execute("select * from event_checked").fetchall(),"큐",c.execute("select count(*) from adjust_queue").fetchone())
print("저장된 adj_close",c.execute("select date,close,adj_close from daily_ohlcv").fetchall(),"(제대로면 배당락 전 행은 95.0)")
print("다음 날 같은 배당 재등록:",o.register_event(c,"DIV",*ev,"t"))
# Adj Close 열/값이 사라진 응답
c2=sqlite3.connect(":memory:"); [c2.execute(x) for x in o.DDL]
print("Adj Close 열 없는 응답 저장:",o.store(c2,fr([97.]*3,[0.]*3).drop(columns="Adj Close"),"X"),c2.execute("select date,close,adj_close from daily_ohlcv").fetchall())
