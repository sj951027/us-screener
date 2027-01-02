"""야후 등급 이력의 끝을 소수 종목으로 확인한다(읽기 전용 · 저장 없음 · 접속 주소는 고정하지 않는다).

`python probe_yahoo.py AAPL MSFT AMZN NVDA` — 종목은 5개까지. 빈 응답이나 예외가 한 번이라도 나오면 거기서 멈춘다.
"""
import datetime as dt
import socket
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
MAX_SYMBOLS = 5


def main(symbols):
    if not 1 <= len(symbols) <= MAX_SYMBOLS:
        sys.exit(f"종목은 1~{MAX_SYMBOLS}개")
    import pandas as pd
    import yfinance as yf
    print(f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M:%S} UTC · yfinance {yf.__version__} · pandas {pd.__version__}")
    for h in ("query1", "query2"):
        print(f"  {h} DNS(IPv4):", " ".join(sorted({a[4][0] for a in socket.getaddrinfo(h + '.finance.yahoo.com', 443, socket.AF_INET)})))
    for s in symbols:
        try:
            df = yf.Ticker(s).upgrades_downgrades
        except Exception as e:
            sys.exit(f"  {s}: 예외 {type(e).__name__}: {str(e)[:200]} — 중단")
        if df is None or not len(df):
            sys.exit(f"  {s}: 빈 응답 — 중단")
        ts = df.index.astype(str).str[:19]
        print(f"  {s}: {len(df)}건 · 최신 {ts.max()} · 2026-11-12 20시 뒤 {(ts > '2026-11-12 20:00:00').sum()}건 · 2026-12-09 20시 뒤 {(ts > '2026-12-09 20:00:00').sum()}건")
        if s == symbols[0]:
            print(f"    index {df.index.name}({df.index.dtype}) · 열 {list(df.columns)}")
        time.sleep(1)


if __name__ == "__main__":
    main(sys.argv[1:])
