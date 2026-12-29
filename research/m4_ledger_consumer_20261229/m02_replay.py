# -*- coding: utf-8 -*-
"""실제 수집기(us_event_ledger_collector.collect)로 원장을 날마다 재생하며 배지 소비자를 돌려 본다 — 네트워크 0, 원본 DB 는 mode=ro, 원장은 버리는 폴더에만.
사용: python m02_replay.py <정본 사본 폴더> <버리는 작업 폴더> → out_replay.txt
구간 2026-08-11 ~ 09-30(NT 10-Q 가 몰리는 8월 중순과 Form 4 자료가 함께 있는 마지막 구간). 8-K · 10-K · 10-Q 는 정본의 실제 목록, 424B5 · NT 는 M4 의 색인 캐시. Form 4 원문은 받지 않는다(예산 0초).
지어낸 것: 424B5 · NT 의 접수 시각과 파일명, 색인 페이지를 받아 두지 않은 NT 의 대상 기간(빈칸)."""
import collections as C
import datetime as dt
import hashlib
import io
import itertools
import json
import os
import re
import sqlite3
import statistics
import sys
import time
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parents[1]), str(HERE.parent / "m4_8k_sensor_20261227")]
import draft_mine_badges as B                       # noqa: E402
import us_event_ledger_collector as L               # noqa: E402
from common import RAW                              # noqa: E402
from dbx import load_idx                            # noqa: E402

FIRST, LAST = dt.date(2026, 8, 11), dt.date(2026, 9, 30)
SRC, WORK = Path(sys.argv[1]), Path(sys.argv[2])
WORK.mkdir(parents=True, exist_ok=True)
for n in ("us_events.db", "us_fundamentals.db", "src.zip"):
    (WORK / n).unlink(missing_ok=True)
os.environ.pop("GITHUB_ENV", None)
t_all = time.time()
f, o = L.open_ro(SRC / "us_fundamentals.db"), L.open_ro(SRC / "us_ohlcv.db")
ranks = C.defaultdict(dict)
for d, s, r in o.execute("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date>='20260801'"):
    ranks[d][s] = r
lo, hi = (FIRST - dt.timedelta(days=30)).isoformat(), LAST.isoformat()
iso = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:8]}"

# 작은 정본: 이 구간 유니버스에 한 번이라도 든 회사 + 그 밖 800곳(유니버스 밖이 걸러지는지 보려고)
every, uni = f.execute("SELECT cik, ticker, updated FROM cik_ticker").fetchall(), set().union(*ranks.values())
inside = {c for c, t, _ in every if B.sym(t) in uni}
keep = inside | set(sorted({c for c, _, _ in every} - inside)[::6][:800])
m = sqlite3.connect(WORK / "us_fundamentals.db")
m.execute("CREATE TABLE cik_ticker (cik, ticker, updated)")
m.executemany("INSERT INTO cik_ticker VALUES (?,?,?)", [r for r in every if r[0] in keep])
m.execute("CREATE TABLE xbrl_meta (key, value)")
m.commit()
m.close()

filers = {c: [] for c in keep}
for c, a, form, filed, acc, items, rp in f.execute("SELECT cik, accn, form, filed, accepted, items, report_date FROM earnings_events WHERE filed BETWEEN ? AND ?", (lo, hi)):
    if c in keep:
        filers[c].append((a, form, filed, acc, items or "", "main.htm", rp or ""))
for a, c, filed in f.execute("SELECT DISTINCT accn, issuer_cik, filed FROM insider_tx WHERE filed BETWEEN ? AND ?", (lo, hi)):
    if c in keep:
        filers[c].append((a, "4", filed, f"{filed}T21:30:00.000Z", "", "xslF345X06/form4.xml", ""))
no_period = 0
for r in load_idx({"424B5", "NT 10-K", "NT 10-Q", "NT 10-K/A", "NT 10-Q/A"}, 2026):
    if r["cik"] in keep and lo <= iso(r["filed"]) <= hi:
        p, rp = Path(RAW, "nt", r["accn"], "index.htm"), ""
        if p.exists():
            rp = re.search(r"Period of Report</div>\s*<div class=\"info\">([\d-]+)<", p.read_text(encoding="utf-8", errors="replace")).group(1)
        no_period += r["form"].startswith("NT") and not rp
        filers[r["cik"]].append((r["accn"], r["form"], iso(r["filed"]), iso(r["filed"]) + "T21:00:00.000Z", "", "main.htm", rp))


class Sec(L.Sec):
    """묶음만 돌려주는 가짜 SEC."""
    def __init__(self, body, built):
        super().__init__("offline", session=self, sleep=lambda s: None)
        self.body, self.built = body, built

    def get(self, path, *a, **k):
        assert path == L.ZIP_PATH, path
        return Reply(self.body, self.built)


class Reply:
    status_code = 200

    def __init__(self, body, built):
        self.body, self.headers = body, {"Content-Length": str(len(body)), "Last-Modified": built.strftime("%a, %d %b %Y %H:%M:%S GMT")}

    def iter_content(self, chunk_size):
        yield self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


out = open(HERE / "out_replay.txt", "w", encoding="utf-8", newline="\n")
say = lambda *a: (print(*a), print(*a, file=out))
say(f"회사 {len(keep):,}곳(유니버스 {len(inside):,}) · 재생 자료 {sum(map(len, filers.values())):,}행 · 대상 기간을 모르는 NT {no_period}건\n")
heads = {c: None for c in filers}
path, told, chars, load_s, same = WORK / "us_events.db", C.Counter(), [], [], True
day = FIRST
while day <= LAST + L.DAY:
    if day.weekday() in (1, 2, 3, 4, 5):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for c, rows in filers.items():
                col = [list(x) for x in zip(*(r for r in rows if r[2] < day.isoformat()))] or [[] for _ in range(7)]
                z.writestr(f"CIK{c:010d}.json", json.dumps({"cik": str(c), "filings": {"recent": {**dict(zip(("accessionNumber", "form", "filingDate", "acceptanceDateTime", "items", "primaryDocument", "reportDate"), col)), "size": [1] * len(col[0])}}}))
        start, tick = dt.datetime(day.year, day.month, day.day, 8, 45, tzinfo=dt.timezone.utc), itertools.count()
        session = (day - L.DAY).strftime("%Y%m%d")
        os.environ["US_SESSION_DATE"] = session
        with redirect_stdout(io.StringIO()):
            L.collect(WORK, Sec(buf.getvalue(), start - dt.timedelta(hours=1)), clock=lambda: start + dt.timedelta(seconds=next(tick)), tmp_dir=WORK, budget=0)
        rk = {B.sym(s): r for s, r in ranks[max(d for d in ranks if d <= session)].items()}
        h, t0 = hashlib.sha256(path.read_bytes()).digest(), time.time()
        res = B.load(path, rk, session)
        load_s.append(time.time() - t0)
        same &= h == hashlib.sha256(path.read_bytes()).digest()
        assert res["status"] == "ok", res
        text = B.lines(res, rk)
        chars.append(sum(len(re.sub(r"<[^>]+>", "", x)) + 1 for x in text))
        for b in res["news"]:
            told[b["kind"], b["why"]] += b["n_new"] if b["why"] == "new" else 1
        n = C.Counter((b["kind"], b["level"]) for v in {id(b): b for bs in res["badges"].values() for b in bs}.values() for b in [v])
        say(f"{session} 배지 " + " · ".join(f"{k}/{lv} {x}" for (k, lv), x in sorted(n.items())))
        for x in text:
            say("    " + re.sub(r"<[^>]+>", "", x))
    day += L.DAY

e = L.open_ro(path)
say("\n── 결산 ──")
say(f"실행 {len(chars)}회 · 알림 줄이 있던 날 {sum(c > 0 for c in chars)} · 하루 글자 수 중앙 {statistics.median(chars):.0f} · 최대 {max(chars)} · 읽기 {max(load_s):.2f}초 이하 · 원장 해시 앞뒤 {'같음' if same else '달라짐!'} · 상태 {dict(e.execute('SELECT status, COUNT(*) FROM ledger_run GROUP BY 1'))}")
# 배지 코드와 따로 센 기대값: 그날 순위에 있던 회사의 live 공시. 알리지 않은 것은 이유까지 센다
tick_of = C.defaultdict(set)
for c, t, _ in every:
    tick_of[c].add(B.sym(t))
want, skip, counted = C.Counter(), C.Counter(), set()
for a, c, form, filed, items, tk, sess in e.execute("SELECT accession_no, cik, form, filing_date, item_codes, tickers, session_date FROM event_ledger JOIN ledger_run USING (run_id) WHERE seen_mode='live'"):
    rk = {B.sym(s) for s in ranks[max(d for d in ranks if d <= sess)]}
    k = "OFFER" if form == "424B5" else "LATE" if form in ("NT 10-K", "NT 10-Q") else "402" if form.startswith("8-K") and "4.02" in items.split(",") else None
    if not k or not tick_of[c] & rk:
        continue
    want[k] += 1
    now = {B.sym(t) for t in tk.split(",")} & rk
    twin = {(t, a) for t in now} & counted
    counted |= {(t, a) for t in now}
    if twin:
        skip[k, "CIK 가 둘인 회사의 같은 공시"] += 1
    elif not now:
        skip[k, "순위는 옛 종목코드 · 원장은 새 코드"] += 1
    elif k == "LATE" and e.execute("SELECT 1 FROM event_ledger JOIN ledger_run USING (run_id) WHERE cik=? AND form=? AND filing_date>=? AND session_date<=?", (c, form[3:], filed, sess)).fetchone():
        skip[k, "처음 본 실행에 보고서도 이미 있음"] += 1
new = {k: v for (k, w), v in told.items() if w == "new"}
say(f"알린 공시 {dict(told)}\n따로 센 유니버스 live 공시 {dict(want)} · 알리지 않은 까닭 {dict(skip)}")
ok = all(want[k] - sum(v for (j, _), v in skip.items() if j == k) == new.get(k, 0) for k in want)
say(f"맞음: {'예 — 빠짐 · 되풀이 0' if ok else '아니오'}")
say(f"전체 {time.time() - t_all:.0f}초")
sys.exit(0 if ok and same else 1)
