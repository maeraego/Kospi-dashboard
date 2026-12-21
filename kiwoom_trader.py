# -*- coding: utf-8 -*-
"""
kiwoom_trader.py  —  섹터 ETF 모멘텀 6·3·3 + 코스피 MA40 현금 필터 자동매매 (키움 REST API)

  전략 (momentum_dashboard 의 '6·3·3 + MA40 롱/현금' 과 같은 규칙):
    · 매월 말, 최근 6개월 수익 상위 3개 섹터 ETF로 새 묶음을 만들고 3개월 보유.
      살아 있는 묶음 3개를 겹쳐 들고 있으므로 종목당 비중 1/9 단위 (같은 ETF가 겹치면 2/9, 3/9).
    · 코스피 종가 > 40일 이동평균이면 위 바스켓 보유, 아래면 전부 현금(또는 CASH_ETF).
    · 15:15 장중에 '지금 가격'으로 신호를 판단해 정규장에서 바로 체결시킨다.
      매도 = 시장가, 매수 = 현재가 +0.5% 지정가(시장가처럼 즉시 체결, 상한가 증거금 회피).
      (예전엔 15:40~16:00 시간외 종가로 냈는데, 소형 섹터 ETF는 시간외에 LP 호가가 없어
       2026-12-10 매수 3건이 통째로 미체결됐다. KOFR 매도만 체결.)
    · 15:15 가격과 실제 종가로 판단이 갈리는 날(40일선 바로 옆)을 위해 두 번 더 돈다:
        15:45 --verify : 실제 종가로 다시 판단. 15:15 판단과 다르면 기록하고 알림 (주문 없음)
        09:05 --fix    : 전날 기록이 있을 때만, 전날 종가 판단대로 장 초반에 다시 맞춤
      --auto 는 시각으로 셋 중 하나를 고른다 (09:00~10:30 fix · 15:00~15:29 trade · 15:31~ verify).

  실행 (집 PC, 평일 09:05·15:15·15:45 스케줄 — kiwoom_trade.bat 가 --live --auto 로 부름):
    python kiwoom_trader.py            계획만 출력 (주문 안 냄, 키움 잔고는 읽음)
    python kiwoom_trader.py --check    키움 접속·잔고·예수금 원본 응답 출력 (읽기 전용)
    python kiwoom_trader.py --live     실제 주문 (.env 의 KIWOOM_LIVE=1 도 있어야 함)
    python kiwoom_trader.py --sim      키움 없이 가상 계좌(kiwoom_sim.json)로 체결 흉내 (테스트용)

  .env (저장소가 public 이라 절대 커밋 금지 — .gitignore 에 있음):
    KIWOOM_APPKEY=...         키움 REST API 앱키
    KIWOOM_SECRETKEY=...      시크릿키
    KIWOOM_ACCOUNT=...        계좌번호 (로그 표시용, 끝 4자리만 찍는다)
    KIWOOM_MOCK=0             1 이면 모의투자 서버
    KIWOOM_LIVE=1             --live 와 함께 있어야 실제 주문이 나간다 (이중 안전장치)
    KIWOOM_MAX_KRW=           비우면 '예수금+전략 보유분 전부', 숫자면 그 금액까지만 운용
    CASH_ETF=                 현금 구간에 살 ETF 코드 (예: CD금리 ETF). 비우면 예수금으로 둔다
    TELEGRAM_TOKEN / MY_TELEGRAM_ID   결과 알림 (notify_regime.py 와 공유)

  안전장치:
    · 전략 유니버스(etf_meta.csv) + CASH_ETF 외의 종목은 절대 건드리지 않는다.
    · 오늘 코스피 일봉이 없으면(휴장·데이터 지연) 아무것도 안 한다.
    · 지난달 말 가격이 없으면(데이터 낡음) 아무것도 안 한다.
    · 주문 1건이 운용금액의 45%를 넘으면 전체 중단.
    · 저장소 폴더에 STOP 파일이 있으면 아무것도 안 한다 (긴급 정지).
    · 매번 실제 잔고에서 목표를 다시 계산한다 → 어제 미체결분은 오늘 자동으로 다시 맞춰진다.
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
import time

import numpy as np
import pandas as pd

import momentum_etf as m

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, 'trade_log')
SIM_PATH = os.path.join(HERE, 'kiwoom_sim.json')
STOP_PATH = os.path.join(HERE, 'STOP')

L, H, N = 6, 3, 3          # 순위 6개월 · 보유 3개월 · 상위 3개
MA_N = 40
MIN_TRADE_FRAC = 0.02      # 목표와의 차이가 운용금액의 2% 미만이면 주문 생략 (잔주문 방지)
MAX_ORDER_FRAC = 0.45      # 1건이 운용금액의 45% 초과면 이상으로 보고 중단 (CASH_ETF 는 예외 — 원래 100%)
CASH_W = 0.995             # CASH_ETF 목표 비중. 수수료 몫을 남긴다
FEE_BUF = 1.002            # 매수 1건에 필요한 돈 = 금액 × 이 값
TRADE_WIN = (dt.time(15, 0), dt.time(15, 29))   # 장중 판단·주문 창 (15:20~15:30 은 종가 동시호가로 들어간다)
FIX_WIN = (dt.time(9, 0), dt.time(10, 30))      # 전날 판단 바로잡기 창
VERIFY_FROM = dt.time(15, 31)                    # 이 시각 이후 = 종가 확정 → 검증
BUY_SLIP = 0.005           # 매수 지정가 = 현재가 × (1+이 값), 호가단위 올림 → 즉시 체결
STATE_PATH = os.path.join(LOG_DIR, 'state.json')

# ── 키움 REST API 명세 (★ --check 로 실제 응답을 보고 확인할 것) ───────────────────
# 2026-12-07 실서버 --check 로 토큰·예수금(kt00001)·잔고(kt00018) 응답 필드 일치 확인.
# 보유 종목 행과 주문(kt10000/kt10001)은 공식 스펙으로만 대조했다 (당시 보유 0, 주문 미실행).
API = {
    'host_real': 'https://api.kiwoom.com',
    'host_mock': 'https://mockapi.kiwoom.com',
    'token': '/oauth2/token',
    'acnt': '/api/dostk/acnt',
    'ordr': '/api/dostk/ordr',
    'id_balance': 'kt00018',      # 계좌평가잔고내역요청
    'id_deposit': 'kt00001',      # 예수금상세현황요청
    'id_buy': 'kt10000',          # 주식 매수주문
    'id_sell': 'kt10001',         # 주식 매도주문
    'trde_tp_market': '3',        # 시장가 (매도에 사용)
    'trde_tp_limit': '0',         # 보통(지정가) (매수에 사용 — 시장가 매수는 상한가로 증거금을 잡는다)
}


def etf_tick(px):
    """ETF 호가단위: 2,000원 미만 1원, 이상 5원."""
    return 1 if px < 2000 else 5


def buy_limit(px):
    t = etf_tick(px)
    return int(math.ceil(px * (1 + BUY_SLIP) / t) * t)


def load_state():
    try:
        return json.load(open(STATE_PATH, encoding='utf-8'))
    except Exception:
        return {}


def save_state(st):
    os.makedirs(LOG_DIR, exist_ok=True)
    json.dump(st, open(STATE_PATH, 'w', encoding='utf-8'), ensure_ascii=False)


def kst_now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=9)


def load_env():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(HERE, '.env'))
    except Exception:
        pass
    g = lambda k, d='': (os.environ.get(k) or d).strip()
    return {k: g(k) for k in ['KIWOOM_APPKEY', 'KIWOOM_SECRETKEY', 'KIWOOM_ACCOUNT', 'KIWOOM_MOCK',
                              'KIWOOM_LIVE', 'KIWOOM_MAX_KRW', 'CASH_ETF', 'TELEGRAM_TOKEN', 'MY_TELEGRAM_ID']}


# ───────────────────────────── 데이터 ─────────────────────────────
def kospi_daily(s, days=120):
    """네이버 코스피 일봉 (종가). 장 마감 후 그날 종가까지 들어온다."""
    import ast
    end = kst_now().strftime('%Y%m%d')
    start = (kst_now() - dt.timedelta(days=days)).strftime('%Y%m%d')
    url = ('https://api.finance.naver.com/siseJson.naver'
           f'?symbol=KOSPI&requestType=1&startTime={start}&endTime={end}&timeframe=day')
    r = s.get(url, timeout=20)
    r.raise_for_status()
    rows = ast.literal_eval(r.text.strip())
    df = pd.DataFrame(rows[1:], columns=[c.strip() for c in rows[0]])
    return pd.Series(df['종가'].astype(float).values, pd.to_datetime(df['날짜'].astype(str))).sort_index()


def refresh_etf_prices(s, codes):
    """유니버스 ETF 최근 2년 일봉을 받아 etf_daily.parquet 에 병합."""
    start = (kst_now() - dt.timedelta(days=760)).strftime('%Y%m%d')
    new = {}
    for c in codes:
        px = m.fetch_daily(s, c, start=start)
        if px is not None and len(px):
            new[c] = px
        time.sleep(0.12)
    old = pd.read_parquet(m.ETF_PATH) if os.path.exists(m.ETF_PATH) else pd.DataFrame()
    df = pd.DataFrame(new).combine_first(old).sort_index()
    df.to_parquet(m.ETF_PATH)
    return df, sorted(set(codes) - set(new))


def universe():
    meta = pd.read_csv(m.META_PATH, dtype={'code': str}, parse_dates=['listed'])
    meta = meta.dropna(subset=['listed']).sort_values('listed')
    u = meta.drop_duplicates('group', keep='first').set_index('code')
    return u, (u['group'] + ' (' + u['name'] + ')').to_dict()


def target_weights(daily, codes, today):
    """이번 달 보유할 비중. 순위는 '지난달까지 끝난 달'의 월말가로만 매긴다."""
    px = daily[codes].where(daily[codes] > 0)
    mpx = px.resample('ME').last()
    this_m = pd.Timestamp(today) + pd.offsets.MonthEnd(0)
    mpx = mpx[mpx.index < this_m]
    for c in mpx:                                     # momentum_etf.load() 와 같은 규칙
        fv = mpx[c].first_valid_index()
        if fv is not None:
            mpx.loc[fv, c] = np.nan
    prev_m = this_m - pd.offsets.MonthEnd(1)
    if mpx.index[-1] != prev_m or mpx.loc[prev_m].notna().sum() < m.MIN_UNIVERSE:
        raise RuntimeError(f'지난달({prev_m:%Y-%m}) 말 가격이 부족함 — 데이터가 낡았을 수 있음')
    _, _, picks = m.run_one(mpx, L, H, N)
    ends = [t for t in sorted(picks) if t <= prev_m][-H:]
    if len(ends) < H or ends[-1] != prev_m:
        raise RuntimeError('최근 3개 월말 묶음을 만들 수 없음')
    w = {}
    for t in ends:
        for c in picks[t]:
            w[c] = w.get(c, 0) + 1.0 / (H * N)
    return w, {f'{t:%Y-%m}': picks[t] for t in ends}


# ───────────────────────────── 브로커 ─────────────────────────────
class Kiwoom:
    def __init__(self, env):
        import requests
        self.r = requests.Session()
        self.env = env
        self.host = API['host_mock'] if env['KIWOOM_MOCK'] == '1' else API['host_real']
        self.tok = None
        self.last = {}             # api-id 별 마지막 호출 시각 (유량 제한)

    def _token(self):
        if self.tok:
            return self.tok
        res = self.r.post(self.host + API['token'], timeout=20, json={
            'grant_type': 'client_credentials', 'appkey': self.env['KIWOOM_APPKEY'],
            'secretkey': self.env['KIWOOM_SECRETKEY']})
        j = res.json()
        self.tok = j.get('token') or j.get('access_token')
        if not self.tok:
            raise RuntimeError(f'토큰 발급 실패: {j.get("return_msg") or list(j)}')
        return self.tok

    def call(self, path, api_id, body, cont=None):
        h = {'Content-Type': 'application/json;charset=UTF-8', 'authorization': 'Bearer ' + self._token(),
             'api-id': api_id}
        if cont:
            h.update({'cont-yn': 'Y', 'next-key': cont})
        # 키움은 API ID 별 유량이 초당 1건이다(2026-12-07 실측, 오류 1700). 간격을 두고,
        # 유량 초과일 때만 재시도한다 — 접수 전에 거절된 것이라 주문도 중복되지 않는다.
        # 타임아웃 등 다른 오류는 주문이 접수됐을 수 있으므로 재시도하지 않는다.
        for i in range(4):
            wait = self.last.get(api_id, 0) + 1.1 * (i + 1) - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            res = self.r.post(self.host + path, headers=h, json=body, timeout=20)
            self.last[api_id] = time.monotonic()
            j = res.json()
            if '[1700:' not in str(j.get('return_msg', '')):
                break
        if str(j.get('return_code', '0')) not in ('0', ''):
            raise RuntimeError(f'{api_id} 오류: {j.get("return_msg")}')
        return j, res.headers

    def holdings(self):
        """{종목코드6자리: (수량, 현재가)}"""
        out, cont = {}, None
        for _ in range(10):
            j, hd = self.call(API['acnt'], API['id_balance'], {'qry_tp': '1', 'dmst_stex_tp': 'KRX'}, cont)
            for it in j.get('acnt_evlt_remn_indv_tot', []):
                code = str(it.get('stk_cd', '')).lstrip('A')[-6:]
                qty = int(float(it.get('rmnd_qty') or it.get('trde_able_qty') or 0))
                prc = abs(float(it.get('cur_prc') or 0))
                if qty:
                    # 같은 종목이 여러 줄로 올 수 있다(공식 응답 예시가 그렇다) → 덮어쓰지 말고 합산
                    out[code] = (out.get(code, (0, 0))[0] + qty, prc)
            if hd.get('cont-yn') != 'Y':
                break
            cont = hd.get('next-key')
        return out

    def cash(self):
        j, _ = self.call(API['acnt'], API['id_deposit'], {'qry_tp': '3'})
        for k in ('ord_alow_amt', 'd2_entra', 'entr'):
            if j.get(k) not in (None, ''):
                return float(j[k])
        raise RuntimeError(f'예수금 필드를 찾지 못함: {list(j)[:20]}')

    def order(self, code, qty, side, limit=None):
        if side == 'buy':
            tp, uv = API['trde_tp_limit'], str(int(limit))
        else:
            tp, uv = API['trde_tp_market'], ''
        body = {'dmst_stex_tp': 'KRX', 'stk_cd': code, 'ord_qty': str(int(qty)),
                'ord_uv': uv, 'trde_tp': tp, 'cond_uv': ''}
        j, _ = self.call(API['ordr'], API['id_buy'] if side == 'buy' else API['id_sell'], body)
        return j.get('ord_no', '?')


class Sim:
    """키움 없이 흐름을 검증하는 가상 계좌. 주문은 오늘 종가에 전량 체결로 친다."""
    def __init__(self, prices):
        self.p = prices
        st = json.load(open(SIM_PATH)) if os.path.exists(SIM_PATH) else {'cash': 10_000_000, 'pos': {}}
        self.st = st

    def holdings(self):
        return {c: (q, self.p.get(c, 0)) for c, q in self.st['pos'].items() if q}

    def cash(self):
        return self.st['cash']

    def order(self, code, qty, side, limit=None):
        amt = qty * self.p[code]
        sgn = 1 if side == 'buy' else -1
        self.st['pos'][code] = self.st['pos'].get(code, 0) + sgn * qty
        self.st['cash'] -= sgn * amt + amt * 0.00015      # 수수료 근사
        json.dump(self.st, open(SIM_PATH, 'w'))
        return 'SIM'


# ───────────────────────────── 실행 ─────────────────────────────
def plan_orders(w_target, hold, cash, prices, cap):
    """목표 비중 → 주문 목록 (매도 먼저)."""
    strat_val = sum(q * prices.get(c, p) for c, (q, p) in hold.items())
    equity = cash + strat_val
    if cap:
        equity = min(equity, cap)
    orders = []
    for c in sorted(set(w_target) | set(hold)):
        px = prices.get(c) or hold.get(c, (0, 0))[1]
        if not px:
            continue
        cur = hold.get(c, (0, 0))[0]
        tgt = math.floor(equity * w_target.get(c, 0) / px)
        d = tgt - cur
        # 목표가 0 이면(완전 정리) 크기와 상관없이 판다
        if d == 0 or (tgt > 0 and abs(d) * px < MIN_TRADE_FRAC * equity):
            continue
        orders.append({'code': c, 'side': 'sell' if d < 0 else 'buy', 'qty': abs(d),
                       'px': px, 'amt': abs(d) * px, 'cur': cur, 'tgt': tgt})
    orders.sort(key=lambda o: o['side'] != 'sell')
    return orders, equity


def wait_cash(broker, need, until):
    """매도가 체결돼 주문가능금액이 need 이상이 될 때까지 기다린다. 반환: 마지막 주문가능금액."""
    while True:
        cash = broker.cash()
        if cash >= need or kst_now().time() >= until:
            return cash
        time.sleep(15)


def notify(env, text):
    if not env['TELEGRAM_TOKEN'] or not env['MY_TELEGRAM_ID']:
        return
    try:
        import requests
        requests.post(f'https://api.telegram.org/bot{env["TELEGRAM_TOKEN"]}/sendMessage',
                      json={'chat_id': env['MY_TELEGRAM_ID'], 'text': text}, timeout=20)
    except Exception as e:
        print('  ! 텔레그램 실패:', type(e).__name__)


def pick_mode(t):
    if FIX_WIN[0] <= t <= FIX_WIN[1]:
        return 'fix'
    if TRADE_WIN[0] <= t <= TRADE_WIN[1]:
        return 'trade'
    if t >= VERIFY_FROM:
        return 'verify'
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--live', action='store_true')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--sim', action='store_true')
    ap.add_argument('--verify', action='store_true', help='종가로 다시 판단만 (주문 없음)')
    ap.add_argument('--fix', action='store_true', help='전날 판단이 틀렸으면 장 초반에 바로잡음')
    ap.add_argument('--auto', action='store_true', help='시각으로 trade/verify/fix 선택 (스케줄용)')
    ap.add_argument('--no-refresh', action='store_true', help='네이버 재수집 생략 (테스트용)')
    a = ap.parse_args()
    env = load_env()
    now = kst_now()
    acct = env['KIWOOM_ACCOUNT']
    tag = ('모의' if env['KIWOOM_MOCK'] == '1' else '실계좌') + (f' …{acct[-4:]}' if acct else '')
    if a.live and env['KIWOOM_LIVE'] != '1':
        print('--live 인데 .env 에 KIWOOM_LIVE=1 이 없어 계획만 출력 (주문 안 냄)')
        a.live = False
    mode = 'verify' if a.verify else 'fix' if a.fix else 'trade'
    if a.auto:
        mode = pick_mode(now.time())
        if mode is None:
            print(f'== {now:%H:%M} 은 실행 창이 아님 (09:00~10:30 · 15:00~15:29 · 15:31~) — 종료')
            return 0
    print(f'== kiwoom_trader {now:%Y-%m-%d %H:%M} KST · {tag} · {mode} · '
          f'{"LIVE" if a.live else "SIM" if a.sim else "계획만"}')

    if os.path.exists(STOP_PATH):
        print('STOP 파일이 있어 종료'); return 0

    if a.check:
        k = Kiwoom(env)
        j, _ = k.call(API['acnt'], API['id_deposit'], {'qry_tp': '3'})
        print('예수금 응답 키:', list(j)[:40])
        j, _ = k.call(API['acnt'], API['id_balance'], {'qry_tp': '1', 'dmst_stex_tp': 'KRX'})
        print('잔고 응답 키:', list(j)[:40])
        lst = j.get('acnt_evlt_remn_indv_tot', [])
        print('보유 종목 첫 항목:', json.dumps(lst[0], ensure_ascii=False)[:600] if lst else '(없음)')
        print('파싱 결과 → 예수금', k.cash(), '/ 보유', k.holdings())
        return 0

    st = load_state()
    if mode == 'fix' and not st.get('fix'):
        print('바로잡을 판단 없음 — 종료'); return 0
    # 실주문은 정해진 창 안에서만 (늦게 깨어난 실행이 엉뚱한 시각에 주문하지 않게)
    if a.live and mode == 'trade' and not (TRADE_WIN[0] <= now.time() <= TRADE_WIN[1]):
        print(f'실주문 창({TRADE_WIN[0]:%H:%M}~{TRADE_WIN[1]:%H:%M}) 밖 — 종료'); return 0
    if a.live and mode == 'fix' and not (FIX_WIN[0] <= now.time() <= FIX_WIN[1]):
        print('바로잡기 창(09:00~10:30) 밖 — 다음 15:15 실행이 맞춘다, 종료'); return 0

    u, names = universe()
    codes = list(u.index)
    cash_etf = env['CASH_ETF']
    s = m._session()
    kd = kospi_daily(s)
    today = kd.index[-1]
    if today.date() != now.date():
        msg = f'오늘({now:%Y-%m-%d}) 코스피 일봉이 없음(마지막 {today:%Y-%m-%d}) — 휴장 또는 데이터 지연, 종료'
        print(msg)
        if not a.sim:
            if a.live and mode != 'fix':
                notify(env, f'[섹터모멘텀] {msg}')
            return 0
    ma = kd.rolling(MA_N).mean().iloc[-1]
    on = bool(kd.iloc[-1] > ma)
    sig_txt = f'코스피 {kd.iloc[-1]:,.2f} / {MA_N}일선 {ma:,.0f} → {"보유" if on else "이탈"}'

    # ── 15:45 검증: 실제 종가로 다시 판단, 15:15 판단과 비교만 ──
    if mode == 'verify':
        d = f'{today:%Y-%m-%d}'
        if st.get('date') != d:
            msg = f'[섹터모멘텀] {today:%m/%d} 종가 {sig_txt}\n! 오늘 15:15 매매 기록이 없음 — 실행 안 됐는지 확인'
            print(msg)
            if a.live:
                notify(env, msg)
            return 0
        st['close_on'] = on
        st['close_px'] = float(kd.iloc[-1])
        st['close_ma'] = float(ma)
        if on != st['on']:
            st['fix'] = True
            msg = (f'[섹터모멘텀] {today:%m/%d} 15:15 판단({"보유" if st["on"] else "이탈"}, {st["px"]:,.2f})'
                   f' ≠ 종가 판단({sig_txt})\n→ 내일 09:05 장 초반에 종가 판단대로 바로잡음')
        else:
            st['fix'] = False
            msg = f'종가 검증 OK: {sig_txt} (15:15 판단과 같음)'
        print(msg)
        if a.sim or a.live:
            save_state(st)
        if st['fix'] and a.live:
            notify(env, msg)
        return 0

    # ── 09:05 바로잡기: 전날 종가 판단을 쓴다 ──
    if mode == 'fix':
        on = bool(st['close_on'])
        sig_txt = (f'전날({st["date"][5:]}) 종가 {st["close_px"]:,.2f} / {MA_N}일선 {st["close_ma"]:,.0f}'
                   f' → {"보유" if on else "이탈"} (15:15 판단 바로잡기)')

    if a.no_refresh:
        daily = pd.read_parquet(m.ETF_PATH)
        miss = []
    else:
        daily, miss = refresh_etf_prices(s, codes + ([cash_etf] if cash_etf else []))
    if miss:
        print('  ! 가격 수집 실패:', miss)
    w_mom, cohorts = target_weights(daily, codes, now.date())
    w = w_mom if on else ({cash_etf: CASH_W} if cash_etf else {})
    if cash_etf:
        names[cash_etf] = 'KOFR' if cash_etf == '423160' else '현금ETF'
    last = daily.ffill().iloc[-1]
    prices = {c: float(last[c]) for c in daily.columns if pd.notna(last[c])}
    fresh = {c for c in daily.columns if daily[c].last_valid_index() is not None
             and daily[c].last_valid_index().date() == now.date()}

    broker = Sim(prices) if a.sim else Kiwoom(env)
    allowed = set(codes) | ({cash_etf} if cash_etf else set())
    hold_all = broker.holdings()
    hold = {c: v for c, v in hold_all.items() if c in allowed}
    cash = broker.cash()
    cap = float(env['KIWOOM_MAX_KRW']) if env['KIWOOM_MAX_KRW'] else None
    orders, equity = plan_orders(w, hold, cash, prices, cap)

    lines = [f'[섹터모멘텀 6·3·3+MA40] {now:%m/%d %H:%M} {tag}', sig_txt,
             '묶음: ' + ' | '.join(f'{k}: ' + ','.join(names[c].split(' (')[0] for c in v) for k, v in cohorts.items()),
             '목표: ' + (', '.join(f'{names.get(c, c).split(" (")[0]} {x:.0%}' for c, x in sorted(w.items(), key=lambda z: -z[1])) or '전액 현금'),
             f'운용금액 {equity:,.0f}원 (예수금 {cash:,.0f})']
    others = sorted(set(hold_all) - allowed)
    if others:
        lines.append(f'전략 외 보유 {len(others)}종목은 건드리지 않음')
    for o in orders:
        if o['code'] != cash_etf and o['amt'] > MAX_ORDER_FRAC * equity:
            msg = f'중단: {o["code"]} 주문 {o["amt"]:,.0f}원이 운용금액의 {MAX_ORDER_FRAC:.0%} 초과'
            print(msg); notify(env, '\n'.join(lines + [msg])); return 1
    if not orders:
        lines.append('주문 없음 (목표와 일치)')
    has_sell = any(o['side'] == 'sell' for o in orders)
    until = dt.time(TRADE_WIN[1].hour, TRADE_WIN[1].minute - 1) if mode == 'trade' else FIX_WIN[1]
    avail = None                # 매도 뒤 실제로 쓸 수 있는 돈 (첫 매수 직전에 확인)
    for o in orders:
        nm = names.get(o['code'], o['code']).split(' (')[0]
        res = ''
        lim = buy_limit(o['px']) if o['side'] == 'buy' else None
        if o['side'] == 'buy' and o['code'] not in fresh and not a.sim:
            lines.append(f'  ! {nm}: 오늘 가격이 없어 지정가를 정할 수 없음 — 매수 생략, 다음 실행에서 맞춤')
            continue
        if a.live or a.sim:
            try:
                if o['side'] == 'buy':
                    if avail is None:
                        need = sum(x['qty'] * buy_limit(x['px']) for x in orders if x['side'] == 'buy') * FEE_BUF
                        avail = wait_cash(broker, need, until) if has_sell else broker.cash()
                    q = min(o['qty'], int(avail // (lim * FEE_BUF)))
                    if q < o['qty']:
                        lines.append(f'  ! {nm} {o["qty"]}→{q}주: 주문가능금액 부족 — 다음 실행에서 다시 맞춤')
                    if q <= 0:
                        continue
                    o.update(qty=q, amt=q * o['px'], tgt=o['cur'] + q)
                    avail -= q * lim * FEE_BUF
                res = ' → 주문번호 ' + str(broker.order(o['code'], o['qty'], o['side'], lim))
            except Exception as e:
                res = f' → 실패 {type(e).__name__}: {str(e)[:80]}'
            time.sleep(0.3)
        how = f'지정가 {lim:,}' if lim else '시장가'
        lines.append(f'{"매도" if o["side"] == "sell" else "매수"} {nm}({o["code"]}) {o["qty"]:,}주 ≈{o["amt"]:,.0f}원'
                     f' {how} [{o["cur"]}→{o["tgt"]}]{res}')
    if not (a.live or a.sim):
        lines.append('(계획만 — 주문 안 냄)')
    if a.live or a.sim:
        if mode == 'trade':
            save_state({'date': f'{now:%Y-%m-%d}', 'on': on, 'px': float(kd.iloc[-1]), 'ma': float(ma),
                        'fix': False})
        else:
            st['fix'] = False
            st['fixed_at'] = f'{now:%Y-%m-%d %H:%M}'
            save_state(st)
    text = '\n'.join(lines)
    print(text)
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(os.path.join(LOG_DIR, f'{now:%Y%m}.log'), 'a', encoding='utf-8') as f:
        f.write(f'\n--- {now:%Y-%m-%d %H:%M} {mode} ---\n{text}\n')
    if a.live or orders:
        notify(env, text)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        msg = f'[섹터모멘텀] 오류로 중단: {type(e).__name__}: {str(e)[:200]}'
        print(msg)
        try:
            notify(load_env(), msg)
        except Exception:
            pass
        sys.exit(1)
