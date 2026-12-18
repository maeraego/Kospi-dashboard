# -*- coding: utf-8 -*-
"""
collect_breadth_naver.py — 시장 폭(breadth: 상승종목수/전체종목수) 수집. 네이버 일봉 기반.

★ 왜 네이버인가 (2026-12-18 세 경로 실측 후 결정)
  생존편향을 없애려면 '그날 상장돼 있던 종목'을 세야 한다. 그러려면 지금은 사라진
  종목의 과거 주가가 필요하다. 세 경로를 직접 때려봤다.
    - 키움 REST(ka10081): 폐지종목 **0행**. 한진해운(117930)·STX조선해양(067250)·
      경남기업(000800)·구)삼성물산(000830) 전부 빈 응답(return_code=0인데 데이터 없음,
      같은 호출로 삼성전자는 600행). ka10099 유니버스도 현재 상장분만 주고, 명령 목록에
      상장폐지 조회가 아예 없다(stocks·sectors 그룹 전수 확인).
      → 폐지 코드 목록을 어디서 구해와도 소용없다. 구조적으로 편향 제거 불가.
    - KRX(data.krx.co.kr): 날짜별 전종목 스냅샷이라 편향이 원천적으로 없다. 다만
      2026-12-18 과속 조회(4req/s, 약 400요청)로 집 IP가 1일 차단됐다(12-19 18시경 해제).
    - **네이버 siseJson**: 폐지종목을 보존한다. 한진해운 1,778행(2009-12-29~2017-03-06,
      폐지일에서 끊김), 경남기업·구)삼성물산도 나온다. 1990-01-03부터 있고
      **36년치를 1요청 0.1초**에 준다(삼성전자 9,534행 532KB). 유량 제한이 없다.
      키움은 같은 걸 19요청·5.7초에 준다 — 20배 싸고 6년 더 깊다.
  → 주가는 네이버에서 받는다. 폐지종목은 네이버 종목페이지가 이름조차 안 주고
    모바일 API 는 HTTP 409 라, **시장구분·회사명은 KIND 에서 받는다**(아래 ③).

★★ 어디까지 편향이 없나 — 네이버는 2008년 이후 폐지분만 보존한다 (실측)
  KIND 폐지기업 1,506종목을 네이버에 조회한 회수율:
    2008~2026 **100%** (전 연도) / 2007 19% / 2000~2006 0~2% / 1991~1999 0~14%
  실제 상장사 수와 대조:
    2010 코스피 701 vs 실제 약 707 · 코스닥 1,011 vs 1,029  → 오차 1~2%
    2005 오차 7% / 2000 코스피 546 vs 704 · 코스닥 379 vs 604 → 오차 22~37%
  → **2008-01-01 이후만 편향 없는 표본이다.** check_breadth.py 는 --from 2008-01-01 로 쓴다.
    그 이전 구간은 수집해 둘 가치는 있지만(차트·참고) 판정 근거로 쓰면 과대평가된다.

★ 수정주가다. 삼성전자 2016-01-04 종가가 25,200으로 찍힌다(당시 실제 126만원,
  2018-05 50:1 분할이 소급 반영). 원주가를 쓰면 분할일이 −98%로 찍혀 가짜 폭락이 된다.

★ 보통주만 센다. 코드 끝자리 0 = 보통주, 그 외(5/7/9/K/L) = 우선주.
  현재 상장 2,735종목 중 끝자리가 0이 아닌 108종목이 **전부** 우선주였다(오탐 0;
  반대로 끝자리 0인데 이름이 '우'로 끝나는 에코글로우·이오플로우·성우는 보통주).
  우선주는 유동성이 낮아 보합이 많아 폭을 희석한다. --include-pref 로 포함할 수 있다.

★ 통째로 덮어쓰지 않는다. 기존 parquet 과 병합 저장한다(CLAUDE.md CD91 사고 참조).

모드
  --mode universe --src kiwoom : 현재 상장분만. 키움 ka10099 2요청.
        **생존편향 있음** — 편향의 크기를 재기 위한 대조군이다.
  --mode universe --src krx    : 월말마다 pykrx 전종목 목록을 받아 합집합을 만든다.
        폐지종목이 들어와 편향이 사라진다. 30년×12개월×2시장 = 720요청을
        2초 간격으로(0.5req/s) 돌린다 — 차단을 부른 4req/s 의 1/8.
  --mode prices : 유니버스 전 종목의 네이버 일봉을 받아 날짜별 상승/보합/하락을 센다.

출력
  breadth_universe.json : {code: {name, market, source}}  (유니버스, 재개용)
  breadth_naver.parquet : {시장}_상승/_보합/_하락/_전체/_거래  (일별 카운트)
  breadth_px.parquet    : code/date/close 롱포맷 원자료 캐시(gitignore, 재수집 없이 재계산용)
"""
import argparse
import ast
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
UNIV = os.path.join(HERE, 'breadth_universe.json')
OUT = os.path.join(HERE, 'breadth_naver.parquet')
PX = os.path.join(HERE, 'breadth_px.parquet')

FROM = '19900101'          # 네이버 일봉 최초 제공일은 1990-01-03
MARKETS = ('KOSPI', 'KOSDAQ')
WORKERS = 8                # 네이버는 유량 제한이 없지만 예의상 8스레드로 제한
KRX_GAP = 2.0              # KRX 유니버스 조회 간격(초). 차단을 부른 0.25초의 8배

_lk = threading.Lock()


# ──────────────────────────────── 공통 ────────────────────────────────
def is_common(code):
    """보통주 판정. 끝자리 0 = 보통주 (현재 상장 2,735종목에서 오탐 0)."""
    return code[-1] == '0'


def load_univ():
    if os.path.exists(UNIV):
        with open(UNIV, encoding='utf-8') as f:
            return json.load(f)
    return {'tickers': {}, 'krx_done': []}


def save_univ(u):
    with open(UNIV, 'w', encoding='utf-8') as f:
        json.dump(u, f, ensure_ascii=False)


# ───────────────────────── 유니버스 ① 키움(현재 상장분) ─────────────────────────
def universe_kiwoom(u):
    """현재 상장 종목만. 생존편향 대조군."""
    from dotenv import load_dotenv
    load_dotenv(os.path.join(HERE, '.env'))
    h = 'https://api.kiwoom.com'
    tok = requests.post(h + '/oauth2/token', timeout=20, json={
        'grant_type': 'client_credentials',
        'appkey': os.environ['KIWOOM_APPKEY'],
        'secretkey': os.environ['KIWOOM_SECRETKEY']}).json()['token']
    add = 0
    for mk, code in (('KOSPI', '0'), ('KOSDAQ', '10')):
        time.sleep(0.5)
        r = requests.post(h + '/api/dostk/stkinfo', timeout=30, json={'mrkt_tp': code},
                          headers={'authorization': 'Bearer ' + tok, 'api-id': 'ka10099',
                                   'Content-Type': 'application/json;charset=UTF-8'}).json()
        rows = next(v for v in r.values() if isinstance(v, list))
        st = [x for x in rows if (x.get('upName') or '').strip()]   # ETF/ETN/리츠 제외
        for x in st:
            c = x['code'].strip()[:6]
            if c not in u['tickers']:
                add += 1
            u['tickers'].setdefault(c, {})
            u['tickers'][c].update(name=x['name'].strip(), market=mk)
            u['tickers'][c].setdefault('source', 'kiwoom')
        print(f'  {mk}: 전체 {len(rows)} → 주식 {len(st)}')
    print(f'  신규 {add}종목, 누적 {len(u["tickers"])}종목')
    return u


# ────────────────────── 유니버스 ② KRX(그 시점에 상장돼 있던 종목) ──────────────────────
def universe_krx(u, start='1996-01-01', freq='ME'):
    """월말마다 그 시점 전종목 목록을 받아 합집합을 만든다 → 폐지종목이 들어온다.

    pykrx 는 import 시점에 로그인한다. KRX_PW 는 90일마다 만료되고 재시도가 쌓이면
    계정이 잠길 수 있으니(CLAUDE.md) 실패하면 즉시 멈춘다.
    """
    _patch_timeout()
    from pykrx import stock
    dates = pd.date_range(start, pd.Timestamp.today(), freq=freq).strftime('%Y%m%d').tolist()
    done = set(u['krx_done'])
    todo = [(d, m) for d in dates for m in MARKETS if f'{d}:{m}' not in done]
    print(f'  조회할 (날짜×시장) {len(todo)}건  간격 {KRX_GAP}초 → 예상 {len(todo)*KRX_GAP/60:.0f}분')
    t0, fail = time.time(), 0
    for i, (d, mk) in enumerate(todo, 1):
        try:
            codes = stock.get_market_ticker_list(d, market=mk)
        except Exception as e:
            fail += 1
            print(f'  [실패] {d} {mk}: {type(e).__name__} {str(e)[:60]}')
            if fail >= 5:
                print('  5회 연속 실패 — 중단한다(차단/인증 의심).')
                break
            time.sleep(10)
            continue
        fail = 0
        for c in codes:
            t = u['tickers'].setdefault(c, {})
            t.setdefault('source', 'krx')
            t['market'] = mk              # 시장 이전이 있으면 최신 관측으로 갱신
            t.setdefault('name', '')
        u['krx_done'].append(f'{d}:{mk}')
        if i % 20 == 0 or i == len(todo):
            save_univ(u)
            el = time.time() - t0
            print(f'  {i}/{len(todo)}  {d} {mk}  누적 {len(u["tickers"])}종목  '
                  f'남은 {(len(todo)-i)*el/i/60:.0f}분')
        time.sleep(KRX_GAP)
    save_univ(u)
    return u


# ──────────────── 유니버스 ③ KIND 상장폐지기업 (차단과 무관한 호스트) ────────────────
#   ★ data.krx.co.kr / openapi.krx.co.kr 은 차단됐어도 kind.krx.co.kr 은 멀쩡했다
#     (2026-12-18 실측: 91KB 정상 응답, ip-block 페이지 아님). 차단은 호스트 단위다.
#   ★ KIND 법인코드(5자리) + '0' = 종목코드. 실측 검증:
#     한진해운 11793→117930 · LG생명과학 06887→068870 · 미래에셋증권 03762→037620.
#   ★ 요청 2번(시장당 1번)으로 1991~2026 폐지기업 1,913건이 통째로 나온다.
KIND_URL = 'https://kind.krx.co.kr/investwarn/delcompany.do'
KIND_MT = {'KOSPI': '1', 'KOSDAQ': '2'}
# 리츠·선박투자회사·뮤추얼펀드는 키움 ka10099 의 업종필터에서 빠지므로 여기서도 뺀다
NOT_STOCK = ('리츠', '코크렙', '맵스', '선박투자', '하이골드', '유전', '펀드', '투자회사')


def universe_kind(u, start='1990-01-01'):
    s = requests.Session()
    s.headers.update({'User-Agent': 'Mozilla/5.0',
                      'Referer': KIND_URL + '?method=searchDelCompanyMain'})
    s.get(KIND_URL + '?method=searchDelCompanyMain', timeout=20)
    import re
    add = skip = foreign = moved = 0
    for mk, mt in KIND_MT.items():
        time.sleep(1)
        h = s.post(KIND_URL, timeout=120, data={
            'method': 'searchDelCompanySub', 'forward': 'delcompany_sub',
            'currentPageSize': '5000', 'pageIndex': '1', 'orderMode': '1', 'orderStat': 'D',
            'marketType': mt, 'fromDate': start, 'toDate': f'{pd.Timestamp.today():%Y-%m-%d}'}).text
        n = 0
        for rw in re.findall(r'<tr[^>]*>(.*?)</tr>', h, re.S):
            m = re.search(r"companysummary_open\('(\w+)'\)", rw)
            if not m:
                continue
            cd, nm = m.group(1), (re.search(r"title='([^']*)'", rw) or [None, ''])[1]
            dt = re.findall(r'<td class="txc">(\d{4}-\d\d-\d\d)</td>', rw)
            n += 1
            if not cd.isdigit():          # 외국법인(CHN01 등)은 종목코드 규칙이 다르다
                foreign += 1
                continue
            if any(k in nm for k in NOT_STOCK) or re.search(r'\d+호$', nm):
                skip += 1
                continue
            code, day = cd + '0', (dt[0] if dt else '')
            t = u['tickers'].setdefault(code, {})
            if t.get('source') == 'kiwoom':
                # ★ 아직 상장돼 있는데 폐지목록에도 있다 = 시장 이전(코스닥→코스피).
                #   현재 라벨을 덮어쓰면 그 종목의 36년 전체가 옛 시장으로 가버린다.
                #   (처음에 이 버그로 코스피 당일 종목수가 819→739로 줄었다)
                #   이전일 전까지만 옛 시장으로 세도록 구간을 남긴다.
                t['prev_market'], t['switch'] = mk, day
                moved += 1
                continue
            if 'market' not in t:
                add += 1
            t.update(name=nm, market=mk, delisted=day)
            t.setdefault('source', 'kind')
        print(f'  {mk}: 폐지 {n}건')
    print(f'  신규 {add}종목 (비주식 제외 {skip}, 외국법인 제외 {foreign}, '
          f'시장이전 {moved}), 누적 {len(u["tickers"])}종목')
    return u


def _patch_timeout(connect=10, read=40):
    """pykrx 는 timeout 을 안 건다 — 차단되면 영원히 멈춘다(2026-12-18 83분 멈춤)."""
    orig = requests.Session.request

    def req(self, method, url, **kw):
        kw.setdefault('timeout', (connect, read))
        return orig(self, method, url, **kw)
    requests.Session.request = req


# ──────────────────────────────── 주가·카운트 ────────────────────────────────
def _session():
    s = requests.Session()
    s.headers.update({'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.naver.com/'})
    return s


def fetch(s, code, tries=3):
    """네이버 일봉 전체(1990~). (날짜 int32, 종가 float32, 거래량 int64) 반환."""
    url = ('https://api.finance.naver.com/siseJson.naver'
           f'?symbol={code}&requestType=1&startTime={FROM}'
           f'&endTime={pd.Timestamp.today():%Y%m%d}&timeframe=day')
    for k in range(tries):
        try:
            with _lk:
                time.sleep(0.02)
            txt = s.get(url, timeout=40).text.strip()
            rows = ast.literal_eval(txt)
            if len(rows) < 2:
                return None
            a = rows[1:]
            dt = np.array([int(r[0]) for r in a], dtype=np.int32)
            cl = np.array([r[4] for r in a], dtype=np.float32)
            vo = np.array([r[5] for r in a], dtype=np.int64)
            ok = (cl > 0) & (dt > 0)
            return dt[ok], cl[ok], vo[ok]
        except Exception:
            if k == tries - 1:
                return None
            time.sleep(1 + k)
    return None


def tally(acc, dt, cl, vo):
    """전일 대비로 상승/보합/하락을 센다. acc[date] = [상승, 보합, 하락, 거래형성]."""
    if len(dt) < 2:
        return
    d = np.diff(cl)
    for i in range(1, len(dt)):
        a = acc.get(int(dt[i]))
        if a is None:
            a = acc[int(dt[i])] = [0, 0, 0, 0]
        x = d[i - 1]
        a[0 if x > 0 else (2 if x < 0 else 1)] += 1
        if vo[i] > 0:
            a[3] += 1


def save_counts(acc_by_mk):
    cols = {}
    for mk, acc in acc_by_mk.items():
        if not acc:
            continue
        idx = pd.to_datetime(sorted(acc), format='%Y%m%d')
        arr = np.array([acc[int(d.strftime('%Y%m%d'))] for d in idx])
        cols[f'{mk}_상승'] = pd.Series(arr[:, 0], index=idx)
        cols[f'{mk}_보합'] = pd.Series(arr[:, 1], index=idx)
        cols[f'{mk}_하락'] = pd.Series(arr[:, 2], index=idx)
        cols[f'{mk}_거래'] = pd.Series(arr[:, 3], index=idx)
        cols[f'{mk}_전체'] = pd.Series(arr[:, :3].sum(1), index=idx)
    out = pd.DataFrame(cols).sort_index()
    if os.path.exists(OUT):                      # 통째로 덮어쓰지 않는다
        out = out.combine_first(pd.read_parquet(OUT))
    out.to_parquet(OUT)
    return out


def mode_prices(args):
    u = load_univ()
    tk = u['tickers']
    codes = [c for c in sorted(tk) if args.include_pref or is_common(c)]
    if args.limit:
        codes = codes[:args.limit]
    nmk = pd.Series([tk[c].get('market', '?') for c in codes]).value_counts().to_dict()
    print(f'대상 {len(codes)}종목  {nmk}  (우선주 {"포함" if args.include_pref else "제외"})')

    acc = {m: {} for m in MARKETS}
    px_code, px_dt, px_cl = [], [], []
    s = _session()
    t0, fail, done = time.time(), [], 0

    def work(c):
        return c, fetch(s, c)

    with ThreadPoolExecutor(WORKERS) as ex:
        for c, r in ex.map(work, codes):
            done += 1
            if r is None:
                fail.append(c)
            else:
                dt, cl, vo = r
                info = tk[c]
                mk, pm = info.get('market'), info.get('prev_market')
                if pm and info.get('switch'):
                    # 시장 이전: 이전일 앞은 옛 시장, 뒤는 현재 시장으로 나눠 센다
                    sw = int(info['switch'].replace('-', ''))
                    i = int(np.searchsorted(dt, sw))
                    if pm in acc and i > 1:
                        tally(acc[pm], dt[:i], cl[:i], vo[:i])
                    if mk in acc and len(dt) - i > 1:
                        tally(acc[mk], dt[i:], cl[i:], vo[i:])
                elif mk in acc:
                    tally(acc[mk], dt, cl, vo)
                if args.cache:
                    px_code.append(np.full(len(dt), c))
                    px_dt.append(dt)
                    px_cl.append(cl)
            if done % 200 == 0 or done == len(codes):
                el = time.time() - t0
                print(f'  {done}/{len(codes)}  {el:.0f}s  '
                      f'남은 {(len(codes)-done)*el/done:.0f}s  실패 {len(fail)}')

    out = save_counts(acc)
    print(f'\n저장 {OUT}  {len(out)}행  {out.index.min():%Y-%m-%d} ~ {out.index.max():%Y-%m-%d}')
    if fail:
        print(f'실패 {len(fail)}종목: {" ".join(fail[:20])}')
    if args.cache and px_dt:
        pd.DataFrame({'code': pd.Categorical(np.concatenate(px_code)),
                      'date': np.concatenate(px_dt),
                      'close': np.concatenate(px_cl)}).to_parquet(PX)
        print(f'원자료 캐시 {PX}  {sum(len(x) for x in px_dt):,}행')
    for mk in MARKETS:
        if f'{mk}_전체' in out:
            t = out[f'{mk}_전체'].dropna()
            print(f'  {mk}: {t.index.min():%Y-%m-%d}~{t.index.max():%Y-%m-%d}  '
                  f'종목수 {int(t.iloc[0])} → {int(t.iloc[-1])}')
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['universe', 'prices'], required=True)
    p.add_argument('--src', choices=['kiwoom', 'krx', 'kind'], default='kiwoom')
    p.add_argument('--start', default='1996-01-01', help='KRX 유니버스 시작월')
    p.add_argument('--include-pref', action='store_true', help='우선주 포함')
    p.add_argument('--no-cache', dest='cache', action='store_false', help='원자료 캐시 생략')
    p.add_argument('--limit', type=int, default=0)
    a = p.parse_args()
    if a.mode == 'universe':
        u = load_univ()
        print(f'유니버스 소스: {a.src}  (기존 {len(u["tickers"])}종목)')
        u = {'kiwoom': universe_kiwoom, 'kind': universe_kind,
             'krx': lambda x: universe_krx(x, a.start)}[a.src](u)
        save_univ(u)
        src = pd.Series([v.get('source') for v in u['tickers'].values()]).value_counts()
        com = sum(1 for c in u['tickers'] if is_common(c))
        print(f'총 {len(u["tickers"])}종목 (보통주 {com}) / 출처 {src.to_dict()}')
    else:
        mode_prices(a)


if __name__ == '__main__':
    main()
