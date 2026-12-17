#!/usr/bin/env python3
"""Offline tests for the D3+E1 shadow curve (engine/shadow_d3e1/). From the repo root:

    python engine/shadow_d3e1/test_shadow_curve.py

What must stay true:
  * the file is model_curve/1 exactly: the schema's keys, ascending weekday dates, no NaN, the last point on as_of_bar;
  * it starts on the first US session on or after 2015-05-04 with HK$200,000, while the frozen settings still say HK$222,000:
    the capital is passed in, never written, and nothing frozen has moved;
  * a curve whose E1 did not run (switched off, or SEC out of reach) can never reach data/d3e1_shadow_curve.json;
  * stale or broken data stop the run and nothing is written; the prices must reach the last settled US close (NYSE holidays
    excepted, engine/nyse_holidays.py), not just a US bar up to 4 days old (16 Dec 2026);
  * a warm night (35-day overlap fetch) gives the same curve as a cold build, across a split and a dividend;
  * the SEC cache asks again only when it must, and falls back to its copy, said out loud, when SEC cannot be asked;
  * the workflow keeps its shape: schedule, pins, cache, least privilege, one file committed with [skip ci], rebase before push;
  * nothing under execution/ reads any of it but the VM's hourly post-close retry, which reads the curve's as_of_bar alone and
    which no trading module imports; no machine path, address or chat-app link in what this adds;
  * the market-filter variant: the rule is market_trend's (same indices, close < 100-day mean including the bar, bar for bar);
    no new buy in a market judged below on its decision bar, not a bar early or late; exits never gated; a skipped candidate
    leaves its slot to the next one; with every index above, the same curve; the original model's curve is the same with or
    without it; a missing, stale or not-fresh index refuses the run; its files carry their own model; its log is add-only and is
    written together with the original's, or neither is.

Offline: urllib's opener fails the test; prices and filings are synthetic; every file goes to a temp dir.
"""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
REPO = ENGINE.parent
sys.path.insert(0, str(ENGINE))


def _no_urlopen(*a, **k):
    raise AssertionError("test reached the network (urlopen)")


urllib.request.urlopen = _no_urlopen

from forward import data_store as DS             # noqa: E402
from forward import frozen as FZ                 # noqa: E402
from forward import live_sim as LS               # noqa: E402
from forward import rules as RU                  # noqa: E402
from shadow_d3e1 import cache as C               # noqa: E402
from shadow_d3e1 import check_curve as CK        # noqa: E402
from shadow_d3e1 import market_filter as MF      # noqa: E402
from shadow_d3e1 import run_shadow_curve as R    # noqa: E402

UTC = dt.timezone.utc
DAYS = pd.bdate_range("2014-01-02", "2015-09-30")
US = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]
JP = ["1111.T", "2222.T"]
HK = ["0011.HK", "0022.HK"]
EU = ["AAA.PA", "BBB.DE"]
NAMES = US + JP + HK + EU + ["BTC-USD", "^VIX"]
MARKET = dict([(t, "US") for t in US] + [(t, "JP") for t in JP] + [(t, "HK") for t in HK] + [(t, "EU") for t in EU]
              + [("BTC-USD", "CRYPTO"), ("^VIX", "INDEX")])
PRICE = {"US": 60.0, "JP": 200.0, "HK": 10.0, "EU": 50.0, "CRYPTO": 300.0}
FX_LEVEL = {"HKD=X": 7.76, "JPYHKD=X": 0.065, "EURHKD=X": 8.6, "GBPHKD=X": 11.9, "CHFHKD=X": 8.1}
AGENT = "offline-test"          # never sent anywhere: every request in these tests is a fake
SPLIT_LATE = ("BBB", "2015-07-20", 2.0)        # after the first cache night, before the second
SPLIT_EARLY = ("CCC", "2014-09-15", 4.0)
DIV_OVERLAP = ("DDD", "2015-06-25")


def make_fz():
    s = copy.deepcopy(FZ.load().settings)
    return FZ.Frozen(s, list(NAMES), dict(MARKET), {t: 100 for t in HK}, {t: 1000 + k for k, t in enumerate(US)})


def as_traded(c, seed):
    """As-traded bars around a close series, one dividend with its back-adjustment step."""
    rng = np.random.default_rng(seed)
    n = len(c)
    op = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.002, n))
    hi = np.maximum(op, c) * (1 + np.abs(rng.normal(0, 0.006, n)))
    lo = np.minimum(op, c) * (1 - np.abs(rng.normal(0, 0.006, n)))
    b = pd.DataFrame({"Open": op, "High": hi, "Low": lo, "Close": c, "Dividends": 0.0, "Splits": 0.0, "AdjStep": 1.0}, index=DAYS[:n])
    k = 150 + seed % 40
    b.iloc[k, b.columns.get_loc("Dividends")] = c[k - 1] * 0.01
    b.iloc[k, b.columns.get_loc("AdjStep")] = 0.99
    return b


def make_prices():
    """A rising market with sharp 3-day dips, so E and D3 cards keep coming; one late split, one early split, one dividend in the
    overlap window."""
    out = {}
    for k, t in enumerate(NAMES):
        rng = np.random.default_rng(1000 + k)
        r = 0.009 + rng.normal(0, 0.011, len(DAYS))
        for j in range(20 + 3 * k, len(DAYS) - 3, 22 + k % 5):
            r[j:j + 3] = -0.025
        p0 = PRICE.get(MARKET[t], 100.0)
        out[t] = as_traded(p0 * np.exp(np.cumsum(r)), 1000 + k)
    for t, day, ratio in (SPLIT_LATE, SPLIT_EARLY):
        b = out[t]
        at = b.index >= pd.Timestamp(day)
        b.loc[at, ["Open", "High", "Low", "Close", "Dividends"]] /= ratio
        b.loc[pd.Timestamp(day), "Splits"] = ratio
    t, day = DIV_OVERLAP
    out[t].loc[pd.Timestamp(day), ["Dividends", "AdjStep"]] = [out[t].loc[pd.Timestamp(day), "Close"] * 0.02, 0.98]
    for k, (t, lvl) in enumerate(FX_LEVEL.items()):
        out[t] = as_traded(lvl * (1 + 0.003 * np.sin(np.arange(len(DAYS)) / 40.0 + k)), 2000 + k)
    out["^IRX"] = as_traded(np.full(len(DAYS), 0.05), 2100)
    return out


PRICES = make_prices()


def yahoo_like(b, from_day, now):
    """What Yahoo's chart API would send at `now`: prices split-adjusted to today, AdjClose with every later dividend step,
    events in the window; then data_store.to_actual, as yahoo_bars does."""
    b = b[b.index.date <= now.date()]
    F = RU.split_factors(b["Splits"].to_numpy(dtype=float))
    R_ = RU.later_product(b["AdjStep"].to_numpy(dtype=float))
    df = pd.DataFrame({c: b[c].to_numpy(dtype=float) / F for c in ("Open", "High", "Low", "Close", "Dividends")}, index=b.index)
    df["AdjClose"] = df["Close"] * R_
    df["Splits"] = b["Splits"].to_numpy(dtype=float)
    df = df[df.index >= pd.Timestamp(from_day)]
    return DS.to_actual(df) if len(df) else None


def fake_bars(prices=None, gone=(), broken=(), calls=None, end_early=None, one_bar=()):
    prices = PRICES if prices is None else prices

    def fn(t, from_day, now):
        if calls is not None:
            calls.append((t, from_day))
        if t in broken:
            raise DS.FetchFailed("HTTP 500")
        if t in gone or t not in prices:
            return None
        b = prices[t]
        if end_early is not None and t in end_early[0]:
            b = b[b.index <= pd.Timestamp(end_early[1])]
        if t in one_bar:                     # what Yahoo sends for a name it has dropped: its last bar only
            b = b[b.index.date <= now.date()].iloc[-1:]
            return DS.to_actual(b.assign(AdjClose=b["Close"]).drop(columns=["AdjStep"]))
        return yahoo_like(b, from_day, now)
    return fn


def concept_body(growing=True):
    ends = pd.date_range("2012-12-31", "2015-12-31", freq="QE")
    rows = []
    for k, e in enumerate(ends):
        rows.append({"start": (e - pd.Timedelta(days=90)).date().isoformat(), "end": e.date().isoformat(),
                     "val": round(1.0 + (0.05 if growing else -0.05) * k, 2),
                     "filed": (e + pd.Timedelta(days=30)).date().isoformat(), "form": "10-Q"})
    return {"units": {"USD/shares": rows}}


def fake_sec(growing=True, fail=False, log=None):
    def fn(cik, concept, agent):
        assert agent == AGENT
        if log is not None:
            log.append((cik, concept))
        if fail:
            raise DS.FetchFailed("HTTP 503")
        return concept_body(growing) if concept == "EarningsPerShareDiluted" else {}
    return fn


def when(y, m, d):
    return dt.datetime(y, m, d, 23, 0, tzinfo=UTC)


NOW = when(2015, 9, 1)


def build(tmp, now=NOW, **kw):
    kw.setdefault("bars_fn", fake_bars())
    kw.setdefault("sec_request", fake_sec())
    kw.setdefault("agent", AGENT)
    kw.setdefault("e1", "on")
    kw.setdefault("workers", 2)
    kw.setdefault("min_interval", 0.0)
    kw.setdefault("log", lambda *a: None)
    fz = kw.pop("fz", None) or make_fz()
    return R.build(fz, now, Path(tmp) / "cache", v19_path=Path(tmp) / "none.json", **kw)


def refused(fn):
    try:
        fn()
    except R.Refused as e:
        return str(e)
    raise AssertionError("expected a refusal")


# ------------------------------------------------------------------ tests
def t1_capital_start_and_freeze():
    assert FZ.verify() == FZ.MANIFEST_SHA256
    s = FZ.load().settings
    assert s["capital_hkd"] == 222000.0 and s["arms"]["LIVE"] == {"variant": "D3E1", "rank": "rawmom"}
    assert s["sim"] == {"hkd_fix": True, "sizing": "cashfree", "cap": 50000.0, "kill": "off", "park": "ibint_L"}
    seen = []
    real = R.ForwardSim

    class Spy(real):
        def __init__(self, cfg, fp=True, cards=None):
            super().__init__(cfg, fp=fp, cards=cards)
            seen.append((dict(cfg), fp, cards, sum(v * self.rate(c, self.start - 1) for c, v in self.cash.items())))
    R.ForwardSim = Spy
    try:
        with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
            doc, rep = build(d)
            assert doc["start_capital_hkd"] == 200000 and isinstance(doc["start_capital_hkd"], int)
            assert doc["start_date"] == "2015-05-04" == doc["series"][0][0] == rep["start_date"]
            cfg, fp, cards, cash0 = seen[-1]
            assert cfg == dict(s["sim"], capital=200000.0, start="2015-05-04", end="2015-09-01", variant="D3E1", rank="rawmom"), cfg
            assert fp is True and cards is None
            usd = LS.DATA["fxa"]["USD"]
            assert abs(cash0 - (200000.0 - 2.0 * float(usd[1][np.searchsorted(usd[0], LS.dnum("2015-05-03"), "right") - 1]))) < 1e-6
            first = doc["series"][0][1]
            assert 190000 <= first <= 210000, first      # the first close after day one's fills: near 200k, never 222k
            assert rep["settings"]["cap"] == 50000.0 and rep["settings"]["rank"] == "rawmom" and rep["settings"]["variant"] == "D3E1"
            assert rep["settings"]["kill"] == "off" and rep["settings"]["fp"] is True and rep["capital_hkd"] == 200000
            assert rep["result"]["closed_trades"] > 0
            doc2, _ = build(d, capital=222000)
            assert seen[-1][0]["capital"] == 222000.0 and 211000 <= doc2["series"][0][1] <= 233000
    finally:
        R.ForwardSim = real
    assert FZ.verify() == FZ.MANIFEST_SHA256 and FZ.load().settings["capital_hkd"] == 222000.0
    # a start that is not a US session moves to the next one
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        doc, rep = build(d, start="2015-05-02", e1="off")
        assert doc["start_date"] == "2015-05-04"
    print("t1 HK$200,000 from the first US session on or after 2015-05-04; frozen settings and files untouched OK")


def t2_schema_and_dates():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        doc, rep = build(d)
        assert tuple(doc) == CK.KEYS and doc["schema"] == "model_curve/1" and doc["model"] == CK.CANONICAL_MODEL
        assert rep["e1"]["ran"] == "yes" and rep["e1"]["enabled"] is True
        dates = [pd.Timestamp(x) for x, _ in doc["series"]]
        assert all(b > a for a, b in zip(dates, dates[1:])) and all(x.weekday() < 5 for x in dates)
        assert all(np.isfinite(v) and v > 0 for _, v in doc["series"])
        assert doc["as_of_bar"] == doc["series"][-1][0] == "2015-09-01" == rep["end"]
        assert len(doc["series"]) == len(pd.bdate_range("2015-05-04", "2015-09-01"))
        assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$", doc["generated_utc"])
        assert CK.check_doc(doc, today=NOW.date(), max_age_days=6) == [] and CK.check_report(rep) == []
        out = Path(d) / "curve.json"
        R.write_doc(doc, out)
        text = out.read_text(encoding="utf-8")
        assert json.loads(text) == doc and text.count("\n") == len(doc["series"]) + len(CK.KEYS) + 3
        rp = Path(d) / "report.json"
        R.write_json(rep, rp)
        with contextlib.redirect_stdout(io.StringIO()):
            assert CK.main([str(out), "--report", str(rp), "--today", "2015-09-02", "--max-age-days", "6"]) == 0
    print("t2 model_curve/1 exactly: keys, ascending weekdays, no NaN, last point on as_of_bar; one point per line OK")


def t3_the_checker_catches_bad_files():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        doc, rep = build(d, e1="off")
    doc["model"] = CK.CANONICAL_MODEL
    assert CK.check_doc(doc) == []

    def bad(change, want):
        x = copy.deepcopy(doc)
        change(x)
        p = CK.check_doc(x, today=dt.date(2015, 9, 2), max_age_days=6)
        assert any(want in q for q in p), (want, p)

    bad(lambda x: x["series"].insert(5, list(x["series"][3])), "not strictly ascending")
    bad(lambda x: x["series"].__setitem__(5, [x["series"][5][0], float("nan")]), "bad value")
    bad(lambda x: x["series"].__setitem__(5, [x["series"][5][0], -1.0]), "bad value")
    bad(lambda x: x["series"].__setitem__(5, [x["series"][5][0], x["series"][4][1] * 1.6]), "move in one day")
    bad(lambda x: x["series"].__setitem__(5, ["2015-05-09", x["series"][5][1]]), "weekend")
    bad(lambda x: x.__setitem__("start_capital_hkd", 222000), "start_capital_hkd")
    bad(lambda x: x.__setitem__("start_date", "2015-06-01"), "start_date")
    bad(lambda x: x.__setitem__("as_of_bar", "2015-08-31"), "is not as_of_bar")
    bad(lambda x: x.__setitem__("extra", 1), "keys differ")
    bad(lambda x: x.pop("engine"), "keys differ")
    bad(lambda x: x.__setitem__("model", "something else"), "model is")
    bad(lambda x: x.__setitem__("generated_utc", "yesterday"), "generated_utc")
    bad(lambda x: x["series"].__setitem__(0, [x["series"][0][0], 150000.0]), "first value")
    p = CK.check_doc(doc, today=dt.date(2015, 9, 20), max_age_days=6)
    assert any("stale" in q for q in p), p
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        f = Path(d) / "c.json"
        f.write_text(json.dumps(doc).replace(str(doc["series"][7][1]), "NaN", 1), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as o:
            assert CK.main([str(f), "--any-model"]) == 1
        assert "non-finite" in o.getvalue()
    print("t3 the checker refuses duplicates, NaN, bad values, jumps, weekends, wrong start or capital, extra keys, stale files OK")


def t4_no_curve_without_e1():
    now = NOW
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        off, rep_off = build(d, e1="off")
        assert off["model"] == R.E1_OFF_MODEL and rep_off["e1"]["ran"] == "off" and rep_off["e1"]["enabled"] is False
        assert off["engine"].endswith("E1 switched off.") and "SEC filings" not in off["engine"]
        p = R.publish_problems(off, rep_off, R.CANONICAL_OUT, False, now)
        assert any("E1 was switched off" in q for q in p) and any("model is" in q for q in p), p
        assert R.publish_problems(off, rep_off, Path(d) / "elsewhere.json", False, now) == []       # a local check may go elsewhere
        assert R.publish_problems(off, rep_off, Path(d) / "elsewhere.json", True, now) != []        # but never with --publish
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        part, rep = build(d, sec_request=fake_sec(fail=True))                    # SEC out of reach, nothing cached
        assert rep["e1"]["ran"] == "NO" and part["model"] == R.E1_PART_MODEL
        p = R.publish_problems(part, rep, R.CANONICAL_OUT, True, now)
        assert any("E1 did not run" in q for q in p), p
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        part, rep = build(d, agent=None)                                         # no agent: SEC is never asked
        assert rep["e1"]["ran"] == "NO" and rep["e1"]["sec_requests"] == 0
    # the command line refuses before it reads anything when E1 cannot run and the target is the data file
    before = R.CANONICAL_OUT.read_bytes() if R.CANONICAL_OUT.exists() else None
    saved = os.environ.pop("SEC_USER_AGENT", None)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as o:
            assert R.main(["--cache-dir", tempfile.gettempdir()]) == 2                     # auto -> off -> the data file refuses
            assert R.main(["--e1", "off", "--publish", "--out", os.devnull]) == 2
            assert R.main(["--e1", "on", "--out", os.devnull]) == 2                         # on without an agent
        assert o.getvalue().count("REFUSED") == 3
    finally:
        if saved is not None:
            os.environ["SEC_USER_AGENT"] = saved
    assert (R.CANONICAL_OUT.read_bytes() if R.CANONICAL_OUT.exists() else None) == before
    rep_bad = dict(rep_off, e1={"enabled": True, "ran": "PARTLY", "names_failed": ["AAA"]})
    assert any("did not run in full" in q for q in CK.check_report(rep_bad))
    print("t4 E1 off or out of reach: labelled, and refused for the data file, by the runner and by the checker OK")


def t5_stale_or_broken_data_stop_the_run():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        why = refused(lambda: build(d, bars_fn=fake_bars(end_early=(US, "2015-08-20"))))
        assert "stale data: the newest US bar is 2015-08-20" in why, why
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        why = refused(lambda: build(d, bars_fn=fake_bars(end_early=(US[:2] + JP, "2015-08-10"))))
        assert "names end more than 7 days" in why, why
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        why = refused(lambda: build(d, bars_fn=fake_bars(gone=("JPYHKD=X",))))
        assert "no fresh exchange or interest rates" in why, why
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        why = refused(lambda: build(d, bars_fn=fake_bars(broken=("AAA",))))
        assert "downloads failed" in why, why
        try:
            build(d, bars_fn=fake_bars(broken=("AAA",)))
        except R.Refused as e:
            assert e.report["refused"] and "result" not in e.report
    print("t5 stale US bars, names ending early, missing exchange rates and failed downloads stop the run OK")


def t6_a_warm_night_equals_a_cold_build():
    first, second = when(2015, 7, 1), when(2015, 8, 14)
    with tempfile.TemporaryDirectory(prefix="d3e1-") as a, tempfile.TemporaryDirectory(prefix="d3e1-") as b:
        build(a, now=first, e1="off")
        calls = []
        warm, rep_w = build(a, now=second, bars_fn=fake_bars(calls=calls), e1="off")
        assert rep_w["data"]["cold"] is False and len(calls) == len(set(t for t, _ in calls))
        assert all(f >= "2015-05-27" for _, f in calls), sorted(set(f for _, f in calls))[:3]      # 35 days before the cached close
        cold, rep_c = build(b, now=second, e1="off")
        assert rep_c["data"]["cold"] is True and rep_c["data"]["fetched_fresh"] == rep_w["data"]["fetched_fresh"]
        assert warm["series"] == cold["series"]
        for t in NAMES[:-2]:
            wa = C.decode_bars(C.bars_path(Path(a) / "cache", t).read_bytes())
            co = C.decode_bars(C.bars_path(Path(b) / "cache", t).read_bytes())
            assert wa.index.equals(co.index), t
            assert np.allclose(wa.to_numpy(), co.to_numpy(), rtol=1e-9, atol=0), t
        # the late split joins cleanly: traded prices halve on the split day, as traded; the dividend in the overlap is kept
        t, day, ratio = SPLIT_LATE
        wa = C.decode_bars(C.bars_path(Path(a) / "cache", t).read_bytes())
        assert wa.loc[day, "Splits"] == ratio and abs(wa["Close"].shift(1).loc[day] / wa.loc[day, "Close"] / ratio - 1) < 0.1
        t, day = DIV_OVERLAP
        assert abs(C.decode_bars(C.bars_path(Path(a) / "cache", t).read_bytes()).loc[day, "AdjStep"] - 0.98) < 1e-9
        # --cold rewrites from 2014 and still agrees; an offline run reads the cache as it is
        calls2 = []
        again, _ = build(a, now=second, bars_fn=fake_bars(calls=calls2), cold=True, e1="off")
        assert again["series"] == cold["series"] and all(f == C.FETCH_FROM for _, f in calls2)
        # a name Yahoo drops (one bar left) keeps its cached history on a warm night and on --cold
        n_before = len(C.decode_bars(C.bars_path(Path(a) / "cache", "EEE").read_bytes()))
        build(a, now=second, bars_fn=fake_bars(one_bar=("EEE",)), e1="off")
        build(a, now=second, bars_fn=fake_bars(one_bar=("EEE",)), cold=True, e1="off")
        assert len(C.decode_bars(C.bars_path(Path(a) / "cache", "EEE").read_bytes())) == n_before
        build(b, now=second, bars_fn=fake_bars(one_bar=("EEE",)), cold=True, e1="off")
        assert len(C.decode_bars(C.bars_path(Path(b) / "cache", "EEE").read_bytes())) == n_before      # the store had it
        with tempfile.TemporaryDirectory(prefix="d3e1-") as e:
            _, rep_e = build(e, now=second, bars_fn=fake_bars(one_bar=("EEE",)), e1="off")         # an empty cache cannot
            assert rep_e["data"]["names_simulated"] == len(make_fz().sim_tickers) - 1
        off, rep_o = build(a, now=second, bars_fn=fake_bars(broken=tuple(NAMES)), offline=True, e1="off")
        assert off["series"] == cold["series"] and rep_o["data"]["offline"] is True
        assert R.publish_problems(dict(off, model=CK.CANONICAL_MODEL), dict(rep_o, e1={"enabled": True, "ran": "yes"}),
                                  R.CANONICAL_OUT, True, second) == ["an offline run (no fresh prices) may not be published"]
    print("t6 a warm night fetches 35 days and gives the cold build's curve, across a split and a dividend; offline reads the cache OK")


def t7_the_sec_cache():
    cik = {"AAA": 1, "BBB": 2}
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        log = []
        f = C.SecFacts(d, cik, AGENT, when(2015, 6, 1), {"AAA": "2015-05-20"}, request=fake_sec(log=log))
        assert f("AAA") is not None and f("ZZZ") is None and len(log) == 1 and f.stats["no_cik"] == 1
        f = C.SecFacts(d, cik, AGENT, when(2015, 6, 3), {"AAA": "2015-05-29"}, request=fake_sec(log=log))
        assert f("AAA") is not None and len(log) == 1 and f.stats["cache_hits"] == 1      # fetched after the latest card: kept
        f = C.SecFacts(d, cik, AGENT, when(2015, 6, 3), {"AAA": "2015-06-01"}, request=fake_sec(log=log))
        assert f("AAA") is not None and len(log) == 2                                     # a card on the fetch day: asked again
        f = C.SecFacts(d, cik, AGENT, when(2015, 9, 30), {}, request=fake_sec(log=log))
        assert f("AAA") is not None and len(log) == 3                                     # older than the age limit: asked again
        f = C.SecFacts(d, cik, AGENT, when(2015, 12, 30), {}, request=fake_sec(fail=True))
        assert f("AAA") is not None and f.stats["stale_fallback"] == ["AAA"]              # SEC down, a copy: used and named
        try:
            f("BBB")
            raise AssertionError("no copy and SEC down must raise")
        except DS.FetchFailed:
            pass
        f = C.SecFacts(d, cik, None, when(2015, 12, 30), {}, request=fake_sec(log=log))
        assert f("AAA") is not None and f.stats["requests"] == 0 and f.stats["stale_fallback"] == ["AAA"]
        log2 = []
        f = C.SecFacts(d, {"CCC": 3}, AGENT, when(2015, 6, 1), {}, request=fake_sec(log=log2))
        f("CCC")
        assert log2 == [(3, "EarningsPerShareDiluted")]
        # basic is asked only when diluted has too few rows, as data_store.sec_facts does
        log3 = []
        f = C.SecFacts(d, {"DDD": 4}, AGENT, when(2015, 6, 1), {}, request=lambda c, k, a: (log3.append(k), {} if "Diluted" in k else concept_body())[1])
        assert f("DDD") is not None and log3 == ["EarningsPerShareDiluted", "EarningsPerShareBasic"]
    # E1 is wired: falling earnings block US dips, and LIVE never buys a blocked one
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        doc, rep = build(d, sec_request=fake_sec(growing=False))
        assert rep["e1"]["ran"] == "yes" and rep["e1"]["blocked"] > 0 and rep["e1"]["blocked"] == rep["e1"]["scored"]
        blocked = {(t, i) for t, v in LS.E1["fixed"].items() for i, ok in v.items() if not ok}
        assert blocked and not any(ok for v in LS.E1["fixed"].values() for ok in v.values())
        cfg = dict(FZ.load().settings["sim"], capital=200000.0, start="2015-05-04", end="2015-09-01", variant="D3E1", rank="rawmom")
        res = R.ForwardSim(cfg, fp=True).go().result()
        bought = [(r_["ticker"], int(np.searchsorted(LS.DATA["tickers"][r_["ticker"]]["dn"], LS.dnum(r_["signal_date"]))))
                  for r_ in pd.concat([res["trades"], res["open"]]).to_dict("records") if r_["market"] == "US" and r_["kind"] == "E"]
        assert not set(bought) & blocked
        cfg_off = dict(cfg, variant="D3")                     # the same run without E1 does buy some of them
        res_off = R.ForwardSim(cfg_off, fp=True).go().result()
        bought_off = [(r_["ticker"], int(np.searchsorted(LS.DATA["tickers"][r_["ticker"]]["dn"], LS.dnum(r_["signal_date"]))))
                      for r_ in pd.concat([res_off["trades"], res_off["open"]]).to_dict("records") if r_["market"] == "US" and r_["kind"] == "E"]
        assert set(bought_off) & blocked
        asked = rep["e1"]["sec_requests"]
        doc_n, rep_n = build(d, now=when(2015, 9, 2), sec_request=fake_sec(growing=False))
        assert 0 < rep_n["e1"]["sec_cache_hits"] and rep_n["e1"]["sec_requests"] < asked     # next night: only names with new cards
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        doc_g, rep_g = build(d, sec_request=fake_sec(growing=True))
        assert rep_g["e1"]["blocked"] == 0 and rep_g["e1"]["scored"] > 0
    print("t7 SEC asked again only when a card or the age needs it; a copy stands in, named, when SEC is down; E1 blocks OK")


def curve_doc(last, bump=None):
    """A canonical curve: 2015-05-04 at HK$200,000, then every weekday from 2026-12-01 to `last`. bump: {date: factor}."""
    days = [d.date().isoformat() for d in pd.bdate_range("2026-12-01", last)]
    ser = [["2015-05-04", 200000.0]] + [[d, round(210000.0 * (1.0 + 0.003 * k + 0.002 * (-1) ** k), 2)] for k, d in enumerate(days)]
    for d, f in (bump or {}).items():
        for pt in ser:
            if pt[0] == d:
                pt[1] = round(pt[1] * f, 2)
    return {"schema": CK.SCHEMA, "model": CK.CANONICAL_MODEL, "engine": R.ENGINE_TEXT, "stock_list": "test list",
            "start_date": "2015-05-04", "start_capital_hkd": 200000, "generated_utc": "2026-12-01T00:00:00Z",
            "as_of_bar": days[-1], "series": ser}


def ok_report(end, ran="yes"):
    return {"e1": {"enabled": ran != "off", "ran": ran, "names_asked": 400, "names_failed": [], "stale_fallback": []},
            "start_requested": CK.START, "capital_hkd": CK.CAPITAL, "end": end, "data": {"offline": False}, "refused": None}


def night(d):
    """The night after close d: last_finished_close of 23:00 UTC on d is d itself."""
    return dt.datetime.fromisoformat(d + "T23:00:00+00:00")


def finish(tmp, doc, rep, publish=True, run="test-run", out=None):
    t = Path(tmp)
    with contextlib.redirect_stdout(io.StringIO()):
        return R.finish(doc, rep, out or (t / "curve.json"), t / "report.json", publish, night(doc["as_of_bar"]),
                        log_out=t / "log.json", log_from=t / "log.json", run=run)


def t10_forward_log_first_row():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        doc = curve_doc("2026-12-15")
        assert finish(d, doc, ok_report("2026-12-15")) == 0
        assert (Path(d) / "curve.json").exists() and not (Path(d) / "log.json").exists()     # no date on or after 16 Dec: no log
        doc = curve_doc("2026-12-16")
        rep = ok_report("2026-12-16")
        assert finish(d, doc, rep) == 0
        log = CK.load_strict(str(Path(d) / "log.json"))
        v = dict(doc["series"])
        assert log["schema"] == "forward_log/1" and log["model"] == CK.CANONICAL_MODEL and log["forward_start"] == "2026-12-16"
        assert log["method"] == CK.LOG_METHOD and len(log["rows"]) == 1
        r = log["rows"][0]
        assert r == {"date": "2026-12-16", "ret": round(v["2026-12-16"] / v["2026-12-15"] - 1, 10), "nav_run": v["2026-12-16"],
                     "history_moved_pct": 0.0, "logged_utc": "2026-12-16T23:00:00Z", "run": "test-run"}, r
        assert rep["forward_log"] == {"added": ["2026-12-16"], "rows": 1, "backfilled": [], "history_moved_pct": 0.0}
        assert CK.check_log(log) == [] and CK.check_log(log, head_log=None) == []
        before = (Path(d) / "log.json").read_bytes()
        R.write_log(log, Path(d) / "log2.json")
        assert (Path(d) / "log2.json").read_bytes() == before and before.count(b"\n") == len(CK.LOG_KEYS) + 3 + len(log["rows"])
        with contextlib.redirect_stdout(io.StringIO()) as o:
            assert CK.main([str(Path(d) / "curve.json"), "--log", str(Path(d) / "log.json"), "--today", "2026-12-17"]) == 0
        assert "log 1 rows to 2026-12-16 (1 new)" in o.getvalue(), o.getvalue()
    print("t10 forward log: nothing before 16 Dec; the first row is tonight's day return, nav_run, history moved 0.0 OK")


def t11_forward_log_appends_missed_dates_and_measures_history():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        assert finish(d, curve_doc("2026-12-16"), ok_report("2026-12-16"), run="101") == 0
        first = CK.load_strict(str(Path(d) / "log.json"))["rows"][0]
        # four nights missed; tonight's re-run moved the past: its 16 Dec value is 2% above what was logged
        doc = curve_doc("2026-12-22", bump={"2026-12-16": 1.02})
        rep = ok_report("2026-12-22")
        assert finish(d, doc, rep, run="102") == 0
        log = CK.load_strict(str(Path(d) / "log.json"))
        v = dict(doc["series"])
        assert [r["date"] for r in log["rows"]] == ["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"]
        assert log["rows"][0] == first                                             # the logged row did not change
        moved = round((v["2026-12-16"] / first["nav_run"] - 1) * 100, 6)
        assert abs(moved - 2.0) < 1e-3
        for r in log["rows"][1:]:
            assert r["history_moved_pct"] == moved and r["run"] == "102" and r["nav_run"] == v[r["date"]]
        assert log["rows"][3]["ret"] == round(v["2026-12-21"] / v["2026-12-18"] - 1, 10)      # Monday over Friday
        assert log["rows"][1]["ret"] == round(v["2026-12-17"] / v["2026-12-16"] - 1, 10)      # tonight's own 16 Dec value
        assert rep["forward_log"]["added"] == ["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"]
        # the missed nights' rows say so; tonight's own close (the newest) does not, nor the row logged on its own night
        assert [r.get("backfilled") for r in log["rows"]] == [None, True, True, True, None]
        assert rep["forward_log"]["backfilled"] == ["2026-12-17", "2026-12-18", "2026-12-21"]
        assert '"run": "102", "backfilled": true}' in (Path(d) / "log.json").read_text(encoding="utf-8")
        assert CK.check_log(log, head_log={**log, "rows": [first]}) == []
        # the same night again: nothing new, the file is left as it is
        before = (Path(d) / "log.json").read_bytes()
        assert finish(d, doc, ok_report("2026-12-22"), run="103") == 0
        assert (Path(d) / "log.json").read_bytes() == before
        # handed on unchanged when read from one place and written to another (CI)
        t = Path(d)
        with contextlib.redirect_stdout(io.StringIO()):
            assert R.finish(doc, ok_report("2026-12-22"), t / "c2.json", t / "r2.json", True, night("2026-12-22"),
                            log_out=t / "out" / "log.json", log_from=t / "log.json", run="104") == 0
        assert (t / "out" / "log.json").read_bytes() == before
        # a curve that no longer has the last logged date cannot extend the log
        gap = curve_doc("2026-12-23")
        gap["series"] = [pt for pt in gap["series"] if pt[0] != "2026-12-22"]
        try:
            R.update_forward_log(log, gap, ok_report("2026-12-23"), night("2026-12-23"), "105")
            raise AssertionError("a missing last logged date must refuse")
        except R.Refused as e:
            assert "no value on the last logged date" in str(e)
    print("t11 forward log: missed nights are all appended, history_moved_pct against the last logged row, old rows untouched OK")


def t12_forward_log_refuses_edits_and_duplicates():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        finish(d, curve_doc("2026-12-16"), ok_report("2026-12-16"))
        finish(d, curve_doc("2026-12-18"), ok_report("2026-12-18"))
        head = CK.load_strict(str(Path(d) / "log.json"))
    assert len(head["rows"]) == 3 and CK.check_log(head) == []

    def bad(change, want, against=head):
        x = copy.deepcopy(head)
        change(x)
        p = CK.check_log(x, head_log=against)
        assert any(want in q for q in p), (want, p)

    bad(lambda x: x["rows"][1].__setitem__("ret", x["rows"][1]["ret"] + 1e-9), "differs from the committed copy")
    bad(lambda x: x["rows"][0].__setitem__("nav_run", 1.0), "differs from the committed copy")
    bad(lambda x: x["rows"].pop(), "lost rows")
    bad(lambda x: x.__setitem__("method", "rewritten nightly"), "method")
    bad(lambda x: x["rows"].append(dict(x["rows"][-1])), "not ascending or duplicated", against=None)
    bad(lambda x: x["rows"].insert(2, dict(x["rows"][1])), "not ascending or duplicated", against=None)
    bad(lambda x: x["rows"].append(dict(x["rows"][-1], date="2026-12-22")), "weekday was skipped", against=None)
    bad(lambda x: x["rows"].append(dict(x["rows"][-1], date="2026-12-21", ret=0.6)), "beyond", against=None)
    bad(lambda x: x["rows"].append(dict(x["rows"][-1], date="2026-12-21", ret=float("inf"))), "not finite", against=None)
    bad(lambda x: x["rows"].append(dict(x["rows"][-1], date="2026-12-19")), "weekend", against=None)
    bad(lambda x: x["rows"].insert(0, dict(x["rows"][0], date="2026-12-15")), "before forward_start", against=None)
    bad(lambda x: x["rows"][0].pop("run"), "exactly the keys", against=None)
    bad(lambda x: x["rows"][0].__setitem__("note", "x"), "exactly the keys", against=None)
    # backfilled (review L4): true exactly on the rows a run logged together with a later date; never dropped or added later
    assert [r.get("backfilled") for r in head["rows"]] == [None, True, None]
    bad(lambda x: x["rows"][1].pop("backfilled"), "not marked backfilled", against=None)
    bad(lambda x: x["rows"][1].pop("backfilled"), "differs from the committed copy")
    bad(lambda x: x["rows"][1].__setitem__("backfilled", False), "it is true or absent", against=None)
    bad(lambda x: x["rows"][1].__setitem__("backfilled", 1), "it is true or absent", against=None)
    bad(lambda x: x["rows"][0].__setitem__("backfilled", True), "no later date was logged in its run", against=None)
    bad(lambda x: x["rows"][2].__setitem__("backfilled", True), "no later date was logged in its run", against=None)
    # the commit check reads the committed copy from git HEAD
    with tempfile.TemporaryDirectory(prefix="d3e1-git-") as g:
        git = lambda *a: __import__("subprocess").run(["git", "-c", "user.name=t", "-c", "user.email=", "-c", "core.autocrlf=false", *a],
                                                       cwd=g, capture_output=True, check=True)
        git("init", "-q")
        (Path(g) / "data").mkdir()
        (Path(g) / "README").write_text("x")
        git("add", "README")
        git("commit", "-q", "-m", "first")
        curve = Path(g) / "curve.json"
        R.write_doc(curve_doc("2026-12-21"), curve)
        logp = Path(g) / "data" / "log.json"
        args = [str(curve), "--today", "2026-12-22", "--log", str(logp), "--log-git-path", "data/log.json"]
        cwd = os.getcwd()
        os.chdir(g)
        try:
            R.write_log(head, logp)
            with contextlib.redirect_stdout(io.StringIO()):
                assert CK.main(args) == 0                                 # not in HEAD yet: the first log
            git("add", "data/log.json")
            git("commit", "-q", "-m", "log")
            longer = copy.deepcopy(head)
            longer["rows"].append(dict(head["rows"][-1], date="2026-12-21", ret=0.001, nav_run=212000.0,
                                       logged_utc="2026-12-21T23:00:00Z", run="next-night"))
            R.write_log(longer, logp)
            with contextlib.redirect_stdout(io.StringIO()):
                assert CK.main(args) == 0                                 # one row added: fine
            edited = copy.deepcopy(longer)
            edited["rows"][0]["ret"] = 0.0
            R.write_log(edited, logp)
            with contextlib.redirect_stdout(io.StringIO()) as o:
                assert CK.main(args) == 1
            assert "differs from the committed copy" in o.getvalue()
            dup = copy.deepcopy(head)
            dup["rows"].append(dict(head["rows"][-1]))
            R.write_log(dup, logp)
            with contextlib.redirect_stdout(io.StringIO()) as o:
                assert CK.main(args) == 1
            assert "duplicated" in o.getvalue()
            logp.write_text(logp.read_text().replace('"ret": %r' % head["rows"][0]["ret"], '"ret": NaN', 1))
            with contextlib.redirect_stdout(io.StringIO()) as o:
                assert CK.main(args) == 1
            assert "non-finite" in o.getvalue()
        finally:
            os.chdir(cwd)
    print("t12 forward log: an edited, lost or duplicated row, a skipped weekday, a ret beyond +-50% or NaN are refused, also against git HEAD OK")


def t13_no_log_row_from_an_e1_off_run():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        doc = curve_doc("2026-12-17")
        off = dict(doc, model=R.E1_OFF_MODEL)
        assert finish(d, off, ok_report("2026-12-17", ran="off")) == 2                      # published: refused outright
        assert not (Path(d) / "log.json").exists() and not (Path(d) / "curve.json").exists()
        assert finish(d, off, ok_report("2026-12-17", ran="off"), publish=False, out=Path(d) / "local.json") == 0
        assert (Path(d) / "local.json").exists() and not (Path(d) / "log.json").exists()   # a local check never logs
        part = dict(doc, model=R.E1_PART_MODEL)
        assert finish(d, part, dict(ok_report("2026-12-17", ran="PARTLY"), e1={"enabled": True, "ran": "PARTLY", "names_failed": ["AAA"]})) == 2
        assert not (Path(d) / "log.json").exists()
        for rep, dd in ((ok_report("2026-12-17", ran="off"), off), (ok_report("2026-12-17", ran="NO"), part),
                        (ok_report("2026-12-17"), off)):
            try:
                R.update_forward_log(None, dd, rep, night("2026-12-17"), "x")
                raise AssertionError("must refuse")
            except R.Refused as e:
                assert "E1 did not run" in str(e)
        # an E1-off run of the real pipeline (synthetic prices) is refused by the log step too
        sdoc, srep = build(d, e1="off")
        try:
            R.update_forward_log(None, sdoc, srep, NOW, "x")
            raise AssertionError("must refuse")
        except R.Refused:
            pass
        assert finish(d, doc, ok_report("2026-12-17")) == 0 and len(CK.load_strict(str(Path(d) / "log.json"))["rows"]) == 2
    print("t13 no forward-log row from an E1-off or incomplete run, published or local OK")


def t8_offline_isolated_and_clean():
    pat = re.compile(r"shadow_d3e1|d3e1_shadow_curve|d3e1_forward_log|d3e1_mf_|d3e1-shadow", re.I)
    hits = {}
    for root, _, files in os.walk(REPO / "execution"):
        for f in files:
            p = Path(root) / f
            if "__pycache__" in str(p) or f.startswith("test_"):      # page tests may name the file; the bot's code may not
                continue
            found = pat.findall(p.read_bytes().decode("utf-8", "replace"))
            if found:
                hits[p.name] = found
    # One reader, approved 16 Dec 2026: the VM's hourly post-close retry reads the curve's as_of_bar to decide whether to ask
    # GitHub again. It names the file once (its path constant), reads nothing else from it, and no trading module imports it.
    assert hits == {"post_close_retry.py": ["d3e1_shadow_curve"]}, hits
    retry = (REPO / "execution" / "post_close_retry.py").read_text(encoding="utf-8")
    assert 'SHADOW = "data/d3e1_shadow_curve.json"' in retry and len(re.findall(r"\bSHADOW\b", retry)) == 2
    assert 'return _day(curve.get("as_of_bar")) if isinstance(curve, dict) else ""' in retry
    assert len(re.findall(r"curve\.get\(|curve\[", retry)) == 1
    for name in ("ib_bot.py", "ib_orders.py", "ib_commands.py", "v19_adapter.py", "daily_signal.py", "market_clock.py",
                 "broker.py", "telegram_poll.py"):
        src = (REPO / "execution" / name).read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import|from)\s+post_close_retry\b", src, re.M), name
    bad = re.compile(r"[A-Za-z]:[\\/]Users|/Users/|/home/|claude\.ai")
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    bot = "actions" + "@" + "users.noreply.github.com"            # the repo's generic commit identity, as in daily.yml
    mine = [p for p in sorted(HERE.rglob("*")) if p.is_file() and "__pycache__" not in str(p)]
    wf = REPO / ".github" / "workflows" / "d3e1-shadow-curve.yml"
    for p in mine + [wf]:
        body = p.read_bytes().decode("utf-8", "replace")
        if p.name == "test_shadow_curve.py":
            body = body.split("bad = re.compile", 1)[0]
        m = bad.search(body)
        assert not m, (p, m and m.group(0))
        found = email.findall(body)
        assert found == ([bot] if p == wf else []), (p, found)       # the bot identity once, in the workflow; nothing else
    src = (HERE / "cache.py").read_text(encoding="utf-8") + (HERE / "run_shadow_curve.py").read_text(encoding="utf-8")
    assert "SEC_USER_AGENT" in src and "SEC_GENERIC_AGENT" not in src          # never a made-up contact for SEC
    # the checker needs nothing outside the standard library
    imports = re.findall(r"^(?:from|import)\s+(\w+)", (HERE / "check_curve.py").read_text(encoding="utf-8"), re.M)
    assert set(imports) <= {"argparse", "datetime", "json", "math", "os", "re", "subprocess", "sys"}, imports
    print("t8 under execution/ only the post-close retry reads it (as_of_bar); no machine path or link; the only address is the bot "
          "identity; checker is stdlib OK")


def t9_the_workflow_keeps_its_shape():
    w = (REPO / ".github" / "workflows" / "d3e1-shadow-curve.yml").read_text(encoding="utf-8")
    assert 'cron: "30 2 * * 2-6"' in w and "workflow_dispatch:" in w
    # triggers: the nightly schedule, by hand, and a push to main that changes this job (never the data files it commits)
    on = w.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.findall(r"^  (\w+):", on, re.M) == ["schedule", "push", "workflow_dispatch"], on
    push = on.split("  push:\n", 1)[1].split("\n  workflow_dispatch:", 1)[0]
    # 16 Dec 2026 (owner's approval): also the VM's 22:40 post-close request and its hourly re-pushes - that one data file only
    assert [x.strip() for x in push.strip().splitlines()] == [
        "branches: [main]",
        'paths: ["data/post_close_build.json", ".github/workflows/d3e1-shadow-curve.yml", "engine/shadow_d3e1/**"]'], push
    assert re.findall(r"data/[\w.*-]+", push) == ["data/post_close_build.json"]       # never a file this job commits
    assert "tags" not in push and "pull_request" not in on
    v19 = (REPO / ".github" / "workflows" / "v19-target-book.yml").read_text(encoding="utf-8")
    assert "- data/post_close_build.json" in v19.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]   # the same push starts both
    assert "${{ inputs.cold_build && '--cold' || '' }}" in w                 # no input on a push or schedule: a warm run
    assert re.search(r"^permissions:\n  contents: read$", w, re.M)
    assert w.count("contents: write") == 1                                     # the commit job only
    commit_job = w.split("\n  commit:", 1)[1]
    build_job = w.split("\n  build:", 1)[1].split("\n  commit:", 1)[0]
    assert "contents: write" in commit_job and "contents: write" not in build_job
    assert "pip install" not in commit_job and "SEC_USER_AGENT" not in commit_job
    assert "SEC_USER_AGENT: ${{ secrets.SEC_USER_AGENT }}" in build_job and "--e1 on" in build_job and "--publish" in build_job
    pins = re.findall(r'"([A-Za-z0-9_.-]+)==([0-9][^"]*)"', build_job)
    assert {p for p, _ in pins} >= {"numpy", "pandas", "python-dateutil", "six", "tzdata"} and "--no-deps" in build_job
    assert "python-version: \"3.11\"" in build_job
    assert "actions/cache/restore@" in build_job and "actions/cache/save@" in build_job and "!cancelled()" in build_job
    assert build_job.count("key: d3e1-shadow-${{ github.run_id }}-${{ github.run_attempt }}") == 2       # restore and save
    assert "--log \"$RUNNER_TEMP/out/d3e1_forward_log.json\" --log-from data/d3e1_forward_log.json" in build_job
    assert build_job.count("--log-git-path data/d3e1_forward_log.json") == 1 and "outputs:" not in build_job
    # M1: main only, from main; a push race starts again from origin/main; only the four data files
    # L4: the commit job runs after a failed build job too (it re-checks everything itself), never when the run was cancelled
    assert "if: ${{ !cancelled() && github.ref == 'refs/heads/main' }}" in commit_job and "ref: main" in commit_job
    assert "git pull" not in commit_job and "rebase" not in commit_job.replace("rather than rebasing", "")
    loop = commit_job.split("for i in 1 2 3; do", 1)[1]
    assert loop.index("git fetch") < loop.index("git reset --quiet --hard origin/main") < loop.index("check_curve.py") < loop.index("git commit")
    assert "git push origin HEAD:refs/heads/main" in loop and "other files staged" in loop
    adds = re.findall(r"git add (.+)", w)
    assert adds == ["data/d3e1_shadow_curve.json", "data/d3e1_forward_log.json", "data/d3e1_mf_shadow_curve.json",
                    "data/d3e1_mf_forward_log.json"], adds
    assert commit_job.count("--log-git-path data/d3e1_forward_log.json") == 1
    # the market-filter pair: the same run, its own checks with --variant mf
    assert "--mf on --mf-out \"$RUNNER_TEMP/out/d3e1_mf_shadow_curve.json\"" in build_job
    assert "--mf-log \"$RUNNER_TEMP/out/d3e1_mf_forward_log.json\" --mf-log-from data/d3e1_mf_forward_log.json" in build_job
    assert "--mf-report \"$RUNNER_TEMP/out/report_mf.json\"" in build_job and build_job.count("run_shadow_curve.py") == 1
    assert build_job.count("--variant mf") == 1 and commit_job.count("--variant mf") == 1
    assert build_job.count("--log-git-path data/d3e1_mf_forward_log.json") == 1
    assert commit_job.count("--log-git-path data/d3e1_mf_forward_log.json") == 1
    assert commit_job.count("--report \"$RUNNER_TEMP/in/report_mf.json\"") == 1
    # L4: each line is checked and copied on its own; a line that fails is left out and named, and the job then fails loudly
    assert loop.count("check_curve.py") == 2 and "-e data/d3e1_mf_shadow_curve.json -e data/d3e1_mf_forward_log.json" in loop
    b_chk, m_chk = loop.index("check_curve.py"), loop.rindex("check_curve.py")
    b_cp, m_cp = loop.index("cp \"$RUNNER_TEMP/in/d3e1_shadow_curve.json\""), loop.index("cp \"$RUNNER_TEMP/in/d3e1_mf_shadow_curve.json\"")
    assert b_chk < b_cp < loop.index('refused="$refused original-model"') < m_chk < m_cp < loop.index('refused="$refused market-filter"')
    assert "--variant mf" in loop[m_chk - 200:m_cp] and "--variant mf" not in loop[b_chk - 200:b_cp]
    assert "assert len(v)==1" in loop and loop.count("git commit") == 1 and " $ok)" in loop
    tail = commit_job.rsplit("\n          done\n", 1)[1]
    assert 'if [ -n "$refused" ]' in tail and "::error::not committed tonight:$refused" in tail and tail.rstrip().endswith("fi")
    assert 'if [ -z "$pushed" ]' in tail
    # L4: in the build job a refusal fails the run step (loud), and the check, summary and hand-over still run after it
    run_step = build_job.split("id: run", 1)[1].split("- name:", 1)[0]
    assert "continue-on-error" not in w and "|| true" not in run_step
    for name in ("Check the curves, the reports and the forward logs", "Summary"):
        assert "if: ${{ !cancelled() }}" in build_job.split("name: " + name, 1)[1].split("run:", 1)[0], name
    assert "if: ${{ !cancelled() }}" in build_job.split("actions/upload-artifact@", 1)[1].split("path:", 1)[0]
    check_step = build_job.split("name: Check the curves", 1)[1].split("- name:", 1)[0]
    assert check_step.count("|| bad=1") == 2 and check_step.count("::error::") == 2 and "exit $bad" in check_step
    # M2: nothing the build job sets reaches the commit job's shell; as_of is read from the checked file
    assert "${{ needs." not in commit_job and "steps.run.outputs" not in w
    assert "as_of=$(python3 -I -c" in loop and loop.index("as_of=") < loop.index("git commit")
    # M3: the repo's generic identity, nothing else
    assert 'git config user.name "signals-bot"' in commit_job
    assert re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", w) == ["actions" + "@" + "users.noreply.github.com"]
    assert "[skip ci]" in commit_job and "persist-credentials: false" in build_job
    print("t9 workflow: Tue-Sat 02:30 UTC, pinned, cached per attempt, read-only build, main-only commit of the four data files OK")


# ------------------------------------------------------------------ the market-filter variant (mf)
INDICES = ["^GSPC", "^HSI", "^N225", "^STOXX50E"]


def index_bars(close):
    """Index bars as Yahoo sends them: no dividends, no splits."""
    c = np.asarray(close, dtype=float)
    return pd.DataFrame({"Open": c, "High": c * 1.003, "Low": c * 0.997, "Close": c, "Dividends": 0.0, "Splits": 0.0,
                         "AdjStep": 1.0}, index=DAYS[:len(c)])


def rising(k=0):
    """A steady uptrend with a small wiggle: always above its 100-day average once it has one."""
    x = np.arange(len(DAYS))
    return 1000.0 * (1 + 0.1 * k) * np.exp(0.0012 * x + 0.004 * np.sin(x / 7.0 + k))


def dropping(on, k=0):
    """rising(k) to the bar before `on`, then 20% lower on `on` and sliding: below its 100-day average from `on` to the end."""
    c = rising(k).copy()
    j = DAYS.get_loc(pd.Timestamp(on))
    c[j:] = c[j - 1] * 0.8 * np.exp(-0.002 * np.arange(len(DAYS) - j))
    return c


def with_indices(over=None):
    """The test prices plus the four indices, rising unless `over` gives a close array for a ticker."""
    out = dict(PRICES)
    for k, tk in enumerate(INDICES):
        out[tk] = index_bars((over or {}).get(tk, rising(k)))
    return out


def build_mf(tmp, prices=None, variants=("d3e1", "mf"), fz=None, **kw):
    kw.setdefault("bars_fn", fake_bars(prices if prices is not None else with_indices()))
    kw.setdefault("sec_request", fake_sec())
    kw.setdefault("agent", AGENT)
    kw.setdefault("e1", "on")
    kw.setdefault("workers", 2)
    kw.setdefault("min_interval", 0.0)
    kw.setdefault("log", lambda *a: None)
    return R.build_all(fz or make_fz(), kw.pop("now", NOW), Path(tmp) / "cache", variants=variants,
                       v19_path=Path(tmp) / "none.json", **kw)


def sim_pair(tmp, prices, slots=None):
    """(base result, mf result, index table): both simulations of one built run, with every trade, for the tests to read."""
    fz = make_fz()
    if slots is not None:
        fz.settings["sim"]["slots"] = slots
    build_mf(tmp, prices, fz=fz)                          # installs the data and E1, as the run does
    s = fz.settings
    cfg = dict(s["sim"], capital=200000.0, start="2015-05-04", end="2015-09-01", **s["arms"]["LIVE"])
    table = MF.index_table(C.load_bars(Path(tmp) / "cache", INDICES))
    return R._simulate("d3e1", cfg, None), R._simulate("mf", cfg, table), table


def buys(res):
    """Every filled buy: (ticker, market, signal day number, order run, fill day)."""
    rows = pd.concat([res["trades"], res["open"]]).to_dict("records") if len(res["open"]) else res["trades"].to_dict("records")
    return [(r_["ticker"], r_["market"], LS.dnum(r_["signal_date"]), r_["order_run"], r_["fill_date"]) for r_ in rows]


def t14_the_rule_is_the_live_one():
    import ast
    src = (ENGINE / "market_trend.py").read_text(encoding="utf-8")
    consts = {}
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                consts[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    assert {m: v[0] for m, v in consts["MARKETS"].items()} == MF.INDEX_OF
    assert consts["SMA_DAYS"] == MF.SMA_DAYS == 100 and consts["MAX_BAR_AGE_WEEKDAYS"] == MF.MAX_BAR_AGE_WEEKDAYS
    # below = close < the mean of the last 100 closes including itself; nothing before the 100th close
    rng = np.random.default_rng(7)
    c = pd.Series(1000 * np.exp(np.cumsum(rng.normal(0, 0.012, 400))), index=DAYS[:400])
    f = MF.below_flags(c)
    assert not f[:99].any() and f.dtype == bool
    want = [bool(c.iloc[k] < c.iloc[k - 99:k + 1].mean()) for k in range(99, 400)]
    assert list(f[99:]) == want and 0 < sum(want) < len(want)
    # ... exactly what the live code computes for the shadow filter (engine/market_trend.trend_row), bar by bar
    if "yfinance" not in sys.modules:
        import types
        sys.modules["yfinance"] = types.ModuleType("yfinance")     # data_fetch imports it; nothing here calls it
    import market_trend as MT
    for k in range(99, 400, 7):
        day = DAYS[k]
        started = dt.datetime(day.year, day.month, day.day, 23, 30, tzinfo=UTC)
        row = MT.trend_row("US", c.iloc[:k + 1], started)
        assert row["bar"] == day.date().isoformat() and row["below"] == bool(f[k]), (k, row, f[k])
    # cleaning as market_trend._closes: NaN, zero and repeated days dropped, sorted
    dirty = pd.DataFrame({"Close": [3.0, float("nan"), 0.0, 2.0, 2.5]},
                         index=pd.to_datetime(["2015-01-05", "2015-01-02", "2015-01-06", "2015-01-07", "2015-01-07"]))
    s = MF.index_closes(dirty)
    assert list(s.index.strftime("%Y-%m-%d")) == ["2015-01-05", "2015-01-07"] and list(s) == [3.0, 2.5]
    # the table the frozen lookup reads: the last index bar on or before the cutoff; nothing before the first bar, or no market
    tab = MF.index_table({tk: index_bars(rising(k)) for k, tk in enumerate(INDICES)})
    assert set(tab) == {"US", "HK", "JP", "EU"} and tab["US"][0].dtype == np.int64
    tab["US"] = (tab["US"][0], np.zeros(len(tab["US"][0]), dtype=bool))
    mon = LS.dnum("2015-06-15")
    k = int(np.searchsorted(tab["US"][0], mon))
    tab["US"][1][k - 1] = True                                    # Friday 12 June below, Monday 15 June not
    assert LS.index_below(tab, "US", mon - 1) and LS.index_below(tab, "US", mon - 2)      # Sunday and Saturday read Friday
    assert not LS.index_below(tab, "US", mon) and not LS.index_below(tab, "US", LS.dnum("2013-01-01"))
    assert not LS.index_below(tab, "CRYPTO", mon)
    print("t14 the filter is market_trend's rule: the same four indices, close < 100-day mean incl. the bar, bar for bar OK")


def t15_no_new_buy_when_below_on_the_decision_bar():
    drop = "2015-06-15"
    prices = with_indices({"^GSPC": dropping(drop)})
    seen = []
    real_sim, real_below = R.ForwardSim, LS.index_below
    now = {}

    class Spy(real_sim):
        def run(self, day, run):
            now["at"] = (day, run)
            return super().run(day, run)

    def spy_below(idx, m, cutoff):
        out = real_below(idx, m, cutoff)
        seen.append((now.get("at"), m, cutoff, out))
        return out

    R.ForwardSim, LS.index_below = Spy, spy_below
    try:
        with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
            base, mf, table = sim_pair(d, prices)
    finally:
        R.ForwardSim, LS.index_below = real_sim, real_below
    X = LS.dnum(drop)
    # the right bar: the 23:35 run judges each market on that day's bar, the 09:00 run judges the US on the previous close
    assert seen and all(c == (d_ - 1 if r == "0900" and m in ("US", "EU") else d_) for (d_, r), m, c, _ in seen)
    assert {(r, m) for (_, r), m, _, _ in seen if r == "0900"} <= {("0900", "US"), ("0900", "HK")}
    assert any(r == "2335" and c == X and m == "US" and out for (_, r), m, c, out in seen)       # the drop's own close is read
    assert not any(m == "US" and out for (d_, r), m, c, out in seen if c < X)
    # no new US buy decided on or after the drop's close; the original model does make some
    b_us = [x for x in buys(base) if x[1] == "US" and x[2] >= X]
    m_us = [x for x in buys(mf) if x[1] == "US" and x[2] >= X]
    assert b_us and not m_us, (len(b_us), m_us)
    assert all(not LS.index_below(table, x[1], x[2]) for x in buys(mf))
    # not a bar early: up to and including the 09:00 run on the drop day (cutoff = the Friday before) the runs are the same
    early = lambda res: sorted(x for x in buys(res) if x[2] < X)
    assert early(base) == early(mf) and early(base)
    skipped = sum(y.get(MF.SKIP_REASON, 0) for y in mf["skips"].values())
    assert skipped > 0 and not any(MF.SKIP_REASON in y for y in base["skips"].values())
    # other markets are not gated by the US index
    assert [x for x in buys(mf) if x[1] != "US" and x[2] >= X]
    print("t15 no new buy in a market judged below on its decision bar (23:35 same day, 09:00 US the previous close) OK")


def t16_exits_are_never_gated():
    drop = "2015-06-15"
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        base, mf, _ = sim_pair(d, with_indices({"^GSPC": dropping(drop)}))
    X = LS.dnum(drop)
    key = ["ticker", "fill_date"]
    exits = ["exit_date", "reason", "exit_px", "exit_shares"]

    def held_at_drop(res):
        t = res["trades"]
        t = t[t["fill_date"] < pd.Timestamp(drop)]
        return t.sort_values(key).reset_index(drop=True)
    hb, hm = held_at_drop(base), held_at_drop(mf)
    assert len(hb) and hb[key + exits].equals(hm[key + exits])
    sold_below = hm[(hm["market"] == "US") & (hm["exit_date"] > pd.Timestamp(drop))]
    assert len(sold_below), "a US position bought before the drop must be sold while the index is below"
    # nothing US is still held at the end by the filter run unless it was bought before the drop
    if len(mf["open"]):
        assert all(LS.dnum(x) < X for x in mf["open"][mf["open"]["market"] == "US"]["signal_date"])
    print("t16 exits are never gated: positions held at the drop sell on the same day, reason and price as without the filter OK")


def t17_a_skipped_candidate_frees_the_slot():
    # one 23:35 run, one free slot, the list [US dip, US dip, JP dip], the US index below: the JP dip gets the slot
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        fz = make_fz()
        build_mf(d, fz=fz)
        s = fz.settings
        cfg = dict(s["sim"], capital=200000.0, start="2015-05-04", end="2015-09-01", slots=1, **s["arms"]["LIVE"])
        day = LS.dnum("2015-06-17")
        at = lambda t: int(np.searchsorted(LS.DATA["tickers"][t]["dn"], day))
        cards = [("E", "AAA", at("AAA")), ("E", "BBB", at("BBB")), ("E", "1111.T", at("1111.T"))]
        assert all(LS.DATA["tickers"][t]["dn"][i] == day for _, t, i in cards)
        all_days = np.arange(LS.dnum("2014-01-01"), LS.dnum("2016-01-01"), dtype=np.int64)
        table = {"US": (all_days, np.ones(len(all_days), dtype=bool))}
        for m in ("HK", "JP", "EU"):
            table[m] = (all_days, np.zeros(len(all_days), dtype=bool))

        def one_run(filtered):
            with MF.installed(table):
                sim = R.ForwardSim(MF.config(cfg, table) if filtered else cfg, fp=True)
                sim.card_list = lambda d_, r_: list(cards)
                sim.run(day, "2335")
            return sim, {k: v for y in sim.skips.values() for k, v in y.items()}
        base, sk_b = one_run(False)
        mf, sk_m = one_run(True)
    assert set(base.pend) == {"AAA"} and sk_b == {"no free slot": 2}
    assert set(mf.pend) == {"1111.T"} and sk_m == {MF.SKIP_REASON: 2}, (set(mf.pend), sk_m)
    assert not mf.pos and mf.slots == 1 and MF.SMA_DAYS not in LS._IDXS
    # over a whole run with two slots and the US index below throughout: no US buy, and more buys elsewhere than without it
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        base_r, mf_r, _ = sim_pair(d, with_indices({"^GSPC": dropping("2015-03-02")}), slots=2)
    bb, bm = buys(base_r), buys(mf_r)
    assert [x for x in bb if x[1] == "US"] and not [x for x in bm if x[1] == "US"]
    assert len([x for x in bm if x[1] != "US"]) > len([x for x in bb if x[1] != "US"])
    print("t17 a skipped candidate takes no slot: the next candidate on the list gets it; over a run, more buys elsewhere OK")


def t18_same_run_same_days_and_nothing_else_changes():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        out = build_mf(d)                                          # every index above its average: the filter never fires
        (doc, rep), (mdoc, mrep) = out["d3e1"], out["mf"]
        assert mdoc["series"] == doc["series"] and mrep["market_filter"]["candidates_skipped"] == 0
        alone, rep_alone = R.build(make_fz(), NOW, Path(d) / "cache", bars_fn=fake_bars(with_indices()), sec_request=fake_sec(),
                                   agent=AGENT, e1="on", workers=2, min_interval=0.0, log=lambda *a: None, v19_path=Path(d) / "none.json")
        assert alone == doc                                         # the original model's curve does not depend on the filter run
        assert "market_filter" not in rep_alone and "variant" not in rep_alone and rep_alone["settings"]["kill"] == "off"
        assert MF.SMA_DAYS not in LS._IDXS                         # the table is taken back after the run
        assert FZ.verify() == FZ.MANIFEST_SHA256
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        out = build_mf(d, with_indices({"^HSI": dropping("2015-06-15", 1), "^N225": dropping("2015-07-01", 2)}))
        (doc, rep), (mdoc, mrep) = out["d3e1"], out["mf"]
        assert [x for x, _ in mdoc["series"]] == [x for x, _ in doc["series"]] and mdoc["series"] != doc["series"]
        assert mdoc["as_of_bar"] == doc["as_of_bar"] and mdoc["start_date"] == doc["start_date"]
        assert mrep["settings"] == dict(rep["settings"], kill="mkt100+off", market_filter=mrep["settings"]["market_filter"])
        assert mrep["e1"] == rep["e1"] and mrep["data"] == rep["data"] and mrep["start_date"] == rep["start_date"]
        mfi = mrep["market_filter"]
        assert mfi["ran"] == "yes" and mfi["kill"] == "mkt100+off" and mfi["candidates_skipped"] > 0
        assert {m: x["index"] for m, x in mfi["indices"].items()} == MF.INDEX_OF
        assert mfi["indices"]["HK"]["below"] and mfi["indices"]["JP"]["below"] and not mfi["indices"]["US"]["below"]
        assert mrep["result"]["buys_filled"] < rep["result"]["buys_filled"]
        assert mrep["result"]["skips"][MF.SKIP_REASON] == mfi["candidates_skipped"]
    print("t18 one run, the same days; all indices above -> the same curve; the original model's curve is the same with or without it OK")


def mf_only_refused(out, alone_doc=None):
    """The filter's refusal from build_all's result, after checking the original model's line was built anyway (review L4)."""
    (doc, rep), (mdoc, mrep) = out["d3e1"], out["mf"]
    assert doc is not None and rep["refused"] is None and CK.check_report(rep) == []
    assert alone_doc is None or doc == alone_doc
    assert mdoc is None and mrep["variant"] == "mf" and mrep["refused"].startswith("the original model with the market filter: ")
    assert CK.check_report(mrep, variant="mf")                      # its report can never pass the commit check
    return mrep["refused"]


def t24_the_last_settled_us_close():
    """Owner's approval, 16 Dec 2026: the run needs the last settled US close (NYSE holidays excepted); it used to take a newest
    US bar up to 4 days old, so a run a session short was published."""
    from forward import scoreboard as SB
    fz = make_fz()
    s = fz.settings
    others = list(s["fx_tickers"].values()) + [s["rate_ticker"]]

    def gate(now, last, overrides=None, carried=()):
        end = SB.last_finished_close(now)
        bars = {}
        for t in list(fz.sim_tickers) + others:
            day = (overrides or {}).get(t, last.get(fz.market_of.get(t), last["other"]))
            bars[t] = pd.DataFrame({"Close": 1.0}, index=pd.bdate_range(end=day, periods=5))
        info = {"download_failures": {}, "carried": {t: "cache" for t in carried}}
        return lambda: R.data_gates(fz, bars, info, end, offline=False)

    assert not hasattr(R, "STALE_US_DAYS") and R.MIN_US_AT_CLOSE == 0.95
    u16 = dt.datetime(2026, 12, 16, 13, 2, 55, tzinfo=UTC)                    # the run that booked 14 Dec on the V19 side
    short = {"US": "2026-12-14", "other": "2026-12-15"}
    why = refused(gate(u16, short))
    assert why.startswith("stale data: the newest US bar is 2026-12-14, before the last settled US close 2026-12-15"), why
    assert gate(u16, {"other": "2026-12-15"})() == []
    # US holidays are not a missing close: Christmas (Asia open), Thanksgiving, Good Friday, New Year's Day
    for now, us, other in ((dt.datetime(2026, 12, 25, 22, 41, tzinfo=UTC), "2026-12-24", "2026-12-25"),
                           (dt.datetime(2026, 12, 28, 2, 30, tzinfo=UTC), "2026-12-24", "2026-12-25"),
                           (dt.datetime(2026, 11, 26, 22, 41, tzinfo=UTC), "2026-11-25", "2026-11-26"),
                           (dt.datetime(2027, 3, 26, 22, 41, tzinfo=UTC), "2027-03-25", "2027-03-26"),
                           (dt.datetime(2027, 1, 1, 22, 41, tzinfo=UTC), "2026-12-31", "2026-12-31")):
        assert gate(now, {"US": us, "other": other})() == [], now
    # ... but the session after one is required again
    why = refused(gate(dt.datetime(2026, 12, 28, 22, 41, tzinfo=UTC), {"US": "2026-12-24", "other": "2026-12-28"}))
    assert "before the last settled US close 2026-12-28" in why, why
    # a weekend asks for Friday
    assert gate(dt.datetime(2026, 12, 19, 12, 0, tzinfo=UTC), {"other": "2026-12-18"})() == []
    # most US names must reach it, not just the newest one: one of the six short is 83% < 95%
    why = refused(gate(u16, {"other": "2026-12-15"}, overrides={US[0]: "2026-12-14"}))
    assert why.startswith("stale data: only 5 of 6 US names reach the last settled US close 2026-12-15 (need 95%), for "
                          "example AAA"), why
    # a name served from the cache (Yahoo did not answer for it) is not counted
    assert gate(u16, {"other": "2026-12-15"}, overrides={US[0]: "2026-12-14"}, carried=(US[0],))() == []
    print("t24 the last settled US close is required, NYSE holidays excepted; 95% of the US names must reach it OK")


def t19_index_data_gates():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        p = with_indices()
        del p["^N225"]
        calls = []
        alone, _ = R.build(make_fz(), NOW, Path(d) / "cache2", bars_fn=fake_bars(p, calls=calls), sec_request=fake_sec(), agent=AGENT,
                           e1="on", workers=2, min_interval=0.0, log=lambda *a: None, v19_path=Path(d) / "none.json")
        assert not set(INDICES) & {t for t, _ in calls}            # the original model alone never asks for an index
        out = build_mf(d, p)
        why = mf_only_refused(out, alone)                          # a missing index refuses the filter's line, never the other
        assert "market filter cannot run: no bars for the JP index ^N225" in why, why
        assert out["mf"][1]["market_filter"]["ran"] == "no" and "result" not in out["mf"][1]
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        why = mf_only_refused(build_mf(d, bars_fn=fake_bars(with_indices(), end_early=(["^STOXX50E"], "2015-08-20"))))
        assert "stale index: the newest ^STOXX50E bar (2015-08-20) is 8 weekdays before 2015-09-01" in why, why
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        late = with_indices()
        late["^HSI"] = late["^HSI"][late["^HSI"].index >= pd.Timestamp("2015-01-05")]
        why = mf_only_refused(build_mf(d, late))
        assert re.search(r"\^HSI has 86 bars on or before 2015-05-04, 100 needed", why), why
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        build_mf(d, now=when(2015, 8, 14))                         # a first night caches the indices
        why = mf_only_refused(build_mf(d, bars_fn=fake_bars(with_indices(), gone=("^GSPC",))))
        assert "no fresh bars for the US index ^GSPC" in why, why
        # a failed index download is the filter's own problem: it does not count against the original model's download gate
        out = build_mf(d, bars_fn=fake_bars(with_indices(), broken=("^GSPC",)))
        why = mf_only_refused(out)
        assert "no fresh bars for the US index ^GSPC (fetch failed: HTTP 500)" in why, why
        assert "^GSPC" in out["d3e1"][1]["data"]["download_failures"]
        # a problem both share still refuses both: a failed download of a listed name
        why = refused(lambda: build_mf(d, bars_fn=fake_bars(with_indices(), broken=("AAA",))))
        assert "downloads failed" in why, why
        out = build_mf(d, bars_fn=fake_bars(with_indices(), broken=tuple(NAMES + INDICES)), offline=True, now=when(2015, 8, 14))
        assert out["mf"][1]["market_filter"]["ran"] == "yes"       # offline reads the cached indices
    # the filter's simulation or curve failing refuses that line only; the original model's still stands
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        real = R._simulate

        def broken_mf(v, cfg, table):
            if v == "mf":
                raise R.Refused("the simulator did not take the filter as set (test)")
            return real(v, cfg, table)
        R._simulate = broken_mf
        try:
            why = mf_only_refused(build_mf(d))
        finally:
            R._simulate = real
        assert "did not take the filter as set (test)" in why
    print("t19 a missing, stale, late-starting or not-fresh index, or a failed filter run, refuses the filter's line only OK")


def t20_mf_files_schema_and_publish_rules():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        out = build_mf(d)
        doc, rep = out["d3e1"]
        mdoc, mrep = out["mf"]
        assert tuple(mdoc) == CK.KEYS and mdoc["schema"] == "model_curve/1"
        assert mdoc["model"] == CK.MF_MODEL == "D3+E1 with tie-break A and the 100-day market filter (original model with market filter)"
        assert "100-day market filter" in mdoc["engine"] and mdoc["engine"].startswith(R.ENGINE_TEXT)
        assert CK.check_doc(mdoc, model=CK.MF_MODEL) == [] and any("model is" in q for q in CK.check_doc(mdoc))
        assert CK.check_report(mrep, variant="mf") == [] and CK.check_report(rep) == []
        assert any("'mf' run's, not the 'd3e1'" in q for q in CK.check_report(mrep))
        assert any("'d3e1' run's, not the 'mf'" in q for q in CK.check_report(rep, variant="mf"))
        assert any("market filter did not run" in q for q in CK.check_report(dict(mrep, market_filter={"ran": None}), variant="mf"))
        # the checker's command line takes --variant mf
        t = Path(d)
        R.write_doc(mdoc, t / "mf.json")
        R.write_json(mrep, t / "mf_rep.json")
        R.write_json(rep, t / "rep.json")
        with contextlib.redirect_stdout(io.StringIO()) as o:
            assert CK.main([str(t / "mf.json"), "--variant", "mf", "--report", str(t / "mf_rep.json"), "--today", "2015-09-02"]) == 0
            assert CK.main([str(t / "mf.json"), "--report", str(t / "mf_rep.json"), "--today", "2015-09-02"]) == 1
            assert CK.main([str(t / "mf.json"), "--variant", "mf", "--report", str(t / "rep.json"), "--today", "2015-09-02"]) == 1
        assert o.getvalue().count("PROBLEM") >= 3
        # E1 off: labelled, kept from the data file
        off = build_mf(d, e1="off")
        odoc, orep = off["mf"]
        assert odoc["model"] == R.MF_E1_OFF_MODEL and "E1 switched off." in odoc["engine"]
        assert any("model is" in q for q in R.publish_problems(odoc, orep, R.CANONICAL_MF_OUT, False, NOW, variant="mf"))
        assert R.publish_problems(odoc, orep, t / "local_mf.json", False, NOW, variant="mf") == []
        # a curve never goes to the other model's data file, published or not
        for dd, rr, o_, v in ((doc, rep, R.CANONICAL_MF_OUT, "d3e1"), (mdoc, mrep, R.CANONICAL_OUT, "mf")):
            assert any("another model's data file" in q for q in R.publish_problems(dd, rr, o_, False, NOW, variant=v))
    # the command line: the filter's file beside the original's; an E1-off run refuses when either target is a data file
    assert R.mf_twin(R.CANONICAL_OUT, R.CANONICAL_OUT, R.CANONICAL_MF_OUT) == R.CANONICAL_MF_OUT
    assert R.mf_twin(R.FORWARD_LOG, R.FORWARD_LOG, R.MF_FORWARD_LOG) == R.MF_FORWARD_LOG
    assert R.mf_twin(Path("x") / "d3e1_forward_log.json", R.FORWARD_LOG, R.MF_FORWARD_LOG) == Path("x") / "d3e1_mf_forward_log.json"
    assert R.mf_twin(Path("x") / "report.json", R.CANONICAL_OUT, R.CANONICAL_MF_OUT) == Path("x") / "report_mf.json"
    before = {p: (p.read_bytes() if p.exists() else None) for p in (R.CANONICAL_OUT, R.CANONICAL_MF_OUT, R.FORWARD_LOG, R.MF_FORWARD_LOG)}
    saved = os.environ.pop("SEC_USER_AGENT", None)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as o:
            assert R.main(["--e1", "off", "--out", os.path.join(tempfile.gettempdir(), "x.json"),
                           "--mf-out", str(R.CANONICAL_MF_OUT)]) == 2
            assert R.main(["--e1", "off", "--mf", "on", "--publish", "--out", os.devnull]) == 2
        assert o.getvalue().count("REFUSED") == 2
    finally:
        if saved is not None:
            os.environ["SEC_USER_AGENT"] = saved
    assert {p: (p.read_bytes() if p.exists() else None) for p in before} == before
    print("t20 the filter's curve: model_curve/1 with its own model; checker --variant mf; E1 off labelled and refused OK")


def mf_curve_doc(last, bump=None):
    d = curve_doc(last, bump)
    for pt in d["series"][1:]:
        pt[1] = round(pt[1] * 0.97, 2)
    return dict(d, model=CK.MF_MODEL, engine=R.ENGINE_TEXT + R.MF_ENGINE_TEXT)


def mf_ok_report(end, ran="yes"):
    return dict(ok_report(end, ran), variant="mf", market_filter={"ran": "yes"})


def finish_both(tmp, docs, reps, publish=True, run="test-run"):
    t = Path(tmp)
    items = [{"variant": "d3e1", "doc": docs[0], "report": reps[0], "out": t / "curve.json", "report_path": t / "report.json",
              "log_out": t / "log.json", "log_from": t / "log.json"},
             {"variant": "mf", "doc": docs[1], "report": reps[1], "out": t / "curve_mf.json", "report_path": t / "report_mf.json",
              "log_out": t / "log_mf.json", "log_from": t / "log_mf.json"}]
    with contextlib.redirect_stdout(io.StringIO()):
        return R.finish_all(items, publish, night(docs[0]["as_of_bar"]), run=run)


def t21_mf_forward_log_is_add_only_and_written_with_the_other():
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        t = Path(d)
        assert finish_both(d, (curve_doc("2026-12-16"), mf_curve_doc("2026-12-16")), (ok_report("2026-12-16"), mf_ok_report("2026-12-16"))) == 0
        log, mlog = CK.load_strict(str(t / "log.json")), CK.load_strict(str(t / "log_mf.json"))
        assert log["model"] == CK.CANONICAL_MODEL and mlog["model"] == CK.MF_MODEL and mlog["schema"] == "forward_log/1"
        assert mlog["forward_start"] == "2026-12-16" and mlog["method"] == CK.LOG_METHOD and len(mlog["rows"]) == 1
        v = dict(mf_curve_doc("2026-12-16")["series"])
        assert mlog["rows"][0]["ret"] == round(v["2026-12-16"] / v["2026-12-15"] - 1, 10) and mlog["rows"][0] != log["rows"][0]
        assert CK.check_log(mlog, model=CK.MF_MODEL) == [] and any("log model is" in q for q in CK.check_log(mlog))
        with contextlib.redirect_stdout(io.StringIO()):
            assert CK.main([str(t / "curve_mf.json"), "--variant", "mf", "--log", str(t / "log_mf.json"), "--today", "2026-12-17"]) == 0
            assert CK.main([str(t / "curve_mf.json"), "--log", str(t / "log_mf.json"), "--today", "2026-12-17", "--any-model"]) == 0
        snap = {p.name: p.read_bytes() for p in t.iterdir()}
        # review L4: the filter's line refused (its report lacks a fresh filter run) -> the original model's files are still
        # written; the filter's are left as they were; the run reports the refusal (exit 2) and the filter's report says why
        bad = dict(mf_ok_report("2026-12-18"), market_filter={"ran": None})
        assert finish_both(d, (curve_doc("2026-12-18"), mf_curve_doc("2026-12-18")), (ok_report("2026-12-18"), bad)) == 2
        for name in ("curve_mf.json", "log_mf.json"):
            assert (t / name).read_bytes() == snap[name], name
        assert (t / "curve.json").read_bytes() != snap["curve.json"]
        assert [r["date"] for r in CK.load_strict(str(t / "log.json"))["rows"]] == ["2026-12-16", "2026-12-17", "2026-12-18"]
        r_, rm_ = CK.load_strict(str(t / "report.json")), CK.load_strict(str(t / "report_mf.json"))
        assert r_["refused"] is None and r_["forward_log"]["added"] == ["2026-12-17", "2026-12-18"]
        assert rm_["refused"].startswith("the original model with the market filter: ") and "market filter did not run" in rm_["refused"]
        # the next night both pass: the filter's log catches up the refused night's dates, marked back-filled
        assert finish_both(d, (curve_doc("2026-12-21"), mf_curve_doc("2026-12-21")), (ok_report("2026-12-21"), mf_ok_report("2026-12-21"))) == 0
        ml = CK.load_strict(str(t / "log_mf.json"))
        assert [(r["date"], r.get("backfilled")) for r in ml["rows"]] == [("2026-12-16", None), ("2026-12-17", True),
                                                                          ("2026-12-18", True), ("2026-12-21", None)]
        bl = CK.load_strict(str(t / "log.json"))
        assert [(r["date"], r.get("backfilled")) for r in bl["rows"]][-2:] == [("2026-12-18", None), ("2026-12-21", None)]
        assert CK.check_log(ml, head_log=mlog, model=CK.MF_MODEL) == [] and CK.check_log(bl, head_log=log) == []
        # and the other way round: the original model's line refused (a run at another capital), the filter's written
        snap = {p.name: p.read_bytes() for p in t.iterdir()}
        assert finish_both(d, (curve_doc("2026-12-22"), mf_curve_doc("2026-12-22")),
                           (dict(ok_report("2026-12-22"), capital_hkd=222000), mf_ok_report("2026-12-22"))) == 2
        assert (t / "curve.json").read_bytes() == snap["curve.json"] and (t / "log.json").read_bytes() == snap["log.json"]
        assert CK.load_strict(str(t / "log_mf.json"))["rows"][-1]["date"] == "2026-12-22"
        assert "only the 2015-05-04 start at HK$200,000" in CK.load_strict(str(t / "report.json"))["refused"]
        # a line whose build was refused (doc None) gets only its report
        assert finish_both(d, (curve_doc("2026-12-23"), None),
                           (ok_report("2026-12-23"), dict(mf_ok_report("2026-12-23"), refused="the original model with the market filter: x"))) == 2
        assert CK.load_strict(str(t / "log_mf.json"))["rows"][-1]["date"] == "2026-12-22"
        assert CK.load_strict(str(t / "report_mf.json"))["refused"] == "the original model with the market filter: x"
        assert [r["date"] for r in CK.load_strict(str(t / "log.json"))["rows"]][-2:] == ["2026-12-22", "2026-12-23"]
        # an edited committed row: the runner extends whatever it reads; the add-only check against the committed copy (the
        # commit job's) refuses it
        edited = copy.deepcopy(ml)
        edited["rows"][0]["ret"] += 1e-9
        R.write_log(edited, t / "log_mf.json")
        assert finish_both(d, (curve_doc("2026-12-24"), mf_curve_doc("2026-12-24")), (ok_report("2026-12-24"), mf_ok_report("2026-12-24"))) == 0
        grown = CK.load_strict(str(t / "log_mf.json"))
        assert any("differs from the committed copy" in q for q in CK.check_log(grown, head_log=ml, model=CK.MF_MODEL))
        # the wrong model's report or curve never reaches a log, and no line writes the other's log
        for dd, rr, v_ in ((mf_curve_doc("2026-12-17"), mf_ok_report("2026-12-17"), "d3e1"),
                           (curve_doc("2026-12-17"), ok_report("2026-12-17"), "mf"),
                           (mf_curve_doc("2026-12-17"), ok_report("2026-12-17"), "mf")):
            try:
                R.update_forward_log(None, dd, rr, night("2026-12-17"), "x", variant=v_)
                raise AssertionError("must refuse")
            except R.Refused:
                pass
        try:
            R.update_forward_log(None, mf_curve_doc("2026-12-17"), mf_ok_report("2026-12-17", ran="off"), night("2026-12-17"), "x", variant="mf")
            raise AssertionError("must refuse")
        except R.Refused as e:
            assert "E1 did not run" in str(e)
        with contextlib.redirect_stdout(io.StringIO()):
            assert R.finish(mf_curve_doc("2026-12-17"), mf_ok_report("2026-12-17"), t / "z.json", t / "zr.json", True,
                            night("2026-12-17"), log_out=R.FORWARD_LOG, log_from=t / "log_mf.json", run="x", variant="mf") == 2
    print("t21 the filter's forward log: its own model, add-only; each line written on its own checks, a refused one never blocks the other OK")


def t22_backfilled_rows_on_the_filter_logs_first_run():
    # the filter's line ships after 16 Dec: the original log already has its nightly rows; the filter's first run back-fills
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        t = Path(d)
        for day in ("2026-12-16", "2026-12-17", "2026-12-18"):
            assert finish(d, curve_doc(day), ok_report(day), run="n" + day[-2:]) == 0
        assert finish_both(d, (curve_doc("2026-12-22"), mf_curve_doc("2026-12-22")),
                           (ok_report("2026-12-22"), mf_ok_report("2026-12-22")), run="ship") == 0
        ml = CK.load_strict(str(t / "log_mf.json"))
        assert [r["date"] for r in ml["rows"]] == ["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"]
        assert [r.get("backfilled") for r in ml["rows"]] == [True, True, True, True, None]
        assert all(r["run"] == "ship" and r["history_moved_pct"] == 0.0 for r in ml["rows"])
        bl = CK.load_strict(str(t / "log.json"))
        assert [r.get("backfilled") for r in bl["rows"]] == [None, None, None, True, None]      # 21 Dec missed, then 22 Dec
        assert CK.load_strict(str(t / "report_mf.json"))["forward_log"]["backfilled"] == ["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"]
        assert CK.check_log(ml, model=CK.MF_MODEL) == [] and CK.check_log(bl) == []
        # the flag is part of the row: the next night keeps it (add-only), and the commit check refuses dropping it
        assert finish_both(d, (curve_doc("2026-12-23"), mf_curve_doc("2026-12-23")),
                           (ok_report("2026-12-23"), mf_ok_report("2026-12-23")), run="next") == 0
        ml2 = CK.load_strict(str(t / "log_mf.json"))
        assert ml2["rows"][:5] == ml["rows"] and "backfilled" not in ml2["rows"][5]
        assert CK.check_log(ml2, head_log=ml, model=CK.MF_MODEL) == []
        dropped = copy.deepcopy(ml2)
        dropped["rows"][2].pop("backfilled")
        p = CK.check_log(dropped, head_log=ml, model=CK.MF_MODEL)
        assert any("differs from the committed copy" in q for q in p) and any("not marked backfilled" in q for q in p)
        with contextlib.redirect_stdout(io.StringIO()):
            assert CK.main([str(t / "curve_mf.json"), "--variant", "mf", "--log", str(t / "log_mf.json"), "--today", "2026-12-24"]) == 0
    print("t22 rows a night appends for earlier dates (the filter log's first run, missed nights) carry backfilled: true, kept add-only OK")


def t23_the_command_line_writes_the_line_that_passed():
    # main(): the filter's line refused by the build -> the original model's local files are written, the run exits 2
    with tempfile.TemporaryDirectory(prefix="d3e1-") as d:
        t = Path(d)
        doc, rep = build_mf(d, variants=("d3e1",), e1="off")["d3e1"]
        mrep = dict(R._variant_report(rep, "mf"), refused="the original model with the market filter: the market filter cannot run: x")
        real = R.build_all
        R.build_all = lambda *a, **k: {"d3e1": (doc, rep), "mf": (None, mrep)}
        saved = os.environ.pop("SEC_USER_AGENT", None)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as o:
                code = R.main(["--e1", "off", "--cache-dir", str(t), "--out", str(t / "c.json"), "--report", str(t / "r.json"),
                               "--log", str(t / "d3e1_forward_log.json")])
        finally:
            R.build_all = real
            if saved is not None:
                os.environ["SEC_USER_AGENT"] = saved
        assert code == 2, o.getvalue()
        assert (t / "c.json").exists() and not (t / "c_mf.json").exists()
        assert CK.load_strict(str(t / "r.json"))["refused"] is None
        assert "market filter cannot run: x" in CK.load_strict(str(t / "r_mf.json"))["refused"]
        out = o.getvalue()
        assert "WROTE %s" % (t / "c.json") in out and "REFUSED: the original model with the market filter" in out
        assert "FAILED: the original model with the market filter refused" in out
        assert not (t / "d3e1_forward_log.json").exists() and not (t / "d3e1_mf_forward_log.json").exists()
    print("t23 the command line writes the line that passed and exits 2 for the one refused OK")


if __name__ == "__main__":
    with contextlib.redirect_stderr(io.StringIO()):
        t1_capital_start_and_freeze()
        t2_schema_and_dates()
        t3_the_checker_catches_bad_files()
        t4_no_curve_without_e1()
        t5_stale_or_broken_data_stop_the_run()
        t6_a_warm_night_equals_a_cold_build()
        t7_the_sec_cache()
        t8_offline_isolated_and_clean()
        t9_the_workflow_keeps_its_shape()
        t10_forward_log_first_row()
        t11_forward_log_appends_missed_dates_and_measures_history()
        t12_forward_log_refuses_edits_and_duplicates()
        t13_no_log_row_from_an_e1_off_run()
        t14_the_rule_is_the_live_one()
        t15_no_new_buy_when_below_on_the_decision_bar()
        t16_exits_are_never_gated()
        t17_a_skipped_candidate_frees_the_slot()
        t18_same_run_same_days_and_nothing_else_changes()
        t19_index_data_gates()
        t20_mf_files_schema_and_publish_rules()
        t21_mf_forward_log_is_add_only_and_written_with_the_other()
        t22_backfilled_rows_on_the_filter_logs_first_run()
        t23_the_command_line_writes_the_line_that_passed()
        t24_the_last_settled_us_close()
    print("ALL D3+E1 SHADOW CURVE TESTS PASS")
