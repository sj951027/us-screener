import sys,re
sys.stdout.reconfigure(encoding='utf-8')
src=open('an.py',encoding='utf-8').read()
# reuse up to P1/C1 build, skipping heavy loops
a=src.index("Ucache={}"); b=src.index("print('== B.")
c=src.index("p1['ym']="); 
code=src[:a]+"Ucache={}\n"+src[b:c]
exec(compile(code,'an_part','exec'))
for k,e in ev.items():
    print(k,'사건 종목이 P2 대상 모집단(고유 CIK·2.02 이력)에 속하는 비율 %.3f'%e.s.isin(pop202).mean(),' 하이픈 코드 비율 %.3f'%e.s.str.contains('-').mean())
G=Gd(nD-1)
print('유니버스에서 P2 모집단 밖 종목의 업종 분포',pd.Series(secarr[G&~pops['P2 대상(고유 CIK·2.02 이력 있음)']]).fillna('없음').value_counts().head(8).to_dict())
out=[s for s,g,p in zip(syms,G,pops['P2 대상(고유 CIK·2.02 이력 있음)']) if g and not p]
nm=dict(zip(d['names'].symbol,d['names'].name))
import random; random.seed(1); print([ (s,(nm.get(s) or '')[:40]) for s in random.sample(out,25)])
