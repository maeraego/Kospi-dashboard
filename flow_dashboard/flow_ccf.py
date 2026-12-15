# -*- coding: utf-8 -*-
"""
플로우(투자자별 순매수 / 파생 순포지션) vs 지수 Cross-Correlation 분석 엔진.

데이터 소스 무관. 입력은:
  close   : 지수 종가 Series (DatetimeIndex)
  signals : dict[str, Series]  각 플로우 시계열 (같은 인덱스)

산출:
  - CCF(k), k=-maxlag..+maxlag  (사전백색화 후 → 허위 lead-lag 제거)
        k>0 : 플로우가 지수를 선행(예측 가능, tradable)
        k<0 : 지수가 플로우를 선행(반응성, 비tradable)
  - 강도: 양의 lag 구간 peak |CCF| 와 그 lag, 유의밴드(±1.96/√n)
  - 적중율: horizon별 방향 적중률 vs 나이브 기준선(=다수결 정확도)

방법론 주의(기존 원칙 반영):
  - 지수는 log수익률(정상). 레벨 CCF 금지.
  - 플로우 지속성(자기상관)이 허위 lead-lag를 만든다 → Box-Jenkins 사전백색화:
    플로우에 AR(p) 적합 → 잔차(백색화 플로우), 같은 필터를 수익률에 적용 → 잔차 CCF.
  - 장기 horizon(6M·1Y)은 중첩표본이라 유효표본 급감 → 적중율 신뢰구간 넓음(경고 출력).
"""

import numpy as np
import pandas as pd

# 7일·14일은 달력일로 보고 거래일 근사. 필요시 조정.
HORIZON_DAYS = {"7D": 5, "14D": 10, "1M": 21, "3M": 63, "6M": 126, "1Y": 252}
MAXLAG = 20          # CCF 최대 시차(거래일)
AR_ORDER = 5         # 사전백색화 AR 차수


# ------------------------------------------------------------------
# 사전백색화
# ------------------------------------------------------------------
def ar_fit(x: np.ndarray, p: int):
    """x_t = sum a_i x_{t-i} + e_t 최소자승 적합. (a, resid_index_offset) 반환."""
    n = len(x)
    X = np.column_stack([x[p - i - 1: n - i - 1] for i in range(p)])
    y = x[p:]
    a, *_ = np.linalg.lstsq(X, y, rcond=None)
    return a


def ar_residual(x: np.ndarray, a: np.ndarray) -> np.ndarray:
    """계수 a로 x를 필터링한 잔차 (앞 p개는 소실)."""
    p = len(a)
    n = len(x)
    pred = np.zeros(n - p)
    for i in range(p):
        pred += a[i] * x[p - i - 1: n - i - 1]
    return x[p:] - pred


def prewhiten_pair(flow: pd.Series, ret: pd.Series, p=AR_ORDER):
    """플로우에 AR 적합→백색화, 같은 필터를 수익률에 적용. 정렬된 잔차 쌍 반환."""
    df = pd.concat([flow.rename("f"), ret.rename("r")], axis=1).dropna()
    if len(df) < p + 30:
        return None
    f = df["f"].values.astype(float)
    r = df["r"].values.astype(float)
    a = ar_fit(f, p)
    fw = ar_residual(f, a)        # 백색화 플로우
    rw = ar_residual(r, a)        # 동일 필터 적용 수익률
    idx = df.index[p:]
    return pd.Series(fw, idx), pd.Series(rw, idx)


# ------------------------------------------------------------------
# CCF
# ------------------------------------------------------------------
def ccf(x: pd.Series, y: pd.Series, maxlag=MAXLAG) -> pd.DataFrame:
    """ccf(k)=corr(x_t, y_{t+k}). k>0이면 x가 y를 선행."""
    rows = []
    for k in range(-maxlag, maxlag + 1):
        pair = pd.concat([x, y.shift(-k)], axis=1).dropna()
        n = len(pair)
        if n < 30 or pair.iloc[:, 0].nunique() < 3 or pair.iloc[:, 1].nunique() < 3:
            rows.append({"lag": k, "ccf": np.nan, "n": n})
            continue
        c = pair.iloc[:, 0].corr(pair.iloc[:, 1])
        rows.append({"lag": k, "ccf": c, "n": n})
    return pd.DataFrame(rows)


def summarize_ccf(ccf_df: pd.DataFrame):
    """양의 lag(선행)에서 강도 peak + 유의밴드.
    peak는 여러 lag 중 max이므로 다중검정 보정(Bonferroni across positive lags)."""
    from math import sqrt
    lead = ccf_df[(ccf_df.lag > 0) & ccf_df.ccf.notna()]
    if lead.empty:
        return {"peak_lag": np.nan, "peak_ccf": np.nan,
                "band_1lag": np.nan, "band_bonf": np.nan, "significant": False}
    i = lead.ccf.abs().idxmax()
    n = int(lead.loc[i, "n"])
    m = len(lead)                                   # 스캔한 양의 lag 개수
    # 표준정규 양측 임계치: per-lag=1.96, Bonferroni=Φ⁻¹(1-0.025/m)
    z_bonf = _norm_ppf(1 - 0.025 / m)
    band1 = 1.96 / sqrt(n) if n > 0 else np.nan
    bandb = z_bonf / sqrt(n) if n > 0 else np.nan
    return {
        "peak_lag": int(lead.loc[i, "lag"]),
        "peak_ccf": float(lead.loc[i, "ccf"]),
        "band_1lag": float(band1),
        "band_bonf": float(bandb),
        "significant": bool(abs(lead.loc[i, "ccf"]) > bandb),  # 보수적 판정
    }


def _norm_ppf(p: float) -> float:
    """표준정규 역CDF (Acklam 근사, scipy 불필요)."""
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = np.sqrt(-2 * np.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p > phigh:
        q = np.sqrt(-2 * np.log(1 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / \
           (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)


# ------------------------------------------------------------------
# 적중율
# ------------------------------------------------------------------
def forward_returns(close: pd.Series, h: int) -> pd.Series:
    """t종가 확정 후 t+1 진입 → t+1+h 청산 (look-ahead 없음)."""
    return close.shift(-(1 + h)) / close.shift(-1) - 1.0


def hit_rate(signal: pd.Series, close: pd.Series, h: int):
    fwd = forward_returns(close, h)
    df = pd.concat([np.sign(signal).rename("s"), fwd.rename("r")], axis=1).dropna()
    df = df[df.s != 0]
    if len(df) < 20:
        return None
    up = (df.r > 0)
    base = max(up.mean(), 1 - up.mean())          # 나이브(다수결) 정확도
    hit = (np.sign(df.s) == np.sign(df.r)).mean()
    # 중첩표본 → 유효표본 근사 = 관측수 / horizon
    eff_n = len(df) / max(h, 1)
    return {"horizon_days": h, "hit_rate": float(hit),
            "naive_base": float(base), "edge": float(hit - base),
            "n_obs": len(df), "eff_n": round(eff_n, 1)}


# ------------------------------------------------------------------
# 오케스트레이션
# ------------------------------------------------------------------
def analyze(close: pd.Series, signals: dict, ret_kind="log",
            maxlag=MAXLAG, horizons=HORIZON_DAYS):
    """전체 실행. (ccf_long, strength, hits) 세 DataFrame 반환."""
    if ret_kind == "log":
        ret = np.log(close).diff()
    else:
        ret = close.pct_change()

    ccf_rows, strength_rows, hit_rows = [], [], []
    for name, sig in signals.items():
        pw = prewhiten_pair(sig, ret)
        if pw is not None:
            fw, rw = pw
            cdf = ccf(fw, rw, maxlag)
            cdf.insert(0, "signal", name)
            ccf_rows.append(cdf)
            s = summarize_ccf(cdf); s["signal"] = name
            strength_rows.append(s)
        for hname, h in horizons.items():
            hr = hit_rate(sig, close, h)
            if hr:
                hr["signal"] = name; hr["horizon"] = hname
                hit_rows.append(hr)

    ccf_long = pd.concat(ccf_rows, ignore_index=True) if ccf_rows else pd.DataFrame()
    strength = pd.DataFrame(strength_rows)
    hits = pd.DataFrame(hit_rows)
    if len(hits):
        hits = hits[["signal", "horizon", "horizon_days", "hit_rate",
                     "naive_base", "edge", "n_obs", "eff_n"]]
    return ccf_long, strength, hits
