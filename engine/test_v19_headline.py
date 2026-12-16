#!/usr/bin/env python3
"""V19's header figures: data/v19_headline.json and build_dashboard.v19_headline.

Run from this directory:  python test_v19_headline.py

In V19 mode the dashboard's header shows V19-Cap30-Live's AUDITED backtest (owner's decision
15 Dec 2026): win rate, growth a year 28.06%, worst fall -13.91%, 990 names, called a backtest
on today's stock list. The figures are copied once, with their source in words, from the V19
audit pack of 14 Dec 2026; no build recomputes them. What must stay true:
  * the committed file gives exactly 42.5% / 28.06% / -13.91% / 990 names, and its win rate is
    the one its own counts give (246 of 579 closed trades);
  * anything malformed gives None - the build then publishes no V19 figures and the page shows
    dashes - and never raises;
  * the file names its source and the win rate's definition in words, with no private path;
  * the build publishes it as data.json "headline_v19" beside the unchanged "headline".
"""
import io
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import build_dashboard as B                         # noqa: E402

FILE = HERE.parent / "data" / "v19_headline.json"


def t1_the_committed_figures():
    h = json.loads(FILE.read_text(encoding="utf-8"))
    out = B.v19_headline(h)
    assert out is not None, "the committed file is refused"
    assert (out["win"], out["cagr"], out["maxdd"], out["universe"]) == \
        ("42.5%", "28.06%", "-13.91%", "990 names"), out
    assert out["basis"] == "backtest on today's stock list" and out["model"] == "V19-Cap30-Live"
    assert (out["wins"], out["trades"]) == (246, 579) and out["window"] == ["2015-05-04", "2026-12-11"]
    assert round(100.0 * 246 / 579, 1) == 42.5
    # the same run the target book carries as audited
    book = json.loads((HERE.parent / "data" / "v19_target_book.json").read_text(encoding="utf-8"))
    aud = book["audit_parity"]["audited"]
    assert (aud["cagr_pct"], aud["max_dd_pct"], aud["trades_n"]) == (28.06, -13.91, 579), aud
    assert h["end_hkd"] == aud["end_hkd"] and h["window"][1] == aud["as_of_bar"]
    print("t1 the committed file: 42.5% (246 of 579), 28.06%, -13.91%, 990 names, the audited run OK")


def t2_malformed_is_none():
    h = json.loads(FILE.read_text(encoding="utf-8"))
    bad = [None, [], "x", dict(h, schema="v19_headline/0"), dict(h, win_pct=43.0),
           dict(h, wins=0), dict(h, trades=0), dict(h, wins=600), dict(h, max_dd_pct=13.91),
           dict(h, cagr_pct=-1), dict(h, cagr_pct=float("nan")), dict(h, win_pct="42.5%"),
           dict(h, basis="backtest"), dict(h, window=["2015-05-04"]), dict(h, window=["x", "y"]),
           dict(h, universe_names=0), {k: v for k, v in h.items() if k != "cagr_pct"}]
    for b in bad:
        assert B.v19_headline(b) is None, b if not isinstance(b, dict) else {
            k: b.get(k) for k in ("schema", "win_pct", "wins", "trades", "cagr_pct", "max_dd_pct")}
    print("t2 every malformed file gives None, nothing raises OK")


def t3_source_in_words():
    h = json.loads(FILE.read_text(encoding="utf-8"))
    txt = json.dumps(h)
    for s in ("audit pack", "14 Dec 2026", "246", "579"):
        assert s in h["source"] or s in h["win_definition"], s
    assert "above zero" in h["win_definition"] and "fees" in h["win_definition"]
    for bad in (":/", ":\\\\", "Users", "OneDrive", "Desktop", ".gemini", "IB KEY", "@"):
        assert bad not in txt, "a private path or address in the file: %r" % bad
    print("t3 the source and the win rate's definition are in words, with no private path OK")


def t4_the_build_publishes_it():
    src = (HERE / "build_dashboard.py").read_text(encoding="utf-8")
    assert '"headline": headline,' in src and '"headline_v19": headline_v19,' in src
    assert 'v19_headline(load_json(DATA_DIR / "v19_headline.json", None))' in src
    i = src.index('"headline_v19": headline_v19,')
    assert src.index("payload = {") < i, "headline_v19 is not in data.json"
    print("t4 the build publishes headline_v19 beside the unchanged headline OK")


def t5_the_live_model_hint():
    """data.json "live_model": the build's copy of the bot's config.live_model, which only
    decides whether the page waits for the live file instead of flashing D3+E1."""
    h = B.live_model_hint
    assert h({"config": {"live_model": "V19"}}) == "V19"
    for s in ({"config": {"live_model": "D3E1"}}, {"config": {"live_model": "v19"}},
              {"config": {"live_model": "V19 "}}, {"config": {}}, {"config": None}, {}, None, [], "x"):
        assert h(s) == "D3E1", s
    # 16 Dec 2026: the switch file stands in until the bot's own config carries a live_model ...
    sw = {"live_model": "V19", "switched_utc": "2026-12-16T02:26:00Z"}
    assert h({"config": {"at": "2026-12-15 23:35 UTC"}}, sw) == "V19"
    assert h({}, sw) == "V19" and h(None, sw) == "V19"
    for bad in ({"live_model": "v19"}, {"live_model": 1}, {}, None, ["V19"]):
        assert h({"config": {}}, bad) == "D3E1", bad
    # ... the bot's own word from a run after the file wins; the file committed after the bot's
    # run wins (a later switch or a rollback is never hidden by an old bot value); one parse for
    # the bot's "2026-12-16 10:00 UTC" and the file's ISO moment
    assert h({"config": {"live_model": "D3E1", "at": "2026-12-16 10:00 UTC"}}, sw) == "D3E1"
    assert h({"config": {"live_model": "D3E1", "at": "2026-12-15 23:35 UTC"}}, sw) == "V19"
    assert h({"config": {"live_model": "V19", "at": "2026-12-16 10:00 UTC"}},
             {"live_model": "D3E1", "switched_utc": "2026-12-17T09:00:00Z"}) == "D3E1"
    assert h({"config": {"live_model": "V19", "at": "2026-12-16 10:00 UTC"}}, {"live_model": "D3E1"}) == "V19"
    assert h({"config": {"live_model": "D3E1"}}, sw) == "V19", "no run time: the switch file is the newer word"
    assert B._utc("2026-12-16 23:35 UTC") == B._utc("2026-12-16T23:35:00Z") and B._utc("junk") is None
    # the committed file is read safely
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="mps-switch-"))
    (d / "bad.json").write_text("{not json", encoding="utf-8")
    assert B.switch_file(d / "bad.json") is None and B.switch_file(d / "none.json") is None
    assert B.switch_file(HERE.parent / "data" / "live_model.json")["live_model"] in ("V19", "D3E1")
    src = (HERE / "build_dashboard.py").read_text(encoding="utf-8")
    assert '"live_model": live_model_hint(bot_state, switch_file(DATA_DIR / "live_model.json")),' in src
    print("t5 the build's live-model copy: the bot's own word when its config has one, else "
          "data/live_model.json; exactly 'V19' is V19, anything else D3E1, never raises OK")


if __name__ == "__main__":
    t1_the_committed_figures()
    t2_malformed_is_none()
    t3_source_in_words()
    t4_the_build_publishes_it()
    t5_the_live_model_hint()
    print("ALL V19 HEADLINE TESTS PASS")
