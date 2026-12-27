"""원장 스키마 v1 의 잠금 동작 시험과 1년치 용량 모의 — 네트워크 0, 정본 DB 는 읽기 전용.
사용: python -I m03_schema_size_sim.py <us_fundamentals.db> <임시 폴더>
8-K 행은 정본의 실제 12개월(2025-12 ~ 2026-11), Form 4 의 P·S 행은 insider_tx 실제 12개월(2025-10 ~ 2026-09)을 옮겨 담는다.
P·S 가 없는 Form 4 와 다른 양식의 행은 접수번호 · 시각을 지어내 채운다(용량 어림용 — 내용은 자료가 아니다)."""
import gzip, multiprocessing as mp, random, shutil, sqlite3, sys, time
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
SQL = (HERE / "schema_v1.sql").read_text(encoding="utf-8")
def make(path, no_replace=True):
    con = sqlite3.connect(path); con.executescript(SQL)
    if not no_replace:                       # 셋째 잠금이 왜 필요한지 보이려고 일부러 뗀 판
        con.execute("DROP TRIGGER event_ledger_no_replace")
    con.commit(); return con
COL = "accession_no,cik,event_type,form,tickers,ticker_map_date,filing_date,accepted_at,item_codes,report_date,primary_doc,size_bytes,first_seen_at,seen_mode,run_id"
INS = f"INSERT INTO event_ledger ({COL}) VALUES ({','.join('?'*15)})"
def lock_test():
    row = ("0001140361-26-049485", 320193, "F4", "4", "AAPL", "2026-12-22", "2026-12-23", "2026-12-23T23:31:00.000Z", "", "2026-12-22", "xslF345X06/form4.xml", 4821, "2026-12-29T08:47:00Z", "live", "20261229T081708Z")
    again = row[:12] + ("2027-01-05T08:47:00Z", "live", "20270105T081708Z")
    get = lambda c: c.execute("SELECT first_seen_at, source_url FROM event_ledger").fetchall()
    rep = INS.replace("INSERT INTO", "INSERT OR REPLACE INTO")
    a = make(":memory:", no_replace=False); a.execute(INS, row); a.execute(rep, again)
    print("수정 · 삭제 잠금만 있을 때 INSERT OR REPLACE 뒤:", get(a)[0][0], "← 처음 본 시각이 덮였다" if get(a)[0][0] != row[12] else "(유지)")
    c = make(":memory:"); c.execute(INS, row); n = c.execute(INS, again).rowcount; c.execute(rep, again)
    print("잠금 셋을 다 걸었을 때: 같은 키 INSERT 로 는 행", n, "· INSERT OR REPLACE 뒤", get(c))
    def tried(label, sql, args=()):
        try: r = c.execute(sql, args).rowcount; print(f"  {label}: 오류 없음, {r}행")
        except sqlite3.IntegrityError as e: print(f"  {label}: 막힘 → {e}")
    tried("수정", "UPDATE event_ledger SET first_seen_at='x'"); tried("삭제", "DELETE FROM event_ledger")
    bad = lambda i, v: ("x" + row[0][1:],) + row[1:i] + (v,) + row[i + 1:]
    tried("접수일이 비었을 때 INSERT", INS, bad(6, None)); tried("  같은 것을 INSERT OR IGNORE", INS.replace("INSERT INTO", "INSERT OR IGNORE INTO"), bad(6, None))
    tried("접수일이 20261223 꼴", INS, bad(6, "20261223")); tried("CIK 가 글자", INS, bad(1, "abc")); tried("모르는 seen_mode", INS, bad(13, "Live"))
    tried("같은 접수번호 · 다른 CIK(공동 제출)", INS, (row[0], 999) + row[2:])
    T = "INSERT INTO event_text (accession_no,kind,producer,producer_ver,source_doc,part,content,created_at,run_id) VALUES (?,?,?,?,?,?,?,?,?)"
    for part in ("2.02", "5.02"): tried(f"한 공시의 발췌 {part}", T, (row[0], "raw_snippet", "rule", "1", "form8k.htm", part, "…", row[12], row[14]))
    R = "INSERT INTO ledger_run (run_id,listed_at,status,settled_date) VALUES (?,?,?,?)"
    tried("확정일이 20261228 꼴", R, (row[14], row[12], "ok", "20261228")); tried("확정일이 바른 꼴", R, (row[14], row[12], "ok", "2026-12-28"))
    tried("원문 시각에 Z 가 없음", "INSERT INTO form4_filing (accession_no,issuer_cik,fetched_at,parser_ver,run_id) VALUES ('a',1,'2026-12-29 03:50 ET','1','r')")
    Q = "INSERT INTO fetch_queue (accession_no,kind,cik,queued_at) "
    tried("한 공시가 두 상장사에 실림 → 대기열에 그대로 두 번", Q + "SELECT accession_no,'form4_xml',cik,first_seen_at FROM event_ledger WHERE event_type='F4'")
    tried("  접수번호로 묶고 이미 있는 것은 빼고", Q + "SELECT accession_no,'form4_xml',MIN(cik),MIN(first_seen_at) FROM event_ledger e WHERE event_type='F4' AND NOT EXISTS (SELECT 1 FROM fetch_queue q WHERE q.accession_no=e.accession_no) AND NOT EXISTS (SELECT 1 FROM form4_filing f WHERE f.accession_no=e.accession_no) GROUP BY accession_no")
    print("  잠금 수:", c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0])
def size_sim(src, tmp, which):
    s = sqlite3.connect(f"file:{Path(src).as_posix()}?mode=ro", uri=True); rnd = random.Random(7)
    tick = {}
    for k, t in s.execute("SELECT cik,ticker FROM cik_ticker ORDER BY 1,2"): tick.setdefault(k, []).append(t)
    tick = {k: ",".join(v) for k, v in tick.items()}; ck = list(tick)
    days = [d for (d,) in s.execute("SELECT DISTINCT filed FROM earnings_events WHERE filed BETWEEN '2025-12-01' AND '2026-11-30'")]
    seen = lambda d: (d + "T08:47:00Z", "live", d.replace("-", "") + "T084700Z")
    ek = [(a, c, "8K", f, tick.get(c), "2026-12-22", d, ac, it, rp, f"form8k-{rnd.randrange(10**8)}.htm", rnd.randrange(10**6), *seen(d)) for c, a, f, d, ac, it, rp in
          s.execute("SELECT cik,accn,form,filed,accepted,items,report_date FROM earnings_events WHERE form LIKE '8-K%' AND filed BETWEEN '2025-12-01' AND '2026-11-30'")]
    def fake(form, typ, n, doc):
        out = []
        for _ in range(n):
            d = rnd.choice(days); c = rnd.choice(ck)
            out.append((f"{rnd.randrange(10**10):010d}-26-{rnd.randrange(10**6):06d}", c, typ, form, tick[c], "2026-12-22", d, f"{d}T{rnd.randrange(11,24):02d}:{rnd.randrange(60):02d}:{rnd.randrange(60):02d}.000Z", "", d, doc.format(rnd.randrange(10**8)), rnd.randrange(10**5), *seen(d)))
        return out
    tx = s.execute("SELECT accn,trans_date,code,shares,price,shares_after,filed,issuer_cik,symbol,owner_cik,is_officer,is_director,is_tenpct FROM insider_tx WHERE filed BETWEEN '2025-10-01' AND '2026-09-30'").fetchall()
    head = {}
    for r in tx: head.setdefault(r[0], r)
    N4 = 176_689                       # sec_counts/form4_weekly.json 의 합(검색 색인 1년, 4 · 4/A)
    f4 = [(a, r[7] or 0, "F4", "4", tick.get(r[7]), "2026-12-22", r[6], r[6] + "T21:31:07.000Z", "", r[1], "xslF345X06/form4.xml", 9000, *seen(r[6])) for a, r in head.items()]
    f4 += fake("4", "F4", N4 - len(f4), "xslF345X06/wk-form4_{}.xml")
    core = ek + f4 + fake("5", "F5", 1132, "xslF345X06/form5_{}.xml") + fake("424B5", "OFFER", 3143, "d{}d424b5.htm") + fake("S-3", "SHELF", 1695, "d{}ds3.htm") + fake("NT 10-Q", "LATE", 1724, "nt{}.htm")
    wide = fake("6-K", "OTHER", 28076, "f6k{}.htm") + fake("144", "OTHER", 40000, "xsl144X01/primary_doc{}.xml") + fake("10-Q", "OTHER", 21469, "q{}.htm") + fake("SCHEDULE 13D", "OTHER", 5322, "xsl13d/primary_doc{}.xml")
    def build(name, rows, detail):
        p = Path(tmp) / name; p.unlink(missing_ok=True); con = make(p); con.executemany(INS, rows); con.commit()
        con.execute("VACUUM"); base = p.stat().st_size
        if detail:
            con.executemany("INSERT INTO form4_filing VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [(r[0], r[1], (r[4] or "").split(",")[0], "4", r[9], None, 0, 0, 1, "A1,F1", r[12], "1", r[14]) for r in f4])
            con.executemany("INSERT INTO form4_owner VALUES (?,?,?,?,?,?,?)", [(r[0], rnd.randrange(10**7), 1, 0, 0, 0, "Chief Financial Officer") for r in f4])
            n = {}; T = []
            for r in tx: n[r[0]] = n.get(r[0], 0) + 1; T.append((r[0], n[r[0]], r[1], r[2], "A" if r[2] == "P" else "D", r[3], r[4], r[5], "D", "Common Stock"))
            con.executemany("INSERT INTO form4_tx VALUES (?,?,?,?,?,?,?,?,?,?)", T); con.commit(); con.execute("VACUUM")
        full = p.stat().st_size; cnt = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("event_ledger", "form4_filing", "form4_owner", "form4_tx")}
        con.close(); gz = p.with_suffix(".gz")
        with open(p, "rb") as i, gzip.open(gz, "wb", 6) as o: shutil.copyfileobj(i, o)
        print(f"{name}: 원장만 {base/1e6:.1f}MB · 상세 포함 {full/1e6:.1f}MB · gzip -6 {gz.stat().st_size/1e6:.1f}MB · {cnt}")
    {"core": lambda: build("core.db", core, True), "list": lambda: build("core_list_only.db", core, False), "wide": lambda: build("wide.db", core + wide, True)}[which]()
if __name__ == "__main__":
    t = time.time(); print("sqlite", sqlite3.sqlite_version); lock_test()
    ps = [mp.Process(target=size_sim, args=(sys.argv[1], sys.argv[2], w)) for w in ("core", "list", "wide")]
    [p.start() for p in ps]; [p.join() for p in ps]; print(f"{time.time()-t:.0f}초")
