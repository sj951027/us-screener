# -*- coding: utf-8 -*-
"""
us_wide_scan_20261128.py — 넓게 훑기 v2: 후보 전부를 한 틀로 · 보유 기간 3종 · 합쳐서 고르기 · 실제 기록 구간 (in-sample, 관측 전용)
=====================================================================================================
사용자 요청(2026-11-28): "기존 방법이든 새 방법이든 추측되는 건 다 찾아보자".
  E1 과거 구간(주간 앵커): 후보 특징의 순위 IC 를 보유 5·20·60거래일로 + 그 특징 상위/하위 50 의 초과수익.
  E2 실제 기록 구간(2026-07-13~, 유니버스 = 그날 score_daily 에 기록된 종목, 매일 앵커): 같은 특징 + 옵션·추정치·실시총(기간이 짧아 참고).
  E3 합쳐서 고르기: 앞 구간에서만 배운 가중치(IC 가중) / 부스팅 모형으로 뒤 구간 상위 50 을 골라 채점(전진 검증) + 과거 학습분을 기록 구간에 적용.
  E4 애널리스트 직후 반응: 등급 상향/하향 다음 거래일 종가 진입, 5·20거래일.
  E5 모양: 5분위별·종목 수별 초과수익(윈저화와 원 수익 둘 다), 최상 5분위 − 가운데 5분위 차이의 CI.
  E6 정의를 못 박은 두 설계안(외부 검토 제안): H2f = 영업이익/자산 상위 200, H1s = 4개 특징 동일가중 평균의 하위 20% 제외. 다음 날 종가 진입.

v2 — 외부 검토(Codex, 2026-11-29)가 짚은 결함을 고쳤다. 무엇이 바뀌었는지는 RESEARCH_us_wide_scan_20261128.md §7.
  · 재무 '최신값': v1 은 공시일순 마지막 행을 집어 같은 공시 안의 전년 비교값을 고를 수 있었다 → 가장 최근 회계기간(end)의 값으로. (AUDIT 에서 차이 비율을 잰다)
  · roa·cfo_assets·accr: 분자(연간)와 분모(자산)를 같은 회계연도 말로 맞춘다. 성장률: 같은 태그·회계연도 말 간격 350~380일만.
  · SUE: 전분기·전년 동분기·표준편차에 쓴 값의 공시일이 모두 그 SUE 의 '이용 가능일' 이전이 되게(이용 가능일 = 재료 공시일의 최댓값).
  · 추정치·옵션 스냅샷: 그날 것이 아니라 **전 거래일** 것을 쓴다(수집은 마감 뒤 — 수집기 설명과 맞춤).
  · 상·하위 N 과 5분위의 비교 대상을 '그 특징 값이 있는 종목 평균'으로 통일. 원 수익과 1%·99% 윈저화 수익을 나란히.
  · Bonferroni CI 는 재표본 50,000회(5,000회로는 꼬리에 2개뿐이었다).
정직성:
- in-sample · 종가 체결(E4·E6 은 다음 날 진입) · 비용 0 · 생존편향 미보정 · cik→티커 현재 매핑.
- 과거 구간 가드는 분할 반영 종가로 판정한다(RESEARCH_us_event_scan §6-1). **bm·ep·cfoy 의 시총 = 보고 주식수 × 분할 반영 종가라 공시 뒤 분할한 종목은 시총이 틀린다**(고치려면 분할 비율 이력 필요 — 미해결).
- 검정 수가 매우 많다. 여기서 좋아 보이는 것은 가설이지 근거가 아니다. 기록 구간은 2026년 하반기 한 국면이고, 특징은 지금 DB 로 다시 계산한 값이다(유니버스만 그날 기록).

    python research/us_wide_scan_20261128.py --data-dir <정본 tar 를 푼 폴더> --work-dir <임시 폴더(패널 캐시 — DB 가 바뀌면 지우고 다시)>
"""
import argparse
import pickle
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
HS = (5, 20, 60)
STEP = 5
NBOOT = 5000
NBOOT_BONF = 50_000
SEED = 20261128
TOP_N = 50
DILUTE = ["3.01", "3.02", "3.03", "5.03"]
MIN_TRAIN = 52                 # 합치기 가중치를 배우는 최소 앵커 수(1년)
RETRAIN = 13                   # 부스팅 모형 재학습 간격(분기)
FY_GAP = (350, 380)            # 연속한 회계연도 말 사이 일수
PRICE = ["mom12", "mom6", "mom1", "rev5", "upratio63", "rv63", "size_amt", "hi52", "mus"]
FUND = ["roa", "cfo_assets", "accr", "bm", "ep", "cfoy", "rev_g", "ag", "sue"]
EVENT = ["ins_clbuy", "dtc", "k8_dil", "an_net20", "pt_chg20"]
LIVE_ONLY = ["opt_skew", "opt_pc", "opt_iv", "eps_rev30", "eps_breadth", "mcap_real"]
H1S = ["roa", "cfo_assets", "hi52", "rv63"]      # H1s: 영업이익/자산 · CFO/자산 · 52주 고점 근접 · (−)변동성 — 동일가중, 네 값이 모두 있는 종목만
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:5.0f}s]", *a, flush=True)


def ro(path):
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


def d8(s):
    return s.str.slice(0, 10).str.replace("-", "", regex=False)


def boot_ci(x, block, rng, alpha=0.05, nboot=NBOOT):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    block = max(1, int(block))
    if n < max(8, 2 * block):
        return (np.nan, np.nan)
    nblk = int(np.ceil(n / block))
    starts = rng.integers(0, n, (nboot, nblk))
    sel = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(nboot, -1)[:, :n] % n
    m = x[sel].mean(axis=1)
    return (float(np.quantile(m, alpha / 2)), float(np.quantile(m, 1 - alpha / 2)))


def wins(y):
    return y.clip(y.quantile(0.01), y.quantile(0.99))


class Data:
    """정본 DB 를 읽어 특징 계산에 필요한 표를 들고 있는다."""

    def __init__(self, D):
        con = ro(D / "us_ohlcv.db")
        df = pd.read_sql_query("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv", con)
        C = df.pivot(index="symbol", columns="date", values="adj_close")
        RC = df.pivot(index="symbol", columns="date", values="close")
        V = df.pivot(index="symbol", columns="date", values="volume")
        del df
        cnt = C.notna().sum()
        keep = cnt >= 0.1 * cnt.max()
        self.C, self.RC, self.V = C.loc[:, keep], RC.loc[:, keep], V.loc[:, keep]
        self.ds = sorted(self.C.columns)
        self.pos = {d: k for k, d in enumerate(self.ds)}
        self.Cf = self.C.ffill(axis=1, limit=max(HS) + 1)
        self.R = self.C.pct_change(axis=1, fill_method=None)
        log("시세", self.C.shape, self.ds[0], "→", self.ds[-1])
        sd = pd.read_sql_query("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0'", con)
        self.rec = {d: list(g["symbol"]) for d, g in sd.groupby("date")}
        si = pd.read_sql_query("SELECT settlement_date d, symbol, days_to_cover dtc FROM short_interest "
                               "WHERE settlement_date GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' AND days_to_cover IS NOT NULL", con)
        self.si = {d: g.set_index("symbol")["dtc"] for d, g in si.groupby("d")}
        self.si_dates = sorted(self.si)
        vr = pd.read_sql_query("SELECT symbol, date, market_cap FROM valuation_rotate WHERE market_cap > 0", con)
        self.vr = vr.sort_values("date")

        fc = ro(D / "us_fundamentals.db")
        ct = pd.read_sql_query("SELECT cik, ticker FROM cik_ticker", fc)
        ct["ticker"] = ct["ticker"].str.upper()
        ct = ct[ct["ticker"].isin(self.C.index)]
        self.cik2syms = ct.groupby("cik")["ticker"].apply(list).to_dict()
        xb = pd.read_sql_query("SELECT cik, tag, end, val, fy, fp, form, filed FROM xbrl_facts", fc)
        xb["filed8"], xb["end8"] = d8(xb["filed"]), d8(xb["end"])
        v1 = xb.sort_values("filed8")                                 # v1 이 쓰던 순서(같은 공시일 안의 순서는 정렬 구현에 맡겨져 있었다) — AUDIT 용
        xb.loc[v1.index, "v1pos"] = np.arange(len(v1))
        xb = xb.sort_values(["filed8", "end8"], kind="stable")       # 같은 공시 안에서는 회계기간 순(v2)
        k10 = xb["form"].fillna("").str.startswith("10-K") & (xb["fp"] == "FY")
        rev_tags = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"]
        self.t = {
            "se": xb[xb["tag"] == "StockholdersEquity"], "assets": xb[xb["tag"] == "Assets"],
            "ni": xb[(xb["tag"] == "NetIncomeLoss") & k10], "cfo": xb[(xb["tag"] == "NetCashProvidedByUsedInOperatingActivities") & k10],
            "opi": xb[(xb["tag"] == "OperatingIncomeLoss") & k10], "rev": xb[xb["tag"].isin(rev_tags) & k10],
            "assets_fy": xb[(xb["tag"] == "Assets") & k10],
            "sh_a": xb[xb["tag"] == "EntityCommonStockSharesOutstanding"], "sh_b": xb[xb["tag"] == "CommonStockSharesOutstanding"]}
        self.tf = {k: v["filed8"].to_numpy() for k, v in self.t.items()}
        self.sue, self.sue_audit = self._sue(xb)
        self.sue_f = self.sue["avail8"].to_numpy()
        ins = pd.read_sql_query("SELECT symbol, owner_cik, code, filed FROM insider_tx WHERE code='P'", fc)
        ins["symbol"], ins["filed8"] = ins["symbol"].str.upper(), d8(ins["filed"])
        self.ins = ins[ins["symbol"].isin(self.C.index)].sort_values("filed8")
        self.ins_f, self.ins_max = self.ins["filed8"].to_numpy(), self.ins["filed8"].max()
        ev = pd.read_sql_query("SELECT cik, accepted, filed, items FROM earnings_events WHERE form='8-K' AND is_earnings=0 AND items!=''", fc)
        ev["d8"] = d8(ev["accepted"].where(ev["accepted"].fillna("") != "", ev["filed"]))
        ev = ev.merge(ct, on="cik")
        ev["item"] = ev["items"].str.split(",")
        ev = ev.explode("item")
        ev = ev[ev["item"].str.strip().isin(DILUTE)][["ticker", "d8"]].drop_duplicates().sort_values("d8")
        self.k8, self.k8_d = ev, ev["d8"].to_numpy()

        ac = ro(D / "us_analyst.db")
        rc = pd.read_sql_query("SELECT symbol, ts, action, pt_current, pt_prior FROM rating_changes", ac)
        rc["d8"] = d8(rc["ts"])
        rc = rc[rc["symbol"].isin(self.C.index)].sort_values("d8").reset_index(drop=True)
        ok = (rc["pt_current"] > 0) & (rc["pt_prior"] > 0)
        rc["pt_chg"] = np.where(ok, np.log(rc["pt_current"].where(ok, 1) / rc["pt_prior"].where(ok, 1)), np.nan)
        rc["sgn"] = rc["action"].map({"up": 1, "down": -1})
        self.rc, self.rc_d = rc, rc["d8"].to_numpy()
        ep = pd.read_sql_query("SELECT date, symbol, eps_cur, eps_30d, up30, down30, n_analysts FROM eps_snapshot WHERE period='0y'", ac)
        self.eps = {d: g.set_index("symbol") for d, g in ep.groupby("date")}
        op = pd.read_sql_query("SELECT date, symbol, dte, call_oi, put_oi, atm_iv_call, atm_iv_put, skew_iv FROM option_daily", ro(D / "us_options.db"))
        op = op.sort_values("dte").drop_duplicates(["date", "symbol"], keep="first")
        self.opt = {d: g.set_index("symbol") for d, g in op.groupby("date")}
        log("재무·이벤트·옵션 적재 끝 · 내부자 공시 최신", self.ins_max)

    def _sue(self, xb):
        """YTD EPS → 분기값 → 전년 동분기 차분 / 직전 8개 차분의 표준편차(최소 4), ±10 클립 (us_sue_scan_20260830 과 같은 정의).
        v2: 각 값의 '이용 가능일'(avail) = 그 값을 만드는 데 쓴 재료 공시일의 최댓값. 표준편차에는 avail 이 지금 것 이하인 과거 차분만 쓴다.
        반환: (SUE 표[cik, avail8, sue], 점검 dict)."""
        e = xb[xb["tag"].isin(["EarningsPerShareDiluted", "EarningsPerShareBasic"])]
        f = e["form"].fillna("")
        e = e[(f.str.startswith("10-Q") & e["fp"].isin(["Q1", "Q2", "Q3"])) | (f.str.startswith("10-K") & (e["fp"] == "FY"))].sort_values("filed8")
        dil = e[e["tag"] == "EarningsPerShareDiluted"].drop_duplicates(["cik", "end8"], keep="first")
        bas = e[e["tag"] == "EarningsPerShareBasic"].drop_duplicates(["cik", "end8"], keep="first")
        bas = bas[~pd.MultiIndex.from_frame(bas[["cik", "end8"]]).isin(pd.MultiIndex.from_frame(dil[["cik", "end8"]]))]
        E = pd.concat([dil, bas], ignore_index=True)
        E["qn"] = E["fp"].map({"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4})
        E = E.sort_values(["cik", "fy", "qn", "filed8"]).drop_duplicates(["cik", "fy", "qn"], keep="first")
        prev = E[["cik", "fy", "qn", "val", "filed8"]].rename(columns={"val": "ytd_prev", "filed8": "f_prev"})
        prev["qn"] = prev["qn"] + 1
        E = E.merge(prev, on=["cik", "fy", "qn"], how="left")
        E["q_eps"] = np.where(E["qn"] == 1, E["val"], E["val"] - E["ytd_prev"])
        E["avail"] = E["filed8"].where(E["qn"] == 1, E[["filed8", "f_prev"]].fillna("99999999").max(axis=1))
        Q = E.dropna(subset=["q_eps"])[["cik", "fy", "qn", "end8", "filed8", "avail", "q_eps"]]
        ly = Q[["cik", "fy", "qn", "q_eps", "avail"]].rename(columns={"q_eps": "q_prev", "avail": "a_prev"})
        ly["fy"] = ly["fy"] + 1
        Q = Q.merge(ly, on=["cik", "fy", "qn"], how="left").dropna(subset=["q_prev"])
        Q["dq"] = Q["q_eps"] - Q["q_prev"]
        Q["avail"] = Q[["avail", "a_prev"]].max(axis=1)
        Q = Q.sort_values(["cik", "end8"]).reset_index(drop=True)
        late_inputs = float((Q["avail"] > Q["filed8"]).mean())          # 재료 중 하나가 자기 공시보다 늦게 나온 행의 비율
        sue_new, sue_old, n_diff = np.full(len(Q), np.nan), np.full(len(Q), np.nan), 0
        dq, av = Q["dq"].to_numpy(), Q["avail"].to_numpy()
        for _, ix in Q.groupby("cik").indices.items():
            for j in range(len(ix)):
                past = ix[max(0, j - 8):j]
                if len(past) >= 4:
                    sd_old = np.std(dq[past], ddof=1)
                    sue_old[ix[j]] = dq[ix[j]] / sd_old if sd_old > 0 else np.nan
                ok = past[av[past] <= av[ix[j]]]
                if len(ok) >= 4:
                    sd = np.std(dq[ok], ddof=1)
                    sue_new[ix[j]] = dq[ix[j]] / sd if sd > 0 else np.nan
                    n_diff += len(ok) != len(past)
        Q["sue"] = np.clip(sue_new, -10, 10)
        audit = {"rows": int(np.isfinite(sue_old).sum()), "late_inputs": late_inputs,
                 "sd_changed": n_diff / max(1, int(np.isfinite(sue_new).sum())), "dropped": int(np.isfinite(sue_old).sum() - np.isfinite(sue_new).sum())}
        Q = Q[np.isfinite(Q["sue"]) & (Q["avail"] < "99999999")]
        return Q.rename(columns={"avail": "avail8"})[["cik", "avail8", "sue"]].sort_values("avail8"), audit

    # ── 재무 조회 ──
    def _slice(self, key, t8, max_age=455):
        tbl = self.t[key].iloc[:np.searchsorted(self.tf[key], t8, "left")]      # filed < t
        if max_age is not None:
            tbl = tbl[tbl["end8"] >= (pd.Timestamp(t8) - pd.Timedelta(days=max_age)).strftime("%Y%m%d")]
        return tbl

    def _latest(self, key, t8, max_age=455, with_end=False):
        """filed < t 인 값 중 **가장 최근 회계기간**의 값(같은 기간이 여러 번 공시됐으면 가장 최근 공시값)."""
        tbl = self._slice(key, t8, max_age).sort_values(["end8", "filed8"], kind="stable").drop_duplicates("cik", keep="last").set_index("cik")
        return tbl[["val", "end8"]] if with_end else tbl["val"]

    def _latest_v1(self, key, t8, max_age=455):
        """v1 방식(공시일순 마지막 행) — AUDIT 비교용."""
        return self._slice(key, t8, max_age).sort_values("v1pos").drop_duplicates("cik", keep="last").set_index("cik")["val"]

    def _at_end(self, key, t8, ends):
        """ends(cik → end8) 와 같은 회계연도 말의 값."""
        tbl = self._slice(key, t8, None).drop_duplicates(["cik", "end8"], keep="last")
        s = tbl.set_index(["cik", "end8"])["val"]
        return pd.Series(s.reindex(pd.MultiIndex.from_arrays([ends.index, ends.to_numpy()])).to_numpy(), index=ends.index)

    def _growth(self, key, t8):
        """연간 값의 전년 대비 증가율 — 같은 태그, 회계연도 말 간격 FY_GAP 일인 경우만."""
        tbl = self._slice(key, t8, 900)
        last_tag = tbl.sort_values(["end8", "filed8"], kind="stable").drop_duplicates("cik", keep="last")[["cik", "tag"]]
        tbl = tbl.merge(last_tag, on=["cik", "tag"]).sort_values(["cik", "end8", "filed8"], kind="stable").drop_duplicates(["cik", "end8"], keep="last")
        g = tbl.groupby("cik").tail(2)
        cur, prv = g.groupby("cik").last(), g.groupby("cik").first()
        gap = (pd.to_datetime(cur["end8"]) - pd.to_datetime(prv["end8"])).dt.days
        return (cur["val"] / prv["val"].where(prv["val"] > 0) - 1).where(gap.between(*FY_GAP))

    def _to_sym(self, by_cik, idx):
        out = {}
        for cik, val in by_cik.items():
            for s in self.cik2syms.get(cik, ()):
                out[s] = val
        return pd.Series(out, dtype=float).reindex(idx)

    def audit_latest(self, t8):
        """v1 의 '최신값'이 v2 와 다른 회사 비율(값이 있는 회사 중)."""
        out = {}
        for key in ("se", "assets", "ni", "cfo", "opi"):
            a, b = self._latest_v1(key, t8), self._latest(key, t8)
            j = pd.concat([a, b], axis=1, join="inner")
            out[key] = float((~np.isclose(j.iloc[:, 0], j.iloc[:, 1], rtol=1e-9, equal_nan=True)).mean())
        return out

    def guard(self, i):
        ds, C, RC, V = self.ds, self.C, self.RC, self.V
        c63 = C[ds[i - 62:i + 1]]
        amt20 = (RC[ds[i - 19:i + 1]] * V[ds[i - 19:i + 1]]).mean(axis=1)
        ok = (RC[ds[i]] >= 5) & (amt20 >= 1e6) & (c63.notna().sum(axis=1) >= 60) & (c63.std(axis=1, ddof=1) > 0)
        return ok[ok].index

    def feats(self, i, idx, live=False):
        ds, C, RC, V = self.ds, self.C, self.RC, self.V
        t8 = ds[i]
        F = pd.DataFrame(index=idx)
        c = C.loc[idx]
        w63 = self.R.loc[idx, ds[i - 62:i + 1]]
        amt20 = (RC.loc[idx, ds[i - 19:i + 1]] * V.loc[idx, ds[i - 19:i + 1]]).mean(axis=1)
        F["mom12"] = c[ds[i - 21]] / c[ds[i - 252]] - 1
        F["mom6"] = c[ds[i - 21]] / c[ds[i - 126]] - 1
        F["mom1"] = c[ds[i]] / c[ds[i - 21]] - 1
        F["rev5"] = c[ds[i]] / c[ds[i - 5]] - 1
        F["upratio63"] = (w63 > 0).sum(axis=1) / w63.notna().sum(axis=1)
        F["rv63"] = w63.std(axis=1, ddof=1)
        F["size_amt"] = np.log10(amt20.where(amt20 > 0))
        F["hi52"] = c[ds[i]] / c[ds[i - 251:i + 1]].max(axis=1)
        sc = None
        for j, f in enumerate(["mom12", "upratio63", "size_amt"]):
            rk = F[f].rank(pct=True)
            core = rk.notna() if j == 0 else core
            sc = rk if sc is None else sc + rk.fillna(0.5)
        F["mus"] = sc.where(core)
        # 가격을 분모로 쓰지 않는 것: 연간 분자 / 같은 회계연도 말 자산
        opi = self._latest("opi", t8, with_end=True)
        cfo = self._latest("cfo", t8, with_end=True)
        ni = self._latest("ni", t8, with_end=True)
        a_opi = self._at_end("assets", t8, opi["end8"]).where(lambda x: x > 0)
        a_cfo = self._at_end("assets", t8, cfo["end8"]).where(lambda x: x > 0)
        F["roa"] = self._to_sym(opi["val"] / a_opi, idx)
        F["cfo_assets"] = self._to_sym(cfo["val"] / a_cfo, idx)
        same = ni["end8"].reindex(cfo.index) == cfo["end8"]
        F["accr"] = self._to_sym(((ni["val"].reindex(cfo.index) - cfo["val"]) / a_cfo).where(same), idx)
        # 시총이 분모인 것(분할 기준 불일치 — 미해결 한계)
        sh = self._latest("sh_a", t8, None).combine_first(self._latest("sh_b", t8, None))
        mcap = (self._to_sym(sh, idx) * RC.loc[idx, t8]).where(lambda x: x > 0)
        F["bm"] = self._to_sym(self._latest("se", t8), idx) / mcap
        F["ep"] = self._to_sym(ni["val"], idx) / mcap
        F["cfoy"] = self._to_sym(cfo["val"], idx) / mcap
        F["rev_g"] = self._to_sym(self._growth("rev", t8), idx)
        F["ag"] = self._to_sym(self._growth("assets_fy", t8), idx)
        lo = (pd.Timestamp(t8) - pd.Timedelta(days=120)).strftime("%Y%m%d")
        s = self.sue.iloc[np.searchsorted(self.sue_f, lo, "left"):np.searchsorted(self.sue_f, t8, "left")]
        F["sue"] = self._to_sym(s.drop_duplicates("cik", keep="last").set_index("cik")["sue"], idx)
        lo90 = (pd.Timestamp(t8) - pd.Timedelta(days=90)).strftime("%Y%m%d")
        if t8 <= self.ins_max:
            w = self.ins.iloc[np.searchsorted(self.ins_f, lo90, "left"):np.searchsorted(self.ins_f, t8, "left")]
            F["ins_clbuy"] = w.groupby("symbol")["owner_cik"].nunique().reindex(idx).fillna(0)
        else:
            F["ins_clbuy"] = np.nan          # 내부자 자료가 끝난 뒤
        cut = (pd.Timestamp(t8) - pd.Timedelta(days=14)).strftime("%Y%m%d")     # 결제일 + 14일 뒤부터 알 수 있다고 본다(틸트와 같은 지연)
        k = np.searchsorted(self.si_dates, cut, "right") - 1
        F["dtc"] = self.si[self.si_dates[k]].reindex(idx) if k >= 0 else np.nan
        lo20 = ds[i - 20]
        e = self.k8.iloc[np.searchsorted(self.k8_d, lo20, "left"):np.searchsorted(self.k8_d, t8, "left")]
        F["k8_dil"] = pd.Series(1.0, index=e["ticker"].unique()).reindex(idx).fillna(0.0)
        r = self.rc.iloc[np.searchsorted(self.rc_d, lo20, "left"):np.searchsorted(self.rc_d, t8, "left")]
        F["an_net20"] = r.groupby("symbol")["sgn"].sum(min_count=1).reindex(idx)
        F["pt_chg20"] = r.groupby("symbol")["pt_chg"].mean().reindex(idx)
        if live:
            prev = ds[i - 1]                 # v2: 스냅샷은 마감 뒤 수집 → 전 거래일 것만 그날 종가에 쓸 수 있다
            o = self.opt.get(prev)
            if o is not None:
                o = o.reindex(idx)
                F["opt_skew"], F["opt_iv"] = o["skew_iv"], (o["atm_iv_call"] + o["atm_iv_put"]) / 2
                F["opt_pc"] = o["put_oi"] / o["call_oi"].where(o["call_oi"] > 0)
            ep = self.eps.get(prev)
            if ep is not None:
                ep = ep.reindex(idx)
                F["eps_rev30"] = (ep["eps_cur"] - ep["eps_30d"]) / ep["eps_30d"].abs().where(ep["eps_30d"].abs() > 0)
                F["eps_breadth"] = (ep["up30"] - ep["down30"]) / ep["n_analysts"].where(ep["n_analysts"] > 0)
            v = self.vr[self.vr["date"] <= t8].drop_duplicates("symbol", keep="last").set_index("symbol")["market_cap"]
            F["mcap_real"] = np.log10(v.reindex(idx))
            for col in LIVE_ONLY:
                if col not in F:
                    F[col] = np.nan
        n = len(ds)
        for h in HS:
            F[f"fwd{h}"] = (self.Cf.loc[idx, ds[i + h]] / c[ds[i]] - 1) if i + h < n else np.nan
            F[f"fwd{h}n"] = (self.Cf.loc[idx, ds[i + h + 1]] / self.Cf.loc[idx, ds[i + 1]] - 1) if i + h + 1 < n else np.nan   # 다음 날 종가 진입
        F["t"] = t8
        return F


def build(D, W):
    cache = W / "wide_panel_v2.pkl"
    if cache.exists():
        log("패널 캐시 사용", cache, "(DB 가 바뀌었으면 지우고 다시 돌릴 것)")
        return pickle.loads(cache.read_bytes())
    dat = Data(D)
    ds = dat.ds
    hist_i = list(range(252, len(ds) - min(HS), STEP))
    hist = [dat.feats(i, dat.guard(i)) for i in hist_i]
    log("과거 구간 패널", len(hist), "앵커")
    d0 = min(dat.rec)
    live = [dat.feats(i, [s for s in dat.rec[ds[i]] if s in dat.C.index], live=True)
            for i in range(max(dat.pos[d0], 252), len(ds) - min(HS)) if ds[i] in dat.rec]
    log("기록 구간 패널", len(live), "앵커")
    aud = pd.DataFrame([dat.audit_latest(ds[i]) for i in hist_i[::10]]).mean().to_dict()
    out = {"hist": pd.concat(hist).rename_axis("symbol").reset_index(), "live": pd.concat(live).rename_axis("symbol").reset_index(),
           "analyst": analyst_event_time(dat), "audit": {"latest": aud, "sue": dat.sue_audit, "ins_max": dat.ins_max, "db_last": ds[-1]}}
    cache.write_bytes(pickle.dumps(out))
    return out


def analyst_event_time(dat):
    """E4: 등급 상향/하향 → 이벤트일(UTC) 다음 거래일 종가 진입. 비교 = 그날 '다루는 종목'(직전 365일 등급 이벤트 有 · 종가 ≥ $5) 평균."""
    ds, C, RC, Cf = dat.ds, dat.C, dat.RC, dat.Cf
    rc = dat.rc[dat.rc["sgn"].notna() & (dat.rc["d8"] >= ds[0])]
    rc = rc.assign(k=np.searchsorted(ds, rc["d8"].to_numpy(), "right"))        # 이벤트일보다 뒤인 첫 거래일
    rows = []
    for k, g in rc.groupby("k"):
        if k < 252 or k + 20 >= len(ds):
            continue
        lo = (pd.Timestamp(ds[k]) - pd.Timedelta(days=365)).strftime("%Y%m%d")
        cov = dat.rc.iloc[np.searchsorted(dat.rc_d, lo, "left"):np.searchsorted(dat.rc_d, ds[k], "left")]["symbol"].unique()
        cov = [s for s in cov if RC.at[s, ds[k]] >= 5]
        rec = {"t": ds[k]}
        for h in (5, 20):
            f = Cf.loc[cov, ds[k + h]] / C.loc[cov, ds[k]] - 1
            for name, sgn in (("up", 1), ("down", -1)):
                syms = [s for s in g[g["sgn"] == sgn]["symbol"].unique() if s in f.index]
                m = f.reindex(syms).dropna()
                rec[f"{name}{h}"] = m.mean() - f.mean() if len(m) else np.nan
                rec[f"n_{name}"] = len(m)
        rows.append(rec)
    return pd.DataFrame(rows)


def per_anchor(P, feats, hs, min_n=30):
    """앵커별 순위 IC 와, 그 특징 상위/하위 50 의 초과수익(비교 = 그 특징 값이 있는 종목 평균). 원 수익(hi, lo)과 윈저화(hi_w, lo_w).
    미래 수익이 없는 종목도 뽑힐 수 있게 순위는 특징 값만으로 매기고, 수익 결측 건수를 따로 센다."""
    out = {}
    for t, g in P.groupby("t"):
        for h in hs:
            y = g[f"fwd{h}"]
            if y.notna().sum() < min_n:
                continue
            yw = wins(y)
            for f in feats:
                x = g[f]
                have = x.notna()
                m = have & y.notna()
                if m.sum() < min_n or x[m].nunique() < 2:
                    continue
                ic = float(np.corrcoef(x[m].rank(), y[m].rank())[0, 1])
                o = x[have].sort_values().index
                big = have.sum() >= 4 * TOP_N
                top, bot = o[-TOP_N:], o[:TOP_N]
                rec = (t, ic, y[top].mean() - y[have].mean() if big else np.nan, y[bot].mean() - y[have].mean() if big else np.nan,
                       yw[top].mean() - yw[have].mean() if big else np.nan, yw[bot].mean() - yw[have].mean() if big else np.nan,
                       int(have.sum()), int(y[top].isna().sum() + y[bot].isna().sum()) if big else 0)
                out.setdefault((f, h), []).append(rec)
    return {k: pd.DataFrame(v, columns=["t", "ic", "hi", "lo", "hi_w", "lo_w", "n", "n_nofwd"]) for k, v in out.items()}


def table(res, feats, hs, step, rng, title, ntest):
    print(f"\n{title}")
    print(f"{'특징':<12}" + "".join(f"{'IC h' + str(h):>24}" for h in hs) + f"{'상위50 h20 원/윈저':>20}{'하위50 h20 원/윈저':>20}{'상위50 h60 윈저':>15}{'앵커':>5}{'종목':>6}")
    rows = []
    for f in feats:
        line, rec = f"{f:<12}", {"feature": f}
        for h in hs:
            r = res.get((f, h))
            if r is None or len(r) < 8:
                line += f"{'—':>24}"
                continue
            m = r["ic"].mean()
            lo, hi = boot_ci(r["ic"], h / step, rng)
            bl, bh = boot_ci(r["ic"], h / step, rng, alpha=0.05 / ntest, nboot=NBOOT_BONF)
            star = "**" if (bl > 0 or bh < 0) else ("* " if (lo > 0 or hi < 0) else "  ")
            line += f"   {m:>+6.3f} [{lo:>+5.3f},{hi:>+5.3f}]{star}"
            rec.update({f"ic{h}": m, f"ic{h}_lo": lo, f"ic{h}_hi": hi, f"ic{h}_bonf_lo": bl, f"ic{h}_bonf_hi": bh})
        r20, r60 = res.get((f, 20)), res.get((f, 60))
        if r20 is not None and r20["hi"].notna().sum() >= 8:
            line += f"{r20['hi'].mean() * 100:>+11.2f}/{r20['hi_w'].mean() * 100:>+6.2f} {r20['lo'].mean() * 100:>+11.2f}/{r20['lo_w'].mean() * 100:>+6.2f} "
            rec.update({"hi20": r20["hi"].mean(), "hi20_w": r20["hi_w"].mean(), "lo20": r20["lo"].mean(), "lo20_w": r20["lo_w"].mean(), "n_nofwd": int(r20["n_nofwd"].sum())})
        else:
            line += f"{'—':>19} {'—':>19} "
        if r60 is not None and r60["hi_w"].notna().sum() >= 8:
            line += f"{r60['hi_w'].mean() * 100:>+13.2f} "
            rec["hi60_w"] = r60["hi_w"].mean()
        else:
            line += f"{'—':>14}"
        line += f"{len(r20) if r20 is not None else 0:>5}{(r20['n'].mean() if r20 is not None else 0):>6.0f}"
        rows.append(rec)
        print(line)
    return pd.DataFrame(rows)


def shape(P, col, rng, block, label, hcol="fwd20", store=None):
    """앵커별로 col 5분위(1 = 가장 낮음)의 초과수익(비교 = col 값이 있는 종목 평균). 윈저화 5분위 + 원 수익의 상위 N·하위 20% 빼기 + 최상 − 가운데."""
    rows = []
    for t, g in P.groupby("t"):
        g = g[g[col].notna()]
        y = g[hcol]
        if y.notna().sum() < 500:
            continue
        yw = wins(y)
        q = pd.qcut(g[col].rank(method="first"), 5, labels=False)
        o = g[col].sort_values().index
        rec = {f"q{k + 1}": yw[q == k].mean() - yw.mean() for k in range(5)}
        rec.update({"q5_q3": yw[q == 4].mean() - yw[q == 2].mean(), "q5_q3_raw": y[q == 4].mean() - y[q == 2].mean(),
                    "top50": y[o[-50:]].mean() - y.mean(), "top200": y[o[-200:]].mean() - y.mean(), "top500": y[o[-500:]].mean() - y.mean(),
                    "ex_q1": y[q >= 1].mean() - y.mean(), "ex_q1_w": yw[q >= 1].mean() - yw.mean()})
        rows.append(rec)
    T = pd.DataFrame(rows)
    if len(T) < 8:
        return
    out, rec = f"  {label:<24}", {"label": label, "h": hcol, "anchors": len(T)}
    for c in ["q1", "q2", "q3", "q4", "q5"]:
        lo, hi = boot_ci(T[c], block, rng)
        out += f"{T[c].mean() * 100:>+6.2f}{'*' if (lo > 0 or hi < 0) else ' '}"
        rec.update({c: T[c].mean(), c + "_lo": lo, c + "_hi": hi})
    for c in ["q5_q3", "q5_q3_raw", "top50", "top200", "top500", "ex_q1", "ex_q1_w"]:
        lo, hi = boot_ci(T[c], block, rng)
        out += f" {T[c].mean() * 100:>+6.2f}[{lo * 100:>+5.2f},{hi * 100:>+5.2f}]"
        rec.update({c: T[c].mean(), c + "_lo": lo, c + "_hi": hi})
    print(out)
    if store is not None:
        store.append(rec)


SHAPE_HDR = (f"  {'(5분위는 윈저화)':<24}" + "".join(f"{c:>7}" for c in ["최하1", "2", "3", "4", "최상5"])
             + "".join(f"{c:>21}" for c in ["최상−가운데(윈저)", "최상−가운데(원)", "상위50(원)", "상위200(원)", "상위500(원)", "하위20%빼기(원)", "하위20%빼기(윈저)"]))


def composite(H, L, rng):
    feats = [f for f in PRICE + FUND + EVENT if f != "mus"]         # mus 는 mom12·upratio63·size_amt 의 합이라 뺀다
    ts = sorted(H["t"].unique())
    R = H.copy()
    R[feats] = R.groupby("t")[feats].rank(pct=True) - 0.5
    R["y"] = R.groupby("t")["fwd20"].rank(pct=True) - 0.5
    ic = {}
    for t, g in R.groupby("t"):
        row = {}
        for f in feats:
            m = g[f].notna() & g["y"].notna()
            row[f] = np.corrcoef(g[f][m], g["y"][m])[0, 1] if m.sum() > 30 and g[f][m].std() > 0 else np.nan
        ic[t] = row
    IC = pd.DataFrame(ic).T.reindex(ts)
    X = R[feats].fillna(0.0)
    res, model, wts, keep_h, keep_l = [], None, None, [], []
    from sklearn.ensemble import HistGradientBoostingRegressor

    def gbm(train_ts):
        tr = R[R["t"].isin(train_ts) & R["y"].notna()]
        return HistGradientBoostingRegressor(max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=200, random_state=SEED).fit(tr[feats], tr["y"])

    for k, t in enumerate(ts):
        train_ts = ts[:max(0, k - 20 // STEP)]            # h20 수익이 다 실현된 앵커만
        if len(train_ts) < MIN_TRAIN:
            continue
        g = R[R["t"] == t]
        if g["fwd20"].notna().sum() < 4 * TOP_N:
            continue
        w = IC.loc[train_ts].mean()
        if model is None or (k - MIN_TRAIN) % RETRAIN == 0:
            model = gbm(train_ts)
        u, un = g["fwd20"].mean(), g["fwd20n"].mean()
        icw = (X.loc[g.index] * w.fillna(0)).sum(axis=1)
        rec = {"t": t}
        for name, score in (("icw", icw), ("gbm", pd.Series(model.predict(g[feats]), index=g.index)), ("mus", g["mus"])):
            top = score.dropna().sort_values().index[-TOP_N:]
            rec[name], rec[name + "_n"] = g.loc[top, "fwd20"].mean() - u, g.loc[top, "fwd20n"].mean() - un
        keep_h.append(pd.DataFrame({"t": t, "score": icw, "fwd20": g["fwd20"], "fwd60": g["fwd60"]}))
        res.append(rec)
        wts = w
    T = pd.DataFrame(res)
    print(f"\nE3 합쳐서 고르기 — 전진 검증(앞 앵커로만 학습), 과거 구간 앵커 {len(T)}개 {T.t.iloc[0]}→{T.t.iloc[-1]} · 상위 50 의 h20 초과수익 %p(원 수익)")
    for name, lab in (("icw", "IC 가중 합"), ("gbm", "부스팅 모형"), ("mus", "기존 us_mus_v0 식")):
        lo, hi = boot_ci(T[name], 4, rng)
        ln, hn = boot_ci(T[name + "_n"], 4, rng)
        yr = T.groupby(T["t"].str[:4])[name].mean()
        print(f"  {lab:<14} {T[name].mean() * 100:>+6.2f} [{lo * 100:>+6.2f},{hi * 100:>+6.2f}] · 다음 날 진입 {T[name + '_n'].mean() * 100:>+6.2f} [{ln * 100:>+6.2f},{hn * 100:>+6.2f}]"
              f" · 적중 {(T[name] > 0).mean():.0%} · " + " ".join(f"{y} {v * 100:+.2f}" for y, v in yr.items()))
    for name, lab in (("icw", "IC 가중 합"), ("gbm", "부스팅 모형")):
        d = T[name] - T["mus"]
        lo, hi = boot_ci(d, 4, rng)
        print(f"  {lab} − 기존 식 = {d.mean() * 100:+.2f}%p [{lo * 100:+.2f},{hi * 100:+.2f}]")
    print("  마지막 시점의 IC 가중치(절댓값 큰 순): " + " · ".join(f"{f} {v:+.3f}" for f, v in wts.reindex(wts.abs().sort_values(ascending=False).index).head(8).items()))

    cut = sorted(L["t"].unique())[0]
    train_ts = [t for t in ts if t < cut][:-(20 // STEP)]
    w, m2 = IC.loc[train_ts].mean(), gbm(train_ts)
    LR = L.copy()
    LR[feats] = LR.groupby("t")[feats].rank(pct=True) - 0.5
    rows = []
    for t, g in LR.groupby("t"):
        if g["fwd20"].notna().sum() < 4 * TOP_N:
            continue
        u = g["fwd20"].mean()
        icw = (g[feats].fillna(0) * w.fillna(0)).sum(axis=1)
        rec = {"t": t}
        for name, score in (("icw", icw), ("gbm", pd.Series(m2.predict(g[feats]), index=g.index)), ("mus", g["mus"])):
            rec[name] = g.loc[score.dropna().sort_values().index[-TOP_N:], "fwd20"].mean() - u
        keep_l.append(pd.DataFrame({"t": t, "score": icw, "fwd20": g["fwd20"], "fwd60": g["fwd60"]}))
        rows.append(rec)
    T2 = pd.DataFrame(rows)
    print(f"  기록 구간에 적용(학습은 {train_ts[0]}~{train_ts[-1]} 과거 구간만) — 매일 앵커 {len(T2)}개 {T2.t.iloc[0]}→{T2.t.iloc[-1]}, 상위 50 h20 초과 %p:")
    for name, lab in (("icw", "IC 가중 합"), ("gbm", "부스팅 모형"), ("mus", "기존 us_mus_v0 식")):
        lo, hi = boot_ci(T2[name], 20, rng)
        print(f"    {lab:<14} {T2[name].mean() * 100:>+6.2f} [{lo * 100:>+6.2f},{hi * 100:>+6.2f}] · 양(+)인 날 {(T2[name] > 0).mean():.0%}")
    T.to_csv(HERE / "us_wide_scan_composite_20261128.csv", index=False, float_format="%.5f")
    return pd.concat(keep_h), pd.concat(keep_l)


def fixed_designs(P, rng, block_of, label):
    """E6: 정의를 못 박은 두 설계안. 다음 날 종가 진입, 원 수익.
    H2f = roa(연간 영업이익/같은 연말 자산) 상위 200 − roa 값이 있는 종목 평균.  H1s = H1S 네 특징이 모두 있는 종목에서 동일가중 평균순위 하위 20% 를 뺀 나머지 − 빼기 전."""
    R = P.copy()
    rk = R.groupby("t")[H1S].rank(pct=True)
    rk["rv63"] = 1 - rk["rv63"]
    R["h1s"] = rk.mean(axis=1).where(R[H1S].notna().all(axis=1))
    rows = []
    for t, g in R.groupby("t"):
        rec = {"t": t}
        for h in (20, 60):
            y = g[f"fwd{h}n"]
            a = g[g["roa"].notna()]
            if y.reindex(a.index).notna().sum() >= 800:
                top = a["roa"].sort_values().index[-200:]
                rec[f"h2f_{h}"] = y[top].mean() - y[a.index].mean()
                rec[f"h2f_u_{h}"] = y[a.index].mean() - y.mean()            # roa 값이 있는 종목 − 전체(자료 유무 효과)
            b = g[g["h1s"].notna()]
            if y.reindex(b.index).notna().sum() >= 800:
                q = pd.qcut(b["h1s"].rank(method="first"), 5, labels=False)
                rec[f"h1s_{h}"] = y[b.index][q >= 1].mean() - y[b.index].mean()
                rec[f"h1s_top_{h}"] = y[b.index][q == 4].mean() - y[b.index][q == 2].mean()   # 최상 − 가운데(위쪽에도 정보가 있나)
                rec["n_h1s"] = len(b)
        rows.append(rec)
    T = pd.DataFrame(rows)
    print(f"  [{label}] 앵커 {len(T)}개")
    for c, lab in (("h2f_20", "H2f 영업이익/자산 상위 200, 20일"), ("h2f_60", "H2f 상위 200, 60일"), ("h2f_u_20", "  (참고) roa 값 있는 종목 − 전체, 20일"),
                   ("h1s_20", "H1s 하위 20% 빼기, 20일"), ("h1s_60", "H1s 하위 20% 빼기, 60일"), ("h1s_top_20", "  H1s 최상 − 가운데 5분위, 20일"), ("h1s_top_60", "  H1s 최상 − 가운데 5분위, 60일")):
        if c not in T or T[c].notna().sum() < 8:
            print(f"    {lab:<36} — (앵커 부족)")
            continue
        h = 60 if c.endswith("60") else 20
        lo, hi = boot_ci(T[c], block_of(h), rng)
        print(f"    {lab:<36} {T[c].mean() * 100:>+6.2f}%p [{lo * 100:>+6.2f},{hi * 100:>+6.2f}] · 양(+) {(T[c].dropna() > 0).mean():.0%} · 앵커 {int(T[c].notna().sum())}")
    return T


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--work-dir", required=True)
    a = ap.parse_args()
    P = build(Path(a.data_dir), Path(a.work_dir))
    H, L, A, AU = P["hist"], P["live"], P["analyst"], P["audit"]
    rng = np.random.default_rng(SEED)
    print(f"\nAUDIT — DB 최신일 {AU['db_last']} · 내부자 공시 최신 {AU['ins_max']}")
    print("  v1 '최신 재무값'이 v2(가장 최근 회계기간)와 다른 회사 비율: " + " · ".join(f"{k} {v:.1%}" for k, v in AU["latest"].items()))
    s = AU["sue"]
    print(f"  SUE {s['rows']:,}개 중: 재료가 자기 공시보다 늦게 나온 행 {s['late_inputs']:.2%} · 표준편차 재료가 바뀐 행 {s['sd_changed']:.2%} · 재료 부족으로 빠진 행 {s['dropped']:,}")
    f_hist = PRICE + FUND + EVENT
    f_live = f_hist + LIVE_ONLY
    nt = len(f_hist) * len(HS)
    r1 = per_anchor(H, f_hist, HS)
    t1 = table(r1, f_hist, HS, STEP, rng, f"E1 과거 구간 — 주간 앵커 {H.t.nunique()}개 {H.t.min()}→{H.t.max()} · 순위 IC [95% CI] (** = Bonferroni {nt}, 재표본 {NBOOT_BONF:,}) · 상·하위 50 초과 %p", nt)
    t1.to_csv(HERE / "us_wide_scan_hist_20261128.csv", index=False, encoding="utf-8-sig", float_format="%.5f")
    print("  상·하위 50 중 h20 수익이 없던 건수(전 앵커 합): " + str({f: int(r1[(f, 20)]["n_nofwd"].sum()) for f in f_hist if (f, 20) in r1 and r1[(f, 20)]["n_nofwd"].sum() > 0}))
    yr = {f: r1[(f, 20)].groupby(r1[(f, 20)]["t"].str[:4])["ic"].mean() for f in f_hist if (f, 20) in r1}
    print("  연도별 IC(h20): " + " | ".join(f"{f} " + "/".join(f"{v:+.3f}" for v in s.values) for f, s in yr.items()))
    r2 = per_anchor(L, f_live, HS)
    t2 = table(r2, f_live, HS, 1, rng, f"E2 실제 기록 구간 — 매일 앵커 {L.t.nunique()}개 {L.t.min()}→{L.t.max()} · 유니버스 = 그날 기록 종목 (한 국면, 겹치는 창)", len(f_live) * len(HS))
    t2.to_csv(HERE / "us_wide_scan_live_20261128.csv", index=False, encoding="utf-8-sig", float_format="%.5f")
    SH, SL = composite(H, L, rng)
    store = []
    print("\nE5 예측력이 어느 쪽에 있나 — h20 초과수익 %p [95% CI], 비교 = 그 기준 값이 있는 종목 평균")
    print("[과거 구간, 주간 앵커]")
    print(SHAPE_HDR)
    for c in ["mus", "hi52", "upratio63", "rv63", "size_amt", "roa", "cfo_assets", "ep", "cfoy", "bm", "sue"]:
        shape(H, c, rng, 4, c, store=store)
    shape(SH, "score", rng, 4, "IC 가중 합(전진 검증)", store=store)
    shape(SH, "score", rng, 12, "IC 가중 합 · 60일", hcol="fwd60", store=store)
    print("[실제 기록 구간, 매일 앵커 — 한 국면]")
    print(SHAPE_HDR)
    for c in ["mus", "hi52", "upratio63", "rv63", "size_amt", "mcap_real", "roa", "cfo_assets", "ep", "cfoy", "bm", "sue"]:
        shape(L, c, rng, 20, "live:" + c, store=store)
    shape(SL, "score", rng, 20, "live:IC 가중 합(과거 학습)", store=store)
    pd.DataFrame(store).to_csv(HERE / "us_wide_scan_shape_20261128.csv", index=False, encoding="utf-8-sig", float_format="%.5f")
    print("\nE6 정의를 못 박은 두 설계안 — 다음 날 종가 진입, 원 수익 (같은 자료에서 본 모습이지 검증이 아니다)")
    fixed_designs(H, rng, lambda h: h / STEP, "과거 구간, 주간 앵커")
    fixed_designs(L, rng, lambda h: h, "실제 기록 구간, 매일 앵커")
    print(f"\nE4 애널리스트 직후 반응 — 이벤트 다음 거래일 종가 진입, '다루는 종목' 평균 대비 초과 %p · 거래일 {len(A)}개 {A.t.min()}→{A.t.max()}")
    for name, lab in (("up", "등급 상향"), ("down", "등급 하향")):
        for h in (5, 20):
            x = A[f"{name}{h}"]
            lo, hi = boot_ci(x, h, rng)
            print(f"  {lab} h{h}: {x.mean() * 100:+.2f} [{lo * 100:+.2f},{hi * 100:+.2f}] (하루 평균 {A['n_' + name].mean():.1f}종목)")
    d, d5 = A["up20"] - A["down20"], A["up5"] - A["down5"]
    lo, hi = boot_ci(d, 20, rng)
    l5, h5 = boot_ci(d5, 5, rng)
    print(f"  상향 − 하향: h5 {d5.mean() * 100:+.2f} [{l5 * 100:+.2f},{h5 * 100:+.2f}] · h20 {d.mean() * 100:+.2f} [{lo * 100:+.2f},{hi * 100:+.2f}]")


if __name__ == "__main__":
    main()
