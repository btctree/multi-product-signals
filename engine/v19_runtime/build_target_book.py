"""Compute V19-Cap30-Live's target book and write it to data/v19_target_book.json.

This is ADVISORY ONLY. Nothing in execution/ reads the file it writes; the live bot
still runs D3+E1 and places every order itself. Swapping the live model is a separate,
board-reviewed change. The file exists so the dashboard can show what V19 would hold
and so the two models can be compared on a real forward record.

Why this runs in CI and not on the trading VM: a single V19 run peaks at ~1.58 GB RSS,
almost all of it at import (unpickling the caches and building the 3023x888 panel).
The VM has 946 MB of RAM with ~491 MB free, and no pandas. See engine/v19_runtime/README.md.

Usage:
    python build_target_book.py [--refresh] [--out PATH]
      --refresh   pull new bars into the cache first (yfinance + FRED, no credentials)
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

import v19_paths  # noqa: F401  (resolves ROOT/SCRATCH for the vendored modules)


def build() -> dict:
    import numpy as np  # noqa: F401
    import pandas as pd

    import v14_clean_engine as V14
    import v16_clean_engine as V16
    import v17_clean_engine as V17
    import v19_live_engine as V19
    from test_components import CAL, DATA, P, COUNTRY_IDX
    from validate_v4_frontier import compute_v4_mtype_custom
    from macro_indicators_study import build_macro_indicators

    real_etfs = V14.load_real_etf_and_fx(CAL)
    real_etfs["BIL"] = V19.load_real_bil_df()
    for s in ("TBF", "USDU", "PDBC", "HKD=X", "BIL"):
        DATA[s] = real_etfs[s]

    IND = build_macro_indicators()
    ctry_mt = {m: compute_v4_mtype_custom(DATA[i], ci_thr=54.0, er_thr=0.22)
               for m, i in COUNTRY_IDX.items()}
    v16_reg = V16.compute_v16_regimes(P, DATA, real_etfs, CAL, IND, ctry_mt)
    pan = V19.build_v19_panels(P, DATA, real_etfs, CAL)["strict"]

    r = V19.run_v19_live_engine(
        pan, DATA, real_etfs, CAL, IND, v16_reg, ctry_mt,
        start_hkd=V19.START_CAPITAL_HKD_V19, max_single_etf_wt=0.30,
    )
    m = V14.compute_v14_honest_metrics(r["eq"], DATA["SHY"]["Close"])

    nav = float(r["eq"].iloc[-1])
    stocks = [
        {"ticker": h["tk"], "market": h["mk"], "shares": int(h["sh"]),
         "weight_pct": round(float(h["wt"]), 2), "stop": round(float(h["st"]), 4),
         "entry": round(float(h["ep"]), 4), "last": round(float(h["xp"]), 4),
         "signal": h["sg"], "entered": str(h["en"]), "held_days": int(h["hd"]),
         "open_return_pct": round(float(h["rt"]), 2)}
        for h in r["open_holdings"]
    ]
    etfs = [
        {"ticker": s, "shares": int(v["sh"]), "px_usd": round(float(v["px_usd"]), 4),
         "hkd": round(float(v["hkd"]), 2), "weight_pct": round(float(v["wt_pct"]), 2)}
        for s, v in sorted(r["live_etfs"].items())
    ]
    cash = {k: round(float(v), 2) for k, v in r["live_cash_by_ccy"].items()}
    cash_hkd_equiv = round(float(r["live_cash_hkd"]), 2)

    return {
        "schema": "v19_target_book/1",
        "advisory_only": True,
        "note": ("What V19-Cap30-Live would hold. The live bot runs D3+E1 and does not "
                 "read this file. Not an instruction to trade."),
        "model": "V19-Cap30-Live",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of_bar": str(CAL[-1].date()),
        "bars": int(len(CAL)),
        "start_capital_hkd": float(V19.START_CAPITAL_HKD_V19),
        "sim_nav_hkd": round(nav, 2),
        "backtest": {"cagr_pct": round(float(m["cagr"]), 2),
                     "max_dd_pct": round(float(m["dd"]), 2),
                     "sharpe_rf3": round(float(m["sh_rf3"]), 3)},
        "split_pct": {
            "stocks": round(sum(s["weight_pct"] for s in stocks), 2),
            "etfs": round(sum(e["weight_pct"] for e in etfs), 2),
            "cash": round(100.0 - sum(s["weight_pct"] for s in stocks)
                          - sum(e["weight_pct"] for e in etfs), 2),
        },
        "stocks": stocks,
        "etfs": etfs,
        "cash_by_ccy": cash,
        "cash_hkd_equiv": cash_hkd_equiv,
        "guards": {"max_gross": r["max_gross"],
                   "min_cash_ccy": r["min_cash_ccy"],
                   "max_non_cash_etf_realized_wt": r["max_non_cash_etf_realized_wt"],
                   "max_non_cash_etf_sym": r["max_non_cash_etf_sym"],
                   "tlt_tbf_overlap_days": r["tlt_tbf_overlap_days"]},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="pull new bars before building")
    ap.add_argument("--out", default=str(REPO / "data" / "v19_target_book.json"))
    a = ap.parse_args()

    if a.refresh:
        print("[v19] refreshing cache (yfinance + FRED, no credentials)...", flush=True)
        rc = subprocess.call([sys.executable, str(HERE / "update_live_cache.py")], cwd=str(HERE))
        if rc != 0:
            print(f"[v19] cache refresh failed rc={rc}; aborting rather than "
                  f"publishing a stale book", file=sys.stderr)
            return rc

    book = build()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(book, indent=1) + "\n", encoding="utf-8")

    print(f"[v19] as of {book['as_of_bar']}  NAV HK${book['sim_nav_hkd']:,.0f}  "
          f"{len(book['stocks'])} stocks + {len(book['etfs'])} ETFs")
    for s in book["stocks"]:
        print(f"       {s['ticker']:<9} {s['market']:<3} {s['shares']:>7,} sh  "
              f"{s['weight_pct']:>5.2f}%  stop {s['stop']}")
    for e in book["etfs"]:
        print(f"       {e['ticker']:<9} ETF {e['shares']:>7,} sh  {e['weight_pct']:>5.2f}%")
    print(f"       cash {book['split_pct']['cash']:.2f}%  -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
