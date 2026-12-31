# -*- coding: utf-8 -*-
"""정본 사본으로 0-diff 점검: 고친 코드가 저장 값 · 점수 · 페이지 파일을 바꾸지 않고, 달라지는 것은 알림 · 로그 줄뿐인가. 네트워크 0 · 전송 0 · 사본도 읽기 전용.
사용: python zero_diff.py <정본을 푼 폴더 us-screener-data> → out_zero_diff.txt"""
import contextlib
import difflib
import hashlib
import io
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import patched  # noqa: E402


def message(args):
    """us_notify_test.build_message() 전체 문구(전송 없음)."""
    folder, data, tag = args
    os.environ.update(US_DATA_DIR=data, US_SESSION_DATE="20261229")
    m = patched.load(folder, "us_notify_test", tag)
    with contextlib.redirect_stdout(io.StringIO()):
        return m.build_message()


def small(data):
    """알림 계산에 필요한 만큼만 담은 작은 정본(시세 최근 420일). 두 쪽이 같은 사본을 읽는다 — 시세 행수처럼 줄어든 값도 양쪽이 같다."""
    d = Path(tempfile.mkdtemp(prefix="silent_z_"))
    for p in data.glob("*.db"):
        if p.name != "us_ohlcv.db":
            shutil.copyfile(p, d / p.name)
    c = sqlite3.connect(d / "us_ohlcv.db")
    c.execute("ATTACH DATABASE ? AS s", (f"{data.as_posix()}/us_ohlcv.db",))
    for t, w in (("daily_ohlcv", "date>='20251101'"), ("score_daily", "1"), ("short_interest", "settlement_date>='20261101'"), ("valuation_rotate", "date>='20261201'"),
                 ("sector_cache", "1"), ("split_events", "1"), ("adjust_queue", "1")):
        c.execute(f"CREATE TABLE {t} AS SELECT * FROM s.{t} WHERE {w}")
    c.execute("CREATE INDEX i1 ON daily_ohlcv(date)")
    c.execute("CREATE INDEX i2 ON score_daily(model, date)")
    c.execute("CREATE INDEX i3 ON daily_ohlcv(symbol, date)")
    c.commit()
    c.close()
    return d


def main():
    data = Path(sys.argv[1]).resolve()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sha = lambda p: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    before = {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in data.glob("*.db")}
    new = patched.build()
    lines = []

    def say(s):
        print(s)
        lines.append(s)
    # ① 파일: 점수 · 페이지 · 거래일 · 시세 코드는 손대지 않았다
    same = [f for f in ("us_page_data.py", "us_calendar.py", "us_price_repair.py", "us_seed_collector.py", "us_integrity.py", "us_event_ledger_collector.py") if sha(patched.ROOT / f) == sha(new / f)]
    say(f"① 점수·페이지·거래일·시세 복구·상장목록·게이트·원장 코드 {len(same)}/6 파일 바이트까지 같음")
    # ② 텔레그램 문구: 달라지는 줄만
    cut = small(data)
    with ProcessPoolExecutor(2) as ex:
        a, b = ex.map(message, [(str(patched.ROOT), str(cut), "old"), (str(new), str(cut), "new")])
    d = [x for x in difflib.ndiff(a[0].split("\n"), b[0].split("\n")) if x[:1] in "+-"]
    say(f"② 알림 문구(정본 12-30 판): 기준일 {a[1]} = {b[1]} · 전체 {len(a[0].splitlines())}줄 중 달라진 줄 {len(d)}")
    for x in d:
        say("   " + re.sub(r"<[^>]+>", "", x))
    # ③ 추정치 변화 판정을 과거 전 세션에 대입
    con = sqlite3.connect(f"file:{data.as_posix()}/us_analyst.db?mode=ro", uri=True)
    m = patched.load(new, "us_analyst_collector", "new")
    got = [(day, m.moved_share(con, day)) for (day,) in con.execute("SELECT DISTINCT date FROM eps_snapshot ORDER BY date").fetchall()[1:]]
    use = [(d, x) for d, x in got if x[1] >= m.MOVED_MIN_ROWS]
    low = [(d, round(x[2], 3)) for d, x in use if x[2] < m.EPS_MOVED_MIN]
    say(f"③ 추정치 변화: 비교 {len(got)}개 중 현재 추정이 바뀐 행 < {m.EPS_MOVED_MIN:.0%} 인 날 {low} · 이틀 연속이라 알리는 날 {[d for d, _ in low if m.still_days(con, d) >= 2]} · "
        f"그 밖의 낮은 순 {[(d, round(x[2], 3)) for d, x in sorted(use, key=lambda y: y[1][2]) if x[2] >= m.EPS_MOVED_MIN][:4]}")
    still = [d for d, x in use if x[3] < 0.02]
    say(f"   상향·하향 건수 4열이 바뀐 행 < 2% 인 날 {len(still)}/{len(use)} · 최근 이어진 구간 {[d for d in still if d >= '20261214']}")
    # ④ 옵션 건너뛰기 기준: 지난 세션 가운데 판정이 바뀌는 날
    o = sqlite3.connect(f"file:{data.as_posix()}/us_options.db?mode=ro", uri=True)
    old_m, new_m = (patched.load(f, "us_options_collector", t) for f, t in ((patched.ROOT, "old"), (new, "new")))
    days = [x for (x,) in o.execute("SELECT date FROM snapshot_log ORDER BY date")]
    diff = [x for x in days if bool(old_m.session_done(o, x)) != bool(new_m.session_done(o, x))]
    say(f"④ 옵션 건너뛰기: {len(days)}세션 중 판정이 바뀌는 날 {len(diff)} (마지막 {diff[-1] if diff else '-'}) · 저녁 수집(12-23~) 뒤 바뀌는 날 {sum(x >= '20261223' for x in diff)}")
    # ⑤ 최신일 결측 집계: 고치기 전후의 분모와 이름
    p = sqlite3.connect(f"file:{(cut / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
    os.environ["US_DATA_DIR"] = str(cut)
    r = {}
    for f, t in ((patched.ROOT, "old"), (new, "new")):
        x = patched.load(f, "us_ohlcv_collector", t)
        r[t] = x.missing_latest(p, x.load_symbols())
    p.close()
    more = sorted(set(r["new"][2]) - set(r["old"][2]))
    say(f"⑤ 최신일 {r['new'][0]} 결측: 전 {len(r['old'][2])}/{r['old'][3]:,} → 후 {len(r['new'][2])}/{r['new'][3]:,} · 새로 세는 종목 {more}")
    shutil.rmtree(cut, ignore_errors=True)
    after = {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in data.glob("*.db")}
    say(f"⑥ 정본 사본 파일 {len(after)}개 크기·수정 시각 {'그대로' if after == before else '달라짐!'}")
    ok = len(same) == 6 and a[1:] == b[1:] and all("점검 필요" in x or "이상 없음" in x for x in d) and after == before
    say("판정: " + ("통과 — 저장 값·점수·페이지 무변경, 알림 줄만 다름" if ok else "실패"))
    (HERE / "out_zero_diff.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
