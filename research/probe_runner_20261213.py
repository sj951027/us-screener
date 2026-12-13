"""러너 시험용 보조 스크립트 (2026-12-13) — `.github/workflows/probe-runner.yml` 이 부른다.

실제 수집(collect-data.yml)과 따로, 러너에서 실제 야후를 상대로 두 가지를 미리 본다.
  ① 옵션 '2차 수집'(v30)이 앞머리 결손을 회복하는지  ② 러너가 받는 등급 변경 자료가 어디서 끊기는지(이슈 #3)
이 스크립트가 고치는 DB 는 러너가 내려받은 **버리는 사본**뿐이다(워크플로가 정본을 올리지 않는다).
사본이 아닌 곳에서 실수로 돌리지 않게, 지우는 명령은 --throwaway-copy 를 붙여야만 동작한다.

사용:
    python research/probe_runner_20261213.py session                      # 사본의 시세 최신 거래일(YYYYMMDD)
    python research/probe_runner_20261213.py reset 20261211 --throwaway-copy   # 그 세션의 옵션 행을 사본에서 지우고 지우기 전 상태를 찍는다
    python research/probe_runner_20261213.py summary 20261211             # 옵션 수집 뒤: 이번 실행이 받은 종목 수·앞머리 보유 수
    python research/probe_runner_20261213.py ratings                      # 등급 변경 자료: 접속 주소·종목별 건수·최신 이벤트
"""
import argparse
import datetime as dt
import os
import socket
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (ROOT / ".." / "us-screener-data"))
HEAD_SIZES = (50, 250)            # 앞머리: 관측 모델 종목 수(50) · 정본 조회에서 결손이 몰려 있던 범위(많은 날 220~305종목)
RATING_SYMBOLS = ("NVDA", "TSLA", "AMZN", "HD", "GOOGL", "AAPL")   # 12-13 한국 조회와 같은 종목(대조용)
RATING_CUTOFF = "2026-11-12 23:59:59"                              # 러너 수신분이 끊긴 지점(정본 MAX(ts) = 2026-11-12T19:53:12)
YAHOO_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
PAUSE_SEC = 1.2


def _ro(name):
    return sqlite3.connect(f"file:{(DATA_DIR / name).as_posix()}?mode=ro", uri=True)


def universe():
    """옵션 수집기와 같은 대상·같은 순서(관측 모델 → 유동성)."""
    from us_options_collector import pick_universe
    con = _ro("us_ohlcv.db")
    try:
        return pick_universe(con, 1000)
    finally:
        con.close()


def head_report(day):
    uni, last = universe()
    con = _ro("us_options.db")
    got = {s for (s,) in con.execute("SELECT DISTINCT symbol FROM option_daily WHERE date=?", (day,))}
    con.close()
    parts = [f"대상 {len(uni)}", f"받은 종목 {sum(1 for s in uni if s in got)}"]
    parts += [f"앞 {k}종목 중 {sum(1 for s in uni[:k] if s in got)}" for k in HEAD_SIZES]
    missing = [i for i, s in enumerate(uni) if s not in got]
    run = 0
    for i in range(len(uni)):          # 맨 앞에서부터 이어진 결손 길이
        if uni[i] in got:
            break
        run += 1
    return " · ".join(parts) + f" · 맨 앞 연속 결손 {run} · 못 받은 종목 {len(missing)}", last


def cmd_session(_a):
    _uni, last = universe()
    print(last or "")


def cmd_reset(a):
    if not a.throwaway_copy:
        print("--throwaway-copy 없이는 지우지 않는다(정본을 건드리지 않기 위한 가드).")
        return 2
    before, last = head_report(a.date)
    print(f"[지우기 전] {a.date} (시세 최신 {last}) — {before}")
    con = sqlite3.connect(DATA_DIR / "us_options.db")
    n = con.execute("DELETE FROM option_daily WHERE date=?", (a.date,)).rowcount
    con.execute("DELETE FROM snapshot_log WHERE date=?", (a.date,))
    con.commit()
    con.close()
    print(f"[사본에서 삭제] option_daily {n:,}행 · snapshot_log 1행 — 이번 실행이 받은 것만 남게 한다(이 사본은 올리지 않는다)")
    return 0


def cmd_summary(a):
    after, _last = head_report(a.date)
    print(f"[이번 실행 결과] {a.date} — {after}")
    con = _ro("us_options.db")
    print("  snapshot_log:", con.execute("SELECT date, planned, done, fail, round(seconds), cut, empty FROM snapshot_log WHERE date=?", (a.date,)).fetchall())
    con.close()
    return 0


def cmd_ratings(_a):
    import yfinance as yf
    print("yfinance", getattr(yf, "__version__", "?"), "· 조회 시각(UTC)", dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    for host in YAHOO_HOSTS:
        try:
            print(f"  {host} →", sorted({x[4][0] for x in socket.getaddrinfo(host, 443)}))
        except Exception as e:   # 주소 조회 실패는 시험을 멈추지 않는다
            print(f"  {host} → 조회 실패({type(e).__name__})")
    print("종목 | 건수 | 최신 이벤트 | 11-12 이후 건수   (12-13 한국 조회: NVDA 989·12-11 / TSLA 986·12-11 / AMZN 990·12-08 / HD 581·12-04 / GOOGL 998·12-11 / AAPL 971·11-11)")
    for sym in RATING_SYMBOLS:
        try:
            df = yf.Ticker(sym).upgrades_downgrades
            if df is None or not len(df):
                print(f"  {sym} | 빈 응답")
            else:
                s = df.index.to_series().astype(str)
                print(f"  {sym} | {len(df)} | {s.max()[:19]} | {int((s > RATING_CUTOFF).sum())}")
        except Exception as e:
            print(f"  {sym} | 예외 {type(e).__name__}: {str(e)[:120]}")
        time.sleep(PAUSE_SEC)
    return 0


def main():
    ap = argparse.ArgumentParser(description="러너 시험용 보조(버리는 사본 전용)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("session").set_defaults(fn=cmd_session)
    p = sub.add_parser("reset")
    p.add_argument("date")
    p.add_argument("--throwaway-copy", action="store_true")
    p.set_defaults(fn=cmd_reset)
    p = sub.add_parser("summary")
    p.add_argument("date")
    p.set_defaults(fn=cmd_summary)
    sub.add_parser("ratings").set_defaults(fn=cmd_ratings)
    a = ap.parse_args()
    sys.exit(a.fn(a) or 0)


if __name__ == "__main__":
    main()
