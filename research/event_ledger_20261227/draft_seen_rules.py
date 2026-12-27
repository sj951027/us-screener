"""SPEC §2-2 · §5-2 의 판정 규칙을 코드로 적은 것(초안, 운영 코드 아님) — 네트워크 0. 사용: python -I draft_seen_rules.py"""
import collections, datetime as dt, sys
sys.stdout.reconfigure(encoding="utf-8")
D, DAY = dt.date.fromisoformat, dt.timedelta(days=1)
CLOSE_H = 22                       # EDGAR 접수 마감(동부 22시, SEC 문서)
CORE = {"F4", "8K"}                # 영업일이면 반드시 있어야 하는 묶음
def expected(run_et, holidays):
    """다 들어와 있어야 하는 접수일 = 실행 날짜 앞의 마지막 평일(연방 공휴일 제외)."""
    d = run_et.date() - DAY
    while d.weekday() > 4 or d in holidays: d -= DAY
    return d
def judge(built_et, run_et, prev, holidays, types_on):
    """→ (status, settled_date). built_et = 묶음 갱신 시각(모르면 None) · prev = 직전 확정일(첫 실행이면 None) · types_on(날짜) = 그 접수일로 이번 묶음에 있는 event_type 집합."""
    want = expected(run_et, holidays); types = types_on(want)
    if built_et:               # 이 묶음만으로 본 확정일(보정 전) — 옛 묶음 판정은 이 값으로 한다
        raw = (built_et + dt.timedelta(hours=24 - CLOSE_H)).date() - DAY
        st = "stale_source" if raw < want else "edgar_closed" if not types else "ok" if CORE <= types else "form_missing"
    else:                      # 갱신 시각을 모르면 휴무와 옛 묶음을 못 가른다 → 0건이면 알리고, 확정은 하루 더 물린다
        raw = run_et.date() - 2 * DAY
        st = "stale_source" if not types else "ok" if CORE <= types else "form_missing"
    if st == "form_missing" or (st == "stale_source" and not built_et):    # 다 봤다고 할 수 없다 → 확정일을 나아가게 하지 않는다
        return st, prev or min(raw, want - DAY)
    return st, max(raw, prev) if prev else raw                             # 뒤로 가지 않는다
def seen_mode(filing_date, cik, prev, known_ciks):
    if prev is None: return "baseline"
    if filing_date > prev: return "live"
    return "lagged" if cik in known_ciks else "backfill"

def play(days, hide=lambda fd, seen: False):
    """여러 날을 이어 돌린다. days = [(실행 시각, 묶음 갱신 시각, 갱신 시각을 아나)]. 회사 1 이 영업일마다 F4 · 8K 를 낸다. → 실행별 (status, 확정일, {seen_mode: 새 행})."""
    prev, have, known, out = None, set(), set(), []
    for run, built, knows in days:
        run, built = dt.datetime.fromisoformat(run), dt.datetime.fromisoformat(built)
        last = (built + dt.timedelta(hours=2)).date() - DAY
        rows = {(d, 1, t) for i in range(30) for d in [last - i * DAY] if d.weekday() < 5 for t in CORE}
        if built.hour in range(8, 18): rows |= {(built.date(), 1, "8K")}      # 낮 묶음에는 그날 오전분 일부
        rows = {r for r in rows if not hide(r, built)}
        st, s = judge(built if knows else None, run, prev, set(), lambda d: {t for x, _, t in rows if x == d})
        lo = (prev or s) - 10 * DAY; new = {r for r in rows if r[0] >= lo} - have
        out.append((st, s.isoformat(), dict(collections.Counter(seen_mode(d, c, prev, known) for d, c, _ in new))))
        have |= new; known |= {1}; prev = s
    return out
if __name__ == "__main__":
    ok = []
    def check(label, got, want): ok.append(got == want); print("  OK " if got == want else f"  FAIL({got})", label)
    T, both = dt.datetime.fromisoformat, lambda d: CORE | {"OFFER"}
    run, mon, fri = T("2026-12-29 03:45"), D("2026-12-28"), D("2026-12-25"); J = lambda b, r=run, p=fri, h=(), t=both: judge(T(b) if b else None, r, p, set(h), t)
    check("새벽 3시 묶음 → 전날(월) 확정", J("2026-12-29 03:01"), ("ok", mon))
    check("밤 22시 뒤 묶음도 그날 확정", J("2026-12-28 23:10"), ("ok", mon))
    check("낮 묶음이 새벽까지 남음 → 그날 오전분이 있어도 옛 묶음, 그날을 확정하지 않음", J("2026-12-28 14:00"), ("stale_source", D("2026-12-27")))
    check("앞 실행보다 옛 묶음 → 확정일은 그대로, 휴무로 착각하지 않음", J("2026-12-24 03:00", p=mon, t=lambda d: set()), ("stale_source", mon))
    check("한 양식만 0건 → form_missing, 확정일 그대로", J("2026-12-29 03:01", t=lambda d: {"8K", "OFFER"}), ("form_missing", fri))
    hol = [D("2026-12-25")]
    check("12-25(공휴일) 새벽: 12-24 는 증시만 열린 EDGAR 휴무 → 실패 아님", J("2026-12-25 03:01", T("2026-12-25 03:45"), D("2026-12-23"), hol, lambda d: set()), ("edgar_closed", D("2026-12-24")))
    check("12-26(토) 새벽: 공휴일을 건너 12-24 를 기대", expected(T("2026-12-26 03:45"), set(hol)), D("2026-12-24"))
    check("갱신 시각을 모름 → 하루 물려 확정, 매일 실패로 알리지 않음", J(None), ("ok", D("2026-12-27")))
    check("갱신 시각을 모르고 전날 0건 → 옛 묶음으로 알리고 확정일 그대로", J(None, t=lambda d: set()), ("stale_source", fri))
    known = {1}
    for label, a, want in (("첫 실행은 기준선", (mon, 1, None, set()), "baseline"), ("새 접수일은 live", (mon, 1, fri, known), "live"), ("새 회사라도 새 접수일은 live", (mon, 9, fri, known), "live"),
                           ("새 회사의 지난 공시는 backfill", (fri, 9, fri, known), "backfill"), ("알던 회사의 공시가 하루 늦게 나타나면 lagged", (mon, 1, mon, known), "lagged")): check(label, seen_mode(*a), want)
    N = lambda d, b=None, k=True: (f"2027-01-{d:02d} 03:45", b or f"2027-01-{d:02d} 03:01", k)
    modes = lambda r: [x[2] for x in r]
    r = play([N(5), N(6), N(7), N(8), N(9), N(12)]); check("한 주(화 ~ 토, 다음 화): 둘째 실행부터 전부 live 2행씩", modes(r)[1:], [{"live": 2}] * 5)
    r = play([N(5), N(6), N(8)]); check("하루 거름 → 두 날치가 live", modes(r)[2], {"live": 4})
    r = play([N(5), N(6), N(6)]); check("같은 날 두 번 → 둘째는 0행", modes(r)[2], {})
    r = play([N(5), N(6), N(7, "2027-01-06 14:00"), N(8)]); check("낮 묶음이 하루 남음 → 있던 것은 그때 저장, 나머지는 다음 날 live, lagged 없음", (r[2][0], modes(r)[2:]), ("stale_source", [{"live": 1}, {"live": 3}]))
    r = play([N(5), N(6), N(7, "2027-01-06 03:01", False), N(8, "2027-01-06 03:01", False), N(9, k=False)]); check("갱신 시각을 모르는데 묶음이 이틀 멈춤 → 확정일 불변, 회복일에 전부 live", (r[2][1] == r[3][1] == r[1][1], modes(r)[4]), (True, {"live": 6}))
    late = lambda row, built: row[2] == "F4" and row[0] == (built + dt.timedelta(hours=2)).date() - DAY
    r = play([N(5), N(6), N(7)], hide=lambda row, b: late(row, b) and b.day > 5); check("Form 4 가 통째로 하루 늦음 → form_missing 으로 드러나고, 다음 날 live", ([x[0] for x in r[1:]], modes(r)[2].get("live", 0) >= 2), (["form_missing"] * 2, True))
    print("통과" if all(ok) else "실패"); sys.exit(0 if all(ok) else 1)
