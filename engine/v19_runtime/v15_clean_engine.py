"""Antigravity V15-Clean IBHK Engine — 100% Discrete Integer Shares, T+1 Cash Settlement, Zero Scalar Proxies.

Self-Audited Upgrades over V14-Clean IBHK:
  1. Fixes V14's permanent winner-trimming bug (`Re-Expand` trimmed healthy holdings when shields lift,
     evaluated strictly on `Close[i-1]` `last_px`, NEVER `Open[i]`).
  2. Fixes 5-shield micro-ticket collapse via `Core Floor 25%` + `Half-T4` (`0.50x` in local T4) + `RegVT 28/14`.
  3. Concentrates into `8` core slots + optional Winner Pyramiding (`+50%` tranche at `+1.5 ATR` BE, `20%` max wt,
     ONLY in calm `target_stk_cap >= 0.85`). Rejected Laggard-Swap after self-audit detected a `SwapMom` cliff!
  4. 100% DISCRETE INTEGER SHARES FOR EVERY ASSET: stocks (US=1, JP=100, HK=hk_lot_size, real 3042.HK=100)
     + Non-PTP Defensive ETFs (`GLD`, `SLV`, `PDBC`, `TLT`, Real `TBF`, Real `USDU`) + Discrete `SHY` idle shares.
     ZERO scalar `idle_etf14` proxy anywhere!
  5. Enforces real `T+1` Cash-Account settlement locks (`t_plus_1_settle=True` default -> 0 Good Faith Violations!)
     with optional `t_plus_1_settle=False` (`Margin-0x`, strictly `<= 1.0000x` gross, `0` borrowing).
  6. Inherits all V14 audit guarantees: Real `TBF`/`USDU`/`PDBC`/`3042.HK` (`2024-04-30+`)/`HKD=X`, 0% PTP (§1446f),
     0% `TLT/TBF` clash, 0 `.bfill()`, 0 `.shift(-n)`, True NAV-to-NAV yearly returns, `sqrt(252)` Excess Sharpe (`rf=3%`).
"""
import os
import sys
from pathlib import Path
import numpy as np
import pandas as pd

import pathlib
import sys as _sys; _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v19_paths import ROOT, SCRATCH  # was: two hardcoded Windows paths

for _p in (str(ROOT), str(ROOT / "engine"), str(SCRATCH)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import v14_clean_engine as V14


def run_v15_ibhk_engine(
    P_real: dict, DATA: dict, real_etfs: dict, CAL: pd.DatetimeIndex,
    IND: dict, v15_liq: np.ndarray, v15_t6: np.ndarray, v15_crack: np.ndarray,
    v15_stress: np.ndarray, ctry_mt: dict,
    start_hkd: float = 150_000.0,
    slots: int = 8,
    max_single_wt: float = 0.20,
    core_floor: float = 0.25,
    pyramid_winners: bool = True,
    t_plus_1_settle: bool = True,
    cost_mult: float = 1.0,
) -> dict:
    """Strictly causal, 100% discrete integer-share single-account IBKR HK simulator."""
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
    fx_map = {"US": usdhkd, "HK": np.ones(T, dtype=float), "JP": usdhkd / np.maximum(50.0, usdjpy)}

    # 100% Real Non-PTP Defensive ETF Open/Close (strictly ffill only, ZERO bfill!)
    ms_uni = ["GLD", "SLV", "PDBC", "TLT", "TBF", "USDU"]
    raw_dfs = {
        "GLD": DATA["GLD"], "SLV": DATA["SLV"], "TLT": DATA["TLT"], "SHY": DATA["SHY"],
        "PDBC": real_etfs["PDBC"], "TBF": real_etfs["TBF"], "USDU": real_etfs["USDU"],
    }
    ms_c = {k: raw_dfs[k]["Close"].reindex(CAL).ffill().to_numpy(float) for k in ms_uni + ["SHY"]}
    ms_o = {k: raw_dfs[k]["Open"].reindex(CAL).ffill().to_numpy(float) for k in ms_uni + ["SHY"]}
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

    settled_cash = float(start_hkd)
    unsettled_cash = 0.0
    stk_pos, ms_pos, pend_buy = {}, {}, {}
    eq = np.empty(T, dtype=float)
    w_core = np.zeros(T, dtype=float)
    w_safe = np.zeros(T, dtype=float)
    w_tbf = np.zeros(T, dtype=float)
    w_shy = np.zeros(T, dtype=float)
    w_cash = np.zeros(T, dtype=float)
    etf_hist = []

    cur_vt_w = 1.0
    max_gross = 0.0
    min_cash = float(start_hkd)
    closed_trades = []
    fills_by_mkt = {"US": 0, "JP": 0, "HK": 0}
    skips_by_mkt = {"US": 0, "JP": 0, "HK": 0}
    pyr_n, reexp_n, trim_n = 0, 0, 0

    def cost_fn(mkt, gross, sh, is_btc=False):
        return cost_mult * V14.ibkr_hk_trade_cost_hkd(mkt, gross, sh, is_btc)

    import v17_clean_engine as V17
    hk_lots = V17.load_hk_board_lots()
    for j in range(N_p):
        if mkts[j] == "HK" and tickers[j] not in V17.CRYPTO_HKEX_SYMS:
            if tickers[j] not in hk_lots or int(hk_lots[tickers[j]]) <= 0:
                raise KeyError(f"G7 Safety Guard: HK ticker '{tickers[j]}' missing from official data/hk_board_lots.json!")

    def get_lot(j, o_px):
        if tickers[j] in V17.CRYPTO_HKEX_SYMS:
            return 100
        m = mkts[j]
        if m == "US":
            return 1
        if m == "JP":
            return 100
        return int(hk_lots[tickers[j]])

    def avail_cash():
        return settled_cash if t_plus_1_settle else (settled_cash + unsettled_cash)

    def credit_sale(amt):
        nonlocal settled_cash, unsettled_cash
        if t_plus_1_settle:
            unsettled_cash += amt
        else:
            settled_cash += amt

    def spend_cash(amt):
        nonlocal settled_cash
        settled_cash -= amt
        assert settled_cash >= -1e-6, f"Negative settled cash: {settled_cash}"

    def nav_open(i):
        sv = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_map[mkts[j]][i] for j, p in stk_pos.items())
        mv = sum(sh * ms_o[sym][i] * usdhkd[i] for sym, sh in ms_pos.items() if ms_valid[sym][i])
        return settled_cash + unsettled_cash + sv + mv

    def pull_funding(need, i):
        if need <= 0:
            return
        order_syms = (["SHY"] if "SHY" in ms_pos else []) + [s for s in list(ms_pos) if s != "SHY"]
        for sym in order_syms:
            if need <= 0:
                break
            sh = ms_pos.get(sym, 0)
            if sh <= 0 or not ms_valid[sym][i]:
                continue
            px_h = ms_o[sym][i] * usdhkd[i]
            s_sh = min(sh, int(np.ceil(need / max(1.0, px_h))))
            gross = s_sh * px_h
            fee = cost_fn("US", gross, s_sh)
            ms_pos[sym] -= s_sh
            if ms_pos[sym] <= 0:
                del ms_pos[sym]
            credit_sale(max(0.0, gross - fee))
            need -= max(0.0, gross - fee)

    for i in range(T):
        # Settle prior trading day's T+1 sale proceeds at start of day i
        if unsettled_cash > 0.0:
            settled_cash += unsettled_cash
            unsettled_cash = 0.0

        # STEP 0 (STRICTLY CAUSAL Close[i-1]): Compute today's shield & Regime-VT cap FIRST!
        if i >= 205:
            r_win = pd.Series(eq[i - 21 : i]).pct_change().dropna()
            p_vol = float(r_win.std() * np.sqrt(252.0)) if len(r_win) >= 10 else 0.28
            is_st = bool(v15_stress[i])
            tv_u = 0.14 if is_st else 0.28
            mw_u = 0.35 if is_st else 0.80
            w_vt_raw = float(np.clip(tv_u / max(0.05, p_vol), mw_u, 1.0))
            if abs(w_vt_raw - cur_vt_w) >= 0.08:
                cur_vt_w = w_vt_raw
            tbf_w = 0.35 if (m_cpi[i] and np.isfinite(tlt_s200[i - 1]) and ms_c["TLT"][i - 1] < tlt_s200[i - 1]) else 0.0
            w_sh = (0.50 if m_vix[i] else 1.0) * (0.65 if v15_liq[i] else 1.0) * (0.65 if v15_t6[i] else 1.0) * (0.55 if v15_crack[i] else 1.0)
            if tbf_w > 0:
                w_sh *= (1.0 - tbf_w)
            target_stk_cap = max(core_floor * (1.0 - tbf_w), cur_vt_w * w_sh)
        else:
            target_stk_cap, tbf_w = 1.0, 0.0

        # STEP 1: Execute pending exits, partial profit takes, and calm-regime pyramids at Open[i]
        for j in list(stk_pos):
            if not VALID[i, j]:
                continue
            p = stk_pos[j]
            o_px = Open[i, j]
            fx_now = fx_map[mkts[j]][i]
            is_btc = (tickers[j] == "3042.HK")

            if p["pending_exit"] and i >= p["exit_exec_i"]:
                gross = p["sh"] * o_px * fx_now
                fee = cost_fn(mkts[j], gross, int(p["sh"]), is_btc)
                net_p = max(0.0, gross - fee)
                credit_sale(net_p)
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
                lot = get_lot(j, o_px)
                sh_sell = int((p["sh"] * 0.20) // lot) * lot
                if sh_sell > 0 and (p["sh"] - sh_sell) >= lot:
                    gross = sh_sell * o_px * fx_now
                    fee = cost_fn(mkts[j], gross, int(sh_sell), is_btc)
                    net_p = max(0.0, gross - fee)
                    credit_sale(net_p)
                    p["realized_hkd"] += net_p
                    p["sh"] -= sh_sell
                p["scaled"] = True
                p["pending_part"] = False
                p["stop"] = max(p["stop"], p["entry_px"] * 1.005)

            if pyramid_winners and p.get("pending_pyr") and i >= p.get("pyr_exec_i", 999999) and not p["pyramided"]:
                p["pending_pyr"] = False
                if target_stk_cap >= 0.85:
                    tot_nav_o = nav_open(i)
                    cur_stk_v = sum(pp["sh"] * (Open[i, jj] if VALID[i, jj] else pp["last_px"]) * fx_map[mkts[jj]][i] for jj, pp in stk_pos.items())
                    cur_j_v = p["sh"] * o_px * fx_now
                    add_budget = min(tot_nav_o * max_single_wt - cur_j_v, tot_nav_o * (0.5 / slots), max(0.0, tot_nav_o * target_stk_cap - cur_stk_v))
                    lot = get_lot(j, o_px)
                    lot_cost = lot * o_px * fx_now
                    if add_budget >= lot_cost:
                        add_sh = int(add_budget // lot_cost) * lot
                        if add_sh >= lot:
                            gross = add_sh * o_px * fx_now
                            fee = cost_fn(mkts[j], gross, int(add_sh), is_btc)
                            if gross + fee > avail_cash():
                                pull_funding((gross + fee) - avail_cash(), i)
                            if gross + fee <= avail_cash():
                                spend_cash(gross + fee)
                                p["sh"] += add_sh
                                p["init_cost_hkd"] += (gross + fee)
                                p["pyramided"] = True
                                pyr_n += 1

        # STEP 2: Trim stocks when over shield cap + 10% deadband
        tot_nav_o = nav_open(i)
        cur_stk_v = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_map[mkts[j]][i] for j, p in stk_pos.items())
        if tot_nav_o > 0 and (cur_stk_v / tot_nav_o) > target_stk_cap + 0.10:
            ex_f = 1.0 - (target_stk_cap / (cur_stk_v / tot_nav_o))
            for j in list(stk_pos):
                if not VALID[i, j]:
                    continue
                p = stk_pos[j]
                o_px = Open[i, j]
                fx_now = fx_map[mkts[j]][i]
                is_btc = (tickers[j] == "3042.HK")
                lot = get_lot(j, o_px)
                sh_t = int((p["sh"] * ex_f) // lot) * lot
                if sh_t > 0:
                    gross = sh_t * o_px * fx_now
                    fee = cost_fn(mkts[j], gross, int(sh_t), is_btc)
                    net_t = max(0.0, gross - fee)
                    credit_sale(net_t)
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

        # STEP 3: Re-Expand previously trimmed healthy winners when calm returns (STRICT Close[i-1] check!)
        if target_stk_cap >= 0.85 and stk_pos:
            tot_nav_o = nav_open(i)
            cur_stk_v = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_map[mkts[j]][i] for j, p in stk_pos.items())
            stk_room = max(0.0, tot_nav_o * target_stk_cap - cur_stk_v)
            if stk_room > tot_nav_o * 0.08:
                tgt_slot = tot_nav_o / slots
                for j, p in list(stk_pos.items()):
                    if not p["was_trimmed"] or not VALID[i, j] or stk_room < 3000.0:
                        continue
                    if p["last_px"] < p["stop"] * 1.03:  # Strictly Close[i-1]!
                        continue
                    o_px = Open[i, j]
                    fx_now = fx_map[mkts[j]][i]
                    cur_v = p["sh"] * o_px * fx_now
                    need_v = min(tgt_slot - cur_v, stk_room)
                    if need_v < tgt_slot * 0.25:
                        continue
                    lot = get_lot(j, o_px)
                    lot_cost = lot * o_px * fx_now
                    add_sh = int(need_v // lot_cost) * lot
                    if add_sh >= lot:
                        gross = add_sh * o_px * fx_now
                        fee = cost_fn(mkts[j], gross, int(add_sh), tickers[j] == "3042.HK")
                        if gross + fee > avail_cash():
                            pull_funding((gross + fee) - avail_cash(), i)
                        if gross + fee <= avail_cash():
                            spend_cash(gross + fee)
                            stk_room -= gross
                            p["sh"] += add_sh
                            p["init_cost_hkd"] += (gross + fee)
                            p["was_trimmed"] = False
                            reexp_n += 1

        # STEP 4: Execute pending buys at Open[i] with STRICT INTEGER BOARD LOTS
        if pend_buy:
            tot_nav_o = nav_open(i)
            cur_stk_v = sum(p["sh"] * (Open[i, j] if VALID[i, j] else p["last_px"]) * fx_map[mkts[j]][i] for j, p in stk_pos.items())
            stk_rem = max(0.0, tot_nav_o * target_stk_cap - cur_stk_v)
            for j in list(pend_buy):
                a_sig, sz_mult, sig_lbl = pend_buy.pop(j)
                if not VALID[i, j] or len(stk_pos) >= slots or j in stk_pos or stk_rem < 2000.0:
                    continue
                o_px = Open[i, j]
                m = mkts[j]
                fx_now = fx_map[m][i]
                is_btc = (tickers[j] == "3042.HK")
                if not (np.isfinite(o_px) and o_px > 0 and np.isfinite(a_sig)):
                    continue
                target = min(tot_nav_o * max_single_wt, (tot_nav_o / slots) * sz_mult, stk_rem)
                lot = get_lot(j, o_px)
                lot_cost = lot * o_px * fx_now
                if lot_cost > target * 1.05:
                    skips_by_mkt[m] += 1
                    continue
                sh = int(target // lot_cost) * lot
                if sh < lot:
                    skips_by_mkt[m] += 1
                    continue
                gross = sh * o_px * fx_now
                fee = cost_fn(m, gross, int(sh), is_btc)
                if gross + fee > avail_cash():
                    pull_funding((gross + fee) - avail_cash(), i)
                if gross + fee > avail_cash():
                    continue
                spend_cash(gross + fee)
                stk_rem -= gross
                fills_by_mkt[m] += 1
                stk_pos[j] = {
                    "sh": int(sh), "init_sh": int(sh), "init_cost_hkd": float(gross + fee),
                    "realized_hkd": 0.0, "entry_i": i, "sig_lbl": sig_lbl,
                    "entry_px": float(o_px), "last_px": float(o_px), "atr0": float(a_sig),
                    "hw": float(o_px), "stop": float(o_px - 4.0 * a_sig),
                    "bars": 0, "scaled": False, "was_trimmed": False, "pyramided": False,
                    "pending_part": False, "part_exec_i": -1,
                    "pending_exit": False, "exit_exec_i": -1, "exit_reason": "",
                }

        # STEP 5: 100% Real Non-PTP Defensive ETF Allocation (Discrete Integer Shares ONLY!)
        tot_nav_o_chk = nav_open(i)
        excess_stress_cash = bool(target_stk_cap < 0.85 and tot_nav_o_chk > 0 and (avail_cash() / tot_nav_o_chk) > 0.12)
        if i >= 205 and (i % 10 == 0 or (target_stk_cap < 0.85 and sum(ms_pos.values()) == 0) or (tbf_w > 0 and ms_pos.get("TLT", 0) > 0) or excess_stress_cash):
            tot_nav_o = tot_nav_o_chk
            def_budget = max(0.0, tot_nav_o * (1.0 - target_stk_cap))
            if def_budget > 5000.0:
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
                for sym in list(ms_pos):
                    if not ms_valid[sym][i]:
                        continue
                    sh = ms_pos[sym]
                    px_h = ms_o[sym][i] * usdhkd[i]
                    tgt_sh = int((def_budget * tgt_w.get(sym, 0.0)) // px_h)
                    if sh > tgt_sh:
                        sell_sh = sh - tgt_sh
                        gross = sell_sh * px_h
                        fee = cost_fn("US", gross, sell_sh)
                        ms_pos[sym] -= sell_sh
                        if ms_pos[sym] <= 0:
                            del ms_pos[sym]
                        credit_sale(max(0.0, gross - fee))
                for sym, w_s in tgt_w.items():
                    if w_s <= 0.01 or not ms_valid[sym][i]:
                        continue
                    px_h = ms_o[sym][i] * usdhkd[i]
                    cur_sh = ms_pos.get(sym, 0)
                    tgt_sh = int((def_budget * w_s) // px_h)
                    if tgt_sh > cur_sh:
                        buy_sh = min(tgt_sh - cur_sh, int(max(0.0, avail_cash() - 200.0) // px_h))
                        if buy_sh > 0:
                            gross = buy_sh * px_h
                            fee = cost_fn("US", gross, buy_sh)
                            if gross + fee <= avail_cash():
                                spend_cash(gross + fee)
                                ms_pos[sym] = cur_sh + buy_sh
        elif target_stk_cap >= 0.99 and ms_pos:
            for sym in list(ms_pos):
                if sym == "SHY" or not ms_valid[sym][i]:
                    continue
                sh = ms_pos.pop(sym)
                gross = sh * ms_o[sym][i] * usdhkd[i]
                fee = cost_fn("US", gross, sh)
                credit_sale(max(0.0, gross - fee))

        # Idle settled cash parking: 100% DISCRETE INTEGER SHY SHARES (ZERO scalar idle proxy!)
        if avail_cash() > 15_000.0 and target_stk_cap >= 0.85 and ms_valid["SHY"][i]:
            px_h = ms_o["SHY"][i] * usdhkd[i]
            buy_sh = int((avail_cash() - 5_000.0) // px_h)
            if buy_sh > 0:
                gross = buy_sh * px_h
                fee = cost_fn("US", gross, buy_sh)
                if gross + fee <= avail_cash():
                    spend_cash(gross + fee)
                    ms_pos["SHY"] = ms_pos.get("SHY", 0) + buy_sh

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
                    if pyramid_winners and not p["pyramided"]:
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
                if tickers[j] != "3042.HK":
                    if mt in (3, 6):
                        continue
                    sz_m = 0.50 if mt == 4 else 1.0
                else:
                    sz_m = 1.0
                sig_lbl = "D3-Brk" if SIG_D3[i, j] else "E-Dip"
                cands.append((mom + (0.05 if SIG_D3[i, j] else 0.0), j, ATR14[i, j], sz_m, sig_lbl))
            cands.sort(reverse=True)
            for _, j, a_s, sz_m, sig_lbl in cands[: (slots - len(stk_pos))]:
                pend_buy[j] = (a_s, sz_m, sig_lbl)

        # STEP 7: Close[i] Mark-to-Market & 100% Allocation Accounting
        sv_c = sum(p["sh"] * (Close[i, j] if VALID[i, j] else p["last_px"]) * fx_map[mkts[j]][i] for j, p in stk_pos.items())
        tbf_v = ms_pos.get("TBF", 0) * ms_c["TBF"][i] * usdhkd[i] if ms_valid["TBF"][i] else 0.0
        shy_v = ms_pos.get("SHY", 0) * ms_c["SHY"][i] * usdhkd[i] if ms_valid["SHY"][i] else 0.0
        safe_v = sum(sh * ms_c[sym][i] * usdhkd[i] for sym, sh in ms_pos.items() if sym not in ("TBF", "SHY") and ms_valid[sym][i])
        tot_cash_c = settled_cash + unsettled_cash
        nav_c = tot_cash_c + sv_c + safe_v + tbf_v + shy_v
        eq[i] = nav_c
        if nav_c > 0:
            w_core[i] = sv_c / nav_c
            w_safe[i] = safe_v / nav_c
            w_tbf[i] = tbf_v / nav_c
            w_shy[i] = shy_v / nav_c
            w_cash[i] = tot_cash_c / nav_c
            gr = (sv_c + safe_v + tbf_v + shy_v) / nav_c
            if gr > max_gross:
                max_gross = gr
            snap_e = {}
            for sym, sh_s in ms_pos.items():
                if sh_s > 0 and ms_valid[sym][i]:
                    wp = (sh_s * ms_c[sym][i] * usdhkd[i]) / nav_c * 100.0
                    if wp >= 0.15:
                        snap_e[sym] = round(float(wp), 1)
            etf_hist.append(snap_e)
        else:
            etf_hist.append({})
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
            "sg": p["sig_lbl"] + ("+PYR" if p["pyramided"] else "") + ("+P20" if p["scaled"] else ""),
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
        "weights": {"core": w_core, "safe": w_safe, "tbf": w_tbf, "idle": w_shy, "cash": w_cash},
        "closed_trades": closed_trades,
        "open_holdings": open_holdings,
        "live_etfs": live_etfs,
        "etf_hist": etf_hist,
        "live_cash_hkd": round(float(settled_cash + unsettled_cash), 2),
        "live_shy_hkd": round(float(ms_pos.get("SHY", 0) * ms_c["SHY"][last_i] * usdhkd[last_i]), 2),
        "fills_by_mkt": fills_by_mkt,
        "skips_lot_by_mkt": skips_by_mkt,
        "pyr_adds": pyr_n, "reexp_adds": reexp_n, "trim_events": trim_n,
        "max_gross": round(float(max_gross), 4),
    }
