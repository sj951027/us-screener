# -*- coding: utf-8 -*-
"""s05_posthoc.py — 결과를 본 뒤 더한 점검(판정에 쓰지 않음) → out/40_posthoc.csv.
① 롱숏 방패를 '사는 쪽'과 '파는 쪽'으로 나눔 ② 상위만 포트폴리오의 급락 달 총수익 ③ 시장 대비 정보비율 차 ④ HM 과 방패의 상관(기간별) ⑤ 앞반/뒷반 M ⑥ 최대낙폭을 C1 과 비교 ⑦ (보고서 검토 뒤) 다리 분해를 시장 전체 기준으로도 · 다리별 T · 요인 자체의 샤프와 WML 상관"""
import sys
import numpy as np, pandas as pd
import s02_core as c, s03_shield as s3, s04_mix as s4
from s03_shield import cell, r6, boot, SHN, OUT


def main():
    D, U, LS, LSe, _ = s3.data(); I = D.index[D.index >= "196307"]; d = D.loc[I]; x = d.x.to_numpy(); nb = (d.B == 0).to_numpy(); q = round(np.quantile(d.HM, .1), 6); K = r6(d.HM) <= q; k = K & nb; ex = []; add = lambda a, p, lo=np.nan, hi=np.nan: ex.append((a, float(p), lo, hi)); con = c.ro(c.SH); V = "Average Value Weighted Returns -- Monthly"
    S = {n: c.block(con, "ret", "v", f, V).reindex(I) for n, f in (("VAL", "6_Portfolios_2x3"), ("PROF", "6_Portfolios_ME_OP_2x3"), ("INV", "6_Portfolios_ME_INV_2x3"))}; two = lambda z, a, b: (z[a] + z[b]) / 2
    legs = {"VAL": (two(S["VAL"], "SMALL HiBM", "BIG HiBM"), two(S["VAL"], "SMALL LoBM", "BIG LoBM")), "PROF": (two(S["PROF"], "SMALL HiOP", "BIG HiOP"), two(S["PROF"], "SMALL LoOP", "BIG LoOP")), "INV": (two(S["INV"], "SMALL LoINV", "BIG LoINV"), two(S["INV"], "SMALL HiINV", "BIG HiINV")), "LVOL": (U[""].LVOL.loc[I], U[""].HVOL.loc[I])}
    for s, (l, h) in legs.items():
        for nm, F in (("long-Mx", l - d.Mx), ("Mx-short", d.Mx - h)):
            z = cell(F, d.HM, K, x, nb); [add(f"leg|{s}|{nm}|{st}", *z.loc[st, ["point", "lo95", "hi95"]]) for st in "MDG"]
            for m in ("202607", "202610"): add(f"leg|{s}|{nm}|{m}", F[m])
            add(f"leg|{s}|{nm}|T", *z.loc["T", ["point", "lo95", "hi95"]])
        for nm, F in (("long-Mkt", l - d.Mkt), ("Mkt-short", d.Mkt - h)):
            z = cell(F, d.HM, K, x, nb); [add(f"leg|{s}|{nm}|{st}", *z.loc[st, ["point", "lo95", "hi95"]]) for st in "MDGT"]
        # 비급락 비하락장 달의 기울기로 급락 달 몫을 어림(사후): 파는 쪽 − Mx 를 (Hi − Mx, x) 에 회귀
        q0 = nb & ~K; A = np.column_stack([np.ones(q0.sum()), (d.Hi - d.Mx)[q0], x[q0]]); b = np.linalg.lstsq(A, (h - d.Mx)[q0], rcond=None)[0][1]; add(f"legslope|{s}|short", b); add(f"legslope|{s}|implied", -b * (d.Hi - d.Mx)[k].mean())
    for s in SHN:
        F = LS[s].loc[I]; add(f"own|LS|{s}|mean", F.mean()); add(f"own|LS|{s}|sd", F.std(ddof=1)); add(f"own|LS|{s}|sharpe", F.mean() / F.std(ddof=1) * 12 ** .5); add(f"own|LS|{s}|corrWML", np.corrcoef(F, d.WML)[0, 1]); add(f"own|LS|{s}|corrHM", np.corrcoef(F, d.HM)[0, 1])
    z = cell(U[""].LVOL.loc[I] - d.Mkt, d.HM, K, x, nb); [add(f"vsMktB|LVOL|{st}", *z.loc[st, ["point", "loB", "hiB"]]) for st in "MDG"]
    for s in ["MOM", "Mkt", "Mx"] + SHN:
        F = {"MOM": d.Hi, "Mkt": d.Mkt, "Mx": d.Mx}[s] if s in ("MOM", "Mkt", "Mx") else U[""][s].loc[I]; z = cell(F, d.HM, K, x, nb); add(f"abs|{s}|M", *z.loc["M", ["point", "lo95", "hi95"]]); add(f"abs|{s}|win", (r6(F[k]) > 0).mean()); [add(f"abs|{s}|{m}", F[m]) for m in ("202607", "202608", "202609", "202610")]
    _, _, _, Sx = s4.load(); p = s4.Panel("LO", D, Sx["LO"])
    for ru in s4.RL:
        r, a, c0, r1 = p.rule(s4.targets(p.X, ru)); mk = p.D.Mkt.loc[r.index]; A = np.column_stack([r - mk, c0 - mk]); f = lambda S_, n: (lambda m, v: m / np.sqrt(v) * 12 ** .5)(S_[:, :2] / n, (S_[:, 2:] / n - (S_[:, :2] / n) ** 2) * n / (n - 1))
        for nm, m in (("all", np.ones(len(r), bool)), ("H1", r.index <= "199412"), ("H2", r.index >= "199501"), ("y2013", r.index >= "201301")):
            Z = np.column_stack([A[m], A[m] ** 2]); n = len(Z); g = f(Z.sum(0)[None], n); b = f(boot(n).sums(Z), n); t = b[:, 0] - b[:, 1]; add(f"dIR|{ru}|{nm}", g[0, 0] - g[0, 1], *np.quantile(t, [.025, .975]))
        rf = p.rf.loc[r.index]; ix = s4._path_boot(len(r))[:4000]; rr, r1_, f_ = (np.asarray(v) for v in (r, r1, rf)); g = lambda a_, b_, c_: {k_: s4.path(a_, a_ - c_)[k_] - s4.path(b_, b_ - c_)[k_] for k_ in ("mdd", "es5")}; pt = g(rr[None], r1_[None], f_[None]); bs = g(rr[ix], r1_[ix], f_[ix]); [add(f"vsC1|{ru}|{k_}", pt[k_][0], *np.quantile(bs[k_], [.025, .975])) for k_ in pt]
    lo = {s: U[""][s] - D.Mx for s in SHN}
    for nm, a, b in (("1927~1963", "192701", "196306"), ("1963~1994", "196307", "199412"), ("1995~2012", "199501", "201212"), ("2013~", "201301", "202610")):
        for s in SHN:
            F = (LSe[s] if s in LSe and nm == "1927~1963" else LS[s]).loc[a:b]
            if F.notna().all(): add(f"corr|LS|{s}|{nm}", np.corrcoef(F, D.HM.loc[a:b])[0, 1]); add(f"mean|LS|{s}|{nm}", F.mean())
            G = lo[s].loc[a:b]
            if G.notna().all(): add(f"corr|LO|{s}|{nm}", np.corrcoef(G, D.HM.loc[a:b])[0, 1])
    h1 = np.asarray(I <= "199412")
    for s in SHN:
        for pn, F in (("LS", LS[s].loc[I]), ("LO", lo[s].loc[I])): add(f"M_H1|{pn}|{s}", F[k & h1].mean()); add(f"M_H2|{pn}|{s}", F[k & ~h1].mean())
    pd.DataFrame(ex, columns=["key", "point", "lo95", "hi95"]).to_csv(OUT / "40_posthoc.csv", index=False, encoding="utf-8-sig")
    for r in ex: print(r[0], f"{r[1]:+.4f}" + (f" [{r[2]:+.4f},{r[3]:+.4f}]" if r[2] == r[2] else ""), end=" ; ")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8"); main()
