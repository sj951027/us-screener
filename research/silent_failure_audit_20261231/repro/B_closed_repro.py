"""확인 종목 6개 중 5개가 예외이고 하나만 앞 세션 체결일을 주면? (evening_day_state) + 옛 체인을 준 대상 종목"""
import sys, types, contextlib, io
sys.path.insert(0,__import__("pathlib").Path(__file__).resolve().parent.as_posix()); sys.argv=["x","none"]
import B_opt_repro as R, us_options_collector as me
class Mixed(R.FakeYF):
    pass
def yf(bad, last):
    y=R.FakeYF(last=last); T=y.Ticker
    class T2(T):
        @property
        def options(s):
            if s.sym in bad: raise RuntimeError("HTTP 429")
            return T.options.fget(s)
    y.Ticker=T2; return y
with R.box() as b:
    from unittest import mock
    import sqlite3
    with mock.patch.object(me,"OHLCV_DB",b.tmp/"us_ohlcv.db"):
        c=sqlite3.connect(b.tmp/"us_ohlcv.db"); probe=me.pick_universe(c,6)[0][-6:]; c.close()
    print("확인 종목",probe)
    o,e=b.go(yf(set(probe[:5]),"2026-12-21 20:59:00+00:00"),["--max-symbols","100","--evening",str(b.ev)]); R.show("5개 예외 · 1개만 앞 세션 체결일",o,e)
