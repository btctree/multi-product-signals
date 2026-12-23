#!/usr/bin/env python3
"""Publish bot_state.json (and the NetLiq series) from the IBKR Web API.

The phone dashboard reads data/bot_state.json out of the repo. That file is
normally written by ib_bot.py --publish-only over the TWS socket API, which died
on 2026-08-24 when IBKR forced passkey 2FA - so the dashboard has been frozen at
the 2026-08-24 07:20 UTC snapshot ever since, showing a stale 14-position book
with JBHT still in it.

This publisher does the same job over OAuth. It is READ-ONLY against the broker:
it imports ib_web (reads) and never ib_orders (writes), so it cannot place an
order even by accident. Its only side effects are writing repo files and pushing
them, exactly as publish_state() does.

Deliberately preserved from ib_bot.py's publish_state():
  - identical bot_state.json shape (dashboard depends on it)
  - CASH rows filtered out - FX balances are not investments
  - symbols mapped through state['map'] so keys stay byte-identical
  - netliq_history upsert-by-day, atomic write, and NEVER overwriting an
    unreadable file (that wipe destroyed the hand-entered flows once already)
  - the same git add/commit sequence, and the same push (gitpush.py: on a
    refusal it replays the commit onto origin/main and pushes again)
  - the bot's "config" object (the rules its last live run traded with),
    carried over untouched - this publisher never writes its own
  - the bot's "market_filter" object (the shadow market filter's record),
    carried over untouched the same way
  - the bot's "kill_switch_shadow" object (the timed kill switch's shadow
    view from its last trading run), carried over untouched the same way
  - the bot's "v19" object (the V19 plan of its last trading run - the dry
    run's in D3E1 mode, the traded one in V19 mode), carried over untouched
  - each position's stop and "model" as ib_bot.publish_state shows them: V19's
    stop ("v19_stop") when the last trading run ran V19, else the D3+E1 stop
  - records_mirror.publish (2026-12-16): the sanitized copies of the orders
    ledger and state.json, and the add-only activity ledger History reads,
    written after bot_state.json and committed with it

After the publish, whatever it did, the same run asks GitHub again for the
post-close builds when the V19 book or the original model's shadow curve on
main is still behind the last settled US close (post_close_retry.py, owner
16 Dec 2026: "auto retry every hour until data updated"). It rides this hourly
line because the VM's crontab cannot change; it never raises into it.

Run:  python3 publish_web.py            publish
      python3 publish_web.py --dry      print, write nothing (the retry only logs)
      python3 publish_web.py --backfill apply the one-time manual-trade backfill
"""
import json
import os
import subprocess
import sys
import datetime
from pathlib import Path

import day_parts
import earmark
import gitpush
import ib_web
import stop_history

REPO = Path(os.environ.get("MPS_REPO", "/root/multi-product-signals"))
DATA = REPO / "data"
STATE = REPO / "execution" / "state.json"
BACKFILL_MARK = Path(os.environ.get("MPS_BACKFILL_MARK", "/root/.mps_backfill_done"))

# Trades placed BY HAND while the gateway was down. IB's
# /iserver/account/trades?days=7 returns nothing for them, so the activity log
# would otherwise show a gap between 2026-08-21 and whenever automation resumes.
# Quantities and prices are the operator's, cross-checked against IB's own
# avg_cost on the resulting positions (NTAP 191.0511 and URI 1058.05 both
# confirm; URI's basis is higher than the 1057.05 fill because IB includes
# commission).
MANUAL_TRADES = [
    {"time": "2026-08-24 13:30 UTC", "action": "BUY", "qty": 9, "symbol": "NTAP",
     "limit": 191.05, "ccy": "USD",
     "reason": "entry signal, score 100 (order 2026-08-21; filled at Monday open)",
     "status": "ok", "error": "", "manual": True},
    {"time": "2026-08-26 14:00 UTC", "action": "SELL", "qty": 6, "symbol": "JBHT",
     "limit": 263.15, "ccy": "USD",
     "reason": "trailing stop 266.80 (placed by hand - gateway down)",
     "status": "ok", "error": "", "manual": True},
    {"time": "2026-08-26 14:05 UTC", "action": "BUY", "qty": 1, "symbol": "URI",
     "limit": 1057.05, "ccy": "USD",
     "reason": "entry signal, score 67 (placed by hand - gateway down)",
     "status": "ok", "error": "", "manual": True},
]


def log(*a):
    print(datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), *a)


def build(state, live_model="D3E1"):
    """live_model: the model the last trading run ran ("config"."live_model" of
    the file being replaced). In V19 mode a holding the V19 book carries a stop
    for shows that stop, as ib_bot.publish_state does; else the D3+E1 stop."""
    snap = ib_web.snapshot()
    smap = state.get("map", {})
    spos = state.get("pos", {})
    poss = []
    for p in snap["positions"]:
        if str(p.get("sec_type") or "").upper() == "CASH":
            continue                       # FX balances are not investments
        ib_sym = str(p["ib_symbol"])
        ysym = smap.get(ib_sym, ib_sym)
        st = spos.get(ysym, {})
        stop = (st.get("v19_stop") if live_model == "V19" and st.get("v19_stop") is not None
                else st.get("stop"))
        row = {"symbol": ysym, "ib_symbol": ib_sym, "qty": p["qty"],
               "avg_cost": round(float(p["avg_cost"]), 4) if p["avg_cost"] else None,
               "ccy": p["ccy"], "entry": st.get("entry"), "stop": stop}
        if st.get("model"):
            row["model"] = st.get("model")    # "V19": bought by a V19 run
        poss.append(row)
    cash = {k: round(v) for k, v in (snap["cash"] or {}).items() if abs(v) >= 1}
    return snap, poss, cash


def main():
    dry = "--dry" in sys.argv
    do_backfill = "--backfill" in sys.argv

    state = json.loads(STATE.read_text(encoding="utf-8"))
    out = DATA / "bot_state.json"
    prev = {}
    if out.exists():
        try:
            prev = json.loads(out.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    cfg = prev.get("config") if isinstance(prev.get("config"), dict) else {}
    snap, poss, cash = build(state, live_model="V19" if cfg.get("live_model") == "V19"
                             else "D3E1")
    nl = float(snap["netliq"])
    # Earmarked cash is not trading capital. execution/earmark.py is the one shared
    # rule, used identically by ib_bot, this publisher and the digest; this file
    # used to carry its own copy of the read and the cap, and the copies drifted.
    # This publisher sweeps no executions (and must never import ib_orders), so
    # it takes the bot's own HKD from the last live run's pocket file, net of HK
    # buys still working: min(marker, HKD held - bot's HKD). A missing, stale or
    # unconfirmed file gives exactly the old min(marker, HKD held). Between runs
    # the file lags the balance, and every bot-side lag (a working buy, a sale, a
    # conversion that fills after the run) reads as pot: over-excluded, the safe
    # direction - see earmark.published_pocket.
    exc, bot_hkd = earmark.publisher_exclusion(float((cash or {}).get("HKD", 0) or 0))
    if exc:
        log("excluding %s HKD earmarked cash (NetLiq %s -> %s)"
            % (f"{exc:,.0f}", f"{nl:,.0f}", f"{nl - exc:,.0f}"))
        nl -= exc

    # Scrubbed on every publish: rows already in the public file carry the live
    # account number (failed-order errors from 2026-09-01..03), and this hourly
    # rewrite is what cleans them - see ib_web.redact.
    act = ib_web.scrub(list(prev.get("activity") or []))
    if do_backfill and not BACKFILL_MARK.exists():
        have = {(a.get("time"), a.get("symbol"), a.get("action")) for a in act}
        added = 0
        for t in MANUAL_TRADES:
            if (t["time"], t["symbol"], t["action"]) not in have:
                act.append(t)
                added += 1
        act.sort(key=lambda a: str(a.get("time")))
        log("backfilled %d manual trade(s) into the activity log" % added)
        if not dry:
            BACKFILL_MARK.write_text(datetime.datetime.now(datetime.timezone.utc).isoformat())

    snapshot = {
        "updated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "netliq": round(nl), "base_ccy": "HKD", "cash": cash,
        "excluded_cash": round(exc),          # already netted out of netliq
        "earmark_marker": round(earmark.marker()),   # raw, display only - see ib_bot
        # the bot's own HKD left in the pool, or null (plain cap) - see ib_bot
        "earmark_bot_hkd": (None if bot_hkd is None else round(bot_hkd)),
        "positions": poss, "activity": act[-100:],
    }
    # The trading rules the last live ib_bot run ran with (ib_bot.effective_config,
    # 2026-10-26), carried over as they are. This process must not write its
    # own: it never trades, and its cron line's environment can differ from the
    # trading line's - which is exactly what the published values are there to
    # expose. Dropping the key here would erase it within the hour, as happened
    # to base_for_orders (see ib_bot.publish_state).
    if isinstance(prev.get("config"), dict):
        snapshot["config"] = prev["config"]
    # The market filter's shadow record (ib_bot MARKET_FILTER, 2026-10-26): the
    # mode, the index rows the last live run read and the rolling list of BUYs
    # the filter would have skipped. Carried over as it is, like "config", for
    # the same reason: only a trading run knows what it sent.
    if isinstance(prev.get("market_filter"), dict):
        snapshot["market_filter"] = prev["market_filter"]
    # The timed kill switch's shadow view (ib_bot KS_SHADOW, 2026-11-05):
    # carried over as it is, for the same reason - only a trading run reads
    # the NetLiq it judges and knows what it sent.
    if isinstance(prev.get("kill_switch_shadow"), dict):
        snapshot["kill_switch_shadow"] = prev["kill_switch_shadow"]
    # The V19 plan of the last trading run (ib_bot LIVE_MODEL / V19_PLAN,
    # 2026-12-15): the dry run's or the traded one. Carried over as it is - only
    # a trading run reads the book, the account and the working orders together.
    if isinstance(prev.get("v19"), dict):
        snapshot["v19"] = prev["v19"]

    log("netliq %s | %d positions | cash %s | %d activity rows"
        % (round(nl), len(poss), cash, len(snapshot["activity"])))
    for p in sorted(poss, key=lambda x: str(x["symbol"])):
        log("   %-8s %8g @ %-10s stop %s" % (p["symbol"], p["qty"], p["avg_cost"], p["stop"]))
    if dry:
        log("--dry: nothing written")
        return 0

    out.write_text(json.dumps(snapshot, indent=1))

    # Sanitized public copies of the VM-only records (the orders ledger, read -
    # never through ib_orders - and state.json) and History's permanent rows:
    # every activity row ever published, not just the last 100 above
    # (records_mirror.py, 2026-12-16). Never raises; returns the files that
    # exist, for the commit below.
    mirrored = []
    try:
        import records_mirror           # here, not at the top: it can never stop a publish
        mirrored = records_mirror.publish(REPO, activity=act, state_path=STATE, log=log)
    except Exception as e:
        log("  note: records mirror skipped (%s)" % e)

    # Where each cut-loss has been, so the holding's chart can show WHEN the bot
    # raised it instead of one flat line. Only changes are stored, and a failure
    # here is logged and ignored - a chart must never cost a publish.
    stop_history.update(DATA / "stop_history.json", poss, log)

    # NetLiq series: upsert today. An UNREADABLE file must be left alone for
    # human repair - rewriting it would destroy the backfilled series and the
    # hand-entered deposit/withdrawal flows the P&L Calendar depends on.
    try:
        hp = DATA / "netliq_history.json"
        hist = {"series": [], "flows": []}
        if hp.exists():
            hist = json.loads(hp.read_text(encoding="utf-8"))
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        ser = [e for e in hist.get("series", []) if e.get("d") != today]
        # "exc" = the earmark this nl was published NET of. Without it a day
        # whose earmark moved looks like trading P&L to any reader that chains
        # the series (the dashboard's vs-S&P card). Additive: older rows read 0.
        ser.append({"d": today, "nl": round(nl), "exc": round(exc)})
        hist["series"] = sorted(ser, key=lambda e: e["d"])
        tmp = hp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(hist, indent=1))
        os.replace(tmp, hp)
    except Exception as e:
        log("  !! netliq history NOT updated (%s) - existing file left untouched" % e)

    # What that day's number was MADE of: every position's value, the cash in
    # each currency and the rate each was valued at, so the calendar can break a
    # day down instead of just restating it. Best-effort by design - a breakdown
    # is a nice-to-have and must never cost a publish. The rates come from the
    # ledger IB returns anyway; mkt_value is in the position's own currency.
    extra_files = []
    try:
        led = ib_web.ledger()
        base_ccy = str(snap.get("base_ccy") or "HKD")
        rates = day_parts.rates_from_ledger(led, base_ccy=base_ccy)
        accr = day_parts.accruals_from_ledger(led, base_ccy=base_ccy)
        # snap's rows carry IB's ticker and mkt_value; poss carries the mapped
        # symbol the whole site uses. Join them so the row has both.
        mv = {str(p.get("ib_symbol")): p for p in snap["positions"]}
        merged = []
        for p in poss:
            q = mv.get(str(p.get("ib_symbol")), {})
            merged.append(dict(p, mkt_value=q.get("mkt_value"),
                               sec_type=q.get("sec_type")))
        row = day_parts.build_row(merged, cash, rates, nl, exc=exc,
                                  base_ccy=base_ccy, accruals=accr or None)
        n = day_parts.upsert(str(DATA / "day_parts.json"), row)
        log("  day parts: %d positions priced, %d days on file"
            % (len(row["pos"]), n))
        try:
            import flex_dividends
            if accr:
                flex_dividends.update_live_ledger_accruals(
                    led, base_ccy=base_ccy, path=DATA / "accruals.json")
            # Daily Flex sweep (1x/day on success, 1x/hr backoff on error): keeps
            # itemized open dividend/interest receivables and dividends_ledger fresh.
            try:
                got = flex_dividends.capture_if_configured()
                if got:
                    import uk_cgt
                    uk_cgt.build_report()
            except Exception as fe:
                log("  note: flex accruals sweep skipped (%s)" % ib_web.redact(str(fe))[:120])
            for rel in ("data/accruals.json", "data/dividends_ledger.jsonl", "data/tax_report.json"):
                if (REPO / rel).exists():
                    extra_files.append(rel)
        except Exception as ae:
            log("  note: accruals snapshot skipped (%s)" % ae)
    except Exception as e:
        log("  !! day parts NOT updated (%s) - the calendar falls back to totals" % e)

    for cmd in (["add", "data/bot_state.json", "data/netliq_history.json",
                 "data/day_parts.json", "data/stop_history.json"] + extra_files + mirrored,
                ["-c", "user.email=bot@vm", "-c", "user.name=ib-bot",
                 "commit", "-m", "bot: state update (web api) [skip ci]"]):
        r = subprocess.run(["git", "-C", str(REPO)] + cmd,
                           capture_output=True, text=True, timeout=90)
        if r.returncode != 0:
            log("  publish '%s' stopped: %s"
                % (cmd[0] if cmd[0] != "-c" else "commit",
                   (r.stderr or r.stdout).strip()[:120]))
            return 1
    # Not a bare push: origin can move between the :25 reset and here (an
    # operator deploy), and a refused commit was thrown away by the next reset.
    # gitpush replays it onto origin and retries, and never leaves the checkout
    # mid-rebase (board review 2026-09-21). It has logged why when it fails.
    if not gitpush.push_with_retry(REPO, log, attempts=3, timeout=90):
        return 1
    log("  dashboard updated and pushed")
    return 0


def retry_post_close(dry=False):
    """The hourly post-close retry (post_close_retry.py), after this run's own
    publish and push so its request is the newest commit of its push (GitHub
    reads only that one for [skip ci]). Imported here, not at the top: a
    broken retry module must not stop the publish. Never raises."""
    try:
        import post_close_retry
        return post_close_retry.run_safely(REPO, say=log, dry=dry)
    except Exception as e:
        try:
            log("post-close retry not run (%r)" % (e,))
        except Exception:
            pass
        return "error"


def publish_then_retry(argv=None):
    """The cron line's whole run: main(), then the retry whatever main did.
    The exit code is main()'s."""
    argv = sys.argv if argv is None else argv
    try:
        rc = main()
    except Exception as e:
        log("FAILED: %r" % e)
        rc = 1
    retry_post_close(dry="--dry" in argv)
    return rc


if __name__ == "__main__":
    sys.exit(publish_then_retry())
