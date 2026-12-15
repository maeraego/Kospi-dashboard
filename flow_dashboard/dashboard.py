# -*- coding: utf-8 -*-
"""
통합 대시보드: 외국인/기관/개인 순매수(일·주·월) + 지속성 + IC + CCF/적중율 + 공식.
한 HTML로 통합해 검토용으로 생성.

  python dashboard.py          # 실데이터 (KRX 로그인 필요, 최대 가용기간 자동)
  python dashboard.py --demo   # 합성 데모로 레이아웃 미리보기

산출: flow_ic_output/dashboard.html (자기완결형, CDN 의존 없음)
"""
import os, sys, json
import numpy as np
import pandas as pd
from scipy import stats

import flow_ic as FI
import flow_ccf as FC
import flow_persistence as FP

MARKETS = {"KOSPI": "1001", "KOSDAQ": "2001"}
START = "19950101"                       # KRX가 주는 최대치 자동 수신
INV = {"외국인": ["외국인", "외국인합계"],
       "기관":   ["기관합계", "기관"],
       "개인":   ["개인"]}
COLORS = {"외국인": "#e5b23c", "기관": "#3fb6a8", "개인": "#8b6cf0"}


def _col(df, cands):
    for c in cands:
        if c in df.columns:
            return pd.to_numeric(df[c], errors="coerce")
    raise KeyError(f"컬럼없음 {cands} / 실제 {list(df.columns)}")


# ---------------- 차트 데이터 ----------------
def build_charts(flows, close, own=None):
    """flows: {"외국인":Series,...} 백만원. close: 지수 종가.
    own: 외국인 지분율(%) Series 또는 None (있으면 밴드와 함께 수록)."""
    out = {}
    specs = [("D", None, "%Y-%m-%d", 250), ("W", "W", "%Y-%m-%d", 52), ("M", FP.MFREQ, "%Y-%m", 12)]
    base_idx = flows["외국인"].index
    for key, freq, fmt, bwin in specs:
        if freq is None:
            per = {k: v / 1e6 for k, v in flows.items()}          # 백만원 → 조원
            idx = base_idx
            idxc = close.reindex(idx)
            ownr = own.reindex(idx) if own is not None else None
        else:
            per = {k: v.resample(freq).sum() / 1e6 for k, v in flows.items()}
            idx = per["외국인"].index
            idxc = close.resample(freq).last().reindex(idx)
            ownr = own.resample(freq).last().reindex(idx) if own is not None else None
        cum = {k: per[k].cumsum() for k in per}
        n = len(idx)
        step = max(1, n // 1500) if key == "D" else 1
        sl = slice(None, None, step)
        ticks, seen = [], set()
        for i, y in enumerate(idx.year):
            if y % 5 == 0 and y not in seen:
                ticks.append([round(i / max(n - 1, 1), 4), str(y)]); seen.add(y)

        def clean(arr, nd=1):
            return [None if pd.isna(x) else round(float(x), nd) for x in arr]

        rec = {"n": n, "ticks": ticks, "cum_step": step,
               "cum": {k: [round(float(x), 2) for x in cum[k].values[sl]] for k in cum},
               "idx": clean(idxc.values[sl]),
               "labels": [d.strftime(fmt) for d in idx[sl]]}
        if key != "D":
            rec["per"] = {k: [round(float(x), 3) for x in per[k].values] for k in per}
        if ownr is not None and ownr.notna().any():      # 지분율 + ±1σ 밴드
            w = min(bwin, max(3, ownr.notna().sum() // 3))
            mid = ownr.rolling(w, min_periods=max(2, w // 2)).mean()
            sd = ownr.rolling(w, min_periods=max(2, w // 2)).std()
            rec["own"] = {"val": clean(ownr.values[sl], 2),
                          "mid": clean(mid.values[sl], 2),
                          "hi": clean((mid + sd).values[sl], 2),
                          "lo": clean((mid - sd).values[sl], 2),
                          "win": int(w)}
        out[key] = rec
    return out


# ---------------- IC (rolling 없이 전체기간만, 빠르게) ----------------
def quick_ic(signals, close, horizons=(1, 5, 20, 60, 120, 250)):
    rows = []
    for name, sig in signals.items():
        r = {"signal": name}
        for h in horizons:
            fwd = close.shift(-(1 + h)) / close.shift(-1) - 1
            d = pd.concat([sig.rename("s"), fwd.rename("r")], axis=1).dropna()
            r[f"ic{h}"] = round(float(stats.spearmanr(d.s, d.r).statistic), 3) if len(d) > 30 else None
        rows.append(r)
    return rows


# ---------------- 조립 (실측) ----------------
def persistence_real(fgn, close):
    out = {}
    for label, freq, macol in [("weekly", "W", 26), ("monthly", FP.MFREQ, 12)]:
        r = fgn.resample(freq).sum()
        c = close.resample(freq).last().reindex(r.index)
        bull = c > c.rolling(macol, min_periods=macol // 2).mean()
        out[label] = {"ar1": FP.ar1(r.values), "acf": FP.acf(r.values, 8),
                      "cont": FP.continuation(r.values), "regime": FP.regime_ar1(r, bull)}
    return out


def assemble():
    metrics = {}
    data = load_real()
    for mkt, (flows, close, own) in data.items():
        charts = build_charts(flows, close, own)
        signals = flows                      # 외국인/기관/개인 실측 순매수 (rank IC·AR은 스케일 불변)
        ic = quick_ic(signals, close)
        ccf_long, strength, hits = FC.analyze(close, signals)
        pers = persistence_real(flows["외국인"], close)

        def pk(freq):
            a = pers[freq]["ar1"]; c = pers[freq]["cont"] or {}
            return {"phi": round(a["phi"], 3) if a else None,
                    "hl": round(a["half_life"], 1) if a and a["half_life"] else None,
                    "t": round(a["tstat"], 1) if a and a["tstat"] else None,
                    "pbb": round(c.get("p_buy_buy"), 2) if c.get("p_buy_buy") else None,
                    "pss": round(c.get("p_sell_sell"), 2) if c.get("p_sell_sell") else None,
                    "acf": [round(x, 3) for x in pers[freq]["acf"]]}

        sig_lead = []
        if len(strength):
            for _, r in strength.iterrows():
                if r.get("significant"):
                    sig_lead.append({"signal": r["signal"], "lag": int(r["peak_lag"]),
                                     "ccf": round(float(r["peak_ccf"]), 3)})
        edges = []
        if len(hits):
            hh = hits[(hits.horizon.isin(["7D", "14D"])) & (hits.edge > 0.02)]
            for _, r in hh.sort_values("edge", ascending=False).head(8).iterrows():
                edges.append({"signal": r["signal"], "horizon": r["horizon"],
                              "hit": round(float(r["hit_rate"]), 3),
                              "base": round(float(r["naive_base"]), 3),
                              "edge": round(float(r["edge"]), 3)})

        metrics[mkt] = {"charts": charts, "ic": ic,
                        "persist": {"weekly": pk("weekly"), "monthly": pk("monthly")},
                        "leads": sig_lead, "edges": edges,
                        "ownAvail": ("own" in charts["D"]),
                        "span": (charts["D"]["labels"][0][:4] + "~" + charts["D"]["labels"][-1][:7])}
    return metrics


REPO = "https://raw.githubusercontent.com/maeraego/Kospi-dashboard/main"


def _ensure(name):
    """로컬 우선(스크립트 폴더·상위 리포 루트·현재 폴더), 없으면 공개 리포에서 다운로드."""
    import urllib.request
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, name), os.path.join(here, "..", name),
             os.path.join(here, "..", "..", name), os.path.join(FP.OUTDIR, name),
             os.path.join(os.getcwd(), name), name]
    for p in cands:
        if os.path.exists(p):
            return p
    dst = os.path.join(here, name)
    urllib.request.urlretrieve(f"{REPO}/{name}", dst)
    return dst


def load_real():
    """실측: flow_daily.parquet(순매수 백만원) + krx_daily.parquet(지수)."""
    flow = pd.read_parquet(_ensure("flow_daily.parquet"))
    krx = pd.read_parquet(_ensure("krx_daily.parquet"))
    d = {}
    for mkt in ["KOSPI", "KOSDAQ"]:
        flows = {inv: pd.to_numeric(flow[f"{mkt}_순매수_{inv}"], errors="coerce").dropna()
                 for inv in ["외국인", "기관", "개인"]}
        # 세 주체 공통 인덱스로 정렬
        common = flows["외국인"].index
        for s in flows.values():
            common = common.intersection(s.index)
        flows = {k: v.reindex(common) for k, v in flows.items()}
        close = pd.to_numeric(krx[f"{mkt}_종가"], errors="coerce").dropna()
        # 외국인 지분율(%) — 실측 컬럼이 있으면만 사용(난수 금지). 여러 후보명 허용.
        own = None
        for cand in [f"{mkt}_외국인지분율", f"{mkt}_외국인보유비중", f"{mkt}_외국인_지분율"]:
            if cand in krx.columns:
                own = pd.to_numeric(krx[cand], errors="coerce").dropna()
                break
        d[mkt] = (flows, close, own)
    return d


def run():
    os.makedirs(FP.OUTDIR, exist_ok=True)
    metrics = assemble()
    span = metrics["KOSPI"]["span"]
    banner = (f'<div class="src">실측 데이터 · 순매수·지수 출처: KRX(maeraego/Kospi-dashboard 리포) · '
              f'기간 {span} · 순매수 단위 조원</div>')
    html = (_TPL.replace("__DATA__", json.dumps(metrics, ensure_ascii=False))
                .replace("__BANNER__", banner)
                .replace("__DEMO__", "false"))
    path = os.path.join(FP.OUTDIR, "dashboard.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\n통합 대시보드(실측) → {path}  ({len(html)//1024} KB)")
    return path


_TPL = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>투자자 플로우 통합 대시보드</title>
<style>
:root{--bg:#0b1016;--panel:#121a24;--panel2:#0e151d;--line:#1e2b39;--ink:#e8eef5;
--dim:#7c8da0;--muted:#4c5d70;--buy:#e5484d;--sell:#2f7ff0;--accent:#e5b23c;
--fgn:#e5b23c;--inst:#3fb6a8;--indiv:#8b6cf0}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--ink);font-family:"Pretendard","Apple SD Gothic Neo","Malgun Gothic",system-ui,sans-serif;
line-height:1.5;padding:0 0 64px;max-width:1000px;margin:0 auto;
background-image:radial-gradient(1200px 480px at 82% -8%,#132030 0,transparent 60%)}
.wrap{padding:20px 16px}
.demo{background:var(--accent);color:#1a1206;font-size:12px;font-weight:600;padding:8px 12px;margin:12px 16px;border-radius:6px}
.demo code{background:rgba(0,0,0,.15);padding:1px 5px;border-radius:3px}
.src{background:var(--panel);color:var(--dim);font-size:11.5px;padding:7px 12px;margin:12px 16px;border:1px solid var(--line);border-radius:6px;letter-spacing:.02em}
.eyebrow{font-size:11px;letter-spacing:.28em;text-transform:uppercase;color:var(--muted);font-weight:600;margin-bottom:8px}
h1{font-size:clamp(22px,5.5vw,34px);font-weight:800;letter-spacing:-.02em;line-height:1.12}
h1 .thin{font-weight:300;color:var(--dim)}
.sub{color:var(--dim);font-size:13.5px;margin-top:9px;max-width:64ch}
nav{position:sticky;top:0;z-index:9;background:rgba(11,16,22,.92);backdrop-filter:blur(8px);
border-bottom:1px solid var(--line);display:flex;gap:2px;overflow-x:auto;padding:8px 12px}
nav a{font-size:12.5px;font-weight:600;color:var(--dim);text-decoration:none;padding:7px 12px;border-radius:7px;white-space:nowrap}
nav a:hover{color:var(--ink);background:var(--panel)}
.tabs{display:flex;gap:4px;margin:18px 0 14px;background:var(--panel2);padding:4px;border-radius:10px;width:fit-content;border:1px solid var(--line)}
.tab{padding:7px 18px;border-radius:7px;font-size:13px;font-weight:600;color:var(--dim);cursor:pointer;border:none;background:none}
.tab.on{background:var(--panel);color:var(--ink)}
section{scroll-margin-top:60px;margin-top:34px}
.h2{font-size:19px;font-weight:800;margin-bottom:4px}
.h2 small{font-size:12px;color:var(--muted);font-weight:600;margin-left:8px;letter-spacing:.04em}
.card{background:linear-gradient(180deg,var(--panel),var(--panel2));border:1px solid var(--line);border-radius:14px;padding:18px;margin-top:14px}
.seg{display:flex;gap:14px;font-size:13px;margin:12px 0}
.seg button{background:none;border:none;color:var(--muted);font-weight:700;cursor:pointer;padding-bottom:4px;border-bottom:2px solid transparent}
.seg button.on{color:var(--accent);border-color:var(--accent)}
.legend{display:flex;gap:10px;font-size:12px;margin:4px 0 10px;flex-wrap:wrap}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:middle}
.legend button{background:var(--panel2);border:1px solid var(--line);color:var(--ink);font-size:12px;
font-weight:600;padding:5px 11px;border-radius:20px;cursor:pointer;transition:.15s}
.legend button.off{opacity:.38;text-decoration:line-through}
.legend button.idx i{border-radius:50%}
.chartbox{width:100%;overflow-x:auto;position:relative}
.tt{position:absolute;top:8px;left:8px;pointer-events:none;z-index:5;background:rgba(10,17,25,.62);
backdrop-filter:blur(4px);border:1px solid var(--line);border-radius:9px;padding:8px 10px;font-size:11.5px;
line-height:1.65;color:var(--ink);opacity:0;transition:opacity .1s;min-width:150px}
.tt.on{opacity:1}
.tt.pin{border-color:var(--accent)}
.tt .tt-h{font-weight:700;color:var(--accent);margin-bottom:4px;font-variant-numeric:tabular-nums;display:flex;justify-content:space-between;gap:10px}
.tt .tt-h .pinmark{color:var(--accent);font-size:10px}
.tt .tt-r{display:flex;justify-content:space-between;gap:14px}
.tt .tt-r i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px}
.tt .tt-r b{font-variant-numeric:tabular-nums}
svg.chart{width:100%;height:300px;display:block}
.mode{display:flex;gap:12px;font-size:12px;color:var(--dim);margin:8px 0}
.mode label{cursor:pointer;user-select:none}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin-top:14px}
.stat{background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:15px}
.stat h4{font-size:10.5px;letter-spacing:.13em;text-transform:uppercase;color:var(--muted);font-weight:700;margin-bottom:9px}
.stat .big{font-size:30px;font-weight:800;font-variant-numeric:tabular-nums}
.stat .big small{font-size:12px;color:var(--dim);font-weight:600;margin-left:5px}
.kv{display:flex;justify-content:space-between;font-size:12.5px;padding:5px 0;border-top:1px solid var(--line)}
.kv:first-of-type{border-top:none}.kv span{color:var(--dim)}.kv b{font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;font-size:13px;margin-top:6px}
th,td{text-align:right;padding:7px 8px;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-size:11px;letter-spacing:.06em;text-transform:uppercase;font-weight:700}
.pos{color:var(--buy)}.neg{color:var(--sell)}.mut{color:var(--muted)}
.ownph{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
text-align:center;color:var(--muted);font-size:12.5px;line-height:1.6;padding:0 20px}
.acf{display:flex;align-items:flex-end;gap:4px;height:64px;margin-top:8px}
.deftbl{display:flex;flex-direction:column;gap:9px;font-size:12.5px;color:var(--dim);line-height:1.55}
.deftbl>div{padding-left:10px;border-left:2px solid var(--line)}
.deftbl b{color:var(--ink);font-weight:700}
.deftbl b.fgn{color:var(--fgn)}.deftbl b.idxc{color:#cfd8e3}
.deftbl b.up{color:var(--buy)}.deftbl b.dn{color:var(--sell)}
.acf .b{flex:1;background:var(--accent);border-radius:2px 2px 0 0;min-height:2px;opacity:.85}
.note{font-size:12px;color:var(--dim);margin-top:10px;line-height:1.6}
.empty{color:var(--muted);font-size:13px;padding:10px 0}
/* 공식 */
.mcard{background:linear-gradient(180deg,var(--panel),var(--panel2));border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-top:14px}
.mtag{font-family:ui-monospace,Menlo,monospace;font-size:11px;letter-spacing:.1em;color:var(--accent);font-weight:700}
.mcard h4{font-size:15px;font-weight:700;margin:6px 0}
.mcard p{font-size:12.5px;color:var(--dim);line-height:1.6;margin:6px 0}
.eq{font-family:"Cambria Math","Times New Roman",Georgia,serif;font-size:16px;text-align:center;padding:13px 10px;
background:#0a1119;border:1px solid var(--line);border-radius:8px;margin:11px 0;overflow-x:auto;white-space:nowrap}
.eq var{font-style:italic}
.frac{display:inline-flex;flex-direction:column;vertical-align:middle;text-align:center;margin:0 5px}
.frac .num{border-bottom:1.5px solid currentColor;padding:2px 8px}.frac .den{padding:2px 8px}
.map{font-size:11.5px;color:var(--muted);margin-top:8px;line-height:1.55}.map b{color:var(--dim)}
.foot{margin-top:34px;padding:16px;font-size:12px;color:var(--muted);border-top:1px solid var(--line)}
</style></head><body>
__BANNER__
<div class="wrap">
<div class="eyebrow">Investor Flow · Integrated</div>
<h1>외국인·기관·개인 <span class="thin">순매수 통합 대시보드</span></h1>
<p class="sub">순매수 추이(일·주·월)부터 지속성·IC·선행성·적중율까지 한 화면에서 검토. 색: 매수 빨강 / 매도 파랑, 투자자는 범례 색.</p>
<div class="tabs" id="mkt"></div>
</div>
<nav>
<a href="#flow">순매수 추이</a><a href="#read">변수·시사점</a><a href="#persist">지속성</a><a href="#ic">IC</a><a href="#lead">선행·적중율</a><a href="#method">공식</a>
</nav>
<div class="wrap">

<section id="flow"><div class="h2">순매수 추이 <small id="span"></small></div>
<div class="card">
  <div class="seg" id="freq"><button data-f="D" class="on">일별</button><button data-f="W">주별</button><button data-f="M">월별</button></div>
  <div class="mode"><label><input type="radio" name="mode" value="cum" checked> 누적</label>
    <label><input type="radio" name="mode" value="per"> 기간별</label>
    <label style="margin-left:6px"><input type="checkbox" id="logchk"> 로그축</label>
    <span class="mut" id="modehint"></span></div>
  <div class="legend" id="legend">
    <button data-k="외국인"><i style="background:var(--fgn)"></i>외국인</button>
    <button data-k="기관"><i style="background:var(--inst)"></i>기관</button>
    <button data-k="개인"><i style="background:var(--indiv)"></i>개인</button>
    <button class="idx" data-k="지수"><i style="background:#cfd8e3"></i><span id="idxlbl">지수</span></button></div>
  <div class="chartbox"><svg class="chart" id="chart" viewBox="0 0 1000 300" preserveAspectRatio="none"></svg><div class="tt" id="tt"></div></div>
  <div class="note">단위 조원(₩tn, 좌축) · 지수(우축, 실제). 누적=시작 이후 순매수 합, 기간별=해당 기간 순매수. 차트를 <b>클릭(탭)하면 값이 고정</b>되고, 좌상단 반투명 창에 표시됩니다. 로그축은 우측 지수=log, 좌측 순매수=symlog(음수 포함).</div>
  <div style="margin-top:16px;border-top:1px solid var(--line);padding-top:14px">
    <h4 style="font-size:13px;margin-bottom:6px">외국인 지분율 (%) <span class="mut" style="font-size:11px">· 이동평균 ±1σ 밴드 · 위 차트와 x축 동기</span></h4>
    <div class="chartbox" style="position:relative"><svg class="chart" id="ownchart" viewBox="0 0 1000 170" preserveAspectRatio="none" style="height:170px"></svg><div id="ownph" class="ownph"></div></div>
    <div class="note">밴드 = 1년 이동평균 ± 1σ. 현재 지분율이 밴드 위=이례적 고보유, 밴드 아래=저보유 구간. (지분율은 순매수와 다른 보유 레벨 시계열)</div>
  </div>
</div></section>

<section id="read"><div class="h2">변수 설명 · 시사점 <small>이 차트가 무엇이고 무엇을 뜻하는지</small></div>
<div class="grid">
<div class="card"><h4 style="font-size:13px;margin-bottom:8px">변수 설명</h4>
<div class="deftbl">
<div><b class="fgn">외국인·기관·개인 순매수</b> — 각 투자자군이 판 것보다 산 것이 얼마나 많은지(조원). 양수=순매수, 음수=순매도.</div>
<div><b>누적 순매수</b> — 시작일부터 순매수를 계속 더한 값. 우상향=꾸준히 매수 우위, 우하향=매도 우위.</div>
<div><b>기간별</b> — 해당 주·월의 순매수 총합(그 기간만).</div>
<div><b class="idxc">지수(우축)</b> — 코스피/코스닥 실제 종가.</div>
<div><b>φ (AR1) · half-life</b> — 순매수 방향이 다음 기간에 이어지는 정도(지속성)와, 그 힘이 절반으로 줄어드는 기간.</div>
<div><b>IC</b> — 순매수 신호와 <i>이후</i> 지수수익률의 순위상관(−1~+1). 예측력. 0에 가까우면 예측력 없음.</div>
<div><b>선행 CCF · 적중율</b> — 순매수가 지수를 며칠 앞서가는지(k&gt;0), 방향을 맞히는 비율.</div>
</div></div>
<div class="card"><h4 style="font-size:13px;margin-bottom:8px">시사점 <span class="mut" style="font-size:11px">(실측 기반)</span></h4>
<div class="deftbl" id="implic"></div>
<div class="note" style="margin-top:10px">※ 지속된다(φ&gt;0)는 것과 미래수익률을 예측한다(IC≠0)는 것은 다릅니다. 지속성은 신호 스무딩의 근거일 뿐, 예측 트레이드 근거는 선행 CCF·적중율로 별도 확인해야 합니다.</div>
</div>
</div></section>

<section id="persist"><div class="h2">지속성 <small>AR(1) · half-life · ACF · 매수/매도 비대칭</small></div>
<div class="seg" id="pfreq"><button data-pf="weekly" class="on">주간</button><button data-pf="monthly">월간</button></div>
<div class="grid" id="pgrid"></div></section>

<section id="ic"><div class="h2">IC <small>rank IC, 전체기간 · look-ahead 방지(t+1 진입)</small></div>
<div class="card"><div style="overflow-x:auto"><table id="ictab"></table></div>
<div class="note">플로우 IC는 macro와 달리 0.03~0.06도 유의(대표본). 절대크기보다 부호 일관성으로 판단. 60D 이상 장기는 중첩표본이라 유효표본이 급감 — 참고용.</div></div></section>

<section id="lead"><div class="h2">선행·적중율 <small>사전백색화 CCF(k&gt;0) + 단기 방향 적중</small></div>
<div class="grid">
<div class="card"><h4 style="font-size:13px;margin-bottom:6px">선행 유의 신호 <span class="mut" style="font-size:11px">(Bonferroni 보정)</span></h4><table id="leadtab"></table></div>
<div class="card"><h4 style="font-size:13px;margin-bottom:6px">단기(7·14일) 적중 엣지</h4><table id="edgetab"></table></div>
</div></section>

<section id="method"><div class="eyebrow">Method · 공식</div>
<div class="mcard"><div class="mtag">AR(1) · 지속성</div><h4>자기회귀 — φ 와 half-life</h4>
<div class="eq"><var>x</var><sub>t</sub> = <var>c</var> + <var>φ</var> <var>x</var><sub>t−1</sub> + <var>ε</var><sub>t</sub></div>
<div class="eq"><var>φ&#770;</var> = <span class="frac"><span class="num">Σ(<var>x</var><sub>t</sub>−<var>x&#772;</var>)(<var>x</var><sub>t−1</sub>−<var>x&#772;</var>)</span><span class="den">Σ(<var>x</var><sub>t−1</sub>−<var>x&#772;</var>)²</span></span>&nbsp;&nbsp;<var>h</var><sub>½</sub> = <span class="frac"><span class="num">ln 0.5</span><span class="den">ln <var>φ</var></span></span></div>
<div class="map"><b>→</b> 지속성 카드. 0&lt;φ&lt;1에서만 half-life 정의.</div></div>
<div class="mcard"><div class="mtag">CCF · 선행-지연</div><h4>교차상관 + 사전백색화</h4>
<div class="eq"><var>ρ</var><sub>xy</sub>(<var>k</var>) = <span class="frac"><span class="num">Cov(<var>x</var><sub>t</sub>,<var>y</var><sub>t+k</sub>)</span><span class="den"><var>σ</var><sub>x</sub><var>σ</var><sub>y</sub></span></span></div>
<div class="eq"><var>α</var><sub>t</sub>=<var>x</var><sub>t</sub>−Σ<var>φ&#770;</var><sub>i</sub><var>x</var><sub>t−i</sub>, <var>β</var><sub>t</sub>=<var>y</var><sub>t</sub>−Σ<var>φ&#770;</var><sub>i</sub><var>y</var><sub>t−i</sub> ⟶ <var>ρ</var><sub>αβ</sub>(<var>k</var>)</div>
<div class="map"><b>→</b> <var>k</var>&gt;0이면 플로우가 지수 선행. 백색화로 허위 lead 제거(<var>p</var>=5).</div></div>
<div class="mcard"><div class="mtag">t · 유의성</div><h4>t-검정과 유의밴드</h4>
<div class="eq"><var>t</var> = <span class="frac"><span class="num"><var>φ&#770;</var></span><span class="den">SE(<var>φ&#770;</var>)</span></span>, |<var>t</var>|&gt;1.96 ⟶ 유의 &nbsp;·&nbsp; CCF 밴드 ±<span class="frac"><span class="num">1.96</span><span class="den">√<var>n</var></span></span>, Bonf ±<span class="frac"><span class="num"><var>Φ</var><sup>−1</sup>(1−0.025/<var>m</var>)</span><span class="den">√<var>n</var></span></span></div>
<div class="map"><b>→</b> φ 카드의 t값. CCF는 m개 lag 스캔이라 Bonferroni로 판정.</div></div>
</section>

<div class="foot"><b>주의.</b> φ가 양(+)이라 플로우가 <i>지속</i>돼도 그것이 미래수익률 <i>예측</i>과 같지 않다. 지속성은 CCF 백색화의 근거일 뿐, 예측력은 선행·적중율로 별도 확인. 장기 horizon일수록 유효표본 급감.</div>
</div>

<script>
const DATA=__DATA__;
const DEMO=__DEMO__;
let mkt=Object.keys(DATA)[0], freq="D", mode="cum", pf="weekly";
const mkE=document.getElementById("mkt");
Object.keys(DATA).forEach(m=>{const b=document.createElement("button");b.className="tab"+(m===mkt?" on":"");
 b.textContent=m;b.onclick=()=>{mkt=m;[...mkE.children].forEach(c=>c.classList.toggle("on",c.textContent===m));renderAll();};mkE.appendChild(b);});
document.querySelectorAll("#freq button").forEach(b=>b.onclick=()=>{freq=b.dataset.f;pinned=null;
 document.querySelectorAll("#freq button").forEach(x=>x.classList.toggle("on",x===b));drawChart();drawOwn();});
document.querySelectorAll('input[name=mode]').forEach(r=>r.onchange=()=>{mode=document.querySelector('input[name=mode]:checked').value;pinned=null;drawChart();});
document.querySelectorAll("#pfreq button").forEach(b=>b.onclick=()=>{pf=b.dataset.pf;
 document.querySelectorAll("#pfreq button").forEach(x=>x.classList.toggle("on",x===b));drawPersist();});

const CC={"외국인":"var(--fgn)","기관":"var(--inst)","개인":"var(--indiv)"};
const IDXC="#aebfd4";
const IDXNAME={"KOSPI":"코스피 지수","KOSDAQ":"코스닥 지수"};
let hidden={}, CUR=null, logOn=false, pinned=null;
function visKeys(){return ["외국인","기관","개인"].filter(k=>!hidden[k]);}
function drawChart(){
 const c=DATA[mkt].charts[freq]; const svg=document.getElementById("chart");
 const W=1000,H=300,padL=42,padR=46,padT=14,padB=22;
 document.getElementById("modehint").textContent=(freq==="D"&&mode==="per")?"(일별 기간별→누적 표시)":"";
 document.getElementById("idxlbl").textContent=IDXNAME[mkt]||"지수";
 let use=mode; if(freq==="D"&&mode==="per")use="cum";
 const series=c[use]||c.cum, keys=visKeys(), idx=c.idx, labels=c.labels, n=idx.length;
 const showIdx=!hidden["지수"];
 let mn=Infinity,mx=-Infinity;
 keys.forEach(k=>series[k].forEach(v=>{if(v<mn)mn=v;if(v>mx)mx=v;}));
 if(!isFinite(mn)){mn=-1;mx=1;}
 if(use==="per"){const m=Math.max(Math.abs(mn),Math.abs(mx))||1;mn=-m;mx=m;}
 if(mn===mx){mx+=1;mn-=1;}
 let imn=Infinity,imx=-Infinity; idx.forEach(v=>{if(v!=null){if(v<imn)imn=v;if(v>imx)imx=v;}});
 if(!isFinite(imn)){imn=1;imx=2;} if(imn===imx){imx+=1;}
 const imn0=Math.max(imn,1e-6), imx0=Math.max(imx,imn0*1.0001);   // 로그용 원값(양수)
 const pad=(imx-imn)*0.05; imn-=pad; imx+=pad;
 const X=i=>padL+i/(n-1)*(W-padL-padR);
 let Y,Yi;
 if(logOn){
   const lt=Math.max(0.05,Math.max(Math.abs(mn),Math.abs(mx))/500);
   const sg=v=>Math.sign(v)*Math.log10(1+Math.abs(v)/lt);   // symlog(음수 포함)
   const tmn=sg(mn),tmx=sg(mx),td=(tmx-tmn)||1;
   Y=v=>padT+(tmx-sg(v))/td*(H-padT-padB);
   const lg=v=>Math.log10(Math.max(v,imn0));
   const lmn=lg(imn0),lmx=lg(imx0),ld=(lmx-lmn)||1;
   Yi=v=>padT+(lmx-lg(v))/ld*(H-padT-padB);
 }else{
   Y=v=>padT+(mx-v)/(mx-mn)*(H-padT-padB);
   Yi=v=>padT+(imx-v)/(imx-imn)*(H-padT-padB);
 }
 let g="";
 c.ticks.forEach(([fr,y])=>{const x=padL+fr*(W-padL-padR);
   g+=`<line x1="${x}" y1="${padT}" x2="${x}" y2="${H-padB}" stroke="var(--line)"/>`+
      `<text x="${x}" y="${H-6}" fill="var(--muted)" font-size="10" text-anchor="middle">${y}</text>`;});
 const z=Y(0); g+=`<line x1="${padL}" y1="${z}" x2="${W-padR}" y2="${z}" stroke="var(--muted)" stroke-dasharray="3 3" opacity=".5"/>`;
 // 지수선 (우축, 뒤에 깔기) — 밝게
 if(showIdx){
   let dl="",df=""; idx.forEach((v,i)=>{if(v!=null){const px=X(i).toFixed(1),py=Yi(v).toFixed(1);
     dl+=(dl?"L":"M")+px+" "+py+" "; df+=(df?"L":"M")+px+" "+py+" ";}});
   df+=`L${X(n-1).toFixed(1)} ${(H-padB)} L${X(0).toFixed(1)} ${(H-padB)} Z`;
   g+=`<path d="${df}" fill="${IDXC}" opacity=".06"/>`;
   g+=`<path d="${dl}" fill="none" stroke="${IDXC}" stroke-width="2" opacity=".95"/>`;
 }
 // 순매수
 if(use==="cum"){
   keys.forEach(k=>{let d="";series[k].forEach((v,i)=>d+=(i?"L":"M")+X(i).toFixed(1)+" "+Y(v).toFixed(1)+" ");
     g+=`<path d="${d}" fill="none" stroke="${CC[k]}" stroke-width="1.9"/>`;});
 }else{
   const bw=Math.max(.6,(W-padL-padR)/n/keys.length-.3);
   keys.forEach((k,ki)=>{series[k].forEach((v,i)=>{const x=X(i)-bw*keys.length/2+ki*bw;
     const yy=Y(v),h=Math.abs(z-yy);g+=`<rect x="${x.toFixed(1)}" y="${Math.min(yy,z).toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" fill="${CC[k]}" opacity=".8"/>`;});});
 }
 // 좌축(조) / 우축(지수) 라벨
 const netLbls = logOn ? [mx,0,mn] : [mx,(mx+mn)/2,mn];
 netLbls.forEach(v=>{g+=`<text x="2" y="${(Y(v)-2).toFixed(1)}" fill="var(--muted)" font-size="9">${v.toFixed(v===0?0:1)}조</text>`;});
 if(showIdx){
   const idxLbls = logOn ? [imx0, Math.sqrt(imn0*imx0), imn0] : [imx,(imx+imn)/2,imn];
   idxLbls.forEach(v=>{g+=`<text x="${W-padR+3}" y="${(Yi(v)-2).toFixed(1)}" fill="${IDXC}" font-size="9" opacity=".85">${v.toFixed(0)}</text>`;});
 }
 if(logOn)g+=`<text x="${padL+3}" y="${padT+9}" fill="var(--muted)" font-size="9" opacity=".8">log</text>`;
 // 크로스헤어(호버)
 if(DEMO){g+=`<text x="${W/2}" y="${H/2-8}" fill="#e5b23c" opacity=".18" font-size="30" font-weight="800" text-anchor="middle">순매수 3선 = 합성 난수</text>`+
   `<text x="${W/2}" y="${H/2+22}" fill="#e5b23c" opacity=".18" font-size="18" font-weight="700" text-anchor="middle">실제 수급 아님 · 지수만 실제</text>`;}
 g+=`<line id="cross" x1="0" y1="${padT}" x2="0" y2="${H-padB}" stroke="#fff" opacity="0" stroke-dasharray="2 3"/><g id="dots"></g>`;
 svg.innerHTML=g;
 document.getElementById("span").textContent=DATA[mkt].span;
 CUR={series,keys,idx,labels,n,mn,mx,imn,imx,use,showIdx,X:{padL,padR,W},Y,Yi};
 if(pinned!=null){showAt(Math.min(pinned,n-1),true);} else {hideTip();}
}
function drawPersist(){
 const p=DATA[mkt].persist[pf], unit=pf==="weekly"?"주":"개월";
 const acfMax=Math.max(...p.acf.map(Math.abs),.05);
 const bars=p.acf.map(v=>`<div class="b" style="height:${Math.abs(v)/acfMax*100}%"></div>`).join("");
 document.getElementById("pgrid").innerHTML=`
 <div class="stat"><h4>지속성 φ (AR1)</h4><div class="big">${f(p.phi)}<small>t=${p.t??"—"}</small></div>
   <div class="kv"><span>half-life</span><b style="color:var(--accent)">${p.hl??"—"} ${unit}</b></div></div>
 <div class="stat"><h4>ACF 감쇠 (1–8)</h4><div class="acf">${bars}</div></div>
 <div class="stat"><h4>매수 vs 매도 지속</h4>
   <div class="kv"><span>P(매수│매수)</span><b class="pos">${pct(p.pbb)}</b></div>
   <div class="kv"><span>P(매도│매도)</span><b class="neg">${pct(p.pss)}</b></div>
   <div class="note">유입은 스며들고 유출은 몰리는 비대칭</div></div>`;
}
const HZ=[["ic1","1d"],["ic5","5d"],["ic20","20d"],["ic60","60d"],["ic120","120d"],["ic250","250d"]];
function drawTables(){
 const ic=DATA[mkt].ic;
 document.getElementById("ictab").innerHTML=
   "<tr><th>신호</th>"+HZ.map(([,l])=>`<th>${l}</th>`).join("")+"</tr>"+
   ic.map(r=>`<tr><td>${r.signal}</td>${HZ.map(([k])=>cell(r[k])).join("")}</tr>`).join("");
 const L=DATA[mkt].leads;
 document.getElementById("leadtab").innerHTML= L.length?
   "<tr><th>신호</th><th>lag</th><th>CCF</th></tr>"+L.map(r=>`<tr><td>${r.signal}</td><td>+${r.lag}</td>${cell(r.ccf)}</tr>`).join("")
   :"<tr><td class='empty'>유의한 선행 신호 없음</td></tr>";
 const E=DATA[mkt].edges;
 document.getElementById("edgetab").innerHTML= E.length?
   "<tr><th>신호</th><th>기간</th><th>적중</th><th>엣지</th></tr>"+E.map(r=>`<tr><td>${r.signal}</td><td>${r.horizon}</td><td>${(r.hit*100).toFixed(0)}%</td>${cell(r.edge,true)}</tr>`).join("")
   :"<tr><td class='empty'>엣지>2%p 없음</td></tr>";
}
const f=x=>x==null?"—":x.toFixed(2);
const pct=x=>x==null?"—":Math.round(x*100)+"%";
const cell=(v,pctf)=>v==null?"<td class='mut'>—</td>":`<td class="${v>0?'pos':v<0?'neg':''}">${pctf?(v*100).toFixed(1)+'%p':v.toFixed(3)}</td>`;

// 코너 readout + 클릭 고정
function idxFromEvent(e){
 const svg=document.getElementById("chart"), r=svg.getBoundingClientRect();
 const {padL,padR,W}=CUR.X;
 const vx=(e.clientX-r.left)/r.width*W;
 let i=Math.round((vx-padL)/(W-padL-padR)*(CUR.n-1));
 return Math.max(0,Math.min(CUR.n-1,i));
}
function showAt(i,isPin){
 if(!CUR)return;
 const {padL,padR,W}=CUR.X;
 const x=padL+i/(CUR.n-1)*(W-padL-padR);
 const cross=document.getElementById("cross");
 if(cross){cross.setAttribute("x1",x);cross.setAttribute("x2",x);cross.setAttribute("opacity",isPin?"0.7":"0.45");}
 let dots="";
 CUR.keys.forEach(k=>{const v=CUR.series[k][i];if(v!=null)dots+=`<circle cx="${x.toFixed(1)}" cy="${CUR.Y(v).toFixed(1)}" r="3" fill="${CC[k]}"/>`;});
 const iv=CUR.idx[i]; if(iv!=null&&CUR.showIdx)dots+=`<circle cx="${x.toFixed(1)}" cy="${CUR.Yi(iv).toFixed(1)}" r="3.4" fill="${IDXC}"/>`;
 const dd=document.getElementById("dots"); if(dd)dd.innerHTML=dots;
 let rows=`<div class="tt-h"><span>${CUR.labels[i]||""}</span>${isPin?'<span class="pinmark">📌 고정</span>':''}</div>`;
 CUR.keys.forEach(k=>{const v=CUR.series[k][i];
   rows+=`<div class="tt-r"><span><i style="background:${CC[k]}"></i>${k}</span><b>${v==null?"—":v.toFixed(2)}조</b></div>`;});
 if(CUR.showIdx)rows+=`<div class="tt-r"><span><i style="background:${IDXC}"></i>${IDXNAME[mkt]||"지수"}</span><b>${iv==null?"—":iv.toFixed(0)}</b></div>`;
 const tt=document.getElementById("tt"); tt.innerHTML=rows; tt.classList.add("on"); tt.classList.toggle("pin",!!isPin);
}
function hideTip(){const tt=document.getElementById("tt");if(tt){tt.classList.remove("on");tt.classList.remove("pin");}
 const cr=document.getElementById("cross");if(cr)cr.setAttribute("opacity","0");
 const d=document.getElementById("dots");if(d)d.innerHTML="";}

// 외국인 지분율 + ±1σ 밴드 (동기 x축). 데이터 없으면 정직하게 안내.
function drawOwn(){
 const c=DATA[mkt].charts[freq], svg=document.getElementById("ownchart"), ph=document.getElementById("ownph");
 const o=c.own;
 if(!o){ svg.innerHTML=""; ph.innerHTML="외국인 지분율 데이터가 아직 없습니다.<br>집에서 수집해 <b>krx_daily.parquet</b>에 <b>"+mkt+"_외국인지분율</b> 컬럼을 추가하면 자동으로 그려집니다."; return; }
 ph.innerHTML="";
 const W=1000,H=170,padL=36,padR=10,padT=10,padB=18, n=o.val.length;
 const all=[]; o.val.concat(o.hi,o.lo).forEach(v=>{if(v!=null)all.push(v);});
 let mn=Math.min(...all), mx=Math.max(...all); if(!isFinite(mn)){mn=0;mx=1;} const pd=(mx-mn)*0.08||1; mn-=pd;mx+=pd;
 const X=i=>padL+i/(n-1)*(W-padL-padR), Y=v=>padT+(mx-v)/(mx-mn)*(H-padT-padB);
 let g="";
 c.ticks.forEach(([fr,y])=>{const x=padL+fr*(W-padL-padR);
   g+=`<line x1="${x}" y1="${padT}" x2="${x}" y2="${H-padB}" stroke="var(--line)"/><text x="${x}" y="${H-5}" fill="var(--muted)" font-size="9" text-anchor="middle">${y}</text>`;});
 // 밴드(hi~lo 면적)
 let up="",dn="";
 for(let i=0;i<n;i++){const v=o.hi[i]; if(v!=null)up+=(up?"L":"M")+X(i).toFixed(1)+" "+Y(v).toFixed(1)+" ";}
 for(let i=n-1;i>=0;i--){const v=o.lo[i]; if(v!=null)dn+="L"+X(i).toFixed(1)+" "+Y(v).toFixed(1)+" ";}
 if(up)g+=`<path d="${up+dn}Z" fill="var(--fgn)" opacity=".13"/>`;
 // 이동평균(점선) + 실측(실선)
 let md=""; o.mid.forEach((v,i)=>{if(v!=null)md+=(md?"L":"M")+X(i).toFixed(1)+" "+Y(v).toFixed(1)+" ";});
 if(md)g+=`<path d="${md}" fill="none" stroke="var(--fgn)" stroke-width="1" opacity=".55" stroke-dasharray="3 3"/>`;
 let ln=""; o.val.forEach((v,i)=>{if(v!=null)ln+=(ln?"L":"M")+X(i).toFixed(1)+" "+Y(v).toFixed(1)+" ";});
 g+=`<path d="${ln}" fill="none" stroke="var(--fgn)" stroke-width="1.8"/>`;
 [mx,(mx+mn)/2,mn].forEach(v=>{g+=`<text x="2" y="${(Y(v)-2).toFixed(1)}" fill="var(--muted)" font-size="9">${v.toFixed(1)}%</text>`;});
 // 최근값 라벨
 for(let i=n-1;i>=0;i--){if(o.val[i]!=null){g+=`<circle cx="${X(i).toFixed(1)}" cy="${Y(o.val[i]).toFixed(1)}" r="2.6" fill="var(--fgn)"/>`;break;}}
 svg.innerHTML=g;
}

// 시사점 (실측 기반)
function drawImplic(){
 const k=DATA[mkt], w=k.persist.weekly, cumF=k.charts.D.cum["외국인"];
 const lastCum=cumF.length?cumF[cumF.length-1]:null;
 const rec=(k.charts.M.per?k.charts.M.per["외국인"]:[]).slice(-6);
 const sellM=rec.filter(v=>v<0).length;
 const gg=s=>k.ic.find(r=>r.signal===s)||{};
 const fic=gg("외국인"), iic=gg("개인");
 const fic20=fic.ic20, iic20=iic.ic20;
 const nn=x=>x==null?"—":x.toFixed(3);
 const items=[
  `<div><b class="fgn">외국인 지속성 φ=${w.phi} (t=${w.t})</b> — 순매수 방향이 주 단위로 강하게 이어짐. 최근 흐름이 관성으로 지속될 소지.</div>`,
  `<div><b>최근 6개월 중 ${sellM}개월 순매도</b> · 누적 순매수 ${lastCum==null?'—':(lastCum>=0?'+':'')+lastCum.toFixed(1)+'조'} — 외국인은 최근 매도 우위.</div>`,
  `<div><b>외국인 IC(20d)=${nn(fic20)}</b> — 0 부근. 외국인 순매수는 이후 지수수익률을 <b>예측하지 못함</b>(동행이지 선행 아님).</div>`,
  `<div><b>개인 IC(20d)=${nn(iic20)}</b> — ${iic20!=null&&iic20<0?'음수: 개인 매수 뒤 약세 경향(역행)':'예측력 약함'}.</div>`,
  `<div><b>선행 신호 ${k.leads.length}개 · 단기 적중엣지 ${k.edges.length}개</b> — ${(k.leads.length||k.edges.length)?'일부 존재하나 Bonferroni·연도 안정성으로 재검증 필요':'뚜렷한 예측 엣지는 없음'}.</div>`,
 ];
 document.getElementById("implic").innerHTML=items.join("");
}

let bound=false;
function bindOnce(){
 if(bound)return; bound=true;
 const svg=document.getElementById("chart");
 svg.addEventListener("mousemove",e=>{if(pinned==null)showAt(idxFromEvent(e),false);});
 svg.addEventListener("mouseleave",()=>{if(pinned==null)hideTip();});
 svg.addEventListener("click",e=>{const i=idxFromEvent(e);
   if(pinned===i){pinned=null;hideTip();}else{pinned=i;showAt(i,true);}});
 svg.addEventListener("touchstart",e=>{if(e.touches[0]){pinned=idxFromEvent(e.touches[0]);showAt(pinned,true);e.preventDefault();}},{passive:false});
 svg.addEventListener("touchmove",e=>{if(e.touches[0]){pinned=idxFromEvent(e.touches[0]);showAt(pinned,true);e.preventDefault();}},{passive:false});
 const lc=document.getElementById("logchk"); if(lc)lc.onchange=()=>{logOn=lc.checked;drawChart();};
 document.querySelectorAll("#legend button[data-k]").forEach(b=>b.onclick=()=>{
   const k=b.dataset.k, willHide=!hidden[k];
   if(k!=="지수" && willHide && visKeys().length<=1)return;
   hidden[k]=willHide; b.classList.toggle("off",willHide); drawChart();});
}
function renderAll(){hidden={};pinned=null;document.querySelectorAll("#legend button[data-k]").forEach(b=>b.classList.remove("off"));
 drawChart();drawOwn();drawImplic();drawPersist();drawTables();bindOnce();}
renderAll();
</script></body></html>"""


if __name__ == "__main__":
    run()
