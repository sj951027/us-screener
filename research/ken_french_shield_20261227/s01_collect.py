# -*- coding: utf-8 -*-
"""s01_collect.py — Kenneth French Data Library 공식 자료(요인 · 단변량 · 2×3)를 받아 research/ken_french_shield.db(git 제외 *.db)에 넣는다.
기존 ken_french_mom.db · us_macro_10y.db 는 읽기만 한다. 원본 zip 바이트를 raw_file 에 그대로 보관. DB 가 있으면 다시 받지 않는다(--rebuild 로만 새로 받음).
  ret(file, block, col, date, v)  v = 파일의 원값(수익 구획은 %). −99.99 · −999 는 넣지 않고 missing 표에 센다. date 는 YYYYMM 또는 YYYYMMDD(연간 구획은 넣지 않음)."""
import datetime as dt, hashlib, io, os, re, sqlite3, subprocess, sys, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd
sys.stdout.reconfigure(encoding="utf-8"); HERE = Path(__file__).resolve().parent; DB = HERE.parent / "ken_french_shield.db"; OUT = HERE / "out"
BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FILES = """F-F_Research_Data_5_Factors_2x3 F-F_Research_Data_5_Factors_2x3_daily F-F_Research_Data_Factors F-F_Momentum_Factor
Portfolios_Formed_on_VAR Portfolios_Formed_on_RESVAR Portfolios_Formed_on_BETA Portfolios_Formed_on_OP Portfolios_Formed_on_OP_Daily Portfolios_Formed_on_INV Portfolios_Formed_on_INV_Daily
Portfolios_Formed_on_BE-ME Portfolios_Formed_on_BE-ME_Daily Portfolios_Formed_on_ME Portfolios_Formed_on_ME_Daily
6_Portfolios_2x3 6_Portfolios_ME_OP_2x3 6_Portfolios_ME_INV_2x3 25_Portfolios_ME_VAR_5x5""".split()


def fetch(f):
    u = BASE + f + "_CSV.zip"
    for _ in range(3):
        r = subprocess.run(["curl", "-s", "-f", "-m", "60", "-D", "-", u], capture_output=True)
        if r.returncode == 0:
            h, b = r.stdout.split(b"\r\n\r\n", 1); m = re.search(rb"(?i)last-modified: ([^\r\n]+)", h); assert zipfile.ZipFile(io.BytesIO(b)).testzip() is None
            return f, u, b, m.group(1).decode() if m else None, dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raise RuntimeError(f"받기 실패 {u}")


def text(b):
    z = zipfile.ZipFile(io.BytesIO(b)); return z.read(z.namelist()[0]).decode("latin1")


def parse(t):
    """(구획, 열, 날짜, 값 문자열). ',' 로 시작하는 머리글마다 새 구획, 이름은 바로 앞의 제목 줄(첫 구획에 제목이 없으면 main).
    같은 이름이 한 파일에 또 나오면 '#2' 를 붙인다. 월별 파일의 열 이름 '2-Dec' 는 엑셀이 바꾼 'Dec 2' 라 되돌린다. 연간 구획(YYYY)은 넣지 않는다."""
    t = t.splitlines(); block, cols, seen = "main", None, {}
    for k, x in enumerate(t):
        if re.match(r"^\s*,", x):
            cols = [re.sub(r"^(\d)-Dec$", r"Dec \1", c.strip()) for c in x.split(",")[1:]]; assert len(set(cols)) == len(cols)
            prev = [y.strip() for y in t[max(0, k - 2):k] if y.strip()]; name = prev[-1] if prev and seen else (t[k - 1].strip() or "main"); seen[name] = seen.get(name, 0) + 1; block = name if seen[name] == 1 else f"{name} #{seen[name]}"
        elif cols and re.match(r"^\s*\d{6,8}\s*,", x):
            p = [q.strip() for q in x.split(",")]; assert len(p) == len(cols) + 1, x
            for c, v in zip(cols, p[1:]):
                yield block, c, p[0], v


def build():
    with ThreadPoolExecutor(6) as ex:
        got = list(ex.map(fetch, FILES))
    tmp = DB.with_suffix(".building.db"); tmp.unlink(missing_ok=True); con = sqlite3.connect(tmp)
    con.executescript("CREATE TABLE raw_file(file TEXT PRIMARY KEY, url TEXT, sha256 TEXT, bytes INT, last_modified TEXT, fetched_utc TEXT, vintage TEXT, zip BLOB);"
                      "CREATE TABLE ret(file TEXT, block TEXT, col TEXT, date TEXT, v REAL, PRIMARY KEY(file,block,col,date)) WITHOUT ROWID;"
                      "CREATE TABLE missing(file TEXT, block TEXT, col TEXT, date TEXT, raw TEXT);")
    for f, u, b, lm, ts in got:
        t = text(b); m = re.search(r"(\d{6}) CRSP", t); con.execute("INSERT INTO raw_file VALUES(?,?,?,?,?,?,?,?)", (f, u, hashlib.sha256(b).hexdigest(), len(b), lm, ts, m.group(1) if m else None, b)); ok, bad = [], []
        for bl, c, d, v in parse(t):
            miss = v == "" or float(v) in (-99.99, -999.0, -99.0); (bad if miss else ok).append((f, bl, c, d, v if miss else float(v)))
        con.executemany("INSERT INTO ret VALUES(?,?,?,?,?)", ok); con.executemany("INSERT INTO missing VALUES(?,?,?,?,?)", bad)
    con.commit(); con.close(); os.replace(tmp, DB)


if __name__ == "__main__":
    if not DB.exists() or "--rebuild" in sys.argv:
        build()
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True); R = pd.read_sql("SELECT file,url,sha256,bytes,last_modified,fetched_utc,vintage FROM raw_file", con); R.to_csv(OUT / "01_sources.csv", index=False)
    g = pd.read_sql("SELECT file,block,COUNT(DISTINCT col) cols,COUNT(DISTINCT date) dates,MIN(date) first,MAX(date) last,COUNT(*) n FROM ret GROUP BY file,block", con); m = pd.read_sql("SELECT file,block,COUNT(*) missing,MIN(date) miss_first,MAX(date) miss_last FROM missing GROUP BY file,block", con)
    g = g.merge(m, how="left").fillna({"missing": 0}); g["holes"] = g.cols * g.dates - g.n; g.to_csv(OUT / "02_blocks.csv", index=False)
    print(R[["file", "sha256", "last_modified", "vintage", "bytes"]].assign(sha256=R.sha256.str[:10]).to_string()); print(g.to_string()); print("DB sha256", hashlib.sha256(DB.read_bytes()).hexdigest())
