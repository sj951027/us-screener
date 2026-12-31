# 공시 원장: 응답 형식이 바뀐 날을 정상으로 끝내는 경로 재현 (네트워크 0, 임시 폴더만 씀)
import sys, os, io, json, sqlite3, tempfile, contextlib, zipfile, datetime as dt
from pathlib import Path
REPO = __import__("pathlib").Path(__file__).resolve().parents[3].as_posix()
sys.path.insert(0, REPO)
import us_event_ledger_collector as L
import us_notify_test as N
UTC = dt.timezone.utc
CIKS = list(range(1001, 1061))          # 60개 회사
FORMS = [("4", ""), ("8-K", "2.02,9.01"), ("424B5", ""), ("S-3", ""), ("NT 10-Q", ""), ("SCHEDULE 13D", ""), ("10-Q", "")]
bdays = lambda a, b: [a + dt.timedelta(i) for i in range((b - a).days + 1) if (a + dt.timedelta(i)).weekday() < 5 and (a + dt.timedelta(i)) != dt.date(2026, 12, 25) and (a + dt.timedelta(i)) != dt.date(2026, 11, 26)]
def rows(cik, last, rename={}):
    out, n = [], 0
    for d in bdays(dt.date(2026, 11, 9), last):
        for i, (f, it) in enumerate(FORMS):
            n += 1
            f2 = rename.get(f, f) if d == last else f
            out.append((f"{cik:010d}-26-{n:06d}", f2, d.isoformat(), f"{d}T21:{i:02d}:00.000Z", it, "xslF345X06/form4.xml" if f == "4" else "d.htm"))
    return out
class R:
    def __init__(s, body, code=200, h=None): s.body, s.status_code, s.headers = body, code, h or {}
    def __enter__(s): return s
    def __exit__(s, *a): pass
    def iter_content(s, chunk_size): yield s.body
    @property
    def content(s): return s.body
class Sess:
    def __init__(s, z, built, xml): s.z, s.built, s.xml = z, built, xml
    def get(s, url, **k):
        if url.endswith("submissions.zip"): return R(s.z, h={"Last-Modified": s.built})
        x = s.xml(url)
        return x if isinstance(x, R) else R(x)
def make_zip(last, rename={}, drop=(), skip=(), td=None):
    p = Path(td) / "z.zip"
    L.fixture_zip(p, {c: rows(c, last, rename) for c in CIKS if c not in skip})
    if drop:                                    # 곁가지 칸 이름이 바뀌어 사라진 모양
        q = Path(td) / "z2.zip"
        with zipfile.ZipFile(p) as a, zipfile.ZipFile(q, "w") as b:
            for n in a.namelist():
                d = json.loads(a.read(n))
                for k in drop: d["filings"]["recent"].pop(k)
                b.writestr(n, json.dumps(d))
        p = q
    return p.read_bytes()
good_xml = lambda url: L.fixture_xml()
def run(td, day_utc, last, xml=good_xml, **kw):
    now = dt.datetime.fromisoformat(day_utc).replace(tzinfo=UTC)
    t = [now]
    def clock():
        t[0] += dt.timedelta(seconds=1); return t[0]
    built = now.replace(hour=5, minute=20).strftime("%a, %d %b %Y %H:%M:%S GMT")
    sec = L.Sec("test a@b.c", session=Sess(make_zip(last, td=td, **kw), built, xml), sleep=lambda s: None)
    env = Path(td) / "ghenv"; env.write_text("")
    os.environ.update(GITHUB_ENV=str(env), US_SESSION_DATE=last.strftime("%Y%m%d"))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try: L.collect(Path(td), sec, clock=clock, tmp_dir=td)
        except L.LedgerError as e: L.soft_fail(e)
    N.DATA_DIR = Path(td)
    return buf.getvalue(), env.read_text().strip() or "(없음)", N.ledger_health()[1]
def setup():
    td = tempfile.mkdtemp()
    c = sqlite3.connect(Path(td) / "us_fundamentals.db")
    c.execute("CREATE TABLE cik_ticker (cik INTEGER, ticker TEXT, title TEXT, updated TEXT)")
    c.executemany("INSERT INTO cik_ticker VALUES (?,?,?,'2026-12-29')", [(k, f"T{k}", "x") for k in CIKS])
    c.execute("CREATE TABLE xbrl_meta (key TEXT, value TEXT)"); c.execute("INSERT INTO xbrl_meta VALUES ('earnings_last_success','2027-01-05')")
    c.execute("CREATE TABLE earnings_events (cik INTEGER, accn TEXT, form TEXT, filed TEXT)")
    c.executemany("INSERT INTO earnings_events VALUES (?,?,?,?)", [(k, r[0], r[1], r[2]) for k in CIKS for r in rows(k, dt.date(2026, 12, 30)) if r[1] == "8-K"])
    c.commit(); c.close()
    run(td, "2026-12-30T08:36:30", dt.date(2026, 12, 29))     # 기준선
    return td
def q(td, sql): 
    c = sqlite3.connect(Path(td) / "us_events.db"); r = c.execute(sql).fetchall(); c.close(); return r
def show(name, td, res, *sqls):
    out, env, tg = res
    print(f"\n### {name}")
    print("\n".join("   | " + x for x in out.splitlines() if x.strip())[:1500])
    print("   GITHUB_ENV:", env, " · 텔레그램 점검 줄:", tg or "(없음)")
    for s in sqls: print("   SQL", s, "→", q(td, s))
D30 = dt.date(2026, 12, 30)
if __name__ == "__main__":
    td = setup(); show("0. 정상일(대조)", td, run(td, "2026-12-31T08:36:30", D30), "SELECT COUNT(*), SUM(item_codes='') FROM event_ledger WHERE event_type='8K' AND filing_date='2026-12-30'")
    td = setup(); show("1. submissions JSON 에서 items 칸이 사라짐", td, run(td, "2026-12-31T08:36:30", D30, drop=("items",)), "SELECT COUNT(*), SUM(item_codes='') FROM event_ledger WHERE event_type='8K' AND filing_date='2026-12-30'")
    td = setup(); show("2. 424B5 · S-3 · NT 10-Q · SCHEDULE 13D 이름이 바뀜", td, run(td, "2026-12-31T08:36:30", D30, rename={"424B5": "424B5X", "S-3": "FORM S-3", "NT 10-Q": "NT-10-Q", "SCHEDULE 13D": "SCHED 13D"}), "SELECT event_type, COUNT(*) FROM event_ledger WHERE filing_date='2026-12-30' GROUP BY 1")
    bad = lambda url: L.fixture_xml().replace(b"nonDerivativeTransaction", b"nonDerivativeTrans")
    td = setup(); show("3. Form 4 XML 의 거래 태그 이름이 바뀜", td, run(td, "2026-12-31T08:36:30", D30, xml=bad), "SELECT COUNT(*), SUM(codes='') FROM form4_filing", "SELECT COUNT(*) FROM form4_tx", "SELECT COUNT(*) FROM fetch_queue")
    td = setup(); show("3b. 다음 날 태그를 고쳐 다시 돌려도", td, (run(td, "2026-12-31T08:36:30", D30, xml=bad), run(td, "2027-01-01T08:36:30", dt.date(2026, 12, 31)))[1], "SELECT substr(run_id,1,8), COUNT(*), SUM(codes='') FROM form4_filing GROUP BY 1")
    td = setup(); show("4. 알던 회사 5곳의 파일이 묶음에서 빠짐", td, run(td, "2026-12-31T08:36:30", D30, skip=CIKS[:5]), "SELECT COUNT(DISTINCT cik) FROM event_ledger WHERE filing_date='2026-12-30'")
    td = setup(); show("5. 원문 서버가 전부 503", td, run(td, "2026-12-31T08:36:30", D30, xml=lambda u: R(b"", 503)), "SELECT COUNT(*), MAX(attempts) FROM fetch_queue")
    td = setup(); show("6. 원문 요청이 첫 건에서 403", td, run(td, "2026-12-31T08:36:30", D30, xml=lambda u: R(b"", 403)), "SELECT COUNT(*) FROM fetch_queue")
    td = setup()
    c = sqlite3.connect(Path(td) / "us_fundamentals.db"); c.execute("INSERT INTO earnings_events SELECT cik+500000, 'X'||accn, form, filed FROM earnings_events WHERE filed>='2026-12-21'"); c.commit(); c.close()
    show("7. 주간 8-K 대조가 크게 어긋남", td, run(td, "2026-12-31T08:36:30", D30))
