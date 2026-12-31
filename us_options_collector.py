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
    횡단면 랭킹용으로만 쓸 것. **단 다음 날이 거래일인 새벽에 받은 세션(2026-09-21 세션~v41 전 — 12-21 세션까지 전체 71세션 중 41세션)의 IV·스큐는 랭킹에도 쓰지 않는다** — 값이 있어도 대부분 1/64 배수의 가짜 값이다(풋 IV 0.08 이상인 행 세션당 최대 7%, 이슈 #11 · research/RESEARCH_us_opt_sectype_audit_20261222.md §1-1 · 새벽 호가 0 은 12-22·23 6종목 실측, 그 전 세션은 호가 미저장이라 추정). NULL 만 거르지 말고 세션째 결측으로 읽는다.
  - 커버리지가 유동성 상위 편중 — 전 유니버스 팩터가 아니라 top 풀 대상 틸트 재료.

무게 관리: 휴장일 가드(us_ohlcv 최신일 ≠ 오늘 ET → 생략, --force 무시) ·
  심볼당 비치명(실패 집계만) · 시간예산(기본 35분). **스냅샷은 소급 불가라 예산에
  잘린 꼬리는 그 날짜분이 영구 결손이다** — 같은 날 재실행만 이어받고(PK REPLACE),
  다음 날은 다른 날짜다. 만성 결손 방지: 매 실행 snapshot_log 에 실측 속도를 남기고
  다음 실행이 그 속도로 계획을 예산 안에 자동 축소(모델 종목 우선이라 안 잘림) —
  잘리는 일이 반복되지 않고, 커버리지는 '유동성 상위 일관 프리픽스'로 유지된다.
  v33: 같은 세션을 다시 돌릴 때 그 세션 스냅샷이 이미 완주율 COMPLETE_MIN 이상이면 건너뛴다(나중 시각 호가로 덮이지 않게).
  미만이면 없는 종목만 받는다(v51 — 종전엔 전 종목을 다시 받아 앞 실행의 값을 덮고 기록 수치도 나빠졌다, 이슈 #4). --force 는 이 가드도 무시한다.
  v34: 받기 시작한 시각(UTC)을 snapshot_log.started_utc 에 남긴다 — 수집 시각대가 세 번 바뀌었는데 DB 에 구분이 없었다(이슈 #5).
  v36: 예외로 통째 실패하거나 완주율이 COMPLETE_MIN 미만인 실행은 종료 코드 0 은 그대로 두고 `::error::` 한 줄과
  SOFT_FAIL_OPTIONS(워크플로 실패 알림)를 남긴다 — 정상 생략(휴장일 가드·같은 세션 건너뛰기)은 해당 없음(이슈 #13).
  v41: 옵션은 **저녁(미국 동부 20:00)에 따로** 받는다(이슈 #11 — 다음 날이 거래일인 새벽에는 호가가 전부 0 이라 IV 가 없거나 가짜 값이었다).
    · `--evening 파일`: 정본이 아니라 작은 파일에 받는다(collect-options-evening.yml). 거래일인지는 유동성 상위 종목 옵션의 마지막 체결일로 본다(그날 시세 행이 아직 없으므로).
    · `--merge-evening 파일`: 새벽 정기 실행이 그 파일을 정본에 합친다(없는 행만 추가). 저녁 완주율이 COMPLETE_MIN 이상이면 v33 가드로 건너뛰고,
      미만이면 저녁에 없는 종목만 받는다(저녁 행은 그대로). 저녁 자료가 없으면 종전처럼 전 종목을 받고 알린다.
    · 쓴 행사가의 bid·ask 가 둘 다 0(또는 없음)이면 IV 는 NULL. 지난 행은 고치지 않는다.
    · 새 표 option_term: 30일·60일 고정 만기 지표 3개(term_metrics)의 재료. 저녁에만 받는다 — 이 표에 행이 있는 (세션, 종목)이 저녁에 받은 것이다.

사용:
    python us_options_collector.py               # 가드 하에 스냅샷
    python us_options_collector.py --force       # 휴장일 가드 · 같은 세션 건너뛰기 무시
    python us_options_collector.py --max-symbols 200
    python us_options_collector.py --evening ev.db          # v41 저녁 수집(정본은 읽기만)
    python us_options_collector.py --merge-evening ev.db    # v41 새벽: 저녁 파일을 합친 뒤 종전 흐름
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
# v57: 같은 세션을 '이미 있음'으로 건너뛰는 기준 — 알림 기준(COMPLETE_MIN)과 나눈다. 0.8~0.95 인 날은 알리지는 않되, 새벽 실행이 없는 종목만 이어받는다.
#   근거(정본 12-30 판 snapshot_log 76세션): 이 띠에 든 20세션 중 16세션은 그날 모델 상위 50종목이 통째로 비어 있었다(마지막 20261204). 추정치의 SNAP_COMPLETE_MIN 과 같은 값.
SKIP_MIN = 0.95
# v41: 저녁 분리 수집
TERM_TARGETS = (30, 60)       # 고정 만기 지표의 목표 남은 일수(사용자 확정 2026-12-22)
TERM_DTE_MAX = 120            # 60일을 끼울 뒤쪽 만기를 찾는 상한 — 이 용도에만 쓴다(option_daily 의 만기 창 5~75일은 그대로)
SKEW_MONEYNESS = 0.9          # 고정 거리 풋 스큐: 현물가의 90% 지점(종전 skew_iv 와 같은 거리)
NEAR_STRIKES = 5              # 호가 유효 표시: 콜·풋 각각 현물가에 가까운 행사가 수
EVENING_BUDGET_SEC = 3600     # 만기가 최대 3배라 종전 2,100초로는 모자랄 수 있다(추정 1,700~2,650초). 저녁 실행은 뒤에 기다리는 단계가 없다
EVENING_KEEP = 20             # 저녁 파일에 남기는 세션 수 — 새벽 실행이 며칠 빠져도 다음 실행이 같이 합친다
EVENING_PROBE_N = 6           # 거래일 확인에 쓰는 유동성 상위 종목 수
EVENING_IV_MIN = 0.5          # 저녁 행 중 풋 등가격 IV 가 있는 비율이 이 아래면 알린다 — 실측: 저녁 16세션 99~100%, 거래일 새벽 40세션 0~7%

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
    # v41: 고정 만기 지표의 재료(계산값이 아니라 재료 — 스냅샷은 소급할 수 없어 보간법을 나중에 바꿀 수 있게).
    #   c_=콜 등가격 양옆, p_=풋 등가격 양옆, q_=현물가 90% 지점 양옆 풋. lo=그 지점 이하 가장 가까운 행사가, hi=이상(딱 맞으면 lo=hi).
    #   IV 는 bid·ask 가 둘 다 0 이거나 0.01~5 밖이면 NULL. near_n/near_quoted = 현물가 근처 행 수 / 그중 bid>0 이고 ask>0 인 행 수.
    """CREATE TABLE IF NOT EXISTS option_term (
        date TEXT NOT NULL, symbol TEXT NOT NULL, expiry TEXT NOT NULL, dte INTEGER, spot REAL,
        c_k_lo REAL, c_iv_lo REAL, c_bid_lo REAL, c_ask_lo REAL, c_k_hi REAL, c_iv_hi REAL, c_bid_hi REAL, c_ask_hi REAL,
        p_k_lo REAL, p_iv_lo REAL, p_bid_lo REAL, p_ask_lo REAL, p_k_hi REAL, p_iv_hi REAL, p_bid_hi REAL, p_ask_hi REAL,
        q_k_lo REAL, q_iv_lo REAL, q_bid_lo REAL, q_ask_lo REAL, q_k_hi REAL, q_iv_hi REAL, q_bid_hi REAL, q_ask_hi REAL,
        near_n INTEGER, near_quoted INTEGER,
        PRIMARY KEY (date, symbol, expiry))""",
]
TERM_COLS = (["date", "symbol", "expiry", "dte", "spot"]
             + [f"{leg}_{f}_{side}" for leg in "cpq" for side in ("lo", "hi") for f in ("k", "iv", "bid", "ask")]
             + ["near_n", "near_quoted"])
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
    """v33: 그 세션의 스냅샷이 이미 완주율 SKIP_MIN 이상으로 들어 있으면 (대상, 받은 종목), 아니면 None.
    같은 세션을 다시 돌리면 option_daily 가 나중 시각의 호가로 덮이고, 둘째 실행이 빈 체인이 많으면 snapshot_log 수치만 나빠졌다(이슈 #4)."""
    row = con.execute("SELECT planned, done FROM snapshot_log WHERE date=?", (today8,)).fetchone()
    if not row or not row[0] or row[1] is None:
        return None
    return (row[0], row[1]) if row[1] / row[0] >= SKIP_MIN else None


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


def _num(v):
    """숫자로 읽히면 float, 아니면(None·NaN·문자) None."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def quoted_iv(row):
    """v41: 체인 한 행의 IV — 0.01~5 밖이거나, bid·ask 가 둘 다 0(또는 없음)이면 None.
    호가가 없을 때 야후가 주는 IV 는 0.0156 같은 1/64 배수의 가짜 값이라 범위 검사를 통과했다(실측 2026-12-22·23, 이슈 #11)."""
    v = _num(row.get("impliedVolatility"))
    if v is None or not 0.01 < v < 5:
        return None
    if "bid" in row and "ask" in row and not (_num(row["bid"]) or 0) > 0 and not (_num(row["ask"]) or 0) > 0:
        return None
    return v


def compute_metrics(spot, calls, puts):
    """체인 DataFrame(strike/openInterest/volume/impliedVolatility · bid/ask) → 요약 dict.
    빈 체인이나 현물가 불량이면 None. IV 는 0.01~5 범위만 신뢰(호가 잡음 방어), v41 부터 호가 없는 행의 IV 도 버린다."""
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
        return quoted_iv(df.loc[j])   # v41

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


def term_row(spot, calls, puts):
    """v41: 한 만기의 option_term 재료(앞 5열 제외, TERM_COLS 순서). 없는 값은 None."""
    def side(df, target):
        out = []
        st = df["strike"].astype(float) if len(df) else None
        for mask, pick in (("le", "idxmax"), ("ge", "idxmin")):
            c = getattr(st, mask)(target) if st is not None else None
            if c is None or not c.any():
                out += [None] * 4
                continue
            r = df.loc[getattr(st[c], pick)()]
            out += [float(r["strike"]), quoted_iv(r), _num(r.get("bid")), _num(r.get("ask"))]
        return out

    n = q = 0
    for df in (calls, puts):
        for j in (df["strike"].astype(float) - spot).abs().sort_values(kind="stable").index[:NEAR_STRIKES]:
            r = df.loc[j]
            n += 1
            q += (_num(r.get("bid")) or 0) > 0 and (_num(r.get("ask")) or 0) > 0
    return side(calls, spot) + side(puts, spot) + side(puts, spot * SKEW_MONEYNESS) + [n, int(q)]


def term_expiries(pairs):
    """v41: [(만기, 남은 일수)] 에서 지표용 만기 — 각 목표(30·60일)의 바로 앞(이하)과 바로 뒤(이상). 딱 맞는 만기가 있으면 그 하나."""
    ok = [(e, d) for e, d in pairs if DTE_MIN <= d <= TERM_DTE_MAX]
    out = set()
    for t in TERM_TARGETS:
        lo = [x for x in ok if x[1] <= t]
        hi = [x for x in ok if x[1] >= t]
        if lo:
            out.add(max(lo, key=lambda x: x[1]))
        if hi:
            out.add(min(hi, key=lambda x: x[1]))
    return sorted(out, key=lambda x: x[1])


# ── v41 지표 3개 — 저장하지 않고 option_term 에서 계산한다 ──
def _at_strike(r, leg, target):
    """두 행사가의 IV 를 target 지점으로 직선 보간. 한쪽이라도 없으면 None(바깥으로 늘려 추정하지 않는다)."""
    k0, v0, k1, v1 = (r[f"{leg}_{c}"] for c in ("k_lo", "iv_lo", "k_hi", "iv_hi"))
    if None in (k0, v0, k1, v1):
        return None
    return v0 if k1 == k0 else v0 + (v1 - v0) * (target - k0) / (k1 - k0)


def const_maturity(points, days):
    """[(남은 일수, IV)] → days 일 고정 만기 IV. 총분산(IV² × 일수)을 일수로 직선 보간. days 를 끼우는 두 만기가 없으면 None."""
    pts = [(d, v) for d, v in points if v is not None]
    lo = max((p for p in pts if p[0] <= days), default=None)
    hi = min((p for p in pts if p[0] >= days), default=None)
    if not lo or not hi:
        return None
    if lo[0] == hi[0]:
        return lo[1]
    w = (days - lo[0]) / (hi[0] - lo[0])
    return ((lo[1] ** 2 * lo[0] * (1 - w) + hi[1] ** 2 * hi[0] * w) / days) ** 0.5


def term_metrics(rows):
    """한 (세션, 종목)의 option_term 행들(dict) → 지표.
    iv30: 30일 등가격 IV(만기마다 콜·풋 평균 — 둘 다 있어야 한다) · quoted: 근처 행의 유효 호가 비율(전 만기 합산)
    skew30: 30일 풋 IV(현물가 90%) − 풋 IV(등가격). 두 지점이 같은 행사가 쌍 안에 있으면 그 만기는 쓰지 않는다(간격이 넓어 거리를 못 가른다)
    slope: 60일 − 30일 등가격 IV."""
    atm, put, otm = [], [], []
    for r in rows:
        c, p = _at_strike(r, "c", r["spot"]), _at_strike(r, "p", r["spot"])
        atm.append((r["dte"], (c + p) / 2 if c is not None and p is not None else None))
        q = _at_strike(r, "q", r["spot"] * SKEW_MONEYNESS)
        if q is not None and p is not None and (r["q_k_lo"], r["q_k_hi"]) != (r["p_k_lo"], r["p_k_hi"]):
            put.append((r["dte"], p))
            otm.append((r["dte"], q))
    iv30, iv60 = (const_maturity(atm, t) for t in TERM_TARGETS)
    a, b = const_maturity(otm, TERM_TARGETS[0]), const_maturity(put, TERM_TARGETS[0])
    n = sum(r["near_n"] or 0 for r in rows)
    return {"iv30": iv30, "quoted": sum(r["near_quoted"] or 0 for r in rows) / n if n else None,
            "skew30": a - b if a is not None and b is not None else None,
            "slope": iv60 - iv30 if iv30 is not None and iv60 is not None else None}


def session_term_metrics(con, day8):
    """{종목: term_metrics} — 그 세션 전체."""
    by = {}
    for r in con.execute(f"SELECT {','.join(TERM_COLS)} FROM option_term WHERE date=? ORDER BY symbol, dte", (day8,)):
        d = dict(zip(TERM_COLS, r))
        by.setdefault(d["symbol"], []).append(d)
    return {s: term_metrics(v) for s, v in by.items()}


def snapshot_symbol(yf, con, sym, today8, term=False):
    """한 심볼의 근월 만기 요약 적재. 성공 만기 수 반환(실패=0, 비치명).
    v41 term=True(저녁): 받은 만기마다 option_term 에도 적고, 30·60일을 끼우는 만기를 더 받는다. 반환값은 종전처럼 근월(option_daily) 만기 수."""
    t = yf.Ticker(sym)
    exps = list(t.options or [])
    todo = []
    pairs = []   # v41: 근월 창과 무관한 전체 (만기, 남은 일수)
    td = dt.date(int(today8[:4]), int(today8[4:6]), int(today8[6:]))
    for e in exps:
        try:
            ed = dt.date.fromisoformat(e)
        except ValueError:
            continue
        dte = (ed - td).days
        pairs.append((e, dte))
        if DTE_MIN <= dte <= DTE_MAX and len(todo) < MAX_EXPIRIES:
            todo.append((e, dte))

    def put_term(e, dte, spot, ch):
        con.execute(f"INSERT OR REPLACE INTO option_term ({','.join(TERM_COLS)}) VALUES ({','.join('?' * len(TERM_COLS))})",
                    [today8, sym, e, dte, spot] + term_row(spot, ch.calls, ch.puts))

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
        if term:
            put_term(e, dte, spot, ch)
        last_spot = spot
        n += 1
    if term and n:   # v41: 지표용 만기 — 여기서 실패해도 근월 자료는 남긴다(빠진 정도는 끝의 '지표 계산 가능' 줄로 본다)
        for e, dte in term_expiries(pairs):
            if (e, dte) in todo:
                continue
            try:
                ch = t.option_chain(e)
                if len(ch.calls) and len(ch.puts):
                    put_term(e, dte, last_spot, ch)
            except Exception:
                pass
    return n


def plan_capacity(attempted, seconds, budget=BUDGET_SEC, floor=100):
    """직전 실측 처리량 → 오늘 예산 안에서 완주 가능한 심볼 수(10% 마진).
    실측 정보가 없거나 표본이 작으면 None(축소 없음)."""
    if not attempted or not seconds or seconds <= 0 or attempted < 10:
        return None
    return max(floor, int(attempted / seconds * budget * 0.9))


def collect_universe(con, universe, today8, snap, t0, budget=None):
    """대상 목록을 순서대로 받고(1차), 못 받은 종목을 끝에서 한 번 더 받는다(2차, v30). snap(sym) → 적재한 만기 수.
    왜 2차인가(정본 실측 10-01~12-11): 빈 응답은 흩어져 있지 않고 **수집 시작 직후의 연속 구간**에 몰려 있었다 — 44일 중 28일에
    앞머리 50종목 이상(많은 날 220~305종목)이 비었고 그 뒤는 거의 전부 받았다. 시세·시총 로테이션 직후 야후가 잠깐 막는 동안 시작하기 때문으로 추정.
    목록 맨 앞이 관측 모델 종목과 유동성 최상위라 31일은 모델 종목 50개가 전부 빠졌다. v08 의 '1초 뒤 한 번 더'로는 막힘이 풀리지 않는다.
    돌려주는 dict: ok·fail·empty·cut·again(1차에서 못 받은 수)·tried·recovered·stop2(2차 중단 사유)."""
    budget = BUDGET_SEC if budget is None else budget   # v41: 저녁 실행은 따로 넉넉하게
    ok = fail = empty = cut = 0
    again = []   # 1차에서 못 받은 종목(목록 순서 유지) — (종목, 'empty' | 'fail')
    for i, sym in enumerate(universe):
        if time.time() - t0 > budget:
            cut = len(universe) - i
            print(f"  ⚠️ 시간예산 {budget}s 초과 — {cut}심볼 미수집. 스냅샷은 소급"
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
            if time.time() - t0 > budget:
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


def evening_symbols(con, today8):
    """v41: 그 세션에 저녁 수집분이 있는 종목(option_term 은 저녁에만 적는다)."""
    return {s for (s,) in con.execute("""SELECT DISTINCT d.symbol FROM option_daily d JOIN option_term t
                                         ON t.date=d.date AND t.symbol=d.symbol AND t.expiry=d.expiry WHERE d.date=?""", (today8,))}


def merge_evening(con, path):
    """v41: 저녁 파일의 행을 정본에 합친다 — 없는 행만 추가(이미 있는 행·세션 기록은 그대로). 도중에 실패하면 전부 되돌린다. {표: 추가 행수}."""
    con.commit()
    con.execute("ATTACH DATABASE ? AS ev", (Path(path).resolve().as_posix(),))
    try:
        if con.execute("PRAGMA ev.quick_check(1)").fetchone()[0] != "ok":
            raise RuntimeError("저녁 파일 손상(quick_check)")
        added = {}
        with con:
            for t in ("option_daily", "option_term", "snapshot_log"):
                cols = ",".join(r[1] for r in con.execute(f"PRAGMA main.table_info({t})"))
                added[t] = con.execute(f"INSERT OR IGNORE INTO main.{t} ({cols}) SELECT {cols} FROM ev.{t}").rowcount
        return added
    finally:
        con.execute("DETACH DATABASE ev")


def last_trade_day(yf, sym, today8):
    """v41: 그 종목 근월 옵션의 마지막 체결일(미국 동부 'YYYYMMDD') 최댓값. 받지 못하면 None."""
    import pandas as pd
    t = yf.Ticker(sym)
    td = dt.date(int(today8[:4]), int(today8[4:6]), int(today8[6:]))
    e = next((x for x in (t.options or []) if (dt.date.fromisoformat(x) - td).days >= DTE_MIN), None)
    if not e:
        return None
    ch = t.option_chain(e)
    s = pd.concat([pd.to_datetime(df["lastTradeDate"], utc=True) for df in (ch.calls, ch.puts) if len(df)]).dropna()
    return s.max().tz_convert("America/New_York").strftime("%Y%m%d") if len(s) else None


def evening_day_state(yf, syms, today8):
    """v41: ('open' | 'closed' | 'unknown', 본 마지막 체결일). 저녁에는 그날 시세 행이 없어 옵션 체결일로 거래일을 가린다.
    한 종목이라도 세션 날짜에 체결이 있으면 거래일. 전부 빈 응답이면 '휴장'이 아니라 '확인 불가'."""
    seen = []
    for s in syms:
        try:
            d = last_trade_day(yf, s, today8)
        except Exception:
            d = None
        if d == today8:
            return "open", d
        if d:
            seen.append(d)
        time.sleep(SLEEP_SEC)
    if not seen:
        return "unknown", None
    return ("closed" if max(seen) < today8 else "unknown"), max(seen)


def run_evening(path, max_symbols=TOP_N):
    """v41: 저녁 수집 — 정본(us_ohlcv.db)은 대상을 고르는 데 읽기만 하고, 결과는 path(작은 파일)에만 쓴다."""
    import yfinance as yf
    from us_calendar import last_complete_date
    today8 = et_today()
    if today8 > last_complete_date():
        flag_failure(f"저녁 옵션 {today8} — 아직 미국 장 마감 전이라 받지 않음(미국 동부 16:30 이후에 실행)")
        return
    ocon = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
    universe, last_ohlcv = pick_universe(ocon, max_symbols)
    probe = pick_universe(ocon, EVENING_PROBE_N)[0][-EVENING_PROBE_N:]   # 목록 뒤쪽 = 유동성 상위(앞쪽은 관측 모델 종목)
    ocon.close()
    if not universe:
        flag_failure(f"저녁 옵션 {today8} — 대상을 고르지 못함(us_ohlcv 없음?)")
        return
    con = sqlite3.connect(path)
    try:
        apply_ddl(con)
        have = session_done(con, today8)
        if have:
            print(f"⏭  저녁 옵션 {today8} 이미 있음(받은 종목 {have[1]}/{have[0]}) — 건너뜀")
            return
        state, seen = evening_day_state(yf, probe, today8)
        if state == "closed":
            print(f"⏭  저녁 옵션 생략 — {today8} 은 휴장일로 보임(확인 종목 {len(probe)}개의 마지막 체결일 {seen})")
            return
        if state == "unknown":
            flag_failure(f"저녁 옵션 {today8} — 거래일 확인 불가(확인 종목 {len(probe)}개, 마지막 체결일 {seen or '없음'}) · 받지 않음")
            return
        held = evening_symbols(con, today8)
        todo = [s for s in universe if s not in held]
        prev = con.execute("SELECT planned-cut, seconds FROM snapshot_log WHERE date<? ORDER BY date DESC LIMIT 1", (today8,)).fetchone()
        cap = plan_capacity(prev[0], prev[1], EVENING_BUDGET_SEC) if prev else None
        if cap and cap < len(todo):
            print(f"  ↘ 직전 실측 속도로 계획 축소 {len(todo)} → {cap}심볼")
            todo = todo[:cap]
        print(f"▶ 저녁 옵션 {today8} — 대상 {len(todo)}심볼(시세 {last_ohlcv} 기준으로 고름"
              + (f" · 이미 있는 {len(held)}종목 제외" if held else "") + f"), 근월 {MAX_EXPIRIES}개 + {'·'.join(map(str, TERM_TARGETS))}일을 끼우는 만기")
        env = os.environ.get("GITHUB_ENV")   # 여기부터는 중간에 끊겨도 받은 만큼 올린다
        if env:
            with open(env, "a", encoding="utf-8") as fh:
                fh.write("EVENING_UPLOAD=1\n")
        t0, started = time.time(), utc_stamp()
        r = collect_universe(con, todo, today8, lambda sym: snapshot_symbol(yf, con, sym, today8, term=True), t0, EVENING_BUDGET_SEC)
        el = time.time() - t0
        planned, r["ok"] = len(held) + len(todo), len(evening_symbols(con, today8))
        write_log(con, today8, planned, r, el, started)
        old = [d for (d,) in con.execute("SELECT DISTINCT date FROM option_daily ORDER BY date DESC")][EVENING_KEEP:]
        for t in ("option_daily", "option_term", "snapshot_log"):
            con.executemany(f"DELETE FROM {t} WHERE date=?", [(d,) for d in old])
        con.commit()
        con.execute("VACUUM")
        report_evening(con, today8, planned, r, el, started)
    finally:
        con.close()


def report_evening(con, today8, planned, r, el, started):
    """v41: 저녁 실행의 결과 줄과 알림(완주율 · IV 채움). 한 실행에 알림은 한 줄."""
    n, iv = con.execute("SELECT COUNT(*), COUNT(atm_iv_put) FROM option_daily WHERE date=?", (today8,)).fetchone()
    m = session_term_metrics(con, today8)
    share = {k: sum(v[k] is not None for v in m.values()) for k in ("iv30", "skew30", "slope")}
    print(f"💾 저녁 option_daily {n}행 · 받은 종목 {r['ok']}/{planned} · 실패 {r['fail']} · 빈체인 {r['empty']} · 잘림 {r['cut']} ({el:.0f}s · 시작 {started})")
    print(f"   풋 IV 있음 {iv}/{n} · 지표 계산 가능(종목 {len(m)} 중) 30일 IV {share['iv30']} · 풋 스큐 {share['skew30']} · 기울기 {share['slope']}")
    if r["ok"] / planned < COMPLETE_MIN:
        flag_failure(f"저녁 옵션 {today8} 완주율 {r['ok']}/{planned} = {r['ok'] / planned:.0%} < {COMPLETE_MIN:.0%} — 나머지는 새벽 실행이 받는다(IV 는 못 살림)")
    elif iv / n < EVENING_IV_MIN:
        flag_failure(f"저녁 옵션 {today8} 풋 IV {iv}/{n} = {iv / n:.0%} < {EVENING_IV_MIN:.0%} — 호가가 비어 있는 시간에 받은 것으로 보임")


def run(force=False, max_symbols=TOP_N, evening_file=None):
    if evening_file and Path(evening_file).exists():   # v41: 휴장일 확인보다 먼저 — 시세가 늦은 날(이슈 #10)에도 합쳐지게
        con = sqlite3.connect(DB)
        try:
            apply_ddl(con)
            a = merge_evening(con, evening_file)
            print(f"⇐ 저녁 옵션 합침: option_daily +{a['option_daily']:,}행 · option_term +{a['option_term']:,}행 · 세션 기록 +{a['snapshot_log']}")
        except Exception as e:
            flag_failure(f"저녁 옵션 파일을 합치지 못함(정본은 그대로): {e}")
        finally:
            con.close()
    elif evening_file:
        print("  저녁 옵션 파일 없음 — 저녁 수집을 시작하기 전이면 정상. 종전처럼 받는다")
        evening_file = None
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
    from us_calendar import quotes_late
    late = not force and quotes_late(today8, last_ohlcv)
    if late:   # v51(이슈 #10): 휴장이 아니라 시세만 안 온 날 — 저녁 수집분이 있으면 아래에서 건너뛰고, 없으면 새벽 자료라도 받는다(소급 불가)
        print(f"⚠️ 시세 최신 거래일은 {last_ohlcv} 이지만 세션 {today8} 은 거래소 달력상 거래일 — 시세 미수신으로 보고 옵션은 계속한다")
    if last_ohlcv != today8 and not force and not late:
        print(f"⏭  옵션 스냅샷 생략 — ohlcv 최신일 {last_ohlcv} ≠ 오늘 ET {today8}"
              f"(휴장일/수집 전). --force 로 무시 가능")
        return
    con = sqlite3.connect(DB)
    apply_ddl(con)
    have = session_done(con, today8)
    if have and not force:   # v33
        print(f"⏭  옵션 스냅샷 {today8} 이미 있음(받은 종목 {have[1]}/{have[0]} = {have[1] / have[0]:.0%} ≥ {SKIP_MIN:.0%})"
              f" — 같은 세션 재실행은 건너뜀. --force 로 다시 받기")
        con.close()
        return
    even = set() if force else evening_symbols(con, today8)   # v41: 저녁에 받은 종목은 다시 받지 않는다(새벽 호가로 덮이지 않게)
    held = even if force else {s for (s,) in con.execute("SELECT DISTINCT symbol FROM option_daily WHERE date=?", (today8,))}   # v51(이슈 #4): 앞 실행이 받은 종목도
    full = len(universe)
    if held:
        universe = [s for s in universe if s not in held]
        print(f"  ↻ " + ("저녁 수집분" if held == even else f"이미 받은(저녁 {len(even)})") + f" {len(held)}종목은 그대로 두고 없는 {len(universe)}종목만 받는다")
    if not even and evening_file and not force:
        flag_failure(f"저녁 옵션 {today8} 없음 — 새벽 자료로 받는다(다음 날이 거래일이면 IV·스큐는 빈다)")
    # v41: 저녁 세션의 속도(만기를 더 받아 느리다)로 새벽 계획을 줄이지 않는다
    prev = con.execute("""SELECT planned-cut, seconds FROM snapshot_log
                          WHERE date<? AND date NOT IN (SELECT date FROM option_term)
                          ORDER BY date DESC LIMIT 1""", (today8,)).fetchone()
    cap = plan_capacity(prev[0], prev[1]) if prev else None
    if cap and cap < len(universe):
        print(f"  ↘ 직전 실측 속도로 계획 축소 {len(universe)} → {cap}심볼"
              f"(예산 내 완주 우선 · 모델 종목은 목록 앞이라 유지)")
        universe = universe[:cap]
    print(f"▶ 옵션 스냅샷 {today8} — 대상 {len(universe)}심볼"
          f"(유동성 top{max_symbols} ∪ 관측 모델), 만기 {DTE_MIN}~{DTE_MAX}일 최대 {MAX_EXPIRIES}개")
    t0, started = time.time(), utc_stamp()   # v34
    r = collect_universe(con, universe, today8, lambda sym: snapshot_symbol(yf, con, sym, today8), t0)
    planned = len(universe)
    if held:   # v41: 저녁 + 새벽을 합친 수로 센다. 시작 시각은 저녁 것을 남긴다(저녁 실행이 기록 전에 끊겼으면 이번 시각)
        first = con.execute("SELECT started_utc FROM snapshot_log WHERE date=?", (today8,)).fetchone()
        started = (first and first[0]) or started
        r["ok"] += len(held)
        planned = max(full, r["ok"])
    ok, fail, empty, cut = r["ok"], r["fail"], r["empty"], r["cut"]
    el = time.time() - t0
    write_log(con, today8, planned, r, el, started)
    con.commit()
    if planned and ok / planned < COMPLETE_MIN:
        print(f"⚠️ 옵션 스냅샷 완주율 {ok}/{planned} = {ok/planned:.0%} < {COMPLETE_MIN:.0%} "
              f"(빈 체인 {empty}·예외 {fail}) — 이 날짜분은 결손 많음(소급 불가). rate limit 의심")
        flag_failure(f"옵션 스냅샷 {today8} 완주율 {ok}/{planned} = {ok/planned:.0%} < {COMPLETE_MIN:.0%} — 이 날짜분 결손(소급 불가)")   # v36
    rows, days = con.execute(
        "SELECT COUNT(*), COUNT(DISTINCT date) FROM option_daily").fetchone()
    print(f"💾 option_daily 오늘 성공 {ok}심볼 · 실패 {fail} · 빈체인 {empty} · 잘림 {cut} · "
          f"누적 {rows:,}행/{days}일 ({el:.0f}s · 시작 {started})")
    print("✅ 옵션 스냅샷 — 관측 전용. OI=전일 마감분, IV=마감후 호가(절대값 비교 금지 · 2026-09-21~v41 전 거래일 새벽 수집분은 결측으로 읽음) 한계 유의.")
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
    check(f"session_done: 완주율 {SKIP_MIN:.0%} 이상(995/1000)이면 건너뛸 대상", session_done(v08, "20261214") == (1000, 995))
    check("session_done: 완주율 미만(774/1000)은 다시 받는다", session_done(v08, "20261211") is None)
    check("session_done: 그 세션 기록이 없으면 받는다", session_done(v08, "20261215") is None)
    v08.execute("INSERT INTO snapshot_log (date, planned, done) VALUES ('20261216', 1000, 950), ('20261217', 0, 0), ('20261218', 1000, NULL)")
    check("session_done: 경계값(950/1000)은 건너뜀 · 대상 0 · 받은 수 NULL 은 받는다",
          session_done(v08, "20261216") == (1000, 950) and session_done(v08, "20261217") is None and session_done(v08, "20261218") is None)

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
    # ── v41: 저녁 분리 수집(이슈 #11) — 전부 가짜 야후 · 임시 파일(네트워크 0) ──
    def chain(strikes, iv, bid=1.0, ask=1.2, last="2026-12-22 20:59:00+00:00"):
        return pd.DataFrame({"strike": [float(k) for k in strikes], "openInterest": 10, "volume": 1, "bid": bid, "ask": ask,
                             "impliedVolatility": [iv(k) if callable(iv) else iv for k in strikes], "lastTradeDate": pd.Timestamp(last)})

    ks = [80, 85, 95, 105, 110]
    dead = chain(ks, 0.0156, bid=0.0, ask=0.0)
    md = compute_metrics(100.0, dead, dead)
    check("v41 bid=ask=0 이면 IV·스큐 NULL · OI·거래량은 그대로", md["atm_iv_call"] is None and md["atm_iv_put"] is None and md["skew_iv"] is None
          and md["call_oi"] == 50 and md["put_vol"] == 5)
    one = compute_metrics(100.0, chain(ks, 0.3, bid=0.0, ask=0.05), chain(ks, 0.3, bid=float("nan"), ask=float("nan")))
    check("v41 한쪽 호가라도 있으면 IV 유지 · 둘 다 NaN 이면 NULL", one["atm_iv_call"] == 0.3 and one["atm_iv_put"] is None)

    tr = dict(zip(TERM_COLS, ["d", "s", "e", 30, 100.0] + term_row(100.0, chain(ks, lambda k: k / 100), chain(ks, lambda k: (200 - k) / 100))))
    check("v41 term_row: 등가격·90% 지점 양옆 행사가", (tr["c_k_lo"], tr["c_k_hi"], tr["q_k_lo"], tr["q_k_hi"]) == (95, 105, 85, 95)
          and tr["near_n"] == 10 and tr["near_quoted"] == 10)
    check("v41 term_row: 현물가가 행사가 범위 밖이면 그쪽은 None", term_row(200.0, chain(ks, 0.3), chain(ks, 0.3))[4:8] == [None] * 4)
    check("v41 const_maturity: 총분산 보간 · 딱 맞는 만기 · 못 끼우면 None",
          abs(const_maturity([(20, 0.2), (40, 0.4)], 30) - ((0.04 * 20 * .5 + 0.16 * 40 * .5) / 30) ** .5) < 1e-12
          and const_maturity([(20, 0.2), (30, 0.3), (40, 0.9)], 30) == 0.3
          and const_maturity([(20, 0.2), (25, 0.3)], 30) is None and const_maturity([(20, 0.2), (40, None)], 30) is None)
    flat = [dict(tr, dte=d) for d in (30, 60)]
    m3 = term_metrics(flat)
    check("v41 term_metrics: 30일 IV 1.00 · 90% 풋 스큐 +0.10 · 기울기 0 · 호가 유효 100%",
          abs(m3["iv30"] - 1.0) < 1e-9 and abs(m3["skew30"] - 0.10) < 1e-9 and abs(m3["slope"]) < 1e-9 and m3["quoted"] == 1.0)
    wide = dict(zip(TERM_COLS, ["d", "s", "e", 30, 100.0] + term_row(100.0, chain([80, 120], 0.3), chain([80, 120], 0.3))))
    check("v41 스큐: 90% 지점과 등가격이 같은 행사가 쌍이면 NULL(0 으로 두지 않음)", term_metrics([wide])["skew30"] is None and abs(term_metrics([wide])["iv30"] - 0.3) < 1e-12)
    ds = [("a", 3), ("b", 9), ("c", 16), ("d", 28), ("e", 35), ("f", 63), ("g", 91), ("h", 150)]
    check("v41 term_expiries: 30·60일 바로 앞뒤", [e for e, _ in term_expiries(ds)] == ["d", "e", "f"])
    check("v41 term_expiries: 뒤쪽은 120일까지만", [e for e, _ in term_expiries([("x", 40), ("y", 150)])] == ["x"] and [e for e, _ in term_expiries([("x", 40), ("y", 91)])] == ["x", "y"])

    class FakeYF(types.ModuleType):
        """S00~S09 — live: 응답하는 종목, last: 마지막 체결 시각, dead: 호가 0, far_fail: 먼 만기에서 예외. calls 에 (종목, 만기) 기록."""
        def __init__(self, live=10, last="2026-12-22 20:59:00+00:00", dead=False, far_fail=False):
            super().__init__("yfinance")
            self.calls, names = [], {f"S{i:02d}" for i in range(live)}
            fake = self

            class Ticker:
                def __init__(self, sym):
                    self.sym = sym
                    self.options = ("2026-12-24", "2026-12-31", "2027-01-08", "2027-01-15", "2027-01-29", "2027-02-19", "2027-03-19", "2027-06-18") if sym in names else ()
                    self.fast_info = {"lastPrice": 100.0}

                def option_chain(self, e):
                    fake.calls.append((self.sym, e))
                    if far_fail and e > "2027-01-10":
                        raise RuntimeError("x")
                    q = dict(bid=0.0, ask=0.0) if dead else {}
                    return types.SimpleNamespace(calls=chain(ks, 0.0156 if dead else 0.3, last=last, **q), puts=chain(ks, 0.0156 if dead else 0.35, last=last, **q))
            self.Ticker = Ticker

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        fx = sqlite3.connect(tmp / "us_ohlcv.db")
        fx.execute("CREATE TABLE daily_ohlcv (symbol TEXT, date TEXT, close REAL, volume REAL)")
        fx.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT, rank INT)")
        fx.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", [(f"S{i:02d}", "20261221", 50.0, 1e6 + i) for i in range(10)])
        fx.commit()
        envf, ev, main_db = tmp / "github_env", tmp / "ev.db", tmp / "us_options.db"

        def go(yf, argv, today="20261222", settled="20261222"):
            envf.write_text("", encoding="utf-8")
            buf = io.StringIO()
            import us_calendar
            with mock.patch.multiple(me, DATA_DIR=tmp, DB=main_db, OHLCV_DB=tmp / "us_ohlcv.db", SLEEP_SEC=0, EMPTY_RETRY_PAUSE_SEC=0, et_today=lambda: today), \
                    mock.patch.object(us_calendar, "last_complete_date", lambda: settled), mock.patch.dict(sys.modules, {"yfinance": yf}), \
                    mock.patch.dict(os.environ, {"GITHUB_ENV": str(envf)}), mock.patch.object(sys, "argv", ["x"] + argv), contextlib.redirect_stdout(buf):
                main()
            return buf.getvalue(), envf.read_text(encoding="utf-8")

        def dump(db, t):
            c = sqlite3.connect(db)
            r = c.execute(f"SELECT * FROM {t} ORDER BY 1,2,3").fetchall()
            c.close()
            return r

        E, M = ["--evening", str(ev)], ["--merge-evening", str(ev)]
        out, env = go(FakeYF(last="2026-12-21 20:59:00+00:00"), E)
        check("v41 저녁 · 휴장일(마지막 체결일이 앞 거래일): 받지 않음 · 알림 없음 · 올리지 않음", "휴장일로 보임" in out and env == "" and dump(ev, "option_daily") == [])
        out, env = go(FakeYF(live=0), E)
        check("v41 저녁 · 확인 종목 전부 빈 응답: 휴장이 아니라 실패로 알림", "확인 불가" in out and env == flagged)
        out, env = go(FakeYF(), E, settled="20261221")
        check("v41 저녁 · 장 마감 전 실행은 거부", "마감 전" in out and env == flagged)
        y = FakeYF(dead=True)
        out, env = go(y, E)
        check("v41 저녁 · 호가가 전부 0 인 시각: IV 비율로 알림", env == "EVENING_UPLOAD=1\n" + flagged and "풋 IV 0/20" in out)
        ev.unlink()

        y = FakeYF(live=7)
        out, env = go(y, E)
        d7, t7 = dump(ev, "option_daily"), dump(ev, "option_term")
        check("v41 저녁 70%: 근월 2개는 option_daily, 30·60일을 끼우는 만기까지 option_term", len(d7) == 14 and {r[2] for r in d7} == {"2026-12-31", "2027-01-08"}
              and {r[2] for r in t7} == {"2026-12-31", "2027-01-08", "2027-01-15", "2027-01-29", "2027-02-19", "2027-03-19"} and len(t7) == 42 and env == "EVENING_UPLOAD=1\n" + flagged)
        check("v41 저녁: 정본 DB 는 만들지도 건드리지도 않는다", not main_db.exists())
        out, env = go(FakeYF(), M, settled="20261221")   # 시세 최신일 12-21 ≠ 세션 12-22 이고 그 세션이 안 끝난 시각 — 합치기만 한다(v51 뒤에도 그대로)
        check("v41 새벽 · 휴장일 확인에 걸려도 저녁 자료는 합쳐진다", "옵션 스냅샷 생략" in out and dump(main_db, "option_daily") == d7 and dump(main_db, "option_term") == t7 and env == "")
        go(FakeYF(), M, settled="20261221")
        check("v41 합치기를 두 번 해도 같다", dump(main_db, "option_daily") == d7 and dump(main_db, "option_term") == t7 and len(dump(main_db, "snapshot_log")) == 1)
        solo = tmp / "solo.db"   # v51(이슈 #4): 저녁 자료 없이 70% 받은 세션을 다시 돌린다 — 앞 실행의 값이 덮이면 안 된다
        with mock.patch.object(me, "DB", solo):
            for live, dead_ in ((7, False), (10, True)):
                y = FakeYF(live=live, dead=dead_)
                envf.write_text("", encoding="utf-8")
                import us_calendar
                with mock.patch.multiple(me, DATA_DIR=tmp, OHLCV_DB=tmp / "us_ohlcv.db", SLEEP_SEC=0, EMPTY_RETRY_PAUSE_SEC=0, et_today=lambda: "20261222"), \
                        mock.patch.object(us_calendar, "last_complete_date", lambda: "20261222"), mock.patch.dict(sys.modules, {"yfinance": y}), \
                        mock.patch.dict(os.environ, {"GITHUB_ENV": str(envf)}), mock.patch.object(sys, "argv", ["x"]), contextlib.redirect_stdout(io.StringIO()):
                    main()
                if live == 7:
                    first = dump(solo, "option_daily")
        check("v51 새벽 70% 뒤 재실행: 없는 3종목만 받고 앞 값은 그대로 · 기록은 합친 수(10/10)", {s for s, _ in y.calls} == {"S07", "S08", "S09"} and len(first) == 14
              and [r for r in dump(solo, "option_daily") if r[1] < "S07"] == first and dump(solo, "snapshot_log")[0][:3] == ("20261222", 10, 10))
        keep = tmp / "keep.db"   # v51(이슈 #10): 세션은 끝났는데 그날 시세가 없다 — 없는 종목은 이날 받지 않으면 다시 못 받는다
        keep.write_bytes(main_db.read_bytes())
        y = FakeYF(dead=True)
        out, env = go(y, M)
        check("v51 시세 미수신 · 저녁 70%: 없는 3종목만 받고 저녁 행은 그대로", "시세 미수신" in out and {s for s, _ in y.calls} == {"S07", "S08", "S09"}
              and [r for r in dump(main_db, "option_daily") if r[1] < "S07"] == d7 and dump(main_db, "snapshot_log")[0][:3] == ("20261222", 10, 10) and env == "")
        y = FakeYF()
        out, env = go(y, M)
        check("v51 시세 미수신 · 이미 80% 이상이면 요청 0회", y.calls == [] and "이미 있음" in out)
        main_db.write_bytes(keep.read_bytes())
        y = FakeYF()
        out, env = go(y, M, today="20261225", settled="20261225")
        check("v51 정기 휴장일은 종전처럼 생략 · 요청 0회 · 알림 없음", y.calls == [] and "옵션 스냅샷 생략" in out and env == "")
        fx.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?)", [(f"S{i:02d}", "20261222", 50.0, 1e6 + i) for i in range(10)])
        fx.commit()
        fx.close()
        start7 = dump(main_db, "snapshot_log")[0][7]
        y = FakeYF(dead=True)
        out, env = go(y, M)
        after = dump(main_db, "option_daily")
        check("v41 새벽 · 저녁 70%: 없는 3종목만 받고 저녁 행은 그대로", {s for s, _ in y.calls} == {"S07", "S08", "S09"} and len(after) == 20
              and [r for r in after if r[1] < "S07"] == d7 and all(r[9] is None and r[10] is None for r in after if r[1] >= "S07") and dump(main_db, "option_term") == t7)
        check("v41 새벽 · 합친 완주율로 기록(10/10) · 시작 시각은 저녁 것 · 알림 없음", dump(main_db, "snapshot_log")[0][:4] == ("20261222", 10, 10, 0) and dump(main_db, "snapshot_log")[0][7] == start7 and env == "")

        main_db.unlink()
        ev.unlink()
        go(FakeYF(), E)
        y = FakeYF(dead=True)
        out, env = go(y, M)
        check("v41 새벽 · 저녁 100%: 요청 0회로 건너뜀", y.calls == [] and "이미 있음" in out and env == "")
        y = FakeYF()
        out, env = go(y, E)
        check("v41 저녁 재실행: 요청 0회 · 다시 올리지 않음", y.calls == [] and env == "")
        c = sqlite3.connect(main_db)
        mm = session_term_metrics(c, "20261222")
        c.close()
        check("v41 합친 정본에서 지표 3개 계산(10종목)", len(mm) == 10 and all(None not in v.values() for v in mm.values()))

        main_db.unlink()
        c = sqlite3.connect(ev)
        c.execute("DELETE FROM snapshot_log")   # 저녁 실행이 기록 전에 끊긴 모양
        c.execute("DELETE FROM option_daily WHERE symbol>='S05'")
        c.commit()
        c.close()
        y = FakeYF(dead=True)
        go(y, M)
        check("v41 저녁이 기록 전에 끊겼어도 받은 종목은 덮지 않는다", {s for s, _ in y.calls} == {f"S{i:02d}" for i in range(5, 10)}
              and all(r[10] == 0.35 for r in dump(main_db, "option_daily") if r[1] < "S05"))

        main_db.unlink()
        c = sqlite3.connect(ev)
        c.execute("UPDATE option_daily SET date='20261218'")
        c.execute("UPDATE option_term SET date='20261218'")
        c.commit()
        c.close()
        out, env = go(FakeYF(dead=True), M)
        check("v41 저녁 파일에 그 세션이 없으면 종전처럼 전부 받고 알린다", env == flagged and "저녁 옵션 20261222 없음" in out and "오늘 성공 10심볼" in out)
        main_db.unlink()
        out, env = go(FakeYF(), ["--merge-evening", str(tmp / "none.db")])
        check("v41 저녁 파일 자체가 없으면(시작 전) 종전 동작 · 알림 없음 · option_term 비어 있음", env == "" and "오늘 성공 10심볼" in out and dump(main_db, "option_term") == [])
        before = dump(main_db, "option_daily")
        (tmp / "bad.db").write_bytes(b"not a database" * 100)
        out, env = go(FakeYF(), ["--merge-evening", str(tmp / "bad.db")])
        check("v41 깨진 저녁 파일: 정본 그대로 · 알림", env.startswith(flagged) and dump(main_db, "option_daily") == before)

        ev.unlink()
        out, env = go(FakeYF(far_fail=True), E)
        check("v41 먼 만기가 실패해도 근월 자료는 남는다", len(dump(ev, "option_daily")) == 20 and len(dump(ev, "option_term")) == 20 and "기울기 0" in out)
        c = sqlite3.connect(ev)
        for i in range(EVENING_KEEP + 3):
            c.execute("INSERT INTO option_daily (date, symbol, expiry) VALUES (?,?,?)", (f"202611{i + 1:02d}", "A", "e"))
        c.execute("DELETE FROM option_daily WHERE date='20261222'")
        c.execute("DELETE FROM snapshot_log")
        c.commit()
        c.close()
        go(FakeYF(), E)
        check(f"v41 저녁 파일은 최근 {EVENING_KEEP}세션만", len({r[0] for r in dump(ev, "option_daily")}) == EVENING_KEEP)
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description="옵션 체인 요약 스냅샷(관측 전용)")
    ap.add_argument("--force", action="store_true", help="휴장일 가드 무시")
    ap.add_argument("--max-symbols", type=int, default=TOP_N)
    ap.add_argument("--evening", metavar="FILE", help="v41: 저녁 수집 — 이 파일에만 쓴다(정본은 읽기만)")
    ap.add_argument("--merge-evening", metavar="FILE", help="v41: 이 저녁 파일을 정본에 합친 뒤 종전 흐름")
    ap.add_argument("--self-test", action="store_true", help="오프라인 검증")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    try:
        if args.evening:
            run_evening(args.evening, max_symbols=args.max_symbols)
        else:
            run(force=args.force, max_symbols=args.max_symbols, evening_file=args.merge_evening)
    except Exception as e:
        print(f"⚠️  옵션 스냅샷 실패(비치명 — 다음 실행에서 재시도): {e}")
        flag_failure(f"옵션 스냅샷 예외로 중단(비치명): {e}")   # v36


if __name__ == "__main__":
    main()
