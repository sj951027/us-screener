# -*- coding: utf-8 -*-
"""M4 실측 공용 함수 — SEC 내려받기(캐시·속도 제한) · HTML→텍스트 · 시각 환산 · DB 읽기 전용.

SEC 연락처는 환경변수 SEC_USER_AGENT 에서만 온다(코드·산출물·로그에 값을 적지 않는다). 없으면 멈추고 안내만 한다.
"""
import datetime as dt
import html
import os
import re
import sqlite3
import sys
import threading
import time
import unicodedata
import warnings

warnings.filterwarnings("ignore", message=".*XML document.*")

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
WORK = os.path.join(HERE, "work")
LABELS = os.path.join(HERE, "labels")     # 판독 원본(커밋 대상)
ARCH = "https://www.sec.gov/Archives/edgar/"
MIN_GAP = 0.17          # 요청 시작 간격(초) — 초당 6회 이하(SEC 안내 상한 10회)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def user_agent():
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua or "\n" in ua or not ua.isascii():
        sys.exit("SEC_USER_AGENT 가 없습니다. SEC 는 연락처가 든 이름표를 요구합니다. 본인 것으로 이 창에만 설정하세요:\n"
                 "  $env:SEC_USER_AGENT = '<프로젝트 이름> <본인 이메일>'\n"
                 "브라우저 이름을 흉내 내거나 남의·가짜 연락처를 넣지 마세요.")
    return ua


_lock, _next = threading.Lock(), [0.0]


def _slot():
    with _lock:
        now = time.monotonic()
        t = max(now, _next[0])
        _next[0] = t + MIN_GAP
    if t > now:
        time.sleep(t - now)


def fetch(url, path, params=None, tries=3):
    """캐시에 있으면 그대로, 없으면 받아서 저장. 403/404 는 재시도하지 않는다. 바이트를 돌려준다."""
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return open(path, "rb").read()
    import requests
    hd = {"User-Agent": user_agent(), "Accept-Encoding": "gzip, deflate"}
    for k in range(tries):
        _slot()
        try:
            r = requests.get(url, params=params, headers=hd, timeout=60)
        except requests.RequestException as e:
            err = type(e).__name__
        else:
            if r.status_code == 200:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = "%s.%d.tmp" % (path, threading.get_ident())
                with open(tmp, "wb") as f:
                    f.write(r.content)
                os.replace(tmp, path)
                return r.content
            err = "HTTP %d" % r.status_code
            if r.status_code in (403, 404):
                break
        time.sleep(2 * (k + 1))
    raise RuntimeError("%s: %s" % (err, url))


def ro(p):
    return sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True)


def _first_sunday(y, m, day):
    d = dt.datetime(y, m, day)
    return d + dt.timedelta(days=(6 - d.weekday()) % 7)


def to_et(s):
    """'YYYY-MM-DDTHH:MM:SS(.000Z)' UTC → 동부 시각(서머타임 규칙 직접 계산)."""
    d = dt.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
    a = _first_sunday(d.year, 3, 8).replace(hour=7)
    b = _first_sunday(d.year, 11, 1).replace(hour=6)
    return d - dt.timedelta(hours=4 if a <= d < b else 5)


def bucket(t):
    m = t.hour * 60 + t.minute
    return ("1 장전(<09:30)" if m < 570 else "2 장중(09:30~16:00)" if m < 960
            else "3 장후(16:00~17:30)" if m <= 1050 else "4 저녁(>17:30)")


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


def split_tables(text):
    """(본문 줄, 표 줄) 로 가른다."""
    a, b = [], []
    for ln in text.split("\n"):
        (b if ln.startswith("\u00a6 ") else a).append(ln)
    return "\n".join(a), "\n".join(b)


def index_docs(idx_html):
    """접수물 '-index.htm' 에서 [(seq, type, 파일명, 크기, 설명)] — 문서 표만."""
    if isinstance(idx_html, bytes):
        idx_html = idx_html.decode("utf-8", "replace")
    out = []
    for tr in re.findall(r"<tr.*?</tr>", idx_html, flags=re.S | re.I):
        td = re.findall(r"<td.*?>(.*?)</td>", tr, flags=re.S | re.I)
        if len(td) < 5:
            continue
        clean = [html.unescape(re.sub(r"<[^>]+>", "", x)).replace("\xa0", " ").strip() for x in td]
        m = re.search(r'href="([^"]+)"', td[2])
        if not m or not clean[0].isdigit():
            continue
        out.append((int(clean[0]), clean[3], m.group(1).split("/")[-1], int(clean[4] or 0) if clean[4].isdigit() else 0, clean[1]))
    return out


def accepted_of(idx_html):
    """'-index.htm' 의 Accepted 칸(동부 시각 그대로)."""
    if isinstance(idx_html, bytes):
        idx_html = idx_html.decode("utf-8", "replace")
    m = re.search(r"Accepted</div>\s*<div class=\"info\">([\d\- :]+)<", idx_html)
    return dt.datetime.strptime(m.group(1).strip(), "%Y-%m-%d %H:%M:%S") if m else None


def folder(cik, accn):
    return ARCH + "data/%d/%s/" % (int(cik), accn.replace("-", ""))


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (max(0.0, c - h), min(1.0, c + h))
