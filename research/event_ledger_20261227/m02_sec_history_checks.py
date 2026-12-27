"""회사 3곳(애플 · 테슬라 · 얌)의 현재 SEC 제출 이력과 정본 대조 — 네트워크 0. sec_counts/sec_history_3co.csv = probe1.py 가 2026-12-27 에 받은 data.sec.gov 응답에서 칸 5개만 추린 것.
사용: python -I m02_sec_history_checks.py <us-screener-data 폴더>"""
import csv, datetime as dt, sqlite3, sys
from pathlib import Path
from zoneinfo import ZoneInfo
sys.stdout.reconfigure(encoding="utf-8")
ET = ZoneInfo("America/New_York"); et = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(ET)
R = list(csv.DictReader(open(Path(__file__).resolve().parent / "sec_counts/sec_history_3co.csv", encoding="utf-8")))
f = sqlite3.connect(f"file:{(Path(sys.argv[1])/'us_fundamentals.db').as_posix()}?mode=ro", uri=True)
for cik, name in ((320193, "애플"), (1318605, "테슬라"), (1041061, "얌")):
    X = [r for r in R if int(r["cik"]) == cik]; F = [r for r in X if r["form"] in ("4", "4/A")]
    ev = [r for r in F if (et(r["accepted_at"]).hour, et(r["accepted_at"]).minute) >= (17, 30)]
    print(f"{name}: Form 4 · 4/A {len(F)}건 중 동부 17:30 뒤 접수 {len(ev)} · 그중 접수일이 당일 {sum(r['filing_date'] == et(r['accepted_at']).date().isoformat() for r in ev)}")
    now = {r["accession_no"]: r["accepted_at"] for r in X}
    d = [(a, x, now[a]) for a, x in f.execute("SELECT accn,accepted FROM earnings_events WHERE cik=?", (cik,)) if a in now]
    bad = [(a, x, y, f"{(et(x)-et(y)).total_seconds()/3600:+.1f}시간") for a, x, y in d if x != y]
    print(f"   정본의 접수 시각과 겹치는 {len(d)}건 중 다른 것 {len(bad)}: {bad}")
