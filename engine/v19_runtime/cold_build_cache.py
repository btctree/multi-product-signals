"""Build price_cache.pkl + aligned_panel.pkl from nothing.

Antigravity's update_live_cache.py is incremental: it reads the existing pickle and
takes its ticker list from the cache's own keys, so it cannot start from an empty
directory. CI needs a cold path, because the two pickles are ~380 MB and are never
committed.

The ticker set comes from cache_tickers.json (exported from Antigravity's live cache
on 2026-12-14), not from re-deriving a universe: a drifted universe would silently
change the panel's column set and make the backtest non-comparable.

No credentials are required. Prices come from yfinance, macro series from the public
FRED CSV endpoint.

    python cold_build_cache.py [--start 2015-01-01] [--batch 60]
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from v19_paths import PRICE_CACHE, PANEL_CACHE, SCRATCH  # noqa: E402

# a ticker missing this many rows is treated as a failed download, not a short history
MIN_ROWS = 200


def load_tickers() -> list[str]:
    d = json.loads((HERE / "cache_tickers.json").read_text(encoding="utf-8"))
    return list(d["tickers"])


def fetch_prices(tickers: list[str], start: str, batch: int) -> dict:
    import pandas as pd
    import yfinance as yf

    data: dict = {}
    t0 = time.time()
    end = (pd.Timestamp.today() + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    for i in range(0, len(tickers), batch):
        chunk = tickers[i:i + batch]
        try:
            df = yf.download(chunk, start=start, end=end, interval="1d", auto_adjust=True,
                             group_by="ticker", progress=False, threads=True)
        except Exception as e:
            print(f"[cold] batch {i} failed: {e}", flush=True)
            continue
        if df is None or df.empty:
            continue
        multi = isinstance(df.columns, pd.MultiIndex)
        for tk in chunk:
            try:
                if multi:
                    if tk not in df.columns.get_level_values(0):
                        continue
                    sub = df[tk]
                else:
                    sub = df if len(chunk) == 1 else None
                if sub is None or sub.empty:
                    continue
                cols = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in sub.columns]
                sub = sub[cols].copy()
                sub.index = pd.to_datetime(sub.index).tz_localize(None)
                sub = sub.dropna(subset=["Close"])
                if len(sub) >= MIN_ROWS:
                    data[tk] = sub
            except Exception:
                continue
        print(f"[cold] {min(i + batch, len(tickers)):>4}/{len(tickers)}  kept {len(data)}  "
              f"{time.time() - t0:.0f}s", flush=True)
    return data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--batch", type=int, default=60)
    a = ap.parse_args()

    import update_live_cache as U

    tickers = load_tickers()
    print(f"[cold] building cache for {len(tickers)} tickers from {a.start}", flush=True)
    data = fetch_prices(tickers, a.start, a.batch)

    missing = sorted(set(tickers) - set(data))
    print(f"[cold] got {len(data)}/{len(tickers)}; {len(missing)} missing", flush=True)
    if "SPY" not in data:
        print("[cold] FATAL: SPY missing — the calendar anchor. Refusing to write.", file=sys.stderr)
        return 2
    # a large shortfall means Yahoo throttled us, not that the tickers are gone
    if len(data) < 0.90 * len(tickers):
        print(f"[cold] FATAL: only {len(data)/len(tickers):.1%} of tickers downloaded. "
              f"Refusing to write a thin cache — rerun.", file=sys.stderr)
        print(f"[cold] missing sample: {missing[:25]}", file=sys.stderr)
        return 3

    SCRATCH.mkdir(parents=True, exist_ok=True)
    tmp = PRICE_CACHE.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, PRICE_CACHE)
    print(f"[cold] wrote {PRICE_CACHE} ({PRICE_CACHE.stat().st_size/1e6:.0f} MB)", flush=True)

    n_fred = U.update_fred_cache()
    print(f"[cold] FRED {n_fred}/{len(U.FRED_SERIES)}", flush=True)

    U.rebuild_aligned_panel(data)
    print(f"[cold] wrote {PANEL_CACHE} ({PANEL_CACHE.stat().st_size/1e6:.0f} MB)", flush=True)
    if missing:
        (SCRATCH / "cold_build_missing.json").write_text(json.dumps(missing, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
