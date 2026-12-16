# -*- coding: utf-8 -*-
"""
momentum_report.py  —  섹터 ETF 모멘텀 조합별 백테스트 리포트 (momentum_dashboard.html)

    python momentum_report.py          # etf_daily.parquet 이 있어야 한다 (momentum_etf.py --collect)

백테스트 표준 지표 (사용자 지시: 백테스트하면 묻지 않아도 항상 넣는다):
  CAGR · 연변동성 · 샤프 · 소르티노 · MDD(일별) · 칼마 · 최장 수중기간 ·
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


# ── 추세 필터 (코스피 일별 종가 vs MA40) ─────────────────────────────
# 'KOSPI 추세추종 전략 분석'(artifact '코스피·코스닥 추세추종 비교')과 같은 정의:
#   종가 > 40일 이동평균이면 보유, 아래면 이탈. 신호 당일 종가 체결 → 다음 날 수익부터.
# 실제 ETF: 보유 = 모멘텀 섹터 ETF 바스켓, 숏 = KODEX 인버스(114800), 현금 = CD91 이자.
MODES = [('N', '필터 없음'), ('C', 'MA40 롱/현금'), ('H', 'MA40 롱/숏½')]
MA_N = 40
COST = 0.001   # 편도, 모멘텀 본체와 같게 (기존 추세 분석은 0.05%)


def overlay(port, mode, pos, rf_d, inv_r, first_day, tw_day=None):
    """일별 모멘텀(또는 지수) 수익 port 에 추세 필터를 씌운다.
    pos: 전일 종가 기준 신호(True=추세 위). 반환: 일별 수익, 노출, 회전합계."""
    on = pos.values.astype(bool)
    if mode == 'N':
        e = np.ones(len(port))
    elif mode == 'C':
        e = np.where(on, 1.0, 0.0)
    else:
        e = np.where(on, 1.0, -0.5)
    r = np.where(e == 1.0, port.values,
                 np.where(e == 0.0, rf_d, 0.5 * inv_r + 0.5 * rf_d))
    e_prev = np.concatenate([[e[0]], e[:-1]])
    de = np.abs(e - e_prev)                      # 전환 비용 (롱↔현금 1, 롱↔숏½ 1.5)
    reb = np.zeros(len(e))
    if tw_day is not None:                        # 월초 리밸런싱은 계속 보유 중일 때만
        reb = np.where(first_day & (e == 1.0) & (e_prev == 1.0), tw_day, 0.0)
    r = r - COST * (de + reb)
    return pd.Series(r, port.index), e, float(de.sum() + reb.sum())


def daily_mdd(r):
    eq = (1 + r).cumprod()
    return float((eq / eq.cummax() - 1).min())


def build():
    mpx, kospi, k200, names = m.load()
    daily = pd.read_parquet(m.ETF_PATH).sort_index()
    kd = pd.read_parquet(m.KRX_PATH)['KOSPI_종가'].dropna()
    rf_all = pd.read_parquet(os.path.join(HERE, 'ecos_monthly.parquet'))['CD91']
    rf_all.index = rf_all.index + pd.offsets.MonthEnd(0)
    rf_m = (rf_all.reindex(mpx.index).ffill().shift(1) / 100 / 12)

    ret = mpx.pct_change(fill_method=None)
    runs, W = {}, {}
    for L in m.LOOKBACKS:
        for H in m.HOLDS:
            for N in m.TOPNS:
                W[(L, H, N)] = {}
                runs[(L, H, N)] = m.run_one(mpx, L, H, N, weights_out=W[(L, H, N)])
    S = max(r[0].index.min() for r in runs.values())
    E = min(r[0].index.max() for r in runs.values())
    idx = mpx.loc[S:E].index
    rf = rf_m.loc[idx].fillna(0)

    # 일별 축: 비교 구간 첫 달 1일 ~ 마지막 완결월 말
    days = daily.index[(daily.index > idx[0] - pd.offsets.MonthEnd(1)) & (daily.index <= E)]
    lbl = days + pd.offsets.MonthEnd(0)
    first_day = np.r_[True, lbl[1:] != lbl[:-1]]
    Rd = daily[mpx.columns].pct_change(fill_method=None).reindex(days).fillna(0)
    rf_d = rf_m.reindex(lbl).fillna(0).values * 12 / 252
    inv_r = daily[m.INVERSE_ETF].pct_change(fill_method=None).reindex(days).fillna(0).values
    k200_d = daily[m.BENCH_ETF].pct_change(fill_method=None).reindex(days).fillna(0)
    u = kd.index.union(days)
    kos_d = kd.reindex(u).ffill().pct_change(fill_method=None).reindex(days).fillna(0)
    ma = kd.rolling(MA_N).mean()
    sig = (kd > ma)
    pos = sig.reindex(u).ffill().shift(1).reindex(days).fillna(True)
    # 섹터 균등: 그 달 월간 수익이 있는 ETF 균등
    elig = ret.notna().loc[idx]
    ew_w = elig.div(elig.sum(axis=1), axis=0)
    ew_d = pd.Series((ew_w.reindex(lbl).values * Rd.values).sum(1), days)

    to_m = lambda r: ((1 + r).groupby(lbl).prod() - 1).set_axis(idx)
    yrs = len(idx) / 12

    def full(r_m, r_d, bench_m):
        d = metrics(r_m, rf, bench_m['KOSPI'])
        d['mdd'] = daily_mdd(r_d)
        d['calmar'] = d['cagr'] / abs(d['mdd']) if d['mdd'] < 0 else None
        d['ex_k200'] = cagr(r_m) - cagr(bench_m['KODEX200'])
        d['ex_ew'] = cagr(r_m) - cagr(bench_m['섹터균등'])
        kos = bench_m['KOSPI']
        d['ex_p1'] = cagr(r_m.loc[:P1_END]) - cagr(kos.loc[:P1_END])
        d['ex_p2'] = cagr(r_m.loc[P2_START:]) - cagr(kos.loc[P2_START:])
        yr = (1 + r_m).groupby(r_m.index.year).prod() - 1
        d['best_y'], d['worst_y'] = yr.max(), yr.min()
        return d

    bench_d = {'KOSPI': kos_d, 'KODEX200': k200_d, '섹터균등': ew_d}
    bench_m = {k: to_m(v) for k, v in bench_d.items()}
    brows, bench_extra = [], {}
    for b in ['KOSPI', 'KODEX200', '섹터균등']:
        brows.append({'key': b, 'mode': 'N', **full(bench_m[b], bench_d[b], bench_m),
                      'inmkt': 1.0, 'sw': 0.0, 'turn': None})
    for mo in ('C', 'H'):
        rd, e, tot = overlay(k200_d, mo, pos, rf_d, inv_r, first_day)
        rm = to_m(rd)
        bench_extra[f'KODEX200|{mo}'] = rm
        brows.append({'key': f'KODEX200|{mo}', 'mode': mo, **full(rm, rd, bench_m),
                      'inmkt': float((e == 1).mean()), 'sw': float((np.diff(e) != 0).sum() / yrs),
                      'turn': tot / yrs})

    rows, series, annual = [], {mo: {} for mo, _ in MODES}, {mo: {} for mo, _ in MODES}
    yearly = lambda s: ((1 + s).groupby(s.index.year).prod() - 1).round(5).tolist()
    for (L, H, N), (r, tw, picks) in runs.items():
        key = f'{L}-{H}-{N}'
        Wm = pd.DataFrame(W[(L, H, N)]).T.reindex(idx).fillna(0)[mpx.columns]
        port = pd.Series((Wm.reindex(lbl).values * Rd.values).sum(1), days)
        tw_day = tw.reindex(lbl).fillna(0).values
        for mo, _ in MODES:
            rd, e, tot = overlay(port, mo, pos, rf_d, inv_r, first_day, tw_day)
            rm = to_m(rd)
            series[mo][key] = rm.round(6).tolist()
            annual[mo][key] = yearly(rm)
            rows.append({'key': key, 'mode': mo, 'L': L, 'H': H, 'N': N, **full(rm, rd, bench_m),
                         'inmkt': float((e == 1).mean()), 'sw': float((np.diff(e) != 0).sum() / yrs),
                         'turn': tot / yrs})
    p1 = f'{S:%Y.%m}~2018.12'
    p2 = f'2019.01~{E:%Y.%m}'
    bench_all = {**bench_m, **bench_extra}
    years = sorted(set(idx.year))

    picks_now = {}
    for L in m.LOOKBACKS:
        pk = runs[(L, m.HOLDS[0], max(m.TOPNS))][2]
        t = max(pk)
        picks_now[str(L)] = {'date': f'{t:%Y-%m}', 'names': [names[c] for c in pk[t]]}
    first = mpx.apply(lambda c: c.first_valid_index())
    uni = [{'name': names[c], 'from': f'{first[c]:%Y-%m}'} for c in first.sort_values().index]
    last = kd.index[-1]
    sig_now = {'date': f'{last:%Y-%m-%d}', 'px': round(float(kd.iloc[-1]), 2), 'ma': round(float(ma.iloc[-1]), 2),
               'on': bool(sig.iloc[-1]), 'since': None,
               'inmkt': float(pos.mean())}
    flips = sig[sig != sig.shift()].index
    sig_now['since'] = f'{flips[-1]:%Y-%m-%d}' if len(flips) else None

    clean = lambda d: {k: (None if isinstance(v, float) and not np.isfinite(v) else
                           (round(v, 5) if isinstance(v, float) else v)) for k, v in d.items()}
    data = {
        'dates': [f'{d:%Y-%m}' for d in idx],
        'modes': MODES, 'series': series,
        'bench': {b: v.fillna(0).round(6).tolist() for b, v in bench_all.items()},
        'rows': [clean(r) for r in rows], 'brows': [clean(r) for r in brows],
        'annual': annual, 'bannual': {b: yearly(v) for b, v in bench_all.items()},
        'years': years, 'picks': picks_now, 'universe': uni, 'sig': sig_now, 'ma_n': MA_N,
        'Ls': list(m.LOOKBACKS), 'Hs': list(m.HOLDS), 'Ns': list(m.TOPNS), 'p1': p1, 'p2': p2,
        'start': f'{S:%Y.%m}', 'end': f'{E:%Y.%m}',
        'n_start': int(mpx.loc[S].notna().sum()), 'n_end': int(mpx.loc[E].notna().sum()),
        'built': pd.Timestamp.now(tz='Asia/Seoul').strftime('%Y-%m-%d %H:%M KST'),
    }
    js = json.dumps(data, ensure_ascii=False, default=float).replace('</', '<\\/')
    tpl = open(os.path.join(HERE, 'momentum_template.html'), encoding='utf-8').read()
    html = tpl.replace('/*__DATA__*/null', js)
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f'저장: {OUT}  ({S:%Y-%m}~{E:%Y-%m}, {len(rows) // len(MODES)}조합 x {len(MODES)}필터)')
    for mo, lab in MODES:
        rs = [r for r in rows if r['mode'] == mo]
        best = max(rs, key=lambda r: r['sharpe'])
        print(f'[{lab}] 샤프 최고 {best["key"]}: CAGR {best["cagr"]:.1%} 샤프 {best["sharpe"]:.2f} '
              f'소르티노 {best["sortino"]:.2f} MDD(일별) {best["mdd"]:.1%} | 평균 샤프 {np.mean([r["sharpe"] for r in rs]):.2f}')
    for b in brows:
        print(f'  {b["key"]:<12} CAGR {b["cagr"]:.1%}  샤프 {b["sharpe"]:.2f}  소르티노 {b["sortino"]:.2f}  MDD(일별) {b["mdd"]:.1%}')
    return data


if __name__ == '__main__':
    build()
