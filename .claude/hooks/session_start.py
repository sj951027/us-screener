# -*- coding: utf-8 -*-
"""Claude Code SessionStart 훅 — 새 세션 맨 앞에 현재 상태를 넣어 준다(조회만, 아무것도 바꾸지 않는다).
넣는 것: 가장 최근 인계 문서 · 로컬/원격 차이와 커밋 안 한 파일 · 최근 collect-us-data 정기 실행 3건.
네트워크(git ls-remote · gh)가 안 되면 그 줄만 '확인 실패'로 적고 넘어간다. 출력은 훅 JSON(ASCII 이스케이프 — 콘솔 인코딩 무관)."""
import glob
import json
import os
import subprocess
import sys

ROOT = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORKFLOW = "collect-us-data"


def run(cmd, timeout=12):
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, r.stdout.strip()
    except Exception as e:      # 명령 없음 · 시간 초과 등
        return 1, f"{type(e).__name__}"


def main():
    lines = ["[us-screener 세션 시작 자동 점검 — .claude/hooks/session_start.py, 조회만]"]
    hand = sorted(glob.glob(os.path.join(ROOT, "research", "HANDOFF_*.md")))
    if hand:
        lines.append(f"- 가장 최근 인계 문서: research/{os.path.basename(hand[-1])} — 사용자가 다른 지시를 하지 않았으면 이것부터 읽고 시작한다.")
    else:
        lines.append("- 인계 문서(research/HANDOFF_*.md)가 없다.")

    rc, st = run(["git", "status", "-sb"])
    if rc == 0 and st:
        rows = st.splitlines()
        changed = rows[1:]
        lines.append(f"- 로컬 상태: {rows[0]} · 커밋 안 한 파일 {len(changed)}개" + (": " + ", ".join(r[3:] for r in changed[:12]) + (" …" if len(changed) > 12 else "") if changed else ""))
    else:
        lines.append("- 로컬 상태: 확인 실패")
    rc1, head = run(["git", "rev-parse", "HEAD"])
    rc2, remote = run(["git", "ls-remote", "origin", "refs/heads/main"])
    if rc1 == 0 and rc2 == 0 and remote:
        r = remote.split()[0]
        lines.append(f"- 원격 main {r[:7]} · 로컬 HEAD {head[:7]} → " + ("같다" if r == head else "다르다(안 올린 커밋이 있거나 Pull 이 필요하다 — 봇이 실행마다 docs/data 를 커밋한다)"))
    else:
        lines.append("- 원격 main: 확인 실패(네트워크)")

    rc, runs = run(["gh", "run", "list", "-w", WORKFLOW, "-L", "3", "--json", "event,status,conclusion,createdAt,headSha"], timeout=20)
    if rc == 0 and runs:
        try:
            for x in json.loads(runs):
                lines.append(f"- 정기 실행: {x['createdAt']} 시작 · {x['event']} · {x['status']}/{x.get('conclusion') or '-'} · 커밋 {x['headSha'][:7]}")
            lines.append("  (success 여도 데이터는 빌 수 있다 — 필요하면 로그의 '최신일 … 수집 N/M'·'score_daily 적재' 줄과 무결성 게이트 행수 표를 본다. 로그는 실행이 끝나야 읽힌다.)")
        except Exception:
            lines.append("- 정기 실행: 응답 해석 실패")
    else:
        lines.append("- 정기 실행: 확인 실패(gh)")
    lines.append("- 규칙: 커밋·푸시는 사용자(Pull 먼저). 고쳤다고 말하기 전에 원격 반영과 러너 로그를 확인한다.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(lines)}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)     # 훅이 세션을 막지 않는다
