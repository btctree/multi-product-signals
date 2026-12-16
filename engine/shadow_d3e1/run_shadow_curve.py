#!/usr/bin/env python3
"""The original model (D3+E1 with tie-break A) as a nightly shadow curve, through the repo's frozen live-faithful simulator, and
the same model with the 100-day market filter as a second curve from the same run.

From the repo root:

    python engine/shadow_d3e1/run_shadow_curve.py --e1 on --publish             (CI: needs SEC_USER_AGENT; writes the data files)
    python engine/shadow_d3e1/run_shadow_curve.py --e1 off --out some/other.json  (no SEC access: a local check, NOT the live model;
                                                                                   the filter's curve goes to some/other_mf.json)
    python engine/shadow_d3e1/check_curve.py data/d3e1_shadow_curve.json --report REPORT
    python engine/shadow_d3e1/check_curve.py data/d3e1_mf_shadow_curve.json --variant mf --report REPORT_MF

Two variants, one fetch, one E1 pass, two simulations:
  d3e1  the original model: data/d3e1_shadow_curve.json, data/d3e1_forward_log.json;
  mf    the original model with the 100-day market filter (market_filter.py: no new buy in a market whose home index closes
        below its 100-day average on the decision bar; exits never gated; switched on in the frozen simulator from outside):
        data/d3e1_mf_shadow_curve.json, data/d3e1_mf_forward_log.json.
Each line is written when its own checks pass (review L4): a refusal of one never holds back the other, but it fails the run
(exit 2). A problem both share (frozen files, prices, E1) refuses both. --mf off runs the original model alone.

What one run does:
  1. checks that nothing frozen has moved (engine/forward/frozen.py), and stops if it has;
  2. brings the bar cache up to the last settled close: on a warm cache only the last 35 days of each name are fetched from Yahoo,
     on a cold one everything from 2014-01-02 (cache.py);
  3. refuses if the data are bad: too many failed downloads, no fresh exchange rates or interest rate, more than 5% of the names
     Yahoo answered for ending over 7 days early, or prices that stop short of the last settled US close - the newest US bar, or
     fewer than 95% of the US names Yahoo answered for, before the last NYSE session on or before the run's close (NYSE holidays
     stepped over: engine/nyse_holidays.py). Since 16 Dec 2026 (owner's approval); it used to accept a US bar up to 4 days old;
  4. builds the rule arrays with the frozen code (forward.scoreboard.install_data, forward.rules), runs E1 on every US dip from the
     start with SEC facts by filing date (cache.SecFacts), or skips E1 with --e1 off;
  5. runs the scoreboard's LIVE arm (variant D3E1, rank rawmom; sizing cashfree, cap 50,000, kill off, FX hold) through
     forward.fp_sim.ForwardSim from the first US session on or after 2015-05-04 to the last settled close, starting with
     HK$200,000 in cash. Only the capital differs from the frozen settings (HK$222,000 there); it is passed in, never written;
  6. with the filter (mf): refuses the filter's line only if an index has no fresh bars, fewer than 100 bars before the start, or
     a newest bar more than 5 weekdays before the close; else runs the same arm again with the filter on (kill "mkt100+off", the
     run's own index table), from the same start with the same capital;
  7. writes the model_curve/1 files and a run report each, each line on its own checks. The data files are written only when E1
     ran in full: anything else is refused;
  8. for a published run only, appends to each add-only forward log (forward_log/1) one row per new curve date on or after
     2026-12-16 (update_forward_log); an earlier row is never changed; rows a night appends for earlier dates are marked
     "backfilled": true.

Nothing under execution/ reads any of this, and this reads nothing the bot writes. No result here reaches the bot.
Exit codes: 0 every line written, 2 a line refused (the other written if it passed), 1 error.
"""
import argparse
import copy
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
from shadow_d3e1 import market_filter as MF   # noqa: E402
import nyse_holidays as NY                    # noqa: E402  (engine/: the data checks' NYSE holiday table)

CANONICAL_OUT = REPO / "data" / "d3e1_shadow_curve.json"
FORWARD_LOG = REPO / "data" / "d3e1_forward_log.json"
CANONICAL_MF_OUT = REPO / "data" / "d3e1_mf_shadow_curve.json"
MF_FORWARD_LOG = REPO / "data" / "d3e1_mf_forward_log.json"
V19_TICKERS = ENGINE / "v19_runtime" / "cache_tickers.json"
ARM = "LIVE"                       # the scoreboard's arm for "D3+E1 with tie-break A"
E1_OFF_MODEL = "D3+E with tie-break A, E1 OFF: NOT the live model (local check only)"
E1_PART_MODEL = "D3+E1 with tie-break A, E1 INCOMPLETE: not exactly the live model"
MF_E1_OFF_MODEL = "D3+E with tie-break A and the 100-day market filter, E1 OFF: NOT the live model (local check only)"
MF_E1_PART_MODEL = "D3+E1 with tie-break A and the 100-day market filter, E1 INCOMPLETE: not exactly the live model"
ENGINE_TEXT = ("The repo's frozen live-faithful simulator of the bot (engine/forward, frozen 2026-11-05): one pool of 15 slots, "
               "two runs a weekday, limit entries, IBKR fees, HK stamp duty, the FX hold on conversions, HK$50k order cap, "
               "kill switch off; as-traded Yahoo prices with dividends; E1 from SEC filings by filing date.")
MF_ENGINE_TEXT = (" With the 100-day market filter on new buys: no new buy in a market whose home index (S&P 500, Hang Seng, "
                  "Nikkei 225, Euro Stoxx 50; Yahoo closes) closes below the mean of its last 100 closes on the decision bar; "
                  "a skipped candidate leaves its slot to the next one; exits are never gated.")
# variant -> what its files must say and where they go. "d3e1" is the original model, the one --out / --log / --report name.
VARIANTS = {
    "d3e1": {"label": "the original model", "model": CK.CANONICAL_MODEL, "e1_off": E1_OFF_MODEL, "e1_part": E1_PART_MODEL,
             "out": CANONICAL_OUT, "log": FORWARD_LOG, "engine_extra": ""},
    "mf": {"label": "the original model with the market filter", "model": CK.MF_MODEL, "e1_off": MF_E1_OFF_MODEL,
           "e1_part": MF_E1_PART_MODEL, "out": CANONICAL_MF_OUT, "log": MF_FORWARD_LOG, "engine_extra": MF_ENGINE_TEXT},
}
assert set(VARIANTS) == set(CK.MODEL_OF) and all(VARIANTS[v]["model"] == CK.MODEL_OF[v] for v in VARIANTS)
# The newest US bar, and MIN_US_AT_CLOSE of the US names Yahoo answered for, must reach the last NYSE session on or before the
# run's close (owner's approval, 16 Dec 2026). The old rule took a newest US bar up to 4 calendar days old, so a run whose
# prices stopped a session short was published as tonight's line.
MIN_US_AT_CLOSE = 0.95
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


def data_gates(fz, bars, info, end, offline, own=()):
    """Raise Refused when the bars cannot honestly give a curve to `end`. Returns the names Yahoo answered for that end early.
    own: names only one variant reads (the four indices, the filter's), left to that variant's own checks so that a failed
    index download refuses the filter's line and never the original model's."""
    s = fz.settings
    wanted = len(fz.sim_tickers) + len(s["fx_tickers"]) + 1
    failed = {t: w for t, w in info["download_failures"].items() if t not in set(own)}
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
    us_close = settled_us_close(end)
    if max(us).date() < us_close:
        raise Refused("stale data: the newest US bar is %s, before the last settled US close %s (the run's close is %s; NYSE "
                      "holidays excepted) - Yahoo has not published it yet" % (max(us).date(), us_close, end))
    answered = [t for t in fz.sim_tickers if t in bars and (offline or t not in info["carried"])]
    late = sorted(t for t in answered if (e - bars[t].index[-1]).days > STALE_NAME_DAYS)
    if answered and len(late) > MAX_STALE_NAMES * len(answered):
        raise Refused("stale data: %d of %d names end more than %d days before %s, for example %s"
                      % (len(late), len(answered), STALE_NAME_DAYS, end, ", ".join(late[:5])))
    us_answered = [t for t in answered if fz.market_of.get(t) == "US"]
    short = sorted(t for t in us_answered if bars[t].index[-1].date() < us_close)
    if us_answered and len(us_answered) - len(short) < MIN_US_AT_CLOSE * len(us_answered):
        raise Refused("stale data: only %d of %d US names reach the last settled US close %s (need %d%%), for example %s"
                      % (len(us_answered) - len(short), len(us_answered), us_close, round(100 * MIN_US_AT_CLOSE),
                         ", ".join(short[:5])))
    return late


def settled_us_close(end):
    """The US close a run to `end` must reach: the last NYSE session on or before it (engine/nyse_holidays.py), as a date.
    On a US holiday that is the session before, so a holiday never refuses the run."""
    return NY.session_on_or_before(pd.Timestamp(end).date())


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


def build(fz, now, cache_dir, **kw):
    """(doc, report) of the original model alone, as before the filter's curve was added. Raises Refused. See build_all."""
    doc, rep = build_all(fz, now, cache_dir, variants=("d3e1",), **kw)["d3e1"]
    if doc is None:
        e = Refused(rep["refused"])
        e.report, e.reports = rep, {"d3e1": rep}
        raise e
    return doc, rep


def _variant_report(report, v):
    """The run's report as one variant's report: the shared parts (data, E1, timings so far) copied; the filter's says so."""
    r = copy.deepcopy(report)
    if v == "mf":
        r["variant"] = "mf"
        r["settings"]["kill"] = MF.KILL
        r["settings"]["market_filter"] = "100-day, home index, new buys only (market_filter.py)"
    return r


def _simulate(v, base_cfg, table):
    """One frozen-simulator run of the arm: as configured, or with the filter switched on from outside (market_filter.py)."""
    if v != "mf":
        return ForwardSim(base_cfg, fp=True).go().result()
    cfg = MF.config(base_cfg, table)
    with MF.installed(table):
        sim = ForwardSim(cfg, fp=True)
        if sim.idx is not table or sim.kill != "off" or sim.mkt_half:
            raise Refused("the simulator did not take the filter as set (kill %r, half %r)" % (sim.kill, sim.mkt_half))
        return sim.go().result()


def build_all(fz, now, cache_dir, variants=("d3e1", "mf"), start=CK.START, capital=CK.CAPITAL, end=None, e1="on", agent=None,
              bars_fn=DS.yahoo_bars, sec_request=C.sec_request, cold=False, offline=False, workers=4, min_interval=0.25,
              v19_path=V19_TICKERS, log=print):
    """{variant: (doc, report)} for each of `variants` ("d3e1": the original model; "mf": the same with the 100-day market
    filter), from one fetch, one install and one E1 pass.

    Each variant stands alone (review L4): a problem that is one variant's own - the filter's index data, its simulation, its
    curve's checks - refuses that variant only; its entry is (None, report) with report["refused"] saying why, and the other
    goes on. A problem both share - the frozen files, the prices, E1 - raises Refused, with e.report (the first variant's
    report) and e.reports ({variant: report}) filled in."""
    variants = tuple(variants)
    if not variants or not set(variants) <= set(VARIANTS) or len(set(variants)) != len(variants):
        raise ValueError("variants must be distinct names from %s, not %r" % (sorted(VARIANTS), variants))
    mf_on = "mf" in variants
    t_all = time.time()
    s = fz.settings
    end = end or SB.last_finished_close(now)
    report = {"run_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end, "start_requested": start, "capital_hkd": capital,
              "arm": ARM, "settings": dict(s["sim"], **s["arms"][ARM], fp=True, freeze_commit=s.get("freeze_commit")),
              "e1": {"enabled": e1 != "off", "ran": None}, "timings_s": {}, "refused": None}
    reports = {}
    try:
        indices = list(MF.INDEX_OF.values()) if mf_on else []
        wanted = list(dict.fromkeys(fz.sim_tickers + list(s["fx_tickers"].values()) + [s["rate_ticker"]] + indices))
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
        report["data"]["ending_early"] = data_gates(fz, bars, info, end, offline, own=indices)
        table, mf_info, own_refusal = None, None, {}
        if mf_on:
            why = MF.problems(bars, info["carried"], start, end, offline)
            if why:
                own_refusal["mf"] = "the market filter cannot run: " + "; ".join(why)
                mf_info = {"ran": "no", "problems": why}
            else:
                table = MF.index_table(bars)
                mf_info = {"ran": "yes", "rule": "no new buy in a market whose home index closes below the mean of its last %d "
                                                 "closes on the decision bar; exits never gated" % MF.SMA_DAYS,
                           "kill": MF.KILL, "indices": MF.summary(bars, end)}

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

        base_cfg = dict(s["sim"], capital=float(capital), start=start_eff, end=end, **s["arms"][ARM])
        ran = report["e1"]["ran"]
        stock_list = stock_list_text(fz, v19_path)
        out = {}
        for v in variants:
            V = VARIANTS[v]
            rep = reports[v] = _variant_report(report, v)
            if v == "mf":
                rep["market_filter"] = copy.deepcopy(mf_info)
            try:
                if v in own_refusal:
                    raise Refused(own_refusal[v])
                t0 = time.time()
                res = _simulate(v, base_cfg, table)
                rep["timings_s"]["sim"] = round(time.time() - t0, 1)
                curve = res["curve"]
                if not len(curve):
                    raise Refused("the simulator valued no day between %s and %s" % (start_eff, end))

                model = V["model"] if ran == "yes" else V["e1_off"] if ran == "off" else V["e1_part"]
                engine = ENGINE_TEXT if ran == "yes" else ENGINE_TEXT.replace("E1 from SEC filings by filing date.",
                                                                             "E1 %s." % ("switched off" if ran == "off" else "incomplete"))
                doc = {"schema": CK.SCHEMA, "model": model, "engine": engine + V["engine_extra"], "stock_list": stock_list,
                       "start_date": start_eff, "start_capital_hkd": int(capital) if float(capital).is_integer() else float(capital),
                       "generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "as_of_bar": str(curve.index[-1].date()),
                       "series": [[d.date().isoformat(), round(float(x), 2)] for d, x in curve.items()]}
                base_day = (pd.Timestamp(start_eff) - pd.Timedelta(days=1)).date().isoformat()
                m = SB.curve_metrics(curve.to_numpy(dtype=float), capital, base_day, end)
                t = res["trades"]
                skips = {}
                for y in res["skips"].values():
                    for k, n in y.items():
                        skips[k] = skips.get(k, 0) + n
                rep["result"] = dict(m, closed_trades=int(len(t)), open_positions=int(len(res["open"])),
                                     buys_filled=int(len(t) + len(res["open"])),
                                     win_rate=round(float((t["ret"].to_numpy() > 0).mean()), 4) if len(t) else None,
                                     costs_hkd={k: round(x, 2) for k, x in res["costs"].items()}, fx_conversions=res["fx_count"],
                                     skips=skips, cash_end_hkd=round(float(res["cash"].iloc[-1]), 2))
                if v == "mf":
                    rep["market_filter"]["candidates_skipped"] = int(skips.get(MF.SKIP_REASON, 0))
                elif MF.SKIP_REASON in skips:
                    raise Refused("the original model's run skipped buys for the market filter: the filter leaked into it")
                probs = CK.check_doc(doc, model=model, capital=doc["start_capital_hkd"], start=start,
                                     start_latest=CK.START_LATEST if start == CK.START else start_eff)
                if probs:
                    raise Refused("the curve fails its own checks: " + "; ".join(probs))
                if v != "d3e1" and "d3e1" in out and out["d3e1"][0] is not None and \
                        [d for d, _ in doc["series"]] != [d for d, _ in out["d3e1"][0]["series"]]:
                    raise Refused("it valued other days than the original model (%s to %s, %d points)"
                                  % (doc["series"][0][0], doc["series"][-1][0], len(doc["series"])))
                out[v] = (doc, rep)
            except Refused as e:
                rep["refused"] = str(e) if len(variants) == 1 else "%s: %s" % (V["label"], e)
                log("REFUSED %s" % rep["refused"])
                out[v] = (None, rep)
        total, rss = round(time.time() - t_all, 1), peak_rss_mb()
        for _, rep in out.values():
            rep["timings_s"]["total"] = total
            rep["peak_rss_mb"] = rss
        return out
    except Refused as e:
        report["refused"] = str(e)
        report["timings_s"]["total"] = round(time.time() - t_all, 1)
        report["peak_rss_mb"] = peak_rss_mb()
        for v in variants:
            r = reports.get(v) or _variant_report(report, v)
            r.update(refused=str(e), peak_rss_mb=report["peak_rss_mb"])
            r["timings_s"]["total"] = report["timings_s"]["total"]
            reports[v] = r
        e.reports = reports
        e.report = reports[variants[0]]
        raise


def update_forward_log(old, doc, report, now, run, variant="d3e1"):
    """(new log, added rows), or (None, []) when the curve has no new date on or after the forward start.

    Contract (fix round of 15 Dec): each night appends, for every curve date after the last logged one (and on or after
    2026-12-16), the day return tonight's full run reports; a logged row is never changed. ret = tonight's value on the date over
    tonight's value on the previous curve date, minus 1; nav_run = tonight's value on the date; history_moved_pct = tonight's value
    on the last previously logged date over that row's nav_run, minus 1, x 100 (0.0 when nothing was logged before), the same for
    every row added tonight. Only a run whose E1 ran in full may write a row. variant: "d3e1" or "mf", the model the log keeps
    (the filter's log takes only a filter run's curve and report).

    When one night appends several rows - nights the job missed, or the filter log's first run after it ships later than
    2026-12-16 - every row but the newest also carries "backfilled": true: its day return comes from a later night's run, not
    from the night after its own close. A row logged the night after its close has no such key."""
    model = VARIANTS[variant]["model"]
    e = report.get("e1") or {}
    if e.get("enabled") is not True or e.get("ran") != "yes" or doc.get("model") != model:
        raise Refused("no forward-log row from a run whose E1 did not run in full (E1 %s)" % e.get("ran"))
    if report.get("variant", "d3e1") != variant:
        raise Refused("the %s log takes no row from the %s run's report" % (variant, report.get("variant", "d3e1")))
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
    for k, d in enumerate(new_dates):
        i = at[d]
        if i == 0:
            raise Refused("no curve value before %s" % d)
        row = {"date": d, "ret": round(ser[i][1] / ser[i - 1][1] - 1.0, 10), "nav_run": ser[i][1],
               "history_moved_pct": moved, "logged_utc": stamp, "run": str(run)}
        if k < len(new_dates) - 1:
            row["backfilled"] = True        # logged tonight with a later date: not the night after its own close (review L4)
        added.append(row)
    head = {k: old[k] for k in ("schema", "model", "forward_start", "method")} if old else \
        {"schema": CK.LOG_SCHEMA, "model": model, "forward_start": CK.FORWARD_START, "method": CK.LOG_METHOD}
    new = dict(head, rows=rows + added)
    probs = CK.check_log(new, head_log=old, model=model)
    if probs:
        raise Refused("the forward log fails its checks: " + "; ".join(probs))
    return new, added


def write_log(log, path):
    """forward_log/1 with one row per line; the same content always gives the same bytes."""
    head = ['  %s: %s' % (json.dumps(k), json.dumps(log[k])) for k in CK.LOG_KEYS if k != "rows"]
    rows = ["    " + json.dumps({k: r[k] for k in CK.ROW_KEYS + CK.OPTIONAL_ROW_KEYS if k in r}) for r in log["rows"]]
    text = "{\n" + ",\n".join(head) + ',\n  "rows": [\n' + ",\n".join(rows) + "\n  ]\n}\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def read_log(path):
    p = Path(path)
    return CK.load_strict(str(p)) if p.exists() else None


def _same(a, b):
    return a is not None and b is not None and Path(a).resolve() == Path(b).resolve()


def publish_problems(doc, report, out, publish, now, variant="d3e1"):
    """Why this curve may not go to `out`: a data file takes only its own model (the original model, or the original model with
    the market filter), from 2015 at HK$200,000, to the last close."""
    V = VARIANTS[variant]
    others = [VARIANTS[w]["out"] for w in VARIANTS if w != variant]
    if any(_same(out, o) for o in others):
        return ["%s may not be written to another model's data file (%s)" % (V["label"], out)]
    if not (publish or _same(out, V["out"])):
        return []
    p = CK.check_doc(doc, today=now.date(), max_age_days=6, model=V["model"]) + CK.check_report(report, variant=variant)
    if report.get("start_requested") != CK.START or report.get("capital_hkd") != CK.CAPITAL:
        p.append("only the 2015-05-04 start at HK$200,000 may be published")
    if report.get("end") != SB.last_finished_close(now):
        p.append("only a run to the last settled close (%s) may be published, not %s" % (SB.last_finished_close(now), report.get("end")))
    if report.get("data", {}).get("offline"):
        p.append("an offline run (no fresh prices) may not be published")
    return p


def finish(doc, report, out, report_path, publish, now, log_out=FORWARD_LOG, log_from=None, run="local", variant="d3e1"):
    """One variant's files: see finish_all."""
    return finish_all([{"variant": variant, "doc": doc, "report": report, "out": out, "report_path": report_path,
                        "log_out": log_out, "log_from": log_from}], publish, now, run=run)


def finish_all(items, publish, now, run="local"):
    """Write each variant's curve, forward log and report when that variant passes its own checks; a refused variant gets only
    its report. One line's refusal never holds back the other (review L4), but it fails the run: the exit code is 0 when every
    variant was written and 2 when any was refused. items: [{"variant", "doc" (None when the build refused it), "report", "out",
    "report_path", "log_out", "log_from"}]; each written item gets it["written"] = True.

    A variant's log is touched only when its curve is being published (--publish, or its out is its data file) and has passed
    every check, so an E1-off or incomplete run can never add a row; its curve and its log are written together or not at all.
    With no new date on or after the forward start, no log is created; an existing one is handed on unchanged when it is read
    from one place and written to another (CI)."""
    paths = [p for it in items for p in (it["out"], it["log_out"], it["report_path"]) if p]
    if len({str(Path(p).resolve()) for p in paths}) != len(paths):
        why = "two of the files to write are the same file: %s" % ", ".join(str(p) for p in paths)
        for it in items:
            it["report"]["refused"] = why
            write_json(it["report"], it["report_path"])
        print("REFUSED: %s. Nothing written; report in %s" % (why, ", ".join(str(it["report_path"]) for it in items)))
        return 2
    code = 0
    for it in items:
        v, doc, report = it["variant"], it["doc"], it["report"]
        V = VARIANTS[v]
        new_log, old = None, None
        try:
            if doc is None:
                raise Refused(report.get("refused") or "%s was not built" % V["label"])
            probs = publish_problems(doc, report, it["out"], publish, now, variant=v)
            if probs:
                raise Refused("; ".join(probs))
            if it["log_out"] and any(_same(it["log_out"], VARIANTS[w]["log"]) for w in VARIANTS if w != v):
                raise Refused("%s may not write another model's forward log (%s)" % (V["label"], it["log_out"]))
            if (publish or _same(it["out"], V["out"])) and it["log_out"]:
                old = read_log(it["log_from"] or it["log_out"])
                new_log, added = update_forward_log(old, doc, report, now, run, variant=v)
                rows = (new_log or old or {}).get("rows") or []
                report["forward_log"] = {"added": [r["date"] for r in added], "rows": len(rows),
                                         "backfilled": [r["date"] for r in added if r.get("backfilled")],
                                         "history_moved_pct": added[0]["history_moved_pct"] if added else None}
        except Refused as e:
            why = str(e) if (doc is None or len(items) == 1) else "%s: %s" % (V["label"], e)
            report["refused"] = why
            write_json(report, it["report_path"])
            print("REFUSED: %s. %s; report in %s" % (why, "Nothing written" if len(items) == 1 else
                                                     "Its files are not written (the other line's are, if they passed)",
                                                     it["report_path"]))
            code = 2
            continue
        write_doc(doc, it["out"])
        if new_log is not None:
            write_log(new_log, it["log_out"])
        elif old is not None and not _same(it["log_out"], it["log_from"] or it["log_out"]):
            write_log(old, it["log_out"])
        write_json(report, it["report_path"])
        it["written"] = True
    return code


def mf_twin(path, base_canonical, mf_canonical):
    """The filter's file beside one of the original model's: its data file for the data file; d3e1_X -> d3e1_mf_X; else X_mf."""
    p = Path(path)
    if _same(p, base_canonical):
        return Path(mf_canonical)
    if p.name.startswith("d3e1_"):
        return p.with_name("d3e1_mf_" + p.name[len("d3e1_"):])
    return p.with_name(p.stem + "_mf" + p.suffix)


def _print_written(out, doc, report, report_path):
    r = report["result"]
    print("WROTE %s: %s, %d points %s to %s" % (out, doc["model"], len(doc["series"]), doc["start_date"], doc["as_of_bar"]))
    print("  end HK$%s, %s a year, worst fall %s, %d closed trades, %d buys filled; E1 %s"
          % ("{:,.0f}".format(r["end_value"]), "n/a" if r["annual"] is None else "%+.1f%%" % (100 * r["annual"]),
             "%+.1f%%" % (100 * r["worst_fall"]), r["closed_trades"], r["buys_filled"], report["e1"]["ran"]))
    mf = report.get("market_filter")
    if mf:
        print("  market filter: %d candidates skipped; on the last bar %s" % (mf.get("candidates_skipped", 0), ", ".join(
            "%s %s %+.2f%%" % (m, "below" if x.get("below") else "above", x.get("pct_vs_sma100") or 0.0)
            for m, x in mf["indices"].items() if "below" in x)))
    print("  time %s s (bars %s, install %s, E1 %s, sim %s), peak memory %s MB; report %s"
          % (report["timings_s"].get("total"), report["timings_s"].get("bars"), report["timings_s"].get("install"),
             report["timings_s"].get("e1"), report["timings_s"].get("sim"), report.get("peak_rss_mb"), report_path))
    fl = report.get("forward_log")
    print("  forward log: %s" % ("not touched (not a published run)" if fl is None else
                                 "%d rows, %d added (%d back-filled)%s" % (fl["rows"], len(fl["added"]), len(fl["backfilled"]),
                                                                           "" if not fl["added"] else
                                                                           ", history moved %+.3f%%" % fl["history_moved_pct"])))


def main(argv=None):
    ap = argparse.ArgumentParser(description="D3+E1 with tie-break A through the frozen simulator, as a model_curve/1 file; "
                                             "and the same with the 100-day market filter, as a second one.")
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
    ap.add_argument("--mf", choices=("on", "off"), default="on",
                    help="on (default): also the original model with the 100-day market filter, written when its own checks "
                         "pass; its refusal fails the run but never holds back the original model's files")
    ap.add_argument("--mf-out", help="the filter's curve (default: data/d3e1_mf_shadow_curve.json beside the data file, "
                                     "else --out with _mf: d3e1_X -> d3e1_mf_X, X.json -> X_mf.json)")
    ap.add_argument("--mf-report", help="the filter's run report (default: --report's path with _mf)")
    ap.add_argument("--mf-log", help="the filter's forward log to write (default: data/d3e1_mf_forward_log.json, or --log with _mf)")
    ap.add_argument("--mf-log-from", help="the filter's forward log to read (default: --log-from with _mf, else --mf-log)")
    a = ap.parse_args(argv)

    now = dt.datetime.now(dt.timezone.utc)
    agent = (os.environ.get("SEC_USER_AGENT") or "").strip() or None
    e1 = a.e1 if a.e1 != "auto" else ("on" if agent else "off")
    capital = int(a.capital) if float(a.capital).is_integer() else a.capital
    report_path = Path(a.report) if a.report else Path(a.cache_dir) / "last_report.json"
    items = [{"variant": "d3e1", "out": Path(a.out), "report_path": report_path, "log_out": a.log, "log_from": a.log_from}]
    if a.mf == "on":
        items.append({"variant": "mf", "out": Path(a.mf_out) if a.mf_out else mf_twin(a.out, CANONICAL_OUT, CANONICAL_MF_OUT),
                      "report_path": Path(a.mf_report) if a.mf_report else mf_twin(report_path, CANONICAL_OUT, CANONICAL_MF_OUT),
                      "log_out": a.mf_log or (mf_twin(a.log, FORWARD_LOG, MF_FORWARD_LOG) if a.log else None),
                      "log_from": a.mf_log_from or (mf_twin(a.log_from, FORWARD_LOG, MF_FORWARD_LOG) if a.log_from else None)})
    canonical = any(_same(it["out"], VARIANTS[it["variant"]]["out"]) for it in items)
    if e1 == "off" and (canonical or a.publish):
        print("REFUSED: E1 is off (%s), so this would not be the live model; the data files take only a run where E1 ran. "
              "For a local check, pass --e1 off with --out (and --mf-out) pointing elsewhere."
              % ("no SEC_USER_AGENT" if not agent else "--e1 off"))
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
    variants = tuple(it["variant"] for it in items)
    try:
        built = build_all(fz, now, a.cache_dir, variants=variants, start=a.start, capital=capital, end=a.end, e1=e1, agent=agent,
                          cold=a.cold, offline=a.offline, workers=a.workers, min_interval=a.min_interval)
    except Refused as e:
        reps = getattr(e, "reports", None) or {}
        for it in items:
            write_json(reps.get(it["variant"]) or getattr(e, "report", None) or {"refused": str(e)}, it["report_path"])
        print("REFUSED: %s. Nothing written; report in %s" % (e, ", ".join(str(it["report_path"]) for it in items)))
        return 2
    for it in items:
        it["doc"], it["report"] = built[it["variant"]]
    code = finish_all(items, a.publish, now, run=a.run_id)
    for it in items:
        if it.get("written"):
            _print_written(it["out"], it["doc"], it["report"], it["report_path"])
    if code:
        print("FAILED: %s refused (see above); a refused line never holds back the other, but the run counts as failed."
              % ", ".join(VARIANTS[it["variant"]]["label"] for it in items if not it.get("written")))
    return code


if __name__ == "__main__":
    sys.exit(main())
