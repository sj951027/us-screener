# -*- coding: utf-8 -*-
"""k01_collect.py — Kenneth French Data Library 공식 일별/월별 자료를 받아 research/ken_french_mom.db(git 제외 *.db)에 넣고 점검 표를 쓴다.
원본 zip 바이트를 raw_file 표에 그대로 보관한다(해시·서버 수정 시각 포함). DB 가 있으면 다시 받지 않고 점검만 한다(--rebuild 로만 새로 받음).
  daily(file, block, col, date, ret)  ret = % 단위 원값. −99.99 · −999 는 넣지 않고 결손으로 센다."""
import datetime as dt, hashlib, io, os, re, sqlite3, subprocess, sys, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
sys.stdout.reconfigure(encoding="utf-8"); HERE = Path(__file__).resolve().parent; DB = HERE.parent / "ken_french_mom.db"; OUT = HERE / "out"; MACRO = HERE.parent / "us_macro_10y.db"
BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FILES = ["10_Portfolios_Prior_12_2_Daily", "F-F_Momentum_Factor_daily", "F-F_Research_Data_Factors_daily", "6_Portfolios_ME_Prior_12_2_Daily", "10_Portfolios_Prior_12_2"]


def fetch(f):
    u = BASE + f + "_CSV.zip"
    for _ in range(3):
        r = subprocess.run(["curl", "-s", "-f", "-m", "40", "-D", "-", u], capture_output=True)
        if r.returncode == 0:
            h, b = r.stdout.split(b"\r\n\r\n", 1); m = re.search(rb"(?i)last-modified: ([^\r\n]+)", h); zipfile.ZipFile(io.BytesIO(b)).testzip()
            return f, u, b, m.group(1).decode() if m else None, dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raise RuntimeError(f"받기 실패 {u}")


def parse(b):
    """(구획 이름, 열 이름, 날짜, 값 문자열) — 구획은 머리글 줄(',' 로 시작)마다 새로 열린다."""
    t = zipfile.ZipFile(io.BytesIO(b)); t = t.read(t.namelist()[0]).decode("latin1").splitlines(); block, cols = "main", None
    for k, x in enumerate(t):
        if x.startswith(","):
            cols = [c.strip() for c in x.split(",")[1:]]; prev = t[k - 1].strip(); block = prev or "main"
        elif cols and re.match(r"^\s*\d{6,8}\s*,", x):
            p = [q.strip() for q in x.split(",")]
            for c, v in zip(cols, p[1:]):
                yield block, c, p[0], v


def build():
    with ThreadPoolExecutor(5) as ex:
        got = list(ex.map(fetch, FILES))
    tmp = DB.with_suffix(".building.db"); tmp.unlink(missing_ok=True); con = sqlite3.connect(tmp)
    con.executescript("CREATE TABLE raw_file(file TEXT PRIMARY KEY, url TEXT, sha256 TEXT, bytes INT, last_modified TEXT, fetched_utc TEXT, vintage TEXT, zip BLOB);"
                      "CREATE TABLE daily(file TEXT, block TEXT, col TEXT, date TEXT, ret REAL, PRIMARY KEY(file,block,col,date)) WITHOUT ROWID;"
                      "CREATE TABLE missing(file TEXT, block TEXT, col TEXT, date TEXT, raw TEXT);")
    for f, u, b, lm, ts in got:
        z = zipfile.ZipFile(io.BytesIO(b)); vin = re.search(r"using the (\d{6}) CRSP", z.read(z.namelist()[0]).decode("latin1")).group(1)
        con.execute("INSERT INTO raw_file VALUES(?,?,?,?,?,?,?,?)", (f, u, hashlib.sha256(b).hexdigest(), len(b), lm, ts, vin, b)); ok, bad = [], []
        for bl, c, d, v in parse(b):
            (bad if float(v) <= -99 else ok).append((f, bl, c, d, v if float(v) <= -99 else float(v)))
        con.executemany("INSERT INTO daily VALUES(?,?,?,?,?)", ok); con.executemany("INSERT INTO missing VALUES(?,?,?,?,?)", bad)
    con.commit(); con.close(); os.replace(tmp, DB)


def check():
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    R = pd.read_sql("SELECT file,url,sha256,bytes,last_modified,fetched_utc,vintage FROM raw_file", con); R.to_csv(OUT / "01_sources.csv", index=False)
    g = pd.read_sql("SELECT file,block,COUNT(DISTINCT col) cols,COUNT(DISTINCT date) dates,MIN(date) first,MAX(date) last,COUNT(*) n FROM daily GROUP BY file,block", con); m = pd.read_sql("SELECT file,block,COUNT(*) missing FROM missing GROUP BY file,block", con)
    g = g.merge(m, how="left").fillna({"missing": 0}); g["holes"] = g.cols * g.dates - g.n; g.to_csv(OUT / "02_blocks.csv", index=False); print(R[["file", "sha256", "last_modified", "vintage"]].to_string()); print(g.to_string())
    D = lambda f, b, c: pd.read_sql("SELECT date,ret/100 r FROM daily WHERE file=? AND block LIKE ? AND col=?", con, params=(f, b, c)).set_index("date").r
    P = "10_Portfolios_Prior_12_2_Daily"; hi, lo = D(P, "%Value%", "Hi PRIOR"), D(P, "%Value%", "Lo PRIOR"); F = "F-F_Research_Data_Factors_daily"; mk = D(F, "main", "Mkt-RF") + D(F, "main", "RF"); mom = D("F-F_Momentum_Factor_daily", "main", "Mom"); rows = []
    a = lambda n, v: rows.append((n, v)); S = set(mk.index); a("요인 파일에만 있는 날(모멘텀 시작 뒤)", sorted(k for k in S - set(hi.index) if k >= hi.index[0])[:10]); a("모멘텀 파일에만 있는 날", sorted(set(hi.index) - S)[:10])
    dow = pd.to_datetime(pd.Index(hi.index)).dayofweek; a("토요일 세션 수(마지막 날)", (int((dow == 5).sum()), hi.index[dow == 5].max())); a("일요일 세션", int((dow == 6).sum())); y = pd.Series(1, hi.index).groupby(hi.index.str[:4]).sum(); a("연간 세션 수 최소/최대(1927~2025)", (int(y["1927":"2025"].min()), int(y["1927":"2025"].max())))
    dd = pd.to_datetime(pd.Series(hi.index)); gp = dd.diff().dt.days; a("7일 넘게 빈 곳", [(hi.index[i - 1], hi.index[i]) for i in np.flatnonzero(gp > 7)])
    c = sqlite3.connect(f"file:{MACRO.as_posix()}?mode=ro", uri=True); q = pd.read_sql("SELECT symbol,date,adj_close FROM price_daily WHERE source='YAHOO' AND symbol IN('SPY','^GSPC')", c).pivot(index="date", columns="symbol", values="adj_close")
    j = [k for k in mk.index if k >= "19900102"]; a("1990~ 세션이 매크로 DB(^GSPC)와 다른 날", sorted(set(j) ^ set(k for k in q.index if k <= mk.index[-1]))[:10]); r = pd.concat([mk, q["SPY"].pct_change()], axis=1).dropna(); a("시장수익 vs SPY 일수익 상관(1993~)", round(r.corr().iloc[0, 1], 4)); a("  연평균 차 %p", round((r.iloc[:, 0] - r.iloc[:, 1]).mean() * 25200, 2))
    ym = lambda s: (1 + s).groupby(s.index.str[:6]).prod() - 1; M = "10_Portfolios_Prior_12_2"
    for cname, s in (("Hi PRIOR", hi), ("Lo PRIOR", lo)):
        b = D(M, "%Value%Monthly", cname); r = pd.concat([ym(s), b], axis=1).dropna(); a(f"{cname} 일별 구성 월수익 vs 월별 구성: 상관 / 월평균차 %p", (round(r.corr().iloc[0, 1], 4), round((r.iloc[:, 0] - r.iloc[:, 1]).mean() * 100, 3), len(r)))
    r = pd.concat([hi - lo, mom], axis=1).dropna(); a("Hi−Lo(10분위) vs 공식 Mom(2×3) 일별 상관", round(r.corr().iloc[0, 1], 4))
    s6 = "6_Portfolios_ME_Prior_12_2_Daily"; z = (D(s6, "%Value%", "SMALL HiPRIOR") + D(s6, "%Value%", "BIG HiPRIOR") - D(s6, "%Value%", "SMALL LoPRIOR") - D(s6, "%Value%", "BIG LoPRIOR")) / 2; a("6개 포트폴리오로 다시 만든 Mom 과 공식 Mom 의 최대 차 %p", round((z - mom).abs().max() * 100, 4))
    pd.DataFrame(rows, columns=["check", "result"]).to_csv(OUT / "03_checks.csv", index=False, encoding="utf-8-sig"); print(*rows, sep="\n")


if __name__ == "__main__":
    if not DB.exists() or "--rebuild" in sys.argv:
        build()
    check(); print("DB sha256", hashlib.sha256(DB.read_bytes()).hexdigest())
