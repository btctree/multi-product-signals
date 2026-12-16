#!/usr/bin/env python3
"""V19's fund cards: data/v19_funds.json, engine/v19_funds.py and the build's use of them.

Run from this directory:  python test_v19_funds.py

The owner, 16 Dec 2026: "can the position cards build?" Each fund V19-Cap30-Live can hold gets
a card that says what it is and what V19 does with it - never a D3+E1 signal. What must stay
true:
  * the committed file lists exactly V19's funds - its ETF sleeve (ALL_ETFS_V19) and its two HK
    crypto ETFs - and every fund's roles are the ones V19's own code gives it (read from the
    engine's source, not typed again here); the caps are V19's defaults, 30% and 20%;
  * every fund has a name, an issuer, a line of what it is and an https source; anything off in
    the file is "no fund cards" with a warning, never a raise;
  * the cards go to docs/funds/ - never docs/products/, which the bot reads for its exits - with
    no D3+E1 field in them; a fund with no prices still has its facts and its Search row;
  * data.json: a universe fund keeps its own Search row (name, D3+E1 action) marked "fund" and
    "universe", the other funds added with no action; universe_count stays the universe's own;
    "v19_funds" beside it; a fund already in the universe keeps its products/ card byte for byte;
  * the words match V19's code (review 2026-12-16): the stock book buys on the original model's
    breakout (D3) or dip (E) signal; the sleeve cap trims only above 32%; the fund line's cap
    names the stock book's 20% beside the sleeve's 30%;
  * the group a fund is listed under is the universe's own market group when it has one.
"""
import ast
import io
import json
import shutil
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import v19_funds as F                                  # noqa: E402

FILE = HERE.parent / "data" / "v19_funds.json"
V17 = HERE / "v19_runtime" / "v17_clean_engine.py"
V19 = HERE / "v19_runtime" / "v19_live_engine.py"
CARD_KEYS = {"sym", "name", "market", "kind", "generated_at", "prices", "sma200", "fund"}


def _consts(path):
    """Module-level constants and run_v19_live_engine's keyword defaults, from the source."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                out[node.targets[0].id] = ast.literal_eval(node.value)
            except Exception:
                out[node.targets[0].id] = node.value
        if isinstance(node, ast.FunctionDef) and node.name == "run_v19_live_engine":
            a = node.args
            for arg, d in zip(a.args[len(a.args) - len(a.defaults):], a.defaults):
                try:
                    out["default:" + arg.arg] = ast.literal_eval(d)
                except Exception:
                    pass
            for arg, d in zip(a.kwonlyargs, a.kw_defaults):
                if d is not None:
                    try:
                        out["default:" + arg.arg] = ast.literal_eval(d)
                    except Exception:
                        pass
    return out


def _all_etfs_v19(c17, c19):
    """ALL_ETFS_V19 as the engine builds it: MS + IDLE (deduplicated) + the extras it names."""
    node = c19["ALL_ETFS_V19"]
    assert not isinstance(node, (list, tuple)), "ALL_ETFS_V19 is a literal now: read it directly"
    src = ast.unparse(node)
    ms, idle = list(c17["MS_UNI_V17"]), list(c17["IDLE_UNI_V17"])
    extras = []
    for n in ast.walk(node):
        if isinstance(n, ast.List):
            for e in n.elts:
                if isinstance(e, ast.Constant):
                    extras.append(e.value)
                elif isinstance(e, ast.Name) and isinstance(c19.get(e.id), str):
                    extras.append(c19[e.id])          # CASH_ETF_V19
                else:
                    raise AssertionError("ALL_ETFS_V19 names %s: read it here" % ast.unparse(e))
    assert "MS_UNI_V19" in src and "IDLE_UNI_V19" in src, src
    return set(ms) | set(idle) | set(extras)


def t1_the_list_is_v19s():
    c17, c19 = _consts(V17), _consts(V19)
    funds = F.load_funds(FILE)
    assert len(funds) == 13, sorted(funds)
    ms, idle = set(c17["MS_UNI_V17"]), set(c17["IDLE_UNI_V17"])
    multi, crypto = set(c17["MULTI_ETFS_V17"]), set(c17["CRYPTO_HKEX_SYMS"])
    # V19's own lists copy V17's
    assert ast.unparse(c19["MS_UNI_V19"]).startswith("list(V17.MS_UNI_V17") or \
        c19["MS_UNI_V19"] == list(ms), ast.unparse(c19["MS_UNI_V19"])
    assert ast.unparse(c19["IDLE_UNI_V19"]).startswith("list(V17.IDLE_UNI_V17") or \
        c19["IDLE_UNI_V19"] == list(idle), ast.unparse(c19["IDLE_UNI_V19"])
    cash = c19["CASH_ETF_V19"]
    every = _all_etfs_v19(c17, c19)
    assert every == {"GLD", "SLV", "PDBC", "TLT", "TBF", "USDU", "QQQ", "SMH", "XLK", "BIL", "SHY"}, every
    assert set(funds) == every | crypto, set(funds) ^ (every | crypto)
    for sym, f in funds.items():
        sl = set(f["sleeves"])
        assert ("defensive" in sl) == (sym in ms), sym
        assert ("idle" in sl) == (sym in idle), sym
        assert ("stock_book" in sl) == (sym in multi or sym in crypto), sym
        assert ("cash" in sl) == (sym == cash), sym
        assert ("inflation_hedge" in sl) == (sym == "TBF"), sym
        assert ("listed_only" in sl) == (sym in every and not sl - {"listed_only"}), sym
        assert f["ccy"] == ("HKD" if sym.endswith(".HK") else "USD"), sym
    # SHY: in V19's list, no rule gives it a weight (only the sell order and the yardstick use it)
    assert funds["SHY"]["sleeves"] == ["listed_only"]
    src19 = V19.read_text(encoding="utf-8")
    assert '"TBF"' in src19 and "tbf_w = min(max_single_etf_wt, cpi_cut)" in src19
    # the caps: V19's defaults
    assert c19["default:max_single_etf_wt"] == 0.30 and c19["default:max_single_wt"] == 0.20, \
        (c19.get("default:max_single_etf_wt"), c19.get("default:max_single_wt"))
    assert (F.SLEEVE_CAP_PCT, F.STOCK_CAP_PCT) == (30, 20)
    assert c19["default:slots"] == 10 and "elif p[\"bars\"] >= 180:" in src19
    assert [funds[s]["cap_pct"] for s in ("GLD", "TBF", "USDU", "QQQ", "3042.HK", "BIL", "SHY")] == \
        [30, 30, 30, 30, 20, None, None]
    # the position card's cap: the stock book's 20% beside the sleeve's for a fund held either way
    assert [funds[s]["cap_short"] for s in ("GLD", "TBF", "USDU", "QQQ", "3042.HK", "BIL", "SHY")] == \
        ["cap 30%, 20% in the stock book", "cap 30%", "cap 30%", "cap 30%, 20% in the stock book",
         "cap 20%", None, None]
    # review 2026-12-16: the sleeve cap is a cap on buys and targets, the trim comes only above
    # 32%; a stock-book buy needs the original model's D3 or E signal and 90-day momentum >= 12%
    assert "t_val = min(t_val, tot_nav_d * max_single_etf_wt)" in src19
    assert "> max_single_etf_wt + 0.02)" in src19 and F.SLEEVE_TRIM_PCT == 32
    assert "if not (SIG_D3[i, j] or SIG_E[i, j]):" in src19 and "mom >= 0.12" in src19
    src17 = V17.read_text(encoding="utf-8")
    assert "d3_native = np.asarray(d3_series(f, mkt), dtype=bool)" in src17 and "(r_n < 25.0)" in src17
    print("t1 the 13 funds are V19's (ALL_ETFS_V19 + its two HK crypto ETFs); each fund's roles are "
          "the engine's own lists; caps 30% / 20% are its defaults OK")


def t2_facts_and_text():
    funds = F.load_funds(FILE)
    j = json.loads(FILE.read_text(encoding="utf-8"))
    assert j["schema"] == "v19_funds/1" and j["checked"] == "2026-12-16"
    for sym, f in funds.items():
        for k in ("name", "issuer", "what", "role", "cap", "role_short"):
            assert isinstance(f[k], str) and f[k].strip(), (sym, k)
        assert f["source"].startswith("https://"), sym
        # no D3+E1 vocabulary on a fund, except the stock-book sentence, which names the
        # original model's signals V19's stock book buys on (review 2026-12-16)
        role = f["role"].replace(F.ROLE["stock_book"], "")
        low = " ".join([str(f[k]) for k in ("name", "issuer", "what", "cap")] + [role]).lower()
        for w in ("rsi", "score", "gate", "d3", "e1", "0.618", "dip", "(d3)", "(e)"):
            assert w not in low.split() and ("%s " % w) not in low, (sym, w)
        if "stock_book" in f["sleeves"]:
            assert "on the original model's breakout (D3) or dip (E) signal" in f["role"], sym
            assert "90-day momentum is at least +12%" in f["role"] and "180 trading days" in f["role"], sym
        else:
            assert "breakout" not in f["role"] and "original model" not in f["role"], sym
        if "defensive" in f["sleeves"] or "idle" in f["sleeves"]:
            assert "trims it back once it is above 32%" in f["cap"] and "At most" not in f["cap"], sym
    assert "its own buy signals" not in FILE.read_text(encoding="utf-8")
    assert funds["3042.HK"]["cap"].startswith("A buy is up to 10% of V19's money")
    assert "-1x" in funds["TBF"]["what"] and "ProShares" == funds["TBF"]["issuer"]
    assert funds["TBF"]["role"].count("Inflation hedge") == 1 and "Defensive sleeve" in funds["TBF"]["role"]
    assert funds["BIL"]["cap"].startswith("No cap") and funds["BIL"]["role"].startswith("Cash fund")
    assert "no V19 rule gives it a weight" in funds["SHY"]["role"]
    assert "180 trading days" in funds["3042.HK"]["role"] and "3042" in funds["3042.HK"]["what"]
    # the repo is public: nothing private in the file
    raw = FILE.read_text(encoding="utf-8")
    import re
    assert not re.search(r"\bU\d{6,}\b", raw) and "@" not in raw and not re.search(r"\b\d+\.\d+\.\d+\.\d+\b", raw)
    print("t2 every fund: name, issuer, what it is, https source; V19 role and cap in words; "
          "no D3+E1 words; TBF called an inverse -1x daily fund; nothing private OK")


def t3_bad_files_mean_no_cards():
    d = Path(tempfile.mkdtemp(prefix="mps-funds-"))
    try:
        good = json.loads(FILE.read_text(encoding="utf-8"))

        def bad(mut):
            j = json.loads(json.dumps(good))
            mut(j)
            (d / "f.json").write_text(json.dumps(j), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                out = F.load_funds(d / "f.json")
            return out, buf.getvalue()

        cases = [lambda j: j.update(schema="v19_funds/2"),
                 lambda j: j.update(funds=[]),
                 lambda j: j["funds"]["TBF"].update(name=""),
                 lambda j: j["funds"]["TBF"].update(source="http://example.com"),
                 lambda j: j["funds"]["TBF"].update(source="javascript:alert(1)"),
                 lambda j: j["funds"]["TBF"].update(sleeves=["defensive", "rocket"]),
                 lambda j: j["funds"]["TBF"].update(sleeves=[]),
                 lambda j: j["funds"]["TBF"].update(group="US"),
                 lambda j: j["funds"]["TBF"].update(ccy="EUR"),
                 lambda j: j["funds"].update({" TBF": j["funds"]["TBF"]}),
                 lambda j: j["funds"].update(X=None)]
        for i, m in enumerate(cases):
            out, said = bad(m)
            assert out == {} and "::warning::" in said and "no V19 fund cards" in said, (i, out, said)
        (d / "f.json").write_text("{not json", encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            assert F.load_funds(d / "f.json") == {}
        assert "unreadable" in buf.getvalue()
        assert F.load_funds(d / "missing.json") == {}
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("t3 a wrong schema, a missing name, a non-https source, an unknown role or group: no fund "
          "cards and a warning, never a raise; no file: none, quietly OK")


def _frame(n, start=100.0):
    idx = pd.bdate_range("2025-01-01", periods=n)
    return pd.DataFrame({"Close": [start + 0.1 * i for i in range(n)]}, index=idx)


def t4_cards_and_rows():
    d = Path(tempfile.mkdtemp(prefix="mps-funds-"))
    try:
        funds = F.load_funds(FILE)
        asked = []

        def fetch(sym):
            asked.append(sym)
            if sym == "USDU":
                raise RuntimeError("yahoo down")
            if sym == "BIL":
                return None
            return _frame(260)

        data = {"GLD": _frame(600, 180.0), "TLT": _frame(150, 90.0)}
        from data_fetch import safe_name
        from universe import market_of
        buf = io.StringIO()
        with redirect_stdout(buf):
            rows, payload = F.build_fund_cards(funds, data, fetch, "2026-12-16 12:00 UTC",
                                               d / "funds", safe_name, market_of)
        assert set(asked) == set(funds) - {"GLD", "TLT"}, asked     # universe frames reused
        assert "USDU: no prices" in buf.getvalue()
        assert {r["sym"] for r in rows} == set(funds) == set(payload)
        for r in rows:
            assert r["fund"] is True and r["action"] == "" and r["regime"] is None, r
        by = {r["sym"]: r for r in rows}
        assert by["USDU"]["price"] is None and payload["USDU"]["chart"] is False
        assert by["BIL"]["price"] is None and by["GLD"]["price"] == round(180.0 + 59.9, 4)
        # the universe's own group for a fund it holds; the file's for the rest
        for s in ("GLD", "SLV", "QQQ", "SMH", "XLK", "TLT", "SHY"):
            assert by[s]["market"] == market_of(s), (s, by[s]["market"], market_of(s))
        assert (by["TBF"]["market"], by["USDU"]["market"], by["PDBC"]["market"], by["3042.HK"]["market"]) == \
            ("BOND", "MACRO", "ETF", "ETF")
        files = sorted(p.name for p in (d / "funds").iterdir())
        assert files == sorted("%s.json" % safe_name(s) for s in funds), files
        assert not (d / "products").exists()
        g = json.loads((d / "funds" / "GLD.json").read_text())
        assert set(g) == CARD_KEYS and g["kind"] == "v19_fund" and "card" not in g
        assert len(g["prices"]) == 500 and g["prices"][-1][0] == str(data["GLD"].index[-1].date())
        assert len(g["sma200"]) == 401 and g["fund"]["name"] == funds["GLD"]["name"]
        t = json.loads((d / "funds" / "TLT.json").read_text())
        assert len(t["prices"]) == 150 and t["sma200"] == []
        u = json.loads((d / "funds" / "USDU.json").read_text())
        assert u["prices"] == [] and u["fund"]["role"] == funds["USDU"]["role"]
        # no D3+E1 field anywhere in a fund card
        for p in (d / "funds").iterdir():
            txt = p.read_text()
            for k in ('"card"', '"action"', '"score"', '"signal"', '"stop"', '"tier"'):
                assert k not in txt, (p.name, k)
        # the Search list
        index = [{"sym": "GLD", "name": "SPDR Gold", "market": "ETF", "action": "WAIT", "regime": "up", "price": 1},
                 {"sym": "AAPL", "name": "Apple", "market": "US", "action": "BUY", "regime": "up", "price": 2}]
        merged = F.merge_index(index, rows)
        ms = {r["sym"]: r for r in merged}
        assert len(merged) == 1 + len(funds) and ms["AAPL"] == index[1]
        # a universe fund keeps its own row - its D3+E1 action for D3+E1 mode - marked a fund
        assert ms["GLD"] == dict(index[0], fund=True, universe=True), ms["GLD"]
        assert index[0] == {"sym": "GLD", "name": "SPDR Gold", "market": "ETF", "action": "WAIT",
                            "regime": "up", "price": 1}, "merge_index changed its input"
        assert "universe" not in ms["TBF"] and ms["TBF"]["action"] == "" and ms["TBF"]["fund"] is True
        assert F.merge_index(index, []) == index
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("t4 one docs/funds/<sym>.json per fund (prices + 200-day + facts, no D3+E1 field), never "
          "in products/; universe frames reused; a fund with no prices keeps its facts and row; "
          "a universe fund keeps its own Search row (its D3+E1 action) marked a fund, the rest added OK")


class Patch:
    def __init__(self, target, **kw):
        self.target, self.kw, self.old = target, kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.target, k)
            setattr(self.target, k, v)
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(self.target, k, v)


def _ohlc(n, px, seed):
    import numpy as np
    idx = pd.bdate_range(end=pd.Timestamp("2026-12-15"), periods=n)
    rng = np.random.default_rng(seed)
    close = px * np.exp(np.cumsum(rng.normal(0.0008, 0.015, n)))
    return pd.DataFrame({"Open": close * 0.999, "High": close * 1.01, "Low": close * 0.99,
                         "Close": close, "Volume": [2e6] * n}, index=idx)


def t5_the_build():
    """build_dashboard.main as CI runs it, every file it touches in a temp folder (the patches
    engine/test_data_fetch.py t7 uses): fund cards, rows and payload; a broken facts file."""
    import build_dashboard as B
    import data_fetch as DF
    import universe
    d = Path(tempfile.mkdtemp(prefix="mps-funds-build-"))
    try:
        docs, prod, data_dir = d / "docs", d / "docs" / "products", d / "data"
        data_dir.mkdir(parents=True)
        shutil.copy(FILE, data_dir / "v19_funds.json")
        frames = {"GLD": _ohlc(600, 180.0, 1), "AAPL": _ohlc(600, 150.0, 2)}
        uni = {"tickers": list(frames), "updated": "2026-12-15", "added_log": [], "removed_log": []}
        asked = []

        def fetch_one(sym, *a, **k):
            asked.append(sym)
            return _ohlc(300, 20.0, 3)

        def build():
            buf = io.StringIO()
            with redirect_stdout(buf):
                B.main()
            return json.loads((docs / "data.json").read_text(encoding="utf-8")), buf.getvalue()

        with Patch(DF, PRICE_DIR=d / "prices", fetch_one=fetch_one), \
                Patch(B, fetch_all=lambda *a, **k: dict(frames), load_universe=lambda: dict(uni),
                      DOCS=docs, PROD_DIR=prod, DATA_DIR=data_dir,
                      POS_FILE=data_dir / "positions.json", LOG_FILE=data_dir / "trade_log.json",
                      NAMES_CACHE=data_dir / "company_names.json"), \
                Patch(universe, prune_dead=lambda *a, **k: dict(uni)), \
                Patch(sys, argv=["build_dashboard.py"]):
            j, out = build()
            assert "V19 fund cards: 13 (13 with prices)" in out, out[-2000:]
            assert sorted(asked) == sorted(set(F.load_funds(FILE)) - {"GLD"}), asked
            assert set(j["v19_funds"]) == set(F.load_funds(FILE))
            rows = {r["sym"]: r for r in j["index"]}
            assert sum(1 for r in j["index"] if r.get("fund")) == 13 and len(j["index"]) == 14
            assert rows["GLD"]["fund"] is True and rows["GLD"]["universe"] is True
            assert isinstance(rows["GLD"]["action"], str) and rows["GLD"]["action"] != "", rows["GLD"]
            assert rows["AAPL"].get("fund") is None and rows["AAPL"]["action"] != ""
            assert j["universe_count"] == 2, j["universe_count"]
            assert len(list((docs / "funds").iterdir())) == 13
            # GLD keeps its products/ card; no fund card lands in products/
            assert sorted(p.name for p in prod.iterdir()) == ["AAPL.json", "GLD.json"]
            assert "card" in json.loads((prod / "GLD.json").read_text())
            assert j["v19_funds"]["TBF"]["role_short"] == "defensive sleeve + inflation hedge"
            # a broken facts file: the build goes out, without fund cards, and says why
            (data_dir / "v19_funds.json").write_text("{", encoding="utf-8")
            j2, out2 = build()
            assert j2["v19_funds"] == {} and not any(r.get("fund") for r in j2["index"])
            assert j2["universe_count"] == 2 and "no V19 fund cards" in out2
            # the universe's own GLD row, unchanged apart from the two marks
            g2 = {r["sym"]: r for r in j2["index"]}["GLD"]
            assert dict(g2, fund=True, universe=True) == rows["GLD"], (g2, rows["GLD"])
            assert [r["sym"] for r in j2["index"]] == ["GLD", "AAPL"] or \
                sorted(r["sym"] for r in j2["index"]) == ["AAPL", "GLD"]
            # the fund step itself failing: still a build
            (data_dir / "v19_funds.json").write_text(FILE.read_text(encoding="utf-8"), encoding="utf-8")
            import v19_funds as VF
            with Patch(VF, build_fund_cards=lambda *a, **k: 1 / 0):
                j3, out3 = build()
            assert j3["v19_funds"] == {} and "V19 fund cards not built (ZeroDivisionError" in out3
            assert j3["universe_count"] == 2 and len(j3["index"]) == 2
    finally:
        shutil.rmtree(d, ignore_errors=True)
    src = (HERE / "build_dashboard.py").read_text(encoding="utf-8")
    assert 'DOCS / "funds"' in src and 'PROD_DIR / "funds"' not in src
    print("t5 the build: 13 fund cards in docs/funds/, data.json v19_funds and 13 fund rows, "
          "universe_count unchanged, GLD's products/ card kept; a broken facts file or a failing "
          "fund step builds without them OK")


def t6_the_bot_never_reads_funds():
    root = HERE.parent
    for p in ("execution/ib_bot.py", "execution/ib_orders.py", "execution/v19_adapter.py",
              "execution/daily_signal.py", "execution/publish_web.py"):
        txt = (root / p).read_text(encoding="utf-8")
        assert "funds/" not in txt and "v19_funds" not in txt, p
    print("t6 the bot, its orders, the V19 adapter and the signal never read funds/ or v19_funds OK")


if __name__ == "__main__":
    t1_the_list_is_v19s()
    t2_facts_and_text()
    t3_bad_files_mean_no_cards()
    t4_cards_and_rows()
    t5_the_build()
    t6_the_bot_never_reads_funds()
    print("ALL V19 FUND CARD TESTS PASS")
