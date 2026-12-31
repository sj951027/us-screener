# -*- coding: utf-8 -*-
"""m01_dates.py — 실적 공시일의 정확도 · 분리 가능성 실측. 방향이 있는 수익은 계산하지 않는다(거래량 배수와 등락의 절댓값만). → out/dates.txt · out/release_check.csv
사용: US_DATA=<정본 폴더> [RAW8K=<8-K 원문 표본 work/8k_read 폴더>] python m01_dates.py"""
import csv
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd

import lib_ev
from lib_px import OUT, SRC, Stocks, ro, sha256

OUT.mkdir(exist_ok=True)
fh = open(OUT / "dates.txt", "w", encoding="utf-8", newline="\n")


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    fh.write(s + "\n")


def share(x, keys=None):
    v = pd.Series(x).value_counts(normalize=True)
    v = v.reindex(keys) if keys is not None else v
    return " · ".join(f"{k} {100 * a:.1f}%" for k, a in v.fillna(0).items())


def release_check(path, e):
    """DB 밖 대조: 보도자료(EX-99.1) 첫머리의 날짜 · 8-K 본문의 발표 날짜 ↔ 접수일."""
    pat = re.compile(r"(Jan(?:uary|\.)?|Feb(?:ruary|\.)?|Mar(?:ch|\.)?|Apr(?:il|\.)?|May|June?|July?|Aug(?:ust|\.)?|Sept?(?:ember|\.)?|Oct(?:ober|\.)?|Nov(?:ember|\.)?|Dec(?:ember|\.)?)\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s+(20\d\d)", re.I)
    find = lambda t: [pd.Timestamp(f"{m[1][:3].title()} {m[2]} {m[3]}") for m in pat.finditer(t) if 1 <= int(m[2]) <= 28 or int(m[2]) <= 30 or m[1][:3].title() in ("Jan", "Mar", "May", "Jul", "Aug", "Oct", "Dec")]
    rows = []
    for s in csv.DictReader(open(Path(path).parents[1] / "sample_8k.csv", encoding="utf-8")):
        t = (Path(path) / f"{s['id']}.txt").read_text(encoding="utf-8")
        body, _, ex = t.partition("<<<EX-99.1>>>")
        et = pd.Timestamp(s["accepted"]).tz_convert("America/New_York").tz_localize(None)
        i = max(body.find("2.02"), 0)
        on = [m for m in re.finditer(r"\bOn\s+(?=\w+\s+\d{1,2},?\s+20)", body[i:])]
        d_body = next(iter(find(body[i + on[0].start():i + on[0].start() + 60])), pd.NaT) if on else pd.NaT
        rows.append(dict(id=s["id"], accn=s["accn"], ticker=s["ticker"], accepted_et=et, release_first=next(iter(find(ex[:3000])), pd.NaT), body_on=d_body))
    r = pd.DataFrame(rows)
    for k in ("release_first", "body_on"):
        r["lag_" + k] = (r.accepted_et.dt.normalize() - r[k]).dt.days
    r["kind"] = r.accn.map(e.drop_duplicates("accn").set_index("accn").kind)
    r["same"] = (r.lag_release_first == 0) | (r.lag_body_on == 0)
    r.to_csv(OUT / "release_check.csv", index=False, encoding="utf-8", lineterminator="\n")
    log(f"\n[2] 원문 표본 {len(r)}건: 접수일 − 적힌 날짜(달력일)")
    for k, nm in (("release_first", "보도자료 첫머리의 첫 날짜"), ("body_on", "8-K 본문 'On (날짜)'")):
        x = r["lag_" + k].dropna()
        log(f"  {nm}: 찾은 것 {len(x)} · 같은 날 {(x == 0).sum()} · 1일 전 {(x == 1).sum()} · 2~4일 전 {x.between(2, 4).sum()} · 5일 이상 전 {(x > 4).sum()} · 뒤 {(x < 0).sum()}")


    g = r[r.kind == "정기"]
    log(f"  두 날짜 중 하나라도 접수일과 같은 것(분모 전체): {r.same.sum()}/{len(r)} · 정기로 분류된 것만 {g.same.sum()}/{len(g)}")


def main():
    for n in ("us_ohlcv.db", "us_fundamentals.db", "us_seed.db"):
        log(sha256(SRC / n), "*" + n)
    S = Stocks(log)
    D, Da = S.D, np.array(S.D)
    e, p = lib_ev.load()
    e = lib_ev.classify(lib_ev.session(e, D), p)
    log(f"\n[1] 8-K 2.02 {len(e):,}건(2022~) · 마지막 접수 {e.et.max()} · 거래일 범위 안 {(e.i0 >= 0).sum():,}")
    x = e[(e.day >= "2024-08-01")].copy()
    log(f"2024-08-01 ~ : {len(x):,}건 · 회사 {x.cik.nunique():,}")
    log("접수 시간대(동부):", share(x.slot))
    lag = (x.day - x.rep).dt.days
    log("접수일 − 보고서일(report_date, 달력일):", share(lag.clip(-1, 5).map({-1: "음수", 0: "0", 1: "1", 2: "2", 3: "3", 4: "4", 5: "5+"}), ["음수", "0", "1", "2", "3", "4", "5+"]))
    x["ym"] = x.day.dt.strftime("%Y-%m")
    h = x.groupby("ym").apply(lambda g: pd.Series(dict(n=len(g), 장전=(g.slot == "장전").mean(), 장중=(g.slot == "장중").mean(), h16=(g.et.dt.hour == 16).mean(), h20=(g.et.dt.hour >= 20).mean())), include_groups=False)
    log("월별 시간대(4시간 밀림 확인용):\n" + h.round(3).to_string())
    bad = x[(x.day >= "2026-09-28") & (x.day <= "2026-10-23")]
    log(f"2026-09-28 ~ 10-23: {len(bad)}건 · 장중 {(bad.slot == '장중').mean():.1%} · 20시 이후 {(bad.et.dt.hour >= 20).mean():.1%} · 접수일이 filed 보다 늦은 것 {(bad.day > pd.to_datetime(bad.filed)).sum()}")
    if os.environ.get("RAW8K"):
        release_check(os.environ["RAW8K"], e)

    log("\n[3] 정기 / 예비 구분(10-Q · 10-K 짝, 2024-08-01 ~)")
    log("종류:", share(x.kind))
    m = x[x.kind == "정기"]
    log("정기 발표 → 정기 보고서 접수까지(일):", m.gap.describe(percentiles=[.05, .25, .5, .75, .95]).round(1).to_dict())
    pre = x[x.kind.isin(["예비", "분기말전"])].merge(m[["cik", "link", "day"]], on=["cik", "link"], suffixes=("", "_m"))
    g = (pre.day_m - pre.day).dt.days
    log(f"예비 · 그 밖 {len(pre):,}건의 정기 발표까지 거리(일):", g.describe(percentiles=[.05, .25, .5, .75, .95]).round(1).to_dict())
    per_q = x[x.kind.isin(["정기", "예비", "분기말전"])].groupby(["cik", "link"]).size()
    log("분기당 2.02 문서 수:", share(per_q.clip(upper=4)))

    R, cov = S.ranks()
    log(f"\n첫 앵커 {Da[min(R)]} · 252세션 전 보유율 {cov:.1%} · 순위 있는 세션 {len(R)}")
    j2c, c2j, dup = lib_ev.ticker_maps(S.sj)
    log(f"시세 종목 {len(S.syms):,} 중 회사 하나에 붙는 것 {len(j2c):,} · 회사가 둘 이상 붙어 뺀 종목코드 {len(dup)}")

    # 상위권이 실적 공시로 분리되는가
    log("\n[4] 상위권 종목-일의 분리 가능성(그날 앞뒤로 정기 발표가 붙는가)")
    last = x.day.max()
    reg = {k: np.sort(g.day.to_numpy()) for k, g in e[e.kind == "정기"].groupby("cik")}
    anyq = set(p[p.day >= "2024-06-01"].cik)
    ks = [k for k in R if pd.Timestamp(D[k]) <= last - pd.Timedelta(days=100)]
    for N in (50, 200):
        cnt = dict(tot=0, 회사없음=0, 정기보고서없음=0, 발표못찾음=0, 가능=0)
        for k in ks:
            t = np.datetime64(f"{D[k][:4]}-{D[k][4:6]}-{D[k][6:]}")
            for j in R[k][:N]:
                cnt["tot"] += 1
                c = j2c.get(j)
                if c is None:
                    cnt["회사없음"] += 1
                elif c not in anyq:
                    cnt["정기보고서없음"] += 1                          # 20-F · 6-K 를 내는 외국 회사 · 펀드
                else:
                    a = reg.get(c, np.array([], "datetime64[ns]"))
                    i = np.searchsorted(a, t)
                    cnt["가능" if i < len(a) and a[i] - t <= np.timedelta64(100, "D") else "발표못찾음"] += 1
        log(f"  상위 {N}: " + " · ".join(f"{a} {100 * b / cnt['tot']:.1f}%" for a, b in cnt.items() if a != "tot") + f" (종목-일 {cnt['tot']:,})")

    # 사건 표: D0−4 종가 순위
    ev = lib_ev.events(S, R, e, j2c)
    log("\n[5] 사건 수: D0−4 세션의 순위로, 회사 · 발표일당 1건")
    for N in (50, 200):
        v = ev[ev["rank"] <= N]
        log(f"  상위 {N}: " + " · ".join(f"{k} {len(g)}" for k, g in v.groupby("kind")))
        r = v[v.kind == "정기"]
        log("    정기 발표의 시간대:", share(r.slot), "· 분기별", r.groupby(r.day.dt.to_period("Q").astype(str)).size().to_dict())
        log(f"    회사 {r.cik.nunique()} · 시가 있음 {np.isfinite(S.O[r.iR, r.j]).mean():.1%} · D0+20 까지 닫힘 {(r.i0 + 20 < len(D)).sum()}")

    # 시세가 말하는 반응일: 거래량 · 등락 절댓값이 가장 큰 날
    log("\n[6] 시세로 본 날짜 정확도: R(첫 반응 세션) 앞뒤 5세션 중 가장 크게 움직인 날")
    vol, ab = S.V, np.abs(S.R)
    rng = np.random.default_rng(1)
    for N, kd in ((50, "정기"), (200, "정기"), (200, "예비"), (200, "짝없음")):
        v = ev[(ev["rank"] <= N) & (ev.kind == kd) & (ev.iR >= 25) & (ev.iR + 5 < len(D))]
        for nm, M in (("거래량", vol), ("등락 절댓값", ab)):
            W = np.stack([M[v.iR + k, v.j] for k in range(-5, 6)], 1)
            ok = np.isfinite(W).all(1)
            top = W[ok].argmax(1) - 5
            sh = rng.integers(8, 20, len(v)) * rng.choice([-1, 1], len(v))
            i2 = np.clip(v.iR + sh, 5, len(D) - 6)
            W2 = np.stack([M[i2 + k, v.j] for k in range(-5, 6)], 1)
            t2 = W2[np.isfinite(W2).all(1)].argmax(1) - 5
            log(f"  상위 {N} {kd} {nm} (n={ok.sum()}): R 당일 {np.mean(top == 0):.1%} · R−1 {np.mean(top == -1):.1%} · R+1 {np.mean(top == 1):.1%} · 그 밖 {np.mean(np.abs(top) > 1):.1%} | 8~19세션 민 날: 당일 {np.mean(t2 == 0):.1%}")
    for sl in ("장전", "장중", "장후"):
        v = ev[(ev["rank"] <= 200) & (ev.kind == "정기") & (ev.slot == sl) & (ev.iR >= 25) & (ev.iR + 5 < len(D))]
        W = np.stack([ab[v.iR + k, v.j] for k in range(-5, 6)], 1)
        top = W[np.isfinite(W).all(1)].argmax(1) - 5
        log(f"    {sl} n={len(top)}: R−1 {np.mean(top == -1):.1%} · R {np.mean(top == 0):.1%} · R+1 {np.mean(top == 1):.1%}")

    # 날짜 어림: 지난해 같은 분기 발표일 + 364일
    log("\n[7] 미리 어림한 날짜(지난해 같은 분기의 정기 발표일 + 364일)의 오차 — 앞으로의 발표 일정 자료는 DB 에 없다")
    for N in (50, 200):
        v = ev[(ev["rank"] <= N) & (ev.kind == "정기")]
        h = lib_ev.guess(v, e, D)
        ok = h >= 0
        d = v.i0.to_numpy()[ok] - h[ok]
        r = v.iR.to_numpy()[ok] - h[ok]
        log(f"  상위 {N}: 어림 가능 {ok.mean():.1%}(n={ok.sum()}) · 정확히 같은 세션 {np.mean(d == 0):.1%} · ±1 {np.mean(abs(d) <= 1):.1%} · ±3 {np.mean(abs(d) <= 3):.1%} · ±5 {np.mean(abs(d) <= 5):.1%} · 절대오차 중앙 {np.median(abs(d)):.0f} · 90% {np.percentile(abs(d), 90):.0f}세션")
        for a, b in ((1, 1), (1, 3), (3, 3), (5, 5)):
            log(f"    어림일 −{a} 종가에 팔고 +{b} 종가에 다시 사면 실제 반응이 그 안에 드는 비율 {np.mean((r > -a) & (r <= b)):.1%}")
    ev.drop(columns=["et", "day", "rep"]).to_csv(OUT / "events_dates.csv", index=False, encoding="utf-8", lineterminator="\n")


if __name__ == "__main__":
    main()
