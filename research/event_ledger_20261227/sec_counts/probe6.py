import requests,time,collections
UA={"User-Agent":"research-probe/1.0 (generic)","Accept-Encoding":"gzip, deflate"}
s=requests.Session(); s.headers.update(UA); B="https://efts.sec.gov/LATEST/search-index"
def g(u,**p):
    r=s.get(u,params=p or None,timeout=40); time.sleep(.6); return r
j=g(B,q="",forms="NT 10-Q",dateRange="custom",startdt="2026-11-16",enddt="2026-11-16").json()['hits']; print("NT 10-Q 11-16",j['total'],{h['_source']['form'] for h in j['hits']})
ck=j['hits'][0]['_source']['ciks'][0]; r=g(f"https://data.sec.gov/submissions/CIK{ck}.json").json()['filings']['recent']
print([(r['form'][i],r['filingDate'][i],r['acceptanceDateTime'][i],r['primaryDocument'][i]) for i in range(len(r['form'])) if r['form'][i].startswith('NT')][:3])
# 지분을 가진 상장사(버크셔)의 이력에 남의 회사 Form 4 가 실리는가
r=g("https://data.sec.gov/submissions/CIK0001067983.json").json(); rec=r['filings']['recent']; print(r['name'],collections.Counter(rec['form']).most_common(8))
i=[k for k,f in enumerate(rec['form']) if f=='4'][0]; print(rec['accessionNumber'][i],rec['filingDate'][i],rec['primaryDocument'][i])
for ph in ('"common stock"','"senior notes"','"at-the-market"'):
    t=g(B,q=ph,forms="424B5",dateRange="custom",startdt="2026-11-01",enddt="2026-11-30").json()['hits']['total']; print("424B5 11월",ph,t)
