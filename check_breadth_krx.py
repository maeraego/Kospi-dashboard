# -*- coding: utf-8 -*-
"""
check_breadth_krx.py — 네이버로 센 시장 폭을 KRX 공식 스냅샷과 대조한다.

왜 필요한가
    check_breadth.py 의 결론('폭은 지수와 동행, 12개월 IC≈0 → 종합점수 편입 기준 미달')은
    breadth_naver.parquet(네이버 일봉 + KIND 폐지목록으로 직접 센 것)에 기대고 있다.
    네이버는 2008년 이후 폐지종목만 보존하므로
      ① 2008~ : 네이버 집계가 KRX 그날 집계와 정말 같은가 (편향 없음 확인)
      ② 1996~2007 : 네이버(생존자 위주)로 본 숫자가 KRX(그날 그대로)와 얼마나 다른가
    를 KRX 날짜별 전종목 스냅샷(breadth_daily.parquet, collect_breadth.py)으로 확인한다.

★ 집 PC 전용 — KRX 는 해외 IP 를 막는다. 먼저 스냅샷을 채운다(약 1.5초/일, 밤새):
    C:/python312/python.exe collect_breadth.py --market KOSPI  --from 19960102 --fill
    C:/python312/python.exe collect_breadth.py --market KOSDAQ --from 19960701 --fill
  그다음
    C:/python312/python.exe check_breadth_krx.py                (코스피·코스닥 둘 다)
    C:/python312/python.exe check_breadth_krx.py --market KOSDAQ
  스냅샷이 일부만 있어도 돈다(있는 날만 대조하고 커버리지를 같이 보여준다).

같은 잣대로 맞추는 것들
    · 보통주만: KRX 스냅샷은 우선주까지 센다. collect_breadth.py 가 저장하는
      보통주 전용 계열({MK}_상승c/하락c/공통c)을 우선 쓰고, 없는 날(예전에 받은 날)은
      우선주 포함 b 계열로 대신하되 '우선주 포함'으로 표시한다.
    · 전일대비: KRX '등락률' 필드는 연초 첫날 전부 0 이라 쓰지 않는다(b/c 계열만).
    · 같은 날만: IC 비교는 두 원천이 **모두 있는 날**로 제한해서, 차이가 데이터에서만 나게 한다.
      한 달 거래일의 90% 미만이 있는 달은 월별 신호에서 뺀다.

출력
    화면 표 + breadth_krx_check.csv (연도별 대조, UTF-8 BOM)
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_breadth as cb          # noqa: E402  (signals / sp / ez 재사용 — 같은 정의)

KRX = os.path.join(HERE, 'breadth_daily.parquet')
NAVER = os.path.join(HERE, 'breadth_naver.parquet')
PX = os.path.join(HERE, 'krx_daily.parquet')
OUT_CSV = os.path.join(HERE, 'breadth_krx_check.csv')
CUT = '2008-01-01'
MIN_COVER = 0.90                     # 월별 신호에 쓰려면 그 달 거래일의 90% 이상 필요
PERIODS = (('1996~2007', None, '2007-12-31'), ('2008~', CUT, None), ('전구간', None, None))


# ───────────────────────── 데이터 ─────────────────────────
def calendar(mk):
    return pd.read_parquet(PX)[f'{mk}_종가'].dropna()


def load_krx(mk):
    """KRX 스냅샷 → 상승/하락/전체 + 기준('c' 보통주 / 'b' 우선주 포함)."""
    if not os.path.exists(KRX):
        return pd.DataFrame()
    b = pd.read_parquet(KRX)
    if f'{mk}_전체' not in b.columns:
        return pd.DataFrame()
    out = []
    for suf in ('c', 'b'):
        cols = [f'{mk}_상승{suf}', f'{mk}_하락{suf}', f'{mk}_공통{"" if suf == "b" else suf}']
        if not all(c in b.columns for c in cols):
            continue
        x = b[cols].dropna()
        x.columns = ['상승', '하락', '전체']
        x['기준'] = suf
        out.append(x)
    if not out:
        return pd.DataFrame()
    d = pd.concat(out)
    d = d[~d.index.duplicated(keep='first')].sort_index()    # c 가 있으면 c 우선
    return d[d['전체'] > 0]


def load_naver(mk):
    b = pd.read_parquet(NAVER)
    d = b[[f'{mk}_{k}' for k in ('상승', '하락', '전체')]].dropna()
    d.columns = ['상승', '하락', '전체']
    return d[d['전체'] > 0]


def daily(d, px):
    """check_breadth.load 와 같은 일별 지표."""
    d = d.copy()
    d['AR'] = d['상승'] / d['전체']
    d['ARx'] = d['상승'] / (d['상승'] + d['하락'])
    d['ADline'] = (d['상승'] - d['하락']).cumsum()
    d['px'] = px.reindex(d.index)
    return d.dropna(subset=['px'])


def monthly_covered(d, cal):
    """월별 집계 — 거래일 커버리지가 MIN_COVER 미만인 달은 비운다."""
    m = cb.monthly(d)
    have = d['AR'].resample('ME').count()
    need = cal.resample('ME').count().reindex(have.index)
    bad = (have / need) < MIN_COVER
    m.loc[bad.reindex(m.index, fill_value=True), ['AR', 'ARx', 'AR20', 'ADline']] = np.nan
    return m


def cut(x, a, z):
    if a:
        x = x[x.index >= a]
    if z:
        x = x[x.index <= z]
    return x


# ───────────────────────── 1. 커버리지 ─────────────────────────
def coverage(mk, kx, nv, cal):
    print('\n' + '-' * 78)
    print(f'1. 커버리지 — 연도별 거래일 중 받아둔 날 ({mk})')
    print('-' * 78)
    yrs = sorted(set(cal.index.year))
    print(f'  {"연도":>4s} {"거래일":>6s} {"KRX":>6s} {"(보통주c)":>9s} {"네이버":>6s}')
    tot = [0, 0, 0]
    for y in yrs:
        n_cal = int((cal.index.year == y).sum())
        k = kx[kx.index.year == y] if len(kx) else kx
        n_k = len(k)
        n_c = int((k['기준'] == 'c').sum()) if n_k else 0
        n_n = int((nv.index.year == y).sum())
        tot[0] += n_cal
        tot[1] += n_k
        tot[2] += n_c
        if n_k or y in (yrs[0], yrs[-1]) or y % 5 == 0:
            print(f'  {y:4d} {n_cal:6d} {n_k:6d} {n_c:9d} {n_n:6d}')
    pct = tot[1] / tot[0] if tot[0] else 0
    print(f'  합계 거래일 {tot[0]:,} · KRX {tot[1]:,} ({pct:.0%}) · 그중 보통주 계열 {tot[2]:,}')
    if pct < 0.9:
        print('  ★ KRX 스냅샷이 아직 일부뿐이다. 아래 숫자는 받아둔 날만의 대조다.\n'
              f'    채우기: collect_breadth.py --market {mk} --from '
              f'{"19960102" if mk == "KOSPI" else "19960701"} --fill')
    return pct


# ───────────────────────── 2. 일별 대조 ─────────────────────────
def agree(a, b):
    """같은 날의 KRX(a) vs 네이버(b) 일별 대조 지표."""
    j = pd.concat([a[['상승', '하락', '전체', '기준']].add_prefix('k_'),
                   b[['상승', '하락', '전체']].add_prefix('n_')], axis=1, join='inner')
    if not len(j):
        return None, j
    ark, arn = j['k_상승'] / j['k_전체'], j['n_상승'] / j['n_전체']
    res = {
        '일수': len(j),
        '보통주비중': float((j['k_기준'] == 'c').mean()),
        'AR상관': float(ark.corr(arn)) if len(j) > 2 else np.nan,
        'AR평균_KRX': float(ark.mean()),
        'AR평균_네이버': float(arn.mean()),
        'AR차이': float((arn - ark).mean()),               # + 이면 네이버가 높게 셈(생존편향 방향)
        'AR차이_절대평균': float((arn - ark).abs().mean()),
        '종목수_KRX': float(j['k_전체'].mean()),
        '종목수_네이버': float(j['n_전체'].mean()),
        '종목수비율': float((j['n_전체'] / j['k_전체']).mean()),
        '상승수_평균절대오차': float((j['n_상승'] - j['k_상승']).abs().mean()),
    }
    return res, j


def daily_compare(mk, kx, nv):
    print('\n' + '-' * 78)
    print(f'2. 일별 대조 — 같은 날 KRX vs 네이버 ({mk})   AR = 상승종목수 / 전체종목수')
    print('-' * 78)
    print('  AR차이 = 네이버 − KRX (+ 이면 네이버가 높게 셈 = 생존편향 방향)')
    print('  종목수비율 = 네이버 / KRX (1.00 이면 같은 유니버스)')
    hdr = (f'  {"구간":10s}{"일수":>6s}{"AR상관":>8s}{"KRX AR":>8s}{"네이버AR":>9s}'
           f'{"AR차이":>8s}{"종목KRX":>8s}{"종목네이버":>9s}{"비율":>6s}{"보통주":>7s}')
    print(hdr)
    rows = []
    for y in sorted(set(kx.index.year)):
        r, _ = agree(kx[kx.index.year == y], nv)
        if r:
            rows.append({'구간': str(y), **r})
    for nm, a, z in PERIODS:
        r, _ = agree(cut(kx, a, z), nv)
        if r:
            rows.append({'구간': nm, **r})
    for r in rows:
        if r['구간'] in [p[0] for p in PERIODS]:
            print('  ' + '·' * 74)
        print(f'  {r["구간"]:10s}{r["일수"]:6d}{r["AR상관"]:+8.3f}{r["AR평균_KRX"]:8.3f}'
              f'{r["AR평균_네이버"]:9.3f}{r["AR차이"]:+8.3f}{r["종목수_KRX"]:8.0f}'
              f'{r["종목수_네이버"]:9.0f}{r["종목수비율"]:6.2f}{r["보통주비중"]:7.0%}')
    if any(r['보통주비중'] < 1 for r in rows):
        print('  ※ 보통주 < 100% 인 행은 KRX 쪽에 우선주가 섞인 날이 있다(예전 수집분).\n'
              '    그 날은 종목수비율이 1보다 낮게 나오는 게 정상이다(우선주 약 110~120종목).\n'
              '    정확히 맞추려면 해당 구간을 --full 로 다시 받으면 보통주 계열이 생긴다.')
    return rows


# ───────────────────────── 3. 결론이 KRX 로도 유지되나 ─────────────────────────
def ic_table(m):
    lp = np.log(m['px'])
    out = {}
    for nm, s in cb.signals(m).items():
        out[nm] = {h: cb.sp(s, lp.shift(-h) - lp, 30) for h in (6, 12)}
    ad, rv = cb.ez(m['ADline'].diff(12)), -cb.ez(lp.diff(12))
    for nm, x in (('① 순수 폭 (A/D 12M z)', ad), ('② 지수 평균회귀', rv)):
        out[nm] = {h: cb.sp(x, lp.shift(-h) - lp, 30) for h in (6, 12)}
    return out


def ic_compare(mk, kx, nv, cal):
    print('\n' + '-' * 78)
    print(f'3. 예측력(IC) 대조 — 두 원천이 모두 있는 날만, 같은 신호 정의 ({mk})')
    print('-' * 78)
    common = kx.index.intersection(nv.index)
    px = cal
    verdict = {}
    for nm, a, z in PERIODS:
        idx = cut(pd.Series(index=common, dtype=float), a, z).index
        if len(idx) < 250:
            print(f'\n  [{nm}] 겹치는 날 {len(idx)}일 — 월별 IC 를 내기엔 부족(약 1년 이상 필요)')
            continue
        mk_ = monthly_covered(daily(kx.loc[idx, ['상승', '하락', '전체']], px), cal)
        mn_ = monthly_covered(daily(nv.loc[idx], px), cal)
        n_m = int(mk_['AR'].notna().sum())
        if n_m < 60:
            print(f'\n  [{nm}] 겹치는 날 {len(idx):,}일 · 온전한 달 {n_m}개 — 60개월 미만이라 IC 생략')
            continue
        tk, tn = ic_table(mk_), ic_table(mn_)
        print(f'\n  [{nm}]  겹치는 날 {len(idx):,}일 · 월 {int(mk_["AR"].notna().sum())}개')
        print(f'  {"신호":24s}{"6M KRX":>9s}{"6M 네이버":>10s}{"12M KRX":>9s}{"12M 네이버":>11s}{"n":>5s}  판정(KRX)')
        for s in tk:
            (k6, _), (n6, _) = tk[s][6], tn[s][6]
            (k12, n), (n12, _) = tk[s][12], tn[s][12]
            ok = [h for h in (6, 12) if np.isfinite(tk[s][h][0]) and abs(tk[s][h][0]) >= 0.10
                  and tk[s][h][1] >= 60]
            f = lambda v: f'{v:+.3f}' if np.isfinite(v) else '-'
            print(f'  {s:24s}{f(k6):>9s}{f(n6):>10s}{f(k12):>9s}{f(n12):>11s}{n:5d}  '
                  + (f'후보 {ok}' if ok else '탈락'))
        verdict[nm] = (tk, tn)
    return verdict


# ───────────────────────── 4. 판정 ─────────────────────────
def judge(mk, rows, verdict, cover, cal):
    print('\n' + '=' * 78)
    print(f'판정 ({mk})')
    print('=' * 78)
    by = {r['구간']: r for r in rows}
    r = by.get('2008~')
    if r:
        need = int((cal.index >= CUT).sum())
        full = r['일수'] >= 0.8 * need                     # 2008~ 거래일의 80% 이상 받아야 '확인'
        pure = r['보통주비중'] >= 0.99
        same = (r['AR상관'] >= 0.95 and abs(r['AR차이']) <= 0.01
                and (not pure or 0.97 <= r['종목수비율'] <= 1.03))
        print(f'  ① 2008~ 일별 일치: 상관 {r["AR상관"]:+.3f} · AR차이 {r["AR차이"]:+.4f} · '
              f'종목수비율 {r["종목수비율"]:.2f}  ({r["일수"]:,}/{need:,}일 · 보통주 {r["보통주비중"]:.0%})')
        if not same:
            msg = '기준(상관≥0.95·|AR차이|≤0.01·보통주 종목수비율 0.97~1.03) 미달 — 연도별 표에서 어긋난 해를 볼 것.'
        elif full and pure:
            msg = '네이버 집계 = KRX 공식 집계로 본다 (2008~ 편향 없음 확인).'
        else:
            msg = ('지금까지는 일치 — 단 ' + ('받은 날이 2008~ 거래일의 80% 미만' if not full else '')
                   + (' · ' if not full and not pure else '')
                   + ('KRX 쪽 우선주 포함이라 종목수는 대조 못 함' if not pure else '')
                   + ' → 잠정. 스냅샷을 채운 뒤 다시 돌릴 것.')
        print('     → ' + msg)
    else:
        print('  ① 2008~ : KRX 스냅샷 없음 — 아직 대조 불가')
    r = by.get('1996~2007')
    if r:
        print(f'  ② 1996~2007 생존편향 크기: AR차이 {r["AR차이"]:+.4f} (네이버가 '
              f'{"높게" if r["AR차이"] > 0 else "낮게"} 셈) · 네이버가 본 종목은 KRX 의 '
              f'{r["종목수비율"]:.0%}  ({r["일수"]:,}일)')
    else:
        print('  ② 1996~2007 : KRX 스냅샷 없음 — 아직 대조 불가')
    key = 'AR 3개월평균'
    for nm in ('2008~', '1996~2007', '전구간'):
        if nm not in verdict:
            continue
        tk, tn = verdict[nm]
        k12, n12 = tk[key][12][0], tn[key][12][0]
        g12 = tk['A/D선 − 지수 괴리'][12][0]
        p12 = tk['① 순수 폭 (A/D 12M z)'][12][0]
        print(f'  ③ [{nm}] {key} 12M IC: KRX {k12:+.3f} vs 네이버 {n12:+.3f}'
              f'  · 괴리 {g12:+.3f} (순수 폭 몫 {p12:+.3f})')
    if '2008~' in verdict:
        k12 = verdict['2008~'][0][key][12][0]
        print('     → ' + ('KRX 로도 12개월 |IC|<0.10 — "종합점수 편입 기준 미달" 결론 유지.'
                         if np.isfinite(k12) and abs(k12) < 0.10 else
                         '★ KRX 로는 12개월 |IC|≥0.10 — 결론을 다시 볼 것 (check_breadth.py 를 KRX 원천으로).'))
    if cover < 0.9:
        print(f'  (KRX 커버리지 {cover:.0%} — 스냅샷을 다 채운 뒤 다시 돌려야 확정)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--market', default='KOSPI,KOSDAQ')
    a = ap.parse_args()
    allrows = []
    for mk in [x.strip().upper() for x in a.market.split(',') if x.strip()]:
        cal = calendar(mk)
        kx, nv = load_krx(mk), load_naver(mk)
        # 지수 종가가 있는 날(거래일 달력)만 — 네이버가 krx_daily 보다 하루 앞서 있을 수 있다
        kx = kx[kx.index.isin(cal.index)] if len(kx) else kx
        nv = nv[nv.index.isin(cal.index)]
        print('=' * 78)
        print(f'{mk}  네이버 집계 vs KRX 공식 스냅샷 대조')
        print('=' * 78)
        if not len(kx):
            print(f'  KRX 스냅샷에 {mk} 가 없다. 먼저 collect_breadth.py --market {mk} --fill')
            continue
        cover = coverage(mk, kx, nv, cal)
        rows = daily_compare(mk, kx, nv)
        verdict = ic_compare(mk, kx, nv, cal)
        judge(mk, rows, verdict, cover, cal)
        allrows += [{'시장': mk, **r} for r in rows]
        print()
    if allrows:
        pd.DataFrame(allrows).to_csv(OUT_CSV, index=False, encoding='utf-8-sig')
        print('저장 →', OUT_CSV)


if __name__ == '__main__':
    main()
