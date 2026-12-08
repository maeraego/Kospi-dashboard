# -*- coding: utf-8 -*-
"""
report_openrouter.py  -  OpenRouter 회사별 토큰 차트 3장 + 숫자를 텔레그램으로

collect_openrouter.py 가 쌓은 스냅샷으로 차트를 3개 파일로 따로 그리고,
텔레그램 앨범(sendMediaGroup)으로 한 번에 보낸다.

  1 or_1_company.png   회사별 토큰 (상위 12) + 조단위 숫자 + 점유율
  2 or_2_camp.png      진영별 점유율 (중국/아시아 · 미국 · 기타)
  3 or_3_trend.png     총 토큰 추이 (실측 스냅샷만, 각 점 = 최근 30일 합계)

사용법:
  python report_openrouter.py          # 차트 3장 + 텔레그램 발송
  python report_openrouter.py --dry    # png 만 생성
"""
import os, sys, json, datetime
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager

os.environ.setdefault('PYTHONIOENCODING', 'utf-8')
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'openrouter_monthly.parquet')
DRY = '--dry' in sys.argv

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(HERE, '.env'))
except ImportError:
    pass

for cand in ('Malgun Gothic', 'NanumGothic', 'Batang', 'Gulim'):
    if any(f.name == cand for f in font_manager.fontManager.ttflist):
        plt.rcParams['font.family'] = cand
        break
plt.rcParams['axes.unicode_minus'] = False

BG, FG, GRID = '#0f1115', '#e6e6e6', '#2a2f3a'
CN, US, ETC = '#e5484d', '#5b8def', '#8b5cf6'
CMAP = {'중국/아시아': CN, '미국': US, '기타': ETC}

CN_CO = {'deepseek', 'xiaomi', 'tencent', 'z-ai', 'minimax', 'moonshotai',
         'qwen', 'alibaba', 'stepfun', 'baidu', 'bytedance', '01-ai',
         'thudm', 'inclusionai', 'bytedance-research', 'zhipu'}
US_CO = {'anthropic', 'openai', 'google', 'nvidia', 'meta-llama', 'xai',
         'microsoft', 'amazon', 'cohere', 'perplexity', 'inflection',
         'liquid', 'ai21', 'sao10k'}

def camp(c):
    if c in CN_CO:
        return '중국/아시아'
    if c in US_CO:
        return '미국'
    return '기타'


def _fig(title, sub):
    fig, ax = plt.subplots(figsize=(9, 5.2), facecolor=BG)
    ax.set_facecolor(BG)
    fig.suptitle(title, color=FG, fontsize=14, x=.02, ha='left', weight='bold')
    ax.set_title(sub, color='#9aa4b2', fontsize=9.5, pad=8, loc='left')
    ax.tick_params(colors='#9aa4b2', labelsize=8.5)
    ax.grid(True, color=GRID, lw=.6, alpha=.7)
    for s in ax.spines.values():
        s.set_color(GRID)
    return fig, ax


def _save(fig, name):
    p = os.path.join(HERE, name)
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    fig.text(.02, .02, f'출처: OpenRouter rankings API   {stamp}',
             color='#6b7280', fontsize=7.5)
    fig.tight_layout(rect=[0, .04, 1, .94])
    fig.savefig(p, dpi=130, facecolor=BG)
    plt.close(fig)
    return p


def build():
    if not os.path.exists(SRC):
        print('  ! openrouter_monthly.parquet 없음 - collect_openrouter.py 먼저')
        return []
    df = pd.read_parquet(SRC)
    snaps = sorted(df['snapshot'].unique())
    asof = pd.Timestamp(snaps[-1]).strftime('%Y-%m-%d')
    cur = df[df['snapshot'] == snaps[-1]].sort_values('tokens', ascending=False).copy()
    total = cur['tokens'].sum()
    cur['진영'] = cur['company'].map(camp)
    grp = cur.groupby('진영')['tokens'].sum().sort_values(ascending=False)
    out = []

    # 1 - 회사별
    fig, ax = _fig('OpenRouter 회사별 토큰',
                   f'최근 1개월 누적 · {asof} 기준 · 전체 {total/1e12:,.1f}조')
    top = cur.head(12).iloc[::-1]
    ax.barh(top['company'], top['tokens'] / 1e12, height=.68,
            color=[CMAP[camp(c)] for c in top['company']])
    for i, (_, r) in enumerate(top.iterrows()):
        ax.annotate(f'{r["tokens"]/1e12:,.1f}조  ({r["tokens"]/total*100:.1f}%)',
                    (r['tokens'] / 1e12, i), color=FG, fontsize=8.5,
                    va='center', xytext=(5, 0), textcoords='offset points')
    ax.set_xlim(0, top['tokens'].max() / 1e12 * 1.32)
    ax.set_xlabel('조 토큰', color='#9aa4b2', fontsize=8)
    cap = [f'① 회사별 토큰 ({asof} 기준, 최근 1개월)',
           f'   전체 {total/1e12:,.1f}조 · {len(cur)}개 회사']
    for _, r in cur.head(8).iterrows():
        cap.append(f'   {r["company"]:13s} {r["tokens"]/1e12:6.1f}조 '
                   f'{r["tokens"]/total*100:5.1f}%')
    out.append((_save(fig, 'or_1_company.png'), '\n'.join(cap)))

    # 2 - 진영별
    fig, ax = _fig('진영별 점유율', f'{asof} 기준 · 토큰 기준')
    left = 0
    for name, v in grp.items():
        pct = v / total * 100
        ax.barh([0], [pct], left=left, color=CMAP.get(name, ETC), height=.45)
        if pct > 6:
            ax.annotate(f'{name}\n{pct:.1f}%', (left + pct / 2, 0),
                        color='#0f1115', fontsize=11, weight='bold',
                        ha='center', va='center')
        left += pct
    ax.set_xlim(0, 100)
    ax.set_ylim(-.5, .5)
    ax.set_yticks([])
    ax.set_xlabel('%', color='#9aa4b2', fontsize=8)
    cap = ['② 진영별 점유율']
    for name, v in grp.items():
        n = (cur['진영'] == name).sum()
        cap.append(f'   {name} {v/total*100:.1f}%  ({v/1e12:,.1f}조 · {n}개사)')
    out.append((_save(fig, 'or_2_camp.png'), '\n'.join(cap)))

    # 3 - 총 토큰 추이 (실측 스냅샷만)
    # 각 점은 '수집일 기준 최근 30일 합계'다. 달력 월 값이 아니고, 매주 찍어
    # 창이 겹친다. 예전엔 뉴스 기반 과거 추정치(2025-07 22조 ~ 2026-07 140조)를
    # 앞에 붙여 '16개월 40배 · CAGR +1,487%'를 냈는데, 추정치가 실측(2026-08 260조)과
    # 척도부터 안 맞아 배수가 부풀려졌다. 그래서 실측 구간만으로 계산한다.
    m_tot = df.groupby('snapshot')['tokens'].sum() / 1e12
    m_tot.index = pd.to_datetime(m_tot.index)
    t2 = df.copy()
    t2['진영'] = t2['company'].map(camp)
    m_cn = (t2[t2['진영'] == '중국/아시아'].groupby('snapshot')['tokens'].sum()
            / 1e12)
    m_cn.index = pd.to_datetime(m_cn.index)
    m_cn = m_cn.reindex(m_tot.index).fillna(0)

    fig, ax = _fig('OpenRouter 총 토큰 추이 (실측)',
                   f'각 점 = 수집일 기준 최근 30일 합계 · {len(m_tot)}회 수집')
    ax.plot(m_tot.index, m_tot.values, lw=2.4, color=FG, marker='o', ms=5,
            label='전체', zorder=5)
    ax.plot(m_cn.index, m_cn.values, lw=2.4, color=CN, marker='o', ms=5,
            label='중국/아시아', zorder=5)
    ax.annotate(f'{m_tot.iloc[-1]:,.0f}조', (m_tot.index[-1], m_tot.iloc[-1]),
                color=FG, fontsize=13, weight='bold', xytext=(-6, 10),
                textcoords='offset points', ha='right')
    ax.annotate(f'{m_cn.iloc[-1]:,.0f}조', (m_cn.index[-1], m_cn.iloc[-1]),
                color=CN, fontsize=10, weight='bold', xytext=(-6, 10),
                textcoords='offset points', ha='right')

    days = (m_tot.index[-1] - m_tot.index[0]).days
    growth = m_tot.iloc[-1] / m_tot.iloc[0]
    # 4개월 남짓을 연율로 늘리면 숫자가 과장되므로 30일 환산 상승률로만 보인다
    per30 = (growth ** (30 / days) - 1) * 100 if days else float('nan')
    box = (f'{m_tot.index[0]:%Y-%m-%d} → {m_tot.index[-1]:%Y-%m-%d} ({days}일)\n'
           f'{m_tot.iloc[0]:,.0f}조 → {m_tot.iloc[-1]:,.0f}조  ({growth:.2f}배)\n'
           f'30일 환산 상승률  {per30:+.1f}%')
    ax.text(.02, .97, box, transform=ax.transAxes, color=FG, fontsize=8.5,
            va='top', ha='left', linespacing=1.5,
            bbox=dict(boxstyle='round,pad=0.5', fc='#161a22', ec=GRID))

    ax.set_ylim(0, m_tot.max() * 1.15)
    ax.set_ylabel('조 토큰 / 최근 30일', color='#9aa4b2', fontsize=8)
    lg = ax.legend(loc='lower right', fontsize=8, facecolor=BG, edgecolor=GRID)
    for t in lg.get_texts():
        t.set_color(FG)
    cn_sh = m_cn.iloc[-1] / m_tot.iloc[-1] * 100
    cn_sh0 = m_cn.iloc[0] / m_tot.iloc[0] * 100
    cap = ['③ 총 토큰 추이 (실측, 최근 30일 합계)',
           f'   {asof}  {m_tot.iloc[-1]:,.0f}조 '
           f'(중국/아시아 {m_cn.iloc[-1]:,.0f}조 · {cn_sh:.0f}%)',
           f'   {m_tot.index[0]:%Y-%m-%d} 이후 {days}일 {growth:.2f}배 '
           f'· 30일 환산 {per30:+.1f}%',
           f'   중국/아시아 점유율 {cn_sh0:.0f}% → {cn_sh:.0f}%']
    if len(snaps) >= 2:
        pt = df[df['snapshot'] == snaps[-2]]['tokens'].sum()
        cap.append(f'   직전 수집 대비 {(total/pt-1)*100:+.1f}%')
    out.append((_save(fig, 'or_3_trend.png'), '\n'.join(cap)))
    return out


def send(items):
    import requests
    token = os.environ.get('TELEGRAM_TOKEN')
    chat = os.environ.get('MY_TELEGRAM_ID')
    if not token or not chat:
        print('  ! TELEGRAM_TOKEN / MY_TELEGRAM_ID 없음 - 발송 건너뜀')
        return
    media, files, handles = [], {}, []
    try:
        for i, (png, cap) in enumerate(items):
            key = f'f{i}'
            media.append({'type': 'photo', 'media': f'attach://{key}',
                          'caption': cap[:1024]})
            fh = open(png, 'rb')
            handles.append(fh)
            files[key] = fh
        r = requests.post(f'https://api.telegram.org/bot{token}/sendMediaGroup',
                          data={'chat_id': chat,
                                'media': json.dumps(media, ensure_ascii=False)},
                          files=files, timeout=90)
        r.raise_for_status()
    finally:
        for fh in handles:
            fh.close()
    print(f'  텔레그램 앨범 발송 완료 ({len(items)}장)')


if __name__ == '__main__':
    try:
        items = build()
        for png, cap in items:
            print(f'  {os.path.basename(png)}')
            print('    ' + cap.replace('\n', '\n    '))
        if items:
            if DRY:
                print('  (--dry: 발송 안 함)')
            else:
                send(items)
    except Exception as e:
        print(f'  ! 리포트 실패: {type(e).__name__}: {e}')
    sys.exit(0)
