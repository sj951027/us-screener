# -*- coding: utf-8 -*-
"""
us_options_collector.py — 옵션 체인 요약 스냅샷 → us_options.db `option_daily`
==============================================================================
[2026-08-30 신설 · 데이터 확장 4차] 옵션 시장 지표(풋/콜 · ATM 내재변동성 · 스큐)는
'큰돈의 방향 베팅' 전조 후보 재료다. 관측 전용 — 점수 미투입, 검증은 PREREGISTER 후.

왜 지금부터: 옵션 데이터는 **과거 이력을 무료로 소급할 수 없다** — 오늘부터 쌓아야
  1년 뒤에나 시험 가능(2026-08-30 결정, 사용자 승인). 원본 체인이 아니라 요약
  지표만 저장(하루 ~1,000행 · 행당 ~100B → 연 ~10MB 수준, 용량 부담 미미).

무엇을: 유동성 상위 N(기본 500, 가드 close≥$5) ∪ 관측 모델 종목(us_mus_v0 top50 ·
  us_rvdtc_a 풀)의 근월 1~2개 만기(5≤DTE≤75)에 대해
  call/put OI·거래량, ATM IV(콜·풋), 스큐(0.9×현물가 풋 IV − ATM 풋 IV).

정직성·한계(문서화):
  - PIT 은 스냅샷 시각 기준(재작성 없음). 단 **OI 는 전 거래일 마감분**(OCC 익일
    아침 갱신)이고 **IV 는 마감후 호가 기반이라 잡음** — 지표는 절대값이 아니라
    횡단면 랭킹용으로만 쓸 것.
  - 커버리지가 유동성 상위 편중 — 전 유니버스 팩터가 아니라 top 풀 대상 틸트 재료.

무게 관리: 휴장일 가드(us_ohlcv 최신일 ≠ 오늘 ET → 생략, --force 무시) ·
  심볼당 비치명(실패 집계만) · 시간예산(기본 35분). **스냅샷은 소급 불가라 예산에
  잘린 꼬리는 그 날짜분이 영구 결손이다** — 같은 날 재실행만 이어받고(PK REPLACE),
  다음 날은 다른 날짜다. 만성 결손 방지: 매 실행 snapshot_log 에 실측 속도를 남기고
  다음 실행이 그 속도로 계획을 예산 안에 자동 축소(모델 종목 우선이라 안 잘림) —
  잘리는 일이 반복되지 않고, 커버리지는 '유동성 상위 일관 프리픽스'로 유지된다.
  v33: 같은 세션을 다시 돌릴 때 그 세션 스냅샷이 이미 완주율 COMPLETE_MIN 이상이면 건너뛴다(나중 시각 호가로 덮이지 않게).
  미만이면 종전처럼 전 종목을 다시 받아 덮는다. --force 는 이 가드도 무시한다.
  v34: 받기 시작한 시각(UTC)을 snapshot_log.started_utc 에 남긴다 — 수집 시각대가 세 번 바뀌었는데 DB 에 구분이 없었다(이슈 #5).
  v36: 예외로 통째 실패하거나 완주율이 COMPLETE_MIN 미만인 실행은 종료 코드 0 은 그대로 두고 `::error::` 한 줄과
  SOFT_FAIL_OPTIONS(워크플로 실패 알림)를 남긴다 — 정상 생략(휴장일 가드·같은 세션 건너뛰기)은 해당 없음(이슈 #13).

사용:
    python us_options_collector.py               # 가드 하에 스냅샷
    python us_options_collector.py --force       # 휴장일 가드 · 같은 세션 건너뛰기 무시
    python us_options_collector.py --max-symbols 200
    python us_options_collector.py --self-test   # 오프라인 검증(네트워크 0)
"""
import argparse
import datetime as dt
import os
import sqlite3
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
DB = DATA_DIR / "us_options.db"
OHLCV_DB = DATA_DIR / "us_ohlcv.db"

TOP_N = 500
DTE_MIN, DTE_MAX = 5, 75
MAX_EXPIRIES = 2
BUDGET_SEC = 2100
SLEEP_SEC = 0.2
EMPTY_RETRY_PAUSE_SEC = 1.0   # v08: 빈 응답 직후 같은 종목을 한 번 더 받기 전 대기(종전 코드의 1.0 을 이름만 붙임)
# v30: 2차 수집(1차에서 못 받은 종목 재시도)에서 연속 이만큼 실패하면 아직 막혀 있는 것으로 보고 그만둔다.
#   근거(정본 실측 10-01~12-11, 44일): 차단과 무관하게 비는 종목(옵션이 원래 없는 종목)은 하루 3~9개뿐이라 20연속 실패는 차단이 이어진다는 뜻.
SECOND_PASS_GIVEUP = 20
# v33: 완주율(받은 종목 / 대상) 기준. 종전 '결손 많음' 경고 줄에 숫자로 박혀 있던 0.8 에 이름을 붙이고, 같은 세션 재실행을 건너뛸지도 이 값으로 정한다.
COMPLETE_MIN = 0.8

DDL = [
    """CREATE TABLE IF NOT EXISTS option_daily (
        date TEXT NOT NULL, symbol TEXT NOT NULL, expiry TEXT NOT NULL,
        dte INTEGER, spot REAL,
        call_oi REAL, put_oi REAL, call_vol REAL, put_vol REAL,
        atm_iv_call REAL, atm_iv_put REAL, skew_iv REAL, n_strikes INTEGER,
        PRIMARY KEY (date, symbol, expiry))""",
    "CREATE INDEX IF NOT EXISTS ix_opt_sym_date ON option_daily(symbol, date)",
    """CREATE TABLE IF NOT EXISTS snapshot_log (
        date TEXT PRIMARY KEY, planned INTEGER, done INTEGER, fail INTEGER,
        seconds REAL, cut INTEGER, empty INTEGER, started_utc TEXT)""",
]
# v08: 기존 DB 의 snapshot_log 에 empty 컬럼 추가(없을 때만) — 8/31~9/4 행은 NULL 로 남김
# v34: started_utc(받기 시작한 시각, UTC 'YYYY-MM-DDTHH:MM:SSZ') 추가 — 그 전 행은 NULL 로 남긴다(지난 시각은 research/collect_times_20261220.csv)
MIGRATIONS = ["ALTER TABLE snapshot_log ADD COLUMN empty INTEGER",
              "ALTER TABLE snapshot_log ADD COLUMN started_utc TEXT"]


def apply_ddl(con):
    for ddl in DDL:
        con.execute(ddl)
    for m in MIGRATIONS:
        try:
            con.execute(m)
        except sqlite3.OperationalError:
            pass  # 이미 있음


def et_today():
    """ET 세션 날짜(YYYYMMDD). 규칙은 us_calendar 한 곳(v17 — v11 의 ET 06시 롤오버)."""
    from us_calendar import session_date
    return session_date()


def utc_stamp():
    """v34: 지금 시각(UTC) 'YYYY-MM-DDTHH:MM:SSZ' — 수집 시각 기록용(us_analyst_collector 도 이 함수를 쓴다)."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _soft_fail(tag):
    """v36(v21 과 같은 패턴): 비치명으로 삼킨 실패를 워크플로 실패 알림에 알린다(GITHUB_ENV 에 SOFT_FAIL_<tag>=1). 로컬 실행에선 아무것도 안 함.
    이 스크립트는 예외를 삼키고 exit 0 으로 끝나 continue-on-error 스텝의 outcome 이 success 였다(실측 2026-11-25: 0/1,002 인데 알림은 '옵션 success')."""
    p = os.environ.get("GITHUB_ENV")
    if p:
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"SOFT_FAIL_{tag}=1\n")


def flag_failure(msg):
    """v36: 옵션 단계의 삼킨 실패 한 건 — 로그에 `::error::` 한 줄 + SOFT_FAIL_OPTIONS. 종료 코드는 건드리지 않는다(관측 전용·비치명)."""
    print(f"::error::❌ {msg}")
    _soft_fail("OPTIONS")


def session_done(con, today8):
    """v33: 그 세션의 스냅샷이 이미 완주율 COMPLETE_MIN 이상으로 들어 있으면 (대상, 받은 종목), 아니면 None.
    같은 세션을 다시 돌리면 option_daily 가 나중 시각의 호가로 덮이고, 둘째 실행이 빈 체인이 많으면 snapshot_log 수치만 나빠졌다(이슈 #4)."""
    row = con.execute("SELECT planned, done FROM snapshot_log WHERE date=?", (today8,)).fetchone()
    if not row or not row[0] or row[1] is None:
        return None
    return (row[0], row[1]) if row[1] / row[0] >= COMPLETE_MIN else None


def write_log(con, today8, planned, r, seconds, started_utc):
    """snapshot_log 한 행(세션당 하나, 다시 받으면 덮는다). v34: 열 이름을 적어 넣는다 — 열이 늘어도 자리 순서에 기대지 않게."""
    con.execute("""INSERT OR REPLACE INTO snapshot_log (date, planned, done, fail, seconds, cut, empty, started_utc)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (today8, planned, r["ok"], r["fail"], seconds, r["cut"], r["empty"], started_utc))


def pick_universe(ohlcv_con, top_n=TOP_N):
    """유동성 상위 top_n(가드 close≥$5) ∪ 관측 모델 종목. 실패 시 빈 리스트(비치명)."""
    # v19: 원시 MAX(date)·DISTINCT date 대신 공용 거래일 — 휴장일 잔행 1행이 '오늘'로 잡혀 휴장 가드를 통과하던 경로 차단
    from us_calendar import baseline, index_dates_for, trading_dates
    from us_price_repair import MIN_COVERAGE
    td, cnt = trading_dates(ohlcv_con, index_dates=index_dates_for(OHLCV_DB))
    if not td:
        return [], None
    last = td[-1]
    # v21: 유동성 순위는 최근 '온전한' 거래일(행수 ≥ 분모의 90%) 기준 — 부분 수집일(16%)엔 당일 봉이 있는 종목(정렬 앞쪽)만
    #   남아 스냅샷 대상이 쏠렸다(소급 불가). 휴장 가드용 last 는 그대로 돌려준다.
    rank_day = next((d for d in reversed(td) if cnt[d] >= MIN_COVERAGE * baseline(cnt, d)), last)
    k = td.index(rank_day)
    d20 = td[max(0, k - 19): k + 1][::-1]
    top = [r[0] for r in ohlcv_con.execute(f"""
        SELECT symbol FROM daily_ohlcv
        WHERE date IN ({",".join("?" * len(d20))})
        GROUP BY symbol
        HAVING MAX(CASE WHEN date=? THEN close END) >= 5
        ORDER BY AVG(close * volume) DESC LIMIT ?""", (*d20, rank_day, top_n))]
    models = [r[0] for r in ohlcv_con.execute("""
        SELECT DISTINCT symbol FROM score_daily s
        WHERE date = (SELECT MAX(date) FROM score_daily WHERE model=s.model)
          AND ((model='us_mus_v0' AND rank<=50) OR model='us_rvdtc_a')""")]
    seen, out = set(), []
    # 시간예산 부분 종료 시에도 관측 모델 종목이 잘리지 않게 모델 먼저(v05 리뷰에서 발견·수정)
    for s in models + top:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out, last


def compute_metrics(spot, calls, puts):
    """체인 DataFrame(strike/openInterest/volume/impliedVolatility) → 요약 dict.
    빈 체인이나 현물가 불량이면 None. IV 는 0.01~5 범위만 신뢰(호가 잡음 방어)."""
    import pandas as pd  # noqa: F401 (호출측 의존 명시)
    if calls is None or puts is None or len(calls) == 0 or len(puts) == 0:
        return None
    if not (spot and spot > 0):
        return None

    def col(df, name):
        return df[name] if name in df.columns else None

    def iv_at(df, target):
        st, iv = col(df, "strike"), col(df, "impliedVolatility")
        if st is None or iv is None or len(df) == 0:
            return None
        j = (st - target).abs().idxmin()
        v = iv.loc[j]
        return float(v) if (v == v and 0.01 < v < 5) else None

    def tot(df, name):
        c = col(df, name)
        return float(c.fillna(0).sum()) if c is not None else 0.0

    atm_c = iv_at(calls, spot)
    atm_p = iv_at(puts, spot)
    otm_p = iv_at(puts, spot * 0.9)
    return {
        "call_oi": tot(calls, "openInterest"), "put_oi": tot(puts, "openInterest"),
        "call_vol": tot(calls, "volume"), "put_vol": tot(puts, "volume"),
        "atm_iv_call": atm_c, "atm_iv_put": atm_p,
        "skew_iv": (otm_p - atm_p) if (otm_p is not None and atm_p is not None) else None,
        "n_strikes": int(len(calls) + len(puts)),
    }


def snapshot_symbol(yf, con, sym, today8):
    """한 심볼의 근월 만기 요약 적재. 성공 만기 수 반환(실패=0, 비치명)."""
    t = yf.Ticker(sym)
    exps = list(t.options or [])
    todo = []
    td = dt.date(int(today8[:4]), int(today8[4:6]), int(today8[6:]))
    for e in exps:
        try:
            ed = dt.date.fromisoformat(e)
        except ValueError:
            continue
        dte = (ed - td).days
        if DTE_MIN <= dte <= DTE_MAX:
            todo.append((e, dte))
        if len(todo) >= MAX_EXPIRIES:
            break
    n = 0
    for e, dte in todo:
        ch = t.option_chain(e)
        hist = t.fast_info
        spot = None
        try:
            spot = float(hist["lastPrice"])
        except Exception:
            pass
        if not spot:
            try:
                spot = float(ch.underlying.get("regularMarketPrice"))
            except Exception:
                continue
        m = compute_metrics(spot, ch.calls, ch.puts)
        if m is None:
            continue
        con.execute("""INSERT OR REPLACE INTO option_daily VALUES
                       (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (today8, sym, e, dte, spot, m["call_oi"], m["put_oi"],
                     m["call_vol"], m["put_vol"], m["atm_iv_call"], m["atm_iv_put"],
                     m["skew_iv"], m["n_strikes"]))
        n += 1
    return n


def plan_capacity(attempted, seconds, budget=BUDGET_SEC, floor=100):
    """직전 실측 처리량 → 오늘 예산 안에서 완주 가능한 심볼 수(10% 마진).
    실측 정보가 없거나 표본이 작으면 None(축소 없음)."""
    if not attempted or not seconds or seconds <= 0 or attempted < 10:
        return None
    return max(floor, int(attempted / seconds * budget * 0.9))


def collect_universe(con, universe, today8, snap, t0):
    """대상 목록을 순서대로 받고(1차), 못 받은 종목을 끝에서 한 번 더 받는다(2차, v30). snap(sym) → 적재한 만기 수.
    왜 2차인가(정본 실측 10-01~12-11): 빈 응답은 흩어져 있지 않고 **수집 시작 직후의 연속 구간**에 몰려 있었다 — 44일 중 28일에
    앞머리 50종목 이상(많은 날 220~305종목)이 비었고 그 뒤는 거의 전부 받았다. 시세·시총 로테이션 직후 야후가 잠깐 막는 동안 시작하기 때문으로 추정.
    목록 맨 앞이 관측 모델 종목과 유동성 최상위라 31일은 모델 종목 50개가 전부 빠졌다. v08 의 '1초 뒤 한 번 더'로는 막힘이 풀리지 않는다.
    돌려주는 dict: ok·fail·empty·cut·again(1차에서 못 받은 수)·tried·recovered·stop2(2차 중단 사유)."""
    ok = fail = empty = cut = 0
    again = []   # 1차에서 못 받은 종목(목록 순서 유지) — (종목, 'empty' | 'fail')
    for i, sym in enumerate(universe):
        if time.time() - t0 > BUDGET_SEC:
            cut = len(universe) - i
            print(f"  ⚠️ 시간예산 {BUDGET_SEC}s 초과 — {cut}심볼 미수집. 스냅샷은 소급"
                  f" 불가라 이 날짜분 꼬리는 영구 결손. 다음 실행 계획이 실측 속도로 자동 축소됨")
            break
        try:
            n = snap(sym)
            if not n:
                # v08 리뷰 M1: yfinance 는 오류 시 예외 대신 빈 만기 목록 () 을 주기도 한다 →
                #   0행이 '성공도 실패도 아닌' 채 무음 결손(실측 8/31 planned 518·done 348·fail 0,
                #   모델 종목 0/50). 1회 재시도 후에도 0이면 empty 로 센다.
                time.sleep(EMPTY_RETRY_PAUSE_SEC)
                n = snap(sym)
            if n:
                ok += 1
            else:
                empty += 1
                again.append((sym, "empty"))
        except Exception:
            fail += 1
            again.append((sym, "fail"))
        if i % 50 == 0:
            con.commit()
        time.sleep(SLEEP_SEC)
    con.commit()
    tried = recovered = streak = 0
    stop2 = ""
    if again and not cut:   # 예산을 다 쓴 날은 2차를 하지 않는다
        t1 = time.time()
        for sym, kind in again:
            if time.time() - t0 > BUDGET_SEC:
                stop2 = "시간 예산"
                break
            if streak >= SECOND_PASS_GIVEUP:
                stop2 = f"연속 {SECOND_PASS_GIVEUP}종목 실패(아직 막혀 있음)"
                break
            tried += 1
            try:
                n = snap(sym)
            except Exception:
                n = 0
            if n:
                recovered += 1
                streak = 0
                ok += 1
                if kind == "empty":
                    empty -= 1
                else:
                    fail -= 1
            else:
                streak += 1
            time.sleep(SLEEP_SEC)
        con.commit()
        print(f"↻ 2차 수집: 1차에서 못 받은 {len(again)}종목 중 {tried}종목 재시도 → {recovered}종목 회복 ({time.time() - t1:.0f}s)"
              + (f" · 중단: {stop2}" if stop2 else ""))
    return {"ok": ok, "fail": fail, "empty": empty, "cut": cut, "again": len(again),
            "tried": tried, "recovered": recovered, "stop2": stop2}


def run(force=False, max_symbols=TOP_N):
    try:
        import yfinance as yf
    except ImportError:
        print("⚠️ yfinance 없음 — 생략(비치명). pip install yfinance")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ocon = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
    universe, last_ohlcv = pick_universe(ocon, max_symbols)
    ocon.close()
    today8 = et_today()
    if not universe:
        print("⚠️ 유니버스 산출 실패(us_ohlcv 없음?) — 생략(비치명)")
        return
    if last_ohlcv != today8 and not force:
        print(f"⏭  옵션 스냅샷 생략 — ohlcv 최신일 {last_ohlcv} ≠ 오늘 ET {today8}"
              f"(휴장일/수집 전). --force 로 무시 가능")
        return
    con = sqlite3.connect(DB)
    apply_ddl(con)
    have = session_done(con, today8)
    if have and not force:   # v33
        print(f"⏭  옵션 스냅샷 {today8} 이미 있음(받은 종목 {have[1]}/{have[0]} = {have[1] / have[0]:.0%} ≥ {COMPLETE_MIN:.0%})"
              f" — 같은 세션 재실행은 건너뜀. --force 로 다시 받기")
        con.close()
        return
    prev = con.execute("""SELECT planned-cut, seconds FROM snapshot_log
                          WHERE date<? ORDER BY date DESC LIMIT 1""", (today8,)).fetchone()
    cap = plan_capacity(prev[0], prev[1]) if prev else None
    if cap and cap < len(universe):
        print(f"  ↘ 직전 실측 속도로 계획 축소 {len(universe)} → {cap}심볼"
              f"(예산 내 완주 우선 · 모델 종목은 목록 앞이라 유지)")
        universe = universe[:cap]
    print(f"▶ 옵션 스냅샷 {today8} — 대상 {len(universe)}심볼"
          f"(유동성 top{max_symbols} ∪ 관측 모델), 만기 {DTE_MIN}~{DTE_MAX}일 최대 {MAX_EXPIRIES}개")
    t0, started = time.time(), utc_stamp()   # v34
    r = collect_universe(con, universe, today8, lambda sym: snapshot_symbol(yf, con, sym, today8), t0)
    ok, fail, empty, cut = r["ok"], r["fail"], r["empty"], r["cut"]
    el = time.time() - t0
    write_log(con, today8, len(universe), r, el, started)
    con.commit()
    if universe and ok / len(universe) < COMPLETE_MIN:
        print(f"⚠️ 옵션 스냅샷 완주율 {ok}/{len(universe)} = {ok/len(universe):.0%} < {COMPLETE_MIN:.0%} "
              f"(빈 체인 {empty}·예외 {fail}) — 이 날짜분은 결손 많음(소급 불가). rate limit 의심")
        flag_failure(f"옵션 스냅샷 {today8} 완주율 {ok}/{len(universe)} = {ok/len(universe):.0%} < {COMPLETE_MIN:.0%} — 이 날짜분 결손(소급 불가)")   # v36
    rows, days = con.execute(
        "SELECT COUNT(*), COUNT(DISTINCT date) FROM option_daily").fetchone()
    print(f"💾 option_daily 오늘 성공 {ok}심볼 · 실패 {fail} · 빈체인 {empty} · 잘림 {cut} · "
          f"누적 {rows:,}행/{days}일 ({el:.0f}s · 시작 {started})")
    print("✅ 옵션 스냅샷 — 관측 전용. OI=전일 마감분, IV=마감후 호가(랭킹용) 한계 유의.")
    con.close()


def self_test():
    global SLEEP_SEC, EMPTY_RETRY_PAUSE_SEC, BUDGET_SEC   # v30: 2차 수집 검사에서 대기·예산을 잠시 바꾼다(끝에 복원)
    import pandas as pd
    print("== self-test (오프라인) ==")
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= cond

    calls = pd.DataFrame({"strike": [90, 100, 110], "openInterest": [10, 20, None],
                          "volume": [1, 2, 3], "impliedVolatility": [0.35, 0.30, 0.28]})
    puts = pd.DataFrame({"strike": [80, 90, 100], "openInterest": [5, 15, 25],
                         "volume": [4, 5, None], "impliedVolatility": [0.45, 0.38, 0.33]})
    m = compute_metrics(100.0, calls, puts)
    check("합계: OI/거래량 (결측=0)", m["call_oi"] == 30 and m["put_oi"] == 45
          and m["call_vol"] == 6 and m["put_vol"] == 9)
    check("ATM IV: 현물가 최근접 행사가", m["atm_iv_call"] == 0.30 and m["atm_iv_put"] == 0.33)
    check("스큐 = IV(0.9S 풋) − IV(ATM 풋)", abs(m["skew_iv"] - (0.38 - 0.33)) < 1e-9)
    bad = pd.DataFrame({"strike": [100], "openInterest": [1], "volume": [1],
                        "impliedVolatility": [9.9]})   # 범위 밖 IV → 불신
    m2 = compute_metrics(100.0, bad, bad)
    check("IV 범위(0.01~5) 밖 → None (스큐도 None)", m2["atm_iv_call"] is None
          and m2["skew_iv"] is None)
    check("빈 체인 → None", compute_metrics(100.0, pd.DataFrame(), puts) is None)
    check("현물가 불량 → None", compute_metrics(0, calls, puts) is None)

    con = sqlite3.connect(":memory:")
    apply_ddl(con)
    row = ("20260830", "TEST", "2026-09-18", 19, 100.0, 30, 45, 6, 9, 0.3, 0.33, 0.05, 6)
    for _ in range(2):
        con.execute("INSERT OR REPLACE INTO option_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
    check("idempotent: PK REPLACE 재적재 후 1행",
          con.execute("SELECT COUNT(*) FROM option_daily").fetchone()[0] == 1)

    check("plan_capacity: 300심볼/1500s → 예산 내 완주 수",
          plan_capacity(300, 1500) == max(100, int(300 / 1500 * BUDGET_SEC * 0.9)))
    check("plan_capacity: 표본 부족/정보 없음 → None",
          plan_capacity(5, 100) is None and plan_capacity(None, None) is None)
    check("plan_capacity: 최저 100 보장", plan_capacity(20, 100000) == 100)
    check("snapshot_log 테이블 생성(empty · started_utc 컬럼 포함)",
          [r[1] for r in con.execute("PRAGMA table_info(snapshot_log)")][-2:] == ["empty", "started_utc"])
    old = sqlite3.connect(":memory:")   # v08 마이그레이션: 구 스키마(6컬럼) DB 에 empty 추가
    old.execute("CREATE TABLE snapshot_log (date TEXT PRIMARY KEY, planned INTEGER, done INTEGER, fail INTEGER, seconds REAL, cut INTEGER)")
    old.execute("INSERT INTO snapshot_log VALUES ('20260831',518,348,0,235.1,0)")
    apply_ddl(old); apply_ddl(old)
    check("v08 마이그레이션: 구 snapshot_log 에 empty 컬럼 추가(재실행 무해)",
          old.execute("SELECT empty FROM snapshot_log").fetchone() == (None,)
          and old.execute("SELECT planned-cut, seconds FROM snapshot_log").fetchone() == (518, 235.1))

    # ── v34: 수집 시각 열 — 기존 행은 그대로(새 열만 NULL), 새 DB 와 열 순서가 같다 ──
    cols_new = [r[1] for r in con.execute("PRAGMA table_info(snapshot_log)")]
    check("v34 마이그레이션: 구 6열 DB 도 새 DB 와 같은 열 순서 · 기존 값 그대로 · started_utc 는 NULL",
          [r[1] for r in old.execute("PRAGMA table_info(snapshot_log)")] == cols_new
          and old.execute("SELECT * FROM snapshot_log").fetchone() == ("20260831", 518, 348, 0, 235.1, 0, None, None))
    v08 = sqlite3.connect(":memory:")   # 지금 정본의 모양(7열)
    v08.execute("CREATE TABLE snapshot_log (date TEXT PRIMARY KEY, planned INTEGER, done INTEGER, fail INTEGER, seconds REAL, cut INTEGER, empty INTEGER)")
    v08.execute("INSERT INTO snapshot_log VALUES ('20261211',1000,774,0,812.4,0,226)")
    apply_ddl(v08); apply_ddl(v08)
    check("v34 마이그레이션: 지금 정본 모양(7열)에 started_utc 추가 · 기존 값 그대로(재실행 무해)",
          v08.execute("SELECT * FROM snapshot_log").fetchall() == [("20261211", 1000, 774, 0, 812.4, 0, 226, None)])
    stamp = utc_stamp()
    check("utc_stamp: 'YYYY-MM-DDTHH:MM:SSZ' 20자", len(stamp) == 20 and stamp[10] == "T" and stamp.endswith("Z"))
    write_log(v08, "20261214", 1000, {"ok": 995, "fail": 0, "cut": 0, "empty": 5}, 906.0, "2026-12-15T08:31:02Z")
    check("write_log: 열 이름으로 적재(started_utc 포함) · 직전 속도 조회(plan_capacity 입력)는 그대로",
          v08.execute("SELECT * FROM snapshot_log WHERE date='20261214'").fetchone() == ("20261214", 1000, 995, 0, 906.0, 0, 5, "2026-12-15T08:31:02Z")
          and v08.execute("SELECT planned-cut, seconds FROM snapshot_log WHERE date<'20261215' ORDER BY date DESC LIMIT 1").fetchone() == (1000, 906.0))

    # ── v33: 같은 세션 재실행 — 이미 완주율 기준 이상이면 건너뛴다 ──
    check(f"session_done: 완주율 {COMPLETE_MIN:.0%} 이상(995/1000)이면 건너뛸 대상", session_done(v08, "20261214") == (1000, 995))
    check("session_done: 완주율 미만(774/1000)은 다시 받는다", session_done(v08, "20261211") is None)
    check("session_done: 그 세션 기록이 없으면 받는다", session_done(v08, "20261215") is None)
    v08.execute("INSERT INTO snapshot_log (date, planned, done) VALUES ('20261216', 1000, 800), ('20261217', 0, 0), ('20261218', 1000, NULL)")
    check("session_done: 경계값(800/1000)은 건너뜀 · 대상 0 · 받은 수 NULL 은 받는다",
          session_done(v08, "20261216") == (1000, 800) and session_done(v08, "20261217") is None and session_done(v08, "20261218") is None)

    # 유니버스: 픽스처 ohlcv/score_daily 로 가드·합집합 확인
    o = sqlite3.connect(":memory:")
    o.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume REAL)")
    o.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT, rank INT)")
    for sym, c, v in [("BIG", 100, 1e7), ("MID", 50, 1e6), ("PENNY", 2, 1e9)]:
        o.execute("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", (sym, "20260828", c, v))
    o.execute("INSERT INTO score_daily VALUES ('us_mus_v0','20260828','MODELPICK',10)")
    uni, last = pick_universe(o, top_n=2)
    check("유니버스: $5 가드로 PENNY 제외 · 모델 종목 합집합",
          "PENNY" not in uni and "MODELPICK" in uni and "BIG" in uni and last == "20260828")

    # ── v30: 1차에서 못 받은 종목을 끝에서 다시 받기 (네트워크 0 — snap 을 스텁으로) ──
    saved = (SLEEP_SEC, EMPTY_RETRY_PAUSE_SEC, BUDGET_SEC)
    SLEEP_SEC = EMPTY_RETRY_PAUSE_SEC = 0
    try:
        syms = [f"S{i:03d}" for i in range(100)]
        mem = sqlite3.connect(":memory:")

        def stub(blocked_calls=0, never=(), raise_first=()):
            st = {"n": 0, "seen": set()}

            def f(sym):
                st["n"] += 1
                if sym in raise_first and sym not in st["seen"]:
                    st["seen"].add(sym)
                    raise RuntimeError("x")
                if sym in never or st["n"] <= blocked_calls:
                    return 0
                return 2
            f.state = st
            return f

        s = stub(blocked_calls=60)   # 처음 60회 호출(= 앞 30종목 × 2회)이 빈 응답 — 시작 직후의 일시 차단
        r = collect_universe(mem, syms, "20261211", s, time.time())
        check("앞머리 30종목 빈 응답 → 2차에서 전부 회복", r["again"] == 30 and r["recovered"] == 30 and r["ok"] == 100 and r["empty"] == 0)
        check("2차는 못 받은 종목만 한 번씩(호출 60+70+30)", s.state["n"] == 160)
        r = collect_universe(mem, syms, "20261211", stub(never={"S010", "S050", "S090"}), time.time())
        check("원래 옵션이 없는 종목 3개 → 2차에서도 빈 채로 남고 나머지는 영향 없음",
              r["again"] == 3 and r["tried"] == 3 and r["recovered"] == 0 and r["ok"] == 97 and r["empty"] == 3 and r["stop2"] == "")
        s = stub(never=set(syms))
        r = collect_universe(mem, syms, "20261211", s, time.time())
        check(f"끝까지 막혀 있으면 2차는 {SECOND_PASS_GIVEUP}종목에서 그만둔다",
              r["ok"] == 0 and r["empty"] == 100 and r["tried"] == SECOND_PASS_GIVEUP and "막혀" in r["stop2"] and s.state["n"] == 200 + SECOND_PASS_GIVEUP)
        r = collect_universe(mem, syms, "20261211", stub(raise_first={"S005", "S006"}), time.time())
        check("1차 예외 2종목도 2차에서 다시 받아 회복(실패 수에서 빠짐)", r["again"] == 2 and r["recovered"] == 2 and r["fail"] == 0 and r["ok"] == 100)
        BUDGET_SEC = -1
        s = stub()
        r = collect_universe(mem, syms, "20261211", s, time.time())
        check("시간 예산을 다 쓴 날은 2차를 하지 않는다", r["cut"] == 100 and r["tried"] == 0 and s.state["n"] == 0)
        BUDGET_SEC = saved[2]
        r = collect_universe(mem, syms, "20261211", stub(), time.time())
        check("전부 받은 날은 2차 없음", r["again"] == 0 and r["tried"] == 0 and r["ok"] == 100)
    finally:
        SLEEP_SEC, EMPTY_RETRY_PAUSE_SEC, BUDGET_SEC = saved

    # ── v36: 삼킨 실패 표시(이슈 #13) — main() 을 끝까지 돌려 종료 코드 0 · SOFT_FAIL_OPTIONS · `::error::` 줄 수를 본다(네트워크 0) ──
    import contextlib
    import io
    import tempfile
    import types
    from unittest import mock
    me = sys.modules[__name__]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        fx = sqlite3.connect(tmp / "us_ohlcv.db")
        fx.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume REAL)")
        fx.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT, rank INT)")
        fx.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", [(f"S{i:02d}", "20261218", 50.0, 1e6 + i) for i in range(10)])
        fx.commit()
        fx.close()
        envf = tmp / "github_env"

        def trial(got=10, today="20261218", boom=None, keep=False):
            """main() 한 번(대상 10종목 중 got 종목만 받는 날) → (예외 없이 끝났나, `::error::` 줄 수, GITHUB_ENV 에 적힌 내용, 로그).
            keep=False 면 앞 시도의 us_options.db 를 지우고 시작한다(그 세션을 처음 받는 실행)."""
            envf.write_text("", encoding="utf-8")
            if not keep:
                (tmp / "us_options.db").unlink(missing_ok=True)
            buf = io.StringIO()
            names = {f"S{i:02d}" for i in range(got)}
            swap = dict(DATA_DIR=tmp, DB=tmp / "us_options.db", OHLCV_DB=tmp / "us_ohlcv.db", SLEEP_SEC=0, EMPTY_RETRY_PAUSE_SEC=0,
                        et_today=lambda: today, snapshot_symbol=lambda yf, con, sym, d: int(sym in names))
            if boom:
                swap["run"] = boom
            with mock.patch.multiple(me, **swap), mock.patch.dict(sys.modules, {"yfinance": types.ModuleType("yfinance")}), \
                    mock.patch.dict(os.environ, {"GITHUB_ENV": str(envf)}), mock.patch.object(sys, "argv", ["us_options_collector.py"]), \
                    contextlib.redirect_stdout(buf):
                try:
                    main()
                    done = True
                except BaseException:   # SystemExit 포함 — 어떤 경우에도 0 이 아닌 종료는 실패로 본다
                    done = False
            return done, buf.getvalue().count("::error::"), envf.read_text(encoding="utf-8"), buf.getvalue()

        def boom(**_):
            raise RuntimeError("모의 예외")

        flagged = "SOFT_FAIL_OPTIONS=1\n"
        check("v36 예외로 통째 실패: 종료 코드 0 유지 · SOFT_FAIL_OPTIONS=1 · ::error:: 한 줄", trial(boom=boom)[:3] == (True, 1, flagged))
        check("v36 완주율 0%(0/10): 종료 코드 0 유지 · SOFT_FAIL_OPTIONS=1 · ::error:: 한 줄", trial(got=0)[:3] == (True, 1, flagged))
        check(f"v36 완주율 70% < {COMPLETE_MIN:.0%}: 표시함", trial(got=7)[:3] == (True, 1, flagged))
        r = trial(got=8)
        check(f"v36 완주율 80%(경계값 {COMPLETE_MIN:.0%}): 표시 안 함", r[:3] == (True, 0, "") and "오늘 성공 8심볼" in r[3])
        r = trial(today="20261219")
        check("v36 휴장일 가드(정상 생략): 표시 안 함", r[:3] == (True, 0, "") and "옵션 스냅샷 생략" in r[3])
        r = trial(got=10)
        check("v36 정상일(10/10): 표시 안 함", r[:3] == (True, 0, "") and "오늘 성공 10심볼" in r[3])
        r = trial(got=0, keep=True)   # 방금 10/10 으로 받은 세션을 다시 돌림 — 받지 않으므로 0% 가 될 일도 없다
        check("v36 같은 세션 건너뛰기(v33, 정상 생략): 표시 안 함", r[:3] == (True, 0, "") and "이미 있음" in r[3])
        with mock.patch.dict(os.environ), contextlib.redirect_stdout(io.StringIO()):
            os.environ.pop("GITHUB_ENV", None)
            flag_failure("로컬")
        check("v36 로컬 실행(GITHUB_ENV 없음): 파일을 만들지 않고 줄만 찍는다", envf.read_text(encoding="utf-8") == "")
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description="옵션 체인 요약 스냅샷(관측 전용)")
    ap.add_argument("--force", action="store_true", help="휴장일 가드 무시")
    ap.add_argument("--max-symbols", type=int, default=TOP_N)
    ap.add_argument("--self-test", action="store_true", help="오프라인 검증")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    try:
        run(force=args.force, max_symbols=args.max_symbols)
    except Exception as e:
        print(f"⚠️  옵션 스냅샷 실패(비치명 — 다음 실행에서 재시도): {e}")
        flag_failure(f"옵션 스냅샷 예외로 중단(비치명): {e}")   # v36


if __name__ == "__main__":
    main()
