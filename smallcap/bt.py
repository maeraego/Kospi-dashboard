import numpy as np,pandas as pd,re,json,sys
from shares import build
FACT=['PER','PBR','PSR','PCR','POR','YOY','QOQ']
def funds():
    d=pd.read_pickle('fund.pkl'); d=d[(d.ccy=='KRW')&(d.fm=='12')].copy(); V=['c','py','c3','p3','p']; d[V]=d[V].astype(float)
    w=d.drop_duplicates(['code','per','fs','item']).set_index(['code','per','fs','item'])[V].unstack('item')
    w.columns=[f'{i}_{v}' for v,i in w.columns]
    meta=d.sort_values('per').drop_duplicates(['code','per'],keep='last').set_index(['code','per'])[['name','ind']]
    P=sorted(d.per.unique()); ls=lambda p,k: P[P.index(p)-k] if P.index(p)-k>=0 else None
    def G(col,p,fs):
        try: return w[col].xs((p,fs),level=('per','fs'))
        except KeyError: return pd.Series(dtype=float)
    res=[]
    for p in P[1:]:
        y,q=int(p[:4]),int(p[5]); parts={}
        for fs in 'CS':
            o={}
            def single(it,p_):   # (해당 분기 3개월, 전년동기 3개월)
                if p_ is None: return None,None
                yy,qq=int(p_[:4]),int(p_[5]); c,pc=G(it+'_c',p_,fs),G(it+'_p',p_,fs)
                if qq<4:
                    a,b=G(it+'_c3',p_,fs),G(it+'_p3',p_,fs)
                    if qq==1: a,b=a.combine_first(c),b.combine_first(pc)
                    elif it!='cfo':
                        pp=f'{yy}Q{qq-1}'; a=a.combine_first(c.sub(G(it+'_c',pp,fs))); b=b.combine_first(pc.sub(G(it+'_p',pp,fs)))
                    return a,b
                t=f'{yy}Q3'; return c.sub(G(it+'_c',t,fs)),G(it+'_py',p_,fs).sub(G(it+'_p',t,fs))
            for it in('rev','op','ni','nio','cfo'):
                c=G(it+'_c',p,fs)
                if q==4: o[it]=c
                else: o[it]=G(it+'_c',f'{y-1}Q4',fs).add(c).sub(G(it+'_p',p,fs))
                if it in('rev','op'):
                    a,b=single(it,p); o[it+'_q'],o[it+'_y']=a,b
                    l,_=single(it,ls(p,1)); o[it+'_l']=l if l is not None else pd.Series(dtype=float)
            o['eq']=G('eqo_c',p,fs).combine_first(G('eq_c',p,fs)); o['cap']=G('cap_c',p,fs)
            parts[fs]=pd.DataFrame(o)
        C,S=parts['C'],parts['S']; C=C[C.rev.notna()&C.op.notna()]
        x=pd.concat([C.assign(fs='C'),S[~S.index.isin(C.index)].assign(fs='S')]); x['earn']=x.nio.combine_first(x.ni) if 'nio' in x else x.ni
        x['per']=p; x.index.name='code'; res.append(x.reset_index())
    f=pd.concat(res).merge(meta.reset_index(),on=['code','per'],how='left'); return f
def tdate(p):
    y,q=int(p[:4]),int(p[5]); return pd.Timestamp({1:f'{y}-05-17',2:f'{y}-08-17',3:f'{y}-11-17',4:f'{y+1}-04-02'}[q])
FIN=re.compile('은행|보험|신탁|저축|증권|여신|금융 지원|신용'); SP=re.compile('스팩|기업인수목적|리츠|부동산투자')
def prep():
    px=pd.read_pickle('px.pkl'); C=px.pivot(index='date',columns='code',values='close'); Vv=px.pivot(index='date',columns='code',values='vol')
    R=C.pct_change(fill_method=None); age=C.notna().cumsum(); fake=(R>.31)&(age>6); adj=(1+R).where(fake,1.).fillna(1.)
    CL=C/adj.cumprod()   # 거래제한폭 초과 상승(병합 미반영·재상장)은 0% 처리
    f=funds(); sh=pd.read_pickle('shares.pkl')[['code','per','A','N']]; f=f.merge(sh,on=['code','per'],how='left')
    tv=(C*Vv).rolling(20,min_periods=10).median(); Cf=CL.ffill(); snaps=[]
    for p,g in f.groupby('per'):
        t=tdate(p); ds=C.index[C.index>=t]
        if p<'2016Q1' or not len(ds): continue
        D=ds[0]; D0=C.index[C.index<D][-1]; g=g.set_index('code'); g=g[g.index.isin(C.columns)].copy()
        g['date']=D; g['px']=C.loc[D0].reindex(g.index); g['live']=C.loc[D].reindex(g.index).notna()&(Vv.loc[D].reindex(g.index)>0)&(Vv.loc[D0].reindex(g.index)>0)
        g['tv']=tv.loc[D0].reindex(g.index)*g.A/g.N; g['mc']=g.px*g.A; snaps.append(g.reset_index())
    u=pd.concat(snaps); u['excl']=u.ind.fillna('').str.contains(FIN)|u.name.fillna('').str.contains(SP)|u.code.str.startswith('9')|~u.code.str.endswith('0')
    return CL,Cf,u
def score(u,frac=.2,lo=0.,w=None,mintv=0,noimp=False,mg='mg',split=False):
    """하위 20%를 먼저 정하고 → 관리종목 제외 → 항목별 순위(1위=가장 좋음)의 가중합. 총점이 낮을수록 좋다."""
    out=[]; F=FACT if not split else FACT[:5]+['YOY_op','YOY_rev','QOQ_op','QOQ_rev']; w=np.array(w if w is not None else [1]*len(F),float)
    for D,g in u.groupby('date'):
        g=g[g.live&~g.excl&g.mc.notna()&g.rev.notna()&g.op.notna()].copy()
        r=g.mc.rank(pct=True); g=g[(r<=lo+frac)&(r>lo)]; g['n0']=len(g)
        if mg: g=g[~g[mg].astype(bool)]
        g=g[g.tv.fillna(0)>=mintv].copy()
        if noimp: g=g[(g['eq']>=g['cap'].fillna(0)*.5)&(g.earn>0)&(g.rev>5e9)].copy()
        for k,c in zip(FACT[:5],('earn','eq','rev','cfo','op')): g[k]=g[c]/g.mc   # 역수(수익률) → 적자는 자동으로 뒤 순위
        gr=lambda a,b:((a-b)/b.abs().replace(0,np.nan)).clip(-10,10)
        rk=lambda s:s.rank(ascending=False,method='average',na_option='bottom')
        for k,b in(('YOY','y'),('QOQ','l')):
            g[k+'_op'],g[k+'_rev']=gr(g.op_q,g['op_'+b]),gr(g.rev_q,g['rev_'+b]); g[k]=-(rk(g[k+'_op'])+rk(g[k+'_rev']))/2
        R=pd.DataFrame({k:rk(g[k]) for k in F})
        for k in F: g['r_'+k]=R[k]
        g['total']=R.values@(w/w.sum()); out.append(g.sort_values('total'))
    return out
def run(C,Cf,sel,n=20,cb=.003,cs=.005,pickf=None):
    """매 분기 동일가중 재조정. sel: 날짜별 정렬 DataFrame. 상장폐지는 마지막 거래가로 현금화"""
    idx=C.index; dates=[g.date.iloc[0] for g in sel]; nav=1.; out={}; held=pd.Series(dtype=float); turn=[]; log=[]
    for i,g in enumerate(sel):
        D=dates[i]; E=dates[i+1] if i+1<len(sel) else idx[-1]; codes=list((pickf(g) if pickf else g.head(n)).code)
        tgt=pd.Series(1/len(codes),index=codes); a=pd.concat([held,tgt],axis=1).fillna(0).values; dlt=a[:,1]-a[:,0]
        nav*=1-(dlt[dlt>0].sum()*cb-dlt[dlt<0].sum()*cs); turn.append(-dlt[dlt<0].sum())
        P=Cf.loc[D:E,codes]; rel=P/P.iloc[0]; path=nav*rel.mean(axis=1)
        for d_,v in path.iloc[0 if i==0 else 1:].items(): out[d_]=v
        if i>0: out[D]=out[D]*(1-0) # D 종가 평가 후 비용은 다음 날부터 반영
        e=rel.iloc[-1]; held=e/e.sum(); nav=path.iloc[-1]
        log.append((D,E,codes,e-1))
    return pd.Series(out).sort_index(),np.array(turn),log
