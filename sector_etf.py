# -*- coding: utf-8 -*-
"""
sector_etf.py — 메인 대시보드의 '섹터 ETF 기간수익' 섹션

  유니버스: etf_meta.csv 의 섹터별 '가장 오래 상장된 ETF' 1개 (momentum_etf.load() 와 같은 규칙).
  가격: etf_daily.parquet (네이버 일봉 종가, 집 PC가 매일 갱신해 push).
  벤치마크: KODEX 200 (069500, 코스피200 추종) — '코스피200 대비 초과'의 기준.
            코스피 지수(krx_daily)는 참고 행으로만 붙인다.

  기간수익: 기준일 종가 ÷ (기준일 − N) 이전 마지막 종가 − 1.
            1주=7일, 2주=14일, 1개월·3개월·6개월·1년·3년 = 달력 기준.
            그 시점보다 늦게 상장된 ETF는 빈칸(—).
  연평균: 3년 연평균 = (1+3년 수익)^(1/3) − 1 · 상장 이후 연평균 = 상장 첫 종가부터.
  초과: 같은 기간 KODEX 200 수익과의 차이(%p). 연평균은 연평균끼리의 차이.

  build_dashboard.py 가 section_html() 을 불러 body 에 붙인다.
  이 섹션이 실패해도 메인 대시보드는 그대로 빌드되도록 호출부에서 예외를 삼킨다.
  클라우드는 pandas·numpy·pyarrow 만 설치하므로 다른 패키지를 쓰지 마라.
"""
import json
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
META = os.path.join(HERE, 'etf_meta.csv')
DAILY = os.path.join(HERE, 'etf_daily.parquet')
KRX = os.path.join(HERE, 'krx_daily.parquet')
BENCH = '069500'

PERIODS = [('w1', '1주', pd.DateOffset(days=7)), ('w2', '2주', pd.DateOffset(days=14)),
           ('m1', '1개월', pd.DateOffset(months=1)), ('m3', '3개월', pd.DateOffset(months=3)),
           ('m6', '6개월', pd.DateOffset(months=6)), ('y1', '1년', pd.DateOffset(years=1)),
           ('y3', '3년', pd.DateOffset(years=3))]
CHART_DAYS = pd.DateOffset(years=3, days=10)


def _universe():
    meta = pd.read_csv(META, dtype={'code': str}, parse_dates=['listed'])
    meta = meta.dropna(subset=['listed']).sort_values('listed')
    return meta.drop_duplicates('group', keep='first').set_index('code')


def _ret(s, asof, off):
    """asof 종가 / (asof-off 이전 마지막 종가) - 1. 그 이전 데이터가 없으면 None."""
    s = s.dropna()
    s = s[s.index <= asof]
    if s.empty:
        return None
    base = s[s.index <= asof - off]
    if base.empty:
        return None
    return float(s.iloc[-1] / base.iloc[-1] - 1)


def _cagr(s, asof):
    s = s.dropna()
    s = s[s.index <= asof]
    if len(s) < 2:
        return None, None
    yrs = (s.index[-1] - s.index[0]).days / 365.25
    if yrs < 1:
        return None, s.index[0]
    return float((s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1), s.index[0]


def _strategy_weights(px):
    """현재 6·3·3 모멘텀 전략이 들고 갈 목표 비중 (kiwoom_trader 와 같은 규칙). 실패하면 {}."""
    try:
        import momentum_etf as m
        mpx = px.where(px > 0).resample('ME').last()
        this_m = px.dropna(how='all').index[-1] + pd.offsets.MonthEnd(0)
        mpx = mpx[mpx.index < this_m]
        for c in mpx:
            fv = mpx[c].first_valid_index()
            if fv is not None:
                mpx.loc[fv, c] = np.nan
        _, _, picks = m.run_one(mpx, 6, 3, 3)
        ends = sorted(picks)[-3:]
        w = {}
        for t in ends:
            for c in picks[t]:
                w[c] = w.get(c, 0) + 1 / 9
        return w
    except Exception:
        return {}


def build_data():
    uni = _universe()
    daily = pd.read_parquet(DAILY)
    codes = [c for c in uni.index if c in daily.columns]
    px = daily[codes + ([BENCH] if BENCH in daily.columns else [])].where(lambda d: d > 0)
    asof = px[codes].dropna(how='all').index[-1]
    rows = []

    def row(code, label, sub, s, kind):
        s = s.dropna()
        r = {'code': code, 'sector': label, 'etf': sub, 'kind': kind}
        ss = s.dropna()
        r['px'] = float(ss.iloc[-1]) if len(ss) else None
        r['last'] = f'{ss.index[-1]:%Y-%m-%d}' if len(ss) else None
        # 갱신이 멈춘 종목: 기준일보다 5일 넘게 오래된 종가로 수익을 내면 틀린 숫자가 된다 → 비운다
        r['stale'] = bool(len(ss) and ss.index[-1] < asof - pd.Timedelta(days=5))
        if r['stale'] or not len(ss):
            s = s.iloc[:0]
        for k, _, off in PERIODS:
            r[k] = _ret(s, asof, off)
        y3 = r['y3']
        r['a3'] = None if y3 is None else (1 + y3) ** (1 / 3) - 1
        r['ai'], first = _cagr(s, asof)
        r['since'] = f'{first:%Y-%m}' if first is not None else None
        return r

    bench = px[BENCH] if BENCH in px else None
    if bench is not None:
        rows.append(row(BENCH, 'KODEX 200', '코스피200 추종 · 벤치마크', bench, 'bench'))
    try:
        k = pd.read_parquet(KRX)['KOSPI_종가']
        rows.append(row('KOSPI', '코스피 지수', '참고 · 가격지수', k, 'ref'))
    except Exception:
        pass
    w = _strategy_weights(px[codes])
    for c in codes:
        r = row(c, uni.loc[c, 'group'], uni.loc[c, 'name'], px[c], 'etf')
        r['w'] = round(w.get(c, 0), 4)
        rows.append(r)

    # 초과 = 같은 기간 KODEX 200 대비 %p
    b = next((r for r in rows if r['kind'] == 'bench'), None)
    keys = [k for k, _, _ in PERIODS] + ['a3', 'ai']
    for r in rows:
        r['ex'] = {k: (None if b is None or r[k] is None or b[k] is None else r[k] - b[k]) for k in keys}
        if b is not None and r['ai'] is not None and b['ai'] is not None and r['kind'] != 'bench':
            # 상장 이후 연평균은 기간이 서로 달라 단순 차이가 오해를 부른다 → 같은 기간 KODEX 200 연평균과 비교
            bs = bench[bench.index >= pd.Timestamp(r['since'] + '-01')]
            ba, _ = _cagr(bs, asof)
            r['ex']['ai'] = None if ba is None else r['ai'] - ba

    # 차트용 일봉 (최근 3년+): 날짜 배열 하나 + 종목별 종가 배열
    cut = asof - CHART_DAYS
    ch = px[px.index >= cut]
    ch = ch[ch.index <= asof]
    try:
        kk = pd.read_parquet(KRX)['KOSPI_종가'].reindex(ch.index).ffill()
    except Exception:
        kk = None
    series = {c: [None if pd.isna(v) else round(float(v), 2) for v in ch[c]] for c in ch.columns}
    if kk is not None:
        series['KOSPI'] = [None if pd.isna(v) else round(float(v), 2) for v in kk]
    return {
        'asof': f'{asof:%Y-%m-%d}',
        'periods': [[k, lab] for k, lab, _ in PERIODS],
        'rows': rows,
        'dates': [f'{d:%Y-%m-%d}' for d in ch.index],
        'series': series,
        'n': len(codes),
        'bench_stale': next((r['last'] for r in rows if r['kind'] == 'bench' and r['stale']), None),
    }


CSS = '''
.se-ctrl{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:12px}
.se-ctrl .se-lab{font-size:11px;color:var(--mut);margin-right:2px}
.se-b{background:#0f1626;color:#b9c4d4;border:1px solid var(--line);border-radius:6px;font-size:12px;padding:4px 10px;cursor:pointer;font-family:inherit}
.se-b.on{background:#22406a;border-color:#3b6ea8;color:#fff}
.se-gap{width:10px}
.se-note{font-size:11px;color:var(--mut);line-height:1.6;margin-top:8px}
.se-chart{position:relative;width:100%}
.se-chart svg{display:block;width:100%}
.se-chart text{fill:#8b98ab;font-size:10.5px;font-family:var(--mono)}
.se-tip{position:absolute;pointer-events:none;background:#0b1220;border:1px solid #33425e;border-radius:6px;padding:6px 8px;font-size:11px;color:#e6edf3;font-family:var(--mono);white-space:nowrap;z-index:5;display:none;box-shadow:0 4px 14px rgba(0,0,0,.4)}
.se-tw{overflow-x:auto}
table.se-t{border-collapse:collapse;width:100%;font-size:12px;font-variant-numeric:tabular-nums}
.se-t th,.se-t td{padding:6px 8px;border-bottom:1px solid #1e2838;text-align:right;white-space:nowrap}
.se-t th{color:var(--mut);font-weight:600;cursor:pointer;user-select:none;position:sticky;top:0;background:var(--panel)}
.se-t th:hover{color:#e6edf3}
.se-t th .ar{display:inline-block;width:10px;color:#4a9fd4}
.se-t td:nth-child(1),.se-t th:nth-child(1),.se-t td:nth-child(2),.se-t th:nth-child(2){text-align:left}
.se-t td.etf{color:var(--mut);font-size:11px}
.se-t td.pos{color:#3fb37f}.se-t td.neg{color:#e5484d}.se-t td.na{color:#4b5566}
.se-t tr.bench td{background:#121a28;font-weight:600}
.se-t tr.ref td{background:#121a28;color:#9aa4b2}
.se-t tr.sel td:first-child{box-shadow:inset 3px 0 0 var(--sc,#4a9fd4)}
.se-t tbody tr.etf{cursor:pointer}
.se-t tbody tr.etf:hover td{background:#141d2d}
.se-badge{font-size:9.5px;color:#e0913b;border:1px solid #e0913b;border-radius:3px;padding:0 3px;margin-left:5px}
.se-sw{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px;vertical-align:middle}
'''

JS = r'''
(function(){
const D = window.SE_DATA; if (!D) return;
const P = D.periods, R = D.rows, dates = D.dates.map(s => new Date(s + 'T00:00:00'));
const PAL = ['#4a9fd4','#e0913b','#3fb37f','#c678dd','#e5484d','#d9c98a','#56b6c2','#f78c6c','#9aa4b2','#82aaff'];
let per = 'm6', mode = 'abs', sortK = 'm6', sortD = -1, sel = null;
const f1 = v => v == null ? '—' : (v > 0 ? '+' : '') + (v * 100).toFixed(1) + (mode === 'ex' ? '%p' : '%');
const val = (r, k) => mode === 'ex' ? r.ex[k] : r[k];
const lab = k => (P.find(p => p[0] === k) || [k, k === 'a3' ? '3년 연평균' : '상장 이후 연평균'])[1];
const etfs = R.filter(r => r.kind === 'etf');
function topSel() { return etfs.filter(r => r[per] != null).sort((a, b) => b[per] - a[per]).slice(0, 5).map(r => r.code); }
function colorOf(code) { const i = sel.indexOf(code); return i < 0 ? null : PAL[i % PAL.length]; }

function btns(id, items, cur, on) {
  const el = document.getElementById(id); el.innerHTML = '';
  items.forEach(([k, t]) => { const b = document.createElement('button'); b.className = 'se-b' + (k === cur ? ' on' : ''); b.textContent = t;
    b.onclick = () => on(k); el.appendChild(b); });
}
function ctrls() {
  btns('sePer', P, per, k => { per = k; sortK = k; sortD = -1; sel = topSel(); all(); });
  btns('seMode', [['abs', '수익률'], ['ex', 'KODEX 200 대비 초과']], mode, k => { mode = k; all(); });
}

// ── 막대: 선택 기간 순위 ──
function bars() {
  const el = document.getElementById('seBars'), tip = document.getElementById('seBarTip');
  const rs = R.filter(r => r.kind !== 'ref' && val(r, per) != null).sort((a, b) => val(b, per) - val(a, per));
  const vs = rs.map(r => val(r, per)), lo = Math.min(0, ...vs), hi = Math.max(0, ...vs);
  // 왼쪽: 섹터명 92px + 음수 값 글자 자리, 오른쪽: 양수 값 글자 자리
  const W = Math.max(300, el.clientWidth), rh = 19, m = {t: 6, r: hi > 0 ? 54 : 8, b: 8, l: 92 + (lo < 0 ? 50 : 0)}, H = m.t + m.b + rs.length * rh;
  const x = v => m.l + (v - lo) / ((hi - lo) || 1) * (W - m.l - m.r);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${lab(per)} 섹터 ETF 수익률 순위">`;
  s += `<line x1="${x(0)}" x2="${x(0)}" y1="${m.t}" y2="${H - m.b}" stroke="#3a475e"/>`;
  rs.forEach((r, i) => {
    const v = val(r, per), y = m.t + i * rh, bx = Math.min(x(0), x(v)), bw = Math.max(1, Math.abs(x(v) - x(0)));
    const c = r.kind === 'bench' ? '#e6edf3' : (v >= 0 ? '#3fb37f' : '#e5484d');
    s += `<g data-i="${i}"><rect x="0" y="${y}" width="${W}" height="${rh}" fill="transparent"/>`;
    s += `<rect x="${bx}" y="${y + 3}" width="${bw}" height="${rh - 6}" rx="2" fill="${c}" opacity="${r.kind === 'bench' ? .9 : .78}"/>`;
    s += `<text x="86" y="${y + rh / 2 + 3.5}" text-anchor="end" style="fill:${r.kind === 'bench' ? '#e6edf3' : '#b9c4d4'}">${r.sector}${r.w ? ' ★' : ''}</text>`;
    s += `<text x="${v >= 0 ? x(v) + 4 : x(v) - 4}" y="${y + rh / 2 + 3.5}" text-anchor="${v >= 0 ? 'start' : 'end'}">${f1(v)}</text></g>`;
  });
  s += '</svg>'; el.innerHTML = s; el.appendChild(tip);
  el.querySelectorAll('g[data-i]').forEach(g => {
    const r = rs[+g.dataset.i];
    g.onmousemove = ev => { const b = el.getBoundingClientRect();
      tip.style.display = 'block';
      tip.innerHTML = `<b>${r.sector}</b> ${r.etf}<br>${lab(per)} ${f1(r[per] == null ? null : (mode === 'ex' ? r.ex[per] : r[per]))}` +
        (mode === 'abs' && r.ex[per] != null && r.kind !== 'bench' ? ` · KODEX200 대비 ${(r.ex[per] > 0 ? '+' : '') + (r.ex[per] * 100).toFixed(1)}%p` : '');
      tip.style.left = Math.min(ev.clientX - b.left + 12, b.width - tip.offsetWidth - 4) + 'px'; tip.style.top = (ev.clientY - b.top - 8) + 'px'; };
    g.onmouseleave = () => { tip.style.display = 'none'; };
  });
}

// ── 선: 선택 기간 누적수익 (KODEX 200 + 선택 섹터) ──
function line() {
  const el = document.getElementById('seLine'), tip = document.getElementById('seLineTip');
  const offs = {w1: 7, w2: 14, m1: 31, m3: 92, m6: 183, y1: 366, y3: 1096};
  const end = dates[dates.length - 1], start = new Date(end - offs[per] * 864e5);
  let i0 = dates.findIndex(d => d >= start); if (i0 < 0) i0 = 0; if (i0 > 0) i0--;
  const idx = d3range(i0, dates.length);
  const codes = ['069500', ...sel];
  const ser = codes.map(c => { const a = D.series[c] || []; let base = null;
    for (const i of idx) { if (a[i] != null) { base = a[i]; break; } }
    const pts = idx.map(i => a[i] == null || base == null ? null : a[i] / base - 1);
    const pb = idx.map(i => { const b = D.series['069500']; return b[i]; });
    return {c, pts}; });
  if (mode === 'ex') { const b = ser[0].pts; ser.forEach(s => { if (s.c !== '069500') s.pts = s.pts.map((v, j) => v == null || b[j] == null ? null : v - b[j]); }); ser[0].pts = ser[0].pts.map(v => v == null ? null : 0); }
  const W = Math.max(300, el.clientWidth), H = 300, m = {t: 10, r: 14, b: 22, l: 50};
  const all = ser.flatMap(s => s.pts.filter(v => v != null)); const lo = Math.min(0, ...all), hi = Math.max(0, ...all);
  const pad = (hi - lo) * 0.06 || 0.01;
  const X = j => m.l + j / Math.max(1, idx.length - 1) * (W - m.l - m.r), Y = v => m.t + (hi + pad - v) / (hi - lo + 2 * pad) * (H - m.t - m.b);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${lab(per)} 누적 수익률: KODEX 200과 선택 섹터">`;
  const step = niceStep((hi - lo + 2 * pad) / 5);
  for (let v = Math.ceil((lo - pad) / step) * step; v <= hi + pad; v += step) {
    s += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="${Math.abs(v) < 1e-9 ? '#3a475e' : '#1e2838'}"/>`;
    s += `<text x="${m.l - 6}" y="${Y(v) + 3.5}" text-anchor="end">${(v * 100).toFixed(Math.abs(step) < 0.02 ? 1 : 0)}%</text>`; }
  const nt = Math.max(2, Math.floor((W - m.l - m.r) / 90));
  for (let k = 0; k <= nt; k++) { const j = Math.round(k / nt * (idx.length - 1)), d = dates[idx[j]];
    const t = offs[per] <= 366 ? `${d.getMonth() + 1}/${d.getDate()}` : `${String(d.getFullYear()).slice(2)}.${String(d.getMonth() + 1).padStart(2, '0')}`;
    s += `<text x="${X(j)}" y="${H - 6}" text-anchor="${k === 0 ? 'start' : k === nt ? 'end' : 'middle'}">${t}</text>`; }
  ser.slice().reverse().forEach(o => { const col = o.c === '069500' ? '#e6edf3' : colorOf(o.c); let dd = '', pen = false;
    o.pts.forEach((v, j) => { if (v == null) { pen = false; return; } dd += (pen ? 'L' : 'M') + X(j).toFixed(1) + ',' + Y(v).toFixed(1); pen = true; });
    s += `<path d="${dd}" fill="none" stroke="${col}" stroke-width="${o.c === '069500' ? 2.4 : 1.7}"${o.c === '069500' && mode === 'ex' ? ' stroke-dasharray="4 3"' : ''}/>`; });
  s += `<line id="seVl" x1="0" x2="0" y1="${m.t}" y2="${H - m.b}" stroke="#5b6678" opacity="0"/></svg>`;
  el.innerHTML = s; el.appendChild(tip);
  const svg = el.querySelector('svg'), vl = svg.querySelector('#seVl');
  svg.onmousemove = ev => { const b = svg.getBoundingClientRect(), px = (ev.clientX - b.left) * W / b.width;
    const j = Math.max(0, Math.min(idx.length - 1, Math.round((px - m.l) / (W - m.l - m.r) * (idx.length - 1))));
    vl.setAttribute('x1', X(j)); vl.setAttribute('x2', X(j)); vl.setAttribute('opacity', 1);
    const d = dates[idx[j]];
    const lines = ser.map(o => ({o, v: o.pts[j]})).filter(z => z.v != null).sort((a, b) => b.v - a.v)
      .map(z => { const r = R.find(r => r.code === z.o.c); const col = z.o.c === '069500' ? '#e6edf3' : colorOf(z.o.c);
        return `<span class="se-sw" style="background:${col}"></span>${r ? r.sector : z.o.c} ${(z.v > 0 ? '+' : '') + (z.v * 100).toFixed(1)}%${mode === 'ex' ? 'p' : ''}`; });
    tip.style.display = 'block'; tip.innerHTML = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}<br>` + lines.join('<br>');
    const tx = ev.clientX - b.left; tip.style.left = (tx > b.width / 2 ? tx - tip.offsetWidth - 12 : tx + 12) + 'px'; tip.style.top = '8px'; };
  svg.onmouseleave = () => { tip.style.display = 'none'; vl.setAttribute('opacity', 0); };
  const lg = document.getElementById('seLgd');
  lg.innerHTML = `<span><span class="se-sw" style="background:#e6edf3"></span>KODEX 200${mode === 'ex' ? ' (기준선 0)' : ''}</span>` +
    sel.map(c => { const r = R.find(r => r.code === c); return `<span><span class="se-sw" style="background:${colorOf(c)}"></span>${r.sector}</span>`; }).join('');
}
function d3range(a, b) { const o = []; for (let i = a; i < b; i++) o.push(i); return o; }
function niceStep(x) { const p = Math.pow(10, Math.floor(Math.log10(x))), n = x / p; return (n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10) * p; }

// ── 표: 헤더 클릭으로 오름/내림 정렬, 행 클릭으로 차트에 넣고 빼기 ──
function table() {
  const cols = [['sector', '섹터'], ['etf', 'ETF'], ['px', '종가'], ...P, ['a3', '3년 연평균'], ['ai', '상장 이후 연평균']];
  const th = document.getElementById('seHead');
  th.innerHTML = '<tr>' + cols.map(([k, t]) => `<th data-k="${k}">${t}<span class="ar">${sortK === k ? (sortD > 0 ? '▲' : '▼') : ''}</span></th>`).join('') + '</tr>';
  th.querySelectorAll('th').forEach(h => h.onclick = () => { const k = h.dataset.k;
    if (sortK === k) sortD = -sortD; else { sortK = k; sortD = (k === 'sector' || k === 'etf') ? 1 : -1; } table(); });
  const key = r => (sortK === 'sector' || sortK === 'etf') ? r[sortK] : (sortK === 'px' ? r.px : val(r, sortK));
  const body = etfs.slice().sort((a, b) => { const x = key(a), y = key(b);
    if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
    return (typeof x === 'string' ? x.localeCompare(y, 'ko') : x - y) * sortD; });
  const pinned = R.filter(r => r.kind !== 'etf');
  const cell = (r, k) => { if (k === 'sector') return `<td>${r.sector}${r.stale ? `<span class="se-badge" style="color:#e5484d;border-color:#e5484d" title="이 종목 가격이 ${r.last} 이후 갱신되지 않아 수익률을 비웠습니다">멈춤 ${r.last.slice(5)}</span>` : ''}${r.w ? `<span class="se-badge" title="6·3·3 모멘텀 전략 현재 목표 비중">전략 ${Math.round(r.w * 100)}%</span>` : ''}</td>`;
    if (k === 'etf') return `<td class="etf">${r.etf}${r.kind === 'etf' ? ' · ' + r.code : ''}</td>`;
    if (k === 'px') return `<td>${r.px == null ? '—' : r.px.toLocaleString('ko-KR', {maximumFractionDigits: r.kind === 'ref' ? 2 : 0})}</td>`;
    let v = (r.kind === 'bench' && mode === 'ex') ? null : val(r, k);
    if (r.kind === 'bench' && mode === 'ex') return `<td class="na">기준</td>`;
    const tl = k === 'ai' && r.since ? ` title="${r.since} 이후"` : '';
    return `<td class="${v == null ? 'na' : v > 0 ? 'pos' : v < 0 ? 'neg' : ''}"${tl}>${f1(v)}</td>`; };
  const tr = r => `<tr class="${r.kind}${sel.includes(r.code) ? ' sel' : ''}" data-c="${r.code}" style="--sc:${colorOf(r.code) || 'transparent'}">${cols.map(([k]) => cell(r, k)).join('')}</tr>`;
  const tb = document.getElementById('seBody');
  tb.innerHTML = pinned.map(tr).join('') + body.map(tr).join('');
  tb.querySelectorAll('tr.etf').forEach(t => t.onclick = () => { const c = t.dataset.c;
    sel = sel.includes(c) ? sel.filter(x => x !== c) : [...sel, c].slice(-10); line(); table(); });
}
function all() { ctrls(); bars(); line(); table();
  const n = document.getElementById('seStale');
  if (n) { n.style.display = D.bench_stale ? 'block' : 'none'; n.textContent = D.bench_stale ? `KODEX 200 가격이 ${D.bench_stale} 이후 갱신되지 않아 초과수익을 계산할 수 없습니다. 집 PC의 다음 데이터 갱신(collect_etf.py) 뒤에 채워집니다.` : ''; } }
sel = topSel(); all();
let rz; window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { bars(); line(); }, 150); });
})();
'''


def section_html():
    d = build_data()
    js_data = json.dumps(d, ensure_ascii=False, separators=(',', ':'))
    return f'''<style>{CSS}</style>
<div class="sec" id="sectorEtf"><div class="sec-head">
  <div class="sec-t">섹터 ETF 기간수익 <span class="sec-px">섹터별 최장수 ETF {d["n"]}개 · 기준 {d["asof"]}</span></div></div>
  <div class="card">
    <div id="seStale" class="stalebox" style="display:none"></div>
    <div class="se-ctrl"><span class="se-lab">기간</span><span id="sePer"></span><span class="se-gap"></span>
      <span class="se-lab">보기</span><span id="seMode"></span></div>
    <h2>기간 수익률 순위 <span class="h2-sub">★ = 6·3·3 모멘텀 전략 현재 편입</span></h2>
    <div class="se-chart" id="seBars"><div class="se-tip" id="seBarTip"></div></div>
  </div>
  <div class="card">
    <h2>누적 수익률 <span class="h2-sub">흰 선 = KODEX 200 · 기본은 선택 기간 상위 5개 · 아래 표에서 행을 눌러 넣고 빼기</span></h2>
    <div class="chart-lgd" id="seLgd" style="display:flex;flex-wrap:wrap;gap:12px;font-size:11.5px;color:var(--mut);margin-bottom:6px"></div>
    <div class="se-chart" id="seLine"><div class="se-tip" id="seLineTip"></div></div>
  </div>
  <div class="card">
    <h2>기간별 수익률 표 <span class="h2-sub">머리글을 누르면 내림차순 ↔ 오름차순</span></h2>
    <div class="se-tw"><table class="se-t"><thead id="seHead"></thead><tbody id="seBody"></tbody></table></div>
    <div class="se-note">기간수익 = 기준일 종가 ÷ 그 기간 전 마지막 종가 − 1 (1주 = 7일 전, 2주 = 14일 전, 나머지는 달력 기준).
      그보다 늦게 상장된 ETF는 —. 3년 연평균 = (1+3년 수익)<sup>1/3</sup>−1.
      <b>KODEX 200 대비 초과</b> = 같은 기간 KODEX 200(코스피200 추종) 수익과의 차이(%p). 상장 이후 연평균의 초과는 그 ETF 상장 이후 같은 기간의 KODEX 200 연평균과 비교.
      ETF 종가 기준이라 분배금(배당)은 빠져 있다. 코스피 지수는 참고용 가격지수.</div>
  </div>
</div>
<script>window.SE_DATA={js_data};</script>
<script>{JS}</script>'''


if __name__ == '__main__':
    import sys
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    d = build_data()
    print('기준일', d['asof'], '· ETF', d['n'], '· 차트 일수', len(d['dates']))
    df = pd.DataFrame(d['rows']).set_index('sector')
    print(df[['w1', 'w2', 'm1', 'm3', 'm6', 'y1', 'y3', 'a3', 'ai', 'w']].round(3).to_string())
