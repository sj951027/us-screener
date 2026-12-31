# -*- coding: utf-8 -*-
"""
us_ohlcv_collector.py — 미국 전체 상장 일봉 수집 (백필 + 일일 증분)
==============================================================================
설계(US_SCREENER_DESIGN.md §2)의 1단계 데이터 토대를 앞당겨 가동(2026-07-12 결정).
이유: yfinance 는 비공식 소스라 소스 리스크 헤지 + 수집기 실전 검증을 미리.

유니버스: us_seed.db 의 최신 listing_daily 에서 ETF 제외 보통주(~7천).
저장: ../us-screener-data/us_ohlcv.db `daily_ohlcv`
  (symbol, date, open, high, low, close, adj_close, volume) PK(symbol,date)
  - close = 분할 반영·배당 미반영 종가(야후 정의 — '당시 거래 가격'이 아니다), adj_close = 분할·배당 반영 종가 (auto_adjust=False)
  - adj_close/close 로는 분할을 못 잡는다(둘 다 분할 반영 — 배당 조정분만 남는다). 분할 비율·효력일은 v39 부터 split_events 표에 쌓는다(과거 분할 백필 없음)

모드:
  python us_ohlcv_collector.py --backfill   # 3년 백필. **재개 가능** — 중단돼도
                                            #   다시 실행하면 안 받은 심볼만 이어받음.
                                            #   rate limit 시 여러 번 나눠 실행.
  python us_ohlcv_collector.py              # 일일 증분(최근 7일 창, 중복 IGNORE)
                                            #   + 분할·배당 소급 재조정(v2026-08-21, 아래)
  python us_ohlcv_collector.py --self-test  # 오프라인 검증(네트워크 0)

[v2026-08-21 분할 소급 재조정] 증분 창(7일)은 그 이전 행을 건드리지 않으므로,
백필 이후 발생한 분할이 과거 adj_close 에 소급되지 않아 가짜 절벽이 생겼다
(실측: MNST 2:1 20260811, US_PROJECT_KNOWLEDGE.md §7). 대응 3중:
  ① 증분 fetch 에 actions=True — 창 안의 Stock Splits/Dividends 이벤트 감지 시
     해당 심볼을 adjust_queue 에 등록.
  ② 매 실행 절벽 스캔 — 인접일 adj_close 비율이 정수분할비(±6%) 근처인 심볼을
     큐에 등록. **오탐(실제 급등락)이어도 재수집은 같은 값을 덮어쓸 뿐이라 무해.**
     같은 절벽의 반복 등록은 cliff_checked 로 차단.
  ③ 큐 처리 — 심볼 전체 3년 이력 재수집 후 INSERT OR REPLACE(소급 덮어쓰기).
     회당 REPAIR_CAP 심볼 상한(rate limit 보호), 남으면 다음 실행이 이어감.
한계(기록): 과거 배당의 소급 드리프트(연 1~2% 수준)는 이벤트가 증분 창을 벗어난
경우 감지 불가 — 절벽 스캔에도 안 걸리는 소폭이라 미해결로 남김(§7).

원칙: 증분·idempotent·비치명(개별 심볼 실패는 건너뛰고 pending — 다음 실행이 재시도).
⚠️ 네트워크(yfinance) 필요: pip install yfinance

[v08 2026-09-06 리뷰 반영 — patch_note/v08]
  ① 큐 굶음 수정: 배당 이벤트를 날짜 없이 매일 재등록해(한 배당당 ~5회 전체 재수집) div 만으로
     회당 상한 200 을 소진 → cliff 775건이 2주간 attempts=0(MNST 절벽 미수정 실측). 이벤트에
     날짜를 붙여 event_checked 로 1회만 처리, 순서 split→cliff→div, 진짜 split 이 오면 승격.
  ② 배치 fetch 예외 시에도 attempts 증가(무한 재시도 방지), 포기는 6회.
  ③ 증분 창: 마지막 저장일 기준(MAX(date)−7d) — 7일 넘는 장애도 자동 치유.
  ④ 평일 증분 0행이면 ⚠️ 명시(휴장일로 위장되던 조용한 실패).
  ⑤ 단일 심볼 청크의 MultiIndex(yfinance 1.x) 처리, 0값 행(close/adj_close≤0) 저장 안 함.

[v09 2026-09-11 2차 수집 — patch_note/v09] ※ 아래 v10 에서 제거됨(효과 0행). 경위 기록으로만 남긴다.
  실측(09-11 러너 로그): '배치 실패 0'인데 최신일 20260910 행이 5,226/6,558 심볼에만 있었고, 정렬 순서 뒤쪽
  두 분위(S~Z)에서 86~89% 결측(TSLA·TSM·UNH·XOM 포함). 직후 다른 수집기에서 야후 429/401(크럼 거부).
  즉 예외 없이 '조용히' 당일 행이 빠지는 형태라 배치 실패 카운터로는 안 잡힌다. 다음날 7일 창이 전날을 채우므로
  DB 는 결국 완결되지만 그날의 점수 적재가 비게 된다(us_page_data v08 게이트). 원인(스로틀 vs 캐시)은 미확정 →
  둘 다에 걸리도록: 증분 뒤 최신일 결측 심볼만 RETRY_WAIT_S 쉬고 start= 명시(range=7d 와 다른 URL)로 작은 배치 재요청.

[v10 2026-09-12 계측 — patch_note/v10] v09 2차 수집은 **무효로 판명돼 제거**한다.
  실측(러너 #55, 2026-09-12 00:00 UTC): 최신일 20260911 수집 1,055/6,551(16%) → 90s 뒤 결측 5,504심볼을
  20개씩 276배치로 재요청 → **+0행**(배치 예외 0). 같은 실행=같은 출구 IP 라 곧바로 다시 물어봐야 소용이 없다.
  같은 날 노트북에서 러너와 동일 버전(yfinance 1.7.0 + pandas 3.0.5)으로 같은 코드 경로를 태우면 30종목 중 29개가
  20260911 행을 정상 반환 → 데이터는 야후에 있고, 라이브러리 버전 문제도 아니다.

[v39 2026-12-22 분할 비율 저장 + 분할 사유 재수집 검증 — patch_note/v39, 이슈 #17 · 작업 세트 1]
  ① 새 표 split_events(종목·효력일·비율·처음 본 시각·상태·시도 수·마지막 확인 시각) — 추가만. 야후 `Stock Splits` 값(신주/구주, 1:30 병합 = 0.0333)을
     증분 창과 재수집 응답에서 읽어 남긴다. 종전엔 event_checked 에 종류·날짜만 남아 비율이 없었다.
  ② 분할 사유로 다시 받은 뒤 그 분할이 실제로 반영됐는지 본다. 분할일 인접 비율 r 이 '반영됨(1)'과 '반영 안 됨(1/비율)' 중
     로그 거리로 어느 쪽에 가까운지로 판정(고정 배율 임계 없음). 반영 안 됨이면 완료 처리하지 않고 큐에 남긴다.
     종전엔 split·div 사유는 확인 없이 event_checked 에 적혀, 야후가 아직 조정하지 않은 응답을 준 날의 병합이 그대로 굳었다
     (정본 12-22 판: 분할 이벤트 323건 중 27건이 분할일에 1.8배 이상 단차로 남음).
  ③ GIVE_UP_ATTEMPTS 회 뒤에도 반영 안 됨이면 status='unadjusted' 로 남기고 큐에서 뺀다. 상장 목록에 있는 동안 SPLIT_RECHECK_DAYS 마다 한 번 다시 받아 본다.
  ④ v39 이전에 처리된 분할(event_checked 의 split)은 한 번 split_events 로 옮기고(비율 NULL · status='legacy'),
     분할일 단차가 큰 것만 다시 큐에 넣는다 — 재수집 응답에서 비율을 읽어 ②로 판정한다.
  ⑤ 포기한 실행에서 "봉인 안 함, 다음 실행 재시도"가 찍히던 문구를 실제 처리대로 고친다.

[v40 2026-12-22 이름 필터를 단어 단위로 — patch_note/v40, 이슈 #16 A]
  종전 필터는 증권명의 부분 문자열("WARRANT", " UNIT", "UNITS", " RIGHT", "RIGHTS")이라 "Common Units"(MLP) · "BrightSpring"(RIGHTS) ·
  "United"( UNIT) · "the right to receive"(ADR 설명문)가 같이 걸렸다(정본 12-22 판: ET · MPLX · BTSG · PAA 등 51종목, 가격·거래대금 기준 통과 32).
  ① name_excluded(): 단어 단위 + 문맥으로 판정(us_rotate_collector 도 이 함수를 쓴다). 우선 지분(Preferred/Preference … Units)은 계속 뺀다(사용자 결정 12-22).
  ② 되살아나는 종목은 시세가 2026-07-10 에서 끊겨 있고 증분 창(7일)으로는 그 사이를 못 메운다 → 증분 전에 '마지막 저장일이 창보다 오래된 유니버스 종목'을
     gap 사유로 큐에 넣어 전체 이력을 다시 받는다(구멍만 메우면 앞뒤의 adj_close 배당 조정 기준이 달라진다). 같은 마지막 저장일로는 한 번만 등록한다.

[v42 2026-12-24 분할 판정의 구멍 둘 — patch_note/v42, 이슈 #17]
  v39 뒤 첫 두 실행(정본 12-24 판)에서 이슈 기준 27건 중 5건이 틀어진 채 완료로 남았다.
  ① 재수집 응답에 분할 비율이 없으면(SNTI · YFOR · GNS · LRHC) 판정 없이 완료됐다 → 분할일 단차가 SPLIT_JUDGE_MIN 배 이상이면 unadjusted(비율 NULL)로 두고 재확인한다.
  ② 병합 전 가격에 비율이 한 번 더 곱해진 이력(MGN: 1:40 병합인데 분할일에 1/40 로 떨어짐)을 '반영됨'으로 읽었다 → 인접 비율이 분할 비율 자체에 가장 가까우면 unadjusted.
  ③ 이미 완료로 남은 행도 judge_idle 이 저장된 가격으로 다시 판정해 재확인 대상으로 되돌린다.

[v46 2026-12-26 분할일에 가격 행이 없는 분할 — patch_note/v46, 이슈 #24 A]
  분할일(효력일) 가격 행이 없으면 판정하지 못해 unverified/legacy 인 채 완료됐다(EMBJ 4:1 20261116 — 정본 12-25 판에서 19건, 그중 10건에 1.5배 이상 단차).
  ① 분할일 행이 없으면 그 앞뒤에서 가장 가까운 두 행으로 판정한다(행이 있으면 종전과 같은 두 행).
  ② 분할일 이후 행이 아직 하나도 없으면 pending 으로 남기고, 다음 실행부터 judge_idle 이 저장된 가격으로 판정한다(그때 미반영이면 새 분할과 같이 6회까지 매일).
  ③ 이미 unverified 로 끝난 행도 judge_idle 이 다시 본다 — 단차가 남아 있으면 재확인 대상으로 되돌린다.

[v49 2026-12-26 사라진 종목의 마지막 봉 · 새 종목의 과거 이력 — patch_note/v49, 이슈 #21 · #20]
  ① 유예 수집: 상장 목록에서 빠진 종목(DISAPPEARED)을 GRACE_DAYS 동안 더 요청해 사라진 날까지의 봉만 채운다. 목록은 그 세션이 끝난 뒤에 찍으므로 사라진 날에도 거래가 있었을 수 있다.
     그 날짜의 점수가 이미 적재된 봉만 저장한다 → 정기 실행과 빈 날 자동 보충의 score_daily 는 이 기능이 없을 때와 같다(다음 날 살 수 없는 종목이 순위에 들어가지 않는다).
     수동 재계산(--repair)과 업종 게이트 모델만 빠진 날의 보충은 그 뒤에 채워진 봉까지 읽으므로 예외다.
     새 응답의 가격 기준이 저장된 이력과 다르면(병합·분사가 코드 변경과 겹친 경우 — 실측 PBK 0.096 → 1.70) 봉만 끼우지 않고 전체 이력을 다시 받게 큐에 넣는다.
     재조정 큐로 다시 받는 사라진 종목에도 같은 제한을 건다(마지막 봉이 급락이면 절벽 스캔이 큐에 넣는다).
  ② 새 종목 전체 이력: 상장 목록에 새로 나타났고(NEW) 시세 행이 하나도 없는 종목을 new 사유로 재조정 큐에 넣어 전체 이력을 받는다. 야후가 과거를 며칠 늦게 옮기는 경우가 있어 과거가 안 왔으면 GRACE_DAYS 안에서 다시 받아 본다. 회사가 종목코드를 바꾸면 야후가 새 코드로 과거를 준다.
     종전엔 7일 창만 받아 mom12 가 약 1년 비었다. 이미 행이 있는 종목(지난 코드 변경분)은 건드리지 않는다.
  ③ 재수집 시작일을 늦어도 HISTORY_START 로. 종전엔 묶음 안 최고 저장일 기준이라 새 종목끼리 묶이면 최근 며칠만 받았다.
  ④ 재수집 시간 상한(QUEUE_BUDGET_S). 넘으면 남은 묶음은 큐에 두고 다음 실행이 이어 받는다. 회당 종목 상한(REPAIR_CAP)은 그대로 — 새 종목도 그 안에서 받는다.

[v50 2026-12-26 옮겨 간 분할 단차 · 비표준 단차 · 봉인한 절벽 재확인 — patch_note/v50, 이슈 #17]
  정본 12-26 판: 분할일 단차는 27 → 17건으로 줄었지만, 야후가 2026-01-02 이후 행만 조정해 준 이력(NFE 49배 · AMTD 62배 · CAPS 29배 등)은 단차가 그날로 옮겨 가
  분할일 비율이 1 근처라 'adjusted' 로 끝났다. 분할 기록이 없는 비표준 배수(COOT 57배 · RYDE 138배)는 절벽 스캔 표 밖이라 아무 경로에도 없었다.
  ① moved_step(): 분할일 앞에 그 비율만 한 단차가 남아 있으면(가격은 뛰고 거래량은 반대로 준다 — scale_break) unadjusted.
  ② 절벽 스캔 · cliff_still 이 정수 분할비 표 밖의 단차도 잡는다(is_cliff — scale_break, 또는 5배 이상 뛰면서 거래량이 준 것).
  ③ 새 표 cliff_recheck: 봉인한 절벽(이전에 봉인된 것 포함)을 SEAL_RECHECK_DAYS 뒤 한 번 더 받아 본다. 회당 SEAL_RECHECK_CAP 종목.
  ④ 비율을 모르는 v39 이전 분할(legacy)을 회당 LEGACY_FILL_CAP 종목씩 다시 받아 비율을 채운다.
  ⑤ 응답이 왔는데도 "[포기] … 상폐 추정, 원본 유지"가 찍히던 문구 · '잔여' 수를 실제대로.

[v10 계측 이어서]
  결측 분포도 특이하다: 알파벳 10분위 전부 11~21% 로 균일(= 배치 순서·누적 요청량 탓이 아님)인데
  하이픈 심볼(우선주·클래스주) 93% vs 일반 심볼 11%. 러너 지역도 다르다(#53·#54 westcentralus 정상 → #55 eastus2 16%).
  **원인 미특정.** 지금까지 못 좁힌 이유는 수집기가 심볼별 실패를 `except Exception: pass` 로 통째로 삼켜
  러너에서 무슨 응답이 왔는지 기록이 남지 않아서다. → 추측 기반 수정 대신 계측을 넣는다:
  ① 러너 지문(공인 IP·라이브러리 버전)을 로그 첫 줄에 ② yfinance 로거(WARNING+)를 잡아 사유별 집계
  (HTTP 본문 포함) ③ 심볼별 결측을 빈 프레임/키 없음/예외로 분류. 다음 실행 로그 1회로 원인을 좁힌다.
"""
import argparse
import datetime as dt
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
SEED_DB = DATA_DIR / "us_seed.db"
OHLCV_DB = DATA_DIR / "us_ohlcv.db"
BACKFILL_YEARS = 3
CHUNK = 50            # yf.download 배치 크기 (보수적 — rate limit 대비)
SLEEP_BETWEEN = 1.0   # 배치 간 대기(초)
REPAIR_CAP = 200      # 회당 재조정(전체 재수집) 심볼 상한 — 남은 건 다음 실행이 처리
DIV_RESERVE = 50      # v15: 회당 배당 재조정 최소 슬롯(상한의 1/4) — 절벽이 상한을 독점해 배당 1,304건이 3주간 시도 0(실측 09-27)
GIVE_UP_ATTEMPTS = 6  # v08: 재조정 시도 상한(배치 예외도 세므로 3→6)
MISS_LOOKBACK = 5     # v57: 최신일 결측 판정의 대상 = 직전 이 거래일 수 안에 봉이 있던 종목
LOW_YIELD_FRAC = 0.9  # v10: 최신일 수집 심볼 / 대상 — 이 미만이면 ⚠️ + 사유 집계 상세 출력(page_data 게이트와 같은 기준)
from us_calendar import STRAY_FRAC  # noqa: E402  v18: 잔행 판정 기준은 us_calendar 한 곳(값 0.1 그대로)
# v10 계측 출력 크기 — 로그가 길어지지 않게 상한을 둔다
MSG_TOP = 8           # 사유별 집계에서 보여줄 상위 메시지 수
MSG_KEEP = 180        # 메시지 1건 보관 길이(문자)
SAMPLE_SYMS = 5       # 예시로 찍을 심볼 수
REASON_PRI = {"split": 0, "cliff": 1, "div": 2, "gap": 2, "new": 2, "hole": 2}   # v58: hole(이력 안쪽 빈 봉). v49: new(새 종목 전체 이력)도 배당 묶음 — 그 안에서는 먼저(select_queue). v08 처리 순서(분할 > 절벽 > 배당). v40: gap(시세 구멍)은 배당과 같은 묶음
# v40: 마지막 저장일이 최신 거래일보다 이만큼(달력일) 넘게 오래된 유니버스 종목은 증분 창으로 못 메운다 — 증분 창(period=7d)과 같은 값.
GAP_MIN_DAYS = 7
# v49(이슈 #21): 사라진 종목을 더 요청하는 기간(달력일) — 증분 창과 같은 값. 이 안이면 사라진 날이 요청 창에 들어 있고, 주말·휴장일이 껴도 실행이 3번 이상 있다.
#   근거(2026-12-26 조회): 사라진 지 14일 이내 35종목은 전부 야후에 남아 있고, 31일 지난 뒤로는 287종목 중 62개만 남아 있다.
GRACE_DAYS = GAP_MIN_DAYS
# v58: 이력 안쪽 빈 봉(hole) — mom12 가 보는 252거래일 안을 본다
HOLE_WINDOW = 253          # 최신일 포함 거래일 수(t-252 까지)
HOLE_RECHECK_DAYS = 7      # 다시 받아도 안 채워지면 이 간격으로
HOLE_TRIES = 8             # 이만큼 받아 보고도 비어 있으면 그 봉은 그만둔다(거래 정지였거나 야후에 없는 날)
HOLE_CAP = 25              # 회당 종목 상한(정본 12-30 판의 대상은 6종목)
GRACE_CAP = 2 * CHUNK      # 유예 수집 회당 종목 상한(요청 2묶음). 실측 7일 합계 최대 35종목(research/us_listing_change_audit_20261226.py)
GRACE_SCALE_TOL = 1e-3     # 유예: 같은 날짜의 새 종가·수정 종가가 저장값과 이 비율 넘게 다르면 가격 기준이 달라진 것으로 본다(같은 기준이면 부동소수 오차뿐)
SCORE_MODEL = "us_mus_v0"  # 유예 봉을 저장해도 되는 날짜(점수 적재가 끝난 날) 판정용 — us_page_data.MODEL_ID
# v49(이슈 #20): 재수집은 늦어도 이 날부터 — 첫 백필(2026-07-12)의 시작일이자 과거 구간 연구의 시작일(정본 §3-3 앵커 규칙 ①).
HISTORY_START = "20230713"
QUEUE_BUDGET_S = 600       # v49: 재수집 전체의 시간 상한(초). 평소 30~125종목이 1~2분이라 닿지 않는다 — 야후가 느려진 날 잡 한도(180분)를 지키는 용도
# v39: 분할 반영 여부를 판정할 수 있는 최소 비율(신주/구주가 이 배수 이상이거나 그 역수 이하). 판정은 분할일 인접 비율이
#   '반영됨(1)'과 '반영 안 됨(1/비율)' 중 로그 거리로 가까운 쪽 — 경계는 그 중간(비율 1.5 면 ±22%)이다.
#   근거(정본 12-22 판, 분할 이벤트 323건의 분할일 |ln 인접 비율|): 중앙 0.10(약 10%) — 무상증자·주식배당(1.02~1.25)은
#   분할 효과가 그날 실제 등락보다 작아 가를 수 없다. 1.5 미만은 판정하지 않고 'unverified' 로 남긴다(종전처럼 완료 처리).
SPLIT_JUDGE_MIN = 1.5
# v39: 끝내 반영 안 된 분할을 다시 받아 보는 간격(일) — 주 1회(SEC 벌크 수집기의 주간 가드와 같은 간격).
SPLIT_RECHECK_DAYS = 7
# 절벽 스캔이 보는 정수 분할비 후보(정방향=액면병합, 역방향=액면분할). ±6% 허용.
SPLIT_RATIOS = [2, 3, 4, 5, 6, 8, 10, 15, 20, 25, 40, 50]
# v50: 거래량으로 '가격 기준이 바뀐 단차'를 가리는 최소 배수(scale_break). 병합이 앞 이력에 반영 안 됐으면 가격은 k배 뛰고 거래량은 1/k 로 준다 — 실제 급등은 거래량이 는다.
#   근거(정본 12-26 판): 구본(2026-07-12)과 견줘 기준이 바뀐 것이 확실한 상승 단차 17건을 3배에서 전부 잡고 4배에서는 하나(IGR 3:1)를 놓친다.
#   3배 미만은 하루 거래량이 평소에도 √3 배 넘게 주는 날이 18% 라 가를 수 없다.
SCALE_BREAK_MIN = 3.0
# v50: 절벽 스캔 전용 — 이만큼 뛰었는데 거래량이 조금이라도 줄었으면 한 번 받아 본다(실측 SMXT 11.3배 · 거래량 0.73배 · GAME 7.5배 · 0.37배가 scale_break 에 안 걸린다). 판정이 아니라 재수집 대상을 고르는 값이다.
CLIFF_UP_MIN = 5.0
# v50: 봉인한 절벽을 한 번 더 받아 보기까지의 기간(일)과 회당 종목 상한. 근거: SNTI · YFOR 는 분할 뒤 35일쯤에야 조정된 값이 왔다. 상한은 실제 급등락이 대부분인 약 740종목을 나눠 받기 위한 것.
SEAL_RECHECK_DAYS = 30
SEAL_RECHECK_CAP = 25
# v50: 비율을 모르는 legacy 분할(정본 12-26 판 상장 중 약 200종목)을 회당 몇 종목씩 다시 받아 채울지 — 요청 1묶음.
LEGACY_FILL_CAP = CHUNK

DDL = [
    """CREATE TABLE IF NOT EXISTS daily_ohlcv (
        symbol TEXT NOT NULL, date TEXT NOT NULL,
        open REAL, high REAL, low REAL, close REAL, adj_close REAL, volume INTEGER,
        PRIMARY KEY (symbol, date))""",
    """CREATE TABLE IF NOT EXISTS backfill_done (
        symbol TEXT PRIMARY KEY, done_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS idx_us_ohlcv_date ON daily_ohlcv(date)",
    # v2026-08-21 분할 소급 재조정(헤더 설명): 재수집 대기 큐 + 절벽 재등록 차단 기록
    """CREATE TABLE IF NOT EXISTS adjust_queue (
        symbol TEXT PRIMARY KEY, reason TEXT, detail TEXT, queued_at TEXT,
        attempts INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS cliff_checked (
        symbol TEXT NOT NULL, date TEXT NOT NULL, PRIMARY KEY (symbol, date))""",
    # v08: 처리 완료한 분할/배당 이벤트(심볼·이벤트일·종류) — 7일 창에 남아 있어도 재등록 안 함
    """CREATE TABLE IF NOT EXISTS event_checked (
        symbol TEXT NOT NULL, date TEXT NOT NULL, kind TEXT NOT NULL, PRIMARY KEY (symbol, date, kind))""",
    # v39: 분할 이력(작업 세트 1) — date = 효력일(야후 Stock Splits 가 찍힌 날), ratio = 신주/구주(1:30 병합 = 0.0333),
    #   detected_utc = 비율을 처음 본 시각, status = pending | adjusted | unadjusted | unverified | legacy,
    #   (v42: status='unadjusted' 이고 ratio 가 NULL 이면 '비율을 못 받았는데 단차가 남음' — 실제 급등락일 수도 있다)
    #   (v46: pending 은 '분할일 이후 가격 행을 아직 못 받아 판정 전'으로도 남는다)
    #   attempts = 반영 안 됨으로 판정된 재수집 횟수, checked_utc = 마지막으로 판정한 시각(= 그 종목 가격 이력의 재수집 기준 시각)
    """CREATE TABLE IF NOT EXISTS split_events (
        symbol TEXT NOT NULL, date TEXT NOT NULL, ratio REAL, detected_utc TEXT,
        status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, checked_utc TEXT,
        PRIMARY KEY (symbol, date))""",
    # v50: 봉인한 절벽의 재확인 기록 — sealed_utc = 봉인한 시각(v50 이전 봉인은 단차 날짜), checked_utc = 재확인을 마친 시각(NULL = 아직)
    """CREATE TABLE IF NOT EXISTS cliff_recheck (
        symbol TEXT NOT NULL, date TEXT NOT NULL, sealed_utc TEXT, checked_utc TEXT, PRIMARY KEY (symbol, date))""",
]


_RE_WARRANT = re.compile(r"\bWARRANTS?\b")
_RE_UNIT = re.compile(r"\bUNITS?\b")
_RE_UNIT_BUNDLE = re.compile(r"\bUNITS?\b.*\b(CONSISTING|WARRANTS?|RIGHTS?)\b")
_RE_UNIT_EQUITY = re.compile(r"\b(COMMON|LIMITED PARTNER(SHIP)?|DEPOSITARY|CLASS [A-Z])\b[^,]*\bUNITS?\b"
                             r"|\bUNITS? REPRESENTING\b|\bUNITS? OF BENEFICIAL INTEREST\b"
                             r"|\bDEPOSITARY SHARES?\b.*\bUNITS?\b|\bL\.?P\.?\s+UNITS?\b|\bTRUST UNITS?\b|\bBENEFICIAL UNIT\b")
_RE_PREF = re.compile(r"\b(PREFERRED|PREFERENCE)\b")
_RE_RIGHTS = re.compile(r"\bRIGHTS\b")
_RE_RIGHT = re.compile(r"\bRIGHT\b")
_RE_RIGHT_ADR = re.compile(r"\bRIGHT TO (RECEIVE|PURCHASE|ACQUIRE)\b")


def name_excluded(name):
    """v40: 증권명으로 워런트·유닛·라이츠를 가린다(True = 수집 대상에서 제외). 야후에 시세가 없는 묶음 증권을 빼려는 것(2026-07-12 실측: -U/-W/-R 404).
    - WARRANT(S) 단어가 있으면 제외.
    - UNIT(S) 단어가 있으면 제외. 단 지분 꼴은 통과: "Common / Limited Partner(ship) / Depositary / Class X … Units", "Units representing …",
      "Units of Beneficial Interest", "Depositary Shares, each representing N Units"(ADR), "L.P. Units", "Trust Units", "Beneficial Unit Certificates".
      "Units … consisting / warrant / right"(SPAC 묶음)와 우선 지분(Preferred / Preference … Units)은 지분 꼴이어도 제외.
    - RIGHTS 단어가 있으면 제외. 단수 RIGHT 는 "right to receive / purchase / acquire"(ADR 설명문)면 통과, 아니면 제외.
    us_rotate_collector 도 이 함수를 쓴다(종전엔 같은 부분 문자열 목록이 두 파일에 복사돼 있었다)."""
    n = (name or "").upper()
    if _RE_WARRANT.search(n):
        return True
    if _RE_UNIT.search(n) and (_RE_UNIT_BUNDLE.search(n) or not _RE_UNIT_EQUITY.search(n) or _RE_PREF.search(n)):
        return True
    if _RE_RIGHTS.search(n):
        return True
    if _RE_RIGHT.search(n) and not _RE_RIGHT_ADR.search(n):
        return True
    return False


def load_symbols():
    """us_seed.db 최신 상장 목록에서 ETF 제외 심볼. (us_seed_collector 선행 필요)"""
    if not SEED_DB.exists():
        raise SystemExit(f"us_seed.db 없음({SEED_DB}) — 먼저 python us_seed_collector.py")
    con = sqlite3.connect(f"file:{SEED_DB}?mode=ro", uri=True)
    last = con.execute("SELECT MAX(date) FROM listing_daily").fetchone()[0]
    rows = con.execute(
        "SELECT symbol, name FROM listing_daily WHERE date=? AND (etf IS NULL OR etf!='Y')",
        (last,)).fetchall()
    con.close()
    # 워런트·유닛·라이츠 제외 — 야후에 시세 없음(2026-07-12 백필 실측: -U/-W/-R 404).
    #   심볼 접미사로 자르면 BRK-B 같은 정상 클래스주가 다치므로 '증권명'으로 거른다. v40: 부분 문자열 → 단어 단위(name_excluded).
    syms = [s for s, n in rows if not name_excluded(n)]
    # yfinance 표기: 우선주 등 '$'·'.' 계열 → '-' (예: BRK.B → BRK-B)
    return sorted({s.replace(".", "-").replace("$", "-P") for s in syms if s.isascii()})


def _px(v):
    """v18: 시가·고가·저가가 0/NaN 이면 NULL. 실측 12행(2026, 무거래 우선주·신규상장 등)이 종가만 있고 O/H/L=0 이었다.
    점수는 종가만 쓰므로 영향 없음 — 고가·저가 기반 지표를 넣을 때 0 이 가짜 값으로 섞이지 않게."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def store(con, df, symbol, replace=False):
    """yf.download 단일심볼 DataFrame → INSERT OR IGNORE(기본) / REPLACE(재조정용).
    replace=True 는 분할 소급 재수집에서만 — 과거 행을 조정된 값으로 덮어쓴다."""
    if df is None or df.empty:
        return 0
    from us_calendar import last_complete_date
    cutoff = last_complete_date()   # v19: 장중·장전 실행의 미완성 당일 봉은 저장 안 함(IGNORE 라 한 번 들어가면 안 고쳐짐)
    rows = []
    for idx, r in df.iterrows():
        try:
            if idx.strftime("%Y%m%d") > cutoff:
                continue
            c = float(r["Close"]) if r["Close"] == r["Close"] else None
            if c is None or c <= 0:
                continue
            ac = float(r["Adj Close"]) if ("Adj Close" in df.columns and r["Adj Close"] == r["Adj Close"]) else c
            if ac <= 0:      # v08: 0값 행은 수익률 inf 를 만든다(실측 101행) — 저장 안 함
                continue
            rows.append((symbol, idx.strftime("%Y%m%d"),
                         _px(r["Open"]), _px(r["High"]), _px(r["Low"]), c, ac,
                         int(r["Volume"]) if r["Volume"] == r["Volume"] else 0))
        except Exception:
            continue
    if not rows:
        return 0
    verb = "REPLACE" if replace else "IGNORE"
    cur = con.executemany(
        f"INSERT OR {verb} INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)", rows)
    return cur.rowcount


def runtime_banner():
    """v10: 실행 환경 지문 한 줄. 러너마다 다른 출구 IP·지역을 기록해 '어떤 러너에서 수집이 망하는가'를
    사후에 맞춰볼 수 있게 한다(워크플로가 RUNNER_IP 를 넣어준다). 버전은 requirements 고정 후에도
    실제 설치본을 확인하려고 찍는다."""
    vers = []
    for mod in ("yfinance", "pandas", "curl_cffi"):
        try:
            vers.append(f"{mod} {__import__(mod).__version__}")
        except Exception:
            vers.append(f"{mod} ?")
    ip = os.environ.get("RUNNER_IP", "").strip() or "?"
    print(f"[환경] 출구IP {ip} · " + " · ".join(vers))


def _norm_msg(m):
    """v10: yfinance 경고/오류 메시지에서 심볼 부분을 지워 사유별로 묶는다."""
    import re
    m = " ".join(str(m).split())
    m = re.sub(r"\$[A-Za-z0-9.\-]{1,12}:", "$SYM:", m)            # '$AAPL: ...' → '$SYM: ...'
    m = re.sub(r"\[[^\]]*\]:", "[SYMS]:", m)                       # "['A', 'B']: ..." → '[SYMS]: ...'
    m = re.sub(r"symbol: ?[A-Za-z0-9.\-]{1,12}", "symbol: SYM", m)
    m = re.sub(r"\b\d{1,3}(\.\d+)? Failed downloads?", "N Failed downloads", m)
    return m[:MSG_KEEP]


class YFLogCapture:
    """v10: yfinance 로거의 WARNING 이상을 모아 사유별로 센다. 실측(로컬)에서 '$SYM: No data found',
    'HTTP Error 404: {...}' 같은 본문까지 잡히는 것을 확인했다. 개별 심볼 예외를 조용히 삼키던 구멍의 대체물."""

    def __init__(self):
        import collections
        self.counts = collections.Counter()
        self.samples = {}
        self._h = None

    def __enter__(self):
        import logging
        cap = self

        class _H(logging.Handler):
            def emit(self, r):
                try:
                    cap.add(r.getMessage())
                except Exception:
                    pass

        self._h = _H()
        self._h.setLevel(logging.WARNING)
        lg = logging.getLogger("yfinance")
        self._prev_level = lg.level
        lg.addHandler(self._h)
        if lg.level == logging.NOTSET or lg.level > logging.WARNING:
            lg.setLevel(logging.WARNING)
        return self

    def __exit__(self, *a):
        import logging
        lg = logging.getLogger("yfinance")
        if self._h is not None:
            lg.removeHandler(self._h)
        lg.setLevel(self._prev_level)
        return False

    def add(self, msg):
        import re
        key = _norm_msg(msg)
        self.counts[key] += 1
        if key not in self.samples:
            m = re.search(r"\$([A-Za-z0-9.\-]{1,12}):", str(msg))
            self.samples[key] = m.group(1) if m else ""

    def report(self, label="수집"):
        if not self.counts:
            return f"[{label} 사유] yfinance 경고 없음"
        lines = [f"[{label} 사유] 경고/오류 {sum(self.counts.values())}건 · 종류 {len(self.counts)}"]
        for msg, n in self.counts.most_common(MSG_TOP):
            eg = self.samples.get(msg, "")
            lines.append(f"    {n:6d}회 | {msg}" + (f"  (예: {eg})" if eg else ""))
        return "\n".join(lines)


def fetch_chunk(symbols, start=None, period=None, actions=False):
    import yfinance as yf
    kw = dict(interval="1d", auto_adjust=False, actions=actions,
              group_by="ticker", threads=True, progress=False)
    if period:
        kw["period"] = period
    else:
        kw["start"] = start
    return yf.download(symbols, **kw)


# ── v2026-08-21 분할 소급 재조정 ──────────────────────────────────────

def sub_frame(df, sym, n_chunk):
    """yf.download 결과에서 한 심볼의 DataFrame. v08: yfinance 1.x 는 티커 1개여도 MultiIndex 를
    유지하므로 '청크 길이'가 아니라 '컬럼 구조'로 판단(리뷰 M3 — 1심볼 청크가 0행 무음이었음)."""
    import pandas as pd
    if isinstance(df.columns, pd.MultiIndex):
        return df[sym].dropna(how="all")
    return df.dropna(how="all")


def detect_events(sub):
    """7일 창 DataFrame 에서 분할/배당 이벤트 감지 → ('split'|'div', 'YYYYMMDD') | None.
    v08: 이벤트 '날짜'를 함께 돌려줘 같은 이벤트가 창에 남아 있는 동안 재등록되지 않게 한다.
    (auto_adjust=False + actions=True 일 때만 컬럼 존재 — 없으면 None)"""
    try:
        for col, kind in (("Stock Splits", "split"), ("Dividends", "div")):
            if col in sub.columns:
                hit = sub[col].fillna(0) != 0
                if hit.any():
                    return kind, sub.index[hit][-1].strftime("%Y%m%d")
    except Exception:
        pass
    return None


def utc_stamp():
    """v39: 지금 시각(UTC) 'YYYY-MM-DDTHH:MM:SSZ' — split_events 의 시각 열."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def split_rows(sub):
    """v39: DataFrame 의 Stock Splits 열에서 (효력일 'YYYYMMDD', 비율) 목록. 열이 없거나 값이 이상하면 빈 목록."""
    out = []
    try:
        if "Stock Splits" in sub.columns:
            col = sub["Stock Splits"].fillna(0)
            for idx, v in col[col != 0].items():
                v = float(v)
                if v > 0:
                    out.append((idx.strftime("%Y%m%d"), v))
    except Exception:
        return []
    return out


def record_splits(con, sym, rows, utc):
    """v39: 분할 (효력일, 비율)을 split_events 에 남긴다. 이미 있는 행은 그대로 — 비율이 비어 있던 행(legacy)만 채운다."""
    for d8, ratio in rows:
        con.execute("INSERT OR IGNORE INTO split_events (symbol, date, ratio, detected_utc) VALUES (?,?,?,?)", (sym, d8, ratio, utc))
        con.execute("UPDATE split_events SET ratio=?, detected_utc=COALESCE(detected_utc, ?) WHERE symbol=? AND date=? AND ratio IS NULL",
                    (ratio, utc, sym, d8))


def _adjacent_ratio(con, sym, d8):
    """v39: (sym, d8) 행과 그 직전 행의 adj_close 비율. v46: d8 행이 없으면 d8 뒤 첫 행을 대신 쓴다(이슈 #24 A). 앞이나 뒤에 행이 없으면 None."""
    prev = con.execute("SELECT adj_close FROM daily_ohlcv WHERE symbol=? AND date<? AND adj_close>0 ORDER BY date DESC LIMIT 1", (sym, d8)).fetchone()
    here = con.execute("SELECT adj_close FROM daily_ohlcv WHERE symbol=? AND date>=? AND adj_close>0 ORDER BY date LIMIT 1", (sym, d8)).fetchone()
    return here[0] / prev[0] if prev and here else None


def scale_break(p0, v0, p1, v1):
    """v50: 앞 행(p0, v0) → 뒤 행(p1, v1)이 '가격 기준이 바뀐 단차'인가 — 가격이 SCALE_BREAK_MIN 배 이상 뛰면서 거래량은 그 배수의 역수 쪽으로 줄었다.
    하락 단차는 보지 않는다(분할 미반영과 실제 급락이 둘 다 거래량이 늘어 가를 수 없다). 거래량이 0 이거나 없으면 판정하지 않는다(False)."""
    import math
    if not (p0 and v0 and p1 and v1) or min(p0, v0, p1, v1) <= 0:
        return False
    x = math.log(p1 / p0)
    return x >= math.log(SCALE_BREAK_MIN) and math.log(v0 / v1) > x / 2


def moved_step(con, sym, d8, ratio):
    """v50: 병합(비율 ≤ 1/SCALE_BREAK_MIN)이 앞 이력의 일부에만 반영됐는가 → 단차가 남은 날짜 | None.
    야후가 어떤 날 이후만 조정해 주면(실측: 2026-01-02 — NFE · AMTD · CAPS 등) 분할일은 매끈하고 단차가 그날로 옮겨 간다. 분할일 앞에서 scale_break 이면서
    크기가 1/비율과 SPLIT_JUDGE_MIN 배 안에서 맞는 가장 최근 날짜를 찾는다(평범한 날이라 분할일 같은 큰 등락이 겹치지 않는다 — 실측 01-02 의 11종목은 1.07배 안).
    같은 종목의 다른 분할이 크기가 더 맞거나 그 분할의 효력일이면 그쪽 것으로 본다. 그 날짜 뒤의 병합이 둘 이상 함께 빠졌으면 단차는 비율의 곱이므로 곱도 견준다."""
    import math
    if not ratio or ratio <= 0 or ratio > 1.0 / SCALE_BREAK_MIN * (1 + 1e-9):
        return None
    jump = -math.log(ratio)
    others = con.execute("SELECT date, ratio FROM split_events WHERE symbol=? AND date!=?", (sym, d8)).fetchall()
    rows = con.execute("SELECT date, adj_close, volume FROM daily_ohlcv WHERE symbol=? AND date<? AND adj_close>0 ORDER BY date DESC", (sym, d8)).fetchall()
    for (d1, p1, v1), (_, p0, v0) in zip(rows, rows[1:]):
        if not scale_break(p0, v0, p1, v1):
            continue
        x, near = math.log(p1 / p0), min(jump / 2, math.log(SPLIT_JUDGE_MIN))
        if any(d == d1 for d, _ in others):
            continue
        miss = abs(x - jump)
        if miss < near and not any(r and r > 0 and d > d1 and abs(x + math.log(r)) < miss for d, r in others):
            return d1
        both = jump - sum(math.log(r) for d, r in others if r and 0 < r < 1 and d > d1)
        if both > jump and abs(x - both) < min(near, miss):
            return d1
    return None


def split_state(con, sym, d8, ratio):
    """v39: 저장된 가격에 그 분할이 반영됐는가 → 'adjusted' | 'unadjusted' | None(판정 불가).
    반영 안 된 이력은 분할일에 1/비율 만큼 뛴다(1:30 병합이면 30배, 2:1 분할이면 절반). 반영됐으면 그날의 실제 등락만 남는다.
    r 이 로그 눈금에서 1/비율 쪽에 더 가까우면 반영 안 됨. v42: 비율 자체에 더 가까우면(두 번 조정된 이력) 그것도 반영 안 됨으로 본다. 비율이 SPLIT_JUDGE_MIN 미만이거나 분할일 앞이나 뒤에 가격 행이 하나도 없으면 판정하지 않는다.
    한계: 경계는 √(1/비율) 이다 — 2:1 분할이면 그날 실제 −29.3% 를 넘는 급락, 1:2 병합이면 +41% 를 넘는 급등이 겹칠 때(v42: 반대 방향도 — 1:2 병합일의 −29.3% 넘는 급락 등) 반영된 이력을
    미반영으로 읽는다. 그 경우 값은 덮어쓰지 않고(같은 값을 다시 받을 뿐) GIVE_UP_ATTEMPTS 회 뒤 unadjusted 로 남아 주 1회 다시 받는다."""
    import math
    if not ratio or ratio <= 0:
        return None
    jump = -math.log(ratio)          # 반영 안 됐을 때의 ln(인접 비율)
    if abs(jump) < math.log(SPLIT_JUDGE_MIN):
        return None
    r = _adjacent_ratio(con, sym, d8)
    if r is None or r <= 0:
        return None
    x = math.log(r)
    if min(abs(x - jump), abs(x + jump)) < abs(x):
        return "unadjusted"
    return "unadjusted" if moved_step(con, sym, d8, ratio) else "adjusted"   # v50: 분할일은 매끈해도 앞 이력 일부가 옛 기준이면 반영 안 됨


def split_status(con, sym, d8, ratio):
    """v46: split_events 에 적을 상태. 판정되면 split_state 그대로, 판정할 수 있는 비율인데 분할일 이후 가격 행이 아직 없으면 'pending'
    (행이 들어온 뒤 judge_idle 이 판정), 그 밖(비율이 작음 · 분할일 앞에 행이 없어 틀어질 이력도 없음)은 종전처럼 'unverified'."""
    import math
    st = split_state(con, sym, d8, ratio)
    if st:
        return st
    if ratio and ratio > 0 and abs(math.log(ratio)) >= math.log(SPLIT_JUDGE_MIN):
        last = con.execute("SELECT MAX(date) FROM daily_ohlcv WHERE symbol=? AND adj_close>0", (sym,)).fetchone()[0]
        if last and last < d8:
            return "pending"
    return "unverified"


def step_left(con, sym, d8):
    """v42: 비율을 모르는 분할 — 분할일 인접 비율이 SPLIT_JUDGE_MIN 배 이상(또는 그 역수 이하)으로 남아 있나. 앞이나 뒤에 행이 없으면 False."""
    import math
    r = _adjacent_ratio(con, sym, d8)
    return bool(r and r > 0 and abs(math.log(r)) >= math.log(SPLIT_JUDGE_MIN))


def judge_symbol(con, sym, utc):
    """v39: 그 종목의 split_events 행(비율을 아는 것)을 저장된 가격으로 다시 판정해 status·checked_utc 를 적는다. → {효력일: 상태}."""
    out = {}
    for d8, ratio in con.execute("SELECT date, ratio FROM split_events WHERE symbol=? AND ratio IS NOT NULL", (sym,)).fetchall():
        st = split_status(con, sym, d8, ratio)
        con.execute("UPDATE split_events SET status=?, checked_utc=? WHERE symbol=? AND date=?", (st, utc, sym, d8))
        out[d8] = st
    # v42: 응답에 비율이 없던 분할 — 단차가 남아 있으면 완료로 보지 않는다. 단차가 없으면 종전처럼 상태를 그대로 둔다(고칠 것이 없다)
    for d8, st0 in con.execute("SELECT date, status FROM split_events WHERE symbol=? AND ratio IS NULL", (sym,)).fetchall():
        if step_left(con, sym, d8):
            con.execute("UPDATE split_events SET status='unadjusted', checked_utc=? WHERE symbol=? AND date=?", (utc, sym, d8))
            out[d8] = "unadjusted"
        elif st0 == "unadjusted":   # 비율은 끝내 못 받았지만 다시 받은 가격에서 단차가 사라졌다
            con.execute("UPDATE split_events SET status='adjusted', checked_utc=? WHERE symbol=? AND date=?", (utc, sym, d8))
            out[d8] = "adjusted"
        else:   # v50: 다시 받았는데도 비율이 없었다 — 시각을 남겨 legacy 채우기가 되풀이되지 않게
            con.execute("UPDATE split_events SET checked_utc=? WHERE symbol=? AND date=?", (utc, sym, d8))
    return out


def judge_idle(con, utc):
    """v39: 큐에 없는데 아직 판정 전(pending·legacy)이고 비율을 아는 분할을 저장된 가격으로 판정한다.
    (이미 처리된 분할의 비율이 증분 창에서 뒤늦게 채워진 경우 등.) 반영 안 됨이면 checked_utc 를 비워 둬 곧바로 재확인 대상이 된다. → 판정한 수.
    v42: 비율 없이 완료된 분할(단차가 남은 것)과, 이미 adjusted 인데 지금 기준으로는 아닌 것(두 번 조정된 이력)도 재확인 대상으로 되돌린다.
    v46: 분할일 행이 없어 unverified 로 끝난 행도 다시 본다(상태가 그대로면 건드리지 않는다). pending 이던 것(분할일 이후 행을 기다리던 새 분할)이
    미반영이면 주 1회가 아니라 새 분할과 같이 시도 0회부터 큐에 넣는다. 반영됨으로 보여도 한 번은 다시 받는다 — 분할일과 그 전날 행이 둘 다 늦게 들어오면
    두 행 모두 조정된 값이라 1 로 보이지만, 그 앞 이력은 조정 전 값인 채일 수 있다."""
    n, fresh = 0, {}
    for sym, d8, ratio, st0 in con.execute(
            "SELECT symbol, date, ratio, status FROM split_events WHERE status IN ('pending', 'legacy', 'unverified') AND ratio IS NOT NULL "
            "AND symbol NOT IN (SELECT symbol FROM adjust_queue)").fetchall():
        st = split_status(con, sym, d8, ratio)
        if st == st0:
            continue
        con.execute("UPDATE split_events SET status=?, checked_utc=? WHERE symbol=? AND date=?",
                    (st, None if st == "unadjusted" else utc, sym, d8))
        if st0 == "pending" and (st == "unadjusted" or st == "adjusted" and con.execute(
                "SELECT 1 FROM event_checked WHERE symbol=? AND date=? AND kind='split'", (sym, d8)).fetchone()):
            fresh.setdefault(sym, []).append(d8)
        n += 1
    for sym, d8, ratio in con.execute(   # v42
            "SELECT symbol, date, ratio FROM split_events WHERE (status='adjusted' OR (status IN ('pending', 'legacy') AND ratio IS NULL)) "
            "AND symbol NOT IN (SELECT symbol FROM adjust_queue)").fetchall():
        if step_left(con, sym, d8) if ratio is None else split_state(con, sym, d8, ratio) == "unadjusted":
            con.execute("UPDATE split_events SET status='unadjusted', checked_utc=NULL WHERE symbol=? AND date=?", (sym, d8))
            n += 1
    for sym, dates in fresh.items():
        _enqueue_split(con, sym, dates, utc[:19], 0)   # utc[:19] = 다른 queued_at 과 같은 꼴(러너 시각대는 UTC)
    return n


def migrate_legacy_splits(con, now, utc):
    """v39: v39 이전에 처리된 분할(event_checked 의 split)을 split_events 로 한 번 옮긴다(비율 NULL · status='legacy').
    그중 분할일 단차가 SPLIT_JUDGE_MIN 배 이상인 종목만 split 사유로 다시 큐에 넣는다 — 비율은 재수집 응답에서 읽고, 실제 급등락이면 '반영됨'으로 판정된다.
    기존 표의 행은 지우지 않는다(큐에 넣기만). 이미 옮긴 행은 건너뛰므로 다시 불러도 같다. → (옮긴 수, 큐에 넣은 종목 수)."""
    import math
    todo = con.execute("SELECT e.symbol, e.date FROM event_checked e WHERE e.kind='split' AND NOT EXISTS "
                       "(SELECT 1 FROM split_events s WHERE s.symbol=e.symbol AND s.date=e.date)").fetchall()
    by_sym = {}
    for sym, d8 in todo:
        con.execute("INSERT OR IGNORE INTO split_events (symbol, date, status) VALUES (?,?,'legacy')", (sym, d8))
        r = _adjacent_ratio(con, sym, d8)
        if r and abs(math.log(r)) >= math.log(SPLIT_JUDGE_MIN):
            by_sym.setdefault(sym, []).append(d8)
    for sym, dates in by_sym.items():
        _enqueue_split(con, sym, dates, now, 0)
    return len(todo), len(by_sym)


def _enqueue_split(con, sym, dates, now, attempts):
    """v39: split 사유로 큐에 넣는다(이미 다른 사유로 대기 중이면 split 로 올린다 — 전체 재수집이 함께 고친다)."""
    detail = ",".join(sorted(dates))
    cur = con.execute("INSERT OR IGNORE INTO adjust_queue VALUES (?,?,?,?,?)", (sym, "split", detail, now, attempts))
    if cur.rowcount == 0:
        con.execute("UPDATE adjust_queue SET reason='split', detail=?, queued_at=? WHERE symbol=? AND reason!='split'", (detail, now, sym))


def requeue_unadjusted(con, symbols, now, utc_cutoff):
    """v39: 끝내 반영 안 된 분할(status='unadjusted') 가운데 마지막 확인이 utc_cutoff 보다 오래됐고 아직 상장 목록에 있는 종목을
    다시 큐에 넣는다. 시도 수를 GIVE_UP_ATTEMPTS − 1 로 넣어, 이번에도 반영 안 됐으면 한 번 만에 다시 봉인된다. → 넣은 종목 수."""
    listed = set(symbols)
    by_sym = {}
    for sym, d8 in con.execute("SELECT symbol, date FROM split_events WHERE status='unadjusted' AND (checked_utc IS NULL OR checked_utc < ?)",
                               (utc_cutoff,)).fetchall():
        if sym in listed and not con.execute("SELECT 1 FROM adjust_queue WHERE symbol=?", (sym,)).fetchone():
            by_sym.setdefault(sym, []).append(d8)
    for sym, dates in by_sym.items():
        _enqueue_split(con, sym, dates, now, GIVE_UP_ATTEMPTS - 1)
    return len(by_sym)


def requeue_legacy(con, symbols, now, cap=LEGACY_FILL_CAP):
    """v50: 비율을 모르는 채 완료된 v39 이전 분할(legacy)을 split 사유로 다시 받아 비율을 채운다 — 한 분할에 한 번(checked_utc 가 비어 있는 것만), 최근 분할부터.
    비율을 알아야 옮겨 간 단차(moved_step)를 볼 수 있고 분할 이력(작업 세트 1)도 채워진다. → 넣은 종목 수."""
    listed, by_sym = set(symbols), {}
    for sym, d8 in con.execute("SELECT symbol, date FROM split_events WHERE status='legacy' AND ratio IS NULL AND checked_utc IS NULL "
                               "AND symbol NOT IN (SELECT symbol FROM adjust_queue) ORDER BY date DESC, symbol").fetchall():
        if sym in listed and (sym in by_sym or len(by_sym) < cap):
            by_sym.setdefault(sym, []).append(d8)
    for sym, dates in by_sym.items():
        _enqueue_split(con, sym, dates, now, 0)
    return len(by_sym)


def requeue_sealed(con, symbols, now, utc, utc_cutoff, cap=SEAL_RECHECK_CAP):
    """v50: 봉인한 절벽(cliff_checked) 가운데 단차가 그대로인 것을 한 번 더 받아 본다. 봉인 시각이 utc_cutoff 보다 오래됐고 상장 목록에 있는 것.
    시도 수를 GIVE_UP_ATTEMPTS − 1 로 넣어 이번에도 그대로면 한 번 만에 끝난다. scale_break(가격 기준이 바뀐 모양)부터, 그다음 최근 날짜부터. → 넣은 종목 수."""
    # v50 이전 봉인은 시각을 모른다 → 단차 날짜를 봉인 시각으로 본다(최근 것은 SEAL_RECHECK_DAYS 를 채운 뒤에 — 하나뿐인 재확인을 너무 일찍 쓰지 않게)
    for sym, d8 in con.execute("SELECT symbol, date FROM cliff_checked c WHERE NOT EXISTS "
                               "(SELECT 1 FROM cliff_recheck r WHERE r.symbol=c.symbol AND r.date=c.date)").fetchall():
        if cliff_still(con, sym, d8):
            con.execute("INSERT INTO cliff_recheck (symbol, date, sealed_utc) VALUES (?,?,?)", (sym, d8, f"{d8[:4]}-{d8[4:6]}-{d8[6:]}T00:00:00Z"))
    listed, due = set(symbols), {}
    for sym, d8 in con.execute("SELECT symbol, date FROM cliff_recheck WHERE checked_utc IS NULL AND sealed_utc < ? "
                               "AND symbol NOT IN (SELECT symbol FROM adjust_queue)", (utc_cutoff,)).fetchall():
        if sym not in listed:
            continue
        if cliff_still(con, sym, d8):
            due.setdefault(sym, []).append(d8)
        else:   # 다른 사유로 다시 받으면서 이미 풀렸다
            con.execute("UPDATE cliff_recheck SET checked_utc=? WHERE symbol=? AND date=?", (utc, sym, d8))
    first = sorted(due, key=lambda s: (not any(scale_break(*_step_rows(con, s, d)) for d in due[s]), -int(max(due[s])), s))[:cap]
    for sym in first:
        con.execute("INSERT INTO adjust_queue VALUES (?,?,?,?,?)", (sym, "cliff", ",".join(sorted(due[sym])), now, GIVE_UP_ATTEMPTS - 1))
    return len(first)


def register_gaps(con, symbols, now):
    """v40: 증분 창으로는 못 메우는 시세 구멍 — 유니버스 종목인데 마지막 저장일이 DB 최신일보다 GAP_MIN_DAYS(달력일) 넘게 오래된 것 — 을
    gap 사유로 큐에 넣는다(전체 이력 재수집). **증분 수집 전에** 불러야 한다(증분이 최근 행을 넣고 나면 구멍이 이력 안쪽에 숨는다).
    같은 (종목, 마지막 저장일)은 event_checked 로 한 번만 등록된다 — 거래가 멈춘 종목이 매일 다시 등록되지 않는다. → 등록한 종목 목록."""
    last = dict(con.execute("SELECT symbol, MAX(date) FROM daily_ohlcv GROUP BY symbol"))
    if not last:
        return []
    g = max(last.values())
    cut = (dt.date(int(g[:4]), int(g[4:6]), int(g[6:])) - dt.timedelta(days=GAP_MIN_DAYS)).strftime("%Y%m%d")
    return [s for s in symbols if s in last and last[s] < cut and register_event(con, s, "gap", last[s], now)]


def register_holes(con, symbols, now, members=()):
    """v58: 최근 252거래일 안쪽에 빈 봉이 있는 종목을 hole 사유로 큐에 넣는다(전체 이력 재수집). → 등록한 {종목: 빈 날짜 목록}.
    왜: 증분 창(7일)을 벗어난 구멍은 아무도 채우지 않고, 그 날이 mom12 의 기준일(21 · 252거래일 전)이 되면 종목이 점수에서 빠진다
    (실측 SNDK: 20261120 · 20261123 이 약 40일 비어 있어 20261222 · 20261223 점수에 없음).
    대상 = 최근 5세션 us_mus_v0 점수 종목과 지수 구성 종목(members) 중 지금 수집 대상인 것. 첫 봉 앞은 구멍이 아니고, 최근 7일은 증분 수집이 채운다.
    봉이 덜 들어온 날(기준 행수의 90% 미만)은 세지 않는다 — 종목의 구멍이 아니라 그날의 부분 수집이다(전 종목이 큐로 몰리지 않게)."""
    from us_calendar import baseline, index_dates_for, trading_dates
    last = con.execute("SELECT MAX(date) FROM daily_ohlcv").fetchone()[0]
    if not last:
        return {}
    g = dt.date(int(last[:4]), int(last[4:6]), int(last[6:]))
    since = (g - dt.timedelta(days=int(HOLE_WINDOW * 1.6))).strftime("%Y%m%d")
    counts = dict(con.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE date>=? AND close>0 GROUP BY date ORDER BY date", (since,)))
    days = trading_dates(con, counts, index_dates_for(OHLCV_DB))[0][-HOLE_WINDOW:]
    cut = (g - dt.timedelta(days=GAP_MIN_DAYS)).strftime("%Y%m%d")
    look = [d for d in days if d < cut and counts[d] >= LOW_YIELD_FRAC * baseline(counts, d)]
    try:
        scored = {s for (s,) in con.execute("SELECT DISTINCT symbol FROM score_daily WHERE model=? AND date IN "
                                            "(SELECT DISTINCT date FROM score_daily WHERE model=? ORDER BY date DESC LIMIT ?)", (SCORE_MODEL, SCORE_MODEL, MISS_LOOKBACK))}
    except sqlite3.OperationalError:
        scored = set()
    want = (scored | set(members)) & set(symbols)
    if not look or not want:
        return {}
    have = {}
    for s, d in con.execute("SELECT symbol, date FROM daily_ohlcv WHERE date>=? AND date<? AND close>0", (days[0], cut)):
        if s in want:
            have.setdefault(s, set()).add(d)
    queued = {s for (s,) in con.execute("SELECT symbol FROM adjust_queue")}
    recent = (dt.date.fromisoformat(now[:10]) - dt.timedelta(days=HOLE_RECHECK_DAYS)).strftime("%Y%m%d")
    due = {}
    for s, h in have.items():
        first = min(h)
        holes = [d for d in look if d > first and d not in h]
        if not holes or s in queued:
            continue
        tried = [d for (d,) in con.execute("SELECT date FROM event_checked WHERE symbol=? AND kind='hole'", (s,))]   # 받아 본 날(실행 날짜)
        open_ = [d for d in holes if sum(t > d for t in tried) < HOLE_TRIES]
        if open_ and not any(t > recent for t in tried):
            due[s] = open_
    ref = {days[-k - 1] for k in (*range(16, 22), *range(247, 253)) if k < len(days)}   # 며칠 안에 기준일이 될 날 — 상한에 걸리면 이쪽부터
    out = {}
    for s in sorted(due, key=lambda s: (not ref & set(due[s]), s))[:HOLE_CAP]:
        if register_event(con, s, "hole", now[:10].replace("-", ""), now):
            out[s] = due[s]
    return out


def index_members():
    """v58: 최신 지수 구성 종목(S&P500 · NDX100, 야후 표기). 표가 없으면 빈 집합."""
    con = sqlite3.connect(f"file:{SEED_DB}?mode=ro", uri=True)
    try:
        return {s.replace(".", "-") for (s,) in con.execute(
            "SELECT DISTINCT m.symbol FROM index_membership m WHERE m.date=(SELECT MAX(date) FROM index_membership WHERE idx=m.idx)")}
    except sqlite3.OperationalError:
        return set()
    finally:
        con.close()


def listing_changes(symbols, days=GRACE_DAYS):
    """v49: 상장 목록 이벤트 → (ends, gone, new), 모두 {종목(야후 표기): 날짜}.
    ends = 사라졌고 지금 수집 대상에 없는 종목 전부의 사라진 날. gone = 그중 최신 라벨에서 days(달력일) 안에 사라졌고 수집 대상이던 것(ETF·워런트·유닛·라이츠 제외).
    new = days 안에 새로 나타났고 지금 수집 대상(symbols)인 것."""
    con = sqlite3.connect(f"file:{SEED_DB}?mode=ro", uri=True)
    try:
        last = con.execute("SELECT MAX(date) FROM listing_daily").fetchone()[0]
        cut = (dt.datetime.strptime(last, "%Y%m%d") - dt.timedelta(days=days)).strftime("%Y%m%d")
        universe, ends, gone, new = set(symbols), {}, {}, {}
        for s, kind, d8 in con.execute("SELECT symbol, event, MAX(date) FROM listing_events GROUP BY symbol, event").fetchall():
            y = s.replace(".", "-").replace("$", "-P")
            if kind == "NEW" and y in universe and d8 >= cut:
                new[y] = d8
            elif kind == "DISAPPEARED" and y not in universe and s.isascii():
                ends[y] = d8
                if d8 >= cut:
                    row = con.execute("SELECT name, etf FROM listing_daily WHERE symbol=? AND date<? ORDER BY date DESC LIMIT 1", (s, d8)).fetchone()
                    if row and row[1] != "Y" and not name_excluded(row[0]):
                        gone[y] = d8
    finally:
        con.close()
    return ends, gone, new


def scored_dates(con):
    """v49: 점수(SCORE_MODEL)가 적재된 날짜 집합. 표가 없으면 빈 집합."""
    try:
        return {d for (d,) in con.execute("SELECT DISTINCT date FROM score_daily WHERE model=?", (SCORE_MODEL,))}
    except sqlite3.OperationalError:
        return set()


def trim_delisted(sub, end, scored):
    """v49: 사라진 종목의 응답에서 저장해도 되는 봉만 — 사라진 날(end)까지이면서, 그 날짜의 점수가 이미 적재됐거나 점수 기록이 시작되기 전인 것.
    그 뒤의 봉은 장외 거래이거나 새 코드로 이어진 시세의 옛 코드 별칭이라 받지 않는다."""
    first = min(scored, default="")
    return sub[[d <= end and (d in scored or d < first) for d in sub.index.strftime("%Y%m%d")]]


def register_new(con, new, now):
    """v49(이슈 #20): 새로 나타났고 시세 행이 하나도 없는 종목을 new 사유로 큐에 넣는다(전체 이력). **증분 수집 전에** 불러야 한다 —
    증분이 7일 치를 넣고 나면 '행이 없음'으로 가릴 수 없다. 이미 행이 있는 종목은 넣지 않으므로 지난 코드 변경분에 소급되지 않는다. → 등록한 종목 목록.
    재확인: 이 경로로 한 번 받았는데 등장 전 창(GRACE_DAYS)보다 오래된 봉이 없으면 GRACE_DAYS 동안 실행마다 다시 넣는다 — 야후가 옛 코드의 이력을 며칠 늦게 옮기는 경우
    (실측 새 코드 약 77개 중 6개: AVZO · VESI 등). 진짜 신규 상장도 같은 모양이라 몇 번 더 받지만 이력이 짧아 부담이 없다."""
    out = []
    for s, d8 in sorted(new.items()):
        first = con.execute("SELECT MIN(date) FROM daily_ohlcv WHERE symbol=?", (s,)).fetchone()[0]
        if first:
            old = (dt.datetime.strptime(d8, "%Y%m%d") - dt.timedelta(days=GRACE_DAYS)).strftime("%Y%m%d")
            if first < old or not con.execute("SELECT 1 FROM event_checked WHERE symbol=? AND kind='new'", (s,)).fetchone():
                continue
        key = now[:10].replace("-", "") if first else d8      # 재확인은 실행 날짜로 — 하루 한 번
        if register_event(con, s, "new", key, now):
            out.append(s)
    return out


def grace_scale_ok(con, s, sub):
    """v49: 새 응답이 저장된 이력과 같은 가격 기준인가 — 겹치는 마지막 날짜의 종가·수정 종가를 견준다. 겹치는 날이 없으면 확인할 수 없으므로 False."""
    for idx in reversed(sub.index):
        row = con.execute("SELECT close, adj_close FROM daily_ohlcv WHERE symbol=? AND date=?", (s, idx.strftime("%Y%m%d"))).fetchone()
        r = sub.loc[idx]
        if row and row[0] and row[1] and r["Close"] > 0 and r["Adj Close"] > 0:
            return abs(r["Close"] / row[0] - 1) <= GRACE_SCALE_TOL and abs(r["Adj Close"] / row[1] - 1) <= GRACE_SCALE_TOL
    return False


def collect_grace(con, gone, fetch_kw, now, cap=GRACE_CAP):
    """v49(이슈 #21): 상장 목록에서 빠진 종목의 마지막 봉을 채운다. gone = {종목: 사라진 날 D}. → (요청 종목 수, 새 행 수, D 봉이 있는 종목 수).
    저장하는 것은 trim_delisted 를 지난 봉뿐이다. 시세 수집은 점수 계산보다 먼저 돌므로 D 의 봉은 보통 다음 실행에서 들어간다. 있는 행은 건드리지 않는다(IGNORE).
    창 안에 분할이 있거나 새 응답의 가격 기준이 저장된 이력과 다르면 봉만 끼우지 않고 split · gap 사유로 큐에 넣는다 — 전체 이력을 한 기준으로 다시 받으면서(process_queue 의 ends) 마지막 봉도 들어온다.
    증분 수집이 상장 중인 종목에 하는 것(분할 기록 · 재조정 등록)과 같은 자리다."""
    def has_last(s):
        return con.execute("SELECT 1 FROM daily_ohlcv WHERE symbol=? AND date=?", (s, gone[s])).fetchone() is not None
    todo = sorted((s for s in gone if not has_last(s)), key=lambda s: (gone[s], s))[:cap]   # 유예가 먼저 끝나는 것부터
    if not todo:
        return 0, 0, len(gone)
    scored = scored_dates(con)
    n, held = 0, []
    for i in range(0, len(todo), CHUNK):
        batch = todo[i:i + CHUNK]
        try:
            df = fetch_chunk(batch, actions=True, **fetch_kw)
        except Exception as e:
            print(f"  ⚠️ 유예 수집 묶음 실패(다음 실행 재시도): {e}")
            continue
        for s in batch:
            try:
                sub = sub_frame(df, s, len(batch))
                if not len(sub) or not con.execute("SELECT 1 FROM daily_ohlcv WHERE symbol=? LIMIT 1", (s,)).fetchone():
                    continue
                splits = [(d8, r) for d8, r in split_rows(sub) if d8 <= gone[s]]   # 사라진 날 뒤의 분할은 새 코드 것
                record_splits(con, s, splits, utc_stamp())
                if splits:
                    register_event(con, s, "split", splits[-1][0], now)
                elif not grace_scale_ok(con, s, sub):
                    register_event(con, s, "gap", gone[s], now)
                if con.execute("SELECT 1 FROM adjust_queue WHERE symbol=?", (s,)).fetchone() or not grace_scale_ok(con, s, sub):
                    held.append(s)
                    continue   # 큐가 전체 이력으로 채운다. 이미 한 번 다시 받았는데도 기준이 다르면 저장하지 않는다
                n += store(con, trim_delisted(sub, gone[s], scored), s)
            except Exception:
                continue   # 야후가 이미 지운 종목 — 유예 기간 동안 다음 실행이 다시 묻는다
        con.commit()
        time.sleep(SLEEP_BETWEEN)
    if held:   # 야후는 목록에서 빠진 코드의 앞 이력을 지우고 최근 며칠만 남기기도 한다(실측 2026-12-26: MKTX · BOLD 등) — 그러면 겹치는 날이 없어 기준을 확인할 수 없다
        print(f"  ↷ 유예: 가격 기준이 다르거나 확인할 수 없어 봉을 저장하지 않은 {len(held)}종목(전체 재수집 대기 포함) — {', '.join(held[:2 * SAMPLE_SYMS])}")
    return len(todo), n, sum(has_last(s) for s in gone)


def register_event(con, sym, kind, date8, now):
    """v08 이벤트 등록: 이미 처리한 (sym,date,kind) 는 무시. 큐에 있으면 우선순위가 높을 때만 승격
    (cliff 로 대기 중인 심볼에 진짜 split 이 오면 split 로). 반환: 등록/승격 여부."""
    if con.execute("SELECT 1 FROM event_checked WHERE symbol=? AND date=? AND kind=?",
                   (sym, date8, kind)).fetchone():
        return False
    row = con.execute("SELECT reason, detail FROM adjust_queue WHERE symbol=?", (sym,)).fetchone()
    if row is None:
        con.execute("INSERT INTO adjust_queue VALUES (?,?,?,?,0)", (sym, kind, date8, now))
        return True
    if REASON_PRI[kind] < REASON_PRI.get(row[0], 9):
        # 승격: 기존 detail(절벽 날짜 등)은 잃어도 됨 — 전체 재수집이 절벽도 함께 고친다
        con.execute("UPDATE adjust_queue SET reason=?, detail=?, queued_at=? WHERE symbol=?",
                    (kind, date8, now, sym))
        return True
    return False


_CLIFF_TARGETS = [t for k in SPLIT_RATIOS for t in (1.0 / k, float(k))]


def is_cliff(p0, v0, p1, v1):
    """v50: 앞 행 → 뒤 행이 다시 받아 볼 절벽인가 — 정수 분할비 표(±6%), scale_break, 또는 CLIFF_UP_MIN 배 이상 뛰면서 거래량이 준 것."""
    r = p1 / p0
    return (any(abs(r - t) / t < 0.06 for t in _CLIFF_TARGETS) or scale_break(p0, v0, p1, v1)
            or bool(r >= CLIFF_UP_MIN and v0 and v1 and v1 < v0))


def scan_cliffs(con):
    """DB의 인접일 adj_close 비율이 정수분할비(±6%) 근처이거나 표 밖이라도 기준이 바뀐 것으로 의심되는(v50 is_cliff) (symbol, date) 탐지.
    cliff_checked 에 있는 것은 제외. 반환: [(symbol, date, ratio)].
    주의: 실제 급등락도 걸릴 수 있으나 재수집은 같은 값을 덮어쓸 뿐이라 무해 —
    성공 시 cliff_checked 에 기록돼 반복 등록되지 않는다."""
    lo, hi = max(t for t in _CLIFF_TARGETS if t < 1) * 1.06, min(t for t in _CLIFF_TARGETS if t > 1) * 0.94   # 이 사이는 어느 판정에도 안 걸린다(대부분의 행)
    checked = set(con.execute("SELECT symbol, date FROM cliff_checked"))
    out = []
    cur = con.execute(
        "SELECT symbol, date, adj_close, volume FROM daily_ohlcv "
        "WHERE adj_close > 0 ORDER BY symbol, date")
    prev_sym, prev_px, prev_v = None, None, None
    for sym, d, px, v in cur:
        if sym == prev_sym and prev_px and px:
            r = px / prev_px
            if not lo < r < hi and (sym, d) not in checked and is_cliff(prev_px, prev_v, px, v):
                out.append((sym, d, round(r, 4)))
        prev_sym, prev_px, prev_v = sym, px, v
    return out


def _step_rows(con, sym, d8):
    """v50: scale_break 에 넣을 (앞 종가, 앞 거래량, 뒤 종가, 뒤 거래량) — d8 까지의 마지막 두 행(cliff_still 과 같은 두 행). 행이 모자라면 None 넷."""
    rows = con.execute("SELECT adj_close, volume FROM daily_ohlcv WHERE symbol=? AND date<=? AND adj_close>0 ORDER BY date DESC LIMIT 2", (sym, d8)).fetchall()
    return (*rows[1], *rows[0]) if len(rows) == 2 else (None,) * 4


def cliff_still(con, sym, d8):
    """v08: 재수집 뒤에도 (sym, d8) 절벽이 남아 있는가. 야후는 분할 직후 1~2일간 과거 행을
    아직 조정하지 않은 채 돌려주기도 한다(실측 APH 2:1 20260901 — 재수집 성공 처리됐지만
    절벽 그대로). 이때 cliff_checked 로 봉인하면 영구 오염 → 남아 있으면 봉인하지 않는다. v50: 판정은 scan_cliffs 와 같은 is_cliff."""
    p0, v0, p1, v1 = _step_rows(con, sym, d8)
    return bool(p0) and is_cliff(p0, v0, p1, v1)


def missing_latest(con, symbols):
    """v09: (최신 거래일, 전일, 결측 심볼 목록, 대상 수). 결측 = 전일 행은 있는데 최신일 행이 없는 유니버스 심볼.
    심볼 수가 최근 25일 최대의 STRAY_FRAC 미만인 잔행 날짜(휴장일에 흘린 1~2행)는 거래일로 치지 않는다 —
    최신 행 날짜가 잔행이면 그 앞의 진짜 거래일을 최신일로 본다."""
    rows = con.execute(
        "SELECT date, COUNT(*) FROM daily_ohlcv GROUP BY date ORDER BY date DESC LIMIT 25").fetchall()
    if len(rows) < 2:
        return None, None, [], 0
    peak = max(n for _, n in rows)
    real = [d for d, n in rows if n >= STRAY_FRAC * peak]
    if len(real) < 2:
        return None, None, [], 0
    d_t, d_p = real[0], real[1]
    have = {s for (s,) in con.execute("SELECT symbol FROM daily_ohlcv WHERE date=?", (d_t,))}
    # 직전 하루만 보면 이틀째 못 받은 종목이 분모에서 빠져 '정상'이 된다(실측 SNDK: 20261222 · 20261223 두 세션 결손) → 직전 MISS_LOOKBACK 거래일 중 하루라도 봉이 있으면 대상
    back = real[1:1 + MISS_LOOKBACK]
    prev = {s for (s,) in con.execute(f"SELECT DISTINCT symbol FROM daily_ohlcv WHERE date IN ({','.join('?' * len(back))})", back)}
    want = set(symbols) & prev
    return d_t, d_p, sorted(want - have), len(want)


def _queue_fail(con, sym, reason, detail, max_attempts=GIVE_UP_ATTEMPTS, answered=False):
    """재수집 실패(0행·예외) 처리: 시도 횟수 증가, max_attempts 회째엔 포기 —
    큐에서 제거하고 cliff 는 checked 표기(상폐 심볼이 큐를 영구 점유하는 것 방지.
    데이터는 원래 값 그대로 남는다 — 잘못 덮어쓰는 일은 없음).
    v50: answered=True 는 응답을 받아 저장했는데 단차가 남은 경우 — '상폐 추정 · 원본 유지'가 아니므로 문구는 부르는 쪽이 적는다."""
    con.execute("UPDATE adjust_queue SET attempts = attempts + 1 WHERE symbol=?", (sym,))
    a = con.execute("SELECT attempts FROM adjust_queue WHERE symbol=?", (sym,)).fetchone()
    if a and a[0] >= max_attempts:
        con.execute("DELETE FROM adjust_queue WHERE symbol=?", (sym,))
        utc = utc_stamp()
        if reason == "cliff" and detail:
            for dd in detail.split(","):
                con.execute("INSERT OR IGNORE INTO cliff_checked VALUES (?,?)", (sym, dd))
                # v50: 처음 봉인이면 봉인 시각을, 재확인이면 마친 시각을 남긴다. 재확인인데 응답이 없었으면 봉인 시각만 미뤄 다음 주기에 다시 본다
                if con.execute("INSERT OR IGNORE INTO cliff_recheck (symbol, date, sealed_utc) VALUES (?,?,?)", (sym, dd, utc)).rowcount == 0:
                    con.execute(f"UPDATE cliff_recheck SET {'checked_utc' if answered else 'sealed_utc'}=? WHERE symbol=? AND date=?", (utc, sym, dd))
        if reason == "split":   # v50: 응답이 없어 끝난 재확인도 시각을 남긴다(안 남기면 다음 실행에 또 등록된다)
            con.execute("UPDATE split_events SET checked_utc=? WHERE symbol=? AND (status='unadjusted' OR ratio IS NULL)", (utc, sym))
        if reason == "hole":    # v58: 응답이 없어 끝난 것도 받아 본 날로 남긴다 — 등록한 날(detail)이 아니라 포기한 날(안 그러면 간격이 이미 지나 다음 실행에 또 등록된다)
            con.execute("INSERT OR IGNORE INTO event_checked VALUES (?,?,?)", (sym, utc[:10].replace("-", ""), reason))
        if not answered:
            print(f"  [포기] {sym} — 이번에도 응답 없음, 큐에서 뺌 · 원본 유지")   # 재확인은 한 번 만에 여기로 오므로 횟수 · 상폐 추정을 적지 않는다
        return True   # v39: 포기했는지 알려 준다(부르는 쪽이 문구·봉인을 실제 처리대로)
    return False


def select_queue(con, cap=REPAIR_CAP, reserve=DIV_RESERVE):
    """이번 실행에 처리할 큐 항목. v08: 분할 > 절벽(50% 오염) > 배당(~1% 드리프트) — 배당이 절벽을 굶기지 않게.
    v15: 반대로 절벽이 배당을 굶겼다(실측 09-27: 절벽 245건이 상한 200을 매번 차지, 배당 1,304건 시도 0회 3주).
    배당에 reserve 슬롯을 남기고, 배당이 모자라면 남은 슬롯은 다시 절벽으로 채운다. attempts 는 _queue_fail 이 관리.
    v16: ① 분할은 예약과 무관하게 항상 먼저(예약은 절벽 몫에서만 뗀다 — v15 는 분할까지 배당 뒤로 밀 수 있었다)
         ② OFFSET 이어붙이기 제거 + 정렬키에 symbol — 배당 1,304건이 같은 queued_at 이라 두 번 나눠 뽑으면 중복·누락 위험.
    v17: 같은 사유 안에서는 **시도 횟수가 적은 것부터**. 재수집해도 안 고쳐지는 절벽(실제 급락 오탐·야후 미조정)이
         오래된 순으로 매 실행 앞자리를 차지해, 새로 생긴 진짜 분할 절벽이 그 뒤에서 기다렸다(러너 #68: 200 중 53 완료,
         나머지 다수 '↻ 절벽 잔존'). 실패한 항목은 자연히 뒤로 가고, GIVE_UP_ATTEMPTS 에 닿으면 v08 대로 봉인된다."""
    def pick(where, limit):
        if limit <= 0:
            return []
        return con.execute(
            "SELECT symbol, reason, detail FROM adjust_queue WHERE " + where +
            " ORDER BY reason != 'new', attempts, queued_at, symbol LIMIT ?", (limit,)).fetchall()   # v49: 배당 묶음 안에서 새 종목 먼저(하루 몇 개뿐)
    other = "reason NOT IN ('split', 'cliff')"          # div(및 미지정 사유) — v08 의 ELSE 2 와 같은 묶음
    splits = pick("reason = 'split'", cap)
    n_other = con.execute(f"SELECT COUNT(*) FROM adjust_queue WHERE {other}").fetchone()[0]
    div_slots = min(reserve, n_other, cap - len(splits))
    cliffs = pick("reason = 'cliff'", cap - len(splits) - div_slots)
    return splits + cliffs + pick(other, cap - len(splits) - len(cliffs))


def process_queue(con, cap=REPAIR_CAP, ends=None):
    """adjust_queue 심볼의 전체 3년 이력 재수집(REPLACE). 성공 시 큐에서 제거,
    reason='cliff' 는 cliff_checked 에 기록. 실패는 큐에 남아 다음 실행이 재시도.
    v49: ends = {상장 목록에서 사라진 종목: 사라진 날} — 이 종목들은 trim_delisted 를 거쳐 저장한다."""
    todo = select_queue(con, cap)
    if not todo:
        return 0
    n_left = con.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0]
    print(f"[재조정] 큐 {n_left}심볼 중 {len(todo)}개 처리(상한 {cap}) — 전체 이력 재수집")
    # 시작일 = 배치 내 심볼들의 '최고(最古) 저장일' 최솟값 − 7일 여유.
    #   오늘−3년으로 하면 원백필보다 늦게 시작해 경계에 새 가짜 절벽이 남는다(결함 수정 v2).
    #   v49: 단 늦어도 HISTORY_START 부터 — 새 종목만 모인 묶음이 최근 며칠만 받지 않게.
    fixed = 0
    utc = utc_stamp()
    scored = scored_dates(con) if ends else set()
    t0 = time.monotonic()
    for i in range(0, len(todo), CHUNK):
        if time.monotonic() - t0 > QUEUE_BUDGET_S:   # v49: 시도 수는 올리지 않는다(요청하지 않았으므로)
            print(f"::warning::재조정 시간 상한 {QUEUE_BUDGET_S}초 — {len(todo) - i}심볼은 큐에 두고 다음 실행이 이어 받음")
            break
        batch = todo[i:i + CHUNK]
        syms = [t[0] for t in batch]
        d0 = con.execute(
            "SELECT MIN(date) FROM daily_ohlcv WHERE symbol IN (%s)"
            % ",".join("?" * len(syms)), syms).fetchone()[0]
        start = dt.date(int(HISTORY_START[:4]), int(HISTORY_START[4:6]), int(HISTORY_START[6:]))
        if d0:
            start = min(start, dt.date(int(d0[:4]), int(d0[4:6]), int(d0[6:])) - dt.timedelta(days=7))
        start = start.isoformat()
        try:
            df = fetch_chunk(syms, start=start, actions=True)   # v39: 같은 응답에서 Stock Splits(비율)를 읽는다 — 요청 수 그대로
        except Exception as e:
            print(f"  ⚠️ 재조정 배치 실패(다음 실행 재시도): {e}")
            # v08: 배치 예외도 시도 횟수에 센다 — 안 세면 영구 무한 재시도(리뷰 M4)
            con.executemany("UPDATE adjust_queue SET attempts = attempts + 1 WHERE symbol=?",
                            [(t[0],) for t in batch])
            con.commit()
            time.sleep(10)
            continue
        for sym, reason, detail in batch:
            try:
                sub = sub_frame(df, sym, len(syms))
                if ends and sym in ends:   # v49
                    d_min = con.execute("SELECT MIN(date) FROM daily_ohlcv WHERE symbol=?", (sym,)).fetchone()[0]
                    late = d_min and len(sub) and (sub.index[0].date() - dt.date(int(d_min[:4]), int(d_min[4:6]), int(d_min[6:]))).days > GAP_MIN_DAYS
                    sub = trim_delisted(sub, ends[sym], scored)
                    if late:   # 야후가 옛 코드의 앞 이력을 이미 지웠다 — 뒷부분만 덮으면 이력 안에 기준이 둘이 된다
                        sub = sub[:0]
                n = store(con, sub, sym, replace=True)
                if n > 0:
                    dates = [dd for dd in (detail or "").split(",") if dd]
                    record_splits(con, sym, split_rows(sub), utc)   # v39: 응답에 있는 분할 비율을 남긴다(그 종목의 지난 분할 포함)
                    states = judge_symbol(con, sym, utc)            #       방금 저장한 가격으로 반영 여부 판정
                    if reason == "cliff" and any(cliff_still(con, sym, dd) for dd in dates):
                        # v08: 재수집했는데 절벽이 그대로(야후 미조정 지연) — 봉인하지 않고 재시도 대기
                        again = con.execute("SELECT 1 FROM cliff_recheck WHERE symbol=? AND date IN (%s)" % ",".join("?" * len(dates)), (sym, *dates)).fetchone()
                        if _queue_fail(con, sym, reason, detail, answered=True):   # v39: 포기한 실행은 실제 처리(봉인)대로 적는다
                            print(f"  ↻ {sym} 재수집 후에도 절벽 잔존 — " + ("재확인에서도 그대로라 끝냄(다시 받지 않음)" if again else
                                  f"{GIVE_UP_ATTEMPTS}회째라 봉인({SEAL_RECHECK_DAYS}일 뒤 한 번 재확인)"))
                        else:
                            print(f"  ↻ {sym} 재수집 후에도 절벽 잔존 — 봉인 안 함, 다음 실행 재시도")
                        continue
                    bad = [dd for dd in dates if states.get(dd) == "unadjusted"]
                    if reason == "split" and bad:
                        # v39: 분할이 아직 반영 안 된 응답 — 완료 처리하지 않는다(종전엔 확인 없이 event_checked 에 적혔다)
                        con.executemany("UPDATE split_events SET attempts = attempts + 1 WHERE symbol=? AND date=?", [(sym, dd) for dd in bad])
                        moved = {dd: moved_step(con, sym, dd, r) for dd, r in con.execute("SELECT date, ratio FROM split_events WHERE symbol=?", (sym,)).fetchall() if dd in bad}
                        label = ",".join(f"{dd} — {moved[dd]} 앞 이력이 옛 기준" if moved.get(dd) else dd for dd in bad)   # v50
                        if _queue_fail(con, sym, reason, detail, answered=True):
                            tries = con.execute("SELECT MAX(attempts) FROM split_events WHERE symbol=? AND date IN (%s)" % ",".join("?" * len(bad)), (sym, *bad)).fetchone()[0]
                            for dd in dates:   # 매일 다시 등록되지 않게 막고, 주 1회 재확인(requeue_unadjusted)에 맡긴다
                                con.execute("INSERT OR IGNORE INTO event_checked VALUES (?,?,?)", (sym, dd, reason))
                            print(f"  ↻ {sym} 분할({label}) 미반영(누적 {tries}회) — unadjusted 로 남기고 {SPLIT_RECHECK_DAYS}일 뒤 재확인")
                        else:
                            print(f"  ↻ {sym} 재수집 응답에 분할({label})이 아직 반영 안 됨 — 완료 처리 안 함, 다음 실행 재시도")
                        continue
                    if reason == "split" and any(states.get(dd) == "pending" for dd in dates):   # v46
                        print(f"  ↷ {sym} 분할({','.join(dates)}) 이후 가격 행이 아직 없음 — pending 으로 두고 행이 들어온 뒤 판정")
                    con.execute("DELETE FROM adjust_queue WHERE symbol=?", (sym,))
                    for dd in dates:
                        if reason == "cliff":
                            con.execute("INSERT OR IGNORE INTO cliff_checked VALUES (?,?)", (sym, dd))
                            con.execute("UPDATE cliff_recheck SET checked_utc=? WHERE symbol=? AND date=?", (utc, sym, dd))   # v50
                        else:   # v08: 처리한 split/div 이벤트 — 7일 창에 남아 있어도 재등록 안 함
                            con.execute("INSERT OR IGNORE INTO event_checked VALUES (?,?,?)", (sym, dd, reason))
                    fixed += 1
                else:
                    _queue_fail(con, sym, reason, detail)
            except Exception:
                _queue_fail(con, sym, reason, detail)  # GIVE_UP_ATTEMPTS 회 후 포기(상폐 등)
        con.commit()
        time.sleep(SLEEP_BETWEEN)
    print(f"[재조정] {fixed}심볼 완료 · 잔여 {con.execute('SELECT COUNT(*) FROM adjust_queue').fetchone()[0]}")   # v50: 봉인 · unadjusted 로 큐에서 뺀 것은 잔여가 아니다
    return fixed


def self_test():
    """오프라인 검증 — 네트워크 0. 픽스처로 감지·스캔·저장·큐 수명주기 확인."""
    import pandas as pd
    print("== self-test (오프라인) ==")
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= cond

    idx = pd.to_datetime(["2026-08-10", "2026-08-11"])
    base = dict(Open=[1.0, 1.0], High=[1.0, 1.0], Low=[1.0, 1.0],
                Close=[91.43, 45.53], Volume=[100, 200])
    sub_split = pd.DataFrame({**base, "Adj Close": [91.43, 45.53],
                              "Dividends": [0.0, 0.0], "Stock Splits": [0.0, 2.0]}, index=idx)
    sub_div = pd.DataFrame({**base, "Adj Close": [91.43, 45.53],
                            "Dividends": [0.0, 0.5], "Stock Splits": [0.0, 0.0]}, index=idx)
    sub_none = pd.DataFrame({**base, "Adj Close": [91.43, 45.53]}, index=idx)
    check("detect: split (종류, 이벤트일)", detect_events(sub_split) == ("split", "20260811"))
    check("detect: div", detect_events(sub_div) == ("div", "20260811"))
    check("detect: actions 컬럼 없으면 None(구버전 호환)", detect_events(sub_none) is None)
    # v08 sub_frame: MultiIndex 면 심볼로, 단일이면 그대로 (1심볼 청크 0행 무음 결함)
    mi = pd.concat({"AAA": sub_none, "BBB": sub_none}, axis=1)
    check("sub_frame: MultiIndex → 심볼 프레임", list(sub_frame(mi, "AAA", 2).columns) == list(sub_none.columns))
    check("sub_frame: 단일 컬럼 프레임(1심볼) → 그대로", sub_frame(sub_none, "AAA", 1).shape == sub_none.shape)
    mi1 = pd.concat({"AAA": sub_none}, axis=1)
    check("sub_frame: 1심볼인데 MultiIndex(yfinance 1.x) → 심볼 프레임", sub_frame(mi1, "AAA", 1).shape == sub_none.shape)

    con = sqlite3.connect(":memory:")
    for d in DDL:
        con.execute(d)
    # MNST형 가짜 절벽(2:1) · 정상 -30% 급락 · 사전 검사완료 절벽
    rows = [("MNSX", "20260810", 0,0,0, 91.43, 91.43, 1),
            ("MNSX", "20260811", 0,0,0, 45.53, 45.53, 1),
            ("CRSH", "20260810", 0,0,0, 100.0, 100.0, 1),
            ("CRSH", "20260811", 0,0,0, 70.0, 70.0, 1),
            ("SEEN", "20260810", 0,0,0, 50.0, 50.0, 1),
            ("SEEN", "20260811", 0,0,0, 25.0, 25.0, 1)]
    con.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)", rows)
    con.execute("INSERT INTO cliff_checked VALUES ('SEEN','20260811')")
    cl = scan_cliffs(con)
    check("scan: 2:1 절벽 검출", ("MNSX", "20260811", 0.498) in cl)
    check("scan: 정상 -30%는 미검출", not any(c[0] == "CRSH" for c in cl))
    check("scan: 검사완료 절벽 재등록 안 함", not any(c[0] == "SEEN" for c in cl))
    # v08 cliff_still: 재수집 뒤 절벽 잔존 판정
    check("cliff_still: 2:1 절벽 잔존 → True", cliff_still(con, "MNSX", "20260811") is True)
    check("cliff_still: 정상 -30% → False", cliff_still(con, "CRSH", "20260811") is False)

    # store: IGNORE 는 기존 행 보존, REPLACE 는 덮어씀
    fixed = pd.DataFrame({**base, "Adj Close": [45.715, 45.53]}, index=idx)
    store(con, fixed, "MNSX")                      # IGNORE — 변화 없어야
    v = con.execute("SELECT adj_close FROM daily_ohlcv WHERE symbol='MNSX' AND date='20260810'").fetchone()[0]
    check("store IGNORE: 기존 행 보존(0-diff)", abs(v - 91.43) < 1e-9)
    store(con, fixed, "MNSX", replace=True)        # REPLACE — 소급 덮어쓰기
    v = con.execute("SELECT adj_close FROM daily_ohlcv WHERE symbol='MNSX' AND date='20260810'").fetchone()[0]
    check("store REPLACE: 소급 조정 반영", abs(v - 45.715) < 1e-9)
    n = con.execute("SELECT COUNT(*) FROM daily_ohlcv WHERE symbol='MNSX'").fetchone()[0]
    check("REPLACE 후 행수 불변(중복 없음)", n == 2)

    # store: 0값 행 저장 안 함(v08)
    zero = pd.DataFrame({**base, "Close": [0.0, 45.53], "Adj Close": [0.0, 45.53]}, index=idx)
    check("store: close/adj_close 0 행은 건너뜀", store(con, zero, "ZERO") == 1)
    ohl0 = pd.DataFrame({"Open": [0.0], "High": [0.0], "Low": [float("nan")], "Close": [4.46], "Adj Close": [4.46],
                         "Volume": [0]}, index=pd.to_datetime(["2026-09-23"]))
    store(con, ohl0, "ONEN")
    r0 = con.execute("SELECT open, high, low, close FROM daily_ohlcv WHERE symbol='ONEN'").fetchone()
    check("store: O/H/L 0·NaN 은 NULL, 종가는 보존(v18)", r0 == (None, None, None, 4.46))

    # 큐 등록 idempotent
    for _ in range(2):
        con.execute("INSERT OR IGNORE INTO adjust_queue VALUES ('MNSX','cliff','20260811','t',0)")
    check("queue: 중복 등록 차단", con.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 1)
    # v08 이벤트 등록: 같은 배당 2회 감지 → 1회만, cliff 대기 심볼에 split → 승격, 처리 완료 이벤트는 무시
    check("event: div 첫 등록", register_event(con, "DIVX", "div", "20260811", "t") is True)
    check("event: 같은 div 재감지는 등록 안 함(큐에 이미 있음)", register_event(con, "DIVX", "div", "20260811", "t") is False)
    check("event: cliff 대기 심볼에 split 승격", register_event(con, "MNSX", "split", "20260811", "t") is True
          and con.execute("SELECT reason FROM adjust_queue WHERE symbol='MNSX'").fetchone()[0] == "split")
    check("event: split 대기 심볼에 div 는 강등 안 함", register_event(con, "MNSX", "div", "20260812", "t") is False)
    con.execute("INSERT INTO event_checked VALUES ('DONE','20260811','div')")
    check("event: 처리 완료한 이벤트는 재등록 안 함", register_event(con, "DONE", "div", "20260811", "t") is False)
    order = [r[0] for r in con.execute(
        "SELECT reason FROM adjust_queue ORDER BY CASE reason WHEN 'split' THEN 0 WHEN 'cliff' THEN 1 ELSE 2 END, queued_at")]
    check("queue: 처리 순서 split → cliff → div", order == sorted(order, key=lambda r: REASON_PRI[r]))
    # v15 배당 최소 슬롯: 절벽 250 + 배당 100 → 200 중 배당 50 · 절벽만 있으면 200 전부 절벽 · 배당만 있으면 200 전부 배당
    c2 = sqlite3.connect(":memory:")
    for d in DDL:
        c2.execute(d)
    c2.executemany("INSERT INTO adjust_queue VALUES (?,?,?,?,0)",
                   [(f"C{i}", "cliff", "", "t") for i in range(250)] + [(f"D{i}", "div", "", "t") for i in range(100)])
    sel = select_queue(c2, cap=200, reserve=50)
    check("queue: 절벽 250+배당 100 → 200개 중 배당 50", len(sel) == 200 and sum(r[1] == "div" for r in sel) == 50)
    c2.execute("DELETE FROM adjust_queue WHERE reason='div'")
    sel = select_queue(c2, cap=200, reserve=50)
    check("queue: 배당 없으면 절벽으로 200 채움", len(sel) == 200 and all(r[1] == "cliff" for r in sel))
    c2.execute("DELETE FROM adjust_queue")
    c2.executemany("INSERT INTO adjust_queue VALUES (?,?,?,?,0)", [(f"D{i}", "div", "", "t") for i in range(300)])
    sel = select_queue(c2, cap=200, reserve=50)
    check("queue: 배당만 있으면 200 전부 배당", len(sel) == 200 and all(r[1] == "div" for r in sel))
    # v16: 배당이 예약보다 적을 때(동률 queued_at) 중복 없이 200 · 분할은 예약과 무관하게 전부 먼저
    c2.execute("DELETE FROM adjust_queue")
    c2.executemany("INSERT INTO adjust_queue VALUES (?,?,?,?,0)",
                   [(f"C{i}", "cliff", "", "t") for i in range(250)] + [(f"D{i}", "div", "", "t") for i in range(20)])
    sel = select_queue(c2, cap=200, reserve=50)
    check("queue: 절벽 250+배당 20 → 중복 없는 200(배당 20 전부)",
          len(sel) == 200 and len({r[0] for r in sel}) == 200 and sum(r[1] == "div" for r in sel) == 20)
    c2.execute("DELETE FROM adjust_queue")
    c2.executemany("INSERT INTO adjust_queue VALUES (?,?,?,?,0)",
                   [(f"S{i}", "split", "", "t") for i in range(180)] + [(f"C{i}", "cliff", "", "t") for i in range(100)]
                   + [(f"D{i}", "div", "", "t") for i in range(100)])
    sel = select_queue(c2, cap=200, reserve=50)
    check("queue: 분할 180 은 예약과 무관하게 전부 선택(v08 우선순위 유지)",
          sum(r[1] == "split" for r in sel) == 180 and len(sel) == 200 and sel[0][1] == "split")
    # v17: 오래됐지만 5회 실패한 절벽 150 + 새로 들어온 절벽 100 → 상한 100 이면 새 절벽만
    c2.execute("DELETE FROM adjust_queue")
    c2.executemany("INSERT INTO adjust_queue VALUES (?,?,?,?,5)", [(f"OLD{i}", "cliff", "", "2026-08-24") for i in range(150)])
    c2.executemany("INSERT INTO adjust_queue VALUES (?,?,?,?,0)", [(f"NEW{i}", "cliff", "", "2026-09-27") for i in range(100)])
    sel = select_queue(c2, cap=100, reserve=50)
    check("queue: 시도 적은 새 절벽이 반복 실패한 옛 절벽보다 먼저", len(sel) == 100 and all(r[0].startswith("NEW") for r in sel))
    c2.close()
    # 실패 GIVE_UP_ATTEMPTS 회 → 포기(큐 제거 + checked 표기, 다중 절벽 detail 전부)
    con.execute("UPDATE adjust_queue SET reason='cliff', detail='20260811,20260812' WHERE symbol='MNSX'")
    for _ in range(GIVE_UP_ATTEMPTS):
        _queue_fail(con, "MNSX", "cliff", "20260811,20260812")
    check(f"queue: {GIVE_UP_ATTEMPTS}회 실패 시 포기·큐 제거", con.execute(
        "SELECT COUNT(*) FROM adjust_queue WHERE symbol='MNSX'").fetchone()[0] == 0)
    check("queue: 포기한 절벽 checked 표기(다중 날짜 전부)", con.execute(
        "SELECT COUNT(*) FROM cliff_checked WHERE symbol='MNSX'").fetchone()[0] == 2)
    # ── v39(이슈 #17 · 작업 세트 1): 분할 비율 저장 · 반영 여부 판정 · 미반영이면 완료 처리 안 함 · 주간 재확인 ──
    from unittest import mock
    import contextlib
    import io as _io
    me = sys.modules[__name__]
    check("v39 split_rows: (효력일, 비율) · 열 없으면 빈 목록", split_rows(sub_split) == [("20260811", 2.0)] and split_rows(sub_none) == [] and split_rows(sub_div) == [])

    def px_con(series):
        """series = {종목: [(날짜, adj_close[, 거래량 = 1]), ...]} 로 채운 새 DB."""
        c = sqlite3.connect(":memory:")
        for d in DDL:
            c.execute(d)
        for sym, rows_ in series.items():
            c.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)", [(sym, d8, 0, 0, 0, v, v, *(vol or [1])) for d8, v, *vol in rows_])
        return c

    days = ["20261116", "20261117", "20261118", "20261119"]
    c9 = px_con({"MRG": list(zip(days, [0.123, 0.097, 4.19, 3.80])),     # 1:35 병합 미반영(실측 SPWR 20261118 모양)
                 "FIX": list(zip(days, [4.31, 3.40, 4.19, 3.80])),       # 같은 병합이 반영된 이력(그날 실제 +23%)
                 "TWO": list(zip(days, [100.0, 100.0, 75.0, 76.0])),     # 2:1 분할 반영 + 그날 실제 −25%
                 "EDG": list(zip(days, [100.0, 100.0, 70.0, 71.0])),     # 2:1 분할 반영 + 그날 실제 −30% — 경계(−29.3%)를 넘는다
                 "RAW": list(zip(days, [200.0, 200.0, 100.0, 101.0])),   # 2:1 분할 미반영
                 "BON": list(zip(days, [50.0, 50.0, 47.6, 47.5])),       # 5% 주식배당 — 판정하지 않는다
                 "GAP": [("20261116", 10.0), ("20261117", 10.0)]})       # 분할일부터 행이 없다(v46: 뒤에 행이 있으면 판정한다 — 아래)
    check("v39 판정: 1:35 병합 미반영(43배 단차) → unadjusted", split_state(c9, "MRG", "20261118", 1 / 35) == "unadjusted")
    check("v39 판정: 같은 병합이 반영된 이력(그날 실제 +23%) → adjusted", split_state(c9, "FIX", "20261118", 1 / 35) == "adjusted")
    check("v39 판정: 2:1 분할이 반영됐고 그날 실제 −25% 가 겹침 → adjusted", split_state(c9, "TWO", "20261118", 2.0) == "adjusted")
    check("v39 판정(한계): 2:1 분할일의 실제 등락이 경계 −29.3%(= 1/√2)를 넘으면 미반영으로 읽는다", split_state(c9, "EDG", "20261118", 2.0) == "unadjusted")
    check("v39 판정: 2:1 분할 미반영(절반) → unadjusted", split_state(c9, "RAW", "20261118", 2.0) == "unadjusted")
    check(f"v39 판정: 비율이 {SPLIT_JUDGE_MIN} 미만(5% 주식배당) · 분할일 이후 행 없음 · 비율 모름 → 판정 안 함(None)",
          split_state(c9, "BON", "20261118", 1.05) is None and split_state(c9, "GAP", "20261118", 0.1) is None
          and split_state(c9, "MRG", "20261118", None) is None)
    record_splits(c9, "MRG", [("20261118", 1 / 35)], "t1")
    record_splits(c9, "MRG", [("20261118", 0.5)], "t2")   # 다시 봐도 처음 값 그대로
    check("v39 record_splits: 한 번만 적는다(비율·처음 본 시각 유지)",
          c9.execute("SELECT ratio, detected_utc, status, attempts FROM split_events WHERE symbol='MRG'").fetchall() == [(1 / 35, "t1", "pending", 0)])
    c9.execute("INSERT INTO split_events (symbol, date, status) VALUES ('RAW','20261118','legacy')")
    record_splits(c9, "RAW", [("20261118", 2.0)], "t3")
    check("v39 record_splits: 비율이 비어 있던 legacy 행은 채운다(상태는 그대로)",
          c9.execute("SELECT ratio, detected_utc, status FROM split_events WHERE symbol='RAW'").fetchone() == (2.0, "t3", "legacy"))

    def frame(dates8, px, splits=None, vol=None):
        ix = pd.to_datetime(dates8)
        return pd.DataFrame({"Open": px, "High": px, "Low": px, "Close": px, "Adj Close": px, "Volume": vol or [1] * len(px),
                             "Dividends": [0.0] * len(px), "Stock Splits": [(splits or {}).get(d8, 0.0) for d8 in dates8]}, index=ix)

    def run_queue(c, frames):
        """process_queue 한 번(가짜 응답) → 로그."""
        buf = _io.StringIO()
        with mock.patch.multiple(me, fetch_chunk=lambda syms, **kw: pd.concat({s_: frames[s_] for s_ in syms}, axis=1), SLEEP_BETWEEN=0), \
                mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(buf):
            process_queue(c)
        return buf.getvalue()

    raw = frame(days, [0.123, 0.097, 4.19, 3.80], {"20261118": 1 / 35})    # 야후가 아직 조정 안 한 응답
    adj = frame(days, [4.305, 3.395, 4.19, 3.80], {"20261118": 1 / 35})    # 조정된 응답
    cq = px_con({"MRG": list(zip(days, [0.123, 0.097, 4.19, 3.80]))})
    register_event(cq, "MRG", "split", "20261118", "t")
    log = run_queue(cq, {"MRG": raw})
    check("v39 미반영 응답: event_checked 미기록 · 큐 잔류 · 시도 +1 · 비율 저장(수용 기준 1)",
          cq.execute("SELECT COUNT(*) FROM event_checked").fetchone()[0] == 0
          and cq.execute("SELECT reason, attempts FROM adjust_queue WHERE symbol='MRG'").fetchone() == ("split", 1)
          and cq.execute("SELECT status, attempts FROM split_events WHERE symbol='MRG'").fetchone() == ("unadjusted", 1)
          and abs(cq.execute("SELECT ratio FROM split_events WHERE symbol='MRG'").fetchone()[0] - 1 / 35) < 1e-12 and "완료 처리 안 함" in log)
    log = run_queue(cq, {"MRG": adj})
    check("v39 조정된 응답: 완료(큐 제거 · event_checked 기록) · status=adjusted · 과거 행이 조정값으로",
          cq.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and cq.execute("SELECT * FROM event_checked").fetchall() == [("MRG", "20261118", "split")]
          and cq.execute("SELECT status, attempts FROM split_events WHERE symbol='MRG'").fetchone() == ("adjusted", 1)
          and abs(cq.execute("SELECT adj_close FROM daily_ohlcv WHERE symbol='MRG' AND date='20261117'").fetchone()[0] - 3.395) < 1e-9)
    check("v39 처리 뒤 같은 분할은 다시 등록되지 않는다", register_event(cq, "MRG", "split", "20261118", "t") is False)

    cg = px_con({"MRG": list(zip(days, [0.123, 0.097, 4.19, 3.80]))})
    register_event(cg, "MRG", "split", "20261118", "t")
    logs = [run_queue(cg, {"MRG": raw}) for _ in range(GIVE_UP_ATTEMPTS)]
    check(f"v39 {GIVE_UP_ATTEMPTS}회 뒤에도 미반영: 큐에서 빼고 status=unadjusted · 매일 재등록은 막는다",
          cg.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and cg.execute("SELECT status, attempts FROM split_events WHERE symbol='MRG'").fetchone() == ("unadjusted", GIVE_UP_ATTEMPTS)
          and register_event(cg, "MRG", "split", "20261118", "t") is False and "unadjusted 로 남기고" in logs[-1] and "다음 실행 재시도" in logs[0])
    stamp = cg.execute("SELECT checked_utc FROM split_events WHERE symbol='MRG'").fetchone()[0]
    check("v39 주간 재확인: 마지막 확인이 기준 시각보다 새로우면 넣지 않는다 · 상장 목록에 없으면 넣지 않는다",
          requeue_unadjusted(cg, ["MRG"], "t", "2000-01-01T00:00:00Z") == 0 and requeue_unadjusted(cg, ["ZZZ"], "t", "2999-01-01T00:00:00Z") == 0)
    check("v39 주간 재확인: 오래됐으면 시도 수 한 번 남긴 채 큐에",
          requeue_unadjusted(cg, ["MRG"], "t", "2999-01-01T00:00:00Z") == 1 and stamp is not None
          and cg.execute("SELECT reason, detail, attempts FROM adjust_queue").fetchall() == [("split", "20261118", GIVE_UP_ATTEMPTS - 1)])
    run_queue(cg, {"MRG": raw})
    check("v39 주간 재확인: 아직 미반영이면 한 번 만에 다시 빠진다", cg.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and cg.execute("SELECT status FROM split_events").fetchone()[0] == "unadjusted")
    requeue_unadjusted(cg, ["MRG"], "t", "2999-01-01T00:00:00Z")
    run_queue(cg, {"MRG": adj})
    check("v39 주간 재확인: 나중에 야후가 조정하면 adjusted 로 끝난다", cg.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and cg.execute("SELECT status FROM split_events").fetchone()[0] == "adjusted")

    # v39 이전 분할 옮기기 — 단차 큰 것만 다시 큐에, 기존 표의 행은 그대로
    cm = px_con({"MRG": list(zip(days, [0.123, 0.097, 4.19, 3.80])), "OKS": list(zip(days, [10.0, 10.2, 10.1, 10.3])),
                 "JMP": list(zip(days, [1.0, 1.0, 1.9, 2.0]))})   # JMP: 반영된 병합 + 그날 실제 +90%
    cm.executemany("INSERT INTO event_checked VALUES (?,?,?)", [("MRG", "20261118", "split"), ("OKS", "20261118", "split"),
                                                             ("JMP", "20261118", "split"), ("OKS", "20261117", "div")])
    ev0 = cm.execute("SELECT * FROM event_checked ORDER BY 1,2,3").fetchall()
    check("v39 옮기기: split 3건을 legacy 로 · 단차 큰 2종목만 큐에", migrate_legacy_splits(cm, "t", "u") == (3, 2)
          and [r[0] for r in cm.execute("SELECT symbol FROM adjust_queue ORDER BY 1")] == ["JMP", "MRG"]
          and cm.execute("SELECT COUNT(*) FROM split_events WHERE status='legacy' AND ratio IS NULL").fetchone()[0] == 3)
    check("v39 옮기기: 다시 불러도 같다 · event_checked 행 불변", migrate_legacy_splits(cm, "t", "u") == (0, 0)
          and cm.execute("SELECT * FROM event_checked ORDER BY 1,2,3").fetchall() == ev0)
    log = run_queue(cm, {"MRG": raw, "JMP": frame(days, [1.0, 1.0, 1.9, 2.0], {"20261118": 0.1})})
    check("v39 옮기기 뒤 재수집: 실제 급등(JMP)은 adjusted 로 완료 · 미반영(MRG)은 큐에 남는다",
          cm.execute("SELECT symbol FROM adjust_queue").fetchall() == [("MRG",)]
          and dict(cm.execute("SELECT symbol, status FROM split_events")) == {"JMP": "adjusted", "MRG": "unadjusted", "OKS": "legacy"})
    record_splits(cm, "OKS", [("20261118", 3.0)], "u2")   # 증분 창에서 비율이 뒤늦게 채워진 legacy
    check("v39 judge_idle: 큐에 없는 legacy·pending 을 저장된 가격으로 판정(큐에 있는 종목은 건드리지 않음)",
          judge_idle(cm, "u3") == 1 and dict(cm.execute("SELECT symbol, status FROM split_events"))["OKS"] == "adjusted")

    # ── v42(이슈 #17): 비율 없는 분할 · 두 번 조정된 이력 ──
    cw = px_con({"DBL": list(zip(days, [156.0, 120.0, 3.0, 8.28])),       # 1:40 병합이 두 번 조정됨(실측 MGN 20260908 모양)
                 "FALL": list(zip(days, [10.0, 10.0, 5.16, 4.0])),        # 1:6 병합이 반영됐고 그날 실제 −48%(실측 GCDT 모양)
                 "D21": list(zip(days, [25.0, 25.0, 50.0, 50.5]))})       # 2:1 분할이 두 번 조정됨
    check("v42 판정: 두 번 조정된 이력(1:40 병합일에 1/40 · 2:1 분할일에 2배) → unadjusted",
          split_state(cw, "DBL", "20261118", 1 / 40) == "unadjusted" and split_state(cw, "D21", "20261118", 2.0) == "unadjusted")
    check("v42 판정: 1:6 병합이 반영됐고 그날 실제 −48% → 여전히 adjusted", split_state(cw, "FALL", "20261118", 1 / 6) == "adjusted")
    check("v42 판정(한계): 1:2 병합일의 실제 급락이 −29.3% 를 넘으면 두 번 조정으로 읽는다",
          split_state(px_con({"X": list(zip(days, [10.0, 10.0, 7.0, 7.0]))}), "X", "20261118", 0.5) == "unadjusted")

    noratio = frame(days, [0.097, 0.087, 2.79, 1.77])                     # 비율이 없는 응답(실측 SNTI 20261119 모양)
    cn = px_con({"SNT": list(zip(days, [0.097, 0.087, 2.79, 1.77])), "SML": list(zip(days, [10.0, 10.2, 10.1, 10.3]))})
    cn.executemany("INSERT INTO split_events (symbol, date, status) VALUES (?,'20261118','legacy')", [("SNT",), ("SML",)])
    for s_ in ("SNT", "SML"):
        _enqueue_split(cn, s_, ["20261118"], "t", 0)
    log = run_queue(cn, {"SNT": noratio, "SML": frame(days, [10.0, 10.2, 10.1, 10.3])})
    check("v42 비율 없는 응답: 단차가 남으면 큐 잔류 · 시도 +1 · event_checked 미기록 / 단차가 없으면 종전처럼 완료",
          cn.execute("SELECT symbol, attempts FROM adjust_queue").fetchall() == [("SNT", 1)]
          and cn.execute("SELECT * FROM event_checked").fetchall() == [("SML", "20261118", "split")]
          and cn.execute("SELECT status, ratio, attempts FROM split_events WHERE symbol='SNT'").fetchone() == ("unadjusted", None, 1)
          and cn.execute("SELECT status FROM split_events WHERE symbol='SML'").fetchone() == ("legacy",) and "완료 처리 안 함" in log)
    for _ in range(GIVE_UP_ATTEMPTS - 1):
        run_queue(cn, {"SNT": noratio})
    check("v42 비율 없는 분할도 6회 뒤 큐에서 빠지고 주간 재확인에 걸린다",
          cn.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and requeue_unadjusted(cn, ["SNT", "SML"], "t", "2000-01-01T00:00:00Z") == 0
          and requeue_unadjusted(cn, ["SNT", "SML"], "t", "2999-01-01T00:00:00Z") == 1)
    run_queue(cn, {"SNT": frame(days, [2.9, 2.6, 2.79, 1.77])})
    check("v42 비율은 여전히 없어도 단차가 사라진 응답이면 완료(adjusted)",
          cn.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and cn.execute("SELECT status, ratio FROM split_events WHERE symbol='SNT'").fetchone() == ("adjusted", None))

    ci = px_con({"SNT": list(zip(days, [0.097, 0.087, 2.79, 1.77])), "SML": list(zip(days, [10.0, 10.2, 10.1, 10.3])),
                 "DBL": list(zip(days, [156.0, 120.0, 3.0, 8.28])), "OKA": list(zip(days, [4.31, 3.40, 4.19, 3.80]))})
    ci.executemany("INSERT INTO split_events (symbol, date, ratio, status, checked_utc) VALUES (?,'20261118',?,?,'u')",
                   [("SNT", None, "legacy"), ("SML", None, "legacy"), ("DBL", 1 / 40, "adjusted"), ("OKA", 1 / 35, "adjusted")])
    n_i = judge_idle(ci, "u2")
    check("v42 judge_idle: 이미 완료로 남은 두 모양만 재확인 대상으로 되돌린다(정상 행은 상태·시각 그대로)",
          n_i == 2 and ci.execute("SELECT symbol, status, checked_utc FROM split_events ORDER BY 1").fetchall()
          == [("DBL", "unadjusted", None), ("OKA", "adjusted", "u"), ("SML", "legacy", "u"), ("SNT", "unadjusted", None)])
    check("v42 되돌린 종목은 한 번 다시 받고, 여전히 틀어져 있으면 매일이 아니라 주 1회만",
          requeue_unadjusted(ci, ["SNT", "SML", "DBL", "OKA"], "t", "2026-01-01T00:00:00Z") == 2
          and run_queue(ci, {"SNT": noratio, "DBL": frame(days, [156.0, 120.0, 3.0, 8.28], {"20261118": 1 / 40})}) != ""
          and ci.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0 and judge_idle(ci, "u3") == 0
          and requeue_unadjusted(ci, ["SNT", "DBL"], "t", "2026-01-01T00:00:00Z") == 0)

    # ── v46(이슈 #24 A): 분할일에 가격 행이 없는 분할 ──
    def nan_frame(px, ratio):
        """분할일(20261118) 종가가 NaN 인 응답 — store 가 그 행을 저장하지 않는다(실측 EMBJ 20261116 모양)."""
        return frame(days, [px[0], px[1], float("nan"), px[2]], {"20261118": ratio})

    d3 = ["20261116", "20261117", "20261119"]
    ch = px_con({"EMB": list(zip(d3, [79.48, 78.73, 18.90])), "EMA": list(zip(d3, [19.87, 19.68, 18.90])),
                 "NEW": [("20261119", 5.0)], "HLT": [("20261116", 10.0), ("20261117", 10.0)]})
    check("v46 판정: 분할일 행이 없으면 앞뒤 가장 가까운 두 행으로(4:1 미반영 → unadjusted · 반영 → adjusted)",
          split_status(ch, "EMB", "20261118", 4.0) == "unadjusted" and split_status(ch, "EMA", "20261118", 4.0) == "adjusted")
    check("v46 판정: 분할일 이후 행이 없으면 pending · 앞에 행이 없거나 비율이 작으면 종전처럼 unverified",
          split_status(ch, "HLT", "20261118", 4.0) == "pending" and split_status(ch, "NEW", "20261118", 4.0) == "unverified"
          and split_status(ch, "HLT", "20261118", 1.05) == "unverified")
    ce = px_con({"EMB": list(zip(d3, [79.48, 78.73, 18.90]))})
    register_event(ce, "EMB", "split", "20261118", "t")
    log = run_queue(ce, {"EMB": nan_frame([79.48, 78.73, 18.90], 4.0)})
    check("v46 분할일 종가 NaN + 미반영 응답: 완료 처리하지 않는다(큐 잔류 · 시도 +1 · event_checked 미기록)",
          ce.execute("SELECT COUNT(*) FROM daily_ohlcv WHERE date='20261118'").fetchone()[0] == 0
          and ce.execute("SELECT reason, attempts FROM adjust_queue").fetchall() == [("split", 1)]
          and ce.execute("SELECT status, ratio FROM split_events").fetchall() == [("unadjusted", 4.0)]
          and ce.execute("SELECT COUNT(*) FROM event_checked").fetchone()[0] == 0 and "완료 처리 안 함" in log)
    run_queue(ce, {"EMB": nan_frame([19.87, 19.68, 18.90], 4.0)})
    check("v46 분할일 종가 NaN + 조정된 응답: 완료(adjusted)",
          ce.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0 and ce.execute("SELECT status FROM split_events").fetchall() == [("adjusted",)])

    cpn = px_con({"HLT": [("20261116", 80.0), ("20261117", 80.0)]})   # 분할일 당일 실행: 그날 행이 안 왔다
    register_event(cpn, "HLT", "split", "20261118", "t")
    log = run_queue(cpn, {"HLT": frame(days[:3], [80.0, 80.0, float("nan")], {"20261118": 4.0})})
    check("v46 분할일 이후 행이 아직 없으면 pending 으로 남는다(판정 없이 끝내지 않는다)",
          cpn.execute("SELECT status FROM split_events").fetchall() == [("pending",)] and "pending 으로 두고" in log
          and judge_idle(cpn, "u1") == 0 and cpn.execute("SELECT status FROM split_events").fetchall() == [("pending",)])
    cpn.execute("INSERT INTO daily_ohlcv VALUES ('HLT','20261119',0,0,0,20.0,20.0,1)")   # 다음 날 행이 들어옴 — 앞 이력은 미반영
    check("v46 judge_idle: 행이 들어온 뒤 미반영이면 새 분할과 같이 시도 0회부터 큐에(주 1회 재확인으로 미루지 않는다)",
          judge_idle(cpn, "2026-11-20T08:20:00Z") == 1 and cpn.execute("SELECT * FROM adjust_queue").fetchall() == [("HLT", "split", "20261118", "2026-11-20T08:20:00", 0)]
          and requeue_unadjusted(cpn, ["HLT"], "t", "2999-01-01T00:00:00Z") == 0)

    clt = px_con({"HLT": [("20261116", 0.2)]})   # 분할일 실행: 전날(17일)과 분할일 행이 둘 다 안 왔고 이력은 조정 전(1:30 병합 — 절벽 스캔 표 밖)
    register_event(clt, "HLT", "split", "20261118", "t")
    run_queue(clt, {"HLT": frame(days[:3], [0.2, float("nan"), float("nan")], {"20261118": 1 / 30})})
    st1 = clt.execute("SELECT status FROM split_events").fetchall()
    clt.executemany("INSERT INTO daily_ohlcv VALUES ('HLT',?,0,0,0,?,?,1)", [("20261117", 6.1, 6.1), ("20261118", 6.0, 6.0)])   # 다음 날 둘 다 조정된 값으로
    n1 = judge_idle(clt, "2026-11-20T08:20:00Z")
    run_queue(clt, {"HLT": frame(days[:3], [6.0, 6.1, 6.0], {"20261118": 1 / 30})})
    check("v46 분할일과 전날 행이 둘 다 늦게 온 분할: 반영됨으로 보여도 한 번 다시 받아 앞 이력까지 고치고, 그 뒤로는 받지 않는다",
          st1 == [("pending",)] and n1 == 1 and clt.execute("SELECT status FROM split_events").fetchall() == [("adjusted",)]
          and clt.execute("SELECT adj_close FROM daily_ohlcv ORDER BY date").fetchall() == [(6.0,), (6.1,), (6.0,)]
          and judge_idle(clt, "u2") == 0 and clt.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0)

    cu = px_con({"EMB": list(zip(d3, [79.48, 78.73, 18.90])), "KAL": list(zip(d3, [0.16, 0.139, 3.43])), "BON": list(zip(days, [50.0, 50.0, 47.6, 47.5])),
                 "OKL": list(zip(d3, [2.76, 2.746, 3.15]))})
    cu.executemany("INSERT INTO split_events (symbol, date, ratio, status, checked_utc) VALUES (?,'20261118',?,?,'u')",
                   [("EMB", 4.0, "unverified"), ("KAL", None, "legacy"), ("BON", 1.05, "unverified"), ("OKL", None, "legacy")])
    check("v46 judge_idle: 완료로 끝난 unverified · legacy 중 단차가 남은 것만 되돌린다(작은 비율 · 단차 없는 행은 상태·시각 그대로)",
          judge_idle(cu, "u2") == 2 and cu.execute("SELECT symbol, status, checked_utc FROM split_events ORDER BY 1").fetchall()
          == [("BON", "unverified", "u"), ("EMB", "unadjusted", None), ("KAL", "unadjusted", None), ("OKL", "legacy", "u")]
          and cu.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0 and judge_idle(cu, "u3") == 0)

    # 절벽·배당 사유는 종전대로 — 포기한 실행의 문구만 실제 처리대로
    cc = px_con({"CLF": list(zip(days, [10.0, 10.0, 5.0, 5.0])), "DIV": list(zip(days, [10.0, 10.0, 10.0, 10.0]))})
    cc.execute("INSERT INTO adjust_queue VALUES ('CLF','cliff','20261118','t',?)", (GIVE_UP_ATTEMPTS - 2,))
    cc.execute("INSERT INTO adjust_queue VALUES ('DIV','div','20261118','t',0)")
    fr = {"CLF": frame(days, [10.0, 10.0, 5.0, 5.0]), "DIV": frame(days, [9.9, 9.9, 10.0, 10.0])}
    log1 = run_queue(cc, fr)
    check("v39 배당 사유: 종전처럼 한 번에 완료 · 절벽 잔존(포기 전)은 종전 문구",
          cc.execute("SELECT * FROM event_checked").fetchall() == [("DIV", "20261118", "div")] and "봉인 안 함, 다음 실행 재시도" in log1
          and cc.execute("SELECT COUNT(*) FROM split_events").fetchone()[0] == 0)
    log2 = run_queue(cc, fr)
    check("v39 절벽 잔존으로 포기한 실행: '봉인 안 함'이 아니라 봉인으로 적는다 · cliff_checked 기록(종전 동작)",
          f"봉인({SEAL_RECHECK_DAYS}일 뒤 한 번 재확인)" in log2 and "봉인 안 함" not in log2   # v50: 봉인 뒤 한 번 더 받아 본다
          and cc.execute("SELECT * FROM cliff_checked").fetchall() == [("CLF", "20261118")] and cc.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0)

    # ── v50(이슈 #17): 옮겨 간 분할 단차 · 비표준 단차 · 봉인 재확인 · legacy 비율 채우기 ──
    d5 = ["20251230", "20251231", "20260102", "20260105", "20260911", "20260914", "20260915"]
    nfe = ([1.10, 1.14, 55.5, 54.5, 9.0, 8.8, 8.7], [9091300, 6037200, 100018, 198240, 150000, 160000, 140000])   # 실측 NFE: 1:50 병합이 2026-01-02 이후 행에만 반영됨
    fix = ([55.0, 57.0, 55.5, 54.5, 9.0, 8.8, 8.7], [181826, 120744, 100018, 198240, 150000, 160000, 140000])   # 같은 병합이 전부 반영된 이력
    pop = ([1.10, 1.14, 55.5, 54.5, 9.0, 8.8, 8.7], [91300, 37200, 9100018, 5198240, 150000, 160000, 140000])   # 같은 크기의 실제 급등(거래량이 는다)
    def full(c_):
        return list(zip(d5, *c_))
    cv = px_con({"NFE": full(nfe), "FIX": full(fix), "POP": full(pop)})
    check("v50 판정: 1:50 병합이 앞 이력 일부에만 반영됨(분할일은 매끈, 단차가 20260102 로 옮겨 감) → unadjusted",
          moved_step(cv, "NFE", "20260914", 0.02) == "20260102" and split_state(cv, "NFE", "20260914", 0.02) == "unadjusted")
    check("v50 판정: 전부 반영된 이력 · 거래량이 함께 는 실제 급등 → adjusted",
          split_state(cv, "FIX", "20260914", 0.02) == "adjusted" and split_state(cv, "POP", "20260914", 0.02) == "adjusted")
    check("v50 판정: 크기가 다른 비율 · 3배 미만 병합 · 정방향 분할에는 옮겨 간 단차를 붙이지 않는다",
          moved_step(cv, "NFE", "20260914", 1 / 5) is None and moved_step(cv, "NFE", "20260914", 0.5) is None
          and moved_step(cv, "NFE", "20260914", 50.0) is None and moved_step(cv, "NFE", "20260914", None) is None)
    record_splits(cv, "NFE", [("20260914", 0.02), ("20260911", 1 / 30)], "t")
    check("v50 판정: 단차 하나는 크기가 가장 가까운 분할에만 붙는다",
          moved_step(cv, "NFE", "20260914", 0.02) == "20260102" and moved_step(cv, "NFE", "20260911", 1 / 30) is None)

    ppcb = [("20250411", 0.028, 10), ("20250414", 0.11, 4), ("20261023", 0.5, 900), ("20261026", 0.41, 900)]   # 실측 PPCB: 몇 주짜리 거래의 3.9배 단차 — 1:10 병합(이미 반영됨)의 것이 아니다
    two = [("20251231", 0.05, 2000000), ("20260102", 10.0, 10000), ("20260602", 10.0, 10000), ("20260902", 10.0, 10000)]
    ct = px_con({"PPCB": ppcb, "TWO": two})
    ct.executemany("INSERT INTO split_events (symbol, date, ratio) VALUES (?,?,?)", [("TWO", "20260602", 0.05), ("TWO", "20260902", 0.1)])
    check("v50 판정: 크기가 비율과 1.5배 넘게 다른 단차는 붙이지 않는다 · 병합 둘이 함께 빠진 200배 단차는 둘 다 미반영",
          split_state(ct, "PPCB", "20261026", 0.1) == "adjusted" and split_state(ct, "TWO", "20260602", 0.05) == split_state(ct, "TWO", "20260902", 0.1) == "unadjusted")

    cp = px_con({"NFE": full(nfe)})
    register_event(cp, "NFE", "split", "20260914", "t")
    log = run_queue(cp, {"NFE": frame(d5, nfe[0], {"20260914": 0.02}, nfe[1])})
    check("v50 일부만 조정된 응답: event_checked 미기록 · 큐 잔류 · 시도 +1 · 로그에 단차 날짜",
          cp.execute("SELECT COUNT(*) FROM event_checked").fetchone()[0] == 0 and cp.execute("SELECT reason, attempts FROM adjust_queue").fetchall() == [("split", 1)]
          and cp.execute("SELECT status, attempts FROM split_events").fetchall() == [("unadjusted", 1)] and "20260102 앞 이력이 옛 기준" in log)
    logs = [run_queue(cp, {"NFE": frame(d5, nfe[0], {"20260914": 0.02}, nfe[1])}) for _ in range(GIVE_UP_ATTEMPTS - 1)]
    check("v50 응답이 왔는데 단차가 남아 끝난 실행: '상폐 추정 · 원본 유지'를 찍지 않는다 · 누적 횟수와 잔여 0",
          "[포기]" not in logs[-1] and f"누적 {GIVE_UP_ATTEMPTS}회" in logs[-1] and "잔여 0" in logs[-1])
    requeue_unadjusted(cp, ["NFE"], "t", "2999-01-01T00:00:00Z")
    run_queue(cp, {"NFE": frame(d5, fix[0], {"20260914": 0.02}, fix[1])})
    check("v50 나중에 전부 조정된 응답이 오면 adjusted 로 끝난다", cp.execute("SELECT status FROM split_events").fetchall() == [("adjusted",)]
          and cp.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0)
    ca = px_con({"NFE": full(nfe), "FIX": full(fix)})
    ca.executemany("INSERT INTO split_events (symbol, date, ratio, status, checked_utc) VALUES (?,'20260914',0.02,'adjusted','u')", [("NFE",), ("FIX",)])
    check("v50 judge_idle: 이미 adjusted 로 끝난 것 중 단차가 옮겨 간 것만 되돌린다", judge_idle(ca, "u2") == 1
          and ca.execute("SELECT symbol, status, checked_utc FROM split_events ORDER BY 1").fetchall() == [("FIX", "adjusted", "u"), ("NFE", "unadjusted", None)])

    # 비표준 배수(7·12·21·30·43·57·97): 분할 기록이 없어도 거래량이 반대로 줄었으면 절벽으로 잡는다
    odd = [7, 12, 21, 30, 43, 57, 97]
    co = px_con({**{f"R{k}": [("20261117", 0.1, 100000 * k), ("20261118", 0.1 * k, 100000)] for k in odd},
                 **{f"P{k}": [("20261117", 0.1, 100000), ("20261118", 0.1 * k, 9000000)] for k in odd if k != 21},   # 21배는 20배 ±6% 안이라 종전 표로도 잡힌다
                 "ZERO": [("20261117", 0.1, 0), ("20261118", 5.7, 1000)], "NULLV": [("20261117", 0.1, None), ("20261118", 5.7, 1000)],
                 "FWD": [("20261117", 57.0, 1000), ("20261118", 1.0, 57000)],
                 "SMXT": [("20261117", 0.3726, 80737), ("20261118", 4.21, 59199)], "UP4": [("20261117", 1.0, 80737), ("20261118", 4.6, 59199)]})   # SMXT: 실측 11.3배 · 거래량 0.73배
    hit = {s_ for s_, _, _ in scan_cliffs(co)}
    check("v50 절벽 스캔: 비표준 7개 배수를 전부 잡고, 거래량이 는 실제 급등 · 거래량을 모르는 행 · 하락 단차(한계)는 잡지 않는다",
          hit == {f"R{k}" for k in odd} | {"SMXT"} and all(cliff_still(co, s_, "20261118") == (s_ in hit) for (s_,) in co.execute("SELECT DISTINCT symbol FROM daily_ohlcv")))

    # 봉인 재확인: 6회 봉인 → 기간 안에는 안 넣음 → 지나면 한 번 → 그대로면 끝 / 풀리면 정상 완료
    pair = ["20261117", "20261118"]
    coot = frame(pair, [0.02, 1.14], vol=[107911600, 805900])
    cs1 = px_con({"COOT": [("20261117", 0.02, 107911600), ("20261118", 1.14, 805900)]})
    cs1.execute("INSERT INTO adjust_queue VALUES ('COOT','cliff','20261118','t',0)")
    logs = [run_queue(cs1, {"COOT": coot}) for _ in range(GIVE_UP_ATTEMPTS)]
    s1 = cs1.execute("SELECT sealed_utc IS NOT NULL, checked_utc FROM cliff_recheck").fetchall()
    check("v50 봉인: 시각을 남기고 기간 안에는 다시 넣지 않는다 · 상장 목록에 없으면 넣지 않는다",
          s1 == [(1, None)] and "뒤 한 번 재확인" in logs[-1] and requeue_sealed(cs1, ["COOT"], "t", "u", "2000-01-01T00:00:00Z") == 0
          and requeue_sealed(cs1, ["ZZZ"], "t", "u", "2999-01-01T00:00:00Z") == 0 and scan_cliffs(cs1) == [])
    n1 = requeue_sealed(cs1, ["COOT"], "t", "u", "2999-01-01T00:00:00Z")
    q1 = cs1.execute("SELECT reason, detail, attempts FROM adjust_queue").fetchall()
    log = run_queue(cs1, {"COOT": coot})
    check("v50 봉인 재확인: 기간이 지나면 한 번만 다시 받고, 그대로면 끝낸다",
          n1 == 1 and q1 == [("cliff", "20261118", GIVE_UP_ATTEMPTS - 1)] and "재확인에서도 그대로" in log and cs1.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and requeue_sealed(cs1, ["COOT"], "t", "u", "2999-01-01T00:00:00Z") == 0)
    cs2 = px_con({"COOT": [("20261117", 0.02, 107911600), ("20261118", 1.14, 805900)], "REAL": [("20261117", 1.0, 100), ("20261118", 2.0, 900)],
                  "DONE": [("20261117", 1.0, 100), ("20261118", 1.1, 100)]})
    cs2.executemany("INSERT INTO cliff_checked VALUES (?,'20261118')", [("COOT",), ("REAL",), ("DONE",)])
    check("v50 이전에 봉인된 절벽: 단차 날짜부터 기간을 채우기 전에는 넣지 않는다", requeue_sealed(cs2, ["COOT", "REAL", "DONE"], "t", "u", "2026-11-18T00:00:00Z") == 0)
    n2 = requeue_sealed(cs2, ["COOT", "REAL", "DONE"], "t", "u", "2026-12-18T00:00:00Z", cap=1)
    q2 = cs2.execute("SELECT symbol FROM adjust_queue").fetchall()
    run_queue(cs2, {"COOT": frame(pair, [1.14, 1.14], vol=[1893189, 805900])})
    check("v50 이전에 봉인된 절벽: 단차가 남은 것만 대상 · 상한 안에서 가격 기준이 바뀐 모양부터 · 풀리면 완료",
          n2 == 1 and q2 == [("COOT",)] and dict(cs2.execute("SELECT symbol, checked_utc IS NOT NULL FROM cliff_recheck")) == {"COOT": 1, "REAL": 0}
          and requeue_sealed(cs2, ["COOT", "REAL", "DONE"], "t", "u", "2026-12-18T00:00:00Z") == 1
          and cs2.execute("SELECT COUNT(*) FROM cliff_checked").fetchone()[0] == 3)
    log = run_queue(cs2, {"REAL": frame([], [])})
    check("v50 재확인에 응답이 없으면 끝내지 않고 봉인 시각만 미룬다(다음 주기에 다시)", "응답 없음" in log and "상폐" not in log and "회 실패" not in log
          and cs2.execute("SELECT sealed_utc > '2026-11-19', checked_utc FROM cliff_recheck WHERE symbol='REAL'").fetchall() == [(1, None)])

    # legacy 비율 채우기
    cl5 = px_con({"NFE": full(nfe), "NOR": full(fix), "OUT": full(fix), "EMP": full(fix)})
    cl5.executemany("INSERT INTO split_events (symbol, date, status) VALUES (?,'20260914','legacy')", [("NFE",), ("NOR",), ("OUT",), ("EMP",)])
    n_l = requeue_legacy(cl5, ["NFE", "NOR"], "t")
    run_queue(cl5, {"NFE": frame(d5, nfe[0], {"20260914": 0.02}, nfe[1]), "NOR": frame(d5, fix[0], vol=fix[1])})
    check("v50 legacy: 상장 종목만 다시 받아 비율을 채우고 옮겨 간 단차를 찾는다 · 비율이 안 와도 한 번으로 끝",
          n_l == 2 and dict((r[0], r[1:]) for r in cl5.execute("SELECT symbol, ratio, status, checked_utc IS NOT NULL FROM split_events"))
          == {"NFE": (0.02, "unadjusted", 1), "NOR": (None, "legacy", 1), "OUT": (None, "legacy", 0), "EMP": (None, "legacy", 0)}
          and requeue_legacy(cl5, ["NFE", "NOR"], "t") == 0 and requeue_legacy(cl5, ["OUT", "EMP"], "t", cap=1) == 1)
    cl6 = px_con({"EMP": full(fix)})
    cl6.execute("INSERT INTO split_events (symbol, date, status) VALUES ('EMP','20260914','legacy')")
    requeue_legacy(cl6, ["EMP"], "t")
    for _ in range(GIVE_UP_ATTEMPTS):
        run_queue(cl6, {"EMP": frame([], [])})
    check("v50 legacy: 응답이 6회 없으면 그만둔다(매 실행 다시 등록되지 않는다)", cl6.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and requeue_legacy(cl6, ["EMP"], "t") == 0)

    # ── v40(이슈 #16 A): 이름 필터를 단어 단위로 · 시세 구멍 재수집 등록 ──
    keep = ["Energy Transfer LP Common Units", "MPLX LP Common Units Representing Limited Partner Interests",
            "Icahn Enterprises L.P. - Depositary Units", "AllianceBernstein Holding L.P.  Units",
            "America Movil, S.A.B. de C.V. American Depositary Shares (each representing the right to receive twenty Series B Shares)",
            "Coca Cola Femsa S.A.B. de C.V.  American Depositary Shares, each representing 10 Units",
            "Acme United Corporation. Common Stock", "BrightSpring Health Services, Inc. - Common Stock", "BrightSpire Capital, Inc. Class A Common Stock",
            "BSR Real Estate Investment Trust Units", "Greystone Housing Impact Investors LP Beneficial Unit Certificates",
            "Berkshire Hathaway Inc. Class B Common Stock", None]
    drop = ["Irenic Acquisition Corp. - Unit", "Wilco 63 Corporation - Units", "Twelve Seas Investment Company III - Rights",
            "XBP Global Holdings, Inc. - Warrant", "Spring Valley Acquisition Corp. IV - Warrants",
            "AI Infrastructure Acquisition Corp. Units, each consisting of one Class A Ordinary Share and one Right",
            "Pyrophyte Acquisition Corp. II Units, each consisting of one Class A ordinary share and one-half of one redeemable warrant",
            "NextEra Energy, Inc. 7.299% Corporate Units", "BrightSpring Health Services, Inc. - Tangible Equity Unit",
            "Energy Transfer L.P. Series I Fixed Rate Perpetual Preferred Units",
            "Brookfield Renewable Partners L.P. 5.25% Class A Preferred Limited Partnership Units, Series 17",
            "GasLog Partners LP 8.625% Series A Cumulative Redeemable Perpetual Fixed to Floating Rate Preference Units",
            "Some Company Contingent Value Right"]
    check(f"v40 이름 필터: 통과 {len(keep)}꼴(MLP · ADR 설명문 · United · Bright… · 신탁 지분)", not any(name_excluded(x) for x in keep))
    check(f"v40 이름 필터: 제외 {len(drop)}꼴(워런트 · SPAC 유닛 · 라이츠 · 코퍼레이트 유닛 · 우선 지분)", all(name_excluded(x) for x in drop))
    cgp = px_con({"OLD": [("20260709", 10.0), ("20260710", 10.0)], "NOW": [("20261218", 5.0), ("20261221", 5.0)],
                  "WEEK": [("20261214", 5.0)], "OUT": [("20260710", 1.0)]})
    check("v40 시세 구멍: 마지막 저장일이 창보다 오래된 유니버스 종목만 등록(경계 7일은 등록 안 함 · 유니버스 밖 제외 · 시세 없는 종목 제외)",
          register_gaps(cgp, ["OLD", "NOW", "WEEK", "NEW"], "t") == ["OLD"]
          and cgp.execute("SELECT symbol, reason, detail FROM adjust_queue").fetchall() == [("OLD", "gap", "20260710")])
    full = frame(["20260709", "20260710", "20261218", "20261221"], [9.5, 9.6, 9.9, 10.0])
    run_queue(cgp, {"OLD": full})
    check("v40 시세 구멍: 전체 재수집으로 메우고(REPLACE) 완료 — 큐 제거 · event_checked 기록",
          cgp.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0] == 0
          and cgp.execute("SELECT COUNT(*), MIN(adj_close) FROM daily_ohlcv WHERE symbol='OLD'").fetchone() == (4, 9.5)
          and cgp.execute("SELECT * FROM event_checked").fetchall() == [("OLD", "20260710", "gap")])
    cgp.execute("DELETE FROM daily_ohlcv WHERE symbol='OLD' AND date>'20260710'")   # 거래가 멈춰 다시 받아도 그대로인 종목
    check("v40 시세 구멍: 같은 마지막 저장일로는 다시 등록하지 않는다", register_gaps(cgp, ["OLD", "NOW"], "t") == [])
    check("v40 큐 순서: gap 은 배당과 같은 묶음(분할 · 절벽 뒤)", REASON_PRI["gap"] == REASON_PRI["div"] > REASON_PRI["cliff"])

    # ── v49(이슈 #21 · #20): 사라진 종목의 마지막 봉 · 새 종목의 전체 이력 ──
    import tempfile
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp49:
        seed49 = Path(tmp49) / "us_seed.db"
        cs = sqlite3.connect(seed49)
        cs.execute("CREATE TABLE listing_daily (date TEXT, symbol TEXT, name TEXT, exchange TEXT, etf TEXT, financial_status TEXT)")
        cs.execute("CREATE TABLE listing_events (date TEXT, symbol TEXT, event TEXT, exchange TEXT)")
        old49 = [("GONE", "Gone Inc. Common Stock", "N"), ("BRK.X", "Brk Class X Common Stock", "N"), ("GETF", "Some ETF", "Y"), ("GWAR", "Gone Inc. - Warrant", "N"),
                 ("PAST", "Past Inc. Common Stock", "N"), ("BACK", "Back Inc. Common Stock", "N"), ("STAY", "Stay Inc. Common Stock", "N")]
        cs.executemany("INSERT INTO listing_daily VALUES ('20261117',?,?,'NYSE',?,'')", old49)
        cs.executemany("INSERT INTO listing_daily VALUES ('20261118',?,?,'NYSE',?,'')", [("STAY", "Stay Inc. Common Stock", "N"), ("BACK", "Back Inc. Common Stock", "N"),
                                                                                        ("FRSH", "Fresh Inc. Common Stock", "N"), ("NEWE", "New ETF", "Y")])
        cs.executemany("INSERT INTO listing_events VALUES (?,?,?,'NYSE')", [(d, s, "DISAPPEARED") for d, s in (("20261118", "GONE"), ("20261118", "BRK.X"), ("20261118", "GETF"),
                       ("20261118", "GWAR"), ("20261110", "PAST"), ("20261117", "BACK"))] + [("20261118", "BACK", "NEW"), ("20261118", "FRSH", "NEW"), ("20261118", "NEWE", "NEW")])
        cs.commit()
        cs.close()
        with mock.patch.object(me, "SEED_DB", seed49):
            u49 = load_symbols()
            e49, g49, n49 = listing_changes(u49)
    check("v49 목록 변경: 사라진 쪽은 수집 대상이던 것만(ETF · 워런트 · 7일 지난 것 · 다시 나타난 것 제외) · 야후 표기", g49 == {"GONE": "20261118", "BRK-X": "20261118"}
          and e49 == {"GONE": "20261118", "BRK-X": "20261118", "GETF": "20261118", "GWAR": "20261118", "PAST": "20261110"})
    check("v49 목록 변경: 새 쪽은 지금 수집 대상만", u49 == ["BACK", "FRSH", "STAY"] and n49 == {"BACK": "20261118", "FRSH": "20261118"})

    cg9 = px_con({"GONE": [("20261116", 10.0)], "BRK-X": [("20261116", 5.0), ("20261117", 5.0)]})
    cg9.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT)")
    cg9.executemany("INSERT INTO score_daily VALUES (?,?,'STAY')", [(SCORE_MODEL, "20261116"), (SCORE_MODEL, "20261117"), ("us_other", "20261118")])
    fr49 = {"GONE": frame(days, [10.0, 11.0, 12.0, 13.0]), "BRK-X": frame(days[:3], [5.0, 5.0, 6.0])}
    asked49 = []

    def grace(frames, kw={"period": "7d"}, **more):
        def fake(syms, **k):
            asked49.append((list(syms), k))
            return pd.concat({s_: frames[s_] for s_ in syms if s_ in frames}, axis=1)
        with mock.patch.multiple(me, fetch_chunk=fake, SLEEP_BETWEEN=0), mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(_io.StringIO()):
            return collect_grace(cg9, g49, kw, "2026-11-20T08:00:00", **more)
    r1 = grace(fr49)
    check("v49 유예 1일째: 직전 거래일 봉은 채우고, 점수가 아직 없는 사라진 날(18일) 봉은 저장하지 않는다 · 있던 행은 그대로",
          r1 == (2, 1, 0) and cg9.execute("SELECT symbol, date, close FROM daily_ohlcv ORDER BY 1,2").fetchall()
          == [("BRK-X", "20261116", 5.0), ("BRK-X", "20261117", 5.0), ("GONE", "20261116", 10.0), ("GONE", "20261117", 11.0)])
    check("v49 유예: 증분과 같은 창으로 한 묶음 요청", asked49 == [(["BRK-X", "GONE"], {"actions": True, "period": "7d"})])
    cg9.execute("INSERT INTO score_daily VALUES (?,'20261118','STAY')", (SCORE_MODEL,))
    cg9.execute("INSERT INTO score_daily VALUES (?,'20261119','STAY')", (SCORE_MODEL,))
    r2 = grace(fr49)
    check("v49 유예 2일째: 점수가 적재된 뒤 사라진 날 봉을 저장 · 그 뒤 날짜(19일)의 봉은 버린다",
          r2 == (2, 2, 2) and cg9.execute("SELECT MAX(date) FROM daily_ohlcv").fetchone()[0] == "20261118")
    asked49.clear()
    check("v49 유예: 사라진 날 봉이 있으면 더 요청하지 않는다", grace(fr49) == (0, 0, 2) and asked49 == [])
    cg9.execute("DELETE FROM daily_ohlcv WHERE date='20261118'")
    check("v49 유예: 야후가 지운 종목 · 응답 실패는 건너뛴다(나머지는 저장)", grace({"GONE": fr49["GONE"]}) == (2, 1, 1))
    cg9.execute("DELETE FROM daily_ohlcv WHERE date='20261118'")
    check("v49 유예: 회당 상한", grace(fr49, cap=1)[0] == 1)
    cg9.execute("DROP TABLE score_daily")
    check("v49 유예: 점수 표가 없으면 아무것도 저장하지 않는다", grace(fr49)[1] == 0)

    # 코드 변경·폐지가 병합과 겹침(실측 PBK: 저장 0.096 → 새 기준 1.70 = 17.7배라 정수비 절벽 스캔도 못 잡는다)
    def pbk(new_px, splits=None, first=0, checked=()):
        """저장 이력은 옛 기준, 응답은 new_px. → (저장된 봉, 큐, split_events) — 유예 뒤 큐까지 처리."""
        c = px_con({"PBK": [("20250102", 0.2), ("20261116", 0.1), ("20261117", 0.096)]})
        c.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT)")
        c.executemany("INSERT INTO score_daily VALUES (?,?,'STAY')", [(SCORE_MODEL, d8) for d8 in days])
        c.executemany("INSERT INTO event_checked VALUES ('PBK',?,?)", list(checked))
        d_all, p_all = ["20250102"] + days[:3], new_px

        def fake(syms, start=None, period=None, **k):
            lo = 1 if period else first
            return pd.concat({"PBK": frame(d_all[lo:], p_all[lo:], splits)}, axis=1)
        with mock.patch.multiple(me, fetch_chunk=fake, SLEEP_BETWEEN=0), mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(_io.StringIO()):
            collect_grace(c, {"PBK": "20261118"}, {"period": "7d"}, "2026-11-20T08:00:00")
            mid = c.execute("SELECT reason, detail FROM adjust_queue").fetchall()
            process_queue(c, ends={"PBK": "20261118"})
        return [v for (v,) in c.execute("SELECT close FROM daily_ohlcv ORDER BY date")], mid, c.execute("SELECT date, status FROM split_events").fetchall()
    new_scale = [3.6, 1.8, 1.73, 1.70]
    check("v49 유예: 가격 기준이 다르면 봉만 끼우지 않고 전체를 다시 받아 한 기준으로(병합일이 응답에 없어도)", pbk(new_scale) == (new_scale, [("gap", "20261118")], []))
    check("v49 유예: 창 안의 분할은 비율을 기록하고 split 사유로", pbk(new_scale, {"20261118": 1 / 18}) == (new_scale, [("split", "20261118")], [("20261118", "adjusted")]))
    check("v49 유예: 야후가 앞 이력을 지웠으면 덮지 않는다(저장된 옛 기준 그대로 · 가짜 급등 없음)", pbk(new_scale, first=1)[0] == [0.2, 0.1, 0.096])
    check("v49 유예: 이미 다시 받아 봤는데 기준이 여전히 다르면 저장하지 않는다", pbk(new_scale, checked=[("20261118", "gap")])[:2] == ([0.2, 0.1, 0.096], []))
    check("v49 유예: 기준이 같으면 마지막 봉만 더한다", pbk([0.2, 0.1, 0.096, 0.05])[:2] == ([0.2, 0.1, 0.096, 0.05], []))

    # 마지막 봉이 급락이면 절벽 스캔이 큐에 넣는다 — 전체 재수집도 사라진 날 뒤 · 점수 전 날짜의 봉은 저장하지 않는다
    cd9 = px_con({"GONE": [("20261116", 10.0), ("20261117", 5.0)], "LIVE": [("20261116", 10.0), ("20261117", 5.0)]})
    cd9.execute("CREATE TABLE score_daily (model TEXT, date TEXT, symbol TEXT)")
    cd9.executemany("INSERT INTO score_daily VALUES (?,?,'STAY')", [(SCORE_MODEL, "20261116"), (SCORE_MODEL, "20261117")])
    cd9.executemany("INSERT INTO adjust_queue VALUES (?,'cliff','20261117','t',0)", [("GONE",), ("LIVE",)])
    full49 = frame(["20250102"] + days, [9.0, 10.0, 5.0, 4.0, 3.0])
    with mock.patch.multiple(me, fetch_chunk=lambda syms, **k: pd.concat({s_: full49 for s_ in syms}, axis=1), SLEEP_BETWEEN=0), \
            mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(_io.StringIO()):
        process_queue(cd9, ends={"GONE": "20261118"})
    got49 = {s_: [d8 for (d8,) in cd9.execute("SELECT date FROM daily_ohlcv WHERE symbol=? ORDER BY date", (s_,))] for s_ in ("GONE", "LIVE")}
    check("v49 재조정: 사라진 종목은 점수 기록 전의 과거 + 적재된 날짜까지만 · 상장 중인 종목은 종전대로 전부",
          got49 == {"GONE": ["20250102", "20261116", "20261117"], "LIVE": ["20250102"] + days})

    cn9 = px_con({"BACK": [("20261112", 3.0)], "OLDC": [("20230901", 1.0), ("20261118", 1.0)]})
    check("v49 새 종목: 시세 행이 없는 것만 등록(다시 나타난 종목 · 이미 받던 종목 제외) · 다시 불러도 같다", register_new(cn9, n49, "t") == ["FRSH"]
          and cn9.execute("SELECT symbol, reason, detail, attempts FROM adjust_queue").fetchall() == [("FRSH", "new", "20261118", 0)] and register_new(cn9, n49, "t") == [])
    cl9 = px_con({"SEEN": [("20261118", 9.0)]})                   # 야후가 과거를 늦게 옮기는 새 코드(실측 AVZO 모양)
    lag = {"n": 0}

    def fake_lag(syms, start=None, **k):
        lag["n"] += 1
        return pd.concat({s_: frame(["20240102"] + days[2:], [8.0, 21.0, 22.0]) if lag["n"] >= 3 else frame(days[2:], [21.0, 22.0]) for s_ in syms}, axis=1)
    runs49 = []
    with mock.patch.multiple(me, fetch_chunk=fake_lag, SLEEP_BETWEEN=0), mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(_io.StringIO()):
        for k9 in range(5):
            runs49.append(register_new(cl9, {"LATE": "20261118", "SEEN": "20261118"}, f"2026-11-{19 + k9}T08:00:00"))
            process_queue(cl9)
    check("v49 새 종목 재확인: 과거가 올 때까지 실행마다 · 오면 멈춘다 · 이 경로로 받은 적 없는 종목(지난 변경분)은 안 건드린다",
          runs49 == [["LATE"], ["LATE"], ["LATE"], [], []] and cl9.execute("SELECT MIN(date) FROM daily_ohlcv WHERE symbol='LATE'").fetchone()[0] == "20240102")
    store(cn9, frame(days[1:3], [20.0, 21.0]), "FRSH")          # 같은 실행의 증분이 먼저 넣은 최근 봉
    starts = []

    def fake_full(syms, start=None, **k):
        starts.append(start)
        return pd.concat({s_: frame(["20240102", "20250103"] + days[:3], [8.0, 9.0, 19.0, 20.0, 21.0]) for s_ in syms}, axis=1)
    with mock.patch.multiple(me, fetch_chunk=fake_full, SLEEP_BETWEEN=0), mock.patch("us_calendar.last_complete_date", lambda: "20991231"), contextlib.redirect_stdout(_io.StringIO()):
        process_queue(cn9)
        n_px = cn9.execute("SELECT COUNT(*), MIN(date) FROM daily_ohlcv WHERE symbol='FRSH'").fetchone()
        again = register_new(cn9, n49, "t")
        cn9.execute("INSERT INTO adjust_queue VALUES ('OLDC','div','20261118','t',0)")
        cn9.execute("INSERT INTO daily_ohlcv VALUES ('OLDC','20221104',1,1,1,1,1,1)")
        process_queue(cn9)
    check("v49 새 종목: 새 종목만 모인 묶음도 HISTORY_START 부터 받아 과거가 붙는다 · 한 번만", starts[0] == "2023-07-13" and n_px == (5, "20240102") and again == []
          and ("FRSH", "20261118", "new") in cn9.execute("SELECT * FROM event_checked").fetchall())
    check("v49 재수집 시작일: 더 오래된 이력이 있는 종목은 종전대로 최고 저장일 − 7일", starts[1] == "2022-10-28")
    cn9.executemany("INSERT INTO adjust_queue VALUES (?,?,'','t',0)", [(f"D{i:03}", "div") for i in range(300)] + [("ZNEW", "new")] + [(f"C{i:03}", "cliff") for i in range(300)])
    sel = select_queue(cn9, cap=200, reserve=50)
    check("v49 큐: 새 종목은 배당 묶음 안에서 먼저 · 회당 상한 200 은 그대로", len(sel) == 200 and ("ZNEW", "new", "") in sel and sum(r[1] == "cliff" for r in sel) == 150)
    buf49, clock = _io.StringIO(), iter([0.0, 1.0, QUEUE_BUDGET_S + 1.0])
    with mock.patch.multiple(me, fetch_chunk=fake_full, SLEEP_BETWEEN=0), mock.patch("us_calendar.last_complete_date", lambda: "20991231"), \
            mock.patch.object(time, "monotonic", lambda: next(clock)), contextlib.redirect_stdout(buf49):
        process_queue(cn9)
    check("v49 시간 상한: 첫 묶음 뒤 멈추고 나머지는 시도 수 그대로 큐에 남는다", "150심볼은 큐에 두고" in buf49.getvalue()
          and cn9.execute("SELECT COUNT(*), MAX(attempts) FROM adjust_queue").fetchone() == (601 - 50, 0))

    # v09 2차 수집: 최신일 결측 판정(잔행 날짜 제외) + 가짜 fetch 로 보충
    con9 = sqlite3.connect(":memory:")
    for d in DDL:
        con9.execute(d)
    syms9 = [f"S{i:02d}" for i in range(12)]
    rows9 = [(s, "20260909", 0, 0, 0, 10.0, 10.0, 1) for s in syms9]
    rows9 += [(s, "20260910", 0, 0, 0, 11.0, 11.0, 1) for s in syms9[:8]]      # 당일 8/12 만 수집
    rows9 += [("S00", "20260911", 0, 0, 0, 12.0, 12.0, 1)]                      # 잔행(휴장일 1행)
    con9.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)", rows9)
    d_t, d_p, miss, n_want = missing_latest(con9, syms9)
    check("missing: 잔행 날짜(1행) 를 최신일로 안 침", (d_t, d_p) == ("20260910", "20260909"))
    check("missing: 전일엔 있고 최신일에 없는 심볼", (miss, n_want) == (["S08", "S09", "S10", "S11"], 12))
    check("missing: 유니버스 밖 심볼 제외", missing_latest(con9, syms9[:10])[2] == ["S08", "S09"])
    only_stray = sqlite3.connect(":memory:")
    for d in DDL:
        only_stray.execute(d)
    only_stray.executemany("INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?)",
                           [(s, d9, 0, 0, 0, 10.0, 10.0, 1) for d9 in ("20260908", "20260909") for s in syms9]
                           + [("S00", "20260910", 0, 0, 0, 1, 1, 1)])
    check("missing: 최신 행 날짜가 잔행(휴장일 실행)이면 직전 거래일 기준·결측 없음",
          missing_latest(only_stray, syms9)[:3] == ("20260909", "20260908", []))
    # v10 계측: 메시지 정규화 + 로거 캡처
    check("norm: 심볼 접두어를 묶는다",
          _norm_msg("$AAPL: No data found, symbol may be delisted")
          == _norm_msg("$TSLA: No data found, symbol may be delisted"))
    check("norm: 심볼 목록을 묶는다",
          _norm_msg("['A', 'B']: No data found") == _norm_msg("['C']: No data found"))
    check("norm: 서로 다른 사유는 안 묶는다",
          _norm_msg("$A: No data found") != _norm_msg("$A: HTTP Error 404"))
    check("norm: 길이 상한", len(_norm_msg("x" * 500)) == MSG_KEEP)
    import logging as _lg
    cap9 = YFLogCapture()
    with cap9:
        _lg.getLogger("yfinance").error("$AAPL: No data found, symbol may be delisted")
        _lg.getLogger("yfinance").error("$TSLA: No data found, symbol may be delisted")
        _lg.getLogger("yfinance").error('HTTP Error 404: {"code":"Not Found"}')
        _lg.getLogger("yfinance").info("무시되는 INFO")
    check("capture: WARNING+ 만 · 사유별 집계", sum(cap9.counts.values()) == 3 and len(cap9.counts) == 2)
    check("capture: 같은 사유 2건 묶임", max(cap9.counts.values()) == 2)
    check("capture: 예시 심볼 기록", cap9.samples.get(_norm_msg("$AAPL: No data found, symbol may be delisted")) == "AAPL")
    check("capture: 보고 문자열", "종류 2" in cap9.report())
    check("capture: 빠져나온 뒤 핸들러 제거",
          not any(type(h).__name__ == "_H" for h in _lg.getLogger("yfinance").handlers))
    cap0 = YFLogCapture()
    check("capture: 경고 0건이면 그 사실을 찍는다", "경고 없음" in cap0.report())
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", action="store_true", help="3년 백필(재개 가능)")
    ap.add_argument("--retry-empty", action="store_true",
                    help="완료표시됐지만 데이터 0인 심볼 재시도(rate limit 구멍 메움)")
    ap.add_argument("--limit", type=int, default=0, help="이번 실행 최대 심볼 수(테스트/분할용)")
    ap.add_argument("--self-test", action="store_true", help="오프라인 검증(네트워크 0)")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    try:
        import yfinance  # noqa: F401
    except ImportError:
        print("⚠️ yfinance 없음 — pip install yfinance  (비치명 종료)")
        return
    import pandas as pd  # noqa: F401

    runtime_banner()   # v10: 출구 IP·라이브러리 버전을 로그 맨 앞에(러너별 수집 실패 대조용)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(OHLCV_DB)
    for d in DDL:
        con.execute(d)
    symbols = load_symbols()
    print(f"[유니버스] ETF 제외 {len(symbols)}심볼 (us_seed 최신 목록)")

    if args.backfill or args.retry_empty:
        done = {s for (s,) in con.execute("SELECT symbol FROM backfill_done")}
        if args.retry_empty:
            # rate limit 등으로 '완료 표시됐지만 데이터 0'인 심볼 재시도
            #   (2026-07-12 백필 실측: PTCT 가 rate limit 에 걸린 채 done 처리됨)
            have = {s for (s,) in con.execute("SELECT DISTINCT symbol FROM daily_ohlcv")}
            todo = [s for s in symbols if s in done and s not in have]
        else:
            todo = [s for s in symbols if s not in done]
        if args.limit:
            todo = todo[:args.limit]
        print(f"[백필{'·재시도' if args.retry_empty else ''}] 남은 {len(todo)}심볼 "
              f"(완료 {len(done)}). 중단돼도 재실행하면 이어받음.")
        start = (dt.date.today() - dt.timedelta(days=365 * BACKFILL_YEARS)).isoformat()
        total = 0
        for i in range(0, len(todo), CHUNK):
            chunk = todo[i:i + CHUNK]
            try:
                df = fetch_chunk(chunk, start=start)
            except Exception as e:
                print(f"  ⚠️ 배치 {i//CHUNK} 실패(다음 실행 때 재시도): {e}")
                time.sleep(10)
                continue
            n = 0
            for s in chunk:
                try:
                    sub = sub_frame(df, s, len(chunk))
                    n += store(con, sub, s)
                    con.execute("INSERT OR REPLACE INTO backfill_done VALUES (?,?)",
                                (s, dt.datetime.now().isoformat(timespec='seconds')))
                except Exception:
                    pass  # 미기록 → 다음 실행 재시도
            con.commit()
            total += n
            print(f"  {min(i+CHUNK, len(todo))}/{len(todo)} … +{n}행 (누적 {total})")
            time.sleep(SLEEP_BETWEEN)
        print(f"백필 배치 종료: 이번 실행 {total}행.")
    else:
        # 일일 증분: 최근 7일 창(휴장·누락 자동 보완, 중복 IGNORE)
        #   + actions=True 로 창 안의 분할/배당 이벤트 감지(v2026-08-21 — 헤더 참조)
        total, n_evt, n_batch_fail = 0, 0, 0
        n_empty, n_nokey, n_exc = 0, 0, 0   # v10: 심볼별 결측 분류(빈 프레임 / 응답에 심볼 없음 / 그 외 예외)
        now = dt.datetime.now().isoformat(timespec="seconds")
        utc = utc_stamp()
        # v39: 이전에 처리된 분할을 split_events 로 옮기고(한 번), 분할일 단차가 큰 것만 다시 큐에
        try:
            n_mig, n_req = migrate_legacy_splits(con, now, utc)
            con.commit()
            if n_mig:
                print(f"[분할 이력] v39 이전 분할 {n_mig}건을 split_events 로 옮김 · 분할일 단차 {SPLIT_JUDGE_MIN}배 이상 {n_req}종목 재수집 등록")
        except Exception as e:
            print(f"  ⚠️ 분할 이력 옮기기 실패(비치명): {e}")
        # v40: 증분 창으로 못 메우는 시세 구멍(필터 변경으로 되살아난 종목 등)을 전체 재수집 큐에 — 증분보다 먼저
        try:
            gaps = register_gaps(con, symbols, now)
            con.commit()
            if gaps:
                print(f"[시세 구멍] 마지막 저장일이 {GAP_MIN_DAYS}일 넘게 오래된 유니버스 종목 {len(gaps)}개를 전체 재수집 큐에 "
                      f"(예: {', '.join(gaps[:SAMPLE_SYMS])})")
        except Exception as e:
            print(f"  ⚠️ 시세 구멍 등록 실패(비치명): {e}")
        # v58: 이력 안쪽의 빈 봉 — 점수 계산(us_page_data) 전에 큐가 돌므로 오늘 채워지면 오늘 점수부터 들어간다
        try:
            holes = register_holes(con, symbols, now, index_members())
            con.commit()
            if holes:
                print(f"[안쪽 빈 봉] 최근 {HOLE_WINDOW - 1}거래일 안쪽이 빈 {len(holes)}종목을 전체 재수집 큐에 — "
                      + ", ".join(f"{s}({len(v)}일 · {v[-1]})" for s, v in list(holes.items())[:2 * SAMPLE_SYMS]))
        except Exception as e:
            print(f"::warning::안쪽 빈 봉 등록 실패(비치명): {e}")
        # v49: 새 종목 전체 이력 등록(이슈 #20) — 증분보다 먼저 · 사라진 종목(이슈 #21)은 증분 뒤에 따로 받는다
        ends, gone = {}, {}
        try:
            ends, gone, new = listing_changes(symbols)
            added = register_new(con, new, now)
            con.commit()
            if added:
                print(f"[새 종목] 전체 이력 수집 큐에 {len(added)}개 (예: {', '.join(added[:SAMPLE_SYMS])})")
        except Exception as e:
            print(f"  ⚠️ 상장 목록 변경 읽기 실패(비치명): {e}")
        # v08 ③: 창 시작 = 마지막 저장일 − 7d (마지막 저장일이 7일 넘게 오래됐으면 그만큼 넓어짐 —
        #   Actions 장기 중단·연속 실패 뒤에도 자동 치유). 평소엔 기존 7일 창과 동일.
        last = con.execute("SELECT MAX(date) FROM daily_ohlcv").fetchone()[0]
        fetch_kw = {"period": "7d"}
        if last:
            last_d = dt.date(int(last[:4]), int(last[4:6]), int(last[6:]))
            if (dt.date.today() - last_d).days > 7:
                fetch_kw = {"start": (last_d - dt.timedelta(days=7)).isoformat()}
                print(f"  ↺ 마지막 저장일 {last} 이 7일 넘게 오래됨 — 창을 {fetch_kw['start']} 부터로 넓힘")
        cap = YFLogCapture()
        with cap:   # v10: yfinance 경고/오류를 사유별로 집계(개별 심볼 예외를 삼키던 구멍의 대체)
            for i in range(0, len(symbols), CHUNK):
                chunk = symbols[i:i + CHUNK]
                try:
                    df = fetch_chunk(chunk, actions=True, **fetch_kw)
                except Exception as e:
                    print(f"  ⚠️ 배치 {i//CHUNK} 실패 건너뜀: {e}")
                    n_batch_fail += 1
                    time.sleep(10)
                    continue
                for s in chunk:
                    try:
                        sub = sub_frame(df, s, len(chunk))
                        if sub is None or sub.empty:   # v10: 응답은 왔는데 이 심볼 행이 0
                            n_empty += 1
                            continue
                        total += store(con, sub, s)
                        record_splits(con, s, split_rows(sub), utc)   # v39: 창 안의 분할 비율을 남긴다
                        ev = detect_events(sub)
                        if ev and register_event(con, s, ev[0], ev[1], now):
                            n_evt += 1
                    except KeyError:                   # v10: 응답 컬럼에 심볼 자체가 없음
                        n_nokey += 1
                    except Exception:
                        n_exc += 1
                con.commit()
                time.sleep(SLEEP_BETWEEN)
        print(f"증분 완료: 신규 {total}행 · 이벤트 신규등록 {n_evt}심볼 · 배치 실패 {n_batch_fail}")
        print(f"[증분 결측] 빈 프레임 {n_empty} · 응답에 심볼 없음 {n_nokey} · 예외 {n_exc} "
              f"(대상 {len(symbols)})")
        print(cap.report("증분"))
        if gone:   # v49: 증분 묶음과 섞지 않는다 — 위 집계(신규 행 · 결측 · 사유)와 수확량 점검은 종전 그대로
            try:
                n_ask, n_new, n_last = collect_grace(con, gone, fetch_kw, now)
                print(f"[유예 수집] 최근 {GRACE_DAYS}일에 목록에서 사라진 {len(gone)}종목 중 {n_ask}개 요청 · 신규 {n_new}행 · 사라진 날 봉까지 있는 종목 {n_last}/{len(gone)}")
            except Exception as e:
                print(f"  ⚠️ 유예 수집 실패(비치명): {e}")
        from us_calendar import session_weekday   # v17: v11 의 UTC−11 근사 대신 공용 세션 규칙(서머타임 반영)
        if total == 0 and session_weekday() < 5:
            print("⚠️ 평일인데 증분 0행 — 휴장일이 아니면 수집 실패(rate limit/네트워크). "
                  "텔레그램 '시세 없음' 알림·건강줄 확인. 다음 실행이 창을 넓혀 자동 보충함")
        if n_batch_fail:
            print(f"⚠️ 배치 실패 {n_batch_fail}건 — 오늘 유니버스 일부 결측 가능(page_data 완전성 게이트가 걸러줌)")

        # v10 수확량 점검 — 낮으면 결측 심볼의 모양(하이픈 포함 비율·알파벳 분포)까지 찍어
        #   다음 실행 로그 1회로 원인을 좁힌다. 재요청은 하지 않는다(v09 2차 수집 +0행 실측 → 제거).
        try:
            d_t, d_p, miss, n_want = missing_latest(con, symbols)
            n_have = n_want - len(miss)
            if d_t and n_want and n_have / n_want < LOW_YIELD_FRAC:
                print(f"⚠️ 최신일 {d_t} 수집 {n_have:,}/{n_want:,}심볼({n_have / n_want:.0%} < {LOW_YIELD_FRAC:.0%}) "
                      f"— 결측 {len(miss):,}. 오늘 적재는 page_data 게이트가 막고, 다음 실행 7일 창·자동 보충이 채운다.")
                dash = [s for s in miss if "-" in s]
                want_dash = [s for s in symbols if "-" in s]
                if want_dash:
                    print(f"    결측 중 하이픈 심볼 {len(dash):,}/{len(want_dash):,}"
                          f"({len(dash)/len(want_dash):.0%}) · 일반 심볼 "
                          f"{len(miss)-len(dash):,}/{len(symbols)-len(want_dash):,}"
                          f"({(len(miss)-len(dash))/max(1, len(symbols)-len(want_dash)):.0%})")
                q = sorted(miss)
                print(f"    결측 예시: {', '.join(q[:SAMPLE_SYMS])} … {', '.join(q[-SAMPLE_SYMS:])}")
            elif d_t:
                plain = [s for s in miss if "-" not in s]   # 하이픈 붙은 코드(우선주)는 매일 약 270개가 늦는다 — 이름은 보통 코드만
                print(f"최신일 {d_t} 수집 {n_have:,}/{n_want:,}심볼 — 기준({LOW_YIELD_FRAC:.0%}) 통과 · 봉 없음 {len(miss):,}종목"
                      + (f"(하이픈 없는 코드 {len(plain)}: {', '.join(plain[:2 * SAMPLE_SYMS])})" if plain else ""))
        except Exception as e:
            print(f"  ⚠️ 수확량 점검 실패(비치명): {e}")

        # 절벽 스캔(기존 오염 자가치유 — 오탐 무해, cliff_checked 로 반복 차단)
        try:
            cliffs = scan_cliffs(con)
            by_sym = {}
            for sym, d, r in cliffs:
                by_sym.setdefault(sym, []).append(d)
            for sym, dates in by_sym.items():   # 심볼당 1행, 절벽 전부 detail 에(결함 수정 v2)
                cur = con.execute("INSERT OR IGNORE INTO adjust_queue VALUES (?,?,?,?,0)",
                                  (sym, "cliff", ",".join(sorted(dates)), now))
                if cur.rowcount == 0:   # v08: 'div' 로 대기 중이면 cliff 로 승격(처리 순서상 앞으로)
                    con.execute("UPDATE adjust_queue SET reason='cliff', detail=?, queued_at=? "
                                "WHERE symbol=? AND reason='div'",
                                (",".join(sorted(dates)), now, sym))
            con.commit()
            if cliffs:
                print(f"[절벽 스캔] 의심 {len(cliffs)}건 큐 등록 "
                      f"(예: {', '.join(f'{c[0]}@{c[1]}' for c in cliffs[:5])})")
        except Exception as e:
            print(f"  ⚠️ 절벽 스캔 실패(비치명): {e}")

        # v39: 끝내 반영 안 된 분할의 주 1회 재확인 등록
        try:
            cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=SPLIT_RECHECK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
            judge_idle(con, utc)
            n_re = requeue_unadjusted(con, symbols, now, cutoff)
            con.commit()
            if n_re:
                print(f"[분할 이력] 미반영 분할 재확인 {n_re}종목 큐 등록({SPLIT_RECHECK_DAYS}일 간격)")
        except Exception as e:
            print(f"  ⚠️ 미반영 분할 재확인 등록 실패(비치명): {e}")
        # v50: 비율을 모르는 지난 분할 채우기 · 봉인한 절벽 한 번 더 확인
        try:
            n_leg = requeue_legacy(con, symbols, now)
            cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=SEAL_RECHECK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
            n_seal = requeue_sealed(con, symbols, now, utc, cutoff)
            con.commit()
            if n_leg or n_seal:
                print(f"[분할 이력] 비율 없는 지난 분할 {n_leg}종목(회당 {LEGACY_FILL_CAP}) · 봉인한 절벽 재확인 {n_seal}종목(회당 {SEAL_RECHECK_CAP}) 큐 등록")
        except Exception as e:
            print(f"  ⚠️ 지난 분할 · 봉인 재확인 등록 실패(비치명): {e}")

        # 큐 처리 — 심볼 전체 이력 재수집(REPLACE), 회당 상한
        try:
            process_queue(con, ends=ends)
        except Exception as e:
            print(f"  ⚠️ 재조정 처리 실패(비치명 — 큐 잔류, 다음 실행 재시도): {e}")

    n, d1, d2 = con.execute(
        "SELECT COUNT(*), MIN(date), MAX(date) FROM daily_ohlcv").fetchone()
    nb = con.execute("SELECT COUNT(*) FROM backfill_done").fetchone()[0]
    sp = dict(con.execute("SELECT status, COUNT(*) FROM split_events GROUP BY status"))   # v39
    con.close()
    print(f"누적: {n:,}행 ({d1}~{d2}) · 백필 완료 {nb}심볼")
    if sp:
        print("[분할 이력] split_events " + " · ".join(f"{k} {v}" for k, v in sorted(sp.items())))


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if "--self-test" in sys.argv:   # v21: self-test 실패 종료코드는 그대로 전달(삼키면 CI 가 실패를 못 봄 — Codex 검토 6)
            raise
        print(e)
    except Exception as e:
        print(f"❌ 실패(비치명): {e}")
        sys.exit(0)
