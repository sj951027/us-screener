# -*- coding: utf-8 -*-
"""a02_form4_contrast.py — 단독 매수의 구분(임원 겸 이사 · 사외이사)과 보유 대비 비중에 따라 뒤 수익 · 지뢰 · 급등이 갈리나(SPEC §A2). 1회만 돌린다.
환경변수 US_DATA = 정본 폴더, PX_CACHE = 중간 행렬 폴더. 사용: python a02_form4_contrast.py → out/a02_form4_contrast.txt · a02_events.csv · a02_cells.csv"""
import csv
import os
import sys
from collections import defaultdict
from statistics import NormalDist
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parent / "us_sectype_mine_rate_20261231")]
import lib_data as X                                  # noqa: E402  시세 · 가드 · 상장 1년 미만 · 가짜 단차
import lib_f4 as L                                    # noqa: E402

OUT, HS, START, MIN_N, NPERM = HERE / "out", (60, 20), "20240801", 5, 2000
fh = open(OUT / "a02_form4_contrast.txt", "w", encoding="utf-8", newline="\n")


def say(*a):
    print(*a)
    print(*a, file=fh)


def quint(v, ok):
    out, j = np.full(len(v), -1), np.flatnonzero(ok)
    out[j[np.argsort(v[j], kind="stable")]] = np.floor(5 * np.arange(len(j)) / len(j))
    return out


def boot(v, seed=20270101, B=20000):
    """달 원형 블록 3 · 6개월의 바깥쪽 구간 → 95% 와 98.75%"""
    v, n, q = np.asarray(v, float), len(v), []
    for b in (3, 6):
        st = np.random.default_rng(seed).integers(0, n, (B, -(-n // b)))
        ix = ((st[:, :, None] + np.arange(b)) % n).reshape(B, -1)[:, :n]
        q.append(np.percentile(v[ix].mean(1), [2.5, 97.5, .625, 99.375]))
    q = np.array(q)
    return q[:, 0].min(), q[:, 1].max(), q[:, 2].min(), q[:, 3].max()


def contrast(ev, hi, lo, key, keep=None):
    """달마다 (hi 평균 − lo 평균) → (달 목록, 값)"""
    a, b = defaultdict(list), defaultdict(list)
    for e in ev:
        if hi(e):
            a[e["m"]].append(e[key])
        elif lo(e):
            b[e["m"]].append(e[key])
    ms = [m for m in sorted(a) if len(a[m]) >= MIN_N and len(b.get(m, ())) >= MIN_N] if keep is None else keep
    return ms, np.array([np.mean(a[m]) - np.mean(b[m]) for m in ms])


def perm(ev, hi, lo, key, ms, rng):
    """달 안에서 이름표를 섞었을 때의 차이(NPERM 벌)"""
    tot = np.zeros(NPERM)
    for m in ms:
        x = np.array([e[key] for e in ev if e["m"] == m and hi(e)] + [e[key] for e in ev if e["m"] == m and not hi(e) and lo(e)])
        n1 = sum(1 for e in ev if e["m"] == m and hi(e))
        o = np.argsort(rng.random((NPERM, len(x))), axis=1)
        s = x[o]
        tot += s[:, :n1].mean(1) - s[:, n1:].mean(1)
    return tot / len(ms)


def joint(E, key, B=2000):
    """달 고정 효과 + 구분(OD · O, 기준 D) + 비중(높음 · 가운데 · 100%, 기준 낮음). → OD · 높음 계수(%p)와 달 블록 6개월 95% 구간"""
    ms = sorted({e["m"] for e in E})
    M = {}
    for m in ms:
        z = [e for e in E if e["m"] == m]
        y = np.array([e[key] for e in z])
        Z = np.array([[e["who"] == "OD", .20 <= e["f"] < .999, e["who"] == "O", .05 <= e["f"] < .20, e["f"] >= .999] for e in z], float)
        Z, y = Z - Z.mean(0), y - y.mean()
        M[m] = Z.T @ Z, Z.T @ y
    XX, Xy = np.array([M[m][0] for m in ms]), np.array([M[m][1] for m in ms])
    n, rng = len(ms), np.random.default_rng(20270101)
    st = rng.integers(0, n, (B, -(-n // 6)))
    ix = ((st[:, :, None] + np.arange(6)) % n).reshape(B, -1)[:, :n]
    b = np.array([np.linalg.solve(XX[i].sum(0), Xy[i].sum(0))[:2] for i in ix]) * 100
    return np.linalg.solve(XX.sum(0), Xy.sum(0))[:2] * 100, *np.percentile(b, [2.5, 97.5], axis=0)


def placebo(E, GR, HI, LO, K=200):
    """달 안에서 (구분, 비중) 짝을 통째로 섞어 60일 판정을 끝까지 돌린다 → 아무 정보가 없을 때 '기움' · '구분됨' 이 나오는 비율"""
    rng, hit = np.random.default_rng(20270102), np.zeros((K, 4, 2), bool)
    by = defaultdict(list)
    for e in E:
        by[e["m"]].append(e)
    for q in range(K):
        F = []
        for m in by:
            o = rng.permutation(len(by[m]))
            F += [dict(m=m, who=by[m][i]["who"], f=by[m][i]["f"], x60=e["x60"], m60=e["m60"]) for e, i in zip(by[m], o)]
        k = 0
        for a, b in ((GR["OD 임원 겸 이사"], GR["D 사외이사"]), (HI, LO)):
            for key in ("x60", "m60"):
                ms, v = contrast(F, a, b, key)
                lo, hi, lob, hib = boot(v, B=2000)
                sd = SDP[a is HI, key]
                p = 2 * (1 - NormalDist().cdf(abs(v.mean()) / sd))          # 벌마다 순열을 다시 돌리지 않고 실제 이름표에서 구한 순열 표준편차로 어림
                hit[q, k] = (lo > 0 or hi < 0) and p < .05, (lob > 0 or hib < 0) and p < .0125
                k += 1
    say(f"\n== 가짜 이름표 {K}벌(60일): 네 검정 각각의 '기움 이상' " + " · ".join(f"{x:.1%}" for x in hit[:, :, 0].mean(0)) + f" · 하나라도 '기움 이상' {hit[:, :, 0].any(1).mean():.1%} · 하나라도 '구분됨' {hit[:, :, 1].any(1).mean():.1%}")


SDP = {}


def main():
    d = X.Data(say)
    D, di = np.array(d.D), {x: i for i, x in enumerate(d.D)}
    G = d.G & ~d.NEW
    say(f"상장 1년 미만을 뺀 유니버스: 하루 중앙 {np.median(G[d.k0:].sum(1)):,.0f}종목(빼기 전 {np.median(d.G[d.k0:].sum(1)):,.0f})")
    A, Aff = d.A, X.pd.DataFrame(d.A).ffill().to_numpy()
    fake = np.cumsum(d.fake, axis=0)
    sig = L.solo_signals(os.environ["US_DATA"], say)
    drop, ev, tab = defaultdict(int), [], {}
    for s, F, x in sig:
        f8 = F.strftime("%Y%m%d")
        e = int(np.searchsorted(D, f8, "right"))           # 공시일보다 뒤인 첫 거래일 = 진입일
        if e < 1 or e >= len(D) or D[e - 1] < START or F.isoformat() > "2026-09-30":
            continue
        t, j = e - 1, d.sj.get(X.ysym(s), d.sj.get(s))
        drop["대상"] += 1
        if j is None or np.isnan(A[t, j]) or np.isnan(A[e, j]):
            drop["시세 없음"] += 1
        elif d.NEW[t, j] and d.G[t, j]:
            drop["상장 1년 미만"] += 1
        elif not G[t, j]:
            drop["가드 탈락"] += 1
        elif x["px"] < 5:
            drop["신고 단가 $5 미만"] += 1
        elif x["f"] is None:
            drop["보유 비중 없음"] += 1
        else:
            ev.append(dict(sym=s, filed=f8, entry=D[e], e=e, j=j, t=t, m=D[e][:6], who=x["who"], f=x["f"], usd=x["usd"], ten=x["ten"]))
    assert min(z["entry"] for z in ev) > START and min(z["t"] for z in ev) >= d.k0      # 첫 실행에서 자료 시작 전 공시(e = 0)가 D[-1] 로 말려 들어간 오류를 막는다
    say("신호 거르기", dict(drop), "→ 사건", len(ev))
    for t in sorted({z["t"] for z in ev}):
        v, a = d.VOL[t], d.AMT[t]
        ok = G[t] & ~np.isnan(v) & ~np.isnan(a) & ~np.isnan(A[t + 1])
        cell = quint(a, ok) * 5 + quint(v, ok)
        cell[~ok] = -1
        for h in HS:
            if t + 1 + h >= len(D):
                continue
            j = np.flatnonzero(ok & (fake[t + 1 + h] - fake[t + 1] == 0))
            r = Aff[t + 1 + h, j] / A[t + 1, j] - 1
            w = np.clip(r, *np.percentile(r, [1, 99]))
            full = dict(zip(j, range(len(j))))
            tab[t, h] = (cell, full, r, w)
    for z in ev:
        for h in HS:
            z[f"x{h}"] = None
            if (z["t"], h) not in tab:
                continue
            cell, full, r, w = tab[z["t"], h]
            if z["j"] not in full:
                continue
            k, c = full[z["j"]], cell[z["j"]]
            same = [full[i] for i in np.flatnonzero(cell == c) if i in full]
            z.update({f"r{h}": r[k], f"x{h}": w[k] - w[same].mean(), f"m{h}": float(r[k] <= -.40) - (r[same] <= -.40).mean(), f"w{h}": float(r[k] >= .50) - (r[same] >= .50).mean()})
    HI, LO, ONE = lambda e: .20 <= e["f"] < .999, lambda e: e["f"] < .05, lambda e: e["f"] >= .999
    GR = {"OD 임원 겸 이사": lambda e: e["who"] == "OD", "O 임원(이사 아님)": lambda e: e["who"] == "O", "D 사외이사": lambda e: e["who"] == "D", "비중 100%(첫 매수·새 계좌)": ONE, "비중 높음 20~99%": HI, "비중 가운데": lambda e: .05 <= e["f"] < .20, "비중 낮음 <5%": LO, "OD ∩ 높음": lambda e: e["who"] == "OD" and HI(e)}
    cells = []
    for h in HS:
        E = [e for e in ev if e[f"x{h}"] is not None]
        say(f"\n== 보유 {h}거래일 · 사건 {len(E)} · 진입 {min(e['entry'] for e in E)} ~ {max(e['entry'] for e in E)}")
        say("   [수준 — 설명용, 같은 거래대금·변동성 칸 대비. 달 평균, 95% 구간]")
        for g, fn in GR.items():
            z = [e for e in E if fn(e)]
            ms = [m for m in sorted({e["m"] for e in z}) if sum(e["m"] == m for e in z) >= MIN_N]
            line = []
            for k, nm in (("x", "초과"), ("m", "지뢰"), ("w", "급등")):
                v = [np.mean([e[f"{k}{h}"] for e in z if e["m"] == m]) for m in ms]
                lo, hi, *_ = boot(v) if len(ms) >= 12 else (np.nan,) * 4
                line.append(f"{nm} {100 * np.mean(v):+.2f} [{100 * lo:+.2f}, {100 * hi:+.2f}]")
                cells.append(dict(h=h, kind="level", name=g, stat=k, n=len(z), n2="", months=len(ms), est=100 * np.mean(v), lo95=100 * lo, hi95=100 * hi, lob="", hib="", p="", mde=""))
            say(f"   {g:14s} n={len(z):4d} 달 {len(ms):2d} · 지뢰 {sum(e[f'r{h}'] <= -.4 for e in z)}건({L.pc(sum(e[f'r{h}'] <= -.4 for e in z), len(z)).split('= ')[1]}) · 급등 {sum(e[f'r{h}'] >= .5 for e in z)}건 · " + " · ".join(line))
        say("   [차이]")
        for name, a, b in (("P1 OD − D", GR["OD 임원 겸 이사"], GR["D 사외이사"]), ("P2 높음 − 낮음", HI, LO)):
            verdict = {}
            for k, nm in (("x", "초과"), ("m", "지뢰"), ("w", "급등")):
                ms, v = contrast(E, a, b, f"{k}{h}")
                lo, hi, lob, hib = boot(v)
                P = perm(E, a, b, f"{k}{h}", ms, np.random.default_rng(20270101))
                if h == 60:
                    SDP[a is HI, f"{k}{h}"] = P.std(ddof=1)
                p = (1 + np.sum(np.abs(P) >= abs(v.mean()))) / (NPERM + 1)
                mde = 3.34 * max(P.std(ddof=1), v.std(ddof=1) / np.sqrt(len(v)))
                na, nb = sum(a(e) and e["m"] in ms for e in E), sum(b(e) and e["m"] in ms for e in E)
                verdict[k] = "구분됨(표본 안)" if (lob > 0 or hib < 0) and p < .0125 else "기움" if (lo > 0 or hi < 0) and p < .05 else "구분 근거 없음"
                cells.append(dict(h=h, kind="contrast", name=name, stat=k, n=na, n2=nb, months=len(ms), est=100 * v.mean(), lo95=100 * lo, hi95=100 * hi, lob=100 * lob, hib=100 * hib, p=p, mde=100 * mde))
                say(f"   {name:12s} {nm} {100 * v.mean():+.2f}%p 95% [{100 * lo:+.2f}, {100 * hi:+.2f}] 보정 [{100 * lob:+.2f}, {100 * hib:+.2f}] · 순열 p {p:.3f} · 가려낼 수 있는 크기 ≥{100 * mde:.2f}%p · n {na} 대 {nb} · 달 {len(ms)} → {verdict[k] if k != 'w' else '(참고) ' + verdict[k]}")
        nt = [e for e in E if e["who"] != "D" or not e["ten"]]
        for k, nm in (("x", "초과"), ("m", "지뢰")):
            ms, v = contrast(nt, GR["OD 임원 겸 이사"], GR["D 사외이사"], f"{k}{h}")
            lo, hi, *_ = boot(v)
            say(f"   (병기) P1 에서 10% 주주인 이사를 뺌 {nm} {100 * v.mean():+.2f} [{100 * lo:+.2f}, {100 * hi:+.2f}] · D {sum(e['who'] == 'D' and e['m'] in ms for e in nt)}")
            c, lo, hi = joint(E, f"{k}{h}")
            say(f"   (섞임 점검) 구분 · 비중을 함께 넣은 회귀 {nm}: OD {c[0]:+.2f} [{lo[0]:+.2f}, {hi[0]:+.2f}] · 높음 {c[1]:+.2f} [{lo[1]:+.2f}, {hi[1]:+.2f}]")
    placebo([e for e in ev if e["x60"] is not None], GR, HI, LO)
    with open(OUT / "a02_cells.csv", "w", encoding="utf-8", newline="") as g:
        w = csv.DictWriter(g, list(cells[0]), lineterminator="\n")
        w.writeheader()
        w.writerows({k: f"{v:.5g}" if isinstance(v, float) else v for k, v in c.items()} for c in cells)
    with open(OUT / "a02_events.csv", "w", encoding="utf-8", newline="") as g:
        cols = ["sym", "filed", "entry", "who", "ten", "f", "usd"] + [f"{k}{h}" for h in HS for k in "rxmw"]
        w = csv.DictWriter(g, cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows({k: f"{v:.6g}" if isinstance(v, float) else v for k, v in e.items()} for e in ev)
    fh.close()


if __name__ == "__main__":
    main()
