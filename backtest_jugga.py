"""
'주가누르기 방지법' 수혜주 스크리닝 + 20년 백테스트
=====================================================

가설(투자 논리)
  오너 일가는 상속·증여세를 '시가'로 내기 때문에 주가가 낮을수록 세금이 준다.
  → 저PBR·지주사·오너 지배 기업은 주가를 눌러둘 유인이 있었다.
  '주가누르기 방지법'(PBR 1배 미만 상장사는 시가 대신 순자산가치로 평가하는 상증세법 개정 등)이
  시행되면 이 유인이 사라지므로, 가장 많이 눌려 있던(순자산 대비 가장 싼) 종목이 수혜를 본다.

주의: 법 자체는 최근(2025~) 이슈라 20년 백테스트는 '법의 효과'가 아니라
  '저PBR(지주사) 팩터가 과거 20년간 돈이 됐는가'를 재는 것이다. 이 점을 결과 해석에 반드시 반영할 것.

데이터: pykrx (KRX 로그인 필요 — .env 의 KRX_ID / KRX_PW, collect_krx.py 와 동일).
  KRX는 해외 IP를 차단하므로 **한국 IP의 로컬 PC에서만** 돌아간다.
  - 리밸런싱 시점 PBR/PER/배당수익률: get_market_fundamental(날짜, market='ALL')
  - 시가총액:                         get_market_cap(날짜, market='ALL')
  - 월간 수익률(수정주가):            get_market_price_change(월초, 월말, market='ALL')
    → 기간 중 상장폐지 종목은 pykrx가 −100%로 넣어준다(생존편향 없음, 보수적).
  모든 원자료는 jugga_cache/ 에 캐시 → 두 번째 실행부터는 KRX 호출 없음.

포트폴리오 (매년 5월 말 리밸런싱, 20종목 동일가중, 월간 재조정)
  A  저PBR 지주사 20      : 지주사(이름에 홀딩스/지주/Holdings 또는 알려진 지주사) 중 PBR 낮은 순
  B  저PBR 흑자배당 20    : 전체 보통주 중 PER>0·배당>0, PBR 낮은 순
  C  A∪B 점수형 20        : PBR 순위 + 지주사 가점 + 배당 가점 (현재 스크리닝 기본값)
  비교: KOSPI 지수(krx_monthly.parquet), 유니버스 동일가중(같은 필터, 팩터 없음)

  5월 말을 쓰는 이유: KRX의 PBR은 직전 사업연도 결산 BPS 기준인데 사업보고서가 3월 말 제출이라
  그 전에 리밸런싱하면 아직 공시 안 된 BPS를 쓰는 룩어헤드가 생긴다.

한계
  - 수익률은 가격수익(배당 미포함). 저PBR·고배당 쪽이 배당을 더 받으므로 전략에 불리한 방향의 오차.
  - 최대주주 지분율·오너 연령(상속 임박도)은 KRX에 없다(DART 필요) — 이 스크립트는 반영 못 함.
  - 지주사 판정은 종목명 + 고정 목록이라 과거 시점에 완벽하지 않다.
  - 거래비용: 리밸런싱 시 편도 0.25%(왕복 0.5%) 차감.

사용
  python backtest_jugga.py                 # 2006-05 ~ 현재, 스크리닝 + 백테스트 + HTML
  python backtest_jugga.py --start 2006 --n 20 --min-cap-pct 0.4
  python backtest_jugga.py --screen-only   # 오늘 기준 20종목만
결과: jugga_screen.csv, jugga_backtest.csv, jugga_report.html
"""
import os
import sys
import time
import argparse
from datetime import datetime

import numpy as np
import pandas as pd

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.environ.get('JUGGA_CACHE') or os.path.join(HERE, 'jugga_cache')

# 이름에 '지주/홀딩스'가 없지만 지주회사(또는 사실상 지주) 체제인 상장사
KNOWN_HOLDCO = {
    '003550': 'LG', '034730': 'SK', '078930': 'GS', '001040': 'CJ', '000880': '한화',
    '006260': 'LS', '000150': '두산', '180640': '한진칼', '002020': '코오롱', '004800': '효성',
    '028260': '삼성물산', '012630': 'HDC', '267250': 'HD현대', '402340': 'SK스퀘어',
    '006120': 'SK디스커버리', '000210': 'DL',
}
HOLDCO_WORDS = ('홀딩스', '지주', 'Holdings', 'HOLDINGS')
EXCLUDE_WORDS = ('스팩', '리츠', '인프라', '기업인수', 'ETN', '맥쿼리')
FEE_ONE_WAY = 0.0025


# ───────────────────────── 데이터 ─────────────────────────
def _login():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(HERE, '.env'))
    except Exception:
        pass
    if not os.environ.get('KRX_ID'):
        print('[경고] .env 에 KRX_ID/KRX_PW 없음 — KRX가 로그인을 요구하면 실패합니다.')
    from pykrx import stock
    return stock


def _cached(name, fn, retries=3):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name + '.parquet')
    if os.path.exists(path):
        return pd.read_parquet(path)
    for k in range(retries):
        try:
            df = fn()
            break
        except Exception as e:
            msg = str(e)
            if '패스워드' in msg or 'password' in msg.lower():
                print('[중단] KRX 비밀번호 만료 — 재시도하지 않습니다(계정 잠김 위험).')
                raise
            print(f'  [{name}] 실패 {k + 1}/{retries}: {msg[:120]}')
            time.sleep(3 * (k + 1))
    else:
        raise RuntimeError(f'{name} 수집 실패')
    if df is None or len(df) == 0:
        raise RuntimeError(f'{name}: 빈 응답 (휴장일이거나 KRX 오류) — 캐시하지 않음')
    df = df.copy()
    df.index = df.index.astype(str)
    df.to_parquet(path)
    time.sleep(0.4)
    return df


def business_days():
    """로컬 krx_daily.parquet 의 거래일 목록을 쓴다 (KRX 호출 절약)."""
    d = pd.read_parquet(os.path.join(HERE, 'krx_daily.parquet'))
    return pd.DatetimeIndex(sorted(d.index))


def month_ends(bdays, start, end):
    s = pd.Series(bdays, index=bdays)
    me = s.groupby([bdays.year, bdays.month]).max()
    me = pd.DatetimeIndex(me.values)
    return me[(me >= start) & (me <= end)]


def snapshot(stock, d):
    """리밸런싱 시점의 전종목 스냅샷: 종목명·PBR·PER·DIV·시총."""
    ds = d.strftime('%Y%m%d')
    f = _cached(f'fund_{ds}', lambda: stock.get_market_fundamental(ds, market='ALL'))
    c = _cached(f'cap_{ds}', lambda: stock.get_market_cap(ds, market='ALL'))
    df = f[['PBR', 'PER', 'DIV', 'BPS']].join(c[['시가총액', '종가']], how='inner')
    return df


def month_return(stock, prev_me, me, bdays):
    """prev_me 종가 → me 종가 수익률. 시작일=prev_me 다음 거래일(KRX 기준가=전일종가)."""
    nxt = bdays[bdays > prev_me][0]
    a, b = nxt.strftime('%Y%m%d'), me.strftime('%Y%m%d')
    df = _cached(f'chg_{a}_{b}',
                 lambda: stock.get_market_price_change(a, b, market='ALL'))
    r = df['종가'] / df['시가'].replace(0, np.nan) - 1
    r[df['종가'] == 0] = -1.0                       # 상장폐지
    return r, df['종목명']


def names_at(stock, d, bd):
    """d 시점 종목명 — 직전 약 한 달 등락률 표에서 가져온다(상폐 종목 이름도 남아 있음)."""
    prev = bd[bd <= d - pd.Timedelta(days=28)][-1]
    _, names = month_return(stock, prev, d, bd)
    return names


# ───────────────────────── 스크리닝 ─────────────────────────
def is_holdco(tk, name):
    return tk in KNOWN_HOLDCO or any(w in str(name) for w in HOLDCO_WORDS)


def universe(snap, names, min_cap_pct):
    df = snap.copy()
    df['종목명'] = names.reindex(df.index)
    df = df[df.index.str[-1] == '0']                            # 보통주만
    df = df[~df['종목명'].fillna('').str.contains('|'.join(EXCLUDE_WORDS))]
    df = df[(df['PBR'] > 0) & (df['시가총액'] > 0)]
    cut = df['시가총액'].quantile(min_cap_pct)                    # 시점별 하위 시총 제외(유동성)
    df = df[df['시가총액'] >= cut]
    df['지주사'] = [is_holdco(t, n) for t, n in zip(df.index, df['종목명'])]
    return df


def pick(df, mode, n):
    if mode == 'A':
        s = df[df['지주사'] & (df['PER'] > 0)]
        return s.nsmallest(n, 'PBR')
    if mode == 'B':
        s = df[(df['PER'] > 0) & (df['DIV'] > 0)]
        return s.nsmallest(n, 'PBR')
    # C: 점수형 — PBR 백분위(낮을수록 좋음) + 지주사 가점 + 배당 가점, 적자 제외
    s = df[df['PER'] > 0].copy()
    s['점수'] = (1 - s['PBR'].rank(pct=True)) + 0.25 * s['지주사'] \
        + 0.15 * s['DIV'].rank(pct=True)
    return s.nlargest(n, '점수')


# ───────────────────────── 백테스트 ─────────────────────────
def stats(r):
    r = r.dropna()
    eq = (1 + r).cumprod()
    yrs = len(r) / 12
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(12)
    mdd = (eq / eq.cummax() - 1).min()
    return dict(CAGR=cagr, 변동성=vol, 샤프=(r.mean() * 12) / vol if vol else np.nan,
                MDD=mdd, 누적=eq.iloc[-1] - 1, 개월=len(r))


def run(args):
    stock = _login()
    bd = business_days()
    end = bd[-1]
    start = pd.Timestamp(f'{args.start}-05-01')
    mes = month_ends(bd, start, end)
    # 진행 중인 당월은 제외(반쪽 수익률 방지) — 마지막 월말이 bd[-1]이고 그 달이 안 끝났을 수 있음
    if mes[-1] == end and end.month == datetime.today().month and end.year == datetime.today().year:
        mes = mes[:-1]
    reb = [d for d in mes if d.month == args.rebal_month]
    print(f'기간 {mes[0].date()} ~ {mes[-1].date()}  ·  리밸런싱 {len(reb)}회  ·  {len(mes) - 1}개월')

    hold = {m: None for m in 'ABC'}
    hold_u = None
    rows = []
    for i in range(1, len(mes)):
        prev_me, me = mes[i - 1], mes[i]
        if prev_me in reb or hold['A'] is None:
            snap = snapshot(stock, prev_me)
            names = names_at(stock, prev_me, bd)
            uni = universe(snap, names, args.min_cap_pct)
            new = {m: list(pick(uni, m, args.n).index) for m in 'ABC'}
            turn = {}
            for m in 'ABC':
                old = set(hold[m] or [])
                turn[m] = 1.0 if not old else len(set(new[m]) - old) / args.n
                hold[m] = new[m]
            hold_u = list(uni.index)
            print(f'  {prev_me.date()} 리밸런싱: 유니버스 {len(uni)} · 지주사 {int(uni["지주사"].sum())}'
                  f' · A {len(hold["A"])}종목 PBR중앙 {uni.loc[hold["A"], "PBR"].median():.2f}')
        else:
            turn = {m: 0.0 for m in 'ABC'}
        r, _ = month_return(stock, prev_me, me, bd)
        row = {'date': me}
        for m in 'ABC':
            rr = r.reindex(hold[m])
            rr = rr.fillna(0.0)          # 등락률 표에 없는 종목(거래정지 등)은 0으로
            row[m] = rr.mean() - 2 * FEE_ONE_WAY * turn[m]
            # 상장폐지된 종목은 다음 달부터 빼고 남은 종목에 동일가중
            hold[m] = [t for t in hold[m] if r.get(t, 0) > -1]
        row['유니버스EW'] = r.reindex(hold_u).fillna(0).mean()
        rows.append(row)

    bt = pd.DataFrame(rows).set_index('date')

    # 자가검증: 월간 수익률을 이어붙인 값 = 같은 구간 한 번에 조회한 값 이어야 한다.
    # 다르면 KRX '기준가' 해석(시작일 전일종가)이 틀려 날짜가 겹치거나 빠진 것.
    try:
        a, b = mes[-13], mes[-1]
        chain = 1.0
        for k in range(len(mes) - 12, len(mes)):
            chain *= 1 + month_return(stock, mes[k - 1], mes[k], bd)[0].get('005930', np.nan)
        whole = month_return(stock, a, b, bd)[0].get('005930', np.nan)
        gap = chain - 1 - whole
        print(f'[검증] 삼성전자 12개월: 월간 연결 {chain - 1:+.2%} vs 일괄 {whole:+.2%} '
              f'→ {"OK" if abs(gap) < 0.01 else "★불일치 — 월간 수익률 기준일 점검 필요"}')
    except Exception as e:
        print(f'[검증] 생략: {e}')
    km = pd.read_parquet(os.path.join(HERE, 'krx_monthly.parquet'))['KOSPI_종가']
    km.index = pd.to_datetime(km.index).to_period('M')
    bt['KOSPI'] = km.pct_change().reindex(bt.index.to_period('M')).values
    return bt


def screen_now(args):
    stock = _login()
    bd = business_days()
    d = bd[-1]
    snap = snapshot(stock, d)
    names = names_at(stock, d, bd)
    uni = universe(snap, names, args.min_cap_pct)
    out = pick(uni, 'C', args.n).copy()
    out['시총(억)'] = (out['시가총액'] / 1e8).round(0)
    out['순자산할인'] = (1 - out['PBR']).round(2)
    cols = ['종목명', '지주사', 'PBR', 'PER', 'DIV', '시총(억)', '순자산할인', '점수']
    out = out[cols]
    out.index.name = '티커'
    print(f'\n=== {d.date()} 기준 주가누르기 방지법 수혜 후보 {len(out)}종목 (C 점수형) ===')
    print(out.to_string())
    out.to_csv(os.path.join(HERE, 'jugga_screen.csv'), encoding='utf-8-sig')
    return out, d


# ───────────────────────── 리포트 ─────────────────────────
def report(bt, scr, scr_date):
    names = {'A': 'A 저PBR 지주사20', 'B': 'B 저PBR 흑자배당20', 'C': 'C 점수형20',
             '유니버스EW': '유니버스 동일가중', 'KOSPI': 'KOSPI 지수'}
    st = pd.DataFrame({names[k]: stats(bt[k]) for k in names}).T
    yr = (1 + bt).groupby(bt.index.year).prod() - 1
    print('\n=== 성과 요약 (가격수익, 배당 제외, 거래비용 차감) ===')
    print(st.to_string(float_format=lambda x: f'{x:,.3f}'))
    print('\n=== 연도별 수익률 ===')
    print((yr * 100).round(1).to_string())
    for k in 'ABC':
        ex = (bt[k] - bt['KOSPI']).dropna()
        win = (yr[k] > yr['KOSPI']).mean()
        print(f'{names[k]}: KOSPI 대비 월평균 초과 {ex.mean() * 100:+.2f}%p '
              f'(t={ex.mean() / ex.std() * np.sqrt(len(ex)):.2f}), 연도 승률 {win:.0%}')
    bt.to_csv(os.path.join(HERE, 'jugga_backtest.csv'), encoding='utf-8-sig')

    # 자체완결 HTML (외부 라이브러리 없음)
    eq = (1 + bt.fillna(0)).cumprod()
    W, H, P = 900, 360, 50
    lo, hi = np.log(eq.min().min()), np.log(eq.max().max())
    xs = np.linspace(P, W - 10, len(eq))
    colors = {'A': '#f5a623', 'B': '#4a90e2', 'C': '#e74c3c', '유니버스EW': '#7f8c8d', 'KOSPI': '#2ecc71'}
    paths = []
    for k, c in colors.items():
        ys = H - P - (np.log(eq[k]) - lo) / (hi - lo) * (H - 2 * P)
        pts = ' '.join(f'{x:.1f},{y:.1f}' for x, y in zip(xs, ys))
        paths.append(f'<polyline fill="none" stroke="{c}" stroke-width="2" points="{pts}"/>'
                     f'<text x="{xs[-1] - 4:.0f}" y="{ys.iloc[-1]:.0f}" fill="{c}" font-size="11" '
                     f'text-anchor="end">{names[k]} ×{eq[k].iloc[-1]:.1f}</text>')
    years = sorted(set(eq.index.year))
    ticks = ''.join(
        f'<text x="{xs[list(eq.index.year).index(y)]:.0f}" y="{H - 30}" fill="#888" font-size="10">{y}</text>'
        for y in years[::2])
    svg = f'<svg viewBox="0 0 {W} {H}" width="100%">{ticks}{"".join(paths)}</svg>'
    fmt = {'CAGR': '{:.1%}', '변동성': '{:.1%}', '샤프': '{:.2f}', 'MDD': '{:.1%}', '누적': '{:.0%}', '개월': '{:.0f}'}
    st_html = st.apply(lambda col: col.map(lambda v, f=fmt[col.name]: f.format(v))).to_html()
    yr_html = (yr.rename(columns=names) * 100).round(1).to_html()
    scr_html = scr.to_html(float_format=lambda x: f'{x:.2f}') if scr is not None else ''
    html = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>주가누르기 방지법 백테스트</title>
<style>body{{background:#111;color:#ddd;font-family:Consolas,'Malgun Gothic',monospace;margin:16px}}
table{{border-collapse:collapse;font-size:12px;margin:8px 0}}td,th{{border:1px solid #333;padding:3px 8px;text-align:right}}
h2{{color:#f5a623;font-size:16px}}.note{{color:#999;font-size:12px;max-width:900px}}</style></head><body>
<h2>주가누르기 방지법 수혜주 — 저PBR·지주사 팩터 백테스트</h2>
<p class="note">매년 {bt.index[0].year}부터 5월 말 리밸런싱 · 20종목 동일가중 · 상폐 −100% 반영 · 왕복 0.5% 비용 ·
가격수익(배당 제외) · 로그 스케일. 법은 2025년~ 이슈이므로 과거 성과는 '법의 효과'가 아니라 '저PBR 팩터'의 성과다.</p>
{svg}<h2>성과 요약</h2>{st_html}<h2>연도별 수익률(%)</h2>{yr_html}
<h2>현재 스크리닝 ({scr_date.date() if scr_date is not None else ''})</h2>{scr_html}
<p class="note">투자권유 아님. 최대주주 지분율·오너 연령은 미반영(DART 필요).</p></body></html>"""
    with open(os.path.join(HERE, 'jugga_report.html'), 'w', encoding='utf-8') as f:
        f.write(html)
    print('\n저장: jugga_screen.csv, jugga_backtest.csv, jugga_report.html')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', type=int, default=2006)
    ap.add_argument('--n', type=int, default=20)
    ap.add_argument('--rebal-month', type=int, default=5)
    ap.add_argument('--min-cap-pct', type=float, default=0.4,
                    help='시점별 시가총액 하위 몇 %%를 유동성 때문에 제외할지 (0.4=하위 40%% 제외)')
    ap.add_argument('--screen-only', action='store_true')
    args = ap.parse_args()
    scr, d = screen_now(args)
    if args.screen_only:
        return
    bt = run(args)
    report(bt, scr, d)


if __name__ == '__main__':
    main()
