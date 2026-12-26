"""verify_v51_quotes_late_20261226.py — v51(이슈 #10 시세 미수신 판정 · #3 로그 줄) 오프라인 대조. 네트워크 0 · 정본 무수정(사본에서만).

종전 코드(--old 폴더 = git archive HEAD)와 새 코드(--new 폴더 = 작업 폴더의 *.py 사본)를 각각 별도 프로세스로 돌린다. yfinance 는 가짜 패키지다.
  A. 달력: 정본 SPX 봉과 거래소 달력 대조
  B. 점수: 정본 사본에서 20261224 점수를 지우고 us_page_data.py 를 다시 돌린 결과가 종전 = 새 코드 · 다른 날짜는 정본 그대로
  C. 정상일(20261224) · 정기 휴장일(20261225): 추정치 · 옵션 · 알림 — DB 와 로그가 종전과 같다(휴장일 알림 문구 · 새 로그 줄만 다르다)
  D. 12-22 세션 되감기(12-23 정기 실행이 본 상태): 종전은 추정치 · 옵션 0종목, 새 코드는 받는다. 시세 · 점수 · 다른 날짜 행은 그대로
시세 DB 는 936MB 라 프로세스마다 훑으면 오래 걸린다 → --part T 로 최근 구간(SINCE 뒤 · 점수 계산 창 260거래일을 덮는다)만 담은 사본을 한 번 만들고 B~D 가 그것을 쓴다.
사용: python research/verify_v51_quotes_late_20261226.py --data <정본 폴더> --old <폴더> --new <폴더> --work <빈 폴더> --part T|A|B|C|D  (T 를 먼저, 나머지는 함께 돌려도 된다)
"""
import argparse
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
FAILS = []
SINCE = "20251001"
FAKE = '''
import types, pandas as pd
IDX = ["0q", "+1q", "0y", "+1y"]
class Ticker:
    def __init__(self, s):
        self.eps_trend = pd.DataFrame({k: [9.9] * 4 for k in ("current", "7daysAgo", "30daysAgo", "60daysAgo", "90daysAgo")}, index=IDX)
        self.eps_revisions = self.earnings_estimate = None
        self.upgrades_downgrades = pd.DataFrame({"Firm": ["FAKE"], "currentPriceTarget": [1.0]}, index=pd.to_datetime(["2026-12-01 10:00:00"]))
        self.options = ["2027-01-15"]
        self.fast_info = {"lastPrice": 100.0}
    def option_chain(self, e):
        d = pd.DataFrame({"strike": [90.0, 100.0, 110.0], "openInterest": [1, 2, 3], "volume": [1, 1, 1], "impliedVolatility": [0.3] * 3, "bid": [1.0] * 3, "ask": [1.1] * 3})
        return types.SimpleNamespace(calls=d, puts=d.copy(), underlying={})
'''
DRIVE = {
    "analyst": "import us_analyst_collector as m; m.PAUSE_SEC = 0; m.run()",
    "options": "import us_options_collector as m; m.SLEEP_SEC = 0; m.EMPTY_RETRY_PAUSE_SEC = 0; m.run(max_symbols=60)",
    "notify": "import us_notify_test as m; m.send = lambda s: print('SEND', s); import sys; sys.argv = ['x']; m.main()",
}


def check(label, cond):
    print(f"  {'OK ' if cond else 'FAIL'} {label}", flush=True)
    if not cond:
        FAILS.append(label)


def clone(src, dst):
    """sqlite backup API 로 사본을 만든다(핫카피 금지 규칙)."""
    a, b = sqlite3.connect(f"file:{Path(src).as_posix()}?mode=ro", uri=True), sqlite3.connect(dst)
    a.backup(b, pages=65536)
    a.close()
    b.close()


def rows(db, sql, args=()):
    con = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    r = con.execute(sql, args).fetchall()
    con.close()
    return r


def digest(db, sql, args=()):
    h, n = hashlib.sha256(), 0
    con = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    for x in con.execute(sql, args):
        h.update(repr(x).encode())
        n += 1
    con.close()
    return n, h.hexdigest()[:16]


def start(tree, data, session, code, fake):
    env = dict(os.environ, US_DATA_DIR=str(data), US_SEED_DB=str(Path(data) / "us_seed.db"), US_SESSION_DATE=session, PYTHONIOENCODING="utf-8",
               PYTHONPATH=os.pathsep.join([str(fake), str(tree)]), RUN_SRC="external-cron")
    env.pop("GITHUB_ENV", None)
    return subprocess.Popen([sys.executable, "-c", code], cwd=tree, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")


def outputs(ps):
    out = [p.communicate()[0] for p in ps]
    check("모든 프로세스 종료 코드 0", all(p.returncode == 0 for p in ps))
    for p, o in zip(ps, out):
        if p.returncode:
            print(f"    종료 코드 {p.returncode}: " + " / ".join(o.splitlines()[-6:])[:900])
    return out


def lines(text, drop=()):
    """시각 · 걸린 시간이 든 부분을 지운 로그 줄."""
    import re
    keep = [re.sub(r"\(\d+s|시작 \d{4}-[^ )]+|\d+s\)", "", x) for x in text.splitlines()]
    return [x for x in keep if x.strip() and not any(d in x for d in drop)]


def small_side(data, dst):
    """옵션 · 애널리스트 · 지수 DB 만 사본으로. 시세 DB 는 부르는 쪽이 정한다."""
    dst.mkdir(parents=True, exist_ok=True)
    for n in ("us_analyst.db", "us_options.db", "us_market.db"):
        clone(data / n, dst / n)


A_SQL = {"eps_snapshot": "SELECT * FROM eps_snapshot ORDER BY 1,2,3", "rating_changes": "SELECT * FROM rating_changes ORDER BY 1,2,3",
         "history_done": "SELECT * FROM history_done ORDER BY 1", "run_log": "SELECT date,snap_ok,snap_fail,hist_ok,hist_fail FROM run_log ORDER BY 1"}
O_SQL = {"option_daily": "SELECT * FROM option_daily ORDER BY 1,2,3", "option_term": "SELECT * FROM option_term ORDER BY 1,2,3",
         "snapshot_log": "SELECT date,planned,done,fail,cut,empty FROM snapshot_log ORDER BY 1"}


def part_t(a):
    """최근 구간 시세 사본: 스키마와 다른 표는 그대로, daily_ohlcv 만 SINCE 뒤로 자른다."""
    con = sqlite3.connect(a.trim.as_uri(), uri=True)
    con.execute("ATTACH ? AS s", (f"file:{(a.data / 'us_ohlcv.db').as_posix()}?mode=ro",))
    for name, sql in con.execute("SELECT name, sql FROM s.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        con.execute(sql)
        con.execute(f"INSERT INTO main.{name} SELECT * FROM s.{name}" + (f" WHERE date>='{SINCE}'" if name == "daily_ohlcv" else ""))
    for (sql,) in con.execute("SELECT sql FROM s.sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall():
        con.execute(sql)
    con.commit()
    print("  최근 구간 사본:", con.execute("SELECT MIN(date), MAX(date), COUNT(*), COUNT(DISTINCT date) FROM daily_ohlcv").fetchone())
    con.close()


def part_a(a):
    sys.path.insert(0, str(a.new))
    import datetime as dt
    import us_calendar as cal
    spx = {d for (d,) in rows(a.data / "us_market.db", "SELECT date FROM market_daily WHERE series='SPX'")}
    d, end, n, gone, extra = dt.date(int(min(spx)[:4]), int(min(spx)[4:6]), int(min(spx)[6:])), max(spx), 0, [], []
    while (k := d.strftime("%Y%m%d")) <= end:
        n += d.weekday() < 5
        if cal.is_scheduled_session(k) != (k in spx):
            (gone if cal.is_scheduled_session(k) else extra).append(k)
        d += dt.timedelta(days=1)
    print(f"  정본 SPX {min(spx)}~{end} 평일 {n}일 · 달력은 거래일인데 봉 없음 {gone} · 달력은 휴장인데 봉 있음 {extra}")
    check("어긋난 날은 임시 휴장 20250109 하나", gone == ["20250109"] and not extra)


def part_b(a):
    base = {}
    ps = []
    for tag, tree in (("old", a.old), ("new", a.new)):
        w = a.work / f"b_{tag}"
        w.mkdir(parents=True)
        clone(a.trim, w / "us_ohlcv.db")
        clone(a.data / "us_market.db", w / "us_market.db")
        os.link(a.data / "us_seed.db", w / "us_seed.db")   # 읽기만 한다
        con = sqlite3.connect(w / "us_ohlcv.db")
        n = con.execute("DELETE FROM score_daily WHERE date='20261224'").rowcount
        con.commit()
        con.close()
        print(f"  {tag}: 20261224 점수 {n:,}행 삭제 뒤 재계산")
        ps.append(start(tree, w, "20261224", "import runpy, sys; sys.argv = ['us_page_data.py']; runpy.run_path('us_page_data.py', run_name='__main__')", a.fake))
        base[tag] = w
    outputs(ps)
    sql = "SELECT * FROM score_daily ORDER BY model,date,symbol"
    d_old, d_new, d_src = (digest(p, sql) for p in (base["old"] / "us_ohlcv.db", base["new"] / "us_ohlcv.db", a.data / "us_ohlcv.db"))
    print(f"  score_daily 정본 {d_src} · 종전 {d_old} · 새 {d_new}")
    check("score_daily: 종전 = 새 코드", d_old == d_new)
    # 20261224 는 점수를 적재한 뒤 다음 실행이 봉을 더 채운 날이라(이슈 #23) 다시 계산하면 정본보다 종목이 는다 — 종전 코드도 같다. 다른 날짜는 정본 그대로여야 한다
    other = sql.replace("ORDER", "WHERE date<>'20261224' ORDER")
    check("score_daily: 20261224 밖은 정본 = 새 코드", digest(a.data / "us_ohlcv.db", other) == digest(base["new"] / "us_ohlcv.db", other))
    for f in ("us_latest.csv", "us_tilt.csv"):
        x, y = (t / "docs" / "data" / f for t in (a.old, a.new))
        check(f"페이지 {f}: 종전 = 새 코드", x.exists() and y.exists() and x.read_bytes() == y.read_bytes())


def part_c(a):
    dirs = {}
    for ses in ("20261224", "20261225"):
        for tag in ("old", "new"):
            w = a.work / f"c_{ses}_{tag}"
            small_side(a.data, w)
            for f in ("us_ohlcv.db", "us_seed.db", "us_fundamentals.db", "us_shortvol.db"):
                os.link(a.trim if f == "us_ohlcv.db" else a.data / f, w / f)   # 이 단계들은 읽기 전용(mode=ro)으로만 연다
            for f, sqls in (("us_analyst.db", ("DELETE FROM eps_snapshot WHERE date='20261224'", "DELETE FROM run_log WHERE date='20261224'",
                                               "DELETE FROM history_done WHERE symbol IN (SELECT symbol FROM history_done WHERE n>0 ORDER BY symbol LIMIT 60)")),
                            ("us_options.db", tuple(f"DELETE FROM {t} WHERE date='20261224'" for t in ("option_daily", "option_term", "snapshot_log")))):
                con = sqlite3.connect(w / f)   # 이미 받은 세션이면 두 코드 모두 건너뛰어 아무것도 못 본다 → 지우고 다시 받게 한다
                for q in sqls:
                    con.execute(q)
                con.commit()
                con.close()
            dirs[ses, tag] = w
    before = digest(a.trim, "SELECT model,date,COUNT(*),SUM(rank) FROM score_daily GROUP BY 1,2")
    for step in ("options", "analyst", "notify"):
        keys = list(dirs)
        out = dict(zip(keys, outputs([start(a.old if t == "old" else a.new, dirs[s, t], s, DRIVE[step], a.fake) for s, t in keys])))
        for ses in ("20261224", "20261225"):
            o, n = (lines(out[ses, t], drop=("[등급 이력 최신 이벤트]",)) for t in ("old", "new"))
            if step == "notify" and ses == "20261225":
                diff = [x for x in n if x not in o]
                check("알림 · 휴장일: 바뀐 줄은 안내 문구뿐", len([x for x in o if x not in n]) == 2 and any("정기 휴장일" in x for x in diff))
                print("    종전:", [x for x in o if x.startswith("SEND")][0][:170], "\n    새  :", [x for x in n if x.startswith("SEND")][0][:170])
            else:
                check(f"{step} · {ses}: 로그가 종전과 같다({len(n)}줄)", o == n)
    for ses in ("20261224", "20261225"):
        for f, sqls in (("us_analyst.db", A_SQL), ("us_options.db", O_SQL)):
            for t, q in sqls.items():
                x, y = (digest(dirs[ses, tag] / f, q) for tag in ("old", "new"))
                check(f"{ses} {t} {x[0]:,}행: 종전 = 새 코드", x == y)
    got = [rows(dirs["20261224", "new"] / f, q)[0][0] for f, q in (
        ("us_analyst.db", "SELECT COUNT(DISTINCT symbol) FROM eps_snapshot WHERE date='20261224'"), ("us_options.db", "SELECT COUNT(DISTINCT symbol) FROM option_daily WHERE date='20261224'"),
        ("us_analyst.db", "SELECT COUNT(DISTINCT symbol) FROM rating_changes WHERE firm='FAKE'"))]
    print(f"  12-24 에 실제로 받은 종목(새 코드): 추정치 {got[0]} · 옵션 {got[1]} · 등급 이력 {got[2]}")
    check("검사가 공허하지 않다(셋 다 실제로 적재)", min(got) > 0)
    check("정본 점수 무변경", before == digest(a.trim, "SELECT model,date,COUNT(*),SUM(rank) FROM score_daily GROUP BY 1,2"))


def part_d(a):
    src = a.work / "d_src"
    small_side(a.data, src)
    clone(a.trim, src / "us_ohlcv.db")
    con = sqlite3.connect(src / "us_ohlcv.db")
    con.execute("DELETE FROM daily_ohlcv WHERE date>='20261222' AND NOT (date='20261222' AND symbol IN (SELECT symbol FROM daily_ohlcv WHERE date='20261222' ORDER BY symbol LIMIT 110))")
    con.execute("DELETE FROM score_daily WHERE date>='20261222'")
    con.commit()
    con.close()
    for f, sqls in (("us_market.db", ["DELETE FROM market_daily WHERE date>='20261222' AND series<>'USDKRW'"]),
                    ("us_analyst.db", ["DELETE FROM eps_snapshot WHERE date>='20261222'", "DELETE FROM run_log WHERE date>='20261222'"]),
                    ("us_options.db", [f"DELETE FROM {t} WHERE date>='20261222'" for t in ("option_daily", "option_term", "snapshot_log")])):
        con = sqlite3.connect(src / f)
        for q in sqls:
            con.execute(q)
        con.commit()
        con.close()
    dirs = {}
    for tag in ("old", "new"):
        w = dirs[tag] = a.work / f"d_{tag}"
        small_side(src, w)
        os.link(src / "us_ohlcv.db", w / "us_ohlcv.db")
        for f in ("us_seed.db", "us_fundamentals.db", "us_shortvol.db"):
            os.link(a.data / f, w / f)
    for step in ("options", "analyst", "notify"):
        o, n = outputs([start(a.old if t == "old" else a.new, dirs[t], "20261222", DRIVE[step], a.fake) for t in ("old", "new")])
        for tag, x in (("종전", o), ("새  ", n)):
            print(f"    [{step}] {tag}:", " / ".join(y.strip()[:210] for y in x.splitlines() if any(k in y for k in ("생략", "미수신", "💾", "SEND"))))
    q = "SELECT COUNT(DISTINCT symbol) FROM {} WHERE date='20261222'"
    got = {t: (rows(dirs[t] / "us_analyst.db", q.format("eps_snapshot"))[0][0], rows(dirs[t] / "us_options.db", q.format("option_daily"))[0][0]) for t in dirs}
    print(f"  12-22 세션 (추정치, 옵션) 종목 수: 종전 {got['old']} · 새 {got['new']}")
    check("종전은 0 · 새 코드는 받는다", got["old"] == (0, 0) and got["new"][0] > 500 and got["new"][1] >= 60)
    for f, t in (("us_analyst.db", "eps_snapshot"), ("us_options.db", "option_daily"), ("us_options.db", "option_term")):
        s = f"SELECT * FROM {t} WHERE date<>'20261222' ORDER BY 1,2,3"
        check(f"{t}: 다른 날짜 행은 그대로", digest(src / f, s) == digest(dirs["new"] / f, s))


def main():
    ap = argparse.ArgumentParser()
    for k in ("data", "old", "new", "work"):
        ap.add_argument(f"--{k}", type=lambda s: Path(s).resolve(), required=True)
    ap.add_argument("--part", choices="TABCD", required=True)
    a = ap.parse_args()
    a.trim = a.work / "trim.db"
    a.work.mkdir(parents=True, exist_ok=True)
    if a.part == "T":
        a.trim.unlink(missing_ok=True)
    a.work = a.work / a.part
    if a.work.exists():
        shutil.rmtree(a.work)   # 이 스크립트가 만든 사본 폴더
    a.fake = a.work / "fake"
    (a.fake / "yfinance").mkdir(parents=True)
    (a.fake / "yfinance" / "__init__.py").write_text(FAKE, encoding="utf-8")
    print(f"== {a.part}")
    {"T": part_t, "A": part_a, "B": part_b, "C": part_c, "D": part_d}[a.part](a)
    print("✅ 통과" if not FAILS else f"❌ 실패 {len(FAILS)}: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
