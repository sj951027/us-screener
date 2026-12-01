# -*- coding: utf-8 -*-
"""Claude Code Stop 훅 — 연구 문서·패치노트를 고쳤는데 지식문서가 그보다 오래됐으면 답을 마치기 전에 한 번 막는다.
판정(커밋 안 한 파일만 본다 — 커밋이 끝나면 조용하다):
  트리거 파일 = research/ 의 RESEARCH_·VERDICT_·PREREGISTER_ 문서와 patch_note/*.md 중 수정·신규인 것.
  그중 가장 최근 수정 시각이 US_PROJECT_KNOWLEDGE.md 보다 늦으면 → 막고 갱신을 요구.
  같은 조건에서 가장 최근 인계 문서(research/HANDOFF_*.md)도 더 오래됐으면 그 사실을 같이 알린다(인계 문서는 세션을 끝낼 때 쓰는 것이라 막는 조건은 아니다).
같은 답변에서 이미 한 번 막았으면(stop_hook_active) 다시 막지 않는다. 훅 자체가 실패하면 아무것도 막지 않는다."""
import fnmatch
import glob
import json
import os
import subprocess
import sys

ROOT = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KNOWLEDGE = "US_PROJECT_KNOWLEDGE.md"
TRIGGERS = ["research/RESEARCH_*.md", "research/VERDICT_*.md", "research/PREREGISTER_*.md", "patch_note/v*.md"]
SLACK_SEC = 2      # 같은 작업에서 거의 동시에 쓴 파일은 '갱신됨'으로 본다


def mtime(rel):
    try:
        return os.path.getmtime(os.path.join(ROOT, rel))
    except OSError:
        return 0.0


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        payload = {}
    if payload.get("stop_hook_active"):
        return
    r = subprocess.run(["git", "-c", "core.quotepath=false", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=15)
    if r.returncode != 0:
        return
    changed = [ln[3:].strip().strip('"').split(" -> ")[-1] for ln in r.stdout.splitlines() if ln.strip()]
    trig = [f for f in changed if any(fnmatch.fnmatch(f, p) for p in TRIGGERS)]
    if not trig:
        return
    newest = max(trig, key=mtime)
    t = mtime(newest)
    if mtime(KNOWLEDGE) + SLACK_SEC >= t:
        return
    hand = sorted(glob.glob(os.path.join(ROOT, "research", "HANDOFF_*.md")))
    hand_rel = "research/" + os.path.basename(hand[-1]) if hand else None
    reason = (f"연구 문서·패치노트가 지식문서보다 나중에 바뀌었다(가장 최근: {newest}, 해당 {len(trig)}개). "
              f"답을 마치기 전에 {KNOWLEDGE} 의 해당 구역(§4 모델 상태 · §5 결정 로그 · 필요하면 §3·§6·§7)에 이번 변경을 반영하라. "
              "반영할 내용이 정말 없으면(오타 수정 등) 그 이유를 사용자에게 한 줄로 말하고 마쳐도 된다. ")
    if hand_rel is None or mtime(hand_rel) + SLACK_SEC < t:
        reason += (f"인계 문서({hand_rel or '없음'})도 이 변경보다 오래됐다 — 사용자가 세션을 마무리하려는 상황이면 새 인계 문서(research/HANDOFF_<날짜>.md)를 쓰거나 기존 것을 고친다. ")
    reason += "갱신한 파일은 마지막 보고의 'git 커밋 필요' 목록에 넣는다."
    print(json.dumps({"decision": "block", "reason": reason}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
