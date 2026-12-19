# -*- coding: utf-8 -*-
"""
breadth_review.py — 시장 폭(상승종목수/전체종목수)을 코스피 대시보드에 넣을지
사용자가 직접 검토하기 위한 자체완결 HTML 생성기.

  산출: breadth_review.html  (서버 불필요, 다크 테마)

무엇을 보여주나
  0. 판정 요약 — 대시보드 편입 기준(CLAUDE.md) 대비 통과/탈락 체크리스트
  1. 데이터 신뢰도 — 생존편향. '생존자만' vs '폐지포함' 종목수를 캐시에서 다시 세어
     나란히 그리고, 실제 상장사 수(공표치)와 대조한다. 2008 경계선을 긋는다.
  2. 폭 vs 지수 시계열
  3. 선후관계 CCF (±12개월) — 폭이 지수를 선행하는가
  4. IC 표 — 전구간(편향 있음) vs 2008~(편향 없음)을 나란히
  5. 5분위 이후 수익·승률
  6. 괴리 신호 분해 — 폭인가 지수 평균회귀인가
  7. 2015 표본외 부호 유지
  8. 기존 대시보드 신호와의 중복도

★ 구간 토글이 핵심이다. 같은 신호가 '전구간'에서는 통과하고 '2008~'에서는
  탈락하는 것이 이 검토의 결론이므로, 둘을 한 화면에서 바로 바꿔볼 수 있어야 한다.

사용법
  C:/python312/python.exe breadth_review.py
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_breadth as cb          # noqa: E402  (sp / nw_t / ez / load / monthly 재사용)

OUT = os.path.join(HERE, 'breadth_review.html')
PX = os.path.join(HERE, 'breadth_px.parquet')
UNIV = os.path.join(HERE, 'breadth_universe.json')
MARKETS = ('KOSPI', 'KOSDAQ')
CUT = '2008-01-01'

# 공표 상장법인 수(리츠·선박투자·뮤추얼펀드 제외 추정) — 커버리지 대조용 눈금.
# 우리 집계가 이 값에 붙으면 그 해는 편향이 없다는 뜻이다.
ACTUAL = {'KOSPI': {2000: 704, 2005: 672, 2010: 707, 2015: 715, 2020: 740, 2025: 820},
          'KOSDAQ': {2000: 604, 2005: 918, 2010: 1029, 2015: 1152, 2020: 1468, 2025: 1780}}

SIGNALS = ('AR 평균상승비율', 'AR 3개월평균', 'AR 12개월평균',
           'AR expanding z', 'AR 12M평균의 z', 'A/D선 12개월변화', 'A/D선 − 지수 괴리')
HOR = (1, 3, 6, 12)


# ───────────────────────── 캐시에서 부분집합 재집계 ─────────────────────────
def counts_from_cache(univ, keep):
    """breadth_px.parquet(code/date/close)에서 keep 종목만으로 일별 상승/하락/전체를 다시 센다.

    생존편향의 크기를 '추정'이 아니라 '재계산'으로 보여주기 위한 함수다.
    시장이전(코스닥→코스피) 종목은 수집기와 똑같이 이전일에서 구간을 쪼갠다.
    """
    px = pd.read_parquet(PX)
    px['code'] = px['code'].astype(str)
    px = px[px['code'].isin(keep)].sort_values(['code', 'date'])
    acc = {m: {} for m in MARKETS}
    for code, g in px.groupby('code', sort=False):
        dt, cl = g['date'].values, g['close'].values
        if len(dt) < 2:
            continue
        info = univ[code]
        mk, pm, sw = info.get('market'), info.get('prev_market'), info.get('switch')
        segs = []
        if pm and sw:
            i = int(np.searchsorted(dt, int(sw.replace('-', ''))))
            segs = [(pm, 0, i), (mk, i, len(dt))]
        else:
            segs = [(mk, 0, len(dt))]
        for m, a, b in segs:
            if m not in acc or b - a < 2:
                continue
            sub_d, df_ = dt[a:b], np.diff(cl[a:b])
            A = acc[m]
            for i in range(1, b - a):
                row = A.get(int(sub_d[i]))
                if row is None:
                    row = A[int(sub_d[i])] = [0, 0, 0]
                x = df_[i - 1]
                row[0 if x > 0 else (2 if x < 0 else 1)] += 1
    out = {}
    for m, A in acc.items():
        if not A:
            continue
        idx = pd.to_datetime(sorted(A), format='%Y%m%d')
        arr = np.array([A[int(d.strftime('%Y%m%d'))] for d in idx])
        out[f'{m}_전체'] = pd.Series(arr.sum(1), index=idx)
    return pd.DataFrame(out).sort_index()


# ───────────────────────── 신호 만들기 ─────────────────────────
def signals(m):
    lp = np.log(m['px'])
    return {
        'AR 평균상승비율': m['AR'],
        'AR 3개월평균': m['AR'].rolling(3).mean(),
        'AR 12개월평균': m['AR'].rolling(12).mean(),
        'AR expanding z': cb.ez(m['AR']),
        'AR 12M평균의 z': cb.ez(m['AR'].rolling(12).mean()),
        'A/D선 12개월변화': cb.ez(m['ADline'].diff(12)),
        'A/D선 − 지수 괴리': cb.ez(m['ADline'].diff(12)) - cb.ez(lp.diff(12)),
    }


def fwd(m, h):
    lp = np.log(m['px'])
    return lp.shift(-h) - lp


def block(mk, frm):
    """한 (시장 × 구간)의 모든 숫자."""
    d = cb.load(mk)
    if frm:
        d = d[d.index >= frm]
    m = cb.monthly(d)
    sig, lp = signals(m), np.log(m['px'])
    o = {'n_months': len(m), 'start': str(m.index.min().date()), 'end': str(m.index.max().date()),
         'avgAR': float(d['AR'].mean()), 'avgN': float(d['전체'].mean())}

    # IC 표
    o['ic'] = []
    for nm in SIGNALS:
        row = {'name': nm, 'v': []}
        for h in HOR:
            ic, n = cb.sp(sig[nm], fwd(m, h))
            row['v'].append(None if not np.isfinite(ic) else round(float(ic), 3))
            row['n'] = n
        o['ic'].append(row)

    # 월별 CCF (±12) — 폭이 지수를 선행하는가
    rm = lp.diff()
    o['ccf'] = []
    for k in range(-12, 13):
        ic, n = cb.sp(m['AR'], rm.shift(-k))
        o['ccf'].append({'k': k, 'r': None if not np.isfinite(ic) else round(float(ic), 3)})

    # 5분위 (AR 3개월평균)
    o['quint'] = {}
    x = sig['AR 3개월평균']
    for h in (6, 12):
        y = fwd(m, h)
        j = pd.concat([x.rename('x'), y.rename('y')], axis=1).dropna()
        if len(j) < 50:
            continue
        q = pd.qcut(j['x'], 5, labels=False, duplicates='drop')
        rows = []
        for b in sorted(pd.unique(q.dropna())):
            s = j[q == b]
            rows.append({'bin': int(b) + 1, 'lo': round(float(s['x'].min()), 3),
                         'hi': round(float(s['x'].max()), 3),
                         # check_breadth 4절과 같은 환산(로그수익 평균 → 단순수익)
                         'ret': round(float(np.expm1(s['y'].mean())) * 100, 1),
                         'win': round(float((s['y'] > 0).mean()) * 100),
                         'n': int(len(s))})
        b_, t_, n_ = cb.nw_t(j['y'], j['x'])
        o['quint'][h] = {'rows': rows, 't': round(float(t_), 2),
                         'p': round(float(cb.p_from_t(t_)), 3), 'n': int(n_)}

    # 괴리 분해
    ad, rv = cb.ez(m['ADline'].diff(12)), -cb.ez(lp.diff(12))
    o['decomp'] = []
    for nm, s in (('① 순수 폭 (A/D 12개월변화 z)', ad),
                  ('② 지수 평균회귀 (−지수 12개월수익 z)', rv),
                  ('③ 괴리 = ① + ②', ad + rv)):
        o['decomp'].append({'name': nm,
                            'v': [round(float(cb.sp(s, fwd(m, h))[0]), 3) for h in (3, 6, 12)]})

    # 2015 표본외
    o['oos'] = []
    for nm in SIGNALS:
        r = {'name': nm, 'v': []}
        for h in (6, 12):
            a = cb.sp(sig[nm][sig[nm].index < '2015-01-01'],
                      fwd(m, h)[m.index < '2015-01-01'])[0]
            b = cb.sp(sig[nm][sig[nm].index >= '2015-01-01'],
                      fwd(m, h)[m.index >= '2015-01-01'])[0]
            ok = bool(np.isfinite(a) and np.isfinite(b) and np.sign(a) == np.sign(b))
            r['v'].append({'a': None if not np.isfinite(a) else round(float(a), 2),
                           'b': None if not np.isfinite(b) else round(float(b), 2), 'ok': ok})
        o['oos'].append(r)
    return o, m


# ───────────────────────── 기존 신호와 중복도 ─────────────────────────
def overlap(m):
    """check_breadth 6절과 같은 방식(양쪽 다 expanding z, n>=60).

    주의: build_dashboard 는 모듈 레벨에서 전체 빌드를 실행한다(main 가드가 없다).
    import 만으로 dashboard.html 이 다시 써지고 proj_history.json 에 한 줄 붙는다.
    같은 날 재빌드는 마지막 것만 남으므로 해는 없지만, 조용한 부작용이니 알고 있을 것.
    """
    try:
        import contextlib
        import io as _io
        with contextlib.redirect_stdout(_io.StringIO()):
            import build_dashboard as bd
        base = bd.df
    except Exception:
        return []
    tgt, out = cb.ez(m['AR'].rolling(12).mean()), []
    for c in base.columns:
        if not pd.api.types.is_numeric_dtype(base[c]):
            continue
        r, n = cb.sp(tgt, cb.ez(base[c]), 60)
        if np.isfinite(r):
            out.append({'name': str(c), 'r': round(float(r), 3), 'n': int(n)})
    out.sort(key=lambda z: -abs(z['r']))
    return out[:8]


def main():
    univ = json.load(open(UNIV, encoding='utf-8'))['tickers']
    live = {c for c, v in univ.items() if v.get('source') == 'kiwoom' and c[-1] == '0'}
    allc = {c for c in univ if c[-1] == '0'}
    print(f'유니버스 보통주 {len(allc)} (현재상장 {len(live)}, 폐지복원 {len(allc)-len(live)})')

    print('생존자만 다시 세는 중 …')
    surv = counts_from_cache(univ, live)
    full = pd.read_parquet(os.path.join(HERE, 'breadth_naver.parquet'))

    DATA = {'built': pd.Timestamp.now().strftime('%Y-%m-%d %H:%M'),
            'cut': CUT, 'markets': {}, 'actual': ACTUAL}
    for mk in MARKETS:
        print(f'  {mk} …')
        cov = []
        s, f = surv.get(f'{mk}_전체'), full.get(f'{mk}_전체')
        for y in range(1990, 2027):
            a = s[s.index.year == y].mean() if s is not None else np.nan
            b = f[f.index.year == y].mean() if f is not None else np.nan
            if np.isfinite(b):
                cov.append({'y': y, 's': round(float(a)) if np.isfinite(a) else None,
                            'f': round(float(b))})
        mm = {'coverage': cov}
        for lab, frm in (('all', None), ('clean', CUT)):
            o, m = block(mk, frm)
            mm[lab] = o
            if lab == 'clean':
                mm['overlap'] = overlap(m)
            if lab == 'all':
                ar3 = m['AR'].rolling(3).mean()
                mm['series'] = [{'d': str(t.date()), 'ar': None if not np.isfinite(v) else round(float(v), 4),
                                 'px': round(float(p))}
                                for t, v, p in zip(m.index, ar3, m['px']) if np.isfinite(p)]
        DATA['markets'][mk] = mm

    html = TEMPLATE.replace('__DATA__', json.dumps(DATA, ensure_ascii=False))
    with open(OUT, 'w', encoding='utf-8') as fp:
        fp.write(html)
    print(f'\n저장 {OUT}  ({os.path.getsize(OUT)/1024:.0f} KB)')


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>시장 폭(breadth) 검토 — 코스피 대시보드 편입 판단</title>
<style>
:root{--page:#0d0d0d;--surf:#1a1a19;--surf2:#15171c;--ink:#fff;--ink2:#c3c2b7;--muted:#898781;
 --grid:#2c2c2a;--axis:#383835;--border:rgba(255,255,255,0.10);
 --pos:#3987e5;--neg:#e66767;--good:#0ca30c;--bad:#e34948;--warn:#d9a326;--surv:#d95926;}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font-size:14px;line-height:1.5;
 font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:26px 18px 90px}
h1{font-size:21px;margin:0 0 4px}
h2{font-size:16px;margin:34px 0 4px;padding-top:20px;border-top:1px solid var(--border)}
.sub{color:var(--muted);font-size:12.5px}
.note{color:var(--muted);font-size:12px;margin:6px 0 14px}
.card{background:var(--surf);border:1px solid var(--border);border-radius:10px;padding:15px 17px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:16px 0 6px;
 position:sticky;top:0;background:var(--page);padding:10px 0;z-index:5;border-bottom:1px solid var(--border)}
.tab{padding:5px 13px;border-radius:7px;border:1px solid var(--border);background:transparent;
 color:var(--ink2);cursor:pointer;font-size:13px}
.tab.active{background:var(--pos);color:#fff;border-color:var(--pos)}
.tab.warnon.active{background:var(--surv);border-color:var(--surv)}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 8px;border-bottom:1px solid var(--border);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-weight:500;font-size:12px}
.pos{color:#7ab4ef}.neg{color:#ff9d9c}.dim{color:var(--muted)}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px}
.pill.ok{background:rgba(12,163,12,.18);color:#54d354}
.pill.no{background:rgba(227,73,72,.18);color:#ff8f8e}
.pill.mid{background:rgba(217,163,38,.18);color:#e8bd56}
.callout{background:var(--surf2);border:1px solid var(--border);border-left:3px solid var(--warn);
 border-radius:7px;padding:12px 14px;margin:12px 0;color:var(--ink2);font-size:13px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:15px}
@media(max-width:860px){.grid2{grid-template-columns:1fr}}
svg{display:block;width:100%;height:auto}
.lg{display:flex;gap:16px;font-size:12px;color:var(--ink2);margin:4px 0 0}
.lg i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.big{font-size:26px;font-weight:600;letter-spacing:-.5px}
#pend td{white-space:normal;vertical-align:top}
#pend td:last-child{white-space:nowrap}
</style></head><body><div class="wrap">

<h1>시장 폭(breadth) 검토 — 코스피 대시보드 편입 판단</h1>
<div class="sub">상승 종목수 ÷ 전체 종목수. 네이버 일봉 전종목 + KIND 상장폐지목록으로
 폐지기업을 되살려 생존편향을 제거했다. <span id="built"></span></div>

<div class="bar">
  <span class="sub">시장</span>
  <button class="tab active" data-mk="KOSPI">코스피</button>
  <button class="tab" data-mk="KOSDAQ">코스닥</button>
  <span style="width:18px"></span>
  <span class="sub">표본</span>
  <button class="tab active" data-w="clean">2008~ 편향 없음</button>
  <button class="tab warnon" data-w="all">전구간 편향 있음</button>
  <span id="hdr" class="sub" style="margin-left:auto"></span>
</div>

<div id="verdict"></div>

<h2>1. 데이터 신뢰도 — 생존편향을 실제로 없앴는가</h2>
<div class="note">주황 = 현재 상장 종목만 셌을 때(편향 있음) · 파랑 = 폐지기업까지 되살렸을 때 ·
 흰 점 = 실제 상장법인 수(공표치). 파랑이 흰 점에 붙는 구간이 믿을 수 있는 표본이다.</div>
<div class="card"><div id="cov"></div>
<div class="lg"><span><i style="background:var(--surv)"></i>생존자만</span>
<span><i style="background:var(--pos)"></i>폐지 포함</span>
<span><i style="background:#fff;border-radius:50%"></i>실제 상장법인 수</span></div></div>
<div class="callout">네이버는 <b>2008년 이후 폐지분만</b> 보존한다 — KIND 폐지기업 1,506종목 조회
 회수율이 2008~2026 전 연도 100%, 2007년 19%, 2000~2006년 0~2%였다.
 그래서 2008년 왼쪽은 두 선이 벌어지고, 오른쪽은 붙는다.</div>

<h2>2. 폭과 지수</h2>
<div class="note">AR 3개월평균(파랑, 왼쪽축)과 지수(회색, 오른쪽 로그축). 세로선 = 2008 경계.</div>
<div class="card"><div id="ts"></div></div>

<h2>3. 선후관계 — 폭이 지수를 앞서는가</h2>
<div class="note">월별 교차상관. k&gt;0 이면 폭이 지수를 k개월 <b>선행</b>, k=0 이면 동행.
 막대가 0에서만 솟으면 선행지표가 아니라 확인지표다.</div>
<div class="card"><div id="ccf"></div></div>

<h2>4. 향후 수익 예측력 (IC)</h2>
<div class="note">스피어만 순위상관. 대시보드 편입 기준은 <b>|IC| ≥ 0.10 &amp; n ≥ 60</b>,
 지평은 <b>12개월</b>이다.</div>
<div class="card" id="ic"></div>

<h2>5. 5분위 → 이후 수익 (AR 3개월평균)</h2>
<div class="note">t 값은 중첩 수익의 자기상관을 Newey-West 로 보정한 값.</div>
<div class="grid2" id="quint"></div>

<h2>6. '괴리' 신호 분해 — 폭인가, 지수 평균회귀인가</h2>
<div class="note">괴리 = z(A/D 12개월변화) − z(지수 12개월수익). 정의상 지수 수익이 음부호로
 들어가 있어, 분해하지 않으면 평균회귀를 폭의 공으로 착각한다.</div>
<div class="card" id="decomp"></div>

<h2>7. 표본외 (2015 분할)</h2>
<div class="note">앞 구간에서 본 부호가 뒤 구간에서도 유지되는가.</div>
<div class="card" id="oos"></div>

<h2>8. 기존 대시보드 신호와의 중복도</h2>
<div class="note">새로운 축이어야 가산 가치가 있다 (2008~ 기준).</div>
<div class="card" id="ov"></div>

<h2>9. 아직 남은 검증 (KRX 차단 해제 후)</h2>
<div class="card">
<table id="pend">
<tr><td><b>① 2008~ 구간을 KRX 공식 집계와 대조</b><div class="note" style="margin:2px 0 0">
 지금은 <i>공표 상장법인 수</i>와의 대조까지만 했다(2010년 코스피 701 vs 약 707, 코스닥 1,011 vs 1,029).
 KRX 날짜별 전종목 스냅샷을 받아 <i>그날의 상승·하락 종목수 자체</i>를 맞춰보면 완전한 검증이 된다.</div></td>
 <td style="width:110px"><span class="pill mid">대기</span></td></tr>
<tr><td><b>② 1996~2007 구간 보강</b><div class="note" style="margin:2px 0 0">
 네이버가 2008년 이전 폐지분을 안 줘서 비어 있는 구간. KRX 스냅샷은 그날 그대로를 담으므로
 편향이 원천적으로 없다. 다만 지금 결론(동행·12개월 IC≈0)이 바뀔 가능성은 낮다.</div></td>
 <td><span class="pill mid">대기</span></td></tr>
<tr><td><b>③ 편입 결정</b><div class="note" style="margin:2px 0 0">
 ①②가 지금 결론을 확인하면, 종합점수 편입은 기준 미달이다(12개월 |IC|&lt;0.10).
 가능한 선택지는 ⓐ 차트 전용(REF_ONLY, 가중 0) ⓑ 6개월 오버레이(계절성 방식) ⓒ 넣지 않음.</div></td>
 <td><span class="pill no">사용자 판단</span></td></tr>
</table></div>

<script>
const DATA = __DATA__;
let MK='KOSPI', W='clean';
const $=s=>document.querySelector(s), E=(t,a,h)=>{const e=document.createElement(t);
  if(a)for(const k in a)e.setAttribute(k,a[k]); if(h!=null)e.innerHTML=h; return e;};
const num=(v,d=3)=>v==null?'–':(v>=0?'+':'')+v.toFixed(d);
const cls=v=>v==null?'dim':(v>0?'pos':'neg');
$('#built').textContent='생성 '+DATA.built;

const SVGNS='http://www.w3.org/2000/svg';
function svg(w,h){const s=document.createElementNS(SVGNS,'svg');
  s.setAttribute('viewBox',`0 0 ${w} ${h}`); s.setAttribute('preserveAspectRatio','xMidYMid meet'); return s;}
function el(p,t,a,txt){const e=document.createElementNS(SVGNS,t);
  for(const k in a)e.setAttribute(k,a[k]); if(txt!=null)e.textContent=txt; p.appendChild(e); return e;}

/* 1. 커버리지 */
function drawCov(){
  const cov=DATA.markets[MK].coverage, act=DATA.actual[MK];
  const W_=1100,H=250,L=48,R=14,T=14,B=26;
  const s=svg(W_,H); const x0=cov[0].y, x1=cov[cov.length-1].y;
  const mx=Math.max(...cov.map(c=>Math.max(c.f,c.s||0)), ...Object.values(act))*1.08;
  const X=y=>L+(y-x0)/(x1-x0)*(W_-L-R), Y=v=>H-B-v/mx*(H-T-B);
  for(let i=0;i<=4;i++){const v=mx*i/4; el(s,'line',{x1:L,x2:W_-R,y1:Y(v),y2:Y(v),stroke:'var(--grid)','stroke-width':1});
    el(s,'text',{x:L-6,y:Y(v)+4,fill:'var(--muted)','font-size':11,'text-anchor':'end'},Math.round(v));}
  for(let y=1990;y<=2026;y+=5) el(s,'text',{x:X(y),y:H-8,fill:'var(--muted)','font-size':11,'text-anchor':'middle'},y);
  el(s,'line',{x1:X(2008),x2:X(2008),y1:T,y2:H-B,stroke:'var(--warn)','stroke-dasharray':'4 4','stroke-width':1.3});
  el(s,'text',{x:X(2008)+5,y:T+12,fill:'var(--warn)','font-size':11},'2008 — 여기부터 편향 없음');
  const path=(key,col)=>{const pts=cov.filter(c=>c[key]!=null).map(c=>`${X(c.y)},${Y(c[key])}`).join(' ');
    el(s,'polyline',{points:pts,fill:'none',stroke:col,'stroke-width':2});};
  path('s','var(--surv)'); path('f','var(--pos)');
  for(const y in act){ if(+y<x0||+y>x1) continue;
    el(s,'circle',{cx:X(+y),cy:Y(act[y]),r:3.5,fill:'#fff'}); }
  $('#cov').innerHTML=''; $('#cov').appendChild(s);
}

/* 2. 시계열 */
function drawTS(){
  const se=DATA.markets[MK].series.filter(p=>p.ar!=null);
  const W_=1100,H=260,L=46,R=52,T=14,B=26, n=se.length;
  const s=svg(W_,H);
  const ars=se.map(p=>p.ar), pxs=se.map(p=>Math.log(p.px));
  const a0=Math.min(...ars),a1=Math.max(...ars),p0=Math.min(...pxs),p1=Math.max(...pxs);
  const X=i=>L+i/(n-1)*(W_-L-R), YA=v=>H-B-(v-a0)/(a1-a0)*(H-T-B), YP=v=>H-B-(v-p0)/(p1-p0)*(H-T-B);
  for(let i=0;i<=4;i++){const v=a0+(a1-a0)*i/4;
    el(s,'line',{x1:L,x2:W_-R,y1:YA(v),y2:YA(v),stroke:'var(--grid)','stroke-width':1});
    el(s,'text',{x:L-6,y:YA(v)+4,fill:'var(--muted)','font-size':11,'text-anchor':'end'},v.toFixed(2));}
  const ci=se.findIndex(p=>p.d>=DATA.cut);
  if(ci>0){el(s,'line',{x1:X(ci),x2:X(ci),y1:T,y2:H-B,stroke:'var(--warn)','stroke-dasharray':'4 4','stroke-width':1.3});
    el(s,'rect',{x:L,y:T,width:X(ci)-L,height:H-T-B,fill:'rgba(217,163,38,0.06)'});}
  el(s,'polyline',{points:se.map((p,i)=>`${X(i)},${YP(Math.log(p.px))}`).join(' '),
    fill:'none',stroke:'#6b6a64','stroke-width':1.4});
  el(s,'polyline',{points:se.map((p,i)=>`${X(i)},${YA(p.ar)}`).join(' '),
    fill:'none',stroke:'var(--pos)','stroke-width':1.6});
  for(let i=0;i<n;i+=Math.ceil(n/8)) el(s,'text',{x:X(i),y:H-8,fill:'var(--muted)','font-size':11,'text-anchor':'middle'},se[i].d.slice(0,4));
  $('#ts').innerHTML=''; $('#ts').appendChild(s);
}

/* 3. CCF */
function drawCCF(){
  const c=DATA.markets[MK][W].ccf, W_=1100,H=230,L=46,R=14,T=16,B=34;
  const s=svg(W_,H), mx=Math.max(...c.map(z=>Math.abs(z.r||0)))*1.15||0.1;
  const bw=(W_-L-R)/c.length*0.7;
  const X=i=>L+(i+0.5)/c.length*(W_-L-R), Y=v=>T+(H-T-B)/2-(v/mx)*(H-T-B)/2;
  el(s,'line',{x1:L,x2:W_-R,y1:Y(0),y2:Y(0),stroke:'var(--axis)','stroke-width':1});
  [0.5,-0.5,1,-1].forEach(f=>{const v=mx*f*0.8;
    el(s,'line',{x1:L,x2:W_-R,y1:Y(v),y2:Y(v),stroke:'var(--grid)','stroke-width':1});
    el(s,'text',{x:L-6,y:Y(v)+4,fill:'var(--muted)','font-size':11,'text-anchor':'end'},v.toFixed(2));});
  c.forEach((z,i)=>{ if(z.r==null)return;
    const h=Math.abs(Y(z.r)-Y(0));
    el(s,'rect',{x:X(i)-bw/2,y:Math.min(Y(z.r),Y(0)),width:bw,height:Math.max(h,1),
      fill:z.k===0?'#fff':(z.r>0?'var(--pos)':'var(--neg)'),opacity:z.k===0?1:0.85});
    if(z.k%3===0) el(s,'text',{x:X(i),y:H-14,fill:'var(--muted)','font-size':11,'text-anchor':'middle'},z.k);});
  el(s,'text',{x:L,y:H-2,fill:'var(--muted)','font-size':11},'← 지수가 폭을 선행      lag(개월)      폭이 지수를 선행 →');
  $('#ccf').innerHTML=''; $('#ccf').appendChild(s);
}

/* 4~8 표 */
function tbl(cols,rows){
  let h='<table><tr>'+cols.map(c=>`<th>${c}</th>`).join('')+'</tr>';
  h+=rows.map(r=>'<tr>'+r.map(c=>`<td>${c}</td>`).join('')+'</tr>').join('');
  return h+'</table>';
}
function drawIC(){
  const b=DATA.markets[MK][W];
  const rows=b.ic.map(r=>{
    const pass=r.v.map((v,i)=>v!=null&&Math.abs(v)>=0.10&&r.n>=60?[1,3,6,12][i]:null).filter(Boolean);
    const p12=r.v[3]!=null&&Math.abs(r.v[3])>=0.10&&r.n>=60;
    // 괴리 신호는 정의상 지수 수익을 품고 있다 — 6절 분해 결과를 여기서 바로 경고한다
    const dv=b.decomp, bre=dv[0].v[2], rev=dv[1].v[2], tot=dv[2].v[2];
    const fake = r.name.indexOf('괴리')>=0 && Math.abs(bre) < Math.abs(rev)/2;
    const nm = r.name + (fake?' <span class="dim" style="font-size:11px">※ 6절 참조</span>':'');
    return [nm, ...r.v.map(v=>`<span class="${cls(v)}">${num(v)}</span>`),
      fake?'<span class="pill mid">통과하나 폭 아님</span>'
      :(p12?'<span class="pill ok">12개월 통과</span>'
        :(pass.length?`<span class="pill mid">${pass.join('·')}개월만</span>`:'<span class="pill no">탈락</span>'))];
  });
  $('#ic').innerHTML=tbl(['신호','1개월','3개월','6개월','12개월','대시보드 기준'],rows)
    +`<div class="note" style="margin:10px 0 0">표본 ${b.n_months}개월 · ${b.start} ~ ${b.end}
      ${b.ic.some(r=>r.name.indexOf('괴리')>=0)?
      '<br>※ \'A/D선 − 지수 괴리\'는 정의에 지수 12개월수익이 음부호로 들어가 있다. '
      +'6절 분해를 먼저 볼 것 — 12개월 예측력 '+num(DATA.markets[MK][W].decomp[2].v[2])
      +' 중 폭 몫은 '+num(DATA.markets[MK][W].decomp[0].v[2])+' 뿐이다.':''}</div>`;
}
function drawQuint(){
  const q=DATA.markets[MK][W].quint; let h='';
  for(const hz of [6,12]){ const o=q[hz]; if(!o){continue;}
    const rows=o.rows.map(r=>[`${r.bin}분위 <span class="dim">(${r.lo}~${r.hi})</span>`,
      `<span class="${r.ret>0?'pos':'neg'}">${r.ret>0?'+':''}${r.ret.toFixed(1)}%</span>`,`${r.win}%`,r.n]);
    h+=`<div class="card"><b>${hz}개월 후</b> ${tbl(['폭 구간','평균수익','승률','n'],rows)}
      <div class="note" style="margin:10px 0 0">기울기 NW t=${num(o.t,2)} · p=${o.p}
      ${o.p<0.05?'<span class="pill ok">유의</span>':'<span class="pill no">유의하지 않음</span>'}</div></div>`;}
  $('#quint').innerHTML=h||'<div class="card dim">표본 부족</div>';
}
function drawDecomp(){
  const d=DATA.markets[MK][W].decomp;
  $('#decomp').innerHTML=tbl(['구성요소','3개월','6개월','12개월'],
    d.map(r=>[r.name,...r.v.map(v=>`<span class="${cls(v)}">${num(v)}</span>`)]))
    +'<div class="note" style="margin:10px 0 0">②가 ③을 거의 다 설명하면 그 예측력은 폭이 아니라 지수 평균회귀다.</div>';
}
function drawOOS(){
  const o=DATA.markets[MK][W].oos;
  $('#oos').innerHTML=tbl(['신호','6개월 (앞/뒤)','','12개월 (앞/뒤)',''],
    o.map(r=>[r.name,
      `${num(r.v[0].a,2)} / ${num(r.v[0].b,2)}`, r.v[0].ok?'<span class="pill ok">유지</span>':'<span class="pill no">뒤집힘</span>',
      `${num(r.v[1].a,2)} / ${num(r.v[1].b,2)}`, r.v[1].ok?'<span class="pill ok">유지</span>':'<span class="pill no">뒤집힘</span>']));
}
function drawOV(){
  const o=DATA.markets[MK].overlap||[];
  $('#ov').innerHTML=o.length?tbl(['기존 지표','순위상관','n'],
    o.map(r=>[r.name,`<span class="${cls(r.r)}">${num(r.r)}</span>`,r.n]))
    :'<div class="dim">build_dashboard 로드 실패 — 중복도 생략</div>';
}
function drawVerdict(){
  const c=DATA.markets[MK].clean, a=DATA.markets[MK].all;
  const g=(b,nm)=>{const r=b.ic.find(z=>z.name===nm); return r?r.v[3]:null;};
  const s3c=g(c,'AR 3개월평균'), s3a=g(a,'AR 3개월평균');
  const peak=c.ccf.reduce((m,z)=>Math.abs(z.r||0)>Math.abs(m.r||0)?z:m,c.ccf[0]);
  const q6=c.quint[6];
  const chk=[
    ['12개월 지평에서 |IC| ≥ 0.10', Math.abs(s3c||0)>=0.10],
    ['폭이 지수를 선행 (CCF 최대가 k>0)', peak.k>0],
    ['편향 제거 후에도 결론이 같음', Math.sign(s3c||0)===Math.sign(s3a||0)&&Math.abs(s3c||0)>=0.10],
    ['6개월 지평 5분위 기울기 유의 (p<0.05)', !!(q6&&q6.p<0.05)],
  ];
  const ok=chk.filter(z=>z[1]).length;
  $('#verdict').innerHTML=`<div class="card">
    <div style="display:flex;gap:26px;align-items:center;flex-wrap:wrap">
      <div><div class="sub">편입 기준 통과</div><div class="big">${ok} / ${chk.length}</div></div>
      <div><div class="sub">CCF 최대 상관</div><div class="big">k=${peak.k>0?'+':''}${peak.k}개월
        <span style="font-size:15px;color:var(--muted)">r=${num(peak.r,2)}</span></div></div>
      <div><div class="sub">AR 3개월평균 12M IC</div><div class="big ${cls(s3c)}">${num(s3c)}
        <span style="font-size:15px;color:var(--muted)">전구간 ${num(s3a)}</span></div></div>
    </div>
    <table style="margin-top:14px">${chk.map(z=>`<tr><td>${z[0]}</td><td style="width:90px">
      ${z[1]?'<span class="pill ok">통과</span>':'<span class="pill no">탈락</span>'}</td></tr>`).join('')}</table>
  </div>`;
}
function render(){
  const b=DATA.markets[MK][W];
  $('#hdr').textContent=`${MK} · ${b.start}~${b.end} · ${b.n_months}개월 · 평균 종목수 ${Math.round(b.avgN)}`;
  drawVerdict();drawCov();drawTS();drawCCF();drawIC();drawQuint();drawDecomp();drawOOS();drawOV();
}
document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  const k=t.dataset.mk?'mk':'w';
  document.querySelectorAll(`.tab[data-${k}]`).forEach(x=>x.classList.remove('active'));
  t.classList.add('active'); if(k==='mk')MK=t.dataset.mk; else W=t.dataset.w; render();});
render();
</script>
</div></body></html>
"""

if __name__ == '__main__':
    main()
