# -*- coding: utf-8 -*-
"""정본 사본으로 수집기를 끝까지 돌려 보는 오프라인 재생 — 네트워크 0, 실제 공시 목록 · 실제 상장 매핑, 원문 XML 은 insider_tx 의 실제 거래로 지어낸 것.
사용: python replay_real_db.py <us-screener-data 사본 폴더> <버리는 작업 폴더>
2026-09-10 ~ 09-30 을 화 ~ 토 새벽 실행 16회로 재생한다. 이 구간은 8-K(earnings_events)와 Form 4(insider_tx)가 둘 다 정본에 있다(기존 8종 양식과 P · S 가 있는 Form 4 만).
확인: 기존 DB 파일 해시가 앞뒤로 같은가 · 원장의 8-K 와 Form 4 거래가 정본과 개수까지 같은가 · 처음 본 시각이 접수일 다음 실행인가."""
import collections
import datetime as dt
import hashlib
import itertools
import json
import sqlite3
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import us_event_ledger_collector as L  # noqa: E402

FIRST, LAST = dt.date(2026, 9, 10), dt.date(2026, 9, 30)      # 재생할 접수일
SRC, WORK = Path(sys.argv[1]), Path(sys.argv[2])
UTC, D = dt.timezone.utc, dt.date.fromisoformat


def digest():
    return {p.name: hashlib.file_digest(open(p, "rb"), "sha256").hexdigest() for p in sorted(SRC.glob("*.db"))}


t_all, before = time.time(), digest()
f = L.open_ro(SRC / "us_fundamentals.db")
mapping = L.load_mapping(f)
lo, hi = (FIRST - dt.timedelta(days=20)).isoformat(), LAST.isoformat()
filers = {c: [] for c in mapping}
for cik, acc, form, filed, accepted, items in f.execute("SELECT cik, accn, form, filed, accepted, items FROM earnings_events WHERE filed BETWEEN ? AND ?", (lo, hi)):
    if cik in filers:
        filers[cik].append((acc, form, filed, accepted, items, "main.htm"))
tx, owner = collections.defaultdict(list), {}
for acc, issuer, own, d, code, sh, px, filed in f.execute("SELECT accn, issuer_cik, owner_cik, trans_date, code, shares, price, filed FROM insider_tx WHERE filed BETWEEN ? AND ?", (lo, hi)):
    tx[acc].append((d, code, sh, px))
    owner[acc] = (issuer, own, filed)
for acc, (issuer, own, filed) in owner.items():
    for cik in {issuer, own} & set(filers):                    # 신고인이 상장사면 그 회사 이력에도 실린다
        filers[cik].append((acc, "4", filed, f"{filed}T21:30:00.000Z", "", "xslF345X06/form4.xml"))


def xml(acc):
    issuer, own, _ = owner[acc]
    rows = "".join(f"<nonDerivativeTransaction><transactionDate><value>{d}</value></transactionDate><transactionCoding><transactionCode>{c}</transactionCode></transactionCoding><transactionAmounts>"
                   f"<transactionShares>{'' if sh is None else f'<value>{sh!r}</value>'}</transactionShares><transactionPricePerShare>{'' if px is None else f'<value>{px!r}</value>'}</transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>" for d, c, sh, px in tx[acc])
    return f"<ownershipDocument><documentType>4</documentType><issuer><issuerCik>{issuer}</issuerCik></issuer><reportingOwner><reportingOwnerId><rptOwnerCik>{own}</rptOwnerCik></reportingOwnerId></reportingOwner><nonDerivativeTable>{rows}</nonDerivativeTable></ownershipDocument>".encode()


class FakeSec(L.Sec):
    def __init__(self, zip_path, built):
        self.now = 0.0
        super().__init__("offline", session=self, sleep=self._sleep, mono=lambda: self.now)
        self.zip_path, self.built = zip_path, built

    def _sleep(self, s):
        self.now += s

    def request(self, path):
        return path

    def get(self, path, timeout=None, stream=False, redirects=False, **kw):
        if kw:                                                 # requests 자리에서 불림(headers · allow_redirects)
            self.now += 0.05
            return Reply(self.zip_path.read_bytes(), self.built) if path.endswith(L.ZIP_PATH) else Reply(xml("{}-{}-{}".format(*(lambda a: (a[:10], a[10:12], a[12:]))(path.split("/")[-2]))))
        return super().get(path, timeout, stream, redirects)


class Reply:
    status_code = 200

    def __init__(self, body, built=None):
        self.content = body
        self.headers = {"Content-Length": str(len(body)), **({"Last-Modified": built.strftime("%a, %d %b %Y %H:%M:%S GMT")} if built else {})}

    def iter_content(self, chunk_size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


# collect() 은 폴더 하나에서 읽고 쓴다 — 정본 사본의 DB 를 그대로 가리키는 하드 링크를 작업 폴더에 두고 원장만 거기에 만든다
WORK.mkdir(parents=True, exist_ok=True)
for name in ("us_fundamentals.db", "us_ohlcv.db"):
    if not (WORK / name).exists():
        (WORK / name).hardlink_to(SRC / name)
assert not (WORK / "us_events.db").exists(), "작업 폴더에 us_events.db 가 이미 있다"
print(f"상장 매핑 {len(mapping):,}곳 · 재생 자료 {sum(map(len, filers.values())):,}행(접수일 {lo} ~ {hi}) · Form 4 {len(owner):,}건")

day, runs = FIRST, 0
while day <= LAST + L.DAY:
    if day.weekday() in (1, 2, 3, 4, 5):                       # 화 ~ 토 08:17 UTC
        z = WORK / "src.zip"
        with zipfile.ZipFile(z, "w") as zf:
            for cik, rows in filers.items():
                rows = [r for r in rows if r[2] < day.isoformat()]
                cols = list(zip(*rows)) if rows else [()] * 6
                zf.writestr(f"CIK{cik:010d}.json", json.dumps({"cik": str(cik), "filings": {"recent": {**dict(zip(("accessionNumber", "form", "filingDate", "acceptanceDateTime", "items", "primaryDocument"), map(list, cols))), "reportDate": [""] * len(rows), "size": [1] * len(rows)}}}))
        start, tick, t0 = dt.datetime(day.year, day.month, day.day, 8, 45, tzinfo=UTC), itertools.count(), time.time()
        print(f"\n== {day} 실행")
        res = L.collect(WORK, FakeSec(z, start - dt.timedelta(hours=1)), clock=lambda: start + dt.timedelta(seconds=next(tick)), tmp_dir=WORK)
        runs += 1
        print(f"  (실제 걸린 시간 {time.time() - t0:.1f}초)")
        z.unlink()
    day += L.DAY

e = L.open_ro(WORK / "us_events.db")
first_live = min(d for (d,) in e.execute("SELECT filing_date FROM event_ledger WHERE seen_mode='live'"))
print(f"\n── 결과(실행 {runs}회, live 첫 접수일 {first_live}) ──")
ours = set(e.execute("SELECT accession_no, cik FROM event_ledger WHERE event_type='8K' AND filing_date>=?", (first_live,)))
real = set(f.execute("SELECT accn, cik FROM earnings_events WHERE form IN ('8-K','8-K/A') AND filed BETWEEN ? AND ?", (first_live, hi)))
print(f"8-K (접수번호 × 회사): 원장 {len(ours):,} · 정본 {len(real):,} · 다른 것 {len(ours ^ real)}")
listed = {a for a, (i, o, d) in owner.items() if d >= first_live and {i, o} & set(mapping)}
got = collections.Counter(e.execute("SELECT accession_no, trans_date, code, shares, price FROM form4_tx"))
want = collections.Counter((a, *t) for a in listed for t in tx[a])
print(f"Form 4 거래(개수까지): 원장 {sum(got.values()):,} · 정본 {sum(want.values()):,} · 다른 것 {sum(((got - want) + (want - got)).values())} · 공시 {len(listed):,}건")
bad_issuer = sum(owner[a][0] != c for a, c in e.execute("SELECT accession_no, issuer_cik FROM form4_filing"))
dual = e.execute("SELECT COUNT(*) FROM (SELECT 1 FROM event_ledger WHERE event_type='F4' GROUP BY accession_no HAVING COUNT(*)>1)").fetchone()[0]
print(f"발행사가 정본과 다른 공시 {bad_issuer} · 두 상장사에 실린 Form 4 {dual}건 · 두 회사에 실린 8-K {e.execute('SELECT COUNT(*) FROM (SELECT 1 FROM event_ledger WHERE event_type=? GROUP BY accession_no HAVING COUNT(*)>1)', ('8K',)).fetchone()[0]}건")
late = collections.Counter()
for d, s in e.execute("SELECT filing_date, substr(first_seen_at,1,10) FROM event_ledger WHERE seen_mode='live'"):
    late[(D(s) - D(d)).days] += 1
print(f"처음 본 날 − 접수일(달력일): {dict(sorted(late.items()))} · seen_mode {dict(e.execute('SELECT seen_mode, COUNT(*) FROM event_ledger GROUP BY 1').fetchall())}")
print(f"실행 상태 {dict(e.execute('SELECT status, COUNT(*) FROM ledger_run GROUP BY 1').fetchall())} · 대기열 {e.execute('SELECT COUNT(*) FROM fetch_queue').fetchone()[0]} · 변경 기록 {e.execute('SELECT COUNT(*) FROM ledger_change').fetchone()[0]}")
e.close()
f.close()
print(f"무결성 검사(--verify): {L.verify(WORK)} · 원장 파일 {(WORK / 'us_events.db').stat().st_size / 1e6:.1f}MB")
same = digest() == before
print(f"기존 DB {len(before)}개 해시: {'앞뒤 같음' if same else '달라짐!'} · 전체 {time.time() - t_all:.0f}초")
sys.exit(0 if same else 1)
