#!/usr/bin/env python3
"""Action + P&L digest to Telegram, for MANUAL execution while the IB gateway
cannot log in (IBKR forced passkey 2FA, 2026-08-24).

READ-ONLY BY CONSTRUCTION. It places no orders, opens no IB connection, and
imports nothing from ib_bot.py. It replays ib_bot.py's exit/entry decision rules
against the published dashboard - the same source the live bot reads - and
reports what the bot WOULD do, for the operator to place by hand.

Two entry points share build_report():
    daily_signal.py            cron, 23:40 UTC - sends and updates the P&L baseline
    telegram_poll.py /update   on demand - sends WITHOUT touching the baseline,
                               so the "Today" figure keeps measuring from the
                               last scheduled run rather than from the last tap.

Config (never in the repo): /root/telegram.env, mode 600
    TELEGRAM_TOKEN=...
    TELEGRAM_CHAT_ID=...
"""
import html
import json
import math
import os
import re
import sys
import datetime
import urllib.error
import urllib.request
import urllib.parse

import earmark
# The bot's session table and settle rule, shared rather than copied: stdlib
# only and 3.9-safe, so importing it keeps this module free of ib_bot.
import market_clock

BASE = "https://btctree.github.io/multi-product-signals/"
PRODUCTS = BASE + "products/"
REPO = os.environ.get("MPS_REPO", "/root/multi-product-signals")
STATE = os.path.join(REPO, "execution", "state.json")
BOT_STATE = os.path.join(REPO, "data", "bot_state.json")
NETLIQ_HIST = os.path.join(REPO, "data", "netliq_history.json")
PREV = os.environ.get("MPS_PREV", "/root/daily_signal_prev.json")
MANUAL = os.environ.get("MPS_MANUAL", "/root/manual_state.json")
ENVF = os.environ.get("MPS_ENV", "/root/telegram.env")

# mirrors ib_bot.py
TARGET_POSITIONS = int(os.environ.get("TARGET_POSITIONS", "15"))
MAX_ORDER_BASE = float(os.environ.get("MAX_ORDER_BASE", "50000"))   # HK$50k since 2026-10-26
LIMIT_BUFFER = float(os.environ.get("LIMIT_BUFFER", "0.005"))
MAX_HOLD_BARS = int(os.environ.get("MAX_HOLD_BARS", "60"))
DAILY_LOSS_KILL = float(os.environ.get("DAILY_LOSS_KILL", "0.08"))
# ib_bot.KILL_SWITCH: the 8% NetLiq kill switch is OFF since 2026-10-26 (owner
# decision) - in the bot AND here, or the digest would list no BUYs on a day the
# bot buys. A code flag in both files; change them together. kill_switch.py
# stays: this module imports it whenever the flag is on.
KILL_SWITCH = False
# ib_bot.PARK_SYMBOL: parked cash (shadow-only for now), never a stock slot,
# never a SELL line - the stock exit rules do not apply to it.
PARK_SYMBOL = "SGOV"
# ib_bot.SIZING_SKIP_CCY: the owner's month-end pass-through GBP is not sized on.
SIZING_SKIP_CCY = ("GBP",)
# ib_bot.OWN_BASE_MARGIN: kept off the bot's own HKD for fees booked elsewhere.
OWN_BASE_MARGIN = 100.0
# ib_bot.MARKET_FILTER: the per-country market filter runs in SHADOW mode (log
# only, owner decision 2026-10-26) - the bot still buys in every market, so the
# digest's BUY list is NOT filtered either; it only shows each index against
# its 100-day average. "off" drops the line. Change both files together.
MARKET_FILTER = "shadow"
MARKET_FILTER_MARKETS = ("US", "HK", "JP", "EU")
# The trading model (owner decision 2026-12-15): ONE switch, ib_bot.LIVE_MODEL.
# The digest reads the model the last live trading run actually ran with, from
# data/bot_state.json "config"."live_model" - it has no flag of its own to forget.
# In D3E1 mode it adds a "V19 dry run - not traded" section from the plan that
# run published (bot_state.json "v19"); in V19 mode its SELL and BUY lists ARE
# V19's orders from that block, and the D3+E1 replay is not listed.


def live_model(bs=None):
    """"V19" or "D3E1": bot_state.json's config.live_model, exactly "V19" or
    else D3E1 (a missing or unreadable config is D3E1, as ib_bot defaults)."""
    try:
        cfg = (bs or {}).get("config") if isinstance(bs, dict) else None
        return "V19" if isinstance(cfg, dict) and cfg.get("live_model") == "V19" else "D3E1"
    except Exception:
        return "D3E1"


def log(*a):
    print(datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), *a,
          file=sys.stderr)


def _now_utc():
    """The instant build_report judges markets at. A function so tests can pin it."""
    return datetime.datetime.now(datetime.timezone.utc)


def load_cfg():
    cfg = {}
    for line in open(ENVF, encoding="utf-8"):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    if not cfg.get("TELEGRAM_TOKEN") or not cfg.get("TELEGRAM_CHAT_ID"):
        raise RuntimeError("TELEGRAM_TOKEN / TELEGRAM_CHAT_ID missing from %s" % ENVF)
    return cfg


def get_json(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "mps-daily-signal"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def esc(v):
    """Any dynamic value, safe inside the parse_mode=HTML digest."""
    return html.escape(str(v), quote=False)


# Telegram's own HTML tags - the only markup a sender can mean. Only these are
# stripped for the plain-text resend; any other "<...>" is content (an error's
# own "<urlopen error timed out>") and must survive into the fallback message.
_OWN_TAGS = re.compile(r"</?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|span|"
                       r"tg-spoiler|tg-emoji|blockquote)(?:\s[^<>]*)?>")


def plain_text(text):
    """The message with its markup tags removed and entities turned back into
    characters - what a plain-text send should show."""
    return html.unescape(_OWN_TAGS.sub("", str(text)))


def _post_message(token, chat, text, html_mode):
    """Telegram's JSON answer, refusals included. A refusal comes back as HTTP
    4xx WITH a JSON body saying why, which urllib raises as HTTPError; that body
    is what tells a parse error apart from everything else."""
    fields = {"chat_id": chat, "disable_web_page_preview": "true", "text": text}
    if html_mode:
        fields["parse_mode"] = "HTML"
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % token, data=data)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            body = None
        if isinstance(body, dict):
            return body
        raise


def _is_entity_error(resp):
    return "parse entities" in str(resp.get("description") or "").lower()


# Telegram refuses a sendMessage longer than 4096 characters after entity
# parsing with "message is too long" - not a parse error, so nothing resent it.
# An /update in US hours with many open-market candidates crossed it and the
# reply was lost (review 2026-09-17). Counted as Telegram counts, in UTF-16 code
# units, with a margin under the cap.
TG_PIECE_UNITS = 3900


def _tg_units(s):
    """Length in UTF-16 code units: an emoji outside the BMP counts as 2."""
    return len(s.encode("utf-16-le")) // 2


def split_message(text, limit=TG_PIECE_UNITS):
    """[text] when Telegram takes it whole, else pieces cut at newlines, each
    at most `limit` UTF-16 code units as Telegram counts it.

    The measure is the VISIBLE text (plain_text: own tags dropped, an entity
    as its one character) - what Telegram counts after parsing, and exactly
    what a piece's plain-text resend would send. Every line build_report writes
    opens and closes its own tags, so a piece made of whole lines is valid HTML
    on its own. A single line over the limit - no caller writes one - is cut by
    characters as a last resort; should that cut a tag in two, that piece's
    parse error takes the plain-text resend. Blank lines at a cut are dropped:
    Telegram refuses an empty message."""
    text = str(text)
    if _tg_units(plain_text(text)) <= limit:
        return [text]
    lines = []
    for line in text.split("\n"):
        if _tg_units(plain_text(line)) <= limit:
            lines.append(line)
            continue
        chunk, used = "", 0                 # raw units >= visible units
        for ch in line:
            u = _tg_units(ch)
            if chunk and used + u > limit:
                lines.append(chunk)
                chunk, used = "", 0
            chunk += ch
            used += u
        lines.append(chunk)
    pieces, cur, used = [], [], 0
    for line in lines:
        units = _tg_units(plain_text(line))
        if cur and used + 1 + units > limit:
            pieces.append("\n".join(cur))
            cur, used = [], 0
        used += (1 if cur else 0) + units
        cur.append(line)
    if cur:
        pieces.append("\n".join(cur))
    return [p.strip("\n") for p in pieces if p.strip()]


def _send_piece(token, chat, text):
    resp = _post_message(token, chat, text, True)
    if not resp.get("ok") and _is_entity_error(resp):
        log("telegram could not parse the HTML (%s) - resending once as plain text"
            % str(resp.get("description"))[:160])
        resp = _post_message(token, chat, plain_text(text), False)
    if not resp.get("ok"):
        raise RuntimeError("telegram rejected: %s" % json.dumps(resp)[:300])
    return resp["result"]["message_id"]


def send_message(token, chat, text):
    """Send `text` as HTML; returns the message_id, raises when not delivered.

    A message Telegram cannot parse used to be lost outright. A problem line
    such as "live DXCM: <urlopen error timed out>" went in unescaped, Telegram
    answered 400 "can't parse entities: Unsupported start tag", this raised, and
    main() returned 1 with no digest and no baseline saved - exactly on the
    nights the data feeds were failing (review 2026-09-17). build_report now
    escapes every dynamic value, and if a parse error still gets through (a
    future caller, IB markup in an alert) the SAME text is resent once as plain
    text: a message without bold beats no message. telegram_poll's alert drain
    goes through here too, so the signature and return value are unchanged.

    A text over TG_PIECE_UNITS is sent as sequential messages cut at newlines
    (split_message), each with its own plain-text resend; the message_id
    returned is the LAST piece's. A piece that is not delivered raises, as a
    whole message did - the pieces before it have already gone out."""
    mid = None
    # `or [text]`: a text of nothing but blank lines still goes to Telegram,
    # which refuses it and so raises - never a silent None.
    for piece in split_message(text) or [text]:
        mid = _send_piece(token, chat, piece)
    return mid


def safe_name(sym):
    """The card's file name under products/ - the dashboard's rule.

    A deliberate local copy of engine/data_fetch.safe_name (which names the
    files) and ib_bot.safe_name (which reads them): this module imports nothing
    from ib_bot (see the header). Dots become underscores, so DBK.DE's card is
    products/DBK_DE.json. Until 2026-09-21 the digest asked for DBK.DE.json,
    got a 404 for every dotted holding, and priced them from Yahoo instead
    (board review 2026-09-21)."""
    return sym.replace("^", "_IDX_").replace("=", "_EQ_").replace(".", "_")


def yahoo(sym, problems):
    """Fallback price + SMA200 for anything the dashboard has no card for.

    A last resort, and a weaker one than the card: a live price rather than
    the close, an SMA200 on closes NOT adjusted for dividends (so it can differ
    from the bot's), no ATR, and no build to judge. The .T and .DE holdings
    that used to land here every night did so because the digest asked for
    their cards under the wrong file name (see safe_name), not because
    publishing had stopped."""
    try:
        d = get_json("https://query1.finance.yahoo.com/v8/finance/chart/"
                     + urllib.parse.quote(sym) + "?range=1y&interval=1d", timeout=40)
        res = d["chart"]["result"][0]
        px = res["meta"].get("regularMarketPrice")
        closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
        return px, (sum(closes[-200:]) / 200 if len(closes) >= 200 else None)
    except Exception as e:
        problems.append("yahoo %s: %s" % (sym, e))
        return None, None


def live_quote(sym, problems):
    """Current market price for VALUATION, INCLUDING pre/post-market.

    IB marks the book on extended-hours prices, so a regular-session-only quote
    reads materially low before the open: on 2026-08-27 pre-market, PANW showed
    339.31 regular vs 356.95 in IB (-4.9%) and SNOW 315.37 vs 325 (-3.0%).
    includePrePost=true with the last non-null 1-minute bar reproduces IB to
    within a few cents. Falls back to regularMarketPrice if no bar is available.

    Exit DECISIONS deliberately do NOT use this - they use the card/close price,
    because that is what ib_bot.py reads and the strategy evaluates on the close.
    """
    try:
        d = get_json("https://query1.finance.yahoo.com/v8/finance/chart/"
                     + urllib.parse.quote(sym)
                     + "?range=1d&interval=1m&includePrePost=true", timeout=30)
        res = d["chart"]["result"][0]
        ts = res.get("timestamp") or []
        closes = (res.get("indicators", {}).get("quote", [{}])[0].get("close") or [])
        last = last_t = None
        for t, c in zip(ts, closes):
            if c is not None:
                last, last_t = c, t
        if last:
            return last, last_t
        m = res.get("meta", {})
        return m.get("regularMarketPrice"), m.get("regularMarketTime")
    except Exception as e:
        problems.append("live %s: %s" % (sym, e))
        return None, None


def fx_rates(problems):
    """<ccy> -> HKD."""
    out = {"HKD": 1.0}
    usdhkd = None
    try:
        d = get_json("https://query1.finance.yahoo.com/v8/finance/chart/HKD=X"
                     "?range=5d&interval=1d", timeout=30)
        usdhkd = d["chart"]["result"][0]["meta"].get("regularMarketPrice")
    except Exception as e:
        problems.append("fx USDHKD: %s" % e)
    if not usdhkd:
        usdhkd = 7.846
        problems.append("fx USDHKD fell back to 7.846")
    out["USD"] = usdhkd
    for ccy, pair in (("JPY", "JPY=X"), ("EUR", "EURUSD=X"), ("GBP", "GBPUSD=X")):
        try:
            d = get_json("https://query1.finance.yahoo.com/v8/finance/chart/"
                         + pair + "?range=5d&interval=1d", timeout=30)
            v = d["chart"]["result"][0]["meta"].get("regularMarketPrice")
            out[ccy] = usdhkd / v if ccy == "JPY" else usdhkd * v
        except Exception as e:
            problems.append("fx %s: %s" % (ccy, e))
    return out


def bars_held(entry_date):
    """Weekdays since entry_date, exclusive of entry day. Same as ib_bot.py."""
    try:
        y, m, d = (int(x) for x in str(entry_date)[:10].split("-"))
        start = datetime.date(y, m, d)
    except Exception:
        return 0
    n, cur, today = 0, start, datetime.date.today()
    while cur < today:
        cur += datetime.timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n


def money(v, dp=0):
    return ("{:,.%df}" % dp).format(v)


def _sign(v):
    return "0" if abs(v) < 1 else ("+" if v > 0 else "") + money(v)


_HK_LOTS = None


def hk_board_lot(sym):
    """HKEX's board lot for a SEHK code, from data/hk_board_lots.json.

    A deliberate local copy of ib_bot.hk_board_lot rather than an import: this
    module imports nothing from ib_bot (see the header) and runs under
    /usr/bin/python3, which has no broker library. The FILE is the shared source
    of truth instead - HKEX's own List of Securities.
    """
    global _HK_LOTS
    if _HK_LOTS is None:
        try:
            p = os.path.join(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), "data", "hk_board_lots.json")
            with open(p, encoding="utf-8") as fh:
                _HK_LOTS = json.load(fh).get("lots") or {}
        except Exception:
            _HK_LOTS = {}
    try:
        return _HK_LOTS.get("%04d.HK" % int(str(sym).split(".")[0]))
    except Exception:
        return None


def entry_lot(ysym, ccy):
    """(lot, problem) for a BUY candidate - replays ib_bot's entry rules.

    Without this the digest tells the operator to hand-place what the bot
    itself refuses to send. A problem string means skip; lot 1 means the
    venue trades single shares.
    """
    if ccy == "HKD":
        if os.environ.get("HK_ENABLED", "0") == "0":
            return 0, "%s: HK entries are switched off" % ysym
        # SEHK lots run from 10 to 100,000 shares and vary per stock, so a raw
        # share count is an odd lot and will not auto-match.
        lot = hk_board_lot(ysym) or 0
        if not lot:
            return 0, "%s: no HKEX board lot on file" % ysym
        return lot, None
    return (100 if ccy == "JPY" else 1), None


def is_crypto_entry(a):
    """ib_bot.is_crypto_entry: a -USD symbol, market CRYPTO, or one of the two
    HKEX spot crypto ETFs 3042.HK / 3046.HK (since 2026-12-15; only a V19-mode
    run may buy those). The bot does not trade crypto under D3+E1 (2026-10-26),
    so the digest lists no BUY - and no "1 lot exceeds" problem - for one."""
    sym = str(a.get("symbol") or "").upper()
    return (sym.endswith("-USD") or str(a.get("market") or "").upper() == "CRYPTO"
            or sym in ("3042.HK", "3046.HK"))


def entry_rank(a):
    """ib_bot.entry_rank: tier (0 = E, 1 = D3, absent = 0), then score, then
    raw 90-day momentum ("mom", since 2026-10-27), each high first. Without it
    the digest listed data.json's rows in file order, and a D3 row could take
    the last free slot ahead of an E row the bot buys first. A row without a
    finite numeric "mom" (an older data.json, None, text, true/false, NaN)
    sorts after those with one at the same tier and score - the bot's rule,
    term for term, so on an older data.json this is the old order exactly."""
    try:
        tier = max(0, int(a.get("tier") or 0))
    except (TypeError, ValueError):
        tier = 0
    try:
        score = float(a.get("score") or 0)
    except (TypeError, ValueError):
        score = 0.0
    m = a.get("mom")
    mom = float("inf")
    if isinstance(m, (int, float)) and not isinstance(m, bool):
        try:
            m = float(m)
        except OverflowError:                    # an integer too big for a float
            m = float("nan")
        if math.isfinite(m):
            mom = -m
    return (tier, -(score if score == score else 0.0), mom)


# Buy signals named per market under DECIDED AFTER THE CLOSE; the rest are "+N more".
AFTER_CLOSE_BUYS_SHOWN = 8


def _build_behind_close(ysym, built, now_utc):
    """The deferral reason when a build that started at `built` cannot hold
    ysym's newest finished bar at now_utc, else None - including when there is
    nothing to check: no build time, crypto, a suffix with no session row.

    The digest's copy of ib_bot._build_behind_close, on market_clock's
    last_settled_close and nothing else (this module never imports ib_bot).
    Review 2026-09-17: the digest mirrored only the clock rule, so on a night
    the newest build had started at 18:32Z the 23:40 digest still listed a
    SELL and a BUY off 14:32 ET prints that the 23:35 run had just deferred."""
    if built is None:
        return None
    settle = market_clock.last_settled_close(ysym, now_utc)
    if settle is None or built >= settle:
        return None
    # The date too once the build is not from today (UTC): "22:05Z" on a
    # two-day-old card reads as today's, after the 21:30Z settle, and the
    # reason contradicts itself (final review 2026-09-17).
    same_day = built.date() == now_utc.astimezone(datetime.timezone.utc).date()
    return "newest build started %sZ, before its close settled" % built.strftime(
        "%H:%M" if same_day else "%Y-%m-%d %H:%M")


def market_filter_line(signals):
    """The digest's one line on the shadow market filter, from data.json's
    "market_trend": "Market filter (log only): US above (+0.3%) · HK below
    (-6.6%) · JP below (-6.0%) · EU below (-3.7%)". A market with no usable
    row reads "unknown"; a build with no key at all says so. None when the
    filter is off. Plain text - the caller escapes it. Never raises.

    The bot's own check (ib_bot.market_trend_of) is stricter about a malformed
    row; here a row only needs a boolean `below` and a number to be shown."""
    if MARKET_FILTER == "off":
        return None
    head = "Market filter (log only): "
    try:
        if not isinstance(signals, dict):
            return head + "data.json unreadable"
        raw = signals.get("market_trend")
        if not isinstance(raw, dict) or not raw:
            return head + "no index data in this build"
        parts = []
        for m in MARKET_FILTER_MARKETS:
            r = raw.get(m)
            try:
                pct = float(r["pct_vs_sma100"])
                if pct != pct or pct in (float("inf"), float("-inf")):
                    raise ValueError("not a number")
                below = r["below"]
                if not isinstance(below, bool):
                    raise ValueError("below is not a boolean")
                parts.append("%s %s (%+.1f%%)" % (m, "below" if below else "above", pct))
            except Exception:
                parts.append("%s unknown" % m)
        return head + " · ".join(parts)
    except Exception:
        return head + "index data unreadable"


# V19-Cap30-Live is NOT live: the bot runs D3+E1 and places every order. This section
# reports what V19 would hold so the two can be compared on a real forward record.
# Stdlib only - daily_signal runs under /usr/bin/python3 (3.9, no numpy/pandas).
V19_BOOK_URL = os.environ.get(
    "V19_BOOK_URL",
    "https://raw.githubusercontent.com/btctree/multi-product-signals/main/"
    "data/v19_target_book.json")
V19_MAX_AGE_DAYS = 6


def v19_block(bs):
    """bot_state.json's "v19" block - the plan the last trading run worked out
    (mode "plan": the D3E1-mode dry run; "live": V19 traded it) - or None."""
    v = bs.get("v19") if isinstance(bs, dict) else None
    return v if isinstance(v, dict) else None


def _v19_status(block, sym, action):
    """What the bot did with one V19 order (V19 mode), from block["results"]."""
    for r in block.get("results") or []:
        if isinstance(r, dict) and r.get("symbol") == sym and r.get("action") == action:
            st = str(r.get("status") or "")
            note = str(r.get("note") or "")
            return st + (" - " + note if note and st == "skipped" else "")
    return ""


def _v19_order_rows(block):
    """(sells, buys) as display rows from a V19 block's orders. Never raises."""
    sells, buys = [], []
    for o in (block or {}).get("orders") or []:
        try:
            if not isinstance(o, dict):
                continue
            act = str(o.get("action") or "").upper()
            row = {"ysym": str(o.get("symbol") or "?"), "qty": float(o.get("qty") or 0),
                   "kind": str(o.get("kind") or ""), "reason": str(o.get("reason") or ""),
                   "hkd": float(o.get("est_hkd") or 0), "px": float(o.get("px_local") or 0),
                   "status": _v19_status(block, o.get("symbol"), act)}
            (sells if act == "SELL" else buys if act == "BUY" else []).append(row)
        except Exception:
            continue
    return sells, buys


def _v19_waiting_rows(block):
    """[(action, symbol, qty)] of the bot's own orders that IB still held when the last
    run started. Never raises."""
    out = []
    try:
        for w in (block or {}).get("working") or []:
            if isinstance(w, dict) and w.get("symbol") and w.get("action") in ("BUY", "SELL"):
                try:
                    out.append((w["action"], str(w["symbol"]), float(w.get("qty") or 0)))
                except (TypeError, ValueError):
                    continue
    except Exception as e:
        log("v19 waiting orders skipped: %s" % str(e)[:80])
    return out


def _v19_waiting_lines(block):
    """The section for those orders, or []. A run does not send them again, so its
    SELL/BUY lists leave them out: BIL was listed on Friday 18 Dec 2026 and gone on
    Saturday, while the same order was still waiting for Monday's open. The block is the
    LAST RUN's, so the words say when that was. Never raises."""
    rows = _v19_waiting_rows(block)
    if not rows:
        return []
    L = ["<b>\U0001F552 SENT EARLIER, STILL WAITING AT THE LAST CHECK</b>"]
    for act, sym, qty in rows[:12]:
        L.append("<code>%s %s %g</code>" % (esc(act), esc(sym), qty))
    if len(rows) > 12:
        L.append("   +%d more" % (len(rows) - 12))
    L.append("<i>Last check: %s. The number is what was left to fill. If that market has "
             "opened since, the order may already be done - look under POSITIONS. If it "
             "does not fill, it ends at that market's close, and the bot decides again at "
             "its next evening run.</i>" % esc((block or {}).get("at") or "?"))
    L.append("")
    return L


def v19_own_lines(block):
    """V19's rules on the account's own money (ib_bot V19_OWN_ACCOUNT): what V19 holds in the
    account and how it read the market, from the block's "own". [] in copy mode. Never raises."""
    try:
        if not isinstance(block, dict) or block.get("method") != "own account":
            return []
        o = block.get("own") if isinstance(block.get("own"), dict) else {}
        m = o.get("market") if isinstance(o.get("market"), dict) else None
        L = ["<b>\U0001F9ED V19 IN THIS ACCOUNT</b> <i>(its rules on this account's own money; "
             "the 2015 model is a shadow, not copied)</i>"]
        if m:
            reb = [str(x) for x in (m.get("rebalance") or []) if x]
            L.append("Stocks up to <b>%.0f%%</b> (now %.0f%%) · %s · %d of 10 places · %d signal(s)%s"
                     % (float(m.get("stock_limit_pct") or 0), float(m.get("stocks_pct") or 0),
                        "defensive" if m.get("defensive") else "calm", int(m.get("slots_used") or 0),
                        int(m.get("signals") or 0),
                        (" · fund rebalance: " + esc(", ".join(reb))) if reb else ""))
        for x in (o.get("stocks") or [])[:10]:
            if isinstance(x, dict):
                L.append("<code>%s %g</code> cut-loss %s · held %d session(s)%s"
                         % (esc(x.get("symbol")), float(x.get("qty") or 0), esc(x.get("stop")),
                            int(x.get("sessions") or 0), " · <b>SELLING</b>" if x.get("selling") else ""))
        fd = [x for x in (o.get("funds") or []) if isinstance(x, dict)]
        if fd:
            L.append("Funds: " + esc(", ".join("%s %g" % (x.get("symbol"), float(x.get("qty") or 0))
                                              for x in fd)))
        sk = [x for x in (block.get("skips") or []) if isinstance(x, dict) and x.get("symbol") != "*"]
        for x in sk[:3]:
            L.append("• %s: %s" % (esc(x.get("symbol")), esc(str(x.get("reason") or "")[:140])))
        L.append("")
        return L
    except Exception as e:
        log("v19 own-account lines skipped: %s" % str(e)[:80])
        return []


V19_GATE_EXEMPT = ("3042.HK", "3046.HK", "GLD", "SLV", "GDX", "PDBC", "XLE")


def _load_v19_book():
    """Read v19_target_book.json from the repo next to BOT_STATE, falling back to V19_BOOK_URL.
    Returns dict or None; never raises."""
    local = os.path.join(os.path.dirname(BOT_STATE), "v19_target_book.json")
    try:
        if os.path.isfile(local):
            with open(local, encoding="utf-8") as f:
                doc = json.load(f)
            if isinstance(doc, dict) and doc.get("schema") == "v19_target_book/1":
                return doc
    except Exception:
        pass
    try:
        doc = get_json(V19_BOOK_URL)
        if isinstance(doc, dict) and doc.get("schema") == "v19_target_book/1":
            return doc
    except Exception:
        pass
    return None


def _fmt_gate(mkt, info):
    mt = int(info.get("mt") or 1)
    if mt in (3, 6):
        tag = "T%d (blocked" % mt
        e50 = info.get("e50_vs200_pct")
        if isinstance(e50, (int, float)) and not isinstance(e50, bool) and -2.0 <= e50 < 0.0:
            tag += ", e50 %+.1f%%" % e50
        return "%s %s)" % (mkt, tag)
    if mt == 4:
        return "%s T4 (half)" % mkt
    return "%s T%d (full)" % (mkt, mt)


def _fmt_px(px, ccy):
    pre = {"USD": "$", "JPY": "\u00a5", "HKD": "HK$"}.get(str(ccy or ""), "")
    try:
        v = float(px)
    except (TypeError, ValueError):
        return "?"
    if v >= 1000:
        return "%s%.0f" % (pre, v)
    if v >= 10:
        return "%s%.2f" % (pre, v)
    return "%s%.3f" % (pre, v)


def _fmt_hk_k(hkd):
    try:
        v = float(hkd)
    except (TypeError, ValueError):
        return "?"
    return "HK$%.1fk" % (v / 1000.0) if v >= 1000.0 else "HK$%.0f" % v


def v19_watch_lines(block, nav_hkd, held_syms=None, book=None):
    """V19 mode: compact 'NEXT ENTRY WATCH (V19)' block showing market gates, next ETF
    rebalance countdown, and the closest affordable near-entry stocks for this account.
    Read-only advisory; never raises."""
    try:
        if os.environ.get("V19_DIGEST", "1") == "0":
            return []
        b = book if isinstance(book, dict) else _load_v19_book()
        if not isinstance(b, dict):
            return []
        watch = b.get("upcoming_watch") if isinstance(b.get("upcoming_watch"), dict) else None
        of = b.get("own_facts") if isinstance(b.get("own_facts"), dict) else None
        if not watch and not of:
            return []

        markets = {}
        if watch and isinstance(watch.get("markets"), dict):
            for m in ("US", "JP", "HK"):
                if isinstance(watch["markets"].get(m), dict):
                    markets[m] = watch["markets"][m]
        elif of and isinstance(of.get("mt"), dict):
            for m in ("US", "JP", "HK"):
                seq = of["mt"].get(m)
                if isinstance(seq, list) and seq:
                    markets[m] = {"mt": int(seq[-1])}
        if not markets:
            return []

        rebal = watch.get("next_rebal_bars") if watch else None
        if rebal is None and of and isinstance(of.get("bar"), int):
            bar = int(of["bar"])
            rebal = 0 if (bar % 15 == 0) else ((((bar // 15) + 1) * 15) - bar)

        gate_parts = [_fmt_gate(m, markets[m]) for m in ("US", "JP", "HK") if m in markets]
        if isinstance(rebal, int):
            gate_parts.append("ETF rebal: %s" % ("tonight" if rebal == 0 else "%d bars" % rebal))

        L = ["<b>\U0001F52D NEXT ENTRY WATCH (V19)</b>"]
        L.append("Gates: " + esc(" · ".join(gate_parts)))

        if not watch:
            L.append("<i>Candidate list populates after the next nightly V19 build.</i>")
            L.append("")
            return L

        nav = float(nav_hkd or 0.0)
        if nav <= 0.0:
            nav = float((block or {}).get("trading_nav_hkd") or 200000.0)
        full_slot = nav * 0.10 * 0.992
        half_slot = nav * 0.05 * 0.992
        own_m = ((block or {}).get("own") or {}).get("market") if isinstance(block, dict) else None
        slots_used = int(own_m.get("slots_used") or 0) if isinstance(own_m, dict) else 0
        room_hkd = nav
        if isinstance(own_m, dict) and own_m.get("stock_limit_pct") is not None:
            lim = float(own_m.get("stock_limit_pct") or 0.0)
            used = float(own_m.get("stocks_pct") or 0.0)
            room_hkd = nav * max(0.0, (lim - used) / 100.0)

        if slots_used >= 10:
            L.append("<i>All 10 stock slots are in use - waiting for an exit first.</i>")
            L.append("")
            return L
        if room_hkd < 2000.0:
            L.append("<i>Stock exposure is at V19's current limit - no new stock room.</i>")
            L.append("")
            return L

        held = set(str(s).upper() for s in (held_syms or ()))
        open_aff, blocked_aff = [], []
        for c in (watch.get("candidates") or []):
            if not isinstance(c, dict) or not c.get("tk"):
                continue
            tk = str(c["tk"])
            if tk.upper() in held:
                continue
            mk = str(c.get("mk") or "US")
            mt = int((markets.get(mk) or {}).get("mt") or 1)
            exempt = tk in V19_GATE_EXEMPT
            lot = int(c.get("lot") or 1)
            lot_hkd = float(c.get("lot_hkd") or 0.0)
            if lot <= 0 or lot_hkd <= 0.0:
                continue
            if mt in (3, 6) and not exempt:
                cap = min(full_slot, room_hkd)
                qty = int(cap // lot_hkd) * lot
                if qty >= lot:
                    blocked_aff.append((c, qty, qty * (lot_hkd / lot)))
            else:
                cap = min(half_slot if (mt == 4 and not exempt) else full_slot, room_hkd)
                qty = int(cap // lot_hkd) * lot
                if qty >= lot:
                    open_aff.append((c, qty, qty * (lot_hkd / lot)))

        def _row_line(c, qty, est_hkd):
            return ("• <code>%s</code> %s · RSI3 <b>%.1f</b> · %.0f%% 52wH · %+.0f%% 90d (%d sh ~%s)"
                    % (esc(c["tk"]), esc(_fmt_px(c.get("px"), c.get("ccy"))),
                       float(c.get("rsi3") or 0.0), float(c.get("pct_hi52") or 0.0),
                       float(c.get("mom90_pct") or 0.0), int(qty), esc(_fmt_hk_k(est_hkd))))

        if open_aff:
            L.append("<i>Closest affordable (need RSI3 &lt; 25, ≥88% 52wH):</i>")
            for c, qty, est in open_aff[:4]:
                L.append(_row_line(c, qty, est))
        elif blocked_aff:
            L.append("<i>No affordable candidate in open markets; waiting on gate unlock:</i>")
            for c, qty, est in blocked_aff[:3]:
                L.append(_row_line(c, qty, est))
        else:
            L.append("<i>No trend-qualified affordable stocks near a dip right now.</i>")

        od_shown = []
        for c in (watch.get("on_deck") or []):
            if not isinstance(c, dict) or not c.get("tk") or str(c["tk"]).upper() in held:
                continue
            mk = str(c.get("mk") or "US")
            mt = int((markets.get(mk) or {}).get("mt") or 1)
            exempt = str(c["tk"]) in V19_GATE_EXEMPT
            if mt in (3, 6) and not exempt:
                continue
            lot = int(c.get("lot") or 1)
            lot_hkd = float(c.get("lot_hkd") or 0.0)
            cap = min(half_slot if (mt == 4 and not exempt) else full_slot, room_hkd)
            if lot > 0 and lot_hkd > 0.0 and int(cap // lot_hkd) * lot >= lot:
                od_shown.append("<code>%s</code> RSI3 %.1f · %+.0f%% 90d"
                                % (esc(c["tk"]), float(c.get("rsi3") or 0.0),
                                   float(c.get("mom90_pct") or 0.0)))
            if len(od_shown) >= 2:
                break
        if od_shown:
            L.append("On deck (need 90d &gt;30%): " + " · ".join(od_shown))

        L.append("")
        return L
    except Exception as e:
        log("v19 watch lines skipped: %s" % str(e)[:80])
        return []


def _v19_none(block, side):
    """The empty SELL or BUY list: say so when an earlier order on that side waits."""
    return ("   none new (one sent earlier is waiting - see below)"
            if any(r[0] == side for r in _v19_waiting_rows(block)) else "   none")


def v19_dry_run_section(block, problems=None):
    """D3E1 mode: the "V19 dry run - not traded" section - the plan the last
    trading run worked out and did NOT send. [] when the dry run is off.
    Never raises."""
    try:
        L = ["", "<b>\U0001F9EA V19 dry run - not traded</b>"]
        if not block:
            L.append("• No V19 plan published yet (the next trading run makes one).")
            return L
        if block.get("mode") == "off":
            return []
        if block.get("mode") == "live" and problems is not None:
            problems.append("bot_state.json's V19 block says TRADED while its config "
                            "says D3E1 - check LIVE_MODEL in ib_bot.py and the last run")
        L.append("• Run %s · book %s · settled US close %s%s"
                 % (esc(block.get("at")), esc(block.get("book_as_of")),
                    esc(block.get("settled_close")),
                    " · <b>STALE</b> (no buys, stops only)" if block.get("stale") else ""))
        if block.get("refused"):
            L.append("• <b>Refused</b>: %s" % esc(block.get("refused")))
            return L
        nav = block.get("trading_nav_hkd")
        if isinstance(nav, (int, float)):
            L.append("• Trading NAV HK$%s (managed holdings + free cash)" % money(nav))
        sells, buys = _v19_order_rows(block)
        if not sells and not buys:
            L.append("• No orders: the managed book already matches V19.")
        for r in sells:
            L.append("<code>SELL %s %g @ MKT</code>  %s: %s"
                     % (esc(r["ysym"]), r["qty"], esc(r["kind"]), esc(r["reason"])))
        for r in buys:
            L.append("<code>BUY %s %g</code>  %s · ~HK$%s"
                     % (esc(r["ysym"]), r["qty"], esc(r["kind"]), money(r["hkd"])))
        for w in (block.get("whatif") or [])[:6]:
            if not isinstance(w, dict):
                continue
            if w.get("skipped"):
                L.append("• IB preview: %s" % esc(w.get("skipped")))
                break
            L.append("• IB preview %s: %s"
                     % (esc(w.get("symbol")),
                        esc(w.get("error")) if w.get("error") else
                        "ok, commission %s" % esc(w.get("commission") or "?")))
        sk = block.get("skips") or []
        if sk:
            L.append("• %d skipped, e.g. %s" % (len(sk), esc(str(sk[0])[:120])))
        L.append("<i>What V19 would send if it were the live model. Nothing above "
                 "was sent.</i>")
        return L
    except Exception as e:
        log("v19 dry-run section skipped: %s" % str(e)[:80])
        return []


def v19_section(held_syms=None, problems=None, model="D3E1"):
    """Advisory V19 lines, or [] if there is nothing trustworthy to say.

    Never raises and never blocks the digest: V19 is a shadow, and a shadow must not be
    able to stop the live report going out.
    """
    if os.environ.get("V19_DIGEST", "1") == "0":
        return []
    if model == "V19":
        return []           # V19 is the live model: its orders are the lists above
    try:
        b = get_json(V19_BOOK_URL)
    except Exception as e:
        if problems is not None:
            problems.append("V19 book unavailable (%s)" % str(e)[:60])
        return []
    if not isinstance(b, dict) or b.get("schema") != "v19_target_book/1":
        return []
    as_of = str(b.get("as_of_bar", ""))
    try:
        age = (datetime.date.today() - datetime.date.fromisoformat(as_of)).days
    except ValueError:
        return []
    L = ["", "<b>\U0001F52C V19 shadow</b> <i>(not live - D3+E1 places the orders)</i>"]
    if age > V19_MAX_AGE_DAYS:
        L.append("\u2022 Book is <b>%d days old</b> (%s) - the nightly build has stopped."
                 % (age, esc(as_of)))
        return L
    stocks = b.get("stocks") or []
    etfs = b.get("etfs") or []
    sp = b.get("split_pct") or {}
    L.append("\u2022 Book %s: %d stocks + %d ETFs, %.0f%% stocks / %.0f%% ETFs / %.0f%% cash"
             % (esc(as_of), len(stocks), len(etfs), sp.get("stocks", 0),
                sp.get("etfs", 0), sp.get("cash", 0)))
    if stocks:
        L.append("\u2022 Wants: %s" % esc(", ".join(
            "%s %.1f%%" % (x.get("ticker", "?"), x.get("weight_pct", 0)) for x in stocks[:6])))
    if etfs:
        L.append("\u2022 Macro: %s" % esc(", ".join(
            "%s %.1f%%" % (x.get("ticker", "?"), x.get("weight_pct", 0)) for x in etfs)))
    if held_syms:
        want = set(x.get("ticker", "").upper() for x in stocks) | \
               set(x.get("ticker", "").upper() for x in etfs)
        have = set(str(x).upper() for x in held_syms)
        new, gone = sorted(want - have), sorted(have - want)
        if new:
            L.append("\u2022 V19 holds, you do not: %s" % esc(", ".join(new[:8])))
        if gone:
            L.append("\u2022 You hold, V19 does not: %s" % esc(", ".join(gone[:8])))
        if not new and not gone:
            L.append("\u2022 Same names as the live book.")
        L.append("<i>A comparison, not an instruction - nothing above will be traded.</i>")
    return L


def build_report(on_demand=False):
    """Returns (message_text, snapshot). Pure read; writes nothing."""
    problems = []
    state = json.load(open(STATE, encoding="utf-8"))
    bs = json.load(open(BOT_STATE, encoding="utf-8"))

    # While the gateway is down bot_state.json cannot refresh, so any manual fill
    # is invisible to it. MANUAL, when present, is an operator-maintained override
    # of the CURRENT book. Delete it once IB access returns and bot_state resumes
    # refreshing, or it will mask the real positions.
    # Source of truth, best first:
    #   1. LIVE from IB over the OAuth Web API (read-only) - real qty, avg cost,
    #      cash and NetLiq. Available since the consumer key activated 2026-08-28.
    #   2. the operator-maintained override, from the period when nothing could
    #      reach IB at all
    #   3. bot_state.json, frozen at the last successful publish
    source = "bot_state"
    ib_netliq = ib_cash = None
    manual = None
    try:
        import ib_web
        snap = ib_web.snapshot()
        smap_rev = {}
        for ib_sym, ysym in (state.get("map") or {}).items():
            smap_rev[str(ib_sym)] = ysym
        live_pos = []
        for p in snap["positions"]:
            if str(p.get("sec_type") or "").upper() == "CASH":
                continue                       # FX balances are not positions
            ib_sym = str(p["ib_symbol"])
            # Map IB's ticker back to the engine's Yahoo symbol. Never invent a
            # key: an unmapped symbol is reported loudly rather than guessed,
            # because a wrong key detaches the position from its trailing stop.
            ysym = smap_rev.get(ib_sym)
            if not ysym and ib_sym.upper() == PARK_SYMBOL:
                ysym = PARK_SYMBOL             # parked cash: never mapped, by design
            if not ysym:
                problems.append("%s: no state['map'] entry - using IB ticker as key" % ib_sym)
                ysym = ib_sym
            live_pos.append({"symbol": ysym, "ib_symbol": ib_sym, "qty": p["qty"],
                             "avg_cost": p["avg_cost"], "ccy": p["ccy"]})
        if live_pos:
            ib_netliq, ib_cash = snap["netliq"], snap["cash"]
            bs = dict(bs, positions=live_pos, cash=ib_cash, netliq=ib_netliq,
                      updated="LIVE from IB")
            source = "ib"
    except Exception as e:
        problems.append("IB read failed (%s) - falling back" % str(e)[:120])

    if source != "ib":
        try:
            manual = json.load(open(MANUAL, encoding="utf-8"))
            if manual.get("positions"):
                bs = dict(bs, positions=manual["positions"],
                          cash=manual.get("cash", bs.get("cash")),
                          updated=manual.get("updated", "manual"))
                source = "manual"
        except FileNotFoundError:
            manual = None
        except Exception as e:
            problems.append("manual_state.json unreadable (%s) - using bot_state" % e)
            manual = None

    spos = state.get("pos", {})
    peak = state.get("_peak_netliq") or bs.get("netliq") or 0
    fx = fx_rates(problems)

    positions = bs.get("positions", [])
    held_syms = {p.get("symbol") for p in positions}
    exits, holds = [], []
    mv_hkd = cost_hkd = 0.0
    newest_ts = []
    # ib_bot does not decide a market between its open and close + 90 min: the
    # card's bar is still moving. An /update in that window used to list SELL
    # and BUY lines off the intraday card anyway - "SELL DBK.DE @ MKT" at 10:15
    # UTC, a sale the bot deliberately waits on - as the strategy's own action
    # (review 2026-09-17). Such symbols are listed as decided after the close
    # instead. One reading of the clock for every market in the report.
    #
    # Nor does ib_bot decide a market on a build that STARTED before that
    # market's last close + 90 min (_build_behind_close): the card's newest bar
    # is then an in-session print even when the clock says decidable - at 23:40
    # UTC too, on a night the newest build started at 18:32Z. The digest mirrors
    # it as a label only: entries by data.json's generated_at, a card-priced
    # holding by its card's, else data.json's. A row priced from Yahoo has no
    # build to judge, and with no usable generated_at the clock alone decides,
    # exactly as the bot does.
    decide_now = _now_utc()
    after_close = []                    # (ysym, "held" | "buy signal", why)
    # data.json ONCE, before the positions, for its generated_at; the BUY block
    # below reads its actions from this same document.
    signals, signals_err = None, None
    try:
        signals = get_json(BASE + "data.json")
    except Exception as e:
        signals_err = e
    sig_built = (market_clock.parse_generated_at(signals.get("generated_at"))
                 if isinstance(signals, dict) else None)

    parked = []                         # PARK_SYMBOL rows: valued, never judged
    for p in positions:
        ysym = p.get("symbol")
        qty = p.get("qty") or 0
        ccy = p.get("ccy", "USD")
        avg = p.get("avg_cost") or p.get("entry") or 0
        if str(ysym or "").upper() == PARK_SYMBOL:
            # Parked cash, not a stock: no card, no SMA200, no stop - and the
            # bot never sells it on a stock rule. Running the exit rules on its
            # Yahoo price would print a SELL the bot will never send.
            lp, lts = live_quote(ysym, problems)
            mark = lp or avg
            if lts:
                newest_ts.append(lts)
            r = fx.get(ccy, 1.0)
            mv_hkd += qty * mark * r
            cost_hkd += qty * avg * r
            parked.append({"ysym": ysym, "qty": qty, "ccy": ccy, "price": mark,
                           "close": mark, "stop": None, "bars": 0,
                           "upl_hkd": qty * (mark - avg) * r,
                           "upl_pct": ((mark / avg - 1) * 100) if avg else 0.0,
                           "head": None, "reason": None})
            continue
        atr = 0
        built = None                    # the build a card-priced row was read from
        # Reset per symbol: a row priced from Yahoo must never be read against
        # the PREVIOUS symbol's card.
        product = None
        try:
            product = get_json(PRODUCTS + safe_name(ysym) + ".json")
            card = product["card"]
            price, sma200, atr = card.get("price"), card.get("sma200"), card.get("atr") or 0
        except Exception:
            price, sma200 = yahoo(ysym, problems)
            problems.append("%s: no dashboard card, used Yahoo" % ysym)
        else:
            if isinstance(product, dict):
                built = market_clock.parse_generated_at(product.get("generated_at"))
            if built is None:
                built = sig_built
        if not price:
            problems.append("%s: no price at all - SKIPPED" % ysym)
            continue

        st = spos.get(ysym, {})
        entry = st.get("entry") or avg
        hw = max(st.get("hw", price), price)
        k = 2.0 if (entry and price >= entry + 1.5 * atr) else 3.5
        trail = max(st.get("stop", 0), hw - k * atr) if atr else st.get("stop", 0)
        bars = bars_held(st.get("entry_date")) if st.get("entry_date") else 0

        sell = None
        if sma200 and price < sma200:
            sell = "regime break (%.2f < SMA200 %.2f)" % (price, sma200)
        elif trail and price <= trail:
            sell = "trailing stop %.2f" % trail
        elif MAX_HOLD_BARS and bars >= MAX_HOLD_BARS:
            sell = "time stop (%d bars >= %d)" % (bars, MAX_HOLD_BARS)

        # VALUATION uses the live quote (cards refresh hourly and lag intraday);
        # the exit DECISION above deliberately used the card price, because that
        # is what ib_bot.py reads and the strategy evaluates on the close.
        lp, lts = live_quote(ysym, problems)
        mark = lp or price
        if lts:
            newest_ts.append(lts)

        r = fx.get(ccy, 1.0)
        mv_hkd += qty * mark * r
        cost_hkd += qty * avg * r
        decidable, why = market_clock.market_decidable(ysym, decide_now)
        if decidable:
            why = _build_behind_close(ysym, built, decide_now)
            decidable = why is None
        if not decidable:
            # Valued as usual, but no exit verdict on an unfinished bar.
            after_close.append((ysym, "held", why))
            sell = None
        row = {"ysym": ysym, "qty": qty, "ccy": ccy, "price": mark, "close": price,
               "stop": trail, "bars": bars, "upl_hkd": qty * (mark - avg) * r,
               "upl_pct": ((mark / avg - 1) * 100) if avg else 0.0,
               "head": ((mark - trail) / trail * 100) if trail else None,
               "reason": sell}
        (exits if sell else holds).append(row)

    cash_hkd = sum((v or 0) * fx.get(c, 1.0) for c, v in (bs.get("cash") or {}).items())
    est_netliq = cash_hkd + mv_hkd
    if ib_netliq:
        est_netliq = ib_netliq          # IB's own NetLiq beats any estimate
    # Earmarked cash - money parked in the account on its way elsewhere - is not
    # trading capital. Same source of truth as ib_bot.py's _excluded_cash().
    # The bot's own HKD (last live run's pocket file, net of HK buys still
    # working) stays in the pool; without a fresh confirmed file this is exactly
    # the old min(marker, HKD held). See earmark.publisher_exclusion.
    excluded = 0.0
    try:
        excluded, _bot_hkd = earmark.publisher_exclusion(
            float((bs.get("cash") or {}).get("HKD", 0) or 0))
    except Exception:
        excluded = 0.0
    # earmark.publisher_exclusion() has already applied the cap, so the digest
    # reports exactly what the bot sized against - no second cap here.
    if excluded:
        est_netliq -= excluded
        cash_hkd -= excluded
    # OFF since 2026-10-26 (KILL_SWITCH), as in the bot. When on: the same peak
    # the bot gates on - net of the deposits and withdrawals in
    # data/netliq_history.json "flows" (kill_switch.py, 2026-10-23). Reading the
    # stored _peak_netliq alone kept reporting "kill switch active" against a
    # peak taken while a since-withdrawn deposit sat in the account.
    killed = False
    if KILL_SWITCH:
        try:
            import kill_switch
            peak, ks_warn = kill_switch.peak_for_report(state, est_netliq)
            problems.extend("kill switch: " + w for w in ks_warn)
        except Exception as e:
            problems.append("kill-switch peak not recomputed (%s) - using state.json's" % e)
        killed = est_netliq < peak * (1 - DAILY_LOSS_KILL)

    # Slots as the bot counts them, less what the digest cannot see (working
    # orders): parked cash is not a stock slot.
    stock_positions = [p for p in positions
                       if str(p.get("symbol") or "").upper() != PARK_SYMBOL]
    free = TARGET_POSITIONS - len(stock_positions)
    if killed:
        free = 0
    if live_model(bs) == "V19":
        free = 0            # no D3+E1 entry replay: V19's own buys are listed below
    # The bot's sizing since 2026-10-26: FREE CASH / FREE SLOTS, once. An
    # estimate here - this module sees no working orders, so their claimed cash
    # is not netted and their slots are not counted, and the bot also clamps
    # each order to what one conversion can pay. Free cash: every balance but
    # HKD and GBP at the digest's rates (an unknown rate leaves a balance OUT,
    # never at 1.0; an unknown rate on a balance OWED stops entries, as in the
    # bot), plus the bot's own HKD from the last live run's pocket file - 0
    # when that is unknown, so the earmark and an unmarked pot never count.
    free_cash, sizing_ok = 0.0, True
    for c_, v_ in sorted((bs.get("cash") or {}).items()):
        cu = str(c_).upper()
        if cu in SIZING_SKIP_CCY:
            continue
        try:
            v_ = float(v_ or 0)
        except (TypeError, ValueError):
            continue
        if cu == "HKD":
            if v_ < 0:
                free_cash += v_         # HKD owed counts against, as in the bot
            continue
        r_ = fx.get(cu)
        if not r_:
            if v_ < 0:
                sizing_ok = False
                problems.append("sizing: %s %s owed and no rate to value it - the "
                                "bot places no entries" % (cu, money(v_)))
            elif v_ >= 1:
                problems.append("sizing: %s %s left out - no rate" % (cu, money(v_)))
            continue
        free_cash += v_ * r_
    try:
        own_hkd = earmark.bot_share(float((bs.get("cash") or {}).get("HKD", 0) or 0),
                                    earmark.published_pocket())
    except Exception:
        own_hkd = None
    free_cash += max(0.0, (own_hkd or 0.0) - OWN_BASE_MARGIN)
    per_slot = (max(0.0, free_cash) / free) if (free > 0 and sizing_ok) else 0.0
    sizing_line = None
    if free > 0:
        sizing_line = ("   <i>sized: free cash ~HK$%s / %d free slot(s) = HK$%s each, "
                       "cap HK$%s (est. - working orders not netted)</i>"
                       % (money(free_cash), free, money(per_slot), money(MAX_ORDER_BASE)))
        if per_slot <= 0:
            free = 0
    buys = []
    try:
        if signals_err is not None:
            raise signals_err           # reported here, as "actions: ...", as before
        d = signals
        # The bot's own candidate list: BUY and BUY/HOLD rows only, in its
        # order (tier, then score, then 90-day momentum), crypto and parked
        # cash never.
        cands = [a for a in (d.get("actions") or [])
                 if isinstance(a, dict) and a.get("action") in ("BUY", "BUY/HOLD")]
        for a in sorted(cands, key=entry_rank):
            if free <= 0:
                break
            ysym = a.get("symbol")
            price = a.get("price") or 0
            if is_crypto_entry(a) or str(ysym or "").upper() == PARK_SYMBOL:
                continue
            if not ysym or ysym in held_syms or price <= 0:
                continue
            decidable, why = market_clock.market_decidable(ysym, decide_now)
            if decidable:
                why = _build_behind_close(ysym, sig_built, decide_now)
                decidable = why is None
            if not decidable:
                # As ib_bot does: skipped without using a slot.
                after_close.append((ysym, "buy signal", why))
                continue
            ccy = {"US": "USD", "JP": "JPY", "HK": "HKD", "EU": "EUR"}.get(a.get("market"), "USD")
            r = fx.get(ccy)
            if not r:
                # Never 1.0: at a HK$50k cap a EUR name sized at "1 HKD per EUR"
                # would show ~9x the shares, and this list is placed by hand.
                problems.append("%s: no %s rate to size it" % (ysym, ccy))
                continue
            notional = min(per_slot, MAX_ORDER_BASE)
            shares = int(notional / r / price)
            lot, problem = entry_lot(ysym, ccy)
            if problem:
                problems.append(problem)
                continue
            if lot > 1:
                shares = (shares // lot) * lot
            if shares <= 0:
                problems.append("%s: 1 lot exceeds position size" % ysym)
                continue
            buys.append({"ysym": ysym, "shares": shares, "price": price,
                         "limit": round(price * (1 + LIMIT_BUFFER), 2),
                         "score": a.get("score"), "hkd": int(shares * price * r)})
            free -= 1
    except Exception as e:
        problems.append("actions: %s" % e)

    # V19 the live model (LIVE_MODEL): the SELL and BUY lists are V19's orders as
    # the last trading run published them, with what the bot did with each. The
    # D3+E1 replay above is not what the bot sends, so none of it is listed.
    v19 = v19_block(bs)
    v19_live = live_model(bs) == "V19"
    v19_sells = v19_buys = []
    if v19_live:
        for r in exits:
            r["reason"] = None
        holds, exits, buys, sizing_line, after_close = holds + exits, [], [], None, []
        if not v19 or v19.get("mode") != "live":
            problems.append("V19 is the live model but the last trading run published "
                            "no traded V19 plan (bot_state.json \"v19\")")
        else:
            if v19.get("refused"):
                problems.append("V19 plan refused: %s" % str(v19.get("refused"))[:120])
            elif v19.get("stale"):
                problems.append("V19 book is stale (as of %s) - no buys, stops only"
                                % v19.get("book_as_of"))
            v19_sells, v19_buys = _v19_order_rows(v19)

    prev = {}
    try:
        prev = json.load(open(PREV, encoding="utf-8"))
    except Exception:
        pass
    day_pnl = est_netliq - prev["est_netliq"] if prev.get("est_netliq") else None

    overall = overall_pct = None
    try:
        h = json.load(open(NETLIQ_HIST, encoding="utf-8"))
        start = h["series"][0]["nl"]
        flows = sum(f.get("amt", 0) for f in h.get("flows", []))
        overall = est_netliq - start - flows
        overall_pct = overall / start * 100
    except Exception as e:
        problems.append("netliq_history: %s" % e)

    now = datetime.datetime.now(datetime.timezone.utc)
    head = ("\U0001F504 UPDATE — %s UTC" % now.strftime("%d %b %H:%M")) if on_demand \
        else ("\U0001F4CB ACTION LIST — %s" % now.strftime("%a %d %b %Y"))
    # parse_mode=HTML: EVERY dynamic string below goes through esc(). One raw
    # "<" - a "regime break (12.1 < SMA200 ...)" reason, or "<urlopen error
    # timed out>" in a problem line - made Telegram refuse the whole digest.
    # Only the <b>/<i>/<code> written literally here are markup.
    L = ["<b>%s</b>" % esc(head),
         ("<i>The bot sends these orders itself - nothing for you to place.</i>" if v19_live else
          "<i>Manual mode — IB gateway down. Your strategy's own rules, replayed offline.</i>"), ""]

    L.append("<b>\U0001F4B0 NET WORTH</b>")
    L.append("Est. NetLiq  <b>HK$%s</b>" % money(est_netliq))
    L.append("  positions HK$%s · cash HK$%s" % (money(mv_hkd), money(cash_hkd)))
    if day_pnl is not None:
        L.append("Since last digest  <b>%s</b> HKD" % _sign(day_pnl))
    if overall is not None:
        L.append("Since launch  <b>%s</b> HKD (%+.2f%%)  <i>flows excluded</i>"
                 % (_sign(overall), overall_pct))
    L.append("Unrealised  %s HKD on HK$%s cost" % (_sign(mv_hkd - cost_hkd), money(cost_hkd)))
    if newest_ts:
        stamp = datetime.datetime.fromtimestamp(max(newest_ts), datetime.timezone.utc)
        L.append("<i>marks as of %s UTC</i>" % stamp.strftime("%d %b %H:%M"))
    L.append("")

    L.append("<b>\U0001F534 SELL</b>" + (" <i>(V19)</i>" if v19_live else ""))
    if v19_live:
        for r in v19_sells:
            L.append("<code>SELL %s %g @ MKT</code>" % (esc(r["ysym"]), r["qty"]))
            L.append("   V19 %s: %s%s" % (esc(r["kind"]), esc(r["reason"]),
                                          (" · " + esc(r["status"])) if r["status"] else ""))
        if not v19_sells:
            L.append(_v19_none(v19, "SELL"))
    elif exits:
        for e in exits:
            L.append("<code>SELL %s %g @ MKT</code>" % (esc(e["ysym"]), e["qty"]))
            L.append("   %s" % esc(e["reason"]))
    else:
        L.append("   none")
    L.append("")

    L.append("<b>\U0001F7E2 BUY</b>" + (" <i>(V19)</i>" if v19_live else ""))
    if v19_live:
        for r in v19_buys:
            L.append("<code>BUY %s %g @ LMT %s</code>"
                     % (esc(r["ysym"]), r["qty"], esc(round(r["px"] * (1 + LIMIT_BUFFER), 2))))
            L.append("   V19 %s · ~HK$%s%s" % (esc(r["kind"]), money(r["hkd"]),
                                              (" · " + esc(r["status"])) if r["status"] else ""))
        if not v19_buys:
            L.append(_v19_none(v19, "BUY"))
    elif buys:
        for b in buys:
            L.append("<code>BUY %s %d @ LMT %s</code>"
                     % (esc(b["ysym"]), b["shares"], esc(b["limit"])))
            L.append("   score %s · ~HK$%s" % (esc(b["score"]), money(b["hkd"])))
    else:
        L.append("   none" + ("  <i>(kill switch active)</i>" if killed else
                              ("  <i>(no free slot — %d/%d held)</i>"
                               % (len(stock_positions), TARGET_POSITIONS)
                               if len(stock_positions) >= TARGET_POSITIONS else "")))
    if sizing_line:
        L.append(sizing_line)
    L.append("")
    if v19_live:
        L += _v19_waiting_lines(v19)
        L += v19_own_lines(v19)
        L += v19_watch_lines(v19, est_netliq, held_syms=held_syms)

    if after_close:
        # One reason line per market, then its names - not a ~120-character
        # line per symbol. In US hours that took an /update with nine or so
        # open-market buy signals past Telegram's 4096-character cap, and the
        # reply was lost (review 2026-09-17). Every symbol of one market at one
        # instant has the same reason, so the reason is the group.
        L.append("<b>⏳ DECIDED AFTER THE CLOSE</b>")
        groups, by_why = [], {}
        for ysym, what, why in after_close:
            if why not in by_why:
                by_why[why] = ([], [])
                groups.append(why)
            by_why[why][0 if what == "held" else 1].append(ysym)
        for why in groups:
            held, cands = by_why[why]
            L.append("• %s" % esc(why))
            if held:
                L.append("   held: <code>%s</code>" % esc(", ".join(held)))
            if cands:
                shown = cands[:AFTER_CLOSE_BUYS_SHOWN]
                more = len(cands) - len(shown)
                L.append("   buy signals: <code>%s</code>%s"
                         % (esc(", ".join(shown)), (" +%d more" % more) if more else ""))
        L.append("<i>Still in session or settling, or the newest build started "
                 "before the close settled: the bot judges these on a finished bar, "
                 "so no SELL or BUY is shown for them yet.</i>")
        L.append("")

    L.append("<b>\U0001F4CA POSITIONS (%d)</b>" % len(holds + exits + parked))
    for h in sorted(holds + exits + parked, key=lambda x: (x["head"] is None, x["head"])):
        hd = ("%+.1f%%" % h["head"]) if h["head"] is not None else "n/a"
        L.append("<code>%-7s %8.2f %7s %+6.1f%%</code>%s"
                 % (esc(h["ysym"]), h["price"], hd, h["upl_pct"], " ⚠️" if h["reason"] else ""))
    L.append("<i>price · headroom above stop · unrealised</i>")
    L.append("")

    L.append("<b>ℹ️ Notes</b>")
    if source == "ib":
        L.append("• Book: <b>LIVE from IB</b> — real quantities, cost and NetLiq ✅")
    elif source == "manual":
        L.append("• Book: <b>operator-confirmed</b> <code>%s</code>" % esc(bs.get("updated", "?")))
    else:
        L.append("• Quantities from bot_state <code>%s</code> — later fills NOT visible."
                 % esc(bs.get("updated", "?")))
    if KILL_SWITCH:
        L.append("• Kill switch: %s (%s vs %s)"
                 % ("<b>ACTIVE</b>" if killed else "clear", money(est_netliq),
                    money(peak * (1 - DAILY_LOSS_KILL))))
    else:
        L.append("• Kill switch: off (owner decision 2026-10-26) — entries are not "
                 "gated on the NetLiq peak.")
    # The shadow market filter: each home index against its 100-day average.
    # Information only - the bot still buys in every market, and so does the
    # BUY list above.
    mf_line = market_filter_line(signals)
    if mf_line:
        L.append("• %s" % esc(mf_line))
    if parked:
        L.append("• %s is parked cash, not a stock slot: no exit rule applies to it."
                 % PARK_SYMBOL)
    L.append("• Exits are market-at-next-open, not at the stop price.")
    if excluded:
        L.append("• Excludes %s HKD earmarked cash (not trading capital)." % money(excluded))
    L.append("• Prices are LIVE marks; exit rules evaluate on the CLOSE, as the bot does.")
    if source != "ib":
        L.append("• Cash is operator-supplied, not read from IB — NetLiq is an estimate.")
    try:
        _syms = [h.get("ysym") for h in (holds + exits + parked) if h.get("ysym")]
        L.extend(v19_section(_syms, problems, model=live_model(bs)))
        if not v19_live:
            L.extend(v19_dry_run_section(v19, problems))
    except Exception as e:                      # a shadow must never break the live digest
        log("v19 section skipped: %s" % str(e)[:80])

    if problems:
        L.append("")
        L.append("<b>⚠️ Problems</b>")
        for p in problems[:8]:
            L.append("• %s" % esc(p))

    snap = {"date": datetime.date.today().isoformat(), "est_netliq": est_netliq,
            "mv_hkd": mv_hkd, "cost_hkd": cost_hkd}
    return "\n".join(L), snap


def save_snapshot(snap):
    tmp = PREV + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f)
    os.replace(tmp, PREV)


def main():
    try:
        cfg = load_cfg()
    except Exception as e:
        log("FATAL: %s" % e)
        return 2
    try:
        msg, snap = build_report(on_demand=False)
    except Exception as e:
        log("build_report failed: %r" % e)
        return 1
    try:
        mid = send_message(cfg["TELEGRAM_TOKEN"], cfg["TELEGRAM_CHAT_ID"], msg)
        log("sent message_id %s" % mid)
    except Exception as e:
        log("telegram send failed: %s" % e)
        return 1
    save_snapshot(snap)     # only the scheduled run moves the P&L baseline
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log("UNHANDLED: %r" % e)
        sys.exit(1)
