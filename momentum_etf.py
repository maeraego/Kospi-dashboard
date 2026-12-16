# -*- coding: utf-8 -*-
"""
momentum_etf.py  —  섹터 ETF 모멘텀 로테이션 백테스트 (순위 5 x 보유 3 x 섹터수 5 = 75가지)

질문: 최근 L개월(1/2/3/6/12) 수익이 가장 좋았던 섹터 ETF 상위 N개(1~5)를
      H개월(3/6/12) 들고 있으면 코스피 대비 얼마나 아웃퍼폼하나?

쓰는 법 (집 PC, 한국 IP):
    python momentum_etf.py --collect     # 네이버 금융에서 ETF 목록·일봉 수집 → etf_daily.parquet
    python momentum_etf.py               # 저장된 parquet 으로 백테스트만
    python momentum_etf.py --cost 0.002  # 편도 비용 바꾸기 (기본 0.1%)

방법:
  · 유니버스: 네이버 ETF 목록의 '국내 업종/테마' 탭에서 레버리지·인버스·선물·
    커버드콜·채권 등을 빼고, 섹터 키워드(반도체·은행·자동차…)별로
    **상장이 가장 오래된 ETF 하나**만 남긴다. KODEX 반도체와 TIGER 반도체가
    같이 뽑혀 '상위 3개'가 사실상 2개가 되는 것을 막기 위해서다.
  · 그 시점에 L개월 이력이 있는 ETF만 후보 (나중에 상장한 ETF를 과거에 쓰지 않음).
  · 겹침 보유(Jegadeesh-Titman): 매월 말 새 묶음을 만들어 H개월 보유하고,
    포트폴리오 = 살아 있는 H개 묶음의 균등 평균. 시작 월에 따라 결과가
    흔들리는 것을 없애고 모든 조합을 같은 달력에서 비교할 수 있다.
    묶음 안은 월간 균등가중.
  · 체결: t 월말 종가로 순위 → t+1 월 수익부터 반영. 비용은 편도 × 회전율.
  · 비교 구간: 모든 조합이 같은 기간(가장 늦게 시작하는 L=12·H=12 기준).

한계 (결과 읽을 때 꼭 감안):
  · 생존편향: 네이버 목록은 '지금 상장된' ETF만 준다. 상장폐지된 섹터 ETF는 빠진다.
  · 가격수익: 네이버 일봉은 분배금 미반영. 비교 대상 코스피도 가격지수라 같은 조건이지만,
    배당 차이(섹터별 0~4%)는 반영되지 않는다. 보조로 KODEX 200 대비도 출력한다.
  · 섹터 키워드 선택은 사람이 정한 것이다.
"""
import argparse
import ast
import json
import os
import sys
import time

import numpy as np
import pandas as pd

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ETF_PATH = os.path.join(HERE, 'etf_daily.parquet')
META_PATH = os.path.join(HERE, 'etf_meta.csv')
KRX_PATH = os.path.join(HERE, 'krx_daily.parquet')

LOOKBACKS = (1, 2, 3, 6, 12)
HOLDS = (3, 6, 12)
TOPNS = (1, 2, 3, 4, 5)
BENCH_ETF = '069500'   # KODEX 200 (보조 비교)
INVERSE_ETF = '114800'  # KODEX 인버스 (추세 필터의 숏 다리, momentum_report.py)
MIN_UNIVERSE = 8       # 후보가 이보다 적은 달은 순위를 매기지 않는다

# 섹터 키워드 → 그룹. 이름에 키워드가 들어간 ETF 중 가장 오래된 것 하나만 쓴다.
# 순서가 중요하다(앞에서 먼저 매칭). '반도체'가 'IT'보다, '2차전지'가 '에너지화학'보다 앞.
SECTOR_GROUPS = [
    ('반도체', ['반도체']),
    ('2차전지', ['2차전지', '배터리']),
    ('은행', ['은행']),
    ('증권', ['증권']),
    ('보험', ['보험']),
    ('금융', ['금융']),
    ('자동차', ['자동차']),
    ('철강', ['철강']),
    ('에너지화학', ['에너지화학', '화학']),
    ('건설', ['건설']),
    ('조선·중공업', ['조선', '중공업']),
    ('기계장비', ['기계장비']),
    ('운송', ['운송']),
    ('헬스케어', ['헬스케어']),
    ('바이오', ['바이오']),
    ('IT', [' IT', '200IT', '정보기술']),
    ('소프트웨어', ['소프트웨어']),
    ('미디어·엔터', ['미디어', '엔터']),
    ('경기소비재', ['경기소비재']),
    ('필수소비재', ['필수소비재', '생활소비재']),
    ('화장품', ['화장품']),
    ('방산', ['방산']),
    ('산업재', ['산업재']),
    ('커뮤니케이션', ['커뮤니케이션']),
    ('게임', ['게임']),
    ('인터넷', ['인터넷']),
    ('유틸리티', ['유틸리티', '전력']),
    ('원자력', ['원자력', '원전']),
    ('리츠', ['리츠']),
]
EXCLUDE = ['레버리지', '인버스', '2X', '선물', '커버드콜', '채권', '합성', 'TR', '액티브',
           '타겟', '데일리', '혼합', '미국', '중국', '일본', '글로벌', '인도', '베트남', '차이나']


# ───────────────────────────── 수집 (네이버 금융) ─────────────────────────────
def _session():
    import requests
    s = requests.Session()
    s.headers['User-Agent'] = 'Mozilla/5.0'
    return s


def fetch_etf_list(s):
    r = s.get('https://finance.naver.com/api/sise/etfItemList.nhn', timeout=20)
    r.raise_for_status()
    try:
        txt = r.content.decode('utf-8')
        data = json.loads(txt)
    except Exception:
        data = json.loads(r.content.decode('cp949', errors='replace'))
    items = data['result']['etfItemList']
    return pd.DataFrame(items)


def fetch_daily(s, code, start='20020101', end=None, tries=3):
    end = end or pd.Timestamp.today().strftime('%Y%m%d')
    url = ('https://api.finance.naver.com/siseJson.naver'
           f'?symbol={code}&requestType=1&startTime={start}&endTime={end}&timeframe=day')
    for k in range(tries):
        try:
            r = s.get(url, timeout=30)
            r.raise_for_status()
            rows = ast.literal_eval(r.text.strip())
            df = pd.DataFrame(rows[1:], columns=[c.strip() for c in rows[0]])
            df['날짜'] = pd.to_datetime(df['날짜'].astype(str).str.strip())
            return df.set_index('날짜')['종가'].astype(float).rename(code)
        except Exception as e:
            if k == tries - 1:
                print(f'  [실패] {code}: {type(e).__name__}')
            time.sleep(1 + k)
    return None


def pick_universe(lst):
    """국내 업종/테마 탭에서 섹터 키워드별로 후보를 모은다 (상장일은 일봉으로 확정)."""
    df = lst.copy()
    if 'etfTabCode' in df:
        df = df[df['etfTabCode'].astype(int) == 2]
    names = df['itemname'].astype(str)
    bad = names.apply(lambda n: any(x in n for x in EXCLUDE))
    df = df[~bad]
    cand = []
    for _, row in df.iterrows():
        n = str(row['itemname'])
        for g, kws in SECTOR_GROUPS:
            if any(k in n for k in kws):
                cand.append((g, str(row['itemcode']), n))
                break
    return pd.DataFrame(cand, columns=['group', 'code', 'name'])


def collect():
    s = _session()
    lst = fetch_etf_list(s)
    cand = pick_universe(lst)
    print(f'ETF 목록 {len(lst)}개 → 섹터 후보 {len(cand)}개 ({cand.group.nunique()}개 섹터)')
    series = {}
    for code in list(cand.code) + [BENCH_ETF, INVERSE_ETF]:
        if code in series:
            continue
        px = fetch_daily(s, code)
        if px is not None and len(px):
            series[code] = px
        time.sleep(0.15)
    daily = pd.DataFrame(series).sort_index()
    # 병합 저장: 이번에 못 받은 ETF는 지난 이력 유지 (collect_util 참조)
    try:
        from collect_util import merge_save
        daily = merge_save(daily, ETF_PATH, label='ETF')
    except Exception:
        daily.to_parquet(ETF_PATH)
    first = daily.apply(lambda c: c.first_valid_index())
    cand['listed'] = cand['code'].map(first)
    cand.to_csv(META_PATH, index=False, encoding='utf-8-sig')
    print(f'저장: {ETF_PATH} {daily.shape}, {META_PATH}')


# ───────────────────────────── 백테스트 ─────────────────────────────
def load(meta_path=META_PATH, etf_path=ETF_PATH, krx_path=KRX_PATH):
    meta = pd.read_csv(meta_path, dtype={'code': str}, parse_dates=['listed'])
    daily = pd.read_parquet(etf_path)
    # 섹터별 가장 오래된 ETF 하나
    meta = meta.dropna(subset=['listed']).sort_values('listed')
    uni = meta.drop_duplicates('group', keep='first').set_index('code')
    px = daily[[c for c in uni.index if c in daily]]
    px = px.where(px > 0)
    mpx = px.resample('ME').last()
    # 마지막 행이 진행 중인 달이면 버린다 (반쪽 수익률 방지)
    last_day = daily.index.max()
    if last_day < (last_day + pd.offsets.MonthEnd(0)) - pd.Timedelta(days=3):
        mpx = mpx.iloc[:-1]
    # 상장 첫 달 월말가는 '상장일~월말'만 담아 반쪽이다 → 각 ETF 첫 관측월은 버린다
    for c in mpx:
        fv = mpx[c].first_valid_index()
        if fv is not None:
            mpx.loc[fv, c] = np.nan
    kospi = pd.read_parquet(krx_path)['KOSPI_종가'].resample('ME').last().reindex(mpx.index)
    k200 = daily[BENCH_ETF].resample('ME').last().reindex(mpx.index) if BENCH_ETF in daily else None
    names = uni['group'] + ' (' + uni['name'] + ')'
    return mpx, kospi, k200, names


def run_one(mpx, L, H, N, cost=0.001, weights_out=None):
    """겹침 보유 모멘텀. 반환: 월간 수익(t 월), 월간 회전율, 매월 선택 종목.
    weights_out(dict)을 주면 {t 월: 그 달 보유 비중}을 채운다 (일별 재계산용)."""
    ret = mpx.pct_change(fill_method=None)
    mom = mpx / mpx.shift(L) - 1
    picks = {}
    for t in mpx.index:
        m = mom.loc[t].dropna()
        # t 시점에 존재하고 L개월 전 가격도 있는 ETF만
        if len(m) < max(MIN_UNIVERSE, N):
            continue
        picks[t] = list(m.nlargest(N).index)
    dates = list(mpx.index)
    out, turn = {}, {}
    prev_w = pd.Series(dtype=float)
    for i, t in enumerate(dates):
        # t 월 수익에 쓰는 묶음: t-1 ... t-H 월말에 만든 것
        cohorts = [picks.get(dates[i - k]) for k in range(1, H + 1) if i - k >= 0]
        if len(cohorts) < H or any(c is None for c in cohorts):
            continue
        w = pd.Series(0.0, index=mpx.columns)
        for c in cohorts:
            w[c] += 1.0 / (H * N)
        r = ret.loc[t, w[w > 0].index]
        # 보유 중 상장폐지 등으로 수익이 비면 0(현금)으로 처리
        gross = float((w[w > 0] * r.fillna(0)).sum())
        tw = float((w - prev_w.reindex(w.index).fillna(0)).abs().sum()) if len(prev_w) else 1.0
        out[t] = gross - cost * tw
        if weights_out is not None:
            weights_out[t] = w
        turn[t] = tw
        prev_w = w
    return pd.Series(out), pd.Series(turn), picks


def stats(r, b):
    df = pd.concat([r, b], axis=1, keys=['s', 'b']).dropna()
    n = len(df)
    yrs = n / 12
    cagr = lambda x: (1 + x).prod() ** (1 / yrs) - 1
    ex = df.s - df.b
    eq = (1 + df.s).cumprod()
    mdd = float((eq / eq.cummax() - 1).min())
    beq = (1 + df.b).cumprod()
    roll = (1 + df.s).rolling(12).apply(np.prod, raw=True) - (1 + df.b).rolling(12).apply(np.prod, raw=True)
    return {
        '전략CAGR': cagr(df.s), '코스피CAGR': cagr(df.b),
        '초과CAGR': cagr(df.s) - cagr(df.b),
        '초과월평균': ex.mean(), 't값': ex.mean() / (ex.std(ddof=1) / np.sqrt(n)) if n > 2 else np.nan,
        '정보비율': ex.mean() / ex.std(ddof=1) * np.sqrt(12),
        '월승률': (ex > 0).mean(), '1년승률': (roll.dropna() > 0).mean(),
        '변동성': df.s.std(ddof=1) * np.sqrt(12),
        'MDD': mdd, '코스피MDD': float((beq / beq.cummax() - 1).min()),
        '개월': n,
    }


def backtest(cost=0.001, verbose=True):
    mpx, kospi, k200, names = load()
    kret = kospi.pct_change(fill_method=None)
    k200ret = k200.pct_change(fill_method=None) if k200 is not None else None
    runs = {}
    for L in LOOKBACKS:
        for H in HOLDS:
            for N in TOPNS:
                runs[(L, H, N)] = run_one(mpx, L, H, N, cost)
    # 공통 기간: 모든 조합이 수익을 갖는 달부터
    start = max(r[0].index.min() for r in runs.values())
    end = min(r[0].index.max() for r in runs.values())
    rows = []
    for (L, H, N), (r, tw, _) in runs.items():
        r = r.loc[start:end]
        st = stats(r, kret.loc[start:end])
        if k200ret is not None:
            st2 = stats(r, k200ret.loc[start:end])
            st['초과CAGR_vsK200'] = st2['초과CAGR']
        st['연회전율'] = tw.loc[start:end].mean() * 12
        rows.append({'L': L, 'H': H, 'N': N, **st})
    res = pd.DataFrame(rows)

    if verbose:
        avail = mpx.notna().sum(axis=1)
        print(f'유니버스 {mpx.shape[1]}개 섹터 ETF:')
        first = mpx.apply(lambda c: c.first_valid_index())
        for c in first.sort_values().index:
            print(f'   {first[c]:%Y-%m}  {names[c]}')
        print(f'\n비교 구간: {start:%Y-%m} ~ {end:%Y-%m} ({res["개월"].iloc[0]}개월), '
              f'그 시작 시점 후보 수 {int(avail.loc[start])}개, 편도비용 {cost:.2%}')
        print('수익은 가격 기준(분배금·배당 미포함), 코스피도 가격지수.\n')
        fmt = res.copy()
        for c in ['전략CAGR', '코스피CAGR', '초과CAGR', '초과CAGR_vsK200', '초과월평균',
                  '월승률', '1년승률', '변동성', 'MDD', '코스피MDD']:
            if c in fmt:
                fmt[c] = (fmt[c] * 100).map(lambda v: f'{v:+.1f}%' if c.startswith('초과') else f'{v:.1f}%')
        fmt['t값'] = fmt['t값'].map('{:.2f}'.format)
        fmt['정보비율'] = fmt['정보비율'].map('{:.2f}'.format)
        fmt['연회전율'] = fmt['연회전율'].map('{:.1f}'.format)
        cols = ['L', 'H', 'N', '전략CAGR', '코스피CAGR', '초과CAGR', 't값', '정보비율',
                '1년승률', 'MDD', '코스피MDD', '연회전율'] + (['초과CAGR_vsK200'] if '초과CAGR_vsK200' in fmt else [])
        print(fmt[cols].to_string(index=False))

        print('\n초과CAGR (%p) 격자 — 행: 관찰기간 L, 열: 보유기간 H')
        for N in TOPNS:
            g = res[res.N == N].pivot(index='L', columns='H', values='초과CAGR') * 100
            print(f'\n  상위 {N}개')
            print(g.round(1).to_string())

        # 현재 신호
        print('\n현재(마지막 완결월) 상위 종목:')
        for L in LOOKBACKS:
            pk = runs[(L, 3, 5)][2]
            if pk:
                t = max(pk)
                print(f'  {L:>2}개월 모멘텀 ({t:%Y-%m}): ' + ', '.join(names[c] for c in pk[t]))

    out = os.path.join(HERE, 'momentum_etf_result.csv')
    res.to_csv(out, index=False, encoding='utf-8-sig')
    if verbose:
        print(f'\n저장: {out}')
    return res


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--collect', action='store_true', help='네이버에서 ETF 수집 후 백테스트')
    ap.add_argument('--cost', type=float, default=0.001, help='편도 거래비용 (기본 0.001 = 0.1%%)')
    a = ap.parse_args()
    if a.collect:
        collect()
    backtest(cost=a.cost)
