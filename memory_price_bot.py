# -*- coding: utf-8 -*-
r"""
메모리 가격 주간 봇 — 민용이 에이전트용
TrendForce 가격표(DRAM 일별, NAND 웨이퍼 주간)를 읽어 이력에 쌓고,
DRAM/NAND 차트 HTML 2개를 만들어 텔레그램으로 보낸다.

실행:  weekly_report.bat 에서 호출 (수동: C:\python312\python.exe memory_price_bot.py)          (수집+생성+전송)
       C:\python312\python.exe memory_price_bot.py --dry    (전송 없이 생성만)
필요:  .env 에 TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (이름이 달라도 아래 후보에서 자동 탐색)
"""
import os, re, sys, json, csv, html, datetime, urllib.request, urllib.parse, uuid

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
HIST = os.path.join(HERE, "memory_price_history.csv")
OUT  = HERE
UA   = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

TOKEN_KEYS = ["TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "TG_BOT_TOKEN", "TG_TOKEN"]
CHAT_KEYS  = ["MY_TELEGRAM_ID", "TELEGRAM_CHAT_ID", "CHAT_ID", "TG_CHAT_ID", "TELEGRAM_USER_ID", "OWNER_CHAT_ID"]

# ── 수동 갱신 항목 (발표되면 여기 숫자만 추가) ─────────────────────────
DRAM_CONTRACT = [["2026-09-30", 26.00], ["2026-10-30", 27.50]]          # DDR4 8Gb PC DRAM 고정거래가
DRAM_QOQ = [["1Q26", 90, 95, 0], ["2Q26", 58, 63, 0], ["3Q26", 13, 18, 0], ["4Q26", 10, 15, 1]]
NAND_QOQ = [["2Q26", 70, 75, 0], ["3Q26", 10, 15, 0], ["4Q26", 15, 20, 1]]   # 마지막 1 = 전망

def page(cfg):
    return """<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>%(title)s</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#07101e;color:#e2e8f0;font-family:'Segoe UI',system-ui,sans-serif;padding:16px;max-width:900px;margin:0 auto}
.top{display:flex;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap}
.badge{border-radius:5px;padding:3px 10px;font-size:11px;font-weight:700;color:#fff;background:%(grad)s}
.live{font-size:11px;color:#22c55e;font-weight:600}
h1{font-size:19px;font-weight:800;margin-bottom:3px}
.sub{color:#5b7390;font-size:11px;margin-bottom:14px;line-height:1.5}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-bottom:14px}
.card{background:#0d1929;border:1px solid #1a2840;border-radius:10px;padding:10px 12px}
.cl{font-size:10px;color:#5b7390;margin-bottom:3px}.cv{font-size:18px;font-weight:800}.cs{font-size:10px;color:#46607d;margin-top:2px}
.box{background:#060e1a;border:1px solid #1a2840;border-radius:12px;padding:14px 10px 8px;margin-bottom:12px}
.bt{font-size:12px;font-weight:700;color:#94a3b8;margin:0 4px 8px}
.h360{height:340px}.h220{height:220px}
table{width:100%%;border-collapse:collapse;font-size:12px}
th,td{padding:6px 8px;border-bottom:1px solid #15233a;text-align:right}
th:first-child,td:first-child{text-align:left}
th{color:#5b7390;font-weight:600}
.up{color:#22c55e}.dn{color:#ef4444}
.note{background:#0d1929;border:1px solid #1a2840;border-radius:10px;padding:10px 12px;font-size:12px;line-height:1.7;color:#b6c4d6;margin-bottom:12px}
.note b{color:#e2e8f0}
.src{font-size:9px;color:#3b5270;line-height:1.6;margin-top:8px}
</style></head><body>
<div class="top"><span class="badge">%(badge)s</span><span class="live">2026.11.24 기준 · 최신 실측 %(last)s</span></div>
<h1>%(h1)s</h1>
<div class="sub">%(sub)s</div>
<div class="cards">%(cards)s</div>
<div class="box"><div class="bt">%(spot_title)s</div><div class="h360"><canvas id="c1"></canvas></div></div>
<div class="box"><div class="bt">분기 계약가 변동률 (QoQ, TrendForce 전망 범위)</div><div class="h220"><canvas id="c2"></canvas></div></div>
<div class="box"><div class="bt">최근 8주 실측</div><table><tr><th>날짜</th><th>스팟가 (US$)</th><th>주간 변동</th></tr>%(rows)s</table></div>
<div class="note">%(note)s</div>
<div class="src">%(src)s</div>
<script>
const S=%(spot)s, C=%(contract)s, Q=%(qoq)s, EV=%(events)s;
const MON=['1월','2월','3월','4월','5월','6월','7월','8월','9월','10월','11월','12월'];
const ts=d=>new Date(d+'T00:00:00').getTime();
const fmt=t=>{const d=new Date(t);return (d.getFullYear()%%100)+'.'+String(d.getMonth()+1).padStart(2,'0')+'.'+String(d.getDate()).padStart(2,'0');};
const evPlugin={id:'ev',afterDraw(c){const{ctx:x,chartArea:a,scales:{x:sx}}=c;EV.forEach((e,i)=>{const p=sx.getPixelForValue(ts(e[0]));if(p<a.left||p>a.right)return;x.save();x.setLineDash([3,3]);x.strokeStyle='#22406a';x.beginPath();x.moveTo(p,a.top);x.lineTo(p,a.bottom);x.stroke();x.setLineDash([]);x.fillStyle='#6b8db8';x.font='10px Segoe UI';x.textAlign='center';x.fillText(e[1],p,a.top+11+(i%%2)*12);x.restore();});}};
const ds=[{label:'%(spot_label)s',data:S.map(p=>({x:ts(p[0]),y:p[1]})),borderColor:'%(c1)s',backgroundColor:'%(c1)s22',fill:true,tension:.25,borderWidth:2.2,pointRadius:2.5,pointHoverRadius:6}];
if(C.length)ds.push({label:'%(contract_label)s',data:C.map(p=>({x:ts(p[0]),y:p[1]})),borderColor:'%(c2)s',backgroundColor:'%(c2)s',borderDash:[6,4],borderWidth:2,pointRadius:5,pointStyle:'rectRot',fill:false,tension:0});
new Chart(document.getElementById('c1'),{type:'line',data:{datasets:ds},options:{responsive:true,maintainAspectRatio:false,interaction:{mode:'nearest',intersect:false},
plugins:{legend:{labels:{color:'#94a3b8',font:{size:11},boxWidth:14}},tooltip:{callbacks:{title:i=>fmt(i[0].parsed.x),label:i=>' '+i.dataset.label+': $'+i.parsed.y.toFixed(2)}}},
scales:{x:{type:'linear',min:ts('%(xmin)s'),max:ts('2026-11-30'),grid:{color:'#0f1d31'},ticks:{color:'#5b7390',font:{size:10},stepSize:30.44*864e5,callback:v=>{const d=new Date(v);return d.getMonth()===0?(d.getFullYear()+''):MON[d.getMonth()];}}},
y:{grid:{color:'#0f1d31'},ticks:{color:'#5b7390',font:{size:10},callback:v=>'$'+v},min:0}}},plugins:[evPlugin]});
const c2opts={responsive:true,maintainAspectRatio:false,
plugins:{legend:{display:false},tooltip:{callbacks:{label:i=>' +'+i.raw[0]+'~'+i.raw[1]+'%%'+(Q[i.dataIndex][3]?' (전망)':'')}}},
scales:{x:{grid:{display:false},ticks:{color:'#94a3b8',font:{size:11}}},y:{grid:{color:'#0f1d31'},ticks:{color:'#5b7390',callback:v=>'+'+v+'%%'},min:0}}};
const lbl={id:'lbl',afterDatasetsDraw(c){const x=c.ctx;c.getDatasetMeta(0).data.forEach((b,i)=>{x.save();x.fillStyle='#e2e8f0';x.font='bold 11px Segoe UI';x.textAlign='center';x.fillText('+'+Q[i][1]+'~'+Q[i][2]+'%%'+(Q[i][3]?' 전망':''),b.x,b.y-6);x.restore();});}};
new Chart(document.getElementById('c2'),{type:'bar',data:{labels:Q.map(q=>q[0]),datasets:[{data:Q.map(q=>[q[1],q[2]]),backgroundColor:Q.map(q=>q[3]?'%(c1)s55':'%(c1)s'),borderRadius:4,barPercentage:.55}]},options:c2opts,plugins:[lbl]});
</script></body></html>""" % cfg

def rows(s):
    out=[]; last=s[-9:]
    for i in range(1,len(last)):
        d,v=last[i]; p=last[i-1][1]; ch=(v/p-1)*100
        cls='up' if ch>0 else ('dn' if ch<0 else '')
        out.append(f"<tr><td>{d}</td><td>{v:.3f}</td><td class='{cls}'>{ch:+.2f}%</td></tr>")
    return ''.join(reversed(out))


def card(l,v,s,c): return f"<div class='card'><div class='cl'>{l}</div><div class='cv' style='color:{c}'>{v}</div><div class='cs'>{s}</div></div>"

# ── 시드 이력 (TrendForce 공개 주간 보고서 실측) ─────────────────────
SEED_DDR4=[["2025-11-12",12.179],["2025-11-18",12.757],["2026-01-07",25.407],["2026-01-14",27.857],["2026-02-04",30.86],["2026-02-10",31.10],["2026-03-18",34.10],["2026-03-24",34.00],["2026-04-07",33.56],["2026-04-14",33.40],["2026-05-05",32.00],["2026-05-12",32.30],["2026-05-19",32.00],["2026-06-23",35.90],["2026-06-30",36.00],["2026-07-07",37.14],["2026-07-15",39.80],["2026-07-21",41.10],["2026-08-04",42.11],["2026-08-10",42.50],["2026-08-18",42.90],["2026-08-25",43.64],["2026-09-01",44.55],["2026-09-08",45.36],["2026-09-15",45.54],["2026-09-23",45.89],["2026-09-29",46.32],["2026-10-06",46.32],["2026-10-20",46.357],["2026-10-28",46.86],["2026-11-03",46.82],["2026-11-10",44.89],["2026-11-17",44.25],["2026-11-24",43.32],["2026-12-01",42.06]]
SEED_TLC=[["2025-11-12",6.455],["2025-12-29",13.055],["2026-01-12",15.052],["2026-02-09",17.948],["2026-03-02",20.586],["2026-03-16",23.000],["2026-03-23",22.834],["2026-03-30",22.155],["2026-04-06",21.68],["2026-04-13",21.00],["2026-05-04",20.472],["2026-05-11",20.541],["2026-05-18",20.707],["2026-05-25",20.638],["2026-06-01",20.683],["2026-06-08",20.638],["2026-06-22",20.069],["2026-06-29",19.862],["2026-07-06",19.293],["2026-07-20",18.931],["2026-08-02",20.125],["2026-08-09",21.125],["2026-08-17",21.208],["2026-08-31",20.708],["2026-09-07",20.146],["2026-09-14",20.083],["2026-09-21",19.883],["2026-09-28",19.396],["2026-10-19",18.592],["2026-10-26",16.883],["2026-11-02",16.152],["2026-11-09",14.267],["2026-11-16",14.238],["2026-11-23",13.786],["2026-11-30",12.659]]

def load_env():
    env = dict(os.environ)
    d = HERE
    for _ in range(4):
        p = os.path.join(d, ".env")
        if os.path.exists(p):
            for line in open(p, encoding="utf-8", errors="ignore"):
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line: continue
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        d = os.path.dirname(d)
    tok  = next((env[k] for k in TOKEN_KEYS if env.get(k)), None)
    chat = next((env[k] for k in CHAT_KEYS if env.get(k)), None)
    return tok, chat

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")

def to_text(raw):
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t))

def parse(raw, label):
    """label 뒤에서 '세션평균  ▲/▼  변동%' 패턴을 찾는다 (열 개수가 바뀌어도 동작)."""
    t = to_text(raw)
    upd = re.search(r"Last Update\s*:?\s*(\d{4}-\d{2}-\d{2})", t)
    i = t.find(label)
    if i < 0 or not upd: return None
    seg = t[i + len(label): i + len(label) + 400]
    m = re.search(r"([\d.]+)\s*(?:▲|▼|—|-|－)?\s*([+-]?[\d.]+)\s*%", seg)
    if not m: return None
    return upd.group(1), float(m.group(1)), float(m.group(2))

def load_hist():
    h = {"DDR4": dict(map(tuple, SEED_DDR4)), "TLC": dict(map(tuple, SEED_TLC))}
    if os.path.exists(HIST):
        for r in csv.reader(open(HIST, encoding="utf-8")):
            if len(r) == 3 and r[0] in h: h[r[0]][r[1]] = float(r[2])
    return h

def merge_parquet(h):
    """collect_dram.py가 쌓는 dram_spot_weekly / dram_contract를 같이 쓴다 (있을 때만)."""
    global DRAM_CONTRACT
    try:
        import pandas as pd
        sp = os.path.join(HERE, "dram_spot_weekly.parquet")
        if os.path.exists(sp):
            d = pd.read_parquet(sp)
            col = "DDR4 8Gb (1Gx8) 3200"
            if col in d:
                for idx, v in d[col].dropna().items():
                    h["DDR4"].setdefault(pd.Timestamp(idx).strftime("%Y-%m-%d"), float(v))
        cp = os.path.join(HERE, "dram_contract.parquet")
        if os.path.exists(cp):
            c = pd.read_parquet(cp)
            col = "DDR4 8Gb 1Gx8"
            if col in c:
                s_ = c[col].dropna()
                pts, last = [], None
                for idx, v in s_.items():
                    if v != last:
                        pts.append([pd.Timestamp(idx).strftime("%Y-%m-%d"), float(v)]); last = v
                if pts:
                    DRAM_CONTRACT = pts   # 직접 수집한 TrendForce 계약가 표가 있으면 그것만 쓴다
    except Exception as e:
        print("  ! parquet 병합 건너뜀:", e)

def dedupe(d, days=3):
    """며칠 간격으로 겹친 점(주간 보고서 vs 일별 가격표)은 늦은 것만 남긴다."""
    ks = sorted(d); keep = {}
    for i, k in enumerate(ks):
        nxt = ks[i + 1] if i + 1 < len(ks) else None
        if nxt and (datetime.date.fromisoformat(nxt) - datetime.date.fromisoformat(k)).days <= days:
            continue
        keep[k] = d[k]
    return keep

def save_hist(h):
    with open(HIST, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for k, d in h.items():
            for day in sorted(d): w.writerow([k, day, d[day]])

def collect(h, pages=None):
    log = []
    pages = pages or {
        "DDR4": ("https://www.trendforce.com/price/dram/dram_spot", "DDR4 8Gb (1Gx8) 3200"),
        "TLC":  ("https://www.trendforce.com/price/flash/wafer_spot", "512Gb TLC"),
    }
    for k, (src, label) in pages.items():
        try:
            raw = src if src.lstrip().startswith("<") else fetch(src)
            r = parse(raw, label)
            if not r: log.append(f"⚠️ {k}: 가격표에서 '{label}'을 못 찾음"); continue
            day, avg, chg = r
            new = day not in h[k]
            h[k][day] = avg
            log.append(f"{k} {day} ${avg:.3f} ({chg:+.2f}%){'' if new else ' · 이미 있음'}")
        except Exception as e:
            log.append(f"⚠️ {k}: 수집 실패 {e}")
    return log

def series(d): return [[k, d[k]] for k in sorted(d)]

def pct(a, b): return (a / b - 1) * 100

def build(h):
    os.makedirs(OUT, exist_ok=True)
    today = datetime.date.today()
    D, T = series(h["DDR4"]), series(h["TLC"])
    dl, dv = D[-1]; tl, tv = T[-1]
    dprev = D[-2][1]; tprev = T[-2][1]
    dpk_day, dpk = max(((k, v) for k, v in D if k >= "2026-06-01"), key=lambda x: x[1])
    tpk_day, tpk = max(T, key=lambda x: x[1])
    d4w = next((v for k, v in reversed(D) if (datetime.date.fromisoformat(dl) - datetime.date.fromisoformat(k)).days >= 28), D[0][1])
    t4w = next((v for k, v in reversed(T) if (datetime.date.fromisoformat(tl) - datetime.date.fromisoformat(k)).days >= 28), T[0][1])
    con = DRAM_CONTRACT[-1][1]
    streak = 0
    for i in range(len(D) - 1, 0, -1):
        if D[i][1] < D[i-1][1]: streak += 1
        else: break
    tstreak = 0
    for i in range(len(T) - 1, 0, -1):
        if T[i][1] < T[i-1][1]: tstreak += 1
        else: break
    arrow = lambda x: "▲" if x > 0 else ("▼" if x < 0 else "→")
    dd = pct(dv, dprev); td = pct(tv, tprev)
    stamp = today.strftime("%Y.%m.%d")

    dram = dict(title="DRAM 가격 트래커", badge="DRAM", grad="linear-gradient(90deg,#3b82f6,#8b5cf6)", last=dl[5:].replace("-", "/"),
        h1="DRAM 스팟 vs 계약가 — DDR4 8Gb (1Gx8 3200)",
        sub="TrendForce 가격표·주간 보고서 실측값 · 계약가는 같은 8Gb DDR4 PC DRAM 고정거래가",
        cards=card(f"DDR4 1Gx8 스팟 ({dl[5:].replace('-','/')})", f"${dv:.2f}", f"{arrow(dd)} {dd:+.2f}% · 직전 대비", "#f97316")
             + card("고점 대비", f"{pct(dv,dpk):+.1f}%", f"${dpk:.2f} ({dpk_day[5:].replace('-','/')}) → ${dv:.2f}", "#ef4444" if dv < dpk else "#22c55e")
             + card(f"DDR4 8Gb 계약가 ({DRAM_CONTRACT[-1][0][5:7]}월)", f"${con:.2f}", "PC DRAM 고정거래가", "#60a5fa")
             + card("스팟 프리미엄", f"{pct(dv,con):+.0f}%", f"스팟이 계약가보다 ${dv-con:.2f} 높음", "#a78bfa"),
        spot_title="스팟가 (점 = TrendForce 발표 실측)", spot_label="DDR4 1Gx8 스팟", contract_label="DDR4 8Gb 계약가",
        c1="#f97316", c2="#60a5fa", xmin="2025-11-01",
        spot=json.dumps(D), contract=json.dumps(DRAM_CONTRACT), qoq=json.dumps(DRAM_QOQ),
        events=json.dumps([["2026-02-04","춘절 둔화"],["2026-05-12","저점권 $32"],["2026-07-21","엔터SSD 매수"],[dpk_day,f"고점 ${dpk:.2f}"]]),
        rows=rows(D),
        note=f"<b>이번 주:</b> DDR4 8Gb 스팟 ${dv:.2f} ({dd:+.2f}%), 4주 전 대비 {pct(dv,d4w):+.1f}%. "
             + (f"{streak}회 연속 하락 중." if streak >= 2 else "연속 하락은 멈춤." if streak == 0 else "") +
             f"<br><b>계약가:</b> 최근 발표 DDR4 8Gb 계약가 ${con:.2f}. 스팟이 계약가보다 {pct(dv,con):.0f}% 높음 — 이 괴리가 줄어드는지가 핵심.",
        src=f"출처: TrendForce DRAM Spot Price 가격표 및 주간 Memory Spot Price Update · 생성 {stamp} (memory_price_bot.py)")

    nand = dict(title="NAND Flash 가격 트래커", badge="NAND Flash", grad="linear-gradient(90deg,#10b981,#f59e0b)", last=tl[5:].replace("-", "/"),
        h1="NAND 스팟 — 512Gb TLC 웨이퍼",
        sub="TrendForce 웨이퍼 가격표·주간 보고서 실측값 · 계약가는 분기 QoQ 전망으로 별도 표시",
        cards=card(f"512Gb TLC 스팟 ({tl[5:].replace('-','/')})", f"${tv:.2f}", f"{arrow(td)} {td:+.2f}% · 직전 대비", "#10b981" if td >= 0 else "#ef4444")
             + card("고점 대비", f"{pct(tv,tpk):+.0f}%", f"${tpk:.2f} ({tpk_day[5:].replace('-','/')}) → ${tv:.2f}", "#ef4444")
             + card("4주 변화", f"{pct(tv,t4w):+.1f}%", f"${t4w:.2f} → ${tv:.2f}", "#f59e0b")
             + card("연속 하락", f"{tstreak}주", "직전 대비 하락이 이어진 횟수", "#34d399"),
        spot_title="스팟가 (점 = TrendForce 발표 실측)", spot_label="512Gb TLC 웨이퍼 스팟", contract_label="",
        c1="#10b981", c2="#fbbf24", xmin="2025-11-01",
        spot=json.dumps(T), contract="[]", qoq=json.dumps(NAND_QOQ),
        events=json.dumps([[tpk_day,f"고점 ${tpk:.2f}"],["2026-08-17","Rubin 반등"],["2026-10-26","광군제 덤핑"]]),
        rows=rows(T),
        note=f"<b>이번 주:</b> 512Gb TLC 웨이퍼 ${tv:.3f} ({td:+.2f}%), 4주 전 대비 {pct(tv,t4w):+.1f}%, 고점 대비 {pct(tv,tpk):.0f}%."
             + "<br><b>계약가:</b> 분기 QoQ 전망은 막대 차트 참조. 스팟이 계약가 아래로 내려가 있으면 계약 협상을 누르는 쪽으로 작용.",
        src=f"출처: TrendForce Wafer Spot Price 가격표 및 주간 Memory Spot Price Update · 생성 {stamp} (memory_price_bot.py)")

    for cfg in (dram, nand):
        cfg["h1"] = cfg["h1"]
    html_d = page(dram).replace("2026.11.24 기준", f"{stamp} 기준").replace("max:ts('2026-11-30')", "max:ts('" + (today + datetime.timedelta(days=7)).isoformat() + "')")
    html_n = page(nand).replace("2026.11.24 기준", f"{stamp} 기준").replace("max:ts('2026-11-30')", "max:ts('" + (today + datetime.timedelta(days=7)).isoformat() + "')")
    fd = os.path.join(OUT, f"mem_dram_{today:%m%d}.html"); fn = os.path.join(OUT, f"mem_nand_{today:%m%d}.html")
    open(fd, "w", encoding="utf-8").write(html_d); open(fn, "w", encoding="utf-8").write(html_n)
    summary = (f"📊 메모리 가격 주간 업데이트 ({stamp})\n\n"
               f"DRAM DDR4 8Gb 스팟 ({dl[5:]}): ${dv:.2f} {arrow(dd)}{dd:+.2f}%\n"
               f" · 4주 {pct(dv,d4w):+.1f}% · 고점 대비 {pct(dv,dpk):+.1f}% · 계약가 대비 {pct(dv,con):+.0f}%\n\n"
               f"NAND 512Gb TLC 웨이퍼 ({tl[5:]}): ${tv:.3f} {arrow(td)}{td:+.2f}%\n"
               f" · 4주 {pct(tv,t4w):+.1f}% · 고점 대비 {pct(tv,tpk):+.0f}%\n\n"
               f"첨부 HTML을 열면 인터랙티브 차트가 보여요.")
    return fd, fn, summary

def tg(token, method, fields, file_path=None):
    url = f"https://api.telegram.org/bot{token}/{method}"
    if not file_path:
        data = urllib.parse.urlencode(fields).encode()
        return json.loads(urllib.request.urlopen(url, data=data, timeout=60).read())
    b = uuid.uuid4().hex; body = b""
    for k, v in fields.items():
        body += f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    body += (f"--{b}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{os.path.basename(file_path)}\"\r\n"
             f"Content-Type: text/html\r\n\r\n").encode() + open(file_path, "rb").read() + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    return json.loads(urllib.request.urlopen(req, timeout=120).read())

def main():
    dry = "--dry" in sys.argv
    h = load_hist()
    log = collect(h)
    save_hist(h)
    merge_parquet(h)
    h = {k: dedupe(v) for k, v in h.items()}
    fd, fn, summary = build(h)
    print("\n".join(log)); print(summary); print("파일:", fd, fn)
    if dry: return
    tok, chat = load_env()
    if not tok or not chat:
        print("  ! .env에서 텔레그램 토큰/챗ID를 못 찾음 - 발송 건너뜀. 후보:", TOKEN_KEYS, CHAT_KEYS); return
    warn = [l for l in log if l.startswith("⚠️")]
    tg(tok, "sendMessage", {"chat_id": chat, "text": summary + ("\n\n" + "\n".join(warn) if warn else "")})
    for f, cap in ((fd, "DRAM 스팟·계약가 차트"), (fn, "NAND 스팟 차트")):
        tg(tok, "sendDocument", {"chat_id": chat, "caption": cap}, f)
    print("✅ 텔레그램 전송 완료")

if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        pass
    except Exception as e:
        print("  ! memory_price_bot 실패(무시하고 계속):", e)
    sys.exit(0)
