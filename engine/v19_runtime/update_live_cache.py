"""Incremental Live Market Data & FRED Updater for the Multi-Product Dashboard.

Pulls ONLY the missing bars since the last cached date across all 990 tickers
(US/JP/HK/EU stocks, macro indices, FX pairs, Commodity/Sector/Bond ETFs, BTC/ETH)
plus official FRED macro CSVs, then rebuilds `price_cache.pkl` and `aligned_panel.pkl`
dynamically up to the latest real market close.

Vendored from Antigravity's engine/update_live_cache.py. `ccy_of` and
`rebuild_aligned_panel` (the panel the model reads) are unchanged. What changed, and why:

  - The import of v19_paths came before `import pathlib` (NameError on line 1, so the
    file could not run at all). Fixed.
  - Fails closed. The refresh aborts WITHOUT writing either pickle when fewer than
    MIN_COVERAGE of the cached tickers come back, when any REQUIRED_SYMBOLS ticker (the
    indices/ETFs/FX the model reads by name) does not, or when FRED's CPIAUCSL (the only
    FRED series V19 uses, via M16_FRED_CPI_Hot) is missing a monthly print the model
    would already be reading (see fred_problems). The original kept going and published
    on whatever it had, gave FRED 4 seconds, and accepted an HTML block page as a CSV.
  - CPI fallback. FRED first; if it fails, the same series from the BLS public API
    (CUSR0000SA0, no key), accepted only when it matches the cached FRED file on every
    overlapping month, and stored in FRED's own CSV format. The five other FRED series
    feed indicators V19 never reads; when one cannot be fetched and none is cached, an
    empty placeholder (header only) lets build_macro_indicators run.
  - Split/dividend steps. Yahoo's adjusted prices are re-based after every dividend or
    split, so gluing tonight's fresh bars onto older cached rows leaves a jump in the
    series. Each ticker's fresh bars are compared with the cached ones on the overlapping
    days; when they disagree by more than STEP_TOL the ticker's FULL history is
    downloaded again (same recipe as the cold build) and replaces the cached one.
  - Fails closed, too, when the refreshed prices do not reach the last settled US close
    (us_close_check: SPY, MIN_US_AT_CLOSE of the US stocks Yahoo answered for, and each of
    the seven cache-priced V19 ETFs, book_checks.CACHE_US_ETFS; NYSE holidays stepped over).
    The 7-day overlap makes every ticker count as "updated" even when its newest bar did not
    move, so the coverage rule alone let a 14 Dec book through on 16 Dec. Before it fails,
    SPY and those ETFs, if short of the close, are asked for once more, one ticker per
    request (refetch_close_laggards): a batch answer can lack one name's newest bar, and
    the hourly retry comes after the 23:35 UTC trading run. The close is fixed once, from
    the clock the run started on (--now, passed by build_target_book.py), so a run that
    crosses 22:00 UTC checks the close it books.
  - A report of what happened is written to <cache>/refresh_report.json.
"""
import datetime as dt
import json
import os
import pickle
import shutil
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

import sys as _sys, pathlib as _pl; _sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))
from v19_paths import ROOT, SCRATCH  # was: two hardcoded Windows paths

sys.path.insert(0, str(ROOT / "engine"))

from config import COST_BP, MIN_ATR_BY_MARKET, STRAT
from indicators import add_features
from model_d3e1 import d3_series
from universe import market_of

import yahoo_fetch as Y
import book_checks as BC

CACHE_PKL = SCRATCH / "price_cache.pkl"
FAST_PKL = SCRATCH / "aligned_panel.pkl"
FRED_DIR = SCRATCH / "fred_cache"
REPORT_JSON = SCRATCH / "refresh_report.json"
EQ_MARKETS = ("US", "HK", "JP", "EU")
BLOCKED_EU_SUFFIXES = (".L", ".SW", ".CO", ".ST", ".OL")
FRED_SERIES = ("CPIAUCSL", "UNRATE", "PAYEMS", "T10Y2Y", "DFF", "BAMLH0A0HYM2")

# --- fail-closed thresholds (not model parameters) ---------------------------------
MIN_COVERAGE = 0.95          # share of cached tickers that must come back tonight
STEP_TOL = 1e-5              # |fresh/cached - 1| on an overlapping day that means "re-based"
FRED_REQUIRED = ("CPIAUCSL",)        # V19 reads only M16_FRED_CPI_Hot from FRED
FRED_MAX_OBS_AGE_DAYS = 120          # CPI is monthly, published ~45 days after the month
CPI_PUB_LAG_DAYS = 45                # macro_indicators_study: load_fred_series("CPIAUCSL", pub_lag_days=45)
FRED_SEED_DIR = Path(__file__).resolve().parent / "fred_seed"   # CPIAUCSL only
# Read by name somewhere on V19's path (build_macro_indicators, compute_v4_mtype_custom,
# V16 regimes, V17 panels, V19's ETF sleeve, USD/JPY, the SHY benchmark). A missing one
# silently changes the model, so each must refresh.
REQUIRED_SYMBOLS = (
    "SPY", "IWM", "QQQ", "SMH", "XLK", "GDX", "XLE", "GLD", "SLV", "TLT", "SHY", "HYG",
    "IEF", "UUP", "USO", "CPER", "DBC", "^VIX", "^TNX", "^GSPC", "^N225", "^HSI", "^STOXX50E",
    "BTC-USD", "ETH-USD", "USDJPY=X",
    "EURUSD=X", "GBPUSD=X", "USDCHF=X",     # rebuild_aligned_panel's FX columns
)
BLS_CPI_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/CUSR0000SA0"   # CPI-U, SA = CPIAUCSL
BLS_MATCH_TOL = 0.0005               # FRED and BLS both publish 3 decimals


def ccy_of(t: str) -> str:
    if t.endswith(".HK"): return "HKD"
    if t.endswith(".T"): return "JPY"
    if t.endswith(".L"): return "GBP"
    if t.endswith(".SW"): return "CHF"
    if t.endswith(".CO"): return "DKK"
    if t.endswith(".ST"): return "SEK"
    if t.endswith(".OL"): return "NOK"
    if "." in t: return "EUR"
    return "USD"


def _http_get(url: str, timeout: float, ua: str = "Mozilla/5.0") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_fred_csv(raw: bytes, code: str) -> list:
    """[(YYYY-MM-DD, value-string)] from a FRED graph CSV; raises ValueError on anything else
    (an HTML block page, an error message, a different series, too few rows)."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("not UTF-8 text")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("empty answer")
    head = lines[0].split(",")
    if len(head) != 2 or head[0] not in ("observation_date", "DATE") or head[1] != code:
        raise ValueError(f"not a FRED CSV for {code} (starts {lines[0][:60]!r})")
    rows = []
    for ln in lines[1:]:
        d, _, v = ln.partition(",")
        dt.date.fromisoformat(d)                     # raises on a malformed date
        if v not in ("", "."):
            float(v)                                 # raises on a non-number
        rows.append((d, v))
    if len(rows) < 12:
        raise ValueError(f"only {len(rows)} rows")
    return rows


def _write_fred(code: str, rows: list, header: str = "observation_date") -> None:
    out = FRED_DIR / f"{code}.csv"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(f"{header},{code}\n" + "".join(f"{d},{v}\n" for d, v in rows), encoding="utf-8")
    os.replace(tmp, out)


def merge_bls_cpi(cached_rows: list, bls_json: bytes) -> list:
    """Extend the cached CPIAUCSL rows with the months BLS has and the file lacks.
    Raises ValueError unless BLS's answer is the right series and agrees with the cached
    FRED values on every month both carry a number for."""
    d = json.loads(bls_json)
    if d.get("status") != "REQUEST_SUCCEEDED":
        raise ValueError(f"BLS status {d.get('status')}: {d.get('message')}")
    series = (d.get("Results") or {}).get("series") or []
    if len(series) != 1 or series[0].get("seriesID") != "CUSR0000SA0":
        raise ValueError("BLS answer is not CUSR0000SA0")
    bls = {}
    for r in series[0].get("data") or []:
        per = str(r.get("period", ""))
        if not (per.startswith("M") and per != "M13"):
            continue
        v = str(r.get("value", "")).strip()
        try:
            float(v)
        except ValueError:
            v = ""                                   # BLS "-" (e.g. Oct 2025, no release) = FRED blank
        bls[f"{int(r['year']):04d}-{int(per[1:]):02d}-01"] = v
    if sum(1 for v in bls.values() if v) < 12:
        raise ValueError("BLS answer has fewer than 12 monthly values")
    have = dict(cached_rows)
    both = [k for k in bls if bls[k] and have.get(k) not in (None, "", ".")]
    if len(both) < 6:
        raise ValueError(f"only {len(both)} overlapping months to check BLS against FRED")
    bad = [(k, have[k], bls[k]) for k in sorted(both) if abs(float(have[k]) - float(bls[k])) > BLS_MATCH_TOL]
    if bad:
        raise ValueError(f"BLS disagrees with the cached FRED values on {len(bad)} month(s), e.g. {bad[:3]}")
    last = max(have) if have else ""
    new = sorted((k, v) for k, v in bls.items() if k > last)
    return list(cached_rows) + new


def update_fred_cache(retries: int = 2, timeout: float = 20.0) -> dict:
    """Fetch the six FRED CSVs Antigravity keeps (public endpoint, no key).

    Returns {series: status}; a status starting with "ok" means refreshed tonight. A file
    is replaced only by an answer that parses as that series' FRED CSV. When FRED fails:
      - CPIAUCSL (the one series V19 reads): start from the cached file, else the committed
        fred_seed/ copy (the vintage the audited run used), and extend it from the BLS
        public API if BLS agrees with it on every overlapping month;
      - the other five (V19 never reads them): keep the cached file, else write an empty
        placeholder so build_macro_indicators, which opens all six, still runs.
    Whether the result is good enough for the model is decided by fred_problems(). After
    one series fails every attempt FRED is treated as unreachable for this run (it can hold
    a connection open without answering), so the job does not wait minutes for the rest."""
    FRED_DIR.mkdir(parents=True, exist_ok=True)
    status, unreachable = {}, None
    for code in FRED_SERIES:
        out = FRED_DIR / f"{code}.csv"
        err = unreachable
        if unreachable is None:
            url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={code}"
            for k in range(retries):
                try:
                    raw = _http_get(url, timeout)
                    parse_fred_csv(raw, code)          # refuses HTML / error pages
                    tmp = out.with_suffix(".tmp")
                    tmp.write_bytes(raw)
                    os.replace(tmp, out)
                    err = None
                    break
                except Exception as e:
                    err = f"{type(e).__name__}: {e}"[:200]
                if k + 1 < retries:
                    time.sleep(3.0 * (k + 1))
            if err is not None:
                unreachable = f"FRED unreachable this run ({err})"
        if err is None:
            status[code] = "ok"
            continue
        if code in FRED_REQUIRED:
            status[code] = _cpi_fallback(code, err)
        elif out.exists():
            status[code] = f"kept cached file ({err})"
        else:
            out.write_text(f"observation_date,{code}\n", encoding="utf-8")
            status[code] = f"empty placeholder - V19 does not read it ({err})"
        print(f"[live-fred] {code}: {status[code]}", flush=True)
    return status


def _cpi_fallback(code: str, fred_err: str) -> str:
    out = FRED_DIR / f"{code}.csv"
    src = "cached file"
    if not out.exists():
        seed = FRED_SEED_DIR / f"{code}.csv"
        if not seed.exists():
            return f"missing ({fred_err})"
        shutil.copyfile(seed, out)
        src = "fred_seed/ copy"
    try:
        cached = parse_fred_csv(out.read_bytes(), code)
        merged = merge_bls_cpi(cached, _http_get(BLS_CPI_URL, 30.0, ua="v19-pipeline/1.0"))
        added = len(merged) - len(cached)
        if added:
            _write_fred(code, merged)
        return f"ok via BLS CUSR0000SA0 (+{added} month(s) on the {src}; FRED: {fred_err})"
    except Exception as e:
        return f"kept {src}; BLS fallback failed ({type(e).__name__}: {str(e)[:160]}; FRED: {fred_err})"


def _monthly_last_obs(code: str):
    df = pd.read_csv(FRED_DIR / f"{code}.csv")
    s = pd.to_numeric(df[df.columns[1]], errors="coerce")
    return pd.to_datetime(df[df.columns[0]][s.notna()]).max()


def fred_problems(status: dict, newest_bar) -> list:
    """Why the FRED part must stop the build (empty list = fine).

    All six files must exist (build_macro_indicators opens them all). V19 itself uses only
    CPIAUCSL (M16_FRED_CPI_Hot), which the model reads with a 45-day publication lag. A
    CPI file that did not refresh tonight (neither FRED nor BLS) is still exact for the
    model as long as the next month's print would not yet be in use on the newest bar:
    (newest month + 1 month) + 45 days > newest bar. Past that point a stale file would
    silently change M16, so stop."""
    bad = []
    newest_bar = pd.Timestamp(newest_bar).normalize()
    for code in FRED_SERIES:
        if not (FRED_DIR / f"{code}.csv").exists():
            bad.append(f"{code}: no file (build_macro_indicators opens all six)")
    for code in FRED_REQUIRED:
        if not (FRED_DIR / f"{code}.csv").exists():
            continue
        try:
            last = _monthly_last_obs(code)
        except Exception as e:
            bad.append(f"{code}: unreadable ({e})")
            continue
        if str(status.get(code, "")).startswith("ok"):
            age = (pd.Timestamp(dt.date.today()) - last).days
            if age > FRED_MAX_OBS_AGE_DAYS:
                bad.append(f"{code}: newest observation {last.date()} is {age} days old")
            continue
        needed_from = (last + pd.DateOffset(months=1)) + pd.Timedelta(days=CPI_PUB_LAG_DAYS)
        if needed_from <= newest_bar:
            bad.append(f"{code}: not refreshed tonight ({status.get(code)}) and the "
                       f"{(last + pd.DateOffset(months=1)):%b %Y} print the model uses from "
                       f"{needed_from.date()} is missing (newest bar {newest_bar.date()})")
    return bad


def rebuild_aligned_panel(data: dict) -> dict:
    """Rebuild aligned_panel.pkl dynamically up to latest available bars (exact fast_audit schema)."""
    t0 = time.time()
    p = dict(STRAT)
    eq_tickers = sorted([t for t in data if market_of(t) in EQ_MARKETS])
    all_dates = sorted(set().union(*[set(data[t].index) for t in eq_tickers if len(data[t])]))
    cal = pd.DatetimeIndex(all_dates)
    T, N = len(cal), len(eq_tickers)
    date_pos = {d: i for i, d in enumerate(cal)}

    Open = np.full((T, N), np.nan)
    High = np.full((T, N), np.nan)
    Low = np.full((T, N), np.nan)
    Close = np.full((T, N), np.nan)
    Vol = np.full((T, N), np.nan)
    SMA200 = np.full((T, N), np.nan)
    SMA50 = np.full((T, N), np.nan)
    RSI3 = np.full((T, N), np.nan)
    ATR14 = np.full((T, N), np.nan)
    MOM90 = np.full((T, N), np.nan)
    HI52 = np.full((T, N), np.nan)
    SIG_E = np.zeros((T, N), dtype=bool)
    SIG_D3 = np.zeros((T, N), dtype=bool)
    VALID = np.zeros((T, N), dtype=bool)

    mkts = [market_of(t) for t in eq_tickers]
    ccys = [ccy_of(t) for t in eq_tickers]
    costs = np.array([COST_BP[m] / 10_000.0 for m in mkts], dtype=np.float64)
    blocked_eu = np.array([m == "EU" and t.endswith(BLOCKED_EU_SUFFIXES) for t, m in zip(eq_tickers, mkts)], dtype=bool)

    for j, t in enumerate(eq_tickers):
        df = data[t]
        if df is None or len(df) < 30:
            continue
        f = add_features(df, p)
        d3 = d3_series(f, mkts[j])
        rows = np.array([date_pos[d] for d in f.index], dtype=np.int32)
        VALID[rows, j] = True
        Open[rows, j] = f["Open"].to_numpy(float)
        High[rows, j] = f["High"].to_numpy(float)
        Low[rows, j] = f["Low"].to_numpy(float)
        Close[rows, j] = f["Close"].to_numpy(float)
        Vol[rows, j] = f["Volume"].to_numpy(float) if "Volume" in f.columns else np.nan
        SMA200[rows, j] = f["sma_trend"].to_numpy(float)
        SMA50[rows, j] = f["sma_fast"].to_numpy(float)
        RSI3[rows, j] = f["rsi"].to_numpy(float)
        ATR14[rows, j] = f["atr"].to_numpy(float)
        MOM90[rows, j] = f["mom_90"].to_numpy(float)
        HI52[rows, j] = f["hi_52w"].to_numpy(float)

        c = Close[rows, j]
        st = SMA200[rows, j]
        sf = SMA50[rows, j]
        r = RSI3[rows, j]
        a = ATR14[rows, j]
        m90 = MOM90[rows, j]
        hi = HI52[rows, j]
        matr = MIN_ATR_BY_MARKET.get(mkts[j], 0.012)
        with np.errstate(invalid="ignore", divide="ignore"):
            is_e = (
                np.isfinite(st) & np.isfinite(a) & np.isfinite(m90) & np.isfinite(hi)
                & (c > st) & (sf > st) & (m90 > 0.30) & (r < 25.0)
                & (a / c > matr) & (c >= 0.88 * hi)
            )
        SIG_E[rows, j] = is_e
        SIG_D3[rows, j] = d3

    fx_series = {"USD": np.ones(T), "HKD": np.ones(T)}
    if "USDJPY=X" in data:
        fx_series["JPY"] = (1.0 / data["USDJPY=X"]["Close"].reindex(cal).ffill().bfill()).to_numpy(float)
    if "EURUSD=X" in data:
        eu = data["EURUSD=X"]["Close"].reindex(cal).ffill().bfill().to_numpy(float)
        fx_series["EUR"] = eu
        fx_series["DKK"] = eu
    if "GBPUSD=X" in data:
        fx_series["GBP"] = data["GBPUSD=X"]["Close"].reindex(cal).ffill().bfill().to_numpy(float)
    if "USDCHF=X" in data:
        fx_series["CHF"] = (1.0 / data["USDCHF=X"]["Close"].reindex(cal).ffill().bfill()).to_numpy(float)

    FX = np.ones((T, N), dtype=np.float64)
    for j, ccy in enumerate(ccys):
        if ccy in fx_series:
            FX[:, j] = fx_series[ccy]

    panel = {
        "cal": cal, "tickers": eq_tickers, "mkts": mkts, "ccys": ccys,
        "costs": costs, "blocked_eu": blocked_eu,
        "VALID": VALID, "Open": Open, "High": High, "Low": Low, "Close": Close, "Vol": Vol,
        "SMA200": SMA200, "SMA50": SMA50, "RSI3": RSI3, "ATR14": ATR14, "MOM90": MOM90, "HI52": HI52,
        "SIG_E": SIG_E, "SIG_D3": SIG_D3, "FX": FX,
    }
    tmp = FAST_PKL.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        pickle.dump(panel, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, FAST_PKL)
    print(f"[live-panel] Rebuilt aligned_panel ({T} days x {N} equities, max={cal[-1].date()}) in {time.time()-t0:.1f}s")
    return panel


def splice_or_flag(old: pd.DataFrame, sub: pd.DataFrame, tol: float = STEP_TOL):
    """Antigravity's splice (old rows strictly before the fresh block + the fresh block),
    unless the fresh bars disagree with the cached ones on an overlapping day.

    Returns (merged, None) for a clean splice, or (None, reason) when the ticker must be
    re-downloaded in full. The newest cached day is left out of the comparison: at
    02:00 UTC an Asian session is still open, so that cached bar may have been partial.
    """
    old = old.copy()
    old.index = pd.to_datetime(old.index).tz_localize(None)
    ov = old.index.intersection(sub.index)
    ov = ov[ov < old.index.max()]
    if len(ov) == 0:
        return None, "no overlapping day to check the price basis"
    with np.errstate(invalid="ignore", divide="ignore"):
        r = (sub.loc[ov, "Close"].to_numpy(float) / old.loc[ov, "Close"].to_numpy(float)) - 1.0
    worst = float(np.nanmax(np.abs(r))) if np.isfinite(r).any() else float("inf")
    if not np.isfinite(worst) or worst > tol:
        return None, f"price basis moved {worst:.2e} on overlapping days (split/dividend re-adjustment)"
    cutoff = sub.index.min()
    merged = pd.concat([old.loc[old.index < cutoff], sub]).sort_index()
    merged = merged[~merged.index.duplicated(keep="last")]
    return merged, None


def _last_bar(data: dict, sym: str):
    """'YYYY-MM-DD' of sym's newest bar in `data`; None when it has none."""
    df = data.get(sym)
    return str(df.index.max().date()) if df is not None and len(df) else None


# The names the close check reads one by one (not as a share): SPY and V19's cache-priced ETFs.
CLOSE_NAMES = ("SPY",) + tuple(BC.CACHE_US_ETFS)


def refetch_close_laggards(data: dict, required: str, start: str, end: str, updated: set) -> dict:
    """One more try, one ticker per Yahoo request, for each CLOSE_NAMES ticker in the cache
    whose newest bar is before `required`; what comes back is spliced exactly as the batch is
    (splice_or_flag). A batch answer can lack one name's newest bar while the others have
    theirs, and a red 22:40 UTC build costs that night's V19 rebalance: the hourly retry
    first runs at 00:25 UTC, after the 23:35 trading run. Changes `data` and `updated` in
    place. Returns {ticker: its newest bar after the try, or why nothing was merged};
    {} when none lags. A name absent from the cache is left to us_close_check ("missing")."""
    lagging = [s for s in CLOSE_NAMES if s in data and (_last_bar(data, s) or "") < required]
    if not lagging:
        return {}
    print(f"[live-cache] {', '.join(lagging)} short of the {required} close; "
          f"asking Yahoo once more, one ticker at a time", flush=True)
    try:
        again = Y.fetch_recent(lagging, start, end, batch=1)
    except Exception as e:          # the close check still fails them, and the report is written
        why = f"{type(e).__name__}: {str(e)[:120]}"
        return {tk: f"second try failed ({why}); still {_last_bar(data, tk)}" for tk in lagging}
    out = {}
    for tk in lagging:
        sub = again.get(tk)
        if sub is None or sub.empty:
            out[tk] = f"no answer; still {_last_bar(data, tk)}"
            continue
        merged, why = splice_or_flag(data[tk], sub)
        if merged is None:
            out[tk] = f"not merged ({why}); still {_last_bar(data, tk)}"
            continue
        data[tk] = merged
        updated.add(tk)
        out[tk] = _last_bar(data, tk)
    return out


def us_close_check(data: dict, required: str, answered) -> dict:
    """Do the refreshed prices reach `required`, the last settled US close
    (book_checks.settled_us_close: the weekday rule, NYSE holidays stepped over)? SPY's newest
    bar must, so must MIN_US_AT_CLOSE of the US stocks Yahoo answered for tonight
    (`answered`: the tickers update_all refreshed), and so must each of the seven
    cache-priced V19 ETFs (book_checks.CACHE_US_ETFS; market_of classes them "ETF"/"BOND", so
    the stock share never counted them). Counting a ticker as "updated" is not
    enough: the fetch window overlaps the cache by 7 days, so a ticker whose newest bar did not
    move still counts (16 Dec 2026, 13:02 UTC: 987/987 "updated", newest bar 14 Dec, and a
    green job published a 14 Dec book). A US name Yahoo did not answer for at all (delisted,
    renamed or bought out in the frozen list) is left to the coverage rule (MIN_COVERAGE of
    every ticker): counted here too, a couple of dozen dead names would fail every night
    (review M1). The ETFs are always checked: one absent from the cache is "missing".
    Returns {"required", "spy_last", "us_stocks" (answered for), "us_at_close",
    "us_not_answered", "cache_etf_last" ({ETF: newest bar or None}), "problems"}."""
    answered = set(answered)
    spy_last = _last_bar(data, "SPY")
    us = {t: df for t, df in data.items() if market_of(t) == "US" and df is not None and len(df)}
    us_last = {t: str(df.index.max().date()) for t, df in us.items() if t in answered}
    etf_last = {sym: _last_bar(data, sym) for sym in BC.CACHE_US_ETFS}
    return {"required": required, "spy_last": spy_last, "us_stocks": len(us_last),
            "us_at_close": sum(1 for d in us_last.values() if d >= required),
            "us_not_answered": len(us) - len(us_last),
            "cache_etf_last": etf_last,
            "problems": BC.us_close_problems(required, spy_last, us_last, cache_etf_last=etf_last)}


def update_all(batch_size: int = 80, force_fred: bool = True, now=None) -> dict:
    """Incrementally fetch latest bars for all cached tickers + FRED and rebuild aligned_panel.pkl.
    Fails closed: on any failed check nothing is written and report["ok"] is False - among
    them, prices that do not reach the last settled US close (us_close_check: SPY, the US
    stocks' share, each cache-priced V19 ETF). SPY or such an ETF short of the close is first
    asked for once more on its own (refetch_close_laggards; report["close_refetch"]). `now`
    (aware UTC, default the clock at the start) fixes that close before anything is fetched."""
    t0 = time.time()
    us_required = BC.settled_us_close(now or dt.datetime.now(dt.timezone.utc))
    with open(CACHE_PKL, "rb") as f:
        data = pickle.load(f)

    # Determine incremental fetch start date from SPY (with 7-day overlap to catch adjustments/holidays)
    spy_max = data["SPY"].index.max() if "SPY" in data else pd.Timestamp("2026-07-01")
    fetch_start = (spy_max - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    today_str = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    tickers = sorted(data.keys())
    print(f"[live-cache] Incremental Yahoo Finance update for {len(tickers)} tickers ({fetch_start} -> {today_str})...", flush=True)

    fresh = Y.fetch_recent(tickers, fetch_start, today_str, batch=batch_size)
    updated, flagged = set(), {}
    for tk in tickers:
        sub = fresh.get(tk)
        if sub is None or sub.empty:
            continue
        merged, why = splice_or_flag(data[tk], sub)
        if merged is not None:
            data[tk] = merged
            updated.add(tk)
        else:
            flagged[tk] = why

    redownloaded, redownload_failed = [], {}
    if flagged:
        print(f"[live-cache] {len(flagged)} ticker(s) re-based by Yahoo since the last run; "
              f"downloading their full history again", flush=True)
        full, missing = Y.fetch_history(sorted(flagged), start=Y.START, log_every=0)
        for tk in sorted(flagged):
            if tk in full:
                data[tk] = full[tk]
                updated.add(tk)
                redownloaded.append(tk)
            else:
                redownload_failed[tk] = flagged[tk]   # keeps its old rows, counts as not updated

    close_refetch = refetch_close_laggards(data, us_required, fetch_start, today_str, updated)

    fred_status = update_fred_cache() if force_fred else {}
    problems = []
    coverage = len(updated) / max(1, len(tickers))
    if coverage < MIN_COVERAGE:
        problems.append(f"only {len(updated)}/{len(tickers)} tickers refreshed ({coverage:.1%} < {MIN_COVERAGE:.0%})")
    req_missing = [s for s in REQUIRED_SYMBOLS if s not in updated]
    if req_missing:
        problems.append(f"required tickers not refreshed: {req_missing}")
    new_spy_max = data["SPY"].index.max() if "SPY" in data else spy_max
    if force_fred:
        problems += fred_problems(fred_status, new_spy_max)
    if new_spy_max < spy_max:
        problems.append(f"SPY went backwards {spy_max.date()} -> {new_spy_max.date()}")
    us_close = us_close_check(data, us_required, updated)
    problems += us_close["problems"]

    report = {
        "ok": not problems, "problems": problems,
        "run_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fetch_start": fetch_start, "total": len(tickers), "updated": len(updated),
        "coverage_pct": round(100 * coverage, 2),
        "not_updated": sorted(set(tickers) - updated),
        "redownloaded_full_history": redownloaded,
        "redownload_failed": redownload_failed,
        "close_refetch": close_refetch,
        "fred": fred_status,
        "old_max": str(spy_max.date()), "new_max": str(new_spy_max.date()),
        "us_close": {k: v for k, v in us_close.items() if k != "problems"},
    }
    if not problems:
        tmp = CACHE_PKL.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, CACHE_PKL)
        rebuild_aligned_panel(data)
    tmp = REPORT_JSON.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, indent=1), encoding="utf-8")
    os.replace(tmp, REPORT_JSON)
    print(f"[live-cache] Updated {len(updated)}/{len(tickers)} tickers ({len(redownloaded)} full re-downloads) & "
          f"{sum(str(v).startswith('ok') for v in fred_status.values())}/{len(FRED_SERIES)} FRED files | "
          f"SPY max: {spy_max.date()} -> {new_spy_max.date()} in {time.time()-t0:.1f}s", flush=True)
    print(f"[live-cache] last settled US close {us_close['required']}: SPY {us_close['spy_last']}, "
          f"{us_close['us_at_close']}/{us_close['us_stocks']} US stocks Yahoo answered for have its bar "
          f"({us_close['us_not_answered']} not answered: the coverage rule's)", flush=True)
    etfs = ", ".join("%s %s" % kv for kv in us_close["cache_etf_last"].items())
    print(f"[live-cache] cache-priced V19 ETFs' newest bars: {etfs}"
          + (f" | asked again: {close_refetch}" if close_refetch else ""), flush=True)
    for p in problems:
        print(f"[live-cache] FAIL: {p}", file=sys.stderr, flush=True)
    return report


def parse_now(argv):
    """--now YYYY-MM-DDTHH:MM:SSZ: the clock build_target_book.py started on, so the whole
    run checks and books one close (review L5: a run crossing 22:00 UTC used to check the
    stocks for one close and book the next). None when not given (then: the clock now)."""
    import argparse
    ap = argparse.ArgumentParser(description="incremental Yahoo + FRED refresh of the V19 price cache")
    ap.add_argument("--now", help="the run's clock, UTC, YYYY-MM-DDTHH:MM:SSZ")
    a = ap.parse_args(argv)
    if not a.now:
        return None
    return dt.datetime.strptime(a.now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


if __name__ == "__main__":
    raise SystemExit(0 if update_all(now=parse_now(sys.argv[1:]))["ok"] else 3)
