"""Checks on the files the nightly V19 job publishes, the curve writer and the forward log.

Standard library only, so the commit job can run it without installing anything:

    python engine/v19_runtime/book_checks.py data/v19_target_book.json data/v19_curve.json \
        [--log data/v19_forward_log.json] [--max-age-days 6]

Exit 0 = every file passes. Any failure prints every problem found and exits 1.
build_target_book.py runs the same checks before it writes anything.

The forward log (forward_log/1) is add-only: --log compares it with the copy in git HEAD
(`git show HEAD:<path>`; a file absent from HEAD is an empty log) and refuses any change
to a row that is already there.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import subprocess
import sys
from pathlib import Path

BOOK_SCHEMA = "v19_target_book/1"
CURVE_SCHEMA = "model_curve/1"
MODEL = "V19-Cap30-Live"
START_CAPITAL_HKD = 200000
EARLIEST_START = "2015-05-04"
CASH_LIKE_ETFS = ("BIL", "SHY")      # V19's cash ETF and benchmark: not under the single-ETF cap
# The 30% cap is on the TARGET; prices drift the realized weight above it between
# rebalances. The audited path peaked at 0.330 (its pack asserts <= 0.35 on that one path);
# a different, valid path can drift further, so the nightly check keeps main's 0.40 bound.
MAX_REALIZED_SINGLE_ETF = 0.40
MAX_LAG_WEEKDAYS = 3

LOG_SCHEMA = "forward_log/1"
FORWARD_START = "2026-12-16"
LOG_METHOD = ("each night appends the day return that night's full run reports for every new "
              "trading date after the last logged date; a logged row is never changed")
LOG_ROW_KEYS = ("date", "ret", "nav_run", "history_moved_pct", "logged_utc", "run")
MAX_ABS_RET = 0.50


def _iso(s) -> dt.date:
    return dt.date.fromisoformat(str(s))


def weekdays_after(last: dt.date, newest: dt.date) -> int:
    """Number of Mon-Fri days d with last < d <= newest (0 if last >= newest)."""
    n, d = 0, last
    while d < newest:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def last_finished_close(now: dt.datetime) -> str:
    """The last weekday every market had closed by `now` (UTC): engine/forward/scoreboard's
    rule. 21:00 UTC is past the US close in daylight and standard time; 22:00 leaves Yahoo
    an hour. A bar dated after this is a session still trading and is not booked."""
    d = now.date() if now.hour >= 22 else now.date() - dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d.isoformat()


def make_curve(dates, values, *, as_of_bar: str, generated_utc: str, stock_list: str,
               start_capital_hkd: float = START_CAPITAL_HKD) -> dict:
    """model_curve/1 from the simulator's daily equity (one value per valued day)."""
    dates = [str(d)[:10] for d in dates]
    vals = [float(v) for v in values]
    if not dates or len(dates) != len(vals):
        raise ValueError("curve needs one value per date")
    return {
        "schema": CURVE_SCHEMA,
        "model": MODEL,
        "engine": ("V19-Cap30-Live live simulator (Antigravity v19_live_engine, vendored in "
                   "engine/v19_runtime): one IBKR HK account in HKD/USD/JPY, board lots, "
                   "fees, FX costs and settlement, re-run in full from the start each night"),
        "stock_list": stock_list,
        "start_date": dates[0],
        "start_capital_hkd": int(start_capital_hkd) if float(start_capital_hkd).is_integer() else start_capital_hkd,
        "generated_utc": generated_utc,
        "as_of_bar": as_of_bar,
        "series": [[d, round(v, 2)] for d, v in zip(dates, vals)],
    }


def dump_curve(c: dict) -> str:
    """JSON text with one [date, value] point per line (small, readable diffs)."""
    head = {k: v for k, v in c.items() if k != "series"}
    lines = ["{"]
    for k, v in head.items():
        lines.append(f" {json.dumps(k)}: {json.dumps(v)},")
    pts = c.get("series") or []
    lines.append(' "series": [')
    lines += [f"  {json.dumps(p)}{',' if i + 1 < len(pts) else ''}" for i, p in enumerate(pts)]
    lines.append(" ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


def validate_curve(c: dict, book: dict | None = None) -> list:
    bad = []
    if c.get("schema") != CURVE_SCHEMA:
        bad.append(f"curve schema {c.get('schema')!r}")
    if c.get("model") != MODEL:
        bad.append(f"curve model {c.get('model')!r}")
    for k in ("engine", "stock_list", "start_date", "start_capital_hkd", "generated_utc", "as_of_bar", "series"):
        if k not in c:
            bad.append(f"curve missing {k}")
    if bad:
        return bad
    if c["start_capital_hkd"] != START_CAPITAL_HKD:
        bad.append(f"start capital {c['start_capital_hkd']} != {START_CAPITAL_HKD}")
    try:
        dt.datetime.strptime(c["generated_utc"], "%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        bad.append(f"generated_utc {c['generated_utc']!r} is not YYYY-MM-DDTHH:MM:SSZ")
    s = c["series"]
    if not isinstance(s, list) or len(s) < 2:
        return bad + ["series has fewer than 2 points"]
    prev = None
    for i, pt in enumerate(s):
        if not (isinstance(pt, list) and len(pt) == 2):
            bad.append(f"series[{i}] is not [date, value]")
            break
        d, v = pt
        try:
            dd = _iso(d)
        except Exception:
            bad.append(f"series[{i}] date {d!r} is not YYYY-MM-DD")
            break
        if prev is not None and dd <= prev:
            bad.append(f"series dates not strictly ascending at [{i}] {d}")
            break
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
            bad.append(f"series[{i}] value {v!r} is not a positive finite number")
            break
        prev = dd
    if bad:
        return bad
    if c["start_date"] != s[0][0]:
        bad.append(f"start_date {c['start_date']} != first point {s[0][0]}")
    if c["start_date"] < EARLIEST_START:
        bad.append(f"start_date {c['start_date']} before {EARLIEST_START}")
    if c["as_of_bar"] != s[-1][0]:
        bad.append(f"as_of_bar {c['as_of_bar']} != last point {s[-1][0]}")
    if abs(s[0][1] - START_CAPITAL_HKD) > 1.0:
        bad.append(f"first value {s[0][1]} is not the start capital")
    if book is not None:
        if c["generated_utc"] != book.get("generated_utc"):
            bad.append("curve and book come from different builds (generated_utc differs)")
        if c["as_of_bar"] != book.get("as_of_bar"):
            bad.append(f"curve as_of {c['as_of_bar']} != book as_of {book.get('as_of_bar')}")
        if abs(s[-1][1] - float(book.get("sim_nav_hkd", -1))) > 0.05:
            bad.append(f"curve end {s[-1][1]} != book NAV {book.get('sim_nav_hkd')}")
        if "bars" in book and len(s) != book["bars"]:
            bad.append(f"curve has {len(s)} points, book says {book['bars']} bars")
    return bad


def validate_book(b: dict, today: dt.date | None = None, max_age_days: int | None = None) -> list:
    bad = []
    if b.get("schema") != BOOK_SCHEMA:
        return [f"book schema {b.get('schema')!r}"]
    if b.get("advisory_only") is not True:
        bad.append("advisory_only is not true")
    g = b.get("guards") or {}
    if not g.get("max_gross", 9) <= 1.0 + 1e-6:
        bad.append(f"max_gross {g.get('max_gross')}")
    if not g.get("min_cash_ccy", -9) >= -1e-6:
        bad.append(f"min_cash_ccy {g.get('min_cash_ccy')}")
    if g.get("tlt_tbf_overlap_days") != 0:
        bad.append(f"tlt_tbf_overlap_days {g.get('tlt_tbf_overlap_days')}")
    if not g.get("max_non_cash_etf_realized_wt", 9) <= MAX_REALIZED_SINGLE_ETF:
        bad.append(f"max_non_cash_etf_realized_wt {g.get('max_non_cash_etf_realized_wt')} > {MAX_REALIZED_SINGLE_ETF}")

    nav = float(b.get("sim_nav_hkd") or 0)
    if not (math.isfinite(nav) and nav > 0):
        return bad + [f"sim_nav_hkd {b.get('sim_nav_hkd')}"]
    stocks, etfs = b.get("stocks") or [], b.get("etfs") or []
    for s in stocks:
        if not (isinstance(s.get("shares"), int) and s["shares"] > 0):
            bad.append(f"stock {s.get('ticker')} shares {s.get('shares')}")
        if s.get("market") == "JP" and isinstance(s.get("shares"), int) and s["shares"] % 100:
            bad.append(f"stock {s.get('ticker')} JP shares {s['shares']} not a 100-lot")
        if not (s.get("weight_pct", -1) >= 0 and s.get("last", 0) > 0 and s.get("stop", 0) > 0):
            bad.append(f"stock {s.get('ticker')} weight/last/stop not positive")
    for e in etfs:
        if not (isinstance(e.get("shares"), int) and e["shares"] > 0 and e.get("px_usd", 0) > 0):
            bad.append(f"etf {e.get('ticker')} shares/price")
        # each weight must be its own HKD value over NAV (rounding: 0.01pp)
        if abs(100.0 * float(e.get("hkd", 0)) / nav - float(e.get("weight_pct", -99))) > 0.02:
            bad.append(f"etf {e.get('ticker')} weight {e.get('weight_pct')} != hkd/NAV {100*e.get('hkd',0)/nav:.2f}")
        if e.get("ticker") not in CASH_LIKE_ETFS and float(e.get("weight_pct", 0)) > 100 * MAX_REALIZED_SINGLE_ETF:
            bad.append(f"etf {e.get('ticker')} at {e.get('weight_pct')}% over the {100*MAX_REALIZED_SINGLE_ETF:.0f}% cap")
    sp = b.get("split_pct") or {}
    st_sum = round(sum(float(s.get("weight_pct", 0)) for s in stocks), 2)
    et_sum = round(sum(float(e.get("weight_pct", 0)) for e in etfs), 2)
    if abs(sp.get("stocks", -1) - st_sum) > 0.011 or abs(sp.get("etfs", -1) - et_sum) > 0.011:
        bad.append(f"split_pct {sp} does not match the holdings ({st_sum}, {et_sum})")
    # The identity that can fail: NAV = stocks + ETFs + all cash (settled + unsettled).
    cash_pct = 100.0 * float(b.get("cash_hkd_equiv", -1)) / nav
    if abs(st_sum + et_sum + cash_pct - 100.0) > 0.10:
        bad.append(f"holdings {st_sum}% + ETFs {et_sum}% + cash {cash_pct:.2f}% = "
                   f"{st_sum + et_sum + cash_pct:.2f}%, not 100% of NAV")
    if any(float(v) < -1e-6 for v in (b.get("cash_by_ccy") or {}).values()):
        bad.append(f"negative settled cash {b.get('cash_by_ccy')}")

    try:
        as_of = _iso(b.get("as_of_bar"))
    except Exception:
        return bad + [f"as_of_bar {b.get('as_of_bar')!r}"]
    if max_age_days is not None:
        age = ((today or dt.date.today()) - as_of).days
        if age > max_age_days:
            bad.append(f"last bar {as_of} is {age} days old - cache did not refresh")
    etf_in = ((b.get("inputs") or {}).get("real_etfs") or {}).get("files")
    if not etf_in:
        bad.append("inputs.real_etfs.files missing - the ETF/FX price dates are not recorded")
    else:
        for stem, v in etf_in.items():
            lag = weekdays_after(_iso(v["last"]), as_of)
            if lag > MAX_LAG_WEEKDAYS:
                bad.append(f"{stem}.csv ends {v['last']}, {lag} weekdays before the book's {as_of}")
    if "audit_parity" not in b:
        bad.append("audit_parity missing")
    return bad


# ------------------------------------------------------------------ forward log
def empty_log(model: str = MODEL) -> dict:
    return {"schema": LOG_SCHEMA, "model": model, "forward_start": FORWARD_START,
            "method": LOG_METHOD, "rows": []}


def append_forward_log(log, curve: dict, *, logged_utc: str, run: str, model: str = MODEL):
    """Return the log with a row added for every curve date on or after FORWARD_START that is
    later than the last logged date (several if nights were missed), or None when there is
    still nothing to log. Existing rows are copied unchanged.

    ret      = tonight's curve value on the date / its value on the previous curve date - 1
    nav_run  = tonight's curve value on the date
    history_moved_pct = (tonight's value on the last previously logged date / that row's
               nav_run - 1) x 100, the same for every row added tonight; 0.0 for the first rows.
    """
    log = json.loads(json.dumps(log)) if log else empty_log(model)
    rows = log["rows"]
    pts = [(str(d), float(v)) for d, v in curve["series"]]
    val = dict(pts)
    last = rows[-1]["date"] if rows else None
    moved = 0.0
    if rows:
        # tonight's value on the last logged date (or the nearest earlier curve date if the
        # calendar no longer has it)
        prior = [v for d, v in pts if d <= last]
        if prior:
            moved = round((prior[-1] / float(rows[-1]["nav_run"]) - 1.0) * 100.0, 4)
    added = 0
    for i, (d, v) in enumerate(pts):
        if d < log["forward_start"] or (last is not None and d <= last) or i == 0:
            continue
        ret = v / pts[i - 1][1] - 1.0
        if not math.isfinite(ret) or abs(ret) > MAX_ABS_RET:
            raise ValueError(f"forward log: return {ret!r} on {d} is not believable")
        rows.append({"date": d, "ret": round(ret, 10), "nav_run": round(v, 2),
                     "history_moved_pct": moved, "logged_utc": logged_utc, "run": str(run)})
        added += 1
    if not rows:
        return None
    return log


def validate_forward_log(log, head=None, curve: dict | None = None, model: str = MODEL) -> list:
    """Problems with a forward log (empty list = fine). head = the copy in git HEAD (None =
    no log there yet): every head row must still be there, unchanged, in the same place."""
    bad = []
    if log is None:
        if head and head.get("rows"):
            return ["the forward log was deleted"]
        if curve is not None and str(curve.get("as_of_bar")) >= FORWARD_START:
            return [f"no forward log although tonight's curve reaches {curve.get('as_of_bar')}"]
        return []
    for k, want in (("schema", LOG_SCHEMA), ("model", model), ("forward_start", FORWARD_START),
                    ("method", LOG_METHOD)):
        if log.get(k) != want:
            bad.append(f"log {k} {log.get(k)!r} != {want!r}")
    rows = log.get("rows")
    if not isinstance(rows, list):
        return bad + ["log rows is not a list"]
    prev = None
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or tuple(sorted(r)) != tuple(sorted(LOG_ROW_KEYS)):
            bad.append(f"log row {i} keys {sorted(r) if isinstance(r, dict) else r!r}")
            continue
        try:
            d = _iso(r["date"])
        except Exception:
            bad.append(f"log row {i} date {r['date']!r}")
            continue
        if r["date"] < FORWARD_START:
            bad.append(f"log row {i} date {r['date']} before {FORWARD_START}")
        if prev is not None and d <= prev:
            bad.append(f"log dates not ascending/unique at row {i} ({r['date']})")
        prev = d
        for k in ("ret", "nav_run", "history_moved_pct"):
            v = r[k]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                bad.append(f"log row {i} {k} {v!r} is not a finite number")
        if isinstance(r["ret"], (int, float)) and math.isfinite(r["ret"]) and abs(r["ret"]) > MAX_ABS_RET:
            bad.append(f"log row {i} ret {r['ret']} beyond +-{MAX_ABS_RET:.0%}")
        if isinstance(r["nav_run"], (int, float)) and not r["nav_run"] > 0:
            bad.append(f"log row {i} nav_run {r['nav_run']} not positive")
    hrows = (head or {}).get("rows") or []
    if head:
        for k in ("schema", "model", "forward_start", "method"):
            if log.get(k) != head.get(k):
                bad.append(f"log {k} changed from HEAD")
    if len(rows) < len(hrows):
        bad.append(f"log has {len(rows)} rows, HEAD has {len(hrows)} - rows were removed")
    for i, hr in enumerate(hrows[:len(rows)]):
        if rows[i] != hr:
            bad.append(f"log row {i} ({hr.get('date')}) differs from HEAD - logged rows never change")
    if curve is not None and rows:
        as_of = curve.get("as_of_bar")
        if rows[-1]["date"] > str(as_of):
            bad.append(f"log ends {rows[-1]['date']}, after the curve's {as_of}")
        elif str(as_of) >= FORWARD_START and rows[-1]["date"] != as_of:
            bad.append(f"log ends {rows[-1]['date']} but tonight's curve reaches {as_of} - a date was skipped")
    return bad


def git_head_json(path):
    """(inside a git work tree?, the file's JSON in HEAD or None if HEAD has no such file).
    Raises if git answers but the HEAD copy cannot be read."""
    p = Path(path).resolve()
    cwd = p.parent
    while not cwd.exists() and cwd != cwd.parent:
        cwd = cwd.parent
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(cwd),
                           capture_output=True, text=True)
    except OSError:                                        # no git at all
        return False, None
    if r.returncode != 0:
        return False, None
    top = Path(r.stdout.strip()).resolve()
    try:
        rel = p.relative_to(top).as_posix()
    except ValueError:
        return False, None
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=str(top),
                      capture_output=True).returncode != 0:
        return True, None                                  # no commit yet
    if subprocess.run(["git", "cat-file", "-e", f"HEAD:{rel}"], cwd=str(top),
                      capture_output=True).returncode != 0:
        return True, None                                  # not in HEAD = empty log
    out = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=str(top), capture_output=True)
    if out.returncode != 0:
        raise RuntimeError(f"git show HEAD:{rel} failed: {out.stderr.decode(errors='replace')[:200]}")
    return True, json.loads(out.stdout.decode("utf-8"))


def check_log_file(path, curve: dict | None = None, require_git: bool = True) -> list:
    """validate_forward_log for the file at path (absent = no log) against git HEAD."""
    p = Path(path)
    log = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    in_git, head = git_head_json(p)
    if require_git and not in_git:
        return [f"{p} is not inside a git work tree - cannot check the log is add-only"]
    return validate_forward_log(log, head, curve)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("book")
    ap.add_argument("curve")
    ap.add_argument("--max-age-days", type=int, default=None)
    ap.add_argument("--log", default=None, help="forward log to check add-only against git HEAD")
    a = ap.parse_args(argv)
    with open(a.book, encoding="utf-8") as f:
        b = json.load(f)
    with open(a.curve, encoding="utf-8") as f:
        c = json.load(f)
    bad = validate_book(b, max_age_days=a.max_age_days) + validate_curve(c, b)
    nlog = "-"
    if a.log:
        bad += check_log_file(a.log, c)
        nlog = str(len(json.loads(Path(a.log).read_text(encoding="utf-8"))["rows"])) if Path(a.log).exists() else "absent"
    for p in bad:
        print(f"FAIL  {p}")
    if bad:
        return 1
    par = b.get("audit_parity") or {}
    gap = par.get("gap") or {}
    print(f"OK  {b['as_of_bar']}  NAV HK${b['sim_nav_hkd']:,.0f}  {len(b['stocks'])} stocks + "
          f"{len(b['etfs'])} ETFs  curve {len(c['series'])} pts {c['start_date']}..{c['as_of_bar']}  "
          f"audit gap {gap.get('end_pct', '?')}% / {gap.get('trades_n', '?')} trades  forward log rows {nlog}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
