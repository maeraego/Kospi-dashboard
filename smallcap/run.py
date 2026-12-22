# -*- coding: utf-8 -*-
"""소형 저평가 20종목 백테스트 (시총 하위 20%, PER·PBR·PSR·PCR·POR·YoY·QoQ 점수, 분기 교체)
    python smallcap/run.py --download   # DART 재무(약 2.5시간, 이어받기 가능) + 네이버 주가 수집 후 계산
    python smallcap/run.py              # 받아 둔 자료로 계산만 → smallcap_value.html
중간 자료는 smallcap/data/ (gitignore)."""
import os,subprocess,sys
H=os.path.dirname(os.path.abspath(__file__)); W=os.path.join(H,'data'); os.makedirs(os.path.join(W,'dart'),exist_ok=True)
S=(['download_dart.py','download_px.py'] if '--download' in sys.argv else [])+['parse.py','shares.py','prep.py','mgmt.py','analyze.py','page.py']
for s in S:
    print('==',s,flush=True); subprocess.run([sys.executable,'-W','ignore',os.path.join(H,s)],cwd=W,check=True,env={**os.environ,'PYTHONIOENCODING':'utf-8','PYTHONUTF8':'1'})
