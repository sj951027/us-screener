# -*- coding: utf-8 -*-
"""러너 시험(수동 1회) — DESIGN_form4_8k_daily_collector_20261227.md §7-2 의 항목을 재어 로그에 찍는다. 아무것도 올리지 않는다.
사용: python probe_sec.py <정본 사본 폴더> <버리는 작업 폴더>      환경: SEC_USER_AGENT(필수)
기존 DB 는 읽기 전용으로만 열고, 원장은 작업 폴더에 만들었다 버린다. 요청은 묶음 1 + 전날 Form 4 원문(예산 안) + 색인 1 + 대조용 원문 200(300초 안).
종료 코드: 항목을 끝까지 쟀으면 0, 중간에 막혔거나 재지 못했으면 1. 값이 좋은지 나쁜지는 사람이 §7-2 표로 판단한다."""
import collections
import datetime as dt
import decimal
import itertools
import os
import random
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import us_event_ledger_collector as L  # noqa: E402

SAMPLE, SAMPLE_S, SAMPLE_MIN = 200, 300, 0.95      # 대조 건수 · 시간 한도 · 이 비율 이상을 견줘야 '쟀다'로 본다
SEED = 20261227
EVENING = dt.time(17, 30)


def et_of(row):
    try:
        return L.from_iso(row["accepted_at"]).astimezone(L.NY)
    except (TypeError, ValueError, AttributeError):
        return None


def show_listing(scan, want, built, run_et):
    """[1] 저녁 접수분이 들어 있나 · [2] 양식별 건수와 본문 파일명. → 판정 문구"""
    print(f"\n[1] 접수일별 · 양식별 건수와 접수 시간대(동부) — 기대하는 마지막 접수일 {want}")
    days = collections.defaultdict(list)
    for r in {k[0]: r for k, r in scan["rows"].items()}.values():       # 고유 접수번호
        days[r["filing_date"], r["event_type"]].append(et_of(r))
    for d in sorted({d for d, _ in days})[-4:]:
        for t in ("F4", "8K", "OFFER", "LATE", "OTHER"):
            v = [x for x in days.get((d, t), []) if x]
            if v:
                same = [x for x in v if x.date().isoformat() == d]
                eve = sum(x.time() >= EVENING for x in same)
                print(f"  {d} {t:5} {len(v):5,}건 · 당일 17:30 까지 {len(same) - eve:5,} · 당일 17:30 뒤 {eve:5,} · 앞날 접수 {len(v) - len(same):4,} · 마지막 접수 {max(v):%m-%d %H:%M}")
    f4 = [x for x in days.get((want.isoformat(), "F4"), []) if x]
    eve = sum(x.date() == want and x.time() >= EVENING for x in f4)
    k8 = [x for x in days.get((want.isoformat(), "8K"), []) if x]
    n16 = sum(x.hour == 16 for x in k8)
    # '저녁분이 새벽 묶음에 드는가'는 그날 접수 마감(22시) 뒤, 다음 날 아침 전에 만든 묶음을 그 아침에 볼 때만 답할 수 있다
    close = dt.datetime.combine(want, dt.time(L.CLOSE_H), L.NY)
    b = built.astimezone(L.NY) if built else None
    why = ("묶음 갱신 시각을 모름" if not b else f"{want} 접수 마감 전에 만든 옛 묶음({b:%m-%d %H:%M})" if b < close else f"다음 날 아침 뒤에 다시 만든 묶음({b:%m-%d %H:%M})" if b > close + dt.timedelta(hours=8)
           else "실행일이 그 접수일의 다음 날이 아님(주말 · 휴무 뒤)" if run_et.date() != want + L.DAY else f"{want} Form 4 가 통째로 0건 — 저녁분만의 문제가 아니다" if not f4
           else f"접수 시각이 밀린 것으로 보임(8-K {len(k8)}건 중 동부 16시대 {n16}건)" if len(k8) >= L.ACC_MIN_N and n16 < L.ACC_MIN_SHARE * len(k8) else None)
    verdict = f"판정 불가: {why}" if why else "저녁분이 새벽 묶음에 있다" if eve else "저녁분이 새벽 묶음에 없다"
    print(f"  ▶ {want} 접수 Form 4 {len(f4):,}건 중 당일 17:30 뒤 {eve:,}건 — {verdict}")
    print(f"    (접수 시각이 믿을 만한가: 그날 8-K {len(k8):,}건 중 동부 16시대 {n16:,}건 — 평소 40% 안팎, 10% 미만이면 시각이 밀린 것)")
    print("[2] 본문 파일명이 있는 비율(고유 행)")
    for f in ("4", "4/A", "5", "8-K", "424B5", "NT 10-Q", "NT 10-K"):
        v = [r for r in scan["rows"].values() if r["form"] == f]
        print(L.one_line(f"{f:8} {len(v):,}행 · 파일명 있음 {sum(bool(r['primary_doc']) for r in v):,}" + (f" · 예 {next((r['primary_doc'] for r in v if r['primary_doc']), None)!a}" if v else "")))
    return verdict


class Meter:
    """요청마다 걸린 시간과 응답 코드 — 간격(0.2초)이 섞이지 않은 순수 응답 시간."""

    def __init__(self, sec):
        self.real, self.mono, self.got = sec.session.get, sec.mono, []
        sec.session.get = self.get

    def get(self, *a, **k):
        t, code = self.mono(), "오류"
        try:
            r = self.real(*a, **k)
            code = r.status_code
            return r
        finally:
            self.got.append((code, self.mono() - t))

    def show(self, label):
        ms = sorted(1000 * s for _, s in self.got) or [0]
        print(f"  ▶ {label} 응답 시간(머리말까지): 평균 {sum(ms) / len(ms):.0f}ms · 중앙 {ms[len(ms) // 2]:.0f} · 최대 {ms[-1]:.0f} · 응답 코드 {dict(collections.Counter(c for c, _ in self.got))}")
        self.got = []


def rehearse(con, sec, scan, meta, mapping, universe, run_at, clock, want):
    """[3] 이틀 치 흐름을 실제 자료로: want 앞까지를 기준선으로 넣고(시각은 지어낸 값 — 버리는 DB), 지금 묶음을 둘째 실행으로 넣어 전날 Form 4 원문을 받는다."""
    print("\n[3] 이틀 흐름 연습 — 기준선 → 둘째 실행")
    morning = dt.datetime.combine(want, dt.time(3, 45), L.NY)
    old = {**scan, "rows": {k: r for k, r in scan["rows"].items() if r["filing_date"] < want.isoformat()}, "state": {}, "found": {}, "seen_at": morning.astimezone(dt.timezone.utc)}
    tick = itertools.count(1)
    a = L.store_listing(con, old, {**meta, "built": morning - dt.timedelta(minutes=45)}, mapping, "19990101T000000Z", old["seen_at"], lambda: old["seen_at"] + dt.timedelta(seconds=next(tick)))
    print(f"  기준선: {a['status']} · 확정일 {a['settled']} · {a['n_mode']}")
    run_id = run_at.strftime("%Y%m%dT%H%M%SZ")
    b = L.store_listing(con, scan, meta, mapping, run_id, run_at, clock)
    print(f"  둘째 실행: {b['status']} · 확정일 {b['settled']} · {b['n_mode']} · 묶음별 {b['n_new']} · 대기열 {b['queued']}")
    for w in b["warns"]:
        print(f"  ⚠️ {w}")
    x = L.fetch_forms(con, sec, run_id, universe, clock)
    L.report_forms(x)
    print(f"  ▶ 실제 속도 초당 {x['requests'] / x['seconds'] if x['seconds'] else 0:.2f}회(상한 {1 / L.REQ_GAP_S:.0f})")
    mism = con.execute("SELECT COUNT(*) FROM form4_filing f WHERE NOT EXISTS (SELECT 1 FROM event_ledger e WHERE e.accession_no=f.accession_no AND e.cik=f.issuer_cik)").fetchone()[0]
    print(f"  발행사 행이 원장에 없는 공시(다른 상장사가 신고인) {mism}건 · 두 회사에 실린 Form 4 {con.execute('SELECT COUNT(*) FROM (SELECT 1 FROM event_ledger WHERE event_type=? GROUP BY accession_no HAVING COUNT(*)>1)', ('F4',)).fetchone()[0]}건")
    print(f"  무결성 검사: {L.audit(con) or '정상'}")
    return x


def cents(v):
    """분기 묶음(insider_tx)의 주식수 · 단가는 소수 둘째 자리까지다(실측: 2026q3 30,554개 모두) — 원문 값도 같은 자리로 맞춘다. 빈칸은 0 이 아니다."""
    return None if v is None else decimal.Decimal(repr(v)).quantize(decimal.Decimal("0.01"), decimal.ROUND_HALF_UP)


def same_rounded(a, b):
    """거래 묶음 두 개가 둘째 자리 반올림 · 버림 안에서(차이 0.01 미만) 개수까지 같은가. 1센트 다른 것은 다른 것이다."""
    key = lambda t: (t[0] or "", t[1], t[2] is None, cents(t[2]) or 0, t[3] is None, t[3] or 0)  # noqa: E731
    x, y = sorted(a.elements(), key=key), sorted(b.elements(), key=key)
    near = lambda p, q: p is None and q is None or p is not None and q is not None and abs(decimal.Decimal(repr(p)) - decimal.Decimal(repr(q))) < decimal.Decimal("0.01")  # noqa: E731
    return len(x) == len(y) and all(p[:2] == q[:2] and near(p[2], q[2]) and near(p[3], q[3]) for p, q in zip(x, y))


def compare_sample(fund, zf, sec, mapping):
    """[5] 가장 최근 분기 묶음의 P · S 공시 200건을 원문으로 다시 받아 거래일 · 코드 · 주식수 · 단가를 개수까지 견준다. → (견준 비율, 막혔나)"""
    q = fund.execute("SELECT MAX(quarter) FROM insider_tx").fetchone()[0]
    want = collections.defaultdict(collections.Counter)
    for acc, cik, d, code, sh, px in fund.execute("SELECT accn, issuer_cik, trans_date, code, shares, price FROM insider_tx WHERE quarter=? AND issuer_cik IS NOT NULL", (q,)):
        if cik in mapping:
            want[acc, cik][d, code, sh, px] += 1
    keys = random.Random(SEED).sample(sorted(want), min(SAMPLE, len(want)))
    found = L.scan_zip(zf, {c for _, c in keys}, "9999", "9999", "9999", set(keys))["found"]
    print(f"\n[5] 분기 묶음 {q} 의 P · S 공시 {len(keys)}건을 원문과 대조(이번 묶음에서 찾은 것 {len(found)}건)")
    res, bad, stop = collections.Counter(), [], None
    t0, n0 = sec.mono(), sec.n
    for acc, cik in keys:
        if sec.mono() - t0 > SAMPLE_S:
            stop = f"시간 한도 {SAMPLE_S}초"
            break
        if (acc, cik) not in found:
            res["묶음에 없음"] += 1
            continue
        try:
            kind, body = L.get_xml(sec, L.xml_url_path(cik, acc, found[acc, cik]["primary_doc"]), t0 + SAMPLE_S)
            if kind == "blocked":
                stop = f"막힘 {body}"
                break
            if kind != "ok":
                res[f"받기 실패 {body}"] += 1
                continue
            got = collections.Counter((t[1], t[2], t[4], t[5]) for t in L.parse_form4(body)[2])
        except ValueError as e:
            res["해석 실패"] += 1
            bad.append((acc, str(e)))
            continue
        same = "같음" if got == want[acc, cik] else "반올림하면 같음" if same_rounded(got, want[acc, cik]) else "다름"
        res[same] += 1
        if same == "다름":
            bad.append((acc, f"원문에만 {list((got - want[acc, cik]).elements())[:3]} · 분기 묶음에만 {list((want[acc, cik] - got).elements())[:3]}"))
    n = res["같음"] + res["반올림하면 같음"] + res["다름"]
    print(f"  ▶ 견준 것 {n}/{len(keys)} · {dict(res)} · 요청 {sec.n - n0}회 {sec.mono() - t0:.0f}초" + (f" · 멈춤: {stop}" if stop else ""))
    for acc, why in bad:
        print("    " + L.one_line(f"{acc}: {why}"))
    return n / len(keys) if keys else 0, bool(stop and stop.startswith("막힘"))


def show_index(sec, scan, mapping, want):
    """[4] 일별 색인 한 개의 형식 · 갱신 시각 · 같은 단위로 센 건수."""
    try:
        r = sec.get(L.index_path(want), timeout=60)
    except requests.RequestException as e:
        print(f"\n[4] 일별 색인을 받지 못함: {type(e).__name__}")
        return False
    print(f"\n[4] 일별 색인 {L.index_path(want)} → HTTP {r.status_code} · 갱신 {r.headers.get('Last-Modified')} · {len(r.content):,}바이트")
    if r.status_code != 200 or L.is_block_page(r.content):
        return False
    text = r.content.decode("latin-1")
    for line in text.splitlines()[:10]:
        print("   |", L.one_line(line)[:140])
    idx, ours = L.parse_master_index(text, set(mapping)), collections.defaultdict(set)
    for (acc, _), row in scan["rows"].items():
        if row["filing_date"] == want.isoformat():
            ours[row["event_type"]].add(acc)
    for t in sorted(set(idx) | set(ours)):
        a, b = ours[t], idx[t]
        print(f"  {t:5} 묶음 {len(a):5,} · 색인 {len(b):5,} · 같음 {len(a & b):5,} · 색인에만 예 {sorted(b - a)[:3]}")
    return any(idx.values())


def run(data_dir, work_dir, sec, clock=L.utcnow):
    run_at, done = clock(), True
    fund = L.open_ro(Path(data_dir) / "us_fundamentals.db")
    mapping, universe = L.load_mapping(fund), L.load_universe(Path(data_dir) / "us_ohlcv.db")
    tmp = Path(work_dir) / "ledger_submissions.zip.tmp"
    con, _ = L.open_ledger(Path(work_dir) / "us_events.db")
    print(f"▶ SEC 러너 시험 · 시작 {L.iso(run_at)}(동부 {run_at.astimezone(L.NY):%m-%d %H:%M}) · 상장 매핑 {len(mapping):,}곳 · 유니버스 {len(universe):,}종목")
    try:
        zf, meta = L.download_zip(sec, tmp, clock)
        with zf:
            newest = max((i.date_time for i in zf.infolist()), default=None)
            print(f"[0] 묶음 {meta['bytes']:,}바이트 · {meta['seconds']}초 · 갱신 시각 머리말 {L.iso(meta['built']) if meta['built'] else '없음'} · 안쪽 파일의 가장 늦은 시각(시간대 모름) {newest}")
            t0 = sec.mono()
            scan = L.read_listing(con, zf, meta, mapping, run_at, clock)
            share = len(scan["read"]) / max(len(mapping), 1)
            print(f"    읽기 {sec.mono() - t0:.1f}초 · 읽힌 회사 {len(scan['read']):,}/{len(mapping):,}({share:.1%}, 기준 {L.READ_MIN:.0%}) · 못 읽음 {scan['unread'][:5]} · 형식이 틀린 행 {len(scan['bad'])} {scan['bad'][:3]}")
            run_et = run_at.astimezone(L.NY)
            want = L.expected_day(run_et, L.federal_holidays(run_et.year) | L.federal_holidays(run_et.year - 1) | L.federal_holidays(run_et.year + 1))
            verdict = show_listing(scan, want, meta["built"], run_et)
            meter = Meter(sec)
            x = rehearse(con, sec, scan, meta, mapping, universe, run_at, clock, want)
            meter.show("[3]")
            missing = []
            if x["stop"] == "blocked":
                missing = ["[4] 일별 색인", "[5] 200건 대조(SEC 가 요청을 막음)"]
            else:
                if not x["done"]:
                    missing.append("[3] 원문을 하나도 받지 못함")
                if not show_index(sec, scan, mapping, want):          # 요청 1번짜리를 오래 걸리는 대조보다 먼저
                    missing.append("[4] 일별 색인")
                meter.got = []
                share, _ = compare_sample(fund, zf, sec, mapping)
                meter.show("[5]")
                if share < SAMPLE_MIN:
                    missing.append(f"[5] 200건 대조({share:.0%} 만 견줌)")
            if verdict.startswith("판정 불가"):
                missing.append("[1] 저녁 Form 4 유무")
            done = not missing
    finally:
        tmp.unlink(missing_ok=True)
        con.close()
        fund.close()
    print(f"\n시험 {'끝 — 모든 항목을 쟀다' if done else '일부만 끝남 — 재지 못한 것: ' + ' · '.join(missing)}. 요청 {sec.n:,}회 · 정본 · 페이지 · 텔레그램 변경 없음(원장은 버리는 폴더에만 만들었다)")
    return done


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not L.usable_agent(ua):
        sys.exit("SEC_USER_AGENT 가 비어 있거나 한 줄 영문이 아님")
    sys.exit(0 if run(sys.argv[1], sys.argv[2], L.Sec(ua)) else 1)
