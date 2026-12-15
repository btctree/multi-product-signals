# V19 runtime (vendored from Antigravity, 2026-12-14)

Runs V19-Cap30-Live every US weekday night and publishes three **advisory** files:

| File | What |
|---|---|
| `data/v19_target_book.json` | what the model would hold now (schema `v19_target_book/1`) |
| `data/v19_curve.json` | the model's daily equity from its first bar at HK$200,000 (schema `model_curve/1`), re-simulated in full each night |
| `data/v19_forward_log.json` | add-only: one frozen day-return per trading date from 2026-12-16 (schema `forward_log/1`); created by the first run that reaches that date |

**Nothing here trades.** The live bot still runs D3+E1 and places every order itself.
`execution/daily_signal.py` reads the book for the Telegram digest and
`execution/v19_adapter.py` can plan from it, but nothing places orders from it. Replacing
the live model is a separate, board-reviewed change.

## Why it runs in CI and not on the trading VM

| | VM (`VM.Standard.E2.1.Micro`) | needed |
|---|---|---|
| RAM | 946 MB, **~491 MB free** | **~2.0 GB** peak, measured (1,964-1,987 MB on 15 Dec 2026) |
| pandas | not installed on either interpreter | required |
| shape | "does not support resizing" | — |

Nearly all of it is at *import* — unpickling the caches and building the 3023x878 panel.
`.github/workflows/v19-target-book.yml` runs it on a GitHub runner instead.

## The nightly job (Tue-Sat 02:00 UTC)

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
   - The panel is cut at the **last settled close** (`book_checks.last_finished_close`, the
     forward scoreboard's rule: the day's bars count from 22:00 UTC), so a manual run during
     US hours never books an intraday bar. At 02:00 UTC this cuts nothing.
   - `audit_parity.py` (separate process) re-runs V19 to 2026-12-11 on tonight's cache with
     the frozen audited ETF files and records the gap to the audited run in the book
     (`audit_parity`). It never fails the build on the gap.
   - V19 itself runs once, exactly as the audit pack calls it (`v19_run.run_canonical`).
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

`data/v19_target_book.json` — `advisory_only: true`, the holdings, weights, stops, cash by
currency (`cash_by_ccy` is **settled** cash only; `cash_hkd_equiv` also counts unsettled
sale proceeds), the engine's guard values, the number of closed trades, `inputs` (cache
provenance, tonight's refresh coverage, the last date of each ETF/FX file) and
`audit_parity` (this cache vs the audited run: end NAV, trades, open tickers, gap). The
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

## Still open before V19 could actually trade

1. The book lags the model by one bar (entries decided at a close appear in the next
   night's book) and carries no pending exits; `execution/v19_adapter.py` re-targets
   weights rather than sizing like V19. See the step-1 review.
2. **Board review**, per `CLAUDE.md` — swapping D3+E1 for V19 is a wholesale change of
   trading logic.
