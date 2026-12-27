# -*- coding: utf-8 -*-
"""k05_posthoc.py — 결과를 본 **뒤에** 더한 점검(판정에 쓰지 않음)."""
import sys
import numpy as np, pandas as pd
import k02_core as K, k03_analyze as A
sys.stdout.reconfigure(encoding="utf-8"); D, S, aux, W, sg = A.setup(); H = lambda c: K.hold(D, D[c])[0]; M = pd.DataFrame({c: H(c) for c in ("WML", "HM", "Mkt", "Hi", "Lo")}).join(S).dropna(subset=["WML", "S1"]); M["h"] = A.nxt(M.index); out = []; a = lambda n, *v: out.append((n, *v))
# ① 크래시의 종류: 하락장·시장 방향별 개수
for nm, (lo, hi) in A.PER.items():
    q = M[(M.h >= lo) & (M.h <= hi)]
    for y, t in (("WML", -.10), ("HM", -.05)):
        c = q[q[y] <= t]; n = len(c); a(f"{nm} {y} 크래시 {n}건: 하락장·시장↑ / 하락장·시장↓ / 하락장 아님·시장↑ / 하락장 아님·시장↓", *[int(((c.S1 == b) & ((c.Mkt > 0) == u)).sum()) for b, u in ((1, True), (1, False), (0, True), (0, False))])
        a(f"  〃 Lo 수익 평균 / Hi 수익 평균 / Lo 상승인 비율", c.Lo.mean(), c.Hi.mean(), (c.Lo > 0).mean())
# ② 비중을 1 이하로만 줄이는 변동성 맞춤(레버리지 없음) — HM · WML
for X in ("HM", "WML"):
    q = A.strat(D, D[X].to_numpy(), W[X].P1.clip(0, 1)); r, p = A.net(q, 25); (d, _), (b, _) = A.dsharpe(r, p); a(f"{X} P1 을 [0,1] 로 자름: ΔSharpe / 95% 하한 / 상한 / 평균 비중 / 연수익 규칙 / 고정", d, *A.ci(b), q.w.mean(), 12 * r.mean(), 12 * p.mean())
    q = q[q.h >= "201301"]; r, p = A.net(q, 25); (d, _), (b, _) = A.dsharpe(r, p); a("  〃 2013~", d, *A.ci(b), q.w.mean(), 12 * r.mean(), 12 * p.mean())
# ③ 최근 두 번의 급락 달과 직전 비중
for h in ("202301", "202004", "202011", "202103", "202506", "202508", "202607", "202608"):
    m = M.index[M.h == h][0]; a(f"{h}: WML / HM / 시장 / P1(WML) 비중 / P2(WML) 비중 / P1(HM) 비중 / 켜진 신호 수", M.WML[m], M.HM[m], M.Mkt[m], W["WML"].P1[m], W["WML"].P2[m], W["HM"].P1[m], S.loc[m].sum())
m = W["WML"].index[-1]; a(f"{m} 말 판단 비중: P1(WML) / P2(WML) / P1(HM)", W["WML"].P1[m], W["WML"].P2[m], W["HM"].P1[m])
# ④ 규칙별 위험 대비: 변동성 5분위별 WML 월평균과 샤프
q = M.assign(v=sg["WML"].reindex(M.index)).dropna(subset=["v"]); g = pd.qcut(q.v, 5, labels=False)
for k in range(5):
    z = q[g == k].WML; a(f"WML 자기 변동성 {k + 1}분위: 월평균 / 월표준편차 / 샤프 / 크래시 비율", z.mean(), z.std(ddof=1), A.S1(z.to_numpy()), (z <= -.1).mean())
# ⑤ 고정 WML · 규칙의 2013~ 와 전체 연수익
for X in ("WML", "HM"):
    for k in ("P1", "P2", "P3"):
        qq = A.strat(D, D[X].to_numpy(), W[X][k])
        for nm, z in (("전체", qq), ("2013~", qq[qq.h >= "201301"])):
            r, p = A.net(z, 25); f = p.std(ddof=1) / r.std(ddof=1); a(f"{X} {k} {nm}: 샤프 규칙/고정 · 변동성 맞춘 연수익 규칙/고정 · 최대낙폭 규칙/고정", A.S1(r), A.S1(p), 12 * (r * f).mean(), 12 * p.mean(), A.mdd(r * f), A.mdd(p))
# ⑥ 동적(P2) 대 변동성 맞춤(P1), 같은 달
for X in ("WML", "HM"):
    u, v = [A.strat(D, D[X].to_numpy(), W[X][k]) for k in ("P2", "P1")]; j = u.index.intersection(v.index); r, p = A.net(u.loc[j], 25)[0], A.net(v.loc[j], 25)[0]; (d, _), (b, _) = A.dsharpe(r, p); a(f"{X} P2 − P1 ΔSharpe / 95%", d, *A.ci(b))
R = pd.DataFrame(out); R.to_csv(K.OUT / "36_posthoc.csv", index=False, encoding="utf-8-sig")
for x in out:
    print(x[0], [round(float(v), 4) for v in x[1:]])
# ⑦ 1라운드 OOS 첫 달(2026-10)의 공식 자료: 달력 월, 일별 파일을 곱한 값
q = D["20261001":"20261030"]; g = lambda s: float(np.prod(1 + s) - 1); z = [("2026-10 달력 월: Hi / Lo / 시장 / Hi−시장 / WML(일별 되맞춤)", g(q.Hi), g(q.Lo), g(q.Mkt), g(q.Hi) - g(q.Mkt), g(q.WML)), ("  〃 동일가중: Hi / 10분위 평균 / 차", g(q.Hie), g(q.Ue), g(q.Hie) - g(q.Ue))]
pd.concat([R, pd.DataFrame(z)]).to_csv(K.OUT / "36_posthoc.csv", index=False, encoding="utf-8-sig"); print(*z, sep="\n")
ym = D.index.str[:6]; cm = lambda s: (1 + s).groupby(ym).prod(min_count=1) - 1; C = pd.DataFrame(dict(hi=cm(D.Hi), mk=cm(D.Mkt), lo=cm(D.Lo), hie=cm(D.Hie), ue=cm(D.Ue)))["192611":].dropna(); C["hm"], C["xe"] = C.hi - C.mk, C.hie - C.ue
print("달력 월 Hi−시장 최악 10:", C.hm.sort_values().head(10).round(4).to_dict()); print("동일가중 Hi−평균: 2026-10 순위", int((C.xe <= C.xe["202610"]).sum()), "/", len(C), C.xe.sort_values().head(6).round(4).to_dict()); print("2026-10 순위(Hi−시장)", int((C.hm <= C.hm["202610"]).sum()), "/", len(C), "| 2026-07~10", C.loc["202607":, ["hi", "lo", "mk", "hm", "xe"]].round(4).to_dict("index"))
print("2026-09 말 판단: P1(WML)", round(W["WML"].P1["202609"], 3), "P1(HM)", round(W["HM"].P1["202609"], 3), "켜진 신호", [k for k in S if S[k]["202609"] == 1]); C.to_csv(K.OUT / "37_calendar_months.csv")
# ── 보고서 검토 뒤에 더한 확인 ──
o2 = []; b = lambda n, *v: o2.append((n, *v))
q = A.strat(D, D.HM.to_numpy(), W["HM"].P1); z = q[q.h >= "201301"]; r, p = A.net(z, 25); (d, _), (bb, _) = A.dsharpe(r, p); b("상위−시장 P1 2013~ ΔSharpe / 95%", d, *A.ci(bb))
for y, t in (("WML", -.10), ("HM", -.05)):
    c = M[M[y] <= t]; b(f"{y} 크래시 중 상위 자체 하락 / 시장 상승 / 전체", (c.Hi < 0).sum(), (c.Mkt > 0).sum(), len(c))
for X in ("WML", "HM"):
    z = A.strat(D, D[X].to_numpy(), W[X].P1); z = z[z.h >= "202408"]; r, p = A.net(z, 25); b(f"{X} 2024-08~2026-09 누적: P1 / 고정 / 개월", np.prod(1 + r) - 1, np.prod(1 + p) - 1, len(z)); b(f"  〃 9월(h=202609) 비중", z.w[z.h == "202609"].iloc[0])
e, _ = K.months(D)
for n in (126, 63, 21):      # 기준선의 변동성을 짧게
    s = pd.Series(D.WML.rolling(n).std(ddof=1).to_numpy()[e], index=W["WML"].index); v = A.volnull(A.strat(D, D.WML.to_numpy(), W["WML"].P1), s, -.10); b(f"WML P1 의 p_vol(A), 기준선 변동성 {n}일 / 기준선 몫", v["p_volA"], v["A_null"])
RR = pd.read_csv(K.OUT / "30_rules.csv")
for X, k in (("WML", "P3"), ("WML", "P8"), ("HM", "P3")):
    x = RR[(RR["X"] == X) & (RR.rule == k)].iloc[0]; se = (x.hi - x.lo) / 3.92; al = .05 / (14 if k == "P3" else 6); b(f"{X} {k} 재표본 표준오차 / 보정 기준 80% 로 잡히는 ΔSharpe", se, se * (A.stats.norm.ppf(1 - al / 2) + .84))
x = pd.read_csv(K.OUT / "15_Z_ew.csv", dtype={"date": str}).set_index("date").x20; b("마지막으로 창이 다 찬 앵커(1라운드 D0) / 동일가중 상위−10분위 평균", float(x.dropna().index[-1]), x.dropna().iloc[-1]); 
q = D["20261002":"20261030"]; b("진입 10-01 종가 → 10-30(세션 수): 동일가중 상위 / 10분위 평균(매일 평균) 차", len(q), np.prod(1 + q.Hie) - np.prod(1 + q.Ue))
pd.DataFrame(o2).to_csv(K.OUT / "38_posthoc_review.csv", index=False, encoding="utf-8-sig")
for t in o2:
    print(t[0], [round(float(v), 4) for v in t[1:]])
