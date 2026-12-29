#!/usr/bin/env python3
"""The Growth card's two D3+E1 model lines: D3+E1, and D3+E1 with the 100-day market filter, each started in cash with the
account's own money on the account's first chart day (config.START, config.CAPITAL_HKD), and brought up to date each night.

From the repo root (Python 3.11+, numpy, pandas):

    python engine/growth_sims/run_d3e1_growth.py --out-dir OUT [--cache-dir DIR] [--from-dir data] [--run-id ID] [--end YYYY-MM-DD]
    python engine/growth_sims/run_d3e1_growth.py --out-dir OUT --cache-dir DIR --e1 off --end 2026-12-14   (a local check)

The engine is the nightly D3+E1 job's own (engine/shadow_d3e1/run_shadow_curve.build_all): the frozen live-faithful simulator
of the bot (engine/forward, frozen 2026-11-05) with the same rules, list, costs, E1 filter and market filter, run OFFLINE on the
price and SEC cache that job saved (no Yahoo request; SEC only for a copy that is due, and only with SEC_USER_AGENT). Nothing
under engine/shadow_d3e1/ or engine/forward/ is edited; this file only imports them.

When the money is first invested (what the simulator's `start` means, read from engine/forward/live_sim.py and fp_sim.py):
  * Sim(cfg) with start S converts the HKD capital into USD at the last exchange rate on or before S-1, less USD 2 (the
    owner's day-0 conversion), and holds nothing else;
  * go() begins on day S with the 09:00 UTC run, which decides US (and crypto, never bought) on the last US close on or before
    S-1 and fills those buys at S's US open (limit = that close + 0.5%); HK is decided at the 09:00 run only in UK winter, on
    S's own HK close; JP and EU are first decided at S's 23:35 UTC run on S's closes and fill at S+1's opens;
  * the first curve point is S's, valued at S's 23:35 run.
So S = the first US session AFTER config.START: the HKD is converted at START's close rate, the first run acts on START's US
close, the first buys fill at the next session's prices, and no price, trade or fee of START or before touches the line. The
simulator's first point is S, so the START row is prepended at exactly CAPITAL_HKD. (S = START itself would fill buys at
START's own US open, from the close before it: not allowed.) Every run proves this and refuses otherwise: no fill on or
before START, the first curve point after START.

Each line stands alone: one refused never stops the other. A problem both share (frozen files moved, the prices, E1) refuses
both. A line is written only when its whole run passes the D3+E1 job's own checks for E1 (E1 ran on every US name it had to
judge; at most max(5, 2%) older SEC copies) - unless E1 is switched off with --e1 off, a local check whose files say so in
`method` and may never go to data/. Offline, the price, exchange-rate and index checks cannot see a failed download (the
cache keeps the last good bar), so the default end never passes a close the D3+E1 job itself PUBLISHED (below).

Add-only (engine/growth_sims/growth_log.py): --from-dir holds the committed files (default data/); each line's new file is
growth_log.merge(committed, ...) and passes growth_log.problems against it. When the run's last date is not after the
committed file's last row, nothing is written for that line (a no-op night). The runner never writes into data/: the commit
job copies the files in.

End, for each line on its own: --end (a local check), else the smallest of: the last settled close
(forward/scoreboard.last_finished_close); the close the cache was last brought to (its state.json "last_end"); and the
"as_of_bar" of the D3+E1 job's committed curve for THAT line (config.PUBLISHED, read from --published-dir, default data/).
That job commits each curve only after every check passed on fresh downloads, but it saves its cache (and last_end) even on
a night it refused. So a refused night is a no-op for that line, never a row built on stale prices, exchange rates or index
bars that could then never be corrected, and it never holds back the other line. A curve that cannot be read refuses its
own line. When the two lines' ends differ, the simulator is run once per end (each run is the job's own build_all for that
line alone). The data checks (run_shadow_curve.data_gates) then apply at each end, unchanged.

Exit codes: 0 every requested line written or nothing new; 2 a line refused (the other written if it passed); 1 an error.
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
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from growth_sims import config as CFG          # noqa: E402
from growth_sims import growth_log as GL       # noqa: E402

DATA_DIR = REPO / "data"
# build_all's variant (plus plain Model E) -> the growth line's key in config
KEY_OF = {"d3e1": "d3e1", "mf": "d3e1_mf", "e": "e"}
E1_TEXT = "the E1 earnings filter from SEC filings by filing date"
E1_OFF_TEXT = "the E1 earnings filter SWITCHED OFF (a local check, not the live model)"


class Refused(Exception):
    """A check failed: the line is not written."""


def spec(key):
    """(file name, model name) of a growth line from config."""
    s = CFG.SPECS[key]
    return s["file"], s["model"]


def utc_stamp(now):
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def day_after(day):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()


def method_text(variant, e1_on):
    if variant == "e":
        return ("The nightly D3+E1 job's own frozen simulator of the bot's original plain Model E rules "
                "(15 slots, two runs a weekday, IBKR costs, the HK$50,000 order cap, E dips only - no D3 breakouts, "
                "no E1 earnings filter, no market filter), run on the prices that job saved, in cash until the %s "
                "close and trading from the next session." % CFG.START)
    e1 = E1_TEXT if e1_on else E1_OFF_TEXT
    base = ("The nightly D3+E1 job's own frozen simulator of the bot's rules (15 slots, two runs a weekday, IBKR costs, the "
            "HK$50,000 order cap, %s), run on the prices that job saved, in cash until the %s close and trading from the next "
            "session" % (e1, CFG.START))
    if variant == "mf":
        return base + ", plus the 100-day market filter: no new buy in a market whose home index closes below its 100-day average."
    return base + "."


def default_end(cache_dir, now, published=None, log=print):
    """The last settled close, but not past the close the cache was last refreshed to (state.json last_end), nor past
    `published`, the last close the D3+E1 job committed its curves for (GL.published_close)."""
    from forward import scoreboard as SB
    from shadow_d3e1 import cache as C
    settled = SB.last_finished_close(now)
    end = settled
    last = C.read_state(cache_dir).get("last_end")
    if last and str(last) < end:
        log("end: the cache was last brought to %s (before the last settled close %s)" % (last, settled))
        end = str(last)
    if published and str(published) < end:
        log("end: the D3+E1 job's committed curves are as of %s: not running past it (a close it refused is never added)"
            % published)
        end = str(published)
    return end


def inside(path, folder):
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def first_trades(res, start_day):
    """What the simulator bought first: (summary dict, problems). No fill may be on or before START."""
    import pandas as pd
    rows = []
    for name in ("trades", "open"):
        df = res.get(name)
        if df is not None and len(df):
            for _, r in df.iterrows():
                rows.append((pd.Timestamp(r["fill_date"]).date().isoformat(), pd.Timestamp(r["signal_date"]).date().isoformat(),
                             str(r.get("order_run")), str(r["ticker"]), str(r["market"])))
    rows.sort()
    probs = ["a buy filled on %s, on or before %s" % (r[0], start_day) for r in rows if r[0] <= start_day][:3]
    if not rows:
        return {"first_fill": None, "buys": 0}, probs
    d0 = rows[0][0]
    first = [r for r in rows if r[0] == d0]
    return {"first_fill": d0, "buys": len(rows),
            "first_day_buys": ["%s %s (signal %s, %s run)" % (t, m, s, run) for _, s, run, t, m in first],
            "first_signal_dates": sorted({r[1] for r in first})}, probs


def run_series_of(doc):
    """The run's series for growth_log.merge: the START row at exactly CAPITAL_HKD, then the simulator's own points."""
    pts = [(d, float(v)) for d, v in doc["series"]]
    if not pts or pts[0][0] <= CFG.START:
        raise Refused("the simulator's first point %s is not after %s: the start would let a trade or price of that day in"
                      % (pts[0][0] if pts else None, CFG.START))
    return [[CFG.START, float(CFG.CAPITAL_HKD)]] + [[d, round(v, 2)] for d, v in pts]


def main(argv=None):
    ap = argparse.ArgumentParser(description="The Growth card's D3+E1 lines (D3+E1, and D3+E1 with the market filter) from "
                                             "%s with HK$%s, as growth_sim/1 files." % (CFG.START, CFG.CAPITAL_HKD))
    ap.add_argument("--out-dir", required=True, help="where the new files go (never data/: the commit job copies them in)")
    ap.add_argument("--from-dir", default=str(DATA_DIR), help="where the committed files are read from (default: data/)")
    ap.add_argument("--cache-dir", default=os.environ.get("D3E1_SHADOW_CACHE") or str(Path.home() / ".cache" / "d3e1-shadow"),
                    help="the D3+E1 job's bar and SEC cache (read offline)")
    ap.add_argument("--e1", choices=("on", "off"), default="on",
                    help="on (default): E1 from the cached SEC copies (SEC asked only for a due copy, with SEC_USER_AGENT); "
                         "off: D3+E, NOT the live model - a local check")
    ap.add_argument("--end", help="last close, YYYY-MM-DD (default: the last settled close, not past the cache's last refresh)")
    ap.add_argument("--variants", default="d3e1,mf,e", help="comma list of d3e1, mf, e (default all three)")
    ap.add_argument("--published-dir", default=str(DATA_DIR),
                    help="where the D3+E1 job's committed curves are read from, for the default end (default: data/)")
    ap.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID") or "local", help="recorded in each new row")
    ap.add_argument("--report", help="also write the run's reports (JSON) here")
    a = ap.parse_args(argv)

    t_all = time.time()
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    out_dir, from_dir = Path(a.out_dir), Path(a.from_dir)
    if inside(out_dir, DATA_DIR):
        print("REFUSED: --out-dir %s is inside data/; the commit job alone puts files there." % out_dir)
        return 2
    variants = tuple(v.strip() for v in a.variants.split(",") if v.strip())
    if not variants or not set(variants) <= set(KEY_OF) or len(set(variants)) != len(variants):
        print("ERROR: --variants must be distinct names from %s" % sorted(KEY_OF))
        return 1
    agent = (os.environ.get("SEC_USER_AGENT") or "").strip() or None

    from forward import frozen as FZ
    from forward import live_sim as LS
    from forward.fp_sim import ForwardSim
    from shadow_d3e1 import check_curve as CK
    from shadow_d3e1 import run_shadow_curve as RSC
    import numpy as np

    try:
        FZ.verify()
    except FZ.FrozenEdited as e:
        print("REFUSED: %s" % e)
        return 2
    fz = FZ.load()
    # each line's own end; a line whose committed curve cannot be read is refused alone
    ends, early = {}, {}
    for v in variants:
        if a.end:
            ends[v] = a.end
            continue
        try:
            published = GL.published_close([Path(a.published_dir) / Path(p).name for p in CFG.PUBLISHED[KEY_OF[v]]])
        except ValueError as e:
            early[v] = "the D3+E1 job's committed curve: %s" % e
            continue
        ends[v] = default_end(a.cache_dir, now, published, log=lambda m, v=v: print("%s %s" % (KEY_OF[v], m)))
    groups = {}
    for v in variants:
        if v in ends:
            groups.setdefault(ends[v], []).append(v)
    end = max(ends.values()) if ends else None
    engine_start = day_after(CFG.START)
    print("D3+E1 growth lines %s from %s with HK$%s: engine start on or after %s, end %s, E1 %s, cache %s (offline)"
          % (",".join(KEY_OF[v] for v in variants), CFG.START, CFG.CAPITAL_HKD, engine_start,
             ", ".join("%s %s" % (KEY_OF[v], ends.get(v, "refused")) for v in variants), a.e1, a.cache_dir))

    # read each simulator result as build_all makes it (the trades, for the proof below); nothing in it is changed
    captured = {}
    real_simulate = RSC._simulate

    def keep(v, base_cfg, table):
        res = real_simulate(v, base_cfg, table)
        captured[v] = {"res": res, "cfg": dict(base_cfg)}
        return res

    RSC._simulate = keep
    built, shared = {}, {}
    try:
        for e_end, group in sorted(groups.items()):
            rsc_group = [v for v in group if v in ("d3e1", "mf")]
            want_e = "e" in group
            try:
                if rsc_group:
                    built.update(RSC.build_all(fz, now, a.cache_dir, variants=tuple(rsc_group), start=engine_start,
                                               capital=CFG.CAPITAL_HKD, end=e_end, e1=a.e1, agent=agent, offline=True))
                elif want_e:
                    # Load and gate the offline cache and install LS.DATA cleanly with zero SEC calls
                    RSC.build_all(fz, now, a.cache_dir, variants=("d3e1",), start=engine_start,
                                  capital=CFG.CAPITAL_HKD, end=e_end, e1="off", agent=agent, offline=True)
                if want_e:
                    s_eff_e = RSC.first_session_on_or_after(engine_start)
                    e_cfg = dict(fz.settings["sim"], capital=float(CFG.CAPITAL_HKD), start=s_eff_e, end=e_end,
                                 **fz.settings["arms"]["E_A"])
                    t_e = time.time()
                    e_res = ForwardSim(e_cfg, fp=True).go().result()
                    e_sec = round(time.time() - t_e, 1)
                    captured["e"] = {"res": e_res, "cfg": dict(e_cfg)}
                    curve = e_res["curve"]
                    if not len(curve):
                        built["e"] = (None, {"refused": "the plain Model E simulator valued no day between %s and %s"
                                                        % (s_eff_e, e_end)})
                    else:
                        e_model = spec("e")[1]
                        e_doc = {
                            "schema": CK.SCHEMA, "model": e_model,
                            "engine": RSC.ENGINE_TEXT, "stock_list": RSC.stock_list_text(fz),
                            "start_date": s_eff_e, "start_capital_hkd": CFG.CAPITAL_HKD,
                            "generated_utc": utc_stamp(now), "as_of_bar": str(curve.index[-1].date()),
                            "series": [[d.date().isoformat(), round(float(x), 2)] for d, x in curve.items()],
                        }
                        probs_e = CK.check_doc(e_doc, model=e_model, capital=CFG.CAPITAL_HKD,
                                               start=engine_start, start_latest=s_eff_e)
                        if probs_e:
                            built["e"] = (None, {"refused": "the plain Model E curve fails its checks: " + "; ".join(probs_e)})
                        else:
                            built["e"] = (e_doc, {"variant": "e", "start_date": s_eff_e, "timings_s": {"sim": e_sec}})
            except RSC.Refused as e:
                for v in group:
                    shared[v] = {"refused": str(e), "reports": getattr(e, "reports", None)}
    finally:
        RSC._simulate = real_simulate
    for v, why in early.items():
        built[v] = (None, {"refused": why})
    for v, rr in shared.items():
        built[v] = (None, {"refused": rr["refused"]})
    if not any(built[v][0] is not None for v in variants):
        why = "; ".join("%s: %s" % (KEY_OF[v], built[v][1].get("refused")) for v in variants)
        print("REFUSED (%s): %s. Nothing written." % ("both lines" if len(variants) > 1 else KEY_OF[variants[0]], why))
        if a.report:
            RSC.write_json({"refused": why, "ends": ends, "reports": {KEY_OF[v]: shared.get(v) for v in variants}}, a.report)
        return 2

    # the US close the first 09:00 run decides on: the last US session on or before the engine's first day - 1
    gd = LS.DATA["gdates"].get("US")
    code, reports, summary = 0, {}, []
    for v in variants:
        key = KEY_OF[v]
        fname = spec(key)[0]
        doc, rep = built[v]
        info = {"key": key, "file": fname, "written": False}
        reports[key] = {"report": rep, "growth": info}
        try:
            if doc is None:
                raise Refused(rep.get("refused") or "not built")
            e1_on = a.e1 == "on"
            if v == "e":
                pass
            elif e1_on:
                probs = CK.check_report(rep, variant=v)
                if probs:
                    raise Refused("; ".join(probs))
            elif rep.get("e1", {}).get("ran") != "off":
                raise Refused("E1 was meant to be off, but ran %r" % rep.get("e1", {}).get("ran"))
            cap = captured.get(v)
            if cap is None:
                raise Refused("no simulator result was seen")
            if v == "e" and cap["cfg"].get("variant") != "E":
                raise Refused("plain Model E ran with variant %r" % (cap["cfg"].get("variant"),))
            s_eff = rep["start_date"]
            if cap["cfg"].get("start") != s_eff or float(cap["cfg"].get("capital")) != float(CFG.CAPITAL_HKD):
                raise Refused("the simulator ran with start %s, capital %s" % (cap["cfg"].get("start"), cap["cfg"].get("capital")))
            j = int(np.searchsorted(gd, LS.dnum(s_eff), "left")) - 1
            decides_on = str(np.datetime64(int(gd[j]), "D")) if j >= 0 else None
            if not (s_eff > CFG.START and decides_on is not None and decides_on <= CFG.START):
                raise Refused("engine start %s (first run decides on the US close %s) does not follow %s"
                              % (s_eff, decides_on, CFG.START))
            ft, probs = first_trades(cap["res"], CFG.START)
            if probs:
                raise Refused("; ".join(probs))
            series = run_series_of(doc)
            info.update(engine_start=s_eff, first_run_decides_on_us_close=decides_on, first_point=doc["series"][0],
                        as_of=doc["as_of_bar"], points=len(series), end_value=series[-1][1],
                        return_pct=round((series[-1][1] / float(CFG.CAPITAL_HKD) - 1.0) * 100.0, 3),
                        sim_seconds=rep.get("timings_s", {}).get("sim"), **ft)
            try:
                old = GL.read(from_dir / fname)
                new, minfo = GL.merge(old, key, series, utc_stamp(now), str(a.run_id), method_text(v, e1_on))
            except ValueError as e:
                raise Refused(str(e))
            info["merge"] = minfo
            if not minfo["write"]:
                info["note"] = minfo["note"]
                summary.append(info)
                continue
            probs = GL.problems(new, committed=old, first=old is None)
            if probs:
                raise Refused("the new file fails its checks: " + "; ".join(probs))
            out = out_dir / fname
            GL.write(new, out)
            info.update(written=True, out=str(out), rows=len(new["rows"]),
                        file_end=new["rows"][-1], last_run=new["last_run"])
        except Refused as e:
            info["refused"] = str(e)
            code = 2
        summary.append(info)

    total = round(time.time() - t_all, 1)
    rss = RSC.peak_rss_mb()
    for info in summary:
        if info.get("refused"):
            print("REFUSED %s (%s): %s" % (info["key"], info["file"], info["refused"]))
            continue
        print("%s %s: engine start %s (first run decides on the US close %s), first buys fill %s from signals %s; %d buys"
              % ("WROTE" if info["written"] else "UNCHANGED", info.get("out") or info["file"], info["engine_start"],
                 info["first_run_decides_on_us_close"], info.get("first_fill"), ", ".join(info.get("first_signal_dates") or []),
                 info.get("buys", 0)))
        print("  run %s -> %s: %d points, end HK$%s (%+.2f%% since %s)" % (CFG.START, info["as_of"], info["points"],
                                                                           "{:,.2f}".format(info["end_value"]), info["return_pct"],
                                                                           CFG.START))
        if info["written"]:
            lr = info["last_run"]
            print("  file: %d rows, last %s %s; added %s, history moved %s%%%s"
                  % (info["rows"], info["file_end"]["date"], info["file_end"]["nav"], lr.get("added"), lr.get("history_moved_pct"),
                     (", note: " + lr["note"]) if lr.get("note") else ""))
        else:
            print("  %s" % info.get("note"))
    print("time %s s, peak memory %s MB" % (total, rss))
    if a.report:
        RSC.write_json({"run_utc": utc_stamp(now), "end": end, "ends": ends, "total_s": total, "peak_rss_mb": rss, "lines": summary,
                        "reports": reports}, a.report)
    return code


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
