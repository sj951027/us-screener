# -*- coding: utf-8 -*-
"""us_watchlist.py — 텔레그램 순위 메시지 맨 아래에 붙는 '[내 보유] 점검'. 읽기 전용 · 네트워크 0 · 관측 표시(점수 미반영 · 매매 신호 아님).
부르는 곳: us_notify_test.main() 의 보내기 직전 한 곳. 입력은 티커뿐이다(수량 · 평단 · 환율 없음).

이 저장소와 Actions 로그 · Release 자산은 공개다. 보유 종목이 새지 않게 지키는 것:
  - 목록은 환경변수 US_WATCHLIST(GitHub Secret) 또는 내 PC 의 _t_us_watchlist.txt(.gitignore 의 _t_* 에 걸린다)에서만 읽는다.
  - 로그(stdout)에는 종목 수만 적는다. 실패해도 예외 글을 적지 않는다 — 글 안에 종목이 들어 있을 수 있다.
  - 파일 · DB · GITHUB_ENV 에 아무것도 쓰지 않는다. 종목을 바깥 사이트에 묻지 않는다.
  - ::add-mask:: 를 쓰지 않는다. 같은 로그에 공개 상위 10 이 찍히므로, 가려진 자리(***)가 곧 보유 종목이 된다.
  - 같은 까닭으로 Secret 은 'my:' 로 시작하는 한 줄이어야 한다. GitHub 는 값 전체와 '각 줄'을 가리므로, 종목만 적은 줄이 있으면(하나든 'A, B' 든)
    수집기가 로그에 찍는 공개 종목 나열에서 그 자리만 ***로 바뀔 수 있다.
    그런 값이면 텔레그램에만 경고를 적는다(로그에 적으면 어디를 볼지 알려 주는 셈이다).

사용(내 PC 에서만): python us_watchlist.py     보낼 줄을 화면에 찍는다. Actions 안에서는 거절한다.
"""
import contextlib
import csv
import datetime as dt
import html
import os
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEY = "US_WATCHLIST"
LOCAL = HERE / "_t_us_watchlist.txt"
RANKS_CSV = HERE / "docs" / "data" / "us_latest.csv"
MODEL = "us_mus_v0"
RISKY = "Secret 을 'my:' 로 시작하는 한 줄로 바꾸고, 이미 돈 실행의 로그는 Actions 에서 지우세요(지금 꼴은 공개 로그의 *** 로 종목이 드러날 수 있음)"
TICKER = re.compile(r"\^?[A-Z0-9][A-Z0-9\-]{0,11}")
RANK_OUT = 200                 # 이 순위 밖이면 적는다(us_notify_test.MISSING_RANK_MAX 와 같은 값)
RANK_DROP = (100, 300)         # 직전 순위가 200 안이면 100, 밖이면 300 계단 이상 밀릴 때 '급락' — 하루에 그럴 비율이 각각 1.5% · 0.2 ~ 1.5%(out_basis.txt)
RSI_N, RSI_HOT, RSI_COLD = 14, 70, 30
MA, MA_BARS = (20, 60), 3      # 최근 3봉 안에 평균선 아래로 내려가 지금도 아래면 '이탈' — 순위를 못 보낸 날의 이탈도 다음 알림에 나온다
BARS = 250                     # RSI(와일더 방식)의 앞부분 영향이 사라질 만큼
FILING_DAYS = 3                # 접수일이 원장의 마지막 확인일에서 이 날수 안인 공시. 순위를 못 보낸 날의 공시도 다음 알림에 나온다
EARN_LAG, EARN_WINDOW = 364, 7   # 예정일 자료가 없어 '작년 실적 8-K(항목 2.02) 접수일 + 364일'로 어림한다 — 맞는 정도는 out_basis.txt
EARN_DONE = 21                 # 어림한 날 앞 21일 안에 이미 발표했으면 적지 않는다
EARN_PRE = 45                  # 작년에 이 날수 안에 2.02 가 또 있었으면 앞의 것은 잠정치 · 인도량 같은 예비 발표로 보고 뺀다
ITEMS = {"1.01": "주요 계약", "1.02": "계약 종료", "1.03": "파산", "2.01": "인수·매각", "2.02": "실적", "2.03": "차입", "2.04": "차입 조기상환 사유", "2.05": "구조조정", "2.06": "손상차손", "3.01": "상장요건 통지",
         "3.02": "미등록 증권 발행", "3.03": "증권 조건 변경", "4.01": "감사인 변경", "4.02": "재무제표 신뢰 불가", "1.05": "사이버 사고", "5.01": "지배권 변경", "5.02": "임원·이사 변동", "5.03": "정관 변경", "5.07": "주총 결과", "7.01": "공정공시", "8.01": "기타 사항"}
SKIP_ITEM = "9.01"             # 첨부 목록
LINE_MAX = 440                 # 한 줄의 글자 수 — 8줄이 모두 차도 4,096자 안에 든다
TELEGRAM_MAX = 4096


def ro(path):
    con = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    return contextlib.closing(con)


# ── 목록 ──────────────────────────────────────────────────────────
def parse(raw):
    """→ ([종목(야후 표기)], 못 읽은 항목 수, 로그 가림표로 드러날 수 있는 꼴인가)"""
    def split(s):
        return [t for t in re.split(r"[,;\s]+", re.sub(r"^\s*my\s*:", "", s, flags=re.I)) if t]
    toks = [t.upper().replace("$", "-P").replace(".", "-").replace("/", "-") for t in split(raw)]
    good = list(dict.fromkeys(t for t in toks if TICKER.fullmatch(t)))
    risky = any(split(x) and not re.match(r"\s*my\s*:", x, re.I) for x in re.split(r"[\r\n]+", raw))
    return good, sum(not TICKER.fullmatch(t) for t in toks), risky


def on_runner():
    return os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"


def watchlist():
    raw = os.environ.get(KEY, "")
    if raw.strip():
        return parse(raw)
    if not on_runner() and LOCAL.is_file():
        return (*parse(LOCAL.read_text(encoding="utf-8-sig"))[:2], False)      # 파일은 로그 가림과 상관없다
    return [], 0, False


# ── 자료 ──────────────────────────────────────────────────────────
def ranks(ohlcv, day):
    """→ (오늘 순위, 직전 세션 순위). 오늘 것은 us_latest.csv, 그 파일이 다른 날짜의 것이면 같은 값을 담은 score_daily."""
    now = {}
    with contextlib.suppress(OSError, KeyError, ValueError):
        with open(RANKS_CSV, encoding="utf-8-sig", newline="") as fh:
            now = {r["symbol"]: int(r["rank"]) for r in csv.DictReader(fh) if r["date"] == day}
    q = "SELECT symbol, rank FROM score_daily WHERE model=? AND date="
    with ro(ohlcv) as con:
        prev = dict(con.execute(q + "(SELECT MAX(date) FROM score_daily WHERE model=? AND date<?)", (MODEL, MODEL, day)))
        return now or dict(con.execute(q + "?", (MODEL, day))), prev


def rsi(c, n=RSI_N):
    """와일더 RSI. 봉이 모자라면 None."""
    if len(c) <= n:
        return None
    d = [b - a for a, b in zip(c, c[1:])]
    up, dn = sum(max(x, 0) for x in d[:n]) / n, sum(max(-x, 0) for x in d[:n]) / n
    for x in d[n:]:
        up, dn = (up * (n - 1) + max(x, 0)) / n, (dn * (n - 1) + max(-x, 0)) / n
    return 50.0 if up == dn == 0 else 100 * up / (up + dn)


def prices(ohlcv, syms, day):
    """→ {종목: dict(close, date, rsi, broke=[(내려간 이동평균, 그 날짜)], hold=분할 반영 의심)}. 봉이 하나도 없는 종목은 빠진다."""
    out = {}
    with ro(ohlcv) as con:
        hold = set()
        for q, a in (("SELECT symbol FROM adjust_queue WHERE reason IN ('split','cliff')", ()), ("SELECT symbol FROM split_events WHERE status IN ('pending','unadjusted') AND date>=?", (f"{int(day[:4]) - 1}{day[4:]}",))):
            with contextlib.suppress(sqlite3.OperationalError):      # 표가 없는 DB
                hold |= {s for (s,) in con.execute(q, a)}
        for s in syms:
            bars = con.execute("SELECT date, close FROM daily_ohlcv WHERE symbol=? AND date<=? AND close>0 ORDER BY date DESC LIMIT ?", (s, day, BARS)).fetchall()[::-1]
            if not bars:
                continue
            c = [x for _, x in bars]
            under = lambda n, k: c[-k] < sum(c[len(c) - k + 1 - n:len(c) - k + 1]) / n      # 뒤에서 k 번째 봉이 n 일 평균 아래인가
            broke = []
            for n in MA:
                k = next((k for k in range(1, MA_BARS + 1) if len(c) >= n + k and under(n, k) and not under(n, k + 1)), None)
                if k and under(n, 1):
                    broke.append((n, bars[-k][0]))
            out[s] = dict(close=c[-1], date=bars[-1][0], rsi=None if s in hold else rsi(c), broke=[] if s in hold else broke, hold=s in hold)
    return out


def listing(seed, syms):
    """→ {종목: ETF 인가}. 최신 상장 목록에 있는 것만."""
    with ro(seed) as con:
        rows = con.execute("SELECT symbol, etf FROM listing_daily WHERE date=(SELECT MAX(date) FROM listing_daily)")
        full = {s.replace("$", "-P").replace(".", "-"): e == "Y" for s, e in rows}
    return {s: full[s] for s in syms if s in full}


def owners(data, syms):
    """{CIK: …} — v59 의 회사 매핑을 그대로 쓴다. 티커를 물려받은 남의 회사 공시가 붙지 않는다."""
    import us_mine_badges as M
    with contextlib.closing(M.open_ro(data / "us_fundamentals.db")) as con:
        return M.owners(con, set(syms))


def filings(data, own):
    """→ (발행 · 지연 · 4.02 {종목: [글]}, 8-K · Form 4 {종목: [글]}, 원장의 마지막 확인일, 이번 세션에 실적 8-K 를 낸 CIK → 접수일)"""
    import us_mine_badges as M
    red, news, told = {}, {}, {}
    with contextlib.closing(M.open_ro(data / "us_events.db")) as con:
        runs = con.execute("SELECT run_id, session_date, settled_date FROM ledger_run ORDER BY run_id").fetchall()
        upto = max(r[2] for r in runs)
        latest = {r[0] for r in runs if r[1] == runs[-1][1]}
        since = (M.day(upto) - dt.timedelta(days=max(FILING_DAYS, EARN_DONE + EARN_WINDOW))).isoformat()
        near = (M.day(upto) - dt.timedelta(days=FILING_DAYS)).isoformat()
        forms, seen = {}, set()
        for r in sorted(M.read_filings(con, ("8K", "OFFER", "SHELF", "LATE", "F4"), since, set(own)), key=lambda r: (r["filed"], r["acc"]), reverse=True):
            kind = M.kind_of(r)
            items = [x for x in r["items"].replace(" ", "").split(",") if x]
            if r["form"] == "8-K" and "2.02" in items:
                told.setdefault(r["cik"], []).append(M.day(r["filed"]))
            if r["filed"] < near:
                continue
            tag = f"({r['filed'][5:]}{' 새로' if r['born'] in latest and r['live'] else ''})"
            for t in M.codes(own, r["cik"], M.day(r["filed"])):
                if (t, r["acc"]) in seen:
                    continue
                seen.add((t, r["acc"]))
                if r["form"] in ("4", "4/A"):
                    row = con.execute("SELECT issuer_cik, codes FROM form4_filing WHERE accession_no=?", (r["acc"],)).fetchone()
                    if row and row[0] != r["cik"]:           # 이 회사가 '신고인'으로 낸 남의 회사 지분 신고
                        continue
                    has = set(re.findall(r"[A-Z]", row[1] or "")) if row else set()
                    what = "내용 미수집" if not row else "·".join(n for k, n in (("P", "매수"), ("S", "매도")) if k in has) or "매매 아님"
                    n = forms.setdefault(t, {})
                    n[what, tag] = n.get((what, tag), 0) + 1
                elif kind == "OFFER":
                    k = M.offer_kind(con, r["acc"])
                    if k not in M.QUIET:                     # 확실한 채권은 빼기로 한 결정(v59)을 따른다
                        red.setdefault(t, []).append(f"424B5 {M.offer_name(k)}{tag}")
                elif r["form"].startswith("8-K"):
                    into = red if kind == "402" else news
                    into.setdefault(t, []).append(r["form"] + " " + "·".join(ITEMS.get(x, x) for x in items if x != SKIP_ITEM or len(items) == 1) + tag)
                else:                                        # S-3 · S-3/A · S-3ASR · NT
                    red.setdefault(t, []).append(r["form"] + tag)
        for t, n in forms.items():
            news.setdefault(t, []).extend(f"Form 4 {what} {k}건{tag}" for (what, tag), k in n.items())
    return red, news, upto, told


def expected(days, today):
    """실적 8-K 접수일들(오늘까지) → 어림한 다음 발표일 | None. 어림한 날의 앞뒤 EARN_WINDOW 일 안이고, 그 발표가 아직 안 나왔을 때만."""
    lag, gap = dt.timedelta(days=EARN_LAG), lambda a, b: (a - b).days
    main = [d + lag for d in days if abs(gap(d + lag, today)) <= EARN_WINDOW and not any(0 < gap(x, d) <= EARN_PRE for x in days)]
    if not main:
        return None
    est, every = min(main), [d + lag for d in days]
    done = lambda d: gap(est, d) <= EARN_DONE and min(every, key=lambda e: abs(gap(e, d))) == est      # 올해 예비 발표는 작년 예비 발표와 짝지어, 본 발표를 '나왔다'고 보지 않는다
    return None if any(done(d) for d in days if d <= today) else est


def earnings(data, own, day, told):
    """→ {종목: 어림한 발표일}. told = 원장에서 본 실적 8-K(주간 자료보다 빠르다). 개편으로 CIK 가 바뀐 회사는 두 CIK 의 날짜를 합쳐 본다."""
    import us_mine_badges as M
    today, days = M.day(day), {}
    with ro(data / "us_fundamentals.db") as con:
        for cik in own:
            got = {M.day(d) for (d,) in con.execute("SELECT filed FROM earnings_events WHERE cik=? AND is_earnings=1 AND form='8-K'", (cik,))} | set(told.get(cik, ()))
            for t in M.codes(own, cik, today):
                days.setdefault(t, set()).update(got - {None})
    return {t: e for t, v in days.items() if (e := expected(v, today))}


# ── 문구 ──────────────────────────────────────────────────────────
def cut(s, n):
    return s if len(s) <= n else s[:n - 1] + "…"


def join(head, items):
    """한 줄. 길면 자르고 '외 N' 을 붙인다. 항목이 없으면 줄을 만들지 않는다."""
    if not items:
        return []
    out, cap = head, LINE_MAX - len(head) - 12
    for k, x in enumerate(items):
        x = cut(x, cap)
        more = f" 외 {len(items) - k}"
        if len(out) + len(x) + 3 + len(more) > LINE_MAX and k:
            return [out + more]
        out += (" · " if k else " ") + x
    return [out]


def section(syms, bad, risky, data, day):
    """→ 붙일 글(텔레그램 HTML), 많아야 8줄. 어느 자료 하나를 못 읽어도 나머지는 적고, 못 읽은 것은 적는다."""
    data, broken = Path(data), []

    def get(name, fn, empty):
        try:
            return fn()
        except Exception as e:                               # 예외 글에는 종목이 들어갈 수 있다 — 종류만
            broken.append(f"{name} 확인 실패({type(e).__name__})")
            return empty
    now, prev = get("순위", lambda: ranks(data / "us_ohlcv.db", day), ({}, {}))
    px = get("시세", lambda: prices(data / "us_ohlcv.db", syms, day), {})
    listed = get("상장 목록", lambda: listing(data / "us_seed.db", syms), None)
    own = get("회사 표", lambda: owners(data, syms), None)
    owned, own = own is not None, own or {}
    red, news, upto, told = get("공시", lambda: filings(data, own), ({}, {}, None, {}))
    earn = get("실적 어림", lambda: earnings(data, own, day, told), {})
    if not now:
        broken.append("오늘 순위 기록 없음")
    if upto and upto.replace("-", "") < day:
        broken.append(f"공시는 {upto[5:]} 접수분까지")

    rank, heat, out, quiet = [], [], [], []
    for s in syms:
        p, r, b = px.get(s), now.get(s), prev.get(s)
        warm = [] if not p else [f"RSI {p['rsi']:.0f} {'과열' if p['rsi'] > RSI_HOT else '침체'}"] if p["rsi"] is not None and not RSI_COLD <= p["rsi"] <= RSI_HOT else []
        warm += [f"{n}일선 이탈" + (f"({d[4:6]}-{d[6:]})" if d != p["date"] else "") for n, d in p["broke"]] if p else []
        warm += ["분할 반영 의심(RSI·이평 생략)"] if p and p["hold"] else []
        late = f"({p['date'][4:6]}-{p['date'][6:]} 봉)" if p and p["date"] != day else ""
        if warm:
            heat.append(f"{s} {'·'.join(warm)}{late}")
        state = f"{p['close']:,.2f}" + (f" RSI {p['rsi']:.0f}" if p["rsi"] is not None else "") + late if p else "시세 없음"
        if r is None and b is not None and now:
            rank.append((0, f"{s} 순위에서 빠짐(직전 {b:,}위){late}"))
        elif r is None:
            kind = "ETF" if (listed or {}).get(s) else "순위 기록 없음" if not now else "순위 대상 아님" if p or listed is None or s in listed else "상장 목록에 없음"
            out.append(f"{s} {kind}" + (f" {state}" if p or kind != "상장 목록에 없음" else ""))
        else:
            drop = r - b if b else 0
            why = f" 새로 {RANK_OUT}위 밖" if r > RANK_OUT and b and b <= RANK_OUT else " 급락" if drop >= RANK_DROP[bool(b and b > RANK_OUT)] else ""
            if why or r > RANK_OUT:
                rank.append((1 if why else 2, f"{s} {r:,}위{why}" + (f"(직전 {b:,})" if b else "")))
            elif not warm and not any(s in x for x in (red, news, earn)):
                quiet.append(f"{s} {r}위 {state}")
    flat = lambda d: [f"{s} {'·'.join(d[s])}" for s in syms if s in d]
    notes = ([f"못 읽은 항목 {bad}개"] if bad else []) + broken
    lost = [s for s in syms if owned and (listed or {}).get(s) is False and not any(s in v for _, v in own.values())]
    if lost:
        notes.append(f"회사 번호(CIK)를 몰라 공시를 못 보는 종목: {', '.join(lost[:10])}" + (f" 외 {len(lost) - 10}" if len(lost) > 10 else ""))
    if risky:
        notes.insert(0, RISKY)
    body = (join(f"📉 순위({RANK_OUT}위 밖·급락):", [x for _, x in sorted(rank, key=lambda x: x[0])])
            + join("🌡 과열·이탈:", heat)
            + join(f"📅 실적 8-K 예상(작년 날짜로 어림, ±{EARN_WINDOW}일):", [f"{s} {earn[s]:%m-%d}경" for s in syms if s in earn])
            + join("🧨 증권 발행·제출 지연·재무제표 신뢰:", flat(red))
            + join("📄 8-K·Form 4:", flat(news))
            + join("⏭ 유니버스 밖:", out)
            + join("▫️ 새로 걸린 항목 없음:", quiet))
    head = f"👜 <b>[내 보유] 점검</b> {len(syms)}종목 · {day[4:6]}-{day[6:]} (관측 · 매매 신호 아님)"
    warn = " ⚠️ " + html.escape(cut(" · ".join(notes), LINE_MAX), quote=False) if notes else ""
    return "\n".join([head + warn] + [html.escape(x, quote=False) for x in body])


def size(s):
    """텔레그램이 세는 글자 수(UTF-16 단위). 태그까지 세어 실제보다 크게 잡는다."""
    return len(s.encode("utf-16-le")) // 2


def attach(msg, data, day):
    """보낼 메시지 목록. 목록이 비어 있으면 [msg] 그대로(로그도 없다). 한 통에 안 들어가면 따로 한 통. 예외를 내지 않는다."""
    risky = False
    try:
        syms, bad, risky = watchlist()
        if not syms and not bad:
            return [msg]
        text = section(syms, bad, risky, data, day)
        print(f"보유 점검: {len(syms)}종목")
    except Exception as e:
        print(f"::warning::보유 점검 실패(비치명): {type(e).__name__}")
        text = f"👜 <b>[내 보유] 점검</b> 실패({type(e).__name__})" + (f" ⚠️ {RISKY}" if risky else "")
    both = f"{msg}\n\n{text}"
    return [both] if size(both) <= TELEGRAM_MAX else [msg, text]


def main():
    if on_runner():
        sys.exit("공개 로그에 종목이 찍히므로 Actions 에서는 실행하지 않는다.")
    syms, bad, risky = watchlist()
    if not syms and not bad:
        sys.exit(f"목록이 없다 — 환경변수 {KEY} 또는 {LOCAL.name}")
    data = Path(os.environ.get("US_DATA_DIR", "").strip() or HERE.parent / "us-screener-data")
    with ro(data / "us_ohlcv.db") as con:
        day = con.execute("SELECT MAX(date) FROM score_daily WHERE model=?", (MODEL,)).fetchone()[0]
    print(section(syms, bad, risky, data, day))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
