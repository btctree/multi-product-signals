#!/usr/bin/env python3
"""The Growth card's V19-Cap30-Live line: V19's own engine with its account emptied to the account's own money
(config.CAPITAL_HKD) at the close of the account's first chart day (config.START), brought up to date each night.

From the repo root (Python 3.11, the pinned engine/v19_runtime/requirements-v19.txt):

    python engine/growth_sims/run_v19_growth.py --out-dir OUT [--cache-dir DIR] [--etf-dir DIR] [--from data/growth_sim_v19.json]
                                                [--run-id ID] [--end YYYY-MM-DD]

The engine is V19's own (engine/v19_runtime, imported, never edited), with the data loaded exactly as the nightly book build
loads it but OFFLINE, with no refresh: v19_run.point_engine_at(the refreshed ETF/FX files in <cache>/real_etfs when all seven
are there, else the frozen audited copies), load_market() cut at the last settled close (or --end) but never past the close of the V19 job's committed book
(data/v19_target_book.json "as_of_bar", config.PUBLISHED: a close that job did not publish is never added), the same ETF freshness
check as the book (real_etfs.check_fresh), then run_canonical_full(). The cache is the nightly V19 job's (V19_CACHE_DIR, set
here from --cache-dir before anything of V19 is imported; default: engine/v19_runtime/cache).

The account is emptied to cash exactly as engine/v19_runtime/prove_own_account.py does it: its hooked_engine() with
reset={"i": s, "hkd": CAPITAL_HKD, "cands": the candidates of bar s-1}, where s is the first bar after START. At bar s the
engine rescales its past so that eq[s-1] = CAPITAL_HKD, empties every position, order and settlement, holds CAPITAL_HKD in
settled HKD, and queues bar s-1's signals (the close of START when START is a bar) as its buys, which fill at bar s's open,
sized on bar s-1's close; its funds are bought at bar s's open too. The model's market state (volatility target, regime) goes
on as the model's own. So the START row is exactly CAPITAL_HKD and nothing of START's session or before touches the line.
Every run proves it and refuses otherwise: eq[s-1] equals CAPITAL_HKD, the hooked run's past equals the canonical run's
(rescaled), and nothing is held before bar s.

Add-only (engine/growth_sims/growth_log.py): --from is the committed file (default data/growth_sim_v19.json); the new file is
growth_log.merge(committed, ...) and passes growth_log.problems against it. When the run's last date is not after the committed
file's last row, nothing is written (a no-op night). The runner never writes into data/: the commit job copies the file in.

Exit codes: 0 written or nothing new; 2 refused (nothing written); 1 an error.
"""
import argparse
import datetime as dt
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
REPO = ENGINE.parent
V19RT = ENGINE / "v19_runtime"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from growth_sims import config as CFG          # noqa: E402
from growth_sims import growth_log as GL       # noqa: E402

KEY = "v19"
DATA_DIR = REPO / "data"


class Refused(Exception):
    """A check failed: nothing is written."""


def spec(key):
    """(file name, model name) of a growth line from config."""
    s = CFG.SPECS[key]
    return s["file"], s["model"]


def utc_stamp(now):
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def inside(path, folder):
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def method_text(etf_source):
    return ("V19-Cap30-Live's own engine (engine/v19_runtime) on the price cache the nightly V19 book job saved and %s, with its "
            "account emptied to cash at the %s close and its signals of that close bought at the next session's open; the "
            "model's market state is kept." % (etf_source, CFG.START))


def peak_rss_mb():
    """Peak resident memory of this process in MB (Linux/macOS: getrusage; Windows: the peak working set), or None."""
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(r / 1048576.0 if sys.platform == "darwin" else r / 1024.0, 1)
    except ImportError:
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.PeakWorkingSetSize / 1048576.0, 1)
    except Exception:
        pass
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="The Growth card's V19-Cap30-Live line from %s with HK$%s, as a growth_sim/1 file."
                                             % (CFG.START, CFG.CAPITAL_HKD))
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--out", help="the new file (never in data/: the commit job copies it in)")
    g.add_argument("--out-dir", help="folder for the new file, named as in config")
    ap.add_argument("--from", dest="from_", help="the committed file to extend (default: data/<its name>)")
    ap.add_argument("--cache-dir", default=os.environ.get("V19_CACHE_DIR") or str(V19RT / "cache"),
                    help="the nightly V19 job's price cache (V19_CACHE_DIR)")
    ap.add_argument("--etf-dir", help="real ETF/FX CSVs (default: <cache>/real_etfs if all seven are there, else the frozen copies)")
    ap.add_argument("--end", help="last close, YYYY-MM-DD (default: the last settled close, not past the committed book's)")
    ap.add_argument("--published-dir", default=str(DATA_DIR),
                    help="where the V19 job's committed book is read from, for the default end (default: data/)")
    ap.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID") or "local", help="recorded in each new row")
    a = ap.parse_args(argv)

    t0 = time.time()
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    fname = spec(KEY)[0]
    out = Path(a.out) if a.out else Path(a.out_dir) / fname
    src = Path(a.from_) if a.from_ else DATA_DIR / fname
    if inside(out, DATA_DIR):
        print("REFUSED: %s is inside data/; the commit job alone puts files there." % out)
        return 2
    cache = Path(a.cache_dir).resolve()
    if not (cache / "price_cache.pkl").exists():
        print("REFUSED: no V19 price cache in %s (price_cache.pkl missing); nothing written." % cache)
        return 2
    # V19's modules read the cache folder from the environment when v19_paths is first imported
    os.environ["V19_CACHE_DIR"] = str(cache)
    if str(V19RT) not in sys.path:
        sys.path.insert(0, str(V19RT))
    try:
        old = GL.read(src)
    except Exception as e:
        print("REFUSED: the committed file %s cannot be read (%s); nothing written." % (src, e))
        return 2

    import numpy as np
    import v19_paths
    if Path(v19_paths.SCRATCH).resolve() != cache:
        print("ERROR: V19's cache folder is %s, not %s (v19_paths was imported earlier)" % (v19_paths.SCRATCH, cache))
        return 1
    import book_checks as BC
    import real_etfs as RE
    import v19_run as R
    import v19_live_engine as V19
    import own_facts as OF
    import prove_own_account as POA

    refreshed = cache / "real_etfs"
    etf_dir = Path(a.etf_dir) if a.etf_dir else (refreshed if RE.has_all(refreshed) else R.FROZEN_ETF_DIR)
    etf_dir = R.point_engine_at(etf_dir)
    frozen = etf_dir == R.FROZEN_ETF_DIR.resolve()
    etf_source = ("the frozen audited ETF/FX files" if frozen else
                  "the ETF/FX files that job downloaded" if etf_dir == refreshed.resolve() else "the given ETF/FX files")
    print("V19 growth line from %s with HK$%s: cache %s, ETF/FX files %s (%s)" % (CFG.START, CFG.CAPITAL_HKD, cache, etf_dir,
                                                                                  etf_source))
    t = time.time()
    CAL, P, DATA, CI = R.load_market()
    # engine/ (the repo's) is on sys.path for growth_sims; V19 must still read Antigravity's own modules of the same names
    # (v19_paths: "their indicators.py differs from ours and must not shadow it")
    own = (V19RT / "engine").resolve()
    alien = [m for m in ("config", "indicators", "universe", "model_d3e1") if m in sys.modules and
             Path(getattr(sys.modules[m], "__file__", "") or "").resolve().parent != own]
    if alien:
        print("ERROR: V19 read %s from outside %s" % (", ".join("%s (%s)" % (m, sys.modules[m].__file__) for m in alien), own))
        return 1
    if a.end:
        cut = a.end
    else:
        try:
            published = GL.published_close([Path(a.published_dir) / Path(p).name for p in CFG.PUBLISHED[KEY]])
        except ValueError as e:
            print("REFUSED: the V19 job's committed book: %s; nothing written." % e)
            return 2
        cut = BC.last_finished_close(now)
        if published < cut:
            print("end: the V19 job's committed book is as of %s: not running past it (a close it did not publish is never "
                  "added)" % published)
            cut = published
    if str(CAL[-1].date()) > cut:
        print("cutting the panel at %s (drops %s)" % (cut, [str(d.date()) for d in CAL if str(d.date()) > cut]))
        CAL, P, DATA, CI = R.load_market(cal_end=cut)
    try:
        fresh = RE.check_fresh(etf_dir, CAL[-1].date())
    except RE.StaleOrMissing as e:
        print("REFUSED: the ETF/FX files are too old for the %s close: %s; nothing written." % (CAL[-1].date(), e))
        return 2
    t_load = round(time.time() - t, 1)

    t = time.time()
    full = R.run_canonical_full(CAL, P, DATA, CI)
    t_canon = round(time.time() - t, 1)
    pan, real, IND, reg, mt = full["pan"], full["real_etfs"], full["IND"], full["v16_reg"], full["ctry_mt"]
    T = len(CAL)
    dates = [str(d.date()) for d in CAL]
    s = int(np.searchsorted(np.array(dates), CFG.START, "right"))
    try:
        if s < 1 or s >= T:
            raise Refused("the panel (%s to %s) has no bar on or before %s and one after it" % (dates[0], dates[-1], CFG.START))
        F = OF.FactsSource(pan, DATA, real, CAL, IND, reg, mt)
        cands = [(sc, j, F.ATR[s - 1, j], sz, lab) for sc, j, sz, lab in F.cands(s - 1)]
        eng = POA.hooked_engine()
        rec = {}
        t = time.time()
        r = eng(pan, DATA, real, CAL, IND, reg, mt, start_hkd=V19.START_CAPITAL_HKD_V19, max_single_etf_wt=R.MAX_SINGLE_ETF_WT,
                reset={"i": s, "hkd": float(CFG.CAPITAL_HKD), "cands": cands}, rec=rec)
        t_hook = round(time.time() - t, 1)
        eq = r["eq"].to_numpy(float)
        base = full["r"]["eq"].to_numpy(float)
        # the proof: the line is CAPITAL_HKD at bar s-1's close, the past is the model's own (only rescaled), nothing is held
        # before bar s, and every value after is finite and positive
        if abs(eq[s - 1] - float(CFG.CAPITAL_HKD)) > 0.005:
            raise Refused("the emptied account is worth %r at the %s close, not %s" % (eq[s - 1], dates[s - 1], CFG.CAPITAL_HKD))
        if not np.allclose(eq[:s], base[:s] * float(CFG.CAPITAL_HKD) / base[s - 1], rtol=1e-12, atol=1e-6):
            raise Refused("the hooked engine's past differs from the canonical run's before %s" % dates[s])
        if not np.all(np.isfinite(eq[s:])) or not np.all(eq[s:] > 0):
            raise Refused("the line has a non-finite or non-positive value after %s" % dates[s - 1])
        first = next((i for i in range(s, T) if any(v > 0 for v in rec[i][0].values()) or any(v > 0 for v in rec[i][1].values())),
                     None)
        held_first = {} if first is None else {"stocks": dict(rec[first][0]), "funds": {k: v for k, v in rec[first][1].items() if v}}
        series = [[CFG.START, float(CFG.CAPITAL_HKD)]] + [[dates[i], round(float(eq[i]), 2)] for i in range(s, T)]
        info = {"bar_before": dates[s - 1], "first_bar": dates[s], "signals_of": dates[s - 1], "candidates": len(cands),
                "queued": [F.tickers[j] for _, j, _, _, _ in cands[:10]],
                "first_trade_bar": None if first is None else dates[first], "held_after_first_trades": held_first,
                "as_of": dates[-1], "points": len(series), "end_value": series[-1][1],
                "return_pct": round((series[-1][1] / float(CFG.CAPITAL_HKD) - 1.0) * 100.0, 3),
                "model_eq_end": round(float(base[-1]), 2), "etf_files": fresh}
        try:
            new, minfo = GL.merge(old, KEY, series, utc_stamp(now), str(a.run_id), method_text(etf_source))
        except ValueError as e:
            raise Refused(str(e))
        info["merge"] = minfo
        if not minfo["write"]:
            info["note"] = minfo["note"]
            new = None
        else:
            probs = GL.problems(new, committed=old, first=old is None)
            if probs:
                raise Refused("the new file fails its checks: " + "; ".join(probs))
    except Refused as e:
        print("REFUSED %s: %s; nothing written." % (fname, e))
        return 2

    if new is not None:
        GL.write(new, out)
    print("%s %s: first bar after %s is %s; the account is emptied at the %s close and queues that close's %d signals "
          "(first %s)" % ("WROTE" if new is not None else "UNCHANGED", out if new is not None else src, CFG.START,
                          info["first_bar"], info["bar_before"], info["candidates"], ", ".join(info["queued"][:5]) or "none"))
    print("  first trades on %s: %s" % (info["first_trade_bar"], info["held_after_first_trades"]))
    print("  run %s -> %s: %d points, end HK$%s (%+.2f%% since %s); the model from 2015 ends HK$%s"
          % (CFG.START, info["as_of"], info["points"], "{:,.2f}".format(info["end_value"]), info["return_pct"], CFG.START,
             "{:,.0f}".format(info["model_eq_end"])))
    if new is not None:
        lr = new["last_run"]
        print("  file: %d rows, last %s %s; added %s, history moved %s%%%s"
              % (len(new["rows"]), new["rows"][-1]["date"], new["rows"][-1]["nav"], lr.get("added"), lr.get("history_moved_pct"),
                 (", note: " + lr["note"]) if lr.get("note") else ""))
    else:
        print("  %s" % info["note"])
    print("time %s s (load %s, canonical run %s, emptied run %s), peak memory %s MB"
          % (round(time.time() - t0, 1), t_load, t_canon, t_hook, peak_rss_mb()))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:                      # an error, not a refusal: the job shows it red
        import traceback
        traceback.print_exc()
        print("ERROR: %s" % e)
        sys.exit(1)
