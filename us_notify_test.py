# -*- coding: utf-8 -*-
"""
us_notify_test.py — [US 테스트·관측] 텔레그램 알림 (검증 전 기움 표시 — 매수신호 아님)
==============================================================================
첫 스캔(research/RESEARCH_us_first_scan_20260712.md)에서 in-sample 최강 기움이었던
mom12 + upratio63 + size(거래대금) 순위합의 당일 상위 종목을 텔레그램으로 보낸다.

⚠️ 규율: 이 점수는 **in-sample 가설**(23앵커, 생존편향 미보정)이고 PREREGISTER·OOS
판정 전이다. 메시지 전체를 '테스트·관측·매수신호 아님'으로 도배한다(한국판 lv_a/wu_a
테스트 알림과 동일 원칙 — 표시는 판정 기준이 아님, 골대 불변).

가드(스캔과 동일): 종가≥$5 · 거래대금 20일평균≥$1M · 무변동 컷.
키: 환경변수 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (GitHub Actions Secrets 로 주입).
사용:
    python us_notify_test.py --dry-run   # 전송 없이 메시지 출력
    python us_notify_test.py             # 전송(키 없으면 콘솔 출력만, 비치명)

[v09 2026-09-11] 잔행 날짜(휴장일에 야후가 흘린 1~2행 — 실측 20260907 CREG) 를 거래일에서 제외(게이트
분모·계산 창 모두, us_page_data 와 동일 기준). 부분 수집 메시지는 '다음 실행 자동 보충' 안내로 변경.
"""
from us_calendar import baseline, index_dates_for, is_scheduled_session, missed_between, missing_sessions, quotes_late, trading_dates   # v18: us_page_data 와 같은 정의를 복제 대신 공유
OOS_D0, OOS_LEN = "20261001", 40   # v21: research/PREREGISTER_us_20260927.md — 판정 후보 2개의 OOS 시계 표시용
OOS_MODELS = {"us_mus_v0": "us_mus_v1", "us_mus_v1_ind": "us_mus_v1_ind"}   # 기록 model → 판정 id
# v32: 판정이 끝난 라운드의 결과 한 줄(research/VERDICT_us_round1_20261128.md). 비어 있지 않으면 OOS 진행 표시(D../40) 대신 이 줄을 쓰고
#   모든 모델을 '관측 N일'로 적는다. 다음 라운드를 사전등록하면 "" 로 비우고 OOS_D0·OOS_LEN·OOS_MODELS 를 그 라운드 값으로 바꾼다.
OOS_VERDICT = "1라운드 판정 완료(11-28) — 채택 없음 · 지금은 전부 관측"
RUN_SRC_CRON = "external-cron"   # v33: 정기 실행(외부 크론)이 워크플로 입력 source 로 보내는 값 — collect-data.yml · US_PROJECT_KNOWLEDGE.md §7
SHORT_STALE_DAYS = 30   # v19: 격주 공매도는 15일 주기 + 게시 지연 ~8일 — 정상이면 결제일이 시세보다 최대 ~23일 늦다
# v49(이슈 #22): 표별 '최신 날짜가 N 넘게 그대로면 알림'. N = 수집 주기 + 자료가 원래 늦는 폭 — 한 주기를 통째로 놓친 뒤에야 넘는다.
#   단위 session = 시세 거래일 수(그 표의 최신 날짜 뒤로 지난 거래일), day = 달력일(시세 최신일 − 그 표의 최신 날짜).
#   기준을 과거에 대입한 값(정본 12-26 판): 매일 받는 표 7종에서 넘은 날은 옵션·추정치의 12-01 · 12-09 · 12-10 뿐이고, 셋 다 스냅샷을 연달아 잃은 날이다(patch_note/v49).
#   넣지 않은 것: 등급 변경 이력(러너가 받는 원천이 2주쯤 늦다 — 이슈 #3, 넣으면 매일 뜬다) · 이벤트 표(주기가 없다) · 격주 공매도(아래 SHORT_STALE_DAYS 가 따로 본다)
STALE_RULES = [
    # (이름, DB, 최신 날짜 SQL, 단위, 주기, 지연)
    ("상장목록", "us_seed.db", "SELECT MAX(date) FROM listing_daily", "session", 1, 0),                          # 매 실행 1회, 그 세션 라벨
    ("SP500 구성", "us_seed.db", "SELECT MAX(date) FROM index_membership WHERE idx='SP500'", "session", 1, 0),
    ("NDX100 구성", "us_seed.db", "SELECT MAX(date) FROM index_membership WHERE idx='NDX100'", "session", 1, 0),   # 9월에 40일 0행이던 표
    ("시총 순환", "us_ohlcv.db", "SELECT MAX(date) FROM valuation_rotate", "session", 1, 0),                      # 시세가 덜 온 날은 정상적으로 건너뛴다(v46) — 이틀 연속이면 알림
    ("일별공매도", "us_shortvol.db", "SELECT MAX(date) FROM short_volume_daily", "session", 1, 1),                # 게시 시각에 따라 다음 실행에서 잡히기도 한다
    ("옵션", "us_options.db", "SELECT MAX(date) FROM option_daily", "session", 1, 0),
    ("저녁 옵션", "us_options.db", "SELECT MAX(date) FROM option_term", "session", 1, 0),                         # v41 저녁 수집분에만 있는 표
    ("추정치", "us_analyst.db", "SELECT MAX(date) FROM eps_snapshot", "session", 1, 0),
    # SEC 벌크: 주간 가드 6일 + 실행이 화~토뿐이라 최대 7일마다 받는다. 받은 파일의 마지막 공시일은 긴 주말이면 4일 전(금 → 화)이다
    ("재무", "us_fundamentals.db", "SELECT MAX(filed) FROM xbrl_facts", "day", 7, 4),
    ("실적공표", "us_fundamentals.db", "SELECT MAX(filed) FROM earnings_events", "day", 7, 4),
    # 분기 파일: 마지막 분기 말 + 한 분기(최대 92일) + 게시 지연. 지연은 실측 상한 57일(2026q3 를 2026-11-26 에 확인)을 올린 60 — 더 일찍 나오는지는 모른다
    ("내부자", "us_fundamentals.db", "SELECT MAX(quarter) FROM insider_tx", "day", 92, 60),
    # v55: EDGAR 만 쉬는 날(콜럼버스데이 등)이 있어 지연 1 을 둔다 — 과거 865거래일에 대입하면 넘은 날 0(SPEC_daily_event_ledger §5-2)
    ("공시원장", "us_events.db", "SELECT MAX(filing_date) FROM event_ledger", "session", 1, 1),
]
import argparse
import datetime as dt
import html
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
OHLCV_DB = DATA_DIR / "us_ohlcv.db"
SEED_DB = DATA_DIR / "us_seed.db"
TOP_N = 10
LOOKBACK = 260   # mom12(252) + 여유
COMPLETENESS_MIN = 0.9  # [v08] 완전성 게이트 기준(us_page_data 와 동일)
# v48(이슈 #23): 완전성 게이트(90%)는 통과하지만 일부 종목의 당일 봉이 없는 날. 점수는 그 좁은 유니버스로 굳는다(us_page_data 는 같은 날짜를 다시 적재하지 않는다).
MISSING_FRAC_MIN = 0.005   # 직전 유니버스 중 당일 봉 없음이 이 비율 이상이면 건강 줄에 적는다 — 실측 116세션 중 20일(patch_note/v48_20261226.md)
MISSING_RANK_MAX = 200     # 직전 순위가 이 안인 종목이 빠지면 비율과 무관하게 맨 위 ⚠️ 줄에 종목명


PAGE_URL = "https://sj951027.github.io/us-screener/us.html"  # 전체 표(GitHub Pages)
TILT_URL = "https://sj951027.github.io/us-screener/us_tilt.html"  # 급등형 틸트(v 2026-07-18)
HIST_URL = "https://sj951027.github.io/us-screener/us_history.html"  # v20: 모델별 과거 기록·기록일 대비 등락


def _fmt_n(n):
    """행수 표시. v49: 줄이지 않고 그대로 — '만' 단위로 반올림하면 주당 수천 행 느는 표가 멈춰도 같은 숫자로 보였다(이슈 #22)."""
    return "?" if n is None else f"{n:,}"


def date8(v):
    """v49: 표마다 다른 날짜 표기('20261224' · '2026-12-21' · '2026q3' = 분기 말일)를 'YYYYMMDD' 로."""
    v = str(v)
    if "q" in v:
        y, q = v.split("q")
        return y + {"1": "0331", "2": "0630", "3": "0930", "4": "1231"}[q]
    return v.replace("-", "")[:8]


def stale_tables(td):
    """v49(이슈 #22): STALE_RULES 를 돈다. td = 시세 거래일 목록(오름차순) → ({이름: 최신 날짜 8자리}, 경고 목록).
    DB·표가 아직 없으면 건너뛴다(최초 실행). 표는 있는데 비었거나 읽지 못하면 그것도 경고다."""
    latest, warn = {}, []

    def day(d8):
        return dt.datetime.strptime(d8, "%Y%m%d")
    for name, db, sql, unit, cycle, lag in STALE_RULES:
        if not (DATA_DIR / db).exists():
            continue
        try:
            c = sqlite3.connect(f"file:{DATA_DIR / db}?mode=ro", uri=True)
            try:
                v = c.execute(sql).fetchone()[0]
            finally:
                c.close()
            if v is None:
                warn.append(f"{name} 자료 없음(0행)")
                continue
            last = latest[name] = date8(v)
            behind = sum(d > last for d in td) if unit == "session" else (day(td[-1]) - day(last)).days
            if behind > cycle + lag:
                warn.append(f"{name} 최신 {last} 에서 {behind}{'거래일' if unit == 'session' else '일'}째 그대로(기준 {cycle + lag})")
        except sqlite3.OperationalError as e:
            if "no such table" not in str(e):
                warn.append(f"{name} 최신일 확인 실패({e})")
        except Exception as e:
            warn.append(f"{name} 최신일 확인 실패({e})")
    return latest, warn


def stale_line(td):
    """v49: 순위를 보내지 않는 날(부분 수집 · 시세 0행)의 메시지에 덧붙일 줄 목록 — 시세가 며칠 덜 오는 동안 다른 표가 멈춘 것이 가려지지 않게."""
    try:
        warn = stale_tables(td)[1]
    except Exception as e:
        warn = [f"표별 최신일 점검 실패({e})"]
    return [html.escape("⚠️ 멈춘 표: " + " · ".join(warn), quote=False)] if warn else []


def delisted_by(day):
    """v49(이슈 #21): day 까지 상장 목록에서 사라졌고 지금도 목록에 없는 종목(야후 표기). 유예 수집이 사라진 날의 봉을 다음 실행에 채우므로,
    '직전 유니버스'에서 빼지 않으면 같은 종목이 이틀 연속 '당일 봉 없음'으로 잡힌다."""
    if not SEED_DB.exists():
        return set()
    c = sqlite3.connect(f"file:{SEED_DB}?mode=ro", uri=True)
    try:
        return {s.replace(".", "-").replace("$", "-P") for (s,) in c.execute(
            "SELECT symbol FROM listing_events WHERE event='DISAPPEARED' AND date<=? AND symbol NOT IN "
            "(SELECT symbol FROM listing_daily WHERE date=(SELECT MAX(date) FROM listing_daily))", (day,))}
    except sqlite3.OperationalError:   # 이벤트 표가 없는 DB
        return set()
    finally:
        c.close()


def ledger_health():
    """v55: 공시 원장 → (건강 줄에 넣을 말, 경고 목록). 파일이 없으면 둘 다 비어 종전 문구 그대로다.
    경고는 마지막 실행이 이번 세션 것일 때만 올린다 — 원장이 며칠 실패하면 지난 경고가 날마다 되풀이된다(실패 자체는 실패 알림과 STALE_RULES 가 맡는다)."""
    p = DATA_DIR / "us_events.db"
    if not p.exists():
        return "", []
    try:
        import json
        from us_event_ledger_collector import queue_overdue
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            n, last = c.execute("SELECT COUNT(*), MAX(filing_date) FROM event_ledger").fetchone()
            run = c.execute("SELECT run_id, session_date, n_new, note FROM ledger_run ORDER BY run_id DESC LIMIT 1").fetchone()
            step = c.execute("SELECT note FROM ledger_run_step WHERE run_id=? AND step='form4_xml'", (run[0],)).fetchone() if run else None
            old = queue_overdue(c)
        finally:
            c.close()
        text = f"공시원장 {_fmt_n(n)}" + (f"(~{last[5:]})" if last else "")
        if not run or run[1] and run[1] != os.environ.get("US_SESSION_DATE", "").strip():
            return text, []
        note, warn = json.loads(run[3] or "{}"), []
        if note.get("created"):
            warn.append("공시원장 새로 만듦 — 첫 도입이 아니면 앞의 처음 본 시각이 사라진 것")
        late = sum(m.get("lagged", 0) for m in json.loads(run[2] or "{}").values())
        if late:
            warn.append(f"공시원장 늦게 나타난 공시 {late}건")
        if old:
            warn.append(f"공시원장 원문 {old}건이 두 실행 넘게 밀림")
        failed = json.loads(step[0] or "{}").get("new_failed", 0) if step else 0
        if failed:
            warn.append(f"공시원장 원문 {failed}건 포기(3회 실패)")
        return text, warn + [f"공시원장 {w}" for w in note.get("warnings", [])]
    except Exception as e:
        return "공시원장 ?", [f"공시원장 확인 실패({e})"]


def ledger_line():
    """v55: 순위를 보내지 않는 날(부분 수집 · 시세 없음 · 휴장)의 메시지에 덧붙일 원장 경고 줄 목록 — 원장은 그날도 돌고, 한 번뿐인 경고라 다음 날로 넘어가지 않는다."""
    warn = ledger_health()[1]
    return [html.escape("⚠️ " + " · ".join(warn), quote=False)] if warn else []


def mine_lines(ranked=None):
    """v59: 지뢰 공시 배지(관측 · 점수 미반영) → 메시지에 덧붙일 줄 목록. 원장이 없거나 깨졌거나 새 소식이 없으면 [] — 문구가 종전과 한 글자도 다르지 않다.
    ranked = 오늘 순위대로의 종목. 순위를 안 보내는 날(부분 수집 · 시세 없음 · 휴장)은 안 주며 저장된 최신 순위를 쓴다 — 원장은 그날도 돌고 소식은 한 번뿐이다."""
    p = DATA_DIR / "us_events.db"
    if not p.exists():
        return []
    try:
        import us_mine_badges as M
        ranks = M.ranks_from_db(OHLCV_DB) if ranked is None else {M.sym(s): r for r, s in enumerate(ranked, 1)}
        own = M.read_owners(DATA_DIR / "us_fundamentals.db", ranks)
        res = M.load(p, ranks, os.environ.get("US_SESSION_DATE", "").strip() or None, own)
        linked = {t for _, codes in own.values() for t in codes}
        print(f"지뢰배지: {res['status']} · {'CIK' if res.get('by_cik') else '티커'} 매칭 · 순위 {len(ranks):,}종목 중 CIK 없음 {len(set(ranks) - linked):,} · 새 소식 {len(res.get('news', ()))}")
        return M.lines(res, ranks)
    except Exception as e:
        print(f"::warning::지뢰 배지 실패(비치명): {e}")
        return []


def db_health():
    """[v03 2026-08-22] 테이블별 행수 요약 한 줄 — '조용한 실패' 감시.
    배경: SEC 3종이 403으로 35회 연속 0행 적재였는데 워크플로는 전부 녹색이었다
    (US_PROJECT_KNOWLEDGE.md §5 2026-08-19). 수집기 완료 != 데이터 존재 —
    핵심 테이블 행수를 매일 알림에 실어 사람 눈이 이상을 보게 한다.
    빈 테이블은 ⚠️ 표시. 조회 실패는 비치명('?')."""
    parts, warn, latest = [], [], {}

    def upto(name):
        """v49: 행수 뒤에 붙이는 그 표의 최신 날짜."""
        d = latest.get(name)
        return f"(~{d[4:6]}-{d[6:]})" if d else ""

    def q(db, sql, label, fmt=_fmt_n):
        try:
            c = sqlite3.connect(f"file:{DATA_DIR / db}?mode=ro", uri=True)
            v = c.execute(sql).fetchone()[0]
            c.close()
            if not v:
                warn.append(label)
                return f"{label} ⚠️0"
            return f"{label} {fmt(v)}"
        except Exception:
            return f"{label} ?"

    parts.append(q("us_ohlcv.db", "SELECT COUNT(*) FROM daily_ohlcv", "시세"))
    try:  # [v08] 최신일 완전성 — 부분 수집(2026-09-02 실측 53%)을 사람이 보게
        c = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
        td, cnt = trading_dates(c, index_dates=index_dates_for(OHLCV_DB))   # [v09] 잔행 제외 · v19 지수 봉 기준
        try:   # v19: 점수 기록(score_daily)이 최신 거래일까지 왔나 — page_data 가 조용히 실패해도 텔레그램은 따로 계산해 나간다
            sd = c.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
        except sqlite3.OperationalError:
            sd = None
        try:   # v19: 격주 공매도 결제일이 얼마나 오래됐나(틸트 dtc 기준)
            st = c.execute("SELECT MAX(settlement_date) FROM short_interest").fetchone()[0]
        except sqlite3.OperationalError:
            st = None
        try:   # v21: 최근 10거래일 중 점수 기록이 빈 날(판정 void 조건 '빈 날 3일 초과'를 미리 보게)
            from us_page_data import IND_START
            recent = td[-10:-1]   # 최신일은 부분 수집 경고가 따로 본다
            have = {m: {d for (d,) in c.execute("SELECT DISTINCT date FROM score_daily WHERE model=? AND date>=?", (m, recent[0]))}
                    for m in ("us_mus_v0", "us_mus_v1_ind")} if recent else {}
            holes = sorted({d for d in recent if d not in have.get("us_mus_v0", set())}
                           | {d for d in recent if d >= IND_START and d not in have.get("us_mus_v1_ind", set())})
        except Exception:
            holes = []
        c.close()
        latest, stale = stale_tables(td)   # v49
        warn += stale
        if holes:
            warn.append(f"점수 기록 빈 날 {', '.join(holes)} — 자동 보충 대기 중이면 정상, 이어지면 repair_dates")
        if len(td) >= 2:
            n_t, n_p = cnt[td[-1]], baseline(cnt, td[-1])
            ratio = n_t / n_p if n_p else 1.0
            parts.append(f"최신일 {td[-1]} {n_t:,}행({ratio:.0%})")
            if ratio < COMPLETENESS_MIN:
                warn.append(f"시세 최신일 부분 수집 {ratio:.0%}")
            zero = missing_sessions(cnt, index_dates_for(OHLCV_DB))[-3:]
            if zero:   # v21: 지수 봉은 있는데 시세 0행인 세션(전면 수집 실패)
                warn.append(f"시세 0행 세션 {', '.join(zero)} — price_repair_dates 로 복구")
            if sd and sd < td[-1] and ratio >= COMPLETENESS_MIN:
                warn.append(f"점수 기록 최신 {sd} < 시세 {td[-1]} — 로그 'Build page data' 확인")
            if st:
                import datetime as _d
                age = (_d.date(int(td[-1][:4]), int(td[-1][4:6]), int(td[-1][6:]))
                       - _d.date(int(st[:4]), int(st[4:6]), int(st[6:]))).days
                if age > SHORT_STALE_DAYS:
                    warn.append(f"격주 공매도 결제일 {st}({age}일 전) — 틸트 dtc 가 오래됨")
    except Exception:
        pass
    parts.append(q("us_ohlcv.db",
                   "SELECT MAX(settlement_date) FROM short_interest", "공매도", str))
    if (DATA_DIR / "us_shortvol.db").exists():  # [v07 2026-09-06] 일별 공매도 거래량 최신일
        parts.append(q("us_shortvol.db",
                       "SELECT MAX(date) FROM short_volume_daily", "일별공매도", str))
    parts.append(q("us_fundamentals.db", "SELECT COUNT(*) FROM xbrl_facts", "재무") + upto("재무"))
    parts.append(q("us_fundamentals.db", "SELECT SUM(is_earnings) FROM earnings_events", "실적공표") + upto("실적공표"))   # v21: v20 부터 8-K 전체 저장 — 실적공표만 센다
    parts.append(q("us_fundamentals.db", "SELECT COUNT(*) FROM insider_tx", "내부자") + upto("내부자"))
    if (DATA_DIR / "us_analyst.db").exists():   # v20: 애널리스트 등급변경 이력·추정치 스냅샷 최신일
        parts.append(q("us_analyst.db", "SELECT COUNT(*) FROM rating_changes", "등급변경"))
        parts.append(q("us_analyst.db", "SELECT MAX(date) FROM eps_snapshot", "추정치", str))
    text, more = ledger_health()   # v55
    if text:
        parts.append(text)
    warn += more
    try:  # 분할 재조정 잔여 큐(수집기 v2026-08-21) — 테이블 없으면 생략
        c = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
        nq = c.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0]
        c.close()
        if nq:
            parts.append(f"재조정대기 {nq}")
    except Exception:
        pass
    line = "🗄 " + " · ".join(parts)
    return line, warn   # v19: 경고는 호출측이 메시지 맨 위 상태줄로 올린다


def missing_bars(prev_ranked, close_today):
    """v48(이슈 #23): 직전 유니버스(직전 세션에 가드를 통과해 순위가 매겨진 종목, 높은 순) 중 당일 봉이 없는 종목 → (건강 줄에 덧붙일 말, 경고 목록).
    비율이 MISSING_FRAC_MIN 이상이면 건강 줄에 수를 적고, 직전 순위 MISSING_RANK_MAX 안 종목이 빠졌으면 비율과 무관하게 이름을 경고로 올린다.
    직전 순위는 저장된 기록이 아니라 지금 봉으로 다시 매긴 것이다 — 이틀 연속 빠진 종목은 전날 봉이 그 사이 채워졌어도
    전날 기록에는 없어서 기록으로 세면 안 잡힌다. 전날 봉도 아직 없는 종목은 직전 유니버스에 못 들어 세지 않는다(첫날에만 표시)."""
    prev = list(prev_ranked)
    if not prev:
        return "", []
    have = set(close_today.index[close_today > 0])
    gone = [(k, s) for k, s in enumerate(prev, 1) if s not in have]
    note = f" · 당일 봉 없음 {len(gone):,}종목({len(gone) / len(prev):.1%})" if len(gone) / len(prev) >= MISSING_FRAC_MIN else ""
    top = [f"{s}({k}위)" for k, s in gone if k <= MISSING_RANK_MAX]
    if not top:
        return note, []
    more = f" 외 {len(top) - TOP_N}" if len(top) > TOP_N else ""
    return note, [f"직전 순위 {MISSING_RANK_MAX} 안 {len(top)}종목 당일 봉 없음: {', '.join(top[:TOP_N])}{more} — 오늘 점수에서 빠짐(시세 미수신 또는 상장폐지·종목코드 변경)"]


def industry_gaps(day):
    """v57: 업종이 비어 us_mus_v1_ind 후보에 들 수 없는 종목 → 경고 목록. 순위 MISSING_RANK_MAX 안만 이름을 올린다(그 밖의 빈칸은 대부분 업종이 원래 없는 ETN·우선주).
    업종 캐시(sector_cache)는 시총 순환 단계가 채우는데, 야후가 거부하면 조용히 +0 으로 끝난다."""
    c = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
    try:
        none = {s for (s,) in c.execute("SELECT symbol FROM sector_asked WHERE state='none'")}   # v58: 야후가 '업종 없음'으로 답한 종목은 채울 것이 없으니 적지 않는다
    except sqlite3.OperationalError:
        none = set()
    try:
        top = [f"{s}({r}위)" for s, r in c.execute(
            "SELECT symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date=? AND rank<=? AND (industry IS NULL OR industry='') ORDER BY rank",
            (day, MISSING_RANK_MAX)) if s not in none]
        last = c.execute("SELECT MAX(updated) FROM sector_cache").fetchone()[0]
    except sqlite3.OperationalError:   # 표·열이 아직 없는 DB
        return []
    finally:
        c.close()
    if not top:
        return []
    return [f"업종 없음 {len(top)}종목(순위 {MISSING_RANK_MAX} 안): {', '.join(top[:TOP_N])} — us_mus_v1_ind 후보에서 빠짐, 업종 캐시 마지막 갱신 {last or '없음'}"]


def status_header():
    """v32: '관측 현황' 제목 줄 — 판정이 끝난 라운드는 진행 표시 대신 결과 한 줄(OOS_VERDICT)."""
    if OOS_VERDICT:
        return f"📈 <b>관측 현황</b> ({OOS_VERDICT} · h5 IC 는 판정 아님)"
    return (f"📈 <b>관측 현황</b> (판정 후보 {len(OOS_MODELS)}개는 D0 {OOS_D0[4:6]}-{OOS_D0[6:]} 부터 "
            f"OOS {OOS_LEN}거래일 · h5 IC 는 판정 아님)")


def oos_tag(k_oos):
    """v32: 판정 시계 표시. OOS_LEN 을 넘기면 더 세지 않는다(실측 12-12 알림 'OOS D51/40')."""
    if not k_oos:
        return f"OOS 시작 전(D0 {OOS_D0})"
    if k_oos > OOS_LEN:
        return f"OOS D{OOS_LEN}/{OOS_LEN} 완료(판정 대기)"
    return f"OOS D{k_oos}/{OOS_LEN}"


DROP_LOOKBACK = 5   # v57: 직전 이 세션 수 안에 점수가 있던 종목만 본다(신규 상장 · 이력 부족은 원래 점수가 없다)


def dropped_members(C, ds, i):
    """S&P500 · NDX100 구성 종목이 봉이 비어 오늘 점수에서 빠졌으면 이름과 까닭 → 경고 목록. C = 수정 종가 표(종목 × 거래일), ds[i] = 오늘.
    missing_bars 는 '직전 세션 봉이 있던 종목의 당일 봉'만, 200위 안만 이름을 올린다. 그래서 (가) 이틀째 빠진 종목 (나) 당일 봉은 있는데 모멘텀 기준일
    (21 · 252거래일 전) 봉이 빈 종목이 안 보였다(실측 SNDK: 11~12월 9세션 점수 없음). 가드(가격 · 변동)로 빠진 것은 정상이라 적지 않는다."""
    if not SEED_DB.exists() or i < 252:
        return []
    s = sqlite3.connect(f"file:{SEED_DB}?mode=ro", uri=True)
    c = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
    try:
        mem = {x.replace(".", "-") for (x,) in s.execute(
            "SELECT DISTINCT m.symbol FROM index_membership m WHERE m.date=(SELECT MAX(date) FROM index_membership WHERE idx=m.idx)")}
        q = "SELECT symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date=?"
        now = dict(c.execute(q, (ds[i],)))
        had = {}
        for d in ds[i - DROP_LOOKBACK: i]:
            had.update(c.execute(q, (d,)))     # 뒤 세션이 앞 세션을 덮는다 = 가장 최근 순위
    except sqlite3.OperationalError:
        return []
    finally:
        s.close()
        c.close()
    out = []
    for x in sorted((mem & set(had)) - set(now), key=had.get) if now else []:
        empty = [name for name, k in (("당일", i), ("21거래일 전", i - 21), ("252거래일 전", i - 252)) if x not in C.index or pd.isna(C.at[x, ds[k]])]
        if empty:
            out.append(f"{x}({had[x]}위 · {'·'.join(empty)} 봉 없음)")
    return [f"지수 구성 종목 {len(out)}개가 오늘 점수에서 빠짐: {', '.join(out[:TOP_N])}"] if out else []


def run_label():
    """순위 알림 제목 뒤의 표시. v19: force_notify=1(TELEGRAM_FORCE) → '(수동 실행 · 재전송)'.
    v33: 워크플로 실행인데 출처(RUN_SRC)가 외부 크론이 아니면 '(수동 실행)' — v26 뒤로 같은 세션을 Actions 탭에서 다시 돌리면
    정기 알림과 똑같은 모습으로 한 번 더 갔다(이슈 #4). 로컬 실행(RUN_SRC 없음)은 표시하지 않는다."""
    if os.environ.get("TELEGRAM_FORCE", "").strip() == "1":
        return " <i>(수동 실행 · 재전송)</i>"
    src = os.environ.get("RUN_SRC", "").strip()
    if src and src != RUN_SRC_CRON:
        return " <i>(수동 실행)</i>"
    return ""


def build_message():
    """(메시지, 최신일, partial). partial=True 면 순위 없이 경고만(v08 — 반토막 유니버스 순위 전송 방지)."""
    con = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
    idx_dates = index_dates_for(OHLCV_DB)   # v21: 페이지와 같은 거래일 정의(v19 는 건강줄에만 넘기고 순위 계산엔 빠뜨림 — Codex 검토 4)
    all_dates, counts = trading_dates(con, index_dates=idx_dates)   # [v09] 잔행 날짜 제외(us_page_data 와 동일)
    gone = [d for d in missing_sessions(counts, idx_dates) if d > all_dates[-1]]
    if gone:   # v21: 지수 봉은 있는데 시세 0행인 최신 세션 = 부분 수집 0% — 페이지와 같은 판정으로 순위 전송 차단
        con.close()
        return "\n".join([
            "⚠️ <b>[US] 시세 부분 수집 의심</b>",
            f"최신 세션 {gone[-1]} 시세 0행(지수 봉은 있음) = 0% — 순위·점수 적재 생략.",
            "다음 실행에서 시세가 채워지면 자동 보충(v09). 같은 경고가 이틀 연속이면 price_repair_dates 로 복구."] + stale_line(all_dates + gone) + ledger_line() + mine_lines()), gone[-1], True
    dates = all_dates[-LOOKBACK:]
    if len(dates) >= 2:  # [v08] 완전성 게이트 — us_page_data 와 같은 기준(전일의 90%)
        n_t, n_p = counts[dates[-1]], baseline(counts, dates[-1])
        if n_p and n_t / n_p < COMPLETENESS_MIN:
            con.close()
            msg = "\n".join([
                "⚠️ <b>[US] 시세 부분 수집 의심</b>",
                f"최신일 {dates[-1]} 심볼 {n_t:,} / 최근 기준 {n_p:,} = {n_t/n_p:.0%} (기준 {COMPLETENESS_MIN:.0%})",
                "오늘 순위·점수 적재는 생략됨(반토막 유니버스 박제 방지). 로그의 '2차 수집' 줄 확인.",
                "다음 실행에서 시세가 채워지면 자동 보충(v09) — 사람 조치 불필요."] + stale_line(all_dates) + ledger_line() + mine_lines())
            return msg, dates[-1], True
    raw = pd.read_sql(
        "SELECT symbol,date,close,adj_close,volume FROM daily_ohlcv WHERE date>=?",
        con, params=(dates[0],))
    con.close()
    raw = raw[raw["date"].isin(set(dates))]   # [v09] 잔행 날짜 행 제외(창 밀림 방지)
    for c in ("close", "adj_close", "volume"):
        raw[c] = pd.to_numeric(raw[c], errors="coerce")
    C = raw.pivot_table(index="symbol", columns="date", values="adj_close",
                        aggfunc="last").sort_index(axis=1)
    RAWC = raw.pivot_table(index="symbol", columns="date", values="close",
                           aggfunc="last").reindex(C.index).sort_index(axis=1)
    V = raw.pivot_table(index="symbol", columns="date", values="volume",
                        aggfunc="last").reindex(C.index).sort_index(axis=1)
    ds = list(C.columns)
    i = len(ds) - 1
    R = C.pct_change(axis=1, fill_method=None)
    AMT = RAWC * V
    def rank_at(k):
        """k 번째 거래일(ds 위치)의 순위합 점수 — 가드 통과 종목만, 높은 순. v48: 직전 세션도 같은 식으로 재려고 함수로 묶음(식은 그대로)."""
        # 가드
        w = R[ds[k - 20: k + 1]]
        n = w.notna().sum(axis=1)
        rv = w.std(axis=1, ddof=1)
        amt20 = AMT[ds[k - 19: k + 1]].mean(axis=1)
        ok = (rv >= 0.003) & ((w == 0).sum(axis=1) / n.where(n > 0) <= 0.5) & \
             (RAWC[ds[k]] >= 5.0) & (amt20 >= 1e6)
        # 팩터
        w63 = R[ds[k - 62: k + 1]]
        F = pd.DataFrame(index=C.index)
        F["mom12"] = C[ds[k - 21]] / C[ds[k - 252]] - 1
        F["upratio63"] = (w63 > 0).sum(axis=1) / w63.notna().sum(axis=1)
        F["size_amt"] = np.log10(amt20.where(amt20 > 0))
        F = F[ok.reindex(F.index).fillna(False)]
        score = None
        for j, f in enumerate(["mom12", "upratio63", "size_amt"]):
            rk = F[f].rank(pct=True, ascending=True)
            filled = rk if j == 0 else rk.fillna(0.5)
            if j == 0:
                core = rk.notna()
            score = filled if score is None else score + filled
        return score.where(core).dropna().sort_values(ascending=False)

    score = rank_at(i)
    top = score.head(TOP_N)
    # 이름
    names = {}
    if SEED_DB.exists():
        s = sqlite3.connect(f"file:{SEED_DB}?mode=ro", uri=True)
        names = {sym.replace(".", "-"): (nm or "")[:28] for sym, nm in s.execute(
            "SELECT symbol,name FROM listing_daily WHERE date=(SELECT MAX(date) FROM listing_daily)")}
        s.close()
    # 메시지는 순위만 간결히 — 점수·모멘텀 등 상세는 페이지에서 (2026-07-12 요청)
    lines = ["🧪 <b>[US 테스트·관측]</b> 오늘의 상위 10" + run_label(),   # v19·v33: 수동 실행을 매일 메시지와 구분
             f"기준일 {ds[i]} · 유니버스 {len(score):,}", ""]
    for r, (sym, _sc) in enumerate(top.items(), 1):
        lines.append(f"{r:2d}. <b>{sym}</b> — {names.get(sym, '')}")
    try:   # v20: 업종 모멘텀 게이트 관측(us_mus_v1_ind) 상위 10 — page_data 가 기록한 것을 읽는다(점수식 복제 안 함)
        c_i = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
        ind_top = c_i.execute("SELECT symbol, industry FROM score_daily WHERE model='us_mus_v1_ind' AND date=? "
                              "ORDER BY rank LIMIT 10", (ds[i],)).fetchall()
        c_i.close()
        if ind_top:
            lines += ["", "🏭 <b>업종 모멘텀 게이트</b>(상위 20% 업종 안의 상위 10 · 관측)"]
            lines += [f"{r:2d}. <b>{s}</b> — {ind or ''}" for r, (s, ind) in enumerate(ind_top, 1)]
    except Exception:
        pass
    lines += ["", f"📊 점수·모멘텀·필터 상세: {PAGE_URL}",
              f"🎰 급등형 틸트(고변동·저공매도) 10: {TILT_URL}",
              f"🗓 모델별 과거 기록·그날 대비 등락: {HIST_URL}"]

    # 📈 관측 현황 (2026-07-18, 진행바+모델 성과) — 모델별 score_daily 누적 일수와
    #   forward h5 rank-IC 를 즉석 계산해 함께 표시(한국판 현황판과 동일 사상).
    #   표본이 쌓이기 전엔 '측정 대기'. 참고 표시일 뿐 판정 아님 — 판정은 본구축(9월)
    #   PREREGISTER 후 OOS 40거래일. 조회·계산 실패는 비치명 생략.
    try:
        c2 = sqlite3.connect(f"file:{OHLCV_DB}?mode=ro", uri=True)
        models = [m for (m,) in c2.execute(
            "SELECT DISTINCT model FROM score_daily ORDER BY model")]
        if models:
            pos_of = {d_: k for k, d_ in enumerate(ds)}
            H5 = 5

            def _bar(n_, target=40):
                k = max(0, min(8, round(8 * n_ / target)))
                return "▓" * k + "░" * (8 - k)

            lines += ["", status_header()]
            for m in models:
                dts = [d_ for (d_,) in c2.execute(
                    "SELECT DISTINCT date FROM score_daily WHERE model=? ORDER BY date", (m,))]
                ics = []
                for d_ in dts:
                    t0 = pos_of.get(d_)
                    if t0 is None or t0 + H5 >= len(ds):
                        continue          # forward 5거래일이 아직 없는 날
                    s = pd.Series(dict(c2.execute(
                        "SELECT symbol, score FROM score_daily WHERE model=? AND date=?",
                        (m, d_))), dtype=float)
                    b = (C[ds[t0 + H5]] / C[ds[t0]] - 1).reindex(s.index)
                    mm = s.notna() & b.notna()
                    if mm.sum() < 15:
                        continue
                    ics.append(float(np.corrcoef(s[mm].rank(), b[mm].rank())[0, 1]))
                perf = (f" · h5 IC {np.mean(ics):+.2f}(n{len(ics)})" if ics
                        else " · 측정 대기")
                if m in OOS_MODELS and not OOS_VERDICT:   # v21: 판정 시계는 D0 부터 센다(그 전 관측일은 판정에 안 씀) · v32: 판정이 끝났으면 관측 일수만
                    k_oos = sum(1 for d_ in dts if d_ >= OOS_D0)
                    lines.append(f"  {m} {_bar(k_oos)} {oos_tag(k_oos)}{perf}")
                else:
                    lines.append(f"  {m} 관측 {len(dts)}일{perf}")
        c2.close()
    except Exception:
        pass
    try:  # [v03] DB 건강 요약 — 조용한 실패 감시(비치명). v19: 점검 결과를 맨 위 한 줄로(정상/조치 필요를 먼저 보이게)
        h_line, h_warn = db_health()
        try:   # v48: 당일 봉이 없는 종목(이슈 #23)
            left = delisted_by(ds[i - 1])   # v49: 직전 세션에 이미 목록에서 빠진 종목은 세지 않는다(빠진 날 한 번만)
            m_note, m_warn = missing_bars([s for s in rank_at(i - 1).index if s not in left] if i > 252 else [], RAWC[ds[i]])
            h_line += m_note
            h_warn += m_warn
            h_warn += industry_gaps(ds[i])
        except Exception as e:
            print(f"::warning::당일 봉 없는 종목 점검 실패(비치명): {e}")
        try:
            h_warn += dropped_members(C, ds, i)
        except Exception as e:
            print(f"::warning::점수에서 빠진 지수 구성 종목 점검 실패(비치명): {e}")
        lines += ["", h_line]
        lines.insert(0, ("⚠️ <b>점검 필요</b>: " + html.escape(" · ".join(h_warn), quote=False)) if h_warn else "✅ 수집·기록 점검 이상 없음")
    except Exception:
        pass
    mines = mine_lines(score.index)   # v59
    lines += [""] + mines if mines else []
    lines += ["", "⚠️ <b>매수신호 아님</b> — 검증 전 관측(in-sample 가설, 생존편향 미보정)"]
    return "\n".join(lines), ds[i], False


def _soft_fail(tag):
    """v21: 비치명으로 삼킨 실패를 워크플로 실패 알림에 알린다(GITHUB_ENV 에 SOFT_FAIL_<tag>=1). 로컬 실행에선 아무것도 안 함.
    스크립트가 예외를 삼키고 exit 0 으로 끝나면 continue-on-error 스텝의 outcome 이 success 라 알림 조건이 못 잡았다."""
    p = os.environ.get("GITHUB_ENV")
    if p:
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"SOFT_FAIL_{tag}=1\n")


def send(msg):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("⏭ 텔레그램 키 없음 — 콘솔 출력만.")
        return False
    import requests
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat_id, "text": msg, "parse_mode": "HTML",
                            "disable_web_page_preview": True}, timeout=15)
    print("전송:", "OK" if r.ok else r.text[:200])
    if not r.ok:   # v49: 거부된 전송은 조용히 끝났다 — 순위도 경고도 안 갔는데 워크플로는 성공이었다
        print(f"::error::❌ 텔레그램이 메시지를 거부함(HTTP {r.status_code})")
        _soft_fail("NOTIFY")
    return r.ok


def no_quote_notice(session, latest, idx_dates):
    """시세가 없어 순위를 안 보내는 평일의 한 줄. v21: 지수 봉이 있으면 시세 수집 실패. v51(이슈 #10): 지수 봉도 없으면 거래소 달력으로
    '시세 미수신'(12-15 · 12-22 세션이 '휴장일 가능성 높음'으로 갔다) · 정기 휴장일 · 아직 안 끝난 세션(장중 수동 실행)을 가른다."""
    spx = max(idx_dates) if idx_dates else None
    head = f"[US] 오늘(ET {session}) 시세 없음 — 최신 {latest}."
    if spx and spx >= session:
        return f"⏭ {head} 지수(SPX)는 {session} 봉이 있음 → 시세 수집 실패(로그 '증분 완료' 확인)"
    if quotes_late(session, latest):
        return (f"⚠️ {head} 지수(SPX)도 {spx or '-'} 까지지만 거래소 달력상 거래일 → 휴장이 아니라 시세 미수신(야후 지연 의심). "
                "순위는 생략, 시세·점수는 봉이 들어온 뒤의 실행이 자동 보충(보통 다음 실행). 옵션·추정치는 시세와 별개로 받는다(실패하면 실패 알림이 따로 온다). 임시 휴장이면 정상")
    skipped = missed_between(latest, session)
    if skipped:   # 휴장일·장중 실행인데 그 앞 거래일도 비어 있다
        return f"⚠️ {head} 이 세션은 휴장이거나 아직 안 끝났지만, 그 앞 거래일 {', '.join(skipped)} 시세도 없음 → 시세 미수신(지수는 {spx or '-'} 까지)"
    if not is_scheduled_session(session):
        return f"⏭ {head} 거래소 정기 휴장일 — 정상(지수도 {spx or '-'} 까지)"
    return f"⏭ {head} 그 세션이 아직 끝나지 않은 시각의 실행 — 마감 뒤 정기 실행이 받는다(지수 {spx or '-'} 까지)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not OHLCV_DB.exists():
        print(f"us_ohlcv.db 없음({OHLCV_DB}) — 생략(비치명).")
        return
    msg, latest, partial = build_message()
    print(msg)
    if args.dry_run:
        return
    if partial:      # [v08] 부분 수집 경고는 휴장 가드와 무관하게 전송(조용한 실패 방지)
        first, sep, rest = msg.partition("\n")
        send(first + run_label() + sep + rest)   # v51(이슈 #4): 순위가 아닌 알림에도 수동 실행 표시
        return
    # ── 휴장일 가드 ──────────────────────────────────────────────────
    # 미국 공휴일에도 cron 은 돌지만 새 데이터가 없어 '전날 기준일' 중복 알림이
    # 나가는 구멍(2026-07-12 발견). 최신 데이터 날짜 != 오늘(ET)이면 휴장으로
    # 보고 전송 생략. TELEGRAM_FORCE=1 이면 항상 전송 — v26: 워크플로 입력 force_notify=1 일 때만
    #   (정기 실행도 외부 크론의 workflow_dispatch 라, 예전처럼 dispatch 면 강제로 두면 이 가드가 매일 꺼진다).
    from us_calendar import session_now   # v17: v11 의 'ET 06시 이전 = 전날 세션' 규칙을 한 곳에서
    now_session = session_now()
    today_et = now_session.strftime("%Y%m%d")
    if os.environ.get("TELEGRAM_FORCE", "").strip() != "1" and latest != today_et:
        print(f"⏭ 오늘 시세 없음(최신 {latest} ≠ 오늘 ET {today_et}) — 순위 전송 생략.")
        # [v08] 평일인데 오늘 시세가 없으면 한 줄만 보낸다 — 휴장일이면 정상, 아니면 수집 실패
        #   (리뷰 H4: 0행 수집일이 휴장일로 위장돼 아무도 몰랐던 구멍). 연 ~10회 휴장일 잡음은 감수.
        mines = mine_lines()   # v59: 주말 세션(금요일 실행이 실패해 토요일에 다시 돌린 날)에도 새 공시가 있으면 보낸다 — 다음 실행에서는 이미 본 것이 된다
        if now_session.weekday() < 5 or mines:
            notice = "\n".join([no_quote_notice(today_et, latest, index_dates_for(OHLCV_DB)) + run_label()] + ledger_line() + mines)   # v21 · v51(수동 실행 표시) · v55(원장 경고)
            print(notice)   # v51: 어떤 문구가 갔는지 로그에도 남긴다(종전엔 '전송: OK' 만 남았다)
            send(notice)
        return
    parts = [msg]
    try:   # v60: '[내 보유] 점검'. 저장소와 로그가 공개라 위의 print(msg) 뒤, 보내기 직전에만 붙인다 — build_message() 안으로 옮기지 말 것
        from us_watchlist import attach
        parts = attach(msg, DATA_DIR, latest)
    except Exception as e:
        print(f"::warning::보유 점검 실패(비치명): {type(e).__name__}")
    for part in parts:
        send(part)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"::error::❌ 텔레그램 알림 실패(비치명): {e}")
        _soft_fail("NOTIFY")
        sys.exit(0)
