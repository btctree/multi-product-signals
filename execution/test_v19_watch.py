#!/usr/bin/env python3
"""Offline tests for V19 upcoming_watch (own_facts.py) and Telegram NEXT ENTRY WATCH (daily_signal.py)."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "engine" / "v19_runtime"))

import daily_signal as ds  # noqa: E402


SAMPLE_BOOK = {
    "schema": "v19_target_book/1",
    "as_of_bar": "2026-12-29",
    "upcoming_watch": {
        "schema": "v19_upcoming_watch/1",
        "as_of": "2026-12-29",
        "bar": 3035,
        "next_rebal_bars": 10,
        "fx": {"USD": 7.837, "JPY": 0.0482, "HKD": 1.0},
        "markets": {
            "US": {"mt": 4, "vs200_pct": -0.07, "e50_vs200_pct": -0.41},
            "JP": {"mt": 4, "vs200_pct": -4.42, "e50_vs200_pct": -2.83},
            "HK": {"mt": 4, "vs200_pct": -9.00, "e50_vs200_pct": -6.63},
        },
        "candidates": [
            # JP stock too expensive for T4 half-slot (HK$34k > HK$9.97k) -> must be filtered out!
            {"tk": "7832.T", "mk": "JP", "ccy": "JPY", "px": 7088.0, "lot": 100, "lot_hkd": 34152.0,
             "rsi3": 22.2, "pct_hi52": 95.7, "mom90_pct": 31.0},
            # Already-held stock -> must be filtered out!
            {"tk": "HELD", "mk": "US", "ccy": "USD", "px": 100.0, "lot": 1, "lot_hkd": 784.0,
             "rsi3": 30.0, "pct_hi52": 95.0, "mom90_pct": 40.0},
            # Affordable US & JP leaders
            {"tk": "META", "mk": "US", "ccy": "USD", "px": 722.07, "lot": 1, "lot_hkd": 5661.0,
             "rsi3": 42.2, "pct_hi52": 92.9, "mom90_pct": 32.5},
            {"tk": "MRNA", "mk": "US", "ccy": "USD", "px": 251.0, "lot": 1, "lot_hkd": 1968.0,
             "rsi3": 62.4, "pct_hi52": 93.3, "mom90_pct": 88.3},
            {"tk": "3697.T", "mk": "JP", "ccy": "JPY", "px": 1325.0, "lot": 100, "lot_hkd": 6382.0,
             "rsi3": 66.6, "pct_hi52": 98.7, "mom90_pct": 47.4},
            {"tk": "IDXX", "mk": "US", "ccy": "USD", "px": 729.25, "lot": 1, "lot_hkd": 5717.0,
             "rsi3": 70.7, "pct_hi52": 99.6, "mom90_pct": 33.6},
            {"tk": "CDW", "mk": "US", "ccy": "USD", "px": 188.50, "lot": 1, "lot_hkd": 1478.0,
             "rsi3": 81.7, "pct_hi52": 99.9, "mom90_pct": 42.4},
        ],
        "on_deck": [
            {"tk": "9602.T", "mk": "JP", "ccy": "JPY", "px": 1864.5, "lot": 100, "lot_hkd": 8981.0,
             "rsi3": 30.9, "pct_hi52": 96.6, "mom90_pct": 25.3},
        ],
    },
}

OWN_BLOCK = {
    "mode": "live", "method": "own account", "trading_nav_hkd": 201076.0,
    "own": {"market": {"stock_limit_pct": 42.3, "stocks_pct": 0.0, "slots_used": 0}},
}


def t1_open_t4_filters_lots_and_held():
    lines = ds.v19_watch_lines(OWN_BLOCK, 201076.0, held_syms={"HELD", "TBF", "USDU", "BIL"}, book=SAMPLE_BOOK)
    text = "\n".join(lines)
    assert "NEXT ENTRY WATCH (V19)" in text, text
    assert "US T4 (half) · JP T4 (half) · HK T4 (half) · ETF rebal: 10 bars" in text, text
    assert "7832.T" not in text, "oversized JP lot must be filtered out in Type 4"
    assert "HELD" not in text, "already held stock must be filtered out"
    assert "<code>META</code> $722.07 · RSI3 <b>42.2</b> · 93% 52wH · +32% 90d (1 sh ~HK$5.7k)" in text, text
    assert "<code>MRNA</code> $251.00 · RSI3 <b>62.4</b> · 93% 52wH · +88% 90d (5 sh ~HK$9.8k)" in text, text
    assert "<code>3697.T</code> ¥1325 · RSI3 <b>66.6</b> · 99% 52wH · +47% 90d (100 sh ~HK$6.4k)" in text, text
    assert "<code>IDXX</code>" in text and "<code>CDW</code>" not in text, "capped at top 4"
    assert "On deck (need 90d &gt;30%): <code>9602.T</code> RSI3 30.9 · +25% 90d" in text, text
    print("t1 open T4 watch: filters oversized lots & held stocks, sizes half-slots, shows top 4 + on-deck OK")


def t2_blocked_us_shows_ema50_proximity_and_fallback():
    b = {
        "schema": "v19_target_book/1",
        "upcoming_watch": {
            "bar": 3030, "next_rebal_bars": 0,
            "markets": {
                "US": {"mt": 6, "vs200_pct": 0.13, "e50_vs200_pct": -0.38},
                "JP": {"mt": 3, "vs200_pct": -6.0, "e50_vs200_pct": -4.0},
                "HK": {"mt": 6, "vs200_pct": -8.0, "e50_vs200_pct": -5.0},
            },
            "candidates": [
                {"tk": "META", "mk": "US", "ccy": "USD", "px": 722.0, "lot": 1, "lot_hkd": 5661.0,
                 "rsi3": 42.2, "pct_hi52": 92.9, "mom90_pct": 32.5},
            ],
            "on_deck": [],
        },
    }
    text = "\n".join(ds.v19_watch_lines(OWN_BLOCK, 201076.0, held_syms=set(), book=b))
    assert "US T6 (blocked, e50 -0.4%)" in text, text
    assert "ETF rebal: tonight" in text, text
    assert "waiting on gate unlock" in text and "(3 sh ~HK$17.0k)" in text, text
    print("t2 blocked markets: shows e50 proximity, tonight rebalance, and full-slot waiting candidates OK")


def t3_fallback_without_upcoming_watch_and_html_escape():
    old_book = {
        "schema": "v19_target_book/1",
        "own_facts": {"bar": 3035, "mt": {"US": [4], "JP": [4], "HK": [4]}},
    }
    text = "\n".join(ds.v19_watch_lines(OWN_BLOCK, 201076.0, held_syms=set(), book=old_book))
    assert "US T4 (half) · JP T4 (half) · HK T4 (half) · ETF rebal: 10 bars" in text, text
    assert "populates after the next nightly V19 build" in text, text

    evil = {
        "schema": "v19_target_book/1",
        "upcoming_watch": {
            "bar": 3035, "next_rebal_bars": 10,
            "markets": {"US": {"mt": 1}},
            "candidates": [{"tk": "A<b>&", "mk": "US", "ccy": "USD", "px": 10.0, "lot": 1,
                            "lot_hkd": 78.0, "rsi3": 30.0, "pct_hi52": 95.0, "mom90_pct": 35.0}],
            "on_deck": [],
        },
    }
    etext = "\n".join(ds.v19_watch_lines(OWN_BLOCK, 201076.0, held_syms=set(), book=evil))
    assert "<b>&" not in etext and "A&lt;b&gt;&amp;" in etext, etext
    # Slots full or no room
    full_blk = {"mode": "live", "own": {"market": {"stock_limit_pct": 40.0, "stocks_pct": 39.5, "slots_used": 10}}}
    ftext = "\n".join(ds.v19_watch_lines(full_blk, 201076.0, held_syms=set(), book=SAMPLE_BOOK))
    assert "All 10 stock slots are in use" in ftext, ftext
    print("t3 old-book fallback, HTML escaping, and full-slots guard OK")


def t4_upcoming_watch_builder_offline():
    import numpy as np
    import pandas as pd
    import own_facts as OF

    CAL = pd.bdate_range("2025-01-02", periods=270)
    T = len(CAL) - 1
    t = np.arange(len(CAL), dtype=float)
    # Stock 0: strong uptrend (+45% 90d) with a recent 2-day dip -> qualifies as candidate!
    c0 = 100.0 * np.exp(0.0042 * t)
    c0[T - 2] *= 0.975
    c0[T - 1] *= 0.965
    # Stock 1: steady uptrend ~+27.5% 90d with dip -> on-deck!
    c1 = 50.0 * np.exp(0.0031 * t)
    c1[T - 2] *= 0.975
    c1[T - 1] *= 0.965
    Close = np.column_stack([c0, c1])
    VALID = np.ones_like(Close, dtype=bool)
    ATR14 = Close * 0.025
    MOM90 = np.full_like(Close, np.nan)
    MOM90[90:] = Close[90:] / Close[:-90] - 1.0
    SMA50 = pd.DataFrame(Close).rolling(50).mean().to_numpy()
    SMA200 = pd.DataFrame(Close).rolling(200).mean().to_numpy()
    idx_df = pd.DataFrame({"Close": 7000.0 + 2.0 * t}, index=CAL)
    proj = {
        "CAL": CAL,
        "ext": {
            "pan": {"VALID": VALID, "Close": Close, "ATR14": ATR14, "MOM90": MOM90,
                    "SMA50": SMA50, "SMA200": SMA200, "tickers": ["AAA", "BBB"], "mkts": ["US", "US"]},
            "DATA": {"^GSPC": idx_df, "USDJPY=X": pd.DataFrame({"Close": np.full(len(CAL), 155.0)}, index=CAL)},
            "real": {"HKD_RATE": pd.Series(7.80, index=CAL)},
            "ctry": {"US": np.full(len(CAL), 2, dtype=int), "JP": np.full(len(CAL), 4, dtype=int),
                     "HK": np.full(len(CAL), 4, dtype=int)},
        },
    }
    w = OF.upcoming_watch(proj, {"US": "^GSPC"})
    assert w["schema"] == "v19_upcoming_watch/1" and w["bar"] == T, w
    assert w["markets"]["US"]["mt"] == 2 and w["markets"]["US"]["vs200_pct"] > 0, w["markets"]
    assert len(w["candidates"]) == 1 and w["candidates"][0]["tk"] == "AAA", w["candidates"]
    assert w["candidates"][0]["rsi3"] < 40.0 and w["candidates"][0]["mom90_pct"] > 30.0, w["candidates"][0]
    assert len(w["on_deck"]) == 1 and w["on_deck"][0]["tk"] == "BBB", w["on_deck"]
    # Verify daily_signal renders the builder's output cleanly
    rendered = "\n".join(ds.v19_watch_lines(OWN_BLOCK, 200000.0, held_syms=set(),
                                            book={"schema": "v19_target_book/1", "upcoming_watch": w}))
    assert "<code>AAA</code>" in rendered and "<code>BBB</code>" in rendered, rendered
    print("t4 own_facts.upcoming_watch builder -> daily_signal.v19_watch_lines end-to-end OK")


if __name__ == "__main__":
    t1_open_t4_filters_lots_and_held()
    t2_blocked_us_shows_ema50_proximity_and_fallback()
    t3_fallback_without_upcoming_watch_and_html_escape()
    t4_upcoming_watch_builder_offline()
    print("ALL V19 WATCH TESTS PASS")
