#!/usr/bin/env python3
"""The original model (D3+E1 with tie-break A) as a nightly shadow curve, through the repo's frozen live-faithful simulator.

From the repo root:

    python engine/shadow_d3e1/run_shadow_curve.py --e1 on --publish             (CI: needs SEC_USER_AGENT; writes the data file)
    python engine/shadow_d3e1/run_shadow_curve.py --e1 off --out some/other.json  (no SEC access: a local check, NOT the live model)
    python engine/shadow_d3e1/check_curve.py data/d3e1_shadow_curve.json --report REPORT

What one run does:
  1. checks that nothing frozen has moved (engine/forward/frozen.py), and stops if it has;
  2. brings the bar cache up to the last settled close: on a warm cache only the last 35 days of each name are fetched from Yahoo,
     on a cold one everything from 2014-01-02 (cache.py);
  3. refuses if the data are bad: too many failed downloads, no fresh exchange rates or interest rate, the newest US bar more than
     4 days before the close it should reach, or more than 5% of the names Yahoo answered for ending over 7 days early;
  4. builds the rule arrays with the frozen code (forward.scoreboard.install_data, forward.rules), runs E1 on every US dip from the
     start with SEC facts by filing date (cache.SecFacts), or skips E1 with --e1 off;
  5. runs the scoreboard's LIVE arm (variant D3E1, rank rawmom; sizing cashfree, cap 50,000, kill off, FX hold) through
     forward.fp_sim.ForwardSim from the first US session on or after 2015-05-04 to the last settled close, starting with
     HK$200,000 in cash. Only the capital differs from the frozen settings (HK$222,000 there); it is passed in, never written;
  6. writes the model_curve/1 file and a run report. The data file is written only when E1 ran in full: anything else is refused;
  7. for a published run only, appends to the add-only forward log (data/d3e1_forward_log.json, forward_log/1) one row per new
     curve date on or after 2026-12-16 (update_forward_log); an earlier row is never changed.

Nothing under execution/ reads any of this, and this reads nothing the bot writes. No result here reaches the bot.
Exit codes: 0 written, 2 refused (nothing written), 1 error.
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
REPO = ENGINE.parent
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import numpy as np            # noqa: E402
import pandas as pd           # noqa: E402

from forward import data_store as DS          # noqa: E402
from forward import frozen as FZ              # noqa: E402
from forward import live_sim as LS            # noqa: E402
from forward import rules as RU               # noqa: E402
from forward import scoreboard as SB          # noqa: E402
from forward import twins as TW               # noqa: E402
from forward.fp_sim import ForwardSim         # noqa: E402
from shadow_d3e1 import cache as C            # noqa: E402
from shadow_d3e1 import check_curve as CK     # noqa: E402

CANONICAL_OUT = REPO / "data" / "d3e1_shadow_curve.json"
FORWARD_LOG = REPO / "data" / "d3e1_forward_log.json"
V19_TICKERS = ENGINE / "v19_runtime" / "cache_tickers.json"
ARM = "LIVE"                       # the scoreboard's arm for "D3+E1 with tie-break A"
E1_OFF_MODEL = "D3+E with tie-break A, E1 OFF: NOT the live model (local check only)"
E1_PART_MODEL = "D3+E1 with tie-break A, E1 INCOMPLETE: not exactly the live model"
ENGINE_TEXT = ("The repo's frozen live-faithful simulator of the bot (engine/forward, frozen 2026-11-05): one pool of 15 slots, "
               "two runs a weekday, limit entries, IBKR fees, HK stamp duty, the FX hold on conversions, HK$50k order cap, "
               "kill switch off; as-traded Yahoo prices with dividends; E1 from SEC filings by filing date.")
STALE_US_DAYS = 4          # the newest US bar may be this many calendar days before the close the run should reach (a holiday)
STALE_NAME_DAYS = 7
MAX_STALE_NAMES = 0.05     # share of names Yahoo answered for whose bars end more than STALE_NAME_DAYS early


class Refused(Exception):
    """A check failed. Nothing is written to the curve file."""


def peak_rss_mb():
    """Peak resident memory of this process in MB, or None."""
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(r / (1024.0 * 1024.0) if sys.platform == "darwin" else r / 1024.0, 1)
    except ImportError:
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                                               "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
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


def stock_list_text(fz, v19_path=V19_TICKERS):
    crypto = sum(fz.market_of[t] == "CRYPTO" for t in fz.sim_tickers)
    txt = ("today's list, frozen 2026-11-05: %d tickers, %d of them simulated (%d stocks in US/JP/HK/EU + %d crypto, never bought)"
           % (len(fz.tickers), len(fz.sim_tickers), len(fz.sim_tickers) - crypto, crypto))
    try:
        v19 = json.loads(Path(v19_path).read_text(encoding="utf-8"))["tickers"]
        txt += "; holds %d of V19's %d tickers" % (len(set(v19) & set(fz.tickers)), len(v19))
    except Exception:
        pass
    return txt


def first_session_on_or_after(day):
    """The first US bar day on or after day (a date string), from the installed tables."""
    gd = LS.DATA["gdates"].get("US")
    if gd is None or not len(gd):
        raise Refused("no US names with bars")
    j = int(np.searchsorted(gd, LS.dnum(day), "left"))
    if j >= len(gd):
        raise Refused("no US session on or after %s" % day)
    return str(np.datetime64(int(gd[j]), "D"))


def latest_e_cards(tickers, first_day):
    """{US ticker: the date of its latest E card from first_day on}."""
    out = {}
    for t, r in tickers.items():
        if r["m"] != "US" or "E" not in r:
            continue
        idx = np.flatnonzero(r["E"] & (r["dates"].astype(np.int64) >= first_day))
        if len(idx):
            out[t] = str(r["dates"][idx[-1]])
    return out


def data_gates(fz, bars, info, end, offline):
    """Raise Refused when the bars cannot honestly give a curve to `end`. Returns the names Yahoo answered for that end early."""
    s = fz.settings
    wanted = len(fz.sim_tickers) + len(s["fx_tickers"]) + 1
    failed = info["download_failures"]
    if len(failed) > SB.MAX_FETCH_FAIL * wanted:
        t, w = next(iter(failed.items()))
        raise Refused("%d of %d downloads failed, for example %s: %s" % (len(failed), wanted, t, w))
    need = list(s["fx_tickers"].values()) + [s["rate_ticker"]]
    gone = [t for t in need if t not in bars or (not offline and t in info["carried"])]
    if gone:
        raise Refused("no fresh exchange or interest rates for %s" % ", ".join(gone))
    e = pd.Timestamp(end)
    us = [b.index[-1] for t, b in bars.items() if fz.market_of.get(t) == "US"]
    if not us:
        raise Refused("no US bars at all")
    if (e - max(us)).days > STALE_US_DAYS:
        raise Refused("stale data: the newest US bar is %s, %d days before the close of %s" % (max(us).date(), (e - max(us)).days, end))
    answered = [t for t in fz.sim_tickers if t in bars and (offline or t not in info["carried"])]
    late = sorted(t for t in answered if (e - bars[t].index[-1]).days > STALE_NAME_DAYS)
    if answered and len(late) > MAX_STALE_NAMES * len(answered):
        raise Refused("stale data: %d of %d names end more than %d days before %s, for example %s"
                      % (len(late), len(answered), STALE_NAME_DAYS, end, ", ".join(late[:5])))
    return late


def write_doc(doc, path):
    """model_curve/1 with one point per line, so a nightly commit is a small diff."""
    head = ['  %s: %s' % (json.dumps(k), json.dumps(doc[k])) for k in CK.KEYS if k != "series"]
    pts = ['    [%s, %.2f]' % (json.dumps(d), v) for d, v in doc["series"]]
    text = "{\n" + ",\n".join(head) + ',\n  "series": [\n' + ",\n".join(pts) + "\n  ]\n}\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def write_json(obj, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


def build(fz, now, cache_dir, start=CK.START, capital=CK.CAPITAL, end=None, e1="on", agent=None, bars_fn=DS.yahoo_bars,
          sec_request=C.sec_request, cold=False, offline=False, workers=4, min_interval=0.25, v19_path=V19_TICKERS, log=print):
    """(doc, report). Raises Refused, with report["refused"] filled in, when the data cannot give an honest curve."""
    t_all = time.time()
    s = fz.settings
    end = end or SB.last_finished_close(now)
    report = {"run_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end, "start_requested": start, "capital_hkd": capital,
              "arm": ARM, "settings": dict(s["sim"], **s["arms"][ARM], fp=True, freeze_commit=s.get("freeze_commit")),
              "e1": {"enabled": e1 != "off", "ran": None}, "timings_s": {}, "refused": None}
    try:
        wanted = list(dict.fromkeys(fz.sim_tickers + list(s["fx_tickers"].values()) + [s["rate_ticker"]]))
        t0 = time.time()
        log("bars: %d names, %s cache %s" % (len(wanted), "offline" if offline else "cold" if cold else "warm-or-cold", cache_dir))
        bars, info = C.refresh_bars(cache_dir, wanted, end, now, bars_fn, cold=cold, offline=offline, workers=workers,
                                    min_interval=min_interval, log=log)
        report["timings_s"]["bars"] = round(time.time() - t0, 1)
        report["data"] = {"names_in_list": len(fz.tickers), "names_to_simulate": len(fz.sim_tickers),
                          "names_with_bars": sum(t in bars for t in fz.sim_tickers),
                          "fetched_fresh": info["fetched"], "http_429": info["http_429"], "cold": info["cold"], "offline": info["offline"],
                          "download_failures": info["download_failures"], "gone_from_yahoo": info["gone_from_yahoo"],
                          "carried_from_cache": info["carried"], "no_bars": [t for t in info["missing"] if t in set(fz.sim_tickers)],
                          "newest_bar": str(max(b.index[-1] for b in bars.values()).date()) if bars else None,
                          "cache_bytes": C.cache_bytes(cache_dir), "fetch_seconds": info.get("fetch_seconds")}
        report["data"]["ending_early"] = data_gates(fz, bars, info, end, offline)

        t0 = time.time()
        tickers = SB.install_data(bars, fz)
        del bars
        start_eff = first_session_on_or_after(start)
        report["start_date"] = start_eff
        report["data"]["names_simulated"] = len(tickers)
        report["timings_s"]["install"] = round(time.time() - t0, 1)

        t0 = time.time()
        firsts = TW.window_keys(LS.DATA["gdates"], LS.dnum(start_eff))
        us_first = firsts.get("US", LS.dnum(start_eff))
        if e1 == "off":
            verdicts = {}
            report["e1"].update(ran="off", note="E1 switched off: every US dip is kept (D3+E). Not the live model.")
        else:
            latest = latest_e_cards(tickers, us_first)
            facts = C.SecFacts(Path(cache_dir), fz.cik, agent, now, latest, request=sec_request)
            verdicts, stat = RU.e1_verdicts(tickers, us_first, facts)
            report["e1"].update(stat, names_asked=len(latest), sec_requests=facts.stats["requests"],
                                sec_cache_hits=facts.stats["cache_hits"], no_cik=facts.stats["no_cik"],
                                stale_fallback=facts.stats["stale_fallback"])
            log("E1: %s on %d US dips: %d blocked, %d unscored and kept, %d names failed, %d SEC requests"
                % (stat["ran"], stat["cards"], stat["blocked"], stat["unscored_kept"], len(stat["names_failed"]), facts.stats["requests"]))
        LS.E1 = {"fixed": verdicts}
        report["timings_s"]["e1"] = round(time.time() - t0, 1)

        t0 = time.time()
        cfg = dict(s["sim"], capital=float(capital), start=start_eff, end=end, **s["arms"][ARM])
        res = ForwardSim(cfg, fp=True).go().result()
        report["timings_s"]["sim"] = round(time.time() - t0, 1)
        curve = res["curve"]
        if not len(curve):
            raise Refused("the simulator valued no day between %s and %s" % (start_eff, end))

        ran = report["e1"]["ran"]
        model = CK.CANONICAL_MODEL if ran == "yes" else E1_OFF_MODEL if ran == "off" else E1_PART_MODEL
        engine = ENGINE_TEXT if ran == "yes" else ENGINE_TEXT.replace("E1 from SEC filings by filing date.",
                                                                     "E1 %s." % ("switched off" if ran == "off" else "incomplete"))
        doc = {"schema": CK.SCHEMA, "model": model, "engine": engine, "stock_list": stock_list_text(fz, v19_path),
               "start_date": start_eff, "start_capital_hkd": int(capital) if float(capital).is_integer() else float(capital),
               "generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "as_of_bar": str(curve.index[-1].date()),
               "series": [[d.date().isoformat(), round(float(v), 2)] for d, v in curve.items()]}
        base_day = (pd.Timestamp(start_eff) - pd.Timedelta(days=1)).date().isoformat()
        m = SB.curve_metrics(curve.to_numpy(dtype=float), capital, base_day, end)
        t = res["trades"]
        skips = {}
        for y in res["skips"].values():
            for k, v in y.items():
                skips[k] = skips.get(k, 0) + v
        report["result"] = dict(m, closed_trades=int(len(t)), open_positions=int(len(res["open"])),
                                win_rate=round(float((t["ret"].to_numpy() > 0).mean()), 4) if len(t) else None,
                                costs_hkd={k: round(v, 2) for k, v in res["costs"].items()}, fx_conversions=res["fx_count"],
                                skips=skips, cash_end_hkd=round(float(res["cash"].iloc[-1]), 2))
        probs = CK.check_doc(doc, model=model, capital=doc["start_capital_hkd"], start=start,
                             start_latest=CK.START_LATEST if start == CK.START else start_eff)
        if probs:
            raise Refused("the curve fails its own checks: " + "; ".join(probs))
        report["timings_s"]["total"] = round(time.time() - t_all, 1)
        report["peak_rss_mb"] = peak_rss_mb()
        return doc, report
    except Refused as e:
        report["refused"] = str(e)
        report["timings_s"]["total"] = round(time.time() - t_all, 1)
        report["peak_rss_mb"] = peak_rss_mb()
        e.report = report
        raise


def update_forward_log(old, doc, report, now, run):
    """(new log, added rows), or (None, []) when the curve has no new date on or after the forward start.

    Contract (fix round of 15 Dec): each night appends, for every curve date after the last logged one (and on or after
    2026-12-16), the day return tonight's full run reports; a logged row is never changed. ret = tonight's value on the date over
    tonight's value on the previous curve date, minus 1; nav_run = tonight's value on the date; history_moved_pct = tonight's value
    on the last previously logged date over that row's nav_run, minus 1, x 100 (0.0 when nothing was logged before), the same for
    every row added tonight. Only a run whose E1 ran in full may write a row."""
    e = report.get("e1") or {}
    if e.get("enabled") is not True or e.get("ran") != "yes" or doc.get("model") != CK.CANONICAL_MODEL:
        raise Refused("no forward-log row from a run whose E1 did not run in full (E1 %s)" % e.get("ran"))
    ser = doc["series"]
    at = {d: i for i, (d, _) in enumerate(ser)}
    rows = list(old["rows"]) if old else []
    last = rows[-1] if rows else None
    new_dates = [d for d, _ in ser if d >= CK.FORWARD_START and (last is None or d > last["date"])]
    if not new_dates:
        return None, []
    if last is None:
        moved = 0.0
    elif last["date"] not in at:
        raise Refused("tonight's curve has no value on the last logged date %s" % last["date"])
    else:
        moved = round((ser[at[last["date"]]][1] / last["nav_run"] - 1.0) * 100.0, 6)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    added = []
    for d in new_dates:
        i = at[d]
        if i == 0:
            raise Refused("no curve value before %s" % d)
        added.append({"date": d, "ret": round(ser[i][1] / ser[i - 1][1] - 1.0, 10), "nav_run": ser[i][1],
                      "history_moved_pct": moved, "logged_utc": stamp, "run": str(run)})
    head = {k: old[k] for k in ("schema", "model", "forward_start", "method")} if old else \
        {"schema": CK.LOG_SCHEMA, "model": CK.CANONICAL_MODEL, "forward_start": CK.FORWARD_START, "method": CK.LOG_METHOD}
    new = dict(head, rows=rows + added)
    probs = CK.check_log(new, head_log=old)
    if probs:
        raise Refused("the forward log fails its checks: " + "; ".join(probs))
    return new, added


def write_log(log, path):
    """forward_log/1 with one row per line; the same content always gives the same bytes."""
    head = ['  %s: %s' % (json.dumps(k), json.dumps(log[k])) for k in CK.LOG_KEYS if k != "rows"]
    rows = ["    " + json.dumps({k: r[k] for k in CK.ROW_KEYS}) for r in log["rows"]]
    text = "{\n" + ",\n".join(head) + ',\n  "rows": [\n' + ",\n".join(rows) + "\n  ]\n}\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def read_log(path):
    p = Path(path)
    return CK.load_strict(str(p)) if p.exists() else None


def publish_problems(doc, report, out, publish, now):
    """Why this curve may not go to `out`: the data file takes only the live model, from 2015 at HK$200,000, to the last close."""
    canonical = Path(out).resolve() == CANONICAL_OUT.resolve()
    if not (publish or canonical):
        return []
    p = CK.check_doc(doc, today=now.date(), max_age_days=6) + CK.check_report(report)
    if report.get("start_requested") != CK.START or report.get("capital_hkd") != CK.CAPITAL:
        p.append("only the 2015-05-04 start at HK$200,000 may be published")
    if report.get("end") != SB.last_finished_close(now):
        p.append("only a run to the last settled close (%s) may be published, not %s" % (SB.last_finished_close(now), report.get("end")))
    if report.get("data", {}).get("offline"):
        p.append("an offline run (no fresh prices) may not be published")
    return p


def finish(doc, report, out, report_path, publish, now, log_out=FORWARD_LOG, log_from=None, run="local"):
    """Write the curve, the forward log and the report, or refuse and write only the report. Returns the exit code.

    The log is touched only when this curve is being published (--publish, or --out is the data file) and has passed every
    check, so an E1-off or incomplete run can never add a row. With no new date on or after the forward start, no log is created;
    an existing one is handed on unchanged when it is read from one place and written to another (CI)."""
    probs = publish_problems(doc, report, out, publish, now)
    new_log, old = None, None
    publishing = publish or Path(out).resolve() == CANONICAL_OUT.resolve()
    try:
        if probs:
            raise Refused("; ".join(probs))
        if publishing and log_out:
            old = read_log(log_from or log_out)
            new_log, added = update_forward_log(old, doc, report, now, run)
            rows = (new_log or old or {}).get("rows") or []
            report["forward_log"] = {"added": [r["date"] for r in added], "rows": len(rows),
                                     "history_moved_pct": added[0]["history_moved_pct"] if added else None}
    except Refused as e:
        report["refused"] = str(e)
        write_json(report, report_path)
        print("REFUSED: %s. Nothing written; report in %s" % (e, report_path))
        return 2
    write_doc(doc, out)
    if new_log is not None:
        write_log(new_log, log_out)
    elif old is not None and Path(log_out).resolve() != Path(log_from or log_out).resolve():
        write_log(old, log_out)
    write_json(report, report_path)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="D3+E1 with tie-break A through the frozen simulator, as a model_curve/1 file.")
    ap.add_argument("--out", default=str(CANONICAL_OUT), help="curve file (default: data/d3e1_shadow_curve.json)")
    ap.add_argument("--report", help="run report JSON (default: <cache-dir>/last_report.json)")
    ap.add_argument("--cache-dir", default=os.environ.get("D3E1_SHADOW_CACHE") or str(Path.home() / ".cache" / "d3e1-shadow"))
    ap.add_argument("--e1", choices=("on", "off", "auto"), default="auto",
                    help="on: needs SEC_USER_AGENT (or a full SEC cache with --offline); off: D3+E, NOT the live model; "
                         "auto: on when SEC_USER_AGENT is set")
    ap.add_argument("--publish", action="store_true", help="CI: apply every check for the data file whatever --out is")
    ap.add_argument("--cold", action="store_true", help="fetch every name's history again (the cache is rewritten)")
    ap.add_argument("--offline", action="store_true", help="no network: run on the cache as it is")
    ap.add_argument("--start", default=CK.START, help="first day (the first US session on or after it is used)")
    ap.add_argument("--capital", type=float, default=float(CK.CAPITAL), help="start capital in HKD")
    ap.add_argument("--end", help="last close, YYYY-MM-DD (default: the last settled close)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--min-interval", type=float, default=0.25, help="seconds between Yahoo requests across all workers")
    ap.add_argument("--log", default=str(FORWARD_LOG), help="forward log to write (default: data/d3e1_forward_log.json)")
    ap.add_argument("--log-from", help="forward log to read and extend (default: the same file as --log)")
    ap.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID") or "local", help="recorded in each new log row")
    a = ap.parse_args(argv)

    now = dt.datetime.now(dt.timezone.utc)
    agent = (os.environ.get("SEC_USER_AGENT") or "").strip() or None
    e1 = a.e1 if a.e1 != "auto" else ("on" if agent else "off")
    capital = int(a.capital) if float(a.capital).is_integer() else a.capital
    report_path = Path(a.report) if a.report else Path(a.cache_dir) / "last_report.json"
    canonical = Path(a.out).resolve() == CANONICAL_OUT.resolve()
    if e1 == "off" and (canonical or a.publish):
        print("REFUSED: E1 is off (%s), so this would not be the live model; the data file takes only a run where E1 ran. "
              "For a local check, pass --e1 off with --out pointing elsewhere." % ("no SEC_USER_AGENT" if not agent else "--e1 off"))
        return 2
    if e1 == "on" and not agent and not a.offline:
        print("REFUSED: --e1 on needs SEC_USER_AGENT in the environment (the repo secret, in CI).")
        return 2
    try:
        FZ.verify()
    except FZ.FrozenEdited as e:
        print("REFUSED: %s" % e)
        return 2
    fz = FZ.load()
    try:
        doc, report = build(fz, now, a.cache_dir, start=a.start, capital=capital, end=a.end, e1=e1, agent=agent, cold=a.cold,
                            offline=a.offline, workers=a.workers, min_interval=a.min_interval)
    except Refused as e:
        write_json(getattr(e, "report", {"refused": str(e)}), report_path)
        print("REFUSED: %s. Nothing written; report in %s" % (e, report_path))
        return 2
    code = finish(doc, report, a.out, report_path, a.publish, now, log_out=a.log, log_from=a.log_from, run=a.run_id)
    if code:
        return code
    r = report["result"]
    print("WROTE %s: %s, %d points %s to %s" % (a.out, doc["model"], len(doc["series"]), doc["start_date"], doc["as_of_bar"]))
    print("  end HK$%s, %s a year, worst fall %s, %d closed trades; E1 %s"
          % ("{:,.0f}".format(r["end_value"]), "n/a" if r["annual"] is None else "%+.1f%%" % (100 * r["annual"]),
             "%+.1f%%" % (100 * r["worst_fall"]), r["closed_trades"], report["e1"]["ran"]))
    print("  time %s s (bars %s, install %s, E1 %s, sim %s), peak memory %s MB; report %s"
          % (report["timings_s"].get("total"), report["timings_s"].get("bars"), report["timings_s"].get("install"),
             report["timings_s"].get("e1"), report["timings_s"].get("sim"), report.get("peak_rss_mb"), report_path))
    fl = report.get("forward_log")
    print("  forward log: %s" % ("not touched (not a published run)" if fl is None else
                                 "%d rows, %d added%s" % (fl["rows"], len(fl["added"]), "" if not fl["added"] else
                                                          ", history moved %+.3f%%" % fl["history_moved_pct"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
