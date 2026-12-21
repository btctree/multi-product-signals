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


# ------------------------------------------------------------------ US close freshness
# Owner, 16 Dec 2026: a refresh that does not reach the last US close must fail, not publish.
# That night the 13:02 UTC run counted 987/987 tickers "updated" (update_live_cache counts a
# ticker whose fetch overlapped the cache) while SPY's newest bar stayed at 14 Dec, and the
# job went green with a 14 Dec book although the 15 Dec close had settled.
MIN_US_AT_CLOSE = 0.95           # share of the US stocks Yahoo answered for that must have the close's bar
US_CLOSE_ETF_STEMS = ("TBF", "USDU", "PDBC", "BIL")   # the real ETF CSVs priced on the US close
# V19's other ETFs, priced from the Yahoo cache (ALL_ETFS_V19 minus the four CSVs above).
# market_of() classes them "ETF"/"BOND", so the US-stock share never counted them: each must
# reach the close on its own (Antigravity patch 04, 17 Dec 2026).
CACHE_US_ETFS = ("GLD", "SLV", "TLT", "QQQ", "SMH", "XLK", "SHY")
_NYSE = {}


def _nyse():
    """engine/nyse_holidays.py, loaded once by path (standard library only). The data checks'
    holiday table - not the bot's trading clock."""
    if "m" not in _NYSE:
        import importlib.util
        path = Path(__file__).resolve().parent.parent / "nyse_holidays.py"
        spec = importlib.util.spec_from_file_location("_mps_nyse_holidays", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _NYSE["m"] = mod
    return _NYSE["m"]


def settled_us_close(now: dt.datetime) -> str:
    """The US close tonight's prices must reach: last_finished_close(now), stepped back over
    NYSE full closures (engine/nyse_holidays.py). On a US holiday it is the session before,
    so a holiday never fails the check."""
    return _nyse().session_on_or_before(_iso(last_finished_close(now))).isoformat()


def us_close_problems(required: str, spy_last, us_last: dict, cache_etf_last: dict | None = None) -> list:
    """Why the refreshed prices do not reach the US close `required` (empty list = they do).
    spy_last: SPY's newest bar date ('YYYY-MM-DD' or None); us_last: {US stock: its newest
    bar date} for every US stock Yahoo answered for tonight; cache_etf_last: {ETF: its newest
    bar date or None} for the CACHE_US_ETFS. All must reach the close: SPY, at least
    MIN_US_AT_CLOSE of those stocks (a name or two can stop trading; most cannot), and EACH
    of the seven cache-priced ETFs - one absent from the dict, or None, is reported as
    "missing". A name Yahoo did not answer for (delisted or bought out in the frozen list) is
    not in us_last: the refresh's coverage rule counts it (review M1, 16 Dec 2026).
    cache_etf_last=None skips the ETF part; update_live_cache.us_close_check always passes
    the dict, so the nightly refresh never skips it."""
    bad = []
    if not spy_last or str(spy_last)[:10] < required:
        bad.append(f"SPY's newest bar is {spy_last or 'missing'}, older than the last settled US "
                   f"close {required} - Yahoo has not published that close yet")
    if not us_last:
        bad.append("no US stocks came back from Yahoo")
    else:
        n = sum(1 for d in us_last.values() if d and str(d)[:10] >= required)
        if n < MIN_US_AT_CLOSE * len(us_last):
            bad.append(f"only {n} of the {len(us_last)} US stocks Yahoo answered for "
                       f"({n / len(us_last):.1%}) have a bar for the {required} close "
                       f"(need {MIN_US_AT_CLOSE:.0%})")
    if cache_etf_last is not None:
        for sym in CACHE_US_ETFS:
            d = str(cache_etf_last.get(sym) or "")[:10]
            if d < required:
                bad.append(f"cache-priced V19 ETF {sym} ends {d or 'missing'}, before US close {required}")
    return bad


def us_etf_close_problems(required: str, files: dict) -> list:
    """The real ETF CSVs priced on the US close (US_CLOSE_ETF_STEMS) must reach `required`.
    files: {stem: {"last": 'YYYY-MM-DD', ...}} as real_etfs.refresh reports them."""
    bad = []
    for stem in US_CLOSE_ETF_STEMS:
        last = str((files.get(stem) or {}).get("last") or "")
        if last[:10] < required:
            bad.append(f"{stem}.csv ends {last or 'nowhere'}, before the last settled US close {required}")
    return bad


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
    return bad + validate_next_open(b) + validate_own_facts(b)


def validate_own_facts(b: dict) -> list:
    """The facts the live bot trades from: the bot's own check (execution/v19_own.py, standard
    library only), and that they belong to this book's close and bar."""
    ex = str(Path(__file__).resolve().parent.parent.parent / "execution")
    if ex not in sys.path:
        sys.path.append(ex)
    import v19_own
    f = b.get("own_facts")
    bad = v19_own.facts_problem(f)
    if bad:
        return [bad]
    out = []
    if f["close"] != b.get("as_of_bar"):
        out.append(f"own_facts are for {f['close']}, the book for {b.get('as_of_bar')}")
    if f["bar"] != b.get("bars"):
        out.append(f"own_facts plan bar {f['bar']}, but the book has {b.get('bars')} bars")
    # No check that every stock of the 2015 model has prices here: those are the shadow's
    # holdings, not the account's, and one with no bar for 8 sessions (bought out, halted)
    # would stop every build for good (review 21 Dec 2026). The bot leaves a holding of its
    # own that the facts do not price to its stored cut-loss, with a daily alert.
    return out


def dump_book(b: dict) -> str:
    """The book as it is written: readable, with own_facts on one line (hundreds of prices)."""
    f = b.get("own_facts")
    if f is None:
        return json.dumps(b, indent=1) + "\n"
    mark = "@own_facts@"
    text = json.dumps(dict(b, own_facts=mark), indent=1)
    if text.count(json.dumps(mark)) != 1:
        raise ValueError("the book already contains the own_facts marker")
    return text.replace(json.dumps(mark), json.dumps(f, separators=(",", ":"))) + "\n"


NEXT_ACTIONS = ("BUY", "SELL", "TRIM", "ADD")
TARGET_KEYS = ("ticker", "market", "kind", "weight_pct", "stop", "last", "ccy")
MKT_CCY = {"US": "USD", "JP": "JPY", "HK": "HKD"}


def validate_next_open(b: dict) -> list:
    """The step-2 fields (schema still v19_target_book/1): decided_on_close, next_open,
    target_after_next_open, target_cash_pct, next_open_projection. Every book the job
    publishes must carry them - the bot plans from target_after_next_open."""
    bad = []
    if b.get("decided_on_close") != b.get("as_of_bar"):
        bad.append(f"decided_on_close {b.get('decided_on_close')!r} != as_of_bar {b.get('as_of_bar')!r}")
    rows = b.get("target_after_next_open")
    if not isinstance(rows, list):
        return bad + ["target_after_next_open missing or not a list"]
    tot = 0.0
    seen = set()
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or any(k not in r for k in TARGET_KEYS):
            bad.append(f"target row {i} lacks one of {TARGET_KEYS}")
            continue
        tk, kind, mkt = r["ticker"], r["kind"], r["market"]
        if (tk, kind) in seen:
            bad.append(f"target {tk} ({kind}) listed twice")
        seen.add((tk, kind))
        w = r["weight_pct"]
        if not isinstance(w, (int, float)) or isinstance(w, bool) or not math.isfinite(w) or w < 0:
            bad.append(f"target {tk} weight {w!r}")
            continue
        tot += w
        if kind not in ("stock", "etf"):
            bad.append(f"target {tk} kind {kind!r}")
        if MKT_CCY.get(mkt) != r["ccy"]:
            bad.append(f"target {tk} market {mkt!r} with ccy {r['ccy']!r}")
        if not (isinstance(r["last"], (int, float)) and r["last"] > 0):
            bad.append(f"target {tk} last {r['last']!r}")
        if kind == "stock" and not (isinstance(r["stop"], (int, float)) and r["stop"] > 0):
            bad.append(f"target {tk} stop {r['stop']!r}")
        if kind == "etf" and r["stop"] is not None:
            bad.append(f"target ETF {tk} has a stop")
        sh = r.get("shares")
        if sh is not None and not (isinstance(sh, int) and sh > 0):
            bad.append(f"target {tk} shares {sh!r}")
        if mkt == "JP" and isinstance(sh, int) and sh % 100:
            bad.append(f"target {tk} JP shares {sh} not a 100-lot")
        if kind == "etf" and tk not in CASH_LIKE_ETFS and w > 100 * MAX_REALIZED_SINGLE_ETF:
            bad.append(f"target ETF {tk} at {w}% over the {100*MAX_REALIZED_SINGLE_ETF:.0f}% cap")
    cash = b.get("target_cash_pct")
    if not isinstance(cash, (int, float)) or isinstance(cash, bool) or not math.isfinite(cash):
        bad.append(f"target_cash_pct {cash!r}")
    else:
        if abs(tot + cash - 100.0) > 0.02:
            bad.append(f"target weights {tot:.4f}% + cash {cash:.4f}% != 100%")
        if cash < -0.05:
            bad.append(f"target_cash_pct {cash} below zero - over 1.0x gross")
    acts = b.get("next_open")
    if not isinstance(acts, list):
        return bad + ["next_open missing or not a list"]
    close_sh = {(s.get("ticker"), "stock"): s.get("shares") for s in b.get("stocks") or []}
    close_sh.update({(e.get("ticker"), "etf"): e.get("shares") for e in b.get("etfs") or []})
    after_sh = {(r.get("ticker"), r.get("kind")): r.get("shares") for r in rows if isinstance(r, dict)}
    for a in acts:
        if not isinstance(a, dict) or a.get("action") not in NEXT_ACTIONS or not a.get("ticker") \
                or not isinstance(a.get("reason"), str):
            bad.append(f"next_open item {str(a)[:80]}")
            continue
        key = (a["ticker"], a.get("kind") or "stock")
        was, now = close_sh.get(key), after_sh.get(key)
        ok = {"SELL": was is not None and now is None, "BUY": was is None and now is not None,
              "TRIM": was is not None and now is not None and now < was,
              "ADD": was is not None and now is not None and now > was}[a["action"]]
        if not ok:
            bad.append(f"next_open {a['action']} {a['ticker']}: held {was} at the close, {now} after the open")
    pr = b.get("next_open_projection") or {}
    if pr.get("history_identical") is not True:
        bad.append("next_open_projection.history_identical is not true")
    if not str(pr.get("next_bar") or "") > str(b.get("as_of_bar") or ""):
        bad.append(f"next_open_projection.next_bar {pr.get('next_bar')!r} is not after the close")
    return bad


def close_status(committed, new) -> tuple:
    """One book per close (the bot may already have traded a published book).
    ("new", why)    new may be published: nothing committed, or it is for a later close;
    ("booked", why) a book for the same close is already committed - keep that one;
    ("older", why)  new is for an earlier close than the committed book."""
    if not committed:
        return "new", "no book committed yet"
    a, b = str(committed.get("as_of_bar") or ""), str((new or {}).get("as_of_bar") or "")
    if b > a:
        return "new", f"book for the {b} close (the committed one is for {a})"
    if b == a and not is_tradeable_format(committed):
        return "new", (f"the committed {a} book is in the old format (no target_after_next_open); "
                       f"the bot cannot trade it, so it may be replaced")
    if b == a:
        return "booked", (f"a book for the {b} close is already committed (generated "
                          f"{committed.get('generated_utc')}); one book per close - not replacing it")
    return "older", f"this book is for {b}, older than the committed {a}; not replacing it"


def is_tradeable_format(book) -> bool:
    """A book the bot can plan from (step 2 on). The one-book-per-close rule protects only
    these: an older-format book (no target_after_next_open) was never tradeable."""
    return isinstance(book, dict) and isinstance(book.get("target_after_next_open"), list)


def gate(committed, now: dt.datetime) -> tuple:
    """("skip", why) when the committed book already covers the last settled close, else
    ("build", why). The workflow's first step: the 02:00 backup run builds only when the
    22:40 post-close run did not book that close. An old-format book does not count."""
    want = last_finished_close(now)
    have = str((committed or {}).get("as_of_bar") or "")
    if have >= want and is_tradeable_format(committed):
        return "skip", f"the {want} close already has its book (as of {have})"
    if have >= want:
        return "build", f"the committed {have} book is in the old format (no target_after_next_open)"
    return "build", f"last settled close {want}, newest committed book {have or 'none'}"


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


def _load_or_none(path):
    p = Path(path)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    import argparse
    argv = list(sys.argv[1:] if argv is None else argv)
    # The workflow's one-book-per-close steps. Each prints its verdict word first and exits 0.
    #   --gate BOOK                 "skip" or "build" (is the last settled close booked?)
    #   --close-status OLD NEW      "new", "booked" or "older" (may NEW replace OLD?)
    if argv[:1] == ["--gate"] and len(argv) == 2:
        word, why = gate(_load_or_none(argv[1]), dt.datetime.now(dt.timezone.utc))
        print(f"{word} {why}")
        return 0
    if argv[:1] == ["--close-status"] and len(argv) == 3:
        word, why = close_status(_load_or_none(argv[1]), _load_or_none(argv[2]))
        print(f"{word} {why}")
        return 0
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
