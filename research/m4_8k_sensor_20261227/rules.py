# -*- coding: utf-8 -*-
"""규칙 기반 베이스라인(LLM 없음): 실적 보도자료에서 가이던스 방향 · 자사주 승인을 뽑는다.

extract(text, filed) → {"guidance": …, "guidance_sure": bool, "guidance_ev": [...], "buyback": …, "buyback_sure": bool, "amount_musd": …, "total_musd": …, "shares_m": …, "buyback_ev": [...]}
라벨 뜻은 LABEL_GUIDE.md. sure=False 는 '규칙이 스스로 자신 없다고 표시한 건' = LLM 으로 넘길 후보다.
규칙은 개발용(D…) 문서만 보고 썼다.
"""
import datetime as dt
import re

I = re.I
MON = "january|february|march|april|may|june|july|august|september|october|november|december"
BUL = "\u2022\u00b7\u25aa\u25a0\u25cf\u25e6\u2023*~-\u2013"

# ── 문장 나누기 ──────────────────────────────────────────────


def sentences(text):
    """(문장, 표 행인가) 목록. PDF 식으로 중간에 끊긴 줄은 이어 붙인다."""
    lines, buf = [], ""
    for ln in text.split("\n"):
        ln = ln.strip()
        if ln.startswith("\u00a6 "):
            if buf:
                lines.append((buf, False))
                buf = ""
            lines.append((ln[2:], True))
            continue
        if not ln:
            continue
        if buf and (re.match(r"[a-z(,;%]", ln) or re.search(r"(,|\b(the|of|to|a|an|and|or|in|for|by|its|our|from|with|between|approximately|\$))$", buf, I)
                    or re.search(r"\$\s?[\d.,]+$", buf)):
            buf += " " + ln
        else:
            if buf:
                lines.append((buf, False))
            buf = ln
    if buf:
        lines.append((buf, False))
    out = []
    for s, tab in lines:
        if tab:
            out.append((s, True))
        else:
            for x in re.split(r"(?<=[.;!?])[\"')\d]{0,3}\s+(?=[A-Z\"(" + re.escape(BUL) + r"])", s):
                x = x.strip(BUL + " ")
                if x:
                    out.append((x, False))
    return out


# ── 숫자 ────────────────────────────────────────────────
NUM = r"\(?-?\$?\s?\(?\d[\d,]*(?:\.\d+)?\)?\s?%?"
UNIT = r"(?:\s?(?:billion|million|thousand|bn|mm|m|b|bps|basis points|cents|per (?:diluted )?share))?"
RANGE = re.compile(r"(%s)%s\s*(?:to|-|and|through)\s*(%s)%s" % (NUM, UNIT, NUM, UNIT), I)


def val(s):
    neg = "(" in s and ")" in s or re.search(r"^\s*-\s*\$?\s*\d", s)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", s)
    v = float(m.group().replace(",", ""))
    return -v if neg else v


def spans(s):
    """문장에서 [(가운데 값, 시작, 끝)] — 범위 우선, 남은 홑숫자도."""
    out, used = [], []
    for m in RANGE.finditer(s):
        a, b = val(m.group(1)), val(m.group(2))
        if 1990 <= abs(a) <= 2040 and "$" not in m.group(1) and "," not in m.group(1):
            continue
        out.append(((a + b) / 2, m.start(), m.end()))
        used.append((m.start(), m.end()))
    return out


def singles(s):
    out = []
    for m in re.finditer(r"\(?\$\s?\d[\d,]*(?:\.\d+)?\)?|\b\d[\d,]*(?:\.\d+)?\s?%", s):
        out.append((val(m.group()), m.start(), m.end()))
    return out


# ── 가이던스 ─────────────────────────────────────────────
G = r"(?:guidance|outlook|forecast|financial targets|financial expectations|full[- ]year (?:expectations?|estimates?|targets?)|(?:earnings|revenue|sales|profit|production) (?:expectations|forecast)|guided range)"
BOILER = re.compile(r"forward[- ]looking|undertake|no obligation|safe harbor|assumes no|does not (?:intend|provide)|risks and uncertaint|reconcil|cautionary|could (?:cause|lead)|non-gaap (?:financial )?measures? (?:is|are|should)|"
                    r"accounting guidance|accounting standards|fasb|asu \d|regulatory guidance|sec guidance|interpretive guidance|conference call|webcast|under the guidance of|commission's guidance", I)
RATING = re.compile(r"moody|s&p global|standard & poor|fitch|\bratings?\b|credit outlook|outlook (?:to|from|at|is|as|of|remains) (?:stable|positive|negative)|outlook (?:stable|positive|negative)|a\.m\. best|dbrs|kbra", I)
PASTCMP = re.compile(r"(?:versus|vs\.?|above|below|exceed\w*|within|beat|better than|ahead of|compared (?:to|with)|in line with|consistent with|high end of|low end of|relative to)\s+(?:\w+\s+){0,5}" + G, I)

UP = r"(?:rais(?:es|ed|ing|e)|boost(?:s|ed|ing)?|lift(?:s|ed|ing)?|upgrad(?:es|ed|ing)|hik(?:es|ed|ing)|increas(?:es|ed|ing|e))"
DN = r"(?:lower(?:s|ed|ing)?|reduc(?:es|ed|ing|e)|cut(?:s|ting)?|decreas(?:es|ed|ing|e)|trim(?:s|med|ming)?|downgrad(?:es|ed|ing))"
KEEP = r"(?:reaffirm\w*|re-affirm\w*|reiterat\w*|re-iterat\w*|maintain\w*|affirm(?:s|ed|ing)?|confirm(?:s|ed|ing)?|narrow(?:s|ed|ing)?|tighten(?:s|ed|ing)?|unchanged|keeps?|keeping|on track (?:to|with|for)|continues? to expect)"
WD = r"(?:withdraw(?:s|n|ing|al)?|withdrew|suspend(?:s|ed|ing)?|rescind\w*|discontinu\w*|retract\w*)"
REV = r"(?:updat(?:es|ed|ing|e)|revis(?:es|ed|ing|e)|adjust(?:s|ed|ing) (?:its|our|the))"
GAP = r"(?:[^.;]{0,%d}?)"


def _pat(v, a=70, b=45):
    return re.compile(r"\b%s\b%s\b%s\b|\b%s\b%s\b(?:is|was|has been|have been|been|are|were|being)?\s*%s\b" % (v, GAP % a, G, G, GAP % b, v), I)


P = {"up": _pat(UP), "down": _pat(DN), "same": _pat(KEEP), "wd": _pat(WD, 40, 30), "rev": _pat(REV)}
HEAD = {"up": re.compile(r"^(?:further |again )?(?:rais(?:es|ed|ing)|increas(?:es|ed|ing)|boosts|lifts)\b.{0,60}\b(?:20\d\d|full[- ]year|fy\s?\d\d|fiscal)\b", I),
        "same": re.compile(r"^(?:reaffirms?|reiterates?|maintains?|affirms?|confirms?|narrows?)\b.{0,60}\b(?:20\d\d|full[- ]year|fy\s?\d\d|fiscal)\b", I),
        "down": re.compile(r"^(?:lowers?|reduces?|cuts?)\b.{0,60}\b(?:20\d\d|full[- ]year|fy\s?\d\d|fiscal)\b", I)}
PREV = re.compile(r"\b(?:prior|previous(?:ly)?|from|versus|vs\.?|compared (?:to|with)|up from|down from|formerly|earlier|original(?:ly)?)\b", I)
FUT = re.compile(r"\b(?:expect(?:s|ed|ing|ations?)?|anticipat(?:es|ed|ing|e)|guidance|outlook|forecast(?:s|ed|ing)?|project(?:s|ed|ing)?|estimat(?:es|ed)|target(?:s|ing|ed)?|will be|to be (?:between|in the range|approximately))\b", I)
COST = re.compile(r"capex|capital (?:expenditure|spending|investment)|tax rate|interest expense|depreciation|cost|expense|share count|shares outstanding", I)
PROFIT = re.compile(r"revenue|sales|earnings|eps|ebitda|ffo|affo|net income|noi|margin|profit|cash flow|production|volume|net interest income|revpar|bookings|arr\b|billings|income", I)


ACT = re.compile(r"\b(?:(?:expects?|anticipates?|forecasts|estimates|plans? to (?:spend|invest)|believes?)|(?:we|company|management|corporation|partnership) (?:now |currently |also |still )?projects?|(?:is|are) (?:now |currently )?(?:projecting|forecasting|targeting|expecting|anticipating)|(?:is|are) (?:now |currently )?(?:expected|projected|anticipated|forecast(?:ed)?|estimated) to)\b", I)
PASTQ = re.compile(r"for the (?:\w+ )?(?:quarter|year|months|period) ended|(?:was|were|had been|previously) (?:expected|projected|anticipated)|remaining performance obligation|amortiz", I)


def fut_period(s, filed):
    """이 문장이 아직 안 끝난 기간을 말하는가(접수일 기준)."""
    y = filed.year
    q = re.search(r"\b(first|second|third|fourth) quarter (?:of )?(20\d\d)\b", s, I)
    if q and not re.search(r"full[- ]year|fiscal", s, I):          # 이미 끝난 달력 분기의 잠정치
        n = "first second third fourth".split().index(q.group(1).lower()) + 1
        if dt.date(int(q.group(2)), n * 3, 28) < filed - dt.timedelta(days=5):
            return False
    q = re.search(r"\bat (%s) (\d{1,2}), (20\d\d)" % MON, s, I)
    if q and dt.date(int(q.group(3)), MON.split("|").index(q.group(1).lower()) + 1, min(28, int(q.group(2)))) < filed:
        return False
    if re.search(r"\b(?:full[- ]year|remainder of|rest of|next (?:quarter|year)|coming (?:quarter|year)|next (?:two|three|several|few|five|12|twelve) (?:years|months|quarters)|(?:fiscal |the )?q[1-4]|current (?:quarter|fiscal year|year)|this (?:quarter|year)|second half|year-end)\b", s, I):
        return True
    for m in re.finditer(r"\b(?:20(\d\d)|(?:fy|fiscal(?: year)?)\s?'?(\d\d))\b", s, I):
        if 2000 + int(m.group(1) or m.group(2)) >= y:
            return True
    return bool(re.search(r"\b(?:first|second|third|fourth) (?:fiscal )?quarter\b", s, I))


PRI = re.compile(r"\(?\s*(?:prior|previous(?:ly)?|formerly|vs\.? prior|from)\b[^\d$(]{0,45}(?=[$(]?\s?\d)|\bpreviously\b", I)
HILO = re.compile(r"\b(higher|above|increase|up|raise)\b[^.;]{0,40}\b(?:prior|previous)(?:ly)?\b[^.;]{0,30}\b(?:guidance|outlook|range|forecast|expectation)|"
                  r"\b(lower|below|decrease|down)\b[^.;]{0,40}\b(?:prior|previous)(?:ly)?\b[^.;]{0,30}\b(?:guidance|outlook|range|forecast|expectation)", I)


def cmp_pairs(s):
    """한 문장·한 행 안의 '새 범위 (previously 옛 범위)' 짝을 모두 견준다."""
    t = re.sub(r"\s*\|\s*", " ", s)
    t = re.sub(r"\$\s+", "$", t)
    out, sp, last = [], spans(t), 0
    for (a, _, ae), (b, bs, be) in zip(sp, sp[1:]):
        mid = t[ae:bs]
        if len(mid) < 75 and (re.search(r"\b(?:prior|previous(?:ly)?|formerly)\b|\bfrom\b[^.;]{0,20}$", mid, I) or
                              len(mid) < 14 and re.match(r"[^;,$]{0,12}\bpreviously\b", t[be:be + 24], I)):
            out.append(("same" if abs(a - b) < 1e-9 else "up" if a > b else "down", t[max(last, bs - 160):be]))
            last = be
    if not out and len(sp) == 1:                       # '$ 28,400 $ 28,700 Previously $28,300 to $28,700'
        b, bs, _ = sp[0]
        if re.search(r"\bpreviously\b[^\d]{0,12}$", t[:bs], I):
            v = [x for x, *_ in singles(t[:bs])] or []
            if len(v) == 2:
                a = sum(v) / 2
                out.append(("same" if abs(a - b) < 1e-9 else "up" if a > b else "down", t))
    return out


def cmp_sentence(s):
    """'새 범위 … (이전/from) 옛 범위' 를 견준다 → up/down/same/None."""
    sp = spans(s)
    if len(sp) < 2:
        sp = sp if len(sp) >= 2 else singles(s)
    if len(sp) != 2 or not PREV.search(s):
        return None
    (a, _, ae), (b, bs, be) = sp
    mid, after, before = s[ae:bs], s[be:be + 25], s[:sp[0][1]]
    if PREV.search(mid) or re.search(r"previously|prior", after, I):
        new, old = a, b
    elif re.search(r"\bfrom\b|\bprior\b|\bprevious", before[-60:], I) and re.search(r"\bto\b|\bnow\b", mid, I):
        new, old = b, a
    else:
        return None
    return "same" if abs(new - old) < 1e-9 else "up" if new > old else "down"


def table_compare(sents):
    """이전/새 가이던스 표: 머리행에 (prior|previous) 와 (updated|current|new|revised) 가 같이 있으면 행마다 두 범위를 견준다."""
    out, hdr = [], None
    for i, (s, tab) in enumerate(sents):
        if not tab:
            hdr = hdr if hdr and i - hdr[2] < 3 else None
            continue
        o = re.search(r"\b(?:prior|previous(?:ly)?|original|former)\b", s, I)
        n = re.search(r"\b(?:updated|current|new|revised)\b", s, I)
        if o and n:
            ctx = " ".join(x for x, _ in sents[max(0, i - 6):i + 1])
            hdr = (o.start() < n.start(), i, i) if re.search(G, ctx, I) and not re.search(r"prior year|previous year|prior[- ]period", s, I) else None
            continue
        if not hdr or i - hdr[1] > 40:
            continue
        hdr = (hdr[0], hdr[1], i)
        t = re.sub(r"\s*\|\s*", " ", s)
        t = re.sub(r"\$\s+", "$", t)
        t = re.sub(r"(\d)\s+%", r"\1%", t)
        v = spans(t)
        if len(v) != 2:
            v = [(val(x), 0, 0) for x in re.findall(r"\(?\$?\d[\d,]*(?:\.\d+)?\)?%?", re.sub(r"\b20\d\d\b", "", t))] if not v else []
        if len(v) == 4:                                # 낮은 값·높은 값 칸이 따로인 표
            v = [((v[0][0] + v[1][0]) / 2, 0, 0), ((v[2][0] + v[3][0]) / 2, 0, 0)]
        if len(v) != 2:
            continue
        old, new = (v[0][0], v[1][0]) if hdr[0] else (v[1][0], v[0][0])
        out.append(("same" if abs(new - old) < 1e-9 else "up" if new > old else "down", not PROFIT.search(t) or bool(re.search(r"cap rate|issuance", t, I)), s))
    return out


def guidance(text, filed):
    S = sentences(text)
    hit = {"up": [], "down": [], "same": [], "wd": [], "rev": []}
    num, weak = [], []
    for i, (s, tab) in enumerate(S):
        if tab and len(s) > 400:
            continue
        if BOILER.search(s) or RATING.search(s) or re.search(r"would have been", s, I):
            continue
        if len(s) < 1200 and re.search(r"prior|previous", s, I) and not re.search(r"prior[- ](?:year|period|quarter)|previous (?:year|quarter)", s, I):
            num += [(c, bool(COST.search(x)) and not PROFIT.search(x), s) for c, x in cmp_pairs(s)]
        g = re.search(r"\b" + G + r"\b", s, I)
        if not tab and len(s) < 900:
            if g:
                t = PASTCMP.sub(" ", s)
                got = False
                for k in ("wd", "up", "down", "same", "rev"):
                    m = P[k].search(t)
                    if not m:
                        continue
                    seg = m.group()
                    if k in ("up", "down") and (re.search(r"\b(?:reflect|includ|assum|driven by|due to|represent|impl|compared to 20\d\d|year[- ]over[- ]year|growth of)\w*", seg, I) or
                                                COST.search(seg) and not PROFIT.search(seg)):
                        continue
                    if k == "same" and re.search(r"maintain\w* (?:a |our |its )?(?:strong|disciplin|focus|balance|financial)", seg, I):
                        continue
                    if k == "wd" and re.search(r"(?:could|may|might|to) \w* ?" + WD, s, I):
                        continue
                    hit[k].append(s)
                    got = True
                pr = cmp_pairs(s)
                c = cmp_sentence(s) if got and not pr and not PASTCMP.search(s) else None
                h = HILO.search(s)
                if c:
                    num.append((c, bool(COST.search(s)) and not PROFIT.search(s), s))
                elif not pr and h and not re.search(r"quarter (?:was|were|totaled|came)|results? (?:was|were)", s, I) and fut_period(s, filed) and re.search(r"range|expect", s, I):
                    num.append(("up" if h.group(1) else "down", bool(COST.search(s)) and not PROFIT.search(s), s))
            else:
                for k, p in HEAD.items():
                    if p.search(s) and len(s) < 160 and re.search(r"earnings|eps|ebitda|ffo|sales|revenue|range|target", s, I) and not re.search(r"dividend|repurchase", s, I):
                        hit[k].append(s)
        if not tab and not g and re.search(r"\bcontinues? to (?:expect|anticipate)\b", s, I) and (spans(s) or singles(s) or s.endswith(":")) and fut_period(s, filed):
            hit["same"].append(s)
        if re.search(r"\d", s) and FUT.search(s) and fut_period(s, filed) and (spans(s) or singles(s)) and not re.search(r"dividend|expected to close|closing|repurchase", s, I):
            act = ACT.search(s) and not PASTQ.search(s) and not tab and (PROFIT.search(s) or COST.search(s) or re.search(r"\bspend|growth", s, I)) and not re.search(r"payment", s, I)
            weak.append((s, bool(g) or bool(act)))
    num += table_compare(S)
    core = [c for c, cost, _ in num if not cost]
    nu, nd, ns = core.count("up"), core.count("down"), core.count("same")
    up, dn, same = bool(hit["up"]) or nu > 0, bool(hit["down"]) or nd > 0, bool(hit["same"]) or ns > 0
    ev = [x for k in ("wd", "up", "down", "same", "rev") for x in hit[k][:2]] + [x for *_, x in num[:3]]
    if hit["wd"]:
        return "withdrawn", not (up or dn or same), ev
    if up and dn:
        return "mixed", False, ev
    if up:
        return "raised", bool(hit["up"]), ev
    if dn:
        return "lowered", bool(hit["down"]), ev
    if same:
        return "maintained", not hit["rev"], ev
    if hit["rev"]:
        return "new_only", False, ev
    strong = [s for s, g in weak if g]
    if strong:
        return "new_only", True, strong[:3]
    if weak:
        return "none", False, [s for s, _ in weak[:3]]
    # 'Outlook/Guidance' 제목 아래 표
    for i, (s, tab) in enumerate(S):
        if re.search(r"\b" + G + r"\b", s, I) and len(s) < 220 and not BOILER.search(s) and not RATING.search(s):
            nxt = [x for x, _ in S[i + 1:i + 9]]
            if sum(bool(spans(re.sub(r"\s*\|\s*", " ", x))) for x in nxt) >= 2:
                return "new_only", False, [s] + nxt[:2]
    return "none", True, []


# ── 자사주 ───────────────────────────────────────────────
RP = r"(?:(?:re-?purchase|buy-?back|buy back)\w*)"
STK = r"(?:shares?|stock|units?|common|equity|ads)"
OBJ = r"(?:(?:%s)[^.;]{0,40}%s|%s[^.;]{0,60}(?:%s))" % (STK, RP, RP, STK)
NOTSTK = re.compile(r"(?:senior|convertible|subordinated|secured) (?:unsecured )?notes?|debt repurchase|preferred stock repurchase|tax withholding|withh[eo]ld|forward-looking|repurchase agreements", I)
AUTH = re.compile(r"\b(?:authoriz(?:es|ed|ing)|authoris(?:es|ed|ing)|approv(?:es|ed|ing|al of)|adopt(?:s|ed)|announc(?:es|ed|ing)|establish(?:es|ed)|launch(?:es|ed)|initiat(?:es|ed)|new)\b", I)
INC = re.compile(r"\b(?:increas(?:e|es|ed|ing)|expan(?:d|ds|ded|ding|sion)|upsiz\w+|additional|add(?:s|ed|ing|ition)|replenish\w*|rais(?:e|es|ed|ing)|refresh\w*)\b", I)
OLD = re.compile(r"previously (?:announced|authorized|approved|disclosed)|remain(?:s|ed|ing)|existing (?:share|stock)|under (?:the|its|our|this) (?:\S+ ){0,6}(?:program|authorization|plan)|available (?:under|for)|since (?:the )?inception|pursuant to|as part of", I)
AMT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?(billion|million|bn|mm|m|b)?\b", I)
SHR = re.compile(r"\b(\d[\d,]*(?:\.\d+)?)\s?(million)?\s+(?:additional )?(?:common )?(?:shares|units)\b", I)


def money(m):
    v = float(m.group(1).replace(",", ""))
    u = (m.group(2) or "").lower()
    return v * 1000 if u in ("billion", "bn", "b") else v if u else v / 1e6


def event_age(s, filed):
    """문장 안에서 가장 늦은 과거 날짜의 나이(일). 날짜가 없으면 None."""
    best = None
    for m in re.finditer(r"\b(%s)\.?\s+(?:(\d{1,2}),?\s+)?(20\d\d)" % MON, s, I):
        d = dt.date(int(m.group(3)), MON.split("|").index(m.group(1).lower()) + 1, min(28, int(m.group(2) or 28)))
        a = (filed - d).days
        if a >= -31 and (best is None or a < best):
            best = a
    if best is None:
        m = re.search(r"\bin (?:fiscal |early |late |mid-)?(20\d\d)\b", s, I)
        if m and int(m.group(1)) < filed.year - (filed.month <= 3):
            best = 400
    return best


def buyback(text, filed):
    S = sentences(text)
    cand, mention = [], False
    for i, (s, tab) in enumerate(S):
        if not re.search(OBJ, s, I) or len(s) > 1200:
            continue
        if not NOTSTK.search(s):
            mention = True
        if tab or re.search(r"forward[- ]looking|tax withholding", s, I):
            continue
        a, n = AUTH.search(s), INC.search(s)
        has_auth_noun = re.search(r"authoriz|program|plan", s, I)
        if not (a or n) or not has_auth_noun:
            continue
        # 증액: 늘렸다는 말이 '승인/프로그램' 에 걸려야 한다
        inc = re.search(r"\b(?:increas(?:e|es|ed|ing)|expan(?:d|ds|ded|ding|sion)|upsiz\w+|replenish\w*|rais(?:e|es|ed|ing)|add(?:s|ed|ing))\b[^.;]{0,80}?(?:authoriz|program|plan)", s, I) \
            or re.search(r"(?:authoriz|program|plan)[^.;]{0,60}?\b(?:increas(?:e|es|ed|ing)|expan(?:d|ds|ded|sion)|upsized)\b[^.;]{0,20}(?:by|to|of)\b", s, I) \
            or re.search(r"(?:authoriz(?:ed|es|ing|ation of)|approv(?:ed|es|ing|al of))[^.;]{0,40}\badditional\b", s, I)
        if inc and re.search(r"dividend", inc.group(), I) and not re.search(RP, inc.group(), I):
            inc = None
        new = re.search(r"\b(?:authoriz(?:ed|es|ing)|approv(?:ed|es|ing|al of)|adopted|announc(?:ed|es|ing)|establish(?:ed|es)|launch(?:ed|es)|initiat(?:ed|es))\b[^.;]{0,110}?" + RP, s, I) \
            or re.search(r"\bnew\b[^.;]{0,50}?" + RP + r"[^.;]{0,30}(?:program|plan|authorization)", s, I) \
            or re.search(RP + r"[^.;]{0,40}(?:program|plan|authorization)[^.;]{0,30}\b(?:was|were|has been) (?:authorized|approved)", s, I)
        if not inc and not new:
            continue
        age = event_age(s, filed)
        old = bool(OLD.search(s))
        cand.append(dict(s=s, inc=bool(inc), new=bool(re.search(r"\bnew\b", s, I)), age=age, old=old))
    ok = [c for c in cand if (c["age"] is None or c["age"] <= 125) and not re.search(r"previously (?:announced|authorized|approved)", c["s"], I)]
    ok = [c for c in ok if c["age"] is not None or not c["old"] or c["new"] or c["inc"]]
    if not ok:
        sure = not cand
        return dict(buyback="none", buyback_sure=sure, buyback_mention=mention, amount_musd=None, total_musd=None, shares_m=None, buyback_ev=[c["s"] for c in cand[:2]])
    ok.sort(key=lambda c: (-(bool(AMT.search(c["s"]))), -c["inc"], -c["new"]))
    c = ok[0]
    s = c["s"]
    kind = "increase" if c["inc"] and not re.search(r"\bnew\b[^.;]{0,40}" + RP, s, I) else "new"
    amt = tot = shr = None
    ms = [(m, money(m)) for m in AMT.finditer(s) if not re.search(r"per share|dividend", s[m.end():m.end() + 22], I)]
    ms = [x for x in ms if x[1] >= 1]
    k = re.search(r"(?:authoriz|approv)\w*[^.;$]{0,60}\$", s, I)
    if k:
        ms = [x for x in ms if x[0].start() >= k.end() - 1] or ms
    k = re.search(r"authoriz|approv|increase|additional|new\b", s, I)
    if k and any(x[0].start() > k.start() for x in ms) and not re.search(r"\$[^.;]{0,25}(?:increase|additional)", s, I):
        ms = [x for x in ms if x[0].start() > k.start()]
    if ms:
        if kind == "increase":
            m = re.search(r"\bto\s+(?:a total of |up to |approximately )?\$\s?\d", s)
            by = [x for x in ms if not re.search(r"\b(?:to|total(?:ing)?|bringing[^$]*|of)\s*(?:a total of |up to |approximately )?$", s[max(0, x[0].start() - 25):x[0].start()], I)]
            if by:
                amt = by[0][1]
            elif not m:
                amt = ms[0][1]
            if m:
                tot = next((v for q, v in ms if q.start() >= m.start()), None)
        else:
            amt = ms[0][1]
    else:
        m = SHR.search(s)
        if m:
            shr = float(m.group(1).replace(",", "")) * (1 if m.group(2) else 1e-6)
    sure = len({x["inc"] for x in ok}) == 1 and (c["age"] is not None or c["new"] or c["inc"]) and not c["old"]
    return dict(buyback=kind, buyback_sure=bool(sure), buyback_mention=True, amount_musd=amt, total_musd=tot, shares_m=shr, buyback_ev=[x["s"] for x in ok[:2]])


def extract(text, filed):
    if isinstance(filed, str):
        filed = dt.date.fromisoformat(filed[:10])
    g, sure, ev = guidance(text, filed)
    r = dict(guidance=g, guidance_sure=bool(sure), guidance_ev=ev[:4])
    r.update(buyback(text, filed))
    return r
