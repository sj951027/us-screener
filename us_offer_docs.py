# -*- coding: utf-8 -*-
"""us_offer_docs.py — 공시 원장의 424B5 문서 앞 128KB 만 받아 무엇을 파는 접수물인지(보통주 증자 · ATM · 채권 · 우선주 …) 적는다(v59). 관측 전용 · 점수 미반영.

원장(us_events.db)에 쓰는 것은 수집기 하나뿐이라는 약속을 지킨다 — 이 모듈은 수집기의 collect() 안에서, 수집기가 연 연결로 불린다. 스키마는 바꾸지 않는다.
  1) enqueue   점수 유니버스 회사(CIK 로 잇는다)의 최근 424B5 중 발췌가 없는 것을 fetch_queue(kind='mine_doc')에 넣는다
  2) fetch     앞 128KB 를 받아 글자로 바꾸고 앞 5,000자를 event_text(kind='raw_snippet')에 넣는다. 넣은 것은 대기열에서 지운다(한 트랜잭션)
  3) judge     지금 규칙으로 아직 판정하지 않은 발췌를 us_rules_424b5.classify 로 갈라 event_text(kind='sensor')에 넣는다
받기와 판정을 나눈 까닭: 규칙을 고쳐도 다시 받지 않는다. 새 판정은 새 행(producer_ver = 규칙 해시 + 장치 · 글자 변환 버전)이고 옛 판정은 남는다.

SEC 에 앞부분만 달라고 따로 부탁하지 않고(Range 는 무시된다), 압축 전송으로 받다가 128KB 가 차면 연결을 닫는다. 실측: research/m4_424b5_stage2_20261231/REPORT.md §2.
비치명 · 관측 전용: 점수와 순위에 닿지 않는다. 판정은 표지의 문구를 정규식으로 읽은 것이다 — 전환사채와 기존 주주 매도(resale)는 표본이 거의 없어 정확도를 모른다.
"""
import collections
import hashlib
import html
import json
import re
import unicodedata
import warnings
from pathlib import Path

import bs4          # noqa: F401 — html_to_text 가 늦게 부르는 것을 먼저 부른다: 없으면 문서마다 실패로 세지 않고 이 단계 전체가 실패한다
import lxml         # noqa: F401
import requests

import us_event_ledger_collector as L
import us_mine_badges as B
import us_rules_424b5 as R      # 얼린 규칙(research/m4_8k_sensor_20261227/rules_424b5.py 와 바이트까지 같다) — 고치면 해시가 바뀌어 모두 다시 판정한다

warnings.filterwarnings("ignore", message=".*XML document.*")      # iXBRL 머리말이 붙은 HTML 마다 뜨는 bs4 의 안내

KIND = "mine_doc"
HEAD = 128 * 1024                 # 골든 190건 모두 이 안에서 규칙이 쓰는 5,000자가 나왔다(research/m4_ledger_consumer_20261229/out_bytes.txt)
SNIPPET = 5000                    # classify() 가 보는 글자 수 — 발췌만으로 판정을 그대로 되풀이할 수 있다
TEXT_PRODUCER, TEXT_VER = "html_head", "1"      # 글자로 바꾸는 방법이 바뀌면 TEXT_VER 를 올린다
PRODUCER = "rules_424b5"
RULES_SHA = hashlib.sha256(Path(R.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]
GUARD_VER = "3"                   # doubts() 를 고치면 올린다
PRODUCER_VER = f"{RULES_SHA}-g{GUARD_VER}-t{TEXT_VER}"      # 규칙 · 의심 장치 · 글자 변환 중 하나만 바뀌어도 다시 판정한다
WINDOW_DAYS = 10                  # 배지를 보이는 날수(us_mine_badges.KEEP_DAYS['OFFER'])와 같다 — 지난 것은 받아도 쓸 데가 없다
BUDGET_S = 60                     # 하루 최대 28건이면 몇 초다. SEC 가 느린 날 뒤 단계를 붙잡지 않게
DOC_LIMIT_S = 10                  # 한 건의 한도 — 멈춘 문서 하나가 예산을 다 쓰면 그날의 나머지가 모두 미구분이 된다


# ── HTML → 글자(research/m4_8k_sensor_20261227/common.py 의 것 그대로. 고치면 TEXT_VER 를 올린다) ──
_FIX = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2212": "-",
        "\u00ad": "", "\u200b": "", "\ufeff": ""}


def norm(s):
    s = unicodedata.normalize("NFKC", s)
    for a, b in _FIX.items():
        s = s.replace(a, b)
    return re.sub(r"[ \t\r\f\v]+", " ", s)


def html_to_text(raw):
    """태그 제거. 표는 한 행을 한 줄로('칸 | 칸'), 문단은 줄바꿈. 표 행은 앞에 '¦ ' 를 붙여 본문과 구분한다."""
    from bs4 import BeautifulSoup
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    low = raw[:4000].lower()
    if "<html" not in low and "<div" not in low and "<p" not in low and "<table" not in low and "<body" not in raw[:20000].lower():
        return "\n".join(x.strip() for x in norm(html.unescape(re.sub(r"<[^>]{1,200}>", " ", raw))).split("\n") if x.strip())
    s = BeautifulSoup(raw, "lxml")
    for t in s(["script", "style", "head", "title"]):
        t.decompose()
    for t in s.find_all(re.compile(r"^ix:(header|hidden)$", re.I)):
        t.decompose()
    for t in s.find_all(style=re.compile(r"display\s*:\s*none", re.I)):
        t.decompose()
    for tb in reversed(s.find_all("table")):          # 안쪽 표부터
        rows = []
        for tr in tb.find_all("tr"):
            cells = [re.sub(r"\s+", " ", norm(c.get_text(" "))).strip() for c in tr.find_all(["td", "th"], recursive=False)]
            cells = [c for c in cells if c]
            if cells:
                rows.append(cells)
        multi = sum(len(r) >= 2 for r in rows)
        if rows and multi >= 2 and sum(any(ch.isdigit() for ch in " ".join(r)) for r in rows) >= 2:
            txt = "\n".join("\u00a6 " + " | ".join(r) for r in rows)
        else:                                          # 배치용 표(글머리표 등)는 본문으로
            txt = "\n".join(" ".join(r) for r in rows)
        tb.replace_with("\n" + txt + "\n")
    for br in s.find_all("br"):
        br.replace_with("\n")
    for t in s.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"]):
        t.insert_before("\n")
        t.insert_after("\n")
    out = []
    for ln in norm(s.get_text()).split("\n"):
        ln = ln.strip()
        if ln:
            out.append(ln)
    return "\n".join(out)


# ── 1) 대기열에 넣기 ──────────────────────────────────────────────
def enqueue(con, own, settled, now):
    """own = us_mine_badges.owners(). 발췌가 없는 유니버스 424B5 → 대기열. 이번 실행에서 처음 본 것만이 아니라 창 전체를 본다 — 지난 실행이 이 단계 전에 죽었어도, 뒤늦게 유니버스에 든 회사도 따라잡는다. → 넣은 수"""
    since = (settled - WINDOW_DAYS * L.DAY).isoformat()
    rows = con.execute("SELECT accession_no, MIN(cik), MAX(primary_doc), group_concat(cik), MIN(filing_date) FROM event_ledger e WHERE event_type='OFFER' AND filing_date>=? "
                       "AND NOT EXISTS (SELECT 1 FROM event_text t WHERE t.accession_no=e.accession_no AND t.kind='raw_snippet' AND t.producer=? AND t.producer_ver=?) "
                       "AND NOT EXISTS (SELECT 1 FROM fetch_queue q WHERE q.accession_no=e.accession_no AND q.kind=?) GROUP BY accession_no", (since, TEXT_PRODUCER, TEXT_VER, KIND)).fetchall()
    rows = [(a, KIND, c, d, now) for a, c, d, ciks, filed in rows if any(B.codes(own, int(x), L.dt.date.fromisoformat(filed)) for x in ciks.split(","))]
    with L.transaction(con):
        con.executemany("INSERT INTO fetch_queue (accession_no, kind, cik, primary_doc, queued_at) VALUES (?,?,?,?,?)", rows)
        # 창을 벗어난 것은 더 시도하지 않는다 — 한 문서만 늘 5xx 인 채로 '밀림' 경고가 영영 울리지 않게
        con.execute("UPDATE fetch_queue SET status='failed', last_error='기한 지남: ' || coalesce(last_error,'') WHERE kind=? AND status='pending' "
                    "AND NOT EXISTS (SELECT 1 FROM event_ledger e WHERE e.accession_no=fetch_queue.accession_no AND e.filing_date>=?)", (KIND, since))
    return len(rows)


# ── 2) 앞 128KB 받기 ──────────────────────────────────────────────
def get_head(sec, path, head=HEAD):
    """한 번 받는다 → ('ok', 앞부분, 더 있나) · ('blocked' | 'retry' | 'bad', 이유, None). 상태의 뜻은 수집기의 get_xml 과 같고, 다시 받기는 fetch 가 맨 뒤에 한다."""
    try:
        t0 = sec.mono()
        with sec.get(path, timeout=DOC_LIMIT_S, stream=True) as r:
            if r.status_code >= 500 or r.status_code == 408:
                return "retry", f"HTTP {r.status_code}", None
            if r.status_code in (403, 429):
                return "blocked", f"HTTP {r.status_code}", None
            if r.status_code != 200:
                return "bad", f"HTTP {r.status_code}", None
            body = bytearray()
            for chunk in L.pieces(r, 1 << 14):
                body += chunk
                if len(body) > head:                     # 한 바이트라도 넘겨 봐야 '더 있음'을 안다
                    break
                if sec.mono() - t0 > DOC_LIMIT_S:
                    return "retry", f"{DOC_LIMIT_S}초 안에 다 받지 못함", None
    except L.Transient as e:
        return "retry", str(e), None
    except requests.RequestException as e:
        return "retry", type(e).__name__, None
    if L.is_block_page(bytes(body[:20000])):
        return "blocked", "200 이지만 차단 안내 페이지", None
    return "ok", bytes(body[:head]), len(body) > head


def snippet(body):
    """앞부분(HTML 이 중간에 끊겨 있어도 된다) → 앞 5,000자. 글자가 없으면 ValueError."""
    text = html_to_text(body)
    if not text.strip():
        raise ValueError("글자가 없는 문서")
    return text[:SNIPPET]


def fetch(con, sec, run_id, clock, budget=BUDGET_S):
    """대기열의 본문을 받는다 — 접수가 새것부터(오래된 것은 배지가 곧 사라진다), 지난번에 실패한 것은 뒤로, 그중 오래 안 물어본 것부터. 시간 초과 · 5xx 는 한 바퀴 돈 뒤 한 번만 더. → 결과 dict"""
    todo = con.execute("SELECT q.accession_no, q.cik, q.primary_doc, q.attempts, q.queued_at, coalesce(q.last_error,'') LIKE '차단%' FROM fetch_queue q WHERE q.kind=? AND q.status='pending' "
                       "ORDER BY q.last_error IS NOT NULL, q.last_try_at, (SELECT MAX(filing_date) FROM event_ledger e WHERE e.accession_no=q.accession_no) DESC, q.accession_no", (KIND,)).fetchall()
    res, errors, refused, stop, again = collections.Counter(), collections.Counter(), [], None, set()
    n0, t0 = sec.n, sec.mono()
    deadline = t0 + budget

    def note_error(acc, tries, why):
        con.execute("UPDATE fetch_queue SET attempts=?, last_error=?, last_try_at=?, status=? WHERE accession_no=? AND kind=?", (tries, why, L.iso(clock()), "failed" if tries >= L.MAX_ATTEMPTS else "pending", acc, KIND))
    for acc, cik, doc, attempts, queued_at, was_blocked in todo:      # 도는 동안 뒤에 붙는다(다시 받을 것)
        if sec.mono() >= deadline:
            stop = "budget"
            break
        try:
            kind, body, more = get_head(sec, L.xml_url_path(cik, acc, doc))
        except ValueError as e:
            kind, body = "bad", str(e)
        if kind == "blocked" and was_blocked and res["done"]:       # 다른 것은 잘 받았는데 지난번에 막힌 그 문서만 또 막힘 = 문서가 막힌 것
            kind, body = "bad", f"차단: {body}"
        if kind == "retry" and acc not in again:
            again.add(acc)
            todo.append((acc, cik, doc, attempts, queued_at, was_blocked))
            note_error(acc, attempts, L.one_line(body))             # 다시 받기 전에 예산이 끝나도 이유가 남는다
            continue
        if kind == "blocked":
            stop = "blocked"
            errors[body] += 1
            note_error(acc, attempts, f"차단: {body}")
            break
        if kind == "ok":
            try:
                text = snippet(body)
                meta = {"head_bytes": len(body), "more": more, "chars": len(text)}
                with L.transaction(con):          # 발췌와 대기열 삭제는 한 덩어리 — 어디서 죽어도 다시 받거나 이미 있거나 둘 중 하나다
                    con.execute("INSERT INTO event_text (accession_no, kind, producer, producer_ver, source_doc, content, meta, created_at, run_id) VALUES (?,'raw_snippet',?,?,?,?,?,?,?)",
                                (acc, TEXT_PRODUCER, TEXT_VER, doc, text, json.dumps(meta), max(L.iso(clock()), queued_at), run_id))
                    con.execute("DELETE FROM fetch_queue WHERE accession_no=? AND kind=?", (acc, KIND))
                res["done"] += 1
                continue
            except Exception as e:                # HTML 해석기가 어떤 예외를 낼지 모른다 — 그 문서만 실패로 센다
                kind, body = "parse", f"해석 실패: {type(e).__name__}: {e}"
        res[kind] += 1
        why = L.one_line(body)
        errors[why[:80]] += 1
        if kind != "retry":                                         # SEC 쪽 일시 장애는 횟수에 넣지 않는다
            refused.append((acc, attempts, why))
        note_error(acc, attempts, why)
    if res["done"] or len(refused) < L.WRONG_URL_N:                 # 하나도 못 받고 모두 거절 · 해석 실패면 문서가 아니라 주소 규칙이나 해석기가 틀린 것이라 횟수를 올리지 않는다
        for acc, attempts, why in refused:
            note_error(acc, attempts + 1, why)
    return dict(done=res["done"], parse_fail=res["parse"], bad=res["bad"], retry=res["retry"], stop=stop, requests=sec.n - n0, seconds=round(sec.mono() - t0, 1), errors=dict(errors.most_common(5)))


# ── 3) 판정 ───────────────────────────────────────────────────────
COMMON_TITLE = re.compile(r"^(?:up to )?(?:[$\d][\d,.]*(?: million| billion)? )?(?:of )?(?:shares? )?(?:of )?(?:our )?" + R.COMMON + r"(?: offered.*)?$"
                          r"|\bwe are (?:also )?(?:offering|selling)[^.;]{0,80}\bshares of (?:our )?" + R.COMMON, re.I | re.M)
# 채권 표지에 보통주가 딸려 나오는 문구: 바꿀 수 있다 · 신주인수권 · 함께 발행하거나 판다. '바꿀 수 없다' · 표의 다른 칸 · '이미 발행된 주식'은 뺀다
WITH_COMMON = re.compile(r"(?<!not )(?<!not be )\b(?:convert(?:ible|ed)?|conversion|exchangeable|warrants?|issu(?:e|able|ing|ance)|sell(?:ing)?|offer(?:ing|ed)?)\b[^.;|]{0,160}?\b" + R.COMMON
                         + r"|\b" + R.COMMON + r"[^.;|]{0,60}?\b(?:issuable|upon (?:the )?(?:conversion|exercise))\b", re.I)
PREFERRED = re.compile(r"\bpreferred (?:stock|shares?|units?)\b", re.I)


# ATM 한도를 줄이거나 멈추려고 낸 서류임을 밝히는 문장(v60): '이 보충서의 목적은 … 줄이는 것' · '우리는 … 한도를 줄이고 있다'. 낱말만 보면 안 된다 —
# 옛 계약을 끝내고 새로 여는 서류 · 끝나는 조건 · 판매 대리인이나 수수료만 바꾸는 서류에도 같은 낱말이 나온다. 근거: research/v60_integration_20270101/REPORT.md §2
_STOP = r"(?-i:(?<![ .][A-Z])(?<!\bCo)(?<!\bInc)\. [A-Z])"      # 문장의 끝. 'H.C. Wainwright' · 'Inc. and' 는 끝이 아니다
_THIS, _REST = r"this (?:prospectus supplement|supplement|amendment)", rf"(?:(?!{_STOP}).)"
ATM_CUT = re.compile(rf"\b(?:(?:(?:purpose of|filing) {_THIS}|{_THIS} is being filed)\b{_REST}{{0,260}}?"
                     r"\b(?:to (?:reduce|decrease|suspend|terminate|discontinue|cease)|to (?:reflect|disclose|announce) (?:the|a|our) (?:reduction|decrease|suspension|termination))\b"
                     rf"|we are (?:reducing|decreasing|suspending)\b(?={_REST}{{0,60}}\b(?:aggregate|maximum|at[- ]the[- ]market|ATM|sales agreement|offering price|(?:amount|number) of (?:our )?(?:shares|common|ordinary|adss?))\b))"
                     rf"(?!{_REST}{{0,80}}\b(?:(?:prior|previous) (?:[\w-]+ ){{0,4}}(?:agreement|offering|program|prospectus)|commissions?|compensation|as (?:a |our )?(?:sales )?agents?)\b){_REST}*", re.I)
ATM_MORE = re.compile(r"\bto offer\b|\bnew (?:[\w-]+ ){0,4}agreement|\bincreas|\badditional shares", re.I)      # 같은 문장에서 새로 팔거나 늘리기도 하면 축소 서류가 아니다


def atm_cut(flat):
    return any(not ATM_MORE.search(m.group()) for m in ATM_CUT.finditer(flat))


def doubts(kind, text):
    """규칙이 확신한다고 한 것을 '불확실'로 낮출 까닭 → 문구 | None. 규칙 파일은 얼려 두었으므로 종류는 바꾸지 않고 확신만 낮춘다. 잘못 낮추면 '(불확실)' 이 붙을 뿐이지만, 잘못 확신하면 증자가 채권으로 묻힌다."""
    flat = " ".join(text.split())                # 원문의 줄바꿈이 문구를 끊는다 — EONR 12-28 의 'not receive any of⏎the proceeds' 를 규칙이 놓쳤다
    if kind in ("common", "atm") and R.SELLER.search(flat) and R.NOPROC.search(flat) and not re.search(r"\bwe are (?:offering|selling)", flat, re.I):
        return "기존 주주 매도 문구"
    if kind in ("common", "atm") and atm_cut(flat):
        return "ATM 을 줄이거나 멈춘다는 서류"
    if kind == "debt" and (R.ATM.search(flat) or WITH_COMMON.search(flat)):
        return "채권인데 ATM 이나 보통주가 딸린 문구"
    if kind in ("debt", "preferred") and COMMON_TITLE.search(text):
        return "보통주 제목이 함께 있음"
    if kind == "atm":
        p, c = PREFERRED.search(flat), re.search(R.COMMON, flat, re.I)
        if p and c and p.start() < c.start():
            return "우선주가 보통주보다 먼저 나옴"
    return None


def verdict(text):
    kind, sure, ev = R.classify(text)
    why = doubts(kind, text) if sure else None
    return {"kind": kind, "sure": bool(sure) and not why, "dilutive": R.dilutive(kind), "evidence": ev, **({"doubt": why} if why else {})}


def judge(con, run_id, clock):
    """지금 규칙의 판정이 없는 발췌를 모두 판정한다(네트워크 0). → {종류: 건수}"""
    rows = con.execute("SELECT accession_no, source_doc, part, content, created_at FROM event_text t WHERE kind='raw_snippet' AND producer=? AND producer_ver=? "
                       "AND NOT EXISTS (SELECT 1 FROM event_text s WHERE s.accession_no=t.accession_no AND s.kind='sensor' AND s.producer=? AND s.producer_ver=? AND s.source_doc=t.source_doc AND s.part=t.part)",
                       (TEXT_PRODUCER, TEXT_VER, PRODUCER, PRODUCER_VER)).fetchall()
    out = collections.Counter()
    with L.transaction(con):
        for acc, doc, part, text, seen in rows:
            v = verdict(text)
            con.execute("INSERT INTO event_text (accession_no, kind, producer, producer_ver, source_doc, part, content, meta, created_at, run_id) VALUES (?,'sensor',?,?,?,?,?,?,?,?)",
                        (acc, PRODUCER, PRODUCER_VER, doc, part, json.dumps(v, ensure_ascii=False), json.dumps({"text": f"{TEXT_PRODUCER}/{TEXT_VER}"}), max(L.iso(clock()), seen), run_id))
            out[v["kind"]] += 1
    return dict(out)


# ── 수집기가 부르는 것 ────────────────────────────────────────────
def run(con, sec, run_id, own, settled, clock, budget=BUDGET_S):
    """대기열 → 받기 → 판정. 결과를 ledger_run_step(step='mine_doc')에 적고 돌려준다. 예외는 수집기의 stage() 가 받는다."""
    if not own:                                   # 유니버스를 못 읽은 날은 새로 넣지 않는다. 창 전체를 보므로 다음 실행이 따라잡는다
        L.warn("424B5 본문: 점수 유니버스가 비어 새로 넣지 않음")
    listed_at = con.execute("SELECT listed_at FROM ledger_run WHERE run_id=?", (run_id,)).fetchone()[0]      # 지금 시각으로 적으면 이번 실행의 커밋보다 늦어 queue_overdue 가 한 실행 늦게 센다
    queued = enqueue(con, own, settled, listed_at)
    x = fetch(con, sec, run_id, clock, budget)
    kinds = judge(con, run_id, clock)
    left, failed = con.execute("SELECT COUNT(CASE WHEN status='pending' THEN 1 END), COUNT(CASE WHEN status='failed' THEN 1 END) FROM fetch_queue WHERE kind=?", (KIND,)).fetchone()
    x.update(queued=queued, left=left, failed=failed, kinds=kinds)
    L.add_step(con, run_id, KIND, clock, x["done"], left, failed, {k: x[k] for k in ("queued", "parse_fail", "bad", "retry", "stop", "requests", "seconds", "errors", "kinds")})
    report(x, L.queue_overdue(con, KIND))
    return x


def report(x, overdue):
    print(f"  424B5 본문: 받음 {x['done']} · 남음 {x['left']} · 포기 {x['failed']} · 요청 {x['requests']}회 {x['seconds']}초 · 판정 {x['kinds'] or '없음'}" + (f" · 멈춤 {x['stop']}" if x["stop"] else "") + (f" · 오류 {x['errors']}" if x["errors"] else ""))
    if x["stop"] == "blocked":
        L.warn(f"SEC 가 424B5 본문 요청을 막음({x['errors']}) — 남은 {x['left']}건은 다음 실행")
    lost = x["parse_fail"] + x["bad"]
    if lost >= L.PARSE_FAIL_N or lost and not x["done"]:             # 하루 6건뿐이라 1% 기준은 뜻이 없다
        say = L.soft_fail if lost >= L.PARSE_FAIL_N and not x["done"] else L.warn      # 여럿인데 하나도 못 받았으면 규칙이나 해석기가 깨진 것 — 실패 알림까지 올린다
        say(f"424B5 본문 {x['done'] + lost}건 중 해석 실패 {x['parse_fail']} · 받기 거절 {x['bad']} — {x['errors']}")
    if overdue:
        L.warn(f"424B5 본문이 밀림 — {overdue}건이 실행 {L.QUEUE_MAX_RUNS}번을 넘김(그 공시는 '미구분'으로 보인다)")
