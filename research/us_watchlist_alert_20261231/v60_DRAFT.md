# v60 (적용일 기입) — 텔레그램 맨 아래에 '[내 보유] 점검' (관측 표시, 점수식 무변경)

> 상태: 초안. 근거 · 적용 순서는 research/us_watchlist_alert_20261231/REPORT.md.

## 무엇을

- **새 모듈 `us_watchlist.py`**(읽기 전용 · 네트워크 0): Secret `US_WATCHLIST` 의 종목만 골라 순위 이탈 · RSI 와 이동평균 · 실적 시기(어림) · 희석 · 지연 공시 · 8-K · Form 4 를 많아야 8줄로 적는다.
- `us_notify_test.py`: 순위 메시지를 보내기 직전에 그 글을 맨 아래에 붙인다(8줄). 4,096자를 넘으면 따로 한 통으로 보낸다.
- `collect-data.yml`: 텔레그램 스텝의 env 에 `US_WATCHLIST` 1줄.
- Secret 이 없거나 비어 있으면 보내는 글도 로그도 종전과 같다.
- 점수식 · 순위 · 수집 · 페이지 · DB 는 바꾸지 않았다.

## 왜

- 저장소와 Actions 로그가 공개라 보유 종목은 Secret 으로만 받고 로그에는 종목 수만 적는다. `main()` 이 메시지 전체를 로그에 찍으므로 `build_message()` 안이 아니라 보내기 직전에 붙인다.

## 바뀐 파일

`us_watchlist.py`(신규) · `us_notify_test.py` · `.github/workflows/collect-data.yml` · `research/test_watchlist_20261231.py`(신규)

## 검증 방법

- (적용할 때 REPORT.md §4 의 결과와 `tests` 결과를 적는다)

## 남은 한계

- REPORT.md §5.
