"""NYSE full-closure holidays, 2026 and 2027 - for the DATA freshness checks only.

Which US close must tonight's prices reach? The jobs that publish model files use a
weekday rule (engine/forward/scoreboard.last_finished_close, engine/v19_runtime/
book_checks.last_finished_close): the last weekday whose close is at least an hour old at
22:00 UTC. On a US market holiday that weekday has no US bar at all, so a check that asks
for "a bar on the last weekday" would fail every holiday night. This table lets the checks
step back over the days the NYSE was shut:

  * engine/v19_runtime (update_live_cache.update_all, build_target_book.main): the V19 book
    job fails, red and with nothing committed, when SPY or most US stocks do not reach the
    last settled US close;
  * engine/shadow_d3e1/run_shadow_curve.data_gates: the original model's shadow job refuses
    the same way;
  * execution/post_close_retry.py: the VM's hourly retry of the post-close request - a
    holiday is never a close it waits for.

It is NOT the bot's trading clock. execution/market_clock.py (the session table the bot
trades by) does not read it, and no trading module imports it (engine/test_nyse_holidays.py
checks both). There is no market-calendar guard in the bot, by the owner's choice.

Source: NYSE, "Holidays & Trading Hours", https://www.nyse.com/markets/hours-calendars
(read 2026-12-16). Full closures only: the 13:00 early closes (27 Nov 2026, 24 Dec 2026,
26 Nov 2027) still have a close and a bar. 1 January 2028 is a Saturday and the NYSE does
not close on Friday 31 December 2027 for it (the page's 2028 column shows no New Year's Day
closure), so 2027 ends with an ordinary session.

Outside the table (before 2026, after 2027) every weekday counts as a session. That is the
strict side: a holiday there reads as a missing close, so a job fails red or the retry asks
again - a stale file is never taken as current. engine/test_nyse_holidays.py fails from
1 December 2027 so the next year is added before the table runs out.

Standard library only and Python 3.9 compatible: the VM imports it (by path) under
/usr/bin/python3.
"""
import datetime as dt

SOURCE = "https://www.nyse.com/markets/hours-calendars"
FIRST_YEAR = 2026
LAST_YEAR = 2027

# date -> the holiday's name as the NYSE page gives it
FULL_CLOSURES = {
    # 2026
    dt.date(2026, 1, 1): "New Year's Day",
    dt.date(2026, 1, 19): "Martin Luther King, Jr. Day",
    dt.date(2026, 2, 16): "Washington's Birthday",
    dt.date(2026, 4, 3): "Good Friday",
    dt.date(2026, 5, 25): "Memorial Day",
    dt.date(2026, 6, 19): "Juneteenth",
    dt.date(2026, 7, 3): "Independence Day (observed)",
    dt.date(2026, 9, 7): "Labor Day",
    dt.date(2026, 11, 26): "Thanksgiving Day",
    dt.date(2026, 12, 25): "Christmas Day",
    # 2027
    dt.date(2027, 1, 1): "New Year's Day",
    dt.date(2027, 1, 18): "Martin Luther King, Jr. Day",
    dt.date(2027, 2, 15): "Washington's Birthday",
    dt.date(2027, 3, 26): "Good Friday",
    dt.date(2027, 5, 31): "Memorial Day",
    dt.date(2027, 6, 18): "Juneteenth (observed)",
    dt.date(2027, 7, 5): "Independence Day (observed)",
    dt.date(2027, 9, 6): "Labor Day",
    dt.date(2027, 11, 25): "Thanksgiving Day",
    dt.date(2027, 12, 24): "Christmas Day (observed)",
}
COVERED_UNTIL = dt.date(LAST_YEAR, 12, 31)


def _day(d):
    """A date from a date, a datetime (its date) or a 'YYYY-MM-DD...' string."""
    if isinstance(d, dt.datetime):
        return d.date()
    if isinstance(d, dt.date):
        return d
    return dt.date.fromisoformat(str(d)[:10])


def covers(d):
    """True when the table knows the holidays of d's year."""
    return FIRST_YEAR <= _day(d).year <= LAST_YEAR


def is_session(d):
    """True when the NYSE trades on d: a weekday that is not a full closure. Outside the
    table every weekday is a session (the strict side - see the module docstring)."""
    d = _day(d)
    return d.weekday() < 5 and d not in FULL_CLOSURES


def holiday_name(d):
    """The closure's name, or None when d is not a listed full closure."""
    return FULL_CLOSURES.get(_day(d))


def session_on_or_before(d):
    """The last NYSE session on or before d (a date)."""
    d = _day(d)
    for _ in range(15):                          # no closure run is longer than a long weekend
        if is_session(d):
            return d
        d -= dt.timedelta(days=1)
    raise ValueError("no NYSE session in the 15 days to %s" % d)
