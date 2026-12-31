# -*- coding: utf-8 -*-
"""첫 실전 재생 — 정본 12-30 판 실원장(us_events.db)의 사본에 통합본(424B5 본문 → 판정 → 배지 → 알림 줄 · JSON)을 돌리고, 종목을 티커로 이을 때와 CIK 로 이을 때를 견준다. 네트워크 0.
사용: python p01_real_ledger.py <정본 사본 폴더> <버리는 작업 폴더> <424B5 발췌가 든 원장> → out_real_ledger.txt
본문: 이 원장의 424B5 28건은 앞 연구(m4_424b5_stage2)가 2026-12-31 09시에 SEC 에서 받았다. 그때 남긴 발췌(앞 5,000자)를 되돌려 주므로 여기서 확인되는 것은 대기열 · 저장 · 판정 · 배지의 연결이다.
받기와 HTML 변환은 재지 않는다 — 변환은 p04(다른 문서 222건), 받기는 앞 연구의 실측이 근거다."""
import collections as C
import contextlib
import hashlib
import io
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

import apply_copy as A

SRC, WORK, TEXTS = map(Path, sys.argv[1:4])
d, L, S, B = A.use()
OLD = A.load(A.ROOT / "research/m4_ledger_consumer_20261229/draft_mine_badges.py", "old_badges")
say = A.Tee("out_real_ledger.txt")
plain = lambda s: re.sub(r"<[^>]+>", "", s)
KIND = lambda r: B.kind_of(dict(form=r[2], items=r[4] or "")) or r[3]


class Sec:
    """SEC 자리 — 받아 둔 발췌만 준다."""
    n, mono = 0, staticmethod(lambda: 0.0)

    def __init__(self, texts):
        self.texts = texts

    def get(self, path, timeout, stream=False):
        Sec.n += 1
        a = path.split("/")[-2]
        return Reply(self.texts[f"{a[:10]}-{a[10:12]}-{a[12:]}"].encode())


class Reply:
    status_code = 200

    def __init__(self, body):
        self.body = body

    def iter_content(self, chunk_size):
        yield self.body

    __enter__ = lambda self: self
    __exit__ = lambda self, *a: None


def fill(db, own, texts):
    """사본에 424B5 단계를 그대로 돌린다 → (결과, 발췌가 원래와 같은 수 — 5,000자에서 잘린 끝의 빈칸은 뺀다)"""
    con, _ = L.open_ledger(db)
    run_id, settled = con.execute("SELECT run_id, settled_date FROM ledger_run").fetchone()
    with contextlib.redirect_stdout(io.StringIO()):
        x = S.run(con, Sec(texts), run_id, own, L.dt.date.fromisoformat(settled), L.utcnow)
    same = sum(texts[a].rstrip() == t.rstrip() for a, t in con.execute("SELECT accession_no, content FROM event_text WHERE kind='raw_snippet'"))
    bad = L.audit(con)
    con.close()
    assert not bad, bad
    return x, same


def main():
    src = SRC / "us_events.db"
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    WORK.mkdir(parents=True, exist_ok=True)
    ranks, fund = B.ranks_from_db(SRC / "us_ohlcv.db"), SRC / "us_fundamentals.db"
    own = B.read_owners(fund, ranks)
    con = L.open_ro(src)
    run, session, settled, status = con.execute("SELECT run_id, session_date, settled_date, status FROM ledger_run").fetchone()
    rows = con.execute("SELECT accession_no, cik, form, event_type, item_codes, tickers, filing_date FROM event_ledger").fetchall()
    say(f"원장 {run}(세션 {session}, 확정일 {settled}, 상태 {status}) · {len(rows):,}행 {dict(con.execute('SELECT seen_mode, COUNT(*) FROM event_ledger GROUP BY 1'))} · 순위 {len(ranks):,}종목")

    say("\n== 1. 유니버스 종목이 원장의 회사로 이어지나")
    linked, known = {t for _, v in own.values() for t in v}, {c for (c,) in con.execute("SELECT cik FROM ledger_cik")}
    say(f"CIK 로 이어진 종목 {len(linked):,}/{len(ranks):,} · 그 회사 {len(own):,}곳 중 원장이 이력을 읽는 곳 {len(set(own) & known):,}")
    names = dict(sqlite3.connect(f"file:{(SRC / 'us_seed.db').as_posix()}?mode=ro", uri=True).execute("SELECT symbol, name FROM listing_daily WHERE date=(SELECT MAX(date) FROM listing_daily)"))
    say("SEC 표에 CIK 가 없는 종목(티커로도 CIK 로도 못 잇는다): " + ", ".join(f"{s}({ranks[s]}위 {names.get(s, '?')})" for s in sorted(set(ranks) - linked, key=ranks.get)))
    two = C.Counter(t for _, v in own.values() for t in v)
    say(f"CIK 가 둘인 종목 {sum(n > 1 for n in two.values())}개: " + ", ".join(sorted(t for t, n in two.items() if n > 1)))

    say("\n== 2. 원장 행을 티커로 이을 때와 CIK 로 이을 때")
    tab, diff = C.defaultdict(C.Counter), []
    for r in rows:
        a = {B.sym(t) for t in (r[5] or "").split(",")} & set(ranks)
        b = set(B.codes(own, r[1], B.day(r[6])))
        tab[KIND(r)].update(전체=1, 티커=bool(a), CIK=bool(b), 다름=a != b)
        if a != b:
            diff.append((r[6], r[2], r[1], "·".join(sorted(a)) or "없음", "·".join(sorted(b)) or "없음"))
        assert a <= b, r                                  # CIK 로 이어서 잃는 행이 없어야 한다
    for k in ("402", "LATE", "OFFER", "SHELF", "8K", "F4", "F5", "OTHER"):
        t = tab[k]
        say(f"  {k:6s} 전체 {t['전체']:>5,} · 유니버스(티커) {t['티커']:>5,} · 유니버스(CIK) {t['CIK']:>5,} · 이어진 종목이 다른 행 {t['다름']}" + ("   ← 배지 대상" if k in ("402", "LATE", "OFFER", "SHELF") else ""))
    for (cik, a, b), n in C.Counter((x[2], x[3], x[4]) for x in diff).items():
        say(f"    CIK {cik}: 티커로 {a} → CIK 로 {b}, {n}행 {dict(C.Counter(x[1] for x in diff if x[2] == cik))}")
    say(f"  CIK 로 이어서 잃은 행 0 · 배지 대상 공시에서 새로 이어진 행 {sum(tab[k]['CIK'] - tab[k]['티커'] for k in ('402', 'LATE', 'OFFER', 'SHELF'))}")

    say("\n== 3. 통합본을 사본에 돌린 결과")
    t = L.open_ro(TEXTS)
    texts = dict(t.execute("SELECT accession_no, content FROM event_text WHERE kind='raw_snippet'"))
    earlier = {a: (json.loads(c)["kind"], json.loads(c)["sure"]) for a, c in t.execute("SELECT accession_no, content FROM event_text WHERE kind='sensor'")}
    t.close()
    db, every = WORK / "us_events.db", WORK / "every.db"
    shutil.copyfile(src, db)
    shutil.copyfile(src, every)
    x, _ = fill(db, own, texts)
    say(f"유니버스 회사의 424B5: 대기열 {x['queued']} · 받음 {x['done']} · 남음 {x['left']} · 판정 {x['kinds']} (본문은 받아 둔 발췌 — SEC 에 묻지 않았다)")
    wide = {c: ("", {str(c): None}) for (c,) in con.execute("SELECT DISTINCT cik FROM event_ledger WHERE event_type='OFFER'")}
    y, same = fill(every, wide, texts)
    e = L.open_ro(every)
    got = {a: (json.loads(c)["kind"], json.loads(c)["sure"]) for a, c in e.execute("SELECT accession_no, content FROM event_text WHERE kind='sensor'")}
    e.close()
    say(f"유니버스 밖까지 28건 모두: 받음 {y['done']} · 판정 {y['kinds']} · 저장된 발췌가 넣은 것과 같음 {same}/{y['done']} · 판정이 앞 연구와 같음 {sum(got[a] == earlier[a] for a in got)}/{len(got)}")
    say(f"확실한 채권 {sum(v == ('debt', True) for v in got.values())}건 — 이 원장에는 채권이 없어 '채권은 알림에서 제외'의 효과는 out_replay.txt 에서 본다")
    r0, r1, r2 = OLD.load(db, ranks, session), B.load(db, ranks, session), B.load(db, ranks, session, own)
    for name, m, r in (("앞 초안(티커)", OLD, r0), ("통합본(회사 표를 못 읽을 때 = 티커)", B, r1), ("통합본(CIK)", B, r2)):
        n = C.Counter((b["kind"], b["level"]) for v in r["badges"].values() for b in v)
        say(f"  {name}: {r['status']} · 종목 {len(r['badges'])} · {dict(sorted(n.items()))} · 새 소식 {len(r['news'])} · 알림 줄 {m.lines(r, ranks)}")
    B.write_json(r1, WORK / "ticker.json"), B.write_json(r2, WORK / "us_mines.json")
    say(f"  JSON 이 티커 · CIK 에서 {'바이트까지 같음' if (WORK / 'ticker.json').read_bytes() == (WORK / 'us_mines.json').read_bytes() else '다름'} · {(WORK / 'us_mines.json').stat().st_size:,}바이트")
    for s, v in sorted(r2["badges"].items(), key=lambda x: ranks[x[0]]):
        say(f"    {ranks[s]:>5}위 {s:6s} " + " / ".join(f"[{b['level']}] {b['filed']} {b['text']}" for b in v))

    say("\n== 4. 만약 이 4,472행이 기준선이 아니라 오늘 처음 본 것이었다면 [가정 — 문구 모양을 보려는 것]")
    c = sqlite3.connect(db)
    c.execute("DROP TRIGGER event_ledger_no_update")
    c.execute("UPDATE event_ledger SET seen_mode='live'")
    c.commit()
    c.close()
    a, b_ = B.load(db, ranks, session), B.load(db, ranks, session, own)
    say(f"  새 소식 {dict(C.Counter(n['kind'] for n in b_['news']))} · 티커와 CIK 의 알림 줄 {'같음' if B.lines(a, ranks) == B.lines(b_, ranks) else '다름'}")
    for x in B.lines(b_, ranks):
        say("    " + plain(x))
    con.close()
    say(f"\n원본 원장 해시 {'앞뒤 같음' if hashlib.sha256(src.read_bytes()).hexdigest() == before else '달라짐!'}")


if __name__ == "__main__":
    main()
