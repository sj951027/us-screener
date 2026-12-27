import requests,time,json,datetime as dt,sqlite3,collections
UA={"User-Agent":"research-probe/1.0 (generic)","Accept-Encoding":"gzip, deflate"}
s=requests.Session(); s.headers.update(UA); B="https://efts.sec.gov/LATEST/search-index"
c=sqlite3.connect("file:../rel/us-screener-data/us_fundamentals.db?mode=ro",uri=True); o=sqlite3.connect("file:../rel/us-screener-data/us_ohlcv.db?mode=ro",uri=True)
ct={}; 
for k,t in c.execute("select cik,ticker from cik_ticker"): ct.setdefault(k,set()).add(t)
uni={x[0] for x in o.execute("select symbol from score_daily where model='us_mus_v0' and date='20261224'")}
ucik={k for k,v in ct.items() if v&uni}; print(len(ct),len(uni),len(ucik))
out={}
for d in ("2026-12-22","2026-11-17","2026-06-16"):
    H=[];n=0
    while True:
        r=s.get(B,params={"q":"","forms":"4","dateRange":"custom","startdt":d,"enddt":d,"from":n},timeout=40); time.sleep(.4)
        if r.status_code!=200: print(r.status_code); time.sleep(2); continue
        j=r.json()['hits']; H+=j['hits']; n+=100
        if n>=j['total']['value'] or not j['hits']: break
    S=[h['_source'] for h in H]; ids={x['adsh'] for x in S}
    a=sum(any(int(k) in ct for k in x['ciks']) for x in S); u=sum(any(int(k) in ucik for k in x['ciks']) for x in S)
    print(d,"건",len(S),"고유",len(ids),collections.Counter(x['form'] for x in S),"cik_ticker",a,round(a/len(S),3),"유니버스",u,round(u/len(S),3),"xsl",collections.Counter(x['xsl'] for x in S),"ciks수",collections.Counter(len(x['ciks']) for x in S).most_common(6))
    out[d]=dict(n=len(S),ct=a,uni=u)
json.dump(out,open("sec/form4_share.json","w"))
