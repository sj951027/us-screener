# -*- coding: utf-8 -*-
"""
us_cron_watch.py — 외부 크론 무응답 감시 (v35, 2026-12-20, 이슈 #6) · 조회 전용
==============================================================================
v26 부터 수집(collect-us-data)은 cron-job.org 가 workflow_dispatch 를 불러야 시작된다. 외부 크론이 조용히 멈추면
실행 자체가 없고, 워크플로 안의 실패 알림은 돌지 않으니 울리지 않는다. 이 스크립트는 **예정 시각 뒤에 실행이 하나도
생기지 않았으면** 텔레그램 한 줄을 보낸다. 수집을 직접 시작하지는 않는다 — 늦게 시작한 실행은 세션을 잘못 판정한다
(v26 에서 GitHub schedule 을 없앤 이유).

판정: '지금 − GRACE_MIN' 이전의 가장 최근 예정 시각(EXPECT_UTC, 화~토)을 구하고, 그 시각(− EARLY_MIN) 뒤에 만들어진(또는 다시 실행된)
  collect-data.yml 실행 가운데 성공했거나 아직 돌고 있는 것(시작 뒤 ACTIVE_MAX_MIN 안)이 하나라도 있으면 정상. 출처(external-cron·manual)는 보지 않는다.
  실행은 있는데 전부 끝까지 못 갔으면(startup_failure · 대기 중 취소 · 러너 끊김 · 오래 대기 …) 그 결론을 적어 알린다 — 이런 실행은
  워크플로 안의 'Failure alert' 스텝까지 가지 못해 스스로는 알리지 못한다.
  미국 휴장일에도 외부 크론은 부르므로(수집 쪽이 '시세 없음'으로 처리) 휴장일 달력은 필요 없다.

돌리는 곳: .github/workflows/watch-cron.yml (GitHub schedule). GitHub schedule 은 늦게 올 수 있다(이 저장소 12월 실측 11~22시간) —
  늦게 오면 그날 스냅샷은 못 살리지만 다음 날로 번지는 것은 막는다. 한계는 patch_note/v35.

사용:
    python us_cron_watch.py                # 판정 → 무응답이면 텔레그램 + 종료 코드 1(워크플로가 빨갛게 남는다)
    python us_cron_watch.py --dry-run      # 판정만 찍는다(알림 없음, 종료 코드 0)
    python us_cron_watch.py --self-test    # 오프라인 검증(네트워크 0)
환경: GITHUB_REPOSITORY(owner/name) · GH_TOKEN(실행 목록 읽기 — 워크플로의 github.token) · TELEGRAM_BOT_TOKEN · TELEGRAM_CHAT_ID.
"""
import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

UTC = dt.timezone.utc
WORKFLOW_FILE = "collect-data.yml"
# 외부 크론이 수집을 부르는 시각(UTC)과 요일(ISO, 월=1). cron-job.org 잡 일정 '17 17 * * 2-6'(Asia/Seoul) = 08:17 UTC 화~토
#   (v29, US_PROJECT_KNOWLEDGE.md §7 '외부 크론'). **그 잡의 일정을 바꾸면 여기도 같이 바꾼다.**
EXPECT_UTC = (8, 17)
EXPECT_ISO_DOW = (2, 3, 4, 5, 6)
# 예정 시각에서 이만큼 지나야 '없다'고 본다. 근거(Actions 실행 목록 실측): 외부 크론 정기 호출 7회(12-12 두 번 · 12-15~12-19)의 실행 생성 시각이
#   전부 예정 시각 + 8~9초였다. 30분이면 그 수백 배이고, 감시 워크플로의 첫 예약(예정 + 60분)보다 짧다.
GRACE_MIN = 30
EARLY_MIN = 5          # 예정 시각보다 이만큼 일찍 만들어진 실행도 그 회차로 본다(양쪽 시계 차이 여유)
# 그 세션의 옵션·추정치 스냅샷을 수동 실행으로 살릴 수 있는 한계 = 미국 동부 09:00 (collect-data.yml 의 WF_ROLLOVER_H=9 와 같은 값).
#   그 뒤에 시작한 실행은 다음 세션으로 판정돼 스냅샷을 건너뛴다.
ROLLOVER_ET_H = 9
ACTIVE_MAX_MIN = 240   # v57: 안 끝난 실행을 '도는 중'으로 봐 주는 시간 — 잡 한도 180분(collect-data.yml timeout-minutes) + 러너 대기 여유
RUNS_PER_PAGE = 30     # 최근 실행 몇 개를 읽을지 — 하루 1~4회라 한 주치 이상


def last_expected(now):
    """'지금 − GRACE_MIN' 이전의 가장 최근 예정 시각(UTC). now 는 시간대가 붙은 UTC 시각."""
    limit = now - dt.timedelta(minutes=GRACE_MIN)
    for back in range(8):   # 화~토 예정이라 길어야 3일 전 — 8일이면 반드시 하나 걸린다
        day = (limit - dt.timedelta(days=back)).date()
        cand = dt.datetime(day.year, day.month, day.day, EXPECT_UTC[0], EXPECT_UTC[1], tzinfo=UTC)
        if cand <= limit and cand.isoweekday() in EXPECT_ISO_DOW:
            return cand
    raise RuntimeError("예정 시각을 찾지 못했다 — EXPECT_ISO_DOW 확인")


def judge(now, run_times):
    """(예정 시각, 그 뒤에 만들어진 실행 목록). 목록이 비면 무응답."""
    exp = last_expected(now)
    start = exp - dt.timedelta(minutes=EARLY_MIN)
    return exp, sorted(t for t in run_times if t >= start)


def run_state(now, started, status, conclusion):
    """실행 한 건 → 'ok'(성공) · 'active'(도는 중) · 그 밖은 사람이 볼 말(끝까지 못 간 까닭)."""
    if status == "completed":
        return "ok" if conclusion == "success" else (conclusion or "결론 없음")
    age = int((now - started).total_seconds() // 60)
    return "active" if age <= ACTIVE_MAX_MIN else f"{status or '상태 없음'} {age // 60}시간째"


def build_stuck_alert(now, exp, bad):
    """예정 뒤 실행은 있는데 전부 끝까지 못 간 경우의 문구. bad = [(시각, 까닭)]."""
    dl = rescue_deadline(exp)
    lines = [f"⚠️ [US] 예정 {exp:%m-%d %H:%M} UTC 뒤 collect-us-data 실행 {len(bad)}개가 모두 끝까지 가지 못함 — "
             + " · ".join(f"{t:%m-%d %H:%M} {why}" for t, why in bad),
             "실행 안의 실패 알림이 이미 왔으면 같은 일이다. 안 왔으면 알림 스텝까지 못 간 것이니 Actions 로그를 본다."]
    if dl and now < dl:
        lines.append(f"{dl:%H:%M} UTC(미국 동부 09:00) 전에 수동 실행하면 그 세션의 옵션·추정치 스냅샷을 살린다.")
    return "\n".join(lines)


def rescue_deadline(exp):
    """그 회차가 받을 세션을 수동 실행으로 살릴 수 있는 마지막 시각(UTC) — 예정일의 미국 동부 ROLLOVER_ET_H 시. 시간대 자료가 없으면 None."""
    try:
        from zoneinfo import ZoneInfo
        et = dt.datetime(exp.year, exp.month, exp.day, ROLLOVER_ET_H, 0, tzinfo=ZoneInfo("America/New_York"))
        return et.astimezone(UTC)
    except Exception:
        return None


def build_alert(now, exp, last_run):
    kst = exp + dt.timedelta(hours=9)
    lines = [f"⚠️ [US] 외부 크론 무응답 의심 — 예정 {exp:%m-%d %H:%M} UTC(한국 {kst:%m-%d %H:%M}) 뒤로 collect-us-data 실행이 없다.",
             f"확인 {now:%m-%d %H:%M} UTC · 마지막 실행 " + (f"{last_run:%m-%d %H:%M} UTC" if last_run else "없음(최근 목록)")]
    dl = rescue_deadline(exp)
    if dl is None:
        lines.append("Actions 탭에서 collect-us-data 를 수동 실행. 미국 동부 09:00 전이면 그 세션의 옵션·추정치 스냅샷을 살린다.")
    elif now < dl:
        left = int((dl - now).total_seconds() // 60)
        lines.append(f"지금 Actions 탭에서 수동 실행하면 그 세션의 옵션·추정치 스냅샷을 살린다 — 한계 {dl:%H:%M} UTC(미국 동부 09:00), 남은 시간 {left // 60}시간 {left % 60}분.")
    else:
        lines.append(f"스냅샷 한계({dl:%m-%d %H:%M} UTC = 미국 동부 09:00)는 지났다 — 그 세션의 옵션·추정치는 복구할 수 없고, 시세·점수는 다음 실행이 보충한다.")
    lines.append("먼저 cron-job.org 잡 History 의 응답 코드를 본다(401·403 = 토큰). 절차: US_PROJECT_KNOWLEDGE.md §7 '외부 크론'")
    return "\n".join(lines)


def parse_time(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def run_time(x):
    """실행 한 건이 마지막으로 돌기 시작한 시각 — 만든 시각(created_at)과 다시 시작한 시각(run_started_at) 중 늦은 쪽. 둘 다 없으면 None.
    Actions 탭의 'Re-run' 은 새 실행을 만들지 않고 created_at 은 그대로 둔 채 run_started_at 만 바꾼다(GitHub API 문서 기준 — 직접 재 보지는 않았다).
    지난 실행을 다시 돌려 메운 경우도 그 회차의 실행으로 세려는 것이다."""
    ts = [parse_time(x[k]) for k in ("created_at", "run_started_at") if x.get(k)]
    return max(ts) if ts else None


def fetch_runs():
    """collect-data.yml 최근 실행들의 [(시각(UTC, run_time), status, conclusion)] — GitHub REST API(읽기 전용)."""
    repo = os.environ["GITHUB_REPOSITORY"]
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs?per_page={RUNS_PER_PAGE}",
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "us-cron-watch"})
    token = os.environ.get("GH_TOKEN", "").strip()
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        runs = json.loads(r.read().decode("utf-8")).get("workflow_runs", [])
    return [(t, x.get("status"), x.get("conclusion")) for x in runs if (t := run_time(x)) is not None]


def send(msg):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("⏭ 텔레그램 키 없음 — 콘솔 출력만.")
        return False
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": msg, "disable_web_page_preview": "true"}).encode("utf-8")
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=15) as r:
            ok = r.status == 200
    except Exception as e:   # 주소에 토큰이 들어 있어 예외 문구는 찍지 않는다
        print(f"전송 실패: {type(e).__name__}")
        return False
    print("전송:", "OK" if ok else "실패")
    return ok


def main():
    ap = argparse.ArgumentParser(description="외부 크론 무응답 감시(조회 전용)")
    ap.add_argument("--dry-run", action="store_true", help="판정만 찍고 알림은 보내지 않는다")
    ap.add_argument("--self-test", action="store_true", help="오프라인 검증")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    dry = a.dry_run or os.environ.get("WATCH_DRY_RUN", "").strip() == "1"
    now = dt.datetime.now(UTC)
    try:
        runs = fetch_runs()
    except Exception as e:
        print(f"::error::❌ 실행 목록을 읽지 못했다({type(e).__name__}: {e}) — 판정 불가")
        if not dry:
            send(f"⚠️ [US] 외부 크론 감시가 실행 목록을 읽지 못했다({type(e).__name__}) — 판정 불가. Actions 탭의 watch-external-cron 로그 확인")
        return 1
    times = [t for t, _, _ in runs]
    exp, seen = judge(now, times)
    print(f"지금 {now:%Y-%m-%d %H:%M} UTC · 예정 {exp:%Y-%m-%d %H:%M} UTC · 그 뒤 실행 {len(seen)}개"
          + (f"(첫 실행 {seen[0]:%m-%d %H:%M:%S})" if seen else "") + f" · 읽은 실행 {len(times)}개")
    states = sorted((t, run_state(now, t, s, c)) for t, s, c in runs if t in seen)
    if any(w in ("ok", "active") for _, w in states):
        print("✅ 외부 크론 정상 — 예정 시각 뒤에 실행이 있다.")
        return 0
    msg = build_stuck_alert(now, exp, states) if seen else build_alert(now, exp, max(times) if times else None)
    print(msg)
    if dry:
        print("(dry-run — 알림을 보내지 않았다)")
        return 0
    send(msg)
    print("::error::❌ " + ("예정 시각 뒤의 collect-us-data 실행이 끝까지 가지 못했다" if seen else "외부 크론 무응답 의심 — 예정 시각 뒤에 collect-us-data 실행이 없다"))
    return 1


def self_test():
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= bool(cond)

    def t(s):
        return parse_time(s)

    print("== self-test (오프라인) ==")
    # 2026-12-15 = 화, 12-19 = 토, 12-20 = 일, 12-21 = 월, 12-22 = 화
    check("예정 시각: 화 09:17 확인 → 같은 날 08:17", last_expected(t("2026-12-15T09:17:00Z")) == t("2026-12-15T08:17:00Z"))
    check(f"예정 시각: 예정 뒤 {GRACE_MIN}분이 안 지났으면 앞 회차(화 08:30 → 지난 토 08:17)",
          last_expected(t("2026-12-15T08:30:00Z")) == t("2026-12-12T08:17:00Z"))
    check("예정 시각: 경계(예정 + 유예 정각)는 그 회차", last_expected(t("2026-12-15T08:47:00Z")) == t("2026-12-15T08:17:00Z"))
    check("예정 시각: 일·월은 예정 없음 → 토요일 회차", last_expected(t("2026-12-20T12:00:00Z")) == t("2026-12-19T08:17:00Z")
          and last_expected(t("2026-12-21T23:00:00Z")) == t("2026-12-19T08:17:00Z"))
    check("예정 시각: 감시가 하루 늦게 와도(수 07:00) 그 시점의 최근 회차(화)를 본다",
          last_expected(t("2026-12-16T07:00:00Z")) == t("2026-12-15T08:17:00Z"))

    runs = [t("2026-12-15T08:17:09Z"), t("2026-12-12T08:17:08Z"), t("2026-12-12T02:17:08Z")]   # 실측 실행 생성 시각
    exp, seen = judge(t("2026-12-15T09:17:00Z"), runs)
    check("정상: 예정 9초 뒤 실행이 있으면 통과", seen == [t("2026-12-15T08:17:09Z")])
    exp, seen = judge(t("2026-12-16T09:17:00Z"), runs)
    check("무응답: 수요일 예정 뒤 실행이 없으면 빈 목록(전날 실행은 세지 않는다)", exp == t("2026-12-16T08:17:00Z") and seen == [])
    exp, seen = judge(t("2026-12-16T11:17:00Z"), runs + [t("2026-12-16T10:02:00Z")])
    check("수동 실행으로 메웠으면 다음 감시는 통과", len(seen) == 1)
    exp, seen = judge(t("2026-12-16T09:17:00Z"), runs + [t("2026-12-16T08:13:30Z")])
    check(f"예정 {EARLY_MIN}분 안쪽으로 이른 실행은 그 회차로 본다", len(seen) == 1)
    exp, seen = judge(t("2026-12-16T09:17:00Z"), runs + [t("2026-12-16T05:00:00Z")])
    check("예정 몇 시간 전의 수동 실행은 그 회차가 아니다", seen == [])
    exp, seen = judge(t("2026-12-16T09:17:00Z"), [])
    check("실행 목록이 비어도 무응답으로 판정", seen == [])

    check("실행 시각: 다시 실행(Re-run)한 지난 실행은 다시 시작한 시각으로 센다 · 시각이 없으면 None",
          run_time({"created_at": "2026-12-15T08:17:09Z", "run_started_at": "2026-12-16T10:02:00Z"}) == t("2026-12-16T10:02:00Z")
          and run_time({"created_at": "2026-12-15T08:17:09Z"}) == t("2026-12-15T08:17:09Z") and run_time({}) is None)
    dl = rescue_deadline(t("2026-12-16T08:17:00Z"))
    if dl is None:
        print("  (시간대 자료 없음 — 한계 시각 검사 생략)")
    else:
        check("스냅샷 한계: 겨울 미국 동부 09:00 = 14:00 UTC · 여름 = 13:00 UTC",
              dl == t("2026-12-16T14:00:00Z") and rescue_deadline(t("2026-07-14T08:17:00Z")) == t("2026-07-14T13:00:00Z"))
        m = build_alert(t("2026-12-16T09:17:00Z"), t("2026-12-16T08:17:00Z"), t("2026-12-15T08:17:09Z"))
        check("알림: 한계 전이면 남은 시간(4시간 43분)과 수동 실행 안내", "남은 시간 4시간 43분" in m and "수동 실행" in m and "12-16 17:17" in m)
        m = build_alert(t("2026-12-17T03:00:00Z"), t("2026-12-16T08:17:00Z"), t("2026-12-15T08:17:09Z"))
        check("알림: 한계가 지났으면 '복구할 수 없다'고 적는다", "복구할 수 없고" in m and "남은 시간" not in m)
    m = build_alert(t("2026-12-16T09:17:00Z"), t("2026-12-16T08:17:00Z"), None)
    check("알림: 마지막 실행이 없어도 문구가 만들어진다", "마지막 실행 없음" in m)
    print("✅ self-test 통과" if ok else "❌ self-test 실패")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
