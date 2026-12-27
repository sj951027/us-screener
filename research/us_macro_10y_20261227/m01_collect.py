# -*- coding: utf-8 -*-
"""m01_collect.py — 매크로 시계열을 별도 로컬 DB(research/us_macro_10y.db)에 받는다. 운영 DB·수집기와 무관.

출처 셋을 섞지 않고 (source, symbol) 로 따로 저장한다.
  YAHOO  yfinance, auto_adjust=False. close = 분할 반영·배당 미반영, adj_close = 분할·배당 반영. 지수·금리는 둘이 같다.
  CBOE   cdn.cboe.com 의 지수 이력 CSV (VIX · VIX3M · VIX9D)
  FRED   fredgraph.csv (금리·VIX·신용 스프레드·달러·유가). 발표가 다음 영업일이라 분석에서 다음 거래일부터 쓴다.
이미 DB 가 있으면 멈춘다(--rebuild 로만 다시 만든다). 새로 받으면 야후 조정종가가 배당만큼 통째로 달라지므로 수집 시각과 해시를 남긴다.
    python research/us_macro_10y_20261227/m01_collect.py [--rebuild]
"""
import csv, datetime as dt, io, os, sqlite3, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from us_calendar import last_complete_date  # noqa: E402  (읽기만)

DB = HERE.parent / "us_macro_10y.db"
START = "1990-01-01"
SECT = "XLK XLF XLE XLV XLI XLP XLY XLU XLB XLRE XLC".split()
YAHOO = {**{s: "지수 ETF" for s in "SPY QQQ IWM DIA EFA EEM".split()}, **{s: "섹터 ETF" for s in SECT},
         "^VIX": "변동성", "^VIX3M": "변동성", "^VIX9D": "변동성", "^TNX": "금리", "^IRX": "금리", "^FVX": "금리",
         **{s: "채권 ETF" for s in "TLT IEF SHY".split()}, "HYG": "신용 ETF", "LQD": "신용 ETF",
         "UUP": "달러", "DX-Y.NYB": "달러", "GLD": "원자재", "USO": "원자재", "^GSPC": "참고 지수"}
CBOE = ["VIX", "VIX3M", "VIX9D"]
FRED = {"VIXCLS": "변동성", "VXVCLS": "변동성", "DGS10": "금리", "DGS5": "금리", "DGS3MO": "금리", "DTB3": "금리",
        "T10Y3M": "금리", "BAA10Y": "신용", "BAMLH0A0HYM2": "신용", "BAMLC0A0CM": "신용", "DTWEXBGS": "달러",
        "DCOILWTICO": "원자재", "SP500": "참고 지수"}
DDL = """
CREATE TABLE price_daily(source TEXT, symbol TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, adj_close REAL, volume REAL,
  PRIMARY KEY(source, symbol, date)) WITHOUT ROWID;
CREATE TABLE action(symbol TEXT, date TEXT, kind TEXT, value REAL, PRIMARY KEY(symbol, date, kind)) WITHOUT ROWID;
CREATE TABLE series_meta(source TEXT, symbol TEXT, grp TEXT, url TEXT, close_def TEXT, adj_def TEXT, raw_rows INT, raw_dups INT, raw_null_close INT,
  dropped_after_cutoff INT, first TEXT, last TEXT, rows INT, fetched_utc TEXT, PRIMARY KEY(source, symbol));
CREATE TABLE db_info(k TEXT PRIMARY KEY, v TEXT);"""


def curl(url, tries=3):
    for k in range(tries):
        r = subprocess.run(["curl", "-s", "-L", "-f", "-m", "25", "--http1.1", url], capture_output=True)
        if r.returncode == 0 and r.stdout:
            return r.stdout.decode("utf-8-sig")
        time.sleep(2 + 3 * k)
    raise RuntimeError(f"curl {r.returncode} {url}")


def num(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def get_yahoo(s):
    import yfinance as yf
    for k in range(3):
        h = yf.Ticker(s).history(start=START, interval="1d", auto_adjust=False, actions=True, repair=False)
        if len(h):
            break
        time.sleep(3 + 3 * k)
    rows = [(d.strftime("%Y%m%d"), num(r["Open"]), num(r["High"]), num(r["Low"]), num(r["Close"]), num(r["Adj Close"]), num(r["Volume"]))
            for d, r in h.iterrows()]
    act = [(s, d.strftime("%Y%m%d"), k, float(r[c])) for c, k in (("Dividends", "div"), ("Stock Splits", "split"), ("Capital Gains", "capgain"))
           if c in h for d, r in h[h[c] != 0].iterrows()]
    return rows, act, f"yfinance Ticker({s}).history"


def get_cboe(s):
    url = f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{s}_History.csv"
    rows = []
    for r in csv.DictReader(io.StringIO(curl(url))):
        m, d, y = r["DATE"].split("/")
        c = num(r["CLOSE"])
        rows.append((f"{y}{m}{d}", num(r["OPEN"]), num(r["HIGH"]), num(r["LOW"]), c, c, None))
    return rows, [], url


def get_fred(s):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={s}&cosd={START}"
    rd = csv.reader(io.StringIO(curl(url)))
    next(rd)
    return [(d.replace("-", ""), None, None, None, num(v), num(v), None) for d, v in rd], [], url


def main():
    if DB.exists() and "--rebuild" not in sys.argv:
        sys.exit(f"이미 있음: {DB} — 다시 만들려면 --rebuild")
    jobs = [("YAHOO", s, g, get_yahoo) for s, g in YAHOO.items()] + [("CBOE", s, "변동성", get_cboe) for s in CBOE] + \
           [("FRED", s, g, get_fred) for s, g in FRED.items()]
    cutoff = last_complete_date()

    def run(j):
        try:
            return j, j[3](j[1]), dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception as e:  # noqa: BLE001
            return j, e, None
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(run, jobs))
    tmp = DB.with_suffix(".building.db")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript(DDL)
    bad = []
    for (src, s, g, _), out, ts in res:
        if isinstance(out, Exception) or not out[0]:
            bad.append((src, s, repr(out)[:150]))
            continue
        rows, act, url = out
        dates = [r[0] for r in rows]
        ok = {r[0]: r for r in rows if r[4] is not None and r[0] <= cutoff}
        nulls = sum(r[4] is None for r in rows)
        con.executemany("INSERT INTO price_daily VALUES(?,?,?,?,?,?,?,?,?)", [(src, s, *r) for r in ok.values()])
        con.executemany("INSERT INTO action VALUES(?,?,?,?)", act)
        cd = {"YAHOO": "분할 반영·배당 미반영", "CBOE": "원 지수값", "FRED": "발표값"}[src]
        ad = "분할·배당 반영" if src == "YAHOO" and not s.startswith("^") and s != "DX-Y.NYB" else "해당 없음(close 와 같음)"
        con.execute("INSERT INTO series_meta VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (src, s, g, url, cd, ad, len(rows), len(dates) - len(set(dates)), nulls, sum(d > cutoff for d in dates),
                     min(ok), max(ok), len(ok), ts))
        print(f"{src:6s}{s:14s}{len(ok):6d}행 {min(ok)}~{max(ok)} 결측종가 {nulls} 중복 {len(dates) - len(set(dates))}")
    import yfinance
    con.executemany("INSERT INTO db_info VALUES(?,?)", [("built_utc", dt.datetime.now(dt.timezone.utc).isoformat()), ("cutoff", cutoff),
                                                        ("yfinance", yfinance.__version__), ("start", START)])
    con.commit(); con.close()
    if bad:
        print("실패:", *bad, sep="\n  "); sys.exit(1)
    os.replace(tmp, DB)
    print("저장", DB, DB.stat().st_size)


if __name__ == "__main__":
    main()
