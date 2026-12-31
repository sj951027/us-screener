# -*- coding: utf-8 -*-
"""r02_compare.py — 독립 재계산(out/r01_results.csv)과 본 계산(types · filters · mix.csv)의 대조. → out/compare_r01.txt"""
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
r=pd.read_csv("out/r01_results.csv",encoding="utf-8-sig"); T=pd.read_csv("out/types.csv"); T=T[T.cut=="주"]; F=pd.read_csv("out/filters.csv"); M=pd.read_csv("out/mix.csv"); M=M[M.view.str.startswith("다시")]
o=[]
for x in r.itertuples():
    if x.table=="mix": q=M[(M["pop"]==x.pop)&(M.group==x.group)]; c="share"
    elif x.table=="types": q=T[(T["pop"]==x.pop)&(T.group==x.group)&(T.h==x.h)]; c=x.stat.replace("_diff_lo","_lo").replace("_diff_hi","_hi")
    else: q=F[(F["filter"]==x.group.replace("펀드·ETN","펀드"))&(F.N==int("".join(ch for ch in str(x.pop) if ch.isdigit())))&(F.h==x.h)]; c=x.stat.replace("_diff_lo","_lo").replace("_diff_hi","_hi")
    if len(q)!=1 or c not in q: o.append((x.table,x.pop,x.group,x.h,x.stat,x.value,np.nan)); continue
    o.append((x.table,x.pop,x.group,x.h,x.stat,x.value,q[c].iloc[0]))
C=pd.DataFrame(o,columns="table pop group h stat recompute main".split()); C["d"]=(C.recompute-C.main).abs()
u=C[C.main.isna()&C.recompute.notna()]; k=C.dropna(subset=["d"]); ci=k.stat.str.contains("_lo|_hi"); n=k.stat.isin(["stock_days","n_symbols","n_days","replaced"])
with open("out/compare_r01.txt","w",encoding="utf-8",newline="\n") as f:
    for a in (f"대조한 값 {len(k)}개(점추정 {int((~ci&~n).sum())} · 구간 끝 {int((ci&~n).sum())} · 개수 {int(n.sum())}) · 짝을 못 찾은 값 {len(u)}개",f"점추정 최대 차 {k[~ci&~n].d.max()*100:.6f}%p · 구간 끝 최대 차 {k[ci&~n].d.max()*100:.4f}%p · 개수 최대 차 {k[n].d.max():.6f}","차이가 큰 구간 끝 5개",k[ci&~n].nlargest(5,"d").to_string(index=False)): print(a); print(a,file=f)
print(u.head().to_string())
