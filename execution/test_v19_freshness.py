#!/usr/bin/env python3
"""From Antigravity's patch 04 (17 Dec 2026): the cache-priced V19 ETFs must reach the
settled US close, and a bare JWT never reaches a published copy.

Run from this directory:  python test_v19_freshness.py

Was test_v19_fixes_04.py. It imported bot modules without testenv.isolate(), so
run_all_tests.py failed it as "FAIL (/root default)". Nothing touches /root, the
network or the repo's data/.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("IB_BACKEND", "web")
import testenv                                     # noqa: E402
_TMP = testenv.isolate("mps-v19-fresh-")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine" / "v19_runtime"))

import book_checks as BC                           # noqa: E402
import records_mirror as RM                        # noqa: E402
testenv.assert_isolated()


def main():
    # 1. Cache-priced V19 ETF lagging US close fails closed
    us_ok = {"AAPL": "2026-12-16", "MSFT": "2026-12-16"}
    etf_stale = {s: "2026-12-16" for s in BC.CACHE_US_ETFS}
    etf_stale["TLT"] = "2026-12-15"
    probs = BC.us_close_problems("2026-12-16", "2026-12-16", us_ok, cache_etf_last=etf_stale)
    assert any("TLT" in p for p in probs), probs
    etf_stale["TLT"] = "2026-12-16"
    assert BC.us_close_problems("2026-12-16", "2026-12-16", us_ok, cache_etf_last=etf_stale) == []

    # 1b. One absent from the dict, or None, is "missing" - never skipped
    del etf_stale["SHY"]
    etf_stale["GLD"] = None
    probs = BC.us_close_problems("2026-12-16", "2026-12-16", us_ok, cache_etf_last=etf_stale)
    assert probs == ["cache-priced V19 ETF GLD ends missing, before US close 2026-12-16",
                     "cache-priced V19 ETF SHY ends missing, before US close 2026-12-16"], probs

    # 2. JWT tokens redacted even outside Authorization headers
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV"
    cleaned = RM.clean_text(f"err payload {jwt} end")
    assert "eyJhbGci" not in cleaned and RM.REMOVED in cleaned, cleaned
    print("ALL PATCH 04 FIX TESTS PASS")


if __name__ == "__main__":
    main()
