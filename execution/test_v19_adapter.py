"""Tests for v19_adapter. Plain python, no pytest, no network, no IB.

    python execution/test_v19_adapter.py
"""
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v19_adapter as A

TODAY = dt.date(2026, 12, 14)
FX = {"HKD": 1.0, "USD": 7.78, "JPY": 0.0518}
LOTS = {"0001.HK": 500}


def book(**over):
    b = {
        "schema": "v19_target_book/1", "advisory_only": True,
        "as_of_bar": "2026-12-11", "sim_nav_hkd": 1_000_000.0,
        "guards": {"max_gross": 0.999988, "min_cash_ccy": 0.0,
                   "tlt_tbf_overlap_days": 0, "max_non_cash_etf_realized_wt": 0.33},
        "stocks": [{"ticker": "AAA", "market": "US", "weight_pct": 10.0, "last": 100.0}],
        "etfs": [{"ticker": "USDU", "weight_pct": 20.0, "px_usd": 28.13}],
    }
    b.update(over)
    return b


def plan(b=None, pos=None, nav=200_000.0, **kw):
    kw.setdefault("today", TODAY)
    kw.setdefault("hk_lots", LOTS)
    return A.plan_orders(b or book(), pos or {}, nav, FX, **kw)


FAILED = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


# ---------------------------------------------------------------- refusals
def t_stale_book_refused():
    p = plan(book(as_of_bar="2026-11-01"))
    check("stale book refused", not p.ok and any("days old" in e for e in p.errors), p.errors)


def t_future_book_refused():
    p = plan(book(as_of_bar="2027-01-01"))
    check("future-dated book refused", not p.ok and any("future" in e for e in p.errors), p.errors)


def t_bad_nav_refused():
    p = plan(nav=0.0)
    check("zero NAV refused", not p.ok and any("floor" in e for e in p.errors), p.errors)


def t_unknown_schema_refused():
    p = plan(book(schema="something/9"))
    check("unknown schema refused", not p.ok and any("schema" in e for e in p.errors), p.errors)


def t_gross_breach_in_book_refused():
    p = plan(book(guards={"max_gross": 1.4}))
    check("book over 1.0x gross refused", not p.ok, p.errors)


def t_refusal_emits_no_orders():
    p = plan(book(as_of_bar="2026-01-01"))
    check("a refused plan carries no orders", p.orders == [] and p.cash_needed == {})


# ---------------------------------------------------------------- sizing
def t_sizes_to_live_nav_not_sim_nav():
    # 10% of HK$200k = HK$20k; AAA at US$100 x 7.78 = HK$778 -> 25 shares
    p = plan()
    o = [x for x in p.orders if x.symbol == "AAA"][0]
    check("sizes off live NAV", o.qty == 25, f"got {o.qty}")
    check("scale reported", abs(p.scale - 0.2) < 1e-9, f"{p.scale}")


def t_unaffordable_lot_is_skipped_not_rounded_up():
    b = book(stocks=[{"ticker": "7832.T", "market": "JP", "weight_pct": 1.0, "last": 6854.0}],
             etfs=[])
    p = plan(b)
    check("sub-lot target skipped", not p.orders and any(s.symbol == "7832.T" for s in p.skips))


def t_missing_board_lot_refuses_rather_than_guessing():
    b = book(stocks=[{"ticker": "9999.HK", "market": "HK", "weight_pct": 50.0, "last": 10.0}],
             etfs=[])
    p = plan(b, hk_lots={})
    check("missing HK lot is skipped, never guessed 1",
          not p.orders and any("refusing to guess" in s.reason for s in p.skips))


def t_hk_lot_respected():
    b = book(stocks=[{"ticker": "0001.HK", "market": "HK", "weight_pct": 50.0, "last": 40.0}])
    p = plan(b)                      # 50% of 200k = 100k; lot 500 x HK$40 = 20k -> 5 lots
    o = [x for x in p.orders if x.symbol == "0001.HK"][0]
    check("HK board lot honoured", o.qty == 2500 and o.qty % 500 == 0, f"got {o.qty}")


def t_no_price_is_skipped():
    p = plan(book(stocks=[{"ticker": "AAA", "market": "US", "weight_pct": 10.0, "last": 0.0}]))
    check("priceless name skipped", any(s.symbol == "AAA" for s in p.skips))


def t_missing_fx_is_skipped():
    b = book(stocks=[{"ticker": "7832.T", "market": "JP", "weight_pct": 10.0, "last": 100.0}])
    p = A.plan_orders(b, {}, 200_000.0, {"HKD": 1.0, "USD": 7.78}, today=TODAY, hk_lots=LOTS)
    check("missing FX rate skipped", any("FX rate" in s.reason for s in p.skips))


def t_live_prices_override_the_book():
    p = plan(prices={"AAA": 50.0})   # half price -> twice the shares
    o = [x for x in p.orders if x.symbol == "AAA"][0]
    check("live price overrides book price", o.qty == 51, f"got {o.qty}")


# ---------------------------------------------------------------- diffing
def t_exits_a_name_not_in_the_book():
    p = plan(pos={"ZZZ": 40}, prices={"ZZZ": 10.0})
    o = [x for x in p.orders if x.symbol == "ZZZ"][0]
    check("exits an off-book holding", o.action == "SELL" and o.qty == 40)


def t_tops_up_and_trims():
    up = [o for o in plan(pos={"AAA": 10}).orders if o.symbol == "AAA"][0]
    dn = [o for o in plan(pos={"AAA": 40}).orders if o.symbol == "AAA"][0]
    check("tops up a short holding", up.action == "BUY" and up.qty == 15, f"{up}")
    check("trims an over-weight holding", dn.action == "SELL" and dn.qty == 15, f"{dn}")


def t_no_order_when_already_on_target():
    p = plan(pos={"AAA": 25, "USDU": 182})
    check("no churn when on target", [o for o in p.orders if o.symbol == "AAA"] == [])


def t_never_shorts():
    p = plan(pos={"AAA": 25})
    check("never emits a short", all(o.qty > 0 for o in p.orders))
    check("sell never exceeds the holding",
          all(o.qty <= 25 for o in p.orders if o.symbol == "AAA" and o.action == "SELL"))


def t_idempotent():
    """Applying the plan then re-planning must be a no-op - the property that stops
    a live loop from trading the same difference every night."""
    p1 = plan()
    pos = {o.symbol: o.qty for o in p1.orders if o.action == "BUY"}
    p2 = plan(pos=pos)
    check("plan is idempotent", p2.orders == [], [(o.symbol, o.action, o.qty) for o in p2.orders])


def t_cash_needed_reported_per_ccy():
    p = plan()
    check("USD requirement reported", p.cash_needed.get("USD", 0) > 0, p.cash_needed)
    check("adapter does no FX itself", "HKD" not in p.cash_needed or p.cash_needed["HKD"] == 0)


def t_gross_never_exceeds_one():
    p = plan(book(stocks=[{"ticker": "AAA", "market": "US", "weight_pct": 95.0, "last": 1.0}],
                  etfs=[{"ticker": "USDU", "weight_pct": 95.0, "px_usd": 1.0}]))
    check("over-1.0x plan refused", not p.ok and any("gross" in e for e in p.errors),
          f"gross {p.gross_after}")


# ---------------------------------------------------------------- real book
def t_against_the_real_book():
    f = Path(__file__).resolve().parent.parent / "data" / "v19_target_book.json"
    if not f.exists():
        print("  SKIP  real book (data/v19_target_book.json not built)")
        return
    b = json.loads(f.read_text(encoding="utf-8"))
    as_of = dt.date.fromisoformat(b["as_of_bar"])
    p = A.plan_orders(b, {}, 221_871.0, FX, today=as_of + dt.timedelta(days=3))
    check("real book plans cleanly", p.ok, p.errors)
    check("real book stays under 1.0x gross", p.gross_after <= 1.0, p.gross_after)
    check("real book emits only buys from flat", all(o.action == "BUY" for o in p.orders))
    pos = {o.symbol: o.qty for o in p.orders}
    p2 = A.plan_orders(b, pos, 221_871.0, FX, today=as_of + dt.timedelta(days=3))
    check("real book plan is idempotent", p2.orders == [],
          [(o.symbol, o.action, o.qty) for o in p2.orders])


def t_adapter_is_not_wired_into_the_bot():
    """The guard that keeps this inert: ib_bot must not import it."""
    src = (Path(__file__).resolve().parent / "ib_bot.py").read_text(encoding="utf-8")
    check("ib_bot does not import v19_adapter", "v19_adapter" not in src)


if __name__ == "__main__":
    print("v19_adapter")
    for name, fn in sorted(globals().items()):
        if name.startswith("t_") and callable(fn):
            fn()
    print()
    print(f"{'ALL PASS' if not FAILED else str(len(FAILED)) + ' FAILED: ' + ', '.join(FAILED)}")
    raise SystemExit(1 if FAILED else 0)
