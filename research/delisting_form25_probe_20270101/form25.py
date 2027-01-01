# -*- coding: utf-8 -*-
"""form25.py — SEC Form 25(상장폐지) · Form 15(등록말소) 파서 시제품. 네트워크 0 · 파일 쓰기 0.

  read_index(분기 색인)     → (접수, 회사)마다 한 줄. 거래소가 낸 25-NSE 는 회사와 거래소 양쪽에 실리므로 회사 쪽만 남긴다
  parse(제출 원문 .txt)     → 회사 · 거래소 · 증권 종류 · 적용 규칙 · 까닭
  link(CIK, 접수일)         → 종목코드. Form 25 에는 종목코드가 없어 정본의 cik_ticker 와 insider_tx(분기 묶음에 적힌 그때의 코드)로 잇는다

까닭(reason)은 규칙 17 CFR 240.12d2-2 의 갈래를 옮긴 것이다:
  (a)(1) · (a)(2) 상환 · 만기 → redeemed / (a)(3) 다른 증권이나 현금으로 바뀜(대개 합병) → converted / (a)(4) 권리 소멸 → extinguished
  (b) 거래소가 내쫓음 → struck / (c) 회사가 스스로 뺌(거래소 옮기기 포함) → voluntary
Form 25 가 곧 '회사가 죽었다'가 아니다: 워런트 · 채권 · ETF 만 빠지거나, (c) 로 다른 거래소로 옮긴 것이 섞인다."""
import gzip
import html
import re
import unicodedata

PARSER_VER = "1"
FORM25 = ("25", "25/A", "25-NSE", "25-NSE/A")
FORM15 = ("15-12B", "15-12B/A", "15-12G", "15-12G/A", "15-15D", "15-15D/A", "15F-12B", "15F-12B/A", "15F-12G", "15F-12G/A", "15F-15D", "15F-15D/A")
ROW = re.compile(r"^(\S.*?)\s{2,}(.*?)\s+(\d{1,10})\s+(\d{4}-\d{2}-\d{2})\s+(edgar/data/\d+/(\d{10}-\d{2}-\d{6})\.txt)\s*$")
EXCHANGE = re.compile(r"\bNYSE\b|STOCK EXCHANGE|NASDAQ (?:STOCK MARKET|OMX|PHLX|BX|TEXAS)|CBOE .*EXCHANGE|\bBATS .*EXCHANGE|INVESTORS EXCHANGE|LONG[- ]TERM STOCK", re.I)
REASON = {"(a)(1)": "redeemed", "(a)(2)": "redeemed", "(a)(3)": "converted", "(a)(4)": "extinguished", "(b)": "struck", "(c)": "voluntary"}


# ── 색인 ──────────────────────────────────────────────────────────
def index_rows(lines):
    for ln in lines:
        m = ROW.match(ln)
        if m and m[1] in FORM25 + FORM15:
            yield dict(form=m[1], company=m[2], cik=int(m[3]), filed=m[4], path=m[5], accn=m[6])


def companies(rows):
    """거래소 쪽 줄을 뺀다. 여러 회사가 함께 낸 서류는 회사마다 한 줄씩 남긴다 — 건수는 접수번호로 세고, 잇기는 (접수번호, CIK)로 한다.
    거래소 자신만 있는 접수(없어야 정상)는 그대로 둔다."""
    by = {}
    for r in rows:
        by.setdefault(r["accn"], {}).setdefault(r["cik"], r)
    return [r for v in by.values() for r in ([x for x in v.values() if not EXCHANGE.search(x["company"])] or v.values())]


def read_index(path):
    with gzip.open(path, "rt", encoding="latin-1") as fh:
        return companies(index_rows(fh))


# ── 원문 ──────────────────────────────────────────────────────────
def flat(s):
    """HTML → 한 줄 글자. 네모 칸 기호는 남긴다(NFKC 는 빈칸 기호 '¨' 를 망가뜨려 쓰지 않는다)."""
    s = re.sub(r"(?is)<(script|style|title)\b.*?</\1>", " ", s)
    s = html.unescape(re.sub(r"(?s)<[^>]*>", " ", s))
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    return re.sub(r"[\s_]+", " ", s.replace("\u2019", "'")).strip()


def field(text, name):
    m = re.search(rf"^{re.escape(name)}:[ \t]*(.+?)[ \t]*$", text, re.M)
    return m[1] if m else None


def tag(xml, name):
    m = re.search(rf"<{name}>(.*?)</{name}>", xml, re.S)
    return " ".join(html.unescape(m[1]).split()) if m else None


CHECKED = re.compile(r"[\u2611\u2612\u2713\u2714\u25a0\u25fc\u00fe\u00fd]|(?<![\w.])[xX](?![\w.])")
BOX = re.compile(CHECKED.pattern + r"|[\u2610\u25a1\u25fb\u00a8\u2751\u274f]|\[\s*\]|(?<!\w)o(?!\w)")
RULE25 = re.compile(r"(?:17\s*CFR\s*)?240\.\s*12d2-2\s*(\(a\)\s*\([1-4]\)|\([bc]\))", re.I)
RULE15 = re.compile(r"Rule\s*((?:12g-4|12h-3|12h-6|15d-6|15d-22)\s*(?:\([a-z0-9]+\)\s*)*)", re.I)


def checked_rules(text, pat, before=None):
    """네모 칸이 표시된 규칙들. Form 25 는 칸이 늘 규칙 앞에 온다(before=True — 짐작하면 빈 칸이 밑줄인 서식에서 까닭이 한 칸씩 밀린다).
    Form 15 는 앞에 오는 것과 뒤에 오는 것이 섞여 있어 첫 규칙 바로 앞에 칸이 있는지로 가른다."""
    text = re.sub(r"\b(?:an?|the)\s+[\"'(]*X\b(?=[\"')]*\s+in\b)", "a mark", text, flags=re.I)      # 안내문 'place an X in the box' 의 X 는 표시가 아니다
    hits = list(pat.finditer(text))
    if not hits:
        return []
    lead = text[max(0, hits[0].start() - 30):hits[0].start()]
    before, out = bool(BOX.search(lead)) if before is None else before, []
    for i, m in enumerate(hits):
        a, b = (hits[i - 1].end() if i else max(0, m.start() - 30), m.start()) if before else (m.end(), hits[i + 1].start() if i + 1 < len(hits) else m.end() + 30)
        seg = text[a:b][-60:] if before else text[a:b][:60]
        name = re.sub(r"\s+", "", m[1])
        if CHECKED.search(seg) and name not in out:
            out.append(name)
    return out


CLASS = re.compile(r"principal\s+executive\s+offices?\s*\)?(.*?)\(?\s*(?:Titles?|Description)\s+of\s+(?:each\s+|the\s+)?class", re.I)
SUB = re.compile(r"\b(?:each|consisting|comprised|to purchase|to acquire|exercisable|representing|entitling|convertible into)\b[^;]*", re.I)
KINDS = (("warrant", r"\bwarrants?\b"), ("right", r"\brights?\b"), ("debt", r"\b(?:notes?|bonds?|debentures?|ETNs?|debt securities|certificates?)\b|\bdue (?:\w+ )?(?:\d{1,2}, )?20\d\d"),
         ("preferred", r"\bpreferred\b|\bpreference\b|(?<!american )\bdepositary (?:shares?|receipts?)\b"),
         ("common", r"\bcommon (?:stock|shares?|units?)\b|\bordinary shares?\b|\bamerican depositary\b|\bADSs?\b|\bADRs?\b|\bshares? of beneficial interest\b|\bvoting shares?\b|\bcapital stock\b|\bcommon\b"),
         ("unit", r"(?<!common )\bunits?\b"), ("fund", r"\bETFs?\b|\bfund\b|\bexchange[- ]traded\b"))


def kinds(title):
    """증권 이름 → {common, warrant, …}. '보통주를 살 수 있는 워런트'의 보통주는 세지 않는다."""
    t = re.sub(r"(?:preferred|common) (?:stock|share) purchase rights?", "rights", title or "", flags=re.I)
    t = SUB.sub(" ", t)
    return {k for k, p in KINDS if re.search(p, t, re.I)}


def parse(text):
    """제출 원문(.txt) → dict. 못 읽은 칸은 None — 지어내지 않는다."""
    form = field(text, "CONFORMED SUBMISSION TYPE")
    if form not in FORM25 + FORM15:
        raise ValueError(f"Form 25 · 15 가 아님: {form}")
    d = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:8]}" if s and re.fullmatch(r"\d{8}", s) else None
    out = dict(form=form, accn=field(text, "ACCESSION NUMBER"), filed=d(field(text, "FILED AS OF DATE")), cik=None, company=None, exchange=None, title=None, rules=[], reason=None, holders=None, merger=None)
    head = text.split("</SEC-HEADER>")[0]
    subject = re.split(r"^FILED BY:", head, flags=re.M)[0]
    out["company"], cik = (m[1].strip() if (m := re.search(rf"{k}:\s*(.+)", subject)) else None for k in ("COMPANY CONFORMED NAME", "CENTRAL INDEX KEY"))
    out["cik"] = int(cik) if cik and cik.isdigit() else None
    m = re.search(r"<DOCUMENT>\s*<TYPE>[^\n]*\n.*?<TEXT>(.*?)</TEXT>", text, re.S)
    body = m[1] if m else ""
    if "<notificationOfRemoval" in body:
        out.update(exchange=tag(tag_block(body, "exchange"), "entityName"), title=tag(body, "descriptionClassSecurity"), rules=[re.sub(r"\s+", "", x[1]) for x in RULE25.finditer(tag(body, "ruleProvision") or "")])
        out["cik"] = int(tag(tag_block(body, "issuer"), "cik") or 0) or out["cik"]
    else:
        t = flat(body)
        m = CLASS.search(t)
        out["title"] = (m[1].strip(" -|(*") or None) if m else None
        out["rules"] = checked_rules(t, RULE25, True) if form in FORM25 else checked_rules(t, RULE15)
        if form in FORM15:
            m = re.search(r"(?:holders?|shareholders?)\s+of\s+record[^:]{0,80}:\s*(?:approximately\s+)?([\d,]+|none|zero|one)\b", t, re.I)
            out["holders"] = None if not m else {"none": 0, "zero": 0, "one": 1}.get(m[1].lower(), None) if not m[1][0].isdigit() else int(m[1].replace(",", ""))
            out["merger"] = bool(re.search(r"\bmerge[dr]\b|\bmergers?\b|successor (?:by|to)|scheme of arrangement|\bacquired by\b", t, re.I))
    if form in FORM25:
        got = {REASON[r] for r in out["rules"] if r in REASON}
        out["reason"] = got.pop() if len(got) == 1 else None          # 둘 이상이면 사람이 본다
    out["kinds"] = sorted(kinds(out["title"]))
    return out


def tag_block(xml, name):
    m = re.search(rf"<{name}>.*?</{name}>", xml, re.S)
    return m[0] if m else ""


# ── 종목코드 ──────────────────────────────────────────────────────
JUNK = {"NONE", "NA", "N-A", "NULL", "TBD", "PRIVATE", "COMMON", "NOT", "OTC", "OTCQB", "OTCQX", "NYSE", "AMEX", "ARCA", "BATS", "CBOE", "NASD", "NASDAQ", "TSX", "TSXV"}


def clean_symbol(s):
    """신고서에 손으로 적힌 코드 → 야후 표기 | None. 'NYSE: ABC' · '"ABC"' · 'BRK.B' · 'ABC, ABCW'(첫째만)."""
    s = re.sub(r"^.*:", "", (s or "").upper())                               # 'TSX: ABC' · 'NASDAQ GS: ABC'
    s = re.sub(r"^\W*(?:NYSE(?: AMERICAN| ARCA)?|NASDAQ|OTC\w*|AMEX)\s*[\-)]\s*", "", s).strip(" \"'$()[]")
    s = re.split(r"[,;\s]+|/(?=[A-Z]{2,})", s)[0].strip("\"'$()[]:").replace(".", "-").replace("/", "-")
    return s if re.fullmatch(r"[A-Z]{1,5}(?:-[A-Z]{1,2})?", s) and s not in JUNK else None


def link(hist, filed):
    """hist = [(코드, 본 날 'YYYY-MM-DD')] — 본 날을 모두 넘긴다(마지막 날만 남기면 접수 뒤에도 신고가 있던 회사의 코드가 통째로 버려진다).
    접수일까지 본 것 가운데 가장 늦은 코드 | None. 뒤에 나온 것은 같은 회사가 코드를 바꾼 것일 수 있어 쓰지 않는다."""
    ok = [(d, s) for s, d in hist if s and d and d <= filed]
    return max(ok)[1] if ok else None
