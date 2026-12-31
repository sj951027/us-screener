"""지수 7종 중 일부가 계속 실패할 때: 종료코드·로그·알림 경로."""
import sys, os, types, tempfile, sqlite3, datetime as dt
sys.path.insert(0, __import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
import pandas as pd
T=tempfile.mkdtemp(); os.environ["US_DATA_DIR"]=T; os.environ["GITHUB_ENV"]=T+"/env"; open(T+"/env","w").close()
os.environ["US_SESSION_DATE"]="20261229"; os.environ["US_SETTLED_DATE"]="20261230"
days=pd.bdate_range("2026-12-01","2026-12-29"); days=days[days!=pd.Timestamp("2026-12-25")]
BAD=set(sys.argv[1].split(","))
def download(code,**k):
    if code in BAD: return pd.DataFrame()
    return pd.DataFrame({"Close":range(1,len(days)+1)},index=days)
sys.modules["yfinance"]=types.SimpleNamespace(download=download)
import us_market_series as m, us_calendar
m.RETRY_WAIT_SEC=0; m.time.sleep=lambda *_:None
us_calendar.last_complete_date=lambda:"20261229"
con=sqlite3.connect(m.DB); con.execute(m.DDL)
con.executemany("insert into market_daily values(?,?,1)",[(n,"20261201") for n in m.SERIES]); con.commit(); con.close()
m.main()
c=sqlite3.connect(m.DB); print("DB 최신일",dict(c.execute("select series,max(date) from market_daily group by 1"))); c.close()
print("GITHUB_ENV 내용:",repr(open(T+"/env").read()))
import us_notify_test as n
print("STALE_RULES 에 us_market.db:",any(r[1]=="us_market.db" for r in n.STALE_RULES))
td=[d.strftime("%Y%m%d") for d in days]
print("stale_tables 경고:",[w for w in n.stale_tables(td)[1]])
idx=us_calendar.index_dates_for(T+"/us_ohlcv.db")
counts={d:6500 for d in td}; full=dict(counts); counts["20261228"]=0; counts={k:v for k,v in counts.items() if v}
print("12-28 시세 0행일 때 missing_sessions:",us_calendar.missing_sessions(counts,idx))
counts=dict(full); counts["20261229"]=400
import sqlite3 as s
print("12-29 부분수집 400행일 때 최신 거래일:",us_calendar.trading_dates(None,counts,idx)[0][-1])
