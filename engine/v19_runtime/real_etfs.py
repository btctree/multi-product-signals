"""Refresh the seven real ETF / FX price files V19 reads, and check how old they are.

The committed files in data_real_etfs/ are the exact copies the V19 audit pack used
(frozen 11-14 Dec 2026). They stay untouched: the audit-parity run reads them. Each
nightly build re-downloads the seven V19 reads, in full, into <cache>/real_etfs/ and the
model reads those instead (build_target_book points the engine modules there).

A full download every night, rather than appending new rows: Yahoo re-adjusts a fund's
whole history after every distribution (BIL pays monthly, TBF/USDU/PDBC yearly), so
appending fresh rows to old ones would leave a step in the series. A full download is
also exactly how Antigravity made the files (its scratch fetch_real_audit_etfs.py,
fetch_real_defensive_etfs.py and fetch_3046.py): yf.download(<one ticker>, start=...,
auto_adjust=True), columns flattened, written with pandas.to_csv. Start dates and column
order below are those scripts' own.

Fails closed: if any of the seven V19 reads cannot be downloaded, or comes back short, the
refresh raises and nothing is used. There is no fallback to yesterday's or the frozen files.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from book_checks import MAX_LAG_WEEKDAYS, weekdays_after  # noqa: E402

FROZEN_DIR = HERE / "data_real_etfs"          # the audited copies (never rewritten)

CHLOV = ["Close", "High", "Low", "Open", "Volume"]
OHLCV = ["Open", "High", "Low", "Close", "Volume"]

# file stem -> (Yahoo symbol, start, column order): exactly the files V19 reads -
# TBF USDU PDBC 3042.HK HKD_X (V14.load_real_etf_and_fx), 3046.HK (V16.load_real_3046_df),
# BIL (V19.load_real_bil_df). SH.csv and PSQ.csv sit in data_real_etfs/ too, but no code
# on V19's path opens them, so they are neither refreshed nor age-checked.
SPECS = {
    "TBF":     ("TBF",     "2015-01-01", CHLOV),
    "USDU":    ("USDU",    "2015-01-01", CHLOV),
    "PDBC":    ("PDBC",    "2015-01-01", CHLOV),
    "3042.HK": ("3042.HK", "2015-01-01", CHLOV),
    "HKD_X":   ("HKD=X",   "2015-01-01", CHLOV),
    "BIL":     ("BIL",     "2014-01-01", CHLOV),
    "3046.HK": ("3046.HK", "2024-01-01", OHLCV),
}


class StaleOrMissing(RuntimeError):
    pass


def _shape(raw, cols):
    """Antigravity's post-processing: flatten columns, keep the file's column order,
    tz-naive sorted index named Date, no row without an Open or a Close."""
    import pandas as pd

    df = raw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        lv = [i for i in range(df.columns.nlevels) if "Close" in df.columns.get_level_values(i)]
        df.columns = df.columns.get_level_values(lv[0] if lv else 0)
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise StaleOrMissing(f"columns {missing} missing")
    df = df[cols].dropna(subset=["Open", "Close"])
    df.index = pd.to_datetime(df.index)
    if getattr(df.index, "tz", None) is not None:
        df.index = df.index.tz_localize(None)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.index.name = "Date"
    return df


def refresh(dest: Path, pause: float = 1.0) -> dict:
    """Download all SPECS files into dest (atomic per file). Raises StaleOrMissing on any failure."""
    import pandas as pd
    import yahoo_fetch as Y

    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    end = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    report, frames = {}, {}
    for stem, (sym, start, cols) in SPECS.items():
        raw = Y._yf_download([sym], start, end, keepna=False, attempts=4, pause=pause)
        sub = Y._split(raw, [sym]).get(sym)
        if sub is None or sub.empty:
            raise StaleOrMissing(f"{sym}: Yahoo returned nothing")
        df = _shape(sub, cols)
        if not (df["Close"] > 0).all():
            raise StaleOrMissing(f"{sym}: a non-positive close")
        # must still look like the audited file: same first bar, no lost history
        frozen = pd.read_csv(FROZEN_DIR / f"{stem}.csv", index_col=0, parse_dates=True)
        if abs((df.index[0] - frozen.index[0]).days) > 7:
            raise StaleOrMissing(f"{sym}: history starts {df.index[0].date()}, "
                                 f"audited file starts {frozen.index[0].date()}")
        if len(df) < 0.98 * len(frozen):
            raise StaleOrMissing(f"{sym}: {len(df)} rows, audited file has {len(frozen)}")
        common = frozen.index.intersection(df.index)
        drift = float((df.loc[common, "Close"] / frozen.loc[common, "Close"] - 1).abs().max()) if len(common) else None
        frames[stem] = df
        report[stem] = {"symbol": sym, "rows": int(len(df)), "first": str(df.index[0].date()),
                        "last": str(df.index[-1].date()),
                        "max_close_drift_vs_audited_pct": None if drift is None else round(100 * drift, 4)}
        time.sleep(pause)
    for stem, df in frames.items():             # write only when all of them succeeded
        out = dest / f"{stem}.csv"
        tmp = out.with_suffix(".tmp")
        df.to_csv(tmp)
        os.replace(tmp, out)
    return report


def check_fresh(etf_dir: Path, newest_bar: dt.date, stems=tuple(SPECS),
                max_lag: int = MAX_LAG_WEEKDAYS) -> dict:
    """Last date of each file vs the newest stock bar. Raises if any lags by more than
    max_lag weekdays or is missing. Returns {stem: {"last": ..., "lag_weekdays": ...}}."""
    import pandas as pd

    out, bad = {}, []
    for stem in stems:
        p = Path(etf_dir) / f"{stem}.csv"
        if not p.exists():
            bad.append(f"{stem}: file missing in {etf_dir}")
            continue
        last = pd.read_csv(p, index_col=0, parse_dates=True).index.max().date()
        lag = weekdays_after(last, newest_bar)
        out[stem] = {"last": str(last), "lag_weekdays": lag}
        if lag > max_lag:
            bad.append(f"{stem}: last bar {last}, {lag} weekdays behind the newest stock bar {newest_bar}")
    if bad:
        raise StaleOrMissing("; ".join(bad))
    return out


def has_all(etf_dir: Path) -> bool:
    return all((Path(etf_dir) / f"{s}.csv").exists() for s in SPECS)


if __name__ == "__main__":
    from v19_paths import SCRATCH
    rep = refresh(SCRATCH / "real_etfs")
    for k, v in rep.items():
        print(f"{k:8s} {v}")
