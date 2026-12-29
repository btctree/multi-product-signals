#!/usr/bin/env python3
"""Golden tests: the Growth card's model files (engine/growth_sims/growth_log.py, config.py) and their nightly job
(.github/workflows/growth-sims.yml).

Run from this directory:  python test_growth_sims.py

What must stay true:

  * config.START and CAPITAL_HKD are the account's first chart day and its NetLiq that day (data/netliq_history.json).
  * First file: the run's whole series from START, every row logged by that night; the START row is exactly CAPITAL_HKD.
  * ADD-ONLY (owner, 18 Dec 2026): a committed row never changes and is never removed; a night appends only the days after
    the last row, nav_d = last.nav * run[d] / run[last.date]; created_utc never changes.
  * A night with nothing new writes nothing. A run with no value on the last stored day adds nothing and says why.
  * history_moved_pct = ((run[last]/run[START]) / (last.nav/CAPITAL_HKD) - 1) * 100, rounded to 3 decimals.
  * The check refuses duplicates, unsorted rows, NaN, nav <= 0, a wrong key / model / start / capital, a changed or
    removed committed row; stale is a warning only. It runs as `python -I growth_log.py check ...` (stdlib only).
  * The workflow only RESTORES caches (never saves, never cold-builds), holds the write token only in the commit job,
    commits only the three files with [skip ci], retries a push race from the newest main, and stages nothing else. The
    commit step itself is run end to end against a local origin when bash and git are there.

Offline: nothing here reaches the network; every file goes to a temp dir. It only READS data/netliq_history.json and the
workflow files.
"""
import ast
import copy
import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ENGINE = Path(__file__).resolve().parent
REPO = ENGINE.parent
sys.path.insert(0, str(ENGINE))

from growth_sims import config as C            # noqa: E402
from growth_sims import growth_log as G        # noqa: E402

GL_PATH = ENGINE / "growth_sims" / "growth_log.py"
WF = REPO / ".github" / "workflows" / "growth-sims.yml"
CAP = C.CAPITAL_HKD
NOW1 = "2026-07-31T23:10:00Z"
NOW2 = "2026-08-07T23:10:00Z"
NOW3 = "2026-08-14T23:10:00Z"
FILES = ("data/growth_sim_v19.json", "data/growth_sim_d3e1.json", "data/growth_sim_d3e1_mf.json", "data/growth_sim_e.json")


# ------------------------------------------------------------------------------------------------------------ fixtures --
def weekdays(a, b):
    d, out = dt.date.fromisoformat(a), []
    while d <= dt.date.fromisoformat(b):
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def make_run(end, scale=1.0, skip=(), start_before=True):
    """A deterministic run: CAP on START, then small day moves; `scale` multiplies every day after START (a re-run whose
    past moved). Days before START are included (merge drops them)."""
    days = ([d for d in weekdays("2026-07-14", "2026-07-17")] if start_before else []) + weekdays(C.START, end)
    run, v = {}, float(CAP)
    for i, d in enumerate(days):
        if d < C.START:
            run[d] = 99.0 + i                          # anything: must never reach the file
            continue
        if d > C.START:
            v *= 1.0 + 0.004 * (((i * 7) % 5) - 2) / 2.0 + 0.0007
        if d not in skip:
            run[d] = v * (scale if d > C.START else 1.0)
    return run


def first_doc(key="v19", end="2026-07-31", now=NOW1, run_id="101"):
    doc, info = G.merge(None, key, make_run(end), now, run_id, "Test engine on test data.")
    return doc, info


def expect(probs, *needles):
    assert probs, "expected a problem containing %s, got none" % (needles,)
    text = " | ".join(probs)
    for n in needles:
        assert n in text, "expected %r in %s" % (n, text)


def cli(*args, cwd=None):
    r = subprocess.run([sys.executable, "-I", str(GL_PATH)] + [str(a) for a in args], cwd=cwd or tempfile.gettempdir(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    return r.returncode, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def git(cwd, *args):
    r = subprocess.run(["git"] + list(args), cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    assert r.returncode == 0, "git %s: %s" % (" ".join(args), r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8", "replace")


def git_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    git(path, "symbolic-ref", "HEAD", "refs/heads/main")
    git(path, "config", "user.name", "test")
    git(path, "config", "user.email", "")
    git(path, "config", "core.autocrlf", "false")
    git(path, "config", "commit.gpgsign", "false")
    return path


# --------------------------------------------------------------------------------------------------------------- tests --
def t1_config_is_the_account_on_its_first_day():
    nl = json.loads((REPO / "data" / "netliq_history.json").read_text(encoding="utf-8"))
    first = nl["series"][0]
    assert first["d"] == min(r["d"] for r in nl["series"]), "netliq_history is not in date order"
    assert C.START == first["d"] == "2026-07-20", (C.START, first)
    assert C.CAPITAL_HKD == first["nl"] == 208327, (C.CAPITAL_HKD, first)
    assert isinstance(C.CAPITAL_HKD, int) and not isinstance(C.CAPITAL_HKD, bool)
    assert C.SCHEMA == "growth_sim/1"
    assert C.KEYS == ("v19", "d3e1", "d3e1_mf", "e")
    want = {"v19": "V19-Cap30-Live", "d3e1": "D3+E1", "d3e1_mf": "D3+E1 with market filter", "e": "Model E (plain)"}
    for k in C.KEYS:
        s = C.SPECS[k]
        assert s["key"] == k and s["model"] == want[k], s
        assert s["file"] == "growth_sim_%s.json" % k and s["path"] == "data/" + s["file"], s
    assert C.SPEC is C.SPECS and C.STALE_WEEKDAYS == 6
    # the README states the same start and money (docs follow config)
    readme = (ENGINE / "growth_sims" / "README.md").read_text(encoding="utf-8")
    assert C.START in readme and str(C.CAPITAL_HKD) in readme
    print("t1 config START %s and CAPITAL_HKD %s are the first row of netliq_history; three specs OK" % (C.START, CAP))


def t2_first_creation():
    run = make_run("2026-07-31")
    doc, info = G.merge(None, "v19", run, NOW1, "101", "Test engine on test data.")
    want_days = [d for d in sorted(run) if d >= C.START]
    assert [r["date"] for r in doc["rows"]] == want_days, "rows are the run's whole series from START"
    assert doc["rows"][0] == {"date": C.START, "nav": 208327.0, "logged_utc": NOW1, "run": "101"}, doc["rows"][0]
    assert all(r["nav"] == round(run[r["date"]], 2) for r in doc["rows"])
    assert all((r["logged_utc"], r["run"]) == (NOW1, "101") for r in doc["rows"])
    assert doc["created_utc"] == NOW1 and doc["key"] == "v19" and doc["model"] == "V19-Cap30-Live"
    assert doc["start_date"] == C.START and doc["start_capital_hkd"] == CAP and doc["schema"] == C.SCHEMA
    assert doc["last_run"] == {"utc": NOW1, "run": "101", "as_of_bar": "2026-07-31", "added": len(want_days),
                               "history_moved_pct": 0.0, "note": ""}, doc["last_run"]
    assert info["created"] and info["write"] and info["added"] == len(want_days) and info["as_of_bar"] == "2026-07-31"
    assert info["path"] == "data/growth_sim_v19.json" and info["file"] == "growth_sim_v19.json"
    assert G.problems(doc) == [] and G.problems(doc, first=True) == []
    # the same run in every form a runner may hand over gives the same file
    pairs = sorted(run.items())
    for form in (pairs, [list(p) for p in pairs], [{"date": d, "nav": v} for d, v in pairs],
                 [(dt.date.fromisoformat(d), v) for d, v in pairs], [(d + "T00:00:00", v) for d, v in pairs],
                 dict(reversed(pairs))):
        assert G.merge(None, "v19", form, NOW1, "101", "Test engine on test data.")[0] == doc
    # the run's START value may differ from the money only by rounding; the row is the money exactly
    run2 = dict(run)
    run2[C.START] = CAP + 0.004
    assert G.merge(None, "v19", run2, NOW1, "101", "Test engine on test data.")[0]["rows"][0]["nav"] == 208327.0
    # write: atomic, pure JSON, UTF-8, LF, a newline at the end, one row a line; read gives it back
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "growth_sim_v19.json")
        assert G.read(path) is None
        G.write(doc, path)
        raw = open(path, "rb").read()
        assert b"\r" not in raw and raw.endswith(b"}\n") and raw.startswith(b"{\n")
        assert json.loads(raw.decode("utf-8")) == doc and G.read(path) == doc
        assert sum(1 for line in raw.decode("utf-8").splitlines() if line.startswith('  {"date": ')) == len(doc["rows"])
        assert os.listdir(td) == ["growth_sim_v19.json"], os.listdir(td)        # no temp file left behind
        bad = copy.deepcopy(doc)
        bad["rows"][1]["nav"] = -1.0
        try:
            G.write(bad, path)
            raise AssertionError("a bad doc was written")
        except ValueError:
            pass
        assert G.read(path) == doc and os.listdir(td) == ["growth_sim_v19.json"]
    print("t2 first file: %d rows from %s, START row exactly HK$%s, all logged that night; written atomically, LF OK"
          % (len(doc["rows"]), C.START, CAP))


def t3_append_chains_onto_the_stored_line():
    doc1, _ = first_doc()
    last = doc1["rows"][-1]
    run2 = make_run("2026-08-07", scale=1.01)          # tonight's re-run: its past moved up 1%
    doc2, info = G.merge(doc1, "v19", run2, NOW2, "202", "Test engine, second night.")
    n1 = len(doc1["rows"])
    assert doc2["rows"][:n1] == doc1["rows"], "the stored rows never change"
    new = doc2["rows"][n1:]
    assert [r["date"] for r in new] == weekdays("2026-08-03", "2026-08-07")
    x, prev = last["nav"], last["date"]
    for r in new:
        assert r["nav"] == round(last["nav"] * run2[r["date"]] / run2[last["date"]], 2), r
        x *= run2[r["date"]] / run2[prev]                 # the run's own day returns, compounded onto the stored line
        prev = r["date"]
        assert abs(r["nav"] - x) <= 0.006, (r, x)
        assert (r["logged_utc"], r["run"]) == (NOW2, "202")
    want_moved = round(((run2[last["date"]] / run2[C.START]) / (last["nav"] / CAP) - 1) * 100, 3)
    assert doc2["last_run"]["history_moved_pct"] == want_moved == info["history_moved_pct"]
    assert abs(want_moved - 1.0) < 0.001, want_moved     # the 1% move of the past, as information only
    assert doc2["created_utc"] == NOW1, "created_utc is kept"
    assert doc2["method"] == "Test engine, second night."
    assert doc2["last_run"] == {"utc": NOW2, "run": "202", "as_of_bar": "2026-08-07", "added": 5,
                                "history_moved_pct": want_moved, "note": ""}
    assert info["write"] and not info["created"] and info["added"] == 5 and info["last_date"] == "2026-08-07"
    assert G.problems(doc2, committed=doc1) == []
    # a third night: the second night's rows stay as they were, whatever the run says about them now
    run3 = make_run("2026-08-14", scale=0.97)
    doc3, info3 = G.merge(doc2, "v19", run3, NOW3, "303", "Test engine, third night.")
    assert doc3["rows"][:len(doc2["rows"])] == doc2["rows"] and info3["added"] == 5
    assert doc3["created_utc"] == NOW1 and G.problems(doc3, committed=doc2) == []
    assert doc3["last_run"]["history_moved_pct"] < -2.9, doc3["last_run"]
    # a gap in the run (a weekend, a holiday) is just a day with no row: the next day joins on the last stored row
    run4 = make_run("2026-08-21", skip=("2026-08-17",))
    doc4, _ = G.merge(doc3, "v19", run4, "2026-08-21T23:10:00Z", "404", "Test engine.")
    got = [r["date"] for r in doc4["rows"][len(doc3["rows"]):]]
    assert got == ["2026-08-18", "2026-08-19", "2026-08-20", "2026-08-21"], got
    assert G.problems(doc4, committed=doc3) == []
    print("t3 append: 5 new rows chained on the stored line, stored rows unchanged, history moved %+.3f%%, created kept OK"
          % want_moved)


def t4_a_night_with_nothing_new():
    doc1, _ = first_doc()
    for end in ("2026-07-31", "2026-07-29"):
        same, info = G.merge(doc1, "v19", make_run(end, scale=1.02), NOW2, "202", "Test engine.")
        assert same == doc1 and same is not doc1, "nothing new: the stored file, unchanged"
        assert not info["write"] and info["added"] == 0 and "not after the last stored day" in info["note"], info
    # the moved figure is still worked out for the log when the run has the last stored day
    _, info = G.merge(doc1, "v19", make_run("2026-07-31", scale=1.02), NOW2, "202", "Test engine.")
    assert abs(info["history_moved_pct"] - 2.0) < 0.001, info
    print("t4 a night with nothing new: write False, the stored file unchanged OK")


def t5_a_run_without_the_last_stored_day():
    doc1, _ = first_doc()
    run = make_run("2026-08-07", skip=("2026-07-31",))
    doc2, info = G.merge(doc1, "v19", run, NOW2, "202", "Test engine.")
    assert doc2["rows"] == doc1["rows"], "nothing is added"
    assert info["write"] and info["added"] == 0 and info["history_moved_pct"] is None
    lr = doc2["last_run"]
    assert lr["added"] == 0 and lr["as_of_bar"] == "2026-08-07" and lr["history_moved_pct"] == 0.0 and lr["utc"] == NOW2
    assert "2026-07-31" in lr["note"] and "nothing was added" in lr["note"], lr
    assert doc2["created_utc"] == NOW1 and G.problems(doc2, committed=doc1) == []
    # the same run end without that day again: the note is already there, so nothing is written (no commit each night)
    again, info2 = G.merge(doc2, "v19", run, "2026-08-08T04:15:00Z", "250", "Test engine.")
    assert again == doc2 and not info2["write"] and "already says" in info2["note"], info2
    # a later run end still without that day: the note is written again with the new end
    doc2b, info2b = G.merge(doc2, "v19", make_run("2026-08-10", skip=("2026-07-31",)), "2026-08-10T23:10:00Z", "260", "T.")
    assert info2b["write"] and doc2b["last_run"]["as_of_bar"] == "2026-08-10" and doc2b["rows"] == doc1["rows"]
    assert G.problems(doc2b, committed=doc2) == []
    # the next full run joins on the stored last row as usual
    run3 = make_run("2026-08-14")
    doc3, info3 = G.merge(doc2, "v19", run3, NOW3, "303", "Test engine.")
    assert info3["added"] == 10 and doc3["last_run"]["note"] == "" and G.problems(doc3, committed=doc2) == []
    print("t5 a run without the last stored day adds nothing and says why in last_run.note OK")


def t6_committed_rows_never_change():
    doc1, _ = first_doc()
    doc2, _ = G.merge(doc1, "v19", make_run("2026-08-07"), NOW2, "202", "Test engine.")
    assert G.problems(doc2, committed=doc1) == [] and G.problems(doc1, committed=doc1) == []

    def bad(change, *needles):
        d = copy.deepcopy(doc2)
        change(d)
        expect(G.problems(d, committed=doc1), *needles)

    def nav(d):
        d["rows"][3]["nav"] = round(d["rows"][3]["nav"] + 0.01, 2)
    bad(nav, "row 3", "differs from the committed copy")
    bad(lambda d: d["rows"].pop(2), "differs from the committed copy")
    bad(lambda d: d["rows"].__setitem__(slice(0, len(doc1["rows"])), d["rows"][:len(doc1["rows"]) - 1]) or None,
        "differs from the committed copy")
    bad(lambda d: d["rows"][1].__setitem__("logged_utc", NOW2), "differs from the committed copy")
    bad(lambda d: d.__setitem__("created_utc", NOW2), "created_utc changed")
    bad(lambda d: d["last_run"].__setitem__("added", 4), "last_run.added")
    # rows removed from the end, back to fewer than committed
    short = copy.deepcopy(doc1)
    short["rows"] = short["rows"][:-2]
    short["last_run"]["as_of_bar"] = short["rows"][-1]["date"]
    short["last_run"]["added"] = len(short["rows"])
    expect(G.problems(short, committed=doc1), "rows were removed")
    # rows added without a new last_run
    d = copy.deepcopy(doc1)
    d["rows"].append({"date": "2026-08-03", "nav": 1.0, "logged_utc": NOW1, "run": "101"})
    d["last_run"] = copy.deepcopy(doc1["last_run"])
    expect(G.problems(d, committed=doc1), "rows were added without a new last_run")
    # an older run cannot replace a newer committed one
    d = copy.deepcopy(doc2)
    for r in d["rows"][len(doc1["rows"]):]:
        r["logged_utc"] = "2026-07-31T23:20:00Z"
    d["last_run"]["utc"] = "2026-07-31T23:20:00Z"
    newer = copy.deepcopy(doc1)
    newer["last_run"] = dict(newer["last_run"], utc="2026-08-01T00:00:00Z", run="999")
    expect(G.problems(d, committed=newer), "older than the committed copy")
    print("t6 a changed, removed or re-logged committed row, or a changed created_utc, is refused OK")


def t7_bad_files_are_refused():
    doc, _ = first_doc()
    assert G.problems(doc) == []
    n = len(doc["rows"])

    def bad(change, *needles):
        d = copy.deepcopy(doc)
        change(d)
        expect(G.problems(d), *needles)

    def setrow(i, k, v):
        return lambda d: d["rows"][i].__setitem__(k, v)
    bad(lambda d: d["rows"].insert(3, copy.deepcopy(d["rows"][3])), "strictly ascending")              # duplicate
    bad(lambda d: d["rows"].__setitem__(slice(2, 4), [d["rows"][3], d["rows"][2]]), "strictly ascending")  # unsorted
    bad(setrow(2, "nav", float("nan")), "finite number above 0")
    bad(setrow(2, "nav", float("inf")), "finite number above 0")
    bad(setrow(2, "nav", 0.0), "finite number above 0")
    bad(setrow(2, "nav", -5.0), "finite number above 0")
    bad(setrow(2, "nav", "210000"), "finite number above 0")
    bad(setrow(2, "nav", True), "finite number above 0")
    bad(setrow(2, "nav", 210000.123), "rounded to 2 decimals")
    bad(setrow(2, "date", "2026-7-22"), "bad date")
    bad(setrow(2, "logged_utc", "2026-07-31 23:10:00"), "logged_utc")
    bad(setrow(2, "run", ""), "run is empty")
    bad(lambda d: d["rows"][2].__setitem__("extra", 1), "exactly the keys")
    bad(lambda d: d.__setitem__("key", "spy"), "key 'spy'")
    bad(lambda d: d.__setitem__("model", "D3+E1"), "model is 'D3+E1'")
    bad(lambda d: d.__setitem__("start_date", "2026-07-21"), "start_date")
    bad(lambda d: d.__setitem__("start_capital_hkd", 200000), "start_capital_hkd")
    bad(lambda d: d.__setitem__("start_capital_hkd", True), "start_capital_hkd")
    bad(setrow(0, "nav", 200000.0), "the first row")
    bad(lambda d: d["rows"].pop(0), "the first row")
    bad(lambda d: d.__setitem__("schema", "growth_sim/2"), "schema")
    bad(lambda d: d.__setitem__("extra", 1), "keys differ")
    bad(lambda d: d.pop("method"), "keys differ")
    bad(lambda d: d.__setitem__("method", " "), "method is empty")
    bad(lambda d: d.__setitem__("created_utc", "2026-07-31"), "created_utc")
    bad(lambda d: d.__setitem__("rows", []), "non-empty list")
    bad(lambda d: d["last_run"].__setitem__("history_moved_pct", 0.0001), "rounded to 3 decimals")
    bad(lambda d: d["last_run"].__setitem__("history_moved_pct", float("nan")), "history_moved_pct")
    bad(lambda d: d["last_run"].__setitem__("note", "why"), "has a note")
    bad(lambda d: d["last_run"].__setitem__("as_of_bar", "2026-07-30"), "as_of_bar")
    bad(lambda d: d["last_run"].__setitem__("added", n + 1), "last_run.added")
    bad(lambda d: d["last_run"].__setitem__("run", "999"), "not logged by the run in last_run")
    bad(lambda d: d["last_run"].pop("note"), "last_run does not have exactly the keys")

    def future(d):                                     # a row dated after the night it was logged
        d["rows"][-1]["date"] = "2026-08-03"
        d["last_run"]["as_of_bar"] = "2026-08-03"
    bad(future, "dated after the night it was logged")

    def nothing_added_without_note(d):
        d["last_run"].update(added=0, as_of_bar="2026-08-01")
    bad(nothing_added_without_note, "no note saying why")
    # a first file is one night's whole series
    d2, _ = G.merge(doc, "v19", make_run("2026-08-07"), NOW2, "202", "Test engine.")
    expect(G.problems(d2, first=True), "first file")
    # strict reading: NaN, Infinity and a byte-order mark are refused
    for text in ('{"a": NaN}', '{"a": Infinity}', '\ufeff{"a": 1}'):
        try:
            G.loads(text.encode("utf-8"))
            raise AssertionError("read %r" % text)
        except ValueError:
            pass
    print("t7 duplicates, unsorted, NaN, nav <= 0, unrounded, wrong key/model/start/capital and the rest are refused OK")


def t8_merge_refuses_a_bad_run():
    doc, _ = first_doc()
    good = make_run("2026-08-07")

    def refused(*args, needle=""):
        try:
            G.merge(*args)
        except ValueError as e:
            assert needle in str(e), (needle, str(e))
            return
        raise AssertionError("merge took %r" % (args[1:3],))
    refused(None, "spy", good, NOW1, "1", "m", needle="unknown key")
    refused(None, "v19", good, "2026-07-31 23:10", "1", "m", needle="now_utc")
    refused(None, "v19", good, NOW1, " ", "m", needle="run id")
    refused(None, "v19", good, NOW1, "1", " ", needle="method")
    refused(None, "v19", {d: v for d, v in good.items() if d != C.START}, NOW1, "1", "m", needle="no value on " + C.START)
    refused(None, "v19", dict(good, **{C.START: 200000.0}), NOW1, "1", "m", needle="not the starting money")
    refused(None, "v19", dict(good, **{"2026-07-22": float("nan")}), NOW1, "1", "m", needle="finite number above 0")
    refused(None, "v19", dict(good, **{"2026-07-22": 0}), NOW1, "1", "m", needle="finite number above 0")
    refused(None, "v19", dict(good, **{"2026-07-22": -3.0}), NOW1, "1", "m", needle="finite number above 0")
    refused(None, "v19", dict(good, **{"2026-07-22": None}), NOW1, "1", "m", needle="not a number")
    refused(None, "v19", sorted(good.items()) + [("2026-07-22", 1.0)], NOW1, "1", "m", needle="twice")
    refused(None, "v19", [("2026-07-22 16:00:00", 1.0)], NOW1, "1", "m", needle="not a day")
    refused(None, "v19", [], NOW1, "1", "m", needle="no value on")
    refused(None, "v19", {"2026-07-20": CAP, "2026-08-10": CAP}, NOW1, "1", "m", needle="dated after the night")
    tampered = copy.deepcopy(doc)
    tampered["rows"][2]["nav"] = -1.0
    refused(tampered, "v19", good, NOW2, "2", "m", needle="stored file fails its own checks")
    other, _ = first_doc(key="d3e1")
    refused(other, "v19", good, NOW2, "2", "m", needle="is for 'd3e1'")
    refused(doc, "v19", good, "2026-07-30T00:00:00Z", "2", "m", needle="fails its checks")       # a run older than stored
    print("t8 merge refuses an unknown key, a run without the START money, NaN/0/negative/duplicate days, a bad stored file OK")


def t9_the_moved_figure_and_weekday_count():
    # (run[last]/run[START]) / (last.nav/CAP) - 1, in %, 3 decimals
    assert G.history_moved_pct(200000.0, 222200.0, CAP * 1.1) == 1.0
    assert G.history_moved_pct(CAP, CAP * 1.1, CAP * 1.1) == 0.0
    assert json.dumps(G.history_moved_pct(CAP, CAP * 0.9, CAP * 0.9)) == "0.0"          # never -0.0
    got = G.history_moved_pct(208327.0, 215000.0, 214000.0)
    assert got == round((215000.0 / 214000.0 - 1) * 100, 3) == 0.467, got
    D = dt.date.fromisoformat
    assert G.weekdays_after(D("2026-07-31"), D("2026-07-31")) == 0
    assert G.weekdays_after(D("2026-07-31"), D("2026-08-02")) == 0           # Fri -> Sun
    assert G.weekdays_after(D("2026-07-31"), D("2026-08-10")) == 6
    assert G.weekdays_after(D("2026-07-31"), D("2026-08-11")) == 7
    print("t9 history_moved_pct is the contract's formula, rounded to 3 decimals; weekday count OK")


def t10_stale_is_a_warning_only():
    doc, _ = first_doc()                                    # last row 2026-07-31 (a Friday), run that night
    late, _ = first_doc(now="2026-08-11T23:10:00Z")         # the same rows from a run 7 weekdays later
    assert G.problems(late) == [] and G.warnings(doc) == []
    w = G.warnings(late)
    assert len(w) == 1 and w[0].startswith("stale:") and "7 weekdays" in w[0], w
    assert G.warnings(doc, today=dt.date(2026, 8, 10)) == [] and len(G.warnings(doc, today=dt.date(2026, 8, 11))) == 1
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "late.json")
        with open(p, "wb") as h:
            h.write(G.dumps(late).encode("utf-8"))
        rc, out = cli("check", p)
        assert rc == 0 and "WARNING stale" in out and "OK v19" in out, out
    print("t10 a last row more than 6 weekdays behind its run is a WARNING, exit 0 OK")


def t11_the_check_command():
    doc1, _ = first_doc()
    doc2, _ = G.merge(doc1, "v19", make_run("2026-08-07"), NOW2, "202", "Test engine.")
    with tempfile.TemporaryDirectory() as td:
        f1, f2, missing = (os.path.join(td, n) for n in ("one.json", "two.json", "none.json"))
        G.write(doc1, f1)
        G.write(doc2, f2)
        rc, out = cli("check", f1)
        assert rc == 0 and out.startswith("OK v19 (V19-Cap30-Live): 10 rows 2026-07-20 to 2026-07-31"), out
        rc, out = cli("check", f1, "--head", missing)
        assert rc == 0 and "first file" in out, out
        rc, out = cli("check", f2, "--head", missing)
        assert rc == 1 and "PROBLEM a first file" in out, out
        rc, out = cli("check", f2, "--head", f1, "--key", "v19")
        assert rc == 0 and "5 new" in out, out
        rc, out = cli("check", f2, "--key", "d3e1")
        assert rc == 1 and "PROBLEM key is 'v19', not 'd3e1'" in out, out
        changed = copy.deepcopy(doc2)
        changed["rows"][4]["nav"] = round(changed["rows"][4]["nav"] * 1.01, 2)
        f3 = os.path.join(td, "three.json")
        G.write(changed, f3)                                # fine alone ...
        rc, out = cli("check", f3, "--head", f1)            # ... refused against the committed copy
        assert rc == 1 and "row 4" in out and "differs from the committed copy" in out, out
        crlf = os.path.join(td, "crlf.json")
        with open(crlf, "wb") as h:
            h.write(G.dumps(doc1).replace("\n", "\r\n").encode("utf-8"))
        rc, out = cli("check", crlf)
        assert rc == 1 and "CR line ends" in out, out
        nan = os.path.join(td, "nan.json")
        with open(nan, "wb") as h:
            h.write(G.dumps(doc1).replace('"history_moved_pct": 0.0', '"history_moved_pct": NaN').encode("utf-8"))
        rc, out = cli("check", nan)
        assert rc == 1 and "PROBLEM cannot read" in out and "non-finite" in out, out
        rc, out = cli("check", missing)
        assert rc == 1 and "PROBLEM cannot read" in out, out
        rc, out = cli("check", f1, "--git-path", "x", "--head", f1)
        assert rc == 2, out
        # summary: keys grouped by their last day, in the card's order, newest day first
        d3, _ = first_doc(key="d3e1")
        mf, _ = first_doc(key="d3e1_mf")
        p3, pm = os.path.join(td, "d3.json"), os.path.join(td, "mf.json")
        G.write(d3, p3)
        G.write(mf, pm)
        rc, out = cli("summary", pm, f2, p3)
        assert rc == 0 and out.strip() == "v19 to 2026-08-07; d3e1 d3e1_mf to 2026-07-31", out

        # --git-path: the copy committed at git HEAD of the repo the command runs in
        if not shutil.which("git"):
            print("t11 SKIP the --git-path part: no git")
        else:
            repo = git_repo(Path(td) / "repo")
            (repo / "data").mkdir()
            G.write(doc1, str(repo / "data" / "growth_sim_v19.json"))
            git(repo, "add", "data/growth_sim_v19.json")
            git(repo, "commit", "-q", "-m", "first")
            rc, out = cli("check", f2, "--git-path", "data/growth_sim_v19.json", cwd=repo)
            assert rc == 0 and "5 new" in out, out
            rc, out = cli("check", f1, "--git-path", "data/growth_sim_v19.json", cwd=repo)
            assert rc == 0 and "0 new" in out, out                       # the committed file itself: nothing new
            rc, out = cli("check", f3, "--git-path", "data/growth_sim_v19.json", cwd=repo)
            assert rc == 1 and "differs from the committed copy" in out, out
            rc, out = cli("check", f2, "--git-path", "data/growth_sim_d3e1.json", cwd=repo)
            assert rc == 1 and "is not this key's file data/growth_sim_v19.json" in out, out
            rc, out = cli("check", p3, "--git-path", "data/growth_sim_d3e1.json", cwd=repo)
            assert rc == 0 and "first file" in out, out                  # no copy at HEAD: the first file
            d3b, _ = G.merge(d3, "d3e1", make_run("2026-08-07"), NOW2, "202", "Test engine.")
            p3b = os.path.join(td, "d3b.json")
            G.write(d3b, p3b)
            rc, out = cli("check", p3b, "--git-path", "data/growth_sim_d3e1.json", cwd=repo)
            assert rc == 1 and "a first file must be one night's whole series" in out, out
            rc, out = cli("check", f2, "--git-path", "data/growth_sim_v19.json", cwd=td)   # not a repo: refused
            assert rc == 1 and "cannot read the committed copy" in out, out
    print("t11 python -I growth_log.py check: OK / PROBLEM / first file / --head / --git-path / CR / NaN / summary OK")


def t12_importable_both_ways_and_stdlib_only():
    # as a package module (the runners) and as a top-level module loaded by path (python -I finds config.py by path)
    assert G.C is C, "the package import uses growth_sims.config"
    spec = importlib.util.spec_from_file_location("growth_log_alone", str(GL_PATH))
    alone = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(alone)
    assert alone.C is not C and alone.C.START == C.START and alone.C.CAPITAL_HKD == CAP and alone.C.KEYS == C.KEYS
    doc, _ = first_doc()
    assert alone.problems(doc) == [] and alone.dumps(doc) == G.dumps(doc)
    # standard library only (the commit job installs nothing): every import of growth_log.py and config.py
    allowed = {"argparse", "copy", "datetime", "json", "math", "os", "re", "subprocess", "sys", "tempfile", "importlib"}
    for f in (GL_PATH, ENGINE / "growth_sims" / "config.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [] if node.level else [(node.module or "").split(".")[0]]
            else:
                continue
            assert set(names) <= allowed, (f.name, names)
    assert (ENGINE / "growth_sims" / "__init__.py").read_text(encoding="utf-8").strip() == ""
    print("t12 importable as growth_sims.growth_log and alone by path; standard library only OK")


def _wf_text():
    return WF.read_text(encoding="utf-8")


def _jobs(text):
    """{job name: its block of text, comment lines left out} for the jobs: section (two-space indented names)."""
    lines = text.splitlines()
    start = lines.index("jobs:")
    jobs, cur = {}, None
    for line in lines[start + 1:]:
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            cur = m.group(1)
            jobs[cur] = []
        elif cur is not None and not line.lstrip().startswith("#"):
            jobs[cur].append(line)
    return {k: "\n".join(v) for k, v in jobs.items()}


def _commit_script(text):
    """The commit step's shell script, dedented."""
    lines = text.splitlines()
    i = next(k for k, l in enumerate(lines) if "- name: Check, commit and push the files" in l)
    assert lines[i + 1].strip() == "run: |", lines[i + 1]
    body = []
    for l in lines[i + 2:]:
        if l.strip() and len(l) - len(l.lstrip()) <= len(lines[i + 1]) - len(lines[i + 1].lstrip()):
            break
        body.append(l)
    ind = min(len(l) - len(l.lstrip()) for l in body if l.strip())
    return "\n".join(l[ind:] for l in body) + "\n"


def t13_the_workflow_text():
    text = _wf_text()
    assert text.startswith("name: Growth sims (models from 20 Jul)\n"), text[:60]
    # triggers: after the two model jobs (by their real names), a release of this folder or the workflow, by hand, backstop
    names = []
    for f in ("v19-target-book.yml", "d3e1-shadow-curve.yml"):
        first = (REPO / ".github" / "workflows" / f).read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("name: "), first
        names.append(first[len("name: "):].strip())
    assert names == ["V19 target book", "D3+E1 shadow curve (original model)"], names
    # GitHub reads these as patterns (+ * ? ! [ ] special; a backslash makes the next character literal): each must be
    # its job's name with every special character escaped, or it never matches (the D3+E1 job's "+", 21 Dec 2026)
    line = next(l for l in text.splitlines() if l.startswith("    workflows: "))
    assert line == "    workflows: [\"V19 target book\", 'D3\\+E1 shadow curve (original model)']", line
    items = re.findall(r'"([^"]*)"|\'([^\']*)\'', line[len("    workflows: "):])
    pats = [a or b for a, b in items]

    def gh_literal(name):
        return "".join("\\" + ch if ch in "\\*?+![]" else ch for ch in name)

    assert pats == [gh_literal(n) for n in names], (pats, [gh_literal(n) for n in names])
    for pat, name in zip(pats, names):
        unescaped = re.sub(r"\\(.)", r"\1", pat)
        assert unescaped == name and not re.search(r"(?<!\\)[*?+!\[\]]", pat), pat
    assert "    types: [completed]\n    branches: [main]" in text
    assert '    paths: ["engine/growth_sims/**", ".github/workflows/growth-sims.yml"]' in text
    assert "  workflow_dispatch:\n" in text and '    - cron: "15 4 * * 2-6"' in text
    assert "\nconcurrency:\n  group: growth-sims\n  cancel-in-progress: false\n" in text
    assert "\npermissions:\n  contents: read\n" in text
    # restore-only caches: never saved, never built from nothing
    assert "actions/cache/save" not in text and "actions/cache@" not in text
    assert text.count("actions/cache/restore@v4") == 2
    assert "            v19-cache-v2-\n" in text and "            d3e1-shadow-\n" in text
    for m in re.finditer(r"^\s+key: (.+)$", text, re.M):
        assert m.group(1).startswith("growth-sims-restore-only-"), m.group(0)          # a key that never exists
    for bad in ("cold", "save-always", "lookup-only", "cache/save"):
        assert bad not in text.lower(), bad
    assert "no V19 price cache yet" in text and "no D3+E1 cache yet" in text
    jobs = _jobs(text)
    assert set(jobs) == {"v19", "d3e1", "commit"}, set(jobs)
    # the write token only in the commit job
    assert text.count("contents: write") == 1 and "contents: write" in jobs["commit"]
    for j in ("v19", "d3e1"):
        b = jobs[j]
        assert "permissions:\n      contents: read" in b and "persist-credentials: false" in b and "ref: main" in b, j
        assert "timeout-minutes: 60" in b and "runs-on: ubuntu-latest" in b, j
        assert "if-no-files-found: ignore" in b and '--out-dir "$RUNNER_TEMP/out"' in b and "git " not in b, j
    assert "--require-hashes --only-binary=:all: -r engine/v19_runtime/requirements-v19.txt" in jobs["v19"]
    assert "path: engine/v19_runtime/cache" in jobs["v19"] and "name: growth-v19" in jobs["v19"]
    assert "engine/growth_sims/run_v19_growth.py" in jobs["v19"]
    d3 = (REPO / ".github" / "workflows" / "d3e1-shadow-curve.yml").read_text(encoding="utf-8")
    pins = re.search(r'pip install --quiet --no-deps .+', d3).group(0)
    assert pins in jobs["d3e1"], "the D3+E1 job's own pinned install line"
    assert "path: ~/.cache/d3e1-shadow" in jobs["d3e1"] and "name: growth-d3e1" in jobs["d3e1"]
    assert "SEC_USER_AGENT: ${{ secrets.SEC_USER_AGENT }}" in jobs["d3e1"]
    assert "engine/growth_sims/run_d3e1_growth.py" in jobs["d3e1"] and "--e1 on" in jobs["d3e1"]
    assert re.findall(r"secrets\.\w+", text) == ["secrets.SEC_USER_AGENT"], "no other secret"
    # the commit job: main only, after the builds even when one failed, nothing installed, artifacts may be missing
    c = jobs["commit"]
    assert "needs: [v19, d3e1]" in c and "if: ${{ !cancelled() && github.ref == 'refs/heads/main' }}" in c
    assert "pip install" not in c and "setup-python" not in c
    assert c.count("continue-on-error: true") == 2 and "name: growth-v19" in c and "name: growth-d3e1" in c
    assert "-type l" in c and "Refuse links in the hand-over" in c
    s = _commit_script(text)
    for f in FILES:
        assert s.count(f) == 2, (f, "named in both guards")                 # staged guard + commit guard
    assert "for key in v19 d3e1 d3e1_mf e; do" in s and 'dst="data/growth_sim_${key}.json"' in s
    assert 'python3 -I engine/growth_sims/growth_log.py check "$src" --key "$key" --git-path "$dst"' in s
    assert '-m "growth sims: ${what} [skip ci]"' in s and "growth_log.py summary $(git diff --cached --name-only)" in s
    # the push retry loop: 3 tries, each from the newest main, never a rebase
    assert "for i in 1 2 3; do" in s and "git fetch --quiet --depth 1 origin +refs/heads/main:refs/remotes/origin/main" in s
    assert "git reset --quiet --hard origin/main" in s and "if git push origin HEAD:refs/heads/main; then pushed=yes; break; fi" in s
    assert "sleep 10" in s and "could not push after 3 tries" in s and "git rebase" not in text and "git pull" not in text
    # it never stages other files: one git add, of $dst only; nothing broad; anything else staged or committed is refused
    adds = re.findall(r"git add[^\n]*", text)
    assert adds == ['git add "$dst"'], adds
    assert re.findall(r'\bdst=[^\n]*', text) == ['dst="data/growth_sim_${key}.json"']
    for broad in ("git add -A", "git add .", "git add -u", "git add --all", "commit -a", "commit -am", "git rm", "git mv"):
        assert broad not in text, broad
    assert "other files staged" in s and "the commit touches" in s and "git diff --name-only HEAD~1 HEAD" in s
    # it touches no other workflow and writes nothing into data/ but the three files
    assert ".github/workflows/" not in text.replace(".github/workflows/growth-sims.yml", "")
    assert re.findall(r'\bcp [^\n]*', text) == ['cp "$src" "$dst"']
    print("t13 workflow: restore-only caches, write token only in commit, the three files, [skip ci], push retry, "
          "nothing else staged OK")


def _git_bash():
    if os.name != "nt":
        return shutil.which("bash")
    g = shutil.which("git")
    if not g:
        return None
    root = Path(g).resolve()
    for cand in (root.parents[1] / "bin" / "bash.exe", root.parents[2] / "bin" / "bash.exe"):
        if cand.exists():
            return str(cand)
    return None


def t14_the_commit_step_end_to_end():
    bash = _git_bash()
    if not bash or not shutil.which("git"):
        print("t14 SKIP: no bash and git here (the commit step is still checked as text in t13)")
        return
    script = _commit_script(_wf_text())
    fwd = lambda p: str(p).replace("\\", "/")
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        origin = td / "origin.git"
        git(td, "init", "-q", "--bare", str(origin))
        git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
        seed = git_repo(td / "seed")
        (seed / "engine" / "growth_sims").mkdir(parents=True)
        for n in ("__init__.py", "config.py", "growth_log.py"):
            shutil.copy(str(ENGINE / "growth_sims" / n), str(seed / "engine" / "growth_sims" / n))
        (seed / "data").mkdir()
        (seed / "data" / "other.json").write_text("{}\n", encoding="utf-8")
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "seed")
        url = "file:///" + fwd(origin).lstrip("/")
        git(seed, "remote", "add", "origin", url)
        git(seed, "push", "-q", "origin", "main")
        work = td / "work"
        git(td, "clone", "-q", "--depth", "1", "--branch", "main", url, str(work))
        git(work, "config", "core.autocrlf", "false")
        git(work, "config", "commit.gpgsign", "false")
        shim = td / "shim"
        shim.mkdir()
        (shim / "python3").write_bytes(('#!/bin/sh\nexec "%s" "$@"\n' % fwd(sys.executable)).encode("utf-8"))
        os.chmod(str(shim / "python3"), 0o755)
        (td / "step.sh").write_bytes(script.encode("utf-8"))                 # LF: bash would read a CR as part of a word
        rt = td / "rt"
        env = dict(os.environ)
        env.pop("GITHUB_ACTIONS", None)
        env["RUNNER_TEMP"] = fwd(rt)
        env["PATH"] = str(shim) + os.pathsep + env.get("PATH", "")

        def night(files):
            shutil.rmtree(str(rt), ignore_errors=True)
            for sub, doc in files:
                G.write(doc, str(rt / "in" / sub / ("growth_sim_%s.json" % doc["key"])))
            r = subprocess.run([bash, fwd(td / "step.sh")], cwd=str(work), env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=300)
            return r.returncode, r.stdout.decode("utf-8", "replace")

        def origin_log():
            return git(origin, "log", "--format=%s", "main").splitlines()

        def at_origin(path):
            r = subprocess.run(["git", "show", "main:" + path], cwd=str(origin), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return G.loads(r.stdout) if r.returncode == 0 else None

        v1, _ = first_doc("v19")
        rc, out = night([("v19", v1)])
        assert rc == 0, out
        assert origin_log()[0] == "growth sims: v19 to 2026-07-31 [skip ci]", origin_log()
        assert at_origin("data/growth_sim_v19.json") == v1
        assert git(origin, "show", "--name-only", "--format=", "main").split() == ["data/growth_sim_v19.json"]

        # night 2: a tampered v19 file is refused (loudly) while the two D3+E1 lines are committed
        v2, _ = G.merge(v1, "v19", make_run("2026-08-07"), NOW2, "202", "Test engine.")
        v2bad = copy.deepcopy(v2)
        v2bad["rows"][3]["nav"] = round(v2bad["rows"][3]["nav"] + 1, 2)
        d1, _ = first_doc("d3e1")
        m1, _ = first_doc("d3e1_mf")
        e1, _ = first_doc("e")
        rc, out = night([("v19", v2bad), ("d3e1", d1), ("d3e1", m1), ("d3e1", e1)])
        assert rc == 1 and "::error::v19: refused by the check" in out and "not committed tonight: v19" in out, out
        assert origin_log()[0] == "growth sims: d3e1 d3e1_mf e to 2026-07-31 [skip ci]", origin_log()
        assert at_origin("data/growth_sim_v19.json") == v1 and at_origin("data/growth_sim_d3e1.json") == d1
        assert at_origin("data/growth_sim_d3e1_mf.json") == m1 and at_origin("data/growth_sim_e.json") == e1
        assert sorted(git(origin, "show", "--name-only", "--format=", "main").split()) == \
            ["data/growth_sim_d3e1.json", "data/growth_sim_d3e1_mf.json", "data/growth_sim_e.json"]

        # night 3: nothing handed over (a night with nothing new): no commit, green
        n = len(origin_log())
        rc, out = night([])
        assert rc == 0 and "nothing new to commit" in out and len(origin_log()) == n, out

        # night 4: v19 appended, the D3+E1 file handed over unchanged: only v19 is committed, named alone
        rc, out = night([("v19", v2), ("d3e1", d1)])
        assert rc == 0, out
        assert origin_log()[0] == "growth sims: v19 to 2026-08-07 [skip ci]" and len(origin_log()) == n + 1, origin_log()
        assert at_origin("data/growth_sim_v19.json") == v2
        assert at_origin("data/other.json") == {}, "nothing else touched"
    print("t14 the commit step, run with bash against a local origin: a refused line held back alone, no-op night, "
          "only the three files, [skip ci] OK")


def t15_no_private_data_in_what_this_adds():
    # (this file holds the pattern itself, so it is not scanned)
    bad = re.compile(r"[A-Za-z]:[\\/]Users|/Users/|/home/|claude\.ai|\b\d{1,3}(?:\.\d{1,3}){3}\b"
                     r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[a-z]{2,}")
    for p in (ENGINE / "growth_sims" / "__init__.py", ENGINE / "growth_sims" / "config.py", GL_PATH,
              ENGINE / "growth_sims" / "README.md", WF):
        m = bad.search(p.read_text(encoding="utf-8"))
        assert not m, (p.name, m.group(0))
    print("t15 no machine paths, addresses or links in the files this adds OK")


def t16_never_past_a_close_the_model_job_published():
    """A model's own nightly job commits its output only after all its data checks pass, but its cache can be saved on a
    night it refused. So a line's default end is capped at the as_of_bar of that committed output (config.PUBLISHED):
    a refused close is never added, because an added day can never be corrected."""
    assert set(C.PUBLISHED) == set(C.KEYS)
    assert C.PUBLISHED["v19"] == ("data/v19_target_book.json",)
    assert C.PUBLISHED["d3e1"] == ("data/d3e1_shadow_curve.json",)
    assert C.PUBLISHED["d3e1_mf"] == ("data/d3e1_mf_shadow_curve.json",)
    assert C.PUBLISHED["e"] == ("data/d3e1_shadow_curve.json",)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        a, b = td / "a.json", td / "b.json"
        a.write_text(json.dumps({"as_of_bar": "2026-12-18", "series": [1, 2]}), encoding="utf-8")
        b.write_text(json.dumps({"as_of_bar": "2026-12-17"}), encoding="utf-8")
        assert G.published_close([a]) == "2026-12-18"
        assert G.published_close([a, b]) == "2026-12-17", "the smallest of the files given"
        for bad, why in (({"as_of_bar": "18 Dec"}, "no valid as_of_bar"), ({"x": 1}, "no valid as_of_bar"),
                         ([1, 2], "no valid as_of_bar"), ({"as_of_bar": None}, "no valid as_of_bar")):
            b.write_text(json.dumps(bad), encoding="utf-8")
            try:
                G.published_close([a, b])
                raise AssertionError("accepted %r" % (bad,))
            except ValueError as e:
                assert why in str(e), e
        b.write_text('{"as_of_bar": "2026-12-17", "v": NaN}', encoding="utf-8")
        for paths in ([a, b], [a, td / "missing.json"], []):
            try:
                G.published_close(paths)
                raise AssertionError("accepted %r" % (paths,))
            except ValueError:
                pass
    # the real committed files (when this checkout has them) give a date
    have = [REPO / C.PUBLISHED[k][0] for k in C.KEYS if (REPO / C.PUBLISHED[k][0]).exists()]
    for p in have:
        assert G._date(G.published_close([p])), p
    # both runners use it for their default end, refuse when it cannot be read, and the job never passes --end
    d3 = (ENGINE / "growth_sims" / "run_d3e1_growth.py").read_text(encoding="utf-8")
    v19 = (ENGINE / "growth_sims" / "run_v19_growth.py").read_text(encoding="utf-8")
    for src in (d3, v19):
        assert "GL.published_close(" in src and "CFG.PUBLISHED[" in src and "--published-dir" in src
    assert "return 2" in v19[v19.index("GL.published_close("):][:400], "an unreadable book must refuse"
    # D3+E1: each line capped at ITS OWN curve (one file per published_close call), refused alone when it cannot be read,
    # and the simulator run once per distinct end, so a refused market-filter curve never holds back the plain line
    call = d3[d3.index("GL.published_close("):][:200]
    assert "CFG.PUBLISHED[KEY_OF[v]]" in call and "for v in variants" not in call, call
    assert 'early[v] = "the D3+E1 job\'s committed curve' in d3
    assert "groups.setdefault(ends[v], []).append(v)" in d3 and "variants=tuple(rsc_group)" in d3 and "end=e_end" in d3
    assert "if published and str(published) < end:" in d3 and "end = str(published)" in d3
    assert "if published < cut:" in v19 and "cut = published" in v19
    assert "--end" not in WF.read_text(encoding="utf-8"), "the nightly job must use the capped default end"
    # every method text a runner can write fits the page whole (the card cuts only past 800 characters, at a word)
    import importlib
    RD = importlib.import_module("growth_sims.run_d3e1_growth")
    RV = importlib.import_module("growth_sims.run_v19_growth")
    texts = [RD.method_text(v, e1) for v in ("d3e1", "mf", "e") for e1 in (True, False)]
    texts += [RV.method_text(src) for src in ("the frozen audited ETF/FX files", "the ETF/FX files that job downloaded",
                                              "the given ETF/FX files")]
    assert max(len(t) for t in texts) <= 600, max(len(t) for t in texts)
    assert "100-day market filter" in RD.method_text("mf", True) and "market filter" not in RD.method_text("d3e1", True)
    assert "plain Model E" in RD.method_text("e", True) and "no D3 breakouts" in RD.method_text("e", True)
    page = (REPO / "docs" / "index.html").read_text(encoding="utf-8")
    assert "if(method.length>800)" in page and "slice(0,400)" not in page
    print("t16 a line's default end never passes the as_of_bar its model's own job committed (the smallest of "
          "the files asked for); a missing or bad file refuses; the job passes no --end OK")


if __name__ == "__main__":
    t1_config_is_the_account_on_its_first_day()
    t2_first_creation()
    t3_append_chains_onto_the_stored_line()
    t4_a_night_with_nothing_new()
    t5_a_run_without_the_last_stored_day()
    t6_committed_rows_never_change()
    t7_bad_files_are_refused()
    t8_merge_refuses_a_bad_run()
    t9_the_moved_figure_and_weekday_count()
    t10_stale_is_a_warning_only()
    t11_the_check_command()
    t12_importable_both_ways_and_stdlib_only()
    t13_the_workflow_text()
    t14_the_commit_step_end_to_end()
    t15_no_private_data_in_what_this_adds()
    t16_never_past_a_close_the_model_job_published()
    print("ALL GROWTH-SIMS TESTS PASS")
