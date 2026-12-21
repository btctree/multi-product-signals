"""V19's rules run on the REAL account: its own cash, its own holdings (owner, 20 Dec 2026).

Until now the bot copied the holdings of the V19 model that started in 2015. That model is
many times the account, so most copied positions are worth less than one board lot and the
account could not open them; and a holding the model already has is never "new" to the
account. V19 is a set of rules about signals, prices and how much money there is. Here those
rules decide with the account's own money. The 2015 model goes on as a shadow (the book's
holdings, the Model tab, the forward log); nothing is copied from it any more.

Two halves:
  * the nightly build (engine/v19_runtime/own_facts.py) publishes the market's side inside
    data/v19_target_book.json as "own_facts": prices, signals, fund scores, market flags;
  * this module, standard library only (the VM has 946 MB and no pandas), holds the account's
    side in state.json ["_v19_own"] and repeats v19_live_engine.py's steps 1-6 one evening at
    a time. The step numbers below are the engine's. engine/v19_runtime/prove_own_account.py
    runs the two side by side, night by night, over past years.

An evening is:  catch_up(own, facts, held, fills)  - what happened since the last evening:
                  split and dividend re-scaling, fills, then the stop / break-even / time
                  rules on every new close;
                plan(own, facts, cash, ...)         - the orders for the next open;
                the caller sends them and calls  note_sent(own, facts, plan, results).

What the engine cannot have and this must handle: an order that did not fill (a buy is
dropped, as V19 has no second try; an exit stays due until the shares are gone), a missed
evening (every close in the facts' 8-session window is worked through in order), a split, a
second run on the same close (only what was not accepted is sent again), holdings handed to
the bot, shares sold by hand or from the phone.
"""
from __future__ import annotations

import math

FACTS_SCHEMA = "v19_own_facts/1"
STATE_SCHEMA = "v19_own/1"

SLOTS, MAX_STOCK, ETF_CAP, CORE_FLOOR = 10, 0.20, 0.30, 0.25
VT_CALM, VT_STRESS, DEF_VOL_CAP, TRIM_DB = 0.34, 0.18, 0.20, 0.12
MAX_BARS = 180
FUNDS = ("GLD", "SLV", "PDBC", "TLT", "TBF", "USDU", "QQQ", "SMH", "XLK", "BIL", "SHY")
DEF_FUNDS = ("GLD", "SLV", "PDBC", "TLT", "TBF", "USDU")
IDLE_FUNDS = ("QQQ", "SMH", "XLK", "GLD", "SLV", "PDBC", "TLT")
CASH_FUND = "BIL"
NON_CASH_FUNDS = tuple(s for s in FUNDS if s not in ("BIL", "SHY"))
HK_CRYPTO = ("3042.HK", "3046.HK")
CCY = {"US": "USD", "JP": "JPY", "HK": "HKD"}
INTENT_DAYS = 7          # a buy not seen filled after this many days is forgotten
JUMP = 0.10              # a re-scaling of old prices beyond this is a split, not a dividend
BAD_PRICE = 0.25         # tonight's close and IB's own price this far apart: no decision
MAX_RETRY = 2            # evenings in a row the rest of a fund order is tried again


# ---------------------------------------------------------------- costs (the engine's)
def trade_cost(mkt, gross, shares, crypto=False):
    """v14_clean_engine.ibkr_hk_trade_cost_hkd: commission, levies and slippage, in HKD."""
    if gross <= 0:
        return 0.0
    if crypto:
        return max(18.0, gross * 0.0008) + gross * 0.000085 + gross * 0.0020
    if mkt == "US":
        return min(gross * 0.01, max(0.35 * 7.80, shares * 0.0035 * 7.80)) + gross * 0.0005
    if mkt == "JP":
        return max(80.0 * 0.055, gross * 0.0008) + gross * 0.0008
    return max(18.0, gross * 0.0008) + gross * 0.001085 + gross * 0.0010


class Cash(object):
    """Settled cash by currency plus sale money still settling, in the engine's own terms."""

    def __init__(self, settled, unsettled, fx):
        self.fx = dict(fx)                                   # HKD per unit at the open
        self.settled = {"HKD": 0.0, "USD": 0.0, "JPY": 0.0}
        self.settled.update({c: float(v) for c, v in (settled or {}).items()})
        self.unsettled = {c: float(v) for c, v in (unsettled or {}).items()}
        self.sales = []                                      # tonight's: (ccy, amount, bars)
        self.costs = 0.0

    def fx_fee(self, hkd):
        if hkd <= 0.0:
            return 0.0
        return max(2.0 * self.fx["USD"], 0.00002 * hkd) + 0.0002 * hkd

    def power(self, mkt):
        """What can be paid in this market's currency at the open, after conversion fees."""
        tc = CCY[mkt]
        native = self.settled[tc] * self.fx[tc]
        rest = [self.settled[c] * self.fx[c] for c in self.settled if c != tc]
        other = sum(rest)
        if other <= 1.0:
            return native
        n = sum(1 for v in rest if v > 1.0)
        return native + max(0.0, other - n * self.fx_fee(other / max(1, n)))

    def spend(self, need, mkt):
        tc = CCY[mkt]
        r = self.fx[tc]
        native = self.settled[tc] * r
        if native >= need - 1e-6:
            self.settled[tc] = max(0.0, self.settled[tc] - need / r)
            return
        rem = need - native
        self.settled[tc] = 0.0
        for c in list(self.settled):
            if c == tc or rem <= 1e-6:
                continue
            rc = self.fx[c]
            bal = self.settled[c] * rc
            if bal <= 1.0:
                continue
            fee = self.fx_fee(bal)
            net = max(0.0, bal - fee)
            if net <= 0.0:
                continue
            if net <= rem + 1e-6:
                self.settled[c] = 0.0
                self.costs += fee
                rem -= net
            else:
                est = self.fx_fee(rem)
                gross = min(bal, rem + self.fx_fee(rem + est))
                self.settled[c] = max(0.0, self.settled[c] - gross / rc)
                self.costs += max(0.0, gross - rem)
                rem = 0.0
        if rem > 1e-4:
            raise ValueError(f"short of settled cash by HK${rem:.2f}")

    def credit(self, hkd, mkt):
        c = CCY[mkt]
        self.sales.append((c, hkd / self.fx[c], 1 if mkt == "US" else 2))


# ---------------------------------------------------------------- the facts
def facts_problem(f):
    """None when `f` is a usable set of facts, else what is wrong with it."""
    if not isinstance(f, dict):
        return "the book carries no own_facts"
    if f.get("schema") != FACTS_SCHEMA:
        return f"own_facts schema is {f.get('schema')!r}"
    try:
        d = f["dates"]
        if not d or d[-1] != f["close"] or sorted(set(d)) != list(d):
            return "own_facts dates are not in order up to its close"
        for c in ("USD", "JPY"):
            if len(f["fx"][c]) != len(d) or not all(_pos(x) for x in f["fx"][c]):
                return f"own_facts has no usable {c} rate"
        for m, v in f["mt"].items():
            if len(v) != len(d):
                return f"own_facts market types for {m} do not match its dates"
        for s in FUNDS:
            if len(f["funds"][s]) != len(d):
                return f"own_facts prices for {s} do not match its dates"
        if not all(_pos(f["funds"][s][-1]) for s in FUNDS):
            return "own_facts has no last price for a fund"
        for s in DEF_FUNDS:
            if _f(f["def_score"][s]) is None or not _pos(f["def_vol"][s]):
                return f"own_facts has no score for {s}"
        for s in IDLE_FUNDS:
            if _f(f["idle_score"][s]) is None:
                return f"own_facts has no score for {s}"
        if not (isinstance(f["bar"], int) and f["bar"] >= 205):
            return "own_facts has no bar number"
        if not (0.0 < float(f["w_market"]) <= 1.0 and float(f["cpi_cut"]) in (0.0, 0.35)
                and isinstance(f["stress"], bool)):
            return "own_facts market flags are not usable"
        sc = [c["score"] for c in f["cands"]]
        if sc != sorted(sc, reverse=True):
            return "own_facts signals are not best first"
        for c in f["cands"]:
            if not (_pos(c["px"]) and int(c["lot"]) > 0 and c["mk"] in CCY
                    and float(c["sz"]) in (0.5, 1.0) and c["tk"]):
                return f"own_facts signal {c.get('tk')} is not usable"
        for s, p in f["px"].items():
            if len(p["c"]) != len(d) or len(p["a"]) != len(d) or p["mk"] not in CCY:
                return f"own_facts prices for {s} do not match its dates"
        s = f["seed"]
        if not (_pos(s["vt_w"]) and len(s["returns"]) == 20
                and all(_f(x) is not None for x in s["returns"])):
            return "own_facts seed is not usable"
    except Exception as e:
        return f"own_facts unreadable ({type(e).__name__}: {str(e)[:80]})"
    return None


def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


def _pos(v):
    v = _f(v)
    return v is not None and v > 0


def _closes(facts, sym, book):
    """The row of closes for one holding (None where its market did not trade)."""
    if book == "fund":
        return facts["funds"].get(sym)
    p = facts["px"].get(sym)
    return p["c"] if p else None


def last_close(facts, sym, book):
    row = _closes(facts, sym, book)
    return next((float(x) for x in reversed(row or []) if x is not None), None)


def new_state(facts, takeover=False):
    """An account with no V19 history: its sizing memory starts where the model's stands.
    takeover: the account already holds funds bought by another method (the live switch to
    these rules, 21 Dec 2026) - the first evening sets the fund sleeve to V19's own weights
    instead of waiting for the next 15-session rebalance."""
    s = facts["seed"]
    return {"schema": STATE_SCHEMA, "since": facts["close"], "vt_w": float(s["vt_w"]),
            "was_defensive": bool(s["was_defensive"]), "returns": [float(x) for x in s["returns"]],
            "bar": int(facts["bar"]) - 1, "stk": {}, "funds": {}, "intent": {}, "splits": {}, "frozen": {},
            "retry": {}, "retry_n": 0, "first": bool(takeover), "snap": None, "done": None}


def live_stop(rec):
    """The stop in force at the next close: a break-even move due at the open is counted."""
    if rec.get("pending_part") and not rec.get("scaled"):
        return max(rec["stop"], rec["entry"] * 1.005)
    return rec["stop"]


# ---------------------------------------------------------------- since the last evening
def _advance(rec, close, atr, mtype):
    """One more session of one holding: the break-even move at its open, then step 6."""
    if rec["pending_part"] and not rec["scaled"]:
        rec["scaled"], rec["pending_part"] = True, False
        rec["stop"] = max(rec["stop"], rec["entry"] * 1.005)
    rec["last_px"] = close
    rec["bars"] += 1
    if close > rec["hw"]:
        rec["hw"] = close
    if atr is not None and not rec["scaled"] and not rec["pending_part"]:
        if close >= rec["entry"] + 1.5 * rec["atr0"]:
            rec["pending_part"] = True
            if not rec["pyramided"]:
                rec["pending_pyr"] = True
    if atr is not None:
        rec["stop"] = max(rec["stop"], rec["hw"] - (2.0 if mtype in (3, 4) else 4.0) * atr)
    if not rec["exit"]:
        if close <= rec["stop"]:
            rec["exit"] = "STOP"
        elif rec["bars"] >= MAX_BARS:
            rec["exit"] = "MAXHOLD"


def _session(rec, facts, sym):
    """Every close since the record's last one, in order."""
    p = facts["px"].get(sym)
    if not p:
        return
    mts = facts["mt"].get(p["mk"]) or facts["mt"].get("US") or [1] * len(facts["dates"])
    for k, d in enumerate(facts["dates"]):
        if d > rec["seen"]:
            if p["c"][k] is not None:
                rec["px_prev"] = [rec["px_date"], rec["last_px"]] if rec["px_date"] else None
                _advance(rec, float(p["c"][k]), _f(p["a"][k]), int(mts[k]))
                rec["px_date"] = d
            rec["seen"] = d


def _factor(rec, row, dates):
    """(x, corrected close): how the price file has re-scaled what this record last saw. The
    two newest closes it saw must agree on the factor; when only the newest changed, that
    close was corrected and nothing else moved."""
    now = lambda d: _f(row[dates.index(d)]) if d in dates else None
    last = now(rec.get("px_date"))
    if not _pos(last) or not _pos(rec.get("last_px")):
        return 1.0, None
    x = last / float(rec["last_px"])
    prev = rec.get("px_prev")
    if prev and abs(x - 1.0) > 1e-9:
        p = now(prev[0])
        if _pos(p):
            y = p / float(prev[1])
            if abs(x / y - 1.0) > 0.01:
                return y, last
    return x, None


def _rescale(own, facts, sym, held, notes, frozen):
    """Yahoo rewrites old prices after a dividend (by a little) or a split (by a lot). The
    stop, entry and high follow, as they do in the engine, which sees the new prices from
    its first bar. A split must show in IB's share count too, or the stock is left alone."""
    recs = [(b, r) for b, r in (("stock", own["stk"].get(sym)), ("fund", own["funds"].get(sym)))
            if r and _closes(facts, sym, b)]
    h = held.get(sym)
    if not recs or not h:
        return
    found = [(r,) + _factor(r, _closes(facts, sym, b), facts["dates"]) for b, r in recs]
    f = found[0][1]
    ib, mine = _f(h.get("ib_qty")) or 0.0, _f(h.get("qty")) or 0.0
    had = sum(float(r["sh"]) for r in (own["stk"].get(sym), own["funds"].get(sym)) if r)
    if abs(f - 1.0) > JUMP:
        # h["bot"]/h["hand"]: the bot's and the owner's shares counted from the fills, both in
        # OLD shares until the split is recorded (IB's count is in new ones). A tonight's fill
        # the record does not have yet, or the owner's shares, are part of what split (review
        # 21 Dec 2026). Without a count from fills (a handed-over holding): the record's.
        bot = _f(h.get("bot"))
        old, own_old = ((bot + (_f(h.get("hand")) or 0.0), bot) if bot is not None else (had, had))
        want = old / f
        if not (own_old / f >= 1 and abs(ib - want) <= max(1.0, 0.02 * want)):
            frozen[sym] = {"why": f"its old prices were re-scaled by x{f:.4g}, but IB holds {ib:g} "
                                  f"shares, where the {old:g} held before would make {want:.6g}: a "
                                  f"split one side has not finished, or a wrong price", "stop_ok": False}
            return
        own["splits"].setdefault(sym, []).append([found[0][0]["px_date"], round(1.0 / f, 6)])
        if bot is not None or abs(mine - had) <= 0.5:   # counted from the old fills
            h["qty"] = int(min(ib, round(own_old / f)))
        h["unexplained"] = 0.0
        for r in (own["stk"].get(sym), own["funds"].get(sym)):
            if r:
                r["sh"] = int(round(r["sh"] / f))
        it = own["intent"].get(sym)
        if it:                                          # an order sent before the split
            it["stk"], it["etf"] = int(round(it["stk"] / f)), int(round(it["etf"] / f))
            if _pos(it.get("px")):
                it["px"] = float(it["px"]) * f
            if _pos(it.get("atr")):
                it["atr"] = float(it["atr"]) * f
        notes.append(f"{sym}: a split, {1.0 / f:.4g} shares for each 1 - its shares, entry and "
                     f"cut-loss re-scaled")
    elif (_f(h.get("unexplained")) or 0.0) > JUMP * max(1.0, had):
        frozen[sym] = {"why": f"IB holds {ib:g} shares and no order explains "
                              f"{h['unexplained']:g} of them, while its prices show no split yet",
                       "stop_ok": False}
        return
    for r, x, fixed in found:
        if abs(x - 1.0) > 1e-9:
            for k in ("entry", "atr0", "hw", "stop", "last_px"):
                if r.get(k) is not None:
                    r[k] = float(r[k]) * x
        if fixed:
            r["last_px"] = fixed


def _returns(own, facts, fills, doubt=()):
    """The account's own daily returns since the last evening, for V19's volatility rule:
    price moves of what it held, its trades and their costs. Money paid in or out is never
    in it. doubt: holdings whose new prices are not believed - counted as unmoved."""
    snap = own.get("snap")
    if not snap:
        return
    dates = facts["dates"]
    if snap["close"] not in dates or not _pos(snap.get("nav")):
        return
    k0, nav = dates.index(snap["close"]), float(snap["nav"])
    fxs = facts["fx"]
    rate = lambda c, k: 1.0 if c not in fxs else float(fxs[c][k])
    hold = []
    for sym, book, q, px, ccy in snap["hold"]:
        hold.append([sym, book, ccy, float(q) * float(px) * rate(ccy, k0)])
    for k in range(k0 + 1, len(dates)):
        pnl = 0.0
        for c, amt in snap["cash"].items():
            if c in fxs:
                pnl += float(amt) * (rate(c, k) - rate(c, k - 1))
        for h in hold:
            row = [] if h[0] in doubt else _closes(facts, h[0], h[1]) or []
            a = next((x for x in reversed(row[:k]) if x is not None), None)
            b = row[k] if k < len(row) else None
            g = (float(b) / float(a) if a and b else 1.0) * rate(h[2], k) / rate(h[2], k - 1)
            pnl += h[3] * (g - 1.0)
            h[3] *= g
        for x in fills or []:
            if _bar_of(x, dates) != k:
                continue
            c, q, s = x["ccy"], float(x["qty"]), 1.0 if x["side"] == "BUY" else -1.0
            book = x.get("book") or ("fund" if x["sym"] in FUNDS and x["sym"] not in own["stk"]
                                     else "stock")
            row = _closes(facts, x["sym"], book) or []
            p = row[k] if k < len(row) and row[k] is not None else x["px"]
            pnl += s * q * (float(p) - float(x["px"])) * rate(c, k) - float(x.get("fee_hkd") or 0.0)
            v = s * q * float(p) * rate(c, k)
            mine = [h for h in hold if h[0] == x["sym"] and h[1] == book]
            if mine:
                mine[0][3] = max(0.0, mine[0][3] + v)
            elif v > 0:
                hold.append([x["sym"], book, c, v])
        if nav > 0:
            own["returns"].append(pnl / nav)
            nav += pnl
    own["returns"] = own["returns"][-20:]


def _bar_of(fill, dates):
    """The session a fill belongs to: the first one on or after its date."""
    return next((k for k, d in enumerate(dates) if d >= str(fill["date"])[:10]), None)


def _split_change(sym, rec_sh, fund_sh, now, it):
    """(stock shares, fund shares) after a change in what is held. Only a name V19 can hold
    both as a stock and as a fund needs the order's own split; the rest is one or the other."""
    if it and now - (rec_sh + fund_sh) == it["stk"] + it["etf"]:
        return rec_sh + it["stk"], fund_sh + it["etf"]
    if sym not in FUNDS:
        return now, 0
    if not rec_sh and not (it and it["stk"] > 0):
        return 0, now
    d = now - (rec_sh + fund_sh)
    s = rec_sh
    if it and it["stk"] and (d > 0) == (it["stk"] > 0):
        s += int(math.copysign(min(abs(d), abs(it["stk"])), d))
    s = max(0, min(s, now))
    return s, now - s


def catch_up(own, facts, held, fills=(), working=(), doubt=None):
    """Bring the account's V19 state up to tonight's close.

    held     {yahoo symbol: {"qty": the bot's own shares, "ib_qty": all IB holds, "avg": cost a
             share, "mk": "US"|"JP"|"HK", "unexplained": shares no fill accounts for, "stop"}}
    fills    the bot's own since the last evening:
             {"sym", "side": "BUY"|"SELL", "qty", "px", "ccy", "fee_hkd", "date"}
    working  symbols with an order still at IB
    doubt    {symbol: why}: tonight's price is not believed (it is far from IB's own) - the
             holding keeps its record as it is and is worked through again tomorrow
    Returns (notes, frozen). frozen = {symbol: {"why", "stop_ok"}}: holdings no rule may touch
    tonight; stop_ok says whether the stored cut-loss may still be checked on its own."""
    notes, frozen = [], {s: {"why": w, "stop_ok": False} for s, w in (doubt or {}).items()}
    for sym in list(held):
        if sym not in frozen and (sym in own["stk"] or sym in own["funds"]):
            _rescale(own, facts, sym, held, notes, frozen)
    _returns(own, facts, fills, set(frozen))

    new = [s for s in own["intent"] if s in held] + list(held)       # in the order planned
    for sym in list(own["stk"]) + [s for s in own["funds"] if s not in own["stk"]] + new:
        rec, fnd, it = own["stk"].get(sym), own["funds"].get(sym), own["intent"].get(sym)
        now = int(_f((held.get(sym) or {}).get("qty")) or 0)
        s0, f0 = (rec or {}).get("sh", 0), (fnd or {}).get("sh", 0)
        if sym in frozen or now == s0 + f0:
            continue
        s1, f1 = _split_change(sym, s0, f0, now, it)
        if s1 <= 0:
            own["stk"].pop(sym, None)
        elif rec:
            if it and it["stk"] and (s1 - s0) * it["stk"] > 0 and abs(s1 - s0) <= abs(it["stk"]):
                for k in it.get("kinds") or []:
                    if k == "pyramid":
                        rec["pyramided"] = True
                    elif k == "trim":
                        rec["was_trimmed"] = True
                    elif k == "re-expand":
                        rec["was_trimmed"] = False
            rec["sh"] = s1
        else:
            own["stk"][sym] = _open(facts, sym, s1, it, held[sym], fills, notes)
        if f1 <= 0:
            own["funds"].pop(sym, None)
        else:
            own["funds"].setdefault(sym, {})["sh"] = f1
        if it and (sym not in working or now == 0):
            own["intent"].pop(sym, None)

    for sym, rec in own["stk"].items():
        if sym in frozen:
            continue
        if sym not in facts["px"]:
            frozen[sym] = {"why": "tonight's V19 prices do not cover it", "stop_ok": True}
        else:
            gap = _weekdays(rec["seen"], facts["dates"][0])
            if gap > 0:                      # down for longer than the facts reach back
                rec["bars"] += gap
                notes.append(f"{sym}: {gap} session(s) after {rec['seen']} could not be worked "
                             f"through - its cut-loss goes on from the next close")
            _session(rec, facts, sym)
    own["frozen"] = {s: w["why"] for s, w in frozen.items() if not w["stop_ok"]}
    for sym, x in own["funds"].items():
        if sym not in frozen:
            row, d = facts["funds"][sym], facts["dates"]
            x["px_prev"] = [d[-2], float(row[-2])] if len(d) > 1 and _pos(row[-2]) else None
            x["last_px"], x["px_date"] = float(row[-1]), d[-1]
    for sym, it in list(own["intent"].items()):
        if sym not in working and _days(it["close"], facts["close"]) > INTENT_DAYS:
            del own["intent"][sym]
    return notes, frozen


def _weekdays(a, b):
    """Weekdays strictly between two dates."""
    from datetime import date, timedelta
    d, end, n = date.fromisoformat(str(a)[:10]), date.fromisoformat(str(b)[:10]), 0
    while d + timedelta(days=1) < end:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


def _days(a, b):
    from datetime import date
    try:
        return (date.fromisoformat(str(b)[:10]) - date.fromisoformat(str(a)[:10])).days
    except ValueError:
        return 10 ** 6


def _open(facts, sym, sh, it, h, fills, notes):
    """The record of a stock the account has just come to hold."""
    got = [x for x in fills or [] if x["sym"] == sym and x["side"] == "BUY"]
    n = sum(float(x["qty"]) for x in got)
    px = sum(float(x["qty"]) * float(x["px"]) for x in got) / n if n > 0 else None
    rec = {"mk": h["mk"], "sh": int(sh), "bars": 0, "px_date": None, "scaled": False,
           "pending_part": False, "pending_pyr": False, "pyramided": False, "was_trimmed": False,
           "exit": None, "opened": min([str(x["date"])[:10] for x in got] or [facts["close"]])}
    if it and _pos(it.get("atr")) and it["stk"] > 0:
        whole = abs((_f(h.get("ib_qty")) or 0.0) - sh) < 0.5 and abs((_f(h.get("qty")) or 0.0) - sh) < 0.5
        e, a = px or (whole and _f(h.get("avg"))) or float(it["px"]), float(it["atr"])
        rec.update(entry=e, atr0=a, hw=e, last_px=e, stop=e - 4.0 * a, seen=it["close"],
                   sig=it.get("sig") or "")
        return rec
    # not bought on one of V19's own signals: handed over in adopt.json, or held from before.
    # V19's cut-loss from tonight on, and never below the one it already has.
    p = facts["px"].get(sym) or {"a": [], "c": []}
    k = next((k for k in range(len(p["c"]) - 1, -1, -1) if p["c"][k] is not None), None)
    c = float(p["c"][k]) if k is not None else None
    a = _f(p["a"][k]) if k is not None else None
    e = _f(h.get("avg")) or px or c or 0.0
    hw, old = max(e, c or 0.0), _f(h.get("stop")) or 0.0
    rec.update(entry=e, atr0=a or 0.0, hw=hw, last_px=c or e, seen=facts["close"], sig="taken over",
               stop=max(old, hw - 4.0 * a if a else 0.0), px_date=facts["dates"][k] if c else None)
    if c and c <= rec["stop"]:
        rec["exit"] = "STOP"
    notes.append(f"{sym}: {sh} held without a V19 buy of its own - V19 takes it over, cut-loss "
                 f"{_g(rec['stop'])}")
    return rec


# ---------------------------------------------------------------- the orders
def _limit(own, facts):
    """(stock limit, its volatility part, fund flags): the engine's loop head."""
    r = own["returns"][-20:]
    if len(r) >= 10:
        m = sum(r) / len(r)
        pv = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) * math.sqrt(252.0)
    else:
        pv = VT_CALM
    st = facts["stress"]
    raw = min(1.0, max(0.40 if st else 0.80, (VT_STRESS if st else VT_CALM) / max(0.05, pv)))
    vt = raw if abs(raw - own["vt_w"]) >= 0.08 else own["vt_w"]
    cpi = float(facts["cpi_cut"])
    cap = max(CORE_FLOOR * (1.0 - cpi), vt * float(facts["w_market"]))
    return cap, vt, min(ETF_CAP, cpi)


def fund_weights(facts, nav, budget, cap, tbf_w):
    """What share of the money outside stocks each fund should have (engine step 5)."""
    w = {s: 0.0 for s in FUNDS}
    top = min(1.0, (nav * ETF_CAP) / max(1.0, budget))
    if cap < 0.85 or tbf_w > 0:
        rem = 1.0
        if tbf_w > 0:
            w["TBF"] = min(top, rem, (nav * tbf_w) / budget)
            rem = max(0.0, rem - w["TBF"])
        if rem > 0.01:
            sc = [-1.0 if tbf_w > 0 and s in ("TLT", "TBF") else float(facts["def_score"][s])
                  for s in DEF_FUNDS]
            best = [k for k in sorted(range(len(sc)), key=lambda k: -sc[k]) if sc[k] > 0.0][:3]
            if best:
                tot = 0.0
                for k in best:
                    s = DEF_FUNDS[k]
                    raw = min(1.0 / len(best), (DEF_VOL_CAP / len(best))
                              / max(0.05, float(facts["def_vol"][s]))) * rem
                    x = min(raw, max(0.0, top - w[s]))
                    w[s] += x
                    tot += x
                w[CASH_FUND] += max(0.0, rem - tot)
            else:
                w[CASH_FUND] += rem
    else:
        sc = [float(facts["idle_score"][s]) for s in IDLE_FUNDS]
        best = [k for k in sorted(range(len(sc)), key=lambda k: -sc[k]) if sc[k] > 0.0][:2]
        if best:
            tot = 0.0
            for k in best:
                x = min(1.0 / len(best), top)
                w[IDLE_FUNDS[k]] = x
                tot += x
            w[CASH_FUND] += max(0.0, 1.0 - tot)
        else:
            w[CASH_FUND] = 1.0
    return w


def plan(own, facts, cash, unsettled=None, fx=None, *, reserved=None, frozen=None, blocked=(),
         working=(), shut=(), opens=None, fx_open=None, nobuy=None):
    """The orders V19's rules give this account for the next open. Changes nothing in `own`:
    plan["own"] is the state to keep once the orders are sent.

    cash       {ccy: settled and free at the next open}
    unsettled  {ccy: sale money that settles later} - part of the account, not spendable
    fx         {ccy: HKD per unit} for currencies beyond HKD/USD/JPY (whose rate is the facts')
    reserved   {symbol: HKD a buy still waiting at IB has claimed}
    frozen     {symbol: why}: held, but no rule touches it tonight (catch_up)
    blocked    symbols the owner sold from the phone
    working    symbols with an order at IB: no second one
    nobuy      {symbol: why}: names the bot cannot buy here (the owner holds the IB symbol by
               hand, no IB form): a signal for one gives its place to the next signal, a fund's
               share of the money goes to BIL
    shut       stocks that cannot trade at the next open (tests)
    opens, fx_open  real opening prices and rates (tests); live, the last close stands in, as
               in next_open.py"""
    import copy
    keep, own = copy.deepcopy(own), copy.deepcopy(own)      # keep: what is stored afterwards
    reserved, frozen, nobuy = dict(reserved or {}), dict(frozen or {}), dict(nobuy or {})
    opens, blocked, working, shut = opens or {}, set(blocked), set(working), set(shut)
    i = int(facts["bar"])
    ref = {"HKD": 1.0, "USD": float(facts["fx"]["USD"][-1]), "JPY": float(facts["fx"]["JPY"][-1])}
    ref.update({c: float(r) for c, r in (fx or {}).items() if c not in ref})
    now = dict(ref)
    now.update(fx_open or {})
    box = Cash(cash, unsettled, now)
    stk = own["stk"]
    was = [s for s in own.get("fund_order") or [] if s in own["funds"]]
    funds = {s: own["funds"][s]["sh"] for s in was + [s for s in own["funds"] if s not in was]}
    fpx = {s: float(facts["funds"][s][-1]) for s in FUNDS}
    for s in frozen:                         # its price tonight is not believed
        if s in funds and own["funds"][s].get("last_px"):
            fpx[s] = float(own["funds"][s]["last_px"])
    cand = {c["tk"]: c for c in facts["cands"]}
    moves, why, skips = {}, {}, []              # moves: {sym: [stock shares, fund shares]}
    steps = []                                  # every trade in the engine's order (tests)

    def lot_of(sym):
        x = facts["px"].get(sym) or cand.get(sym) or {}
        return int(x.get("lot") or 0) or (1 if stk[sym]["mk"] == "US" else 0)

    def nav():
        """nav_prev_close: at the last closes, cash and sale money included."""
        sv = sum(p["sh"] * p["last_px"] * ref[CCY[p["mk"]]] for p in stk.values())
        mv = sum(q * fpx[s] * ref["USD"] for s, q in funds.items())
        c = (sum(box.settled[c] * ref[c] for c in box.settled)
             + sum(v * ref[c] for c, v in box.unsettled.items())
             + sum(v * ref[c] for c, v, _ in box.sales) + sum(reserved.values()))
        return c + sv + mv, sv + sum(v for s, v in reserved.items() if s not in FUNDS)

    def skip(sym, reason):
        skips.append({"symbol": sym, "reason": reason})

    def open_px(sym, book, last):
        return float(opens.get((sym, book), last))

    def move(sym, book, q, kind, reason, px, gross, fee):
        m = moves.setdefault(sym, [0, 0])
        m[0 if book == "stock" else 1] += q
        why.setdefault(sym, []).append((book, kind, reason))
        steps.append((sym, book, q, px, fee))
        box.costs += fee

    def can(sym, book="stock"):
        return (sym not in frozen and sym not in working
                and not (book == "stock" and sym in shut))

    def pull(need):
        """pull_from_etfs: sell funds for a buy the cash cannot cover. The money settles
        later, so it pays for a later buy - exactly as in the engine."""
        if need <= 0:
            return
        rem = need * 1.015 + 200.0
        order = ([CASH_FUND, "SHY", "BIL"] + [s for s in IDLE_FUNDS if s in funds and s not in DEF_FUNDS]
                 + [s for s in funds if s not in (CASH_FUND, "SHY", "BIL")])
        seen = set()
        for s in order:
            if s in seen or s not in funds or rem <= 0:
                continue
            seen.add(s)
            if funds[s] <= 0 or not can(s, "fund"):
                continue
            px = open_px(s, "fund", fpx[s])
            ph = px * now["USD"]
            q = min(funds[s], int(math.ceil(rem / max(1.0, ph))))
            gross = q * ph
            fee = trade_cost("US", gross, q)
            funds[s] -= q
            if funds[s] <= 0:
                del funds[s]
            net = max(0.0, gross - fee)
            box.credit(net, "US")
            move(s, "fund", -q, "fund", "sold to pay for a stock", px, gross, fee)
            rem -= net

    def fit(n, lot, sym, mk, px):
        """fit_shares: the most whole lots the settled cash can pay."""
        r, cr = now[CCY[mk]], sym in HK_CRYPTO
        gross = n * px * r
        need = gross + trade_cost(mk, gross, int(n), cr)
        bp = box.power(mk)
        if need > bp:
            pull(need - bp)
            bp = box.power(mk)
        n = int(n)
        while n >= lot:
            gross = n * px * r
            fee = trade_cost(mk, gross, n, cr)
            if gross + fee <= bp:
                return n, gross, fee
            n -= lot
        return 0, 0.0, 0.0

    nav0, stocks0 = nav()
    cap, keep["vt_w"], tbf_w = _limit(own, facts)
    held0 = set(stk) | {s for s in reserved if s not in FUNDS}
    # step 6, its last part: which signals get a free slot (counted before tonight's exits)
    room_n = max(0, SLOTS - len(held0))
    todays = [c for c in facts["cands"] if c["tk"] not in held0 and c["tk"] not in blocked
              and c["tk"] not in frozen]
    for c in [c for c in todays if c["tk"] in nobuy]:
        todays.remove(c)                     # its place goes to the next signal
        skip(c["tk"], f"signal {c['sig']}, but {nobuy[c['tk']]} - not bought")
    queue, left = todays[:room_n], todays[room_n:]
    if left and not room_n:
        skip("*", f"{len(left)} signal(s) but no free slot: all {SLOTS} are in use")

    # ---- step 1: exits, then the one add to a winner
    for s in list(stk):
        p = stk[s]
        if s not in shut and not p["exit"]:
            p["stop"] = live_stop(p)         # the raise to break-even is in force from this open
        if not can(s):
            continue
        px, r, cr = open_px(s, "stock", p["last_px"]), now[CCY[p["mk"]]], s in HK_CRYPTO
        if p["exit"]:
            gross = p["sh"] * px * r
            fee = trade_cost(p["mk"], gross, int(p["sh"]), cr)
            box.credit(max(0.0, gross - fee), p["mk"])
            move(s, "stock", -p["sh"], "exit",
                 f"stop {_g(p['stop'])} hit at the close" if p["exit"] == "STOP"
                 else f"held {p['bars']} sessions (V19's maximum)", px, gross, fee)
            del stk[s]
            continue
        if p["pending_pyr"] and not p["pyramided"]:
            p["pending_pyr"] = keep["stk"][s]["pending_pyr"] = False      # one try only
            if cap >= 0.85:
                tot, sv = nav()
                rr, lot = ref[CCY[p["mk"]]], lot_of(s)
                one = lot * p["last_px"] * rr
                room = min(tot * MAX_STOCK - p["sh"] * p["last_px"] * rr, tot * (0.50 / SLOTS),
                           max(0.0, tot * cap - sv))
                if lot and room >= one:
                    q, gross, fee = fit(int(room // one) * lot, lot, s, p["mk"], px)
                    if q >= lot:
                        box.spend(gross + fee, p["mk"])
                        p["sh"] += q
                        p["pyramided"] = True
                        move(s, "stock", q, "pyramid", "up 1.5 ATR: V19 adds once", px, gross, fee)

    # ---- step 2: too much in stocks for this market
    tot, sv = nav()
    if tot > 0 and sv / tot > cap + TRIM_DB:
        ex = 1.0 - (cap / (sv / tot))
        for s in list(stk):
            p = stk[s]
            lot = lot_of(s)
            if not can(s) or not lot:
                continue
            q = int((p["sh"] * ex) // lot) * lot
            if q > 0:
                px, r = open_px(s, "stock", p["last_px"]), now[CCY[p["mk"]]]
                gross = q * px * r
                fee = trade_cost(p["mk"], gross, int(q), s in HK_CRYPTO)
                box.credit(max(0.0, gross - fee), p["mk"])
                p["sh"] -= q
                p["was_trimmed"] = True
                move(s, "stock", -q, "trim", f"stocks {100 * sv / tot:.0f}% of the account, "
                     f"limit {100 * cap:.0f}%", px, gross, fee)
                if p["sh"] <= 0:
                    del stk[s]

    # ---- step 3: buy back what was trimmed, once the market is calm
    if cap >= 0.85 and stk:
        tot, sv = nav()
        room = max(0.0, tot * cap - sv)
        if room > tot * 0.08:
            slot = tot / SLOTS
            for s, p in list(stk.items()):
                if not p["was_trimmed"] or not can(s) or room < 3000.0:
                    continue
                if p["last_px"] < p["stop"] * 1.03:
                    continue
                rr, lot = ref[CCY[p["mk"]]], lot_of(s)
                one = lot * p["last_px"] * rr
                need = min(slot - p["sh"] * p["last_px"] * rr, room)
                if need < slot * 0.25 or not lot:
                    continue
                px = open_px(s, "stock", p["last_px"])
                q, gross, fee = fit(int(need // one) * lot, lot, s, p["mk"], px)
                if q >= lot:
                    box.spend(gross + fee, p["mk"])
                    room -= gross
                    p["sh"] += q
                    p["was_trimmed"] = False
                    move(s, "stock", q, "re-expand", "bought back after a trim", px, gross, fee)

    # ---- step 4: tonight's signals
    if queue:
        tot, sv = nav()
        room = max(0.0, tot * cap - sv)
        for c in queue:
            s, mk = c["tk"], c["mk"]
            n_used = len(stk) + sum(1 for x in reserved if x not in FUNDS)
            if s in shut or n_used >= SLOTS or s in stk:
                continue
            if s in working:
                skip(s, "an order for it is already waiting at IB")
                continue
            if room < 2000.0:
                skip(s, f"signal {c['sig']}, but no room: stocks may be "
                             f"{100 * cap:.0f}% of the account and are {100 * sv / max(1.0, tot):.0f}%")
                continue
            if _f(c["atr"]) is None:
                skip(s, f"signal {c['sig']}, but no volatility figure for its stop")
                continue
            px, lot = open_px(s, "stock", c["px"]), int(c["lot"])
            one = lot * float(c["px"]) * ref[CCY[mk]]
            target = min(tot * MAX_STOCK, (tot / SLOTS) * float(c["sz"]), room) * 0.992
            if one > target * 1.05:
                skip(s, f"signal {c['sig']}, but one lot ({lot}) costs HK${one:,.0f} "
                             f"and its slot is HK${target:,.0f}")
                continue
            q, gross, fee = fit(int(target // one) * lot, lot, s, mk, px)
            if q < lot:
                skip(s, f"signal {c['sig']}, but not enough settled cash for one lot "
                             f"(HK${one:,.0f})")
                continue
            box.spend(gross + fee, mk)
            room -= gross
            a = float(c["atr"])
            stk[s] = {"mk": mk, "sh": q, "entry": px, "last_px": px, "atr0": a, "stop": px - 4.0 * a,
                      "new": True}
            move(s, "stock", q, "entry", f"entry signal {c['sig']}", px, gross, fee)

    # ---- step 5: the money outside stocks
    tot, sv = nav()
    budget = max(0.0, tot - sv - 3000.0)
    defensive = cap < 0.85 or tbf_w > 0
    entered = defensive and not own["was_defensive"]
    keep["was_defensive"] = defensive
    retry = {s: int(q) for s, q in (own.get("retry") or {}).items() if s in FUNDS and int(q)}
    n_retry = int(own.get("retry_n") or 0)
    if n_retry >= MAX_RETRY:
        retry = {}
    # the triggers that read holdings read what V19's engine holds: the rest still owed counts
    hold = dict(funds)
    for s, d in retry.items():
        if d > 0:
            hold[s] = hold.get(s, 0) + d
    drift = tot > 0 and any(s in NON_CASH_FUNDS and q > 0 and q * fpx[s] * ref["USD"] / tot > ETF_CAP + 0.03
                            for s, q in hold.items())
    # every 15th bar; one that fell on a missed evening is made up for
    due = any(b % 15 == 0 for b in range(int(own["bar"]) + 1, i + 1))
    rpx = {s: _f(v) for s, v in (own.get("retry_px") or {}).items()}
    keep["retry"], keep["retry_n"], keep["first"] = {}, 0, False
    keep["retry_left"], keep["retry_px"] = {}, {}
    reasons = [n for n, yes in (
        ("V19's first evening on this account", bool(own.get("first"))),
        ("the 15-session rebalance", due), ("the market turned defensive", entered),
        (f"a fund over {100 * (ETF_CAP + 0.03):.0f}%", drift),
        ("no fund held", defensive and sum(hold.values()) == 0 and box.power("US") > 10_000.0),
        ("TLT has to go", tbf_w > 0 and hold.get("TLT", 0) > 0)) if yes]
    want = fund_weights(facts, tot, budget, cap, tbf_w) if budget > 5_000.0 else {}
    for s in [s for s, w in want.items() if s in nobuy and w > 0.01]:
        to_bil = s != CASH_FUND and CASH_FUND not in nobuy   # BIL: V19's overflow for idle money
        if to_bil:
            want[CASH_FUND] = want.get(CASH_FUND, 0.0) + want[s]
        want[s] = 0.0
        if reasons:
            skip(s, f"a fund V19 wants, not bought: {nobuy[s]} - its share "
                    + (f"goes to {CASH_FUND}" if to_bil else "stays as cash"))
    if reasons and want:
        text = "ETF sleeve rebalance: " + ", ".join(reasons)
        for s in list(funds):
            q, pr = funds[s], fpx[s] * ref["USD"]
            t_val = budget * want.get(s, 0.0)
            if s in NON_CASH_FUNDS:
                t_val = min(t_val, tot * ETF_CAP)
            t = int(t_val // pr)
            over = s in NON_CASH_FUNDS and q * pr / max(1.0, tot) > ETF_CAP + 0.02
            if can(s, "fund") and q > t and (t == 0 or over or (q - t) * pr > max(2000.0, budget * 0.10)):
                px = open_px(s, "fund", fpx[s])
                gross = (q - t) * px * now["USD"]
                fee = trade_cost("US", gross, q - t)
                funds[s] = t
                if t <= 0:
                    del funds[s]
                box.credit(max(0.0, gross - fee), "US")
                move(s, "fund", t - q, "fund", text, px, gross, fee)
        for s, w in want.items():
            if w <= 0.01:
                continue
            if s in blocked or not can(s, "fund"):
                skip(s, "a fund V19 wants, not bought: " + (
                    "sold from the phone" if s in blocked else
                    "an order for it is already waiting" if s in working else "left alone tonight"))
                continue
            pr, px = fpx[s] * ref["USD"], open_px(s, "fund", fpx[s])
            t_val = budget * w
            if s in NON_CASH_FUNDS:
                t_val = min(t_val, tot * ETF_CAP)
            t, q0 = int(t_val // pr), funds.get(s, 0)
            if t > q0 and (t - q0) * pr > max(2000.0, budget * 0.10):
                bp = box.power("US")
                q = min(t - q0, int(max(0.0, bp - 300.0) // (px * now["USD"])))
                while q > 0:
                    gross = q * px * now["USD"]
                    fee = trade_cost("US", gross, q)
                    if gross + fee <= bp:
                        box.spend(gross + fee, "US")
                        funds[s] = q0 + q
                        move(s, "fund", q, "fund", text, px, gross, fee)
                        break
                    q -= 1
                else:
                    skip(s, f"V19 wants {t - q0} more, but the cash is in stocks, other "
                                 f"funds or still settling - the next rebalance tries again")
    elif retry and n_retry < MAX_RETRY:
        # The rest of the last fund order, and nothing else: V19's engine bought it in full at
        # that close, so it is bought (or sold) now at that close's size - no new weights, no
        # other fund touched. One funding pass pays from one currency; IB may refuse an order.
        text = "the rest of the last fund order (IB took part of it, or none)"
        keep["retry_n"] = n_retry + 1
        for s, d in sorted(retry.items(), key=lambda x: x[1]):          # sales first
            p0 = rpx.get(s)
            if p0 and fpx[s] > 0 and not 0.67 <= p0 / fpx[s] <= 1.5:
                d = int(d * p0 / fpx[s])      # a split since: the same money, in today's shares
            if not d:
                continue
            if s in blocked or s in nobuy:
                skip(s, "the rest of the last fund order, not sent: "
                        + ("sold from the phone" if s in blocked else nobuy[s]))
                continue
            if not can(s, "fund"):
                skip(s, "the rest of the last fund order, not sent tonight: "
                        + ("an order for it is already waiting" if s in working else "left alone tonight"))
                keep["retry_left"][s], keep["retry_px"][s] = d, fpx[s]
                continue
            px = open_px(s, "fund", fpx[s])
            if d < 0:
                q = min(-d, funds.get(s, 0))
                if q > 0:
                    gross = q * px * now["USD"]
                    fee = trade_cost("US", gross, q)
                    funds[s] -= q
                    if funds[s] <= 0:
                        del funds[s]
                    box.credit(max(0.0, gross - fee), "US")
                    move(s, "fund", -q, "fund", text, px, gross, fee)
                continue
            pr, q0 = fpx[s] * ref["USD"], funds.get(s, 0)
            room = d if s not in NON_CASH_FUNDS else min(d, int(max(0.0, tot * ETF_CAP - q0 * pr) // pr))
            if room <= 0:
                skip(s, f"the rest of the last fund order: {s} is already at V19's "
                        f"{100 * ETF_CAP:.0f}% limit for one fund")
                continue
            bp = box.power("US")
            q = min(room, int(max(0.0, bp - 300.0) // (px * now["USD"])))
            while q > 0:
                gross = q * px * now["USD"]
                fee = trade_cost("US", gross, q)
                if gross + fee <= bp:
                    box.spend(gross + fee, "US")
                    funds[s] = q0 + q
                    move(s, "fund", q, "fund", text, px, gross, fee)
                    break
                q -= 1
            else:
                q = 0
                skip(s, f"the rest of the last fund order ({d}), but the cash is in stocks or "
                        f"still settling")
            if room - q > 0:                  # what the cash could not pay: the next evening
                keep["retry_left"][s], keep["retry_px"][s] = room - q, fpx[s]
    keep["bar"] = i
    keep["fund_order"] = list(funds)         # which fund pays for a stock first (pull)

    # ---- one order per instrument
    orders = []
    for s, (ds, de) in moves.items():
        n = ds + de
        if n == 0:
            continue
        book = "stock" if ds else "fund"
        mk = (keep["stk"].get(s) or {}).get("mk") or (cand.get(s) or {}).get("mk") or \
             (facts["px"].get(s) or {}).get("mk") or "US"
        last = float(cand[s]["px"]) if s in cand and book == "stock" else last_close(facts, s, book)
        kinds = [k for b, k, _ in why[s]]
        head = next((x for x in why[s] if x[0] == book), why[s][0])
        o = {"symbol": s, "action": "BUY" if n > 0 else "SELL", "qty": abs(n), "ccy": CCY[mk],
             "px_local": last, "est_hkd": round(abs(n) * last * ref[CCY[mk]], 2),
             "kind": head[1] if head[1] != "fund" else ("rebalance" if reasons else "fund"),
             "reason": head[2], "lot": 1 if book == "fund" or mk == "US" else
             int((facts["px"].get(s) or cand.get(s) or {}).get("lot") or 1),
             "book": book, "stk": ds, "etf": de, "kinds": sorted(set(kinds))}
        if "entry" in kinds:
            o.update(atr=float(cand[s]["atr"]), sig=cand[s]["sig"], stop=stk[s]["stop"])
        orders.append(o)
    rank = {"exit": 0, "trim": 1, "pyramid": 2, "re-expand": 3, "entry": 4}
    orders.sort(key=lambda o: (0 if o["action"] == "SELL" else 1, rank.get(o["kind"], 5)))
    for s, w in frozen.items():
        skip(s, (w.get("why") if isinstance(w, dict) else str(w)) + " - left alone tonight")
    return {"ok": True, "refused": None, "stale": False, "book_as_of": facts["close"],
            "trading_nav_hkd": round(nav0, 2), "orders": orders, "skips": skips, "own": keep,
            "steps": steps,
            "after": {"settled": box.settled, "unsettled": box.unsettled, "sales": box.sales,
                      "costs": box.costs, "funds": funds, "stk": {s: p["sh"] for s, p in stk.items()}},
            "wanted": sorted({c["tk"] for c in facts["cands"]} | {s for s, w in want.items() if w > 0.01}),
            "market": {"stock_limit_pct": round(100 * cap, 1),
                       "stocks_pct": round(100 * stocks0 / nav0, 1) if nav0 > 0 else 0.0,
                       "defensive": defensive, "rebalance": reasons, "signals": len(facts["cands"]),
                       "slots_used": len(held0), "bar": i}}


def _g(x):
    return f"{float(x):.6g}"


# ---------------------------------------------------------------- after sending
NOT_SENT = ("", "skipped", "rejected", "not sent", "dry", "none")


def accepted(status):
    """Did IB take the order? (a place() status, or what the bot wrote instead of one)"""
    return str(status or "").strip().lower() not in NOT_SENT


def snapshot(own, facts, at, nav, cash):
    """What the account held this evening, for tomorrow's own daily return."""
    own["snap"] = {"close": facts["close"], "at": at, "nav": float(nav),
                   "cash": {c: float(v) for c, v in (cash or {}).items() if v},
                   "hold": [[s, "stock", p["sh"], p["last_px"], CCY[p["mk"]]]
                            for s, p in own["stk"].items()]
                           + [[s, "fund", x["sh"], x["last_px"], "USD"]
                              for s, x in own["funds"].items() if x.get("last_px")]}
    return own


def note_sent(plan_, facts, results, at, nav, cash):
    """The state to store once the plan's orders have been sent: plan_["own"] plus what each
    accepted order was for. results: [{"symbol", "action", "qty", "status"}]."""
    own = snapshot(plan_["own"], facts, at, nav, cash)
    got = {(r.get("symbol"), r.get("action")): r for r in results or [] if isinstance(r, dict)}
    done = []
    for o in plan_["orders"]:
        r = got.get((o["symbol"], o["action"])) or {}
        ok = accepted(r.get("status"))
        q = int(_f(r.get("qty")) or o["qty"]) if ok else 0
        done.append(dict(o, status=r.get("status") or "not sent", accepted=ok, got=q,
                         cut=bool(ok and q < o["qty"])))
        if ok:
            _intend(own, facts, o, q)
    own["done"] = {"close": facts["close"], "at": at, "orders": done}
    _set_retry(own, done)
    return own


def _missing(done):
    """{fund: signed shares} a fund order of this close did not get: IB refused it, or took
    only part (one funding pass pays from one currency). The fund part, as _intend splits it."""
    out = {}
    for o in done:
        ds, de = int(o.get("stk") or 0), int(o.get("etf") or 0)
        if not de:
            continue
        got = 0
        if o.get("accepted"):
            q = int(_f(o.get("got")) or o["qty"])
            if q >= o["qty"]:
                continue
            sign = 1 if o["action"] == "BUY" else -1
            k = sign * min(abs(ds), q) if ds * sign > 0 else 0
            got = sign * q - k
        if de - got:
            out[o["symbol"]] = out.get(o["symbol"], 0) + de - got
    return out


def _set_retry(own, done):
    """The next evening tries the rest again - what IB did not take, and what the plan's cash
    could not pay - at most MAX_RETRY evenings in a row. retry_px: the price it was owed at,
    so a split in between buys the same money's worth."""
    miss = _missing(done)
    out = {s: int(q) for s, q in (own.get("retry_left") or {}).items() if int(q)}
    px = {s: v for s, v in (own.get("retry_px") or {}).items() if s in out}
    for s, q in miss.items():
        out[s] = out.get(s, 0) + q
        px.setdefault(s, next((_f(o.get("px_local")) for o in done if o["symbol"] == s), None))
    own["retry"], own["retry_px"] = {s: q for s, q in out.items() if q}, px
    if not own["retry"]:
        own["retry_n"] = 0
    own.pop("redo", None)


def _intend(own, facts, o, q):
    ds, de = int(o["stk"]), int(o["etf"])
    if q != o["qty"]:                               # cut on the way out (cash, lots)
        sign = 1 if o["action"] == "BUY" else -1
        if ds and not de:
            ds = sign * q
        elif de and not ds:
            de = sign * q
        else:
            ds = sign * min(abs(ds), q) if ds * sign > 0 else 0
            de = sign * q - ds
    own["intent"][o["symbol"]] = {"close": facts["close"], "stk": ds, "etf": de,
                                  "kinds": o.get("kinds") or [], "atr": o.get("atr"),
                                  "sig": o.get("sig"), "px": o["px_local"]}


def again(own, facts, held, working=()):
    """A later run on a close already planned (a weekend, a market holiday): the orders IB did
    not take the first time, and nothing else. One plan per close, as V19 has. None when this
    close has not been planned yet."""
    d = own.get("done") or {}
    if d.get("close") != facts["close"]:
        return None
    out = []
    for o in d.get("orders") or []:
        q = int(_f((held.get(o["symbol"]) or {}).get("qty")) or 0)
        if o.get("accepted") or o["symbol"] in working:
            continue
        if o["action"] == "SELL" and q < o["qty"]:
            continue
        out.append({k: v for k, v in o.items() if k not in ("status", "accepted", "got", "cut")})
    return out


def note_again(own, facts, results):
    """After `again`: mark what IB took this time."""
    got = {(r.get("symbol"), r.get("action")): r for r in results or [] if isinstance(r, dict)}
    for o in (own.get("done") or {}).get("orders") or []:
        r = got.get((o["symbol"], o["action"]))
        if r is None or o.get("accepted"):
            continue
        o["status"], o["accepted"] = r.get("status") or "not sent", accepted(r.get("status"))
        if o["accepted"]:
            q = int(_f(r.get("qty")) or o["qty"])
            o["cut"], o["got"] = q < o["qty"], q
            _intend(own, facts, o, q)
    _set_retry(own, (own.get("done") or {}).get("orders") or [])
    return own
