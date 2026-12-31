from common import *
import json,zipfile, us_xbrl_collector as X
def zp(files):
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w") as z:
        for n,t in files.items(): z.writestr(n,t)
    return b.getvalue()
N=500; tick={str(i):{"cik_str":i,"ticker":f"T{i}","title":"x"} for i in range(1,N+1)}
def fc(key,filed): 
    it=lambda v:[{"end":"2026-11-30","val":v,"fy":2026,"fp":"Q3","form":"10-Q","filed":filed,"accn":"z"}]
    return json.dumps({"facts":{key:{"NetIncomeLoss":{"units":{"USD":it(5)}}},"dei":{"EntityCommonStockSharesOutstanding":{"units":{"shares":it(9)}}}}})
Z={}
fake_requests(lambda u: Resp(js=tick) if u.endswith("tickers.json") else Resp(content=Z["z"]))
for key,filed in (("us-gaap","2026-12-15"),("us-gaap-2027","2026-12-22")):
    Z["z"]=zp({f"CIK{i:010d}.json":fc(key,filed) for i in range(1,N+1)}); print("분류 이름",key); run(X,"--force",tail=2)
    print("     공시일·태그별 회사수",q("us_fundamentals.db","SELECT filed,tag,COUNT(*) FROM xbrl_facts GROUP BY 1,2"),"last_success",q("us_fundamentals.db","SELECT value FROM xbrl_meta WHERE key='last_success'"))
