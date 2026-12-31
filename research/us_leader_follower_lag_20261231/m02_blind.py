# -*- coding: utf-8 -*-
"""m02_blind.py — 결과를 가린 점검. 사건 달력을 15거래일 이상 통째로 민(원형) 가짜 달력으로만 잰다. 진짜 사건 달력으로 묶은 평균은 계산 · 출력하지 않는다(가짜 달력에 진짜 사건일이 일부 섞이기는 한다).
→ out/blind.csv: 가짜 달력에서 점추정이 흔들리는 폭 ÷ 재표본이 말하는 폭 = 넓힘 배수 f, 넓히기 전 · 뒤 95% 구간의 빗나감 비율, 잡아낼 수 있는 크기."""
import numpy as np
import pandas as pd

from lib_data import HS, NAMED, OUT, Panel
from lib_stats import boot, ci, month_sums, weights


def run(X):
    k = np.arange(X.k0, X.nd)
    mon = np.unique([d[:6] for d in X.D[X.k0:]], return_inverse=True)[1]
    W, rows = weights(mon.max() + 1, 2000), []
    for entry in ("open", "close"):
        for h in HS:
            R = X.window(h, entry)
            for g in "AB":
                e0 = X.events(g)
                e, cl = e0[k], X.clean(e0, h)[k]
                for kind, names in (("지정군", NAMED[g]), ("규칙군", X.rule_group(g))):
                    x = X.excess(R, names)[k]
                    for side, nm in ((1, "상승"), (-1, "하락")):
                        P = []
                        for s in range(15, len(k) - 14):
                            q, c = np.roll(e, s), np.roll(cl, s)
                            px, pd_, xs, ds = boot(month_sums(x, q == side, mon), month_sums(x, q == 0, mon), W)
                            _, p2, _, d2 = boot(month_sums(x, q == side, mon), month_sums(x, c, mon), W)
                            P.append((px, pd_, p2, np.nanstd(xs), np.nanstd(ds), np.nanstd(d2), *ci(px, xs), *ci(pd_, ds), *ci(p2, d2)))
                        P = np.array(P)
                        mu, r = np.nanmean(x), {}
                        for a, i, j, t in (("x", 0, 6, mu), ("d", 1, 8, 0.0), ("c", 2, 10, 0.0)):
                            sd, bs = np.sqrt(np.mean((P[:, i] - t) ** 2)), P[:, 3 + i].mean()
                            f = max(1.0, sd / bs)
                            lo, hi = P[:, j], P[:, j + 1]
                            wl, wh = P[:, i] + f * (lo - P[:, i]), P[:, i] + f * (hi - P[:, i])
                            r |= {f"f_{a}": f, f"흔들림_{a}": 100 * sd, f"빗나감_{a}": np.mean((lo > t) | (hi < t)), f"빗나감_넓힘_{a}": np.mean((wl > t) | (wh < t))}
                        rows.append(dict(진입=entry, 보유=h, 군=g, 구분=kind, 방향=nm, **r, 잡을수있는크기_95=2.8 * r["흔들림_d"], 잡을수있는크기_16칸=3.80 * r["흔들림_d"]))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    q = run(Panel())
    q.round(4).to_csv(OUT / "blind.csv", index=False, encoding="utf-8")
    print(q.round(2).to_string())
