"""정체 감지 기준의 근거 — 정상 구간(2023-07-01 ~ 2026-11-11)에서 'DB 의 MAX(ts) 가 세션보다 몇 거래일 뒤처지나'의 분포. 읽기만 한다.

사용: python measure_gaps.py <us_analyst.db · us_ohlcv.db 가 있는 폴더>
① 전 종목을 매일 다 받는다고 칠 때의 공백(원천의 공백)
② 실제 수집 규칙(회당 최대 300종목 · 30일 주기)으로 받을 때의 뒤처짐 — 주기 끝 무렵엔 하루 몇 종목만 받아 정상이어도 MAX(ts) 가 늦는다
③ 같은 기준을 실제 정체 구간(2026-11-12 ~)에 대면 언제 알림이 났나
   종목 수가 기준을 좌우한다(적을수록 한 바퀴가 일찍 끝나 받을 것이 없는 날이 길다) → 실제 대상(지금 점수가 매겨진 종목)으로 재고, 10% 적을 때와 매일 몇 종목씩 새로 들어올 때도 본다
한계: 과거에도 지금 DB 의 종목 · 이력이 그대로 있었다고 친다(사라진 종목은 없다). 기준을 고른 자료와 잰 자료가 같다.
"""
import bisect
import collections
import datetime as dt
import pathlib
import random
import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from us_calendar import is_scheduled_session  # noqa: E402

START, END = dt.date(2023, 7, 1), dt.date(2026, 11, 11)   # 러너 수신분이 끊긴 2026-11-12 전날까지
PER_RUN, REFRESH = 300, 30                                # us_analyst_collector 의 HIST_PER_RUN · REFRESH_DAYS
SEEDS = 22                                                # 시작일 22가지를 한 번씩


def sessions(a, b):
    n = (b - a).days + 1
    return [d for d in (a + dt.timedelta(days=i) for i in range(n)) if is_scheduled_session(d.strftime("%Y%m%d"))]


def lag(days, last, session):
    """last(날짜) 뒤 session 까지의 거래일 수."""
    return max(0, bisect.bisect_right(days, session) - bisect.bisect_right(days, last))


def dist(x):
    c, n = collections.Counter(x), len(x)
    return " · ".join(f"{k}:{v}({v / n:.2%})" for k, v in sorted(c.items()))


def main(folder):
    ro = lambda f: sqlite3.connect(f"file:{(pathlib.Path(folder) / f).as_posix()}?mode=ro", uri=True)   # noqa: E731
    con = ro("us_analyst.db")
    universe = [s for (s,) in ro("us_ohlcv.db").execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=(SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0')")]
    ev = collections.defaultdict(list)
    for s, t in con.execute("SELECT symbol, ts FROM rating_changes ORDER BY symbol, ts"):
        ev[s].append(t)
    days = sessions(START - dt.timedelta(days=400), dt.date(2027, 1, 2))
    norm = [d for d in days if START <= d <= END]
    # 실행 시각 = 세션 다음 날 08:35 UTC (정기 실행에서 이 단계가 도는 무렵)
    sess = set(days)
    runat = lambda d: (d + dt.timedelta(days=1)).isoformat() + "T08:35:00"   # noqa: E731
    allts = sorted(t for v in ev.values() for t in v)
    full = [lag(days, dt.date.fromisoformat(allts[bisect.bisect_right(allts, runat(d)) - 1][:10]), d) for d in norm]
    print(f"정상 구간 {norm[0]} ~ {norm[-1]} · {len(norm)}세션 · 이벤트 {sum(norm[0].isoformat() <= t[:10] <= norm[-1].isoformat() for t in allts):,}건")
    print("① 전 종목을 매일 받을 때 뒤처짐(거래일:세션 수):", dist(full))

    def simulate(syms, seed, new_per_day=0, abc=False):
        """첫 바퀴는 무작위 순서로 300종목씩(abc 면 실제 큐처럼 알파벳 순). 휴장일(평일)에도 이력은 받으므로 평일마다 돈다. 30일이 지난 종목만 다시 받는다 → (세션, 뒤처짐, 그날 받은 종목 수)."""
        rnd = random.Random(seed)
        order = syms[:]
        rnd.shuffle(order)
        if abc:
            order.sort()
        fetched, top, out = {}, "", []
        warm = [d for d in (START + dt.timedelta(days=i) for i in range(-60, (END - START).days + 1)) if d.weekday() < 5]
        start = seed % 22   # 주기의 시작일을 흔든다
        for d in warm[start:]:
            today = d + dt.timedelta(days=1)
            cut = today - dt.timedelta(days=REFRESH)
            todo = [s for s in order if fetched.get(s, dt.date.min) < cut]
            todo.sort(key=lambda s: fetched.get(s, dt.date.min))
            if new_per_day and len(todo) < PER_RUN:   # 새로 점수가 매겨진 종목을 흉내낸다: 아무 종목이나 몇 개 더 받는다
                todo += rnd.sample(order, new_per_day)
            lim = runat(d)
            for s in todo[:PER_RUN]:
                fetched[s] = today
                v = ev.get(s)
                if v:
                    i = bisect.bisect_right(v, lim)
                    if i:
                        top = max(top, v[i - 1])
            if d >= START and top and d in sess:
                out.append((d, lag(days, dt.date.fromisoformat(top[:10]), d), len(todo[:PER_RUN])))
        return out

    print("② 수집 규칙을 그대로 돌릴 때(종목 순서 · 시작일을 바꿔 %d번씩)" % SEEDS)
    fewer = universe[:int(len(universe) * 0.9)]
    for name, syms, extra, abc in ((f"실제 대상 {len(universe):,}종목", universe, 0, False), (f"실제 대상 · 알파벳 순", universe, 0, True), (f"10% 적을 때 {len(fewer):,}종목", fewer, 0, False),
                              (f"실제 대상 + 매일 5종목", universe, 5, False)):
        per_seed = [simulate(syms, k, extra, abc) for k in range(SEEDS)]
        al = [x for o in per_seed for x in o]
        mx = [max(x[1] for x in o) for o in per_seed]
        print(f"  [{name}] {len(al):,}세션 · 받을 종목이 없는 세션 {sum(x[2] == 0 for x in al) / len(al):.1%}")
        print(f"    뒤처짐(거래일:세션 수) {dist([x[1] for x in al])}")
        print(f"    반복별 최대 {sorted(mx)}")
        for th in range(5, max(mx) + 1):
            # 거짓 알림이 시작되는 횟수(넘기 시작한 날)
            ep = [sum(a[1] <= th < b[1] for a, b in zip(o, o[1:])) for o in per_seed]
            print(f"    기준 {th:2d}: 넘는 세션 {sum(x[1] > th for x in al):4d} · 거짓 알림 시작 반복당 평균 {sum(ep) / SEEDS:.2f}회(최대 {max(ep)}) / 약 3.4년")

    print("③ 실제 정체 구간: 정본이 담은 사실(12-19 실행까지 MAX = 11-12, 12-22 실행부터 12-09)로 세션별 뒤처짐")
    line = []
    for d in days:
        if dt.date(2026, 11, 12) <= d <= dt.date(2026, 12, 31):
            last = dt.date(2026, 11, 12) if d < dt.date(2026, 12, 21) else dt.date(2026, 12, 9)
            line.append(f"{d:%m-%d}:{lag(days, last, d)}")
    print("   " + " ".join(line))


if __name__ == "__main__":
    main(sys.argv[1])
