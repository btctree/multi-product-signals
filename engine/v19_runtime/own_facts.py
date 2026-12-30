"""V19's market facts for one evening: everything V19's rules read that does not depend on
whose account it is. The bot (execution/v19_own.py) applies the rules to its OWN cash and
holdings with these; the model from 2015 goes on as a shadow (owner, 20 Dec 2026).

Why: the bot used to copy the model's holdings as percentages. The model is many times the
account, so most copied positions are smaller than one board lot, and Yahoo's rewritten old
prices change what the model "holds" from one night to the next. V19's signals, volatility
and market flags barely move with such a rewrite; the holdings it replays do.

FactsSource reads the same arrays the engine reads (v19_live_engine.run_v19_live_engine) and
never the model's holdings. at(i) is the evening before bar i: prices up to bar i-1, and the
market flags of bar i (they are built one day behind, so they are known then). The signal
and fund-score lines below repeat the engine's own; prove_own_account.py runs the bot's rules
against the engine order for order, so a difference cannot pass.

The result is plain JSON. Prices carry 12 significant digits."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

SCHEMA = "v19_own_facts/1"
BARS = 8               # sessions of closes and ATR: the bot can be down this long and catch up
SIGNAL_LOOKBACK = 200  # a stock signalled within it may still be held (V19 sells after 180 bars)


def _r(x):
    x = float(x)
    return float(f"{x:.12g}") if math.isfinite(x) else None


class FactsSource:
    def __init__(self, pan, DATA, real_etfs, CAL, IND, reg, ctry_mt):
        import v17_clean_engine as V17
        import v19_live_engine as V19
        self.V17, self.V19 = V17, V19
        self.CAL, self.pan, self.ctry = CAL, pan, ctry_mt
        self.VALID, self.Close, self.ATR = pan["VALID"], pan["Close"], pan["ATR14"]
        self.MOM90 = pan["MOM90"]
        self.MOM20 = pan["MOM20"] if "MOM20" in pan else V17.compute_native_mom20(self.Close, self.VALID)
        self.D3, self.E = pan["SIG_D3"], pan["SIG_E"]
        self.tickers, self.mkts = pan["tickers"], pan["mkts"]
        self.hk_lots = V17.load_hk_board_lots()
        self.usd = real_etfs["HKD_RATE"].to_numpy(float)
        s = DATA["USDJPY=X"]["Close"].reindex(CAL).ffill() if "USDJPY=X" in DATA else pd.Series(145.0, index=CAL)
        self.jpy = self.usd / np.maximum(50.0, s.fillna(120.0).to_numpy(float))
        raw = {k: (real_etfs[k] if k in ("PDBC", "TBF", "USDU", "BIL") else DATA[k]) for k in V19.ALL_ETFS_V19}
        self.etf_c = {k: v["Close"].reindex(CAL).ffill().to_numpy(float) for k, v in raw.items()}
        etf_o = {k: v["Open"].reindex(CAL).ffill().to_numpy(float) for k, v in raw.items()}
        self.etf_valid = {k: np.isfinite(self.etf_c[k]) & np.isfinite(etf_o[k]) & (self.etf_c[k] > 0)
                          & (etf_o[k] > 0) for k in raw}
        self.ms, self.ms_vol, self.idle = {}, {}, {}
        for sym in V19.MS_UNI_V19:
            c = pd.Series(self.etf_c[sym])
            m = (0.50 * c.pct_change(20) + 0.50 * c.pct_change(60)).fillna(-1.0)
            above = (c > c.rolling(50).mean()).fillna(False)
            v20 = (c.pct_change().rolling(20).std() * np.sqrt(252.0)).fillna(0.15).clip(0.05, 1.0)
            self.ms[sym] = np.where((m > 0.0) & above & self.etf_valid[sym], m / v20, -1.0)
            self.ms_vol[sym] = v20.to_numpy()
        for sym in V19.IDLE_UNI_V19:
            c = pd.Series(self.etf_c[sym])
            m60 = c.pct_change(60).fillna(-1.0)
            above = (c > c.rolling(100).mean()).fillna(False)
            v20 = (c.pct_change().rolling(20).std() * np.sqrt(252.0)).fillna(0.18).clip(0.05, 1.0)
            self.idle[sym] = np.where((m60 > 0.0) & above & self.etf_valid[sym], m60 / v20, -1.0)
        self.vix = np.asarray(IND["M10_VIX_Stress"], dtype=bool)
        self.cpi = np.asarray(IND["M16_FRED_CPI_Hot"], dtype=bool)
        self.tlt200 = pd.Series(self.etf_c["TLT"]).rolling(200).mean().to_numpy()
        self.liq, self.t6, self.crack, self.stress = reg["liq"], reg["t6"], reg["crack"], reg["stress"]

    def lot(self, j):
        tk, m = self.tickers[j], self.mkts[j]
        if tk in self.V17.CRYPTO_HKEX_SYMS or m == "JP":
            return 100
        return 1 if m == "US" else int(self.hk_lots[tk])

    def flags(self, i):
        """What bar i's stock limit is made of, before the account's own volatility."""
        cpi = 0.35 if (self.cpi[i] and np.isfinite(self.tlt200[i - 1])
                       and self.etf_c["TLT"][i - 1] < self.tlt200[i - 1]) else 0.0
        w = ((0.50 if self.vix[i] else 1.0) * (0.65 if self.liq[i] else 1.0)
             * (0.65 if self.t6[i] else 1.0) * (0.55 if self.crack[i] else 1.0))
        if cpi > 0:
            w *= (1.0 - cpi)
        return bool(self.stress[i]), cpi, float(w)

    def cands(self, s):
        """V19's signals at the close of bar s, best first (engine step 6)."""
        out = []
        for j in np.flatnonzero(self.VALID[s] & (self.D3[s].astype(bool) | self.E[s].astype(bool))):
            m, tk = self.mkts[j], self.tickers[j]
            mom = self.MOM90[s, j]
            if m == "EU" or not (np.isfinite(mom) and mom >= 0.12):
                continue
            mt = int(self.ctry[m][s]) if m in self.ctry else 1
            if tk not in ("3042.HK", "3046.HK", "GLD", "SLV", "GDX", "PDBC", "XLE"):
                if mt in (3, 6):
                    continue
                sz = 0.50 if mt == 4 else 1.0
            else:
                sz = 1.0
            m20 = self.MOM20[s, j] if np.isfinite(self.MOM20[s, j]) else 0.0
            d3 = bool(self.D3[s, j])
            out.append((mom + 0.5 * m20 + (0.05 if d3 else 0.0), int(j), sz, "D3-Brk" if d3 else "E-Dip"))
        out.sort(reverse=True)
        return out

    def at(self, i, names=None):
        """The facts for planning bar i's open, from the close of bar i-1. names: the stocks
        to carry prices for (default: every stock signalled lately)."""
        s, b0 = i - 1, max(0, i - BARS)
        if names is None:
            lo = max(0, i - SIGNAL_LOOKBACK)
            sig = (self.D3[lo:i].astype(bool) | self.E[lo:i].astype(bool)).any(axis=0)
            names = [int(j) for j in np.flatnonzero(sig) if self.mkts[j] != "EU"]
        stress, cpi, w = self.flags(i)
        cands = [{"tk": self.tickers[j], "mk": self.mkts[j], "lot": self.lot(j), "score": _r(sc),
                  "atr": _r(self.ATR[s, j]), "px": _r(self.Close[s, j]), "sz": sz, "sig": lab}
                 for sc, j, sz, lab in self.cands(s)]
        px = {}
        for j in names:
            ok = self.VALID[b0:i, j]
            if not ok.any():
                continue
            px[self.tickers[j]] = {
                "mk": self.mkts[j], "lot": self.lot(j),
                "c": [_r(c) if v else None for c, v in zip(self.Close[b0:i, j], ok)],
                "a": [_r(a) if v else None for a, v in zip(self.ATR[b0:i, j], ok)]}
        ets = list(self.V19.ALL_ETFS_V19)
        return {
            "schema": SCHEMA, "bar": int(i), "close": str(self.CAL[s].date()),
            "dates": [str(d.date()) for d in self.CAL[b0:i]],
            "fx": {"USD": [_r(x) for x in self.usd[b0:i]], "JPY": [_r(x) for x in self.jpy[b0:i]]},
            "mt": {m: [int(x) for x in np.asarray(v)[b0:i]] for m, v in self.ctry.items()},
            "stress": stress, "cpi_cut": cpi, "w_market": w,
            "funds": {k: [_r(x) if v else None for x, v in zip(self.etf_c[k][b0:i], self.etf_valid[k][b0:i])]
                      for k in ets},
            "def_score": {k: _r(v[s]) for k, v in self.ms.items()},
            "def_vol": {k: _r(v[s]) for k, v in self.ms_vol.items()},
            "idle_score": {k: _r(v[s]) for k, v in self.idle.items()},
            "cands": cands, "px": px}

    def seed(self, eq, i):
        """Where the model's own sizing memory stands before bar i. An account starts from
        it (as in the own-account test) until it has 20 days of returns of its own."""
        eq = np.asarray(eq, float)
        vt, prev_def = 1.0, False
        ret = np.full(len(eq), np.nan)
        ret[1:] = eq[1:] / eq[:-1] - 1.0
        for k in range(205, i):
            rw = ret[k - 20:k]
            pv = float(np.std(rw, ddof=1) * np.sqrt(252.0))
            st, cpi, w = self.flags(k)
            raw = float(np.clip((0.18 if st else 0.34) / max(0.05, pv), 0.40 if st else 0.80, 1.0))
            if abs(raw - vt) >= 0.08:
                vt = raw
            prev_def = (max(0.25 * (1.0 - cpi), vt * w) < 0.85) or min(0.30, cpi) > 0
        return {"vt_w": _r(vt), "was_defensive": bool(prev_def), "returns": [_r(x) for x in ret[i - 20:i]]}


def account_names(repo):
    """Every stock the live account holds or may be handed, as the repo shows it at build time:
    the bot's published holdings (data/bot_state.json), its memory (data/bot_internal_state.json:
    the map, the stored positions, V19's own records) and execution/adopt.json. A holding outside
    the recent signals is then priced too, instead of being left to its stored stop (review 21 Dec
    2026). Yahoo names, or IB symbols for adopt.json; a file that cannot be read adds nothing."""
    import json
    from pathlib import Path
    out = set()

    def read(rel):
        try:
            return json.loads((Path(repo) / rel).read_text(encoding="utf-8"))
        except Exception:
            return None
    b = read("data/bot_state.json") or {}
    for p in b.get("positions") or []:
        if isinstance(p, dict) and p.get("symbol"):
            out.add(str(p["symbol"]))
    st = (read("data/bot_internal_state.json") or {}).get("state") or {}
    if isinstance(st, dict):
        out.update(str(v) for v in (st.get("map") or {}).values())
        out.update(str(k) for k in (st.get("pos") or {}))
        own = st.get("_v19_own") if isinstance(st.get("_v19_own"), dict) else {}
        for k in ("stk", "funds", "intent"):
            out.update(str(s) for s in (own.get(k) or {}))
    for a in (read("execution/adopt.json") or {}).get("adopt") or []:
        if isinstance(a, dict) and a.get("symbol"):
            out.add(str(a["symbol"]))
    return out


def _panel_names(tickers, names):
    """The panel tickers among `names`; an IB symbol (MSFT, 7203, 700) matches its Yahoo name."""
    have, out = set(tickers), set()
    for n in names or ():
        n = str(n).strip().upper()
        for t in (n, n + ".T", n.zfill(4) + ".HK" if n.isdigit() else None):
            if t and t in have:
                out.add(t)
                break
    return out


def _rsi3_last(c: np.ndarray) -> float | None:
    """Wilder RSI(3) on a ticker's native valid closes (matches indicators.rsi)."""
    if len(c) < 5:
        return None
    s = pd.Series(c[-60:], dtype=float)
    d = s.diff()
    up = d.clip(lower=0.0).ewm(alpha=1.0 / 3.0, adjust=False).mean()
    dn = (-d.clip(upper=0.0)).ewm(alpha=1.0 / 3.0, adjust=False).mean()
    u, v = float(up.iloc[-1]), float(dn.iloc[-1])
    if not (math.isfinite(u) and math.isfinite(v)):
        return None
    if v <= 0.0:
        return 100.0 if u > 0.0 else 50.0
    return 100.0 - 100.0 / (1.0 + u / v)


def upcoming_watch(proj, country_idx: dict) -> dict:
    """Read-only summary of market gates and the closest near-entry stocks at this close.

    Used only by execution/daily_signal.py for the Telegram Next Entry Watch block; the
    trading bot (ib_bot.py / v19_own.py) never reads this field.
    """
    import v17_clean_engine as V17
    x = proj["ext"]
    CAL = proj["CAL"]
    T = len(CAL) - 1
    s = T - 1
    pan, DATA, real, ctry = x["pan"], x["DATA"], x["real"], x["ctry"]
    VALID, Close, ATR, MOM90 = pan["VALID"], pan["Close"], pan["ATR14"], pan["MOM90"]
    SMA50 = pan.get("SMA50")
    SMA200 = pan.get("SMA200")
    tickers, mkts = pan["tickers"], pan["mkts"]
    hk_lots = V17.load_hk_board_lots()

    usd_arr = real["HKD_RATE"].to_numpy(float)
    usd_hkd = float(usd_arr[s])
    jpy_ser = DATA["USDJPY=X"]["Close"].reindex(CAL).ffill() if "USDJPY=X" in DATA else pd.Series(145.0, index=CAL)
    usdjpy = float(jpy_ser.fillna(120.0).to_numpy(float)[s])
    jpy_hkd = usd_hkd / max(50.0, usdjpy)
    fx_map = {"US": usd_hkd, "JP": jpy_hkd, "HK": 1.0}
    ccy_map = {"US": "USD", "JP": "JPY", "HK": "HKD"}

    markets = {}
    cal_hist = CAL[:T]
    for m in ("US", "JP", "HK"):
        mt = int(np.asarray(ctry[m])[s]) if m in ctry else 1
        info = {"mt": mt}
        idx_sym = (country_idx or {}).get(m)
        if idx_sym and idx_sym in DATA:
            ic = DATA[idx_sym]["Close"].reindex(cal_hist).ffill().dropna()
            if len(ic) >= 200:
                last_c = float(ic.iloc[-1])
                s200 = float(ic.rolling(200).mean().iloc[-1])
                e50 = float(ic.ewm(span=50, adjust=False).mean().iloc[-1])
                if math.isfinite(s200) and s200 > 0 and math.isfinite(e50):
                    info["vs200_pct"] = round((last_c / s200 - 1.0) * 100.0, 2)
                    info["e50_vs200_pct"] = round((e50 / s200 - 1.0) * 100.0, 2)
        markets[m] = info

    cands, on_deck = [], []
    for j in range(len(tickers)):
        m, tk = mkts[j], tickers[j]
        if m not in ("US", "JP", "HK") or not VALID[s, j]:
            continue
        c = float(Close[s, j])
        atr = float(ATR[s, j])
        m90 = float(MOM90[s, j])
        if not (math.isfinite(c) and c > 0 and math.isfinite(atr) and math.isfinite(m90)):
            continue
        if m90 < 0.24 or (atr / c) <= 0.012:
            continue
        s50 = float(SMA50[s, j]) if SMA50 is not None else float("nan")
        s200 = float(SMA200[s, j]) if SMA200 is not None else float("nan")
        vi = np.flatnonzero(VALID[:T, j])
        if len(vi) < 200:
            continue
        c_nat = Close[vi, j].astype(float)
        if not math.isfinite(s50):
            s50 = float(np.mean(c_nat[-50:]))
        if not math.isfinite(s200):
            s200 = float(np.mean(c_nat[-200:]))
        if not (c > s200 and s50 > s200):
            continue
        hi52 = float(np.max(c_nat[-252:]))
        if not (math.isfinite(hi52) and hi52 > 0):
            continue
        pct_hi52 = round(c / hi52 * 100.0, 1)
        r3 = _rsi3_last(c_nat)
        if r3 is None:
            continue
        lot = 1 if m == "US" else (100 if (m == "JP" or tk in V17.CRYPTO_HKEX_SYMS) else int(hk_lots.get(tk, 0)))
        if lot <= 0:
            continue
        row = {
            "tk": tk, "mk": m, "ccy": ccy_map[m], "px": round(c, 4 if c < 10 else 2),
            "lot": int(lot), "lot_hkd": round(lot * c * fx_map[m], 2),
            "rsi3": round(r3, 1), "pct_hi52": pct_hi52, "mom90_pct": round(m90 * 100.0, 1),
        }
        if m90 > 0.30 and pct_hi52 >= 85.0:
            cands.append(row)
        elif 0.24 <= m90 <= 0.30 and pct_hi52 >= 88.0 and r3 < 40.0:
            on_deck.append(row)

    cands.sort(key=lambda r: (r["rsi3"], -r["mom90_pct"]))
    on_deck.sort(key=lambda r: (-r["mom90_pct"], r["rsi3"]))
    bar = int(T)
    rem = 0 if (bar % 15 == 0) else ((((bar // 15) + 1) * 15) - bar)
    return {
        "schema": "v19_upcoming_watch/1",
        "as_of": str(CAL[s].date()),
        "bar": bar,
        "next_rebal_bars": int(rem),
        "fx": {"USD": round(usd_hkd, 4), "JPY": round(jpy_hkd, 6), "HKD": 1.0},
        "markets": markets,
        "candidates": cands[:25],
        "on_deck": on_deck[:6],
    }


def from_projection(base, proj, extra=()):
    """The book's "own_facts": from the run extended one session past tonight's close.
    extra: names the live account holds (account_names) - priced whatever V19 signalled."""
    x = proj["ext"]
    f = FactsSource(x["pan"], x["DATA"], x["real"], proj["CAL"], x["IND"], x["reg"], x["ctry"])
    T = len(proj["CAL"]) - 1
    held = {h["tk"] for h in base["r"]["open_holdings"]} | _panel_names(f.tickers, extra)
    lo = max(0, T - SIGNAL_LOOKBACK)
    sig = (f.D3[lo:T].astype(bool) | f.E[lo:T].astype(bool)).any(axis=0)
    names = [j for j in range(len(f.tickers)) if f.mkts[j] != "EU" and (sig[j] or f.tickers[j] in held)]
    out = f.at(T, names)
    out["seed"] = f.seed(base["r"]["eq"].to_numpy(float), T)
    return out
