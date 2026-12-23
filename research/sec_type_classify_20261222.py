"""
sec_type_classify_20261222.py — 이슈 #16 B: 증권 종류 분류표 초안 + '보통주만' 대조군의 편향 크기 (읽기 전용 · 네트워크 0 · 코드·DB 무수정)

분류(증권명·심볼만으로 — 거래소 상장 목록에 종류 열이 없다). 위에서부터 먼저 걸리는 규칙이 이긴다:
  1 우선주        : 심볼에 `$` · 이름에 PREFERRED / PREFERENCE / PFD · "Depositary Shares … representing 1/N interest"(우선주 예탁 지분)
  2 기타-채권     : NOTES · DEBENTURES · BONDS · "due 20xx" · "N.NN% …"
  3 기타-펀드     : FUND · CLOSED END · 이름이 "… Trust"이고 펀드 꼴(Income / Municipal / Opportunit / Total Return / Dividend / Credit / Equity … Trust)
  4 ADR           : AMERICAN DEPOSITARY(-ORY) · ADS · ADR · Depositary Shares / Receipts(1 에 안 걸린 것)
  5 MLP·파트너십  : L.P. / LP / LIMITED PARTNER / PARTNERS 와 UNITS · "Common Units" · "Limited Partner Interests"
  6 신탁 지분     : UNITS OF BENEFICIAL INTEREST · TRUST UNITS · ROYALTY TRUST · BENEFICIAL UNIT · "… Trust" + Units
  7 보통주        : COMMON STOCK / COMMON SHARES / ORDINARY SHARES / CLASS X … / SUBORDINATE VOTING / SHARES OF BENEFICIAL INTEREST(리츠) / CAPITAL STOCK …
  (어디에도 안 걸리는 이름 = 회사명만 있는 것(V · T · TSM …)은 보통주로 두고 bare 표시)
보조 표시(분류를 바꾸지 않고 붙인다): spac(인수 목적 회사 꼴) · reit_sbi(리츠의 'Shares of Beneficial Interest') · foreign_ord(ADR 아닌 외국 보통주 꼴: N.V. / plc / S.A. / Ltd … Ordinary).
경계 사례 = 두 종류 이상의 규칙에 걸리거나(우선순위로 갈린 것) 어디에도 안 걸린 것 — 거래대금 순 상위 30.

편향 측정: us_mus_v0 가 점수를 매긴 날(가드를 통과한 유니버스)마다 '전체 동일가중 평균'과 '보통주만 동일가중 평균'의 이후 20거래일 수익 차이.
  종류는 '지금 이름'으로 붙인 것이다(과거 시점 분류가 아님 — 이름이 바뀐 종목은 마지막으로 본 이름).

사용:  python research/sec_type_classify_20261222.py --data <DB 폴더> [--csv research/sec_type_classify_20261222.csv] [--edge research/sec_type_edge30_20261222.csv]
"""
import argparse
import csv
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from us_ohlcv_collector import name_excluded  # noqa: E402  수집 대상 판정은 수집기와 같은 함수

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

H = 20
BLOCK = 20
NBOOT = 5000
SEED = 20261222
JUMP = 3.0

RE_FRAC = re.compile(r"\bREPRESENTING (A |AN )?(1/\d+|ONE[- ]\w+TH)\w*( FRACTIONAL)? (INTEREST|OWNERSHIP)|\bINTEREST IN A SHARE\b")
R = {
    "pref": re.compile(r"\b(PREFERRED|PREFERENCE|PFD)\b"),
    "debt": re.compile(r"\b(NOTES?|DEBENTURES?|ETNS?)\b|\bDUE (\d{1,2}/\d{1,2}/)?20\d\d\b"),
    "fund": re.compile(r"\bFUNDS?\b|\bCLOSED[- ]END\b|\b(INCOME|MUNICIPAL|MUNI|BOND|OPPORTUNIT\w+|TOTAL RETURN|DIVIDEND|CREDIT|EQUITY|STRATEGIC|GLOBAL|HIGH YIELD|TERM)\b[^,]* TRUST\b(?!,? INC)"),
    "adr": re.compile(r"\bAMERICAN DEPOSIT[AO]RY\b|\bADSS?\b|\bADRS?\b|\bDEPOSIT[AO]RY (SHARES?|RECEIPTS?)\b"),
    "mlp": re.compile(r"\bCOMMON UNITS?\b|\bLIMITED PARTNER(SHIP)? (INTERESTS?|UNITS?)\b|\bREPRESENTING LIMITED PARTNER|\bUNITS? REPRESENTING\b.*\bPARTNER|\b(L\.P\.|LP|PARTNERS)\b.*\bUNITS?\b|\bL\.?P\.? UNITS?\b"),
    "trust": re.compile(r"\bUNITS? OF BENEFICIAL INTEREST\b|\bTRUST UNITS?\b|\bROYALTY TRUST\b|\bBENEFICIAL UNIT\b|\bTRUST\b.*\bUNITS?\b"),
    "common": re.compile(r"\bCOMMON (STOCK|SHARES?)\b|\bORDINARY SHARES?\b|\bCLASS [A-Z]\b|\bSUBORDINATE VOTING\b|\bSHARES OF BENEFICIAL INTEREST\b"
                         r"|\bCAPITAL STOCK\b|\bCOMMON\b|\bVOTING SHARES\b|\bREGISTERED SHARES?\b|\bSHARES\b|\bSTOCK\b"),
}
ORDER = ["pref", "debt", "fund", "adr", "mlp", "trust", "common"]
KO = {"pref": "우선주", "debt": "기타-채권", "fund": "기타-펀드", "adr": "ADR", "mlp": "MLP·파트너십", "trust": "신탁 지분", "common": "보통주"}
RE_SPAC = re.compile(r"\bACQUISITION (CORP|CORPORATION|COMPANY|CO|HOLDINGS?)\b|\bSPAC\b|\bBLANK CHECK\b|\bMERGER CORP\b")
RE_SBI = re.compile(r"\bSHARES OF BENEFICIAL INTEREST\b")
RE_BDC = re.compile(r"\b(CORP|CORPORATION|CAPITAL|LENDING|FINANCE|INVESTMENT)\b")
RE_FOREIGN = re.compile(r"\bORDINARY SHARES?\b")
EDGE_FLAGS = ("pref_adr", "bdc", "reit_sbi", "trust_common", "pfd_word", "fund_trust")


def classify(symbol, name):
    """→ (종류 키, 걸린 규칙들, 보조 표시들, 경계 사례 여부). 위에서부터 먼저 걸리는 규칙이 이긴다. 예외 둘:
    ① 우선주 꼴과 ADR 꼴이 같이 걸리고 `$` 심볼도 '1/N 지분' 꼴도 아니면 ADR(우선주를 기초로 한 ADR — ITUB · PBR.A: 그 회사의 주된 상장 지분).
    ② 어느 규칙에도 안 걸리는 이름(종류 표기 없이 회사명만 — V · T · TSM)은 보통주로 두고 bare 표시."""
    n = (name or "").upper()
    hits = [k for k in ORDER if R[k].search(n)]
    frac = bool(RE_FRAC.search(n))
    flags = []
    if ("$" in symbol or frac) and "pref" not in hits:
        hits.insert(0, "pref")
    if not hits:
        hits, flags = ["common"], ["bare"]
    cls = hits[0]
    if cls == "pref" and "$" not in symbol and not frac and re.search(r"\bAMERICAN DEPOSIT[AO]RY\b|\bADSS?\b|\bADRS?\b", n):
        cls = "adr"
        flags.append("pref_adr")
    if cls == "pref" and "$" not in symbol and not frac and re.search(r"\bPFD\b", n) and "ORDINARY" in n:
        flags.append("pfd_word")
    if cls == "fund":
        if re.search(r"\bCLOSED[- ]END\b", n) and RE_BDC.search(n) and not re.search(r"\bFUND\b.*\bFUND\b", n):
            flags.append("bdc")
        if not re.search(r"\bFUNDS?\b|\bCLOSED[- ]END\b", n):
            flags.append("fund_trust")
    if cls == "trust" and re.search(r"\bCOMMON STOCK\b", n):
        flags.append("trust_common")
    if RE_SPAC.search(n):
        flags.append("spac")
    if RE_SBI.search(n) and cls == "common":
        flags.append("reit_sbi")
    if RE_FOREIGN.search(n) and cls == "common":
        flags.append("foreign_ord")
    real = [h for h in hits if h != "common"]            # 보통주 꼴은 거의 모든 이름에 걸리므로 '겹침'으로 세지 않는다
    pref_trivial = cls == "pref" and set(real) <= {"pref", "debt", "adr"} and ("$" in symbol or frac)   # 우선주 이름의 'Depositary'·'%'·'Notes' 는 흔한 꼴
    edge = (len(real) >= 2 and not pref_trivial) or any(f in flags for f in EDGE_FLAGS)
    return cls, hits, flags, edge


def ysym(s):
    return s.replace(".", "-").replace("$", "-P")


def ro(p):
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


def boot_block(x, rng):
    x = np.asarray(x, float)
    n = len(x)
    if n < BLOCK * 2:
        return (np.nan, np.nan)
    k = int(np.ceil(n / BLOCK))
    st = rng.integers(0, n, size=(NBOOT, k))
    idx = (st[:, :, None] + np.arange(BLOCK)[None, None, :]) % n
    m = x[idx.reshape(NBOOT, -1)[:, :n]].mean(axis=1)
    return tuple(np.percentile(m, [2.5, 97.5]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--csv", default="")
    ap.add_argument("--edge", default="")
    a = ap.parse_args()
    seed, px = ro(Path(a.data) / "us_seed.db"), ro(Path(a.data) / "us_ohlcv.db")

    last = seed.execute("SELECT MAX(date) FROM listing_daily").fetchone()[0]
    rows = seed.execute("SELECT symbol, name, exchange FROM listing_daily WHERE date=? AND (etf IS NULL OR etf!='Y')", (last,)).fetchall()
    uni = [(s, n, e) for s, n, e in rows if s.isascii() and not name_excluded(n)]
    print(f"상장 목록 최신일 {last} · 비ETF {len(rows):,} · 수집 대상(수집기와 같은 필터) {len(uni):,}")

    # 거래대금(마지막 20거래일 평균) — 경계 사례 순위·가드 근사에 쓴다
    d20 = [d for (d,) in px.execute("SELECT DISTINCT date FROM daily_ohlcv ORDER BY date DESC LIMIT 20")]
    amt = dict(px.execute(f"SELECT symbol, AVG(close*volume) FROM daily_ohlcv WHERE date IN ({','.join('?' * 20)}) GROUP BY symbol", d20).fetchall())
    cl = dict(px.execute("SELECT symbol, close FROM daily_ohlcv WHERE date=?", (d20[0],)).fetchall())

    out = []
    for s, n, e in uni:
        cls, hits, flags, edge = classify(s, n)
        y = ysym(s)
        out.append(dict(symbol=s, ysym=y, cls=KO[cls], hits="|".join(hits), flags="|".join(flags), edge=int(edge), exchange=e,
                        amt_musd=round((amt.get(y) or 0) / 1e6, 2), close=cl.get(y), name=n))
    df = pd.DataFrame(out)
    cnt = df["cls"].value_counts()
    print("\n[1] 수집 대상 분류: " + " · ".join(f"{k} {v:,}({v / len(df):.1%})" for k, v in cnt.items()))
    print("    보조 표시: " + " · ".join(f"{k} {int(df['flags'].str.contains(k).sum())}" for k in ("spac", "reit_sbi", "foreign_ord")))
    liq = df[(df["amt_musd"] >= 1) & (df["close"].fillna(0) >= 5)]
    print(f"    그중 마지막 20거래일 거래대금 $1M · 종가 $5 이상 {len(liq):,}: "
          + " · ".join(f"{k} {v:,}({v / len(liq):.1%})" for k, v in liq["cls"].value_counts().items()))
    print(f"    경계 사례(둘 이상 규칙에 걸려 우선순위로 갈렸거나 예외 표시가 붙은 것) {int(df['edge'].sum())} · 이름에 종류 표기가 없어 보통주로 둔 것(bare) {int(df['flags'].str.contains('bare').sum())}")
    print("    예외 표시: " + " · ".join(f"{k} {int(df['flags'].str.contains(k).sum())}" for k in EDGE_FLAGS))
    hitpairs = Counter(h for h in df[df["edge"] == 1]["hits"])
    print("    겹침 꼴: " + " · ".join(f"{k or '(없음)'} {v}" for k, v in hitpairs.most_common(12)))
    edge = df[df["edge"] == 1].sort_values("amt_musd", ascending=False).head(30)
    print("\n[2] 경계 사례 상위 30(거래대금 순, $M/일):")
    for r in edge.itertuples():
        print(f"    {r.symbol:<8}{r.amt_musd:>9.1f}  → {r.cls:<10} [{r.hits}; {r.flags}] {r.name[:95]}")
    for label, key in (("신탁 지분", KO["trust"]), ("MLP·파트너십", KO["mlp"]), ("기타-펀드", KO["fund"]), ("기타-채권", KO["debt"]), ("ADR", KO["adr"]), ("우선주", KO["pref"])):
        sub = df[df["cls"] == key].sort_values("amt_musd", ascending=False)
        print(f"\n    {label} {len(sub)} — 거래대금 상위: " + " | ".join(f"{r.symbol}: {r.name[:48]}" for r in sub.head(8).itertuples()))
    for k in ("bare", "spac", "reit_sbi", "bdc", "pref_adr", "fund_trust"):
        sub = df[df["flags"].str.contains(k)].sort_values("amt_musd", ascending=False)
        print(f"    표시 {k} {len(sub)} — " + " | ".join(f"{r.symbol}: {r.name[:44]}" for r in sub.head(6).itertuples()))

    # ── 편향: 가드 유니버스(us_mus_v0 가 점수를 매긴 종목) 안에서 ──
    names = {}
    for s, n in seed.execute("SELECT symbol, name FROM listing_daily ORDER BY date"):
        names[ysym(s)] = (s, n)
    sc = pd.read_sql("SELECT date, symbol, rank FROM score_daily WHERE model='us_mus_v0'", px)
    sc["cls"] = [KO[classify(*names[s])[0]] if s in names else "이름 없음" for s in sc["symbol"]]
    sc["spac"] = [("spac" in classify(*names[s])[2]) if s in names else False for s in sc["symbol"]]
    dates = sorted(sc["date"].unique())
    comp = sc.groupby("date")["cls"].value_counts(normalize=True).unstack(fill_value=0).mean()
    print(f"\n[3] 가드 유니버스(us_mus_v0 점수 대상) {dates[0]}~{dates[-1]} {len(dates)}일 · 하루 평균 {len(sc) / len(dates):,.0f}종목")
    print("    종류 비중(일 평균): " + " · ".join(f"{k} {v:.1%}" for k, v in comp.sort_values(ascending=False).items()))
    for topn in (50, 200):
        t = sc[sc["rank"] <= topn]
        c = t.groupby("date")["cls"].value_counts(normalize=True).unstack(fill_value=0).mean()
        print(f"    순위 {topn} 안 종류 비중(일 평균): " + " · ".join(f"{k} {v:.1%}" for k, v in c.sort_values(ascending=False).items())
              + f" · 인수 목적 회사 꼴 {t.groupby('date')['spac'].mean().mean():.1%}")

    pr = pd.read_sql(f"SELECT symbol, date, adj_close FROM daily_ohlcv WHERE date >= '{dates[0]}'", px)
    from us_calendar import index_dates_for, trading_dates   # 휴장일 잔행(2026-09-07 노동절 1행)을 거래일로 세지 않게 수집기와 같은 판정
    td, _ = trading_dates(px, index_dates=index_dates_for(Path(a.data) / "us_ohlcv.db"))
    adj = pr.pivot(index="date", columns="symbol", values="adj_close").sort_index()
    print(f"    거래일이 아닌 날의 행(휴장일 잔행) 제외: {[d for d in adj.index if d not in set(td)]}")
    adj = adj[adj.index.isin(set(td))].ffill()
    ad = list(adj.index)
    rec, per_cls = [], []
    for d in dates:
        if d not in ad:
            continue
        i = ad.index(d)
        if i + 1 + H >= len(ad):
            continue
        seg = adj.iloc[i + 1: i + 2 + H]
        r = seg.iloc[-1] / seg.iloc[0] - 1
        step = seg / seg.shift(1)
        r[((step > JUMP) | (step < 1 / JUMP)).any()] = np.nan
        g = sc[sc["date"] == d].set_index("symbol")
        rr = r.reindex(g.index)
        ok = rr.notna()
        com = (g["cls"] == KO["common"]) & ok
        com_nospac = com & ~g["spac"]
        top = (g["rank"] <= 50) & ok
        rec.append(dict(date=d, n=int(ok.sum()), n_com=int(com.sum()), ew_all=rr[ok].mean(), ew_com=rr[com].mean(), ew_com_nospac=rr[com_nospac].mean(),
                        ew_non=rr[ok & ~com].mean(), sd_all=rr[ok].std(), sd_com=rr[com].std(), top50=rr[top].mean(),
                        top50_com=rr[top & com].mean(), n_top_non=int((top & ~com).sum()),
                        p10_all=rr[ok].quantile(0.1), p10_com=rr[com].quantile(0.1), p90_all=rr[ok].quantile(0.9), p90_com=rr[com].quantile(0.9)))
        pc = pd.DataFrame({"cls": g["cls"], "r": rr})[ok].groupby("cls")["r"].agg(["mean", "std", "size"])
        pc["date"] = d
        per_cls.append(pc.reset_index())
    t = pd.DataFrame(rec)
    rng = np.random.default_rng(SEED)
    print(f"\n[4] '보통주만' 대조군의 편향 — 앵커 {len(t)}일({t['date'].iloc[0]}~{t['date'].iloc[-1]}) · 다음 거래일 종가 진입 · {H}거래일 · 블록 {BLOCK}일 부트스트랩"
          f" · 독립 창은 약 {len(t) / H:.0f}개")

    def line(label, v):
        lo, hi = boot_block(v, rng)
        print(f"    {label:<46}{np.mean(v):>+8.2%}p  [{lo:+.2%}, {hi:+.2%}]   앵커별 범위 {np.min(v):+.2%} ~ {np.max(v):+.2%}")
    line("벤치마크: 전체 동일가중 − 보통주만 동일가중", (t["ew_all"] - t["ew_com"]).to_numpy())
    line("  (참고) 전체 − 보통주만(인수 목적 회사 꼴 제외)", (t["ew_all"] - t["ew_com_nospac"]).to_numpy())
    line("보통주 아닌 것 평균 − 보통주 평균", (t["ew_non"] - t["ew_com"]).to_numpy())
    line("순위 50 초과수익: 전체 기준 − 보통주만 기준", ((t["top50"] - t["ew_all"]) - (t["top50"] - t["ew_com"])).to_numpy())
    line("순위 50 을 보통주로만 추렸을 때 − 그대로", (t["top50_com"] - t["top50"]).to_numpy())
    line("횡단면 표준편차: 전체 − 보통주만", (t["sd_all"] - t["sd_com"]).to_numpy())
    line("하위 10% 경계: 전체 − 보통주만", (t["p10_all"] - t["p10_com"]).to_numpy())
    line("상위 10% 경계: 전체 − 보통주만", (t["p90_all"] - t["p90_com"]).to_numpy())
    print(f"    순위 50 안의 보통주 아닌 종목 수: 평균 {t['n_top_non'].mean():.1f} · 최대 {t['n_top_non'].max()} · 유니버스 평균 {t['n'].mean():,.0f} 중 보통주 {t['n_com'].mean():,.0f}")
    pcs = pd.concat(per_cls).groupby("cls").agg(mean=("mean", "mean"), sd=("std", "mean"), n=("size", "mean"))
    print("    종류별 20거래일 수익(앵커 평균 · 횡단면 표준편차 · 종목 수): "
          + " · ".join(f"{k} {r['mean']:+.1%}/{r['sd']:.1%}/{r['n']:.0f}" for k, r in pcs.sort_values("n", ascending=False).iterrows()))

    if a.csv:
        df.drop(columns=["ysym"]).to_csv(a.csv, index=False, encoding="utf-8", quoting=csv.QUOTE_MINIMAL)
        print(f"\n→ {a.csv} ({len(df):,}행)")
    if a.edge:
        edge.drop(columns=["ysym"]).to_csv(a.edge, index=False, encoding="utf-8")
        print(f"→ {a.edge}")


if __name__ == "__main__":
    main()
