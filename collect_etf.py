# -*- coding: utf-8 -*-
"""
collect_etf.py — etf_daily.parquet 의 모든 ETF 일봉(네이버)을 최근 60일치로 갱신해 병합 저장.

  왜 따로 있나: kiwoom_trader.py 도 15:45에 가격을 받지만 전략 유니버스와 KOFR ETF만 받는다.
  그래서 벤치마크 KODEX 200(069500)·인버스(114800)는 2026-12-04 이후 멈춰 있었고,
  메인 대시보드 '섹터 ETF 기간수익'의 'KODEX 200 대비 초과'가 틀린 값이 됐다.
  이 스크립트는 파일에 있는 컬럼 전부 + 벤치마크를 받는다. update_all.py STEPS 에서 호출.

  병합 저장(collect_util.merge_save): 받은 값만 갱신하고 실패한 종목은 기존 이력 유지.
  네이버는 한국·해외 모두 되지만, 이 파일은 집 PC만 커밋한다(클라우드가 같은 바이너리를
  커밋하면 집 PC pull 이 충돌해 push 가 막힌다 — 2026-12 사고).
"""
import os
import sys
import time

import pandas as pd

import momentum_etf as m
from collect_util import merge_save

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

DAYS = 60


def main():
    old = pd.read_parquet(m.ETF_PATH) if os.path.exists(m.ETF_PATH) else pd.DataFrame()
    codes = list(dict.fromkeys(list(old.columns) + [m.BENCH_ETF, m.INVERSE_ETF]))
    start = (pd.Timestamp.today() - pd.Timedelta(days=DAYS)).strftime('%Y%m%d')
    s = m._session()
    new, miss = {}, []
    for c in codes:
        px = m.fetch_daily(s, c, start=start)
        if px is not None and len(px):
            new[c] = px
        else:
            miss.append(c)
        time.sleep(0.12)
    if not new:
        print('  ! ETF 일봉을 하나도 받지 못함 — 기존 파일 유지')
        return 1
    df = pd.DataFrame(new).sort_index()
    df.index.name = old.index.name if len(old) else '날짜'
    out = merge_save(df, m.ETF_PATH, 'etf_daily.parquet')
    last = out.apply(lambda x: x.last_valid_index())
    print(f'  ETF {len(new)}/{len(codes)}개 갱신 · 마지막 거래일 {out.index.max():%Y-%m-%d}'
          f' · KODEX200 {last.get(m.BENCH_ETF)}')
    if miss:
        print('  ! 실패:', ', '.join(miss))
    return 0


if __name__ == '__main__':
    sys.exit(main())
