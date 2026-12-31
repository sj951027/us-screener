# -*- coding: utf-8 -*-
"""us_page_data · us_notify_test 의 삼킨 실패 재현(합성 DB · 네트워크 0 · 운영 docs 는 건드리지 않게 출력 경로를 임시 폴더로)."""
import contextlib
import datetime as dt
import io
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np
import us_notify_test as N
import us_page_data as P

d = Path(tempfile.mkdtemp())
(d / "docs" / "data").mkdir(parents=True)
ge = d / "env"
os.environ["GITHUB_ENV"] = str(ge)
days, x = [], dt.date(2025, 12, 1)
while len(days) < 262:
    if x.weekday() < 5:
        days.append(x.strftime("%Y%m%d"))
    x += dt.timedelta(1)
rng = np.random.default_rng(0)
c = sqlite3.connect(d / "us_ohlcv.db")
c.execute("CREATE TABLE daily_ohlcv (symbol, date, open, high, low, close, adj_close, volume)")
for s in range(80):
    p = 50 * np.exp(np.cumsum(rng.normal(0.001, 0.02, len(days))))
    c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,1000000)", [(f"S{s:02d}", k, v, v, v, v, v) for k, v in zip(days, p.tolist())])
c.execute("CREATE TABLE short_interest (settlement_date, symbol, short_qty, avg_daily_vol, days_to_cover, market)")
settle = days[-16]   # 22일쯤 전 — 정상 주기 안이라 "결제일 오래됨" 경고가 안 걸리는 날
c.commit()


def go(label, rows):
    c.execute("DELETE FROM short_interest")
    c.executemany("INSERT INTO short_interest VALUES (?,?,1,1,?,'NYSE')", rows)
    with contextlib.suppress(sqlite3.OperationalError):
        c.execute("DELETE FROM score_daily")
    c.commit()
    ge.write_text("")
    out = io.StringIO()
    with mock.patch.multiple(P, OHLCV_DB=d / "us_ohlcv.db", SEED_DB=d / "none.db", DATA_DIR=d, HERE=d, OUT=d / "docs/data/us_latest.csv", HISTORY_OUT=d / "docs/data/h.json"), contextlib.redirect_stdout(out):
        P.main()
    got = dict(c.execute("SELECT model, COUNT(*) FROM score_daily GROUP BY model").fetchall())
    print(f"[{label}]\n   " + "\n   ".join(x for x in out.getvalue().splitlines() if "틸트" in x), f"\n   score_daily {got} · GITHUB_ENV {ge.read_text()!r}")


go("정상", [(settle, f"S{s:02d}", 3.0 + s % 7) for s in range(80)])
go("격주 공매도 파일이 20종목만 들어옴(부분 파일)", [(settle, f"S{s:02d}", 3.0) for s in range(20)])
with mock.patch.multiple(N, DATA_DIR=d, OHLCV_DB=d / "us_ohlcv.db", SEED_DB=d / "none.db"):
    print("급등형 틸트가 빠진 날의 알림 경고:", [w for w in N.db_health()[1] if "틸트" in w or "rvdtc" in w])
    bad = sqlite3.connect(d / "us_fundamentals.db")          # 표 이름이 바뀌었거나 비워진 재무 DB
    bad.execute("CREATE TABLE other (x)")
    bad.commit()
    bad.close()
    line, warn = N.db_health()
    print("재무 DB 에 표가 없을 때 건강 줄:", [x for x in line.split(" · ") if "?" in x], "· 경고:", [w for w in warn if "재무" in w or "내부자" in w or "실적" in w])
c.close()
