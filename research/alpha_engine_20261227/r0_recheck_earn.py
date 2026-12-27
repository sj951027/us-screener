# -*- coding: utf-8 -*-
"""r0_recheck_earn.py — a02 감사(earnings_events · xbrl · 파일럿 건수)의 핵심 수치를 독립적으로 다시 센다.
사용: python r0_recheck_earn.py <DB 폴더>
출력: research/alpha_engine_20261227/out/r0_recheck_earn_*.csv  (사건 뒤 수익은 계산하지 않는다)
DB 는 sqlite URI mode=ro 로만 연다. 난수·현재 시각 미사용.
"""
import sys, os, sqlite3, csv
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd

D = sys.argv[1]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)
NY = ZoneInfo("America/New_York")
def ro(n): return sqlite3.connect("file:%s/%s?mode=ro" % (D.replace("\\", "/"), n), uri=True)
rows = []
def rec(name, val, note=""):
    rows.append((name, str(val), note)); print("%-58s %s  %s" % (name, val, note))

fu = ro("us_fundamentals.db"); oh = ro("us_ohlcv.db"); sd = ro("us_seed.db")

# ---------- 1. 형식 ----------
ee = pd.read_sql("select cik,accn,form,filed,accepted,items,report_date,is_earnings from earnings_events", fu)
rec("ee.rows", len(ee))
rec("ee.form_counts", dict(ee.form.value_counts()))
rec("ee.filed_fmt_YYYY-MM-DD", int(ee.filed.str.match(r"^\d{4}-\d{2}-\d{2}$").sum()))
rec("ee.accepted_fmt_ISO_Z", int(ee.accepted.fillna("").str.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.000Z$").sum()))
rec("ee.accepted_null_or_empty", int((ee.accepted.isna() | (ee.accepted == "")).sum()))
rec("ee.filed_min_max", (ee.filed.min(), ee.filed.max()))
rec("ohlcv.date_fmt_sample", oh.execute("select min(date),max(date),min(length(date)),max(length(date)) from daily_ohlcv").fetchone())

ee = ee[ee.accepted.fillna("").str.len() >= 19].copy()
ts = pd.to_datetime(ee.accepted.str.slice(0, 19), format="%Y-%m-%dT%H:%M:%S")
ee["utc"] = ts.dt.tz_localize("UTC")
ee["et"] = ee.utc.dt.tz_convert(NY)
ee["et_naive"] = ee.et.dt.tz_localize(None)
ee["raw_hour"] = ts.dt.hour
ee["et_hour"] = ee.et.dt.hour
ee["is_dst"] = (ee.et.dt.strftime("%z") == "-0400")
ee["has202"] = ee["items"].fillna("").apply(lambda s: "2.02" in [x.strip() for x in s.split(",")])
k = ee[(ee.form == "8-K") & ee.has202].copy()
rec("8K_2.02.n", len(k))
rec("8K_2.02.n_substr_like", int(((ee.form == "8-K") & ee["items"].fillna("").str.contains("2.02", regex=False)).sum()))
rec("8K/A_2.02.n", int(((ee.form == "8-K/A") & ee.has202).sum()))

# ---------- 2. 시간대 근거 ----------
for dst, g in k.groupby("is_dst"):
    vc = g.raw_hour.value_counts(normalize=True)
    ve = g.et_hour.value_counts(normalize=True)
    rec("tz.raw_hour_mode dst=%s" % dst, "%d (%.1f%%)" % (vc.index[0], vc.iloc[0] * 100), "문자열 시")
    rec("tz.et_hour_mode  dst=%s" % dst, "%d (%.1f%%)" % (ve.index[0], ve.iloc[0] * 100), "UTC→동부 변환 시")
h = ee.et_hour + ee.et.dt.minute / 60.0
rec("tz.all.in_0600_2200 as UTC->ET %", round(((h >= 6) & (h <= 22)).mean() * 100, 2))
hr = ee.raw_hour + ts.dt.minute / 60.0
rec("tz.all.in_0600_2200 literal-ET %", round(((hr >= 6) & (hr <= 22)).mean() * 100, 2))
rec("tz.all.weekend as UTC->ET n", int((ee.et.dt.dayofweek >= 5).sum()))
rec("tz.all.weekend literal n / %", (int((ts.dt.dayofweek >= 5).sum()), round((ts.dt.dayofweek >= 5).mean() * 100, 2)))
# filed 과 접수일 관계 (17:30 이후 접수 → filed 다음 영업일)
etd = ee.et_naive.dt.strftime("%Y-%m-%d")
late = (h >= 17.5)
rec("tz.UTC가정 17:30이후 filed>접수일 %", round((ee.filed[late] > etd[late]).mean() * 100, 1))
rec("tz.UTC가정 17:30이전 filed==접수일 %", round((ee.filed[~late] == etd[~late]).mean() * 100, 2))
rawd = ts.dt.strftime("%Y-%m-%d"); lr = (hr >= 17.5)
rec("tz.ET가정 17:30이후 filed>접수일 %", round((ee.filed[lr] > rawd[lr]).mean() * 100, 1))
rec("tz.ET가정 17:30이전 filed==접수일 %", round((ee.filed[~lr] == rawd[~lr]).mean() * 100, 2))

# ---------- 3. 2.02 접수 시간대 ----------
mins = k.et.dt.hour * 60 + k.et.dt.minute
k["bucket"] = np.where(mins < 570, "pre", np.where(mins < 960, "intra", "post"))
vc = k.bucket.value_counts()
rec("202.bucket pre/intra/post n", (int(vc["pre"]), int(vc["intra"]), int(vc["post"])))
rec("202.bucket pre/intra/post %", tuple(round(vc[b] / len(k) * 100, 1) for b in ("pre", "intra", "post")))
rec("202.accepted 16:00~16:04 n", int(((mins >= 960) & (mins < 965)).sum()))
rec("202.accepted 15:55~15:59 n", int(((mins >= 955) & (mins < 960)).sum()))
rec("202.weekend n", int((k.et.dt.dayofweek >= 5).sum()))
yb = k.groupby([k.et.dt.year, "bucket"]).size().unstack(fill_value=0)
yb["intra_pct"] = (yb["intra"] / yb.sum(axis=1) * 100).round(1)
yb.to_csv(os.path.join(OUT, "r0_recheck_earn_202_bucket_year.csv"))
rec("202.intra% 2019/2025/2026", tuple(yb.loc[y, "intra_pct"] for y in (2019, 2025, 2026)))
combo = k["items"].value_counts()
rec("202.combo top4 %", [(i, round(v / len(k) * 100, 1)) for i, v in combo.head(4).items()])
rec("202.combo '2.02' alone %", round(combo.get("2.02", 0) / len(k) * 100, 1))
# 항목 코드별(8-K 만 / 8-K + 8-K/A)
from collections import Counter
c1, c2 = Counter(), Counter()
for f, s in zip(ee.form, ee["items"].fillna("")):
    if not f.startswith("8-K"): continue
    for x in set(t.strip() for t in s.split(",") if t.strip()):
        c2[x] += 1
        if f == "8-K": c1[x] += 1
rec("items.8-K only top", dict(c1.most_common(8)))
rec("items.8-K+8-K/A top", dict(c2.most_common(8)))

# ---------- 4. 시세·거래일 ----------
px = pd.read_sql("select symbol,date,close,volume from daily_ohlcv where date>='20230601'", oh)
dc = px.groupby("date").size()
cal_all = dc[dc >= 0.10 * dc.max()].index
cal = sorted(d for d in cal_all if d >= "20230713")
rec("cal.n_days>=20230713", len(cal), "행수<최대10% 날 제외")
rec("cal.dropped_dates", sorted(set(dc.index[dc.index >= "20230713"]) - set(cal)))
rec("cal.n_days>=20231101", sum(1 for d in cal if d >= "20231101"))
px = px[px.date.isin(set(cal_all))].sort_values(["symbol", "date"]).reset_index(drop=True)
px["dv"] = px.close * px.volume
g = px.groupby("symbol", sort=False)
# 직전 20개 '그 종목 봉' 기준 (당일 제외: shift 1)
px["prev_close"] = g.close.shift(1)
px["prev_date"] = g.date.shift(1)
px["dv20"] = g.dv.transform(lambda s: s.shift(1).rolling(20, min_periods=1).mean())
px["n20"] = g.dv.transform(lambda s: s.shift(1).rolling(20, min_periods=1).count())
px["v20"] = g.volume.transform(lambda s: s.shift(1).rolling(20, min_periods=1).mean())
calidx = {d: i for i, d in enumerate(sorted(cal_all))}
px["ci"] = px.date.map(calidx)
px["pci"] = px.prev_date.map(calidx)
# 20번째 전 봉의 달력 위치 → 직전 20 '시장' 거래일 창 안의 봉 수
px["ci_lag20"] = g.ci.shift(20)
syms = set(px.symbol.unique())
allsyms = set(r[0] for r in oh.execute("select distinct symbol from daily_ohlcv"))

# ---------- 5. 티커 매핑 ----------
ct = pd.read_sql("select cik,ticker from cik_ticker", fu)
rec("ct.rows/ciks/tickers", (len(ct), ct.cik.nunique(), ct.ticker.nunique()))
ct["in_px"] = ct.ticker.isin(allsyms)
ctp = ct[ct.in_px]
n_t_per_cik = ctp.groupby("cik").ticker.nunique()
n_c_per_t = ctp.groupby("ticker").cik.nunique()
rec("ct.cik with >=2 px tickers", int((n_t_per_cik >= 2).sum()))
rec("ct.px ticker with >=2 ciks", int((n_c_per_t >= 2).sum()))
rec("ct.ticker(all) with >=2 ciks", int((ct.groupby("ticker").cik.nunique() >= 2).sum()))
rec("ct.cik(all) with >=2 tickers", int((ct.groupby("cik").ticker.nunique() >= 2).sum()))
rec("ee.8K ciks without any cik_ticker row", int((~ee[ee.form == "8-K"].cik.drop_duplicates().isin(set(ct.cik))).sum()))

k2 = k[k.filed >= "2023-07-13"].copy()
rec("funnel.202 filed>=2023-07-13", len(k2))
rec("funnel.202 accepted(ET)date>=2023-07-13", int((k.et_naive >= "2023-07-13").sum()))
one_cik = set(n_t_per_cik[n_t_per_cik == 1].index)
uniq_t = set(n_c_per_t[n_c_per_t == 1].index)
m = ctp[ctp.cik.isin(one_cik) & ctp.ticker.isin(uniq_t)][["cik", "ticker"]]
multi_cik = k2.cik.isin(set(n_t_per_cik[n_t_per_cik >= 2].index))
rec("map.drop: cik has >=2 px tickers (events/ciks)", (int(multi_cik.sum()), k2[multi_cik].cik.nunique()))
tmp = k2[~multi_cik].merge(ctp[["cik", "ticker"]], on="cik", how="left")
dupT = tmp.ticker.notna() & ~tmp.ticker.isin(uniq_t)
rec("map.drop: ticker has >=2 ciks (events/ciks)", (int(dupT.sum()), tmp[dupT].cik.nunique()))
rec("map.no px ticker at all (events/ciks)", (int(tmp.ticker.isna().sum()), tmp[tmp.ticker.isna()].cik.nunique()))
ev = k2.merge(m, on="cik", how="inner").rename(columns={"ticker": "symbol"})
rec("funnel.ticker unique (events/symbols)", (len(ev), ev.symbol.nunique()))

# ---------- 6. 반응일 ----------
calarr = np.array(sorted(cal_all))
etdate = ev.et_naive.dt.strftime("%Y%m%d").values
emins = (ev.et.dt.hour * 60 + ev.et.dt.minute).values
pos_ge = np.searchsorted(calarr, etdate, side="left")       # 그날 이상 첫 거래일
is_td = (pos_ge < len(calarr)) & (calarr[np.minimum(pos_ge, len(calarr) - 1)] == etdate)
pos_gt = np.searchsorted(calarr, etdate, side="right")      # 그날 초과 첫 거래일
rpos = np.where(is_td & (emins < 960), pos_ge, np.where(is_td, pos_gt, pos_ge))
ok = rpos < len(calarr)
ev = ev[ok].copy(); rpos = rpos[ok]
ev["rdate"] = calarr[rpos]
ev["nontd"] = ~is_td[ok]
ev["bucket"] = np.where(emins[ok] < 570, "pre", np.where(emins[ok] < 960, "intra", "post"))
rec("react.no next trading day (dropped)", int((~ok).sum()))
rec("react.accepted on non-trading day", int(ev.nontd.sum()))
e = ev.merge(px, left_on=["symbol", "rdate"], right_on=["symbol", "date"], how="inner")
rec("funnel.reaction bar exists (events/symbols)", (len(e), e.symbol.nunique()))
# 가드 A: 그 종목의 직전 봉 종가>=5, 직전 20봉 평균 dv>=1M, 20봉 다 있음
# 가드 B: 직전 '시장' 거래일에 봉이 있어야 하고(pci==ci-1), 직전 20 시장 거래일 중 15일 이상 봉
gA = (e.prev_close >= 5) & (e.dv20 >= 1e6) & (e.n20 >= 15)
gA20 = (e.prev_close >= 5) & (e.dv20 >= 1e6) & (e.n20 >= 20)
gB = gA & (e.pci == e.ci - 1)
gB_strict = gB & (e.n20 >= 20) & (e.ci_lag20 == e.ci - 20)   # 직전 20 시장 거래일 전부 봉
rec("funnel.guard A(own bars, >=15) events/symbols", (int(gA.sum()), e[gA].symbol.nunique()))
rec("funnel.guard A20(own bars, =20)", int(gA20.sum()))
rec("funnel.guard B(prev mkt day bar required)", int(gB.sum()))
rec("funnel.guard B_strict(20 consecutive mkt days)", int(gB_strict.sum()))
for nm, gm in (("A", gA), ("A20", gA20), ("B", gB), ("Bstrict", gB_strict)):
    p = e[gm & (e.rdate >= "20231101")]
    rec("pilot.guard %s & rdate>=20231101 events/symbols" % nm, (len(p), p.symbol.nunique()),
        "pre/intra/post=%s" % (tuple(int((p.bucket == b).sum()) for b in ("pre", "intra", "post")),))
# 미래 참조 검사용: 반응일 당일 종가·당일 포함 20일로 가드를 주면 몇 건인지(감사 값이 이쪽과 같으면 누수)
px["dv20_incl"] = g.dv.transform(lambda s: s.rolling(20, min_periods=1).mean())
px["n20_incl"] = g.dv.transform(lambda s: s.rolling(20, min_periods=1).count())
e = e.merge(px[["symbol", "date", "dv20_incl", "n20_incl"]], on=["symbol", "date"])
gL = (e.close >= 5) & (e.dv20_incl >= 1e6) & (e.n20_incl >= 15)
rec("LEAK-variant: same-day close & window incl. rdate, >=20231101", int((gL & (e.rdate >= "20231101")).sum()),
    "감사 값이 이 값과 같으면 당일 값이 섞인 것")
gA = (e.prev_close >= 5) & (e.dv20 >= 1e6) & (e.n20 >= 15)

P = e[gA & (e.rdate >= "20231101")].copy()
G = e[gA].copy()
# 연·분기
G["yq"] = G.rdate.str[:4] + "Q" + ((G.rdate.str[4:6].astype(int) - 1) // 3 + 1).astype(str)
yq = G.groupby("yq").agg(n=("accn", "size"), syms=("symbol", "nunique"))
yq.to_csv(os.path.join(OUT, "r0_recheck_earn_guard_yq.csv"))
rec("guard.by_yq", dict(yq.n))
rec("guard.2023Q4 & >=20231101", int(((G.yq == "2023Q4") & (G.rdate >= "20231101")).sum()))
rec("pilot.by_year", dict(P.groupby(P.rdate.str[:4]).size()))
mo = P.groupby(P.rdate.str[:6]).size(); mo.to_csv(os.path.join(OUT, "r0_recheck_earn_pilot_month.csv"), header=["n"])
rec("pilot.month 2024", [int(mo.get("2024%02d" % i, 0)) for i in range(1, 13)])
rec("pilot.month 2026", [int(mo.get("2026%02d" % i, 0)) for i in range(1, 13)])
# 하루 사건 수
cal2 = [d for d in cal if d >= "20231101"]
perday = P.groupby("rdate").size().reindex(cal2, fill_value=0)
rec("pilot.per_day median/mean/p90/max/zero", (float(perday.median()), round(perday.mean(), 1), float(perday.quantile(.9)), int(perday.max()), int((perday == 0).sum())))
top = perday.sort_values(ascending=False).head(int(round(len(perday) * 0.1))).sum() / perday.sum()
rec("pilot.top10% days share %", round(top * 100, 1))
rec("pilot.symbol-day unique", int(P.drop_duplicates(["symbol", "rdate"]).shape[0]))
# 규칙 ④
first_ld = sd.execute("select min(date) from listing_daily").fetchone()[0]
fs = dict(sd.execute("select symbol,min(date) from listing_daily group by symbol").fetchall())
P["first_seen"] = P.symbol.map(fs)
r4 = P.first_seen.notna() & (P.first_seen > first_ld) & (P.rdate < P.first_seen)
rec("pilot.rule4 excluded (first_seen>%s & rdate<first_seen)" % first_ld, int(r4.sum()))
rec("pilot.symbol never in listing_daily (events)", int(P.first_seen.isna().sum()))
# 종목당 연 사건 수 (봉 있는 사건 / 가드 통과)
for nm, df in (("bar", e), ("guard", G)):
    for y in ("2024", "2025", "2026"):
        c = df[df.rdate.str[:4] == y].groupby("symbol").size()
        rec("per_sym_year.%s %s" % (nm, y), "med=%g mean=%.2f pct4=%.1f pct3-5=%.1f n8+=%d" % (
            c.median(), c.mean(), (c == 4).mean() * 100, ((c >= 3) & (c <= 5)).mean() * 100, int((c >= 8).sum())))
# 60일 중복 (가드 통과·20231101 이후 사건끼리 / 직전 사건을 봉 있는 전체 사건에서 찾는 경우)
def gaps(df, base):
    b = base.sort_values(["symbol", "rdate", "utc"]).copy()
    b["rd"] = pd.to_datetime(b.rdate)
    b["gap"] = (b.rd - b.groupby("symbol").rd.shift(1)).dt.days
    return df[["accn", "cik"]].merge(b[["accn", "cik", "gap"]], on=["accn", "cik"]).gap
for nm, base in (("prev among pilot set", P), ("prev among guard-pass(>=20230713)", G), ("prev among all bar events", e)):
    gp = gaps(P, base)
    rec("dup60.%s" % nm, "n=%d (%.1f%%) same=%d 1-7=%d 8-30=%d 31-59=%d | 60-80=%d 81-100=%d 101-135=%d 136+=%d first=%d" % (
        (gp < 60).sum(), (gp < 60).mean() * 100, (gp == 0).sum(), ((gp >= 1) & (gp <= 7)).sum(), ((gp >= 8) & (gp <= 30)).sum(),
        ((gp >= 31) & (gp <= 59)).sum(), ((gp >= 60) & (gp <= 80)).sum(), ((gp >= 81) & (gp <= 100)).sum(),
        ((gp >= 101) & (gp <= 135)).sum(), (gp >= 136).sum(), gp.isna().sum()))
# 거래량 배수
vr = (P.volume / P.v20).replace([np.inf, -np.inf], np.nan).dropna()
rec("volratio.n/median/p25/p75/p95", (len(vr), round(vr.median(), 2), round(vr.quantile(.25), 2), round(vr.quantile(.75), 2), round(vr.quantile(.95), 2)))
rec("volratio.>=2 % / <1 %", (round((vr >= 2).mean() * 100, 1), round((vr < 1).mean() * 100, 1)))
for b in ("pre", "intra", "post"):
    rec("volratio.median %s" % b, round((P.volume / P.v20)[P.bucket == b].median(), 2))
# 기준선: 가드 통과 종목-일 전체
pa = px[(px.date >= "20231101") & (px.prev_close >= 5) & (px.dv20 >= 1e6) & (px.n20 >= 15)]
va = (pa.volume / pa.v20).replace([np.inf, -np.inf], np.nan).dropna()
rec("volratio.baseline n/median/>=2%", (len(pa), round(va.median(), 2), round((va >= 2).mean() * 100, 1)))
# 수집 지연·최신
rec("ee.max filed by form", dict(ee.groupby("form").filed.max()))
rec("ohlcv.max date", px.date.max())


# ---------- 7. 추가 점검 ----------
hm_all = ee.et.dt.hour * 60 + ee.et.dt.minute
l2 = hm_all > 17 * 60 + 30
rec("tz.UTC가정 17:30초과(분 단위) filed>접수일 %", round((ee.filed[l2] > etd[l2]).mean() * 100, 1), "경계를 >17:30 으로 두면")
a = ee[(ee.cik == 320193) & (ee.form == "8-K") & ee.has202].sort_values("filed").tail(4)
rec("sample.AAPL 2.02 accepted raw -> ET", [(r, str(t)[:16]) for r, t in zip(a.accepted, a.et_naive)])
rec("pilot.pre/intra: filed==ET접수일 %", round((P.filed.str.replace("-", "")[P.bucket != "post"] == P.rdate[P.bucket != "post"]).mean() * 100, 2))
rec("pilot.rdate<=ET접수일 인 post 사건(있으면 오류)", int(((P.bucket == "post") & (P.rdate <= P.et_naive.dt.strftime("%Y%m%d"))).sum()))
rec("pilot.guard용 prev_date>=rdate (있으면 미래참조)", int((P.prev_date >= P.rdate).sum()))
rec("ct.updated distinct", dict(pd.read_sql("select updated, count(*) n from cik_ticker group by 1", fu).values.tolist()))
# 같은 CIK 같은 날 8-K 여러 건 / 8-K/A 비율
k8 = ee[ee.form == "8-K"]
cd = k8.groupby(["cik", "filed"]).size()
rec("8K.cik-day with >=2 8-K % (cik-day 기준 / 건 기준)", (round((cd >= 2).mean() * 100, 2), round(cd[cd >= 2].sum() / len(k8) * 100, 2)))
rec("8K/A share of 8-K family %", round((ee.form == "8-K/A").sum() / ee.form.isin(["8-K", "8-K/A"]).sum() * 100, 2))
rec("is_earnings==1 n / (8-K|8-K/A & 2.02) n", (int(ee.is_earnings.sum()), int((ee.form.isin(["8-K", "8-K/A"]) & ee.has202).sum())))

# ---------- 8. SUE 부착(유무만; us_sue_scan_20260830.py 정의를 따로 구현) ----------
eps = pd.read_sql("""select cik, tag, end, val, fy, fp, form, filed from xbrl_facts
                     where tag in ('EarningsPerShareDiluted','EarningsPerShareBasic')
                       and ((form like '10-Q%' and fp in ('Q1','Q2','Q3')) or (form like '10-K%' and fp='FY'))""", fu)
eps = eps.sort_values(["filed", "cik", "tag", "end", "form"], kind="stable")
eps["pri"] = (eps.tag != "EarningsPerShareDiluted").astype(int)
first = eps.drop_duplicates(["cik", "tag", "end"], keep="first")                 # 태그별 (cik,end) 최초 공시
first = first.sort_values(["cik", "end", "pri"], kind="stable").drop_duplicates(["cik", "end"], keep="first")  # diluted 우선
QN = {"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4}
first["qn"] = first.fp.map(QN)
first = first.sort_values(["cik", "fy", "qn", "pri", "filed"], kind="stable").drop_duplicates(["cik", "fy", "qn"], keep="first")
ytd = {(c, f, q): v for c, f, q, v in zip(first.cik, first.fy, first.qn, first.val)}
qrows = []
for c, f, q, v, e_, fl in zip(first.cik, first.fy, first.qn, first.val, first.end, first.filed):
    if q == 1: qe = v
    elif (c, f, q - 1) in ytd: qe = v - ytd[(c, f, q - 1)]
    else: continue
    qrows.append((c, f, q, e_, fl, qe))
Qs = pd.DataFrame(qrows, columns=["cik", "fy", "qn", "end", "qfiled", "q"])
qmap = {(c, f, q): v for c, f, q, v in zip(Qs.cik, Qs.fy, Qs.qn, Qs.q)}
Qs["dq"] = [v - qmap[(c, f - 1, q)] if (c, f - 1, q) in qmap else np.nan for c, f, q, v in zip(Qs.cik, Qs.fy, Qs.qn, Qs.q)]
Qs = Qs.sort_values(["cik", "end"], kind="stable")
Qs["sd8"] = Qs.groupby("cik").dq.transform(lambda s: s.shift(1).rolling(8, min_periods=4).std(ddof=1))
with np.errstate(divide="ignore", invalid="ignore"):
    Qs["ok"] = np.isfinite(Qs.dq / Qs.sd8.replace(0, np.nan))
rec("sue.recovered quarters / with finite SUE", (len(Qs), int(Qs.ok.sum())))
byc = {c: g for c, g in Qs.groupby("cik")}
n_match = n_hind = n_byfiled = n_scan_any = n_scan_this = 0
lag = []
for c, f8k, rd in zip(P.cik, P.filed, P.rdate):
    g = byc.get(c)
    if g is None: continue
    rdi = "%s-%s-%s" % (rd[:4], rd[4:6], rd[6:])
    # 스캔 규칙: qfiled < 반응일, 120일 안, 마지막 SUE
    s = g[g.ok & (g.qfiled < rdi)]
    s_end = None
    if len(s):
        s = s.sort_values("qfiled", kind="stable").iloc[-1]
        if (pd.Timestamp(rdi) - pd.Timestamp(s.qfiled)).days <= 120:
            n_scan_any += 1; s_end = s.end
    cand = g[g.end < f8k]
    if not len(cand): continue
    q = cand.iloc[-1]
    if (pd.Timestamp(f8k) - pd.Timestamp(q.end)).days > 120: continue
    n_match += 1
    if s_end is not None and s_end == q.end: n_scan_this += 1
    if not q.ok: continue
    n_hind += 1
    d = (pd.Timestamp(q.qfiled) - pd.Timestamp(f8k)).days
    lag.append(d)
    if d <= 0: n_byfiled += 1
N = len(P); lag = np.array(lag)
rec("sue.pilot N", N)
rec("sue.quarter matched %", round(n_match / N * 100, 1))
rec("sue.hindsight n / %", (n_hind, round(n_hind / N * 100, 1)))
rec("sue.10-Q/K filed<=8-K filed n / %", (n_byfiled, round(n_byfiled / N * 100, 1)))
rec("sue.scan rule any %", round(n_scan_any / N * 100, 1))
rec("sue.scan rule this quarter %", round(n_scan_this / N * 100, 1))
rec("sue.lag ==0 / 1~3 / >30 / <0 %", tuple(round(x * 100, 1) for x in ((lag == 0).mean(), ((lag >= 1) & (lag <= 3)).mean(), (lag > 30).mean(), (lag < 0).mean())))

with open(os.path.join(OUT, "r0_recheck_earn_summary.csv"), "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f); w.writerow(["name", "value", "note"]); w.writerows(rows)
