"""Form 4 / 5 원문(XML) 해석 규칙 초안 — 운영 코드가 아니다. 칸 이름은 SEC 'EDGAR Ownership XML Technical Specification' v5.6 의 스키마 기준.
사용: python -I draft_form4_parser.py            지어낸 예시로 시험(네트워크 0)
      python -I draft_form4_parser.py <doc4.xml> SEC 명세에 든 공식 예시로 시험(예시의 닫는 태그 오타 1곳은 고쳐 읽는다)"""
import collections, sys, xml.etree.ElementTree as ET
sys.stdout.reconfigure(encoding="utf-8")
PARSER_VER = "1"
KEEP = {"P", "S"}                      # insider_tx 와 같은 범위

def txt(node, path):
    """<칸><value>…</value></칸> 과 <칸>…</칸> 을 모두 읽는다. 비었거나 없으면 None."""
    x = node.find(path) if node is not None else None
    if x is None: return None
    v = x.find("value")
    s = ((v if v is not None else x).text or "").strip()
    return s or None
def num(s):
    try: return float(s.replace(",", "")) if s else None
    except ValueError: return None
def flag(s):
    """명세: 참은 '1' 또는 'true'. 칸이 없으면 None — '아니오'와 '표시 없음'을 가른다."""
    return None if s is None else int(s.lower() in ("1", "true"))
def raw_path(primary_doc):
    """제출 이력의 primaryDocument 는 화면용('xslF345X06/form4.xml') — 원문 XML 은 앞 폴더를 뗀 이름이다(러너에서 확인할 것)."""
    head, _, tail = primary_doc.partition("/")
    return tail if tail and head.lower().startswith("xsl") else primary_doc

def parse(xml_bytes):
    """→ (공시 칸, [신고인], [P·S 거래]). 필수 칸이 없으면 ValueError — 추측하지 않는다."""
    root = ET.fromstring(xml_bytes)
    if root.tag != "ownershipDocument": raise ValueError(f"뿌리 태그가 다름: {root.tag}")
    issuer = txt(root, "issuer/issuerCik")
    if not issuer: raise ValueError("발행사 CIK 없음")
    owners, seen = [], set()
    for o in root.findall("reportingOwner"):
        k = txt(o, "reportingOwnerId/rptOwnerCik")
        if not k or int(k) in seen: continue
        seen.add(int(k)); r = o.find("reportingOwnerRelationship")
        owners.append((int(k), *(flag(txt(r, t)) or 0 for t in ("isDirector", "isOfficer", "isTenPercentOwner", "isOther")), txt(r, "officerTitle")))
    if not owners: raise ValueError("신고인 없음")
    codes, tx = collections.Counter(), []
    for seq, t in enumerate(root.findall("nonDerivativeTable/nonDerivativeTransaction"), 1):
        code = (txt(t, "transactionCoding/transactionCode") or "?").upper(); codes[code] += 1
        if code in KEEP:
            a = "transactionAmounts/"
            tx.append((seq, txt(t, "transactionDate"), code, txt(t, a + "transactionAcquiredDisposedCode"), num(txt(t, a + "transactionShares")), num(txt(t, a + "transactionPricePerShare")),
                       num(txt(t, "postTransactionAmounts/sharesOwnedFollowingTransaction")), txt(t, "ownershipNature/directOrIndirectOwnership"), txt(t, "securityTitle")))
    f = dict(issuer_cik=int(issuer), issuer_symbol=(txt(root, "issuer/issuerTradingSymbol") or "").upper() or None, doc_type=txt(root, "documentType"), period_of_report=txt(root, "periodOfReport"),
             orig_filed=txt(root, "dateOfOriginalSubmission"), not_sec16=flag(txt(root, "notSubjectToSection16")), aff10b5one=flag(txt(root, "aff10b5One")), n_owners=len(owners),
             codes=",".join(f"{k}{n}" for k, n in sorted(codes.items())))
    return f, owners, tx

def tr(code, ad, sh, px, title="Common Stock"):
    return f"""<nonDerivativeTransaction><securityTitle><value>{title}</value></securityTitle><transactionDate><value>2026-12-22</value></transactionDate>
<transactionCoding><transactionFormType>4</transactionFormType><transactionCode>{code}</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>{sh}</value></transactionShares>
<transactionPricePerShare>{px}</transactionPricePerShare><transactionAcquiredDisposedCode><value>{ad}</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts><ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction>"""
def sample(plan="<aff10b5One>0</aff10b5One>", owners=2, issuer="<issuerCik>0000001111</issuerCik>"):
    note = '<footnoteId id="F1"/>'          # 단가가 각주로만 적힌 매도
    own = "".join(f"<reportingOwner><reportingOwnerId><rptOwnerCik>000000{i}222</rptOwnerCik></reportingOwnerId><reportingOwnerRelationship><isDirector>{'true' if i else '1'}</isDirector><isOfficer>0</isOfficer></reportingOwnerRelationship></reportingOwner>" for i in range(owners))
    return (f"<?xml version='1.0'?><ownershipDocument><documentType>4/A</documentType><periodOfReport>2026-12-22</periodOfReport><dateOfOriginalSubmission>2026-12-18</dateOfOriginalSubmission><issuer>{issuer}<issuerTradingSymbol>abc</issuerTradingSymbol></issuer>{own}{plan}"
            f"<nonDerivativeTable>{tr('P','A',100,'<value>10.5</value>')}{tr('M','A',50,'<value>0</value>')}{tr('S','D',30,note)}</nonDerivativeTable></ownershipDocument>").encode()
def self_test():
    ok = []
    def check(label, cond): ok.append(bool(cond)); print("  OK " if cond else "  FAIL", label)
    f, o, t = parse(sample())
    check("P · S 만 2행, 순서 번호는 XML 자리(1 · 3)", [(x[0], x[2]) for x in t] == [(1, "P"), (3, "S")])
    check("거래 코드 요약에는 M 도 남는다", f["codes"] == "M1,P1,S1")
    check("공동 신고인 둘 다(기존 insider_tx 는 첫 사람만)", [x[0] for x in o] == [222, 1222] and all(x[1] == 1 for x in o))
    check("단가가 각주뿐이면 0 이 아니라 None", t[1][5] is None and t[0][5] == 10.5)
    check("정정 신고의 원 제출일 · 양식", (f["doc_type"], f["orig_filed"]) == ("4/A", "2026-12-18"))
    check("10b5-1 표시: 0 은 0, 칸이 없으면 None", f["aff10b5one"] == 0 and parse(sample(plan=""))[0]["aff10b5one"] is None)
    for label, bad in (("발행사 CIK 없음", sample(issuer="")), ("신고인 없음", sample(owners=0)), ("HTML 안내 페이지", b"<html><body>Undeclared Automated Tool</body></html>")):
        try: parse(bad); check(label + " → 거부", False)
        except (ValueError, ET.ParseError): check(label + " → 거부", True)
    check("원문 경로", raw_path("xslF345X06/form4.xml") == "form4.xml" and raw_path("form4.xml") == "form4.xml")
    return all(ok)
if __name__ == "__main__":
    good = self_test()
    if len(sys.argv) > 1:
        raw = open(sys.argv[1], "rb").read().replace(b"<rptOwnerCounrty>I7</rptOwnerState>", b"")
        f, o, t = parse(raw); print("SEC 공식 예시:", f, "\n 신고인", o, "\n 거래", t)
    print("통과" if good else "실패"); sys.exit(0 if good else 1)
