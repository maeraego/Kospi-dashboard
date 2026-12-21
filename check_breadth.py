# -*- coding: utf-8 -*-
"""
check_breadth.py — 시장 폭(상승종목수/전체종목수)이 코스피를 선행하는가?

질문: "오른 회사 수 ÷ 전체 회사 수" 로 몇 달 뒤 강세/약세를 미리 알 수 있나?

쓰는 데이터
    breadth_naver.parquet  (collect_breadth_naver.py, 1990~ 네이버 일봉을 직접 셈)
    krx_daily.parquet      (코스피/코스닥 종가)

★ 생존편향 (2026-12-18 해결)
    유니버스가 '현재 상장분'뿐이면 과거 상승비율이 위로 치우친다. 망해가던 회사가
    통째로 빠지는데, 폐지는 약세장에 몰려 있어 **신호가 중요한 구간에서 편향이 가장 크다.**
    키움은 폐지종목을 아예 안 준다(실측). KIND 상장폐지목록 + 네이버 일봉으로 메웠고,
    네이버가 2008년 이후 폐지분만 보존하므로 **2008~ 구간만 편향이 없다**.
    → 판정은 `--from 2008-01-01` 로 한다. 전구간 숫자는 참고용이며 실제로 과대평가된다
      (코스피 AR 3개월평균 12M IC: 전구간 +0.157 → 편향제거 −0.002).

판정 절차 (CLAUDE.md 파이프라인과 같은 기준)
    1) 일별 CCF  — 폭과 지수 중 누가 앞서는가 (±120 거래일)
    2) 월별 CCF  — ±12개월
    3) 선행수익 IC — 1·3·6·12개월 지평, |IC|>=0.10 & n>=60 이면 신호 후보
    4) 5분위 구간별 이후 수익·승률 (강세/약세 예측력)
    5) 표본외 — 2015 분할, 앞으로 적합 / 뒤로 검증
    6) 기존 신호와 중복도 (종합점수·VKOSPI·PBR 등)
    중첩 수익은 자기상관이 있으므로 t값은 Newey-West 보정.

사용법
    C:/python312/python.exe check_breadth.py
    C:/python312/python.exe check_breadth.py --market KOSDAQ
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
HERE = os.path.dirname(os.path.abspath(__file__))


# ───────────────────────── 통계 도구 ─────────────────────────
def sp(a, b, minn=10):
    """순위상관(스피어만)과 표본수."""
    d = pd.concat([a.rename('a'), b.rename('b')], axis=1).dropna()
    if len(d) <= minn:
        return np.nan, len(d)
    return d['a'].rank().corr(d['b'].rank()), len(d)


def nw_t(y, x, lags=None):
    """y = a + b·x 의 기울기와 Newey-West t값. 중첩 수익의 자기상관 보정."""
    d = pd.concat([y.rename('y'), x.rename('x')], axis=1).dropna()
    n = len(d)
    if n < 30:
        return np.nan, np.nan, n
    X = np.column_stack([np.ones(n), d['x'].values])
    yv = d['y'].values
    b = np.linalg.lstsq(X, yv, rcond=None)[0]
    e = yv - X @ b
    L = lags if lags is not None else int(np.floor(4 * (n / 100) ** (2 / 9)))
    XtX_inv = np.linalg.inv(X.T @ X)
    S = (X * e[:, None]).T @ (X * e[:, None])
    for l in range(1, L + 1):
        w = 1 - l / (L + 1)
        A = (X[l:] * e[l:, None]).T @ (X[:-l] * e[:-l, None])
        S += w * (A + A.T)
    V = XtX_inv @ S @ XtX_inv
    se = np.sqrt(max(V[1, 1], 1e-18))
    return b[1], b[1] / se, n


def p_from_t(t):
    from scipy import stats
    return 2 * (1 - stats.norm.cdf(abs(t))) if np.isfinite(t) else np.nan


def ccf(x, y, maxlag, minn=40):
    """x.shift(k) 와 y 의 상관. k>0 이면 '과거의 x' 를 쓰는 것 = x 가 y 를 선행."""
    out = {}
    for k in range(-maxlag, maxlag + 1):
        r, n = sp(x.shift(k), y, minn)
        if n >= minn:
            out[k] = r
    return out


def peak(c):
    if not c:
        return None, np.nan
    k = max(c, key=lambda k: abs(c[k]))
    return k, c[k]


# ───────────────────────── 데이터 ─────────────────────────
NAVER = 'breadth_naver.parquet'        # 네이버 일봉을 직접 세어 만든 것 (1990~, 폐지종목 포함 가능)
KIWOOM = 'breadth_kiwoom.parquet'      # (폐기) 키움은 폐지종목을 안 줘서 편향 제거 불가
KRXSNAP = 'breadth_daily.parquet'      # KRX 전종목 스냅샷 (차단으로 일부만)


def load(market, cohort=False, src=None):
    """일별 폭.

    세 원천의 컬럼 규약이 다르다.
      breadth_naver   : {MK}_상승 / _보합 / _하락 / _전체 / _거래   ★ 기본
      breadth_kiwoom  : {MK}_상승 / _하락 / _전체                  (+ 접미사 o = 1996 생존 코호트)
      breadth_daily   : {MK}_상승b / _하락b / _공통 우선           (KRX 등락률은 연초에 전부 0)

    ★ 생존편향: 유니버스가 '현재 상장분'뿐이면 과거 AR 이 위로 치우친다.
      breadth_universe.json 의 source 가 krx 로 채워진 뒤 다시 수집해야 편향이 사라진다.
    """
    if src is None:
        for cand in (NAVER, KIWOOM, KRXSNAP):
            if os.path.exists(os.path.join(HERE, cand)):
                src = cand
                break
    b = pd.read_parquet(os.path.join(HERE, src))
    px = pd.read_parquet(os.path.join(HERE, 'krx_daily.parquet'))[f'{market}_종가'].dropna()

    if src in (NAVER, KIWOOM):
        s = 'o' if (cohort and src == KIWOOM) else ''
        up, dn, tot = (b[f'{market}_{k}{s}'] for k in ('상승', '하락', '전체'))
    else:
        up, dn, tot = (b.get(f'{market}_상승b'), b.get(f'{market}_하락b'), b.get(f'{market}_공통'))
        if up is None:
            up, dn, tot = (b[f'{market}_{k}'] for k in ('상승', '하락', '전체'))
        else:
            up = up.fillna(b[f'{market}_상승'])
            dn = dn.fillna(b[f'{market}_하락'])
            tot = tot.fillna(b[f'{market}_전체'])

    d = pd.DataFrame({'상승': up, '하락': dn, '전체': tot}).dropna()
    d = d[d['전체'] > 0]
    d['AR'] = d['상승'] / d['전체']                      # 사용자 정의: 오른 회사 / 전체 회사
    d['ARx'] = d['상승'] / (d['상승'] + d['하락'])       # 보합 제외 (A/D 비율)
    d['ADline'] = (d['상승'] - d['하락']).cumsum()
    d['px'] = px.reindex(d.index)
    return d.dropna(subset=['px'])


def monthly(d):
    """월별 집계. 그 달 '평균 상승비율' 이 자연스러운 월간 폭 지표."""
    m = pd.DataFrame({
        'AR': d['AR'].resample('ME').mean(),
        'ARx': d['ARx'].resample('ME').mean(),
        'AR20': d['AR'].rolling(20).mean().resample('ME').last(),
        'ADline': d['ADline'].resample('ME').last(),
        'px': d['px'].resample('ME').last(),
    })
    return m.dropna(subset=['px'])


def ez(s, minp=36):
    """expanding z — 과거만 쓴다 (룩어헤드 없음)."""
    mu = s.expanding(minp).mean()
    sd = s.expanding(minp).std()
    return (s - mu) / sd


def signals(m):
    """월별 폭 신호 7종 (check_breadth_krx.py 도 같은 정의를 쓴다)."""
    return {
        'AR 평균상승비율': m['AR'],
        'AR 3개월평균': m['AR'].rolling(3).mean(),
        'AR 12개월평균': m['AR'].rolling(12).mean(),
        'AR expanding z': ez(m['AR']),
        'AR 12M평균의 z': ez(m['AR'].rolling(12).mean()),
        'A/D선 12개월변화': m['ADline'].diff(12),
        'A/D선 − 지수 괴리': ez(m['ADline'].diff(12)) - ez(np.log(m['px']).diff(12)),
    }


# ───────────────────────── 본문 ─────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--market', default='KOSPI')
    ap.add_argument('--from', dest='frm', default=None,
                    help="시작일. 생존편향 없는 구간만 보려면 2008-01-01 "
                         "(네이버는 2008년 이후 폐지종목만 보존한다)")
    a = ap.parse_args()
    mk = a.market

    d = load(mk)
    if a.frm:
        d = d[d.index >= a.frm]
    m = monthly(d)
    print('=' * 78)
    print(f'{mk}  시장 폭(상승종목수/전체종목수) vs 지수  —  선후관계 판정')
    print('=' * 78)
    if a.frm:
        print(f'[구간 제한 {a.frm}~ — 생존편향 없는 표본]')
    print(f'일별 {len(d):,}일  {d.index.min().date()} ~ {d.index.max().date()}'
          f'   /  월별 {len(m)}개월')
    print(f'평균 상승비율 {d["AR"].mean():.3f}  (보합제외 {d["ARx"].mean():.3f})'
          f'  ·  평균 종목수 {d["전체"].mean():.0f}')

    # ── 1. 일별 CCF ───────────────────────────────────────
    print('\n' + '-' * 78)
    print('1. 일별 선후관계 (CCF)  —  k>0 이면 폭이 지수를 k일 선행')
    print('-' * 78)
    r20 = np.log(d['px']).diff(20)                 # 지수 20일 수익
    ar20 = d['AR'].rolling(20).mean()              # 폭 20일 평균
    for nm, x, y in (('폭20일평균 vs 지수20일수익', ar20, r20),
                     ('폭20일평균 vs 지수향후20일수익', ar20, r20.shift(-20))):
        c = ccf(x, y, 120, minn=200)
        k, v = peak(c)
        near = {j: c.get(j) for j in (-60, -20, -5, 0, 5, 20, 60) if j in c}
        print(f'  {nm}')
        if k is None:
            print('    표본 부족')
            continue
        print(f'    최대 |상관| k={k:+4d}일  r={v:+.3f}'
              + '   ' + ' '.join(f'{j:+d}:{r:+.2f}' for j, r in near.items()))

    # ── 2. 월별 CCF ───────────────────────────────────────
    print('\n' + '-' * 78)
    print('2. 월별 선후관계 (CCF)  —  k>0 이면 폭이 지수를 k개월 선행')
    print('-' * 78)
    rm = np.log(m['px']).diff()
    for nm, x in (('평균상승비율', m['AR']), ('A/D선 12개월변화', m['ADline'].diff(12))):
        c = ccf(x, rm, 12, minn=60)
        k, v = peak(c)
        if k is None:
            print(f'  {nm:18s} 표본 부족')
            continue
        row = ' '.join(f'{j:+d}:{c[j]:+.2f}' for j in range(-3, 7) if j in c)
        print(f'  {nm:18s} 최대 k={k:+3d}개월 r={v:+.3f}   {row}')

    # ── 3. 선행수익 IC ────────────────────────────────────
    print('\n' + '-' * 78)
    print('3. 향후 수익 예측력 (IC = 순위상관).  |IC|>=0.10 & n>=60 이면 가중 후보')
    print('-' * 78)
    sigs = signals(m)
    print(f'{"신호":22s}' + ''.join(f'{f"{h}M":>10s}' for h in (1, 3, 6, 12)) + '    판정')
    best = {}
    for nm, s in sigs.items():
        cells, ics = '', {}
        for h in (1, 3, 6, 12):
            fwd = np.log(m['px']).diff(h).shift(-h)
            r, n = sp(s, fwd, 60)
            ics[h] = (r, n)
            cells += f'{r:+10.3f}' if np.isfinite(r) else f'{"-":>10s}'
        ok = [h for h, (r, n) in ics.items() if np.isfinite(r) and abs(r) >= 0.10 and n >= 60]
        best[nm] = ics
        print(f'{nm:22s}{cells}    ' + (f'후보 {ok}' if ok else '탈락'))
    ref = best.get('AR 12M평균의 z')
    if ref:
        print(f'{"":22s}' + ''.join(f'{ref[h][1]:>10d}' for h in (1, 3, 6, 12)) + '    (n)')

    # ── 4. 구간별 이후 수익 ───────────────────────────────
    print('\n' + '-' * 78)
    print('4. 폭 5분위 → 이후 수익 (강세/약세 예측력).  t 는 Newey-West 보정')
    print('-' * 78)
    for signame, s in (('AR 12개월평균', m['AR'].rolling(12).mean()),
                       ('AR 3개월평균', m['AR'].rolling(3).mean())):
        print(f'\n  [{signame}]')
        for h in (6, 12):
            fwd = np.log(m['px']).diff(h).shift(-h)
            dd = pd.concat([s.rename('s'), fwd.rename('f')], axis=1).dropna()
            if len(dd) < 60:
                continue
            q = pd.qcut(dd['s'], 5, labels=False, duplicates='drop')
            print(f'    {h:2d}개월 후   구간      평균수익   승률    n')
            for g in sorted(pd.unique(q.dropna())):
                sub = dd['f'][q == g]
                lo, hi = dd['s'][q == g].min(), dd['s'][q == g].max()
                print(f'      {int(g)+1}분위 ({lo:.3f}~{hi:.3f})  '
                      f'{np.expm1(sub.mean())*100:+7.1f}%  {(sub > 0).mean()*100:5.0f}%  {len(sub):4d}')
            b, t, n = nw_t(dd['f'], dd['s'])
            print(f'      회귀 기울기 {b:+.2f}  NW t={t:+.2f}  p={p_from_t(t):.3f}  n={n}')

    # ── 5. 표본외 ─────────────────────────────────────────
    print('\n' + '-' * 78)
    print('5. 표본외 (2015 분할)  —  앞 구간에서 본 부호가 뒤 구간에서도 유지되는가')
    print('-' * 78)
    cut = '2015-01-01'
    for nm, s in sigs.items():
        row = f'  {nm:22s}'
        for h in (6, 12):
            fwd = np.log(m['px']).diff(h).shift(-h)
            r1, n1 = sp(s[:cut], fwd[:cut], 40)
            r2, n2 = sp(s[cut:], fwd[cut:], 40)
            same = '○' if np.isfinite(r1) and np.isfinite(r2) and np.sign(r1) == np.sign(r2) else '×'
            row += f'   {h}M: {r1:+.2f}/{r2:+.2f} {same}'
        print(row)

    # ── 6. 기존 신호와 중복 ───────────────────────────────
    print('\n' + '-' * 78)
    print('6. 기존 대시보드 신호와의 중복도 (월별, 절대 순위상관)')
    print('-' * 78)
    try:
        import contextlib, io as _io
        _b = _io.StringIO()
        with contextlib.redirect_stdout(_b):
            import build_dashboard as bd
        base = bd.df
        tgt = ez(m['AR'].rolling(12).mean())
        rows = []
        for c in base.columns:
            if not pd.api.types.is_numeric_dtype(base[c]):
                continue
            r, n = sp(tgt, ez(base[c]), 60)
            if np.isfinite(r):
                rows.append((abs(r), r, n, c))
        rows.sort(reverse=True)
        print(f'  AR 12개월평균 z 와 가장 겹치는 기존 지표 (상위 8)')
        for ab, r, n, c in rows[:8]:
            print(f'    {c:24s} r={r:+.3f}  n={n}')
        print(f'  평균 절대상관 {np.mean([x[0] for x in rows]):.3f}  (낮을수록 새로운 축)')
    except Exception as e:
        print(f'  (건너뜀: {type(e).__name__}: {str(e)[:100]})')

    # ── 7. 생존편향 ───────────────────────────────────────
    bias(mk, m)
    decomp(mk, m)

    print('\n' + '=' * 78)


def bias(mk, m_full):
    """생존편향이 신호를 죽이는가 — 직접 측정.

    키움은 현재 상장 종목만 준다. 1996년 분모는 505 종목(지금 2,657)이고 남은 건
    살아남은 쪽뿐이라, 과거 상승비율이 위로 치우친다. 그 치우침이 '신호'까지
    망가뜨리는지는 추측할 게 아니라 잴 수 있다.

    방법: '1996 이전 상장 코호트만' 센 폭(= 과거 구간이 겪는 것과 같은 조건:
    표본이 작고 생존자만 있음)을 **최근 구간**에서 전 종목 집계와 비교한다.
    최근 구간은 전 종목 집계가 편향 없는 정답이므로, 둘의 상관과 IC 차이가
    곧 '생존자 표본으로 재면 얼마나 손해인가' 이다.
    """
    print('\n' + '-' * 78)
    print('7. 생존편향 — 1996 생존 코호트만으로 재면 신호가 망가지는가')
    print('-' * 78)
    try:
        do = load(mk, cohort=True)
    except Exception as e:
        print(f'  (코호트 컬럼 없음 — 건너뜀: {type(e).__name__})')
        return
    if not os.path.exists(os.path.join(HERE, KIWOOM)):
        print('  (네이버 원천 — 커버리지로 잰다. KIND 폐지목록을 합쳐 2008~ 는 이미 편향이 없다)')
        yr = do['전체'].resample('YE').mean()
        print('  연도별 평균 종목수:', '  '.join(
            f'{t.year}:{v:.0f}' for t, v in yr.items()
            if t.year % 5 == 0 or t.year == yr.index[-1].year))
        print('  ★ 네이버는 2008년 이후 폐지종목만 보존한다(2008~2026 회수율 100%,'
              ' 2007 이전 ≈0%).')
        print('    실제 상장사 수 대조: 2010 코스피 701/약707 · 코스닥 1011/1029 (오차 1~2%),'
              ' 2005 오차 7%, 2000 오차 22~37%.')
        print('    → 편향 없는 판정은 반드시 --from 2008-01-01 로 볼 것.')
        return
    mo = monthly(do)
    j = pd.concat([m_full['AR'].rename('전체'), mo['AR'].rename('코호트')], axis=1).dropna()
    print(f'  코호트 평균 종목수 {do["전체"].mean():.0f}  /  전체 {m_full.index.size}개월 중 '
          f'겹치는 {len(j)}개월')
    if len(j) < 60:
        print('  (표본 부족)'); return
    r, n = sp(j['전체'], j['코호트'])
    print(f'  월별 상승비율 순위상관  r={r:+.3f}  (n={n})'
          f'   수준차 {(j["코호트"]-j["전체"]).mean():+.3f}')
    for lab, sl in (('전구간', j.index), ('2010~', j.index[j.index >= "2010-01-01"]),
                    ('2015~', j.index[j.index >= "2015-01-01"])):
        rr, nn = sp(j.loc[sl, '전체'], j.loc[sl, '코호트'])
        print(f'    {lab:8s} r={rr:+.3f}  n={nn}')

    # 같은 지평에서 예측력을 비교 — 코호트로 재도 IC 가 남는지
    print('  선행수익 IC 비교 (AR 12개월평균 z):')
    for h in (3, 6, 12):
        out = []
        for lab, mm in (('전체', m_full), ('코호트', mo)):
            y = np.log(mm['px'].shift(-h) / mm['px'])
            r2, n2 = sp(ez(mm['AR'].rolling(12).mean()), y, 60)
            out.append(f'{lab} {r2:+.3f}(n={n2})')
        print(f'    {h:2d}개월  ' + '   '.join(out))
    print('  → 상관이 높고 IC 차이가 작으면, 과거 구간의 작은 생존자 표본으로도'
          '\n    신호 자체는 살아 있다는 뜻이다(수준은 치우쳐도 순위는 보존).')


def decomp(mk, m):
    """★ 'A/D선 − 지수 괴리' 의 예측력은 폭이 만든 게 아니다 (2026-12-18).

    이 신호는 정의상 ez(A/D 12개월변화) − ez(지수 12개월수익) 이라
    **지수 자신의 12개월 수익이 음부호로 들어가 있다.** 그래서 예측력이
    '폭'에서 온 건지 '지수 평균회귀'에서 온 건지 분해하지 않으면 속는다.
    생존편향을 없앤 2008~ 표본 실측:
      코스닥 12M — 순수 폭 +0.009 / 순수 평균회귀 +0.497 / 합(괴리) +0.382
      코스피 12M — 순수 폭 −0.209 / 순수 평균회귀 +0.143 / 합(괴리) −0.228
    즉 코스닥 괴리의 IC는 통째로 평균회귀 몫이고, 폭은 기여가 없다.
    평균회귀는 기존 대시보드가 밸류(PBR·예상PER)로 이미 재고 있는 축이다.
    """
    print('\n' + '-' * 78)
    print('8. 괴리 신호 분해 — 폭 때문인가, 지수 평균회귀 때문인가')
    print('-' * 78)
    lp = np.log(m['px'])
    ad = ez(m['ADline'].diff(12))
    rv = -ez(lp.diff(12))
    print(f'  {"신호":34s}' + ''.join(f'{h:>9s}' for h in ('3M', '6M', '12M')))
    for nm, x in (('① A/D 12개월변화 z (순수 폭)', ad),
                  ('② −지수 12개월수익 z (평균회귀)', rv),
                  ('③ 괴리 = ① + ②', ad + rv)):
        row, n = [], 0
        for h in (3, 6, 12):
            ic, n = sp(x, lp.shift(-h) - lp)
            row.append(f'{ic:+.3f}')
        print(f'  {nm:32s}' + ''.join(f'{v:>9s}' for v in row) + f'   n={n}')
    print('  → ②가 ③을 거의 다 설명하면 그 신호는 폭이 아니라 지수 평균회귀다.')


if __name__ == '__main__':
    main()
