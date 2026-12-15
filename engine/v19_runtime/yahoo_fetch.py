"""Yahoo daily-bar downloads for the V19 caches, done the way Antigravity built its cache.

Antigravity's price_cache.pkl came from engine/data_fetch.py (fetch_all) and was then
pickled by its scratch audit_baseline.load_all_data(). This module repeats that recipe
so a CI rebuild is as close as it can be:

  - start   2015-05-02. data_fetch starts at today - int(365.25 * 11.2) days; the cache
            was fetched on 2026-07-13, which gives 2015-05-02 (BTC-USD's first bar in the
            cache is 2015-05-02; every equity starts on its first session after it).
  - request yf.download(..., auto_adjust=True, keepna=True, group_by="ticker",
            threads=True), batches of at most 80 that never mix trading calendars
            (data_fetch._download_chunks), then a one-ticker fallback for misses.
  - clean   OHLCV only, drop rows with no Close, drop Close <= 0 (data_fetch._clean),
            keep a ticker only with more than 260 rows (fetch_all), drop duplicate dates
            keeping the last, sort (audit_baseline.load_all_data).
  - skipped data_fetch._fill_last_close, which patches an empty NEWEST bar from the live
            quote endpoint. The build runs at 02:00 UTC, hours after the US close it books;
            a same-day Asian bar is past the book's calendar and is re-fetched next night.

Throttling: a pause between requests, and an exponential back-off whenever yfinance logs a
rate-limit (HTTP 429) message. Nothing here needs credentials.
"""
from __future__ import annotations

import logging
import time

START = "2015-05-02"      # see module docstring
MIN_ROWS = 260            # data_fetch.fetch_all keeps len(df) > 260
CHUNK = 80                # data_fetch.fetch_all CHUNK
OHLCV = ["Open", "High", "Low", "Close", "Volume"]

# Euronext's harmonised calendar (data_fetch._SHARED_CALENDAR)
_SHARED_CALENDAR = {"PA": "EURONEXT", "AS": "EURONEXT", "BR": "EURONEXT", "LS": "EURONEXT"}


class _RateLimitWatch(logging.Handler):
    """Counts yfinance log lines that report throttling (it logs per-ticker errors
    instead of raising them from yf.download)."""

    KEYS = ("rate limit", "too many requests", "429", "yfratelimiterror")

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.hits = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage().lower()
        except Exception:
            return
        if any(k in msg for k in self.KEYS):
            self.hits += 1


_WATCH = _RateLimitWatch()
logging.getLogger("yfinance").addHandler(_WATCH)


def calendar_group(ticker: str) -> str:
    """data_fetch._calendar_group, verbatim logic."""
    t = ticker.upper()
    if t.startswith("^") or t.endswith("=F"):
        return t
    if t.endswith("-USD"):
        return "CRYPTO"
    if t.endswith("=X"):
        return "FX"
    if "." in t:
        suffix = t.rsplit(".", 1)[1]
        return _SHARED_CALENDAR.get(suffix, suffix)
    return "US"


def download_chunks(tickers: list[str], size: int = CHUNK) -> list[list[str]]:
    """data_fetch._download_chunks: even batches of at most `size`, one calendar each."""
    groups: dict[str, list[str]] = {}
    for t in tickers:
        groups.setdefault(calendar_group(t), []).append(t)
    out = []
    for g in groups.values():
        k = -(-len(g) // size)
        base, extra = divmod(len(g), k)
        i = 0
        for j in range(k):
            n = base + (1 if j < extra else 0)
            out.append(g[i:i + n])
            i += n
    return out


def clean(df, min_rows: int = MIN_ROWS):
    """data_fetch._clean + audit_baseline.load_all_data, minus the live-quote fill."""
    import pandas as pd

    if df is None or len(df) == 0:
        return None
    if not all(c in df.columns for c in OHLCV):
        return None
    df = df[OHLCV].copy()
    df.index = pd.to_datetime(df.index)
    if getattr(df.index, "tz", None) is not None:
        df.index = df.index.tz_localize(None)
    df = df.dropna(subset=["Close"])
    df = df[df["Close"] > 0]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.index.name = "Date"
    return df if len(df) > min_rows else None


def _yf_download(tickers, start: str, end: str | None, *, keepna: bool, attempts: int, pause: float):
    """One yf.download call with back-off on rate limiting. Returns the raw frame or None."""
    import yfinance as yf

    wait = max(pause, 1.0) * 4
    for k in range(attempts):
        before = _WATCH.hits
        try:
            raw = yf.download(tickers, start=start, end=end, interval="1d", auto_adjust=True,
                              group_by="ticker", progress=False, threads=True, keepna=keepna)
        except Exception as e:  # network trouble, or a raised rate-limit error
            print(f"[yahoo] request failed ({type(e).__name__}: {e}); retry in {wait:.0f}s", flush=True)
            raw = None
        throttled = _WATCH.hits > before
        if raw is not None and not raw.empty and not throttled:
            return raw
        if k + 1 < attempts:
            why = "rate-limited" if throttled else "empty answer"
            print(f"[yahoo] {why} on {len(tickers) if isinstance(tickers, list) else 1} "
                  f"ticker(s); back-off {wait:.0f}s", flush=True)
            time.sleep(wait)
            wait = min(wait * 2, 300)
        elif raw is not None and not raw.empty:
            return raw          # last try: keep what came back, the caller checks each name
    return None


def _split(raw, tickers: list[str]) -> dict:
    import pandas as pd

    out = {}
    if raw is None or raw.empty:
        return out
    multi = isinstance(raw.columns, pd.MultiIndex)
    for t in tickers:
        if multi:
            if t not in raw.columns.get_level_values(0):
                continue
            out[t] = raw[t].copy()
        elif len(tickers) == 1:
            out[t] = raw.copy()
    return out


def fetch_history(tickers: list[str], start: str = START, end: str | None = None,
                  min_rows: int = MIN_ROWS, pause: float = 1.5, attempts: int = 4,
                  log_every: int = 1) -> tuple[dict, list[str]]:
    """Full daily history for each ticker, cleaned as Antigravity cleaned it.
    Returns ({ticker: DataFrame}, [tickers that failed])."""
    data: dict = {}
    t0 = time.time()
    chunks = download_chunks(list(tickers))
    done = 0
    for n, chunk in enumerate(chunks):
        raw = _yf_download(chunk, start, end, keepna=True, attempts=attempts, pause=pause)
        for t, sub in _split(raw, chunk).items():
            df = clean(sub, min_rows)
            if df is not None:
                data[t] = df
        done += len(chunk)
        if log_every and (n % log_every == 0 or n == len(chunks) - 1):
            print(f"[yahoo] {done:>4}/{len(tickers)} requested, {len(data)} kept, "
                  f"{time.time() - t0:.0f}s", flush=True)
        time.sleep(pause)
    # one-ticker fallback for the misses (data_fetch.fetch_one)
    for t in [x for x in tickers if x not in data]:
        raw = _yf_download([t], start, end, keepna=True, attempts=attempts, pause=pause)
        df = clean(_split(raw, [t]).get(t), min_rows)
        if df is not None:
            data[t] = df
        time.sleep(pause)
    missing = sorted(set(tickers) - set(data))
    return data, missing


def fetch_recent(tickers: list[str], start: str, end: str | None = None,
                 batch: int = 80, pause: float = 1.5, attempts: int = 4) -> dict:
    """Recent bars for an incremental refresh: {ticker: OHLCV frame with a Close on every row}.
    Same request as Antigravity's update_live_cache (batches of 80 in ticker order)."""
    import pandas as pd

    out: dict = {}
    tickers = list(tickers)
    for i in range(0, len(tickers), batch):
        chunk = tickers[i:i + batch]
        raw = _yf_download(chunk, start, end, keepna=False, attempts=attempts, pause=pause)
        for t, sub in _split(raw, chunk).items():
            cols = [c for c in OHLCV if c in sub.columns]
            sub = sub[cols].copy()
            sub.index = pd.to_datetime(sub.index)
            if getattr(sub.index, "tz", None) is not None:
                sub.index = sub.index.tz_localize(None)
            sub = sub.dropna(subset=["Close"])
            if not sub.empty:
                out[t] = sub
        time.sleep(pause)
    return out
