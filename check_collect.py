# -*- coding: utf-8 -*-
"""
check_collect.py  —  수집이 실패하거나 데이터가 멈추면 '원인 로그'를 텔레그램으로 보낸다.

왜 필요한가 (2026-12-18 ~ ):
  KRX 3종(krx_daily · vkospi_daily · flow_daily)이 12-17 에서 멈췄는데
  ECOS·FRED·KOFIA·ETF 는 정상이라 push·빌드·레짐 알림까지 전부 '성공'으로 돌았다.
  원인은 집 PC 의 auto_update_log.txt 에만 있고, 사용자는 낮에 회사에 있어 볼 수 없다.
  → 실패한 단계의 마지막 출력 줄을 그대로 폰으로 보낸다. 집 PC 를 열지 않아도 원인을 안다.

두 가지를 본다.
  ① 단계 실패: update_all.py 가 넘겨준 실패 단계와 그 출력 끝부분(인증키는 가림).
  ② 데이터 멈춤: 종료코드가 0 이어도 parquet 최신일이 2거래일 넘게 뒤지면 경고.
     (수집기가 예외를 삼키고 exit 0 으로 끝나는 경우까지 잡는다)

종료코드는 항상 0 — 수집 파이프라인을 막지 않는다 (check_push.py 와 같은 원칙).
"""
import os
import re
import sys
from datetime import datetime, timedelta

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
HERE = os.path.dirname(os.path.abspath(__file__))
DASH_URL = 'https://maeraego.github.io/Kospi-dashboard/'

# 매일 갱신돼야 하는 일별 파일 (KRX 3종은 같은 로그인 세션을 쓴다)
DAILY = {
    'krx_daily.parquet':    'KRX 지수·PER·PBR',
    'vkospi_daily.parquet': 'VKOSPI',
    'kofia_daily.parquet':  '신용융자·예탁금',
    'ecos_daily.parquet':   'ECOS 금리·환율',
}
STALE_BDAYS = 2

_SECRET = re.compile(r'((?:serviceKey|crkyCn|api_key|apikey|auth|KEY|PW|token)=)[^&\s"\']+', re.I)


def mask(s):
    return _SECRET.sub(r'\1***', s)


def send(text):
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(HERE, '.env'))
    except Exception:
        pass
    token, chat_id = os.environ.get('TELEGRAM_TOKEN'), os.environ.get('MY_TELEGRAM_ID')
    if not token or not chat_id:
        print('  ! TELEGRAM_TOKEN / MY_TELEGRAM_ID 없음 - 경고 발송 건너뜀')
        return
    try:
        import requests
        requests.post(f'https://api.telegram.org/bot{token}/sendMessage',
                      json={'chat_id': chat_id, 'text': text[:4000],
                            'disable_web_page_preview': True},
                      timeout=20).raise_for_status()
        print('  수집 경고 텔레그램 발송 완료')
    except Exception as e:
        print(f'  ! 수집 경고 발송 실패: {mask(str(e))}')


def expected_last_bday(now=None):
    """지금 시점에 있어야 할 마지막 거래일. 평일 18시 전이면 전 거래일(공휴일은 무시)."""
    now = now or datetime.now()
    d = now.date() if now.hour >= 18 else now.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def bdays_between(a, b):
    """a(포함 안 함) ~ b(포함) 사이 평일 수."""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def stale_files():
    out = []
    try:
        import pandas as pd
    except Exception:
        return out
    want = expected_last_bday()
    for f, lab in DAILY.items():
        p = os.path.join(HERE, f)
        if not os.path.exists(p):
            continue
        try:
            last = pd.read_parquet(p).index.max().date()
        except Exception as e:
            out.append(f'  {lab}: 읽기 실패 ({mask(str(e))[:80]})')
            continue
        gap = bdays_between(last, want)
        if gap >= STALE_BDAYS:
            out.append(f'  {lab}: {last:%m-%d} 에서 멈춤 ({gap}거래일)')
    return out


def hint(tails):
    t = '\n'.join(tails)
    if re.search(r'패스워드|비밀번호|password', t, re.I):
        return ('→ KRX 비밀번호 만료로 보입니다. 폰으로 krx.co.kr 로그인 → "90일 연기"를 누르면 '
                '.env 수정 없이 오늘 밤 21:00 에 자동 복구됩니다. (로그인 재시도 반복은 잠김 위험)')
    if re.search(r'KRX 차단|blockError|접속이 일시적으로 제한', t):
        return ('→ KRX 가 집 PC IP 를 "자동화 대량 조회"로 7일 차단 중입니다(비밀번호 문제 아님). '
                '할 일 없음 — 하루 1회만 확인하고 풀리면 자동으로 밀린 날짜까지 채웁니다. '
                '차단 중엔 KRX 로 대량 수집(collect_breadth 등)을 돌리지 마세요.')
    if re.search(r'일치하지|로그인 차단|BLOCKED', t):
        return ('→ KRX 비밀번호가 .env 와 다릅니다(사이트에서 바꾼 뒤 .env 미수정). 계정 잠김을 막으려고 '
                '같은 비밀번호로는 로그인을 더 보내지 않습니다. 집 PC .env 의 KRX_PW 를 새 비밀번호로 고치면 '
                '다음 실행부터 자동 재시도합니다.')
    if re.search(r'코드=CD0(?!01|10|11)|알 수 없는 코드', t):
        return '→ KRX 가 처음 보는 코드로 로그인을 거절했습니다. 위 KRX 메시지를 그대로 보내주세요.'
    if re.search(r'로그인|login|인증', t, re.I):
        return '→ KRX 로그인 실패. krx.co.kr 에서 계정 상태(잠김·만료)를 확인하세요.'
    return ''


def alert(results, tails):
    """results: {단계명: 성공여부}, tails: {단계명: [마지막 출력 줄들]}"""
    failed = [k for k, ok in results.items() if not ok]
    stale = stale_files()
    if not failed and not stale:
        print('  수집 확인 OK (실패 단계 없음, 일별 파일 최신)')
        return
    msg = [f'[경고] 데이터 수집 문제 ({datetime.now():%m-%d %H:%M})', '']
    if failed:
        msg.append('실패한 단계:')
        msg += ['  ' + k for k in failed]
    if stale:
        msg += ['', '멈춘 데이터:'] + stale
    lines = []
    for k in failed:
        allx = [mask(x) for x in tails.get(k, []) if x.strip()]
        # KRX 로그인 응답 코드(krx_login_log.py)는 끝 8줄 밖에 있어도 항상 싣는다
        tl = [x for x in allx if 'KRX 로그인 응답' in x][-2:]
        tl += [x for x in allx[-8:] if x not in tl]
        if tl:
            lines += ['', f'[{k}] 마지막 출력:'] + ['  ' + x[:160] for x in tl]
    msg += lines
    h = hint([x for k in failed for x in tails.get(k, [])])
    if h:
        msg += ['', h]
    msg += ['', DASH_URL]
    text = '\n'.join(msg)
    print(text)
    send(text)


if __name__ == '__main__':
    try:
        alert({}, {})          # 단독 실행: 데이터 멈춤만 확인
    except Exception as e:
        print(f'  ! check_collect 오류 (무시하고 계속): {e}')
