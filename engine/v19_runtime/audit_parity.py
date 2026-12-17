"""How far does V19 on THIS cache land from the audited V19 run?

The audit pack (Antigravity's v19_cap30_pack, v19_verified_results.json) ran V19-Cap30-Live
from 2015-05-04 to 2026-12-11 at HK$200,000 on Antigravity's own price cache and the real
ETF CSVs now frozen in data_real_etfs/. Its reproduce script demands the end NAV within
HK$1 and exactly 579 closed trades.

This runs the same model on the cache in V19_CACHE_DIR, cut at 2026-12-11 (the panel is
masked by date exactly as test_components masks it at SPY's last bar), with those frozen
ETF CSVs, and reports the difference. The gap comes only from the price cache: a CI
cache is downloaded fresh from Yahoo, whose adjusted history is re-based after every
dividend, while Antigravity's was spliced together over months.

It never fails on a gap - the book records it so the owner can see it. On Antigravity's
own cache it must report a gap of exactly zero (that is how this script was checked).

"status" (Antigravity patch 04, 17 Dec 2026) labels the gap: "drift" when the end NAV is
more than DRIFT_END_PCT from the audited run's or the open tickers differ, with
"drift_reasons" saying which; "ok" otherwise. It is a label only: it never fails the build,
blocks or changes the book, and nothing reads it (book_checks checks only that the
audit_parity block is there). A CI cache is downloaded fresh and lands about 26% below the
audited end NAV with other open tickers (README, "A CI rebuild does not reproduce ..."),
so expect "drift" every night; it is news only if it ever turns "ok" or the gap jumps.

    python audit_parity.py [--out parity.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# v19_verified_results.json, "exact_200k_v19_cap30_live" (V19-Cap30-Live audit pack, 2026-12-14)
AUDITED = {
    "source": "V19-Cap30-Live audit pack (v19_verified_results.json, 2026-12-14)",
    "first_bar": "2015-05-04",
    "as_of_bar": "2026-12-11",
    "bars": 3023,
    "end_hkd": 3529807.55,
    "trades_n": 579,
    "open_n": 7,
    "open_tickers": ["7832.T", "BBY", "BDX", "COP", "CRWD", "PANW", "TMO"],
    "cagr_pct": 28.06,
    "max_dd_pct": -13.91,
}
DRIFT_END_PCT = 10.0     # |end NAV gap| in % above which (or other open tickers) the label is "drift"


def parity_status(gap: dict) -> tuple:
    """("ok" | "drift", [why]) for a gap as run() builds it: drift when |end_pct| is above
    DRIFT_END_PCT or the open tickers differ from the audited run's."""
    why = []
    if abs(gap["end_pct"]) > DRIFT_END_PCT:
        why.append(f"end NAV {gap['end_pct']:+.2f}% from the audited run (more than {DRIFT_END_PCT:g}%)")
    if not gap["same_open_tickers"]:
        why.append("open tickers differ from the audited run's")
    return ("drift" if why else "ok"), why


def run() -> dict:
    import v19_run as R

    t0 = time.time()
    CAL, P, DATA, CIDX = R.load_market(cal_end=AUDITED["as_of_bar"])
    R.point_engine_at(R.FROZEN_ETF_DIR)
    r, m, _ = R.run_canonical(CAL, P, DATA, CIDX)
    end = float(r["eq"].iloc[-1])
    mine = {
        "first_bar": str(CAL[0].date()), "as_of_bar": str(CAL[-1].date()), "bars": int(len(CAL)),
        "end_hkd": round(end, 2), "trades_n": len(r["closed_trades"]), "open_n": len(r["open_holdings"]),
        "open_tickers": sorted(h["tk"] for h in r["open_holdings"]),
        "cagr_pct": round(float(m["cagr"]), 2), "max_dd_pct": round(float(m["dd"]), 2),
        "etf_csvs": "frozen audited copies (data_real_etfs/)",
    }
    gap = {
        "end_hkd": round(end - AUDITED["end_hkd"], 2) + 0.0,
        "end_pct": round(100.0 * (end / AUDITED["end_hkd"] - 1.0), 3) + 0.0,
        "trades_n": mine["trades_n"] - AUDITED["trades_n"],
        "cagr_pp": round(mine["cagr_pct"] - AUDITED["cagr_pct"], 2),
        "same_open_tickers": mine["open_tickers"] == AUDITED["open_tickers"],
        "same_calendar": (mine["first_bar"], mine["as_of_bar"], mine["bars"])
                         == (AUDITED["first_bar"], AUDITED["as_of_bar"], AUDITED["bars"]),
    }
    exact = abs(gap["end_hkd"]) <= 1.0 and gap["trades_n"] == 0
    status, drift_reasons = parity_status(gap)
    return {"status": status, "drift_reasons": drift_reasons, "reproduces_audit": exact,
            "audited": AUDITED, "this_cache": mine, "gap": gap, "seconds": round(time.time() - t0, 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    res = run()
    txt = json.dumps(res, indent=1)
    if a.out:
        Path(a.out).write_text(txt + "\n", encoding="utf-8")
    print(f"[parity] this cache: HK${res['this_cache']['end_hkd']:,.2f}, {res['this_cache']['trades_n']} trades"
          f" | audited HK${AUDITED['end_hkd']:,.2f}, {AUDITED['trades_n']} trades"
          f" | gap {res['gap']['end_pct']:+.3f}% / {res['gap']['trades_n']:+d} trades"
          f" | reproduces audit: {res['reproduces_audit']} | {res['status']}"
          + (f" ({'; '.join(res['drift_reasons'])})" if res["drift_reasons"] else ""), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
