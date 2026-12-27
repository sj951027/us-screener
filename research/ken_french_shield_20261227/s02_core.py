# -*- coding: utf-8 -*-
"""s02_core.py — 자료 읽기 · 급락 달 · 하락장(SPEC §1). 실행하면 자료 점검과 '급락 달 개수'만 출력한다(방패 수익은 계산하지 않음)."""
import hashlib, sqlite3, sys
from pathlib import Path
import numpy as np, pandas as pd
HERE = Path(__file__).resolve().parent; OUT = HERE / "out"; R = HERE.parent
SH, KF, MACRO = R / "ken_french_shield.db", R / "ken_french_mom.db", R / "us_macro_10y.db"
SHA = {SH: "95fe98fd1e3744da1e8587912b83638fed3b177d5efbcf00a5ec2365d3a97f1e", KF: "bb273b0de4244ebe7ba81f7c8700966d58692b3e976c4224cd46b9b05fbd4975", MACRO: "d252719bde21165b08c207fcfccd243bba78e7e015c49893ec80f98a12ba5f86"}
ro = lambda p: sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
VWM = {"VAR": "Value Weighted Returns -- Monthly", "RESVAR": "Value Weighted Returns -- Monthly", "BETA": "Value Weighted Returns -- Monthly", "OP": "Average Value Weight Returns -- Monthly", "INV": "Average Value Weight Returns -- Monthly", "BE-ME": "Value Weight Returns -- Monthly", "ME": "Average Value Weight Returns -- Monthly"}
EWM = {"VAR": "Equal Weighted Returns -- Monthly", "RESVAR": "Equal Weighted Returns -- Monthly", "BETA": "Equal Weighted Returns -- Monthly", "OP": "Average Equal Weighted Returns -- Monthly", "INV": "Average Equal Weighted Returns -- Monthly", "BE-ME": "Equal Weight Returns -- Monthly", "ME": "Average Equal Weighted Returns -- Monthly"}


def verify():
    for f, h in SHA.items():
        assert hashlib.sha256(f.read_bytes()).hexdigest() == h, f"자료 판이 다름: {f}"


def block(con, table, val, file, blk):
    d = pd.read_sql(f"SELECT date,col,{val} v FROM {table} WHERE file=? AND block=?", con, params=(file, blk)); assert len(d), (file, blk)
    return d.pivot(index="date", columns="col", values="v") / 100


def port(name, ew=False):
    """단변량 포트폴리오 월수익(소수). name ∈ VWM."""
    return block(ro(SH), "ret", "v", f"Portfolios_Formed_on_{name}", (EWM if ew else VWM)[name])


def prior(ew=False):
    return block(ro(KF), "daily", "ret", "10_Portfolios_Prior_12_2", "Average Equal Weighted Returns -- Monthly" if ew else "Value Weight Returns -- Monthly")


def factors():
    c = ro(SH); return block(c, "ret", "v", "F-F_Research_Data_Factors", "main"), block(c, "ret", "v", "F-F_Research_Data_5_Factors_2x3", "main"), block(c, "ret", "v", "F-F_Momentum_Factor", "main")["Mom"]


def bear(mkt, n=24):
    """B(h): h−n … h−1 의 시장 누적수익 < 0 (h 달 시작 전에 앎). 창이 다 차지 않으면 NaN."""
    c = (1 + mkt).cumprod(); r = c.shift(1) / c.shift(n + 1) - 1; r.iloc[n] = c.iloc[n - 1] - 1; return (r < 0).astype(float).where(r.notna())


def spells(k, gap=12):
    on = np.flatnonzero(np.asarray(k)); return int((np.diff(on, prepend=-999) > gap).sum())


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); verify(); f3, f5, mom = factors(); p = prior(); rows = []; a = lambda k, v: (rows.append((k, v)), print(k, "|", v))
    mk3, mk5 = f3["Mkt-RF"] + f3.RF, f5["Mkt-RF"] + f5.RF; i5 = f5.index; mx = lambda x, y: round(float((x - y).abs().max() * 100), 4)
    a("5요인 월수 · 기간", (len(f5), i5[0], i5[-1])); a("모멘텀 월수 · 기간", (len(p), p.index[0], p.index[-1]))
    for f in (f3, f5, p):
        d = pd.PeriodIndex(f.index, freq="M"); assert (np.diff(d.asi8) == 1).all()
    a("빠진 달", 0); a("5요인 · 3요인 파일의 최대 차 %p: Mkt", mx(mk3.reindex(i5), mk5)); a("  HML", mx(f3.HML.reindex(i5), f5.HML)); a("  RF", mx(f3.RF.reindex(i5), f5.RF)); a("  SMB(정의가 다름) 최대 차 · 상관", (mx(f3.SMB.reindex(i5), f5.SMB), round(f3.SMB.reindex(i5).corr(f5.SMB), 4)))
    c = ro(SH); V = "Average Value Weighted Returns -- Monthly"; s = block(c, "ret", "v", "6_Portfolios_2x3", V); o = block(c, "ret", "v", "6_Portfolios_ME_OP_2x3", V); n = block(c, "ret", "v", "6_Portfolios_ME_INV_2x3", V)
    a("6개 포트폴리오로 다시 만든 요인과 공식값 최대 차 %p: HML(1926~)", mx((s["SMALL HiBM"] + s["BIG HiBM"] - s["SMALL LoBM"] - s["BIG LoBM"]) / 2, f3.HML)); a("  RMW", mx((o["SMALL HiOP"] + o["BIG HiOP"] - o["SMALL LoOP"] - o["BIG LoOP"]) / 2, f5.RMW)); a("  CMA", mx((n["SMALL LoINV"] + n["BIG LoINV"] - n["SMALL HiINV"] - n["BIG HiINV"]) / 2, f5.CMA))
    smb = sum((q.iloc[:, [k for k, z in enumerate(q.columns) if z.startswith(("SMALL", "ME1"))]].mean(axis=1) - q.iloc[:, [k for k, z in enumerate(q.columns) if z.startswith(("BIG", "ME2"))]].mean(axis=1)) for q in (s.reindex(i5), o, n)) / 3; a("  SMB(5요인)", mx(smb, f5.SMB))
    ym = lambda x: (1 + x).groupby(x.index.str[:6]).prod() - 1; dl = lambda t, u, f, b: block(ro(t), u[0], u[1], f, b)
    for nm, fd, col in (("BE-ME", "Portfolios_Formed_on_BE-ME_Daily", "Hi 20"), ("OP", "Portfolios_Formed_on_OP_Daily", "Hi 20"), ("INV", "Portfolios_Formed_on_INV_Daily", "Lo 20"), ("ME", "Portfolios_Formed_on_ME_Daily", "Lo 20")):
        z = pd.concat([ym(dl(SH, ("ret", "v"), fd, "Average Value Weighted Returns -- Daily")[col]), port(nm)[col]], axis=1).dropna(); a(f"일별을 곱한 월수익 vs 월별 파일 {nm} {col}: 상관 · 최대 차 %p · 월평균차", (round(z.corr().iloc[0, 1], 5), mx(z.iloc[:, 0], z.iloc[:, 1]), round((z.iloc[:, 0] - z.iloc[:, 1]).mean() * 100, 4)))
    dm = dl(KF, ("daily", "ret"), "F-F_Research_Data_Factors_daily", "main"); a("시장 일별을 곱한 값 vs 월별: 최대 차 %p", mx(ym(dm["Mkt-RF"] + dm.RF), mk3))
    d10 = dl(KF, ("daily", "ret"), "10_Portfolios_Prior_12_2_Daily", "Average Value Weighted Returns -- Daily"); hd = ym(d10["Hi PRIOR"]) - ym(dm["Mkt-RF"] + dm.RF); hm = p["Hi PRIOR"] - mk3.reindex(p.index); wml = p["Hi PRIOR"] - p["Lo PRIOR"]
    for h in ("202607", "202610"):
        a(f"{h} 상위 − 시장 %p: 월별 파일(순위/{len(hm)}) · 일별을 곱한 값", (round(hm[h] * 100, 2), int((hm < hm[h]).sum()) + 1, round(hd[h] * 100, 2))); a(f"{h} WML · 시장 %", (round(wml[h] * 100, 2), round(mk3[h] * 100, 2)))
    q = pd.read_sql("SELECT source||':'||symbol k,date,close,adj_close FROM price_daily WHERE symbol IN('VIX','SPY')", ro(MACRO)); vx = q[q.k == "CBOE:VIX"].set_index("date").close; sp = q[q.k == "YAHOO:SPY"].set_index("date").adj_close
    sm = sp.groupby(sp.index.str[:6]).last().pct_change(); z = pd.concat([sm, mk3], axis=1).dropna(); a("매크로 DB SPY 월수익 vs 시장: 상관 · 개월", (round(z.corr().iloc[0, 1], 4), len(z)))
    for h, e in (("202607", "202606"), ("202610", "202609")):
        l = vx[vx.index.str[:6] == e].index[-1]; ma = sp.rolling(200).mean(); a(f"{h} 직전 월말({l}) VIX · SPY/200일선 · 그달 SPY %", (float(vx[l]), round(float(sp[l] / ma[l]), 4), round(float(sm[h]) * 100, 2)))
    B = bear(mk3); T = []; a("하락장인 달(1963-07~)", (int(B[i5].sum()), "마지막", B.index[B == 1][-1]))
    for nm, X in (("HM", hm), ("WML", wml)):
        for lab, ix in (("1963-07~", i5), ("1927-01~1963-06", p.index[p.index < "196307"])):
            x, b = X[ix], B[ix]; q10 = np.quantile(x, .1)
            for dn, k in (("하위10%", x <= q10), ("≤−5%", x <= -.05), ("≤−10%", x <= -.10)):
                m = mk3[ix]; g = lambda lo, hi="999999": int((k & (x.index >= lo) & (x.index <= hi)).sum())
                T.append(dict(X=nm, period=lab, crash=dn, cut=round(q10 * 100, 3) if dn == "하위10%" else None, n=int(k.sum()), spells=spells(k), bear=int((k & (b == 1)).sum()), nonbear=int((k & (b == 0)).sum()), nonbear_spells=spells(k & (b == 0)), nonbear_quiet=int((k & (b == 0) & (m.abs() <= .05)).sum()), to1994=g("0", "199412"), from1995=g("199501"), from2013=g("201301"), nb_2013=int((k & (b == 0) & (x.index >= "201301")).sum())))
    T = pd.DataFrame(T); print(T.to_string()); T.to_csv(OUT / "04_crash_counts.csv", index=False, encoding="utf-8-sig"); pd.DataFrame(rows, columns=["check", "result"]).to_csv(OUT / "03_checks.csv", index=False, encoding="utf-8-sig")
