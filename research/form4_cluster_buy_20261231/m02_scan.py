# -*- coding: utf-8 -*-
"""m02_scan.py — SPEC.md 를 그대로 1회 재는 스크립트. 전부 표본 안 · 생존편향 미보정. DB 는 mode=ro.
사용: python m02_scan.py <정본 DB 폴더> [--dry]     --dry = 사건 수 · 달 수까지만(사건 뒤 수익을 읽지 않는다)"""
import csv
import math
import os
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

import lib_ev
import lib_px
from lib_ev import GROUPS
from lib_px import HS, LOSS, START, WIN

COST, SEED, NB, NCELL, NAN = 0.0050, 20261231, 20000, 24, float("nan")
BONF = (100 * 0.025 / NCELL, 100 * (1 - 0.025 / NCELL))
YRS = ("yr2324", "yr2025", "yr2026")
#       통계량 이름 → 사건 열
STAT = dict(M_win="xw", M_raw="x", MM_win="xM", W="dW", L="dL", A="A", W_M="dWM", L_M="dLM", A_M="AM", spx_raw="xspx")
JUDGED = ("M_win", "M_raw", "MM_win", "W_M", "L_M", "A_M")          # 판정에 쓰는 것(가짜 사건은 이것만)
TAG_MIX, TAG_SOLO = "규모 · 변동성 구성과 구분 안 됨", "단독 매수와 구분 안 됨"


# ── 구간 ──────────────────────────────────────────────────────────
@lru_cache(None)
def draws(n, b, nb):
    st = np.random.default_rng(SEED).integers(0, n, size=(nb, math.ceil(n / b)))
    idx = ((st[:, :, None] + np.arange(b)) % n).reshape(nb, -1)[:, :n]
    w = np.zeros((nb, n))
    np.add.at(w, (np.arange(nb)[:, None], idx), 1 / n)
    return w


def ci(x, nb=NB):
    """→ (95% 아래, 위, 보정 아래, 위). 블록 3 · 6 개월의 바깥쪽. 달이 12개 미만이면 NaN."""
    x = np.asarray(x, float)
    if len(x) < 12:
        return NAN, NAN, NAN, NAN
    q = np.array([np.percentile(draws(len(x), b, nb) @ x, [2.5, 97.5, *BONF]) for b in (3, 6)])
    return q[:, 0].min(), q[:, 1].max(), q[:, 2].min(), q[:, 3].max()


# ── 사건 ──────────────────────────────────────────────────────────
def attach(mk, sig, g):
    """신호 → 기간 · 가드 · 신고 단가를 통과한 사건. 수익은 붙이지 않는다."""
    rows, lost, Da = [], Counter(), np.array(mk.D)
    for s, F, n, usd, px in sig:
        i = int(np.searchsorted(Da, F.strftime("%Y%m%d"), side="right"))
        j = mk.sj.get(s)
        why = ("진입일없음" if i >= mk.nd else "기간전" if mk.D[i] < START else "시세없음" if j is None else "그날봉없음" if not (mk.has[i, j] and mk.has[i - 1, j]) else
               "가드탈락" if not mk.G[i, j] else "단가5미만" if px < 5 else None)
        if why:
            lost[why] += 1
        if not why or why == "단가5미만":
            rows.append(dict(group=g, symbol=s, filed=F.isoformat(), entry=mk.D[i], N=n, usd=usd, px=px, i=i, j=j))
    ev = pd.DataFrame(rows).sort_values(["entry", "symbol"]).reset_index(drop=True)
    return ev, lost


def outcome(mk, i, j, h):
    """사건 자리 (i, j) 마다 수익 · 초과 · 꼬리 → {열: 배열}. h 거래일이 안 찬 사건은 NaN."""
    u, m = mk.agg[h]
    r, w, c = mk.R[h][i, j], mk.Rw[h][i, j], mk.cell[i, j]
    no = np.isnan(r)
    W, L = np.where(no, np.nan, r >= WIN[h]), np.where(no, np.nan, r <= LOSS[h])
    um = {k: np.where(c >= 0, m[k][i, np.maximum(c, 0)], np.nan) for k in m}
    o = dict(r=r, x=r - u["U"][i], xw=w - u["Uw"][i], xM=w - um["Uw"], dW=W - u["pW"][i], dL=L - u["pL"][i], dWM=W - um["pW"], dLM=L - um["pL"], xspx=r - u["spx"][i],
             W=W, L=L, pW=u["pW"][i], pL=u["pL"][i], pWM=um["pW"], pLM=um["pL"], hi=np.where(no, np.nan, r >= u["q95"][i]), lo=np.where(no, np.nan, r <= u["q5"][i]))
    o["A"], o["AM"] = o["dW"] - o["dL"], o["dWM"] - o["dLM"]
    o.update({f"uq{q}": u[f"q{q}"][i] for q in (5, 25, 50, 75, 95)})
    return o


def keep_months(mk, i, r):
    """→ (남는 사건 자리, 사건마다의 달 번호, 달 이름). 사건 5건 이상인 달만."""
    mon = mk.month[i]
    n = Counter(mon[~np.isnan(r)])
    names = sorted(m for m in n if n[m] >= 5)
    pos = {m: k for k, m in enumerate(names)}
    k = np.flatnonzero(np.array([m in pos for m in mon], bool) & ~np.isnan(r))
    return k, np.array([pos[m] for m in mon[k]], int), names


def cell(mk, i, j, h, stats=tuple(STAT), nb=NB):
    """→ (통계량, {이름: 달별 Series}, 남은 사건 자리, 사건 열)."""
    o = outcome(mk, i, j, h)
    k, code, names = keep_months(mk, i, o["r"])
    res, by = dict(n_events=len(k), n_months=len(names)), {}
    for s in stats:
        v = o[STAT[s]][k]
        ok = ~np.isnan(v)
        n = np.bincount(code[ok], minlength=len(names))
        with np.errstate(invalid="ignore", divide="ignore"):
            x = pd.Series(np.bincount(code[ok], v[ok], len(names)) / n, index=names).dropna()
        by[s] = x
        a, b, c, d = ci(x.to_numpy(), nb)
        res[s], res[s + "_lo95"], res[s + "_hi95"] = x.mean(), a, b
        if s in ("M_win", "A_M"):
            res[s + "_lob"], res[s + "_hib"] = c, d
    x = by["M_win"]
    lab = np.array(["yr2324" if m < "202501" else "yr" + m[:4] for m in x.index])
    for y in YRS:
        res[y] = x[lab == y].mean() if (lab == y).any() else NAN
    return res, by, k, o


def describe(k, o):
    f = {c: v[k] for c, v in o.items()}
    res = dict(hit0=(f["r"] > 0).mean(), hitU=(f["x"] > 0).mean(), hitS=(f["xspx"] > 0).mean(), pooled_raw=f["x"].mean(), pooled_win=f["xw"].mean(), pooled_ex5=np.sort(f["x"])[:-5].mean(),
               W_rate=f["W"].mean(), W_base=f["pW"].mean(), W_baseM=np.nanmean(f["pWM"]), L_rate=f["L"].mean(), L_base=f["pL"].mean(), L_baseM=np.nanmean(f["pLM"]), rel_hi=f["hi"].mean() - 0.05, rel_lo=f["lo"].mean() - 0.05)
    for q in (5, 25, 50, 75, 95):
        res[f"q{q}"], res[f"uq{q}"] = np.percentile(f["r"], q), f[f"uq{q}"].mean()
    return res


# ── 판정(SPEC §5) ─────────────────────────────────────────────────
def judge(c, d=None):
    """c = 칸 통계량, d = 단독과의 차이 {'M_win': (점, 95% 아래, …), 'A_M': …} — 단독 묶음이면 None. → (평균 칸, 꼬리 칸, 평균 꼬리표, 꼬리 꼬리표, 초안 조건)"""
    lo, raw_ok = c["M_win_lo95"], c["M_raw"] > COST
    if c["M_win_hi95"] < 0:
        m = "해로움"
    elif c["M_win_lob"] > COST and raw_ok and all(c[y] > COST for y in YRS) and (d is None or d["M_win"][1] > 0):
        m = "통과"
    elif lo > COST:
        m = "기움" if raw_ok else "원 수익과 어긋남"
    elif lo > 0:
        m = "비용 전에만 양(+)"
    else:
        m = "비용 뒤 음(-)" if c["M_win_hi95"] < COST else "근거 없음"
    if c["A_M_hi95"] < 0:
        t = "거꾸로"
    elif c["W_M_lo95"] > 0 and c["L_M"] > 0:
        t = "복권형"
    elif c["A_M_lob"] > 0 and c["W_M_lo95"] > 0 and (d is None or d["A_M"][1] > 0):
        t = "통과"
    elif c["A_M_lo95"] > 0:
        t = "기움" if c["W_M_lo95"] > 0 else "급락이 적음(우측 꼬리 아님)"
    else:
        t = "근거 없음"
    plus = m in ("통과", "기움", "원 수익과 어긋남", "비용 전에만 양(+)")
    tm = [TAG_MIX] * (plus and not c["MM_win_lo95"] > 0) + [TAG_SOLO] * bool(plus and d and not d["M_win"][1] > 0)
    tt = [TAG_SOLO] * bool(t in ("통과", "기움", "급락이 적음(우측 꼬리 아님)") and d and not d["A_M"][1] > 0)
    go = bool(d) and m in ("통과", "기움") and t in ("통과", "기움") and c["MM_win_lo95"] > 0 and d["M_win"][0] > 0 and d["A_M"][0] > 0
    return m, t, " · ".join(tm), " · ".join(tt), go


def diff(a, b, nb=NB):
    z = (a - b).dropna()
    return (z.mean(), *ci(z.to_numpy(), nb)[:2], len(z))


def run_all(mk, pos, stats, nb):
    """{묶음: (i, j)} → 칸 · 달별 값 · 차이 · 판정."""
    C = {(g, h): cell(mk, *pos[g], h, stats, nb) for g in GROUPS for h in HS}
    D = {(g, h): {s: diff(C[g, h][1][s], C["S1", h][1][s], nb) for s in stats if s in ("M_win", "W_M", "L_M", "A_M")} for g in GROUPS[1:] for h in HS}
    return C, D, {k: judge(C[k][0], D.get(k)) for k in C}


# ── 실행 ──────────────────────────────────────────────────────────
def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    src, here, dry = Path(sys.argv[1]), Path(__file__).resolve().parent, "--dry" in sys.argv
    out = Path(os.environ.get("OUT_DIR") or here / "out")
    fh = open(out / ("dry_log.txt" if dry else "run_log.txt"), "w", encoding="utf-8", newline="\n")

    def log(*a):
        print(*a, flush=True)
        print(*a, file=fh, flush=True)
    log(f"SPEC.md sha256 {lib_px.sha256(here / 'SPEC.md')} · 전부 표본 안 · 생존편향 미보정")
    mk = lib_px.Market(src, log)
    mk.month = np.array([d[:6] for d in mk.D])
    sig = lib_ev.signals(src, log)
    wide, evs, lost = {}, {}, {}
    for g in GROUPS:
        wide[g], lost[g] = attach(mk, sig[g], g)
        evs[g] = e = wide[g][wide[g].px >= 5].reset_index(drop=True)
        x, n = lost[g], len(e)
        miss, tot = x["시세없음"] + x["그날봉없음"], n + sum(x[k] for k in ("시세없음", "그날봉없음", "가드탈락", "단가5미만"))
        top = np.mean(mk.cell[e.i, e.j] % 5 == 4)
        log(f"{g}: 신호 {len(sig[g]):,} → 사건 {n:,}({e.entry.iloc[0]} ~ {e.entry.iloc[-1]}) · 빠진 까닭 {dict(x)} · 시세가 없어 못 잰 비율 {miss / tot:.1%} · 변동성 최상 5분위 {top:.0%} · 진입일당 중앙 {e.groupby('i').size().median():.0f} 최대 {e.groupby('i').size().max()}")
        for h in HS:
            nm = e[e.i + h < mk.nd].groupby(e.entry.str[:6]).size()
            nm = nm[nm >= 5]
            log(f"   h{h}: 5건 이상인 달 {len(nm)} ({nm.index.min()} ~ {nm.index.max()}) · 겹치지 않는 {h}거래일 창 약 {(e.i.max() - e.i.min() + h) // h}개")
    if dry:
        return
    P = {g: (e.i.to_numpy(), e.j.to_numpy()) for g, e in evs.items()}
    C, DF, V = run_all(mk, P, tuple(STAT), NB)
    cells = {k: {**v[0], **describe(v[2], v[3])} for k, v in C.items()}

    allev, monthly = [], []
    for g, e in evs.items():
        e = e.drop(columns=["i", "j"])
        for h in HS:
            for k in ("r", "x", "xw", "xM", "xspx"):
                e[f"{k}{h}"] = C[g, h][3][k]
            _, by, k, _ = C[g, h]
            cnt = Counter(mk.month[P[g][0][k]])
            monthly += [dict(group=g, h=h, month=m, n=cnt[m], **{s: by[s].get(m) for s in STAT}) for m in by["M_win"].index]
        allev.append(e)
    csvs = dict(index=False, encoding="utf-8", lineterminator="\n")
    pd.concat(allev).to_csv(out / "events.csv", float_format="%.6g", **csvs)
    pd.DataFrame(monthly).to_csv(out / "monthly.csv", float_format="%.8g", **csvs)
    pd.DataFrame([dict(group=g, h=h, mean=v[0], tail=v[1], mean_tag=v[2], tail_tag=v[3], draft=v[4]) for (g, h), v in V.items()]).to_csv(out / "verdict.csv", **csvs)

    k2, s1 = evs["K2"], evs["S1"]
    shapes = {}
    for name, e in (("K2[공시 2026-04 이후]", k2[k2.filed >= "2026-04-01"]), ("S1[공시 2026-04 이후]", s1[s1.filed >= "2026-04-01"]), ("K2[금액 50만$ 이상]", k2[k2.usd >= 500_000]), ("K2[신고단가 조건 없음]", wide["K2"])):
        for h in HS:
            shapes[name, h] = cell(mk, e.i.to_numpy(), e.j.to_numpy(), h)[0]
    with open(out / "cells.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(("group", "h", "stat", "value"))
        for (g, h), c in [*cells.items(), *shapes.items()]:
            w.writerows((g, h, s, repr(float(v))) for s, v in c.items())
        for (g, h), d in DF.items():
            w.writerows((f"{g}-S1", h, s + t, repr(float(x))) for s, v in d.items() for t, x in zip(("", "_lo95", "_hi95", "_n_months"), v))

    pc = lambda v: f"{100 * v:+.2f}"
    rng = lambda c, s: f"{pc(c[s])} [{pc(c[s + '_lo95'])}, {pc(c[s + '_hi95'])}]"
    log("\n[평균 초과, %p, 비용 0] | 사건 · 달 | 윈저화(U 대비) · 보정 | 원 | 같은 칸 대비(윈) | SPX 대비(원) | 2023-24 · 2025 · 2026 | 판정")
    for (g, h), c in cells.items():
        log(f"{g} h{h} | {c['n_events']} · {c['n_months']} | {rng(c, 'M_win')} · [{pc(c['M_win_lob'])}, {pc(c['M_win_hib'])}] | {rng(c, 'M_raw')} | {rng(c, 'MM_win')} | {rng(c, 'spx_raw')} | {pc(c['yr2324'])} {pc(c['yr2025'])} {pc(c['yr2026'])} | {V[g, h][0]} ({V[g, h][2]})")
    log("\n[꼬리, %p] | 급등 비율(전체 · 같은 칸 기준) | 급락 비율(전체 · 같은 칸 기준) | 같은 칸 대비 dW | dL | A · 보정 | 전체 대비 dW | dL | A | 위 · 아래 5% 자리 | 판정")
    for (g, h), c in cells.items():
        log(f"{g} h{h} | {c['W_rate']:.2%}({c['W_base']:.2%} · {c['W_baseM']:.2%}) | {c['L_rate']:.2%}({c['L_base']:.2%} · {c['L_baseM']:.2%}) | {rng(c, 'W_M')} | {rng(c, 'L_M')} | {rng(c, 'A_M')} · [{pc(c['A_M_lob'])}, {pc(c['A_M_hib'])}]"
            f" | {rng(c, 'W')} | {rng(c, 'L')} | {rng(c, 'A')} | {pc(c['rel_hi'])} {pc(c['rel_lo'])} | {V[g, h][1]} ({V[g, h][3]})")
    log("\n[분포, %] | 사건 5 · 25 · 50 · 75 · 95% | 같은 날 유니버스 | 오른 비율 · 유니버스 평균보다 · SPX 보다 | 풀 초과(원) · 큰 5건 빼면")
    for (g, h), c in cells.items():
        five = lambda p: " · ".join(f"{100 * c[f'{p}{q}']:.1f}" for q in (5, 25, 50, 75, 95))
        log(f"{g} h{h} | {five('q')} | {five('uq')} | {c['hit0']:.1%} · {c['hitU']:.1%} · {c['hitS']:.1%} | {pc(c['pooled_raw'])} · {pc(c['pooled_ex5'])}")
    log("\n[단독과의 차이, %p]")
    for (g, h), d in DF.items():
        log(f"{g}-S1 h{h} | " + " | ".join(f"{s} {pc(v[0])} [{pc(v[1])}, {pc(v[2])}]" for s, v in d.items()) + f" | 달 {d['M_win'][3]}")
    log("\n[모양 — 판정 없음, 달이 12개 미만이면 구간 없음]")
    for (g, h), c in shapes.items():
        log(f"{g} h{h} | {c['n_events']} · {c['n_months']} | M_win {rng(c, 'M_win')} | M_raw {pc(c['M_raw'])} | A_M {rng(c, 'A_M')}")
    log("\n[생존편향 손익분기] 시세가 없어 못 잰 사건의 평균 초과가 이 값이면 풀 평균(윈저화)이 0 이 된다")
    for (g, h), c in cells.items():
        miss = lost[g]["시세없음"] + lost[g]["그날봉없음"]
        log(f"{g} h{h}: 못 잰 {miss}건 · 잰 {c['n_events']}건 · 풀 평균 {pc(c['pooled_win'])} → {pc(-c['pooled_win'] * c['n_events'] / miss) if miss else '-'}%p")
    log("\n[가격 오류 점검] 보유 구간 안에 이웃한 봉이 5배 이상 · 1/5 이하로 뛴 사건")
    for (g, h), (_, _, k, o) in C.items():
        i, j = P[g]
        path = mk.Cff[i[k][:, None] + np.arange(h + 1), j[k][:, None]]
        z = path[:, 1:] / path[:, :-1]
        bad = np.flatnonzero((z.max(1) >= 5) | (z.min(1) <= 0.2))
        if len(bad):
            left = np.delete(np.arange(len(i)), k[bad])
            c = cell(mk, i[left], j[left], h)[0]
            log(f"{g} h{h}: {[(evs[g].symbol[q], evs[g].entry[q], round(float(o['r'][q]), 2)) for q in k[bad]]} → 빼면 M_raw {pc(c['M_raw'])} · M_win {rng(c, 'M_win')} · A_M {rng(c, 'A_M')}")

    # 가짜 사건(SPEC §6)
    prow, names, drafts = [], Counter(), 0
    pool, spot = {}, {}
    for g in GROUPS:
        for a, b in zip(*P[g]):
            q = mk.cell[a, b]
            if (a, q) not in pool:
                pool[a, q] = np.flatnonzero(mk.cell[a] == q) if q >= 0 else np.flatnonzero(mk.G[a])
        ps = [pool[a, mk.cell[a, b]] for a, b in zip(*P[g])]
        size = np.array([len(p) for p in ps])
        spot[g] = np.concatenate(ps), np.cumsum(size) - size, size
    for kk in range(200):
        r0 = np.random.default_rng(20270101 + kk)
        fake = {}
        for g in GROUPS:
            i, j = P[g]
            flat, start, size = spot[g]
            fake[g] = (i, flat[start + (r0.random(len(i)) * size).astype(int)])
        c, _, v = run_all(mk, fake, JUDGED, 2000)
        drafts += any(x[4] for x in v.values())
        for (g, h), x in v.items():
            names[g, h, "평균", x[0]] += 1
            names[g, h, "꼬리", x[1]] += 1
            prow.append(dict(k=kk, group=g, h=h, mean=x[0], tail=x[1], draft=x[4], M_win=c[g, h][0]["M_win"], A_M=c[g, h][0]["A_M"]))
    pl = pd.DataFrame(prow)
    pl.to_csv(out / "placebo.csv", float_format="%.6g", **csvs)
    log(f"\n[가짜 사건 200벌 — 같은 날 같은 칸] 군집 9칸 중 하나라도 초안 조건 만족 {drafts / 200:.1%}")
    for (g, h), q in pl.groupby(["group", "h"], sort=False):
        s1_, s2_ = q.M_win.std(), q.A_M.std()
        say = lambda col, kind: " ".join(f"{n} {names[g, h, col, n] / 2:.1f}%" for n in kind if names[g, h, col, n])
        log(f"{g} h{h} | M_win 평균 {pc(q.M_win.mean())} sd {100 * s1_:.2f} 필요한 크기 {100 * (COST + 2.8 * s1_):.1f} | A_M sd {100 * s2_:.2f} 필요한 크기 {280 * s2_:.1f} | "
            + say("평균", ("해로움", "통과", "기움", "원 수익과 어긋남", "비용 전에만 양(+)", "비용 뒤 음(-)")) + " | " + say("꼬리", ("거꾸로", "복권형", "통과", "기움", "급락이 적음(우측 꼬리 아님)")))
    go = [k for k, v in V.items() if v[4]]
    log(f"\n초안 조건(SPEC §5)을 만족한 칸: {go or '없음 → 보류'}")
    fh.close()


if __name__ == "__main__":
    main()
