# -*- coding: utf-8 -*-
"""통합본 재생 — 2026-08-11 ~ 09-30 을 실제 수집기(적용한 사본)로 날마다 돌리며 ① 티커로 이은 배지와 CIK 로 이은 배지 ② 채권 제외 전후의 알림 줄을 견준다. 네트워크 0.
사용: python p02_replay.py <정본 사본 폴더> <버리는 작업 폴더> → out_replay.txt   (약 1분. 앞 두 연구가 받아 둔 raw/ 가 있어야 한다)
8-K · 10-K · 10-Q 는 정본의 실제 목록, 424B5 · NT 는 M4 의 색인. 424B5 본문은 받아 둔 것만 있고(그날 상위 200 안은 모두 있다) 없는 것은 503 으로 답해 '미구분'으로 남는다.
지어낸 것: 424B5 · NT 의 접수 시각과 파일명, 색인 페이지가 없는 NT 의 대상 기간(빈칸). 
회사 표(cik_ticker)는 그날의 모습으로 되돌려 쓴다(as_of): 지금 판을 그대로 쓰면 원장의 티커 칸에 그날은 아직 없던 새 코드가 적혀, 티커 매칭이 실제보다 많이 놓치는 것처럼 보인다.
새 코드가 언제 생겼는지는 우리 상장 목록(listing_daily, 2026-07-12 ~)에 처음 나온 날로 본다. 표에는 코드마다 '마지막으로 확인된 날'만 있다."""
import collections as C
import contextlib
import datetime as dt
import io
import itertools
import json
import os
import re
import sqlite3
import sys
import time
import zipfile
from pathlib import Path

import apply_copy as A

d, L, S, B = A.use()
sys.path.append(str(A.ROOT / "research/m4_8k_sensor_20261227"))
from common import RAW                       # noqa: E402
from dbx import load_idx                     # noqa: E402

FIRST, LAST = dt.date(2026, 8, 11), dt.date(2026, 9, 30)
SRC, WORK = Path(sys.argv[1]), Path(sys.argv[2])
BODIES = (Path(RAW) / "424b5", A.ROOT / "research/m4_424b5_stage2_20261231/raw")
iso = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:8]}"
plain = lambda s: re.sub(r"<[^>]+>", "", s)


class Reply:
    def __init__(self, status, body=b"", headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}

    def iter_content(self, chunk_size):
        yield from (self.body[i:i + chunk_size] for i in range(0, len(self.body), chunk_size))

    __enter__ = lambda self: self
    __exit__ = lambda self, *a: None


class Fake:
    """requests.Session 자리 — 묶음과 받아 둔 본문만 준다."""
    def get(self, url, **k):
        path = url.split("sec.test", 1)[1]
        if path == L.ZIP_PATH:
            return Reply(200, self.zip, {"Content-Length": str(len(self.zip)), "Last-Modified": self.built.strftime("%a, %d %b %Y %H:%M:%S GMT")})
        a = path.split("/")[-2]
        acc = f"{a[:10]}-{a[10:12]}-{a[12:]}"
        body = next((p for r in BODIES for p in sorted((r / acc).glob("*")) if p.name != "index.htm"), None)
        return Reply(200, body.read_bytes()) if body else Reply(503)


def as_of(rows, day, born):
    """지금의 cik_ticker → day 에 있었을 표. 그 뒤에 처음 상장 목록에 나온 코드는 빼고, 그날 뒤까지 확인된 코드의 갱신일은 그날로 되돌린다."""
    d8, day = day.strftime("%Y%m%d"), day.isoformat()
    return [(c, t, n, min(u, day)) for c, t, n, u in rows if born.get(B.sym(t), "") <= d8]


def main():
    t_all = time.time()
    WORK.mkdir(parents=True, exist_ok=True)
    for n in ("us_events.db", "us_fundamentals.db", "us_mines.json"):
        (WORK / n).unlink(missing_ok=True)
    os.environ.pop("GITHUB_ENV", None)
    f, o = L.open_ro(SRC / "us_fundamentals.db"), L.open_ro(SRC / "us_ohlcv.db")
    ranks = C.defaultdict(dict)
    for day, s, r in o.execute("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date BETWEEN '20260801' AND '20261005'"):
        ranks[day][B.sym(s)] = r
    lo, hi = (FIRST - dt.timedelta(days=30)).isoformat(), LAST.isoformat()
    every, uni = f.execute("SELECT cik, ticker, name, updated FROM cik_ticker").fetchall(), set().union(*ranks.values())
    inside = {c for c, t, _, _ in every if B.sym(t) in uni}
    keep = inside | set(sorted({c for c, *_ in every} - inside)[::6][:800])          # 유니버스 밖이 걸러지는지도 본다
    m = sqlite3.connect(WORK / "us_fundamentals.db")
    m.execute("CREATE TABLE cik_ticker (cik, ticker, name, updated)")
    table = [r for r in every if r[0] in keep]
    born = {B.sym(s): x for s, x in L.open_ro(SRC / "us_seed.db").execute("SELECT symbol, MIN(date) FROM listing_daily GROUP BY symbol")}
    m.execute("CREATE TABLE xbrl_meta (key, value)")
    m.commit()
    filers = {c: [] for c in keep}
    for c, a, form, filed, acc, items, rp in f.execute("SELECT cik, accn, form, filed, accepted, items, report_date FROM earnings_events WHERE filed BETWEEN ? AND ?", (lo, hi)):
        if c in keep:
            filers[c].append((a, form, filed, acc, items or "", "main.htm", rp or ""))
    for a, c, filed in f.execute("SELECT DISTINCT accn, issuer_cik, filed FROM insider_tx WHERE filed BETWEEN ? AND ?", (lo, hi)):
        if c in keep:
            filers[c].append((a, "4", filed, f"{filed}T21:30:00.000Z", "", "xslF345X06/form4.xml", ""))
    for r in load_idx({"424B5", "NT 10-K", "NT 10-Q", "NT 10-K/A", "NT 10-Q/A"}, 2026):
        if r["cik"] in keep and lo <= iso(r["filed"]) <= hi:
            p, rp = Path(RAW, "nt", r["accn"], "index.htm"), ""
            if p.exists():
                rp = re.search(r"Period of Report</div>\s*<div class=\"info\">([\d-]+)<", p.read_text(encoding="utf-8", errors="replace")).group(1)
            filers[r["cik"]].append((r["accn"], r["form"], iso(r["filed"]), iso(r["filed"]) + "T21:00:00.000Z", "", "main.htm", rp))

    web, now, days = Fake(), {}, []
    L.load_universe = lambda p: set(now["rk"])
    B.ranks_from_db = lambda p: now["rk"]
    day = FIRST
    while day <= LAST + L.DAY:
        if day.weekday() in (1, 2, 3, 4, 5):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                for c, rows in filers.items():
                    col = [list(x) for x in zip(*(r for r in rows if r[2] < day.isoformat()))] or [[] for _ in range(7)]
                    z.writestr(f"CIK{c:010d}.json", json.dumps({"cik": str(c), "filings": {"recent": {**dict(zip(("accessionNumber", "form", "filingDate", "acceptanceDateTime", "items", "primaryDocument", "reportDate"), col)), "size": [1] * len(col[0])}}}))
            start, tick, fast = dt.datetime(day.year, day.month, day.day, 8, 45, tzinfo=dt.timezone.utc), itertools.count(), itertools.count()
            web.zip, web.built = buf.getvalue(), start - dt.timedelta(hours=1)
            session = (day - L.DAY).strftime("%Y%m%d")
            now["rk"] = rk = ranks[max(x for x in ranks if x <= session)]
            os.environ["US_SESSION_DATE"] = session
            m.execute("DELETE FROM cik_ticker")
            m.executemany("INSERT INTO cik_ticker VALUES (?,?,?,?)", as_of(table, day, born))
            m.commit()
            sec = L.Sec("offline", base="https://sec.test", session=web, sleep=lambda s: None, mono=lambda: next(fast) * 1e-4)
            with contextlib.redirect_stdout(io.StringIO()):
                L.collect(WORK, sec, clock=lambda: start + dt.timedelta(seconds=next(tick)), tmp_dir=WORK, budget=0)
                own = B.read_owners(WORK / "us_fundamentals.db", rk)
                a, b = B.load(WORK / "us_events.db", rk, session), B.load(WORK / "us_events.db", rk, session, own)
                assert a["status"] == b["status"] == "ok", (a, b)
                keep_quiet, B.QUIET = B.QUIET, set()
                loud = B.lines(b, rk)
                B.QUIET = keep_quiet
            page = json.loads((WORK / "us_mines.json").read_text(encoding="utf-8"))["badges"]
            assert page == json.loads(json.dumps(b["badges"])), "us_mines.json 이 알림과 다른 배지를 담았다"
            days.append(dict(session=session, rk=rk, own=own, a=a, b=b, ticker=[plain(x) for x in B.lines(a, rk)], cik=[plain(x) for x in B.lines(b, rk)], loud=[plain(x) for x in loud]))
        day += L.DAY

    say = A.Tee("out_replay.txt")
    say(f"회사 {len(keep):,}곳(유니버스 {len(inside):,}) · 재생 자료 {sum(map(len, filers.values())):,}행 · 실행 {len(days)}회")
    say("\n== 1. 채권 제외 결정이 알림을 어떻게 바꾸나(위 = 빼지 않으면, 아래 = 결정대로)")
    for x in days:
        if x["loud"] != x["cik"]:
            say(x["session"])
            for tag, v in (("   전 ", x["loud"]), ("   후 ", x["cik"])):
                say(tag + ("  ⏎  ".join(v) or "(줄 없음)"))
    news = [(x["session"], n) for x in days for n in x["b"]["news"]]
    top = [n for _, n in news if n["kind"] == "OFFER" and n["rank"] <= B.OFFER_RANK_MAX]
    count = C.Counter(k for n in top for k in C.Counter(n["new_kinds"]).elements())
    has = lambda v: any("424B5" in t for t in v)
    say(f"상위 200 의 새 424B5 {sum(count.values())}건 {dict(count.most_common())} · 424B5 줄이 있던 날 {sum(has(x['loud']) for x in days)} → {sum(has(x['cik']) for x in days)}")
    silent = [(x["session"], n["symbol"], B.day(n["filed"])) for x in days for n in x["b"]["news"] if n["kind"] == "OFFER" and n["rank"] <= 200 and set(n["new_kinds"]) == {"debt"}]
    kept = sum(any(b["kind"] == "OFFER" and b.get("kinds", {}).get("debt") for b in next(y for y in days if y["session"] == s)["b"]["badges"][t]) for s, t, _ in silent)
    say(f"알림에서 빠진 '채권뿐인' 소식 {len(silent)}건 — 그날의 us_mines.json 에 채권으로 남아 있는 것 {kept}건")

    say("\n== 2. 티커로 이을 때와 CIK 로 이을 때")
    acc = lambda r: {(n["symbol"], n["kind"], n["why"], u.split("/")[-2]) for n in r["news"] for u in n["docs"][-max(n["n_new"], 1):]}
    lost = gained = 0
    for x in days:
        g, q = sorted(acc(x["b"]) - acc(x["a"])), sorted(acc(x["a"]) - acc(x["b"]))
        gained, lost = gained + len(g), lost + len(q)
        for t, k, why, a in g:
            say(f"  {x['session']} CIK 로만 잡힌 소식: {t}({x['rk'][t]}위) {k} {a}")
        for t, k, why, a in q:
            say(f"  {x['session']} 티커로만 잡힌 소식: {t}({x['rk'][t]}위) {k} {a}")
    diff_days = [x["session"] for x in days if x["ticker"] != x["cik"]]
    say(f"새 소식: CIK 로만 {gained}건 · 티커로만 {lost}건 · 텔레그램 줄이 달라진 날 {len(diff_days)}일 {diff_days}")
    nb = lambda r: {(t, b["kind"], b["filed"]) for t, v in r["badges"].items() for b in v}
    say(f"배지(종목 × 날): 티커 {sum(len(nb(x['a'])) for x in days):,} · CIK {sum(len(nb(x['b'])) for x in days):,} · CIK 에만 {sum(len(nb(x['b']) - nb(x['a'])) for x in days)} · 티커에만 {sum(len(nb(x['a']) - nb(x['b'])) for x in days)}")

    # 배지 코드와 따로 만든 기대 목록: 그날 순위에 있던 종목을 그날의 회사 표에서 한 번이라도 쓴 회사의 live 공시. (세션, 접수번호)끼리 맞춘다
    e = L.open_ro(WORK / "us_events.db")
    by_day, want, skip, seen = {x["session"]: x for x in days}, C.defaultdict(set), C.Counter(), set()
    tick_of = {}
    for x in days:
        tick_of[x["session"]] = t_ = C.defaultdict(set)
        for c, tk, _, _ in as_of(table, dt.datetime.strptime(x["session"], "%Y%m%d").date() + L.DAY, born):
            t_[c].add(B.sym(tk))
    for a, c, form, filed, items, sess in e.execute("SELECT accession_no, cik, form, filing_date, item_codes, session_date FROM event_ledger JOIN ledger_run USING (run_id) WHERE seen_mode='live'"):
        k = "OFFER" if form == "424B5" else "LATE" if form in ("NT 10-K", "NT 10-Q") else "402" if form == "8-K" and "4.02" in items.split(",") else None
        if not k or not tick_of[sess][c] & set(by_day[sess]["rk"]):
            continue
        if (sess, a) in seen:
            skip[k, "CIK 가 둘인 회사의 같은 공시"] += 1
        elif k == "LATE" and e.execute("SELECT 1 FROM event_ledger JOIN ledger_run USING (run_id) WHERE cik=? AND form=? AND filing_date>=? AND session_date<=?", (c, form[3:], filed, sess)).fetchone():
            skip[k, "처음 본 실행에 보고서도 이미 있음"] += 1
        else:
            want[k].add((sess, a.replace("-", "")))
        seen.add((sess, a))
    told, twice, many = C.defaultdict(set), 0, 0
    for s, n in news:
        if n["why"] != "new":
            continue
        got = {(s, u.split("/")[-2]) for u in n["docs"][-n["n_new"]:]}      # docs 는 배지마다 최근 3건까지만 담는다
        many += max(n["n_new"] - len(got), 0)
        twice += len(told[n["kind"]] & got)
        told[n["kind"]] |= got
    miss, extra = {k: sorted(want[k] - told[k]) for k in want}, {k: sorted(told[k] - want[k]) for k in told}
    ok = not twice and not any(extra.values()) and sum(map(len, miss.values())) == many
    say(f"\n따로 만든 기대 목록과 접수번호로 대조: 기대 {({k: len(v) for k, v in want.items()})} · 알린 것 {({k: len(v) for k, v in told.items()})} · 기대에 없던 것 {sum(map(len, extra.values()))} · 두 번 알린 것 {twice} · 알린 것에서 못 찾은 것 {sum(map(len, miss.values()))}(한 회사가 하루 4건 이상이라 링크가 잘린 것 {many})")
    say(f"알리지 않은 까닭 {dict(skip)} · 연장기한 넘김 소식 {sum(n['why'] == 'overdue' for _, n in news)}건은 이 대조에 없다(시험이 본다) → {'맞음' if ok else '안 맞음! ' + str(miss) + str(extra)}")
    say(f"수집기의 무결성 검사 {'통과' if not L.audit(e) and L.schema_of(e) == L.expected_schema() else '실패!'} · event_text {L.counts(e)['event_text']}행")
    print(f"전체 {time.time() - t_all:.0f}초")
    return 0 if ok and not lost else 1


if __name__ == "__main__":
    sys.exit(main())
