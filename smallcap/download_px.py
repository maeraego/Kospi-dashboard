import json,ast,time,requests,pandas as pd,sys
from concurrent.futures import ThreadPoolExecutor
t=json.load(open('../../breadth_universe.json'))['tickers']
C=sorted(k for k,v in t.items() if k.endswith('0') and not (v.get('delisted') and v['delisted']<'2016-01-01'))
S=requests.Session(); S.mount('https://',requests.adapters.HTTPAdapter(pool_maxsize=8))
def g(c):
    for k in range(4):
        try:
            r=S.get('https://api.finance.naver.com/siseJson.naver',params=dict(symbol=c,requestType=1,startTime='20150101',endTime='20261222',timeframe='day'),timeout=30)
            rows=ast.literal_eval(r.text.strip())[1:]
            return [(c,x[0],x[1],x[4],x[5]) for x in rows]
        except Exception as e: err=e; time.sleep(1+k)
    print('FAIL',c,type(err).__name__,flush=True); return []
t0=time.time(); out=[]
with ThreadPoolExecutor(8) as ex:
    for i,r in enumerate(ex.map(g,C)):
        out+=r
        if i%500==0: print(i,len(C),round(time.time()-t0),flush=True)
d=pd.DataFrame(out,columns=['code','date','open','close','vol']); d['date']=pd.to_datetime(d.date)
for c in ('open','close','vol'): d[c]=pd.to_numeric(d[c])
d.to_pickle('px.pkl'); print('DONE',d.shape,d.code.nunique(),round(time.time()-t0))
