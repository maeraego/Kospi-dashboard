# -*- coding: utf-8 -*-
"""
momentum_report.py  —  섹터 ETF 모멘텀 조합별 백테스트 리포트 (momentum_dashboard.html)

    python momentum_report.py          # etf_daily.parquet 이 있어야 한다 (momentum_etf.py --collect)

백테스트 표준 지표 (사용자 지시: 백테스트하면 묻지 않아도 항상 넣는다):
  CAGR · 연변동성 · 샤프 · 소르티노 · MDD · 칼마 · 최장 수중기간 ·
  벤치마크 대비 초과CAGR(코스피·KODEX200·섹터균등) · 정보비율 · t값 · 베타 · 알파 ·
  월승률 · 1년 롤링 승률 · 연회전율 · 기간 분할 성과 · 연도별 수익 ·
  누적수익/낙폭/롤링 초과 차트
무위험금리는 CD91 (전월말 금리/12 를 그 달 수익에 대응).
"""
import json
import os
import sys

import numpy as np
import pandas as pd

import momentum_etf as m

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'momentum_dashboard.html')
P1_END, P2_START = '2018-12-31', '2019-01-01'


def metrics(r, rf, bench):
    """r, rf, bench: 같은 인덱스의 월간 수익."""
    n = len(r)
    yrs = n / 12
    cagr = (1 + r).prod() ** (1 / yrs) - 1
    ex_rf = r - rf
    vol = r.std(ddof=1) * np.sqrt(12)
    down = np.sqrt((np.minimum(ex_rf, 0) ** 2).mean()) * np.sqrt(12)
    eq = (1 + r).cumprod()
    dd = eq / eq.cummax() - 1
    mdd = dd.min()
    # 최장 수중기간: 직전 고점 회복까지 걸린(또는 아직 못 한) 최장 개월
    under, longest = 0, 0
    for v in dd.values:
        under = under + 1 if v < -1e-12 else 0
        longest = max(longest, under)
    bc = (1 + bench).prod() ** (1 / yrs) - 1
    act = r - bench
    cov = np.cov(r - rf, bench - rf, ddof=1)
    beta = cov[0, 1] / cov[1, 1]
    alpha = ((r - rf).mean() - beta * (bench - rf).mean()) * 12
    roll = ((1 + r).rolling(12).apply(np.prod, raw=True)
            - (1 + bench).rolling(12).apply(np.prod, raw=True)).dropna()
    return {
        'cagr': cagr, 'vol': vol,
        'sharpe': ex_rf.mean() * 12 / vol if vol else np.nan,
        'sortino': ex_rf.mean() * 12 / down if down else np.nan,
        'mdd': mdd, 'calmar': cagr / abs(mdd) if mdd < 0 else np.nan,
        'under': longest,
        'ex': cagr - bc,
        'ir': act.mean() / act.std(ddof=1) * np.sqrt(12) if act.std() > 0 else np.nan,
        't': act.mean() / (act.std(ddof=1) / np.sqrt(n)) if act.std() > 0 else np.nan,
        'beta': beta, 'alpha': alpha,
        'win_m': (act > 0).mean(), 'win_y': (roll > 0).mean() if len(roll) else np.nan,
    }


def cagr(x):
    return (1 + x).prod() ** (12 / len(x)) - 1


def build():
    mpx, kospi, k200, names = m.load()
    rf_all = pd.read_parquet(os.path.join(HERE, 'ecos_monthly.parquet'))['CD91']
    rf_all.index = rf_all.index + pd.offsets.MonthEnd(0)
    rf_m = (rf_all.reindex(mpx.index).ffill().shift(1) / 100 / 12)

    ret = mpx.pct_change(fill_method=None)
    bench = {
        'KOSPI': kospi.pct_change(fill_method=None),
        'KODEX200': k200.pct_change(fill_method=None),
        '섹터균등': ret.mean(axis=1),
    }
    runs = {(L, H, N): m.run_one(mpx, L, H, N) for L in m.LOOKBACKS for H in m.HOLDS for N in m.TOPNS}
    S = max(r[0].index.min() for r in runs.values())
    E = min(r[0].index.max() for r in runs.values())
    idx = mpx.loc[S:E].index
    rf = rf_m.loc[idx].fillna(0)
    kos = bench['KOSPI'].loc[idx]

    def full(r, tw=None):
        d = metrics(r, rf, kos)
        d['ex_k200'] = cagr(r) - cagr(bench['KODEX200'].loc[idx])
        d['ex_ew'] = cagr(r) - cagr(bench['섹터균등'].loc[idx])
        d['ex_p1'] = cagr(r.loc[:P1_END]) - cagr(kos.loc[:P1_END])
        d['ex_p2'] = cagr(r.loc[P2_START:]) - cagr(kos.loc[P2_START:])
        d['turn'] = float(tw.loc[idx].mean() * 12) if tw is not None else np.nan
        yr = (1 + r).groupby(r.index.year).prod() - 1
        d['best_y'], d['worst_y'] = yr.max(), yr.min()
        return d

    rows, series = [], {}
    for (L, H, N), (r, tw, picks) in runs.items():
        r = r.loc[idx]
        key = f'{L}-{H}-{N}'
        series[key] = r.round(6).tolist()
        rows.append({'key': key, 'L': L, 'H': H, 'N': N, **full(r, tw)})
    brows = []
    for b, br in bench.items():
        brows.append({'key': b, **full(br.loc[idx].fillna(0))})
    # 분할 기간 경계 표기
    p1 = f'{S:%Y.%m}~2018.12'
    p2 = f'2019.01~{E:%Y.%m}'

    annual = {}
    for k, v in list(series.items()):
        s = pd.Series(v, idx)
        annual[k] = ((1 + s).groupby(s.index.year).prod() - 1).round(5).tolist()
    for b in bench:
        s = bench[b].loc[idx].fillna(0)
        annual[b] = ((1 + s).groupby(s.index.year).prod() - 1).round(5).tolist()
    years = sorted(set(idx.year))

    picks_now = {}
    for L in m.LOOKBACKS:
        pk = runs[(L, m.HOLDS[0], max(m.TOPNS))][2]
        t = max(pk)
        picks_now[str(L)] = {'date': f'{t:%Y-%m}', 'names': [names[c] for c in pk[t]]}
    first = mpx.apply(lambda c: c.first_valid_index())
    uni = [{'name': names[c], 'from': f'{first[c]:%Y-%m}'} for c in first.sort_values().index]

    clean = lambda d: {k: (None if isinstance(v, float) and not np.isfinite(v) else
                           (round(v, 5) if isinstance(v, float) else v)) for k, v in d.items()}
    data = {
        'dates': [f'{d:%Y-%m}' for d in idx],
        'series': series,
        'bench': {b: bench[b].loc[idx].fillna(0).round(6).tolist() for b in bench},
        'rows': [clean(r) for r in rows], 'brows': [clean(r) for r in brows],
        'annual': annual, 'years': years, 'picks': picks_now, 'universe': uni,
        'Ls': list(m.LOOKBACKS), 'Hs': list(m.HOLDS), 'Ns': list(m.TOPNS), 'p1': p1, 'p2': p2, 'start': f'{S:%Y.%m}', 'end': f'{E:%Y.%m}',
        'n_start': int(mpx.loc[S].notna().sum()), 'n_end': int(mpx.loc[E].notna().sum()),
        'built': pd.Timestamp.now(tz='Asia/Seoul').strftime('%Y-%m-%d %H:%M KST'),
    }
    js = json.dumps(data, ensure_ascii=False, default=float).replace('</', '<\\/')
    tpl = open(os.path.join(HERE, 'momentum_template.html'), encoding='utf-8').read()
    html = tpl.replace('/*__DATA__*/null', js)
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write(html)
    best = max(rows, key=lambda r: r['sharpe'])
    print(f'저장: {OUT}  ({S:%Y-%m}~{E:%Y-%m}, {len(rows)}조합)')
    print(f'샤프 최고: {best["key"]}  샤프 {best["sharpe"]:.2f}  CAGR {best["cagr"]:.1%}  MDD {best["mdd"]:.1%}')
    for b in brows:
        print(f'  {b["key"]:<8} CAGR {b["cagr"]:.1%}  샤프 {b["sharpe"]:.2f}  소르티노 {b["sortino"]:.2f}  MDD {b["mdd"]:.1%}')
    return data


if __name__ == '__main__':
    build()
