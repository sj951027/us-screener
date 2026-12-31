# -*- coding: utf-8 -*-
"""v57 · v58 을 정본 사본에서 종전 코드와 견준다. 가짜 야후 = 정본에 저장된 봉을 그대로 돌려준다(빈 봉만 채워 줌). 네트워크 0 · 정본은 읽기만.
사용: python research/verify_v58_20261231.py <정본 us-screener-data> [종전 커밋, 기본 a48dc7e]
 ① 시세 수집 main(): 표 전부 같고, 다른 것은 안쪽 빈 봉 종목의 재수집분(+그 기록)뿐인가   ② 추정치 수집 run(): us_analyst.db 는 같고 us_ohlcv.db 는 업종 두 표만 다른가
 ③ 점수 계산 main(): 빈 봉 · 업종을 채우기 전에는 두 코드의 점수 · CSV 가 같은가, 채운 뒤에는 무엇이 달라지나"""
import contextlib
import datetime as dt
import hashlib
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import types
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSION, NOW = "20261229", "2026-12-30T08:18:00"
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def small(src, dst):
    """시세 최근 420일 · 종목 약 900개(지수 구성 + 안쪽 빈 봉 + 상위 순위)만 담은 사본. 마지막 세션의 봉과 점수는 빼서 '오늘 실행'을 재현한다."""
    dst.mkdir(parents=True)
    for n in ("us_seed.db", "us_market.db", "us_analyst.db"):
        shutil.copyfile(src / n, dst / n)
    c = sqlite3.connect(dst / "us_ohlcv.db")
    c.execute("ATTACH DATABASE ? AS s", ((src / "us_ohlcv.db").as_posix(),))
    c.execute("ATTACH DATABASE ? AS e", ((src / "us_seed.db").as_posix(),))
    c.execute("CREATE TEMP TABLE pick AS SELECT DISTINCT replace(symbol,'.','-') symbol FROM e.index_membership WHERE date=(SELECT MAX(date) FROM e.index_membership) "
              "UNION SELECT symbol FROM s.score_daily WHERE model='us_mus_v0' AND date=? AND rank<=500 "
              "UNION SELECT symbol FROM s.score_daily WHERE model='us_mus_v0' AND date=? AND industry IS NULL "
              "UNION SELECT symbol FROM s.score_daily WHERE model='us_mus_v1_ind' AND date=? "
              "UNION VALUES ('SCE-PM'),('SCE-PN'),('AHL-PE'),('CASK'),('EMBJ'),('NCT')", (SESSION,) * 3)
    for t, sql in c.execute("SELECT name, sql FROM s.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        c.execute(sql)
        cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
        w = [f"date>='20251101'"] if t == "daily_ohlcv" else ["date>='20261101'"] if t == "score_daily" else ["settlement_date>='20261101'"] if t == "short_interest" else []
        if "symbol" in cols:
            w.append("symbol IN (SELECT symbol FROM pick)")
        c.execute(f"INSERT INTO main.{t} SELECT * FROM s.{t}" + (" WHERE " + " AND ".join(w) if w else ""))
    c.execute("CREATE INDEX i1 ON daily_ohlcv(date)")
    c.execute("CREATE TABLE full_px AS SELECT * FROM daily_ohlcv")            # 가짜 야후의 원본
    c.execute("CREATE INDEX i2 ON full_px(symbol, date)")
    c.execute("DELETE FROM daily_ohlcv WHERE date>=?", (SESSION,))
    c.execute("DELETE FROM score_daily WHERE date>=?", (SESSION,))
    c.commit()
    c.close()


def load(folder):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(folder))


def digest(db, skip=()):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = {}
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        if t not in skip:
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})") if r[1] not in ("queued_at", "first_seen_utc", "checked_utc", "started_utc", "seconds", "sealed_utc", "seen_utc")]
            rows = c.execute(f"SELECT {','.join(cols)} FROM {t} ORDER BY {','.join(cols)}").fetchall()
            out[t] = (len(rows), hashlib.sha256(repr(rows).encode()).hexdigest()[:12])
    c.close()
    return out


def job(args):
    code, data, tag = args
    load(code)
    ge = Path(data) / "env"
    ge.write_text("")
    os.environ.update(US_DATA_DIR=data, US_SESSION_DATE=SESSION, US_SETTLED_DATE=SESSION, GITHUB_ENV=str(ge), US_SEED_DB=str(Path(data) / "us_seed.db"))
    os.environ.pop("GITHUB_ACTIONS", None)
    import pandas as pd
    from unittest.mock import patch
    import us_analyst_collector as A
    import us_ohlcv_collector as O
    import us_page_data as P
    ohlcv, log = Path(data) / "us_ohlcv.db", {}
    src = sqlite3.connect(f"file:{ohlcv}?mode=ro", uri=True)
    pick = {s for (s,) in src.execute("SELECT DISTINCT symbol FROM full_px")}
    days = [d for (d,) in src.execute("SELECT date FROM full_px WHERE symbol='AAPL' ORDER BY date")]
    P.HERE, P.OUT, P.HISTORY_OUT = Path(data), Path(data) / "docs/data/us_latest.csv", Path(data) / "docs/data/h.json"
    P.OUT.parent.mkdir(parents=True)

    def fetch(symbols, start=None, period=None, actions=False):
        lo = days[-5] if period else start.replace("-", "")
        out = {}
        for s in symbols:
            rows = {r[0]: r[1:] for r in src.execute("SELECT date, open, high, low, close, adj_close, volume FROM full_px WHERE symbol=? AND date>=? ORDER BY date", (s, lo))}
            if not period and s in ("SCE-PM", "SCE-PN", "CASK", "EMBJ"):       # 야후가 이제는 빈 봉을 준다(직전 봉으로 지어낸 값)
                prev = None
                for d in days:
                    if d in rows:
                        prev = rows[d]
                    elif prev and lo <= d < days[-6]:
                        rows[d] = prev
            f = pd.DataFrame.from_dict(dict(sorted(rows.items())), orient="index", columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"], dtype=float)
            f.index = pd.to_datetime(f.index)
            f["Dividends"] = f["Stock Splits"] = 0.0
            out[s] = f
        return pd.concat(out, axis=1)

    def run(name, fn):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            fn()
        log[name] = [x for x in buf.getvalue().splitlines() if not x.startswith(("  ↻", "[환경]"))]
    real_load = O.load_symbols
    if tag == "대조":                                   # 새 코드에서 빈 봉 등록만 끈 것 — 종전과 완전히 같아야 한다
        O.register_holes = lambda *a, **k: {}
    with patch.multiple(O, fetch_chunk=fetch, SLEEP_BETWEEN=0, load_symbols=lambda: [s for s in real_load() if s in pick], runtime_banner=lambda: None), \
            patch.dict(sys.modules, yfinance=types.SimpleNamespace(__version__="fake")), patch.object(sys, "argv", ["x"]):
        run("시세", O.main)
    a = digest(ohlcv, ("full_px",))
    run("점수", P.main)
    scores = sqlite3.connect(ohlcv).execute("SELECT model, symbol, rank, round(score,6), industry FROM score_daily WHERE date=? ORDER BY 1,3", (SESSION,)).fetchall()
    csv = P.OUT.read_text(encoding="utf-8-sig")
    per = ["0q", "+1q", "0y", "+1y"]
    trend = pd.DataFrame({"current": 1.0, "7daysAgo": 1.0, "30daysAgo": 1.0, "60daysAgo": 1.0, "90daysAgo": 1.0}, index=per)
    ud = pd.DataFrame({"Firm": ["F"]}, index=pd.to_datetime([dt.datetime.utcnow() - dt.timedelta(days=1)]).floor("D"))
    mid = {"INSW", "PAA", "MPLX", "ET", "WES", "CQP", "DKL"} | {s for (s,) in src.execute("SELECT symbol FROM sector_cache")}   # 뒤의 것은 확인 종목용

    class Ticker:
        def __init__(self, s):
            self.s, self.eps_trend, self.eps_revisions, self.earnings_estimate, self.upgrades_downgrades = s, trend, None, None, ud

        @property
        def info(self):
            return {"maxAge": 86400, **({"sector": "Energy", "industry": "Oil & Gas Midstream"} if self.s in mid else {})}
    with patch.object(A, "PAUSE_SEC", 0), patch.dict(sys.modules, yfinance=types.SimpleNamespace(Ticker=Ticker)):
        run("추정치", A.run)
    src.close()
    return tag, a, scores, csv, digest(Path(data) / "us_analyst.db"), digest(ohlcv, ("full_px",)), log, ge.read_text()


def main():
    src, base = Path(sys.argv[1]).resolve(), (sys.argv[2:] or ["a48dc7e"])[0]
    work = Path(tempfile.mkdtemp(prefix="v58_"))
    try:
        old = work / "old"
        old.mkdir()
        for f in subprocess.run(["git", "-C", str(ROOT), "ls-tree", "--name-only", base], capture_output=True, text=True).stdout.split():
            if f.startswith("us_") and f.endswith(".py"):
                (old / f).write_bytes(subprocess.run(["git", "-C", str(ROOT), "show", f"{base}:{f}"], capture_output=True).stdout)
        small(src, work / "d_old")
        shutil.copytree(work / "d_old", work / "d_new")
        shutil.copytree(work / "d_old", work / "d_ctl")
        with ProcessPoolExecutor(3) as ex:
            A, B, C = ex.map(job, [(str(old), str(work / "d_old"), "종전"), (str(ROOT), str(work / "d_new"), "새"), (str(ROOT), str(work / "d_ctl"), "대조")])
        d = lambda x, y: {t: (x.get(t), y.get(t)) for t in sorted(set(x) | set(y)) if x.get(t) != y.get(t)}
        extra = {t: v for t, v in d(A[5], C[5]).items() if t not in ("sector_cache", "sector_asked")}
        ok = not d(A[1], C[1]) and A[2] == C[2] and A[3] == C[3] and not d(A[4], C[4]) and not extra
        print("⓪ 0-diff(빈 봉 등록만 끈 새 코드 대 종전): 시세 표 전부 · 점수 · CSV · us_analyst.db · 업종 두 표를 뺀 us_ohlcv.db", "→ 모두 같음" if ok else f"→ 다름! {d(A[1], C[1])} {extra}")
        print("① 시세 수집 뒤 us_ohlcv.db 에서 다른 표:", d(A[1], B[1]) or "없음")
        c = {k: sqlite3.connect(work / k / "us_ohlcv.db") for k in ("d_old", "d_new")}
        px = {k: set(v.execute("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv")) for k, v in c.items()}
        print("   종전에만 있는 봉", len(px["d_old"] - px["d_new"]), "· 새 코드에만 있는 봉", sorted((s, x) for s, x, *_ in px["d_new"] - px["d_old"])[:20])
        for x in B[6]["시세"]:
            if "안쪽" in x or "최신일" in x or "증분 완료" in x or "::" in x:
                print("   새 로그:", x)
        same = [s for s in A[2] if s in set(B[2])]
        print(f"② 점수 {SESSION}: 종전 {len(A[2])}행 · 새 {len(B[2])}행 · 똑같은 행 {len(same)}", "· 새로 든 종목", sorted({s[1] for s in B[2]} - {s[1] for s in A[2]}))
        r = [{s: k for m, s, k, *_ in X[2] if m == "us_mus_v0"} for X in (A, B)]
        move = sorted(((abs(r[0][s] - r[1][s]), s, r[0][s], r[1][s]) for s in r[0] if s in r[1] and r[0][s] != r[1][s]), reverse=True)
        print(f"   us_mus_v0 순위가 달라진 종목 {len(move)}/{len(r[0])} · 큰 순(폭, 종목, 전, 후)", move[:6], "· 상위 50 교체", len({s for s in r[0] if r[0][s] <= 50} - {s for s in r[1] if r[1][s] <= 50}))
        print("③ 추정치 수집 뒤 us_analyst.db 에서 다른 표:", d(A[4], B[4]) or "없음", "· us_ohlcv.db 에서 새로 달라진 표:", {t: v for t, v in d(A[5], B[5]).items() if t not in d(A[1], B[1]) or t.startswith("sector")})
        for x in B[6]["추정치"]:
            if "업종" in x or "추정치 변화" in x or "::" in x:
                print("   새 로그:", x)
        print("   GITHUB_ENV 종전", repr(A[7]), "· 새", repr(B[7]))
        for v in c.values():
            v.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
