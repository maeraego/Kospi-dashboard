# -*- coding: utf-8 -*-
"""
update_all.py  -  원클릭 데이터 갱신
  KRX(코스피/코스닥) + ECOS(국내매크로) + FRED(글로벌매크로)를 순서대로 수집.
사용법:  C:/python312/python.exe update_all.py
필요:    .env 에  KRX_ID/KRX_PW, ECOS_KEY, FRED_KEY  (같은 폴더)
결과:    krx_*.parquet, ecos_*.parquet, fred_*.parquet 최신화
"""
import subprocess, sys, time, os, collections

# 윈도우 cp949 콘솔에서도 깨지지 않도록
os.environ.setdefault('PYTHONIOENCODING','utf-8')
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

PY = sys.executable  # 지금 실행 중인 파이썬 그대로 사용
HERE = os.path.dirname(os.path.abspath(__file__))

STEPS = [
    ("KRX  (코스피/코스닥)", "collect_krx.py"),
    ("ECOS (국내 매크로)",   "collect_ecos.py"),
    ("FRED (글로벌 매크로)", "collect_fred.py"),
    ("KOFIA(신용잔고·예탁금)", "collect_kofia.py"),
    ("VKOSPI(변동성지수)",   "collect_vkospi.py"),
    ("FLOW (투자자별 수급)", "collect_flow.py"),
    ("ETF  (섹터 ETF 일봉·KODEX200)", "collect_etf.py"),
    # 파생 산출물 — 수집이 끝난 parquet을 읽어 만든다. 반드시 수집 뒤에 와야 한다.
    ("공포탐욕지수 (파생)",   "fear_greed.py"),
    # 예상PER 재계산 — KRX 시총이 갱신된 뒤에 와야 한다.
    #   선행PER = 시총 / 12개월 예상순이익. 분자는 매일 수집되는데 분모를 굴리는
    #   작업이 수동이라, 컨센서스가 그대로인데도 예상PER 이 마지막 수동실행 시점에
    #   멈춘다. 2026-09-07 이후 한 달 넘게 멈춰, 코스피가 6,838 -> 5,730 으로 16%
    #   빠지는 동안 화면은 9월 PER 을 계속 보여줬다. 가중 9.5% 인 '예상PER 괴리'가
    #   통째로 틀린 값으로 들어가 코스피 점수가 -0.042 로 나왔다(실제 +0.128).
    #   --refresh 는 저장된 FY1/FY2 를 그대로 쓰므로 새 숫자를 묻지 않는다.
    #   컨센서스가 바뀔 때만 사람이 --ni 로 넣으면 된다.
    ("예상PER 재계산 (파생)", "update_fwd_per.py", ["--refresh"]),
]

TAILS = {}

def run(label, script, extra=None):
    path = os.path.join(HERE, script)
    if not os.path.exists(path):
        print(f"  ! {script} 없음 - 건너뜀")
        return False
    print(f"\n{'='*56}\n> {label}   [{script}]\n{'='*56}")
    t0 = time.time()
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    # 출력을 그대로 흘려보내면서 끝부분을 기억한다 — 실패 시 텔레그램으로 원인을 보내기 위해
    #   (원인은 집 PC 로그에만 남는데 사용자는 낮에 회사에 있다. 2026-12-18 KRX 멈춤)
    tail = collections.deque(maxlen=40)
    p = subprocess.Popen([PY, path] + list(extra or []), cwd=HERE, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding='utf-8', errors='replace')
    for line in p.stdout:
        print(line, end='', flush=True)
        tail.append(line.rstrip())
    p.wait()
    TAILS[label] = list(tail)
    ok = (p.returncode == 0)
    print(f"  {'[OK] 완료' if ok else '[FAIL] 실패(코드 %d)'%p.returncode}  ({time.time()-t0:.0f}s)")
    return ok

if __name__ == "__main__":
    print("데이터 전체 갱신 시작")
    results = {step[0]: run(*step) for step in STEPS}
    print(f"\n{'='*56}\n요약")
    for label, ok in results.items():
        print(f"  {'[OK]' if ok else '[FAIL]'}  {label}")
    if all(results.values()):
        print("\n전부 성공 → 이제 build_dashboard.py 로 대시보드를 갱신하세요.")
    else:
        print("\n일부 실패. 위 로그에서 해당 단계 확인 필요.")
    # 실패 단계 또는 멈춘 데이터가 있으면 원인 로그를 텔레그램으로 (항상 계속 진행)
    try:
        import check_collect
        check_collect.alert(results, TAILS)
    except Exception as e:
        print(f"  ! 수집 경고 확인 실패 (무시): {e}")
