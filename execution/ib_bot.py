"""Multi-Product execution bot for Interactive Brokers.

Reads the LIVE D signals from the deployed dashboard, reconciles them against your
IB positions, and places entries / exits / trailing-stop sells. Designed to run
ONCE per invocation (a daily cron on your Oracle VM), idempotently.

SAFE BY DEFAULT:
  * PORT defaults to 4002 (IB Gateway PAPER). Live is 4001 — you change it.
  * CONFIRM_FIRST=True  -> prints every intended order and waits for your Enter.
  * DRY_RUN via --dry    -> compute + print. Places nothing AND writes
    nothing: no state.json, no bot_state.json, no dashboard commit, no conid
    cache update (see _conid_cache_writes). Safe
    to preview a run on the live VM, with ONE exception: connect_or_heal
    runs first and a dry run can still kill a zombie gateway (and arm the
    cooldown that would otherwise heal the next real run). Do not --dry
    against a gateway you suspect is wedged.
  * A per-order cap (HK$50k), max positions and an order value guard are
    enforced. The 8% NetLiq KILL-SWITCH is kept in code but switched OFF
    (KILL_SWITCH, owner decision 2026-10-26).
You flip these to run unattended/live; nothing here connects to a live account
or moves money on its own until you set PORT=4001 and CONFIRM_FIRST=False.

Requires: pip install ib_async requests
Never put credentials in this file — the bot talks to your already-logged-in
IB Gateway over the local socket.
"""
import argparse
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path

import alerts
import earmark
from broker import IB, LimitOrder, MarketOrder, Forex
from contracts import to_ib, currency_of

# ---------------- config (env-overridable) ----------------
HOST = os.environ.get("IB_HOST", "127.0.0.1")
PORT = int(os.environ.get("IB_PORT", "4002"))          # 4002 paper / 4001 live
CLIENT_ID = int(os.environ.get("IB_CLIENT_ID", "17"))
BASE_CCY = os.environ.get("IB_BASE_CCY", "HKD")
SIGNALS_URL = os.environ.get(
    "SIGNALS_URL", "https://btctree.github.io/multi-product-signals/data.json")
PRODUCTS_URL = SIGNALS_URL.rsplit("/", 1)[0] + "/products/"
TARGET_POSITIONS = int(os.environ.get("TARGET_POSITIONS", "15"))
# Per-order cap, in BASE_CCY. HK$50,000 since 2026-10-26 (owner decision; it was
# 20,000), as a CODE default: there are several ib_bot invocation sites on the
# VM plus the digest's own copy, and an env var set in one would drift from the
# others. The env var still overrides it - which is exactly why every run now
# publishes the value in effect (effective_config), so a leftover VM setting is
# visible on the dashboard instead of silently cancelling this.
MAX_ORDER_BASE = float(os.environ.get("MAX_ORDER_BASE", "50000"))   # per-order cap
DAILY_LOSS_KILL = float(os.environ.get("DAILY_LOSS_KILL", "0.08"))  # 8% of NetLiq
# THE 8% NETLIQ KILL SWITCH IS OFF since 2026-10-26 (owner decision). Research
# found the rule as coded (a peak with no reset) freezes entries for good after
# a genuine fall, and every trip in this account's life was a false one (a
# deposit or withdrawal moving NetLiq). The gate is kept, not deleted, so it can
# come back with one line: kill_switch.py stays (the digest imports it) and
# kill_switch_check below is unchanged. It is a CODE flag on purpose. NEVER
# switch it off with DAILY_LOSS_KILL=0: the test is `nl < peak * (1 - kill)`,
# so 0 blocks entries on every day that is not a new high - the opposite.
# daily_signal.KILL_SWITCH mirrors this; change both together.
KILL_SWITCH = False
CONFIRM_FIRST = os.environ.get("CONFIRM_FIRST", "1") != "0"
LIMIT_BUFFER = float(os.environ.get("LIMIT_BUFFER", "0.005"))       # marketable limit
# Order value guard (2026-10-26, with the 2.5x larger cap). An entry is re-priced
# at IB's own quote before it is sized: more than this far from the signal price
# and it is skipped - a bad price on either side is what would otherwise turn
# into a bad share count, since place() re-bases the limit to IB's quote but
# keeps the share count, and IB's own order-value warning is auto-confirmed
# (ib_orders.py). Within it, the shares are sized and funded at the HIGHER of
# the two prices, so the order can never be worth more than the cap.
ENTRY_MOVE_MAX = 0.10
# FX_CONVERT stays OFF, and is NOT the switch for the bot's own HKD. With it on,
# ensure_ccy pays every USD/JPY/EUR shortfall from HKD through convert_into,
# with no pocket or earmark check - HKD the bot does not have, i.e. a margin loan
# against the operator's transfer money. The bot spending its OWN stamped HKD is
# a separate, narrow path (OWN_BASE_FUND below). Bot FX out of HKD was dead
# anyway when this was switched off on 2026-07-30: ~USD 1,800 orders sat under
# IDEALPRO's 25k minimum and every one since 23 Jul was rejected as an odd lot.
FX_CONVERT = os.environ.get("FX_CONVERT", "0") != "0"
# Fund a foreign purchase from cash held in OTHER non-base currencies. This is
# NOT the same switch as FX_CONVERT and does not weaken it: FX_CONVERT governs
# paying from BASE_CCY (HKD) at large, which stays off because the HKD balance is
# the operator's transfer funding. This path sells HKD only as the bot's own
# pocket allows (OWN_BASE_FUND) - never an unmarked pot.
FX_FUND_NONBASE = os.environ.get("FX_FUND_NONBASE", "1") != "0"
# Over-convert by this much when buying BASE_CCY to fund an order in it, so a
# tick against us between the conversion and the stock order does not leave the
# purchase a few dollars short. Operator's number, 2026-09-12.
BASE_FUND_BUFFER = float(os.environ.get("BASE_FUND_BUFFER", "1.03"))
# IB's own pre-trade cash check on a market conversion that BUYS the pair's base
# and pays in its quote (BUY EUR.USD paying USD, BUY HKD.JPY paying JPY) asks for
# more than the conversion costs. IBKR's account page (accounts/configuring-your-
# account.php) states a 5% cash cushion on market, relative and VWAP orders, in the
# Cash account stocks row; it does not repeat it for forex, and this account's type
# is unconfirmed. The one tight reading here fits it: on 2026-11-03 FX BUY 1,824
# EUR.USD was refused, "INSUFFICIENT CASH [-79.76 USD]", with USD 2,065 held and a
# cost of only USD 2,041: 2,065 - 1,824 x 1.11893 x 1.05 - 2 = -79.97. That it holds
# for forex and for every other BUY-side pair is INFERRED from that one refusal, and
# the fee is not established (5% with no fee fits as well near a rate of 1.1200). The
# ~2% a LYNX help page gives would have left -18.75, not -79.76. SELLing the pair's
# base states its cost outright and shows no 5% (SELL 466 of EUR 485 filled on
# 2026-11-04, which allows 4.08% at most). These two numbers only make the funding
# CHECKS stricter (_fx_cash_needed, _fx_payable_base), so the order is cut to fit
# rather than refused; what a conversion orders and reserves is unchanged. Code
# constants, like KILL_SWITCH; 1.0 and 0.0 are the rollback.
IB_FX_BUY_HOLD = 1.05
IB_FX_FEE_BASE = 16.0                              # BASE_CCY, about USD 2
# The bot may SELL its OWN HKD - the stamped pocket P (earmark.bot_pocket) - as
# one more funding source for a USD/JPY/EUR order (owner decision 2026-10-26).
# Until now nothing could: HK sale proceeds and the 3% funding-buffer residue
# were stranded in HKD for good. Narrow by construction (_own_base_spendable):
# only while P is known this run, the earmark is frozen and every working
# order's cash is reserved; bounded by min(P, HKD held - earmark), less HKD that
# working HK buys need (with their fee headroom) and OWN_BASE_MARGIN for fees
# booked outside executions. A code flag, like KILL_SWITCH; False is the rollback.
OWN_BASE_FUND = True
OWN_BASE_MARGIN = 100.0
# Currencies left out of the free cash that sizes entries. GBP is the owner's
# month-end pass-through money on its way to HKD (earmark.py), not trading
# capital, and LSE entries are skipped anyway (pence). It stays a funding
# SOURCE, exactly as before - only the sizing ignores it.
SIZING_SKIP_CCY = frozenset(("GBP",))
# Cash parking of idle USD in a T-bill ETF (owner decision 2026-10-26): SHADOW
# mode only - each run logs what it WOULD park or unpark and places nothing.
# SGOV is never a stock slot and never enters state['map'] (no stock exit rule
# may ever sell it). "off" silences the log; a live mode is not built: it goes
# live only after about a week of shadow logs and an account-permission check.
PARK_SYMBOL = "SGOV"
PARK_MODE = "shadow"
PARK_BUFFER_SLOTS = 3        # keep this many slots' worth of USD unparked
PARK_MIN_USD = 1000.0        # smaller moves are not worth the round trip
PARK_REF_PX = 100.5          # SGOV's NAV hardly moves; for the shadow log only
# Per-country market trend filter (owner decision 2026-10-26: "test the country
# filter only, starting in log-only mode"). The rule as backtested: no new buy
# in a market while its home index (US ^GSPC, HK ^HSI, JP ^N225, EU ^STOXX50E)
# closes below its 100-day average, judged on the last finished index bar;
# exits never gated. The engine publishes each index against its average as
# data.json "market_trend" (engine/market_trend.py). SHADOW mode only: every
# BUY the bot sends in a market that is below gets a log line, a "shadow" tag
# on its History row and a row in bot_state.json "market_filter" - and is sent
# exactly as it would be without the filter. Nothing here may touch the exit
# loop, slot counting, sizing, funding or order placement. "off" silences it.
# A live mode is NOT built: it needs the owner's approval after the shadow
# record has been read. A code flag, like PARK_MODE and KILL_SWITCH.
MARKET_FILTER = "shadow"
MARKET_FILTER_MARKETS = ("US", "HK", "JP", "EU")
MARKET_FILTER_KEEP = 50      # would-have-skipped rows kept in state and published
# The kill switch WITH A TIMER, SHADOW mode only (owner decision 2026-11-05:
# "agree to run in shadow, also add a line on performance compare chart to
# show this"). The rule as the 5 Nov study tested it (arm X8N20): a day-end
# close of trading wealth (NetLiq net of the hand-kept flows, as kill_switch.py
# reads it) 8% or more below its peak blocks new buys for 20 weekdays from
# that day, whatever the account does meanwhile; on the last day the peak
# resets and buys resume; exits are never blocked. execution/ks_shadow.py
# holds the rule and replays it from the first history row on every run -
# nothing is kept in state.json. In shadow every BUY the bot sends while the
# rule would block gets a log line and a "shadow_ks" tag on its History row,
# and bot_state.json carries a "kill_switch_shadow" block - and every order
# is sent exactly as it would be without it. "off" silences it. A live mode
# is NOT built, and no other value is ever treated as live: anything but
# "off" runs as shadow. KILL_SWITCH above (the old peak-only switch) is a
# different rule, stays False, and its code is untouched. Code flags, like
# MARKET_FILTER.
KS_SHADOW = "shadow"
KS_SHADOW_TRIP = 0.08        # 8% below the peak of trading wealth
KS_SHADOW_DAYS = 20          # weekdays, the trip day being weekday 1
# HK ENTRIES ARE OFF. Two things must land before SEHK can be traded safely:
#   1. the board lot must come from HKEX's List of Securities, not from IB's
#      sizeIncrement - that field is an order-ticket STEP and this account
#      measured it as a flat 100 for every stock on 2026-09-05. HKEX's real
#      lots vary per stock (2359 = 100, 2269 = 500, 1810 = 200), so trusting
#      IB would have sent 300 shares of 2269.HK: an odd lot, which SEHK's
#      continuous market will not auto-match.
#   2. HK limit prices must snap to HKEX's stepped spread table (Second
#      Schedule Part A: 0.02 at HK$20-50, 0.10 at HK$100-200). Today they snap
#      to IB's lowest ladder band, so the first HK order would carry an illegal
#      price increment.
# Exits are NOT affected - a position held must always be sellable. Set
# HK_ENABLED=1 to re-enable once both are in.  Operator-approved 2026-09-12.
HK_ENABLED = os.environ.get("HK_ENABLED", "0") != "0"
# Time stop: exit any position held >= this many trading bars (sell at next
# open, like every other exit). 60 is the VALIDATED engine default the live
# bot had silently omitted (engine_rr.py:30 max_hold=60) — restoring it was
# board-reviewed 2026-08-01: measured twice (+0.8/+0.9pp CAGR, 2.0/2.3pp
# shallower maxDD), it re-enters the -30% DD mandate. 0 disables.
MAX_HOLD_BARS = int(os.environ.get("MAX_HOLD_BARS", "60"))
STATE = Path(__file__).with_name("state.json")
FILLS_LEDGER = Path(__file__).resolve().parent.parent / "data" / "fills_ledger.jsonl"
# Holdings the owner bought by hand in IB and has asked the bot to manage. In the
# repo, not on the VM: it arrives with the git pull before each run, and it is
# reviewed like code. See adopt_holdings.
ADOPT = Path(__file__).with_name("adopt.json")
ADOPT_LOT_DAYS = 10          # the lot held must have been bought this close to entry_date


def log(*a):
    print("[bot]", *a, flush=True)


def _adopt_num(v):
    """A finite positive float, or None."""
    try:
        f = float(v)
    except Exception:
        return None
    return f if math.isfinite(f) and f > 0 else None


def adopt_holdings(state, held, dry=False, path=None, today=None, lot_date=None):
    """Hand a holding the owner bought by hand in IB to the bot's exit rules.

    The exit loop manages only holdings in state['map'], which an entry writes
    when the BOT buys. A share bought by hand in IB has no map entry, so no
    cut-loss, trailing stop, regime or time exit ever runs on it - and it still
    takes one of the 15 slots. On 2026-10-23 the owner bought MSFT on the
    strategy's own signal (the false kill-switch was blocking the bot that night)
    and asked for it to be managed like the bot's own buy.

    execution/adopt.json lists such holdings with what the bot's own entry
    records: the signal close as entry and the signal's cut-loss as stop (and
    optionally the high-water mark since). entry_date is the FILL day - the
    backtest's bars=0-on-fill-day rule, and what ledger_entry_date backfills; the
    bot's own 23:35 UTC buys stamp the signal day, one weekday earlier, so an
    adopted holding reaches the 60-bar time stop one weekday later than an
    identical bot buy. Each one is seeded into state once, and only when ALL of
    this holds; otherwise it is logged and left alone:
      - it is held long right now under its IB symbol;
      - no OTHER instrument already owns that IB symbol in state['map'];
      - entry, stop (below entry) and hw (not below entry) are sane numbers and
        entry_date is a real day, not in the future;
      - the lot held was bought within ADOPT_LOT_DAYS of entry_date, per the
        fills ledger - so an old line can never adopt a later re-purchase with
        stale prices. No ledger record is allowed: the holding is the proof.
    Already managed is a no-op (one log line), so the file can stay as it is -
    but only a record of THIS lot counts: its entry_date no earlier than the
    line's (an adoption writes exactly that date; a later bot re-buy writes a
    later one). map and pos are never removed after a sale, so an older lot's
    record - even one only days older - would otherwise pass for it and the
    exits would run on that lot's stop, high and entry date (review 2026-10-23).
    Such a record goes through the checks below and is replaced, logged. Under --dry the seeding happens in memory only, so the
    preview evaluates the exits a live run would. Never raises: a broken file
    must never cost a run its exits.
    """
    from datetime import date, timedelta
    try:
        p = Path(path) if path is not None else ADOPT
        if not p.exists():
            return []
        raw = json.loads(p.read_text(encoding="utf-8"))
        items = raw.get("adopt") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            log("  !! adopt.json has no 'adopt' list - nothing adopted")
            return []
    except Exception as e:
        log(f"  !! adopt.json unreadable ({str(e)[:80]}) - nothing adopted")
        return []
    today = today or date.today()
    done = []
    for it in items:
        try:
            if not isinstance(it, dict):
                continue
            ysym = str(it.get("symbol") or "").strip()
            ib_sym = str(it.get("ib_symbol") or ysym).strip()
            if not ysym or not ib_sym:
                continue
            if PARK_SYMBOL in (ysym.upper(), ib_sym.upper()):
                # Parked cash, not a stock: a map entry would hand it to the
                # stock exit rules (regime, trailing, 60-bar time stop).
                log(f"  !! adopt {ysym}: {PARK_SYMBOL} is the cash-parking ETF, never "
                    f"a managed stock holding - NOT adopted")
                continue
            smap = state.setdefault("map", {})
            spos = state.setdefault("pos", {})
            ed = str(it.get("entry_date") or "")
            try:
                ed_day = date.fromisoformat(ed)
            except Exception:
                ed_day = None
            rec = spos.get(ysym)
            if (smap.get(ib_sym) == ysym and isinstance(rec, dict) and ed_day
                    and isinstance(rec.get("entry_date"), str)
                    and rec["entry_date"][:10] >= ed_day.isoformat()):
                log(f"  adopt {ysym}: already managed (entry_date "
                    f"{rec['entry_date'][:10]}) - this adopt.json line can be removed")
                continue                       # this lot's record, or a later one
            qty = (held.get(ib_sym) or (None, 0))[1]
            if not qty or qty <= 0:
                log(f"  adopt {ysym}: not held long under {ib_sym} - nothing to adopt")
                continue
            if smap.get(ib_sym) not in (None, ysym):
                log(f"  !! adopt {ysym}: IB symbol {ib_sym} already belongs to "
                    f"{smap[ib_sym]} - NOT adopted")
                continue
            entry, stop = _adopt_num(it.get("entry")), _adopt_num(it.get("stop"))
            hw = _adopt_num(it.get("hw")) if it.get("hw") is not None else entry
            if not (entry and stop and hw and stop < entry <= hw and ed_day
                    and ed_day <= today and len(ed) == 10):
                log(f"  !! adopt {ysym}: entry {it.get('entry')!r} / stop "
                    f"{it.get('stop')!r} / hw {it.get('hw')!r} / entry_date "
                    f"{it.get('entry_date')!r} not usable - NOT adopted")
                continue
            lot = lot_date(ib_sym) if lot_date else ledger_entry_date(ib_sym)
            if lot:
                try:
                    lot_day = date.fromisoformat(str(lot)[:10])
                except Exception:
                    lot_day = None
                if lot_day and not (ed_day - timedelta(days=ADOPT_LOT_DAYS) <= lot_day
                                    <= ed_day + timedelta(days=ADOPT_LOT_DAYS)):
                    log(f"  !! adopt {ysym}: the {qty} held were bought {lot}, not "
                        f"near {ed} - a different lot; NOT adopted")
                    continue
            if isinstance(rec, dict):
                log(f"  adopt {ysym}: replacing an older lot's record (entry_date "
                    f"{rec.get('entry_date')}, stop {rec.get('stop')})")
            smap[ib_sym] = ysym
            spos[ysym] = {"entry": entry, "hw": hw, "stop": stop, "entry_date": ed,
                          "adopted": today.isoformat()}
            done.append(ysym)
            log(f"ADOPT {ysym}: {qty} held, bought by the owner in IB - now managed by "
                f"the exit rules: entry {entry}, cut-loss {stop}, high {hw}, "
                f"entry date {ed}" + (" (in memory only: --dry)" if dry else ""))
            if not dry:
                from datetime import datetime, timezone
                PLACED.append({"time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                               "action": "ADOPT", "qty": qty, "symbol": ysym, "limit": "",
                               "ccy": currency_of(ysym),
                               "reason": f"your own IB buy, now managed by the bot: "
                                         f"cut-loss {stop:g}, entry {entry:g} ({ed})",
                               "status": "notice", "error": ""})
        except Exception as e:
            log(f"  !! adopt: an entry could not be used ({str(e)[:80]}) - skipped")
    return done


# ---- the kill-switch's peak, net of money moved in and out ---------------------
# The rule (why the peak is tracked in trading wealth, net of the hand-kept
# deposits and withdrawals) lives in kill_switch.py since 2026-10-23, so the
# Telegram digest reports exactly the gate this run enforces. Not called at all
# while KILL_SWITCH is False (since 2026-10-26); kept intact for switching back.
def kill_switch_check(state, nl, path=None, today=None):
    """(killed, peak in today's money, basis). See kill_switch.py.

    It runs before the exit loop, and exits must never depend on this gate, so
    nothing here may raise: anything unexpected falls back to the old rule."""
    try:
        import kill_switch
        killed, peak, basis, warn = kill_switch.check(state, nl, path=path, today=today,
                                                      kill=DAILY_LOSS_KILL)
    except Exception as e:                      # belt and braces: check() never raises
        try:
            peak = max(float(state.get("_peak_netliq")), nl)
            if not math.isfinite(peak):
                peak = nl
        except Exception:                       # incl. OverflowError on a huge int
            peak = nl
        killed, basis, warn = nl < peak * (1 - DAILY_LOSS_KILL), "raw NetLiq peak", [str(e)[:120]]
    for w in warn:
        log(f"  !! kill-switch: {w}")
    if basis.startswith("raw"):
        log("  !! kill-switch: data/netliq_history.json could not be used - "
            "using the stored NetLiq peak, which deposits and withdrawals can move")
    return killed, peak, basis


def bars_held(entry_date):
    """Weekdays (Mon-Fri) from entry_date to today, exclusive of entry day.
    Under the 00:35 UTC cron the seeded entry_date IS the fill calendar day
    (matches the backtest's bars=0 on fill day); the conservative bias comes
    from counting the not-yet-closed run day plus exchange holidays — worst
    case ~1.5 trading-weeks EARLY over a full 60-bar hold (HK/JP holiday
    windows), never late. Deterministic and restart-safe: recomputed from the
    stored date each run, no counter to drift on missed runs or restores."""
    from datetime import date, timedelta
    try:
        y, m, d = (int(x) for x in str(entry_date)[:10].split("-"))
        start = date(y, m, d)
    except Exception:
        return 0
    today = date.today()
    if today <= start:
        return 0
    n, cur = 0, start + timedelta(days=1)
    while cur <= today:
        if cur.weekday() < 5:
            n += 1
        cur += timedelta(days=1)
    return n


# ---------------- market clock: decide only on a finished bar ----------------
# The session table, the settle margin and market_decidable live in
# market_clock.py since review 2026-09-17: daily_signal (python 3.9, which must
# not import this module) needs the same rule for the /update digest, and one
# table cannot drift the way two copies would. Re-exported here so every
# existing caller and test keeps working. See market_clock for why a market is
# decided only on a finished bar, and why that bar must also be in the build.
from market_clock import (MARKET_SESSIONS, SESSION_SETTLE_MIN,  # noqa: E402,F401
                          last_settled_close, market_decidable, parse_generated_at)


def ledger_entry_date(sym):
    """Entry date of the CURRENT lot of sym from data/fills_ledger.jsonl:
    the earliest stock BUY fill AFTER the last SELL (a prior round trip must
    not resurrect an old date and fire an immediate time exit on a young
    re-entry). Used to backfill positions opened before the time stop existed
    (hand-over from the running deploy; all 15 current holdings verified).
    Missing/unparseable ledger -> None (caller falls back to today, which only
    ever DELAYS a time exit, never forces one)."""
    try:
        buys, last_sell = [], None
        with open(FILLS_LEDGER, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue              # one bad line must not mask good fills
                if r.get("symbol") != sym or r.get("sec_type") == "CASH":
                    continue
                d = str(r.get("date") or "")[:10]
                if len(d) != 10:
                    continue
                if r.get("side") in ("BOT", "BUY"):
                    buys.append(d)
                elif r.get("side") in ("SLD", "SELL"):
                    if last_sell is None or d > last_sell:
                        last_sell = d
        live = [d for d in buys if last_sell is None or d > last_sell]
        # partial trims (sell while still holding) push the date LATER ->
        # the time stop can only fire earlier, never later — conservative
        return min(live) if live else (min(buys) if buys else None)
    except Exception:
        return None


def safe_name(sym):
    return sym.replace("^", "_IDX_").replace("=", "_EQ_").replace(".", "_")


def get_json(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(s):
    """Replace state.json atomically: temp file, flush, fsync, os.replace.

    state.json is the ONLY copy of every stop, high-water mark, entry date and
    the map that ties a holding to its exits - it is gitignored and lives on
    the VM alone. It used to be rewritten in place (truncate, then write), so a
    full disk, a SIGKILL or a crash between the two left it empty or
    half-written; load_state then raised on every later run,
    which stops every exit, the phone SELL (ib_commands reads it) and the hourly
    publish together (board review 2026-09-21). Now a reader sees the old file or
    the new one, never a torn one, and the fsync makes the new one survive a
    power cut before os.replace makes it current. Still RAISES on failure: the
    callers log it, and the previous state.json stays in place."""
    tmp = STATE.with_name(STATE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(s, indent=1))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE)


# ---------------- IB helpers ----------------
def _excluded_cash():
    """Cash sitting in the account that is NOT trading capital - money parked
    on its way somewhere else. Subtracted from NetLiq everywhere, so it cannot
    inflate position sizing, ratchet the kill-switch peak, or show up in the
    dashboard's P&L calendar as profit it never earned.

    Set via /root/excluded_cash (one number, base currency) or EXCLUDED_CASH.
    ONE place on purpose: the live crontab has two ib_bot invocation sites
    (the 23:35 UTC line, and /root/monday_catchup.sh, which the 10:00 and
    12:00 London lines run - vm_ops/crontab.reference) and a per-site env var
    would inevitably drift between them.

    CLEAR IT once the money actually leaves, or NetLiq stays understated - the
    amount is logged loudly on every run precisely so that cannot go unnoticed.
    """
    return earmark.marker()


def net_liq(ib):
    nl = 0.0
    vals = ib.accountValues()          # one pass: the cap below reuses it
    for v in vals:
        if v.tag == "NetLiquidation" and v.currency == BASE_CCY:
            nl = float(v.value)
            break
    else:
        for v in vals:
            if v.tag == "NetLiquidation":
                nl = float(v.value)
                break
    held = 0.0
    for v in vals:
        if v.tag == "CashBalance" and v.currency == BASE_CCY:
            held = max(0.0, float(v.value))
            break
    # earmark.exclusion() is the one shared rule: min(M, H - the bot's own HKD)
    # when the bot's stamped pocket is known, else min(M, H) exactly as before.
    # Inside run() the pocket is the one swept from IB's executions at the start
    # of THIS run; outside it (publish_only, ib_commands) it is the last live
    # run's pocket file, net of HK buys still working - see earmark.py. Without
    # the pocket, a marker above the operator's own HKD reached into the bot's
    # funding too; with it, that funding stays in the pool.
    marked = earmark.marker()
    if _POCKET_RUN.get("active"):
        own = earmark.bot_share(held, _POCKET_RUN.get("p"))
        exc = earmark.exclusion(held, _POCKET_RUN.get("p"))
    else:
        exc, own = earmark.publisher_exclusion(held)
    if marked and exc < marked:
        if own is None:
            log(f"  earmarked cash marker is {marked:,.0f} but only {held:,.0f} "
                f"{BASE_CCY} is held - excluding {exc:,.0f}. Either the money has "
                f"left (clear the marker) or it has not converted yet")
        else:
            log(f"  earmarked cash marker is {marked:,.0f} but only "
                f"{held - own:,.0f} of the {held:,.0f} {BASE_CCY} held is not the "
                f"bot's own ({own:,.0f}) - excluding {exc:,.0f}. Either the money "
                f"has left (clear the marker) or it has not converted yet")
    elif own:
        log(f"  bot's own {BASE_CCY} {own:,.0f} of {held:,.0f} held stays in the pool")
    # Remember what was ACTUALLY applied, so the publisher reports the exclusion
    # that this netliq was computed with rather than re-reading the file at the
    # end of the run, an hour and a currency conversion later.
    _EXC_APPLIED["base"] = exc
    _EXC_APPLIED["bot"] = own
    if exc:
        log(f"  excluding {exc:,.0f} {BASE_CCY} earmarked cash "
            f"(NetLiq {nl:,.0f} -> {nl - exc:,.0f})")
        nl -= exc
    return nl


def cash_by_ccy(ib):
    out = {}
    for v in ib.accountValues():
        if v.tag == "CashBalance" and v.currency and v.currency != "BASE":
            out[v.currency] = float(v.value)
    return out


def held_positions(ib):
    """symbol(local) -> (position obj, qty)."""
    out = {}
    for p in ib.positions():
        if p.position != 0:
            out[p.contract.symbol] = (p, p.position)
    return out


def confirm(msg):
    if not CONFIRM_FIRST:
        return True
    try:
        return input(f"  CONFIRM {msg}  [y/N] ").strip().lower() == "y"
    except EOFError:
        log("no TTY for confirm -> skipping (set CONFIRM_FIRST=0 to auto-run)")
        return False


PLACED = []            # orders actually transmitted this run (for the dashboard)
_TICK_CACHE = {}


def min_tick(ib, contract):
    """The venue's minimum price increment (IB rejects limits that violate it,
    Error 110 — e.g. US stocks tick $0.01, JPY stocks tick ¥1)."""
    key = getattr(contract, "conId", 0) or contract.symbol
    if key in _TICK_CACHE:
        return _TICK_CACHE[key]
    tick = 0.01
    try:
        cds = ib.reqContractDetails(contract)
        if cds and cds[0].minTick:
            tick = float(cds[0].minTick)
        # The same answer carries IB's price bands. Keep them now, so a European
        # order's ib_price_bands() costs no second request.
        _keep_price_bands(key, cds)
    except Exception:
        pass
    _TICK_CACHE[key] = tick
    return tick


def _keep_price_bands(key, cds):
    """Cache IB's (lowerEdge, increment) bands from a contract-details answer.

    Returns the sorted bands, or None when the answer is a FAILURE - nothing
    came back, or the web shim handed over its defaults (isFallback). A failure
    is never cached: unlike min_tick's 0.01, a transient error must not strip a
    name of its real bands for the rest of the run. A SUCCESS with no bands (a
    flat increment, or ib_async's ContractDetails, which has no priceBands at
    all) is cached as [] - that is IB's answer, and asking again changes nothing.
    """
    if not cds or getattr(cds[0], "isFallback", False):
        return None
    bands = []
    for pair in getattr(cds[0], "priceBands", None) or []:
        try:
            edge, inc = float(pair[0]), float(pair[1])
        except Exception:
            continue
        if edge == edge and inc == inc and edge >= 0 and 0 < inc < float("inf"):
            bands.append((edge, inc))
    bands.sort()
    _TICK_CACHE[("bands", key)] = bands
    return bands


def ib_price_bands(ib, contract):
    """IB's price-banded tick ladder for this contract, [] when unknown."""
    key = getattr(contract, "conId", 0) or contract.symbol
    if ("bands", key) in _TICK_CACHE:
        return _TICK_CACHE[("bands", key)]
    try:
        return _keep_price_bands(key, ib.reqContractDetails(contract)) or []
    except Exception:
        return []


def band_tick(bands, price):
    """The increment of the largest lowerEdge at or below `price`; 0 if none."""
    tick = 0.0
    for edge, inc in bands:                 # sorted ascending by lowerEdge
        if edge > price + 1e-9:
            break
        tick = inc
    return tick


def ib_band_tick(ib, contract, price):
    """IB's own tick at `price`. minTick is only the LOWEST band of this ladder:
    BAYN went out at 48.4108 on it and Xetra refused, because IB's rule for a
    price near 48 was 0.01. 0.0 when IB gave no bands (the caller's max() then
    ignores it)."""
    return band_tick(ib_price_bands(ib, contract), price)


# Currencies whose exchanges enforce a minimum tradeable unit. Everywhere else a
# single share is tradeable and IB's sizeIncrement must NOT be read as a lot.
_BOARD_LOT_CCY = ("JPY", "HKD")


def entry_blocked_reason(ysym, ccy):
    """Why this candidate may not be ENTERED right now, or None to proceed.

    Entries only. Exits must never consult this: a position already held has to
    stay sellable whatever is wrong with the venue's metadata.
    """
    if str(ccy or "").upper() == "HKD" and not HK_ENABLED:
        return ("HK entries are switched off until the HKEX board-lot and tick "
                "tables are in place (set HK_ENABLED=1 to re-enable)")
    return None


def is_crypto_entry(a):
    """True for a crypto BUY row: a -USD symbol or market CRYPTO.

    The bot does not trade crypto (owner decision 2026-10-26, shipped with the
    free-cash sizing). contracts.to_ib maps -USD to a Crypto PAXOS contract, which
    IBKR Hong Kong does not offer, and the 30% crypto sleeve the research blends
    in is on hold. While a slot was NetLiq/15 a coin rounded to 0 units and was
    dropped without a word; at free cash / free slots ETH sizes to 1 unit, and a
    REJECTED entry still uses a slot and writes state map/pos. So it is refused
    before to_ib and qualifyContracts: no slot, no Web API call, no state write.
    Exits and the phone SELL are untouched - a coin held must stay sellable.
    daily_signal mirrors this test.

    Since 2026-12-15 the two HKEX spot crypto ETFs, 3042.HK (Bitcoin) and
    3046.HK (Ether), count as crypto too: D3+E1 never buys them. Only a V19-mode
    run may (owner: "let it buy"), and that path makes its own exception
    (V19_CRYPTO_ETFS); no D3+E1 universe name is either symbol."""
    sym = str(a.get("symbol") or "").upper()
    return (sym.endswith("-USD") or str(a.get("market") or "").upper() == "CRYPTO"
            or sym in ("3042.HK", "3046.HK"))


def _entry_score(a):
    """The row's score as a number; anything unreadable ranks as 0."""
    try:
        s = float(a.get("score") or 0)
    except (TypeError, ValueError):
        return 0.0
    return s if s == s else 0.0


def _entry_tier(a):
    """The engine's ranking tier: 0 for E rows, 1 for D3 rows, absent = 0."""
    try:
        t = int(a.get("tier") or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, t)


def _entry_mom(a):
    """The sort term for the row's raw 90-day momentum ("mom", 0.62 = +62%):
    minus the number, so higher sorts first. Only a finite JSON number
    counts. A row without one - an older data.json, a missing key, None,
    text, true/false, NaN or infinity - gets +infinity: it sorts after every
    row that has one at the same tier and score, and keeps its place among
    the others (sorted() is stable). engine production.action_rank reads it
    the same way, input for input."""
    m = a.get("mom")
    if isinstance(m, bool) or not isinstance(m, (int, float)):
        return float("inf")
    try:
        m = float(m)
    except OverflowError:                        # an integer too big for a float
        return float("inf")
    return -m if math.isfinite(m) else float("inf")


def entry_rank(a):
    """Sort key for BUY candidates: tier first, then score, then raw 90-day
    momentum, each high first.

    D3+E1 (engine/config.py MODEL, 2026-10-26) adds D3 rows - trend dips that
    hold the 0.618 level - ranked AFTER every E row, as the tested model did
    (live_sim card_list). The score is momentum capped at +50%, so on a strong
    day many rows tie at 100; until 2026-10-27 such a tie kept the universe
    file's order. Now the raw momentum breaks it (owner decision 2026-10-27,
    the live simulator's tie-break arm K5, about +1pp a year in the
    backtest). data.json is written already in this order (engine
    production.action_rank, the same key); the bot sorts again rather than
    trust file order. A data.json without "mom" gives exactly the old order,
    and with no tier field at all the old score-only sort. daily_signal sorts
    the same way."""
    return (_entry_tier(a), -_entry_score(a), _entry_mom(a))


_HK_LOTS = None


def hk_board_lot(symbol):
    """HKEX's own board lot for a SEHK code, or None if we do not have it.

    data/hk_board_lots.json is built from HKEX's List of Securities - the
    exchange's own file, the only authority on this. IB is asked too, but only
    as a cross-check: its sizeIncrement is an order-ticket STEP on some venues
    (this account measured a flat 100 for every US stock on 2026-09-05), and
    SEHK lots genuinely vary per stock, from 10 shares to 100,000.
    """
    global _HK_LOTS
    if _HK_LOTS is None:
        try:
            p = Path(__file__).resolve().parent.parent / "data" / "hk_board_lots.json"
            _HK_LOTS = json.loads(p.read_text(encoding="utf-8")).get("lots") or {}
            log(f"  HKEX board-lot table: {len(_HK_LOTS)} stocks")
        except Exception as e:
            log(f"  ! no HKEX board-lot table ({str(e)[:70]})")
            _HK_LOTS = {}
    try:
        return _HK_LOTS.get("%04d.HK" % int(str(symbol).split(".")[0]))
    except Exception:
        return None


def lot_size(ib, contract):
    """Smallest number of shares the VENUE will trade. 1 outside board-lot markets.

    Only board-lot markets consult IB. /iserver/contract/<conid>/info-and-rules
    returns sizeIncrement 100 for every stock - DELL, HPE and DXCM alike -
    because it is the order-ticket STEP, not a minimum. The same payload also
    reports fraqInt 4 (fractional trading to four decimals), which cannot
    coexist with a 100-share floor; and the account holds 4 DELL and 33 HPE,
    which a real 100-share minimum would have made impossible.

    Read as a lot, it rounded every US order to zero - a 20-share DXCM buy
    sitting inside the position budget became 20 // 100 * 100 = 0 - and the
    candidate was skipped as "1 board lot exceeds the position size". Nothing
    caught it because reqContractDetails had been FAILING and falling back to
    lot 1: the US path worked by accident until the call started succeeding.
    The last automated US entry was 21 August.

    Japan is the genuine case and is unchanged: TSE will not trade 17 shares of
    6098, so skipping when one lot exceeds the position size is correct there.
    HKD keeps consulting IB because SEHK lots really do vary by stock.

    Returns 0 - UNKNOWN - when a board-lot venue's lot cannot be read. There is
    no HK number to fall back on: HKEX sets the lot per stock (2359 is 100,
    2269 is 500, 1810 is 200 - verified against HKEX's own List of Securities),
    so the JPY-style "assume 100" would have sized 2269 at 300 shares, an odd
    lot that cannot auto-match on SEHK. It would have sat unfilled holding a
    position slot, against an HKD cash balance of 7. The caller must skip.
    """
    key = ("lot", getattr(contract, "conId", 0) or contract.symbol)
    if key in _TICK_CACHE:
        return _TICK_CACHE[key]
    lot = 1
    ccy = str(getattr(contract, "currency", "") or "").upper()
    if ccy == "HKD":
        # HKEX is the authority. Ask IB too, purely to notice a disagreement:
        # if the two ever diverge the exchange wins, because an order rounded
        # to anything but the real lot is an odd lot and will not auto-match.
        hkex = hk_board_lot(getattr(contract, "symbol", ""))
        if hkex:
            try:
                cds = ib.reqContractDetails(contract)
                ms = cds and (getattr(cds[0], "sizeIncrement", None)
                              or getattr(cds[0], "minSize", None))
                if ms and int(float(ms)) != hkex:
                    log(f"  note {contract.symbol}: IB says lot {int(float(ms))}, "
                        f"HKEX says {hkex} — using HKEX")
            except Exception:
                pass
            _TICK_CACHE[key] = hkex
            return hkex
        log(f"  {getattr(contract, 'symbol', '?')}: not in the HKEX board-lot "
            f"table — treating the lot as unknown")
        return 0
    if ccy in _BOARD_LOT_CCY:
        try:
            cds = ib.reqContractDetails(contract)
            if cds:
                ms = (getattr(cds[0], "sizeIncrement", None)
                      or getattr(cds[0], "minSize", None))
                if ms and ms == ms and float(ms) >= 1:
                    lot = int(float(ms))
        except Exception:
            pass
        if lot <= 1 and ccy == "JPY":
            lot = 100          # TSE has been a flat 100 shares since Oct 2018
        if lot <= 1:
            # SEHK only. Either IB did not answer, or it answered 1 - and SEHK
            # trades no equity in 1-share lots, so 1 is not an answer either.
            # NOT cached: a transient reqContractDetails failure must not
            # freeze the symbol as unknown for the rest of the run.
            return 0
    _TICK_CACHE[key] = lot
    return lot


def jp_tick(price):
    """TSE price-step table (coarse/non-TOPIX500 grid — always exchange-valid;
    IB's minTick for JP stocks is often wrong, e.g. 0.1 at ¥24,700)."""
    for lim, t in ((3000, 1), (5000, 5), (30000, 10), (50000, 50),
                   (300000, 100), (500000, 500), (3000000, 1000)):
        if price <= lim:
            return t
    return 5000


def hk_tick(price):
    """HKEX spread table - Rules of the Exchange, Second Schedule, Part A.

    The tick GROWS with price (0.001 below HK$0.25, 0.10 between HK$100 and
    HK$200), so IB's minTick - the FIRST band of a tiered ladder, which
    broker.py reads at incrementRules[0] - is not a legal increment anywhere
    above HK$0.25. Every one of the 2,783 SEHK equities in HKEX's List of
    Securities is Part A, so one table covers the market.
    """
    for lim, t in ((0.25, 0.001), (10.0, 0.005), (20.0, 0.01), (50.0, 0.02),
                   (100.0, 0.05), (200.0, 0.1), (500.0, 0.2), (1000.0, 0.5),
                   (2000.0, 1.0), (5000.0, 2.0), (9995.0, 5.0)):
        if price <= lim:
            return t
    return 5.0


# Currencies whose venues price shares on the MiFID II RTS 11 tick regime: the
# EU/EEA markets and SIX, which applies the same Annex and ESMA's bands. GBP is
# deliberately absent (LSE pence scaling is parked), and USD, HKD and JPY keep
# their own rules byte-for-byte. Under IB_BACKEND=web only EUR reaches place()
# today: the other four have no exchange mapping in ib_orders yet.
EU_TICK_CCY = frozenset(("EUR", "CHF", "DKK", "SEK", "NOK"))

# RTS 11 - Commission Delegated Regulation (EU) 2017/588, Annex - the column for
# the MOST liquid band (average daily number of transactions >= 9,000), checked
# against the EUR-Lex text (CELEX:32017R0588) on 2026-09-17. Art. 2 lets a venue
# apply a tick "equal to or greater than" the Annex value for the share's band,
# and band 6 is the finest value in every row, so NO EU venue may quote a finer
# tick than this: a limit on this grid is never finer than legal. It is a floor,
# not the answer - a band-5 name at 1,569 ticks 0.5, not 0.2 - which is why IB's
# bands and the refusal text still get a say. Ranges are lower-inclusive
# ("20 <= price < 50"), unlike hk_tick's upper-inclusive HKEX table.
_RTS11_BAND6 = ((0.1, 0.0001), (0.2, 0.0001), (0.5, 0.0001), (1.0, 0.0001),
                (2.0, 0.0002), (5.0, 0.0005), (10.0, 0.001), (20.0, 0.002),
                (50.0, 0.005), (100.0, 0.01), (200.0, 0.02), (500.0, 0.05),
                (1000.0, 0.1), (2000.0, 0.2), (5000.0, 0.5), (10000.0, 1.0),
                (20000.0, 2.0), (50000.0, 5.0))


def eu_floor_tick(price):
    """RTS 11 band-6 tick at `price`: the finest tick any EU venue may use.

    Live DBK and BAYN first went out on IB's lowest band, 0.0001, which no RTS 11
    venue allows as a tick at any price of 1 or more. Each wasted a refusal, and
    a name ticking 0.5 could burn all six attempts before the ladder got there.
    """
    for upper, t in _RTS11_BAND6:
        if price < upper - 1e-9:
            return t
    return 10.0


def snap_to_tick(raw, tick):
    lim = round(raw / tick) * tick
    if tick >= 1:
        return int(round(lim))
    return round(lim, 2 if tick >= 0.01 else 4 if tick >= 0.0001 else 6)


def _on_grid(price, tick):
    q = price / tick
    return abs(round(q) - q) < 1e-6


def _common_grid(a, b):
    """The finest tick that is a multiple of both a and b (0.03, 0.1 -> 0.3)."""
    x, y = int(round(a * 1e8)), int(round(b * 1e8))
    if x <= 0 or y <= 0:
        return max(a, b)
    return x * y // math.gcd(x, y) / 1e8


def eu_limit(raw, base_tick, bands):
    """(tick, limit) for an RTS 11 venue: the coarsest of IB's minTick, the band-6
    floor and IB's own band, each read at the price.

    The tick depends on the price, and snapping MOVES the price, so the limit is
    checked against the range it LANDS in, not the one `raw` started in. On the
    Annex's own grid that never bites - every range edge (1, 2, 5, 10, ...) is a
    multiple of the ticks on both sides - but an IB band edge need not be. When
    the landing range wants a coarser tick the price is re-snapped on a grid
    common to both, so it is legal whichever side of the edge it settles on.
    Bounded: anything still off-grid is left to the Error-110 retry.
    """
    def tick_at(p):
        return max(base_tick, eu_floor_tick(p), band_tick(bands, p))

    tick = tick_at(raw)
    lim = snap_to_tick(raw, tick)
    for _ in range(4):
        landed = tick_at(lim)
        if _on_grid(lim, landed):
            break
        tick = _common_grid(tick, landed)
        lim = snap_to_tick(raw, tick)
    return tick, lim


# IB's refusal names the increment it wanted, and broker._translate_error keeps
# that text: "The price 48.4108 does not conform to the minimum price variation
# of 0.01 for this instrument." ib_async's socket Error 110 carries no number,
# so there the rung ladder still does the work.
_STATED_TICK = re.compile(r"minimum price variation of ([0-9.]+)")


def ib_stated_tick(err):
    """The increment IB's Error-110 text asks for, or 0.0 if it names none."""
    m = _STATED_TICK.search(str(err or ""))
    if not m:
        return 0.0
    try:
        t = float(m.group(1).rstrip("."))   # "... variation of 0.01." ends a sentence
    except ValueError:
        return 0.0
    return t if 0 < t < float("inf") else 0.0


def _retry_price(raw, tick, err, refused, ladder):
    """(tick, limit) for the attempt after an Error-110 refusal; limit None when
    there is no new price worth sending.

    IB's stated increment, when it is coarser than the current tick, is used
    exactly: the rungs replayed BAYN as 48.4108 -> 48.411 -> 48.41, one refusal
    more than needed, and have no rung at all for 0.02, 2, 20 or 200 (a 0.02
    name can end on the 0.1 rung, up to 5 cents from the raw price). Otherwise
    the next rung. Either way a price IB
    already refused in this call is never resent - 0.05 and 0.1 both snap 1576.9
    to 1576.9 - so the walk moves on to a coarser rung without spending one of
    the six submissions. A non-positive price is never a legal answer (a SELL
    limit of 0 sells at any price), so the walk stops there.
    """
    stated = ib_stated_tick(err)
    if stated > tick:
        tick = stated
    else:
        coarser = [t for t in ladder if t > tick]
        if not coarser:
            return tick, None
        tick = coarser[0]
    lim = snap_to_tick(raw, tick)
    while any(abs(lim - r) < 1e-9 for r in refused):
        coarser = [t for t in ladder if t > tick]
        if not coarser:
            return tick, None
        tick = coarser[0]
        lim = snap_to_tick(raw, tick)
    if lim <= 0:
        return tick, None
    return tick, lim


def live_base_price(ib, contract, fallback):
    """IB's own view of the price (last trade, else prior close). Guards limit
    prices against stale signal cards — Yahoo's EU end-of-day bars can lag past
    midnight, seen live 24 Jul: MC sell limit priced off a day-old close sat 4%
    above the market and could never fill."""
    try:
        [tk] = ib.reqTickers(contract)
        for v in (tk.last, tk.close, tk.marketPrice()):
            if v and v == v and v > 0:
                return float(v)
    except Exception:
        pass
    return fallback


def place(ib, contract, action, qty, price, dry, reason="", mkt=False, quote=None):
    """quote: IB's price the caller already read and sized the order on (the
    entry's value guard). Used instead of asking IB again, so the limit is set
    from the very quote the share count was checked against - a second read
    that came back wild would otherwise re-base the limit far past what the
    guard and the per-order cap allowed."""
    if qty <= 0:
        return
    base = quote if quote is not None else live_base_price(ib, contract, price)
    if price > 0 and abs(base - price) / price > 0.01:
        log(f"  signal price {price} stale vs IB quote {base} — re-based")
        price = base
    # Regime-break exits go market-at-open: the backtest's exit price IS the
    # next open, and a close-anchored sell limit misses on any down-gap
    # (MC failed to exit two days running before this).
    if mkt and contract.secType == "STK":
        log(f"{action} {qty} {contract.symbol} @ MKT-open ({contract.currency})")
        if dry or not confirm(f"{action} {qty} {contract.symbol} @ MKT"):
            return
        trade = ib.placeOrder(contract, MarketOrder(action, qty, tif="DAY"))
        ib.sleep(3)
        status, err = _order_verdict(trade)
        status = _stock_status(status)
        if status == "REJECTED":
            log(f"  !! ORDER REJECTED: {action} {qty} {contract.symbol} — {err[:140]}")
        from datetime import datetime, timezone
        PLACED.append({"time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                       "action": action, "qty": qty, "symbol": contract.symbol,
                       "limit": "MKT-open", "ccy": contract.currency,
                       "reason": reason, "status": status, "error": err[:160]})
        return status
    raw = price * (1 + LIMIT_BUFFER) if action == "BUY" else price * (1 - LIMIT_BUFFER)
    tick = min_tick(ib, contract)
    if contract.currency == "JPY":
        tick = max(tick, jp_tick(raw))
    elif contract.currency == "HKD":
        tick = max(tick, hk_tick(raw))
    if contract.currency in EU_TICK_CCY:
        # IB's minTick is its lowest band, 0.0001, not a legal tick at any price
        # of 1 or more: DBK and BAYN were each refused on it before a legal
        # price went out. Price on the RTS 11 floor and IB's own band instead.
        tick, lim = eu_limit(raw, tick, ib_price_bands(ib, contract))
    else:
        lim = snap_to_tick(raw, tick)
    log(f"{action} {qty} {contract.symbol} @ ~{lim} ({contract.currency})")
    if dry or not confirm(f"{action} {qty} {contract.symbol} @ {lim}"):
        return
    # place; if the venue rejects the price step (Error 110), self-heal by
    # retrying at IB's stated increment, else the next coarser tick from the
    # ladder (covers venues where IB's minTick metadata is wrong — seen on TSE
    # and Euronext).
    ladder = [0.0001, 0.001, 0.01, 0.05, 0.1, 0.2, 0.5, 1, 5, 10, 50, 100, 500, 1000]
    status, err = "", ""
    # IBKR's percentage-constraint warning may be confirmed only when `lim` is
    # still the price OUR OWN policy produced: reference * (1 + LIMIT_BUFFER),
    # plus one tick for the snap. The bound is LIMIT_BUFFER rather than an
    # invented number because that is the tolerance this system actually has -
    # the backtest models slip as COST_BP per side (US 10bp, JP 15bp, HK 25bp),
    # and the 50bp buffer already exceeds every one of them. Anything wider
    # than the buffer means something re-priced the order, and that is exactly
    # when a price warning should stop it.
    #
    # Safe for a BUY because the limit is a CEILING: a stale reference costs a
    # missed fill or a cheaper one, never a worse price than `lim`. Never for a
    # SELL, where the limit is a FLOOR and staleness sells cheap.
    allow_cap = (action == "BUY" and price > 0
                 and lim <= price * (1.0 + LIMIT_BUFFER) + tick)
    if action == "BUY" and not allow_cap:
        log(f"  note: limit {lim} exceeds the {LIMIT_BUFFER:.2%} buffer over "
            f"{price} — a price-cap warning will be declined")
    sent_lim = lim
    refused = []                      # prices IB refused in THIS call
    for attempt in range(6):
        order = LimitOrder(action, qty, lim, tif="DAY")
        order.allow_price_cap = allow_cap
        trade = ib.placeOrder(contract, order)
        sent_lim = lim                # the price IB actually saw on this attempt
        ib.sleep(3)                   # give IB a moment to accept or reject
        status, err = _order_verdict(trade)
        # Only a genuine price-increment refusal walks the ladder: one that
        # STARTS with ib_async's "Error 110, reqId N: " (socket), or the same
        # shape broker._translate_error gives every web tick refusal. It was
        # the bare substring '110' anywhere, so a refusal echoing a cOID stamped
        # 2026-11-0x, a conid, an ib_async orderId, a quantity of 110 or a
        # price of 110.xx was re-sent under a new cOID - a second live order if
        # IB had in fact taken the first (board review 2026-09-21). The comma
        # keeps out "Error 1100, reqId -1: Connectivity ... lost".
        if status != "REJECTED" or not re.match(r"Error 110, reqId -?\d+: ", err):
            break
        refused.append(lim)
        if attempt == 5:
            # Out of attempts. Re-pricing here would log a retry that never
            # happens and record a limit IB never saw.
            break
        tick, lim = _retry_price(raw, tick, err, refused, ladder)
        if lim is None:
            break                     # no untried price left; sent_lim stands
        log(f"  retrying with coarser tick {tick} -> {lim}")
    status = _stock_status(status)
    if status == "REJECTED":
        log(f"  !! ORDER REJECTED: {action} {qty} {contract.symbol} — {err[:140]}")
    from datetime import datetime, timezone
    PLACED.append({"time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                   "action": action, "qty": qty, "symbol": contract.symbol,
                   "limit": sent_lim, "ccy": contract.currency, "reason": reason,
                   "status": status, "error": err[:160]})
    return status


def _stock_status(status):
    """'sent' for a stock order whose outcome is not yet known.

    place() reads the verdict three seconds after transmitting, and the runs
    that matter place DAY orders BEFORE their session opens - so "not filled
    yet" is the expected answer, not news. Recording that as 'pending' would
    stamp almost every stock order pending FOREVER, because the activity log is
    append-only (publish_state does prev.activity + PLACED) and no later run
    revises an old row. 'sent' claims only what is actually known: it reached
    IB, and Positions is where you see what filled. FX keeps 'pending', because
    there _fx_order really does wait for the fill and act on the answer.
    """
    return "sent" if status == "pending" else status


def _order_verdict(trade):
    """('filled'|'pending'|'REJECTED', error_message) for a just-placed trade.

    'pending' is NOT success. IB accepts an order long before it fills - and
    accepts it just as willingly into a market that is CLOSED, which is how
    three FX conversions and a TSE buy were all recorded 'ok' at 23:35 UTC on
    2026-09-04 (08:35 JST Saturday) while the fills ledger recorded none of
    them. Anything that needs the money to have actually MOVED - FX funding -
    must require 'filled'; the dashboard shows the rest as pending rather than
    implying an execution that has not happened.
    """
    try:
        st = trade.orderStatus.status
        if st in ("Cancelled", "ApiCancelled", "Inactive"):
            msgs = [e.message for e in trade.log if e.message]
            return "REJECTED", (msgs[-1] if msgs else st).strip()
        return ("filled" if st == "Filled" else "pending"), ""
    except Exception:
        # Unreadable status reports pending, never filled: cash that cannot be
        # confirmed must not be spent as though it had arrived.
        return "pending", ""


# ---------------- FX rates & funding ----------------
# IB (IDEALPRO) only quotes certain pairs directly (USDHKD yes, JPYHKD no).
# We resolve any A->B rate by trying the direct pair, its inverse, then a USD
# cross, and we FUND any currency the same way — converting through USD when no
# direct pair exists — instead of skipping the trade.
_RATE_CACHE = {}

# The last LIVE rate per pair, kept across runs. IB's exchange-rate endpoint
# answers nothing while the FX market is shut (Friday evening to Sunday evening),
# and every Friday and Saturday run then skipped EVERY non-HKD entry with "no
# USD/HKD rate to size order" - US stocks already paid for in USD and 24/7 crypto
# included. Seen 2026-09-04, 09-05 and 09-12. An order's SIZE only needs a close
# rate, so a recent remembered one is used for that. Anything that MOVES money
# (fund_from_nonbase, convert_into) or is recorded for tax (fills_capture) asks
# fx_rate_live instead, and never sees a remembered rate.
FX_LAST_GOOD = Path(os.environ.get("MPS_FX_LAST_GOOD", "/root/fx_last_good.json"))
FX_STALE_MAX_H = 96          # Friday's last live rate still covers Monday morning
_STALE_RATES = set()         # (a, b) pairs answered from memory in this run
_FX_REMEMBER = False         # run() arms it for live runs; --dry and tests never write


def _load_last_good():
    try:
        return json.loads(FX_LAST_GOOD.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _remember_rate(a, b, r):
    if not _FX_REMEMBER:
        return
    from datetime import datetime, timezone
    try:
        book = _load_last_good()
        book[f"{a}/{b}"] = {"rate": r, "at": datetime.now(timezone.utc)
                            .strftime("%Y-%m-%dT%H:%M:%SZ")}
        tmp = FX_LAST_GOOD.with_suffix(".tmp")
        tmp.write_text(json.dumps(book, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, FX_LAST_GOOD)
    except Exception:
        pass                     # a convenience only; this run has its live rate


def _remembered_rate(a, b):
    """(rate, age in hours) of the last live a->b rate, or (0.0, None) if none
    is younger than FX_STALE_MAX_H. A stored b->a rate is inverted."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    book = _load_last_good()
    for key, invert in ((f"{a}/{b}", False), (f"{b}/{a}", True)):
        try:
            row = book[key]
            r = float(row["rate"])
            at = datetime.strptime(row["at"], "%Y-%m-%dT%H:%M:%SZ") \
                .replace(tzinfo=timezone.utc)
        except Exception:
            continue
        age_h = (now - at).total_seconds() / 3600
        if r > 0 and r == r and -1 <= age_h <= FX_STALE_MAX_H:
            return (1.0 / r if invert else r), max(age_h, 0.0)
    return 0.0, None


def _pair_mid(ib, pair):
    """(Forex, midpoint) for a 6-char pair, or (None, None) if not quotable."""
    try:
        fx = Forex(pair)
        if not ib.qualifyContracts(fx):
            return None, None
        [t] = ib.reqTickers(fx)
        m = t.midpoint()
        if not m or m != m:                      # NaN -> fall back to last close
            m = t.close
        if not m or m != m or m <= 0:
            return None, None
        return fx, m
    except Exception:
        return None, None


def fx_rate(ib, a, b):
    """Units of <b> per 1 unit of <a> (0.0 if unobtainable). Cached per run.

    When IB quotes nothing (the FX market is shut) this falls back to the last
    live rate, if younger than FX_STALE_MAX_H, and marks the pair stale. Good
    enough to SIZE an order; use fx_rate_live for anything that moves money."""
    if a == b:
        return 1.0
    if (a, b) in _RATE_CACHE:
        return _RATE_CACHE[(a, b)]
    r, stale = 0.0, False
    if _pair_mid(ib, a + b)[1]:                   # Forex(ab) quotes b per a
        r = _pair_mid(ib, a + b)[1]
    elif _pair_mid(ib, b + a)[1]:                 # Forex(ba) quotes a per b -> invert
        r = 1.0 / _pair_mid(ib, b + a)[1]
    elif a != "USD" and b != "USD":               # cross via USD
        ra, rb = fx_rate(ib, a, "USD"), fx_rate(ib, "USD", b)
        r = ra * rb if (ra and rb) else 0.0
        stale = (a, "USD") in _STALE_RATES or ("USD", b) in _STALE_RATES
    if r and not stale:
        _remember_rate(a, b, r)                   # only live rates are remembered
    elif not r:
        r, age_h = _remembered_rate(a, b)
        if r:
            stale = True
            log(f"  no live {a}/{b} rate (FX market shut?) - using the last live "
                f"rate {r:.6g} from {age_h:.0f}h ago, for sizing only")
    if stale:
        _STALE_RATES.add((a, b))
    _RATE_CACHE[(a, b)] = r
    return r


def fx_rate_live(ib, a, b):
    """fx_rate, but 0.0 unless the rate is live right now.

    For conversions and the tax ledger. A remembered rate can be days old: a
    conversion sized on it would miss "only what the order needs", and it could
    not fill while the market is shut anyway."""
    r = fx_rate(ib, a, b)
    return 0.0 if (a, b) in _STALE_RATES else r


def warm_fx_memory(ib, actions):
    """Record a live rate for every currency this run might need to size, so a
    weekend run finds one remembered even for a market with no weekday entry.
    On a weekend the same calls simply load the remembered rates."""
    ccys = {"USD", "EUR", "JPY", "GBP"}
    try:
        ccys |= set(cash_by_ccy(ib))
    except Exception:
        pass
    for a in actions:
        try:
            ccys.add(currency_of(a["symbol"]))
        except Exception:
            pass
    for c in sorted(ccys - {BASE_CCY}):
        try:
            fx_rate(ib, c, BASE_CCY)
        except Exception:
            pass


# An order still live at IB. openTrades() returns the whole day's book - filled
# and cancelled rows included - so every consumer must filter on this or it will
# read history as "in flight". Defined once because _fx_already_working was
# written without it while open_syms and pending_buys had it, and that
# divergence is exactly what board review caught.
_WORKING_STATUS = ("PendingSubmit", "PreSubmitted", "Submitted", "ApiPending")

# Pairs (by conid) and target currencies with a conversion already in flight,
# plus the source cash those unfilled orders have already spoken for.
# Cleared at the top of run() so nothing leaks between runs in one process.
_FX_PENDING = set()
_FX_PENDING_CCY = set()
_FX_COMMITTED = {}
# {"ok": bool} once reserve_working_cash has run: True only when the order book
# was read AND every working order's cash could be priced and reserved. The
# bot's own HKD is sold only when it is True (_own_base_spendable): an HKD claim
# that went unreserved could otherwise be sold out from under a working HK buy.
_RESERVE_OK = {}


def _fx_already_working(ib, conid, sym):
    """True when a conversion on this pair is already in flight.

    Two sources, because either alone leaves a hole:
      - _FX_PENDING catches one placed moments ago in THIS run.
      - openTrades() catches one left working by an EARLIER run. placeOrder
        invalidates that cache, so it re-reads rather than serving a stale book.

    Without this the bot reconverts on every run while the first order sits
    unfilled: the cash never arrives, so the shortfall never closes. Five runs
    separate Friday's 23:35 from Monday's Tokyo open (23:35 UTC and the 10:00
    London catch-up, daily),
    every one of them able to stack another conversion. The equivalent guard
    for stocks is pending_buys, which excludes secType CASH - correctly, since
    an FX order should not consume a position slot, but the effect was that FX
    had no duplicate check at all.
    """
    if conid and conid in _FX_PENDING:
        return True
    try:
        for t in ib.openTrades():
            if getattr(t.contract, "secType", "") != "CASH":
                continue
            if getattr(t.orderStatus, "status", "") not in _WORKING_STATUS:
                continue          # Filled/Cancelled/Inactive are history, not flight
            if conid and str(getattr(t.contract, "conId", "")) == str(conid):
                return True
            # Only an EXACT pair match. An earlier version also matched the bare
            # base currency, but openTrades rows carry the base as their symbol
            # ("USD"), so that collapsed to "any working USD pair" and one
            # USD.JPY order would have blocked USD.CHF, USD.CAD and USD.SGD too.
            # conid is present on real order rows, so this loses nothing.
            tsym = str(getattr(t.contract, "symbol", "")).upper()
            if tsym and sym and tsym == sym.upper():
                return True
    except Exception as e:
        # openTrades raises rather than reporting an empty book. Funding is
        # optional; an unreadable book must not read as "nothing is working".
        log(f"  ! cannot read working orders ({str(e)[:80]}) — assuming an FX "
            f"order is in flight, not converting")
        return True
    return False


def _own_base_sale(qty, cap):
    """True when selling `qty` BASE_CCY stays inside the bot's own-HKD cap.

    cap is what _own_base_spendable allowed for THIS conversion; None means the
    caller passed no cap, which is every path but the own-pocket source."""
    try:
        return cap is not None and 0 < float(qty) <= float(cap) + 1e-6
    except (TypeError, ValueError):
        return False


def _fx_order(ib, base_ccy, quote_ccy, side, qty, dry, why, target=None,
              src_ccy=None, src_qty=0.0, base_sell_cap=None):
    """Market FX order on Forex(base+quote): side BUY/SELL of `qty` base units.

    Returns True only when the conversion FILLED. An accepted-but-unfilled
    order has moved no money, and the caller must not size a stock order
    against currency that has not arrived.

    base_sell_cap: the bot's own BASE_CCY this order may sell (see
    _own_base_spendable). Only fund_from_nonbase's own-pocket source passes it.
    """
    qty = int(round(qty))
    if qty <= 0:
        return True
    # Independent guard on selling BASE_CCY, at the point of order construction,
    # so that editing a caller cannot quietly widen it. Lifted in two cases only:
    # FX_CONVERT explicitly on (off since 2026-07-30 and never the way to do
    # this - see its comment), or an own-pocket sale: src_ccy is BASE_CCY and
    # the HKD it spends is within the cap the pocket allowed. Anything else that
    # would sell HKD - the operator's transfer funding - is refused here.
    sells_base = ((side == "SELL" and base_ccy == BASE_CCY)
                  or (side == "BUY" and quote_ccy == BASE_CCY))
    own_sale = (sells_base and src_ccy == BASE_CCY
                and _own_base_sale(src_qty, base_sell_cap))
    if sells_base and not FX_CONVERT and not own_sale:
        log(f"  !! refusing to sell {BASE_CCY} ({side} {base_ccy}.{quote_ccy}, {why})"
            f" — FX_CONVERT is off and this is not within the bot's own {BASE_CCY}")
        return False
    fx = Forex(base_ccy + quote_ccy)
    if not ib.qualifyContracts(fx):
        return False
    conid = getattr(fx, "conId", 0)
    pair = f"{base_ccy}.{quote_ccy}"
    if _fx_already_working(ib, conid, pair):
        # Mark the TARGET too. Without this the block is defeated: _fx_order
        # returns False before ever reaching the code that records the pending
        # currency, so fund_from_nonbase falls through and converts a second
        # source (EUR, GBP) for the same shortfall - the exact duplication this
        # guard exists to stop, just from a different balance.
        if target:
            _FX_PENDING_CCY.add(target)
        log(f"  FX {pair} already working — not converting again ({why})")
        return False
    log(f"  FX {side} {qty} {pair} ({why})")
    if dry or not confirm(f"FX {side} {qty} {base_ccy}{quote_ccy}"):
        # `not dry or True` used to sit here: a tautology, True on both branches.
        # It was harmless while the caller ignored this value, but the return now
        # means "the money arrived", so a DECLINED conversion was reporting
        # success and the stock order went ahead against currency the operator
        # had just refused to buy. In dry, treat as satisfied; a live decline is
        # a refusal.
        if dry and own_sale:
            # The preview spends its own pocket as a live run would, in memory
            # only, so its next candidate sees what is left - nothing is written.
            _pocket_spend(src_qty)
        return bool(dry)
    trade = ib.placeOrder(fx, MarketOrder(side, qty))
    # Give a fill longer than the 3s a stock order gets: the caller now treats
    # "not filled" as "not funded" and skips the entry, so a slow status report
    # would cost a trade outright. A spot market order that is going to fill
    # does so in well under a second, making this free on the happy path.
    status, err = "pending", ""
    for _ in range(5):
        ib.sleep(2)
        status, err = _order_verdict(trade)
        if status != "pending":
            break
    if status == "REJECTED":
        log(f"  !! FX ORDER REJECTED: {side} {qty} {pair} — {err[:140]}")
    elif status != "filled":
        # Accepted but unfilled: the venue is shut, or IB is slow. Register the
        # pair so nothing converts it again, and report failure so no stock
        # order is sized against money that has not landed.
        if conid:
            _FX_PENDING.add(conid)
        if target:
            _FX_PENDING_CCY.add(target)
        if src_ccy and src_qty > 0:
            # Reserve the cash this unfilled order will consume. cash_by_ccy
            # reads the LIVE balance, which still shows money the order has
            # already spoken for, so a second target currency in the same run
            # would otherwise spend the same USD twice.
            _FX_COMMITTED[src_ccy] = _FX_COMMITTED.get(src_ccy, 0.0) + src_qty
        log(f"  FX {pair} accepted but NOT filled — treating as unfunded; the "
            f"order stays working and the entry waits for the cash")
    if status == "filled" and target == BASE_CCY:
        _pocket_add_fill(ib, base_ccy, quote_ccy, side, qty)
    if status == "filled" and own_sale:
        # An UNFILLED own sale needs nothing here: src_ccy/src_qty above already
        # reserved its HKD in _FX_COMMITTED, which the pocket file reports as
        # pending and the next candidate subtracts.
        _pocket_spend(src_qty)
    from datetime import datetime, timezone
    PLACED.append({"time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                   "action": f"FX {side}", "qty": qty,
                   "symbol": f"{base_ccy}.{quote_ccy}", "limit": "MKT",
                   "ccy": quote_ccy, "reason": why,
                   "status": status, "error": err[:160]})
    return status == "filled"


def _pocket_add_fill(ib, base_ccy, quote_ccy, side, qty):
    """A conversion into BASE_CCY filled in THIS run: the bot's pocket grew.

    The start-of-run sweep cannot see it, and without this the next HK candidate
    in the same run would find its own freshly bought HKD outside the pocket
    and convert again. An ORDER-SIZE estimate, not the fill: qty itself when
    BASE_CCY is the pair's base (BUY HKD.xxx), qty x rate when it is the quote
    (SELL USD.HKD). No rate means nothing is added - under-counting the pocket
    only stops the bot spending, it never spends the pot. The next run re-sweeps
    the real stamped execution, so the estimate never outlives this run.
    """
    if _run_pocket() is None:
        return
    got = 0.0
    try:
        if base_ccy == BASE_CCY and side == "BUY":
            got = float(qty)
        elif quote_ccy == BASE_CCY and side == "SELL":
            r = fx_rate(ib, base_ccy, BASE_CCY)
            got = float(qty) * r if (r and r == r and r > 0) else 0.0
    except Exception:
        got = 0.0
    if got > 0:
        _POCKET_RUN["p"] = _POCKET_RUN["p"] + got
        log(f"  bot's own {BASE_CCY} pocket +{got:,.0f} from this conversion "
            f"-> {_POCKET_RUN['p']:,.0f}")


def _pocket_spend(amount):
    """An own-pocket sale of BASE_CCY filled in THIS run (or, under --dry, would
    have): the bot's pocket shrank. The mirror of _pocket_add_fill.

    Without it the next candidate in the same run would read the same P and sell
    it again - and since that HKD is gone, the second sale would come out of the
    operator's pot. The end-of-run pocket file would overstate P too. 1% over
    the order-size estimate covers the spread and commission it does not see;
    under-counting P only ever stops spending. The next run re-sweeps the real
    stamped execution, so the estimate never outlives this run."""
    if _run_pocket() is None:
        return
    try:
        spent = float(amount) * 1.01
    except (TypeError, ValueError):
        return
    if spent > 0:
        _POCKET_RUN["p"] = _POCKET_RUN["p"] - spent
        log(f"  bot's own {BASE_CCY} pocket -{spent:,.0f} for this conversion "
            f"-> {_POCKET_RUN['p']:,.0f}")


def convert_into(ib, ccy, need_ccy, dry):
    """Acquire ~need_ccy units of <ccy>, paying from BASE_CCY. Uses a direct pair
    if one exists, else routes through USD (BASE->USD->ccy). Returns False only
    when NO path exists (caller then leaves the order to under-fund = safe)."""
    if ccy == BASE_CCY or need_ccy <= 0:
        return True
    if _pair_mid(ib, ccy + BASE_CCY)[1]:          # BUY ccy, pay BASE  (e.g. USDHKD)
        return _fx_order(ib, ccy, BASE_CCY, "BUY", need_ccy, dry, f"{BASE_CCY}->{ccy}")
    inv = _pair_mid(ib, BASE_CCY + ccy)[1]        # pair is BASE/ccy -> SELL BASE for ccy
    if inv:
        return _fx_order(ib, BASE_CCY, ccy, "SELL", need_ccy / inv, dry, f"{BASE_CCY}->{ccy}")
    # no direct pair (e.g. JPY/HKD): go BASE -> USD -> ccy
    usd_per_ccy = fx_rate_live(ib, ccy, "USD")
    if not usd_per_ccy:
        return False
    need_usd = need_ccy * usd_per_ccy
    if not _fx_order(ib, "USD", BASE_CCY, "BUY", need_usd * 1.02, dry, f"{BASE_CCY}->USD"):
        return False
    if _pair_mid(ib, ccy + "USD")[1]:             # BUY ccy paying USD
        return _fx_order(ib, ccy, "USD", "BUY", need_ccy, dry, f"USD->{ccy}")
    if _pair_mid(ib, "USD" + ccy)[1]:             # pair USD/ccy (e.g. USDJPY) -> SELL USD
        return _fx_order(ib, "USD", ccy, "SELL", need_usd, dry, f"USD->{ccy}")
    return False


def fund_from_nonbase(ib, ccy, short_ccy, dry, buffer=1.02):
    """Buy ~short_ccy of <ccy> using cash held in ANY other non-base currency,
    or the bot's OWN BASE_CCY.

    Never sells HKD that is not provably the bot's. The HKD BALANCE is not a
    source - it carries the operator's transfer funding - but since 2026-10-26
    (owner decision) the bot's own stamped pocket is: (BASE_CCY, own) joins the
    sources when <ccy> is not BASE_CCY, with `own` from _own_base_spendable
    (0 - and so absent - whenever the pocket is unknown, the earmark is not
    frozen or a working order's cash went unreserved). That amount travels with
    the order as base_sell_cap, and _fx_order_pair and _fx_order each refuse a
    BASE_CCY sale above it on their own: three guards still, because one being
    edited away must not silently widen what may be sold.

    Sources are tried largest first BY VALUE in BASE_CCY, so the single balance
    most able to cover the shortfall is used rather than fragmenting across
    several conversions. It used to be by raw units in each source's own
    currency, which put JPY 83,346 (~HK$4.4k) ahead of USD 4,297 (~HK$33.5k).

    `buffer` is carried by the currency that ARRIVES: short_ccy x buffer lands
    in <ccy> whichever way IB quotes the pair (see _fx_order_pair).
    Returns True only if a conversion was actually placed.
    """
    if ccy in _FX_PENDING_CCY:
        # Something is already on its way into this currency - an earlier
        # candidate this run, or a previous run's order that
        # reserve_working_cash found still working. A second conversion from a
        # DIFFERENT source would not match _fx_already_working's pair test, and
        # both would land: twice the currency for one shortfall.
        log(f"  a conversion into {ccy} is already working; not starting another")
        return False
    balances = cash_by_ccy(ib)
    sources = [(c, amt - _FX_COMMITTED.get(c, 0.0)) for c, amt in balances.items()
               if c not in (BASE_CCY, ccy)
               and (amt - _FX_COMMITTED.get(c, 0.0)) > 0]
    if ccy != BASE_CCY:
        own = _own_base_spendable(ib, balances)
        if own > 0:
            sources.append((BASE_CCY, own))
    if not sources:
        log(f"  no non-{BASE_CCY} cash to fund {ccy}; skipping conversion")
        return False
    for src, have in sorted(sources, key=lambda x: _source_rank(ib, *x)):
        rate = fx_rate_live(ib, ccy, src)         # src units per 1 ccy
        if not rate or rate <= 0:
            if (ccy, src) in _STALE_RATES:
                log(f"  no live {ccy}/{src} rate (FX market shut?); not "
                    f"converting on a remembered rate")
            continue
        need_src = short_ccy * rate * buffer      # buffer for slippage/fees
        # The buffer belongs on what ARRIVES, and both sides must carry it.
        # _fx_order_pair orders whichever side is the pair's base: SELL
        # need_src when the source is the base (USD.HKD), BUY need_dst when the
        # target is (EUR.USD, HKD.JPY). Passing the bare short_ccy here dropped
        # the buffer on every BUY-side pair - FX BUY 1539 EUR.USD on 2026-09-12
        # was the shortfall exactly, and HKD bought from JPY got no 3%.
        need_dst = short_ccy * buffer
        # The check, not the order: IB wants more than need_src on a BUY-side
        # pair (IB_FX_BUY_HOLD). _fundable_base has already cut the order to this.
        need_cash = _fx_cash_needed(ib, src, ccy, need_src)
        if have < need_cash:
            log(f"  {src} {have:,.0f} short of the {need_cash:,.0f} needed to fund {ccy}"
                + ("" if need_cash == need_src else
                   f" (cost {need_src:,.0f} plus IB's hold on a BUY-side conversion)"))
            continue
        log(f"  funding {ccy} from {src}: converting ~{need_src:,.0f} {src} for "
            f"~{need_dst:,.0f} {ccy} (shortfall {short_ccy:,.0f} x {buffer:g})"
            + (f" - the bot's own {BASE_CCY}, at most {have:,.0f}"
               if src == BASE_CCY else ""))
        # The cap rides only on the own-pocket source, so every other source
        # reaches _fx_order_pair exactly as before (no cap: HKD refused there).
        kw = {"base_sell_cap": have} if src == BASE_CCY else {}
        if _fx_order_pair(ib, src, ccy, need_src, need_dst, dry, **kw):
            return True
        if ccy in _FX_PENDING_CCY:
            # Working but unfilled is NOT a failed source. Falling through here
            # would convert a second balance for the same shortfall and land
            # twice the currency once both fill.
            log(f"  {ccy} conversion is working but unfilled; not starting "
                f"another from a different balance")
            return False
        # Try the NEXT balance rather than giving up. Returning here would
        # strand the trade whenever the largest source happens to fail - a
        # rejected order, a rate glitch - while other funded currencies sit
        # unused. With USD/EUR/GBP/JPY held that is a live scenario, not a
        # theoretical one; every cross among them exists on IB.
        log(f"  {src}->{ccy} did not go through; trying the next balance")
    log(f"  no non-{BASE_CCY} balance could fund {ccy}; order will not be placed")
    return False


def _source_rank(ib, ccy, have):
    """Sort key for a funding source: its value in BASE_CCY, largest first.

    fx_rate, not fx_rate_live: this only ORDERS the candidates, and a remembered
    rate orders them as well as a live one - the conversion itself still insists
    on a live rate. A source whose rate is missing (or whose lookup raises) is
    ranked LAST, by its raw units, never dropped: it may still be the only
    balance able to pay, and the loop's own `have < need_cash` test judges that.
    """
    try:
        r = fx_rate(ib, ccy, BASE_CCY)
    except Exception:
        r = 0.0
    if r and r == r and r > 0:
        return (0, -have * r)
    return (1, -have)


# The currencies the bot holds or trades, in the order IB picks a pair's base:
# EUR.GBP, EUR.USD, GBP.USD, USD.HKD, USD.JPY, HKD.JPY and so on.
_FX_BASE_ORDER = ("EUR", "GBP", "USD", "HKD", "JPY")


def _fx_buys_pair_base(src, dst):
    """True when converting src -> dst is a BUY of the pair's base, paid in its
    quote: the side IB holds extra cash for (IB_FX_BUY_HOLD).

    A fixed table, not ib_orders.fx_pair_conid: _fundable_base asks this for every
    candidate, plain USD ones included, and a new Web API read there could skip
    a US entry on a transient error when it needs no conversion at all. A currency
    outside the table answers True, the stricter check: the worst that does is
    cut one order a little."""
    s, d = str(src).upper(), str(dst).upper()
    if s in _FX_BASE_ORDER and d in _FX_BASE_ORDER:
        return _FX_BASE_ORDER.index(d) < _FX_BASE_ORDER.index(s)
    return True


def _fx_cash_needed(ib, src, dst, need_src):
    """The <src> balance IB wants to see before it accepts a conversion costing
    need_src. _fx_payable_base is the same sum run backwards; keep them together.
    A missing rate only drops the fee from the check; the hold stays.

    On the bot's own HKD this is deliberately stricter than IB: `have` is the
    pocket, while IB looks at the whole HKD balance. Counting the rest would bring
    the operator's HKD into the funding sum, so the cost is a smaller order."""
    if not _fx_buys_pair_base(src, dst):
        return need_src
    try:
        r = 1.0 if src == BASE_CCY else fx_rate(ib, src, BASE_CCY)
    except Exception:
        r = 0.0
    fee = IB_FX_FEE_BASE / r if (r and r == r and r > 0) else 0.0
    return need_src * IB_FX_BUY_HOLD + fee


def _fx_payable_base(src, dst, value):
    """How much of a <src> balance worth `value` in BASE_CCY one conversion into
    <dst> can spend once IB has had its hold and fee."""
    if not _fx_buys_pair_base(src, dst):
        return value
    return max(0.0, (value - IB_FX_FEE_BASE) / IB_FX_BUY_HOLD)


def _fx_order_pair(ib, src, dst, qty_src, qty_dst, dry, base_sell_cap=None):
    """Convert src -> dst on whichever spot pair IB lists for them.

    The pair may be quoted either way round - USD.JPY has USD as base, so
    acquiring JPY means SELLing it in USD units; a DST.SRC pair would mean
    BUYing in DST units. Reading the symbol avoids assuming a direction.

    qty_src and qty_dst are the two ends of ONE conversion, and only the pair's
    base end is ordered - so both must already carry the funding buffer.
    qty_src is also what an unfilled order reserves in _FX_COMMITTED, on either
    branch, and the in-run HKD pocket estimate reads the ordered qty.

    base_sell_cap: the bot's own BASE_CCY this conversion may sell, from
    fund_from_nonbase's own-pocket source; None (every other caller) keeps the
    outright refusal of BASE_CCY as a source.
    """
    if src == BASE_CCY and not _own_base_sale(qty_src, base_sell_cap):
        # SELLING the base currency is what this bot may not do with money that
        # is not provably its own: the HKD balance is the operator's transfer
        # funding. The one exception is the bot's own stamped pocket, up to the
        # cap it allowed (owner decision 2026-10-26). BUYING HKD is allowed and
        # used - an HK stock settles in HKD, and funding it from USD/JPY/EUR
        # cash is what keeps the order off an HKD margin loan.
        log(f"  !! refusing FX {src}->{dst}: would sell {BASE_CCY}"
            + ("" if base_sell_cap is None else
               f" beyond the bot's own {base_sell_cap:,.0f}"))
        return False
    why = (f"{src}->{dst}, bot's own {BASE_CCY}" if src == BASE_CCY
           else f"{src}->{dst}")
    import ib_orders
    cid, sym = ib_orders.fx_pair_conid(src, dst)
    if not cid or "." not in (sym or ""):
        log(f"  no IB spot pair for {src}/{dst}; cannot fund")
        return False
    base, quote = sym.split(".", 1)
    # The cap is passed only when one was given, so a stub or wrapper written
    # against the old signature keeps working on every other source.
    kw = {} if base_sell_cap is None else {"base_sell_cap": base_sell_cap}
    if base.upper() == src.upper():
        return _fx_order(ib, base, quote, "SELL", qty_src, dry, why,
                         target=dst, src_ccy=src, src_qty=qty_src, **kw)
    if base.upper() == dst.upper():
        return _fx_order(ib, base, quote, "BUY", qty_dst, dry, why,
                         target=dst, src_ccy=src, src_qty=qty_src, **kw)
    log(f"  unexpected pair {sym} for {src}/{dst}; not guessing a side")
    return False


def reserve_working_cash(ib):
    """Reserve cash claimed by orders left working by an EARLIER run.

    _FX_COMMITTED and _FX_PENDING_CCY are process state, cleared at the top of
    every run, so on their own they only ever protected a single run. An order
    accepted but not yet filled does not reduce CashBalance - IB debits it on
    settlement - so without this the next run reads money that is already spoken
    for as free, and spends it twice. Stock buys and conversions both. Three
    cross-run holes follow, and this closes all of them:

      STOCK - run 1 places a USD limit into a shut session; run 2 starts empty,
      reads the undebited balance and funds a different candidate from the same
      dollars. open_syms and pending_buys claim the SYMBOL and a position slot,
      never the cash.

      SOURCE - run 1 leaves a conversion working having claimed 1,847 USD; run 2
      starts empty, sees the full USD balance (an unfilled order debits no
      CashBalance) and spends the same USD again for a different target.

      TARGET - _fx_already_working matches on the PAIR, so a working USD.JPY
      does not stop run 2 converting EUR into JPY. Only _FX_PENDING_CCY carries
      "something is already on its way into JPY", and it was not rebuilt.

    Both sides of the pair are handled. A SELL spends `qty` of the base and
    acquires the quote; a BUY acquires the base and spends the quote, whose
    amount needs the rate - conservative, and far better than the nothing that
    was reserved before. IB quotes EUR.USD and GBP.USD with USD as the QUOTE, so
    funding EUR or GBP out of USD takes the BUY branch: skipping it would have
    left the source unreserved for every European name in the universe.

    Best-effort by design: a pair or rate we cannot resolve reserves nothing
    rather than guessing, and says so in the log.
    """
    try:
        rows = [t for t in ib.openTrades()
                if getattr(t.orderStatus, "status", "") in _WORKING_STATUS]
    except Exception as e:
        log(f"  ! cannot read working orders to reserve cash ({str(e)[:80]})")
        _RESERVE_OK["ok"] = False
        return
    import ib_orders
    unresolved = 0
    for t in rows:
        if getattr(t.contract, "secType", "") != "CASH":
            # A working STOCK buy claims cash exactly as a conversion does, and
            # for the same reason: CashBalance is not debited until settlement.
            # Skipping these left the cross-run half of the very hole the
            # in-run reservation closes - run 1 places a USD limit into a shut
            # session, run 2 starts with an empty registry and funds another
            # candidate from the same dollars. open_syms and pending_buys do
            # not help: they claim the SYMBOL and a position slot, never the
            # money. A SELL is ignored deliberately - unrealised proceeds are
            # not spendable cash.
            if str(getattr(t.order, "action", "") or "").upper() != "BUY":
                continue
            ccy = str(getattr(t.contract, "currency", "") or "").upper()
            px = getattr(t.order, "lmtPrice", None)
            qy = float(getattr(t.order, "totalQuantity", 0) or 0)
            if ccy and px and qy > 0:
                _FX_COMMITTED[ccy] = _FX_COMMITTED.get(ccy, 0.0) + qy * float(px)
            else:
                unresolved += 1
            continue
        base = str(getattr(t.contract, "symbol", "") or "").upper().split(".")[0]
        qty = float(getattr(t.order, "totalQuantity", 0) or 0)
        side = str(getattr(t.order, "action", "") or "").upper()
        if not base or qty <= 0:
            continue
        try:
            quote = ib_orders.fx_quote_ccy(base, getattr(t.contract, "conId", 0))
        except Exception:
            quote = ""
        if side == "SELL":
            source, amount, target = base, qty, quote
        else:                                  # BUY base, paying the quote
            source, target = quote, base
            rate = fx_rate(ib, base, quote) if quote else 0.0
            amount = qty * rate if rate else 0.0
        if source and amount > 0:
            _FX_COMMITTED[source] = _FX_COMMITTED.get(source, 0.0) + amount
        elif not source or amount <= 0:
            unresolved += 1
        if target:
            _FX_PENDING_CCY.add(target)
    _RESERVE_OK["ok"] = not unresolved
    if _FX_COMMITTED:
        log("working orders reserve: "
            + ", ".join(f"{c} {a:,.0f}" for c, a in sorted(_FX_COMMITTED.items())))
    if _FX_PENDING_CCY:
        log(f"conversions already in flight into: {sorted(_FX_PENDING_CCY)}")
    if unresolved:
        log(f"  ! {unresolved} working order(s) could not be priced; the cash "
            f"they claim is NOT reserved this run")


def _spendable(ib, ccy):
    """Cash in <ccy> that is not already promised to a working FX order.

    CashBalance is NOT reduced by an accepted-but-unfilled order - IB debits it
    on settlement, not on acceptance - so the raw balance still shows money a
    pending conversion has spoken for. fund_from_nonbase nets _FX_COMMITTED off
    its candidate SOURCES, but ensure_ccy's "already funded, nothing to do"
    early-out was reading the raw figure, so a stock order could be sized
    against the very cash a conversion was mid-way through spending.
    """
    return cash_by_ccy(ib).get(ccy, 0.0) - _FX_COMMITTED.get(ccy, 0.0)


_EARMARK_RUN = {}      # base-currency earmark, frozen once per run (see run())
_EXC_APPLIED = {}      # what net_liq() actually subtracted, for the publisher
# The bot's own BASE_CCY pocket for THIS run: {"active", "p", "confirmed",
# "anchor"}. p is None whenever earmark.bot_pocket could not confirm stamping,
# and every consumer then falls back to exactly the pre-pocket rule. Swept from
# IB's executions at the start of run(), grown by conversions into BASE_CCY that
# fill in-run, and written to earmark.POCKET_FILE at the end of a live run.
_POCKET_RUN = {}
# This run's merged fills (ledger + VM cache + IB's executions read at the
# start of the run, _sweep_pocket): {"rows": [...], "complete": bool}. V19 reads
# it to tell the bot's own shares from the owner's (_v19_managed).
_RUN_FILLS = {}


def _run_pocket():
    """The in-run pocket, or None outside a run or when it is not known."""
    if not _POCKET_RUN.get("active"):
        return None
    return _POCKET_RUN.get("p")


def _spendable_base(ib, balances=None):
    """BASE_CCY cash an order may actually spend. `balances`: a cash_by_ccy
    answer the caller already read, so one decision costs one ledger read.

    What IB holds, less what a conversion or an unfilled order has already
    claimed, less the operator's earmark. net_liq() keeps the earmark out of
    the NetLiq that sizes positions, so spending it here would contradict that
    - and the earmark IS the money waiting to be transferred out. Capped at the
    balance held, exactly as net_liq() caps it, so a stale marker cannot make
    the spendable figure negative.

    When the bot's stamped pocket P is known, spending is bounded by P as well:
    max(0, min(P, cash - earmark) - committed). The bot spends its own HKD and
    nothing else - not an unmarked pot, not HKD it cannot identify - and the
    earmark no longer hides the bot's own funding, which is what used to make
    the next run convert ANOTHER ~14,500 of USD for money it already held.
    committed is still subtracted exactly once (the double subtraction of
    aabd4a5 is the failure t11 in test_hkd_funding pins).

    INSIDE A RUN WHOSE POCKET IS UNKNOWN this is 0 (owner decision 2026-10-26,
    the reviewer's extra safety): an HK buy spends no HKD that is not provably
    the bot's, and ensure_ccy funds the whole order by conversion instead. The
    old fallback, cash - earmark - committed, handed over every unmarked dollar
    - the operator's pot whenever the marker was 0 or not yet set, HK dividends
    - and bigger slots made that reach further. Outside a run (tests, one-off
    tools: no pocket was swept at all) the old formula still applies.
    """
    cash = (balances if balances is not None else cash_by_ccy(ib)).get(BASE_CCY, 0.0)
    committed = _FX_COMMITTED.get(BASE_CCY, 0.0)
    exc = _EARMARK_RUN.get("base")
    pocket = _run_pocket()
    if pocket is not None:
        if exc is None:
            exc = min(earmark.exclusion(cash, pocket), max(0.0, cash - committed))
        return max(0.0, min(pocket, cash - exc) - committed)
    if _POCKET_RUN.get("active"):
        return 0.0                 # a run, pocket unknown: nothing provably the bot's
    if exc is None:
        # Outside a run (tests, one-off tools): derive it live.
        exc = min(earmark.effective(cash, persist=False),
                  max(0.0, cash - committed))
    # The cap is taken against cash that is NOT already claimed, and the result
    # is clamped. Capping against the RAW balance double-counted every dollar a
    # working order had claimed - once inside the cap, once as the reservation -
    # so with a marker above the HKD held this returned a NEGATIVE number, and
    # ensure_ccy's `short = need - have` then asked to convert need PLUS the
    # committed amount. On the live balances that was ~3,652 of 4,558 USD turned
    # into HKD the mandate does not allow selling back.
    return max(0.0, cash - exc - committed)


def _own_base_spendable(ib, balances=None):
    """The bot's OWN BASE_CCY that may be SOLD to fund a non-HKD order, or 0.0.

    The narrow source of the owner's HKD decision (2026-10-26) - never
    FX_CONVERT=1, never _spendable_base's fallback. 0.0 unless ALL of these hold:
      - OWN_BASE_FUND is on;
      - the in-run pocket P is known (_run_pocket: anchor set, stamping
        confirmed, no canary, no coverage gap, executions read complete);
      - the earmark is frozen for this run (_EARMARK_RUN), so the operator's
        marked money is out of H before anything is sold;
      - reserve_working_cash read the order book and priced every working order
        (_RESERVE_OK), so no unreserved HKD claim can be sold from under it.
    Then: min(P, H - frozen earmark) - committed x BASE_FUND_BUFFER - margin.
    committed is the HKD working HK buys (and unfilled own sales) already claim;
    the buffer is their stamp duty and fee headroom, which the limit x qty
    reservation does not include. OWN_BASE_MARGIN covers fees, levies and
    interest booked outside executions, which lower H but not P (earmark.py's
    one unsafe residue) - selling all of P would take that much of the pot.
    """
    if not OWN_BASE_FUND:
        return 0.0
    pocket = _run_pocket()
    exc = _EARMARK_RUN.get("base")
    if pocket is None or exc is None or _RESERVE_OK.get("ok") is not True:
        return 0.0
    bal = balances if balances is not None else cash_by_ccy(ib)
    cash = float(bal.get(BASE_CCY, 0.0) or 0.0)
    committed = _FX_COMMITTED.get(BASE_CCY, 0.0)
    own = (min(float(pocket), cash - exc) - committed * BASE_FUND_BUFFER
           - OWN_BASE_MARGIN)
    return max(0.0, own) if own == own else 0.0


def _free_cash_base(ib):
    """(free cash in BASE_CCY, parts for the log): what this run divides over its
    free slots - the entry sizing since 2026-10-26 (owner decision; it was
    NetLiq / TARGET_POSITIONS). run() calls it ONCE, after the exits, after
    reserve_working_cash and the earmark freeze, and only when free > 0.

    Every currency's balance net of _FX_COMMITTED - working orders' and this
    run's reservations, so VLO's claimed USD is not counted twice - valued at
    fx_rate (a remembered weekend rate is fine: this only sizes). Left out:
      - SIZING_SKIP_CCY (GBP, the owner's pass-through money);
      - BASE_CCY, except the bot's own HKD (_own_base_spendable: 0 whenever
        the pocket is unknown, so the earmark and an unmarked pot never count)
        and a net HKD DEBIT, which is owed and counts against;
      - a positive balance with no rate - never valued at 1.0.
    A NEGATIVE balance with no rate RAISES: a debt of unknown size cannot be
    left out, and the caller then places no entries this run. A parked SGOV
    holding is not counted: parking is shadow-only, so none is the bot's.
    """
    bal = cash_by_ccy(ib)
    total, parts = 0.0, []
    # Every currency held OR claimed: a working order in a currency the account
    # holds none of is still money it will owe when it fills.
    for c in sorted({str(k).upper() for k in bal} | set(_FX_COMMITTED)):
        if c in SIZING_SKIP_CCY:
            continue
        net = float(bal.get(c, 0.0) or 0.0) - _FX_COMMITTED.get(c, 0.0)
        if c == BASE_CCY:
            if net < 0:
                total += net
                parts.append(f"{c} owed {net:,.0f}")
            continue
        if abs(net) < 0.5:
            continue
        r = fx_rate(ib, c, BASE_CCY)
        if not r or r != r or r <= 0:
            if net < 0:
                raise ValueError(f"{c} {net:,.0f} is owed and there is no "
                                 f"{c}/{BASE_CCY} rate to value it")
            log(f"  sizing: {c} {net:,.0f} left out - no {c}/{BASE_CCY} rate")
            continue
        total += net * r
        parts.append(f"{c} {net * r:,.0f}")
    own = _own_base_spendable(ib, bal)
    if own > 0:
        total += own
        parts.append(f"own {BASE_CCY} {own:,.0f}")
    if total != total:
        raise ValueError("free cash is not a number")
    return max(0.0, total), parts


def _fundable_base(ib, ccy, rate):
    """What ONE funding pass could pay for an order in <ccy>, in BASE_CCY.

    The cash already in <ccy> (net of reservations), plus the single largest
    other source fund_from_nonbase could convert, divided by its buffer (and a
    hair for the live rate differing from the sizing rate). One source, because
    fund_from_nonbase never pools two: free cash split over USD, JPY and EUR can
    size a slot that no single conversion pays for, and that order would then
    fail funding on every run (live_sim.py ensure() clamps the same way, without
    the hold). "Largest" means most payable after IB's hold on a BUY-side pair
    (_fx_payable_base), the same sum fund_from_nonbase checks: left out, the last
    slot's order asked for a conversion IB refuses, and the slot went to the next
    name (SAP.DE, 2026-11-03). No source at all while a conversion into <ccy> is
    already working - that run gets no second one. Raises on a read error; the
    caller skips the candidate.
    """
    bal = cash_by_ccy(ib)
    if ccy == BASE_CCY:
        own, buf = _spendable_base(ib, bal), BASE_FUND_BUFFER
    else:
        own = (float(bal.get(ccy, 0.0) or 0.0) - _FX_COMMITTED.get(ccy, 0.0)) * rate
        buf = 1.02
    best = 0.0
    if ccy not in _FX_PENDING_CCY:
        for c, amt in bal.items():
            c = str(c).upper()
            if c in (ccy, BASE_CCY):
                continue
            have = float(amt) - _FX_COMMITTED.get(c, 0.0)
            if have <= 0:
                continue
            r = fx_rate(ib, c, BASE_CCY)
            if r and r == r and r > 0:
                best = max(best, _fx_payable_base(c, ccy, have * r))
        if ccy != BASE_CCY:
            best = max(best, _fx_payable_base(BASE_CCY, ccy,
                                              _own_base_spendable(ib, bal)))
    return own + best / (buf * 1.0002)


def ensure_ccy(ib, ccy, need_base, dry):
    """Make sure enough <ccy> cash exists for a purchase worth ~need_base (BASE_CCY).

    Returns True when the buy may proceed - the cash is there, or a conversion
    FILLED, or funding is IB's job because the bot's own FX is switched off.
    Returns False when the money is not in the account, and the caller MUST skip
    the order.

    That return value used to not exist: every path fell out as None and the
    caller placed the order regardless, on the docstring's claim that "an
    under-funded stock order is rejected by IB". That is not true of a margin
    account - IB fills it and settles the deficit itself, which on this account
    means reaching the HKD the mandate forbids selling. Board review caught the
    whole filled-only chain dead-ending here, one call short of the leg that
    actually spends money.
    """
    if ccy == BASE_CCY:
        # A Hong Kong stock settles in HKD - the base currency - and this line
        # used to return True without looking at the balance at all: the one
        # currency with no funding check, written when the HKD balance was
        # large. It is 7. IB does not convert other balances to cover the
        # shortfall; it books a NEGATIVE HKD balance and charges HKD margin
        # interest (IBKR's own worked example carries long EUR and short USD
        # side by side). So fund the order first.
        #
        # Nothing on this path sells HKD: fund_from_nonbase offers the bot's
        # own HKD only to a NON-HKD target, and without that source's cap
        # _fx_order_pair and _fx_order each refuse any order that sells it.
        # The mandate - never out of HKD that is not provably the bot's; into
        # it is fine, and cheaper than borrowing it. With the pocket unknown,
        # _spendable_base is 0 here, so the whole order is bought by conversion
        # rather than spending HKD that may be the operator's.
        #
        # Guarded like the two branches below, which this one was written
        # without. Every read here is a fresh Web API call - the ledger behind
        # _spendable_base and fund_from_nonbase, iserver/currency/pairs behind
        # _fx_order_pair - and each raises on a transient 500 or timeout.
        # Unguarded, that exception left run() after an earlier entry had
        # already been SENT and before state.json was saved: the filled
        # position had no state['map'] entry, so the exit loop skipped it
        # silently on every later run - no trailing, regime or time stop.
        # Skipping this one candidate is the whole cost. Nothing is left half
        # converted: the calls that send and poll an FX order swallow their own
        # errors, and fund_from_nonbase stops at the first conversion that is
        # accepted, so an exception can only follow a read or a refused order.
        try:
            have = _spendable_base(ib)
            if have >= need_base:
                return True
            short = need_base - have
            log(f"  {BASE_CCY} short {short:,.0f} for this order (have "
                f"{have:,.0f}, need {need_base:,.0f}) — buying it from "
                f"non-{BASE_CCY} cash")
            return fund_from_nonbase(ib, BASE_CCY, short, dry,
                                     buffer=BASE_FUND_BUFFER)
        except Exception as e:
            log(f"  ! {BASE_CCY} funding skipped ({str(e)[:120]}); skipping "
                f"rather than under-funding")
            return False
    if not FX_CONVERT:
        if not FX_FUND_NONBASE:
            log(f"  bot FX off — no {BASE_CCY} conversion; {ccy} buy uses existing "
                f"cash / IB auto-funding from non-{BASE_CCY} balances")
            return True          # deliberate: IB funds it, as configured
        try:
            rate = fx_rate(ib, ccy, BASE_CCY)
            if not rate:
                log(f"  ! no {ccy}/{BASE_CCY} rate; cannot size {ccy} funding")
                return False
            need_ccy = need_base / rate
            have = _spendable(ib, ccy)
            if have >= need_ccy:
                return True                  # already funded, nothing to do
            return fund_from_nonbase(ib, ccy, (need_ccy - have), dry)
        except Exception as e:
            log(f"  ! {ccy} funding skipped ({e})")
            return False
    try:
        rate = fx_rate(ib, ccy, BASE_CCY)         # BASE per 1 ccy
        if not rate:
            log(f"  ! no {ccy}/{BASE_CCY} rate; cannot fund {ccy}")
            return False
        need_ccy = need_base / rate
        have = _spendable(ib, ccy)
        if have >= need_ccy:
            return True
        if (ccy, BASE_CCY) in _STALE_RATES:
            # Review 2026-09-16: convert_into's USD-cross leg asks
            # fx_rate_live(USD, USD), which is always 1.0, so a shut market
            # sailed past it and sent a market order sized on memory.
            log(f"  no live {ccy}/{BASE_CCY} rate (FX market shut?); not "
                f"converting on a remembered rate")
            return False
        short = (need_ccy - have) * 1.02          # small buffer for slippage/fees
        if not convert_into(ib, ccy, short, dry):
            log(f"  ! no FX path {BASE_CCY}->{ccy}; skipping rather than under-funding")
            return False
        return True
    except Exception as e:
        log(f"  ! FX funding skipped ({e}); skipping rather than under-funding")
        return False


# ---------------- dashboard state publishing ----------------
PARTS_FRESH_S = 2 * 3600     # one missed hourly publish still counts as the close

# The trading rules the last LIVE trading run actually ran with, published into
# data/bot_state.json as "config" so they can be checked from the phone without
# VM access (owner's reviewer, 2026-10-26). Set by run(); a publish without a
# trading run (publish_only, and publish_web.py every hour) carries the
# previous "config" over unchanged - their processes may well have a different
# environment from the trading line, so their own view would prove nothing.
_RUN_CONFIG = {}
# The environment variables a cron line could set to change a trading rule.
# Their RAW values are published when set, and only these names - so a leftover
# MAX_ORDER_BASE or DAILY_LOSS_KILL on the VM shows up instead of silently
# overriding the code. Nothing secret is in this list; keep it that way.
CONFIG_ENV_VARS = ("TARGET_POSITIONS", "MAX_ORDER_BASE", "DAILY_LOSS_KILL",
                   "LIMIT_BUFFER", "FX_CONVERT", "FX_FUND_NONBASE",
                   "BASE_FUND_BUFFER", "HK_ENABLED", "MAX_HOLD_BARS",
                   "IB_BASE_CCY", "IB_BACKEND", "CONFIRM_FIRST", "SIGNALS_URL",
                   "EXCLUDED_CASH")
_COMMIT = {}


def _code_commit():
    """The checked-out commit of this code (12 hex chars), or None. Asked once
    per process; a failure - no git, not a checkout (the test export) - is None."""
    if "c" not in _COMMIT:
        _COMMIT["c"] = None
        try:
            import subprocess
            r = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent),
                                "rev-parse", "--short=12", "HEAD"],
                               capture_output=True, text=True, timeout=10)
            out = (r.stdout or "").strip()
            if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{7,40}", out):
                _COMMIT["c"] = out
        except Exception:
            pass
    return _COMMIT["c"]


def effective_config(dry=False):
    """The trading rules as they are IN EFFECT in this process - code defaults
    with any environment override applied, read at call time. Never raises."""
    try:
        from datetime import datetime, timezone
        cfg = {
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "dry": bool(dry),
            "commit": _code_commit(),
            "target_positions": TARGET_POSITIONS,
            "sizing": "free_cash/free_slots",
            "max_order_base": MAX_ORDER_BASE,
            "entry_move_max": ENTRY_MOVE_MAX,
            "limit_buffer": LIMIT_BUFFER,
            "kill_switch": "on" if KILL_SWITCH else "off",
            "daily_loss_kill": DAILY_LOSS_KILL,
            "fx_convert": bool(FX_CONVERT),
            "fx_fund_nonbase": bool(FX_FUND_NONBASE),
            "own_hkd_funding": bool(OWN_BASE_FUND),
            "base_fund_buffer": BASE_FUND_BUFFER,
            "ib_fx_buy_hold": IB_FX_BUY_HOLD,
            "hk_enabled": bool(HK_ENABLED),
            "max_hold_bars": MAX_HOLD_BARS,
            "crypto_entries": "blocked",
            "entry_order": "tier, then score, then 90-day momentum",
            "park_mode": PARK_MODE,
            "park_symbol": PARK_SYMBOL,
            "market_filter": market_filter_mode(),
            "kill_switch_shadow": ks_shadow_config(),
            "base_ccy": BASE_CCY,
            "env": {k: str(os.environ[k])[:80] for k in CONFIG_ENV_VARS
                    if k in os.environ},
            # The trading model (2026-12-15): the dashboard's Actions tab and
            # headline key on this. Additive: every key above keeps its meaning
            # for D3+E1, which is what they describe.
            "live_model": live_model(),
            "v19_plan": ("live" if live_model() == "V19" else v19_plan_mode()),
            "v19_unwind_on_rollback": bool(V19_UNWIND_ON_ROLLBACK),
        }
        if live_model() == "V19":
            cfg.update({"sizing": "V19 target weight x trading NAV",
                        "v19_order_cap": f"planned value x {1.0 + LIMIT_BUFFER:g} x {V19_ORDER_SLACK:g}",
                        "v19_preflight": "IB what-if on every planned buy first" if V19_PREFLIGHT else "off",
                        "crypto_entries": "blocked, except " + ", ".join(sorted(V19_CRYPTO_ETFS)),
                        "park_mode": "off"})
        return cfg
    except Exception as e:                      # a report must never cost a run
        return {"error": str(e)[:120]}


def _publisher_row_stands(series, parts_path, today, exc=0, now=None):
    """True when today's NetLiq row is the hourly publisher's own, with a recent
    breakdown behind it - so this run must not overwrite it.

    The P&L Calendar breaks each day down from data/day_parts.json, which only
    publish_web writes (the day's last at 23:25 UTC), beside the same NetLiq it
    puts in netliq_history. This run publishes at 23:35 and used to overwrite
    that NetLiq with its own reading ten minutes later, so a day's total and its
    breakdown came from two moments and whatever the account moved in between
    showed as "unexplained" - -567 HKD on 2026-10-08 and +549 the next day.
    The row must also have been netted by the same earmark as this run's
    reading (`exc`): a publisher working from a lagging pocket file can
    over-exclude, and this run's fresher figure must then replace it, as before.
    Anything else - no row today, no breakdown, one that does not match or is
    more than PARTS_FRESH_S old, a file that cannot be read - is False: write
    ours exactly as before. Never raises.
    """
    from datetime import datetime, timezone
    try:
        mine = [e for e in series if isinstance(e, dict) and e.get("d") == today]
        if len(mine) != 1:
            return False
        row = json.loads(Path(parts_path).read_text()).get("days", {}).get(today)
        if not isinstance(row, dict):
            return False
        if round(float(row["nl"])) != round(float(mine[0]["nl"])):
            return False              # not the reading that row was taken with
        if not (round(float(row.get("exc") or 0)) == round(float(mine[0].get("exc") or 0))
                == round(float(exc or 0))):
            return False              # netted by a different earmark than ours
        taken = datetime.strptime(str(row["ts"]), "%Y-%m-%dT%H:%M:%SZ") \
                        .replace(tzinfo=timezone.utc)
        age = ((now or datetime.now(timezone.utc)) - taken).total_seconds()
        return 0 <= age <= PARTS_FRESH_S
    except Exception:
        return False


def publish_state(ib, state, nl):
    """Write data/bot_state.json into the repo clone and push it (best-effort),
    so the phone dashboard shows live bot positions/history automatically."""
    try:
        import subprocess
        from datetime import datetime, timezone
        repo = Path(__file__).resolve().parent.parent      # .../multi-product-signals
        out = repo / "data" / "bot_state.json"
        prev = {}
        if out.exists():
            try:
                prev = json.loads(out.read_text())
            except Exception:
                prev = {}
        smap = state.get("map", {})
        poss = []
        for p in ib.positions():
            if not p.position:
                continue
            if getattr(p.contract, "secType", "") == "CASH":
                continue                      # FX pairs are cash, not investments
            ysym = smap.get(p.contract.symbol, p.contract.symbol)
            st = state.get("pos", {}).get(ysym, {})
            # V19 mode shows V19's stop for a holding the book carries one for
            # (v19_stop); D3E1 mode always the D3+E1 stop, as before.
            stop = (st.get("v19_stop") if live_model() == "V19"
                    and st.get("v19_stop") is not None else st.get("stop"))
            row = {"symbol": ysym, "ib_symbol": p.contract.symbol,
                   "qty": p.position, "avg_cost": round(p.avgCost, 4),
                   "ccy": p.contract.currency,
                   "entry": st.get("entry"), "stop": stop}
            if st.get("model"):
                row["model"] = st.get("model")        # "V19": bought by a V19 run
            poss.append(row)
        cash_raw = cash_by_ccy(ib)
        cash = {k: round(v) for k, v in cash_raw.items() if abs(v) >= 1}
        # Scrubbed on EVERY write, old rows included. This file is public, and
        # 9 rows from 2026-09-01..03 carry the live account number inside
        # "POST iserver/account/<acct>/orders failed" errors. ib_orders now
        # redacts at the source; rewriting the carried-over rows is the only
        # thing that cleans the ones already published (git history is left
        # alone on purpose).
        import ib_web
        act = ib_web.scrub((prev.get("activity") or []) + PLACED)
        # Must reproduce net_liq()'s cap EXACTLY. The field's contract is "how
        # much of `cash` is already netted out of `netliq`", and net_liq() nets
        # out min(marker, base-ccy cash held) - not the raw marker. Publishing
        # the raw marker made the same JSON object carry a capped netliq beside
        # an uncapped exclusion, so the dashboard captioned "excl. 18,559 HKD
        # cash" on a day the money had been withdrawn and only 4 was excluded,
        # and the caption flipped every time the other publisher ran.
        # The figure net_liq() actually applied to THIS netliq. Recomputing it
        # here re-read the marker and the balance at the END of the run - after
        # the bot may have bought HKD to fund an entry - so the file carried a
        # netliq and an excluded_cash describing different moments, and the
        # dashboard (which now treats netliq as "everything but the earmark")
        # captioned one against the other.
        exc_pub = _EXC_APPLIED.get("base")
        bot_pub = _EXC_APPLIED.get("bot")
        if exc_pub is None:
            exc_pub, bot_pub = earmark.publisher_exclusion(
                float(cash_raw.get(BASE_CCY, 0) or 0))
        # NOTE: an earlier revision published base_for_orders here so the page
        # could keep order-funding HKD inside net worth. It is gone on purpose:
        # publish_web.py writes this same file every hour and never emitted the
        # field, so it vanished within 50 minutes - inert for exactly the
        # overnight window it existed for. The page now applies ONE exclusion,
        # the earmark, which both publishers already net out of `netliq`, so
        # funding HKD is inside net worth by construction and no field is needed.
        snap = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "netliq": round(nl), "base_ccy": BASE_CCY, "cash": cash,
                "excluded_cash": round(exc_pub),
                # The operator's RAW number, for display only. Never read as the
                # exclusion - publishing the raw marker AS excluded_cash is what
                # once made the caption flip between publishers. Without it a
                # marker above the HKD held is invisible: the card shows
                # "Earmarked = HKD balance" and gives no prompt to clear it.
                "earmark_marker": round(earmark.marker()),
                # The bot's own HKD that netliq's exclusion left in the pool
                # (earmark.bot_share), or null when the stamped pocket is not
                # known and the plain cap applied. The dashboard shows it and
                # stops claiming a stale marker also excludes bot funding. A
                # MISSING key (an older publisher) must keep today's page.
                "earmark_bot_hkd": (None if bot_pub is None else round(bot_pub)),
                "positions": poss, "activity": act[-100:]}
        # The rules the last live trading run ran with (see _RUN_CONFIG): this
        # run's own when it is one, else the previous file's, carried over.
        # publish_web.py carries it the same way, so it survives the hourly
        # publish. Additive: a page that does not read it is unaffected.
        cfg = dict(_RUN_CONFIG) if _RUN_CONFIG else prev.get("config")
        if isinstance(cfg, dict):
            snap["config"] = cfg
        # The market filter's shadow record (see MARKET_FILTER): this run's
        # mode and the index rows it read, plus the rolling would-have-skipped
        # list state.json keeps across runs - or, with no trading run here, the
        # previous file's block carried over, as "config" is. Additive.
        mf = _market_filter_block(state, prev)
        if isinstance(mf, dict):
            snap["market_filter"] = mf
        # The timed kill switch's shadow view (see KS_SHADOW): this trading
        # run's, or the previous file's carried over, as "market_filter" is.
        ks = _ks_shadow_block(prev)
        if isinstance(ks, dict):
            snap["kill_switch_shadow"] = ks
        # The V19 plan of this trading run - the dry run's in D3E1 mode, the
        # traded one in V19 mode - or the previous file's, carried over.
        v19 = _v19_block(prev)
        if isinstance(v19, dict):
            snap["v19"] = v19
        out.write_text(json.dumps(snap, indent=1))
        # Sanitized public copies of the VM-only records (the orders ledger and
        # state.json) and History's permanent rows: every activity row ever
        # published, not just the last 100 above (records_mirror.py, owner's
        # approval 2026-12-16). The FULL list goes in, before the cut. Record-
        # keeping only, after every decision of the run; never raises, and
        # returns the files that exist, for the commit below.
        mirrored = []
        try:
            import records_mirror
            mirrored = records_mirror.publish(repo, activity=act, log=log)
        except Exception as e:
            log(f"  note: records mirror skipped ({e})")
        # Where each cut-loss has been, so the holding's chart shows WHEN the bot
        # raised it rather than one flat line. Changes only. Guarded on its own,
        # like the fills/dividend/tax steps below: a chart must never cost a
        # publish. Imported here, not at module level: a suite that imports
        # ib_bot without testenv must not pull in more paths.
        try:
            import stop_history
            stop_history.update(out.parent / "stop_history.json", poss, log)
        except Exception as e:
            log(f"  note: cut-loss history skipped ({e})")
        # daily NetLiq history for the dashboard's P&L Calendar: upsert TODAY's
        # (UTC) entry with the latest netliq - unless the hourly publisher's row
        # for today should stand (see _publisher_row_stands). Deposits and
        # withdrawals must be added to "flows" by hand (see execution/README.md)
        # so the calendar shows TRADING P&L, not cash movements.
        try:
            hist_p = out.parent / "netliq_history.json"
            hist = {"series": [], "flows": []}
            if hist_p.exists():
                # an UNREADABLE file must be left in place for human repair —
                # falling through to the rewrite would silently destroy the
                # backfilled series and the hand-entered flows, then push the
                # wipe (board finding 2026-08-06). Raise into the outer handler.
                hist = json.loads(hist_p.read_text())
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            ser = list(hist.get("series", []))
            if _publisher_row_stands(ser, out.parent / "day_parts.json", today,
                                     exc=exc_pub):
                log("  netliq history: today's row is the hourly publisher's, with "
                    "its breakdown behind it - left as it is")
            else:
                ser = [e for e in ser if e.get("d") != today]
                # "exc": the earmark THIS netliq was netted by (see exc_pub
                # above), so a reader chaining the series can tell an earmark
                # step from a trading gain. Additive - every older row reads 0.
                ser.append({"d": today, "nl": round(nl), "exc": round(exc_pub or 0)})
            hist["series"] = sorted(ser, key=lambda e: e["d"])
            tmp = hist_p.with_suffix(".json.tmp")     # atomic: no torn writes
            tmp.write_text(json.dumps(hist, indent=1))
            os.replace(tmp, hist_p)
        except Exception as e:
            log(f"  !! netliq history NOT updated ({e}) — fix data/"
                f"netliq_history.json by hand (validate with python -m "
                f"json.tool); existing file left untouched")
            if not hist_p.exists():
                hist_p.touch()             # git add must not break the publish
        # tax pipeline: sweep today's executions into the fills ledger, then
        # regenerate the UK CGT report the dashboard's Tax mode reads.
        # three independent stages: a fills-sweep failure must not stop the
        # dividend sweep, and neither may stop the report rebuild
        try:
            import fills_capture
            # live only: a remembered rate is days old, and a missing one is
            # flagged rate_missing for uk_cgt instead of valuing the fill wrongly
            fills_capture.capture(ib, lambda ccy: fx_rate_live(ib, ccy, "GBP"))
        except Exception as e:
            log(f"  note: fills sweep skipped ({e})")
        try:
            import flex_dividends
            flex_dividends.capture_if_configured()   # no-op until /root/flex.conf
        except Exception as e:
            log(f"  note: dividend sweep skipped ({e})")
        try:
            import uk_cgt
            uk_cgt.build_report()
        except Exception as e:
            log(f"  note: tax report build skipped ({e})")
        div_ledger = out.parent / "dividends_ledger.jsonl"
        if not div_ledger.exists():
            div_ledger.touch()        # git add fails on a missing pathspec
        stops_file = out.parent / "stop_history.json"
        if not stops_file.exists():
            stops_file.write_text('{"updated": null, "stops": {}}')   # same trap
        accr_file = out.parent / "accruals.json"
        add_accr = ["data/accruals.json"] if accr_file.exists() else []
        for cmd in (["add", "data/bot_state.json", "data/fills_ledger.jsonl",
                     "data/tax_report.json", "data/dividends_ledger.jsonl",
                     "data/netliq_history.json", "data/stop_history.json"] + add_accr + mirrored,
                    ["-c", "user.email=bot@vm", "-c", "user.name=ib-bot",
                     "commit", "-m", "bot: state update [skip ci]"]):
            r = subprocess.run(["git", "-C", str(repo)] + cmd,
                               capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                log(f"  note: state publish '{cmd[0] if cmd[0] != '-c' else 'commit'}'"
                    f" skipped ({(r.stderr or r.stdout).strip()[:90]})")
                break
        else:
            # Not a bare push: a push refused because origin moved (an operator
            # deploy since the :25 reset) left this run's PLACED/REJECTED/HALT
            # rows in a local commit the next reset threw away for good.
            # gitpush replays it onto origin and retries, and never leaves the
            # checkout mid-rebase (board review 2026-09-21). It logs why it fails.
            import gitpush
            if gitpush.push_with_retry(repo, log, attempts=3, timeout=60):
                log("  bot state published to dashboard")
    except Exception as e:
        log(f"  note: state publish skipped ({e})")


# ---------------- zombie-gateway self-heal ----------------
_ZOMBIE_MARKER = Path("/tmp/mps_zombie_kill")
try:
    ZOMBIE_COOLDOWN_H = float(os.environ.get("ZOMBIE_COOLDOWN_H", "3"))
except ValueError:                       # malformed env must not kill every run
    ZOMBIE_COOLDOWN_H = 3.0


def connect_or_heal(ib, client_id, timeout):
    """ib.connect with zombie-gateway detection. The failure seen 2026-08-01
    17:20Z and again 2026-08-02 11:20Z: the gateway's port keeps accepting TCP
    while its API session is dead, so ensure_gateway's port check passes and
    the outage is silent for hours until a human intervenes.
    Signature = connect TIMES OUT while the port still accepts TCP (a downed
    gateway raises ConnectionRefused instead, which the watchdog already
    handles). On the signature: kill java so ensure_gateway's 15-min cron
    relaunches with a fresh login — 2FA push in waking hours; its existing
    night hold (23:30-07:00 London) defers overnight, unchanged. Rate-limited
    to one kill per ZOMBIE_COOLDOWN_H so an IB-side outage cannot cause
    kill/2FA spam. Always re-raises: a failed connect NEVER trades/publishes."""
    try:
        ib.connect(HOST, PORT, clientId=client_id, timeout=timeout)
        return
    except Exception as e:
        if not isinstance(e, TimeoutError):        # asyncio.TimeoutError == TimeoutError (3.11+)
            raise                                  # (live tracebacks 08-01/08-02 were TimeoutError)
        import socket, subprocess, time
        try:
            with socket.create_connection((HOST, PORT), timeout=3):
                port_accepts = True
        except OSError:
            port_accepts = False
        if not port_accepts:
            raise                                  # plain down — watchdog's job
        # SIBLING GUARD (board 2026-08-02): the crontab was then read as having
        # a 09:00 UTC weekday run beside the 10:00 London catch-up (09:00 UTC
        # in summer, 10:00 UTC in winter), so on BST Mondays the two fired
        # simultaneously with the same clientId; the loser's duplicate-clientId
        # timeout is indistinguishable from a zombie while the gateway healthily
        # serves the winner. Never kill when another ib_bot is alive; if we
        # cannot tell, do not kill. (The 2026-09-22 and 2026-10-27 readings show
        # one catch-up only; the guard is fail-safe and stays.)
        sibling = True                             # fail-safe default: no kill
        try:
            out = subprocess.run(["pgrep", "-fc", "ib_bot.py"],
                                 capture_output=True, text=True, timeout=10)
            sibling = int((out.stdout or "0").strip() or 0) > 1
        except Exception:
            pass
        if sibling:
            log("!! connect timeout but a sibling ib_bot.py is running — "
                "likely clientId collision, NOT a zombie; not killing")
            raise
        # NIGHT GUARD: 23:00-07:00 London a kill buys nothing — the relaunch
        # is night-held to 07:00 anyway — while IB's nightly server resets
        # (~03:45-05:45 UTC) can stall healthy connects. Defer to daytime.
        night = False
        try:
            from zoneinfo import ZoneInfo
            from datetime import datetime
            h = datetime.now(ZoneInfo("Europe/London")).hour
            night = h >= 23 or h < 7
        except Exception:
            pass                                   # tz unavailable -> treat as day
        if night:
            log("!! ZOMBIE signature in the night window — deferring to "
                "daytime detection (relaunch would be night-held anyway)")
            raise
        try:
            recent = (time.time() - _ZOMBIE_MARKER.stat().st_mtime) \
                < ZOMBIE_COOLDOWN_H * 3600
        except OSError:
            recent = False
        if recent:
            log("!! ZOMBIE GATEWAY again within cooldown — not re-killing")
            raise
        log(f"!! ZOMBIE GATEWAY: port {PORT} accepts TCP but the API connect "
            f"timed out — killing java; ensure_gateway will relaunch with a "
            f"fresh login (2FA push follows in waking hours)")
        try:
            subprocess.run(["pkill", "-9", "java"], timeout=10)
            _ZOMBIE_MARKER.touch()                 # cooldown only on a real kill
        except Exception as ke:
            log(f"!! zombie heal failed ({ke}) — manual restart needed")
        raise


# ---------------- unfinished-exit alerts (ALERT-ONLY) ----------------
# Nothing in this section may influence whether, when or how an order is placed.
# The exit loop hands it facts it has already decided on; it hands nothing back.
#
# Why a second file next to state.json rather than a field in it: state.json is
# read by the trading logic, and "an exit was owed" is exactly the kind of fact a
# later edit would start acting on - re-sending a lapsed exit is an operator
# decision (it changes what trades), not an alerting one. This file is read by
# nothing but _exit_alerts_*.
#
# What it catches that a REJECTED row cannot: the verdict is read ONCE, ~3 s after
# sending. An exit IB accepted and then let expire or cancelled stays 'sent'
# forever, and a refused exit whose rule stops firing is never re-sent and never
# mentioned again - XYZ, refused at 09-01 23:35 and 09-02 09:00, still held 22
# shares with a dead stop on 09-16.
EXIT_ATTEMPTS = Path(os.environ.get("MPS_EXIT_ATTEMPTS", "/root/exit_attempts.json"))


def _utc_minute():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _alert(fn, *a, **k):
    """Run alert-side bookkeeping. An alert that fails costs an alert, never a
    run: an exception here would skip the remaining exits, every entry, and
    save_state/publish_state with them."""
    try:
        return fn(*a, **k)
    except Exception as e:
        try:
            log(f"  note: alert bookkeeping skipped ({str(e)[:100]})")
        except Exception:
            pass
        return None


def _load_exit_attempts():
    try:
        book = json.loads(EXIT_ATTEMPTS.read_text(encoding="utf-8"))
        return book if isinstance(book, dict) else {}
    except Exception:
        return {}


def _save_exit_attempts(book):
    try:
        tmp = EXIT_ATTEMPTS.with_name(EXIT_ATTEMPTS.name + ".tmp")
        tmp.write_text(json.dumps(book, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, EXIT_ATTEMPTS)
    except Exception as e:
        log(f"  note: exit-attempts memo not saved ({str(e)[:80]})")


def _exit_alerts_open(held, state):
    """Before the exit loop: forget what is no longer held, return the memo.

    A symbol that is gone was sold - by the bot's exit, by hand, or by a fill -
    so its record and its refusal episode are closed quietly."""
    smap = state.get("map", {}) or {}
    held_ysyms = set(held) | {smap.get(s, s) for s in held}
    alerts.clear_episodes(held_ysyms)
    memo = _load_exit_attempts()
    gone = [y for y in memo if y not in held_ysyms]
    for y in gone:
        del memo[y]
    if gone:
        _save_exit_attempts(memo)
    return memo


def _exit_alerts_sent(memo, ysym, held_qty, reason, status, run_stamp):
    """After a live exit place(): alert on a refusal or an earlier exit that
    did not finish, then record this attempt for the next run to check."""
    if status is None:
        return                         # nothing reached IB (declined at confirm)
    prev = memo.get(ysym) if isinstance(memo.get(ysym), dict) else None
    # place() appended this order's row just before returning; it carries IB's
    # error text, which the return value does not.
    row = PLACED[-1] if PLACED else {}
    if row.get("action") != "SELL" or row.get("reason") != reason:
        row = {}                       # not this order's row; use what we know
    if status == "REJECTED":
        # A refusal this run speaks for itself - no "did not complete" on top.
        alerts.exit_refused(ysym, row.get("qty", held_qty), reason,
                            row.get("error", ""), run_stamp)
    elif prev and prev.get("status") == "sent":
        # Not in open_syms (the loop skips a symbol with a working order), still
        # held, and re-sent: the previous accepted exit expired, was cancelled,
        # or filled only in part.
        alerts.enqueue(
            f"exit-unfinished-{ysym}-{run_stamp}",
            f"⚠️ {ysym}: the exit IB accepted at {prev.get('time')} "
            f"({prev.get('reason')}) did not complete - {held_qty} still held. "
            f"It expired or was cancelled unfilled, or filled only in part. "
            f"This run sent a new exit ({status}).")
    memo[ysym] = {"time": row.get("time") or _utc_minute(),
                  "status": status, "qty": held_qty, "reason": reason}
    _save_exit_attempts(memo)


def _exit_alerts_not_firing(memo, ysym, held_qty, run_stamp):
    """The exit rule did not fire this run for a symbol with an exit on record.

    Still held and no working order, so that exit never completed - and nothing
    will re-send it now that its condition has cleared. The bot keeps the
    position; whether to sell anyway is the operator's call."""
    prev = memo.get(ysym)
    if not isinstance(prev, dict):
        return
    queued = alerts.enqueue(
        f"exit-lapsed-{ysym}-{run_stamp}",
        f"⚠️ {ysym}: the exit from {prev.get('time')} ({prev.get('status')}, "
        f"{prev.get('reason')}) never completed, and its condition has cleared. "
        f"The bot is keeping the position ({held_qty} held) and will not "
        f"re-send it. Sell by hand if you still want out.")
    if queued:
        # Dropped only once the alert is safely queued, so a failing spool
        # tries again next run instead of losing the XYZ case silently.
        del memo[ysym]
        _save_exit_attempts(memo)
        # The refusal episode ends with the story the lapsed alert just closed,
        # or a later refusal of this still-held symbol is reported as "still
        # refused" with no rule and no IB text (review 2026-09-17). Never raises.
        alerts.close_episode(ysym)


# ---------------- the bot's own HKD pocket ----------------
def _now_utc():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def _read_fills_ledger():
    rows = []
    try:
        with open(FILLS_LEDGER, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue              # one bad line must not mask good fills
    except FileNotFoundError:
        pass
    return rows


# A bot order IB accepted this long ago is, but for a rare multi-day exchange
# holiday, no longer working (DAY orders wait at most for the next session, a
# long weekend away), so no execution for it means it expired unfilled - or
# IB's read left its fill out. Only logged, so an imprecise edge costs a line:
# see _sweep_pocket.
SUBMIT_SETTLED_DAYS = 4.0


def _sweep_pocket(ib, dry):
    """The bot's own BASE_CCY pocket at the START of this run (earmark.bot_pocket).

    Read-only against IB. Executions are read into MEMORY and merged by execId
    with the fills ledger and the VM's executions cache. Nothing is captured
    into the fills ledger here - publish_state's end-of-run sweep stays exactly
    as it was. Under --dry nothing at all is written: no cache row, no coverage
    stamp, no anchor moved or deleted, no pocket file.

    Returns the dict run() installs as _POCKET_RUN. p is None, and every
    consumer falls back to the pre-pocket rule, whenever anything here cannot be
    established: the executions read failed, came back missing fills the
    ledger or cache prove exist, or came back empty while IB had accepted a bot
    order in the coverage window; coverage since the anchor has a gap; there is
    no anchor; stamping is not confirmed; or the canary fired. Never raises.

    COVERAGE (board review 2026-09-17, "The pocket never checks for gaps in
    coverage"): IB's read reaches back 7 days and the git fills ledger loses
    unpushed rows to publish_web's hourly reset, so an SEHK buy that filled
    during a 7-day outage was in neither while the conversion that paid for it
    was - P too high by the buy. A LIVE run therefore keeps every row IB
    returns in earmark.EXECS_FILE, and stamps earmark.COVERED_FILE once the read
    passed every check below. A gap (earmark.coverage_gap) deletes the anchor.

    THE ANCHOR moves only on a live run that sees BASE_CCY cash < 1 right now,
    before anything in this run can move it - the one moment no pot and no
    pocket can exist. It is not moved if an execution already carries this very
    minute: the ledger's ts has minute resolution, so such a fill cannot be put
    on either side of the balance read. It is not set in a run that found a gap
    either: that run's P is None whatever the balance.
    """
    out = {"active": True, "p": None, "confirmed": False, "anchor": None}
    try:
        import fills_capture
        from datetime import timedelta
        from broker import ExecutionFilter
        held = float(cash_by_ccy(ib).get(BASE_CCY, 0.0) or 0.0)
        try:
            fresh = fills_capture.fill_rows(
                ib.reqExecutions(ExecutionFilter(), strict=True))
        except Exception as e:
            log(f"  ! bot {BASE_CCY} pocket unknown - executions unreadable "
                f"({str(e)[:80]}); the earmark falls back to min(marker, "
                f"{BASE_CCY} held)")
            return out
        now = _now_utc()
        anchor = earmark.read_anchor()
        covered = earmark.read_covered()          # the PREVIOUS complete read
        cached, cache_intact = earmark.read_exec_cache()
        cache_saved = False
        if not dry:
            # Kept before any check below can bail out: these rows are real
            # executions whatever the verdict on this read, and once IB's window
            # has moved past them this file is where the pocket still sees them.
            try:
                earmark.update_exec_cache(cached, fresh, anchor, now)
                cache_saved = True
            except Exception as e:
                log(f"  ! executions cache not written ({str(e)[:80]}) - no "
                    f"coverage stamp this run")
        rows, missing = earmark.merge_executions(_read_fills_ledger(), fresh, now,
                                                 cached_rows=cached)
        # Kept for V19's managed quantities (the bot's own fills): the same
        # merged rows, trusted as complete only when this read passes the same
        # completeness tests the pocket does. Read only; changes no decision here.
        _RUN_FILLS.update(rows=rows, complete=not missing)
        if missing:
            log(f"  !! bot {BASE_CCY} pocket unknown - IB's executions read is "
                f"missing {len(missing)} recent fill(s) the ledger or cache holds "
                f"({', '.join(missing[:2])}); a partial read would overstate the "
                f"pocket, so the earmark falls back to min(marker, {BASE_CCY} held)")
            return out
        try:
            import ib_orders
            orders_ledger = ib_orders.ORDERS_LEDGER
        except Exception:
            orders_ledger = None
        recent = earmark.bot_submissions(
            orders_ledger, now - timedelta(days=earmark.COVERAGE_MAX_DAYS))
        if not fresh and recent:
            _RUN_FILLS["complete"] = False
            # IB answers a session's first trades call with [] (ib_orders.trades)
            # and three retries do not always get past it. An empty 7-day window
            # is only real if nothing filled all week; an order IB accepted from
            # the bot inside it says something probably did - the 01:30 SEHK buy
            # a 09:00 read must show. Every accepted order counts, however
            # recent: one can fill seconds after it is accepted. The price is a
            # fallback run in a week whose every bot order went unfilled.
            log(f"  !! bot {BASE_CCY} pocket unknown - IB's executions read came "
                f"back EMPTY although IB accepted {len(recent)} bot order(s) in the "
                f"last {earmark.COVERAGE_MAX_DAYS:g} days ({', '.join(sorted(recent)[:3])}); "
                f"an empty read would overstate the pocket, so the earmark falls "
                f"back to min(marker, {BASE_CCY} held)")
            return out
        unseen = earmark.unmatched_submissions(
            rows, recent, now - timedelta(days=SUBMIT_SETTLED_DAYS))
        if unseen:
            # Log only. A bot order with no execution anywhere is far more often
            # a DAY order that expired unfilled (a limit that never traded, a
            # PreSubmitted order in a shut venue) than a fill IB left out of a
            # non-empty read, and IB's order status only covers the current
            # session, so the two cannot be told apart. Refusing the pocket on it
            # would fall back for days after every unfilled order, converting
            # USD into HKD the bot then cannot sell back.
            log(f"  note: {len(unseen)} bot order(s) IB accepted "
                f"{SUBMIT_SETTLED_DAYS:g}-{earmark.COVERAGE_MAX_DAYS:g} days ago have no "
                f"execution in IB's read, the ledger or the cache "
                f"({', '.join(unseen[:3])}) - expired unfilled, or a fill IB did not "
                f"return; check IB's trade history if the pocket looks high")
        gap = earmark.coverage_gap(anchor, covered, cache_intact, now)
        if gap and dry:
            log(f"  !! --dry: bot {BASE_CCY} pocket COVERAGE GAP - {gap}; a live run "
                f"would delete the pocket anchor {anchor} (not deleted)")
        elif gap:
            try:
                earmark.clear_anchor()
                log(f"  !! bot {BASE_CCY} pocket COVERAGE GAP - {gap}. Pocket anchor "
                    f"{anchor} DELETED: a fill in the gap may never have been seen, "
                    f"so the pocket re-anchors only at the next live run that sees "
                    f"{BASE_CCY} < 1; until then the earmark is min(marker, "
                    f"{BASE_CCY} held)")
            except Exception as e:
                # A stamp over an anchor that survived would vouch for the gap.
                cache_saved = False
                log(f"  !! bot {BASE_CCY} pocket COVERAGE GAP - {gap}, and the anchor "
                    f"could NOT be deleted ({str(e)[:80]}); no coverage stamp "
                    f"written, the earmark is min(marker, {BASE_CCY} held)")
        if cache_saved:                               # live only: see above
            try:
                earmark.write_covered(now)
            except Exception as e:
                log(f"  ! coverage stamp not written ({str(e)[:80]})")
        if gap:
            return out
        if held < 1:
            stamp = earmark.utc_minute(now)
            if any(str(r.get("ts") or "")[:16] == stamp for r in rows):
                log(f"  {BASE_CCY} held {held:,.2f} but an execution shares this "
                    f"minute ({stamp}); pocket anchor left at {anchor}")
            elif dry:
                log(f"  --dry: {BASE_CCY} held {held:,.2f} - a live run would move "
                    f"the pocket anchor to {stamp} (not written)")
                anchor = stamp
            else:
                earmark.write_anchor(stamp)
                if anchor != stamp:
                    log(f"  {BASE_CCY} held {held:,.2f}: pocket anchor {anchor} -> {stamp}")
                anchor = stamp
        out["anchor"] = anchor
        p, detail = earmark.bot_pocket(rows, anchor, BASE_CCY,
                                       earmark.bot_submitted_order_ids(orders_ledger))
        out["confirmed"] = bool(detail.get("confirmed"))
        if p is None:
            loud = "!! " if detail.get("broken") else ""
            log(f"  {loud}bot {BASE_CCY} pocket not used - {detail.get('reason')}; "
                f"the earmark is min(marker, {BASE_CCY} held)")
            return out
        out["p"] = p
        log(f"  bot's own {BASE_CCY} pocket {p:,.0f} since {anchor} "
            f"({detail['stamped']} stamped fill(s), {detail['unstamped_out']} "
            f"unstamped debit(s); {detail['unstamped_in_ignored']} unstamped "
            f"credit(s) left as the operator's)")
    except Exception as e:
        log(f"  ! bot {BASE_CCY} pocket skipped ({str(e)[:100]}); the earmark is "
            f"min(marker, {BASE_CCY} held)")
        out.update(p=None, confirmed=False)
    return out


def _write_pocket_file():
    """LIVE runs only. The last pocket, for every process that does not sweep
    executions (publish_web hourly, the digest, ib_commands, publish_only).

    pending is the BASE_CCY claimed by HK buys still working from an earlier run
    or placed in this one (_FX_COMMITTED - reserve_working_cash plus in-run
    reservations). Those readers subtract it, so between runs a working bot buy
    is taken out of the pocket BEFORE it fills: an over-exclusion while it works,
    which is the safe direction, never an under-exclusion after it fills.
    """
    try:
        body = earmark.write_pocket(_POCKET_RUN.get("p"),
                                    _FX_COMMITTED.get(BASE_CCY, 0.0),
                                    _POCKET_RUN.get("confirmed"),
                                    _POCKET_RUN.get("anchor"), _now_utc())
        if body["confirmed"]:
            log(f"  pocket file: {BASE_CCY} {body['p']:,.0f}, pending {body['pending']:,.0f}")
    except Exception as e:
        # A previous run's file would stay "fresh" for up to 36h without the HK
        # buys this run placed in its pending - remove it so the readers fall
        # back to the plain cap now rather than trust it.
        try:
            earmark.POCKET_FILE.unlink()
        except Exception:
            pass
        log(f"  note: pocket file not written ({str(e)[:80]}) - publishers fall "
            f"back to min(marker, {BASE_CCY} held)")


def _drop_pocket_file():
    """LIVE runs only: right after the sweep, before any order can be sent.

    Board review 2026-09-17 ("A run that aborts leaves the previous run's pocket
    file in place..."): only a run that FINISHES rewrote the file. A run that
    spent the pocket on an HK BUY and then died - an exception, Ctrl-C at a
    CONFIRM, SIGKILL, a reboot - left the previous run's file (pending 0) fresh
    for up to 36h, and once the buy filled, publish_web, the digest and
    ib_commands counted the earmarked cash as trading money. Removing it here
    covers every way a run can die, which an except branch cannot: the readers
    fall back to min(marker, HKD held), over-excluding, until the end of a
    finished run writes the file again. Never raises.
    """
    try:
        earmark.POCKET_FILE.unlink()
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"  ! pocket file not removed ({str(e)[:80]}) - if this run dies, the "
            f"previous run's pocket stays in use by the publishers")


def _save_state_on_abort(state, dry, err):
    """run() is dying on an exception: keep what it has already recorded.

    state.json used to be written once, at the very end of run(). An exception
    after an order was sent - a transient 500 on the ledger read while funding
    the NEXT candidate - skipped that write, so the order that had gone out
    never got its state['map'] / state['pos'] entry. It filled at the open, and
    the exit loop skips a holding with no map entry without a word: no trailing
    stop, no regime exit, no time stop, until someone edited state.json by hand.

    Why one handler around run() rather than a save after every entry - the
    smallest design that closes it:
      * the happy path is unchanged: state.json is still written ONCE per run.
        (save_state is an atomic replace since board review 2026-09-21, so a
        mid-run write would no longer risk a torn file - but it would still buy
        nothing this handler does not already give);
      * it also keeps the exit loop's ratchets and entry-date backfills, which a
        per-entry save would still lose to an abort before the first entry;
      * the whole in-memory dict is safe to write: everything in it is what a
        run that finished would have saved - ratchets and backfills decided on
        the cards, map/pos written only for orders place() actually sent - so an
        aborted run persists a subset of a full run's decisions, nothing else.
    Not written when state is None: load_state() itself failed (or was never
    reached), and a state.json that cannot be parsed must stay on disk for
    repair, not be replaced. Nothing is published - publish_state commits and
    pushes, and the abort may well be the network; the next run publishes. The
    pocket file needs nothing here: a live run already removed it right after
    its sweep (_drop_pocket_file). The exit-attempts memo keeps its own rules.

    "The next run publishes" used to be true of the positions only. PLACED - the
    rows of every order this run sent, and IB's refusal text for those it
    refused - lives in memory, so it died with the process, and the next run
    started from an empty list: a BUY that filled at the open showed up in
    Positions with no History row, and the fill could not surface one either,
    since the page only upgrades rows that exist (board review 2026-09-21). So
    the rows are carried in state["_unpublished_activity"], which the next
    LIVE run puts back at the front of PLACED once, before it sends anything
    (state.json is gitignored, so the hourly reset cannot wipe them the way it
    would a local data/bot_state.json). The HALT notice row is left out: the
    next run adds that row itself (see _kill_noted), and two would show. The
    ADOPT notice is kept: the adoption is saved with this state, so no later run
    adds that row again (review 2026-10-23).
    Never raises: the caller re-raises the ORIGINAL exception.
    """
    if state is None:
        return
    if dry:
        log(f"--dry: run aborted ({type(err).__name__}) - state.json NOT written")
        return
    try:
        rows = [dict(r) for r in PLACED if r.get("action") != "HALT"]
        if rows:
            state["_unpublished_activity"] = rows
        save_state(state)
        log(f"!! run aborted ({type(err).__name__}: {str(err)[:120]}) - state.json "
            f"saved first, so any order already sent keeps its map entry and stops"
            + (f"; {len(rows)} activity row(s) kept for the next live run to "
               f"publish" if rows else ""))
    except Exception as e:
        log(f"!! run aborted AND state.json could not be saved ({str(e)[:80]}) - "
            f"check state['map'] against the IB positions by hand")


def _conid_cache_writes(on):
    """Switch ib_orders' conid-cache WRITES on or off; returns the previous
    setting, or None when ib_orders cannot be imported (nothing to switch).

    run() turns writes off for --dry and restores the old value when it ends
    (review 2026-09-17: a preview rewrote /root/conid_cache.json). Reads stay on.
    """
    try:
        import ib_orders
    except Exception:
        return None
    prev = bool(getattr(ib_orders, "CACHE_WRITES", True))
    ib_orders.CACHE_WRITES = bool(on)
    return prev


def _generated_at(doc):
    """(UTC datetime or None, raw value) of a published file's "generated_at":
    the UTC time the engine build that wrote it STARTED its price download."""
    raw = doc.get("generated_at") if isinstance(doc, dict) else None
    return parse_generated_at(raw), raw


def _build_behind_close(ysym, built, now_utc):
    """None when a build that started at `built` can hold ysym's newest finished
    bar at now_utc - or there is nothing to check (no build time, crypto, an
    unlisted suffix) - else (why, settle_utc) for the log and the alert.

    Review 2026-09-17, "The settle check uses the bot's own clock, not the time
    the card was built": market_decidable passes JP at the 10:00 London
    catch-up (09:00 UTC in summer, 10:00 UTC in winter), but the newest
    published build often started at ~04:45Z, 13:45 JST, so the card's last bar
    was an in-session print. A build is good for a market only if it began at or
    after that market's last close + SESSION_SETTLE_MIN."""
    settle = last_settled_close(ysym, now_utc)
    if built is None or settle is None or built >= settle:
        return None
    return (f"the newest build started {built:%Y-%m-%d %H:%M}Z, before its last "
            f"close settled at {settle:%Y-%m-%d %H:%M}Z"), settle


# A deferral on its own is routine and only logged: the 10:00 London catch-up
# (09:00 UTC in summer, 10:00 UTC in winter) often reads a build that started
# before Tokyo's close had settled - and in winter, before Hong Kong's - and
# that market is then simply decided at 23:35, still before its next open.
# What the operator needs to hear about is a signal build that has STOPPED -
# no build for longer than a day means every market is being deferred run
# after run.
STALE_SIGNALS_ALERT_H = 26


def _stale_signals_alert(day, ysym, built, settle):
    """ONE alert per UTC day (once=True, keyed by the date) - but only when the
    newest build is more than STALE_SIGNALS_ALERT_H old. Live runs only; never
    raises (alerts.enqueue)."""
    if (_now_utc() - built).total_seconds() < STALE_SIGNALS_ALERT_H * 3600:
        return False
    return alerts.enqueue(
        f"signals-stale-{day}",
        f"⚠️ Signals are stale: the newest build started {built:%Y-%m-%d %H:%M} "
        f"UTC, over {STALE_SIGNALS_ALERT_H}h ago and before the close it needs "
        f"had settled ({ysym}: "
        f"{settle:%Y-%m-%d %H:%M} UTC). The bot is deferring decisions on every "
        f"market its data does not cover yet - no exits, no stop ratchets, no "
        f"entries there - until a fresh build is published. Check the hourly "
        f"signal build (GitHub Actions) if this repeats.",
        once=True)


# ---- the after-close update alarm (owner decision 2026-11-17) ----
# MESSAGE ONLY: nothing below changes a decision, an order or state. The
# deferrals it reports are exactly the ones above (_build_behind_close), noted
# where they happen and reported once the entry loop is done.
#
# Why: the signal build is "hourly" but GitHub fires it 3 to 6 times a day, so
# on most nights no build started between the US settle (22:30 UTC in winter,
# 21:30 in US summer) and 23:35, and every US exit and entry quietly waited for
# the 10:00 London catch-up. execution/post_close_build.py now asks for a build
# at 22:40 UTC Monday to Friday (a VM cron line); this alarm says when that
# build still did not arrive in time. Routine waits stay quiet: a close is
# alarmed only once the 22:40 request for it has had POST_CLOSE_GRACE_MIN to
# build and publish, so the morning catch-up's Tokyo or Hong Kong deferral -
# a close that settled after the last 22:40 - is still only logged.
POST_CLOSE_REQUEST_UTC = (22, 40)        # post_close_build.py's cron line, Mon-Fri UTC
POST_CLOSE_GRACE_MIN = 30                # its build has had this long to publish
# The trading runs as the VM's crontab starts them (vm_ops/crontab.reference):
# 23:35 UTC every day, and /root/monday_catchup.sh at 10:00 London every day.
# Used only to say in the alarm whether the next run can still decide a close.
EVENING_RUN_UTC = (23, 35)
CATCHUP_LONDON = (10, 0)
# The alarm's markets. Every European venue - London included - is ONE market
# here (review 2026-11-17): they close within the same two hours and a missed
# evening misses them together, so the owner gets one message that lists the
# stocks, not one near-identical message per exchange suffix.
_MARKET_NAMES = {"": "US", ".HK": "Hong Kong", ".T": "Tokyo"}


def _market_suffix(ysym):
    """The Yahoo suffix that keys MARKET_SESSIONS ("" = US)."""
    sym = str(ysym or "").strip().upper()
    return "." + sym.rsplit(".", 1)[1] if "." in sym else ""


def _market_name(suffix):
    """The alarm's market for a suffix: US, Hong Kong, Tokyo, else Europe.
    Only MARKET_SESSIONS suffixes get here (_build_behind_close returns None
    for crypto and unlisted ones), and all the others are European."""
    return _MARKET_NAMES.get(suffix) or "Europe"


def _entry_could_follow(ysym):
    """False when a LATER gate of the entry loop would skip ysym on a fresh
    build too, so its build deferral is no missed buy (review 2026-11-17: a
    London BUY on a pre-close build sent "London close ... is being MISSED"
    for a market the bot never buys in). Only the two pure gates, as the loop
    applies them: entry_blocked_reason, and the London (GBP) skip - LSE prices
    are in pence and not scaled yet. Every other later gate needs IB."""
    ccy = currency_of(ysym)
    if entry_blocked_reason(ysym, ccy):
        return False
    return str(ccy).upper() != "GBP"


def _note_build_deferral(book, ysym, built, settle, held):
    """Record one market deferred because its build predates `settle`: a held
    position (held=True) or a BUY candidate the loop could otherwise enter.
    Keyed by (market, close date), so one European evening is one entry
    whatever the venues. Pure bookkeeping for the alarm; True if recorded."""
    if not held and not _entry_could_follow(ysym):
        return False
    from datetime import timezone as _tz
    suffix = _market_suffix(ysym)
    key = (_market_name(suffix), settle.astimezone(_tz.utc).strftime("%Y-%m-%d"))
    rec = book.setdefault(key, {"venues": {}, "built": None, "held": [], "cand": []})
    rec["venues"].setdefault(suffix, (ysym, settle))
    if built is not None and (rec["built"] is None or built > rec["built"]):
        rec["built"] = built
    lst = rec["held" if held else "cand"]
    if ysym not in lst:
        lst.append(ysym)
    return True


def _post_close_due(settle):
    """When the alarm may speak about `settle`: the first 22:40 UTC request on
    a Monday-to-Friday UTC date at or after it, plus the grace."""
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    h, m = POST_CLOSE_REQUEST_UTC
    d = settle.astimezone(_tz.utc).date()
    for ahead in range(8):
        day = d + _td(days=ahead)
        r = _dt(day.year, day.month, day.day, h, m, tzinfo=_tz.utc)
        if day.weekday() < 5 and r >= settle:
            return r + _td(minutes=POST_CLOSE_GRACE_MIN)
    return None


def _next_trading_run(now_utc):
    """The next scheduled trading run strictly after now_utc (aware UTC)."""
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    from zoneinfo import ZoneInfo
    now = now_utc.astimezone(_tz.utc)
    london = ZoneInfo("Europe/London")
    eh, em = EVENING_RUN_UTC
    ch, cm = CATCHUP_LONDON
    cands = []
    for k in range(3):
        d = (now + _td(days=k)).date()
        cands.append(_dt(d.year, d.month, d.day, eh, em, tzinfo=_tz.utc))
        ld = (now.astimezone(london) + _td(days=k)).date()
        cands.append(_dt(ld.year, ld.month, ld.day, ch, cm, tzinfo=london)
                     .astimezone(_tz.utc))
    return min(t for t in cands if t > now)


def _post_close_alarm(book, now_utc):
    """One alert per market per close, on live runs only (the caller skips
    --dry). Plain when the next scheduled run can still decide on that close;
    louder when it cannot, because by then the next close replaces it, or the
    market is in session - that close's buys are skipped and its holdings wait
    for a later close. Europe is one market (one alert, every venue's stocks):
    louder when any of its venues' closes would be lost. Returns the number
    queued. Never touches a decision; alerts.enqueue never raises, and the
    caller wraps this in _alert."""
    queued = 0
    for key in sorted(book):
        name, day = key
        rec = book[key]
        venues, built = list(rec["venues"].values()), rec["built"]
        if not venues or built is None:
            continue
        settles = sorted(s for _, s in venues)
        due = _post_close_due(settles[-1])
        if due is None or now_utc < due:
            continue                     # routine: the 22:40 request is still to come
        nxt = _next_trading_run(now_utc)
        later_ok = all(market_decidable(ysym, nxt)[0]
                       and last_settled_close(ysym, nxt) == settle
                       for ysym, settle in venues)
        what = []
        if rec["held"]:
            what.append(f"{len(rec['held'])} holding(s) not checked for exits "
                        f"({', '.join(rec['held'])})")
        if rec["cand"]:
            what.append(f"{len(rec['cand'])} buy candidate(s) waiting "
                        f"({', '.join(rec['cand'])})")
        close_day = settles[-1].strftime("%a %d %b")
        settled = (f"{settles[0]:%H:%M}" if settles[0] == settles[-1]
                   else f"{settles[0]:%H:%M}-{settles[-1]:%H:%M}")
        b = built.strftime("%a %d %b %H:%M")
        tag = f"{name.replace(' ', '')}-{day}"
        if later_ok:
            akey = f"postclose-missing-{tag}"
            text = (f"⚠️ After-close update missing: the newest signals build "
                    f"started {b} UTC, before the {name} close of {close_day} "
                    f"settled ({settled} UTC). {name} buys and sells wait "
                    f"for the next run ({nxt:%a %H:%M} UTC): {'; '.join(what)}.")
        else:
            akey = f"postclose-missed-{tag}"
            outcome = " and ".join(
                (["buys signalled on this close are skipped"] if rec["cand"] else [])
                + (["these holdings are next checked on a later close"]
                   if rec["held"] else []))
            text = (f"🚨 {name} close of {close_day} is being MISSED: no signals "
                    f"build started after it settled ({settled} UTC) - the "
                    f"newest started {b} UTC. By the next run ({nxt:%a %H:%M} "
                    f"UTC) a later close replaces it or the market is open, so "
                    f"{outcome}: {'; '.join(what)}. Check the signals build "
                    f"(GitHub Actions) and /root/post_close.log on the VM.")
        if alerts.enqueue(akey, text, once=True):
            queued += 1
    return queued


def _sells_by_conid():
    """True when an order for a held position's own contract routes by its
    conId. The web shim places every order by conId; the socket backend sends
    the raw position contract direct-routed, which this account refuses (Error
    10311), so there only the qualified SMART contract may be sold."""
    try:
        import broker
        return str(getattr(broker, "BACKEND", "")).strip().lower() == "web"
    except Exception:
        return False


def _exit_contract_mismatch_alert(ysym, sym_local, qty, reason, held_cid, card_cid,
                                  sold_held, run_stamp):
    """Alert that an exit's card symbol and the held position are different
    instruments under one IB symbol. Live runs only; never raises."""
    what = (f"The bot sold the HELD contract (conId {held_cid}) instead."
            if sold_held else
            "The bot sent NO order: this backend cannot sell the held contract "
            "safely. Sell by hand if you still want out.")
    return alerts.enqueue(
        f"exit-conid-mismatch-{ysym}-{run_stamp}",
        f"⚠️ {ysym} exit ({reason}, {qty} held under IB symbol {sym_local}): "
        f"{ysym} resolves to conId {card_cid}, but the position held under "
        f"{sym_local} is conId {held_cid} - two instruments share one IB "
        f"symbol. {what} Check state['map'][{sym_local!r}] against the IB "
        f"positions.")


def _card_missing_alert(day, ysym, sym_local, qty):
    """A HELD position whose product card the build does not have (a 404): ONE
    alert per symbol per UTC day (once=True, keyed by the date). Live runs
    only; never raises (alerts.enqueue).

    The exit loop skipped such a symbol with no log line and no alert (board
    review 2026-09-21). Pages publishes a fresh docs/ each build, so a card the
    engine did not build that time is simply gone - Yahoo stops returning data
    after a rename (SQ became XYZ), or analyze() raised on it - and the bot
    quietly stops managing the position: no trailing stop, no regime break, not
    even the 60-bar time stop, which needs only a price. The stale-build case
    was already alerted after STALE_SIGNALS_ALERT_H; a missing card was not."""
    return alerts.enqueue(
        f"card-missing-{day}-{ysym}",
        f"⚠️ {ysym}: the signal build has no product card for it (404). The bot "
        f"is NOT managing this position ({qty} held under IB symbol {sym_local}): "
        f"no trailing stop, regime break or time stop until a card is published "
        f"again. Likely a Yahoo rename or an analyze() failure - fix the symbol "
        f"in state['map'][{sym_local!r}] or exit by hand. Repeated once a day "
        f"while it lasts.",
        once=True)


def _run_died_alert(err):
    """A LIVE trading run that raised: ONE alert per UTC hour (once=True, keyed
    by the hour). Never raises (alerts.enqueue); main() calls it through _alert.

    Before this a run that died - ssodh/init failing four times at 23:35, or
    Pages erroring on data.json - left a traceback in /root/bot.log and nothing
    else, and bot.log is read only over SSH. The publisher and the 23:40 digest
    use other endpoints, so they stayed green: the dashboard looked fresh and
    the digest still listed 'SELL XYZ @ MKT' for an exit that was never sent
    (board review 2026-09-21). EU and HK get one decision a day, so a breached
    stop there waited a day at least, and a persistent cause stopped every exit
    with no notice at all. Plain text: drain() escapes it."""
    now = _now_utc()
    return alerts.enqueue(
        f"run-died-{now:%Y-%m-%dT%H}",
        f"⚠️ Trading run DIED at {now:%H:%M} UTC ({type(err).__name__}: "
        f"{str(err)[:200]}). Exits, stop ratchets and entries did not all "
        f"complete, so a SELL listed in the digest may NOT have been sent - check "
        f"the dashboard's History. Nothing retries before the next scheduled run. "
        f"Traceback: /root/bot.log.",
        once=True)


# How long a LIVE run waits for the run lock (runlock.py) before giving up. The
# poller holds it for the seconds a phone SELL takes, a sibling trading run
# (should two meet: the 23:35 line, the 10:00 London catch-up and its 12:00
# retry, a run started by hand) for a few minutes; ten minutes
# covers both with room to spare, and is still well inside every market's
# pre-open window. A run that cannot get it exits with RUN_LOCK_EXIT.
RUN_LOCK_WAIT_S = 600
RUN_LOCK_EXIT = 3


def _run_lock_alert(waited_s, lock_file):
    """A live run that could not take the run lock: ONE alert per UTC hour.
    Never raises (alerts.enqueue)."""
    holder = "unknown"
    try:
        holder = Path(lock_file).read_text(encoding="utf-8").strip()[:120] or holder
    except Exception:
        pass                                   # the note is optional; the alert is not
    now = _now_utc()
    return alerts.enqueue(
        f"run-lock-{now:%Y-%m-%dT%H}",
        f"⚠️ Trading run SKIPPED at {now:%H:%M} UTC: the run lock was still held "
        f"after {waited_s:.0f}s (holder: {holder}). Nothing was read or sent - no "
        f"exits, stop ratchets or entries this run. Another process that sends "
        f"orders (the phone-command poller, or a second trading run) is stuck; "
        f"check it on the VM. The lock is released when that process exits.",
        once=True)


# ---------------- cash parking: SGOV, SHADOW mode only ----------------
def park_plan(usd, buffer_usd, px, parked_qty):
    """('BUY' | 'SELL', shares) that parking would send, or None. Pure.

    Park what is left above `buffer_usd` once it reaches PARK_MIN_USD; unpark,
    up to the shares held, only once spendable USD has fallen under HALF the
    buffer - the gap between the two keeps a run from buying back what the last
    one sold. A BUY is sized at the limit (px x (1 + LIMIT_BUFFER)), so it never
    spends more than the excess it was computed from."""
    try:
        px, usd, buffer_usd = float(px), float(usd), float(buffer_usd)
        parked_qty = float(parked_qty or 0)
    except (TypeError, ValueError):
        return None
    if not (px > 0 and usd == usd and buffer_usd == buffer_usd):
        return None
    excess = usd - buffer_usd
    if excess >= PARK_MIN_USD:
        n = int(math.floor(excess / (px * (1.0 + LIMIT_BUFFER))))
        return ("BUY", n) if n > 0 else None
    if parked_qty > 0 and usd < buffer_usd / 2.0:
        n = min(int(math.ceil((buffer_usd - usd) / px)), int(parked_qty))
        return ("SELL", n) if n > 0 else None
    return None


def park_idle_usd(ib, held, open_syms, per_slot, nl, usd_short):
    """Cash parking of idle USD in PARK_SYMBOL - SHADOW mode: one log line on
    what a live mode WOULD park or unpark this run. Places nothing, writes
    nothing, reads no quote (owner decision 2026-10-26: shadow first, live only
    after about a week of these lines and a check that the account may hold a
    US-domiciled ETF).

    Measured where a live mode would act: AFTER the entries loop, from
    _spendable(USD), so the USD this run's entries and every working order
    (VLO's) have claimed is already netted out - parking from the raw balance
    would spend it. The buffer is PARK_BUFFER_SLOTS slots, at the larger of
    this run's per-slot size and NetLiq/TARGET_POSITIONS. Also logs why a live
    mode would hold off: a parking order already working, working orders whose
    cash went unreserved, or a USD entry that was short of cash this run (the
    next run's entries need that USD more). Returns the plan, or None."""
    if PARK_MODE == "off":
        return None
    if PARK_MODE != "shadow":
        log(f"  !! park: PARK_MODE {PARK_MODE!r} is not built - only 'shadow' "
            f"(log only) exists, so nothing is placed")
    rate = fx_rate(ib, "USD", BASE_CCY)
    if not rate or rate != rate or rate <= 0:
        log(f"park (SHADOW): no USD/{BASE_CCY} rate - nothing to report this run")
        return None
    slot = max(float(per_slot or 0.0),
               (float(nl) / TARGET_POSITIONS) if TARGET_POSITIONS > 0 else 0.0)
    buffer_usd = PARK_BUFFER_SLOTS * slot / rate
    usd = _spendable(ib, "USD")
    pos, parked = held.get(PARK_SYMBOL) or (None, 0)
    px = PARK_REF_PX
    try:
        avg = float(getattr(pos, "avgCost", 0) or 0)
        if avg == avg and avg > 0:
            px = avg
    except (TypeError, ValueError):
        pass
    plan = park_plan(usd, buffer_usd, px, parked)
    hold = []
    if PARK_SYMBOL in open_syms:
        hold.append(f"a {PARK_SYMBOL} order is already working")
    if _RESERVE_OK.get("ok") is not True:
        hold.append("not every working order's cash is reserved")
    if usd_short:
        hold.append("a USD entry was short of cash this run")
    head = (f"park (SHADOW - nothing placed): spendable USD {usd:,.0f} after "
            f"entries, keep {buffer_usd:,.0f} ({PARK_BUFFER_SLOTS} slots of "
            f"{slot:,.0f} {BASE_CCY}), {PARK_SYMBOL} held {float(parked or 0):g}")
    if plan is None:
        log(head + " -> nothing to park or unpark")
    else:
        side, n = plan
        log(head + f" -> would {side} {n} {PARK_SYMBOL} (~US${n * px:,.0f} at "
            f"~{px:g})" + (f"; a live mode would hold off: {'; '.join(hold)}"
                          if hold else ""))
    return plan


# ---------------- market trend filter: SHADOW mode only ----------------
# The tag a would-have-skipped BUY carries on its History row. The page shows
# a "filter would have skipped" label for any row that has it.
MARKET_FILTER_TAG = "market filter would have skipped"
# This live run's view of the filter, for publish_state - set by run(), carried
# over by every publish without a trading run, exactly like _RUN_CONFIG.
_RUN_MARKET_FILTER = {}
# The BUYs this run sent that the filter would have skipped (the run list; the
# rolling record across runs is state["_market_filter_skips"]).
_FILTER_SKIPPED_RUN = []


def market_filter_mode():
    """"off" or "shadow". Anything else - "live" included - is NOT built and
    runs as shadow: an unknown value must never start gating orders."""
    return "off" if MARKET_FILTER == "off" else "shadow"


def market_trend_of(data):
    """data.json's "market_trend", checked row by row: {market: row} for each of
    US/HK/JP/EU whose row is usable, holding only the fields the log, the
    published block and the page read. A missing or malformed key (an older
    build), or a market the engine could not judge, gives fewer rows or {}:
    that market is UNKNOWN, which tags nothing. A row whose `below` contradicts
    its own numbers is not trusted either. Never raises."""
    out = {}
    try:
        raw = data.get("market_trend") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            return {}
        for m in MARKET_FILTER_MARKETS:
            r = raw.get(m)
            if not isinstance(r, dict) or not isinstance(r.get("below"), bool):
                continue
            try:
                close, sma = float(r["close"]), float(r["sma100"])
                pct = float(r["pct_vs_sma100"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue                    # this market only - the others keep their rows
            if not (all(math.isfinite(x) for x in (close, sma, pct))
                    and close > 0 and sma > 0):
                continue
            # rounded to 2dp by the engine, so equal-looking numbers are allowed
            if r["below"] != (close < sma) and abs(close - sma) >= 0.01:
                continue
            bar = str(r.get("bar") or "")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", bar):
                continue
            out[m] = {"index": str(r.get("index") or "")[:16],
                      "name": str(r.get("name") or "")[:40],
                      "close": close, "sma100": sma, "pct_vs_sma100": pct,
                      "below": r["below"], "bar": bar}
    except Exception:
        return {}
    return out


def market_filter_summary(trend):
    """One line on every market, for the run log: "US above +0.26% (bar
    2026-10-23) · HK below -6.60% ..."; a market with no usable row is
    "unknown"."""
    parts = []
    for m in MARKET_FILTER_MARKETS:
        r = trend.get(m)
        parts.append(f"{m} unknown" if not r else
                     f"{m} {'below' if r['below'] else 'above'} "
                     f"{r['pct_vs_sma100']:+.2f}% (bar {r['bar']})")
    return " · ".join(parts)


def entry_market(a):
    """A BUY row's home market for the filter - US, HK, JP or EU - else None
    (crypto and anything else has no index, as in the backtest's index map).
    The row's own "market" first: it is the engine's market_of, the key the
    backtest filtered on, so CHF/DKK/SEK/NOK names count as EU (keying on the
    currency would leave them out). Only a row without one falls back to the
    symbol's suffix: .HK, .T, a European session in market_clock, none = US."""
    m = str(a.get("market") or "").upper()
    if m:
        return m if m in MARKET_FILTER_MARKETS else None
    sym = str(a.get("symbol") or "").strip().upper()
    if not sym or sym.endswith("-USD"):
        return None
    if "." not in sym:
        return "US"
    suffix = "." + sym.rsplit(".", 1)[1]
    if suffix == ".HK":
        return "HK"
    if suffix == ".T":
        return "JP"
    return "EU" if suffix in MARKET_SESSIONS else None


def shadow_filter_hit(a, trend):
    """(market, row) when the filter WOULD have skipped this BUY row - its
    market's index closed below its 100-day average - else None: above,
    unknown, crypto, or any error. Pure; decides nothing about the order."""
    try:
        m = entry_market(a)
        r = trend.get(m) if m else None
        return (m, r) if isinstance(r, dict) and r.get("below") is True else None
    except Exception:
        return None


def shadow_filter_note(state, ysym, hit, rows, dry):
    """SHADOW mode, for one BUY the bot has just sent (or, under --dry, would
    send) in a market that is below: the log line, the tag on its History
    row(s), the run list, and - live only - a row in state's rolling record,
    which state.json keeps across runs and publish_state publishes. The order
    itself is already out, as it would be without the filter. Never raises."""
    try:
        m, r = hit
        log(f"  shadow market filter: would have skipped {ysym} ({m} index "
            f"{r['close']:,.2f} is {abs(r['pct_vs_sma100']):.2f}% below its 100-day "
            f"average, bar {r['bar']})")
        for row in rows:
            row["shadow"] = MARKET_FILTER_TAG
        from datetime import datetime, timezone
        when = (rows[-1].get("time") if rows else None) or \
            datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        rec = {"time": str(when), "symbol": str(ysym), "market": m,
               "pct": r["pct_vs_sma100"]}
        _FILTER_SKIPPED_RUN.append(rec)
        if dry:
            return                       # --dry writes nothing, state included
        kept = state.get("_market_filter_skips")
        kept = [x for x in kept if isinstance(x, dict)] if isinstance(kept, list) else []
        kept.append(rec)
        state["_market_filter_skips"] = kept[-MARKET_FILTER_KEEP:]
    except Exception as e:
        log(f"  note: shadow market filter note skipped ({str(e)[:100]})")


def _market_filter_block(state, prev):
    """bot_state.json "market_filter": this live run's (mode, the markets it
    read, the rolling would-have-skipped record from state), or the previous
    file's, carried over by a publish without a trading run - publish_only
    here, and publish_web.py every hour - exactly as "config" is. None when
    there is nothing to publish. Never raises."""
    try:
        if _RUN_MARKET_FILTER:
            kept = state.get("_market_filter_skips") if isinstance(state, dict) else None
            kept = [dict(x) for x in kept if isinstance(x, dict)] \
                if isinstance(kept, list) else []
            return {"mode": _RUN_MARKET_FILTER.get("mode"),
                    "at": _RUN_MARKET_FILTER.get("at"),
                    "markets": _RUN_MARKET_FILTER.get("markets") or {},
                    "would_have_skipped": kept[-MARKET_FILTER_KEEP:]}
        pm = prev.get("market_filter") if isinstance(prev, dict) else None
        return pm if isinstance(pm, dict) else None
    except Exception:
        return None


# ---------------- kill switch with a timer: SHADOW mode only ----------------
# The tag a BUY sent while the rule would block carries on its History row, as
# "shadow_ks" - its own field, never the market filter's "shadow", which the
# filter line reads. The full text adds the rule and the day buys resume.
KS_SHADOW_TAG = "kill switch would have blocked"
# This live run's view, for publish_state - set by run(), carried over by every
# publish without a trading run, exactly like _RUN_MARKET_FILTER.
_RUN_KS_SHADOW = {}
# The BUYs this run sent while the rule would block (log only).
_KS_TAGGED_RUN = []


def ks_shadow_mode():
    """"off" or "shadow". Anything else - "live" included - is NOT built and
    runs as shadow: an unknown value must never start gating orders."""
    return "off" if KS_SHADOW == "off" else "shadow"


def ks_shadow_config():
    """config's "kill_switch_shadow": the rule as this process runs it. It
    is also in the run's first log line, before anything is guarded, so it
    never raises - a mistyped setting reads as itself."""
    try:
        if ks_shadow_mode() == "off":
            return "off"
        return f"{float(KS_SHADOW_TRIP) * 100:g}% / {KS_SHADOW_DAYS} weekdays, log only"
    except Exception:
        return f"settings not usable ({KS_SHADOW_TRIP!r}, {KS_SHADOW_DAYS!r}), log only"


def ks_shadow_line(v):
    """The one log line a run writes about the rule."""
    head = ("kill switch with timer (SHADOW - log only, every order is sent as without "
            "it): ")
    if not isinstance(v, dict) or v.get("status") != "ok":
        why = (v or {}).get("why") if isinstance(v, dict) else None
        return head + f"UNKNOWN ({why or 'no view'}) - nothing will be tagged"
    if v.get("would_block"):
        b = next((t for t in reversed(v.get("trips") or [])
                  if t.get("start") == v.get("block_start")), {})
        return (head + f"WOULD BLOCK new buys - trading wealth closed "
                f"{b.get('fall_pct', 0):.2f}% below its peak on {v.get('block_start')} "
                f"(NetLiq {b.get('netliq', 0):,} against the line {b.get('line', 0):,}); "
                f"weekday {v.get('block_day')} of {KS_SHADOW_DAYS}, buys would resume at "
                f"the 23:35 UTC run on {v.get('block_end')}")
    fall = v.get("fall_pct", 0)
    where = (f"is {fall:.2f}% below the peak" if fall > 0 else "is at or above the peak")
    return (head + f"would not block - NetLiq {v.get('netliq', 0):,} {where} "
            f"{v.get('peak', 0):,} (trading wealth, {v.get('peak_date')}); the "
            f"{ks_shadow_config().split(' / ')[0]} line is {v.get('line', 0):,}; closes to "
            f"{v.get('close_through')}"
            + ("" if v.get("evening") else ", this run's NetLiq is not a close"))


def ks_shadow_view(nl, dry):
    """SHADOW mode, once per run, after NetLiq is read: what the timed rule
    says now - replayed from data/netliq_history.json by ks_shadow.bot_view,
    this run's NetLiq standing in for today's close at the 23:35 run. Logs one
    line and, live only, keeps the block publish_state publishes. Returns the
    view (status "ok" or "unknown"), or None when KS_SHADOW is "off" - a live
    run then keeps only {"mode": "off", "at": ...}, so the page drops the last
    shadow view. It decides nothing about any order. Never raises."""
    try:
        if ks_shadow_mode() == "off":
            log("kill switch shadow: off (code flag KS_SHADOW) - nothing logged or tagged")
            if not dry:
                # published as off: it replaces the last shadow run's block,
                # which publish_state and publish_web would otherwise carry,
                # and the page show, for good
                _RUN_KS_SHADOW.update({"mode": "off",
                                       "at": _now_utc().strftime("%Y-%m-%d %H:%M UTC")})
            return None
        if KS_SHADOW != "shadow":
            log(f"  !! kill switch shadow: KS_SHADOW {KS_SHADOW!r} is not built - only "
                f"'shadow' (log only) exists, so it runs as shadow")
        try:
            import ks_shadow
            v = ks_shadow.bot_view(nl, _now_utc(), KS_SHADOW_TRIP, KS_SHADOW_DAYS)
        except Exception as e:                  # belt and braces: bot_view never raises
            v = {"status": "unknown", "why": str(e)[:160], "would_block": None}
        try:
            line = ks_shadow_line(v)
        except Exception as e:                  # a view the line cannot word is unknown
            v = {"status": "unknown", "why": f"view not readable ({str(e)[:100]})",
                 "would_block": None}
            line = ks_shadow_line(v)
        log(line)
        if not dry:
            blk = {"mode": "shadow", "at": _now_utc().strftime("%Y-%m-%d %H:%M UTC"),
                   "trip": KS_SHADOW_TRIP, "days": KS_SHADOW_DAYS}
            blk.update(json.loads(json.dumps(v)))
            _RUN_KS_SHADOW.update(blk)
        return v
    except Exception as e:
        log(f"  note: kill switch shadow skipped ({str(e)[:100]}) - nothing will be tagged")
        return {"status": "unknown", "why": str(e)[:160], "would_block": None}


def ks_shadow_tag(v):
    """The "shadow_ks" text for every BUY this run sends, or None when the
    rule would not block (or is unknown, or off). Never raises."""
    try:
        if not isinstance(v, dict) or v.get("status") != "ok" or v.get("would_block") is not True:
            return None
        return (f"{KS_SHADOW_TAG} ({KS_SHADOW_TRIP * 100:g}%, {KS_SHADOW_DAYS} weekdays, "
                f"until {v.get('block_end')})")
    except Exception:
        return None


def ks_shadow_note(ysym, text, rows):
    """For one BUY the bot has just sent (or, under --dry, would send) while
    the rule would block: the tag on its History row(s) and the run list. The
    order itself is already out, as it would be without the rule. Never
    raises."""
    try:
        for row in rows:
            row["shadow_ks"] = text
        _KS_TAGGED_RUN.append(str(ysym))
    except Exception as e:
        log(f"  note: kill switch shadow note skipped ({str(e)[:100]})")


def _ks_shadow_block(prev):
    """bot_state.json "kill_switch_shadow": this live run's view, or the
    previous file's carried over by a publish without a trading run
    (publish_only here, publish_web.py every hour), as "market_filter" is.
    None when there is nothing to publish. Never raises."""
    try:
        if _RUN_KS_SHADOW:
            return json.loads(json.dumps(_RUN_KS_SHADOW))
        pk = prev.get("kill_switch_shadow") if isinstance(prev, dict) else None
        return pk if isinstance(pk, dict) else None
    except Exception:
        return None


# ---------------- V19-Cap30-Live: the trading model (owner, 2026-12-15) ----------------
# The owner approved replacing D3+E1 with V19-Cap30-Live (transition option A:
# the first V19 run sells what V19 does not hold and buys its book). It ships
# OFF. LIVE_MODEL is a CODE flag, like KILL_SWITCH and MARKET_FILTER: the
# switch is a separate one-line commit (LIVE_MODEL = "V19") pushed only on the
# owner's explicit go, and the rollback is the same line back. Any value but
# exactly "V19" runs D3+E1 and sends no V19 order - an unknown value must never
# start a new model.
#
#   D3E1 (default): every D3+E1 rule exactly as before. With V19_PLAN "shadow"
#     each run also works out the V19 plan it WOULD send - after the exits,
#     before the entries, from this run's own reads - logs it and publishes it
#     as bot_state.json "v19" (mode "plan"), and SENDS NOTHING for it. Positions
#     a V19 run bought (state pos "model": "V19") are sold at this run when
#     V19_UNWIND_ON_ROLLBACK is True, so D3+E1 restarts from a clean book.
#   V19: no D3+E1 exit or entry. The plan (execution/v19_adapter.plan_v19, from
#     data/v19_target_book.json) goes through the existing order path: sells
#     first, market at the next open; buys as DAY limits at the quote x 1.005 on
#     lots and ticks, behind the quote guard, the one-pass funding clamp and the
#     stamped-HKD-pocket rule; the open-order guard and the run lock as today.
#     No HK$50k cap (owner: "do what v19 logic decided"); instead no order may
#     be worth more than its planned value x V19_ORDER_SLACK. 3042.HK/3046.HK may
#     be bought (owner: "let it buy"); every other crypto stays blocked. Cash
#     parking is off. The market-filter and timed kill-switch shadows still read
#     the account but tag nothing.
LIVE_MODEL = "V19"
V19_PLAN = "shadow"
V19_UNWIND_ON_ROLLBACK = True
# V19 on this account (owner, 20 Dec 2026: "build it, and go live. the v19 from
# 2015 run as shadow"). True: V19's own rules decide with THIS account's cash and
# holdings (execution/v19_own.py, from the "own_facts" the nightly build puts in
# the book). The model that started in 2015 keeps running beside it as a shadow;
# nothing is copied from it. False is the rollback: the bot copies the 2015
# model's weights again (v19_adapter.plan_v19), as it did from 16 to 20 Dec 2026.
# That is a full swap, not a pause: copy mode sells, at the next open, every stock
# it bought on this account's own signals that the 2015 model does not hold.
V19_OWN_ACCOUNT = True
V19_OWN_KEY = "_v19_own"     # state.json: this account's side of V19's rules
V19_CRYPTO_ETFS = frozenset(("3042.HK", "3046.HK"))
V19_MODEL_TAG = "V19"
V19_ORDER_SLACK = 1.01
V19_BOOK = Path(__file__).resolve().parent.parent / "data" / "v19_target_book.json"
V19_BOOK_SCHEMA = "v19_target_book/1"
V19_WHATIF_MAX = 24          # what-if previews per run (one per V19 instrument)
# Pre-trade check (owner, 16 Dec 2026, after Antigravity's live audit P0-2):
# before a V19 run sends anything, IB previews every planned BUY (what-if, which
# cannot place an order). If IB would refuse one and the plan also sells, NOTHING
# from the plan is sent that run - not even its sells, so holdings are never
# sold for buys IB will not take - and the exits-only stop pass runs instead,
# with one alert a day. A buys-only plan just drops the refused buys. An answer
# about cash is not a refusal: each buy is funded by a conversion at send time.
V19_PREFLIGHT = True
# A buy IB refused (pre-trade check or the order itself) is left out of the own-account
# plan for this many sessions; its money goes to the next signal, a fund's to BIL.
V19_REFUSED_BARS = 15
V19_PREFLIGHT_CASH_WORDS = ("insufficient", "available funds", "buying power",
                            "equity with loan", "cash balance", "initial margin",
                            "cash needed", "cash available")
# This live run's V19 block for publish_state, carried over by every publish
# without a trading run, exactly like _RUN_MARKET_FILTER.
_RUN_V19 = {}


def live_model():
    """"V19" or "D3E1". Only the exact string "V19" runs V19."""
    return "V19" if LIVE_MODEL == "V19" else "D3E1"


def v19_plan_mode():
    """"off" or "shadow" (the D3E1-mode dry run). Anything else runs as shadow,
    which sends nothing - like MARKET_FILTER."""
    return "off" if V19_PLAN == "off" else "shadow"


def _v19_planner():
    """The planner. A function so tests can hand in a fake; imported here, not
    at module level, so a broken planner can cost the V19 step, never the run."""
    import v19_adapter
    return v19_adapter.plan_v19


def _v19_load_book(path=None):
    """(book, None) for a readable book of the right schema, else (None, why)."""
    p = Path(path) if path is not None else V19_BOOK
    try:
        b = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"no book at {p.name}"
    except Exception as e:
        return None, f"book unreadable ({str(e)[:80]})"
    if not isinstance(b, dict) or b.get("schema") != V19_BOOK_SCHEMA:
        return None, f"book schema is {b.get('schema') if isinstance(b, dict) else None!r}"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(b.get("as_of_bar") or "")):
        return None, "book has no usable as_of_bar"
    return b, None


def _v19_targets(book):
    """{yahoo symbol: {"stop", "last", "ccy", "kind"}} for every instrument the
    book holds or will hold after the next open. target_after_next_open first;
    a book without it (older schema) falls back to its stocks and ETFs."""
    out = {}
    rows = book.get("target_after_next_open") if isinstance(book, dict) else None
    if isinstance(rows, list) and rows:
        for r in rows:
            if isinstance(r, dict) and r.get("ticker"):
                t = str(r["ticker"]).strip()
                out[t] = {"stop": r.get("stop"), "last": r.get("last"),
                          "ccy": r.get("ccy") or currency_of(t),
                          "kind": r.get("kind") or "stock"}
        return out
    for r in (book.get("stocks") or []) if isinstance(book, dict) else []:
        if isinstance(r, dict) and r.get("ticker"):
            t = str(r["ticker"]).strip()
            out[t] = {"stop": r.get("stop"), "last": r.get("last"),
                      "ccy": currency_of(t), "kind": "stock"}
    for r in (book.get("etfs") or []) if isinstance(book, dict) else []:
        if isinstance(r, dict) and r.get("ticker"):
            t = str(r["ticker"]).strip()
            out[t] = {"stop": None, "last": r.get("px_usd"), "ccy": "USD", "kind": "etf"}
    return out


def _v19_settled_close(now_utc):
    """The latest settled US close by the bot's market clock, as the New York
    session date "YYYY-MM-DD", or None. The plan is STALE unless the book was
    decided on this close."""
    from datetime import timedelta
    s = last_settled_close("SPY", now_utc)
    if s is None:
        return None
    try:
        from zoneinfo import ZoneInfo
        ny = ZoneInfo(MARKET_SESSIONS[""][0])
        return (s - timedelta(minutes=SESSION_SETTLE_MIN)).astimezone(ny).date().isoformat()
    except Exception:
        return None


def _num(v):
    """A finite float, or None."""
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _v19_bot_fills():
    """(rows, complete): this run's merged fills (_sweep_pocket: the ledger, the
    VM cache and IB's 7-day executions), or - outside a run, or when that read
    failed - the fills ledger alone, which can lack fills since its last
    capture (complete False). A function so tests can hand in their own."""
    if isinstance(_RUN_FILLS.get("rows"), list):
        return _RUN_FILLS["rows"], bool(_RUN_FILLS.get("complete"))
    return _read_fills_ledger(), False


def _bot_order_ids():
    """order ids the bot submitted (ib_orders' orders ledger), for a fill whose
    cOID stamp IB did not echo. Never raises."""
    try:
        import ib_orders
        return earmark.bot_submitted_order_ids(ib_orders.ORDERS_LEDGER)
    except Exception:
        return set()


def _is_bot_fill(r, bot_ids):
    """True for a fill of the bot's OWN order: its cOID stamp ("mps-", which
    every order the bot or the phone SELL sends carries) or its order id in the
    bot's orders ledger. A row with NO order_ref key at all predates stamping
    (or is a seed row) and counts as the bot's, as every such holding always
    has. Only a row that carries the key unstamped is the owner's own trade."""
    if not isinstance(r, dict) or "order_ref" not in r:
        return True
    if str(r.get("order_ref") or "").startswith("mps-"):
        return True
    oid = r.get("order_id")
    return oid not in (None, "") and str(oid).strip() in bot_ids


def _v19_splits(state, ysym):
    """The splits V19 has confirmed in a holding: [[date, shares for each 1], ...]."""
    own = state.get(V19_OWN_KEY) if isinstance(state, dict) else None
    sp = (own.get("splits") or {}).get(ysym) if isinstance(own, dict) else None
    return sp if isinstance(sp, list) else []


def _bot_and_hand_qty(rows, sym_local, conid, bot_ids, splits=()):
    """(bot's shares, owner's shares, fills seen) of one held instrument from its
    fills, oldest first. A buy of the bot's order adds to the bot's shares, the
    owner's buy to the owner's; a sale by the bot takes from the bot's shares
    first, the owner's own sale from the owner's first. `splits` ([[date, ratio]],
    _v19_splits): every share counted from a fill up to that date became `ratio`."""
    bot = hand = 0.0
    seen = 0
    sel = []
    todo = sorted(((str(d), float(x)) for d, x in splits or []), key=lambda t: t[0])
    for r in rows or []:
        if not isinstance(r, dict) or str(r.get("symbol")) != str(sym_local):
            continue
        if str(r.get("sec_type") or "STK").upper() == "CASH":
            continue
        try:
            rc = int(r.get("con_id") or 0)
        except (TypeError, ValueError):
            rc = 0
        if conid and rc and rc != conid:
            continue                          # another instrument, same IB symbol
        sel.append(r)
    for r in sorted(sel, key=lambda x: (str(x.get("date") or ""), str(x.get("ts") or ""))):
        q = _num(r.get("qty")) or 0.0
        if q <= 0:
            continue
        while todo and str(r.get("date") or "") > todo[0][0]:
            x = todo.pop(0)[1]
            bot, hand = bot * x, hand * x
        seen += 1
        mine = _is_bot_fill(r, bot_ids)
        if str(r.get("side") or "").upper() in ("BOT", "BUY"):
            if mine:
                bot += q
            else:
                hand += q
        else:
            a, b = (bot, hand) if mine else (hand, bot)
            t = min(a, q)
            a, b = a - t, max(0.0, b - (q - t))
            bot, hand = (a, b) if mine else (b, a)
    for _d, x in todo:
        bot, hand = bot * x, hand * x
    if splits:                                 # a fraction left by a split is paid in cash
        bot, hand = float(int(bot + 1e-6)), float(int(hand + 1e-6))
    return max(0.0, bot), max(0.0, hand), seen


def _v19_managed(state, held):
    """(managed, complete, notes, issues) - the shares V19 may sell and counts
    in its NAV: ONLY the bot's own.

    managed: {yahoo symbol: {"sym_local", "pos", "qty", "ib_qty", "hand"}}. A
    holding must be in state['map'] (the bot bought it, or adopt.json handed it
    over), and its quantity is the bot's own shares from its fills - never
    shares the owner bought by hand, whether in a symbol the bot once traded (a
    map entry outlives its sale) or on top of a bot holding. An adopted holding
    counts whole (the owner handed it over). A mapped holding with no fill rows
    at all (older than the ledger) counts whole, as it always has.

    issues: {"errors": [...], "extra": [...]}. "extra" lists each mapped,
    non-adopted holding with more shares at IB than the bot's own fills: the
    owner's recorded buys, or shares NO fill explains (a split, bonus shares,
    an order whose stamp was lost) - never sold by V19, and alerted once a
    day. "errors" says the bot's holdings could not be worked out (fills
    unreadable, a holding that cannot be attributed): the caller sends NOTHING
    it cannot attribute and alerts. Never raises."""
    out, notes = {}, []
    issues = {"errors": [], "extra": []}
    try:
        smap = state.get("map", {}) or {}
        rows, complete = _v19_bot_fills()
        bot_ids = _bot_order_ids()
    except Exception as e:
        issues["errors"].append(f"the bot's fills could not be read ({type(e).__name__}: "
                                f"{str(e)[:120]})")
        return {}, False, notes, issues
    for sym_local, (pos, qty) in held.items():
        ysym = smap.get(sym_local)
        if not ysym:
            continue
        try:
            if str(getattr(pos.contract, "secType", "") or "").upper() == "CASH":
                continue
            q = _num(qty)
            if q is None or q <= 0:
                notes.append(f"{ysym}: {qty} held is not a long position - left out")
                continue
            rec = (state.get("pos") or {}).get(ysym) or {}
            mq, hand, bot = q, 0.0, None
            if not (isinstance(rec, dict) and rec.get("adopted")):
                bot, hand, seen = _bot_and_hand_qty(rows, sym_local,
                                                    int(getattr(pos.contract, "conId", 0) or 0),
                                                    bot_ids, _v19_splits(state, ysym))
                if not seen:
                    bot = None                # no fills: nothing counted (a seed row's holding)
                else:
                    mq = min(q, bot)
                    if q > bot + 1e-9:
                        unexplained = max(0.0, q - bot - hand)
                        issues["extra"].append({
                            "symbol": ysym, "held": q, "bots": bot,
                            "owners": round(min(hand, q - bot), 6),
                            "unexplained": round(unexplained, 6)})
            mq = int(mq) if mq == int(mq) else mq
            if mq < q:
                notes.append(f"{ysym}: {q:g} held, {mq:g} the bot's own - the other "
                             f"{q - mq:g} left out of V19 (never sold, not in its NAV)")
            if mq <= 0:
                continue
            out[ysym] = {"sym_local": sym_local, "pos": pos, "qty": mq, "ib_qty": q,
                         "hand": hand, "bot": bot}
        except Exception as e:
            issues["errors"].append(f"{ysym}: its shares could not be attributed "
                                    f"({type(e).__name__}: {str(e)[:100]})")
    return out, complete, notes, issues


def _v19_attribution_alerts(issues, now_utc, run_stamp, dry):
    """Telegram for what _v19_managed found: shares IB holds that are not the
    bot's own (one alert per holding per day), and a failure to work out the
    bot's holdings at all (one LOUD alert per run). Never raises."""
    if dry or not isinstance(issues, dict):
        return
    day = now_utc.strftime("%Y-%m-%d")
    for x in issues.get("extra") or []:
        why = ("bought by the owner, by IB's own records" if not x.get("unexplained") else
               "with NO fill of any order behind %g of them - a stock split, bonus shares, "
               "or an order whose stamp was lost" % x["unexplained"])
        _alert(alerts.enqueue, f"v19-extra-shares-{x['symbol']}-{day}",
               f"⚠️ {x['symbol']}: IB holds {x['held']:g}, the bot's own fills account for "
               f"{x['bots']:g} - the other {x['held'] - x['bots']:g} are {why}. V19 never sells "
               f"them and has no stop on them; sell or keep them by hand, or hand them to the "
               f"bot in execution/adopt.json. Repeated once a day while it lasts.", once=True)
    if issues.get("errors"):
        _alert(alerts.enqueue, f"v19-attribution-{run_stamp}",
               f"🚨 V19 could not work out which shares are the bot's own at "
               f"{now_utc:%H:%M} UTC: {'; '.join(issues['errors'])[:300]}. Nothing it cannot "
               f"attribute was sold or bought this run. Check the bot log and "
               f"data/fills_ledger.jsonl.")


def _v19_inputs(ib, state, held, open_trades, book, now_utc, managed=None):
    """plan_v19's keyword arguments, from this run's own reads, plus "_why"
    notes for the log. Raises when a figure the plan sizes on cannot be read.

    positions: the bot's OWN shares of its holdings (_v19_managed). The
      owner's hand shares are left out of both selling and NAV.
    prices: IB's quote, else the book's last; a held name off the book and with
      no quote falls back to IB's average cost (flagged "src": "avg_cost").
    trading_nav_hkd: managed holdings + free cash as the entry sizing measures it
      (_free_cash_base: no GBP, no owner or earmarked HKD, net of working
      orders' claims) + what working BUYs of managed or book names claim, which
      free cash has netted out but no holding shows yet.
    working: every working stock order, by yahoo symbol."""
    smap = state.get("map", {}) or {}
    targets = _v19_targets(book)
    positions, pos_rows, prices, notes = {}, {}, {}, []
    if managed is None:
        managed, _complete, mnotes, _issues = _v19_managed(state, held)
        notes.extend(mnotes)
    for ysym, m in managed.items():
        positions[ysym] = m["qty"]
        pos_rows[ysym] = (m["sym_local"], m["pos"])
    for ysym, (sym_local, pos) in pos_rows.items():
        ccy = str(getattr(pos.contract, "currency", "") or currency_of(ysym)).upper()
        px, src = _num(live_base_price(ib, pos.contract, None)), "ib"
        if not px or px <= 0:
            px, src = _num((targets.get(ysym) or {}).get("last")), "book"
        if not px or px <= 0:
            px, src = _num(getattr(pos, "avgCost", None)), "avg_cost"
            notes.append(f"{ysym}: no quote and not in the book - priced at IB's "
                         f"average cost")
        if px and px > 0:
            prices[ysym] = {"px": px, "ccy": ccy, "src": src}
    rev = {}
    for t in targets:
        try:
            c = to_ib(t)
        except Exception:
            c = None
        if c is not None:
            rev.setdefault(str(c.symbol), t)
        if t in prices:
            continue
        ccy = str(targets[t].get("ccy") or currency_of(t)).upper()
        # An unqualified contract: the Web API shim resolves its conid itself,
        # so this costs a quote and no qualifyContracts call of the bot's own.
        px, src = (_num(live_base_price(ib, c, None)) if c is not None else None), "ib"
        if not px or px <= 0:
            px, src = _num(targets[t].get("last")), "book"
        if px and px > 0:
            prices[t] = {"px": px, "ccy": ccy, "src": src}
        else:
            notes.append(f"{t}: no quote and no book price")
    rev.update({str(k): v for k, v in smap.items()})        # the held instrument wins
    fx = {BASE_CCY: 1.0}
    for p in prices.values():
        c = p["ccy"]
        if c not in fx:
            r = _num(fx_rate(ib, c, BASE_CCY))
            if r and r > 0:
                fx[c] = r
            else:
                notes.append(f"no {c}/{BASE_CCY} rate")
    held_val = 0.0
    for ysym, q in positions.items():
        p = prices.get(ysym)
        r = fx.get(p["ccy"]) if p else None
        if not p or not r:
            raise ValueError(f"{ysym} cannot be valued (no price or no "
                             f"{p['ccy'] if p else '?'} rate) - trading NAV unknown")
        held_val += float(q) * p["px"] * r
    free_cash, parts = _free_cash_base(ib)
    working, claimed = [], 0.0
    for t in open_trades or []:
        if str(getattr(t.contract, "secType", "") or "").upper() == "CASH":
            continue
        sym = str(getattr(t.contract, "symbol", "") or "")
        ysym = rev.get(sym, sym)
        side = str(getattr(t.order, "action", "") or "").upper()
        q = _num(getattr(t.order, "totalQuantity", 0)) or 0.0
        if not sym or side not in ("BUY", "SELL") or q <= 0:
            continue
        working.append({"symbol": ysym, "action": side, "qty": int(q) if q == int(q) else q})
        if side == "BUY" and (ysym in positions or ysym in targets):
            lmt = _num(getattr(t.order, "lmtPrice", None))
            ccy = str(getattr(t.contract, "currency", "") or currency_of(ysym)).upper()
            r = fx.get(ccy) or _num(fx_rate(ib, ccy, BASE_CCY))
            if lmt and lmt > 0 and r and r > 0:
                claimed += q * lmt * r
            else:
                notes.append(f"working BUY {q:g} {ysym} not valued (no limit or rate)")
    nav = held_val + free_cash + claimed
    if not nav == nav:
        raise ValueError("trading NAV is not a number")
    kw = {"positions": positions, "prices": prices, "fx_to_hkd": fx,
          "trading_nav_hkd": round(nav, 2), "working": working,
          "managed": set(positions), "settled_close": _v19_settled_close(now_utc),
          "now_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")}
    nav_parts = {"holdings": round(held_val), "free_cash": round(free_cash),
                 "working_buys": round(claimed), "free_cash_parts": parts,
                 "free_cash_exact": round(free_cash, 2)}
    return kw, pos_rows, targets, nav_parts, notes


def _v19_checked(plan, positions, targets, blocked=()):
    """(orders, dropped): the plan's orders the bot will act on, SELLs first.

    The bot's own guards, whatever the planner returned: a SELL only of a
    bot-managed holding and never more than the bot's own shares (never a
    short, never the owner's); a BUY only of a name in the book and never of
    one the owner sold from the phone (`blocked`, _v19_blocked); whole positive
    quantities; one order per symbol."""
    orders, dropped, seen = [], [], set()
    for o in (plan.get("orders") or []) if isinstance(plan, dict) else []:
        if not isinstance(o, dict):
            dropped.append(f"not an order: {str(o)[:60]}")
            continue
        sym = str(o.get("symbol") or "").strip()
        act = str(o.get("action") or "").upper()
        q = _num(o.get("qty"))
        if not sym or act not in ("BUY", "SELL") or q is None or q != int(q) or q <= 0:
            dropped.append(f"{sym or '?'} {act or '?'} {o.get('qty')!r}: not a whole "
                           f"positive BUY/SELL")
            continue
        if sym in seen:
            dropped.append(f"{sym}: a second order for one symbol - dropped")
            continue
        q = int(q)
        if act == "SELL":
            have = positions.get(sym)
            if not have:
                dropped.append(f"SELL {q} {sym}: not a bot-managed holding - never sold")
                continue
            if q > have:
                dropped.append(f"SELL {q} {sym}: only {have:g} held - cut to {int(have)}")
                q = int(have)
                if q <= 0:
                    continue
        elif sym not in targets:
            dropped.append(f"BUY {q} {sym}: not in the V19 book - never bought")
            continue
        elif sym in blocked:
            dropped.append(f"BUY {q} {sym}: sold from the phone - not bought back until "
                           f"the book exits and re-enters it")
            continue
        seen.add(sym)
        orders.append(dict(o, symbol=sym, action=act, qty=q))
    orders.sort(key=lambda x: 0 if x["action"] == "SELL" else 1)       # stable
    return orders, dropped


def _v19_jsonable(x):
    """x as plain JSON (sets as sorted lists, anything odd as text)."""
    def conv(v):
        if isinstance(v, (set, frozenset)):
            return sorted(str(i) for i in v)
        return str(v)
    try:
        return json.loads(json.dumps(x, default=conv))
    except Exception:
        return str(x)[:400]


def _v19_order_line(o):
    try:
        est = f" ~{BASE_CCY} {float(o.get('est_hkd')):,.0f}" if o.get("est_hkd") is not None else ""
    except (TypeError, ValueError):
        est = ""
    return (f"{o['action']} {o['qty']} {o['symbol']} ({o.get('kind') or '?'}: "
            f"{o.get('reason') or '-'}){est}")


def _v19_whatif_client(ib):
    """(preview function, None) when the broker client in use offers an order
    preview that cannot place an order, else (None, why).

    Only the IBKR Web API client does: ib_orders.whatif posts to
    iserver/account/<acct>/orders/whatif, IB's documented preview endpoint, and
    to nothing else. The socket backend (ib_async, dead since 2026-08-24) and
    any other client - a test double included - report "not offered"."""
    try:
        import broker
        if (str(getattr(broker, "BACKEND", "")).strip().lower() == "web"
                and isinstance(ib, getattr(broker, "IB", ())) and hasattr(ib, "_acct")):
            import ib_orders
            acct = getattr(ib, "_acct", None)

            def preview(contract, side, qty, limit):
                return ib_orders.whatif(contract.conId, side, qty, order_type="LMT",
                                        limit_price=limit, acct=acct)
            return preview, None
    except Exception as e:
        return None, f"what-if unavailable ({str(e)[:80]})"
    return None, ("the broker client in use offers no order preview (only the "
                  "IBKR Web API client's orders/whatif is wired)")


def _v19_instruments(book):
    """(symbols, targets): every instrument V19 may trade - the book's holdings
    and its targets after the next open - plus the two HKEX crypto ETFs (the
    owner said "let it buy"), each once."""
    targets = _v19_targets(book) if isinstance(book, dict) else {}
    syms = list(targets)
    if isinstance(book, dict):
        for r in (book.get("stocks") or []) + (book.get("etfs") or []):
            if isinstance(r, dict) and r.get("ticker"):
                syms.append(str(r["ticker"]).strip())
    syms += sorted(V19_CRYPTO_ETFS)
    seen, out = set(), []
    for x in syms:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out, targets


def v19_permission_check(ib, state, block, now_utc, dry):
    """D3E1 mode, AFTER the D3+E1 entries (so it never delays one): IB's what-if
    answer for EVERY instrument V19 may trade (_v19_instruments) - TBF, USDU,
    3042.HK, 3046.HK and the stocks - whether or not the book is fresh, so the
    owner sees IB's verdict on each (a missing fund permission, PRIIPs/KID, an
    ambiguous contract) before V19 ever trades one. A planned BUY is previewed
    at its planned quantity, anything else at one board lot, at the reference
    price x 1.005 on the tick. IB is asked at most ONCE per instrument per UTC
    day: an answer is kept in state["_v19_whatif"] and republished from there.
    Published as block["whatif"]. Places nothing (_v19_whatif_client); never
    raises."""
    try:
        if not isinstance(block, dict) or block.get("mode") != "plan":
            return []
        book, _why = _v19_load_book()
        if book is None:
            book = state.get("_v19_book") if isinstance(state, dict) else None
        if not isinstance(book, dict):
            return []
        syms, targets = _v19_instruments(book)
        syms = syms[:V19_WHATIF_MAX]
        day = now_utc.strftime("%Y-%m-%d")
        kept = state.get("_v19_whatif") if isinstance(state.get("_v19_whatif"), dict) else {}
        planned = {o.get("symbol"): o for o in block.get("orders") or []
                   if isinstance(o, dict) and o.get("action") == "BUY"}
        fn, why = _v19_whatif_client(ib)
        out, fresh = [], {}
        import ib_web
        for sym in syms:
            prev = kept.get(sym)
            if isinstance(prev, dict) and prev.get("day") == day:
                out.append(dict(prev, cached=True))
                continue
            if fn is None:
                out.append({"symbol": sym, "skipped": why})
                continue
            rec = {"symbol": sym, "day": day, "at": now_utc.strftime("%Y-%m-%d %H:%M UTC")}
            try:
                c = to_ib(sym)
                q = ib.qualifyContracts(c) if c is not None else []
                if not q:
                    rec["error"] = "IB could not qualify the instrument"
                else:
                    c = q[0]
                    o = planned.get(sym)
                    px = _num(o.get("px_local")) if o else None
                    px = px or _num((targets.get(sym) or {}).get("last")) \
                        or _num(live_base_price(ib, c, None))
                    lot = lot_size(ib, c)
                    if not px or px <= 0:
                        rec["error"] = "no price to preview at"
                    elif lot <= 0:
                        rec["error"] = "board lot unknown"
                    else:
                        qty = int(o["qty"]) if o else int(lot)
                        raw = px * (1 + LIMIT_BUFFER)
                        tick = (jp_tick(raw) if c.currency == "JPY" else
                                hk_tick(raw) if c.currency == "HKD" else 0.01)
                        lim = snap_to_tick(raw, tick)
                        rec.update(qty=qty, limit=lim, planned=bool(o))
                        rec.update(fn(c, "BUY", qty, lim) or {})
            except Exception as e:
                rec["error"] = str(e)[:200]
            rec = ib_web.scrub(rec)
            log(f"  V19 what-if BUY {rec.get('qty')} {sym} @ {rec.get('limit')}: "
                + (f"IB says {rec.get('error')}" if rec.get("error") else
                   f"ok, {rec.get('amount') or '?'}, commission {rec.get('commission') or '?'}"
                   + (f", warning: {rec['warn']}" if rec.get("warn") else "")))
            if "ok" in rec:                       # IB answered: kept for the day
                fresh[sym] = rec
            out.append(rec)
        if not dry and fresh:
            keep = {k: v for k, v in kept.items() if isinstance(v, dict) and v.get("day") == day}
            keep.update(fresh)
            state["_v19_whatif"] = keep
        block["whatif"] = _v19_jsonable(out)
        if not dry and _RUN_V19.get("mode") == "plan":
            _RUN_V19["whatif"] = block["whatif"]
        return out
    except Exception as e:
        log(f"  note: V19 what-if skipped ({type(e).__name__}: {str(e)[:100]})")
        return []


def _v19_blocked(state, targets, as_of, dry):
    """Symbols the owner SOLD FROM THE PHONE that V19 must not buy back yet.

    ib_commands records each phone SELL in state["_phone_sold"] with the book
    date of the day. The block holds until the book itself exits the name (a
    later book without it) AND enters it again (a book after that one holding
    it): then it is lifted and the record removed. Updated only on a run that
    writes state (not --dry)."""
    rec = state.get("_phone_sold") if isinstance(state, dict) else None
    if not isinstance(rec, dict):
        return set()
    out = set()
    for ysym, r in list(rec.items()):
        if not isinstance(r, dict):
            continue
        if ysym not in targets:
            if not r.get("exited") and not dry:
                r["exited"] = as_of            # the book no longer holds it
            out.add(ysym)
            continue
        if r.get("exited") and str(as_of) > str(r.get("exited")):
            log(f"  V19: {ysym} sold from the phone; the book exited it "
                f"({r.get('exited')}) and has entered it again ({as_of}) - block lifted")
            if not dry:
                del rec[ysym]
            continue
        out.add(ysym)
    return out


def _v19_signals(state, book, managed, dry):
    """{stock: the close V19 signalled its buy on}, from the books this bot has read:
    tonight's queued stock buys (v19_adapter.queued_stock_buys) added to the ones remembered
    in state["_v19_signals"]. plan_v19 opens a stock only on one of these. A signal comes
    only from a book as published on the night, so a stock a later replay writes into V19's
    past has none; and it is forgotten on the first book that does not hold the stock (one
    that drops out and comes back needs a new signal) and once the bot holds the shares (a
    stock bought and then sold was not missed). Called as soon as a book is read, so a run
    refused later still remembers it. Kept in state only on a run that writes state."""
    import v19_adapter
    kept = state.get("_v19_signals") if isinstance(state, dict) else None
    out = {str(k): str(v) for k, v in kept.items()} if isinstance(kept, dict) else {}
    targets = _v19_targets(book)
    held = {k for k, m in (managed or {}).items() if m.get("qty")}
    out = {k: v for k, v in out.items() if k in targets and k not in held}
    out.update({sym: str(book.get("as_of_bar")) for sym in v19_adapter.queued_stock_buys(book)
                if sym in targets})
    if isinstance(state, dict) and not dry:
        state["_v19_signals"] = out
    return out


def note_phone_sell(state, ysym, qty, now_utc=None):
    """ib_commands, after a phone SELL IB accepted: record it, with the date of
    the book in force, so V19 does not buy the name back (_v19_blocked) until
    the book itself has exited and re-entered it. Saves state.json - the
    poller holds the run lock, so no trading run is writing it. Recorded in
    either model: a name sold under D3+E1 stays blocked across the switch.
    Never raises: it runs after the order and its DONE record."""
    try:
        now_utc = now_utc or _now_utc()
        book, _why = _v19_load_book()
        rec = state.setdefault("_phone_sold", {})
        rec[str(ysym)] = {"at": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
                          "book": book.get("as_of_bar") if book else None, "qty": qty}
        save_state(state)
        log(f"  {ysym}: sold from the phone - V19 will not buy it back until its book "
            f"exits and re-enters it")
    except Exception as e:
        log(f"  !! {ysym}: phone sale NOT recorded for V19 ({str(e)[:100]}) - V19 may "
            f"buy it back; record it in state.json _phone_sold by hand")


def _v19_accepts(fn, name):
    """True when the planner takes keyword `name` (blocked, spendable_hkd)."""
    try:
        import inspect
        return name in inspect.signature(fn).parameters
    except Exception:
        return False


def _v19_own_working(open_trades, state):
    """[{"symbol", "action", "qty"}] of the bot's OWN stock orders IB still holds (its
    "mps-" stamp, or its id in the bot's orders ledger), for the published block. Only the
    digest reads it: the planner keeps its own list of every working order. A hand order is
    left out because bot_state.json is public and the owner's unfilled orders are their
    own; qty is what is LEFT to fill. [] when it cannot be worked out. Never raises."""
    out = []
    try:
        bot_ids = _bot_order_ids()
        smap = (state.get("map") if isinstance(state, dict) else None) or {}
        for t in open_trades or []:
            if str(getattr(t.contract, "secType", "") or "").upper() == "CASH":
                continue
            oid = getattr(t, "order_id", None)
            if not (str(getattr(t, "coid", None) or "").startswith("mps-")
                    or (oid not in (None, "") and str(oid).strip() in bot_ids)):
                continue
            sym = str(getattr(t.contract, "symbol", "") or "")
            side = str(getattr(t.order, "action", "") or "").upper()
            q = _num(getattr(t.order, "totalQuantity", 0)) or 0.0
            if not sym or side not in ("BUY", "SELL") or q <= 0:
                continue
            ccy = str(getattr(t.contract, "currency", "") or "").upper()
            name = smap.get(sym) or (sym.zfill(4) + ".HK" if ccy == "HKD" and sym.isdigit()
                                     else sym + ".T" if ccy == "JPY" and "." not in sym else sym)
            out.append({"symbol": str(name), "action": side,
                        "qty": int(q) if q == int(q) else q})
    except Exception as e:
        log(f"  V19: the bot's waiting orders could not be listed ({str(e)[:80]})")
        return []
    return out


def _v19_plan(ib, state, held, open_trades, now_utc, dry, mode, managed=None, map0=None):
    """Work out the V19 plan from this run's reads. mode "plan" (D3E1 dry run)
    or "live" (V19 mode). Returns (plan block, orders, context); the orders are
    _v19_checked's, and EMPTY whenever the plan is refused. A book read from
    the copy kept in state (the file is missing) is always planned STALE.
    Never raises."""
    block = {"mode": mode, "at": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
             "book_as_of": None, "book_generated_utc": None, "book_source": None,
             "settled_close": _v19_settled_close(now_utc), "stale": None,
             "trading_nav_hkd": None, "orders": [], "skips": [], "refused": None,
             "whatif": [],
             # sent by an earlier run and still at IB. The plan leaves these out of
             # "orders"; set here so that a refused plan shows them too
             "working": _v19_own_working(open_trades, state)}
    ctx = {"pos_rows": {}, "targets": {}, "prices": {}, "fx": {}, "book": None,
           "managed": managed or {}, "map0": map0}
    if mode == "live" and V19_OWN_ACCOUNT:
        return _v19_own_plan(ib, state, held, open_trades, now_utc, dry, block, ctx)
    try:
        if managed is None:
            managed, complete, mnotes, issues = _v19_managed(state, held)
            ctx.update(managed=managed, fills_complete=complete, issues=issues)
            for n in mnotes:
                log(f"  V19 input: {n}")
            if issues["extra"]:
                block["not_bots_shares"] = _v19_jsonable(issues["extra"])
            if issues["errors"]:
                # Nothing it cannot attribute is sold or bought: a plan without
                # the bot's true holdings would buy what it already has.
                block["attribution_error"] = "; ".join(issues["errors"])[:400]
                block["refused"] = ("the bot's own holdings could not be worked out: "
                                    + block["attribution_error"])[:300]
                log(f"  !! V19: {block['refused']}")
                book, why = _v19_load_book()      # nothing is traded; its signals are kept
                if book is not None:
                    _v19_signals(state, book, None, dry or mode != "live")
                return block, [], ctx
        book, why = _v19_load_book()
        fallback = False
        if book is None:
            kept = state.get("_v19_book") if isinstance(state, dict) else None
            if isinstance(kept, dict) and kept.get("schema") == V19_BOOK_SCHEMA:
                log(f"  !! V19: {why} - using the last good book kept in state.json "
                    f"(as of {kept.get('as_of_bar')}), planned STALE: no buys, exits by "
                    f"its stops only")
                book, block["book_source"], fallback = kept, "last good book (state.json)", True
            else:
                block["refused"] = f"{why}, and no last good book is kept"
                return block, [], ctx
        else:
            block["book_source"] = "file"
            if mode == "live" and not dry:
                state["_v19_book"] = book
        block["book_as_of"] = book.get("as_of_bar")
        block["book_generated_utc"] = book.get("generated_utc")
        ctx["book"] = book
        ctx["targets"] = _v19_targets(book)
        signals = _v19_signals(state, book, managed, dry or mode != "live")
        try:
            kw, pos_rows, targets, nav_parts, notes = _v19_inputs(
                ib, state, held, open_trades, book, now_utc, managed=managed)
        except Exception as e:
            block["refused"] = f"plan inputs unreadable: {str(e)[:160]}"
            return block, [], ctx
        if fallback:
            kw["settled_close"] = None            # plan_v19: no settled close = stale
        ctx.update(pos_rows=pos_rows, targets=targets, prices=kw["prices"],
                   fx=kw["fx_to_hkd"])
        block["trading_nav_hkd"] = kw["trading_nav_hkd"]
        block["nav_parts"] = nav_parts
        for n in notes:
            log(f"  V19 input: {n}")
        blocked = _v19_blocked(state, targets, book.get("as_of_bar"), dry)
        if blocked:
            block["blocked"] = sorted(blocked)
        try:
            planner = _v19_planner()
            if _v19_accepts(planner, "blocked"):
                kw["blocked"] = set(blocked)
            if _v19_accepts(planner, "signals"):
                kw["signals"] = signals
            if _v19_accepts(planner, "spendable_hkd"):
                # the cash this run can spend on buys (the free cash in its NAV):
                # the plan cuts in V19's own priority and skips a buy cut below
                # its smallest worthwhile size, instead of the bot sending it
                kw["spendable_hkd"] = nav_parts.get("free_cash_exact")
            plan = planner(book, **kw)
        except Exception as e:
            block["refused"] = f"planner failed: {type(e).__name__}: {str(e)[:160]}"
            return block, [], ctx
        if not isinstance(plan, dict):
            block["refused"] = f"planner returned {type(plan).__name__}, not a plan"
            return block, [], ctx
        block["stale"] = bool(plan.get("stale")) or fallback
        block["skips"] = _v19_jsonable(plan.get("skips") or [])
        if plan.get("refused") or plan.get("ok") is False:
            block["refused"] = str(plan.get("refused") or "planner said not ok")[:300]
            return block, [], ctx
        orders, dropped = _v19_checked(plan, kw["positions"], targets, blocked)
        if fallback:
            dropped += [f"BUY {o['qty']} {o['symbol']}: the book is the kept copy - no buys"
                        for o in orders if o["action"] == "BUY"]
            orders = [o for o in orders if o["action"] == "SELL"]
        if dropped:
            block["skips"] = list(block["skips"]) + [f"bot guard: {d}" for d in dropped]
        block["orders"] = _v19_jsonable(orders)
        return block, orders, ctx
    except Exception as e:
        block["refused"] = f"V19 step failed: {type(e).__name__}: {str(e)[:160]}"
        return block, [], ctx


def _v19_own_cash(ib):
    """({ccy: free cash}, {ccy: HKD per unit}): _free_cash_base's money, currency
    by currency, for V19's own sizing. Raises when the two do not add up to the
    same figure, so this can never spend what that rule protects."""
    bal = cash_by_ccy(ib)
    cash, fx = {}, {BASE_CCY: 1.0}
    for c in sorted({str(k).upper() for k in bal} | set(_FX_COMMITTED)):
        if c in SIZING_SKIP_CCY:
            continue
        net = float(bal.get(c, 0.0) or 0.0) - _FX_COMMITTED.get(c, 0.0)
        if c == BASE_CCY:
            if net < 0:
                cash[c] = net
            continue
        if abs(net) < 0.5:
            continue
        r = fx_rate(ib, c, BASE_CCY)
        if not r or r != r or r <= 0:
            if net < 0:
                raise ValueError(f"{c} {net:,.0f} is owed and has no {BASE_CCY} rate")
            continue
        cash[c], fx[c] = net, float(r)
    own = _own_base_spendable(ib, bal)
    if own > 0:
        cash[BASE_CCY] = cash.get(BASE_CCY, 0.0) + own
    total = sum(v * fx[c] for c, v in cash.items())
    rule, parts = _free_cash_base(ib)
    if abs(max(0.0, total) - rule) > 1.0:
        raise ValueError(f"free cash by currency ({total:,.0f}) is not the bot's free cash "
                         f"({rule:,.0f})")
    return cash, fx, rule, parts


def _v19_own_fills(rows, smap, since, rates, names=()):
    """The bot's own stock and fund fills after `since` ("YYYY-MM-DD HH:MM" UTC), in
    v19_own's form. rates: {ccy: HKD per unit}. names: V19's own (Yahoo) names, for a
    fill whose IB symbol the map no longer holds - a 10:00 London run clears a holding
    sold at Tokyo's open before the evening run reads its sale."""
    out, bot_ids = [], _bot_order_ids()
    alias = {}
    for n in names or ():
        try:
            c = to_ib(n)
            alias[(str(c.symbol), str(c.currency).upper())] = n
        except Exception:
            pass
    for r in rows or []:
        if not isinstance(r, dict) or str(r.get("sec_type") or "STK").upper() == "CASH":
            continue
        if str(r.get("ts") or "")[:16] <= str(since)[:16] or not _is_bot_fill(r, bot_ids):
            continue
        ysym = (smap.get(str(r.get("symbol")))
                or alias.get((str(r.get("symbol")), str(r.get("ccy") or "").upper())))
        q, px = _num(r.get("qty")), _num(r.get("price"))
        if not ysym or not q or not px:
            continue
        fee = (_num(r.get("commission")) or 0.0) * (
            rates.get(str(r.get("commission_ccy") or r.get("ccy") or "").upper()) or 0.0)
        out.append({"sym": ysym, "qty": q, "px": px, "ccy": str(r.get("ccy") or "").upper(),
                    "side": "BUY" if str(r.get("side") or "").upper() in ("BOT", "BUY") else "SELL",
                    "fee_hkd": fee, "date": str(r.get("date") or r.get("ts"))[:10]})
    return out


def _v19_own_targets(own):
    """{symbol: {"stop", "last", "ccy", "kind"}} of what this account holds by V19."""
    import v19_own
    out = {}
    for s, x in (own.get("funds") or {}).items():
        out[s] = {"stop": None, "last": x.get("last_px"), "ccy": "USD", "kind": "etf"}
    for s, p in (own.get("stk") or {}).items():
        out[s] = {"stop": round(v19_own.live_stop(p), 6), "last": p.get("last_px"),
                  "ccy": v19_own.CCY[p["mk"]], "kind": "stock"}
    return out


def _v19_own_due(own):
    """{symbol: why} for each holding V19 has decided to sell at the next open."""
    out = {}
    for s, p in (own.get("stk") or {}).items():
        if p.get("exit"):
            out[s] = (f"stop {p['stop']:g} hit at the close" if p["exit"] == "STOP"
                      else f"held {p['bars']} sessions (V19's maximum)")
    return out


def _v19_own_show(own, plan=None):
    """This account's V19 holdings for bot_state.json (the page and the digest)."""
    import v19_own
    b = {"since": own.get("since"), "close": (own.get("done") or {}).get("close"),
         "stocks": [{"symbol": s, "qty": p["sh"], "entry": round(p["entry"], 4),
                     "stop": round(v19_own.live_stop(p), 4), "last": round(p["last_px"], 4),
                     "sessions": p["bars"], "signal": p.get("sig"), "selling": bool(p.get("exit"))}
                    for s, p in (own.get("stk") or {}).items()],
         "funds": [{"symbol": s, "qty": x["sh"], "last": x.get("last_px")}
                   for s, x in (own.get("funds") or {}).items()]}
    if plan:
        b["market"] = plan["market"]
        b["close"] = plan.get("book_as_of") or b["close"]     # tonight's reading, tonight's close
    return b


def _v19_own_nobuy(names, held, smap):
    """{Yahoo name: why} for names this bot cannot buy here, known before planning so V19
    gives the place to the next signal (review 21 Dec 2026): the owner holds the IB symbol by
    hand (_v19_execute would skip it), crypto, no IB form. Never raises."""
    out = {}
    for y in names:
        try:
            if y in out:
                continue
            if is_crypto_entry({"symbol": y}) and y not in V19_CRYPTO_ETFS:
                out[y] = "crypto is not traded"
                continue
            c = to_ib(y)
            if c is None:
                out[y] = "it has no IB contract form"
                continue
            sym = str(getattr(c, "symbol", "") or "")
            owner = (smap or {}).get(sym)
            if sym in (held or {}) and owner != y:
                out[y] = (f"IB symbol {sym} is held for {owner}" if owner
                          else f"the owner holds {sym} by hand")
        except Exception as e:
            out[y] = f"it could not be checked ({type(e).__name__})"
    return out


def _v19_own_plan(ib, state, held, open_trades, now_utc, dry, block, ctx):
    """The live plan when V19_OWN_ACCOUNT: V19's rules on this account's own cash
    and holdings. Same returns as _v19_plan; ctx["own"] carries what _v19_own_commit
    stores once the orders are out. Without fresh facts nothing is planned and the
    caller's stops-only pass runs on the stops this account already has. Changes
    nothing in `state` but the kept book and the phone-sell bookkeeping.
    Never raises."""
    block["method"] = "own account"
    try:
        import v19_own
        kept = state.get(V19_OWN_KEY) if isinstance(state.get(V19_OWN_KEY), dict) else None
        if kept is not None and kept.get("schema") != v19_own.STATE_SCHEMA:
            log(f"  !! V19: {V19_OWN_KEY} in state.json has schema {kept.get('schema')!r} - "
                f"started afresh")
            kept = None
        ctx["stop_from"] = "V19, this account"
        ctx["own_mode"] = True
        # the holdings first: whatever fails below, the stops-only pass has them to check
        managed, complete, mnotes, issues = _v19_managed(state, held)
        ctx.update(managed=managed, fills_complete=complete, issues=issues,
                   pos_rows={y: (m["sym_local"], m["pos"]) for y, m in managed.items()})
        if kept:
            fund_sh, unknown = {}, set()
            for s_, x in ((kept.get("funds") or {}) if isinstance(kept.get("funds"), dict) else {}).items():
                try:
                    fund_sh[s_] = int(x.get("sh") or 0)
                except Exception:
                    unknown.add(s_)
            if not isinstance(kept.get("funds"), dict):
                unknown |= set(v19_own.FUNDS)
            ctx["fund_sh"] = fund_sh
            try:
                ctx.update(targets=_v19_own_targets(kept), due=_v19_own_due(kept),
                           no_stop_check=dict(kept.get("frozen") or {}),
                           seen={y: (t["last"], sum(int((kept.get(b) or {}).get(y, {}).get("sh") or 0)
                                                    for b in ("stk", "funds")))
                                 for y, t in _v19_own_targets(kept).items()},
                           ib_price=lambda p: _num(live_base_price(ib, p.contract, None)))
                block["own"] = _v19_jsonable(_v19_own_show(kept))
            except Exception as e:
                # a damaged record (review 21 Dec 2026): refuse the plan, but every holding
                # keeps a stop check - V19's last trailing stop as stored with the holding
                for k in ("targets", "due", "no_stop_check", "seen"):
                    ctx.pop(k, None)
                ctx["targets"] = {y: {"stop": _num(p.get("v19_stop"))}
                                  for y, p in (state.get("pos") or {}).items()
                                  if isinstance(p, dict) and (_num(p.get("v19_stop")) or 0) > 0}
                ctx["stop_from"] = "V19 stop stored with the holding"
                ctx["own_fallback"] = True
                ctx["ib_price"] = lambda p: _num(live_base_price(ib, p.contract, None))
                hold = {}
                try:
                    hold = {str(y): str(w) for y, w in (kept.get("frozen") or {}).items()}
                except Exception:
                    pass
                for s_ in unknown:           # a fund whose V19 share count is unreadable
                    hold.setdefault(s_, "V19's fund part of it could not be read")
                ctx["no_stop_check"] = hold
                raise ValueError(f"the stored V19 record could not be read: "
                                 f"{type(e).__name__}: {str(e)[:120]}")
        for n in mnotes:
            log(f"  V19 input: {n}")
        if issues["extra"]:
            block["not_bots_shares"] = _v19_jsonable(issues["extra"])
        book, why = _v19_load_book()
        if book is not None:
            block["book_source"] = "file"
            if not dry:              # without the prices: state.json is rewritten every run
                state["_v19_book"] = {k: v for k, v in book.items() if k != "own_facts"}
            _v19_signals(state, book, managed, dry)      # kept for the rollback
            block["book_as_of"] = book.get("as_of_bar")
            block["book_generated_utc"] = book.get("generated_utc")
            ctx["book"] = book
        if issues["errors"]:
            block["attribution_error"] = "; ".join(issues["errors"])[:400]
            block["refused"] = ("the bot's own holdings could not be worked out: "
                                + block["attribution_error"])[:300]
            log(f"  !! V19: {block['refused']}")
            return block, [], ctx
        if book is None:
            block["refused"] = why
            return block, [], ctx
        if not block["settled_close"] or book.get("as_of_bar") != block["settled_close"]:
            block["stale"] = True            # V19 trades on the last close or not at all
            return block, [], ctx
        facts = book.get("own_facts")
        bad = v19_own.facts_problem(facts)
        if not bad and facts["close"] != book.get("as_of_bar"):
            bad = f"own_facts are for {facts['close']}, the book for {book.get('as_of_bar')}"
        if bad:
            block["refused"] = f"no usable market facts in the book: {bad}"[:300]
            return block, [], ctx
        if not block["settled_close"] or facts["close"] != block["settled_close"]:
            block["stale"] = True            # V19 trades on the last close or not at all
            return block, [], ctx
        block["stale"] = False

        # ---- what this account has
        try:
            cash, fx, free, parts = _v19_own_cash(ib)
            rates = dict(fx, USD=float(facts["fx"]["USD"][-1]), JPY=float(facts["fx"]["JPY"][-1]))
            smap = ctx.get("map0") or state.get("map", {}) or {}
            rows, _c = _v19_bot_fills()
            mine, other, quotes = {}, {}, {}
            extra = {x["symbol"]: x for x in issues["extra"]}
            for c in ("USD", "JPY"):         # one exchange rate, seen from two sides
                r = fx.get(c) or _num(fx_rate(ib, c, BASE_CCY))
                if not r or abs(rates[c] / r - 1.0) > 0.05:
                    raise ValueError(f"the {c} rate in the facts ({rates[c]:g}) is not IB's ({r})")
            for y, m in managed.items():
                ccy = str(getattr(m["pos"].contract, "currency", "") or currency_of(y)).upper()
                mk = {"USD": "US", "JPY": "JP", "HKD": "HK"}.get(ccy)
                px = _num(live_base_price(ib, m["pos"].contract, None))
                quotes[y] = px if px and px > 0 else None
                if mk is None:
                    # V19 trades US, Tokyo and Hong Kong. Anything else the bot manages
                    # (handed over) keeps its stored stop and one of the ten places.
                    r = fx.get(ccy) or _num(fx_rate(ib, ccy, BASE_CCY))
                    v = (quotes[y] or _num(getattr(m["pos"], "avgCost", None)) or 0.0) * (r or 0.0)
                    if v <= 0:
                        raise ValueError(f"{y} cannot be valued")
                    other[y] = float(m["qty"]) * v
                    continue
                rec = (state.get("pos") or {}).get(y) or {}
                mine[y] = {"qty": m["qty"], "ib_qty": m["ib_qty"], "mk": mk,
                           "bot": m.get("bot"), "hand": m.get("hand") or 0.0,
                           "avg": _num(getattr(m["pos"], "avgCost", None)),
                           "stop": _num(rec.get("stop")) if isinstance(rec, dict) else None,
                           "unexplained": (extra.get(y) or {}).get("unexplained") or 0.0}
            working, reserved = set(), dict(other)
            bot_ids = _bot_order_ids()
            for t in open_trades or []:
                if str(getattr(t.contract, "secType", "") or "").upper() == "CASH":
                    continue
                oid = getattr(t, "order_id", None)
                bots = (str(getattr(t, "coid", None) or "").startswith("mps-")
                        or (oid not in (None, "") and str(oid).strip() in bot_ids))
                sym = str(getattr(t.contract, "symbol", "") or "")
                ccy = str(getattr(t.contract, "currency", "") or "").upper()
                y = smap.get(sym) or next((c["tk"] for c in facts["cands"]
                                           if str(getattr(to_ib(c["tk"]), "symbol", "")) == sym), sym)
                working.add(y)
                q, lmt = _num(getattr(t.order, "totalQuantity", 0)), _num(getattr(t.order, "lmtPrice", None))
                if bots and str(getattr(t.order, "action", "") or "").upper() == "BUY" and q and lmt:
                    r = rates.get(ccy) or _num(fx_rate(ib, ccy, BASE_CCY)) or 0.0
                    reserved[y] = reserved.get(y, 0.0) + q * lmt * r
            nobuy = _v19_own_nobuy([c["tk"] for c in facts["cands"]] + list(v19_own.FUNDS),
                                   held, smap)
            for y, (b, why) in ((kept or {}).get("ib_refused") or {}).items():
                if int(facts["bar"]) - int(b) < V19_REFUSED_BARS:
                    nobuy.setdefault(y, f"IB refused it ({why}) - tried again after "
                                        f"{V19_REFUSED_BARS} sessions")
        except Exception as e:
            block["refused"] = f"plan inputs unreadable: {type(e).__name__}: {str(e)[:160]}"
            return block, [], ctx

        # ---- a second run on a close already planned: only what IB did not take
        repeat = v19_own.again(kept, facts, {y: h for y, h in mine.items()}, working) if kept else None
        if repeat is not None:
            own, notes = kept, []
            frozen = {y: {"why": w, "stop_ok": False} for y, w in (kept.get("frozen") or {}).items()}
            plan = {"orders": repeat, "skips": []}
            block["trading_nav_hkd"] = round((kept.get("snap") or {}).get("nav") or 0.0, 2) or None
            block["repeat"] = True
            log(f"  V19: the {facts['close']} close is already planned - "
                + (f"{len(repeat)} order(s) IB did not take are tried again" if repeat
                   else "nothing left to send"))
        else:
            own = json.loads(json.dumps(kept)) if kept else v19_own.new_state(facts, takeover=True)
            since = (own.get("snap") or {}).get("at") or "9999"
            doubt = {}
            for y in mine:                   # tonight's close and IB's own price must agree
                px = quotes.get(y)
                last = v19_own.last_close(facts, y, "fund" if y in v19_own.FUNDS else "stock")
                if px and last and abs(px / last - 1.0) > v19_own.BAD_PRICE:
                    doubt[y] = (f"IB's price {px:g} and the V19 close {last:g} are more than "
                                f"{v19_own.BAD_PRICE:.0%} apart")
            notes, frozen = v19_own.catch_up(
                own, facts, mine,
                _v19_own_fills(rows, smap, since, rates,
                               set(own["stk"]) | set(own["funds"]) | set(own["intent"]) | set(mine)),
                working, doubt)
            unsettled = {}
            for r in rows or []:             # Tokyo and Hong Kong sales settle two sessions later
                c = str((r or {}).get("ccy") or "").upper()
                # yen: every sale, the owner's too - the whole JPY balance is counted above.
                # HKD: the bot's own sales only - an owner's sale goes to the owner's pot,
                # never to the bot's stamped pocket (Antigravity P1-2, 21 Dec 2026)
                if ((c == "JPY" or (c == "HKD" and _is_bot_fill(r, bot_ids)))
                        and str(r.get("sec_type") or "STK").upper() != "CASH"
                        and str(r.get("side") or "").upper() in ("SLD", "SELL")
                        and str(r.get("date") or "")[:10] == facts["close"]):
                    unsettled[c] = unsettled.get(c, 0.0) + (_num(r.get("qty")) or 0.0) * (_num(r.get("price")) or 0.0)
            unsettled = {c: min(v, max(0.0, cash.get(c, 0.0))) for c, v in unsettled.items()}
            ready = {c: v - unsettled.get(c, 0.0) for c, v in cash.items()}
            args = dict(fx=fx, reserved=reserved, frozen=frozen, working=working, nobuy=nobuy)
            plan = v19_own.plan(own, facts, ready, unsettled, **args)
            blocked = _v19_blocked(state, {y: 1 for y in plan["wanted"]}, facts["close"], dry)
            if blocked:
                block["blocked"] = sorted(blocked)
                plan = v19_own.plan(own, facts, ready, unsettled, blocked=blocked, **args)
            block["trading_nav_hkd"] = plan["trading_nav_hkd"]
            block["nav_parts"] = {"free_cash": round(free), "free_cash_parts": parts,
                                  "working_buys": round(sum(reserved.values()) - sum(other.values()))}
            ctx["own"] = {"plan": plan, "own": own, "facts": facts, "nav": plan["trading_nav_hkd"],
                          "cash": {c: v for c, v in cash.items() if c != BASE_CCY or v}}
            if plan["trading_nav_hkd"] < 1000.0:
                block["refused"] = f"trading money HK${plan['trading_nav_hkd']:,.0f} - a bad read"
                ctx.pop("own", None)
                return block, [], ctx
        for n in notes:
            log(f"  V19: {n}")
        block["own"] = _v19_jsonable(_v19_own_show(own, plan if repeat is None else None))
        if repeat is not None and kept and isinstance((state.get("_v19_market") or {}), dict):
            block["own"]["market"] = state.get("_v19_market")
        block["skips"] = _v19_jsonable(plan["skips"])
        ctx["notes"], ctx["frozen"] = notes, frozen
        ctx["state_pos"] = {y: dict(p) for y, p in (state.get("pos") or {}).items() if isinstance(p, dict)}
        targets = _v19_own_targets(own)
        for o in plan["orders"]:
            if o["action"] == "BUY":
                t = targets.setdefault(o["symbol"], {"stop": o.get("stop"), "ccy": o["ccy"],
                                                     "kind": "stock" if o["book"] == "stock" else "etf"})
                t["last"] = o["px_local"]
        ctx["fund_sh"] = {s: int(x.get("sh") or 0) for s, x in (own.get("funds") or {}).items()}
        ctx.update(targets=targets, due=_v19_own_due(own), fx=rates,
                   prices={y: {"px": quotes.get(y) or t.get("last"), "ccy": t["ccy"]}
                           for y, t in targets.items()},
                   no_stop_check={y: w["why"] for y, w in frozen.items() if not w.get("stop_ok")})
        orders, dropped = _v19_checked(plan, {y: h["qty"] for y, h in mine.items()}, targets,
                                       set(block.get("blocked") or ()))
        import v19_adapter
        for o in orders:
            if o["action"] == "BUY":
                mk = {"USD": "US", "JPY": "JP"}.get(o["ccy"], "HK")
                one = o["lot"] * o["px_local"] * rates[o["ccy"]]
                small = v19_adapter._min_order_hkd(mk, one, rates)
                o["min_qty"] = int(math.ceil(small / one - 1e-9)) * o["lot"]
        # holdings no V19 rule can judge tonight: their stored stop, on its own
        alone = {y: m for y, m in managed.items()
                 if y in other or (y in frozen and frozen[y].get("stop_ok"))}
        if alone:
            more, checks = _v19_stop_exits(state, dict(ctx, managed=alone, due={}), now_utc, None)
            orders = more + orders
            block["stop_checks_alone"] = _v19_jsonable(checks)
        if dropped:
            block["skips"] = list(block["skips"]) + [f"bot guard: {d}" for d in dropped]
        block["orders"] = _v19_jsonable(orders)
        return block, orders, ctx
    except Exception as e:
        block["refused"] = f"V19 step failed: {type(e).__name__}: {str(e)[:160]}"
        ctx.pop("own", None)
        return block, [], ctx


def _v19_own_commit(state, ctx, block, results, now_utc, dry):
    """Store this account's side of V19's rules after the orders are out. When the
    plan was not sent (IB would have refused a buy), only what happened is stored:
    the same rules then decide again on the next close. Never raises."""
    try:
        import v19_own
        if dry:
            return
        x, at = ctx.get("own"), now_utc.strftime("%Y-%m-%d %H:%M")
        if x:
            if block.get("exits_only"):
                new = v19_own.snapshot(x["own"], x["facts"], at, x["nav"], x["cash"])
            else:
                new = v19_own.note_sent(x["plan"], x["facts"], results, at, x["nav"], x["cash"])
                state["_v19_market"] = x["plan"]["market"]
            # what IB refused is left out for V19_REFUSED_BARS sessions, so one refused buy
            # cannot hold every evening's plan (review 21 Dec 2026)
            refused = dict(ctx.get("ib_refused") or {})
            for r in results or []:
                if (isinstance(r, dict) and r.get("action") == "BUY"
                        and str(r.get("status") or "").upper() == "REJECTED" and r.get("symbol")):
                    refused[r["symbol"]] = "order rejected"
            bar = int(x["facts"]["bar"])
            mem = {y: v for y, v in (new.get("ib_refused") or {}).items()
                   if isinstance(v, list) and bar - int(v[0]) < V19_REFUSED_BARS}
            mem.update({y: [bar, w] for y, w in refused.items()})
            new["ib_refused"] = mem
            state[V19_OWN_KEY] = json.loads(json.dumps(new))
        elif block.get("repeat") and results and not block.get("exits_only"):
            facts = (ctx.get("book") or {}).get("own_facts")
            state[V19_OWN_KEY] = v19_own.note_again(state[V19_OWN_KEY], facts, results)
    except Exception as e:
        log(f"  !! V19: this account's V19 record was NOT updated ({type(e).__name__}: "
            f"{str(e)[:120]}) - the next evening works from the one before")


def _v19_own_alerts(ctx, now_utc, dry):
    """Telegram, once a day each: a holding V19 will not touch tonight and why, and
    what it took over or re-scaled. Never raises."""
    if dry:
        return
    day = now_utc.strftime("%Y-%m-%d")
    for y, w in (ctx.get("frozen") or {}).items():
        stop = _num(((ctx.get("targets") or {}).get(y) or {}).get("stop"))
        if not stop or stop <= 0:            # its stored cut-loss is none (review 21 Dec 2026)
            stop = _num(((ctx.get("state_pos") or {}).get(y) or {}).get("stop"))
        checked = w.get("stop_ok") and stop and stop > 0
        _alert(alerts.enqueue, f"v19-own-hold-{y}-{day}",
               f"⚠️ {y}: V19 makes no decision on it tonight - {w['why']}. "
               + (f"Its stored cut-loss {stop:g} is still checked." if checked else
                  "Its cut-loss is NOT being checked either: please look at it in IBKR."),
               once=True)
    for n in ctx.get("notes") or []:
        _alert(alerts.enqueue, f"v19-own-note-{n[:40]}-{day}", f"ℹ️ V19: {n}.", once=True)


def _v19_log_plan(block, orders, sending):
    head = ("V19 (LIVE MODEL - these orders go through the order path)" if sending else
            "V19 dry run (NOT traded - D3+E1 is the live model, nothing below is sent)")
    nav = block.get("trading_nav_hkd")
    log(f"{head}: book {block.get('book_as_of')} (built {block.get('book_generated_utc')}, "
        f"{block.get('book_source') or 'none'}), settled US close "
        f"{block.get('settled_close')}, "
        + ("STALE - no buys, exits only by stops, " if block.get("stale") else "")
        + (f"trading NAV {BASE_CCY} {nav:,.0f}, " if isinstance(nav, (int, float)) else "")
        + (f"REFUSED: {block['refused']}" if block.get("refused") else
           f"{len(orders)} order(s)"))
    for o in orders:
        log(f"  V19 {'' if sending else 'would '}{_v19_order_line(o)}")
    for s in (block.get("skips") or [])[:20]:
        log(f"  V19 skip: {s if isinstance(s, str) else json.dumps(s)[:160]}")


class _committed_as(object):
    """Within the block, _FX_COMMITTED holds `snap` (a copy taken before the
    D3+E1 entries); restored after, whatever happens. None = unchanged. Lets
    the dry run, which runs AFTER the entries, value free cash as it stood
    before them - V19 would have had that cash, not D3+E1's reservations."""

    def __init__(self, snap):
        self.snap, self.saved = snap, None

    def __enter__(self):
        if self.snap is not None:
            self.saved = dict(_FX_COMMITTED)
            _FX_COMMITTED.clear()
            _FX_COMMITTED.update(self.snap)
        return self

    def __exit__(self, *a):
        if self.saved is not None:
            _FX_COMMITTED.clear()
            _FX_COMMITTED.update(self.saved)
        return False


def v19_shadow(ib, state, held, open_trades, now_utc, dry, committed=None):
    """D3E1 mode, V19_PLAN "shadow": the plan V19 would send this run, logged
    and published. SENDS NOTHING - no place(), no ensure_ccy, no FX. The only
    state it touches is the phone-sell block's bookkeeping (_v19_blocked).

    It runs AFTER every D3+E1 order of the run, so none of its reads (quotes,
    rates, contract lookups) can come before an entry's and change it; it plans
    from the positions and working orders as they stood before the exits, and
    from free cash with the working-order claims as they stood before the
    entries (`committed`). IB's what-if follows it (v19_permission_check).
    Never raises."""
    try:
        if v19_plan_mode() == "off":
            log("V19 dry run: off (code flag V19_PLAN)")
            if not dry:
                _RUN_V19.clear()
                _RUN_V19.update({"mode": "off", "at": now_utc.strftime("%Y-%m-%d %H:%M UTC")})
            return None
        if V19_PLAN != "shadow":
            log(f"  !! V19_PLAN {V19_PLAN!r} is not built - only 'shadow' (plan only, "
                f"nothing sent) exists, so it runs as shadow")
        with _committed_as(committed):
            block, orders, ctx = _v19_plan(ib, state, held, open_trades, now_utc, dry, "plan")
        _v19_attribution_alerts(ctx.get("issues"), now_utc,
                                now_utc.strftime("%Y%m%dT%H%M%S"), dry)
        if _RESERVE_OK.get("ok") is not True and any(o["action"] == "BUY" for o in orders):
            block["skips"] = list(block.get("skips") or []) + [
                "a working order's cash could not be reserved - V19 mode would send "
                "no buys this run"]
        if ctx.get("fills_complete") is False and any(o["action"] == "BUY" for o in orders):
            block["skips"] = list(block.get("skips") or []) + [
                "the bot's own fills could not be read in full - V19 mode would send "
                "no buys this run"]
        _v19_log_plan(block, orders, False)
        if not dry:
            _RUN_V19.clear()
            _RUN_V19.update(block)
        return block
    except Exception as e:
        log(f"  note: V19 dry run skipped ({type(e).__name__}: {str(e)[:100]})")
        return None


def _v19_sell_contract(ib, ysym, pos, sym_local, qty, why, dry, run_stamp):
    """The contract to sell a held position by, exactly as the exit loop picks
    it: a clean SMART contract qualified from the yahoo symbol, unless it is a
    different instrument from the one held (two listings, one IB symbol) - then
    the held contract by conId where the backend can, else None (no order)."""
    xc = to_ib(ysym)
    sold = None
    if xc is not None:
        qx = ib.qualifyContracts(xc)
        if qx:
            sold = qx[0]
    held_cid = getattr(pos.contract, "conId", 0) or 0
    card_cid = (getattr(sold, "conId", 0) or 0) if sold is not None else 0
    if held_cid and card_cid and held_cid != card_cid:
        sold_held = _sells_by_conid()
        log(f"  !! {ysym}: CONTRACT MISMATCH - {ysym} resolves to conId {card_cid} but "
            f"the {qty} held under {sym_local} is conId {held_cid}. "
            + ("Selling the HELD contract by its conId." if sold_held else
               "This backend cannot route the held contract - NO order."))
        if not dry:
            _alert(_exit_contract_mismatch_alert, ysym, sym_local, qty, why, held_cid,
                   card_cid, sold_held, run_stamp)
        return pos.contract if sold_held else None
    return sold if sold is not None else pos.contract


def _v19_unwinding(state, ysym):
    """D3E1 mode: is this holding one a V19 run bought, to be sold now?"""
    if not V19_UNWIND_ON_ROLLBACK or live_model() != "D3E1":
        return False
    rec = (state.get("pos") or {}).get(ysym)
    return isinstance(rec, dict) and rec.get("model") == V19_MODEL_TAG


def _v19_unwind(ib, state, pos, sym_local, ysym, qty, dry, exit_memo, run_stamp):
    """Rollback to D3E1: sell a V19 holding at the next open, like an exit."""
    why = "V19 unwind (rolled back to D3+E1)"
    if not qty or qty <= 0:
        return None
    # The bot's own shares only, as V19 itself sells (_v19_managed): shares the
    # owner added by hand stay.
    q = abs(qty)
    try:
        rows, _complete = _v19_bot_fills()
        bot, _hand, seen = _bot_and_hand_qty(rows, sym_local,
                                             int(getattr(pos.contract, "conId", 0) or 0),
                                             _bot_order_ids(), _v19_splits(state, ysym))
        if seen:
            q = min(q, int(bot))
    except Exception as e:
        # Never sell what cannot be attributed: the owner's shares may be in it.
        log(f"  !! {ysym}: V19 unwind NOT sent - the bot's own shares could not be "
            f"worked out ({str(e)[:100]})")
        if not dry:
            _alert(alerts.enqueue, f"v19-attribution-{run_stamp}-{ysym}",
                   f"🚨 {ysym}: the V19 unwind was NOT sent - the bot's own shares could "
                   f"not be worked out ({str(e)[:160]}). Sell its V19 shares by hand if "
                   f"you want D3+E1 to start clean.")
        return None
    if q <= 0:
        log(f"  {ysym}: V19-tagged, but none of the {abs(qty):g} held is the bot's own - "
            f"left to the owner")
        return None
    log(f"EXIT {ysym}: {why}" + (f" - the bot's {q} of {abs(qty):g}" if q < abs(qty) else ""))
    c = _v19_sell_contract(ib, ysym, pos, sym_local, q, why, dry, run_stamp)
    if c is None:
        return None
    st = place(ib, c, "SELL", q, 0, dry, reason=why, mkt=True)
    if not dry:
        _alert(_exit_alerts_sent, exit_memo, ysym, q, why, st, run_stamp)
    return st


def _v19_untag_sold(state, held, open_syms, dry):
    """D3E1 mode: a V19-tagged record whose holding is gone loses its tag, so a
    later buy of the same symbol (the owner's, or D3+E1's) is never unwound."""
    if dry:
        return
    smap = state.get("map", {}) or {}
    held_ysyms = {smap.get(s) for s in held}
    by_y = {}
    for s, y in smap.items():
        by_y.setdefault(y, set()).add(s)
    from datetime import date
    for ysym, rec in (state.get("pos") or {}).items():
        if not (isinstance(rec, dict) and rec.get("model") == V19_MODEL_TAG):
            continue
        if ysym in held_ysyms or by_y.get(ysym, set()) & set(open_syms):
            continue
        rec.pop("model", None)
        rec["v19_closed"] = date.today().isoformat()
        log(f"  {ysym}: V19 holding gone - V19 tag cleared")


def _v19_execute(ib, state, held, open_syms, orders, ctx, dry, decide_now, run_stamp,
                 exit_memo):
    """V19 mode: send the checked plan through the existing order path. SELLs
    first (market at the next open), then BUYs (DAY limit at the quote x 1.005).
    Returns one result row per order. Each order is guarded on its own: a
    failure skips that order, never the rest of the run."""
    results = []
    smap = state.setdefault("map", {})
    rev = {y: s for s, y in smap.items() if s in held}
    targets, prices, fxr = ctx.get("targets") or {}, ctx.get("prices") or {}, ctx.get("fx") or {}
    entered = set()
    from datetime import date
    for o in orders:
        ysym, act, qty = o["symbol"], o["action"], int(o["qty"])
        res = {"symbol": ysym, "action": act, "qty": qty, "status": "skipped", "note": ""}
        results.append(res)
        why = f"V19 {o.get('kind') or ('exit' if act == 'SELL' else 'entry')}: {o.get('reason') or ''}".strip()
        try:
            decidable, dwhy = market_decidable(ysym, decide_now)
            if not decidable:
                res["note"] = f"market not settled - {dwhy}"
                log(f"  V19 {act} {ysym}: deferred to a finished bar - {dwhy}")
                continue
            if act == "SELL":
                sym_local = rev.get(ysym)
                if not sym_local:
                    res["note"] = "not a held bot-managed position"
                    continue
                if sym_local in open_syms:
                    res["note"] = "an order is already working"
                    log(f"  V19 SELL {ysym}: an order for {sym_local} is already working")
                    continue
                pos, have = held[sym_local]
                q = min(qty, int(abs(have)))
                if q <= 0 or have <= 0:
                    res["note"] = "nothing held long"
                    continue
                log(f"EXIT {ysym}: {why}")
                c = _v19_sell_contract(ib, ysym, pos, sym_local, q, why, dry, run_stamp)
                if c is None:
                    res["note"] = "contract mismatch - no order"
                    continue
                px = _num((prices.get(ysym) or {}).get("px")) or 0
                st = place(ib, c, "SELL", q, px, dry, reason=why, mkt=True)
                res.update(status=st or ("dry" if dry else "not sent"), qty=q)
                if not dry and q >= int(abs(have)):
                    _alert(_exit_alerts_sent, exit_memo, ysym, q, why, st, run_stamp)
                elif not dry and st == "REJECTED":
                    _alert(alerts.enqueue, f"v19-trim-refused-{ysym}-{run_stamp}",
                           f"⚠️ V19 trim of {ysym} ({q}) was REFUSED by IB - see the "
                           f"dashboard History. The next run plans it again.")
                continue
            # ---- BUY ----
            if _RESERVE_OK.get("ok") is not True:
                # As for D3+E1 entries: a working order whose cash could not be
                # reserved still owns money the funding would count as spare.
                res["note"] = ("a working order's cash could not be reserved - no "
                               "V19 buys this run")
                log(f"  V19 skip {ysym}: {res['note']}")
                continue
            if is_crypto_entry({"symbol": ysym}) and ysym not in V19_CRYPTO_ETFS:
                res["note"] = "crypto is not traded"
                continue
            c = to_ib(ysym)
            if c is None:
                res["note"] = "no IB contract form for this symbol"
                continue
            q_ = ib.qualifyContracts(c)
            if not q_:
                res["note"] = "IB could not qualify"
                log(f"  V19 skip {ysym}: IB could not qualify")
                continue
            c = q_[0]
            if (str(getattr(c, "secType", "") or "").upper() == "CRYPTO"
                    and ysym not in V19_CRYPTO_ETFS):
                res["note"] = "qualified as crypto"
                continue
            owner = smap.get(c.symbol)
            if c.symbol in held and owner != ysym:
                res["note"] = (f"IB symbol {c.symbol} is held "
                               + (f"for {owner}" if owner else "by hand (not the bot's)"))
                log(f"  V19 skip {ysym}: {res['note']} - not bought")
                continue
            if c.symbol in open_syms or c.symbol in entered:
                res["note"] = "an order is already working"
                log(f"  V19 BUY {ysym}: an order for {c.symbol} is already working")
                continue
            ccy = str(getattr(c, "currency", "") or currency_of(ysym)).upper()
            blocked = entry_blocked_reason(ysym, ccy)
            if blocked:
                res["note"] = blocked
                log(f"  V19 skip {ysym}: {blocked}")
                continue
            if ccy == "GBP":
                res["note"] = "LSE prices are in pence and not scaled yet"
                continue
            rate = fx_rate(ib, ccy, BASE_CCY) if ccy != BASE_CCY else 1.0
            if not rate or rate != rate or rate <= 0:
                res["note"] = f"no {ccy}/{BASE_CCY} rate"
                continue
            px_plan = _num(o.get("px_local"))
            if not px_plan or px_plan <= 0:
                res["note"] = "no planned price"
                continue
            # The value guard compares IB's quote with the BOOK's close - V19's
            # own decision price - never IB with IB (the plan's price is often
            # IB's own snapshot of a moment ago). More than ENTRY_MOVE_MAX apart,
            # one of them is wrong: skipped, re-planned next run.
            ref = _num((targets.get(ysym) or {}).get("last")) or px_plan
            live = _num(live_base_price(ib, c, None)) or px_plan
            if live <= 0:
                live = px_plan
            if abs(live / ref - 1.0) > ENTRY_MOVE_MAX:
                res["note"] = (f"IB's quote {live:g} is {live / ref - 1:+.1%} from the "
                               f"book's close {ref:g} - beyond the "
                               f"{ENTRY_MOVE_MAX:.0%} guard")
                log(f"  V19 skip {ysym}: {res['note']}")
                continue
            px = max(px_plan, live)
            lot = lot_size(ib, c)
            if lot <= 0:
                res["note"] = f"{ccy} board lot unknown - will not risk an odd lot"
                log(f"  V19 skip {ysym}: {res['note']}")
                continue
            q = (qty // lot) * lot
            if q != qty:
                log(f"  V19 {ysym}: {qty} is not a multiple of the {lot}-share lot - "
                    f"{q}")
            per = px * rate * (1.0 + LIMIT_BUFFER)          # one share at the limit
            planned = _num(o.get("est_hkd")) or qty * px_plan * rate
            # The plan's value is at the quote; the order goes at the quote x
            # (1 + LIMIT_BUFFER). The cap allows that buffer on top of the slack,
            # so a routine tick does not cut a 1-lot order to nothing
            # (Antigravity's live audit P0-3, 16 Dec 2026).
            cap = planned * (1.0 + LIMIT_BUFFER) * V19_ORDER_SLACK
            if q * per > cap:
                q2 = int(cap / per / lot) * lot
                log(f"  V19 {ysym}: {q} x {px:g} would be worth ~{q * per:,.0f} "
                    f"{BASE_CCY}, above the planned {planned:,.0f} x {1.0 + LIMIT_BUFFER:g} "
                    f"x {V19_ORDER_SLACK:g} - cut to {q2}")
                q = q2
            try:
                fundable = _fundable_base(ib, ccy, rate)
            except Exception as e:
                res["note"] = f"cannot read the cash that would fund it ({str(e)[:80]})"
                log(f"  V19 skip {ysym}: {res['note']}")
                continue
            if q * per > fundable:
                q2 = max(0, int(fundable / per / lot) * lot)
                log(f"  V19 {ysym}: one funding pass can pay ~{max(0.0, fundable):,.0f} "
                    f"{BASE_CCY} - {q} cut to {q2}; "
                    + ("a fund is topped up at the next evening, a stock stays at this size"
                       if ctx.get("own_mode") else "the rest waits for a later run"))
                q = q2
            if q <= 0:
                res["note"] = "no cash to fund even one lot this run"
                log(f"  V19 skip {ysym}: {res['note']}")
                continue
            # The plan's floor (min_qty): a buy cut below the smallest size worth
            # sending waits for a later run - never a sliver with its own FX
            # conversion and minimum commission. Checked before any funding.
            mn = _num(o.get("min_qty"))
            if mn and q < mn:
                res["note"] = (f"cut to {q}, below its smallest worthwhile size {mn:g} - "
                               f"waits for a later run")
                log(f"  V19 skip {ysym}: {res['note']}")
                continue
            if not ensure_ccy(ib, ccy, q * px * rate, dry):
                res["note"] = f"{ccy} funding did not complete"
                log(f"  V19 skip {ysym}: {res['note']}")
                continue
            n_rows = len(PLACED)
            # The limit is set on px - the price the order was sized, capped and
            # funded on: never below the plan's price. A send-time quote that
            # reads low (USDU, 16 Dec 2026: planned on IB's 28.38, the close; a
            # second read seconds later gave 27.81) would otherwise re-base the
            # limit under the market, and a DAY buy at the open would not fill.
            # The limit is a ceiling: the fill is still the open's price.
            st = place(ib, c, "BUY", q, px, dry, reason=why, quote=px)
            res.update(status=st or ("dry" if dry else "not sent"), qty=q)
            if st != "REJECTED":
                entered.add(c.symbol)
                _FX_COMMITTED[ccy] = _FX_COMMITTED.get(ccy, 0.0) + q * px * (1.0 + LIMIT_BUFFER)
            elif not dry:
                # One message per instrument per day: a refused V19 buy (a
                # missing fund permission, a KID, a price) repeats every run
                # otherwise, as a History row nobody reads.
                err = (PLACED[-1].get("error") if len(PLACED) > n_rows else "") or ""
                _alert(alerts.enqueue, f"v19-buy-refused-{ysym}-{decide_now:%Y-%m-%d}",
                       f"⚠️ V19 BUY of {q} {ysym} was REFUSED by IB: {err[:200]}. "
                       f"V19 cannot hold its target in {ysym} until this is fixed "
                       f"(a permission or product check on the account is the usual "
                       f"cause). The plan asks again each run; this is said once a day.",
                       once=True)
            if not dry and len(PLACED) > n_rows and st != "REJECTED":
                smap[c.symbol] = ysym
                stop = _num((targets.get(ysym) or {}).get("stop"))
                if c.symbol not in held:
                    # A fresh position gets its record now (map and pos outlive a
                    # sale, so an old lot's record may be lying there), so the
                    # next run manages whatever fills. It is NOT tagged "V19"
                    # yet: the tag - what a rollback sells - waits for the fill
                    # (_v19_settle_pending), so an unfilled buy never marks a
                    # holding, and an unfilled ADD never marks a kept D3+E1 one.
                    rec = {"entry": px_plan, "hw": px_plan,
                           "entry_date": date.today().isoformat(), "stop": stop or 0}
                    if stop:
                        rec["v19_stop"] = stop
                    state.setdefault("pos", {})[ysym] = rec
                state.setdefault("_v19_pending", {})[ysym] = {
                    "ib": c.symbol, "conid": int(getattr(c, "conId", 0) or 0), "qty": q,
                    "at": decide_now.strftime("%Y-%m-%d %H:%M"), "stop": stop}
        except Exception as e:
            res["note"] = f"failed: {type(e).__name__}: {str(e)[:120]}"
            log(f"  !! V19 {act} {ysym}: {res['note']} - this order skipped")
    return results


def _v19_note_stops(state, ctx, dry):
    """V19 mode: each managed holding the book carries a stop for gets it as
    "v19_stop" (what the dashboard shows in V19 mode); a V19-bought holding's
    own "stop" follows it. A D3+E1-era "stop" is left alone for a rollback."""
    if dry:
        return
    pos = state.setdefault("pos", {})
    for ysym in (ctx.get("pos_rows") or {}):
        stop = _num(((ctx.get("targets") or {}).get(ysym) or {}).get("stop"))
        rec = pos.get(ysym)
        if (ctx.get("own_mode") and not ctx.get("own_fallback") and isinstance(rec, dict)
                and ysym in (ctx.get("targets") or {}) and not stop and rec.get("v19_stop")):
            # V19 now holds it as a fund only: no stock stop is left to fall back on
            rec.pop("v19_stop", None)
            if rec.get("model") == V19_MODEL_TAG:
                rec["stop"] = 0
            continue
        if not stop or not isinstance(rec, dict):
            continue
        rec["v19_stop"] = stop
        if rec.get("model") == V19_MODEL_TAG:
            rec["stop"] = stop


# V19 sends orders at the evening run ONLY (23:35 UTC, every day): each DAY
# order it places then expires within its next session, before the next
# evening run plans again, so no V19 order is ever left working on a stale plan
# (a JP or HK buy sent at the 10:00 London catch-up would work into the NEXT
# Tokyo or Hong Kong session, after a new book may have dropped the name). Any
# other run in V19 mode - the 10:00 and 12:00 London catch-ups, a run by hand -
# checks stops and sells only (_v19_stop_exits), then publishes. The window
# allows for the run lock's wait and a slow start.
V19_ORDER_WINDOW_UTC = ((22, 30), (0, 30))
V19_PENDING_DAYS = 4        # an unfilled V19 buy is forgotten after this long


def _v19_in_order_window(now_utc):
    """True inside the evening run's window (V19_ORDER_WINDOW_UTC)."""
    from datetime import timezone as _tz
    t = now_utc.astimezone(_tz.utc)
    hm = (t.hour, t.minute)
    start, end = V19_ORDER_WINDOW_UTC
    return hm >= start or hm < end


def _v19_settle_pending(state, open_syms, now_utc, dry):
    """At the start of EVERY run (both models): a V19 buy sent by an earlier
    run is tagged "model": "V19" - what a rollback sells - once a fill of the
    bot's own order for it is seen, and only then. One unfilled after
    V19_PENDING_DAYS, with no order still working, is forgotten. Never raises."""
    try:
        pend = state.get("_v19_pending") if isinstance(state, dict) else None
        if not isinstance(pend, dict) or not pend or dry:
            return
        from datetime import date, datetime as _dt, timezone as _tz
        rows, _complete = _v19_bot_fills()
        bot_ids = _bot_order_ids()
        for ysym, p in list(pend.items()):
            if not isinstance(p, dict):
                del pend[ysym]
                continue
            sym, at = str(p.get("ib") or ""), str(p.get("at") or "")
            filled = False
            for r in rows or []:
                if (isinstance(r, dict) and str(r.get("symbol")) == sym
                        and str(r.get("side") or "").upper() in ("BOT", "BUY")
                        and str(r.get("ts") or "")[:16] >= at[:16]
                        and _is_bot_fill(r, bot_ids)
                        and not (p.get("conid") and r.get("con_id")
                                 and int(r.get("con_id") or 0) != int(p["conid"]))):
                    filled = True
                    break
            if filled:
                rec = state.setdefault("pos", {}).setdefault(ysym, {})
                rec["model"] = V19_MODEL_TAG
                rec.setdefault("v19_since", date.today().isoformat())
                if p.get("stop"):
                    rec["stop"] = rec["v19_stop"] = p["stop"]
                del pend[ysym]
                log(f"  V19: the buy of {ysym} sent {at} UTC has filled - tagged V19")
                continue
            try:
                age = (now_utc - _dt.strptime(at[:16], "%Y-%m-%d %H:%M")
                       .replace(tzinfo=_tz.utc)).total_seconds() / 86400
            except Exception:
                age = V19_PENDING_DAYS + 1
            if age > V19_PENDING_DAYS and sym not in open_syms:
                del pend[ysym]
                log(f"  V19: the buy of {ysym} sent {at} UTC never filled - forgotten")
    except Exception as e:
        log(f"  note: V19 pending buys not settled ({str(e)[:100]})")


def _v19_drop_pending(state, dry):
    """D3E1 mode (a rollback): after _v19_settle_pending has tagged every V19
    buy whose fill it saw, forget the rest - their DAY orders expired with
    their session - so a later D3+E1 buy of the same name is never taken for
    V19's fill and unwound. Never raises."""
    try:
        pend = state.get("_v19_pending") if isinstance(state, dict) else None
        if dry or not isinstance(pend, dict) or not pend:
            return
        _rows, complete = _v19_bot_fills()
        for ysym in sorted(pend):
            log(f"  {'!! ' if not complete else ''}V19 buy of {ysym} (sent "
                f"{(pend.get(ysym) or {}).get('at')} UTC) forgotten at the rollback"
                + ("" if complete else " - the fills read was incomplete, so if it did "
                   "fill it is now managed by D3+E1, not unwound"))
        state.pop("_v19_pending", None)
    except Exception as e:
        log(f"  note: V19 pending buys not cleared ({str(e)[:100]})")


def _v19_clear_closed(state, held, open_syms, dry):
    """V19 mode: forget a holding the bot has fully SOLD - its map and pos
    records - once the bot's own fills show the sale filled (not held, no order
    working, its last fill a sale and none of the bot's shares left). A later
    buy of that symbol by the owner is then never the bot's to sell. Needs the
    full fills read; without it nothing is cleared. Never raises."""
    try:
        if dry:
            return
        rows, complete = _v19_bot_fills()
        if not complete:
            return
        bot_ids = _bot_order_ids()
        smap = state.get("map") or {}
        pend = state.get("_v19_pending") or {}
        for sym_local, ysym in list(smap.items()):
            if sym_local in held or sym_local in open_syms or ysym in pend:
                continue
            mine = [r for r in rows or [] if isinstance(r, dict)
                    and str(r.get("symbol")) == str(sym_local)
                    and str(r.get("sec_type") or "STK").upper() != "CASH"]
            if not mine:
                continue
            last = max(mine, key=lambda r: (str(r.get("date") or ""), str(r.get("ts") or "")))
            bot, _hand, _seen = _bot_and_hand_qty(rows, sym_local, 0, bot_ids,
                                                  _v19_splits(state, ysym))
            if str(last.get("side") or "").upper() in ("SLD", "SELL") and bot <= 1e-9:
                del smap[sym_local]
                if not any(v == ysym for v in smap.values()):
                    (state.get("pos") or {}).pop(ysym, None)
                log(f"  V19: {ysym} fully sold ({last.get('date')}) - its map and record "
                    f"cleared; a later buy by hand is the owner's")
    except Exception as e:
        log(f"  note: V19 sold-holding clean-up skipped ({str(e)[:100]})")


def _v19_settled_px(ysym, now_utc, sig_built):
    """(close, None) - the settled close the stop is judged on - or (None, why).

    The product card's price is the last daily close, and it counts only when
    the card's build started after that market's close settled
    (_build_behind_close) - exactly what D3+E1's exits trust. IB's own last
    price is not used: at 23:35 UTC or 10:00 London it is an after-hours or
    pre-market print, not the close."""
    try:
        product = get_json(PRODUCTS_URL + safe_name(ysym) + ".json")
        card = product["card"]
    except Exception as e:
        return None, f"no product card ({str(e)[:60]})"
    built = _generated_at(product)[0] or sig_built
    behind = _build_behind_close(ysym, built, now_utc)
    if behind:
        return None, f"card not on the settled close - {behind[0]}"
    px = _num(card.get("price"))
    if not px or px <= 0:
        return None, "card has no price"
    return px, None


def _v19_stop_exits(state, ctx, now_utc, sig_built):
    """The exits-only pass (V19 mode when the plan is refused or stale, or at a
    run outside the evening window): for each managed holding, its stop - the
    V19 book's stop where the book holds it, else the bot's stored D3+E1
    trailing stop - judged on the SETTLED close (_v19_settled_px). A SELL of the
    bot's own shares where the close is at or below it. One holding that cannot
    be priced or judged never stops the others. Never a buy.
    Returns (orders, checks)."""
    orders, checks = [], []
    targets = ctx.get("targets") or {}
    for ysym, m in (ctx.get("managed") or {}).items():
        if ysym in (ctx.get("no_stop_check") or ()):
            checks.append({"symbol": ysym, "note": "not judged: " + ctx["no_stop_check"][ysym]})
            continue
        chk = {"symbol": ysym}
        try:
            # a name V19 holds as a stock AND as a fund: the stock's stop sells the stock part
            qty = int(m["qty"]) - int((ctx.get("fund_sh") or {}).get(ysym) or 0)
            due = (ctx.get("due") or {}).get(ysym)
            if due:                          # V19 already decided this sale at a close
                chk["note"] = "SELL"
                if qty > 0:
                    orders.append({"symbol": ysym, "action": "SELL", "qty": qty,
                                   "kind": "exit", "px_local": None, "reason": due})
                checks.append(chk)
                continue
            stop = _num((targets.get(ysym) or {}).get("stop"))
            chk["stop_from"] = ctx.get("stop_from") or "V19 book"
            if not stop:
                rec = (state.get("pos") or {}).get(ysym) or {}
                stop = _num(rec.get("stop"))
                chk["stop_from"] = "stored D3+E1 stop"
            if not stop or stop <= 0:
                chk.update(stop=None, note="no stop (a fund, or none recorded)")
                checks.append(chk)
                continue
            chk["stop"] = stop
            ok, why = market_decidable(ysym, now_utc)
            if not ok:
                chk["note"] = f"market not settled - {why}"
                checks.append(chk)
                continue
            close, why = _v19_settled_px(ysym, now_utc, sig_built)
            if close is None:
                chk["note"] = f"not judged this run: {why}"
                checks.append(chk)
                continue
            chk["close"] = close
            if ctx.get("own_fallback") and ysym not in (ctx.get("seen") or {}):
                # no record to compare with: a split IB has done, or a price IB does not
                # confirm, is not taken for a fall (review 21 Dec 2026)
                ibp = ctx["ib_price"](m["pos"]) if ctx.get("ib_price") else None
                odd = any(x.get("symbol") == ysym and x.get("unexplained")
                          for x in (ctx.get("issues") or {}).get("extra") or [])
                if odd or not ibp or abs(ibp / close - 1.0) > 0.25:
                    chk["note"] = (f"not judged: the V19 record is unreadable and IB "
                                   f"({ibp or 'no price'}, {m['ib_qty']:g} held) does not confirm "
                                   f"the close {close:g}")
                    log(f"  !! V19 {ysym}: {chk['note']}")
                    checks.append(chk)
                    continue
            last, had = (ctx.get("seen") or {}).get(ysym) or (None, None)
            if last and abs(close / last - 1.0) > 0.25:
                # a fall this size is real only if IB's own price and share count say so;
                # otherwise it is a split one side has not finished, or a wrong price
                ibp = ctx["ib_price"](m["pos"])
                odd = any(x.get("symbol") == ysym and x.get("unexplained")
                          for x in (ctx.get("issues") or {}).get("extra") or [])
                if not ibp or abs(ibp / close - 1.0) > 0.25 or odd or m["qty"] < had:
                    chk["note"] = (f"not judged: {close:g} is {close / last - 1:+.0%} from the last "
                                   f"close {last:g}, and IB ({ibp or 'no price'}, {m['ib_qty']:g} "
                                   f"held) does not confirm it")
                    log(f"  !! V19 {ysym}: {chk['note']}")
                    checks.append(chk)
                    continue
            if close <= stop and qty <= 0:
                chk["note"] = "at or below the stop, but every share is V19's fund part - kept"
            elif close <= stop:
                chk["note"] = "SELL"
                orders.append({"symbol": ysym, "action": "SELL", "qty": qty,
                               "kind": "exit", "px_local": close,
                               "reason": f"stop {stop:g} ({chk['stop_from']}): settled close "
                                         f"{close:g} at or below it"})
            else:
                chk["note"] = "above the stop"
        except Exception as e:
            chk["note"] = f"failed: {type(e).__name__}: {str(e)[:80]}"
        checks.append(chk)
    return orders, checks


def _v19_preflight(ib, orders, targets):
    """(ok, rows): IB's what-if answer for each planned BUY, at its planned
    quantity and limit (the quote x (1 + LIMIT_BUFFER) on the tick). ok is
    False when IB would refuse any of them; a cash answer does not count.
    (True, []) when nothing is bought; (True, [note]) when this broker client
    offers no preview (the Web API client does). Places nothing; never raises."""
    buys = [o for o in orders if isinstance(o, dict) and o.get("action") == "BUY"]
    if not buys:
        return True, []
    fn, why = _v19_whatif_client(ib)
    if fn is None:
        log(f"  V19 pre-trade check not available ({why}) - orders go without it")
        return True, [{"skipped": why}]
    import ib_web
    ok, rows = True, []
    for o in buys:
        sym = str(o.get("symbol") or "")
        rec = {"symbol": sym}
        try:
            c = to_ib(sym)
            q = ib.qualifyContracts(c) if c is not None else []
            if not q:
                rec["error"] = "IB could not qualify the instrument"
            else:
                c = q[0]
                px = _num(o.get("px_local")) or _num((targets.get(sym) or {}).get("last"))
                qty = int(o.get("qty") or 0)
                if not px or px <= 0 or qty <= 0:
                    rec["error"] = "no price or quantity to preview"
                else:
                    raw = px * (1 + LIMIT_BUFFER)
                    tick = (jp_tick(raw) if c.currency == "JPY" else
                            hk_tick(raw) if c.currency == "HKD" else 0.01)
                    lim = snap_to_tick(raw, tick)
                    rec.update(qty=qty, limit=lim)
                    rec.update(fn(c, "BUY", qty, lim) or {})
        except Exception as e:
            rec["error"] = str(e)[:200]
        try:
            rec = ib_web.scrub(rec)
        except Exception:
            pass
        err = str(rec.get("error") or "")
        if rec.get("ok") is True and not err:
            rec["verdict"] = "ok"
        elif rec.get("routine_question"):
            rec["verdict"] = "ok - a routine question the order path confirms"
        elif err and any(w in err.lower() for w in V19_PREFLIGHT_CASH_WORDS):
            rec["verdict"] = "cash - converted at send time"
        else:
            rec["verdict"] = "refused"
            ok = False
        log(f"  V19 pre-trade check BUY {rec.get('qty')} {sym} @ {rec.get('limit')}: "
            f"{rec['verdict']}" + (f" ({err})" if err else ""))
        rows.append(rec)
    return ok, rows


def v19_live(ib, state, held, open_trades, open_syms, now_utc, dry, run_stamp, exit_memo,
             sig_built=None):
    """V19 mode: plan, then trade it - at the evening run, on a fresh plan.
    Otherwise (plan refused or stale, or a run outside V19_ORDER_WINDOW_UTC)
    the exits-only stop pass runs instead and nothing is bought. Publishes the
    block with each order's result. Never raises."""
    map0 = dict(state.get("map") or {})      # before a sold holding's entry is cleared
    _v19_clear_closed(state, held, open_syms, dry)
    block, orders, ctx = _v19_plan(ib, state, held, open_trades, now_utc, dry, "live", map0=map0)
    _v19_attribution_alerts(ctx.get("issues"), now_utc, run_stamp, dry)
    _v19_own_alerts(ctx, now_utc, dry)
    day = now_utc.strftime("%Y-%m-%d")
    why_exits_only = []
    if block.get("refused"):
        why_exits_only.append("plan refused")
    elif block.get("stale"):
        why_exits_only.append("book stale")
    if not _v19_in_order_window(now_utc):
        why_exits_only.append("not the evening run - V19 orders go at 23:35 UTC only")
    if why_exits_only:
        block["exits_only"] = "; ".join(why_exits_only)
        orders, checks = _v19_stop_exits(state, ctx, now_utc, sig_built)
        block["stop_checks"] = _v19_jsonable(checks)
        block["orders"] = _v19_jsonable(orders)
    elif ctx.get("fills_complete") is False and any(o["action"] == "BUY" for o in orders):
        block["skips"] = list(block.get("skips") or []) + [
            "the bot's own fills could not be read in full - no V19 buys this run "
            "(a buy that filled since the last capture could be bought twice)"]
        orders = [o for o in orders if o["action"] == "SELL"]
        block["orders"] = _v19_jsonable(orders)
    if V19_PREFLIGHT and not block.get("exits_only") and orders:
        try:
            pf_ok, pf_rows = _v19_preflight(ib, orders, ctx.get("targets") or {})
        except Exception as e:                     # cannot happen; held if it does
            pf_ok, pf_rows = False, [{"verdict": "refused",
                                      "error": f"pre-trade check failed: {str(e)[:120]}"}]
        block["preflight"] = _v19_jsonable(pf_rows)
        if not pf_ok:
            bad = [r for r in pf_rows if r.get("verdict") == "refused"]
            said = "; ".join(f"{r.get('symbol') or '?'}: {r.get('error') or 'no answer'}"
                             for r in bad)[:500]
            ctx["ib_refused"] = {r.get("symbol"): "pre-trade check: " + str(r.get("error") or "no answer")[:80]
                                 for r in bad if r.get("symbol")}
            if any(o["action"] == "SELL" for o in orders):
                block["exits_only"] = ("IB would refuse a planned buy (" + said + ") - "
                                       "nothing from the plan is sent, not even its sells")
                orders, checks = _v19_stop_exits(state, ctx, now_utc, sig_built)
                block["stop_checks"] = _v19_jsonable(checks)
                block["orders"] = _v19_jsonable(orders)
                held_note = ("No V19 order was sent, and nothing was sold for it; "
                             "holdings were checked against their stops only.")
            else:
                gone = {r.get("symbol") for r in bad}
                if None in gone or "" in gone:             # the check itself failed: no buys
                    gone = {o["symbol"] for o in orders}
                orders = [o for o in orders if o["symbol"] not in gone]
                block["skips"] = list(block.get("skips") or []) + [
                    f"{s}: IB would refuse this buy - not sent" for s in sorted(gone)]
                block["orders"] = _v19_jsonable(orders)
                held_note = "Those buys were not sent; the rest of the plan went ahead."
            if not dry:
                _alert(alerts.enqueue, f"v19-preflight-{day}",
                       f"⚠️ V19 pre-trade check at {now_utc:%H:%M} UTC: IB would refuse "
                       f"{said}. {held_note} Check the instrument's trading permission "
                       f"in IBKR (Settings > Trading Permissions) and the dashboard.",
                       once=True)
    _v19_log_plan(block, orders, True)
    if block.get("exits_only"):
        log(f"  V19 exits only ({block['exits_only']}): "
            + (", ".join(f"{c['symbol']} {c.get('note')}" for c in block["stop_checks"])
               or "no managed holding"))
    if block.get("refused") and not dry:
        # the bot's holdings could not be worked out (e.g. its fills unreadable): nothing
        # was checked, so the alert must not say otherwise (review 21 Dec 2026)
        none = bool((ctx.get("issues") or {}).get("errors"))
        _alert(alerts.enqueue, f"v19-refused-{day}",
               f"⚠️ V19 plan REFUSED at {now_utc:%H:%M} UTC: {block['refused']}. No V19 "
               f"buy was sent; "
               + ("NO holding's cut-loss could be checked this run - please look at IBKR. "
                  if none else "holdings were checked against their stops only. ")
               + "Check the target book build (GitHub Actions, v19-target-book) and the "
               "bot log.", once=True)
    elif block.get("stale") and not dry and _v19_in_order_window(now_utc):
        # Calm, once a day: on a market holiday the book cannot move, and that
        # is normal. Repeated trading days without a book are what to look at.
        _alert(alerts.enqueue, f"v19-stale-{day}",
               f"ℹ️ V19 book not updated for the latest close (book {block.get('book_as_of')}, "
               f"settled US close {block.get('settled_close')}): no V19 buys tonight, "
               f"stops still checked. Normal on a market holiday; if it repeats on "
               f"trading days, check the v19-target-book build.", once=True)
    results = []
    try:
        results = _v19_execute(ib, state, held, open_syms, orders, ctx, dry, now_utc,
                               run_stamp, exit_memo)
        _v19_note_stops(state, ctx, dry)
    except Exception as e:
        log(f"  !! V19 orders stopped ({type(e).__name__}: {str(e)[:120]})")
    if _v19_in_order_window(now_utc):
        _v19_own_commit(state, ctx, block, results, now_utc, dry)
    block["results"] = _v19_jsonable(results)
    if not dry:
        _RUN_V19.clear()
        _RUN_V19.update(block)
    return block


def _v19_block(prev):
    """bot_state.json "v19": this live run's block, or the previous file's
    carried over by a publish without a trading run. Never raises."""
    try:
        if _RUN_V19:
            return _v19_jsonable(_RUN_V19)
        pv = prev.get("v19") if isinstance(prev, dict) else None
        return pv if isinstance(pv, dict) else None
    except Exception:
        return None


# ---------------- main reconcile ----------------
def run(dry=False):
    """One trading run. A live run from the command line comes through
    run_locked(), which holds the run lock around all of it; nothing in here
    may take that lock itself."""
    global _FX_REMEMBER
    _FX_REMEMBER = not dry        # --dry must not write the rate memory either
    _RATE_CACHE.clear()
    _STALE_RATES.clear()
    _FX_PENDING.clear()
    _FX_PENDING_CCY.clear()
    _FX_COMMITTED.clear()
    _RESERVE_OK.clear()
    _EARMARK_RUN.clear()
    _EXC_APPLIED.clear()
    _POCKET_RUN.clear()
    _RUN_FILLS.clear()
    # The rules this run trades with, as they are in effect (env included), for
    # publish_state. A --dry run publishes nothing, so it never replaces them.
    _RUN_CONFIG.clear()
    if not dry:
        _RUN_CONFIG.update(effective_config(dry))
    _RUN_MARKET_FILTER.clear()
    del _FILTER_SKIPPED_RUN[:]
    _RUN_KS_SHADOW.clear()
    del _KS_TAGGED_RUN[:]
    _RUN_V19.clear()
    model = live_model()
    if model == "V19":
        # V19 trades from its own book; data.json only feeds the market-filter
        # shadow here, so a failed fetch must not cost a V19 run its orders.
        try:
            data = get_json(SIGNALS_URL)
        except Exception as e:
            log(f"  !! signals unreadable ({str(e)[:100]}) - V19 does not trade from "
                f"them; the market-filter shadow has no index rows this run")
            data = {}
    else:
        data = get_json(SIGNALS_URL)
    actions = [a for a in data.get("actions", []) if a.get("action") in ("BUY", "BUY/HOLD")]
    log(f"signals {data.get('generated')}: {len(actions)} BUY candidates")
    if LIVE_MODEL not in ("D3E1", "V19"):
        log(f"  !! LIVE_MODEL {LIVE_MODEL!r} is not a model - running D3E1, no V19 order")
    log(f"live model: {model}" + (
        " - V19-Cap30-Live trades its target book; no D3+E1 exit or entry runs"
        if model == "V19" else
        f" (V19 dry run {v19_plan_mode()}: planned, logged and published, never sent; "
        f"V19 holdings {'unwound' if V19_UNWIND_ON_ROLLBACK else 'left'} on rollback)"))
    log(f"rules: {TARGET_POSITIONS} slots sized free cash / free slots, cap "
        f"{MAX_ORDER_BASE:,.0f} {BASE_CCY}, kill switch "
        f"{'ON' if KILL_SWITCH else 'off'}, kill switch with timer "
        f"{ks_shadow_config()}, crypto entries blocked, cash parking "
        f"{PARK_MODE}, market filter {market_filter_mode()}, HK entries "
        f"{'on' if HK_ENABLED else 'off'}, FX_CONVERT {'ON' if FX_CONVERT else 'off'}")
    # The market filter, SHADOW only: read from the same data.json, once. It is
    # consulted after every existing check, only to annotate a BUY already
    # decided - see MARKET_FILTER. A missing or malformed key is "unknown" and
    # tags nothing. Guarded on its own: this runs before the exit loop, and a
    # log-only report must never cost the run its exits.
    mf_mode, trend = market_filter_mode(), {}
    try:
        trend = market_trend_of(data) if mf_mode == "shadow" else {}
        if mf_mode == "off":
            log("market filter: off (code flag MARKET_FILTER) - nothing logged or tagged")
        else:
            if MARKET_FILTER != "shadow":
                log(f"  !! market filter: MARKET_FILTER {MARKET_FILTER!r} is not built "
                    f"- only 'shadow' (log only) exists, so it runs as shadow")
            log("market filter (SHADOW - log only, every order is sent as without "
                "it): " + (market_filter_summary(trend) if trend else
                           "data.json carries no usable market_trend - every market "
                           "unknown, nothing will be tagged"))
        if not dry:
            from datetime import datetime as _mf_dt, timezone as _mf_tz
            _RUN_MARKET_FILTER.update({
                "mode": mf_mode,
                "at": _mf_dt.now(_mf_tz.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "markets": json.loads(json.dumps(trend))})
    except Exception as e:
        trend = {}
        log(f"  note: market filter (shadow) report skipped ({str(e)[:100]}) - "
            f"every market unknown, nothing will be tagged")

    ib = IB()
    connect_or_heal(ib, CLIENT_ID, 30)
    # HOST/PORT describe the SOCKET transport only. Under IB_BACKEND=web the
    # shim ignores them entirely and talks to the live account over OAuth, so
    # printing "127.0.0.1:4002 (PAPER)" there would be actively misleading.
    if os.environ.get("IB_BACKEND", "socket").strip().lower() == "web":
        log("connected via IBKR Web API (OAuth) — LIVE account")
    else:
        log(f"connected {HOST}:{PORT} ({'PAPER' if PORT == 4002 else 'LIVE'})")
    state = None                  # until load_state() succeeds: see _save_state_on_abort
    # --dry writes nothing, the conid cache included (review 2026-09-17). Set
    # here, where every conid lookup of the run is still ahead - the signals
    # fetch and the connect above resolve none - and put back in the finally.
    cache_writes_before = _conid_cache_writes(not dry)
    try:
        # The bot's own HKD, from IB's executions, BEFORE net_liq: the exclusion
        # that sizes this run needs it. In memory only - --dry included.
        _POCKET_RUN.update(_sweep_pocket(ib, dry))
        if not dry:
            _drop_pocket_file()   # before any order: a run that dies leaves none
        nl = net_liq(ib)
        warm_fx_memory(ib, actions)
        # (the earmark is frozen below, once working-order reservations are known)
        state = load_state()
        if not dry:
            # Rows an aborted live run sent but could not publish (see
            # _save_state_on_abort), put back at the FRONT of this run's
            # activity, before anything is sent, so they keep their order and
            # their original times (the page matches a fill to a row sent within
            # a few days of it). Popped here, so the save below drops the key:
            # published exactly once by this run's publish_state, or carried
            # again if this run aborts too. --dry leaves them on disk for the
            # next live run.
            carried = state.pop("_unpublished_activity", None) or []
            if not isinstance(carried, list):
                carried = []
            if carried:
                PLACED[:0] = [dict(r) for r in carried if isinstance(r, dict)]
                log(f"  {len(carried)} activity row(s) from an aborted run will be "
                    f"published with this run's")
            # When the current model started: the first live run this code saw
            # in it (for D3E1, the first run of the V19 build). Kept in state
            # across runs, published as config.live_model_since; the page ends
            # the old model's sim lines there. A switch either way restamps it.
            since = state.get("_live_model_since")
            if not (isinstance(since, dict) and since.get("model") == model
                    and isinstance(since.get("at"), str)):
                since = {"model": model,
                         "at": _now_utc().strftime("%Y-%m-%d %H:%M UTC")}
                state["_live_model_since"] = since
                log(f"live model {model} from {since['at']} (first run in this model)")
            _RUN_CONFIG["live_model_since"] = since["at"]
        # --- kill-switch: gates NEW ENTRIES ONLY (checked before the entries
        # loop below). It previously returned HERE, before the exit loop —
        # freezing regime/trailing/time exits exactly when a drawdown is
        # deepest. That fired for real 2026-08-03..06: a Sunday cash
        # WITHDRAWAL left NetLiq 11% under the stale pre-withdrawal peak and
        # every run froze silently for four days (board-predicted 2026-08-01:
        # "the withdrawal case is the dangerous asymmetry"). Exits must never
        # depend on this gate. Since 2026-10-23 the peak also accounts for
        # deposits and withdrawals - see kill_switch_check. Since 2026-10-26 it
        # is OFF (KILL_SWITCH): no check, no HALT row, entries never gated on
        # the peak. The code below is kept whole for the day it comes back.
        if KILL_SWITCH:
            killed, peak, kill_basis = kill_switch_check(state, nl)
        else:
            killed, peak, kill_basis = False, None, "off"
            log("kill switch: OFF (code flag KILL_SWITCH, owner decision "
                "2026-10-26) - entries are not gated on the NetLiq peak")
        # The timed kill switch, SHADOW only (see KS_SHADOW): worked out once,
        # here, from the history and this run's NetLiq, and consulted only to
        # annotate a BUY already decided, at the order below. It never touches
        # `killed`, `free`, sizing or funding. Guarded twice: this runs before
        # the exit loop, and a log-only report must never cost the run its exits.
        ks_tag = None
        try:
            ks_tag = ks_shadow_tag(ks_shadow_view(nl, dry))
        except Exception as e:
            ks_tag = None
            log(f"  note: kill switch shadow skipped ({str(e)[:100]}) - nothing will be "
                f"tagged")
        # The day the HALT row below was added, stamped into state only where
        # that row is published (review 2026-09-17, "A crashed live run saves
        # _kill_noted but throws away the HALT row"): an abort saves state.json
        # but publishes nothing, so a stamp set here reached disk without its
        # row and the same UTC day's next run skipped the notice for good.
        kill_note_day = None
        if killed:
            log(f"KILL-SWITCH: NetLiq {nl:.0f} < {(1-DAILY_LOSS_KILL)*100:.0f}% of "
                f"peak {peak:.0f} ({kill_basis}) — ENTRIES BLOCKED; exits still "
                f"run. A deposit or withdrawal counts once it is in "
                f"data/netliq_history.json 'flows', dated the day the money "
                f"moved. To re-risk after a genuine fall, set _kill_peak_since "
                f"in state.json (see execution/README.md).")
            from datetime import datetime, timezone
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if state.get("_kill_noted") != today:   # one dashboard row per day
                kill_note_day = today
                PLACED.append({"time": datetime.now(timezone.utc)
                               .strftime("%Y-%m-%d %H:%M UTC"),
                               "action": "HALT", "qty": 0, "symbol": "ENTRIES",
                               "limit": "", "ccy": BASE_CCY,
                               "reason": f"kill-switch: NetLiq {nl:.0f} vs "
                                         f"peak {peak:.0f} ({kill_basis})",
                               "status": "notice", "error": ""})
        # No per-position budget here any more: entries are sized from FREE CASH
        # over FREE SLOTS (_free_cash_base), worked out after the exits and the
        # reservations below - computing it here, before `free` exists or
        # while the book is full, would raise ahead of every exit.
        held = held_positions(ib)
        log(f"NetLiq {nl:.0f} {BASE_CCY} | {len(held)} positions")
        # Before the exits: a holding the owner bought by hand and listed in
        # adopt.json is managed from this run on (see adopt_holdings).
        adopt_holdings(state, held, dry)

        # ---- OPEN ORDERS: never double-place against a working order ----
        ib.reqAllOpenOrders()
        ib.sleep(2)
        # The working rows themselves are kept for the V19 plan (its "working"
        # input, read BEFORE this run's own exits are sent).
        open_trades = [t for t in ib.openTrades()
                       if t.orderStatus.status in _WORKING_STATUS]
        open_syms = {t.contract.symbol for t in open_trades}
        if open_syms:
            log(f"open orders already working: {sorted(open_syms)} — will not duplicate")
        # Same book, read for a different purpose: cash that working orders have
        # already claimed must not look spendable to this run.
        reserve_working_cash(ib)
        # Freeze the earmark for this run, AFTER the reservations above are
        # known. Two reasons for each half. Frozen, because the cap rises the
        # moment the bot buys HKD, so re-deriving it per call would re-earmark
        # the very HKD just converted and make the next candidate convert again.
        # After reserve_working_cash, because the cap must be taken against cash
        # that is not already claimed by a working order - capping against the
        # raw balance double-counts it against _FX_COMMITTED and drives
        # _spendable_base negative. Still before any conversion can move the
        # balance, which is what "frozen" is for. The exclusion inside is the
        # run's pocket-aware one - with no pocket, exactly min(marker, cash).
        _EARMARK_RUN["base"] = min(
            earmark.exclusion(cash_by_ccy(ib).get(BASE_CCY, 0.0), _run_pocket()),
            max(0.0, cash_by_ccy(ib).get(BASE_CCY, 0.0)
                - _FX_COMMITTED.get(BASE_CCY, 0.0)))

        # A V19 buy an earlier run sent is tagged "model": "V19" only once its
        # fill is seen - before the exits, so a rollback run unwinds it (both
        # models; a no-op with nothing pending).
        _v19_settle_pending(state, open_syms, _now_utc(), dry)
        if model == "D3E1":
            _v19_drop_pending(state, dry)

        # ---- alert-only memo of earlier exits (see _exit_alerts_open) ----
        # Read here and never consulted by a decision below. Under --dry it is
        # neither read nor written, and nothing is queued: a preview writes nothing.
        from datetime import datetime as _dt, timezone as _tz
        run_stamp = _dt.now(_tz.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        exit_memo = {} if dry else (_alert(_exit_alerts_open, held, state) or {})

        # ONE instant for every market decision in this run, exits and entries
        # alike, so a run straddling a settle boundary cannot judge a market
        # both ways (see market_decidable).
        decide_now = _now_utc()
        # ...and the build the decisions read must have started after the close
        # it is judged on (see _build_behind_close). Entries read data.json's
        # generated_at; an exit reads its card's, else data.json's. Without one
        # at all a market is decided on the clock alone, exactly as before -
        # said once per run, since every decision then rests on the clock.
        sig_built, sig_raw = _generated_at(data)
        if sig_built is None:
            log(f"!! signals carry no usable generated_at "
                f"({'missing' if sig_raw is None else repr(str(sig_raw)[:40])}) - "
                f"entries are judged on the clock alone this run, and so are exits "
                f"whose card has none")
        stale_day = decide_now.strftime("%Y-%m-%d")
        # markets deferred for a pre-close build, for the after-close alarm
        # after the entry loop (_post_close_alarm). Bookkeeping only.
        build_deferred = {}

        # ---- EXITS first (free up cash + capital) ----
        # D3+E1 only: in V19 mode the plan below decides every sale.
        for sym_local, (pos, qty) in (list(held.items()) if model == "D3E1" else []):
            ysym = state.get("map", {}).get(sym_local)
            if not ysym:
                continue
            if sym_local in open_syms:
                continue                     # an order for it is already working
            decidable, why = market_decidable(ysym, decide_now)
            if not decidable:
                # The WHOLE close-based evaluation waits for a finished bar: no
                # hw/stop ratchet on an intraday print, no entry_date backfill,
                # no regime, trailing or time stop. `continue` also keeps this
                # symbol away from _exit_alerts_not_firing - a rule that was not
                # evaluated did not "not fire", so its memo record stays put.
                log(f"  {ysym}: exit rules deferred to a finished bar - {why}")
                continue
            if why.startswith("!!"):
                log(f"  {ysym}: {why}")
            if _v19_unwinding(state, ysym):
                # Rolled back from V19: a holding a V19 run bought is sold at
                # the next open, before any D3+E1 rule or card is consulted.
                _v19_unwind(ib, state, pos, sym_local, ysym, qty, dry, exit_memo,
                            run_stamp)
                continue
            try:
                product = get_json(PRODUCTS_URL + safe_name(ysym) + ".json")
                card = product["card"]
            except Exception as e:
                # Still skipped - nothing can be judged without the card - but
                # no longer in silence (board review 2026-09-21). `continue`
                # keeps it away from _exit_alerts_not_firing, as before. Only a
                # 404 (the build has no card for it) is alerted: a timeout is
                # usually a passing blip and the next run fetches again.
                log(f"  !! {ysym}: product card unavailable ({str(e)[:80]}) - exit "
                    f"rules NOT evaluated this run ({abs(qty)} held under {sym_local})")
                if not dry and getattr(e, "code", None) == 404:
                    _alert(_card_missing_alert, stale_day, ysym, sym_local, abs(qty))
                continue
            built = _generated_at(product)[0]
            if built is None:
                built = sig_built
            behind = _build_behind_close(ysym, built, decide_now)
            if behind:
                # Deferred exactly like the clock deferral above, and for the
                # same reason: the card's newest bar is not that close. No
                # ratchet, no rule, no _exit_alerts_not_firing.
                log(f"  {ysym}: exit rules deferred to a fresh build - {behind[0]}")
                if not dry:
                    _alert(_stale_signals_alert, stale_day, ysym, built, behind[1])
                    _alert(_note_build_deferral, build_deferred, ysym, built,
                           behind[1], True)
                continue
            price = card.get("price")
            sma200 = card.get("sma200")
            atr = card.get("atr") or 0
            st = state.setdefault("pos", {}).get(ysym, {})
            # exact trailing stop maintained here (server-side high-water)
            hw = max(st.get("hw", price or 0), price or 0)
            k = 2.0 if (price and st.get("entry") and price >= st["entry"] + 1.5 * atr) else 3.5
            trail = max(st.get("stop", 0), hw - k * atr) if atr else st.get("stop", 0)
            st.update(hw=hw, stop=trail)
            if not st.get("entry_date"):
                # hand-over: positions opened before the time stop existed get
                # their TRUE entry date from the fills ledger (never today's,
                # which would grant them a fresh 60 bars only as last resort)
                from datetime import date
                bf = ledger_entry_date(sym_local)
                st["entry_date"] = bf or date.today().isoformat()
                log(f"  {ysym}: entry_date backfilled -> {st['entry_date']}"
                    f" ({'ledger' if bf else 'TODAY — no ledger fill found'})")
            state["pos"][ysym] = st
            bars = bars_held(st["entry_date"])
            sell = None
            if sma200 and price and price < sma200:
                sell = "regime break (close < SMA200)"
            elif trail and price and price <= trail:
                sell = f"trailing stop {trail:.2f}"
            elif MAX_HOLD_BARS and bars >= MAX_HOLD_BARS and price:
                # `and price` guard: unlike regime/trail, the time stop needs no
                # price to DECIDE — but place() prices its sanity check off it,
                # so a null-price card here would abort the whole run (and with
                # it every later exit + all entries). Skip loudly instead.
                sell = f"time stop ({bars} bars >= {MAX_HOLD_BARS})"
            elif MAX_HOLD_BARS and bars >= MAX_HOLD_BARS:
                log(f"  !! {ysym}: time stop due ({bars} bars) but card price is "
                    f"null — deferred to next run")
            if sell and qty > 0:
                log(f"EXIT {ysym}: {sell}")
                # route through a clean SMART contract — the raw position
                # contract requests direct routing (Error 10311 rejections)
                xc = to_ib(ysym)
                sold = None
                if xc is not None:
                    qx = ib.qualifyContracts(xc)
                    if qx:
                        sold = qx[0]
                # held and state['map'] are keyed by IB symbol, and two listings
                # can share one: SAN.MC (Santander) and SAN.PA (Sanofi) are both
                # "SAN". The map can then name the OTHER instrument, and selling
                # its contract for this position's quantity leaves a short in a
                # stock never held (review 2026-09-17, reproduced: SELL 91 of
                # conId 12003 against 14 held). The quantity belongs to the
                # position, so never sell a contract that is not the position's.
                held_cid = getattr(pos.contract, "conId", 0) or 0
                card_cid = (getattr(sold, "conId", 0) or 0) if sold is not None else 0
                if held_cid and card_cid and held_cid != card_cid:
                    sold_held = _sells_by_conid()
                    log(f"  !! {ysym}: CONTRACT MISMATCH - {ysym} resolves to conId "
                        f"{card_cid} but the {abs(qty)} held under {sym_local} is "
                        f"conId {held_cid}; state['map'] names the wrong instrument. "
                        + ("Selling the HELD contract by its conId, not the card's."
                           if sold_held else
                           "This backend cannot route the held contract - NO order."))
                    if not dry:
                        _alert(_exit_contract_mismatch_alert, ysym, sym_local,
                               abs(qty), sell, held_cid, card_cid, sold_held, run_stamp)
                    if not sold_held:
                        continue
                    sold = pos.contract
                xst = place(ib, sold if sold is not None else pos.contract,
                            "SELL", abs(qty), price, dry, reason=sell, mkt=True)
                # The verdict used to be thrown away here, so a refused exit was
                # a dashboard row nobody saw (BEN: refused 5 times over ~35 h).
                # Alert only - the exit is not retried or re-decided on it.
                if not dry:
                    _alert(_exit_alerts_sent, exit_memo, ysym, abs(qty), sell,
                           xst, run_stamp)
            elif not sell and price and not dry:
                # Evaluated with a real price and the rule did not fire. A null
                # price proves nothing about the rule, so that record is left
                # for a run that can judge it, as are symbols skipped above.
                _alert(_exit_alerts_not_firing, exit_memo, ysym, abs(qty), run_stamp)

        # ---- V19 (2026-12-15): after the exits, before the entries ----
        # D3E1 mode: the plan V19 WOULD send, from the same reads (positions and
        # working orders as they stood before this run's exits), logged and
        # published, never sent. V19 mode: the plan is traded here, sells first.
        # (D3E1 mode: the dry run comes after the entries - see v19_shadow.)
        v19_committed = dict(_FX_COMMITTED)          # the claims before the entries
        if model == "V19":
            v19_live(ib, state, held, open_trades, open_syms, decide_now, dry,
                     run_stamp, exit_memo, sig_built=sig_built)
        else:
            try:
                _v19_untag_sold(state, held, open_syms, dry)
            except Exception as e:
                log(f"  note: V19 tag clean-up skipped ({str(e)[:80]})")

        # ---- ENTRIES (tier, then top score first, up to free slots) ----
        # working BUY orders consume slots too: with two trading runs a day, a
        # 23:35 order still unfilled at the 10:00 London catch-up would
        # otherwise let the bot open a 16th position (attempted live on
        # 2026-07-31; only IB's rejection stopped it). The validated engine
        # counts pending the same way: free = slots - positions - pending.
        # PARK_SYMBOL is cash, not a stock: neither a holding of it nor a
        # working order for it takes one of the 15 slots, or parking would
        # shrink every entry it exists to fund.
        pending_buys = {t.contract.symbol for t in ib.openTrades()
                        if t.orderStatus.status in _WORKING_STATUS
                        and t.order.action == "BUY"
                        and getattr(t.contract, "secType", "") != "CASH"
                        and t.contract.symbol not in held
                        and t.contract.symbol != PARK_SYMBOL}
        if pending_buys:
            log(f"working BUY orders hold {len(pending_buys)} slot(s): "
                f"{sorted(pending_buys)}")
        free = (TARGET_POSITIONS
                - len([s for s, (_, q) in held.items() if q > 0 and s != PARK_SYMBOL])
                - len(pending_buys))
        if killed:
            free = 0                     # kill-switch: no new entries, exits ran
        if model == "V19":
            free = 0                     # V19 mode: no D3+E1 entry; the plan bought
        # ---- SIZING: free cash / free slots, ONCE per run (2026-10-26) ----
        # Owner decision, replacing NetLiq / TARGET_POSITIONS. Worked out here -
        # after the exits, after reserve_working_cash and the earmark freeze -
        # and never again this run: `free -= 1` below also runs for a REJECTED
        # order, so re-dividing per candidate would pour the cash of every
        # refused name into fewer, larger ones. Any failure reading the cash
        # places NO entries this run, and only that: the exits have already
        # run, and state is saved and published below as usual.
        per_slot = 0.0
        if free > 0 and _RESERVE_OK.get("ok") is not True:
            # A working order whose cash could not be reserved - a hand MARKET
            # buy has no lmtPrice, or the order book itself was unreadable -
            # still owns money that free cash would count as spare. NetLiq/15
            # usually left that money alone by accident; free cash / free slots
            # spends every free dollar, so it would turn the old reservation
            # gap into a real overdraft (review 2026-10-26: a working MKT BUY
            # 100 7272 had its yen converted for US entries, then filled into
            # about JPY -140k). The same rule as an owed balance with no rate:
            # a claim of unknown size is not guessed at - no entries this run.
            log("  !! a working order's cash could not be reserved (unpriced or "
                "unreadable order book) - NO entries this run; the exits ran "
                "and state is saved as usual")
            free = 0
        if free > 0:
            try:
                free_cash, parts = _free_cash_base(ib)
                per_slot = free_cash / free
                log(f"sizing: free cash {free_cash:,.0f} {BASE_CCY} "
                    f"({', '.join(parts) or 'none'}) / {free} free slot(s) = "
                    f"{per_slot:,.0f} per slot, cap {MAX_ORDER_BASE:,.0f}")
            except Exception as e:
                log(f"  !! free cash unreadable ({str(e)[:120]}) - NO entries this "
                    f"run; the exits ran and state is saved as usual")
                free, per_slot = 0, 0.0
            if free > 0 and not per_slot > 0:
                log("  no free cash to size an entry - no entries this run")
                free = 0
        usd_short = False                # a USD entry was short of cash (parking)
        # IB symbols this run has already sent (or, under --dry, would send) a
        # BUY for -> the Yahoo symbol. held and open_syms were read before the
        # loop, so on their own they let two listings that share one IB symbol
        # both be bought in one run: SAN.MC (Santander) and SAN.PA (Sanofi) are
        # both "SAN", state['map']['SAN'] kept only the second, and the next
        # run's exit sold Sanofi for Santander's quantity (review 2026-09-17).
        # One IB symbol, one instrument, one map key.
        entered_syms = {}
        for a in sorted(actions, key=entry_rank):
            if free <= 0:
                break
            ysym = a["symbol"]
            if is_crypto_entry(a):
                # Before to_ib/qualify: no slot, no Web API call, no state write.
                log(f"  skip {ysym}: crypto is not traded by this bot (PAXOS is "
                    f"not offered by IBKR HK; the crypto sleeve is on hold)")
                continue
            if str(ysym).upper() == PARK_SYMBOL:
                log(f"  skip {ysym}: the cash-parking ETF is never a stock entry")
                continue
            c = to_ib(ysym)
            if c is None:
                continue
            q = ib.qualifyContracts(c)
            if not q:
                log(f"  skip {ysym}: IB could not qualify"); continue
            c = q[0]
            if str(getattr(c, "secType", "") or "").upper() == "CRYPTO":
                log(f"  skip {ysym}: qualified as crypto - not traded by this bot")
                continue
            if c.symbol in held or c.symbol in open_syms or c.symbol in entered_syms:
                # held, an order is already working, or entered this run. Said
                # only when the key belongs to ANOTHER listing: a held name's own
                # BUY/HOLD signal is routine and stays as quiet as it always was.
                owner = entered_syms.get(c.symbol) or state.get("map", {}).get(c.symbol)
                if c.symbol in entered_syms or (owner and owner != ysym):
                    log(f"  skip {ysym}: IB symbol {c.symbol} is already taken by "
                        f"{owner or 'a working order'} - two instruments may not "
                        f"share one state['map'] key")
                continue
            price = a.get("price") or 0
            if price <= 0:
                continue
            decidable, why = market_decidable(ysym, decide_now)
            if not decidable:
                # The BUY was signalled on a bar still in session. Skipped
                # without a slot: a later run re-reads the signal on the close.
                log(f"  skip {ysym}: entry deferred to a finished bar - {why}")
                continue
            if why.startswith("!!"):
                log(f"  {ysym}: {why}")
            behind = _build_behind_close(ysym, sig_built, decide_now)
            if behind:
                # The signal came from a build older than that close: deferred
                # like the clock deferral above, without a slot.
                log(f"  skip {ysym}: entry deferred to a fresh build - {behind[0]}")
                if not dry:
                    _alert(_stale_signals_alert, stale_day, ysym, sig_built, behind[1])
                    _alert(_note_build_deferral, build_deferred, ysym, sig_built,
                           behind[1], False)
                continue
            notional = min(per_slot, MAX_ORDER_BASE)         # in BASE_CCY
            ccy = currency_of(ysym)
            blocked = entry_blocked_reason(ysym, ccy)
            if blocked:
                log(f"  skip {ysym}: {blocked}")
                continue
            # rate = BASE_CCY per 1 <ccy> (via direct pair or USD cross)
            rate = fx_rate(ib, ccy, BASE_CCY) if ccy != BASE_CCY else 1.0
            if not rate or rate != rate or rate <= 0:
                log(f"  skip {ysym}: no {ccy}/{BASE_CCY} rate to size order")
                continue
            # LSE quotes in PENCE while the GBP rate is per POUND, so
            # notional/rate/price lands 100x too small: BP.L at 539.7 (= GBP
            # 5.40) sizes to 2 shares, ~HK$114 against a HK$14,274 budget, and
            # AZN.L shows 12,006 for a GBP 120 share. Nothing scales GBX
            # anywhere in engine/ or execution/. This was invisible while
            # lot_size wrongly returned 100 for every market - 2 // 100 * 100 = 0
            # silently dropped it - and correcting lot_size unmasks it: the stub
            # order WOULD be placed and would consume a full position slot for
            # 0.8% of its budget, with the trailing- and time-stop machinery
            # running on it. Four LSE names are WATCH right now, one dip from a
            # BUY. Skip the market until the pence scaling is fixed at the price
            # boundary; that is a data-layer change and a separate decision.
            if str(ccy).upper() == "GBP":
                log(f"  skip {ysym}: LSE prices are in pence and not scaled yet "
                    f"— sizing would be 100x too small")
                continue
            # ORDER VALUE GUARD (2026-10-26, with the HK$50k cap). Re-price at
            # IB's own quote BEFORE sizing. place() re-bases the limit to that
            # quote but keeps the share count, and IB's order-value warning is
            # auto-confirmed (ib_orders.py), so a signal price 10x too low would
            # otherwise go out as an order 10x the cap, funded at the wrong
            # price - a margin loan. More than ENTRY_MOVE_MAX apart, one of the
            # two prices is wrong and the entry is skipped (no slot: the next
            # run reads both again). Within it, size and fund at the HIGHER of
            # the two, and hand place() this same quote.
            live = live_base_price(ib, c, price)
            try:
                live = float(live)
            except (TypeError, ValueError):
                live = price
            if not (live == live and live > 0):
                live = price
            if abs(live / price - 1.0) > ENTRY_MOVE_MAX:
                log(f"  skip {ysym}: IB's quote {live:g} is {live / price - 1:+.1%} "
                    f"from the signal price {price:g} - beyond the "
                    f"{ENTRY_MOVE_MAX:.0%} guard, so one of them is wrong; not "
                    f"sized on either")
                continue
            px = max(price, live)
            # ONE FUNDING PASS: clamp the order to what ensure_ccy can actually
            # pay - the cash already in its currency plus the single largest
            # other balance (fund_from_nonbase never pools two). Free cash split
            # across USD, JPY and EUR can size a slot no one conversion pays
            # for, and that entry would fail funding on every run. A read error
            # here skips this candidate only.
            try:
                fundable = _fundable_base(ib, ccy, rate)
            except Exception as e:
                log(f"  skip {ysym}: cannot read the cash that would fund it "
                    f"({str(e)[:100]})")
                if ccy == "USD":
                    usd_short = True
                continue
            if fundable < notional * (1.0 + LIMIT_BUFFER):
                log(f"  {ysym}: one funding pass can pay ~{max(0.0, fundable):,.0f} "
                    f"{BASE_CCY} - order cut from {notional:,.0f}")
                notional = max(0.0, fundable / (1.0 + LIMIT_BUFFER))
                if ccy == "USD":
                    usd_short = True
            shares = int(notional / rate / px)
            lot = lot_size(ib, c)
            if lot <= 0:
                # A board-lot venue whose lot we could not establish. Skipping
                # is the only safe move: sizing on a guess sends an odd lot,
                # which SEHK's continuous market will not auto-match. lot_size
                # has already logged the reason - for HKD that the code is not
                # in HKEX's table, which IB has no say in - so do not restate a
                # cause here.
                log(f"  skip {ysym}: {ccy} board lot unknown "
                    f"— will not risk an odd lot")
                continue
            if lot > 1:
                shares = (shares // lot) * lot      # exchange board-lot multiple
                if shares <= 0:
                    log(f"  skip {ysym}: 1 board lot ({lot} sh ~"
                        f"{int(lot*px*rate):,} {BASE_CCY}) exceeds the position size")
                    continue
            if shares <= 0:
                continue
            # Backstop of the guard: by construction shares x px <= notional <=
            # the cap, and the limit adds LIMIT_BUFFER at most. Anything above
            # cap x 1.01 means a sizing input was wrong - never send it.
            value = shares * px * rate * (1.0 + LIMIT_BUFFER)
            if value > MAX_ORDER_BASE * 1.01:
                log(f"  !! skip {ysym}: {shares} x {px:g} would be worth ~{value:,.0f} "
                    f"{BASE_CCY}, above the {MAX_ORDER_BASE:,.0f} cap - not sent")
                continue
            # Fund only once the order is known to be placeable. Converting
            # ABOVE this point bought currency for candidates that then hit
            # `continue`: on 2026-09-04 three JP names each converted ~1,847 USD
            # and only 7733 ever became an order. Sizing on the ROUNDED share
            # count also stops us converting for the fraction that board-lot
            # rounding just discarded.
            if not ensure_ccy(ib, ccy, shares * px * rate, dry):
                # The cash is not in the account. Skip WITHOUT consuming a slot
                # or writing state - the signal is re-evaluated next run, by
                # which time a working conversion may have filled.
                log(f"  skip {ysym}: {ccy} funding did not complete")
                if ccy == "USD":
                    usd_short = True
                continue
            # The engine's signal kind ("E" or "D3", D3+E1 model) rides in the
            # History row, so a D3 entry can be told from an E one afterwards.
            kind = re.sub(r"[^A-Za-z0-9]", "", str(a.get("signal") or ""))[:8]
            # Market filter, SHADOW: asked only here, after every check above
            # has passed and the order is about to go out exactly as it would
            # without the filter - so it can annotate, never decide. A live
            # filter would skip before the slot and the funding; that is not
            # built (see MARKET_FILTER).
            hit = shadow_filter_hit(a, trend) if mf_mode == "shadow" else None
            n_rows = len(PLACED)
            st = place(ib, c, "BUY", shares, price, dry,
                       reason=f"entry signal{' ' + kind if kind else ''}, score "
                              f"{a.get('score')}", quote=live)
            if hit and (dry or len(PLACED) > n_rows):
                # sent (or, under --dry, would be): log it, tag its History
                # row, record it. A BUY declined at the confirm prompt was not
                # sent, so there is nothing the filter would have stopped.
                shadow_filter_note(state, ysym, hit, PLACED[n_rows:], dry)
            if ks_tag and (dry or len(PLACED) > n_rows):
                # The timed kill switch, SHADOW: the same place and the same
                # test - after every check above, the order already out. Its
                # own field on the row, never the filter's "shadow".
                ks_shadow_note(ysym, ks_tag, PLACED[n_rows:])
            if st != "REJECTED":
                # The IB symbol is taken for the rest of this run (see
                # entered_syms). A refusal leaves it free: nothing was bought.
                entered_syms[c.symbol] = ysym
                # Reserve what this order will spend. CashBalance is not debited
                # until settlement, so without this the next same-currency
                # candidate reads the SAME cash as free and is funded from it
                # too - both fill at the open and the currency goes negative,
                # which IB settles as a margin loan against the HKD balance.
                # This is the stock-side twin of _FX_COMMITTED, and the reason
                # _spendable exists at all.
                # Reserve at the LIMIT, not the signal price: place() sends
                # price * (1 + LIMIT_BUFFER), so reserving the bare price
                # under-counts every order by the buffer - and at the higher of
                # the signal price and IB's quote, which is where place() may
                # have re-based it. Commission is still not modelled anywhere,
                # so this remains a slight under-estimate of the true cost -
                # erring small, but knowingly.
                _FX_COMMITTED[ccy] = (_FX_COMMITTED.get(ccy, 0.0)
                                      + shares * px * (1.0 + LIMIT_BUFFER))
            # NEVER in dry: place() returned before transmitting, so recording
            # an entry price, a high-water mark and a stop here would seed a
            # position the account does not hold - and the trailing- and
            # time-stop machinery would then run against it on the next live
            # run. The slot (`free`) is still consumed either way: a preview
            # that re-used the same slot for every candidate would report 15
            # orders where a live run places one.
            if not dry:
                state.setdefault("map", {})[c.symbol] = ysym
                from datetime import date
                state.setdefault("pos", {})[ysym] = {"entry": price, "hw": price,
                                                     "stop": a.get("stop") or 0,
                                                     "entry_date": date.today().isoformat()}
            free -= 1
        # ---- the after-close update alarm: message only (2026-11-17) ----
        # After both loops, so one alert per market can name its deferred
        # holdings and candidates together. Every order of this run is already
        # decided; nothing here can change one. Live runs only.
        if build_deferred and not dry:
            n_alarm = _alert(_post_close_alarm, build_deferred, decide_now)
            if n_alarm:
                log(f"  after-close update alarm: {n_alarm} alert(s) queued; "
                    f"deferred on a build from before the close: "
                    f"{', '.join(sorted({k[0] for k in build_deferred}))}")
        if mf_mode == "shadow" and _FILTER_SKIPPED_RUN:
            log(f"shadow market filter: {len(_FILTER_SKIPPED_RUN)} BUY(s) this run "
                f"would have been skipped - "
                + ", ".join(f"{r['symbol']} ({r['market']})" for r in _FILTER_SKIPPED_RUN)
                + "; all were sent (log only)")
        if ks_tag and _KS_TAGGED_RUN:
            log(f"shadow kill switch: {len(_KS_TAGGED_RUN)} BUY(s) this run would have "
                f"been blocked - {', '.join(_KS_TAGGED_RUN)}; all were sent (log only)")
        # ---- cash parking: SHADOW only - one log line, nothing placed ----
        # After the entries, so it sees the USD they claimed. Guarded on its own:
        # a report must never cost the run its save and publish below.
        if model == "V19":
            log(f"cash parking: off in V19 mode ({PARK_SYMBOL} shadow not run)")
        else:
            try:
                park_idle_usd(ib, held, open_syms, per_slot, nl, usd_short)
            except Exception as e:
                log(f"  note: cash-parking (shadow) report skipped ({str(e)[:100]})")
            # The V19 dry run and IB's what-if for every V19 instrument, AFTER
            # every D3+E1 order of this run is out: nothing they read can come
            # before an entry's own read, or delay one. What-if at most once a
            # day per instrument.
            v19_blk = v19_shadow(ib, state, held, open_trades, decide_now, dry,
                                 committed=v19_committed)
            v19_permission_check(ib, state, v19_blk, decide_now, dry)
        if dry:
            # --dry is READ-ONLY, all the way out. save_state would persist this
            # run's in-memory bookkeeping (peak NetLiq, ratcheted trailing
            # stops, backfilled entry dates) for orders that were never sent,
            # and publish_state does far more than its name suggests: it
            # rewrites data/bot_state.json and netliq_history.json, sweeps the
            # fills and dividend ledgers, rebuilds the tax report, then commits
            # and pushes - so a preview would land on the live dashboard.
            # --publish-only remains the way to refresh the dashboard and is
            # unaffected by this branch.
            log("--dry: state.json NOT written, nothing published — this run "
                "changed no file and pushed no commit")
        else:
            _write_pocket_file()
            if kill_note_day:
                # With the row it stamps: publish_state below carries PLACED,
                # HALT row included. An aborted run never gets here, so it
                # saves the previous _kill_noted and the next run adds the row.
                state["_kill_noted"] = kill_note_day
            save_state(state)
            publish_state(ib, state, nl)
        log("done.")
    except BaseException as e:
        # BaseException, not Exception: a Ctrl-C at a CONFIRM prompt after an
        # earlier order went out loses the same map entries as a 500 does.
        _save_state_on_abort(state, dry, e)
        raise
    finally:
        # The pocket belongs to this run. A later net_liq in the same process
        # must read the pocket FILE like every other out-of-run caller.
        _POCKET_RUN["active"] = False
        if cache_writes_before is not None:
            _conid_cache_writes(cache_writes_before)
        ib.disconnect()


def publish_only():
    """Connect, read the account, publish state for the dashboard — trade nothing."""
    ib = IB()
    connect_or_heal(ib, CLIENT_ID + 3, 25)
    try:
        publish_state(ib, load_state(), net_liq(ib))
    finally:
        ib.disconnect()


def run_locked():
    """A LIVE trading run, under the run lock (runlock.py) - what main() runs.

    The lock is taken before the signals are read or IB is connected, and held
    until run() returns: exits, entries, save_state and publish_state all inside
    it. So the phone-command poller cannot send a SELL between this run's
    order-book read and its own exit for the same holding (board review
    2026-09-21: both could be sent, both fill at the open, and the account is
    left short a position no exit path ever closes). The poller does not queue
    behind a run: it skips its turn and its commands wait, un-done, for the next
    poll, which then reads a book that already holds this run's exits.

    Nothing inside run() may take the lock again: it is an OS lock on an open
    file, and a second hold() in this same process would fail against the
    first. --dry takes no lock at all (main() calls run(dry=True) directly): it
    sends and writes nothing, and a preview must not hold up the poller or a
    real run. A run that cannot get the lock logs, alerts and exits
    RUN_LOCK_EXIT, having read and sent nothing.

    runlock is imported here, where it is used: a process that only imports
    this module (the publisher, the tests' own harnesses) never needs the lock
    path."""
    import time
    import runlock
    t0 = time.monotonic()
    with runlock.hold("ib_bot", wait_s=RUN_LOCK_WAIT_S) as got:
        waited = time.monotonic() - t0
        if not got:
            log(f"!! could not take the run lock ({runlock.LOCK_FILE}) within "
                f"{waited:.0f}s - another process that sends orders still holds "
                f"it. NOTHING was read or sent this run")
            _alert(_run_lock_alert, waited, runlock.LOCK_FILE)
            raise SystemExit(RUN_LOCK_EXIT)
        if waited >= 5:
            log(f"run lock taken after {waited:.0f}s (another order-sending "
                f"process held it)")
        return run(dry=False)


def main(argv=None):
    """CLI dispatch. A function rather than bare __main__ body so the flag
    handling below is reachable from test_dry_run.py - an untested dispatch is
    how `--publish-only --dry` came to ignore --dry in the first place."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true",
                    help="compute + print; place nothing and write nothing")
    ap.add_argument("--publish-only", action="store_true",
                    help="just refresh the dashboard state (hourly cron)")
    args = ap.parse_args(argv)          # None -> sys.argv, exactly as before
    if args.publish_only:
        # --dry must never write, whatever else is on the command line. This
        # branch used to ignore it outright, so `--publish-only --dry` ran the
        # full publish: bot_state.json, the NetLiq series, the fills and
        # dividend sweeps, the tax report, a commit and a push. There is nothing
        # to preview here - publish_only() places no orders - so honour the flag
        # by doing nothing and saying so.
        if args.dry:
            log("--publish-only with --dry: nothing done. There are no orders "
                "to preview, and --dry may not write or publish. Drop --dry to "
                "refresh the dashboard.")
        else:
            publish_only()
    else:
        if PORT == 4001 and CONFIRM_FIRST is False and not args.dry:
            log("*** LIVE + UNATTENDED mode ***")
        # Here, not inside run(): this also covers what fails BEFORE run()'s
        # own try - the signals fetch, the connect. Exception, not
        # BaseException: a Ctrl-C at a CONFIRM prompt means the operator is at
        # the terminal already, and a run that could not take the run lock
        # (SystemExit) has sent its own alert. Live only - --dry writes
        # nothing, the alert spool included. The ORIGINAL exception is
        # re-raised, so the traceback and the exit code are what they were.
        try:
            if args.dry:
                run(dry=True)             # no lock: see run_locked
            else:
                run_locked()
        except Exception as e:
            if not args.dry:
                _alert(_run_died_alert, e)
            raise


if __name__ == "__main__":
    main()
