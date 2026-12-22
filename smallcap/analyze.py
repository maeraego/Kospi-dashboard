from bt import *
import bt,requests,ast
from concurrent.futures import ProcessPoolExecutor
REPO='../../'
def nav_px(sym):
    r=requests.get('https://api.finance.naver.com/siseJson.naver',params=dict(symbol=sym,requestType=1,startTime='20160101',endTime='20261222',timeframe='day'),timeout=30)
    x=ast.literal_eval(r.text.strip())[1:]; return pd.Series({pd.Timestamp(a[0]):float(a[4]) for a in x})
rfm=pd.read_parquet(REPO+'ecos_monthly.parquet')['CD91']; rfm.index=rfm.index+pd.offsets.MonthEnd(0)
def mon(nav):
    m=nav.groupby(nav.index+pd.offsets.MonthEnd(0)).last(); r=m.pct_change(); r.iloc[0]=m.iloc[0]/nav.iloc[0]-1; return r
def met(nav,b,turn=None):
    r=mon(nav); rb=mon(b); rf=(rfm.shift(1).reindex(r.index).ffill()/1200); yrs=(nav.index[-1]-nav.index[0]).days/365.25
    cg=lambda s:(s.iloc[-1]/s.iloc[0])**(365.25/(s.index[-1]-s.index[0]).days)-1
    ex=r-rf; vol=r.std()*12**.5; dn=((np.minimum(ex,0)**2).mean()*12)**.5; dd=nav/nav.cummax()-1; act=r-rb
    cov=np.cov(ex,rb-rf); beta=cov[0,1]/cov[1,1]; u=0;L=0
    pk=nav.index[0]
    for d,v in dd.items():
        if v>=-1e-12: pk=d
        else: L=max(L,(d-pk).days)
    roll=(nav/nav.shift(245)-b/b.shift(245)).dropna(); half=pd.Timestamp('2021-09-01'); te=act.std()*12**.5
    return dict(cagr=cg(nav),vol=vol,sharpe=ex.mean()*12/vol,sortino=ex.mean()*12/dn,mdd=dd.min(),calmar=cg(nav)/-dd.min(),uw=L/30.4,ex=cg(nav)-cg(b),ir=act.mean()*12/te if te else None,t=act.mean()/act.std()*len(act)**.5 if te else None,beta=beta,alpha=(ex.mean()-beta*(rb-rf).mean())*12,winm=(act>0).mean(),winy=(roll>0).mean(),turn=float(np.mean(turn[1:])*4) if turn is not None else None,p1=cg(nav[:half]),p2=cg(nav[half:]),ex1=cg(nav[:half])-cg(b[:half]),ex2=cg(nav[half:])-cg(b[half:]),mult=nav.iloc[-1]/nav.iloc[0])
if __name__=='__main__':
    u=pd.read_pickle('um.pkl'); C=pd.read_pickle('C.pkl'); Cf=C.ffill()
    ks,kq,k2=nav_px('KOSPI'),nav_px('KOSDAQ'),nav_px('069500')
    base=score(u); nav,turn,log=run(C,Cf,base); ix=nav.index; B={k:(v.reindex(ix).ffill()/v.reindex(ix).ffill().iloc[0]) for k,v in(('코스피',ks),('코스닥',kq),('KODEX 200',k2))}
    un,ut,_=run(C,Cf,base,n=10**6); R={}; N={}
    def add(k,nv,t=None): nv=nv.reindex(ix).ffill(); N[k]=nv; R[k]=met(nv,B['코스피'],t)
    for k,v in B.items(): add(k,v)
    add('하위20% 전체 균등',un,ut); add('전략 (순위 합산)',nav,turn)
    w=score(u,w=[7,6,5,4,3,2,1]); a=run(C,Cf,w); add('1번부터 가중 7→1',a[0],a[1])
    for n in(10,30,50): a=run(C,Cf,base,n=n); add(f'{n}종목',a[0],a[1])
    a=run(C,Cf,base,cb=0,cs=0); add('비용 0',a[0],a[1])
    a=run(C,Cf,base,cb=.01,cs=.012); add('비용 편도 1%대',a[0],a[1])
    for m in(3e7,1e8,3e8): a=run(C,Cf,score(u,mintv=m)); add(f'거래대금 {m/1e8:g}억↑',a[0],a[1])
    a=run(C,Cf,score(u,noimp=True)); add('흑자·비잠식·매출50억↑',a[0],a[1])
    for lo in(.2,.4,.6,.8): a=run(C,Cf,score(u,lo=lo)); add(f'시총 {int(lo*100)}~{int(lo*100+20)}% 구간',a[0],a[1])
    a=run(C,Cf,score(u,split=True)); add('증가율 4개로 분리',a[0],a[1])
    a=run(C,Cf,score(u,mg=None)); add('관리종목 포함 (이전)',a[0],a[1])
    u['mgf']=u[[c for c in u if c.startswith('m_') and c not in('m_시총','m_동전주')]].any(axis=1); a=run(C,Cf,score(u,mg='mgf')); add('재무요건만 제외',a[0],a[1])
    print('제외 비율',[f"{g.date.iloc[0]:%y%m}:{1-len(g)/g.n0.iloc[0]:.0%}" for g in base][::3])
    for q in range(5): a=run(C,Cf,base,pickf=lambda g,q=q:g.iloc[int(len(g)*q/5):int(len(g)*(q+1)/5)]); add(f'점수 {q+1}분위',a[0],a[1])
    # 체결 지연: 같은 종목을 5·20거래일 뒤에
    for dl in(5,20):
        s2=[]
        for g in base:
            j=C.index.get_loc(g.date.iloc[0])+dl
            if j<len(C.index)-1: s2.append(g.assign(date=C.index[j]))
        a=run(C,Cf,s2); add(f'{dl}거래일 늦게 체결',a[0].reindex(ix).ffill().fillna(1),a[1])
    # 무작위 20종목 대비
    rng=np.random.default_rng(0); q=[]
    for g in base:
        q.append(None)
    ret=[ (Cf.loc[(base[i+1].date.iloc[0] if i+1<len(base) else ix[-1])].reindex(g.code)/Cf.loc[g.date.iloc[0]].reindex(g.code)-1).values for i,g in enumerate(base)]
    yrs=(ix[-1]-ix[0]).days/365.25; sim=np.ones(3000)
    for r in ret:
        for k in range(3000): sim[k]*=1+r[rng.choice(len(r),20,replace=False)].mean()
    simc=sim**(1/yrs)-1; g0=R['비용 0']['cagr']; print('random20 cagr pct',np.percentile(simc,[5,50,95,99]),'p',(simc>=g0).mean())
    T=pd.DataFrame(R).T; pd.set_option('display.width',260); print(T[['cagr','vol','sharpe','sortino','mdd','calmar','uw','ex','t','beta','winy','turn','ex1','ex2','mult']].astype(float).round(3).to_string())
    yr=lambda s:(s.groupby(s.index.year).last()/s.groupby(s.index.year).last().shift().fillna(1)-1).round(4); print(pd.DataFrame({k:yr(N[k]) for k in('전략 (순위 합산)','코스피','코스닥','하위20% 전체 균등')}))
    pk=pd.concat([g.head(20) for g in base]); print('mc억 median',pk.mc.median()/1e8,'tv억',pk.tv.describe(percentiles=[.1,.25,.5])/1e8,'univ n',[len(g) for g in base][::6]); dl={k for k in C if C[k].last_valid_index()<ix[-1]-pd.Timedelta(days=10)}; print('picks later delisted',pk.code.isin(dl).sum(),'unique',pk[pk.code.isin(dl)].code.nunique(),'/',pk.code.nunique())
    print(ix[0],ix[-1]); print(base[-1].head(20)[['code','name']].values.tolist())
    pd.to_pickle(dict(N=N,R=R,base=base,log=log,sim=simc,g0=g0),'res.pkl')
