"""미국 세션 날짜 규칙 — 한 곳에서만 정의한다(v17).

규칙: 러너가 미국 동부(ET) 기준 SESSION_ROLLOVER_H 시 이전에 돌면 '전날 세션'으로 본다.
  v11(2026-09-17)에서 수집을 03:17 UTC(화~토)로 옮기면서 GitHub 지연(실측 ~5시간 13분, 시작 08:30 UTC = 04:30 ET)이
  ET 자정을 넘겨도 같은 거래일로 보게 하려고 도입했다. 그 뒤 같은 규칙이 us_seed·us_options·us_notify_test·
  us_ohlcv(UTC−11 근사)·워크플로(`date -d '-6 hours'`) 다섯 곳에 복제돼 있던 것을 여기로 모았다.
  롤오버 시각을 바꿀 때는 이 파일만 고친다.

주의: 이것은 '달력상 세션 날짜'이지 거래일 앵커가 아니다. 주말·휴장일 실행에서는 비거래일을 돌려준다.
  스냅샷 라벨처럼 거래일이 필요한 곳은 시세 DB 의 최근 거래일을 쓴다(us_rotate_collector.session_anchor).
"""
import datetime as dt

SESSION_ROLLOVER_H = 6   # ET 06시 전 실행 = 전날 세션. 실제 시작 04:30 ET 무렵이라 여유 1.5시간(지연이 6시간 45분을 넘으면 어긋남)


def session_now():
    """ET 현재 시각에서 롤오버만큼 뺀 시각. zoneinfo 가 없으면 UTC−5 근사.
    v20: 환경변수 US_SESSION_DATE(YYYYMMDD)가 있으면 그 날짜로 고정 — 워크플로가 잡 시작 때 한 번 정해 모든 스텝이 같은 세션을 본다.
      (각 스텝이 자기 시각에 판정하면 뒤쪽 스텝이 ET 06시를 넘겨 혼자 다음 날로 넘어가 '휴장일'로 건너뛸 수 있었다 — 실제 시작 04:30 ET, 여유 1.5시간)"""
    import os
    fixed = os.environ.get("US_SESSION_DATE", "").strip()
    if len(fixed) == 8 and fixed.isdigit():
        return dt.datetime(int(fixed[:4]), int(fixed[4:6]), int(fixed[6:]), 12, 0)
    back = dt.timedelta(hours=SESSION_ROLLOVER_H)
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")) - back
    except Exception:
        return dt.datetime.utcnow() - dt.timedelta(hours=5) - back


def session_date():
    """세션 날짜 'YYYYMMDD'."""
    return session_now().strftime("%Y%m%d")


def session_weekday():
    """세션 요일(월=0 … 일=6)."""
    return session_now().weekday()


# ── 거래일 판정(시세 DB 기준) — v18: us_page_data·us_notify_test·us_price_repair·us_ohlcv·us_rotate 에 흩어져 있던 정의 ──
STRAY_FRAC = 0.1        # v09: 행수가 직전 STRAY_WINDOW 관측일 최대의 이 비율 미만인 날 = 휴장일 잔행(실측 20260907 CREG 1행)
STRAY_WINDOW = 20       # v09: 잔행 판정 기준 최대값을 구하는 직전 관측일 수
BASELINE_WINDOW = 20    # v12: 완전성 분모 = 직전 이 관측일 수의 최대 행수


def date_counts(con):
    """날짜별 유효 종가(close>0) 행수, 날짜 오름차순. v18: close>0(us_price_repair)과 close IS NOT NULL(us_page_data·
    us_notify_test) 두 정의를 하나로 — store() 가 v08 부터 close≤0 을 저장하지 않아 차이는 v08 이전 3행(20240614)뿐."""
    return dict(con.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE close > 0 GROUP BY date ORDER BY date"))


def index_dates_for(ohlcv_db):
    """v19: 같은 폴더 us_market.db 의 SPX 일봉 날짜 집합 — 거래일 판정용. 파일·테이블이 없거나 실패하면 None."""
    import sqlite3
    from pathlib import Path
    p = Path(str(ohlcv_db)).with_name("us_market.db")
    if not p.exists():
        return None
    try:
        c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
        s = {d for (d,) in c.execute("SELECT date FROM market_daily WHERE series='SPX'")}
        c.close()
        return s or None
    except Exception:
        return None


def is_trading_day(d, n, recent_max, index_dates=None):
    """v19: 거래일인가. 지수(SPX) 일봉 기간 안이면 '지수 봉이 있는 날'로 판정한다 — 휴장일 잔행(지수 봉 없음)과
    심한 부분 수집일(지수 봉 있음)을 매직넘버 없이 가른다. 실측: 09-23 실행 때 20260922 가 ~400행(6%)이라 v09 10% 규칙이
    잔행으로 오분류 → 최신일이 9/21 로 남아 9/21 점수를 두 번 계산했다. 지수 기간 밖(수집 실패·초기)은 v09 10% 규칙."""
    # v21: 지수는 거래일을 '보태기'만 한다 — 지수 봉이 있으면 행수와 무관하게 거래일(6% 부분 수집일 구제), 없으면 v09 10% 규칙.
    #   v19 는 지수 기간 안에서 '지수 봉 없음 = 휴장'으로 봐서, 지수 수집이 중간에 빠진 날의 정상 시세(100%)까지 버렸다(Codex 검토 3).
    if index_dates and d in index_dates:
        return True
    return not recent_max or n >= STRAY_FRAC * recent_max


def trading_dates(con, counts=None, index_dates=None):
    """(거래일 목록, {날짜: 행수}) — 휴장일 잔행 날짜 제외(v09, v19 지수 봉 기준)."""
    counts = counts if counts is not None else date_counts(con)
    dates, recent = [], []
    for d, n in counts.items():
        if not is_trading_day(d, n, max(recent) if recent else 0, index_dates):
            continue
        dates.append(d)
        recent = (recent + [n])[-STRAY_WINDOW:]
    return dates, counts


def missing_sessions(counts, index_dates):
    """v21: 지수(SPX) 봉은 있는데 시세가 0행인 세션(시세 기간 안) — 전면 수집 실패일. trading_dates 는 행이 있는 날만 돌므로
    이런 날은 목록에서 조용히 사라진다(Codex 검토 1). 가격 창에 빈 열로 끼우면 mom12 기준일(t−21·t−252)에 걸릴 때 전 종목이
    결측되므로 끼우지 않고, 점검 경고 · 복구 대상 · (최신이면) 부분 수집 차단으로 다룬다."""
    if not index_dates or not counts:
        return []
    lo = min(counts)
    return sorted(d for d in index_dates if d >= lo and counts.get(d, 0) == 0)


MARKET_SETTLE_ET = dt.time(16, 30)   # v19: 정규장 16:00 마감 + 30분 — 이보다 이르면 오늘(ET) 봉은 미완성으로 본다


def last_complete_date():
    """v19: 저장해도 되는 마지막 봉 날짜(ET 달력, 'YYYYMMDD') — ET 16:30 이후면 오늘, 아니면 어제.
    장중 수동 실행이 미완성 당일 봉을, 장 마감 전후의 실행이 24시간 시리즈(USDKRW·DXY)의 진행 중인 봉을
    (도입 당시 정기 실행은 04:30 ET 무렵, v29 부터는 03:17 ET 겨울·04:17 ET 여름)
    INSERT OR IGNORE 로 굳히지 않게(실측: 정본 USDKRW 에 20260927(일) 행)."""
    try:
        from zoneinfo import ZoneInfo
        now = dt.datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        now = dt.datetime.utcnow() - dt.timedelta(hours=5)
    d = now.date() if now.time() >= MARKET_SETTLE_ET else now.date() - dt.timedelta(days=1)
    return d.strftime("%Y%m%d")


# ── 거래소 정기 휴장일 달력 (v51, 이슈 #10) ──
# 왜: 야후가 그 세션 봉을 지수(SPX)까지 안 준 날(실측 2026-09-22 · 12-15 · 12-22 세션)은 시세 DB 만 봐서는 휴장일과 구별되지 않는다.
#   여기서는 '봉이 없는 까닭'을 가르는 데만 쓴다 — 시세가 있는 날의 거래일 판정(is_trading_day · trading_dates)과 점수 경로는 이 달력을 보지 않는다.
# 대조(실측): 2000-01-03 ~ 2026-12-24 평일 7,039일의 ^GSPC 일봉과 비교해 '달력은 휴장인데 봉이 있는 날' 0일, '달력은 거래일인데 봉이 없는 날' 10일 —
#   전부 임시 휴장이다(2001-09-11~14 · 2004-06-11 · 2007-01-02 · 2012-10-29~30 · 2018-12-05 · 2025-01-09). 임시 휴장은 미리 알 수 없어 넣지 않는다.
def _nth_weekday(y, m, wd, n):
    """y년 m월의 n번째 wd 요일(월=0)."""
    first = dt.date(y, m, 1)
    return first + dt.timedelta(days=(wd - first.weekday()) % 7 + 7 * (n - 1))


def _easter(y):
    """그레고리력 부활절(일요일) — 성금요일 계산용."""
    a, (b, c) = y % 19, divmod(y, 100)
    d, e = divmod(b, 4)
    h = (19 * a + b - d - (8 * b + 13) // 25 + 15) % 30
    i, k = divmod(c, 4)
    w = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 19 * w) // 433
    month = (h + w - 7 * m + 90) // 25
    return dt.date(y, month, (h + w - 7 * m + 33 * month + 19) % 32)


def _observed(d):
    """토요일이면 앞 금요일, 일요일이면 뒤 월요일에 쉰다."""
    return d + dt.timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))


def exchange_holidays(year):
    """뉴욕증권거래소 정기 휴장일(그 해에 실제로 쉬는 날짜 집합). 조기 폐장일은 거래일이다."""
    out = {_nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3), _easter(year) - dt.timedelta(days=2),   # 마틴 루서 킹 · 대통령의 날 · 성금요일
           _nth_weekday(year, 6, 0, 1) - dt.timedelta(days=7), _observed(dt.date(year, 7, 4)),               # 현충일(5월 마지막 월요일) · 독립기념일
           _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 11, 3, 4), _observed(dt.date(year, 12, 25))}      # 노동절 · 추수감사절 · 성탄절
    if dt.date(year, 1, 1).weekday() != 5:   # 새해 첫날이 토요일이면 앞 금요일(전년 말)에 쉬지 않는다
        out.add(_observed(dt.date(year, 1, 1)))
    if year >= 2022:                         # 준틴스 — 거래소는 2022년부터
        out.add(_observed(dt.date(year, 6, 19)))
    return out


def is_scheduled_session(d8):
    """'YYYYMMDD' 가 거래소 달력상 거래일인가(평일이고 정기 휴장일이 아님)."""
    d = dt.date(int(d8[:4]), int(d8[4:6]), int(d8[6:]))
    return d.weekday() < 5 and d not in exchange_holidays(d.year)


def quotes_late(session, last):
    """v51: 시세 최신 거래일 last 가 세션 session 보다 이른 까닭이 휴장이 아니라 '그 세션 봉을 못 받음'인가.
    달력상 거래일이고 그 세션이 이미 끝났을 때만 True — 장중·개장 전 수동 실행(수집 전)과 정기 휴장일은 False.
    '이미 끝났나'는 워크플로가 잡 시작 때 고정한 US_SETTLED_DATE 로 본다(없으면 지금 시각) — 단계마다 다시 보면 미국 동부 16:30 직전에 시작한
    수동 실행이 시세는 '아직', 옵션은 '끝남'으로 갈려 멀쩡한 날을 미수신으로 읽는다."""
    import os
    settled = os.environ.get("US_SETTLED_DATE", "").strip() or last_complete_date()
    return bool(last) and last < session <= settled and is_scheduled_session(session)


def missed_between(last, session):
    """v51: 시세 최신일 last 와 세션 session 사이(양 끝 제외)에 낀 달력상 거래일 목록 — 휴장일·장중 실행이라도 그 앞 세션이 비어 있으면 드러나게."""
    d, out = dt.date(int(last[:4]), int(last[4:6]), int(last[6:])) + dt.timedelta(days=1), []
    while (k := d.strftime("%Y%m%d")) < session:
        if is_scheduled_session(k):
            out.append(k)
        d += dt.timedelta(days=1)
    return out


def baseline(counts, day):
    """완전성 분모(v12): day 이전 BASELINE_WINDOW 관측일의 최대 행수. 앞선 날이 없으면 그날 행수."""
    prior = [counts[d] for d in sorted(counts) if d < day][-BASELINE_WINDOW:]
    return max(prior, default=counts.get(day, 0))


if __name__ == "__main__":
    # 워크플로용: ISO 요일(월=1 … 일=7) 출력 — 주간 백업 요일(RUN_DOW) 판정
    print(session_weekday() + 1)
