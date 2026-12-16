# -*- coding: utf-8 -*-
"""
check_validity.py — 퀀트 전략의 '유효기간' 진단 (2026-12-16)

질문 두 개:
  ① 신호의 유효기간: 오늘 읽은 신호가 몇 개월 뒤 수익까지 설명하나, 몇 개월 묵혀도 쓸 만한가
  ② 전략의 유효기간: 시대가 지나며 엣지가 줄고 있나 (알파 소멸)

대상:
  A. 레짐 점수 (워크포워드 _wf_decisions — 학습 s ≤ t−12, 룩어헤드 없음) · 코스피/코스닥
  B. 섹터 ETF 모멘텀 (momentum_etf.py 유니버스) · 6-3-3 + 코스피 MA40 필터

산출: validity_data.json → validity_report.html (템플릿 validity_template.html)
주의: build_dashboard 를 import 하면 dashboard.html/proj_history.json 이 다시 써진다 → 끝나고 되돌릴 것.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
COST = 0.0015


def tstat(ic, n):
    n = max(n, 3)
    return ic * np.sqrt(n - 2) / np.sqrt(max(1e-12, 1 - ic ** 2))


def perf(x, rf, bench=None):
    x = x.dropna(); rf = rf.reindex(x.index).fillna(0)
    yrs = len(x) / 12
    eq = (1 + x).cumprod()
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    ex = x - rf
    vol = x.std(ddof=1) * np.sqrt(12)
    dn = np.sqrt((np.minimum(ex, 0) ** 2).mean()) * np.sqrt(12)
    mdd = (eq / eq.cummax() - 1).min()
    o = dict(cagr=cagr, vol=vol, sharpe=ex.mean() * 12 / vol, sortino=ex.mean() * 12 / dn, mdd=mdd,
             calmar=cagr / abs(mdd))
    if bench is not None:
        b = bench.reindex(x.index)
        a = x - b
        o['xs'] = cagr - ((1 + b).prod() ** (1 / yrs) - 1)
        o['ir'] = a.mean() / a.std(ddof=1) * np.sqrt(12)
        o['t'] = a.mean() / (a.std(ddof=1) / np.sqrt(len(a)))
    return {k: float(v) for k, v in o.items()}


def roll_xs(s, b, w=36):
    """w개월 롤링 연율 초과수익(전략 CAGR − 벤치 CAGR)."""
    cs = np.log1p(s).rolling(w).sum() * 12 / w
    cb = np.log1p(b).rolling(w).sum() * 12 / w
    return (np.expm1(cs) - np.expm1(cb))


def L(s, nd=4):
    return [None if (v is None or not np.isfinite(v)) else round(float(v), nd) for v in s]


# ───────────────────────── A. 레짐 점수 ─────────────────────────
def regime_part(b, idx):
    bt = b.strategy_backtest(idx)
    D = bt['D']
    P = b.df[f'{idx}_종가'].dropna()
    lp = np.log(P)
    last_full = bt['span'][1]
    D = D.loc[:last_full]
    sig = D['pct']
    out = {'idx': idx}

    # ① 지평별 IC (신호 t → t~t+h 로그수익). 겹침 보정 n_eff = n/h
    hs = [1, 2, 3, 6, 9, 12, 18, 24, 36]
    term = []
    for h in hs:
        y = (lp.shift(-h) - lp).reindex(sig.index)
        xy = pd.concat([sig, y], axis=1).dropna()
        ic = xy.iloc[:, 0].corr(xy.iloc[:, 1])
        sp = xy.iloc[:, 0].rank().corr(xy.iloc[:, 1].rank())
        neff = len(xy) / h
        term.append(dict(h=h, ic=float(ic), sp=float(sp), n=len(xy), t=float(tstat(ic, neff)),
                         icm=float(ic / np.sqrt(h))))
    out['term'] = term

    # ② 월별 한계 IC: 신호 t vs (t+k−1 → t+k) 한 달 수익. 누적하면 예측력이 언제 실현되는지 보인다
    r1 = lp.diff()
    marg = []
    for k in range(1, 37):
        y = r1.shift(-k).reindex(sig.index)
        xy = pd.concat([sig, y], axis=1).dropna()
        ic = xy.iloc[:, 0].corr(xy.iloc[:, 1])
        # 그 달 수익에 대한 신호의 기울기(백분위 0→1 이동 시 월수익 차이)
        beta = np.polyfit(xy.iloc[:, 0], xy.iloc[:, 1], 1)[0]
        marg.append(dict(k=k, ic=float(ic), t=float(tstat(ic, len(xy))), beta=float(beta)))
    out['marg'] = marg
    cb = np.cumsum([m['beta'] for m in marg])
    out['cumbeta'] = L(cb, 5)
    peak = int(np.argmax(cb)) + 1
    half = next((i + 1 for i, v in enumerate(cb) if v >= cb[peak - 1] / 2), None)
    out['peak_k'], out['half_k'] = peak, half

    # ③ 신호 묵히기: t−k 시점 신호로 t→t+12 수익 예측
    y12 = (lp.shift(-12) - lp)
    stale = []
    for k in range(0, 25):
        x = sig.shift(k)
        xy = pd.concat([x, y12.reindex(sig.index)], axis=1).dropna()
        ic = xy.iloc[:, 0].corr(xy.iloc[:, 1])
        stale.append(dict(k=k, ic=float(ic), t=float(tstat(ic, len(xy) / 12))))
    out['stale'] = stale
    ic0 = stale[0]['ic']
    out['stale_half'] = next((s_['k'] for s_ in stale if s_['ic'] <= ic0 / 2), None)
    ac = [float(sig.autocorr(k)) for k in range(1, 25)]
    out['autocorr'] = L(ac)

    # ④ 시대별 IC (12개월 지평) + 60개월 롤링
    xy = pd.concat([sig.rename('s'), y12.reindex(sig.index).rename('y')], axis=1).dropna()
    per = []
    for a_, b_ in (('2003', '2009'), ('2010', '2014'), ('2015', '2019'), ('2020', '2026')):
        z = xy.loc[a_:b_]
        if len(z) >= 24:
            ic = z.s.corr(z.y)
            per.append(dict(p=f'{a_}~{b_}', ic=float(ic), n=len(z), t=float(tstat(ic, len(z) / 12))))
    out['period_ic'] = per
    rc = xy.s.rolling(60).corr(xy.y)
    out['roll_ic'] = {'dates': [f'{d:%Y-%m}' for d in rc.index], 'v': L(rc)}

    # ⑤ 전략: 실행 지연(결정 d개월 뒤에 반영)별 성과 = 실전 유효기간
    rm = P.pct_change()
    mi = bt['M']['m']['ret']['bh'].index
    rfm = bt['rfm']
    bh = rm.loc[mi]
    pct = D['pct'].reindex(P.index)
    kf = D['kf'].reindex(P.index)
    lad = pd.Series(np.select([pct >= .8, pct >= .6, pct >= .4, pct >= .2], [1, .75, .5, .25], 0.0),
                    index=pct.index).where(pct.notna())
    strat = {'long': kf.clip(0, 1), 'lad': lad}
    lag = []
    for d in (1, 2, 3, 4, 6, 9, 12):
        row = {'d': d}
        for k, f in strat.items():
            w = f.ffill(limit=1).shift(d).loc[mi].fillna(0)
            tr = w.diff().abs().fillna(w.abs().iloc[0])
            r = w * bh + (1 - w) * rfm - tr * COST
            p_ = perf(r.iloc[12:], rfm, bh.iloc[12:])        # 모든 지연을 같은 구간에서 비교
            row[k] = p_
        lag.append(row)
    out['lag'] = lag
    out['bh_cmp'] = perf(bh.iloc[12:], rfm)

    # ⑥ 롤링 36개월 초과수익 · 앞/뒤 절반
    R = bt['M']['m']['ret']
    out['span'] = [f'{mi[0]:%Y-%m}', f'{mi[-1]:%Y-%m}']
    out['dates'] = [f'{d:%Y-%m}' for d in mi]
    out['roll'] = {k: L(roll_xs(R[k], bh)) for k in ('long', 'lad', 'kelly')}
    out['roll12'] = {k: L(roll_xs(R[k], bh, 12)) for k in ('long', 'lad')}
    yrs = sorted(set(mi.year))
    out['years'] = yrs
    out['yr'] = {k: L([(1 + R[k].loc[str(y)]).prod() - 1 for y in yrs]) for k in ('bh', 'long', 'lad')}
    eq = {k: (1 + R[k]).cumprod() for k in ('bh', 'long', 'lad')}
    out['eq'] = {k: L(v, 4) for k, v in eq.items()}
    out['dd'] = {k: L(v / v.cummax() - 1, 4) for k, v in eq.items()}
    halves = []
    cut = mi[len(mi) // 2]
    for lab, sl in ((f'{mi[0]:%Y.%m}~{cut:%Y.%m}', slice(None, cut)),
                    (f'{cut:%Y.%m}~{mi[-1]:%Y.%m}', slice(cut + pd.offsets.MonthEnd(1), None))):
        row = {'p': lab, 'bh': perf(bh.loc[sl], rfm)}
        for k in ('long', 'lad', 'kelly'):
            row[k] = perf(R[k].loc[sl], rfm, bh.loc[sl])
        halves.append(row)
    out['halves'] = halves
    # 최근 5년만 따로
    sl = slice(mi[-1] - pd.DateOffset(years=5), None)
    out['last5'] = {'bh': perf(bh.loc[sl], rfm), **{k: perf(R[k].loc[sl], rfm, bh.loc[sl]) for k in ('long', 'lad')}}
    return out


# ───────────────────────── B. 섹터 모멘텀 ─────────────────────────
def momentum_part():
    import momentum_etf as m
    mpx, kospi, k200, names = m.load()
    ret = mpx.pct_change(fill_method=None)
    lret = np.log1p(ret)
    kos_r = kospi.pct_change()
    k200_r = k200.pct_change() if k200 is not None else None
    out = {}

    # ① 횡단면 순위 IC: L개월 모멘텀 순위 vs k개월 뒤 한 달 수익 순위 (Fama-MacBeth 평균)
    decay = {}
    for Lb in (1, 3, 6, 12):
        mom = mpx / mpx.shift(Lb) - 1
        rows = []
        for k in range(1, 25):
            fut = ret.shift(-k)
            ics = []
            for t in mpx.index:
                a = mom.loc[t]; c = fut.loc[t]
                ok = a.notna() & c.notna()
                if ok.sum() >= m.MIN_UNIVERSE:
                    ics.append(a[ok].rank().corr(c[ok].rank()))
            ics = pd.Series(ics).dropna()
            # 겹침 없는 한 달 수익이라 시계열 독립에 가깝다
            rows.append(dict(k=k, ic=float(ics.mean()), t=float(ics.mean() / (ics.std(ddof=1) / np.sqrt(len(ics)))),
                             n=len(ics)))
        decay[str(Lb)] = rows
    out['decay'] = decay

    # ② 승자-패자 스프레드(상위3 − 하위3, 6개월 모멘텀)의 k개월 뒤 월수익
    mom6 = mpx / mpx.shift(6) - 1
    spread = []
    for k in range(1, 25):
        fut = ret.shift(-k); v = []
        for t in mpx.index:
            a = mom6.loc[t]; c = fut.loc[t]
            ok = a.notna() & c.notna()
            if ok.sum() >= m.MIN_UNIVERSE:
                a = a[ok]; c = c[ok]
                v.append(c[a.nlargest(3).index].mean() - c[a.nsmallest(3).index].mean())
        v = pd.Series(v)
        spread.append(dict(k=k, m=float(v.mean()), t=float(v.mean() / (v.std(ddof=1) / np.sqrt(len(v))))))
    out['spread'] = spread

    # ③ 실행 지연·보유기간: 6개월 모멘텀 상위3, d개월 늦게 사서 H개월 보유
    def run_lag(Lb, H, N, d):
        mom = mpx / mpx.shift(Lb) - 1
        picks = {}
        for t in mpx.index:
            a = mom.loc[t].dropna()
            if len(a) >= max(m.MIN_UNIVERSE, N):
                picks[t] = list(a.nlargest(N).index)
        dates = list(mpx.index); o = {}; prev = None
        for i, t in enumerate(dates):
            coh = [picks.get(dates[i - k]) for k in range(1 + d, H + 1 + d) if i - k >= 0]
            if len(coh) < H or any(c is None for c in coh):
                continue
            w = pd.Series(0.0, index=mpx.columns)
            for c in coh:
                w[c] += 1 / (H * N)
            g = float((w[w > 0] * ret.loc[t, w[w > 0].index].fillna(0)).sum())
            tw = float((w - prev).abs().sum()) if prev is not None else 1.0
            o[t] = g - 0.001 * tw; prev = w
        return pd.Series(o)

    grid = {}
    for H in (1, 3, 6, 12):
        for d in (0, 1, 2, 3, 6, 9, 12):
            grid[(H, d)] = run_lag(6, H, 3, d)
    S = max(s.index.min() for s in grid.values())
    E = min(s.index.max() for s in grid.values())
    rf = pd.read_parquet(os.path.join(HERE, 'ecos_monthly.parquet'))['CD91']
    rf.index = rf.index + pd.offsets.MonthEnd(0)
    rfm = (rf.reindex(mpx.index).ffill().shift(1) / 100 / 12).fillna(0)
    kb = kos_r.loc[S:E]
    lagt = []
    for (H, d), s in grid.items():
        s = s.loc[S:E]
        p_ = perf(s, rfm, kb)
        p_['xs200'] = float((1 + s).prod() ** (12 / len(s)) - (1 + k200_r.loc[S:E].fillna(0)).prod() ** (12 / len(s)))
        lagt.append(dict(H=H, d=d, **p_))
    out['lagt'] = lagt
    out['lag_span'] = [f'{S:%Y-%m}', f'{E:%Y-%m}']

    # ④ 6-3-3 + MA40 — momentum_report.py 와 같은 일별 필터(전일 종가 vs 40일선, 롱/현금)
    import momentum_report as mr
    daily = pd.read_parquet(m.ETF_PATH).sort_index()
    kd = pd.read_parquet(m.KRX_PATH)['KOSPI_종가'].dropna()
    Wd = {}
    base_r, base_tw, _ = m.run_one(mpx, 6, 3, 3, weights_out=Wd)
    s0, s1 = base_r.index.min(), E
    idx = mpx.loc[s0:s1].index
    days = daily.index[(daily.index > idx[0] - pd.offsets.MonthEnd(1)) & (daily.index <= s1)]
    lbl = days + pd.offsets.MonthEnd(0)
    first_day = np.r_[True, lbl[1:] != lbl[:-1]]
    Rd = daily[mpx.columns].pct_change(fill_method=None).reindex(days).fillna(0)
    rf_d = rfm.reindex(lbl).fillna(0).values * 12 / 252
    inv_r = daily[m.INVERSE_ETF].pct_change(fill_method=None).reindex(days).fillna(0).values
    u = kd.index.union(days)
    kos_d = kd.reindex(u).ffill().pct_change(fill_method=None).reindex(days).fillna(0)
    k200_d = daily[m.BENCH_ETF].pct_change(fill_method=None).reindex(days).fillna(0)
    sig = kd > kd.rolling(40).mean()
    pos = sig.reindex(u).ffill().shift(1).reindex(days).fillna(True)
    Wm = pd.DataFrame(Wd).T.reindex(idx).fillna(0)[mpx.columns]
    port = pd.Series((Wm.reindex(lbl).values * Rd.values).sum(1), days)
    tw_day = base_tw.reindex(lbl).fillna(0).values
    raw_d, _, _ = mr.overlay(port, 'N', pos, rf_d, inv_r, first_day, tw_day)
    fil_d, _, _ = mr.overlay(port, 'C', pos, rf_d, inv_r, first_day, tw_day)
    to_m = lambda r: ((1 + r).groupby(lbl).prod() - 1).set_axis(idx)
    base, filt, kb2, k2 = to_m(raw_d), to_m(fil_d), to_m(kos_d), to_m(k200_d)
    out['mom_mdd_daily'] = {k: float(mr.daily_mdd(v)) for k, v in
                            {'raw': raw_d, 'filt': fil_d, 'kospi': kos_d, 'k200': k200_d}.items()}
    out['mom_dates'] = [f'{d:%Y-%m}' for d in base.index]
    out['mom_roll'] = {'raw_k': L(roll_xs(base, kb2)), 'filt_k': L(roll_xs(filt, kb2)),
                       'raw_200': L(roll_xs(base, k2)), 'filt_200': L(roll_xs(filt, k2))}
    eq = {'kospi': (1 + kb2).cumprod(), 'k200': (1 + k2).cumprod(), 'raw': (1 + base).cumprod(),
          'filt': (1 + filt).cumprod()}
    out['mom_roll12'] = {'raw_200': L(roll_xs(base, k2, 12)), 'filt_200': L(roll_xs(filt, k2, 12))}
    out['mom_eq'] = {k: L(v) for k, v in eq.items()}
    out['mom_dd'] = {k: L(v / v.cummax() - 1) for k, v in eq.items()}
    yrs = sorted(set(base.index.year))
    out['mom_years'] = yrs
    out['mom_yr'] = {k: L([(1 + v.loc[str(y)]).prod() - 1 for y in yrs]) for k, v in
                     {'kospi': kb2, 'k200': k2, 'raw': base, 'filt': filt}.items()}
    # 3분할
    idx = base.index; n3 = len(idx) // 3
    thirds = []
    for i in range(3):
        sl = slice(idx[i * n3], idx[-1] if i == 2 else idx[(i + 1) * n3 - 1])
        thirds.append(dict(p=f'{sl.start:%Y.%m}~{sl.stop:%Y.%m}',
                           raw=perf(base.loc[sl], rfm, kb2.loc[sl]), filt=perf(filt.loc[sl], rfm, kb2.loc[sl]),
                           raw200=perf(base.loc[sl], rfm, k2.loc[sl]), filt200=perf(filt.loc[sl], rfm, k2.loc[sl]),
                           kospi=perf(kb2.loc[sl], rfm)))
    out['mom_thirds'] = thirds
    out['mom_full'] = dict(raw=perf(base, rfm, kb2), filt=perf(filt, rfm, kb2), kospi=perf(kb2, rfm),
                           k200=perf(k2, rfm), raw200=perf(base, rfm, k2), filt200=perf(filt, rfm, k2))
    out['n_uni'] = [int(mpx.loc[s0].notna().sum()), int(mpx.loc[s1].notna().sum())]
    return out


if __name__ == '__main__':
    import build_dashboard as b
    data = {'built': pd.Timestamp.now(tz='Asia/Seoul').strftime('%Y-%m-%d %H:%M KST')}
    for ix in ('KOSPI', 'KOSDAQ'):
        data[ix] = regime_part(b, ix)
        r = data[ix]
        print(f"[{ix}] 지평 IC: " + ' '.join(f"{t['h']}m {t['ic']:+.3f}" for t in r['term']))
        print(f"   누적기울기 정점 {r['peak_k']}개월, 절반 {r['half_k']}개월 · 묵히기 IC 반감 {r['stale_half']}개월")
        print('   시대별: ' + ' | '.join(f"{p['p']} {p['ic']:+.2f}" for p in r['period_ic']))
        for row in r['lag']:
            print(f"   지연 {row['d']:>2}m  롱 CAGR {row['long']['cagr']:+.1%} 샤프 {row['long']['sharpe']:.2f} MDD {row['long']['mdd']:.0%}"
                  f" | 사다리 {row['lad']['cagr']:+.1%} {row['lad']['sharpe']:.2f} {row['lad']['mdd']:.0%}")
    data['MOM'] = momentum_part()
    mo = data['MOM']
    print('[MOM] 일별MDD', {k: round(v,3) for k,v in mo['mom_mdd_daily'].items()}, 'full', {k:(round(v['cagr'],3), round(v.get('xs',0),3), round(v['mdd'],3)) for k,v in mo['mom_full'].items()})
    print('   spread', ' '.join(f"{r['k']}:{r['m']*100:+.2f}%(t{r['t']:.1f})" for r in mo['spread'][:14]))
    print('[MOM] 6M 순위IC: ' + ' '.join(f"{r['k']}:{r['ic']:+.3f}" for r in mo['decay']['6'][:12]))
    for r in mo['lagt']:
        print(f"   H{r['H']:>2} d{r['d']:>2}  CAGR {r['cagr']:+.1%} 초과(코스피) {r['xs']:+.1%} 초과(K200) {r['xs200']:+.1%} 샤프 {r['sharpe']:.2f}")
    for t in mo['mom_thirds']:
        print(f"   {t['p']} raw xs {t['raw']['xs']:+.1%} / vsK200 {t['raw200']['xs']:+.1%} | MA40 xs {t['filt']['xs']:+.1%} / vsK200 {t['filt200']['xs']:+.1%} MDD {t['filt']['mdd']:.0%}")
    js = json.dumps(data, ensure_ascii=False, default=float)
    open(os.path.join(HERE, 'validity_data.json'), 'w', encoding='utf-8').write(js)
    print('저장: validity_data.json')
    tpl = open(os.path.join(HERE, 'validity_template.html'), encoding='utf-8').read()
    open(os.path.join(HERE, 'validity_report.html'), 'w', encoding='utf-8').write(
        tpl.replace('/*__DATA__*/null', js.replace('</', '<\\/')))
    print('저장: validity_report.html')
