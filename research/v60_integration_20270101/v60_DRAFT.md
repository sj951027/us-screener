# v60 (적용일 기입) — 텔레그램 맨 아래에 '[내 보유] 점검' · ATM 을 줄이는 424B5 를 확신한 증자로 부르지 않음 (관측 표시, 점수식 무변경)

> 상태: 초안. 근거 · 적용 순서는 research/v60_integration_20270101/REPORT.md.

## 무엇을

- **새 모듈 `us_watchlist.py`**(읽기 전용 · 네트워크 0): Secret `US_WATCHLIST` 의 종목만 골라 순위 이탈 · RSI 와 이동평균 · 실적 시기(어림) · 희석 · 지연 공시 · 8-K · Form 4 를 많아야 8줄로 적는다.
  `us_notify_test.py` 는 보내기 직전에 그 글을 맨 아래에 붙이고, `collect-data.yml` 은 텔레그램 스텝의 env 에 1줄을 더한다. Secret 이 없거나 비어 있으면 보내는 글도 로그도 종전과 같다.
- **`us_offer_docs.py`**: 424B5 가 'ATM 한도를 줄이거나 멈추려고 낸 서류'라고 밝히면 '보통주 증자' · 'ATM' 뒤에 '(불확실)'을 붙인다. 알림에서 빼지는 않고, `us_mines.json` 의 등급은 `watch` 에서 `info` 로 내려간다. `GUARD_VER` 2 → 3 이라 원장에 있는 발췌를 한 번 더 판정한다(옛 판정은 남는다).
- 점수식 · 순위 · 수집 · 페이지 · DB 스키마는 바꾸지 않았다.

## 왜

- 저장소와 Actions 로그가 공개라 보유 종목은 Secret 으로만 받고 로그에는 종목 수만 적는다. `main()` 이 메시지 전체를 로그에 찍으므로 `build_message()` 안이 아니라 보내기 직전에 붙인다.
- 424B5 160건에서 '확신한 증자' 79건 중 4건이 틀렸고, 넷 다 ATM 을 줄이는 서류였다(PR 26).

## 바뀐 파일

`us_watchlist.py`(신규) · `us_notify_test.py` · `.github/workflows/collect-data.yml` · `us_offer_docs.py` · `research/test_watchlist_20261231.py`(신규) · `research/test_atm_cut_20270101.py`(신규)

## 검증 방법

- 같은 160건: 확신 오탐 4/79 → 0/75, 놓친 새 주식 0/79 → 0/79(규칙을 쓸 때 본 자료). 처음 본 21건: 축소 서류 2건 중 1건을 잡았고 새 주식 16건 중 잘못 내린 것 0. 그 뒤 문구를 하나 더했다.
- 버리는 사본에서 저장소 전체 시험 511개 + 자체 시험 11묶음 통과.
- (적용할 때 `tests` 결과를 적는다)

## 남은 한계

- 러너에서 돌려 보지 않았다. 보유 점검의 한계는 research/us_watchlist_alert_20261231/REPORT.md §5.
- 축소 서류 표본은 6건뿐이다. 다른 말로 쓴 축소 서류('this supplement reduces …' · 'we have reduced …' 등)는 여전히 '보통주 증자'로 뜬다.
- 끄기: Secret 을 지운다 / `us_offer_docs.py` 를 되돌리고 `GUARD_VER` 를 "4" 로 올린다(되돌리기만 하면 이미 적힌 판정이 최대 10일 남는다).

---
(아래는 정본 §5 에 붙여 넣을 초안이다. 패치노트에는 남기지 않는다)

- **(적용일)** v60 적용: 텔레그램 맨 아래 '[내 보유] 점검'(Secret `US_WATCHLIST`, 로그에는 종목 수만) · ATM 을 줄이는 424B5 에 '(불확실)'. 점수식 무변경 · 러너 확인 전. 끄기: Secret 삭제 / `us_offer_docs.py` 를 되돌리고 `GUARD_VER` 를 "4" 로. 근거 research/v60_integration_20270101/REPORT.md.
