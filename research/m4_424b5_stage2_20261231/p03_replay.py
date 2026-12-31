# -*- coding: utf-8 -*-
"""알림 문구가 어떻게 바뀌나 — 실제 수집기(diff 적용 사본)로 2026-08-11 ~ 09-30 을 날마다 재생하며 고치기 전 · 후의 배지 문구를 나란히 적는다.
사용: python p03_replay.py <정본 사본 폴더> <버리는 작업 폴더> [fetch] → out_replay.txt
424B5 목록은 M4 의 색인, 본문은 받아 둔 것(raw/)이다. 본문이 없는 것은 503 으로 답해 '미구분'으로 남는다.
fetch = 재생이 달라고 했는데 없는 본문을 SEC 에서 받는다(건당 색인 1 + 본문 1, SEC_USER_AGENT 필수). 재생 자체는 네트워크 0.
앞 재생(m4_ledger_consumer m02)과 다른 점: 알림에 나올 수 있는 상위 200 의 본문만 받게 유니버스를 그날의 상위 200 으로 좁힌다. 8-K · NT 는 넣지 않는다(424B5 줄만 본다).
지어낸 것: 접수 시각 · 파일명. Form 4 와 8-K 는 하루 1건씩 채움용(영업일 판정에 필요)."""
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
import zipfile
from pathlib import Path

import patched

L, S, B = patched.use()
OLD_B = patched.original(patched.BADGES, "old_badges")
import common as M                     # noqa: E402
from dbx import load_idx               # noqa: E402

FIRST, LAST = dt.date(2026, 8, 11), dt.date(2026, 9, 30)
SRC, WORK, RAW = Path(sys.argv[1]), Path(sys.argv[2]), S.HERE / "raw"
M4RAW = Path(M.RAW) / "424b5"
iso = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:8]}"
plain = lambda s: re.sub(r"<[^>]+>", "", s)


def body_of(acc):
    for root in (M4RAW, RAW):
        for p in sorted((root / acc).glob("*")):
            if p.name != "index.htm":
                return p.read_bytes()
    return None


def download(missing):
    """{접수번호: CIK} → raw/ 에 앞 128KB 만. 색인 페이지로 파일명을 알아낸다(재생 자료에는 진짜 파일명이 없다)."""
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not L.usable_agent(ua):
        sys.exit("SEC_USER_AGENT 가 없음 — 요청하지 않음")
    sec = L.Sec(ua)
    for acc, cik in sorted(missing.items()):
        kind, idx, _ = S.get_head(sec, f"/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{acc}-index.htm")
        if kind == "ok":
            doc = next((d[2] for d in M.index_docs(idx) if d[1].startswith("424B5")), None)
            kind, body, _ = S.get_head(sec, L.xml_url_path(cik, acc, doc))
        if kind == "blocked":
            sys.exit(f"SEC 가 막음 — 멈춤({sec.n}회)")
        if kind == "ok":
            (RAW / acc).mkdir(parents=True, exist_ok=True)
            (RAW / acc / doc).write_bytes(body)
        else:
            print("못 받음", acc, kind)
    print(f"받음: 문서 {len(missing)}건 · 요청 {sec.n}회")


class Reply:
    def __init__(self, status, body=b"", headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}

    def iter_content(self, chunk_size):
        yield from (self.body[i:i + chunk_size] for i in range(0, len(self.body), chunk_size))

    __enter__ = lambda self: self
    __exit__ = lambda self, *a: None


class Fake:
    """requests.Session 자리 — 묶음과 받아 둔 본문만 준다."""
    def __init__(self):
        self.asked, self.lack = C.Counter(), {}

    def get(self, url, **k):
        path = url.split("sec.test", 1)[1]
        if path == L.ZIP_PATH:
            return Reply(200, self.zip, {"Content-Length": str(len(self.zip)), "Last-Modified": self.built.strftime("%a, %d %b %Y %H:%M:%S GMT")})
        _, _, _, _, cik, a, _ = path.split("/")
        acc = f"{a[:10]}-{a[10:12]}-{a[12:]}"
        self.asked[acc] += 1
        b = body_of(acc)
        if b is None:
            self.lack[acc] = int(cik)
        return Reply(200, b) if b else Reply(503)


def replay():
    WORK.mkdir(parents=True, exist_ok=True)
    for n in ("us_events.db", "us_fundamentals.db"):
        (WORK / n).unlink(missing_ok=True)
    os.environ.pop("GITHUB_ENV", None)
    f, o = L.open_ro(SRC / "us_fundamentals.db"), L.open_ro(SRC / "us_ohlcv.db")
    ranks = C.defaultdict(dict)
    for d, s, r in o.execute("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date BETWEEN '20260801' AND '20261005'"):
        ranks[d][B.sym(s)] = r
    lo, hi = (FIRST - dt.timedelta(days=30)).isoformat(), LAST.isoformat()
    offers = [r for r in load_idx({"424B5"}, 2026) if lo <= iso(r["filed"]) <= hi]
    every = f.execute("SELECT cik, ticker, updated FROM cik_ticker").fetchall()
    uni = set().union(*ranks.values())
    keep = {r["cik"] for r in offers} & {c for c, t, _ in every if B.sym(t) in uni}
    filler = min({c for c, _, _ in every} - keep)
    m = sqlite3.connect(WORK / "us_fundamentals.db")
    m.execute("CREATE TABLE cik_ticker (cik, ticker, updated)")
    m.executemany("INSERT INTO cik_ticker VALUES (?,?,?)", [r for r in every if r[0] in keep or r[0] == filler])
    m.execute("CREATE TABLE xbrl_meta (key, value)")
    m.commit()
    m.close()
    filers = {c: [] for c in keep | {filler}}
    for r in offers:
        if r["cik"] in keep:
            filers[r["cik"]].append((r["accn"], "424B5", iso(r["filed"]), iso(r["filed"]) + "T21:00:00.000Z", "", "main.htm"))
    d = dt.date.fromisoformat(lo)
    while d <= LAST:                                 # 영업일마다 Form 4 · 8-K 가 있어야 확정일이 나아간다
        if d.weekday() < 5:
            filers[filler] += [(f"9999999999-26-{d:%m%d}{k:02d}", fm, d.isoformat(), f"{d}T21:00:00.000Z", "", "x.xml") for k, fm in ((4, "4"), (8, "8-K"))]
        d += L.DAY
    web, now = Fake(), {}
    L.load_universe = lambda p: {s for s, r in now["rk"].items() if r <= B.OFFER_RANK_MAX}
    rows, status = [], C.Counter()
    day = FIRST
    while day <= LAST + L.DAY:
        if day.weekday() in (1, 2, 3, 4, 5):
            session = (day - L.DAY).strftime("%Y%m%d")
            now["rk"] = ranks[max(x for x in ranks if x <= session)]
            z = io.BytesIO()
            with zipfile.ZipFile(z, "w") as zf:
                for c, rs in filers.items():
                    rs = [r for r in rs if r[2] < day.isoformat()]
                    col = [list(x) for x in zip(*rs)] or [[] for _ in range(6)]
                    zf.writestr(f"CIK{c:010d}.json", json.dumps({"cik": str(c), "filings": {"recent": {**dict(zip(("accessionNumber", "form", "filingDate", "acceptanceDateTime", "items", "primaryDocument"), col)), "reportDate": [""] * len(rs), "size": [1] * len(rs)}}}))
            web.zip, start, tick = z.getvalue(), dt.datetime(day.year, day.month, day.day, 8, 45, tzinfo=dt.timezone.utc), itertools.count()
            web.built = start - dt.timedelta(hours=1)
            os.environ["US_SESSION_DATE"] = session
            fake_t = itertools.count()
            sec = L.Sec("offline", base="https://sec.test", session=web, sleep=lambda s: None, mono=lambda: next(fake_t) * 1e-4)
            with contextlib.redirect_stdout(io.StringIO()):
                L.collect(WORK, sec, clock=lambda: start + dt.timedelta(seconds=next(tick)), tmp_dir=WORK, budget=0)
            db = WORK / "us_events.db"
            a, b = OLD_B.load(db, now["rk"], session), B.load(db, now["rk"], session)
            assert a["status"] == b["status"] == "ok", (a, b)
            strip = lambda r: sorted((n["symbol"], n["n_new"], tuple(n["docs"])) for n in r["news"])
            assert strip(a) == strip(b), "소식의 종목 · 건수가 달라짐"
            status.update(k for n in b["news"] if n["rank"] <= B.OFFER_RANK_MAX for k in C.Counter(n["new_kinds"]).elements())
            rows.append((session, [plain(x) for x in OLD_B.lines(a, now["rk"])], [plain(x) for x in B.lines(b, now["rk"])]))
        day += L.DAY
    return rows, status, web


def main():
    rows, status, web = replay()
    if web.lack and sys.argv[3:] == ["fetch"]:
        print(f"본문이 없는 문서 {len(web.lack)}건")
        download(web.lack)
        rows, status, web = replay()
    con = L.open_ro(WORK / "us_events.db")
    with open(S.HERE / "out_replay.txt", "w", encoding="utf-8", newline="\n") as fh:
        def say(*a):
            print(*a)
            print(*a, file=fh)
        for s, a, b in rows:
            if a or b:
                say(s)
                say("   전 " + (a[0] if a else "(줄 없음)"))
                say("   후 " + (b[0] if b else "(줄 없음 — 모두 채권)"))
        say("")
        say(f"실행 {len(rows)}회 · 424B5 줄이 있던 날 {sum(bool(a) for _, a, _ in rows)} → {sum(bool(b) for _, _, b in rows)} · 문구가 달라진 날 {sum(a != b for _, a, b in rows)}")
        say(f"상위 200 의 새 424B5 {sum(status.values())}건의 판정 {dict(status.most_common())}")
        say(f"본문을 달라고 한 문서 {len(web.asked)} · 받아 둔 것이 없어 미구분으로 남은 문서 {len(web.lack)} · 같은 문서를 두 번 받은 것 {sum(n > 1 for a, n in web.asked.items() if a not in web.lack)}")
        OLD = patched.original(patched.COLLECTOR, "old_collector")
        say(f"고치지 않은 수집기의 무결성 검사 {'통과' if OLD.schema_of(con) == OLD.expected_schema() and not OLD.audit(con) else '실패!'} · event_text {OLD.counts(con)['event_text']}행")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
