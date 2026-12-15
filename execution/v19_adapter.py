"""Turn a V19 target book into a list of order intents. Plans only; places nothing.

This module is deliberately a PURE FUNCTION. It makes no IB calls, opens no sockets,
touches no files beyond the ones named on the command line, and returns a plan that a
caller may inspect, print, or discard. Nothing in ib_bot.py imports it. Arming V19 is a
separate, board-reviewed change; this is the piece that change would need, built and
testable in isolation first.

Three things it deliberately does NOT do:

  * **No FX.** ib_bot already owns currency funding, including the rule that the bot may
    sell only its own stamped HKD pocket and never the owner's. Re-implementing that here
    would be the single easiest way to lose real money, so the plan reports the cash each
    currency needs and stops.
  * **No prices of its own.** It sizes from the book's own last bar. Those are the sim's
    closing marks, not live quotes, so the share counts are indicative. A live caller must
    pass fresh prices through `prices=`.
  * **No shorting, ever.** Target quantities are clamped at zero.

The sim's NAV after 11.6 simulated years is ~HK$3.5M; the live account is ~HK$222k. Share
counts are therefore rescaled by live NAV, never copied. Rescaling is what surfaces the
interesting failure: a position that is affordable at HK$3.5M may be a fraction of one
board lot at HK$222k, and is then skipped rather than rounded up.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

# Lot rule, identical to the engine's get_lot(): US 1, JP 100, HK per-issuer from HKEX's
# own table, HKEX crypto ETPs 100. Kept in step with engine/v19_runtime/v17_clean_engine.py.
CRYPTO_HKEX_SYMS = {"3042.HK", "3046.HK"}
HK_LOTS_JSON = Path(__file__).resolve().parent.parent / "data" / "hk_board_lots.json"

MAX_BOOK_AGE_DAYS = 6      # a book older than this means CI stopped; refuse to plan
MIN_NAV_HKD = 1_000.0      # a NAV below this is a bad read, not a small account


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
    """Diff a V19 target book against live positions.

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
    if sym.endswith(".HK"):
        return "HKD"
    if sym.endswith(".T"):
        return "JPY"
    return "USD"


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
    ap.add_argument("--nav", type=float, required=True, help="live NAV in HKD")
    ap.add_argument("--positions", default="{}", help='JSON {"SYM": qty}, or @file')
    ap.add_argument("--fx", default='{"HKD":1.0,"USD":7.78,"JPY":0.0518}')
    ap.add_argument("--prices", default="{}", help='JSON {"SYM": px}, or @file')
    ap.add_argument("--json", action="store_true", help="emit the plan as JSON")
    a = ap.parse_args(argv)

    def _load(s):
        if s.startswith("@"):
            return json.loads(Path(s[1:]).read_text(encoding="utf-8"))
        return json.loads(s)

    book = json.loads(Path(a.book).read_text(encoding="utf-8"))
    plan = plan_orders(book, _load(a.positions), a.nav, _load(a.fx), _load(a.prices))
    print(json.dumps(plan.to_dict(), indent=1) if a.json else render(plan))
    return 0 if plan.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
