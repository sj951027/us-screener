# -*- coding: utf-8 -*-
"""lib_ev.py — earnings_events → 실적 발표 사건(접수 시각은 UTC → 동부). 정기 발표 / 예비 · 그 밖 구분은 10-Q · 10-K 짝으로(SPEC §2). 수익은 다루지 않는다."""
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from lib_px import SRC, ro

LINK_BACK, LINK_FWD = 3, 45          # 정기 보고서가 발표 3일 전 ~ 45일 뒤에 접수됐으면 그 분기의 발표로 본다


def load():
    """→ (2.02 문서 표, 10-Q·10-K 표). et = 동부 접수 시각."""
    c = ro(SRC / "us_fundamentals.db")
    q = pd.read_sql_query("SELECT cik, accn, form, filed, accepted, items, report_date, is_earnings FROM earnings_events "
                          "WHERE filed>='2022-01-01' AND ((form='8-K' AND is_earnings=1) OR form IN ('10-Q','10-K'))", c)
    c.close()
    q["et"] = pd.to_datetime(q.accepted, utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None)
    q["day"] = q.et.dt.normalize()
    q["rep"] = pd.to_datetime(q.report_date, errors="coerce")
    e = q[q.form == "8-K"].sort_values(["cik", "et", "accn"]).reset_index(drop=True)
    p = q[q.form != "8-K"].sort_values(["cik", "et"]).drop_duplicates(["cik", "rep"]).reset_index(drop=True)   # 같은 분기는 첫 접수만
    return e, p


def session(e, D):
    """D0 = 발표일(동부 접수일이 거래일이면 그날, 아니면 다음 거래일) · R = 첫 반응 세션(16시 전 접수면 D0, 뒤면 다음 세션). 거래일 목록 밖이면 −1."""
    Da = np.array(D)
    d = e.day.dt.strftime("%Y%m%d").to_numpy()
    lo, hi = np.searchsorted(Da, d, "left"), np.searchsorted(Da, d, "right")
    trading, late = hi > lo, e.et.dt.hour.to_numpy() >= 16
    r = np.where(trading & ~late, lo, np.where(trading, lo + 1, lo))
    bad = (d < Da[0]) | (lo >= len(D))
    e["i0"], e["iR"] = np.where(bad, -1, lo), np.where(bad | (r >= len(D)), -1, r)
    t = e.et.dt.hour * 60 + e.et.dt.minute
    e["slot"] = np.where(~trading, "휴장일", np.where(t < 570, "장전", np.where(t < 960, "장중", "장후")))
    return e


def classify(e, p):
    """회사마다 정기 보고서(분기 말 rep, 접수일 day)에 2.02 를 붙인다. 정기 발표 = 그 보고서에 붙은 2.02 가운데 접수일이 보고서에 가장 가까운 것(같으면 나중 것).
    kind: 정기 / 예비(같은 보고서에 붙었으나 정기가 아닌 것) / 분기말전(붙을 보고서의 분기 말이 아직 안 지남) / 짝없음(45일 안에 정기 보고서 없음)."""
    per = {k: (g.day.to_numpy(), g.rep.to_numpy()) for k, g in p.groupby("cik")}
    kind, link, gap = [], [], []
    for cik, day in zip(e.cik, e.day.to_numpy()):
        a = per.get(cik)
        i = -1
        if a is not None:
            w = np.flatnonzero((a[0] >= day - np.timedelta64(LINK_BACK, "D")) & (a[0] <= day + np.timedelta64(LINK_FWD, "D")))
            i = w[0] if len(w) else -1
        if i < 0:
            kind.append("짝없음"); link.append(pd.NaT); gap.append(np.nan)
        else:
            kind.append("분기말전" if a[1][i] >= day else "후보")
            link.append(a[1][i]); gap.append((a[0][i] - day) / np.timedelta64(1, "D"))
    e["kind"], e["link"], e["gap"] = kind, link, gap
    k = e[e.kind == "후보"].assign(ag=lambda x: x.gap.abs()).sort_values(["cik", "link", "ag", "et"], ascending=[True, True, True, False])
    e.loc[e.kind == "후보", "kind"] = "예비"
    e.loc[k.drop_duplicates(["cik", "link"]).index, "kind"] = "정기"
    return e


def ticker_maps(sj):
    """시세 종목 자리 → cik (회사가 둘 이상 붙은 종목코드는 뺀다)."""
    c = ro(SRC / "us_fundamentals.db")
    rows = {(k, t.strip().upper()) for k, t in c.execute("SELECT cik, ticker FROM cik_ticker") if t}
    c.close()
    n = Counter(t for _, t in rows)
    j2c = {sj[t]: k for k, t in rows if n[t] == 1 and t in sj}
    c2j = defaultdict(list)
    for j, k in j2c.items():
        c2j[k].append(j)
    return j2c, c2j, [t for t in n if n[t] > 1 and t in sj]


def events(S, R, e, j2c, nmax=200):
    """D0−4 세션 종가 순위가 nmax 안인 (회사, 발표일) → 회사 · 발표일당 순위가 가장 높은 종목 1건. 같은 발표일에 문서가 둘이면 정기 → 먼저 접수된 것."""
    v = e[e.i0 >= min(R) + 4].copy()
    v["pri"] = (v.kind != "정기").astype(int)
    v = v.sort_values(["cik", "i0", "pri", "et"]).drop_duplicates(["cik", "i0"])
    by = {k: g for k, g in v.groupby("i0")}
    rows = []
    for i0, g in by.items():
        top = {}
        for r, j in enumerate(R[i0 - 4][:nmax], 1):
            c = j2c.get(j)
            if c is not None and c not in top:
                top[c] = (r, j)
        for t in g.itertuples():
            if t.cik in top:
                r, j = top[t.cik]
                rows.append(dict(cik=t.cik, sym=S.syms[j], j=j, rank=r, i0=t.i0, D0=S.D[t.i0], iR=t.iR, R=S.D[t.iR] if t.iR >= 0 else "", slot=t.slot, kind=t.kind, link=t.link, gap=t.gap, items=t.items, et=t.et, day=t.day, rep=t.rep))
    return pd.DataFrame(rows).sort_values(["i0", "rank"]).reset_index(drop=True)


def guess(v, e, D):
    """지난해 같은 분기(분기 말이 351 ~ 379일 앞)의 정기 발표일 + 364일이 놓이는 세션 자리(거래일이 아니면 다음 거래일). 없으면 −1."""
    Da = np.array(D)
    m = {k: (g.link.to_numpy(), g.day.to_numpy()) for k, g in e[e.kind == "정기"].groupby("cik")}
    out = []
    for cik, link in zip(v.cik, v.link.to_numpy()):
        a = m.get(cik)
        i = -1
        if a is not None:
            x = (link - a[0]) / np.timedelta64(1, "D")
            w = np.flatnonzero((x >= 351) & (x <= 379))
            if len(w):
                d = pd.Timestamp(a[1][w[0]]) + pd.Timedelta(days=364)
                i = int(np.searchsorted(Da, d.strftime("%Y%m%d"), "left"))
                i = i if i < len(D) else -1
        out.append(i)
    return np.array(out)
