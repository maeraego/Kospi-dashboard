import numpy as np,pandas as pd
def build(verbose=True):
    d=pd.read_pickle('fund.pkl'); d[['c','py','c3','p3','p']]=d[['c','py','c3','p3','p']].astype(float); d=d[(d.ccy=='KRW')&(d.fm=='12')]
    # 자본금은 별도/연결 동일 → 별도 우선, 연결 보조
    def piv(item,col):
        x=d[d['item']==item]; a=x[x.fs=='S'].drop_duplicates(['code','per']).set_index(['code','per'])[col]; b=x[x.fs=='C'].drop_duplicates(['code','per']).set_index(['code','per'])[col]
        return a,b
    def pick(a,b): return a.combine_first(b)
    K=pick(*piv('cap','c')).replace(0,np.nan); PR=pick(*piv('prem','c')); EQ=pick(*piv('eq','c'))
    def nw(fs,col):
        x=d[d.fs==fs]; e=x[x['item']=='eps'].drop_duplicates(['code','per']).set_index(['code','per'])[col]
        n=x[x['item']=='ni'].drop_duplicates(['code','per']).set_index(['code','per'])[col]
        no=x[x['item']=='nio'].drop_duplicates(['code','per']).set_index(['code','per'])[col]
        n=no.combine_first(n) if fs=='C' else n
        r=(n/e).replace([np.inf,-np.inf],np.nan); return r.where((r>1e4)&(e.abs()>=5))
    Nc=nw('S','c').combine_first(nw('C','c')); Np=nw('S','p').combine_first(nw('C','p')); Npy=nw('S','py').combine_first(nw('C','py'))
    df=pd.DataFrame({'K':K,'PR':PR,'EQ':EQ,'Nc':Nc,'Np':Np,'Npy':Npy}).reset_index().sort_values(['code','per'])
    px=pd.read_pickle('px.pkl').sort_values(['code','date']); lastd=px.groupby('code').date.max(); px['r']=px.groupby('code').close.pct_change(fill_method=None); px['k']=px.groupby('code').cumcount()
    JP={c:list(zip(g.date,1+g.r)) for c,g in px[(px.r>.31)&(px.k>5)].groupby('code')}
    df=df[df.K.notna()]; pars=np.array([100,200,500,1000,2500,5000.]); out=[]
    for c,g in df.groupby('code'):
        g=g.copy(); lk=np.log(g.K); md=lk.rolling(5,center=True,min_periods=1).median(); g['K']=g.K.where((lk-md).abs()<np.log(5)).ffill().bfill()
        raw=np.log(g.K/g.Nc)
        lp=raw.rolling(5,center=True,min_periods=1).median().ffill().bfill()
        if lp.isna().all(): continue
        # 액면 변화는 연속 2회 이상 관측될 때만: 개별 스냅 -> 다수결
        snap=[pars[np.argmin(abs(np.log(pars)-v))] for v in lp]
        g['par']=snap; g['N']=g.K/g.par
        off=abs(lp-np.log(g.par)); g['fit']=off.values
        N=g.N.values.copy(); bad=(off>0.40).values   # 무액면·이익소각 등: EPS 기반으로 대체
        nn=np.exp(np.log(g.Nc).rolling(3,center=True,min_periods=1).median().ffill().bfill()).values
        n5=np.exp(np.log(g.Nc).rolling(5,center=True,min_periods=2).median()).values
        bad=bad|(np.isfinite(n5)&(abs(np.log(N/n5))>.35)&(abs(np.log(nn/n5))<.35)); N[bad]=nn[bad]; g['N']=N; g['bad']=bad
        F=np.ones(len(g)); per=g.per.values; ix={p:i for i,p in enumerate(per)}
        Np_=g.Np.where(~g.per.str.endswith('Q4'),g.Npy).values; Nc_=g.Nc.values; KK=g.K.values
        pc=(g.K+g.PR.fillna(0)).values
        for i in range(1,len(g)):
            r=N[i]/N[i-1]
            if abs(np.log(r))<0.045: continue
            parch=g.par.values[i]!=g.par.values[i-1] and not(bad[i] or bad[i-1])
            if parch: F[i]=r if abs(np.log(KK[i]/KK[i-1]))<.045 else g.par.values[i-1]/g.par.values[i]*(1 if KK[i]>KK[i-1] else KK[i]/KK[i-1]); continue
            # 소급 EPS 증거: i 이후 4분기 안에 전년동기(사건 이전) 주식수가 r배로 재작성됐나
            ev=[]
            for j in range(i,min(i+4,len(g))):
                p=f'{int(per[j][:4])-1}{per[j][4:]}'
                if p in ix and ix[p]<i and np.isfinite(Np_[j]) and np.isfinite(Nc_[ix[p]]): ev.append(np.log(Np_[j]/Nc_[ix[p]]))
            if ev:
                m=np.median(ev); F[i]=r if abs(m-np.log(r))<abs(m) else 1.0
            else: F[i]=r if r<1 or (pc[i]<pc[i-1]*1.02) else 1.0
        qe=[pd.Period(p,'Q').end_time.normalize() for p in per]; ld=lastd.get(c)
        for i in range(1,len(g)):
            if F[i]==1: continue
            if ld is not None and ld<qe[i-1]: F[i]=1.; continue      # 거래 종료 후 사건
            for dt,J in JP.get(c,[]):                                # 수정주가에 반영 안 된 병합
                if F[i]<.7 and -400<(dt-qe[i]).days<300 and abs(np.log(J*F[i]))<.9: F[i]=min(F[i]*J,1.5); break
        g['F']=F; cf=np.cumprod(F); g['A']=N*cf[-1]/cf; out.append(g)
    s=pd.concat(out)
    l=pd.read_csv('../../lowpbr/lowpbr_all_20261204.csv',dtype=str,encoding='utf-8-sig').set_index('code').listCount.astype(float)
    last=s.groupby('code').tail(1).set_index('code'); last=last[last.per>='2026Q2']; r=(last.A/l.reindex(last.index)).dropna(); r=r[(r>1.8)|(r<.55)]
    s['A']=s.A/s.code.map(r).fillna(1.)   # 마지막 보고서 이후의 병합·감자(수정주가엔 이미 반영)
    if verbose:
        l=pd.read_csv('../../lowpbr/lowpbr_all_20261204.csv',dtype=str,encoding='utf-8-sig').set_index('code').listCount.astype(float)
        last=s.groupby('code').tail(1).set_index('code'); last=last[last.per>='2025Q3']; e=np.log(last.A/l.reindex(last.index)).dropna()
        print('현재 대조',len(e),{q:round((e.abs()<q).mean(),3) for q in(.05,.1,.2,.3,.5)}); print(e[e.abs()>.5].describe())
        print('events',(s.F!=1).sum(),'bad',s.bad.mean())
        print(s[s.code=='005930'][['per','K','par','N','F','A']].iloc[[0,5,8,9,10,11,-1]])
    return s
if __name__=='__main__':
    s=build(); s.to_pickle('shares.pkl')
