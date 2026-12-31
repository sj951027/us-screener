from common import *
import json,zipfile
import us_xbrl_collector as X, us_earnings_collector as E, us_insider_collector as I
def zp(files):
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w") as z:
        for n,t in files.items(): z.writestr(n,t)
    return b.getvalue()
def fj(n): 
    f=json.loads(json.dumps(X.FIXTURE)); return json.dumps(f)
N=2000; full={f"CIK{i:010d}.json":fj(i) for i in range(1,N+1)}
tick=lambda n:{str(i):{"cik_str":i,"ticker":f"T{i}","title":"x"} for i in range(1,n+1)}
print("[1] XBRL: 정상 1회(매핑 2,000사)"); st={"n":N}
fake_requests(lambda u: Resp(js=tick(st["n"])) if u.endswith("tickers.json") else Resp(content=zp(full)))
run(X,"--force",tail=2)
print("[2] company_tickers.json 이 200사로 줄어 옴(90% 소실)"); st["n"]=200; run(X,"--force",tail=5); print("    meta",q("us_fundamentals.db","SELECT * FROM xbrl_meta"))
def sub(items_key,acc="a"):
    return json.dumps({"filings":{"recent":{"form":["8-K"],"filingDate":["2026-12-28"],"acceptanceDateTime":["2026-12-28T21:30:00.000Z"],items_key:["2.02,9.01"],"accessionNumber":[acc],"reportDate":["2026-12-28"]}}})
print("[3] submissions: 'items' 칸 이름만 바뀜"); Z={"z":zp({f"CIK{i:010d}.json":sub("itemList",f"n{i}") for i in range(1,N+1)})}
fake_requests(lambda u: Resp(content=Z["z"])); run(E,"--force",tail=3)
print("[4] 다음 주 원래 형식으로 복구된 뒤 같은 공시를 다시 받음"); Z["z"]=zp({f"CIK{i:010d}.json":sub("items",f"n{i}") for i in range(1,N+1)}); run(E,"--force",tail=2)
print("     실적공표로 표시된 행",q("us_fundamentals.db","SELECT COUNT(*),SUM(is_earnings),MAX(filed) FROM earnings_events"))
print("[5] submissions: 2,000사 중 1사만 읽힘(나머지 깨짐)"); Z["z"]=zp({f"CIK{i:010d}.json":(sub("items",f"m{i}") if i==1 else "{깨짐") for i in range(1,N+1)}); run(E,"--force",tail=2); print("     meta",q("us_fundamentals.db","SELECT * FROM xbrl_meta WHERE key LIKE 'earn%'"))
print("[6] 내부자: 종목·단가·관계 칸 이름이 바뀐 분기 zip")
def ins(sym,pr,rel): return zp({"SUBMISSION.tsv":f"ACCESSION_NUMBER\tFILING_DATE\tISSUERCIK\t{sym}\n"+"\n".join(f"a{i}\t02-NOV-2026\t{i}\tAAPL" for i in range(3000)),
 "REPORTINGOWNER.tsv":f"ACCESSION_NUMBER\tRPTOWNERCIK\t{rel}\n"+"\n".join(f"a{i}\t9\tOfficer" for i in range(3000)),
 "NONDERIV_TRANS.tsv":f"ACCESSION_NUMBER\tTRANS_DATE\tTRANS_CODE\tTRANS_SHARES\t{pr}\n"+"\n".join(f"a{i}\t01-NOV-2026\tP\t10\t5.5" for i in range(3000))})
I.quarters_until_today=lambda:["2026q4"]
fake_requests(lambda u: Resp(content=ins("ISSUER_TICKER","TRANS_PRICE_USD".replace("TRANS_PRICE","UNIT_PRC"),"OWNER_ROLE"))); run(I,tail=6)
print("     행 · 종목 빈칸 · 단가 NULL · 임원",q("us_fundamentals.db","SELECT COUNT(*),SUM(symbol=''),SUM(price IS NULL),SUM(is_officer) FROM insider_tx"),"완료 표기",q("us_fundamentals.db","SELECT * FROM insider_files_done"))
