"""
us_analyst_collector.py — 애널리스트 추정치 스냅샷 + 등급·목표가 변경 이력 (v20, 2026-09-27, 관측 전용 · 점수 미투입)

왜: 가격 재조합으로는 개선이 안 나왔고(3회), 새 알파는 가격과 직교한 데이터에서만 기대된다(CLAUDE.md "반복 확인된 결론").
  애널리스트 추정치·등급 변화는 이 프로젝트에서 아직 안 본 재료다. 외부 문헌상 강한 신호로 알려져 있으나 여기서는 가설.

두 갈래(yfinance, 실측 2026-09-27 AAPL·LITE):
  ① eps_snapshot — eps_trend(현재/7·30·60·90일 전 EPS 추정) + eps_revisions(최근 7·30일 상향/하향 수) + 애널리스트 수.
     **현재값만 온다 → 소급 불가.** 오늘부터 매 세션 쌓아야 1년 뒤 쓸 수 있다(옵션 스냅샷과 같은 성격). 유동성 상위 + 관측 모델 종목.
  ② rating_changes — upgrades_downgrades: 증권사별 등급·목표가 변경 **이력 전체가 시각과 함께 온다**(AAPL 2012~ 972건).
     → 소급 가능. 회당 HIST_PER_RUN 종목씩 순환하며 받고, REFRESH_DAYS 가 지나면 다시 받아 새 이벤트를 추가(INSERT OR IGNORE).
PIT: rating_changes.ts = 이벤트 시각(그대로 사용). eps_snapshot.date = 세션 날짜(us_calendar). 실제 수집 시각은 시기마다 다르다 —
  2026-09-28~12-10 은 다음 날 새벽~오전 ET(GitHub 스케줄 지연), 12-14 세션부터는 다음 날 새벽 ET 03:17 겨울·04:17 여름(v29 외부 크론).
  12-11 세션만 같은 날 저녁 21:17 ET 에 한 번 시도됐다(빈 응답). v34 부터 run_log.started_utc 에 스냅샷을 받기 시작한 시각(UTC)을 남긴다
  (그 전 행은 NULL — 지난 시각은 research/collect_times_20261220.csv 의 실행 시작 시각으로 본다).
  연구에서는 **그 다음 거래일 앵커부터** 쓴다(스냅샷에 마감 뒤 변경이 섞일 수 있음).
비치명: 종목별 예외는 건너뛰고 세고, 연속 실패가 STOP_AFTER_FAILS 에 닿으면 중단(차단 의심). 시간 예산 BUDGET_SEC.
v27(2026-12-12): 야후가 막으면 yfinance 는 예외 대신 **빈 표**를 준다 → 예외 카운터로는 못 잡고 300종목을 다 돈 뒤에야 알았다
  (실측 12-01·12-09·12-10 '이력 300종목 전부 0건'). 빈 응답이 EMPTY_STREAK_STOP 번 이어지면
  스냅샷은 바로 중단하고, 이력은 '자료가 확실히 있는 종목'(probe_symbols)으로 확인해 그것도 비면 중단한다.
  원래 0건인 종목(커버리지 없음)이 몰린 것과 차단을 가르기 위한 확인이다 — 차단으로 본 구간은 history_done 에 적지 않는다.
  yfinance 로그는 찍지 않되 종류별(401·429)로 세어 한 줄로 남긴다(v20 의 CRITICAL 일괄 차단은 사유까지 지웠다).
v38(2026-12-22, 이슈 #19): 스냅샷이 **일부만** 들어온 날을 다룬다(정본 실측 10-13 419종목 · 11-13 115 · 11-17 366 — 평소 510 안팎).
  ① 보유율(그 세션에 표에 있는 대상 종목 / 대상)이 SNAP_COMPLETE_MIN 미만이면 `::error::` 한 줄 + SOFT_FAIL_ANALYST.
  ② 같은 세션을 다시 돌리면 보유율이 기준 이상일 때만 건너뛰고, 미만이면 **없는 종목만** 받는다(INSERT OR IGNORE — 이미 받은 값은 안 바뀐다).
     run_log 의 snap_ok·snap_fail 은 이번 실행이 센 값이 아니라 표에서 다시 센 값이다(다시 돌려도 0 으로 덮이지 않는다).
  ③ 1차에서 빈 응답·예외였던 종목을 끝에서 한 번 더 받는다(2차 — 옵션 v30 과 같은 모양). 1차가 중간에 멈춘 날은 하지 않는다.
v43(2026-12-24, 이슈 #19): 스냅샷을 받기 전에 확인 종목으로 야후 크럼이 살아 있는지 보고, 거부되면 **새 세션으로 크럼을 다시 받으며 기다린다**.
  실측(실행 9개 로그): 시총 순환 수집 1~2분 뒤에 이 단계가 시작한 실행은 5회 모두 크럼 요청이 429 → 요청 전부 401 → 0종목,
  사이에 옵션 수집이 10~15분 돈 실행은 4회 모두 511~513종목. v41 로 새벽 실행이 옵션을 건너뛰면서 앞의 조건이 매일 성립하게 됐다.
  yfinance 1.7.0 은 크럼 요청이 429 를 받으면 그 응답 문구를 크럼으로 저장한다(data.py `_get_crumb_basic`) — 같은 세션으로는 다시 받지 못한다.
v45(2026-12-24, 이슈 #7): ① 등급 이력만 받는 실행(휴장일 가드 · 이미 받은 세션의 재실행)도 시작 확인이 비면 같은 크럼 대기를 거친다 — 종전엔 기다리지 않고
  '시작 확인 종목 빈 응답'으로 끝나 실패 알림이 갔다(실측 12-16 · 12-23 정시 실행). 스냅샷 쪽에서 이미 확인·대기한 실행은 다시 기다리지 않는다.
  ② 문구: 스냅샷이 0종목인 날의 오류 줄이 예외로 실패한 날에도 '전부 빈 응답'이던 것을 실제대로(전부 예외 / 빈 응답 · 예외 건수),
     확인 종목이 하나도 없는 DB 에서 '확인 종목도 빈 응답(확인 종목 없음)'이던 것을 '확인할 종목 없음'으로.
v51(2026-12-26, 이슈 #10 · #3): ① 시세가 안 왔어도 거래소 달력상 거래일이고 그 세션이 끝났으면 추정치를 받는다(종전엔 '휴장일'로 건너뛰어 12-22 세션을 잃었다).
  ② 등급 이력이 어디까지 왔는지(이번에 받은 이벤트의 최신 시각)를 로그에 남긴다 — 야후 서버마다 끝나는 날이 다르다(12-26 실측: 서버 이름 usw2 는 12-09 · use1 은 11-12, 한국이 붙는 sg3 은 12-23 이벤트까지 확인).
v56(2026-12-31, 이슈 #3): 이력 순환 전에 확인 종목(이벤트가 잦은 FRESH_PROBE_N 개)의 최신 이벤트를 본다. 전부 STALE_DAYS 일보다 오래됐으면
  옛 자료를 주는 서버에 붙은 것으로 보고 그 실행의 이력 순환만 건너뛴다(한 줄 안내 · 실패 알림 아님 · history_done 미기록). 추정치 스냅샷은 그대로 받는다.

사용:
    python us_analyst_collector.py                 # 스냅샷(휴장일이면 생략) + 이력 순환
    python us_analyst_collector.py --self-test     # 오프라인 파서·저장 검증(네트워크 0)
"""
import argparse
import datetime as dt
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
DB = DATA_DIR / "us_analyst.db"
OHLCV_DB = DATA_DIR / "us_ohlcv.db"

SNAP_TOP_N = 500          # 스냅샷 대상: 유동성 상위 500 ∪ 관측 모델 종목(옵션 첫 적재와 같은 보수적 시작 — 실측 뒤 확대)
HIST_PER_RUN = 300        # 이력 순환: 회당 종목 수(가드 유니버스 ~3,400 → 약 12회에 한 바퀴)
REFRESH_DAYS = 30         # 이력을 다시 받는 주기(새 등급 변경 추가) — 월 1회면 이벤트 누락 없이 요청량을 줄인다
BUDGET_SEC = 1200         # 전체 시간 예산(20분) — 스냅샷 먼저(소급 불가), 남는 시간에 이력
STOP_AFTER_FAILS = 40     # 연속 실패가 이만큼이면 차단 의심으로 중단(나머지는 다음 실행)
PAUSE_SEC = 0.3           # 종목 간 대기
# v27: 빈 응답이 연속 이만큼이면 차단 의심. 근거(실측 로그): 스냅샷 정상 실행의 빈 응답 2/514(12-08),
#   이력은 받은 3,668종목 중 565개(약 15%)가 원래 0건(12-10) — 독립이면 20연속은 사실상 안 나오지만
#   몰려 있을 수 있어 이력 쪽은 프로브로 한 번 더 확인한다.
EMPTY_STREAK_STOP = 20
# v38: 스냅샷 보유율(그 세션에 표에 있는 대상 종목 / 대상) 기준 — 미만이면 실패 알림, 같은 세션 재실행 때 없는 종목을 이어받는다.
#   근거(정본 12-19 판 run_log 51일): 부분 수집일 0.224(11-13) · 0.718(11-17) · 0.815(10-13), 나머지 47일은 0.996 이상.
#   옵션의 0.8 을 그대로 쓰면 10-13(관측 모델 종목 전부 결손)을 놓친다. 0.82~0.99 어느 값이든 지난 51일의 판정은 같다.
SNAP_COMPLETE_MIN = 0.95
# v38: 2차 수집에서 연속 이만큼 못 받으면 아직 막혀 있는 것으로 보고 그만둔다(옵션 v30 의 SECOND_PASS_GIVEUP 과 같은 값).
#   근거(같은 51일): 정상일에 원래 추정치가 없어 비는 종목은 대상 514 안팎 중 1~4개 — 20연속은 차단이 이어진다는 뜻.
SNAP_SECOND_PASS_GIVEUP = 20
# v57: 내용이 새로운지 — 앞 세션과 견줘 현재 추정(eps_cur)이 바뀐 행의 비율. 이보다 작은 세션이 이틀 이어지면 알린다.
#   근거(정본 12-30 판, 55개 비교): 20261104 0.04 · 20261224 0.03 · 20261228 0.03 · 20261229 0.02, 그다음이 20261127 0.07 · 20261105 0.08, 나머지는 0.12 이상.
#   같은 자료에서 고른 값이라 연말처럼 조용한 때 거짓 알림이 날 수 있다. 하루만 낮은 날은 줄만 남긴다. 겹치는 행이 적은 날(부분 수집)은 판단하지 않는다.
EPS_MOVED_MIN = 0.05
MOVED_MIN_ROWS = 1000
# v43: 크럼이 거부될 때 새 세션으로 다시 받아 보는 간격(초)과 대기 횟수. 근거(위 실행 9개): 순환 수집 뒤 1~2분에는 5회 모두 거부,
#   10~15분 뒤에는 4회 모두 정상 — 그 사이 어디서 풀리는지는 모른다. 3분 30초 간격 5번이면 17분 30초까지 본다(사용자 지정 12-24: 3~4분 간격 · 총 18~20분 안쪽).
#   워크플로의 이 스텝 제한은 45분 — 대기 17.5분 + 수집 예산 BUDGET_SEC 20분 + 여유.
CRUMB_RETRY_SEC = 210
CRUMB_RETRY_MAX = 5
PROBE_N = 3               # v27: 차단 확인에 쓰는 종목 수(등급 이력이 가장 많은 종목) — 하나만 쓰면 그 종목 사정에 전체가 걸린다
# v56(이슈 #3): 옛 자료를 주는 서버 가리기 — 확인 종목 전부의 최신 이벤트가 STALE_DAYS 일보다 오래되면 이력 순환을 건너뛴다.
#   근거(정본 12-26 판, 정상 구간 2023-07~2026-11-12 · 이벤트가 많은 순): 이벤트 사이 최대 공백이 3종목이면 23.3일, 5종목이면 6.9일 → 5종목 · 그 두 배인 14일.
#   같은 구간 1,231일을 하루씩 돌려 보면 '멈춤'으로 잘못 보는 날 0일, 1,044일은 첫 종목에서 끝난다. 서버의 끝이 14일 안쪽으로 늦는 것은 가리지 않는다.
FRESH_PROBE_N = 5
STALE_DAYS = 14
LOG_FIRST_CHARS = 160     # v27: yfinance 로그 요약에 남기는 첫 줄 길이

DDL = [
    """CREATE TABLE IF NOT EXISTS eps_snapshot (
        date TEXT NOT NULL, symbol TEXT NOT NULL, period TEXT NOT NULL,
        eps_cur REAL, eps_7d REAL, eps_30d REAL, eps_60d REAL, eps_90d REAL,
        up7 INTEGER, up30 INTEGER, down7 INTEGER, down30 INTEGER, n_analysts INTEGER,
        PRIMARY KEY (date, symbol, period))""",
    """CREATE TABLE IF NOT EXISTS rating_changes (
        symbol TEXT NOT NULL, ts TEXT NOT NULL, firm TEXT NOT NULL,
        to_grade TEXT, from_grade TEXT, action TEXT,
        pt_action TEXT, pt_current REAL, pt_prior REAL,
        PRIMARY KEY (symbol, ts, firm))""",
    "CREATE INDEX IF NOT EXISTS ix_rating_ts ON rating_changes(ts)",
    "CREATE TABLE IF NOT EXISTS history_done (symbol TEXT PRIMARY KEY, fetched TEXT, n INTEGER)",
    """CREATE TABLE IF NOT EXISTS run_log (
        date TEXT PRIMARY KEY, snap_ok INTEGER, snap_fail INTEGER, hist_ok INTEGER, hist_fail INTEGER, seconds REAL,
        started_utc TEXT)""",
]
# v34: 기존 DB 의 run_log 에 started_utc 추가(없을 때만) — 그 전 행은 NULL 로 남긴다
MIGRATIONS = ["ALTER TABLE run_log ADD COLUMN started_utc TEXT"]


def apply_ddl(con):
    for d in DDL:
        con.execute(d)
    for m in MIGRATIONS:
        try:
            con.execute(m)
        except sqlite3.OperationalError:
            pass   # 이미 있음


def write_run_log(con, today8, ok_s, fail_s, ok_h, fail_h, secs, snap_started):
    """run_log 한 행(세션당 하나, 다시 돌리면 덮는다). v34: 열 이름을 적어 넣고 started_utc 를 함께 남긴다.
    started_utc = **그 세션의 eps_snapshot 을 받기 시작한 시각(UTC)**. 이번 실행이 스냅샷을 받지 않았으면(snap_started None —
    이미 있음·휴장일) 앞선 실행이 적어 둔 값을 지우지 않는다. 나머지 열은 종전처럼 이번 실행 값으로 덮는다.
    v38: 부르는 쪽(run)이 ok_s·fail_s 에 '표에서 다시 센 값'을 넘긴다 — 이 함수는 받은 값을 그대로 적는다."""
    if snap_started is None:
        row = con.execute("SELECT started_utc FROM run_log WHERE date=?", (today8,)).fetchone()
        snap_started = row[0] if row else None
    con.execute("""INSERT OR REPLACE INTO run_log (date, snap_ok, snap_fail, hist_ok, hist_fail, seconds, started_utc)
                   VALUES (?,?,?,?,?,?,?)""", (today8, ok_s, fail_s, ok_h, fail_h, round(secs, 1), snap_started))


def _num(v):
    try:
        v = float(v)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def parse_eps(trend, revisions, estimate):
    """(period, eps_cur, eps_7d, eps_30d, eps_60d, eps_90d, up7, up30, down7, down30, n_analysts) 목록.
    세 표 모두 index = 기간('0q','+1q','0y','+1y'). 열 이름은 yfinance 1.x 실측(대소문자 섞임 — downLast7Days)."""
    out = []
    if trend is None or not hasattr(trend, "index") or len(trend) == 0:
        return out
    for per in trend.index:
        t = trend.loc[per]
        r = revisions.loc[per] if revisions is not None and hasattr(revisions, "index") and per in revisions.index else {}
        e = estimate.loc[per] if estimate is not None and hasattr(estimate, "index") and per in estimate.index else {}
        g = (lambda row, *ks: next((_num(row.get(k)) for k in ks if hasattr(row, "get") and k in row), None))
        n_an = g(e, "numberOfAnalysts")
        out.append((str(per), g(t, "current"), g(t, "7daysAgo"), g(t, "30daysAgo"), g(t, "60daysAgo"), g(t, "90daysAgo"),
                    g(r, "upLast7days"), g(r, "upLast30days"), g(r, "downLast7Days", "downLast7days"), g(r, "downLast30days"),
                    int(n_an) if n_an is not None else None))
    return out


def parse_ud(df, now=None):
    """upgrades_downgrades(index=시각) → (ts ISO, firm, to, from, action, pt_action, pt_current, pt_prior) 목록.
    수집 시각보다 뒤의 이벤트는 버린다 — 실측 AMR 2026-10-05(수집 09-27) 같은 미래 시각이 섞이면 연구에 미래 정보가 된다."""
    out = []
    if df is None or not hasattr(df, "iterrows") or len(df) == 0:
        return out
    limit = (now or dt.datetime.utcnow()).strftime("%Y-%m-%dT%H:%M:%S")
    for ts, r in df.iterrows():
        firm = str(r.get("Firm") or "").strip()
        iso = str(ts)[:19].replace(" ", "T")
        if not firm or iso > limit:
            continue
        out.append((iso, firm, r.get("ToGrade") or None, r.get("FromGrade") or None,
                    r.get("Action") or None, r.get("priceTargetAction") or None,
                    _num(r.get("currentPriceTarget")), _num(r.get("priorPriceTarget"))))
    return out


def _soft_fail(tag):
    """v21: 비치명으로 삼킨 실패를 워크플로 실패 알림에 알린다(GITHUB_ENV 에 SOFT_FAIL_<tag>=1). 로컬 실행에선 아무것도 안 함.
    스크립트가 예외를 삼키고 exit 0 으로 끝나면 continue-on-error 스텝의 outcome 이 success 라 알림 조건이 못 잡았다."""
    p = os.environ.get("GITHUB_ENV")
    if p:
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"SOFT_FAIL_{tag}=1\n")


def history_queue(con, symbols, today, limit=None):
    """이력을 받을 종목: 한 번도 안 받은 것 → 오래전에 받은 것 순. REFRESH_DAYS 안에 받은 것은 제외."""
    limit = HIST_PER_RUN if limit is None else limit
    done = dict(con.execute("SELECT symbol, fetched FROM history_done"))
    cutoff = (today - dt.timedelta(days=REFRESH_DAYS)).isoformat()
    todo = [s for s in symbols if done.get(s, "") < cutoff]
    todo.sort(key=lambda s: (s in done, done.get(s, ""), s))
    return todo[:limit]


def guard_universe():
    """가드 통과 유니버스 = 최신 us_mus_v0 기록 종목(점수 매겨진 종목)."""
    if not OHLCV_DB.exists():
        return []
    c = sqlite3.connect(f"file:{OHLCV_DB.as_posix()}?mode=ro", uri=True)
    try:
        return [s for (s,) in c.execute(
            "SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=(SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0') ORDER BY rank")]
    except sqlite3.OperationalError:
        return []
    finally:
        c.close()


class YfLogTally(logging.Handler):
    """v27: yfinance 로거 출력을 찍지 않고 종류별로 센다. 종목마다 찍히는 '자료 없음' 경고가 로그를 덮지 않게 하면서
    차단 사유(401·429)는 실행당 한 줄로 남긴다."""
    KINDS = (("429", ("429", "too many requests", "rate-limit", "rate limit")),
             ("401", ("401", "unauthorized", "invalid crumb")))

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.counts, self.first = {}, {}

    def emit(self, record):
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        low = msg.lower()
        kind = next((k for k, pats in self.KINDS if any(p in low for p in pats)), "기타")
        self.counts[kind] = self.counts.get(kind, 0) + 1
        self.first.setdefault(kind, " ".join(msg.split())[:LOG_FIRST_CHARS])

    def summary(self):
        c = self.counts
        line = f"[야후 로그] 429 {c.get('429', 0)}건 · 401 {c.get('401', 0)}건 · 기타 {c.get('기타', 0)}건"
        first = self.first.get("429") or self.first.get("401")
        return line + (f" — 첫 줄: {first}" if first else "")


def probe_symbols(con, universe=None, n=None):
    """v27: 차단 확인용 종목 — 등급 이력이 가장 많은 n개(자료가 있는 것이 확실하다). 아직 이력이 없으면 빈 목록.
    v28: universe(지금 점수가 매겨지는 종목)를 주면 그 안에서 고른다 — 상장폐지·티커 변경된 종목이 뽑히면
    그 종목이 비었다는 이유로 매일 '차단'으로 본다. 겹치는 종목이 하나도 없으면 전체에서 고른다."""
    n = PROBE_N if n is None else n
    ranked = [s for (s,) in con.execute("SELECT symbol FROM rating_changes GROUP BY symbol ORDER BY COUNT(*) DESC, symbol")]
    if universe:
        inside = set(universe)
        picked = [s for s in ranked if s in inside][:n]
        if picked:
            return picked
    return ranked[:n]


def _count_exc(exc, e):
    """v28: 예외 종류별 건수 — 429 는 로그가 아니라 예외(YFRateLimitError)로 올 수 있어 로그 집계만으로는 0건으로 보인다."""
    if exc is not None:
        k = type(e).__name__
        exc[k] = exc.get(k, 0) + 1


def probe_ok(fetch, symbols, exc=None):
    """v27: symbols 중 하나라도 등급 이력이 오면 True(정상), 전부 비면 False(차단 의심), 확인할 종목이 없으면 None."""
    if not symbols:
        return None
    for s in symbols:
        try:
            if parse_ud(fetch(s)):
                return True
        except Exception as e:
            _count_exc(exc, e)
        time.sleep(PAUSE_SEC)
    return False


def stale_history(fetch, symbols, exc=None, now=None):
    """v56: 지금 붙은 야후 서버가 옛 등급 이력을 주나. symbols 를 앞에서부터 받아 STALE_DAYS 일 안의 이벤트가 하나라도 있으면 거기서 끝낸다(정상일은 대개 요청 1회).
    → 전부 오래됐으면 그중 가장 늦은 이벤트 시각, 아니면 ''. 종목이 모자라거나 하나라도 빈 응답 · 예외면 판단하지 않는다('' — 종전대로 순환)."""
    if len(symbols) < FRESH_PROBE_N:
        return ""
    now = now or dt.datetime.utcnow()
    cutoff = (now - dt.timedelta(days=STALE_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    last = ""
    for s in symbols:
        try:
            rows = parse_ud(fetch(s), now)
        except Exception as e:
            _count_exc(exc, e)
            return ""
        last = max([last] + [r[0] for r in rows])
        if not rows or last >= cutoff:
            return ""
        time.sleep(PAUSE_SEC)
    return last


def reset_yahoo_session():
    """v43: yfinance 의 세션·쿠키·크럼을 버리고 새 세션으로 바꾼다 → 다음 요청이 쿠키와 크럼을 처음부터 다시 받는다. → 성공 여부.
    디스크의 쿠키 캐시도 지운다(같은 러너의 앞 수집기들이 쓰던 쿠키가 거기 남아 있어, 안 지우면 새 세션이 그 쿠키를 다시 읽는다).
    yfinance 내부 속성을 건드린다(requirements.txt 가 1.7.0 으로 고정) — 구조가 달라 실패하면 알리고 False."""
    try:
        from yfinance import cache as yf_cache
        from yfinance.data import YfData
        try:
            from yfinance._http import new_session
            sess = new_session()
        except ImportError:   # _http 모듈이 없는 판(1.4 등)
            from curl_cffi import requests as curl_requests
            sess = curl_requests.Session(impersonate="chrome")
        try:
            yf_cache.get_cookie_cache().store("curlCffi", None)
        except Exception:
            pass   # 캐시를 못 지워도 세션·크럼은 새로 받는다
        d = YfData()
        d._set_session(sess)
        with d._cookie_lock:
            d._cookie, d._crumb, d._cookie_strategy = None, None, "basic"
        return True
    except Exception as e:
        print(f"  ⚠️ 야후 세션 초기화 실패(비치명): {type(e).__name__}: {e}")
        return False


def wait_for_crumb(fetch, probes, exc=None, reset=None, sleep=None, failed=False):
    """v43: 스냅샷 전에 확인 종목(자료가 확실히 있는 종목)으로 크럼이 살아 있는지 본다. fetch(s) → upgrades_downgrades 표.
    비면 새 세션으로 바꿔 곧바로 한 번, 그래도 비면 CRUMB_RETRY_SEC 초 간격으로 CRUMB_RETRY_MAX 번까지 다시 받아 본다.
    기다리는 동안은 확인 종목 하나만 부른다(실패한 요청마다 크럼 요청이 두 번 더 나간다 — 제한을 덜 건드리려고).
    → (True 정상 | False 끝내 거부 | None 확인할 종목 없음, 새 세션으로 받아 본 횟수, 기다린 초). 정상일은 요청 1회 · 출력 없음.
    v45: failed=True 면 부르는 쪽이 방금 확인 종목 전부가 빈 것을 본 것이다 — 처음 확인을 건너뛰고 곧바로 새 세션부터."""
    if not probes:
        return None, 0, 0
    if not failed and probe_ok(fetch, probes, exc):
        return True, 0, 0
    reset, sleep = reset or reset_yahoo_session, sleep or time.sleep
    print(f"⏳ 확인 종목({', '.join(probes)})이 빈 응답 — 야후 크럼 거부로 보고 새 세션으로 다시 받는다(최대 {CRUMB_RETRY_MAX + 1}회 · {CRUMB_RETRY_SEC}초 간격)")
    waited = 0
    for i in range(CRUMB_RETRY_MAX + 1):
        if i:
            sleep(CRUMB_RETRY_SEC)
            waited += CRUMB_RETRY_SEC
        reset()
        if probe_ok(fetch, probes[:1], exc):
            print(f"✅ 야후 크럼 확보 — 새 세션 {i + 1}회째 · 대기 {waited}초")
            return True, i + 1, waited
        print(f"  … 새 세션 {i + 1}회째도 빈 응답(대기 누적 {waited}초)")
    # v45: 이력 순환 쪽(failed=True)은 여기서 끝낸다 — 수집을 시도하는 것은 스냅샷 쪽뿐이다
    print(f"⚠️ 새 세션 {CRUMB_RETRY_MAX + 1}회 · {waited}초를 기다려도 크럼 거부 — " + ("이력 수집은 하지 않는다" if failed else "그대로 수집을 시도한다"))
    return False, CRUMB_RETRY_MAX + 1, waited


def collect_snapshot(con, symbols, fetch, today8, t0, confirm=None, missed=None):
    """① eps_snapshot 적재. fetch(s) → (eps_trend, eps_revisions, earnings_estimate).
    v28: 빈 응답이 EMPTY_STREAK_STOP 번 이어져도 confirm() 이 False(확인 종목도 빈 응답)일 때만 멈춘다.
    스냅샷은 소급 불가라, 추정치 없는 종목이 목록 앞쪽에 몰린 것을 차단으로 잘못 보면 그날 분을 통째로 잃는다.
    confirm 이 없거나 True/None(확인할 종목 없음)이면 계속 돈다(v27 이전과 같은 동작).
    돌려주는 값: (성공 수, 없음/실패 수, 중단 사유 — 없으면 '', 차단으로 봤는지, 예외 종류별 건수).
    v38: missed(목록)를 주면 빈 응답·예외였던 종목을 순서대로 담는다(2차 수집 대상)."""
    ok = fail = streak = empty_streak = 0
    stop, blocked, exc = "", False, {}
    for s in symbols:
        if time.time() - t0 > BUDGET_SEC:
            stop = "시간 예산"
            break
        if streak >= STOP_AFTER_FAILS:
            stop = f"연속 예외 {STOP_AFTER_FAILS}회"
            break
        try:
            rows = parse_eps(*fetch(s))
            if rows:
                con.executemany("INSERT OR IGNORE INTO eps_snapshot VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                [(today8, s) + r for r in rows])
                ok += 1
                streak = empty_streak = 0
            else:
                fail += 1   # 추정치 없는 종목(소형주)도 있다 — 예외 연속으로는 세지 않고 빈 응답 연속으로만 센다
                empty_streak += 1
                if missed is not None:
                    missed.append(s)
                if empty_streak >= EMPTY_STREAK_STOP:   # v27: 빈 표는 예외가 아니라 위 카운터로 안 잡혔다
                    if confirm is not None and confirm() is False:
                        stop, blocked = f"연속 빈 응답 {EMPTY_STREAK_STOP}회 · 확인 종목도 빈 응답", True
                        break
                    empty_streak = 0   # 확인 종목은 온다(또는 확인 불가) — 원래 없는 종목이 몰린 것으로 보고 계속
        except Exception as e:
            fail += 1
            streak += 1
            _count_exc(exc, e)
            if missed is not None:
                missed.append(s)
        time.sleep(PAUSE_SEC)
    con.commit()
    return ok, fail, stop, blocked, exc


def retry_snapshot(con, missed, fetch, today8, t0):
    """v38: 2차 수집 — 1차에서 빈 응답·예외였던 종목을 한 번씩 더 받는다(옵션 v30 collect_universe 의 2차와 같은 규칙).
    왜: 부분 수집일 10-13·11-13 은 목록 앞머리(관측 모델 종목)가 통째로 비었다 — 옵션에서 v30 이 고친 모양과 같다.
    연속 SNAP_SECOND_PASS_GIVEUP 종목을 못 받거나 시간 예산이 끝나면 그만둔다.
    돌려주는 값: (회복한 종목 수, 다시 받아 본 종목 수, 중단 사유 — 없으면 '', 예외 종류별 건수)."""
    recovered = tried = streak = 0
    stop, exc = "", {}
    for s in missed:
        if time.time() - t0 > BUDGET_SEC:
            stop = "시간 예산"
            break
        if streak >= SNAP_SECOND_PASS_GIVEUP:
            stop = f"연속 {SNAP_SECOND_PASS_GIVEUP}종목 실패(아직 막혀 있음)"
            break
        tried += 1
        rows = []
        try:
            rows = parse_eps(*fetch(s))
            if rows:
                con.executemany("INSERT OR IGNORE INTO eps_snapshot VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                [(today8, s) + r for r in rows])
        except Exception as e:
            rows = []
            _count_exc(exc, e)
        if rows:
            recovered += 1
            streak = 0
        else:
            streak += 1
        time.sleep(PAUSE_SEC)
    con.commit()
    return recovered, tried, stop, exc


def snap_held(con, today8):
    """v38: 그 세션에 eps_snapshot 행이 있는 종목 집합."""
    return {s for (s,) in con.execute("SELECT DISTINCT symbol FROM eps_snapshot WHERE date=?", (today8,))}


def moved_share(con, day8):
    """v57: 앞 세션과 겹치는 행 중 바뀐 비율 → (앞 세션, 겹치는 행 수, 현재 추정이 바뀐 비율, 상향·하향 건수 4열이 바뀐 비율). 견줄 것이 없으면 None. 읽기만 한다.
    왜: 받은 종목 수는 정상인데 내용이 거의 그대로인 날도 '성공 510' 으로만 남았다(건수 4열은 몇 주씩 멈춰 있기도 하다)."""
    prev = con.execute("SELECT MAX(date) FROM eps_snapshot WHERE date<?", (day8,)).fetchone()[0]
    if not prev:
        return None
    n, cur, cnt = con.execute("""SELECT COUNT(*), SUM(a.eps_cur IS NOT b.eps_cur),
                                         SUM(a.up7 IS NOT b.up7 OR a.up30 IS NOT b.up30 OR a.down7 IS NOT b.down7 OR a.down30 IS NOT b.down30)
                                  FROM eps_snapshot a JOIN eps_snapshot b ON b.date=? AND b.symbol=a.symbol AND b.period=a.period WHERE a.date=?""", (prev, day8)).fetchone()
    return (prev, n, cur / n, cnt / n) if n else None


def still_days(con, day8):
    """day8 부터 거꾸로, 현재 추정이 거의 안 바뀐(EPS_MOVED_MIN 미만) 세션이 몇 개 이어지나(최대 2까지만 센다)."""
    k = 0
    while k < 2:
        m = moved_share(con, day8)
        if not m or m[1] < MOVED_MIN_ROWS or m[2] >= EPS_MOVED_MIN:
            break
        k, day8 = k + 1, m[0]
    return k


def snapshot_step(con, target, fetch, today8, t0, confirm, started):
    """v38: ① 스냅샷 한 단계 — 건너뛰기·이어받기 판단, 1차·2차 수집, 로그·실패 알림, run_log 에 적을 값까지.
    target = 이번 세션의 대상 종목(휴장일 가드에 걸린 실행은 run() 이 이 함수를 부르지 않는다).
    돌려주는 dict: ok·fail(run_log 에 적을 값 — 표에서 다시 센 보유 종목 수 · 대상 중 없는 종목 수) · snap_started(v34) · blocked · exc."""
    out = {"ok": 0, "fail": 0, "snap_started": None, "blocked": False, "exc": {}}
    if not target:
        return out
    n_t = len(target)
    held = snap_held(con, today8)
    todo = [s for s in target if s not in held]

    def recount():
        h = snap_held(con, today8)
        n_in = sum(1 for s in target if s in h)
        out["ok"], out["fail"] = len(h), n_t - n_in
        return n_in

    if held:
        n_in = n_t - len(todo)
        if n_in / n_t >= SNAP_COMPLETE_MIN:
            print(f"⏭ 애널리스트 스냅샷 {today8} 이미 있음(보유 {n_in}/{n_t} = {n_in / n_t:.1%} ≥ {SNAP_COMPLETE_MIN:.0%}) — 같은 세션 재실행은 건너뜀")
            recount()
            return out
        print(f"↻ 애널리스트 스냅샷 {today8} 이어받기 — 보유 {n_in}/{n_t} = {n_in / n_t:.1%} < {SNAP_COMPLETE_MIN:.0%}, 없는 {len(todo)}종목만 받는다(이미 받은 값은 그대로)")
        # v34: started_utc 는 첫 수집 시각을 유지한다 — 앞선 값이 없을 때만 이번 시각
        prev = con.execute("SELECT started_utc FROM run_log WHERE date=?", (today8,)).fetchone()
        out["snap_started"] = None if (prev and prev[0]) else started
    else:
        out["snap_started"] = started
    missed = []
    ok_s, fail_s, stop_s, blocked, exc = collect_snapshot(con, todo, fetch, today8, t0, confirm, missed)
    n_exc1, kinds1 = sum(exc.values()), " · ".join(f"{k} {v}건" for k, v in sorted(exc.items(), key=lambda kv: (-kv[1], kv[0])))   # v45: 1차의 예외(오류 줄 문구용)
    out["blocked"], out["exc"] = blocked, exc
    if missed and not stop_s:   # 1차가 중간에 멈춘 날(차단 확인·연속 예외·시간 예산)은 2차를 하지 않는다
        rec, tried, stop2, exc2 = retry_snapshot(con, missed, fetch, today8, t0)
        ok_s, fail_s = ok_s + rec, fail_s - rec
        for k, v in exc2.items():
            exc[k] = exc.get(k, 0) + v
        if rec or stop2:   # 정상일(원래 추정치가 없는 1~4종목만 다시 받아 본 날)은 줄을 찍지 않는다
            print(f"↻ 2차 수집: 1차에서 못 받은 {len(missed)}종목 중 {tried}종목 재시도 → {rec}종목 회복" + (f" · 중단: {stop2}" if stop2 else ""))
    print(f"💾 eps_snapshot {today8}: 성공 {ok_s} · 없음/실패 {fail_s} (대상 {len(todo)} · 시작 {started})" + (f" · 중단: {stop_s}" if stop_s else ""))
    n_in = recount()
    if ok_s == 0:   # v21: 유동성 상위 종목이 전부 빈 응답 = 차단·형식 변경 의심(빈 표는 예외가 아니라 연속 실패로 안 잡혔다)
        # v45: 예외로 실패한 날에도 '전부 빈 응답'으로 찍혔다(이슈 #7 3) — 빈 응답만인 날의 문구는 그대로
        what = "전부 빈 응답" if not n_exc1 else (f"전부 예외({kinds1})" if n_exc1 >= fail_s else f"전부 실패(빈 응답 {fail_s - n_exc1} · 예외 {n_exc1}: {kinds1})")
        print(f"::error::❌ 애널리스트 스냅샷 {today8} {what}(시도 {fail_s}/{len(todo)}종목) — 야후 차단/형식 변경 의심")
        _soft_fail("ANALYST")
    elif blocked:   # v27: 받다가 막힌 경우 — 남은 종목의 이 날짜분은 소급 불가
        print(f"::error::❌ 애널리스트 스냅샷 {today8} {ok_s}종목 뒤 {stop_s} — 야후 차단 의심, 남은 종목은 이 날짜분 결손")
        _soft_fail("ANALYST")
    elif stop_s.startswith("연속 예외"):
        print(f"::error::❌ 애널리스트 스냅샷 {today8} {stop_s}로 중단 — 야후 차단/크럼 의심(비치명)")
        _soft_fail("ANALYST")
    elif n_in / n_t < SNAP_COMPLETE_MIN:   # v38: '조금은 받은 날'(실측 115/513)·시간 예산에 잘린 날 — 위 셋 어디에도 안 걸렸다
        print(f"::error::❌ 애널리스트 스냅샷 {today8} 보유 {n_in}/{n_t} = {n_in / n_t:.1%} < {SNAP_COMPLETE_MIN:.0%} — 이 날짜분 결손(소급 불가). "
              f"같은 세션을 다시 돌리면 없는 종목만 받는다")
        _soft_fail("ANALYST")
    m = moved_share(con, today8) if ok_s else None
    if m:
        print(f"  [추정치 변화] 앞 세션 {m[0]} 대비 현재 추정이 바뀐 행 {m[2]:.1%} · 상향·하향 건수가 바뀐 행 {m[3]:.1%} (겹치는 {m[1]:,}행)")
        if still_days(con, today8) >= 2:
            print(f"::error::❌ 애널리스트 스냅샷 {today8} — 현재 추정이 이틀째 거의 그대로({m[2]:.1%} < {EPS_MOVED_MIN:.0%}). 연휴가 아니면 야후가 옛 자료를 주는 것으로 의심"
                  "(받은 값은 그대로 둔다 — 이 날짜를 '변경 없음'으로 읽지 않는다)")
            _soft_fail("ANALYST")
    return out


def collect_history(con, queue, fetch, probe_syms, now, t0):
    """② rating_changes 적재 + history_done 에 적을 행 결정. fetch(s) → upgrades_downgrades 표.
    0건 종목은 바로 '받음'으로 확정하지 않고 pending 에 둔다. 뒤에서 자료가 오거나 프로브가 통과하면 확정하고,
    빈 응답이 EMPTY_STREAK_STOP 번 이어진 뒤 프로브도 비면(또는 확인할 종목이 없으면) 차단으로 보고 그 구간을 버린다.
    돌려주는 dict: ok·fail·empty·n_new·done_rows·stop(중단 사유)·blocked·exc(예외 종류별 건수)."""
    ok = fail = empty = n_new = streak = empty_streak = 0
    done_rows, pending, stop, blocked, exc = [], [], "", False, {}
    last_ts = ""   # v51: 이번에 받은 이벤트 중 가장 늦은 시각(이슈 #3)
    for s in queue:
        if time.time() - t0 > BUDGET_SEC:
            stop = "시간 예산"
            break
        if streak >= STOP_AFTER_FAILS:
            stop = f"연속 예외 {STOP_AFTER_FAILS}회"
            break
        try:
            rows = parse_ud(fetch(s))
            if rows:   # v28: 저장도 try 안에서 — 한 종목의 저장 오류(묶을 수 없는 값 등)가 이력 수집 전체를 멈추지 않게(v27 에서 밖으로 나갔던 것)
                con.executemany("INSERT OR IGNORE INTO rating_changes VALUES (?,?,?,?,?,?,?,?,?)", [(s,) + r for r in rows])
        except Exception as e:
            fail += 1
            streak += 1
            _count_exc(exc, e)
            time.sleep(PAUSE_SEC)
            continue
        ok += 1
        streak = 0
        if rows:
            n_new += len(rows)
            last_ts = max(last_ts, max(r[0] for r in rows))
            done_rows += pending + [(s, now, len(rows))]   # 자료가 왔으니 앞의 0건은 차단이 아니었다
            pending, empty_streak = [], 0
        else:
            empty += 1
            empty_streak += 1
            pending.append((s, now, 0))
            if empty_streak >= EMPTY_STREAK_STOP:
                if probe_ok(fetch, probe_syms, exc):
                    done_rows += pending               # 원래 0건인 종목이 몰린 것 — 정상
                    pending, empty_streak = [], 0
                else:   # v45: 확인할 종목이 없는 DB(등급 이력이 아직 없음)는 문구를 실제대로
                    stop, blocked = f"연속 빈 응답 {EMPTY_STREAK_STOP}회 · " + ("확인 종목도 빈 응답" if probe_syms else "확인할 종목 없음"), True
                    break
        time.sleep(PAUSE_SEC)
    if pending and not blocked:
        # 마지막 자료 뒤에 남은 0건(임계 미만) — 끝 무렵에 막혔을 수 있으니 한 번 확인. 확인할 종목이 없으면(None) 종전처럼 기록
        if probe_ok(fetch, probe_syms, exc) is False:
            tail = f"끝 구간 빈 응답 {len(pending)}회 · 확인 종목도 빈 응답"
            stop, blocked = (f"{stop} · {tail}" if stop else tail), True   # v28: 앞서 멈춘 사유(시간 예산·연속 예외)를 지우지 않는다
        else:
            done_rows += pending
    return {"ok": ok, "fail": fail, "empty": empty, "n_new": n_new, "done_rows": done_rows, "stop": stop, "blocked": blocked, "exc": exc, "last_ts": last_ts}


def run(force=False):
    try:
        import yfinance as yf
    except ImportError:
        print("⚠️ yfinance 없음 — 생략(비치명)")
        return
    from us_calendar import quotes_late, session_date
    from us_options_collector import pick_universe, utc_stamp   # 유동성 상위 ∪ 관측 모델(거래일 정의 공용) · v34 수집 시각
    # ETF·우선주 등 '자료 없음(404)' 경고가 종목마다 찍혀 로그를 덮는다(실측) — 찍지 않고 세어서 끝에 한 줄로(v27)
    tally = YfLogTally()
    ylog = logging.getLogger("yfinance")
    ylog.addHandler(tally)
    ylog.setLevel(logging.WARNING)
    ylog.propagate = False
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    apply_ddl(con)
    t0, today8, started = time.time(), session_date(), utc_stamp()
    t_run = t0   # v43: run_log.seconds 는 크럼 대기까지 포함한 전체 시간, 시간 예산(t0)은 대기가 끝난 뒤부터 잰다
    ok_h = fail_h = 0

    # ① 스냅샷 — 소급 불가라 먼저. 휴장일(시세 최신 거래일 ≠ 세션 날짜)이면 생략
    oc = sqlite3.connect(f"file:{OHLCV_DB.as_posix()}?mode=ro", uri=True) if OHLCV_DB.exists() else None
    snap_syms, last = pick_universe(oc, SNAP_TOP_N) if oc else ([], None)
    if oc:
        oc.close()
    guarded = last != today8 and not force
    if guarded and quotes_late(today8, last):   # v51(이슈 #10): 추정치는 그날 시세와 무관하고 소급이 안 된다 — 휴장이 아니면 받는다
        guarded = False
        print(f"⚠️ 시세 최신 거래일은 {last} 이지만 세션 {today8} 은 거래소 달력상 거래일 — 시세 미수신으로 보고 추정치는 받는다(대상은 {last} 까지의 시세로 고름)")
    if guarded:
        print(f"⏭ 애널리스트 스냅샷 생략 — 시세 최신 거래일 {last} ≠ 세션 {today8}(휴장일/수집 전)")
        snap_syms = []

    def fetch_eps(s):
        t = yf.Ticker(s)
        return t.eps_trend, t.eps_revisions, t.earnings_estimate

    def fetch_ud(s):
        return yf.Ticker(s).upgrades_downgrades

    universe = guard_universe()
    probes = probe_symbols(con, universe)
    exc_all = {}

    def confirm():   # v28: 스냅샷이 빈 응답 연속일 때 '자료가 확실히 있는 종목'으로 차단 여부 확인
        return probe_ok(fetch_ud, probes, exc_all)

    # v43: 이번 실행이 스냅샷을 받아야 하면(대상이 있고 보유율이 기준 미만) 먼저 크럼을 확인하고, 거부되면 새 세션으로 다시 받으며 기다린다.
    #   휴장일 가드에 걸린 실행 · 이미 받은 세션의 재실행은 여기서는 확인하지 않는다(v45: 아래 이력 순환의 시작 확인에서 기다린다).
    crumb_called = False   # v45: 한 실행에서 크럼 대기는 한 번만
    if snap_syms:
        held0 = snap_held(con, today8)
        if sum(1 for s in snap_syms if s in held0) / len(snap_syms) < SNAP_COMPLETE_MIN:
            crumb_called = True
            _, n_reset, _ = wait_for_crumb(fetch_ud, probes, exc_all)
            if n_reset:   # 기다린 실행 — 시간 예산과 수집 시작 시각(v34)을 대기 뒤로 옮긴다
                t0, started = time.time(), utc_stamp()

    # v38: 건너뛰기·이어받기·2차 수집·알림은 snapshot_step 한 곳에서. run_log 의 스냅샷 수치는 표에서 다시 센 값이다.
    sn = snapshot_step(con, snap_syms, fetch_eps, today8, t0, confirm, started)
    ok_s, fail_s, snap_started, snap_blocked = sn["ok"], sn["fail"], sn["snap_started"], sn["blocked"]   # snap_started: v34 — 이번 실행이 스냅샷을 받을 때만
    if guarded or not snap_syms:   # 스냅샷을 보지 않은 실행(휴장일/수집 전) — 앞선 실행이 적어 둔 수치를 0 으로 덮지 않는다
        prev = con.execute("SELECT snap_ok, snap_fail FROM run_log WHERE date=?", (today8,)).fetchone()
        ok_s, fail_s = (prev[0] or 0, prev[1] or 0) if prev else (0, 0)
    for k, v in sn["exc"].items():
        exc_all[k] = exc_all.get(k, 0) + v

    # ② 이력 순환 — 남는 시간에
    queue = history_queue(con, universe, dt.date.today())
    now = dt.date.today().isoformat()
    h = {"ok": 0, "fail": 0, "empty": 0, "n_new": 0, "done_rows": [], "stop": "", "blocked": False, "exc": {}, "last_ts": ""}
    if snap_blocked:
        h["stop"] = "스냅샷에서 차단 확인 — 이력 생략"   # 오류 줄은 위에서 이미 냈다
    else:
        ready = probe_ok(fetch_ud, probes, exc_all) if queue else None   # v27: 시작 전 확인 — 막혀 있으면 한 종목도 돌지 않는다
        if ready is False and not crumb_called:
            # v45: 등급 이력만 받는 실행(휴장일 가드 · 이미 받은 세션의 재실행)도 새 세션으로 크럼을 다시 받으며 기다린다(이슈 #7).
            ready, n_reset, _ = wait_for_crumb(fetch_ud, probes, exc_all, failed=True)
            if n_reset:
                t0 = time.time()   # 시간 예산은 대기 뒤부터
        if ready is False:
            h["stop"], h["blocked"] = "시작 확인 종목 빈 응답", True
        else:
            fresh_syms = probe_symbols(con, universe, FRESH_PROBE_N) if queue else []
            stale = stale_history(fetch_ud, fresh_syms, exc_all)
            if stale:   # v56(이슈 #3): 최신 이벤트를 못 받으니 미룬다 — 실패가 아니므로 알림 없이 안내 한 줄. 받지 않은 종목은 다음 실행의 큐에 그대로 남는다
                h["stop"] = "옛 자료를 주는 서버 — 이력 생략"
                ago = lambda ts: (dt.datetime.utcnow() - dt.datetime.fromisoformat(ts)).days   # noqa: E731
                db_ts = con.execute("SELECT MAX(ts) FROM rating_changes").fetchone()[0]
                print(f"⏭ 등급 이력 {len(queue)}종목 생략 — 확인 종목({', '.join(fresh_syms)})의 최신 이벤트가 {stale}Z({ago(stale)}일 전, 기준 {STALE_DAYS}일)에서 끝나 "
                      f"옛 자료를 주는 야후 서버로 본다 · DB 의 MAX(ts) {db_ts}Z({ago(db_ts)}일 전) · 다음 실행에서 다시 확인")
            else:
                h = collect_history(con, queue, fetch_ud, probes, now, t0)
    for k, v in h["exc"].items():
        exc_all[k] = exc_all.get(k, 0) + v
    ok_h, fail_h = h["ok"], h["fail"]
    if h["blocked"]:
        print(f"::error::❌ 등급 이력 {h['stop']}" + (f"(확인 종목 {', '.join(probes)})" if probes else "") + " — 야후 차단 의심 · "
              f"{ok_h}/{len(queue)}에서 중단, 빈 응답 구간은 history_done 미기록(다음 실행 재시도)")
        _soft_fail("ANALYST")
    elif h["stop"].startswith("연속 예외"):
        print(f"::error::❌ {h['stop']}로 중단 — 야후 차단/크럼 의심(비치명, 다음 실행 재시도)")
        _soft_fail("ANALYST")
    con.executemany("INSERT OR REPLACE INTO history_done VALUES (?,?,?)", h["done_rows"])
    secs = time.time() - t_run
    write_run_log(con, today8, ok_s, fail_s, ok_h, fail_h, secs, snap_started)
    con.commit()
    n_r, n_s = con.execute("SELECT COUNT(*), COUNT(DISTINCT symbol) FROM rating_changes").fetchone()
    n_done = con.execute("SELECT COUNT(*) FROM history_done").fetchone()[0]
    con.close()
    print(f"💾 rating_changes: 이번 {ok_h}종목(실패 {fail_h} · 빈 응답 {h['empty']} · 새 이력 {h['n_new']}건) · "
          f"누적 {n_r:,}건/{n_s:,}종목 · 이력 받은 종목 {n_done:,} ({secs:.0f}s)" + (f" · 중단: {h['stop']}" if h["stop"] else ""))
    if h["last_ts"]:   # v51(이슈 #3): 야후는 접속한 서버마다 등급 이력이 끝나는 날이 다르다 — 실행마다 어디까지 받았는지 남긴다(종목이 적은 날은 서버의 끝이 아닐 수 있다)
        print(f"  [등급 이력 최신 이벤트] 이번에 받은 {ok_h}종목 중 가장 늦은 것 {h['last_ts']}Z")
    # ③ v58: 업종 채우기 — 시총 순환 단계의 업종 요청은 크럼이 없어 전부 거부된다. 크럼이 살아 있는 이 자리에서 us_ohlcv.db 의 sector_cache 를 채운다.
    #   점수 계산(us_page_data)은 이미 끝났으므로 오늘 점수는 그대로고, 다음 실행부터 us_mus_v1_ind 후보에 들어간다. 등급 이력 저장이 끝난 뒤에 부른다(여기서 끊겨도 앞의 자료는 남는다).
    if not (snap_blocked or h["blocked"]) and OHLCV_DB.with_name("us_seed.db").exists() and probe_ok(fetch_ud, probes[:1], exc_all):
        try:
            from us_rotate_collector import fill_sectors
            fill_sectors(OHLCV_DB, lambda s: yf.Ticker(s).info, last or today8, pause=PAUSE_SEC)
        except Exception as e:
            print(f"::warning::업종 채우기 실패(비치명 — 추정치 · 등급 이력은 그대로): {type(e).__name__}: {e}")
    print(f"  {tally.summary()}")
    if exc_all:   # v28: 429 가 예외로 온 날은 위 로그 집계가 0건이어도 여기에 남는다
        print("  [예외 종류] " + " · ".join(f"{k} {v}건" for k, v in sorted(exc_all.items(), key=lambda kv: (-kv[1], kv[0]))))
    print("✅ 애널리스트 — 관측 전용(점수 미투입). 스냅샷은 다음 거래일 앵커부터 사용.")


def self_test():
    import pandas as pd
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= bool(cond)

    print("== self-test (오프라인) ==")
    idx = ["0q", "+1q", "0y", "+1y"]
    trend = pd.DataFrame({"current": [1.5, 1.7, 7.4, 8.2], "7daysAgo": [1.5, 1.7, 7.3, 8.1], "30daysAgo": [1.4, 1.6, 7.2, 8.0],
                          "60daysAgo": [1.4, 1.6, 7.1, 7.9], "90daysAgo": [1.3, 1.5, 7.0, 7.8], "currency": "USD"}, index=idx)
    rev = pd.DataFrame({"upLast7days": [2, 1, 3, 2], "upLast30days": [5, 4, 8, 6], "downLast30days": [1, 0, 1, 2],
                        "downLast7Days": [0, 0, 1, 0], "currency": "USD"}, index=idx)
    est = pd.DataFrame({"avg": [1.5, 1.7, 7.4, 8.2], "numberOfAnalysts": [30, 28, 40, 38]}, index=idx)
    rows = parse_eps(trend, rev, est)
    check("eps: 기간 4행 · 열 11개", len(rows) == 4 and all(len(r) == 11 for r in rows))
    check("eps: 0y 현재·30일전·상향30·하향7·애널리스트수", rows[2] == ("0y", 7.4, 7.3, 7.2, 7.1, 7.0, 3, 8, 1, 1, 40))
    check("eps: 추정치 없으면 빈 목록", parse_eps(pd.DataFrame(), None, None) == [])
    ud = pd.DataFrame({"Firm": ["Morgan Stanley", "Wedbush", ""], "ToGrade": ["Overweight", "Outperform", "x"],
                       "FromGrade": ["Overweight", "Neutral", ""], "Action": ["main", "up", "x"],
                       "priceTargetAction": ["Raises", "Raises", ""], "currentPriceTarget": [305.0, 290.0, 1],
                       "priorPriceTarget": [300.0, float("nan"), 1]},
                      index=pd.to_datetime(["2026-09-23 17:25:04", "2026-09-18 11:45:30", "2026-09-01 00:00:00"]))
    u = parse_ud(ud, now=dt.datetime(2026, 9, 27))
    check("등급: 증권사명 빈 행 제외 · 시각 ISO", len(u) == 2 and u[0][0] == "2026-09-23T17:25:04")
    check("등급: 목표가 NaN → None", u[1][7] is None and u[0][6] == 305.0)
    fut = pd.DataFrame({"Firm": ["X"], "ToGrade": ["Buy"], "FromGrade": [""], "Action": ["init"], "priceTargetAction": [""],
                        "currentPriceTarget": [1.0], "priorPriceTarget": [1.0]}, index=pd.to_datetime(["2026-10-05 18:26:09"]))
    check("등급: 수집 시각보다 뒤(미래) 이벤트는 버림(실측 AMR 2026-10-05)", parse_ud(fut, now=dt.datetime(2026, 9, 27)) == [])
    con = sqlite3.connect(":memory:")
    for d in DDL:
        con.execute(d)
    for _ in range(2):
        con.executemany("INSERT OR IGNORE INTO rating_changes VALUES (?,?,?,?,?,?,?,?,?)", [("AAPL",) + r for r in u])
    check("등급: 재적재 idempotent(2건)", con.execute("SELECT COUNT(*) FROM rating_changes").fetchone()[0] == 2)
    con.executemany("INSERT INTO history_done VALUES (?,?,?)", [("A", "2026-09-20", 1), ("B", "2026-07-01", 1)])
    q = history_queue(con, ["A", "B", "C"], dt.date(2026, 9, 27))
    check("이력 순환: 안 받은 C → 오래된 B, 최근 A 제외", q == ["C", "B"])

    # ── v34: 수집 시각 열 — 기존 행은 그대로(새 열만 NULL), 스냅샷을 건너뛴 재실행은 앞선 시각을 지우지 않는다 ──
    old = sqlite3.connect(":memory:")   # 지금 정본의 모양(6열)
    old.execute("CREATE TABLE run_log (date TEXT PRIMARY KEY, snap_ok INTEGER, snap_fail INTEGER, hist_ok INTEGER, hist_fail INTEGER, seconds REAL)")
    old.execute("INSERT INTO run_log VALUES ('20261208',512,2,300,0,316.2)")
    apply_ddl(old); apply_ddl(old)
    new = sqlite3.connect(":memory:")
    apply_ddl(new)
    check("v34 마이그레이션: 구 run_log(6열)에 started_utc 추가 · 기존 값 그대로 · 새 DB 와 열 순서 같음(재실행 무해)",
          old.execute("SELECT * FROM run_log").fetchall() == [("20261208", 512, 2, 300, 0, 316.2, None)]
          and [r[1] for r in old.execute("PRAGMA table_info(run_log)")] == [r[1] for r in new.execute("PRAGMA table_info(run_log)")])
    write_run_log(old, "20261214", 510, 4, 300, 0, 402.26, "2026-12-15T08:45:10Z")
    check("write_run_log: 스냅샷을 받은 실행은 그 시작 시각을 적는다",
          old.execute("SELECT * FROM run_log WHERE date='20261214'").fetchone() == ("20261214", 510, 4, 300, 0, 402.3, "2026-12-15T08:45:10Z"))
    write_run_log(old, "20261214", 0, 0, 120, 0, 55.0, None)
    check("write_run_log: 같은 세션 재실행(스냅샷 건너뜀)은 앞선 시작 시각을 지우지 않는다",
          old.execute("SELECT hist_ok, started_utc FROM run_log WHERE date='20261214'").fetchone() == (120, "2026-12-15T08:45:10Z"))
    write_run_log(old, "20261225", 0, 0, 0, 0, 3.0, None)
    check("write_run_log: 스냅샷이 없는 세션(휴장일)은 NULL", old.execute("SELECT started_utc FROM run_log WHERE date='20261225'").fetchone() == (None,))

    # ── v27: 빈 응답 조기 중단 · 프로브 · 로그 집계 (네트워크 0 — fetch 를 스텁으로) ──
    global PAUSE_SEC
    pause0, PAUSE_SEC = PAUSE_SEC, 0
    try:
        empty_df, calls = pd.DataFrame(), []

        def con_new():
            c = sqlite3.connect(":memory:")
            for d in DDL:
                c.execute(d)
            return c

        def stub(good):
            def f(s):
                calls.append(s)
                return ud if s in good else empty_df
            return f

        syms = [f"S{i:03d}" for i in range(300)]
        n = EMPTY_STREAK_STOP
        t_wall = time.time()
        calls.clear()
        h = collect_history(con_new(), syms, stub(set()), ["P1", "P2"], "2026-12-12", time.time())
        check(f"차단: 빈 응답 {n}회 + 프로브 2회에서 중단(호출 {len(calls)}회), 30초 안",
              h["blocked"] and len(calls) == n + 2 and time.time() - t_wall < 30)
        check("차단: history_done 에 적을 행 0 · 새 이력 0", h["done_rows"] == [] and h["n_new"] == 0 and h["empty"] == n)

        calls.clear()
        good = {"P1"} | set(syms[n + 5:])
        h = collect_history(con_new(), syms[:n + 10], stub(good), ["P1"], "2026-12-12", time.time())
        check("원래 0건이 몰린 구간: 프로브 통과 → 계속하고 0건도 기록",
              not h["blocked"] and len(h["done_rows"]) == n + 10 and sum(1 for r in h["done_rows"] if r[2] == 0) == n + 5)

        h = collect_history(con_new(), syms[:60], stub(set(syms[:5])), ["P1"], "2026-12-12", time.time())
        check("받다가 막힘: 앞 5종목만 기록, 빈 응답 구간은 미기록",
              h["blocked"] and [r[0] for r in h["done_rows"]] == syms[:5])

        h = collect_history(con_new(), syms[:8], stub(set(syms[:5])), ["P1"], "2026-12-12", time.time())
        check("끝 구간 0건(임계 미만) + 프로브 빈 응답 → 그 구간 미기록", h["blocked"] and len(h["done_rows"]) == 5)
        h = collect_history(con_new(), syms[:8], stub(set(syms[:5]) | {"P1"}), ["P1"], "2026-12-12", time.time())
        check("끝 구간 0건 + 프로브 통과 → 0건도 기록", not h["blocked"] and len(h["done_rows"]) == 8)
        h = collect_history(con_new(), syms[:8], stub(set(syms[:5])), [], "2026-12-12", time.time())
        check("확인 종목이 없으면(새 DB) 임계 미만 0건은 종전처럼 기록", not h["blocked"] and len(h["done_rows"]) == 8)
        h = collect_history(con_new(), syms, stub(set()), [], "2026-12-12", time.time())
        check("확인 종목이 없고 빈 응답이 임계에 닿으면 중단·미기록(v21 '전부 0건' 규칙 계승)", h["blocked"] and h["done_rows"] == [])

        check("프로브: 하나라도 오면 True · 전부 비면 False · 종목 없으면 None",
              probe_ok(stub({"P2"}), ["P1", "P2"]) is True and probe_ok(stub(set()), ["P1"]) is False and probe_ok(stub(set()), []) is None)
        c2 = con_new()
        c2.executemany("INSERT INTO rating_changes VALUES (?,?,?,?,?,?,?,?,?)",
                       [("AA", f"2026-01-0{i}T00:00:00", "F", None, None, None, None, None, None) for i in range(1, 4)] +
                       [("BB", "2026-01-01T00:00:00", "F", None, None, None, None, None, None)] +
                       [("CC", f"2026-01-0{i}T00:00:00", "F", None, None, None, None, None, None) for i in range(1, 3)])
        check("프로브 종목: 이력 많은 순", probe_symbols(c2, n=2) == ["AA", "CC"] and probe_symbols(con_new()) == [])
        check("프로브 종목(v28): 현재 유니버스 안에서 고름 · 겹치는 종목이 없으면 전체에서",
              probe_symbols(c2, ["BB", "CC", "ZZ"], 2) == ["CC", "BB"] and probe_symbols(c2, ["ZZ"], 2) == ["AA", "CC"])

        snap_calls = []

        def eps_stub(good):
            def f(s):
                snap_calls.append(s)
                return (trend, rev, est) if s in good else (empty_df, None, None)
            return f

        ok_n, fail_n, stop, blk, _e = collect_snapshot(con_new(), syms, eps_stub(set()), "20261211", time.time(), lambda: False)
        check(f"스냅샷 차단: 빈 응답 {n}회 + 확인 종목도 빈 응답이면 중단", blk and ok_n == 0 and fail_n == n and len(snap_calls) == n)
        snap_calls.clear()
        c3 = con_new()
        ok_n, fail_n, stop, blk, _e = collect_snapshot(c3, syms[:50], eps_stub(set(syms[:50]) - set(syms[10:10 + n - 1])), "20261211", time.time(), lambda: False)
        check("스냅샷: 빈 응답이 임계 미만이면 끝까지 · 4기간씩 적재",
              not blk and stop == "" and ok_n == 50 - (n - 1) and c3.execute("SELECT COUNT(*) FROM eps_snapshot").fetchone()[0] == ok_n * 4)
        # ── v28 ──
        ok_n, fail_n, stop, blk, _e = collect_snapshot(con_new(), syms[:60], eps_stub(set(syms[n + 5:60])), "20261211", time.time(), lambda: True)
        check("스냅샷(v28): 앞쪽에 추정치 없는 종목이 몰려도 확인 종목이 오면 끝까지", not blk and stop == "" and ok_n == 60 - (n + 5))
        for label, cf in (("확인 수단 없음", None), ("확인할 종목 없음(None)", lambda: None)):
            ok_n, fail_n, stop, blk, _e = collect_snapshot(con_new(), syms[:60], eps_stub(set()), "20261211", time.time(), cf)
            check(f"스냅샷(v28): {label}이면 멈추지 않는다(v27 이전 동작)", not blk and stop == "" and fail_n == 60)
        ok_n, fail_n, stop, blk, _e = collect_snapshot(con_new(), syms[:50], eps_stub(set(syms[:50 - n])), "20261211", time.time(), lambda: False)
        check(f"스냅샷(v28): 끝자락 정확히 {n}개 빈 응답도 차단으로 표시", blk and ok_n == 50 - n and "확인 종목도 빈 응답" in stop)

        class Boom(Exception):
            pass

        def raising(s):
            raise Boom("429")

        ok_n, fail_n, stop, blk, e_s = collect_snapshot(con_new(), syms[:5], raising, "20261211", time.time(), lambda: False)
        check("예외 종류 집계(v28): 스냅샷", e_s == {"Boom": 5} and fail_n == 5 and not blk)
        e_p = {}
        check("예외 종류 집계(v28): 프로브", probe_ok(raising, ["P1", "P2"], e_p) is False and e_p == {"Boom": 2})

        bad = ud.copy()
        bad["ToGrade"] = [["목록"], ["은"], ["못 묶는다"]]   # sqlite 가 묶지 못하는 값

        def with_bad(s):
            return bad if s == "S002" else ud

        c4 = con_new()
        h = collect_history(c4, syms[:5], with_bad, ["P1"], "2026-12-12", time.time())
        check("저장 오류(v28): 그 종목만 실패로 세고 나머지는 계속·기록",
              h["fail"] == 1 and h["ok"] == 4 and [r[0] for r in h["done_rows"]] == ["S000", "S001", "S003", "S004"]
              and len(h["exc"]) == 1 and not h["blocked"])

        def empties_then_raise(s):
            if s in syms[:3]:
                return empty_df
            raise Boom("x")

        h = collect_history(con_new(), syms[:3 + STOP_AFTER_FAILS + 5], empties_then_raise, ["P1"], "2026-12-12", time.time())
        check("중단 사유(v28): 연속 예외로 멈춘 뒤 끝 구간 확인이 실패해도 앞 사유를 지우지 않는다",
              h["blocked"] and h["stop"].startswith("연속 예외") and "끝 구간 빈 응답 3회" in h["stop"] and h["exc"].get("Boom", 0) >= STOP_AFTER_FAILS)

        # ── v38(이슈 #19): 보유율 알림 · 같은 세션 이어받기 · run_log 재계산 · 2차 수집 (네트워크 0) ──
        import contextlib
        import io
        import tempfile
        from unittest import mock
        s100 = syms[:100]
        day = "20261113"
        flagged = "SOFT_FAIL_ANALYST=1\n"

        def step(c, good, target=s100, confirm=lambda: True, flaky=()):
            """snapshot_step 한 번 → (돌려준 dict, `::error::` 줄 수, GITHUB_ENV 내용, 로그, 요청한 종목 목록).
            good = 추정치가 오는 종목, flaky = 첫 요청만 빈 응답이고 다시 받으면 오는 종목."""
            seen, asked = set(), []

            def f(sym):
                asked.append(sym)
                if sym in flaky and sym not in seen:
                    seen.add(sym)
                    return (empty_df, None, None)
                return (trend, rev, est) if sym in good else (empty_df, None, None)

            buf = io.StringIO()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                envf = Path(tmp) / "github_env"
                envf.write_text("", encoding="utf-8")
                with mock.patch.dict(os.environ, {"GITHUB_ENV": str(envf)}), contextlib.redirect_stdout(buf):
                    out = snapshot_step(c, target, f, day, time.time(), confirm, "2026-11-14T08:40:00Z")
                env = envf.read_text(encoding="utf-8")
            return out, buf.getvalue().count("::error::"), env, buf.getvalue(), asked

        c5 = con_new()
        o, n_err, env, log, asked = step(c5, set(s100[70:]))   # 앞머리 70종목이 빈 날(실측 11-13 과 같은 모양)
        check("v38 알림: 30/100 만 받은 날 → ::error:: 한 줄 · SOFT_FAIL_ANALYST=1 · run_log 값 30/70",
              (n_err, env, o["ok"], o["fail"]) == (1, flagged, 30, 70) and "보유 30/100" in log and o["snap_started"] == "2026-11-14T08:40:00Z")
        check(f"v38 2차 수집: 아직 막혀 있으면 {SNAP_SECOND_PASS_GIVEUP}종목에서 그만둔다(요청 100 + {SNAP_SECOND_PASS_GIVEUP})",
              len(asked) == 100 + SNAP_SECOND_PASS_GIVEUP and "2차 수집" in log and "아직 막혀 있음" in log)
        for got, want in ((96, 0), (95, 0), (94, 1)):
            o, n_err, env, log, asked = step(con_new(), set(s100[:got]))
            check(f"v38 알림: {got}/100 → {'표시함' if want else '표시 없음'}" + (f"(경계값 {SNAP_COMPLETE_MIN:.0%})" if got == 95 else ""),
                  (n_err, env) == (want, flagged if want else "") and (o["ok"], o["fail"]) == (got, 100 - got))

        # 같은 세션 재실행 — 30종목 보유 상태(c5)에서
        write_run_log(c5, day, 30, 70, 0, 0, 12.0, "2026-11-14T08:40:00Z")
        before = c5.execute("SELECT * FROM eps_snapshot ORDER BY date, symbol, period").fetchall()
        trend2 = trend.copy()
        trend2["current"] = [9.9, 9.9, 9.9, 9.9]   # 재실행 때 야후 값이 달라졌다고 가정
        keep_trend, trend = trend, trend2
        try:
            o, n_err, env, log, asked = step(c5, set(s100))
        finally:
            trend = keep_trend
        kept = c5.execute("SELECT * FROM eps_snapshot WHERE symbol>=? ORDER BY date, symbol, period", (s100[70],)).fetchall()
        check("v38 이어받기: 없는 70종목만 요청(순서 유지) · 이미 받은 30종목 행은 값 불변",
              asked == s100[:70] and kept == before and "이어받기" in log)
        check("v38 이어받기: run_log 값이 표에서 다시 센 100/0 · 알림 없음 · started_utc 는 첫 수집 시각 유지(None 을 넘김)",
              (o["ok"], o["fail"], n_err, env, o["snap_started"]) == (100, 0, 0, "", None)
              and c5.execute("SELECT COUNT(DISTINCT symbol) FROM eps_snapshot WHERE eps_cur=9.9").fetchone()[0] == 70)
        write_run_log(c5, day, o["ok"], o["fail"], 5, 0, 20.0, o["snap_started"])
        check("v38 이어받기: run_log 한 행이 (100, 0, 첫 수집 시각)",
              c5.execute("SELECT snap_ok, snap_fail, started_utc FROM run_log WHERE date=?", (day,)).fetchone() == (100, 0, "2026-11-14T08:40:00Z"))
        o, n_err, env, log, asked = step(c5, set())   # 이미 다 있는 세션을 또 돌림(이번엔 야후가 전부 빈 응답이어도)
        check("v38 건너뛰기: 보유율이 기준 이상이면 요청 0회 · run_log 수치 보존(100/0) · 알림 없음",
              asked == [] and (o["ok"], o["fail"], n_err, env, o["snap_started"]) == (100, 0, 0, "", None) and "이미 있음" in log)
        c6 = con_new()
        step(c6, set(s100[:96]))
        o, n_err, env, log, asked = step(c6, set(s100))
        check("v38 건너뛰기: 96/100 보유(기준 이상)는 남은 4종목도 받지 않는다(종전 '이미 있음' 동작)", asked == [] and (o["ok"], o["fail"]) == (96, 4))
        c7 = con_new()
        step(c7, set(s100[70:]))
        o, n_err, env, log, asked = step(c7, set(s100))   # run_log 행이 없는 상태에서 이어받기 → 이번 시각을 적는다
        check("v38 이어받기: 앞선 started_utc 가 없으면 이번 시각", o["snap_started"] == "2026-11-14T08:40:00Z" and o["ok"] == 100)

        # 2차 수집
        o, n_err, env, log, asked = step(con_new(), set(s100), flaky=set(s100[:30]))
        check("v38 2차 수집: 1차에서 빈 응답이던 앞머리 30종목 회복 → 100/0 · 알림 없음 · 요청 100 + 30",
              (o["ok"], o["fail"], n_err, env, len(asked)) == (100, 0, 0, "", 130) and "30종목 회복" in log and "성공 100 · 없음/실패 0" in log)
        o, n_err, env, log, asked = step(con_new(), set(s100[1:]))
        check("v38 2차 수집: 정상일(원래 없는 1종목) → 한 번 더 받아 보되 줄은 찍지 않는다 · 알림 없음",
              len(asked) == 101 and "2차 수집" not in log and (o["ok"], o["fail"], n_err) == (99, 1, 0) and "성공 99 · 없음/실패 1 (대상 100" in log)
        o, n_err, env, log, asked = step(con_new(), set(s100[n:]), confirm=lambda: False)
        check(f"v38 2차 수집: 1차가 차단 확인으로 멈춘 날은 하지 않는다(요청 {n}) · 알림은 종전 한 줄",
              len(asked) == n and "2차 수집" not in log and (n_err, env) == (1, flagged) and o["blocked"] and (o["ok"], o["fail"]) == (0, 100))

        def raise_all(sym):
            raise Boom("x")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            o = snapshot_step(con_new(), s100, raise_all, day, time.time(), lambda: True, "t")
        check("v38 2차 수집: 1차가 연속 예외로 멈춘 날도 하지 않는다 · 예외 건수는 1차 것만",
              "2차 수집" not in buf.getvalue() and o["exc"] == {"Boom": STOP_AFTER_FAILS} and buf.getvalue().count("::error::") == 1)
        r, t, st, e2 = retry_snapshot(con_new(), s100[:5], raise_all, day, time.time())
        check("v38 2차 수집: 예외는 못 받은 것으로 세고 종류별로 남긴다", (r, t, st, e2) == (0, 5, "", {"Boom": 5}))
        check("v38 대상이 없으면(휴장일 가드) 아무것도 하지 않는다",
              snapshot_step(con_new(), [], raise_all, day, time.time(), None, "t") == {"ok": 0, "fail": 0, "snap_started": None, "blocked": False, "exc": {}})

        # ── v43(이슈 #19): 크럼 확인 · 새 세션으로 다시 받기 · 대기 (네트워크 0 · 실제 대기 0) ──
        def crumb_case(ok_after, probes=("P1", "P2", "P3")):
            """확인 요청이 새 세션 ok_after 번째부터 통한다(0 = 처음부터, None = 끝내 안 됨) → (결과, 요청한 종목, 초기화 횟수, 대기 목록, 로그)."""
            asked, resets, sleeps = [], [], []

            def f(sym):
                asked.append(sym)
                return ud if ok_after is not None and len(resets) >= ok_after else pd.DataFrame()

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                out = wait_for_crumb(f, list(probes), {}, reset=lambda: resets.append(1), sleep=sleeps.append)
            return out, asked, len(resets), sleeps, buf.getvalue()

        out, asked, n_reset, sleeps, log = crumb_case(0)
        check("v43 정상일: 확인 요청 1회 · 초기화 0 · 대기 0 · 출력 없음", (out, asked, n_reset, sleeps, log) == ((True, 0, 0), ["P1"], 0, [], ""))
        out, asked, n_reset, sleeps, log = crumb_case(1)
        check("v43 거부: 새 세션으로 바꾸자마자 통하면 기다리지 않는다(확인 3종목 → 초기화 1 → 1종목)",
              (out, asked, n_reset, sleeps) == ((True, 1, 0), ["P1", "P2", "P3", "P1"], 1, []) and "크럼 확보" in log)
        out, asked, n_reset, sleeps, log = crumb_case(4)
        check(f"v43 거부: 새 세션 4회째에 통함 → 대기 3번({CRUMB_RETRY_SEC}초씩) · 기다리는 동안은 확인 종목 하나만",
              (out, n_reset, sleeps) == ((True, 4, 3 * CRUMB_RETRY_SEC), 4, [CRUMB_RETRY_SEC] * 3) and asked == ["P1", "P2", "P3"] + ["P1"] * 4)
        out, asked, n_reset, sleeps, log = crumb_case(None)
        check(f"v43 끝내 거부: 새 세션 {CRUMB_RETRY_MAX + 1}회 · 대기 {CRUMB_RETRY_MAX}번 뒤 False(수집은 종전 경로로 시도)",
              (out, n_reset, sleeps) == ((False, CRUMB_RETRY_MAX + 1, CRUMB_RETRY_MAX * CRUMB_RETRY_SEC), CRUMB_RETRY_MAX + 1, [CRUMB_RETRY_SEC] * CRUMB_RETRY_MAX)
              and "::error::" not in log and "그대로 수집을 시도" in log)
        check("v43 대기 총합은 18~20분 안쪽 · 간격 3~4분(사용자 지정) · 대기 + 수집 예산이 스텝 제한 45분 안",
              180 <= CRUMB_RETRY_SEC <= 240 and CRUMB_RETRY_SEC * CRUMB_RETRY_MAX <= 1200 and CRUMB_RETRY_SEC * CRUMB_RETRY_MAX + BUDGET_SEC < 45 * 60)
        check("v43 확인할 종목이 없으면 아무것도 하지 않는다", crumb_case(0, probes=()) == ((None, 0, 0), [], 0, [], ""))

        # ── v45(이슈 #7): 이미 확인이 빈 것을 본 쪽(이력 순환)에서 부르는 대기 · 오류 줄 문구 ──
        def crumb_failed_case(ok_after):
            asked, resets, sleeps = [], [], []

            def f(sym):
                asked.append(sym)
                return ud if ok_after is not None and len(resets) >= ok_after else pd.DataFrame()

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                out = wait_for_crumb(f, ["P1", "P2", "P3"], {}, reset=lambda: resets.append(1), sleep=sleeps.append, failed=True)
            return out, asked, len(resets), sleeps, buf.getvalue()

        check("v45 failed=True: 처음 확인을 건너뛰고 곧바로 새 세션부터(확인 종목 하나씩)",
              crumb_failed_case(2)[:4] == ((True, 2, CRUMB_RETRY_SEC), ["P1", "P1"], 2, [CRUMB_RETRY_SEC])
              and crumb_failed_case(None)[0] == (False, CRUMB_RETRY_MAX + 1, CRUMB_RETRY_MAX * CRUMB_RETRY_SEC))
        check("v45 failed=True 로 끝내 거부되면 '수집을 시도한다'가 아니라 '이력 수집은 하지 않는다'",
              "이력 수집은 하지 않는다" in crumb_failed_case(None)[4] and "그대로 수집을 시도" not in crumb_failed_case(None)[4])

        def err_line(fetch_fn, target):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                snapshot_step(con_new(), target, fetch_fn, day, time.time(), lambda: True, "t")
            return [ln for ln in buf.getvalue().splitlines() if "::error::" in ln]

        def half_raise(sym):   # 앞 5종목은 예외, 나머지는 빈 응답
            if sym in s100[:5]:
                raise Boom("x")
            return (empty_df, None, None)

        e_empty, e_exc, e_mix = err_line(lambda s_: (empty_df, None, None), s100[:10]), err_line(raise_all, s100[:10]), err_line(half_raise, s100[:10])
        check("v45 문구: 빈 응답만인 날은 종전 그대로 '전부 빈 응답(시도 10/10종목)'",
              e_empty == [f"::error::❌ 애널리스트 스냅샷 {day} 전부 빈 응답(시도 10/10종목) — 야후 차단/형식 변경 의심"])
        check("v45 문구: 전부 예외인 날은 '전부 예외(Boom 10건)' · 섞인 날은 건수를 나눠 적는다(2차 수집의 예외는 세지 않는다)",
              len(e_exc) == 1 and "전부 예외(Boom 10건)(시도 10/10종목)" in e_exc[0]
              and len(e_mix) == 1 and "전부 실패(빈 응답 5 · 예외 5: Boom 5건)(시도 10/10종목)" in e_mix[0])
        h = collect_history(con_new(), syms, stub(set()), [], "2026-12-12", time.time())
        check("v45 문구: 확인할 종목이 없는 DB 의 이력 중단은 '확인할 종목 없음'(동작은 종전대로 중단)",
              h["blocked"] and h["stop"] == f"연속 빈 응답 {EMPTY_STREAK_STOP}회 · 확인할 종목 없음" and h["done_rows"] == [])
        try:
            from yfinance import cache as yf_cache
            from yfinance.data import YfData
        except Exception as e:   # yfinance 가 없는 환경 — 러너 tests 는 requirements.txt 를 깐다
            print(f"  (건너뜀) v43 세션 초기화 검사 — yfinance 없음: {type(e).__name__}")
        else:
            stored = []

            class FakeCache:
                def store(self, k, v):
                    stored.append((k, v))

            d = YfData()
            old_sess, keep = d._session, (d._crumb, d._cookie, d._cookie_strategy)
            d._crumb, d._cookie, d._cookie_strategy = "Too Many Requests", object(), "csrf"   # 429 뒤에 남는 상태
            with mock.patch.object(yf_cache, "get_cookie_cache", lambda: FakeCache()):
                done = reset_yahoo_session()
            check("v43 세션 초기화: 새 세션 · 크럼·쿠키 비움 · 전략 basic · 디스크 쿠키 캐시 삭제(yfinance 내부 구조 확인)",
                  done and d._session is not old_sess and d is YfData() and (d._crumb, d._cookie, d._cookie_strategy) == (None, None, "basic")
                  and stored == [("curlCffi", None)])
            with mock.patch.object(YfData, "_set_session", side_effect=RuntimeError("x")), contextlib.redirect_stdout(io.StringIO()) as b2, \
                    mock.patch.object(yf_cache, "get_cookie_cache", lambda: FakeCache()):   # 검사가 이 기기의 실제 쿠키 캐시를 지우지 않게
                done = reset_yahoo_session()
            d._set_session(old_sess)   # 검사 전 상태로 되돌린다
            d._crumb, d._cookie, d._cookie_strategy = keep
            check("v43 세션 초기화: 구조가 달라 실패하면 예외 없이 False + 한 줄", done is False and "세션 초기화 실패" in b2.getvalue())

        tl = YfLogTally()
        lg = logging.getLogger("yf_selftest")
        lg.addHandler(tl)
        lg.propagate = False
        lg.error('HTTP Error 401: {"finance":{"error":{"code":"Unauthorized","description":"Invalid Crumb"}}}')
        lg.warning("Crumb fetch rate-limited (HTTP 429), continuing without crumb")
        lg.warning("XYZ: no earnings estimate found")
        lg.info("버려지는 줄")
        check("로그 집계: 401 1 · 429 1 · 기타 1, 요약 한 줄에 첫 줄 포함",
              tl.counts == {"401": 1, "429": 1, "기타": 1} and "429 1건 · 401 1건 · 기타 1건" in tl.summary() and "Crumb fetch" in tl.summary())
    finally:
        PAUSE_SEC = pause0
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="휴장일 가드 무시")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        sys.exit(self_test())
    try:
        run(force=a.force)
    except Exception as e:   # 비치명 — 수집 스텝 전체를 멈추지 않는다
        print(f"::error::⚠️ 애널리스트 수집 실패(비치명): {e}")
        _soft_fail("ANALYST")
