"""Compute V19-Cap30-Live's target book and daily equity curve.

Writes data/v19_target_book.json (what the model would hold now), data/v19_curve.json
(its whole daily equity line from the first bar at HK$200,000, schema model_curve/1) and
appends to data/v19_forward_log.json (forward_log/1: one frozen day-return per new trading
date from 2026-12-16; rows already logged are never rewritten, because the whole backtest
re-runs nightly and its past moves with Yahoo's re-adjusted prices).

This is ADVISORY ONLY. The live bot runs D3+E1 and places every order itself; it does not
trade from this file (execution/daily_signal.py reads it for the Telegram digest, and
execution/v19_adapter.py can plan from it, but nothing places orders from it). Swapping
the live model is a separate, board-reviewed change.

Why this runs in CI and not on the trading VM: a single V19 run peaks at ~1.6-2 GB RSS,
almost all of it at import (unpickling the caches and building the 3023x888 panel).
The VM has 946 MB of RAM with ~491 MB free, and no pandas. See engine/v19_runtime/README.md.

Usage:
    python build_target_book.py [--refresh] [--parity] [--out PATH] [--curve-out PATH]
                                [--log-out PATH] [--etf-dir DIR]
      --refresh   pull new bars into the price cache (fails closed) and re-download the seven
                  real ETF/FX CSVs V19 reads into <cache>/real_etfs; the model then reads those.
                  Fails, writing nothing, when SPY, 95% of the US stocks, each of the seven
                  cache-priced V19 ETFs (book_checks.CACHE_US_ETFS; SPY and each ETF short of
                  the close are asked for once more first), the four US-priced ETF files or
                  the book itself stop short of the last settled US close
                  (book_checks.settled_us_close: NYSE holidays stepped over)
      --parity    also run V19 to 2026-12-11 on this cache with the audited ETF CSVs and
                  record the gap to the audited run in the book (never fails on the gap)
      --etf-dir   which real ETF/FX CSVs to read when not refreshing (default: <cache>/real_etfs
                  if complete, else the frozen audited copies in data_real_etfs/)
      --log-out   forward log to append to (default: v19_forward_log.json next to --out)
The book never includes a session still trading: the panel is cut at the last settled close
(book_checks.last_finished_close, the forward scoreboard's rule). Nothing is written unless
every check in book_checks.py passes. Every close the run needs is taken from one clock, the
moment it started (passed to update_live_cache.py as --now), so a run that crosses 22:00 UTC
checks and books the same close.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

import v19_paths  # noqa: E402,F401  (resolves ROOT/SCRATCH for the vendored modules)
import book_checks as BC  # noqa: E402
import next_open as NO  # noqa: E402
import own_facts as OF  # noqa: E402
import real_etfs as RE  # noqa: E402

REFRESHED_ETF_DIR = v19_paths.SCRATCH / "real_etfs"


def _read_json(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None


def build(etf_dir: Path | None = None, parity: dict | None = None,
          refresh_report: dict | None = None, now: datetime | None = None) -> tuple[dict, dict]:
    """Run V19 once; return (book, curve). `now`: the run's clock (main() passes the one it
    started on, so the panel is cut at the same close the refresh checked; review L5)."""
    import v19_run as R
    import v19_live_engine as V19

    etf_dir = R.point_engine_at(etf_dir or R.FROZEN_ETF_DIR)
    CAL, P, DATA, COUNTRY_IDX = R.load_market()
    # a manual run during US hours would book SPY's intraday bar: cut at the last settled close
    settled = BC.last_finished_close(now or datetime.now(timezone.utc))
    dropped = [str(d.date()) for d in CAL if str(d.date()) > settled]
    if dropped:
        print(f"[v19] cutting the panel at the last settled close {settled} "
              f"(drops still-trading bar(s) {dropped})", flush=True)
        CAL, P, DATA, COUNTRY_IDX = R.load_market(cal_end=settled)
    # never price the book off stale ETF/FX files: each must reach the newest stock bar
    # within 3 weekdays (raises otherwise)
    etf_files = RE.check_fresh(etf_dir, CAL[-1].date())
    n_cached = len(DATA)          # before run_canonical adds the five real-CSV series

    full = R.run_canonical_full(CAL, P, DATA, COUNTRY_IDX)
    r, m = full["r"], full["m"]
    # what V19 holds after the trades it queued at this close for the next open: the same
    # engine run one session further (next_open.py); raises if it is not the same run
    proj = NO.project(full, CAL, P, DATA, COUNTRY_IDX)
    nxt = NO.book_fields(full, proj, str(CAL[-1].date()))
    # the market facts the bot applies V19's rules to its OWN account with (own_facts.py)
    facts = OF.from_projection(full, proj, OF.account_names(REPO))
    watch = OF.upcoming_watch(proj, COUNTRY_IDX)
    del full, proj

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
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    as_of = str(CAL[-1].date())

    frozen = etf_dir == R.FROZEN_ETF_DIR.resolve()
    meta = _read_json(v19_paths.SCRATCH / "cache_meta.json")
    book = {
        "schema": "v19_target_book/1",
        "advisory_only": True,
        "note": ("own_facts is what the live bot trades from: V19's signals, scores, market "
                 "flags and prices at this close, which execution/v19_own.py applies to the "
                 "account's own cash and holdings. The rest is the shadow: what the model "
                 "started in 2015 holds at this close (stocks, etfs) and after the trades it "
                 "queued for the next open (target_after_next_open, next_open). One book per "
                 "close: a later build never replaces it."),
        "model": "V19-Cap30-Live",
        "generated_utc": generated,
        "as_of_bar": as_of,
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
        **nxt,
        "own_facts": facts,
        "upcoming_watch": watch,
        "guards": {"max_gross": r["max_gross"],
                   "min_cash_ccy": r["min_cash_ccy"],
                   "max_non_cash_etf_realized_wt": r["max_non_cash_etf_realized_wt"],
                   "max_non_cash_etf_sym": r["max_non_cash_etf_sym"],
                   "tlt_tbf_overlap_days": r["tlt_tbf_overlap_days"]},
        "trades_closed": len(r["closed_trades"]),
        "cash_note": ("cash_by_ccy is SETTLED cash per currency only; cash_hkd_equiv also "
                      "counts sale proceeds not yet settled (US T+1, HK/JP T+2)."),
        "inputs": {
            "first_bar": str(CAL[0].date()),
            "settled_close_cut": {"last_settled_close": settled, "bars_dropped": dropped},
            "price_cache": {
                "tickers": n_cached, "panel_columns": int(P["Close"].shape[1]),
                "built": (meta or {}).get("built", "copied in (no cache_meta.json)"),
                "built_utc": (meta or {}).get("built_utc"),
                "cold_build_missing": (meta or {}).get("missing"),
                "tonight_refresh": None if refresh_report is None else {
                    k: refresh_report.get(k) for k in
                    ("run_utc", "updated", "total", "coverage_pct", "old_max", "new_max")} | {
                    "full_history_redownloads": len(refresh_report.get("redownloaded_full_history") or []),
                    "fred_cpi": (refresh_report.get("fred") or {}).get("CPIAUCSL"),
                    "not_updated": (refresh_report.get("not_updated") or [])[:25]},
            },
            "real_etfs": {
                "source": ("frozen audited copies (data_real_etfs/)" if frozen
                           else "downloaded in full from Yahoo for this build"),
                "files": etf_files,
            },
        },
        "audit_parity": parity if parity is not None else {"status": "not run (no --parity)"},
    }
    n_stock_cols = int(P["Close"].shape[1])
    curve = BC.make_curve(
        [str(d.date()) for d in r["eq"].index], r["eq"].to_numpy(dtype=float).tolist(),
        as_of_bar=as_of, generated_utc=generated,
        stock_list=(f"today's list: V19's fixed {n_cached} Yahoo tickers (cache_tickers.json), "
                    f"{n_stock_cols} of them in the trading panel"),
        start_capital_hkd=V19.START_CAPITAL_HKD_V19,
    )
    return book, curve


def _committed_book(out: Path):
    """The book already published at `out`: git HEAD's copy inside a work tree (what the bot
    pulls), else the file on disk, else None."""
    try:
        in_git, head = BC.git_head_json(out)
    except Exception:
        in_git, head = False, None
    if in_git:
        return head
    return _read_json(out) if out.exists() else None


def _step_output(wrote: bool) -> None:
    """In GitHub Actions, tell the workflow whether new files were written (later steps and
    the commit job run only then). Outside Actions: nothing."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"wrote={'true' if wrote else 'false'}\n")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _run_parity() -> dict:
    """audit_parity.py in its own process (it cuts the panel at 2026-12-11)."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "parity.json"
        p = subprocess.run([sys.executable, str(HERE / "audit_parity.py"), "--out", str(out)],
                           cwd=str(HERE), capture_output=True, text=True)
        sys.stdout.write(p.stdout)
        res = _read_json(out) if p.returncode == 0 else None
        if res is None:
            tail = (p.stderr or p.stdout or "").strip().splitlines()[-5:]
            print(f"[v19] audit-parity run failed (rc={p.returncode}); recorded, not fatal",
                  file=sys.stderr)
            return {"status": "error", "rc": p.returncode, "detail": tail}
        return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="pull new bars + ETF CSVs before building")
    ap.add_argument("--parity", action="store_true", help="record the gap to the audited run")
    ap.add_argument("--out", default=str(REPO / "data" / "v19_target_book.json"))
    ap.add_argument("--curve-out", default=str(REPO / "data" / "v19_curve.json"))
    ap.add_argument("--etf-dir", default=None)
    ap.add_argument("--log-out", default=None)
    ap.add_argument("--replace-same-close", action="store_true",
                    help="desktop only: rewrite the committed book of the same close (e.g. a "
                         "schema addition before V19 trades); CI never passes it")
    a = ap.parse_args()

    # ONE clock for the whole run (review L5): the refresh's stock check, the ETF check, the
    # panel cut and the book check all take their close from the moment the run started. A
    # run that crossed 22:00 UTC used to check the stocks for one close and book the next.
    run_now = datetime.now(timezone.utc)
    us_close = BC.settled_us_close(run_now)
    refresh_report = None
    if a.refresh:
        print(f"[v19] refreshing price cache (yfinance + FRED, no credentials); the last settled "
              f"US close to reach: {us_close}...", flush=True)
        rc = subprocess.call([sys.executable, str(HERE / "update_live_cache.py"),
                              "--now", run_now.strftime("%Y-%m-%dT%H:%M:%SZ")], cwd=str(HERE))
        if rc != 0:
            print(f"[v19] cache refresh failed rc={rc}; aborting rather than "
                  f"publishing a stale book", file=sys.stderr)
            return rc
        refresh_report = _read_json(v19_paths.SCRATCH / "refresh_report.json")
        print("[v19] re-downloading the seven real ETF/FX CSVs V19 reads...", flush=True)
        try:
            rep = RE.refresh(REFRESHED_ETF_DIR)
        except Exception as e:
            print(f"[v19] real ETF/FX refresh failed ({e}); aborting - stale ETF prices "
                  f"are never used", file=sys.stderr)
            return 4
        for k, v in rep.items():
            print(f"       {k:8s} {v['rows']:>5} rows {v['first']}..{v['last']}  "
                  f"max drift vs audited copy {v['max_close_drift_vs_audited_pct']}%")
        # the US-priced ETF files must reach the last settled US close too (16 Dec 2026:
        # TBF/USDU/PDBC/BIL all ended 14 Dec in the 13:02 UTC run) - the same close the
        # refresh checked (run_now)
        stale = BC.us_etf_close_problems(us_close, rep)
        if stale:
            for p in stale:
                print(f"[v19] FAIL: {p}", file=sys.stderr)
            print("[v19] the real ETF/FX files do not reach the last settled US close; aborting "
                  "rather than publishing a stale book", file=sys.stderr)
            return 4
        etf_dir = REFRESHED_ETF_DIR
    elif a.etf_dir:
        etf_dir = Path(a.etf_dir)
    else:
        etf_dir = REFRESHED_ETF_DIR if RE.has_all(REFRESHED_ETF_DIR) else None
    print(f"[v19] real ETF/FX CSVs from: "
          f"{'frozen audited copies' if etf_dir is None else etf_dir}", flush=True)

    parity = _run_parity() if a.parity else None

    try:
        book, curve = build(etf_dir, parity, refresh_report, now=run_now)
    except RE.StaleOrMissing as e:
        print(f"[v19] ETF/FX files too old for this book: {e}", file=sys.stderr)
        return 5
    bad = BC.validate_book(book) + BC.validate_curve(curve, book)
    if a.refresh:
        # belt and braces after the refresh's own check: a refreshed book never stops short
        # of the last settled US close (the 16 Dec 13:02 UTC run booked 14 Dec after the
        # 15 Dec close had settled). NYSE holidays are stepped over (engine/nyse_holidays.py).
        if str(book.get("as_of_bar")) < us_close:
            bad.append(f"the book is for the {book.get('as_of_bar')} close, before the last "
                       f"settled US close {us_close} - the prices did not reach it")
    log_path = Path(a.log_out) if a.log_out else Path(a.out).with_name("v19_forward_log.json")
    old_log = _read_json(log_path) if log_path.exists() else None
    if log_path.exists() and old_log is None:
        bad.append(f"{log_path} exists but is not readable JSON")
    new_log = None
    try:
        new_log = BC.append_forward_log(old_log, curve, logged_utc=book["generated_utc"],
                                        run=os.environ.get("GITHUB_RUN_ID") or "local")
    except ValueError as e:
        bad.append(str(e))
    in_git, head = BC.git_head_json(log_path)
    bad += BC.validate_forward_log(new_log, head if in_git else old_log, curve)
    log_added = len((new_log or {}).get("rows", [])) - len((old_log or {}).get("rows", []))
    if bad:
        for p in bad:
            print(f"[v19] CHECK FAILED: {p}", file=sys.stderr)
        print("[v19] nothing written", file=sys.stderr)
        return 6
    # One book per close: once a book for a close is committed the bot may have traded it,
    # so a later build for the same close (the 02:00 backup after the 22:40 run) writes
    # nothing. The commit job enforces the same rule against main.
    status, why = BC.close_status(_committed_book(Path(a.out)), book)
    if status != "new" and not a.replace_same_close:
        print(f"[v19] {why}: nothing written", flush=True)
        _step_output(wrote=False)
        return 0
    _write_atomic(Path(a.out), BC.dump_book(book))
    _write_atomic(Path(a.curve_out), BC.dump_curve(curve))
    if new_log is not None and log_added > 0:
        _write_atomic(log_path, json.dumps(new_log, indent=1) + "\n")

    print(f"[v19] as of {book['as_of_bar']}  NAV HK${book['sim_nav_hkd']:,.0f}  "
          f"{len(book['stocks'])} stocks + {len(book['etfs'])} ETFs  {book['trades_closed']} closed trades")
    for s in book["stocks"]:
        print(f"       {s['ticker']:<9} {s['market']:<3} {s['shares']:>7,} sh  "
              f"{s['weight_pct']:>5.2f}%  stop {s['stop']}")
    for e in book["etfs"]:
        print(f"       {e['ticker']:<9} ETF {e['shares']:>7,} sh  {e['weight_pct']:>5.2f}%")
    print(f"       cash {book['split_pct']['cash']:.2f}%  -> {a.out}")
    print(f"       curve {len(curve['series'])} points {curve['start_date']}..{curve['as_of_bar']} -> {a.curve_out}")
    if new_log is None:
        print(f"       forward log: nothing to log before {BC.FORWARD_START} (no file written)")
    else:
        last = new_log["rows"][-1]
        print(f"       forward log: +{log_added} row(s), {len(new_log['rows'])} in all, last {last['date']} "
              f"ret {last['ret']:+.4%} history moved {last['history_moved_pct']:+.2f}% -> {log_path}")
    _step_output(wrote=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
