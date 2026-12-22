from bt import *
import json
def flags(u):
    T=json.load(open('../../breadth_universe.json'))['tickers']
    d=pd.read_pickle('fund.pkl'); d=d[(d.ccy=='KRW')&(d.fm=='12')&d.per.str.endswith('Q4')]
    d=d.sort_values('fs').drop_duplicates(['code','per','item'],keep='last')   # 별도(S) 우선
    A=d.pivot(index=['code','per'],columns='item',values='c').astype(float)
    def an(it,y): 
        try:return A[it].xs(f'{y}Q4',level='per')
        except KeyError:return pd.Series(dtype=float)
    out=[]
    for p,g in u.groupby('per'):
        g=g.copy(); D=g.date.iloc[0]; fy=int(p[:4]) if p.endswith('4') else int(p[:4])-1; c=g.code; kq=c.map(lambda x:T.get(x,{}).get('market'))=='KOSDAQ'
        m=lambda it,y:c.map(an(it,y))
        rev=m('rev',fy); f={}
        f['잠식']=(g['eq']<g['cap']*.5)|(m('eq',fy)<m('cap',fy)*.5)
        f['매출']=rev<np.where(kq,3e9,5e9)
        f['4년적자']=kq&(D<pd.Timestamp('2022-12-01'))&np.logical_and.reduce([(m('op',fy-k)<0).values for k in range(4)])
        L=sum(((m('ni',fy-k)<0)&(-m('ni',fy-k)>.5*m('eq',fy-k).clip(lower=0))).astype(int) for k in range(3)); f['대손실']=kq&(L>=2)
        f['자기자본']=kq&(g['eq']<1e9)
        a,b=(50,40) if D<pd.Timestamp('2026-01-01') else (200,150) if D<pd.Timestamp('2026-07-01') else (300,200)
        f['시총']=g.mc<np.where(kq,b,a)*1e8; f['동전주']=(D>=pd.Timestamp('2026-07-01'))&(g.px<1000)
        for k,v in f.items(): g['m_'+k]=np.asarray(v)
        g['mg']=np.logical_or.reduce([np.asarray(v) for v in f.values()]); out.append(g)
    return pd.concat(out)
if __name__=='__main__':
    u=flags(pd.read_pickle('u.pkl'))
    l=pd.read_csv('../../lowpbr/lowpbr_all_20261204.csv',dtype=str,encoding='utf-8-sig').set_index('code'); real=l.state.fillna('').str.contains('관리')
    x=u[(u.per=='2026Q3')&~u.excl&u.live&u.code.isin(l.index)]; r=x.code.map(real).astype(bool); print('실제',r.sum(),'재현',x.mg.sum(),'둘다',(x.mg&r).sum())
    x['real']=r; x['q']=x.mc.rank(pct=True)<=.2; y=x[x.q]; print('하위20%내 실제',y.real.sum(),'재현',y.mg.sum(),'둘다',(y.mg&y.real).sum())
    print(y[y.real&~y.mg][['code','name','px','mc','rev','eq']].head(12)); print(x.groupby('real')[[c for c in x if c.startswith('m_')]].sum())
    print(u[~u.excl&u.live].groupby('date').mg.mean().round(3).iloc[::4])
    # 가장 최근 분기는 실제 지정 명단(2026-12-04)도 함께 제외. 과거 분기는 요건 재현만 가능(KRX 이력 접근 불가)
    k=u.per==u.per.max(); u['mg0']=u.mg; u.loc[k,'mg']=u.mg[k]|u.code[k].map(real).fillna(False).astype(bool); u.to_pickle('um.pkl')
