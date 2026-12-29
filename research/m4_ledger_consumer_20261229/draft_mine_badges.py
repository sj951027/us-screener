# -*- coding: utf-8 -*-
"""draft_mine_badges.py — 공시 원장(us_events.db)에서 지뢰 공시 배지를 뽑는 읽기 전용 소비자 초안. 네트워크 0 · 점수 미반영 · 운영 미연결(2026-12-29).

원장 목록만 쓴다(원문을 받지 않는다):
  402    8-K 항목 4.02(과거 재무제표를 믿지 말라는 통지)    item_codes 에 4.02
  LATE   NT 10-K · NT 10-Q · NT 20-F(제출 지연 통지)       양식명. 같은 대상 기간의 10-K · 10-Q 가 원장에 나타나면 스스로 닫힌다
  OFFER  424B5(증권 발행 설명서)                           양식명. 채권인지 증자인지는 목록만으로 모른다
  SHELF  S-3 · S-3ASR(발행 등록)                           양식명. JSON 에만 싣는다
지키는 것:
  - 원장은 mode=ro 로만 연다. 없거나 · 비었거나 · 깨졌거나 · 표가 다르거나 · 오래 걸리면 상태만 돌려준다: 알림 줄 0개, JSON 은 건드리지 않는다.
  - 공개 함수(load · lines · write_json)는 예외를 밖으로 내보내지 않는다.
  - 원장에 적힌 SEC 쪽 변경(ledger_change)을 반영한다. 사라진 공시는 배지를 만들지 않는다.
한계: 배지가 없다는 것은 '원장이 본 범위에 없다'는 뜻이지 안전하다는 뜻이 아니다(기록 시작 전 공시 · 6-K 를 내는 외국 회사 · 424B5 가 아닌 발행은 안 보인다).

사용: python draft_mine_badges.py <us_events.db> <us_latest.csv> [--session YYYYMMDD] [--json 파일]     종료 코드는 0(인자를 잘못 주면 2)
"""
import argparse
import contextlib
import csv
import datetime as dt
import html
import json
import os
import sqlite3
import sys
import time
import urllib.parse
from pathlib import Path

LATE = {"NT 10-K": ("10-K", 15), "NT 10-Q": ("10-Q", 5), "NT 20-F": ("20-F", 15)}      # 양식 → (기다리는 보고서, 규칙 12b-25 의 연장일수)
DEADLINES = {"10-K": (60, 75, 90), "10-Q": (40, 45)}      # 대상 기간 말 → 원래 마감일(회사 규모별)
CLOSABLE = {"10-K", "10-Q"}                 # 원장 목록에 있는 정기보고서. 20-F 는 원장이 담지 않아 해소를 볼 수 없다
SHELF = {"S-3", "S-3ASR"}                   # S-3/A 는 이미 낸 등록의 수정이라 새 배지를 만들지 않는다
KEEP_DAYS = {"402": 180, "LATE": 365, "NT 20-F": 30, "OFFER": 10, "SHELF": 30}      # 배지를 보이는 날수. 402 = M4 가 정정 보고서를 추적한 창, 나머지는 표시용 초기값(사용자 결정)
PERIOD_GAP = (20, 135)                      # 대상 기간 말 → NT 접수일. 벗어나면 신고인이 기간을 잘못 적은 것으로 본다(실측 349건 중 22건, 그중 18건은 접수일과 같은 날)
SAME_PERIOD_DAYS = 7
AMEND_DAYS = {"402": 180, "LATE": 30}       # 정정(/A)을 앞 공시에 붙이는 창(LATE 는 대상 기간을 못 믿을 때만)
OFFER_RANK_MAX = 200                        # 424B5 는 하루 5 ~ 6건이라 알림에는 이 순위 안만(us_notify_test.MISSING_RANK_MAX 와 같은 값)
SHOW_MAX = 8                                # 알림에서 종류마다 이름을 적는 최대 수
TIME_LIMIT_S = 20
NOTE = "관측 표시 · 점수 미반영. 배지가 없어도 안전하다는 뜻이 아니다(기록 시작 전 공시 · 6-K · 424B5 가 아닌 발행은 안 보인다)"


def day(s):
    """'2026-12-29' · '20261229' → date. 못 읽으면 None."""
    try:
        return dt.date.fromisoformat(s if "-" in s else f"{s[:4]}-{s[4:6]}-{s[6:8]}")
    except (TypeError, ValueError):
        return None


def sym(s):
    return s.strip().upper().replace(".", "-").replace("/", "-")


def roll(d, days):
    """d + days, 주말이면 월요일. 공휴일은 모른다."""
    d += dt.timedelta(days=days)
    return d + dt.timedelta(days={5: 2, 6: 1}.get(d.weekday(), 0))


def due(filed, grace, period=None, report=None):
    """연장기한 어림. 규칙의 연장은 NT 접수일이 아니라 원래 마감일부터 센다 — 마감 전에 일찍 낸 NT 를 '넘김'으로 잘못 알리지 않게,
    NT 직전 영업일보다 앞서지 않는 가장 이른 마감일을 원래 마감일로 보고 두 어림 가운데 늦은 날을 쓴다."""
    out = roll(filed, grace)
    if period:
        eve = filed - dt.timedelta(days={0: 3, 6: 2}.get(filed.weekday(), 1))
        first = min((d for d in (roll(period, n) for n in DEADLINES.get(report, ())) if d >= eve), default=None)
        out = max(out, roll(first, grace)) if first else out
    return out


def read_ranks(path):
    """us_latest.csv → {종목: 순위}. 못 읽으면 빈 dict(그러면 알림 줄이 없다)."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            return {sym(r["symbol"]): int(r["rank"]) for r in csv.DictReader(fh)}
    except Exception as e:
        print(f"지뢰배지: 순위 파일을 읽지 못함({type(e).__name__})")
        return {}


# ── 원장 읽기 ─────────────────────────────────────────────────────
def open_ro(path):
    con = sqlite3.connect(f"file:{urllib.parse.quote(Path(path).resolve().as_posix())}?mode=ro", uri=True, timeout=5)
    end = time.monotonic() + TIME_LIMIT_S
    con.set_progress_handler(lambda: time.monotonic() > end, 100_000)      # 깨진 파일에서 끝없이 돌지 않게
    return con


def read_filings(con, types, since, ciks=None):
    """원장 행 + 뒤에 기록된 SEC 쪽 변경 → 지금 유효한 값. born = 지금 모습(양식 · 항목)이 된 실행."""
    q = f"SELECT accession_no, cik, form, filing_date, item_codes, report_date, primary_doc, seen_mode, run_id FROM event_ledger WHERE event_type IN ({','.join('?' * len(types))}) AND filing_date>=?"
    rows = {}
    for a, c, form, filed, items, period, doc, mode, run in con.execute(q, (*types, since)):
        if ciks is None or c in ciks:
            rows[a, c] = dict(acc=a, cik=c, form=form, filed=filed, items=items or "", period=period, doc=doc, live=mode in ("live", "lagged"), born=run, gone=False)
    for a, c, field, new, run in con.execute("SELECT accession_no, cik, field, new_value, run_id FROM ledger_change ORDER BY seen_at, field"):
        r = rows.get((a, c))
        if r is None:
            continue
        if field in ("vanished", "reappeared"):
            r["gone"] = field == "vanished"
        elif field == "filing_date" and day(new):
            r["filed"] = new
        elif field in ("form", "item_codes"):
            before, k = kind_of(r), {"form": "form", "item_codes": "items"}[field]
            r[k] = new or ""
            if kind_of(r) != before:                                       # 뒤늦게 4.02 가 붙은 것은 그때 새로 안 것이다
                r["born"], r["live"] = run, True
    return [r for r in rows.values() if not r["gone"] and day(r["filed"])]


def kind_of(r):
    base = r["form"].removesuffix("/A")
    if base == "8-K":
        return "402" if "4.02" in r["items"].replace(" ", "").split(",") else None
    return "LATE" if base in LATE else "OFFER" if r["form"] == "424B5" else "SHELF" if r["form"] in SHELF else None


def period_of(r):
    """NT 의 대상 기간 말. 접수일과의 간격이 말이 안 되면 None."""
    p = day(r["period"])
    return p if p and PERIOD_GAP[0] <= (day(r["filed"]) - p).days <= PERIOD_GAP[1] else None


# ── 배지 ──────────────────────────────────────────────────────────
def same_case(kind, g, r):
    """r 이 이미 있는 사건 g 의 정정 · 중복인가."""
    gap = (day(r["filed"]) - day(g[0]["filed"])).days
    if kind == "402":
        return r["form"].endswith("/A") and gap <= AMEND_DAYS["402"]      # 원본 8-K 가 또 나오면 새 사건이다
    if kind == "LATE":
        if g[0]["form"].removesuffix("/A") != r["form"].removesuffix("/A"):
            return False
        a, b = period_of(g[0]), period_of(r)
        return abs((a - b).days) <= SAME_PERIOD_DAYS if a and b else gap <= AMEND_DAYS["LATE"]
    return True                                                            # OFFER · SHELF 는 회사마다 하나로 묶고 건수를 센다


def closing_report(g, reports):
    """이 NT 가 기다리던 정기보고서의 접수일. 대상 기간이 맞는 것만 — 밀려 있던 앞 분기 보고서가 닫지 못하게.
    같은 기간의 원본이 NT 보다 먼저 나와 있으면(감사인 승인 없이 낸 10-K 등, 실측 2건) 그 뒤의 정정본이 닫는다."""
    base, p, filed = LATE[g[0]["form"].removesuffix("/A")][0], period_of(g[0]), day(g[0]["filed"])

    def match(r):
        q = day(r["period"])
        return q and (abs((q - p).days) <= SAME_PERIOD_DAYS if p else PERIOD_GAP[0] <= (filed - q).days <= PERIOD_GAP[1])
    hits = [r for r in reports if r["form"] in (base, base + "/A") and match(r)]
    early = p and any(r["form"] == base and day(r["filed"]) < filed for r in hits)
    return min((r["filed"] for r in hits if day(r["filed"]) >= filed and (early or r["form"] == base)), default=None)


def make_badge(kind, g, reports, settled):
    """사건 g(접수일순) → 배지 dict | None(닫혔거나 보일 기간이 지남)."""
    first, last = g[0], g[-1]
    base = first["form"].removesuffix("/A")
    age = (settled - day(last["filed"] if kind in ("OFFER", "SHELF") else first["filed"])).days
    if age > KEEP_DAYS.get(base, KEEP_DAYS[kind]):
        return None
    b = dict(kind=kind, form=first["form"], filed=first["filed"], n=len(g), level="info", docs=[url(r) for r in g[-3:]])
    if len(g) > 1:
        b["last"] = last["filed"]
    if kind == "402":
        b.update(level="alert", text="과거 재무제표 신뢰 불가 통지(8-K 4.02)")
        fixed = min((r["filed"] for r in reports if r["form"] in ("10-K/A", "10-Q/A") and r["filed"] >= first["filed"]), default=None)
        if fixed:
            b["restated"] = fixed                                          # 그 4.02 때문에 낸 정정인지는 모른다 — 등급은 내리지 않는다
            b["text"] += f" · 정정 보고서 접수 {fixed}"
    elif kind == "LATE":
        report, grace = LATE[base]
        if report in CLOSABLE:
            if closing_report(g, reports):
                return None
            b["due"] = due(day(first["filed"]), grace, period_of(first), report).isoformat()
            b["overdue"] = settled > day(b["due"])
            b.update(level="alert" if b["overdue"] else "watch", text=f"{report} 제출 지연" + (f" · 연장기한 넘김({age}일째)" if b["overdue"] else " · 연장기한 안"))
        else:
            b.update(level="watch", text=f"{report} 제출 지연 · 해소 여부는 원장으로 알 수 없음")
    elif kind == "OFFER":
        b["text"] = "증권 발행 설명서(424B5) · 채권인지 증자인지 미구분"
    else:
        b["text"] = "증권 발행 등록(S-3) · 발행한 것은 아님"
    return b


def url(r):
    base = f"https://www.sec.gov/Archives/edgar/data/{int(r['cik'])}/{urllib.parse.quote(r['acc'].replace('-', ''), safe='')}/"
    return base + urllib.parse.quote(r["doc"] or "")


def build(con, ranks, session):
    runs = con.execute("SELECT run_id, session_date, settled_date FROM ledger_run ORDER BY run_id").fetchall()
    if not runs:
        return dict(status="empty")
    settled, last_session = day(max(r[2] for r in runs)), runs[-1][1]
    now = {r[0] for r in runs if r[1] == last_session} if last_session else {runs[-1][0]}      # 같은 세션을 두 번 돌려도 새 공시가 사라지지 않게
    before = max((day(r[2]) for r in runs if r[0] not in now), default=None)

    since = lambda k: (settled - dt.timedelta(days=KEEP_DAYS[k] + AMEND_DAYS.get(k, 0) + 7)).isoformat()      # 원본이 먼저 창 밖으로 나가 정정본이 새 사건으로 되살아나지 않게
    # 원장이 양식명까지 바뀐 행을 옮기지는 않으므로 event_type 으로 고르고 종류는 지금 값으로 다시 정한다
    rows = [r for t, k in (("8K", "402"), ("LATE", "LATE"), ("OFFER", "OFFER"), ("SHELF", "SHELF")) for r in read_filings(con, (t,), since(k)) if kind_of(r)]
    need = {r["cik"] for r in rows if kind_of(r) in ("402", "LATE")}
    reports = {}
    for r in read_filings(con, ("OTHER",), since("LATE"), need) if need else ():
        reports.setdefault(r["cik"], []).append(r)

    cases = {}
    for r in sorted(rows, key=lambda r: (r["filed"], r["form"].endswith("/A"), r["acc"])):      # 같은 날이면 원본 먼저
        groups = cases.setdefault((r["cik"], kind_of(r)), [])
        g = next((g for g in reversed(groups) if same_case(kind_of(r), g, r)), None)
        g.append(r) if g else groups.append([r])

    owner = {c: con.execute("SELECT tickers, coalesce(ticker_map_date,'') FROM event_ledger WHERE cik=? AND tickers IS NOT NULL ORDER BY first_seen_at DESC, filing_date DESC LIMIT 1", (c,)).fetchone() for c in {c for c, _ in cases}}
    badges, news, shown = {}, [], set()
    # 개편으로 CIK 가 둘인 회사(실측: 유니버스 7종목)는 같은 공시가 양쪽에 실린다 — 매핑이 새것인 CIK 부터 보고, 이미 보인 접수번호는 뺀다
    for (cik, kind), groups in sorted(sorted(cases.items()), key=lambda x: (owner[x[0][0]] or ("", ""))[1], reverse=True):
        row = owner[cik]
        ticks = [t for t in map(sym, (row[0] if row else "").split(",")) if t]
        ticks = sorted((t for t in ticks if t in ranks), key=ranks.get) if ranks else ticks
        if not ticks:
            continue                                                       # 점수 유니버스 밖
        for g in groups:
            g = [r for r in g if (ticks[0], r["acc"]) not in shown]
            shown |= {(ticks[0], r["acc"]) for r in g}
            if kind in ("OFFER", "SHELF"):                                 # 보일 기간 안의 것만 센다
                g = [r for r in g if (settled - day(r["filed"])).days <= KEEP_DAYS[kind]]
            b = make_badge(kind, g, reports.get(cik, []), settled) if g else None
            if not b:
                continue
            for t in ticks:
                badges.setdefault(t, []).append(b)
            fresh = [r for r in g if r["born"] in now and r["live"]]
            if fresh and (kind in ("OFFER", "SHELF") or len(fresh) == len(g)):      # 402 · LATE 의 뒤따른 정정은 새 소식이 아니다
                news.append(dict(symbol=ticks[0], rank=ranks.get(ticks[0]), why="new", n_new=len(fresh), **b))
            elif b.get("overdue") and before and before <= day(b["due"]):
                news.append(dict(symbol=ticks[0], rank=ranks.get(ticks[0]), why="overdue", n_new=0, **b))
    order = {"alert": 0, "watch": 1, "info": 2}
    for v in badges.values():
        v.sort(key=lambda b: (order[b["level"]], b["kind"], b["filed"]))
    stale = bool(session) and session != last_session                      # 이번 실행의 원장이 아니면 지난 소식을 되풀이하지 않는다
    first = con.execute("SELECT MIN(filing_date) FROM event_ledger").fetchone()[0]
    return dict(status="stale" if stale else "ok", as_of=settled.isoformat(), session=last_session, records_from=first, ranked=bool(ranks), badges=badges, news=[] if stale else news)


# ── 바깥에서 부르는 것 ────────────────────────────────────────────
def load(path, ranks, session=None):
    """ranks = {종목: 순위}. 빈 dict 면 유니버스로 거르지 못하므로 알림 줄도 JSON 도 만들지 않는다. → {'status': 'ok' | 'stale' | 'absent' | 'empty' | 'broken', …}. 어떤 경우에도 예외를 내지 않는다."""
    res = read(path, ranks, session)
    if res["status"] == "broken":              # 알림 문구는 그대로 두고 로그에만 — 소비자 쪽 실패가 흔적 없이 묻히지 않게
        print("::warning::지뢰배지: 읽지 못함 - " + ascii(res["why"]))
    return res


def read(path, ranks, session):
    try:
        if not Path(path).is_file():
            return dict(status="absent")
        con = open_ro(path)
        try:
            ok = con.execute("PRAGMA quick_check(1)").fetchone()[0]
            return build(con, ranks, session) if ok == "ok" else dict(status="broken", why=str(ok)[:200])
        finally:
            con.close()
    except Exception as e:
        return dict(status="broken", why=f"{type(e).__name__}: {e}"[:200])


def lines(res, ranks=None):
    """텔레그램(HTML)에 덧붙일 줄 목록. 알릴 것이 없거나 원장 · 순위를 못 읽었으면 [] — 메시지가 종전과 한 글자도 다르지 않다."""
    try:
        if res.get("status") != "ok" or not ranks:
            return []
        news = sorted(res["news"], key=lambda b: (b["rank"], b["filed"]))

        def join(items, label):
            return ", ".join(map(label, items[:SHOW_MAX])) + (f" 외 {len(items) - SHOW_MAX}" if len(items) > SHOW_MAX else "")
        link = lambda b: f'<a href="{html.escape(b["docs"][-1])}">{html.escape(b["symbol"])}</a>'
        late = lambda b: f"{link(b)}({LATE[b['form'].removesuffix('/A')][0]})"
        new = [b for b in news if b["why"] == "new"]
        part = [(f"{name} ", [b for b in pool if b["kind"] == k], label) for name, pool, k, label in (
            ("재무제표 신뢰 불가(8-K 4.02)", new, "402", link), ("정기보고서 제출 지연", new, "LATE", late), ("지연 연장기한 넘김", [b for b in news if b["why"] == "overdue"], "LATE", late))]
        out = [name + join(v, label) for name, v, label in part if v]
        offer = [b for b in new if b["kind"] == "OFFER" and b["rank"] <= OFFER_RANK_MAX]
        text = ["🧨 지뢰 공시: " + " · ".join(out)] if out else []
        if offer:
            text.append(f"📄 증권 발행 설명서(424B5, 상위 {OFFER_RANK_MAX} · 채권/증자 미구분): " + join(offer, lambda b: html.escape(b["symbol"]) + (f" {b['n_new']}건" if b["n_new"] > 1 else "")))
        return text
    except Exception as e:
        print(f"지뢰배지: 알림 줄을 만들지 못함({type(e).__name__}: {e})")
        return []


def write_json(res, path):
    """페이지용 JSON. 원장과 순위를 제대로 읽었을 때만 쓰고, 내용이 같으면 건드리지 않는다 → 썼나."""
    tmp = None
    try:
        if res.get("status") != "ok" or not res["ranked"]:
            return False
        body = json.dumps(dict(schema=1, as_of=res["as_of"], records_from=res["records_from"], note=NOTE, badges=res["badges"]), ensure_ascii=False, sort_keys=True, indent=0).encode("utf-8") + b"\n"
        path = Path(path)
        if path.exists() and path.read_bytes() == body:
            return False
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(body)
        os.replace(tmp, path)
        return True
    except Exception as e:
        print(f"지뢰배지: JSON 을 쓰지 못함({type(e).__name__}: {e})")
        return False
    finally:
        if tmp:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="공시 원장 → 지뢰 배지(읽기 전용 초안)")
    ap.add_argument("ledger")
    ap.add_argument("ranks")
    ap.add_argument("--session")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    ranks = read_ranks(a.ranks)
    res = load(a.ledger, ranks, a.session)
    print(f"지뢰배지: {res['status']}" + (f" · 기준 {res['as_of']} · 종목 {len(res['badges'])} · 새 소식 {len(res['news'])}" if "badges" in res else f" {res.get('why', '')}"))
    for x in lines(res, ranks):
        print(x)
    if a.json:
        print("JSON 씀" if write_json(res, a.json) else "JSON 그대로")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
