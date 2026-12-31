# -*- coding: utf-8 -*-
"""애널리스트 수집기 침묵 실패 재현(네트워크 0). 운영 코드는 import 만 한다."""
import contextlib, io, os, sqlite3, sys, tempfile, types, datetime as dt
from pathlib import Path
from unittest import mock
sys.path.insert(0, __import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
sys.stdout.reconfigure(encoding="utf-8")
import pandas as pd
import us_calendar
import us_analyst_collector as an, us_options_collector as op

IDX = ["0q", "+1q", "0y", "+1y"]
def ud(days_ago=1):
    t = dt.datetime.utcnow() - dt.timedelta(days=days_ago)
    return pd.DataFrame({"Firm": ["X"], "ToGrade": ["Buy"], "FromGrade": ["Hold"], "Action": ["up"], "priceTargetAction": ["Raises"],
                         "currentPriceTarget": [2.0], "priorPriceTarget": [1.0]}, index=pd.to_datetime([t]))
class FakeYF(types.ModuleType):
    def __init__(self, eps="ok", ud_empty=(), ud_raise=(), val=1.0):
        super().__init__("yfinance"); self.ud_calls = []; f = self
        good = pd.DataFrame({c: [val] * 4 for c in ("current", "7daysAgo", "30daysAgo", "60daysAgo", "90daysAgo")}, index=IDX)
        rev = pd.DataFrame({c: [1] * 4 for c in ("upLast7days", "upLast30days", "downLast7Days", "downLast30days")}, index=IDX)
        est = pd.DataFrame({"numberOfAnalysts": [5] * 4}, index=IDX)
        bare = pd.DataFrame(index=pd.Index(IDX, name="period"))   # 야후가 {"raw":..} 를 벗기거나 값이 비면 yfinance 는 기간만 있는 표를 준다
        class Ticker:
            def __init__(s, sym): s.sym = sym
            @property
            def eps_trend(s): return bare if eps == "bare" else good
            @property
            def eps_revisions(s): return bare if eps in ("bare", "norev") else rev
            @property
            def earnings_estimate(s): return bare if eps in ("bare", "norev") else est
            @property
            def upgrades_downgrades(s):
                f.ud_calls.append(s.sym)
                if s.sym in ud_raise: raise RuntimeError("HTTP 500")
                return pd.DataFrame() if s.sym in ud_empty else ud()
        self.Ticker = Ticker
class Box:
    def __init__(s, tmp, n=100):
        s.tmp = Path(tmp); s.db = s.tmp / "us_analyst.db"; s.env = s.tmp / "env"; s.n = n
        c = sqlite3.connect(s.tmp / "us_ohlcv.db")
        c.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume REAL)")
        c.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT, rank INT)")
        for d in ("20261222", "20261223"):
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", [(f"S{i:02d}", d, 50.0, 1e6 - i) for i in range(n)])
        c.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261223',?,?)", [(f"S{i:02d}", i + 1) for i in range(n)])
        c.commit(); c.close()
        c = sqlite3.connect(s.db); an.apply_ddl(c)
        for k in range(10):   # 확인 종목 10개는 이력이 많다(40건)
            c.executemany("INSERT INTO rating_changes VALUES (?,?,?,?,?,?,?,?,?)", [(f"S{k:02d}", f"2026-01-{1+j%28:02d}T0{j//28}:00:00", f"F{j}", "Buy", "", "main", "", 1, 1) for j in range(40)])
        c.commit(); c.close()
    def sql(s, q, *a, many=None):
        c = sqlite3.connect(s.db); r = c.executemany(q, many) if many else c.execute(q, a).fetchall(); c.commit(); c.close(); return r
    def go(s, yf, today="20261223"):
        s.env.write_text("", encoding="utf-8"); buf = io.StringIO()
        with mock.patch.multiple(an, DATA_DIR=s.tmp, DB=s.db, OHLCV_DB=s.tmp / "us_ohlcv.db", PAUSE_SEC=0, CRUMB_RETRY_SEC=0), mock.patch.object(op, "OHLCV_DB", s.tmp / "us_ohlcv.db"), \
             mock.patch.object(an, "reset_yahoo_session", lambda: True), mock.patch.dict(sys.modules, {"yfinance": yf}), \
             mock.patch.dict(os.environ, {"GITHUB_ENV": str(s.env), "US_SESSION_DATE": today, "US_SETTLED_DATE": today}), contextlib.redirect_stdout(buf):
            an.run()
        return buf.getvalue(), s.env.read_text(encoding="utf-8").split()
def show(tag, out, env):
    print(f"--- {tag}"); print("\n".join("    " + l for l in out.strip().splitlines())); print(f"    GITHUB_ENV = {env}")
@contextlib.contextmanager
def box(n=100):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t: yield Box(t, n)
which = sys.argv[1:] or list("JKLMN")
if "J" in which:
    print("\n[J] 추정치 값이 전부 빈 표(기간 행만 있음)")
    with box() as b:
        o, e = b.go(FakeYF(eps="bare")); show("정기 실행", o, e)
        print("    저장 행:", b.sql("SELECT COUNT(*), COUNT(eps_cur), COUNT(eps_7d), COUNT(up7), COUNT(n_analysts) FROM eps_snapshot"))
        o, e = b.go(FakeYF()); show("같은 세션 재실행(야후 정상으로 돌아옴)", o, e)
        print("    저장 행:", b.sql("SELECT COUNT(*), COUNT(eps_cur) FROM eps_snapshot"))
if "K" in which:
    print("\n[K] 추정치가 앞 세션과 한 칸도 다르지 않음(멈춘 서버)")
    with box() as b:
        b.go(FakeYF()); b.sql("UPDATE eps_snapshot SET date='20261222'"); b.sql("DELETE FROM history_done"); b.sql("DELETE FROM run_log")
        o, e = b.go(FakeYF()); show("12-23 세션", o, e)
        print("    앞 세션과 같은 행:", b.sql("""SELECT COUNT(*), SUM(a.eps_cur IS b.eps_cur AND a.eps_30d IS b.eps_30d AND a.up7 IS b.up7) FROM eps_snapshot a JOIN eps_snapshot b
              ON a.symbol=b.symbol AND a.period=b.period AND a.date='20261223' AND b.date=(SELECT MAX(date) FROM eps_snapshot WHERE date<'20261223')"""))
if "L" in which:
    print("\n[L] eps_revisions · earnings_estimate 만 비어 옴")
    with box() as b:
        o, e = b.go(FakeYF(eps="norev")); show("정기 실행", o, e)
        print("    (행, eps_cur, up7, n_analysts):", b.sql("SELECT COUNT(*), COUNT(eps_cur), COUNT(up7), COUNT(n_analysts) FROM eps_snapshot"))
if "M" in which:
    print("\n[M] 이력이 40건 있던 종목이 이번에만 빈 응답")
    with box() as b:
        old = (dt.date.today() - dt.timedelta(days=40)).isoformat()
        b.sql("INSERT INTO history_done VALUES (?,?,?)", many=[(f"S{i:02d}", old, 40) for i in range(100)])
        o, e = b.go(FakeYF(ud_empty={"S07", "S08", "S09"})); show("정기 실행", o, e)
        print("    history_done n=0 인데 rating_changes 는 있는 종목:", b.sql("SELECT h.symbol, h.fetched, h.n, (SELECT COUNT(*) FROM rating_changes r WHERE r.symbol=h.symbol) FROM history_done h WHERE h.n=0"))
        y = FakeYF(); o, e = b.go(y)
        print("    다음 실행이 S07~S09 를 이력으로 다시 부르나:", bool({"S07", "S08", "S09"} & set(y.ud_calls)))
if "N" in which:
    print("\n[N] 이력 대기열 30종목이 전부 예외(확인 종목은 정상)")
    with box() as b:
        b.sql("INSERT INTO history_done VALUES (?,?,?)", many=[(f"S{i:02d}", dt.date.today().isoformat(), 1) for i in range(70)])
        o, e = b.go(FakeYF(ud_raise={f"S{i:02d}" for i in range(70, 100)})); show("정기 실행", o, e)
