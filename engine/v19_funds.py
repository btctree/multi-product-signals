"""V19's funds on the dashboard: a card for each fund V19-Cap30-Live can hold.

The owner, 16 Dec 2026: "can the position cards build?" V19's ETF sleeve (GLD, SLV,
PDBC, TLT, USDU, QQQ, SMH, XLK, TBF, BIL, SHY) and its two HK crypto ETFs (3042.HK,
3046.HK) had no card, or - the seven already in the monitoring universe - a D3+E1
stock card that says nothing true about a fund V19 holds. This builds one card per
fund from data/v19_funds.json: what the fund is (name, issuer, one line from its own
page), its role and cap in V19, and its price history for the chart. Its weight in
V19's book is read by the page from data/v19_target_book.json, the Actions tab's copy.

What it writes (called from build_dashboard.main, DISPLAY ONLY):
  docs/funds/<safe>.json    {sym, name, market, kind: "v19_fund", generated_at,
                             prices, sma200, fund}
  data.json "v19_funds"     {sym: fund}, and one Search-tab row per fund
                            ("fund": true; a universe fund keeps its own row and
                            D3+E1 action, shown only while D3+E1 is live)

Why a folder of its own, not docs/products/: the bot reads products/<safe>.json for
its exits (ib_bot PRODUCTS_URL - the D3+E1 exit loop and V19's stops-only pass). A
card there for TBF would change what the bot can do with a TBF holding; a file in
docs/funds/ it never asks for changes nothing. The seven funds already in the
universe keep their products/ card exactly as before; while V19 is the live model the
page draws the fund card for them instead (with D3+E1 live, the page is as before).

Never raises into the build: build_dashboard wraps the call, a bad facts file is
"no fund cards" with a warning, and one fund with no prices is a card without a
chart, never a lost build.
"""
import json
import math
from pathlib import Path

SCHEMA = "v19_funds/1"
# V19's own lists (engine/v19_runtime/v17_clean_engine.py MS_UNI_V17, IDLE_UNI_V17,
# MULTI_ETFS_V17, CRYPTO_HKEX_SYMS; v19_live_engine.py CASH_ETF_V19, ALL_ETFS_V19 and
# the TBF rule of its step 5). engine/test_v19_funds.py checks every fund's sleeves
# against those lines, so a change to the engine fails a test instead of leaving a
# card that describes another model.
SLEEVES = ("defensive", "idle", "inflation_hedge", "cash", "stock_book", "listed_only")
GROUPS = ("ETF", "BOND", "MACRO")
CCYS = ("USD", "HKD")
# V19-Cap30-Live's caps (v19_live_engine.run_v19_live_engine defaults):
# max_single_etf_wt 0.30 on every non-cash ETF, max_single_wt 0.20 on a stock-book name.
SLEEVE_CAP_PCT = 30
STOCK_CAP_PCT = 20

ROLE = {
    "defensive": ("Defensive sleeve: when V19 cuts its stock allowance below 85% (volatility, "
                  "stress or inflation signals) or holds TBF, it buys up to three of GLD, SLV, "
                  "PDBC, TLT, TBF and USDU whose blend of 20- and 60-day returns is positive and "
                  "that close above their 50-day average, sized by their volatility; the rest "
                  "goes to BIL."),
    "idle": ("Idle sleeve: in calm markets, money the stock book does not use goes into the "
             "top two of QQQ, SMH, XLK, GLD, SLV, PDBC and TLT by 60-day return per unit of "
             "volatility (only those above their 100-day average); the rest goes to BIL."),
    "inflation_hedge": ("Inflation hedge: when US inflation runs hot (V19's CPI signal) and TLT "
                        "closes below its 200-day average, V19 holds TBF at up to 30% of its "
                        "money, and never holds TLT beside it."),
    "cash": "Cash fund: whatever the sleeves leave unallocated is parked here.",
    # v19_live_engine step 6 (review 2026-12-16): a stock-book buy needs the original model's
    # own breakout (D3) or dip (E) signal - V17 builds SIG_D3 / SIG_E for these funds with the
    # same functions as for the stocks - and 90-day momentum of at least +12%; the position
    # then sells at its stop or after 180 bars.
    "stock_book": ("Stock book: V19 can buy it like a stock (one of up to 10 names) on the "
                   "original model's breakout (D3) or dip (E) signal, when its 90-day momentum "
                   "is at least +12%, and sells it at its cut-loss or after 180 trading days."),
    "listed_only": ("Listed among V19's funds, but no V19 rule gives it a weight; if it were "
                    "ever held, it would be among the first sold to pay for a buy."),
}
SHORT = {"defensive": "defensive sleeve", "idle": "idle sleeve",
         "inflation_hedge": "inflation hedge", "cash": "cash fund",
         "stock_book": "stock book", "listed_only": "no weight"}


def _sleeve_fund(sleeves):
    return any(s in sleeves for s in ("defensive", "idle", "inflation_hedge"))


def role_text(sleeves):
    """V19's rules for this fund, one sentence per role, in SLEEVES order."""
    return " ".join(ROLE[s] for s in SLEEVES if s in sleeves)


def role_short(sleeves):
    return " + ".join(SHORT[s] for s in SLEEVES if s in sleeves)


def cap_pct(sleeves):
    """The largest share of V19's money the fund may reach under V19's caps, or None
    (BIL is V19's cash; SHY gets no weight)."""
    if _sleeve_fund(sleeves):
        return SLEEVE_CAP_PCT
    if "stock_book" in sleeves:
        return STOCK_CAP_PCT
    return None


# The sleeve cap as V19 runs it (v19_live_engine step 5, review 2026-12-16): a target or a buy
# never above 30% of its money (t_val = min(..., max_single_etf_wt)), but a holding is trimmed
# for the cap only once a rise carries it above 32% (need_cap_trim: max_single_etf_wt + 0.02) -
# so a book can show a sleeve fund a little over 30% (TBF 32.36% on 15 Dec).
SLEEVE_TRIM_PCT = SLEEVE_CAP_PCT + 2


def cap_text(sleeves):
    sl, st = _sleeve_fund(sleeves), "stock_book" in sleeves
    if sl and st:
        return ("As a sleeve fund, bought up to %d%% of V19's money; a rise can carry it past "
                "that, and V19 trims it back once it is above %d%%. Bought in the stock book, "
                "up to 10%% (one of 10 slots), one later add never past %d%%."
                % (SLEEVE_CAP_PCT, SLEEVE_TRIM_PCT, STOCK_CAP_PCT))
    if sl:
        return ("Bought up to %d%% of V19's money; a rise can carry it past that, and V19 trims "
                "it back once it is above %d%%." % (SLEEVE_CAP_PCT, SLEEVE_TRIM_PCT))
    if st:
        return ("A buy is up to 10%% of V19's money (one of 10 slots); one later add, never "
                "past %d%%. A rise in its price is not trimmed on its own (V19 trims its whole "
                "stock book only when stocks together run above their allowance)." % STOCK_CAP_PCT)
    if "cash" in sleeves:
        return "No cap: it is where V19 keeps its cash."
    return "No cap: V19 gives it no weight."


def cap_short(sleeves):
    """The cap on a position card's fund line: the sleeve cap, and the stock book's 20% beside
    it for a fund V19 can hold either way (GLD in the stock book is capped at 20%, not 30%)."""
    sl, st = _sleeve_fund(sleeves), "stock_book" in sleeves
    if sl and st:
        return "cap %d%%, %d%% in the stock book" % (SLEEVE_CAP_PCT, STOCK_CAP_PCT)
    if sl:
        return "cap %d%%" % SLEEVE_CAP_PCT
    if st:
        return "cap %d%%" % STOCK_CAP_PCT
    return None


def _text(v, n=400):
    return isinstance(v, str) and 0 < len(v.strip()) <= n


def load_funds(path):
    """data/v19_funds.json as {sym: fund dict with role, cap and short role added}, or
    {} when the file is absent or anything in it is off (the build then goes out with
    no fund cards, and says why). Never raises."""
    try:
        j = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as e:
        print("::warning::%s unreadable (%s) - no V19 fund cards" % (path, type(e).__name__))
        return {}
    try:
        if not isinstance(j, dict) or j.get("schema") != SCHEMA or not isinstance(j.get("funds"), dict):
            raise ValueError("not a %s file" % SCHEMA)
        out = {}
        for sym, f in j["funds"].items():
            if not (isinstance(sym, str) and sym.strip() == sym and 0 < len(sym) <= 12):
                raise ValueError("bad symbol %r" % (sym,))
            if not isinstance(f, dict):
                raise ValueError("%s: not an object" % sym)
            for k in ("name", "issuer", "what"):
                if not _text(f.get(k)):
                    raise ValueError("%s: no %s" % (sym, k))
            src = f.get("source")
            if not (isinstance(src, str) and src.startswith("https://") and len(src) < 300):
                raise ValueError("%s: source must be an https link" % sym)
            if f.get("group") not in GROUPS or f.get("ccy") not in CCYS:
                raise ValueError("%s: group/ccy" % sym)
            sl = f.get("sleeves")
            if not (isinstance(sl, list) and sl and all(s in SLEEVES for s in sl)
                    and len(set(sl)) == len(sl)):
                raise ValueError("%s: sleeves %r" % (sym, sl))
            out[sym] = {"name": f["name"].strip(), "issuer": f["issuer"].strip(),
                        "what": f["what"].strip(), "source": src, "group": f["group"],
                        "ccy": f["ccy"], "sleeves": [s for s in SLEEVES if s in sl],
                        "role": role_text(sl), "role_short": role_short(sl),
                        "cap": cap_text(sl), "cap_pct": cap_pct(sl), "cap_short": cap_short(sl)}
        return out
    except Exception as e:
        print("::warning::%s rejected (%s) - no V19 fund cards" % (path, e))
        return {}


def price_series(df, n=500):
    """[[date, close]] and [[date, 200-day average]], the last n of each - exactly what
    build_dashboard writes for a product card, so the page's chart code reads both."""
    close = df["Close"].dropna()
    prices = [[d.strftime("%Y-%m-%d"), round(float(v), 4)] for d, v in close.tail(n).items()
              if math.isfinite(float(v))]
    sma = close.rolling(200).mean().dropna().tail(n)
    s200 = [[d.strftime("%Y-%m-%d"), round(float(v), 4)] for d, v in sma.items()]
    return prices, s200


def build_fund_cards(funds, data, fetch, stamp, out_dir, safe_name, market_of=None):
    """One docs/funds/<safe>.json per fund and its Search row. `data` is the build's
    price frames (the seven universe funds are already there); `fetch(sym)` returns a
    frame or None for the rest (data_fetch.fetch_one). Returns (rows, payload): the
    rows go into data.json "index", payload is data.json "v19_funds".

    A fund whose prices cannot be had still gets its row and its facts (price None,
    "chart": false); the page then shows the card without a chart. Never raises for
    one fund: each is tried on its own."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, payload = [], {}
    for sym, f in funds.items():
        group = f["group"]
        if market_of is not None:
            try:
                m = market_of(sym)
                if m in GROUPS:          # a fund the universe already groups: its own group
                    group = m
            except Exception:
                pass
        df = data.get(sym) if isinstance(data, dict) else None
        if df is None:
            try:
                df = fetch(sym)
            except Exception as e:
                print("  ! V19 fund %s: no prices (%s)" % (sym, type(e).__name__))
                df = None
        prices, s200 = [], []
        if df is not None:
            try:
                prices, s200 = price_series(df)
            except Exception as e:
                print("  ! V19 fund %s: prices unusable (%s)" % (sym, type(e).__name__))
                prices, s200 = [], []
        last = prices[-1] if prices else None
        fund = dict(f, group=group, last_close=last[0] if last else None, chart=bool(prices))
        payload[sym] = fund
        rows.append({"sym": sym, "name": f["name"], "market": group, "action": "",
                     "regime": None, "price": last[1] if last else None, "fund": True})
        try:
            (out_dir / ("%s.json" % safe_name(sym))).write_text(json.dumps(
                {"sym": sym, "name": f["name"], "market": group, "kind": "v19_fund",
                 "generated_at": stamp, "prices": prices, "sma200": s200, "fund": fund}))
        except Exception as e:
            print("  ! V19 fund %s: card not written (%s)" % (sym, type(e).__name__))
    return rows, payload


def merge_index(index, fund_rows):
    """The Search list: the universe's rows, a fund among them marked "fund": true and
    "universe": true (the Actions tab's per-market count still counts it), V19's other funds
    added. A universe fund keeps its own row - name, D3+E1 action, regime, price - so the page
    shows it exactly as before while D3+E1 is the live model (review 2026-12-16); with V19 live
    the page shows the fund pill and card instead."""
    by = {r["sym"]: r for r in fund_rows}
    out = []
    for r in index:
        if r.get("sym") in by:
            by.pop(r["sym"])
            out.append(dict(r, fund=True, universe=True))
        else:
            out.append(r)
    return out + list(by.values())
