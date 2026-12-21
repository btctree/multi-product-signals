#!/usr/bin/env python3
"""Golden tests: the bot's V19 mode and its D3E1-mode dry run (build of 2026-12-15).

Run from this directory:  python test_v19_mode.py

The owner approved V19-Cap30-Live to replace D3+E1, to ship OFF: LIVE_MODEL =
"D3E1" stays the default and D3+E1 must behave exactly as before, while every
run works out the V19 plan it WOULD send and sends nothing for it. Locked down
here, through the REAL run(), place(), ensure_ccy, funding and FX code - only the
broker, the rates, the clock and (where said) the planner are stubbed:

  * D3E1 mode sends byte-for-byte the orders of the pre-V19 bot: one full run()
    of the code at BASE_COMMIT and one of this code, same fake broker, every
    order call (stock and FX) compared - and the same with the dry run off;
  * the dry run sends NOTHING for a V19 plan item: no order, no FX, no funding
    call, no state write - a fake broker records any order touching a plan
    symbol and the test fails on one;
  * the what-if preview: ib_orders.whatif reaches only .../orders/whatif (never
    /orders, never /reply, never the orders ledger); the dry run asks it once
    per planned BUY on the Web API client and never places; any other client
    is reported "not offered";
  * V19 mode: no D3+E1 exit or entry; sells first (market at the next open),
    buys as DAY limits at quote x 1.005, lots, the quote guard, the planned
    value x 1.01 cap (no HK$50k cap), one-pass funding under the HKD rule;
    3042.HK/3046.HK may be bought, other crypto never; parking off; shadows tag
    nothing; V19 buys are recorded "model": "V19";
  * two runs never duplicate an order, even with a planner that ignores
    working orders; a stale or missing book buys nothing; the bot's own guards
    drop a planner's sale of a hand holding, an over-sale, a non-book buy;
  * rollback: V19_UNWIND_ON_ROLLBACK sells V19 holdings at the next D3E1 run;
  * HKEX board lots for 3042.HK and 3046.HK (100, HKSCC circular);
  * the digest: a "V19 dry run - not traded" section in D3E1 mode, V19's
    orders as the SELL/BUY lists in V19 mode;
  * option A, the first V19 run from data/bot_state.json's real positions: the
    order calls it would make, FX conversions included, printed.

Nothing here touches /root, the network or a broker: every path is a temp dir.
"""
import importlib
import io
import json
import math
import os
import subprocess
import tempfile
import types
from datetime import date, datetime, timezone
from pathlib import Path

os.environ.setdefault("IB_BACKEND", "web")
import testenv                                     # noqa: E402
_TMP = testenv.isolate("mps-v19mode-")
(_TMP / "repo" / "execution").mkdir(parents=True)
(_TMP / "repo" / "data").mkdir()
os.environ.pop("EXCLUDED_CASH", None)
for _v in ("MAX_ORDER_BASE", "TARGET_POSITIONS", "DAILY_LOSS_KILL", "LIMIT_BUFFER",
           "FX_CONVERT", "FX_FUND_NONBASE", "BASE_FUND_BUFFER", "HK_ENABLED",
           "MAX_HOLD_BARS", "CONFIRM_FIRST"):
    os.environ.pop(_v, None)

import alerts                                      # noqa: E402
import broker                                      # noqa: E402
import daily_signal as ds                          # noqa: E402
import ib_bot                                      # noqa: E402
ib_bot.V19_OWN_ACCOUNT = False   # pinned: this suite covers the copy mode (the rollback); V19's rules on the own account: test_v19_own_bot.py
ib_bot.LIVE_MODEL = "D3E1"   # pinned: each test that needs V19 patches it explicitly; V19 is the shipped model since 2026-12-16
import ib_orders                                   # noqa: E402
import ib_web                                      # noqa: E402
testenv.assert_isolated()
ds.log = lambda *a, **k: None

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
BASE = ib_bot.BASE_CCY
# The pre-V19 bot: origin/main when the V19 build began. Move this pin only when
# D3+E1 itself is deliberately changed later.
BASE_COMMIT = "d5a8e301"
# Fri 2026-12-11 23:35 UTC: the US close of the 11th has settled, Tokyo and HK
# are in their weekend, Europe is shut - every market is decidable.
RUN_AT = datetime(2026, 12, 11, 23, 35, 20, tzinfo=timezone.utc)
TODAY = date.today().isoformat()
HKD_PER = {"HKD": 1.0, "USD": 7.78, "JPY": 0.0518, "EUR": 8.70, "GBP": 10.4}


def rate(ib_, a, b):
    if a == b:
        return 1.0
    if a in HKD_PER and b in HKD_PER:
        return HKD_PER[a] / HKD_PER[b]
    return 0.0


REGS = ("_FX_COMMITTED", "_FX_PENDING_CCY", "_FX_PENDING", "_EARMARK_RUN", "_EXC_APPLIED",
        "_POCKET_RUN", "_RESERVE_OK", "_RUN_CONFIG", "_TICK_CACHE", "_RATE_CACHE",
        "_STALE_RATES", "_RUN_V19")


class Patch:
    def __init__(self, mod, **kw):
        self.mod, self.kw, self.old = mod, kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.mod, k)
            setattr(self.mod, k, v)
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(self.mod, k, v)
        for reg in REGS:
            r = getattr(self.mod, reg, None)
            if r is not None and hasattr(r, "clear"):
                r.clear()
        if hasattr(self.mod, "PLACED"):
            del self.mod.PLACED[:]


_CIDS = {}


def contract(sym, ccy="USD", sec="STK"):
    c = broker.Contract(sym, sec, ccy)
    c.conId = _CIDS.setdefault((sym, ccy, sec), 1000 + len(_CIDS))
    return c


class Working:
    """One openTrades row: an order IB has accepted and not yet filled."""

    def __init__(self, sym, ccy, action, qty, lmt, status="PreSubmitted", sec="STK",
                 coid=None, order_id=None):
        self.coid, self.order_id = coid, order_id
        self.contract = contract(sym, ccy, sec)
        self.order = broker.Order(action, qty, "LMT" if lmt else "MKT", lmt)
        self.orderStatus = broker._OrderStatus(status)
        self.log = []


class FakeIB:
    """A broker that records EVERY order call, stock and FX. Conversions fill at
    the test rates (moving the balances); stock orders are accepted unfilled.
    working_after: placed stock orders become working rows (a second run sees
    them). watch: symbols that must never be ordered (V19 plan items in D3E1
    mode) - an order on one is recorded in self.violations."""

    def __init__(self, cash, held=(), working=(), quotes=None, refuse=(), netliq=200000.0,
                 watch=(), working_after=False):
        self.cash, self.held, self.working = dict(cash), list(held), list(working)
        self.quotes, self.refuse = dict(quotes or {}), set(refuse)
        self.netliq, self.watch, self.working_after = netliq, set(watch), working_after
        self.calls, self.violations, self.qualified, self.tickers = [], [], [], []
        self.events = []          # every price, lookup and order call, in order

    def accountValues(self):
        out = [broker.AccountValue("NetLiquidation", str(self.netliq), BASE)]
        return out + [broker.AccountValue("CashBalance", str(v), c)
                      for c, v in self.cash.items()]

    def positions(self):
        return [broker.Position(contract(s, ccy), q, avg) for s, ccy, q, avg in self.held]

    def reqAllOpenOrders(self):
        pass

    def openTrades(self):
        return list(self.working)

    def sleep(self, *a):
        pass

    def qualifyContracts(self, *cs):
        self.qualified.extend(c.symbol for c in cs)
        self.events.extend(("qualify", c.symbol) for c in cs)
        return list(cs)

    def reqTickers(self, *cs):
        self.tickers.extend(c.symbol for c in cs)
        self.events.extend(("quote", c.symbol) for c in cs)
        return [broker.Ticker(last=self.quotes.get(c.symbol)) for c in cs]

    def placeOrder(self, c, order):
        sec = str(getattr(c, "secType", "") or "")
        self.events.append(("order", c.symbol))
        self.calls.append((sec, c.symbol, c.currency, order.action, order.totalQuantity,
                           order.orderType, order.lmtPrice, order.tif,
                           bool(getattr(order, "allow_price_cap", False))))
        if c.symbol in self.watch or (sec == "STK" and c.symbol.split(".")[0] in self.watch):
            self.violations.append((order.action, order.totalQuantity, c.symbol))
        t = broker.Trade(c, order)
        if sec == "CASH":
            base, quote, qty = c.symbol, c.currency, order.totalQuantity
            sign = 1 if order.action == "BUY" else -1
            self.cash[base] = self.cash.get(base, 0.0) + sign * qty
            self.cash[quote] = self.cash.get(quote, 0.0) - sign * qty * rate(None, base, quote)
            t.orderStatus = broker._OrderStatus("Filled")
            return t
        if c.symbol in self.refuse:
            t.orderStatus = broker._OrderStatus("Inactive")
            t.log.append(broker._LogEntry("order refused by IB"))
            return t
        t.orderStatus = broker._OrderStatus("Submitted")
        if self.working_after:
            self.working.append(Working(c.symbol, c.currency, order.action,
                                        order.totalQuantity, order.lmtPrice,
                                        coid="mps-%s" % c.symbol))
        return t

    def disconnect(self):
        pass


PAIRS = {frozenset(("EUR", "USD")): (12087792, "EUR.USD"),
         frozenset(("USD", "JPY")): (15016059, "USD.JPY"),
         frozenset(("USD", "HKD")): (12345777, "USD.HKD"),
         frozenset(("EUR", "JPY")): (14321016, "EUR.JPY"),
         frozenset(("HKD", "JPY")): (15016098, "HKD.JPY"),
         frozenset(("EUR", "HKD")): (14321015, "EUR.HKD")}


def fx_pair_conid(a, b):
    return PAIRS.get(frozenset((a, b)), (None, None))


def lots(ib_, c):
    if c.currency == "JPY":
        return 100
    if c.currency == "HKD":
        return ib_bot.hk_board_lot(c.symbol) or 0
    return 1


def bot_run(mod, ib, actions=(), state=None, cards=None, dry=False, data_extra=None,
            fetched=None, outbox=None, **extra):
    """One mod.run() (mod = ib_bot or the pre-V19 copy). Returns (exception or
    None, state on disk, log lines, published states, PLACED rows). outbox: an
    alert spool to share between runs (once-a-day alerts)."""
    d = Path(tempfile.mkdtemp(prefix="run-", dir=str(_TMP)))
    path = d / "state.json"
    path.write_text(json.dumps(state or {"map": {}, "pos": {}}), encoding="utf-8")
    alerts.DIR = Path(outbox) if outbox else d / "outbox"
    signals = {"generated": "2026-12-11", "actions": list(actions)}
    signals.update(data_extra or {})
    cards = cards or {}
    fetched = fetched if fetched is not None else []

    def get_json(url):
        fetched.append(url)
        if url == mod.SIGNALS_URL:
            return signals
        for ysym, card in cards.items():
            if url.endswith("/" + mod.safe_name(ysym) + ".json"):
                return {"card": card}
        raise AssertionError("unexpected fetch " + url)

    lines, published, rows = [], [], []

    def publish(ib_, st, nl):
        # what publish_state would carry: the state and this run's "v19" block
        published.append({"state": json.loads(json.dumps(st)),
                          "v19": mod._v19_block({}) if hasattr(mod, "_v19_block") else None})
        rows[:] = [{k: v for k, v in r.items() if k != "time"} for r in mod.PLACED]

    stubs = dict(
        STATE=path, IB=lambda: ib, connect_or_heal=lambda *a, **k: None,
        get_json=get_json, _now_utc=lambda: RUN_AT, publish_state=publish,
        fx_rate=rate, lot_size=lots, min_tick=lambda ib_, c: 0.01, confirm=lambda m: True,
        EXIT_ATTEMPTS=d / "exit_attempts.json", FILLS_LEDGER=d / "fills.jsonl",
        ADOPT=d / "adopt.json", log=lambda *a: lines.append(" ".join(str(x) for x in a)),
    )
    if hasattr(mod, "_v19_bot_fills"):
        # the bot's own fills, as the start-of-run executions read gives them:
        # none and complete unless a test says otherwise (a fake broker has no
        # executions endpoint)
        stubs["_v19_bot_fills"] = lambda: ([], True)
    stubs.update(extra)
    err = None
    with Patch(ib_orders, fx_pair_conid=fx_pair_conid), Patch(mod, **stubs):
        try:
            mod.run(dry=dry)
        except BaseException as e:
            err = e
        if not published:
            rows[:] = [{k: v for k, v in r.items() if k != "time"} for r in mod.PLACED]
    return err, json.loads(path.read_text(encoding="utf-8")), lines, published, rows


# ---------------------------------------------------------------- planners --
def book_targets(book):
    return ib_bot._v19_targets(book)


def fake_plan(book, *, positions, prices, fx_to_hkd, trading_nav_hkd, working, managed,
              settled_close, now_utc, net_working=True, weights=None):
    """A small stand-in for v19_adapter.plan_v19, to its contract: sells every
    managed holding off the book, sizes book targets at weight x trading NAV
    floored to the lot, nets working orders (unless told not to), and when the
    book is stale buys nothing and sells only stocks at or below their stop."""
    tg = book_targets(book)
    weights = weights or {r["ticker"]: r["weight_pct"]
                          for r in book.get("target_after_next_open") or []}
    stale = book.get("as_of_bar") != settled_close
    work = {}
    if net_working:
        for w in working:
            sgn = 1 if w["action"] == "BUY" else -1
            work[w["symbol"]] = work.get(w["symbol"], 0) + sgn * w["qty"]
    sells, buys, skips = [], [], []
    for sym, q in positions.items():
        if sym not in tg:
            if not stale:
                sells.append({"symbol": sym, "action": "SELL", "qty": int(q), "kind": "exit",
                              "reason": "not in the V19 book"})
        elif stale and tg[sym].get("stop") and prices[sym]["px"] <= tg[sym]["stop"]:
            sells.append({"symbol": sym, "action": "SELL", "qty": int(q), "kind": "exit",
                          "reason": "stop (stale book)"})
    if not stale:
        for sym, t in tg.items():
            p = prices.get(sym)
            r = fx_to_hkd.get(p["ccy"]) if p else None
            if not p or not r:
                skips.append(f"{sym}: no price or rate")
                continue
            lot = 1 if p["ccy"] == "USD" else (100 if p["ccy"] in ("JPY", "HKD") else 1)
            want = int(weights.get(sym, 0) / 100.0 * trading_nav_hkd / (p["px"] * r) / lot) * lot
            have = positions.get(sym, 0) + work.get(sym, 0)
            if want > have:
                buys.append({"symbol": sym, "action": "BUY", "qty": int(want - have),
                             "ccy": p["ccy"], "px_local": p["px"], "lot": lot,
                             "est_hkd": round((want - have) * p["px"] * r, 2),
                             "kind": "add" if positions.get(sym) else "entry",
                             "reason": "V19 target %.2f%%" % weights.get(sym, 0)})
            elif want < have and positions.get(sym):
                sells.append({"symbol": sym, "action": "SELL", "qty": int(have - want),
                              "kind": "trim" if want else "exit", "reason": "above target"})
    for o in sells:
        p = prices.get(o["symbol"]) or {"px": 0, "ccy": "USD"}
        o.update(ccy=p["ccy"], px_local=p["px"], lot=1,
                 est_hkd=round(o["qty"] * p["px"] * fx_to_hkd.get(p["ccy"], 0), 2))
    return {"ok": True, "refused": None, "stale": stale, "book_as_of": book.get("as_of_bar"),
            "trading_nav_hkd": trading_nav_hkd, "orders": sells + buys, "skips": skips,
            "targets": []}


def naive_plan(book, **kw):
    """A planner that ignores working orders: only the bot's guard stops a repeat."""
    return fake_plan(book, net_working=False, **kw)


def write_book(targets, as_of="2026-12-11", stocks=None):
    """A minimal v19_target_book/1 with target_after_next_open."""
    b = {"schema": "v19_target_book/1", "as_of_bar": as_of,
         "generated_utc": as_of + "T23:00:00Z", "model": "V19-Cap30-Live",
         "decided_on_close": as_of, "target_after_next_open": targets,
         "next_open": [], "stocks": stocks or [], "etfs": [], "cash_pct": 0}
    p = Path(tempfile.mkdtemp(prefix="book-", dir=str(_TMP))) / "v19_target_book.json"
    p.write_text(json.dumps(b), encoding="utf-8")
    return p, b


def tgt(sym, w, last, ccy="USD", kind="stock", stop=None, market="US"):
    return {"ticker": sym, "market": market, "kind": kind, "weight_pct": w, "stop": stop,
            "last": last, "ccy": ccy}


# The D3+E1 scenario every identity test runs: a regime-break exit, a calm
# holding, a JP holding, a hand-bought holding, a working buy, US/JP/EU buys
# that need an FX conversion, a crypto row, and a refused order.
D3_STATE = {"map": {"ACN": "ACN", "TMO": "TMO", "9843": "9843.T"},
            "pos": {"ACN": {"entry": 250.0, "hw": 260.0, "stop": 220.0, "entry_date": TODAY},
                    "TMO": {"entry": 690.0, "hw": 700.0, "stop": 640.0, "entry_date": TODAY},
                    "9843.T": {"entry": 3450.0, "hw": 3500.0, "stop": 3150.0,
                               "entry_date": TODAY}}}
D3_CARDS = {"ACN": {"price": 240.0, "sma200": 250.0, "atr": 5.0},          # regime break
            "TMO": {"price": 700.0, "sma200": 600.0, "atr": 10.0},
            "9843.T": {"price": 3500.0, "sma200": 3000.0, "atr": 50.0}}
D3_HELD = [("ACN", "USD", 6, 245.0), ("TMO", "USD", 2, 690.0), ("9843", "JPY", 100, 3472.0),
           ("HAND", "USD", 5, 50.0)]
D3_CASH = {"USD": 150.0, "JPY": 400000.0, "EUR": 1500.0, "HKD": 2.0, "GBP": 800.0}
D3_ACTIONS = [{"symbol": "NEWA", "action": "BUY", "price": 100.0, "score": 95, "market": "US",
               "stop": 88.0, "tier": 0, "signal": "E", "mom": 0.5},
              {"symbol": "SAP.DE", "action": "BUY", "price": 200.0, "score": 90, "market": "EU",
               "stop": 176.0, "tier": 0, "signal": "E", "mom": 0.4},
              {"symbol": "7203.T", "action": "BUY", "price": 2900.0, "score": 85,
               "market": "JP", "stop": 2550.0, "tier": 0, "signal": "E", "mom": 0.3},
              {"symbol": "REFU", "action": "BUY", "price": 50.0, "score": 80, "market": "US",
               "stop": 44.0},
              {"symbol": "ETH-USD", "action": "BUY/HOLD", "price": 2300.0, "score": 99,
               "market": "CRYPTO"},
              {"symbol": "TMO", "action": "BUY/HOLD", "price": 700.0, "score": 70}]
D3_BOOK_TARGETS = [tgt("TBF", 26.0, 25.5, kind="etf"), tgt("COP", 5.0, 128.0, stop=120.0),
                   tgt("TMO", 2.0, 671.0, stop=640.0), tgt("3042.HK", 3.0, 80.0, "HKD",
                                                           kind="etf", market="HK")]


def d3_ib(watch=()):
    return FakeIB(D3_CASH, held=D3_HELD, working=[Working("VLO", "USD", "BUY", 4, 421.38)],
                  quotes={"NEWA": 100.5, "SAP": 201.0, "TBF": 25.6, "COP": 128.5},
                  refuse={"REFU"}, watch=watch)


def load_base():
    """The pre-V19 ib_bot (BASE_COMMIT) as a module, or None without git."""
    try:
        r = subprocess.run(["git", "-C", str(REPO), "show", BASE_COMMIT + ":execution/ib_bot.py"],
                           capture_output=True, timeout=60)
    except Exception:
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    src = r.stdout.decode("utf-8")
    assert "LIVE_MODEL" not in src and "v19_shadow" not in src, "BASE_COMMIT is not pre-V19"
    mod = types.ModuleType("ib_bot_base")
    mod.__file__ = ib_bot.__file__
    exec(compile(src, "ib_bot_base.py", "exec"), mod.__dict__)
    return mod


def t1_d3e1_orders_are_byte_for_byte_the_pre_v19_bot():
    book_p, _ = write_book(D3_BOOK_TARGETS)
    runs = {}
    base = load_base()
    if base is not None:
        runs["pre-V19 bot"] = (base, {})
    runs["this bot, dry run on"] = (ib_bot, dict(V19_BOOK=book_p, _v19_planner=lambda: fake_plan))
    runs["this bot, dry run off"] = (ib_bot, dict(V19_BOOK=book_p, V19_PLAN="off"))
    runs["this bot, LIVE_MODEL 'v19' (unknown)"] = (ib_bot, dict(
        V19_BOOK=book_p, LIVE_MODEL="v19", _v19_planner=lambda: fake_plan))
    real = _planner_for(json.loads((REPO / "data" / "v19_target_book.json")
                                   .read_text(encoding="utf-8")))
    if "real" in real[1]:
        runs["this bot, dry run on, real planner and book"] = (ib_bot, dict(
            V19_BOOK=REPO / "data" / "v19_target_book.json", _v19_planner=lambda: real[0],
            _v19_settled_close=lambda now: "2026-12-11"))
    got = {}
    for name, (mod, extra) in runs.items():
        ib = d3_ib()
        err, st, lines, published, rows = bot_run(mod, ib, D3_ACTIONS, state=D3_STATE,
                                                  cards=D3_CARDS, **extra)
        assert err is None, (name, repr(err))
        # the one new state key: when the current model started (config.live_model_since)
        since = st.pop("_live_model_since", None)
        if mod is ib_bot:
            want = "V19" if mod is ib_bot and extra.get("LIVE_MODEL") == "V19" else "D3E1"
            assert since == {"model": want, "at": "2026-12-11 23:35 UTC"}, (name, since)
        else:
            assert since is None, since
        # every quote, lookup and order call up to the run's LAST order call:
        # the V19 dry run may add calls only after it
        last = max(i for i, e in enumerate(ib.events) if e[0] == "order")
        got[name] = (ib.calls, st, rows, ib.cash, ib.events[:last + 1])
        if mod is ib_bot and extra.get("V19_PLAN") != "off":
            v19_only = {"TBF", "COP", "3042"}
            assert not [e for e in ib.events[:last + 1] if e[1] in v19_only], (name, ib.events)
            assert [e for e in ib.events[last + 1:] if e[1] in v19_only], (name, ib.events)
        if mod is ib_bot and extra.get("V19_PLAN") != "off":
            assert any(l.startswith("V19 dry run (NOT traded") for l in lines), (name, lines)
    names = list(got)
    calls0 = got[names[0]][0]
    # the scenario really exercises the order path: an exit, US/EU entries, FX
    kinds = {(c[0], c[3]) for c in calls0}
    assert ("STK", "SELL") in kinds and ("STK", "BUY") in kinds and ("CASH", "BUY") in kinds, calls0
    assert any(c[1] == "ACN" and c[5] == "MKT" for c in calls0), calls0
    for n in names[1:]:
        assert got[n][0] == calls0, (n, got[n][0], calls0)       # every order call
        assert got[n][1] == got[names[0]][1], (n, "state.json differs")
        assert got[n][2] == got[names[0]][2], (n, "History rows differ")
        assert got[n][3] == got[names[0]][3], (n, "balances differ")
        assert got[n][4] == got[names[0]][4], (n, "the price and lookup calls before "
                                                 "the last order differ", got[n][4])
    print("t1 D3E1 mode: %d order calls (%s) and the %d quote/lookup/order calls up to the "
          "last order identical across %s; no V19 call before it OK"
          % (len(calls0), ", ".join(sorted("%s %s" % k for k in kinds)),
             len(got[names[0]][4]), " / ".join(names)))
    if base is None:
        print("   NOTE: no git checkout here - the pre-V19 comparison was SKIPPED; the "
              "dry-run on/off/unknown-model comparison ran")


def t2_the_dry_run_sends_nothing_for_a_v19_plan_item():
    # The planner wants: SELL TMO and 9843.T (held and managed, kept by D3+E1;
    # ACN is sold by D3+E1's own regime exit, so it is not watched), BUY TBF,
    # COP and 3042.HK. Any order, FX or funding call for them in D3E1 mode fails.
    book_p, book = write_book([tgt("TBF", 26.0, 25.5, kind="etf"),
                               tgt("COP", 5.0, 128.0, stop=120.0),
                               tgt("3042.HK", 20.0, 80.0, "HKD", kind="etf", market="HK")])
    calls = {"plan": 0, "ensure": [], "fund": [], "convert": []}

    def planner(b, **kw):
        calls["plan"] += 1
        p = fake_plan(b, **kw)
        assert any(o["symbol"] == "TMO" and o["action"] == "SELL" for o in p["orders"]), p
        assert {"TBF", "COP", "3042.HK"} <= {o["symbol"] for o in p["orders"]
                                             if o["action"] == "BUY"}, p
        return p
    real_ensure, real_fund = ib_bot.ensure_ccy, ib_bot._fx_order_pair

    def ensure(ib_, ccy, need, dry):
        calls["ensure"].append((ccy, round(need)))
        return real_ensure(ib_, ccy, need, dry)

    def fx_pair(ib_, src, dst, qs, qd, dry, **kw):
        calls["fund"].append((src, dst))
        return real_fund(ib_, src, dst, qs, qd, dry, **kw)
    watch = {"TBF", "COP", "3042", "TMO", "9843"}
    ib = d3_ib(watch=watch)
    err, st, lines, published, rows = bot_run(
        ib_bot, ib, [], state=D3_STATE, cards=D3_CARDS, V19_BOOK=book_p,
        _v19_planner=lambda: planner, ensure_ccy=ensure, _fx_order_pair=fx_pair)
    assert err is None, repr(err)
    assert calls["plan"] == 1, calls
    assert ib.violations == [], "a V19 plan item was ORDERED in D3E1 mode: %s" % ib.violations
    assert calls["ensure"] == [] and calls["fund"] == [], calls       # no entries, no V19 funding
    assert [c[1] for c in ib.calls] == ["ACN"], ib.calls              # the D3+E1 exit only
    assert all(r["symbol"] in ("ACN",) for r in rows), rows
    assert not any("model" in r for r in st["pos"].values()) and "_v19_book" not in st, st
    head = [l for l in lines if l.startswith("V19 dry run (NOT traded")]
    assert len(head) == 1 and "REFUSED" not in head[0], head
    assert any("V19 would SELL" in l and "TMO" in l for l in lines), lines
    assert any("V19 would BUY" in l and "TBF" in l for l in lines), lines
    assert any("V19 would BUY" in l and "3042.HK" in l for l in lines), lines
    # The guard works: the SAME planner with LIVE_MODEL = "V19" does order them,
    # so a dry run that leaked would have been seen above.
    ib2 = d3_ib(watch=watch)
    err, st2, lines2, _, _ = bot_run(ib_bot, ib2, [], state=D3_STATE, cards=D3_CARDS,
                                     V19_BOOK=book_p, LIVE_MODEL="V19", HK_ENABLED=True,
                                     _v19_planner=lambda: fake_plan)
    assert err is None and ib2.violations, (err, ib2.violations)
    print("t2 the D3E1 dry run planned %d V19 orders and sent none (no order, FX or funding "
          "call); the same plan in V19 mode is sent OK" % len(ib2.violations))


def t3_the_published_block_and_config():
    book_p, _ = write_book(D3_BOOK_TARGETS)
    captured = {}

    def publish(ib_, st, nl):
        captured["v19"] = ib_bot._v19_block({})
        captured["cfg"] = dict(ib_bot._RUN_CONFIG)
    ib = d3_ib()
    err, st, lines, _, _ = bot_run(ib_bot, ib, [], state=D3_STATE, cards=D3_CARDS,
                                   V19_BOOK=book_p, _v19_planner=lambda: fake_plan,
                                   publish_state=publish)
    assert err is None, repr(err)
    v = captured["v19"]
    for k in ("mode", "book_as_of", "book_generated_utc", "settled_close", "stale",
              "trading_nav_hkd", "orders", "skips", "refused", "whatif", "at"):
        assert k in v, (k, v)
    assert v["mode"] == "plan" and v["book_as_of"] == "2026-12-11", v
    assert v["settled_close"] == "2026-12-11" and v["stale"] is False, v
    assert v["refused"] is None and v["orders"], v
    assert [o["action"] for o in v["orders"]] == sorted(
        [o["action"] for o in v["orders"]], key=lambda a: a != "SELL"), "sells first"
    assert v["whatif"] and all("skipped" in w for w in v["whatif"]), v["whatif"]
    json.dumps(v)
    # trading NAV = managed holdings (ACN, TMO, 9843.T; not HAND) + free cash
    # (no GBP, no HKD pot, VLO's working buy netted) + VLO's claim if on the book
    nav = v["trading_nav_hkd"]
    # no IB quote for these: TMO at the book's last, ACN and 9843.T (off the
    # book) at IB's average cost
    held = (6 * 245.0 + 2 * 671.0) * 7.78 + 100 * 3472.0 * 0.0518
    free = (150.0 - 4 * 421.38) * 7.78 + 400000 * 0.0518 + 1500 * 8.70
    assert abs(nav - (held + free)) < 1.0, (nav, held + free, v.get("nav_parts"))
    assert captured["cfg"]["live_model"] == "D3E1" and captured["cfg"]["v19_plan"] == "shadow"
    assert captured["cfg"]["live_model_since"] == "2026-12-11 23:35 UTC", captured["cfg"]
    assert st["_live_model_since"] == {"model": "D3E1", "at": "2026-12-11 23:35 UTC"}, st
    # kept across runs; a switch restamps it
    later = datetime(2026, 12, 14, 23, 35, tzinfo=timezone.utc)
    err, st2, _, _, _ = bot_run(ib_bot, d3_ib(), [], state=st, cards=D3_CARDS, V19_BOOK=book_p,
                                _v19_planner=lambda: fake_plan, _now_utc=lambda: later,
                                publish_state=publish)
    assert err is None and captured["cfg"]["live_model_since"] == "2026-12-11 23:35 UTC"
    err, st3, _, _, _ = bot_run(ib_bot, d3_ib(), [], state=st2, V19_BOOK=book_p,
                                LIVE_MODEL="V19", _v19_planner=lambda: fake_plan,
                                _now_utc=lambda: later, publish_state=publish)
    assert err is None and captured["cfg"]["live_model_since"] == "2026-12-14 23:35 UTC"
    assert st3["_live_model_since"]["model"] == "V19", st3["_live_model_since"]
    assert captured["cfg"]["max_order_base"] == 50000.0
    with Patch(ib_bot, LIVE_MODEL="V19"):
        c = ib_bot.effective_config()
        assert c["live_model"] == "V19" and c["v19_plan"] == "live" and c["park_mode"] == "off"
    with Patch(ib_bot, LIVE_MODEL="V19 "):
        assert ib_bot.effective_config()["live_model"] == "D3E1"
    # publish_state carries the block, and a publish without a run carries the last one
    repo = Path(tempfile.mkdtemp(prefix="pub-", dir=str(_TMP)))
    (repo / "data").mkdir()
    out = repo / "data" / "bot_state.json"
    out.write_text(json.dumps({"v19": {"mode": "plan", "at": "old"}}), encoding="utf-8")
    fake_file = repo / "execution" / "ib_bot.py"
    import subprocess as sp
    import fills_capture
    import flex_dividends
    import uk_cgt
    # publish_state also sweeps fills and rebuilds the tax report: stubbed, so
    # no real data file (data/tax_report.json, the fills ledger) is written
    with Patch(ib_bot, __file__=str(fake_file), log=lambda *a: None), \
            Patch(uk_cgt, build_report=lambda: None), \
            Patch(fills_capture, capture=lambda *a, **k: None), \
            Patch(flex_dividends, capture_if_configured=lambda *a, **k: None), \
            Patch(sp, run=lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="x")):
        ib_bot._RUN_V19.update({"mode": "plan", "at": "now", "orders": []})
        ib_bot.publish_state(FakeIB({"USD": 1.0}), {"map": {}, "pos": {}}, 1000.0)
        assert json.loads(out.read_text())["v19"]["at"] == "now"
        ib_bot._RUN_V19.clear()
        ib_bot.publish_state(FakeIB({"USD": 1.0}), {"map": {}, "pos": {}}, 1000.0)
        assert json.loads(out.read_text())["v19"]["at"] == "now", "carried over"
    print("t3 bot_state 'v19' block (mode plan, sells first, NAV = managed + free cash) "
          "and config.live_model published OK")


# ------------------------------------------------------------------ what-if --
class RecClient:
    """ib_web.client() stand-in: records every request; answers whatif."""

    def __init__(self, answer):
        self.answer, self.posts, self.gets = answer, [], []

    def post(self, path, params=None):
        self.posts.append((path, params))
        return types.SimpleNamespace(data=self.answer)

    def get(self, path):
        self.gets.append(path)
        return types.SimpleNamespace(data=[{"accountId": "U1234567"}] if "accounts" in path
                                     else {})

    def initialize_brokerage_session(self):
        return None


WHATIF_ANSWER = {"amount": {"amount": "6,804.00 USD (266 Shares)", "commission": "1.33 USD",
                            "total": "6,805.33 USD"},
                 "equity": {"current": "200,000", "change": "-1", "after": "199,999"},
                 "initial": {"current": "0", "change": "6,804", "after": "6,804"},
                 "maintenance": {"current": "0", "change": "6,804", "after": "6,804"},
                 "warn": "21/You are trying to submit an order without having market data",
                 "error": None}


def t4_whatif_can_never_place_an_order():
    ledger = Path(ib_orders.ORDERS_LEDGER)
    before = ledger.read_bytes() if ledger.exists() else None
    cl = RecClient(WHATIF_ANSWER)
    with Patch(ib_web, client=lambda: cl), Patch(ib_orders, _iserver_ready=True):
        res = ib_orders.whatif(4567, "BUY", 266, limit_price=25.59, acct="U1234567")
    assert [p for p, _ in cl.posts] == ["iserver/account/U1234567/orders/whatif"], cl.posts
    body = cl.posts[0][1]["orders"][0]
    assert body == {"conid": 4567, "orderType": "LMT", "side": "BUY", "quantity": 266.0,
                    "tif": "DAY", "price": 25.59}, body              # no cOID: not an order
    assert res["ok"] is True and res["commission"] == "1.33 USD" and "warn" in res, res
    assert (ledger.read_bytes() if ledger.exists() else None) == before, "ledger written"
    # a question-shaped answer is NOT replied to: nothing else is ever posted
    cl = RecClient([{"id": "q-1", "message": ["Are you sure?"]}])
    with Patch(ib_web, client=lambda: cl), Patch(ib_orders, _iserver_ready=True):
        res = ib_orders.whatif(4567, "BUY", 10, limit_price=1.0, acct="U1234567")
    assert len(cl.posts) == 1 and cl.posts[0][0].endswith("/orders/whatif"), cl.posts
    assert res["ok"] is False and "question" in res["error"], res
    # IB's refusal (a permission) is the answer, redacted
    cl = RecClient({"amount": {}, "error": "U1234567 is not permitted to trade this product"})
    with Patch(ib_web, client=lambda: cl), Patch(ib_orders, _iserver_ready=True):
        res = ib_orders.whatif(4567, "BUY", 10, limit_price=1.0, acct="U1234567")
    assert res["ok"] is False and "U***" in res["error"] and "1234567" not in res["error"], res
    # the code: whatif names no place(), no _record() and no reply path, and its
    # one request goes through _post with the whatif suffix
    code = ib_orders.whatif.__code__
    assert not {"place", "_record", "make_coid"} & set(code.co_names), code.co_names
    assert not [c for c in code.co_consts if isinstance(c, str) and "iserver/reply" in c
                and not c.startswith("IB's what-if")], code.co_consts
    assert set(code.co_names) & {"_post", "WHATIF_SUFFIX"} == {"_post", "WHATIF_SUFFIX"}

    # Through the bot's dry run, on the Web API client: after the entries, one
    # preview for EVERY V19 instrument - planned buys at their quantity, the
    # rest (and the two HK crypto ETFs) at one lot - stale book or not, at most
    # once per instrument per day; ib.placeOrder / ib_orders.place never reached.
    class WebIB(broker.IB):
        def __init__(self):
            super().__init__()
            self._acct = "U1234567"
            self.fake = d3_ib()
            self.placed = []

        def __getattribute__(self, name):
            if name in ("accountValues", "positions", "openTrades", "reqTickers",
                        "qualifyContracts", "reqAllOpenOrders", "sleep",
                        "reqExecutions", "reqContractDetails"):
                return getattr(object.__getattribute__(self, "fake"), name)
            return object.__getattribute__(self, name)

        def placeOrder(self, c, order):
            self.placed.append((order.action, c.symbol))
            raise AssertionError("placeOrder reached from the what-if path")
    previews, placed = [], []

    def whatif(conid, side, qty, order_type="LMT", limit_price=None, acct=None, **k):
        previews.append((conid, side, qty, limit_price, acct))
        return {"ok": True, "commission": "1 USD", "amount": "x"}

    def no_place(*a, **k):
        placed.append(a)
        raise AssertionError("ib_orders.place reached from the what-if path")
    book_p, book = write_book(D3_BOOK_TARGETS)
    want = ["TBF", "COP", "TMO", "3042.HK", "3046.HK"]            # book + the crypto ETFs
    for stale in (False, True):
        del previews[:]
        ib = WebIB()
        held = ib_bot.held_positions(ib)
        st = json.loads(json.dumps(D3_STATE))
        lines = []
        later = datetime(2026, 12, 14, 23, 35, 20, tzinfo=timezone.utc) if stale else RUN_AT
        ib.fake.quotes["3046"] = 20.0                 # not in the book: IB's quote
        with Patch(ib_orders, whatif=whatif, place=no_place), \
                Patch(ib_bot, V19_BOOK=book_p, _v19_planner=lambda: fake_plan, fx_rate=rate,
                      lot_size=lots, _v19_bot_fills=lambda: ([], True),
                      log=lambda *a: lines.append(" ".join(map(str, a)))):
            blk = ib_bot.v19_shadow(ib, st, held, [], later, False)
            assert previews == [], "the what-if must wait for the entries"
            ib_bot.v19_permission_check(ib, st, blk, later, False)
            n_first = len(previews)
            # the 10:00 catch-up the same UTC day: answers reused, IB not asked
            ib_bot.v19_permission_check(ib, st, blk, later.replace(hour=23, minute=50), False)
        assert blk["stale"] is stale, blk
        assert [w["symbol"] for w in blk["whatif"]] == want, blk["whatif"]
        assert n_first == len(want) and len(previews) == n_first, previews
        assert all(w.get("cached") for w in blk["whatif"]), blk["whatif"]
        assert placed == [] and ib.placed == [], (placed, ib.placed)
        assert all(a == "U1234567" and sd == "BUY" for _, sd, _, _, a in previews), previews
        by = {w["symbol"]: w for w in blk["whatif"]}
        assert by["3042.HK"]["qty"] == 100 and by["3046.HK"]["qty"] == 100, by
        assert by["3046.HK"]["limit"] == ib_bot.snap_to_tick(20.0 * 1.005,
                                                             ib_bot.hk_tick(20.1)), by
        buys = {o["symbol"]: o for o in blk["orders"] if o["action"] == "BUY"}
        if stale:
            assert not buys and all(not w["planned"] for w in by.values()), (buys, by)
        else:
            assert by["TBF"]["planned"] and by["TBF"]["qty"] == buys["TBF"]["qty"], by
            assert by["TBF"]["limit"] == ib_bot.snap_to_tick(25.6 * 1.005, 0.01), by
        assert set(st["_v19_whatif"]) == set(want), st.get("_v19_whatif")
    # a new UTC day asks again
    del previews[:]
    with Patch(ib_orders, whatif=whatif, place=no_place), \
            Patch(ib_bot, V19_BOOK=book_p, fx_rate=rate, lot_size=lots, log=lambda *a: None):
        ib_bot.v19_permission_check(ib, st, blk, RUN_AT.replace(day=15), False)
    assert len(previews) == len(want), previews
    # in a full run the what-if comes after every D3+E1 order
    order = []
    ib = WebIB()
    real_place = ib.fake.placeOrder

    def logged_place(c, o):
        order.append("order " + c.symbol)
        return real_place(c, o)
    ib.fake.placeOrder = logged_place
    object.__setattr__(ib, "placeOrder", logged_place)
    with Patch(ib_orders, whatif=lambda *a, **k: order.append("whatif") or {"ok": True}):
        err, st, lines, _, _ = bot_run(ib_bot, ib, D3_ACTIONS, state=D3_STATE,
                                       cards=D3_CARDS, V19_BOOK=book_p,
                                       _v19_planner=lambda: fake_plan)
    assert err is None, repr(err)
    first = order.index("whatif")
    assert order[:first] and all(x.startswith("order") for x in order[:first]), order
    assert all(x == "whatif" for x in order[first:]), order
    # any other client: not offered, nothing asked
    ib = d3_ib()
    with Patch(ib_bot, V19_BOOK=book_p, _v19_planner=lambda: fake_plan, fx_rate=rate,
               log=lambda *a: None, _v19_bot_fills=lambda: ([], True)):
        st = json.loads(json.dumps(D3_STATE))
        blk = ib_bot.v19_shadow(ib, st, ib_bot.held_positions(ib), [], RUN_AT, False)
        ib_bot.v19_permission_check(ib, st, blk, RUN_AT, False)
    assert blk["whatif"] and all("no order preview" in w["skipped"] for w in blk["whatif"])
    assert ib.calls == [] and "_v19_whatif" not in st, ib.calls
    print("t4 what-if: only .../orders/whatif is posted (no cOID, no reply, no ledger); the "
          "dry run previews EVERY V19 instrument after the entries, stale or not, once a "
          "day each, and never places OK")


# --------------------------------------------------------------- V19 mode --
V19_TARGETS = [tgt("USDU", 31.0, 28.13, kind="etf"), tgt("TBF", 26.0, 25.46, kind="etf"),
               tgt("COP", 5.0, 128.37, stop=128.085), tgt("TMO", 2.0, 671.34, stop=640.524),
               tgt("3042.HK", 4.0, 80.0, "HKD", kind="etf", market="HK"),
               tgt("ETH-USD", 1.0, 3000.0, kind="stock", market="CRYPTO")]


def v19_ib(**kw):
    held = [("ACN", "USD", 6, 245.13), ("TMO", "USD", 2, 690.51), ("9843", "JPY", 100, 3472.78),
            ("HAND", "USD", 5, 50.0)]
    cash = kw.pop("cash", {"USD": 30000.0, "JPY": 228442.0, "EUR": 1284.0, "HKD": 2.0})
    return FakeIB(cash, held=held, quotes={"USDU": 28.2, "TBF": 25.5, "COP": 128.5,
                                           "TMO": 671.0, "ACN": 240.0, "3042": 80.2,
                                           "9843": 3500.0}, **kw)


V19_STATE = {"map": {"ACN": "ACN", "TMO": "TMO", "9843": "9843.T"},
             "pos": {"ACN": {"entry": 247.7, "hw": 250, "stop": 219.77, "entry_date": TODAY},
                     "TMO": {"entry": 691.33, "hw": 700, "stop": 649.7, "entry_date": TODAY},
                     "9843.T": {"entry": 3452, "hw": 3500, "stop": 3155, "entry_date": TODAY}}}


def t5_v19_mode_trades_the_plan_through_the_order_path():
    book_p, book = write_book(V19_TARGETS)
    fetched = []
    trend = {"market_trend": {"US": {"index": "^GSPC", "close": 90.0, "sma100": 100.0,
                                     "pct_vs_sma100": -10.0, "below": True,
                                     "bar": "2026-12-11"}}}
    ib = v19_ib()
    err, st, lines, published, rows = bot_run(
        ib_bot, ib, D3_ACTIONS, state=V19_STATE, cards=D3_CARDS, fetched=fetched,
        data_extra=trend, V19_BOOK=book_p, LIVE_MODEL="V19", HK_ENABLED=True,
        _v19_planner=lambda: fake_plan)
    assert err is None, repr(err)
    stk = [c for c in ib.calls if c[0] == "STK"]
    acts = [c[3] for c in stk]
    assert acts == sorted(acts, key=lambda a: a != "SELL"), "SELLs first: %s" % stk
    sells = {c[1]: c for c in stk if c[3] == "SELL"}
    buys = {c[1]: c for c in stk if c[3] == "BUY"}
    # exits of everything managed off the book, market at the next open; the hand
    # holding (HAND) is never sold; TMO is in the book: at most trimmed (the
    # stand-in planner has no rebalance band), never exited
    assert {"ACN", "9843"} <= set(sells) and "HAND" not in sells, sells
    assert "TMO" not in sells or sells["TMO"][4] < 2, sells
    assert all(c[5] == "MKT" and c[7] == "DAY" for c in sells.values()), sells
    assert sells["ACN"][4] == 6 and sells["9843"][4] == 100, sells
    # buys: DAY limits at the quote x 1.005 on the tick; 3042.HK in its HKEX lot
    assert {"USDU", "TBF", "COP", "3042"} <= set(buys), buys
    assert "ETH" not in buys and "ETH-USD" not in ib.qualified, "crypto bought"
    for sym, c in buys.items():
        assert c[5] == "LMT" and c[7] == "DAY", c
    assert buys["USDU"][6] == ib_bot.snap_to_tick(28.2 * 1.005, 0.01), buys["USDU"]
    assert buys["3042"][4] % 100 == 0 and buys["3042"][6] == ib_bot.snap_to_tick(
        80.2 * 1.005, ib_bot.hk_tick(80.2 * 1.005)), buys["3042"]
    # no HK$50k cap: the USDU leg is above it and goes out whole
    usdu_hkd = buys["USDU"][4] * 28.2 * 7.78
    assert usdu_hkd > 50000.0, usdu_hkd
    # no D3+E1 exit or entry: no card read, no data.json BUY bought
    assert not [u for u in fetched if "/products/" in u], fetched
    assert not ({"NEWA", "SAP", "7203", "REFU"} & set(buys)), buys
    # shadows tag nothing; parking off
    assert all("shadow" not in r and "shadow_ks" not in r for r in rows), rows
    assert any("cash parking: off in V19 mode" in l for l in lines), lines
    assert not any(l.startswith("park (SHADOW") for l in lines), lines
    # V19 buys: the map knows them and each has its record (the book stop), but
    # the "V19" tag - what a rollback sells - waits for the fill
    for ysym, ib_sym in (("USDU", "USDU"), ("TBF", "TBF"), ("COP", "COP"), ("3042.HK", "3042")):
        assert st["map"][ib_sym] == ysym, st["map"]
        assert "model" not in st["pos"][ysym], st["pos"][ysym]
        assert st["_v19_pending"][ysym]["ib"] == ib_sym, st["_v19_pending"]
    assert st["pos"]["COP"]["stop"] == 128.085 and st["pos"]["COP"]["v19_stop"] == 128.085
    assert "model" not in st["pos"]["TMO"] and st["pos"]["TMO"]["v19_stop"] == 640.524
    assert st["pos"]["TMO"]["stop"] == 649.7, "a D3+E1 stop is left for a rollback"
    assert st["_v19_book"]["as_of_bar"] == "2026-12-11"
    v = published[0]["v19"]
    assert v["mode"] == "live" and v["results"], v
    print("t5 V19 mode: sells first at MKT, buys DAY LMT at quote x 1.005 on lot and tick, "
          "USDU above HK$50k sent, 3042.HK in its 100 lot, no D3+E1, no tags, V19 buys "
          "pending their fill OK")


def t6_v19_funding_quote_guard_and_value_cap():
    # USD 2,000 only, the rest in JPY and EUR: each buy is funded by AT MOST ONE
    # conversion (the existing one-pass rule), the largest source first, never
    # from HKD; a buy one pass cannot pay is cut, and the rest waits.
    book_p, book = write_book([tgt("USDU", 31.0, 28.13, kind="etf"),
                               tgt("TBF", 26.0, 25.46, kind="etf"),
                               tgt("COP", 5.0, 128.37, stop=128.085)])
    ib = v19_ib(cash={"USD": 2000.0, "JPY": 228442.0, "EUR": 1284.0, "HKD": 2.0})
    err, st, lines, published, rows = bot_run(
        ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p, LIVE_MODEL="V19",
        _v19_planner=lambda: fake_plan)
    assert err is None, repr(err)
    seq = [(c[0], c[1], c[2], c[3]) for c in ib.calls if not (c[0] == "STK" and c[3] == "SELL")]
    # every conversion is immediately followed by the stock buy it funds
    for i, c in enumerate(seq):
        if c[0] == "CASH":
            assert i + 1 < len(seq) and seq[i + 1][0] == "STK", seq
            assert c[1] != "HKD" and not (c[3] == "BUY" and c[2] == "HKD"), "HKD sold: %s" % (c,)
    assert seq[0] == ("CASH", "USD", "JPY", "BUY"), seq          # JPY: the largest source
    assert any("one funding pass can pay" in l and "rest waits" in l for l in lines), lines
    assert {c[1] for c in seq if c[0] == "STK"} == {"USDU", "TBF", "COP"}, seq
    # the quote guard compares IB's quote with the BOOK's close, not with IB's
    # own snapshot: the plan was priced on that same 150 quote, and it is still
    # 16.8% from V19's close of 128.37 - skipped
    o = {"symbol": "COP", "action": "BUY", "qty": 3, "px_local": 150.0, "est_hkd": 3501.0,
         "kind": "entry", "reason": "t"}
    ib = FakeIB({"USD": 100000.0}, quotes={"COP": 150.0})
    lines = []
    with Patch(ib_bot, fx_rate=rate, lot_size=lots, min_tick=lambda i, c: 0.01,
               confirm=lambda m: True, _now_utc=lambda: RUN_AT,
               log=lambda *a: lines.append(" ".join(map(str, a)))):
        ib_bot._RESERVE_OK["ok"] = True
        res = ib_bot._v19_execute(ib, {"map": {}, "pos": {}}, {}, set(), [o],
                                  {"targets": {"COP": {"stop": 120.0, "last": 128.37}}},
                                  False, RUN_AT, "s", {})
    assert ib.calls == [] and "from the book's close 128.37 - beyond the 10% guard" \
        in res[0]["note"], (ib.calls, res)
    # the value cap is planned x (1 + LIMIT_BUFFER) x 1.01 (Antigravity's live
    # audit P0-3): a routine +0.5% tick does not cut the order...
    o = {"symbol": "TBF", "action": "BUY", "qty": 1000, "px_local": 25.0, "est_hkd": 25000.0 * 7.78,
         "kind": "entry", "reason": "t"}
    ib = FakeIB({"USD": 100000.0}, quotes={"TBF": 25.125})
    with Patch(ib_bot, fx_rate=rate, lot_size=lots, min_tick=lambda i, c: 0.01,
               confirm=lambda m: True, _now_utc=lambda: RUN_AT, log=lambda *a: None):
        ib_bot._RESERVE_OK["ok"] = True
        ib_bot._v19_execute(ib, {"map": {}, "pos": {}}, {}, set(), [o],
                            {"targets": {"TBF": {"stop": None}}}, False, RUN_AT, "s", {})
    assert ib.calls[0][4] == 1000, ib.calls
    # ...nor does a 1-lot order of 100 drop to nothing on one
    o1 = {"symbol": "7832.T", "action": "BUY", "qty": 100, "px_local": 7000.0,
          "est_hkd": 100 * 7000.0 * 0.0518, "kind": "entry", "reason": "t"}
    ib = FakeIB({"JPY": 2000000.0}, quotes={"7832": 7035.0})
    with Patch(ib_bot, fx_rate=rate, lot_size=lots, min_tick=lambda i, c: 1.0,
               confirm=lambda m: True, _now_utc=lambda: RUN_AT, log=lambda *a: None):
        ib_bot._RESERVE_OK["ok"] = True
        ib_bot._v19_execute(ib, {"map": {}, "pos": {}}, {}, set(), [o1],
                            {"targets": {"7832.T": {"stop": None, "last": 7000.0}}}, False,
                            RUN_AT, "s", {})
    assert [c for c in ib.calls if c[0] == "STK"][0][4] == 100, ib.calls
    # ...but a quote 1.6% above the plan is cut to the cap
    o = {"symbol": "TBF", "action": "BUY", "qty": 1000, "px_local": 25.0, "est_hkd": 25000.0 * 7.78,
         "kind": "entry", "reason": "t"}
    ib = FakeIB({"USD": 100000.0}, quotes={"TBF": 25.4})
    lines = []
    with Patch(ib_bot, fx_rate=rate, lot_size=lots, min_tick=lambda i, c: 0.01,
               confirm=lambda m: True, _now_utc=lambda: RUN_AT,
               log=lambda *a: lines.append(" ".join(map(str, a)))):
        ib_bot._RESERVE_OK["ok"] = True
        ib_bot._v19_execute(ib, {"map": {}, "pos": {}}, {}, set(), [o],
                            {"targets": {"TBF": {"stop": None}}}, False, RUN_AT, "s", {})
    q = ib.calls[0][4]
    cap = 25000.0 * (1 + ib_bot.LIMIT_BUFFER) * 1.01
    assert q * 25.4 * 1.005 <= cap + 1e-6 and q == int(cap / (25.4 * 1.005)) and q < 1000, q
    assert any("above the planned" in l for l in lines), lines
    # a send-time quote that reads LOW never re-bases the limit under the plan's
    # price (USDU, 16 Dec 2026: planned 28.38, a second read 27.81 sent 27.95)
    o = {"symbol": "USDU", "action": "BUY", "qty": 100, "px_local": 28.38,
         "est_hkd": 100 * 28.38 * 7.78, "kind": "entry", "reason": "t"}
    ib = FakeIB({"USD": 100000.0}, quotes={"USDU": 27.81})
    with Patch(ib_bot, fx_rate=rate, lot_size=lots, min_tick=lambda i, c: 0.01,
               confirm=lambda m: True, _now_utc=lambda: RUN_AT, log=lambda *a: None):
        ib_bot._RESERVE_OK["ok"] = True
        ib_bot._v19_execute(ib, {"map": {}, "pos": {}}, {}, set(), [o],
                            {"targets": {"USDU": {"stop": None}}}, False, RUN_AT, "s", {})
    c = [x for x in ib.calls if x[0] == "STK"][0]
    assert c[4] == 100 and c[6] == ib_bot.snap_to_tick(28.38 * 1.005, 0.01), c
    # an unreserved working order (a hand MKT buy): no V19 buys this run, sells still go
    ib = v19_ib(working=[Working("7272", "JPY", "BUY", 100, None)])
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    assert err is None and {c[3] for c in ib.calls} == {"SELL"}, ib.calls
    assert any("could not be reserved" in l for l in lines), lines
    print("t6 V19 funding: one conversion per buy (largest source, never HKD), cut to one "
          "pass; quote guard; planned value x 1.01 cap; unreserved working order: sells only OK")


def t7_two_runs_never_duplicate_an_order():
    book_p, book = write_book(V19_TARGETS[:4])
    ib = v19_ib(working_after=True)
    state = json.loads(json.dumps(V19_STATE))
    err, st, lines, _, _ = bot_run(ib_bot, ib, [], state=state, V19_BOOK=book_p,
                                   LIVE_MODEL="V19", _v19_planner=lambda: naive_plan)
    assert err is None, repr(err)
    first = [c for c in ib.calls if c[0] == "STK"]
    assert first, ib.calls
    n = len(ib.calls)
    # the catch-up run: nothing filled, every order still working; the planner
    # ignores working orders on purpose - the bot's own guard must hold
    err, st2, lines2, _, _ = bot_run(ib_bot, ib, [], state=st, V19_BOOK=book_p,
                                     LIVE_MODEL="V19", _v19_planner=lambda: naive_plan)
    assert err is None, repr(err)
    again = [c for c in ib.calls[n:] if c[0] == "STK"]
    assert again == [], "duplicated: %s" % again
    assert sum("already working" in l for l in lines2) >= len(first), lines2
    # and with a planner that nets working orders, it plans nothing at all
    err, _, lines3, pub, _ = bot_run(ib_bot, ib, [], state=st, V19_BOOK=book_p,
                                     LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    assert not [c for c in ib.calls[n:] if c[0] == "STK"]
    # ...and publishes them as waiting, which the digest lists
    v = pub[0]["v19"]
    assert {(w["action"], w["qty"]) for w in v["working"]} == {(c[3], c[4]) for c in first}, (v["working"], first)
    assert len(v["working"]) == len(first), v["working"]
    assert "9843.T" in {w["symbol"] for w in v["working"]}, "named as the book names it"
    # the owner's own hand orders are never published (the file is public); the
    # planner still sees them
    seen = []

    def spy(book, **kw):
        seen.append(kw["working"])
        return fake_plan(book, **kw)
    ib.working += [Working("NVDA", "USD", "BUY", 5, 100.0), Working("OWNR", "USD", "SELL", 300, 9.0),
                   Working("LEDG", "USD", "BUY", 3, 9.0, order_id=77)]
    keep = ib_bot._bot_order_ids
    ib_bot._bot_order_ids = lambda: {"77"}
    try:
        err, _, _, pub, _ = bot_run(ib_bot, ib, [], state=st, V19_BOOK=book_p,
                                    LIVE_MODEL="V19", _v19_planner=lambda: spy)
    finally:
        ib_bot._bot_order_ids = keep
    names = {w["symbol"] for w in pub[0]["v19"]["working"]}
    assert "LEDG" in names and not names & {"NVDA", "OWNR"}, names
    assert "NVDA" not in json.dumps(pub[0]["v19"]) and "OWNR" not in json.dumps(pub[0]["v19"])
    assert {"NVDA", "OWNR"} <= {w["symbol"] for w in seen[0]}, seen
    # a refused plan still shows them
    keep = ib_bot._v19_inputs
    ib_bot._v19_inputs = lambda *a, **k: (_ for _ in ()).throw(ValueError("no EUR rate"))
    try:
        err, _, _, pub, _ = bot_run(ib_bot, ib, [], state=st, V19_BOOK=book_p,
                                    LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    finally:
        ib_bot._v19_inputs = keep
    v = pub[0]["v19"]
    assert "no EUR rate" in v["refused"] and len(v["working"]) == len(first), v
    assert ib_bot._v19_own_working([None, 3], {}) == [] == ib_bot._v19_own_working(None, None)
    own = ib_bot._v19_own_working([Working("7832", "JPY", "BUY", 100, 1.0, coid="mps-a"),
                                   Working("5", "HKD", "BUY", 400, 1.0, coid="mps-b"),
                                   Working("USD", "JPY", "BUY", 400, 1.0, sec="CASH", coid="mps-c")],
                                  {"map": {}})
    assert [w["symbol"] for w in own] == ["7832.T", "0005.HK"], "a new buy is not in the bot's map yet"
    print("t7 two runs: %d orders on the first, none repeated on the second (bot guard), "
          "none planned with working orders netted OK" % len(first))


def t8_stale_or_missing_book_and_the_bot_guards():
    # stale: the book is the 10th, the settled close the 11th - no buys; COP at
    # or below its stop is sold; TMO above its stop is kept
    tg = [tgt("COP", 5.0, 128.37, stop=129.0), tgt("TMO", 2.0, 671.34, stop=640.0),
          tgt("USDU", 31.0, 28.13, kind="etf")]
    book_p, book = write_book(tg, as_of="2026-12-10")
    state = json.loads(json.dumps(V19_STATE))
    state["map"]["COP"] = "COP"
    state["pos"]["COP"] = {"entry": 138.8, "hw": 140, "stop": 128.0, "entry_date": TODAY,
                           "model": "V19"}
    ib = v19_ib()
    ib.held.append(("COP", "USD", 9, 138.8))
    stale_cards = {"COP": {"price": 128.0}, "TMO": {"price": 671.0},
                   "ACN": {"price": 240.0}, "9843.T": {"price": 3500.0}}
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=state, V19_BOOK=book_p,
                                     cards=stale_cards, LIVE_MODEL="V19",
                                     _v19_planner=lambda: fake_plan)
    assert err is None, repr(err)
    stk = [(c[3], c[1]) for c in ib.calls]
    assert stk == [("SELL", "COP")], stk
    assert pub[0]["v19"]["stale"] is True and "book stale" in pub[0]["v19"]["exits_only"]
    assert any(n.startswith("a-") for n in os.listdir(alerts.DIR)), "stale alert"
    # missing book file: the last good book kept in state.json is used (stale)
    missing = book_p.with_name("gone.json")
    st_kept = dict(state, _v19_book=book)
    ib = v19_ib()
    ib.held.append(("COP", "USD", 9, 138.8))
    seen = []
    err, st2, lines, pub, _ = bot_run(
        ib_bot, ib, [], state=st_kept, V19_BOOK=missing, LIVE_MODEL="V19", cards=stale_cards,
        _v19_planner=lambda: (lambda b, **kw: seen.append(b["as_of_bar"]) or fake_plan(b, **kw)))
    assert err is None and seen == ["2026-12-10"], (err, seen)
    assert [(c[3], c[1]) for c in ib.calls] == [("SELL", "COP")], ib.calls
    assert any("last good book" in l for l in lines), lines
    # missing book and none kept: refused, no buy; holdings above their stops kept
    ib = v19_ib()
    err, st3, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=missing,
                                      cards=stale_cards, LIVE_MODEL="V19",
                                      _v19_planner=lambda: fake_plan)
    assert err is None and ib.calls == [] and pub[0]["v19"]["refused"], (ib.calls, pub)
    # a planner that raises is a refused plan, never a dead run
    ib = v19_ib()

    def boom(b, **kw):
        raise RuntimeError("planner bug")
    err, _, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                    cards=stale_cards, LIVE_MODEL="V19",
                                    _v19_planner=lambda: boom)
    assert err is None and ib.calls == [] and "planner bug" in pub[0]["v19"]["refused"]
    # the bot's guards on a planner's orders
    bad = [{"symbol": "HAND", "action": "SELL", "qty": 5},         # the owner's
           {"symbol": "ACN", "action": "SELL", "qty": 60},         # more than held
           {"symbol": "ZZZ", "action": "BUY", "qty": 3, "px_local": 1.0},   # off the book
           {"symbol": "TMO", "action": "BUY", "qty": 1.5, "px_local": 671.0},
           {"symbol": "TMO", "action": "SHORT", "qty": 1}]
    orders, dropped = ib_bot._v19_checked({"orders": bad}, {"ACN": 6, "TMO": 2},
                                          {"TMO": {}, "COP": {}})
    assert orders == [dict(bad[1], qty=6)], orders
    assert len(dropped) == 5 and any("cut to 6" in d for d in dropped), dropped
    print("t8 stale book: no buys, COP sold at its stop; missing book: last good book, "
          "or refused with nothing sent; planner errors refused; bot guards hold OK")


def t9_rollback_unwinds_v19_holdings():
    state = json.loads(json.dumps(D3_STATE))
    state["map"].update({"TBF": "TBF", "USDU": "USDU"})
    state["pos"]["TBF"] = {"entry": 25.5, "hw": 25.5, "stop": 0, "entry_date": TODAY,
                           "model": "V19"}
    state["pos"]["USDU"] = {"entry": 28.1, "hw": 28.1, "stop": 0, "entry_date": "2026-12-01",
                            "model": "V19"}             # sold already: not held
    held = D3_HELD + [("TBF", "USD", 266, 25.5)]
    ib = FakeIB(D3_CASH, held=held)
    fetched = []
    err, st, lines, _, rows = bot_run(ib_bot, ib, [], state=state, cards=D3_CARDS,
                                      fetched=fetched, V19_PLAN="off")
    assert err is None, repr(err)
    sells = [(c[1], c[4], c[5]) for c in ib.calls if c[3] == "SELL"]
    assert ("TBF", 266, "MKT") in sells and ("ACN", 6, "MKT") in sells, sells
    assert not [u for u in fetched if u.endswith("/TBF.json")], "a card was read for TBF"
    assert any("V19 unwind" in r["reason"] for r in rows if r["symbol"] == "TBF"), rows
    assert "model" not in st["pos"]["USDU"] and st["pos"]["USDU"]["v19_closed"], st["pos"]["USDU"]
    assert st["pos"]["TBF"]["model"] == "V19"             # still held: tag kept until sold
    # switched off: left to the D3+E1 rules (its card is read)
    ib = FakeIB(D3_CASH, held=held)
    fetched = []
    cards = dict(D3_CARDS, TBF={"price": 25.5, "sma200": 20.0, "atr": 0.5})
    err, st, lines, _, _ = bot_run(ib_bot, ib, [], state=state, cards=cards, fetched=fetched,
                                   V19_PLAN="off", V19_UNWIND_ON_ROLLBACK=False)
    assert err is None and not [c for c in ib.calls if c[1] == "TBF"], ib.calls
    assert [u for u in fetched if u.endswith("/TBF.json")], fetched
    print("t9 rollback: V19 holdings sold at the next D3E1 run (no card needed), a sold "
          "one untagged; V19_UNWIND_ON_ROLLBACK False leaves them to D3+E1 OK")


def t10_hk_lots_for_the_crypto_etfs():
    raw = json.loads((REPO / "data" / "hk_board_lots.json").read_text(encoding="utf-8"))
    assert raw["lots"]["3042.HK"] == 100 and raw["lots"]["3046.HK"] == 100
    src = json.dumps(raw["added"])
    assert "CD/DNS/CCASS/113/2024" in src and "3042.HK" in src and "3046.HK" in src
    ib_bot._HK_LOTS = None
    with Patch(ib_bot, log=lambda *a: None):
        assert ib_bot.hk_board_lot("3042") == 100 and ib_bot.hk_board_lot("3046.HK") == 100

        class Det:
            def reqContractDetails(self, c):
                return [broker.ContractDetails(0.001, 100, 100)]
        c = ib_bot.to_ib("3042.HK")
        assert (c.symbol, c.currency, c.primaryExchange) == ("3042", "HKD", "SEHK")
        assert ib_bot.lot_size(Det(), c) == 100
    # D3+E1 never buys them; V19 may
    assert ib_bot.is_crypto_entry({"symbol": "3042.HK"}) and ds.is_crypto_entry({"symbol": "3046.HK"})
    assert ib_bot.V19_CRYPTO_ETFS == {"3042.HK", "3046.HK"}
    print("t10 HKEX board lot 100 for 3042.HK and 3046.HK (HKSCC circular), D3+E1 blocks them OK")


# ------------------------------------------------------------------ digest --
def digest(bot_state, model="D3E1"):
    state = {"map": {"ACN": "ACN"}, "pos": {"ACN": {"entry": 247, "hw": 250, "stop": 200,
                                                    "entry_date": TODAY}}}
    Path(ds.STATE).write_text(json.dumps(state), encoding="utf-8")
    bs = dict({"updated": "x", "netliq": 200000, "cash": {"USD": 1000},
               "config": {"live_model": model},
               "positions": [{"symbol": "ACN", "qty": 6, "avg_cost": 245, "ccy": "USD"}]},
              **bot_state)
    Path(ds.BOT_STATE).write_text(json.dumps(bs), encoding="utf-8")
    Path(ds.NETLIQ_HIST).write_text(json.dumps({"series": [{"d": "2026-07-20", "nl": 200000}],
                                                "flows": []}), encoding="utf-8")

    def get_json(url, timeout=30):
        if url.endswith("/ACN.json"):
            return {"card": {"price": 240.0, "sma200": 250.0, "atr": 2.0}}   # regime break
        if url == ds.BASE + "data.json":
            return {"actions": [{"symbol": "NEWA", "action": "BUY", "price": 100.0,
                                 "score": 90}]}
        if "/chart/" in url and "HKD=X" in url:
            return {"chart": {"result": [{"meta": {"regularMarketPrice": 7.78}}]}}
        raise ValueError("offline " + url)

    def snap():
        raise ib_web.IbWebError("offline")
    with Patch(ds, get_json=get_json, _now_utc=lambda: RUN_AT), \
            Patch(ib_web, snapshot=snap):
        return ds.build_report(on_demand=True)[0]


V19_BLOCK = {"mode": "plan", "at": "2026-12-11 23:36 UTC", "book_as_of": "2026-12-11",
             "settled_close": "2026-12-11", "stale": False, "trading_nav_hkd": 199439.0,
             "refused": None, "skips": ["7832.T: one lot is above its target"],
             "orders": [{"symbol": "ACN", "action": "SELL", "qty": 6, "kind": "exit",
                         "reason": "not in the V19 book", "est_hkd": 11200, "px_local": 240},
                        {"symbol": "TBF", "action": "BUY", "qty": 266, "kind": "entry",
                         "reason": "target 26%", "est_hkd": 52700, "px_local": 25.46}],
             "whatif": [{"symbol": "TBF", "ok": True, "commission": "1.33 USD"}]}


def t11_the_digest_v19_sections():
    msg = digest({"v19": V19_BLOCK})
    assert "V19 dry run - not traded" in msg, msg
    sec = msg[msg.index("V19 dry run - not traded"):]
    assert "<code>SELL ACN 6 @ MKT</code>" in sec and "<code>BUY TBF 266</code>" in sec, sec
    assert "IB preview TBF: ok, commission 1.33 USD" in sec and "Nothing above was sent" in sec
    # D3+E1's own lists are unchanged: ACN's regime break is the SELL line
    head = msg[:msg.index("V19 dry run")]
    assert "<code>SELL ACN 6 @ MKT</code>" in head and "regime break" in head, head
    # no block yet
    assert "No V19 plan published yet" in digest({})
    # V19 mode: the lists ARE V19's orders, with what the bot did
    live = dict(V19_BLOCK, mode="live",
                results=[{"symbol": "ACN", "action": "SELL", "status": "sent"},
                         {"symbol": "TBF", "action": "BUY", "status": "skipped",
                          "note": "USD funding did not complete"}])
    msg = digest({"v19": live}, model="V19")
    assert "SELL</b> <i>(V19)</i>" in msg and "BUY</b> <i>(V19)</i>" in msg, msg
    assert "<code>SELL ACN 6 @ MKT</code>" in msg and "V19 exit: not in the V19 book · sent" in msg
    assert "<code>BUY TBF 266 @ LMT 25.59</code>" in msg, msg
    assert "skipped - USD funding did not complete" in msg, msg
    assert "regime break" not in msg and "NEWA" not in msg, "D3+E1 replay listed in V19 mode"
    assert "V19 dry run" not in msg
    assert "STILL WAITING" not in msg and "nothing for you to place" in msg, msg
    # Saturday: Friday's BIL order still waits for Monday's open - listed, not vanished
    sat = dict(live, orders=[], results=[], at="2026-12-19 23:35 UTC",
               working=[{"symbol": "BIL", "action": "BUY", "qty": 19}])
    msg = digest({"v19": sat}, model="V19")
    assert "<code>BUY BIL 19</code>" in msg and "Last check: 2026-12-19 23:35 UTC" in msg, msg
    assert msg.count("none new") == 1, "SELL has nothing waiting: plain none"
    assert msg.index("none new") < msg.index("STILL WAITING") < msg.index("POSITIONS"), msg
    sell = digest({"v19": dict(sat, working=[{"symbol": "TMO", "action": "SELL", "qty": 2}])}, model="V19")
    assert sell.index("none new") < sell.index("BUY</b>") and sell.count("none new") == 1, sell
    for odd in (None, "x", [None, 3, {}, {"symbol": "A", "action": "HOLD"}],
                [{"symbol": "A", "action": "BUY", "qty": "x"}]):
        msg = digest({"v19": dict(sat, working=odd)}, model="V19")
        assert "STILL WAITING" not in msg and "none new" not in msg and "POSITIONS" in msg, odd
    many = digest({"v19": dict(sat, working=[{"symbol": "S<%d" % i, "action": "SELL", "qty": 1}
                                             for i in range(15)])}, model="V19")
    assert "+3 more" in many and "S&lt;0" in many and "S<0" not in many, many
    msg = digest({"v19": V19_BLOCK}, model="V19")
    assert "published no traded V19 plan" in msg, msg
    assert "Manual mode" in digest({"v19": V19_BLOCK}), "the D3E1 digest's own line is unchanged"
    # V19's rules on the account's own money (20 Dec 2026): what V19 holds in this account
    own = dict(sat, method="own account", working=[],
               skips=[{"symbol": "4502.T", "reason": "one lot costs HK$32,924 and its slot is HK$9,932"}],
               own={"close": "2026-12-21", "funds": [{"symbol": "TBF", "qty": 259}, {"symbol": "BIL", "qty": 19}],
                    "stocks": [{"symbol": "N<V", "qty": 5, "entry": 180.0, "stop": 170.5, "last": 185.0,
                                "sessions": 3, "signal": "D3-Brk", "selling": True}],
                    "market": {"stock_limit_pct": 23.2, "stocks_pct": 4.5, "defensive": True,
                               "rebalance": ["the 15-session rebalance"], "signals": 1, "slots_used": 1}})
    msg = digest({"v19": own}, model="V19")
    sec = msg[msg.index("V19 IN THIS ACCOUNT"):]
    assert "the 2015 model is a shadow, not copied" in sec and "Stocks up to <b>23%</b> (now 4%)" in sec, sec
    assert "defensive · 1 of 10 places · 1 signal(s) · fund rebalance: the 15-session rebalance" in sec, sec
    assert "<code>N&lt;V 5</code> cut-loss 170.5 · held 3 session(s) · <b>SELLING</b>" in sec, sec
    assert "Funds: TBF 259, BIL 19" in sec and "4502.T: one lot costs HK$32,924" in sec, sec
    assert msg.index("V19 IN THIS ACCOUNT") < msg.index("POSITIONS"), msg
    assert "V19 IN THIS ACCOUNT" not in digest({"v19": sat}, model="V19"), "copy mode has no such section"
    for odd in (None, "x", {"market": "x", "stocks": [None, 3], "funds": "x"}):
        msg = digest({"v19": dict(own, own=odd)}, model="V19")
        assert "POSITIONS" in msg, odd
    # ONE switch: the digest has no flag of its own, it follows config.live_model
    assert not hasattr(ds, "LIVE_MODEL"), "daily_signal must not carry its own switch"
    assert ds.live_model({}) == "D3E1" and ds.live_model({"config": {"live_model": "v19"}}) \
        == "D3E1" and ds.live_model({"config": {"live_model": "V19"}}) == "V19"
    print("t11 digest: 'V19 dry run - not traded' in D3E1 mode; V19's orders as the SELL/BUY "
          "lists in V19 mode OK")


# -------------------------------------------------------- option A, real data --
def _real_account():
    """The last published live account (data/bot_state.json) as a fake broker,
    the matching state map, and the committed book."""
    bs = json.loads((REPO / "data" / "bot_state.json").read_text(encoding="utf-8"))
    book = json.loads((REPO / "data" / "v19_target_book.json").read_text(encoding="utf-8"))
    held = [(p["ib_symbol"], p["ccy"], p["qty"], p["avg_cost"]) for p in bs["positions"]]
    state = {"map": {p["ib_symbol"]: p["symbol"] for p in bs["positions"]},
             "pos": {p["symbol"]: {"entry": p["entry"], "hw": p["entry"], "stop": p["stop"],
                                   "entry_date": TODAY} for p in bs["positions"]}}
    cash = {k: float(v) for k, v in bs["cash"].items()}
    # IB quotes stand-in: the book's last for book names, IB's average cost else
    quotes = {}
    for t, row in ib_bot._v19_targets(book).items():
        c = ib_bot.to_ib(t)
        if c is not None and row.get("last"):
            quotes[c.symbol] = float(row["last"])
    for p in bs["positions"]:
        quotes.setdefault(p["ib_symbol"], float(p["avg_cost"]))
    ib = FakeIB(cash, held=held, quotes=quotes, netliq=float(bs["netliq"]))
    return bs, book, state, ib


def _planner_for(book):
    try:
        import v19_adapter
        if "target_after_next_open" in book and hasattr(v19_adapter, "plan_v19"):
            return v19_adapter.plan_v19, "v19_adapter.plan_v19 (real)"
    except Exception:
        pass
    weights = {r["ticker"]: r["weight_pct"] for r in (book.get("stocks") or [])
               + (book.get("etfs") or [])}
    return ((lambda b, **kw: fake_plan(b, weights=weights, **kw)),
            "the test's stand-in planner (no real plan_v19 / target_after_next_open)")


def _show(title, v, calls):
    print("    -- %s" % title)
    print("       book %s, settled close %s, stale %s, refused %s" % (
        v.get("book_as_of"), v.get("settled_close"), v.get("stale"), v.get("refused")))
    print("       trading NAV HK$%s = holdings %s + free cash %s %s" % (
        format(v.get("trading_nav_hkd") or 0, ",.0f"), (v.get("nav_parts") or {}).get("holdings"),
        (v.get("nav_parts") or {}).get("free_cash"),
        (v.get("nav_parts") or {}).get("free_cash_parts")))
    for o in v.get("orders") or []:
        print("       plan %-4s %5s %-7s %-5s ~HK$%s  (%s)" % (
            o["action"], o["qty"], o["symbol"], o.get("kind"),
            format(float(o.get("est_hkd") or 0), ",.0f"), str(o.get("reason"))[:60]))
    for sk in (v.get("skips") or [])[:12]:
        print("       skip %s" % (json.dumps(sk)[:110] if not isinstance(sk, str) else sk[:110]))
    for c in calls:
        sec, sym, ccy, act, qty, typ, lmt, tif, _cap = c
        print("       ORDER CALL %-4s %-4s %7g %-6s %-3s %s%s %s" % (
            sec, act, qty, sym, ccy, typ, (" @ %s" % lmt) if lmt else "", tif))
    for r in v.get("results") or []:
        if r.get("status") == "skipped":
            print("       not sent: %s %s %s - %s" % (r["action"], r["qty"], r["symbol"], r["note"]))


def t12_option_a_first_run_from_the_real_book_and_positions():
    """The last published live account (data/bot_state.json) and the committed
    book, through the real planner when v19_adapter has plan_v19. Quotes: the
    book's last for book names, IB's average cost for the rest (stand-ins); FX:
    USD 7.78, JPY 0.0518, EUR 8.70 HKD (assumed). No pocket is known in this
    harness, so the bot's own HKD is not spendable - the strict HKD path."""
    bs, book, state, ib = _real_account()
    planner, which = _planner_for(book)
    gen = datetime.strptime(book["generated_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)
    tonight = max(gen, datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)).replace(
        hour=23, minute=35, second=20)
    print("t12 real data: positions of bot_state %s, book %s (built %s), planner: %s"
          % (bs["updated"], book["as_of_bar"], book["generated_utc"], which))
    # 1. tonight's D3E1-mode dry run on this book: nothing may be sent
    err, st, lines, pub, rows = bot_run(
        ib_bot, ib, [], state=state, V19_BOOK=REPO / "data" / "v19_target_book.json",
        HK_ENABLED=True, _now_utc=lambda: tonight, _v19_planner=lambda: planner)
    assert err is None, repr(err)
    assert ib.calls == [], "the dry run sent %s" % ib.calls
    _show("D3E1 mode, dry run at %s UTC (NOT traded)" % tonight.strftime("%Y-%m-%d %H:%M"),
          pub[0]["v19"], ib.calls)
    # 1b. the same dry run with the book taken as fresh: the planner now plans
    # the whole switch, and still nothing at all is sent
    bs, book, state, ib = _real_account()
    ib.watch = {ib_bot.to_ib(t).symbol for t in ib_bot._v19_targets(book)} | {
        p_["ib_symbol"] for p_ in bs["positions"]}
    err, st, lines, pub, rows = bot_run(
        ib_bot, ib, [], state=state, V19_BOOK=REPO / "data" / "v19_target_book.json",
        HK_ENABLED=True, _now_utc=lambda: tonight,
        _v19_settled_close=lambda now: book["as_of_bar"], _v19_planner=lambda: planner)
    assert err is None, repr(err)
    v = pub[0]["v19"]
    if not (v["orders"] or v["refused"]):
        # nothing to do is right once the account holds all the book lets it (first so on
        # 18 Dec 2026, TBF and USDU filled): then nothing is held off the book, and every
        # name on it is either held or skipped with a reason
        want, held = set(ib_bot._v19_targets(book)), {p_["symbol"] for p_ in bs["positions"]}
        why = {s_["symbol"] for s_ in v["skips"]}
        assert held and held <= want and want <= held | why, (held, want, why, v)
    assert ib.calls == [] and ib.violations == [], (ib.calls, ib.violations)
    print("    -- D3E1 mode, book taken as fresh: %d V19 orders planned, 0 sent"
          % len(pub[0]["v19"]["orders"]))
    # 2. option A: the first V19 run, the book taken as decided on the latest
    # settled close (as the 22:40 post-close book will be)
    bs, book, state, ib = _real_account()
    # the first V19 run is the 23:35 UTC run after the book is built (orders go
    # only in the 22:30-00:30 UTC window; a book built by day, as the nightly
    # job's delayed schedule does, waits for that run)
    at = tonight
    real_fills = []
    for line in (REPO / "data" / "fills_ledger.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            real_fills.append(json.loads(line))
        except Exception:
            pass
    err, st, lines, pub, rows = bot_run(
        ib_bot, ib, [], state=state, V19_BOOK=REPO / "data" / "v19_target_book.json",
        LIVE_MODEL="V19", HK_ENABLED=True, _now_utc=lambda: at,
        _v19_bot_fills=lambda: (real_fills, True),
        _v19_settled_close=lambda now: book["as_of_bar"], _v19_planner=lambda: planner)
    assert err is None, repr(err)
    v = pub[0]["v19"]
    _show("V19 mode, option A first run at %s UTC, book taken as fresh"
          % at.strftime("%Y-%m-%d %H:%M"), v, ib.calls)
    # the HKD rule: nothing sells HKD (no pocket is known in this harness)
    for sec, sym, ccy, act, qty, *_ in ib.calls:
        if sec == "CASH":
            assert not ((act == "SELL" and sym == "HKD") or (act == "BUY" and ccy == "HKD")), sym
    # every managed holding off the book is sold, sells before buys
    targets = ib_bot._v19_targets(book)
    stk = [c for c in ib.calls if c[0] == "STK"]
    acts = [c[3] for c in stk]
    assert acts == sorted(acts, key=lambda a_: a_ != "SELL"), stk
    if not v.get("refused"):
        sold = {c[1] for c in stk if c[3] == "SELL"}
        off = {p["ib_symbol"] for p in bs["positions"] if p["symbol"] not in targets}
        deferred = {r["symbol"] for r in v.get("results") or [] if r.get("status") == "skipped"}
        assert off - sold <= {ib_bot.to_ib(s).symbol for s in deferred if ib_bot.to_ib(s)}, \
            (off, sold, deferred)
    print("t12 real data: the dry run sent nothing; option A made %d order calls (listed) OK"
          % len(ib.calls))


def t13_v19_off_by_default():
    src = (HERE / "ib_bot.py").read_text(encoding="utf-8")
    # shipped switched ON (owner, 16 Dec 2026: "switch it now"); every suite pins its own model
    assert '\nLIVE_MODEL = "V19"\n' in src.replace("\r\n", "\n")
    assert '\nV19_PLAN = "shadow"\n' in src.replace("\r\n", "\n")
    assert '\nV19_UNWIND_ON_ROLLBACK = True\n' in src.replace("\r\n", "\n")
    assert ib_bot.live_model() == "D3E1"
    for bad in ("v19", "V19 ", "live", "", None, 19):
        with Patch(ib_bot, LIVE_MODEL=bad):
            assert ib_bot.live_model() == "D3E1", bad
    with Patch(ib_bot, V19_PLAN="live"):
        assert ib_bot.v19_plan_mode() == "shadow"      # never sends
    # the dry run is fully guarded: a broken planner, NAV or book costs nothing
    ib = d3_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, D3_ACTIONS, state=D3_STATE, cards=D3_CARDS,
                                     V19_BOOK=Path(_TMP) / "nope.json")
    assert err is None and ib.calls, err
    assert any("REFUSED" in l for l in lines if l.startswith("V19 dry run")), lines
    print("t13 V19 ships off: LIVE_MODEL D3E1, any other value is D3E1, the dry run is "
          "guarded OK")



# ------------------------------------------------------ live-path review R3 --
def fill(eid, day, side, qty, sym, ref="mps-x", oid=None, cid=0, hhmm="14:30"):
    """A fills-ledger row; ref None = the owner's own trade (IB echoed no stamp)."""
    return {"execId": eid, "date": day, "ts": "%s %s" % (day, hhmm), "symbol": sym,
            "con_id": cid, "sec_type": "STK", "side": side, "qty": float(qty),
            "price": 100.0, "ccy": "USD", "source": "api", "order_ref": ref,
            "order_id": oid}


def t14_v19_never_sells_the_owners_hand_shares():
    # R3/H2. NVDA: the bot bought and sold it in the autumn (its map entry
    # outlives the sale); the owner bought 10 by hand in December. ACN: the
    # bot's 6, and 4 the owner added by hand. The book holds neither.
    book_p, _ = write_book([tgt("USDU", 31.0, 28.13, kind="etf")])
    state = json.loads(json.dumps(V19_STATE))
    state["map"]["NVDA"] = "NVDA"
    state["pos"]["NVDA"] = {"entry": 100, "hw": 100, "stop": 90, "entry_date": "2026-10-01"}
    rows = [fill("n1", "2026-10-01", "BOT", 5, "NVDA"), fill("n2", "2026-11-01", "SLD", 5, "NVDA"),
            fill("n3", "2026-12-01", "BOT", 10, "NVDA", ref=None),
            fill("a1", "2026-11-17", "BOT", 6, "ACN"),
            fill("a2", "2026-12-02", "BOT", 4, "ACN", ref=None),
            fill("t1", "2026-11-17", "BOT", 2, "TMO"),
            # IB did not echo the stamp, but the order id is the bot's own
            fill("j1", "2026-12-09", "BOT", 100, "9843", ref=None, oid="777")]
    ib = v19_ib()
    ib.held = [("ACN", "USD", 10, 245.0), ("TMO", "USD", 2, 690.5), ("9843", "JPY", 100, 3472.8),
               ("NVDA", "USD", 10, 120.0)]
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=state, V19_BOOK=book_p,
                                     LIVE_MODEL="V19", _v19_planner=lambda: fake_plan,
                                     _v19_bot_fills=lambda: (rows, True),
                                     _bot_order_ids=lambda: {"777"})
    assert err is None, repr(err)
    sells = {c[1]: c[4] for c in ib.calls if c[3] == "SELL"}
    assert "NVDA" not in sells, "sold the owner's hand-bought NVDA: %s" % sells
    assert sells.get("ACN") == 6, "sold more ACN than the bot's own 6: %s" % sells
    assert sells.get("9843") == 100 and sells.get("TMO") == 2, sells
    assert any("NVDA: 10 held, 0 the bot's own" in l for l in lines), lines
    assert any("ACN: 10 held, 6 the bot's own" in l for l in lines), lines
    # trading NAV counts only the bot's own shares
    v = pub[0]["v19"]
    assert abs(v["nav_parts"]["holdings"] - round((6 * 240.0 + 2 * 671.0) * 7.78
                                                  + 100 * 3500.0 * 0.0518)) <= 1, v["nav_parts"]
    # a holding the bot fully SOLD is forgotten (map and record), so a later
    # hand buy is the owner's; with the fills read incomplete nothing is cleared
    state2 = json.loads(json.dumps(V19_STATE))
    state2["map"]["OLD"] = "OLD"
    state2["pos"]["OLD"] = {"entry": 1, "hw": 1, "stop": 0, "entry_date": "2026-10-01"}
    rows2 = rows + [fill("o1", "2026-10-01", "BOT", 3, "OLD"),
                    fill("o2", "2026-12-10", "SLD", 3, "OLD")]
    for complete, gone in ((False, False), (True, True)):
        ib = v19_ib()
        err, st, lines, _, _ = bot_run(ib_bot, ib, [], state=state2, V19_BOOK=book_p,
                                       LIVE_MODEL="V19", _v19_planner=lambda: fake_plan,
                                       _v19_bot_fills=lambda: (rows2, complete))
        assert err is None and ("OLD" not in st["map"]) is gone, (complete, st["map"])
        assert ("OLD" not in st["pos"]) is gone
        if not complete:
            assert not [c for c in ib.calls if c[3] == "BUY"], "bought on an incomplete read"
    print("t14 V19 sells only the bot's own shares: the owner's hand-bought NVDA kept, "
          "ACN 6 of 10 sold; a fully sold holding forgotten (only on a complete read) OK")


def t15_a_phone_sell_is_not_bought_back():
    # R3/H3. The owner sold TBF from the phone; V19's book still holds it.
    book_p, book = write_book([tgt("TBF", 26.0, 25.46, kind="etf"),
                               tgt("COP", 5.0, 128.37, stop=120.0)])
    d = Path(tempfile.mkdtemp(prefix="phone-", dir=str(_TMP)))
    with Patch(ib_bot, STATE=d / "state.json", V19_BOOK=book_p, log=lambda *a: None):
        st = json.loads(json.dumps(V19_STATE))
        ib_bot.note_phone_sell(st, "TBF", 100, now_utc=RUN_AT)
        on_disk = json.loads((d / "state.json").read_text(encoding="utf-8"))
    assert on_disk["_phone_sold"]["TBF"]["book"] == "2026-12-11", on_disk
    seen = {}

    def planner(b, blocked=frozenset(), **kw):        # P's parameter
        seen["blocked"] = set(blocked)
        return fake_plan(b, **kw)
    ib = v19_ib()
    err, st1, lines, pub, _ = bot_run(ib_bot, ib, [], state=on_disk, V19_BOOK=book_p,
                                      LIVE_MODEL="V19", _v19_planner=lambda: planner)
    assert err is None and seen["blocked"] == {"TBF"}, (err, seen)
    assert "TBF" not in [c[1] for c in ib.calls if c[3] == "BUY"], ib.calls
    assert "COP" in [c[1] for c in ib.calls if c[3] == "BUY"], ib.calls
    # a planner without the parameter: the bot's own guard drops the buy
    ib = v19_ib()
    err, _, lines, pub, _ = bot_run(ib_bot, ib, [], state=on_disk, V19_BOOK=book_p,
                                    LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    assert "TBF" not in [c[1] for c in ib.calls if c[3] == "BUY"], ib.calls
    assert any("sold from the phone" in str(x) for x in pub[0]["v19"]["skips"]), pub[0]["v19"]
    # the book exits TBF (12-12), then enters it again (12-14): the block lifts
    p2, _ = write_book([tgt("COP", 5.0, 128.37, stop=120.0)], as_of="2026-12-12")
    p3, _ = write_book([tgt("TBF", 26.0, 25.46, kind="etf")], as_of="2026-12-14")
    day2 = datetime(2026, 12, 12, 23, 35, 20, tzinfo=timezone.utc)
    day3 = datetime(2026, 12, 14, 23, 35, 20, tzinfo=timezone.utc)
    err, st2, _, _, _ = bot_run(ib_bot, v19_ib(), [], state=st1, V19_BOOK=p2, LIVE_MODEL="V19",
                                _now_utc=lambda: day2, _v19_settled_close=lambda n: "2026-12-12",
                                _v19_planner=lambda: fake_plan)
    assert st2["_phone_sold"]["TBF"]["exited"] == "2026-12-12", st2["_phone_sold"]
    ib = v19_ib()
    err, st3, lines, _, _ = bot_run(ib_bot, ib, [], state=st2, V19_BOOK=p3, LIVE_MODEL="V19",
                                    _now_utc=lambda: day3,
                                    _v19_settled_close=lambda n: "2026-12-14",
                                    _v19_planner=lambda: fake_plan)
    assert "TBF" in [c[1] for c in ib.calls if c[3] == "BUY"], ib.calls
    assert "_phone_sold" not in st3 or "TBF" not in st3["_phone_sold"], st3
    # ib_commands records the sale after the DONE save, and only when IB took it
    src = (HERE / "ib_commands.py").read_text(encoding="utf-8")
    body = src[src.index("def _execute("):]
    assert body.index("_save_done(done)\n            # Counted") < \
        body.index("ib_bot.note_phone_sell(state, sold_ysym"), "recorded before the DONE save"
    print("t15 a phone SELL blocks V19's re-buy (planner told, bot guard too) until the "
          "book exits and re-enters the name OK")


def t16_refused_or_stale_plan_still_checks_stops():
    # R3/M1. The planner fails: no buys, but every managed holding is judged
    # on its stop and settled close - V19's book stop where the book holds it,
    # else the stored D3+E1 stop; one holding with no card never blocks the others.
    book_p, _ = write_book(V19_TARGETS[:4])
    cards = {"ACN": {"price": 200.0},                # stored D3+E1 stop 219.77: SELL
             "TMO": {"price": 671.0}}                # V19 stop 640.524: kept; 9843.T: no card

    def boom(b, **kw):
        raise RuntimeError("planner bug")
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, LIVE_MODEL="V19", _v19_planner=lambda: boom)
    assert err is None, repr(err)
    assert [(c[3], c[1], c[4]) for c in ib.calls] == [("SELL", "ACN", 6)], ib.calls
    chk = {c["symbol"]: c for c in pub[0]["v19"]["stop_checks"]}
    assert chk["ACN"]["stop_from"] == "stored D3+E1 stop" and chk["ACN"]["note"] == "SELL", chk
    assert chk["TMO"]["stop_from"] == "V19 book" and chk["TMO"]["stop"] == 640.524, chk
    assert "not judged" in chk["9843.T"]["note"], chk
    assert "HAND" not in chk, "the owner's holding was judged"
    print("t16 refused plan: exits only on settled-close stops (V19's or the stored D3+E1 "
          "stop), an unpriceable holding skipped, nothing bought OK")


def t17_v19_orders_only_at_the_evening_run():
    # R3/M2. The 10:00 London catch-up in V19 mode: a fresh plan with buys and
    # exits, but only stop checks run and nothing else is sent.
    book_p, _ = write_book(V19_TARGETS[:4], as_of="2026-12-14")
    at10 = datetime(2026, 12, 15, 10, 0, 20, tzinfo=timezone.utc)
    cards = {"ACN": {"price": 240.0}, "TMO": {"price": 671.0}, "9843.T": {"price": 3500.0}}
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, LIVE_MODEL="V19", _now_utc=lambda: at10,
                                     _v19_planner=lambda: fake_plan)
    assert err is None, repr(err)
    v = pub[0]["v19"]
    assert v["stale"] is False and "not the evening run" in v["exits_only"], v
    assert ib.calls == [], "orders sent outside the evening run: %s" % ib.calls
    assert not st.get("_v19_pending"), st
    # the same book at the evening run of its own close (14 Dec 23:35) trades
    ib = v19_ib()
    err, _, _, _, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p, cards=cards,
                              LIVE_MODEL="V19", _v19_planner=lambda: fake_plan,
                              _now_utc=lambda: datetime(2026, 12, 14, 23, 35, 20,
                                                        tzinfo=timezone.utc))
    assert any(c[3] == "BUY" for c in ib.calls), ib.calls
    for hm, ok in (((23, 35), True), ((22, 30), True), ((0, 20), True), ((0, 30), False),
                   ((10, 0), False), ((12, 0), False), ((22, 29), False)):
        assert ib_bot._v19_in_order_window(at10.replace(hour=hm[0], minute=hm[1])) is ok, hm
    print("t17 V19 orders only at the 23:35 UTC run; the 10:00 catch-up checks stops "
          "and sends nothing else OK")


def t18_v19_tag_only_when_the_buy_fills():
    # R3/L1. Run 1 (V19) sends BUY USDU (new) and an ADD to the kept D3+E1
    # TMO; neither is tagged. Rollback run 2: USDU filled (the bot's stamped
    # fill), the TMO add never did - USDU is unwound, TMO is kept.
    book_p, _ = write_book([tgt("USDU", 31.0, 28.13, kind="etf"),
                            tgt("TMO", 20.0, 671.34, stop=640.524)])
    ib = v19_ib()
    err, st, _, _, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                               LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    assert err is None, repr(err)
    assert {c[1] for c in ib.calls if c[3] == "BUY"} >= {"USDU", "TMO"}, ib.calls
    assert set(st["_v19_pending"]) >= {"USDU", "TMO"}, st["_v19_pending"]
    assert "model" not in st["pos"]["USDU"] and "model" not in st["pos"]["TMO"], st["pos"]
    q_usdu = next(c[4] for c in ib.calls if c[1] == "USDU")
    later = datetime(2026, 12, 14, 23, 35, 20, tzinfo=timezone.utc)
    rows = [fill("u1", "2026-12-14", "BOT", q_usdu, "USDU", hhmm="14:31")]
    ib = v19_ib()
    ib.held.append(("USDU", "USD", q_usdu, 28.1))
    err, st2, lines, _, _ = bot_run(ib_bot, ib, [], state=st, cards=D3_CARDS, V19_PLAN="off",
                                    _now_utc=lambda: later, _v19_bot_fills=lambda: (rows, True))
    assert err is None, repr(err)
    assert st2["pos"]["USDU"]["model"] == "V19" and "model" not in st2["pos"]["TMO"], st2["pos"]
    sells = [(c[1], c[4]) for c in ib.calls if c[3] == "SELL"]
    assert ("USDU", q_usdu) in sells and "TMO" not in [x[0] for x in sells], sells
    # the rollback forgets the still-pending TMO add (R5/4): a later D3+E1 buy of
    # TMO is never taken for V19's fill
    assert "_v19_pending" not in st2, st2.get("_v19_pending")
    assert any("TMO (sent" in l and "forgotten at the rollback" in l for l in lines), lines
    later2 = datetime(2026, 12, 16, 23, 35, 20, tzinfo=timezone.utc)
    rows_d3 = rows + [fill("d1", "2026-12-15", "BOT", 3, "TMO", hhmm="14:31")]
    ib = v19_ib()
    ib.held.append(("USDU", "USD", q_usdu, 28.1))
    ib.held = [h if h[0] != "TMO" else ("TMO", "USD", 5, 690.0) for h in ib.held]
    err, st_x, _, _, _ = bot_run(ib_bot, ib, [], state=st2, cards=D3_CARDS, V19_PLAN="off",
                                 _now_utc=lambda: later2, _v19_bot_fills=lambda: (rows_d3, True))
    assert "model" not in st_x["pos"]["TMO"] and "TMO" not in [c[1] for c in ib.calls], ib.calls
    # the owner added 50 USDU by hand: the rollback sells only the bot's own
    ib = v19_ib()
    ib.held.append(("USDU", "USD", q_usdu + 50, 28.1))
    rows2 = rows + [fill("u2", "2026-12-15", "BOT", 50, "USDU", ref=None)]
    err, st3, _, _, _ = bot_run(ib_bot, ib, [], state=st2, cards=D3_CARDS, V19_PLAN="off",
                                _now_utc=lambda: later, _v19_bot_fills=lambda: (rows2, True))
    assert ("USDU", q_usdu) in [(c[1], c[4]) for c in ib.calls if c[3] == "SELL"], ib.calls
    print("t18 a V19 buy is tagged only when it fills: rollback unwinds the filled USDU "
          "(the bot's shares only), keeps TMO whose V19 add never filled OK")


def t19_stale_stops_use_the_settled_close():
    # R3/L3. IB's after-hours last (120) is below COP's stop but its settled
    # close (the card, 130) is above it: kept. A card built before the close
    # settled is not judged at all.
    tg = [tgt("COP", 5.0, 128.37, stop=129.0)]
    book_p, _ = write_book(tg, as_of="2026-12-10")
    state = json.loads(json.dumps(V19_STATE))
    state["map"]["COP"] = "COP"
    state["pos"]["COP"] = {"entry": 138.8, "hw": 140, "stop": 128.0, "entry_date": TODAY}
    ib = v19_ib()
    ib.held.append(("COP", "USD", 9, 138.8))
    ib.quotes["COP"] = 120.0
    cards = {"COP": {"price": 130.0}}
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=state, V19_BOOK=book_p, cards=cards,
                                     LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    assert err is None and "COP" not in [c[1] for c in ib.calls], ib.calls
    chk = {c["symbol"]: c for c in pub[0]["v19"]["stop_checks"]}
    assert chk["COP"]["close"] == 130.0 and chk["COP"]["note"] == "above the stop", chk
    # a card from a build that started before the US close settled
    ib = v19_ib()
    ib.held.append(("COP", "USD", 9, 138.8))

    def get_old(url):
        if url == ib_bot.SIGNALS_URL:
            return {"actions": []}
        if url.endswith("/COP.json"):
            return {"card": {"price": 100.0}, "generated_at": "2026-12-11T15:00:00Z"}
        raise AssertionError(url)
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=state, V19_BOOK=book_p,
                                     LIVE_MODEL="V19", get_json=get_old,
                                     _v19_planner=lambda: fake_plan)
    chk = {c["symbol"]: c for c in pub[0]["v19"]["stop_checks"]}
    assert err is None and "COP" not in [c[1] for c in ib.calls], ib.calls
    assert "not on the settled close" in chk["COP"]["note"], chk
    # the kept copy of a missing book is planned stale, never fresh
    st_kept = dict(state, _v19_book=json.loads(book_p.read_text(encoding="utf-8")))
    st_kept["_v19_book"]["as_of_bar"] = "2026-12-11"           # even "today's" copy
    st_kept["_v19_book"]["decided_on_close"] = "2026-12-11"
    ib = v19_ib()
    err, _, lines, pub, _ = bot_run(ib_bot, ib, [], state=st_kept, V19_BOOK=book_p.with_name("x"),
                                    cards=cards, LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    assert err is None and pub[0]["v19"]["stale"] is True, pub[0]["v19"]
    assert not [c for c in ib.calls if c[3] == "BUY"], ib.calls
    print("t19 stale stops are judged on the settled close (card), not IB's after-hours "
          "last; a pre-settle card is not judged; the kept book copy is always stale OK")


def t20_alerts_once_a_day():
    # R3/L4 and H1: a stale book is one calm notice a day; a refused V19 buy
    # one alert per instrument per day.
    box = Path(tempfile.mkdtemp(prefix="box-", dir=str(_TMP)))
    book_p, _ = write_book(V19_TARGETS[:4], as_of="2026-12-10")
    cards = {"ACN": {"price": 240.0}, "TMO": {"price": 671.0}, "9843.T": {"price": 3500.0}}
    for _ in range(2):
        bot_run(ib_bot, v19_ib(), [], state=V19_STATE, V19_BOOK=book_p, cards=cards,
                outbox=box, LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    q = [d for _, d in alerts._queued()]
    stale = [d for d in q if "not updated for the latest close" in d["text"]]
    assert len(stale) == 1 and stale[0]["text"].startswith("ℹ️"), q
    box = Path(tempfile.mkdtemp(prefix="box-", dir=str(_TMP)))
    book_p, _ = write_book(V19_TARGETS[:4])
    for _ in range(2):
        bot_run(ib_bot, v19_ib(refuse={"USDU"}), [], state=V19_STATE, V19_BOOK=book_p,
                outbox=box, LIVE_MODEL="V19", _v19_planner=lambda: fake_plan)
    q = [d for _, d in alerts._queued()]
    ref = [d for d in q if "V19 BUY" in d["text"] and "REFUSED" in d["text"]]
    assert len(ref) == 1 and "USDU" in ref[0]["text"], q
    print("t20 a stale book is one calm notice a day; a refused V19 buy one alert per "
          "instrument per day OK")


def t21_a_buy_cut_below_its_minimum_is_not_sent():
    # R5/2 (M5). The planner gets the run's spendable cash; and in the executor
    # a buy that the one-pass funding cuts below its min_qty is skipped before
    # any conversion - never a sliver with its own FX order.
    book_p, _ = write_book([tgt("USDU", 31.0, 28.13, kind="etf")])
    seen = {}

    def planner(b, spendable_hkd=None, **kw):
        seen["spendable"] = spendable_hkd
        p_ = fake_plan(b, **kw)
        for o in p_["orders"]:
            if o["action"] == "BUY":
                o["min_qty"] = o["qty"]                    # nothing smaller is worth it
        return p_
    ib = v19_ib(cash={"USD": 500.0, "JPY": 2000.0, "EUR": 10.0, "HKD": 2.0})
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     LIVE_MODEL="V19", _v19_planner=lambda: planner)
    assert err is None, repr(err)
    free = pub[0]["v19"]["nav_parts"]["free_cash_exact"]
    assert seen["spendable"] == free and free > 0, (seen, free)
    assert not [c for c in ib.calls if c[0] == "CASH"], "an FX order for a cut buy: %s" % ib.calls
    assert not [c for c in ib.calls if c[3] == "BUY"], ib.calls
    res = {r["symbol"]: r for r in pub[0]["v19"]["results"]}
    assert "below its smallest worthwhile size" in res["USDU"]["note"], res
    print("t21 the planner gets spendable cash; a buy cut below its min_qty is skipped "
          "before any conversion OK")


def t22_shares_the_bot_has_no_fill_for_are_alerted():
    # R5/3. ACN: 10 held, the bot's 6 and the owner's 4 (his own fill). COP: 20
    # held after a 2-for-1 split, the bot's fill says 10 - no fill explains 10.
    # Neither extra is ever sold; each gets one alert a day and is published.
    book_p, _ = write_book([tgt("COP", 5.0, 128.37, stop=60.0)])
    state = json.loads(json.dumps(V19_STATE))
    state["map"]["COP"] = "COP"
    state["pos"]["COP"] = {"entry": 138.8, "hw": 140, "stop": 60.0, "entry_date": TODAY}
    rows = [fill("a1", "2026-11-17", "BOT", 6, "ACN"),
            fill("a2", "2026-12-02", "BOT", 4, "ACN", ref=None),
            fill("c1", "2026-11-05", "BOT", 10, "COP"),
            fill("t1", "2026-11-17", "BOT", 2, "TMO"),
            fill("j1", "2026-12-09", "BOT", 100, "9843")]
    box = Path(tempfile.mkdtemp(prefix="box-", dir=str(_TMP)))
    for _ in range(2):
        ib = v19_ib()
        ib.held = [("ACN", "USD", 10, 245.0), ("TMO", "USD", 2, 690.5),
                   ("9843", "JPY", 100, 3472.8), ("COP", "USD", 20, 64.0)]
        ib.quotes["COP"] = 64.0
        err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=state, V19_BOOK=book_p,
                                         outbox=box, LIVE_MODEL="V19",
                                         _v19_planner=lambda: fake_plan,
                                         _v19_bot_fills=lambda: (rows, True))
        assert err is None, repr(err)
        sells = {c[1]: c[4] for c in ib.calls if c[3] == "SELL"}
        assert sells.get("ACN") == 6 and sells.get("COP", 0) <= 10, sells
    extra = {x["symbol"]: x for x in pub[0]["v19"]["not_bots_shares"]}
    assert extra["ACN"]["owners"] == 4 and extra["ACN"]["unexplained"] == 0, extra
    assert extra["COP"]["bots"] == 10 and extra["COP"]["unexplained"] == 10, extra
    q = [d["text"] for _, d in alerts._queued()]
    acn = [t for t in q if t.startswith("⚠️ ACN: IB holds 10")]
    cop = [t for t in q if t.startswith("⚠️ COP: IB holds 20")]
    assert len(acn) == 1 and "bought by the owner" in acn[0], q
    assert len(cop) == 1 and "stock split" in cop[0] and "never sells" in cop[0], q
    print("t22 shares with no bot fill (the owner's, or a split) are never sold, published, "
          "and alerted once a day each OK")


def t23_unattributable_holdings_send_nothing():
    # R5/5. The bot's fills cannot be read at all: no V19 order of any kind, one
    # loud alert, the reason published.
    book_p, _ = write_book(V19_TARGETS[:4])

    def broken():
        raise OSError("fills ledger unreadable")
    box = Path(tempfile.mkdtemp(prefix="box-", dir=str(_TMP)))
    cards = {"ACN": {"price": 100.0}, "TMO": {"price": 100.0}, "9843.T": {"price": 100.0}}
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, outbox=box, LIVE_MODEL="V19",
                                     _v19_planner=lambda: fake_plan, _v19_bot_fills=broken)
    assert err is None and ib.calls == [], ib.calls
    v = pub[0]["v19"]
    assert "fills ledger unreadable" in v["attribution_error"] and v["refused"], v
    q = [d["text"] for _, d in alerts._queued()]
    assert len([t for t in q if t.startswith("🚨 V19 could not work out")]) == 1, q
    # one holding that cannot be attributed: the plan is refused (no buys); the
    # rest are still judged on their stops
    real = ib_bot._bot_and_hand_qty

    def one_bad(rows, sym, *a):
        if sym == "TMO":
            raise ValueError("bad row")
        return real(rows, sym, *a)
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, LIVE_MODEL="V19", _v19_planner=lambda: fake_plan,
                                     _bot_and_hand_qty=one_bad)
    assert err is None and not [c for c in ib.calls if c[3] == "BUY"], ib.calls
    assert "TMO" not in [c[1] for c in ib.calls], "sold a holding it could not attribute"
    assert ("SELL", "ACN") in [(c[3], c[1]) for c in ib.calls], ib.calls   # stop 219.77 > 100
    # a rollback unwind that cannot attribute sells nothing
    state = json.loads(json.dumps(D3_STATE))
    state["map"]["TBF"] = "TBF"
    state["pos"]["TBF"] = {"entry": 25.5, "hw": 25.5, "stop": 0, "entry_date": TODAY,
                           "model": "V19"}
    ib = FakeIB(D3_CASH, held=D3_HELD + [("TBF", "USD", 266, 25.5)])
    err, st, lines, _, _ = bot_run(ib_bot, ib, [], state=state, cards=D3_CARDS, V19_PLAN="off",
                                   _bot_and_hand_qty=lambda *a: 1 / 0)
    assert err is None and "TBF" not in [c[1] for c in ib.calls], ib.calls
    assert any("V19 unwind NOT sent" in l for l in lines), lines
    print("t23 when the bot's own shares cannot be worked out: nothing unattributable is "
          "sold or bought, one loud alert, the reason published OK")


# Every real file a trading run's publish could write (publish_state and the
# tax, fills, dividend and cut-loss steps behind it).
PUBLISHED_FILES = ("bot_state.json", "tax_report.json", "fills_ledger.jsonl",
                   "dividends_ledger.jsonl", "netliq_history.json", "stop_history.json",
                   "day_parts.json", "hk_board_lots.json",
                   # records_mirror.py (2026-12-16): the public copies publish_state writes
                   "orders_ledger.jsonl", "bot_internal_state.json", "activity_ledger.jsonl")


def _data_files():
    """{path: bytes} of the real data/ files a run could write, to prove this
    suite writes none of them."""
    out = {}
    for name in PUBLISHED_FILES:
        p = REPO / "data" / name
        if p.is_file():
            try:
                out[str(p)] = p.read_bytes()
            except OSError:
                pass
    return out



def t24_preflight_holds_the_handover_when_ib_would_refuse_a_buy():
    # Antigravity's live audit P0-2 (owner, 16 Dec 2026): before a V19 run sends
    # anything, IB previews every planned BUY (what-if, which cannot place an
    # order). A refusal holds the whole plan when it also sells: holdings are
    # never sold for buys IB will not take.
    book_p, _ = write_book(V19_TARGETS)
    asked = []

    def client(answers):
        def fn(c, side, qty, lim):
            asked.append((c.symbol, side, qty, lim))
            return dict(answers.get(c.symbol) or {"ok": True, "amount": "1"})
        return lambda ib_: (fn, None)
    cards = {"ACN": {"price": 240.0}, "TMO": {"price": 671.0}, "9843.T": {"price": 3500.0}}
    box = Path(tempfile.mkdtemp(prefix="box-", dir=str(_TMP)))
    no = {"TBF": {"ok": False, "error": "No trading permissions for this instrument"}}
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, outbox=box, LIVE_MODEL="V19",
                                     HK_ENABLED=True, _v19_planner=lambda: fake_plan,
                                     _v19_whatif_client=client(no))
    assert err is None, repr(err)
    assert ib.calls == [], "the plan went out: %s" % ib.calls
    assert {a[0] for a in asked} >= {"USDU", "TBF", "COP"} and all(a[1] == "BUY" for a in asked)
    v = pub[0]["v19"]
    assert "IB would refuse a planned buy" in v["exits_only"] and "TBF" in v["exits_only"], v
    assert [r["symbol"] for r in v["preflight"] if r["verdict"] == "refused"] == ["TBF"], v
    q = [d["text"] for _, d in alerts._queued()]
    assert len([x for x in q if "V19 pre-trade check" in x and "TBF" in x]) == 1, q
    # a stop that is hit still sells in the held run
    cards_hit = dict(cards, ACN={"price": 200.0})
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards_hit, LIVE_MODEL="V19", HK_ENABLED=True,
                                     _v19_planner=lambda: fake_plan,
                                     _v19_whatif_client=client(no))
    assert err is None and [(c[3], c[1]) for c in ib.calls] == [("SELL", "ACN")], ib.calls
    # an answer about cash (each buy is funded by a conversion at send time) and a
    # routine question the order path confirms are not refusals: the plan goes
    ok = {"TBF": {"ok": False, "error": "Insufficient available funds for this order"},
          "USDU": {"ok": False, "error": "IB asked a question instead of previewing: x",
                   "routine_question": True}}
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, LIVE_MODEL="V19", HK_ENABLED=True,
                                     _v19_planner=lambda: fake_plan,
                                     _v19_whatif_client=client(ok))
    assert err is None, repr(err)
    acts = {(c[3], c[1]) for c in ib.calls if c[0] == "STK"}
    assert {("SELL", "ACN"), ("BUY", "TBF"), ("BUY", "USDU")} <= acts, acts
    assert not pub[0]["v19"].get("exits_only"), pub[0]["v19"]
    # a question the order path would decline is a refusal
    q2 = {"COP": {"ok": False, "error": "IB asked a question instead of previewing: odd"}}
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, LIVE_MODEL="V19", HK_ENABLED=True,
                                     _v19_planner=lambda: fake_plan,
                                     _v19_whatif_client=client(q2))
    assert err is None and ib.calls == [], ib.calls
    # the what-if call itself failing holds the plan too (fail closed)
    def boom(c, side, qty, lim):
        raise RuntimeError("what-if request failed")
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=V19_STATE, V19_BOOK=book_p,
                                     cards=cards, LIVE_MODEL="V19", HK_ENABLED=True,
                                     _v19_planner=lambda: fake_plan,
                                     _v19_whatif_client=lambda ib_: (boom, None))
    assert err is None and ib.calls == [], ib.calls
    # a buys-only plan just drops the refused buy; the rest go
    state = {"map": {}, "pos": {}}
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=state, V19_BOOK=book_p,
                                     cards=cards, LIVE_MODEL="V19", HK_ENABLED=True,
                                     _v19_planner=lambda: fake_plan,
                                     _v19_whatif_client=client(no))
    assert err is None, repr(err)
    bought = {c[1] for c in ib.calls if c[0] == "STK" and c[3] == "BUY"}
    assert "TBF" not in bought and {"USDU", "COP"} <= bought, ib.calls
    assert not [c for c in ib.calls if c[0] == "STK" and c[3] == "SELL"], ib.calls
    assert any("TBF: IB would refuse this buy" in s for s in pub[0]["v19"]["skips"]), pub[0]["v19"]
    # the check itself failing on a buys-only plan sends no buy at all
    def broken(ib_, orders, targets):
        raise RuntimeError("bug")
    ib = v19_ib()
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state={"map": {}, "pos": {}},
                                     V19_BOOK=book_p, cards=cards, LIVE_MODEL="V19",
                                     HK_ENABLED=True, _v19_planner=lambda: fake_plan,
                                     _v19_preflight=broken)
    assert err is None and not [c for c in ib.calls if c[3] == "BUY"], ib.calls
    # the published rules say the check is on
    with Patch(ib_bot, LIVE_MODEL="V19"):
        cfg = ib_bot.effective_config(False)
    assert str(cfg.get("v19_preflight", "")).startswith("IB what-if"), cfg
    # whatif_summary: a question the order path confirms is marked routine
    r = ib_orders.whatif_summary([{"id": "x1", "message": ["You are submitting an order "
                                                             "without market data."]}])
    assert r["ok"] is False and r.get("routine_question") is True, r
    r = ib_orders.whatif_summary([{"id": "x2", "message": ["Leveraged ETF warning"]}])
    assert not r.get("routine_question"), r
    print("t24 pre-trade check: a buy IB would refuse holds the whole plan when it also "
          "sells (stops still checked, one alert); cash answers and routine questions are "
          "not refusals; a failed check holds; a buys-only plan drops only the refused buy OK")

def t25_a_stock_is_opened_only_on_a_signal_the_bot_saw():
    """Owner, 18 Dec 2026, through the whole bot with the real planner: PANW is in the book
    with no signal - not bought; BIL is. A signal seen on one night's book lets a missed buy
    be retried; a --dry run remembers nothing."""
    import v19_adapter
    P = [tgt("PANW", 7.5, 487.45, stop=436.96), tgt("BIL", 7.1, 91.57, kind="etf")]

    def book(as_of, targets, queued=()):
        path, b = write_book(targets, as_of=as_of)
        b["guards"] = {"max_gross": 0.99}
        b["next_open"] = [{"ticker": s, "kind": "stock", "action": "BUY",
                           "reason": "entry signal D3-Brk"} for s in queued]
        path.write_text(json.dumps(b), encoding="utf-8")
        return path

    def night(path, as_of, state, **kw):
        y, m, d = map(int, as_of.split("-"))
        ib = v19_ib()
        ib.quotes.update({"PANW": 487.45, "BIL": 91.57})
        err, st, lines, pub, _ = bot_run(
            ib_bot, ib, [], state=state, V19_BOOK=path, LIVE_MODEL="V19",
            _now_utc=lambda: datetime(y, m, d, 23, 35, 20, tzinfo=timezone.utc),
            _v19_settled_close=lambda n: as_of, _v19_planner=lambda: v19_adapter.plan_v19, **kw)
        assert err is None, err
        return [c[1] for c in ib.calls if c[3] == "BUY"], st, pub[0]["v19"]
    st0 = json.loads(json.dumps(V19_STATE))
    buys, st, v = night(book("2026-12-18", P), "2026-12-18", st0)
    assert "PANW" not in buys and "BIL" in buys, (buys, v)
    assert any("no recent V19 buy signal" in str(s) for s in v["skips"]), v["skips"]
    assert st.get("_v19_signals") == {}, st.get("_v19_signals")
    # Thursday's book queues the buy: bought, and remembered with its close
    buys, st, v = night(book("2026-12-17", P, ["PANW"]), "2026-12-17", st0)
    assert "PANW" in buys and st["_v19_signals"] == {"PANW": "2026-12-17"}, (buys, st.get("_v19_signals"))
    # it did not fill; Friday's book holds PANW and queues nothing: retried
    miss = json.loads(json.dumps(st0)); miss["_v19_signals"] = st["_v19_signals"]
    buys, st, v = night(book("2026-12-18", P), "2026-12-18", miss)
    assert "PANW" in buys and st["_v19_signals"] == {"PANW": "2026-12-17"}, (buys, v)
    # a week later it is too old to retry
    buys, st, v = night(book("2026-12-24", P), "2026-12-24", miss)
    assert "PANW" not in buys and "BIL" in buys, (buys, v)
    # a book without it forgets the signal: dropped on Friday, back on Monday - not bought
    buys, st, v = night(book("2026-12-18", P[1:]), "2026-12-18", miss)
    assert st["_v19_signals"] == {}, st["_v19_signals"]
    back = json.loads(json.dumps(st0)); back["_v19_signals"] = st["_v19_signals"]
    buys, st, v = night(book("2026-12-21", P), "2026-12-21", back)
    assert "PANW" not in buys and "BIL" in buys, (buys, v)
    # the signal night's run is refused (inputs unreadable; the bot's holdings unknown): the
    # signal is still remembered, so the next night buys it - and a drop-out still forgets it
    def boom(*a, **k):
        raise RuntimeError("quotes down")
    lost = lambda *a, **k: ({}, False, [], {"errors": ["PANW: fills unreadable"], "extra": {}})
    for broken in ({"_v19_inputs": boom}, {"_v19_managed": lost}):
        buys, st, v = night(book("2026-12-17", P, ["PANW"]), "2026-12-17", st0, **broken)
        assert not buys and v["refused"] and st["_v19_signals"] == {"PANW": "2026-12-17"}, (v, st.get("_v19_signals"))
        buys, st, v = night(book("2026-12-18", P[1:]), "2026-12-18", miss, **broken)
        assert not buys and v["refused"] and st["_v19_signals"] == {}, (v, st.get("_v19_signals"))
    # bought on its signal, then sold: that buy was not missed, so it is not bought again
    sig = {"as_of_bar": "2026-12-18", "target_after_next_open": P, "next_open": []}
    s = {"_v19_signals": {"PANW": "2026-12-17"}}
    assert ib_bot._v19_signals(s, sig, {"PANW": {"qty": 3}}, False) == {} and s["_v19_signals"] == {}
    s = {"_v19_signals": {"PANW": "2026-12-17"}}
    assert ib_bot._v19_signals(s, sig, {"PANW": {"qty": 0}, "BIL": {"qty": 5}}, False) == {"PANW": "2026-12-17"}
    # a broken record in state never stops the run, and never counts as a signal
    for bad in ("x", ["PANW"], {"PANW": None}, {"PANW": 5}):
        s = json.loads(json.dumps(st0)); s["_v19_signals"] = bad
        buys, st, v = night(book("2026-12-18", P), "2026-12-18", s)
        assert "PANW" not in buys and "BIL" in buys and not v.get("refused"), (bad, buys, v)
    s = {}
    assert ib_bot._v19_signals(s, {"as_of_bar": "2026-12-17", "target_after_next_open": P, "next_open": [
        {"ticker": "PANW", "kind": "stock", "action": "BUY"}]}, {"PANW": {"qty": 3}}, True) == {
            "PANW": "2026-12-17"} and s == {}
    print("t25 a stock is opened only on a signal the bot saw published; a missed one is "
          "retried for 3 trading days; funds follow the book OK")


if __name__ == "__main__":
    _BEFORE = _data_files()
    t1_d3e1_orders_are_byte_for_byte_the_pre_v19_bot()
    t2_the_dry_run_sends_nothing_for_a_v19_plan_item()
    t3_the_published_block_and_config()
    t4_whatif_can_never_place_an_order()
    t5_v19_mode_trades_the_plan_through_the_order_path()
    t6_v19_funding_quote_guard_and_value_cap()
    t7_two_runs_never_duplicate_an_order()
    t8_stale_or_missing_book_and_the_bot_guards()
    t9_rollback_unwinds_v19_holdings()
    t10_hk_lots_for_the_crypto_etfs()
    t11_the_digest_v19_sections()
    t12_option_a_first_run_from_the_real_book_and_positions()
    t13_v19_off_by_default()
    t14_v19_never_sells_the_owners_hand_shares()
    t15_a_phone_sell_is_not_bought_back()
    t16_refused_or_stale_plan_still_checks_stops()
    t17_v19_orders_only_at_the_evening_run()
    t18_v19_tag_only_when_the_buy_fills()
    t19_stale_stops_use_the_settled_close()
    t20_alerts_once_a_day()
    t21_a_buy_cut_below_its_minimum_is_not_sent()
    t22_shares_the_bot_has_no_fill_for_are_alerted()
    t23_unattributable_holdings_send_nothing()
    t24_preflight_holds_the_handover_when_ib_would_refuse_a_buy()
    t25_a_stock_is_opened_only_on_a_signal_the_bot_saw()
    changed = [p for p, b in _data_files().items() if _BEFORE.get(p) != b]
    assert not changed, "this suite wrote real data files: %s" % changed
    print("no real data/ file was written OK")
    print("ALL V19 MODE TESTS PASS")
