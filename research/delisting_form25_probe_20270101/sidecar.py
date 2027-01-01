# -*- coding: utf-8 -*-
"""sidecar.py — 파싱한 결과를 us_events.db '옆' 의 따로 된 파일(us_delist.db)에 담고, 읽을 때만 붙여 보는 모양의 초안. 운영 DB 에는 쓰지 않는다.

  build(dest, rows)          rows = form25.parse() 의 결과 + symbol. 운영 DB 이름이거나 운영 DB 가 있는 폴더면 거절한다
  attach(dest, events_db)    둘 다 읽기 전용으로 붙인 연결. 원장의 CHECK(event_type 7종)를 고치지 않고도 CIK 로 이어 볼 수 있다
사용: python sidecar.py <정본 폴더> → 표본 30건으로 임시 파일을 만들어 붙여 보고 지운다"""
import csv
import datetime as dt
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import form25 as F                        # noqa: E402

MAIN = {"us_events.db", "us_ohlcv.db", "us_seed.db", "us_fundamentals.db", "us_analyst.db", "us_market.db", "us_options.db", "us_shortvol.db"}
SCHEMA = """CREATE TABLE delist_filing (
  accession_no TEXT NOT NULL, cik INTEGER NOT NULL, form TEXT NOT NULL, filed TEXT NOT NULL, effective_est TEXT,
  company TEXT, exchange TEXT, title TEXT, kinds TEXT, has_common INTEGER NOT NULL, rules TEXT, reason TEXT, holders INTEGER, symbol TEXT, parser_ver TEXT NOT NULL,
  PRIMARY KEY (accession_no, cik)) WITHOUT ROWID"""


def build(dest, rows):
    dest = Path(dest).resolve()
    if dest.name.lower().rstrip(". ") in MAIN or any((d / m).exists() for d in dest.parents for m in MAIN):
        raise ValueError("운영 DB 이거나 운영 DB 가 있는 폴더(그 아래 포함) — 쓰지 않는다")
    if dest.exists():
        raise ValueError("이미 있는 파일 — 덮거나 덧붙이지 않는다")
    tmp = dest.with_name(dest.name + ".tmp")                             # 다 만든 뒤에만 제 이름을 준다
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    try:
        con.execute(SCHEMA)
        for r in rows:
            eff = (dt.date.fromisoformat(r["filed"]) + dt.timedelta(days=10)).isoformat() if r["form"] in F.FORM25 else None      # 규칙 12d2-2(d): 접수 10일 뒤 상장폐지 효력. 실제 마지막 거래일이 아니다
            con.execute("INSERT INTO delist_filing VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (r["accn"], r["cik"], r["form"], r["filed"], eff, r["company"], r["exchange"], r["title"], " ".join(r["kinds"]), int("common" in r["kinds"]), " ".join(r["rules"]), r["reason"], r["holders"], r.get("symbol"), F.PARSER_VER))
        con.commit()
    except BaseException:
        con.close()
        tmp.unlink(missing_ok=True)
        raise
    con.close()
    tmp.rename(dest)


def attach(dest, events_db):
    con = sqlite3.connect(f"{Path(events_db).resolve().as_uri()}?mode=ro", uri=True)
    con.execute("ATTACH ? AS d", (f"{Path(dest).resolve().as_uri()}?mode=ro",))
    return con


def main():
    src = Path(sys.argv[1])
    rows = [F.parse((HERE / f"work/doc/{r['accn']}.txt").read_text(encoding="utf-8", errors="replace")) for r in csv.DictReader(open(HERE / "out/sample_30.csv", encoding="utf-8"))]
    with tempfile.TemporaryDirectory() as t:
        dest = Path(t) / "us_delist.db"
        build(dest, rows)
        con = attach(dest, src / "us_events.db")
        print("곁 DB", dest.stat().st_size, "바이트 ·", con.execute("SELECT COUNT(*), SUM(has_common) FROM d.delist_filing").fetchone())
        print("원장(최근 열흘 공시)과 CIK 로 이어진 회사", con.execute("SELECT COUNT(DISTINCT e.cik) FROM event_ledger e JOIN d.delist_filing x ON x.cik=e.cik").fetchone()[0])
        con.close()


if __name__ == "__main__":
    main()
