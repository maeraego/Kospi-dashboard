# -*- coding: utf-8 -*-
"""
check_push.py  —  야간 배치가 GitHub 에 '실제로' 올라갔는지 확인하고, 아니면 텔레그램 경고.

왜 필요한가 (2026-12-04 ~ 12-15, 12일 사고):
  auto_update.bat 은 수집·빌드가 전부 성공하면 로그에 [OK] 8/8 을 찍고
  notify_regime.py 로 레짐 알림까지 정상 발송한다. 그런데 그 사이의
  `git pull` 이 미커밋 변경(.gitignore)과 미추적 파일(kiwoom_*, momentum_*)
  때문에 중단되면 `git push` 가 rejected 되고 — 아무도 모른다.
  화면은 집 PC 에서만 최신이고 웹은 12일 동안 12-03 에 멈춰 있었다.
  로그에 'rejected' 가 매일 찍혔지만 사람이 로그를 안 본다.

  이 스크립트는 push 이후 '로컬이 원격보다 앞서 있는 커밋이 있는가'를 본다.
  push 성공 여부(종료코드)가 아니라 '결과 상태'를 보기 때문에,
  pull 중단·네트워크 끊김·인증 만료 등 원인을 가리지 않고 전부 잡는다.

사용: python check_push.py          (auto_update.bat 의 push 다음 줄에서 호출)
종료코드는 항상 0 — 수집 파이프라인을 막지 않는다 (notify_regime.py 와 같은 원칙).
"""
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
HERE = os.path.dirname(os.path.abspath(__file__))
DASH_URL = 'https://maeraego.github.io/Kospi-dashboard/'


def git(*args):
    r = subprocess.run(['git'] + list(args), cwd=HERE,
                       capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    return r.returncode, (r.stdout or '').strip(), (r.stderr or '').strip()


def load_env():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(HERE, '.env'))
    except Exception:
        pass
    return os.environ.get('TELEGRAM_TOKEN'), os.environ.get('MY_TELEGRAM_ID')


def send(text):
    token, chat_id = load_env()
    if not token or not chat_id:
        print('  ! TELEGRAM_TOKEN / MY_TELEGRAM_ID 없음 - 경고 발송 건너뜀')
        return
    try:
        import requests
        requests.post(f'https://api.telegram.org/bot{token}/sendMessage',
                      json={'chat_id': chat_id, 'text': text,
                            'disable_web_page_preview': True},
                      timeout=20).raise_for_status()
        print('  경고 텔레그램 발송 완료')
    except Exception as e:
        print(f'  ! 경고 발송 실패: {e}')


def main():
    git('fetch', '--quiet', 'origin')
    code, out, _ = git('rev-list', '--left-right', '--count', 'main...origin/main')
    if code or not out:
        print(f'  ! 비교 실패 — 건너뜀 ({out})')
        return
    ahead, behind = (int(x) for x in out.split())
    if ahead == 0:
        print(f'  push 확인 OK (원격과 동일, behind {behind})')
        return

    # 올라가지 않은 커밋이 있다 → 웹은 옛 데이터를 보여주고 있다.
    _, last, _ = git('log', '-1', '--format=%ad', '--date=format:%m-%d %H:%M',
                     'origin/main')
    _, why, _ = git('status', '--porcelain')
    blockers = [l for l in why.splitlines() if not l.startswith('??')][:5]
    msg = ['[경고] GitHub 업로드 실패',
           '',
           f'집 PC 에 안 올라간 커밋 {ahead}개 (원격보다 {behind}개 뒤짐)',
           f'원격 마지막: {last}',
           '웹 대시보드는 옛 데이터를 보여주는 중입니다.']
    if blockers:
        msg += ['', '미커밋 변경:'] + ['  ' + b for b in blockers]
    msg += ['', '집 PC 에서: git pull --no-edit 후 git push',
            '로그: auto_update_log.txt 의 rejected',
            '', DASH_URL]
    text = '\n'.join(msg)
    print(text)
    send(text)


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print(f'  ! check_push 오류 (무시하고 계속): {e}')
