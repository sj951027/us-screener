# -*- coding: utf-8 -*-
"""검정력 모의 — 실제 수익 자료를 쓰지 않는다. DB 를 열지 않는다.
입력은 전부 문서 값(기준확률, 우측 꼬리 설계 §7 의 표준오차)과 실측 A·B 의 건수뿐.
실행: python -I c1_power_sim.py
"""
import math
import numpy as np
from statistics import NormalDist

import sys
sys.stdout.reconfigure(encoding='utf-8')
ND = NormalDist()
Z80 = ND.inv_cdf(0.80)
# 양측 구간 수준 -> 하한 > 0 의 단측 유의수준
LEVELS = [("95%", 0.025), ("97.5%(B2)", 0.0125), ("98.75%(B4)", 0.00625), ("99.17%(B6)", 0.05 / 12)]
ZC = {k: ND.inv_cdf(1 - a) for k, a in LEVELS}

P = {"W60": 0.0388, "W120": 0.0229, "L60": 0.0408}   # 문서: 큰 승자 스캔 기준확률
STEP = 5                                              # 주간 앵커 = 5거래일
CV_N = 0.4                                            # 가정: 앵커별 그룹 크기 변동계수


def kern(A, L):
    """MA(L) 꼴(겹치는 창) 자기상관을 가진 A개 앵커 평균의 분산 배수: Var(mean)=s2*kern."""
    k = np.arange(-(L - 1), L)
    return float(np.sum((A - np.abs(k)).clip(min=0) * (1 - np.abs(k) / L)) / A ** 2)


def calib(p, n, A, L, se, persist):
    """우측 꼬리 설계 §7 값(se)을 재현하는 앵커 공통 충격 sd.
    persist=True : 그룹 구성원이 앵커 사이에 그대로(표집 잡음도 겹침 상관) -> 공통 충격 작게 나옴
    persist=False: 표집 잡음은 앵커 사이 독립 -> 공통 충격 크게 나옴"""
    samp = p * (1 - p) / n
    K = kern(A, L)
    if persist:
        s2 = se ** 2 / K - samp
    else:
        s2 = (se ** 2 - samp / A) / K
    return math.sqrt(max(s2, 0.0))


def se_event(p, n, A, L, su, nbase=3400, cv=CV_N):
    """사건 그룹(구성원이 앵커마다 바뀜)의 '그룹 - 기준' 차이 평균의 표준오차."""
    samp = p * (1 - p) * (1 + cv ** 2) / n + p * (1 - p) / nbase
    return math.sqrt(su ** 2 * kern(A, L) + samp / A)


def mde(se):
    return {k: (ZC[k] + Z80) * se for k in ZC}


def pct(x):
    return f"{100 * x:.2f}"


print("numpy", np.__version__)
print("z 임계:", {k: round(v, 3) for k, v in ZC.items()}, "z80", round(Z80, 3))

# ---------- 맞추기 ----------
L60, L120 = 60 // STEP, 120 // STEP
su60_lo = calib(P["W60"], 646, 101, L60, 0.0031, True)
su60_hi = calib(P["W60"], 646, 101, L60, 0.0031, False)
su120_lo = calib(P["W120"], 646, 89, L120, 0.0037, True)   # §6 표 W120 구간 반폭 0.72%p -> 약 0.37%p
su120_hi = calib(P["W120"], 646, 89, L120, 0.0037, False)
print("\n[맞추기] W60 공통충격 sd(%p): 낮은쪽", pct(su60_lo), "높은쪽", pct(su60_hi),
      "| 이항만의 앵커당 잡음", pct(math.sqrt(P['W60'] * (1 - P['W60']) / 646)),
      "| 1/kern(101,12) =", round(1 / kern(101, L60), 1))
print("[맞추기] W120 공통충격 sd(%p): 낮은쪽", pct(su120_lo), "높은쪽", pct(su120_hi),
      "| 1/kern(89,24) =", round(1 / kern(89, L120), 1))
# 재현 확인
chk = math.sqrt(su60_hi ** 2 * kern(101, L60) + P["W60"] * (1 - P["W60"]) / 646 / 101)
print("[재현] 높은쪽으로 다시 계산한 표준오차(%p):", pct(chk))

# ---------- (a) 1단계 ----------
DAYS_MAIN = 602   # 실측 A: 20240801~20261223 거래일
DAYS_EXT = 602 + 187  # 20231101 부터(63일 이하 창만 쓸 때) — 달력 기준 추정 187거래일


def n_anch(days, h):
    return (days - h - 1) // STEP + 1


print("\n[(a) 앵커 수]")
for nm, d in (("본 구간 20240801~", DAYS_MAIN), ("확장 20231101~", DAYS_EXT)):
    for h in (60, 120):
        A = n_anch(d, h)
        print(f"  {nm} h{h}: 주간 앵커 {A} · 겹치지 않는 창 {(d) // h}개(앵커 구간만 {(d - h) / h:.1f}) · 실효 앵커 수 {1 / kern(A, h // STEP):.1f}")

groups = [("z<=-2 ∩ 수익>0", 12.6), ("z>=+2", 18.2), ("z<=-2", 27.5), ("z<=-1.5 ∩ 수익>0", 51.1),
          ("z<=-1.5", 109.0), ("(참고)10", 10), ("(참고)25", 25), ("(참고)50", 50), ("(참고)100", 100),
          ("(참고)200", 200), ("(참고)646", 646)]
A1 = n_anch(DAYS_MAIN, 60)
print(f"\n[(a) W60, 본 구간 앵커 {A1}] 열: 그룹 | 앵커당 n | SE(%p) 공통충격 0/낮/높 | MDE(%p) 낮~높: 97.5 / 98.75 / 99.17 | 배율(98.75, 낮~높)")
for nm, n in groups:
    ses = [se_event(P["W60"], n, A1, L60, s) for s in (0.0, su60_lo, su60_hi)]
    m_lo, m_hi = mde(ses[1]), mde(ses[2])
    row = " / ".join(f"{pct(m_lo[k])}~{pct(m_hi[k])}" for k in ("97.5%(B2)", "98.75%(B4)", "99.17%(B6)"))
    k = "98.75%(B4)"
    print(f"  {nm:18s} | {n:6.1f} | {pct(ses[0])} / {pct(ses[1])} / {pct(ses[2])} | {row} | "
          f"{1 + m_lo[k] / P['W60']:.2f}~{1 + m_hi[k] / P['W60']:.2f}배")

A1e = n_anch(DAYS_EXT, 60)
print(f"\n[(a) 확장 구간 앵커 {A1e}, W60] 그룹 | MDE 98.75 낮~높")
for nm, n in groups[:5]:
    a, b = (mde(se_event(P["W60"], n, A1e, L60, s))["98.75%(B4)"] for s in (su60_lo, su60_hi))
    print(f"  {nm:18s} | {pct(a)}~{pct(b)}")

A1w = n_anch(DAYS_MAIN, 120)
print(f"\n[(a) W120, 본 구간 앵커 {A1w}] 그룹 | SE 낮~높 | MDE 98.75 낮~높 | 배율")
for nm, n in groups[:5]:
    s = [se_event(P["W120"], n, A1w, L120, x) for x in (su120_lo, su120_hi)]
    a, b = (mde(x)["98.75%(B4)"] for x in s)
    print(f"  {nm:18s} | {pct(s[0])}~{pct(s[1])} | {pct(a)}~{pct(b)} | {1 + a / P['W120']:.2f}~{1 + b / P['W120']:.2f}배")

# ---------- 모의(몬테카를로) 확인 ----------
rng = np.random.default_rng(20261224)


def simulate(p, n_mean, A, L, su, delta, nsim, nbase=3400, cv=CV_N):
    """앵커 공통 충격(겹치는 창 = 길이 L 이동평균) + 이항 표집. 반환: (nsim, A) 차이 행렬."""
    e = rng.standard_normal((nsim, A + L - 1))
    c = np.cumsum(np.concatenate([np.zeros((nsim, 1)), e], axis=1), axis=1)
    u = su * (c[:, L:] - c[:, :-L]) / math.sqrt(L)
    sig = math.sqrt(math.log(1 + cv ** 2))
    n = np.maximum(1, np.rint(n_mean * rng.lognormal(-sig ** 2 / 2, sig, (nsim, A)))).astype(int)
    g = rng.binomial(n, np.clip(p + delta + u, 0, 1)) / n
    b = rng.binomial(nbase, p, (nsim, A)) / nbase
    return g - b


def boot_lower(D, L, alpha, B=300):
    """원형 이동 블록 부트스트랩(블록 = L 앵커) 평균의 하한 분위."""
    nsim, A = D.shape
    nb = int(math.ceil(A / L))
    out = np.empty(nsim)
    off = np.arange(L)
    for i in range(nsim):
        st = rng.integers(0, A, (B, nb))
        idx = ((st[:, :, None] + off[None, None, :]) % A).reshape(B, -1)[:, :A]
        out[i] = np.quantile(D[i][idx].mean(axis=1), alpha)
    return out


print("\n[모의 확인] W60 본 구간, 공통충격=높은쪽. 열: 그룹 n | 모의 SE(%p) vs 식 | 식 MDE(98.75)에서 z 검정 검정력 | "
      "블록 부트스트랩: 효과 0 일 때 하한>0 비율(명목 0.625%) · MDE 에서 통과율")
NS = 4000
for n in (12.6, 27.5, 51.1, 109.0):
    se_f = se_event(P["W60"], n, A1, L60, su60_hi)
    d = mde(se_f)["98.75%(B4)"]
    D0 = simulate(P["W60"], n, A1, L60, su60_hi, 0.0, NS)
    D1 = simulate(P["W60"], n, A1, L60, su60_hi, d, NS)
    se_s = D0.mean(axis=1).std(ddof=1)
    pw = np.mean(D1.mean(axis=1) / se_s > ZC["98.75%(B4)"])
    sub = 1000
    fp = np.mean(boot_lower(D0[:sub], L60, 0.00625) > 0)
    bp = np.mean(boot_lower(D1[:sub], L60, 0.00625) > 0)
    print(f"  n={n:6.1f} | {pct(se_s)} vs {pct(se_f)} | {pw:.2f} | 거짓 통과 {100 * fp:.1f}% · 통과 {100 * bp:.0f}%")

# ---------- (b) 2단계 (i) 횡단면 ----------
print("\n[(b-i) 전방 횡단면, 대상 500종목, W60, 열: 개월 | 주간 앵커 수 | 겹치지 않는 60일 창 | 실효 앵커 | n=25/50/100 의 MDE(%p) 98.75 낮~높]")
for mth in (6, 12, 18, 24):
    days = mth * 21
    A = n_anch(days, 60)
    cells = []
    for n in (25, 50, 100):
        a, b = (mde(se_event(P["W60"], n, A, L60, s, nbase=500 - n, cv=0.0))["98.75%(B4)"] for s in (su60_lo, su60_hi))
        cells.append(f"{pct(a)}~{pct(b)}")
    print(f"  {mth:2d} | {A:3d} | {days // 60} | {1 / kern(A, L60):.1f} | " + " | ".join(cells))
print("  격주 앵커(10거래일)로 바꾼 12개월 n=50:", end=" ")
A = (252 - 61) // 10 + 1
k10 = lambda A, L: kern(A, L)
se = [math.sqrt(s ** 2 * kern(A, 6) + (P['W60'] * (1 - P['W60']) * (1 / 50 + 1 / 450)) / A) for s in (su60_lo, su60_hi)]
print(f"앵커 {A} · MDE 98.75 {pct(mde(se[0])['98.75%(B4)'])}~{pct(mde(se[1])['98.75%(B4)'])}")
print("  W120(12 · 24개월, n=50): ", end="")
for mth in (12, 24):
    days = mth * 21
    A = n_anch(days, 120)
    a, b = (mde(se_event(P["W120"], 50, A, L120, s, nbase=450, cv=0.0))["98.75%(B4)"] for s in (su120_lo, su120_hi))
    print(f"{mth}개월 앵커 {A} · 겹치지 않는 창 {days // 120} · MDE {pct(a)}~{pct(b)}%p (배율 {1 + a / P['W120']:.1f}~{1 + b / P['W120']:.1f})", end=" ; ")
print()

# ---------- (b) 2단계 (ii) 실적 공시 사건 ----------
EVQ = 500                                       # 실측 B: 옵션·추정치 대상의 분기당 실적 공시 약 500건
WK = np.array([0.05, 0.15, 0.30, 0.25, 0.15, 0.10])   # 가정: 한 실적 철 6주의 주별 비중


def se_events(nq, quarters, sd, rho, h):
    """조건 충족 사건의 초과수익 평균 - 같은 철 나머지 사건 평균. 같은 주 사건 상관 rho,
    h=20 이면 이웃 주끼리도 겹치는 날 비율만큼 상관(rho*(1-lag*5/h))."""
    n_w = nq * WK
    lag = np.abs(np.arange(len(WK))[:, None] - np.arange(len(WK))[None, :])
    ov = np.clip(1 - lag * 5 / h, 0, None)
    var_sum_q = sd ** 2 * (nq * (1 - rho) + rho * float(n_w @ ov @ n_w))
    N = nq * quarters
    var_t = var_sum_q * quarters / N ** 2
    var_c = sd ** 2 / ((EVQ - nq) * quarters)   # 대조 사건 쪽 잡음(독립으로 봄)
    return math.sqrt(var_t + var_c)


print("\n[(b-ii) 실적 공시 사건 프레임 — MDE(%p, 평균 초과수익 차이), 98.75% 하한 · 검정력 80%]")
for h, sds in ((20, (0.12, 0.15)), (5, (0.06, 0.08))):
    print(f"  보유 {h}거래일 (사건 수익 표준편차 가정 {sds[0]:.0%}~{sds[1]:.0%}, 같은 주 상관 0.1~0.3) — 셀 = 가장 좋은 가정~가장 나쁜 가정")
    print("   분기당 조건 사건 |  6개월(2철) | 12개월(4철) | 18개월(6철) | 24개월(8철)")
    for share in (0.05, 0.10, 0.20):
        nq = EVQ * share
        cells = []
        for q in (2, 4, 6, 8):
            lo = mde(se_events(nq, q, sds[0], 0.1, h))["98.75%(B4)"]
            hi = mde(se_events(nq, q, sds[1], 0.3, h))["98.75%(B4)"]
            cells.append(f"{pct(lo)}~{pct(hi)}")
        print(f"   {share:.0%} = {nq:.0f}건 | " + " | ".join(cells))
    for q in (4,):
        ind = mde(sds[0] * math.sqrt(1 / (50 * q) + 1 / (450 * q)))["98.75%(B4)"]
        print(f"   (참고) 상관 0·분기 50건·{q}철이면 {pct(ind)}%p — 사건 독립 가정의 바닥")
    for lv in ("95%", "99.17%(B6)"):
        lo = mde(se_events(50, 4, sds[0], 0.1, h))[lv]
        hi = mde(se_events(50, 4, sds[1], 0.3, h))[lv]
        print(f"   (참고) 분기 50건·12개월·{lv}: {pct(lo)}~{pct(hi)}")
