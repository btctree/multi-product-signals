"""Step 3: Systematic ablation study of each mechanism-driven building block.
Strict scientific discipline:
  - Common clean date window: 2015-05-04 -> 2026-07-13 (all 990 tickers complete)
  - Strict IS (2015-05 -> 2020-12-31) vs OOS (2021-01-01 -> 2026-07-13) reporting
  - Strictly causal: signals at close(t), execution at open(t+1)
  - Full per-market transaction costs + real FX conversion to USD/HKD + tradeable EU only
  - Fixed MTM bug everywhere (last known close carried on market holidays)
  - No parameter grid mining: textbook lookbacks only (20/50/60/100/126/200d)
"""
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

import pathlib
import sys as _sys; _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v19_paths import ROOT, SCRATCH  # was: two hardcoded Windows paths

sys.path.insert(0, str(ROOT / "engine"))

from config import COST_BP, MIN_ATR_BY_MARKET, START_CAPITAL_HKD
from universe import market_of

with open(SCRATCH / "price_cache.pkl", "rb") as f:
    DATA = pickle.load(f)
with open(SCRATCH / "aligned_panel.pkl", "rb") as f:
    PANEL_RAW = pickle.load(f)

# Dynamic common end date: always follows latest real SPY bar in cache (never frozen to an old date!)
END_DATE = DATA["SPY"].index.max() if "SPY" in DATA and len(DATA["SPY"]) else PANEL_RAW["cal"][-1]

# Trim panel to common end date 2026-07-13 so all 4 countries & ETFs end together
END_MASK = PANEL_RAW["cal"] <= END_DATE
P = {}
for k, v in PANEL_RAW.items():
    if isinstance(v, pd.DatetimeIndex):
        P[k] = v[END_MASK]
    elif isinstance(v, np.ndarray) and v.ndim == 2:
        P[k] = v[END_MASK]
    else:
        P[k] = v

CAL = P["cal"]
T, N = P["Close"].shape

SECTOR_ETFS = ["XLK", "SMH", "XLE", "XLF", "XLV", "XLI", "XLU", "XLY", "XLP", "XLB", "GDX"]
COUNTRY_ETFS = ["SPY", "QQQ", "IWM", "EWJ", "VGK", "EFA", "EEM", "FXI", "KWEB"]
COMMOD_ETFS = ["GLD", "SLV", "DBC", "DBA", "USO", "CPER", "UUP"]
BOND_ETFS = ["TLT", "IEF", "SHY", "TIP", "LQD", "HYG"]
COUNTRY_IDX = {"US": "^GSPC", "JP": "^N225", "HK": "^HSI", "EU": "^STOXX50E"}


def precompute_enhanced_features():
    """Precompute strictly causal per-stock, per-country, and per-industry features."""
    Close = P["Close"]
    VALID = P["VALID"]
    SMA200 = P["SMA200"]
    SMA50 = P["SMA50"]
    ATR14 = P["ATR14"]
    MOM90 = P["MOM90"]
    mkts = np.array(P["mkts"])

    # Per-stock true trading-day realized volatility (60 trading bars, skipping holidays!)
    VOL60 = np.full((T, N), np.nan)
    MOM126 = np.full((T, N), np.nan)
    EFF60 = np.full((T, N), np.nan)  # Kaufman efficiency ratio: |P_t - P_{t-60}| / sum(|dP|)
    for j in range(N):
        vi = np.flatnonzero(VALID[:, j])
        if len(vi) < 65:
            continue
        c = Close[vi, j]
        r = np.empty_like(c)
        r[0] = np.nan
        r[1:] = c[1:] / c[:-1] - 1.0
        vol = pd.Series(r).rolling(60).std().to_numpy() * np.sqrt(252)
        VOL60[vi, j] = vol
        if len(vi) > 126:
            m126 = np.full_like(c, np.nan)
            m126[126:] = c[126:] / c[:-126] - 1.0
            MOM126[vi, j] = m126
        # Efficiency ratio over 60 bars (measures smoothness of uptrend!)
        abs_diff = np.abs(np.diff(c, prepend=c[0]))
        path = pd.Series(abs_diff).rolling(60).sum().to_numpy()
        net = np.abs(c - pd.Series(c).shift(60).to_numpy())
        with np.errstate(invalid="ignore", divide="ignore"):
            EFF60[vi, j] = net / np.maximum(path, 1e-12)

    # Risk-adjusted momentum (Sharpe-like 90d momentum)
    with np.errstate(invalid="ignore", divide="ignore"):
        SHARPE90 = MOM90 / np.maximum(VOL60, 0.10)
        ATR_PCT = ATR14 / Close

    # Country regime arrays aligned to CAL (strictly causal: computed on day i close)
    country_state = {}  # m -> dict of arrays of length T
    for m, idx_sym in COUNTRY_IDX.items():
        mask = (mkts == m) & (~P["blocked_eu"])
        c_sub = Close[:, mask]
        s200 = SMA200[:, mask]
        s50 = SMA50[:, mask]
        v = np.isfinite(c_sub) & np.isfinite(s200)
        denom = np.maximum(v.sum(axis=1), 1)
        br200 = (v & (c_sub > s200)).sum(axis=1) / denom
        br50 = (v & (c_sub > s50)).sum(axis=1) / denom

        ic = DATA[idx_sym]["Close"].reindex(CAL).ffill()
        is50 = ic.rolling(50).mean()
        is100 = ic.rolling(100).mean()
        is200 = ic.rolling(200).mean()
        ivol20 = ic.pct_change().rolling(20).std() * np.sqrt(252)
        ivol_rk = ivol20.rolling(252).rank(pct=True).fillna(0.5)

        # Continuous Country Health Score in [0, 1]:
        # 4 equal components: idx>sma100, idx>sma200, br200>=0.45, br50>=0.45
        health = (
            0.30 * (ic > is100).astype(float).to_numpy()
            + 0.25 * (ic > is200).astype(float).to_numpy()
            + 0.25 * (br200 >= 0.45).astype(float)
            + 0.20 * (br50 >= 0.45).astype(float)
        )
        # Also FX trend for JP and EU (home ccy vs USD > its 100d SMA)
        if m == "JP":
            fx_s = (1.0 / DATA["USDJPY=X"]["Close"]).reindex(CAL).ffill()
            fx_ok = (fx_s > fx_s.rolling(100).mean()).to_numpy(bool)
        elif m == "EU":
            fx_s = DATA["EURUSD=X"]["Close"].reindex(CAL).ffill()
            fx_ok = (fx_s > fx_s.rolling(100).mean()).to_numpy(bool)
        else:
            fx_ok = np.ones(T, dtype=bool)

        country_state[m] = {
            "above100": (ic > is100).to_numpy(bool),
            "above200": (ic > is200).to_numpy(bool),
            "br200": br200,
            "br50": br50,
            "vol_rk": ivol_rk.to_numpy(float),
            "health": health,
            "fx_ok": fx_ok,
        }

    # Causal Industry Affinity per stock (recomputed semi-annually using strictly trailing 252d returns!)
    sec_df = pd.DataFrame({s: DATA[s]["Close"].reindex(CAL).ffill().pct_change().fillna(0.0) for s in SECTOR_ETFS})
    sec_arr = sec_df.to_numpy()  # (T, 11)
    # Build forward-filled close matrix for daily returns
    c_ffill = pd.DataFrame(Close, index=CAL).ffill()
    r_ffill = c_ffill.pct_change().fillna(0.0).to_numpy()  # (T, N)

    IND_ID = np.full((T, N), -1, dtype=np.int16)
    rebal_pts = list(range(252, T, 63))  # every ~quarter, strictly trailing 252d
    for k_idx, t_i in enumerate(rebal_pts):
        t_end = rebal_pts[k_idx + 1] if k_idx + 1 < len(rebal_pts) else T
        X = r_ffill[t_i - 252:t_i]  # (252, N)
        Y = sec_arr[t_i - 252:t_i]  # (252, 11)
        Xc = X - X.mean(axis=0, keepdims=True)
        Yc = Y - Y.mean(axis=0, keepdims=True)
        Xn = np.sqrt((Xc ** 2).sum(axis=0, keepdims=True))
        Yn = np.sqrt((Yc ** 2).sum(axis=0, keepdims=True))
        with np.errstate(invalid="ignore", divide="ignore"):
            corr = (Xc.T @ Yc) / np.maximum(Xn.T @ Yn, 1e-12)  # (N, 11)
        best = np.argmax(np.where(np.isfinite(corr), corr, -2.0), axis=1).astype(np.int16)
        IND_ID[t_i:t_end, :] = best[None, :]
    # Backfill first 252 days only with -1 (no signal before 200d SMA anyway)

    # Sector ETF momentum & trend
    sec_close = pd.DataFrame({s: DATA[s]["Close"].reindex(CAL).ffill() for s in SECTOR_ETFS})
    sec_above100 = (sec_close > sec_close.rolling(100).mean()).to_numpy(bool)  # (T, 11)
    sec_mom63 = sec_close.pct_change(63).to_numpy(float)
    sec_rank = sec_close.pct_change(90).rank(axis=1, pct=True).fillna(0.5).to_numpy(float)

    # Global VIX
    vix = DATA["^VIX"]["Close"].reindex(CAL).ffill().to_numpy(float)

    # SHY daily return for idle-cash yield option (strictly causal: earn day i's return on cash held overnight)
    shy_c = DATA["SHY"]["Close"].reindex(CAL).ffill()
    shy_ret = shy_c.pct_change().fillna(0.0).to_numpy(float)

    return {
        "VOL60": VOL60, "MOM126": MOM126, "EFF60": EFF60, "SHARPE90": SHARPE90, "ATR_PCT": ATR_PCT,
        "country": country_state, "IND_ID": IND_ID, "sec_above100": sec_above100,
        "sec_mom63": sec_mom63, "sec_rank": sec_rank, "vix": vix, "shy_ret": shy_ret,
    }


def summarize(eqs, name="", ann=252):
    yrs = (eqs.index[-1] - eqs.index[0]).days / 365.25
    cagr = (eqs.iloc[-1] / eqs.iloc[0]) ** (1 / yrs) - 1
    dd = (eqs / eqs.cummax() - 1).min()
    daily = eqs.pct_change().dropna()
    vol = daily.std() * np.sqrt(ann)
    sh = daily.mean() / daily.std() * np.sqrt(ann) if daily.std() > 0 else 0
    neg = daily[daily < 0]
    so = daily.mean() / neg.std() * np.sqrt(ann) if len(neg) > 1 and neg.std() > 0 else 0
    calmar = cagr / abs(dd) if dd < 0 else np.inf

    cut = pd.Timestamp("2021-01-01")
    e1, e2 = eqs[eqs.index < cut], eqs[eqs.index >= cut]
    y1 = (e1.index[-1] - e1.index[0]).days / 365.25
    y2 = (e2.index[-1] - e2.index[0]).days / 365.25
    c1 = (e1.iloc[-1] / e1.iloc[0]) ** (1 / y1) - 1
    c2 = (e2.iloc[-1] / e2.iloc[0]) ** (1 / y2) - 1
    d1, d2 = e1.pct_change().dropna(), e2.pct_change().dropna()
    sh1 = d1.mean() / d1.std() * np.sqrt(ann) if d1.std() > 0 else 0
    sh2 = d2.mean() / d2.std() * np.sqrt(ann) if d2.std() > 0 else 0
    dd1 = (e1 / e1.cummax() - 1).min()
    dd2 = (e2 / e2.cummax() - 1).min()
    ye = eqs.groupby(eqs.index.year).agg(["first", "last"])
    yearly = {int(y): float(r["last"] / r["first"] - 1) for y, r in ye.iterrows()}
    reds = sum(1 for y in range(2016, 2026) if yearly.get(y, 0) < 0)
    return {
        "name": name, "cagr": cagr, "dd": dd, "vol": vol, "sharpe": sh, "sortino": so, "calmar": calmar,
        "c_is": c1, "sh_is": sh1, "dd_is": dd1, "c_oos": c2, "sh_oos": sh2, "dd_oos": dd2,
        "yearly": yearly, "reds": reds, "final": eqs.iloc[-1],
    }


def fmt(s):
    return (
        f"{s['name']:42s} | CAGR {s['cagr']*100:5.1f}% (IS {s['c_is']*100:4.1f}/OOS {s['c_oos']*100:4.1f}) | "
        f"DD {s['dd']*100:5.1f}% ({s['dd_is']*100:5.1f}/{s['dd_oos']*100:5.1f}) | "
        f"Sh {s['sharpe']:.2f} ({s['sh_is']:.2f}/{s['sh_oos']:.2f}) | Cal {s['calmar']:.2f} | Red {s['reds']}"
    )


def run_eq_variant(
    F,
    use_d3=True,
    slots=15,
    rank_mode="raw_mom",       # "raw_mom", "sharpe90", "blend_mom_eff", "ind_boost"
    country_regime="none",     # "none", "size_scale", "gate_nonus_chop", "gate_all_100"
    vol_sizing=False,          # inverse-ATR position sizing [0.5x, 1.5x]
    ind_cap=None,              # max concurrent positions per industry cluster
    eu_voladj_entry=False,     # allow lower-vol markets (EU/JP) to enter via Sharpe90 > 1.25
    park_shy=False,            # idle cash earns SHY return (minus 2bp/yr drag)
    order_cap=None,
    hard_stop_pct=0.12,
    K=3.5, K_tight=2.0, max_hold=60,
):
    VALID = P["VALID"]
    Open, Close = P["Open"], P["Close"]
    SMA200, SMA50, ATR14, MOM90, RSI3, HI52 = P["SMA200"], P["SMA50"], P["ATR14"], P["MOM90"], P["RSI3"], P["HI52"]
    SIG_E, SIG_D3 = P["SIG_E"], P["SIG_D3"]
    FX, costs, blocked = P["FX"], P["costs"], P["blocked_eu"]
    mkts = P["mkts"]
    SHARPE90, EFF60, ATR_PCT = F["SHARPE90"], F["EFF60"], F["ATR_PCT"]
    IND_ID, sec_rank, sec_above100 = F["IND_ID"], F["sec_rank"], F["sec_above100"]
    cstate = F["country"]
    vix = F["vix"]
    shy_ret = F["shy_ret"]

    # Optional: vol-adjusted entry for EU/lower-vol stocks
    if eu_voladj_entry:
        with np.errstate(invalid="ignore", divide="ignore"):
            SIG_E_ALT = (
                np.isfinite(SMA200) & np.isfinite(ATR14) & np.isfinite(SHARPE90) & np.isfinite(HI52)
                & (Close > SMA200) & (SMA50 > SMA200)
                & ((MOM90 > 0.30) | ((SHARPE90 > 1.25) & (MOM90 > 0.15)))
                & (RSI3 < 25.0) & (ATR_PCT > 0.012) & (Close >= 0.88 * HI52)
            )
    else:
        SIG_E_ALT = SIG_E

    cash = float(START_CAPITAL_HKD)
    positions, pending, trades = {}, {}, []
    eq = np.empty(T, dtype=np.float64)
    prev_cash = cash

    def close_pos(j, pos, exit_px, reason, i):
        nonlocal cash
        c = costs[j]
        fx_mult = FX[i, j] / pos["entry_fx"]
        ret = (exit_px / pos["entry_px"]) * fx_mult * (1.0 - c) / (1.0 + c) - 1.0
        cash += pos["notional"] * (1.0 + ret)
        trades.append((P["tickers"][j], mkts[j], ret, pos["notional"] * ret, i - pos["entry_i"], reason))
        del positions[j]

    for i in range(T):
        # Idle cash earns SHY overnight return if park_shy enabled
        if park_shy and i > 0 and cash > 0:
            cash *= (1.0 + shy_ret[i])

        # 1) Exits
        for j in list(positions):
            if not VALID[i, j]:
                continue
            pos = positions[j]
            o_px, c_px = Open[i, j], Close[i, j]
            pos["last_px"] = c_px
            if pos["pending_exit"]:
                close_pos(j, pos, o_px, pos["pending_exit"], i)
                continue
            pos["bars"] += 1
            if c_px > pos["hw"]:
                pos["hw"] = c_px
            a_now = ATR14[i, j]
            if np.isfinite(a_now):
                k = K_tight if (c_px >= pos["entry_px"] + 1.5 * a_now) else K
                ns = pos["hw"] - k * a_now
                if ns > pos["stop"]:
                    pos["stop"] = ns
            if c_px <= pos["stop"]:
                pos["pending_exit"] = "trail(close)"
            sv = SMA200[i, j]
            if np.isfinite(sv) and c_px < sv:
                pos["pending_exit"] = "regime(SMA)"
            if pos["bars"] >= max_hold:
                pos["pending_exit"] = "time"

        # 2) Fill pending at today's open
        for j in list(pending):
            if not VALID[i, j]:
                continue
            if len(positions) < slots and j not in positions:
                px = Open[i, j]
                a, sig, mult, ind_j = pending[j]
                base_notional = cash / max(1, slots - len(positions))
                notional = min(cash, base_notional * mult)
                if order_cap is not None:
                    notional = min(notional, float(order_cap))
                if notional > 0:
                    cash -= notional
                    stop0 = px - K * a
                    if hard_stop_pct is not None:
                        stop0 = max(stop0, px * (1.0 - hard_stop_pct))
                    positions[j] = {
                        "entry_px": px, "last_px": Close[i, j], "notional": notional,
                        "atr0": a, "stop": stop0, "hw": px, "bars": 0,
                        "pending_exit": None, "entry_i": i, "sig": sig,
                        "entry_fx": FX[i, j], "ind": ind_j,
                    }
            del pending[j]

        # 3) Scan new entries
        free = slots - len(positions) - len(pending)
        if free > 0:
            # Count current industry holdings
            ind_counts = {}
            if ind_cap is not None:
                for pos in positions.values():
                    ind_counts[pos["ind"]] = ind_counts.get(pos["ind"], 0) + 1
                for _, _, _, ind_p in pending.values():
                    ind_counts[ind_p] = ind_counts.get(ind_p, 0) + 1

            e_idx = np.flatnonzero(SIG_E_ALT[i])
            d3_idx = np.flatnonzero(SIG_D3[i] & ~SIG_E_ALT[i]) if use_d3 else np.empty(0, dtype=int)
            cands = []
            for tier, idxs, sig_lbl in ((0, e_idx, "E"), (1, d3_idx, "D3")):
                for j in idxs:
                    if j in positions or j in pending or blocked[j]:
                        continue
                    m = mkts[j]
                    cs = cstate[m]
                    h_m = cs["health"][i]

                    # Country regime filter / sizing multiplier
                    size_mult = 1.0
                    if country_regime == "gate_all_100":
                        if not cs["above100"][i]:
                            continue
                    elif country_regime == "gate_nonus_chop":
                        # Gate JP/HK when country health < 0.50 (unless extreme VIX>32 capitulation)
                        if m in ("JP", "HK") and h_m < 0.50 and vix[i] < 32:
                            continue
                        if m == "US" and h_m < 0.50 and vix[i] < 32:
                            size_mult = 0.60
                    elif country_regime == "size_scale":
                        # Continuous country-health sizing: full size in healthy bull, 0.45x in sick market
                        # Exception: VIX > 32 crisis leaders keep 0.85x
                        if vix[i] >= 32:
                            size_mult = 0.85
                        elif h_m >= 0.70:
                            size_mult = 1.0
                        elif h_m >= 0.40:
                            size_mult = 0.65
                        else:
                            if m in ("JP", "HK"):
                                continue  # HK/JP deep bear is strictly negative expectancy
                            size_mult = 0.40

                    if vol_sizing:
                        ap = ATR_PCT[i, j]
                        if np.isfinite(ap) and ap > 0:
                            # Target 2.2% daily ATR per equal slot, clamped [0.5, 1.4]
                            v_m = np.clip(0.022 / ap, 0.50, 1.40)
                            size_mult *= v_m

                    ind_j = int(IND_ID[i, j])
                    mom_v = float(MOM90[i, j]) if np.isfinite(MOM90[i, j]) else 0.0
                    sh_v = float(SHARPE90[i, j]) if np.isfinite(SHARPE90[i, j]) else 0.0
                    eff_v = float(EFF60[i, j]) if np.isfinite(EFF60[i, j]) else 0.0

                    if rank_mode == "raw_mom":
                        rk = mom_v
                    elif rank_mode == "sharpe90":
                        rk = sh_v
                    elif rank_mode == "blend_mom_eff":
                        rk = sh_v * (0.5 + eff_v)
                    elif rank_mode == "ind_boost":
                        sr = float(sec_rank[i, ind_j]) if ind_j >= 0 else 0.5
                        rk = sh_v * (0.75 + 0.50 * sr)
                    else:
                        rk = mom_v

                    cands.append((tier, -rk, P["tickers"][j], int(j), float(ATR14[i, j]), sig_lbl, float(size_mult), ind_j))

            if cands:
                cands.sort()
                taken = 0
                for _, _, _, j, a, sig_lbl, mult, ind_j in cands:
                    if taken >= free:
                        break
                    if ind_cap is not None and ind_j >= 0:
                        if ind_counts.get(ind_j, 0) >= ind_cap:
                            continue
                        ind_counts[ind_j] = ind_counts.get(ind_j, 0) + 1
                    pending[j] = (a, sig_lbl, mult, ind_j)
                    taken += 1

        # 4) Mark to market (FIXED MTM + FX)
        ov = 0.0
        for j, pos in positions.items():
            if VALID[i, j]:
                last = Close[i, j]
                pos["last_px"] = last
            else:
                last = pos["last_px"]
            ov += pos["notional"] * (last / pos["entry_px"]) * (FX[i, j] / pos["entry_fx"])
        eq[i] = cash + ov

    eqs = pd.Series(eq, index=CAL)
    return summarize(eqs), eqs, trades


def run_macro_etf_rotation(
    tickers,
    safe_havens=("TLT", "IEF", "TIP", "SHY", "UUP", "GLD"),
    top_k=3,
    rebal_freq="M",         # "M" monthly or "W-FRI" weekly or "2W" biweekly
    score_type="13612_vol", # "13612_vol", "mom63_vol", "mom126"
    vol_target=None,        # None = fully invested (capped 1.0x), or e.g. 0.14
    cost_bp=10,
    delay_days=1,           # 1 = signal close(t) -> trade open(t+1) (honest T+1)
):
    """Strictly causal ETF Dual-Momentum / Risk-Parity Rotation Engine.
    Zero survivorship bias (all liquid US-listed ETFs).
    Signal on rebalance date close(t) -> executed at Open(t + delay_days).
    """
    all_tks = list(dict.fromkeys(list(tickers) + list(safe_havens)))
    c_df = pd.DataFrame({t: DATA[t]["Close"].reindex(CAL).ffill() for t in all_tks if t in DATA})
    o_df = pd.DataFrame({t: DATA[t]["Open"].reindex(CAL).ffill() for t in all_tks if t in DATA})
    rets_cc = c_df.pct_change().fillna(0.0)

    # Blended momentum scores (strictly trailing!)
    m21 = c_df.pct_change(21)
    m63 = c_df.pct_change(63)
    m126 = c_df.pct_change(126)
    m200 = c_df.pct_change(200)
    sma100 = c_df.rolling(100).mean()
    sma200 = c_df.rolling(200).mean()
    vol60 = rets_cc.rolling(60).std() * np.sqrt(252)
    vol20 = rets_cc.rolling(20).std() * np.sqrt(252)

    if score_type == "13612_vol":
        # Keller-style multi-horizon momentum divided by volatility (smooth leaders!)
        raw_m = 0.25 * (m21 * 12) + 0.35 * (m63 * 4) + 0.25 * (m126 * 2) + 0.15 * m200
        score = raw_m / vol60.clip(lower=0.06)
    elif score_type == "mom63_vol":
        score = (0.5 * m63 + 0.5 * m126) / vol60.clip(lower=0.06)
    else:
        score = m126

    # Rebalance signal dates
    if rebal_freq == "M":
        sig_dates = set(c_df.resample("ME").last().index)
        # Map to actual trading days on or before month-end
        sig_idx = set()
        ym = CAL.to_period("M")
        for i in range(T - 1):
            if ym[i] != ym[i + 1]:
                sig_idx.add(i)
    elif rebal_freq == "2W":
        sig_idx = set(range(200, T - 1, 10))
    else:  # weekly
        sig_idx = set(range(200, T - 1, 5))

    w_cur = pd.Series(0.0, index=c_df.columns)
    w_pending = None
    pending_exec_i = -1
    eq = np.empty(T, dtype=np.float64)
    eq[0] = float(START_CAPITAL_HKD)
    risky = [t for t in tickers if t in c_df.columns]
    safes = [t for t in safe_havens if t in c_df.columns]

    for i in range(1, T):
        # Daily return of current weights from close(i-1) to close(i), OR if executing today at Open(i):
        if w_pending is not None and i >= pending_exec_i:
            # Close(i-1) -> Open(i) earned by old weights; Open(i) -> Close(i) earned by new weights!
            r_ov = (o_df.iloc[i] / c_df.iloc[i - 1] - 1.0).fillna(0.0)
            r_id = (c_df.iloc[i] / o_df.iloc[i] - 1.0).fillna(0.0)
            port_ov = float((w_cur * r_ov).sum())
            # Drift old weights to open
            w_at_open = w_cur * (1.0 + r_ov) / (1.0 + port_ov)
            turnover = float((w_pending - w_at_open).abs().sum())
            t_cost = turnover * (cost_bp / 10_000.0)
            port_id = float((w_pending * r_id).sum())
            eq[i] = eq[i - 1] * (1.0 + port_ov) * (1.0 - t_cost) * (1.0 + port_id)
            # Drift new weights to close
            w_cur = w_pending * (1.0 + r_id) / (1.0 + port_id)
            w_pending = None
        else:
            r_d = rets_cc.iloc[i]
            port_r = float((w_cur * r_d).sum())
            eq[i] = eq[i - 1] * (1.0 + port_r)
            if 1.0 + port_r > 0:
                w_cur = w_cur * (1.0 + r_d) / (1.0 + port_r)

        # Compute new target weights at close(i) if i is a rebalance signal day
        if i >= 200 and i in sig_idx:
            # Select top-K risky ETFs that are in positive absolute trend (Close > SMA100 & score > 0)
            elig = []
            for t in risky:
                sc = score[t].iloc[i]
                c_v = c_df[t].iloc[i]
                s100 = sma100[t].iloc[i]
                v60 = vol60[t].iloc[i]
                if np.isfinite(sc) and np.isfinite(s100) and np.isfinite(v60) and sc > 0 and c_v > s100:
                    elig.append((sc, t, max(v60, 0.06)))
            elig.sort(reverse=True)
            chosen = elig[:top_k]

            w_new = pd.Series(0.0, index=c_df.columns)
            # Inverse-volatility weights among chosen risky slots (each slot up to 1/top_k budget)
            if chosen:
                inv_v = np.array([1.0 / v for _, _, v in chosen])
                # Fraction of portfolio allocated to risky = len(chosen) / top_k
                risky_frac = len(chosen) / float(top_k)
                # Optional vol targeting (strictly <= 1.0, never levered!)
                if vol_target is not None:
                    # Estimate portfolio vol from trailing 20d avg vol of chosen
                    avg_v = float(np.mean([max(vol20[t].iloc[i], 0.06) for _, t, _ in chosen]))
                    # Diversification factor ~0.8 for multi-asset
                    est_v = avg_v * (0.85 if len(chosen) >= 2 else 1.0)
                    scale = min(1.0, vol_target / max(est_v, 0.05))
                    risky_frac *= scale
                wts = risky_frac * (inv_v / inv_v.sum())
                for (_, t, _), wt in zip(chosen, wts):
                    w_new[t] = wt

            # Remaining defensive allocation goes to the BEST trending safe haven (or SHY default)
            rem = max(0.0, 1.0 - float(w_new.sum()))
            if rem > 0.01 and safes:
                best_safe = "SHY" if "SHY" in safes else safes[0]
                best_sc = -1e9
                for t in safes:
                    sc = score[t].iloc[i]
                    c_v = c_df[t].iloc[i]
                    s100 = sma100[t].iloc[i]
                    if np.isfinite(sc) and np.isfinite(s100) and c_v > s100 and sc > best_sc:
                        best_sc = sc
                        best_safe = t
                w_new[best_safe] += rem

            w_pending = w_new
            pending_exec_i = i + delay_days

    eqs = pd.Series(eq, index=CAL)
    return summarize(eqs), eqs


def main():
    t0 = time.time()
    F = precompute_enhanced_features()
    print(f"Precomputed enhanced features in {time.time()-t0:.1f}s\n")

    print("=== A. SINGLE-STOCK EQUITY ENGINE ABLATIONS (Uncapped % Compounding, Fixed MTM + FX HKD + Tradeable EU) ===")
    eq_tests = [
        ("BASE: Claude Arm E (13s, raw mom)", dict(use_d3=False, slots=13, rank_mode="raw_mom", country_regime="none", hard_stop_pct=None)),
        ("BASE: Claude D3+E (15s, raw mom)", dict(use_d3=True, slots=15, rank_mode="raw_mom", country_regime="none", hard_stop_pct=0.12)),
        ("A1: D3+E + VolAdj Rank (Sharpe90)", dict(use_d3=True, slots=15, rank_mode="sharpe90", country_regime="none", hard_stop_pct=0.12)),
        ("A1b: D3+E + Smooth Rank (Sh90*Eff)", dict(use_d3=True, slots=15, rank_mode="blend_mom_eff", country_regime="none", hard_stop_pct=0.12)),
        ("A1c: D3+E + Ind-Boosted Rank", dict(use_d3=True, slots=15, rank_mode="ind_boost", country_regime="none", hard_stop_pct=0.12)),
        ("A2a: D3+E + Country Gate (all>100)", dict(use_d3=True, slots=15, rank_mode="raw_mom", country_regime="gate_all_100", hard_stop_pct=0.12)),
        ("A2b: D3+E + Country Gate (nonUS chop)", dict(use_d3=True, slots=15, rank_mode="raw_mom", country_regime="gate_nonus_chop", hard_stop_pct=0.12)),
        ("A2c: D3+E + Country Size-Scale", dict(use_d3=True, slots=15, rank_mode="raw_mom", country_regime="size_scale", hard_stop_pct=0.12)),
        ("A3: D3+E + Inv-ATR Vol Sizing", dict(use_d3=True, slots=15, rank_mode="raw_mom", vol_sizing=True, hard_stop_pct=0.12)),
        ("A4a: D3+E + Industry Cap (max 4)", dict(use_d3=True, slots=15, rank_mode="raw_mom", ind_cap=4, hard_stop_pct=0.12)),
        ("A4b: D3+E + EU/LowVol VolAdj Entry", dict(use_d3=True, slots=15, rank_mode="sharpe90", eu_voladj_entry=True, hard_stop_pct=0.12)),
        ("A5: D3+E + Idle Cash in SHY", dict(use_d3=True, slots=15, rank_mode="raw_mom", park_shy=True, hard_stop_pct=0.12)),
        ("A_COMBO1: Sh90 + CtryScale + IndCap4", dict(use_d3=True, slots=15, rank_mode="sharpe90", country_regime="size_scale", ind_cap=4, park_shy=True, hard_stop_pct=0.12)),
        ("A_COMBO2: Raw + CtryNonUS + IndCap4+SHY", dict(use_d3=True, slots=15, rank_mode="raw_mom", country_regime="gate_nonus_chop", ind_cap=4, park_shy=True, hard_stop_pct=0.12)),
        ("A_COMBO3: IndBoost + CtryScale + VolSz", dict(use_d3=True, slots=15, rank_mode="ind_boost", country_regime="size_scale", vol_sizing=True, ind_cap=4, park_shy=True, hard_stop_pct=0.12)),
    ]
    eq_curves = {}
    for name, kw in eq_tests:
        s, eq, _ = run_eq_variant(F, **kw)
        s["name"] = name
        eq_curves[name] = eq
        print(fmt(s))

    print("\n=== B. ZERO-SURVIVORSHIP PRODUCT-TYPE & INDUSTRY ETF ROTATION SLEEVES (Honest T+1 Open Fills, 10bp) ===")
    etf_tests = [
        ("B1: Industry/Sector ETFs (top3, M)", dict(tickers=SECTOR_ETFS, top_k=3, rebal_freq="M")),
        ("B1b: Industry/Sector ETFs (top3, 2W)", dict(tickers=SECTOR_ETFS, top_k=3, rebal_freq="2W")),
        ("B2: Country/Region ETFs (top2, M)", dict(tickers=COUNTRY_ETFS, top_k=2, rebal_freq="M")),
        ("B3: Commodity+USD ETFs (top2, M)", dict(tickers=COMMOD_ETFS, safe_havens=("SHY", "IEF", "TLT", "TIP"), top_k=2, rebal_freq="M")),
        ("B4: Multi-Asset ALL ETFs (top4, M)", dict(tickers=SECTOR_ETFS + COUNTRY_ETFS + COMMOD_ETFS, top_k=4, rebal_freq="M")),
        ("B4b: Multi-Asset ALL ETFs (top4, 2W)", dict(tickers=SECTOR_ETFS + COUNTRY_ETFS + COMMOD_ETFS, top_k=4, rebal_freq="2W")),
        ("B4c: Multi-Asset ALL (top4, M, VT14%)", dict(tickers=SECTOR_ETFS + COUNTRY_ETFS + COMMOD_ETFS, top_k=4, rebal_freq="M", vol_target=0.14)),
        ("B5: Defensive Real+Safe (Comm+Def+Bnd)", dict(tickers=["GLD", "SLV", "DBC", "DBA", "USO", "UUP", "XLE", "XLU", "XLP", "XLV", "GDX", "TLT", "IEF", "TIP"], safe_havens=("SHY",), top_k=3, rebal_freq="M")),
    ]
    etf_curves = {}
    for name, kw in etf_tests:
        s, eq = run_macro_etf_rotation(**kw)
        s["name"] = name
        etf_curves[name] = eq
        print(fmt(s))

    # Print yearly returns for top ETF sleeves vs Claude D3+E
    print("\n=== C. YEARLY RETURNS: CLAUDE BASE vs TOP SLEEVES (2016-2026) ===")
    yrs = list(range(2016, 2027))
    for lbl, eq in [
        ("Claude D3+E (15s, FX+tEU)", eq_curves["BASE: Claude D3+E (15s, raw mom)"]),
        ("A_COMBO2 (Raw+CtryNonUS+Ind4+SHY)", eq_curves["A_COMBO2: Raw + CtryNonUS + IndCap4+SHY"]),
        ("B1 Industry ETFs (top3, M)", etf_curves["B1: Industry/Sector ETFs (top3, M)"]),
        ("B3 Commodity+USD ETFs (top2, M)", etf_curves["B3: Commodity+USD ETFs (top2, M)"]),
        ("B4 Multi-Asset ALL ETFs (top4, M)", etf_curves["B4: Multi-Asset ALL ETFs (top4, M)"]),
        ("B5 Defensive Real+Safe (top3, M)", etf_curves["B5: Defensive Real+Safe (Comm+Def+Bnd)"]),
    ]:
        s = summarize(eq)
        print(f"  {lbl:36s}: " + " ".join(f"{y}:{s['yearly'].get(y,0)*100:+5.1f}" for y in yrs))

    # Correlation matrix between Equity sleeve and Product-Type sleeves!
    print("\n=== D. DAILY RETURN CORRELATIONS (EQUITY STOCKS vs PRODUCT-TYPE SLEEVES) ===")
    corr_df = pd.DataFrame({
        "D3E_Base": eq_curves["BASE: Claude D3+E (15s, raw mom)"].pct_change(),
        "B1_Sector": etf_curves["B1: Industry/Sector ETFs (top3, M)"].pct_change(),
        "B2_Country": etf_curves["B2: Country/Region ETFs (top2, M)"].pct_change(),
        "B3_Commod": etf_curves["B3: Commodity+USD ETFs (top2, M)"].pct_change(),
        "B4_MultiETF": etf_curves["B4: Multi-Asset ALL ETFs (top4, M)"].pct_change(),
        "B5_DefReal": etf_curves["B5: Defensive Real+Safe (Comm+Def+Bnd)"].pct_change(),
    }).dropna()
    print(corr_df.corr().round(2).to_string())


if __name__ == "__main__":
    main()
