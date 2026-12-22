# DART 일괄파일 -> 종목·분기별 계정. 연결 우선, 없으면 별도(신호 계산 때 선택)
import zipfile,glob,re,sys,os,pickle
import pandas as pd
from concurrent.futures import ProcessPoolExecutor
def num(s):
    s=s.replace(',','').strip()
    try: return float(s)
    except ValueError: return None
REV=re.compile(r'^(매출액|매출|수익\(매출액\)|영업수익|매출및지분법손익|매출액\(영업수익\)|영업수익\(매출액\))$')
OP=re.compile(r'^영업이익(\(손실\))?$|^영업손실$|^영업손익$|^영업\(손실\)이익$')
NI=re.compile(r'^(당기|분기|반기)?순(이익|손익)(\(손실\))?$|^(당기|분기|반기)순손실$')
CAP=re.compile(r'^(보통주)?자본금$')
def item(kind,code,name):
    c=code.split('_',1)[-1] if not code.startswith('entity') else ''
    n=re.sub(r'\s|^[IVXⅠ-Ⅹ\d]+\.','',name)
    if kind=='PL':
        if c=='Revenue' or REV.match(n): return 'rev',0 if c=='Revenue' else 1
        if c=='OperatingIncomeLoss' or OP.match(n): return 'op',0 if c=='OperatingIncomeLoss' else 1
        if c=='ProfitLossAttributableToOwnersOfParent': return 'nio',0
        if c=='ProfitLoss' or NI.match(n): return 'ni',0 if c=='ProfitLoss' else 1
        if c=='BasicEarningsLossPerShare': return 'eps',0
        if c=='BasicEarningsLossPerShareFromContinuingOperations': return 'eps',1
    elif kind=='BS':
        if c=='EquityAttributableToOwnersOfParent': return 'eqo',0
        if c=='Equity' or n=='자본총계': return 'eq',0 if c=='Equity' else 1
        if c=='Assets' : return 'assets',0
        if n in('자본금',): return 'cap',0 if c!='ContributedEquity' else 1
        if c=='IssuedCapital': return 'cap',1
        if CAP.match(n): return 'capc',0
        if c=='SharePremium' or n in('주식발행초과금','자본잉여금'): return 'prem',0
    else:
        if c=='CashFlowsFromUsedInOperatingActivities' or re.match(r'^영업활동(으로인한)?(순)?현금흐름',n): return 'cfo',0 if c.startswith('CashFlowsFromUsedInOperating') else 1
    return None
def one(f):
    b=os.path.basename(f); y,q,kind=b.split('_')[:3]; per=f'{y}Q{q[0]}'; out={}
    z=zipfile.ZipFile(f)
    for i in z.infolist():
        n=i.filename if i.flag_bits&0x800 else i.filename.encode('cp437').decode('cp949')
        fs='C' if '연결' in n else 'S'
        L=z.read(i).decode('cp949','replace').splitlines(); H=L[0].split('\t'); ix={}
        for j,h in enumerate(H):
            h=h.strip()
            if not h or j<12: continue
            k=None
            if h.startswith('당기'): k='c3' if '3개월' in h else 'c'
            elif h.startswith('전기') and ('분기' in h or '반기' in h) and not (kind=='BS'): k='p3' if '3개월' in h else 'p'
            elif h.startswith('전기'): k='py'
            if k and k not in ix: ix[k]=j
        for l in L[1:]:
            r=l.split('\t')
            if len(r)<13: continue
            it=item(kind,r[10],r[11])
            if not it: continue
            v={k:num(r[j]) for k,j in ix.items() if j<len(r)}
            if all(x is None for x in v.values()): continue
            key=(r[1].strip('[]'),per,fs,it[0]); old=out.get(key)
            if old is None or it[1]<old[0]: out[key]=(it[1],r[7],r[9],r[2],r[4],r[6],v)
    return [dict(code=k[0],per=k[1],fs=k[2],item=k[3],end=v[1],ccy=v[2],name=v[3],ind=v[4],fm=v[5],**v[6]) for k,v in out.items()]
if __name__=='__main__':
    os.makedirs('pp',exist_ok=True)
    fs=[f for f in sorted(glob.glob('dart/*.zip')) if not os.path.exists('pp/'+os.path.basename(f)+'.pkl')]
    with ProcessPoolExecutor(4) as ex:
        for f,r in zip(fs,ex.map(one,fs)): pd.DataFrame(r).to_pickle('pp/'+os.path.basename(f)+'.pkl')
    d=pd.concat([pd.read_pickle(p) for p in sorted(glob.glob('pp/*.pkl'))]); d.to_pickle('fund.pkl')
    print(d.groupby(['per','fs','item']).code.nunique().unstack())
