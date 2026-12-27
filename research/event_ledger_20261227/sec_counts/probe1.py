import requests,time,json,collections
UA={"User-Agent":"research-probe/1.0 (generic)","Accept-Encoding":"gzip, deflate"}
s=requests.Session(); s.headers.update(UA)
def get(u,p=None):
    t=time.time(); r=s.get(u,params=p,timeout=40); d=time.time()-t; time.sleep(1.1)
    print(r.status_code,len(r.content),r.headers.get('Content-Length'),f'{d:.2f}s',r.headers.get('Last-Modified'),r.url[:150]); return r
for c in (320193,1318605,1041061):
    r=get(f"https://data.sec.gov/submissions/CIK{c:010d}.json")
    if r.status_code!=200: continue
    j=r.json(); rec=j['filings']['recent']; print(j['name'],len(rec['form']),collections.Counter(rec['form']).most_common(14)); print(list(rec))
    i=[k for k,f in enumerate(rec['form']) if f in('4','4/A')][:3]
    for k in i: print({q:rec[q][k] for q in rec})
    json.dump(j,open(f'sec/sub{c}.json','w'))
B="https://efts.sec.gov/LATEST/search-index"
for f,d in (("4","2026-12-23"),("4","2026-12-24"),("8-K","2026-12-24"),("8-K","2026-12-23"),("4","2026-12-22")):
    r=get(B,dict(q="",forms=f,dateRange="custom",startdt=d,enddt=d))
    if r.status_code==200:
        j=r.json(); print(f,d,j['hits']['total'],len(j['hits']['hits'])); 
        if j['hits']['hits']: print(json.dumps(j['hits']['hits'][0])[:900])
        json.dump(j,open(f"sec/efts_{f.replace('/','')}_{d}.json",'w'))
