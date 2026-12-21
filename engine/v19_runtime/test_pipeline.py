"""Offline tests for the nightly V19 pipeline (no network, no price cache needed).

    cd engine/v19_runtime && python -m unittest -v test_pipeline

Do not run `unittest discover` here: test_components.py is not a test, it is the panel
loader and unpickles ~400 MB at import.
"""
from __future__ import annotations

import ast
import builtins
import copy
import datetime as dt
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ["V19_CACHE_DIR"] = tempfile.mkdtemp(prefix="v19test-")   # never a real cache
sys.path.insert(0, str(HERE))

import book_checks as BC  # noqa: E402

VENDORED = sorted(list(HERE.glob("*.py")) + list((HERE / "engine").glob("*.py")))


# ---------------------------------------------------------------- module-level name use
def _names_loaded(node) -> list:
    return [n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)]


def _names_stored(node) -> set:
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                out.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, ast.arg):
            out.add(n.arg)
    return out


def _free_loads(node) -> list:
    """Names read by node, minus comprehension and lambda locals."""
    local = set()
    for n in ast.walk(node):
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            for g in n.generators:
                local |= _names_stored(g.target)
        elif isinstance(n, ast.Lambda):
            local |= {a.arg for a in n.args.args}
    return [n for n in _names_loaded(node) if n not in local]


def use_before_bind(src: str) -> list:
    """Names a module reads at import time before anything binds them (e.g. using
    `pathlib` on line 1 and importing it on line 20). Function bodies are skipped - they
    run later - but decorators and default values run at definition time."""
    bound = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__", "__builtins__",
                                  "__loader__", "__package__", "__annotations__"}
    bad = []

    def visit(stmts):
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                pre = list(st.decorator_list)
                if not isinstance(st, ast.ClassDef):
                    pre += list(st.args.defaults) + [d for d in st.args.kw_defaults if d]
                else:
                    pre += list(st.bases)
                for e in pre:
                    bad.extend((st.lineno, n) for n in _names_loaded(e) if n not in bound)
                bound.add(st.name)
                continue
            if isinstance(st, (ast.If, ast.For, ast.While, ast.With, ast.Try)):
                head = [getattr(st, "test", None), getattr(st, "iter", None)]
                head += [w.context_expr for w in getattr(st, "items", [])]
                for e in head:
                    if e is not None:
                        bad.extend((st.lineno, n) for n in _free_loads(e) if n not in bound)
                if isinstance(st, ast.For):                  # loop / with targets bind first
                    bound.update(_names_stored(st.target))
                for w in getattr(st, "items", []):
                    if w.optional_vars is not None:
                        bound.update(_names_stored(w.optional_vars))
                for part in ("body", "orelse", "finalbody"):
                    visit(getattr(st, part, []))
                for h in getattr(st, "handlers", []):
                    if h.name:
                        bound.add(h.name)
                    visit(h.body)
                continue
            bad.extend((st.lineno, n) for n in _free_loads(st) if n not in bound)
            bound.update(_names_stored(st))

    visit(ast.parse(src).body)
    return bad


class VendoredFiles(unittest.TestCase):
    def test_checker_catches_the_line1_fault(self):
        broken = ("import sys as _sys; _sys.path.insert(0, str(pathlib.Path(__file__).parent))\n"
                  "import pathlib\n")
        self.assertEqual(use_before_bind(broken), [(1, "pathlib")])
        self.assertEqual(use_before_bind("import pathlib\nx = pathlib.Path('.')\n"), [])

    def test_no_name_used_before_it_is_bound(self):
        for p in VENDORED:
            with self.subTest(file=p.name):
                self.assertEqual(use_before_bind(p.read_text(encoding="utf-8")), [])

    def test_module_level_imports_resolve_without_antigravity(self):
        """Every import a vendored file runs at import time must be the stdlib, an installed
        library from requirements-v19.txt, or a file vendored here - nothing from
        Antigravity's private scratch folder (the fault that stopped CI)."""
        local = {p.stem for p in VENDORED}
        # v19_own: the live bot's own module in this repo's execution/ (prove_own_account.py
        # runs it beside the engine), not Antigravity's folder
        self.assertTrue((HERE.parent.parent / "execution" / "v19_own.py").exists())
        allowed = (set(sys.stdlib_module_names) | {"numpy", "pandas", "yfinance", "requests", "psutil"} | local
                   | {"v19_own"})
        for p in VENDORED:
            tree = ast.parse(p.read_text(encoding="utf-8"))
            stack = list(tree.body)
            while stack:
                st = stack.pop()
                if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue                     # runs only when called
                if isinstance(st, ast.If) and "__main__" in ast.unparse(st.test):
                    continue                     # runs only when the file is executed, not imported
                if isinstance(st, ast.Import):
                    mods = [a.name for a in st.names]
                elif isinstance(st, ast.ImportFrom):
                    mods = [] if st.level else [st.module or ""]
                else:
                    for part in ("body", "orelse", "finalbody", "handlers"):
                        stack.extend(getattr(st, part, []) or [])
                    if isinstance(st, ast.ExceptHandler):
                        stack.extend(st.body)
                    continue
                for m in mods:
                    with self.subTest(file=p.name, module=m):
                        self.assertIn(m.split(".")[0], allowed)


# ---------------------------------------------------------------- curve
def _curve(n=5, start="2015-05-04", gen="2026-12-15T02:10:00Z"):
    d0 = dt.date.fromisoformat(start)
    dates, vals, d = [], [], d0
    while len(dates) < n:
        if d.weekday() < 5:
            dates.append(d.isoformat())
            vals.append(200000.0 * (1 + 0.001 * len(vals)))
        d += dt.timedelta(days=1)
    return BC.make_curve(dates, vals, as_of_bar=dates[-1], generated_utc=gen,
                         stock_list="test list", start_capital_hkd=200000.0)


class Curve(unittest.TestCase):
    def test_writer_makes_a_valid_model_curve(self):
        c = _curve()
        self.assertEqual(c["schema"], "model_curve/1")
        self.assertEqual(c["model"], "V19-Cap30-Live")
        self.assertEqual(c["start_capital_hkd"], 200000)
        self.assertIsInstance(c["start_capital_hkd"], int)
        self.assertEqual(c["start_date"], "2015-05-04")
        self.assertEqual(c["series"][0], ["2015-05-04", 200000.0])
        self.assertEqual(BC.validate_curve(c), [])

    def test_dump_round_trips_one_point_per_line(self):
        import json
        c = _curve(n=7)
        txt = BC.dump_curve(c)
        self.assertEqual(json.loads(txt), c)
        self.assertIn('\n  ["2015-05-05", 200200.0],\n', txt)
        self.assertEqual(BC.validate_curve(json.loads(txt)), [])

    def test_writer_accepts_timestamps_and_rounds(self):
        c = BC.make_curve(["2015-05-04 00:00:00", "2015-05-05T00:00:00"], [200000.0, 200512.3456],
                          as_of_bar="2015-05-05", generated_utc="2026-12-15T02:10:00Z", stock_list="x")
        self.assertEqual(c["series"], [["2015-05-04", 200000.0], ["2015-05-05", 200512.35]])

    def test_rejects_bad_series(self):
        cases = {
            "not ascending": lambda c: c["series"].__setitem__(2, [c["series"][1][0], 1.0]),
            "nan": lambda c: c["series"][3].__setitem__(1, float("nan")),
            "negative": lambda c: c["series"][3].__setitem__(1, -5.0),
            "bad date": lambda c: c["series"][3].__setitem__(0, "2015-13-01"),
            "start mismatch": lambda c: c.__setitem__("start_date", "2015-05-05"),
            "too early": lambda c: (c.__setitem__("start_date", "2015-05-01"),
                                    c["series"][0].__setitem__(0, "2015-05-01")),
            "as_of mismatch": lambda c: c.__setitem__("as_of_bar", "2030-01-01"),
            "capital": lambda c: c.__setitem__("start_capital_hkd", 100000),
            "schema": lambda c: c.__setitem__("schema", "model_curve/2"),
            "stamp": lambda c: c.__setitem__("generated_utc", "yesterday"),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                c = _curve()
                mutate(c)
                self.assertNotEqual(BC.validate_curve(c), [])

    def test_curve_must_match_its_book(self):
        c = _curve()
        book = {"as_of_bar": c["as_of_bar"], "sim_nav_hkd": c["series"][-1][1], "bars": 5,
                "generated_utc": c["generated_utc"]}
        self.assertEqual(BC.validate_curve(c, book), [])
        for k, v in (("sim_nav_hkd", 1.0), ("bars", 6), ("as_of_bar", "2015-05-01"),
                     ("generated_utc", "2026-12-16T02:10:00Z")):
            with self.subTest(field=k):
                b = dict(book, **{k: v})
                self.assertNotEqual(BC.validate_curve(c, b), [])


# ---------------------------------------------------------------- book
GOOD_BOOK = {  # the audited 11-Dec book, plus the fields the pipeline now adds
    "schema": "v19_target_book/1", "advisory_only": True, "as_of_bar": "2026-12-11",
    "generated_utc": "2026-12-15T02:10:00Z", "bars": 3023, "sim_nav_hkd": 3529807.55,
    "split_pct": {"stocks": 19.27, "etfs": 57.39, "cash": 23.34},
    "stocks": [
        {"ticker": "COP", "market": "US", "shares": 173, "weight_pct": 4.93, "stop": 128.085, "last": 128.37},
        {"ticker": "BDX", "market": "US", "shares": 103, "weight_pct": 4.79, "stop": 200.264, "last": 209.73},
        {"ticker": "7832.T", "market": "JP", "shares": 400, "weight_pct": 3.89, "stop": 6854.955, "last": 7088.0},
        {"ticker": "TMO", "market": "US", "shares": 15, "weight_pct": 2.23, "stop": 640.524, "last": 671.34},
        {"ticker": "BBY", "market": "US", "shares": 93, "weight_pct": 2.01, "stop": 91.955, "last": 97.54},
        {"ticker": "PANW", "market": "US", "shares": 14, "weight_pct": 1.37, "stop": 370.889, "last": 439.82},
        {"ticker": "CRWD", "market": "US", "shares": 1, "weight_pct": 0.05, "stop": 206.264, "last": 231.4},
    ],
    "etfs": [
        {"ticker": "TBF", "shares": 4655, "px_usd": 25.46, "hkd": 928338.17, "weight_pct": 26.3},
        {"ticker": "USDU", "shares": 4980, "px_usd": 28.13, "hkd": 1097304.6, "weight_pct": 31.09},
    ],
    "cash_by_ccy": {"HKD": 0.0, "USD": 84333.68, "JPY": 19470.37},
    "cash_hkd_equiv": 823560.9,
    "guards": {"max_gross": 0.999988, "min_cash_ccy": 0.0, "max_non_cash_etf_realized_wt": 0.330451,
               "max_non_cash_etf_sym": "TBF", "tlt_tbf_overlap_days": 0},
    "inputs": {"real_etfs": {"files": {"TBF": {"last": "2026-12-11"}, "3042.HK": {"last": "2026-12-14"},
                                       "HKD_X": {"last": "2026-12-08"}}}},
    "audit_parity": {"status": "ok"},
    # step 2 (15 Dec 2026): what V19 holds after the trades it queued at this close
    "decided_on_close": "2026-12-11",
    "next_open": [],
    "target_after_next_open": [
        {"ticker": "COP", "market": "US", "kind": "stock", "weight_pct": 4.9282, "stop": 128.085, "last": 128.37, "ccy": "USD", "shares": 173, "lot": 1},
        {"ticker": "BDX", "market": "US", "kind": "stock", "weight_pct": 4.7937, "stop": 200.264, "last": 209.73, "ccy": "USD", "shares": 103, "lot": 1},
        {"ticker": "7832.T", "market": "JP", "kind": "stock", "weight_pct": 3.8943, "stop": 6854.955, "last": 7088.0, "ccy": "JPY", "shares": 400, "lot": 100},
        {"ticker": "TMO", "market": "US", "kind": "stock", "weight_pct": 2.2347, "stop": 640.524, "last": 671.34, "ccy": "USD", "shares": 15, "lot": 1},
        {"ticker": "BBY", "market": "US", "kind": "stock", "weight_pct": 2.013, "stop": 91.955, "last": 97.54, "ccy": "USD", "shares": 93, "lot": 1},
        {"ticker": "PANW", "market": "US", "kind": "stock", "weight_pct": 1.3664, "stop": 370.889, "last": 439.82, "ccy": "USD", "shares": 14, "lot": 1},
        {"ticker": "CRWD", "market": "US", "kind": "stock", "weight_pct": 0.0514, "stop": 206.264, "last": 231.4, "ccy": "USD", "shares": 1, "lot": 1},
        {"ticker": "TBF", "market": "US", "kind": "etf", "weight_pct": 26.3, "stop": None, "last": 25.46, "ccy": "USD", "shares": 4655, "lot": 1},
        {"ticker": "USDU", "market": "US", "kind": "etf", "weight_pct": 31.0868, "stop": None, "last": 28.13, "ccy": "USD", "shares": 4980, "lot": 1},
    ],
    "target_cash_pct": 23.3315,
    "next_open_projection": {"next_bar": "2026-12-14", "history_identical": True},
}


def own_facts_for(b, n=8):
    """Facts the live bot trades from (own_facts.py), the smallest usable set for book b: its
    close and bar, and a price for every stock it holds (20 Dec 2026)."""
    sys.path.insert(0, str(HERE.parent.parent / "execution"))
    import v19_own as O
    end = dt.date.fromisoformat(b["as_of_bar"])
    d = []
    while len(d) < n:
        if end.weekday() < 5:
            d.insert(0, end.isoformat())
        end -= dt.timedelta(days=1)
    ccy = {"US": "US", "JP": "JP", "HK": "HK"}
    return {"schema": O.FACTS_SCHEMA, "bar": b["bars"], "close": d[-1], "dates": d,
            "fx": {"USD": [7.78] * n, "JPY": [0.05] * n}, "mt": {m: [1] * n for m in ccy},
            "stress": False, "cpi_cut": 0.0, "w_market": 1.0,
            "funds": {s: [25.0] * n for s in O.FUNDS},
            "def_score": {s: -1.0 for s in O.DEF_FUNDS}, "def_vol": {s: 0.15 for s in O.DEF_FUNDS},
            "idle_score": {s: -1.0 for s in O.IDLE_FUNDS}, "cands": [],
            "px": {x["ticker"]: {"mk": x["market"], "lot": 100 if x["market"] != "US" else 1,
                                 "c": [x["last"]] * n, "a": [1.0] * n} for x in b["stocks"]},
            "seed": {"vt_w": 1.0, "was_defensive": False, "returns": [0.0] * 20}}


GOOD_BOOK["own_facts"] = own_facts_for(GOOD_BOOK)


class Book(unittest.TestCase):
    def test_audited_book_passes(self):
        self.assertEqual(BC.validate_book(GOOD_BOOK), [])

    def test_each_fault_is_caught(self):
        def stock_weight_up(b):      # a weight that no longer adds up with NAV and cash
            b["stocks"][0]["weight_pct"] += 2.0
            b["split_pct"]["stocks"] = round(b["split_pct"]["stocks"] + 2.0, 2)
            b["split_pct"]["cash"] = round(b["split_pct"]["cash"] - 2.0, 2)

        cases = {
            "nav identity (cash)": lambda b: b.__setitem__("cash_hkd_equiv", 700000.0),
            "nav identity (weights)": stock_weight_up,
            "split vs holdings": lambda b: b["split_pct"].__setitem__("etfs", 50.0),
            "etf weight vs hkd": lambda b: b["etfs"][0].__setitem__("hkd", 800000.0),
            "realized cap 0.40": lambda b: b["guards"].__setitem__("max_non_cash_etf_realized_wt", 0.41),
            "etf over 40% now": lambda b: (b["etfs"][1].__setitem__("weight_pct", 41.0),
                                           b["etfs"][1].__setitem__("hkd", 0.41 * 3529807.55)),
            "gross": lambda b: b["guards"].__setitem__("max_gross", 1.01),
            "negative cash": lambda b: b["cash_by_ccy"].__setitem__("USD", -5.0),
            "tlt/tbf overlap": lambda b: b["guards"].__setitem__("tlt_tbf_overlap_days", 2),
            "jp lot": lambda b: b["stocks"][2].__setitem__("shares", 450),
            "zero shares": lambda b: b["stocks"][1].__setitem__("shares", 0),
            "stale etf csv": lambda b: b["inputs"]["real_etfs"]["files"].__setitem__("TBF", {"last": "2026-12-04"}),
            "etf dates not recorded": lambda b: b.pop("inputs"),
            "parity missing": lambda b: b.pop("audit_parity"),
            "schema": lambda b: b.__setitem__("schema", "v19_target_book/2"),
            "advisory": lambda b: b.__setitem__("advisory_only", False),
            # step 2 fields
            "no target_after_next_open": lambda b: b.pop("target_after_next_open"),
            "decided_on_close": lambda b: b.__setitem__("decided_on_close", "2026-12-10"),
            "target weights + cash": lambda b: b.__setitem__("target_cash_pct", 20.0),
            "target over 1.0x": lambda b: (b["target_after_next_open"][0].__setitem__("weight_pct", 28.7597),
                                           b.__setitem__("target_cash_pct", -0.5)),
            "target stock without stop": lambda b: b["target_after_next_open"][0].__setitem__("stop", None),
            "target ETF with a stop": lambda b: b["target_after_next_open"][7].__setitem__("stop", 20.0),
            "target ETF over 40%": lambda b: (b["target_after_next_open"][8].__setitem__("weight_pct", 41.0),
                                              b.__setitem__("target_cash_pct", 23.3315 - 9.9132)),
            "target JP lot": lambda b: b["target_after_next_open"][2].__setitem__("shares", 450),
            "target market/ccy": lambda b: b["target_after_next_open"][2].__setitem__("ccy", "USD"),
            "target listed twice": lambda b: (b["target_after_next_open"].append(dict(b["target_after_next_open"][6])),
                                              b.__setitem__("target_cash_pct", 23.3315 - 0.0514)),
            "target negative weight": lambda b: b["target_after_next_open"][6].__setitem__("weight_pct", -0.05),
            "no next_open": lambda b: b.pop("next_open"),
            "next_open bad action": lambda b: b.__setitem__("next_open", [{"ticker": "COP", "action": "HOLD", "reason": "x"}]),
            "next_open SELL of a name still held after": lambda b: b.__setitem__(
                "next_open", [{"ticker": "COP", "kind": "stock", "action": "SELL", "reason": "x"}]),
            "next_open BUY of a name held at the close": lambda b: b.__setitem__(
                "next_open", [{"ticker": "BDX", "kind": "stock", "action": "BUY", "reason": "x"}]),
            "next_open TRIM that adds": lambda b: (b["target_after_next_open"][0].__setitem__("shares", 180),
                                                   b.__setitem__("next_open", [{"ticker": "COP", "kind": "stock", "action": "TRIM", "reason": "x"}])),
            "projection not identical": lambda b: b["next_open_projection"].__setitem__("history_identical", False),
            "projection next bar": lambda b: b["next_open_projection"].__setitem__("next_bar", "2026-12-11"),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                b = copy.deepcopy(GOOD_BOOK)
                mutate(b)
                self.assertNotEqual(BC.validate_book(b), [])

    def test_a_different_valid_path_may_drift_to_0_37(self):
        b = copy.deepcopy(GOOD_BOOK)
        b["guards"]["max_non_cash_etf_realized_wt"] = 0.37        # cold path peaked at 0.333
        self.assertEqual(BC.validate_book(b), [])

    def test_bil_is_not_under_the_single_etf_cap(self):
        b = copy.deepcopy(GOOD_BOOK)
        b["etfs"].append({"ticker": "BIL", "shares": 10, "px_usd": 91.5, "hkd": 0.0, "weight_pct": 0.0})
        self.assertEqual(BC.validate_book(b), [])

    def test_age(self):
        self.assertEqual(BC.validate_book(GOOD_BOOK, today=dt.date(2026, 12, 15), max_age_days=6), [])
        self.assertNotEqual(BC.validate_book(GOOD_BOOK, today=dt.date(2026, 12, 18), max_age_days=6), [])

    def test_weekdays_after(self):
        f = dt.date(2026, 12, 11)                       # a Friday
        self.assertEqual(BC.weekdays_after(f, f), 0)
        self.assertEqual(BC.weekdays_after(f, dt.date(2026, 12, 14)), 1)
        self.assertEqual(BC.weekdays_after(f, dt.date(2026, 12, 18)), 5)
        self.assertEqual(BC.weekdays_after(dt.date(2026, 12, 14), f), 0)


# ---------------------------------------------------------------- price refresh
class Refresh(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import numpy as np
        import pandas as pd
        cls.np, cls.pd = np, pd
        import update_live_cache as U
        import yahoo_fetch as Y
        cls.U, cls.Y = U, Y

    def frame(self, start, n, px=100.0):
        idx = self.pd.bdate_range(start, periods=n)
        c = px + self.np.arange(n, dtype=float)
        return self.pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e6}, index=idx)

    def test_same_basis_splices_like_antigravity(self):
        old = self.frame("2026-11-02", 30)
        fresh = self.frame("2026-11-02", 33).iloc[25:]          # 5 overlapping days + 3 new
        merged, why = self.U.splice_or_flag(old, fresh)
        self.assertIsNone(why)
        self.assertEqual(len(merged), 33)
        self.assertTrue(merged.index.is_monotonic_increasing and not merged.index.duplicated().any())
        self.assertTrue((merged.loc[fresh.index, "Close"] == fresh["Close"]).all())

    def test_dividend_rebase_is_flagged(self):
        old = self.frame("2026-11-02", 30)
        full = self.frame("2026-11-02", 33)
        full.loc[full.index[:28], ["Open", "High", "Low", "Close"]] *= 0.995   # ex-date on day 29
        merged, why = self.U.splice_or_flag(old, full.iloc[25:])
        self.assertIsNone(merged)
        self.assertIn("re-adjustment", why)

    def test_partial_newest_cached_bar_is_not_a_step(self):
        old = self.frame("2026-11-02", 30)
        old.iloc[-1, old.columns.get_loc("Close")] *= 0.97         # an Asian bar caught mid-session
        fresh = self.frame("2026-11-02", 31).iloc[25:]
        merged, why = self.U.splice_or_flag(old, fresh)
        self.assertIsNone(why)
        self.assertEqual(merged["Close"].iloc[-2], fresh["Close"].iloc[-2])

    def test_no_overlap_is_flagged(self):
        old = self.frame("2026-10-01", 10)
        fresh = self.frame("2026-12-01", 5)
        merged, why = self.U.splice_or_flag(old, fresh)
        self.assertIsNone(merged)
        self.assertIn("no overlapping day", why)

    def _fred_files(self, cpi_last):
        U = self.U
        U.FRED_DIR.mkdir(parents=True, exist_ok=True)
        for code in U.FRED_SERIES:
            last = cpi_last if code == "CPIAUCSL" else dt.date.today()
            (U.FRED_DIR / f"{code}.csv").write_text(
                f"observation_date,{code}\n2025-01-01,1.0\n{last.isoformat()},2.0\n", encoding="utf-8")

    def test_fred_rules(self):
        U = self.U
        ok = {c: "ok" for c in U.FRED_SERIES}
        stale = dict(ok, CPIAUCSL="kept cached file (timeout)")
        # refreshed tonight with a plausible newest month: fine
        self._fred_files(dt.date.today() - dt.timedelta(days=60))
        self.assertEqual(U.fred_problems(ok, dt.date.today()), [])
        # newest CPI = Oct 2026: the Nov print is read by the model from 1 Nov + 45 days = 16 Dec
        self._fred_files(dt.date(2026, 10, 1))
        self.assertEqual(U.fred_problems(stale, "2026-12-15"), [])          # not needed yet: exact
        self.assertNotEqual(U.fred_problems(stale, "2026-12-16"), [])       # needed: stop
        self.assertEqual(U.fred_problems(dict(ok, UNRATE="kept cached file (x)"), "2026-12-16"), [])  # V19 ignores it
        (U.FRED_DIR / "DFF.csv").unlink()
        self.assertNotEqual(U.fred_problems(ok, "2026-12-15"), [])           # all six must exist
        # a fresh download whose newest observation is very old is not believed
        self._fred_files(dt.date.today() - dt.timedelta(days=400))
        self.assertNotEqual(U.fred_problems(ok, dt.date.today()), [])

    def test_fred_seed_is_cpi_only_and_the_audited_vintage(self):
        seed = self.U.FRED_SEED_DIR
        self.assertEqual(sorted(x.name for x in seed.iterdir()), ["CPIAUCSL.csv"])
        self.assertTrue((seed / "CPIAUCSL.csv").read_text(encoding="utf-8").rstrip().endswith("2026-10-01,337.476"))

    def test_fred_reply_must_be_that_series_csv(self):
        U = self.U
        good = ("observation_date,CPIAUCSL\n" + "".join(f"2025-{m:02d}-01,{300 + m}.5\n" for m in range(1, 13))).encode()
        self.assertEqual(len(U.parse_fred_csv(good, "CPIAUCSL")), 12)
        for name, raw in {
            "html block page": b"<!DOCTYPE html><html><body>Access Denied, request id 1,2,3</body></html>" + b" " * 300,
            "other series": good.replace(b"CPIAUCSL", b"UNRATE"),
            "error text": b"Error,Series does not exist\n" * 20,
            "too short": b"observation_date,CPIAUCSL\n2025-01-01,1.0\n",
            "bad date": good.replace(b"2025-03-01", b"March 2025"),
            "bad value": good.replace(b"303.5", b"n/a"),
        }.items():
            with self.subTest(reply=name):
                with self.assertRaises(ValueError):
                    U.parse_fred_csv(raw, "CPIAUCSL")

    @staticmethod
    def _bls(values, series="CUSR0000SA0", status="REQUEST_SUCCEEDED"):
        import json
        data = [{"year": k[:4], "period": "M" + k[5:7], "value": v} for k, v in values.items()]
        data.append({"year": "2026", "period": "M13", "value": "999"})          # annual row is ignored
        return json.dumps({"status": status, "message": [],
                           "Results": {"series": [{"seriesID": series, "data": data}]}}).encode()

    def _cached_cpi(self):
        rows = [(f"{y}-{m:02d}-01", f"{300 + (y - 2024) * 12 + m:.3f}") for y in (2024, 2025, 2026) for m in range(1, 13)]
        rows = [r for r in rows if r[0] <= "2026-10-01"]
        return [(d, "" if d == "2025-10-01" else v) for d, v in rows]

    def test_bls_extends_fred_only_when_they_agree(self):
        U = self.U
        cached = self._cached_cpi()
        have = dict(cached)
        bls = {d: (v if v else "-") for d, v in cached if d >= "2024-01-01"}
        bls["2026-11-01"] = "337.196"
        merged = U.merge_bls_cpi(cached, self._bls(bls))
        self.assertEqual(merged[:len(cached)], cached)                # nothing already there changes
        self.assertEqual(merged[-1], ("2026-11-01", "337.196"))
        self.assertEqual(dict(merged)["2025-10-01"], "")              # BLS "-" stays a FRED blank
        bad = dict(bls, **{"2026-09-01": f"{float(have['2026-09-01']) + 0.01:.3f}"})
        for name, raw in {"values differ": self._bls(bad),
                          "wrong series": self._bls(bls, series="CUUR0000SA0"),
                          "not succeeded": self._bls(bls, status="REQUEST_NOT_PROCESSED"),
                          "html": b"<html>blocked</html>"}.items():
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    U.merge_bls_cpi(cached, raw)

    def test_fred_down_uses_bls_for_cpi_and_placeholders_for_the_rest(self):
        U = self.U
        for f in U.FRED_DIR.glob("*.csv"):
            f.unlink()
        seed = dict(U.parse_fred_csv((U.FRED_SEED_DIR / "CPIAUCSL.csv").read_bytes(), "CPIAUCSL"))
        bls = {d: (v if v else "-") for d, v in seed.items() if d >= "2024-01-01"}   # BLS's 3 years
        bls["2026-11-01"] = "337.196"
        saved = U._http_get

        def fake(url, timeout, ua="x"):
            if "fred.stlouisfed.org" in url:
                return b"<!DOCTYPE html><html>Request blocked</html>" + b" " * 300
            return self._bls(bls)
        U._http_get = fake
        try:
            st = U.update_fred_cache(retries=1, timeout=1)
        finally:
            U._http_get = saved
        self.assertTrue(st["CPIAUCSL"].startswith("ok via BLS"), st["CPIAUCSL"])
        cpi = (U.FRED_DIR / "CPIAUCSL.csv").read_text(encoding="utf-8")
        self.assertTrue(cpi.startswith("observation_date,CPIAUCSL\n"))
        self.assertTrue(cpi.rstrip().endswith("2026-11-01,337.196"))
        for code in U.FRED_SERIES[1:]:
            self.assertIn("placeholder", st[code])
            self.assertEqual((U.FRED_DIR / f"{code}.csv").read_text(encoding="utf-8"), f"observation_date,{code}\n")
        self.assertEqual(U.fred_problems(st, "2026-12-16"), [])        # Nov print present
        # both FRED and BLS down: the seed alone is exact only until the Nov print is needed
        for f in U.FRED_DIR.glob("*.csv"):
            f.unlink()
        U._http_get = lambda url, timeout, ua="x": (_ for _ in ()).throw(TimeoutError("timed out"))
        try:
            st = U.update_fred_cache(retries=1, timeout=1)
        finally:
            U._http_get = saved
        self.assertIn("BLS fallback failed", st["CPIAUCSL"])
        self.assertEqual(U.fred_problems(st, "2026-12-15"), [])
        self.assertNotEqual(U.fred_problems(st, "2026-12-16"), [])

    def test_required_symbols_are_in_the_ticker_list(self):
        import json
        tick = set(json.loads((HERE / "cache_tickers.json").read_text(encoding="utf-8"))["tickers"])
        for s_ in self.U.REQUIRED_SYMBOLS:
            self.assertIn(s_, tick)
        for fx in ("EURUSD=X", "GBPUSD=X", "USDCHF=X", "DBC"):
            self.assertIn(fx, self.U.REQUIRED_SYMBOLS)

    def test_cold_build_names_the_known_dead(self):
        import ast
        tree = ast.parse((HERE / "cold_build_cache.py").read_text(encoding="utf-8"))
        dead = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", "") == "KNOWN_DEAD"][0]
        self.assertEqual(sorted(dead), ["AES", "CT=F", "KVUE", "TECH"])

    def test_clean_follows_antigravity(self):
        df = self.frame("2025-01-01", 300)
        df.iloc[5, df.columns.get_loc("Close")] = float("nan")
        df.iloc[6, df.columns.get_loc("Close")] = 0.0
        df = self.pd.concat([df, df.iloc[[10]]])                  # a duplicate date
        out = self.Y.clean(df)
        self.assertEqual(len(out), 298)          # 300 + 1 duplicate - NaN - zero - duplicate
        self.assertTrue(out.index.is_monotonic_increasing and not out.index.duplicated().any())
        self.assertEqual(list(out.columns), ["Open", "High", "Low", "Close", "Volume"])
        self.assertIsNone(self.Y.clean(self.frame("2025-01-01", 260)))   # needs MORE than 260 rows
        self.assertIsNotNone(self.Y.clean(self.frame("2025-01-01", 261)))

    def test_batches_never_mix_calendars(self):
        tickers = [f"{i:04d}.HK" for i in range(83)] + [f"U{i}" for i in range(161)] + \
                  ["7203.T", "^VIX", "^GSPC", "BTC-USD", "ETH-USD", "USDJPY=X", "MC.PA", "ASML.AS", "SAP.DE"]
        chunks = self.Y.download_chunks(tickers)
        self.assertEqual(sorted(sum(chunks, [])), sorted(tickers))
        for ch in chunks:
            self.assertEqual(len({self.Y.calendar_group(t) for t in ch}), 1, ch[:3])
            self.assertLessEqual(len(ch), 80)
        hk = [len(c) for c in chunks if c[0].endswith(".HK")]
        self.assertEqual(sorted(hk), [41, 42])                       # even split, no tiny tail
        self.assertIn(["MC.PA", "ASML.AS"], chunks)                  # Euronext shares one calendar

    def test_start_date_matches_antigravity_cache(self):
        # data_fetch: today - int(365.25 * (10 + 1.2)) days; Antigravity fetched on 2026-07-13
        self.assertEqual(self.Y.START, (dt.date(2026, 7, 13) - dt.timedelta(days=int(365.25 * 11.2))).isoformat())


class RealEtfs(unittest.TestCase):
    def test_freshness_rule(self):
        import real_etfs as RE
        with tempfile.TemporaryDirectory() as td:
            for stem in RE.SPECS:
                Path(td, f"{stem}.csv").write_text(
                    "Date,Close,High,Low,Open,Volume\n2026-12-08,1,1,1,1,0\n", encoding="utf-8")
            # newest stock bar Fri 11 Dec: 8 Dec is 3 weekdays behind -> fine
            out = RE.check_fresh(Path(td), dt.date(2026, 12, 11))
            self.assertEqual(out["TBF"], {"last": "2026-12-08", "lag_weekdays": 3})
            # Mon 14 Dec: 4 weekdays -> refuse
            with self.assertRaises(RE.StaleOrMissing):
                RE.check_fresh(Path(td), dt.date(2026, 12, 14))
            os.remove(Path(td, "BIL.csv"))
            with self.assertRaises(RE.StaleOrMissing):
                RE.check_fresh(Path(td), dt.date(2026, 12, 11))

    def test_only_the_files_v19_reads(self):
        import real_etfs as RE
        self.assertEqual(sorted(RE.SPECS), sorted(["TBF", "USDU", "PDBC", "3042.HK", "HKD_X", "BIL", "3046.HK"]))
        engine_src = "".join((HERE / f).read_text(encoding="utf-8") for f in
                             ("v14_clean_engine.py", "v16_clean_engine.py", "v17_clean_engine.py",
                              "v18_clean_engine.py", "v19_live_engine.py", "build_target_book.py", "v19_run.py"))
        for unused in ("SH.csv", "PSQ.csv", '"PSQ"', '"SH"'):
            self.assertNotIn(unused, engine_src)

    def test_frozen_audited_copies_are_complete_and_unchanged_in_shape(self):
        import real_etfs as RE
        self.assertTrue(RE.has_all(RE.FROZEN_DIR))
        for stem, (_, _, cols) in RE.SPECS.items():
            head = (RE.FROZEN_DIR / f"{stem}.csv").read_text(encoding="utf-8").splitlines()[0]
            self.assertEqual(head, "Date," + ",".join(cols), stem)


class Pins(unittest.TestCase):
    def test_every_requirement_is_exact_and_hashed(self):
        text = (HERE / "requirements-v19.txt").read_text(encoding="utf-8")
        reqs, cur = [], None
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            if ln.startswith("--hash=sha256:"):
                self.assertIsNotNone(cur)
                self.assertRegex(ln, r"^--hash=sha256:[0-9a-f]{64}( \\)?$")
                cur[1] += 1
                continue
            cur = [ln.split(" ")[0], 0]
            reqs.append(cur)
        names = {r[0].split("==")[0].lower() for r in reqs}
        for r in reqs:
            self.assertRegex(r[0], r"^[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*$")
            self.assertGreater(r[1], 0, r[0])
        for must in ("numpy", "pandas", "yfinance", "requests", "curl_cffi", "six", "rich",
                     "pygments", "markdown-it-py", "mdurl"):
            self.assertIn(must, names)


class Workflow(unittest.TestCase):
    def test_shape(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed (it is not needed by the job)")
        wf = yaml.safe_load((HERE.parent.parent / ".github" / "workflows" / "v19-target-book.yml")
                            .read_text(encoding="utf-8"))
        on = wf.get(True) or wf.get("on")
        self.assertEqual(on["schedule"], [{"cron": "0 2 * * 2-6"}])
        # step 2: the VM's 22:40 UTC post-close request starts the build, and only that file
        # ... and a release of this job or of the model books the last close at once
        self.assertEqual(on["push"], {"branches": ["main"],
                                      "paths": ["data/post_close_build.json",
                                                ".github/workflows/v19-target-book.yml",
                                                "engine/v19_runtime/**"]})
        self.assertEqual(wf["permissions"], {"contents": "read"})
        b, c = wf["jobs"]["build"], wf["jobs"]["commit"]
        self.assertEqual(b["if"], "github.ref == 'refs/heads/main'")
        self.assertEqual(c["if"], "github.ref == 'refs/heads/main' && needs.build.outputs.gate == 'build' "
                                  "&& needs.build.outputs.wrote == 'true'")
        self.assertEqual(b["outputs"]["wrote"], "${{ steps.book.outputs.wrote }}")
        # nothing written (a booked close): no re-check of main's files, no artifact
        for s in b["steps"]:
            if s.get("name") == "Check the files" or "upload-artifact" in s.get("uses", ""):
                self.assertIn("steps.book.outputs.wrote == 'true'", s["if"])
        for job in (b, c):
            self.assertEqual(job["steps"][0]["with"]["ref"], "main")
        # the gate runs before anything is installed and every later build step obeys it
        gate_i = [i for i, s in enumerate(b["steps"]) if s.get("id") == "gate"][0]
        self.assertIn("book_checks.py --gate data/v19_target_book.json", b["steps"][gate_i]["run"])
        self.assertEqual(b["outputs"]["gate"], "${{ steps.gate.outputs.gate }}")
        for s in b["steps"][gate_i + 1:]:
            self.assertIn("steps.gate.outputs.gate == 'build'", s.get("if", ""), s.get("name") or s.get("uses"))
        self.assertNotIn("pip install", b["steps"][gate_i]["run"])
        self.assertEqual(b["permissions"], {"contents": "read"})
        self.assertIs(b["steps"][0]["with"]["persist-credentials"], False)
        self.assertEqual(c["permissions"], {"contents": "write"})
        runs = " ".join(s.get("run", "") for s in b["steps"])
        self.assertIn("--require-hashes", runs)
        self.assertIn("build_target_book.py --refresh --parity", runs)
        keys = [s["with"]["key"] for s in b["steps"] if "actions/cache" in s.get("uses", "")]
        self.assertTrue(keys and all(k.startswith("v19-cache-v2-") for k in keys))
        commit = " ".join(s.get("run", "") for s in c["steps"])
        self.assertNotIn("pip ", commit)
        self.assertNotIn("rebase", commit)
        self.assertIn("reset --hard origin/main", commit)
        self.assertIn("--log data/v19_forward_log.json", commit)
        self.assertIn("[skip ci]", commit)
        self.assertNotIn("@", commit)                                  # no email address
        # one book per close: the commit re-checks against the newest main before copying
        self.assertIn("book_checks.py --close-status data/v19_target_book.json", commit)
        self.assertLess(commit.index("--close-status"), commit.index('cp "$A/v19_target_book.json"'))
        art = [s for s in b["steps"] if "upload-artifact" in s.get("uses", "")][0]["with"]["path"]
        self.assertIn("data/v19_forward_log.json", art)


class SettledClose(unittest.TestCase):
    def test_rule(self):
        u = dt.timezone.utc
        self.assertEqual(BC.last_finished_close(dt.datetime(2026, 12, 15, 2, 0, tzinfo=u)), "2026-12-14")   # Tue 02:00
        self.assertEqual(BC.last_finished_close(dt.datetime(2026, 12, 15, 20, 6, tzinfo=u)), "2026-12-14")  # US open
        self.assertEqual(BC.last_finished_close(dt.datetime(2026, 12, 15, 22, 30, tzinfo=u)), "2026-12-15")
        self.assertEqual(BC.last_finished_close(dt.datetime(2026, 12, 14, 3, 0, tzinfo=u)), "2026-12-11")   # Mon -> Fri
        self.assertEqual(BC.last_finished_close(dt.datetime(2026, 12, 19, 12, 0, tzinfo=u)), "2026-12-18")  # Sat


# ---------------------------------------------------------------- forward log
def _fcurve(points, gen="2026-12-17T02:10:00Z"):
    return BC.make_curve([d for d, _ in points], [v for _, v in points], as_of_bar=points[-1][0],
                         generated_utc=gen, stock_list="x")


BASE = [("2015-05-04", 200000.0), ("2026-12-14", 1000.0), ("2026-12-15", 1010.0)]


class ForwardLog(unittest.TestCase):
    def test_nothing_before_the_forward_start(self):
        self.assertIsNone(BC.append_forward_log(None, _fcurve(BASE), logged_utc="t", run="1"))
        self.assertEqual(BC.validate_forward_log(None, None, _fcurve(BASE)), [])

    def test_first_row(self):
        c = _fcurve(BASE + [("2026-12-16", 1030.2)])
        log = BC.append_forward_log(None, c, logged_utc="2026-12-17T02:10:00Z", run="123")
        self.assertEqual(log["schema"], "forward_log/1")
        self.assertEqual(log["model"], "V19-Cap30-Live")
        self.assertEqual(log["forward_start"], "2026-12-16")
        self.assertEqual(log["method"], BC.LOG_METHOD)
        self.assertEqual(log["rows"], [{"date": "2026-12-16", "ret": 0.02, "nav_run": 1030.2,
                                        "history_moved_pct": 0.0, "logged_utc": "2026-12-17T02:10:00Z",
                                        "run": "123"}])
        self.assertEqual(BC.validate_forward_log(log, None, c), [])

    def test_missed_nights_are_all_appended_with_history_moved(self):
        c1 = _fcurve(BASE + [("2026-12-16", 1030.2)])
        log1 = BC.append_forward_log(None, c1, logged_utc="a", run="1")
        # three nights later: tonight's re-run moved the past up 2% and reaches 21 Dec
        c2 = _fcurve([(d, v * 1.02) for d, v in BASE + [("2026-12-16", 1030.2)]] +
                     [("2026-12-17", 1050.0), ("2026-12-18", 1039.5), ("2026-12-21", 1060.29)])
        log2 = BC.append_forward_log(log1, c2, logged_utc="b", run="2")
        self.assertEqual(log2["rows"][0], log1["rows"][0])                      # untouched
        self.assertEqual([r["date"] for r in log2["rows"]],
                         ["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"])
        r17 = log2["rows"][1]
        self.assertAlmostEqual(r17["ret"], 1050.0 / round(1030.2 * 1.02, 2) - 1, places=9)
        self.assertAlmostEqual(log2["rows"][2]["ret"], -0.01, places=9)
        self.assertAlmostEqual(log2["rows"][3]["ret"], 0.02, places=9)
        for r in log2["rows"][1:]:
            self.assertAlmostEqual(r["history_moved_pct"], 2.0, places=3)
            self.assertEqual((r["logged_utc"], r["run"]), ("b", "2"))
        self.assertEqual(BC.validate_forward_log(log2, log1, c2), [])
        # the same night run again adds nothing and keeps the file valid
        again = BC.append_forward_log(log2, c2, logged_utc="c", run="3")
        self.assertEqual(again, log2)

    def test_history_moved_is_zero_when_the_past_did_not_move(self):
        c1 = _fcurve(BASE + [("2026-12-16", 1030.2)])
        log1 = BC.append_forward_log(None, c1, logged_utc="a", run="1")
        log2 = BC.append_forward_log(log1, _fcurve(BASE + [("2026-12-16", 1030.2), ("2026-12-17", 1040.0)]),
                                     logged_utc="b", run="2")
        self.assertEqual(log2["rows"][1]["history_moved_pct"], 0.0)

    def test_refuses_an_edited_old_row(self):
        c = _fcurve(BASE + [("2026-12-16", 1030.2), ("2026-12-17", 1040.0)])
        head = BC.append_forward_log(None, _fcurve(BASE + [("2026-12-16", 1030.2)]), logged_utc="a", run="1")
        new = BC.append_forward_log(head, c, logged_utc="b", run="2")
        for name, edit in {"ret": lambda l: l["rows"][0].__setitem__("ret", 0.03),
                           "nav_run": lambda l: l["rows"][0].__setitem__("nav_run", 1.0),
                           "removed": lambda l: l["rows"].pop(0),
                           "header": lambda l: l.__setitem__("forward_start", "2026-12-15")}.items():
            with self.subTest(edit=name):
                bad = copy.deepcopy(new)
                edit(bad)
                self.assertNotEqual(BC.validate_forward_log(bad, head, c), [])
        self.assertNotEqual(BC.validate_forward_log(None, head, c), [])        # deleted

    def test_refuses_duplicate_or_unordered_dates_and_wild_returns(self):
        c = _fcurve(BASE + [("2026-12-16", 1030.2), ("2026-12-17", 1040.0)])
        log = BC.append_forward_log(None, c, logged_utc="a", run="1")
        cases = {"duplicate": lambda l: l["rows"].append(dict(l["rows"][-1])),
                 "unordered": lambda l: l["rows"].reverse(),
                 "ret +60%": lambda l: l["rows"][1].__setitem__("ret", 0.6),
                 "ret nan": lambda l: l["rows"][1].__setitem__("ret", float("nan")),
                 "before start": lambda l: l["rows"][0].__setitem__("date", "2026-12-15"),
                 "extra key": lambda l: l["rows"][0].__setitem__("note", "x")}
        for name, edit in cases.items():
            with self.subTest(case=name):
                bad = copy.deepcopy(log)
                edit(bad)
                self.assertNotEqual(BC.validate_forward_log(bad, None), [])
        with self.assertRaises(ValueError):
            BC.append_forward_log(None, _fcurve(BASE + [("2026-12-16", 2000.0)]), logged_utc="a", run="1")

    def test_a_skipped_date_is_caught(self):
        c = _fcurve(BASE + [("2026-12-16", 1030.2), ("2026-12-17", 1040.0)])
        log = BC.append_forward_log(None, _fcurve(BASE + [("2026-12-16", 1030.2)]), logged_utc="a", run="1")
        self.assertNotEqual(BC.validate_forward_log(log, log, c), [])          # curve reaches 17 Dec
        self.assertNotEqual(BC.validate_forward_log(None, None, c), [])        # no log at all

    def test_against_git_head(self):
        import json
        import shutil
        import subprocess
        if shutil.which("git") is None:
            self.skipTest("git not installed")
        with tempfile.TemporaryDirectory() as td:
            g = ["git", "-c", "user.name=t", "-c", "user.email=", "-c", "commit.gpgsign=false"]
            subprocess.run(["git", "init", "-q", td], check=True)
            Path(td, "data").mkdir()
            Path(td, "README").write_text("x", encoding="utf-8")
            subprocess.run(g + ["-C", td, "add", "README"], check=True)
            subprocess.run(g + ["-C", td, "commit", "-q", "-m", "init"], check=True)
            lp = Path(td, "data", "v19_forward_log.json")
            c1 = _fcurve(BASE + [("2026-12-16", 1030.2)])
            log1 = BC.append_forward_log(None, c1, logged_utc="a", run="1")
            lp.write_text(json.dumps(log1), encoding="utf-8")
            self.assertEqual(BC.git_head_json(lp), (True, None))              # not in HEAD = empty
            self.assertEqual(BC.check_log_file(lp, c1), [])
            subprocess.run(g + ["-C", td, "add", "data/v19_forward_log.json"], check=True)
            subprocess.run(g + ["-C", td, "commit", "-q", "-m", "log"], check=True)
            self.assertEqual(BC.git_head_json(lp), (True, log1))
            c2 = _fcurve(BASE + [("2026-12-16", 1030.2), ("2026-12-17", 1040.0)])
            log2 = BC.append_forward_log(log1, c2, logged_utc="b", run="2")
            lp.write_text(json.dumps(log2), encoding="utf-8")
            self.assertEqual(BC.check_log_file(lp, c2), [])                   # appended: fine
            edited = copy.deepcopy(log2)
            edited["rows"][0]["ret"] = 0.5
            lp.write_text(json.dumps(edited), encoding="utf-8")
            self.assertNotEqual(BC.check_log_file(lp, c2), [])                # rewritten: refused
            lp.unlink()
            self.assertNotEqual(BC.check_log_file(lp, c2), [])                # deleted: refused
        with tempfile.TemporaryDirectory() as td:                              # outside git: refuse
            self.assertNotEqual(BC.check_log_file(Path(td, "v19_forward_log.json")), [])


class OneBookPerClose(unittest.TestCase):
    def test_close_status(self):
        old = {"as_of_bar": "2026-12-14", "generated_utc": "2026-12-14T22:55:00Z",
               "target_after_next_open": []}
        self.assertEqual(BC.close_status(None, old)[0], "new")
        self.assertEqual(BC.close_status(old, {"as_of_bar": "2026-12-15"})[0], "new")
        self.assertEqual(BC.close_status(old, {"as_of_bar": "2026-12-14"})[0], "booked")
        self.assertEqual(BC.close_status(old, {"as_of_bar": "2026-12-11"})[0], "older")

    def test_old_format_book_is_replaceable_for_its_close(self):
        """M6: the old workflow's advisory book (no target_after_next_open) never locks a close."""
        u = dt.timezone.utc
        legacy = {"as_of_bar": "2026-12-15", "generated_utc": "2026-12-16T02:10:00Z"}
        self.assertEqual(BC.close_status(legacy, {"as_of_bar": "2026-12-15"})[0], "new")
        self.assertEqual(BC.close_status(legacy, {"as_of_bar": "2026-12-11"})[0], "older")
        self.assertEqual(BC.gate(legacy, dt.datetime(2026, 12, 16, 2, 30, tzinfo=u))[0], "build")
        self.assertEqual(BC.gate(dict(legacy, target_after_next_open=[]),
                                 dt.datetime(2026, 12, 16, 2, 30, tzinfo=u))[0], "skip")

    def test_gate(self):
        u = dt.timezone.utc
        book = {"as_of_bar": "2026-12-14", "target_after_next_open": []}
        # the 02:00 backup after a good 22:40 run: skip
        self.assertEqual(BC.gate(book, dt.datetime(2026, 12, 15, 2, 0, tzinfo=u))[0], "skip")
        # the 22:40 run for the next close: build
        self.assertEqual(BC.gate(book, dt.datetime(2026, 12, 15, 22, 41, tzinfo=u))[0], "build")
        # the 22:40 run failed: the 02:00 backup builds
        self.assertEqual(BC.gate({"as_of_bar": "2026-12-11", "target_after_next_open": []},
                                 dt.datetime(2026, 12, 15, 2, 0, tzinfo=u))[0], "build")
        self.assertEqual(BC.gate(None, dt.datetime(2026, 12, 15, 2, 0, tzinfo=u))[0], "build")

    def test_cli_words(self):
        import io
        import json
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td, "a.json"), Path(td, "b.json")
            a.write_text(json.dumps({"as_of_bar": "2026-12-14", "target_after_next_open": []}),
                         encoding="utf-8")
            b.write_text(json.dumps({"as_of_bar": "2026-12-14"}), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = BC.main(["--close-status", str(a), str(b)])
            self.assertEqual(rc, 0)
            self.assertTrue(out.getvalue().startswith("booked "))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                BC.main(["--close-status", str(Path(td, "none.json")), str(b)])
            self.assertTrue(out.getvalue().startswith("new "))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                BC.main(["--gate", str(a)])
            self.assertIn(out.getvalue().split(" ")[0], ("skip", "build"))


class BuildWritesOneBookPerClose(unittest.TestCase):
    """build_target_book.main() writes nothing when a book for the same close is already
    committed, and writes when the close is new (the model run itself is stubbed out)."""

    def _main(self, committed, replace=False, gh_output=None):
        import build_target_book as BTB
        c = _curve(n=3, gen=GOOD_BOOK["generated_utc"])
        book = dict(copy.deepcopy(GOOD_BOOK), as_of_bar=c["as_of_bar"], trades_closed=0)
        saved = (BTB.build, BTB._committed_book, BC.validate_book, BC.validate_curve, sys.argv)
        real_gho = os.environ.pop("GITHUB_OUTPUT", None)     # never write to a real step output
        if gh_output:
            os.environ["GITHUB_OUTPUT"] = str(gh_output)
        try:
            return self._main_in(BTB, c, book, saved, committed, replace)
        finally:
            os.environ.pop("GITHUB_OUTPUT", None)
            if real_gho is not None:
                os.environ["GITHUB_OUTPUT"] = real_gho

    def _main_in(self, BTB, c, book, saved, committed, replace):
        with tempfile.TemporaryDirectory() as td:
            out, cout = Path(td, "book.json"), Path(td, "curve.json")
            try:
                BTB.build = lambda *a, **k: (book, c)
                BTB._committed_book = lambda p: committed
                BC.validate_book = lambda *a, **k: []
                BC.validate_curve = lambda *a, **k: []
                sys.argv = ["build_target_book.py", "--out", str(out), "--curve-out", str(cout),
                            "--etf-dir", td] + (["--replace-same-close"] if replace else [])
                rc = BTB.main()
            finally:
                BTB.build, BTB._committed_book, BC.validate_book, BC.validate_curve, sys.argv = saved
            return rc, out.exists(), cout.exists(), c["as_of_bar"]

    def test_booked_close_is_not_replaced(self):
        as_of = _curve(n=3)["as_of_bar"]
        with tempfile.TemporaryDirectory() as td:
            gho = Path(td, "gh_output")
            rc, wrote_book, wrote_curve, _ = self._main({"as_of_bar": as_of, "generated_utc": "x",
                                                         "target_after_next_open": []}, gh_output=gho)
            self.assertEqual((rc, wrote_book, wrote_curve), (0, False, False))
            self.assertEqual(gho.read_text(encoding="utf-8"), "wrote=false\n")
            self._main(None, gh_output=gho)
            self.assertEqual(gho.read_text(encoding="utf-8"), "wrote=false\nwrote=true\n")
        rc, wrote_book, _, _ = self._main({"as_of_bar": "2015-05-01"})
        self.assertEqual((rc, wrote_book), (0, True))
        rc, wrote_book, _, _ = self._main(None)
        self.assertEqual((rc, wrote_book), (0, True))
        rc, wrote_book, _, _ = self._main({"as_of_bar": as_of, "target_after_next_open": []},
                                          replace=True)                    # desktop override
        self.assertEqual((rc, wrote_book), (0, True))
        rc, wrote_book, _, _ = self._main({"as_of_bar": as_of})            # old format: replaced
        self.assertEqual((rc, wrote_book), (0, True))


class NextOpen(unittest.TestCase):
    """next_open.py without the price cache: the panel extension and the book fields."""

    def test_next_weekday(self):
        import next_open as NO
        self.assertEqual(NO.next_weekday("2026-12-11"), dt.date(2026, 12, 14))     # Fri -> Mon
        self.assertEqual(NO.next_weekday("2026-12-14"), dt.date(2026, 12, 15))

    def test_phantom_row_and_extension(self):
        import numpy as np
        import pandas as pd
        import next_open as NO
        cal = pd.bdate_range("2026-12-01", periods=8)
        C = np.arange(24.0).reshape(8, 3) + 1.0
        V = np.ones((8, 3), bool)
        V[-2:, 1] = False                       # col 1: closed the last two sessions (a holiday)
        V[-6:, 2] = False                       # col 2: silent for 6 sessions (> LOOKBACK_BARS)
        pan = {"cal": cal, "Close": C, "Open": C - 0.5, "VALID": V, "ATR14": C * 0.01,
               "tickers": ["A", "B", "C"], "costs": np.zeros(3)}
        rows = NO._phantom_panel_row(pan)
        self.assertEqual(rows["VALID"].tolist(), [True, True, False])
        self.assertEqual(rows["Close"][0], C[-1, 0])            # opens at its last close
        self.assertEqual(rows["Open"][1], C[-3, 1])             # last close before the holiday
        cal2 = cal.append(pd.DatetimeIndex([pd.Timestamp("2026-12-11")]))
        ext = NO._extend_panel(pan, cal2, rows)
        self.assertIs(ext["cal"], cal2)
        self.assertEqual(ext["Close"].shape, (9, 3))
        self.assertTrue((ext["Close"][:8] == C).all())          # history untouched
        self.assertTrue((ext["ATR14"][8] == pan["ATR14"][7]).all())
        self.assertEqual(ext["tickers"], ["A", "B", "C"])
        self.assertEqual(ext["costs"].shape, (3,))
        with self.assertRaises(NO.ProjectionError):
            NO._extend_panel(dict(pan, per_day=np.zeros(8)), cal2, rows)

    def _runs(self):
        import numpy as np
        import pandas as pd
        cal = pd.bdate_range("2026-12-01", periods=3)

        def h(tk, sh, cv, st=90.0, sg="E-Dip", rs="OPEN", ep=100.0, xp=100.0, mk="US"):
            return {"tk": tk, "mk": mk, "sh": sh, "cv": cv, "st": st, "sg": sg, "rs": rs, "ep": ep, "xp": xp}
        r0 = {"eq": pd.Series([1000.0, 1000.0, 1000.0], index=cal),
              "open_holdings": [h("OUT", 2, 200.0), h("TRM", 4, 400.0), h("PYR", 1, 100.0, rs="OPEN"),
                                h("KEEP", 1, 100.0)],
              "live_etfs": {"TBF": {"sh": 10, "px_usd": 1.0, "hkd": 100.0}, "GLD": {"sh": 1, "px_usd": 1.0, "hkd": 10.0}},
              "closed_trades": []}
        r1 = {"eq": pd.Series([1000.0, 1000.0, 1000.0, 1000.0],
                              index=cal.append(pd.DatetimeIndex([pd.Timestamp("2026-12-04")]))),
              "open_holdings": [h("TRM", 2, 200.0), h("PYR", 2, 200.0, sg="E-Dip+PYR", rs="OPEN(BE)"),
                                h("KEEP", 1, 100.0), h("NEW", 1, 50.0, sg="D3-Brk", ep=50.0, xp=50.0)],
              "live_etfs": {"TBF": {"sh": 15, "px_usd": 1.0, "hkd": 150.0}, "BIL": {"sh": 1, "px_usd": 1.0, "hkd": 50.0}},
              "closed_trades": [{"tk": "OUT", "ex": "2026-12-04", "rs": "STOP"}],
              "live_cash_hkd": 250.0}
        pan = {"tickers": ["OUT", "TRM", "PYR", "KEEP", "NEW", "NEW2"],
               "ATR14": np.array([[1.0, 1, 1, 1, 2.5, 1.0]] * 3),
               "MOM90": np.array([[0.2, 0.2, 0.2, 0.2, 0.30, 0.25]] * 3),
               "MOM20": np.array([[0.0, 0.0, 0.0, 0.0, np.nan, 0.15]] * 3),
               "SIG_D3": np.array([[False, False, False, False, True, False]] * 3)}
        r1["open_holdings"].append(h("NEW2", 1, 50.0, sg="E-Dip", ep=50.0, xp=50.0))
        r1["live_cash_hkd"] = 200.0
        return {"r": r0, "pan": pan}, {"r": r1, "next_bar": "2026-12-04"}

    def test_book_fields(self):
        import next_open as NO
        base, proj = self._runs()
        f = NO.book_fields(base, proj, "2026-12-03")
        self.assertEqual(f["decided_on_close"], "2026-12-03")
        acts = {(a["ticker"], a["action"]): a["reason"] for a in f["next_open"]}
        self.assertEqual(acts[("OUT", "SELL")], "stop hit at the close")
        self.assertEqual(acts[("TRM", "TRIM")], "stock-weight shield trim")
        self.assertIn("pyramid", acts[("PYR", "ADD")])
        self.assertEqual(acts[("NEW", "BUY")], "entry signal D3-Brk")
        # V19's own entry priority, the engine's score, highest first:
        # NEW 0.30 + 0 (no MOM20) + 0.05 (D3) = 0.35 > NEW2 0.25 + 0.5 x 0.15 = 0.325
        pri = {a["ticker"]: a.get("priority") for a in f["next_open"] if a["action"] == "BUY"}
        self.assertEqual((pri["NEW"], pri["NEW2"]), (1, 2))
        self.assertIsNone(pri.get("BIL"))
        src = (HERE / "v19_live_engine.py").read_text(encoding="utf-8")
        self.assertIn("sc = mom + 0.5 * m20 + (0.05 if SIG_D3[i, j] else 0.0)", src)
        self.assertIn("m20 = MOM20[i, j] if np.isfinite(MOM20[i, j]) else 0.0", src)
        self.assertIn(("TBF", "ADD"), acts)
        self.assertIn(("GLD", "SELL"), acts)
        self.assertIn(("BIL", "BUY"), acts)
        self.assertNotIn("KEEP", {a["ticker"] for a in f["next_open"]})
        order = [a["action"] for a in f["next_open"]]
        self.assertEqual(order, sorted(order, key=["SELL", "TRIM", "ADD", "BUY"].index))
        t = {r["ticker"]: r for r in f["target_after_next_open"]}
        self.assertEqual(set(t), {"TRM", "PYR", "KEEP", "NEW", "NEW2", "TBF", "BIL"})
        self.assertAlmostEqual(sum(r["weight_pct"] for r in t.values()) + f["target_cash_pct"], 100.0, places=6)
        self.assertEqual(t["PYR"]["stop"], round(100.0 * 1.005, 4))        # break-even move at the open
        self.assertEqual(t["KEEP"]["stop"], 90.0)
        self.assertEqual(t["NEW"]["stop"], 50.0 - 4 * 2.5)                 # o_px - 4 x ATR
        self.assertIsNone(t["TBF"]["stop"])
        self.assertEqual((t["TBF"]["kind"], t["TBF"]["ccy"], t["TBF"]["market"]), ("etf", "USD", "US"))
        self.assertEqual(f["next_open_projection"]["next_bar"], "2026-12-04")
        b = copy.deepcopy(GOOD_BOOK)
        b.update(f)
        b["as_of_bar"] = "2026-12-03"
        b["stocks"] = [{"ticker": h["tk"], "shares": h["sh"]} for h in base["r"]["open_holdings"]]
        b["etfs"] = [{"ticker": k, "shares": v["sh"]} for k, v in base["r"]["live_etfs"].items()]
        self.assertEqual(BC.validate_next_open(b), [])

    def test_cash_must_close_the_identity(self):
        import next_open as NO
        base, proj = self._runs()
        proj["r"]["live_cash_hkd"] = 400.0
        with self.assertRaises(NO.ProjectionError):
            NO.book_fields(base, proj, "2026-12-03")


class CutPanel(unittest.TestCase):
    """v19_run.load_market(cal_end) must cut the panel the way test_components cuts it at
    SPY's last bar, and rebind the globals the two signal functions read."""

    def test_cut(self):
        import numpy as np
        import pandas as pd
        cal = pd.bdate_range("2026-12-01", periods=10)
        P = {"cal": cal, "Close": np.arange(30.0).reshape(10, 3), "VALID": np.ones((10, 3), bool),
             "tickers": ["A", "B", "C"], "costs": np.zeros(3)}
        data = {"SPY": pd.DataFrame({"Close": np.arange(10.0)}, index=cal)}
        fakes = {}
        for name in ("test_components", "validate_v4_frontier", "macro_indicators_study"):
            m = types.ModuleType(name)
            m.CAL, m.P, m.DATA, m.T = cal, P, data, 10
            m.COUNTRY_IDX = {"US": "^GSPC"}
            fakes[name] = m
        saved = {k: sys.modules.get(k) for k in fakes}
        sys.modules.update(fakes)
        try:
            import v19_run as R
            CAL, P2, DATA, CIDX = R.load_market(cal_end=str(cal[6].date()))
            self.assertEqual(len(CAL), 7)
            self.assertEqual(P2["Close"].shape, (7, 3))
            self.assertTrue((P2["Close"] == P["Close"][:7]).all())
            self.assertEqual(P2["tickers"], ["A", "B", "C"])
            self.assertEqual(P2["costs"].shape, (3,))
            for m in fakes.values():
                self.assertIs(m.CAL, CAL)
                self.assertEqual(m.T, 7)
            self.assertIs(DATA, data)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v



# ---------------------------------------------------------------- the last settled US close
U16_1302 = dt.datetime(2026, 12, 16, 13, 2, 55, tzinfo=dt.timezone.utc)   # the run that booked 14 Dec


class SettledUsClose(unittest.TestCase):
    """Owner, 16 Dec 2026: a refresh that does not reach the last settled US close fails the
    job (red, nothing committed). NYSE holidays never count as a missing close."""

    def test_rule_with_nyse_holidays(self):
        u = dt.timezone.utc
        cases = [
            (U16_1302, "2026-12-15"),                                          # Wed 13:02: Tue's close
            (dt.datetime(2026, 12, 15, 22, 41, tzinfo=u), "2026-12-15"),        # the 22:40 run
            (dt.datetime(2026, 12, 15, 21, 30, tzinfo=u), "2026-12-14"),        # before 22:00
            (dt.datetime(2026, 12, 19, 12, 0, tzinfo=u), "2026-12-18"),         # Saturday
            (dt.datetime(2026, 12, 25, 22, 41, tzinfo=u), "2026-12-24"),        # Christmas (Fri)
            (dt.datetime(2026, 12, 26, 2, 0, tzinfo=u), "2026-12-24"),          # the 02:00 backup after it
            (dt.datetime(2026, 12, 28, 2, 0, tzinfo=u), "2026-12-24"),          # Monday 02:00
            (dt.datetime(2026, 11, 26, 22, 41, tzinfo=u), "2026-11-25"),        # Thanksgiving
            (dt.datetime(2026, 11, 27, 22, 41, tzinfo=u), "2026-11-27"),        # its 13:00 early close
            (dt.datetime(2027, 1, 1, 22, 41, tzinfo=u), "2026-12-31"),          # New Year's Day
            (dt.datetime(2027, 1, 18, 22, 41, tzinfo=u), "2027-01-15"),         # MLK Monday -> Friday
            (dt.datetime(2027, 3, 26, 22, 41, tzinfo=u), "2027-03-25"),         # Good Friday
        ]
        for now, want in cases:
            with self.subTest(now=now):
                self.assertEqual(BC.settled_us_close(now), want)
        # the weekday rule alone would ask for the holiday's own close
        self.assertEqual(BC.last_finished_close(dt.datetime(2026, 12, 25, 22, 41, tzinfo=u)), "2026-12-25")

    def test_the_16_dec_1302_run_fails(self):
        """987/987 tickers "updated", SPY still at 14 Dec: the old checks passed it; now red."""
        req = BC.settled_us_close(U16_1302)
        us = {f"US{i:03d}": "2026-12-14" for i in range(500)}
        bad = BC.us_close_problems(req, "2026-12-14", us)
        self.assertEqual(len(bad), 2, bad)
        self.assertIn("SPY's newest bar is 2026-12-14, older than the last settled US close 2026-12-15", bad[0])
        self.assertIn("only 0 of the 500 US stocks Yahoo answered for", bad[1])
        # the same prices a day later in the calendar's eyes (a holiday) are fine
        self.assertEqual(BC.us_close_problems("2026-12-14", "2026-12-14", us), [])

    def test_share_of_us_stocks(self):
        def us(n_at, n=100, req="2026-12-15"):
            return {f"US{i:03d}": (req if i < n_at else "2026-12-14") for i in range(n)}
        self.assertEqual(BC.us_close_problems("2026-12-15", "2026-12-15", us(95)), [])
        self.assertEqual(BC.us_close_problems("2026-12-15", "2026-12-16", us(100)), [])   # later is fine
        bad = BC.us_close_problems("2026-12-15", "2026-12-15", us(94))
        self.assertEqual(len(bad), 1)
        self.assertIn("only 94 of the 100 US stocks Yahoo answered for (94.0%) have a bar for the 2026-12-15 "
                      "close", bad[0])
        self.assertTrue(BC.us_close_problems("2026-12-15", None, us(100)))                 # no SPY
        self.assertIn("no US stocks came back",                                           # none answered
                      BC.us_close_problems("2026-12-15", "2026-12-15", {})[0])
        self.assertEqual(BC.MIN_US_AT_CLOSE, 0.95)

    def test_us_priced_etf_files(self):
        rep_1302 = {"TBF": {"last": "2026-12-14"}, "USDU": {"last": "2026-12-14"},
                    "PDBC": {"last": "2026-12-14"}, "3042.HK": {"last": "2026-12-16"},
                    "HKD_X": {"last": "2026-12-16"}, "BIL": {"last": "2026-12-14"},
                    "3046.HK": {"last": "2026-12-16"}}
        bad = BC.us_etf_close_problems("2026-12-15", rep_1302)
        self.assertEqual([b.split(".csv")[0] for b in bad], ["TBF", "USDU", "PDBC", "BIL"])
        ok = {k: {"last": "2026-12-15"} for k in rep_1302}
        self.assertEqual(BC.us_etf_close_problems("2026-12-15", ok), [])
        self.assertEqual(BC.us_etf_close_problems("2026-12-24", rep_1302 | {k: {"last": "2026-12-24"}
                                                                            for k in BC.US_CLOSE_ETF_STEMS}), [])
        missing = {k: v for k, v in ok.items() if k != "BIL"}
        self.assertIn("BIL.csv ends nowhere", BC.us_etf_close_problems("2026-12-15", missing)[0])

    def test_a_retry_never_replaces_a_booked_close(self):
        """The VM's hourly retry re-pushes the request at any hour until the next 22:40: for a
        close already booked the gate skips and close_status keeps the committed book."""
        u = dt.timezone.utc
        booked = {"as_of_bar": "2026-12-15", "decided_on_close": "2026-12-15", "target_after_next_open": [],
                  "generated_utc": "2026-12-15T22:52:00Z"}
        for now in (dt.datetime(2026, 12, 15, 23, 25, tzinfo=u), dt.datetime(2026, 12, 16, 0, 25, tzinfo=u),
                    dt.datetime(2026, 12, 16, 13, 25, tzinfo=u), dt.datetime(2026, 12, 16, 21, 25, tzinfo=u)):
            self.assertEqual(BC.gate(booked, now)[0], "skip", now)
        self.assertEqual(BC.close_status(booked, dict(booked, generated_utc="2026-12-16T00:31:00Z"))[0], "booked")
        # Christmas: the 24 Dec book is current for the retry; the gate's weekday rule may still build
        # a 25 Dec book (Tokyo trades), a later close, never a replacement
        xmas = dict(booked, as_of_bar="2026-12-24", decided_on_close="2026-12-24")
        self.assertEqual(BC.close_status(xmas, dict(xmas, as_of_bar="2026-12-25"))[0], "new")
        self.assertEqual(BC.close_status(xmas, dict(xmas))[0], "booked")

    def test_book_checks_stays_stdlib(self):
        """The commit job runs book_checks.py with nothing installed; the holiday table it now
        loads must be standard library too (and Python 3.9: the VM loads the same file)."""
        root = HERE.parent / "nyse_holidays.py"
        # book_checks loads execution/v19_own.py (the live bot's facts check, 20 Dec 2026):
        # that file is held to the same rule
        own = HERE.parent.parent / "execution" / "v19_own.py"
        for path in (HERE / "book_checks.py", root, own):
            tree = ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 9))
            mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            mods |= {str(n.module).split(".")[0] for n in ast.walk(tree)
                     if isinstance(n, ast.ImportFrom) and not n.level}
            self.assertTrue(mods - {"v19_own"} <= set(sys.stdlib_module_names), (path.name, mods))


class RefreshReachesTheUsClose(unittest.TestCase):
    """update_live_cache.update_all end to end with Yahoo and FRED stubbed: the 16 Dec 13:02
    shape (every ticker "updated", nothing new) fails closed and writes nothing; prices that
    reach the close pass; a US holiday is not a missing close."""

    @classmethod
    def setUpClass(cls):
        import numpy as np
        import pandas as pd
        import update_live_cache as U
        cls.np, cls.pd, cls.U = np, pd, U

    def _frame(self, end):
        pd, np = self.pd, self.np
        idx = pd.bdate_range("2026-10-01", end)
        c = 100.0 + np.arange(len(idx), dtype=float)
        return pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e6}, index=idx)

    def _run(self, cached_to, fresh_to, now, silent=(), fresh_of=None, again_of=None, again_silent=None,
             calls=None, again_raises=False):
        """silent: names Yahoo does not answer for; fresh_of: {name: its own fresh end}. The
        batch is the first fetch_recent call; later calls (the one-ticker second try) answer
        with again_of over fresh_of, and again_silent (default: silent), or raise when
        again_raises. calls gets (tickers, batch) for every call."""
        import pickle
        U = self.U
        names = list(U.REQUIRED_SYMBOLS) + [f"ZZ{i:02d}" for i in range(40)] + ["7203.T"]
        cached = {t: self._frame(cached_to) for t in names}
        fresh_of = fresh_of or {}
        again_of = dict(fresh_of, **(again_of or {}))
        again_silent = silent if again_silent is None else again_silent
        calls = [] if calls is None else calls
        with tempfile.TemporaryDirectory() as td:
            saved = (U.CACHE_PKL, U.FAST_PKL, U.REPORT_JSON, U.Y.fetch_recent, U.rebuild_aligned_panel)
            rebuilt = []
            try:
                U.CACHE_PKL, U.FAST_PKL, U.REPORT_JSON = (Path(td, "price_cache.pkl"), Path(td, "panel.pkl"),
                                                          Path(td, "refresh_report.json"))
                with open(U.CACHE_PKL, "wb") as f:
                    pickle.dump(cached, f)
                before = U.CACHE_PKL.read_bytes()

                def fetch_recent(tickers, start, end, batch=80):       # the overlap window, as Yahoo sends it
                    first = not calls
                    calls.append((list(tickers), batch))
                    if again_raises and not first:
                        raise ConnectionError("stub: Yahoo unreachable")
                    ends, quiet = (fresh_of, silent) if first else (again_of, again_silent)
                    return {t: self._frame(ends.get(t, fresh_to)).loc[start:] for t in tickers
                            if t not in quiet}
                U.Y.fetch_recent = fetch_recent
                U.rebuild_aligned_panel = lambda data: rebuilt.append(len(data))
                rep = U.update_all(force_fred=False, now=now)
                return rep, U.CACHE_PKL.read_bytes() == before, rebuilt
            finally:
                U.CACHE_PKL, U.FAST_PKL, U.REPORT_JSON, U.Y.fetch_recent, U.rebuild_aligned_panel = saved

    def test_the_16_dec_1302_shape_fails_and_writes_nothing(self):
        calls = []
        rep, unchanged, rebuilt = self._run("2026-12-14", "2026-12-14", U16_1302, calls=calls)
        self.assertEqual((rep["updated"], rep["total"], rep["coverage_pct"]), (rep["total"], rep["total"], 100.0))
        self.assertFalse(rep["ok"])
        self.assertTrue(any("SPY's newest bar is 2026-12-14" in p for p in rep["problems"]), rep["problems"])
        self.assertTrue(any("only 0 of the 40 US stocks Yahoo answered for" in p for p in rep["problems"]),
                        rep["problems"])
        self.assertEqual(rep["us_close"], {"required": "2026-12-15", "spy_last": "2026-12-14",
                                           "us_stocks": 40, "us_at_close": 0, "us_not_answered": 0,
                                           "cache_etf_last": {s: "2026-12-14" for s in BC.CACHE_US_ETFS}})
        # SPY and the seven ETFs were asked for once more, one at a time, and are still short
        self.assertEqual(calls[1:], [(list(self.U.CLOSE_NAMES), 1)])
        self.assertEqual(rep["close_refetch"], {s: "2026-12-14" for s in self.U.CLOSE_NAMES})
        self.assertTrue(unchanged)
        self.assertEqual(rebuilt, [])

    def test_prices_that_reach_the_close_pass(self):
        calls = []
        rep, unchanged, rebuilt = self._run("2026-12-14", "2026-12-15", U16_1302, calls=calls)
        self.assertTrue(rep["ok"], rep["problems"])
        self.assertEqual(rep["us_close"]["us_at_close"], 40)
        self.assertEqual(rep["us_close"]["cache_etf_last"], {s: "2026-12-15" for s in BC.CACHE_US_ETFS})
        self.assertEqual((len(calls), rep["close_refetch"]), (1, {}))        # nothing asked for twice
        self.assertFalse(unchanged)
        self.assertEqual(len(rebuilt), 1)

    def test_an_etf_or_spy_short_in_the_batch_is_asked_for_again(self):
        """Review of patch 04: one name the batch answered for without its newest bar (or left
        out) costs the night's V19 rebalance if the 22:40 build fails on it - the hourly retry
        first runs at 00:25 UTC, after the 23:35 trading run. One request for that name alone
        comes first; when it brings the close, the build goes on."""
        for short in ("SHY", "TLT", "SPY"):
            with self.subTest(short=short):
                calls = []
                rep, unchanged, rebuilt = self._run("2026-12-14", "2026-12-15", U16_1302, calls=calls,
                                                    fresh_of={short: "2026-12-14"},
                                                    again_of={short: "2026-12-15"})
                self.assertTrue(rep["ok"], rep["problems"])
                self.assertEqual(calls[1:], [([short], 1)])
                self.assertEqual(rep["close_refetch"], {short: "2026-12-15"})
                self.assertEqual(rep["us_close"]["cache_etf_last"], {s: "2026-12-15" for s in BC.CACHE_US_ETFS})
                self.assertEqual(rep["us_close"]["spy_last"], "2026-12-15")
                self.assertFalse(unchanged)
                self.assertEqual(len(rebuilt), 1)
        # left out of the batch altogether, answered on its own: refreshed, and counted so
        rep, unchanged, _ = self._run("2026-12-14", "2026-12-15", U16_1302, silent=("SHY",), again_silent=())
        self.assertTrue(rep["ok"], rep["problems"])
        self.assertNotIn("SHY", rep["not_updated"])
        self.assertEqual(rep["close_refetch"], {"SHY": "2026-12-15"})
        self.assertFalse(unchanged)

    def test_an_etf_still_short_fails_and_names_it(self):
        calls = []
        rep, unchanged, rebuilt = self._run("2026-12-14", "2026-12-15", U16_1302, calls=calls,
                                            fresh_of={"TLT": "2026-12-14", "SHY": "2026-12-14"})
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["problems"], [
            "cache-priced V19 ETF TLT ends 2026-12-14, before US close 2026-12-15",
            "cache-priced V19 ETF SHY ends 2026-12-14, before US close 2026-12-15"])
        self.assertEqual(calls[1:], [(["TLT", "SHY"], 1)])                   # asked once, not more
        self.assertEqual(rep["close_refetch"], {"TLT": "2026-12-14", "SHY": "2026-12-14"})
        self.assertEqual(rep["us_close"]["cache_etf_last"],
                         dict({s: "2026-12-15" for s in BC.CACHE_US_ETFS}, TLT="2026-12-14", SHY="2026-12-14"))
        self.assertTrue(unchanged)
        self.assertEqual(rebuilt, [])
        # no answer for SHY on either try: the required-ticker rule and the close check both say so
        rep, unchanged, _ = self._run("2026-12-14", "2026-12-15", U16_1302, silent=("SHY",))
        self.assertFalse(rep["ok"])
        self.assertIn("required tickers not refreshed: ['SHY']", rep["problems"])
        self.assertIn("cache-priced V19 ETF SHY ends 2026-12-14, before US close 2026-12-15", rep["problems"])
        self.assertEqual(rep["close_refetch"], {"SHY": "no answer; still 2026-12-14"})
        self.assertTrue(unchanged)
        # the second try itself raising: still red, nothing written, and the report says why
        rep, unchanged, _ = self._run("2026-12-14", "2026-12-15", U16_1302, fresh_of={"SHY": "2026-12-14"},
                                      again_raises=True)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["problems"], ["cache-priced V19 ETF SHY ends 2026-12-14, before US close 2026-12-15"])
        self.assertEqual(rep["close_refetch"], {"SHY": "second try failed (ConnectionError: stub: Yahoo "
                                                       "unreachable); still 2026-12-14"})
        self.assertTrue(unchanged)

    def test_an_etf_missing_from_the_cache_is_reported_not_skipped(self):
        """The patch skipped the ETF check when none of the seven was in the cache. Now each
        absent one is 'missing' (REQUIRED_SYMBOLS fails such a refresh as well)."""
        data = {t: self._frame("2026-12-15") for t in ("SPY", "ZZ01", "ZZ02")}
        chk = self.U.us_close_check(data, "2026-12-15", answered=set(data))
        self.assertEqual(chk["cache_etf_last"], {s: None for s in BC.CACHE_US_ETFS})
        self.assertEqual(chk["problems"], [f"cache-priced V19 ETF {s} ends missing, before US close 2026-12-15"
                                           for s in BC.CACHE_US_ETFS])
        data["GLD"] = self._frame("2026-12-15")                              # one present: the rest still missing
        self.assertEqual(len(self.U.us_close_check(data, "2026-12-15", answered=set(data))["problems"]), 6)
        # and the refresh's second try never asks for a name the cache does not have
        saved = self.U.Y.fetch_recent
        try:
            self.U.Y.fetch_recent = lambda *a, **k: self.fail(f"asked Yahoo for {a[0]}")
            self.assertEqual(self.U.refetch_close_laggards(data, "2026-12-15", "2026-12-08", "2026-12-19", set()), {})
        finally:
            self.U.Y.fetch_recent = saved

    def test_the_seven_are_v19s_cache_priced_etfs(self):
        """CACHE_US_ETFS = V19's ETF universe minus the four real CSVs checked by file, and all of
        them are REQUIRED_SYMBOLS (a refresh without one fails anyway)."""
        import v19_live_engine as V19
        self.assertEqual(sorted(BC.CACHE_US_ETFS),
                         sorted(set(V19.ALL_ETFS_V19) - set(BC.US_CLOSE_ETF_STEMS)))
        self.assertTrue(set(BC.CACHE_US_ETFS) <= set(self.U.REQUIRED_SYMBOLS))
        self.assertEqual(self.U.CLOSE_NAMES, ("SPY",) + tuple(BC.CACHE_US_ETFS))

    def test_names_yahoo_does_not_answer_for_are_the_coverage_rules(self):
        """Review M1: delisted or bought-out names in the frozen list come back empty every
        night. They count against the coverage rule (95% of every ticker), not against the US
        close check, or a few of them would fail the job every night: 3 of 40 silent is 92.5%
        of the cache's US stocks but 37 of 37 answered."""
        dead = ("ZZ00", "ZZ01", "ZZ02")
        rep, unchanged, rebuilt = self._run("2026-12-14", "2026-12-15", U16_1302, silent=dead)
        self.assertTrue(rep["ok"], rep["problems"])
        self.assertEqual(rep["us_close"], {"required": "2026-12-15", "spy_last": "2026-12-15",
                                           "us_stocks": 37, "us_at_close": 37, "us_not_answered": 3,
                                           "cache_etf_last": {s: "2026-12-15" for s in BC.CACHE_US_ETFS}})
        self.assertEqual(sorted(set(rep["not_updated"]) & set(dead)), list(dead))
        self.assertFalse(unchanged)
        # ... while names that DID answer but stop short still count: 35 of 37 is 94.6%
        rep, unchanged, _ = self._run("2026-12-14", "2026-12-15", U16_1302, silent=dead,
                                      fresh_of={"ZZ03": "2026-12-14", "ZZ04": "2026-12-14"})
        self.assertFalse(rep["ok"])
        self.assertTrue(any("only 35 of the 37 US stocks Yahoo answered for (94.6%)" in p
                            for p in rep["problems"]), rep["problems"])
        self.assertTrue(unchanged)
        # ... and the coverage rule still catches many silent names (5 of 70 tickers: 92.9% < 95%)
        rep, unchanged, _ = self._run("2026-12-14", "2026-12-15", U16_1302,
                                      silent=dead + ("ZZ05", "ZZ06"))
        self.assertFalse(rep["ok"])
        self.assertTrue(any("tickers refreshed" in p for p in rep["problems"]), rep["problems"])
        self.assertFalse(any("US stocks" in p for p in rep["problems"]), rep["problems"])
        self.assertTrue(unchanged)

    def test_the_close_is_fixed_by_the_runs_clock(self):
        """Review L5: build_target_book passes the clock it started on (--now)."""
        U = self.U
        self.assertEqual(U.parse_now(["--now", "2026-12-16T21:58:00Z"]),
                         dt.datetime(2026, 12, 16, 21, 58, tzinfo=dt.timezone.utc))
        self.assertIsNone(U.parse_now([]))
        # 21:58 on 16 Dec: the 15 Dec close, although the run may end after 22:00
        rep, _, _ = self._run("2026-12-14", "2026-12-15",
                              U.parse_now(["--now", "2026-12-16T21:58:00Z"]))
        self.assertTrue(rep["ok"], rep["problems"])
        self.assertEqual(rep["us_close"]["required"], "2026-12-15")

    def test_a_us_holiday_is_not_a_missing_close(self):
        xmas = dt.datetime(2026, 12, 25, 22, 41, tzinfo=dt.timezone.utc)   # the 22:40 run on Christmas
        rep, _, _ = self._run("2026-12-23", "2026-12-24", xmas)
        self.assertTrue(rep["ok"], rep["problems"])
        self.assertEqual(rep["us_close"]["required"], "2026-12-24")
        # ... while the day after a normal session, the same prices would fail
        rep, _, _ = self._run("2026-12-23", "2026-12-24",
                              dt.datetime(2026, 12, 24, 22, 41, tzinfo=dt.timezone.utc) + dt.timedelta(days=7))
        self.assertFalse(rep["ok"])


class BuildRefusesAShortBook(unittest.TestCase):
    """build_target_book.main --refresh: the US-priced ETF files and the book itself must reach
    the last settled US close (the refresh, ETF download and model run are stubbed)."""

    def _main(self, etf_last, as_of, now=U16_1302, later=None, seen=None):
        """later: what the clock says after its first reading (a run that crosses 22:00 UTC);
        seen: a dict that gets the refresh's command line and build()'s keyword arguments."""
        import subprocess
        import build_target_book as BTB
        import real_etfs as RE
        c = _curve(n=3, gen=GOOD_BOOK["generated_utc"])
        book = dict(copy.deepcopy(GOOD_BOOK), as_of_bar=as_of, trades_closed=0)
        seen = {} if seen is None else seen
        readings = []

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                readings.append(1)
                return now if later is None or len(readings) == 1 else later
        rep = {k: {"rows": 1, "first": "2015-01-02", "last": etf_last, "max_close_drift_vs_audited_pct": 0.0}
               for k in RE.SPECS}
        saved = (BTB.build, BTB._committed_book, BC.validate_book, BC.validate_curve, sys.argv,
                 subprocess.call, RE.refresh, BTB.datetime, BTB._read_json)
        real_gho = os.environ.pop("GITHUB_OUTPUT", None)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td, "book.json")
            try:
                BTB.build = lambda *a, **k: seen.update(build_kw=k) or (book, c)
                BTB._committed_book = lambda p: None
                BC.validate_book = lambda *a, **k: []
                BC.validate_curve = lambda *a, **k: []
                subprocess.call = lambda cmd, **k: seen.update(refresh_cmd=list(cmd)) or 0
                RE.refresh = lambda dest, pause=1.0: rep
                BTB.datetime = Clock
                BTB._read_json = lambda p: None
                sys.argv = ["build_target_book.py", "--refresh", "--out", str(out),
                            "--curve-out", str(Path(td, "curve.json")), "--log-out", str(Path(td, "log.json"))]
                import contextlib
                import io
                with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                    rc = BTB.main()
                return rc, out.exists(), err.getvalue()
            finally:
                (BTB.build, BTB._committed_book, BC.validate_book, BC.validate_curve, sys.argv,
                 subprocess.call, RE.refresh, BTB.datetime, BTB._read_json) = saved
                if real_gho is not None:
                    os.environ["GITHUB_OUTPUT"] = real_gho

    def test_etf_files_short_of_the_close(self):
        rc, wrote, err = self._main("2026-12-14", "2026-12-15")
        self.assertEqual((rc, wrote), (4, False))
        self.assertIn("TBF.csv ends 2026-12-14, before the last settled US close 2026-12-15", err)

    def test_a_book_short_of_the_close(self):
        rc, wrote, err = self._main("2026-12-15", "2026-12-14")
        self.assertEqual((rc, wrote), (6, False))
        self.assertIn("the book is for the 2026-12-14 close, before the last settled US close 2026-12-15", err)

    def test_one_clock_for_the_whole_run(self):
        """Review L5: a run that starts at 21:58 and reaches the checks after 22:00 UTC checks
        and books the close its start saw (15 Dec) - not the stocks for 15 Dec and the ETF files
        and book for 16 Dec. The refresh gets the start as --now; build() gets it as now."""
        start = dt.datetime(2026, 12, 16, 21, 58, tzinfo=dt.timezone.utc)
        later = dt.datetime(2026, 12, 16, 22, 5, tzinfo=dt.timezone.utc)
        seen = {}
        rc, wrote, err = self._main("2026-12-15", "2026-12-15", now=start, later=later, seen=seen)
        self.assertEqual((rc, wrote), (0, True), err)
        self.assertEqual(seen["refresh_cmd"][-2:], ["--now", "2026-12-16T21:58:00Z"])
        self.assertTrue(seen["refresh_cmd"][-3].endswith("update_live_cache.py"))
        self.assertEqual(seen["build_kw"].get("now"), start)
        # read at 22:05 the clock would have asked for 16 Dec: the old code failed this run (rc 4)
        self.assertEqual(BC.settled_us_close(later), "2026-12-16")

    def test_a_current_book_is_written(self):
        rc, wrote, _ = self._main("2026-12-15", "2026-12-15")
        self.assertEqual((rc, wrote), (0, True))
        # Christmas: the 24 Dec close is the one to reach
        rc, wrote, _ = self._main("2026-12-24", "2026-12-24",
                                  now=dt.datetime(2026, 12, 25, 22, 41, tzinfo=dt.timezone.utc))
        self.assertEqual((rc, wrote), (0, True))


class OwnFacts(unittest.TestCase):
    """The facts the live bot trades from (20 Dec 2026): a book without them, or with facts for
    another close or bar, or without a price for a stock it holds, is not committed."""

    def test_good(self):
        self.assertEqual(BC.validate_own_facts(GOOD_BOOK), [])

    def test_missing(self):
        b = copy.deepcopy(GOOD_BOOK)
        del b["own_facts"]
        self.assertIn("the book carries no own_facts", BC.validate_book(b))

    def test_other_close_or_bar(self):
        b = copy.deepcopy(GOOD_BOOK)
        b["own_facts"] = own_facts_for(dict(b, as_of_bar="2026-12-10"))
        self.assertTrue(any("own_facts are for 2026-12-10" in x for x in BC.validate_book(b)))
        b = copy.deepcopy(GOOD_BOOK)
        b["own_facts"]["bar"] = b["bars"] - 1
        self.assertTrue(any("own_facts plan bar" in x for x in BC.validate_book(b)))

    def test_a_shadow_stock_without_prices_does_not_stop_the_book(self):
        # the 2015 model holding a stock with no bar for 8 sessions (bought out, halted) must
        # not stop every build (review 21 Dec 2026): it is the shadow's, not the account's
        b = copy.deepcopy(GOOD_BOOK)
        del b["own_facts"]["px"]["7832.T"]
        self.assertEqual(BC.validate_book(b), [])

    def test_account_names(self):
        import json
        import own_facts as OF
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "data").mkdir()
            (Path(d) / "execution").mkdir()
            (Path(d) / "data" / "bot_state.json").write_text(json.dumps(
                {"positions": [{"symbol": "TBF"}, {"symbol": "7832.T"}, "x", {"qty": 3}]}), encoding="utf-8")
            (Path(d) / "data" / "bot_internal_state.json").write_text(json.dumps(
                {"state": {"map": {"6367": "6367.T"}, "pos": {"IBKR": {}},
                           "_v19_own": {"stk": {"NVDA": {}}, "funds": {"BIL": {}}, "intent": {"0700.HK": {}}}}}),
                encoding="utf-8")
            (Path(d) / "execution" / "adopt.json").write_text(json.dumps(
                {"adopt": [{"symbol": "MSFT"}, {"symbol": "7203"}, {"symbol": "700"}]}), encoding="utf-8")
            got = OF.account_names(d)
            self.assertEqual(got, {"TBF", "7832.T", "6367.T", "IBKR", "NVDA", "BIL", "0700.HK",
                                   "MSFT", "7203", "700"})
            self.assertEqual(OF._panel_names(["MSFT", "7203.T", "0700.HK", "AAPL"], got),
                             {"MSFT", "7203.T", "0700.HK"})
            self.assertEqual(OF.account_names(Path(d) / "nowhere"), set())

    def test_bad_facts(self):
        b = copy.deepcopy(GOOD_BOOK)
        b["own_facts"]["fx"]["USD"][-1] = 0
        self.assertIn("own_facts has no usable USD rate", BC.validate_book(b))

    def test_written_on_one_line_and_read_back(self):
        import json
        text = BC.dump_book(GOOD_BOOK)
        self.assertEqual(json.loads(text), json.loads(json.dumps(GOOD_BOOK)))
        line = [x for x in text.splitlines() if x.lstrip().startswith('"own_facts"')]
        self.assertEqual(len(line), 1)
        self.assertTrue(line[0].rstrip(",").endswith("}"))


class AuditParityLabel(unittest.TestCase):
    """audit_parity's status (Antigravity patch 04): "drift" with drift_reasons when the end NAV
    is more than 10% from the audited run or the open tickers differ. A label only: the book
    passes its checks the same either way. v19_run is replaced by a stub, so nothing runs."""

    def _parity(self, end_mult, open_tickers=None):
        import pandas as pd
        import audit_parity as AP
        A = AP.AUDITED
        fake = types.ModuleType("v19_run")
        fake.FROZEN_ETF_DIR = Path("frozen")
        fake.load_market = lambda cal_end: (pd.bdate_range(A["first_bar"], cal_end), {}, {}, {})
        fake.point_engine_at = lambda d: None
        r = {"eq": pd.Series([A["end_hkd"], A["end_hkd"] * end_mult]),
             "closed_trades": [None] * A["trades_n"],
             "open_holdings": [{"tk": t} for t in (A["open_tickers"] if open_tickers is None else open_tickers)]}
        fake.run_canonical = lambda *a: (r, {"cagr": A["cagr_pct"], "dd": A["max_dd_pct"]}, None)
        saved = sys.modules.get("v19_run")
        sys.modules["v19_run"] = fake
        try:
            return AP.run()
        finally:
            if saved is None:
                sys.modules.pop("v19_run", None)
            else:
                sys.modules["v19_run"] = saved

    def test_gap_and_tickers(self):
        res = self._parity(1.05)                                           # 5%, same open tickers
        self.assertEqual((res["status"], res["drift_reasons"], res["gap"]["end_pct"]), ("ok", [], 5.0))
        self.assertEqual(self._parity(0.9001)["status"], "ok")             # -9.99%
        res = self._parity(1.12)                                           # 12%
        self.assertEqual(res["status"], "drift")
        self.assertEqual(res["drift_reasons"], ["end NAV +12.00% from the audited run (more than 10%)"])
        res = self._parity(0.7403)                                         # tonight's size, -25.97%
        self.assertEqual(res["drift_reasons"], ["end NAV -25.97% from the audited run (more than 10%)"])
        res = self._parity(1.05, ["4661.T", "BDX", "COP"])                 # 5%, other open tickers
        self.assertEqual(res["status"], "drift")
        self.assertEqual(res["drift_reasons"], ["open tickers differ from the audited run's"])
        res = self._parity(0.7403, ["4661.T", "BDX", "COP"])               # both
        self.assertEqual((res["status"], len(res["drift_reasons"])), ("drift", 2))

    def test_the_label_never_blocks_or_changes_the_book(self):
        """Nothing reads status: the book's checks pass a drift book exactly as an ok one."""
        drift = self._parity(0.7403, ["4661.T", "BDX", "COP"])
        for par in ({"status": "ok"}, drift, {"status": "error", "rc": 1, "detail": []}):
            with self.subTest(status=par["status"]):
                self.assertEqual(BC.validate_book(dict(copy.deepcopy(GOOD_BOOK), audit_parity=par)), [])


if __name__ == "__main__":
    unittest.main()
