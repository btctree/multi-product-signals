"""V19's order planner: turn the V19 target book into the orders the bot should send.

HOW THE BOT CALLS plan_v19 (builder B: this is the whole interface)
-------------------------------------------------------------------
    import v19_adapter
    plan = v19_adapter.plan_v19(
        book,                       # data/v19_target_book.json, parsed (schema v19_target_book/1)
        positions={"COP": 9, "9843.T": 100},      # yahoo symbol -> qty, BOT-MANAGED only
        prices={"COP": {"px": 128.4, "ccy": "USD"},          # fresh quote, else the book's last;
                "9843.T": {"px": 3410.0, "ccy": "JPY", "close": 3410.0}},   # "close" optional
        fx_to_hkd={"HKD": 1.0, "USD": 7.78, "JPY": 0.0505, "EUR": 9.1},
        trading_nav_hkd=199_000.0,  # managed holdings + the bot's spendable cash, in HKD
        working=[{"symbol": "COP", "action": "BUY", "qty": 9}],   # open orders at the broker
        managed={"COP", "9843.T"},  # symbols the bot manages (own buys + adopt.json)
        settled_close="2026-12-14", # latest settled US close (NY date) by the bot's clock; None = unknown
        now_utc="2026-12-14T23:35:00Z",
        blocked={"HAS"},            # optional: symbols the owner sold by phone - never bought back
        spendable_hkd=78_000.0)     # optional: cash this run can spend on BUYs (None = do not cut)
    plan == {"ok": True, "refused": None, "stale": False, "book_as_of": "2026-12-14",
             "trading_nav_hkd": 199000.0,
             "orders": [{"symbol", "action": "SELL"|"BUY", "qty": int, "ccy", "px_local",
                         "est_hkd", "max_hkd", "min_hkd", "min_qty", "lot",
                         "kind": "exit"|"trim"|"entry"|"add", "reason"}, ...],
             "skips": [{"symbol", "reason"}, ...], "targets": [{...per symbol...}],
             "summary": {...}, "settled_close": ..., "planned_at": now_utc}

  * ok False  -> "refused" says why and "orders" is EMPTY. Send nothing.
  * stale True (book.as_of_bar != settled_close, or settled_close None) -> no BUY at all;
    the only orders are SELLs of managed stocks whose last close ("close" if given, else
    "px") is at or below V19's stop in the last book.
  * Send each order as today: SELL market at the next open; BUY a DAY limit at quote x 1.005
    on lots/ticks behind the quote guard. Refuse any BUY whose value at the limit is above
    its "max_hkd" (= est_hkd x 1.01) - this replaces the HK$50k cap. "lot" is the board lot
    the qty is already a multiple of (exits sell the whole holding, odd lots included).
  * ORDER = PRIORITY. SELLs first; then BUYs in V19's own order when cash is short (the
    engine's order within a bar): stock adds, then stock entries (V19's score order, then
    catch-ups by weight), then the ETF sleeve (GLD SLV PDBC TLT TBF USDU QQQ SMH XLK BIL SHY).
    Fund them in list order. If your funding clamp cuts a BUY, send it only if the cut qty is
    >= its "min_qty" (value >= "min_hkd" = max(one lot, 20 x the minimum commission));
    otherwise skip it - it waits for the next run. Pass spendable_hkd and the plan does this
    cutting itself (allocating est x 1.01 per order, in the same order).
  * blocked: symbols the owner sold by phone. plan_v19 never BUYs them (skip reason "sold by
    the owner; waits for V19 to exit and re-enter it"); the bot decides when to unblock.
  * plan_v19 does NO FX and no funding: the bot's ensure_ccy / stamped-HKD-pocket rule pays
    for the BUYs. The cash a run can spend (spendable_hkd) is the bot's free cash from IB's
    ledger cashbalance (ib_web.netliq_and_cash), which already counts the proceeds of a
    filled sale that has not settled yet; the SELLs this run sends have not filled when it
    sizes its BUYs (both go to the next open), so their proceeds are not in it. Buys a run
    cannot fund are simply re-planned by the next run (they are not working orders, so not
    netted).
  * It reads one file itself: data/hk_board_lots.json (HK board lots, incl. 3042.HK/3046.HK).
  * Pure function: no IB, no network, no writes; safe under Python 3.9 (VM).

What the plan does (contract "Plan (P)", owner 15 Dec 2026)
  * Targets: the book's target_after_next_open (what V19 holds after the trades it queued
    at the close for the next open), merged by ticker across the stock and ETF sleeves.
  * Sizing: target shares = weight x trading NAV / (price x FX), rounded DOWN to the lot.
    A target below one lot is skipped, never rounded up. No HK$50k cap.
  * Netting: working orders count as done (held + working BUYs - working SELLs), so two
    runs never double an order. A SELL is never larger than the managed holding minus
    working SELLs: it never shorts and never touches the owner's own holdings.
  * Hysteresis at the one-lot edge: a position is OPENED only when its exact target is at
    least 2 lots (one lot plus one lot of hysteresis) and CLOSED by rounding only when the
    target falls below 1 lot, so a target near one lot does not buy one day and sell the next.
  * Unfinished entries: a holding V19 still holds that is at least one lot AND more than half
    below its target (an entry cut short for cash) is topped up even inside the band.
  * Band (V19's own, from v19_live_engine.py): a holding that both sides hold is resized
    only when V19 itself resizes it at the next open (TRIM/ADD/ETF rebalance in the book's
    next_open, followed in that direction only), or when it is off target by more than
    V19's band - ETF sleeve: max(HK$2,000, 10% of the ETF budget), the engine's ETF
    rebalance threshold; stocks: a quarter of a slot (NAV / 10 slots x 0.25), the engine's
    smallest re-expansion. Opens and exits are never banded.
  * Stocks only on a published signal (owner, 18 Dec 2026): a stock not held is opened only
    when the book queues V19's own BUY of it for the next open, or a book did at most 3
    trading days ago (`signals`, kept by the bot) and V19 still holds it. A stock V19 bought
    earlier, or that a replay put back into its past, waits for V19's next signal. Funds
    (ETFs) follow the book as before.
  * Backstops: no BUY above its planned value x 1.01; no position above 35% of trading NAV
    (the BUY is cut to fit, on lots).
  * Off-book managed holdings are sold (option A: the first V19 run sells what V19 does not
    hold and buys its book).

The older plan_orders() (a plain weight mirror with a 6-day staleness rule) and its CLI are
kept unchanged for the digest and for hand checks; the bot does not use them.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

# Lot rule, identical to the engine's get_lot(): US 1, JP 100, HK per-issuer from HKEX's
# own table, HKEX crypto ETPs 100. Kept in step with engine/v19_runtime/v17_clean_engine.py.
CRYPTO_HKEX_SYMS = {"3042.HK", "3046.HK"}
HK_LOTS_JSON = Path(__file__).resolve().parent.parent / "data" / "hk_board_lots.json"

MAX_BOOK_AGE_DAYS = 6      # plan_orders only: a book older than this means CI stopped
MIN_NAV_HKD = 1_000.0      # a NAV below this is a bad read, not a small account

# ---- plan_v19 constants. Each is V19's own (engine/v19_runtime/v19_live_engine.py);
# test_v19_adapter.py reads the engine source and fails if they drift apart.
BOOK_SCHEMA = "v19_target_book/1"
SLOTS = 10                      # run_v19_live_engine(slots=10)
ETF_BAND_MIN_HKD = 2000.0       # "... > max(2000.0, free_etf_budget * 0.10)"
ETF_BAND_BUDGET_FRAC = 0.10
ETF_CASH_RESERVE_HKD = 3000.0   # "free_etf_budget = max(0.0, tot_nav_d - cur_stk_v_d - 3_000.0)"
STOCK_BAND_SLOT_FRAC = 0.25     # re-expansion: "if need_v < tgt_slot * 0.25: continue"
# Cash-short priority = the engine's own order within a bar: stock adds (step 1 pyramids,
# step 3 re-expansions), stock entries (step 4, by V19's score), then the ETF sleeve
# (step 5, in ALL_ETFS_V19 order: dict.fromkeys(MS_UNI_V17 + IDLE_UNI_V17 + [TBF, BIL, SHY])).
ETF_PRIORITY = ("GLD", "SLV", "PDBC", "TLT", "TBF", "USDU", "QQQ", "SMH", "XLK", "BIL", "SHY")
# Minimum commission per order in the engine's cost model (v14_clean_engine.ibkr_hk_trade_cost_hkd):
# US USD 0.35, JP JPY 80, HK and the HK crypto ETFs HK$18. No BUY is sent below
# max(one lot, MIN_ORDER_COMMISSIONS x that minimum), so a cash-cut order is never tiny.
MIN_COMMISSION_LOCAL = {"US": ("USD", 0.35), "JP": ("JPY", 80.0), "HK": ("HKD", 18.0)}
MIN_ORDER_COMMISSIONS = 20
# ---- churn and stuck entries (review R3 M4)
OPEN_MIN_LOTS_LOT1 = 1.0        # a 1-share lot (US stocks and ETFs) opens from one share
                                # (Antigravity's live audit P1-3, 16 Dec 2026)...
LOT1_CLOSE_BELOW = 0.5          # ...and a held one is closed by rounding only below half a
                                # share, so a target near one share does not buy one night
                                # and sell the next
OPEN_MIN_LOTS = 2.0             # open only when the exact target is >= 1 lot + 1 lot of hysteresis;
                                # a holding is closed by rounding only below 1 lot
UNFINISHED_ENTRY_FRAC = 0.5     # held < half the target (and >= 1 lot short): an entry cut for cash
BLOCKED_REASON = "sold by the owner; waits for V19 to exit and re-enter it"
# ---- stocks only on a signal V19 published (owner, 18 Dec 2026)
# V19 buys a stock at the one open after its signal and never chases it. The nightly replay
# can also put a stock INTO the book with no signal behind it (rewritten old prices changed
# its past: PANW held on 16 Dec, gone on 17 Dec, held again on 18 Dec). So a stock the
# account does not hold is opened only when the book queues V19's own BUY of it for the next
# open, or when a book did so at most SIGNAL_RETRY_SESSIONS trading days ago and V19 still
# holds it (the bot's order missed: its limit, or cash). Funds are not affected: V19 decides
# their weights afresh from today's prices (a name in both sleeves, say GLD, follows the book
# too). False is the rollback: join whatever it holds.
SIGNALLED_ENTRIES_ONLY = True
SIGNAL_RETRY_SESSIONS = 3
# ---- contract backstops (owner 15 Dec 2026)
ORDER_VALUE_SLACK = 1.01        # no order above its planned value x 1.01
MAX_POSITION_FRAC = 0.35        # no position above 35% of trading NAV
# V19's own single-ETF cap (v19_live_engine.py: every non-cash ETF <= 30% of NAV
# at target; BIL and SHY are cash and uncapped), applied to the live size too
# (Antigravity's live audit P1-2, 16 Dec 2026).
ETF_CAP_FRAC = 0.30
NON_CASH_ETFS = frozenset(s for s in ETF_PRIORITY if s not in ("BIL", "SHY"))
FUTURE_BOOK_SLACK_S = 600       # a book stamped > 10 min after now_utc gets a clock warning
WEIGHT_SUM_TOL = 0.05           # target weights + target_cash_pct must make 100 +- this

EU_SUFFIX_CCY = {".AS": "EUR", ".PA": "EUR", ".DE": "EUR", ".F": "EUR", ".MI": "EUR",
                 ".MC": "EUR", ".BR": "EUR", ".LS": "EUR", ".HE": "EUR", ".IR": "EUR",
                 ".VI": "EUR", ".L": "GBP", ".SW": "CHF", ".ST": "SEK", ".CO": "DKK",
                 ".OL": "NOK"}


@dataclass
class Order:
    symbol: str
    action: str            # BUY | SELL
    qty: int
    ccy: str
    px_local: float
    est_hkd: float
    lot: int
    reason: str


@dataclass
class Skip:
    symbol: str
    reason: str
    want_hkd: float = 0.0
    lot_cost_hkd: float = 0.0


@dataclass
class Plan:
    as_of: str
    nav_hkd: float
    scale: float                                  # live NAV / sim NAV
    orders: list[Order] = field(default_factory=list)
    skips: list[Skip] = field(default_factory=list)
    cash_needed: dict = field(default_factory=dict)   # ccy -> local units, + is a shortfall
    gross_after: float = 0.0
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ok"] = self.ok
        return d


def load_hk_lots(path: Path = HK_LOTS_JSON) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("lots") or {}
    except Exception:
        return {}


def lot_for(symbol: str, market: str, hk_lots: dict) -> int | None:
    """None means refuse to trade it — never a silent guess of 1 (V18 finding G7)."""
    if symbol in CRYPTO_HKEX_SYMS:
        return 100
    if market == "US":
        return 1
    if market == "JP":
        return 100
    try:
        return int(hk_lots["%04d.HK" % int(str(symbol).split(".")[0])])
    except Exception:
        return None


def plan_orders(book: dict, positions: dict, nav_hkd: float, fx: dict,
                prices: dict | None = None, hk_lots: dict | None = None,
                today: dt.date | None = None) -> Plan:
    """Diff a V19 target book against live positions (the older weight mirror).

    positions : {symbol: signed qty held}
    fx        : {ccy: units of HKD per 1 unit of ccy}, must include every ccy in play
    prices    : {symbol: price in local ccy}; defaults to the book's own last bar
    """
    today = today or dt.date.today()
    hk_lots = load_hk_lots() if hk_lots is None else hk_lots
    prices = prices or {}
    sim_nav = float(book.get("sim_nav_hkd") or 0.0)
    plan = Plan(as_of=str(book.get("as_of_bar", "?")), nav_hkd=float(nav_hkd),
                scale=(float(nav_hkd) / sim_nav) if sim_nav > 0 else 0.0)

    # ---- refuse to plan from a bad input, rather than produce a plausible wrong plan ----
    if book.get("schema") != "v19_target_book/1":
        plan.errors.append(f"unknown book schema {book.get('schema')!r}")
    if sim_nav <= 0:
        plan.errors.append("book has no sim_nav_hkd")
    if nav_hkd < MIN_NAV_HKD:
        plan.errors.append(f"NAV HK${nav_hkd:,.0f} below the HK${MIN_NAV_HKD:,.0f} floor "
                           f"- looks like a bad read, not a small account")
    try:
        age = (today - dt.date.fromisoformat(plan.as_of)).days
        if age > MAX_BOOK_AGE_DAYS:
            plan.errors.append(f"book is {age} days old (limit {MAX_BOOK_AGE_DAYS}) "
                               f"- the nightly build has stopped")
        if age < 0:
            plan.errors.append(f"book is dated {plan.as_of}, in the future")
    except ValueError:
        plan.errors.append(f"unreadable as_of_bar {plan.as_of!r}")
    g = book.get("guards") or {}
    if float(g.get("max_gross", 9)) > 1.0 + 1e-6:
        plan.errors.append(f"book breaches gross <= 1.0 (max_gross {g.get('max_gross')})")
    if plan.errors:
        return plan

    # ---- build the target book in live-NAV terms ----
    targets = []   # (symbol, market, ccy, weight_pct, px_local)
    for s in book.get("stocks", []):
        targets.append((s["ticker"], s["market"], _ccy_of(s["ticker"]),
                        float(s["weight_pct"]), float(s.get("last") or 0.0)))
    for e in book.get("etfs", []):
        targets.append((e["ticker"], "US", "USD", float(e["weight_pct"]),
                        float(e.get("px_usd") or 0.0)))

    want_qty: dict[str, int] = {}
    for sym, mkt, ccy, wt, px_book in targets:
        px = float(prices.get(sym, px_book))
        lot = lot_for(sym, mkt, hk_lots)
        rate = fx.get(ccy)
        if lot is None:
            plan.skips.append(Skip(sym, f"no board lot for {sym} - refusing to guess"))
            continue
        if px <= 0:
            plan.skips.append(Skip(sym, "no usable price"))
            continue
        if not rate or rate <= 0:
            plan.skips.append(Skip(sym, f"no FX rate for {ccy}"))
            continue
        want_hkd = wt / 100.0 * nav_hkd
        lot_cost = px * rate * lot
        n_lots = int(want_hkd // lot_cost)
        if n_lots < 1:
            plan.skips.append(Skip(sym, f"one lot of {lot} costs HK${lot_cost:,.0f}, "
                                        f"target is only HK${want_hkd:,.0f}",
                                  round(want_hkd, 2), round(lot_cost, 2)))
            continue
        want_qty[sym] = n_lots * lot

    # ---- diff against what is actually held ----
    held = {k: int(v) for k, v in positions.items() if int(v) != 0}
    meta = {t[0]: t for t in targets}
    gross_hkd = 0.0
    need: dict[str, float] = {}

    for sym in sorted(set(want_qty) | set(held)):
        cur = int(held.get(sym, 0))
        tgt = int(want_qty.get(sym, 0))
        if sym in meta:
            _, mkt, ccy, _, px_book = meta[sym]
            px = float(prices.get(sym, px_book))
        else:
            # held but not in the book: V19 wants it gone. Price it if we can.
            ccy = _ccy_of(sym)
            px = float(prices.get(sym, 0.0))
            mkt = "US"
        rate = fx.get(ccy) or 0.0
        if tgt > 0:
            gross_hkd += tgt * px * rate
        d = tgt - cur
        if d == 0:
            continue
        if tgt == 0 and sym not in meta:
            reason = "not in the V19 book - exit"
        elif d > 0:
            reason = "open to target" if cur == 0 else "top up to target"
        else:
            reason = "exit" if tgt == 0 else "trim to target"
        if px <= 0:
            plan.skips.append(Skip(sym, f"holding {cur} but no price to size a {('BUY' if d>0 else 'SELL')}"))
            continue
        est = abs(d) * px * rate
        plan.orders.append(Order(sym, "BUY" if d > 0 else "SELL", abs(d), ccy,
                                 round(px, 4), round(est, 2),
                                 lot_for(sym, mkt, hk_lots) or 1, reason))
        need[ccy] = need.get(ccy, 0.0) + (abs(d) * px if d > 0 else -abs(d) * px)

    plan.cash_needed = {c: round(v, 2) for c, v in sorted(need.items()) if abs(v) > 0.005}
    plan.gross_after = round(gross_hkd / nav_hkd, 6) if nav_hkd else 0.0
    if plan.gross_after > 1.0 + 1e-6:
        plan.errors.append(f"plan would run {plan.gross_after:.4f}x gross, over 1.0x")
    # biggest orders first: the ones worth a human's attention
    plan.orders.sort(key=lambda o: -o.est_hkd)
    return plan


def _ccy_of(sym: str) -> str:
    """Currency from the Yahoo suffix: .HK HKD, .T JPY, European suffixes their own
    currency (WKL.AS -> EUR), anything else USD."""
    s = str(sym).upper()
    if s.endswith(".HK"):
        return "HKD"
    if s.endswith(".T"):
        return "JPY"
    for suf, ccy in EU_SUFFIX_CCY.items():
        if s.endswith(suf):
            return ccy
    return "USD"


def _market_of(sym: str) -> str:
    s = str(sym).upper()
    if s.endswith(".HK"):
        return "HK"
    if s.endswith(".T"):
        return "JP"
    if "." in s:
        return "EU"
    return "US"


# ======================================================================= plan_v19
def _f(v):
    """A finite float or None."""
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) else None


def _ts(s):
    """An aware UTC datetime from 'YYYY-MM-DDTHH:MM:SSZ' (or with an offset), or None."""
    try:
        t = dt.datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _sessions_between(a, b):
    """Weekdays after date a, up to and including date b (market holidays count, so a retry
    never lasts longer than meant); 0 on the same day. None when either is unreadable or a
    is after b."""
    try:
        d, e = dt.date.fromisoformat(str(a)), dt.date.fromisoformat(str(b))
    except ValueError:
        return None
    if d > e or (e - d).days > 366:
        return None
    return sum(1 for k in range(1, (e - d).days + 1) if (d + dt.timedelta(days=k)).weekday() < 5)


def queued_stock_buys(book) -> list:
    """The stocks V19 buys at the next open on its own entry signal, per this book. The bot
    remembers them (with the book's date) and hands them back as plan_v19's `signals`."""
    return [str(a["ticker"]) for a in (book.get("next_open") if isinstance(book, dict) else None) or []
            if isinstance(a, dict) and a.get("ticker") and a.get("action") == "BUY" and a.get("kind") == "stock"]


def _refused(book, nav, settled_close, now_utc, why) -> dict:
    return {"ok": False, "refused": why, "stale": None,
            "book_as_of": (book or {}).get("as_of_bar") if isinstance(book, dict) else None,
            "trading_nav_hkd": _f(nav), "orders": [], "skips": [], "targets": [],
            "summary": {}, "settled_close": settled_close, "planned_at": now_utc}


def _book_targets(book) -> tuple:
    """(merged targets {ticker: {...}}, problem or None). Merges a ticker that is in both
    the stock and the ETF sleeve into one target (weights added, the stock's stop kept)."""
    rows = book.get("target_after_next_open")
    if not isinstance(rows, list):
        return {}, "book has no target_after_next_open (built before step 2?)"
    if book.get("decided_on_close") != book.get("as_of_bar"):
        return {}, (f"decided_on_close {book.get('decided_on_close')!r} != as_of_bar "
                    f"{book.get('as_of_bar')!r}")
    out, total = {}, 0.0
    for r in rows:
        if not isinstance(r, dict) or not str(r.get("ticker") or "").strip():
            return {}, f"bad target row {str(r)[:80]}"
        w = _f(r.get("weight_pct"))
        if w is None or w < 0:
            return {}, f"target {r.get('ticker')} weight {r.get('weight_pct')!r}"
        total += w
        tk = str(r["ticker"]).strip()
        kind = str(r.get("kind") or "stock")
        if kind not in ("stock", "etf"):
            return {}, f"target {tk} kind {kind!r}"
        t = out.get(tk)
        if t is None:
            out[tk] = {"ticker": tk, "kinds": [kind], "weight_pct": w,
                       "market": str(r.get("market") or _market_of(tk)),
                       "ccy": str(r.get("ccy") or _ccy_of(tk)).upper(),
                       "last": _f(r.get("last")), "stop": _f(r.get("stop")),
                       "lot": r.get("lot")}
        else:                                     # the same instrument in both sleeves
            t["kinds"].append(kind)
            t["weight_pct"] += w
            if kind == "stock" and _f(r.get("stop")) is not None:
                t["stop"] = _f(r.get("stop"))
            if t["last"] is None:
                t["last"] = _f(r.get("last"))
    if total > 100.0 + WEIGHT_SUM_TOL:
        return {}, f"target weights add to {total:.2f}% - over 1.0x gross"
    cash = _f(book.get("target_cash_pct"))
    if cash is not None and abs(total + cash - 100.0) > WEIGHT_SUM_TOL:
        return {}, f"target weights {total:.2f}% + cash {cash:.2f}% != 100%"
    return out, None


def _lot_v19(sym: str, market: str, book_lot, hk_lots: dict):
    """US 1; JP the book's (engine) lot, else 100; HK only from data/hk_board_lots.json
    (3042.HK/3046.HK included there with their HKEX source) - None = refuse to guess."""
    if market == "US":
        return 1
    if market == "JP":
        b = _f(book_lot)
        return int(b) if b and b > 0 and b == int(b) else 100
    if market == "HK":
        try:
            v = int(hk_lots["%04d.HK" % int(str(sym).split(".")[0])])
            return v if v > 0 else None
        except Exception:
            return None
    return None


def _next_open_actions(book) -> dict:
    """{ticker: (action, reason, priority)} from the book's next_open (last one wins per
    ticker). priority: V19's own order among its entries (1 = first), else list order."""
    out = {}
    for i, a in enumerate(book.get("next_open") or []):
        if isinstance(a, dict) and a.get("ticker") and a.get("action") in ("BUY", "SELL", "TRIM", "ADD"):
            pr = _f(a.get("priority"))
            out[str(a["ticker"])] = (a["action"], str(a.get("reason") or ""), pr if pr is not None else 1000.0 + i)
    return out


def _min_order_hkd(market: str, lot_cost_hkd: float, fx: dict) -> float:
    """The smallest BUY worth sending: max(one lot, 20 x the minimum commission)."""
    ccy, amt = MIN_COMMISSION_LOCAL.get(market, ("HKD", 0.0))
    return max(lot_cost_hkd, MIN_ORDER_COMMISSIONS * amt * (fx.get(ccy) or 0.0))


def plan_v19(book: dict, *, positions: dict, prices: dict, fx_to_hkd: dict,
             trading_nav_hkd: float, working: list, managed: set,
             settled_close: str, now_utc: str, blocked: set = frozenset(),
             spendable_hkd: float | None = None, hk_lots: dict | None = None,
             signals: dict | None = None) -> dict:
    """The orders that bring the bot's managed holdings to V19's holdings after the next
    open. See the module docstring for the call, the result and every rule."""
    nav = _f(trading_nav_hkd)
    if not isinstance(book, dict) or book.get("schema") != BOOK_SCHEMA:
        return _refused(book, nav, settled_close, now_utc,
                        f"unknown book schema {(book or {}).get('schema') if isinstance(book, dict) else None!r}")
    if nav is None or nav < MIN_NAV_HKD:
        return _refused(book, nav, settled_close, now_utc,
                        f"trading NAV {trading_nav_hkd!r} below HK${MIN_NAV_HKD:,.0f} - a bad read")
    g = book.get("guards") or {}
    if (_f(g.get("max_gross")) or 9.0) > 1.0 + 1e-6:
        return _refused(book, nav, settled_close, now_utc,
                        f"book breaches gross <= 1.0 (max_gross {g.get('max_gross')})")
    now = _ts(now_utc)
    if now is None:
        return _refused(book, nav, settled_close, now_utc, f"unreadable now_utc {now_utc!r}")
    gen = _ts(book.get("generated_utc"))
    clock_note = None
    if gen is not None and (gen - now).total_seconds() > FUTURE_BOOK_SLACK_S:
        # not a refusal: freshness is decided by as_of_bar vs settled_close alone (a
        # replayed or re-stamped book of the same close is the same decisions)
        clock_note = (f"book stamped {book.get('generated_utc')}, after now {now_utc} - "
                      f"check the clock (freshness is judged by as_of_bar only)")
    targets, why = _book_targets(book)
    if why:
        return _refused(book, nav, settled_close, now_utc, why)
    fx = {str(k).upper(): _f(v) for k, v in (fx_to_hkd or {}).items()}
    fx["HKD"] = 1.0
    hk_lots = load_hk_lots() if hk_lots is None else hk_lots
    as_of = str(book.get("as_of_bar"))
    stale = (not settled_close) or as_of != str(settled_close)
    acts = _next_open_actions(book)
    entered = {str(s.get("ticker")): s.get("entered")
               for s in book.get("stocks") or [] if isinstance(s, dict)}
    signals = signals if isinstance(signals, dict) else {}
    book_syms = ({str(s.get("ticker")) for s in book.get("stocks") or [] if isinstance(s, dict)}
                 | {str(e.get("ticker")) for e in book.get("etfs") or [] if isinstance(e, dict)})
    book_stops = {str(s.get("ticker")): _f(s.get("stop"))
                  for s in book.get("stocks") or [] if isinstance(s, dict)}

    skips = [{"symbol": "*", "reason": clock_note}] if clock_note else []
    managed = {str(m) for m in (managed or ())}
    blocked = {str(b) for b in (blocked or ())}
    held = {}
    for sym, q in (positions or {}).items():
        sym = str(sym)
        qf = _f(q)
        if sym not in managed:
            skips.append({"symbol": sym, "reason": "held but not bot-managed - never traded"})
            continue
        if qf is None or qf < 0:
            skips.append({"symbol": sym, "reason": f"position {q!r} is not a long holding - left alone"})
            continue
        if qf > 0:
            held[sym] = qf
    wb, ws = {}, {}
    for w in working or []:
        if not isinstance(w, dict):
            continue
        sym, act, q = str(w.get("symbol") or ""), str(w.get("action") or "").upper(), _f(w.get("qty"))
        if not sym or q is None or q <= 0 or act not in ("BUY", "SELL"):
            continue
        (wb if act == "BUY" else ws)[sym] = (wb if act == "BUY" else ws).get(sym, 0.0) + q

    def price(sym):
        p = (prices or {}).get(sym)
        px = _f(p.get("px")) if isinstance(p, dict) else _f(p)
        ccy = str(p.get("ccy")).upper() if isinstance(p, dict) and p.get("ccy") else None
        close = _f(p.get("close")) if isinstance(p, dict) else None
        return (px if px and px > 0 else None), ccy, (close if close and close > 0 else None)

    # the ETF budget the engine's band is measured on: NAV - stock sleeve - HK$3,000
    stock_w = sum(t["weight_pct"] for t in targets.values() if t["kinds"] == ["stock"])
    etf_budget = max(0.0, nav - stock_w / 100.0 * nav - ETF_CASH_RESERVE_HKD)
    etf_band = max(ETF_BAND_MIN_HKD, ETF_BAND_BUDGET_FRAC * etf_budget)
    stock_band = STOCK_BAND_SLOT_FRAC * nav / SLOTS

    orders, rows = [], []
    for sym in sorted(set(targets) | set(held)):
        t = targets.get(sym)
        h = held.get(sym, 0.0)
        b, s = wb.get(sym, 0.0), ws.get(sym, 0.0)
        eff = h + b - min(s, h)                         # a working SELL beyond the holding cannot fill
        sell_room = max(0.0, h - s)                     # never more than held minus working sells
        qpx, qccy, qclose = price(sym)
        ccy = (t["ccy"] if t else None) or qccy or _ccy_of(sym)
        if t and qccy and qccy != t["ccy"]:
            skips.append({"symbol": sym, "reason": f"quote is in {qccy}, the book says {t['ccy']} - not traded"})
            continue
        px = qpx or (t["last"] if t else None)
        rate = fx.get(ccy)
        mkt = t["market"] if t else _market_of(sym)
        lot = _lot_v19(sym, mkt, t.get("lot") if t else None, hk_lots) if t else (1 if mkt != "JP" else 100)
        row = {"symbol": sym, "kind": "+".join(t["kinds"]) if t else "none",
               "weight_pct": round(t["weight_pct"], 4) if t else 0.0,
               "px_local": px, "ccy": ccy, "fx": rate, "lot": lot,
               "held": h, "working_buy": b, "working_sell": s,
               "target_qty": None, "target_hkd": None, "note": ""}
        rows.append(row)

        def add(action, qty, kind, reason, planned=None):
            qty = int(qty)
            if qty <= 0:
                return
            est = round(qty * px * rate, 2) if (px and rate) else 0.0
            o = {"symbol": sym, "action": action, "qty": qty, "ccy": ccy,
                 "px_local": round(px, 6) if px else 0.0, "est_hkd": est, "max_hkd": None,
                 "lot": int(lot or 1), "kind": kind,
                 "reason": reason if (px and rate) else reason + " (no price/FX: value not estimated)"}
            if action == "BUY":
                if sym in blocked:                       # the owner's phone SELL: no re-entry
                    skips.append({"symbol": sym, "reason": BLOCKED_REASON})
                    return
                cap = (planned or 0.0) * ORDER_VALUE_SLACK
                if est > cap + 0.01:                     # backstop: never above its plan
                    skips.append({"symbol": sym, "reason": f"backstop: BUY worth HK${est:,.0f} is above its "
                                                         f"planned HK${planned or 0:,.0f} x {ORDER_VALUE_SLACK}"})
                    return
                lot_hkd = px * rate * (lot or 1)
                mn = _min_order_hkd(mkt, lot_hkd, fx)
                if est < mn - 0.01:
                    skips.append({"symbol": sym, "reason": f"BUY worth HK${est:,.0f} is below the smallest "
                                                         f"order worth sending (HK${mn:,.0f})"})
                    return
                o["max_hkd"] = round(est * ORDER_VALUE_SLACK, 2)
                o["min_hkd"] = round(mn, 2)
                o["min_qty"] = int(math.ceil(mn / lot_hkd - 1e-9)) * int(lot or 1)
                stock = bool(t) and "stock" in t["kinds"]
                if stock and act == "ADD":
                    rank = (0, 0, act_pri)               # step 1/3: pyramids, re-expansions
                elif stock and act == "BUY":
                    rank = (0, 1, act_pri)               # step 4: V19's entries, by its score
                elif stock:
                    rank = (0, 2, -(t["weight_pct"] if t else 0.0))   # catch-ups and top-ups
                else:
                    rank = (1, ETF_PRIORITY.index(sym) if sym in ETF_PRIORITY else len(ETF_PRIORITY), 0.0)
                o["_rank"] = rank
            orders.append(o)

        act, act_why, act_pri = acts.get(sym, (None, "", 0.0))
        # ---------------- stale book: protective stop sells only
        if stale:
            stop = t["stop"] if (t and "stock" in t["kinds"]) else book_stops.get(sym)
            last = qclose or qpx
            if h > 0 and stop and last and last <= stop and sell_room > 0:
                add("SELL", math.floor(sell_room), "exit",
                    f"stop: last close {last:g} at or below V19's stop {stop:g} (book of {as_of} is stale)")
            elif h > 0 or t:
                row["note"] = "stale book - no buys and no rebalancing"
            continue
        # ---------------- fresh book
        if t is None:                                    # managed, not in V19's holdings
            if sell_room > 0:
                why = act_why if act == "SELL" else (
                    "V19 holds none after the next open" if sym in book_syms else "not in V19's book")
                add("SELL", math.floor(sell_room), "exit", why)
            elif b > 0:
                skips.append({"symbol": sym, "reason": f"a working BUY of {b:g} is open but V19 holds none - cancel it"})
            continue
        if lot is None:
            skips.append({"symbol": sym, "reason": f"no board lot for {sym} in data/hk_board_lots.json - refusing to guess"})
            row["note"] = "no lot"
            continue
        if not px or not rate:
            skips.append({"symbol": sym, "reason": "no usable price" if not px else f"no FX rate for {ccy}"})
            continue
        want = t["weight_pct"] / 100.0 * nav
        lot_cost = px * rate * lot
        tq = int(want // lot_cost) * lot
        if tq == 0 and lot == 1 and sell_room >= 1 and want / lot_cost >= LOT1_CLOSE_BELOW:
            tq = 1                                       # hysteresis for one-share opens
        cap_frac = ETF_CAP_FRAC if sym in NON_CASH_ETFS else MAX_POSITION_FRAC
        cap_q = int(cap_frac * nav // lot_cost) * lot
        if tq > cap_q:
            skips.append({"symbol": sym, "reason": f"backstop: target {tq} cut to {cap_q} "
                                                 f"(no position above {cap_frac:.0%} of trading NAV)"})
            tq = cap_q
        row["target_qty"], row["target_hkd"] = tq, round(tq * px * rate, 2)
        if tq == 0:
            row["note"] = f"one lot of {lot} costs HK${lot_cost:,.0f}, target HK${want:,.0f}"
            if h > 0 and sell_room > 0:
                add("SELL", math.floor(sell_room), "exit",
                    f"V19's {t['weight_pct']:.2f}% is below one lot at this account size")
            elif h == 0:
                skips.append({"symbol": sym, "reason": f"one lot of {lot} costs HK${lot_cost:,.0f}, "
                                                     f"target is only HK${want:,.0f} - skipped, never rounded up"})
            continue
        late = None                                      # the close V19 signalled it on, if missed
        if SIGNALLED_ENTRIES_ONLY and h == 0 and t["kinds"] == ["stock"] and act != "BUY":
            late = signals.get(sym)
            age = _sessions_between(late, as_of)
            if age is None or age > SIGNAL_RETRY_SESSIONS:
                since = f" (it has held it since {entered[sym]})" if entered.get(sym) else ""
                skips.append({"symbol": sym, "reason": (
                    f"a working BUY of {b:g} is open with no recent V19 buy signal{since} - cancel it in IB"
                    if b > 0 else
                    f"no recent V19 buy signal{since} - waits for V19's next one")})
                row["note"] = "not bought: no recent V19 buy signal"
                continue
        delta = tq - eff
        if delta == 0:
            continue
        diff_hkd = abs(delta) * px * rate
        if h == 0 and b == 0:                            # an open: never banded
            lots_exact = want / lot_cost
            open_min = OPEN_MIN_LOTS_LOT1 if lot == 1 else OPEN_MIN_LOTS
            if lots_exact < open_min:
                # hysteresis: open at >= 2 lots, close by rounding only below 1 lot, so a
                # target near one lot does not buy one day and sell the next
                skips.append({"symbol": sym, "reason": f"target {lots_exact:.2f} lots of {lot} - opened only from "
                                                     f"{open_min:g} lots (one lot plus one lot of hysteresis)"})
                row["note"] = "below the open threshold"
                continue
            q = int(delta // lot) * lot
            why = (f"V19 entry at the next open ({act_why})" if act == "BUY"
                   else f"V19 signalled it at the {late} close and still holds it; that buy was missed" if late
                   else "catch up to V19's book")
            add("BUY", q, "entry", why, planned=want)
            continue
        band = etf_band if "etf" in t["kinds"] else stock_band
        unfinished = h > 0 and delta >= lot and eff < UNFINISHED_ENTRY_FRAC * tq
        if act in ("TRIM", "SELL"):
            side, why = ("SELL" if delta < 0 else None), f"V19 trims at the next open ({act_why})"
        elif act in ("ADD", "BUY"):
            side, why = ("BUY" if delta > 0 else None), f"V19 adds at the next open ({act_why})"
        elif unfinished:
            # an entry cut short (cash), V19 still holding it: finish it even inside the band
            side, why = "BUY", f"finish an entry cut short (held {eff:g} of {tq})"
        elif diff_hkd > band:
            side = "BUY" if delta > 0 else "SELL"
            why = f"off V19's target by HK${diff_hkd:,.0f}, beyond its band of HK${band:,.0f}"
        else:
            side = None
            row["note"] = f"within V19's band (off by HK${diff_hkd:,.0f}, band HK${band:,.0f})"
        if side == "BUY":
            q = int(delta // lot) * lot
            add("BUY", q, "add", why, planned=max(0.0, want - eff * px * rate))
        elif side == "SELL":
            q = min(int((-delta) // lot) * lot, math.floor(sell_room))
            if q <= 0 and sell_room <= 0 and b > 0:
                skips.append({"symbol": sym, "reason": f"a working BUY of {b:g} overshoots V19's target - cancel it"})
            add("SELL", q, "trim", why)

    if stale:
        skips.append({"symbol": "*", "reason": f"book of {as_of} is stale (settled close {settled_close}): "
                                               f"no buys; sells only where the last close is at or below V19's stop"})
    sells = [o for o in orders if o["action"] == "SELL"]
    sells.sort(key=lambda o: (0 if o["kind"] == "exit" else 1, -o["est_hkd"], o["symbol"]))
    buys = [o for o in orders if o["action"] == "BUY"]
    buys.sort(key=lambda o: (o["_rank"], o["symbol"]))
    cash_left = _f(spendable_hkd)
    kept = []
    for o in buys:
        o.pop("_rank", None)
        if cash_left is None:
            kept.append(o)
            continue
        need = o["est_hkd"] * ORDER_VALUE_SLACK
        if need <= cash_left + 0.01:
            kept.append(o)
            cash_left -= need
            continue
        # cash short: cut on lots, in V19's own priority; never send a tiny cut order
        lot_hkd = o["est_hkd"] / o["qty"] * o["lot"]
        q = int(max(0.0, cash_left) / ORDER_VALUE_SLACK // lot_hkd) * o["lot"]
        v = round(q * lot_hkd / o["lot"], 2)
        if q <= 0 or v < o["min_hkd"] - 0.01:
            skips.append({"symbol": o["symbol"], "reason": f"cash short: HK${max(0.0, cash_left):,.0f} left for a "
                                                         f"HK${o['est_hkd']:,.0f} BUY, below the smallest order worth "
                                                         f"sending (HK${o['min_hkd']:,.0f}) - waits for the next run"})
            continue
        o["reason"] += f" - cut for cash to {q} of {o['qty']}"
        o["qty"], o["est_hkd"], o["max_hkd"] = q, v, round(v * ORDER_VALUE_SLACK, 2)
        kept.append(o)
        cash_left -= v * ORDER_VALUE_SLACK
    orders = sells + kept
    by_ccy = {}
    for o in orders:
        c = by_ccy.setdefault(o["ccy"], {"buy_local": 0.0, "sell_local": 0.0})
        c["buy_local" if o["action"] == "BUY" else "sell_local"] += o["qty"] * (o["px_local"] or 0.0)
    summary = {
        "sells_hkd": round(sum(o["est_hkd"] for o in orders if o["action"] == "SELL"), 2),
        "buys_hkd": round(sum(o["est_hkd"] for o in orders if o["action"] == "BUY"), 2),
        "n_sell": sum(1 for o in orders if o["action"] == "SELL"),
        "n_buy": sum(1 for o in orders if o["action"] == "BUY"),
        "by_ccy": {c: {k: round(v, 2) for k, v in d.items()} for c, d in sorted(by_ccy.items())},
        "band_hkd": {"etf": round(etf_band, 2), "stock": round(stock_band, 2)},
        "spendable_hkd": _f(spendable_hkd),
        "blocked": sorted(blocked),
    }
    return {"ok": True, "refused": None, "stale": stale, "book_as_of": as_of,
            "trading_nav_hkd": round(nav, 2), "orders": orders, "skips": skips,
            "targets": rows, "summary": summary, "settled_close": settled_close,
            "planned_at": now_utc}


def render_v19(p: dict) -> str:
    L = [f"V19 plan  book {p.get('book_as_of')}  settled close {p.get('settled_close')}  "
         f"trading NAV HK${(p.get('trading_nav_hkd') or 0):,.0f}"
         + ("  STALE" if p.get("stale") else "")]
    if not p.get("ok"):
        return "\n".join(L + ["", f"  REFUSED: {p.get('refused')}"])
    L.append("")
    if p["orders"]:
        L.append(f"  {'ACTION':<5} {'KIND':<6} {'SYMBOL':<9} {'QTY':>7}  {'CCY':<4} {'PX':>10}  {'EST HKD':>10}   REASON")
        for o in p["orders"]:
            L.append(f"  {o['action']:<5} {o['kind']:<6} {o['symbol']:<9} {o['qty']:>7,}  {o['ccy']:<4} "
                     f"{o['px_local']:>10,.2f}  {o['est_hkd']:>10,.0f}   {o['reason']}")
    else:
        L.append("  no orders")
    s = p.get("summary") or {}
    L.append("")
    L.append(f"  sells ~HK${s.get('sells_hkd', 0):,.0f} ({s.get('n_sell', 0)})   "
             f"buys ~HK${s.get('buys_hkd', 0):,.0f} ({s.get('n_buy', 0)})")
    for k in p.get("skips") or []:
        L.append(f"  skip {k['symbol']:<9} {k['reason']}")
    return "\n".join(L)


def render(plan: Plan) -> str:
    L = [f"V19 target book {plan.as_of}   live NAV HK${plan.nav_hkd:,.0f}   "
         f"scale {plan.scale:.4f} of sim"]
    if plan.errors:
        L.append("")
        L += [f"  REFUSED: {e}" for e in plan.errors]
        return "\n".join(L)
    L.append("")
    if plan.orders:
        L.append(f"  {'ACTION':<6} {'SYMBOL':<9} {'QTY':>8}  {'CCY':<4} {'PX':>10}  "
                 f"{'EST HKD':>11}   REASON")
        for o in plan.orders:
            L.append(f"  {o.action:<6} {o.symbol:<9} {o.qty:>8,}  {o.ccy:<4} "
                     f"{o.px_local:>10,.2f}  {o.est_hkd:>11,.0f}   {o.reason}")
    else:
        L.append("  no orders - the account already matches the book")
    if plan.skips:
        L.append("")
        L.append("  SKIPPED")
        for s in plan.skips:
            L.append(f"    {s.symbol:<9} {s.reason}")
    L.append("")
    L.append(f"  gross after      {plan.gross_after:.4f}x")
    if plan.cash_needed:
        for c, v in plan.cash_needed.items():
            L.append(f"  cash in {c:<4}     {v:>14,.2f}   "
                     f"({'needed' if v > 0 else 'released'})")
        L.append("  (ib_bot owns FX funding and the stamped-HKD-pocket rule; "
                 "this adapter does no FX)")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Plan V19 orders. Places nothing.")
    ap.add_argument("--book", default=str(Path(__file__).resolve().parent.parent
                                          / "data" / "v19_target_book.json"))
    ap.add_argument("--nav", type=float, required=True, help="live NAV in HKD (plan_v19: trading NAV)")
    ap.add_argument("--positions", default="{}", help='JSON {"SYM": qty}, or @file')
    ap.add_argument("--fx", default='{"HKD":1.0,"USD":7.78,"JPY":0.0518}')
    ap.add_argument("--prices", default="{}", help='JSON {"SYM": px} or {"SYM": {"px":..,"ccy":..}}, or @file')
    ap.add_argument("--json", action="store_true", help="emit the plan as JSON")
    ap.add_argument("--v19", action="store_true",
                    help="use plan_v19 (the bot's planner) instead of the older plan_orders")
    ap.add_argument("--working", default="[]", help='plan_v19: JSON [{"symbol","action","qty"}], or @file')
    ap.add_argument("--settled-close", default=None, help="plan_v19: latest settled US close (default: the book's)")
    ap.add_argument("--now", default=None, help="plan_v19: now, YYYY-MM-DDTHH:MM:SSZ (default: the clock)")
    a = ap.parse_args(argv)

    def _load(s):
        if s.startswith("@"):
            return json.loads(Path(s[1:]).read_text(encoding="utf-8"))
        return json.loads(s)

    book = json.loads(Path(a.book).read_text(encoding="utf-8"))
    if a.v19:
        pos = _load(a.positions)
        pr = {k: (v if isinstance(v, dict) else {"px": v}) for k, v in _load(a.prices).items()}
        p = plan_v19(book, positions=pos, prices=pr, fx_to_hkd=_load(a.fx),
                     trading_nav_hkd=a.nav, working=_load(a.working), managed=set(pos),
                     settled_close=a.settled_close or book.get("as_of_bar"),
                     now_utc=a.now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        print(json.dumps(p, indent=1) if a.json else render_v19(p))
        return 0 if p["ok"] else 1
    plan = plan_orders(book, _load(a.positions), a.nav, _load(a.fx),
                       {k: (v["px"] if isinstance(v, dict) else v) for k, v in _load(a.prices).items()})
    print(json.dumps(plan.to_dict(), indent=1) if a.json else render(plan))
    return 0 if plan.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
