# -*- coding: utf-8 -*-
"""vendor_polite.py — 이 폴더 전용 Sharadar 요청 한 줄. 전체 상한 · 요청 간격 · 받은 것은 다시 묻지 않음 · 401/403/429 면 그 자리에서 멈춤.

키는 환경변수 SHARADAR_API_KEY 에서만 오고 어디에도 적지 않는다: 요청 장부에는 경로와 키를 뺀 인자 이름만 남고,
오류 문구에는 주소를 넣지 않는다(주소에 키가 실릴 수 있다). 키는 헤더(x-api-key)로 먼저 보내고 401 이면 인자(api_key)로 한 번만 다시 보낸다.
일괄 파일은 302 로 다른 주소를 알려 준다 — 그 주소에는 키를 보내지 않으려고 넘겨짚기를 끄고 직접 따라간다.
요청 장부(work/requests.csv)는 실행을 나눠도 이어진다 → 상한은 '이 폴더에서 지금까지'에 걸린다. 받은 원자료는 work/ 에만 둔다(.gitignore)."""
import csv
import os
import time
from pathlib import Path

import requests

BASE = "https://api.sharadar.com/v1.0"
GAP_S = 1.0                     # 요청 시작 간격(업체 문서에 한도가 없어 넉넉히 잡은 값)
CAP = 10                        # 1단계 전체의 요청 상한 — 종목표 한 번이면 2회(302 + 파일)
KEY_ENV = "SHARADAR_API_KEY"
STOP_STATUS = (401, 403, 429)   # 키 거절 · 무료 범위 밖 · 속도 제한


class Stop(Exception):
    """더 묻지 않는다: 상한 · 차단 · 키 없음."""


class Polite:
    def __init__(self, work, cap=CAP, session=None, sleep=time.sleep, mono=time.monotonic, key=None):
        self.work, self.cap, self.sleep, self.mono = Path(work), cap, sleep, mono
        self._key = (os.environ.get(KEY_ENV, "") if key is None else key).strip()
        self.session, self.last, self.log = session or requests.Session(), None, self.work / "requests.csv"
        self.work.mkdir(parents=True, exist_ok=True)

    def __repr__(self):                                 # 객체를 찍어도 키가 나오지 않게
        return f"Polite(work={str(self.work)!r}, cap={self.cap}, key={'set' if self._key else 'missing'})"

    def used(self):
        if not self.log.is_file():
            return 0
        with open(self.log, encoding="utf-8", newline="") as fh:
            return sum(1 for _ in csv.reader(fh))

    def _one(self, url, what, params=None, headers=None):
        """요청 1회. (상태, 본문, Location) 을 준다. 장부에는 what(키 없는 표시)만 남긴다."""
        n = self.used()
        if n >= self.cap:
            raise Stop(f"요청 상한 {self.cap}회에 닿음")
        wait = GAP_S if self.last is None and n else 0 if self.last is None else GAP_S - (self.mono() - self.last)
        if wait > 0:
            self.sleep(wait)
        self.last, body, status, loc = self.mono(), b"", "error", None
        try:
            r = self.session.get(url, params=params, headers=headers, timeout=120, allow_redirects=False)
            status, body, loc = r.status_code, r.content, r.headers.get("Location")
        except requests.RequestException as e:          # 예외 문구에는 주소(= 키)가 들어갈 수 있어 종류만 남긴다
            raise Stop(f"요청 실패({type(e).__name__}) — {what}") from None
        finally:
            with open(self.log, "a", encoding="utf-8", newline="") as fh:
                csv.writer(fh, lineterminator="\n").writerow([time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), what, status, len(body)])
        return status, body, loc

    def get(self, path, name, params=None):
        """BASE + path 를 받아 work/name 에 두고 그 경로를 준다. 이미 있으면 묻지 않는다. 200 이 아니면 None."""
        dest = self.work / name
        if dest.is_file():
            return dest
        if not self._key or not self._key.isascii():
            raise Stop(f"{KEY_ENV} 가 없음 — 요청하지 않음")
        params = {k: v for k, v in (params or {}).items() if k.lower() not in ("api_key", "apikey")}
        what = path + "?" + "&".join(sorted(params))     # 인자 이름만(값 · 키 없음)
        status, body, loc = self._one(BASE + path, what, params, {"x-api-key": self._key})
        if status == 401:                               # 헤더 방식이 안 통하면 문서의 기본 방식으로 한 번만
            status, body, loc = self._one(BASE + path, what + " (인자로 재시도)", dict(params, api_key=self._key))
        if status in STOP_STATUS:
            raise Stop(f"Sharadar 가 막음(HTTP {status}) — 다시 두드리지 않음")
        if status in (301, 302, 303, 307, 308) and loc:  # 일괄 파일: 알려 준 주소로, 키 없이
            status, body, _ = self._one(loc, path + " → 파일 주소(키 없이)")
        if status != 200:
            return None
        dest.write_bytes(body)
        return dest
