# V19 runtime (vendored from Antigravity, 2026-12-14)

Runs V19-Cap30-Live after every US weekday close and publishes three files:

| File | What |
|---|---|
| `data/v19_target_book.json` | what the model holds at the close, what it queued there for the next open, and what it holds after that open (schema `v19_target_book/1`); **one book per close** |
| `data/v19_curve.json` | the model's daily equity from its first bar at HK$200,000 (schema `model_curve/1`), re-simulated in full each night |
| `data/v19_forward_log.json` | add-only: one frozen day-return per trading date from 2026-12-16 (schema `forward_log/1`); created by the first run that reaches that date |

**Nothing here trades.** The bot plans from the book with `execution/v19_adapter.plan_v19`
(its module docstring is the interface) and sends V19 orders only when `ib_bot.LIVE_MODEL`
is `"V19"`; by default it runs D3+E1 and the V19 plan is a logged dry run.
`execution/daily_signal.py` reads the book for the Telegram digest.

## Why it runs in CI and not on the trading VM

| | VM (`VM.Standard.E2.1.Micro`) | needed |
|---|---|---|
| RAM | 946 MB, **~491 MB free** | **~2.0 GB** peak, measured (1,964-1,987 MB on 15 Dec 2026) |
| pandas | not installed on either interpreter | required |
| shape | "does not support resizing" | — |

Nearly all of it is at *import* — unpickling the caches and building the 3023x878 panel.
`.github/workflows/v19-target-book.yml` runs it on a GitHub runner instead.

## When it runs: one book per close

- **22:40 UTC Mon-Fri, after the US close** - the VM's post-close request
  (`execution/post_close_build.py` commits `data/post_close_build.json` to main without
  `[skip ci]`) starts this workflow (`on: push`, that path only). The build itself measured
  ~3.5 min on the desktop (the next-open run adds ~2-3 s); in CI, with the install and the
  ~400 MB cache restore, the 16 Dec 2026 request (22:40:03 UTC) had its book on main at
  22:43:23, so the book for that day's close should be on main well before the 23:35 UTC trading run, which
  then trades V19's next-open decisions at the very next open - the sim's own timing. If it
  is late, the 23:35 run finds a stale book and buys nothing (stop sells only).
- **Hourly retry until current** (owner, 16 Dec 2026). While main's book, or the original
  model's shadow curve, is behind the last settled US close, the VM's hourly :25 publish
  run pushes the request again (`execution/post_close_retry.py`), at most 20 times a close,
  then sends one Telegram alert. See "Fresh prices and the hourly retry" below.
- **02:00 UTC Tue-Sat - backup only.** The first step (`book_checks.py --gate`, standard
  library, before anything is installed) skips the whole run when the committed book
  already covers the last settled close. It builds only if the 22:40 run failed or never
  came.
- **One book per close.** Once a book for a close is on main the bot may have traded it, so
  no later run replaces it: `build_target_book.py` writes nothing when git HEAD already has
  a book for the same close (`--replace-same-close` exists for a deliberate desktop rebuild,
  never in CI), and the commit job re-checks against the newest main
  (`book_checks.py --close-status`: only a book for a LATER close is committed). The curve
  and forward log are committed only with a new book, so the add-only log is unaffected.
  The rule protects only books the bot can trade: a committed book WITHOUT
  `target_after_next_open` (the older advisory format) never locks its close - the gate
  builds and the commit job replaces it with the same close's new-format book.
- A run by hand (`workflow_dispatch`) always builds and is held to the same rule.

## Fresh prices and the hourly retry

Owner, 16 Dec 2026: *"if pricing update failed, auto retry every hour until data updated"*,
and approval to start the original model's shadow job on the 22:40 request and require the
settled close there too.

**The failure it fixes.** On 16 Dec the 13:02 UTC run counted 987/987 tickers "updated"
while SPY's newest bar stayed at 14 Dec: `update_live_cache.py` fetches with a 7-day overlap,
so every ticker whose fetch returned overlapping rows counted, moved or not. The job went
green with a 14 Dec book although the 15 Dec close had settled.

**The rule.** The close the prices must reach is `book_checks.settled_us_close(now)`: the
weekday rule (`last_finished_close`, 22:00 UTC) stepped back over NYSE full closures from
`engine/nyse_holidays.py` (official NYSE dates for 2026 and 2027; the source is cited in the
file). So a US holiday never fails a run: on 25 Dec the close to reach is 24 Dec. The table
is used only by these data checks and the retry, never by the bot's trading clock
(`execution/market_clock.py`); `engine/test_nyse_holidays.py` fails from 1 Dec 2027 so the
next year is added in time, and outside the table every weekday counts (the strict side:
a red job and a retry, never a stale book taken as current).

| Check | Where | Fails when |
|---|---|---|
| SPY | `update_live_cache.us_close_check` | its newest bar is before the settled US close |
| US stocks | same | fewer than 95% (`book_checks.MIN_US_AT_CLOSE`) of the US stocks Yahoo answered for tonight have that close's bar |
| Cache-priced V19 ETFs (17 Dec) | same | any of GLD, SLV, TLT, QQQ, SMH, XLK, SHY (`book_checks.CACHE_US_ETFS`) ends before it, or is missing |
| US-priced ETF files | `build_target_book.main` after `real_etfs.refresh` | TBF, USDU, PDBC or BIL ends before it |
| The book | `build_target_book.main` (with `--refresh`) | `as_of_bar` is before it |

Any of them: exit non-zero, nothing written, the job is red and nothing is committed.

The seven cache-priced ETFs (Antigravity patch 04, 17 Dec 2026) are V19's ETF universe
minus the four real CSVs. `universe.market_of` classes them "ETF"/"BOND", so the US-stock
share never counted them: one could end a day short and the book still went out. Each is
checked on its own, like SPY. Before failing, SPY and any of the seven still short of the
close are asked for once more, one ticker per Yahoo request
(`update_live_cache.refetch_close_laggards`), because a batch answer can lack one name's
newest bar and the hourly retry (below) first comes at 00:25 UTC, after the 23:35 trading
run: a red 22:40 build costs that night's V19 rebalance. `refresh_report.json` records each
ETF's newest bar (`us_close.cache_etf_last`) and what the second try brought
(`close_refetch`); on a red night the job log's `[live-cache]` lines say the same.

The original model's shadow job has the same rule (`engine/shadow_d3e1/run_shadow_curve.data_gates`:
the newest US bar and 95% of the US names Yahoo answered for), replacing its old
"newest US bar up to 4 days old".

The US-stock share counts only the names Yahoo answered for (review M1). A name it does not
answer for at all - delisted, renamed or bought out in the frozen 990-ticker list - is the
coverage rule's (95% of every ticker must refresh): counted in the US share too, about two
dozen dead US names would fail the job every night, at half the dead names the coverage rule
allows. Names that answer with rows that stop short (the 16 Dec 13:02 case) still count.

**One clock per run** (review L5). `build_target_book.main` reads the clock once, when it
starts, and every close it needs comes from that reading: the refresh's SPY, US-stock and ETF check
(passed as `update_live_cache.py --now`), the ETF-file check, the panel cut in `build()` and
the book check. A run that started before 22:00 UTC and reached its checks after it used to
check the stocks for one close and book the next.

**The retry** (`execution/post_close_retry.py`, inside the VM's hourly :25 publish line,
after its own publish; the VM's crontab cannot change). Each run waits for D, the last NYSE
session whose 22:40 UTC request time has passed, and reads origin/main:

| State | Action |
|---|---|
| this book (`decided_on_close`, `as_of_bar`) and the shadow curve (`as_of_bar`) reach D | nothing |
| either behind, last request under 55 min old | wait (see "When the first retry goes" below) |
| either behind, 20 retries already made for D | none more; one Telegram alert (`alerts.enqueue`, once per close) |
| either behind, 21:00-22:40 UTC Monday to Friday | wait for the 22:40 request (review L4, below) |
| either behind otherwise | push `data/post_close_build.json` again with `"attempt": n` and a new `requested_at`: both jobs (and `daily.yml`) start |

**When the first retry goes.** After a 22:40 request that reached main, 00:25 UTC: at 23:25
the request is only 45 minutes old. When the 22:40 request never reached main (the push
failed, the VM was down), the newest request on main is a day old and 23:25 retries at once -
the one chance of a book before the 23:35 trading run. This job takes a few minutes (16 Dec
2026: request 22:40:03, book on main 22:43:23), so that book lands at about 23:29-23:34, just
before the run - or just after it when GitHub is slow. One book per close holds either way.
A book that lands after the 23:35 run has read main is never traded: that run saw a stale
book (stop sells only, no buys), V19 orders go only at the 23:35 run, and by the next one the
next close's book is due.

**No retry from 21:00 to 22:40 UTC on a weekday** (review L4). From 22:00 the jobs' weekday
rule (`book_checks.last_finished_close`) already takes the day's own close as settled. A retry
for D at 22:25 would make the V19 job book D+1 from prices taken before the 22:40 request,
and one book per close would then lock it; the shadow job would freeze its forward-log row
for D+1 the same way. The 21:25 slot is held too: the jobs read their clock some minutes
after the push (this job's gate and build, the shadow job's start), later when GitHub queues
them or this job's cache has to be built cold, so a 21:25 retry could still reach 22:00.
Nothing tradable is lost: a book for D made that late is never traded (V19 orders go only at
the 23:35 run, which by then wants D+1). The 22:40 request asks for D+1. The cap's alert is
not held: at 22:40 the next close takes over, so a held alert would never go.

**The count is per close, not per file** (review L2). It is the `attempt` of the newest
request for D: the request file itself, or else the first of its earlier versions on
origin/main (`git log`, at most 8 back, read only when the file is for another day) whose
`for_close` is D. On a US holiday the 22:40 request (`for_close` = the holiday, no attempt)
overwrites the file while D is still the session before; counted by the file alone, the
count started again, and Thanksgiving gave the 25 Nov close 40 retries.

Why 20 and not 24: a weekday close is waited for from its 22:40 request to the next one, and
after the 55-minute wait and without the held 21:25 and 22:25 slots that window holds 21
hourly :25 slots (00:25 to 20:25 UTC). A cap of 24 could never be reached, so the alert would
never go; at 20 it goes at about 20:25 UTC, before the next close's request (21:25 when one
slot was missed: the cap is checked before the hold). (When two or more slots are missed -
the VM down - the cap is not reached and that close sends no alert; the next close's retries
carry on.) A Friday close is waited for over the weekend, with the same cap.
A holiday is never D, so nothing is retried for one. The retry goes through
`post_close_build.commit_request`, the 22:40 request's own one-file commit and push, under
its lock; the 22:40 request is unchanged. It never raises into the publish run.

**A retry never replaces a traded book.** The retry only pushes the request file. The gate
skips a close that is already booked; `build_target_book.py` writes nothing for a booked
close; the commit job re-checks against the newest main (`--close-status`). A retry while
only the shadow curve is behind therefore costs this job one cheap gate step. The other way
round is not as cheap: a retry while only this book is behind re-runs the whole shadow job,
which re-commits its curve for the same close (no new forward-log row; at most 20 times a
close). Its workflow has no gate step, and adding one means a job its commit job depends on -
a change to that workflow's reviewed shape, left for a later release.

**No hourly GitHub schedule.** Considered and not added: GitHub started this job's 02:00
schedule ~11 h late on 16 Dec and fired `daily.yml`'s hourly schedule 2-3 times a day from
13 to 16 Dec, while each 22:40 push started its run within seconds. A push from the VM is
the reliable trigger; the 02:00 schedule stays as the backstop for a VM outage.

## The build job

1. **Offline tests** (`python -m unittest -v test_pipeline`).
2. **Restore the cache** (`actions/cache/restore`): pickles, FRED CSVs, last night's ETF CSVs.
   On a miss, or when run by hand with `cold_build`, `cold_build_cache.py` builds it from nothing.
3. **`build_target_book.py --refresh --parity`**
   - `update_live_cache.py` pulls the last week of bars for every cached ticker. **Fails
     closed**: nothing is written if fewer than 95% of tickers come back, if any ticker the
     model reads by name (`REQUIRED_SYMBOLS`: SPY, the four country indices, ^VIX, the ETF
     sleeve, CPER/DBC, USD/JPY and the EUR/GBP/CHF rates, BTC/ETH ...) does not, or if
     FRED's CPIAUCSL (the only FRED series V19
     uses) is missing a monthly print the model would already be reading (see "FRED" below).
     If tonight's adjusted prices disagree with the cached ones on
     the overlapping days (Yahoo re-bases history after a dividend or split), that ticker's
     **full** history is downloaded again instead of being glued on with a step.
   - `real_etfs.py` re-downloads the seven real ETF/FX files V19 reads (TBF, USDU, PDBC,
     BIL, HKD=X, 3042.HK, 3046.HK) in full into `cache/real_etfs/`, the way Antigravity made
     them. Any failure stops the build. The model then reads those. (`SH.csv`/`PSQ.csv` in
     `data_real_etfs/` are not opened by any V19 code, so they are not refreshed or checked.)
   - The book is refused if any of the seven ends more than **3 weekdays** before the newest
     stock bar.
   - **The last settled US close must be in** (16 Dec 2026): the refresh fails, writing
     nothing, when SPY's newest bar, 95% of the US stocks Yahoo answered for, or any of the
     seven cache-priced V19 ETFs (GLD, SLV, TLT, QQQ, SMH, XLK, SHY; each asked for once more
     first) do not reach `book_checks.settled_us_close`; so does the build when the four
     US-priced ETF files (TBF, USDU, PDBC, BIL) or the book's own `as_of_bar` stop short of
     it. See "Fresh prices and the hourly retry".
   - The panel is cut at the **last settled close** (`book_checks.last_finished_close`, the
     forward scoreboard's rule: the day's bars count from 22:00 UTC), so a manual run during
     US hours never books an intraday bar. At 02:00 UTC this cuts nothing.
   - `audit_parity.py` (separate process) re-runs V19 to 2026-12-11 on tonight's cache with
     the frozen audited ETF files and records the gap to the audited run in the book
     (`audit_parity`). It never fails the build on the gap. Its `status` reads "drift",
     with `drift_reasons`, when the end NAV is more than 10% from the audited run's or the
     open tickers differ: a label nothing reads (it never blocks or changes the book), and a
     CI cache reads "drift" every night (about -26% on 16 Dec, other open tickers).
   - V19 itself runs exactly as the audit pack calls it (`v19_run.run_canonical_full`),
     then once more one session further for the next open (`next_open.py`, below).
   - The forward log gets one row per new trading date from 2026-12-16 (see below).
     All three files are checked by `book_checks.py` before anything is written.
4. **Check the files** again (`book_checks.py`, adds "last bar at most 6 days old" and
   compares the forward log with `git show HEAD:data/v19_forward_log.json`).
5. **Save the cache** — only after every check passed, so a bad night never becomes the
   next night's starting point.
6. **Commit job** (separate job, the only one with a write token; installs nothing):
   fetches the newest `main`, resets to it, copies the three files in, re-checks them with
   the standard-library checker (the log against HEAD), commits them together with
   `[skip ci]`, refuses if the commit touches any other path, and pushes. On a push race
   it starts again from the newest `main` (never a rebase), 3 tries. Both jobs run only
   for `refs/heads/main`.

Measured on the desktop, 15 Dec 2026 (8 cores, Python 3.13 with the pinned versions): cold
build 263 s, peak 0.72 GB (Yahoo part ~170 s); nightly `--refresh --parity` 189-214 s,
peak ~2.0 GB per process (refresh ~135-155 s, parity and book ~10-15 s each). With
FRED unreachable each run also spends ~45 s timing out on it.

The build job has a read-only token and `persist-credentials: false`. All 27 libraries
(numpy 2.4.6, pandas 3.0.3, yfinance 1.5.1, requests 2.34.2 and every transitive
dependency - the set the local verification used) are pinned with sha256 hashes in
`requirements-v19.txt` and installed with `--require-hashes --only-binary=:all:`. The cache
key prefix is `v19-cache-v2-`, so nothing from the old workflow's caches is restored.

## The forward log (`data/v19_forward_log.json`)

The curve is a full re-run every night, and its past moves with Yahoo's re-adjusted
prices (by up to ~25% seen), so a "forward" line taken from tonight's curve could be
rewritten silently. The forward view comes from this log instead:

- each night appends, for every trading date on or after 2026-12-16 later than the last
  logged one (several if nights were missed), `ret` = tonight's curve value on that date /
  its value on the previous curve date - 1, plus `nav_run` (tonight's value, reference only),
  `history_moved_pct` = how far tonight's run moved the last previously logged date's value
  (0.0 for the first rows; the same value on every row added in one night), `logged_utc`
  and `run` (GitHub run id, or `local`);
- a logged row is never changed: the build and the commit job refuse a log whose existing
  rows differ from git HEAD's copy, whose dates are not strictly ascending, that skips the
  curve's newest date, or that has a non-finite `ret` or one beyond +-50%;
- nothing is written before there is a date to log (the page copes with the file missing).

## Layout

| Path | What |
|---|---|
| `v19_paths.py` | resolves ROOT and the cache dir; replaces 15 hardcoded Windows paths |
| `engine/` | Antigravity's `config`/`universe`/`indicators`/`model_d3e1` |
| `v19_live_engine.py` + `v1{4,5,6,7,8}_clean_engine.py` | the model and its ancestry (unchanged) |
| `test_components.py` | builds the 878-column panel from the pickles (not a test) |
| `validate_v4_frontier.py`, `macro_indicators_study.py` | country gate, macro shields |
| `v19_run.py` | the canonical V19-Cap30-Live call, shared by the book and the parity run |
| `build_target_book.py` | runs V19, writes the book and the curve |
| `next_open.py` | V19's holdings after the next open, from its own engine run one session further |
| `audit_parity.py` | V19 to 2026-12-11 on this cache vs the audited figures |
| `update_live_cache.py` | incremental refresh (yfinance + public FRED, **no credentials**) |
| `cold_build_cache.py` | builds both pickles from nothing |
| `yahoo_fetch.py` | Antigravity's download recipe (start, batches, cleaning, min rows) + back-off |
| `real_etfs.py` | re-downloads and age-checks the seven real ETF/FX files V19 reads |
| `book_checks.py` | checks for the three files, the curve writer and the forward log (stdlib only) |
| `test_pipeline.py` | offline tests |
| `cache_tickers.json` | the exact 990 tickers, so a cold build is deterministic |
| `data_real_etfs/` | the nine ETF/FX files **exactly as audited** (frozen; read only by the parity run) |
| `data/hk_board_lots.json` | official HKEX lots |
| `fred_seed/` | `CPIAUCSL.csv` only, exactly as the audited run used it (9 Dec 2026 vintage) |
| `requirements-v19.txt` | every library pinned with hashes |
| `.gitignore` | keeps the default `cache/` out of git |

### FRED

V19 reads one FRED series, CPIAUCSL (via `M16_FRED_CPI_Hot`, with a 45-day publication
lag), but `build_macro_indicators` opens all six files. FRED's CSV endpoint refused or
timed out from the owner's desktop on 15 Dec 2026 (it may also from GitHub's runners).
An answer that is not that series' CSV (an HTML block page, an error text) counts as a
failure and never overwrites a file.

- **CPIAUCSL**: FRED first. If FRED fails, start from the cached file (else the committed
  `fred_seed/` copy) and extend it from the **BLS public API** (series CUSR0000SA0, CPI-U
  seasonally adjusted - the same series, no key), but only if BLS matches the FRED values on
  every month both carry (checked live on 15 Dec: 33 months, no difference; BLS added
  Nov 2026 = 337.196). Stored in FRED's own CSV format; BLS's "-" (Oct 2025, no release)
  stays FRED's blank.
- The build stops only if both fail AND the CPI file lacks a month the model would already
  be reading on the newest bar (newest month + 1 month + 45 days <= newest bar).
- **The other five** (UNRATE, PAYEMS, T10Y2Y, DFF, BAMLH0A0HYM2) feed indicators V19 never
  reads. If one cannot be fetched and none is cached, an empty placeholder (header only) is
  written so `build_macro_indicators` runs. Checked: with all five as placeholders V19 gives
  the audited book and curve exactly. They are not committed (BAMLH0A0HYM2 is ICE BofA data).

### What differs from Antigravity's files, and why

- `validate_v4_frontier.py`, `macro_indicators_study.py`: nine module-level imports of
  research helpers that exist only in Antigravity's private scratch folder were removed
  (CI could not import the files). V19 uses `compute_v4_mtype_custom`,
  `load_fred_series` and `build_macro_indicators`, which call none of them.
- `update_live_cache.py`: the line-1 `pathlib` NameError fixed; fail-closed checks, the
  re-based-ticker re-download and the FRED/BLS handling added. `ccy_of` and
  `rebuild_aligned_panel` are unchanged (AST-identical to Antigravity's).
- `cold_build_cache.py`: four names Yahoo no longer serves (AES, KVUE, TECH delisted; CT=F
  empty) are listed as `KNOWN_DEAD` and do not use up the 1% missing allowance.
- Engine files (`v14`-`v19`, `test_components`, `engine/`): unchanged apart from the path
  lines `v19_paths` replaced on 14 Dec.

**Proof the model is unchanged** (15 Dec 2026): on a copy of Antigravity's own cache
(price_cache.pkl / aligned_panel.pkl of 13 Dec + its FRED CSVs) with the frozen ETF files,
the old code (with Antigravity's scratch helpers on the path) and the new code (without
them) give the same daily equity series byte for byte, the same 579 closed trades, the same
book as the committed audited one (NAV HK$3,529,807.55, same 7 stocks, TBF 4,655 / USDU
4,980), and `audit_parity.py` reports a gap of exactly zero.

### Why `engine/` is duplicated here

The repo already has `engine/config.py`, `engine/indicators.py`, `engine/model_d3e1.py`
and `engine/universe.py`. Antigravity's `config`, `model_d3e1` and `universe` are
byte-identical to ours, but **their `indicators.py` differs** (RSI of a pure up-streak is
100 there, 50 in ours). The copies live under `v19_runtime/engine/` so the vendored code
imports its own and can never shadow the repo's. Do not flatten this.

## Running it

```bash
cd engine/v19_runtime
python -m unittest -v test_pipeline                       # offline

# against an existing cache, no downloads (reads cache/real_etfs if complete, else the frozen files)
V19_CACHE_DIR=/path/to/cache python build_target_book.py --out /tmp/book.json --curve-out /tmp/curve.json

# from nothing, as CI does on a cache miss
V19_CACHE_DIR=/path/to/cache python cold_build_cache.py
V19_CACHE_DIR=/path/to/cache python build_target_book.py --refresh --parity
```

Without `--out`/`--curve-out` the build writes into `data/` of this repo.
The cache defaults to `./cache` (~400 MB, never committed).

## The outputs

`data/v19_target_book.json` — `advisory_only: true` (no order comes from CI), the holdings at the close, weights, stops, cash by
currency (`cash_by_ccy` is **settled** cash only; `cash_hkd_equiv` also counts unsettled
sale proceeds), the engine's guard values, the number of closed trades, `inputs` (cache
provenance, tonight's refresh coverage, the last date of each ETF/FX file) and
`audit_parity` (this cache vs the audited run: end NAV, trades, open tickers, gap, and the
"ok"/"drift" label with `drift_reasons`). The
guard `max_non_cash_etf_realized_wt` (the highest single-ETF weight over the whole path)
must stay <= 0.40, as on main: the audit pack's 0.35 was asserted on the audited path only
(0.330), and a different valid path (cold build: 0.333) can drift further above the 30%
target between rebalances.

`data/v19_curve.json` — one `[date, HKD]` point per day the simulator values the account,
from the first bar (2015-05-04) at HK$200,000. The whole backtest is re-run every night,
so past points can move a little when Yahoo re-adjusts history.

**A CI rebuild does not reproduce the audited 28.06% / 579 trades.** Antigravity's cache
was downloaded on 13 Jul 2026 and then spliced nightly, so most of its history sits on
older dividend adjustments; a fresh download is fully adjusted, and three names that have
since been delisted (AES, KVUE, TECH) cannot be downloaded at all. The model is the same,
the prices differ slightly, and over 11 path-dependent years that moves the end NAV and
the trade list. `audit_parity` in the book shows by how much, every night.

Measured on 15 Dec 2026 (V19 to 2026-12-11, audited ETF files): fresh cold build
HK$2,589,798 / 591 trades / CAGR 24.7% vs audited HK$3,529,808 / 579 / 28.1%. On
Antigravity's own cache, dropping only the three delisted names (+CT=F) gives HK$3,673,819
/ 592; replacing only five tickers' history with Yahoo's re-based one (ES, FIS, META, REG,
WRB, one night's dividends) gives HK$4,375,020 / 584. Rebuilding the panel from
Antigravity's own prices, or appending new bars after 11 Dec, gives exactly the audited
figures - so the code and the date cut are exact, and the spread is the model's own
sensitivity to tiny price differences (the audit pack's ±HK$100 jitter study shows the same
spread: end NAV HK$2.10M-6.23M, CAGR 22.5-34.5%). **Expect the book and the past of the
curve to move from night to night whenever Yahoo re-adjusts a ticker.**

## Next open (step 2): `target_after_next_open`, `next_open`, `decided_on_close`

V19 decides at a close and trades at the next open: every trade in `v19_live_engine.py`
happens in steps 1-5 of a bar, at its OPEN (queued stop and max-hold exits, break-even and
pyramids, shield trims, re-expansions, queued buys, the ETF sleeve rebalance); step 6 at the
close only marks prices and queues - and on the very last bar it does not even queue entries
(`if i + 1 < T`). So `stocks`/`etfs` (the state at the close) still list a stock whose stop
was hit at that close and lack a name V19 decided to buy there.

`next_open.project()` therefore runs the **unchanged engine** on copies of tonight's inputs
with one more session appended and reads its holdings after that session's open:

- the added session opens and closes at each instrument's last close, FX unchanged, and
  every listing that traded in the last 5 sessions trades in it;
- the macro/regime flags are rebuilt by the engine's own functions on the extended calendar
  (each is shifted one bar by its builder, so the next session's value is fully known at
  the close), from price series cut at tonight's close (no later bar can leak in);
- it then checks the extended run IS tonight's run: every flag and every panel row up to the
  close equal tonight's, and the equity curve equal on every bar up to the close. Otherwise
  `ProjectionError` and nothing is written.

Book fields (additive; schema stays `v19_target_book/1`):

| Field | What |
|---|---|
| `decided_on_close` | the bar the decisions use (= `as_of_bar`) |
| `next_open` | `[{ticker, kind, action: SELL/TRIM/ADD/BUY, reason}]`, the trades queued for the next open, SELLs first; V19's stock entries also carry `priority` (1 = first), the engine's own score order, which the planner follows when cash is short |
| `target_after_next_open` | `[{ticker, market, kind: stock/etf, weight_pct, stop, last, ccy, shares, lot}]` after those trades; `stop` is the stop in force for the next session (break-even move applied; a new entry's is its open - 4 ATR), null for ETFs |
| `target_cash_pct` | cash after the open; weights + this = 100 |
| `next_open_projection` | `next_bar`, the sim NAV before/after the open, `history_identical: true`, the method and its assumptions |

**Proof** (15 Dec 2026, Antigravity's audited cache, frozen ETF files; scripts kept outside
the repo). 342 consecutive closes d -> d' (3 May-29 Nov 2022, 25 Dec 2025-7 Apr 2026,
26 Jun-11 Dec 2026), with 385 queued actions among them (101 SELL, 130 TRIM, 46 ADD, 108 BUY):

- fed the REAL next session, the projection equals the engine's own run one bar later on
  **342 of 342** closes - same holdings, same equity on every bar, same trade list. The
  machinery is the engine itself;
- with the production assumption (open = last close), the holdings are identical on 283;
  51 differ by open-price effects (a few ETF shares the engine sells at the real open to fund
  stock buys, or a buy cut by cash at the real open; median 0.1% of NAV, largest 0.93%);
  8 fall on a market holiday. On a holiday the engine defers exits, trims and re-expansions
  to that market's next session - which is when the bot's order fills anyway - but it DROPS
  a queued entry. That happened 4 times (NUE 30 May 2022, ON 5 Sep 2022, 7270.T 19 Sep 2022,
  GM 19 Jan 2026): the book lists the entry, the bot buys it at the next session, and the
  next book (without it) sells it unless it is signalled again. No market calendar is used
  (the owner's choice), so this stays.

## Still open before V19 could actually trade

1. **Board review**, per `CLAUDE.md` — swapping D3+E1 for V19 is a wholesale change of
   trading logic.
2. On the eve of a market holiday the engine drops entries queued for the closed market;
   the book (no calendar) still lists them, so the bot buys them and the next book sells
   them unless re-signalled (4 times in the 342 closes above). Fixing it needs a holiday
   table for the US, Tokyo and Hong Kong - an owner decision.
