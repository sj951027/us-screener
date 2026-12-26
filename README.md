# us-screener — 미국장 종목 스크리너

한국판(dh-q7m3k)에서 검증된 **규율**(관측 우선 · 스펙 동결+OOS 40거래일 판정 ·
포인트-인-타임 · 매직넘버 금지 · 수집과 계산 분리 · 자동매매 금지)을 계승한
미국 전체 상장(NYSE+NASDAQ) 대상 스크리너.
**지식 문서: `US_PROJECT_KNOWLEDGE.md`** (아키텍처·데이터·모델·결정로그·캘린더) ·
설계 세부: `US_SCREENER_DESIGN.md`.

## 현재 상태 (2026-12-13 갱신)

**완전 자동 관측 단계** — GitHub Actions 가 화~토 08:17 UTC(한국 17:17, 외부 크론이 workflow_dispatch 로 호출 — v26·v29)에
전날 미국 세션을 수집→점수 관측 적재→페이지 갱신→정본 업로드→텔레그램까지 수행. 노트북 불필요.
관측 모델은 전부 미등록(us_mus_v0 · us_mus_v1_ind · us_rvdtc_a) — 매수신호 아님.
1라운드 OOS 판정(2026-11-28)은 두 후보 모두 채택 안 함 — 등록 모델 없음. 운영 이력·결정은 `US_PROJECT_KNOWLEDGE.md` §5,
동작 변경 기록은 `patch_note/`(번호는 폴더에서 확인), 장애 대응은 §7, 자료의 결손·주의는 §3-3, 할 일은 GitHub 이슈.

- 표: https://sj951027.github.io/us-screener/us.html
- 데이터 정본: Releases → "US data store" → us-data.tar.gz (금요일 세션마다 weekly 백업)
- 다음 라운드는 준비 단계다(판정 설계·기록 후보는 사용자 결정 전 — `research/HANDOFF_20261129.md`).

## 실행

자동: 외부 크론(cron-job.org)이 매일 정해진 시각에 `collect-us-data` 를 부른다(GitHub schedule 은 쓰지 않는다 — v26).
수동: Actions 탭 → collect-us-data → Run workflow (입력 칸은 그대로. 순위 알림을 휴장일 가드와 무관하게 다시 받으려면 `force_notify` 에 1).
러너에서 미리 확인할 때: Actions 탭 → probe-runner → Run workflow (시험 전용 — 아무것도 올리지 않는다, v31).
외부 크론이 멈췄는지: `watch-external-cron` 이 하루 네 번(03:17 · 05:17 · 09:17 · 11:17 UTC 예약, 화~토 — v52)에 확인해, 예정 시각 뒤에 수집 실행이 없으면 텔레그램을 보낸다(조회만 — v35).

로컬에서 수집기를 돌리지 않는다(Release 정본과 갈라짐 — CLAUDE.md). `run_us_seed.bat` 은 7월 부트스트랩 잔재.
로컬 분석은 Release `us-data.tar.gz` 를 받아 읽기 전용으로.

## 원칙 리마인더

전부 관측·연구용. 매수신호 아님. 모델 채택은 사전등록 + OOS 40거래일 + CI + Bonferroni
통과 후에만 — "채택 안 함"도 정당한 결론.
