# -*- coding: utf-8 -*-
"""SEC 가 424B5 문서의 부분 요청(Range)을 받아 주는가, 아니면 받다가 끊어야 하는가 — 소량 실측(요청 24회, 초당 5회 이하).
사용: python p01_range_probe.py     환경변수 SEC_USER_AGENT 필수(값은 출력하지 않는다) → out_range.txt
M4 가 받아 둔 원문(전문)이 정답이다. 크기 순으로 고르게 뽑은 8건을 세 방식으로 받아 앞 128KB 가 정답과 같은지, 실제로 오간 바이트와 시간을 본다.
  cut       압축 전송으로 요청하고, 푼 글자가 128KB 가 되면 연결을 닫는다
  range_id  Range: bytes=0-131071 · 압축 없음
  range_gz  Range: bytes=0-131071 · 압축 허용(부분이 '압축된 것의 앞'인지 '원문의 앞'인지 본다)"""
import csv
import os
import re
import statistics as st
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE.parents[1])]
import us_event_ledger_collector as L          # noqa: E402

M4, HEAD, N = HERE.parent / "m4_8k_sensor_20261227", 128 * 1024, 8
ZSTREAM = {"cut": {}, "range_id": {"Range": f"bytes=0-{HEAD - 1}", "Accept-Encoding": "identity"}, "range_gz": {"Range": f"bytes=0-{HEAD - 1}"}}


def cached():
    """[(크기, 주소, 파일)] — 크기 순."""
    out = []
    for r in csv.DictReader(open(M4 / "sample_424b5.csv", encoding="utf-8")):
        for p in (M4 / "raw" / "424b5" / r["accn"]).glob("*"):
            if p.name != "index.htm" and re.search(r"\.(htm|html|txt)$", p.name, re.I):
                out.append((p.stat().st_size, L.xml_url_path(int(r["cik"]), r["accn"], p.name), p))
    return sorted(out)


def one(sec, path, extra):
    """한 번 받는다 → dict(상태 · 머리말 · 받은 바이트 · 시간). 본문은 128KB 까지만 읽는다."""
    base = dict(sec.headers)
    sec.headers = {**base, **extra}
    t0 = time.monotonic()
    try:
        with sec.get(path, timeout=30, stream=True) as r:
            first, body = time.monotonic() - t0, bytearray()
            for b in L.pieces(r, 1 << 14):
                body += b
                if len(body) >= HEAD:
                    break
            wire = r.raw.tell()
            h = {k: r.headers.get(k) for k in ("Accept-Ranges", "Content-Range", "Content-Encoding", "Content-Length")}
            return dict(status=r.status_code, body=bytes(body[:HEAD]), wire=wire, first=first, total=time.monotonic() - t0, h=h)
    finally:
        sec.headers = base


def main():
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not L.usable_agent(ua):
        sys.exit("SEC_USER_AGENT 가 없음 — 요청하지 않음")
    docs = cached()
    pick = [docs[round(i * (len(docs) - 1) / (N - 1))] for i in range(N)]
    sec, res = L.Sec(ua), {m: [] for m in ZSTREAM}
    with open(HERE / "out_range.txt", "w", encoding="utf-8", newline="\n") as fh:
        def say(*a):
            print(*a)
            print(*a, file=fh)
        say(f"문서 {N}건(전문 {pick[0][0]:,} ~ {pick[-1][0]:,}바이트) × 방식 3 · 같은 연결 재사용 · 요청 시작 간격 {L.REQ_GAP_S}초")
        for i, (size, path, p) in enumerate(pick):
            want = p.read_bytes()[:HEAD]
            order = list(ZSTREAM)[i % 3:] + list(ZSTREAM)[:i % 3]          # 먼저 받은 방식이 뒤 방식의 캐시를 덥히는 효과를 고르게
            for m in order:
                x = one(sec, path, ZSTREAM[m])
                if x["status"] in (403, 429) or L.is_block_page(x["body"]):
                    say(f"SEC 가 막음(HTTP {x['status']}) — 멈춤")
                    return 1
                same = x["body"] == want
                res[m].append((x, same, size))
                say(f"  {size:>9,}B {m:8s} HTTP {x['status']} · 앞 128KB 가 전문과 {'같음' if same else '다름(%d바이트 받음)' % len(x['body'])} · 오간 {x['wire']:>7,}B · 첫 응답 {x['first']:.2f}초 · 끝 {x['total']:.2f}초 · {x['h']}")
        say("")
        for m, v in res.items():
            say(f"{m:8s} 상태 {sorted({x['status'] for x, _, _ in v})} · 같음 {sum(s for _, s, _ in v)}/{len(v)} · 오간 바이트 중앙 {st.median(x['wire'] for x, _, _ in v):,.0f} · 최대 {max(x['wire'] for x, _, _ in v):,} · 한 건 중앙 {st.median(x['total'] for x, _, _ in v):.2f}초 · 최대 {max(x['total'] for x, _, _ in v):.2f}초")
        say(f"요청 {sec.n}회")
    return 0


if __name__ == "__main__":
    sys.exit(main())
