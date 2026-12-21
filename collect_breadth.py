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

★ 요청 속도 상한 (2026-12-21)
-----------------------------
2026-12-18 에 4스레드 무지연(약 4req/s)으로 400요청쯤 받다가 집 IP 가 하루 차단됐다.
그래서 모든 스레드가 공유하는 간격 제한(--interval, 기본 1.5초)을 건다.
스레드를 늘려도 이 간격보다 빨라지지 않는다. 한 덩어리(200일)의 절반 이상이
실패하면 차단으로 보고 **즉시 멈춘다** — 막힌 상태에서 계속 두드리지 않는다.

★ 빈 구간 메우기 --fill (2026-12-21)
-----------------------------------
기본 증분은 '저장된 마지막 날 다음부터'라, 1996-09 ~ 2026-08 처럼 중간에 빈
구간은 영원히 안 채워진다. --fill 은 [--from, --to] 안에서 **저장 안 된 날만** 받는다(보통주 c 계열이 없는
예전 수집분도 다시 받는다). 빈 구간마다 바로 앞 거래일 1일을 같이 받아 첫날 전일대비를 살린다.
전일대비(b·c 계열)는 바로 앞 거래일 스냅샷이 있을 때만 계산한다
(떨어진 날끼리 비교하면 며칠치 등락이 하루로 뭉친다).

★ 보통주 전용 계열 (접미사 c)
-----------------------------
KRX 스냅샷은 우선주까지 센다(2026-12 코스피 938 vs 보통주 약 820).
네이버 집계(collect_breadth_naver.py)는 보통주만 세므로, 대조용으로 코드 끝자리 0
(= 보통주) 종목만 센 {MK}_상승c / _보합c / _하락c / _공통c 를 같이 저장한다.

집 PC 실행 예 (밤새 돌리기 — 약 1.5초/일)
    C:/python312/python.exe collect_breadth.py --market KOSPI  --from 19960102 --fill
    C:/python312/python.exe collect_breadth.py --market KOSDAQ --from 19960701 --fill
    → 끝나면 check_breadth_krx.py 로 네이버 집계와 대조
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
WORKERS = 2
INTERVAL = 1.5                                         # 요청 시작 간 최소 간격(초), 전 스레드 공유
CHUNK = 200                                            # 이 단위로 받고 저장
ABORT_FAIL = 0.5                                       # 한 덩어리 실패율이 이걸 넘으면 차단으로 보고 중단

_relogin_lock = threading.Lock()
_last_relogin = [0.0]
_throttle_lock = threading.Lock()
_next_slot = [0.0]


def throttle():
    """모든 스레드 합쳐 INTERVAL 초에 한 요청만 시작하게 한다."""
    with _throttle_lock:
        now = time.time()
        wait = _next_slot[0] - now
        _next_slot[0] = max(now, _next_slot[0]) + INTERVAL
    if wait > 0:
        time.sleep(wait)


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


def calendar(market):
    """지수 종가가 있는 날 = 거래일. krx_daily.parquet 을 달력으로 쓴다."""
    d = pd.read_parquet(os.path.join(HERE, 'krx_daily.parquet'))
    return [x.strftime('%Y%m%d') for x in d[f'{market}_종가'].dropna().index]


def trading_days(market, start, end=None):
    return [x for x in calendar(market) if x >= start and (end is None or x <= end)]


def snapshot(stock, day, market, tries=4):
    for i in range(tries):
        try:
            throttle()
            df = stock.get_market_ohlcv(day, market=market)
            return df if len(df) else None
        except Exception:
            if i == tries - 1:
                return None
            time.sleep(1.0 * (i + 1))
            if i >= 1:
                relogin(stock)
    return None


def is_common(code):
    """코드 끝자리 0 = 보통주 (collect_breadth_naver.py 와 같은 규칙)."""
    return str(code).endswith('0')


def counts(dif, market, suf):
    # 기존 컬럼명 유지: b 계열의 분모는 '{MK}_공통'(접미사 없음), c 계열은 '{MK}_공통c'
    return {f'{market}_상승{suf}': int((dif > 0).sum()),
            f'{market}_보합{suf}': int((dif == 0).sum()),
            f'{market}_하락{suf}': int((dif < 0).sum()),
            f'{market}_공통{"" if suf == "b" else suf}': len(dif)}


def collect(stock, market, days):
    """CHUNK 일씩 동시에 받고, 받은 뒤 날짜순으로 전일대비를 계산한다.

    전일대비는 '달력상 바로 앞 거래일'의 스냅샷이 있을 때만 계산한다.
    --fill 로 띄엄띄엄 받을 때 떨어진 날끼리 비교하지 않기 위해서다.
    """
    cal = calendar(market)
    prev_of = {d: (cal[i - 1] if i else None) for i, d in enumerate(cal)}
    rows, prev = {}, (None, None)            # (날짜, 종가 시리즈)
    t0 = time.time()
    for s in range(0, len(days), CHUNK):
        part = days[s:s + CHUNK]
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            got = list(ex.map(lambda d: (d, snapshot(stock, d, market)), part))
        fail = sum(df is None for _, df in got)
        for d, df in got:                    # part 는 날짜 오름차순 → 순서 보존
            if df is None or not len(df):
                prev = (None, None)          # 끊긴 지점 — 다음 날 b 계열 건너뜀
                continue
            fr = df['등락률']
            rec = {f'{market}_전체': len(df),
                   f'{market}_상승': int((fr > 0).sum()),
                   f'{market}_보합': int((fr == 0).sum()),
                   f'{market}_하락': int((fr < 0).sum())}
            cl = df['종가']
            if prev[0] is not None and prev[0] == prev_of.get(d):
                both = cl.index.intersection(prev[1].index)
                dif = cl[both] - prev[1][both]
                rec.update(counts(dif, market, 'b'))
                rec.update(counts(dif[[c for c in both if is_common(c)]], market, 'c'))
            rows[pd.Timestamp(d)] = rec
            prev = (d, cl)
        save(rows)
        n, el = s + len(part), time.time() - t0
        print(f'  [{market}] {n:5d}/{len(days)}  {part[-1]}  실패 {fail}  '
              f'{el/n:.2f}s/일  남은 {(len(days)-n)*el/n/60:.0f}분', flush=True)
        if len(part) >= 20 and fail / len(part) > ABORT_FAIL:
            print(f'[중단] 이번 덩어리 {len(part)}일 중 {fail}일 실패 — KRX 차단 또는 로그인 만료로 본다.\n'
                  f'       받은 만큼은 저장됐다. 몇 시간 뒤 같은 명령(--fill)으로 이어받을 것.\n'
                  f'       로그에 "패스워드 변경 필요"가 있으면 KRX 비밀번호 만료(CLAUDE.md). 로그인 재시도 금지.',
                  flush=True)
            sys.exit(2)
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
    global WORKERS, INTERVAL
    ap = argparse.ArgumentParser()
    ap.add_argument('--market', default='KOSPI')          # 콤마로 여러 개
    ap.add_argument('--from', dest='start', default=None)
    ap.add_argument('--to', dest='end', default=None, help='끝 날짜 YYYYMMDD (포함)')
    ap.add_argument('--full', action='store_true', help='저장분 무시하고 구간 전체 다시 받기')
    ap.add_argument('--fill', action='store_true', help='구간 안에서 저장 안 된 날만 받기')
    ap.add_argument('--workers', type=int, default=WORKERS)
    ap.add_argument('--interval', type=float, default=INTERVAL,
                    help='요청 간 최소 간격(초). 1.0 미만은 차단 위험')
    a = ap.parse_args()
    WORKERS, INTERVAL = max(1, a.workers), max(0.5, a.interval)

    patch_timeout()
    stock = login()
    for mk in [m.strip().upper() for m in a.market.split(',') if m.strip()]:
        start = a.start or FIRST.get(mk, '19960102')
        start = max(start, FIRST.get(mk, '19960102'))
        old = pd.read_parquet(OUT) if os.path.exists(OUT) else pd.DataFrame()
        done = (old[f'{mk}_전체'].dropna().index
                if len(old) and f'{mk}_전체' in old.columns else pd.DatetimeIndex([]))
        if a.fill and not a.full:
            # '다 받은 날' = 보통주 계열(c)까지 있는 날. 예전 수집분(c 없음)은 다시 받는다.
            cc = f'{mk}_공통c'
            ok = old[cc].dropna().index if len(old) and cc in old.columns else pd.DatetimeIndex([])
            have = {x.strftime('%Y%m%d') for x in ok}
            want = trading_days(mk, start, a.end)
            todo = set(x for x in want if x not in have)
            # 빈 구간 첫날의 전일대비를 위해 바로 앞 거래일도 같이 받는다(구간당 1요청).
            cal = calendar(mk)
            pos = {d: i for i, d in enumerate(cal)}
            todo |= {cal[pos[x] - 1] for x in list(todo) if pos[x] > 0 and cal[pos[x] - 1] not in todo}
            days = sorted(todo)
        else:
            if not a.full and len(done):
                start = max(start, (done.max() + pd.Timedelta(days=1)).strftime('%Y%m%d'))
            days = trading_days(mk, start, a.end)
        est = len(days) * INTERVAL / 60
        print(f'{mk}: {start} 부터 {len(days)} 거래일  (간격 {INTERVAL}s · 예상 약 {est:.0f}분)',
              flush=True)
        if days:
            collect(stock, mk, days)
    print('완료 →', OUT, flush=True)


if __name__ == '__main__':
    main()
