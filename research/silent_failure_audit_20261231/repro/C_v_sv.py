# 정본이 필요하다: python repro/C_v_sv.py <us-screener-data 폴더>  (run_all.py 에는 안 들어 있다)
import sqlite3, sys
con = lambda n: sqlite3.connect(f"file:{sys.argv[1]}/{n}?mode=ro", uri=True)
import sys; sys.path.insert(0,__import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
from us_ohlcv_collector import name_excluded
from collections import Counter
o=con("us_ohlcv.db"); s=con("us_seed.db"); v=con("us_shortvol.db")
Y=lambda a:a.replace(".","-").replace("$","-P")
names={Y(a):n for a,n in s.execute("SELECT symbol,name FROM listing_daily WHERE date='20261229' AND etf!='Y'") if a.isascii() and not name_excluded(n)}
first_list={Y(a):b for a,b in s.execute("SELECT symbol,MIN(date) FROM listing_daily GROUP BY symbol")}
days=[d for (d,) in v.execute("SELECT date FROM shortvol_files_done ORDER BY 1")]
sc={x:i for x,i in o.execute("SELECT symbol,rank FROM score_daily WHERE model='us_mus_v0' AND date='20261229'")}
pd_={}; svd={}
for a,d in o.execute("SELECT symbol,date FROM daily_ohlcv WHERE date>='20230501'"): pd_.setdefault(a,set()).add(d)
for a,d in v.execute("SELECT symbol,date FROM short_volume_daily"): svd.setdefault(a,set()).add(d)
D=set(days); r=[]
for x in names:
    if x in pd_:
        need=pd_[x]&D; miss=need-svd.get(x,set())
        if len(need)>=60 and len(miss)>=0.5*len(need): r.append((x,len(need),len(miss),max(miss),min(svd.get(x,{'-'})),first_list.get(x),names[x][:34],sc.get(x)))
r.sort(key=lambda z:(z[6] or '',))
print("시세 있는 날의 절반 이상 공매도 거래량 없음",len(r),"점수 안",sum(z[7] is not None for z in r)); print("공매도 첫날 분포",Counter(z[4] for z in r).most_common(10))
for z in sorted(r,key=lambda z:(z[7] or 9999))[:18]: print("  ",z)
for x in ("ET","MPLX","PAA","BIP","WES","EPD"): print(x,len(pd_.get(x,())),len(svd.get(x,())),min(svd.get(x,{'-'})))
