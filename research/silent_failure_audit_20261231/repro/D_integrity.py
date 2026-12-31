# 무결성 게이트가 못 보는 소실 재현 — 합성 DB
import sys, os, json, sqlite3, tempfile, subprocess
from pathlib import Path
REPO = __import__("pathlib").Path(__file__).resolve().parents[3].as_posix()
d = Path(tempfile.mkdtemp()); snap = d / "before.json"; data = d / "data"; data.mkdir()
def db(n): return sqlite3.connect(data / n)
c = db("us_ohlcv.db"); c.execute("CREATE TABLE daily_ohlcv(symbol TEXT,date TEXT,close REAL)"); c.execute("CREATE TABLE sector_cache(symbol TEXT PRIMARY KEY, sector TEXT)")
c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,10)", [(f"S{i}", x) for i in range(100) for x in ("20261224", "20261228")]); c.executemany("INSERT INTO sector_cache VALUES (?,'Tech')", [(f"S{i}",) for i in range(100)]); c.commit(); c.close()
c = db("us_fundamentals.db"); c.execute("CREATE TABLE insider_tx(quarter TEXT)"); c.executemany("INSERT INTO insider_tx VALUES (?)", [("2026q3",)] * 500); c.execute("CREATE TABLE cik_ticker(cik INT)"); c.executemany("INSERT INTO cik_ticker VALUES (?)", [(i,) for i in range(300)]); c.commit(); c.close()
c = db("us_analyst.db"); c.execute("CREATE TABLE eps_snapshot(date TEXT,symbol TEXT)"); c.executemany("INSERT INTO eps_snapshot VALUES ('20261228',?)", [(f"S{i}",) for i in range(100)]); c.commit(); c.close()
env = dict(os.environ, US_DATA_DIR=str(data), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", REPAIR_DATES="")
go = lambda *a: subprocess.run([sys.executable, f"{REPO}/us_integrity.py", *a], env=env, capture_output=True, text=True, encoding="utf-8")
go("snapshot", str(snap))
c = db("us_ohlcv.db"); c.execute("DELETE FROM sector_cache"); c.execute("UPDATE daily_ohlcv SET close=NULL WHERE date='20261224'"); c.commit(); c.close()
c = db("us_fundamentals.db"); c.execute("DELETE FROM insider_tx"); c.execute("DELETE FROM cik_ticker"); c.commit(); c.close()
c = db("us_analyst.db"); c.execute("DELETE FROM eps_snapshot"); c.executemany("INSERT INTO eps_snapshot VALUES ('20261229',?)", [(f"S{i}",) for i in range(100)]); c.commit(); c.close()
r = go("check", str(snap)); print(r.stdout, r.stderr[-300:]); print("종료 코드", r.returncode, "→ 업로드 진행" if r.returncode == 0 else "→ 업로드 중단")
