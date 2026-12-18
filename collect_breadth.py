# -*- coding: utf-8 -*-
"""
collect_breadth.py — 시장 폭(breadth): 날짜별 상승/보합/하락 종목수

사용법
    C:/python312/python.exe collect_breadth.py                       증분 (저장분 다음날부터)
    C:/python312/python.exe collect_breadth.py --market KOSPI,KOSDAQ --from 19960102 --full

출력  breadth_daily.parquet  (시장별로 아래 8개 컬럼)
    {MK}_전체 / {MK}_상승 / {MK}_보합 / {MK}_하락      (KRX 등락률 필드 기준)
    {MK}_상승b / {MK}_보합b / {MK}_하락b / {MK}_공통   (전일 종가와 직접 비교)

왜 두 벌을 저장하나
-------------------
KRX 의 '등락률' 필드는 **연초 첫 거래일에 전 종목이 0** 으로 온다(기준가 리셋).
그 날을 그대로 쓰면 상승비율이 0% 로 찍혀 30년 시계열에 31개의 가짜 바닥이 생긴다.
그래서 전일 스냅샷의 종가와 직접 비교한 2차 계산(접미사 b)을 같이 남기고,
분석에서는 b 계열을 우선 쓰되 없으면 1차로 메운다.
'공통'은 전일과 당일에 모두 있던 종목수 — 신규상장·상폐로 분모가 흔들리는 폭을 본다.

생존편향 없음: 날짜별 전종목 스냅샷이라 그 날 상장돼 있던 종목만 자동으로 들어간다.

★ 요청 타임아웃을 반드시 건다 (2026-12-18)
-------------------------------------------
pykrx 는 requests 에 timeout 을 주지 않는다. KRX 가 응답을 물고 있으면
**영원히 매달려** 프로세스가 살아 있는 채로 진행이 멈춘다. 종료코드도 안 난다.
실제로 두 프로세스가 83분간 같은 지점에 멈춰 있었다. Session.request 를
감싸 기본 timeout 을 주입해 둔다.

★ 같은 시장을 두 프로세스로 동시에 받지 마라
-------------------------------------------
같은 parquet 에 각자 combine_first 로 저장해 서로 덮어쓰고, KRX 세션도
하나뿐이라 재로그인이 서로를 무효화한다. 병렬이 필요하면 **한 프로세스 안에서**
스레드로 (아래 WORKERS) — 세션이 하나라 로그인 경쟁이 없다.

주의
----
· KRX 로그인 세션이 1시간 만에 만료된다 → 실패하면 재로그인 후 재시도(락으로 1회만).
· 200일마다 중간 저장하므로 끊겨도 이어서 받는다.
· .env 의 KRX_ID / KRX_PW 필요 (90일마다 만료 — CLAUDE.md 참조).
"""
import argparse
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'breadth_daily.parquet')
FIRST = {'KOSPI': '19960102', 'KOSDAQ': '19960701'}   # 전종목 스냅샷 제공 시작
WORKERS = 4
CHUNK = 200                                            # 이 단위로 받고 저장

_relogin_lock = threading.Lock()
_last_relogin = [0.0]


def patch_timeout(connect=10, read=40):
    """pykrx 가 쓰는 requests 에 기본 timeout 주입 — 무한 대기 방지."""
    import requests
    orig = requests.Session.request

    def wrapped(self, method, url, **kw):
        kw.setdefault('timeout', (connect, read))
        return orig(self, method, url, **kw)

    requests.Session.request = wrapped


def login():
    from dotenv import load_dotenv
    load_dotenv(os.path.join(HERE, '.env'))
    if not os.environ.get('KRX_ID'):
        print('[중단] .env 에 KRX_ID / KRX_PW 가 필요합니다.')
        sys.exit(1)
    from pykrx import stock
    stock.get_index_ticker_name('1001')      # 로그인 트리거
    return stock


def relogin(stock):
    """여러 스레드가 동시에 재로그인하지 않도록 — 30초 안에 한 번만."""
    with _relogin_lock:
        if time.time() - _last_relogin[0] < 30:
            return
        try:
            stock.get_index_ticker_name('1001')
            _last_relogin[0] = time.time()
        except Exception:
            pass


def trading_days(market, start):
    """지수 종가가 있는 날 = 거래일. krx_daily.parquet 을 달력으로 쓴다."""
    d = pd.read_parquet(os.path.join(HERE, 'krx_daily.parquet'))
    idx = d[f'{market}_종가'].dropna().index
    return [x.strftime('%Y%m%d') for x in idx if x.strftime('%Y%m%d') >= start]


def snapshot(stock, day, market, tries=4):
    for i in range(tries):
        try:
            df = stock.get_market_ohlcv(day, market=market)
            return df if len(df) else None
        except Exception:
            if i == tries - 1:
                return None
            time.sleep(1.0 * (i + 1))
            if i >= 1:
                relogin(stock)
    return None


def collect(stock, market, days):
    """CHUNK 일씩 동시에 받고, 받은 뒤 날짜순으로 전일대비를 계산한다."""
    rows, prev_close = {}, None
    t0 = time.time()
    for s in range(0, len(days), CHUNK):
        part = days[s:s + CHUNK]
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            got = list(ex.map(lambda d: (d, snapshot(stock, d, market)), part))
        for d, df in got:                    # part 는 날짜 오름차순 → 순서 보존
            if df is None or not len(df):
                prev_close = None            # 끊긴 지점 — 다음 날 b 계열 건너뜀
                continue
            fr = df['등락률']
            rec = {f'{market}_전체': len(df),
                   f'{market}_상승': int((fr > 0).sum()),
                   f'{market}_보합': int((fr == 0).sum()),
                   f'{market}_하락': int((fr < 0).sum())}
            cl = df['종가']
            if prev_close is not None:
                both = cl.index.intersection(prev_close.index)
                dif = cl[both] - prev_close[both]
                rec.update({f'{market}_상승b': int((dif > 0).sum()),
                            f'{market}_보합b': int((dif == 0).sum()),
                            f'{market}_하락b': int((dif < 0).sum()),
                            f'{market}_공통': len(both)})
            rows[pd.Timestamp(d)] = rec
            prev_close = cl
        save(rows)
        n, el = s + len(part), time.time() - t0
        print(f'  [{market}] {n:5d}/{len(days)}  {part[-1]}  '
              f'{el/n:.2f}s/일  남은 {(len(days)-n)*el/n/60:.0f}분', flush=True)
    return rows


def save(rows):
    if not rows:
        return
    new = pd.DataFrame.from_dict(rows, orient='index').sort_index()
    cur = pd.read_parquet(OUT) if os.path.exists(OUT) else pd.DataFrame()
    if len(cur):
        out = new.combine_first(cur)
        out = out[[c for c in list(cur.columns) if c in out.columns]
                  + [c for c in new.columns if c not in cur.columns]]
    else:
        out = new
    out.index.name = '날짜'
    out.to_parquet(OUT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--market', default='KOSPI')          # 콤마로 여러 개
    ap.add_argument('--from', dest='start', default=None)
    ap.add_argument('--full', action='store_true')
    a = ap.parse_args()

    patch_timeout()
    stock = login()
    for mk in [m.strip().upper() for m in a.market.split(',') if m.strip()]:
        start = a.start or FIRST.get(mk, '19960102')
        start = max(start, FIRST.get(mk, '19960102'))
        old = pd.read_parquet(OUT) if os.path.exists(OUT) else pd.DataFrame()
        if not a.full and len(old) and f'{mk}_전체' in old.columns:
            done = old[f'{mk}_전체'].dropna().index
            if len(done):
                start = max(start, (done.max() + pd.Timedelta(days=1)).strftime('%Y%m%d'))
        days = trading_days(mk, start)
        print(f'{mk}: {start} 부터 {len(days)} 거래일', flush=True)
        if days:
            collect(stock, mk, days)
    print('완료 →', OUT, flush=True)


if __name__ == '__main__':
    main()
