"""
opt_iv_goodsessions_20261222.py — 정상 채움 옵션 세션만으로 IV·스큐·IV 순위가 이후 20·40거래일 수익을 가르는지 (읽기 전용 · 네트워크 0 · 코드·DB 무수정)

배경(이슈 #11): 다음 날이 거래일인 새벽에 받은 세션은 호가가 0 이라 IV 가 가짜 값이다. 이 스크립트는 수집 시각표를 믿지 않고
  '풋 IV 가 0.08 이상인 행의 비율이 90% 이상'인 세션만 정상으로 본다(기준 두 값은 이슈 #11 댓글의 분포에서 온 것: 정상 세션 97~100% · 불량 0~7%).
측정 틀:
  - 앵커 = 정상 세션 중 받은 종목이 MIN_SYMS 이상인 날. 진입 = 앵커 다음 거래일 종가, 청산 = 그로부터 h 거래일 뒤 종가(수정 종가).
  - 벤치마크 = 그 앵커에 옵션 스냅샷이 있는 종목(= 옵션 유니버스: 유동성 상위 + 관측 모델 종목)의 동일가중 평균. 전 유니버스가 아니다.
  - 특징마다: 순위상관(IC) · 5분위 평균 초과 · 최상−최하 · 최상−가운데(2~4분위) · 최하−가운데 · 상위 꼬리 비율(그 앵커 수익 상위 10% 에 든 비율)
    · 급락 비율(하위 10%). 앵커별로 구한 뒤 평균.
  - 구간: 앵커를 다시 뽑는 부트스트랩(겹치는 창을 무시 → 실제보다 좁다 — '낙관적'이라고 표기) + 서로 겹치지 않는 앵커(독립 표본의 상한)별 값.
쓰지 말 것: 여기 수치를 검증된 성과로 읽지 않는다(개발 자료 안 · 앵커 적음 · 창 겹침).

사용:  python research/opt_iv_goodsessions_20261222.py --data <DB 폴더> [--out research/opt_iv_goodsessions_20261222.txt]
"""
import argparse
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

IV_REAL = 0.08        # 이슈 #11: 가짜 값(1/64·1/32·1/16 …)과 정상 분포(5% 분위 0.23) 사이
GOOD_SHARE = 0.90     # 세션 판정: 풋 IV ≥ IV_REAL 행 비율
MIN_SYMS = 300        # 앵커로 쓰는 최소 종목 수(9-14~9-18 은 11~67종목이라 제외)
HORIZONS = (20, 40)
RV_WIN = 63           # 실현변동성 창(거래일)
HIST_MIN = 8          # 자기 과거 대비 IV 순위에 필요한 앞선 정상 세션 수
JUMP = 3.0            # 하루 3배·1/3 이상 = 미조정 분할 의심 → 그 창은 버린다(건수 보고)
TAIL = 0.10
NBOOT = 5000
SEED = 20261222


def ro(p):
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


def load(data):
    oc = ro(Path(data) / "us_options.db")
    opt = pd.read_sql("SELECT * FROM option_daily", oc)
    pc = ro(Path(data) / "us_ohlcv.db")
    px = pd.read_sql("SELECT symbol, date, close, adj_close FROM daily_ohlcv WHERE date >= '20260401'", pc)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from us_calendar import index_dates_for, trading_dates   # 휴장일 잔행(2026-09-07 노동절 CREG 1행)을 거래일로 세지 않게 수집기와 같은 판정을 쓴다
    td, _ = trading_dates(pc, index_dates=index_dates_for(Path(data) / "us_ohlcv.db"))
    return opt, px, set(td)


def good_sessions(opt):
    g = opt.groupby("date").agg(rows=("symbol", "size"), syms=("symbol", "nunique"),
                                real=("atm_iv_put", lambda s: float((s >= IV_REAL).mean())))
    g["good"] = g["real"] >= GOOD_SHARE
    return g


def features(opt, good_dates, rv):
    o = opt[opt["date"].isin(good_dates)].copy()
    ok = (o["atm_iv_put"] >= IV_REAL) & (o["atm_iv_call"] >= IV_REAL)
    o["iv"] = np.where(ok, (o["atm_iv_put"] + o["atm_iv_call"]) / 2, np.nan)
    o["cp"] = np.where(ok, o["atm_iv_call"] - o["atm_iv_put"], np.nan)
    sk_ok = (o["atm_iv_put"] >= IV_REAL) & o["skew_iv"].notna() & (o["skew_iv"] != 0)   # 0 은 두 행사가가 같은 경우 — 결측으로 읽는다(이슈 #11)
    o["skew_rel"] = np.where(sk_ok, o["skew_iv"] / o["atm_iv_put"], np.nan)
    o["d30"] = (o["dte"] - 30).abs()
    o = o.sort_values(["date", "symbol", "d30"])
    main = o.groupby(["date", "symbol"]).first()[["iv", "cp", "skew_rel", "dte", "spot"]]
    near = o.sort_values(["date", "symbol", "dte"]).groupby(["date", "symbol"])["iv"].agg(["first", "last", "size"])
    main["term"] = np.where(near["size"] == 2, near["last"] - near["first"], np.nan)
    oi = o.groupby(["date", "symbol"])[["call_oi", "put_oi", "call_vol", "put_vol"]].sum()
    main["pcr_oi"] = np.where(oi["call_oi"] + oi["put_oi"] > 0, oi["put_oi"] / (oi["call_oi"] + oi["put_oi"]), np.nan)
    main["pcr_vol"] = np.where(oi["call_vol"] + oi["put_vol"] > 0, oi["put_vol"] / (oi["call_vol"] + oi["put_vol"]), np.nan)
    main = main.reset_index()
    rvl = rv.stack().rename("rv63").reset_index()
    rvl.columns = ["date", "symbol", "rv63"]
    main = main.merge(rvl, on=["date", "symbol"], how="left")
    main["iv_rv"] = main["iv"] / main["rv63"]
    # 자기 과거 대비 순위: 앞선 정상 세션들의 iv 가운데 오늘 값보다 작은 비율
    main = main.sort_values(["symbol", "date"])
    hist = []
    for _, g in main.groupby("symbol", sort=False):
        v = g["iv"].to_numpy()
        r = np.full(len(v), np.nan)
        for i in range(len(v)):
            past = v[:i]
            past = past[~np.isnan(past)]
            if len(past) >= HIST_MIN and not np.isnan(v[i]):
                r[i] = float((past < v[i]).mean())
        hist.append(pd.Series(r, index=g.index))
    main["iv_hist"] = pd.concat(hist)
    # 겹치는 부분을 뺀 나머지: 앵커 안에서 순위(y) 를 순위(x) 에 회귀한 잔차
    def resid(y, x):
        out = pd.Series(np.nan, index=main.index)
        for _, g in main.groupby("date"):
            ok = g[y].notna() & g[x].notna()
            if ok.sum() < 50:
                continue
            ry, rx = g.loc[ok, y].rank(pct=True), g.loc[ok, x].rank(pct=True)
            b = np.polyfit(rx, ry, 1)
            out.loc[ry.index] = ry - (b[0] * rx + b[1])
        return out
    main["iv_x"] = resid("iv", "rv63")
    main["skew_x"] = resid("skew_rel", "iv")
    main["term_x"] = resid("term", "iv")
    return main


FEATS = [("iv", "IV 수준(현물가 근처 콜·풋 평균)"), ("rv63", "실현변동성 63일(대조)"), ("iv_x", "IV 에서 실현변동성을 뺀 나머지(순위 회귀 잔차)"),
         ("iv_rv", "IV / 실현변동성"), ("iv_hist", "자기 과거 대비 IV 순위"), ("skew_rel", "풋 스큐(10% 외가격 풋 − 등가격 풋)/등가격"),
         ("skew_x", "풋 스큐에서 IV 수준을 뺀 나머지"), ("cp", "콜 IV − 풋 IV"), ("term", "기간 기울기(먼 만기 − 가까운 만기)"), ("term_x", "기간 기울기에서 IV 수준을 뺀 나머지"), ("pcr_oi", "풋 미결제약정 비중"), ("pcr_vol", "풋 거래량 비중")]


def fwd_returns(adj, anchors, h):
    dates = list(adj.index)
    out, badsyms = {}, {}
    for d in anchors:
        i = dates.index(d)
        if i + 1 + h >= len(dates):
            continue
        seg = adj.iloc[i + 1: i + 2 + h]
        r = seg.iloc[-1] / seg.iloc[0] - 1
        step = seg / seg.shift(1)
        bad = ((step > JUMP) | (step < 1 / JUMP)).any()
        r[bad] = np.nan
        out[d] = r
        badsyms[d] = set(bad[bad].index)
    return out, badsyms


def per_anchor(feat, rets, key):
    rows = []
    for d, r in rets.items():
        f = feat[feat["date"] == d].set_index("symbol")
        uni = r.reindex(f.index).dropna()
        if len(uni) < 100:
            continue
        ex = uni - uni.mean()
        hi, lo = uni.quantile(1 - TAIL), uni.quantile(TAIL)
        x = f[key].reindex(uni.index).dropna()
        if len(x) < 100:
            continue
        e = ex.reindex(x.index)
        q = pd.qcut(x.rank(method="first"), 5, labels=False)
        m = e.groupby(q).mean()
        up = (uni.reindex(x.index) >= hi).groupby(q).mean()
        dn = (uni.reindex(x.index) <= lo).groupby(q).mean()
        mid = e[(q >= 1) & (q <= 3)].mean()
        rows.append(dict(date=d, n=len(x), ic=x.rank().corr(e.rank()), q1=m[0], q2=m[1], q3=m[2], q4=m[3], q5=m[4],
                         q5_q1=m[4] - m[0], q5_mid=m[4] - mid, q1_mid=m[0] - mid,
                         up5=up[4], up1=up[0], dn5=dn[4], dn1=dn[0], up_diff=up[4] - up[0], dn_diff=dn[4] - dn[0]))
    return pd.DataFrame(rows)


def boot(v, rng):
    v = np.asarray(v, float)
    if len(v) < 3:
        return (np.nan, np.nan)
    idx = rng.integers(0, len(v), size=(NBOOT, len(v)))
    m = v[idx].mean(axis=1)
    return tuple(np.percentile(m, [2.5, 97.5]))


def chains(dates, h, all_dates):
    """창이 이어 겹치는 앵커 묶음: 앵커의 진입일이 '지금 묶음 안 모든 앵커의 청산일 중 가장 늦은 날'보다 뒤일 때만 새 묶음.
    (12-22 첫 판의 blocks() 는 묶음 첫 앵커의 청산일만 봐서, 묶음 끝 앵커의 창이 다음 묶음과 15거래일 겹쳤다 — 레드팀 지적으로 정정.)"""
    out, cur, end = [], [], None
    for d in dates:
        i = all_dates.index(d)
        if end is not None and i + 1 > end:
            out.append(cur)
            cur, end = [], None
        cur.append(d)
        end = max(end or 0, i + 1 + h)
    if cur:
        out.append(cur)
    return out


def disjoint(dates, h, all_dates):
    """창이 서로 전혀 겹치지 않는 앵커를 앞에서부터 고른 것 — 독립 표본 수의 상한."""
    out, end = [], None
    for d in dates:
        i = all_dates.index(d)
        if end is None or i + 1 > end:
            out.append(d)
            end = i + 1 + h
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    lines = []

    def P(s=""):
        print(s)
        lines.append(s)

    opt, px, td = load(a.data)
    sess = good_sessions(opt)
    good = sess[sess["good"]]
    anchors_all = list(good.index)
    anchors = [d for d in anchors_all if good.loc[d, "syms"] >= MIN_SYMS]
    P(f"옵션 세션 {len(sess)} · 정상(풋 IV ≥ {IV_REAL} 행이 {GOOD_SHARE:.0%} 이상) {len(good)} · 그중 종목 {MIN_SYMS} 이상 {len(anchors)}")
    P("정상 세션: " + " ".join(f"{d[4:]}({int(good.loc[d, 'syms'])})" for d in anchors_all))
    bad = sess[~sess["good"]]
    P(f"불량 세션 {len(bad)}: 실질 채움 최대 {bad['real'].max():.2f} · 정상 세션 최소 {good['real'].min():.2f}")

    adj = px.pivot(index="date", columns="symbol", values="adj_close").sort_index()
    stray = [d for d in adj.index if d not in td]
    P(f"거래일이 아닌 날의 행(휴장일 잔행)을 뺀다: {stray} — 첫 판은 이 날을 거래일로 세어 그 날을 지나는 창이 하루 짧았다")
    adj = adj[adj.index.isin(td)]
    last_seen = adj.apply(lambda s: s.last_valid_index())
    adj_ff = adj.ffill()                       # 중간 결측·상장폐지 뒤는 마지막 값으로(상장폐지 종목의 마지막 수익을 버리지 않으려는 것 — 건수는 아래)
    lr = np.log(adj / adj.shift(1))
    rv = lr.rolling(RV_WIN, min_periods=40).std() * np.sqrt(252)
    feat = features(opt, anchors_all, rv)
    feat = feat[feat["date"].isin(anchors)]
    all_dates = list(adj.index)
    P(f"시세 {all_dates[0]}~{all_dates[-1]} · 특징 행 {len(feat):,}(앵커 × 종목)")
    cov = feat.groupby("date")[[k for k, _ in FEATS]].apply(lambda g: g.notna().mean()).mean()
    P("특징 보유율(앵커 평균): " + " · ".join(f"{k} {cov[k]:.0%}" for k, _ in FEATS))
    sp = feat.merge(px[["symbol", "date", "close"]], on=["symbol", "date"], how="left")
    off = ((sp["spot"] / sp["close"] - 1).abs() > 0.10)
    P(f"스냅샷 현물가와 지금 DB 종가가 10% 넘게 다른 (앵커·종목) {int(off.sum())}건 / {int(sp['close'].notna().sum()):,} — 뒤의 분할이 종가에 반영된 종목(수익은 수정 종가라 영향 없음)")
    # 특징끼리 순위상관(앵커 평균)
    keys = [k for k, _ in FEATS]
    cm = sum(feat[feat["date"] == d][keys].rank().corr() for d in anchors) / len(anchors)
    P("\n특징끼리 순위상관(앵커 평균) — iv 와: " + " · ".join(f"{k} {cm.loc['iv', k]:+.2f}" for k in keys if k != "iv"))

    rng = np.random.default_rng(SEED)
    for h in HORIZONS:
        rets, badsyms = fwd_returns(adj_ff, anchors, h)
        used = sorted(rets)
        if not used:
            P(f"\n=== h{h}: 쓸 수 있는 앵커 없음")
            continue
        bl = chains(used, h, all_dates)
        dj = disjoint(used, h, all_dates)
        dead = dropped = 0
        for d in used:
            i = all_dates.index(d)
            syms = feat[feat["date"] == d]["symbol"]
            ls = last_seen.reindex(syms)
            dead += int((ls < all_dates[i + 1 + h]).sum())
            dropped += len(set(syms) & badsyms[d])
        P(f"\n=== h{h}: 앵커 {len(used)}개({used[0]}~{used[-1]}) · 창이 이어 겹치는 묶음 {len(bl)}개 "
          + " | ".join(f"{b[0][4:]}~{b[-1][4:]}({len(b)})" for b in bl)
          + f" · 서로 겹치지 않게 고를 수 있는 앵커는 최대 {len(dj)}개({' '.join(x[4:] for x in dj)})")
        P(f"    청산일 전에 시세가 끊긴 (앵커·종목) {dead}건 → 마지막 종가로 청산 처리 · 하루 {JUMP:.0f}배 넘는 변동이 낀 창 {dropped}건 제외")
        uni_stats = []
        for d in used:
            r = rets[d].reindex(feat[feat["date"] == d]["symbol"]).dropna()
            uni_stats.append((d, len(r), r.mean(), r.median(), r.quantile(0.9), r.quantile(0.1)))
        P("    앵커별 옵션 유니버스 수익(종목수 · 평균 · 중앙 · 상위10% 경계 · 하위10% 경계): "
          + " | ".join(f"{d[4:]} {n} {m:+.1%} {md:+.1%} {hi:+.1%} {lo:+.1%}" for d, n, m, md, hi, lo in uni_stats))
        P(f"    {'특징':<10}{'앵커':>4}{'n':>6}{'IC':>8}{'IC 구간(낙관적)':>20}{'Q1':>8}{'Q3':>8}{'Q5':>8}{'Q5-Q1':>8}{'구간(낙관적)':>18}{'Q5-가운데':>10}{'Q1-가운데':>10}"
          f"{'상위꼬리 Q5/Q1':>16}{'급락 Q5/Q1':>14}  겹치지 않는 앵커별 IC/Q5-Q1")
        for key, label in FEATS:
            t = per_anchor(feat, rets, key)
            if len(t) < 3:
                P(f"    {key:<10} 앵커 {len(t)} — 표본 부족")
                continue
            ci_ic = boot(t["ic"], rng)
            ci_ls = boot(t["q5_q1"], rng)
            bsum = []
            for d0 in dj:
                tb = t[t["date"] == d0]
                if len(tb):
                    bsum.append(f"{tb['ic'].iloc[0]:+.3f}/{tb['q5_q1'].iloc[0]:+.1%}")
            P(f"    {key:<10}{len(t):>4}{int(t['n'].mean()):>6}{t['ic'].mean():>+8.3f}{f'[{ci_ic[0]:+.3f},{ci_ic[1]:+.3f}]':>20}"
              f"{t['q1'].mean():>+8.1%}{t['q3'].mean():>+8.1%}{t['q5'].mean():>+8.1%}{t['q5_q1'].mean():>+8.1%}"
              f"{f'[{ci_ls[0]:+.1%},{ci_ls[1]:+.1%}]':>18}{t['q5_mid'].mean():>+10.1%}{t['q1_mid'].mean():>+10.1%}"
              f"{t['up5'].mean():>9.1%}/{t['up1'].mean():<6.1%}{t['dn5'].mean():>7.1%}/{t['dn1'].mean():<6.1%}  " + " ".join(bsum))
        P(f"    (상위 꼬리·급락의 기준선은 {TAIL:.0%}. Q5 = 특징 값이 가장 큰 5분위. 구간은 앵커 재추출 95% — 창 겹침을 무시해 실제보다 좁다.)")

    P("\n특징 설명: " + " · ".join(f"{k} = {v}" for k, v in FEATS))
    if a.out:
        Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
