"""상향·하향 건수 4열만 앞 세션과 똑같은 값(추정치는 바뀜)일 때 알림이 있나 — 운영 코드 import, 가짜 야후"""
import sys, types; sys.path.insert(0,__import__("pathlib").Path(__file__).resolve().parent.as_posix()); sys.argv=["x","none"]
import B_ana_repro as R
with R.box() as b:
    b.go(R.FakeYF(val=1.0)); b.sql("UPDATE eps_snapshot SET date='20261222'"); b.sql("DELETE FROM history_done"); b.sql("DELETE FROM run_log")
    o,e=b.go(R.FakeYF(val=2.0)); R.show("추정치는 1.0→2.0, 건수 4열은 그대로",o,e)
    print(b.sql("SELECT COUNT(*), SUM(a.eps_cur IS NOT b.eps_cur), SUM(a.up7 IS b.up7 AND a.down7 IS b.down7 AND a.up30 IS b.up30 AND a.down30 IS b.down30) FROM eps_snapshot a JOIN eps_snapshot b ON a.symbol=b.symbol AND a.period=b.period AND a.date='20261223' AND b.date='20261222'"))
