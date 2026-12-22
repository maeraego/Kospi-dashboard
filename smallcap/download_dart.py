import re,os,time,zipfile,requests
from concurrent.futures import ThreadPoolExecutor
B='https://opendart.fss.or.kr'; M=B+'/disclosureinfo/fnltt/dwld'
H={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36','Referer':M+'/main.do'}
names=sorted(set(re.findall(r'20\d\d_[1-4]Q_(?:BS|PL|CF)_\d+\.zip',(lambda s:(s.headers.update(H),s.get(M+'/main.do',timeout=30),s.post(M+'/list.do',timeout=60))[2].text)(requests.Session()))),key=lambda f:({'PL':0,'BS':0,'CF':1}[f.split('_')[2]],f))
def get(f):
    p='dart/'+f
    for k in range(4):
        try:
            s=requests.Session(); s.headers.update(H); s.get(M+'/main.do',timeout=30); s.post(M+'/list.do',timeout=60)
            t=time.time()
            with s.get(B+'/cmm/downloadFnlttZip.do',params={'fl_nm':f},stream=True,timeout=120) as r:
                with open(p+'.part','wb') as o:
                    for c in r.iter_content(65536): o.write(c)
            zipfile.ZipFile(p+'.part').testzip(); os.rename(p+'.part',p)
            print(f,os.path.getsize(p),round(time.time()-t),'s',flush=True); return
        except Exception as e: print('retry',f,k,type(e).__name__,flush=True); time.sleep(10*(k+1))
    print('FAIL',f,flush=True)
with ThreadPoolExecutor(3) as ex: list(ex.map(get,[f for f in names if not os.path.exists('dart/'+f)]))
print('DONE',flush=True)
