# -*- coding: utf-8 -*-
"""
투자자별(외국인/기관/개인) 매매동향 및 거래대금 vs KOSPI/KOSDAQ 지수 IC 분석

워크플로: 이 파일을 로컬(C:\\Users\\user\\minyong-agent)에서 실행 →
          flow_ic_output/*.parquet 생성 → /mnt/user-data/uploads/ 로 업로드

핵심 방법론:
  - 순매수 절대금액은 시대별 규모차로 비교 불가 → 총거래대금 대비 '비율'로 정규화 (정상성)
  - look-ahead 방지: 신호는 t일 종가 기준(18시 공표), 수익률은 t+1 종가 진입 기준
        fwd_ret(h) = close[t+1+h] / close[t+1] - 1
  - rank IC(Spearman) 사용 (플로우 극단값에 강건)
  - 5일/20일 롤링합으로 스무딩한 플로우도 함께 (단일일 노이즈 완화)
  - 거래대금은 방향이 아닌 활동성/국면 프록시 → 250일 z-score로 정상화
"""

import os
import sys
import numpy as np
import pandas as pd
from scipy import stats

# ------------------------------------------------------------------
# 설정
# ------------------------------------------------------------------
START = "20050101"
END   = None            # None이면 오늘 (아래에서 채움)
HORIZONS = [1, 5, 20]   # forward 수익률 horizon (거래일)
ROLL_WINDOW = 120       # 롤링 IC 윈도우 (거래일)
OUTDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flow_ic_output")

MARKETS = {
    "KOSPI":  "1001",
    "KOSDAQ": "2001",
}

# 투자자 컬럼 후보 (detail=False 기준). 실제 컬럼명이 다를 경우 아래 매핑에서 자동 탐색
INVESTOR_CANDIDATES = {
    "외국인": ["외국인", "외국인합계"],
    "기관":   ["기관합계", "기관"],
    "개인":   ["개인"],
}


# ------------------------------------------------------------------
# 코어 계산 (네트워크 무관 · 여기서 합성데이터로 검증됨)
# ------------------------------------------------------------------
def forward_returns(close: pd.Series, h: int) -> pd.Series:
    """t일 신호로 매매 가능한 tradable forward return.
    t일 종가 후 신호 확정 → t+1 종가 진입 → t+1+h 종가 청산.
    """
    entry = close.shift(-1)
    exit_ = close.shift(-(1 + h))
    return exit_ / entry - 1.0


def rolling_spearman(a: pd.Series, b: pd.Series, window: int) -> pd.Series:
    """윈도우 내에서 매번 순위를 다시 매긴 진짜 롤링 Spearman."""
    df = pd.concat([a, b], axis=1).dropna()
    if len(df) < window:
        return pd.Series(dtype=float)
    x = df.iloc[:, 0].values
    y = df.iloc[:, 1].values
    idx = df.index
    out = np.full(len(df), np.nan)
    for i in range(window - 1, len(df)):
        xs = x[i - window + 1: i + 1]
        ys = y[i - window + 1: i + 1]
        # 상수 구간이면 corr 미정의 → nan
        if np.all(xs == xs[0]) or np.all(ys == ys[0]):
            continue
        rc = stats.spearmanr(xs, ys).statistic
        out[i] = rc
    return pd.Series(out, index=idx)


def compute_ic(signal: pd.Series, close: pd.Series, horizons=HORIZONS,
               roll_window=ROLL_WINDOW):
    """한 신호에 대해 전체/연도별/롤링 IC 계산.
    반환: dict(full=DataFrame, yearly=DataFrame, rolling=DataFrame)
    """
    full_rows, yearly_rows, rolling_frames = [], [], []
    for h in horizons:
        fwd = forward_returns(close, h)
        df = pd.concat([signal.rename("sig"), fwd.rename("ret")], axis=1).dropna()
        if len(df) < 10:
            continue

        # 전체기간 rank IC
        rc = stats.spearmanr(df["sig"], df["ret"])
        full_rows.append({
            "horizon": h,
            "ic_spearman": rc.statistic,
            "pvalue": rc.pvalue,
            "n": len(df),
        })

        # 연도별
        for yr, g in df.groupby(df.index.year):
            if len(g) < 20 or g["sig"].nunique() < 5:
                continue
            rcy = stats.spearmanr(g["sig"], g["ret"])
            yearly_rows.append({
                "horizon": h, "year": int(yr),
                "ic_spearman": rcy.statistic, "n": len(g),
            })

        # 롤링
        rs = rolling_spearman(df["sig"], df["ret"], roll_window)
        if len(rs):
            rf = rs.rename("rolling_ic").to_frame()
            rf["horizon"] = h
            rf.index.name = "date"
            rolling_frames.append(rf.reset_index())

    return {
        "full": pd.DataFrame(full_rows),
        "yearly": pd.DataFrame(yearly_rows),
        "rolling": pd.concat(rolling_frames, ignore_index=True)
                   if rolling_frames else pd.DataFrame(),
    }


# ------------------------------------------------------------------
# 신호 구성
# ------------------------------------------------------------------
def _pick(df: pd.DataFrame, candidates) -> pd.Series:
    for c in candidates:
        if c in df.columns:
            return pd.to_numeric(df[c], errors="coerce")
    raise KeyError(f"컬럼 없음. 후보={candidates}, 실제={list(df.columns)}")


def build_signals(net_val: pd.DataFrame, gross_buy: pd.DataFrame,
                  ohlcv: pd.DataFrame):
    """
    net_val:   on='순매수', detail=False  (투자자별 일별 순매수대금)
    gross_buy: on='매수',   detail=False  (총거래대금 = '전체' 컬럼)
    ohlcv:     지수 OHLCV (종가·거래대금)
    반환: (signals: dict[str,Series], close: Series)
    """
    total_val = _pick(gross_buy, ["전체", "합계"]).replace(0, np.nan)

    signals = {}
    for name, cands in INVESTOR_CANDIDATES.items():
        net = _pick(net_val, cands)
        ratio = net / total_val                      # 총거래대금 대비 순매수비율
        signals[f"{name}_순매수비율_1d"]  = ratio
        signals[f"{name}_순매수비율_5d"]  = net.rolling(5).sum()  / total_val.rolling(5).sum()
        signals[f"{name}_순매수비율_20d"] = net.rolling(20).sum() / total_val.rolling(20).sum()

    # 거래대금 활동성 (방향 아님, 국면/변동성 프록시) → 250일 z-score
    val = pd.to_numeric(ohlcv["거래대금"], errors="coerce")
    logv = np.log(val.replace(0, np.nan))
    signals["거래대금_zscore"] = (logv - logv.rolling(250).mean()) / logv.rolling(250).std()

    close = pd.to_numeric(ohlcv["종가"], errors="coerce")
    return signals, close


# ------------------------------------------------------------------
# 데이터 수집 (KRX 로그인 필요 · .env)
# ------------------------------------------------------------------
def fetch_market(ticker: str, start: str, end: str):
    from pykrx import stock
    net_val = stock.get_market_trading_value_by_date(
        start, end, ticker, on="순매수", detail=False)
    gross_buy = stock.get_market_trading_value_by_date(
        start, end, ticker, on="매수", detail=False)
    ohlcv = stock.get_index_ohlcv_by_date(start, end, ticker)
    return net_val, gross_buy, ohlcv


def run():
    global END
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except Exception:
        pass

    if END is None:
        END = pd.Timestamp.today().strftime("%Y%m%d")

    os.makedirs(OUTDIR, exist_ok=True)

    all_full, all_yearly, all_rolling = [], [], []

    for mkt, tk in MARKETS.items():
        print(f"[{mkt}] 수집 중… ({START}~{END})")
        net_val, gross_buy, ohlcv = fetch_market(tk, START, END)
        signals, close = build_signals(net_val, gross_buy, ohlcv)

        # 정렬용 원장 저장 (본인 추가분석용)
        panel = pd.DataFrame(signals)
        panel["종가"] = close
        panel.to_parquet(os.path.join(OUTDIR, f"panel_{mkt}.parquet"))

        for sig_name, sig in signals.items():
            res = compute_ic(sig, close)
            for key, frames, dst in [
                ("full", res["full"], all_full),
                ("yearly", res["yearly"], all_yearly),
                ("rolling", res["rolling"], all_rolling),
            ]:
                if len(frames):
                    frames = frames.copy()
                    frames.insert(0, "signal", sig_name)
                    frames.insert(0, "market", mkt)
                    dst.append(frames)
        print(f"[{mkt}] 완료")

    ic_summary = pd.concat(all_full, ignore_index=True) if all_full else pd.DataFrame()
    ic_yearly  = pd.concat(all_yearly, ignore_index=True) if all_yearly else pd.DataFrame()
    ic_rolling = pd.concat(all_rolling, ignore_index=True) if all_rolling else pd.DataFrame()

    ic_summary.to_parquet(os.path.join(OUTDIR, "ic_summary.parquet"), index=False)
    ic_yearly.to_parquet(os.path.join(OUTDIR, "ic_yearly.parquet"), index=False)
    ic_rolling.to_parquet(os.path.join(OUTDIR, "ic_rolling.parquet"), index=False)

    # 콘솔 요약
    if len(ic_summary):
        piv = ic_summary.pivot_table(index=["market", "signal"],
                                     columns="horizon", values="ic_spearman")
        pd.set_option("display.width", 140)
        pd.set_option("display.max_rows", 100)
        print("\n===== 전체기간 rank IC (열=horizon) =====")
        print(piv.round(3))
    print(f"\n저장 완료 → {OUTDIR}")


if __name__ == "__main__":
    run()
