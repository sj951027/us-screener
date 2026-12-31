# -*- coding: utf-8 -*-
"""lib_sim.py — 한 규칙(종목 수 N · 퇴출 순위 M · 교체 주기 P · 시작 어긋남 off)의 포트폴리오를 비용 · 세금 시나리오 여러 개로 한꺼번에 굴린다(SPEC §3~4)."""
import numpy as np

TAX, DEDUCT = 0.22, 2_500_000                                     # 양도세(지방세 포함) · 연 기본공제(원)
COSTS = (0.0, 0.002, 0.003, 0.005)                                # 왕복
CAPS = (10_000_000, 30_000_000, 100_000_000, 300_000_000)         # 시작 자금(원)
# 시나리오: (왕복 비용, 시작 자금, 양도세율, 배당 원천징수 적용)
SCEN = [(c, 1e8, 0.0, False) for c in COSTS] + [(c, 1e8, 0.0, True) for c in COSTS[1:]] + [(c, k, TAX, True) for c in COSTS[1:] for k in CAPS]
NG = len(COSTS)                                                   # 앞의 NG 개 = 세전(배당 전액), 일별 경로를 남기는 시나리오


class Sim:
    def __init__(self, data):
        d = self.d = data
        self.L = len(d.D) - 1
        self.half = np.array([s[0] / 2 for s in SCEN])[:, None]
        self.cap = np.array([s[1] for s in SCEN])
        self.rate = np.array([s[2] for s in SCEN])
        self.net = np.array([s[3] for s in SCEN])
        self.years = sorted({x[:4] for x in d.D[d.k0:]})
        # 귀속 연도 = 결제일(다음 거래일)의 해. 마지막 날은 그날의 해
        self.yr = np.array([self.years.index(d.D[min(i + 1, self.L)][:4]) if d.D[i] >= d.D[d.k0] else -1 for i in range(len(d.D))])
        self.pay = {}                                             # 납부일(다음 해 5월 마지막 거래일) → 귀속 연도 자리
        for y in self.years[1:]:
            m = [i for i, x in enumerate(d.D) if x[:6] == y + "05"]
            if m:
                self.pay[m[-1]] = self.years.index(y) - 1

    def run(self, N, M, P, off, reweight=False, paths=True):
        d, L, h, S = self.d, self.L, self.half, len(SCEN)
        t = d.k0 + 1
        ev = {t: d.k0}                                            # 거래일 → 신호일
        ev.update({s + 1: s for s in range(d.k0 + off, L - 1, P)})
        days = sorted(set(ev) | set(self.pay) | {L})
        j = np.array([x for x in d.order[d.k0] if d.has[t, x]][:N])
        x0 = (self.cap / d.fx[t])[:, None] / N                    # 종목당 쓰는 달러
        V = np.repeat(x0 / (1 + h), N, 1)
        B = np.repeat(x0 * d.fx[t], N, 1)                         # 원화 취득가(수수료 포함)
        G, taxp = np.zeros((S, len(self.years))), np.zeros(S)
        nav = np.full((L + 1, NG), np.nan)
        nav[t] = V[:NG].sum(1)
        turn, swaps, nev, kept, maxw = 0.0, 0, 0, 0, 1 / N
        for u in days[1:]:
            if paths:
                nav[t + 1:u + 1] = (d.Aff[t + 1:u + 1][:, j] / d.Aff[t, j]) @ V[:NG].T
            B = B + np.where(self.net[:, None], V * (d.E[u, j] - d.E[t, j]) / d.Q[t, j] * d.fx[u], 0)
            V = V * np.where(self.net[:, None], d.Q[u, j] / d.Q[t, j], d.Aff[u, j] / d.Aff[t, j])
            t = u
            maxw = max(maxw, float(V[0].max() / V[0].sum()))          # 교체 · 납부 · 끝날에 본 최대 비중
            if u in ev:
                s, nev = ev[u], nev + 1
                rk = d.rank[s, j]
                keep = rk <= M
                kept += int((keep & (rk > N)).sum())
                n = int((~keep).sum())
                if n:
                    held = set(j[keep].tolist())
                    new = [x for x in d.order[s] if x not in held and d.has[u, x]][:n]
                    assert len(new) == n, "후보 부족"
                    out = ~keep
                    turn += float((V[0, out].sum()) / V[0].sum())
                    swaps += n
                    cash = V[:, out] * (1 - h)
                    G[:, self.yr[u]] += (cash * d.fx[u] - B[:, out]).sum(1)
                    x = cash.sum(1, keepdims=True) / n
                    j = j.copy()
                    j[out] = new
                    V[:, out], B[:, out] = x / (1 + h), x * d.fx[u]
                if reweight:
                    V, B = self._even(V, B, G, u)
                nav[u] = V[:NG].sum(1)
            if u in self.pay:                                     # 지난해 세금을 모든 종목에서 고르게 팔아 낸다
                T = self.tax(G[:, self.pay[u]])
                f = (T / d.fx[u] / (V * (1 - h)).sum(1))[:, None]
                G[:, self.yr[u]] += (f * (V * (1 - h) * d.fx[u] - B)).sum(1)
                V, B, taxp = V * (1 - f), B * (1 - f), taxp + T
        end = V * (1 - h) * d.fx[L]
        y = self.yr[L]
        due = [i for i in range(len(self.years)) if i not in self.pay.values()]
        open_tax = sum(self.tax(G[:, i]) for i in due)            # 계속 들고 있을 때 확정된 세금만
        G2 = G.copy()
        G2[:, y] += (end - B).sum(1)
        liq_tax = sum(self.tax(G2[:, i]) for i in due)
        yrs = (L - d.k0 - 1) / 252
        return dict(nav=nav, turn=turn / yrs, swaps=swaps / yrs, kept=kept / max(nev, 1) / N, nev=nev,
                    pre=end.sum(1) / self.cap, hold=(end.sum(1) - open_tax) / self.cap, liq=(end.sum(1) - liq_tax) / self.cap,
                    taxp=(taxp + liq_tax) / self.cap, G=G2 / self.cap[:, None], maxw=maxw)

    def _even(self, V, B, G, u):
        """모든 종목을 같은 금액으로 다시 맞춘다. 비용은 사고판 금액의 편도."""
        h, fx, N = self.half, self.d.fx[u], V.shape[1]
        W = V.sum(1, keepdims=True)
        w = W / N
        for _ in range(3):
            w = (W - h * np.abs(V - w).sum(1, keepdims=True)) / N
        sell = np.maximum(V - w, 0) / V
        G[:, self.yr[u]] += (sell * (V * (1 - h) * fx - B)).sum(1)
        return np.repeat(w, N, 1), B * (1 - sell) + np.maximum(w - V, 0) * (1 + h) * fx

    def tax(self, g):
        return self.rate * np.maximum(g - DEDUCT, 0)
