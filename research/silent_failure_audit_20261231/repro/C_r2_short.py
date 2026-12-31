from common import *
import us_short_collector as S, us_shortvol_collector as V
today=dt.date.today()
H='"accountingYearMonthNumber"|"symbolCode"|"issueName"|"marketClassCode"|"currentShortPositionQuantity"|"averageDailyVolumeQuantity"|"daysToCoverQuantity"|"settlementDate"'
def body(iso,n,comma=False): 
    f=(lambda v:f"{v:,}") if comma else str
    return ("\n".join([H]+[f'"2026"|"T{i:05d}"|"Company Name Long"|"NYSE"|"{f(1234567+i)}"|"{f(250000)}"|"{f(4.94)}"|"{iso}"' for i in range(n)])).encode()
cand=[d for d in S.candidate_dates(today-dt.timedelta(days=35),today)]
A,B=cand[0],cand[-1]; a,b=A.strftime("%Y%m%d"),B.strftime("%Y%m%d")
FILES={a:body(A.isoformat(),22600), b:body(B.isoformat(),300)}      # 뒤 파일은 평소의 1.3%
fake_requests(lambda u: Resp(200,FILES[u[-12:-4]]) if u[-12:-4] in FILES else Resp(403,b"AccessDenied"))
print("[1] 격주 공매도: 두 번째 결제분이 평소의 1.3%(300행)만 옴"); run(S)
print("    완료 표기",q("us_ohlcv.db","SELECT * FROM short_files_done"))
print("[2] 다음 실행에 온전한 22,600행이 게시돼도"); FILES[b]=body(B.isoformat(),22600); run(S,tail=1); print("    ",q("us_ohlcv.db","SELECT settlement_date,COUNT(*) FROM short_interest GROUP BY 1"))
C=cand[1].strftime("%Y%m%d"); FILES[C]=body(cand[1].isoformat(),22600,comma=True)
print("[3] 수량에 천 단위 쉼표가 붙는 형식 변경"); run(S); print("     결제일별 행 · 수량 NULL",q("us_ohlcv.db","SELECT settlement_date,COUNT(*),SUM(short_qty IS NULL) FROM short_interest GROUP BY 1"))
wd=[d for d in V.trading_days(today-dt.timedelta(days=9),today)]; d1=wd[-1].strftime("%Y%m%d")
def vb(n,foot): return ("Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\n"+"\n".join(f"{d1}|T{i:05d}|1000.5|0|2000.5|Q" for i in range(n))+(f"\n{foot}" if foot else "")).encode()
F2={d1:vb(700,12215)}   # 끝줄 레코드수 12,215 인데 본문은 700행
fake_requests(lambda u: Resp(200,F2[u[-12:-4]]) if u[-12:-4] in F2 else Resp(403,b""))
print("[4] 일별 공매도: 본문 700행 · 끝줄 레코드수 12,215"); run(V,tail=2); print("    완료 표기",q("us_shortvol.db","SELECT date,rows FROM shortvol_files_done"))
F2[d1]=vb(12215,12215); print("[5] 다음 실행에 온전한 파일이 와도"); run(V,tail=2); print("    행수",q("us_shortvol.db","SELECT date,COUNT(*) FROM short_volume_daily GROUP BY 1"))
