#!/usr/bin/env python3
"""Checks a model_curve/1 file, the run report and the forward log before they may be committed. Standard library only, so the
commit job can run it with the runner's own python3 and nothing installed. From the repo root:

    python3 -I engine/shadow_d3e1/check_curve.py data/d3e1_shadow_curve.json --report report.json --max-age-days 6 \
        --log d3e1_forward_log.json --log-git-path data/d3e1_forward_log.json
    python3 -I engine/shadow_d3e1/check_curve.py data/d3e1_mf_shadow_curve.json --variant mf --report report_mf.json \
        --max-age-days 6 --log d3e1_mf_forward_log.json --log-git-path data/d3e1_mf_forward_log.json

--variant picks the model the files must carry: d3e1 (the original model, the default) or mf (the original model with the
100-day market filter); for mf the report must also say the filter ran on fresh index bars.

--log-git-path compares the log with the copy committed at git HEAD: every row there must still be there, unchanged and in the
same place (add-only). A log absent from HEAD is the first one. A --log file that does not exist is skipped (no row yet).

Exit 0 and "OK ..." when every check passes; exit 1 and one line per problem otherwise.
"""
import argparse
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys

SCHEMA = "model_curve/1"
KEYS = ("schema", "model", "engine", "stock_list", "start_date", "start_capital_hkd", "generated_utc", "as_of_bar", "series")
CANONICAL_MODEL = "D3+E1 with tie-break A (original model)"
MF_MODEL = "D3+E1 with tie-break A and the 100-day market filter (original model with market filter)"
MODEL_OF = {"d3e1": CANONICAL_MODEL, "mf": MF_MODEL}       # the variant -> the model its curve and log must carry
START = "2015-05-04"          # the first trading day on or after this is the start (contract: same as V19)
START_LATEST = "2015-05-08"   # ... which must fall in that first week
CAPITAL = 200000
FIRST_TOLERANCE = 0.05        # the first point is the first close after the first day's fills and costs
MAX_DAY_MOVE = 0.35           # a 15-slot book does not move 35% in a day: a bigger step is a data fault
MAX_STALE_FALLBACK_SHARE = 0.02
GEN_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

# the add-only forward log (contract, fix round of 15 Dec)
LOG_SCHEMA = "forward_log/1"
FORWARD_START = "2026-12-16"
LOG_METHOD = ("each night appends the day return that night's full run reports for every new trading date after the last logged "
              "date; a logged row is never changed")
LOG_KEYS = ("schema", "model", "forward_start", "method", "rows")
ROW_KEYS = ("date", "ret", "nav_run", "history_moved_pct", "logged_utc", "run")
# review L4: a row a night appends for an earlier date than its newest (nights missed, or the filter log's first run after it
# ships late) carries "backfilled": true; a row logged the night after its own close has no such key
OPTIONAL_ROW_KEYS = ("backfilled",)
MAX_LOG_RET = 0.5


def _date(s):
    try:
        if not isinstance(s, str) or len(s) != 10:
            return None
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def load_strict(path):
    """JSON with NaN / Infinity refused (json would otherwise accept them)."""
    def bad(c):
        raise ValueError("non-finite number %s in %s" % (c, path))
    with open(path, encoding="utf-8") as h:
        return json.loads(h.read(), parse_constant=bad)


def check_doc(doc, today=None, max_age_days=None, model=CANONICAL_MODEL, capital=CAPITAL, start=START, start_latest=START_LATEST):
    """[problems] for a model_curve/1 document; empty when it passes. model=None skips the model check."""
    p = []
    if not isinstance(doc, dict):
        return ["not a JSON object"]
    if set(doc) != set(KEYS):
        p.append("keys differ from the schema: missing %s, extra %s" % (sorted(set(KEYS) - set(doc)), sorted(set(doc) - set(KEYS))))
    if doc.get("schema") != SCHEMA:
        p.append("schema is %r, not %r" % (doc.get("schema"), SCHEMA))
    if model is not None and doc.get("model") != model:
        p.append("model is %r, not %r" % (doc.get("model"), model))
    for k in ("engine", "stock_list"):
        if not isinstance(doc.get(k), str) or not doc.get(k).strip():
            p.append("%s is empty" % k)
    sd = _date(doc.get("start_date"))
    if sd is None or not (dt.date.fromisoformat(start) <= sd <= dt.date.fromisoformat(start_latest)):
        p.append("start_date %r is not the first trading day on or after %s" % (doc.get("start_date"), start))
    if not _num(doc.get("start_capital_hkd")) or doc.get("start_capital_hkd") != capital:
        p.append("start_capital_hkd is %r, not %r" % (doc.get("start_capital_hkd"), capital))
    if not isinstance(doc.get("generated_utc"), str) or not GEN_RE.match(doc["generated_utc"]):
        p.append("generated_utc %r is not YYYY-MM-DDTHH:MM:SSZ" % doc.get("generated_utc"))
    asof = _date(doc.get("as_of_bar"))
    if asof is None:
        p.append("as_of_bar %r is not a date" % doc.get("as_of_bar"))
    s = doc.get("series")
    if not isinstance(s, list) or len(s) < 2:
        return p + ["series is missing or shorter than two points"]
    prev, prev_v = None, None
    for k, pt in enumerate(s):
        if not (isinstance(pt, list) and len(pt) == 2):
            p.append("point %d is not [date, value]" % k)
            break
        d, v = _date(pt[0]), pt[1]
        if d is None:
            p.append("point %d has a bad date %r" % (k, pt[0]))
            break
        if not _num(v) or v <= 0:
            p.append("point %d (%s) has a bad value %r" % (k, pt[0], v))
            break
        if prev is not None and d <= prev:
            p.append("dates not strictly ascending at point %d (%s after %s)" % (k, d, prev))
            break
        if d.weekday() >= 5:
            p.append("point %d (%s) is a weekend day" % (k, d))
            break
        if prev_v is not None and abs(v / prev_v - 1) > MAX_DAY_MOVE:
            p.append("a %.0f%% move in one day at %s: a data fault" % (100 * (v / prev_v - 1), d))
            break
        prev, prev_v = d, v
    else:
        if sd is not None and _date(s[0][0]) != sd:
            p.append("the first point %s is not start_date %s" % (s[0][0], sd))
        if asof is not None and _date(s[-1][0]) != asof:
            p.append("the last point %s is not as_of_bar %s" % (s[-1][0], asof))
        if _num(s[0][1]) and _num(capital) and abs(s[0][1] / capital - 1) > FIRST_TOLERANCE:
            p.append("the first value %s is more than %.0f%% from the capital %s" % (s[0][1], 100 * FIRST_TOLERANCE, capital))
    if today is not None and max_age_days is not None and asof is not None and (today - asof).days > max_age_days:
        p.append("stale: as_of_bar %s is %d days before %s (limit %d)" % (asof, (today - asof).days, today, max_age_days))
    return p


def check_report(rep, variant="d3e1"):
    """[problems] for the run report: the curve may be published only if E1 ran on every US name it had to judge; for the
    market-filter variant, only if the report is that run's and the filter ran on fresh bars of all four indices."""
    p = []
    if not isinstance(rep, dict):
        return ["the report is not a JSON object"]
    if variant not in MODEL_OF:
        return ["unknown variant %r" % variant]
    if rep.get("variant", "d3e1") != variant:
        p.append("the report is the %r run's, not the %r run's" % (rep.get("variant", "d3e1"), variant))
    if variant == "mf":
        mf = rep.get("market_filter") if isinstance(rep.get("market_filter"), dict) else {}
        if mf.get("ran") != "yes":
            p.append("the market filter did not run on fresh bars of all four indices (ran=%r)" % mf.get("ran"))
    if rep.get("refused"):
        p.append("the run refused: %s" % rep.get("refused"))
    e = rep.get("e1") or {}
    if e.get("enabled") is not True:
        p.append("E1 was switched off: this is not the live model")
    if e.get("ran") != "yes":
        p.append("E1 did not run in full (ran=%r, %d names failed)" % (e.get("ran"), len(e.get("names_failed") or [])))
    stale = e.get("stale_fallback") or []
    asked = e.get("names_asked") or 0
    if len(stale) > max(5, MAX_STALE_FALLBACK_SHARE * asked):
        p.append("SEC could not be asked for %d names, which used an older copy" % len(stale))
    return p


def _loads_strict(text, where):
    def bad(c):
        raise ValueError("non-finite number %s in %s" % (c, where))
    return json.loads(text, parse_constant=bad)


def check_log(log, head_log=None, model=CANONICAL_MODEL, forward_start=FORWARD_START, every_weekday=True):
    """[problems] for a forward_log/1 document. head_log: the copy committed before (None for the first log); every row there
    must still be here, unchanged and in the same place, and the header must not change. every_weekday: the simulator values
    every weekday, so the D3+E1 log may skip none, starting on the first weekday on or after forward_start."""
    p = []
    if not isinstance(log, dict):
        return ["the log is not a JSON object"]
    if set(log) != set(LOG_KEYS):
        p.append("log keys differ from the schema: missing %s, extra %s" % (sorted(set(LOG_KEYS) - set(log)), sorted(set(log) - set(LOG_KEYS))))
    if log.get("schema") != LOG_SCHEMA:
        p.append("log schema is %r, not %r" % (log.get("schema"), LOG_SCHEMA))
    if model is not None and log.get("model") != model:
        p.append("log model is %r, not %r" % (log.get("model"), model))
    if log.get("forward_start") != forward_start:
        p.append("log forward_start is %r, not %r" % (log.get("forward_start"), forward_start))
    if log.get("method") != LOG_METHOD:
        p.append("log method text differs from the contract")
    rows = log.get("rows")
    if not isinstance(rows, list):
        return p + ["log rows are not a list"]
    fs = _date(forward_start)
    prev = None
    for k, r in enumerate(rows):
        if not isinstance(r, dict) or not set(ROW_KEYS) <= set(r) <= set(ROW_KEYS + OPTIONAL_ROW_KEYS):
            p.append("log row %d does not have exactly the keys %s (and optionally %s)" % (k, list(ROW_KEYS), list(OPTIONAL_ROW_KEYS)))
            continue
        # backfilled: true exactly when the next row was logged in the same run (same logged_utc and run) - never false, never
        # on a row logged alone or last in its run
        nxt = rows[k + 1] if k + 1 < len(rows) and isinstance(rows[k + 1], dict) else {}
        batched = (nxt.get("logged_utc"), nxt.get("run")) == (r.get("logged_utc"), r.get("run"))
        if "backfilled" in r and r["backfilled"] is not True:
            p.append("log row %d (%s): backfilled is %r; it is true or absent" % (k, r.get("date"), r["backfilled"]))
        elif batched and "backfilled" not in r:
            p.append("log row %d (%s) was logged in the same run as a later date but is not marked backfilled" % (k, r.get("date")))
        elif not batched and "backfilled" in r:
            p.append("log row %d (%s) is marked backfilled but no later date was logged in its run" % (k, r.get("date")))
        d = _date(r["date"])
        if d is None:
            p.append("log row %d has a bad date %r" % (k, r["date"]))
            continue
        if fs is not None and d < fs:
            p.append("log row %d (%s) is before forward_start %s" % (k, d, fs))
        if d.weekday() >= 5:
            p.append("log row %d (%s) is a weekend day" % (k, d))
        if prev is not None and d <= prev:
            p.append("log dates not ascending or duplicated at row %d (%s after %s)" % (k, d, prev))
        elif every_weekday:
            want = (prev + dt.timedelta(days=1)) if prev is not None else fs
            while want is not None and want.weekday() >= 5:
                want += dt.timedelta(days=1)
            if want is not None and d != want:
                p.append("log row %d (%s): a weekday was skipped, %s expected" % (k, d, want))
        if not _num(r["ret"]) or abs(r["ret"]) > MAX_LOG_RET:
            p.append("log row %d (%s): ret %r is not finite or beyond +-%.0f%%" % (k, r["date"], r["ret"], 100 * MAX_LOG_RET))
        if not _num(r["nav_run"]) or r["nav_run"] <= 0:
            p.append("log row %d (%s): bad nav_run %r" % (k, r["date"], r["nav_run"]))
        if not _num(r["history_moved_pct"]):
            p.append("log row %d (%s): bad history_moved_pct %r" % (k, r["date"], r["history_moved_pct"]))
        if not isinstance(r["logged_utc"], str) or not GEN_RE.match(r["logged_utc"]):
            p.append("log row %d (%s): logged_utc %r is not YYYY-MM-DDTHH:MM:SSZ" % (k, r["date"], r["logged_utc"]))
        if not isinstance(r["run"], str) or not r["run"].strip():
            p.append("log row %d (%s): run is empty" % (k, r["date"]))
        prev = d if (prev is None or d > prev) else prev
    if rows and _date(rows[0].get("date") if isinstance(rows[0], dict) else None) is not None:
        if rows[0]["history_moved_pct"] != 0.0 and (head_log is None or not head_log.get("rows")):
            p.append("the first log row must have history_moved_pct 0.0")
    if head_log is not None:
        if not isinstance(head_log, dict):
            p.append("the committed log is not a JSON object")
        else:
            for k in ("schema", "model", "forward_start", "method"):
                if head_log.get(k) != log.get(k):
                    p.append("log %s changed from the committed copy" % k)
            old = head_log.get("rows") or []
            if len(rows) < len(old):
                p.append("the log lost rows: %d committed, %d now" % (len(old), len(rows)))
            for k, r in enumerate(old[:len(rows)]):
                if rows[k] != r:
                    p.append("log row %d (%s) differs from the committed copy: a logged row is never changed" % (k, r.get("date") if isinstance(r, dict) else r))
    return p


def committed_copy(rel_path):
    """The file at git HEAD, parsed, or None when HEAD has no such file. Raises when git cannot answer. Run from the repo root."""
    rel = rel_path.replace(os.sep, "/")
    ls = subprocess.run(["git", "ls-tree", "HEAD", "--", rel], capture_output=True, text=True)
    if ls.returncode != 0:
        raise RuntimeError("git ls-tree failed: %s" % ls.stderr.strip()[:200])
    if not ls.stdout.strip():
        return None
    show = subprocess.run(["git", "show", "HEAD:" + rel], capture_output=True)
    if show.returncode != 0:
        raise RuntimeError("git show failed: %s" % show.stderr.decode("utf-8", "replace").strip()[:200])
    return _loads_strict(show.stdout.decode("utf-8"), "HEAD:" + rel)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check a model_curve/1 file (and the forward log) before they are committed.")
    ap.add_argument("curve")
    ap.add_argument("--report", help="the run report; required for the D3+E1 curve (E1 must have run)")
    ap.add_argument("--max-age-days", type=int, default=None, help="refuse when as_of_bar is older than this many days")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today, UTC)")
    ap.add_argument("--variant", choices=sorted(MODEL_OF), default="d3e1",
                    help="d3e1: the original model (default); mf: the original model with the 100-day market filter")
    ap.add_argument("--any-model", action="store_true", help="do not require the canonical model name")
    ap.add_argument("--log", help="the forward log to check; skipped when the file does not exist (no row yet)")
    ap.add_argument("--log-git-path", help="repo path of the committed log: the log must keep every row of the copy at git HEAD")
    ap.add_argument("--log-head", help="a file holding the earlier copy of the log (instead of --log-git-path)")
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
    try:
        doc = load_strict(a.curve)
    except Exception as e:
        print("PROBLEM cannot read %s: %s" % (a.curve, e))
        return 1
    model = None if a.any_model else MODEL_OF[a.variant]
    probs = check_doc(doc, today=today, max_age_days=a.max_age_days, model=model)
    if a.report:
        try:
            probs += check_report(load_strict(a.report), variant=a.variant)
        except Exception as e:
            probs.append("cannot read the report %s: %s" % (a.report, e))
    log_note = ""
    if a.log and os.path.exists(a.log):
        if os.path.islink(a.log):
            probs.append("the log %s is a link" % a.log)
        else:
            try:
                log = load_strict(a.log)
                head = load_strict(a.log_head) if a.log_head else committed_copy(a.log_git_path) if a.log_git_path else None
                probs += check_log(log, head_log=head, model=model)
                rows = log.get("rows") or []
                if rows and not probs:
                    log_note = "; log %d rows to %s (%d new)" % (len(rows), rows[-1]["date"], len(rows) - len((head or {}).get("rows") or []))
                    if isinstance(doc.get("series"), list) and doc["series"] and rows[-1]["date"] > doc["series"][-1][0]:
                        probs.append("the log runs past the curve (%s after %s)" % (rows[-1]["date"], doc["series"][-1][0]))
            except Exception as e:
                probs.append("cannot check the log %s: %s" % (a.log, e))
    elif a.log:
        log_note = "; no log yet"
    for x in probs:
        print("PROBLEM " + x)
    if probs:
        return 1
    s = doc["series"]
    print("OK %s: %d points %s to %s, first %.2f, last %.2f%s" % (a.curve, len(s), s[0][0], s[-1][0], s[0][1], s[-1][1], log_note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
