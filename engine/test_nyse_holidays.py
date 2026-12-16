#!/usr/bin/env python3
"""Tests: engine/nyse_holidays.py, the data checks' NYSE full-closure table (16 Dec 2026).

Run from the repo root:  python engine/test_nyse_holidays.py

What must stay true:
  * the table is the NYSE's published full closures for 2026 and 2027, every one a weekday;
    no early-close day is in it; 31 Dec 2027 is a session (1 Jan 2028 is a Saturday);
  * session_on_or_before steps back over weekends and closures only;
  * outside the table every weekday is a session (the strict side);
  * THE TABLE MUST NOT RUN OUT: this suite fails from 1 December of the table's last year,
    so the next year's dates are added from the NYSE page before the checks lose them;
  * it is not the bot's trading clock: no trading module imports it, nor market_clock;
  * standard library only and Python 3.9 syntax (the VM loads it by path).
Offline; reads only repo files.
"""
import ast
import datetime as dt
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import nyse_holidays as NY   # noqa: E402

D = dt.date


def t1_the_published_table():
    want = {
        2026: ["2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19",
               "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25"],
        2027: ["2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
               "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"],
    }
    have = sorted(d.isoformat() for d in NY.FULL_CLOSURES)
    assert have == want[2026] + want[2027], have
    assert all(d.weekday() < 5 for d in NY.FULL_CLOSURES)                  # observed dates, never a weekend
    for early in ("2026-11-27", "2026-12-24", "2027-11-26"):                # 13:00 closes still close
        assert NY.is_session(early), early
    assert NY.is_session("2027-12-31")                                      # no closure for Sat 1 Jan 2028
    assert NY.holiday_name("2026-12-25") == "Christmas Day" and NY.holiday_name("2026-12-24") is None
    assert (NY.FIRST_YEAR, NY.LAST_YEAR) == (2026, 2027) and NY.COVERED_UNTIL == D(2027, 12, 31)
    assert NY.SOURCE == "https://www.nyse.com/markets/hours-calendars"
    assert NY.SOURCE in (HERE / "nyse_holidays.py").read_text(encoding="utf-8")
    print("t1 the NYSE's 2026 and 2027 full closures exactly; early closes and 31 Dec 2027 are sessions OK")


def t2_stepping_back():
    s = NY.session_on_or_before
    assert s(D(2026, 12, 15)) == D(2026, 12, 15)                            # an ordinary Tuesday
    assert s(D(2026, 12, 19)) == D(2026, 12, 18) == s(D(2026, 12, 20))       # weekend -> Friday
    assert s(D(2026, 12, 25)) == D(2026, 12, 24)                            # Christmas
    assert s(D(2026, 12, 27)) == D(2026, 12, 24)                            # Christmas + weekend
    assert s(D(2026, 11, 26)) == D(2026, 11, 25)                            # Thanksgiving
    assert s(D(2027, 1, 1)) == D(2026, 12, 31)                              # New Year across the year end
    assert s(D(2027, 1, 18)) == D(2027, 1, 15)                              # MLK Monday -> Friday
    assert s(D(2027, 3, 26)) == D(2027, 3, 25)                              # Good Friday
    assert s(D(2027, 7, 5)) == D(2027, 7, 2)                                # observed Independence Day
    assert s(D(2027, 12, 26)) == D(2027, 12, 23)                            # observed Christmas + weekend
    assert s(dt.datetime(2026, 12, 25, 23, 0)) == D(2026, 12, 24)           # a datetime: its date
    assert s("2026-12-25") == D(2026, 12, 24)                               # a string
    print("t2 weekends and closures are stepped over, nothing else OK")


def t3_outside_the_table_every_weekday_counts():
    assert not NY.covers(D(2025, 12, 25)) and not NY.covers(D(2028, 1, 17)) and NY.covers(D(2027, 6, 1))
    assert NY.is_session(D(2025, 12, 25))                                   # a real holiday, unknown here
    assert NY.session_on_or_before(D(2028, 1, 17)) == D(2028, 1, 17)        # MLK 2028: strict, not skipped
    assert not NY.is_session(D(2028, 1, 15))                                # still no weekend session
    print("t3 outside 2026-2027 every weekday is a session - the strict side OK")


def t4_the_table_has_not_run_out():
    """Fails loudly from 1 December of the last year: add the next year from the NYSE page."""
    today = dt.date.today()
    warn_from = D(NY.LAST_YEAR, 12, 1)
    assert today < warn_from, (
        "engine/nyse_holidays.py covers NYSE closures only to %s and today is %s: add %d's full "
        "closures from %s (and raise LAST_YEAR), or the V19 book job, the shadow job and the VM's "
        "post-close retry will read every %d US holiday as a missing close"
        % (NY.COVERED_UNTIL, today, NY.LAST_YEAR + 1, NY.SOURCE, NY.LAST_YEAR + 1))
    assert today.year >= NY.FIRST_YEAR
    print("t4 the table runs to %s; this suite fails from %s OK" % (NY.COVERED_UNTIL, warn_from))


def t5_not_the_trading_clock_and_stdlib_39():
    ex = REPO / "execution"
    readers = sorted(p.name for p in ex.glob("*.py")
                     if not p.name.startswith("test_") and "nyse_holidays" in p.read_text(encoding="utf-8"))
    assert readers == ["post_close_retry.py"], readers                       # the retry, and nothing that trades
    for name in ("ib_bot.py", "ib_orders.py", "ib_commands.py", "v19_adapter.py", "daily_signal.py",
                 "market_clock.py", "broker.py"):
        src = (ex / name).read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import|from)\s+post_close_retry\b", src, re.M), name
    src = (HERE / "nyse_holidays.py").read_text(encoding="utf-8")
    tree = ast.parse(src, filename="nyse_holidays.py", feature_version=(3, 9))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(str(node.module).split(".")[0])
    assert mods == {"datetime"}, mods
    print("t5 read only by the data checks and the retry, never by trading code; stdlib, Python 3.9 OK")


if __name__ == "__main__":
    t1_the_published_table()
    t2_stepping_back()
    t3_outside_the_table_every_weekday_counts()
    t4_the_table_has_not_run_out()
    t5_not_the_trading_clock_and_stdlib_39()
    print("ALL NYSE HOLIDAY TABLE TESTS PASS")
