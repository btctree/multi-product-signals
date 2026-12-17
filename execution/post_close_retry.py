#!/usr/bin/env python3
"""Ask GitHub again, every hour, until the night's model files on main are current.

WHY (owner, 16 Dec 2026: "if pricing update failed, auto retry every hour until
data updated"). The VM's 22:40 UTC request (post_close_build.py) starts the V19
book job (.github/workflows/v19-target-book.yml) and the original model's
shadow-curve job; both build on a push of
data/post_close_build.json. Both now fail red, committing nothing, when Yahoo's
prices do not reach the last settled US close. Until this retry, the next
chance after a red night was GitHub's 02:00 / 02:30 UTC schedule, which GitHub
started ~11 h late on 16 Dec, and daily.yml's hourly schedule fired 2 or 3
times a day that week. A push starts a run within seconds (22:40:07 on 14 and
15 Dec), so this re-pushes the request.

WHERE IT RUNS. Inside the VM's hourly :25 publish line: publish_web.py calls
run_safely() after its own publish and push, whatever they did. The VM's
crontab cannot change, so this rides an existing line. Each run:

  1. D, the close it waits for: the last NYSE session whose 22:40 UTC request
     time has passed - from 22:40 UTC on a trading day D until 22:40 UTC on
     the next one, past weekends (engine/nyse_holidays.py, the data checks'
     holiday table, loaded by path). A US holiday is never D, so nothing is
     ever retried for one.
  2. Reads origin/main after a fetch: the V19 book's decided_on_close and
     as_of_bar, the original model's shadow curve's as_of_bar (the one field
     it reads; no trading code reads that file), and the last request.
  3. Both reach D: nothing to do.
  4. The last request is under MIN_GAP_MIN minutes old: wait, its runs may
     still be going. The 22:40 request is 45 minutes old at 23:25, so after
     a 22:40 request that reached main the first retry is at 00:25 UTC. When
     it did not reach main (the push failed, the VM was down), the newest
     request is a day old and 23:25 retries at once: the one chance of a
     book before the 23:35 trading run. The V19 job takes a few minutes (16
     Dec 2026: request 22:40:03, book on main 22:43:23), so that book lands
     at about 23:29-23:34, just before the run - or just after it when GitHub
     is slow. One book per close holds either way. A book that lands after
     the 23:35 run has read main is never traded: that run saw a stale book
     (stop sells only, no buys), V19 orders go only at the 23:35 run, and by
     the next one the next close's book is due.
  5. MAX_ATTEMPTS (20) retries already made for D: none more, and one Telegram
     alert through the alert spool (alerts.enqueue, once per close) - at about
     20:25 UTC the next day, before the next close's 22:40 request. The count
     is the newest request FOR D, looking back past requests for other days
     in the file's history on origin/main: a US holiday's 22:40 request
     (for_close = the holiday, no attempt) overwrites the file while D is
     still the session before it, and must not start D's count again
     (review L2: Thanksgiving gave the 25 Nov close 40 retries).
  6. 21:00-22:40 UTC on a weekday: no retry (HOLD_UTC). From 22:00 the jobs
     take that day's close as settled (book_checks.last_finished_close, their
     weekday rule), so a retry for D then would book D+1 from prices
     taken before the 22:40 request, lock that book and freeze the shadow
     log's row for D+1 from them (review L4). The 21:25 slot is held too: a
     retry's jobs read their clock some minutes after the push - later when
     GitHub queues them or the V19 cache has to be built cold - so a 21:25
     retry could still reach 22:00. Nothing tradable is lost: a book for D
     made that late is never traded (V19 orders go only at the 23:35 run,
     which by then wants D+1). The 22:40 request asks for both.
  7. Otherwise: request again, through post_close_build.commit_request - the
     same one-file write, commit --only as ib-bot and push as the 22:40
     request, under the same lock - with "attempt": n and a new requested_at
     so the content changes and the push starts both jobs (and daily.yml).

SAFE BY CONSTRUCTION
  * Only data/post_close_build.json is ever committed. A retry cannot replace a
    book the bot may have traded: the V19 job's gate skips a close already
    booked, build_target_book writes nothing for a booked close, and its commit
    job re-checks against the newest main (book_checks.close_status). The
    shadow job's forward logs are add-only.
  * The 22:40 request is unchanged; this only writes later. A retry for D
    carries for_close D, which the next 22:40 run does not mistake for its own.
  * run_safely() never raises: the publish run around it is never at risk.
  * Python 3.9 and the standard library only (with alerts, gitpush, runlock,
    market_clock and post_close_build), like every :25 module.

Run by hand: /usr/bin/python3 post_close_retry.py [--dry]
"""
import importlib.util
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import alerts
import gitpush
import post_close_build as PCB
import runlock
from market_clock import parse_generated_at

BOOK = "data/v19_target_book.json"
SHADOW = "data/d3e1_shadow_curve.json"
REQUEST_UTC = (22, 40)            # post_close_build.py's cron line, Mon-Fri UTC
MIN_GAP_MIN = 55                  # the last request must be this old before another
# Retries per close; then one alert and no more. A weekday close is waited for
# from its 22:40 request to the next one: after the 55-minute wait, and without
# the 21:25 and 22:25 slots (HOLD_UTC below), that leaves 21 hourly :25 slots
# (00:25-20:25 UTC), so 24 could never be reached and the alert never sent. 20
# sends it at ~20:25 UTC, before the next request.
MAX_ATTEMPTS = 20
# No retry from 21:00 UTC on a weekday until that day's 22:40 request: from 22:00 the
# jobs' weekday rule (book_checks.last_finished_close) already takes the day's own close
# as settled, and the runs a 21:25 retry starts may read their clock after 22:00 (GitHub
# queueing, a cold V19 cache). On Saturday and Sunday the rule does not move at 22:00,
# so nothing is held.
HOLD_UTC = ((21, 0), REQUEST_UTC)
# How many earlier versions of the request file (on origin/main) are read to find the
# newest request for D when the file itself is for another day (a holiday's request).
HISTORY_VERSIONS = 8
BOOK_LABEL = "V19 book"
SHADOW_LABEL = "original-model shadow curve"
NYSE_TABLE = Path(__file__).resolve().parent.parent / "engine" / "nyse_holidays.py"
_NYSE = {}


def log(msg):
    print("[post_close_retry %s] %s"
          % (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"), msg), flush=True)


def _nyse():
    """engine/nyse_holidays.py, loaded once by path: nothing under engine/ joins
    sys.path on the VM."""
    if "m" not in _NYSE:
        spec = importlib.util.spec_from_file_location("_mps_nyse_holidays", str(NYSE_TABLE))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _NYSE["m"] = mod
    return _NYSE["m"]


def target_close(now):
    """D: the last NYSE session whose 22:40 UTC request time is at or before now."""
    now = now.astimezone(timezone.utc)
    d = now.date()
    if (now.hour, now.minute) < REQUEST_UTC:
        d -= timedelta(days=1)
    return _nyse().session_on_or_before(d)


def _day(v):
    return str(v)[:10] if isinstance(v, str) and v else ""


def book_close(book):
    """The close the V19 book is for: the older of decided_on_close and as_of_bar
    (they are equal in every book the job publishes), "" when unreadable."""
    if not isinstance(book, dict):
        return ""
    days = [d for d in (_day(book.get("decided_on_close")), _day(book.get("as_of_bar"))) if d]
    return min(days) if days else ""


def shadow_close(curve):
    """The shadow curve's last bar, "" when unreadable. Its only field read here."""
    return _day(curve.get("as_of_bar")) if isinstance(curve, dict) else ""


def _attempt(doc):
    """A request's "attempt": a whole number >= 0, else 0 (the 22:40 request has none)."""
    n = doc.get("attempt")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0


def attempts_made(d, request, history=()):
    """Retries already made for the close d (YYYY-MM-DD): the attempt of the newest
    request for d - the request file itself, else the first of its earlier versions
    (`history`, newest first, read lazily and only as far as needed) whose for_close is
    d. Counting by the file alone restarted the count when a US holiday's 22:40 request
    (for_close = the holiday) overwrote it while d was still the close (review L2).
    0 at the first request for an earlier close: requests for d come only after it."""
    for x in _chain(request, history or ()):
        if not isinstance(x, dict) or not isinstance(x.get("for_close"), str):
            continue
        if x["for_close"] == d:
            return _attempt(x)
        if x["for_close"] < d:
            return 0
    return 0


def _chain(first, rest):
    """first, then each of rest as it is needed (rest may be a generator)."""
    yield first
    for x in rest:
        yield x


def in_hold(now):
    """True from 21:00 to 22:40 UTC on Monday to Friday (HOLD_UTC)."""
    now = now.astimezone(timezone.utc)
    return now.weekday() < 5 and HOLD_UTC[0] <= (now.hour, now.minute) < HOLD_UTC[1]


def decide(now, book, shadow, request, max_attempts=MAX_ATTEMPTS, min_gap_min=MIN_GAP_MIN,
           history=()):
    """What this :25 run does. `history`: the request file's earlier versions on
    origin/main, newest first (any iterable; read only when the file itself is not
    for D). A dict with
         action   "current" | "wait" | "exhausted" | "retry"
         close    D as YYYY-MM-DD
         have     {label: the close that file is for, "" if missing}
         behind   the labels short of D
         attempt  retries already made for D ("retry": the one to make now)
         why      one line for the log"""
    now = now.astimezone(timezone.utc)
    d = target_close(now).isoformat()
    have = {BOOK_LABEL: book_close(book), SHADOW_LABEL: shadow_close(shadow)}
    behind = [k for k, v in have.items() if v < d]
    out = {"close": d, "have": have, "behind": behind, "attempt": 0}
    if not behind:
        return dict(out, action="current",
                    why="both reach the %s close (%s)" % (d, _have_text(have)))
    req = request if isinstance(request, dict) else {}
    done = attempts_made(d, req, history)
    out["attempt"] = done
    last = parse_generated_at(req.get("requested_at"))
    if last is not None:
        age = now - last
        if timedelta(minutes=-5) < age < timedelta(minutes=min_gap_min):
            return dict(out, action="wait",
                        why="%s behind the %s close, but the last request (%s) is %d min old; "
                            "its runs may still be going" % (" and ".join(behind), d,
                                                             req.get("requested_at"),
                                                             int(age.total_seconds() // 60)))
    if done >= max_attempts:
        return dict(out, action="exhausted",
                    why="%s still behind the %s close after %d retries (%s)"
                        % (" and ".join(behind), d, done, _have_text(have)))
    if in_hold(now):
        return dict(out, action="wait",
                    why="%s behind the %s close, but from 22:00 UTC the jobs take today's close "
                        "as settled (a retry from 21:00 may start them after it); no retry "
                        "before today's 22:40 request, which asks for it"
                        % (" and ".join(behind), d))
    out["attempt"] = done + 1
    return dict(out, action="retry",
                why="%s behind the %s close (%s): retry %d of %d"
                    % (" and ".join(behind), d, _have_text(have), done + 1, max_attempts))


def _have_text(have):
    return ", ".join("%s %s" % (k, v or "missing") for k, v in have.items())


def retry_doc(now, decision):
    return {"requested_at": PCB.stamp(now), "for_close": decision["close"],
            "reason": "retry %d of %d: %s behind the %s US close"
                      % (decision["attempt"], MAX_ATTEMPTS, " and ".join(decision["behind"]),
                         decision["close"]),
            "attempt": decision["attempt"]}


def commit_message(decision):
    """It must start the runs, so it carries none of PCB.SKIP_TOKENS."""
    behind = decision["behind"]
    return ("signals: post-close build retry %d for %s\n\n"
            "%s on main %s still behind the %s US close, so this asks GitHub "
            "Actions again: the V19 book job and the original model's shadow job "
            "build on a change to data/post_close_build.json, and daily.yml on "
            "every push. Written by execution/post_close_retry.py from the VM's "
            "hourly :25 publish line; at most %d retries per close."
            % (decision["attempt"], decision["close"], " and ".join(behind),
               "is" if len(behind) == 1 else "are", decision["close"], MAX_ATTEMPTS))


def alert_text(decision):
    return ("Post-close data still behind the %s US close after %d hourly retries: %s. "
            "No more retries for this close. Check the GitHub Actions runs 'V19 target book' "
            "and 'D3+E1 shadow curve (original model)'."
            % (decision["close"], decision["attempt"], _have_text(decision["have"])))


def _origin_json(git, rel):
    """origin/main's copy of rel as JSON, or None (absent or unreadable)."""
    r = git(["show", "%s/%s:%s" % ("origin", PCB.BRANCH, rel)])
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout or "")
    except ValueError:
        return None


def _older_requests(git, n=HISTORY_VERSIONS):
    """The request file's earlier versions on origin/main, newest first, as JSON (None
    for one that cannot be read). A generator: each version is read only when decide()
    gets that far. Nothing when git cannot list them (then the count is the file's)."""
    r = git(["log", "-n", str(n + 1), "--format=%H", "%s/%s" % ("origin", PCB.BRANCH), "--", PCB.REL])
    if r.returncode != 0:
        return
    # the first commit listed wrote the version on origin/main now: skip it
    for h in [x.strip() for x in (r.stdout or "").splitlines() if x.strip()][1:]:
        v = git(["show", "%s:%s" % (h, PCB.REL)])
        try:
            yield json.loads(v.stdout or "") if v.returncode == 0 else None
        except ValueError:
            yield None


def run(repo, now=None, dry=False, git=None, push=None, sleep=time.sleep, alert=None, say=None):
    """One :25 decision, minus the lock. Returns the action taken: "current",
    "wait", "exhausted", "retry" (pushed), "failed" (a retry that did not push),
    "dry" or "skip". git/push/alert/say are stubbed by the tests."""
    say = say or log
    repo = Path(repo)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if git is None:
        def git(args):
            return gitpush._git(repo, args, PCB.GIT_TIMEOUT_S)
    if push is None:
        def push():
            return gitpush.push_with_retry(repo, say, attempts=3, timeout=90)
    if alert is None:
        alert = alerts.enqueue

    b = git(["symbolic-ref", "--short", "-q", "HEAD"])
    branch = (b.stdout or "").strip() if b.returncode == 0 else ""
    if branch and branch != PCB.BRANCH:
        say("skipped: the checkout is on branch %r, not %s" % (branch, PCB.BRANCH))
        return "skip"
    f = git(["fetch", "origin", PCB.BRANCH, "-q"])
    if f.returncode != 0:
        say("note: git fetch failed (%s) - judging on the last fetched origin/%s"
            % (gitpush._why(f), PCB.BRANCH))
    if git(["rev-parse", "--verify", "-q", "origin/" + PCB.BRANCH]).returncode != 0:
        say("skipped: no origin/%s to read" % PCB.BRANCH)
        return "skip"
    d = decide(now, _origin_json(git, BOOK), _origin_json(git, SHADOW), _origin_json(git, PCB.REL),
               history=_older_requests(git))
    if d["action"] in ("current", "wait"):
        say("%s: %s" % (d["action"], d["why"]))
        return d["action"]
    if d["action"] == "exhausted":
        sent = alert("post-close-retry-%s" % d["close"], alert_text(d), once=True)
        say("exhausted: %s - %s" % (d["why"], "alert queued" if sent else "alert already sent"))
        return "exhausted"
    doc, msg = retry_doc(now, d), commit_message(d)
    if any(t in msg.lower() for t in PCB.SKIP_TOKENS):          # cannot happen; must not
        say("!! FAILED: the retry's message would carry a skip-ci token - not committed")
        return "failed"
    if dry:
        say("--dry: %s; would write %s = %s and push it - nothing written"
            % (d["why"], PCB.REL, json.dumps(doc)))
        return "dry"
    if PCB.commit_request(repo, doc, msg, git, push, sleep) != 0:
        say("!! retry %d for the %s close NOT pushed (see above); the next :25 run tries again"
            % (d["attempt"], d["close"]))
        return "failed"
    say("retry: %s - %s pushed (%s)" % (d["why"], PCB.REL, doc["requested_at"]))
    return "retry"


def run_safely(repo, say=None, dry=False, now=None):
    """The publish line's entry point: run() under the post-close lock, never
    raising. Returns run()'s word, "skip" when the lock is held, "error" on any
    exception (logged through say, default log)."""
    say = say or log
    try:
        repo = Path(repo)
        # In the hold (21:00-22:40 UTC, weekdays) the answer can only be "wait":
        # given before the lock, so a slow 22:25 publish line never holds the
        # lock the 22:40 request needs (review, 17 Dec 2026).
        t = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if in_hold(t):
            say("post-close retry: wait (no retry 21:00-22:40 UTC on a weekday; "
                "the 22:40 request is next)")
            return "wait"
        gitdir = repo / ".git"
        if not gitdir.is_dir():
            return run(repo, now=now, dry=dry, say=say)
        with runlock.hold("post_close_retry", wait_s=0, path=str(gitdir / PCB.LOCK_NAME)) as got:
            if not got:
                say("post-close retry skipped: a post-close request is running")
                return "skip"
            return run(repo, now=now, dry=dry, say=say)
    except Exception as e:
        try:
            say("!! post-close retry FAILED: %r" % (e,))
        except Exception:
            pass
        return "error"


if __name__ == "__main__":
    unknown = [a for a in sys.argv[1:] if a != "--dry"]
    if unknown:
        log("unknown argument(s) %s - usage: post_close_retry.py [--dry]" % " ".join(unknown))
        sys.exit(1)
    word = run_safely(PCB.REPO, dry="--dry" in sys.argv[1:])
    sys.exit(1 if word in ("error", "failed") else 0)
