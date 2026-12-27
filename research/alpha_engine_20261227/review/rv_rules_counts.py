import sys,pickle,numpy as np,pandas as pd,math,datetime as dt
sys_=__import__("sys"); sys_.stdout.reconfigure(encoding="utf-8")
d=pickle.load(open(sys.argv[1],'rb'))
D=d['D'];C=d['C'];V=d['V'];sec=d['sec'];old=set(d['old'].symbol);first=d['first'];ins=d['ins'];ee=d['ee'];ct=d['ct']
idx={x:i for i,x in enumerate(D)}; syms=C.columns; nD=len(D)
amt=C*V
cnt20=amt.notna().rolling(20,min_periods=1).sum(); mean20=amt.rolling(20,min_periods=1).mean()
Gg=(C>=5)&(cnt20>=15)&(mean20>=1e6)
fmap=dict(zip(first.symbol,first.f))
fser=pd.Series([fmap.get(s,'00000000') for s in syms],index=syms)
late=fser>'20260712'
Ca=C.values; Cff=C.ffill().values; Gga=Gg.values; has=~np.isnan(Ca)
def Gd(i):
    g=Gga[i-1]&has[i]
    ex=(late.values)&(D[i]<fser.values)
    return g&~ex
def ret(i,h): return Cff[i+h]/Ca[i]-1
print('== A. 앵커 규칙 점검')
for d0 in ['20231101','20240801']:
    i=idx[d0]; g=i-1
    den=(Ca[g]>=5)&(mean20.values[g]>=1e6)
    for k in (19,20,21):
        print(d0,'g',D[g],'분모',den.sum(),f'D[i(g)-{k}]={D[g-k]} 보유율 %.4f'%(has[g-k][den].mean()))
    G=Gd(i); o=np.array([s in old for s in syms])
    print(d0,'가드 통과',G.sum(),'재수집(20230713 전 봉 있음) 비율 %.3f'%o[G].mean(),' rule4 제외 대상(등장일>20260712) 종목수',int(late.sum()),' 목록에 없는 종목',int((fser=='00000000').sum()))
i0=idx['20231101']
# universe mean cache
def boot(xm,nb=20000,seed=20261227):
    xm=np.asarray(xm);n=len(xm);rng=np.random.default_rng(seed)
    st=rng.integers(0,n,size=(nb,math.ceil(n/3)))
    ix=(st[:,:,None]+np.arange(3)[None,None,:])%n
    ix=ix.reshape(nb,-1)[:,:n]; m=xm[ix].mean(1)
    return xm.mean(),np.percentile(m,[2.5,97.5]),np.percentile(m,[0.41667,99.58333])
def monthly(days,vals):
    s=pd.Series(vals,index=[x[:6] for x in days]); return s.groupby(level=0).mean()
print('== C1. 모집단 구성 효과(사건과 무관: 그 모집단 전 종목의 매일 평균 − U)')
sector=dict(zip(sec.symbol,sec.sector))
secarr=np.array([sector.get(s) for s in syms],dtype=object)
ctu=ct[ct.ticker.isin(set(syms))]
nt=ctu.groupby('cik').ticker.nunique(); nc=ct.groupby('ticker').cik.nunique()
okc=set(nt[nt==1].index); cikmap={}
for cik,t in zip(ctu.cik,ctu.ticker):
    if cik in okc and nc[t]==1: cikmap[cik]=t
ee['sym']=ee.cik.map(cikmap)
pop202=set(ee.sym.dropna()); popc=set(cikmap.values())
pops={'P2 대상(고유 CIK·2.02 이력 있음)':np.array([s in pop202 for s in syms]),
      '하이픈/점 없는 코드':np.array([('-' not in s and '.' not in s) for s in syms]),
      'sector_cache 값 있음':np.array([sector.get(s) not in (None,'') for s in syms]),
      '금융(sector=Financial Services)':secarr=='Financial Services'}
print('가드 통과 중 비율(최신일):',{k:round(float(v[Gd(nD-1)].mean()),3) for k,v in pops.items()})
print(pd.Series(secarr[Gd(nD-1)]).fillna('없음').value_counts().head(14).to_dict())
Ucache={}
for h in (20,60):
    days=[];res={k:[] for k in pops};Us=[]
    for i in range(i0,nD-h):
        G=Gd(i); r=ret(i,h); U=np.nanmean(r[G]); Ucache[(i,h)]=U
        days.append(D[i]);Us.append(U)
        for k,v in pops.items(): res[k].append(np.nanmean(r[G&v])-U)
    for k in pops:
        xm=monthly(days,res[k]).values; m,c95,cb=boot(xm)
        print(f'h{h} {k}: 달 {len(xm)} M=%+.3f%%p 95%%[%+.3f,%+.3f] Bonf6[%+.3f,%+.3f]'%(m*100,c95[0]*100,c95[1]*100,cb[0]*100,cb[1]*100))
print('== B. P1 / C1 사건 구성(수익 없음)')
x=ins[((ins.is_officer==1)|(ins.is_director==1))&(ins.shares>0)&(ins.price>0)&ins.filed.notna()&(ins.symbol.fillna('')!='')].copy()
allp=ins[(ins.shares>0)]
td=pd.to_datetime(allp.trans_date,errors='coerce')
hist=set(zip(allp.issuer_cik[td.notna()],allp.owner_cik[td.notna()],td.dt.year[td.notna()].astype(int),td.dt.month[td.notna()].astype(int)))
xt=pd.to_datetime(x.trans_date,errors='coerce')
def routine(ic,oc,t):
    if pd.isna(t): return False
    return all((ic,oc,t.year-k,t.month) in hist for k in (1,2,3))
x['routine']=[routine(a,b,t) for a,b,t in zip(x.issuer_cik,x.owner_cik,xt)]
print('행',len(x),'정례 행 비율 %.4f'%x.routine.mean(), ' filed>=2023-10 행의 정례 비율 %.4f'%x[x.filed>='2023-10-01'].routine.mean())
x=x[~x.routine].copy(); x['F']=pd.to_datetime(x.filed); x['lag']=(x.F-xt[x.index]).dt.days
x=x[x.F>='2023-01-01']
Dts=pd.to_datetime(D)
def entry_idx(F):
    j=np.searchsorted(Dts.values,np.datetime64(F),side='right'); return j if j<nD else None
symi={s:k for k,s in enumerate(syms)}
def build(kind,dedup_before_guard=True):
    out=[]
    for s,gdf in x.groupby('symbol'):
        gdf=gdf.sort_values('F'); Fs=gdf.F.values; ow=gdf.owner_cik.values; last=None
        for F in np.unique(Fs):
            m=(Fs<=F)&(Fs>=F-np.timedelta64(29,'D')); N=len(set(ow[m]))
            if (kind=='P1' and N<2) or (kind=='C1' and N!=1): continue
            ok=None
            if not dedup_before_guard:
                ok=passes(s,F)
                if not ok: continue
            if last is not None and (F-last)<=np.timedelta64(90,'D'): continue
            last=F
            lagmax=np.nanmax(gdf.lag.values[m]) if np.isfinite(gdf.lag.values[m]).any() else np.nan
            sameday=len(set(ow[Fs==F]))
            out.append((s,pd.Timestamp(F),N,lagmax,sameday))
    return pd.DataFrame(out,columns=['s','F','N','lagmax','sameday'])
def passes(s,F):
    j=entry_idx(F)
    if j is None or s not in symi or D[j]<'20231101': return False
    return bool(Gd(j)[symi[s]])
ev={}
for kind in ('P1','C1'):
    a=build(kind,True); a['j']=[entry_idx(F) for F in a.F]; a['ok']=[passes(s,F) for s,F in zip(a.s,a.F)]
    b=build(kind,False)
    print(kind,'신호 단위 사건(2023~)',len(a),' → 가드·기간 통과',int(a.ok.sum()),' | 순서를 바꿔(가드 뒤 중복 제거)',len(b), ' 두 방식의 사건 집합 차이', len(set(zip(a[a.ok].s,a[a.ok].F))^set(zip(b.s,b.F))))
    ev[kind]=a[a.ok].copy()
p1,c1=ev['P1'],ev['C1']
p1['ym']=[D[j][:6] for j in p1.j]; c1['ym']=[D[j][:6] for j in c1.j]
print('P1 달별 사건수 min/중앙/max',p1.groupby('ym').size().min(),p1.groupby('ym').size().median(),p1.groupby('ym').size().max(),'달수',p1.ym.nunique(),' n<5 달',int((p1.groupby('ym').size()<5).sum()))
print('P1 연도별',p1.F.dt.year.value_counts().sort_index().to_dict(),' filed>=2026-04(새 분기) 사건',int((p1.F>='2026-04-01').sum()))
print('P1 N 분포',p1.N.clip(upper=5).value_counts().sort_index().to_dict(),' 같은 날 2명 이상 공시로 성립 %.3f'%(p1.sameday>=2).mean())
print('P1 창 안 최대 (공시−거래)일수 >10일 %.3f >30일 %.3f >365일 %.3f | C1 >30일 %.3f'%((p1.lagmax>10).mean(),(p1.lagmax>30).mean(),(p1.lagmax>365).mean(),(c1.lagmax>30).mean()))
# overlap
c1by={s:g.F.values for s,g in c1.groupby('s')}; p1by={s:g.F.values for s,g in p1.groupby('s')}
def near(by,s,F,lo,hi):
    a=by.get(s); 
    if a is None: return False
    dd=(a-np.datetime64(F)).astype('timedelta64[D]').astype(int); return bool(((dd>=lo)&(dd<=hi)).any())
print('P1 사건 중 같은 종목 C1 사건이 앞 1~30일 안: %.3f / 앞 1~90일: %.3f'%(np.mean([near(c1by,s,F,-30,-1) for s,F in zip(p1.s,p1.F)]),np.mean([near(c1by,s,F,-90,-1) for s,F in zip(p1.s,p1.F)])))
print('C1 사건 중 뒤 1~30일 안에 P1 성립: %.3f / 뒤 1~60거래일≈90일: %.3f / 앞 1~90일에 P1: %.3f / 앞뒤 90일 어디든: %.3f'%(np.mean([near(p1by,s,F,1,30) for s,F in zip(c1.s,c1.F)]),np.mean([near(p1by,s,F,1,90) for s,F in zip(c1.s,c1.F)]),np.mean([near(p1by,s,F,-90,-1) for s,F in zip(c1.s,c1.F)]),np.mean([near(p1by,s,F,-90,90) for s,F in zip(c1.s,c1.F)])))
print('C1 사건수',len(c1))
# composition: liquidity quintile & sector
m20=mean20.values
def comp(e,label):
    q=[];fin=[];nosec=[]
    for s,j in zip(e.s,e.j):
        G=Gd(j); v=m20[j-1]; k=symi[s]; q.append((v[G]<v[k]).mean()); fin.append(secarr[k]=='Financial Services'); nosec.append(secarr[k] in (None,''))
    q=np.array(q)
    print(label,'n',len(e),'가드일 거래대금 유니버스 내 백분위: 중앙 %.2f, 하위 1/3 비율 %.2f, 상위 1/3 비율 %.2f | 금융 비율 %.3f | 업종 없음 %.3f'%(np.median(q),(q<1/3).mean(),(q>2/3).mean(),np.mean(fin),np.mean(nosec)))
    return q
comp(p1,'P1'); comp(c1,'C1')
def matched(e,label):
    for h in (20,60):
        days=[];val=[]
        for s,j in zip(e.s,e.j):
            if j+h>=nD: continue
            G=Gd(j); v=m20[j-1]; k=symi[s]; r=ret(j,h)
            qs=np.quantile(v[G],[.2,.4,.6,.8]); b=np.searchsorted(qs,v); fin=(secarr=='Financial Services')
            mm=G&(b==b[k])&(fin==fin[k]); mm[k]=False
            if mm.sum()<5: continue
            days.append(D[j]); val.append(np.nanmean(r[mm])-Ucache[(j,h)])
        s_=pd.Series(val,index=[x_[:6] for x_ in days]); g=s_.groupby(level=0); xm=g.mean()[g.size()>=5].values
        m,c95,cb=boot(xm)
        print(f'{label} h{h}: 같은 날·같은 거래대금 5분위·금융 여부의 다른 종목 평균 − U (사건 종목 자신 제외): 사건 {len(val)} 달 {len(xm)} M=%+.3f%%p 95%%[%+.3f,%+.3f] Bonf6[%+.3f,%+.3f]'%(m*100,c95[0]*100,c95[1]*100,cb[0]*100,cb[1]*100))
matched(p1,'P1 맞춤 가짜'); matched(c1,'C1 맞춤 가짜')
print('== P2 전체 실적 사건(EAR 무관) 구성')
import zoneinfo
acc=pd.to_datetime(ee.accepted,utc=True).dt.tz_convert('America/New_York')
ee['a']=acc.dt.strftime('%Y%m%d'); ee['t']=acc.dt.strftime('%H:%M:%S')
e=ee[ee.sym.notna()&(ee.a>='20230713')].copy()
Darr=np.array(D)
def Ridx(a,t):
    if a in idx and t<'16:00:00': return idx[a]
    j=np.searchsorted(Darr,a,side='right'); return j if j<nD else None
e['R']=[Ridx(a,t) for a,t in zip(e.a,e.t)]
e=e[e.R.notna()].copy(); e['R']=e.R.astype(int)
e=e[[has[R][symi[s]] and R>0 and has[R-1][symi[s]] for s,R in zip(e.sym,e.R)]]
e=e.sort_values(['sym','R','accepted'])
def dedup(df,guardfirst):
    keep=[]
    for s,g in df.groupby('sym'):
        last=None
        for R,acc_ in zip(g.R,g.index):
            j=R+1
            okg=(j<nD) and D[j]>='20231101' and bool(Gd(j)[symi[s]])
            if guardfirst and not okg: continue
            dR=pd.Timestamp(D[R])
            if last is not None and 1<=(dR-last).days<=45: continue
            if last is not None and (dR-last).days==0: continue
            last=dR
            if okg: keep.append((s,R,j))
    return pd.DataFrame(keep,columns=['s','R','j'])
pa=dedup(e,False); pb=dedup(e,True)
print('P2∪C2 사건: 신호 단위 중복 제거 뒤 가드',len(pa),' / 가드 뒤 중복 제거',len(pb),' 차이',len(set(zip(pa.s,pa.R))^set(zip(pb.s,pb.R))))
pa['ym']=[D[j][:6] for j in pa.j]; sz=pa.groupby('ym').size()
print('달별 사건수: min %d 중앙 %d max %d, 달수 %d; 상위 12개 달의 사건 비중 %.3f'%(sz.min(),sz.median(),sz.max(),len(sz),sz.sort_values().tail(12).sum()/sz.sum()))
print(sz.to_dict())
half={'20231124','20240703','20241129','20241224','20250703','20251128','20251224','20261127','20261224'}
eh=e[e.a.isin(half)]
print('조기 폐장일 접수 사건',len(eh),' 그중 13:00~16:00 ET 접수',int(((eh.t>='13:00:00')&(eh.t<'16:00:00')).sum()))
print('장중(09:30~16:00) 접수 비율 %.3f, 15:00~16:00 %.4f'%(((e.t>='09:30:00')&(e.t<'16:00:00')).mean(),((e.t>='15:00:00')&(e.t<'16:00:00')).mean()))
pa=pa.rename(columns={'s':'s'}); comp(pa.sample(min(len(pa),6000),random_state=1),'P2∪C2(표본 6000)')
matched(pa.sample(min(len(pa),6000),random_state=1),'P2∪C2 맞춤 가짜(표본 6000)')
# per-day concurrency
perday=pa.groupby('j').size()
print('진입일별 실적 사건 수: 중앙 %d p90 %d max %d ; P1 진입일별 중앙 %d max %d'%(perday.median(),perday.quantile(.9),perday.max(),p1.groupby('j').size().median(),p1.groupby('j').size().max()))
nl=[s for s in syms if s not in fmap]
lastbar=C[nl].apply(lambda c:c.last_valid_index()); firstbar=C[nl].apply(lambda c:c.first_valid_index())
print('목록에 없는 종목',len(nl),'마지막 봉 분포',lastbar.str[:6].value_counts().sort_index().tail(8).to_dict(),' 가드 통과(20250102)',int(Gd(idx['20250102'])[[symi[s] for s in nl]].sum()), nl[:25])
