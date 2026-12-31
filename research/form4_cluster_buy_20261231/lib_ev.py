# -*- coding: utf-8 -*-
"""lib_ev.py — insider_tx → 네 묶음의 신호일(SPEC §2). 가드 · 기간은 여기서 걸지 않는다."""
import datetime as dt
import re
from collections import defaultdict

from lib_px import ro

RE_D = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
GROUPS = ("S1", "K2", "K3", "KO")


def pdate(s):
    try:
        return dt.date.fromisoformat(s.strip()) if RE_D.fullmatch((s or "").strip()) else None
    except ValueError:
        return None


def cluster(rows):
    """창 안의 행 [(owner, code, trans_date, shares, price, after, is_officer)] → (N, 임원 낌, 매수금액, 단가 목록)."""
    net, buys = defaultdict(float), defaultdict(list)
    for o, code, td, sh, pr, af, off in rows:
        net[o] += sh * pr if code == "P" else -sh * pr
        if code == "P":
            buys[o].append((td, sh, pr, af, off))
    who = [o for o in buys if round(net[o], 2) > 0]      # 센트로 반올림 — 산 만큼 판 사람이 소수 잔차로 매수자가 되지 않게
    up = {o: o for o in who}

    def root(o):
        while up[o] != o:
            o = up[o]
        return o
    seen, uniq, usd = {}, set(), 0.0
    for o in who:
        for td, sh, pr, af, off in buys[o]:
            k = (td, sh, pr, af)
            if af is not None:
                if k in seen:
                    up[root(o)] = root(seen[k])
                else:
                    seen[k] = o
            if k not in uniq:
                uniq.add(k)
                usd += sh * pr
    return len({root(o) for o in who}), any(x[4] == 1 for o in who for x in buys[o]), usd, [x[2] for o in who for x in buys[o]]


def signals(src, log=print):
    """→ {묶음: [(종목, 공시일, N, 금액, 단가 중앙)]} — 90일 중복 제거까지."""
    c = ro(src, "us_fundamentals.db")
    raw = c.execute("SELECT issuer_cik, symbol, owner_cik, is_officer, is_director, trans_date, code, shares, price, shares_after, filed FROM insider_tx").fetchall()
    c.close()
    hist = set()
    for ic, _, oc, _, _, td, code, sh, *_ in raw:
        m = RE_D.fullmatch((td or "").strip())
        if code == "P" and sh and sh > 0 and m:
            hist.add((ic, oc, int(m[1]), int(m[2])))
    per, n_p, n_rt = defaultdict(list), 0, 0
    for ic, s, oc, io, idr, td, code, sh, pr, af, fl in raw:
        if not ((io == 1 or idr == 1) and sh and sh > 0 and pr and pr > 0):
            continue
        F = pdate(fl)
        if F is None:
            continue
        if code == "P":
            n_p += 1
            m = RE_D.fullmatch((td or "").strip())
            if m and all((ic, oc, int(m[1]) - k, int(m[2])) in hist for k in (1, 2, 3)):
                n_rt += 1
                continue
        per[(s or "").strip().upper()].append((F, (oc, code, td, sh, pr, af, io)))
    log(f"임원·이사 P행 {n_p:,} · 정례로 뺀 것 {n_rt:,}({n_rt / n_p:.1%})")
    out = {g: [] for g in GROUPS}
    for s in sorted(per):
        rs = sorted(per[s], key=lambda x: x[0])
        last, a, b = {}, 0, 0
        for F in sorted({f for f, r in rs if r[1] == "P"}):
            while rs[a][0] < F - dt.timedelta(days=29):
                a += 1
            b = max(b, a)
            while b < len(rs) and rs[b][0] <= F:
                b += 1
            n, off, usd, px = cluster([r for _, r in rs[a:b]])
            hit = {"S1": n == 1, "K2": n >= 2, "K3": n >= 3, "KO": n >= 2 and off}
            for g in GROUPS:
                if hit[g] and not (g in last and (F - last[g]).days <= 90):
                    last[g] = F
                    out[g].append((s, F, n, usd, sorted(px)[len(px) // 2]))
    return out
