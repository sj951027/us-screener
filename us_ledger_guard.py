# -*- coding: utf-8 -*-
"""us_ledger_guard.py — 공시 원장(us_events.db)만 직전본으로 되돌리는 안전장치(v55). 네트워크 0.

왜: 무결성 게이트(us_integrity.py)는 폴더의 DB 하나만 깨져도 정본 업로드 전체를 막는다. 관측 전용인 원장 때문에
  그날의 시세 · 옵션 · 추정치(뒤의 둘은 소급 불가)를 잃지 않게, 게이트 앞에서 원장 파일만 되돌린다.
원칙: ① 멀쩡하면 손대지 않는다 — 수집 스텝이 실패했어도 목록은 먼저 커밋돼 있다 ② 되돌릴 사본이 온전한 것을 확인하기 전에는 지금 파일을 지우지 않는다
  ③ 되돌렸거나 되돌리지 못했으면 반드시 알린다(SOFT_FAIL_LEDGER).

사용(워크플로):
    python us_ledger_guard.py save  <사본 경로>                               # 수집 직전. 실패하면 종료 코드 1 → 수집기를 부르지 않는다
    python us_ledger_guard.py check <사본 경로> <실행 전 행수 JSON> <직전 정본 tar>   # 무결성 게이트 직전. 종료 코드 0
환경: US_DATA_DIR · GITHUB_ENV
"""
import json
import os
import shutil
import sqlite3
import sys
import tarfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("US_DATA_DIR", "").strip() or (HERE / ".." / "us-screener-data"))
NAME = "us_events.db"
MEMBER = f"us-screener-data/{NAME}"      # 정본 tar 안의 자리


def broken(path, before):
    """게이트가 막을 이유 → 문구 | None: 파일이 없음 · 손상 · 덧붙이기 전용 표의 행이 실행 전보다 적음."""
    if not path.exists():
        return "파일 없음"
    try:
        con = sqlite3.connect(path)      # 읽기 · 쓰기로 연다 — 강제 종료로 남은 저널을 여기서 되감는다(읽기 전용으로는 못 되감는다)
        try:
            r = con.execute("PRAGMA quick_check(1)").fetchone()[0]
            if r != "ok":
                return f"손상: {r}"
            for key, n in before.items():
                got = con.execute(f"SELECT COUNT(*) FROM {key.split(':', 1)[1]}").fetchone()[0]
                if got < n:
                    return f"행 감소: {key.split(':', 1)[1]} {n:,} → {got:,}"
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"손상: {e}"
    return None


def audit(path):
    """수집기의 자체 검사(표 정의 · 잠금 · 실행 기록과 행수) → 문구 | None. 게이트는 보지 않는 것까지 본다."""
    try:
        import us_event_ledger_collector as L
        return None if L.verify(path.parent) else "수집기 자체 검사(--verify)에 걸림"
    except Exception as e:
        return f"수집기 자체 검사 실패: {type(e).__name__}: {e}"


def put(src, dst):
    """옆에 다 쓴 뒤 바꿔치기 — 중간에 멈춰도 dst 는 옛것 아니면 새것이다."""
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def tidy(db, tails=("-journal", "-wal", "-shm")):
    for t in tails:
        db.with_name(NAME + t).unlink(missing_ok=True)


def alarm(msg, did):
    """did = 실패 알림에 그대로 찍히는 짧은 말 — 수집기의 가벼운 실패와 원장을 되돌린 일을 알림에서 가른다."""
    print(f"::error::❌ 공시원장: {' '.join(str(msg).split())[:500]}")
    p = os.environ.get("GITHUB_ENV", "").strip()
    if p:
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"SOFT_FAIL_LEDGER=1\nLEDGER_GUARD={did}\n")


def save(prev):
    db = DATA_DIR / NAME
    if not db.exists():
        print("공시원장: 아직 파일 없음 — 남길 직전본 없음")
        return 0
    prev.parent.mkdir(parents=True, exist_ok=True)
    put(db, prev)
    why = broken(prev, {})
    if why:
        prev.unlink(missing_ok=True)
        alarm(f"직전본을 남기지 못함({why}) — 이번 실행은 원장을 수집하지 않음", "직전본 저장 실패")
        return 1
    print(f"공시원장: 직전본 {prev.stat().st_size:,}바이트를 남김")
    return 0


def check(prev, before_json, prev_tar):
    db = DATA_DIR / NAME
    try:
        before = {k: n for k, n in json.loads(before_json.read_text(encoding="utf-8")).items() if k.startswith(NAME + ":")}
    except (OSError, ValueError):
        before = {}
    if not db.exists() and not before and not prev.exists():
        print("공시원장: 파일 없음(아직 한 번도 성공하지 않음)")
        return 0
    why = broken(db, before)
    fatal = why is not None               # 그대로 두면 게이트가 정본 업로드를 막는다
    why = why or audit(db)
    if not why:
        tidy(db)                          # 강제 종료가 남긴 빈 저널 — 되감을 것은 broken() 이 이미 되감았다. 정본 tar 에 섞이지 않게 치운다
        return 0

    good = prev if prev.exists() and not broken(prev, before) else None
    if not good and before and prev_tar.exists():      # 사본이 없거나 깨졌으면 이번 실행이 처음에 내려받은 정본에서 꺼낸다
        try:
            out = prev.with_name("from_tar.db")
            out.parent.mkdir(parents=True, exist_ok=True)
            with tarfile.open(prev_tar) as t, open(out, "wb") as fh:
                shutil.copyfileobj(t.extractfile(MEMBER), fh)
            good = out if not broken(out, before) else None
        except (OSError, KeyError, tarfile.TarError) as e:
            print(f"공시원장: 직전 정본에서 꺼내지 못함({type(e).__name__}: {e})")

    size = db.stat().st_size if db.exists() else 0
    if good:
        tidy(db)                          # 버릴 파일의 저널이 새 파일에 붙지 않게
        put(good, db)
        again = audit(db)
        alarm(f"{why}({size:,}바이트) → 직전본으로 되돌림. " + (f"직전본도 검사에 걸림({again}) — 원장 수집이 멈춘 상태다. 사람이 봐야 한다" if again else "이번에 본 공시는 다음 실행이 더 늦은 시각으로 다시 넣는다"), "직전본도 이상-확인 필요" if again else "직전본으로 되돌림")
    elif not before:                      # 정본에 원장이 없던 첫 도입 — 버려도 잃는 기록이 없다
        tidy(db, ("", "-journal", "-wal", "-shm"))
        alarm(f"{why}({size:,}바이트) — 첫 파일이라 버림. 다음 실행이 기준선부터 다시 만든다", "첫 파일 버림")
    else:
        alarm(f"{why} — 되돌릴 온전한 직전본이 없어 그대로 둠" + (". 무결성 게이트가 정본 업로드를 막는다" if fatal else ". 파일과 행수는 온전해 업로드는 이어진다"), "되돌리지 못함-확인 필요")
    return 0


def main(argv):
    if len(argv) == 2 and argv[0] == "save":
        return save(Path(argv[1]))
    if len(argv) == 4 and argv[0] == "check":
        return check(*map(Path, argv[1:]))
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
