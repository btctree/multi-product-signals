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
    """CHANGED in step 2 (contract 15 Dec 2026, "Plan (P), called by the bot (B)"): the
    bot now imports this module on purpose, to call plan_v19 (V19 mode, and the plan-only
    dry run in D3E1 mode). The old guard "ib_bot does not import v19_adapter" therefore had
    to go. What must still never happen is the bot trading the OLD weight mirror
    plan_orders (no band, no netting, no stale rule) - that is what this checks now."""
    src = (Path(__file__).resolve().parent / "ib_bot.py").read_text(encoding="utf-8")
    check("ib_bot never calls the old weight mirror plan_orders", "plan_orders" not in src)


# =================================================================== plan_v19
NOW = "2026-12-11T23:35:00Z"
FX19 = {"HKD": 1.0, "USD": 7.78, "JPY": 0.0518, "EUR": 9.1}
LOTS19 = {"0001.HK": 500, "3042.HK": 100}
REPO = Path(__file__).resolve().parent.parent


def tgt(tk, w, last, kind="stock", market="US", stop=None, ccy=None, lot=None):
    r = {"ticker": tk, "market": market, "kind": kind, "weight_pct": w, "last": last,
         "stop": stop if kind == "stock" else None,
         "ccy": ccy or {"US": "USD", "JP": "JPY", "HK": "HKD"}[market]}
    if lot is not None:
        r["lot"] = lot
    return r


def book19(targets=None, next_open=None, **over):
    targets = targets if targets is not None else [
        tgt("AAA", 10.0, 100.0, stop=90.0),
        tgt("USDU", 20.0, 28.13, kind="etf"),
    ]
    b = {
        "schema": "v19_target_book/1", "advisory_only": True,
        "as_of_bar": "2026-12-11", "decided_on_close": "2026-12-11",
        "generated_utc": "2026-12-11T22:55:00Z", "sim_nav_hkd": 1_000_000.0,
        "guards": {"max_gross": 0.999988, "min_cash_ccy": 0.0,
                   "tlt_tbf_overlap_days": 0, "max_non_cash_etf_realized_wt": 0.33},
        "stocks": [{"ticker": t["ticker"], "market": t["market"], "weight_pct": t["weight_pct"],
                    "last": t["last"], "stop": t["stop"]} for t in targets if t["kind"] == "stock"],
        "etfs": [{"ticker": t["ticker"], "weight_pct": t["weight_pct"], "px_usd": t["last"]}
                 for t in targets if t["kind"] == "etf"],
        "next_open": next_open or [],
        "target_after_next_open": targets,
        "target_cash_pct": round(100.0 - sum(t["weight_pct"] for t in targets), 4),
    }
    b.update(over)
    return b


def p19(b=None, pos=None, nav=200_000.0, prices=None, working=None, managed=None,
        settled="2026-12-11", now=NOW, fx=None, lots=None, **kw):
    pos = pos or {}
    b = b or book19()
    # the sizing tests are not about WHEN a stock may be opened: every stock in the book
    # counts as signalled on its own close. The signal tests pass signals themselves.
    kw.setdefault("signals", {t["ticker"]: b.get("as_of_bar") for t in b.get("target_after_next_open") or []
                              if isinstance(t, dict) and t.get("kind") == "stock"})
    return A.plan_v19(b, positions=pos, prices=prices or {}, fx_to_hkd=fx or FX19,
                      trading_nav_hkd=nav, working=working or [],
                      managed=set(pos) if managed is None else managed,
                      settled_close=settled, now_utc=now,
                      hk_lots=LOTS19 if lots is None else lots, **kw)


def orders_of(p, sym=None):
    return [o for o in p["orders"] if sym is None or o["symbol"] == sym]


def one(p, sym):
    os_ = orders_of(p, sym)
    return os_[0] if len(os_) == 1 else None


# ---------------------------------------------------------------- refusals
def t_v19_refuses_bad_inputs():
    cases = {
        "schema": dict(b=book19(schema="v19_target_book/2")),
        "no target_after_next_open": dict(b={k: v for k, v in book19().items()
                                             if k != "target_after_next_open"}),
        "decided_on_close != as_of_bar": dict(b=book19(decided_on_close="2026-12-10")),
        "NAV below the floor": dict(nav=500.0),
        "NAV not a number": dict(nav=float("nan")),
        "weights over 100%": dict(b=book19(targets=[tgt("AAA", 70.0, 100.0, stop=90.0),
                                                    tgt("USDU", 40.0, 28.13, kind="etf")],
                                           target_cash_pct=0.0)),
        "weights + cash != 100": dict(b=book19(target_cash_pct=50.0)),
        "negative weight": dict(b=book19(targets=[tgt("AAA", -1.0, 100.0, stop=90.0)])),
        "book gross guard": dict(b=book19(guards={"max_gross": 1.4})),
        "unreadable now": dict(now="yesterday"),
    }
    for name, kw in cases.items():
        p = p19(**kw)
        check(f"plan_v19 refuses: {name}", p["ok"] is False and p["refused"] and p["orders"] == [],
              p.get("refused"))


def t_v19_book_stamped_after_now_is_a_warning_not_a_refusal():
    p = p19(b=book19(generated_utc="2026-12-15T22:21:20Z"))
    check("a book stamped after now still plans (freshness = as_of_bar vs settled close)",
          p["ok"] and p["orders"], p.get("refused"))
    check("... with a clock warning", any("check the clock" in s["reason"] for s in p["skips"]))


def t_v19_result_shape_and_json():
    p = p19(pos={"ZZZ": 5}, prices={"ZZZ": {"px": 10.0, "ccy": "USD"}})
    keys = {"ok", "refused", "stale", "book_as_of", "trading_nav_hkd", "orders", "skips", "targets"}
    check("plan_v19 returns every contract key", keys <= set(p), sorted(keys - set(p)))
    okeys = {"symbol", "action", "qty", "ccy", "px_local", "est_hkd", "lot", "kind", "reason"}
    check("every order has every contract key", all(okeys <= set(o) for o in p["orders"]))
    check("plan is plain JSON", json.loads(json.dumps(p)) == p)
    check("qty is a whole int", all(isinstance(o["qty"], int) and o["qty"] > 0 for o in p["orders"]))


# ---------------------------------------------------------------- sizing
def t_v19_sizes_on_trading_nav_rounded_down():
    # 10% of HK$200k = HK$20k; AAA US$100 x 7.78 = HK$778 -> 25.7 -> 25
    p = p19()
    o = one(p, "AAA")
    check("plan_v19 sizes weight x trading NAV, rounded down", o and o["qty"] == 25 and o["action"] == "BUY",
          o)
    check("an open is kind 'entry'", o and o["kind"] == "entry")
    # USDU 20% = HK$40k at 28.13 x 7.78 = 218.85 -> 182.7 -> 182
    u = one(p, "USDU")
    check("ETF sized the same way", u and u["qty"] == 182, u)
    check("max_hkd is est x 1.01 on a BUY", abs(o["max_hkd"] - round(o["est_hkd"] * 1.01, 2)) < 0.011)


def t_v19_fresh_price_overrides_book_last():
    p = p19(prices={"AAA": {"px": 50.0, "ccy": "USD"}})
    check("fresh quote sizes the order", one(p, "AAA")["qty"] == 51, one(p, "AAA"))


def t_v19_jp_lot_and_sub_lot_skip():
    b = book19(targets=[tgt("7832.T", 3.89, 7088.0, market="JP", stop=6854.9, lot=100)])
    p = p19(b)
    check("JP sub-lot target is skipped, never rounded up",
          orders_of(p) == [] and any(s["symbol"] == "7832.T" and "one lot" in s["reason"] for s in p["skips"]))
    p = p19(b, nav=2_000_000.0)          # 3.89% of 2M = 77.8k; lot 100 x 7088 x 0.0518 = 36.7k -> 200
    check("JP buys in 100-share lots", one(p, "7832.T") and one(p, "7832.T")["qty"] == 200
          and one(p, "7832.T")["lot"] == 100, one(p, "7832.T"))


def t_v19_hk_lot_from_table_only():
    b = book19(targets=[tgt("0001.HK", 30.0, 40.0, market="HK", stop=30.0)])
    o = one(p19(b), "0001.HK")           # 60k / (500 x 40) = 3 lots
    check("HK board lot from the table", o and o["qty"] == 1500 and o["lot"] == 500, o)
    p = p19(book19(targets=[tgt("9999.HK", 50.0, 10.0, market="HK", stop=8.0)]))
    check("HK name missing from the table is refused, never guessed",
          orders_of(p) == [] and any("refusing to guess" in s["reason"] for s in p["skips"]))


def t_v19_hk_etf_lot_3042():
    """3042.HK (ChinaAMC Bitcoin ETF) has its HKEX board lot in data/hk_board_lots.json with
    its source; the planner takes it from there (not from a hard-coded guess)."""
    lots = json.loads((REPO / "data" / "hk_board_lots.json").read_text(encoding="utf-8"))
    real = lots.get("lots", {})
    check("3042.HK and 3046.HK are in data/hk_board_lots.json",
          real.get("3042.HK", 0) > 0 and real.get("3046.HK", 0) > 0,
          (real.get("3042.HK"), real.get("3046.HK")))
    src = json.dumps(lots.get("added") or [])
    check("their lot carries a real source", "3042" in src and "CCASS" in src)
    b = book19(targets=[tgt("3042.HK", 10.0, 12.34, market="HK", stop=10.0)])
    p = A.plan_v19(b, positions={}, prices={}, fx_to_hkd=FX19, trading_nav_hkd=200_000.0,
                   working=[], managed=set(), settled_close="2026-12-11", now_utc=NOW,
                   signals={"3042.HK": "2026-12-11"})
    o = one(p, "3042.HK")
    lot = real.get("3042.HK")
    want = int(20_000 // (12.34 * lot)) * lot
    check("3042.HK buys in its HKEX board lot", o and o["lot"] == lot and o["qty"] == want
          and o["qty"] % lot == 0 and o["ccy"] == "HKD", o)
    p = p19(b, lots={})
    check("3042.HK with no table entry is refused, never guessed",
          orders_of(p) == [] and any("refusing to guess" in s["reason"] for s in p["skips"]))


def t_v19_no_50k_cap():
    b = book19(targets=[tgt("USDU", 30.0, 28.13, kind="etf")])
    o = one(p19(b, nav=300_000.0), "USDU")      # HK$90k order
    check("no HK$50k cap: a HK$90k fund order is planned", o and o["est_hkd"] > 50_000, o)


# ---------------------------------------------------------------- backstops
def t_v19_backstop_35pct():
    b = book19(targets=[tgt("AAA", 40.0, 100.0, stop=90.0)])
    p = p19(b)
    o = one(p, "AAA")
    cap = int(0.35 * 200_000 // 778)
    check("no position above 35% of trading NAV", o and o["qty"] == cap and o["est_hkd"] <= 0.35 * 200_000, o)
    check("the cut is reported", any("35%" in s["reason"] for s in p["skips"]))
    p = p19(b, pos={"AAA": 80})                  # 80 x 778 = 62k = 31%: may add only to 35%
    o = one(p, "AAA")
    check("an add stops at 35% too", o is None or (80 + o["qty"]) * 778 <= 0.35 * 200_000 + 1e-6, o)


def t_v19_backstop_order_value():
    p = p19()
    for o in [x for x in p["orders"] if x["action"] == "BUY"]:
        t = [r for r in p["targets"] if r["symbol"] == o["symbol"]][0]
        check(f"BUY {o['symbol']} not above its planned value x 1.01",
              o["est_hkd"] <= t["weight_pct"] / 100 * 200_000 * 1.01)
    saved = A.ORDER_VALUE_SLACK
    try:
        A.ORDER_VALUE_SLACK = 0.5                # the guard must bite when a BUY exceeds it
        p = p19()
        check("order-value backstop drops a BUY above its plan",
              [o for o in p["orders"] if o["action"] == "BUY"] == []
              and any("backstop" in s["reason"] for s in p["skips"]))
    finally:
        A.ORDER_VALUE_SLACK = saved


def t_v19_never_shorts_and_managed_only():
    p = p19(pos={"ZZZ": 40, "OWN": 7}, managed={"ZZZ"},
            prices={"ZZZ": {"px": 10.0, "ccy": "USD"}, "OWN": {"px": 10.0, "ccy": "USD"}})
    z = one(p, "ZZZ")
    check("off-book managed holding is sold in full", z and z["action"] == "SELL" and z["qty"] == 40
          and z["kind"] == "exit", z)
    check("an unmanaged holding is never sold", orders_of(p, "OWN") == []
          and any(s["symbol"] == "OWN" for s in p["skips"]))
    p = p19(pos={"AAA": 25})
    check("nothing negative, no sell above the holding",
          all(o["qty"] > 0 for o in p["orders"])
          and all(o["qty"] <= 25 for o in orders_of(p, "AAA") if o["action"] == "SELL"))
    p = p19(pos={"ZZZ": 40}, working=[{"symbol": "ZZZ", "action": "SELL", "qty": 40}],
            prices={"ZZZ": {"px": 10.0, "ccy": "USD"}})
    check("an exit already working is not sent again", orders_of(p, "ZZZ") == [])
    p = p19(pos={"ZZZ": 40}, working=[{"symbol": "ZZZ", "action": "SELL", "qty": 15}],
            prices={"ZZZ": {"px": 10.0, "ccy": "USD"}})
    check("only the rest of a part-working exit is sold", one(p, "ZZZ") and one(p, "ZZZ")["qty"] == 25)


def t_v19_working_orders_netted():
    p1 = p19()
    work = [{"symbol": o["symbol"], "action": o["action"], "qty": o["qty"]} for o in p1["orders"]]
    p2 = p19(working=work)
    check("a second run with the first run's orders working sends nothing", p2["orders"] == [],
          [(o["symbol"], o["qty"]) for o in p2["orders"]])
    p3 = p19(working=[{"symbol": "AAA", "action": "BUY", "qty": 10}])
    o = one(p3, "AAA")
    check("a part-working entry: only the rest, when beyond V19's band", o and o["qty"] == 15, o)
    p4 = p19(working=[{"symbol": "AAA", "action": "BUY", "qty": 24}])
    check("a near-complete working entry is not topped up (within the band)", orders_of(p4, "AAA") == [])
    p5 = p19(working=[{"symbol": "AAA", "action": "BUY", "qty": 60}])
    check("a working BUY above target: no short sale, reported",
          orders_of(p5, "AAA") == [] and any("cancel" in s["reason"] for s in p5["skips"]))
    p6 = p19(working=[{"symbol": "AAA", "action": "SELL", "qty": 7}])
    o = one(p6, "AAA")
    check("a working SELL with nothing held never inflates a BUY", o and o["qty"] == 25, o)


def t_v19_idempotent_after_fills():
    p1 = p19()
    pos = {o["symbol"]: o["qty"] for o in p1["orders"]}
    p2 = p19(pos=pos)
    check("plan_v19 is idempotent once filled", p2["orders"] == [],
          [(o["symbol"], o["action"], o["qty"]) for o in p2["orders"]])


def t_v19_duplicate_across_sleeves_merged():
    b = book19(targets=[tgt("GLD", 5.0, 400.0, stop=380.0), tgt("GLD", 10.0, 400.0, kind="etf")])
    p = p19(b)
    os_ = orders_of(p, "GLD")
    want = int(0.15 * 200_000 // (400 * 7.78))
    check("one order for a ticker in both sleeves", len(os_) == 1, os_)
    check("merged weight is the sum of both sleeves", os_ and os_[0]["qty"] == want, (os_, want))
    t = [r for r in p["targets"] if r["symbol"] == "GLD"][0]
    check("merged target is marked stock+etf", t["kind"] == "stock+etf" and abs(t["weight_pct"] - 15.0) < 1e-9)


def t_v19_band_etf():
    # target USDU 182; budget = 200k - 10% stocks - 3k = 177k -> band max(2000, 17.7k) = 17.7k
    p = p19(pos={"AAA": 25, "USDU": 150})            # 32 short = HK$7k < band
    check("ETF off target within V19's band: no order", orders_of(p, "USDU") == [])
    check("band reported", abs(p["summary"]["band_hkd"]["etf"] - 17_700.0) < 1e-6, p["summary"]["band_hkd"])
    p = p19(pos={"AAA": 25, "USDU": 60})             # 122 short = HK$26.7k > band
    o = one(p, "USDU")
    check("ETF beyond the band is resized", o and o["action"] == "BUY" and o["qty"] == 122 and o["kind"] == "add", o)
    nxt = [{"ticker": "USDU", "kind": "etf", "action": "TRIM", "reason": "ETF sleeve rebalance"}]
    p = p19(book19(next_open=nxt), pos={"AAA": 25, "USDU": 190})
    o = one(p, "USDU")
    check("V19's own TRIM at the next open is followed inside the band",
          o and o["action"] == "SELL" and o["qty"] == 8 and o["kind"] == "trim", o)
    p = p19(book19(next_open=nxt), pos={"AAA": 25, "USDU": 100})
    check("a TRIM is never turned into a BUY", orders_of(p, "USDU") == [])


def t_v19_band_stock():
    # stock band = 0.25 x 200k / 10 = HK$5,000; AAA target 25 x HK$778
    p = p19(pos={"AAA": 20, "USDU": 182})            # 5 short = HK$3.9k
    check("stock off target within a quarter slot: no order", orders_of(p, "AAA") == [])
    p = p19(pos={"AAA": 12, "USDU": 182})            # 13 short = HK$10.1k
    o = one(p, "AAA")
    check("stock beyond a quarter slot is topped up", o and o["qty"] == 13 and o["kind"] == "add", o)
    p = p19(pos={"AAA": 40, "USDU": 182})            # 15 over = HK$11.7k
    o = one(p, "AAA")
    check("stock far over target is trimmed", o and o["action"] == "SELL" and o["qty"] == 15
          and o["kind"] == "trim", o)
    nxt = [{"ticker": "AAA", "kind": "stock", "action": "ADD", "reason": "pyramid add (+1.5 ATR)"}]
    p = p19(book19(next_open=nxt), pos={"AAA": 22, "USDU": 182})
    o = one(p, "AAA")
    check("V19's own ADD is followed inside the band", o and o["qty"] == 3 and "pyramid" in o["reason"], o)


def t_v19_band_constants_are_the_engines():
    src = (REPO / "engine" / "v19_runtime" / "v19_live_engine.py").read_text(encoding="utf-8")
    check("ETF band max(2000, 10% of budget) is the engine's",
          src.count("max(2000.0, free_etf_budget * 0.10)") == 2
          and A.ETF_BAND_MIN_HKD == 2000.0 and A.ETF_BAND_BUDGET_FRAC == 0.10)
    check("ETF budget reserve HK$3,000 is the engine's",
          "free_etf_budget = max(0.0, tot_nav_d - cur_stk_v_d - 3_000.0)" in src
          and A.ETF_CASH_RESERVE_HKD == 3000.0)
    check("stock band a quarter slot is the engine's",
          "if need_v < tgt_slot * 0.25:" in src and A.STOCK_BAND_SLOT_FRAC == 0.25)
    check("10 slots is the engine's", "slots: int = 10," in src and A.SLOTS == 10)


def t_v19_sells_before_buys():
    b = book19(targets=[tgt("AAA", 10.0, 100.0, stop=90.0), tgt("BBB", 10.0, 50.0, stop=40.0),
                        tgt("USDU", 20.0, 28.13, kind="etf")])
    p = p19(b, pos={"ZZZ": 3, "YYY": 9, "BBB": 200},
            prices={"ZZZ": {"px": 10.0, "ccy": "USD"}, "YYY": {"px": 5.0, "ccy": "USD"}})
    acts = [o["action"] for o in p["orders"]]
    check("every SELL is listed before every BUY", acts == sorted(acts, key=lambda a: a != "SELL")
          and "SELL" in acts and "BUY" in acts, acts)


# ---------------------------------------------------------------- stale book
def t_v19_stale_book():
    b = book19(targets=[tgt("AAA", 10.0, 100.0, stop=90.0), tgt("BBB", 10.0, 50.0, stop=40.0),
                        tgt("USDU", 20.0, 28.13, kind="etf")])
    pos = {"AAA": 25, "BBB": 40, "USDU": 182, "ZZZ": 9}
    pr = {"AAA": {"px": 89.0, "ccy": "USD"}, "BBB": {"px": 41.0, "ccy": "USD"},
          "USDU": {"px": 1.0, "ccy": "USD"}, "ZZZ": {"px": 1.0, "ccy": "USD"}}
    p = p19(b, pos=pos, prices=pr, settled="2026-12-14")
    check("stale is flagged", p["ok"] and p["stale"] is True)
    check("stale: no BUY at all", all(o["action"] == "SELL" for o in p["orders"]))
    a = one(p, "AAA")
    check("stale: a stock at or below its stop is sold in full", a and a["qty"] == 25 and a["kind"] == "exit", a)
    check("stale: a stock above its stop is kept", orders_of(p, "BBB") == [])
    check("stale: ETFs and off-book names are not touched",
          orders_of(p, "USDU") == [] and orders_of(p, "ZZZ") == [])
    p = p19(b, pos={"AAA": 25}, prices={"AAA": {"px": 95.0, "ccy": "USD", "close": 90.0}}, settled="2026-12-14")
    check("stale: the last CLOSE decides when given", one(p, "AAA") is not None)
    p = p19(b, pos={}, settled="2026-12-14")
    check("stale: nothing to buy from flat", p["orders"] == [])
    p = p19(b, pos={}, settled=None)
    check("no settled close known counts as stale", p["stale"] is True and p["orders"] == [])
    # the stop after the next open (break-even move) wins over the close stop
    b2 = book19(targets=[tgt("AAA", 10.0, 100.0, stop=101.0)])
    b2["stocks"][0]["stop"] = 90.0
    p = p19(b2, pos={"AAA": 25}, prices={"AAA": {"px": 100.0, "ccy": "USD"}}, settled="2026-12-14")
    check("stale: uses V19's stop after the next open", one(p, "AAA") is not None)
    b3 = book19(targets=[tgt("USDU", 20.0, 28.13, kind="etf")])
    b3["stocks"] = [{"ticker": "AAA", "market": "US", "weight_pct": 10.0, "last": 100.0, "stop": 90.0}]
    p = p19(b3, pos={"AAA": 25}, prices={"AAA": {"px": 80.0, "ccy": "USD"}}, settled="2026-12-14")
    check("stale: a stock V19 exits at the next open uses the book's stop",
          one(p, "AAA") is not None and one(p, "AAA")["qty"] == 25)


def t_v19_fresh_book_exits_and_reasons():
    nxt = [{"ticker": "OLD", "kind": "stock", "action": "SELL", "reason": "stop hit at the close"},
           {"ticker": "AAA", "kind": "stock", "action": "BUY", "reason": "entry signal E-Dip"}]
    b = book19(next_open=nxt)
    b["stocks"].append({"ticker": "OLD", "market": "US", "weight_pct": 3.0, "last": 20.0, "stop": 21.0})
    p = p19(b, pos={"OLD": 30, "XYZ": 4},
            prices={"OLD": {"px": 20.0, "ccy": "USD"}, "XYZ": {"px": 50.0, "ccy": "USD"}})
    o = one(p, "OLD")
    check("V19's own exit carries its reason", o and o["qty"] == 30 and "stop hit" in o["reason"], o)
    x = one(p, "XYZ")
    check("an off-book holding is sold as not in V19's book", x and "not in V19's book" in x["reason"], x)
    a = one(p, "AAA")
    check("an entry V19 makes at the next open says so", a and "entry at the next open" in a["reason"], a)
    u = one(p, "USDU")
    check("a book name not held is a catch-up entry", u and "catch up" in u["reason"], u)


def t_v19_stocks_only_on_a_published_signal():
    """Owner, 18 Dec 2026: V19 bought PANW on 4 Dec, before the live start, and a replay put it
    back in the book on 18 Dec. It is not bought; BIL, a fund, is."""
    def bk(act=None, entered="2026-12-04", as_of="2026-12-18", **over):
        b = book19(targets=[tgt("PANW", 7.5, 487.45, stop=436.96), tgt("BIL", 7.1, 91.57, kind="etf")],
                   next_open=[{"ticker": "PANW", "kind": "stock", "action": act, "reason": "entry signal D3-Brk"}]
                   if act else [], as_of_bar=as_of, decided_on_close=as_of,
                   generated_utc=as_of + "T22:43:00Z", **over)
        b["stocks"][0]["entered"] = entered
        return b

    def go(b, **kw):
        d = b["as_of_bar"]
        return p19(b, settled=d, now=d + "T23:35:00Z", **kw)

    def why(p):
        return " ".join(s["reason"] for s in p["skips"] if s["symbol"] == "PANW")
    p = go(bk(), signals={})
    check("a stock V19 already held is not bought", orders_of(p, "PANW") == [], p["orders"])
    check("...and the plan says why, with V19's entry date",
          "no recent V19 buy signal" in why(p) and "2026-12-04" in why(p), p["skips"])
    check("...the fund beside it is still bought", one(p, "BIL") and one(p, "BIL")["action"] == "BUY", p["orders"])
    check("...no signals passed at all is the same",
          orders_of(go(bk(), signals=None), "PANW") == [] and one(go(bk(), signals=None), "BIL"))
    b0 = bk()
    del b0["stocks"][0]["entered"]
    check("...a book without entry dates is the same, with no date claimed",
          orders_of(go(b0, signals={}), "PANW") == [] and "since" not in why(go(b0, signals={})))
    p = go(bk("BUY"), signals={})
    check("V19's own entry at the next open is bought", one(p, "PANW") and one(p, "PANW")["qty"] == 3
          and "entry signal D3-Brk" in one(p, "PANW")["reason"], p["orders"])
    check("V19 adding to a holding the account never had is not an entry",
          orders_of(go(bk("ADD"), signals={}), "PANW") == [])
    # a missed buy: retried for 3 trading days while V19 still holds it. 18 Dec is a Friday.
    for day, n, ok in (("2026-12-18", 0, True), ("2026-12-17", 1, True), ("2026-12-15", 3, True),
                       ("2026-12-14", 4, False), ("2026-12-21", None, False), ("soon", None, False), (None, None, False)):
        p = go(bk(), signals={"PANW": day})
        check(f"signalled on {day}: {'retried' if ok else 'not bought'}", bool(orders_of(p, "PANW")) is ok, p["orders"])
        check(f"  ...{n} trading days before 18 Dec", A._sessions_between(day, "2026-12-18") == n)
    check("a weekend is not a trading day: Friday's signal is 1 day old on Monday's close",
          A._sessions_between("2026-12-18", "2026-12-21") == 1)
    check("a retry says which close signalled it",
          "signalled it at the 2026-12-17 close" in one(go(bk(), signals={"PANW": "2026-12-17"}), "PANW")["reason"])
    check("a signal for another stock does not count", orders_of(go(bk(), signals={"AAPL": "2026-12-18"}), "PANW") == [])
    # a stock the account holds is managed as before, signal or not
    p = go(bk("ADD"), pos={"PANW": 1}, signals={})
    check("a held stock is still added to", one(p, "PANW") and one(p, "PANW")["action"] == "BUY", p["orders"])
    p = go(bk(), pos={"PANW": 3}, signals={})
    check("a held stock is not sold for having no signal", orders_of(p, "PANW") == [] and not why(p), p["orders"])
    # the buy is already working in IB (sent before this rule): not doubled, and named
    p = go(bk(), working=[{"symbol": "PANW", "action": "BUY", "qty": 3}], signals={})
    check("a working buy with no signal is not added to, and the plan says cancel it",
          orders_of(p, "PANW") == [] and "cancel it in IB" in why(p), p["skips"])
    p = go(bk(), working=[{"symbol": "PANW", "action": "BUY", "qty": 1}], signals={})
    check("...nor topped up when it is small", orders_of(p, "PANW") == [], p["orders"])
    p = go(bk("BUY"), working=[{"symbol": "PANW", "action": "BUY", "qty": 3}], signals={})
    check("a working buy V19 did signal is left alone", orders_of(p, "PANW") == [] and not why(p), p["skips"])
    b = book19(targets=[tgt("GLD", 8.0, 380.0, stop=350.0), tgt("GLD", 9.0, 380.0, kind="etf")],
               as_of_bar="2026-12-18", decided_on_close="2026-12-18")
    check("a fund V19 also holds in its stock book follows the book", one(go(b, signals={}), "GLD") is not None)
    old = A.SIGNALLED_ENTRIES_ONLY
    try:
        A.SIGNALLED_ENTRIES_ONLY = False
        check("the rollback flag joins the book as before",
              one(go(bk(), signals={}), "PANW") and "catch up" in one(go(bk(), signals={}), "PANW")["reason"])
    finally:
        A.SIGNALLED_ENTRIES_ONLY = old
    check("the rule is on", A.SIGNALLED_ENTRIES_ONLY is True and A.SIGNAL_RETRY_SESSIONS == 3)
    q = A.queued_stock_buys
    check("only queued stock BUYs are signals", q({"next_open": [
        {"ticker": "A", "kind": "stock", "action": "BUY"}, {"ticker": "B", "kind": "stock", "action": "ADD"},
        {"ticker": "C", "kind": "etf", "action": "BUY"}, {"kind": "stock", "action": "BUY"}, None, "x"]}) == ["A"])
    check("a book with nothing queued has no signals", q({"next_open": None}) == q({}) == q(None) == [])


def t_v19_currency():
    p = p19(pos={"WKL.AS": 22}, prices={"WKL.AS": {"px": 95.18}})
    w = one(p, "WKL.AS")
    check("WKL.AS is valued in EUR, not USD", w and w["ccy"] == "EUR" and abs(w["est_hkd"] - 22 * 95.18 * 9.1) < 0.02, w)
    p = p19(prices={"AAA": {"px": 100.0, "ccy": "EUR"}})
    check("a quote in another currency than the book's is not traded",
          orders_of(p, "AAA") == [] and any("quote is in EUR" in s["reason"] for s in p["skips"]))
    p = p19(fx={"HKD": 1.0, "JPY": 0.05})
    check("no FX rate: no BUY", orders_of(p, "AAA") == [] and any("no FX rate" in s["reason"] for s in p["skips"]))
    p = p19(pos={"QQQQ": 3}, prices={})
    q = one(p, "QQQQ")
    check("an exit with no price still sells, value not estimated", q and q["qty"] == 3
          and q["est_hkd"] == 0.0 and "not estimated" in q["reason"], q)


def t_v19_docstring_tells_the_bot_how():
    head = (A.__doc__ or "")[:400]
    check("module docstring starts with how the bot calls plan_v19",
          "HOW THE BOT CALLS plan_v19" in head and "plan_v19(" in (A.__doc__ or ""))


def t_v19_python39_syntax():
    import ast
    src = (Path(__file__).resolve().parent / "v19_adapter.py").read_text(encoding="utf-8")
    try:
        ast.parse(src, feature_version=(3, 9))
        ok = True
    except SyntaxError as e:
        ok = False
        print("   ", e)
    check("v19_adapter parses as Python 3.9 (the VM)", ok)


# ---------------------------------------------------------------- review R3 fixes (16 Dec)
def t_v19_r3_h3_phone_sell_is_not_bought_back():
    blk = {"AAA"}
    p = p19(blocked=blk)
    check("H3: a blocked symbol is never bought",
          orders_of(p, "AAA") == [] and any(s["symbol"] == "AAA" and s["reason"] == A.BLOCKED_REASON
                                            for s in p["skips"]), p["skips"])
    check("H3: other names still bought", one(p, "USDU") is not None)
    p = p19(pos={"AAA": 5, "USDU": 182}, blocked=blk)            # what the phone SELL left behind
    check("H3: no top-up of a blocked symbol", orders_of(p, "AAA") == [])
    nxt = [{"ticker": "AAA", "kind": "stock", "action": "SELL", "reason": "stop hit at the close"}]
    b = book19(targets=[tgt("USDU", 20.0, 28.13, kind="etf")], next_open=nxt)
    p = p19(b, pos={"AAA": 5, "USDU": 182}, prices={"AAA": {"px": 100.0, "ccy": "USD"}}, blocked=blk)
    check("H3: a blocked symbol is still SOLD when V19 exits it", one(p, "AAA") and one(p, "AAA")["action"] == "SELL")
    check("H3: blocked list is reported", p["summary"]["blocked"] == ["AAA"])


def t_v19_r3_m4a_one_lot_edge_hysteresis():
    """review r3_sim case 1: TMO 2.6% of HK$200k = HK$5,200; one share at US$660 = HK$5,135.
    Since 16 Dec 2026 (Antigravity's live audit P1-3) a 1-share lot opens from one
    share; the 2-lot opening rule stays for lots of more than one share (JP, HK)."""
    b = book19(targets=[tgt("TMO", 2.6, 660.0, stop=600.0)])
    d1 = p19(b, prices={"TMO": {"px": 660.0, "ccy": "USD"}})
    o = one(d1, "TMO")
    check("M4a: a US share (lot 1) opens from one share", o and o["action"] == "BUY"
          and o["qty"] == 1, d1["orders"])
    d2 = p19(b, prices={"TMO": {"px": 675.0, "ccy": "USD"}})
    check("M4a: below one share it is not opened", orders_of(d2, "TMO") == [])
    b2 = book19(targets=[tgt("TMO", 5.4, 660.0, stop=600.0)])        # 2.1 lots
    o = one(p19(b2, prices={"TMO": {"px": 660.0, "ccy": "USD"}}), "TMO")
    check("M4a: opened from 2 lots", o and o["qty"] == 2, o)
    p = p19(b, pos={"TMO": 1}, prices={"TMO": {"px": 660.0, "ccy": "USD"}})
    check("M4a: a held lot is kept while the target is between 1 and 2 lots", orders_of(p, "TMO") == [])
    p = p19(b, pos={"TMO": 1}, prices={"TMO": {"px": 675.0, "ccy": "USD"}})        # 0.99 shares
    check("M4a: a held share is kept just below one share (no buy-then-sell)", orders_of(p, "TMO") == [],
          p["orders"])
    p = p19(b, pos={"TMO": 1}, prices={"TMO": {"px": 1400.0, "ccy": "USD"}})       # 0.48 shares
    o = one(p, "TMO")
    check("M4a: closed by rounding only below half a share", o and o["action"] == "SELL"
          and o["kind"] == "exit", o)
    p = p19(b, pos={"TMO": 1}, working=[{"symbol": "TMO", "action": "SELL", "qty": 1}],
            prices={"TMO": {"px": 675.0, "ccy": "USD"}})
    check("M4a: a held share with its SELL working is not bought back", orders_of(p, "TMO") == [],
          p["orders"])
    j = book19(targets=[tgt("7832.T", 19.0, 7088.0, market="JP", stop=6800.0, lot=100)])
    p = p19(j, nav=200_000.0)                                         # 1.03 lots of 100
    check("M4a: applies to JP lots of 100 too", orders_of(p, "7832.T") == [])


def t_v19_r3_m4b_unfinished_entry_is_finished():
    """review r3_sim case 2: BBY 2% -> 5 shares, only 1 bought (cash)."""
    b = book19(targets=[tgt("BBY", 2.0, 97.5, stop=90.0)])
    p = p19(b, pos={"BBY": 1}, prices={"BBY": {"px": 97.5, "ccy": "USD"}})
    o = one(p, "BBY")
    check("M4b: an entry cut short is topped up inside the band",
          o and o["action"] == "BUY" and o["qty"] == 4 and "cut short" in o["reason"], o)
    p = p19(b, pos={"BBY": 3}, prices={"BBY": {"px": 97.5, "ccy": "USD"}})
    check("M4b: past half its target it is left to the band", orders_of(p, "BBY") == [])
    nxt = [{"ticker": "BBY", "kind": "stock", "action": "TRIM", "reason": "stock-weight shield trim"}]
    p = p19(book19(targets=[tgt("BBY", 2.0, 97.5, stop=90.0)], next_open=nxt), pos={"BBY": 1},
            prices={"BBY": {"px": 97.5, "ccy": "USD"}})
    check("M4b: not while V19 itself trims it", orders_of(p, "BBY") == [])
    p = p19(b, pos={"BBY": 1}, working=[{"symbol": "BBY", "action": "BUY", "qty": 4}],
            prices={"BBY": {"px": 97.5, "ccy": "USD"}})
    check("M4b: a working remainder is netted, not doubled", orders_of(p, "BBY") == [])


def t_v19_r3_m5_priority_and_cash_cuts():
    b = book19(targets=[tgt("USDU", 30.0, 28.13, kind="etf"), tgt("TBF", 26.0, 25.46, kind="etf"),
                        tgt("COP", 5.0, 128.37, stop=120.0), tgt("BDX", 4.8, 209.73, stop=200.0),
                        tgt("NEWB", 4.0, 50.0, stop=45.0), tgt("NEWA", 4.0, 60.0, stop=55.0),
                        tgt("PYR", 6.0, 100.0, stop=90.0)],
               next_open=[{"ticker": "PYR", "kind": "stock", "action": "ADD", "reason": "pyramid add (+1.5 ATR)"},
                          {"ticker": "NEWA", "kind": "stock", "action": "BUY", "reason": "entry signal D3-Brk", "priority": 2},
                          {"ticker": "NEWB", "kind": "stock", "action": "BUY", "reason": "entry signal E-Dip", "priority": 1}])
    p = p19(b, pos={"PYR": 10})
    seq = [o["symbol"] for o in p["orders"] if o["action"] == "BUY"]
    check("M5: BUYs in V19's own order - stock adds, entries by V19's priority, catch-ups by weight, then ETFs in the engine's order",
          seq == ["PYR", "NEWB", "NEWA", "COP", "BDX", "TBF", "USDU"], seq)
    check("M5: every BUY says the smallest order worth sending",
          all(o["min_qty"] >= o["lot"] and o["min_hkd"] >= o["est_hkd"] / o["qty"] * o["lot"] - 0.01
              for o in p["orders"] if o["action"] == "BUY"))
    cash = 30_000.0
    p = p19(b, pos={"PYR": 10}, spendable_hkd=cash)
    buys = [o for o in p["orders"] if o["action"] == "BUY"]
    spent = sum(o["est_hkd"] * 1.01 for o in buys)
    check("M5: cash-short plan spends no more than the cash", spent <= cash + 0.01, spent)
    check("M5: cash goes to stocks before the ETF sleeve",
          [o["symbol"] for o in buys][:3] == ["PYR", "NEWB", "NEWA"] and "USDU" not in [o["symbol"] for o in buys],
          [(o["symbol"], o["qty"]) for o in buys])
    cut = [o for o in buys if "cut for cash" in o["reason"]]
    check("M5: at most one order is cut, on lots and above its minimum",
          len(cut) <= 1 and all(o["qty"] >= o["min_qty"] for o in cut), cut)
    check("M5: what cash cannot reach waits, with a reason",
          any("cash short" in s["reason"] for s in p["skips"]))
    p = p19(spendable_hkd=10_000.0)                                    # AAA 25 x HK$778 = HK$19,450
    o = one(p, "AAA")
    check("M5: a cash-short BUY is cut on lots and sent", o and o["qty"] == int(10_000 / 1.01 // 778)
          and "cut for cash to 12 of 25" in o["reason"] and o["est_hkd"] * 1.01 <= 10_000.0, o)
    check("M5: the cut order's value cap follows the cut", o and abs(o["max_hkd"] - round(o["est_hkd"] * 1.01, 2)) < 0.011)
    # a cut that would leave less than its minimum is not sent: HK$1,000 left for a HK$1,555 lot
    b2 = book19(targets=[tgt("AAA", 10.0, 200.0, stop=190.0)])        # 1 share = HK$1,556
    p = p19(b2, spendable_hkd=1_000.0)
    check("M5: a cut below one lot is never sent", orders_of(p, "AAA") == []
          and any("cash short" in s["reason"] for s in p["skips"]))
    hk = book19(targets=[tgt("0001.HK", 1.0, 0.5, market="HK", stop=0.4)])
    p = p19(hk, lots={"0001.HK": 500})                                # 8 lots of HK$250 = HK$2,000; min 20 x HK$18 = HK$360
    o = one(p, "0001.HK")
    check("M5: minimum = max(one lot, 20 x the minimum commission)", o and abs(o["min_hkd"] - 360.0) < 1e-6
          and o["min_qty"] == 1000, o)
    p = p19(hk, lots={"0001.HK": 500}, spendable_hkd=300.0)
    check("M5: a HK cut below 20 x HK$18 is not sent", orders_of(p, "0001.HK") == [])


def t_v19_r3_m5_constants_are_the_engines():
    import ast
    import re
    v17 = (REPO / "engine" / "v19_runtime" / "v17_clean_engine.py").read_text(encoding="utf-8")
    ms = ast.literal_eval(re.search(r"^MS_UNI_V17 = (\[.*?\])", v17, re.M).group(1))
    idle = ast.literal_eval(re.search(r"^IDLE_UNI_V17 = (\[.*?\])", v17, re.M).group(1))
    v19 = (REPO / "engine" / "v19_runtime" / "v19_live_engine.py").read_text(encoding="utf-8")
    check("M5: the engine builds its ETF list as MS + IDLE + TBF, BIL, SHY",
          'ALL_ETFS_V19 = list(dict.fromkeys(MS_UNI_V19 + IDLE_UNI_V19 + ["TBF", CASH_ETF_V19, "SHY"]))' in v19
          and 'CASH_ETF_V19 = "BIL"' in v19)
    check("M5: ETF priority is the engine's step-5 order",
          tuple(dict.fromkeys(ms + idle + ["TBF", "BIL", "SHY"])) == A.ETF_PRIORITY, A.ETF_PRIORITY)
    check("M5: the ETF buy loop runs in that order", "tgt_w = {sym: 0.0 for sym in ALL_ETFS_V19}" in v19
          and v19.index("# STEP 4: Pending buys") < v19.index("# STEP 5:"))
    v14 = (REPO / "engine" / "v19_runtime" / "v14_clean_engine.py").read_text(encoding="utf-8")
    check("M5: minimum commissions are the engine's (US USD 0.35, JP JPY 80, HK HK$18)",
          "max(0.35 * 7.80," in v14 and "max(80.0 * 0.055," in v14 and "max(18.0, gross_hkd * 0.0008)" in v14
          and A.MIN_COMMISSION_LOCAL == {"US": ("USD", 0.35), "JP": ("JPY", 80.0), "HK": ("HKD", 18.0)})


def t_v19_r3_netting_unchanged():
    """The coordinator: keep the working-order netting as it is (r3_sim case 3)."""
    b = book19(targets=[tgt("COP", 5.0, 128.0, stop=120.0)])
    p = p19(b, pos={"COP": 4}, working=[{"symbol": "COP", "action": "BUY", "qty": 5}],
            prices={"COP": {"px": 128.0, "ccy": "USD"}})
    check("netting: held 4 + working 5 of a 10-share target sends nothing new", orders_of(p, "COP") == [])


# ---------------------------------------------------------------- option A first run (real files)
def _first_run_inputs():
    """Today's real managed positions (data/bot_state.json) and the committed book. Prices:
    the book's last for its names, the position's average cost for the rest (offline
    stand-ins for the broker's quotes); FX fixed. Trading NAV = the positions + the bot's
    USD/JPY/EUR cash (HKD left out: not provably the bot's)."""
    st = json.loads((REPO / "data" / "bot_state.json").read_text(encoding="utf-8"))
    b = json.loads((REPO / "data" / "v19_target_book.json").read_text(encoding="utf-8"))
    pos, prices = {}, {}
    for r in st.get("positions") or []:
        pos[r["symbol"]] = int(r["qty"])
        prices[r["symbol"]] = {"px": float(r["avg_cost"]), "ccy": r["ccy"]}
    for t in b.get("target_after_next_open") or []:
        prices.setdefault(t["ticker"], {"px": float(t["last"]), "ccy": t["ccy"]})
    fx = {"HKD": 1.0, "USD": 7.78, "JPY": 0.0518, "EUR": 9.1}
    nav = sum(q * prices[s]["px"] * fx[prices[s]["ccy"]] for s, q in pos.items())
    nav += sum(v * fx[c] for c, v in (st.get("cash") or {}).items() if c in ("USD", "JPY", "EUR"))
    return st, b, pos, prices, fx, nav


def t_v19_option_a_first_run():
    st, b, pos, prices, fx, nav = _first_run_inputs()
    if "target_after_next_open" not in b:
        check("committed book carries target_after_next_open", False)
        return
    p = A.plan_v19(b, positions=pos, prices=prices, fx_to_hkd=fx, trading_nav_hkd=nav, working=[],
                   managed=set(pos), settled_close=b["as_of_bar"], now_utc=b["generated_utc"])
    print(A.render_v19(p).replace("\n", "\n      "))
    check("option A: the first run plans", p["ok"] and not p["stale"], p.get("refused"))
    tg = {t["ticker"] for t in b["target_after_next_open"]}
    off = [s for s in pos if s not in tg]
    sold = {o["symbol"]: o["qty"] for o in p["orders"] if o["action"] == "SELL"}
    check("option A: every holding V19 does not hold is sold in full",
          all(sold.get(s) == pos[s] for s in off), (off, sold))
    check("option A: SELLs first", [o["action"] for o in p["orders"]]
          == sorted((o["action"] for o in p["orders"]), key=lambda a: a != "SELL"))
    buys = [o for o in p["orders"] if o["action"] == "BUY"]
    check("option A: buys only book names", all(o["symbol"] in tg for o in buys))
    check("option A: no position above 35% of trading NAV",
          all(o["est_hkd"] <= 0.35 * nav + 1e-6 for o in buys))
    check("option A: buys within trading NAV", sum(o["est_hkd"] for o in buys) <= nav)
    w = [o for o in p["orders"] if o["symbol"] == "WKL.AS"]
    check("option A: WKL.AS sold in EUR", not w or w[0]["ccy"] == "EUR")
    after = dict(pos)
    for o in p["orders"]:
        after[o["symbol"]] = after.get(o["symbol"], 0) + (o["qty"] if o["action"] == "BUY" else -o["qty"])
    after = {k: v for k, v in after.items() if v}
    p2 = A.plan_v19(b, positions=after, prices=prices, fx_to_hkd=fx, trading_nav_hkd=nav, working=[],
                    managed=set(after), settled_close=b["as_of_bar"], now_utc=b["generated_utc"])
    check("option A: once filled, the next run sends nothing", p2["ok"] and p2["orders"] == [],
          [(o["symbol"], o["action"], o["qty"]) for o in p2["orders"]])
    # a settled close after the committed book's (whatever day that book is for)
    nxt = dt.date.fromisoformat(str(b["as_of_bar"])) + dt.timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += dt.timedelta(days=1)
    p3 = A.plan_v19(b, positions=pos, prices=prices, fx_to_hkd=fx, trading_nav_hkd=nav, working=[],
                    managed=set(pos), settled_close=nxt.isoformat(),
                    now_utc=nxt.isoformat() + "T23:35:00Z")
    check("option A on a stale book buys nothing", p3["stale"] and all(o["action"] == "SELL" for o in p3["orders"]))


def t_v19_committed_book_is_consistent():
    b = json.loads((REPO / "data" / "v19_target_book.json").read_text(encoding="utf-8"))
    rows = b.get("target_after_next_open")
    check("committed book has target_after_next_open", isinstance(rows, list) and rows)
    if not rows:
        return
    s = sum(r["weight_pct"] for r in rows) + b["target_cash_pct"]
    check("target weights + cash = 100", abs(s - 100.0) < 0.01, s)
    check("decided_on_close = as_of_bar", b.get("decided_on_close") == b.get("as_of_bar"))
    check("next_open is a list of BUY/SELL/TRIM/ADD",
          isinstance(b.get("next_open"), list)
          and all(a.get("action") in ("BUY", "SELL", "TRIM", "ADD") for a in b["next_open"]))


if __name__ == "__main__":
    print("v19_adapter")
    for name, fn in sorted(globals().items()):
        if name.startswith("t_") and callable(fn):
            fn()
    print()
    print(f"{'ALL PASS' if not FAILED else str(len(FAILED)) + ' FAILED: ' + ', '.join(FAILED)}")
    raise SystemExit(1 if FAILED else 0)
