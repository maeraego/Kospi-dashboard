import pandas as pd,numpy as np,json,os
S=os.getcwd(); H0=os.path.dirname(os.path.abspath(__file__)); d=pd.read_pickle(os.path.join(S,'res.pkl')); N,R=d['N'],d['R']
main=['전략 (동일가중)','코스피','KODEX 200','하위20% 전체 균등']
sel=['전략 (동일가중)','순위가중 7→1','10종목','30종목','50종목','비용 0','비용 편도 1%대','거래대금 1억↑','거래대금 3억↑','흑자·비잠식·매출50억↑','시총 20~40% 구간','5거래일 늦게 체결','20거래일 늦게 체결']
ix=N[main[0]].index; wk=pd.Series(ix,ix).groupby(ix.to_period('W')).last().values
dd=lambda s:s/s.cummax()-1
out={'dates':[str(x)[:10] for x in wk],'S':{},'sel':sel,'bench':['코스피','KODEX 200','하위20% 전체 균등','코스닥'],'R':{}}
for k in sel+out['bench']:
    s=N[k]; y=s.groupby(s.index.year).last(); y=(y/y.shift().fillna(s.iloc[0])-1).round(4)
    out['S'][k]={'v':s.loc[wk].round(4).tolist(),'dd':dd(s).loc[wk].round(4).tolist(),'y':y.tolist()}
out['years']=[int(x) for x in y.index]
out['R']={k:{a:(None if b is None or not np.isfinite(b) else round(float(b),4)) for a,b in r.items()} for k,r in R.items()}
out['p']=round(float((d['sim']>=d['g0']).mean()),2); b=d['base'][-1].head(20); fl=pd.read_csv('../../lowpbr/lowpbr_all_20261204.csv',dtype=str,encoding='utf-8-sig').set_index('code')['제외사유'].fillna(''); per=lambda a,c:None if c<=0 else round(a/c,1)
out['now']=[dict(w=int('관리' in fl.get(r.code,'')),n=r['name'],c=r.code,mc=round(r.mc/1e8),tv=round(r.tv/1e8,2),per=per(r.mc,r.earn),pbr=round(r.mc/r['eq'],2),psr=round(r.mc/r.rev,2),pcr=per(r.mc,r.cfo),por=per(r.mc,r.op)) for _,r in b.iterrows()]
json.dump(out,open(os.path.join(S,'page.json'),'w'),ensure_ascii=False)
h=open(os.path.join(H0,'template.html')).read().replace('/*DATA*/null',json.dumps(out,ensure_ascii=False).replace('</','<\\/'))
open(os.path.join(H0,'smallcap_value.html'),'w').write(h); print(len(h)); r=out['R'][main[0]]; print(r); print(out['R']['코스피']); print(out['now'][:4])
