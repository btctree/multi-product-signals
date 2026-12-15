"""Path resolution for the vendored V19 runtime.

Antigravity's modules hardcode two Windows absolute paths: ROOT (its workspace,
which supplies engine/, data_real_etfs/ and data/hk_board_lots.json) and SCRATCH
(its private Gemini folder, which holds the pickled caches). This module replaces
both so the runtime works on Linux and in CI.

ROOT is this folder, which is self-contained: engine/ here holds Antigravity's own
config/universe/indicators/model_d3e1, deliberately NOT the repo's engine/ modules —
their indicators.py differs from ours and must not shadow it.

SCRATCH (the pickle cache) is configurable, because it is 380 MB and is never
committed:  V19_CACHE_DIR=/path/to/cache   (default: <this folder>/cache)
"""
from __future__ import annotations
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRATCH = Path(os.environ.get("V19_CACHE_DIR") or (ROOT / "cache"))
SCRATCH.mkdir(parents=True, exist_ok=True)

PRICE_CACHE = SCRATCH / "price_cache.pkl"
PANEL_CACHE = SCRATCH / "aligned_panel.pkl"
FRED_DIR = SCRATCH / "fred_cache"
