"""
opt_evening_checks_20261223.py — 이슈 #11 안 1(옵션 저녁 분리 수집) 설계에 쓸 숫자. 정본 사본 조회만(읽기 전용 · 네트워크 0).

  ① 저녁에 대상을 고르면(그날 시세·점수가 아직 없어 하루 전 자료) 새벽 대상과 몇 종목이 다른가
  ② 지금 저장하는 '근월 2개 만기'가 30일·60일을 사이에 끼우는 종목이 얼마나 되나(고정 만기 IV 보간이 되는가)
  ③ 최근 수집 속도와 세션별 실질 IV 채움(0.08 이상)

사용: python research/opt_evening_checks_20261223.py --data <DB 폴더>
"""
import argparse
import sqlite3
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TOP_N = 1000      # 워크플로의 --max-symbols
N_DAYS = 20       # ① 최근 몇 거래일을 볼지
IV_REAL = 0.08    # 이슈 #11 의 '실질 채움' 기준


def ro(path):
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


def universe(con, td, cnt, last):
    """us_options_collector.pick_universe 와 같은 규칙을 '최신 거래일 = last' 인 시점으로 되돌려 계산. (모델 종목, 유동성 상위) 집합."""
    from us_calendar import baseline
    from us_price_repair import MIN_COVERAGE
    k = td.index(last)
    rank_day = next(d for d in reversed(td[:k + 1]) if cnt[d] >= MIN_COVERAGE * baseline(cnt, d))
    j = td.index(rank_day)
    d20 = td[max(0, j - 19): j + 1]
    top = {r[0] for r in con.execute(f"""SELECT symbol FROM daily_ohlcv WHERE date IN ({",".join("?" * len(d20))}) GROUP BY symbol
        HAVING MAX(CASE WHEN date=? THEN close END) >= 5 ORDER BY AVG(close * volume) DESC LIMIT ?""", (*d20, rank_day, TOP_N))}
    models = {r[0] for r in con.execute("""SELECT DISTINCT symbol FROM score_daily WHERE date=?
        AND ((model='us_mus_v0' AND rank<=50) OR model='us_rvdtc_a')""", (last,))}
    return models, top


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    d = Path(ap.parse_args().data)
    from us_calendar import index_dates_for, trading_dates
    con = ro(d / "us_ohlcv.db")
    td, cnt = trading_dates(con, index_dates=index_dates_for(d / "us_ohlcv.db"))
    print(f"정본 최신 거래일 {td[-1]}")

    print(f"\n① 저녁 대상(하루 전 자료) vs 새벽 대상(그날 자료) — 최근 {N_DAYS}거래일")
    print("  세션 | 새벽 대상 | 저녁 대상에 없는 종목 | 그중 모델 종목 | 저녁에만 있는 종목")
    miss, miss_m, sizes = [], [], []
    prev = universe(con, td, cnt, td[-N_DAYS - 1])
    for s in td[-N_DAYS:]:
        cur = universe(con, td, cnt, s)
        dawn, eve = cur[0] | cur[1], prev[0] | prev[1]
        miss.append(len(dawn - eve))
        miss_m.append(len(cur[0] - eve))
        sizes.append(len(dawn))
        print(f"  {s} | {len(dawn)} | {len(dawn - eve)} | {len(cur[0] - eve)} | {len(eve - dawn)}")
        prev = cur
    print(f"  중앙: 대상 {st.median(sizes):.0f} · 저녁에 없는 종목 {st.median(miss):.1f}(최대 {max(miss)}) · 모델 종목 {st.median(miss_m):.1f}(최대 {max(miss_m)}, 합 {sum(miss_m)})")
    con.close()

    o = ro(d / "us_options.db")
    days = [r[0] for r in o.execute("SELECT DISTINCT date FROM option_daily ORDER BY date")][-N_DAYS:]
    print(f"\n② 저장된 만기(최대 2개)가 목표 만기를 사이에 끼우는 (종목·세션) 비율 — 최근 {len(days)}세션")
    g = {}
    for s, sym, dte in o.execute(f"SELECT date, symbol, dte FROM option_daily WHERE date IN ({','.join('?' * len(days))})", days):
        g.setdefault((s, sym), []).append(dte)
    n = len(g)
    print(f"  (종목·세션) {n:,} · 만기 1개뿐 {sum(len(v) == 1 for v in g.values()) / n:.1%}")
    for t in (30, 60):
        print(f"  {t}일을 끼움: {sum(min(v) <= t <= max(v) for v in g.values()) / n:.1%}")
    print(f"  먼 만기의 남은 일수 — 중앙 {st.median(max(v) for v in g.values()):.0f}일")

    print("\n③ 최근 세션별 수집 속도 · 실질 IV")
    print("  세션 | 대상 | 받음 | 빈 체인 | 초 | 시작(UTC) | 행 | 풋 IV≥0.08 | 풋 IV 있음 | OI 합 0")
    for r in o.execute(f"""SELECT l.date, l.planned, l.done, l.empty, l.seconds, l.started_utc, COUNT(d.symbol),
            AVG(CASE WHEN d.atm_iv_put >= {IV_REAL} THEN 1.0 ELSE 0 END), AVG(CASE WHEN d.atm_iv_put IS NOT NULL THEN 1.0 ELSE 0 END),
            AVG(CASE WHEN d.call_oi = 0 AND d.put_oi = 0 THEN 1.0 ELSE 0 END)
            FROM snapshot_log l LEFT JOIN option_daily d ON d.date = l.date GROUP BY l.date ORDER BY l.date DESC LIMIT 10"""):
        print(f"  {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]:.0f} | {r[5]} | {r[6]} | {r[7]:.0%} | {r[8]:.0%} | {r[9]:.0%}")


if __name__ == "__main__":
    main()
