# -*- coding: utf-8 -*-
"""lib_data.py — 시세 행렬 · 당시 가격 가드 · us_mus_v0 순위 · 그날의 증권 종류(SPEC §1~2). DB 는 전부 mode=ro.
시세 읽기 · 분할 보정 · 당시 가격 배수는 research/us_rebalance_buffer_20261231/lib_data.py 와 같은 정의다(복사해 고침).
환경변수: US_DATA = 정본 폴더(us_ohlcv.db · us_seed.db), PX_CACHE = 중간 행렬을 남길 폴더(repo 밖)."""
import os
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent)]
from sec_type_classify_20261222 import KO, classify, ysym   # noqa: E402  12-22 분류 규칙을 그대로 쓴다
from us_ohlcv_collector import name_excluded                # noqa: E402  수집기의 이름 필터(v40)

CUT, START, END, FIRST_LIST = "20230713", "20240801", "20261230", "20260712"
NONE = 30000
TYPES = ["보통주", "ADR", "LP·MLP", "우선주", "채권형", "펀드·ETN", "신탁 지분"]
KO2 = {"보통주": 0, "ADR": 1, "MLP·파트너십": 2, "우선주": 3, "기타-채권": 4, "기타-펀드": 5, "신탁 지분": 6}
# 이름만으로는 틀리는 종목의 종류(전 기간에 적용). 수익을 보기 전에 고정. ADR 목록은 상장 목록에 'Common Stock' 이나 회사명만 적힌 것으로, 외부 지식으로 가렸다.
FIX = {s: t for t, names in {
    0: "BNS OPI PFBC UHT",
    1: "TSM BCS HSBC RIO UMC BP EQNR HMY NVS BVN YPF BBVA EMBJ SQM MUFG ING HDB NVO PAM SKM E IBN GGB TM HMC DEO PUK KB KT KEP CHT TLK TEO RDY WIT FMX ASR PAC CCU AKO.B PSO SNN TGS TKC",
    2: "EPD SPH SGU NRP AB",
    4: "EAI ELC",
    5: "BAR JPC PTA RNP FFC LDP FPF NPFD DFP HPS HPI PSF HPF BME NXP BGR ASA BKT SOR BCX BST EIC ETO GAB GUT HQH HQL LEO RMT RVT VGM VTN",
    6: "MSB NRT"}.items() for s in names.split()}
RE_ETN = re.compile(r"\bETNS?\b")


def kind_of(s, n):
    """상장 목록의 심볼 · 이름 → 종류 번호. 바로잡음 → ETN(지수를 따라가는 상품이라 채권으로 치지 않는다) → 12-22 분류 규칙."""
    return FIX[s] if s in FIX else 5 if RE_ETN.search((n or "").upper()) else KO2[KO[classify(s, n)[0]]]


def ro(name):
    return sqlite3.connect(f"file:{(Path(os.environ['US_DATA']) / name).as_posix()}?mode=ro", uri=True)


def _load():
    c = ro("us_ohlcv.db")
    cnt = c.execute("SELECT date, COUNT(*) FROM daily_ohlcv WHERE date>=? AND date<=? GROUP BY date ORDER BY date", (CUT, END)).fetchall()
    top = max(n for _, n in cnt)
    D = [d for d, n in cnt if n >= 0.10 * top]
    di, sj = {d: i for i, d in enumerate(D)}, {}
    C, A, V = (np.full((len(D), 9000), np.nan) for _ in range(3))
    cur = c.execute("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv NOT INDEXED WHERE date>=? AND date<=? AND close>0 AND adj_close>0", (CUT, END))
    while rows := cur.fetchmany(50000):
        for s, d, x, a, v in rows:
            i = di.get(d)
            if i is not None:
                j = sj.setdefault(s, len(sj))
                C[i, j], A[i, j], V[i, j] = x, a, v or 0
    fixed = []
    for s, d, q in c.execute("SELECT symbol, date, ratio FROM split_events WHERE status='unadjusted' AND ratio>0 AND date>=? AND date<=? ORDER BY symbol, date", (CUT, END)).fetchall():
        j, i = sj.get(s), int(np.searchsorted(D, d))              # 정본이 '미반영'으로 적은 분할: 단차가 비율과 맞으면 앞 이력을 나눈다
        if j is None or i == 0 or i >= len(D):
            continue
        a, b = np.flatnonzero(~np.isnan(C[:i, j])), np.flatnonzero(~np.isnan(C[i:, j]))
        if len(a) and len(b) and 0.75 <= C[i + b[0], j] / C[a[-1], j] * q <= 1.33:
            C[:i, j], A[:i, j], V[:i, j] = C[:i, j] / q, A[:i, j] / q, V[:i, j] * q
            fixed.append(f"{s} {d} {q}")
    # 정본 split_events 에 없는 오류 셋(수익을 보기 전 단차 점검에서 확인): 예탁비율 4 가 풀린 CDLR · 3:1 병합의 날짜가 틀린 IGR · 하루짜리 100배 봉 SCE-PN
    for s, d, q in (("CDLR", "20261105", 4.0), ("IGR", "20260102", 1 / 3)):
        i, j = D.index(d), sj[s]
        C[:i, j], A[:i, j], V[:i, j] = C[:i, j] / q, A[:i, j] / q, V[:i, j] * q
        fixed.append(f"{s} {d} {q:.3f}(손)")
    for x in (C, A, V):
        x[D.index("20250110"), sj["SCE-PN"]] = np.nan
    syms = sorted(sj)
    o = [sj[s] for s in syms]
    first = dict(c.execute("SELECT symbol, MIN(date) FROM daily_ohlcv WHERE close>0 AND adj_close>0 GROUP BY symbol"))
    si = pd.read_sql_query("SELECT settlement_date s, symbol k, avg_daily_vol a FROM short_interest "
                           "WHERE settlement_date GLOB '20[0-9][0-9][0-9][0-9][0-9][0-9]' AND avg_daily_vol>0", c)
    c.close()
    return D, syms, C[:, o], A[:, o], V[:, o], np.array([first[s] for s in syms]), si, fixed


def _factor(D, syms, C, V, si):
    """당시 가격 복원 배수(정본 §3-3)."""
    D, ns, has = np.array(D), len(syms), ~np.isnan(C)
    key = {s.replace("-P", "PR").replace("-", ""): j for j, s in enumerate(syms)}
    si = si.assign(j=si.k.map(key)).dropna(subset=["j"])
    F, prev, blocks = np.ones(C.shape), "00000000", []
    for e in sorted(si.s.unique()):
        ix = np.flatnonzero((D > prev) & (D <= e))
        prev = e
        if not len(ix):
            continue
        n, a, q = has[ix].sum(0), np.full(ns, np.nan), si[si.s == e]
        a[q.j.astype(int)] = q.a
        with np.errstate(invalid="ignore", divide="ignore"):
            yv = np.nansum(V[ix], axis=0) / n
            r = np.where((n >= 5) & (yv > 0), a / yv, np.nan)
        blocks.append((ix, np.where((r >= 0.8) & (r <= 1.25), 1.0, r)))
    nxt = np.ones(ns)
    for ix, r in reversed(blocks):
        nxt = np.where(np.isfinite(r), r, nxt)
        F[ix] = nxt
    return F


def _types(D, syms):
    """그날 상장 목록에 적힌 이름으로 종류를 붙인다. 20260712 전은 첫 이름, 목록에서 사라진 뒤는 마지막 이름.
    → T(날×종목, 종류 번호 · -1 = 이름 없음), out(운영 수집 대상이 아닌 종목 = ETF 이거나 이름 필터에 걸리는 것), born(목록 첫 등장일), cnt."""
    c = ro("us_seed.db")
    q = c.execute("SELECT symbol, name, MIN(date), MAX(date), MAX(COALESCE(etf,'')='Y') FROM listing_daily GROUP BY symbol, name ORDER BY MIN(date)").fetchall()
    c.close()
    H = {}
    for s, n, a, b, e in q:
        H.setdefault(ysym(s), []).append((a, b, s, n, e))
    T, out = np.full((len(D), len(syms)), -1, np.int8), np.zeros(len(syms), bool)
    born, D = np.array(["0"] * len(syms), dtype="U8"), np.array(D)
    for j, s in enumerate(syms):
        h = H.get(s)
        if not h:
            continue
        born[j] = h[0][0] if h[0][0] > FIRST_LIST else "0"
        for i, (a, b, s0, n, e) in enumerate(h):
            T[(D >= a) if i else slice(None), j] = kind_of(s0, n)
        out[j] = bool(h[-1][4]) or name_excluded(h[-1][3])
    return T, out, born


def rank_day(m, u, s, ok):
    """점수 높은 순 종목 자리: 백분위(가드 통과 전체) 합 → mom12 없는 종목 제외 → 동률은 종목코드 순. 운영 us_page_data.py 식."""
    j = np.flatnonzero(ok)
    F = pd.DataFrame({"m": m[j], "u": u[j], "s": s[j]}, index=j).rank(pct=True)
    return (F.m + F.u.fillna(.5) + F.s.fillna(.5)).dropna().sort_values(ascending=False, kind="stable").index.to_numpy()


class Data:
    """D · syms · A(배당 포함) · C · NOM(당시 가격) · AMT(20일 평균 거래대금) · T(종류) · G(가드 통과) · NEW(상장 1년 미만) · LOW(거래대금 하위 10%) · rank · M/U/S(점수 재료)."""

    def __init__(self, log=print):
        f = Path(os.environ["PX_CACHE"]) / "sectype.npz"
        if not f.exists():
            self._build(f)
        z = np.load(f)
        for k in z.files:
            setattr(self, k, z[k])
        self.D, self.syms = self.D.tolist(), self.syms.tolist()
        self.nd, self.ns, self.k0 = len(self.D), len(self.syms), self.D.index(START)
        self.sj = {s: j for j, s in enumerate(self.syms)}
        log(f"거래일 {self.nd} ({self.D[0]} ~ {self.D[-1]}) · 종목 {self.ns:,} · 운영 대상 아님 {int(self.out.sum())} · 분할 보정 {self.fixed.tolist()}")
        g, r = self.G[self.k0:].sum(1), (self.rank[self.k0:] < NONE).sum(1)
        log(f"첫 앵커 {START}: 252거래일 전 가격 보유율 {float(self.cov):.1%} · 가드 통과 {g.min():,} ~ {g.max():,} · 점수 있음 {r.min():,} ~ {r.max():,}")

    def _build(self, f):
        D, syms, C, A, V, first, si, fixed = _load()
        T, out, born = _types(D, syms)
        NOM = C / _factor(D, syms, C, V, si)
        nd, ns, k0 = len(D), len(syms), D.index(START)
        R, CV = np.vstack([np.full((1, ns), np.nan), A[1:] / A[:-1] - 1]), C * V
        Aff = pd.DataFrame(A).ffill().to_numpy()                   # 가짜 단차: 하루 2.2배 이상 또는 0.42배 이하인데 거래량이 직전 20봉 평균의 절반 이하(미반영 분할의 꼴)
        v20 = pd.DataFrame(V).rolling(20, min_periods=5).mean().shift(1).to_numpy()
        with np.errstate(invalid="ignore"):
            st = np.vstack([np.ones((1, ns)), Aff[1:] / Aff[:-1]])
            fake = ((st >= 2.2) | (st <= 0.42)) & (V <= 0.5 * v20)
            VOL = pd.DataFrame(R).rolling(60, min_periods=40).std().to_numpy()
        fb = np.searchsorted(np.array(D), first)                  # 시세 첫 봉의 자리(20230713 이전이면 0)
        shp = (nd, ns)
        AMT, M, U = (np.full(shp, np.nan) for _ in range(3))
        G, NEW, LOW, rank = np.zeros(shp, bool), np.zeros(shp, bool), np.zeros(shp, bool), np.full(shp, NONE, np.int16)
        cov = None
        for k in range(k0, nd):
            w, w63 = R[k - 20:k + 1], R[k - 62:k + 1]
            n = (~np.isnan(w)).sum(0)
            with np.errstate(invalid="ignore", divide="ignore"), np.testing.suppress_warnings() as sw:
                sw.filter(RuntimeWarning)
                AMT[k] = amt = np.nanmean(CV[k - 19:k + 1], axis=0)
                liquid = (NOM[k] >= 5) & (amt >= 1e6) & ~out
                G[k] = ok = liquid & (np.nanstd(w, axis=0, ddof=1) >= 0.003) & ((w == 0).sum(0) / n <= 0.5) & ~(born > D[k])
                M[k], U[k] = A[k - 21] / A[k - 252] - 1, (w63 > 0).sum(0) / (~np.isnan(w63)).sum(0)
                s = np.log10(np.where(amt > 0, amt, np.nan))
            if k == k0:
                cov = float((~np.isnan(A[k - 252]))[liquid].mean())
                if cov < 0.90:
                    raise SystemExit(f"첫 앵커 보유율 {cov:.1%} < 90% — 멈춤")
            NEW[k] = ok & (fb > k - 252)
            LOW[k] = ok & (amt <= np.percentile(amt[ok], 10))
            idx = rank_day(M[k], U[k], s, ok)
            rank[k, idx] = np.arange(1, len(idx) + 1)
        np.savez(f, D=np.array(D), syms=np.array(syms), A=A, C=C, NOM=NOM, AMT=AMT, T=T, out=out, born=born, G=G, NEW=NEW, LOW=LOW, rank=rank, M=M, U=U, cov=cov, fb=fb, fake=fake, VOL=VOL, fixed=np.array(fixed))

    def recorded(self):
        """score_daily 실제 기록 순위(us_mus_v0) → rank 와 같은 꼴, 기록이 있는 날의 자리, 업종 기록(빈 문자열 = 공백, None = 열이 없던 날)."""
        c = ro("us_ohlcv.db")
        q = c.execute("SELECT date, symbol, rank, industry FROM score_daily WHERE model='us_mus_v0'").fetchall()
        c.close()
        di, r, ind = {d: i for i, d in enumerate(self.D)}, np.full((self.nd, self.ns), NONE, np.int16), {}
        for d, s, k, x in q:
            if d in di and s in self.sj:
                r[di[d], self.sj[s]] = k
                ind[di[d], self.sj[s]] = x or ""
        return r, sorted({di[d] for d, *_ in q if d in di}), ind


def groups(X):
    """이름 → 날×종목 표시(가드 통과 안). 판정 묶음 5개 · 참고 묶음."""
    com, T = X.G & (X.T == 0), X.T
    g = {"ADR": X.G & (T == 1), "LP·MLP": X.G & (T == 2), "우선주·채권형": X.G & ((T == 3) | (T == 4)), "상장 1년 미만": X.NEW, "거래대금 하위 10%": X.LOW}
    ref = {"펀드·ETN": X.G & (T == 5), "신탁 지분": X.G & (T == 6), "우선주만": X.G & (T == 3), "채권형만": X.G & (T == 4),
           "상장 1년 미만(보통주만)": X.NEW & com, "거래대금 하위 10%(보통주만)": X.LOW & com}
    return com, g, ref
