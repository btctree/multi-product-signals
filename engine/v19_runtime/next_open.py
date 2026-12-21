"""What V19 will hold after the next open - read from its own engine, run one session further.

WHY. V19 decides at a close and trades at the next open. In v19_live_engine.py every trade
happens in steps 1-5 of a bar, at that bar's OPEN: pending stop / max-hold exits, the
break-even move and pyramids (step 1), shield trims (step 2), re-expansions (step 3),
pending buys (step 4) and the ETF sleeve rebalance (step 5). Step 6, at the close, only
marks prices and queues the next day's work; and on the very last bar it does not even
queue entries (`if i + 1 < T`). So the nightly book - the engine's state at the close -
still lists a stock whose stop was hit at that close, and does not list a name V19 decided
to buy there. A bot that copied the book would trade every V19 decision one session late.

HOW. project() runs the UNCHANGED engine on copies of tonight's inputs with one more session
appended - "the next open" - and reads the holdings it has after that session's open. The
engine logic is not touched. Only the inputs gain one row:

  * the stock panel (and the stock-sleeve ETFs/HK ETFs in it): the next session opens and
    closes at each instrument's last close; an instrument trades in it if it traded in any
    of the last LOOKBACK_BARS sessions (so a Tokyo or Hong Kong name closed on a local
    holiday still has its queued exit carried out at its next open);
  * the ETF sleeve's price files: one more row at the last close;
  * FX: unchanged (USD/HKD and USD/JPY carried forward);
  * the macro and regime flags: recomputed by the engine's own functions on the extended
    calendar. Every flag the open reads is shifted one bar by its builder (decided at the
    previous close), so its value for the next session is fully known at tonight's close.
    Every price series is cut at tonight's close first, so nothing from a later bar (a
    Tokyo session already trading at 02:00 UTC, a 24-hour FX quote) can leak in.

Before reading the result, project() checks that the extended run is the same run: every
flag and every panel row up to tonight's close equals tonight's, and the extended run's
equity curve equals tonight's curve on every bar up to the close. Anything else raises
ProjectionError and the build writes nothing.

What it cannot know: the real opening prices and FX. Shares are sized by the engine on the
close (entries on Close[i-1], ETF targets on the close), so these assumptions only matter
where cash is tight at the open (fit_shares, the ETF buy loop) or a market does not open.
The proof on the audited data (see README, "Next open") measures it.

`next_bar=` lets a test feed the REAL next session instead of the assumption; with it the
projected holdings must equal the engine's own holdings one bar later, exactly.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import v19_paths  # noqa: E402,F401  (ROOT / cache dir for the vendored modules)

LOOKBACK_BARS = 5           # a listing that traded in the last 5 sessions trades at the next open
MKT_TO_CCY = {"US": "USD", "HK": "HKD", "JP": "JPY"}
OHLC = ("Open", "High", "Low", "Close")
METHOD = ("V19's own engine run one session further on a copy of tonight's inputs: the "
          "added session opens at each instrument's last close with FX unchanged; the run "
          "is checked identical to tonight's on every bar up to the close")
ASSUMES = ("next open = last close for every instrument; FX unchanged; every listing that "
           f"traded in the last {LOOKBACK_BARS} sessions trades at its next open")
REASONS = {"STOP": "stop hit at the close", "MAXHOLD": "held 180 bars (V19's maximum hold)",
           "SHIELD_TRIM": "trimmed out by V19's stock-weight shield"}


class ProjectionError(RuntimeError):
    """The extended run is not tonight's run plus one session; nothing may be published."""


def next_weekday(d) -> dt.date:
    d = dt.date.fromisoformat(str(d)[:10]) + dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def _cut(obj, last):
    return obj.loc[obj.index <= last]


def _append_row(df, ts, values: dict):
    """df with one more row at ts: values for the named columns, the last value elsewhere."""
    import pandas as pd
    last = df.iloc[-1]
    row = {c: (values[c] if c in values else last[c]) for c in df.columns}
    add = pd.DataFrame([row], index=pd.DatetimeIndex([ts], name=df.index.name))
    return pd.concat([df, add.astype(df.dtypes.to_dict(), errors="ignore")])


def _proxy_ohlc_row(df) -> dict:
    c = float(df["Close"].dropna().iloc[-1])
    return {k: c for k in OHLC if k in df.columns}


def _engine_etf_sources():
    """{etf: "real_etfs" | "DATA"}: where run_v19_live_engine reads each sleeve ETF."""
    import v19_live_engine as V19
    return {k: ("real_etfs" if k in ("PDBC", "TBF", "USDU", "BIL") else "DATA") for k in V19.ALL_ETFS_V19}


def _phantom_panel_row(pan, lookback=LOOKBACK_BARS) -> dict:
    """The next session for the stock panel: opens and closes at the last close."""
    import numpy as np
    V, C = pan["VALID"], pan["Close"]
    T, N = C.shape
    lastc = np.full(N, np.nan)
    for k in range(T - 1, max(-1, T - 1 - lookback), -1):
        m = V[k] & np.isnan(lastc) & np.isfinite(C[k]) & (C[k] > 0)
        lastc[m] = C[k, m]
    rows = {"VALID": np.isfinite(lastc) & (lastc > 0)}
    for k in OHLC:
        if k in pan:
            rows[k] = lastc.copy()
    return rows


def _extend_panel(pan, CAL_ext, rows: dict) -> dict:
    import numpy as np
    import pandas as pd
    T = len(CAL_ext) - 1
    out = {}
    for k, v in pan.items():
        if isinstance(v, pd.DatetimeIndex):
            if len(v) != T:
                raise ProjectionError(f"panel index {k} has {len(v)} dates, calendar {T}")
            out[k] = CAL_ext
        elif isinstance(v, np.ndarray) and v.ndim == 2 and v.shape[0] == T:
            r = rows[k] if k in rows else v[-1]
            out[k] = np.vstack([v, np.asarray(r, dtype=v.dtype).reshape(1, -1)])
        elif isinstance(v, np.ndarray) and v.ndim == 1 and v.shape[0] == T:
            raise ProjectionError(f"panel key {k} is a per-day vector; not handled")
        elif isinstance(v, list):
            out[k] = list(v)
        else:
            out[k] = v
    return out


def _same(a, b) -> bool:
    import numpy as np
    a, b = np.asarray(a), np.asarray(b)
    if a.shape != b.shape:
        return False
    if a.dtype.kind == "f" or b.dtype.kind == "f":
        return bool(np.array_equal(a.astype(float), b.astype(float), equal_nan=True))
    return bool(np.array_equal(a, b))


def project(base: dict, CAL, P, DATA, COUNTRY_IDX, *, next_date=None, next_bar=None) -> dict:
    """Run the engine one session past CAL[-1].

    base       v19_run.run_canonical_full(CAL, P, DATA, COUNTRY_IDX) for the same inputs
    next_date  the added session's date (default: the next weekday)
    next_bar   None = the assumption above. For tests: the REAL next session, as
               {"pan_rows": {key: row}, "frames": {"DATA"|"real_etfs": {sym: {col: v}}},
                "hkd_rate": float}
    Returns {"r": engine result, "next_bar": "YYYY-MM-DD", "CAL": extended calendar,
             "ext": the extended inputs the engine ran on}.
    """
    import numpy as np
    import pandas as pd
    import v16_clean_engine as V16
    import v19_live_engine as V19
    import validate_v4_frontier as VF
    import macro_indicators_study as MI
    import v19_run as R

    T = len(CAL)
    D = CAL[-1]
    nd = next_weekday(D.date()) if next_date is None else dt.date.fromisoformat(str(next_date)[:10])
    ts = pd.Timestamp(nd)
    if ts <= D:
        raise ProjectionError(f"next session {nd} is not after the close {D.date()}")
    CAL_ext = CAL.append(pd.DatetimeIndex([ts]))

    # ---- price frames cut at tonight's close (no later bar can leak in)
    real_ext = {}
    for k, v in base["real_etfs"].items():
        if k == "HKD_RATE":
            continue
        real_ext[k] = _cut(v, D)
    hkd = base["real_etfs"]["HKD_RATE"]
    if len(hkd) != T:
        raise ProjectionError("HKD_RATE is not aligned to the calendar")
    rate = float(hkd.iloc[-1]) if next_bar is None else float(next_bar["hkd_rate"])
    real_ext["HKD_RATE"] = pd.concat([hkd, pd.Series([rate], index=pd.DatetimeIndex([ts]))])
    data_ext = {k: (_cut(v, D) if hasattr(v, "index") else v) for k, v in DATA.items()}
    for s in ("TBF", "USDU", "PDBC", "HKD=X", "BIL"):          # what run_canonical does
        data_ext[s] = real_ext[s]

    # ---- the next session's row for the sleeve ETFs (and, for tests, USD/JPY)
    srcs = {"real_etfs": real_ext, "DATA": data_ext}
    if next_bar is None:
        for sym, where in _engine_etf_sources().items():
            df = srcs[where][sym]
            srcs[where][sym] = _append_row(df, ts, _proxy_ohlc_row(df))
    else:
        for where, frames in (next_bar.get("frames") or {}).items():
            for sym, vals in frames.items():
                srcs[where][sym] = _append_row(srcs[where][sym], ts, vals)
    for s in ("TBF", "USDU", "PDBC", "HKD=X", "BIL"):
        data_ext[s] = real_ext[s]

    # ---- flags: the engine's own builders on the extended calendar
    saved = [(m, a, getattr(m, a)) for m in (MI, VF) for a in ("CAL", "DATA") if hasattr(m, a)]
    try:
        MI.CAL, MI.DATA, VF.CAL, VF.DATA = CAL_ext, data_ext, CAL_ext, data_ext
        IND_ext = MI.build_macro_indicators()
        ctry_ext = {m: VF.compute_v4_mtype_custom(data_ext[i], ci_thr=R.CTRY_CI_THR, er_thr=R.CTRY_ER_THR)
                    for m, i in COUNTRY_IDX.items()}
    finally:
        for m, a, v in saved:
            setattr(m, a, v)
    pb = {"mkts": P["mkts"]}
    for k in ("Close", "SMA50"):
        pb[k] = np.vstack([P[k], P[k][-1:]])
    pb["VALID"] = np.vstack([P["VALID"], np.zeros((1, P["VALID"].shape[1]), dtype=P["VALID"].dtype)])
    reg_ext = V16.compute_v16_regimes(pb, data_ext, real_ext, CAL_ext, IND_ext, ctry_ext)

    bad = []
    for k in ("M10_VIX_Stress", "M16_FRED_CPI_Hot"):
        if not _same(np.asarray(IND_ext[k])[:T], base["IND"][k]):
            bad.append(f"macro flag {k}")
    for k, v in base["v16_reg"].items():
        if not _same(np.asarray(reg_ext[k])[:T], v):
            bad.append(f"regime flag {k}")
    for m, v in base["ctry_mt"].items():
        if not _same(np.asarray(ctry_ext[m])[:T], v):
            bad.append(f"country type {m}")
    if not _same(real_ext["HKD_RATE"].to_numpy(float)[:T], hkd.to_numpy(float)):
        bad.append("USD/HKD")
    if bad:
        raise ProjectionError("the extended inputs rewrite tonight's history: " + ", ".join(bad))

    # ---- the stock panel plus one session
    rows = _phantom_panel_row(base["pan"]) if next_bar is None else next_bar["pan_rows"]
    pan_ext = _extend_panel(base["pan"], CAL_ext, rows)

    r = V19.run_v19_live_engine(
        pan_ext, data_ext, real_ext, CAL_ext, IND_ext, reg_ext, ctry_ext,
        start_hkd=V19.START_CAPITAL_HKD_V19, max_single_etf_wt=R.MAX_SINGLE_ETF_WT,
    )
    e0 = base["r"]["eq"].to_numpy(float)
    e1 = r["eq"].to_numpy(float)[:T]
    gap = float(np.max(np.abs(e1 - e0))) if len(e0) else 0.0
    if not (len(e1) == len(e0) and gap <= 1e-6):
        raise ProjectionError(f"the extended run's equity differs from tonight's by up to HK${gap:,.6f}")
    return {"r": r, "next_bar": nd.isoformat(), "CAL": CAL_ext,
            # the extended inputs, for own_facts.py: the same flags and prices this run read
            "ext": {"pan": pan_ext, "DATA": data_ext, "real": real_ext, "IND": IND_ext,
                    "reg": reg_ext, "ctry": ctry_ext}}


def _lot(tk: str, mkt: str) -> int:
    """The engine's get_lot() rule (v19_live_engine.py), for the book's information."""
    import v17_clean_engine as V17
    if tk in V17.CRYPTO_HKEX_SYMS:
        return 100
    if mkt == "US":
        return 1
    if mkt == "JP":
        return 100
    return int(V17.load_hk_board_lots()[tk])


def book_fields(base: dict, proj: dict, as_of: str) -> dict:
    """The additive book fields: decided_on_close, next_open, target_after_next_open,
    target_cash_pct and next_open_projection (schema stays v19_target_book/1)."""
    import numpy as np
    r0, r1 = base["r"], proj["r"]
    pan = base["pan"]
    nav = float(r1["eq"].iloc[-1])
    nb = proj["next_bar"]
    col = {t: j for j, t in enumerate(pan["tickers"])}
    atr_last = pan["ATR14"][-1]

    st0 = {h["tk"]: h for h in r0["open_holdings"]}
    st1 = {h["tk"]: h for h in r1["open_holdings"]}
    et0, et1 = r0["live_etfs"], r1["live_etfs"]
    exits = {t["tk"]: t["rs"] for t in r1["closed_trades"] if t["ex"] == nb}

    target = []
    for h in r1["open_holdings"]:
        tk = h["tk"]
        if tk in st0:
            stop = float(st0[tk]["st"])
            if h["rs"] == "OPEN(BE)" and st0[tk]["rs"] == "OPEN":      # break-even move at the open
                stop = max(stop, float(h["ep"]) * 1.005)
        else:                                                          # new entry: o_px - 4 x ATR
            stop = float(h["ep"]) - 4.0 * float(atr_last[col[tk]])
        target.append({"ticker": tk, "market": h["mk"], "kind": "stock",
                       "weight_pct": round(100.0 * float(h["cv"]) / nav, 4),
                       "stop": round(stop, 4), "last": round(float(h["xp"]), 4),
                       "ccy": MKT_TO_CCY[h["mk"]], "shares": int(h["sh"]), "lot": _lot(tk, h["mk"])})
    for sym, v in sorted(et1.items()):
        target.append({"ticker": sym, "market": "US", "kind": "etf",
                       "weight_pct": round(100.0 * float(v["hkd"]) / nav, 4),
                       "stop": None, "last": round(float(v["px_usd"]), 4), "ccy": "USD",
                       "shares": int(v["sh"]), "lot": 1})
    cash_pct = round(100.0 - sum(t["weight_pct"] for t in target), 4)
    sim_cash_pct = 100.0 * float(r1["live_cash_hkd"]) / nav
    if abs(sim_cash_pct - cash_pct) > 0.05:
        raise ProjectionError(f"after-open weights + cash = {100 - cash_pct + sim_cash_pct:.3f}%, not 100%")

    acts = []
    for tk in sorted(set(st0) | set(st1)):
        a, b = st0.get(tk), st1.get(tk)
        if a and not b:
            acts.append({"ticker": tk, "kind": "stock", "action": "SELL",
                         "reason": REASONS.get(exits.get(tk, ""), exits.get(tk) or "exit")})
        elif b and not a:
            acts.append({"ticker": tk, "kind": "stock", "action": "BUY",
                         "reason": f"entry signal {b['sg']}"})
        elif b["sh"] < a["sh"]:
            acts.append({"ticker": tk, "kind": "stock", "action": "TRIM",
                         "reason": "stock-weight shield trim"})
        elif b["sh"] > a["sh"]:
            pyr = b["sg"].endswith("+PYR") and not a["sg"].endswith("+PYR")
            acts.append({"ticker": tk, "kind": "stock", "action": "ADD",
                         "reason": "pyramid add (+1.5 ATR)" if pyr else "re-expand a trimmed winner"})
    for sym in sorted(set(et0) | set(et1)):
        a, b = (et0.get(sym) or {}).get("sh", 0), (et1.get(sym) or {}).get("sh", 0)
        if a == b:
            continue
        act = "SELL" if b == 0 else "BUY" if a == 0 else "TRIM" if b < a else "ADD"
        acts.append({"ticker": sym, "kind": "etf", "action": act, "reason": "ETF sleeve rebalance"})
    order = {"SELL": 0, "TRIM": 1, "ADD": 2, "BUY": 3}
    # V19's own priority among its entries: the engine queues candidates by this score,
    # highest first (v19_live_engine.py step 6: sc = mom + 0.5 * m20 + 0.05 if D3), and
    # fills them in that order at the open. The planner spends short cash in the same order.
    score = {}
    for a in acts:
        if a["action"] == "BUY" and a["kind"] == "stock" and a["ticker"] in col:
            j = col[a["ticker"]]
            mom = float(pan["MOM90"][-1, j])
            m20 = float(pan["MOM20"][-1, j]) if np.isfinite(pan["MOM20"][-1, j]) else 0.0
            score[a["ticker"]] = (mom + 0.5 * m20 + (0.05 if bool(pan["SIG_D3"][-1, j]) else 0.0), j)
    acts.sort(key=lambda x: (order[x["action"]], 0 if x["kind"] == "stock" else 1,
                             tuple(-v for v in score.get(x["ticker"], (0.0, 0))), x["ticker"]))
    k = 0
    for a in acts:
        if a["ticker"] in score and a["action"] == "BUY" and a["kind"] == "stock":
            k += 1
            a["priority"] = k

    return {
        "decided_on_close": as_of,
        "next_open": acts,
        "target_after_next_open": target,
        "target_cash_pct": cash_pct,
        "next_open_projection": {
            "next_bar": nb,
            "sim_nav_at_close_hkd": round(float(r0["eq"].iloc[-1]), 2),
            "sim_nav_after_open_hkd": round(nav, 2),
            "history_identical": True,
            "method": METHOD,
            "assumes": ASSUMES,
        },
    }
