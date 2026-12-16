"""The canonical V19-Cap30-Live call, in one place, for the nightly book and the audit-parity run.

run_canonical() is the audit pack's own sequence (reproduce_verify_v19.py lines 69-81, and
the build_target_book.build() this repo shipped), argument for argument:

    real_etfs = V14.load_real_etf_and_fx(CAL); real_etfs["BIL"] = V19.load_real_bil_df()
    DATA[TBF, USDU, PDBC, HKD=X, BIL] = real_etfs[...]
    IND = build_macro_indicators()
    ctry_mt = compute_v4_mtype_custom(index, ci_thr=54.0, er_thr=0.22) per country
    v16_reg = V16.compute_v16_regimes(P, DATA, real_etfs, CAL, IND, ctry_mt)
    pan = V19.build_v19_panels(P, DATA, real_etfs, CAL)["strict"]
    r = V19.run_v19_live_engine(pan, DATA, real_etfs, CAL, IND, v16_reg, ctry_mt,
                                start_hkd=200_000, max_single_etf_wt=0.30)

Nothing in here changes how the model decides. Two things are only about WHICH data it reads:

  point_engine_at(dir)   which folder of real ETF/FX CSVs the engine modules read (the audit
                         pack does the same: `V19.REAL_ETF_DIR = PACK_DIR / "data_real_etfs"`).
  load_market(cal_end)   the price panel, optionally cut at a date. test_components already
                         cuts the panel at SPY's last bar with a date mask; a cal_end applies the
                         same mask at an earlier date and rebinds the module globals that
                         build_macro_indicators / compute_v4_mtype_custom read.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import v19_paths  # noqa: E402,F401  (ROOT / cache dir for the vendored modules)

CTRY_CI_THR = 54.0
CTRY_ER_THR = 0.22
MAX_SINGLE_ETF_WT = 0.30          # "Cap30"
FROZEN_ETF_DIR = HERE / "data_real_etfs"


def point_engine_at(etf_dir) -> Path:
    """Make every engine module that reads real ETF CSVs read them from etf_dir."""
    import v14_clean_engine as V14
    import v16_clean_engine as V16
    import v17_clean_engine as V17
    import v19_live_engine as V19

    etf_dir = Path(etf_dir).resolve()
    for mod in (V14, V16, V17, V19):
        assert hasattr(mod, "REAL_ETF_DIR"), mod.__name__
        mod.REAL_ETF_DIR = etf_dir
    v18 = sys.modules.get("v18_clean_engine")
    if v18 is not None:
        v18.REAL_ETF_DIR = etf_dir
    return etf_dir


def load_market(cal_end: str | None = None):
    """(CAL, P, DATA, COUNTRY_IDX) from the cache, optionally cut at cal_end (inclusive)."""
    import numpy as np
    import pandas as pd
    import test_components as TC
    import validate_v4_frontier as VF
    import macro_indicators_study as MI

    CAL, P = TC.CAL, TC.P
    if cal_end is not None:
        keep = CAL <= pd.Timestamp(cal_end)
        cut = {}
        for k, v in P.items():               # test_components' own END_MASK slicing
            if isinstance(v, pd.DatetimeIndex):
                cut[k] = v[keep]
            elif isinstance(v, np.ndarray) and v.ndim == 2:
                cut[k] = v[keep]
            else:
                cut[k] = v
        P, CAL = cut, cut["cal"]
        for mod in (TC, VF, MI):
            mod.CAL, mod.P = CAL, P
            if hasattr(mod, "T"):
                mod.T = len(CAL)
    # the two signal functions read these module globals; they must be the same objects
    assert VF.CAL is CAL and MI.CAL is CAL and VF.DATA is TC.DATA and MI.DATA is TC.DATA
    return CAL, P, TC.DATA, TC.COUNTRY_IDX


def run_canonical(CAL, P, DATA, COUNTRY_IDX):
    """V19-Cap30-Live from CAL[0] to CAL[-1]. Returns (r, metrics, real_etfs)."""
    full = run_canonical_full(CAL, P, DATA, COUNTRY_IDX)
    return full["r"], full["m"], full["real_etfs"]


def run_canonical_full(CAL, P, DATA, COUNTRY_IDX) -> dict:
    """run_canonical, also returning the engine's inputs (IND, ctry_mt, v16_reg, the strict
    panel) so next_open.py can run the same engine one session further on copies of them.
    The call sequence is the audit pack's, unchanged."""
    import v14_clean_engine as V14
    import v16_clean_engine as V16
    import v19_live_engine as V19
    from validate_v4_frontier import compute_v4_mtype_custom
    from macro_indicators_study import build_macro_indicators

    real_etfs = V14.load_real_etf_and_fx(CAL)
    real_etfs["BIL"] = V19.load_real_bil_df()
    for s in ("TBF", "USDU", "PDBC", "HKD=X", "BIL"):
        DATA[s] = real_etfs[s]

    IND = build_macro_indicators()
    ctry_mt = {m: compute_v4_mtype_custom(DATA[i], ci_thr=CTRY_CI_THR, er_thr=CTRY_ER_THR)
               for m, i in COUNTRY_IDX.items()}
    v16_reg = V16.compute_v16_regimes(P, DATA, real_etfs, CAL, IND, ctry_mt)
    pan = V19.build_v19_panels(P, DATA, real_etfs, CAL)["strict"]

    r = V19.run_v19_live_engine(
        pan, DATA, real_etfs, CAL, IND, v16_reg, ctry_mt,
        start_hkd=V19.START_CAPITAL_HKD_V19, max_single_etf_wt=MAX_SINGLE_ETF_WT,
    )
    m = V14.compute_v14_honest_metrics(r["eq"], DATA["SHY"]["Close"])
    return {"r": r, "m": m, "real_etfs": real_etfs, "IND": IND, "ctry_mt": ctry_mt,
            "v16_reg": v16_reg, "pan": pan}
