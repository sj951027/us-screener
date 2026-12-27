import requests,time,json
UA={"User-Agent":"research-probe/1.0 (generic)","Accept-Encoding":"gzip, deflate"}
s=requests.Session(); s.headers.update(UA); B="https://efts.sec.gov/LATEST/search-index"; out={}
def tot(f,a,b):
    for k in range(3):
        r=s.get(B,params=dict(q="",forms=f,dateRange="custom",startdt=a,enddt=b),timeout=40); time.sleep(1.0)
        if r.status_code==200 and 'hits' in r.json(): return r.json()['hits']['total']['value']
        print('retry',f,a,r.status_code); time.sleep(3)
Y=("2025-12-01","2026-11-30")
for f in ["4","3","5","8-K","6-K","424B5","S-3","S-3ASR","S-1","424B4","NT 10-K","NT 10-Q","NT 20-F","144","SCHEDULE 13D","25-NSE","10-Q","10-K"]:
    out[f]=tot(f,*Y); print(f,out[f],flush=True)
for d in ["2026-01-05","2026-02-17","2026-02-18","2026-03-03","2026-03-04","2026-05-20","2026-06-16","2026-09-02","2026-11-17","2026-12-02","2026-12-16","2026-12-18","2026-12-21"]:
    out["4@"+d]=tot("4",d,d); print("4",d,out["4@"+d],flush=True)
for d in ["2026-12-14","2026-12-21","2026-12-07","2026-11-30","2026-12-18"]:
    out["8-K@"+d]=tot("8-K",d,d); print("8-K",d,out["8-K@"+d],flush=True)
json.dump(out,open("sec/totals.json","w"),indent=1)
