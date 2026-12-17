#!/usr/bin/env python3
"""Tests: the hourly post-close retry (owner, 16 Dec 2026: "if pricing update
failed, auto retry every hour until data updated").

Run from this directory:  python test_post_close_retry.py

execution/post_close_retry.py runs inside the VM's hourly :25 publish line
(publish_web.publish_then_retry). Locked down:
  * the close it waits for: the last NYSE session whose 22:40 UTC request time
    has passed - across weekends, and never a US holiday;
  * the decision table: both files current -> nothing; the last request under
    55 minutes old -> wait (so the first retry after a 22:40 request is 00:25;
    23:25 when that request never reached main); 20 retries made for the close
    -> no more, one alert (reachable inside the 21 slots before the next
    request; 24 would not be); 21:00-22:40 UTC on a weekday -> no retry (from
    22:00 the jobs take that day's close as settled, and a 21:25 retry's runs
    may start after 22:00; review L4); else retry n+1.
    Both streams count: the V19 book (decided_on_close, as_of_bar) and the
    original model's shadow curve (as_of_bar);
  * the count is per close, not per file: a US holiday's 22:40 request does
    not start it again (review L2) - read from the request file's history on
    origin/main, lazily, only when the file is for another day;
  * a retry commits ONLY data/post_close_build.json, through the 22:40 path's
    own commit_request, as ib-bot, with "attempt" and a new requested_at, and a
    message with no skip token; --dry writes nothing;
  * the alert is queued once per close (alerts.enqueue, once=True);
  * nothing raises into the publish run: git exploding, a held lock, a broken
    import; the publish's exit code is kept and the retry runs after it;
  * Python 3.9 and the standard library (with the VM's own modules) only.
Stubbed git for the logic, then real git against a temporary bare repository
standing in for GitHub - no network. Nothing here touches /root.
"""
import ast
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("IB_BACKEND", "web")
import testenv                                     # noqa: E402
_TMP = testenv.isolate("mps-pcretry-")

_GCFG = _TMP / "empty.gitconfig"
_GCFG.write_text("", encoding="utf-8")
os.environ["GIT_CONFIG_GLOBAL"] = str(_GCFG)
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.environ["GIT_TERMINAL_PROMPT"] = "0"
for _v in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
           "GIT_COMMITTER_EMAIL", "GIT_DIR", "GIT_WORK_TREE", "EMAIL"):
    os.environ.pop(_v, None)

import alerts                                      # noqa: E402
import gitpush                                     # noqa: E402
import post_close_build as P                       # noqa: E402
import post_close_retry as Q                       # noqa: E402
import publish_web                                 # noqa: E402
import runlock                                     # noqa: E402
testenv.assert_isolated()

UTC = timezone.utc
HERE = Path(__file__).resolve().parent
REAL_RUN = subprocess.run
OP = ["-c", "user.email=op@example.com", "-c", "user.name=operator"]
B, S = Q.BOOK_LABEL, Q.SHADOW_LABEL


def at(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=UTC)


def book(close, decided=None):
    return {"as_of_bar": close, "decided_on_close": decided or close, "target_after_next_open": []}


def curve(close):
    return {"as_of_bar": close, "series": [["2015-05-04", 200000.0], [close, 1.0]]}


def req(close, requested_at, attempt=None):
    d = {"requested_at": requested_at, "for_close": close, "reason": "x"}
    if attempt is not None:
        d["attempt"] = attempt
    return d


# --------------------------------------------------------- the close to wait for
def t1_the_close_it_waits_for():
    cases = [
        (at(2026, 12, 15, 22, 39), "2026-12-14"),          # before Tuesday's request: Monday's close
        (at(2026, 12, 15, 22, 40), "2026-12-15"),
        (at(2026, 12, 15, 23, 25), "2026-12-15"),
        (at(2026, 12, 16, 13, 2), "2026-12-15"),           # the run that booked 14 Dec
        (at(2026, 12, 16, 22, 25), "2026-12-15"),          # any hour before 22:40 on the next day
        (at(2026, 12, 16, 22, 40), "2026-12-16"),
        (at(2026, 12, 19, 12, 25), "2026-12-18"),          # Saturday: Friday's
        (at(2026, 12, 21, 22, 25), "2026-12-18"),          # Monday before 22:40: still Friday's
        (at(2026, 12, 24, 23, 25), "2026-12-24"),          # Christmas Eve: an early close, still a close
        (at(2026, 12, 25, 23, 25), "2026-12-24"),          # Christmas Day: a holiday is never the close
        (at(2026, 12, 28, 22, 25), "2026-12-24"),
        (at(2026, 11, 26, 23, 25), "2026-11-25"),          # Thanksgiving
        (at(2027, 1, 1, 23, 25), "2026-12-31"),            # New Year's Day
        (at(2027, 1, 18, 23, 25), "2027-01-15"),           # MLK Monday
        (at(2027, 3, 26, 23, 25), "2027-03-25"),           # Good Friday
        (at(2027, 7, 5, 23, 25), "2027-07-02"),            # observed Independence Day
    ]
    for now, want in cases:
        assert Q.target_close(now).isoformat() == want, (now, Q.target_close(now), want)
    # a non-UTC clock is read in UTC
    assert Q.target_close(at(2026, 12, 15, 22, 40).astimezone(timezone(timedelta(hours=8)))).isoformat() == "2026-12-15"
    assert Q.NYSE_TABLE == HERE.parent / "engine" / "nyse_holidays.py" and Q.NYSE_TABLE.exists()
    print("t1 the close to wait for: last NYSE session past its 22:40 UTC request; weekends and holidays stepped over OK")


# --------------------------------------------------------- the decision table
def t2_the_decision_table():
    d15 = "2026-12-15"
    r2240 = req(d15, "2026-12-15T22:40:03Z")
    rows = [
        # now, book, shadow, request -> action, attempt, behind
        (at(2026, 12, 16, 0, 25), book(d15), curve(d15), r2240, "current", 0, []),
        (at(2026, 12, 16, 0, 25), book("2026-12-16"), curve(d15), r2240, "current", 0, []),   # a later bar (Asia)
        (at(2026, 12, 15, 23, 25), book("2026-12-14"), curve("2026-12-14"), r2240, "wait", 0, [B, S]),  # 45 min old
        (at(2026, 12, 16, 0, 25), book("2026-12-14"), curve("2026-12-14"), r2240, "retry", 1, [B, S]),
        (at(2026, 12, 16, 0, 25), book("2026-12-14"), curve(d15), r2240, "retry", 1, [B]),
        (at(2026, 12, 16, 0, 25), book(d15), curve("2026-12-14"), r2240, "retry", 1, [S]),
        (at(2026, 12, 16, 0, 25), None, None, r2240, "retry", 1, [B, S]),                    # files missing
        (at(2026, 12, 16, 0, 25), book(d15, decided="2026-12-14"), curve(d15), r2240, "retry", 1, [B]),
        # attempts count only for this close; the 22:40 request is attempt 0
        (at(2026, 12, 16, 6, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "retry", 6, [B]),
        (at(2026, 12, 16, 6, 0), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "wait", 5, [B]),                                                                    # 34 min: wait
        (at(2026, 12, 16, 6, 25), book("2026-12-14"), curve(d15), req("2026-12-14", "2026-12-15T05:25:01Z", 7),
         "retry", 1, [B]),                                                                   # another close's count
        # the 22:40 push never landed: the old request is a day old, so retry at once (in time for 23:35)
        (at(2026, 12, 15, 23, 25), book("2026-12-14"), curve("2026-12-14"), req("2026-12-14", "2026-12-14T22:40:02Z"),
         "retry", 1, [B, S]),
        # the cap: 20 retries made -> no more, once the last has had its hour
        (at(2026, 12, 16, 20, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T19:25:00Z", 20),
         "exhausted", 20, [B]),
        (at(2026, 12, 16, 19, 50), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T19:25:00Z", 20),
         "wait", 20, [B]),
        (at(2026, 12, 16, 20, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T19:25:00Z", 19),
         "retry", 20, [B]),
        # holidays: Christmas and Thanksgiving ask for the session before, which is there
        (at(2026, 12, 25, 23, 25), book("2026-12-24"), curve("2026-12-24"), req("2026-12-25", "2026-12-25T22:40:02Z"),
         "current", 0, []),
        (at(2026, 12, 26, 12, 25), book("2026-12-24"), curve("2026-12-24"), req("2026-12-25", "2026-12-25T22:40:02Z"),
         "current", 0, []),
        (at(2026, 11, 26, 23, 25), book("2026-11-25"), curve("2026-11-25"), req("2026-11-26", "2026-11-26T22:40:02Z"),
         "current", 0, []),
        # ... and the session after a holiday is waited for again
        (at(2026, 12, 29, 0, 25), book("2026-12-24"), curve("2026-12-28"), req("2026-12-28", "2026-12-28T22:40:02Z"),
         "retry", 1, [B]),
        # a weekend keeps waiting for Friday's close
        (at(2026, 12, 19, 14, 25), book("2026-12-17"), curve("2026-12-18"), req("2026-12-18", "2026-12-19T13:25:00Z", 3),
         "retry", 4, [B]),
        # review L4: no retry from 21:00 UTC on a weekday until the 22:40 request (from 22:00 the jobs take today's
        # close; the runs a 21:25 retry starts may read their clock after 22:00)
        (at(2026, 12, 16, 22, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "wait", 5, [B]),
        (at(2026, 12, 16, 22, 0), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "wait", 5, [B]),
        (at(2026, 12, 16, 21, 59), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "wait", 5, [B]),
        (at(2026, 12, 16, 21, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "wait", 5, [B]),
        (at(2026, 12, 16, 21, 0), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "wait", 5, [B]),
        (at(2026, 12, 16, 20, 59), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "retry", 6, [B]),
        (at(2026, 12, 16, 20, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T05:25:01Z", 5),
         "retry", 6, [B]),
        (at(2026, 12, 18, 21, 25), book("2026-12-16"), curve("2026-12-17"), req("2026-12-17", "2026-12-18T05:25:01Z", 2),
         "wait", 2, [B]),                                                                    # Friday
        (at(2026, 12, 19, 21, 25), book("2026-12-17"), curve("2026-12-18"), req("2026-12-18", "2026-12-19T13:25:00Z", 3),
         "retry", 4, [B]),                                                                   # Saturday
        (at(2026, 12, 18, 22, 25), book("2026-12-16"), curve("2026-12-17"), req("2026-12-17", "2026-12-18T05:25:01Z", 2),
         "wait", 2, [B]),                                                                    # Friday too
        (at(2026, 11, 26, 22, 25), book("2026-11-24"), curve("2026-11-25"), req("2026-11-25", "2026-11-26T05:25:01Z", 2),
         "wait", 2, [B]),                                                                    # a holiday weekday too
        (at(2026, 12, 19, 22, 25), book("2026-12-17"), curve("2026-12-18"), req("2026-12-18", "2026-12-19T13:25:00Z", 3),
         "retry", 4, [B]),                                                                   # Saturday: the rule stays put
        (at(2026, 12, 20, 22, 25), book("2026-12-17"), curve("2026-12-18"), req("2026-12-18", "2026-12-19T13:25:00Z", 3),
         "retry", 4, [B]),                                                                   # Sunday
        # ... the cap's alert is not held back by it (it would never go: at 22:40 the next close takes over)
        (at(2026, 12, 16, 22, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-16T19:25:00Z", 20),
         "exhausted", 20, [B]),
    ]
    for now, b, s, r, action, attempt, behind in rows:
        d = Q.decide(now, b, s, r)
        assert (d["action"], d["attempt"], d["behind"]) == (action, attempt, behind), (now, d)
    for hm in ((22, 25), (21, 25)):
        assert "no retry before today's 22:40 request" in Q.decide(at(2026, 12, 16, *hm), book("2026-12-14"), curve(d15),
                                                                    req(d15, "2026-12-16T05:25:01Z", 5))["why"]
    assert Q.HOLD_UTC == ((21, 0), (22, 40))
    # odd attempt values count as none; an unreadable or future timestamp does not hold a retry back
    for bad in (True, -1, "3", 2.5, None):
        d = Q.decide(at(2026, 12, 16, 0, 25), book("2026-12-14"), curve(d15), req(d15, "2026-12-15T22:40:03Z", bad))
        assert (d["action"], d["attempt"]) == ("retry", 1), (bad, d)
    for stamp in ("soon", "", None, "2026-12-16T03:25:00Z"):
        d = Q.decide(at(2026, 12, 16, 0, 25), book("2026-12-14"), curve(d15), req(d15, stamp, 2))
        assert (d["action"], d["attempt"]) == ("retry", 3), (stamp, d)
    assert Q.decide(at(2026, 12, 16, 0, 25), book("2026-12-14"), curve(d15), "not a dict")["action"] == "retry"
    assert (Q.MIN_GAP_MIN, Q.MAX_ATTEMPTS, Q.REQUEST_UTC) == (55, 20, (22, 40))
    print("t2 decision table: current, wait under 55 min, retry n+1 per close, exhausted at 20; both streams; holidays OK")


def t2b_a_whole_night_that_never_updates():
    """Hour by hour from the 22:40 request to the next one, the book never arriving: the cap is
    reached inside the window, so the alert goes before the next close's request (24 could not be)."""
    r = req("2026-12-15", "2026-12-15T22:40:03Z")
    seen = []
    now = at(2026, 12, 15, 23, 25)
    while now < at(2026, 12, 16, 22, 40):
        d = Q.decide(now, book("2026-12-14"), curve("2026-12-15"), r)
        seen.append((now.strftime("%H:%M"), d["action"], d["attempt"]))
        if d["action"] == "retry":
            r = Q.retry_doc(now, d)
        now += timedelta(hours=1)
    retries = [x for x in seen if x[1] == "retry"]
    assert len(retries) == Q.MAX_ATTEMPTS == 20 and retries[0][0] == "00:25" and retries[-1][0] == "19:25", seen
    assert seen[0] == ("23:25", "wait", 0), seen
    assert [x[0] for x in seen if x[1] == "exhausted"] == ["20:25", "21:25", "22:25"], seen
    # every :25 after the 45-minute wait, less 21:25 and 22:25 (held: review L4)
    slots = len([x for x in seen[1:] if not Q.in_hold(datetime.strptime("2026-12-16 " + x[0], "%Y-%m-%d %H:%M")
                                                       .replace(tzinfo=UTC))])
    assert slots == 21 and slots < 24, slots               # why the cap is not 24: it could never be reached
    # review L4: three slots missed early on (the VM down), so the cap is not reached by 22:25 - it still never retries
    # at 21:25 or 22:25: the runs a retry starts then may book 16 Dec from prices taken before the 22:40 request
    r, seen = req("2026-12-15", "2026-12-15T22:40:03Z"), []
    now = at(2026, 12, 16, 3, 25)
    while now < at(2026, 12, 16, 22, 40):
        d = Q.decide(now, book("2026-12-14"), curve("2026-12-15"), r)
        seen.append((now.strftime("%H:%M"), d["action"]))
        if d["action"] == "retry":
            r = Q.retry_doc(now, d)
        now += timedelta(hours=1)
    assert seen[-3:] == [("20:25", "retry"), ("21:25", "wait"), ("22:25", "wait")] and r["attempt"] == 18, (seen, r)
    # one slot missed: the 20th retry is at 20:25 and the alert still goes at 21:25 (the cap is checked before the hold)
    r, seen = req("2026-12-15", "2026-12-15T22:40:03Z"), []
    now = at(2026, 12, 16, 1, 25)
    while now < at(2026, 12, 16, 22, 40):
        d = Q.decide(now, book("2026-12-14"), curve("2026-12-15"), r)
        seen.append((now.strftime("%H:%M"), d["action"]))
        if d["action"] == "retry":
            r = Q.retry_doc(now, d)
        now += timedelta(hours=1)
    assert seen[-3:] == [("20:25", "retry"), ("21:25", "exhausted"), ("22:25", "exhausted")] and r["attempt"] == 20, \
        (seen, r)
    # at 22:40 the next close takes over and its own count starts
    assert Q.decide(at(2026, 12, 16, 23, 25), book("2026-12-15"), curve("2026-12-15"), r)["close"] == "2026-12-16"
    # a Friday close is waited for over the weekend, with the same cap
    r = req("2026-12-18", "2026-12-18T22:40:03Z")
    now, n = at(2026, 12, 18, 23, 25), 0
    while now < at(2026, 12, 21, 22, 40):
        d = Q.decide(now, book("2026-12-17"), curve("2026-12-18"), r)
        if d["action"] == "retry":
            r, n = Q.retry_doc(now, d), n + 1
        now += timedelta(hours=1)
    assert n == 20 and d["action"] == "exhausted" and d["close"] == "2026-12-18", (n, d)
    print("t2b a night that never updates: 20 retries 00:25-19:25, the alert at 20:25, before the next request; 21:25 and "
          "22:25 held OK")


def t2c_a_us_holiday_does_not_restart_the_count():
    """Review L2: the 22:40 request on a US holiday (for_close = the holiday, no attempt) overwrites the request file while D
    is still the session before. The count is the newest request FOR D in the file's history, so Thanksgiving no longer gives
    the 25 Nov close 40 retries."""
    stack = [req("2026-11-25", "2026-11-25T22:40:03Z")]       # the request file's versions on main, oldest first
    events, t = [at(2026, 11, 26, 22, 40)], at(2026, 11, 25, 23, 25)    # Thanksgiving's 22:40 request, and every :25
    while t < at(2026, 11, 27, 22, 40):                    # ... to Friday's request (27 Nov: a 13:00 close, a session)
        events.append(t)
        t += timedelta(hours=1)
    n, alerted = 0, []
    for now in sorted(events):
        if (now.hour, now.minute) == (22, 40):
            stack.append(req("2026-11-26", "2026-11-26T22:40:02Z"))   # post_close_build has no calendar
            continue
        d = Q.decide(now, book("2026-11-24"), curve("2026-11-25"), stack[-1], history=reversed(stack[:-1]))
        assert d["close"] == "2026-11-25", d
        if d["action"] == "retry":
            stack.append(Q.retry_doc(now, d))
            n += 1
        elif d["action"] == "exhausted":
            alerted.append(now)
    assert n == Q.MAX_ATTEMPTS == 20, n                                  # 40 before the fix
    assert alerted[0] == at(2026, 11, 26, 20, 25), alerted[:3]
    assert at(2026, 11, 27, 0, 25) in alerted and alerted[-1] == at(2026, 11, 27, 22, 25), alerted
    # the file itself holds the holiday's request; the history gives D's count
    hol = req("2026-11-26", "2026-11-26T22:40:02Z")
    older = [req("2026-11-25", "2026-11-26T19:25:00Z", 20), req("2026-11-25", "2026-11-26T18:25:00Z", 19)]
    assert Q.attempts_made("2026-11-25", hol, older) == 20
    d = Q.decide(at(2026, 11, 27, 0, 25), book("2026-11-24"), curve("2026-11-25"), hol, history=older)
    assert (d["action"], d["attempt"]) == ("exhausted", 20), d
    d = Q.decide(at(2026, 11, 27, 0, 25), book("2026-11-24"), curve("2026-11-25"), hol,
                 history=[req("2026-11-25", "2026-11-26T09:25:00Z", 11)])
    assert (d["action"], d["attempt"]) == ("retry", 12), d                # it carries on from 11, not from 0
    # it stops at the first request for an earlier close (nothing for D before it), and reads lazily
    read = []

    def lazy(docs):
        for x in docs:
            read.append(x["for_close"])
            yield x
    assert Q.attempts_made("2026-11-25", hol, lazy([req("2026-11-24", "x", 7), req("2026-11-25", "y", 9)])) == 0
    assert read == ["2026-11-24"], read
    del read[:]
    assert Q.attempts_made("2026-11-25", req("2026-11-25", "z", 3), lazy([req("2026-11-25", "y", 9)])) == 3
    assert read == [], read                                              # the file is for D: no history read
    # unreadable versions are passed over; nothing found -> 0
    assert Q.attempts_made("2026-11-25", hol, [None, "x", {}, {"for_close": 5}, req("2026-11-25", "w", 4)]) == 4
    assert Q.attempts_made("2026-11-25", hol, []) == 0 and Q.attempts_made("2026-11-25", hol, None) == 0
    print("t2c a US holiday's 22:40 request does not restart the count: 20 retries for 25 Nov over Thanksgiving, not 40 OK")


def t3_the_retry_request_and_its_message():
    d = Q.decide(at(2026, 12, 16, 0, 25, 7), book("2026-12-14"), curve("2026-12-14"),
                 req("2026-12-15", "2026-12-15T22:40:03Z"))
    doc = Q.retry_doc(at(2026, 12, 16, 0, 25, 7), d)
    assert doc == {"requested_at": "2026-12-16T00:25:07Z", "for_close": "2026-12-15",
                   "reason": "retry 1 of 20: V19 book and original-model shadow curve behind the 2026-12-15 US close",
                   "attempt": 1}, doc
    for behind in ([B], [S], [B, S]):
        msg = Q.commit_message(dict(d, behind=behind, attempt=17)).lower()
        assert msg.splitlines()[0] == "signals: post-close build retry 17 for 2026-12-15", msg
        for tok in P.SKIP_TOKENS + ("skip ci", "ci skip", "no ci", "skip actions", "actions skip"):
            assert tok not in msg, (tok, msg)
    # the request the 22:40 run would write next day is not mistaken for this one
    assert doc["for_close"] != "2026-12-16"
    print("t3 the retry request carries attempt and a new requested_at; no skip token in any message OK")


# ------------------------------------------------------------ stubbed git --
class R:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def verb(args):
    i = 0
    while i < len(args) and args[i] == "-c":
        i += 2
    return args[i] if i < len(args) else ""


class FakeGit:
    """git(args) -> R. `origin` maps a repo path to its JSON on origin/main; `history` holds the request file's earlier
    versions on origin/main, newest first (commits h1, h2, ...; h0 wrote the version on origin/main now)."""

    def __init__(self, origin, history=(), **by_verb):
        self.calls, self.origin, self.by, self.history = [], origin, by_verb, list(history)
        self.by.setdefault("symbolic-ref", R(0, "main\n"))

    def __call__(self, args):
        self.calls.append(list(args))
        v = verb(args)
        if v == "show" and "--name-only" in args:
            return self.by.get("show-names", R(0, P.REL + "\n"))
        if v == "show":
            ref, rel = args[1].split(":", 1)
            if not ref.startswith("origin/"):
                i = int(ref[1:])
                doc = self.history[i - 1] if rel == P.REL and 1 <= i <= len(self.history) else None
            else:
                doc = self.origin.get(rel)
            return R(128, "", "fatal: path does not exist") if doc is None else R(0, json.dumps(doc))
        if v == "log" and "--format=%H" in args:
            if "log-history" in self.by:
                return self.by["log-history"]
            assert args[args.index("-n") + 1] == str(Q.HISTORY_VERSIONS + 1) and args[-2:] == ["--", P.REL], args
            return R(0, "".join("h%d\n" % i for i in range(min(len(self.history), Q.HISTORY_VERSIONS) + 1)))
        if v == "log":
            msg = [a for a in self.calls if verb(a) == "commit"]
            return R(0, (msg[-1][msg[-1].index("-m") + 1].splitlines()[0] if msg else "") + "\n")
        return self.by.get(v, R(0))

    def verbs(self):
        return [verb(a) for a in self.calls]


def stub_run(now, origin, push_ok=True, dry=False, history=(), **by_verb):
    repo = Path(tempfile.mkdtemp(prefix="stub-", dir=str(_TMP)))
    g = FakeGit(origin, history, **by_verb)
    pushes, alerts_sent, lines = [], [], []
    old = P.log
    P.log = lambda m: lines.append(m)
    try:
        word = Q.run(repo, now=now, dry=dry, git=g, push=lambda: pushes.append(1) or push_ok,
                     sleep=lambda s: None, say=lines.append,
                     alert=lambda key, text, once=False: alerts_sent.append((key, text, once)) or True)
    finally:
        P.log = old
    return word, repo, g, pushes, alerts_sent, lines


def origin_files(b, s, r):
    return {Q.BOOK: b, Q.SHADOW: s, P.REL: r}


def t4_run_with_stubbed_git():
    late = origin_files(book("2026-12-14"), curve("2026-12-15"), req("2026-12-15", "2026-12-15T22:40:03Z"))
    # current: reads, decides, commits nothing
    word, repo, g, pushes, sent, lines = stub_run(
        at(2026, 12, 16, 0, 25), origin_files(book("2026-12-15"), curve("2026-12-15"), late[P.REL]))
    assert word == "current" and pushes == [] and sent == [] and "commit" not in g.verbs(), (word, g.verbs())
    assert g.verbs() == ["symbolic-ref", "fetch", "rev-parse", "show", "show", "show"], g.verbs()
    assert [c[1] for c in g.calls if verb(c) == "show"] == ["origin/main:" + Q.BOOK, "origin/main:" + Q.SHADOW,
                                                            "origin/main:" + P.REL]
    assert not (repo / P.REL).exists() and [l for l in lines if l.startswith("current:")], lines
    # retry: the request file alone, through commit_request, then the push
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 0, 25, 7), late)
    assert word == "retry" and pushes == [1] and sent == [], (word, lines)
    doc = json.loads((repo / P.REL).read_text(encoding="utf-8"))
    assert doc["attempt"] == 1 and doc["for_close"] == "2026-12-15" and doc["requested_at"] == "2026-12-16T00:25:07Z"
    c = [x for x in g.calls if verb(x) == "commit"][0]
    assert c[:4] == gitpush.IDENT and c[4:7] == ["commit", "--only", "-q"] and c[-2:] == ["--", P.REL], c
    assert [x for x in g.calls if verb(x) == "add"] == [["add", "--", P.REL]]
    assert [l for l in lines if l.startswith("retry: V19 book behind the 2026-12-15 close")], lines
    # wait: nothing committed
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 15, 23, 25), late)
    assert word == "wait" and pushes == [] and "commit" not in g.verbs()
    # exhausted: the alert once per close key, nothing committed
    done = dict(late, **{P.REL: req("2026-12-15", "2026-12-16T19:25:00Z", 20)})
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 20, 25), done)
    assert word == "exhausted" and pushes == [] and "commit" not in g.verbs(), (word, g.verbs())
    assert len(sent) == 1 and sent[0][0] == "post-close-retry-2026-12-15" and sent[0][2] is True, sent
    assert "after 20 hourly retries" in sent[0][1] and "V19 book 2026-12-14" in sent[0][1], sent[0][1]
    # --dry: decided and said, nothing written or pushed
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 0, 25), late, dry=True)
    assert word == "dry" and pushes == [] and not (repo / "data").exists() and "commit" not in g.verbs()
    # a refused push: "failed", said; the next :25 run tries again
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 0, 25), late, push_ok=False)
    assert word == "failed" and pushes == [1] and [l for l in lines if "NOT pushed" in l], lines
    # the checkout on another branch, or no origin/main: skip without reading anything
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 0, 25), late, **{"symbolic-ref": R(0, "release/x\n")})
    assert word == "skip" and g.verbs() == ["symbolic-ref"], g.verbs()
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 0, 25), late, **{"rev-parse": R(1)})
    assert word == "skip" and "show" not in g.verbs(), g.verbs()
    # a failed fetch is said, and judged on the last fetched origin/main
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 0, 25), late, fetch=R(1, "", "fatal: no network"))
    assert word == "retry" and [l for l in lines if "git fetch failed" in l], lines
    # on a holiday nothing is retried for the holiday itself
    xmas = origin_files(book("2026-12-24"), curve("2026-12-24"), req("2026-12-25", "2026-12-25T22:40:02Z"))
    for h in range(0, 24):
        word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 25, h, 25), xmas)
        assert word == "current" and pushes == [], (h, word)
    # review L2: the file holds Thanksgiving's request; the count for 25 Nov comes from its history on origin/main
    thx = origin_files(book("2026-11-24"), curve("2026-11-25"), req("2026-11-26", "2026-11-26T22:40:02Z"))
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 11, 27, 0, 25), thx,
                                                  history=[req("2026-11-25", "2026-11-26T19:25:00Z", 20)])
    assert word == "exhausted" and pushes == [] and sent[0][0] == "post-close-retry-2026-11-25", (word, lines)
    assert [c for c in g.calls if verb(c) == "log"] == [["log", "-n", "9", "--format=%H", "origin/main", "--", P.REL]]
    assert [c[1] for c in g.calls if verb(c) == "show"][-1] == "h1:" + P.REL, g.calls
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 11, 27, 0, 25), thx,
                                                  history=[req("2026-11-25", "2026-11-26T09:25:00Z", 11)])
    assert word == "retry" and json.loads((repo / P.REL).read_text(encoding="utf-8"))["attempt"] == 12, lines
    # git cannot list the history: the file's own count (0), as before - a retry, never an error
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 11, 27, 0, 25), thx, **{"log-history": R(128, "", "fatal: bad")})
    assert word == "retry" and json.loads((repo / P.REL).read_text(encoding="utf-8"))["attempt"] == 1, lines
    # the file is for D: its history is never read
    word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, 0, 25, 7), late, history=[req("2026-12-15", "x", 9)])
    assert word == "retry" and not [c for c in g.calls if "--format=%H" in c], g.calls
    # L4: 21:25 and 22:25 on a weekday - held, nothing committed
    for hm in ((22, 25), (21, 25)):
        word, repo, g, pushes, sent, lines = stub_run(at(2026, 12, 16, *hm), dict(late, **{P.REL: req(
            "2026-12-15", "2026-12-16T05:25:01Z", 5)}))
        assert word == "wait" and pushes == [] and "commit" not in g.verbs(), (hm, word, lines)
    print("t4 stubbed git: reads origin/main, commits the request file alone, waits, alerts once, --dry, failures OK")


def t5_the_alert_spool_takes_it_once():
    alerts.DIR = Path(tempfile.mkdtemp(prefix="outbox-", dir=str(_TMP)))
    done = origin_files(book("2026-12-14"), curve("2026-12-15"), req("2026-12-15", "2026-12-16T19:25:00Z", 20))
    words = []
    for h in (20, 21, 22):
        now = at(2026, 12, 16, h, 25)
        repo = Path(tempfile.mkdtemp(prefix="sp-", dir=str(_TMP)))
        lines = []
        words.append(Q.run(repo, now=now, git=FakeGit(done), push=lambda: True, say=lines.append))
        assert [l for l in lines if ("alert queued" if h == 20 else "alert already sent") in l], (h, lines)
    assert words == ["exhausted"] * 3
    files = sorted(p.name for p in alerts.DIR.iterdir() if p.name.startswith("a-"))
    assert len(files) == 1, files
    body = json.loads((alerts.DIR / files[0]).read_text(encoding="utf-8"))
    assert body["key"] == "post-close-retry-2026-12-15" and "No more retries for this close" in body["text"]
    print("t5 the exhausted alert goes through the spool once per close OK")


def t6_never_raises():
    old = gitpush._git

    def boom(*a, **k):
        raise RuntimeError("git exploded")
    gitpush._git = boom
    lines = []
    try:
        repo = Path(tempfile.mkdtemp(dir=str(_TMP)))
        assert Q.run_safely(repo, say=lines.append, now=at(2026, 12, 16, 0, 25)) == "error"
        (repo / ".git").mkdir()
        assert Q.run_safely(repo, say=lines.append, now=at(2026, 12, 16, 0, 25)) == "error"
    finally:
        gitpush._git = old
    assert [l for l in lines if "post-close retry FAILED" in l and "git exploded" in l], lines
    # a say that itself fails is swallowed too
    gitpush._git = boom
    try:
        def bad_say(m):
            raise ValueError("log broken")
        assert Q.run_safely(Path(tempfile.mkdtemp(dir=str(_TMP))), say=bad_say) == "error"
    finally:
        gitpush._git = old
    # the 22:40 run (or a hand run) holds the lock: skip
    repo = Path(tempfile.mkdtemp(dir=str(_TMP)))
    (repo / ".git").mkdir()
    lines = []
    with runlock.hold("test", wait_s=0, path=str(repo / ".git" / P.LOCK_NAME)) as got:
        assert got
        assert Q.run_safely(repo, say=lines.append, now=at(2026, 12, 16, 0, 25)) == "skip"
    assert [l for l in lines if "a post-close request is running" in l], lines
    # in the weekday hold the answer is "wait" WITHOUT touching the lock, so a
    # slow 22:25 publish line can never block the 22:40 request
    taken = []
    real_hold = runlock.hold
    try:
        runlock.hold = lambda *a, **k: taken.append(a) or real_hold(*a, **k)
        lines = []
        assert Q.run_safely(repo, say=lines.append, now=at(2026, 12, 16, 22, 25)) == "wait"
        assert Q.run_safely(repo, say=lines.append, now=at(2026, 12, 16, 21, 25)) == "wait"
    finally:
        runlock.hold = real_hold
    assert taken == [], taken
    print("t6 run_safely never raises (git, logging) and skips while the 22:40 lock is held OK")


def t7_the_publish_line_runs_it_after_the_publish():
    seen = []
    old = (publish_web.main, Q.run_safely)
    try:
        publish_web.main = lambda: seen.append("publish") or 0
        Q.run_safely = lambda repo, say=None, dry=False, now=None: seen.append(("retry", Path(repo), dry)) or "current"
        assert publish_web.publish_then_retry(["publish_web.py"]) == 0
        assert seen == ["publish", ("retry", publish_web.REPO, False)], seen
        del seen[:]
        assert publish_web.publish_then_retry(["publish_web.py", "--dry"]) == 0
        assert seen[-1] == ("retry", publish_web.REPO, True), seen

        def publish_fails():
            seen.append("publish")
            raise RuntimeError("IB Web API down")
        publish_web.main = publish_fails
        del seen[:]
        assert publish_web.publish_then_retry(["publish_web.py"]) == 1        # the publish's own code is kept
        assert seen == ["publish", ("retry", publish_web.REPO, False)], seen   # and the retry still runs
        publish_web.main = lambda: 1

        def retry_raises(*a, **k):
            raise RuntimeError("retry blew up")
        Q.run_safely = retry_raises
        assert publish_web.publish_then_retry(["publish_web.py"]) == 1
        publish_web.main = lambda: 0
        assert publish_web.retry_post_close() == "error"
        # a retry module that cannot even be imported does not stop the publish line
        saved_mod = sys.modules.get("post_close_retry")
        sys.modules["post_close_retry"] = None
        try:
            assert publish_web.publish_then_retry(["publish_web.py"]) == 0
            assert publish_web.retry_post_close() == "error"
        finally:
            sys.modules["post_close_retry"] = saved_mod
    finally:
        publish_web.main, Q.run_safely = old
    src = (HERE / "publish_web.py").read_text(encoding="utf-8")
    assert "sys.exit(publish_then_retry())" in src and "\nimport post_close_retry" not in src
    print("t7 publish_web: the retry after the publish, whatever it did; its exit code kept; nothing raised OK")


def t8_python39_and_imports():
    for name in ("post_close_retry.py", "publish_web.py", "post_close_build.py"):
        tree = ast.parse((HERE / name).read_text(encoding="utf-8"), filename=name, feature_version=(3, 9))
        for node in ast.walk(tree):
            assert type(node).__name__ != "Match", name
            if isinstance(node, ast.Attribute):
                assert node.attr != "UTC", "datetime.UTC is 3.11+ (%s)" % name
    tree = ast.parse((HERE / "post_close_retry.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(str(node.module).split(".")[0])
    assert imported <= {"importlib", "json", "sys", "time", "datetime", "pathlib", "alerts", "gitpush",
                        "post_close_build", "runlock", "market_clock"}, imported
    # trading code never imports it
    for name in ("ib_bot.py", "ib_orders.py", "ib_commands.py", "v19_adapter.py", "daily_signal.py"):
        src = (HERE / name).read_text(encoding="utf-8")
        assert "post_close_retry" not in src, name
    print("t8 parses as Python 3.9; stdlib + the VM's own modules; no trading module imports it OK")


# -------------------------------------------------------------- real git --
def git(repo, *args, check=True):
    r = REAL_RUN(["git", "-C", str(repo)] + list(args), capture_output=True, text=True, timeout=60)
    if check:
        assert r.returncode == 0, "git %s: %s" % (" ".join(args), r.stderr)
    return r


def out(repo, *args):
    return git(repo, *args).stdout.strip()


def world(files):
    d = Path(tempfile.mkdtemp(prefix="pcr-", dir=str(_TMP)))
    origin, seed, vm = d / "origin.git", d / "seed", d / "vm"
    REAL_RUN(["git", "init", "-q", "--bare", str(origin)], check=True, capture_output=True)
    git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
    REAL_RUN(["git", "init", "-q", str(seed)], check=True, capture_output=True)
    git(seed, "symbolic-ref", "HEAD", "refs/heads/main")
    base = {"engine/app.py": "VERSION = 1\n", "data/bot_state.json": '{\n "netliq": 100\n}\n'}
    base.update({k: json.dumps(v, indent=1) + "\n" for k, v in files.items()})
    for rel, body in base.items():
        p = seed / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8", newline="\n")
    git(seed, "add", "-A")
    git(seed, *OP, "commit", "-q", "-m", "seed")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    REAL_RUN(["git", "clone", "-q", str(origin), str(vm)], check=True, capture_output=True)
    return origin, seed, vm


def t9_real_git_retry_until_current():
    origin, seed, vm = world(origin_files(book("2026-12-14"), curve("2026-12-15"),
                                          req("2026-12-15", "2026-12-15T22:40:03Z")))
    (vm / "data" / "bot_state.json").write_text('{\n "netliq": 222\n}\n', encoding="utf-8", newline="\n")
    before = out(vm, "status", "--porcelain")
    head0 = out(origin, "rev-parse", "main")
    lines = []
    assert Q.run_safely(vm, say=lines.append, now=at(2026, 12, 15, 23, 25)) == "wait", lines
    assert out(origin, "rev-parse", "main") == head0
    old = P.log
    P.log = lines.append
    try:
        assert Q.run_safely(vm, say=lines.append, now=at(2026, 12, 16, 0, 25, 9)) == "retry", lines
    finally:
        P.log = old
    head1 = out(origin, "rev-parse", "main")
    assert out(origin, "rev-parse", "main~1") == head0
    assert out(origin, "show", "--name-only", "--format=", "main").splitlines() == [P.REL]
    msg = out(origin, "log", "-1", "--format=%B", "main")
    assert msg.splitlines()[0] == "signals: post-close build retry 1 for 2026-12-15" and \
        not [t for t in P.SKIP_TOKENS if t in msg.lower()], msg
    assert out(origin, "log", "-1", "--format=%an <%ae>", "main") == "ib-bot <bot@vm>"
    doc = json.loads(out(origin, "show", "main:" + P.REL))
    assert doc["attempt"] == 1 and doc["requested_at"] == "2026-12-16T00:25:09Z", doc
    assert out(vm, "status", "--porcelain") == before                  # the dirty publish file untouched
    # 15 minutes later: wait; an hour later: retry 2
    assert Q.run_safely(vm, say=lines.append, now=at(2026, 12, 16, 0, 40)) == "wait"
    assert Q.run_safely(vm, say=lines.append, now=at(2026, 12, 16, 1, 25)) == "retry"
    assert json.loads(out(origin, "show", "main:" + P.REL))["attempt"] == 2
    # the job lands the book on main (another committer): the next hour does nothing
    op = Path(tempfile.mkdtemp(prefix="op-", dir=str(_TMP))) / "op"
    REAL_RUN(["git", "clone", "-q", str(origin), str(op)], check=True, capture_output=True)
    (op / Q.BOOK).write_text(json.dumps(book("2026-12-15")), encoding="utf-8", newline="\n")
    git(op, *OP, "commit", "-q", "-am", "v19: target book [skip ci]")
    git(op, "push", "-q", "origin", "main")
    head2 = out(origin, "rev-parse", "main")
    assert Q.run_safely(vm, say=lines.append, now=at(2026, 12, 16, 2, 25)) == "current", lines
    assert out(origin, "rev-parse", "main") == head2 != head1
    assert not (vm / ".git" / "rebase-merge").exists()
    print("t9 real git: wait, retry 1, wait, retry 2, then current once the book lands; one file, as ib-bot OK")


def t10_real_git_holiday_request_keeps_the_count():
    """Review L2 against real git: Thanksgiving's 22:40 request lands on top of retry 20 for 25 Nov; the next :25 run reads
    the file's history on origin/main and stays exhausted (one alert), instead of starting 20 more retries."""
    alerts.DIR = Path(tempfile.mkdtemp(prefix="outbox10-", dir=str(_TMP)))
    origin, seed, vm = world(origin_files(book("2026-11-24"), curve("2026-11-25"),
                                          req("2026-11-25", "2026-11-26T19:25:00Z", 20)))
    op = Path(tempfile.mkdtemp(prefix="op10-", dir=str(_TMP))) / "op"
    REAL_RUN(["git", "clone", "-q", str(origin), str(op)], check=True, capture_output=True)
    (op / P.REL).write_text(json.dumps(req("2026-11-26", "2026-11-26T22:40:02Z"), indent=1) + "\n", encoding="utf-8",
                            newline="\n")
    git(op, *OP, "commit", "-q", "-am", "signals: post-close build request for 2026-11-26")
    git(op, "push", "-q", "origin", "main")
    head = out(origin, "rev-parse", "main")
    lines = []
    assert Q.run_safely(vm, say=lines.append, now=at(2026, 11, 26, 23, 25)) == "wait", lines      # 45 min old
    assert Q.run_safely(vm, say=lines.append, now=at(2026, 11, 27, 0, 25)) == "exhausted", lines
    assert [l for l in lines if l.startswith("exhausted:") and "after 20 retries" in l and "alert queued" in l], lines
    assert out(origin, "rev-parse", "main") == head                     # nothing pushed
    files = [p.name for p in alerts.DIR.iterdir() if p.name.startswith("a-")]
    assert len(files) == 1, files
    print("t10 real git: a holiday's 22:40 request on top of retry 20 keeps the count (history on origin/main) OK")


if __name__ == "__main__":
    t1_the_close_it_waits_for()
    t2_the_decision_table()
    t2b_a_whole_night_that_never_updates()
    t2c_a_us_holiday_does_not_restart_the_count()
    t3_the_retry_request_and_its_message()
    t4_run_with_stubbed_git()
    t5_the_alert_spool_takes_it_once()
    t6_never_raises()
    t7_the_publish_line_runs_it_after_the_publish()
    t8_python39_and_imports()
    t9_real_git_retry_until_current()
    t10_real_git_holiday_request_keeps_the_count()
    print("ALL POST-CLOSE RETRY TESTS PASS")
