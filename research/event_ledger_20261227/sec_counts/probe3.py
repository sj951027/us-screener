import requests,time,json,datetime as dt
UA={"User-Agent":"research-probe/1.0 (generic)","Accept-Encoding":"gzip, deflate"}
s=requests.Session(); s.headers.update(UA); B="https://efts.sec.gov/LATEST/search-index"; out={}
def tot(f,a,b):
    for k in range(3):
        r=s.get(B,params=dict(q="",forms=f,dateRange="custom",startdt=a,enddt=b),timeout=40); time.sleep(0.5)
        if r.status_code==200 and 'hits' in r.json(): return r.json()['hits']['total']
        time.sleep(3)
# 주 단위로 쪼개 1년치 Form 4 (1만 상한 회피)
d=dt.date(2025,12,1); end=dt.date(2026,11,30)
while d<=end:
    e=min(d+dt.timedelta(days=6),end); t=tot("4",str(d),str(e)); out[str(d)]=t; d=e+dt.timedelta(days=1)
print(sum(v['value'] for v in out.values()),[ (k,v['value']) for k,v in sorted(out.items(),key=lambda x:-x[1]['value'])[:6]],{v['relation'] for v in out.values()})
json.dump(out,open("sec/form4_weekly.json","w"),indent=1)
