#!/usr/bin/env python3
"""The add-only files of the Growth card's model lines (schema growth_sim/1). Standard library only.

Used by both runners (run_v19_growth.py, run_d3e1_growth.py) to build and write the files, and by the nightly job's commit
step to check each file before it is committed. Works as a package module (from growth_sims import growth_log) and as a
script, also with python -I (it then finds config.py beside it by path). From the repo root:

    python3 -I engine/growth_sims/growth_log.py check NEW.json [--git-path data/growth_sim_X.json] [--key KEY]
    python3 -I engine/growth_sims/growth_log.py check NEW.json --head COMMITTED.json      (the earlier copy from a file)
    python3 -I engine/growth_sims/growth_log.py summary data/growth_sim_v19.json ...     (prints "v19 to 2026-12-18")

check: exit 0 and "OK ..." when the file passes every rule; exit 1 and one "PROBLEM ..." line per broken rule. --git-path
compares with the copy committed at git HEAD (run from the repo root): every committed row must still be there, unchanged and
in the same place. No copy at HEAD means this is the first file, so it must be one night's whole series. A file whose last row
is more than config.STALE_WEEKDAYS weekdays before its run date gives a WARNING line only, never a failure.

The rules (build contract, 21 Dec 2026):
  1. rows strictly ascending by date, no duplicates, every nav a finite number > 0 rounded to 2 decimals; rows[0] is
     {date: START, nav: CAPITAL_HKD}; key, model, start_date and start_capital_hkd match config.py.
  2. ADD-ONLY (owner, 18 Dec: past figures are never recalculated): a committed row never changes and is never removed.
     A night may only append rows dated after the last row.
  3. First file: the rows are the run's whole series from START, all logged by that night.
  4. Appending: nav_d = last.nav * run[d] / run[last.date] for each new date d - the run's own day returns compounded onto
     the stored line (worked out from the last stored row, so the rounding of one new row never carries into the next).
     A run with no value on the last stored date adds nothing and says why in last_run.note (written once: the same
     run end and note again is a night with nothing new).
  5. last_run.history_moved_pct: how far tonight's run differs from the stored line on the last stored date,
     ((run[last.date] / run[START]) / (last.nav / CAPITAL_HKD) - 1) * 100, rounded to 3 decimals. Information only.
  6. last_run.as_of_bar is the run's last date; created_utc never changes.
"""
import argparse
import copy
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import tempfile

try:                                          # as a package module: growth_sims.growth_log
    from . import config as C
except ImportError:                           # as a script (also python -I) or a top-level module: config.py beside it
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "growth_sims_config", os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.py"))
    C = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(C)

DOC_KEYS = ("schema", "key", "model", "start_date", "start_capital_hkd", "method", "created_utc", "rows", "last_run")
ROW_KEYS = ("date", "nav", "logged_utc", "run")
LAST_RUN_KEYS = ("utc", "run", "as_of_bar", "added", "history_moved_pct", "note")
UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T ]00:00:00(?:\.0+)?)?$")
START_TOLERANCE = 0.01        # the run's START value must be CAPITAL_HKD to the cent


# ------------------------------------------------------------------------------------------------------------- helpers --
def _date(s):
    """dt.date for a strict YYYY-MM-DD string, else None."""
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


def _utc(s):
    """dt.datetime (naive, UTC) for a strict YYYY-MM-DDTHH:MM:SSZ string, else None."""
    if not isinstance(s, str) or not UTC_RE.match(s):
        return None
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _day_key(d):
    """A run's date (str, datetime.date, datetime, pandas Timestamp, numpy datetime64) as YYYY-MM-DD. A time of day other
    than midnight in a string is refused."""
    if isinstance(d, dt.datetime) or (not isinstance(d, (str, dt.date)) and hasattr(d, "strftime")):
        s = d.strftime("%Y-%m-%d")
    elif isinstance(d, dt.date):
        s = d.isoformat()
    else:
        m = DATE_RE.match(str(d))
        s = m.group(1) if m else None
    if _date(s) is None:
        raise ValueError("the run has a date that is not a day: %r" % (d,))
    return s


def run_points(run_series):
    """The run as [(YYYY-MM-DD, float)], ascending. Takes a mapping date -> nav (a dict, a pandas Series), or a list of
    (date, nav) pairs or {"date", "nav"} dicts. Raises ValueError on a duplicate date or a nav that is not finite and > 0."""
    if run_series is None:
        raise ValueError("no run series")
    items = list(run_series.items()) if hasattr(run_series, "items") else list(run_series)
    out = {}
    for it in items:
        if isinstance(it, dict):
            d, v = it.get("date"), it.get("nav")
        else:
            try:
                d, v = it
            except (TypeError, ValueError):
                raise ValueError("a run point is not (date, nav): %r" % (it,))
        day = _day_key(d)
        if isinstance(v, bool):
            raise ValueError("the run's value on %s is not a number: %r" % (day, v))
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise ValueError("the run's value on %s is not a number: %r" % (day, v))
        if not math.isfinite(x) or x <= 0:
            raise ValueError("the run's value on %s is not a finite number above 0: %r" % (day, v))
        if day in out:
            raise ValueError("the run has %s twice" % day)
        out[day] = x
    return sorted(out.items())


def history_moved_pct(run_start, run_last, stored_last_nav, capital=None):
    """Rule 5: ((run[last.date] / run[START]) / (last.nav / CAPITAL_HKD) - 1) * 100, rounded to 3 decimals."""
    cap = C.CAPITAL_HKD if capital is None else capital
    x = round(((run_last / run_start) / (stored_last_nav / cap) - 1.0) * 100.0, 3)
    return 0.0 if x == 0 else x          # never -0.0


def weekdays_after(a, b):
    """Weekdays d with a < d <= b (dates)."""
    n, d = 0, a + dt.timedelta(days=1)
    while d <= b:
        if d.weekday() < 5:
            n += 1
        d += dt.timedelta(days=1)
    return n


# --------------------------------------------------------------------------------------------------------------- rules --
def problems(doc, committed=None, first=False):
    """[problems] for a growth_sim/1 document; empty when it passes.

    committed: the copy committed before (a parsed doc), or None. Every committed row must still be here, unchanged and in
    the same place; schema, key, model, start, capital and created_utc must not change.
    first: True when there is no committed copy at all (the nightly check found none at git HEAD): the file must then be one
    night's whole series (every row logged by the run in last_run)."""
    p = []
    if not isinstance(doc, dict):
        return ["not a JSON object"]
    if set(doc) != set(DOC_KEYS):
        p.append("keys differ from the schema: missing %s, extra %s"
                 % (sorted(set(DOC_KEYS) - set(doc)), sorted(set(doc) - set(DOC_KEYS))))
    if doc.get("schema") != C.SCHEMA:
        p.append("schema is %r, not %r" % (doc.get("schema"), C.SCHEMA))
    key = doc.get("key")
    spec = C.SPEC.get(key) if isinstance(key, str) else None
    if spec is None:
        p.append("key %r is not one of %s" % (key, list(C.KEYS)))
    elif doc.get("model") != spec["model"]:
        p.append("model is %r, not %r for key %s" % (doc.get("model"), spec["model"], key))
    if doc.get("start_date") != C.START:
        p.append("start_date is %r, not %s" % (doc.get("start_date"), C.START))
    cap = doc.get("start_capital_hkd")
    if not _num(cap) or cap != C.CAPITAL_HKD:
        p.append("start_capital_hkd is %r, not %s" % (cap, C.CAPITAL_HKD))
    if not isinstance(doc.get("method"), str) or not doc["method"].strip():
        p.append("method is empty")
    created = _utc(doc.get("created_utc"))
    if created is None:
        p.append("created_utc %r is not YYYY-MM-DDTHH:MM:SSZ" % (doc.get("created_utc"),))

    rows = doc.get("rows")
    if not isinstance(rows, list) or not rows:
        return p + ["rows are not a non-empty list"]
    prev_day, prev_logged, newest_logged = None, None, None
    rows_ok = True
    for k, r in enumerate(rows):
        if not isinstance(r, dict) or set(r) != set(ROW_KEYS):
            p.append("row %d does not have exactly the keys %s" % (k, list(ROW_KEYS)))
            rows_ok = False
            continue
        day = _date(r["date"])
        if day is None:
            p.append("row %d has a bad date %r" % (k, r["date"]))
            rows_ok = False
            continue
        if prev_day is not None and day <= prev_day:
            p.append("dates are not strictly ascending at row %d (%s after %s): a duplicate or out of order"
                     % (k, day, prev_day))
            rows_ok = False
        prev_day = day if prev_day is None or day > prev_day else prev_day
        nav = r["nav"]
        if not _num(nav) or nav <= 0:
            p.append("row %d (%s): nav %r is not a finite number above 0" % (k, r["date"], nav))
            rows_ok = False
        elif round(nav, 2) != nav:
            p.append("row %d (%s): nav %r is not rounded to 2 decimals" % (k, r["date"], nav))
        logged = _utc(r["logged_utc"])
        if logged is None:
            p.append("row %d (%s): logged_utc %r is not YYYY-MM-DDTHH:MM:SSZ" % (k, r["date"], r["logged_utc"]))
        else:
            if created is not None and logged < created:
                p.append("row %d (%s) was logged before the file was created" % (k, r["date"]))
            if prev_logged is not None and logged < prev_logged:
                p.append("row %d (%s) was logged before the row above it" % (k, r["date"]))
            if day > logged.date() + dt.timedelta(days=1):
                p.append("row %d (%s) is dated after the night it was logged (%s)" % (k, r["date"], r["logged_utc"]))
            prev_logged = logged
            newest_logged = logged if newest_logged is None or logged > newest_logged else newest_logged
        if not isinstance(r["run"], str) or not r["run"].strip():
            p.append("row %d (%s): run is empty" % (k, r["date"]))
    r0 = rows[0]
    if isinstance(r0, dict):
        if r0.get("date") != C.START or not _num(r0.get("nav")) or r0.get("nav") != C.CAPITAL_HKD:
            p.append("the first row is %s %r, not %s at the starting money %s"
                     % (r0.get("date"), r0.get("nav"), C.START, C.CAPITAL_HKD))
        if created is not None and r0.get("logged_utc") != doc.get("created_utc"):
            p.append("the first row was not logged when the file was created")

    lr = doc.get("last_run")
    if not isinstance(lr, dict) or set(lr) != set(LAST_RUN_KEYS):
        p.append("last_run does not have exactly the keys %s" % list(LAST_RUN_KEYS))
        lr = None
    else:
        lr_utc = _utc(lr["utc"])
        if lr_utc is None:
            p.append("last_run.utc %r is not YYYY-MM-DDTHH:MM:SSZ" % (lr["utc"],))
        elif newest_logged is not None and lr_utc < newest_logged:
            p.append("last_run.utc is before a row's logged_utc")
        if not isinstance(lr["run"], str) or not lr["run"].strip():
            p.append("last_run.run is empty")
        added = lr["added"]
        if not isinstance(added, int) or isinstance(added, bool) or not 0 <= added <= len(rows):
            p.append("last_run.added %r is not a count between 0 and %d" % (added, len(rows)))
            added = None
        if not _num(lr["history_moved_pct"]) or round(lr["history_moved_pct"], 3) != lr["history_moved_pct"]:
            p.append("last_run.history_moved_pct %r is not a number rounded to 3 decimals" % (lr["history_moved_pct"],))
        if not isinstance(lr["note"], str):
            p.append("last_run.note is not text")
        as_of = _date(lr["as_of_bar"])
        if as_of is None:
            p.append("last_run.as_of_bar %r is not YYYY-MM-DD" % (lr["as_of_bar"],))
        elif lr_utc is not None and as_of > lr_utc.date() + dt.timedelta(days=1):
            p.append("last_run.as_of_bar %s is after the night of the run" % lr["as_of_bar"])
        if added is not None and isinstance(lr["note"], str) and rows_ok and as_of is not None:
            last_day = _date(rows[-1]["date"])
            if added > 0:
                if lr["note"]:
                    p.append("last_run added rows but has a note (a note says why nothing was added)")
                if as_of != last_day:
                    p.append("last_run added rows, so the last row must be on as_of_bar %s, not %s" % (as_of, last_day))
                tail = rows[len(rows) - added:]
                if any((r["logged_utc"], r["run"]) != (lr["utc"], lr["run"]) for r in tail):
                    p.append("the last %d row(s) were not logged by the run in last_run" % added)
            else:
                if not lr["note"].strip():
                    p.append("last_run added nothing but has no note saying why")
                if as_of <= last_day:
                    p.append("last_run added nothing and its run ends on %s, not after the last row %s" % (as_of, last_day))
        if first:
            if added is not None and added != len(rows):
                p.append("a first file must be one night's whole series: %s of %d rows added" % (added, len(rows)))
            if lr["utc"] != doc.get("created_utc"):
                p.append("a first file must have been created by the run in last_run")
            if lr["history_moved_pct"] != 0.0:
                p.append("a first file has history_moved_pct 0.0")

    if committed is not None:
        if not isinstance(committed, dict) or not isinstance(committed.get("rows"), list):
            p.append("the committed copy is not a growth_sim/1 object with rows")
        else:
            for k in ("schema", "key", "model", "start_date", "start_capital_hkd", "created_utc"):
                if committed.get(k) != doc.get(k):
                    p.append("%s changed from the committed copy (%r -> %r)" % (k, committed.get(k), doc.get(k)))
            old = committed["rows"]
            if len(rows) < len(old):
                p.append("rows were removed: %d committed, %d now" % (len(old), len(rows)))
            for k, r in enumerate(old[:len(rows)]):
                if rows[k] != r:
                    p.append("row %d (%s) differs from the committed copy: a stored day never changes"
                             % (k, r.get("date") if isinstance(r, dict) else r))
            if lr is not None:
                if lr == committed.get("last_run"):
                    if len(rows) != len(old):
                        p.append("rows were added without a new last_run")
                else:
                    if isinstance(lr.get("added"), int) and len(rows) - len(old) != lr["added"]:
                        p.append("last_run.added is %r but %d row(s) are new against the committed copy"
                                 % (lr.get("added"), len(rows) - len(old)))
                    old_lr = committed.get("last_run") if isinstance(committed.get("last_run"), dict) else {}
                    a, b = _utc(lr.get("utc")), _utc(old_lr.get("utc"))
                    if a is not None and b is not None and a < b:
                        p.append("last_run is older than the committed copy's")
    return p


def warnings(doc, today=None):
    """[warnings] that never fail the check: a last row more than STALE_WEEKDAYS weekdays before the run date (last_run.utc's
    day, or `today`)."""
    try:
        last = _date(doc["rows"][-1]["date"])
        ref = today if today is not None else _utc(doc["last_run"]["utc"]).date()
    except Exception:
        return []
    if last is None or ref is None:
        return []
    n = weekdays_after(last, ref)
    if n > C.STALE_WEEKDAYS:
        return ["stale: %s's last row is %s, %d weekdays before the run date %s (more than %d)"
                % (doc.get("key"), last, n, ref, C.STALE_WEEKDAYS)]
    return []


# --------------------------------------------------------------------------------------------------------------- merge --
def merge(old_doc, key, run_series, now_utc, run_id, method):
    """Tonight's run joined to the stored file. Returns (new_doc, info).

    old_doc: the committed file (parsed), or None when there is none yet.
    run_series: the model's daily value from START (see run_points; dates before START are left out). Its START value must be
    CAPITAL_HKD: the model holds exactly the account's money in cash at the close of START.
    now_utc: YYYY-MM-DDTHH:MM:SSZ; run_id: GITHUB_RUN_ID or "local"; method: one plain sentence, engine and data.

    info: key, file (the file's name), path (its repo path), model, created, added, write, as_of_bar, last_date,
    history_moved_pct (None when it cannot be worked
    out), note. write is False on a night with nothing new (the run does not reach past the last stored day): new_doc is then
    the stored file unchanged and the runner writes nothing. Raises ValueError when the run or the stored file is refused."""
    spec = C.SPEC.get(key) if isinstance(key, str) else None
    if spec is None:
        raise ValueError("unknown key %r (one of %s)" % (key, list(C.KEYS)))
    if _utc(now_utc) is None:
        raise ValueError("now_utc %r is not YYYY-MM-DDTHH:MM:SSZ" % (now_utc,))
    rid = "" if run_id is None else str(run_id).strip()
    if not rid:
        raise ValueError("the run id is empty")
    if not isinstance(method, str) or not method.strip():
        raise ValueError("the method sentence is empty")
    method = method.strip()

    pts = [(d, v) for d, v in run_points(run_series) if d >= C.START]
    if not pts or pts[0][0] != C.START:
        raise ValueError("the run has no value on %s, the start day" % C.START)
    if abs(pts[0][1] - C.CAPITAL_HKD) > START_TOLERANCE:
        raise ValueError("the run's value on %s is %.2f, not the starting money %s" % (C.START, pts[0][1], C.CAPITAL_HKD))
    run = dict(pts)
    as_of = pts[-1][0]
    info = {"key": key, "file": spec["file"], "path": spec["path"], "model": spec["model"], "created": False, "added": 0,
            "write": False,
            "as_of_bar": as_of, "last_date": None, "history_moved_pct": None, "note": ""}

    if old_doc is None:
        rows = [{"date": d, "nav": round(v, 2), "logged_utc": now_utc, "run": rid} for d, v in pts]
        rows[0]["nav"] = float(C.CAPITAL_HKD)
        new = {"schema": C.SCHEMA, "key": key, "model": spec["model"], "start_date": C.START,
               "start_capital_hkd": C.CAPITAL_HKD, "method": method, "created_utc": now_utc, "rows": rows,
               "last_run": {"utc": now_utc, "run": rid, "as_of_bar": as_of, "added": len(rows),
                            "history_moved_pct": 0.0, "note": ""}}
        info.update(created=True, added=len(rows), write=True, last_date=rows[-1]["date"], history_moved_pct=0.0)
        bad = problems(new, first=True)
        if bad:
            raise ValueError("the new file fails its checks: " + "; ".join(bad))
        return new, info

    bad = problems(old_doc)
    if bad:
        raise ValueError("the stored file fails its own checks, so it is not extended: " + "; ".join(bad))
    if old_doc["key"] != key:
        raise ValueError("the stored file is for %r, not %r" % (old_doc["key"], key))
    last = old_doc["rows"][-1]
    info["last_date"] = last["date"]
    if last["date"] in run:
        info["history_moved_pct"] = history_moved_pct(run[C.START], run[last["date"]], last["nav"])

    if as_of <= last["date"]:
        info["note"] = ("the run ends on %s, which is not after the last stored day %s: nothing new tonight"
                        % (as_of, last["date"]))
        return copy.deepcopy(old_doc), info

    new = copy.deepcopy(old_doc)
    new["method"] = method
    if last["date"] not in run:
        note = ("the run has no value on %s, the last stored day, so it cannot be joined on and nothing was added"
                % last["date"])
        olr = old_doc["last_run"]
        if (olr["added"], olr["as_of_bar"], olr["note"]) == (0, as_of, note):
            info["note"] = note + " (as the stored file already says: nothing new tonight)"
            return copy.deepcopy(old_doc), info
        new["last_run"] = {"utc": now_utc, "run": rid, "as_of_bar": as_of, "added": 0, "history_moved_pct": 0.0,
                           "note": note}
        info.update(write=True, note=note)
    else:
        base = run[last["date"]]
        add = [{"date": d, "nav": round(last["nav"] * v / base, 2), "logged_utc": now_utc, "run": rid}
               for d, v in pts if d > last["date"]]
        new["rows"].extend(add)
        new["last_run"] = {"utc": now_utc, "run": rid, "as_of_bar": as_of, "added": len(add),
                           "history_moved_pct": info["history_moved_pct"], "note": ""}
        info.update(added=len(add), write=True, last_date=add[-1]["date"])
    bad = problems(new, committed=old_doc)
    if bad:
        raise ValueError("the extended file fails its checks: " + "; ".join(bad))
    return new, info


# ------------------------------------------------------------------------------------------------------ read and write --
def published_close(paths):
    """The last close every one of `paths` (a model job's committed output, config.PUBLISHED) was published for: the
    smallest "as_of_bar". ValueError when a file is missing, unreadable, a link, or has no valid as_of_bar: then nothing may
    be added (the caller refuses)."""
    paths = list(paths)
    if not paths:
        raise ValueError("no published file named")
    days = []
    for p in paths:
        p = os.fspath(p)
        if os.path.islink(p):
            raise ValueError("%s is a link" % p)
        try:
            with open(p, "r", encoding="utf-8") as f:
                doc = loads(f.read(), p)
        except OSError as e:
            raise ValueError("%s cannot be read (%s)" % (p, e))
        d = doc.get("as_of_bar") if isinstance(doc, dict) else None
        if not isinstance(d, str) or _date(d) is None:
            raise ValueError("%s has no valid as_of_bar (%r)" % (p, d))
        days.append(d)
    return min(days)


def loads(raw, where="the file"):
    """Strict parse: UTF-8, no byte-order mark, no NaN or Infinity."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    if raw.startswith("\ufeff"):
        raise ValueError("%s starts with a byte-order mark" % where)

    def bad(c):
        raise ValueError("non-finite number %s in %s" % (c, where))
    return json.loads(raw, parse_constant=bad)


def read(path):
    """The parsed file, or None when there is no file at path. Refuses a link and a file that is not strict JSON."""
    if not os.path.lexists(path):
        return None
    if os.path.islink(path):
        raise ValueError("%s is a link" % path)
    with open(path, "rb") as h:
        return loads(h.read(), path)


def dumps(doc):
    """The file's text: pure JSON, one row a line (so a night's change is the lines it adds), LF, ending in a newline."""
    def j(x):
        return json.dumps(x, ensure_ascii=False, allow_nan=False)
    lines = ["{"]
    for k in DOC_KEYS:
        comma = "," if k != DOC_KEYS[-1] else ""
        if k == "rows":
            rows = doc["rows"]
            lines.append(' "rows": [')
            for i, r in enumerate(rows):
                lines.append("  " + j({c: r[c] for c in ROW_KEYS}) + ("," if i < len(rows) - 1 else ""))
            lines.append(" ]" + comma)
        elif k == "last_run":
            lines.append(" %s: %s%s" % (j(k), j({c: doc[k][c] for c in LAST_RUN_KEYS}), comma))
        else:
            lines.append(" %s: %s%s" % (j(k), j(doc[k]), comma))
    lines.append("}")
    return "\n".join(lines) + "\n"


def write(doc, path):
    """Write the file atomically (a temp file beside it, then os.replace). Refuses a doc that fails its checks and a path
    that is a link."""
    bad = problems(doc)
    if bad:
        raise ValueError("refusing to write %s: %s" % (path, "; ".join(bad)))
    text = dumps(doc)
    if loads(text) != doc:
        raise ValueError("refusing to write %s: the text does not read back as the same document" % path)
    if os.path.islink(path):
        raise ValueError("refusing to write %s: it is a link" % path)
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".growth_sim-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as h:
            h.write(text.encode("utf-8"))
            h.flush()
            os.fsync(h.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def committed_copy(rel_path):
    """The file at git HEAD, parsed, or None when HEAD has no such file. Raises when git cannot answer. Run from the repo
    root."""
    rel = rel_path.replace(os.sep, "/")
    ls = subprocess.run(["git", "ls-tree", "HEAD", "--", rel], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ls.returncode != 0:
        raise RuntimeError("git ls-tree failed: %s" % ls.stderr.decode("utf-8", "replace").strip()[:200])
    if not ls.stdout.strip():
        return None
    show = subprocess.run(["git", "show", "HEAD:" + rel], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if show.returncode != 0:
        raise RuntimeError("git show failed: %s" % show.stderr.decode("utf-8", "replace").strip()[:200])
    return loads(show.stdout, "HEAD:" + rel)


# ------------------------------------------------------------------------------------------------------------------ CLI --
def _say(line):
    sys.stdout.write(line.encode("ascii", "replace").decode("ascii") + "\n")


def _check(a):
    try:
        if not os.path.lexists(a.file):
            raise ValueError("there is no file %s" % a.file)
        if os.path.islink(a.file):
            raise ValueError("%s is a link" % a.file)
        with open(a.file, "rb") as h:
            raw = h.read()
        doc = loads(raw, a.file)
    except Exception as e:
        _say("PROBLEM cannot read %s: %s" % (a.file, e))
        return 1
    probs = []
    if b"\r" in raw:
        probs.append("the file has CR line ends (LF only)")
    if not raw.endswith(b"\n"):
        probs.append("the file does not end with a newline")
    key = doc.get("key") if isinstance(doc, dict) else None
    if a.key is not None and key != a.key:
        probs.append("key is %r, not %r" % (key, a.key))
    committed, first = None, False
    if a.git_path is not None:
        want = C.SPEC[key]["path"] if key in C.SPEC else None
        if a.git_path.replace("\\", "/") != want:
            probs.append("--git-path %s is not this key's file %s" % (a.git_path, want))
        try:
            committed = committed_copy(a.git_path)
            first = committed is None
        except Exception as e:
            probs.append("cannot read the committed copy %s: %s" % (a.git_path, e))
    elif a.head is not None:
        try:
            committed = read(a.head)
            first = committed is None
        except Exception as e:
            probs.append("cannot read the earlier copy %s: %s" % (a.head, e))
    probs += problems(doc, committed=committed, first=first)
    for x in probs:
        _say("PROBLEM " + x)
    if probs:
        return 1
    today = dt.date.fromisoformat(a.today) if a.today else None
    for w in warnings(doc, today=today):
        _say(("::warning::" if os.environ.get("GITHUB_ACTIONS") == "true" else "WARNING ") + w)
    rows, lr = doc["rows"], doc["last_run"]
    if first:
        what = "first file"
    elif committed is not None:
        what = "%d new" % (len(rows) - len(committed["rows"]))
    else:
        what = "%d added by the last run" % lr["added"]
    _say("OK %s (%s): %d rows %s to %s, last %.2f; %s; history moved %+.3f%%%s"
         % (key, doc["model"], len(rows), rows[0]["date"], rows[-1]["date"], rows[-1]["nav"], what,
            lr["history_moved_pct"], "; note: " + lr["note"] if lr["note"] else ""))
    return 0


def _summary(a):
    """'<keys> to <last day>' for a commit message; keys with the same last day are grouped."""
    by_day = {}
    for f in a.files:
        doc = read(f)
        if doc is None:
            raise SystemExit("no file %s" % f)
        by_day.setdefault(doc["rows"][-1]["date"], []).append(doc["key"])
    order = {k: i for i, k in enumerate(C.KEYS)}
    parts = ["%s to %s" % (" ".join(sorted(ks, key=lambda k: order.get(k, 99))), d)
             for d, ks in sorted(by_day.items(), reverse=True)]
    _say("; ".join(parts))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="The Growth card's model files (growth_sim/1): check one, or name the commit.")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("check", help="check a file before it is committed (exit 0 OK, 1 refused)")
    c.add_argument("file")
    c.add_argument("--git-path", help="the repo path of the committed copy: every row at git HEAD must be kept as it is")
    c.add_argument("--head", help="a file holding the committed copy (instead of --git-path); a missing file = first file")
    c.add_argument("--key", choices=list(C.KEYS), help="the key the file must carry")
    c.add_argument("--today", help="YYYY-MM-DD for the stale warning (default: the day of last_run.utc)")
    s = sub.add_parser("summary", help="print '<keys> to <last day>' for the commit message")
    s.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        if a.git_path is not None and a.head is not None:
            ap.error("give --git-path or --head, not both")
        return _check(a)
    if a.cmd == "summary":
        return _summary(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
