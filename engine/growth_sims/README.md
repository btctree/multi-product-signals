# Growth sims: four model lines from 20 Jul

The Positions tab's "Growth vs Indices & Models" card shows the account beside four MODEL lines. Each model is a simulation. It
starts in cash with the account's own money on the account's first day on the chart, follows its own rules every day
after that, and gets a new day each night. These lines are not real money and are not traded. Nothing under `execution/`
reads them, so they change nothing the bot does.

| key | file | name on the card | engine |
| --- | --- | --- | --- |
| `v19` | `data/growth_sim_v19.json` | V19-Cap30-Live | V19's own engine (`engine/v19_runtime`, import only) on the nightly V19 job's price cache |
| `d3e1` | `data/growth_sim_d3e1.json` | D3+E1 | the D3+E1 job's frozen simulator (`engine/shadow_d3e1`, `engine/forward`, import only) on that job's cache |
| `d3e1_mf` | `data/growth_sim_d3e1_mf.json` | D3+E1 with market filter | the same, with the 100-day market filter |
| `e` | `data/growth_sim_e.json` | Model E (plain) | the same frozen simulator, plain Model E dips only (no D3 breakouts, no E1 earnings filter, no market filter) |

## The start (`config.py`, one place each)

- `START` = `2026-07-20`: the first row of `data/netliq_history.json`.
- `CAPITAL_HKD` = `208327`: the account's NetLiq on that day (that row's `nl`).
- Each model holds exactly this money in cash at the CLOSE of 20 Jul and makes its first trades after that close: from
  signals on or before that close, at the next session's prices. No trade, fee or price move of 20 Jul or before touches
  the line. The row for 20 Jul is exactly `CAPITAL_HKD`.

## Past days never change (add-only)

The owner's rule (18 Dec 2026): a past figure is never worked out again.

- The first night writes the whole run from 20 Jul.
- After that, a night only ADDS the days after the last stored day. Each new day is joined on with the run's own day
  returns: `nav_d = last.nav * run[d] / run[last.date]`.
- A stored row is never changed or removed. The nightly check refuses a file that does.
- If tonight's run has no value on the last stored day, nothing is added and `last_run.note` says why.
- `last_run.history_moved_pct` says how far tonight's run differs from the stored line on the last stored day. It is
  information only: the stored line does not move.
- A night with nothing new writes nothing.

## The file (`growth_sim/1`, JSON, UTF-8, LF, one row a line)

```json
{
 "schema": "growth_sim/1",
 "key": "v19",
 "model": "V19-Cap30-Live",
 "start_date": "2026-07-20",
 "start_capital_hkd": 208327,
 "method": "one plain sentence: engine and data",
 "created_utc": "2026-12-22T01:00:00Z",
 "rows": [
  {"date": "2026-07-20", "nav": 208327.0, "logged_utc": "2026-12-22T01:00:00Z", "run": "123"}
 ],
 "last_run": {"utc": "2026-12-22T01:00:00Z", "run": "123", "as_of_bar": "2026-07-20", "added": 1, "history_moved_pct": 0.0, "note": ""}
}
```

`growth_log.py` holds every rule (standard library only): `merge()` builds the new file from the stored one and tonight's
run, `problems()` lists every broken rule, `write()` writes atomically and refuses a bad file, `read()` reads strictly.

## Commands (from the repo root)

    python engine/growth_sims/run_v19_growth.py --out-dir OUT [--cache-dir DIR] [--from data/growth_sim_v19.json]
    python engine/growth_sims/run_d3e1_growth.py --out-dir OUT [--cache-dir DIR] [--from-dir data] [--e1 off]
    python3 -I engine/growth_sims/growth_log.py check OUT/growth_sim_v19.json --git-path data/growth_sim_v19.json
    python3 -I engine/growth_sims/growth_log.py summary data/growth_sim_v19.json data/growth_sim_d3e1.json
    python engine/test_growth_sims.py                        # offline tests (also run by execution/run_all_tests.py)

`check` exits 0 with `OK ...`, or 1 with one `PROBLEM ...` line per broken rule. `--git-path` compares with the copy at
git HEAD: every committed row must still be there, unchanged. A file whose last row is more than 6 weekdays before its run
date gives a `WARNING stale` line, never a failure.

## The nightly job (`.github/workflows/growth-sims.yml`)

- Runs after each run of the `V19 target book` and `D3+E1 shadow curve (original model)` jobs on main (GitHub reads those
  names as patterns, so the workflow writes the second with its `+` escaped: `'D3\+E1 ...'`), on a release of this
  folder or the workflow, by hand, and at 04:15 UTC Tue-Sat as a backstop.
- Two build jobs (read-only token) RESTORE the two jobs' newest caches and never save or build one. No cache yet: the line
  is skipped with a notice. The runners read the caches offline (no price download).
- A line is never brought past the close its own model job last COMMITTED (`as_of_bar` of `data/v19_target_book.json`,
  `data/d3e1_shadow_curve.json`, `data/d3e1_mf_shadow_curve.json`; `config.PUBLISHED`). That job commits only after all its
  data checks pass, but a cache can be saved on a night it refused; offline, the runner could not see the bad prices or
  exchange rates. So a refused night adds nothing here, and the next good night catches up. Each D3+E1 line waits only
  for its own curve (when their ends differ, the simulator runs once per end). A missing or unreadable file refuses that
  line alone.
- The commit job (main only, the write token, nothing installed) checks each file against the copy at git HEAD, commits
  only these three files with `[skip ci]`, and retries a push race 3 times from the newest main. A refused line fails the
  run loudly but never holds back the other lines.
- Its data commits carry GitHub's skip-ci marker on purpose, so they start no other job. A release commit must not
  contain that marker anywhere in its message, or none of its push jobs (this one, the hourly build) start.

## A caveat for the reader

The models trade today's stock list. A list chosen with hindsight flatters any backtest; over five months the effect is
small but not nil.
