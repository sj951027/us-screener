import sqlite3,sys,os
d=sys.argv[1]
def ro(n): return sqlite3.connect('file:'+os.path.join(d,n).replace('\\','/')+'?mode=ro',uri=True)
a=ro('us_analyst.db')
ses=[r[0] for r in a.execute("select date,count(distinct symbol) from eps_snapshot group by date order by date")]
print('eps sessions',len(ses),'21st',ses[20],'41st',ses[40])
o=ro('us_ohlcv.db')
td=[r[0] for r in o.execute("select date from daily_ohlcv where date>='20260928' group by date having count(*)>=300 order by date")]
print('trading days from 0928',len(td),'idx20',td[20],'idx40',td[40])
td2=[r[0] for r in o.execute("select date from daily_ohlcv where date>='20240801' group by date having count(*)>=300 order by date")]
print('n',len(td2)); anc=td2[::5]; print('anchors',len(anc),'<=20260813',sum(1 for x in anc if x<='20260813'),'f60 closed',sum(1 for i in range(0,len(td2),5) if i+1+60<len(td2)),'f120',sum(1 for i in range(0,len(td2),5) if i+1+120<len(td2)))
last60=[td2[i] for i in range(0,len(td2),5) if i+1+60<len(td2)][-1]; print('last f60 anchor',last60)
# split-adjusted volume evidence: ratio total_vol/volume>1 rows among symbols with split_events
try:
    print(o.execute("select status,count(*) from split_events group by status").fetchall())
    print([r[1] for r in o.execute("pragma table_info(split_events)")])
except Exception as e: print(e)
