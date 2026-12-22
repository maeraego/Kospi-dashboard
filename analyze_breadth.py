# -*- coding: utf-8 -*-
"""
analyze_breadth.py — 등락비율(상승/전체)이 KOSPI 강세·약세를 몇 개월 앞서 알려주는가?
입력: breadth_daily.parquet (collect_breadth.py), krx_daily.parquet (KOSPI_종가)
출력: breadth_report.html (단독 실행형, CDN 없음), breadth_report.png, breadth_monthly.parquet, breadth_stats.csv

검증 절차 (research-findings 규칙 준수)
 1) 원시 CCF vs AR 프리화이트닝 CCF (±12개월, Bonferroni 25 lag)
 2) IC: Spearman(신호_t, KOSPI 선행수익률 t+1일 진입 → h개월) h=1,3,6,12, 비중첩 표본 t값
 3) 시점일치(expanding) 분위수 → 분위별 선행수익률·상승확률 (look-ahead 없음)
 4) 극단값 펄스: Zweig 브레드스 스러스트 이벤트 스터디
 신호 3종: B=월평균 상승비율(수준), DIV=AD라인 6M 변화 백분위 − KOSPI 6M 수익률 백분위(가격에 없는 정보 = 내생성 완화),
          THRUST=일간 이벤트
"""
import os, io, sys, base64, warnings
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
warnings.filterwarnings('ignore')
import numpy as np, pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
from scipy import stats
from statsmodels.tsa.ar_model import AutoReg, ar_select_order

# ---------- 폰트 ----------
for f in ['Malgun Gothic', 'NanumGothic', 'AppleGothic']:
    if any(f == x.name for x in fm.fontManager.ttflist):
        plt.rcParams['font.family'] = f; break
plt.rcParams['axes.unicode_minus'] = False
BG, PANEL, FG, GRID = '#0b0f14', '#121821', '#d7dde5', '#253041'
AMBER, CYAN, RED, GREEN, GRAY = '#ffb000', '#3ec7e0', '#ff5a5f', '#3ddc84', '#7c8796'
plt.rcParams.update({'figure.facecolor': BG, 'axes.facecolor': PANEL, 'axes.edgecolor': GRID,
                     'axes.labelcolor': FG, 'xtick.color': FG, 'ytick.color': FG, 'text.color': FG,
                     'grid.color': GRID, 'axes.grid': True, 'grid.linewidth': 0.5})

BR = os.environ.get('BREADTH_FILE', 'breadth_daily.parquet')
b = pd.read_parquet(BR).sort_index()
px = pd.read_parquet('krx_daily.parquet')['KOSPI_종가'].dropna()
b = b[b['전체'] > 0]
px = px[px.index >= b.index[0]]
b = b.reindex(px.index).dropna()
P = px.reindex(b.index)

# ---------- 일간 지표 ----------
d = pd.DataFrame(index=b.index)
d['R'] = b['상승'] / b['전체']                               # 사용자 정의: 상승/전체
d['AD'] = (b['상승'] - b['하락']) / b['전체']
d['ADline'] = (b['상승'] - b['하락']).cumsum()
z = b['상승'] / (b['상승'] + b['하락']).replace(0, np.nan)
d['ZW'] = z.ewm(span=10, adjust=False).mean()
# Zweig thrust: 10일 이내 0.40 미만 → 0.615 초과
low_recent = (d['ZW'] < 0.40).rolling(10, min_periods=1).max().astype(bool)
cross = (d['ZW'] > 0.615) & (d['ZW'].shift(1) <= 0.615) & low_recent
ev = []
for t in d.index[cross]:
    if not ev or (t - ev[-1]).days > 60:                    # 60일 내 중복 제거
        ev.append(t)

# ---------- 월간 패널 ----------
me = d.groupby(d.index.to_period('M')).tail(1).index          # 실제 월말 거래일
m = pd.DataFrame(index=me)
m['KOSPI'] = P.reindex(me)
m['B'] = d['R'].groupby(d.index.to_period('M')).mean().values
m['AD6'] = d['ADline'].reindex(me).diff(6)
m['K6'] = np.log(m['KOSPI']).diff(6)
def exp_pct(s, minp=36):
    # 시점일치 백분위: t 시점 값을 t 이전 값들 대비 순위로 (NaN 제거 후 원래 인덱스로 복원)
    s0 = s.dropna()
    out = s0.expanding(minp).apply(lambda x: stats.percentileofscore(x[:-1], x[-1]) / 100, raw=True)
    return out.reindex(s.index)
m['DIV'] = exp_pct(m['AD6']) - exp_pct(m['K6'])
m['r'] = np.log(m['KOSPI']).diff()

# 선행수익률: t월말 종가 신호 → t+1 거래일 종가 진입 → h개월 뒤 월말 청산
idx = list(P.index)
pos = {t: i for i, t in enumerate(idx)}
for h in (1, 3, 6, 12):
    f = []
    for k, t in enumerate(me):
        if k + h >= len(me) or pos[t] + 1 >= len(idx):
            f.append(np.nan); continue
        f.append(np.log(P.iloc[pos[me[k + h]]] / P.iloc[pos[t] + 1]))
    m[f'F{h}'] = f

# ---------- 1) CCF ----------
LAGS = range(-12, 13)
def ccf(x, y):
    out = {}
    for k in LAGS:                                           # corr(x_t, y_{t+k}); k>0 → x 선행
        out[k] = pd.Series(x).corr(pd.Series(y).shift(-k))
    return pd.Series(out)
cc = m[['B', 'r']].dropna()
x = cc['B'] - cc['B'].mean()
raw = ccf(x.values, cc['r'].values)
p = ar_select_order(x.values, maxlag=12, ic='aic', trend='n').ar_lags
p = max(p) if p else 1
ar = AutoReg(x.values, lags=p, trend='n').fit()
phi = ar.params
def arfilter(s):
    s = np.asarray(s); e = s.copy()
    for i in range(1, p + 1):
        e[p:] -= phi[i - 1] * s[p - i:-i]
    return e[p:]
pw = ccf(arfilter(x.values), arfilter(cc['r'].values - cc['r'].mean()))
n_eff = len(cc) - p
band95 = 1.96 / np.sqrt(n_eff)
bonf = stats.norm.ppf(1 - 0.05 / 2 / len(LAGS)) / np.sqrt(n_eff)

# ---------- 2) IC ----------
ic_rows = []
for sig in ('B', 'DIV'):
    for h in (1, 3, 6, 12):
        s = m[[sig, f'F{h}']].dropna()
        rho = stats.spearmanr(s[sig], s[f'F{h}'])[0]
        s_no = s.iloc[::h]                                   # 비중첩 표본
        rho_no, pv = stats.spearmanr(s_no[sig], s_no[f'F{h}'])
        ic_rows.append(dict(신호=sig, h=h, IC=rho, IC_비중첩=rho_no, p_비중첩=pv, n=len(s_no)))
ic = pd.DataFrame(ic_rows)

# ---------- 3) 시점일치 분위수 ----------
m['B_pct'] = exp_pct(m['B'], 60)
m['DIV_pct'] = exp_pct(m['DIV'], 60)
def bucket(s):
    return pd.cut(s, [-.01, .2, .4, .6, .8, 1.01], labels=['Q1(약)', 'Q2', 'Q3', 'Q4', 'Q5(강)'])
q_rows = []
for sig in ('B', 'DIV'):
    g = bucket(m[f'{sig}_pct'])
    for h in (3, 6, 12):
        for qq, s in m.groupby(g)[f'F{h}']:
            s = s.dropna()
            q_rows.append(dict(신호=sig, h=h, 분위=qq, 평균수익률=s.mean(), 상승확률=(s > 0).mean(), n=len(s)))
    for h in (3, 6, 12):
        s = m[f'F{h}'].dropna()
        q_rows.append(dict(신호=sig, h=h, 분위='전체', 평균수익률=s.mean(), 상승확률=(s > 0).mean(), n=len(s)))
qt = pd.DataFrame(q_rows)

# ---------- 4) 스러스트 이벤트 ----------
er = []
for t in ev:
    i0 = pos[t] + 1
    row = dict(일자=t.date())
    for h, nd in ((1, 21), (3, 63), (6, 126), (12, 252)):
        row[f'F{h}'] = np.log(P.iloc[i0 + nd] / P.iloc[i0]) if i0 + nd < len(P) else np.nan
    er.append(row)
evt = pd.DataFrame(er)
lr = np.log(P)
base = {h: (lr.shift(-nd) - lr).dropna() for h, nd in ((1, 21), (3, 63), (6, 126), (12, 252))}

# ---------- 차트 ----------
fig = plt.figure(figsize=(16, 15), dpi=200)
gs = fig.add_gridspec(3, 2, hspace=0.38, wspace=0.18)
ax = fig.add_subplot(gs[0, :])
ax.semilogy(m.index, m['KOSPI'], color=AMBER, lw=1.4, label='KOSPI (로그)')
ax2 = ax.twinx(); ax2.grid(False)
ax2.plot(m.index, m['B'].rolling(3).mean(), color=CYAN, lw=1, alpha=.85, label='상승비율 3M 평균')
ax2.axhline(m['B'].mean(), color=GRAY, ls=':', lw=.8)
for t in ev: ax.axvline(t, color=GREEN, lw=.6, alpha=.6)
ax.set_title(f'KOSPI vs 월평균 상승종목비율  ({m.index[0]:%Y.%m}–{m.index[-1]:%Y.%m})  | 초록선 = Zweig 스러스트', loc='left', fontsize=12, color=FG)
ax.legend(loc='upper left', facecolor=PANEL, edgecolor=GRID); ax2.legend(loc='lower right', facecolor=PANEL, edgecolor=GRID)

ax = fig.add_subplot(gs[1, 0])
L = np.array(list(LAGS))
ax.bar(L - .2, raw.values, .4, color=GRAY, label='원시 CCF')
ax.bar(L + .2, pw.values, .4, color=CYAN, label=f'프리화이트닝 (AR{p})')
for v, c, s in ((band95, AMBER, '95%'), (bonf, RED, 'Bonferroni')):
    ax.axhline(v, color=c, ls='--', lw=.8); ax.axhline(-v, color=c, ls='--', lw=.8)
ax.set_xlabel('lag k (개월)   k>0: 상승비율이 KOSPI 수익률을 선행'); ax.set_title('CCF: 상승비율_t vs KOSPI 월수익률_t+k', loc='left')
ax.legend(facecolor=PANEL, edgecolor=GRID, fontsize=8)

ax = fig.add_subplot(gs[1, 1])
for j, (sig, c) in enumerate((('B', CYAN), ('DIV', AMBER))):
    s = ic[ic['신호'] == sig]
    ax.bar(np.arange(4) + (j - .5) * .38, s['IC_비중첩'], .38, color=c, label={'B': '상승비율 수준', 'DIV': '브레드스 괴리(DIV)'}[sig])
    for xx, (v, pv) in enumerate(zip(s['IC_비중첩'], s['p_비중첩'])):
        ax.text(xx + (j - .5) * .38, v + (.01 if v >= 0 else -.03), f'p={pv:.2f}', ha='center', fontsize=7, color=FG)
ax.axhline(0, color=GRAY, lw=.8); ax.set_xticks(range(4)); ax.set_xticklabels(['1M', '3M', '6M', '12M'])
ax.set_title('IC (Spearman, 비중첩 표본) — 신호 vs KOSPI 선행수익률', loc='left'); ax.legend(facecolor=PANEL, edgecolor=GRID, fontsize=8)

for j, sig in enumerate(('B', 'DIV')):
    ax = fig.add_subplot(gs[2, j])
    s = qt[(qt['신호'] == sig) & (qt['h'] == 6)]
    cols = [RED, '#ff9a7a', GRAY, '#7fe0a8', GREEN, AMBER]
    ax.bar(s['분위'].astype(str), s['평균수익률'] * 100, color=cols[:len(s)])
    for xx, (v, hp, nn) in enumerate(zip(s['평균수익률'] * 100, s['상승확률'], s['n'])):
        ax.text(xx, v + (.3 if v >= 0 else -1.2), f'{hp:.0%}\nn={nn}', ha='center', fontsize=8)
    ax.axhline(0, color=GRAY, lw=.8); ax.margins(y=0.22)
    ax.set_title(f'{"상승비율 수준" if sig=="B" else "브레드스 괴리"} 분위별 6M 선행수익률(%) · 상승확률 — 시점일치 분위', loc='left', fontsize=10)
fig.text(.01, .005, '데이터: ' + os.environ.get('BREADTH_SRC', 'KRX(pykrx)') + ' 전종목 일별 등락 · 신호 t월말 → t+1일 진입 · 분위수는 expanding(look-ahead 없음)', color=GRAY, fontsize=8)
fig.savefig('breadth_report.png', facecolor=BG, bbox_inches='tight')
buf = io.BytesIO(); fig.savefig(buf, format='png', facecolor=BG, bbox_inches='tight', dpi=110)
img = base64.b64encode(buf.getvalue()).decode()

# ---------- 판정 ----------
sig_lead = [k for k in range(1, 13) if abs(pw[k]) > bonf]
sig_lag = [k for k in range(-12, 0) if abs(pw[k]) > bonf]
lines = []
lines.append(f'프리화이트닝 후 Bonferroni 유의 lag — 선행(k>0): {sig_lead or "없음"}, 후행(k<0): {sig_lag or "없음"}, 동행 k=0: {pw[0]:+.3f}')
best = ic.loc[ic['p_비중첩'].idxmin()]
lines.append(f'가장 강한 IC: {best["신호"]} {int(best["h"])}M  IC={best["IC_비중첩"]:+.3f} (p={best["p_비중첩"]:.3f}, n={int(best["n"])})')
if len(evt):
    lines.append(f'Zweig 스러스트 {len(evt)}회: 12M 평균 {evt["F12"].mean():+.1%} (상승 {(evt["F12"]>0).mean():.0%}) vs 무조건 {base[12].mean():+.1%} (상승 {(base[12]>0).mean():.0%})')
last = m.iloc[-1]
lines.append(f'현재({m.index[-1]:%Y-%m}) 상승비율 {last["B"]:.1%} → 역사적 백분위 {last["B_pct"]:.0%}, 괴리 백분위 {last["DIV_pct"]:.0%}' if pd.notna(last['B_pct']) else '현재 백분위: 데이터 없음')

def tbl(df, fmt):
    h = '<tr>' + ''.join(f'<th>{c}</th>' for c in df.columns) + '</tr>'
    for _, r in df.iterrows():
        h += '<tr>' + ''.join(f'<td>{fmt.get(c, "{}").format(v) if pd.notna(v) else "데이터 없음"}</td>' for c, v in r.items()) + '</tr>'
    return f'<table>{h}</table>'
evt_tbl = tbl(evt, {f'F{h}': '{:+.1%}' for h in (1, 3, 6, 12)}) if len(evt) else '<p>이벤트 없음</p>'
html = f'''<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>KOSPI 등락비율 선행성 검증</title><style>
body{{background:{BG};color:{FG};font-family:"Malgun Gothic",system-ui,sans-serif;margin:0;padding:20px;max-width:1200px;margin:auto}}
h1{{color:{AMBER};font-size:22px;border-bottom:1px solid {GRID};padding-bottom:8px}} h2{{color:{CYAN};font-size:16px;margin-top:28px}}
.box{{background:{PANEL};border:1px solid {GRID};padding:12px 16px;border-left:3px solid {AMBER}}} .box li{{margin:4px 0}}
table{{border-collapse:collapse;font-size:12px;margin:8px 0;font-variant-numeric:tabular-nums}} th,td{{border:1px solid {GRID};padding:4px 8px;text-align:right}} th{{background:#1a2230;color:{AMBER}}}
img{{width:100%;border:1px solid {GRID}}} .note{{color:{GRAY};font-size:12px}}</style></head><body>
<h1>KOSPI 상승종목비율(상승/전체)의 강세·약세 선행성 검증</h1>
<div class="box"><ul>{''.join(f'<li>{l}</li>' for l in lines)}</ul></div>
<img src="data:image/png;base64,{img}" alt="chart">
<h2>IC (Spearman)</h2>{tbl(ic, {'IC': '{:+.3f}', 'IC_비중첩': '{:+.3f}', 'p_비중첩': '{:.3f}'})}
<h2>분위별 선행수익률 (시점일치 expanding 분위)</h2>{tbl(qt, {'평균수익률': '{:+.2%}', '상승확률': '{:.0%}'})}
<h2>Zweig 브레드스 스러스트 이벤트</h2>{evt_tbl}
<p class="note">무조건 기준: 1M {base[1].mean():+.1%} · 3M {base[3].mean():+.1%} · 6M {base[6].mean():+.1%} · 12M {base[12].mean():+.1%}<br>
CCF: AR({p}) 프리화이트닝, n={n_eff}, 95% 밴드 ±{band95:.3f}, Bonferroni(25 lag) ±{bonf:.3f}. 신호 t월말 종가 → t+1 거래일 진입.</p>
</body></html>'''
open('breadth_report.html', 'w', encoding='utf-8').write(html)
m.to_parquet('breadth_monthly.parquet')
pd.concat([ic.assign(구분='IC'), qt.assign(구분='분위')]).to_csv('breadth_stats.csv', index=False, encoding='utf-8-sig')
print('\n'.join(lines))
print('→ breadth_report.html / breadth_report.png 생성')
