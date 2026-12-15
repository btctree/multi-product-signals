"""Antigravity V14-Clean IBHK Engine (100% Real Market Data, Zero-PTP, Real Board Lots, Zero bfill).

Addresses every P0, P1, and P2 finding from Claude's independent V13 audit (2026-12-14):
  1. ZERO pre-launch BTC-USD relabeling: uses real HKEX `3042.HK` OHLC from 2024-04-30+ only.
  2. ZERO synthetic TBF: uses real Yahoo Finance `TBF` (2015-01-02 -> 2026-12-11, total return).
  3. ZERO IRS Section 1446(f) PTP tax risk: `DefMS14-NonPTP` uses 100% 1940-Act / Grantor Trust ETFs
     (`GLD`, `SLV`, `PDBC`, `TLT`, `TBF`, `USDU`, `SHY` — `UUP`/`DBC`/`USO` completely removed).
  4. ZERO TLT/TBF self-offset: `TLT` is strictly excluded from `DefMS14-NonPTP` when `CPI Hot -> TBF` is ON.
  5. ZERO `.bfill()` look-ahead vectors anywhere (`ffill()` + explicit causal validity mask only).
  6. Real historical `USD/HKD` (`HKD=X`) and `USD/JPY` (`USDJPY=X`) FX rates (no hardcoded 7.80).
  7. Real single-account IBKR HK integer board lots (`US=1`, `JP=100`, `HK=hk_lot_size`, `3042.HK=100`),
     plus both Active-Trim and Zero-Trim Cash-Safe (`Halt-New-Entries` Discrete Tiers 100/60/30/0) modes.
  8. True NAV-to-NAV yearly returns (Dec 31 -> Dec 31), `sqrt(252)` Excess Sharpe (`rf=SHY` & `rf=3%`),
     and a 100% Zero-Survivorship Pure-ETF model (`0` individual stocks).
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


def hk_lot_size(px_hkd: float) -> int:
    """Realistic HKEX board lot heuristic by share price (HKD)."""
    if px_hkd >= 200.0:
        return 100
    if px_hkd >= 50.0:
        return 100
    if px_hkd >= 10.0:
        return 200
    if px_hkd >= 2.0:
        return 500
    return 1000


def ibkr_hk_trade_cost_hkd(mkt: str, gross_hkd: float, shares: int, is_crypto_etf: bool = False) -> float:
    """Realistic IBKR Hong Kong tiered commission + statutory levies + market slippage (one side, HKD)."""
    if gross_hkd <= 0:
        return 0.0
    if is_crypto_etf:
        # HKEX spot BTC ETF (3042.HK): stamp-exempt ETF, 0.08% comm (min HK$18) + ~0.0085% levies + 20bps spread/slip
        comm = max(18.0, gross_hkd * 0.0008)
        levy = gross_hkd * 0.000085
        slip = gross_hkd * 0.0020
        return comm + levy + slip
    if mkt == "US":
        # IBKR Tiered US: max(USD 0.35, 0.0035/sh) capped at 1% + ~5bps slippage
        comm = min(gross_hkd * 0.01, max(0.35 * 7.80, shares * 0.0035 * 7.80))
        slip = gross_hkd * 0.0005
        return comm + slip
    if mkt == "JP":
        # IBKR JP: max(JPY 80, 0.08%) + ~8bps slippage
        comm = max(80.0 * 0.055, gross_hkd * 0.0008)
        slip = gross_hkd * 0.0008
        return comm + slip
    # HK stock: max(HK$18, 0.08%) + 0.10% stamp duty + 0.0085% levies + 10bps slippage
    comm = max(18.0, gross_hkd * 0.0008)
    stamp = gross_hkd * 0.001085
    slip = gross_hkd * 0.0010
    return comm + stamp + slip


def load_real_csv(name: str) -> pd.DataFrame:
    p = REAL_ETF_DIR / f"{name}.csv"
    if not p.exists():
        raise FileNotFoundError(f"Missing required real market CSV: {p}")
    df = pd.read_csv(p, index_col=0, parse_dates=True).sort_index()
    return df


def load_real_etf_and_fx(CAL: pd.DatetimeIndex) -> dict:
    """Load real Yahoo Finance OHLC for TBF, USDU, PDBC, 3042.HK, HKD=X (strictly ffill only, ZERO bfill)."""
    out = {}
    for sym, fname in (("TBF", "TBF"), ("USDU", "USDU"), ("PDBC", "PDBC"), ("3042.HK", "3042.HK"), ("HKD=X", "HKD_X")):
        df = load_real_csv(fname)
        out[sym] = df
    # Align FX series strictly with ffill() + causal fallback (no bfill!)
    hkdx = out["HKD=X"]["Close"].reindex(CAL).ffill()
    if hkdx.isna().any():
        # Historical pre-start fallback only if bar 0 is before 2015-01-01 (here HKD_X starts 2015-01-01)
        hkdx = hkdx.fillna(7.7520)
    out["HKD_RATE"] = hkdx
    return out


def build_panel_real_3042(P_base: dict, CAL: pd.DatetimeIndex, real_3042_df: pd.DataFrame) -> dict:
    """Append real HKEX 3042.HK (2024-04-30+ ONLY, zero pre-launch BTC-USD) to stock panel P_base."""
    T = len(CAL)
    P_out = {}
    for k, v in P_base.items():
        if isinstance(v, np.ndarray):
            P_out[k] = v.copy()
        elif isinstance(v, list):
            P_out[k] = list(v)
        else:
            P_out[k] = v

    c_r = real_3042_df["Close"].reindex(CAL)
    o_r = real_3042_df["Open"].reindex(CAL)
    h_r = real_3042_df["High"].reindex(CAL)
    l_r = real_3042_df["Low"].reindex(CAL)
    tr_r = pd.concat([(h_r - l_r), (h_r - c_r.shift(1)).abs(), (l_r - c_r.shift(1)).abs()], axis=1).max(axis=1)
    atr_r = tr_r.rolling(14).mean()
    s50_r = c_r.rolling(50).mean()
    m90_r = c_r.pct_change(90)
    hi20_r = c_r.rolling(20).max().shift(1)
    d3_r = (c_r > hi20_r) & (c_r > s50_r) & (m90_r >= 0.12)
    e_r = (c_r > s50_r) & (c_r < c_r.rolling(5).mean()) & (c_r > c_r.shift(1)) & (m90_r >= 0.12)
    val_r = np.isfinite(c_r.to_numpy(float)) & np.isfinite(o_r.to_numpy(float)) & np.isfinite(atr_r.to_numpy(float))

    def _app_col(arr, col):
        return np.column_stack([arr, col.reshape(T, 1)])

    P_out["tickers"].append("3042.HK")
    P_out["mkts"].append("HK")
    if "blocked_eu" in P_out:
        if isinstance(P_out["blocked_eu"], np.ndarray):
            P_out["blocked_eu"] = np.append(P_out["blocked_eu"], False)
        elif isinstance(P_out["blocked_eu"], list):
            P_out["blocked_eu"].append(False)
    if "costs" in P_out and isinstance(P_out["costs"], np.ndarray):
        P_out["costs"] = np.append(P_out["costs"], 0.0040)
    if "N" in P_out:
        P_out["N"] = len(P_out["tickers"])

    P_out["Close"] = _app_col(P_out["Close"], c_r.to_numpy(float))
    P_out["Open"] = _app_col(P_out["Open"], o_r.to_numpy(float))
    P_out["ATR14"] = _app_col(P_out["ATR14"], atr_r.to_numpy(float))
    P_out["SMA50"] = _app_col(P_out["SMA50"], s50_r.to_numpy(float))
    P_out["MOM90"] = _app_col(P_out["MOM90"], m90_r.to_numpy(float))
    P_out["VALID"] = _app_col(P_out["VALID"], val_r)
    P_out["SIG_D3"] = _app_col(P_out["SIG_D3"], d3_r.fillna(False).to_numpy(bool))
    P_out["SIG_E"] = _app_col(P_out["SIG_E"], e_r.fillna(False).to_numpy(bool))
    # Fill any extra 2D matrix columns in P_base safely with NaN/False so shape matches
    for k, v in list(P_out.items()):
        if isinstance(v, np.ndarray) and v.ndim == 2 and v.shape[1] == P_base["Close"].shape[1]:
            fill_val = False if v.dtype == bool else np.nan
            P_out[k] = _app_col(v, np.full(T, fill_val, dtype=v.dtype))
    return P_out


def build_defms14_nonptp(DATA: dict, real_etfs: dict, CAL: pd.DatetimeIndex,
                         cpi_hot_l1: np.ndarray, start_hkd: float = 150_000.0,
                         vol_cap: float = 0.14, rebal_every: int = 10, cost_bp: float = 10.0,
                         return_weights: bool = False):
    """V14 100% Real Non-PTP Vol-Capped Defensive MacroSafe (0% Equity, 0% PTP, 0% TLT/TBF clash).

    Universe: GLD, SLV, PDBC (real), TLT, TBF (real), USDU (real) + SHY (safe buffer).
    All 7 ETFs are 1940-Act or Grantor Trust (0% IRS Section 1446(f) PTP withholding risk).
    Strictly causal (.shift(1)), zero bfill(), and blocks TLT whenever CPI Hot -> TBF is active.
    """
    uni = ["GLD", "SLV", "PDBC", "TLT", "TBF", "USDU"]
    px_map = {
        "GLD": DATA["GLD"]["Close"],
        "SLV": DATA["SLV"]["Close"],
        "TLT": DATA["TLT"]["Close"],
        "SHY": DATA["SHY"]["Close"],
        "PDBC": real_etfs["PDBC"]["Close"],
        "TBF": real_etfs["TBF"]["Close"],
        "USDU": real_etfs["USDU"]["Close"],
    }
    df = pd.DataFrame({t: px_map[t].reindex(CAL).ffill() for t in uni + ["SHY"]})
    rets = df.pct_change().fillna(0.0)
    mom = 0.5 * df[uni].pct_change(20) + 0.5 * df[uni].pct_change(60)
    sma50 = df[uni].rolling(50).mean()
    vol20 = (rets[uni].rolling(20).std() * np.sqrt(252.0)).clip(lower=0.05)
    sc = (mom / vol20).where((df[uni] > sma50) & (mom > 0)).shift(1)
    vol_l1 = vol20.shift(1).fillna(0.12)
    cpi_arr = np.asarray(cpi_hot_l1, dtype=bool)

    n = len(CAL)
    eq = np.empty(n, dtype=np.float64)
    eq[0] = float(start_hkd)
    w_cur = {t: 0.0 for t in uni + ["SHY"]}
    w_cur["SHY"] = 1.0
    w_hist = [{"SHY": 100.0}] if return_weights else None

    for i in range(1, n):
        must_evict_tlt = bool(cpi_arr[i] and w_cur.get("TLT", 0.0) > 0.0)
        if i % rebal_every == 0 or must_evict_tlt:
            row = sc.iloc[i].dropna()
            if cpi_arr[i] and "TLT" in row.index:
                row = row.drop("TLT")
            w_new = {t: 0.0 for t in uni + ["SHY"]}
            if len(row) > 0:
                picks = row.nlargest(2).index.tolist()
                tot = 0.0
                for t in picks:
                    wv = min(1.0 / len(picks), (vol_cap / len(picks)) / float(vol_l1[t].iloc[i]))
                    w_new[t] = wv
                    tot += wv
                w_new["SHY"] = max(0.0, 1.0 - tot)
            else:
                w_new["SHY"] = 1.0
            turn = 0.5 * sum(abs(w_new[t] - w_cur[t]) for t in w_cur)
            tc = turn * 2.0 * (cost_bp / 10_000.0)
            w_cur = w_new
        else:
            tc = 0.0
        day_r = sum(w_cur[t] * float(rets[t].iloc[i]) for t in w_cur if w_cur[t] > 0)
        eq[i] = eq[i - 1] * (1.0 + day_r - tc)
        if return_weights:
            w_hist.append({t: round(float(wv) * 100.0, 1) for t, wv in w_cur.items() if wv > 0.005})
    ser = pd.Series(eq, index=CAL)
    return (ser, w_hist) if return_weights else ser


def apply_real_tbf_overlay(eq_in: pd.Series, real_tbf_close: pd.Series, mask_l1,
                           weight: float = 0.35, cost_bp: float = 10.0) -> pd.Series:
    """Strictly causal overlay shifting `weight` into REAL Yahoo Finance TBF when mask_l1[i] is True."""
    rc = eq_in.pct_change().fillna(0.0).to_numpy()
    rtbf = real_tbf_close.reindex(eq_in.index).ffill().pct_change().fillna(0.0).to_numpy()
    m = np.asarray(mask_l1, dtype=bool)
    n = len(rc)
    eq = np.empty(n, dtype=float)
    eq[0] = float(eq_in.iloc[0])
    w_prev = 0.0
    for i in range(1, n):
        w = weight if m[i] else 0.0
        tc = abs(w - w_prev) * 2.0 * (cost_bp / 10_000.0)
        eq[i] = eq[i - 1] * (1.0 + (1.0 - w) * rc[i] + w * rtbf[i] - tc)
        w_prev = w
    return pd.Series(eq, index=eq_in.index)


def apply_causal_vt_clean(eq_port: pd.Series, eq_safe: pd.Series,
                          target_vol: float = 0.22, lb: int = 20, min_w: float = 0.45,
                          deadband: float = 0.08, cost_bp: float = 10.0, return_w: bool = False):
    """Strictly causal 20d Vol-Target (<= 1.0x) with clean warmup (w=1.0, vol=NaN for first lb+1 bars)."""
    rp = eq_port.pct_change().fillna(0.0).to_numpy()
    rs = eq_safe.pct_change().fillna(0.0).to_numpy()
    rvol = pd.Series(rp).rolling(lb).std().shift(1).to_numpy() * np.sqrt(252.0)
    n = len(rp)
    eq = np.empty(n, dtype=float)
    eq[0] = float(eq_port.iloc[0])
    w_arr = np.ones(n, dtype=float)
    w_cur = 1.0
    for i in range(1, n):
        if i <= lb or not np.isfinite(rvol[i]):
            tc = 0.0
            w_cur = 1.0
        else:
            w_tgt = float(np.clip(target_vol / max(0.05, rvol[i]), min_w, 1.0))
            if abs(w_tgt - w_cur) >= deadband:
                tc = abs(w_tgt - w_cur) * 2.0 * (cost_bp / 10_000.0)
                w_cur = w_tgt
            else:
                tc = 0.0
        w_arr[i] = w_cur
        eq[i] = eq[i - 1] * (1.0 + w_cur * rp[i] + (1.0 - w_cur) * rs[i] - tc)
    ser = pd.Series(eq, index=eq_port.index)
    return (ser, w_arr, rvol) if return_w else ser


def run_v14_ibhk_live_engine(
    P_real: dict, DATA: dict, real_etfs: dict, CAL: pd.DatetimeIndex,
    IND: dict, v10_liq: np.ndarray, v10_t6: np.ndarray, v13_crack: np.ndarray,
    ctry_mt: dict, r_etf14: np.ndarray,
    start_hkd: float = 150_000.0, mode: str = "trim",
    target_vol: float = 0.22, min_vt_w: float = 0.45, asym_sizing: bool = True,
):
    """V14 Single-Account IBKR HK Real-Lot Live Engine (100% Real ETFs, Real FX, Zero bfill, Zero PTP).

    mode:
      - 'trim': active board-lot trimming when portfolio stock weight exceeds shield cap + 10% deadband.
      - 'halt_discrete': Discrete shield tiers (100/60/30/0) + HALT NEW ENTRIES ONLY (0 mid-trade trims,
        eliminating daily board-lot resizing & pure Cash-account Good Faith Violation risk!).
    """
    T = len(CAL)
    VALID = P_real["VALID"]
    Open, Close = P_real["Open"], P_real["Close"]
    ATR14, MOM90 = P_real["ATR14"], P_real["MOM90"]
    SIG_E, SIG_D3 = P_real["SIG_E"], P_real["SIG_D3"]
    mkts, tickers = P_real["mkts"], P_real["tickers"]
    N_p = Close.shape[1]

    # Real FX (strictly ffill only, ZERO bfill!)
    usdhkd = real_etfs["HKD_RATE"].to_numpy(float)
    usdjpy_s = DATA["USDJPY=X"]["Close"].reindex(CAL).ffill() if "USDJPY=X" in DATA else pd.Series(145.0, index=CAL)
    usdjpy = usdjpy_s.fillna(120.0).to_numpy(float)
    fx_hkd_by_mkt = {
        "US": usdhkd,
        "HK": np.ones(T, dtype=float),
        "JP": usdhkd / np.maximum(50.0, usdjpy),
    }
    vix_arr = DATA["^VIX"]["Close"].reindex(CAL).ffill().fillna(15.0).to_numpy(float)

    # 100% Real Non-PTP Defensive ETF Open/Close (strictly ffill only, ZERO bfill!)
    ms_uni = ["GLD", "SLV", "PDBC", "TLT", "TBF", "USDU"]
    raw_etf_dfs = {
        "GLD": DATA["GLD"], "SLV": DATA["SLV"], "TLT": DATA["TLT"], "SHY": DATA["SHY"],
        "PDBC": real_etfs["PDBC"], "TBF": real_etfs["TBF"], "USDU": real_etfs["USDU"],
    }
    ms_c = {k: raw_etf_dfs[k]["Close"].reindex(CAL).ffill().to_numpy(float) for k in ms_uni + ["SHY"]}
    ms_o = {k: raw_etf_dfs[k]["Open"].reindex(CAL).ffill().to_numpy(float) for k in ms_uni + ["SHY"]}
    ms_valid = {k: np.isfinite(ms_c[k]) & np.isfinite(ms_o[k]) & (ms_c[k] > 0) & (ms_o[k] > 0) for k in ms_uni + ["SHY"]}

    ms_scores = np.full((T, len(ms_uni)), -1.0)
    ms_vols = np.full((T, len(ms_uni)), 0.15)
    for k_i, sym in enumerate(ms_uni):
        s_ser = pd.Series(ms_c[sym])
        m_sc = (0.50 * s_ser.pct_change(20) + 0.50 * s_ser.pct_change(60)).fillna(-1.0)
        abv = (s_ser > s_ser.rolling(50).mean()).fillna(False)
        v20 = (s_ser.pct_change().rolling(20).std() * np.sqrt(252.0)).fillna(0.15).clip(0.05, 1.0)
        ms_scores[:, k_i] = np.where((m_sc > 0.0) & abv & ms_valid[sym], m_sc / v20, -1.0)
        ms_vols[:, k_i] = v20.to_numpy()

    m_vix = np.asarray(IND["M10_VIX_Stress"], dtype=bool)
    m_cpi = np.asarray(IND["M16_FRED_CPI_Hot"], dtype=bool)
    tlt_s200 = pd.Series(ms_c["TLT"]).rolling(200).mean().to_numpy()

    cash, idle_etf14 = float(start_hkd), 0.0
    stk_pos, ms_pos, pend_buy = {}, {}, {}
    eq = np.empty(T, dtype=float)
    w_core_arr = np.zeros(T, dtype=float)
    w_safe_arr = np.zeros(T, dtype=float)
    w_tbf_arr = np.zeros(T, dtype=float)
    w_idle_arr = np.zeros(T, dtype=float)
    w_cash_arr = np.zeros(T, dtype=float)
    etf_hist = []
    max_gross = 0.0
    cur_vt_w = 1.0
    slots = 10

    closed_trades = []
    fills_by_mkt = {"US": 0, "JP": 0, "HK": 0}
    skips_lot_by_mkt = {"US": 0, "JP": 0, "HK": 0}
    trim_events = 0

    import v17_clean_engine as V17
    hk_lots = V17.load_hk_board_lots()
    for j in range(N_p):
        if mkts[j] == "HK" and tickers[j] not in V17.CRYPTO_HKEX_SYMS:
            if tickers[j] not in hk_lots or int(hk_lots[tickers[j]]) <= 0:
                raise KeyError(f"G7 Safety Guard: HK ticker '{tickers[j]}' missing from official data/hk_board_lots.json!")

    def get_lot(j, o_px):
        if tickers[j] in V17.CRYPTO_HKEX_SYMS:
            return 100  # Real HKEX 3042.HK board lot = 100 shares!
        m = mkts[j]
        if m == "US":
            return 1
        if m == "JP":
            return 100
        return int(hk_lots[tickers[j]])

    def nav_open(i):
        sv = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_hkd_by_mkt[mkts[j]][i] for j, p in stk_pos.items())
        mv = sum(sh * ms_o[sym][i] * usdhkd[i] for sym, sh in ms_pos.items() if ms_valid[sym][i])
        return cash + idle_etf14 + sv + mv

    def pull_idle(need, i):
        nonlocal cash, idle_etf14
        if need <= 0:
            return
        if idle_etf14 > 0:
            pull = min(idle_etf14, need / 0.999)
            idle_etf14 -= pull
            cash += max(0.0, pull * 0.999)
            need -= max(0.0, pull * 0.999)
        if need > 0:
            for sym in list(ms_pos):
                if need <= 0:
                    break
                sh = ms_pos.get(sym, 0)
                if sh <= 0 or not ms_valid[sym][i]:
                    continue
                px_h = ms_o[sym][i] * usdhkd[i]
                s_sh = min(sh, int(np.ceil(need / max(1.0, px_h))))
                gross = s_sh * px_h
                fee = ibkr_hk_trade_cost_hkd("US", gross, s_sh)
                ms_pos[sym] -= s_sh
                if ms_pos[sym] <= 0:
                    del ms_pos[sym]
                cash += max(0.0, gross - fee)
                need -= max(0.0, gross - fee)

    for i in range(T):
        if i > 0 and idle_etf14 > 0:
            idle_etf14 *= (1.0 + r_etf14[i])

        # 1. Execute pending stock exits / partial profit takes at Open[i]
        for j in list(stk_pos):
            if not VALID[i, j]:
                continue
            p = stk_pos[j]
            o_px, c_px = Open[i, j], Close[i, j]
            fx_now = fx_hkd_by_mkt[mkts[j]][i]
            is_btc = (tickers[j] == "3042.HK")
            p["last_px"] = c_px

            if p["pending_exit"] and i >= p["exit_exec_i"]:
                gross = p["sh"] * o_px * fx_now
                fee = ibkr_hk_trade_cost_hkd(mkts[j], gross, int(p["sh"]), is_crypto_etf=is_btc)
                net_proc = max(0.0, gross - fee)
                cash += net_proc
                pnl = (p["realized_hkd"] + net_proc) - p["init_cost_hkd"]
                ret_pct = (pnl / p["init_cost_hkd"] * 100.0) if p["init_cost_hkd"] > 0 else 0.0
                closed_trades.append({
                    "en": str(CAL[p["entry_i"]].date()),
                    "ex": str(CAL[i].date()),
                    "tk": tickers[j],
                    "mk": mkts[j],
                    "sg": p["sig_lbl"],
                    "ep": round(float(p["entry_px"]), 3),
                    "xp": round(float(o_px), 3),
                    "sz": round(float(p["init_cost_hkd"]), 2),
                    "sh": int(p["init_sh"]),
                    "hd": int(p["bars"]),
                    "rt": round(float(ret_pct), 2),
                    "pn": round(float(pnl), 2),
                    "rs": p["exit_reason"],
                })
                del stk_pos[j]
                continue

            if p["pending_part"] and i >= p["part_exec_i"] and not p["scaled"]:
                lot = get_lot(j, o_px)
                sh_sell = int((p["sh"] * 0.20) // lot) * lot
                if sh_sell > 0 and (p["sh"] - sh_sell) >= lot:
                    gross = sh_sell * o_px * fx_now
                    fee = ibkr_hk_trade_cost_hkd(mkts[j], gross, int(sh_sell), is_crypto_etf=is_btc)
                    net_p = max(0.0, gross - fee)
                    cash += net_p
                    p["realized_hkd"] += net_p
                    p["sh"] -= sh_sell
                p["scaled"] = True
                p["pending_part"] = False
                p["stop"] = max(p["stop"], p["entry_px"] * 1.005)

            p["bars"] += 1
            if c_px > p["hw"]:
                p["hw"] = c_px
            a_now = ATR14[i, j]
            m_ref = mkts[j] if mkts[j] in ctry_mt else "US"
            mt = int(ctry_mt[m_ref][i])
            if not p["scaled"] and not p["pending_part"] and np.isfinite(a_now):
                if c_px >= p["entry_px"] + 1.5 * p["atr0"]:
                    p["pending_part"] = True
                    p["part_exec_i"] = i + 1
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

        # 2. Strictly causal shield & vol target using Close[i-1] ONLY!
        if i >= 205:
            r_win = pd.Series(eq[i - 21 : i]).pct_change().dropna()
            p_vol = float(r_win.std() * np.sqrt(252.0)) if len(r_win) >= 10 else target_vol
            w_vt_raw = float(np.clip(target_vol / max(0.05, p_vol), min_vt_w, 1.0))
            if abs(w_vt_raw - cur_vt_w) >= 0.08:
                cur_vt_w = w_vt_raw
            tbf_w = 0.35 if (m_cpi[i] and np.isfinite(tlt_s200[i - 1]) and ms_c["TLT"][i - 1] < tlt_s200[i - 1]) else 0.0
            if mode == "halt_discrete":
                cnt = int(m_vix[i]) + int(v10_liq[i]) + int(v10_t6[i]) + int(v13_crack[i])
                tier_w = (1.0, 0.60, 0.30, 0.0)[min(3, cnt)]
                target_stk_cap = cur_vt_w * tier_w * (1.0 - tbf_w)
            else:
                w_sh = (0.50 if m_vix[i] else 1.0) * (0.65 if v10_liq[i] else 1.0) * (0.65 if v10_t6[i] else 1.0) * (0.55 if v13_crack[i] else 1.0)
                if tbf_w > 0:
                    w_sh *= (1.0 - tbf_w)
                target_stk_cap = cur_vt_w * w_sh
        else:
            target_stk_cap, tbf_w = 1.0, 0.0

        # 3. Active shield trimming (only in 'trim' mode; 'halt_discrete' does 0 mid-trade trims!)
        if mode == "trim":
            tot_nav_o = nav_open(i)
            cur_stk_v = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_hkd_by_mkt[mkts[j]][i] for j, p in stk_pos.items())
            if tot_nav_o > 0 and (cur_stk_v / tot_nav_o) > target_stk_cap + 0.10:
                ex_f = 1.0 - (target_stk_cap / (cur_stk_v / tot_nav_o))
                for j in list(stk_pos):
                    if not VALID[i, j]:
                        continue
                    p = stk_pos[j]
                    o_px = Open[i, j]
                    fx_now = fx_hkd_by_mkt[mkts[j]][i]
                    is_btc = (tickers[j] == "3042.HK")
                    lot = get_lot(j, o_px)
                    sh_t = int((p["sh"] * ex_f) // lot) * lot
                    if sh_t > 0:
                        gross = sh_t * o_px * fx_now
                        fee = ibkr_hk_trade_cost_hkd(mkts[j], gross, int(sh_t), is_crypto_etf=is_btc)
                        net_t = max(0.0, gross - fee)
                        cash += net_t
                        p["realized_hkd"] += net_t
                        p["sh"] -= sh_t
                        trim_events += 1
                        if p["sh"] < lot:
                            pnl = p["realized_hkd"] - p["init_cost_hkd"]
                            ret_pct = (pnl / p["init_cost_hkd"] * 100.0) if p["init_cost_hkd"] > 0 else 0.0
                            closed_trades.append({
                                "en": str(CAL[p["entry_i"]].date()),
                                "ex": str(CAL[i].date()),
                                "tk": tickers[j], "mk": mkts[j], "sg": p["sig_lbl"],
                                "ep": round(float(p["entry_px"]), 3), "xp": round(float(o_px), 3),
                                "sz": round(float(p["init_cost_hkd"]), 2), "sh": int(p["init_sh"]),
                                "hd": int(p["bars"]), "rt": round(float(ret_pct), 2),
                                "pn": round(float(pnl), 2), "rs": "SHIELD_TRIM",
                            })
                            del stk_pos[j]

        # 4. Execute pending stock buys at Open[i] with STRICT INTEGER BOARD LOTS
        if pend_buy:
            tot_nav_o = nav_open(i)
            cur_stk_v = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_hkd_by_mkt[mkts[j]][i] for j, p in stk_pos.items())
            stk_rem = max(0.0, tot_nav_o * target_stk_cap - cur_stk_v)
            for j in list(pend_buy):
                a_sig, sz_mult, sig_lbl = pend_buy.pop(j)
                if not VALID[i, j] or len(stk_pos) >= slots or j in stk_pos or stk_rem < 2000.0:
                    continue
                o_px = Open[i, j]
                m = mkts[j]
                fx_now = fx_hkd_by_mkt[m][i]
                is_btc = (tickers[j] == "3042.HK")
                if not (np.isfinite(o_px) and o_px > 0 and np.isfinite(a_sig)):
                    continue
                target = min(tot_nav_o * 0.13, (tot_nav_o / slots) * sz_mult, stk_rem)
                lot = get_lot(j, o_px)
                lot_cost = lot * o_px * fx_now
                if lot_cost > target * 1.05:
                    skips_lot_by_mkt[m] += 1
                    continue
                sh = int(target // lot_cost) * lot
                if sh < lot:
                    skips_lot_by_mkt[m] += 1
                    continue
                gross = sh * o_px * fx_now
                fee = ibkr_hk_trade_cost_hkd(m, gross, int(sh), is_crypto_etf=is_btc)
                if gross + fee > cash:
                    pull_idle((gross + fee) - cash, i)
                if gross + fee > cash:
                    continue
                cash -= (gross + fee)
                stk_rem -= gross
                fills_by_mkt[m] += 1
                stk_pos[j] = {
                    "sh": int(sh), "init_sh": int(sh), "init_cost_hkd": float(gross + fee),
                    "realized_hkd": 0.0, "entry_i": i, "sig_lbl": sig_lbl,
                    "entry_px": float(o_px), "last_px": float(o_px),
                    "atr0": float(a_sig), "hw": float(o_px), "stop": float(o_px - 4.0 * a_sig),
                    "bars": 0, "scaled": False,
                    "pending_part": False, "part_exec_i": -1,
                    "pending_exit": False, "exit_exec_i": -1, "exit_reason": "",
                }

        # 5. Real single-account 100% Non-PTP Defensive ETF allocation (every 10d, shield activation, TLT eviction, or >10% idle cash during stress)
        tot_nav_o_chk = nav_open(i)
        excess_stress_cash = bool(target_stk_cap < 0.85 and tot_nav_o_chk > 0 and (cash / tot_nav_o_chk) > 0.12)
        if i >= 205 and (i % 10 == 0 or (target_stk_cap < 0.85 and sum(ms_pos.values()) == 0) or (tbf_w > 0 and ms_pos.get("TLT", 0) > 0) or excess_stress_cash):
            tot_nav_o = tot_nav_o_chk
            cur_stk_v = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_hkd_by_mkt[mkts[j]][i] for j, p in stk_pos.items())
            def_budget = max(0.0, tot_nav_o - cur_stk_v) if mode == "halt_discrete" else max(0.0, tot_nav_o * (1.0 - target_stk_cap))
            if def_budget > 5000.0:
                if idle_etf14 > 0:
                    cur_def_v = cash + sum(sh * ms_o[sym][i] * usdhkd[i] for sym, sh in ms_pos.items() if ms_valid[sym][i])
                    need_f = max(0.0, def_budget - cur_def_v)
                    if need_f > 0:
                        pull_idle(min(need_f, idle_etf14), i)
                tgt_w = {sym: 0.0 for sym in ms_uni + ["SHY"]}
                rem_w = 1.0
                if tbf_w > 0 and def_budget > 0:
                    w_t = min(1.0, (tot_nav_o * tbf_w) / def_budget)
                    tgt_w["TBF"] = w_t
                    rem_w = max(0.0, 1.0 - w_t)
                if rem_w > 0.01:
                    sc_row = ms_scores[i - 1].copy()
                    if tbf_w > 0:
                        sc_row[ms_uni.index("TLT")] = -1.0  # Strict TLT/TBF mutual exclusion!
                    pos_idx = [k for k in np.argsort(-sc_row) if sc_row[k] > 0.0][:2]
                    if pos_idx:
                        tot_v = 0.0
                        for k in pos_idx:
                            v_k = max(0.05, float(ms_vols[i - 1, k]))
                            wk = min(1.0 / len(pos_idx), (0.14 / len(pos_idx)) / v_k) * rem_w
                            tgt_w[ms_uni[k]] += wk
                            tot_v += wk
                        tgt_w["SHY"] += max(0.0, rem_w - tot_v)
                    else:
                        tgt_w["SHY"] += rem_w
                # Sell excess ETF shares
                for sym in list(ms_pos):
                    if not ms_valid[sym][i]:
                        continue
                    sh = ms_pos[sym]
                    px_h = ms_o[sym][i] * usdhkd[i]
                    tgt_sh = int((def_budget * tgt_w.get(sym, 0.0)) // px_h)
                    if sh > tgt_sh:
                        sell_sh = sh - tgt_sh
                        gross = sell_sh * px_h
                        fee = ibkr_hk_trade_cost_hkd("US", gross, sell_sh)
                        ms_pos[sym] -= sell_sh
                        if ms_pos[sym] <= 0:
                            del ms_pos[sym]
                        cash += max(0.0, gross - fee)
                # Buy target ETF shares
                for sym, w_s in tgt_w.items():
                    if w_s <= 0.01 or not ms_valid[sym][i]:
                        continue
                    px_h = ms_o[sym][i] * usdhkd[i]
                    cur_sh = ms_pos.get(sym, 0)
                    tgt_sh = int((def_budget * w_s) // px_h)
                    if tgt_sh > cur_sh:
                        buy_sh = min(tgt_sh - cur_sh, int(max(0.0, cash - 200.0) // px_h))
                        if buy_sh > 0:
                            gross = buy_sh * px_h
                            fee = ibkr_hk_trade_cost_hkd("US", gross, buy_sh)
                            if gross + fee <= cash:
                                cash -= (gross + fee)
                                ms_pos[sym] = cur_sh + buy_sh
        elif target_stk_cap >= 0.99 and ms_pos:
            for sym in list(ms_pos):
                if not ms_valid[sym][i]:
                    continue
                sh = ms_pos.pop(sym)
                gross = sh * ms_o[sym][i] * usdhkd[i]
                fee = ibkr_hk_trade_cost_hkd("US", gross, sh)
                cash += max(0.0, gross - fee)

        # Sweep excess idle cash into MultiETF-VT14 only in calm/full-equity windows
        if cash > 10_000.0 and target_stk_cap >= 0.90:
            sw = cash - 2_000.0
            cash -= sw
            idle_etf14 += sw * 0.999

        # 6. End-of-day Close[i] signal generation for Open[i+1]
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
                if tickers[j] != "3042.HK":
                    if mt in (3, 4, 6):
                        continue
                    if asym_sizing:
                        sz_m = 1.25 if (mt == 1 and vix_arr[i] < 18.0) else (0.60 if (mt in (2, 5) or vix_arr[i] > 22.0) else 1.0)
                    else:
                        sz_m = 1.0
                else:
                    sz_m = 1.0
                sig_lbl = "D3-Brk" if SIG_D3[i, j] else "E-Dip"
                cands.append((mom + (0.05 if SIG_D3[i, j] else 0.0), j, ATR14[i, j], sz_m, sig_lbl))
            cands.sort(reverse=True)
            for _, j, a_s, sz_m, sig_lbl in cands[: (slots - len(stk_pos))]:
                pend_buy[j] = (a_s, sz_m, sig_lbl)

        # 7. Close[i] Mark-to-Market & 100% allocation accounting
        sv_c = sum(p["sh"] * (Close[i, j] if VALID[i, j] else p["last_px"]) * fx_hkd_by_mkt[mkts[j]][i] for j, p in stk_pos.items())
        tbf_v = ms_pos.get("TBF", 0) * ms_c["TBF"][i] * usdhkd[i] if ms_valid["TBF"][i] else 0.0
        safe_v = sum(sh * ms_c[sym][i] * usdhkd[i] for sym, sh in ms_pos.items() if sym != "TBF" and ms_valid[sym][i])
        nav_c = cash + idle_etf14 + sv_c + safe_v + tbf_v
        eq[i] = nav_c
        if nav_c > 0:
            w_core_arr[i] = sv_c / nav_c
            w_safe_arr[i] = safe_v / nav_c
            w_tbf_arr[i] = tbf_v / nav_c
            w_idle_arr[i] = idle_etf14 / nav_c
            w_cash_arr[i] = cash / nav_c
            gross_r = (sv_c + safe_v + tbf_v + idle_etf14) / nav_c
            if gross_r > max_gross:
                max_gross = gross_r
            snap_e = {}
            for sym, sh_s in ms_pos.items():
                if sh_s > 0 and ms_valid[sym][i]:
                    wp = (sh_s * ms_c[sym][i] * usdhkd[i]) / nav_c * 100.0
                    if wp >= 0.15:
                        snap_e[sym] = round(float(wp), 1)
            if idle_etf14 / nav_c * 100.0 >= 0.15:
                snap_e["MultiETF-VT14"] = round(float(idle_etf14 / nav_c * 100.0), 1)
            etf_hist.append(snap_e)
        else:
            etf_hist.append({})

    # Build final live open holdings (100% integer board lots!)
    last_i = T - 1
    last_nav = float(eq[last_i])
    open_holdings = []
    for j, p in stk_pos.items():
        c_px = float(Close[last_i, j] if VALID[last_i, j] else p["last_px"])
        fx_now = float(fx_hkd_by_mkt[mkts[j]][last_i])
        cv = p["sh"] * c_px * fx_now
        pnl = (p["realized_hkd"] + cv) - p["init_cost_hkd"]
        rt = (pnl / p["init_cost_hkd"] * 100.0) if p["init_cost_hkd"] > 0 else 0.0
        open_holdings.append({
            "en": str(CAL[p["entry_i"]].date()), "ex": "OPEN", "tk": tickers[j], "mk": mkts[j],
            "sg": p["sig_lbl"] + ("+P20" if p["scaled"] else ""),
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
        if sh > 0 and ms_valid[sym][last_i]:
            val_h = float(sh * ms_c[sym][last_i] * usdhkd[last_i])
            live_etfs[sym] = {
                "sh": int(sh), "px_usd": round(float(ms_c[sym][last_i]), 2),
                "hkd": round(val_h, 2), "wt_pct": round(val_h / max(1.0, last_nav) * 100.0, 2),
            }

    return {
        "eq": pd.Series(eq, index=CAL),
        "weights": {
            "core": w_core_arr, "safe": w_safe_arr, "tbf": w_tbf_arr,
            "idle": w_idle_arr, "cash": w_cash_arr,
        },
        "closed_trades": closed_trades,
        "open_holdings": open_holdings,
        "live_etfs": live_etfs,
        "etf_hist": etf_hist,
        "live_cash_hkd": round(float(cash), 2),
        "live_idle_hkd": round(float(idle_etf14), 2),
        "fills_by_mkt": fills_by_mkt,
        "skips_lot_by_mkt": skips_lot_by_mkt,
        "trim_events": trim_events,
        "max_gross": round(float(max_gross), 4),
    }


def run_v14_pure_etf_zero_surv(
    DATA: dict, real_etfs: dict, CAL: pd.DatetimeIndex,
    IND: dict, v10_liq: np.ndarray, v10_t6: np.ndarray, v13_crack_etf: np.ndarray,
    eq_def_nonptp: pd.Series, start_hkd: float = 150_000.0,
):
    """V14-PureETF-ZeroSurv: 100% Zero-Survivorship Liquid Non-PTP ETF Portfolio (0 Individual Stocks!).

    Core: Monthly Top-3 trend-following 1940-Act US ETFs from broad liquid core
    (SPY, QQQ, XLK, SMH, XLE, XLF, XLV, XLI, XLU, XLY, XLP, XLB, GDX, EWJ, EFA, EEM — all > SMA200),
    protected by V14 ETF-Only MacroCrack + VIX/Liq/T6/CPI-Real-TBF + DefMS14-NonPTP + Causal VT18.
    ZERO stock panel, ZERO PTPs, ZERO pre-launch instruments, 100% IBKR HK Basic legal!
    """
    core_uni = [t for t in ("SPY", "QQQ", "XLK", "SMH", "XLE", "XLF", "XLV", "XLI", "XLU", "XLY", "XLP", "XLB", "GDX", "EWJ", "EFA", "EEM") if t in DATA]
    df = pd.DataFrame({t: DATA[t]["Close"].reindex(CAL).ffill() for t in core_uni + ["SHY"]})
    rets = df.pct_change().fillna(0.0)
    mom = 0.25 * df[core_uni].pct_change(21) + 0.25 * df[core_uni].pct_change(63) + 0.25 * df[core_uni].pct_change(126) + 0.25 * df[core_uni].pct_change(252)
    sma200 = df[core_uni].rolling(200).mean()
    vol60 = (rets[core_uni].rolling(60).std() * np.sqrt(252.0)).clip(lower=0.06)
    sc = (mom / vol60).where((df[core_uni] > sma200) & (mom > 0)).shift(1)

    n = len(CAL)
    months = CAL.to_period("M")
    eq_core = np.empty(n, dtype=float)
    eq_core[0] = float(start_hkd)
    w_cur = {t: 0.0 for t in core_uni + ["SHY"]}
    w_cur["SHY"] = 1.0
    for i in range(1, n):
        if i == 1 or months[i] != months[i - 1]:
            row = sc.iloc[i].dropna()
            w_new = {t: 0.0 for t in core_uni + ["SHY"]}
            if len(row) > 0:
                picks = row.nlargest(3).index.tolist()
                for t in picks:
                    w_new[t] = 1.0 / len(picks)
            else:
                w_new["SHY"] = 1.0
            turn = 0.5 * sum(abs(w_new[t] - w_cur[t]) for t in w_cur)
            tc = turn * 2.0 * (10.0 / 10_000.0)
            w_cur = w_new
        else:
            tc = 0.0
        eq_core[i] = eq_core[i - 1] * (1.0 + sum(w_cur[t] * float(rets[t].iloc[i]) for t in w_cur if w_cur[t] > 0) - tc)

    ser_core = pd.Series(eq_core, index=CAL)
    # Apply V14 ETF-Only Shield + Real TBF + Clean VT18 -> DefMS14-NonPTP
    from macro_indicators_study import apply_macro_overlay
    s = apply_macro_overlay(ser_core, eq_def_nonptp, IND["M10_VIX_Stress"], mode="to_etf", weight=0.50)
    s = apply_macro_overlay(s, eq_def_nonptp, v10_liq, mode="to_etf", weight=0.35)
    s = apply_macro_overlay(s, eq_def_nonptp, v10_t6, mode="to_etf", weight=0.35)
    s = apply_macro_overlay(s, eq_def_nonptp, v13_crack_etf, mode="to_etf", weight=0.45)
    s = apply_real_tbf_overlay(s, real_etfs["TBF"]["Close"], IND["M16_FRED_CPI_Hot"], weight=0.35)
    eq_final, w_vt, vol_vt = apply_causal_vt_clean(s, eq_def_nonptp, target_vol=0.18, lb=20, min_w=0.45, return_w=True)
    return eq_final, ser_core, w_cur, w_vt, vol_vt


def compute_v14_honest_metrics(nav: pd.Series, shy_close: pd.Series) -> dict:
    """Honest institutional metrics: True NAV-to-NAV yearly returns, sqrt(252) Excess Sharpe (rf=SHY & 3%), calendar 360d."""
    s = nav.dropna()
    yrs = (s.index[-1] - s.index[0]).days / 365.25
    cagr = ((s.iloc[-1] / s.iloc[0]) ** (1.0 / yrs) - 1.0) * 100.0
    dd = ((s / s.cummax()) - 1.0).min() * 100.0
    r = s.pct_change().dropna()
    r_shy = shy_close.reindex(r.index).ffill().pct_change().fillna(0.0)
    sh252 = float((r.mean() / r.std()) * np.sqrt(252.0)) if r.std() > 0 else 0.0
    ex_shy = r - r_shy
    sh_shy = float((ex_shy.mean() / ex_shy.std()) * np.sqrt(252.0)) if ex_shy.std() > 0 else 0.0
    ex_3 = r - 0.03 / 252.0
    sh_rf3 = float((ex_3.mean() / ex_3.std()) * np.sqrt(252.0)) if ex_3.std() > 0 else 0.0

    split = pd.Timestamp("2021-01-01")
    s_is, s_os = s[s.index < split], s[s.index >= split]
    cagr_is = ((s_is.iloc[-1] / s_is.iloc[0]) ** (365.25 / (s_is.index[-1] - s_is.index[0]).days) - 1.0) * 100.0
    cagr_os = ((s_os.iloc[-1] / s_os.iloc[0]) ** (365.25 / (s_os.index[-1] - s_os.index[0]).days) - 1.0) * 100.0
    r_is, r_os = r[r.index < split], r[r.index >= split]
    sh_is_rf3 = float(((r_is - 0.03 / 252.0).mean() / (r_is - 0.03 / 252.0).std()) * np.sqrt(252.0))
    sh_os_rf3 = float(((r_os - 0.03 / 252.0).mean() / (r_os - 0.03 / 252.0).std()) * np.sqrt(252.0))

    cal_nav = s.asfreq("D").ffill()
    r360 = (cal_nav / cal_nav.shift(360) - 1.0).loc["2016-03-01":].dropna()
    r180 = (cal_nav / cal_nav.shift(180) - 1.0).loc["2016-03-01":].dropna()
    w18 = s.loc["2018-10-01":"2019-07-31"]
    dd18 = float(((w18 / w18.cummax()) - 1.0).min() * 100.0)
    ret18 = float((w18.iloc[-1] / w18.iloc[0] - 1.0) * 100.0)

    # True NAV-to-NAV yearly returns & sqrt(252) Excess Sharpe (rf=3%)
    yearly, yearly_sh, yearly_sh_rf3 = {}, {}, {}
    for y in range(2016, 2027):
        prev = s[s.index.year < y]
        cur = s[s.index.year == y]
        if len(prev) > 0 and len(cur) > 0:
            yearly[str(y)] = round((float(cur.iloc[-1]) / float(prev.iloc[-1]) - 1.0) * 100.0, 1)
            ry = pd.concat([prev.iloc[[-1]], cur]).pct_change().dropna()
            yearly_sh[str(y)] = round(float((ry.mean() / ry.std()) * np.sqrt(252.0)) if ry.std() > 0 else 0.0, 2)
            ey = ry - 0.03 / 252.0
            yearly_sh_rf3[str(y)] = round(float((ey.mean() / ey.std()) * np.sqrt(252.0)) if ey.std() > 0 else 0.0, 2)

    return {
        "end_hkd": round(float(s.iloc[-1]), 2),
        "cagr": round(float(cagr), 2),
        "cagr_is": round(float(cagr_is), 2),
        "cagr_oos": round(float(cagr_os), 2),
        "dd": round(float(dd), 2),
        "sh252": round(sh252, 2),
        "sh_shy": round(sh_shy, 2),
        "sh_rf3": round(sh_rf3, 2),
        "sh_is_rf3": round(sh_is_rf3, 2),
        "sh_oos_rf3": round(sh_os_rf3, 2),
        "win360": round(float((r360 > 0).mean() * 100.0), 1),
        "worst360": round(float(r360.min() * 100.0), 1),
        "win180": round(float((r180 > 0).mean() * 100.0), 1),
        "worst180": round(float(r180.min() * 100.0), 1),
        "dd_2018_2019": round(dd18, 2),
        "ret_2018_2019": round(ret18, 2),
        "worst_yr": round(min(yearly.values()), 1),
        "yr_wins": sum(1 for v in yearly.values() if v > 0),
        "yr_tot": len(yearly),
        "yearly": yearly,
        "yearly_sh252": yearly_sh,
        "yearly_sh_rf3": yearly_sh_rf3,
    }


if __name__ == "__main__":
    from test_components import CAL, DATA, P, COUNTRY_IDX, SECTOR_ETFS, COUNTRY_ETFS, COMMOD_ETFS, run_macro_etf_rotation
    from validate_v4_frontier import compute_v4_mtype_custom
    from macro_indicators_study import build_macro_indicators, apply_macro_overlay
    from engine.refresh_live_report import run_v5_full_trace

    real_etfs = load_real_etf_and_fx(CAL)
    IND = build_macro_indicators()
    etf_base = SECTOR_ETFS + COUNTRY_ETFS + COMMOD_ETFS
    safe_uni = ("TLT", "IEF", "TIP", "SHY", "UUP", "GLD")
    _, eq_etf14 = run_macro_etf_rotation(
        etf_base, safe_havens=safe_uni, top_k=4, rebal_freq="M",
        score_type="13612_vol", vol_target=0.14, cost_bp=10, delay_days=1,
    )
    r_etf14 = eq_etf14.pct_change().fillna(0.0).to_numpy()

    tlt_c = DATA["TLT"]["Close"].reindex(CAL).ffill()
    hyg_c = DATA["HYG"]["Close"].reindex(CAL).ffill()
    ief_c = DATA["IEF"]["Close"].reindex(CAL).ffill()
    uup_c = real_etfs["USDU"]["Close"].reindex(CAL).ffill()  # Use REAL Non-PTP USDU for USD trend too!
    spy_c = DATA["SPY"]["Close"].reindex(CAL).ffill()
    iwm_c = DATA["IWM"]["Close"].reindex(CAL).ffill()
    vix_c = DATA["^VIX"]["Close"].reindex(CAL).ffill()
    ctry_mt = {m: compute_v4_mtype_custom(DATA[idx_sym], ci_thr=54.0, er_thr=0.22) for m, idx_sym in COUNTRY_IDX.items()}
    us_mt = ctry_mt["US"]

    m_liq_qt = (tlt_c < tlt_c.rolling(200).mean()) & ((hyg_c / ief_c) < (hyg_c / ief_c).rolling(100).mean()) & (uup_c > uup_c.rolling(120).mean())
    m_dual_b = (spy_c < spy_c.rolling(200).mean()) & (tlt_c < tlt_c.rolling(200).mean())
    v10_liq = (m_liq_qt | m_dual_b).shift(1).fillna(False).to_numpy(dtype=bool)
    v10_t6 = pd.Series(us_mt == 6, index=CAL).shift(1).fillna(False).to_numpy(dtype=bool)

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
    f_usd = uup_c > uup_c.rolling(100).mean()
    v13_crack = (f_br & f_iwm & (f_rate | f_cred) & (f_usd | f_spy50 | f_vixv)).shift(1).fillna(False).to_numpy(dtype=bool)
    v13_crack_etf = (f_iwm & (f_rate | f_cred) & (f_usd | f_spy50 | f_vixv)).shift(1).fillna(False).to_numpy(dtype=bool)

    eq_def_nonptp, w_hist_nonptp = build_defms14_nonptp(DATA, real_etfs, CAL, IND["M16_FRED_CPI_Hot"], return_weights=True)
    P_real = build_panel_real_3042(P, CAL, real_etfs["3042.HK"])

    # 1. V14-Live-IBHK (Real Single-Account Integer Board Lots, Active Trim)
    res_live_150 = run_v14_ibhk_live_engine(P_real, DATA, real_etfs, CAL, IND, v10_liq, v10_t6, v13_crack, ctry_mt, r_etf14, start_hkd=150_000.0, mode="trim")
    res_live_500 = run_v14_ibhk_live_engine(P_real, DATA, real_etfs, CAL, IND, v10_liq, v10_t6, v13_crack, ctry_mt, r_etf14, start_hkd=500_000.0, mode="trim")
    # 2. V14-Live-CashSafe (Real Single-Account Integer Lots, Discrete Tiers 100/60/30/0, 0 Mid-Trade Trims!)
    res_halt_150 = run_v14_ibhk_live_engine(P_real, DATA, real_etfs, CAL, IND, v10_liq, v10_t6, v13_crack, ctry_mt, r_etf14, start_hkd=150_000.0, mode="halt_discrete")
    res_halt_500 = run_v14_ibhk_live_engine(P_real, DATA, real_etfs, CAL, IND, v10_liq, v10_t6, v13_crack, ctry_mt, r_etf14, start_hkd=500_000.0, mode="halt_discrete")
    # 3. V14-PureETF-ZeroSurv (100% Zero-Survivorship Liquid Non-PTP ETFs, 0 Individual Stocks!)
    eq_etf_zs, eq_etf_raw, w_etf_live, _, _ = run_v14_pure_etf_zero_surv(DATA, real_etfs, CAL, IND, v10_liq, v10_t6, v13_crack_etf, eq_def_nonptp)
    # 4. V14-Overlay-Ref (Uncapped Fractional Reference with Real ETFs / Real 3042.HK — for transparent gap comparison)
    v12_kw = dict(slots=10, drop_eu=True, gate_policy="G7_ASYM_SIZE", tighten_stop_t34=2.0, K=4.0, K_tight=None, tighten_at_atr=None, max_hold=180, partial_frac=0.20, partial_at_atr=1.5, partial_be_buf=0.005, partial_move_be=True, sig_mode="D3_E", min_mom=0.12)
    eq_ov_raw, _, _, _, _ = run_v5_full_trace(P_real, r_etf14, cap_hkd=None, **v12_kw)
    s_ov = apply_macro_overlay(eq_ov_raw, eq_def_nonptp, IND["M10_VIX_Stress"], mode="to_etf", weight=0.50)
    s_ov = apply_macro_overlay(s_ov, eq_def_nonptp, v10_liq, mode="to_etf", weight=0.35)
    s_ov = apply_macro_overlay(s_ov, eq_def_nonptp, v10_t6, mode="to_etf", weight=0.35)
    s_ov = apply_macro_overlay(s_ov, eq_def_nonptp, v13_crack, mode="to_etf", weight=0.45)
    s_ov = apply_real_tbf_overlay(s_ov, real_etfs["TBF"]["Close"], IND["M16_FRED_CPI_Hot"], weight=0.35)
    eq_v14_ov = apply_causal_vt_clean(s_ov, eq_def_nonptp, target_vol=0.22, lb=20, min_w=0.45)

    shy_c = DATA["SHY"]["Close"]
    print("=" * 105)
    print("V14-CLEAN IBHK BENCHMARK (100% REAL TBF/USDU/PDBC/3042.HK/HKD=X, ZERO PTP, ZERO BFILL, TRUE NAV YRS)")
    print("=" * 105)
    for nm, ser, extra in [
        ("V14-Live-IBHK HK$150k (Real Lots, Trim)", res_live_150["eq"], f"Tr={len(res_live_150['closed_trades'])} Skips={res_live_150['skips_lot_by_mkt']} Trims={res_live_150['trim_events']}"),
        ("V14-Live-IBHK HK$500k (Real Lots, Trim)", res_live_500["eq"], f"Tr={len(res_live_500['closed_trades'])} Skips={res_live_500['skips_lot_by_mkt']} Trims={res_live_500['trim_events']}"),
        ("V14-Live-CashSafe HK$150k (0 Trims, 0 GFV)", res_halt_150["eq"], f"Tr={len(res_halt_150['closed_trades'])} Skips={res_halt_150['skips_lot_by_mkt']} Trims=0"),
        ("V14-Live-CashSafe HK$500k (0 Trims, 0 GFV)", res_halt_500["eq"], f"Tr={len(res_halt_500['closed_trades'])} Skips={res_halt_500['skips_lot_by_mkt']} Trims=0"),
        ("V14-PureETF-ZeroSurv (0 Stocks, 100% Non-PTP)", eq_etf_zs, f"LiveCore={[k for k,v in w_etf_live.items() if v>0.01]} DefMS={w_hist_nonptp[-1]}"),
        ("V14-Overlay-Ref (Uncapped Fractional Pre-Lot)", eq_v14_ov, "Research reference only"),
    ]:
        m = compute_v14_honest_metrics(ser, shy_c)
        print(f"  {nm:46s} | CAGR={m['cagr']:5.1f}% | DD={m['dd']:6.2f}% | Sh252={m['sh252']:.2f} | Sh(SHY)={m['sh_shy']:.2f} | Sh(rf3)={m['sh_rf3']:.2f} (OOS={m['sh_oos_rf3']:.2f}) | 360d={m['win360']:5.1f}% | 18-19={m['dd_2018_2019']:6.2f}% | WstYr={m['worst_yr']:+5.1f}% | {extra}")
    print("\nLive 2026-12-11 V14-Live-IBHK (HK$150k) ETFs:", res_live_150["live_etfs"])
    print("Live 2026-12-11 V14-Live-IBHK (HK$150k) Open Stocks:", [(r["tk"], r["mk"], r["sh"], r["cv"]) for r in res_live_150["open_holdings"]])
    print("Live 2026-12-11 V14-Live-CashSafe (HK$500k) ETFs:", res_halt_500["live_etfs"])
    print("Live 2026-12-11 V14-Live-CashSafe (HK$500k) Open Stocks:", [(r["tk"], r["mk"], r["sh"], r["cv"]) for r in res_halt_500["open_holdings"]])
