# -*- coding: utf-8 -*-
"""m02_sector.py — SPEC §4 · §5: 섹터 ETF 상대강도 회전이 us_mus_v0 상위권을 가르나. NOISE=씨앗 은 난수 수익, PLANT=1 NOISE=씨앗 은 거기에 신호를 심어 틀만 시험(결과는 out 에 쓰지 않음)."""
import os
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import lib_data as L
import lib_stats as T

PLANT, NOISE = os.environ.get("PLANT") == "1", os.environ.get("NOISE")
OUT = L.OUT if not (PLANT or NOISE) else L.Path(os.environ["PX_CACHE"])
assert not PLANT or NOISE, 'PLANT 는 NOISE 와 함께만(실제 수익이 새지 않게)'
lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); lines.append(s)

COST, COST_ETF, TOPM = 0.002, 0.001, 600
M = L.macro(); K = L.Stocks(log); RK, cov = K.ranks()
ks = np.array(sorted(RK)); D = np.array(K.D)
S_ix = {d: i for i, d in enumerate(M.index)}
assert list(M.index[S_ix[K.D[0]]:]) == K.D, "거래일 축이 다름"
Z = {b: L.sector_rank(M, b)[0].loc[D[ks]].to_numpy() for b in (20, 60)}              # 앵커 × 11, 1 = 강함
top = np.vstack([RK[k][:TOPM] for k in ks]); et = K.etf[top]
spy = M.SPY.to_numpy(); i_spy = np.array([S_ix[d] for d in D[ks]])
rngN = np.random.default_rng(int(NOISE)) if NOISE else None
log(f"앵커 {len(ks)} · 첫 앵커 보유율 {cov:.1%} · 심은 신호 {PLANT} · 난수 {NOISE}")

P, uni = {}, []
for h in (20, 60):
    a = np.flatnonzero(ks + 1 + h < len(D))
    r, rw = np.full((len(a), TOPM), np.nan), np.full((len(a), TOPM), np.nan)
    ew, ewr, sp = np.empty(len(a)), np.empty(len(a)), np.empty(len(a))
    uh = {b: np.full((len(a), 4), np.nan) for b in (20, 60)}
    for i, x in enumerate(a):
        k, u = ks[x], RK[ks[x]]
        v = K.Aff[k + 1 + h, u] / K.A[k + 1, u] - 1
        if NOISE:
            v = np.where(np.isfinite(v), rngN.standard_t(4, len(v)) * .1, np.nan)
        if PLANT:
            v = v + 0.04 * ((K.etf[u] >= 0) & (Z[60][x][K.etf[u]] <= 3)) - 0.04 * ((K.etf[u] >= 0) & (Z[60][x][K.etf[u]] >= 9))
        g = np.isfinite(v); lo, hi = np.percentile(v[g], [1, 99]); w = np.clip(v, lo, hi)
        r[i], rw[i], ew[i], ewr[i] = v[:TOPM], w[:TOPM], w[g].mean(), v[g].mean()
        sp[i] = 0.0 if NOISE else spy[i_spy[x] + 1 + h] / spy[i_spy[x] + 1] - 1           # 난수 시험에서는 실제 수익을 보지 않는다
        e = K.etf[u]
        for b in (20, 60):
            z = np.where(e >= 0, Z[b][x][e], 5); H, C = g & (z <= 3), g & (z >= 9)
            uh[b][i] = [w[H].mean() - w[C].mean(), (v[H] <= -.2).mean() - (v[C] <= -.2).mean(), (v[H] <= -.4).mean() - (v[C] <= -.4).mean(), (v[H] >= .5).mean() - (v[C] >= .5).mean()]
    P[h] = dict(a=a, r=r, rw=rw, ew=ew, ewr=ewr, spy=sp, uh=uh)


def pick(keep, n=50):
    """앞에서부터 keep 인 종목 n개의 마스크."""
    m = keep & (np.cumsum(keep, 1) <= n)
    assert (m.sum(1) == n).all(), "후보 부족"
    return m


def avg(v, m):
    m = m & np.isfinite(v); n = m.sum(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(m, np.nan_to_num(v), 0).sum(1) / n


def cells(h, z, full=False):
    """z = 앵커 × 11 순위표(섞은 것일 수 있음). 비용 없는 앵커별 값."""
    q = P[h]; a = q["a"]; e = et[a]; zz = np.where(e >= 0, np.take_along_axis(z[a], np.maximum(e, 0), 1), 5)
    hot, cold = zz <= 3, zz >= 9
    base = np.zeros(e.shape, bool); base[:, :50] = True
    t200 = np.zeros(e.shape, bool); t200[:, :200] = True
    fil = pick(~cold)
    L20, L40, W50 = (np.where(np.isfinite(q["r"]), f, np.nan) for f in (q["r"] <= -.2, q["r"] <= -.4, q["r"] >= .5))
    o = dict(S1=avg(q["rw"], fil) - avg(q["rw"], base), S2=avg(L20, fil) - avg(L20, base),
             S3=avg(q["rw"], t200 & hot) - avg(q["rw"], t200 & cold), S4=avg(L20, t200 & hot) - avg(L20, t200 & cold))
    if full:
        o["chg"] = (fil & ~base).sum(1) / 50
        honly = hot & (np.cumsum(hot, 1) <= 50); nh = honly.sum(1)
        b3 = ((base & hot).sum(1) >= 3) & ((base & cold).sum(1) >= 3)
        nn = lambda x: np.where(b3, x, np.nan)
        o.update(S1_raw=avg(q["r"], fil) - avg(q["r"], base), S2_L40=avg(L40, fil) - avg(L40, base), S2_W50=avg(W50, fil) - avg(W50, base),
                 S3_raw=avg(q["r"], t200 & hot) - avg(q["r"], t200 & cold), S4_L40=avg(L40, t200 & hot) - avg(L40, t200 & cold), S4_W50=avg(W50, t200 & hot) - avg(W50, t200 & cold),
                 hot200_L20=avg(L20, t200 & hot), cold200_L20=avg(L20, t200 & cold), hot200_L40=avg(L40, t200 & hot), cold200_L40=avg(L40, t200 & cold),
                 hot200_rw=avg(q["rw"], t200 & hot), cold200_rw=avg(q["rw"], t200 & cold),
                 hotonly_ret=np.where(nh == 50, avg(q["rw"], honly) - avg(q["rw"], base), np.nan), hotonly_L20=np.where(nh == 50, avg(L20, honly) - avg(L20, base), np.nan),
                 t50_hc_ret=nn(avg(q["rw"], base & hot) - avg(q["rw"], base & cold)), t50_hc_L20=nn(avg(L20, base & hot) - avg(L20, base & cold)),
                 base_spy=avg(q["r"], base) - q["spy"] - COST, fil_spy=avg(q["r"], fil) - q["spy"] - COST, base_ew=avg(q["rw"], base) - q["ew"], fil_ew=avg(q["rw"], fil) - q["ew"],
                 base_L20=avg(L20, base), fil_L20=avg(L20, fil), base_L40=avg(L40, base), fil_L40=avg(L40, fil), base_W50=avg(W50, base), fil_W50=avg(W50, fil),
                 uni_hc_ret=np.nan, uni_hc_L20=np.nan, uni_hc_L40=np.nan, uni_hc_W50=np.nan)
    return o


def fast(h):
    """섞은 짝 500벌용: S1~S4 평균만 빠르게(cells 와 같은 정의, 비용 없음)."""
    q = P[h]; a = q["a"]; e = et[a]; g = np.isfinite(q["r"]); ee = np.where(e >= 0, e, 11); n = len(a)
    val = np.stack([np.where(g, np.nan_to_num(q["rw"]), 0), np.where(g, q["r"] <= -.2, 0), g.astype(float)])          # 합을 낼 값 · 급락 · 개수
    base = val[:, :, :50].sum(2)
    sec = np.zeros((3, n, 12)); row = np.repeat(np.arange(n), 200)
    for j in range(3):
        np.add.at(sec[j], (row, ee[:, :200].ravel()), val[j, :, :200].ravel())

    def f(p):
        z = np.column_stack([Z_cur[0][a][:, p], np.full(n, 5.0)]); hot, cold = z <= 3, z >= 9
        keep = ~np.take_along_axis(cold, ee, 1); m = keep & (np.cumsum(keep, 1, dtype=np.int32) <= 50)
        assert (m.sum(1) == 50).all(), "후보 부족"
        F = np.einsum("jak,ak->ja", val, m); H, C = (sec * hot).sum(2), (sec * cold).sum(2)
        with np.errstate(invalid="ignore", divide="ignore"):
            return ((F[0] / F[2] - base[0] / base[2]).mean(), (F[1] / F[2] - base[1] / base[2]).mean(), (H[0] / H[2] - C[0] / C[2]).mean(), (H[1] / H[2] - C[1] / C[2]).mean())
    return f


Z_cur = [None]
rng = np.random.default_rng(20270101); perms = []
while len(perms) < 500:
    p = rng.permutation(11)
    if (p != np.arange(11)).any():
        perms.append(p)
WANT = dict(S1=1, S2=-1, S3=1, S4=-1)
rows, anchor = [], []
for b in (20, 60):
    for h in (20, 60):
        o = cells(h, Z[b], full=True); dts = D[ks[P[h]["a"]]]; yr = np.array([d[:4] for d in dts])
        for j, n in enumerate(("uni_hc_ret", "uni_hc_L20", "uni_hc_L40", "uni_hc_W50")):
            o[n] = P[h]["uh"][b][:, j]
        gross = {s: o[s].mean() for s in WANT}
        o["S1_gross"] = o["S1"]; o["S1_50bp"] = o["S1"] - .005 * o["chg"]; o["S1"] = o["S1"] - COST * o["chg"]
        Z_cur[0] = Z[b]; f = fast(h)
        assert np.allclose(f(np.arange(11)), [gross[s] for s in WANT], atol=1e-12)            # 빠른 판이 cells 와 같은지
        with ThreadPoolExecutor(6) as ex:
            pl = dict(zip(WANT, np.array(list(ex.map(f, perms))).T))
        for n, x in o.items():
            x = np.asarray(x, float); g = np.isfinite(x); m = 16 if n in WANT else 1
            c = T.mean_ci(x, m); parts = [x[g & (yr == y)].mean() for y in ("2024", "2025", "2026")]
            row = dict(L=b, h=h, stat=n, n=int(g.sum()), est=x[g].mean(), lo95=c[0], hi95=c[1], lob=c[2], hib=c[3], y2024=parts[0], y2025=parts[1], y2026=parts[2])
            if n in WANT:
                q = np.array(pl[n]); d = gross[n] - q.mean()
                row.update(p=(1 + (np.abs(q - q.mean()) >= abs(d)).sum()) / 501, placebo_mean=q.mean(), placebo_sd=q.std(ddof=1))
                row["label"] = T.label(row["est"], c, row["p"], np.sign(d), parts, WANT[n])
            rows.append(row)
        anchor.append(pd.DataFrame(dict(date=dts, L=b, h=h, **{n: np.round(o[n], 6) for n in ("S1", "S2", "S3", "S4", "chg", "base_L20", "fil_L20", "base_L40", "fil_L40", "base_spy", "fil_spy")})))
R = pd.DataFrame(rows)

# ── §5 섹터 ETF 자체 ──
E = M[L.ETFS].to_numpy(); sp = M.SPY.to_numpy(); n = len(M); er = []
for b in (20, 60):
    z = L.sector_rank(M, b)[0].to_numpy()
    for h in (20, 60):
        t = np.flatnonzero(np.isfinite(z).sum(1) >= 9); t = t[t + 1 + h < n]
        F = E[t + 1 + h] / E[t + 1] - 1; S = sp[t + 1 + h] / sp[t + 1] - 1; zt = z[t]
        if NOISE:
            F = np.where(np.isfinite(F), rngN.standard_normal(F.shape) * .05, np.nan); S = np.zeros(len(t))
            if PLANT and b == 60:
                F = F + np.where(zt <= 3, .02, 0)

        def hc(zp):
            """그날 순위와 수익이 모두 있는 ETF 끼리 다시 순위를 매겨 강한 3 · 약한 3."""
            q = np.where(np.isfinite(zp) & np.isfinite(F), zp, np.nan); m = np.isfinite(q).sum(1)
            rr = np.argsort(np.argsort(np.where(np.isfinite(q), q, 99), axis=1, kind="stable"), axis=1) + 1.0
            H, C = rr <= 3, (rr > (m - 3)[:, None]) & (rr <= m[:, None])
            return H, C
        H, C = hc(zt); f0 = np.nan_to_num(F); hot, cold = (f0 * H).sum(1) / 3, (f0 * C).sum(1) / 3
        pl = [[], []]
        for p in perms:
            HH, CC = hc(zt[:, p]); x = (f0 * HH).sum(1) / 3
            pl[0].append((x - (f0 * CC).sum(1) / 3).mean()); pl[1].append((x - S).mean())
        d = M.index[t].to_numpy()
        for s, x, cost, q in (("E1", hot - cold, 0, pl[0]), ("E2", hot - S, COST_ETF, pl[1])):
            c = T.mean_ci(x - cost, 8); q = np.array(q); dd = x.mean() - q.mean(); y = x - cost
            parts = [y[:len(y) // 2].mean(), y[len(y) // 2:].mean()]; p = (1 + (np.abs(q - q.mean()) >= abs(dd)).sum()) / 501
            er.append(dict(L=b, h=h, stat=s, first=d[0], last=d[-1], n=len(y), est=y.mean(), lo95=c[0], hi95=c[1], lob=c[2], hib=c[3], half1=parts[0], half2=parts[1],
                           pre2010=y[d < "20100101"].mean(), since2010=y[d >= "20100101"].mean(), p=p, placebo_mean=q.mean(), placebo_sd=q.std(ddof=1), label=T.label(y.mean(), c, p, np.sign(dd), parts, 1)))
        A = np.isfinite(F)
        for thr in (-.2, -.4):
            X = F <= thr; dif = (X & H).sum(1) / 3 - (X & C).sum(1) / 3; c = T.mean_ci(dif, 1)
            er.append(dict(L=b, h=h, stat=f"tail{int(-thr * 100)}", first=d[0], last=d[-1], n=len(t), est=dif.mean(), lo95=c[0], hi95=c[1], hot=(X & H).sum() / H.sum(), cold=(X & C).sum() / C.sum(), all=(X & A).sum() / A.sum()))
ER = pd.DataFrame(er)

# ── §8 등급 ──
g = lambda b, h, s: R[(R.L == b) & (R.h == h) & (R.stat == s)].iloc[0]
cand, close = [], True
for b in (20, 60):
    for h in (20, 60):
        s1, s2, s3, s4 = (g(b, h, s) for s in WANT); e1, e2 = (ER[(ER.L == b) & (ER.h == h) & (ER.stat == s)].iloc[0] for s in ("E1", "E2"))
        if (s1.label == "통과" or (s2.label == "통과" and s1.est >= 0)) and s3.est > 0 and s4.est < 0 and e1.est > 0 and e2.est > 0:
            cand.append(f"RS{b}/h{h}")
        close &= all(x.label not in ("통과", "기움") for x in (s1, s2, s3, s4, e1)) and s1.hib < {20: .005, 60: .015}[h] and s2.lob > -.25 * g(b, h, "base_L20").est
grade = "채택 후보" if cand else ("닫음" if close else "보류")
pd.set_option("display.width", 250, "display.max_rows", 300, "display.max_columns", 30)
pct = lambda x: x.round(5)
log("\n## §4 종목 (비율, 1 = 100%)"); log(pct(R).drop(columns=["lob", "hib"]).to_string(index=False))
log("\n## 보정 구간"); log(pct(R[R.stat.isin(WANT)])[["L", "h", "stat", "est", "lob", "hib", "label"]].to_string(index=False))
log("\n## §5 섹터 ETF"); log(pct(ER).to_string(index=False))
log(f"\n섹터 회전 등급: {grade} {cand}")
R.to_csv(OUT / "sector_cells.csv", index=False, float_format="%.6f", lineterminator="\n"); ER.to_csv(OUT / "sector_etf_cells.csv", index=False, float_format="%.6f", lineterminator="\n")
pd.concat(anchor).to_csv(OUT / "sector_anchors.csv", index=False, lineterminator="\n")
(OUT / "sector_grade.txt").write_text(grade + "\n", encoding="utf-8", newline="\n")
(OUT / "sector_log.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
