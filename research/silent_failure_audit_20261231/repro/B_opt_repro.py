# -*- coding: utf-8 -*-
"""옵션 수집기 침묵 실패 재현(네트워크 0 · 가짜 yfinance · 임시 폴더). 운영 코드는 import 만 한다."""
import contextlib, io, os, sqlite3, sys, tempfile, types
from pathlib import Path
from unittest import mock
sys.path.insert(0, __import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
sys.stdout.reconfigure(encoding="utf-8")
import pandas as pd
import us_calendar
import us_options_collector as me

KS = [80, 85, 90, 95, 100, 105, 110]
def chain(iv, last, oi=10, q=(1.0, 1.1)):
    return pd.DataFrame({"strike": KS, "lastTradeDate": pd.to_datetime([last] * 7, utc=True), "bid": q[0], "ask": q[1],
                         "volume": 5, "openInterest": oi, "impliedVolatility": iv})

class FakeYF(types.ModuleType):
    def __init__(self, dead=(), last="2026-12-22 20:59:00+00:00", oi=10, far_fail=False, second_fail=(), exc=None, dawn=False):
        super().__init__("yfinance"); self.calls = []; f = self
        class Ticker:
            def __init__(s, sym): s.sym = sym; s.fast_info = {"lastPrice": 100.0}
            @property
            def options(s):
                f.calls.append(s.sym)
                if s.sym in dead:
                    if exc: raise exc
                    return ()
                return ("2026-12-24", "2026-12-31", "2027-01-08", "2027-01-15", "2027-01-29", "2027-02-19", "2027-03-19")
            def option_chain(s, e):
                if far_fail and e > "2027-01-10": raise RuntimeError("HTTP 429")
                if s.sym in second_fail and e == "2027-01-08": raise RuntimeError("HTTP 429")
                q = (0.0, 0.0) if dawn else (1.0, 1.1)
                return types.SimpleNamespace(calls=chain(0.3, last, oi, q), puts=chain(0.35, last, oi, q))
        self.Ticker = Ticker

N = 100
class Box:
    """시세 12-21 까지, 모델 종목 S00~S49(순위 1~50)·나머지는 유동성으로만 뽑히는 종목."""
    def __init__(s, tmp, late_model=None):
        s.tmp = Path(tmp); s.ev = s.tmp / "ev.db"; s.main = s.tmp / "us_options.db"; s.env = s.tmp / "env"
        c = sqlite3.connect(s.tmp / "us_ohlcv.db")
        c.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume REAL)")
        c.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT, rank INT)")
        c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", [(f"S{i:02d}", "20261221", 50.0, 1e6 - i) for i in range(N)])
        c.executemany("INSERT INTO score_daily VALUES ('us_mus_v0','20261221',?,?)", [(f"S{i:02d}", i + 1) for i in range(50)])
        c.commit(); c.close()
    def add_day(s, day, extra=()):
        c = sqlite3.connect(s.tmp / "us_ohlcv.db")
        c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", [(f"S{i:02d}", day, 50.0, 1e6 - i) for i in range(N)] + [(x, day, 50.0, 1.0) for x in extra])
        c.executemany("INSERT INTO score_daily VALUES ('us_mus_v0',?,?,?)", [(day, f"S{i:02d}", i + 1) for i in range(50 - len(extra))] + [(day, x, 50) for x in extra])
        c.commit(); c.close()
    def go(s, yf, argv, today="20261222", budget=None, clock=None):
        s.env.write_text("", encoding="utf-8"); buf = io.StringIO()
        kw = dict(DATA_DIR=s.tmp, DB=s.main, OHLCV_DB=s.tmp / "us_ohlcv.db", SLEEP_SEC=0, EMPTY_RETRY_PAUSE_SEC=0, et_today=lambda: today)
        with mock.patch.multiple(me, **kw), mock.patch.object(us_calendar, "last_complete_date", lambda: today), \
             mock.patch.dict(sys.modules, {"yfinance": yf}), mock.patch.dict(os.environ, {"GITHUB_ENV": str(s.env), "US_SETTLED_DATE": today}), \
             mock.patch.object(sys, "argv", ["x"] + argv), contextlib.redirect_stdout(buf):
            me.main()
        return buf.getvalue(), s.env.read_text(encoding="utf-8").split()
    def q(s, db, sql, *a):
        c = sqlite3.connect(db); r = c.execute(sql, a).fetchall(); c.close(); return r

def show(tag, out, env):
    print(f"--- {tag}"); print("\n".join("    " + l for l in out.strip().splitlines())); print(f"    GITHUB_ENV = {env}")

@contextlib.contextmanager
def box():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t: yield Box(t)

which = sys.argv[1:] or list("ABCDEFGHI")
if "A" in which:
    print("\n[A] 저녁 81% — 목록 맨 앞 모델 19종목이 빈 응답")
    with box() as b:
        dead = {f"S{i:02d}" for i in range(19)}
        o, e = b.go(FakeYF(dead=dead), ["--max-symbols", "100", "--evening", str(b.ev)]); show("저녁", o, e)
        b.add_day("20261222")
        y = FakeYF(dawn=True); o, e = b.go(y, ["--max-symbols", "100", "--merge-evening", str(b.ev)]); show("새벽(야후 정상)", o, e)
        have = {r[0] for r in b.q(b.main, "SELECT DISTINCT symbol FROM option_daily WHERE date='20261222'")}
        print(f"    새벽이 받은 종목 요청 {len(y.calls)}회 · 모델 상위 50 중 없는 종목 {50 - len([s for s in have if s < 'S50'])}")
if "B" in which:
    print("\n[B] 전날 느린 날(예산 소진) → 다음 날 계획 축소, 분모도 같이 줄어 '완주'")
    with box() as b:
        c = sqlite3.connect(b.ev); me.apply_ddl(c)
        c.execute("INSERT INTO snapshot_log VALUES ('20261221',1000,500,0,3600,500,0,'x')"); c.commit(); c.close()
        # 100종목 대상, 최저치(floor=100)를 피하려고 대상 수를 600 으로 늘린 유니버스
        c = sqlite3.connect(b.tmp / "us_ohlcv.db")
        c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", [(f"T{i:03d}", "20261221", 50.0, 1000 - i) for i in range(500)]); c.commit(); c.close()
        o, e = b.go(FakeYF(), ["--max-symbols", "600", "--evening", str(b.ev)]); show("저녁(야후 정상)", o, e)
        c = sqlite3.connect(b.tmp / "us_ohlcv.db")
        c.executemany("INSERT INTO daily_ohlcv SELECT symbol,?,close,volume FROM daily_ohlcv WHERE date='20261221' AND ?=?", [("20261222", 1, 1)]) if False else c.execute("INSERT INTO daily_ohlcv SELECT symbol,'20261222',close,volume FROM daily_ohlcv WHERE date='20261221'")
        c.commit(); c.close()
        y = FakeYF(dawn=True); o, e = b.go(y, ["--max-symbols", "600", "--merge-evening", str(b.ev)]); show("새벽(야후 정상)", o, e)
        print("    실제 받은 종목", b.q(b.main, "SELECT COUNT(DISTINCT symbol) FROM option_daily WHERE date='20261222'")[0][0], "/ 대상 600 · snapshot_log", b.q(b.main, "SELECT planned,done,cut FROM snapshot_log WHERE date='20261222'"), "· 새벽 요청", len(y.calls))
if "C" in which:
    print("\n[C] 거래소 달력상 거래일(12-22 화)인데 야후가 앞 세션 체인을 준다")
    with box() as b:
        o, e = b.go(FakeYF(last="2026-12-21 20:59:00+00:00"), ["--max-symbols", "100", "--evening", str(b.ev)]); show("저녁", o, e)
        print("    us_calendar.is_scheduled_session('20261222') =", us_calendar.is_scheduled_session("20261222"))
if "D" in which:
    print("\n[D] openInterest 가 전부 NaN(열 이름 변경·결측) / 전부 0")
    for name, oi in (("NaN", float("nan")), ("0", 0)):
        with box() as b:
            o, e = b.go(FakeYF(oi=oi), ["--max-symbols", "100", "--evening", str(b.ev)]); show(f"저녁 · OI={name}", o, e)
            print("    저장된 (call_oi, put_oi) 종류:", b.q(b.ev, "SELECT DISTINCT call_oi, put_oi FROM option_daily"))
if "E" in which:
    print("\n[E] 뒤쪽 38종목이 예외(429) — 로그에 사유가 남나")
    with box() as b:
        class YFRateLimitError(Exception): pass
        dead = {f"S{i:02d}" for i in range(62, 100)}
        o, e = b.go(FakeYF(dead=dead, exc=YFRateLimitError("Too Many Requests")), ["--max-symbols", "100", "--evening", str(b.ev)]); show("저녁", o, e)
        print("    로그에 'RateLimit'·'Too Many'·'429' 있음:", any(k in o for k in ("RateLimit", "Too Many", "429")))
if "F" in which:
    print("\n[F] 30·60일용 먼 만기가 전부 실패(429)")
    with box() as b:
        o, e = b.go(FakeYF(far_fail=True), ["--max-symbols", "100", "--evening", str(b.ev)]); show("저녁", o, e)
if "G" in which:
    print("\n[G] 저녁 자료가 정본에 쌓이던 중 Release 의 저녁 파일이 사라짐")
    with box() as b:
        b.go(FakeYF(), ["--max-symbols", "100", "--evening", str(b.ev)])
        b.add_day("20261222"); b.go(FakeYF(dawn=True), ["--max-symbols", "100", "--merge-evening", str(b.ev)])
        b.add_day("20261223"); b.ev.unlink()
        o, e = b.go(FakeYF(dawn=True, last="2026-12-23 20:59:00+00:00"), ["--max-symbols", "100", "--merge-evening", str(b.ev)], today="20261223"); show("다음 날 새벽", o, e)
        print("    12-23 풋 IV 있는 행:", b.q(b.main, "SELECT COUNT(atm_iv_put), COUNT(*) FROM option_daily WHERE date='20261223'"))
if "H" in which:
    print("\n[H] 오늘 새로 모델 상위 50 에 든 종목(유동성 상위 밖)")
    with box() as b:
        o, e = b.go(FakeYF(), ["--max-symbols", "100", "--evening", str(b.ev)])
        b.add_day("20261222", extra=("NEWTOP",))
        y = FakeYF(dawn=True); o, e = b.go(y, ["--max-symbols", "100", "--merge-evening", str(b.ev)]); show("새벽", o, e)
        print("    NEWTOP 옵션 행:", b.q(b.main, "SELECT COUNT(*) FROM option_daily WHERE symbol='NEWTOP'")[0][0])
if "I" in which:
    print("\n[I] 둘째 만기에서 예외 → 한 만기만 저장된 종목이 '받음'")
    with box() as b:
        sf = {f"S{i:02d}" for i in range(30)}
        o, e = b.go(FakeYF(second_fail=sf), ["--max-symbols", "100", "--evening", str(b.ev)]); show("저녁", o, e)
        print("    종목당 만기 수별 종목 수:", b.q(b.ev, "SELECT n, COUNT(*) FROM (SELECT COUNT(*) n FROM option_daily GROUP BY symbol) GROUP BY n"))
