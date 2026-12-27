import sqlite3,sys,numpy as np,pandas as pd,pickle
base=sys.argv[1]
def con(db): return sqlite3.connect(f'file:{base}/{db}.db?mode=ro',uri=True)
c=con('us_ohlcv')
df=pd.read_sql("select symbol,date,close,volume from daily_ohlcv where date>='20230713'",c)
cnt=df.groupby('date').size(); D=sorted(cnt[cnt>=0.1*cnt.max()].index)
df=df[df.date.isin(D)]
df.loc[~(df.close>0),'close']=np.nan
C=df.pivot(index='date',columns='symbol',values='close').reindex(D)
V=df.pivot(index='date',columns='symbol',values='volume').reindex(D)
sec=pd.read_sql("select symbol,sector,industry from sector_cache",c)
old=pd.read_sql("select distinct symbol from daily_ohlcv where date<'20230713'",c)
c2=con('us_seed'); first=pd.read_sql("select symbol,min(date) f from listing_daily group by symbol",c2)
names=pd.read_sql("select symbol,max(name) name from listing_daily group by symbol",c2)
c3=con('us_fundamentals')
ins=pd.read_sql("select accn,issuer_cik,upper(symbol) symbol,owner_cik,is_officer,is_director,trans_date,code,shares,price,filed from insider_tx where code='P'",c3)
ee=pd.read_sql("select cik,accn,accepted,items from earnings_events where form='8-K' and is_earnings=1",c3)
ct=pd.read_sql("select cik,upper(ticker) ticker from cik_ticker",c3)
pickle.dump(dict(D=D,C=C,V=V,sec=sec,old=old,first=first,names=names,ins=ins,ee=ee,ct=ct),open(sys.argv[2],'wb'))
print(len(D),D[0],D[-1],C.shape,len(ins),len(ee))
