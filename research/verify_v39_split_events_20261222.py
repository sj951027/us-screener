"""
verify_v39_split_events_20261222.py — v39(이슈 #17 · 작업 세트 1) 오프라인 확인: 정본 사본에 새 코드의 '옮기기'를 돌렸을 때 기존 표가 그대로인지.

네트워크 0 · 정본 무수정(us_ohlcv.db 를 임시 폴더에 복사해 그 사본에만 쓴다).
보는 것:
  A. 옮기기 전후 기존 표 대조 — daily_ohlcv · score_daily · event_checked · cliff_checked · backfill_done 은 0-diff 여야 하고,
     달라지는 것은 새 표 split_events 와 대기 큐 adjust_queue(다시 받을 종목 추가)뿐이어야 한다.
  B. 다시 큐에 들어가는 (종목, 분할일) 목록 → research/split_residual_20261222.csv
     (분할일 인접 비율 · 절벽 봉인 여부 · 그날 뒤 us_mus_v0 기록 행 수). 연구 스크립트가 제외 목록으로 쓸 수 있다.
  C. 2026-12-22 에 야후에서 직접 조회한 5종목의 비율(Stock Splits)로 정본의 저장 가격을 판정 — 전부 'unadjusted' 여야 한다.
     (조회 결과: AMTD · PARA · CAPS · GTBP 는 지금 조정된 값을 준다 / SPWR 는 아직 조정 안 된 값을 준다 — 한국에서 yfinance 1.4.0 으로 1회.)
  D. 한 번 더 옮기기를 불러도 달라지는 것이 없는지.

사용:  python research/verify_v39_split_events_20261222.py --data <us_ohlcv.db 가 있는 폴더> [--csv research/split_residual_20261222.csv]
"""
import argparse
import csv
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

OLD_TABLES = ["daily_ohlcv", "score_daily", "event_checked", "cliff_checked", "backfill_done", "short_interest", "valuation_rotate"]
YAHOO_20261222 = {("AMTD", "20261019"): 1 / 60, ("PARA", "20261123"): 0.01, ("SPWR", "20261118"): 1 / 35,
                  ("CAPS", "20261019"): 1 / 30, ("GTBP", "20260908"): 0.04}


def digest(con, table):
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    if not cols:
        return None
    pk = [r[1] for r in sorted(con.execute(f"PRAGMA table_info({table})"), key=lambda r: r[5]) if r[5]] or cols
    h, n = hashlib.sha256(), 0
    for row in con.execute(f"SELECT * FROM {table} ORDER BY {', '.join(pk)}"):
        h.update(repr(row).encode())
        n += 1
    return n, h.hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--csv", default="")
    a = ap.parse_args()
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FAIL'} {label}")
        ok &= bool(cond)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "us_ohlcv.db"
        shutil.copyfile(Path(a.data) / "us_ohlcv.db", db)
        con = sqlite3.connect(db)
        print("== A. 옮기기 전후 기존 표 대조 ==")
        before = {t: digest(con, t) for t in OLD_TABLES}
        q0 = con.execute("SELECT symbol, reason, detail, attempts FROM adjust_queue ORDER BY 1").fetchall()
        for d in oc.DDL:
            con.execute(d)
        n_mig, n_req = oc.migrate_legacy_splits(con, "2026-12-22T00:00:00", "2026-12-22T00:00:00Z")
        con.commit()
        after = {t: digest(con, t) for t in OLD_TABLES}
        for t in OLD_TABLES:
            if before[t] is not None:
                check(f"{t}: {before[t][0]:,}행 0-diff", before[t] == after[t])
        q1 = con.execute("SELECT symbol, reason, detail, attempts FROM adjust_queue ORDER BY 1").fetchall()
        kept = [r for r in q0 if r in q1]
        print(f"  옮긴 분할 {n_mig}건 · 다시 큐에 넣은 종목 {n_req} · adjust_queue {len(q0)} → {len(q1)}행(기존 행 그대로 {len(kept)} · 사유가 split 로 바뀐 기존 행 {len(q0) - len(kept)})")
        st = dict(con.execute("SELECT status, COUNT(*) FROM split_events GROUP BY status"))
        check(f"split_events {sum(st.values())}행 = event_checked 의 split {n_mig}건 · 전부 legacy · 비율 NULL",
              st == {"legacy": n_mig} and con.execute("SELECT COUNT(*) FROM split_events WHERE ratio IS NOT NULL").fetchone()[0] == 0)

        print("== B. 다시 받을 (종목, 분할일) ==")
        rows = []
        for sym, reason, detail, _ in q1:
            if reason != "split":
                continue
            for d8 in detail.split(","):
                r = oc._adjacent_ratio(con, sym, d8)
                sealed = con.execute("SELECT 1 FROM cliff_checked WHERE symbol=? AND date=?", (sym, d8)).fetchone() is not None
                n_sc = con.execute("SELECT COUNT(*) FROM score_daily WHERE model='us_mus_v0' AND symbol=? AND date>=?", (sym, d8)).fetchone()[0]
                rows.append((sym, d8, round(r, 4) if r else None, int(sealed), n_sc))
        rows.sort(key=lambda x: (x[1], x[0]))
        big = [x for x in rows if x[2] and (x[2] >= 1.8 or x[2] <= 0.55)]
        print(f"  {len(rows)}건(종목 {len({x[0] for x in rows})}) · 그중 1.8배 이상 또는 0.55배 이하 {len(big)}건(이슈 본문의 기준) · 절벽 봉인돼 있던 것 {sum(x[3] for x in rows)}건")
        print("  " + " · ".join(f"{s}@{d} {r}" for s, d, r, _, _ in rows))
        if a.csv:
            with open(a.csv, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["symbol", "split_date", "adj_ratio_on_date", "cliff_sealed", "us_mus_v0_rows_after"])
                w.writerows(rows)
            print(f"  → {a.csv}")

        print("== C. 조회한 비율로 정본의 저장 가격 판정 ==")
        for (sym, d8), ratio in YAHOO_20261222.items():
            st_ = oc.split_state(con, sym, d8, ratio)
            check(f"{sym} {d8} 비율 {ratio:.4f}(1:{1 / ratio:.0f}) · 인접 비율 {oc._adjacent_ratio(con, sym, d8):.2f} → {st_}", st_ == "unadjusted")

        print("== D. 다시 불러도 같다 ==")
        snap = (digest(con, "split_events"), q1)
        again = oc.migrate_legacy_splits(con, "x", "y")
        con.commit()
        check("옮기기 2회째: 옮긴 수 0 · split_events · adjust_queue 불변",
              again == (0, 0) and snap == (digest(con, "split_events"), con.execute("SELECT symbol, reason, detail, attempts FROM adjust_queue ORDER BY 1").fetchall()))
        con.close()
    print("✅ 확인 통과" if ok else "❌ 확인 실패")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
