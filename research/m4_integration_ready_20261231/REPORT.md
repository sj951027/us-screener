# 지뢰 배지 + 424B5 본문: 운영 적용 직전 통합본 (2026-12-31)

> 상태: **적용하지 않았다.** 운영 코드 · 워크플로 · 정본 문서 · 앞 두 연구 폴더 무변경. 오늘 17:17 실행을 확인한 뒤 §5 의 순서로 적용한다.
> 표기: **[실측]** 이번에 잰 값 · **[재생]** 실제 목록을 수집기로 날마다 되돌려 돌린 값 · **[추정]**. 수익률은 재지 않았다.
> 기준: 커밋 `1285f0c`(v58). 회귀와 충돌은 그 뒤의 `5b1135e`(연구 폴더만 추가)에서도 다시 확인 · 정본 2026-12-30 판(Release 의 sha256 과 같은 파일). SEC 요청 0회.

## 0. 요약

1. **실제 원장에서 티커 매칭이 놓친 배지는 0건이다.** 배지 대상 공시(4.02 · NT · 424B5 · S-3) 58행에서 티커와 CIK 의 결과가 같고 JSON 은 바이트까지 같다 [실측]. 38일 재생에서도 차이 0이다 [재생]. CIK 매칭은 지금 빠진 것을 되찾는 게 아니라 **앞으로 코드가 바뀔 회사에 대비하는 것**이다. 잃는 것은 없어서 그대로 넣었다.
2. **확실한 채권 424B5 는 텔레그램에서 빠지고 JSON 에는 남는다.** 재생에서 상위 200 의 새 424B5 17건 중 11건이 빠졌고 11건 모두 JSON 에 있다. 424B5 줄이 있는 날은 14일 → 5일이다.
3. **`01` ~ `03` 은 충돌하지 않는다.** 여섯 순서로 넣어도 결과가 같다. 통합 패치 `00_combined_apply.diff` 도 지금 커밋과 작업 폴더에 그대로 들어간다.
4. **소식이 없으면 알림은 한 글자도 안 바뀐다.** 12-30 실행의 자료 전체로 만든 문구가 종전과 바이트까지 같다 [실측].
5. **러너에서는 돌려 보지 않았다.** 첫 확인은 적용 뒤 첫 정기 실행이다.

## 1. 실원장 첫 재생 (`out_real_ledger.txt`)

12-30 첫 실행의 4,472행은 전부 `baseline` 이다. 그래서 알림 줄은 0개가 맞고, 배지는 12종목에 붙는다.

| 배지 | 종목(순위) |
|---|---|
| `alert` 4.02 | ABX(2,434) |
| `watch` 424B5 보통주 증자 | YAAS(3,126) |
| `info` 424B5 미구분 | OZ(3,321) |
| `info` S-3 | PVLA · AIR · IBM · CENTA · CENT · BEAM · DFH · WYFI · GOSS |

- 424B5 28건의 판정은 앞 연구와 28/28 같다. **채권은 0건**이라 채권 제외의 효과는 이 원장으로 볼 수 없다(§3 의 재생으로 봤다).
- 본문은 앞 연구가 오늘 아침 받아 둔 발췌를 되돌려 줬다. 여기서 확인된 것은 대기열 · 저장 · 판정 · 배지의 연결까지다. HTML 변환은 다른 문서 222건으로 확인했다(초안과 글자까지 같음, `out_same_verdict.txt`).

## 2. 티커 매칭과 CIK 매칭

| 실원장 [실측] | 전체 | 유니버스(티커) | 유니버스(CIK) | 이어진 종목이 다른 행 |
|---|---|---|---|---|
| 4.02 · NT · 424B5 · S-3 (배지 대상) | 58 | 13 | 13 | **0** |
| 8-K 나머지 | 828 | 290 | 290 | 0 |
| Form 4 · 5 | 2,441 | 1,537 | 1,537 | 9 |
| 기타(6-K · 10-K/Q · 144 · 13D) | 1,145 | 597 | 599 | 5 |

- 다른 14행은 두 회사뿐이다: Brookfield Renewable(BEPJ → BEP · BEPJ, 12행)과 Brookfield Corp(없음 → BN, 2행). 개편으로 CIK 가 바뀐 회사들이다.
- **앞 보고서(12-29)의 "종목코드가 바뀐 회사 3행"은 재생이 만든 착시였다.** 12-29 회사 표를 8월에 그대로 써서, 그날은 없던 새 코드(ACHV → QUIT, SLE → SUPA)가 원장에 적힌 것이다. 회사 표를 그날의 모습으로 되돌리면 새 소식 · 배지 모두 차이 0이다 [재생].
- **어느 쪽으로도 못 잇는 종목이 5개 있다**: RCBC · TOWN · NBN · FRBA · HIFS. SEC 표에 CIK 가 없다. 모두 은행이라 SEC 대신 은행 감독기관에 공시하는 것으로 보인다 [추정]. 이 종목에는 배지가 붙을 수 없다.

CIK 로 이을 때의 규칙(`owners()`):

| 회사가 더는 쓰지 않는 코드 | 처리 |
|---|---|
| 이름이 이어지는 새 CIK 가 물려받음(SYY · BN · BEP 등) | 계속 잇는다 |
| 이름이 다른 회사가 물려받음 | 잇지 않는다. 옛 회사가 SEC 표에서 사라졌으면 30일까지만 |
| 물려받은 곳이 없음 | 30일까지. 회사가 SEC 표에서 사라졌으면 계속 |

회사 표를 못 읽으면 원장의 티커로 잇고 로그에 `::warning::` 한 줄을 남긴다.

## 3. 채권 제외 결정

| 판정 | 텔레그램(상위 200) | JSON · 원장 |
|---|---|---|
| 확실한 채권 | **뺀다** | 남는다 |
| 채권(불확실) · 미구분 · 본문을 못 받음 | 표시를 달아 보인다 | 남는다 |
| 보통주 증자 · ATM 등 | 보인다 | 남는다 |

- **JSON 이 쓰이는 곳은 `us_mines.json`** 이다. 원장 스텝이 쓰고 정본 tar 에 함께 올라간다. 페이지에는 싣지 않는다(워크플로를 고쳐야 해서 이번에 넣지 않았다). 판정 원본은 `us_events.db` 의 `event_text` 에도 남는다.
- **판정을 한 번 더 조였다.** 초안은 `convertible at the option of the holder into … common stock` 같은 문구나 신주인수권이 딸린 채권을 '확실한 채권'으로 봐서 알림에서 뺄 수 있었다(만든 문구로 재현). 이제 '불확실'이 된다. 대신 실제 확실한 채권 104건 중 2건이 '채권(불확실)'로 보이게 됐다 [실측].

## 4. 검증

| 확인 | 결과 |
|---|---|
| 충돌 `check_conflicts.py` | `01` ~ `03` 여섯 순서 결과 같음 · `00` 적용됨 · 줄바꿈이 섞인(CRLF · LF) 작업 폴더에서도 적용됨 |
| 회귀 `run_regression.py` | 새 시험 138개 · 저장소의 기존 시험 321개 · 자체 시험 11묶음 · 앞 두 초안의 시험 원본 109개 · 끈 뒤의 시험 169개 통과. 마지막 실행에서 처음부터 모두 통과. 앞선 실행에서는 기존 시험 1개가 흔들렸다(아래) |
| 알림 0-diff `p03_zero_diff.py` | 12-30 실제 자료 · 원장 없음 · 깨짐 · 지난 세션: 바이트까지 같음. 소식이 있는 날 · 시세 없는 날 · 부분 수집 날: 배지 줄만 는다 |
| 재생 `p02_replay.py`(38회) | 접수번호로 대조해 기대에 없던 소식 0 · 두 번 알린 것 0. 링크가 잘려 번호로 확인하지 못한 것 14건, 연장기한 넘김 2건은 이 대조에 없다 |
| 독립 검토 | 검토자 4 · 검증자 4(Claude 하위 에이전트). 적용을 막을 결함 0. 재현된 지적을 모두 반영했다 |

- 검토로 고친 것: 위의 채권 판정 · 코드를 물려받은 남의 회사에 공시가 붙던 것 · CIK 가 둘인 회사의 중복 배지 · 새 CIK 의 보고서가 옛 NT 를 못 닫던 것 · 주말에 다시 돌린 실행의 소식이 사라지던 것 · 재생의 착시(§2) · 아래 점검 도구가 다시 돌린 실행을 '멈춤'으로, 대량 5xx 를 '통과'로 보던 것.
- **기존 시험 하나가 흔들린다(이 패치와 무관).** `test_issue_fixes_20261221.py` 의 `test_4` 는 도는 사이에 분이 바뀌면 실패한다. `us_history.json` 의 생성 시각까지 견주기 때문이고, 패치를 넣지 않은 사본에서도 같은 실패를 봤다. `tests` 가 이것 하나로 빨개지면 다시 돌린다.

## 5. 적용 체크리스트

명령은 저장소 폴더의 PowerShell 에서 한 줄씩 실행한다. **1 ~ 2 가 통과하지 않으면 적용하지 않는다.**
시간: 최근 정기 실행 3회는 19 ~ 25분 걸렸다 → **17:45 이후 시작**, 다음 정기 실행인 **01-01 17:17 전에 끝낸다.**

**☐ 1. 실행이 끝났나** — `completed success` 이고 시작이 오늘 08:17Z 무렵

```powershell
gh run list --repo sj951027/us-screener --workflow collect-data.yml -L 1
```

**☐ 2. 첫 live Form 4 판정** — 마지막 줄이 `판정: 적용해도 된다` (정본 약 640MB 를 임시 폴더에 받아 보고 지운다. 이 노트북에서 2분 37초 걸렸다)

```powershell
python research/m4_integration_ready_20261231/check_first_live.py --download
```

| 멈추는 조건(결과를 보기 전에 정함) | 뜻 |
|---|---|
| `20261230` 세션의 실행이 없음 · 상태가 `ok` 가 아님 | 원장이 안 돌았거나 옛 묶음 |
| 기준선 4,472행이 달라짐 · 표나 잠금이 다름 · 무결성 이상 | 원장 훼손 |
| live Form 4 가 0행 · 받은 원문이 0건 · SEC 가 막음 | 첫 live 수집 실패 |
| 해석 실패 · 거절이 5건 이상이거나 1% 초과 · 5xx 와 시간 초과가 10% 초과 | 원문 받기 불안정 |
| 받은 수와 저장 수가 다름 · 상세도 대기열도 없는 live Form 4 | 저장 누락 |

`⚠️` 줄은 멈춤이 아니다(남은 원문은 다음 실행이 잇는다). 까닭을 더 보려면:

```powershell
[Console]::OutputEncoding=[Text.Encoding]::UTF8; $id = gh run list --repo sj951027/us-screener --workflow collect-data.yml -L 1 --json databaseId -q ".[0].databaseId"; gh run view $id --repo sj951027/us-screener --log | Select-String "공시원장|원문:|목록: 새"
```

**☐ 3. 최신으로 맞춘다** — 정기 실행이 페이지를 커밋했으므로 먼저 Pull

```powershell
git pull --ff-only
```

**☐ 4. 충돌을 다시 본다** — `판정: 통과`

```powershell
python research/m4_integration_ready_20261231/check_conflicts.py
```

**☐ 5. 적용한다** — 아무 말이 없으면 된 것이다

```powershell
git apply --check research/m4_integration_ready_20261231/00_combined_apply.diff; if ($?) { git apply research/m4_integration_ready_20261231/00_combined_apply.diff }
```

**☐ 6. 패치노트를 넣는다** — 그 사이 v59 가 생겼으면 번호를 바꾼다. 넣은 뒤 첫머리의 `적용일 기입`과 `상태` 줄을 고친다

```powershell
Copy-Item research/m4_integration_ready_20261231/v59_DRAFT.md "patch_note/v59_$(Get-Date -Format yyyyMMdd).md"
```

**☐ 7. 시험** — 둘 다 실패 0

```powershell
python research/test_mine_badges_20261231.py; python research/test_event_ledger_20261229.py
```

**☐ 8. 커밋 · 푸시** — GitHub Desktop 으로 해도 된다. 파일은 9개다

```powershell
git add us_mine_badges.py us_offer_docs.py us_rules_424b5.py us_event_ledger_collector.py us_notify_test.py requirements.txt research/test_mine_badges_20261231.py research/test_event_ledger_20261229.py patch_note; git commit -m "v59: 지뢰 공시 배지를 텔레그램에 · 424B5 본문으로 증자와 채권 구분 (관측 표시, 점수식 무변경)"; git push
```

**☐ 9. 러너의 시험** — `tests` 가 `success`

```powershell
gh run list --repo sj951027/us-screener --workflow tests.yml -L 1
```

**☐ 10. 01-01 17:17 실행 뒤 확인**

```powershell
[Console]::OutputEncoding=[Text.Encoding]::UTF8; $id = gh run list --repo sj951027/us-screener --workflow collect-data.yml -L 1 --json databaseId -q ".[0].databaseId"; gh run view $id --repo sj951027/us-screener --log | Select-String "424B5 본문|지뢰 배지|지뢰배지|공시원장"
```

- `424B5 본문: 받음 N · 남음 0 · 포기 0` — 최근 10일의 유니버스 424B5 를 한꺼번에 받는다. 12-30 원장 기준으로는 2건이다
- `지뢰 배지 ok: 종목 N · us_mines.json 씀`
- `지뢰배지: ok · CIK 매칭 · 순위 …종목 중 CIK 없음 5 · 새 소식 N` — `티커 매칭`이면 회사 표를 못 읽은 것이다
- 새 소식은 그 실행에서 처음 본 공시만이다. **오늘 17:17 에 들어온 공시는 알림으로 나오지 않는다**(배지와 JSON 에는 있다).

**끄기** — `git revert` 는 쓰지 않는다(`queue_overdue` 까지 되돌아가 남은 424B5 대기열이 Form 4 경고로 뜬다). 아래를 커밋 · 푸시하면 부르는 곳만 빠진다. `us_events.db` 는 지우지 않는다.

```powershell
git apply research/m4_integration_ready_20261231/90_unhook.diff
```

적용 뒤 정본 문서에 넣을 것(푸시와 따로 해도 된다): `US_PROJECT_KNOWLEDGE.md` §3 의 `us_events.db` 행에 `event_text`(424B5 발췌 · 판정)와 `us_mines.json`, §5 결정 로그에 채권 제외 결정과 v59, §7 에 배지 줄 읽는 법과 끄는 법.

## 6. 한계

- 앞 보고서는 "1단계 알림을 2주 본 뒤 2단계"를 권했다. 이 통합본은 둘을 함께 넣는다. 문제가 나면 위의 끄기로 되돌린다.
- **배지가 없다고 안전한 것이 아니다.** 12월 중순 이전 공시 · 6-K · 424B5 가 아닌 발행은 안 보인다.
- SEC 앞부분 받기의 시간(28건 6.2초)은 앞 연구의 노트북 값이다. 하루 60초 한도가 있고, 못 받은 것은 다음 실행이 잇는다.
- 이름이 이어지는지는 회사 이름의 첫 낱말로 본다. 이름까지 바꾼 합병(예: Armada → Evernorth, XRPN)은 옛 회사의 공시가 30일까지만 이어진다.
- 새 코드가 SEC 표에 오르기 전(주 1회 갱신) 며칠은 CIK 로도 못 잇는다.
- `us_mines.json` 은 최신 상태 한 벌이고 날마다의 이력이 아니다. 원장이 직전본으로 되돌려진 날에는 하루 어긋날 수 있다.
- 배지는 관측 표시다. 점수나 종목 제외에 쓰려면 별도 사전등록이 필요하다.

## 7. 파일

| 파일 | 내용 |
|---|---|
| `00_combined_apply.diff` · `90_unhook.diff` | 통합 패치 · 끄는 패치 |
| `v59_DRAFT.md` | 패치노트 초안 |
| `check_first_live.py` | 17:17 결과 판정(`--self-test` 로 점검 자체를 시험, 17개) |
| `check_conflicts.py` · `run_regression.py` | 충돌 검사 · 통합 회귀. 회귀 시험 본체는 패치 안의 `research/test_mine_badges_20261231.py` |
| `p01` · `p02` · `p03` · `p04` → `out_*.txt` | 실원장 재생 · 38일 재생 · 알림 0-diff · 판정 비교 |
| `apply_copy.py` | 버리는 사본에 패치를 적용하는 도우미 |

`p01` ~ `p04` 는 정본 사본과 앞 연구가 받아 둔 원문(`.gitignore` 대상)이 있어야 돈다.
