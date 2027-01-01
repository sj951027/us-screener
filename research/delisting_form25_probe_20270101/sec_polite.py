# -*- coding: utf-8 -*-
"""sec_polite.py — 이 시제품 전용 SEC 요청 한 줄. 초당 2회 이하 · 전체 상한 · 받은 것은 다시 묻지 않음 · 403/429 면 그 자리에서 멈춤.

이름표(User-Agent)는 환경변수 SEC_USER_AGENT 에서만 오고 어디에도 적지 않는다(SEC 는 연락처 없는 요청을 403 으로 거절한다 — 2027-01-02 실측).
요청 장부(work/requests.csv)는 실행을 나눠도 이어진다 → 상한은 '이번 실행'이 아니라 '이 폴더에서 지금까지'에 걸린다."""
import csv
import os
import time
from pathlib import Path

import requests

HOSTS = {"www": "https://www.sec.gov", "efts": "https://efts.sec.gov", "data": "https://data.sec.gov"}
GAP_S = 0.6                     # 요청 시작 간격 = 초당 1.7회(요청받은 한도 2회)
CAP = 60                        # 이 작업 전체의 요청 상한(사용자에게 알린 값)


class Stop(Exception):
    """더 묻지 않는다: 상한 · 차단 · 이름표 없음."""


class Polite:
    def __init__(self, work, cap=CAP, session=None, sleep=time.sleep, mono=time.monotonic, agent=None):
        self.work, self.cap, self.sleep, self.mono = Path(work), cap, sleep, mono
        self.agent = (os.environ.get("SEC_USER_AGENT", "") if agent is None else agent).strip()
        self.session, self.last, self.log = session or requests.Session(), None, self.work / "requests.csv"
        self.work.mkdir(parents=True, exist_ok=True)

    def used(self):
        if not self.log.is_file():
            return 0
        with open(self.log, encoding="utf-8", newline="") as fh:
            return sum(1 for _ in csv.reader(fh))

    def get(self, path, name, host="www", head=None):
        """path 를 받아 work/name 에 두고 그 경로를 준다. 이미 있으면 묻지 않는다. head = 이 바이트까지만 받고 연결을 닫는다. 200 이 아니면 None."""
        dest = self.work / name
        if dest.is_file():
            return dest
        if not self.agent or not self.agent.isascii():
            raise Stop("SEC_USER_AGENT 가 없음 — 요청하지 않음")
        n = self.used()
        if n >= self.cap:
            raise Stop(f"요청 상한 {self.cap}회에 닿음")
        wait = GAP_S if self.last is None and n else 0 if self.last is None else GAP_S - (self.mono() - self.last)      # 앞 실행 바로 뒤에 이어 돌려도 간격을 지킨다
        if wait > 0:
            self.sleep(wait)
        self.last, body = self.mono(), bytearray()
        status = "error"
        try:
            with self.session.get(HOSTS[host] + path, headers={"User-Agent": self.agent, "Accept-Encoding": "gzip, deflate"}, timeout=60, stream=True) as r:
                status = r.status_code
                for chunk in r.iter_content(1 << 16):
                    body += chunk
                    if head and len(body) >= head:
                        break
        finally:
            with open(self.log, "a", encoding="utf-8", newline="") as fh:
                csv.writer(fh, lineterminator="\n").writerow([time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), host + path, status, len(body)])
        if status in (403, 429) or b"undeclared automated tool" in bytes(body[:20000]).lower():
            raise Stop(f"SEC 가 막음(HTTP {status}) — 다시 두드리지 않음")
        if status != 200:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(bytes(body[:head] if head else body))
        return dest
