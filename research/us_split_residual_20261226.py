# -*- coding: utf-8 -*-
"""
us_split_residual_20261226.py — 이슈 #17 전수 실측: 정본에 남아 있는 가격 단차(수정 종가 인접 비율 1.8배 이상 · 0.55배 이하)를 전부 분류한다. 네트워크 0 · 읽기 전용.

  split_residual_20261226.csv     가격 기준이 틀어진 것으로 보이거나 의심되는 단차(split_day · split_doubt · moved · scale_break · weak) — 연구 스크립트의 제외 목록용
  split_cliffs_all_20261226.csv   단차 전부

분류(class)
  split_day   분할일 단차가 분할 비율 쪽으로 남아 있고 거래량 · 앞뒤 수준도 미반영과 맞다(us_split_restore.confirm)
  split_doubt 수집기는 unadjusted 로 두지만 거래량이 맞지 않거나(실제 급등락으로 보임) 거래량 0 인 자리표시 행이거나, 비율을 몰라 확인할 수 없다
  moved       분할일은 매끈한데 앞 이력 일부만 조정돼 단차가 다른 날로 옮겨 갔다(v50 moved_step)
  scale_break 붙일 분할 비율이 없는데 가격이 3배 이상 뛰고 거래량이 반대로 줄었다(v50 scale_break) — 실제 병합 미반영으로 '보이는' 것이고 확정이 아니다
  split_real  분할일의 단차지만 크기가 비율과 멀다(반영됨으로 판정 — 그날의 실제 등락으로 보임)
  weak        scale_break 는 아니지만 5배 이상 뛰면서 거래량이 줄었다(수집기가 한 번 받아 보는 대상) — 가를 수 없다
  other       나머지. 대부분 실제 급등락으로 보이지만 하락 단차와 3배 미만은 가를 수 없다

사용:  python research/us_split_residual_20261226.py --data <정본을 푼 폴더> [--july <2026-07-12 구본 us_ohlcv.db>] [--out research]
"""
import argparse
import csv
import math
import sqlite3
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
import us_ohlcv_collector as oc  # noqa: E402
import us_split_restore as rs  # noqa: E402

UP, DOWN = 1.8, 0.55            # 이슈 #17 본문의 기준
NONSTD = [7, 12, 21, 30, 43, 57, 97]
HEAD = ["symbol", "date", "class", "adj_ratio", "volume_ratio", "split_date", "split_ratio", "split_status", "in_ratio_table", "nonstd_ratio", "cliff_sealed", "in_queue",
        "listed", "us_mus_v0_rows_from_date", "us_mus_v0_best_rank_from_date", "basis_step_vs_20260712"]   # 마지막 열: 1 = 구본과 기준이 같다(구본 때 이미 있던 단차), 비율의 역수 = 구본 뒤에 일부만 조정됐다


def ro(p):
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


def near(r, ks):
    return next((k if t >= 1 else -k for k in ks for t in (float(k), 1.0 / k) if abs(r - t) / t < 0.06), "")


def basis_step(con, old, s, d0, d1):
    """두 날짜(d0 < d1) 사이에서 '정본 종가 ÷ 구본 종가'가 몇 배 바뀌었나. 구본 뒤의 분할이 앞 이력 일부에만 반영됐다는 직접 증거(배수 = 1/비율). 구본에 두 날이 다 있어야 한다."""
    q = "SELECT close FROM daily_ohlcv WHERE symbol=? AND date=? AND close>0"
    v = [c.execute(q, (s, d)).fetchone() for d in (d0, d1) for c in (con, old)]
    return v[2][0] / v[3][0] / (v[0][0] / v[1][0]) if all(v) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--july", default="")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent))
    a = ap.parse_args()
    con, seed = ro(Path(a.data) / "us_ohlcv.db"), ro(Path(a.data) / "us_seed.db")
    listed = {s.replace(".", "-").replace("$", "-P") for (s,) in seed.execute("SELECT symbol FROM listing_daily WHERE date=(SELECT MAX(date) FROM listing_daily)")}
    old = ro(a.july) if a.july else None

    splits, on_day, moved = {}, {}, {}
    for s, d8, ratio, st in con.execute("SELECT symbol, date, ratio, status FROM split_events").fetchall():
        first = con.execute("SELECT MIN(date) FROM daily_ohlcv WHERE symbol=? AND date>=? AND adj_close>0", (s, d8)).fetchone()[0]
        splits.setdefault(s, []).append((d8, ratio, st))
        left = oc.step_left(con, s, d8) if ratio is None else oc.split_state(con, s, d8, ratio) == "unadjusted"
        m = oc.moved_step(con, s, d8, ratio) if oc.split_state(con, s, d8, ratio) else None   # 아직 판정할 수 없는 분할(pending)에는 붙이지 않는다
        if m:
            moved[(s, m)] = (d8, ratio, st)
            r = oc._adjacent_ratio(con, s, d8)
            left = r is not None and min(abs(math.log(r) + math.log(ratio)), abs(math.log(r) - math.log(ratio))) < abs(math.log(r))
        if first and (left or (s, first) not in on_day):
            on_day[(s, first)] = (d8, ratio, st, left)
    sealed = set(con.execute("SELECT symbol, date FROM cliff_checked"))
    queue = {(s, d) for s, dd in con.execute("SELECT symbol, detail FROM adjust_queue") for d in (dd or "").split(",")}
    sure = {(s, f[1]) for s in splits for f in rs.leftover(con, s)[0]}
    out, prev, day0 = [], (None,) * 3, None
    for s, d, p, v in con.execute("SELECT symbol, date, adj_close, volume FROM daily_ohlcv WHERE adj_close>0 ORDER BY symbol, date"):
        if s == prev[0] and not DOWN < p / prev[1] < UP:
            r, k = p / prev[1], (s, d)
            if k in moved:
                cl, ev = "moved", moved[k]
            elif k in on_day:
                cl, ev = (("split_day" if k in sure else "split_doubt") if on_day[k][3] else "scale_break" if oc.scale_break(prev[1], prev[2], p, v) else "split_real"), on_day[k][:3]
            else:
                cl, ev = ("scale_break" if oc.scale_break(prev[1], prev[2], p, v) else "weak" if r >= oc.CLIFF_UP_MIN and v and prev[2] and v < prev[2] else "other"), ("", "", "")
            n, best = con.execute("SELECT COUNT(*), MIN(rank) FROM score_daily WHERE model='us_mus_v0' AND symbol=? AND date>=?", k).fetchone() if cl != "other" else ("", "")
            out.append([s, d, cl, round(r, 4), round(v / prev[2], 4) if v and prev[2] else "", ev[0], "" if ev[1] in (None, "") else round(ev[1], 6), ev[2], near(r, oc.SPLIT_RATIOS),
                        near(r, NONSTD), int(k in sealed), int(k in queue), int(s in listed), n, best if best is not None else "", round(basis_step(con, old, s, day0, d) or 0, 3) or "" if old else ""])
        prev, day0 = (s, p, v), d
    out.sort(key=lambda x: (x[1], x[0]))
    res = [x for x in out if x[2] not in ("split_real", "other")]
    for name, rows in (("split_residual_20261226.csv", res), ("split_cliffs_all_20261226.csv", out)):
        with open(Path(a.out) / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(HEAD)
            w.writerows(rows)
        print(f"→ {name} {len(rows):,}행")

    ev = con.execute("SELECT symbol, date FROM event_checked WHERE kind='split'").fetchall()
    adj = {e: oc._adjacent_ratio(con, *e) for e in ev}
    big = [e for e, r in adj.items() if r and not DOWN < r < UP]
    print(f"\n[1] event_checked split {len(ev)}건 — 분할일 인접 비율 1.8배↑/0.55배↓ {len(big)}건")
    state = Counter()
    for s, d8, ratio, st in con.execute("SELECT symbol, date, ratio, status FROM split_events").fetchall():
        state["비율 없음" if ratio is None else "비율 있음"] += 1
    print(f"    split_events {sum(state.values())}건: {dict(state)}")
    print(f"[2] 단차 전부 {len(out):,}건 · 종목 {len({x[0] for x in out}):,}: {dict(Counter(x[2] for x in out))}")
    print("    분류 × 봉인/큐/어디에도 없음: " + str({c: dict(Counter('봉인' if x[10] else '큐' if x[11] else '없음' for x in out if x[2] == c)) for c in ("split_day", "split_doubt", "moved", "scale_break", "weak", "split_real", "other")}))
    print(f"[3] 비표준 배수: " + " · ".join(f"{k}배 ↑{sum(x[9] == k for x in out)} ↓{sum(x[9] == -k for x in out)}(의심 {sum(abs(x[9] or 0) == k for x in res)})" for k in NONSTD))
    print(f"    정수 분할비 표 안 {sum(x[8] != '' for x in out):,} · 표 밖 {sum(x[8] == '' for x in out):,}(그중 의심 분류 {sum(x[8] == '' for x in res)})")
    print(f"[4] 의심 {len(res)}건 · 종목 {len({x[0] for x in res})} · 상장 중 종목 {len({x[0] for x in res if x[12]})} · 그 뒤 us_mus_v0 기록이 있는 종목 {len({x[0] for x in res if x[13]})}"
          f" · 그 최고 순위 {min((x[14] for x in res if x[14] != ''), default='—')}")
    if old:
        up = [x for x in out if x[15] and x[15] >= oc.SCALE_BREAK_MIN * 0.99]
        print(f"[5] 구본(2026-07-12) 대조가 되는 단차 {sum(x[15] != '' for x in out):,}건: 가격 기준이 3배 이상 바뀐 자리 {len(up)}건 — 의심 분류에 든 것 {sum(x in res for x in up)}건")
    print("\n날짜별(의심, 3건 이상): " + str({d: n for d, n in sorted(Counter(x[1] for x in res).items()) if n >= 3}))
    for c in ("moved", "split_day", "split_doubt", "weak"):
        print(f"\n[{c}] " + " · ".join(f"{x[0]}@{x[1]} {x[3]}(분할 {x[5]} {x[6]} {x[7]})" for x in res if x[2] == c))


if __name__ == "__main__":
    main()
