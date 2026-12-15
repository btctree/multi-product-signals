"""Build price_cache.pkl + aligned_panel.pkl from nothing.

Antigravity's update_live_cache.py is incremental: it reads the existing pickle and
takes its ticker list from the cache's own keys, so it cannot start from an empty
directory. CI needs a cold path, because the two pickles are ~400 MB and are never
committed.

The ticker set comes from cache_tickers.json (exported from Antigravity's live cache
on 2026-12-14), not from re-deriving a universe: a drifted universe would silently
change the panel's column set and make the backtest non-comparable.

The download and cleaning repeat how Antigravity built its own cache (yahoo_fetch.py
says exactly what was copied): start 2015-05-02, auto-adjusted bars with keepna, one
trading calendar per request, rows without a positive close dropped, more than 260 rows
kept. The panel is then built by update_live_cache.rebuild_aligned_panel, unchanged.

Fails closed: nothing is written unless SPY and every REQUIRED_SYMBOLS ticker came back,
at most MAX_MISSING_SHARE of the list is missing (not counting the KNOWN_DEAD names Yahoo
no longer serves), and the FRED files pass
update_live_cache.fred_problems (if FRED cannot be reached: CPI from the BLS public API, or
the committed fred_seed/ copy while no newer CPI print is needed). Which tickers are missing (if any) is
recorded in <cache>/cache_meta.json, and the book copies it.

A cold build will NOT reproduce Antigravity's cache to the cent: Yahoo re-bases adjusted
history after every dividend, and Antigravity's cache was spliced together over months.
build_target_book --parity measures the gap and records it in the book.

No credentials are required. Prices come from yfinance, macro series from the public
FRED CSV endpoint.

    python cold_build_cache.py [--start 2015-05-02] [--pause 1.5]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pickle
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from v19_paths import PRICE_CACHE, PANEL_CACHE, SCRATCH  # noqa: E402
import yahoo_fetch as Y  # noqa: E402

MAX_MISSING_SHARE = 0.01
# In cache_tickers.json but no longer served by Yahoo (seen 15 Dec 2026): AES, KVUE and TECH
# were delisted (Antigravity's cache ends them 4 Dec, 30 Oct, 1 Dec); CT=F (cotton) came
# back empty on every try. Missing ones from this list do not use up MAX_MISSING_SHARE.
KNOWN_DEAD = ("AES", "CT=F", "KVUE", "TECH")
META_JSON = SCRATCH / "cache_meta.json"


def load_tickers() -> list[str]:
    d = json.loads((HERE / "cache_tickers.json").read_text(encoding="utf-8"))
    return list(d["tickers"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=Y.START)
    ap.add_argument("--pause", type=float, default=1.5, help="seconds between Yahoo requests")
    a = ap.parse_args()

    import update_live_cache as U

    t0 = time.time()
    tickers = load_tickers()
    print(f"[cold] building cache for {len(tickers)} tickers from {a.start}", flush=True)
    data, missing = Y.fetch_history(tickers, start=a.start, pause=a.pause)
    print(f"[cold] got {len(data)}/{len(tickers)}; {len(missing)} missing: {missing[:30]}", flush=True)

    problems = []
    req_missing = [s for s in U.REQUIRED_SYMBOLS if s not in data]
    if req_missing:
        problems.append(f"required tickers missing: {req_missing}")
    # a large shortfall means Yahoo throttled us, not that the tickers are gone
    unexpected = [t for t in missing if t not in KNOWN_DEAD]
    if len(unexpected) > MAX_MISSING_SHARE * len(tickers):
        problems.append(f"{len(unexpected)} of {len(tickers)} tickers missing besides the known "
                        f"dead {list(KNOWN_DEAD)} (more than {MAX_MISSING_SHARE:.0%}) - rerun")
    fred = U.update_fred_cache()
    if "SPY" in data:
        problems += U.fred_problems(fred, data["SPY"].index.max())
    if problems:
        for p in problems:
            print(f"[cold] FATAL: {p}. Refusing to write.", file=sys.stderr, flush=True)
        return 3

    SCRATCH.mkdir(parents=True, exist_ok=True)
    tmp = PRICE_CACHE.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, PRICE_CACHE)
    print(f"[cold] wrote {PRICE_CACHE} ({PRICE_CACHE.stat().st_size/1e6:.0f} MB)", flush=True)

    U.rebuild_aligned_panel(data)
    print(f"[cold] wrote {PANEL_CACHE} ({PANEL_CACHE.stat().st_size/1e6:.0f} MB)", flush=True)
    meta = {
        "built": "cold", "built_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "start": a.start, "tickers": len(tickers), "kept": len(data), "missing": missing,
        "missing_unexpected": [t for t in missing if t not in KNOWN_DEAD],
        "fred": fred, "seconds": round(time.time() - t0),
    }
    META_JSON.write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"[cold] done in {time.time() - t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
