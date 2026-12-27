import requests,time,json,datetime as dt
UA={"User-Agent":"research-probe/1.0 (generic)","Accept-Encoding":"gzip, deflate"}
s=requests.Session(); s.headers.update(UA); B="https://efts.sec.gov/LATEST/search-index"; out={}
d=dt.date(2025,12,1)
while d<=dt.date(2026,11,30):
    if d.weekday()<5:
        for k in range(4):
            r=s.get(B,params=dict(q="",forms="4",dateRange="custom",startdt=str(d),enddt=str(d)),timeout=40)
            if r.status_code==200 and 'hits' in r.json(): out[str(d)]=r.json()['hits']['total']['value']; break
            time.sleep(3)
        time.sleep(.12)
    d+=dt.timedelta(days=1)
json.dump(out,open("sec/form4_daily.json","w"),indent=0)
v=sorted(x for x in out.values() if x); print("영업일",len(v),"합",sum(v),"평균",sum(v)/len(v),"중앙",v[len(v)//2],"p90",v[int(.9*len(v))],"p95",v[int(.95*len(v))],"최대",v[-6:],"0건인 평일",[k for k,x in out.items() if not x], ">1800:",sum(x>1800 for x in v),">3000",sum(x>3000 for x in v))
