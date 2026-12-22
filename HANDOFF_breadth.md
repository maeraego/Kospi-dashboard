# HANDOFF — KOSPI 등락비율 선행성 검증 (Claude Code용)

## 목적
상승종목수/전체종목수(KOSPI, 1995-05~현재, 일별)를 수집하고, KOSPI 대비 선후관계(CCF·IC·분위·스러스트)를 검증해
"향후 몇 개월 강세/약세를 예견할 수 있는가"를 판정한다.

## 위치
`C:\Users\user\minyong-agent\Github` (krx_daily.parquet, .env 의 KRX_ID/KRX_PW 사용)

## 실행
```
C:\python312\python.exe -m pip install pykrx statsmodels scipy pyarrow python-dotenv
C:\python312\python.exe collect_breadth.py      # 약 2~3시간, 중단해도 재실행하면 이어받기
C:\python312\python.exe analyze_breadth.py      # breadth_report.html / .png 생성
```

## 체크
- breadth_daily.parquet 행 수 ≈ krx_daily 의 1995-05-02 이후 거래일 수 (실패일은 breadth_fail_dates.csv)
- 샘플 검증: 최근 1일의 상승/하락 수를 HTS(키움 업종현재가 001: 상승·하락)와 대조
- 합성/대체 데이터 금지 — 빈 날짜는 비워둔다
- 결과 파일을 git add 후 `git pull --no-edit` → `git push`
