from common import *
os.environ["US_SEED_DB"]=str(TMP/"us_seed.db")
import us_seed_collector as S, us_rotate_collector as R
wiki="<table><tr><th>Symbol</th></tr>"+"".join(f"<tr><td>W{i:03d}</td></tr>" for i in range(100))+"</table>"
def files(col):
    nq=[f"Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|{col}|NextShares"]+[f"Q{i:04d}|Co {i} - Common Stock|Q|N|N|100|N|N" for i in range(4000)]+[f"E{i:04d}|Fund {i} ETF|G|N|N|100|Y|N" for i in range(1300)]
    ot=[f"ACT Symbol|Security Name|Exchange|CQS Symbol|{col}|Round Lot Size|Test Issue|NASDAQ Symbol"]+[f"N{i:04d}|Co {i} Common Stock|N|x|N|100|N|x" for i in range(3000)]+[f"P{i:04d}|Fund {i} ETF|P|x|Y|100|N|x" for i in range(4500)]
    return ["\n".join(x+["File Creation Time: 1229202621:30|||||||"]).encode() for x in (nq,ot)]
F={}
fake_requests(lambda u: Resp(content=F["f"][0]) if u==S.NASDAQ_URL else Resp(content=F["f"][1]) if u==S.OTHER_URL else Resp(content=wiki.encode()))
for day,col in (("20261228","ETF"),("20261229","ETF Flag")):
    os.environ["US_SESSION_DATE"]=day; F["f"]=files(col); print(f"[{day}] ETF 칸 머리글 = {col!r}"); run(S,tail=4); print("    수집 대상(load_symbols) 종목 수",len(R.load_symbols()))
