# -*- coding: utf-8 -*-
"""lib_f4.py — Form 4 직함 분류 · 단독 매수 신호(SPEC §A). DB 는 mode=ro. 수익은 다루지 않는다.
단독 매수의 정의(30일 창 · 신고인별 순매수 · 정례 매수 제외 · 같은 거래 중복 묶기 · 90일 중복 제거)는 research/form4_cluster_buy_20261231/lib_ev.py 와 같고, 여기서는 매수자의 구분과 보유 대비 비중을 덧붙였다."""
import datetime as dt
import math
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

RE_D = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
CEO = re.compile(r"\bC\.?E\.?O\b|CHIEF EXEC|PRINCIPAL EXECUTIVE|\bFEO\b", re.I)
CFO = re.compile(r"\bC\.?F\.?O\b|CHIEF FIN|PRINCIPAL FINANCIAL", re.I)
COO = re.compile(r"\bC\.?O\.?O\b|CHIEF OPERATING|CHIEF OPER\b", re.I)
REMARK = re.compile(r"^\W*(see|refer)\b.*remark", re.I)


def ro(src, name):
    return sqlite3.connect(f"file:{(Path(src) / name).as_posix()}?mode=ro", uri=True)


def wilson(k, n, z=1.959964):
    if not n:
        return (float("nan"),) * 2
    p, d = k / n, 1 + z * z / n
    c, h = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - h) / d), min(1.0, (c + h) / d)


def pc(k, n):
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {100 * k / n:.1f}% [{100 * lo:.1f}, {100 * hi:.1f}]" if n else "0/0"


def role(is_off, is_dir, is_ten, title):
    """원장의 한 신고인 → CXO(CEO·CFO·COO) / 직함 모름 / 그 밖의 임원 / 사외이사(임원 아님) / 10% 주주만 / 그 밖"""
    if is_off:
        t = title or ""
        if CEO.search(t) or CFO.search(t) or COO.search(t):
            return "CXO"
        return "직함 모름" if not t.strip() or REMARK.search(t) else "그 밖의 임원"
    return "이사(임원 아님)" if is_dir else "10% 주주만" if is_ten else "그 밖"


def pdate(s):
    try:
        return dt.date.fromisoformat(s.strip()) if RE_D.fullmatch((s or "").strip()) else None
    except ValueError:
        return None


def bucket(f):
    return None if f is None else "<5%" if f < .05 else "5~20%" if f < .20 else "20~50%" if f < .50 else "50~99%" if f < .999 else "100%"


def solo(rows):
    """창 안의 행 [(owner, code, trans_date, shares, price, after, is_officer, is_director, is_tenpct)] → 순매수한 사람이 (중복 신고를 묶어) 한 덩어리일 때만 매수자 정보, 아니면 None"""
    net, buys = defaultdict(float), defaultdict(list)
    for o, code, td, sh, pr, af, io, idr, it in rows:
        net[o] += sh * pr if code == "P" else -sh * pr
        if code == "P":
            buys[o].append((td, sh, pr, af, io, idr, it))
    who = [o for o in buys if round(net[o], 2) > 0]
    up = {o: o for o in who}

    def root(o):
        while up[o] != o:
            o = up[o]
        return o
    seen, uniq = {}, {}
    for o in who:
        for td, sh, pr, af, io, idr, it in buys[o]:
            k = (td, sh, pr, af)
            if af is not None:
                if k in seen:
                    up[root(o)] = root(seen[k])
                else:
                    seen[k] = o
            uniq.setdefault(k, (o, io, idr))
    n = len({root(o) for o in who})
    if n != 1:
        return n, None
    off, dr = any(x[4] == 1 for o in who for x in buys[o]), any(x[5] == 1 for o in who for x in buys[o])
    bought, usd = sum(k[1] for k in uniq), sum(k[1] * k[2] for k in uniq)
    after = [k[3] for k in uniq if k[3] is not None and k[3] > 0]
    f = min(1.0, bought / max(after)) if after else None
    px = sorted(x[2] for o in who for x in buys[o])
    return 1, dict(who="OD" if off and dr else "O" if off else "D", f=f, usd=usd, px=px[len(px) // 2], n_owner=len(who), ten=any(x[6] == 1 for o in who for x in buys[o]))


def solo_signals(src, log=print):
    """→ [(종목, 공시일, 매수자 정보)] — 단독 매수, 90일 중복 제거까지. 가드 · 기간은 걸지 않는다."""
    c = ro(src, "us_fundamentals.db")
    raw = c.execute("SELECT issuer_cik, symbol, owner_cik, is_officer, is_director, is_tenpct, trans_date, code, shares, price, shares_after, filed FROM insider_tx WHERE code IN ('P','S')").fetchall()
    c.close()
    hist = set()
    for ic, _, oc, _, _, _, td, code, sh, *_ in raw:
        m = RE_D.fullmatch((td or "").strip())
        if code == "P" and sh and sh > 0 and m:
            hist.add((ic, oc, int(m[1]), int(m[2])))
    per = defaultdict(list)
    for ic, s, oc, io, idr, it, td, code, sh, pr, af, fl in raw:
        if not ((io == 1 or idr == 1) and sh and sh > 0 and pr and pr > 0):
            continue
        F = pdate(fl)
        if F is None:
            continue
        if code == "P":
            m = RE_D.fullmatch((td or "").strip())
            if m and all((ic, oc, int(m[1]) - k, int(m[2])) in hist for k in (1, 2, 3)):
                continue
        per[(s or "").strip().upper()].append((F, (oc, code, td, sh, pr, af, io, idr, it)))
    out = []
    for s in sorted(per):
        rs = sorted(per[s], key=lambda x: x[0])
        last, a, b = None, 0, 0
        for F in sorted({f for f, r in rs if r[1] == "P"}):
            while rs[a][0] < F - dt.timedelta(days=29):
                a += 1
            b = max(b, a)
            while b < len(rs) and rs[b][0] <= F:
                b += 1
            n, x = solo([r for _, r in rs[a:b]])
            if n == 1 and not (last and (F - last).days <= 90):
                last = F
                out.append((s, F, x))
    log(f"단독 매수 신호(가드 · 기간 전) {len(out):,}")
    return out
