"""The two caches the shadow curve keeps between nights: as-traded bars from Yahoo and SEC EPS facts.

In CI the cache folder lives in actions/cache; locally it is any folder (--cache-dir). Nothing here is committed. A cold build
(empty folder, or --cold) fetches everything again and gives the same bars; a warm night fetches only a short overlap.

BARS   <cache>/bars/<name>.csv.gz      one file per ticker, the forward store's columns (date, open, high, low, close, div, split,
                                       adj), prices AS TRADED with dividends, splits and Yahoo's back-adjustment steps as events,
                                       written to 10 significant digits, only bars up to the last settled close.
SEC    <cache>/sec/<name>_<concept>.json.gz   SEC's companyconcept answer as sent ({} for a 404), with the time it was fetched.
STATE  <cache>/state.json              what the last run did (fetch start, last close).

Why the overlap works: Yahoo's chart API returns prices split-adjusted to today, and data_store.to_actual turns them back into
traded prices with the splits inside the window. Any window that ends today therefore gives traded prices, so bars fetched months
apart join with no false jump (the forward store relies on the same fact). The first bar of a window has no back-adjustment step
(there is no bar before it to compare with), so the stored copy of that bar is kept.

The fetching and merging are the forward scoreboard's own (engine/forward/data_store.py: yahoo_bars, to_actual, merge); this file
adds a request throttle, a longer back-off on HTTP 429, per-name start dates and the files. Read only from engine/forward.
"""
import datetime as dt
import gzip
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from forward import data_store as DS
from forward import model_d3e1_frozen as MD

FETCH_FROM = "2014-01-02"     # 16 months before 2015-05-04: more than the 260 bars every rule needs, in every market
OVERLAP_DAYS = 35             # each night re-reads the last 35 days: late dividends, late splits, revised last bars
STATE_VERSION = 1
FILE_COLS = ["open", "high", "low", "close", "div", "split", "adj"]
SEC_MAX_AGE_DAYS = 30         # facts older than this (plus a per-name spread of 0-9 days) are fetched again
SEC_SPACING_S = 0.15          # as data_store.sec_facts: under SEC's 10 requests a second


def safe_name(t):
    return re.sub(r"[^A-Za-z0-9_-]", "_", t)


def _atomic(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(body)
    os.replace(tmp, path)


# ------------------------------------------------------------------ bars
def bars_path(cache_dir, t):
    return Path(cache_dir) / "bars" / (safe_name(t) + ".csv.gz")


def encode_bars(b):
    df = pd.DataFrame({"date": b.index.strftime("%Y-%m-%d"), "open": b["Open"].to_numpy(), "high": b["High"].to_numpy(),
                       "low": b["Low"].to_numpy(), "close": b["Close"].to_numpy(), "div": b["Dividends"].to_numpy(),
                       "split": b["Splits"].to_numpy(), "adj": b["AdjStep"].to_numpy()})
    text = df.to_csv(index=False, float_format="%.10g", lineterminator="\n")
    return gzip.compress(text.encode("ascii"), compresslevel=6, mtime=0)


def decode_bars(body):
    df = pd.read_csv(io.BytesIO(gzip.decompress(body)), dtype={c: float for c in FILE_COLS}, keep_default_na=False,
                     na_values={c: [""] for c in FILE_COLS})
    idx = pd.DatetimeIndex(pd.to_datetime(df["date"], format="%Y-%m-%d")).as_unit("ns")
    out = pd.DataFrame({"Open": df["open"].to_numpy(), "High": df["high"].to_numpy(), "Low": df["low"].to_numpy(),
                        "Close": df["close"].to_numpy(), "Dividends": df["div"].fillna(0.0).to_numpy(),
                        "Splits": df["split"].fillna(0.0).to_numpy(), "AdjStep": df["adj"].fillna(1.0).to_numpy()}, index=idx)
    return out[DS.COLS]


def load_bars(cache_dir, tickers):
    out = {}
    for t in tickers:
        p = bars_path(cache_dir, t)
        if p.exists():
            b = decode_bars(p.read_bytes())
            if len(b):
                out[t] = b
    return out


def read_state(cache_dir):
    p = Path(cache_dir) / "state.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_state(cache_dir, state):
    _atomic(Path(cache_dir) / "state.json", json.dumps(state, indent=1, sort_keys=True).encode("utf-8"))


class Throttle:
    """At most one request start every min_interval seconds across all threads, and a shared pause after an HTTP 429."""

    def __init__(self, min_interval):
        self.min_interval = float(min_interval)
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.cool_until = 0.0
        self.n429 = 0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next_at, self.cool_until)
            self.next_at = at + self.min_interval
        if at > now:
            time.sleep(at - now)

    def cool(self, seconds):
        with self.lock:
            self.n429 += 1
            self.cool_until = max(self.cool_until, time.monotonic() + seconds)


def polite(bars_fn, throttle, backoff=(20, 60, 120)):
    """bars_fn behind the throttle; a FetchFailed that says HTTP 429 pauses every thread and is tried again, longer each time."""

    def fn(t, from_day, now):
        for k in range(len(backoff) + 1):
            throttle.wait()
            try:
                return bars_fn(t, from_day, now)
            except DS.FetchFailed as e:
                if "429" not in str(e) or k == len(backoff):
                    raise
                throttle.cool(backoff[k])
        raise AssertionError("unreachable")
    return fn


def fetch(tickers, from_of, now, bars_fn, workers):
    """({ticker: fresh bars}, {ticker: why none}), as data_store.fetch_all but with each name's own start day."""

    def one(t):
        try:
            return t, bars_fn(t, from_of[t], now), None
        except DS.FetchFailed as e:
            return t, None, "fetch failed: %s" % e

    fresh, why = {}, {}
    with ThreadPoolExecutor(max(1, int(workers))) as ex:
        for t, b, err in ex.map(one, tickers):
            if b is not None and len(b):
                fresh[t] = b
            else:
                why[t] = err or "no longer on Yahoo"
    return fresh, why


def refresh_bars(cache_dir, wanted, end, now, bars_fn=DS.yahoo_bars, cold=False, offline=False, workers=4, min_interval=0.25,
                 log=print):
    """Bring the cache up to the close of `end` and return (bars, info). The bars returned are read back from the cache files,
    so a warm night and a cold build run on numbers written the same way."""
    cache_dir = Path(cache_dir)
    state = read_state(cache_dir)
    if state.get("fetch_from") not in (None, FETCH_FROM) or state.get("version") not in (None, STATE_VERSION):
        cold = True
    stored = load_bars(cache_dir, wanted)
    info = {"cache_names_before": len(stored), "cold": bool(cold or not stored), "offline": bool(offline), "fetched": 0, "http_429": 0,
            "download_failures": {}, "gone_from_yahoo": [], "carried": {}, "missing": []}
    if offline:
        bars, carried, missing = DS.merge({}, stored, wanted, {}, end)
        info.update(carried={}, missing=missing)
        return bars, info

    from_of = {}
    for t in wanted:
        s = stored.get(t)
        from_of[t] = FETCH_FROM if (cold or s is None) else (s.index[-1] - pd.Timedelta(days=OVERLAP_DAYS)).date().isoformat()
    throttle = Throttle(min_interval)
    t0 = time.time()
    fresh, why = fetch(wanted, from_of, now, polite(bars_fn, throttle), workers)
    info["fetch_seconds"] = round(time.time() - t0, 1)
    info["fetched"] = len(fresh)
    info["http_429"] = throttle.n429
    info["download_failures"] = {t: w for t, w in why.items() if w.startswith("fetch failed")}
    info["gone_from_yahoo"] = sorted(t for t, w in why.items() if not w.startswith("fetch failed"))

    base = {}
    for t in wanted:
        f, s = fresh.get(t), stored.get(t)
        # a cold build keeps the store only where Yahoo has lost history: no bars at all, or bars that now start later
        keep = s is not None and (not cold or f is None or f.index[0] > s.index[0] + pd.Timedelta(days=OVERLAP_DAYS))
        if keep:
            base[t] = s
        if f is not None and keep and f.index[0] in s.index:
            f = f.iloc[1:]                      # no back-adjustment step on a window's first bar: the stored one is right
            if not len(f):
                fresh.pop(t)
                why.setdefault(t, "no bars after the overlap")
                continue
            fresh[t] = f
    bars, carried, missing = DS.merge(fresh, base, wanted, why, end)
    info["carried"], info["missing"] = carried, missing

    written = 0
    for t, b in bars.items():
        body = encode_bars(b)
        p = bars_path(cache_dir, t)
        if not p.exists() or p.read_bytes() != body:
            _atomic(p, body)
            written += 1
    info["files_written"] = written
    write_state(cache_dir, {"version": STATE_VERSION, "fetch_from": FETCH_FROM, "last_end": str(end),
                            "last_run_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "names": len(bars)})
    back = load_bars(cache_dir, list(bars))
    return {t: back[t] for t in bars if t in back}, info


def cache_bytes(cache_dir):
    return sum(p.stat().st_size for p in Path(cache_dir).rglob("*") if p.is_file())


# ------------------------------------------------------------------ SEC facts
def sec_path(cache_dir, t, concept):
    return Path(cache_dir) / "sec" / ("%s_%s.json.gz" % (safe_name(t), concept))


def sec_request(cik, concept, agent):
    """SEC's answer for one concept: the JSON, {} for a 404 (no such facts); FetchFailed when SEC could not be asked.
    The same request, spacing and retries as data_store.sec_facts."""
    last = None
    for k in range(3):
        try:
            time.sleep(SEC_SPACING_S)
            req = urllib.request.Request(DS.SEC_URL.format(int(cik), concept), headers={"User-Agent": agent, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as h:
                return json.loads(h.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            last = "HTTP %d" % e.code
        except Exception as e:
            last = repr(e)[:100]
        time.sleep(1.0 * (k + 1))
    raise DS.FetchFailed(last)


class SecFacts:
    """facts_for(ticker) for rules.e1_verdicts, with a cache.

    It gives the same frame data_store.sec_facts would: diluted EPS, or basic when diluted has too few rows; None when the name has
    no CIK or no usable facts (unscored: the dip is kept, as in the bot). E1 reads only filings dated on or before each signal day,
    so a copy fetched after a day holds every filing that day can see. A copy is fetched again when it is not newer than the name's
    latest E card, or older than SEC_MAX_AGE_DAYS plus a fixed per-name spread. If SEC cannot be asked and a copy exists, the copy
    is used and the name is listed under stale_fallback; with no copy, FetchFailed is raised and E1 counts the name as failed."""

    def __init__(self, cache_dir, cik, agent, now, latest_card=None, request=sec_request, max_age_days=SEC_MAX_AGE_DAYS):
        self.cache_dir, self.cik, self.agent, self.now = Path(cache_dir), cik, agent, now
        self.latest_card = latest_card or {}
        self.request, self.max_age_days = request, max_age_days
        self.stats = {"requests": 0, "cache_hits": 0, "stale_fallback": [], "no_cik": 0}

    def _due(self, t, fetched_utc):
        day = fetched_utc[:10]
        card = self.latest_card.get(t)
        if card is not None and day <= card:
            return True
        age = (self.now.date() - dt.date.fromisoformat(day)).days
        return age > self.max_age_days + zlib.crc32(t.encode()) % 10

    def _body(self, t, concept, cik):
        p = sec_path(self.cache_dir, t, concept)
        held = None
        if p.exists():
            try:
                held = json.loads(gzip.decompress(p.read_bytes()))
            except Exception:
                held = None
        if held is not None and not self._due(t, held["fetched_utc"]):
            self.stats["cache_hits"] += 1
            return held["body"]
        try:
            if not self.agent:
                raise DS.FetchFailed("no SEC_USER_AGENT: SEC is not asked")
            self.stats["requests"] += 1
            body = self.request(cik, concept, self.agent)
        except DS.FetchFailed:
            if held is None:
                raise
            if t not in self.stats["stale_fallback"]:
                self.stats["stale_fallback"].append(t)
            return held["body"]
        rec = {"ticker": t, "concept": concept, "fetched_utc": self.now.strftime("%Y-%m-%dT%H:%M:%SZ"), "body": body}
        _atomic(p, gzip.compress(json.dumps(rec, separators=(",", ":")).encode("utf-8"), compresslevel=6, mtime=0))
        return body

    def __call__(self, t):
        c = self.cik.get(t)
        if c is None:
            self.stats["no_cik"] += 1
            return None
        for concept in MD.CONCEPTS:
            df = MD.facts_from_json(self._body(t, concept, c))
            if df is not None:
                return df
        return None
