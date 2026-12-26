# -*- coding: utf-8 -*-
"""
us_split_restore.py — 연구용 복원 가격(이슈 #17). 야후가 분할을 앞 이력 일부에만 반영했거나 아예 반영하지 않은 종목의 가격 · 거래량을 저장된 비율로 맞춰 **메모리에서만** 돌려준다.

DB 에 쓰지 않는다(읽기 전용 연결로 충분하다). 저장된 daily_ohlcv · score_daily 는 고치지 않는다 — 과거 점수 소급 수정 금지(사용자 결정).
수집기의 판정 함수(us_ohlcv_collector)를 그대로 써서 '어디에 단차가 남았나'의 기준이 하나다.

쓰는 법:
    con = sqlite3.connect("file:.../us_ohlcv.db?mode=ro", uri=True)
    df, fixes, left = restored(con, "NFE")   # df: date · close · adj_close · volume(복원값) / fixes: 고친 (분할일, 단차 날짜, 비율) / left: 비율을 몰라 못 고친 날짜
    bad = residual_symbols(con)              # 단차가 남은 종목 → 이유. 복원하지 않고 빼려면 이 목록으로 거른다

복원식: 단차 날짜 앞의 모든 행에 가격 × (1/비율) · 거래량 × 비율. 두 번 조정된 이력(분할일 인접 비율이 비율 자체에 가까움)은 가격 × 비율 · 거래량 ÷ 비율.
수집기의 '미반영' 판정은 틀려도 다시 받을 뿐이지만 여기서는 가격을 곱하므로 더 엄하게 본다(confirm): ① 단차 양쪽 거래량이 0 이 아니고 ② 거래량이 가격과 반대로 움직였고
③ 단차 앞뒤 5행의 중앙 수준도 그 배수 쪽이어야 고친다. 아니면 고치지 않고 left 로 알린다(실측: GCTK · SMX 는 실제 급등, MGN · DFSC 2건은 거래량 0 인 자리표시 행 — 저장 이력은 맞다).
한계: 비율은 야후 값 그대로 믿는다. 분할일의 실제 등락은 남는다(지우지 않는다). 비율이 없는 분할과 분할 기록이 없는 단차는 고치지 않고 left 로 알린다.
      정방향 분할일의 큰 실제 급락(거래량이 늘어 미반영과 모양이 같다)은 ③으로도 못 가른다.
"""
import math
import statistics
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import us_ohlcv_collector as oc  # noqa: E402


def leftover(con, sym):
    """→ (fixes, unknown). fixes = [(분할일, 단차 날짜, 비율, 앞 행에 곱할 가격 배수)], unknown = [(날짜, 인접 비율)] — 비율을 모르는 분할의 단차와 분할 기록에 안 붙는 scale_break."""
    fixes, unknown = [], []
    for d8, ratio in con.execute("SELECT date, ratio FROM split_events WHERE symbol=? ORDER BY date", (sym,)).fetchall():
        if ratio is None:
            if oc.step_left(con, sym, d8):
                unknown.append((_first_on_or_after(con, sym, d8), oc._adjacent_ratio(con, sym, d8)))
            continue
        if oc.split_state(con, sym, d8, ratio) != "unadjusted":
            continue
        moved = oc.moved_step(con, sym, d8, ratio)
        if moved:
            fixes.append((d8, moved, ratio, 1.0 / ratio))
        x, jump = math.log(oc._adjacent_ratio(con, sym, d8)), -math.log(ratio)
        if min(abs(x - jump), abs(x + jump)) < abs(x):
            if min(abs(x - jump), abs(x + jump)) >= math.log(oc.SCALE_BREAK_MIN):   # 비율로 맞춰도 3배 넘게 남는다(실측 PPCB 62,500배 · 비율 1:2) — 이 비율로 설명되지 않는다
                unknown.append((_first_on_or_after(con, sym, d8), math.exp(x)))
            else:
                fixes.append((d8, _first_on_or_after(con, sym, d8), ratio, 1.0 / ratio if abs(x - jump) <= abs(x + jump) else ratio))
    fixes, refused = confirm(con, sym, fixes)
    unknown += refused
    known = {f[1] for f in fixes} | {u[0] for u in unknown}
    rows = con.execute("SELECT date, adj_close, volume FROM daily_ohlcv WHERE symbol=? AND adj_close>0 ORDER BY date", (sym,)).fetchall()
    unknown += [(d1, p1 / p0) for (_, p0, v0), (d1, p1, v1) in zip(rows, rows[1:]) if d1 not in known and oc.scale_break(p0, v0, p1, v1)]
    return fixes, sorted(unknown)


def confirm(con, sym, fixes):
    """고칠 후보 → (고칠 것, 안 고치고 알릴 것[(날짜, 남은 배수)]). 단차 날짜 하나에는 크기가 가장 맞는 비율 하나만 — 두 분할이 같은 단차를 가리키면 두 번 곱해진다."""
    rows = con.execute("SELECT date, adj_close, volume FROM daily_ohlcv WHERE symbol=? AND adj_close>0 ORDER BY date", (sym,)).fetchall()
    at, by, good, refused = {r[0]: i for i, r in enumerate(rows)}, {}, [], []
    for f in fixes:
        by.setdefault(f[1], []).append(f)

    def level(part):
        return statistics.median(math.log(p) for _, p, v in part if v)
    for step, group in by.items():
        i = at[step]
        (_, p0, v0), (_, p1, v1) = rows[i - 1], rows[i]
        x = math.log(p1 / p0)
        f = min(group, key=lambda g: abs(x - math.log(g[3])))
        k = math.log(f[3])
        ok = bool(v0 and v1) and math.log(v0 / v1) * x > 0
        if ok:
            lv = level(rows[i:i + 5]) - level(rows[max(0, i - 5):i])
            ok = abs(lv - k) < abs(lv)
        if ok:
            good.append(f)
        if not ok or abs(x - k) >= math.log(oc.SCALE_BREAK_MIN):   # 못 고쳤거나, 고쳐도 3배 넘게 남는다(병합 둘이 함께 빠진 단차 등)
            refused.append((step, math.exp(x - k if ok else x)))
    return good, refused


def _first_on_or_after(con, sym, d8):
    return con.execute("SELECT MIN(date) FROM daily_ohlcv WHERE symbol=? AND date>=? AND adj_close>0", (sym, d8)).fetchone()[0]


def restored(con, sym):
    """한 종목의 복원 가격. → (DataFrame[date, close, adj_close, volume], fixes, left). 고칠 것이 없으면 저장값 그대로."""
    df = pd.read_sql_query("SELECT date, close, adj_close, volume FROM daily_ohlcv WHERE symbol=? AND adj_close>0 ORDER BY date", con, params=(sym,))
    df["volume"] = df["volume"].astype(float)
    fixes, left = leftover(con, sym)
    for _, step, _, k in fixes:
        m = df["date"] < step
        df.loc[m, ["close", "adj_close"]] *= k
        df.loc[m, "volume"] /= k
    return df, fixes, left


def residual_symbols(con):
    """단차가 남은 것으로 보이는 종목 → {종목: (fixes, left)}. 분할 기록이 있는 종목 전부와, 절벽 스캔의 scale_break 에 걸리는 종목을 본다(전 종목 한 번 훑음)."""
    syms = {s for (s,) in con.execute("SELECT DISTINCT symbol FROM split_events")}
    prev = (None, None, None)
    for s, p, v in con.execute("SELECT symbol, adj_close, volume FROM daily_ohlcv WHERE adj_close>0 ORDER BY symbol, date"):
        if s == prev[0] and p >= oc.SCALE_BREAK_MIN * prev[1] and oc.scale_break(prev[1], prev[2], p, v):
            syms.add(s)
        prev = (s, p, v)
    out = {}
    for s in sorted(syms):
        fixes, left = leftover(con, s)
        if fixes or left:
            out[s] = (fixes, left)
    return out
