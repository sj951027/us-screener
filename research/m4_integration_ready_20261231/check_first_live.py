# -*- coding: utf-8 -*-
"""오늘(2026-12-31) 17:17 정기 실행이 첫 live Form 4 를 제대로 받았는지 — 통합 패치를 적용해도 되는지 판정한다. 원장은 읽기만 한다.
사용: python check_first_live.py --download            정본 tar(약 640MB)를 임시 폴더에 받아 us_events.db 만 꺼내 본다(gh 필요)
      python check_first_live.py <us_events.db>        이미 받은 것을 본다
      python check_first_live.py --self-test           가짜 원장으로 이 점검 자체를 시험한다(네트워크 0)
종료 코드 0 = 적용 가능, 1 = 멈춤. 기준은 실행 결과를 보기 전에 정했다(REPORT.md §5)."""
import argparse
import contextlib
import io
import json
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
import us_event_ledger_collector as L          # noqa: E402

SESSION, BASELINE = "20261230", 4472           # 오늘 실행의 세션 · 12-30 첫 실행이 남긴 기준선 행수
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def look(path, session=SESSION, baseline=BASELINE):
    """→ 멈출 까닭 목록(비면 적용 가능)"""
    con, stop = L.open_ro(path), []

    def check(ok, text, must=True):
        print(f"  {'✅' if ok else '❌' if must else '⚠️'} {text}")
        if must and not ok:
            stop.append(text)
    one = lambda sql, *a: con.execute(sql, a).fetchone()
    try:
        runs = con.execute("SELECT run_id, session_date, status, settled_date, n_new, note FROM ledger_run ORDER BY run_id").fetchall()
        print(f"실행 {len(runs)}회: " + " · ".join(f"{r[0]}(세션 {r[1]}, {r[2]})" for r in runs[-4:]))
        mine = [r for r in runs[1:] if r[1] == session]          # 다시 돌린 실행까지 — live 행은 처음 본 실행에, 이어 받은 원문은 뒤 실행에 달린다
        check(bool(mine), f"{session} 세션의 실행이 원장에 있다(첫 실행은 기준선이라 뺀다)")
        if stop:
            return stop
        run, _, status, settled, _, note = mine[-1]
        ids, marks = [r[0] for r in mine], ",".join("?" * len(mine))
        for r in mine:
            print(f"  {r[0]} 새 행 {r[4]}")
        check(status == "ok", f"목록 상태 {status}(ok 여야 한다) · 확정일 {settled}")
        note = json.loads(note or "{}")
        odd = {k: note[k] for k in ("warnings", "bad_rows", "unread_known") if note.get(k)}
        check(not odd, f"수집기가 적어 둔 이상 {odd or '없음'}", must=False)
        n, = one("SELECT COUNT(*) FROM event_ledger WHERE run_id=?", runs[0][0])
        check(n == baseline, f"첫 실행의 기준선 {n:,}행이 그대로다(기대 {baseline:,})")
        modes = dict(con.execute(f"SELECT seen_mode, COUNT(*) FROM event_ledger WHERE run_id IN ({marks}) AND event_type IN ('F4','F5') GROUP BY 1", ids))
        check(modes.get("live", 0) > 0, f"첫 live Form 4 · 5 행 {modes.get('live', 0):,}개(이 세션 {modes})")
        steps = {r: (d, left, f, json.loads(n or "{}")) for r, d, left, f, n in con.execute(f"SELECT run_id, done, left_cnt, failed, note FROM ledger_run_step WHERE step='form4_xml' AND run_id IN ({marks})", ids)}
        check(run in steps, "원문 단계의 기록이 있다")
        if run in steps:
            for r, (d, left, f, x) in steps.items():
                print(f"  {r} 원문: 받음 {d} · 남음 {left} · 포기 {f} · {x}")
            done, (last, left, failed, x) = sum(s[0] for s in steps.values()), steps[run]
            lost, retry = x.get("parse_fail", 0) + x.get("bad", 0), x.get("retry", 0)
            tried = last + lost + retry
            check(done > 0, f"원문을 받았다({done:,}건)")
            check(x.get("stop") != "blocked", "SEC 가 요청을 막지 않았다")
            check(lost < L.PARSE_FAIL_N and lost <= L.PARSE_FAIL_FRAC * max(last + lost, 1), f"해석 실패 · 거절 {lost}건(5건 미만이고 1% 이하)")
            check(retry <= 0.1 * tried, f"시간 초과 · 서버 오류로 못 받은 원문 {retry}건(시도 {tried:,}건의 10% 이하)")
            check(left == 0, f"대기열에 남은 원문 {left}건(남았으면 다음 실행이 잇는다)", must=False)
            n, = one(f"SELECT COUNT(*) FROM form4_filing WHERE run_id IN ({marks})", *ids)
            check(n == done, f"저장된 Form 4 상세 {n:,}건 = 받은 수 {done:,}")
        n, = one("SELECT COUNT(DISTINCT accession_no) FROM event_ledger e WHERE event_type IN ('F4','F5') AND seen_mode IN ('live','lagged') "
                 "AND NOT EXISTS (SELECT 1 FROM form4_filing f WHERE f.accession_no=e.accession_no) AND NOT EXISTS (SELECT 1 FROM fetch_queue q WHERE q.accession_no=e.accession_no)")
        check(n == 0, f"상세도 대기열도 없는 live Form 4 {n}건(0 이어야 한다)")
        n, = one("SELECT COUNT(*) FROM form4_filing f WHERE NOT EXISTS (SELECT 1 FROM event_ledger e WHERE e.accession_no=f.accession_no AND e.cik=f.issuer_cik)")
        check(n == 0, f"발행사 CIK 가 목록과 다른 상세 {n}건", must=False)
        a, b, c = one("SELECT COUNT(*), SUM(aff10b5one IS NOT NULL), SUM(aff10b5one=1) FROM form4_filing")
        d, e = one("SELECT COUNT(*), SUM(coalesce(officer_title,'')<>'') FROM form4_owner WHERE is_officer=1")
        f, g = one("SELECT COUNT(*), SUM(price IS NOT NULL) FROM form4_tx")
        print(f"  참고: 10b5-1 칸이 있는 공시 {b or 0}/{a}(표시 {c or 0}) · 직함이 있는 임원 {e or 0}/{d} · 단가가 있는 P · S 거래 {g or 0}/{f}")
        n, m = one("SELECT COUNT(*), SUM(coalesce(report_date,'')='') FROM event_ledger WHERE event_type='LATE'")
        check(not m, f"NT {n}건 중 대상 기간이 빈 것 {m or 0}", must=False)
        n, m = one("SELECT COUNT(*), SUM(coalesce(item_codes,'')='') FROM event_ledger WHERE event_type='8K'")
        check(not m, f"8-K {n:,}건 중 항목 번호가 빈 것 {m or 0}", must=False)
        check(L.schema_of(con) == L.expected_schema() and con.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok", "표 정의 · 잠금 · 파일이 온전하다")
        bad = L.audit(con)
        check(not bad, f"수집기의 무결성 검사 {'정상' if not bad else ' · '.join(bad)}")
        return stop
    finally:
        con.close()


def verdict(stop):
    print("\n판정: " + ("적용해도 된다 — REPORT.md §5 의 3단계로" if not stop else f"멈춤({len(stop)}건) — 적용하지 않는다: " + " / ".join(stop)))
    return 1 if stop else 0


def download(td):
    print("정본 tar 를 받는 중(약 640MB, 몇 분 걸린다) …", flush=True)
    r = subprocess.run(["gh", "release", "download", "data-store", "--repo", "sj951027/us-screener", "--pattern", "us-data.tar.gz", "--dir", td])
    if r.returncode:
        sys.exit("정본을 내려받지 못함")
    with tarfile.open(Path(td) / "us-data.tar.gz") as t:
        for m in t:
            if m.isfile() and Path(m.name).name == "us_events.db":
                (Path(td) / "us_events.db").write_bytes(t.extractfile(m).read())
                return Path(td) / "us_events.db"
    sys.exit("정본에 us_events.db 가 없음")


def self_test():
    """멈춤 조건마다 그 까닭으로 멈추는지 본다."""
    sys.path.insert(0, str(ROOT / "research"))
    import test_event_ledger_20261229 as E

    def judge(w, session="20261228", baseline=6):
        with contextlib.redirect_stdout(io.StringIO()):
            return look(w.dir / "us_events.db", session, baseline)

    def world(n4=20, broken=0, fault=None, again=False, sql=()):
        w = E.started()                             # 기준선 6행
        w.day(E.MON, n4=n4)
        for i in range(broken):
            w.file(1, f"0000000077-26-{i:06d}", "4", E.MON, xml=b"<x>")
        if fault:
            w.faults["xml"] = fault
        w.run(E.TUE_RUN)
        if again:                                   # 같은 세션을 다시 돌린다(SEC 는 이제 멀쩡하다)
            w.faults.clear()
            w.run("2026-12-29 09:00", "2026-12-29 03:01")
        if sql:                                     # 잠금을 풀고 망가뜨린 뒤 다시 잠근다
            c = sqlite3.connect(w.dir / "us_events.db")
            locks = c.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'").fetchall()
            for name, _ in locks:
                c.execute(f"DROP TRIGGER {name}")
            for s in sql:
                c.execute(s)
            for _, s in locks:
                c.execute(s)
            c.commit()
            c.close()
        return w
    good = world()
    unlocked = world()
    c = sqlite3.connect(unlocked.dir / "us_events.db")
    c.execute("DROP TRIGGER event_ledger_no_delete")
    c.commit()
    c.close()
    one = "(SELECT MIN(accession_no) FROM form4_filing)"
    last = "(SELECT MAX(run_id) FROM ledger_run)"
    cases = [("정상", judge(good), None), ("정상인데 다시 돌림", judge(world(again=True)), None), ("막힌 뒤 다시 돌려 받음", judge(world(fault=403, again=True)), None),
             ("첫 실행만 있음", judge(E.started()), "세션의 실행이 원장에 있다"), ("다른 세션", judge(good, "20261229"), "세션의 실행이 원장에 있다"), ("기준선 행수가 다름", judge(good, baseline=7), "기준선"),
             ("SEC 가 막음", judge(world(fault=403)), "막지 않았다"), ("원문 5건이 깨짐", judge(world(broken=5)), "해석 실패"), ("첫 건 뒤로 모두 503", judge(world(fault=[None] + [503] * 100)), "서버 오류"), ("하나도 못 받음", judge(world(fault=503)), "원문을 받았다"),
             ("Form 4 가 없는 날", judge(world(n4=0)), "목록 상태"), ("live 행이 없음", judge(world(sql=["UPDATE event_ledger SET seen_mode='lagged' WHERE seen_mode='live'"])), "첫 live Form 4"),
             ("상세가 사라짐", judge(world(sql=[f"DELETE FROM form4_{t} WHERE accession_no={one}" for t in ("tx", "owner")] + [f"DELETE FROM form4_filing WHERE accession_no={one}"])), "저장된 Form 4 상세"),
             ("상세도 대기열도 없음", judge(world(fault=[None] * 19 + [503] * 2, sql=["DELETE FROM fetch_queue"])), "상세도 대기열도 없는"), ("원문 단계의 기록이 없음", judge(world(sql=[f"DELETE FROM ledger_run_step WHERE run_id={last}"])), "단계의 기록"),
             ("잠금이 풀림", judge(unlocked), "표 정의"), ("행이 지워짐", judge(world(sql=["DELETE FROM event_ledger WHERE seen_mode='baseline' AND accession_no=(SELECT MIN(accession_no) FROM event_ledger)"])), "무결성 검사")]
    ok = True
    for name, got, want in cases:
        fine = not got if want is None else any(want in x for x in got)
        ok &= fine
        print(f"  {'OK  ' if fine else 'FAIL'} {name} → {'적용 가능' if not got else '멈춤: ' + ' / '.join(got)}")
    print(f"점검 시험 {len(cases)}개 {'통과' if ok else '실패'}")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="첫 live Form 4 확인")
    ap.add_argument("ledger", nargs="?")
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--session", default=SESSION)
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.download:
        with tempfile.TemporaryDirectory(prefix="live_") as td:
            return verdict(look(download(td), a.session))
    if not a.ledger:
        ap.error("us_events.db 의 경로나 --download 가 필요하다")
    return verdict(look(a.ledger, a.session))


if __name__ == "__main__":
    sys.exit(main())
