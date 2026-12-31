# -*- coding: utf-8 -*-
"""m02_scan.py — SPEC.md 를 그대로 1회 재는 스크립트. 전부 표본 안 · 생존편향 미보정. DB 는 mode=ro. form4_cluster_buy_20261231/m02_scan.py 를 바탕으로 고쳤다.
사용: python m02_scan.py <정본 DB 폴더> [--dry]     --dry = 사건 수 · 달 수까지만(사건 뒤 수익을 읽지 않는다)
환경: PX_CACHE(시세 읽기 캐시 파일, 선택) · OUT_DIR(산출 폴더, 기본 out)"""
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
from lib_px import HS, LOSS, LOSS_S, START, WIN, WIN_S

COST, SEED, NB, NCELL, NAN = 0.0050, 20261231, 20000, 18, float("nan")
CTRL, SIGNAL = "O", ("A", "AK", "B")
NAME = dict(A="1.01 중요 계약", AK="1.01 자금 조달 뺀 것", B="8.01 기타 사건", O="대조: 그 밖의 8-K")
BONF = (100 * 0.025 / NCELL, 100 * (1 - 0.025 / NCELL))
YRS, YRA = ("yr2324", "yr2025", "yr2026"), ("yrA2324", "yrA2025", "yrA2026")      # 윈저화 평균 / 같은 칸 대비 비대칭
#       통계량 이름 → 사건 열.  _M = 진입 전날 같은 칸 대비, _D = 진입일 값으로 나눈 같은 칸 대비, s = 줄인 문턱
STAT = dict(M_win="xw", M_raw="x", MM_win="xM", W="dW", L="dL", A="A", W_M="dWM", L_M="dLM", A_M="AM", W_D="dWD", L_D="dLD", A_D="AD", MD_win="xD", Ws_M="dWsM", Ls_M="dLsM", As_M="AsM", spx_raw="xspx")
JUDGED = ("M_win", "M_raw", "MM_win", "W_M", "L_M", "A_M", "W_D", "spx_raw")      # 판정 · 초안 조건에 쓰는 것(가짜 사건은 이것만)
PAIRED = ("M_win", "W_M", "L_M", "A_M")
TAG_MIX, TAG_CTRL = "규모 · 변동성 구성과 구분 안 됨", "다른 8-K 와 구분 안 됨"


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
def attach(mk, sig, tk, G):
    """신호 → 기간 · 종목 · 가드를 통과한 사건. 수익은 붙이지 않는다."""
    rows, lost, Da = [], Counter(), np.array(mk.D)
    for cik, a in sig:
        i, js = int(np.searchsorted(Da, a, side="right")), tk.get(cik, ())
        if i >= mk.nd or mk.D[i] < START:
            lost["기간밖"] += 1
            continue
        ok = [j for j in js if G[i, j]]
        if ok:
            j = max(ok, key=lambda j: (mk.A20[i - 1, j], -j))
            rows.append(dict(cik=cik, symbol=mk.syms[j], accepted=a, entry=mk.D[i], fac=mk.FAC[i - 1, j], i=i, j=j))
        else:
            lost["종목코드없음" if not js else "그날봉없음" if not any(mk.has[i, j] and mk.has[i - 1, j] for j in js) else "가드탈락"] += 1
    return pd.DataFrame(rows).sort_values(["entry", "symbol"]).reset_index(drop=True), lost


def outcome(mk, i, j, h):
    """사건 자리 (i, j) 마다 수익 · 초과 · 꼬리 → {열: 배열}. h 거래일이 안 찬 사건은 NaN."""
    u, m, md = mk.agg[h]
    r, w = mk.R[h][i, j], mk.Rw[h][i, j]
    no = np.isnan(r)
    hit = lambda x: np.where(no, np.nan, x)
    W, L, Ws, Ls = hit(r >= WIN), hit(r <= LOSS), hit(r >= WIN_S[h]), hit(r <= LOSS_S[h])
    um, ud = ({k: np.where(c >= 0, t[k][i, np.maximum(c, 0)], np.nan) for k in t} for c, t in ((mk.cell[i, j], m), (mk.cellD[i, j], md)))
    o = dict(r=r, x=r - u["U"][i], xw=w - u["Uw"][i], xM=w - um["Uw"], xD=w - ud["Uw"], dW=W - u["pW"][i], dL=L - u["pL"][i], dWM=W - um["pW"], dLM=L - um["pL"], dWD=W - ud["pW"], dLD=L - ud["pL"],
             dWsM=Ws - um["pWs"], dLsM=Ls - um["pLs"], xspx=r - u["spx"][i], W=W, L=L, Ws=Ws, Ls=Ls, pW=u["pW"][i], pL=u["pL"][i], pWM=um["pW"], pLM=um["pL"], pWsM=um["pWs"], pLsM=um["pLs"])
    o["A"], o["AM"], o["AD"], o["AsM"] = o["dW"] - o["dL"], o["dWM"] - o["dLM"], o["dWD"] - o["dLD"], o["dWsM"] - o["dLsM"]
    o.update({f"uq{q}": u[f"q{q}"][i] for q in (5, 25, 50, 75, 95)})
    return o


def full_months(mk, h):
    """h 거래일이 닫힌 진입일이 10일 이상인 달."""
    n = Counter(mk.month[mk.i0:mk.nd - h])
    return {m for m in n if n[m] >= 10}


def keep_months(mk, i, r, h):
    """→ (남는 사건 자리, 사건마다의 달 번호, 달 이름). 사건 5건 이상이고 닫힌 진입일이 10일 이상인 달만."""
    mon, full = mk.month[i], full_months(mk, h)
    n = Counter(mon[~np.isnan(r)])
    names = sorted(m for m in n if n[m] >= 5 and m in full)
    pos = {m: k for k, m in enumerate(names)}
    k = np.flatnonzero(np.array([m in pos for m in mon], bool) & ~np.isnan(r))
    return k, np.array([pos[m] for m in mon[k]], int), names


def cell(mk, i, j, h, stats=tuple(STAT), nb=NB):
    """→ (통계량, {이름: 달별 Series}, 남은 사건 자리, 사건 열)."""
    o = outcome(mk, i, j, h)
    k, code, names = keep_months(mk, i, o["r"], h)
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
    for s, names_ in (("M_win", YRS), ("A_M", YRA)):
        x = by[s]
        lab = np.array(["2324" if m < "202501" else m[:4] for m in x.index])
        for y in names_:
            res[y] = x[lab == y[-4:]].mean() if (lab == y[-4:]).any() else NAN
    return res, by, k, o


def describe(k, o):
    f = {c: v[k] for c, v in o.items()}
    res = dict(hit0=(f["r"] > 0).mean(), hitU=(f["x"] > 0).mean(), hitS=(f["xspx"] > 0).mean(), pooled_raw=f["x"].mean(), pooled_win=f["xw"].mean(), pooled_ex5=np.sort(f["x"])[:-5].mean(), W_n=f["W"].sum(), L_n=f["L"].sum())
    for a, b, c in (("W", "pW", "pWM"), ("L", "pL", "pLM")):
        res.update({f"{a}_rate": f[a].mean(), f"{a}_base": f[b].mean(), f"{a}_baseM": np.nanmean(f[c])})
    res.update(Ws_rate=f["Ws"].mean(), Ws_baseM=np.nanmean(f["pWsM"]), Ls_rate=f["Ls"].mean(), Ls_baseM=np.nanmean(f["pLsM"]))
    for q in (5, 25, 50, 75, 95):
        res[f"q{q}"], res[f"uq{q}"] = np.percentile(f["r"], q), f[f"uq{q}"].mean()
    return res


# ── 판정(SPEC §5) ─────────────────────────────────────────────────
def judge(c, d=None):
    """c = 칸 통계량, d = 대조와의 차이 {'M_win': (점, 95% 아래, …), 'A_M': …} — 대조 묶음이면 None. → (평균 칸, 꼬리 칸, 평균 꼬리표, 꼬리 꼬리표, 초안 조건)"""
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
    elif c["W_M_lo95"] > 0 and c["L_M_lo95"] > 0:
        t = "복권형"
    elif c["A_M_lob"] > 0 and c["W_M_lo95"] > 0 and (d is None or d["A_M"][1] > 0):
        t = "통과"
    elif c["A_M_lo95"] > 0:
        t = "기움" if c["W_M_lo95"] > 0 else "급락이 적음(우측 꼬리 아님)"
    else:
        t = "급등만 늘고 비대칭은 구분 안 됨" if c["W_M_lo95"] > 0 else "근거 없음"
    plus = m in ("통과", "기움", "원 수익과 어긋남", "비용 전에만 양(+)")
    tm = [TAG_MIX] * (plus and not c["MM_win_lo95"] > 0) + [TAG_CTRL] * bool(plus and d and not d["M_win"][1] > 0)
    tt = [TAG_CTRL] * bool(t in ("통과", "기움", "급락이 적음(우측 꼬리 아님)") and d and not d["A_M"][1] > 0)
    go = bool(d) and m in ("통과", "기움") and t in ("통과", "기움") and c["MM_win_lo95"] > 0 and d["M_win"][0] > 0 and d["A_M"][1] > 0 and c["W_D_lo95"] > 0 and c["spx_raw"] > COST and all(c[y] > COST for y in YRS) and all(c[y] > 0 for y in YRA)
    return m, t, " · ".join(tm), " · ".join(tt), go


def diff(a, b, nb=NB):
    z = (a - b).dropna()
    return (z.mean(), *ci(z.to_numpy(), nb)[:2], len(z))


def run_all(mk, pos, stats, nb):
    """{묶음: (i, j)} → 칸 · 달별 값 · 차이 · 판정."""
    C = {(g, h): cell(mk, *pos[g], h, stats, nb) for g in GROUPS for h in HS}
    D = {(g, h): {s: diff(C[g, h][1][s], C[CTRL, h][1][s], nb) for s in PAIRED} for g in SIGNAL for h in HS}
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
    now, fix = lib_px.sha256(here / "SPEC.md"), here / "SPEC.sha256"
    log(f"SPEC.md sha256 {now} · 전부 표본 안 · 생존편향 미보정")
    if not dry and os.environ.get("SYNTHETIC") != "1" and not (fix.exists() and fix.read_text(encoding="utf-8").startswith(now)):
        raise SystemExit("SPEC.sha256 이 없거나 다르다 — 고정된 명세로만 수익을 연다")
    mk = lib_px.Market(src, log, returns=not dry)
    sig, tk = lib_ev.signals(src, log), lib_ev.tickers(src, mk.sj)
    cellp = mk.cells(mk.G, 1)
    evs, lost = {}, {}
    for g in GROUPS:
        evs[g], lost[g] = attach(mk, sig[g], tk, mk.G)
        e, x = evs[g], lost[g]
        n, q = len(e), cellp[e.i, e.j]
        log(f"{g}({NAME[g]}): 신호 {len(sig[g]):,} → 사건 {n:,}({e.entry.iloc[0]} ~ {e.entry.iloc[-1]}) · 종목 {e.symbol.nunique():,} · 빠진 까닭 {dict(x)} · 종목코드나 봉이 없어 못 잰 비율 {(x['종목코드없음'] + x['그날봉없음']) / (n + sum(x.values()) - x['기간밖']):.1%}"
            f" · 변동성 최상 5분위 {np.mean(q % 5 == 4):.0%} · 거래대금 최하 5분위 {np.mean(q // 5 == 0):.0%} · 뒤에 병합한 종목(2.5배 이상) {np.mean(e.fac >= 2.5):.1%} · 배수를 그 기간에서 못 구한 것 {np.mean(~mk.fac_known[e.i - 1, e.j]):.1%} · 진입일당 중앙 {e.groupby('i').size().median():.0f} 최대 {e.groupby('i').size().max()}")
        for h in HS:
            nm = e[e.i + h < mk.nd].groupby(e.entry.str[:6]).size()
            use = nm[(nm >= 5) & nm.index.isin(full_months(mk, h))]
            log(f"   h{h}: 쓰는 사건 {use.sum():,} · 쓰는 달 {len(use)}({use.index.min()} ~ {use.index.max()}) · 빠진 달 {nm.drop(use.index).to_dict()} · 겹치지 않는 {h}거래일 창 약 {(e.i.max() - e.i.min() + h) // h}개")
    a = {g: set(zip(evs[g].cik, evs[g].entry)) for g in GROUPS}
    log("같은 회사 · 같은 진입일이 겹치는 사건:", {f"{x}∩{y}": len(a[x] & a[y]) for x, y in (("A", "AK"), ("A", "B"), ("AK", "B"), ("O", "A"), ("O", "B"))})
    if dry:
        return
    P = {g: (e.i.to_numpy(), e.j.to_numpy()) for g, e in evs.items()}
    C, DF, V = run_all(mk, P, tuple(STAT), NB)
    cells = {k: {**v[0], **describe(v[2], v[3])} for k, v in C.items()}

    allev, monthly = [], []
    for g, e in evs.items():
        e = e.drop(columns=["i", "j"])
        e.insert(0, "group", g)
        for h in HS:
            for k in ("r", "x", "xw", "xM", "xspx"):
                e[f"{k}{h}"] = C[g, h][3][k]
            _, by, k, _ = C[g, h]
            cnt = Counter(mk.month[P[g][0][k]])
            monthly += [dict(group=g, h=h, month=m, n=cnt[m], **{s: by[s].get(m) for s in STAT}) for m in by["M_win"].index]
        allev.append(e)
    csvs = dict(index=False, encoding="utf-8", lineterminator="\n")
    pd.concat(allev).to_csv(out / "events.csv", float_format="%.5g", **csvs)
    pd.DataFrame(monthly).to_csv(out / "monthly.csv", float_format="%.8g", **csvs)
    pd.DataFrame([dict(group=g, h=h, mean=v[0], tail=v[1], mean_tag=v[2], tail_tag=v[3], draft=v[4]) for (g, h), v in V.items()]).to_csv(out / "verdict.csv", **csvs)

    # 모양(판정 없음)
    shapes = {}
    c = lib_px.ro(src, "us_ohlcv.db")
    rec = {}
    for d, s in c.execute("SELECT date, symbol FROM score_daily WHERE model='us_mus_v0'"):
        rec.setdefault(d, set()).add(s)
    c.close()
    for g in GROUPS:
        e = evs[g]
        big = e[mk.cell[e.i, e.j] // 5 >= 3]
        live = e[[mk.D[i - 1] in rec and s in rec[mk.D[i - 1]] for i, s in zip(e.i, e.symbol)]]
        for name, x in (("거래대금 상위 40%", big), ("그날 기록 유니버스", live)):
            for h in HS:
                shapes[f"{g}[{name}]", h] = cell(mk, x.i.to_numpy(), x.j.to_numpy(), h)[0]
    pc = lambda v: f"{100 * v:+.2f}"
    rng = lambda c, s: f"{pc(c[s])} [{pc(c[s + '_lo95'])}, {pc(c[s + '_hi95'])}]"
    log("\n[평균 초과, %p, 비용 0] | 사건 · 달 | 윈저화(U 대비) · 보정 | 원 | 같은 칸 대비(윈) | 진입일 칸 대비(윈) | SPX 대비(원) | 2023-24 · 2025 · 2026 | 판정")
    for (g, h), c in cells.items():
        log(f"{g} h{h} | {c['n_events']} · {c['n_months']} | {rng(c, 'M_win')} · [{pc(c['M_win_lob'])}, {pc(c['M_win_hib'])}] | {rng(c, 'M_raw')} | {rng(c, 'MM_win')} | {rng(c, 'MD_win')} | {rng(c, 'spx_raw')} | {pc(c['yr2324'])} {pc(c['yr2025'])} {pc(c['yr2026'])} | {V[g, h][0]} ({V[g, h][2]})")
    log("\n[꼬리 +50% / −40%, %p] | 급등 비율(건수, 전체 · 같은 칸 기준) | 급락 비율(건수, 전체 · 같은 칸 기준) | 같은 칸 대비 dW | dL | A · 보정 | 진입일 칸 대비 dW | dL | A | 전체 대비 dW | dL | A | A 의 2023-24 · 2025 · 2026 | 판정")
    for (g, h), c in cells.items():
        log(f"{g} h{h} | {c['W_rate']:.2%}({c['W_n']:.0f}, {c['W_base']:.2%} · {c['W_baseM']:.2%}) | {c['L_rate']:.2%}({c['L_n']:.0f}, {c['L_base']:.2%} · {c['L_baseM']:.2%}) | {rng(c, 'W_M')} | {rng(c, 'L_M')} | {rng(c, 'A_M')} · [{pc(c['A_M_lob'])}, {pc(c['A_M_hib'])}]"
            f" | {rng(c, 'W_D')} | {rng(c, 'L_D')} | {rng(c, 'A_D')} | {rng(c, 'W')} | {rng(c, 'L')} | {rng(c, 'A')} | {pc(c['yrA2324'])} {pc(c['yrA2025'])} {pc(c['yrA2026'])} | {V[g, h][1]} ({V[g, h][3]})")
    log("\n[줄인 문턱(20일 +30/−25 · 40일 +40/−33), 판정 없음] | 급등 비율(같은 칸) | 급락 비율(같은 칸) | dW | dL | A")
    for (g, h), c in cells.items():
        log(f"{g} h{h} | {c['Ws_rate']:.2%}({c['Ws_baseM']:.2%}) | {c['Ls_rate']:.2%}({c['Ls_baseM']:.2%}) | {rng(c, 'Ws_M')} | {rng(c, 'Ls_M')} | {rng(c, 'As_M')}")
    log("\n[분포, %] | 사건 5 · 25 · 50 · 75 · 95% | 같은 날 유니버스 | 오른 비율 · 유니버스 평균보다 · SPX 보다 | 풀 초과(원) · 큰 5건 빼면")
    for (g, h), c in cells.items():
        five = lambda p: " · ".join(f"{100 * c[f'{p}{q}']:.1f}" for q in (5, 25, 50, 75, 95))
        log(f"{g} h{h} | {five('q')} | {five('uq')} | {c['hit0']:.1%} · {c['hitU']:.1%} · {c['hitS']:.1%} | {pc(c['pooled_raw'])} · {pc(c['pooled_ex5'])}")
    log("\n[대조(그 밖의 8-K)와의 차이, %p]")
    for (g, h), d in DF.items():
        log(f"{g}-{CTRL} h{h} | " + " | ".join(f"{s} {pc(v[0])} [{pc(v[1])}, {pc(v[2])}]" for s, v in d.items()) + f" | 달 {d['M_win'][3]}")
    log("\n[생존편향 손익분기] 종목코드나 봉이 없어 못 잰 사건의 평균 초과가 이 값이면 풀 평균(윈저화)이 0 이 된다")
    for (g, h), c in cells.items():
        miss = lost[g]["종목코드없음"] + lost[g]["그날봉없음"]
        log(f"{g} h{h}: 못 잰 {miss}건(기간 전체) · 잰 {c['n_events']}건 · 풀 평균 {pc(c['pooled_win'])} → {pc(-c['pooled_win'] * c['n_events'] / miss) if miss else '-'}%p")
    log("\n[가격 오류 점검] 보유 구간 안에 이웃한 봉이 5배 이상 · 1/5 이하로 뛴 사건")
    for (g, h), (_, _, k, o) in C.items():
        i, j = P[g]
        path = mk.Cff[i[k][:, None] + np.arange(h + 1), j[k][:, None]]
        z = path[:, 1:] / path[:, :-1]
        bad = np.flatnonzero((z.max(1) >= 5) | (z.min(1) <= 0.2))
        if len(bad):
            left = np.delete(np.arange(len(i)), k[bad])
            c = cell(mk, i[left], j[left], h)[0]
            log(f"{g} h{h}: {[(evs[g].symbol[q], evs[g].entry[q], round(float(o['r'][q]), 2)) for q in k[bad]]} → 빼면 M_raw {pc(c['M_raw'])} · M_win {rng(c, 'M_win')} · W_M {rng(c, 'W_M')} · A_M {rng(c, 'A_M')}")

    # 가짜 사건(SPEC §6)
    prow, names, drafts, pool, spot = [], Counter(), 0, {}, {}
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
            flat, start, size = spot[g]
            fake[g] = (P[g][0], flat[start + (r0.random(len(size)) * size).astype(int)])
        c, _, v = run_all(mk, fake, JUDGED, 2000)
        drafts += any(x[4] for x in v.values())
        for (g, h), x in v.items():
            names[g, h, "평균", x[0]] += 1
            names[g, h, "꼬리", x[1]] += 1
            prow.append(dict(k=kk, group=g, h=h, mean=x[0], tail=x[1], draft=x[4], M_win=c[g, h][0]["M_win"], W_M=c[g, h][0]["W_M"], A_M=c[g, h][0]["A_M"]))
    pl = pd.DataFrame(prow)
    pl.to_csv(out / "placebo.csv", float_format="%.6g", **csvs)
    log(f"\n[가짜 사건 200벌 — 같은 날 같은 칸] 신호 9칸 중 하나라도 초안 조건 만족 {drafts / 200:.1%}")
    for (g, h), q in pl.groupby(["group", "h"], sort=False):
        s1, s2, s3 = q.M_win.std(), q.A_M.std(), q.W_M.std()
        say = lambda col, kind: " ".join(f"{n} {names[g, h, col, n] / 2:.1f}%" for n in kind if names[g, h, col, n])
        log(f"{g} h{h} | M_win 평균 {pc(q.M_win.mean())} sd {100 * s1:.2f} 필요한 크기 {100 * (COST + 2.8 * s1):.1f} | W_M sd {100 * s3:.2f} 필요한 크기 {280 * s3:.1f} | A_M sd {100 * s2:.2f} 필요한 크기 {280 * s2:.1f} | "
            + say("평균", ("해로움", "통과", "기움", "원 수익과 어긋남", "비용 전에만 양(+)", "비용 뒤 음(-)")) + " | " + say("꼬리", ("거꾸로", "복권형", "통과", "기움", "급락이 적음(우측 꼬리 아님)", "급등만 늘고 비대칭은 구분 안 됨")))

    # 모양 2: 비교군을 바꾸면 — 8-K 를 내는 회사끼리만 / 옛 가드(분할 반영 종가 $5). 행렬을 덮어쓰므로 맨 끝에 둔다
    for name, G in (("8-K 내는 회사끼리", mk.G & lib_ev.filers(src, mk, tk)), ("옛 가드", mk.Gold)):
        mk.build(G)
        for g in GROUPS:
            e = attach(mk, sig[g], tk, G)[0]
            for h in HS:
                shapes[f"{g}[{name}]", h] = cell(mk, e.i.to_numpy(), e.j.to_numpy(), h)[0]
    log("\n[모양 — 판정 없음, 달이 12개 미만이면 구간 없음]")
    for (g, h), c in shapes.items():
        log(f"{g} h{h} | {c['n_events']} · {c['n_months']} | M_win {rng(c, 'M_win')} | MM_win {rng(c, 'MM_win')} | spx {pc(c['spx_raw'])} | W_M {rng(c, 'W_M')} | L_M {rng(c, 'L_M')} | A_M {rng(c, 'A_M')}")
    with open(out / "cells.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(("group", "h", "stat", "value"))
        for (g, h), c in [*cells.items(), *shapes.items()]:
            w.writerows((g, h, s, repr(float(v))) for s, v in c.items())
        for (g, h), d in DF.items():
            w.writerows((f"{g}-{CTRL}", h, s + t, repr(float(x))) for s, v in d.items() for t, x in zip(("", "_lo95", "_hi95", "_n_months"), v))
    go = [k for k, v in V.items() if v[4]]
    log(f"\n초안 조건(SPEC §5)을 만족한 칸: {go or '없음 → 보류'}")
    fh.close()


if __name__ == "__main__":
    main()
