"""
verify_v40_name_filter_20261222.py — v40(이슈 #16 A) 오프라인 확인: 수집기의 새 이름 필터와 시세 구멍 등록을 정본 사본에 돌린 전후 대조.

네트워크 0 · 정본 무수정(us_ohlcv.db 를 임시 폴더에 복사해 그 사본에만 쓴다 · us_seed.db 는 읽기만).
보는 것:
  A. 상장 목록 전 날짜에서 종전 필터(부분 문자열) 대비 '새로 빠지는 종목 0' · 되살아나는 종목 목록(최신일).
  B. 수집기의 load_symbols() 전후 — 수집 대상 수, us_rotate_collector 도 같은 목록인지.
  C. 시세 구멍 등록(register_gaps) — 새 유니버스로 돌렸을 때 큐에 들어가는 종목, 기존 표 0-diff.
     종전 유니버스로 돌리면 몇 종목인지도 본다(필터와 무관하게 새로 생기는 동작이라).
  D. 되살아나는 종목이 지금 점수 유니버스·순위에 주는 영향은 오프라인으로 잴 수 없다(2026-07-10 뒤 시세가 없다) — 가격·거래대금 기준 통과 수만 센다.

사용:  python research/verify_v40_name_filter_20261222.py --data <us_seed.db · us_ohlcv.db 가 있는 폴더>
"""
import argparse
import hashlib
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import us_ohlcv_collector as oc  # noqa: E402
import us_rotate_collector as rc  # noqa: E402

BAD_OLD = ("WARRANT", " UNIT", "UNITS", " RIGHT", "RIGHTS")
OLD_TABLES = ["daily_ohlcv", "score_daily", "event_checked", "cliff_checked", "backfill_done"]
WIN, PRICE_MIN, AMT_MIN = 20, 5.0, 1e6


def excluded_old(name):
    n = (name or "").upper()
    return any(b in n for b in BAD_OLD)


def ysym(s):
    return s.replace(".", "-").replace("$", "-P")


def digest(con, table):
    cols = con.execute(f"PRAGMA table_info({table})").fetchall()
    pk = [r[1] for r in sorted(cols, key=lambda r: r[5]) if r[5]] or [r[1] for r in cols]
    h, n = hashlib.sha256(), 0
    for row in con.execute(f"SELECT * FROM {table} ORDER BY {', '.join(pk)}"):
        h.update(repr(row).encode())
        n += 1
    return n, h.hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    data = Path(a.data)
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= bool(cond)

    seed = sqlite3.connect(f"file:{(data / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    print("== A. 상장 목록 전 날짜 대조 ==")
    dates = [d for (d,) in seed.execute("SELECT DISTINCT date FROM listing_daily ORDER BY date")]
    newly, revived_days = [], 0
    for d in dates:
        for s, n in seed.execute("SELECT symbol, name FROM listing_daily WHERE date=? AND (etf IS NULL OR etf!='Y')", (d,)):
            o, w = excluded_old(n), oc.name_excluded(n)
            if w and not o:
                newly.append((d, s, n))
            revived_days += (o and not w)
    last = dates[-1]
    rows = seed.execute("SELECT symbol, name FROM listing_daily WHERE date=? AND (etf IS NULL OR etf!='Y')", (last,)).fetchall()
    revived = sorted(s for s, n in rows if excluded_old(n) and not oc.name_excluded(n))
    n_old_ex, n_new_ex = sum(excluded_old(n) for _, n in rows), sum(oc.name_excluded(n) for _, n in rows)
    check(f"{len(dates)}일({dates[0]}~{last}) 전부에서 새로 빠지는 종목 0", newly == [])
    print(f"  최신일 비ETF {len(rows):,} · 제외 {n_old_ex} → {n_new_ex} · 되살아남 {len(revived)}: {' '.join(revived)}")
    pref = sorted(s for s, n in rows if excluded_old(n) and oc.name_excluded(n) and oc._RE_PREF.search((n or "").upper())
                  and oc._RE_UNIT_EQUITY.search((n or "").upper()) and not oc._RE_UNIT_BUNDLE.search((n or "").upper()))
    print(f"  지분 꼴이지만 우선 지분이라 계속 빼는 것 {len(pref)}: {' '.join(pref)}")
    check("`$` 심볼은 하나도 되살아나지 않는다", not any("$" in s for s in revived))

    print("== B. 수집기의 load_symbols() ==")
    old_syms = sorted({ysym(s) for s, n in rows if not excluded_old(n) and s.isascii()})
    oc.SEED_DB = rc.SEED_DB = data / "us_seed.db"
    new_syms = oc.load_symbols()
    added, removed = sorted(set(new_syms) - set(old_syms)), sorted(set(old_syms) - set(new_syms))
    check(f"수집 대상 {len(old_syms):,} → {len(new_syms):,} (+{len(added)} · −{len(removed)}) · 추가분 = 되살아나는 종목", removed == [] and added == sorted(ysym(s) for s in revived))
    check("us_rotate_collector.load_symbols() 가 같은 목록", rc.load_symbols() == new_syms)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "us_ohlcv.db"
        shutil.copyfile(data / "us_ohlcv.db", db)
        con = sqlite3.connect(db)
        for d in oc.DDL:
            con.execute(d)
        print("== C. 시세 구멍 등록 ==")
        before = {t: digest(con, t) for t in OLD_TABLES}
        q0 = con.execute("SELECT COUNT(*) FROM adjust_queue").fetchone()[0]
        con.execute("SAVEPOINT s")
        g_old = oc.register_gaps(con, old_syms, "t")
        con.execute("ROLLBACK TO s")
        g_new = oc.register_gaps(con, new_syms, "2026-12-22T00:00:00")
        con.commit()
        print(f"  종전 유니버스로 돌리면 {len(g_old)}종목: {' '.join(g_old)}")
        print(f"  새 유니버스로 돌리면 {len(g_new)}종목(큐 {q0} → {con.execute('SELECT COUNT(*) FROM adjust_queue').fetchone()[0]}행)")
        check("새로 등록되는 것 = 시세가 있는 되살아나는 종목 + 종전에도 구멍이던 종목", set(g_new) == (set(added) & {s for (s,) in con.execute("SELECT DISTINCT symbol FROM daily_ohlcv WHERE symbol IN (%s)" % ",".join("?" * len(added)), added)}) | set(g_old))
        for t in OLD_TABLES:
            check(f"{t}: {before[t][0]:,}행 0-diff", digest(con, t) == before[t])
        check("다시 불러도 추가 등록 없음", oc.register_gaps(con, new_syms, "t") == [])
        norow = [s for s in added if s not in set(g_new)]
        print(f"  시세가 한 행도 없어 구멍 등록 대상이 아닌 되살아나는 종목 {len(norow)}: {' '.join(norow)} — 증분 창의 행만 쌓인다(신규 상장과 같은 경로)")

        print("== D. 가격·거래대금 기준(마지막 20거래일 평균 종가 $5 · 거래대금 $1M) ==")
        npass, last_dates = [], set()
        for s in added:
            tail = con.execute("SELECT date, close, close*volume FROM daily_ohlcv WHERE symbol=? ORDER BY date DESC LIMIT ?", (s, WIN)).fetchall()
            if tail:
                last_dates.add(tail[0][0])
            if len(tail) == WIN and sum(r[1] for r in tail) / WIN >= PRICE_MIN and sum(r[2] for r in tail) / WIN >= AMT_MIN:
                npass.append(s)
        n_uni = con.execute("SELECT COUNT(*) FROM score_daily WHERE model='us_mus_v0' AND date=(SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0')").fetchone()[0]
        print(f"  통과 {len(npass)} / {len(added)} (최신 점수 유니버스 {n_uni:,} 의 {len(npass) / n_uni:.1%}) · 마지막 시세일 {sorted(last_dates)}")
        print(f"  {' '.join(npass)}")
        print("  ※ 기준일이 2026-07-10 무렵이다 — 지금의 가드 통과 여부·순위 50 · 200 이내 교체 수는 다시 받은 뒤에만 잴 수 있다.")
        con.close()
    print("✅ 확인 통과" if ok else "❌ 확인 실패")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
