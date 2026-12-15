#!/usr/bin/env python3
"""Offline tests for the D3+E1 shadow curve (engine/shadow_d3e1/). From the repo root:

    python engine/shadow_d3e1/test_shadow_curve.py

What must stay true:
  * the file is model_curve/1 exactly: the schema's keys, ascending weekday dates, no NaN, the last point on as_of_bar;
  * it starts on the first US session on or after 2015-05-04 with HK$200,000, while the frozen settings still say HK$222,000:
    the capital is passed in, never written, and nothing frozen has moved;
  * a curve whose E1 did not run (switched off, or SEC out of reach) can never reach data/d3e1_shadow_curve.json;
  * stale or broken data stop the run and nothing is written;
  * a warm night (35-day overlap fetch) gives the same curve as a cold build, across a split and a dividend;
  * the SEC cache asks again only when it must, and falls back to its copy, said out loud, when SEC cannot be asked;
  * the workflow keeps its shape: schedule, pins, cache, least privilege, one file committed with [skip ci], rebase before push;
  * nothing under execution/ reads any of it; no machine path, address or chat-app link in what this adds.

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
        assert rep["forward_log"] == {"added": ["2026-12-16"], "rows": 1, "history_moved_pct": 0.0}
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
            longer["rows"].append(dict(head["rows"][-1], date="2026-12-21", ret=0.001, nav_run=212000.0))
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
    pat = re.compile(r"shadow_d3e1|d3e1_shadow_curve|d3e1_forward_log|d3e1-shadow", re.I)
    hits = []
    for root, _, files in os.walk(REPO / "execution"):
        for f in files:
            p = Path(root) / f
            if "__pycache__" in str(p) or f.startswith("test_"):      # page tests may name the file; the bot's code may not
                continue
            if pat.search(p.read_bytes().decode("utf-8", "replace")):
                hits.append(p.name)
    assert not hits, hits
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
    print("t8 nothing under execution/ reads it; no machine path or link; the only address is the bot identity; checker is stdlib OK")


def t9_the_workflow_keeps_its_shape():
    w = (REPO / ".github" / "workflows" / "d3e1-shadow-curve.yml").read_text(encoding="utf-8")
    assert 'cron: "30 2 * * 2-6"' in w and "workflow_dispatch:" in w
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
    # M1: main only, from main; a push race starts again from origin/main; only the two data files
    assert "if: github.ref == 'refs/heads/main'" in commit_job and "ref: main" in commit_job
    assert "git pull" not in commit_job and "rebase" not in commit_job.replace("rather than rebasing", "")
    loop = commit_job.split("for i in 1 2 3; do", 1)[1]
    assert loop.index("git fetch") < loop.index("git reset --quiet --hard origin/main") < loop.index("check_curve.py") < loop.index("git commit")
    assert "git push origin HEAD:refs/heads/main" in loop and "other files staged" in loop
    adds = re.findall(r"git add (.+)", w)
    assert adds == ["data/d3e1_shadow_curve.json", "data/d3e1_forward_log.json"], adds
    assert commit_job.count("--log-git-path data/d3e1_forward_log.json") == 2
    # M2: nothing the build job sets reaches the commit job's shell; as_of is read from the checked file
    assert "${{ needs." not in commit_job and "steps.run.outputs" not in w
    assert "as_of=$(python3 -I -c" in loop and loop.index("as_of=") < loop.index("git commit")
    # M3: the repo's generic identity, nothing else
    assert 'git config user.name "signals-bot"' in commit_job
    assert re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", w) == ["actions" + "@" + "users.noreply.github.com"]
    assert "[skip ci]" in commit_job and "persist-credentials: false" in build_job
    print("t9 workflow: Tue-Sat 02:30 UTC, pinned, cached per attempt, read-only build, main-only commit of the two data files OK")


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
    print("ALL D3+E1 SHADOW CURVE TESTS PASS")
