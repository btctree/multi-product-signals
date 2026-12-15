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
        allowed = set(sys.stdlib_module_names) | {"numpy", "pandas", "yfinance", "requests", "psutil"} | local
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
}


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
        self.assertEqual(wf["permissions"], {"contents": "read"})
        b, c = wf["jobs"]["build"], wf["jobs"]["commit"]
        for job in (b, c):
            self.assertEqual(job["if"], "github.ref == 'refs/heads/main'")
            self.assertEqual(job["steps"][0]["with"]["ref"], "main")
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


if __name__ == "__main__":
    unittest.main()
