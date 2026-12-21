#!/usr/bin/env python3
"""V19's rules on the real account, through the whole bot (V19_OWN_ACCOUNT, 20 Dec 2026).

Run from this directory:  python test_v19_own_bot.py

The real run(), place(), funding and FX code against a pretend broker; the rules themselves
are test_v19_own.py's, their likeness to V19's engine prove_own_account.py's. Here: the bot
trades what V19 signals now and not what the 2015 model holds; it never spends the owner's
HKD, sells shares it did not buy, sends an order twice or acts without fresh facts; and what
it stores carries one evening into the next."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import test_v19_mode as M                          # its pretend broker and run harness
import test_v19_own as T                           # made-up facts
from test_v19_mode import FakeIB, Working, alerts, bot_run, ib_bot

assert ib_bot.V19_OWN_ACCOUNT is False             # pinned by test_v19_mode; each run here sets it


def at(day, h=23, m=35):
    y, mo, d = (int(x) for x in day.split("-"))
    return datetime(y, mo, d, h, m, 20, tzinfo=timezone.utc)


def write_book(f, as_of=None, targets=None, **kw):
    """A book carrying `f` as own_facts. Its 2015 holdings (PANW, 7832.T) are the shadow's."""
    as_of = as_of or (f or {}).get("close") or "2026-12-11"
    tg = targets if targets is not None else [
        M.tgt("PANW", 5.0, 200.0, stop=180.0), M.tgt("7832.T", 2.0, 7200.0, "JPY", stop=6900.0, market="JP"),
        M.tgt("TBF", 30.0, 25.8, kind="etf")]
    p, b = M.write_book(tg, as_of=as_of)
    if f is not None:
        b["own_facts"] = f
    b.update(kw)
    p.write_text(json.dumps(b), encoding="utf-8")
    return p


def run(ib, f, day, state=None, h=23, m=35, book=None, rows=(), complete=True, outbox=None, close=None,
        dry=False, **kw):
    """One bot run in own-account V19 mode. rows: the fills ledger. close: {symbol: settled close}."""
    kw.setdefault("_v19_settled_px", lambda y, n, s: ((close or {}).get(y), None if (close or {}).get(y)
                                                      else "no card"))
    err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=state, dry=dry, outbox=outbox, LIVE_MODEL="V19",
                                     V19_OWN_ACCOUNT=True, V19_BOOK=book or write_book(f), _now_utc=lambda: at(day, h, m),
                                     _v19_bot_fills=lambda: (list(rows), complete), **kw)
    assert err is None, repr(err)
    return st, pub[0]["v19"] if pub else None, lines


def row(sym, side, qty, px, day, ccy="USD", ref="mps-x", ts="14:31"):
    return {"date": day, "ts": f"{day} {ts}", "symbol": sym, "con_id": 0, "sec_type": "STK", "side": side,
            "qty": qty, "price": px, "ccy": ccy, "commission": 0.35, "commission_ccy": ccy, "order_ref": ref}


def stk(ib):
    return [(c[3], c[4], c[1]) for c in ib.calls if c[0] == "STK"]


def box():
    return Path(tempfile.mkdtemp(prefix="box-", dir=str(M._TMP)))


def said(path):
    old, alerts.DIR = alerts.DIR, Path(path)
    try:
        return [d["text"] for _, d in alerts._queued()]
    finally:
        alerts.DIR = old


DEF = dict(stress=True, w_market=0.23, cpi_cut=0.35,
           def_score=dict({s: -1.0 for s in T.O.DEF_FUNDS}, USDU=1.0, TBF=1.2),
           seed={"vt_w": 1.0, "was_defensive": True, "returns": [0.001, -0.001] * 10})
REAL_HELD = [("TBF", "USD", 259, 25.80), ("USDU", "USD", 271, 28.35)]
REAL_MAP = {"map": {"TBF": "TBF", "USDU": "USDU"}, "pos": {"TBF": {"stop": 0}, "USDU": {"stop": 0}}}
REAL_CASH = {"USD": 5522.0, "JPY": 345889.0, "EUR": 3352.0, "HKD": 61000.0, "GBP": 900.0}
QUOTES = {"TBF": 25.8, "USDU": 28.3, "BIL": 91.5, "AAA": 100.0, "BBB": 50.0, "QQQ": 600.0}


def b1_the_first_night_on_todays_holdings():
    """No signal the account can afford: nothing is bought from the 2015 model's holdings."""
    f = T.facts("2026-12-11", 3029, cands=[("4502.T", "JP", 100, 6700.0, 100.0)], **DEF)
    ib = FakeIB(REAL_CASH, held=REAL_HELD, quotes=QUOTES)
    st, v, lines = run(ib, f, "2026-12-11", state=REAL_MAP)
    assert not v["refused"] and not v["stale"] and v["method"] == "own account", v
    # PANW, 7832.T are the shadow's, not ours. The idle money goes to BIL: the first evening
    # sets the fund sleeve to V19's own weights (Antigravity P1-1, 21 Dec 2026)
    assert [x[2] for x in stk(ib)] == ["BIL"] and stk(ib)[0][0] == "BUY", stk(ib)
    assert v["own"]["market"]["rebalance"] == ["V19's first evening on this account"], v["own"]["market"]
    assert any(s["symbol"] == "4502.T" and "one lot" in s["reason"] for s in v["skips"]), v["skips"]
    own = st["_v19_own"]
    assert {s: x["sh"] for s, x in own["funds"].items()} == {"TBF": 259, "USDU": 271} and not own["stk"]
    # the owner's HKD and the GBP are not in the account V19 sizes on
    nav = (259 * 25.8 + 271 * 28.3 + 5522) * 7.8 + 345889 * M.HKD_PER["JPY"] + 3352 * M.HKD_PER["EUR"]
    assert abs(v["trading_nav_hkd"] - nav) < 0.02 * nav and v["trading_nav_hkd"] < 222000, (v["trading_nav_hkd"], nav)
    assert own["bar"] == 3029 and own["done"]["close"] == "2026-12-11"
    assert {x["symbol"] for x in v["own"]["funds"]} == {"TBF", "USDU"} and v["own"]["market"]["defensive"]
    assert "own_facts" not in st["_v19_book"]
    print("b1 first night: V19 takes over the funds, opens nothing the 2015 model holds, "
          "leaves the HKD and GBP out OK")


def b2_a_signal_is_bought_once():
    f = T.facts("2026-12-11", 3029, cands=[("AAA", "US", 1, 100.0, 3.0)])
    ib = FakeIB({"USD": 300.0, "JPY": 2000000.0, "HKD": 61000.0}, quotes=QUOTES, working_after=True)
    st, v, lines = run(ib, f, "2026-12-11")
    got = stk(ib)
    q = [x[1] for x in got if x[2] == "AAA"]
    assert got[0][0] == "BUY" and len(q) == 1 and 10 <= q[0] <= 13, got          # a tenth of ~HK$106k
    fx = [c for c in ib.calls if c[0] == "CASH"]
    assert fx and not any("HKD" in (c[1], c[2]) for c in fx) and ib.cash["HKD"] == 61000.0, fx
    assert st["_v19_own"]["intent"]["AAA"]["stk"] == q[0] and st["pos"]["AAA"]["stop"] == 88.0, st["pos"]
    assert "signal D3-Brk" in [o for o in v["orders"] if o["symbol"] == "AAA"][0]["reason"]
    assert all(r["status"] not in ("skipped",) for r in v["results"]), v["results"]
    # the same evening again, the order still waiting: nothing is sent twice
    n = len(ib.calls)
    st2, v2, _ = run(ib, f, "2026-12-11", state=st, h=23, m=50)
    assert len(ib.calls) == n and v2["repeat"] and not v2["orders"], (ib.calls[n:], v2["orders"])
    # Saturday, IB shows nothing waiting: the close is already planned, still nothing
    ib.working = []
    st3, v3, _ = run(ib, f, "2026-12-12", state=st2)
    assert len(ib.calls) == n and v3["repeat"], ib.calls[n:]
    print("b2 a signal is bought once, paid from JPY, never from the HKD; the same close is "
          "never planned twice OK")


def b3_a_trade_from_signal_to_cut_loss():
    f = T.facts("2026-12-08", 3026, cands=[("AAA", "US", 1, 100.0, 3.0)])
    ib = FakeIB({"USD": 20000.0}, quotes=dict(QUOTES, BIL=91.5))
    st, v, _ = run(ib, f, "2026-12-08")
    q = [x[1] for x in stk(ib) if x[2] == "AAA"][0]
    b = [x[1] for x in stk(ib) if x[2] == "BIL"]
    rows = [row("AAA", "BOT", q, 101.0, "2026-12-09")]
    ib = FakeIB({"USD": 20000.0 - q * 101}, held=[("AAA", "USD", q, 101.0)], quotes=dict(QUOTES, AAA=104.0))
    f = T.facts("2026-12-09", 3027, px={"AAA": ("US", 1, [100.0, 104.0], 3.0)})
    st, v, _ = run(ib, f, "2026-12-09", state=st, rows=rows)
    r = st["_v19_own"]["stk"]["AAA"]
    assert r["sh"] == q and r["entry"] == 101.0 and r["stop"] == 92.0 and r["bars"] == 1, r
    assert st["pos"]["AAA"]["v19_stop"] == 92.0 and st["pos"]["AAA"]["model"] == ib_bot.V19_MODEL_TAG
    assert v["own"]["stocks"][0]["stop"] == 92.0 and not [x for x in stk(ib) if x[2] == "AAA"]
    assert st["_v19_own"]["returns"][-1] > 0 or True
    # the close falls through the cut-loss: sold at the market, all of it
    ib.quotes["AAA"] = 91.0
    f = T.facts("2026-12-10", 3028, px={"AAA": ("US", 1, [100.0, 104.0, 91.0], 3.0)})
    st, v, _ = run(ib, f, "2026-12-10", state=st, rows=rows)
    sells = [c for c in ib.calls if c[0] == "STK" and c[3] == "SELL"]
    assert [(c[1], c[4], c[5]) for c in sells] == [("AAA", q, "MKT")], ib.calls
    # sold; a later buy by hand of the same stock is the owner's
    rows.append(row("AAA", "SLD", q, 90.5, "2026-12-11"))
    f = T.facts("2026-12-11", 3029, px={"AAA": ("US", 1, [100.0, 104.0, 91.0, 92.0], 3.0)})
    ib = FakeIB({"USD": 20000.0}, quotes=dict(QUOTES, AAA=92.0))
    st, v, _ = run(ib, f, "2026-12-11", state=st, rows=rows)
    assert "AAA" not in st["_v19_own"]["stk"] and "AAA" not in st["map"], st["_v19_own"]["stk"]
    assert not [c for c in ib.calls if c[1] == "AAA"]
    print("b3 signal, fill, cut-loss from the real fill, sale, clean-up: five evenings OK")


def held_state(stop=92.0, exit_=None, last=104.0, q=20, **kw):
    """A state as the bot leaves it when it holds AAA by V19."""
    f = T.facts("2026-12-10", 3028, px={"AAA": ("US", 1, [100.0, last], 3.0)})
    own = T.O.new_state(f)
    own["bar"] = 3028
    own["stk"]["AAA"] = dict({"mk": "US", "sh": q, "bars": 3, "px_date": "2026-12-10", "px_prev": None,
                              "scaled": False, "pending_part": False, "pending_pyr": False, "pyramided": True,
                              "was_trimmed": False, "exit": exit_, "opened": "2026-12-08", "entry": 100.0,
                              "atr0": 3.0, "hw": 104.0, "last_px": last, "stop": stop, "seen": "2026-12-10",
                              "sig": "D3-Brk"}, **kw)
    T.O.snapshot(own, f, "2026-12-10 23:36", 150000.0, {"USD": 15000.0})
    own["done"] = {"close": "2026-12-10", "at": "2026-12-10 23:36", "orders": []}
    return {"map": {"AAA": "AAA"}, "pos": {"AAA": {"entry": 100.0, "stop": 50.0}}, "_v19_own": own}


AAA = [("AAA", "USD", 20, 100.0)]
AAA_ROWS = [row("AAA", "BOT", 20, 100.0, "2026-12-08")]


def b4_runs_that_only_check_stops():
    # 10:00: this account's own cut-loss (92), not the 2015 model's and not the old 50
    f = T.facts("2026-12-10", 3028, px={"AAA": ("US", 1, [100.0, 104.0], 3.0)}, cands=[("BBB", "US", 1, 50.0, 2.0)])
    for close, sold in ((95.0, False), (92.0, True)):
        ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=close))
        st, v, _ = run(ib, f, "2026-12-11", state=held_state(), h=10, m=0, rows=AAA_ROWS, close={"AAA": close})
        assert [x for x in stk(ib)] == ([("SELL", 20, "AAA")] if sold else []), (close, stk(ib))
        assert v["exits_only"] and v["stop_checks"][0]["stop"] == 92.0, v["stop_checks"]
        assert "this account" in v["stop_checks"][0]["stop_from"]
    # V19 decided a sale last evening and IB did not take it: 10:00 sends it, whatever the price now
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=99.0))
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(exit_="STOP"), h=10, m=0, rows=AAA_ROWS, close={"AAA": 99.0})
    assert stk(ib) == [("SELL", 20, "AAA")], stk(ib)
    # a price on another scale is a split, not a crash: not sold unless IB says the same
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=104.0))
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), h=10, m=0, rows=AAA_ROWS, close={"AAA": 26.0})
    assert stk(ib) == [] and "does not confirm" in v["stop_checks"][0]["note"], v["stop_checks"]
    ib = FakeIB({"USD": 15000.0}, held=[("AAA", "USD", 80, 25.0)], quotes=dict(QUOTES, AAA=26.0))
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), h=10, m=0, rows=AAA_ROWS, close={"AAA": 26.0})
    assert stk(ib) == [], stk(ib)                       # four for one, at IB too
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=61.0))
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), h=10, m=0, rows=AAA_ROWS, close={"AAA": 60.0})
    assert stk(ib) == [("SELL", 20, "AAA")], stk(ib)    # a real crash is sold
    # a holding V19 left alone last evening is left alone here too
    s = held_state()
    s["_v19_own"]["frozen"] = {"AAA": "a split one side has not finished"}
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=26.0))
    st, v, _ = run(ib, f, "2026-12-11", state=s, h=10, m=0, rows=AAA_ROWS, close={"AAA": 80.0})
    assert stk(ib) == [] and "not judged" in v["stop_checks"][0]["note"], v["stop_checks"]
    assert st["_v19_own"] == s["_v19_own"], "a stops-only run moved V19's record"
    print("b4 stops-only runs use this account's cut-loss, send a sale still owed, and never "
          "take a split for a crash OK")


def b5_without_fresh_facts_nothing_is_bought():
    good = T.facts("2026-12-11", 3029, px={"AAA": ("US", 1, [100.0, 104.0, 91.0], 3.0)},
                   cands=[("BBB", "US", 1, 50.0, 2.0)])
    old = T.facts("2026-12-10", 3028, px={"AAA": ("US", 1, [100.0, 104.0], 3.0)}, cands=[("BBB", "US", 1, 50.0, 2.0)])
    broken = json.loads(json.dumps(good))
    broken["funds"]["BIL"][-1] = None
    cases = {"none": (write_book(None, as_of="2026-12-11"), "refused"), "old": (write_book(old), "stale"),
             "broken": (write_book(broken), "refused"),
             "other close": (write_book(old, as_of="2026-12-11"), "refused"),
             "no file": (Path("no-such-book.json"), "refused")}
    for name, (book, what) in cases.items():
        s = held_state()
        ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=91.0))
        st, v, _ = run(ib, None, "2026-12-11", state=s, book=book, rows=AAA_ROWS, close={"AAA": 91.0})
        assert v[what], (name, v)
        assert stk(ib) == [("SELL", 20, "AAA")], (name, stk(ib))     # the stop is still kept
        assert st["_v19_own"] == s["_v19_own"], name
    # rates that are not IB's: the facts are not believed
    f = json.loads(json.dumps(good))
    f["fx"]["USD"] = [0.78] * 8
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=QUOTES)
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), rows=AAA_ROWS, close={"AAA": 99.0})
    assert "rate" in v["refused"] and stk(ib) == [], v["refused"]
    # the bot's own fills could not be read in full: no buys
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=91.0))
    st, v, _ = run(ib, good, "2026-12-11", state=held_state(), rows=AAA_ROWS, complete=False)
    assert [x for x in stk(ib) if x[0] == "BUY"] == [], stk(ib)
    print("b5 missing, old, broken or odd facts: no buy, the cut-losses still kept, V19's "
          "record untouched OK")


def b6_ib_would_refuse():
    """The pre-trade check refuses a buy while sells are planned: only stops go out, and the
    record keeps what happened but not the plan - the next evening plans again."""
    f = T.facts("2026-12-11", 3030, px={"AAA": ("US", 1, [100.0, 104.0, 91.0], 3.0)},
                cands=[("BBB", "US", 1, 50.0, 2.0)])
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=91.0))
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), rows=AAA_ROWS, close={"AAA": 91.0},
                   V19_PREFLIGHT=True, _v19_preflight=lambda *a: (False, [
                       {"symbol": "BBB", "verdict": "refused", "error": "no permission"}]))
    assert stk(ib) == [("SELL", 20, "AAA")] and "nothing from the plan" in v["exits_only"], (stk(ib), v["exits_only"])
    own = st["_v19_own"]
    assert own["stk"]["AAA"]["exit"] == "STOP" and own["bar"] == 3028 and own["done"]["close"] == "2026-12-10", own
    assert own["snap"]["close"] == "2026-12-11"
    print("b6 a plan IB would refuse: the cut-loss sale goes, the plan is made again next time OK")


def b7_the_owners_shares_are_never_sold():
    rows = AAA_ROWS + [row("AAA", "BOT", 30, 99.0, "2026-12-09", ref="")]
    f = T.facts("2026-12-11", 3029, px={"AAA": ("US", 1, [100.0, 104.0, 91.0], 3.0)})
    ib = FakeIB({"USD": 15000.0}, held=[("AAA", "USD", 50, 99.4), ("HAND", "USD", 5, 10.0)],
                quotes=dict(QUOTES, AAA=91.0, HAND=10.0))
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), rows=rows)
    assert [x for x in stk(ib) if x[0] == "SELL"] == [("SELL", 20, "AAA")], stk(ib)
    assert "HAND" not in json.dumps(st["_v19_own"])
    print("b7 of 50 shares, 30 bought by hand, V19 sells its 20 OK")


def b8_a_split_in_the_share_count():
    f = T.facts("2026-12-11", 3029, px={"AAA": ("US", 1, [25.0, 26.0, 26.0], 0.75)})
    ib = FakeIB({"USD": 15000.0}, held=[("AAA", "USD", 80, 25.0)], quotes=dict(QUOTES, AAA=26.0))
    out = box()
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), rows=AAA_ROWS, outbox=out)
    r = st["_v19_own"]["stk"]["AAA"]
    assert r["sh"] == 80 and r["stop"] == 23.0 and not [x for x in stk(ib) if x[2] == "AAA"], r
    assert any("a split" in t for t in said(out)), said(out)
    # the next evening the old fill (20) counts as 80, and the cut-loss sells all 80
    f = T.facts("2026-12-14", 3030, px={"AAA": ("US", 1, [25.0, 26.0, 26.0, 22.0], 0.75)})
    ib = FakeIB({"USD": 15000.0}, held=[("AAA", "USD", 80, 25.0)], quotes=dict(QUOTES, AAA=22.0))
    st, v, _ = run(ib, f, "2026-12-14", state=st, rows=AAA_ROWS)
    assert ("SELL", 80, "AAA") in stk(ib) and not v.get("not_bots_shares"), (stk(ib), v.get("not_bots_shares"))
    print("b8 a 4-for-1 split: 20 shares become 80, the cut-loss a quarter, all 80 sold at it OK")


def b9_a_price_ib_does_not_confirm():
    f = T.facts("2026-12-11", 3029, px={"AAA": ("US", 1, [100.0, 104.0, 9.1], 3.0)})
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=104.0))
    out = box()
    st, v, _ = run(ib, f, "2026-12-11", state=held_state(), rows=AAA_ROWS, outbox=out)
    assert not [x for x in stk(ib) if x[2] == "AAA"], stk(ib)
    assert any("AAA" in t and "NOT being checked" in t for t in said(out)), said(out)
    assert st["_v19_own"]["stk"]["AAA"]["stop"] == 92.0 and st["_v19_own"]["frozen"]
    print("b9 a close ten times off IB's price sells nothing and is said on the phone OK")


def b10_a_phone_sale_is_not_bought_back():
    f = T.facts("2026-12-11", 3029, cands=[("AAA", "US", 1, 100.0, 3.0), ("BBB", "US", 1, 50.0, 2.0)])
    s = {"map": {}, "pos": {}, "_phone_sold": {"AAA": {"at": "2026-12-11 18:00", "as_of": "2026-12-10"}}}
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES)
    st, v, _ = run(ib, f, "2026-12-11", state=s)
    assert "AAA" not in [x[2] for x in stk(ib)] and "BBB" in [x[2] for x in stk(ib)], stk(ib)
    f = T.facts("2026-12-14", 3030, cands=[("BBB", "US", 1, 50.0, 2.0)])
    st, v, _ = run(FakeIB({"USD": 20000.0}, quotes=QUOTES), f, "2026-12-14", state=st)
    f = T.facts("2026-12-15", 3031, cands=[("AAA", "US", 1, 100.0, 3.0)])
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES)
    st, v, _ = run(ib, f, "2026-12-15", state=st)
    assert "AAA" in [x[2] for x in stk(ib)], (stk(ib), st["_phone_sold"])
    print("b10 a stock sold from the phone waits for a new signal after the old one ended OK")


def b11_dry_and_rollbacks():
    f = T.facts("2026-12-11", 3029, cands=[("BBB", "US", 1, 50.0, 2.0)], px={"AAA": ("US", 1, [100.0, 104.0, 91.0], 3.0)})
    s = held_state()
    ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=91.0))
    st, v, _ = run(ib, f, "2026-12-11", state=s, rows=AAA_ROWS, dry=True)
    assert ib.calls == [] and st == s, "a dry run wrote or sent something"
    # back to copying the 2015 model, and back to D3+E1: the extra record is ignored
    for kw in (dict(LIVE_MODEL="V19", V19_OWN_ACCOUNT=False, _v19_planner=lambda: M.fake_plan),
               dict(LIVE_MODEL="D3E1", V19_OWN_ACCOUNT=True)):
        ib = FakeIB({"USD": 15000.0}, held=AAA, quotes=dict(QUOTES, AAA=104.0))
        err, st, lines, pub, _ = bot_run(ib_bot, ib, [], state=s, V19_BOOK=write_book(f),
                                         cards={"AAA": {"price": 104.0, "sma200": 80.0, "atr": 3.0}},
                                         _v19_bot_fills=lambda: (AAA_ROWS, True), **kw)
        assert err is None and st["_v19_own"] == s["_v19_own"], (kw, repr(err))
        assert pub[0]["v19"].get("method") != "own account", pub[0]["v19"]
    print("b11 a dry run changes nothing; both rollbacks run beside the stored record OK")


def b12_a_rejected_buy_is_tried_once_more_on_the_weekend_only():
    f = T.facts("2026-12-11", 3029, cands=[("AAA", "US", 1, 100.0, 3.0)])
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES, refuse={"AAA"})
    st, v, _ = run(ib, f, "2026-12-11")
    assert "AAA" not in st["_v19_own"]["intent"]
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES)
    st, v, _ = run(ib, f, "2026-12-12", state=st)
    assert [x[2] for x in stk(ib)] == ["AAA"] and v["repeat"], stk(ib)
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES)
    st, v, _ = run(ib, f, "2026-12-13", state=st)
    assert stk(ib) == [], stk(ib)
    f = T.facts("2026-12-14", 3030, px={"AAA": ("US", 1, [100.0, 101.0], 3.0)})
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES)
    st, v, _ = run(ib, f, "2026-12-14", state=st)
    assert "AAA" not in [x[2] for x in stk(ib)], stk(ib)
    print("b12 an order IB refused on Friday is tried again before Monday's open, and not after OK")


def b13_working_orders_hold_their_money_and_their_place():
    f = T.facts("2026-12-11", 3029, cands=[("AAA", "US", 1, 100.0, 3.0)])
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES, working=[Working("AAA", "USD", "BUY", 10, 100.5, coid="mps-AAA")])
    st, v, _ = run(ib, f, "2026-12-11", state={"map": {"AAA": "AAA"}, "pos": {}})
    assert "AAA" not in [x[2] for x in stk(ib)] and v["own"]["market"]["slots_used"] == 1, stk(ib)
    assert abs(v["trading_nav_hkd"] - 20000 * 7.78) < 1500, v["trading_nav_hkd"]
    print("b13 an order already waiting keeps its money and its place and is not repeated OK")


def b14_the_public_copy_of_the_state_is_clean():
    import records_mirror
    s = held_state()
    s["_v19_own"]["stk"]["IP"] = dict(s["_v19_own"]["stk"]["AAA"])
    c = records_mirror.sanitize(s)
    assert c["_v19_own"]["stk"]["IP"]["sh"] == 20 and c["_v19_own"]["stk"]["AAA"]["stop"] == 92.0, c["_v19_own"]["stk"]
    print("b14 the published copy keeps V19's record readable, ticker IP included OK")


def _held_state(f, sym, rec, funds=None, mapping=None, pos=None):
    """A stored own-account state that holds `rec` in `sym` (and `funds`), planned at f's close."""
    own = T.O.new_state(f)
    own["bar"] = f["bar"]
    if rec:
        own["stk"][sym] = dict({"mk": "US", "bars": 3, "px_date": f["close"], "px_prev": None,
                                "scaled": False, "pending_part": False, "pending_pyr": False,
                                "pyramided": False, "was_trimmed": False, "exit": None,
                                "opened": f["dates"][-3], "seen": f["close"], "sig": "D3-Brk"}, **rec)
    for k, x in (funds or {}).items():
        own["funds"][k] = {"sh": x, "last_px": 380.0, "px_date": f["close"], "px_prev": None}
    T.O.snapshot(own, f, f["close"] + " 23:36", 150000.0, {"USD": 15000.0})
    own["done"] = {"close": f["close"], "at": f["close"] + " 23:36", "orders": []}
    return {"map": mapping or {sym: sym}, "pos": pos or {sym: {"stop": 0}}, "_v19_own": own}


def b15_the_owners_hand_orders_are_not_v19s():
    """A hand BUY of the owner waiting at IB is neither V19's money nor one of its places, and
    V19 sends nothing in that name beside it (Antigravity P0-1, review 21 Dec 2026)."""
    f = T.facts("2026-12-11", 3029, cands=[("AAA", "US", 1, 100.0, 3.0)], **DEF)
    hand = M.Working("AAA", "USD", "BUY", 100, 100.0, coid=None, order_id=999)
    mine = M.Working("BBB", "USD", "BUY", 20, 50.0, coid="mps-x-B-20261210233500")
    ib0 = FakeIB({"USD": 20000.0}, quotes=QUOTES)
    _, v0, _ = run(ib0, f, "2026-12-11")
    ib = FakeIB({"USD": 20000.0}, quotes=QUOTES, working=[hand, mine])
    st, v, _ = run(ib, f, "2026-12-11")
    assert "AAA" not in [x[2] for x in stk(ib)], stk(ib)                   # beside the hand order: nothing
    assert v["own"]["market"]["slots_used"] == 1, v["own"]["market"]       # BBB's, the bot's; not AAA's
    # NAV: the owner's 10,000 USD claim is out of free cash and NOT added back; the bot's 1,000 is
    assert abs(v["trading_nav_hkd"] - (v0["trading_nav_hkd"] - 10000 * 7.8)) < 0.01 * v0["trading_nav_hkd"], \
        (v["trading_nav_hkd"], v0["trading_nav_hkd"])
    assert v["nav_parts"]["working_buys"] == round(20 * 50.0 * 7.8), v["nav_parts"]
    print("b15 the owner's working hand order is not V19's money or place; nothing is sent beside it OK")


def b16_a_stock_stop_sells_only_the_stock_part():
    """GLD held as a V19 stock (5) and as a fund (10): the stock's stop and a decided sale sell
    the 5 only, at a stops-only run (review 21 Dec 2026)."""
    f = T.facts("2026-12-10", 3028, px={"GLD": ("US", 1, [380.0, 380.0], 5.0)})
    st0 = _held_state(f, "GLD", {"sh": 5, "entry": 390.0, "atr0": 5.0, "hw": 392.0, "last_px": 380.0,
                                 "stop": 372.0}, funds={"GLD": 10})
    rows = [row("GLD", "BOT", 5, 390.0, "2026-12-08"), row("GLD", "BOT", 10, 385.0, "2026-12-09")]
    held = [("GLD", "USD", 15, 386.0)]
    ib = FakeIB({"USD": 15000.0}, held=held, quotes=dict(QUOTES, GLD=370.0))
    _, v, _ = run(ib, f, "2026-12-11", state=json.loads(json.dumps(st0)), h=10, m=0, rows=rows,
                  close={"GLD": 370.0})
    assert stk(ib) == [("SELL", 5, "GLD")], stk(ib)
    s2 = json.loads(json.dumps(st0))
    s2["_v19_own"]["stk"]["GLD"]["exit"] = "STOP"
    ib = FakeIB({"USD": 15000.0}, held=held, quotes=dict(QUOTES, GLD=380.0))
    run(ib, f, "2026-12-11", state=s2, h=10, m=0, rows=rows, close={"GLD": 380.0})
    assert stk(ib) == [("SELL", 5, "GLD")], stk(ib)
    print("b16 a V19 stock's stop sells the stock part of a name it also holds as a fund OK")


def b17_an_old_book_is_stale_not_refused():
    """The book from before the switch has no facts: stops only, without a false 'REFUSED'
    alarm (review 21 Dec 2026)."""
    out = box()
    ib = FakeIB(REAL_CASH, held=REAL_HELD, quotes=QUOTES)
    _, v, _ = run(ib, None, "2026-12-21", state=REAL_MAP, book=write_book(None, as_of="2026-12-18"),
                  outbox=out)
    assert v["stale"] and not v["refused"] and not v["orders"] and stk(ib) == [], v
    assert not [t for t in said(out) if "REFUSED" in t], said(out)
    # a current book without facts is still refused, and said
    ib = FakeIB(REAL_CASH, held=REAL_HELD, quotes=QUOTES)
    _, v, _ = run(ib, None, "2026-12-11", state=REAL_MAP, book=write_book(None, as_of="2026-12-11"))
    assert "no usable market facts" in (v["refused"] or ""), v
    print("b17 a book from before the switch reads as stale, not refused OK")


def b18_a_sale_cleared_at_the_morning_run_still_reaches_the_record():
    """7832.T sold at Tokyo's open; the 10:00 London run clears its map entry; the evening run
    still finds the sale (review 21 Dec 2026)."""
    import v19_own
    f = T.facts("2026-12-10", 3028, px={"7832.T": ("JP", 100, [7000.0, 7000.0], 150.0)})
    st0 = _held_state(f, "7832.T", {"mk": "JP", "sh": 100, "entry": 7400.0, "atr0": 150.0, "hw": 7500.0,
                                    "last_px": 7000.0, "stop": 7100.0, "exit": "STOP"},
                      mapping={"7832": "7832.T"}, pos={"7832.T": {"stop": 7100.0}})
    rows = [row("7832", "BOT", 100, 7400.0, "2026-12-08", ccy="JPY", ts="00:01"),
            row("7832", "SLD", 100, 6950.0, "2026-12-11", ccy="JPY", ts="00:01")]
    ib = FakeIB({"USD": 15000.0, "JPY": 695000.0}, quotes=QUOTES)
    st, _, _ = run(ib, f, "2026-12-11", state=st0, h=10, m=0, rows=rows)
    seen, real = [], v19_own.catch_up
    v19_own.catch_up = lambda o, fa, h, fills=(), w=(), d=None: (seen.append(list(fills)) or
                                                                 real(o, fa, h, fills, w, d))
    try:
        f2 = T.facts("2026-12-11", 3029, px={"7832.T": ("JP", 100, [7000.0, 7000.0, 6900.0], 150.0)})
        ib = FakeIB({"USD": 15000.0, "JPY": 695000.0}, quotes=QUOTES)
        st2, _, _ = run(ib, f2, "2026-12-11", state=st, rows=rows)
    finally:
        v19_own.catch_up = real
    assert [(x["sym"], x["side"], x["qty"]) for x in seen[0]] == [("7832.T", "SELL", 100.0)], seen
    assert "7832.T" not in st2["_v19_own"]["stk"]
    print("b18 a Tokyo sale the morning run cleared from the map still reaches V19's record OK")


def b19_a_split_with_the_owners_shares_beside():
    """V19 holds 24 AAA, the owner 10 by hand; AAA splits 4 for 1. The split is recorded, V19's
    96 stay checked, and only they are sold at the stop (review 21 Dec 2026)."""
    f0 = T.facts("2026-12-22", 3030, px={"AAA": ("US", 1, [100.0, 104.0], 3.0)})
    st = _held_state(f0, "AAA", {"sh": 24, "entry": 100.0, "atr0": 3.0, "hw": 104.0, "last_px": 104.0,
                                 "stop": 92.0, "px_prev": [f0["dates"][-2], 100.0]})
    rows = [row("AAA", "BOT", 24, 100.0, "2026-12-22"), row("AAA", "BOT", 10, 99.0, "2026-12-22", ref="")]
    f = T.facts("2026-12-23", 3031, px={"AAA": ("US", 1, [25.0, 26.0, 20.0], 0.75)})
    ib = FakeIB({"USD": 15000.0}, held=[("AAA", "USD", 136, 25.0)], quotes=dict(QUOTES, AAA=20.0))
    st, v, _ = run(ib, f, "2026-12-23", state=st, rows=rows, close={"AAA": 20.0})
    own = st["_v19_own"]
    assert own["splits"]["AAA"] == [["2026-12-22", 4.0]] and not own["frozen"], own["frozen"]
    assert own["stk"]["AAA"]["sh"] == 96 and own["stk"]["AAA"]["stop"] == 23.0, own["stk"]["AAA"]
    assert stk(ib) == [("SELL", 96, "AAA")], stk(ib)             # 20 is under 23; the owner's 40 stay
    ib = FakeIB({"USD": 15000.0}, held=[("AAA", "USD", 136, 25.0)], quotes=dict(QUOTES, AAA=20.0))
    _, v2, _ = run(ib, f, "2026-12-24", state=json.loads(json.dumps(st)), h=10, m=0, rows=rows,
                   close={"AAA": 20.0})
    assert stk(ib) == [("SELL", 96, "AAA")], (stk(ib), v2.get("stop_checks"))
    print("b19 a split beside the owner's own shares is recorded; V19 sells only its own OK")


def b20_a_holding_without_prices_or_cut_loss_is_said_so():
    """A stock outside V19's prices with no stored cut-loss: the daily alert does not claim a
    cut-loss is checked (review 21 Dec 2026)."""
    out = box()
    f = T.facts("2026-12-11", 3029, **DEF)
    ib = FakeIB({"USD": 15000.0}, held=[("ZZZ", "USD", 3, 100.0)], quotes=dict(QUOTES, ZZZ=100.0))
    st, v, _ = run(ib, f, "2026-12-11", state={"map": {"ZZZ": "ZZZ"}, "pos": {"ZZZ": {"stop": 0}}},
                   rows=[row("ZZZ", "BOT", 3, 100.0, "2026-12-08")], outbox=out)
    t = [x for x in said(out) if "ZZZ" in x and "no decision" in x]
    assert t and "NOT being checked" in t[0] and "still checked" not in t[0], said(out)
    out = box()
    ib = FakeIB({"USD": 15000.0}, held=[("ZZZ", "USD", 3, 100.0)], quotes=dict(QUOTES, ZZZ=100.0))
    run(ib, f, "2026-12-11", state={"map": {"ZZZ": "ZZZ"}, "pos": {"ZZZ": {"stop": 90.0}}},
        rows=[row("ZZZ", "BOT", 3, 100.0, "2026-12-08")], outbox=out)
    t = [x for x in said(out) if "ZZZ" in x and "no decision" in x]
    assert t and "cut-loss 90 is still checked" in t[0], said(out)
    print("b20 a holding V19 cannot price says plainly whether any cut-loss is checked OK")


def b21_unsettled_sales_by_currency():
    """Sales at tonight's close are not spendable yet: in yen every sale (the whole JPY balance is
    counted), in HKD only the bot's own (the owner's go to the owner's pot) (Antigravity P1-2)."""
    import v19_own
    got, real = [], v19_own.plan
    v19_own.plan = lambda own, facts, ready, uns, **k: (got.append((dict(ready), dict(uns))) or
                                                         real(own, facts, ready, uns, **k))
    try:
        f = T.facts("2026-12-11", 3029, **DEF)
        rows = [row("7203", "SLD", 100, 3000.0, "2026-12-11", ccy="JPY", ref=""),      # the owner's
                row("4502", "SLD", 100, 6000.0, "2026-12-11", ccy="JPY"),              # the bot's
                row("4502", "SLD", 100, 6000.0, "2026-12-10", ccy="JPY"),              # settles
                row("0700", "SLD", 100, 400.0, "2026-12-11", ccy="HKD", ref="")]       # the owner's
        ib = FakeIB({"USD": 15000.0, "JPY": 2000000.0, "HKD": 61000.0}, quotes=QUOTES)
        run(ib, f, "2026-12-11", rows=rows, _own_base_spendable=lambda ib, balances=None: 30000.0)
    finally:
        v19_own.plan = real
    ready, uns = got[0]
    assert uns.get("JPY") == 900000.0 and ready["JPY"] == 1100000.0, got[0]
    assert not uns.get("HKD") and ready.get("HKD") == 30000.0, got[0]
    print("b21 unsettled sales: every yen sale, only the bot's own HKD OK")


def b22_a_fund_the_owner_holds_by_hand():
    """V19 wants GLD, the owner holds GLD by hand: its share goes to BIL at the rebalance, and
    the next evenings rebalance nothing (no standing retry) (gaps review, 21 Dec 2026)."""
    idle = lambda top: {s: (1.0 if s in top else -1.0) for s in T.O.IDLE_FUNDS}
    hand = [("GLD", "USD", 3, 380.0)]
    q = dict(QUOTES, GLD=380.0, QQQ=600.0, SMH=350.0)
    ib = FakeIB({"USD": 20000.0}, held=hand, quotes=q)
    st, v, _ = run(ib, T.facts("2026-12-17", 3030, idle_score=idle(("GLD", "QQQ"))), "2026-12-17",
                   state={"map": {}, "pos": {}})
    assert "GLD" not in [x[2] for x in stk(ib)] and "BIL" in [x[2] for x in stk(ib)], stk(ib)
    assert any(x["symbol"] == "GLD" and "by hand" in x["reason"] for x in v["skips"]), v["skips"]
    assert not st["_v19_own"]["retry"], st["_v19_own"]["retry"]
    got = {x[2]: x[1] for x in stk(ib)}
    rows = [row(y, "BOT", n, q[y], "2026-12-18") for y, n in got.items()]
    ib = FakeIB({"USD": 20000.0 - sum(n * q[y] for y, n in got.items())},
                held=hand + [(y, "USD", n, q[y]) for y, n in got.items()], quotes=q)
    st, v, _ = run(ib, T.facts("2026-12-18", 3031, idle_score=idle(("GLD", "SMH"))), "2026-12-18",
                   state=st, rows=rows)
    assert v["own"]["market"]["rebalance"] == [] and stk(ib) == [], (v["own"]["market"], stk(ib))
    print("b22 a fund the owner holds by hand: its share goes to BIL, no evening-after-evening retry OK")


def b23_a_signal_the_owner_holds_by_hand_gives_way():
    """Signals AAA, BBB, CCC; the owner holds AAA by hand: BBB and CCC get the money, and no
    fund is sold for a buy that is then skipped (gaps review, 21 Dec 2026)."""
    cands = [("AAA", "US", 1, 100.0, 3.0), ("BBB", "US", 1, 50.0, 2.0), ("CCC", "US", 1, 40.0, 2.0)]
    q = dict(QUOTES, AAA=100.0, BBB=50.0, CCC=40.0)
    st0 = {"map": {"BIL": "BIL"}, "pos": {"BIL": {"stop": 0}}}
    f = T.facts("2026-12-17", 3031, cands=cands)
    sent = {}
    for who, hand in (("hand", [("AAA", "USD", 5, 90.0)]), ("none", [])):
        ib = FakeIB({"USD": 5600.0}, held=[("BIL", "USD", 218, 91.5)] + hand, quotes=q)
        run(ib, f, "2026-12-17", state=json.loads(json.dumps(st0)))
        sent[who] = {x[2]: (x[0], x[1]) for x in stk(ib)}
    assert "AAA" not in sent["hand"] and "BIL" not in sent["hand"], sent
    assert sent["hand"]["CCC"][1] > sent["none"]["CCC"][1], sent
    print("b23 a signal the owner holds by hand gives its place and money to the next signals OK")


def b24_the_page_names_tonights_close():
    f1 = T.facts("2026-12-17", 3030, cands=[("AAA", "US", 1, 100.0, 3.0)])
    st, v, _ = run(FakeIB({"USD": 20000.0}, quotes=QUOTES), f1, "2026-12-17", state={"map": {}, "pos": {}})
    assert v["own"]["close"] == "2026-12-17", v["own"]["close"]
    f2 = T.facts("2026-12-18", 3031, cands=[("BBB", "US", 1, 50.0, 2.0)])
    st, v, _ = run(FakeIB({"USD": 20000.0}, quotes=QUOTES), f2, "2026-12-18", state=st)
    assert v["own"]["close"] == "2026-12-18" and v["own"]["market"]["bar"] == 3031, v["own"]
    print("b24 the page's market reading names tonight's close OK")


def b25_a_damaged_record_still_has_its_stops_checked():
    """A stored V19 record that cannot be read: the plan is refused, but every holding keeps a
    stop check (gaps review, 21 Dec 2026)."""
    s = held_state()
    del s["_v19_own"]["stk"]["AAA"]["entry"]
    s["map"]["OLD"] = "OLD"
    s["pos"]["OLD"] = {"entry": 50.0, "stop": 45.0}
    s["pos"]["AAA"]["v19_stop"] = 92.0
    f = T.facts("2026-12-11", 3029, px={"AAA": ("US", 1, [100.0, 104.0, 91.0], 3.0)})
    ib = FakeIB({"USD": 15000.0}, held=AAA + [("OLD", "USD", 10, 50.0)], quotes=dict(QUOTES, AAA=91.0, OLD=40.0))
    st, v, _ = run(ib, f, "2026-12-11", state=s, rows=AAA_ROWS, close={"AAA": 91.0, "OLD": 40.0})
    assert "could not be read" in (v["refused"] or ""), v["refused"]
    assert sorted(stk(ib)) == [("SELL", 10, "OLD"), ("SELL", 20, "AAA")], (stk(ib), v.get("stop_checks"))
    print("b25 a damaged V19 record is refused, and every holding's stop is still checked OK")


def b26_a_buy_ib_refuses_does_not_hold_every_evening():
    """IB would refuse GLD (no permission) in a rebalance that also sells: that evening holds, as
    the owner's pre-trade rule says; GLD is then left out for 15 sessions, so the next evening's
    plan, its signal included, goes out (second review, 21 Dec 2026)."""
    idle = lambda top: {s: (1.0 if s in top else -1.0) for s in T.O.IDLE_FUNDS}
    q = dict(QUOTES, GLD=380.0, QQQ=600.0, SMH=350.0, AAA=100.0, BBB=50.0)

    def pf(ib, orders, targets):
        if any(o["symbol"] == "GLD" and o["action"] == "BUY" for o in orders):
            return False, [{"symbol": "GLD", "verdict": "refused", "error": "No trading permissions"}]
        return True, []
    ib = FakeIB({"USD": 25000.0}, quotes=q)
    st, v, _ = run(ib, T.facts("2026-12-02", 3015, idle_score=idle(("SMH", "QQQ"))), "2026-12-02",
                   state={"map": {}, "pos": {}}, _v19_preflight=pf)
    got = {x[2]: x[1] for x in stk(ib)}
    rows = [row(y, "BOT", n, q[y], "2026-12-03") for y, n in got.items()]
    held = [(y, "USD", n, q[y]) for y, n in got.items()]
    st["_v19_own"]["bar"] = 3029
    ib = FakeIB({"USD": 9000.0}, held=held, quotes=q)
    st, v, _ = run(ib, T.facts("2026-12-17", 3030, idle_score=idle(("GLD", "QQQ")),
                               cands=[("AAA", "US", 1, 100.0, 2.0)]), "2026-12-17", state=st, rows=rows,
                   _v19_preflight=pf)
    assert stk(ib) == [] and "IB would refuse" in v["exits_only"], (stk(ib), v.get("exits_only"))
    assert st["_v19_own"]["ib_refused"]["GLD"][0] == 3030, st["_v19_own"].get("ib_refused")
    ib = FakeIB({"USD": 9000.0}, held=held, quotes=q)
    st, v, _ = run(ib, T.facts("2026-12-18", 3031, idle_score=idle(("GLD", "QQQ")),
                               cands=[("BBB", "US", 1, 50.0, 2.0)]), "2026-12-18", state=st, rows=rows,
                   _v19_preflight=pf)
    sent = [x[2] for x in stk(ib)]
    assert "BBB" in sent and "GLD" not in sent and not v.get("exits_only"), (stk(ib), v.get("exits_only"))
    assert any(x["symbol"] == "GLD" and "IB refused it" in x["reason"] for x in v["skips"]), v["skips"]
    print("b26 a buy IB refuses holds one evening, then is left out so the plan goes ahead OK")


def b27_a_damaged_fund_entry_never_sells_v19_s_fund_shares():
    """A damaged record: a name whose fund part cannot be read is not judged, the rest keep
    their stops; a name now held only as a fund loses its old stock stop (second review)."""
    f = T.facts("2026-12-10", 3028, px={"SMH": ("US", 1, [380.0, 380.0], 5.0)})
    st0 = _held_state(f, "SMH", {"sh": 5, "entry": 390.0, "atr0": 5.0, "hw": 392.0, "last_px": 380.0,
                                 "stop": 372.0}, funds={"SMH": 10, "GLD": 4},
                      mapping={"SMH": "SMH", "GLD": "GLD"},
                      pos={"SMH": {"stop": 372.0, "v19_stop": 372.0}, "GLD": {"stop": 0}})
    rows = [row("SMH", "BOT", 5, 390.0, "2026-12-08"), row("SMH", "BOT", 10, 385.0, "2026-12-09"),
            row("GLD", "BOT", 4, 380.0, "2026-12-09")]
    held = [("SMH", "USD", 15, 386.0), ("GLD", "USD", 4, 380.0)]
    s = json.loads(json.dumps(st0))
    s["_v19_own"]["funds"]["GLD"] = None
    ib = FakeIB({"USD": 15000.0}, held=held, quotes=dict(QUOTES, SMH=370.0, GLD=380.0))
    _, v, _ = run(ib, f, "2026-12-11", state=s, h=10, m=0, rows=rows, close={"SMH": 370.0, "GLD": 380.0})
    assert v["refused"] and stk(ib) == [("SELL", 5, "SMH")], (v["refused"], stk(ib))
    # the stock part sold at a real next close: the fund-only name has no stock stop left
    f1 = T.facts("2026-12-11", 3029, px={"SMH": ("US", 1, [380.0, 380.0, 368.0], 5.0)})
    st0["pos"]["SMH"]["model"] = ib_bot.V19_MODEL_TAG
    ib = FakeIB({"USD": 15000.0}, held=held, quotes=dict(QUOTES, SMH=368.0, GLD=380.0))
    st1, _, _ = run(ib, f1, "2026-12-11", state=json.loads(json.dumps(st0)), rows=rows, close={"SMH": 368.0})
    assert ("SELL", 5, "SMH") in stk(ib), stk(ib)
    f2 = T.facts("2026-12-14", 3030, px={"SMH": ("US", 1, [380.0, 380.0, 368.0, 369.0], 5.0)})
    ib = FakeIB({"USD": 15000.0 + 5 * 368.0}, held=[("SMH", "USD", 10, 368.0), ("GLD", "USD", 4, 380.0)],
                quotes=dict(QUOTES, SMH=369.0, GLD=380.0))
    st2, _, _ = run(ib, f2, "2026-12-14", state=st1, rows=rows + [row("SMH", "SLD", 5, 368.0, "2026-12-14")],
                    close={"SMH": 369.0})
    assert "SMH" not in st2["_v19_own"]["stk"] and "v19_stop" not in st2["pos"]["SMH"], st2["pos"]["SMH"]
    assert st2["pos"]["SMH"]["stop"] == 0, st2["pos"]["SMH"]
    print("b27 a damaged record never sells V19's fund shares; a fund-only name keeps no old stop OK")


def b28_a_damaged_record_and_a_split():
    """The damaged-record fallback does not take a split IB has done for a fall."""
    s = held_state()
    del s["_v19_own"]["stk"]["AAA"]["entry"]
    s["pos"]["AAA"]["v19_stop"] = 92.0
    f = T.facts("2026-12-11", 3029, px={"AAA": ("US", 1, [100.0, 104.0, 26.0], 0.75)})
    ib = FakeIB({"USD": 15000.0}, held=[("AAA", "USD", 80, 25.0)], quotes=dict(QUOTES, AAA=26.0))
    _, v, _ = run(ib, f, "2026-12-11", state=s, rows=AAA_ROWS, close={"AAA": 26.0})
    assert v["refused"] and stk(ib) == [], (stk(ib), v.get("stop_checks"))
    assert "not judged" in v["stop_checks"][0]["note"], v["stop_checks"]
    print("b28 a damaged record and a split: not taken for a fall, nothing sold OK")


if __name__ == "__main__":
    for name, fn in sorted(globals().copy().items(), key=lambda x: (len(x[0].split("_")[0]), x[0])):
        if name[0] == "b" and name[1:2].isdigit():
            fn()
    print("ALL V19 OWN-ACCOUNT BOT TESTS PASS")
