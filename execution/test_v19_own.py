#!/usr/bin/env python3
"""V19's rules on the account's own money (v19_own.py), without prices or a broker.

Run from this directory:  python test_v19_own.py

That the rules ARE V19's is proven against its engine over past years by
engine/v19_runtime/prove_own_account.py (it needs the price cache). Here: what the engine never
meets and the account does - orders that fill late, in part or not at all, missed evenings,
splits, dividends, wrong prices, two runs on one close, holdings handed over, sales by hand -
and that no rule can spend more than there is."""
import copy
import json
import random
from datetime import date, timedelta

import v19_own as O


# ---------------------------------------------------------------- made-up facts
def days(n, end="2026-12-21"):
    d, out = date.fromisoformat(end), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


FUND_PX = {"GLD": 380.0, "SLV": 60.0, "PDBC": 14.0, "TLT": 88.0, "TBF": 25.8, "USDU": 28.3,
           "QQQ": 600.0, "SMH": 350.0, "XLK": 280.0, "BIL": 91.5, "SHY": 82.5}


def facts(end="2026-12-21", bar=3029, px=None, cands=(), funds=None, n=8, **kw):
    """px: {symbol: (market, lot, [closes], atr)}; a short list is padded with its first."""
    d = days(n, end)
    fp = dict(FUND_PX, **(funds or {}))
    f = {"schema": O.FACTS_SCHEMA, "bar": bar, "close": d[-1], "dates": d,
         "fx": {"USD": [7.8] * n, "JPY": [0.05] * n}, "mt": {"US": [1] * n, "JP": [1] * n, "HK": [1] * n},
         "stress": False, "cpi_cut": 0.0, "w_market": 1.0,
         "funds": {s: (list(v) if isinstance(v, list) else [v] * n) for s, v in fp.items()},
         "def_score": {s: -1.0 for s in O.DEF_FUNDS}, "def_vol": {s: 0.15 for s in O.DEF_FUNDS},
         "idle_score": {s: -1.0 for s in O.IDLE_FUNDS}, "cands": [], "px": {},
         "seed": {"vt_w": 1.0, "was_defensive": False, "returns": [0.001, -0.001] * 10}}
    for s, (mk, lot, c, atr) in (px or {}).items():
        c = list(c)
        c = [c[0]] * (n - len(c)) + c
        f["px"][s] = {"mk": mk, "lot": lot, "c": c, "a": [None if x is None else atr for x in c]}
    for k, (tk, mk, lot, p, atr) in enumerate(cands):
        f["cands"].append({"tk": tk, "mk": mk, "lot": lot, "score": 1.0 - 0.01 * k, "atr": atr,
                           "px": p, "sz": 1.0, "sig": "D3-Brk"})
        f["px"].setdefault(tk, {"mk": mk, "lot": lot, "c": [p] * n, "a": [atr] * n})
    f.update(kw)
    f = json.loads(json.dumps(f))
    assert O.facts_problem(f) is None, O.facts_problem(f)
    return f


def held(**kw):
    """held(AAA=10) or held(AAA=dict(qty=.., ib_qty=..))."""
    out = {}
    for s, v in kw.items():
        s = s.replace("_", ".")
        v = dict(v) if isinstance(v, dict) else {"qty": v}
        v.setdefault("ib_qty", v["qty"])
        v.setdefault("mk", "JP" if s.endswith(".T") else "HK" if s.endswith(".HK") else "US")
        out[s] = v
    return out


def evening(own, f, h=None, fills=(), cash=None, status="sent", working=(), uns=None, **kw):
    """One evening as the bot runs it; returns (state to keep, plan, notes, frozen)."""
    own = O.new_state(f) if own is None else json.loads(json.dumps(own))
    notes, frozen = O.catch_up(own, f, h or {}, fills, working, kw.pop("doubt", None))
    cash = {"USD": 25000.0} if cash is None else cash
    p = O.plan(own, f, cash, uns, frozen=frozen, working=working, **kw)
    st = status if callable(status) else (lambda o: (status, o["qty"]))
    res = [{"symbol": o["symbol"], "action": o["action"], "qty": st(o)[1], "status": st(o)[0]}
           for o in p["orders"]]
    new = O.note_sent(p, f, res, f["close"] + " 23:36", p["trading_nav_hkd"], cash)
    return json.loads(json.dumps(new)), p, notes, frozen


def orders(p):
    return {o["symbol"]: (o["action"], o["qty"], o["kind"]) for o in p["orders"]}


def fill(sym, side, qty, px, day, ccy="USD"):
    return {"sym": sym, "side": side, "qty": qty, "px": px, "ccy": ccy, "fee_hkd": 3.0, "date": day}


def bought(sym="AAA", px=100.0, atr=3.0, mk="US", lot=1, end="2026-12-21"):
    """An account that has just bought `sym` on V19's signal: (state, shares, its fill)."""
    f = facts(end=end, cands=[(sym, mk, lot, px, atr)])
    own, p, _, _ = evening(None, f)
    q = orders(p)[sym][1]
    return own, q, f


# ---------------------------------------------------------------- tests
def t1_a_new_account_opens_what_v19_signals_now():
    f = facts(cands=[("AAA", "US", 1, 100.0, 3.0), ("BBB", "US", 1, 50.0, 2.0)])
    own, p, _, _ = evening(None, f, cash={"USD": 25000.0})          # HK$195,000
    o = orders(p)
    # one slot of ten: 195,000 / 10 x 0.992 / 780 = 24 shares; the rest goes to BIL
    assert o["AAA"] == ("BUY", 24, "entry") and o["BBB"] == ("BUY", 49, "entry"), o
    assert own["intent"]["AAA"]["atr"] == 3.0 and "AAA" not in own["stk"]
    assert [x for x in p["orders"] if x["symbol"] == "AAA"][0]["stop"] == 88.0      # 4 ATR
    print("t1 an empty account buys tonight's signals, one slot each OK")


def t2_one_lot_dearer_than_a_slot_is_skipped_and_said():
    f = facts(cands=[("4502.T", "JP", 100, 6700.0, 100.0)])
    _, p, _, _ = evening(None, f, cash={"USD": 25000.0})
    assert "4502.T" not in orders(p)
    assert any(s["symbol"] == "4502.T" and "one lot (100)" in s["reason"] for s in p["skips"]), p["skips"]
    print("t2 a lot that costs more than a slot is skipped with its reason OK")


def t3_the_fill_sets_the_entry_and_the_cut_loss():
    own, q, _ = bought()
    f = facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 103.0], 3.0)})
    own, p, _, _ = evening(own, f, held(AAA=q), [fill("AAA", "BUY", q, 101.5, "2026-12-22")])
    r = own["stk"]["AAA"]
    assert (r["sh"], r["entry"], r["bars"], r["last_px"]) == (q, 101.5, 1, 103.0), r
    assert r["stop"] == max(101.5 - 12, 103.0 - 12) and "AAA" not in own["intent"], r
    print("t3 the record starts at the real fill: entry, 4-ATR cut-loss, first session OK")


def t4_a_buy_that_never_fills_leaves_nothing():
    own, q, _ = bought()
    f = facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 103.0], 3.0)})
    own, p, _, _ = evening(own, f, {})
    assert "AAA" not in own["stk"] and "AAA" not in orders(p), (own["stk"], orders(p))
    own, p, _, _ = evening(own, facts("2027-01-04", 3038), {})
    assert not own["intent"], own["intent"]
    print("t4 an unfilled buy is dropped - V19 has no second try - and forgotten in a week OK")


def t5_a_partial_fill_is_managed_as_it_is():
    own, q, _ = bought()
    f = facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 103.0], 3.0)})
    own, p, _, _ = evening(own, f, held(AAA=5), [fill("AAA", "BUY", 5, 100.0, "2026-12-22")])
    assert own["stk"]["AAA"]["sh"] == 5 and own["stk"]["AAA"]["stop"] > 0
    print("t5 a part-filled buy is held and stopped as it is OK")


def t6_the_stop_hit_at_a_close_is_sold_until_it_is_gone():
    own, q, _ = bought()
    f = facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 100.0], 3.0)})
    own, _, _, _ = evening(own, f, held(AAA=q), [fill("AAA", "BUY", q, 100.0, "2026-12-22")])
    f = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [100.0, 100.0, 87.0], 3.0)})
    own, p, _, _ = evening(own, f, held(AAA=q), status="REJECTED")
    assert orders(p)["AAA"] == ("SELL", q, "exit") and own["stk"]["AAA"]["exit"] == "STOP"
    # the sale was refused and the price is back over the stop: V19 has decided, it still goes
    f = facts("2026-12-24", 3032, px={"AAA": ("US", 1, [100.0, 100.0, 87.0, 95.0], 3.0)})
    own, p, _, _ = evening(own, f, held(AAA=q))
    assert orders(p)["AAA"] == ("SELL", q, "exit")
    # sold: gone, and no second sale
    f = facts("2026-12-25", 3033, px={"AAA": ("US", 1, [100.0, 100.0, 87.0, 95.0, 96.0], 3.0)})
    own, p, _, _ = evening(own, f, {}, [fill("AAA", "SELL", q, 95.0, "2026-12-25")])
    assert "AAA" not in own["stk"] and "AAA" not in orders(p)
    # still working: no second order
    print("t6 an exit stays due until the shares are gone, then nothing is left OK")


def t7_missed_evenings_are_worked_through_in_order():
    own, q, _ = bought()
    c = [100.0, 106.0, 113.0, 109.0, 118.0]
    steps = copy.deepcopy(own)
    ends = ["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25"]
    buy = [fill("AAA", "BUY", q, 100.0, "2026-12-22")]
    for k, e in enumerate(ends):
        f = facts(e, 3030 + k, px={"AAA": ("US", 1, c[:k + 2], 3.0)})
        steps = O_only_catch(steps, f, held(AAA=q), buy if k == 0 else [])
    once = O_only_catch(copy.deepcopy(own), f, held(AAA=q), buy)
    a, b = steps["stk"]["AAA"], once["stk"]["AAA"]
    assert a == b, (a, b)
    assert a["bars"] == 4 and a["hw"] == 118.0 and a["scaled"] and a["stop"] == 118.0 - 12.0, a
    # down for longer than the facts reach: it goes on, the gap is counted and said
    late = facts("2027-01-13", 3045, px={"AAA": ("US", 1, [100.0], 3.0)})
    o = copy.deepcopy(own)
    notes, frozen = O.catch_up(o, late, held(AAA=q), buy)
    assert not frozen and any("could not be worked" in n for n in notes), (notes, frozen)
    assert o["stk"]["AAA"]["bars"] == 8 + O._weekdays("2026-12-21", late["dates"][0])
    print("t7 evenings the bot missed give the same stop, high and count as if it had run OK")


def O_only_catch(own, f, h, fills):
    O.catch_up(own, f, h, fills)
    O.snapshot(own, f, f["close"] + " 23:36", 195000.0, {"USD": 22000.0})
    return own


def t8_splits_and_dividends():
    own, q, _ = bought(px=100.0)
    f = facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 104.0], 3.0)})
    own, _, _, _ = evening(own, f, held(AAA=q), [fill("AAA", "BUY", q, 100.0, "2026-12-22")])
    stop = own["stk"]["AAA"]["stop"]
    # a dividend: Yahoo lowers every old price by 1%
    f = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [99.0, 102.96, 102.0], 2.97)})
    o, p, notes, frozen = evening(own, f, held(AAA=q))
    r = o["stk"]["AAA"]
    assert abs(r["stop"] - stop * 0.99) < 1e-6 and abs(r["entry"] - 99.0) < 1e-6 and not frozen, r
    # 4 for 1: prices a quarter, IB shows four times the shares, the old fills count `q`
    f = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [25.0, 26.0, 25.8], 0.75)})
    o, p, notes, frozen = evening(own, f, held(AAA=dict(qty=q, ib_qty=4 * q, unexplained=3 * q)))
    r = o["stk"]["AAA"]
    assert r["sh"] == 4 * q and abs(r["stop"] - stop / 4) < 1e-6 and not r["exit"] and not frozen, (r, frozen)
    assert o["splits"]["AAA"] == [["2026-12-22", 4.0]] and "AAA" not in orders(p), o["splits"]
    # the prices show it but IB does not yet: nothing is decided, nothing is sold, and it heals
    o, p, notes, frozen = evening(own, f, held(AAA=q))
    assert not frozen["AAA"]["stop_ok"] and "AAA" not in orders(p) and o["frozen"], frozen
    assert o["stk"]["AAA"]["stop"] == stop and o["stk"]["AAA"]["seen"] == "2026-12-22"
    f2 = facts("2026-12-24", 3032, px={"AAA": ("US", 1, [25.0, 26.0, 26.5, 27.0], 0.75)})
    o, p, notes, frozen = evening(o, f2, held(AAA=dict(qty=q, ib_qty=4 * q, unexplained=3 * q)))
    assert not frozen and o["stk"]["AAA"]["sh"] == 4 * q and o["stk"]["AAA"]["bars"] == 3 and not o["frozen"]
    # IB shows it but the prices do not yet
    f = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [100.0, 104.0, 105.0], 3.0)})
    o, p, notes, frozen = evening(own, f, held(AAA=dict(qty=q, ib_qty=4 * q, unexplained=3 * q)))
    assert "AAA" in frozen and "AAA" not in orders(p), frozen
    # 1 for 10
    f = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [1000.0, 1040.0, 1050.0], 30.0)})
    o, p, notes, frozen = evening(own, f, held(AAA=dict(qty=q // 10, ib_qty=q // 10)))
    assert not frozen and o["stk"]["AAA"]["sh"] == q // 10 and abs(o["stk"]["AAA"]["entry"] - 1000) < 1e-6, (frozen, o["stk"])
    # the same as the bot hands it in: its own count capped at IB's, the fills' count in old shares
    o, p, notes, frozen = evening(own, f, held(AAA=dict(qty=q // 10, ib_qty=q // 10, bot=q, hand=0.0)))
    assert not frozen and o["stk"]["AAA"]["sh"] == q // 10 and o["splits"]["AAA"][0][1] == 0.1, (frozen, o)
    # 4 for 1 while the owner holds 10 by hand: what split is the bot's AND the owner's (review 21 Dec)
    f4 = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [25.0, 26.0, 25.8], 0.75)})
    o, p, notes, frozen = evening(own, f4, held(AAA=dict(qty=q, ib_qty=4 * (q + 10), bot=q, hand=10.0,
                                                         unexplained=4 * (q + 10) - q - 10)))
    assert not frozen and o["stk"]["AAA"]["sh"] == 4 * q and o["splits"]["AAA"] == [["2026-12-22", 4.0]], (frozen, o)
    assert "AAA" not in orders(p), orders(p)
    # 4 for 1 the evening after a pyramid add of 12 filled, which the record does not have yet
    own3 = copy.deepcopy(own)
    own3["intent"]["AAA"] = {"close": "2026-12-22", "stk": 12, "etf": 0, "kinds": ["pyramid"], "atr": 3.0,
                             "sig": "D3-Brk", "px": 104.0}
    o, p, notes, frozen = evening(own3, f4, held(AAA=dict(qty=q + 12, ib_qty=4 * (q + 12), bot=q + 12,
                                                          hand=0.0, unexplained=3 * (q + 12))),
                                  [fill("AAA", "BUY", 12, 104.0, "2026-12-23")])
    assert not frozen and o["stk"]["AAA"]["sh"] == 4 * (q + 12) and o["stk"]["AAA"]["pyramided"], (frozen, o["stk"])
    # a count that does not fit is still left alone
    o, p, notes, frozen = evening(own, f4, held(AAA=dict(qty=q, ib_qty=4 * q + 9, bot=q, hand=0.0,
                                                         unexplained=3 * q + 9)))
    assert not frozen["AAA"]["stop_ok"] and "AAA" not in orders(p), frozen
    # only the last close was corrected: everything else stays
    f = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [100.0, 98.0, 99.0], 3.0)})
    f["px"]["AAA"]["c"][-3] = 100.0
    own2 = copy.deepcopy(own)
    own2["stk"]["AAA"]["px_prev"] = [f["dates"][-3], 100.0]
    o, p, notes, frozen = evening(own2, f, held(AAA=q))
    assert not frozen and abs(o["stk"]["AAA"]["entry"] - 100.0) < 1e-9, o["stk"]["AAA"]
    print("t8 dividends and splits re-scale the record; a split one side lacks is left alone OK")


def t9_a_price_that_is_not_believed_changes_nothing():
    own, q, _ = bought()
    f = facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 104.0], 3.0)})
    own, _, _, _ = evening(own, f, held(AAA=q), [fill("AAA", "BUY", q, 100.0, "2026-12-22")])
    f = facts("2026-12-23", 3031, px={"AAA": ("US", 1, [100.0, 104.0, 1040.0], 3.0)})
    o, p, _, frozen = evening(own, f, held(AAA=q), doubt={"AAA": "IB says 104"})
    assert "AAA" in frozen and "AAA" not in orders(p)
    assert o["stk"]["AAA"] == own["stk"]["AAA"], "a wrong price reached the record"
    assert abs(o["returns"][-1]) < 1e-9, o["returns"][-1]
    # corrected the next evening: worked through as if nothing had happened
    f = facts("2026-12-24", 3032, px={"AAA": ("US", 1, [100.0, 104.0, 104.0, 105.0], 3.0)})
    o, p, _, frozen = evening(o, f, held(AAA=q))
    assert not frozen and o["stk"]["AAA"]["hw"] == 105.0 and o["stk"]["AAA"]["bars"] == 3
    # a fund whose price is not believed is valued at the last one that was
    own, _, _, _ = evening(None, facts(), held(BIL=200), cash={"USD": 5000.0})
    f = facts("2026-12-22", 3030, funds={"BIL": [91.5] * 7 + [9.15]})
    _, p, _, _ = evening(own, f, held(BIL=200), cash={"USD": 5000.0}, doubt={"BIL": "IB says 91.5"})
    assert abs(p["trading_nav_hkd"] - (200 * 91.5 + 5000) * 7.8) < 1, p["trading_nav_hkd"]
    print("t9 a price IB does not confirm moves no stop, no high, no size and no order OK")


def t10_one_plan_per_close():
    f = facts(cands=[("AAA", "US", 1, 100.0, 3.0), ("BBB", "US", 1, 50.0, 2.0)])
    own, p, _, _ = evening(None, f, status=lambda o: ("REJECTED" if o["symbol"] == "BBB" else "sent", o["qty"]))
    again = O.again(own, f, {}, {"AAA"})
    assert [(o["symbol"], o["action"]) for o in again] == [("BBB", "BUY")], again
    own = O.note_again(own, f, [{"symbol": "BBB", "action": "BUY", "qty": again[0]["qty"], "status": "sent"}])
    assert O.again(own, f, {}, set()) == [] and "BBB" in own["intent"]
    assert O.again(own, facts("2026-12-22", 3030), {}) is None
    # a sale IB did not take is not repeated once the shares are gone
    own, p, _, _ = evening(None, facts(stress=True, w_market=0.3), held(QQQ=30), status="REJECTED")
    s = [o for o in O.again(own, facts(stress=True, w_market=0.3), held(QQQ=30)) if o["action"] == "SELL"]
    assert s and not [o for o in O.again(own, facts(stress=True, w_market=0.3), {}) if o["action"] == "SELL"]
    print("t10 a second run on a close sends only what IB did not take the first time OK")


def t11_a_rebalance_that_fell_on_a_missed_evening_is_made_up():
    own, _, _, _ = evening(None, facts(bar=3029), held(BIL=100), cash={"USD": 200.0})
    quiet = facts("2026-12-22", 3032, funds={})
    _, p, _, _ = evening(own, quiet, held(BIL=100), cash={"USD": 9000.0})          # 3030 was missed
    assert orders(p).get("BIL", ("",))[0] == "BUY" and "15-session" in p["market"]["rebalance"][0], p["market"]
    own2 = dict(own, bar=3031)
    _, p, _, _ = evening(own2, quiet, held(BIL=100), cash={"USD": 9000.0})
    assert "BIL" not in orders(p), orders(p)
    # a fund order IB refused: tried again the next evening
    own3, p, _, _ = evening(own, quiet, held(BIL=100), cash={"USD": 9000.0}, status="REJECTED")
    want = orders(p)["BIL"][1]
    assert own3["retry"] == {"BIL": want}, own3["retry"]
    own4, p, _, _ = evening(own3, facts("2026-12-23", 3033), held(BIL=100), cash={"USD": 9000.0})
    assert orders(p)["BIL"] == ("BUY", want, "fund") and not own4["retry"], (orders(p), want)
    assert p["market"]["rebalance"] == [], p["market"]                # the rest only, no new weights
    print("t11 the 15-session fund rebalance is made up for after a missed or refused one OK")


def t12_taken_over_holdings():
    f = facts(px={"MSFT": ("US", 1, [500.0], 8.0)})
    own, p, notes, _ = evening(None, f, held(MSFT=dict(qty=3, avg=490.0, stop=481.29)))
    r = own["stk"]["MSFT"]
    assert r["stop"] == 481.29 and r["sig"] == "taken over" and "MSFT" not in orders(p), r   # 500-32 < 481.29
    assert any("takes it over" in n for n in notes)
    # a holding the facts do not price: only its stored stop, and it fills a place
    own, p, _, frozen = evening(None, facts(), held(ZZZ=dict(qty=3, avg=100.0, stop=90.0)))
    assert frozen["ZZZ"]["stop_ok"] and p["market"]["slots_used"] == 1 and "ZZZ" not in orders(p)
    print("t12 a holding handed over keeps its higher cut-loss; one without prices is left to it OK")


def t13_blocked_reserved_and_working():
    f = facts(cands=[("AAA", "US", 1, 100.0, 3.0), ("BBB", "US", 1, 50.0, 2.0)])
    _, p, _, _ = evening(None, f, blocked={"AAA"})
    assert "AAA" not in orders(p) and "BBB" in orders(p) and "AAA" in p["wanted"]
    _, p, _, _ = evening(None, f, working={"AAA"}, reserved={"AAA": 19000.0})
    assert "AAA" not in orders(p) and p["market"]["slots_used"] == 1
    assert abs(p["trading_nav_hkd"] - (25000 * 7.8 + 19000)) < 1
    full = {"N%d" % k: 1000.0 for k in range(10)}
    _, p, _, _ = evening(None, f, reserved=full)
    assert "AAA" not in orders(p) and any("no free slot" in s["reason"] for s in p["skips"]), p["skips"]
    print("t13 phone-sold names, waiting orders and full slots are respected OK")


def t14_no_rule_ever_spends_more_than_there_is():
    rng = random.Random(7)
    n = sells = 0
    for trial in range(400):
        px, h, fills = {}, {}, []
        f0 = facts(cands=[("S%d" % k, rng.choice(["US", "US", "JP", "HK"]), 1, 1.0, 1.0) for k in range(0)])
        names = []
        for k in range(rng.randint(0, 12)):
            mk = rng.choice(["US", "US", "JP", "HK"])
            s = "S%d" % k + {"US": "", "JP": ".T", "HK": ".HK"}[mk]
            c = {"US": rng.uniform(5, 900), "JP": rng.uniform(300, 9000), "HK": rng.uniform(2, 400)}[mk]
            lot = 1 if mk == "US" else 100
            path = [c * (1 + rng.uniform(-.12, .12)) for _ in range(8)]
            px[s] = (mk, lot, path, c * 0.03)
            names.append((s, mk, lot, path[-1], c * 0.03))
        for s, mk, lot, p_, a in names:
            if rng.random() < 0.6:
                h[s] = {"qty": lot * rng.randint(1, 40 if mk == "US" else 2), "mk": mk, "avg": p_ * rng.uniform(.8, 1.2)}
                h[s]["ib_qty"] = h[s]["qty"]
        for s in O.FUNDS:
            if rng.random() < 0.25:
                h[s] = {"qty": rng.randint(1, 120), "mk": "US"}
                h[s]["ib_qty"] = h[s]["qty"]
        cand = [x for x in names if x[0] not in h]
        cash = {"USD": rng.choice([0, 50, 4000, 25000]), "JPY": rng.choice([0, 300000]),
                "HKD": rng.choice([0, 0, 20000]), "EUR": rng.choice([0, 3000])}
        f = facts(px=px, cands=cand, bar=rng.choice([3029, 3030]), stress=rng.random() < .4,
                  w_market=rng.choice([1.0, 0.65, 0.3]), cpi_cut=rng.choice([0.0, 0.35]),
                  def_score={s: rng.uniform(-1, 2) for s in O.DEF_FUNDS},
                  idle_score={s: rng.uniform(-1, 2) for s in O.IDLE_FUNDS})
        own = O.new_state(f)
        own["bar"] = f["bar"] - 1
        notes, frozen = O.catch_up(own, f, h)
        before = json.dumps(own, sort_keys=True)
        p = O.plan(own, f, cash, {"JPY": 1000.0}, {"EUR": 8.4}, frozen=frozen)
        assert json.dumps(own, sort_keys=True) == before, "plan() changed the state it was given"
        fx = {"USD": 7.8, "JPY": 0.05, "HKD": 1.0, "EUR": 8.4}
        money = sum(v * fx[c] for c, v in cash.items())
        spent = 0.0
        for o in p["orders"]:
            n += 1
            assert isinstance(o["qty"], int) and o["qty"] > 0 and o["qty"] % o["lot"] == 0, o
            if o["action"] == "SELL":
                sells += 1
                assert o["qty"] <= h[o["symbol"]]["qty"], (o, h[o["symbol"]])
            else:
                spent += o["est_hkd"]
        assert spent <= money + 1.0, (spent, money, p["orders"])
        held_after = {s: v["qty"] for s, v in h.items()}
        for o in p["orders"]:
            held_after[o["symbol"]] = held_after.get(o["symbol"], 0) + (1 if o["action"] == "BUY" else -1) * o["qty"]
        assert min(held_after.values(), default=0) >= 0
        new_stocks = [o for o in p["orders"] if o["kind"] == "entry"]
        assert len([s for s in h if s not in O.FUNDS]) + len(new_stocks) <= max(10, len([s for s in h if s not in O.FUNDS]))
    assert n > 800 and sells > 300, (n, sells)
    print(f"t14 {n} orders over 400 random accounts: never more than is held or than the cash OK")


def t15_returns_ignore_money_paid_in():
    own, _, _, _ = evening(None, facts(), held(BIL=100), cash={"USD": 5000.0})
    f = facts("2026-12-22", 3030, funds={"BIL": [91.5] * 7 + [92.415]})           # +1%
    a, p, _, _ = evening(own, f, held(BIL=100), cash={"USD": 50000.0})             # US$45,000 paid in
    nav0 = (100 * 91.5 + 5000) * 7.8
    assert abs(a["returns"][-1] - 100 * 0.915 * 7.8 / nav0) < 1e-9, a["returns"][-1]
    assert len(a["returns"]) == 20
    print("t15 a deposit is not a gain in V19's volatility figure OK")


def t16_bad_facts_are_refused():
    good = facts(cands=[("AAA", "US", 1, 100.0, 3.0)])
    for k, v in (("schema", "x"), ("close", "2026-12-18"), ("bar", None), ("w_market", 0), ("fx", {}),
                 ("funds", {}), ("seed", {}), ("cpi_cut", 0.2), ("stress", 1), ("px", None)):
        assert O.facts_problem(dict(good, **{k: v})), k
    assert O.facts_problem(None) and O.facts_problem([]) and O.facts_problem({})
    b = copy.deepcopy(good); b["funds"]["BIL"][-1] = None
    assert O.facts_problem(b)
    b = copy.deepcopy(good); b["cands"][0]["px"] = float("nan")
    assert O.facts_problem(b)
    print("t16 facts with anything missing or odd are refused as a whole OK")


def t17_accepted_words():
    for s in ("sent", "filled", "Filled", "pending", "ok"):
        assert O.accepted(s), s
    for s in (None, "", "skipped", "REJECTED", "not sent", "dry"):
        assert not O.accepted(s), s
    print("t17 what counts as taken by IB OK")


def t18_a_cut_order_is_remembered_at_its_real_size():
    f = facts(cands=[("AAA", "US", 1, 100.0, 3.0)])
    own, p, _, _ = evening(None, f, status=lambda o: ("sent", 10 if o["symbol"] == "AAA" else o["qty"]))
    assert own["intent"]["AAA"]["stk"] == 10
    # SMH can be a stock and a fund at once: the order's own split decides
    assert O._split_change("SMH", 0, 5, 12, {"stk": 7, "etf": 0}) == (7, 5)
    assert O._split_change("SMH", 7, 5, 5, {"stk": -7, "etf": 0}) == (0, 5)
    assert O._split_change("SMH", 7, 5, 0, None) == (0, 0)
    assert O._split_change("AAA", 7, 0, 4, None) == (4, 0)
    assert O._split_change("BIL", 0, 5, 9, None) == (0, 9)
    print("t18 an order cut on the way out, and a name that is stock and fund at once OK")


def t19_the_first_evening_and_cut_fund_orders():
    """Antigravity's audit of 20 Dec and the review of 21 Dec 2026."""
    sc = {s: -1.0 for s in O.DEF_FUNDS}
    sc.update(TBF=1.0, USDU=0.9)
    seed = {"vt_w": 1.0, "was_defensive": True, "returns": [0.001, -0.001] * 10}
    df = lambda *a, **k: facts(*a, stress=True, w_market=0.3, def_score=sc, seed=seed, **k)
    f = df()                                                           # defensive; bar 3029, not due
    h = held(TBF=200, USDU=200)
    cash = {"USD": 5000.0, "JPY": 345889.0}
    _, p, _, _ = evening(None, f, h, cash=cash)
    assert p["market"]["rebalance"] == [] and not p["orders"], (p["market"], orders(p))
    first, p, _, _ = evening(O.new_state(f, takeover=True), f, h, cash=cash)
    assert p["market"]["rebalance"][0] == "V19's first evening on this account", p["market"]
    assert orders(p).get("BIL", ("",))[0] == "BUY" and not first["first"], orders(p)
    # a fund buy IB took at a cut size (one funding pass, one currency): topped up the next evening
    cut = lambda o: ("sent", o["qty"] // 2 if o["symbol"] == "BIL" else o["qty"])
    f1 = df("2026-12-21", 3031)                                         # 3032 is no rebalance bar
    own, p, _, _ = evening(O.new_state(f1, takeover=True), f1, h, cash=cash, status=cut)
    bil = [o for o in own["done"]["orders"] if o["symbol"] == "BIL"][0]
    rest = bil["qty"] - bil["qty"] // 2
    assert bil["cut"] and own["retry"] == {"BIL": rest} and own["intent"]["BIL"]["etf"] == bil["qty"] // 2, bil
    f2 = df("2026-12-22", 3032)
    after = {"TBF": 200, "USDU": 200}
    for o in own["done"]["orders"]:                                     # what IB did with them
        after[o["symbol"]] = after.get(o["symbol"], 0) + (1 if o["action"] == "BUY" else -1) * o["got"]
    h2 = held(**after)
    nxt, p2, _, _ = evening(own, f2, h2, cash={"USD": 5000.0 - bil["got"] * 91.5 - 2.0, "JPY": 345889.0})
    assert p2["market"]["rebalance"] == [] and orders(p2) == {"BIL": ("BUY", rest, "fund")}, (p2["market"], orders(p2))
    assert "rest of the last fund order" in p2["orders"][0]["reason"] and not nxt["retry"], p2["orders"]
    # a repeat run on the same close that gets a refused fund order through clears the flag
    own, p, _, _ = evening(O.new_state(f, takeover=True), f, h, cash=cash,
                           status=lambda o: ("skipped" if o["symbol"] == "BIL" else "sent", o["qty"]))
    assert own["retry"].get("BIL")
    rep = O.again(own, f, h)
    own = O.note_again(own, f, [{"symbol": o["symbol"], "action": o["action"], "qty": o["qty"],
                                 "status": "sent"} for o in rep])
    assert not own["retry"] and "BIL" in own["intent"], own["retry"]
    print("t19 the take-over evening sets the fund sleeve; a cut or refused fund order is made up OK")


def t20_entry_price_and_partial_moves():
    # a stock entry netted with a fund sale of the same name: one SELL fill, no BUY. The record's
    # entry is the planned price, never IB's average cost of the old fund lots
    f = facts(px={"GLD": ("US", 1, [380.0], 6.0)})
    own = O.new_state(f)
    own["funds"]["GLD"] = {"sh": 50, "last_px": 380.0}
    own["intent"]["GLD"] = {"close": f["close"], "stk": 20, "etf": -40, "kinds": [], "atr": 6.0,
                            "sig": "E-Dip", "px": 380.0}
    f2 = facts("2026-12-22", 3030, px={"GLD": ("US", 1, [380.0, 384.0], 6.0)})
    o, p, _, _ = evening(own, f2, held(GLD=dict(qty=30, avg=300.0)),
                         [fill("GLD", "SELL", 20, 381.0, "2026-12-22")])
    r = o["stk"]["GLD"]
    assert r["sh"] == 20 and r["entry"] == 380.0 and o["funds"]["GLD"]["sh"] == 10, (r, o["funds"])
    assert not r["pending_part"], r                                       # 384 < 380 + 1.5 x 6
    # a fresh buy that is the whole position: IB's average cost is its fill when no fill is seen
    own, q, _ = bought()
    o, _, _, _ = evening(own, facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 103.0], 3.0)}),
                         held(AAA=dict(qty=q, avg=101.25)))
    assert o["stk"]["AAA"]["entry"] == 101.25, o["stk"]["AAA"]
    # a trim that filled in part still counts as a trim (V19's buy-back rule applies to it)
    own, q, _ = bought()
    own, _, _, _ = evening(own, facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 103.0], 3.0)}),
                           held(AAA=q), [fill("AAA", "BUY", q, 100.0, "2026-12-22")])
    own["intent"]["AAA"] = {"close": "2026-12-22", "stk": -10, "etf": 0, "kinds": ["trim"],
                            "atr": None, "sig": None, "px": 103.0}
    o, _, _, _ = evening(own, facts("2026-12-23", 3031, px={"AAA": ("US", 1, [100.0, 103.0, 104.0], 3.0)}),
                         held(AAA=q - 7), [fill("AAA", "SELL", 7, 103.0, "2026-12-23")])
    assert o["stk"]["AAA"]["sh"] == q - 7 and o["stk"]["AAA"]["was_trimmed"], o["stk"]["AAA"]
    print("t20 a netted entry keeps its planned price; a part-filled trim is still a trim OK")


def t21_the_rest_of_a_fund_order_is_tried_twice_and_never_reshuffles():
    """A fund IB refuses every time (no permission): its rest is tried on the next two evenings
    only, and nothing else in the sleeve moves, even when the scores have changed (gaps review
    of 21 Dec 2026)."""
    calm = lambda end, bar, top: facts(end, bar, idle_score=dict({s: -1.0 for s in O.IDLE_FUNDS},
                                                                  **{top: 2.0, "QQQ": 1.5}))
    never = lambda o: ("REJECTED" if o["symbol"] == "GLD" else "sent", o["qty"])
    f = calm("2026-12-21", 3030, "GLD")                                  # a rebalance bar
    own, p, _, _ = evening(None, f, cash={"USD": 25000.0}, status=never)
    assert "the 15-session rebalance" in p["market"]["rebalance"], p["market"]
    g, q = orders(p)["GLD"][1], orders(p)["QQQ"][1]
    assert own["retry"] == {"GLD": g}, own["retry"]
    h = held(QQQ=q, BIL=orders(p).get("BIL", (0, 0))[1])
    left = 25000.0 - sum(o["qty"] * o["px_local"] for o in p["orders"] if o["symbol"] != "GLD") - 5.0
    sent = []
    for k, (day, bar) in enumerate((("2026-12-22", 3031), ("2026-12-23", 3032), ("2026-12-24", 3033))):
        f = calm(day, bar, "SMH")                                       # SMH now on top: no reshuffle
        own, p, _, _ = evening(own, f, h, cash={"USD": left}, status=never)
        sent.append(orders(p))
        assert p["market"]["rebalance"] == [], p["market"]
    assert sent[0] == {"GLD": ("BUY", g, "fund")} and sent[1] == {"GLD": ("BUY", g, "fund")}, sent
    assert sent[2] == {} and not own["retry"] and own["retry_n"] == 0, (sent, own["retry"])
    print("t21 the rest of a refused fund order is tried twice, then left; nothing else moves OK")


def t22_names_the_bot_cannot_buy_give_way():
    """A signal for a stock the owner holds by hand gives its place and its money to the next
    signal; a fund the owner holds by hand gives its share to BIL (gaps review, 21 Dec 2026)."""
    cands = [("AAA", "US", 1, 100.0, 3.0), ("BBB", "US", 1, 50.0, 2.0), ("CCC", "US", 1, 40.0, 2.0)]
    f = facts("2026-12-17", 3031, cands=cands)
    _, p0, _, _ = evening(None, f, held(BIL=218), cash={"USD": 5600.0})
    _, p1, _, _ = evening(None, f, held(BIL=218), cash={"USD": 5600.0},
                          nobuy={"AAA": "the owner holds AAA by hand"})
    assert "AAA" in orders(p0) and "AAA" not in orders(p1), (orders(p0), orders(p1))
    assert any(s["symbol"] == "AAA" and "by hand" in s["reason"] for s in p1["skips"]), p1["skips"]
    # without AAA's claim on the cash, CCC gets its whole slot and no fund is sold to pay for it
    assert orders(p1)["CCC"][1] > orders(p0)["CCC"][1] and "BIL" not in orders(p1), (orders(p0), orders(p1))
    # a fund: its weight goes to BIL instead of staying as cash
    f = facts("2026-12-21", 3030, idle_score=dict({s: -1.0 for s in O.IDLE_FUNDS}, GLD=2.0, QQQ=1.5))
    _, pa, _, _ = evening(None, f, cash={"USD": 25000.0})
    _, pb, _, _ = evening(None, f, cash={"USD": 25000.0}, nobuy={"GLD": "the owner holds GLD by hand"})
    assert "GLD" in orders(pa) and "GLD" not in orders(pb), (orders(pa), orders(pb))
    assert orders(pb)["BIL"][1] > orders(pa).get("BIL", (0, 0, 0))[1], (orders(pa), orders(pb))
    assert orders(pb)["QQQ"] == orders(pa)["QQQ"], (orders(pa), orders(pb))
    print("t22 a name the owner holds by hand gives its place to the next signal, a fund's share to BIL OK")


def t23_the_rest_owed_and_the_engine_s_triggers():
    """Second review of 21 Dec 2026: the rest still owed counts as held for V19's triggers; BIL
    held by hand is not planned; what the cash cannot pay is kept; a split keeps the money."""
    base = dict(stress=True, w_market=0.23,
                def_score=dict({s: -1.0 for s in O.DEF_FUNDS}, TLT=1.5, USDU=1.0),
                seed={"vt_w": 1.0, "was_defensive": True, "returns": [0.001, -0.001] * 10})
    refuse_tlt = lambda o: ("REJECTED" if o["symbol"] == "TLT" else "sent", o["qty"])
    own, p1, _, _ = evening(None, facts("2026-12-17", 3030, cpi_cut=0.0, **base), cash={"USD": 25000.0},
                            status=refuse_tlt)
    assert own["retry"].get("TLT"), own["retry"]
    h = held(**{o["symbol"]: o["qty"] for o in p1["orders"] if o["symbol"] != "TLT"})
    left = 25000.0 - sum(o["qty"] * o["px_local"] for o in p1["orders"] if o["symbol"] != "TLT") - 5.0
    _, p2, _, _ = evening(own, facts("2026-12-18", 3031, cpi_cut=0.35, **base), h, cash={"USD": left})
    assert "TLT has to go" in p2["market"]["rebalance"] and "TLT" not in orders(p2), (p2["market"], orders(p2))
    # BIL held by hand: not planned, and nothing owed for it afterwards
    f = facts("2026-12-21", 3030, idle_score=dict({s: -1.0 for s in O.IDLE_FUNDS}, GLD=2.0, QQQ=1.5))
    own, p, _, _ = evening(None, f, cash={"USD": 25000.0}, nobuy={"BIL": "the owner holds BIL by hand"})
    assert "BIL" not in orders(p) and not own["retry"], (orders(p), own["retry"])
    # the rest the cash cannot pay is kept for the next evening, at most MAX_RETRY evenings
    never = lambda o: ("REJECTED" if o["symbol"] == "GLD" else "sent", o["qty"])
    own, p, _, _ = evening(None, f, cash={"USD": 25000.0}, status=never)
    g = own["retry"]["GLD"]
    hh = held(**{o["symbol"]: o["qty"] for o in p["orders"] if o["symbol"] != "GLD"})
    calm = lambda end, bar: facts(end, bar, idle_score=dict({s: -1.0 for s in O.IDLE_FUNDS}, GLD=2.0, QQQ=1.5))
    own2, p2, _, _ = evening(own, calm("2026-12-22", 3031), hh, cash={"USD": 3000.0}, uns={"USD": 22000.0})
    part = orders(p2)["GLD"][1]
    assert 0 < part < g and own2["retry"] == {"GLD": g - part} and own2["retry_n"] == 1, (part, g, own2["retry"])
    own3, p3, _, _ = evening(own2, calm("2026-12-23", 3032), held(**dict({k: v["qty"] for k, v in hh.items()},
                                                                         GLD=part)), cash={"USD": 25000.0})
    assert orders(p3) == {"GLD": ("BUY", g - part, "fund")} and not own3["retry"], (orders(p3), own3["retry"])
    # a 2-for-1 split between the two evenings: the same money's worth, in today's shares
    own, p, _, _ = evening(None, f, cash={"USD": 25000.0}, status=never)
    half = calm("2026-12-22", 3031)
    half["funds"]["GLD"] = [x / 2 for x in half["funds"]["GLD"]]
    _, p4, _, _ = evening(own, half, hh, cash={"USD": 25000.0})
    assert orders(p4)["GLD"][1] == 2 * g, (orders(p4), g)
    print("t23 the rest owed counts for V19's triggers, survives a cash shortfall and a split OK")


if __name__ == "__main__":
    for name, fn in sorted(globals().copy().items(), key=lambda x: (len(x[0].split("_")[0]), x[0])):
        if name[0] == "t" and name[1:2].isdigit():
            fn()
    print("ALL V19 OWN-ACCOUNT RULE TESTS PASS")
