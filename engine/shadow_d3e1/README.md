# D3+E1 shadow curve (the original model)

`data/d3e1_shadow_curve.json` is one line on the dashboard's Model tab: what the original model, **D3+E1 with tie-break A**,
would have done with HK$200,000 in cash from the first US session on or after 2015-05-04 to the last settled close, one point
per weekday, in HKD. A GitHub job rebuilds the whole line every night and commits it only when every check passes: on the
VM's 22:40 UTC post-close request (a push of `data/post_close_build.json`, Mon-Fri, since 16 Dec 2026), again on each hourly
retry of that request while a line is behind (below), and on its Tue-Sat 02:30 UTC schedule. From 2026-12-16 the same job also
appends to `data/d3e1_forward_log.json`, an add-only record of each night's day returns that the Model tab's forward view is
drawn from (see "The forward log"). It never trades, and no trading code reads either file: the one reader under `execution/`
is `post_close_retry.py`, which takes only the curve's `as_of_bar` to decide whether to ask GitHub again (see "Hourly retry").

The same job and run also draw a second line, **the original model with the 100-day market filter**: the same rules, but no
new buy in a market whose home index closes below its 100-day average (see "The market-filter line"). Its files are
`data/d3e1_mf_shadow_curve.json` and `data/d3e1_mf_forward_log.json`, with the same schemas, checks, E1 rule and add-only rule.
The two lines stand alone (review L4): each is written and committed when its own checks pass. A refused line fails the run
loudly but never holds back the other.

## What the line is

- **The rules:** the live bot's own rules as frozen for the forward scoreboard on 2026-11-05 (commit aace4aa7): E dips with the
  E1 earnings filter on US names, D3 cards after them, ranked by raw 90-day momentum within each tier (tie-break A), one pool
  of 15 slots, cash-free sizing, HK$50,000 order cap, kill switch off, the HKD fix and IB's 5% hold on FX conversions. This is
  the scoreboard's `LIVE` arm, unchanged.
- **The engine:** the repo's frozen live-faithful simulator (`engine/forward/live_sim.py` through `fp_sim.ForwardSim`): two runs
  a weekday, each market decided on its final close, limit entries at the signal close +0.5% on the venue tick, exits at the next
  open, whole shares and board lots, IBKR commissions, HK stamp duty, EU transaction taxes, dividends net of withholding,
  per-currency cash. Nothing in `engine/forward/` is edited: those files are hashed in
  `data/forward_scoreboard/frozen/MANIFEST.json` and the run stops if any has moved. Only the start capital differs from the
  frozen settings (HK$200,000 here, HK$222,000 there); it is passed to the simulator, never written to a file.
- **The prices:** Yahoo daily bars as traded, with dividends, splits and Yahoo's back-adjustment steps as events
  (`engine/forward/data_store.py`), from 2014-01-02 so every rule has its 260 bars before the start.
- **E1:** SEC EDGAR EPS facts, read strictly by filing date: a dip on day d sees only filings dated on or before d.
- **The list:** today's list as frozen on 2026-11-05 (`data/forward_scoreboard/frozen/list.json`): 992 tickers, of which the 882
  in US, JP, HK and EU stocks and 2 crypto names are simulated (crypto takes list room but is never bought, as live). V19's own
  list (`engine/v19_runtime/cache_tickers.json`, 990 tickers) is entirely inside it; the frozen list has two more (6594.T, MSTR).
  In practice both lines run on the same list.

## What the line is not

- **Not the account's record, and not achievable.** The past part is a backtest on today's list: it holds today's survivors and
  winners in every past year (a name bought in 2016 that only joined an index in 2024). On the real index members of each year
  the same rules made far less (see "What to plan on" in WIKI.md). Label the history as a backtest on today's list.
- **Not like for like with V19's engine.** Same list, same start, same capital, but a different simulator and price source: V19
  runs on Antigravity's back-adjusted panel with its own cost model; this runs on traded prices with IBKR's costs. Part of any gap
  between the two lines is engine, not rules.
- **Not a fresh start at a later date.** From HK$200,000 in 2015 the line grows past HK$1M. The HK$50,000 order cap then keeps
  much of the money in cash (about 60% at the end of the 15 December 2026 local check run, which had E1 off), which a HK$200,000
  account would not see. The path is also sensitive to the capital: the same start at HK$222,000 made about 1.8 points a year
  less in that check run, from different lots and different trades, not from a different rule.
  Rebasing the line to 100 on a recent date does not turn it into a fresh start there.
- **Not the forward scoreboard.** The scoreboard (`engine/forward/run_scoreboard.py`) starts on 2026-11-06 at HK$222,000 and is
  read about twice a year; this line neither reads nor writes its readings or its store.

## The market-filter line

- **The rule** is the one the live bot logs in shadow mode (`engine/market_trend.py`) and the research arm MF100 tested (studies
  of 27 Oct, 20 Nov and 21 Nov 2026): no new buy in a market while its home index (US `^GSPC`, HK `^HSI`, JP `^N225`, EU
  `^STOXX50E`) closes below the mean of its last 100 closes, the bar itself included, on the unrounded numbers. A candidate is
  judged on its index's last bar on or before its own decision bar: the 23:35 UTC run reads that day's close in every market, the
  09:00 UTC run reads the previous US close. Exits are never gated. A skipped candidate takes no slot, no cash and no conversion;
  the next candidate on the list gets the slot. A market with no index bar yet counts as not below.
- **How, without editing frozen code.** The frozen simulator already carries the switch the research runs used: `kill`
  `"mkt100"` loads a table of index-below flags (`live_sim.load_index(100)`), and the entry loop skips a flagged candidate before
  any sizing ("home index below its long average"). `market_filter.py` builds that table from the run's own Yahoo bars of the
  four indices (the frozen `load_index` would read index files from a scratch folder this repo does not have), puts it where
  `load_index` looks first (`live_sim._IDXS[100]`) for the one simulation only, passes it again as `idx_tab`, and sets
  `kill = "mkt100+off"` (filter on, kill switch off as frozen). Everything else is the original model's run: same list, same
  E1 verdicts, same start, same capital, same costs.
- **Its own checks.** An index with no bars, no fresh bars, fewer than 100 bars before the start, or a newest bar more than 5
  weekdays before the close (`market_trend.MAX_BAR_AGE_WEEKDAYS`) refuses the filter's line only (a failed index download does
  not count against the original model's download gate); so does a failed filter simulation, a filter curve that fails its own
  checks, or one that valued other days than the original model. The report (`report_mf.json` in CI) has
  `"variant": "mf"` and a `market_filter` block: the rule, each index on the last bar, and how many candidates were skipped.
  `check_curve.py --variant mf` requires the filter's model name, that report, and `market_filter.ran == "yes"`.
- **Read it as** the same backtest on today's list as the original line, with the same caveats. The filter is log-only in the
  live bot; this line trades nothing.

## How it is fed

`run_shadow_curve.py` keeps a cache folder (in CI: `~/.cache/d3e1-shadow` in actions/cache; locally: `--cache-dir`):

- `bars/<ticker>.csv.gz`: as-traded bars, one file a name, written to 10 significant digits, only up to the last settled close.
  An empty cache is a **cold build**: every name from 2014-01-02 (about 890 requests, about 4 minutes at the default throttle).
  A warm night asks Yahoo only for each name's last 35 days and keeps the stored bar at the start of that window (a window's
  first bar has no back-adjustment step). Yahoo's chart API returns prices split-adjusted to today, which `to_actual` turns back
  into traded prices, so a window ending today always joins the stored bars cleanly, splits included. The run always simulates
  on the bars read back from these files, so a warm night and a cold build give the same curve while no name has vanished from
  Yahoo in between (checked on 15 December 2026: 3,031 points, no difference). `--cold` forces a cold build; so does the
  workflow's `cold_build` input.
- Requests are throttled (one start every 0.25 s across 4 workers); an HTTP 429 pauses every worker for 20, 60, then 120
  seconds before the name counts as failed. A name Yahoo no longer has is carried from the cache and named in the report.
- **Keep the cache warm.** Only the cache remembers a name after Yahoo forgets it (`--cold` still keeps the cached bars of a name
  Yahoo no longer gives). A build from an empty cache cannot: on 15 December 2026
  Yahoo already gave AES, KVUE and TECH (taken over or delisted since the list was frozen) one bar each, so those three are absent
  from the whole backtest (879 of the 882 names have history). actions/cache drops an entry unused for 7 days, so a job left off
  for a week starts cold, and the history can shift a little where names have vanished since.
- `sec/<ticker>_<concept>.json.gz`: SEC's companyconcept answers as sent. A name is asked again when its latest E card is on or
  after the day the copy was fetched (the copy may miss that day's filings), or when the copy is 30 to 39 days old. If SEC cannot
  be asked and a copy exists, the copy is used and the name is listed under `stale_fallback`.

The SEC client name comes only from the `SEC_USER_AGENT` repo secret (in the environment of the CI step). Without it SEC is
never asked; no contact string is written anywhere in this code.

## The forward log

The whole backtest re-runs every night, so tonight's curve can differ from last night's in the past (Yahoo revises bars;
names vanish). A forward line rebased from tonight's curve could therefore be rewritten silently. The forward view is drawn
from `data/d3e1_forward_log.json` instead (`forward_log/1`, the same schema as V19's `data/v19_forward_log.json`):

- `forward_start` is 2026-12-16. Each night, for every curve date after the last logged date and on or after that day, one row
  is appended: `ret` = tonight's value on the date over tonight's value on the previous curve date, minus 1; `nav_run` =
  tonight's value on the date (reference only); `history_moved_pct` = tonight's value on the last previously logged date over
  that row's `nav_run`, minus 1, x 100 (0.0 when nothing was logged before; the same for every row added that night); then
  `logged_utc` and `run` (the GitHub run id, or `local`).
- Nights the job missed are caught up: the next run appends every missed date from its own curve. The simulator values every
  weekday, so the log may skip none.
- A logged row is never changed. `check_curve.py` refuses a log whose earlier rows differ from the copy committed at git HEAD,
  that lost a row or changed its header, whose dates are not ascending and unique weekdays from 2026-12-16, or whose `ret` is
  not finite or beyond +-50%.
- Only a run whose E1 ran in full, and whose curve passes every publishing check, may add a row. A local or E1-off run never
  touches the log. Before 2026-12-16 has a close, no log file is created.
- **Back-filled rows** (review L4). When one run appends several rows, every row but the newest carries `"backfilled": true`:
  its day return comes from a later night's run, not from the night after its own close. That happens after nights the job
  missed or a line was refused, and on the filter log's first run if the filter's line ships after 2026-12-16: that run appends
  every date from 2026-12-16 from its one curve, all but the newest marked. A row logged the night after its close has no such
  key. `check_curve.py` requires the flag exactly on the rows that share `logged_utc` and `run` with the next row, never
  `false`, and, like every field, never changed or dropped once committed.
- `data/d3e1_mf_forward_log.json` follows the same rules with the filter's model in its header. Each log gains its rows when
  its own line passes; a night one line was refused, the other's log still advances, and the refused one catches up later with
  back-filled rows.

## When nothing is written

The run exits 2 and leaves both lines' data files untouched when any of the first three holds (they are shared), and leaves a
line's files untouched when the last three hold for that line:

- a frozen file or the manifest has moved;
- more than 0.5% of the downloads failed, an exchange rate or the interest-rate series has no fresh bars, more than 5% of the
  names Yahoo answered for end over 7 days early, or the prices stop short of the last settled US close: the newest US bar, or
  fewer than 95% of the US names Yahoo answered for, before the last NYSE session on or before the run's close
  (`engine/nyse_holidays.py`, so a US holiday never refuses a run). Since 16 Dec 2026, by the owner's approval; it used to take a
  newest US bar up to 4 days old, so a run a session short was published as tonight's line;
- E1 did not run on every US name it had to judge (switched off, no `SEC_USER_AGENT`, SEC out of reach for a name with no
  cached copy), or more than max(5, 2%) of those names had to use an older copy;
- the curve fails `check_curve.py`: the schema's keys exactly, ascending weekdays, no NaN, start on 2015-05-04 to 05-08 with
  HK$200,000, the first point within 5% of the capital, no one-day move over 35%, the last point on `as_of_bar`, at most 6 days old;
- the run was offline, or used another start, capital or end than the published one;
- the forward log would fail its checks (above), or tonight's curve lacks the last logged date.

With the market filter (the default), the filter's line is also refused on its own checks (see "The market-filter line"). The
exit code is 0 only when every line was written; 2 when any line was refused, with the other line's files written if it passed.

The workflow (review L4): a refusal fails the build job's run step, so the run shows red, and the check, summary and hand-over
steps still run (`!cancelled()`). The commit job runs on `main` whenever the run was not cancelled, also after a failed build
job: it trusts nothing the build job says. It refuses everything if a hand-over file is a link; then, up to three times, it
fetches `origin/main`, resets to it, and for each line separately checks its curve, report and log with `check_curve.py`
(the runner's own Python, standard library only; `--variant mf` for the filter's) against that HEAD, and copies that line's
files in only if they pass. It refuses if anything else is staged, reads `as_of_bar` from the curves it copied (they must
agree), commits with `[skip ci]` and pushes. A push race starts again from the new `origin/main`; nothing is rebased. A line
it left out fails the job with an `::error::` naming it.

## Hourly retry

The VM's 22:40 UTC request starts this job and the V19 book job at once (both have a push trigger on
`data/post_close_build.json`). If either file on `main` is still behind the last settled US close afterwards - this line's
`as_of_bar`, or the V19 book's - the VM's hourly :25 publish run pushes the request again, at most 20 times per close, then
sends one Telegram alert (`execution/post_close_retry.py`; see `engine/v19_runtime/README.md`, "Fresh prices and the hourly
retry"). A retry while this line is already current (only the V19 book behind) re-runs the job: the same close again, its curve
re-committed, no new forward-log row - at most 20 times a close. There is no gate step to skip it: one would need a job the commit
job depends on, a change to this workflow's reviewed shape (the commit job takes nothing from the build job and runs after a
failed build too), left for a later release. The VM does not retry from 21:00 to 22:40 UTC on a weekday (the run reads its clock
some minutes after the push, so 21:25 is held as well as 22:25), so a retry never makes this job freeze a forward-log row for a
close before that close's own 22:40 request.

## Running it

From the repo root (Python 3.11+, numpy, pandas):

    python engine/shadow_d3e1/run_shadow_curve.py --e1 on --publish        # as CI: needs SEC_USER_AGENT
    python engine/shadow_d3e1/run_shadow_curve.py --e1 off --out OTHER.json --cache-dir DIR   # no SEC access: a local check
    python engine/shadow_d3e1/run_shadow_curve.py --offline --e1 off --out OTHER.json --cache-dir DIR --start 2015-06-01 --capital 222000
    python engine/shadow_d3e1/check_curve.py data/d3e1_shadow_curve.json --report REPORT.json --max-age-days 6 \
        --log data/d3e1_forward_log.json --log-git-path data/d3e1_forward_log.json
    python engine/shadow_d3e1/check_curve.py data/d3e1_mf_shadow_curve.json --variant mf --report REPORT_mf.json \
        --max-age-days 6 --log data/d3e1_mf_forward_log.json --log-git-path data/d3e1_mf_forward_log.json
    python engine/shadow_d3e1/test_shadow_curve.py                          # offline tests

A run with `--e1 off` is D3+E, **not the live model**; its files say so in `model`, and the runner refuses to write them to
the data files; it never adds a forward-log row. `--log` / `--log-from` name the log written and read (default
`data/d3e1_forward_log.json` for both; CI reads the committed log and writes the hand-over copy). Every run writes a report (`--report`, default `<cache-dir>/last_report.json`) with the E1 counts,
the data counts, the end value, growth a year, worst fall, buys filled, timings and peak memory.

The filter's files sit beside the original's unless named: `--mf-out`, `--mf-report`, `--mf-log`, `--mf-log-from` (defaults:
the data files beside the data files, else the same name with `_mf`, so `--out x/curve.json` gives `x/curve_mf.json` and
`d3e1_forward_log.json` gives `d3e1_mf_forward_log.json`). `--mf off` runs the original model alone, as before the filter's
line was added; its curve is the same either way.

## Files

| File | What |
| --- | --- |
| `run_shadow_curve.py` | the runner and its command line |
| `market_filter.py` | the 100-day market filter: the index table, its data checks, switching it on in the frozen simulator |
| `cache.py` | the bar and SEC caches, the throttle |
| `check_curve.py` | the checks before a commit, curve and forward log (standard library only) |
| `test_shadow_curve.py` | offline tests |
| `.github/workflows/d3e1-shadow-curve.yml` | the nightly job: read-only build job, small main-only commit job |
| `data/d3e1_shadow_curve.json`, `data/d3e1_forward_log.json` | written by the job only (the log from 2026-12-16 on) |
| `data/d3e1_mf_shadow_curve.json`, `data/d3e1_mf_forward_log.json` | the same for the market-filter line |
