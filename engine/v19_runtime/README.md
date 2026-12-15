# V19 runtime (vendored from Antigravity, 2026-12-14)

Runs V19-Cap30-Live and publishes its **advisory** target book. **Nothing here trades.**
`execution/` never reads anything this produces; the live bot still runs D3+E1 and places
every order itself. Replacing the live model is a separate, board-reviewed change.

## Why it runs in CI and not on the trading VM

| | VM (`VM.Standard.E2.1.Micro`) | needed |
|---|---|---|
| RAM | 946 MB, **~491 MB free** | **1,581 MB** peak, measured |
| pandas | not installed on either interpreter | required |
| shape | "does not support resizing" | — |

Nearly all of the 1,581 MB is at *import* — unpickling the caches and building the
3023x888 panel — so it cannot be trimmed by running fewer seeds. The VM does have 4.6 GB
of swap, so V19 would start; it would then page ~1.1 GB to block storage on every run
while competing with the live bot. `.github/workflows/v19-target-book.yml` runs it on a
GitHub runner instead and commits the result.

## Layout

| Path | What |
|---|---|
| `v19_paths.py` | resolves ROOT and the cache dir; replaces 15 hardcoded Windows paths |
| `engine/` | Antigravity's `config`/`universe`/`indicators`/`model_d3e1` |
| `v19_live_engine.py` + `v1{4,5,6,7,8}_clean_engine.py` | the model and its ancestry |
| `test_components.py` | builds the 888-column panel from the pickles |
| `validate_v4_frontier.py`, `macro_indicators_study.py` | country gate, macro shields |
| `update_live_cache.py` | incremental refresh (yfinance + public FRED, **no credentials**) |
| `cold_build_cache.py` | builds both pickles from nothing — CI's first run |
| `cache_tickers.json` | the exact 990 tickers, so a cold build is deterministic |
| `build_target_book.py` | runs V19, writes `data/v19_target_book.json` |
| `data_real_etfs/`, `data/hk_board_lots.json` | real non-PTP ETF bars, official HKEX lots |

### Why `engine/` is duplicated here

The repo already has `engine/config.py`, `engine/indicators.py`, `engine/model_d3e1.py`
and `engine/universe.py`. Antigravity's `config`, `model_d3e1` and `universe` are
byte-identical to ours, but **their `indicators.py` differs** (52 lines vs our 49). The
copies live under `v19_runtime/engine/` so the vendored code imports its own and can
never shadow the repo's. Do not flatten this.

## Running it

```bash
# against an existing cache
V19_CACHE_DIR=/path/to/cache python build_target_book.py

# from nothing (what CI does on a cache miss; ~20-40 min)
python cold_build_cache.py && python build_target_book.py
```

The cache defaults to `./cache`. The two pickles total ~380 MB and are **never
committed** — CI keeps them in `actions/cache`.

## The output

`data/v19_target_book.json` — `advisory_only: true`, the model's holdings, weights,
stops, cash by currency, and the engine's own guard values (`max_gross`,
`min_cash_ccy`, `tlt_tbf_overlap_days`). The workflow asserts all of these plus a
staleness check before it commits, and the dashboard reads it so the page tracks the
model instead of freezing at the audited day one.

It is safe on the VM — the VM force-syncs `main` before every run, so the file lands
there, but the only production glob in `execution/` is `/root/alert_outbox/a-*.json`
and nothing reads this file by name.

## Still open before V19 could actually trade

1. **No order emission.** This writes a target book; nothing diffs it against live IB
   positions or places orders. That adapter is the real port, and it is live-critical.
2. **Board review**, per `CLAUDE.md` — swapping D3+E1 for V19 is a wholesale change of
   trading logic.
