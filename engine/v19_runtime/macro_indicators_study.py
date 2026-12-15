"""Macro Cross-Market & Economic Indicator Study (Zero Look-Ahead, Real Publication Lag!):
Tests 15 macro indicators across 2015-05-04 -> 2026-07-13:
  Market-Priced Daily Indicators (Close(t-1) -> Act Day t):
    1. Gold Trend (GLD > SMA200) & Gold/SPY Safe-Haven Ratio (GLD/SPY > SMA100)
    2. Gold/Copper Ratio (GLD/CPER > SMA100 -> Stagflation / Recession Alarm)
    3. Bitcoin Liquidity Proxy (BTC < SMA200 & SMA50 < SMA200 -> Global Liquidity Contraction)
    4. US Dollar Index Surge (UUP > SMA200 & UUP 60d > +3% -> Strong USD Headwind for HK/JP/EU)
    5. 10Y Treasury Yield Shock (^TNX 60d jump > +50 bps & ^TNX > SMA100)
    6. Credit Spread Stress (HYG/IEF < SMA50 & FRED High-Yield OAS BAMLH0A0HYM2 > SMA100 + 0.50%)
    7. VIX Stress (^VIX > 25 and ^VIX > SMA50 * 1.25)
    8. Oil / Energy Inflation Shock (USO 60d > +25%)
  Official FRED Macro Economic Series (Strictly Shifted +40 Calendar Days for Real Release Lag!):
    9. US Unemployment Rate (UNRATE — Sahm Rule: 3m avg - 12m min >= 0.35% / 0.50%)
   10. US Non-Farm Payrolls (PAYEMS — Deceleration: 3m growth < 12m avg or < +100k/mo)
   11. US CPI Inflation (CPIAUCSL — YoY > 3.5% & rising vs 3m ago)
   12. US 10Y-2Y Yield Curve (T10Y2Y — Inverted < 0 vs Un-inverting)
   13. US Fed Funds Hiking Cycle (DFF > DFF_126d_ago + 0.50%)

Part A: Predictive Audit — Forward 60-day return of SPY, HSI, N225, STOXX50E, and F3 when indicator is ON vs OFF.
Part B: Strategy Integration — Test each indicator as a live regime overlay / country filter / bear-hedge trigger
        inside our Champion P1 (F3 without EU) & CAP-3 (HK$50k Cap), with strict IS (2015-20) vs OOS (2021-26) validation!
"""
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

import pathlib
import sys as _sys; _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v19_paths import ROOT, SCRATCH  # was: two hardcoded Windows paths

FRED_DIR = SCRATCH / "fred_cache"

sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(SCRATCH))

from test_components import (
    CAL, COMMOD_ETFS, COUNTRY_ETFS, COUNTRY_IDX, DATA, P, SECTOR_ETFS, T,
    precompute_enhanced_features, run_macro_etf_rotation,
)
# V19 runtime: five module-level imports removed here - test_engines_v2 (blend_curves),
# all_weather_and_shorts_study (build_panel_with_crypto_as_stocks, eval_all_weather,
# fmt_row), all_weather_round2 (make_inverse_etf_df), check_2022_and_11of11
# (run_strict_bear_hedge_overlay), market_country_industry_deep_dive
# (precompute_extra_signals, run_global_customized_portfolio). They live only in
# Antigravity's private scratch folder, so CI could not import this file. V19 uses only
# load_fred_series and build_macro_indicators, which call none of them; apply_macro_overlay
# and main() below do, and will raise NameError if run here.


def load_fred_series(sid: str, pub_lag_days: int = 0) -> pd.Series:
    """Load FRED CSV and shift index forward by pub_lag_days so release timing is 100% causal!"""
    p = FRED_DIR / f"{sid}.csv"
    df = pd.read_csv(p)
    dcol, vcol = df.columns[0], df.columns[1]
    s = pd.to_numeric(df[vcol], errors="coerce")
    idx = pd.to_datetime(df[dcol]) + pd.Timedelta(days=pub_lag_days)
    out = pd.Series(s.to_numpy(), index=idx).dropna()
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


def build_macro_indicators():
    """Build strictly causal boolean Warning/Risk-Off indicators aligned to CAL (decided at Close(i-1))."""
    def aligned_close(sym):
        return DATA[sym]["Close"].reindex(CAL).ffill()

    spy = aligned_close("SPY")
    gld = aligned_close("GLD")
    cper = aligned_close("CPER") if "CPER" in DATA else aligned_close("DBC")
    btc = aligned_close("BTC-USD")
    uup = aligned_close("UUP")
    tnx = aligned_close("^TNX")
    tlt = aligned_close("TLT")
    hyg = aligned_close("HYG")
    ief = aligned_close("IEF")
    vix = aligned_close("^VIX")
    uso = aligned_close("USO")

    # Official FRED series with REAL publication lag!
    # UNRATE, PAYEMS: released ~1st Friday of next month (+38 days after observation month-start)
    # CPIAUCSL: released ~13th of next month (+45 days after observation month-start)
    # T10Y2Y, DFF, BAMLH0A0HYM2: daily market prints (+1 day lag)
    unrate_m = load_fred_series("UNRATE", pub_lag_days=38)
    payems_m = load_fred_series("PAYEMS", pub_lag_days=38)
    cpi_m = load_fred_series("CPIAUCSL", pub_lag_days=45)
    t10y2y_d = load_fred_series("T10Y2Y", pub_lag_days=1).reindex(CAL).ffill()
    dff_d = load_fred_series("DFF", pub_lag_days=1).reindex(CAL).ffill()
    hy_oas_d = load_fred_series("BAMLH0A0HYM2", pub_lag_days=2).reindex(CAL).ffill()

    # Compute monthly FRED transformations BEFORE forward-filling to daily CAL!
    # 1) Sahm Rule (real-time): 3m moving average of UNRATE minus min of prior 12 months >= 0.35% (early) or 0.50% (classic)
    un_3m = unrate_m.rolling(3).mean()
    un_12m_min = unrate_m.rolling(12).min()
    sahm_val = (un_3m - un_12m_min).reindex(CAL).ffill()
    un_rising = (unrate_m > unrate_m.rolling(12).mean()).reindex(CAL).ffill().fillna(False)

    # 2) Non-Farm Payrolls (PAYEMS): 3m avg monthly gain vs 12m avg, and weak payrolls (< +100k/mo)
    nfp_chg = payems_m.diff()  # monthly payroll change in thousands
    nfp_3m = nfp_chg.rolling(3).mean().reindex(CAL).ffill()
    nfp_12m = nfp_chg.rolling(12).mean().reindex(CAL).ffill()

    # 3) CPI Inflation YoY & rising
    cpi_yoy = (cpi_m.pct_change(12) * 100.0)
    cpi_rising = ((cpi_yoy > 3.5) & (cpi_yoy > cpi_yoy.shift(3))).reindex(CAL).ffill().fillna(False)
    cpi_high = (cpi_yoy > 4.0).reindex(CAL).ffill().fillna(False)

    # Build dictionary of strictly causal daily boolean signals (shifted by 1 day so signal[i] uses ONLY data <= close(i-1)!)
    raw = {
        "M1_Gold_Bull":          (gld > gld.rolling(200).mean()),
        "M2_Gold_vs_SPY_Fear":   ((gld / spy) > (gld / spy).rolling(100).mean()) & ((gld / spy).pct_change(40) > 0.05),
        "M3_Gold_Copper_Recess": ((gld / cper) > (gld / cper).rolling(100).mean()) & ((gld / cper).pct_change(60) > 0.08),
        "M4_BTC_Liq_Bear":       (btc < btc.rolling(200).mean()) & (btc.rolling(50).mean() < btc.rolling(200).mean()),
        "M5_BTC_Liq_Bull":       (btc > btc.rolling(200).mean()) & (btc.pct_change(60) > 0.0),
        "M6_USD_Surge":          (uup > uup.rolling(200).mean()) & (uup.pct_change(60) > 0.03),
        "M7_TNX_Rate_Shock":     (tnx > tnx.rolling(100).mean()) & ((tnx - tnx.shift(60)) > 0.50),
        "M8_Credit_HYG_Stress":  ((hyg / ief) < (hyg / ief).rolling(50).mean()) & ((hyg / ief).pct_change(20) < -0.02),
        "M9_FRED_HY_OAS_Stress": (hy_oas_d > hy_oas_d.rolling(100).mean() + 0.50),
        "M10_VIX_Stress":        (vix > 25.0) & (vix > vix.rolling(50).mean() * 1.15),
        "M11_Oil_Infl_Shock":    (uso.pct_change(60) > 0.25),
        "M12_FRED_UNRATE_Sahm":  (sahm_val >= 0.35),
        "M13_FRED_UNRATE_Rise":  un_rising,
        "M14_FRED_NFP_Slow":     (nfp_3m < nfp_12m * 0.70) & (nfp_3m < 175.0),
        "M15_FRED_NFP_Weak":     (nfp_3m < 100.0),
        "M16_FRED_CPI_Hot":      cpi_rising,
        "M17_FRED_Curve_Inv":    (t10y2y_d < 0.0),
        "M18_FRED_Fed_Hiking":   ((dff_d - dff_d.shift(126)) > 0.50),
        "M19_DualBear_SPY_TLT":  (spy < spy.rolling(200).mean()) & (tlt < tlt.rolling(200).mean()) & (tlt.rolling(50).mean() < tlt.rolling(200).mean()),
    }
    # Shift every indicator by 1 trading day -> 100% strictly causal for day i trading!
    causal = {}
    for k, s in raw.items():
        causal[k] = s.shift(1).fillna(False).to_numpy(dtype=bool)
    return causal


def apply_macro_overlay(eq_base: pd.Series, eq_etf14: pd.Series, ind_mask: np.ndarray, mode="to_etf", weight=0.50, active_tbf=False):
    """Test using a macro indicator cleanly as an overlay on eq_base (strictly <= 1.0x unlevered!).
      - 'to_etf':   When ind_mask[i] is True, shift `weight` of portfolio into MultiETF-VT14
      - 'to_gld':   When ind_mask[i] is True, shift `weight` into Gold (GLD) if GLD>SMA100 else cash
      - 'to_tbf':   When ind_mask[i] is True, shift `weight` into TBF (-1x TLT) if TLT<SMA200 else MultiETF-VT14
      - 'to_cash':  When ind_mask[i] is True, shift `weight` into safe cash (0%)
    """
    rb = eq_base.pct_change().fillna(0.0).to_numpy()
    re = eq_etf14.pct_change().fillna(0.0).to_numpy()
    gld = DATA["GLD"]["Close"].reindex(CAL).ffill().to_numpy()
    gld_s100 = pd.Series(gld).rolling(100).mean().to_numpy()
    rg = np.zeros(T); rg[1:] = gld[1:] / gld[:-1] - 1.0
    tlt = DATA["TLT"]["Close"].reindex(CAL).ffill().to_numpy()
    tlt_s200 = pd.Series(tlt).rolling(200).mean().to_numpy()
    tbf = make_inverse_etf_df("TLT", expense_yr=0.0095).reindex(CAL).ffill()["Close"].pct_change().fillna(0.0).to_numpy()

    eq = np.empty(T)
    eq[0] = eq_base.iloc[0]
    w_prev = 0.0
    cost_bp = 10.0 / 10_000.0
    for i in range(1, T):
        w = weight if (i >= 200 and ind_mask[i]) else 0.0
        if mode == "to_etf":
            hr = re[i]
        elif mode == "to_gld":
            hr = rg[i] if gld[i - 1] > gld_s100[i - 1] else 0.0
        elif mode == "to_tbf":
            hr = tbf[i] if tlt[i - 1] < tlt_s200[i - 1] else re[i]
        else:
            hr = 0.0
        tc = abs(w - w_prev) * cost_bp
        eq[i] = eq[i - 1] * (1.0 + (1.0 - w) * rb[i] + w * hr) * (1.0 - tc)
        w_prev = w
    return pd.Series(eq, index=CAL)


def main():
    t0 = time.time()
    F = precompute_enhanced_features()
    SIGS = precompute_extra_signals(F)
    IND = build_macro_indicators()

    etf_base = SECTOR_ETFS + COUNTRY_ETFS + COMMOD_ETFS
    safe_uni = ("TLT", "IEF", "TIP", "SHY", "UUP", "GLD")
    _, eq_etf14 = run_macro_etf_rotation(etf_base, safe_havens=safe_uni, top_k=4, rebal_freq="M", score_type="13612_vol", vol_target=0.14, cost_bp=10, delay_days=1)
    r_etf14 = eq_etf14.pct_change().fillna(0.0).to_numpy()
    P_btc = build_panel_with_crypto_as_stocks(include_eth=False)

    # Our cleanest baseline after dropping EU: P1 (US + JP + HK + 1-Slot 3042.HK) uncapped & HK$50k cap!
    eq_p1, _ = run_global_customized_portfolio(P_btc, SIGS, F, r_etf14, eu_mode="drop", hk_mode="global", jp_mode="global", cap_hkd=None)
    eq_p1_50k, _ = run_global_customized_portfolio(P_btc, SIGS, F, r_etf14, eu_mode="drop", hk_mode="global", jp_mode="global", cap_hkd=50_000)

    # ==========================================================================
    # PART A: PREDICTIVE POWER AUDIT — FORWARD 60-DAY RETURNS WHEN INDICATOR = ON vs OFF
    # ==========================================================================
    print("=== PART A: MACRO INDICATOR PREDICTIVE AUDIT (FORWARD 60-TRADING-DAY RETURN: ON vs OFF, 2016-2026) ===")
    fwd = {}
    for nm, s in [
        ("SPY", DATA["SPY"]["Close"].reindex(CAL).ffill()),
        ("HSI", DATA["^HSI"]["Close"].reindex(CAL).ffill()),
        ("N225", DATA["^N225"]["Close"].reindex(CAL).ffill()),
        ("EU50", DATA["^STOXX50E"]["Close"].reindex(CAL).ffill()),
        ("ModelP1", eq_p1),
    ]:
        fwd[nm] = (s.shift(-60) / s - 1.0).to_numpy() * 100.0

    valid_w = np.arange(T) >= 200
    print(f"{'Macro Indicator (Strictly Causal)':26s} | {'Active%':>7s} | {'SPY (ON/OFF)':>13s} | {'HSI (ON/OFF)':>13s} | {'N225 (ON/OFF)':>13s} | {'EU50 (ON/OFF)':>13s} | {'ModelP1 (ON/OFF)':>16s} | {'Spread P1':>9s}")
    for k, mask in IND.items():
        m_on = valid_w & mask & np.isfinite(fwd["ModelP1"])
        m_off = valid_w & (~mask) & np.isfinite(fwd["ModelP1"])
        pct = m_on.sum() / max(1, (m_on.sum() + m_off.sum())) * 100.0
        if m_on.sum() < 15:
            continue
        def pair(key):
            return f"{np.nanmean(fwd[key][m_on]):+5.1f}/{np.nanmean(fwd[key][m_off]):+5.1f}"
        sp_p1 = np.nanmean(fwd["ModelP1"][m_on]) - np.nanmean(fwd["ModelP1"][m_off])
        print(f"{k:26s} | {pct:6.1f}% | {pair('SPY'):>13s} | {pair('HSI'):>13s} | {pair('N225'):>13s} | {pair('EU50'):>13s} | {pair('ModelP1'):>16s} | {sp_p1:+8.1f}%")

    # ==========================================================================
    # PART B: LIVE STRATEGY INTEGRATION TESTS ON P1 (NO-EU) & CAP-50k (STRICT IS vs OOS!)
    # ==========================================================================
    print("\n=== PART B: MACRO OVERLAY TESTS ON P1 (US+JP+HK+3042.HK, ZERO EU, STRICT <=1.0x) ===")
    print(fmt_row(eval_all_weather(eq_p1, "BASE P1 (No EU, No Macro Overlay)")))
    eq_p1_tbf30, _ = run_strict_bear_hedge_overlay(eq_p1, hedge_weight=0.30, mode="tbf_only")
    print(fmt_row(eval_all_weather(eq_p1_tbf30, "REF: P1 + DualBear TBF(30%)")))

    # Test individual macro indicators & smart multi-indicator composites
    # Composite 1: Macro Liquidity/Credit Stress = >=2 of (BTC_Bear, Credit_HYG, FRED_HY_OAS, Gold/SPY_Fear, VIX_Stress)
    stress_cnt = (
        IND["M4_BTC_Liq_Bear"].astype(int)
        + IND["M8_Credit_HYG_Stress"].astype(int)
        + IND["M9_FRED_HY_OAS_Stress"].astype(int)
        + IND["M2_Gold_vs_SPY_Fear"].astype(int)
        + IND["M10_VIX_Stress"].astype(int)
    )
    # Composite 2: Inflation / Fed Tightening Shock = (FRED_CPI_Hot OR FRED_Fed_Hiking) AND TLT<SMA200
    tlt_px = DATA["TLT"]["Close"].reindex(CAL).ffill().to_numpy()
    tlt_s200 = pd.Series(tlt_px).rolling(200).mean().to_numpy()
    tlt_bear_c = np.zeros(T, dtype=bool); tlt_bear_c[201:] = tlt_px[200:-1] < tlt_s200[200:-1]
    infl_tight = (IND["M16_FRED_CPI_Hot"] | IND["M18_FRED_Fed_Hiking"]) & tlt_bear_c
    # Composite 3: Real-Economy Recession Alarm = FRED_UNRATE_Sahm OR (FRED_NFP_Slow & M3_Gold_Copper_Recess)
    recess_alarm = IND["M12_FRED_UNRATE_Sahm"] | (IND["M14_FRED_NFP_Slow"] & IND["M3_Gold_Copper_Recess"])

    tests = [
        ("O1: Gold/SPY Fear -> 40% MultiETF14",        IND["M2_Gold_vs_SPY_Fear"], "to_etf", 0.40),
        ("O2: Gold/Copper Recess -> 40% MultiETF14",   IND["M3_Gold_Copper_Recess"], "to_etf", 0.40),
        ("O3: BTC Liq Bear -> 40% MultiETF14",         IND["M4_BTC_Liq_Bear"], "to_etf", 0.40),
        ("O4: USD Surge (UUP) -> 40% MultiETF14",      IND["M6_USD_Surge"], "to_etf", 0.40),
        ("O5: 10Y Yield Shock -> 35% TBF/ETF14",       IND["M7_TNX_Rate_Shock"], "to_tbf", 0.35),
        ("O6: Credit Stress (HYG/IEF) -> 50% ETF14",   IND["M8_Credit_HYG_Stress"], "to_etf", 0.50),
        ("O7: FRED HY OAS Stress -> 50% ETF14",        IND["M9_FRED_HY_OAS_Stress"], "to_etf", 0.50),
        ("O8: VIX Stress (>25) -> 50% ETF14",          IND["M10_VIX_Stress"], "to_etf", 0.50),
        ("O9: FRED Sahm Rule (UNRATE) -> 40% ETF14",   IND["M12_FRED_UNRATE_Sahm"], "to_etf", 0.40),
        ("O10: FRED NFP Slow -> 40% ETF14",            IND["M14_FRED_NFP_Slow"], "to_etf", 0.40),
        ("O11: FRED CPI Hot -> 35% TBF/ETF14",         IND["M16_FRED_CPI_Hot"], "to_tbf", 0.35),
        ("O12: FRED Curve Inv (10Y-2Y<0) -> 30% ETF",  IND["M17_FRED_Curve_Inv"], "to_etf", 0.30),
        ("O13: FRED Fed Hiking -> 35% TBF/ETF14",      IND["M18_FRED_Fed_Hiking"], "to_tbf", 0.35),
        ("O14: Stress Composite (>=2 of 5) -> 50% ETF",stress_cnt >= 2, "to_etf", 0.50),
        ("O15: Stress Composite (>=3 of 5) -> 70% ETF",stress_cnt >= 3, "to_etf", 0.70),
        ("O16: Infl/Fed Tight + TLT<200 -> 30% TBF",   infl_tight, "to_tbf", 0.30),
        ("O17: Infl/Fed Tight + TLT<200 -> 40% TBF",   infl_tight, "to_tbf", 0.40),
        ("O18: Recess Alarm (Sahm/NFP+GC) -> 40% GLD", recess_alarm, "to_gld", 0.40),
    ]
    best_curves = {}
    for nm, msk, md, w in tests:
        eq_o = apply_macro_overlay(eq_p1, eq_etf14, msk, mode=md, weight=w)
        best_curves[nm] = eq_o
        m = eval_all_weather(eq_o, nm)
        tag = "  <-- 11/11!" if m["yr_wins"] == m["yr_tot"] else ""
        print(fmt_row(m) + tag)

    # Test combining the top clean macro upgrades with P1 (No-EU) + HK$50k Live Cap!
    print("\n=== PART C: FINAL UPGRADED CHAMPIONS (DROP EU + TOP CAUSAL MACRO OVERLAYS, UNCAPPED & HK$50k CAP) ===")
    for base_lbl, base_eq in [("Uncapped P1 (No EU)", eq_p1), ("Live HK$50k P1 (No EU)", eq_p1_50k)]:
        eq_tbf, _ = run_strict_bear_hedge_overlay(base_eq, hedge_weight=0.30, mode="tbf_only")
        eq_fed_tbf = apply_macro_overlay(base_eq, eq_etf14, infl_tight, mode="to_tbf", weight=0.30)
        eq_str_tbf = apply_macro_overlay(eq_tbf, eq_etf14, stress_cnt >= 3, mode="to_etf", weight=0.50)
        eq_fed_str = apply_macro_overlay(eq_fed_tbf, eq_etf14, stress_cnt >= 3, mode="to_etf", weight=0.50)
        for sub_lbl, eq_c in [
            (f"{base_lbl} + DualBear TBF(30%)", eq_tbf),
            (f"{base_lbl} + FRED Fed/CPI TBF(30%)", eq_fed_tbf),
            (f"{base_lbl} + DualBear TBF + Stress>=3", eq_str_tbf),
            (f"{base_lbl} + FRED Fed/CPI + Stress>=3", eq_fed_str),
        ]:
            m = eval_all_weather(eq_c, sub_lbl)
            print(fmt_row(m))
            yr_s = " ".join(f"{y}:{v*100:+5.1f}" for y, v in sorted(m["yearly"].items()))
            print(f"    Years: {yr_s}")

    print(f"\nCompleted Macro Indicators Study in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
