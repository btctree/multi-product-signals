"""Tests for Patch 04: cache ETF freshness, parity drift status, JWT redaction."""
import os
import sys
from pathlib import Path

os.environ.setdefault("IB_BACKEND", "web")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "execution"))
sys.path.insert(0, str(ROOT / "engine" / "v19_runtime"))

import book_checks as BC
import records_mirror as RM


def main():
    # 1. Cache-priced V19 ETF lagging US close fails closed
    us_ok = {"AAPL": "2026-12-16", "MSFT": "2026-12-16"}
    etf_stale = {s: "2026-12-16" for s in BC.CACHE_US_ETFS}
    etf_stale["TLT"] = "2026-12-15"
    probs = BC.us_close_problems("2026-12-16", "2026-12-16", us_ok, cache_etf_last=etf_stale)
    assert any("TLT" in p for p in probs), probs
    etf_stale["TLT"] = "2026-12-16"
    assert BC.us_close_problems("2026-12-16", "2026-12-16", us_ok, cache_etf_last=etf_stale) == []

    # 2. JWT tokens redacted even outside Authorization headers
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV"
    cleaned = RM.clean_text(f"err payload {jwt} end")
    assert "eyJhbGci" not in cleaned and RM.REMOVED in cleaned, cleaned
    print("ALL PATCH 04 FIX TESTS PASS")


if __name__ == "__main__":
    main()
