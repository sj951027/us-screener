# 업종이 나중에 채워지면 --repair 가 us_mus_v1_ind 를 다시 만드는가 (합성 DB, 저장소에는 아무것도 안 씀)
from common import *
import numpy as np, us_page_data as P
P.HERE=TMP; P.OUT=TMP/"docs/data/us_latest.csv"; P.HISTORY_OUT=TMP/"docs/data/h.json"; (TMP/"docs/data").mkdir(parents=True)
d=dt.date(2025,12,1); days=[]
while len(days)<263:
    if d.weekday()<5: days.append(d.strftime("%Y%m%d"))
    d+=dt.timedelta(1)
print("세션",days[-2],days[-1]); g=np.random.default_rng(1); S=[f"S{i:03d}" for i in range(120)]
c=sqlite3.connect(TMP/"us_ohlcv.db"); c.execute("CREATE TABLE daily_ohlcv(symbol TEXT,date TEXT,open REAL,high REAL,low REAL,close REAL,adj_close REAL,volume INTEGER,PRIMARY KEY(symbol,date))")
for k,s in enumerate(S):
    px=50*np.exp(np.cumsum(g.normal(.004 if k<20 else 0,.02,len(days)))); c.executemany("INSERT INTO daily_ohlcv VALUES(?,?,?,?,?,?,?,?)",[(s,x,p,p,p,float(p),float(p),1000000) for x,p in zip(days,px)])
c.execute("CREATE TABLE sector_cache(symbol TEXT PRIMARY KEY, sector TEXT, industry TEXT, updated TEXT)")
c.executemany("INSERT INTO sector_cache VALUES(?,?,?,'x')",[(s,"A","I%d"%(k//20)) for k,s in enumerate(S) if s!="S005"]); c.commit(); c.close()
D=days[-2]
def show(): print("   us_mus_v1_ind",q("us_ohlcv.db","SELECT COUNT(*),SUM(symbol='S005') FROM score_daily WHERE model='us_mus_v1_ind' AND date=?",D),"v0",q("us_ohlcv.db","SELECT COUNT(*),SUM(industry IS NULL) FROM score_daily WHERE model='us_mus_v0' AND date=?",D))
b=io.StringIO()
with contextlib.redirect_stdout(b): P.main(asof=D,catchup=True)
print("업종 없는 채 적재"); show()
c=sqlite3.connect(TMP/"us_ohlcv.db"); c.execute("INSERT INTO sector_cache VALUES('S005','A','I0','y')"); c.commit(); c.close()
with contextlib.redirect_stdout(b): P.main(asof=D,repair=True)
print("업종 채운 뒤 --repair"); show(); print([l for l in b.getvalue().splitlines() if "REPAIR" in l or "v1_ind" in l])
