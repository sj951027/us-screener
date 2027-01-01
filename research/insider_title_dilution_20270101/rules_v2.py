# -*- coding: utf-8 -*-
"""rules_v2.py — 424B5 분류 개선안(초안, 운영 미연결). 운영의 얼린 규칙(us_rules_424b5)과 의심 장치(us_offer_docs.doubts)를 그대로 부른 뒤, 종류를 고치고 꼬리표를 붙인다.
문구는 개발용(D) 60건과 유니버스 밖(X) 30건만 보고 썼다. 다만 기존 규칙이 T · L · R 에서 틀린 9건의 종류(ATM 변경 서류 · 줄바꿈에 끊긴 매도 문구)는 앞 보고서로 이미 알고 있었다 → 그 9건에서의 개선은 검증이 아니다.
꼬리표: warrant(워런트 · 선납 워런트가 붙음) · warrant_ex(이미 나간 워런트의 행사분) · atm_cut(ATM 축소 · 중단) · resale(기존 주주만 팖) · eloc(형식은 기존 주주 매출이지만 회사가 지분 매입 약정으로 새로 파는 물량이 있음)"""
import re

import us_offer_docs as Q
import us_rules_424b5 as R

I = re.I
AGREE = r"(?:sales agreement|distribution agreement|at[- ]the[- ]market|at market issuance|atm (?:program|offering|agreement)|equity offering)"
ATM_DOC = re.compile(r"(?:entered into|pursuant to|under|terms of|amend\w*|supplement\w*)[^.]{0,120}\b" + AGREE, I)
SUPP = re.compile(r"(?:amends?|supplements?|amending|supplementing|to (?:increase|reduce|decrease|update|suspend|terminate))\b[^.]{0,220}(?:prospectus|" + AGREE + r")", I)
CUT = re.compile(r"(?:terminat\w+|suspend\w*|discontinu\w+|reduc\w+|decreas\w+|ceas\w+)[^.]{0,140}(?:" + AGREE + r"|prospectus supplement|offering|aggregate|amount|maximum)"
                 r"|(?:no longer|will not|not) (?:be )?(?:offer\w*|sell\w*|mak\w+)[^.]{0,80}(?:" + AGREE + r"|prospectus supplement)", I)
UP = re.compile(r"(?:increas\w+|additional|up to an aggregate)[^.]{0,140}(?:aggregate|amount|offering|\$|shares)", I)
RENEW = re.compile(r"\bprior\b|previous|earlier of|in accordance with its terms|\binstead\b|in order to create|upon the (?:sale|termination)|time of such", I)      # 새 서류로 갈아타거나 끝나는 조건을 적은 문장은 축소가 아니다
OTHER_DEAL = re.compile(r"(?:concurrent\w*|separate\w*)[^.]{0,300}\.", I)
WARR = re.compile(r"(?:pre-?funded|common|ordinary|series [a-z0-9-]+|accompanying|purchase)?\s?warrants?\b[^.]{0,60}\bto purchase\b|\band warrants\b|pre-?funded warrants", I)
WARR_EX = re.compile(r"relat\w+ to.{0,450}?issuable upon (?:the )?exercise of[^.]{0,80}warrants?|upon exercise of (?:outstanding|previously issued|existing)[^.]{0,40}warrants?", I)
OFFERING = re.compile(r"\bwe are (?:also )?offering\b|\bis offering\b", I)
ELOC = re.compile(r"(?:common stock |ordinary share |standby equity |equity |share |stock )(?:purchase|line|distribution line)[^.]{0,20}(?:agreement|facility)|equity line|eloc\b|committed equity", I)


def verdict(text):
    """→ us_offer_docs.verdict 와 같은 칸 + tags"""
    v = dict(Q.verdict(text))
    flat = " ".join(text.split())
    own, tags = OTHER_DEAL.sub(" ", flat), []
    resale = R.SELLER.search(flat) and R.NOPROC.search(flat) and not re.search(r"\bwe are (?:offering|selling)", flat, I)
    if resale and v["kind"] in ("common", "atm", "resale"):
        if ELOC.search(flat):
            tags.append("eloc")                                   # 회사가 새로 파는 물량이 섞여 있다 — 희석으로 남긴다
            v.update(kind="common", sure=True)
        else:
            tags.append("resale")
            v.update(kind="resale", sure=True)
    elif v["kind"] in ("common", "other") and ATM_DOC.search(own) and (SUPP.search(own) or re.search(r"from time to time", own[:2500], I)) and not OFFERING.search(own[:1500]):
        v.update(kind="atm", sure=True)                           # ATM 변경 서류: 앞부분에 'common stock' 이 먼저 나와 '보통주 증자'로 읽히던 것
    if v["kind"] == "atm" and not UP.search(own) and any(CUT.search(s) and not RENEW.search(s) for s in re.split(r"(?<=[a-z)\"])\. ", own)):
        tags.append("atm_cut")
    if v["kind"] in ("common", "other") and not tags:
        if WARR_EX.search(flat) and not OFFERING.search(flat):
            tags.append("warrant_ex")
            v.update(kind="common", sure=True)
        elif WARR.search(OTHER_DEAL.sub(" ", flat[:1500])):
            tags.append("warrant")
            v.update(kind="common")
    return {**v, "tags": tags, "tag": "·".join(tags)}


def has(v, tag):
    return any(t.startswith(tag) for t in v.get("tags", ()))
