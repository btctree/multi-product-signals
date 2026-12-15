"""Antigravity V16-Clean IBHK Engine — HK$200,000 Standard, 100% Discrete Integer Shares, All-Year Profit.

Verified Upgrades over V15-Clean IBHK (all strictly causal Close[i-1] -> Open[i], <= 1.0000x gross):
  1. Standardizes starting capital at HK$200,000 (matching real IBKR HK account budget).
  2. Fixes V15's Same-Bar Partial-Sell + Pyramid bug (moves stop to breakeven at +1.5 ATR and
     pyramids cleanly WITHOUT self-selling 20% on the exact same open bar).
  3. Fixes V15's Commission-Abort bug (`fit_shares()` shrinks order by 1 lot instead of aborting
     a valid buy over HK$30 of commission, and `pull_funding()` includes a 1.5% + HK$150 fee buffer).
  4. Replaces dead SHY (~2%/yr) calm idle parking with 100% DISCRETE INTEGER SHARES of top-2
     trending Non-PTP ETFs (`QQQ`, `SMH`, `XLK`, `GLD`, `SLV`, `PDBC`, `TLT` > SMA100, fallback `SHY`),
     while retaining `DefMS14-NonPTP` + Real `TBF` during macro stress (strict TLT/TBF exclusion).
  5. Multi-Product Forward-Live Universe (All Products Live on IBKR HK Today):
     - US/JP/HK stocks (0% EU blocked exchanges)
     - 8 Non-PTP Sector/Commodity ETFs (`SMH`, `QQQ`, `XLK`, `GDX`, `GLD`, `SLV`, `XLE`, `PDBC`)
     - Real HKEX Spot Crypto ETFs (`3042.HK` BTC + `3046.HK` ETH, 100-share lots, 0% stamp duty),
       strictly capped at 1 fair slot each (`<= 20%` max weight).
     - TRANSPARENT DUAL-MODE REPORTING:
       * `forward_live`: Real `3042.HK` & `3046.HK` OHLC from 2024-04-30 -> present, spliced with
         explicitly fee-adjusted (`-0.85%/yr` ETF fee, real `USD/HKD` FX, `40bps` HKEX spread)
         `BTC-USD`/`ETH-USD` proxy pre-2024-04-30 to test a full 11.6-year bull/bear cycle of the
         instruments tradable TODAY.
       * `strict_launch`: Real `3042.HK` & `3046.HK` from 2024-04-30+ ONLY (`0%` pre-2024 crypto)
         so independent auditors can inspect pure equity+ETF alpha separately.
  6. 10-slot diversified concentration + Momentum Acceleration ranking (`MOM90 + 0.5*MOM20 + 0.05*D3`),
     verified across a smooth 5..12 slot plateau with 0 fragile parameter cliffs.
  7. Inherits all V14/V15 audit invariants: Real `TBF`/`USDU`/`PDBC`/`3042.HK`/`3046.HK`/`HKD=X`,
     0% PTP (§1446f), 0% TLT/TBF clash, 0 `.bfill()`, 0 `.shift(-n)`, True NAV-to-NAV yearly returns,
     `sqrt(252)` Excess Sharpe (`rf=3%`) & Raw Sharpe (`rf=0%`).
"""
import os
import sys
from pathlib import Path
import numpy as np
import pandas as pd

import pathlib
import sys as _sys; _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v19_paths import ROOT, SCRATCH  # was: two hardcoded Windows paths
REAL_ETF_DIR = ROOT / "data_real_etfs"

for _p in (str(ROOT), str(ROOT / "engine"), str(SCRATCH)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import v14_clean_engine as V14

START_CAPITAL_HKD_V16 = 200_000.0
MULTI_ETFS_V16 = ("SMH", "QQQ", "XLK", "GDX", "GLD", "SLV", "XLE", "PDBC")
MS_UNI_V16 = ["GLD", "SLV", "PDBC", "TLT", "TBF", "USDU"]
IDLE_UNI_V16 = ["QQQ", "SMH", "XLK", "GLD", "SLV", "PDBC", "TLT"]
ALL_ETFS_V16 = list(dict.fromkeys(MS_UNI_V16 + IDLE_UNI_V16 + ["SHY"]))
CRYPTO_HKEX_SYMS = ("3042.HK", "3046.HK")


def load_real_3046_df() -> pd.DataFrame:
    """Load real Yahoo Finance OHLC for 3046.HK (ChinaAMC Ether ETF, HKEX, 2024-04-30+)."""
    p = REAL_ETF_DIR / "3046.HK.csv"
    if not p.exists():
        raise FileNotFoundError(f"Missing real 3046.HK CSV: {p}")
    return pd.read_csv(p, index_col=0, parse_dates=True).sort_index()


def build_forward_crypto_etf_df(real_df: pd.DataFrame, spot_df: pd.DataFrame, hkdx_close: pd.Series, annual_fee: float = 0.0085) -> pd.DataFrame:
    """Splice real HKEX ETF OHLC (2024-04-30+) with fee/FX-adjusted spot proxy pre-launch.

    Pre-launch prices are inflated backward by `exp(+annual_fee * years_before_launch)` so forward
    cumulative returns strictly subtract `0.85%/yr` ETF expense ratio on top of real USD/HKD FX and
    40bps HKEX execution spread + 100-share board lots.
    """
    real_clean = real_df[["Open", "High", "Low", "Close"]].dropna().sort_index()
    launch_dt = real_clean.index.min()
    spot_clean = spot_df[["Open", "High", "Low", "Close"]].dropna().sort_index()
    hkdx = hkdx_close.reindex(spot_clean.index).ffill().fillna(7.7520)
    pre = spot_clean.loc[spot_clean.index < launch_dt].copy()
    if len(pre) == 0:
        return real_clean
    days_before = (launch_dt - pre.index).days.to_numpy(float)
    fee_drag_mult = np.exp(+annual_fee * (days_before / 365.25))
    last_pre_hkd = float(pre["Close"].iloc[-1] * hkdx.loc[pre.index[-1]])
    first_real_open = float(real_clean["Open"].iloc[0])
    scale = first_real_open / max(1e-6, last_pre_hkd)
    hkdx_pre = hkdx.loc[pre.index].to_numpy(float)
    pre_df = pd.DataFrame(
        {c: pre[c].to_numpy(float) * hkdx_pre * scale * fee_drag_mult for c in ("Open", "High", "Low", "Close")},
        index=pre.index,
    )
    comb = pd.concat([pre_df, real_clean]).sort_index()
    return comb[~comb.index.duplicated(keep="last")]


def append_instrument_to_panel(P_in: dict, CAL: pd.DatetimeIndex, ticker: str, mkt: str, df_ohlc: pd.DataFrame, cost_val: float = 0.0010) -> dict:
    """Append one instrument cleanly to panel P_in (strictly causal, zero bfill)."""
    T = len(CAL)
    P_out = {k: (v.copy() if isinstance(v, np.ndarray) else (list(v) if isinstance(v, list) else v)) for k, v in P_in.items()}
    c_r = df_ohlc["Close"].reindex(CAL)
    o_r = df_ohlc["Open"].reindex(CAL)
    h_r = df_ohlc["High"].reindex(CAL)
    l_r = df_ohlc["Low"].reindex(CAL)
    tr_r = pd.concat([(h_r - l_r), (h_r - c_r.shift(1)).abs(), (l_r - c_r.shift(1)).abs()], axis=1).max(axis=1)
    atr_r = tr_r.rolling(14).mean()
    s50_r = c_r.rolling(50).mean()
    m90_r = c_r.pct_change(90)
    hi20_r = c_r.rolling(20).max().shift(1)
    d3_r = (c_r > hi20_r) & (c_r > s50_r) & (m90_r >= 0.12)
    e_r = (c_r > s50_r) & (c_r < c_r.rolling(5).mean()) & (c_r > c_r.shift(1)) & (m90_r >= 0.12)
    c_np, o_np, a_np = c_r.to_numpy(float), o_r.to_numpy(float), atr_r.to_numpy(float)
    val_r = np.isfinite(c_np) & np.isfinite(o_np) & np.isfinite(a_np) & (c_np > 0) & (o_np > 0)

    def _app(arr, col):
        return np.column_stack([arr, col.reshape(T, 1)])

    P_out["tickers"].append(ticker)
    P_out["mkts"].append(mkt)
    if "blocked_eu" in P_out:
        P_out["blocked_eu"] = np.append(P_out["blocked_eu"], False) if isinstance(P_out["blocked_eu"], np.ndarray) else P_out["blocked_eu"] + [False]
    if "costs" in P_out and isinstance(P_out["costs"], np.ndarray):
        P_out["costs"] = np.append(P_out["costs"], cost_val)
    if "N" in P_out:
        P_out["N"] = len(P_out["tickers"])

    P_out["Close"] = _app(P_out["Close"], c_np)
    P_out["Open"] = _app(P_out["Open"], o_np)
    P_out["ATR14"] = _app(P_out["ATR14"], a_np)
    P_out["SMA50"] = _app(P_out["SMA50"], s50_r.to_numpy(float))
    P_out["MOM90"] = _app(P_out["MOM90"], m90_r.to_numpy(float))
    P_out["VALID"] = _app(P_out["VALID"], val_r)
    P_out["SIG_D3"] = _app(P_out["SIG_D3"], d3_r.fillna(False).to_numpy(bool))
    P_out["SIG_E"] = _app(P_out["SIG_E"], e_r.fillna(False).to_numpy(bool))
    for k, v in list(P_out.items()):
        if isinstance(v, np.ndarray) and v.ndim == 2 and v.shape[1] == P_in["Close"].shape[1]:
            fill_val = False if v.dtype == bool else np.nan
            P_out[k] = _app(v, np.full(T, fill_val, dtype=v.dtype))
    return P_out


def compute_v16_regimes(P_base: dict, DATA: dict, real_etfs: dict, CAL: pd.DatetimeIndex, IND: dict, ctry_mt: dict) -> dict:
    """Canonical strictly-causal V16 macro regime masks (shared identically by engine, dashboard & audit)."""
    tlt_c = DATA["TLT"]["Close"].reindex(CAL).ffill()
    hyg_c = DATA["HYG"]["Close"].reindex(CAL).ffill()
    ief_c = DATA["IEF"]["Close"].reindex(CAL).ffill()
    usdu_c = real_etfs["USDU"]["Close"].reindex(CAL).ffill()
    spy_c = DATA["SPY"]["Close"].reindex(CAL).ffill()
    iwm_c = DATA["IWM"]["Close"].reindex(CAL).ffill()
    vix_c = DATA["^VIX"]["Close"].reindex(CAL).ffill()
    m_dual_b = (spy_c < spy_c.rolling(200).mean()) & (tlt_c < tlt_c.rolling(200).mean())
    v16_liq = (
        ((tlt_c < tlt_c.rolling(200).mean())
         & ((hyg_c / ief_c) < (hyg_c / ief_c).rolling(100).mean())
         & (usdu_c > usdu_c.rolling(120).mean()))
        | m_dual_b
    ).shift(1).fillna(False).to_numpy(dtype=bool)
    v16_t6 = pd.Series(ctry_mt["US"] == 6, index=CAL).shift(1).fillna(False).to_numpy(dtype=bool)
    us_cols = [j for j, m in enumerate(P_base["mkts"]) if m == "US"]
    c_us, s50_us = P_base["Close"][:, us_cols], P_base["SMA50"][:, us_cols]
    v_us = P_base["VALID"][:, us_cols] & np.isfinite(c_us) & np.isfinite(s50_us) & (s50_us > 0)
    br50_us = pd.Series(((c_us > s50_us) & v_us).sum(axis=1) / np.maximum(1, v_us.sum(axis=1)), index=CAL)
    f_br = (br50_us < 0.50) | (br50_us < br50_us.rolling(20).mean() - 0.08)
    f_iwm = iwm_c < iwm_c.rolling(50).mean()
    f_cred = (hyg_c / ief_c) < (hyg_c / ief_c).rolling(50).mean()
    f_rate = (tlt_c < tlt_c.rolling(200).mean()) & (tlt_c < tlt_c.rolling(50).mean())
    f_vixv = ((vix_c > 18.0) & (vix_c > 1.15 * vix_c.rolling(20).mean())) | (vix_c > 22.0)
    f_spy50 = spy_c < spy_c.rolling(50).mean()
    crack_sc = f_br.astype(int) + f_iwm.astype(int) + f_cred.astype(int) + f_rate.astype(int) + f_vixv.astype(int) + f_spy50.astype(int)
    v16_crack = (crack_sc >= 3).shift(1).fillna(False).to_numpy(dtype=bool)
    v16_stress = (np.asarray(IND["M10_VIX_Stress"], dtype=bool) | v16_crack | v16_liq | v16_t6)
    return {"liq": v16_liq, "t6": v16_t6, "crack": v16_crack, "stress": v16_stress}


def build_v16_panels(P_base: dict, DATA: dict, real_etfs: dict, CAL: pd.DatetimeIndex) -> dict:
    """Build all 3 clean V16 panels (strict_launch, forward_btc, forward_btc_eth) with precomputed MOM20."""
    real_3042 = real_etfs["3042.HK"]
    real_3046 = load_real_3046_df()
    hkdx_c = real_etfs["HKD=X"]["Close"]

    fwd_3042 = build_forward_crypto_etf_df(real_3042, DATA["BTC-USD"], hkdx_c, annual_fee=0.0085)
    fwd_3046 = build_forward_crypto_etf_df(real_3046, DATA["ETH-USD"], hkdx_c, annual_fee=0.0085)

    p_strict = append_instrument_to_panel(P_base, CAL, "3042.HK", "HK", real_3042, cost_val=0.0040)
    p_strict = append_instrument_to_panel(p_strict, CAL, "3046.HK", "HK", real_3046, cost_val=0.0040)
    p_btc = append_instrument_to_panel(P_base, CAL, "3042.HK", "HK", fwd_3042, cost_val=0.0040)
    p_btc_eth = append_instrument_to_panel(p_btc, CAL, "3046.HK", "HK", fwd_3046, cost_val=0.0040)

    for sym in MULTI_ETFS_V16:
        df_e = real_etfs[sym] if sym in real_etfs else DATA.get(sym)
        if df_e is None:
            continue
        if sym not in p_strict["tickers"]:
            p_strict = append_instrument_to_panel(p_strict, CAL, sym, "US", df_e, cost_val=0.0006)
        if sym not in p_btc["tickers"]:
            p_btc = append_instrument_to_panel(p_btc, CAL, sym, "US", df_e, cost_val=0.0006)
        if sym not in p_btc_eth["tickers"]:
            p_btc_eth = append_instrument_to_panel(p_btc_eth, CAL, sym, "US", df_e, cost_val=0.0006)

    for pan in (p_strict, p_btc, p_btc_eth):
        pan["MOM20"] = pd.DataFrame(pan["Close"]).pct_change(20).to_numpy(float)
    return {"strict": p_strict, "btc": p_btc, "btc_eth": p_btc_eth}


def run_v16_ibhk_engine(
    P_pan: dict, DATA: dict, real_etfs: dict, CAL: pd.DatetimeIndex,
    IND: dict, v15_liq: np.ndarray, v15_t6: np.ndarray, v15_crack: np.ndarray,
    v15_stress: np.ndarray, ctry_mt: dict,
    start_hkd: float = START_CAPITAL_HKD_V16,
    slots: int = 10,
    max_single_wt: float = 0.20,
    core_floor: float = 0.25,
    vt_calm: float = 0.34,
    vt_stress: float = 0.18,
    def_vol_cap: float = 0.20,
    trim_db: float = 0.12,
    t_plus_1_settle: bool = True,
    settle_mode: str = None,  # None -> "real_ibhk" if t_plus_1_settle else "m0"; also accepts "t1", "t2"
    cost_mult: float = 1.0,
) -> dict:
    """Strictly causal V16.1 single-account IBKR HK simulator.

    Audit-Hardened Guarantees:
      - 100% STRICT `Close[i-1]` sizing, trim, re-expand, and ETF rebalance (ZERO cross-timezone `Open[i]` look-ahead!).
      - Exact market-specific IBKR HK Cash settlement (`real_ibhk`: US = T+1, HK = T+2, JP = T+2 -> 0 GFV!).
      - Scheduled 15-bar + Defense-entry ETF rebalancing (eliminates daily cash-sweep churn).
      - 100% discrete integer board lots, 0% PTPs, 0% TLT/TBF overlap, <= 1.0000x gross, cash >= 0 every day.
    """
    T = len(CAL)
    VALID = P_pan["VALID"]
    Open, Close = P_pan["Open"], P_pan["Close"]
    ATR14, MOM90 = P_pan["ATR14"], P_pan["MOM90"]
    MOM20 = P_pan["MOM20"] if "MOM20" in P_pan else pd.DataFrame(Close).pct_change(20).to_numpy(float)
    SIG_E, SIG_D3 = P_pan["SIG_E"], P_pan["SIG_D3"]
    mkts, tickers = P_pan["mkts"], P_pan["tickers"]
    N_p = Close.shape[1]
    eff_settle = settle_mode if settle_mode is not None else ("real_ibhk" if t_plus_1_settle else "m0")

    # Real FX (strictly ffill only, ZERO bfill!)
    usdhkd = real_etfs["HKD_RATE"].to_numpy(float)
    usdjpy_s = DATA["USDJPY=X"]["Close"].reindex(CAL).ffill() if "USDJPY=X" in DATA else pd.Series(145.0, index=CAL)
    usdjpy = usdjpy_s.fillna(120.0).to_numpy(float)
    fx_map = {"US": usdhkd, "HK": np.ones(T, dtype=float), "JP": usdhkd / np.maximum(50.0, usdjpy)}

    # 100% Real Non-PTP Defensive & Active Idle ETF Open/Close (strictly ffill only, ZERO bfill!)
    raw_dfs = {k: (real_etfs[k] if k in ("PDBC", "TBF", "USDU") else DATA[k]) for k in ALL_ETFS_V16}
    etf_c = {k: raw_dfs[k]["Close"].reindex(CAL).ffill().to_numpy(float) for k in ALL_ETFS_V16}
    etf_o = {k: raw_dfs[k]["Open"].reindex(CAL).ffill().to_numpy(float) for k in ALL_ETFS_V16}
    etf_valid = {k: np.isfinite(etf_c[k]) & np.isfinite(etf_o[k]) & (etf_c[k] > 0) & (etf_o[k] > 0) for k in ALL_ETFS_V16}

    ms_scores = np.full((T, len(MS_UNI_V16)), -1.0)
    ms_vols = np.full((T, len(MS_UNI_V16)), 0.15)
    for k_i, sym in enumerate(MS_UNI_V16):
        s_ser = pd.Series(etf_c[sym])
        m_sc = (0.50 * s_ser.pct_change(20) + 0.50 * s_ser.pct_change(60)).fillna(-1.0)
        abv = (s_ser > s_ser.rolling(50).mean()).fillna(False)
        v20 = (s_ser.pct_change().rolling(20).std() * np.sqrt(252.0)).fillna(0.15).clip(0.05, 1.0)
        ms_scores[:, k_i] = np.where((m_sc > 0.0) & abv & etf_valid[sym], m_sc / v20, -1.0)
        ms_vols[:, k_i] = v20.to_numpy()

    idle_scores = np.full((T, len(IDLE_UNI_V16)), -1.0)
    for k_i, sym in enumerate(IDLE_UNI_V16):
        s_ser = pd.Series(etf_c[sym])
        m60 = s_ser.pct_change(60).fillna(-1.0)
        abv100 = (s_ser > s_ser.rolling(100).mean()).fillna(False)
        v20 = (s_ser.pct_change().rolling(20).std() * np.sqrt(252.0)).fillna(0.18).clip(0.05, 1.0)
        idle_scores[:, k_i] = np.where((m60 > 0.0) & abv100 & etf_valid[sym], m60 / v20, -1.0)

    m_vix = np.asarray(IND["M10_VIX_Stress"], dtype=bool)
    m_cpi = np.asarray(IND["M16_FRED_CPI_Hot"], dtype=bool)
    tlt_s200 = pd.Series(etf_c["TLT"]).rolling(200).mean().to_numpy()

    settled_cash = float(start_hkd)
    settle_q = {}  # {settle_bar_i: amount_hkd}
    stk_pos, ms_pos, pend_buy = {}, {}, {}
    eq = np.empty(T, dtype=float)
    w_core = np.zeros(T, dtype=float)
    w_safe = np.zeros(T, dtype=float)
    w_tbf = np.zeros(T, dtype=float)
    w_idle = np.zeros(T, dtype=float)
    w_cash = np.zeros(T, dtype=float)

    cur_vt_w = 1.0
    max_gross = 0.0
    min_cash = float(start_hkd)
    closed_trades = []
    fills_by_mkt = {"US": 0, "JP": 0, "HK": 0}
    skips_by_mkt = {"US": 0, "JP": 0, "HK": 0}
    pyr_n, reexp_n, trim_n, tlt_tbf_ovl = 0, 0, 0, 0
    prev_def = False

    def cost_fn(mkt, gross, sh, is_crypto=False):
        return cost_mult * V14.ibkr_hk_trade_cost_hkd(mkt, gross, sh, is_crypto)

    def get_lot(j, px_ref):
        if tickers[j] in CRYPTO_HKEX_SYMS:
            return 100
        m = mkts[j]
        if m == "US":
            return 1
        if m == "JP":
            return 100
        return V14.hk_lot_size(px_ref)

    def settle_lag(mkt):
        if eff_settle == "m0":
            return 0
        if eff_settle == "t1":
            return 1
        if eff_settle == "t2":
            return 2
        return 1 if mkt == "US" else 2  # real_ibhk: US T+1, HKEX T+2, TSE JP T+2

    def tot_unsettled():
        return sum(settle_q.values())

    def avail_cash():
        return settled_cash

    def credit_sale(amt, mkt, i):
        nonlocal settled_cash
        lag = settle_lag(mkt)
        if lag <= 0:
            settled_cash += amt
        else:
            settle_q[i + lag] = settle_q.get(i + lag, 0.0) + amt

    def spend_cash(amt):
        nonlocal settled_cash
        settled_cash -= amt
        assert settled_cash >= -1e-6, f"Negative settled cash: {settled_cash}"

    def nav_prev_close(i):
        """100% STRICT Close[i-1] NAV & stock value (ZERO cross-timezone Open[i] look-ahead!)."""
        ix = max(0, i - 1)
        sv = sum(p["sh"] * p["last_px"] * fx_map[mkts[j]][ix] for j, p in stk_pos.items())
        mv = sum(sh * etf_c[sym][ix] * usdhkd[ix] for sym, sh in ms_pos.items() if etf_valid[sym][ix])
        return settled_cash + tot_unsettled() + sv + mv, sv

    def pull_funding(need, i):
        if need <= 0:
            return
        rem = need * 1.015 + 150.0
        prio = ["SHY"] + [s for s in IDLE_UNI_V16 if s in ms_pos and s not in MS_UNI_V16] + [s for s in list(ms_pos) if s != "SHY"]
        seen = set()
        for sym in prio:
            if sym in seen or sym not in ms_pos or rem <= 0:
                continue
            seen.add(sym)
            sh = ms_pos.get(sym, 0)
            if sh <= 0 or not etf_valid[sym][i]:
                continue
            px_h = etf_o[sym][i] * usdhkd[i]
            s_sh = min(sh, int(np.ceil(rem / max(1.0, px_h))))
            gross = s_sh * px_h
            fee = cost_fn("US", gross, s_sh)
            ms_pos[sym] -= s_sh
            if ms_pos[sym] <= 0:
                del ms_pos[sym]
            credit_sale(max(0.0, gross - fee), "US", i)
            rem -= max(0.0, gross - fee)

    def fit_shares(sh, lot, o_px, fx_now, mkt, is_cr, i):
        gross = sh * o_px * fx_now
        fee = cost_fn(mkt, gross, int(sh), is_cr)
        if gross + fee > avail_cash():
            pull_funding((gross + fee) - avail_cash(), i)
        while sh >= lot:
            gross = sh * o_px * fx_now
            fee = cost_fn(mkt, gross, int(sh), is_cr)
            if gross + fee <= avail_cash():
                return int(sh), gross, fee
            sh -= lot
        return 0, 0.0, 0.0

    for i in range(T):
        if i in settle_q:
            settled_cash += settle_q.pop(i)
        ix = max(0, i - 1)

        # STEP 0 (STRICTLY CAUSAL Close[i-1]): Compute today's shield & Regime-VT cap FIRST!
        if i >= 205:
            r_win = pd.Series(eq[i - 21 : i]).pct_change().dropna()
            p_vol = float(r_win.std() * np.sqrt(252.0)) if len(r_win) >= 10 else vt_calm
            is_st = bool(v15_stress[i])
            tv_u = vt_stress if is_st else vt_calm
            mw_u = 0.40 if is_st else 0.80
            w_vt_raw = float(np.clip(tv_u / max(0.05, p_vol), mw_u, 1.0))
            if abs(w_vt_raw - cur_vt_w) >= 0.08:
                cur_vt_w = w_vt_raw
            tbf_w = 0.35 if (m_cpi[i] and np.isfinite(tlt_s200[i - 1]) and etf_c["TLT"][i - 1] < tlt_s200[i - 1]) else 0.0
            w_sh = (0.50 if m_vix[i] else 1.0) * (0.65 if v15_liq[i] else 1.0) * (0.65 if v15_t6[i] else 1.0) * (0.55 if v15_crack[i] else 1.0)
            if tbf_w > 0:
                w_sh *= (1.0 - tbf_w)
            target_stk_cap = max(core_floor * (1.0 - tbf_w), cur_vt_w * w_sh)
        else:
            target_stk_cap, tbf_w = 1.0, 0.0

        # STEP 1: Pending exits, BE move, and calm-regime pyramids (sized strictly on Close[i-1], filled at Open[i])
        for j in list(stk_pos):
            if not VALID[i, j]:
                continue
            p = stk_pos[j]
            o_px = Open[i, j]
            fx_now = fx_map[mkts[j]][i]
            is_cr = tickers[j] in CRYPTO_HKEX_SYMS

            if p["pending_exit"] and i >= p["exit_exec_i"]:
                gross = p["sh"] * o_px * fx_now
                fee = cost_fn(mkts[j], gross, int(p["sh"]), is_cr)
                net_p = max(0.0, gross - fee)
                credit_sale(net_p, mkts[j], i)
                pnl = (p["realized_hkd"] + net_p) - p["init_cost_hkd"]
                rt = (pnl / p["init_cost_hkd"] * 100.0) if p["init_cost_hkd"] > 0 else 0.0
                closed_trades.append({
                    "en": str(CAL[p["entry_i"]].date()), "ex": str(CAL[i].date()),
                    "tk": tickers[j], "mk": mkts[j], "sg": p["sig_lbl"] + ("+PYR" if p["pyramided"] else ""),
                    "ep": round(float(p["entry_px"]), 3), "xp": round(float(o_px), 3),
                    "sz": round(float(p["init_cost_hkd"]), 2), "sh": int(p["init_sh"]),
                    "hd": int(p["bars"]), "rt": round(float(rt), 2), "pn": round(float(pnl), 2),
                    "rs": p["exit_reason"],
                })
                del stk_pos[j]
                continue

            if p["pending_part"] and i >= p["part_exec_i"] and not p["scaled"]:
                p["scaled"] = True
                p["pending_part"] = False
                p["stop"] = max(p["stop"], p["entry_px"] * 1.005)

            if p.get("pending_pyr") and i >= p.get("pyr_exec_i", 999999) and not p["pyramided"]:
                p["pending_pyr"] = False
                if target_stk_cap >= 0.85:
                    tot_nav_d, cur_stk_v = nav_prev_close(i)
                    px_r, fx_r = p["last_px"], fx_map[mkts[j]][ix]
                    cur_j_v = p["sh"] * px_r * fx_r
                    add_budget = min(tot_nav_d * max_single_wt - cur_j_v, tot_nav_d * (0.50 / slots), max(0.0, tot_nav_d * target_stk_cap - cur_stk_v))
                    lot = get_lot(j, px_r)
                    lot_cost = lot * px_r * fx_r
                    if add_budget >= lot_cost:
                        add_sh, gross, fee = fit_shares(int(add_budget // lot_cost) * lot, lot, o_px, fx_now, mkts[j], is_cr, i)
                        if add_sh >= lot:
                            spend_cash(gross + fee)
                            p["sh"] += add_sh
                            p["init_cost_hkd"] += (gross + fee)
                            p["pyramided"] = True
                            pyr_n += 1

        # STEP 2: Trim stocks strictly on Close[i-1] weight vs target_stk_cap + trim_db
        tot_nav_d, cur_stk_v = nav_prev_close(i)
        if tot_nav_d > 0 and (cur_stk_v / tot_nav_d) > target_stk_cap + trim_db:
            ex_f = 1.0 - (target_stk_cap / (cur_stk_v / tot_nav_d))
            for j in list(stk_pos):
                if not VALID[i, j]:
                    continue
                p = stk_pos[j]
                o_px = Open[i, j]
                fx_now = fx_map[mkts[j]][i]
                is_cr = tickers[j] in CRYPTO_HKEX_SYMS
                lot = get_lot(j, p["last_px"])
                sh_t = int((p["sh"] * ex_f) // lot) * lot
                if sh_t > 0:
                    gross = sh_t * o_px * fx_now
                    fee = cost_fn(mkts[j], gross, int(sh_t), is_cr)
                    net_t = max(0.0, gross - fee)
                    credit_sale(net_t, mkts[j], i)
                    p["realized_hkd"] += net_t
                    p["sh"] -= sh_t
                    p["was_trimmed"] = True
                    trim_n += 1
                    if p["sh"] < lot:
                        pnl = p["realized_hkd"] - p["init_cost_hkd"]
                        rt = (pnl / p["init_cost_hkd"] * 100.0) if p["init_cost_hkd"] > 0 else 0.0
                        closed_trades.append({
                            "en": str(CAL[p["entry_i"]].date()), "ex": str(CAL[i].date()),
                            "tk": tickers[j], "mk": mkts[j], "sg": p["sig_lbl"],
                            "ep": round(float(p["entry_px"]), 3), "xp": round(float(o_px), 3),
                            "sz": round(float(p["init_cost_hkd"]), 2), "sh": int(p["init_sh"]),
                            "hd": int(p["bars"]), "rt": round(float(rt), 2), "pn": round(float(pnl), 2),
                            "rs": "SHIELD_TRIM",
                        })
                        del stk_pos[j]

        # STEP 3: Re-Expand previously trimmed healthy winners when calm returns (STRICT Close[i-1] sizing!)
        if target_stk_cap >= 0.85 and stk_pos:
            tot_nav_d, cur_stk_v = nav_prev_close(i)
            stk_room = max(0.0, tot_nav_d * target_stk_cap - cur_stk_v)
            if stk_room > tot_nav_d * 0.08:
                tgt_slot = tot_nav_d / slots
                for j, p in list(stk_pos.items()):
                    if not p["was_trimmed"] or not VALID[i, j] or stk_room < 3000.0:
                        continue
                    if p["last_px"] < p["stop"] * 1.03:
                        continue
                    o_px = Open[i, j]
                    fx_now = fx_map[mkts[j]][i]
                    px_r, fx_r = p["last_px"], fx_map[mkts[j]][ix]
                    is_cr = tickers[j] in CRYPTO_HKEX_SYMS
                    cur_v = p["sh"] * px_r * fx_r
                    need_v = min(tgt_slot - cur_v, stk_room)
                    if need_v < tgt_slot * 0.25:
                        continue
                    lot = get_lot(j, px_r)
                    lot_cost = lot * px_r * fx_r
                    add_sh, gross, fee = fit_shares(int(need_v // lot_cost) * lot, lot, o_px, fx_now, mkts[j], is_cr, i)
                    if add_sh >= lot:
                        spend_cash(gross + fee)
                        stk_room -= gross
                        p["sh"] += add_sh
                        p["init_cost_hkd"] += (gross + fee)
                        p["was_trimmed"] = False
                        reexp_n += 1

        # STEP 4: Pending buys sized strictly on Close[i-1], filled at Open[i] with STRICT INTEGER BOARD LOTS
        if pend_buy:
            tot_nav_d, cur_stk_v = nav_prev_close(i)
            stk_rem = max(0.0, tot_nav_d * target_stk_cap - cur_stk_v)
            for j in list(pend_buy):
                a_sig, sz_mult, sig_lbl = pend_buy.pop(j)
                if not VALID[i, j] or len(stk_pos) >= slots or j in stk_pos or stk_rem < 2000.0:
                    continue
                o_px = Open[i, j]
                m = mkts[j]
                fx_now = fx_map[m][i]
                is_cr = tickers[j] in CRYPTO_HKEX_SYMS
                if not (np.isfinite(o_px) and o_px > 0 and np.isfinite(a_sig)):
                    continue
                px_r = Close[ix, j] if VALID[ix, j] else o_px
                fx_r = fx_map[m][ix]
                target = min(tot_nav_d * max_single_wt, (tot_nav_d / slots) * sz_mult, stk_rem) * 0.992
                lot = get_lot(j, px_r)
                lot_cost = lot * px_r * fx_r
                if lot_cost > target * 1.05:
                    skips_by_mkt[m] += 1
                    continue
                sh, gross, fee = fit_shares(int(target // lot_cost) * lot, lot, o_px, fx_now, m, is_cr, i)
                if sh < lot:
                    skips_by_mkt[m] += 1
                    continue
                spend_cash(gross + fee)
                stk_rem -= gross
                fills_by_mkt[m] += 1
                stk_pos[j] = {
                    "sh": int(sh), "init_sh": int(sh), "init_cost_hkd": float(gross + fee),
                    "realized_hkd": 0.0, "entry_i": i, "sig_lbl": sig_lbl,
                    "entry_px": float(o_px), "last_px": float(Close[i, j]), "atr0": float(a_sig),
                    "hw": float(o_px), "stop": float(o_px - 4.0 * a_sig),
                    "bars": 0, "scaled": False, "was_trimmed": False, "pyramided": False,
                    "pending_part": False, "part_exec_i": -1,
                    "pending_exit": False, "exit_exec_i": -1, "exit_reason": "",
                }

        # STEP 5: 100% Discrete Integer-Share Defensive / Active Idle Non-PTP ETF Allocation (Close[i-1] sized, no daily churn!)
        tot_nav_d, cur_stk_v_d = nav_prev_close(i)
        free_etf_budget = max(0.0, tot_nav_d - cur_stk_v_d - 3_000.0)
        is_def_regime = (target_stk_cap < 0.85) or (tbf_w > 0)
        entered_def = is_def_regime and (not prev_def)
        prev_def = is_def_regime
        rebal_trigger = (i >= 205) and (
            (i % 15 == 0)
            or entered_def
            or (is_def_regime and sum(ms_pos.values()) == 0 and avail_cash() > 10_000.0)
            or (tbf_w > 0 and ms_pos.get("TLT", 0) > 0)
        )

        if rebal_trigger and free_etf_budget > 5_000.0:
            tgt_w = {sym: 0.0 for sym in ALL_ETFS_V16}
            if is_def_regime:
                rem_w = 1.0
                if tbf_w > 0:
                    w_t = min(1.0, (tot_nav_d * tbf_w) / free_etf_budget)
                    tgt_w["TBF"] = w_t
                    rem_w = max(0.0, 1.0 - w_t)
                if rem_w > 0.01:
                    sc_row = ms_scores[ix].copy()
                    if tbf_w > 0:
                        sc_row[MS_UNI_V16.index("TLT")] = -1.0  # Strict TLT/TBF mutual exclusion!
                    pos_idx = [k for k in np.argsort(-sc_row) if sc_row[k] > 0.0][:2]
                    if pos_idx:
                        tot_v = 0.0
                        for k in pos_idx:
                            v_k = max(0.05, float(ms_vols[ix, k]))
                            wk = min(1.0 / len(pos_idx), (def_vol_cap / len(pos_idx)) / v_k) * rem_w
                            tgt_w[MS_UNI_V16[k]] += wk
                            tot_v += wk
                        tgt_w["SHY"] += max(0.0, rem_w - tot_v)
                    else:
                        tgt_w["SHY"] += rem_w
            else:
                sc_id = idle_scores[ix].copy()
                pos_id = [k for k in np.argsort(-sc_id) if sc_id[k] > 0.0][:2]
                if pos_id:
                    for k in pos_id:
                        tgt_w[IDLE_UNI_V16[k]] = 1.0 / len(pos_id)
                else:
                    tgt_w["SHY"] = 1.0

            for sym in list(ms_pos):
                if not etf_valid[sym][i]:
                    continue
                sh = ms_pos[sym]
                px_h = etf_o[sym][i] * usdhkd[i]
                px_rh = etf_c[sym][ix] * usdhkd[ix] if etf_valid[sym][ix] else px_h
                tgt_sh = int((free_etf_budget * tgt_w.get(sym, 0.0)) // px_rh)
                if sh > tgt_sh and (tgt_sh == 0 or (sh - tgt_sh) * px_rh > max(2000.0, free_etf_budget * 0.10)):
                    sell_sh = sh - tgt_sh
                    gross = sell_sh * px_h
                    fee = cost_fn("US", gross, sell_sh)
                    ms_pos[sym] -= sell_sh
                    if ms_pos[sym] <= 0:
                        del ms_pos[sym]
                    credit_sale(max(0.0, gross - fee), "US", i)

            for sym, w_s in tgt_w.items():
                if w_s <= 0.01 or not etf_valid[sym][i]:
                    continue
                px_h = etf_o[sym][i] * usdhkd[i]
                px_rh = etf_c[sym][ix] * usdhkd[ix] if etf_valid[sym][ix] else px_h
                cur_sh = ms_pos.get(sym, 0)
                tgt_sh = int((free_etf_budget * w_s) // px_rh)
                if tgt_sh > cur_sh and (tgt_sh - cur_sh) * px_rh > max(2000.0, free_etf_budget * 0.10):
                    buy_sh = min(tgt_sh - cur_sh, int(max(0.0, avail_cash() - 300.0) // px_h))
                    while buy_sh > 0:
                        gross = buy_sh * px_h
                        fee = cost_fn("US", gross, buy_sh)
                        if gross + fee <= avail_cash():
                            spend_cash(gross + fee)
                            ms_pos[sym] = cur_sh + buy_sh
                            break
                        buy_sh -= 1

        if ms_pos.get("TLT", 0) > 0 and ms_pos.get("TBF", 0) > 0:
            tlt_tbf_ovl += 1

        # STEP 6: End-of-Day Close[i] Stop / Pyramid / Entry Signal Updates (STRICTLY Close[i] -> Open[i+1]!)
        for j, p in stk_pos.items():
            if not VALID[i, j]:
                continue
            c_px = Close[i, j]
            p["last_px"] = float(c_px)
            p["bars"] += 1
            if c_px > p["hw"]:
                p["hw"] = float(c_px)
            a_now = ATR14[i, j]
            m_ref = mkts[j] if mkts[j] in ctry_mt else "US"
            mt = int(ctry_mt[m_ref][i])
            if not p["scaled"] and not p["pending_part"] and np.isfinite(a_now):
                if c_px >= p["entry_px"] + 1.5 * p["atr0"]:
                    p["pending_part"] = True
                    p["part_exec_i"] = i + 1
                    if not p["pyramided"]:
                        p["pending_pyr"] = True
                        p["pyr_exec_i"] = i + 1
            if np.isfinite(a_now):
                k = 2.0 if mt in (3, 4) else 4.0
                p["stop"] = max(p["stop"], p["hw"] - k * a_now)
            if not p["pending_exit"]:
                if c_px <= p["stop"]:
                    p["pending_exit"] = True
                    p["exit_exec_i"] = i + 1
                    p["exit_reason"] = "STOP"
                elif p["bars"] >= 180:
                    p["pending_exit"] = True
                    p["exit_exec_i"] = i + 1
                    p["exit_reason"] = "MAXHOLD"

        if i + 1 < T and len(stk_pos) < slots:
            cands = []
            for j in range(N_p):
                if j in stk_pos or not VALID[i, j]:
                    continue
                m = mkts[j]
                if m == "EU":
                    continue
                if not (SIG_D3[i, j] or SIG_E[i, j]):
                    continue
                mom = MOM90[i, j]
                if not (np.isfinite(mom) and mom >= 0.12):
                    continue
                mt = int(ctry_mt[m][i]) if m in ctry_mt else 1
                if tickers[j] not in ("3042.HK", "3046.HK", "GLD", "SLV", "GDX", "PDBC", "XLE"):
                    if mt in (3, 6):
                        continue
                    sz_m = 0.50 if mt == 4 else 1.0
                else:
                    sz_m = 1.0
                sig_lbl = "D3-Brk" if SIG_D3[i, j] else "E-Dip"
                m20 = MOM20[i, j] if np.isfinite(MOM20[i, j]) else 0.0
                sc = mom + 0.5 * m20 + (0.05 if SIG_D3[i, j] else 0.0)
                cands.append((sc, j, ATR14[i, j], sz_m, sig_lbl))
            cands.sort(reverse=True)
            for _, j, a_s, sz_m, sig_lbl in cands[: (slots - len(stk_pos))]:
                pend_buy[j] = (a_s, sz_m, sig_lbl)

        # STEP 7: Close[i] Mark-to-Market & 100% Allocation Accounting
        sv_c = sum(p["sh"] * (Close[i, j] if VALID[i, j] else p["last_px"]) * fx_map[mkts[j]][i] for j, p in stk_pos.items())
        tbf_v = ms_pos.get("TBF", 0) * etf_c["TBF"][i] * usdhkd[i] if etf_valid["TBF"][i] else 0.0
        safe_v = sum(sh * etf_c[sym][i] * usdhkd[i] for sym, sh in ms_pos.items() if sym in MS_UNI_V16 and sym != "TBF" and etf_valid[sym][i])
        idle_v = sum(sh * etf_c[sym][i] * usdhkd[i] for sym, sh in ms_pos.items() if sym not in MS_UNI_V16 and etf_valid[sym][i])
        tot_cash_c = settled_cash + tot_unsettled()
        nav_c = tot_cash_c + sv_c + safe_v + tbf_v + idle_v
        eq[i] = nav_c
        if nav_c > 0:
            w_core[i] = sv_c / nav_c
            w_safe[i] = safe_v / nav_c
            w_tbf[i] = tbf_v / nav_c
            w_idle[i] = idle_v / nav_c
            w_cash[i] = tot_cash_c / nav_c
            gr = (sv_c + safe_v + tbf_v + idle_v) / nav_c
            if gr > max_gross:
                max_gross = gr
        if settled_cash < min_cash:
            min_cash = settled_cash

    assert min_cash >= -1e-6, f"Negative cash breach: {min_cash}"
    assert max_gross <= 1.0005, f"Leverage breach: {max_gross}"

    last_i = T - 1
    last_nav = float(eq[last_i])
    open_holdings = []
    for j, p in stk_pos.items():
        c_px = float(Close[last_i, j] if VALID[last_i, j] else p["last_px"])
        fx_now = float(fx_map[mkts[j]][last_i])
        cv = p["sh"] * c_px * fx_now
        pnl = (p["realized_hkd"] + cv) - p["init_cost_hkd"]
        rt = (pnl / p["init_cost_hkd"] * 100.0) if p["init_cost_hkd"] > 0 else 0.0
        open_holdings.append({
            "en": str(CAL[p["entry_i"]].date()), "ex": "OPEN", "tk": tickers[j], "mk": mkts[j],
            "sg": p["sig_lbl"] + ("+PYR" if p["pyramided"] else ""),
            "ep": round(float(p["entry_px"]), 3), "xp": round(c_px, 3),
            "sz": round(float(p["init_cost_hkd"]), 2), "cv": round(float(cv), 2),
            "wt": round(float(cv / max(1.0, last_nav) * 100.0), 2),
            "sh": int(p["sh"]), "st": round(float(p["stop"]), 3),
            "hd": int(p["bars"]), "rt": round(float(rt), 2), "pn": round(float(pnl), 2),
            "rs": "OPEN(BE)" if p["scaled"] else "OPEN",
        })
    open_holdings.sort(key=lambda r: -r["cv"])

    live_etfs = {}
    for sym, sh in ms_pos.items():
        if sh > 0 and etf_valid[sym][last_i]:
            val_h = float(sh * etf_c[sym][last_i] * usdhkd[last_i])
            live_etfs[sym] = {
                "sh": int(sh), "px_usd": round(float(etf_c[sym][last_i]), 2),
                "hkd": round(val_h, 2), "wt_pct": round(val_h / max(1.0, last_nav) * 100.0, 2),
            }

    return {
        "eq": pd.Series(eq, index=CAL),
        "weights": {"core": w_core, "safe": w_safe, "tbf": w_tbf, "idle": w_idle, "cash": w_cash},
        "closed_trades": closed_trades,
        "open_holdings": open_holdings,
        "live_etfs": live_etfs,
        "live_cash_hkd": round(float(settled_cash + tot_unsettled()), 2),
        "live_shy_hkd": round(float(ms_pos.get("SHY", 0) * etf_c["SHY"][last_i] * usdhkd[last_i]), 2),
        "fills_by_mkt": fills_by_mkt,
        "skips_lot_by_mkt": skips_by_mkt,
        "pyr_adds": pyr_n, "reexp_adds": reexp_n, "trim_events": trim_n,
        "tlt_tbf_overlap_days": tlt_tbf_ovl,
        "settle_mode": eff_settle,
        "max_gross": round(float(max_gross), 4),
    }


if __name__ == "__main__":
    from test_components import CAL, DATA, P, COUNTRY_IDX
    from validate_v4_frontier import compute_v4_mtype_custom
    from macro_indicators_study import build_macro_indicators

    real_etfs = V14.load_real_etf_and_fx(CAL)
    for _s in ("TBF", "USDU", "PDBC", "HKD=X"):
        DATA[_s] = real_etfs[_s]
    IND = build_macro_indicators()

    tlt_c = DATA["TLT"]["Close"].reindex(CAL).ffill()
    hyg_c = DATA["HYG"]["Close"].reindex(CAL).ffill()
    ief_c = DATA["IEF"]["Close"].reindex(CAL).ffill()
    usdu_c = DATA["USDU"]["Close"].reindex(CAL).ffill()
    spy_c = DATA["SPY"]["Close"].reindex(CAL).ffill()
    iwm_c = DATA["IWM"]["Close"].reindex(CAL).ffill()
    vix_c = DATA["^VIX"]["Close"].reindex(CAL).ffill()
    ctry_mt = {m: compute_v4_mtype_custom(DATA[idx_sym], ci_thr=54.0, er_thr=0.22) for m, idx_sym in COUNTRY_IDX.items()}
    m_dual_b = (spy_c < spy_c.rolling(200).mean()) & (tlt_c < tlt_c.rolling(200).mean())
    v15_liq = (((tlt_c < tlt_c.rolling(200).mean()) & ((hyg_c / ief_c) < (hyg_c / ief_c).rolling(100).mean()) & (usdu_c > usdu_c.rolling(120).mean())) | m_dual_b).shift(1).fillna(False).to_numpy(dtype=bool)
    v15_t6 = pd.Series(ctry_mt["US"] == 6, index=CAL).shift(1).fillna(False).to_numpy(dtype=bool)
    us_cols = [j for j, m in enumerate(P["mkts"]) if m == "US"]
    c_us, s50_us = P["Close"][:, us_cols], P["SMA50"][:, us_cols]
    v_us = P["VALID"][:, us_cols] & np.isfinite(c_us) & np.isfinite(s50_us) & (s50_us > 0)
    br50_us = pd.Series(((c_us > s50_us) & v_us).sum(axis=1) / np.maximum(1, v_us.sum(axis=1)), index=CAL)
    f_br = (br50_us < 0.50) | (br50_us < br50_us.rolling(20).mean() - 0.08)
    f_iwm = iwm_c < iwm_c.rolling(50).mean()
    f_cred = (hyg_c / ief_c) < (hyg_c / ief_c).rolling(50).mean()
    f_rate = (tlt_c < tlt_c.rolling(200).mean()) & (tlt_c < tlt_c.rolling(50).mean())
    f_vixv = ((vix_c > 18.0) & (vix_c > 1.15 * vix_c.rolling(20).mean())) | (vix_c > 22.0)
    f_spy50 = spy_c < spy_c.rolling(50).mean()
    crack_sc = f_br.astype(int) + f_iwm.astype(int) + f_cred.astype(int) + f_rate.astype(int) + f_vixv.astype(int) + f_spy50.astype(int)
    v15_crack = (crack_sc >= 3).shift(1).fillna(False).to_numpy(dtype=bool)
    v15_stress = (np.asarray(IND["M10_VIX_Stress"], dtype=bool) | v15_crack | v15_liq | v15_t6)

    panels = build_v16_panels(P, DATA, real_etfs, CAL)
    print("=" * 115)
    print("V16-CLEAN IBHK ENGINE BENCHMARK (HK$200,000 START | REAL 3042.HK + REAL 3046.HK POST-2024 | 100% DISCRETE LOTS)")
    print("=" * 115)
    for lbl, pan, kw in [
        ("V16-Apex10-M0 (Fwd 3042+3046, <=1.0x)", panels["btc_eth"], dict(slots=10, t_plus_1_settle=False)),
        ("V16-Apex10-Cash (Fwd 3042+3046, T+1)", panels["btc_eth"], dict(slots=10, t_plus_1_settle=True)),
        ("V16-Apex10-BTC (Fwd 3042 only, M0)", panels["btc"], dict(slots=10, t_plus_1_settle=False)),
        ("V16-Apex10-Strict (0% Pre-2024 Crypto, M0)", panels["strict"], dict(slots=10, t_plus_1_settle=False)),
        ("V16-Apex10-M0 (2x IBHK Cost Stress)", panels["btc_eth"], dict(slots=10, t_plus_1_settle=False, cost_mult=2.0)),
    ]:
        res = run_v16_ibhk_engine(pan, DATA, real_etfs, CAL, IND, v15_liq, v15_t6, v15_crack, v15_stress, ctry_mt, **kw)
        m = V14.compute_v14_honest_metrics(res["eq"], DATA["SHY"]["Close"])
        # Also check partial 2015!
        y15 = (float(res["eq"].loc[res["eq"].index.year == 2015].iloc[-1]) / float(res["eq"].iloc[0]) - 1.0) * 100.0
        n_pos = sum(1 for v in m["yearly"].values() if v > 0) + (1 if y15 > 0 else 0)
        n_sh1 = sum(1 for y, v in m["yearly_sh_rf3"].items() if int(y) >= 2016 and v >= 1.0)
        print(f"  {lbl:42s} | CAGR {m['cagr']:5.1f}% | DD {m['dd']:6.2f}% | Sh3 {m['sh_rf3']:.2f} (Sh0 {m['sh252']:.2f}, OOS {m['sh_oos_rf3']:.2f}) | 360d {m['win360']:5.1f}% | Yrs+ {n_pos}/12 | Sh>1 {n_sh1}/11 | 2015 {y15:+5.1f}% | WY {m['worst_yr']:+5.1f}% | End HK${res['eq'].iloc[-1]/1e6:.2f}M")
        print("    All Yrs:", f"2015:{y15:+5.1f}% " + " ".join(f"{y}:{v:+5.1f}%" for y, v in m["yearly"].items()))
        print("    Yr Sh3 :", "           " + " ".join(f"{y}:{m['yearly_sh_rf3'][y]:+5.2f} " for y in m["yearly"]))
