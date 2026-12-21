# -*- coding: utf-8 -*-
"""
check_volclock.py — '시간 시계' vs '거래량 시계' 수익률 분포 검정 (Clark 1973 · Ané-Geman 2000 가설)

  질문: 시간(거래일)으로 끊은 수익률은 꼬리가 두꺼운 파레토(안정분포)형이고,
        거래량으로 끊으면 정규분포에 가까워지는가?

  데이터: 네이버 지수 일봉 (종가·거래량).  ★ 거래대금은 이 원천에 없다 → 거래량(주식 수)으로 대신한다.
    · 코스피 지수   1996-01 ~ (30년+, 1995년은 거래량 평균 워밍업)
    · 코스피200     2007-01 ~ (네이버는 2006-01부터만 준다 → 20년)
  거래량 추세(주식 수 증가·액면분할)를 지우려고 '활동도' a_t = V_t / 직전 250거래일 평균 V 를 쓴다 (과거만, 룩어헤드 없음).

  비교하는 시계 (같은 평균 길이끼리 비교):
    T  시간 시계        : h 거래일마다 끊은 로그수익 (h = 1,2,5,10,20,60)
    V  거래량 시계      : 활동도 누적이 k 에 닿을 때마다 끊은 로그수익 (k = 1,2,5,10,20,60 → 평균 약 k 거래일)
                          하루는 쪼갤 수 없으므로 k가 작으면 거래량 폭발일이 통째로 한 막대가 된다(정규화 방식과 같이 보라)
    Vn 거래량 정규화    : r_t / √a_t   (일 단위 종속과정 검정 — 하루를 쪼개지 못하는 문제를 피하는 표준 방법)
    S  변동성 정규화    : r_t / σ_t  (σ_t = 직전 20일 실현변동성) — 꼬리의 몇 %가 '변동성 군집'으로 설명되는지 보는 기준선

  판정 지표: 왜도 · 초과첨도 · Jarque-Bera · Anderson-Darling(정규, 모수 추정) · 3σ/4σ/5σ 초과 빈도(정규 대비 배수)
             · Hill 꼬리지수 α (상위 5%)  ← 안정 파레토면 α < 2, 분산 유한한 멱꼬리면 α ≈ 3~4
             · 집계 안정성: 지평을 늘릴 때 첨도가 0으로 가면 분산 유한(중심극한), 안정분포면 줄지 않는다

  실행: python check_volclock.py            (표 출력 + volclock_result.json)
        결과 JSON 은 scratch/리포트용. 클라우드 빌드와 무관. scipy 미사용.
"""
import ast
import json
import math
import os
import sys

import numpy as np
import pandas as pd

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, '_volclock_cache')
H = [1, 2, 5, 10, 20, 60]
SERIES = {'KOSPI': ('코스피 지수', '19950101', '1996-01-01'),
          'KPI200': ('코스피200', '20060101', '2007-01-01')}


def fetch(sym, start):
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, f'{sym}.parquet')
    if os.path.exists(p) and (pd.Timestamp.now() - pd.Timestamp(os.path.getmtime(p), unit='s')).days < 1:
        return pd.read_parquet(p)
    import requests
    s = requests.Session()
    s.headers['User-Agent'] = 'Mozilla/5.0'
    end = pd.Timestamp.today().strftime('%Y%m%d')
    u = ('https://api.finance.naver.com/siseJson.naver'
         f'?symbol={sym}&requestType=1&startTime={start}&endTime={end}&timeframe=day')
    rows = ast.literal_eval(s.get(u, timeout=60).text.strip())
    df = pd.DataFrame(rows[1:], columns=[c.strip() for c in rows[0]])
    df.index = pd.to_datetime(df['날짜'].astype(str))
    df = df[['종가', '거래량']].astype(float)
    df = df[(df['종가'] > 0) & (df['거래량'] > 0)]
    df.to_parquet(p)
    return df


# ── 정규분포 도구 (scipy 없이) ──
_erf = np.vectorize(math.erf)


def ncdf(x):
    return 0.5 * (1 + _erf(np.asarray(x) / math.sqrt(2)))


def nppf(p):
    """Acklam 역정규 근사 (상대오차 1e-9)."""
    p = np.asarray(p, float)
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    q = np.where(p < 0.5, p, 1 - p)
    lo = q < 0.02425
    t = np.sqrt(-2 * np.log(np.where(lo, q, 0.5)))
    xl = (((((c[0] * t + c[1]) * t + c[2]) * t + c[3]) * t + c[4]) * t + c[5]) / ((((d[0] * t + d[1]) * t + d[2]) * t + d[3]) * t + 1)
    r = q - 0.5
    rr = r * r
    xc = (((((a[0] * rr + a[1]) * rr + a[2]) * rr + a[3]) * rr + a[4]) * rr + a[5]) * r / (((((b[0] * rr + b[1]) * rr + b[2]) * rr + b[3]) * rr + b[4]) * rr + 1)
    x = np.where(lo, xl, -np.abs(xc))         # 왼쪽 꼬리 기준 값(음수)
    return np.where(p < 0.5, x, -x)


NORM_TAIL = {3: 2 * (1 - float(ncdf(3))), 4: 2 * (1 - float(ncdf(4))), 5: 2 * (1 - float(ncdf(5)))}


def hill(z, frac=0.05):
    a = np.sort(np.abs(z))[::-1]
    k = max(10, int(len(a) * frac))
    if len(a) <= k + 1:
        return None
    return float(1 / np.mean(np.log(a[:k] / a[k])))


def stats(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    z = (x - x.mean()) / x.std(ddof=1)
    sk = float(np.mean(z ** 3))
    ku = float(np.mean(z ** 4) - 3)
    jb = n / 6 * (sk ** 2 + ku ** 2 / 4)
    zs = np.sort(z)
    F = np.clip(ncdf(zs), 1e-300, 1 - 1e-16)
    i = np.arange(1, n + 1)
    A2 = -n - np.mean((2 * i - 1) * (np.log(F) + np.log(1 - F[::-1])))
    A2s = A2 * (1 + 0.75 / n + 2.25 / n ** 2)
    # Anderson-Darling (모수 추정) p 근사 — D'Agostino & Stephens
    if A2s >= 0.6:
        pad = math.exp(1.2937 - 5.709 * A2s + 0.0186 * A2s ** 2)
    elif A2s >= 0.34:
        pad = math.exp(0.9177 - 4.279 * A2s - 1.38 * A2s ** 2)
    elif A2s >= 0.2:
        pad = 1 - math.exp(-8.318 + 42.796 * A2s - 59.938 * A2s ** 2)
    else:
        pad = 1 - math.exp(-13.436 + 101.14 * A2s - 223.73 * A2s ** 2)
    tails = {f't{k}': float(np.mean(np.abs(z) > k)) for k in (3, 4, 5)}
    return {'n': n, 'skew': sk, 'kurt': ku, 'jb': float(jb), 'jb_p': float(math.exp(-jb / 2)) if jb < 1400 else 0.0,
            'ad': float(A2s), 'ad_p': float(min(1.0, max(0.0, pad))), **tails,
            'x3': tails['t3'] / NORM_TAIL[3], 'x4': tails['t4'] / NORM_TAIL[4],
            'hill5': hill(z, 0.05), 'hill25': hill(z, 0.025),
            'mean_days': None}


def time_bars(r, h):
    v = r.values
    m = len(v) // h
    return v[:m * h].reshape(m, h).sum(1), np.full(m, float(h))


def vol_bars(r, a, k):
    out, days, cum, acc, d = [], [], 0.0, 0.0, 0
    for ri, ai in zip(r.values, a.values):
        acc += ri
        cum += ai
        d += 1
        if cum >= k:
            out.append(acc)
            days.append(d)
            cum -= k          # 넘친 활동도는 다음 막대로 이월 (막대 경계가 누적 거래량 눈금에 고정되도록)
            acc, d = 0.0, 0
    return np.array(out), np.array(days, float)


def analyze(sym):
    label, fstart, start = SERIES[sym]
    df = fetch(sym, fstart)
    r = np.log(df['종가']).diff()
    a = df['거래량'] / df['거래량'].shift(1).rolling(250, min_periods=200).mean()
    sig = r.shift(1).rolling(20, min_periods=15).std()
    keep = (df.index >= start) & a.notna() & r.notna() & sig.notna()
    r, a, sig = r[keep], a[keep], sig[keep]
    res = {'label': label, 'start': f'{r.index[0]:%Y-%m-%d}', 'end': f'{r.index[-1]:%Y-%m-%d}', 'days': int(len(r)),
           'act_mean': float(a.mean()), 'T': {}, 'V': {}, 'corr_absr_act': float(np.corrcoef(np.abs(r), a)[0, 1])}
    draws = {}
    for h in H:
        x, dd = time_bars(r, h)
        st = stats(x); st['mean_days'] = float(dd.mean()); res['T'][h] = st; draws[('T', h)] = x
        x, dd = vol_bars(r, a, h)
        st = stats(x); st['mean_days'] = float(dd.mean()); st['cv_days'] = float(dd.std() / dd.mean()); res['V'][h] = st; draws[('V', h)] = x
    # 집계 스케일링: 분위폭(IQR)이 지평 h^(1/α) 로 커진다. 정규·유한분산이면 1/α = 0.5 (α=2), 안정 파레토(α<2)면 0.5보다 크다
    for clk in ('T', 'V'):
        xs, ys = [], []
        for h in H:
            x = draws[(clk, h)]
            iqr = np.subtract(*np.percentile(x, [75, 25]))
            xs.append(math.log(res[clk][h]['mean_days'])); ys.append(math.log(iqr))
        sl = float(np.polyfit(xs, ys, 1)[0])
        res[f'scale_{clk}'] = {'slope': sl, 'alpha': 1 / sl if sl > 0 else None}
    vn = (r / np.sqrt(a)).values
    sn = (r / sig).values
    both = (r / np.sqrt(a) / sig).values
    res['Vn'] = stats(vn); res['S'] = stats(sn); res['VS'] = stats(both)
    draws[('Vn', 1)] = vn; draws[('S', 1)] = sn; draws[('VS', 1)] = both
    # 그림용: QQ (분위 200점) · 히스토그램 · 꼬리 생존함수
    pics = {}
    for key, x in draws.items():
        z = (x - x.mean()) / x.std(ddof=1)
        zs = np.sort(z)
        n = len(zs)
        qs = np.unique(np.r_[np.linspace(0, n - 1, 160).astype(int), np.arange(min(20, n)), np.arange(max(0, n - 20), n)])
        theo = nppf((qs + 0.5) / n)
        bins = np.linspace(-6, 6, 61)
        hist, _ = np.histogram(np.clip(z, -6, 6), bins)
        az = np.sort(np.abs(z))[::-1]
        surv = np.arange(1, n + 1) / n
        idx = np.unique(np.geomspace(1, n, 120).astype(int) - 1)
        pics[f'{key[0]}{key[1]}'] = {'qq': [[round(float(t), 3), round(float(zs[q]), 3)] for t, q in zip(theo, qs)],
                                     'hist': [round(float(h_) / n / (bins[1] - bins[0]), 5) for h_ in hist],
                                     'surv': [[round(float(az[j]), 3), float(surv[j])] for j in idx if az[j] > 0]}
    res['pics'] = pics
    res['bins'] = [round(float(b), 2) for b in np.linspace(-6, 6, 61)]
    # 연대별 분할 (일 단위): 시간 vs 거래량 정규화
    dec = []
    for lo, hi in [('1996', '2005'), ('2006', '2015'), ('2016', '2026')]:
        m_ = (r.index >= lo) & (r.index <= hi + '-12-31')
        if m_.sum() < 300:
            continue
        dec.append({'span': f'{lo}~{hi}', 'T': stats(r[m_].values), 'Vn': stats((r / np.sqrt(a))[m_].values),
                    'S': stats((r / sig)[m_].values)})
    res['decades'] = dec
    return res


def main():
    out = {'asof': pd.Timestamp.today().strftime('%Y-%m-%d'), 'H': H, 'norm_tail': NORM_TAIL, 'series': {}}
    for sym in SERIES:
        R = analyze(sym)
        out['series'][sym] = R
        print(f"\n=== {R['label']}  {R['start']} ~ {R['end']}  ({R['days']:,}거래일) · |r|와 활동도 상관 {R['corr_absr_act']:.2f}")
        print(f"{'지평':>6} | {'시간: 첨도':>9} {'JB':>9} {'AD p':>7} {'4σ배수':>6} {'Hillα':>6} | {'거래량: 첨도':>9} {'JB':>9} {'AD p':>7} {'4σ배수':>6} {'Hillα':>6} {'평균일':>6}")
        for h in H:
            t, v = R['T'][h], R['V'][h]
            print(f"{h:>5}일 | {t['kurt']:9.2f} {t['jb']:9.0f} {t['ad_p']:7.3f} {t['x4']:6.1f} {t['hill5'] or float('nan'):6.2f} |"
                  f" {v['kurt']:9.2f} {v['jb']:9.0f} {v['ad_p']:7.3f} {v['x4']:6.1f} {v['hill5'] or float('nan'):6.2f} {v['mean_days']:6.1f}")
        print(f"  분위폭 스케일링 지수: 시간 {R['scale_T']['slope']:.3f} (α≈{R['scale_T']['alpha']:.2f}) · 거래량 {R['scale_V']['slope']:.3f} (α≈{R['scale_V']['alpha']:.2f})  ← 0.5면 정규·유한분산")
        for k, nm in [('Vn', '거래량 정규화 r/√a'), ('S', '변동성 정규화 r/σ'), ('VS', '둘 다')]:
            s = R[k]
            print(f"  {nm:<16} 첨도 {s['kurt']:6.2f} · 왜도 {s['skew']:+.2f} · JB {s['jb']:8.0f} · 4σ {s['x4']:5.1f}배 · Hill α {s['hill5']:.2f}")
    with open(os.path.join(HERE, 'volclock_result.json'), 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False)
    return out


if __name__ == '__main__':
    main()
