# -*- coding: utf-8 -*-
"""실제 원장(정본 12-30 판의 us_events.db)의 사본에 2단계를 그대로 돌려 걸린 시간과 판정을 적는다 — SEC 요청 = 원장의 424B5 건수(28회).
사용: python p02_real_ledger.py <정본의 us_events.db> <버리는 작업 폴더>     환경변수 SEC_USER_AGENT 필수(값은 출력하지 않는다) → out_real_ledger.txt
유니버스 밖 회사까지 모두 받는다: 12개월 최대치(하루 28건)와 같은 건수라 '가장 바쁜 날'을 그대로 재는 셈이다. 재는 곳은 사용자 노트북(한국)이고 러너가 아니다."""
import hashlib
import json
import os
import shutil
import statistics as st
import sys
import time
from pathlib import Path

import patched

L, S, B = patched.use()


def show(src, db, say):
    """받은 뒤의 원장 → 문서별 판정 · 는 행 · 무결성."""
    n = lambda c: {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in L.APPEND_ONLY}
    a, b = L.open_ro(src), L.open_ro(db)
    say("")
    for acc, t, d, c, m in b.execute("SELECT e.accession_no, e.tickers, e.filing_date, s.content, r.meta FROM event_ledger e JOIN event_text s ON s.accession_no=e.accession_no AND s.kind='sensor' JOIN event_text r ON r.accession_no=e.accession_no AND r.kind='raw_snippet' ORDER BY 3,1"):
        v, m = json.loads(c), json.loads(m)
        say(f"  {d} {acc} {t.split(',')[0]:6s} {v['kind']:11s} {'확신  ' if v['sure'] else '불확실'} 앞 {m['head_bytes']:>7,}B{'(더 있음)' if m['more'] else ''} {m['chars']:,}자 | {v['evidence']}" + (f" · {v['doubt']}" if "doubt" in v else ""))
    old, now = n(a), n(b)
    a.close()
    b.close()
    OLD = patched.original(patched.COLLECTOR, "old_collector")
    say("")
    say(f"행이 는 표 { {t: now[t] - old[t] for t in now if now[t] != old[t]} } · 고치지 않은 수집기의 --verify {'통과' if OLD.verify(db.parent) else '실패!'}")
    say(f"원장 파일 {src.stat().st_size:,} → {db.stat().st_size:,}바이트")


def main():
    src, work = map(Path, sys.argv[1:3])
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not L.usable_agent(ua):
        sys.exit("SEC_USER_AGENT 가 없음 — 요청하지 않음")
    work.mkdir(parents=True, exist_ok=True)
    db, before = work / "us_events.db", hashlib.sha256(src.read_bytes()).hexdigest()
    shutil.copyfile(src, db)
    con, _ = L.open_ledger(db)
    run_id, session, settled = con.execute("SELECT run_id, session_date, settled_date FROM ledger_run ORDER BY run_id DESC LIMIT 1").fetchone()
    every = {L.norm_sym(x) for (t,) in con.execute("SELECT DISTINCT tickers FROM event_ledger WHERE event_type='OFFER'") for x in t.split(",")}
    took, real_head, real_snip = [], S.get_head, S.snippet

    def head(*a, **k):
        t0 = time.monotonic()
        try:
            return real_head(*a, **k)
        finally:
            took.append([time.monotonic() - t0, 0.0])

    def snip(b):
        t0 = time.monotonic()
        try:
            return real_snip(b)
        finally:
            took[-1][1] = time.monotonic() - t0
    S.get_head, S.snippet = head, snip
    x = S.run(con, L.Sec(ua), run_id, every, L.dt.date.fromisoformat(settled), L.utcnow)
    with open(S.HERE / "out_real_ledger.txt", "w", encoding="utf-8", newline="\n") as fh:
        def say(*a):
            print(*a)
            print(*a, file=fh)
        say(f"원장 {run_id}(세션 {session}) · 424B5 {len(took)}건 받음 · 결과 {x}")
        if took:
            g, c = [a for a, _ in took], [b for _, b in took]
            say(f"한 건 받기 중앙 {st.median(g):.2f}초 · 최대 {max(g):.2f}초(요청 간격 {L.REQ_GAP_S}초 대기 포함) · 글자 변환 중앙 {st.median(c):.2f}초 · 최대 {max(c):.2f}초")
            tot = [a + b for a, b in took]
            say(f"전체 {x['seconds']}초({len(took)}건) · 6건씩 이어 잰 묶음 {len(tot) - 5}개의 중앙 {st.median(sum(tot[i:i + 6]) for i in range(len(tot) - 5)):.1f}초 · 최대 {max(sum(tot[i:i + 6]) for i in range(len(tot) - 5)):.1f}초")
        show(src, db, say)
        say(f"원본 원장 해시 {'같음' if hashlib.sha256(src.read_bytes()).hexdigest() == before else '달라짐!'}")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
