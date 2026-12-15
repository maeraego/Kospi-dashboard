# flow_dashboard — 실행법 (집 PC를 SSH로 원격 사용)

투자자 순매수(외국인/기관/개인) × 지수 통합 대시보드 + 외국인 지분율(+밴드).
데이터는 리포의 실측 parquet(flow_daily, krx_daily)에서 읽는다. **난수/합성 없음.**

## 회사에서 지금 바로 (폰 → 집PC SSH → Claude Code)
집 데스크톱에 SSH로 접속해 Claude Code를 리포 폴더에서 실행한 뒤:

```bash
cd ~/minyong-agent            # (리포 루트. 경로는 본인 환경에 맞게)
git pull
git checkout claude/flow-dashboard     # 이 브랜치에 아래 파일들이 들어있음
pip install pykrx scipy pandas numpy pyarrow python-dotenv   # 이미 있으면 생략

# 1) 대시보드 생성 (KRX 로그인 불필요 — 리포 parquet만 사용)
python flow_dashboard/dashboard.py
#  → flow_dashboard/flow_ic_output/dashboard.html 생성

# 2) (선택) 외국인 지분율 수집 → krx_daily.parquet에 컬럼 추가  ※ KRX 로그인 필요(.env)
python flow_dashboard/collect_ownership.py          # 2005~오늘, 월말(권장)
#  → KOSPI_외국인지분율 / KOSDAQ_외국인지분율 컬럼 추가

# 3) 지분율까지 반영해 다시 생성
python flow_dashboard/dashboard.py
```

## 파일
- `dashboard.py` — 통합 대시보드 생성(진입점). flow_ic/ccf/persistence를 불러 씀.
- `flow_ic.py` / `flow_ccf.py` / `flow_persistence.py` — IC / CCF(사전백색화) / 지속성 엔진.
- `collect_ownership.py` — 외국인 지분율(시총가중) 수집 → krx_daily 병합. **KRX 로그인 필요.**
- `run_flow_analysis.py` — IC+CCF+적중율 parquet 일괄 산출(선택).

## 포인트
- 대시보드(순매수·지수·IC·CCF·지속성)는 **KRX 로그인 없이** 리포 parquet로 즉시 생성됨.
- 외국인 지분율만 KRX 수집 필요(2번). 수집 전에는 지분율 패널에 "데이터 없음" 안내가 뜸(가짜 안 그림).
- parquet은 리포 루트/상위를 자동 탐색. 어디서 실행하든 찾도록 되어 있음.
- 로그 확인: `python flow_dashboard/collect_ownership.py 20200101 M` 처럼 시작일·주기(M/D) 지정 가능.

## 이 브랜치 정리
필요 없어지면 `git branch -D claude/flow-dashboard`, 원격은 `git push origin --delete claude/flow-dashboard`.
main은 건드리지 않았음.
