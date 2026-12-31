# -*- coding: utf-8 -*-
"""424B5 표지 분류기(정규식만): 무엇을 파는 접수물인가. classify(text, n=5000) → (kind, sure, 근거 문구)
kind: atm / common / resale / convertible / preferred / debt / other  (뜻은 LABEL_GUIDE.md F절). 개발용(D…) 60건만 보고 썼다."""
import re

I = re.I
COMMON = r"(?:(?:class [a-z]|series [a-z]) )?(?:common (?:stock|shares?|units?)|ordinary shares?|subordinate voting shares?|american depositary shares?|adss?\b|shares of beneficial interest)"
PAT = [
    ("other", re.compile(r"(?:tangible equity|equity|corporate) units\b|subscription rights|rights offering|non-?transferable rights", I)),
    ("convertible", re.compile(r"(?<!not )\b(?:convertible|exchangeable)\b[^.;]{0,45}?\b(?:notes?|debentures?|bonds?|securities)\b", I)),
    ("debt", re.compile(r"(?:%|\brate|senior|subordinated|callable|medium[- ]term|barrier|buffer\w*|autocallable|market[- ]linked|mortgage|secured|zero coupon|principal amount of(?: our| its)?)[^.;]{0,70}?\b(?:notes?|debentures?|bonds?)\b"
                        r"|\bnotes? due\b|\bdebentures?\b|\bcapital securities\b", I)),
    ("preferred", re.compile(r"\bpreferred (?:stock|shares?|units?|securities)\b|(?<!american )\bdepositary shares\b", I)),
    ("common", re.compile(r"(?:\d[\d,]{3,}|\bup to[^.;]{0,60}?|\boffer and sell|\bour|\bshares of|\$\s?[\d,.]*\s*(?:million|billion)?(?: of)?)\s+(?:shares of )?(?:our |its |the company's )?" + COMMON
                          + r"|\b\d[\d,]{3,}\s+(?:shares|units|adss?)\b|^\s*(?:shares\s+)?" + COMMON + r"\s*$", I | re.M)),
]
ATM = re.compile(r"at[- ]the[- ]market|at market issuance|equity distribution agreement|controlled equity offering|open market sale agreement|atm equity offering", I)
ATM2 = re.compile(r"(?:sales|distribution) agreement[^.]{0,400}from time to time|from time to time[^.]{0,300}(?:sales agents?|sales agreement)", I)
OFFER = re.compile(r"(?:we are|(?:inc\.?|corp\w*|l\.?p\.?|llc|ltd\.?|plc|company|trust|issuer|\w+) is|this is an? (?:public )?offering (?:of|by)|we (?:may|will) offer(?: and sell)?|are) (?:hereby )?(?:offering|selling|issuing|[^.]{0,60}offering)?", I)
SELLER = re.compile(r"selling (?:stock|share|security|unit)\s?holders?", I)
NOPROC = re.compile(r"(?:will not|not) receive any (?:of the )?proceeds", I)
SKIP = re.compile(r"filed pursuant to.*|registration (?:statement )?(?:file )?no.*|table of contents|calculation of (?:registration|filing) fee.*|subject to completion.*|the information in this preliminary.*", I)


def classify(text, n=5000):
    t = re.sub(r"\n\u00a6 ", "\n", text[:n])
    t = re.sub(r"\s*\|\s*", " ", t)
    t = SKIP.sub(" ", t)
    # 동시 공모·기초 자산 설명은 이번에 파는 증권이 아니다
    t = re.sub(r"(?:concurrent(?:ly)?|separate(?:ly)?|by means of a separate)[^.]{0,500}\.", " ", t, flags=I)
    t = re.sub(r"(?:convertible|exercisable|exchangeable) (?:into|for)[^.;]{0,160}", " ", t, flags=I)
    hits = []
    for k, p in PAT:
        m = p.search(t)
        if m:
            hits.append((m.start(), k, m.group()[:90].replace("\n", " ")))
    hits.sort()
    if not hits:
        return "other", False, ""
    pos, kind, ev = hits[0]
    if kind == "debt" and re.search(r"(?<!not )(?<!non-)\b(?:convertible|exchangeable)\b", ev + t[pos:pos + 90], I):
        kind = "convertible"
    if kind == "common" and re.fullmatch(r"[\d,]+\s+(?:shares|units)", ev, I):      # '10,000,000 Shares' 만으로는 종류를 모른다 → 바로 뒤 제목
        nxt = [h for h in hits[1:] if h[1] in ("preferred", "other") and h[0] - pos < 400]
        cm = re.search(COMMON, t[pos:pos + 400], I)
        if nxt and not (cm and pos + cm.start() < nxt[0][0]):
            pos, kind, ev = nxt[0]
    atm = ATM.search(t) or ATM2.search(t)
    if kind == "common" or (kind == "preferred" and atm and any(k == "common" for _, k, _ in hits)):
        if atm:
            return "atm", bool(ATM.search(t)), atm.group()[:90].replace("\n", " ")
        if SELLER.search(t) and NOPROC.search(t) and not re.search(r"\bwe are (?:offering|selling)", t, I):
            return "resale", True, SELLER.search(t).group()
    if kind == "preferred" and re.search(r"convertible[^.;]{0,30}preferred|preferred[^.;]{0,60}convertible", t[max(0, pos - 60):pos + 120], I):
        return "preferred", True, ev
    others = {k for p, k, _ in hits if p < pos + 600 and k != kind}
    sure = not (others & {"common", "convertible", "preferred", "other"}) if kind == "debt" else not (others - {"common"}) if kind != "common" else not (others & {"debt", "convertible", "other"})
    return kind, sure, ev


def dilutive(kind):
    return kind in ("atm", "common")
