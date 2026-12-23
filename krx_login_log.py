# -*- coding: utf-8 -*-
"""
krx_login_log.py  —  pykrx 의 KRX 로그인 응답 코드를 로그에 남긴다 (추가 로그인 시도 없음).

왜 필요한가 (2026-12-18 ~ KRX 3종 멈춤):
  pykrx 는 로그인 실패 시 CD010(비밀번호 변경 필요)만 문구를 찍고, 그 외 코드는
  아무 말 없이 False 를 돌려준다. 그러면 로그에는 '수집 실패'만 남고 KRX 가 실제로
  뭐라고 거절했는지 알 수 없다.
  웹사이트는 90일 비밀번호 안내가 떠도 '다음에 변경'으로 넘어가 로그인이 되므로,
  "사이트에선 로그인되는데 프로그램만 실패"하는 상황이 생긴다 — pykrx 는 그 버튼을 못 누른다.

동작:
  requests.Session.post 를 감싸 로그인 URL(MDCCOMS001D1.cmd) 응답의 _error_code /
  _error_message 만 출력한다. 요청을 새로 보내지 않으므로 계정 잠김 위험이 늘지 않는다.
  비밀번호·쿠키는 출력하지 않는다.

사용: pykrx 를 import 하기 '전에'  import krx_login_log  (pykrx 는 import 시점에 로그인한다)
"""
import hashlib
import json
import os

import requests

# ── 틀린 비밀번호 로그인 폭주 차단 (2026-12-22) ──
#   pykrx 는 로그인에 실패하면 _auth_session 이 None 으로 남아, 이후 '데이터 요청마다'
#   get_auth_session() → build_krx_session() 으로 다시 로그인한다. collect_krx 한 번에
#   연도×지수×재시도로 수백 번이다. CD010(비번 90일)일 땐 잠기지 않았지만, 사이트에서
#   비밀번호를 바꾸고 .env 를 못 고친 상태면 '틀린 비밀번호'가 수백 번 나가 계정이 잠긴다.
#   → 정상(CD001)·중복(CD011)이 아닌 응답을 받으면 (ID+PW 해시, 코드)를 파일에 적고,
#     같은 ID/PW 로는 다시 로그인 요청을 보내지 않는다(가짜 실패 응답으로 대신).
#     .env 의 KRX_PW 를 고치면 해시가 바뀌어 자동으로 다시 시도한다. 성공하면 파일 삭제.
#   파일은 *.flag 라 배치의 git add(*.parquet *.csv)에 안 걸린다.
_HERE = os.path.dirname(os.path.abspath(__file__))
_FLAG = os.path.join(_HERE, 'krx_login_block.flag')
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_HERE, '.env'))
except Exception:
    pass


def _cred_hash():
    raw = (os.environ.get('KRX_ID', '') + '\0' + os.environ.get('KRX_PW', '')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def _blocked():
    try:
        with open(_FLAG, encoding='utf-8') as f:
            d = json.load(f)
        if d.get('hash') != _cred_hash():
            return None
        # CD010(비번 90일)은 사이트에서 '90일 연기'를 누르면 같은 비밀번호로 풀린다 →
        #   하루(20시간) 지나면 한 번 다시 시도한다. 틀린 비밀번호 등은 .env 가 바뀔 때까지 막는다.
        if d.get('code') == 'CD010':
            import datetime as _dt
            age = _dt.datetime.now() - _dt.datetime.strptime(d.get('when', ''), '%Y-%m-%d %H:%M')
            if age.total_seconds() > 20 * 3600:
                return None
        return d
    except Exception:
        return None


class _FakeResp:
    status_code = 200

    def __init__(self, code):
        self._d = {'_error_code': 'BLOCKED', '_error_message': f'이전 실패({code}) — 같은 비밀번호로 재시도 안 함'}

    def json(self):
        return self._d


_warned = False

# ── KRX IP 차단(blockError) 감지 시 그날은 KRX 에 아무 요청도 안 보낸다 (2026-12-23) ──
#   실측: 12-18 collect_breadth.py 의 30년 전종목 일별 스냅샷(4스레드) 대량 조회 뒤
#   data.krx.co.kr 이 '자동화 수단을 통한 비정상 대량 조회'로 집 PC IP 를 7일 차단했다
#   (응답이 /comm/error/blockError.jsp 로 리다이렉트된 HTML). 차단 중에 3개 수집기 × 하루 2회
#   계속 두드리면 재탐지 위험만 커진다 → 하루 첫 확인에서 차단이면 플래그를 남기고,
#   같은 날 이후 KRX 수집기는 import 단계에서 바로 종료한다. 다음 날 다시 1회만 확인.
_IPFLAG = os.path.join(_HERE, 'krx_ip_block.flag')


def _ip_block_today():
    try:
        import datetime as _dt
        with open(_IPFLAG, encoding='utf-8') as f:
            d = json.load(f)
        return d if d.get('date') == _dt.date.today().isoformat() else None
    except Exception:
        return None


def _mark_ip_block(url):
    try:
        import datetime as _dt
        prev = {}
        try:
            with open(_IPFLAG, encoding='utf-8') as f:
                prev = json.load(f)
        except Exception:
            pass
        with open(_IPFLAG, 'w', encoding='utf-8') as f:
            json.dump({'date': _dt.date.today().isoformat(),
                       'first': prev.get('first') or _dt.date.today().isoformat(), 'url': str(url)}, f)
    except Exception as e:
        print(f"[KRX 차단] 플래그 기록 실패: {e}")


_b = _ip_block_today()
if _b:
    print(f"[KRX 차단] 오늘 이미 IP 접속 제한(blockError)을 확인함 (처음 감지 {_b.get('first')}). "
          f"재탐지 방지를 위해 KRX 에 요청을 보내지 않고 종료. 내일 다시 1회 확인.")
    raise SystemExit(1)

_CODES = {
    'CD001': '정상',
    'CD010': '비밀번호 변경 필요(90일) — 사이트에서 "다음에 변경/90일 연기"를 눌러야 프로그램 로그인이 풀린다',
    'CD011': '중복 로그인 (pykrx 가 skipDup 으로 자동 재전송)',
    'BLOCKED': '이전에 같은 비밀번호로 실패해 요청 안 보냄',
}
_orig_post = requests.Session.post


def _post(self, url, *a, **kw):
    global _warned
    is_login = 'MDCCOMS001D1.cmd' in str(url)
    if is_login:
        b = _blocked()
        if b:
            if not _warned:
                print(f"[KRX 로그인 차단] {b.get('when', '')} 에 코드={b.get('code')} 로 실패한 같은 ID/비밀번호라 "
                      f"로그인을 보내지 않음 (계정 잠김 방지). .env 의 KRX_PW 를 고치면 자동 재시도.")
                _warned = True
            return _FakeResp(b.get('code'))
    r = _orig_post(self, url, *a, **kw)
    try:
        if is_login:
            d = r.json()
            code = d.get('_error_code', '')
            try:
                if code == 'CD001':
                    for _fp in (_FLAG, _IPFLAG):
                        if os.path.exists(_fp):
                            os.remove(_fp)
                elif code != 'CD011':
                    import datetime as _dt
                    with open(_FLAG, 'w', encoding='utf-8') as f:
                        json.dump({'hash': _cred_hash(), 'code': code or '(없음)',
                                   'when': _dt.datetime.now().strftime('%Y-%m-%d %H:%M')}, f)
            except Exception as e:
                print(f"[KRX 로그인 차단] 플래그 기록 실패: {e}")
            msg = (d.get('_error_message', '') or '').strip()
            print(f"[KRX 로그인 응답] 코드={code or '(없음)'} · {_CODES.get(code, '알 수 없는 코드')}"
                  + (f" · KRX 메시지: {msg[:120]}" if msg else ''))
    except Exception as e:
        # JSON 이 아닌 응답(HTML 페이지 등) — KRX 가 무엇을 돌려줬는지 남긴다 (2026-12-23 실제 발생)
        try:
            import re as _re
            body = r.text or ''
            if 'blockError' in str(r.url) or '접속이 일시적으로 제한' in body:
                _mark_ip_block(r.url)
                print("[KRX 차단] IP 접속 제한(자동화 대량 조회 감지, 7일). 오늘은 KRX 수집을 더 하지 않음.")
            title = _re.search(r'<title[^>]*>(.*?)</title>', body, _re.S | _re.I)
            txt = _re.sub(r'<script.*?</script>|<style.*?</style>', ' ', body, flags=_re.S | _re.I)
            txt = _re.sub(r'<[^>]+>', ' ', txt)
            txt = _re.sub(r'\s+', ' ', txt).strip()
            with open(os.path.join(_HERE, 'krx_login_response.txt'), 'w', encoding='utf-8') as f:
                f.write(f"HTTP {r.status_code}\nURL {r.url}\nContent-Type {r.headers.get('Content-Type')}\n"
                        f"history {[getattr(h, 'status_code', h) for h in r.history]}\n\n{body[:20000]}")
            print(f"[KRX 로그인 응답] JSON 아님 (HTTP {r.status_code}, {r.headers.get('Content-Type', '?')})")
            print(f"[KRX 로그인 응답] 최종 URL: {r.url}" + (f"  (리다이렉트 {len(r.history)}회)" if r.history else ''))
            if title:
                _t = _re.sub(r'\s+', ' ', title.group(1)).strip()[:100]
                print(f"[KRX 로그인 응답] 페이지 제목: {_t}")
            print(f"[KRX 로그인 응답] 본문: {txt[:300]}")
            print("[KRX 로그인 응답] 전체 응답은 krx_login_response.txt 에 저장")
        except Exception as e2:
            print(f"[KRX 로그인 응답] 해석 실패 (HTTP {getattr(r, 'status_code', '?')}): {str(e)[:80]} / {e2}")
    return r


if not getattr(requests.Session.post, '_krx_logged', False):
    _post._krx_logged = True
    requests.Session.post = _post
