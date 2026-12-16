"""The 100-day market filter on the original model, applied to the frozen simulator from outside. Nothing under engine/forward/
is edited, and frozen.verify() still runs first.

THE RULE (engine/market_trend.py, which feeds the live bot's shadow filter; the research arm MF100 of studies 1027, 1120 and
1121F): no new buy in a market while its home index - US ^GSPC, HK ^HSI, JP ^N225, EU ^STOXX50E - closes below the simple mean
of its last 100 closes, the bar itself included, worked out on the unrounded numbers. A candidate is judged on its index's last
bar on or before the candidate's own decision bar (the run's cutoff for that market). Exits are never gated. A skipped candidate
takes no slot, no cash and no conversion, so the slot goes to the next candidate on the list. A market with no index bar yet on
the cutoff day counts as not below: the buy goes through, as in the backtests and the agreed live design.

HOW IT REACHES THE FROZEN CODE. The frozen simulator already carries this switch (engine/forward/live_sim.py, Sim.__init__ and
_run_core): a `kill` setting "mkt<N>[+<policy>]" loads a table {market: (day numbers, below flags)} with load_index(N), and the
entry loop, after the slot, venue and HK checks and before any sizing, skips a candidate whose market is flagged on its cutoff day
("home index below its long average") without using its slot. The research runs set kill "mkt100". Here:

  * the table is built from this run's own Yahoo bars of the four indices (index_table). The frozen load_index would read index
    files from a scratch folder (engine/prices_live/) that this repo does not have and that CI never fills;
  * for the length of the one simulation it is put where load_index looks first (live_sim._IDXS[100], `installed`), and it is
    passed again as the config's idx_tab, so the simulator holds exactly this table (Sim.idx is idx_tab);
  * kill "mkt100+off": the filter on, the kill switch off as frozen (the part after "+" is the kill policy, "off").

Everything else - the arm (D3E1, rank rawmom), sizing, cap, FX hold, costs, the list, the capital - is the original model's run.
"""
import contextlib
import math

import numpy as np
import pandas as pd

from forward import live_sim as LS

# market -> home index: engine/market_trend.py MARKETS (a test reads that file and checks they agree)
INDEX_OF = {"US": "^GSPC", "HK": "^HSI", "JP": "^N225", "EU": "^STOXX50E"}
SMA_DAYS = 100                       # market_trend.SMA_DAYS
MAX_BAR_AGE_WEEKDAYS = 5             # market_trend.MAX_BAR_AGE_WEEKDAYS: an index older than this has stopped updating
KILL = "mkt%d+off" % SMA_DAYS        # live_sim: "mkt100" switches the filter on; "+off" keeps the frozen kill policy
SKIP_REASON = "home index below its long average"     # the frozen simulator's skip label for a filtered candidate
_ABSENT = object()


def index_closes(bars):
    """An index's daily closes as market_trend._closes reads them: numeric, one per day, sorted, no NaN, above zero."""
    s = pd.to_numeric(bars["Close"], errors="coerce")
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep="last")].sort_index().dropna()
    return s[s > 0]


def below_flags(closes):
    """close < the mean of the last SMA_DAYS closes including itself; False while fewer than SMA_DAYS closes exist."""
    return (closes < closes.rolling(SMA_DAYS).mean()).to_numpy(dtype=bool)


def index_table(bars):
    """{market: (int64 day numbers, bool below flags)}: the shape live_sim.load_index builds and live_sim.index_below reads."""
    out = {}
    for m, tk in INDEX_OF.items():
        s = index_closes(bars[tk])
        out[m] = (np.array([LS.dnum(d) for d in s.index], dtype=np.int64), below_flags(s))
    return out


def problems(bars, carried, start, end, offline):
    """[why the filter cannot be run honestly to `end`]: an index with no bars or no fresh bars, too few bars before the start
    for its first average, or a newest bar more than MAX_BAR_AGE_WEEKDAYS weekdays before the close the run reaches."""
    p = []
    for m, tk in INDEX_OF.items():
        if tk not in bars:
            p.append("no bars for the %s index %s" % (m, tk))
            continue
        if not offline and tk in carried:
            p.append("no fresh bars for the %s index %s (%s)" % (m, tk, carried[tk]))
            continue
        s = index_closes(bars[tk])
        before = int((s.index <= pd.Timestamp(start)).sum())
        if before < SMA_DAYS:
            p.append("the %s index %s has %d bars on or before %s, %d needed for its first average" % (m, tk, before, start, SMA_DAYS))
        if not len(s):
            continue
        age = len(pd.bdate_range(s.index[-1], pd.Timestamp(end))) - 1
        if age > MAX_BAR_AGE_WEEKDAYS:
            p.append("stale index: the newest %s bar (%s) is %d weekdays before %s" % (tk, s.index[-1].date(), age, end))
    return p


def summary(bars, end):
    """Each index on the last bar on or before `end`, as market_trend reports it, plus the share of bars that were below."""
    out = {}
    for m, tk in INDEX_OF.items():
        s = index_closes(bars[tk])
        s = s[s.index <= pd.Timestamp(end)]
        if len(s) < SMA_DAYS:
            out[m] = {"index": tk, "bars": int(len(s))}
            continue
        close, sma = float(s.iloc[-1]), float(s.iloc[-SMA_DAYS:].mean())
        b = below_flags(s)[SMA_DAYS - 1:]
        out[m] = {"index": tk, "bars": int(len(s)), "first": str(s.index[0].date()), "bar": str(s.index[-1].date()),
                  "close": round(close, 2), "sma100": round(sma, 2),
                  "pct_vs_sma100": round((close / sma - 1.0) * 100.0, 2) if math.isfinite(sma) and sma > 0 else None,
                  "below": bool(close < sma), "share_of_bars_below": round(float(b.mean()), 4)}
    return out


def config(base_cfg, table):
    """The original model's simulator config with the filter switched on: kill "mkt100+off" and the table as idx_tab."""
    if base_cfg.get("kill") != "off":
        raise ValueError("the frozen kill policy is %r, not 'off': %s would change it" % (base_cfg.get("kill"), KILL))
    return dict(base_cfg, kill=KILL, idx_tab=table)


@contextlib.contextmanager
def installed(table):
    """The table where live_sim.load_index(100) looks first, for the length of one simulation; the old entry is put back."""
    old = LS._IDXS.get(SMA_DAYS, _ABSENT)
    LS._IDXS[SMA_DAYS] = table
    try:
        yield table
    finally:
        if old is _ABSENT:
            LS._IDXS.pop(SMA_DAYS, None)
        else:
            LS._IDXS[SMA_DAYS] = old
