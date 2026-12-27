# -*- coding: utf-8 -*-
"""SPEC.md 만 보고 사건 목록까지만 구현(수익·EAR·VR 계산 없음). 구현 중 갈리는 선택은 변형으로 건수를 센다."""
import sqlite3, sys, bisect, collections, datetime as dt
import numpy as np, pandas as pd
from zoneinfo import ZoneInfo
B="C:/Users/SAMSUNG/AppData/Local/Temp/claude/s/752554869148/scratchpad/dbdl/x/us-screener-data/"
def con(n): return sqlite3.connect("file:"+B+n+"?mode=ro",uri=True)
sys.stdout.reconfigure(encoding="utf-8")
P=lambda *a: print(*a, flush=True)

# ---------- D ----------
ko=con("us_ohlcv.db")
cnt=pd.read_sql("select date,count(*) n from daily_ohlcv where date>='20230713' group by date order by date",ko)
mx=cnt.n.max(); D=cnt[cnt.n>=0.1*mx].date.tolist(); dropped=cnt[cnt.n<0.1*mx]
P("D",len(D),D[0],D[-1],"max rows/day",mx,"dropped dates",dropped.values.tolist())
cnt_all=pd.read_sql("select date,count(*) n from daily_ohlcv where date>='20230713' and close>0 group by date",ko)
P("D if rows counted only close>0:", int((cnt_all.n>=0.1*cnt_all.n.max()).sum()))
iD={d:i for i,d in enumerate(D)}
o=pd.read_sql("select symbol,date,close,volume from daily_ohlcv where date>='20230713'",ko)
P("rows",len(o),"bad close",int((o.close.isna()|(o.close<=0)).sum()), "non-D rows", int((~o.date.isin(iD)).sum()))
allsym_ever=set(r[0] for r in ko.execute("select distinct symbol from daily_ohlcv"))
allsym_D=set(o.symbol.unique())
P("symbols ever",len(allsym_ever),"symbols in date>=20230713",len(allsym_D))
o=o[o.date.isin(iD) & o.close.notna() & (o.close>0)]
C=o.pivot(index="date",columns="symbol",values="close").reindex(D)
V=o.pivot(index="date",columns="symbol",values="volume").reindex(D)
syms=list(C.columns); iS={s:i for i,s in enumerate(syms)}
Cn=C.values; Vn=V.values.astype(float); has=~np.isnan(Cn)
amt=np.where(has,Cn*Vn,0.0)
cs=lambda a: np.vstack([np.zeros((1,a.shape[1])),np.cumsum(a,axis=0)])
cb=cs(has.astype(float)); ca=cs(amt)
nD=len(D)
# 가드 판정일 g 기준 값 (g>=19 일 때만 20일 창이 D 안에 온전히 있음)
nb=np.full(Cn.shape,np.nan); am=np.full(Cn.shape,np.nan)
nb[19:]=cb[20:]-cb[:-20]; sm=ca[20:]-ca[:-20]
with np.errstate(invalid="ignore",divide="ignore"): am[19:]=np.where(nb[19:]>0,sm/nb[19:],np.nan)
P("g index <19 (창이 D 밖): D[19] =",D[19])
# listing first seen
ks=con("us_seed.db")
first=dict(ks.execute("select symbol,min(date) from listing_daily group by symbol"))
fs=np.array([first.get(s,"") for s in syms])
late=np.array([f>"20260712" for f in fs])
P("ohlcv symbols never in listing:",int((fs=="").sum()),"first seen after 20260712:",int(late.sum()))
def guard_at(g):  # g index -> bool arrays per condition
    c1=has[g]&(Cn[g]>=5); c2=(nb[g]>=15)&(am[g]>=1e6)
    return c1,c2
def G(si,di):
    """returns (pass, reason)"""
    g=di-1
    if g<19: return False,"window_outside_D"
    if not has[g,si]: return False,"no_bar_g"
    if Cn[g,si]<5: return False,"close<5"
    if nb[g,si]<15: return False,"bars<15"
    if am[g,si]<1e6: return False,"amt<1M"
    if late[si] and D[di]<fs[si]: return False,"rule4"
    return True,"ok"
# 90% 점검
d0=bisect.bisect_left(D,"20231101"); g0=d0-1
P("first entry day",D[d0],"g",D[g0],"D[i(g)-19]",D[g0-19])
den=has[g0]&(Cn[g0]>=5)&(am[g0]>=1e6); num=den&has[g0-19]
P("90%% check: %d/%d = %.4f"%(num.sum(),den.sum(),num.sum()/den.sum()))
den2=den&~(late&(D[d0]<fs)); P("  (rule4 뺀 분모) %d/%d"%((den2&has[g0-19]).sum(),den2.sum()))
uni=[int(sum(1 for _ in [0])) ]
# 비교군 크기
us=[]
for di in range(d0,nD):
    c1,c2=guard_at(di-1); u=c1&c2&~(late&(D[di]<fs))&has[di]; us.append(u.sum())
P("U(d) size min/med/max",min(us),int(np.median(us)),max(us))

def next_td(datestr):  # first D date > datestr (YYYYMMDD)
    i=bisect.bisect_right(D,datestr); return i if i<nD else None
def ymd(s): return s.replace("-","")
def cal(s): return dt.date(int(s[:4]),int(s[4:6]),int(s[6:8]))

# ---------- P1 ----------
kf=con("us_fundamentals.db")
it=pd.read_sql("select accn,issuer_cik,symbol,owner_cik,is_officer,is_director,trans_date,code,shares,price,filed from insider_tx",kf)
P("\n== P1 == rows",len(it))
P("null owner_cik",int(it.owner_cik.isna().sum()),"null issuer_cik",int(it.issuer_cik.isna().sum()),"null trans_date",int(it.trans_date.isna().sum()))
it["sym"]=it.symbol.fillna("").str.strip().str.upper()
P("symbol 바뀌는 행(대문자/공백):",int((it.sym!=it.symbol).sum()))
bad_td=~it.trans_date.fillna("").str.match(r"^\d{4}-\d{2}-\d{2}$"); P("trans_date 형식 불량",int(bad_td.sum()))
ty=it.trans_date.str[:4].astype(int); tm=it.trans_date.str[5:7].astype(int)
P("trans_date 연도 <2000 또는 > filed 연도:",int(((ty<2000)|(ty>it.filed.str[:4].astype(int))).sum()), " trans_date>filed:",int((it.trans_date>it.filed).sum()))
allP=it[(it.code=="P")&(it.shares>0)]
keyset=set(zip(allP.issuer_cik,allP.owner_cik,ty[allP.index],tm[allP.index]))
rows=it[(it.code=="P")&((it.is_officer==1)|(it.is_director==1))&(it.shares>0)&(it.price>0)&(it.sym!="")].copy()
P("기본 행",len(rows),"symbols",rows.sym.nunique())
rty=ty[rows.index].values; rtm=tm[rows.index].values
rows["routine"]=[all((ic,oc,y-k,m) in keyset for k in (1,2,3)) for ic,oc,y,m in zip(rows.issuer_cik,rows.owner_cik,rty,rtm)]
P("정례 행",int(rows.routine.sum()), "(%.2f%%)"%(100*rows.routine.mean()))
# 정례 판정을 filed 연월로 하면?
fy=rows.filed.str[:4].astype(int).values; fm=rows.filed.str[5:7].astype(int).values
r2=[all((ic,oc,y-k,m) in keyset for k in (1,2,3)) for ic,oc,y,m in zip(rows.issuer_cik,rows.owner_cik,fy,fm)]
P("  (참고) trans_date 대신 filed 연월로 판정하면 정례 행",sum(r2))
# 정례 키를 symbol 로 하면?
keyset_s=set(zip(allP.symbol.fillna('').str.strip().str.upper(),allP.owner_cik,ty[allP.index],tm[allP.index]))
r3=[all((s,oc,y-k,m) in keyset_s for k in (1,2,3)) for s,oc,y,m in zip(rows.sym,rows.owner_cik,rty,rtm)]
P("  (참고) issuer_cik 대신 symbol 키면 정례 행",sum(r3))
nr=rows[~rows.routine].copy()
# symbol 에 issuer_cik 둘 이상
mi=nr.groupby("sym").issuer_cik.nunique(); P("issuer_cik 2개 이상인 symbol",int((mi>1).sum()),"그 행수",int(nr.sym.isin(mi[mi>1].index).sum()))
mi2=nr[nr.filed>="2023-07-13"].groupby("sym").issuer_cik.nunique(); P("  filed>=2023-07-13 만:",int((mi2>1).sum()), list(mi2[mi2>1].index[:15]))
P("시세에 없는 symbol 행 비율(filed>=2023-07-13): %.3f"%(1-nr[nr.filed>="2023-07-13"].sym.isin(iS).mean()))
junk=nr[~nr.sym.isin(allsym_ever)].sym.value_counts().head(12); P("시세에 없는 symbol 상위",junk.to_dict())
P("완전 중복 행(accn,owner,trans_date,shares,price):",int(nr.duplicated(["accn","owner_cik","trans_date","shares","price"]).sum()))
nr["F"]=nr.filed.map(ymd); nr["Fd"]=pd.to_datetime(nr.filed).dt.date

def p1_events(df, key="sym"):
    """returns dict key -> list of (F date, N)"""
    out={}
    for s,g in df.groupby(key):
        g=g.sort_values("Fd"); fd=g.Fd.values; oc=g.owner_cik.values
        res=[]
        for F in sorted(set(fd)):
            lo=F-dt.timedelta(days=29)
            m=(fd>=lo)&(fd<=F)
            res.append((F,len(set(oc[m]))))
        out[s]=res
    return out
FN=p1_events(nr)
tot=sum(len(v) for v in FN.values()); P("(s,F) 공시일 수",tot,"N>=2",sum(1 for v in FN.values() for F,n in v if n>=2),"N==1",sum(1 for v in FN.values() for F,n in v if n==1))

def entry(s,F):
    """F: date. returns (di, status)"""
    di=next_td(F.strftime("%Y%m%d"))
    if di is None: return None,"after_D_end"
    if D[di]<"20231101": return di,"before_20231101"
    if s not in iS: return di,"no_symbol_in_ohlcv"
    si=iS[s]
    ok,why=G(si,di)
    if not ok: return di,why
    if not has[di,si]: return di,"no_bar_d"
    return di,"ok"

def greedy(FN, cond, mode, gap=90, start=None):
    """mode 'pre': 성립일 전부로 탐욕 중복 제거 후 가드. 'post': 가드·진입 통과('ok')한 것만 받아들인 사건으로 센다.
       start: 탐욕 사슬 시작 F(날짜) — None 이면 자료 처음(2019)부터."""
    ev=[]; reasons=collections.Counter()
    for s,lst in FN.items():
        last=None
        for F,n in lst:
            if not cond(n): continue
            if start and F<start: continue
            if mode=="pre":
                if last is not None and (F-last).days<=gap: reasons["dedup"]+=1; continue
                last=F
                di,st=entry(s,F); reasons[st]+=1
                if st=="ok": ev.append((s,F,di,n))
            else:
                di,st=entry(s,F)
                if st!="ok": reasons[st]+=1; continue
                if last is not None and (F-last).days<=gap: reasons["dedup"]+=1; continue
                last=F; reasons["ok"]+=1; ev.append((s,F,di,n))
    return ev,reasons
def mstats(ev,label):
    m=collections.Counter(D[e[2]][:6] for e in ev); v=sorted(m.values())
    allm=sorted(set(d[:6] for d in D[d0:]))
    zero=[x for x in allm if x not in m]
    P("  %-34s n=%d months=%d min/med/max=%d/%s/%d  n_m<5: %d %s  사건 0 달: %d %s  first/last d %s %s"%(label,len(ev),len(m),v[0],np.median(v),v[-1],sum(1 for x in v if x<5),sorted(k for k,x in m.items() if x<5),len(zero),zero[:6]+['..']+zero[-3:] if len(zero)>9 else zero,min(D[e[2]] for e in ev),max(D[e[2]] for e in ev)))
    for h in (20,60): P("     h%d 에서 남는 사건 %d, 달 %d, n_m<5 달 %d"%(h,sum(1 for e in ev if e[2]+h<nD),len(set(D[e[2]][:6] for e in ev if e[2]+h<nD)), sum(1 for x in collections.Counter(D[e[2]][:6] for e in ev if e[2]+h<nD).values() if x<5)))
    return m
P("\n-- P1 (N>=2) --")
resP1={}
for mode,start,lab in [("pre",None,"A 중복제거→가드, 사슬 2019~"),("pre",dt.date(2023,7,13),"A' 중복제거→가드, 사슬 F>=20230713"),("pre",dt.date(2023,10,2),"A'' 사슬 F>=20231002(첫 d 직전 30일)"),("post",None,"B 가드 통과만 '받아들임'")]:
    ev,r=greedy(FN,lambda n:n>=2,mode,start=start); resP1[lab]=ev; P(lab,dict(r)); mstats(ev,lab)
P("\n-- C1 (N==1) --")
resC1={}
for mode,start,lab in [("pre",None,"A"),("pre",dt.date(2023,7,13),"A'"),("post",None,"B")]:
    ev,r=greedy(FN,lambda n:n==1,mode,start=start); resC1[lab]=ev; P(lab,dict(r)); mstats(ev,"C1 "+lab)
# 경계: 90일 정확히, 29일 정확히
evA=resP1["A 중복제거→가드, 사슬 2019~"]; c1A=resC1["A"]
# gap==90 / 91 인 연속 성립일 수
g90=g91=0
for s,lst in FN.items():
    fs_=[F for F,n in lst if n>=2]
    for a,b in zip(fs_,fs_[1:]):
        if (b-a).days==90: g90+=1
        if (b-a).days==91: g91+=1
P("연속 N>=2 성립일 간격이 정확히 90일:",g90," 91일:",g91)
# N 경계: 29일 대신 30일 창이면 N>=2 가 되는 (s,F) 수
nr_=nr
def cntN(days):
    c2=c1=0
    for s,g in nr_[nr_.filed>="2023-06-01"].groupby("sym"):
        fd=g.Fd.values; oc=g.owner_cik.values
        for F in set(fd):
            if F<dt.date(2023,10,1): continue
            n=len(set(oc[(fd>=F-dt.timedelta(days=days))&(fd<=F)]))
            c2+=n>=2; c1+=n==1
    return c2,c1
P("창 29일(30달력일 포함) N>=2,N==1:",cntN(29)," 창 28일:",cntN(28)," 창 30일:",cntN(30))
# C1 빈틈: C1 사건(N=1) 뒤 1~29일 안에 같은 종목 N>=2 성립 / P1 사건과 같은 진입일 / 직전 90일 안에 P1 사건
p1F=collections.defaultdict(list)
for s,F,di,n in evA: p1F[s].append(F)
allge2=collections.defaultdict(list)
for s,lst in FN.items():
    for F,n in lst:
        if n>=2: allge2[s].append(F)
a=b=c=d_=0
for s,F,di,n in c1A:
    if any(0<(x-F).days<=29 for x in allge2.get(s,[])): a+=1
    if any(0<(x-F).days<=90 for x in p1F.get(s,[])): b+=1
    if any(0<(F-x).days<=90 for x in p1F.get(s,[])): c+=1
    if any(0<=(F-x).days<=29 for x in allge2.get(s,[]) ) : d_+=1
P("C1(A) %d 중: 뒤 1~29일 안에 N>=2 성립 %d · 뒤 1~90일 안에 P1 사건 %d · 앞 1~90일 안에 P1 사건 %d"%(len(c1A),a,b,c))
# N=1 인데 같은 owner 가 30일 창에 여러 날 공시(= 한 사람 반복 매수)
# 같은 (s,d) 에 P1·C1 동시
P("P1 과 C1 이 같은 (종목,진입일):",len(set((e[0],e[2]) for e in evA)&set((e[0],e[2]) for e in c1A)))
# F 가 비거래일인 사건, 여러 F 가 같은 d 로
P("P1(A) F 가 비거래일:",sum(1 for e in evA if e[1].strftime('%Y%m%d') not in iD))
# symbol 대신 issuer_cik 로 묶으면
nr2=nr.copy(); nr2["ik"]=nr2.issuer_cik
FNi=p1_events(nr2,"ik")
P("issuer_cik 로 묶은 (cik,F) N>=2:",sum(1 for v in FNi.values() for F,n in v if n>=2)," symbol 로:",sum(1 for v in FN.values() for F,n in v if n>=2))
# shares>0 price>0 을 뺀 N (N 을 세는 '위 행들' 해석: 정례 제외 포함 여부)
FNall=p1_events(rows.assign(F=rows.filed.map(ymd),Fd=pd.to_datetime(rows.filed).dt.date))
evx,_=greedy(FNall,lambda n:n>=2,"pre"); P("정례 제외를 안 하면 P1(A):",len(evx))
# 모양: N>=3, 금액>=500k 건수(수익 아님)
P("P1(A) 중 N>=3:",sum(1 for e in evA if e[3]>=3))
pd.DataFrame([(s,F.strftime("%Y%m%d"),D[di],n) for s,F,di,n in evA],columns=["symbol","F","d","N"]).to_csv("rv_p1_events_A.csv",index=False)
pd.DataFrame([(s,F.strftime("%Y%m%d"),D[di],n) for s,F,di,n in c1A],columns=["symbol","F","d","N"]).to_csv("rv_c1_events_A.csv",index=False)

# ---------- P2 ----------
P("\n== P2 ==")
ee=pd.read_sql("select cik,accn,form,filed,accepted,items from earnings_events where form='8-K'",kf)
def has202(x,strip=True):
    return "2.02" in [t.strip() if strip else t for t in (x or "").split(",")]
m1=ee["items"].map(has202); m0=ee["items"].map(lambda x:has202(x,False)); m2=ee["items"].fillna("").str.contains("2.02",regex=False)
P("8-K",len(ee),"2.02 (쉼표 분리+공백 제거)",int(m1.sum()),"(공백 제거 없이)",int(m0.sum()),"(부분 문자열)",int(m2.sum()))
ee=ee[m1].copy()
NY=ZoneInfo("America/New_York")
def conv(a):
    t=dt.datetime.strptime(a[:19],"%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc).astimezone(NY)
    return t.strftime("%Y%m%d"),t.strftime("%H:%M:%S")
tmp=ee.accepted.map(conv); ee["a"]=[x[0] for x in tmp]; ee["t"]=[x[1] for x in tmp]
P("accepted 소수초 !=.000:",int((ee.accepted.str[19:]!=".000Z").sum()))
P("a != filed:",int((ee.a!=ee.filed.map(ymd)).sum()), " a>filed:",int((ee.a>ee.filed.map(ymd)).sum())," a<filed:",int((ee.a<ee.filed.map(ymd)).sum()))
e2=ee[ee.a>="20230713"]
P("a>=20230713:",len(e2)," t==16:00:00 정각:",int((e2.t=="16:00:00").sum())," 16:00:00~16:00:59:",int(((e2.t>="16:00:00")&(e2.t<"16:01:00")).sum())," 15:59:xx:",int(((e2.t>="15:59:00")&(e2.t<"16:00:00")).sum()))
P("t 분포: <09:30 %d, 09:30~15:59 %d, >=16:00 %d"%((e2.t<"09:30:00").sum(),((e2.t>="09:30:00")&(e2.t<"16:00:00")).sum(),(e2.t>="16:00:00").sum()))
# 고정 EST(-5) 로 바꾸면 R 이 달라지는 건
def conv5(a):
    t=dt.datetime.strptime(a[:19],"%Y-%m-%dT%H:%M:%S")-dt.timedelta(hours=5); return t.strftime("%Y%m%d"),t.strftime("%H:%M:%S")
# 종목 매핑
ct=pd.read_sql("select cik,ticker from cik_ticker",kf); ct["tk"]=ct.ticker.str.strip().str.upper()
ncik=ct.groupby("tk").cik.nunique()
def mapping(symset):
    mp={}; st=collections.Counter()
    for cik,g in ct.groupby("cik"):
        tk=[t for t in set(g.tk) if t in symset]
        if len(tk)==0: st["no_ticker"]+=1; continue
        if len(tk)>1: st["multi_ticker"]+=1; continue
        if ncik[tk[0]]>1: st["ticker_multi_cik"]+=1; continue
        mp[cik]=tk[0]; st["ok"]+=1
    return mp,st
mpE,stE=mapping(allsym_ever); mpD,stD=mapping(allsym_D); mpG=None
P("매핑(daily_ohlcv 전체 기간에 있는 티커):",dict(stE)); P("매핑(date>=20230713 에 있는 티커):",dict(stD))
P("두 매핑이 다른 cik:",sum(1 for c in set(mpE)|set(mpD) if mpE.get(c)!=mpD.get(c)))
# 티커 표기(.,-) 불일치
P("cik_ticker 티커에 '-' 포함:",int(ct.tk.str.contains("-").sum()),"'.' 포함:",int(ct.tk.str.contains(r"\.").sum())," ohlcv 심볼에 '-':",sum('-' in s for s in allsym_ever),"'.':",sum('.' in s for s in allsym_ever))
P("earnings cik 가 cik_ticker 에 없음(2.02, a>=20230713) 행:",int((~e2.cik.isin(set(ct.cik))).sum()))

def p2_build(mp, order):
    """order: 'spec_literal' = R·R-1 봉 → 중복 제거 → 가드/진입 ; 'guard_first' = 가드·진입 통과 뒤 중복 제거 ; 'dedup_first' = R 만 정해지면 중복 제거(봉 유무 전)"""
    st=collections.Counter(); cand=[]
    for cik,accn,acc,a,t in zip(ee.cik,ee.accn,ee.accepted,ee.a,ee.t):
        s=mp.get(cik)
        if s is None: st["unmapped"]+=1; continue
        if a in iD and t<"16:00:00": ri=iD[a]
        else:
            ri=next_td(a)
            if ri is None: st["R_after_D_end"]+=1; continue
        if a<D[0] and ri==0: st["a_before_D"]+=1  # 2019~2023 공시가 전부 D[0] 으로 몰림
        if a<D[0]: continue
        cand.append((s,ri,acc,accn,a,t))
    st["cand"]=len(cand)
    cand.sort(key=lambda x:(x[1],x[2],x[3]))
    def bars(s,ri):
        if ri<1: return "no_prev_day_in_D"
        si=iS.get(s)
        if si is None: return "no_symbol_in_D"
        if not has[ri,si]: return "no_bar_R"
        if not has[ri-1,si]: return "no_bar_R-1"
        return "ok"
    def ent(s,ri):
        di=ri+1
        if di>=nD: return "d_after_D_end"
        if D[di]<"20231101": return "before_20231101"
        si=iS[s]; ok,why=G(si,di)
        if not ok: return why
        if not has[di,si]: return "no_bar_d"
        return "ok"
    last={}; ev=[]
    for s,ri,acc,accn,a,t in cand:
        Rd=cal(D[ri])
        def dup():
            l=last.get(s); return l is not None and 0<=(Rd-l).days<=45
        if order=="dedup_first":
            if dup(): st["dedup"]+=1; continue
            last[s]=Rd
            b=bars(s,ri)
            if b!="ok": st[b]+=1; continue
            e=ent(s,ri); st[e]+=1
            if e=="ok": ev.append((s,None,ri+1,ri,a,t))
        elif order=="spec_literal":
            b=bars(s,ri)
            if b!="ok": st[b]+=1; continue
            if dup(): st["dedup"]+=1; continue
            last[s]=Rd
            e=ent(s,ri); st[e]+=1
            if e=="ok": ev.append((s,None,ri+1,ri,a,t))
        else:
            b=bars(s,ri)
            if b!="ok": st[b]+=1; continue
            e=ent(s,ri)
            if e!="ok": st[e]+=1; continue
            if dup(): st["dedup"]+=1; continue
            last[s]=Rd; st["ok"]+=1; ev.append((s,None,ri+1,ri,a,t))
    return ev,st
resP2={}
for order in ("spec_literal","guard_first","dedup_first"):
    ev,st=p2_build(mpE,order); resP2[order]=ev; P(order,dict(st)); mstats(ev,"P2 전체(A∪C2) "+order)
ev,st=p2_build(mpD,"spec_literal"); P("spec_literal + 매핑(>=20230713 티커):",len(ev))
evL=resP2["spec_literal"]
P("P2(spec_literal) 종목 수",len(set(e[0] for e in evL)))
# 경계: 연속 R 간격 정확히 45/46일
cc=collections.Counter()
by=collections.defaultdict(list)
for e in evL: by[e[0]].append(cal(D[e[3]]))
# 같은 R 둘 이상(중복 전) · a 비거래일 · 서머타임 경계
# R 결정 변형
R_tz=0; nontd=0; t16=0
for cik,acc,a,t in zip(e2.cik,e2.accepted,e2.a,e2.t):
    if cik not in mpE: continue
    a5,t5=conv5(acc)
    r1=iD[a] if (a in iD and t<"16:00:00") else next_td(a)
    r2=iD[a5] if (a5 in iD and t5<"16:00:00") else next_td(a5)
    R_tz+= r1!=r2
    nontd+= a not in iD
    t16+= (a in iD and t=="16:00:00")
P("매핑된 2.02 행(a>=20230713) 중: 고정 UTC-5 로 바꾸면 R 이 달라지는 행",R_tz," a 가 비거래일",nontd," 16:00:00 정각",t16)
# 반일장(13:00 마감) 날 13:00~16:00 접수
half=["20231124","20240703","20241129","20241224","20250703","20251128","20251224","20261127","20261224"]
P("반일장 추정일의 13:00~15:59 접수(매핑됨):",int(((e2.a.isin(half))&(e2.t>="13:00:00")&(e2.t<"16:00:00")&e2.cik.isin(set(mpE))).sum()))
# 유동성 반분용 값(am[g]) 동률, 가드 창과 '있는 봉 평균' vs 20일 나눗셈 차이
si_=np.array([iS[e[0]] for e in evL]); gi_=np.array([e[3] for e in evL])
x=am[gi_,si_]; P("P2 사건 am 중앙값과 같은 값 수:",int((x==np.median(x)).sum()),"n",len(x),"홀/짝:",len(x)%2)
P("P2 사건 중 20일 창 봉 수 <20:",int((nb[gi_,si_]<20).sum()))
# 가드 ② 를 '합/20' 으로 하면 달라지는 (전 유니버스, 임의의 날)
g=nD-2; c1,c2=guard_at(g); alt=(nb[g]>=15)&((ca[g+1]-ca[g-19])/20>=1e6); P("가드②: 있는 봉 평균 vs 합/20 — %s 에 통과가 갈리는 종목"%D[g],int((c1&(c2!=alt)).sum()))
# volume 0 인 봉이 있는 봉으로 세어지는 건
P("volume=0 봉(D 안, close>0):",int((has&(Vn==0)).sum()))
pd.DataFrame([(s,D[ri],D[di],a,t) for s,_,di,ri,a,t in evL],columns=["symbol","R","d","a","t"]).to_csv("rv_p2_events_spec_literal.csv",index=False)
# SPX
km=con("us_market.db"); spx=set(r[0] for r in km.execute("select date from market_daily where series='SPX' and close>0"))
P("\nSPX rows",len(spx),"D(>=20231031) 중 SPX 없는 날:",[d for d in D[g0:] if d not in spx]," D 전체 중:",[d for d in D if d not in spx][:10], " SPX 에만 있는 날:",sorted(spx-set(D))[:10])

# ---------- 추가 점검 ----------
P("\n== 추가 ==")
# (1) P2: d<20231101 사건이 뒤 사건을 막는가
def p2_variant(block_pre):
    cand=[]
    for cik,accn,acc,a,t in zip(ee.cik,ee.accn,ee.accepted,ee.a,ee.t):
        s=mpE.get(cik)
        if s is None or a<D[0]: continue
        ri=iD[a] if (a in iD and t<"16:00:00") else next_td(a)
        if ri is None or ri<1 or ri+1>=nD: continue
        si=iS[s]
        if not(has[ri,si] and has[ri-1,si]): continue
        cand.append((s,ri,acc))
    cand.sort(key=lambda x:(x[1],x[2])); last={}; n=0
    for s,ri,acc in cand:
        pre=D[ri+1]<"20231101"
        if pre and not block_pre: continue
        Rd=cal(D[ri]); l=last.get(s)
        if l is not None and 0<=(Rd-l).days<=45: continue
        last[s]=Rd
        if pre: continue
        ok,_=G(iS[s],ri+1)
        if ok and has[ri+1,iS[s]]: n+=1
    return n
P("P2 spec_literal: d<20231101 사건도 '받아들인 사건'으로 뒤를 막음:",p2_variant(True)," 막지 않음:",p2_variant(False))
# (2) 감사 표 비교용: 중복 제거 없는 가드 통과 (s,R) 수
seen=set(); n_all=0; seen2=set()
for cik,acc,a,t in zip(ee.cik,ee.accepted,ee.a,ee.t):
    s=mpE.get(cik)
    if s is None or a<D[0]: continue
    ri=iD[a] if (a in iD and t<"16:00:00") else next_td(a)
    if ri is None or ri<20: continue
    si=iS[s]
    if not has[ri,si]: continue
    # 감사식 추정: 판정일 R-1, R>=20231101
    g=ri-1
    if D[ri]>="20231101" and has[g,si] and Cn[g,si]>=5 and nb[g,si]>=15 and am[g,si]>=1e6:
        n_all+=1
        if not(late[si] and D[ri]<fs[si]): seen.add((s,ri))
    if ri+1<nD and D[ri+1]>="20231101" and has[ri-1,si] and has[ri+1,si] and G(si,ri+1)[0]: seen2.add((s,ri))
P("감사식(가드 판정일 R-1, R>=20231101) 가드 통과 행:",n_all," 고유 (s,R):",len(seen),"  SPEC식(판정일 R, d>=20231101) 고유 (s,R), 중복 제거 전:",len(seen2))
# (3) P1 감사 비교: 중복 제거 없이 (s,F) 가드 통과
c_all=c_ge2=0
for s,lst in FN.items():
    if s not in iS: continue
    for F,n in lst:
        if F<dt.date(2023,7,13): continue
        di=next_td(F.strftime("%Y%m%d"))
        if di is None or di<20: continue
        if G(iS[s],di)[0] and has[di,iS[s]]: c_all+=1; c_ge2+= n>=2
P("P1 중복 제거 없이 가드 통과 (s,F), F>=20230713(실제론 d>=%s): 전체 %d, N>=2 %d"%(D[20],c_all,c_ge2))
# (4) 공동 보고(한 accn 에 owner 여럿)로 N>=2 가 된 P1 사건
nrg={s:g for s,g in nr.groupby("sym")}
joint=0; multi_iss=0; same_day=0
for s,F,di,n in evA:
    g=nrg[s]; w=g[(g.Fd>=F-dt.timedelta(days=29))&(g.Fd<=F)]
    if w.accn.nunique()==1: joint+=1
    if w.issuer_cik.nunique()>1: multi_iss+=1
    if w.Fd.nunique()==1: same_day+=1
P("P1(A) %d 중: 30일 창의 행이 전부 한 accn(공동 보고) %d · 창 안 issuer_cik 2개 이상 %d · 창 안 공시일이 하루뿐 %d"%(len(evA),joint,multi_iss,same_day))
ow=nr.groupby("accn").owner_cik.nunique(); P("한 accn 에 owner_cik 2개 이상인 accn:",int((ow>1).sum()),"/",len(ow))
P("P1(A) 사건 symbol 중 issuer_cik 2개 이상(전체 기간):",len(set(e[0] for e in evA)&set(mi[mi>1].index)), " 그 사건 수:",sum(1 for e in evA if e[0] in set(mi[mi>1].index)))
# (5) 청산가 대체 규칙이 걸리는 사건 수(봉 유무만 본다 — 가격·수익은 보지 않는다)
def exit_cases(ev,lab):
    for h in (20,60):
        n=miss=nobar=0
        for e in ev:
            di=e[2]; si=iS[e[0]]
            if di+h>=nD: continue
            n+=1
            if not has[di+h,si]:
                miss+=1
                if not has[di+1:di+h+1,si].any(): nobar+=1
        P("  %s h%d: 사건 %d, 청산일 봉 없음 %d, 진입 뒤 봉이 하나도 없음 %d"%(lab,h,n,miss,nobar))
exit_cases(evA,"P1(A)"); exit_cases(c1A,"C1(A)"); exit_cases(evL,"P2(spec_literal)")
# 비교군에서 청산일 봉 없는 종목 비율(예: 첫 진입일, 중간)
for di in (d0, d0+300, nD-61):
    c1,c2=guard_at(di-1); u=c1&c2&~(late&(D[di]<fs))&has[di]
    P("  비교군 %s: %d 종목, h60 청산일 봉 없음 %d"%(D[di],u.sum(),(u&~has[di+60]).sum()))
# (6) 유동성 반분 동률
for lab,ev in (("P1(A)",evA),("C1(A)",c1A)):
    x=np.array([am[e[2]-1,iS[e[0]]] for e in ev]); P("  %s n=%d (홀수면 중앙값 사건 1건의 소속이 갈림: %s), 중앙값과 같은 값 %d, 중복 값 %d"%(lab,len(x),len(x)%2==1,int((x==np.median(x)).sum()),len(x)-len(set(x))))
# (7) 서머타임 전환일 접수
dst=["20231105","20240310","20241103","20250309","20251102","20260308","20261101"]
P("서머타임 전환일(일요일) 접수(매핑·a>=20230713):",int(e2.a.isin(dst).sum()))
# 같은 (cik, R) 에 2.02 가 둘 이상(중복 제거 전)
P("P2(spec_literal) R 요일 분포:",dict(collections.Counter(cal(D[e[3]]).weekday() for e in evL)))
# (8) D 에서 빠진 날(20260907)의 영향: 그날이 a 인 접수 · F 인 공시
P("a==20260907:",int((e2.a=="20260907").sum())," filed==2026-09-07:",int((nr.filed=="2026-09-07").sum()), " 20260907 요일:",cal("20260907").weekday())
# (9) P1 월별 건수
m=collections.Counter(D[e[2]][:6] for e in evA); P("P1(A) 월별:",dict(sorted(m.items())))
m=collections.Counter(D[e[2]][:6] for e in evL); P("P2 월별:",dict(sorted(m.items())))
# (10) g=D[i(d)-1] 창이 D 처음 밖으로 나가는 경우는 d>=20231101 에서 없음
P("첫 진입일의 g 창 시작 index:",g0-19)
# (11) P1: F 당일 공시 행이 정례뿐이라 '공시된 행이 하나 이상'이 갈리는 (s,F): 정례 제외 전 공시일인데 제외 후엔 아닌 날 중, 창에 비정례 2명 이상
cnt11=0
rg={s:g for s,g in rows.assign(Fd=pd.to_datetime(rows.filed).dt.date).groupby("sym")}
for s,g in rg.items():
    if s not in nrg: continue
    w=nrg[s]; nd=set(w.Fd)
    for F in set(g.Fd)-nd:
        if F<dt.date(2023,10,1): continue
        if len(set(w.owner_cik[(w.Fd>=F-dt.timedelta(days=29))&(w.Fd<=F)]))>=2: cnt11+=1
P("F 당일 행이 전부 정례인데 창 안 비정례 매수자 >=2 인 (s,F), F>=20231001:",cnt11)
