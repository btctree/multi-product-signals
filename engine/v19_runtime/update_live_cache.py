import sys as _sys; _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v19_paths import ROOT, SCRATCH  # was: two hardcoded Windows paths
"""Incremental Live Market Data & FRED Updater for the Multi-Product Dashboard.

Pulls ONLY the missing bars since the last cached date across all 990 tickers
(US/JP/HK/EU stocks, macro indices, FX pairs, Commodity/Sector/Bond ETFs, BTC/ETH)
plus official FRED macro CSVs, then rebuilds `price_cache.pkl` and `aligned_panel.pkl`
dynamically up to the latest real market close.
"""
import datetime as dt
import os
import pickle
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

import sys as _sys, pathlib as _pl; _sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))
from v19_paths import ROOT  # was: Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT / "engine"))

from config import COST_BP, MIN_ATR_BY_MARKET, STRAT
from indicators import add_features
from model_d3e1 import d3_series
from universe import market_of

CACHE_PKL = SCRATCH / "price_cache.pkl"
FAST_PKL = SCRATCH / "aligned_panel.pkl"
FRED_DIR = SCRATCH / "fred_cache"
EQ_MARKETS = ("US", "HK", "JP", "EU")
BLOCKED_EU_SUFFIXES = (".L", ".SW", ".CO", ".ST", ".OL")
FRED_SERIES = ("CPIAUCSL", "UNRATE", "PAYEMS", "T10Y2Y", "DFF", "BAMLH0A0HYM2")


def ccy_of(t: str) -> str:
    if t.endswith(".HK"): return "HKD"
    if t.endswith(".T"): return "JPY"
    if t.endswith(".L"): return "GBP"
    if t.endswith(".SW"): return "CHF"
    if t.endswith(".CO"): return "DKK"
    if t.endswith(".ST"): return "SEK"
    if t.endswith(".OL"): return "NOK"
    if "." in t: return "EUR"
    return "USD"


def update_fred_cache() -> int:
    FRED_DIR.mkdir(parents=True, exist_ok=True)
    ok = 0
    for code in FRED_SERIES:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={code}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=4) as resp:
                raw = resp.read()
            if len(raw) > 200 and b"," in raw[:100]:
                out = FRED_DIR / f"{code}.csv"
                tmp = out.with_suffix(".tmp")
                tmp.write_bytes(raw)
                os.replace(tmp, out)
                ok += 1
        except Exception as e:
            print(f"[live-fred] {code} skipped ({e})")
    return ok


def rebuild_aligned_panel(data: dict) -> dict:
    """Rebuild aligned_panel.pkl dynamically up to latest available bars (exact fast_audit schema)."""
    t0 = time.time()
    p = dict(STRAT)
    eq_tickers = sorted([t for t in data if market_of(t) in EQ_MARKETS])
    all_dates = sorted(set().union(*[set(data[t].index) for t in eq_tickers if len(data[t])]))
    cal = pd.DatetimeIndex(all_dates)
    T, N = len(cal), len(eq_tickers)
    date_pos = {d: i for i, d in enumerate(cal)}

    Open = np.full((T, N), np.nan)
    High = np.full((T, N), np.nan)
    Low = np.full((T, N), np.nan)
    Close = np.full((T, N), np.nan)
    Vol = np.full((T, N), np.nan)
    SMA200 = np.full((T, N), np.nan)
    SMA50 = np.full((T, N), np.nan)
    RSI3 = np.full((T, N), np.nan)
    ATR14 = np.full((T, N), np.nan)
    MOM90 = np.full((T, N), np.nan)
    HI52 = np.full((T, N), np.nan)
    SIG_E = np.zeros((T, N), dtype=bool)
    SIG_D3 = np.zeros((T, N), dtype=bool)
    VALID = np.zeros((T, N), dtype=bool)

    mkts = [market_of(t) for t in eq_tickers]
    ccys = [ccy_of(t) for t in eq_tickers]
    costs = np.array([COST_BP[m] / 10_000.0 for m in mkts], dtype=np.float64)
    blocked_eu = np.array([m == "EU" and t.endswith(BLOCKED_EU_SUFFIXES) for t, m in zip(eq_tickers, mkts)], dtype=bool)

    for j, t in enumerate(eq_tickers):
        df = data[t]
        if df is None or len(df) < 30:
            continue
        f = add_features(df, p)
        d3 = d3_series(f, mkts[j])
        rows = np.array([date_pos[d] for d in f.index], dtype=np.int32)
        VALID[rows, j] = True
        Open[rows, j] = f["Open"].to_numpy(float)
        High[rows, j] = f["High"].to_numpy(float)
        Low[rows, j] = f["Low"].to_numpy(float)
        Close[rows, j] = f["Close"].to_numpy(float)
        Vol[rows, j] = f["Volume"].to_numpy(float) if "Volume" in f.columns else np.nan
        SMA200[rows, j] = f["sma_trend"].to_numpy(float)
        SMA50[rows, j] = f["sma_fast"].to_numpy(float)
        RSI3[rows, j] = f["rsi"].to_numpy(float)
        ATR14[rows, j] = f["atr"].to_numpy(float)
        MOM90[rows, j] = f["mom_90"].to_numpy(float)
        HI52[rows, j] = f["hi_52w"].to_numpy(float)

        c = Close[rows, j]
        st = SMA200[rows, j]
        sf = SMA50[rows, j]
        r = RSI3[rows, j]
        a = ATR14[rows, j]
        m90 = MOM90[rows, j]
        hi = HI52[rows, j]
        matr = MIN_ATR_BY_MARKET.get(mkts[j], 0.012)
        with np.errstate(invalid="ignore", divide="ignore"):
            is_e = (
                np.isfinite(st) & np.isfinite(a) & np.isfinite(m90) & np.isfinite(hi)
                & (c > st) & (sf > st) & (m90 > 0.30) & (r < 25.0)
                & (a / c > matr) & (c >= 0.88 * hi)
            )
        SIG_E[rows, j] = is_e
        SIG_D3[rows, j] = d3

    fx_series = {"USD": np.ones(T), "HKD": np.ones(T)}
    if "USDJPY=X" in data:
        fx_series["JPY"] = (1.0 / data["USDJPY=X"]["Close"].reindex(cal).ffill().bfill()).to_numpy(float)
    if "EURUSD=X" in data:
        eu = data["EURUSD=X"]["Close"].reindex(cal).ffill().bfill().to_numpy(float)
        fx_series["EUR"] = eu
        fx_series["DKK"] = eu
    if "GBPUSD=X" in data:
        fx_series["GBP"] = data["GBPUSD=X"]["Close"].reindex(cal).ffill().bfill().to_numpy(float)
    if "USDCHF=X" in data:
        fx_series["CHF"] = (1.0 / data["USDCHF=X"]["Close"].reindex(cal).ffill().bfill()).to_numpy(float)

    FX = np.ones((T, N), dtype=np.float64)
    for j, ccy in enumerate(ccys):
        if ccy in fx_series:
            FX[:, j] = fx_series[ccy]

    panel = {
        "cal": cal, "tickers": eq_tickers, "mkts": mkts, "ccys": ccys,
        "costs": costs, "blocked_eu": blocked_eu,
        "VALID": VALID, "Open": Open, "High": High, "Low": Low, "Close": Close, "Vol": Vol,
        "SMA200": SMA200, "SMA50": SMA50, "RSI3": RSI3, "ATR14": ATR14, "MOM90": MOM90, "HI52": HI52,
        "SIG_E": SIG_E, "SIG_D3": SIG_D3, "FX": FX,
    }
    tmp = FAST_PKL.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        pickle.dump(panel, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, FAST_PKL)
    print(f"[live-panel] Rebuilt aligned_panel ({T} days x {N} equities, max={cal[-1].date()}) in {time.time()-t0:.1f}s")
    return panel


def update_all(batch_size: int = 80, force_fred: bool = True) -> dict:
    """Incrementally fetch latest bars for all cached tickers + FRED and rebuild aligned_panel.pkl."""
    import yfinance as yf

    t0 = time.time()
    with open(CACHE_PKL, "rb") as f:
        data = pickle.load(f)

    # Determine incremental fetch start date from SPY (with 7-day overlap to catch adjustments/holidays)
    spy_max = data["SPY"].index.max() if "SPY" in data else pd.Timestamp("2026-07-01")
    fetch_start = (spy_max - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    today_str = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    tickers = sorted(data.keys())
    print(f"[live-cache] Incremental Yahoo Finance update for {len(tickers)} tickers ({fetch_start} -> {today_str})...")

    updated = 0
    for start_i in range(0, len(tickers), batch_size):
        batch = tickers[start_i:start_i + batch_size]
        try:
            df = yf.download(
                batch, start=fetch_start, end=today_str, interval="1d",
                auto_adjust=True, group_by="ticker", progress=False, threads=True,
            )
            if df is None or df.empty:
                continue
            is_multi = isinstance(df.columns, pd.MultiIndex)
            for tk in batch:
                try:
                    sub = df[tk] if (is_multi and tk in df.columns.get_level_values(0)) else (df if not is_multi and len(batch) == 1 else None)
                    if sub is None or sub.empty:
                        continue
                    cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in sub.columns]
                    sub = sub[cols].copy()
                    sub.index = pd.to_datetime(sub.index).tz_localize(None)
                    sub = sub.dropna(subset=["Close"])
                    if sub.empty:
                        continue
                    old = data[tk]
                    old.index = pd.to_datetime(old.index).tz_localize(None)
                    # Keep historical rows strictly before new block, append fresh bars
                    cutoff = sub.index.min()
                    merged = pd.concat([old.loc[old.index < cutoff], sub]).sort_index()
                    merged = merged[~merged.index.duplicated(keep="last")]
                    data[tk] = merged
                    updated += 1
                except Exception:
                    continue
        except Exception as e:
            print(f"[live-cache] batch {start_i} warning: {e}")

    fred_ok = update_fred_cache() if force_fred else 0

    if updated > 0:
        tmp = CACHE_PKL.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, CACHE_PKL)
        rebuild_aligned_panel(data)
    new_spy_max = data["SPY"].index.max() if "SPY" in data else spy_max
    print(f"[live-cache] Updated {updated}/{len(tickers)} tickers & {fred_ok}/{len(FRED_SERIES)} FRED files | SPY max: {spy_max.date()} -> {new_spy_max.date()} in {time.time()-t0:.1f}s")
    return {"updated": updated, "total": len(tickers), "fred_ok": fred_ok, "old_max": str(spy_max.date()), "new_max": str(new_spy_max.date())}


if __name__ == "__main__":
    update_all()
