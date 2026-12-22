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
import requests

_CODES = {
    'CD001': '정상',
    'CD010': '비밀번호 변경 필요(90일) — 사이트에서 "다음에 변경/90일 연기"를 눌러야 프로그램 로그인이 풀린다',
    'CD011': '중복 로그인 (pykrx 가 skipDup 으로 자동 재전송)',
}
_orig_post = requests.Session.post


def _post(self, url, *a, **kw):
    r = _orig_post(self, url, *a, **kw)
    try:
        if 'MDCCOMS001D1.cmd' in str(url):
            d = r.json()
            code = d.get('_error_code', '')
            msg = (d.get('_error_message', '') or '').strip()
            print(f"[KRX 로그인 응답] 코드={code or '(없음)'} · {_CODES.get(code, '알 수 없는 코드')}"
                  + (f" · KRX 메시지: {msg[:120]}" if msg else ''))
    except Exception as e:
        print(f"[KRX 로그인 응답] 해석 실패 (HTTP {getattr(r, 'status_code', '?')}): {str(e)[:80]}")
    return r


if not getattr(requests.Session.post, '_krx_logged', False):
    _post._krx_logged = True
    requests.Session.post = _post
