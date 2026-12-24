# -*- coding: utf-8 -*-
r"""
memory_price_bot.py  -  DRAM·NAND 스팟/계약가 장기 차트(HTML 1장) 텔레그램 발송

한 파일 안에 두 차트:
  DRAM  : DDR4 8Gb 계약가(월, D램익스체인지) + DDR4 1Gx8 스팟(주, TrendForce)
  NAND  : 128Gb MLC 계약가(월, D램익스체인지) + 512Gb TLC 웨이퍼 스팟(주, TrendForce)

★ 정합성 원칙 (이걸 깨면 차트가 거짓말을 한다)
  - 같은 제품·같은 집계 기준끼리만 선으로 잇는다.
  - DDR4 스팟 기준 칩이 2024-12에 1Gx8 2666MT/s -> 3200MT/s로 바뀌었다
    (11/20 보고서 2666 $1.834, 12/25 보고서 3200 $1.466). 같은 달 2666 일별가 $1.764라
    이어 붙이면 약 -17% 가짜 급락이 생긴다 -> 2666 구간은 별도 회색 선, 연결하지 않는다.
  - 계약가는 D램익스체인지가 2016-06부터 같은 제품으로 매달 집계(언론이 '조사 시작 이래'로 비교).
    여기선 2021-07(직전 사이클 정점)부터 월별로 확인된 값만 넣었다. 빈 달은 비워 둔다.
  - NAND 계약가(128Gb MLC)와 스팟(512Gb TLC 웨이퍼)은 서로 다른 제품이다. 괴리를 계산하지 않는다.
  - collect_dram.py의 dram_contract.parquet은 발표보다 약 1개월 늦게 찍혀(10월값 $27.5가 11/30에 등장)
    계약가로 쓰지 않는다. 계약가는 아래 CONTRACT_* 월별 표에 발표 때마다 한 줄 추가.

실행:  weekly_report.bat 에서 호출 (수동: C:\python312\python.exe memory_price_bot.py)
       C:\python312\python.exe memory_price_bot.py --dry    (전송 없이 생성만)
       python memory_price_bot.py --page docs/memory.html    (클라우드: 수집·발송 없이 웹 페이지만)
웹:    https://maeraego.github.io/Kospi-dashboard/memory.html (코스피 대시보드 상단 버튼)
       PC가 매주 월 수집 -> memory_price_history.csv push -> 클라우드 빌드가 docs/memory.html 갱신.
       로컬에선 memory_dashboard.html(gitignore)도 같이 써서 dashboard.html의 버튼이 열 수 있게 한다.
필요:  .env 의 TELEGRAM_TOKEN, MY_TELEGRAM_ID
"""
import os, re, sys, json, csv, html, datetime, urllib.request, urllib.parse, uuid

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
HIST = os.path.join(HERE, "memory_price_history.csv")
OUT = HERE
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
TOKEN_KEYS = ["TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "TG_BOT_TOKEN", "TG_TOKEN"]
CHAT_KEYS = ["MY_TELEGRAM_ID", "TELEGRAM_CHAT_ID", "CHAT_ID", "TG_CHAT_ID", "TELEGRAM_USER_ID", "OWNER_CHAT_ID"]

# ── 계약가 (D램익스체인지 월평균 고정거래가, US$) ── 발표되면 한 줄 추가 ─────────
# None = 그 달 발표값을 확인하지 못함(선을 비워 둔다). 일부 달은 발표된 전월비(%)로 역산.
CONTRACT_DRAM = {  # PC DRAM DDR4 8Gb 1Gx8
    "2021-07": 4.10, "2021-08": 4.10, "2021-09": 4.10, "2021-10": 3.71, "2021-11": 3.71, "2021-12": 3.71,
    "2022-01": 3.41, "2022-02": 3.41, "2022-03": 3.41, "2022-04": 3.41, "2022-05": 3.35, "2022-06": 3.35,
    "2022-07": 2.88, "2022-08": 2.85, "2022-09": 2.85, "2022-10": 2.21, "2022-11": 2.21, "2022-12": 2.21,
    "2023-01": 1.81, "2023-02": 1.81, "2023-03": 1.81, "2023-04": 1.45, "2023-05": 1.40, "2023-06": 1.36,
    "2023-07": 1.34, "2023-08": 1.30, "2023-09": 1.30, "2023-10": 1.50, "2023-11": 1.55, "2023-12": 1.65,
    "2024-01": 1.80, "2024-02": 1.80, "2024-03": 1.80, "2024-04": 2.10, "2024-05": 2.10, "2024-06": 2.10,
    "2024-07": 2.10, "2024-08": 2.05, "2024-09": 1.70, "2024-10": 1.70, "2024-11": 1.35, "2024-12": 1.35,
    "2025-01": 1.35, "2025-02": 1.35, "2025-03": 1.35, "2025-04": 1.65, "2025-05": 2.10, "2025-06": 2.60,
    "2025-07": 3.90, "2025-08": 5.70, "2025-09": 6.30, "2025-10": 7.00, "2025-11": 8.10, "2025-12": 9.30,
    "2026-01": 11.50, "2026-02": 13.00, "2026-03": 13.00, "2026-04": 16.00, "2026-05": 20.00, "2026-06": 21.00,
    "2026-07": 24.00, "2026-08": 25.00, "2026-09": 26.00, "2026-10": 27.50, "2026-11": 28.00,
}
CONTRACT_NAND = {  # 메모리카드·USB용 128Gb 16Gx8 MLC
    # 2026-02 12.67: 파이낸셜뉴스 2026-02-28(DRAMeXchange). 기사 전월비 +12.7%는 1월 9.46과 안 맞음(역산 +33.9%).
    "2021-07": 4.81, "2021-08": 4.81, "2021-09": 4.81, "2021-10": 4.81, "2021-11": 4.81, "2021-12": 4.81,
    "2022-01": 4.81, "2022-02": 4.81, "2022-03": 4.81, "2022-04": 4.81, "2022-05": 4.81, "2022-06": 4.67,
    "2022-07": 4.49, "2022-08": 4.42, "2022-09": 4.30, "2022-10": 4.14, "2022-11": 4.14, "2022-12": 4.14,
    "2023-01": 4.14, "2023-02": 4.14, "2023-03": 3.93, "2023-04": 3.82, "2023-05": 3.82, "2023-06": 3.82,
    "2023-07": 3.82, "2023-08": 3.82, "2023-09": 3.82, "2023-10": 3.88, "2023-11": 4.09, "2023-12": 4.33,
    "2024-01": 4.72, "2024-02": 4.90, "2024-03": 4.90, "2024-04": 4.90, "2024-05": 4.90, "2024-06": 4.90,
    "2024-07": 4.90, "2024-08": 4.90, "2024-09": 4.34, "2024-10": 3.08, "2024-11": 2.16, "2024-12": 2.08,
    "2025-01": 2.18, "2025-02": 2.29, "2025-03": 2.51, "2025-04": 2.79, "2025-05": 2.92, "2025-06": 3.11,
    "2025-07": 3.38, "2025-08": 3.42, "2025-09": 3.79, "2025-10": 4.35, "2025-11": 5.19, "2025-12": 5.74,
    "2026-01": 9.46, "2026-02": 12.67, "2026-03": 17.73, "2026-04": 24.16, "2026-05": 26.50, "2026-06": 28.80,
    "2026-07": 30.10, "2026-08": 30.50, "2026-09": 30.61, "2026-10": 30.61, "2026-11": 28.20,
}

# ── 스팟 시드 (TrendForce 주간 Memory Spot Price Update 실측, US$) ───────────────
SPOT_DDR4_2666 = [  # 구 기준 칩. 2024-12에 종료. 3200과 잇지 않는다.
    ["2023-05-25", 1.554], ["2023-08-02", 1.468], ["2023-08-22", 1.457], ["2023-08-30", 1.451],
    ["2023-11-29", 1.709], ["2023-12-27", 1.753], ["2024-01-31", 1.922], ["2024-03-27", 1.921],
    ["2024-04-24", 1.949], ["2024-05-08", 1.949], ["2024-06-19", 1.835], ["2024-07-10", 1.974],
    ["2024-07-17", 1.995], ["2024-07-24", 1.995], ["2024-10-30", 1.887], ["2024-11-06", 1.843],
    ["2024-11-20", 1.834], ["2024-12-06", 1.764],
]
SEED_DDR4 = [  # DDR4 1Gx8 3200MT/s (2024-12-25 보고서부터)
    ["2024-12-25", 1.466], ["2025-01-15", 1.464], ["2025-01-22", 1.461], ["2025-02-05", 1.458],
    ["2025-02-19", 1.449], ["2025-02-26", 1.447], ["2025-03-19", 1.486], ["2025-03-26", 1.561],
    ["2025-04-02", 1.646], ["2025-04-23", 1.720], ["2025-04-30", 1.804], ["2025-05-21", 2.162],
    ["2025-05-28", 2.460], ["2025-06-11", 3.314], ["2025-06-25", 5.155], ["2025-07-09", 5.003],
    ["2025-07-16", 5.023], ["2025-08-06", 5.000], ["2025-09-03", 4.896], ["2025-09-10", 5.058],
    ["2025-09-17", 5.431], ["2025-09-24", 5.947], ["2025-10-01", 6.359], ["2025-10-22", 7.931],
    ["2025-11-12", 11.857], ["2025-11-26", 14.914], ["2025-12-02", 16.514], ["2025-12-09", 17.064],
    ["2025-12-17", 19.86], ["2025-12-24", 21.75], ["2025-12-31", 23.746],
    ["2026-01-07", 25.407], ["2026-01-14", 27.857], ["2026-02-04", 30.86], ["2026-02-10", 31.10],
    ["2026-03-18", 34.10], ["2026-03-24", 34.00], ["2026-04-07", 33.56], ["2026-04-14", 33.40],
    ["2026-05-05", 32.00], ["2026-05-12", 32.30], ["2026-05-19", 32.00], ["2026-06-23", 35.90],
    ["2026-06-30", 36.00], ["2026-07-07", 37.14], ["2026-07-15", 39.80], ["2026-07-21", 41.10],
    ["2026-08-04", 42.11], ["2026-08-10", 42.50], ["2026-08-18", 42.90], ["2026-08-25", 43.64],
    ["2026-09-01", 44.55], ["2026-09-08", 45.36], ["2026-09-15", 45.54], ["2026-09-23", 45.89],
    ["2026-09-29", 46.32], ["2026-10-06", 46.32], ["2026-10-20", 46.357], ["2026-10-27", 47.04],
    ["2026-11-03", 46.82], ["2026-11-10", 44.89], ["2026-11-17", 44.25], ["2026-11-24", 43.32],
    ["2026-12-01", 42.06], ["2026-12-02", 41.57], ["2026-12-08", 40.80], ["2026-12-15", 40.14], ["2026-12-22", 38.56],
]
SEED_TLC = [  # 512Gb TLC 웨이퍼
    ["2023-05-03", 1.436], ["2023-05-25", 1.427], ["2023-08-02", 1.421], ["2023-08-16", 1.440],
    ["2023-08-23", 1.519], ["2023-10-18", 1.931], ["2023-11-15", 2.604], ["2023-12-06", 3.015],
    ["2024-01-31", 3.437], ["2024-05-08", 3.708], ["2024-06-19", 3.309], ["2024-07-10", 3.291],
    ["2024-07-17", 3.272], ["2024-10-30", 2.445], ["2024-11-20", 2.380], ["2025-01-15", 2.420],
    ["2025-01-22", 2.405], ["2025-02-05", 2.400], ["2025-02-12", 2.400], ["2025-02-26", 2.420],
    ["2025-03-19", 2.580], ["2025-03-26", 2.715], ["2025-04-02", 2.775], ["2025-07-09", 2.676],
    ["2025-07-16", 2.673], ["2025-07-30", 2.717], ["2025-09-24", 2.960], ["2025-10-01", 3.121],
    ["2025-11-12", 6.455], ["2025-12-02", 9.607], ["2025-12-09", 9.634], ["2025-12-24", 11.517],
    ["2025-12-29", 13.055],
    ["2026-01-12", 15.052], ["2026-02-09", 17.948], ["2026-03-02", 20.586], ["2026-03-16", 23.000],
    ["2026-03-23", 22.834], ["2026-03-30", 22.155], ["2026-04-06", 21.68], ["2026-04-13", 21.00],
    ["2026-05-04", 20.472], ["2026-05-11", 20.541], ["2026-05-18", 20.707], ["2026-05-25", 20.638],
    ["2026-06-01", 20.683], ["2026-06-08", 20.638], ["2026-06-22", 20.069], ["2026-06-29", 19.862],
    ["2026-07-06", 19.293], ["2026-07-20", 18.931], ["2026-08-02", 20.125], ["2026-08-09", 21.125],
    ["2026-08-17", 21.208], ["2026-08-31", 20.708], ["2026-09-07", 20.146], ["2026-09-14", 20.083],
    ["2026-09-21", 19.883], ["2026-09-28", 19.396], ["2026-10-19", 18.592], ["2026-10-26", 16.883],
    ["2026-11-02", 16.152], ["2026-11-09", 14.267], ["2026-11-16", 14.238], ["2026-11-23", 13.786],
    ["2026-11-30", 12.659], ["2026-12-07", 10.069], ["2026-12-14", 9.375], ["2026-12-21", 9.236],
]
SWITCH_DATE = "2024-12-15"  # 스팟 기준 칩 2666 -> 3200 (11/20 마지막 2666, 12/25 첫 3200)


def load_env():
    env = dict(os.environ)
    d = HERE
    for _ in range(4):
        p = os.path.join(d, ".env")
        if os.path.exists(p):
            for line in open(p, encoding="utf-8", errors="ignore"):
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        d = os.path.dirname(d)
    tok = next((env[k] for k in TOKEN_KEYS if env.get(k)), None)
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
    if i < 0 or not upd:
        return None
    seg = t[i + len(label): i + len(label) + 400]
    m = re.search(r"([\d.]+)\s*(?:▲|▼|—|-|－)?\s*([+-]?[\d.]+)\s*%", seg)
    if not m:
        return None
    return upd.group(1), float(m.group(1)), float(m.group(2))


def load_hist():
    h = {"DDR4": dict(map(tuple, SEED_DDR4)), "TLC": dict(map(tuple, SEED_TLC))}
    if os.path.exists(HIST):
        for r in csv.reader(open(HIST, encoding="utf-8")):
            if len(r) == 3 and r[0] in h:
                h[r[0]].setdefault(r[1], float(r[2]))   # 시드(검증값)가 우선
    return h


def save_hist(h):
    with open(HIST, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for k, d in h.items():
            for day in sorted(d):
                w.writerow([k, day, d[day]])


def collect(h, pages=None):
    log = []
    pages = pages or {
        "DDR4": ("https://www.trendforce.com/price/dram/dram_spot", "DDR4 8Gb (1Gx8) 3200"),
        "TLC": ("https://www.trendforce.com/price/flash/wafer_spot", "512Gb TLC"),
    }
    for k, (src, label) in pages.items():
        try:
            raw = src if src.lstrip().startswith("<") else fetch(src)
            r = parse(raw, label)
            if not r:
                log.append(f"⚠️ {k}: 가격표에서 '{label}'을 못 찾음")
                continue
            day, avg, chg = r
            new = day not in h[k]
            h[k][day] = avg
            log.append(f"{k} {day} ${avg:.3f} ({chg:+.2f}%){'' if new else ' · 이미 있음'}")
        except Exception as e:
            log.append(f"⚠️ {k}: 수집 실패 {e}")
    return log


def merge_parquet(h):
    """collect_dram.py가 쌓는 주간 DDR4 스팟(3200)을 보탠다. 계약가 parquet은 쓰지 않는다(1개월 지연)."""
    try:
        import pandas as pd
        sp = os.path.join(HERE, "dram_spot_weekly.parquet")
        if os.path.exists(sp):
            d = pd.read_parquet(sp)
            col = "DDR4 8Gb (1Gx8) 3200"
            if col in d:
                for idx, v in d[col].dropna().items():
                    h["DDR4"].setdefault(pd.Timestamp(idx).strftime("%Y-%m-%d"), float(v))
    except Exception as e:
        print("  ! parquet 병합 건너뜀:", e)


def dedupe(d, days=3):
    """며칠 간격으로 겹친 점(주간 보고서 vs 일별 가격표)은 늦은 것만 남긴다."""
    ks = sorted(d)
    keep = {}
    for i, k in enumerate(ks):
        nxt = ks[i + 1] if i + 1 < len(ks) else None
        if nxt and (datetime.date.fromisoformat(nxt) - datetime.date.fromisoformat(k)).days <= days:
            continue
        keep[k] = d[k]
    return keep


def pct(a, b):
    return (a / b - 1) * 100


def month_series(c):
    """월평균 계약가를 그 달 15일에 찍는다. None은 null(선 끊김)."""
    return [[f"{m}-15", v] for m, v in sorted(c.items())]


def last_valid(c):
    ks = [k for k in sorted(c) if c[k] is not None]
    return ks[-1], c[ks[-1]], (c[ks[-2]] if len(ks) > 1 else None)


PAGE = r"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>메모리 가격 트래커</title>
__CHARTJS__
<style>
:root{--bg:#07101e;--card:#0d1929;--line:#1a2840;--grid:#102037;--tx:#e2e8f0;--mut:#6b85a3;--dim:#46607d}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--tx);font-family:'Segoe UI',system-ui,-apple-system,sans-serif;padding:16px;max-width:960px;margin:0 auto}
h1{font-size:19px;font-weight:800;margin:2px 0 4px}
.sub{color:var(--mut);font-size:11.5px;line-height:1.55;margin-bottom:14px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px;margin-bottom:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.cl{font-size:11px;color:var(--mut);margin-bottom:3px}.cv{font-size:19px;font-weight:800}.cs{font-size:11px;color:var(--dim);margin-top:2px}
.bar{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:4px 0 10px}
.bar .lab{font-size:11px;color:var(--mut);margin-right:2px}
button{font:inherit;font-size:12px;font-weight:600;padding:5px 12px;border-radius:16px;border:1px solid #23395a;background:transparent;color:#8aa4c4;cursor:pointer}
button.on{background:#2b4a75;border-color:#3b6aa5;color:#fff}
.box{background:#060e1a;border:1px solid var(--line);border-radius:12px;padding:12px 10px 8px;margin-bottom:12px}
.bt{font-size:13px;font-weight:700;margin:0 4px 2px}.bs{font-size:11px;color:var(--mut);margin:0 4px 8px;line-height:1.5}
.ch{height:330px;position:relative}
.note{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;font-size:12px;line-height:1.7;color:#b6c4d6;margin-bottom:12px}
.note b{color:var(--tx)}
.note li{margin-left:16px}
.src{font-size:10px;color:#3b5270;line-height:1.6}
.up{color:#22c55e}.dn{color:#ef4444}
</style></head><body>
<a id="backLink" href="index.html" style="font-size:12px;color:#6cb6e8;text-decoration:none">← 코스피·코스닥 대시보드</a>
<div style="font-size:11px;color:#22c55e;font-weight:600;margin-top:6px">__STAMP__ 생성 · 스팟 최신 __LASTSPOT__ · 계약가 최신 __LASTCON__</div>
<h1>메모리 가격 — 스팟 vs 계약가 (2021~)</h1>
<div class="sub">DRAM과 NAND를 한 파일에. 점 = 발표 실측값, 같은 제품·같은 기준끼리만 선으로 이었습니다. 가격 폭이 수십 배라 기본은 로그 축입니다.</div>
<div class="cards" id="cards"></div>
<div class="bar"><span class="lab">기간</span><button data-r="1">1년</button><button data-r="3">3년</button><button data-r="0" class="on">전체</button>
<span class="lab" style="margin-left:10px">축</span><button data-s="logarithmic" class="on">로그</button><button data-s="linear">선형</button></div>
<div class="box"><div class="bt">DRAM · DDR4 8Gb</div><div class="bs">계약가 = PC DRAM DDR4 8Gb 1Gx8 월평균 고정거래가(D램익스체인지) · 스팟 = 주류 칩 DDR4 1Gx8 주간 평균(TrendForce). 2024-12 스팟 기준 칩이 2666→3200MT/s로 바뀌어 회색(2666)과 주황(3200)은 잇지 않았습니다.</div><div class="ch"><canvas id="cd"></canvas></div></div>
<div class="box"><div class="bt">NAND Flash</div><div class="bs">계약가 = 메모리카드·USB용 128Gb MLC 월평균 고정거래가(D램익스체인지) · 스팟 = 512Gb TLC 웨이퍼 주간 평균(TrendForce). 서로 다른 제품이라 두 선의 높이 차이는 '괴리'가 아닙니다. 방향만 비교하세요.</div><div class="ch"><canvas id="cn"></canvas></div></div>
<div class="note">__NOTE__</div>
<div class="note"><b>정합성 기준</b><ul>
<li>계약가 두 시리즈는 D램익스체인지가 2016-06부터 같은 제품으로 매달 집계합니다. 이 차트는 직전 사이클 정점인 2021-07부터 월별 발표값을 넣었고, 확인 못 한 달(NAND 2026-02)은 비워 뒀습니다. 일부 달은 발표된 전월비(%)로 역산했습니다.</li>
<li>DDR4 스팟 기준 칩 교체(2024-12): 같은 달 2666 $1.76 vs 3200 $1.47로 약 17% 차이 — 이어 붙이면 가짜 급락이 생깁니다.</li>
<li>512Gb TLC 웨이퍼 스팟은 2023-05부터 같은 품목으로 확인됩니다. 2025-08~10월 등 일부 구간은 주간 값이 듬성듬성해 선이 직선으로 이어집니다.</li>
</ul></div>
<div class="src">출처: TrendForce 주간 Memory Spot Price Update · DRAMeXchange 월간 고정거래가(국내 언론 보도) · TrendForce 일별·주간 가격표. 계약가 표는 memory_price_bot.py의 CONTRACT_DRAM/CONTRACT_NAND, 스팟은 SEED_*와 memory_price_history.csv.</div>
<script>
const D=__DATA__;
const ts=s=>new Date(s+'T00:00:00').getTime();
const fmt=t=>{const d=new Date(t);return d.getFullYear()+'.'+String(d.getMonth()+1).padStart(2,'0')+'.'+String(d.getDate()).padStart(2,'0')};
const pts=a=>a.map(p=>({x:ts(p[0]),y:p[1]}));
const card=(l,v,s,c)=>`<div class="card"><div class="cl">${l}</div><div class="cv" style="color:${c}">${v}</div><div class="cs">${s}</div></div>`;
const chg=(a,b)=>{if(b==null)return '';const p=(a/b-1)*100;return `<span class="${p>0?'up':p<0?'dn':''}">${p>0?'▲':p<0?'▼':'→'} ${p>=0?'+':''}${p.toFixed(2)}%</span>`};
const S=D.summary;
document.getElementById('cards').innerHTML=
 card(`DDR4 1Gx8 스팟 (${S.ds_d})`,`$${S.ds.toFixed(2)}`,`${chg(S.ds,S.ds_p)} 직전 대비 · 계약가의 ${(S.ds/S.dc).toFixed(2)}배`,'#f97316')+
 card(`DDR4 8Gb 계약가 (${S.dc_m})`,`$${S.dc.toFixed(2)}`,`${chg(S.dc,S.dc_p)} 전월 대비`,'#60a5fa')+
 card(`512Gb TLC 웨이퍼 스팟 (${S.ns_d})`,`$${S.ns.toFixed(3)}`,`${chg(S.ns,S.ns_p)} 직전 대비 · 고점 $${S.ns_pk.toFixed(2)} 대비 ${((S.ns/S.ns_pk-1)*100).toFixed(0)}%`,'#10b981')+
 card(`128Gb MLC 계약가 (${S.nc_m})`,`$${S.nc.toFixed(2)}`,`${chg(S.nc,S.nc_p)} 전월 대비`,'#fbbf24');
const sw=ts(D.switch);
const marker={id:'mk',afterDraw(c){if(c.canvas.id!=='cd')return;const{ctx:x,chartArea:a,scales:{x:sx}}=c;const p=sx.getPixelForValue(sw);if(p<a.left||p>a.right)return;x.save();x.setLineDash([3,3]);x.strokeStyle='#3a5578';x.beginPath();x.moveTo(p,a.top);x.lineTo(p,a.bottom);x.stroke();x.setLineDash([]);x.fillStyle='#7f9bbd';x.font='10px Segoe UI';x.textAlign='left';x.fillText('스팟 기준칩 2666→3200',p+4,a.top+12);x.restore();}};
const base=(t)=>({responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:'nearest',intersect:false,axis:'x'},
 plugins:{legend:{labels:{color:'#a8bbd2',font:{size:11},boxWidth:14,usePointStyle:true}},tooltip:{callbacks:{title:i=>fmt(i[0].parsed.x),label:i=>` ${i.dataset.label}: $${i.parsed.y<10?i.parsed.y.toFixed(3):i.parsed.y.toFixed(2)}`}}},
 scales:{x:{type:'linear',grid:{color:'#102037'},ticks:{color:'#6b85a3',font:{size:10},maxRotation:0,autoSkip:true,maxTicksLimit:9,callback:v=>{const d=new Date(v);return d.getFullYear()%100+'.'+String(d.getMonth()+1).padStart(2,'0')}}},
 y:{type:'logarithmic',grid:{color:'#102037'},ticks:{color:'#6b85a3',font:{size:10},callback:v=>{const n=+v;if(![1,2,3,5,10,20,30,50,100].includes(+n.toPrecision(2)))return '';return '$'+n}}}}});
const line=(l,d,c,o={})=>Object.assign({label:l,data:pts(d),borderColor:c,backgroundColor:c,borderWidth:2,pointRadius:1.8,pointHoverRadius:5,tension:0,spanGaps:false},o);
const cd=new Chart(document.getElementById('cd'),{type:'line',data:{datasets:[
 line('DDR4 8Gb 계약가(월)',D.dram_c,'#60a5fa',{borderWidth:2.4,pointRadius:2.2,pointStyle:'rectRot'}),
 line('DDR4 1Gx8 3200 스팟(주)',D.dram_s,'#f97316'),
 line('DDR4 1Gx8 2666 스팟(주, 구 기준)',D.dram_s_old,'#8b9bb0',{borderDash:[5,4]})]},options:base(),plugins:[marker]});
const cn=new Chart(document.getElementById('cn'),{type:'line',data:{datasets:[
 line('128Gb MLC 계약가(월)',D.nand_c,'#fbbf24',{borderWidth:2.4,pointRadius:2.2,pointStyle:'rectRot'}),
 line('512Gb TLC 웨이퍼 스팟(주)',D.nand_s,'#10b981')]},options:base()});
const now=ts(D.today),start=ts('2021-07-01');
function apply(){const r=+document.querySelector('[data-r].on').dataset.r,sc=document.querySelector('[data-s].on').dataset.s;
 const mn=r?now-r*365.25*864e5:start;
 for(const c of [cd,cn]){c.options.scales.x.min=mn;c.options.scales.x.max=now+10*864e5;c.options.scales.y.type=sc;
  const vis=c.data.datasets.flatMap(d=>d.data).filter(p=>p.x>=mn&&p.y!=null).map(p=>p.y);
  if(sc==='linear'){c.options.scales.y.min=0;c.options.scales.y.max=undefined;c.options.scales.y.ticks.callback=v=>'$'+v}
  else{c.options.scales.y.min=Math.min(...vis)*0.85;c.options.scales.y.max=Math.max(...vis)*1.15;c.options.scales.y.ticks.callback=v=>{const n=+(+v).toPrecision(3);return [1,1.5,2,3,5,10,20,30,50,100].includes(n)?'$'+n:''}}
  c.update();}}
document.querySelectorAll('[data-r],[data-s]').forEach(b=>b.onclick=()=>{const g=b.dataset.r!==undefined?'[data-r]':'[data-s]';document.querySelectorAll(g).forEach(x=>x.classList.remove('on'));b.classList.add('on');apply()});
apply();
if(location.pathname.split('/').pop()==='memory_dashboard.html')document.getElementById('backLink').href='dashboard.html';
</script></body></html>"""


def build(h, inline_lib=None, out=None):
    today = datetime.date.today()
    D = sorted(h["DDR4"].items())
    T = sorted(h["TLC"].items())
    (dl, dv), dp = D[-1], D[-2][1]
    (tl, tv), tp = T[-1], T[-2][1]
    tpk = max(v for _, v in T)
    dcm, dc, dcp = last_valid(CONTRACT_DRAM)
    ncm, nc, ncp = last_valid(CONTRACT_NAND)
    d4w = next((v for k, v in reversed(D) if (datetime.date.fromisoformat(dl) - datetime.date.fromisoformat(k)).days >= 28), D[0][1])
    t4w = next((v for k, v in reversed(T) if (datetime.date.fromisoformat(tl) - datetime.date.fromisoformat(k)).days >= 28), T[0][1])
    data = {
        "today": today.isoformat(), "switch": SWITCH_DATE,
        "dram_c": month_series(CONTRACT_DRAM), "nand_c": month_series(CONTRACT_NAND),
        "dram_s": [[k, v] for k, v in D], "dram_s_old": SPOT_DDR4_2666, "nand_s": [[k, v] for k, v in T],
        "summary": {"ds": dv, "ds_p": dp, "ds_d": dl[2:].replace("-", "."), "dc": dc, "dc_p": dcp, "dc_m": dcm.replace("-", "."),
                    "ns": tv, "ns_p": tp, "ns_d": tl[2:].replace("-", "."), "ns_pk": tpk, "nc": nc, "nc_p": ncp, "nc_m": ncm.replace("-", ".")},
    }
    note = (f"<b>이번 주:</b> DDR4 1Gx8 스팟 ${dv:.2f} (4주 전 대비 {pct(dv, d4w):+.1f}%), 512Gb TLC 웨이퍼 ${tv:.3f} (4주 전 대비 {pct(tv, t4w):+.1f}%)."
            f"<br><b>계약가:</b> DDR4 8Gb {dcm} ${dc:.2f} (전월 {pct(dc, dcp):+.1f}%), 128Gb MLC {ncm} ${nc:.2f} (전월 {pct(nc, ncp):+.1f}%)."
            f" 스팟이 계약가의 {dv / dc:.2f}배 — 이 배율이 1에 가까워질수록 계약가 인상 여력이 줄어듭니다.")
    lib = f"<script>{inline_lib}</script>" if inline_lib else '<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>'
    page = (PAGE.replace("__CHARTJS__", lib).replace("__DATA__", json.dumps(data, ensure_ascii=False))
            .replace("__STAMP__", today.strftime("%Y.%m.%d")).replace("__LASTSPOT__", f"{dl[5:].replace('-', '/')}·{tl[5:].replace('-', '/')}")
            .replace("__LASTCON__", f"{dcm}").replace("__NOTE__", note))
    fp = out or os.path.join(OUT, f"mem_memory_{today:%m%d}.html")
    os.makedirs(os.path.dirname(os.path.abspath(fp)), exist_ok=True)
    open(fp, "w", encoding="utf-8").write(page)
    if not out:  # 로컬: 대시보드 상단 버튼이 여는 고정 이름
        open(os.path.join(OUT, "memory_dashboard.html"), "w", encoding="utf-8").write(page)
    summary = (f"📊 메모리 가격 주간 업데이트 ({today:%Y.%m.%d})\n\n"
               f"DRAM DDR4 1Gx8 스팟 ({dl[5:]}): ${dv:.2f} ({pct(dv, dp):+.2f}%, 4주 {pct(dv, d4w):+.1f}%)\n"
               f" · DDR4 8Gb 계약가 {dcm}: ${dc:.2f} ({pct(dc, dcp):+.1f}%) · 스팟/계약 {dv / dc:.2f}배\n\n"
               f"NAND 512Gb TLC 웨이퍼 ({tl[5:]}): ${tv:.3f} ({pct(tv, tp):+.2f}%, 4주 {pct(tv, t4w):+.1f}%)\n"
               f" · 128Gb MLC 계약가 {ncm}: ${nc:.2f} ({pct(nc, ncp):+.1f}%)\n\n"
               f"첨부 HTML 하나에 DRAM·NAND 차트(2021~)가 들어 있어요.")
    return fp, summary


def tg(token, method, fields, file_path=None):
    url = f"https://api.telegram.org/bot{token}/{method}"
    if not file_path:
        data = urllib.parse.urlencode(fields).encode()
        return json.loads(urllib.request.urlopen(url, data=data, timeout=60).read())
    b = uuid.uuid4().hex
    body = b""
    for k, v in fields.items():
        body += f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    body += (f"--{b}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{os.path.basename(file_path)}\"\r\n"
             f"Content-Type: text/html\r\n\r\n").encode() + open(file_path, "rb").read() + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    return json.loads(urllib.request.urlopen(req, timeout=120).read())


def main():
    dry = "--dry" in sys.argv
    if "--page" in sys.argv:  # 클라우드: 수집·발송 없이 저장된 이력으로 페이지만
        h = load_hist()
        merge_parquet(h)
        h = {k: dedupe(v) for k, v in h.items()}
        fp, _ = build(h, out=sys.argv[sys.argv.index("--page") + 1])
        print("페이지:", fp)
        return
    h = load_hist()
    log = collect(h)
    save_hist(h)
    merge_parquet(h)
    h = {k: dedupe(v) for k, v in h.items()}
    fp, summary = build(h)
    print("\n".join(log))
    print(summary)
    print("파일:", fp)
    if dry:
        return
    tok, chat = load_env()
    if not tok or not chat:
        print("  ! .env에서 텔레그램 토큰/챗ID를 못 찾음 - 발송 건너뜀. 후보:", TOKEN_KEYS, CHAT_KEYS)
        return
    warn = [l for l in log if l.startswith("⚠️")]
    tg(tok, "sendMessage", {"chat_id": chat, "text": summary + ("\n\n" + "\n".join(warn) if warn else "")})
    tg(tok, "sendDocument", {"chat_id": chat, "caption": "DRAM·NAND 스팟/계약가 차트"}, fp)
    print("✅ 텔레그램 전송 완료")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        pass
    except Exception as e:
        print("  ! memory_price_bot 실패(무시하고 계속):", e)
    sys.exit(0)
