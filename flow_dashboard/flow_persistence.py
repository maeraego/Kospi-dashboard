# -*- coding: utf-8 -*-
"""
외국인 순매수 지속성(persistence) 측정 + HTML 대시보드 생성.

측정:
  - 주간/월간 리샘플 (순매수합/거래대금합 = 정규화 순매수비율)
  - AR(1) φ (+표준오차), half-life = ln0.5/lnφ
  - ACF(1..8) 감쇠 형태
  - 연속확률: P(다음도 같은 부호), 매수지속 P(매수|매수) vs 매도지속 P(매도|매도) [비대칭]
  - 평균 연속기간(run length) 부호별
  - 국면별 AR(1): 강세(지수>이동평균) vs 약세

실행:  python flow_persistence.py   → flow_ic_output/persistence.json + persistence_dashboard.html
demo:  python flow_persistence.py --demo   (합성데이터로 대시보드 미리보기)
"""

import os
import sys
import json
import numpy as np
import pandas as pd

try:
    import flow_ic as FI
    OUTDIR = FI.OUTDIR
except Exception:
    OUTDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flow_ic_output")

MARKETS = {"KOSPI": "1001", "KOSDAQ": "2001"}


def _mfreq():
    """월말 리샘플 표기 (pandas>=2.2는 'ME', 이전은 'M')."""
    try:
        pd.Series([0.0], index=pd.to_datetime(["2020-01-31"])).resample("ME").last()
        return "ME"
    except Exception:
        return "M"


MFREQ = _mfreq()


# ---------------- 통계 코어 (네트워크 무관) ----------------
def ar1(x: np.ndarray):
    """AR(1) OLS: x_t = c + φ x_{t-1} + e. φ, 표준오차, half-life, n 반환."""
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    if len(x) < 20:
        return None
    y = x[1:]
    xl = x[:-1]
    X = np.column_stack([np.ones_like(xl), xl])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    n = len(y)
    s2 = resid @ resid / (n - 2)
    xtx_inv = np.linalg.inv(X.T @ X)
    se_phi = float(np.sqrt(s2 * xtx_inv[1, 1]))
    phi = float(beta[1])
    hl = float(np.log(0.5) / np.log(phi)) if 0 < phi < 1 else None
    return {"phi": phi, "se": se_phi, "half_life": hl, "n": int(n),
            "tstat": phi / se_phi if se_phi > 0 else None}


def acf(x: np.ndarray, nlags=8):
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    x = x - x.mean()
    denom = (x @ x)
    out = []
    for k in range(1, nlags + 1):
        if denom == 0 or len(x) <= k:
            out.append(0.0)
        else:
            out.append(float((x[k:] @ x[:-k]) / denom))
    return out


def continuation(x: np.ndarray):
    s = np.sign(np.asarray(x, float))
    s = s[~np.isnan(s)]
    s = s[s != 0]
    if len(s) < 10:
        return None
    prev, cur = s[:-1], s[1:]
    p_same = float(np.mean(prev == cur))
    mpos, mneg = prev == 1, prev == -1
    p_bb = float(np.mean(cur[mpos] == 1)) if mpos.any() else None
    p_ss = float(np.mean(cur[mneg] == -1)) if mneg.any() else None
    # run length by sign
    runs_pos, runs_neg, cnt = [], [], 1
    for i in range(1, len(s)):
        if s[i] == s[i - 1]:
            cnt += 1
        else:
            (runs_pos if s[i - 1] == 1 else runs_neg).append(cnt)
            cnt = 1
    (runs_pos if s[-1] == 1 else runs_neg).append(cnt)
    return {"p_same": p_same, "p_buy_buy": p_bb, "p_sell_sell": p_ss,
            "run_pos": float(np.mean(runs_pos)) if runs_pos else None,
            "run_neg": float(np.mean(runs_neg)) if runs_neg else None,
            "pos_share": float(np.mean(s == 1))}


def regime_ar1(x: pd.Series, regime_bull: pd.Series):
    """국면별 조건부 AR(1): t-1이 해당 국면인 연속쌍만 사용."""
    df = pd.concat([x.rename("x"), regime_bull.rename("bull")], axis=1).dropna()
    if len(df) < 40:
        return {"bull": None, "bear": None}
    v = df["x"].values
    y, xl = v[1:], v[:-1]
    reg = df["bull"].values[:-1].astype(bool)
    out = {}
    for key, mask in [("bull", reg), ("bear", ~reg)]:
        if mask.sum() < 20:
            out[key] = None
            continue
        X = np.column_stack([np.ones(mask.sum()), xl[mask]])
        beta, *_ = np.linalg.lstsq(X, y[mask], rcond=None)
        phi = float(beta[1])
        out[key] = {"phi": phi,
                    "half_life": float(np.log(0.5) / np.log(phi)) if 0 < phi < 1 else None,
                    "n": int(mask.sum())}
    return out


# ---------------- 신호 구성 ----------------
def foreign_ratio(net_val: pd.DataFrame, gross_buy: pd.DataFrame, freq: str) -> pd.Series:
    """freq='W' 또는 'M'. 기간합 순매수 / 기간합 총거래대금."""
    fgn = None
    for c in ["외국인", "외국인합계"]:
        if c in net_val.columns:
            fgn = pd.to_numeric(net_val[c], errors="coerce"); break
    if fgn is None:
        raise KeyError(f"외국인 컬럼 없음. 실제={list(net_val.columns)}")
    tot = None
    for c in ["전체", "합계"]:
        if c in gross_buy.columns:
            tot = pd.to_numeric(gross_buy[c], errors="coerce"); break
    if tot is None:
        raise KeyError(f"총거래대금 컬럼 없음. 실제={list(gross_buy.columns)}")
    net_r = fgn.resample(freq).sum()
    tot_r = tot.resample(freq).sum().replace(0, np.nan)
    return (net_r / tot_r).dropna()


def compute_market(net_val, gross_buy, close):
    res = {}
    for freq, label, macol in [("W", "weekly", 26), (MFREQ, "monthly", 12)]:
        r = foreign_ratio(net_val, gross_buy, freq)
        c = close.resample(freq).last().reindex(r.index)
        bull = (c > c.rolling(macol, min_periods=macol // 2).mean())
        res[label] = {
            "ar1": ar1(r.values),
            "acf": acf(r.values, 8),
            "cont": continuation(r.values),
            "regime": regime_ar1(r, bull),
            "series": {"dates": [d.strftime("%Y-%m") for d in r.index],
                       "values": [round(float(v), 4) for v in r.values]},
        }
    return res


# ---------------- 데이터 수집 ----------------
def fetch(ticker, start, end):
    from pykrx import stock
    net = stock.get_market_trading_value_by_date(start, end, ticker, on="순매수", detail=False)
    gross = stock.get_market_trading_value_by_date(start, end, ticker, on="매수", detail=False)
    ohlcv = stock.get_index_ohlcv_by_date(start, end, ticker)
    return net, gross, pd.to_numeric(ohlcv["종가"], errors="coerce")


# ---------------- 대시보드 ----------------
def render_html(metrics: dict, demo=False) -> str:
    blob = json.dumps(metrics, ensure_ascii=False)
    banner = ('<div class="demo">합성 데모 데이터 — 집에서 실데이터로 재생성하면 실제 숫자로 채워집니다</div>'
              if demo else '')
    return _HTML_TEMPLATE.replace("__DATA__", blob).replace("__BANNER__", banner)


def run(demo=False):
    os.makedirs(OUTDIR, exist_ok=True)
    if demo:
        metrics = _demo_metrics()
    else:
        end = pd.Timestamp.today().strftime("%Y%m%d")
        start = getattr(FI, "START", "20050101")
        metrics = {}
        for mkt, tk in MARKETS.items():
            print(f"[{mkt}] 수집…")
            net, gross, close = fetch(tk, start, end)
            metrics[mkt] = compute_market(net, gross, close)
        with open(os.path.join(OUTDIR, "persistence.json"), "w", encoding="utf-8") as f:
            json.dump(metrics, f, ensure_ascii=False, indent=2)
        # 콘솔 요약
        for mkt, m in metrics.items():
            w, mo = m["weekly"], m["monthly"]
            print(f"\n[{mkt}] 주간 φ={w['ar1']['phi']:.3f} (t={w['ar1']['tstat']:.1f}) "
                  f"half-life={w['ar1']['half_life']}")
            if w["cont"]:
                print(f"        매수지속 P(매수|매수)={w['cont']['p_buy_buy']:.2f} vs "
                      f"매도지속 P(매도|매도)={w['cont']['p_sell_sell']:.2f}")
            print(f"        월간 φ={mo['ar1']['phi']:.3f} half-life={mo['ar1']['half_life']}")

    html = render_html(metrics, demo=demo)
    path = os.path.join(OUTDIR, "persistence_dashboard.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\n대시보드 → {path}")
    return path


# ---------------- 데모 지표 (합성) ----------------
def _demo_metrics():
    rng = np.random.default_rng(3)
    out = {}
    for mkt, (phiW, phiM) in [("KOSPI", (0.42, 0.28)), ("KOSDAQ", (0.31, 0.20))]:
        m = {}
        for label, phi, n, macol in [("weekly", phiW, 1000, 26), ("monthly", phiM, 230, 12)]:
            x = np.zeros(n)
            for t in range(1, n):
                x[t] = phi * x[t - 1] + rng.normal(0, 1)
            x = x / np.std(x) * 0.15
            # 매도가 더 지속되도록 음수쪽 지속성 주입
            for t in range(1, n):
                if x[t - 1] < 0 and rng.random() < 0.15:
                    x[t] = -abs(x[t]) * 1.3
            idx = pd.date_range("2005-01-01", periods=n, freq=("W" if label == "weekly" else MFREQ))
            s = pd.Series(x, idx)
            close = pd.Series(1000 * np.exp(np.cumsum(rng.normal(0.001, 0.03, n))), idx)
            bull = close > close.rolling(macol, min_periods=macol // 2).mean()
            m[label] = {"ar1": ar1(x), "acf": acf(x, 8), "cont": continuation(x),
                        "regime": regime_ar1(s, bull),
                        "series": {"dates": [d.strftime("%Y-%m") for d in idx[-60:]],
                                   "values": [round(float(v), 4) for v in x[-60:]]}}
        out[mkt] = m
    return out


_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>외국인 순매수 지속성</title>
<style>
:root{
  --bg:#0b1016; --panel:#121a24; --panel2:#0e151d; --line:#1e2b39;
  --ink:#e8eef5; --dim:#7c8da0; --muted:#4c5d70;
  --buy:#e5484d; --buy-dim:#5a2327; --sell:#2f7ff0; --sell-dim:#173254;
  --accent:#e5b23c;
}
*{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{background:var(--bg);color:var(--ink);
  font-family:"Pretendard","Apple SD Gothic Neo","Malgun Gothic",system-ui,sans-serif;
  line-height:1.5;padding:20px 16px 64px;max-width:960px;margin:0 auto;
  background-image:radial-gradient(1200px 500px at 80% -10%,#132030 0%,transparent 60%);}
.demo{background:var(--accent);color:#1a1206;font-size:12px;font-weight:600;
  padding:8px 12px;border-radius:6px;margin-bottom:16px;letter-spacing:.02em}
.eyebrow{font-size:11px;letter-spacing:.28em;text-transform:uppercase;color:var(--muted);
  font-weight:600;margin-bottom:8px}
h1{font-size:clamp(24px,6vw,38px);font-weight:800;letter-spacing:-.02em;line-height:1.1}
h1 .thin{font-weight:300;color:var(--dim)}
.sub{color:var(--dim);font-size:14px;margin-top:10px;max-width:60ch}
.tabs{display:flex;gap:4px;margin:22px 0 18px;background:var(--panel2);
  padding:4px;border-radius:10px;width:fit-content;border:1px solid var(--line)}
.tab{padding:7px 18px;border-radius:7px;font-size:13px;font-weight:600;color:var(--dim);
  cursor:pointer;border:none;background:none;transition:.15s}
.tab.on{background:var(--panel);color:var(--ink);box-shadow:0 1px 0 #223143 inset}
.freq{display:flex;gap:16px;margin-bottom:20px;font-size:13px}
.freq button{background:none;border:none;color:var(--muted);font-weight:600;cursor:pointer;
  padding-bottom:4px;border-bottom:2px solid transparent}
.freq button.on{color:var(--accent);border-color:var(--accent)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px}
.card{background:linear-gradient(180deg,var(--panel),var(--panel2));border:1px solid var(--line);
  border-radius:14px;padding:18px}
.card h3{font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);
  font-weight:700;margin-bottom:14px}
.big{font-size:40px;font-weight:800;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.big small{font-size:14px;color:var(--dim);font-weight:600;margin-left:6px}
.kv{display:flex;justify-content:space-between;font-size:13px;padding:6px 0;border-top:1px solid var(--line)}
.kv:first-of-type{border-top:none}.kv span:first-child{color:var(--dim)}
.kv b{font-variant-numeric:tabular-nums;font-weight:700}
.hl-note{font-size:12px;color:var(--dim);margin-top:10px}
.bars{display:flex;align-items:flex-end;gap:6px;height:110px;margin-top:6px}
.bar{flex:1;background:var(--sell);border-radius:3px 3px 0 0;position:relative;min-height:2px;
  transition:height .4s}
.bar.pos{background:var(--accent)}
.bar span{position:absolute;bottom:-18px;left:0;right:0;text-align:center;font-size:10px;color:var(--muted)}
.asym{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:4px}
.asym .col{text-align:center}
.gauge{height:90px;display:flex;align-items:flex-end;justify-content:center;gap:2px}
.gfill{width:46px;border-radius:6px 6px 0 0}
.asym .lbl{font-size:12px;color:var(--dim);margin-top:8px}
.asym .val{font-size:26px;font-weight:800;font-variant-numeric:tabular-nums;margin-top:6px}
.buy{color:var(--buy)} .sell{color:var(--sell)}
.regime{display:flex;gap:10px}
.regime .r{flex:1;text-align:center;padding:14px 8px;border-radius:10px;border:1px solid var(--line)}
.regime .r.bull{background:var(--buy-dim)} .regime .r.bear{background:var(--sell-dim)}
.regime .r .p{font-size:28px;font-weight:800;font-variant-numeric:tabular-nums}
.spark{width:100%;height:60px;margin-top:8px}
.foot{margin-top:32px;font-size:12px;color:var(--muted);border-top:1px solid var(--line);padding-top:16px}
.method{color:var(--dim);font-size:12.5px;line-height:1.7;margin-top:6px}
.msec{margin-top:40px}
.msec .eyebrow{margin-bottom:14px}
.mcard{background:linear-gradient(180deg,var(--panel),var(--panel2));border:1px solid var(--line);
  border-radius:14px;padding:18px 20px;margin-bottom:14px}
.mcard .tag{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:11px;letter-spacing:.1em;
  color:var(--accent);font-weight:700}
.mcard h4{font-size:16px;font-weight:700;margin:6px 0 6px}
.mcard p{font-size:13px;color:var(--dim);line-height:1.65;margin:6px 0}
.eq{font-family:"Cambria Math","Times New Roman",Georgia,serif;font-size:17px;color:var(--ink);
  text-align:center;padding:14px 10px;background:#0a1119;border:1px solid var(--line);
  border-radius:8px;margin:12px 0;overflow-x:auto;white-space:nowrap}
.eq var{font-style:italic}
.frac{display:inline-flex;flex-direction:column;vertical-align:middle;text-align:center;margin:0 5px}
.frac .num{border-bottom:1.5px solid currentColor;padding:2px 9px}
.frac .den{padding:2px 9px}
.map{font-size:12px;color:var(--muted);margin-top:10px;line-height:1.6}
.map b{color:var(--dim)}
</style></head>
<body>
__BANNER__
<div class="eyebrow">Foreign Net-Buying · Persistence</div>
<h1>외국인 순매수는 <span class="thin">얼마나 오래</span> 한 방향으로 가는가</h1>
<p class="sub">순매수 부호가 얼마나 지속되는지를 AR(1) 계수와 half-life로 측정합니다.
지속성이 강할수록 CCF 사전백색화가 필수이며, 롤링합 신호의 근거가 됩니다.</p>

<div class="tabs" id="tabs"></div>
<div class="freq" id="freq">
  <button data-f="weekly" class="on">주간</button>
  <button data-f="monthly">월간</button>
</div>

<div class="grid" id="grid"></div>

<div class="msec">
<div class="eyebrow">Method · 공식</div>

<div class="mcard">
  <div class="tag">AR(1) · 지속성</div>
  <h4>자기회귀 — φ 와 half-life</h4>
  <p>이번 기간 순매수비율 <var>x</var><sub>t</sub> 를 직전 값으로 회귀. φ가 지속성의 크기다.</p>
  <div class="eq"><var>x</var><sub>t</sub> = <var>c</var> + <var>φ</var> <var>x</var><sub>t−1</sub> + <var>ε</var><sub>t</sub></div>
  <div class="eq"><var>φ&#770;</var> = <span class="frac"><span class="num">Σ (<var>x</var><sub>t</sub> − <var>x&#772;</var>)(<var>x</var><sub>t−1</sub> − <var>x&#772;</var>)</span><span class="den">Σ (<var>x</var><sub>t−1</sub> − <var>x&#772;</var>)²</span></span>
     &nbsp;&nbsp;&nbsp; <var>h</var><sub>½</sub> = <span class="frac"><span class="num">ln 0.5</span><span class="den">ln <var>φ</var></span></span></div>
  <div class="map"><b>대시보드 연결 →</b> 「지속성 계수 φ」 카드와 half-life. φ→1이면 매우 지속적, φ→0이면 무기억. 0&lt;φ&lt;1에서만 half-life 정의.</div>
</div>

<div class="mcard">
  <div class="tag">CCF · 선행-지연</div>
  <h4>교차상관 + 사전백색화</h4>
  <p>플로우 <var>x</var>가 지수수익률 <var>y</var>를 <var>k</var>기간 선행하는지. <var>k</var>&gt;0이면 <var>x</var>가 선행(예측 가능·tradable).</p>
  <div class="eq"><var>ρ</var><sub>xy</sub>(<var>k</var>) = <span class="frac"><span class="num">Cov(<var>x</var><sub>t</sub>, <var>y</var><sub>t+k</sub>)</span><span class="den"><var>σ</var><sub>x</sub> <var>σ</var><sub>y</sub></span></span></div>
  <p><var>x</var>가 자기상관이면 위 raw CCF는 <span class="buy">허위 선행</span>을 만든다. → AR(<var>p</var>)로 백색화한 잔차끼리 CCF (우리는 <var>p</var>=5):</p>
  <div class="eq"><var>α</var><sub>t</sub> = <var>x</var><sub>t</sub> − Σ <var>φ&#770;</var><sub>i</sub> <var>x</var><sub>t−i</sub> ,&nbsp; <var>β</var><sub>t</sub> = <var>y</var><sub>t</sub> − Σ <var>φ&#770;</var><sub>i</sub> <var>y</var><sub>t−i</sub> &nbsp;⟶&nbsp; <var>ρ</var><sub>αβ</sub>(<var>k</var>)</div>
  <div class="map"><b>대시보드 연결 →</b> 「ACF」 카드가 <var>x</var>의 자기상관(=백색화가 필요한 이유)을 보여줌. CCF 산출 자체는 flow_ccf.py.</div>
</div>

<div class="mcard">
  <div class="tag">t · 유의성</div>
  <h4>t-검정과 유의밴드</h4>
  <p>φ가 0과 유의하게 다른지, CCF peak가 우연인지 판정.</p>
  <div class="eq"><var>t</var> = <span class="frac"><span class="num"><var>φ&#770;</var></span><span class="den">SE(<var>φ&#770;</var>)</span></span> ,&nbsp; SE = <span class="frac"><span class="num"><var>s</var>²</span><span class="den">Σ (<var>x</var><sub>t−1</sub> − <var>x&#772;</var>)²</span></span><sup>&nbsp;1/2</sup> ,&nbsp; |<var>t</var>| &gt; 1.96 ⟶ 유의</div>
  <div class="eq">CCF 밴드 = ±<span class="frac"><span class="num">1.96</span><span class="den">√<var>n</var></span></span> <span style="font-size:12px;color:var(--muted)">(lag당)</span> ,&nbsp; Bonferroni = ±<span class="frac"><span class="num"><var>Φ</var><sup>−1</sup>(1 − 0.025/<var>m</var>)</span><span class="den">√<var>n</var></span></span></div>
  <div class="map"><b>대시보드 연결 →</b> φ 카드의 <var>t</var>값. CCF는 <var>m</var>개 lag를 스캔하므로 per-lag 1.96 대신 Bonferroni 밴드(band_bonf)로 보수 판정. 귀무가설에서 <var>ρ&#770;</var>(<var>k</var>) ~ N(0, 1/<var>n</var>).</div>
</div>
</div>

<div class="foot">
  <b>읽는 법.</b>
  <div class="method">
  φ(AR1) = 이번 기간 순매수비율이 다음 기간에 얼마나 이어지는지(0~1, 클수록 지속적).
  half-life = 충격이 절반으로 줄어드는 기간. 매수지속·매도지속 비대칭 = 유입은 스며들고 유출은 몰리는 성향.
  φ가 양(+)이라 지속되더라도 그것이 <b>미래 수익률 예측</b>과 같지는 않습니다 — 예측력은 별도(CCF k&gt;0·적중율)로 확인.
  </div>
</div>

<script>
const DATA = __DATA__;
let mkt = Object.keys(DATA)[0], freq = "weekly";

const tabsEl = document.getElementById("tabs");
Object.keys(DATA).forEach(m=>{
  const b=document.createElement("button");
  b.className="tab"+(m===mkt?" on":"");b.textContent=m;
  b.onclick=()=>{mkt=m;[...tabsEl.children].forEach(c=>c.classList.toggle("on",c.textContent===m));render();};
  tabsEl.appendChild(b);
});
document.querySelectorAll("#freq button").forEach(b=>{
  b.onclick=()=>{freq=b.dataset.f;
    document.querySelectorAll("#freq button").forEach(x=>x.classList.toggle("on",x===b));render();};
});

const f2=(x)=>x==null?"—":(x).toFixed(2);
const f3=(x)=>x==null?"—":(x).toFixed(3);
const hl=(x)=>x==null?"—":(x).toFixed(1);

function render(){
  const d=DATA[mkt][freq], unit=freq==="weekly"?"주":"개월";
  const ar=d.ar1, cont=d.cont, reg=d.regime;
  const grid=document.getElementById("grid");
  // ACF bars
  const acfMax=Math.max(...d.acf.map(Math.abs),0.05);
  const acfBars=d.acf.map((v,i)=>{
    const h=Math.abs(v)/acfMax*100;
    return `<div class="bar ${v>=0?'pos':''}" style="height:${h}%"><span>${i+1}</span></div>`;
  }).join("");
  // asymmetry gauges
  const bb=cont?cont.p_buy_buy:null, ss=cont?cont.p_sell_sell:null;
  const gH=(p)=>p==null?4:Math.max(4,p*90);
  // regime
  const rb=reg&&reg.bull?reg.bull.phi:null, rr=reg&&reg.bear?reg.bear.phi:null;

  grid.innerHTML=`
  <div class="card">
    <h3>지속성 계수 φ (AR1)</h3>
    <div class="big">${f2(ar?ar.phi:null)}<small>t=${ar&&ar.tstat?ar.tstat.toFixed(1):"—"}</small></div>
    <div class="hl-note">half-life ≈ <b style="color:var(--accent)">${hl(ar?ar.half_life:null)} ${unit}</b>
      — 충격이 절반으로 줄어드는 시간</div>
    <div style="margin-top:14px">
      <div class="kv"><span>표본수</span><b>${ar?ar.n:"—"}</b></div>
      <div class="kv"><span>표준오차</span><b>${f3(ar?ar.se:null)}</b></div>
    </div>
  </div>

  <div class="card">
    <h3>자기상관 감쇠 (ACF, lag 1–8)</h3>
    <div class="bars">${acfBars}</div>
    <div class="hl-note" style="margin-top:26px">막대가 완만히 낮아질수록 지속성이 길게 이어집니다.</div>
  </div>

  <div class="card">
    <h3>매수지속 vs 매도지속</h3>
    <div class="asym">
      <div class="col">
        <div class="gauge"><div class="gfill" style="height:${gH(bb)}%;background:var(--buy)"></div></div>
        <div class="val buy">${bb==null?"—":Math.round(bb*100)+"%"}</div>
        <div class="lbl">P(다음도 매수 | 매수)</div>
      </div>
      <div class="col">
        <div class="gauge"><div class="gfill" style="height:${gH(ss)}%;background:var(--sell)"></div></div>
        <div class="val sell">${ss==null?"—":Math.round(ss*100)+"%"}</div>
        <div class="lbl">P(다음도 매도 | 매도)</div>
      </div>
    </div>
    <div class="hl-note" style="text-align:center">평균 연속: 매수 ${cont&&cont.run_pos?cont.run_pos.toFixed(1):"—"}${unit} ·
      매도 ${cont&&cont.run_neg?cont.run_neg.toFixed(1):"—"}${unit}</div>
  </div>

  <div class="card">
    <h3>국면별 지속성 φ</h3>
    <div class="regime">
      <div class="r bull"><div class="p buy">${f2(rb)}</div><div class="lbl">강세장</div></div>
      <div class="r bear"><div class="p sell">${f2(rr)}</div><div class="lbl">약세장</div></div>
    </div>
    <div class="hl-note">지수가 이동평균 위/아래일 때를 나눠 조건부 AR(1)로 추정.</div>
  </div>

  <div class="card" style="grid-column:1/-1">
    <h3>최근 순매수비율 추이 (${unit})</h3>
    ${spark(d.series)}
  </div>`;
}

function spark(series){
  const v=series.values, n=v.length; if(!n) return "";
  const W=900,H=60,mx=Math.max(...v.map(Math.abs),0.01);
  const x=i=>i/(n-1)*W, y=val=>H/2 - (val/mx)*(H/2-4);
  const zero=H/2;
  let bars="";
  const bw=Math.max(1,W/n-1.5);
  v.forEach((val,i)=>{
    const yy=y(val), h=Math.abs(zero-yy);
    bars+=`<rect x="${x(i)-bw/2}" y="${Math.min(yy,zero)}" width="${bw}" height="${h}"
      fill="${val>=0?'var(--buy)':'var(--sell)'}" opacity=".85"/>`;
  });
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <line x1="0" y1="${zero}" x2="${W}" y2="${zero}" stroke="var(--line)"/>${bars}</svg>`;
}
render();
</script>
</body></html>"""


if __name__ == "__main__":
    run(demo="--demo" in sys.argv)
