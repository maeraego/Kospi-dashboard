# -*- coding: utf-8 -*-
"""
단일 진입점: 주식 투자자 플로우(외국인/기관/개인) → IC + CCF + 적중율 통합 실행.

  python run_flow_analysis.py

flow_ic.py (IC 파이프라인) 와 flow_ccf.py (CCF/적중율 엔진) 를 조립한다.
파생(선물/옵션) 플로우는 데이터 확보 후 build_deriv_signals() 만 추가하면 동일 엔진 재사용.

산출(flow_ic_output/):
  ic_summary.parquet   전체기간 rank IC (신호×horizon)
  ic_yearly.parquet    연도별 IC
  ic_rolling.parquet   120일 롤링 IC
  ccf.parquet          사전백색화 CCF(lag −20~+20)
  strength.parquet     선행 peak 강도 + 다중검정 보정 유의판정
  hit_rate.parquet     horizon별 방향 적중율 vs 나이브 기준선
  panel_{market}.parquet  정렬된 신호+종가 원장
"""

import os
import pandas as pd

import flow_ic as FI
import flow_ccf as FC


def _tag(df: pd.DataFrame, market: str) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame()
    df = df.copy()
    df.insert(0, "market", market)
    return df


def main():
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except Exception:
        pass

    end = FI.END or pd.Timestamp.today().strftime("%Y%m%d")
    os.makedirs(FI.OUTDIR, exist_ok=True)

    ic_full, ic_year, ic_roll = [], [], []
    ccf_all, strength_all, hit_all = [], [], []

    for mkt, tk in FI.MARKETS.items():
        print(f"[{mkt}] 수집 ({FI.START}~{end})…")
        net_val, gross_buy, ohlcv = FI.fetch_market(tk, FI.START, end)
        signals, close = FI.build_signals(net_val, gross_buy, ohlcv)

        panel = pd.DataFrame(signals)
        panel["종가"] = close
        panel.to_parquet(os.path.join(FI.OUTDIR, f"panel_{mkt}.parquet"))

        # ---- IC (flow_ic 코어) ----
        for name, sig in signals.items():
            res = FI.compute_ic(sig, close)
            for frames, dst in [(res["full"], ic_full),
                                (res["yearly"], ic_year),
                                (res["rolling"], ic_roll)]:
                if len(frames):
                    f = frames.copy()
                    f.insert(0, "signal", name)
                    dst.append(_tag(f, mkt))

        # ---- CCF + 적중율 (flow_ccf 엔진) ----
        ccf_long, strength, hits = FC.analyze(close, signals)
        ccf_all.append(_tag(ccf_long, mkt))
        strength_all.append(_tag(strength, mkt))
        hit_all.append(_tag(hits, mkt))
        print(f"[{mkt}] 완료 (신호 {len(signals)}개)")

    def _save(lst, fname, sort=None):
        df = pd.concat([x for x in lst if len(x)], ignore_index=True) if lst else pd.DataFrame()
        if len(df) and sort:
            df = df.sort_values(sort)
        df.to_parquet(os.path.join(FI.OUTDIR, fname), index=False)
        return df

    _save(ic_full, "ic_summary.parquet")
    _save(ic_year, "ic_yearly.parquet")
    _save(ic_roll, "ic_rolling.parquet")
    _save(ccf_all, "ccf.parquet")
    strength = _save(strength_all, "strength.parquet")
    hits = _save(hit_all, "hit_rate.parquet")

    # ---- 콘솔 요약: 선행 유의 신호 + 단기 적중 엣지 ----
    if len(strength):
        sig_lead = strength[strength.get("significant", False) == True]
        print("\n===== 선행(k>0) 유의 신호 [다중검정 보정] =====")
        cols = [c for c in ["market", "signal", "peak_lag", "peak_ccf", "band_bonf"] if c in strength.columns]
        print(sig_lead[cols].to_string(index=False) if len(sig_lead) else "  (없음)")
    if len(hits):
        edge = hits[(hits.horizon.isin(["7D", "14D"])) & (hits.edge > 0.03)]
        print("\n===== 단기(7·14일) 적중 엣지 >3%p =====")
        cols = [c for c in ["market", "signal", "horizon", "hit_rate", "naive_base", "edge", "eff_n"] if c in hits.columns]
        print(edge[cols].to_string(index=False) if len(edge) else "  (없음)")

    print(f"\n저장 완료 → {FI.OUTDIR}")


if __name__ == "__main__":
    main()
