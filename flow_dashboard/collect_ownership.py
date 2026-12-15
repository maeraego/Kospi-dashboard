# -*- coding: utf-8 -*-
"""
외국인 지분율(시장 전체, 시총가중) 수집 → krx_daily.parquet 에 컬럼 추가.
집(KRX 로그인)에서 실행. 이 스크립트가 만든 컬럼이 생기면 dashboard.py가 자동으로 지분율+밴드를 그린다.

  python collect_ownership.py                 # 2005~오늘, 월말 수집(권장)
  python collect_ownership.py 20150101 D      # 일별(느림, 수천 호출)

방법: 날짜별로
  시장 외국인지분율 = Σ(종목 시가총액 × 종목 외국인지분율) / Σ(종목 시가총액)   (시총가중 평균)
  - get_exhaustion_rates_of_foreign_investment_by_ticker(date, market) → 종목별 지분율
  - get_market_cap_by_ticker(date, market) → 종목별 시가총액
지분율은 보유 '레벨'이라 월 단위로도 충분(천천히 변함). 결과는 일 인덱스로 ffill 병합.

주의: 순매수(flow)와 전혀 다른 시계열. 난수/추정 없이 실측만 기록한다.
"""
import os
import sys
import pandas as pd

MARKETS = {"KOSPI": "KOSPI", "KOSDAQ": "KOSDAQ"}


def _find_krx():
    """krx_daily.parquet을 현재폴더·상위(리포 루트)에서 탐색."""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in ["krx_daily.parquet", os.path.join(here, "krx_daily.parquet"),
              os.path.join(here, "..", "krx_daily.parquet"),
              os.path.join(here, "..", "..", "krx_daily.parquet")]:
        if os.path.exists(p):
            return os.path.abspath(p)
    return "krx_daily.parquet"


KRX_PARQUET = _find_krx()


def _ratio_col(df):
    """지분율(%) 컬럼 자동 탐색."""
    for c in df.columns:
        cl = str(c)
        if "지분" in cl or cl.lower() in ("ratio", "pct"):
            return c
    return None


def market_ownership(date, market):
    from pykrx import stock
    ex = stock.get_exhaustion_rates_of_foreign_investment_by_ticker(date, market)
    if ex is None or ex.empty:
        return None
    rc = _ratio_col(ex)
    if rc is None:
        raise KeyError(f"지분율 컬럼 탐색 실패. 실제={list(ex.columns)}")
    cap = stock.get_market_cap_by_ticker(date, market)
    capcol = "시가총액" if "시가총액" in cap.columns else cap.columns[0]
    j = pd.concat([pd.to_numeric(ex[rc], errors="coerce").rename("own"),
                   pd.to_numeric(cap[capcol], errors="coerce").rename("cap")], axis=1).dropna()
    if j.empty or j["cap"].sum() == 0:
        return None
    return float((j["own"] * j["cap"]).sum() / j["cap"].sum())   # 시총가중 평균 지분율(%)


def collect(start, end, freq):
    from pykrx import stock
    # 영업일 축: krx_daily 인덱스 사용(있으면), 없으면 pandas 영업일
    if os.path.exists(KRX_PARQUET):
        base = pd.read_parquet(KRX_PARQUET).index
        base = base[(base >= pd.Timestamp(start)) & (base <= pd.Timestamp(end))]
    else:
        base = pd.bdate_range(start, end)
    if freq == "M":
        dates = pd.Series(base).groupby(pd.Series(base).dt.to_period("M")).last().tolist()
    else:
        dates = list(base)

    rows = {"KOSPI": {}, "KOSDAQ": {}}
    for i, d in enumerate(dates):
        ds = pd.Timestamp(d).strftime("%Y%m%d")
        for mkt, mk in MARKETS.items():
            try:
                v = market_ownership(ds, mk)
                if v is not None:
                    rows[mkt][pd.Timestamp(d)] = round(v, 3)
            except Exception as e:
                print(f"  {ds} {mkt} 실패: {e}")
        if i % 12 == 0:
            print(f"  진행 {i+1}/{len(dates)}  ({ds})")
    return rows


def merge_into_krx(rows):
    krx = pd.read_parquet(KRX_PARQUET)
    for mkt in MARKETS:
        s = pd.Series(rows[mkt]).sort_index()
        if s.empty:
            print(f"[{mkt}] 수집값 없음 — 건너뜀"); continue
        col = f"{mkt}_외국인지분율"
        krx[col] = s.reindex(krx.index).ffill()        # 월말값을 일 인덱스로 전진채움
        print(f"[{mkt}] {col} 병합: {s.index.min().date()}~{s.index.max().date()} "
              f"(최근 {s.iloc[-1]:.2f}%)")
    krx.to_parquet(KRX_PARQUET)
    print(f"저장 완료 → {KRX_PARQUET}")


if __name__ == "__main__":
    try:
        from dotenv import load_dotenv; load_dotenv()
    except Exception:
        pass
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    start = args[0] if len(args) > 0 else "20050101"
    freq = args[1] if len(args) > 1 else "M"
    end = pd.Timestamp.today().strftime("%Y%m%d")
    print(f"외국인 지분율 수집: {start}~{end}, 주기={freq}")
    rows = collect(start, end, freq)
    merge_into_krx(rows)
