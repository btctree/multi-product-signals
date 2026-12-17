#!/usr/bin/env python3
"""The VM-only records go public sanitized, and History keeps every row.

Run from this directory:  python test_records_mirror.py

Owner's approval, 16 Dec 2026 (records_mirror.py). Locked down here:
  * sanitize(): a planted IBKR account id (U, DU, F, glued to other text too),
    tokens (key=value - quoted as in a Python repr or JSON, camelCase or
    hyphenated - a key named like a secret, Authorization Basic/Bearer,
    GitHub, Telegram also in its API URL, JWTs bare, glued or unsigned (t11),
    long opaque, hex), session ids,
    e-mail, IPv4 (ending a sentence too)/IPv6, cloud and own hostnames and
    /root never reach a committed copy - and ordinary rows (prices, times,
    cOIDs, IB's question text, symbols) come through unchanged; a ticker that
    spells a secret's name (IP) stays a holding in the state copy (t9);
  * the three files: add-only and deduplicated (a re-publish adds nothing, a
    sliding 100-row window adds only the new rows, identical rows are kept
    apart, a bad line stays as it is), the state copy rewritten only on change,
    the sources never written, publish() never raising; overlapping publishers
    never drop each other's lines (t10);
  * both publishers write them and commit them with their own commit, the
    activity ledger taking the FULL list while bot_state.json keeps 100;
  * a failed orders-ledger write is logged and alerted ONCE a day, and the
    order goes out exactly as it does with a working ledger - same requests,
    same answer, same refusal;
  * nothing that places orders can reach records_mirror, nor it them;
  * the page's History reads the ledger (>100 rows, a "Show older" button,
    the live rows the ledger copy lacks, fills matched on old rows), falls back
    to bot_state's rows, never refetch-loops, and its Tax tab and CSV are the
    same with or without it;
  * the committed data/activity_ledger.jsonl is well formed and holds every
    row of the committed data/bot_state.json up to the seed's end (2026-12-14:
    a later row a publisher without this file put in bot_state.json is added
    by the first publish that has it, so it is not checked here).
Nothing touches /root, the repo's data/ (read only) or the network.
"""
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("IB_BACKEND", "web")
import testenv                                     # noqa: E402
_TMP = testenv.isolate("mps-records-")
os.environ.pop("EXCLUDED_CASH", None)

import alerts                                      # noqa: E402
import ib_bot                                      # noqa: E402
import ib_orders                                   # noqa: E402
import ib_web                                      # noqa: E402
import records_mirror as rm                        # noqa: E402
testenv.assert_isolated()

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PAGE = ROOT / "docs" / "index.html"
ib_bot.log = lambda *a, **k: None

# ---- what must never be published -------------------------------------------
ACCT, PAPER, FA = "U7123456", "DU7654321", "F8765432"
# Made-up values, assembled at run time so no token-shaped literal sits in this
# public file for a secret scanner to trip on.
_P = "Zk3pQ9vX2mT7wR4yB8nL1cF6hJ0dS5gA3"
TOKEN = _P + "eK9uP2q"                                          # 40 chars, letters + digits
HEXSEC = "".join("9f2c4e6a8b0d1f3e"[::-1] + "5a7c9b1d3f5e7a9c")   # 32 hex
GHPAT = "g" + "hp_" + "a1B2c3D4e5F6g7H8i9J0" + "k1L2m3N4o5P6q7R8"
TG = "1234" + "56789:AAH" + _P[:30]
IP4, IP4B = "10.0.0.12", "192.168.44.201"
IP6, IP6B = "2001:db8:85a3:0:0:8a2e:370:7334", "fe80::1ff:fe23:4567:890a"
EMAIL = "owner.name+bot@example.com"
CLOUD_HOST = "instance-20260101-1234.subnet1.vcn1.oraclevcn.com"
PASSWORD, SESSION = "hunter2-correct-horse", "sess-77aa88bb99cc"
# The gaps review 2026-12-17 found, each planted the way it would arrive. All
# made up, short enough that only the rule under test can catch them.
Q_SESSION, Q_TOKEN = "fake" + "5e55a1b2c3", "zz9Q" + "fake7k2"   # quoted, Python repr (ib_orders' raw)
IP_END = ".".join(("10", "20", "30", "40"))                     # an IP that ends a sentence
GLUED = "U8" + "123457"                                         # an id glued to text, never learned
BASIC = "dXNlcjpm" + "YWtlcGFzcw"                               # base64 of "user:fakepass"
CAMEL = {"sessionToken": "fakeST" + "01x", "accessToken": "fakeAT" + "02x",
         "refreshToken": "fakeRT" + "03x", "x-api-key": "fakeXK" + "04x"}
SECRETS = (ACCT, PAPER, FA, TOKEN, HEXSEC, GHPAT, TG, IP4, IP4B, IP6, IP6B, EMAIL,
           CLOUD_HOST, PASSWORD, SESSION, "/root/", "oraclevcn",
           Q_SESSION, Q_TOKEN, IP_END, GLUED, BASIC) + tuple(CAMEL.values())


def planted_text():
    return ("POST iserver/account/%s/orders failed (paper %s, advisor %s) "
            "oauth_token=%s Authorization: Bearer %s pat %s tg %s hex %s from %s / %s "
            "v6 %s and %s mail %s host %s session_id=%s password: %s file /root/oauth/oauth.env"
            % (ACCT, PAPER, FA, TOKEN, TOKEN, GHPAT, TG, HEXSEC, IP4, IP4B, IP6, IP6B,
               EMAIL, CLOUD_HOST, SESSION, PASSWORD)
            + " raw [{'order_id': '1234567890', 'session': '%s', 'token': '%s'}]"
              % (Q_SESSION, Q_TOKEN)
            + " POST https://api.telegram.org/bot%s/sendMessage failed" % TG
            + " connect refused from %s. Retry" % IP_END
            + " flex query %s_main.xml" % GLUED
            + " Authorization: Basic %s==" % BASIC
            + " sessionToken=%s {\"accessToken\": \"%s\"} refreshToken: %s x-api-key: %s"
              % tuple(CAMEL[k] for k in ("sessionToken", "accessToken", "refreshToken",
                                         "x-api-key")))


def assert_no_secrets(text, where):
    for s in SECRETS:
        assert s not in text, "%s leaked into %s" % (s, where)
    acct = re.search(r"(?<![A-Za-z0-9])(?:DU|U|DF|F)\d{5,}", text)
    assert not acct, (where, acct)
    host = socket.gethostname()
    if len(host) >= 6 and host.lower() != "localhost":
        assert host not in text, "this machine's hostname leaked into %s" % where


# ---- ordinary content must come through as it is -------------------------------
NORMAL_ROWS = [
    {"time": "2026-09-13 23:35 UTC", "action": "BUY", "qty": 33, "symbol": "BAYN",
     "limit": 48.4108, "ccy": "EUR", "reason": "entry signal, score 61", "status": "sent",
     "error": ""},
    {"time": "2026-12-14 23:35 UTC", "action": "SELL", "qty": 200.0, "symbol": "3697",
     "limit": "MKT-open", "ccy": "JPY", "reason": "trailing stop 1153.69", "status": "sent",
     "error": ""},
    {"time": "2026-09-04 23:35 UTC", "action": "FX SELL", "qty": 1847, "symbol": "USD.JPY",
     "limit": "MKT", "ccy": "JPY", "reason": "fund 7272.T", "status": "REJECTED",
     "error": "<h4>Market Order Confirmation</h4> POST iserver/account/U***/orders failed: "
              "IBKR returned 400 Bad Request: no bridge.", "shadow": "US below 100d",
     "shadow_ks": True},
    {"time": "2026-10-24 07:00 UTC", "action": "ADOPT", "qty": 4, "symbol": "BRK.B",
     "limit": "", "ccy": "USD", "reason": "your own IB buy, now managed by the bot: cut-loss "
     "481.29, entry 485.04 (2026-10-23)", "status": "notice", "error": ""},
]
NORMAL_ORDER = {"ts": "2026-12-15T23:35:12.123456+00:00", "event": "declined",
                "coid": "mps-123456789-B-20261215233512", "question_id":
                "0093d5b7-1c2d-4e5f-8a9b-0c1d2e3f4a5b", "message":
                ["<h4>Price Percentage Constraint</h4>The order price 25.13 is 3.2% above "
                 "the last price 24.35."], "replies": [], "raw": "[{'order_id': '1234567890', "
                "'order_status': 'PreSubmitted', 'encrypt_message': '1'}]"}


def t1_sanitize_strips_secrets_and_keeps_rows():
    txt = planted_text()
    out = rm.clean_text(txt)
    assert_no_secrets(out, "clean_text")
    assert "iserver/account/U***/orders failed" in out, out
    assert "~/oauth/oauth.env" in out and "[ip]" in out and "[email]" in out, out
    assert "Bearer [removed]" in out and "oauth_token=[removed]" in out, out
    assert "session_id=[removed]" in out and "password: [removed]" in out, out
    # review 2026-12-17: the label quoted (a Python repr, JSON) or camelCase,
    # Telegram's API URL, an IP ending a sentence, an id glued to text, Basic auth
    for piece in ("'session': '[removed]'", "'token': '[removed]'",
                  "/bot[removed]/sendMessage", "from [ip]. Retry", "query U***_main.xml",
                  "Authorization: Basic [removed]", "sessionToken=[removed]",
                  '{"accessToken": "[removed]"}', "refreshToken: [removed]",
                  "x-api-key: [removed]"):
        assert piece in out, (piece, out)
    # ...and without ib_web in the process (publish_web before it loads it, or
    # an id it never learned): records_mirror's own rules catch every one
    real_web = sys.modules.get("ib_web")
    try:
        sys.modules["ib_web"] = None
        assert_no_secrets(rm.clean_text(txt), "clean_text without ib_web")
    finally:
        sys.modules["ib_web"] = real_web
    keyed = rm.sanitize(dict(CAMEL, Authorization="Basic %s==" % BASIC, IPAddress=IP_END,
                             apiKey="k", client_secret="s"))
    assert set(keyed.values()) == {rm.REMOVED}, keyed
    # values under secret-named keys go, whatever they look like; nested too
    doc = rm.sanitize({"map": {"BAYN": "BAYN.DE"}, "account": "anything", "accountId": 5,
                       "oauth": {"access_token": "short", "consumer_key": "MULTIPROD",
                                 "Password": "x", "host": "vm", "ip": "1.2.3.4",
                                 "email": "a", "session": {"id": 1}},
                       "pos": {"AAPL": {"entry": 101.5, "stop": 95.25, "entry_date": "2026-12-01",
                                        "hw": 110, "model": "V19", "v19_stop": 96}},
                       "rows": [txt, 7, None, True, 1.5], ACCT: "key that is an id"})
    blob = json.dumps(doc)
    assert_no_secrets(blob, "sanitize")
    for k in ("account", "accountId"):
        assert doc[k] == rm.REMOVED, doc
    for k in ("access_token", "consumer_key", "Password", "host", "ip", "email", "session"):
        assert doc["oauth"][k] == rm.REMOVED, (k, doc["oauth"])
    assert "MULTIPROD" not in blob
    assert doc["map"] == {"BAYN": "BAYN.DE"}
    assert doc["pos"]["AAPL"] == {"entry": 101.5, "stop": 95.25, "entry_date": "2026-12-01",
                                  "hw": 110, "model": "V19", "v19_stop": 96}, doc["pos"]
    assert doc["rows"][1:] == [7, None, True, 1.5] and "U***" in doc
    # this machine's own name is blanked where it is long enough to be one
    host = socket.gethostname()
    if len(host) >= 6:
        assert host not in rm.clean_text("ssh to %s failed" % host)
    # ordinary rows, IB question text, cOIDs, UUIDs, prices, times: unchanged
    for r in NORMAL_ROWS + [NORMAL_ORDER]:
        assert rm.sanitize(r) == r, (r, rm.sanitize(r))
    for keep in ("SELL 4 U @ MKT", "U1234", "7272.T", "USD.HKD", "fund 3042.HK",
                 "trailing stop 1153.69", "2026-12-16T23:25:00Z", "price 1.2.3", "12:00:00",
                 "a1b2c3d4", "rooted /rooted/x", "IB_BACKEND=web", "IP", "BUY 10 IP",
                 "Basic Materials", "token bucket", "session closed", "version " + ".".join("12345"),
                 "3.2% above the last price 24.35.", ".".join(("10", "20", "30")), "U" + "1234_x"):
        assert rm.clean_text(keep) == keep, (keep, rm.clean_text(keep))
    # never raises, whatever it is given
    class Weird:
        def __str__(self):
            raise ValueError("no")
    assert rm.clean_text(Weird()) == "" and rm.sanitize(Weird()) in ("", rm.REMOVED)
    print("t1 sanitize: planted account ids, tokens, IPs, hosts, mail, /root all stripped; "
          "real rows unchanged OK")


# ---- the three files -------------------------------------------------------------
def act_row(i, **kw):
    r = {"time": "2026-%02d-%02d %02d:35 UTC" % (8 + i // 250, 1 + (i // 10) % 28, i % 10),
         "action": "BUY" if i % 2 else "SELL", "qty": i + 1, "symbol": "S%03d" % i,
         "limit": round(10 + i * 0.37, 4), "ccy": "USD", "reason": "row %d" % i,
         "status": "sent", "error": ""}
    r.update(kw)
    return r


def order_rows():
    return [
        {"ts": "2026-12-15T23:35:00.100000+00:00", "event": "submit",
         "coid": "mps-1001-B-20261215233500", "conid": 1001, "side": "BUY", "qty": 5.0,
         "type": "LMT", "limit": 25.13, "tif": "DAY"},
        dict(NORMAL_ORDER, message=[planted_text()]),
        {"ts": "2026-12-15T23:35:03.300000+00:00", "event": "submitted",
         "coid": "mps-1001-B-20261215233500", "order_id": "1234567890",
         "replies": [{"id": "0093d5b7-1c2d-4e5f-8a9b-0c1d2e3f4a5b", "confirmed": True,
                      "message": ["account %s at %s" % (ACCT, IP4)]}],
         "raw": "[{'order_id': '1234567890', 'acct': '%s', 'token': '%s'}]" % (ACCT, TOKEN),
         "session": SESSION, "account": ACCT},
    ]


def state_doc():
    return {"map": {"BAYN": "BAYN.DE", "3697": "3697.T"},
            "pos": {"BAYN.DE": {"entry": 48.41, "hw": 52.1, "stop": 45.0,
                                "entry_date": "2026-09-14"}},
            "_peak_netliq": 251234.0, "_kill_peak_since": "2026-10-23",
            "_v19_pending": {"TBF": {"ib": "TBF", "conid": 12345678, "qty": 266,
                                     "at": "2026-12-16 23:35", "stop": 24.1}},
            "_v19_whatif": {"TBF": {"day": "2026-12-16", "ok": False,
                                    "error": "account %s not permitted from %s" % (ACCT, IP4)}},
            "_unpublished_activity": [act_row(900, error=planted_text())],
            "_oauth_cache": {"access_token": TOKEN, "host": CLOUD_HOST}}


def make_repo():
    repo = Path(tempfile.mkdtemp(prefix="repo-", dir=str(_TMP)))
    (repo / "data").mkdir()
    (repo / "execution").mkdir()
    return repo


def write_jsonl(path, rows, extra=""):
    Path(path).write_text("".join(json.dumps(r) + "\n" for r in rows) + extra, encoding="utf-8")


def read_jsonl(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def t2_publish_writes_sanitized_add_only_copies():
    repo = make_repo()
    src = _TMP / "orders_src.jsonl"
    write_jsonl(src, order_rows())
    sp = repo / "execution" / "state.json"
    sp.write_text(json.dumps(state_doc(), indent=1), encoding="utf-8")
    acts = [act_row(i) for i in range(150)]
    acts[3]["error"] = planted_text()
    acts += [dict(act_row(200), symbol="USD.JPY", action="FX SELL")] * 3      # three identical
    src_bytes, state_bytes = src.read_bytes(), sp.read_bytes()
    logs = []
    got = rm.publish(repo, activity=acts, orders_src=str(src), log=logs.append)
    assert got == [rm.ORDERS_MIRROR, rm.STATE_MIRROR, rm.ACTIVITY_LEDGER], got
    for p in got:
        assert_no_secrets((repo / p).read_text(encoding="utf-8"), p)
    assert src.read_bytes() == src_bytes and sp.read_bytes() == state_bytes, "a source was written"
    orders, ledger = read_jsonl(repo / rm.ORDERS_MIRROR), read_jsonl(repo / rm.ACTIVITY_LEDGER)
    assert len(orders) == 3 and len(ledger) == 153, (len(orders), len(ledger))
    assert [o["event"] for o in orders] == ["submit", "declined", "submitted"]
    assert orders[2]["session"] == rm.REMOVED and orders[2]["account"] == rm.REMOVED
    assert orders[2]["order_id"] == "1234567890" and orders[0]["conid"] == 1001
    assert len({o["id"] for o in orders}) == 3 and len({l["id"] for l in ledger}) == 153
    assert [l["id"] for l in ledger[-3:]] == [ledger[-3]["id"], ledger[-3]["id"] + "-1",
                                              ledger[-3]["id"] + "-2"], ledger[-3:]
    assert {k: v for k, v in ledger[0].items() if k != "id"} == act_row(0)
    st = json.loads((repo / rm.STATE_MIRROR).read_text(encoding="utf-8"))
    assert st["state"]["pos"] == state_doc()["pos"] and st["state"]["_peak_netliq"] == 251234.0
    assert st["state"]["_oauth_cache"]["access_token"] == rm.REMOVED
    assert any("activity ledger: 153 new row(s)" in l for l in logs), logs
    before = {p: (repo / p).read_bytes() for p in got}
    # a second publish of the same records changes nothing at all
    assert rm.publish(repo, activity=acts, orders_src=str(src), log=logs.append) == got
    assert {p: (repo / p).read_bytes() for p in got} == before, "a re-publish rewrote a file"
    # the window slides: the first 60 rows drop out of bot_state, 10 new arrive;
    # two orders-ledger lines arrive, one half-written. Only the new lines are
    # added, at the end; every old byte stays where it was.
    acts2 = acts[60:] + [act_row(300 + i) for i in range(10)]
    with open(str(src), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": "2026-12-16T23:35:00+00:00", "event": "submit",
                            "coid": "mps-2002-S-20261216233500", "conid": 2002, "side": "SELL",
                            "qty": 3.0, "type": "MKT", "limit": None, "tif": "DAY"}) + "\n")
        f.write('{"ts": "2026-12-16T23:35:01+00:00", "event": "subm')
    rm.publish(repo, activity=acts2, orders_src=str(src), log=logs.append)
    for p in (rm.ORDERS_MIRROR, rm.ACTIVITY_LEDGER):
        assert (repo / p).read_bytes().startswith(before[p]), "%s was not add-only" % p
    assert len(read_jsonl(repo / rm.ACTIVITY_LEDGER)) == 163
    assert len(read_jsonl(repo / rm.ORDERS_MIRROR)) == 4
    assert any("1 new line(s), 1 unreadable line(s) skipped" in l for l in logs), logs
    assert (repo / rm.STATE_MIRROR).read_bytes() == before[rm.STATE_MIRROR], "unchanged state rewritten"
    # a damaged line in a ledger is kept as it is, and does not stop new lines
    with open(str(repo / rm.ACTIVITY_LEDGER), "a", encoding="utf-8") as f:
        f.write("{not json\n")
    rm.publish(repo, activity=acts2 + [act_row(400)], orders_src=str(src), log=logs.append)
    text = (repo / rm.ACTIVITY_LEDGER).read_text(encoding="utf-8")
    assert "{not json\n" in text and text.count('"symbol": "S400"') == 1
    # the state changes: its copy follows; a re-publish of the old rows adds nothing
    doc = state_doc()
    doc["pos"]["BAYN.DE"]["stop"] = 47.5
    sp.write_text(json.dumps(doc), encoding="utf-8")
    rm.publish(repo, activity=acts, orders_src=str(src), log=logs.append)
    st = json.loads((repo / rm.STATE_MIRROR).read_text(encoding="utf-8"))
    assert st["state"]["pos"]["BAYN.DE"]["stop"] == 47.5
    assert len(read_jsonl_ok(repo / rm.ACTIVITY_LEDGER)) == 164
    assert not list((repo / "data").glob("*.tmp*")), "a temp file was left behind"
    print("t2 publish: sanitized copies, add-only and deduplicated (re-publish, sliding window, "
          "identical rows, half-written and bad lines), state copied on change, sources "
          "untouched OK")


def read_jsonl_ok(path):
    out = []
    for l in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(l))
        except ValueError:
            pass
    return out


def t3_publish_never_raises():
    def boom(*a, **k):
        raise RuntimeError("log is broken")
    repo = make_repo()
    (repo / "execution" / "state.json").write_text("{torn", encoding="utf-8")
    (repo / "data" / "activity_ledger.jsonl").mkdir()          # unwritable: a directory
    src = _TMP / "orders_dir_src"
    src.mkdir(exist_ok=True)                                     # a directory, not a file
    got = rm.publish(repo, activity=[act_row(1)], orders_src=str(src), log=boom)
    assert got == [], got
    assert rm.publish(object(), activity=None, log=boom) == []
    assert rm.publish(repo / "nowhere", activity=[act_row(1)], orders_src=None, log=boom) \
        in ([], [rm.ACTIVITY_LEDGER])
    # no sources at all: nothing is created
    empty = make_repo()
    assert rm.publish(empty, activity=[], orders_src=str(_TMP / "missing.jsonl")) == []
    assert not any((empty / p).exists() for p in rm.PATHS)
    # the orders source defaults to ib_orders' own ledger path, never a /root literal here
    assert rm.orders_ledger_path() == ib_orders.ORDERS_LEDGER
    print("t3 publish never raises (torn state, unwritable ledger, broken log, missing "
          "sources) OK")


# ---- both publishers ---------------------------------------------------------------
class Done:
    returncode, stdout, stderr = 0, "", ""


class AV:
    def __init__(self, tag, value, currency):
        self.tag, self.value, self.currency = tag, value, currency


class PubIB:
    def positions(self):
        return []

    def accountValues(self):
        return [AV("NetLiquidation", "100000", "HKD"), AV("CashBalance", "10", "HKD")]


def t4_both_publishers_write_and_commit_them():
    import fills_capture
    import flex_dividends as fd
    import publish_web
    import uk_cgt
    prev = [act_row(i) for i in range(100)]
    # publish_web: the hourly publisher
    repo = make_repo()
    (repo / "execution" / "state.json").write_text(json.dumps(state_doc()), encoding="utf-8")
    (repo / "data" / "bot_state.json").write_text(json.dumps({"activity": prev}), encoding="utf-8")
    write_jsonl(ib_orders.ORDERS_LEDGER, order_rows())
    calls = []

    def run(cmd, *a, **k):
        calls.append(list(cmd))
        return Done()
    old = (publish_web.STATE, publish_web.DATA, publish_web.REPO, ib_web.snapshot,
           subprocess.run, publish_web.sys.argv)
    try:
        publish_web.STATE = repo / "execution" / "state.json"
        publish_web.DATA, publish_web.REPO = repo / "data", repo
        ib_web.snapshot = lambda: {"positions": [], "netliq": 100000.0, "cash": {"HKD": 10.0}}
        subprocess.run = run
        publish_web.sys.argv = ["publish_web.py"]
        assert publish_web.main() == 0
    finally:
        (publish_web.STATE, publish_web.DATA, publish_web.REPO, ib_web.snapshot,
         subprocess.run, publish_web.sys.argv) = old
    add = next(c for c in calls if "add" in c)
    for p in rm.PATHS:
        assert p in add, (p, add)
        assert_no_secrets((repo / p).read_text(encoding="utf-8"), "publish_web " + p)
    assert len(read_jsonl(repo / rm.ACTIVITY_LEDGER)) == 100
    assert "ib_orders" not in [m.split(".")[0] for m in _imports(HERE / "publish_web.py")]
    # ib_bot.publish_state: the trading run - 100 rows published before, 30 placed now
    repo = make_repo()
    (repo / "execution" / "state.json").write_text(json.dumps(state_doc()), encoding="utf-8")
    (repo / "data" / "bot_state.json").write_text(json.dumps({"activity": prev}), encoding="utf-8")
    calls[:] = []
    ib_bot.PLACED[:] = [act_row(500 + i) for i in range(30)]
    old = (ib_bot.__file__, subprocess.run, fills_capture.capture,
           fd.capture_if_configured, uk_cgt.build_report)
    try:
        ib_bot.__file__ = str(repo / "execution" / "ib_bot.py")
        subprocess.run = run
        fills_capture.capture = lambda *a, **k: 0
        fd.capture_if_configured = lambda *a, **k: 0
        uk_cgt.build_report = lambda *a, **k: None
        ib_bot.publish_state(PubIB(), {"map": {}, "pos": {}}, 100000.0)
    finally:
        (ib_bot.__file__, subprocess.run, fills_capture.capture,
         fd.capture_if_configured, uk_cgt.build_report) = old
        del ib_bot.PLACED[:]
    add = next(c for c in calls if "add" in c)
    for p in rm.PATHS:
        assert p in add, (p, add)
        assert_no_secrets((repo / p).read_text(encoding="utf-8"), "publish_state " + p)
    bs = json.loads((repo / "data" / "bot_state.json").read_text(encoding="utf-8"))
    ledger = read_jsonl(repo / rm.ACTIVITY_LEDGER)
    assert len(bs["activity"]) == 100 and len(ledger) == 130, (len(bs["activity"]), len(ledger))
    assert ledger[0]["symbol"] == "S000" and ledger[-1]["symbol"] == "S529"
    # the commit fails, a mirror step fails: the publish still runs to its end
    repo = make_repo()
    (repo / "data" / "bot_state.json").write_text(json.dumps({"activity": prev}), encoding="utf-8")
    real = rm.publish
    try:
        rm.publish = lambda *a, **k: 1 / 0
        ib_bot.__file__ = str(repo / "execution" / "ib_bot.py")
        subprocess.run = run
        fills_capture.capture = lambda *a, **k: 0
        fd.capture_if_configured = lambda *a, **k: 0
        uk_cgt.build_report = lambda *a, **k: None
        calls[:] = []
        ib_bot.publish_state(PubIB(), {"map": {}, "pos": {}}, 100000.0)
        assert any("add" in c for c in calls), "the publish stopped at the mirror"
    finally:
        rm.publish = real
        (ib_bot.__file__, subprocess.run, fills_capture.capture,
         fd.capture_if_configured, uk_cgt.build_report) = old
    print("t4 publish_web and ib_bot.publish_state write the three files and commit them; the "
          "ledger keeps all 130 rows while bot_state keeps 100; a failing mirror never stops "
          "a publish OK")


def _imports(path):
    src = io.open(str(path), encoding="utf-8").read()
    return re.findall(r"^\s*(?:import|from)\s+([\w.]+)", src, re.M)


# ---- the orders-ledger write failure -----------------------------------------------
def _place_trace(ledger, answers, **kw):
    """Run ib_orders.place with `ledger` as ORDERS_LEDGER and _post answering from
    `answers`; returns (requests, result or exception text)."""
    reqs = []
    seq = list(answers)

    def post(path, body=None):
        reqs.append((path, json.dumps(body, sort_keys=True)))
        return seq.pop(0)
    real = (ib_orders._post, ib_orders.ORDERS_LEDGER)
    ib_orders._post, ib_orders.ORDERS_LEDGER = post, str(ledger)
    try:
        try:
            res = ib_orders.place(1001, "BUY", 5, order_type="LMT", limit_price=25.13,
                                  acct="U***", coid="mps-1001-B-20261216233500", **kw)
            res = json.dumps(res, sort_keys=True, default=str)
        except ib_orders.OrderError as e:
            res = "OrderError: %s" % e
    finally:
        ib_orders._post, ib_orders.ORDERS_LEDGER = real
    return reqs, res


def t5_orders_ledger_failure_is_alerted_once_a_day_and_the_order_is_unchanged():
    outbox = Path(os.environ["MPS_ALERT_DIR"])
    good = _TMP / "orders_good.jsonl"
    bad = _TMP / "orders_bad_dir"
    bad.mkdir(exist_ok=True)                                  # open(..., "a") on it fails
    cases = (
        [[{"order_id": "111", "order_status": "Submitted"}]],
        [[{"id": "q1", "message": ["You are submitting an order without market data."]}],
         [{"order_id": "222"}]],
        [[{"id": "q2", "message": ["Something nobody has reviewed"]}]],
        [[{"error": "The price 48.4108 does not conform to the minimum price variation"}]],
    )
    err = io.StringIO()
    real_err = sys.stderr
    sys.stderr = err
    try:
        del ib_orders.LEDGER_WRITE_FAILURES[:]
        for answers in cases:
            ok_trace = _place_trace(good, [json.loads(json.dumps(a)) for a in answers])
            bad_trace = _place_trace(bad, [json.loads(json.dumps(a)) for a in answers])
            assert ok_trace == bad_trace, (ok_trace, bad_trace)
    finally:
        sys.stderr = real_err
    assert "OrderError" in _place_trace(good, cases[2])[1]                   # declined still raises
    assert len(read_jsonl(good)) >= 9, "the working ledger was written"
    fails = list(ib_orders.LEDGER_WRITE_FAILURES)
    assert len(fails) >= 8, fails                           # every bad line was seen...
    assert err.getvalue().count("orders ledger NOT written") == len(fails), err.getvalue()
    assert "the order itself is unaffected" in err.getvalue()
    sent = [p for p in outbox.glob("a-*.json")
            if json.loads(p.read_text(encoding="utf-8"))["key"].startswith("orders-ledger-unwritable-")]
    assert len(sent) == 1, sent                             # ...and ONE alert for the day
    text = json.loads(sent[0].read_text(encoding="utf-8"))["text"]
    assert "Orders are still sent as normal" in text and "mps-1001-B-20261216233500" in text, text
    # delivered (telegram_poll's drain removes the file): later failures the same
    # day queue nothing more; the next UTC day's key is a new alert
    sent[0].unlink()
    sys.stderr = io.StringIO()
    try:
        _place_trace(bad, cases[0])
    finally:
        sys.stderr = real_err
    assert not [p for p in outbox.glob("a-*.json") if "orders-ledger" in p.name], \
        "a second alert the same day"
    assert ib_orders.LEDGER_ALERT_KEY % "2026-12-17" != ib_orders.LEDGER_ALERT_KEY % "2026-12-16"
    # the alert's own failure cannot reach the order either
    real = alerts.enqueue
    try:
        alerts.enqueue = lambda *a, **k: 1 / 0
        sys.stderr = io.StringIO()
        assert _place_trace(bad, cases[0]) == _place_trace(good, cases[0])
    finally:
        alerts.enqueue = real
        sys.stderr = real_err
    print("t5 a failed orders-ledger write: logged every time, alerted once a day, and the "
          "order's requests, answer and refusals are byte-for-byte those of a working "
          "ledger OK")


def t6_nothing_that_places_orders_reaches_the_mirror():
    for name in ("ib_orders.py", "broker.py", "v19_adapter.py", "daily_signal.py",
                 "ib_commands.py", "earmark.py"):
        assert "records_mirror" not in [m.split(".")[0] for m in _imports(HERE / name)], name
    mods = [m.split(".")[0] for m in _imports(HERE / "records_mirror.py")]
    assert not set(mods) & {"ib_orders", "broker", "ib_bot", "ib_web", "v19_adapter",
                            "daily_signal", "earmark", "alerts"}, mods
    stdlib = {"hashlib", "json", "os", "re", "socket", "sys", "time", "datetime", "pathlib",
              "fcntl"}
    assert set(mods) <= stdlib, mods
    # in ib_bot it is called from publish_state alone, after bot_state.json is written
    src = io.open(str(HERE / "ib_bot.py"), encoding="utf-8").read()
    body = src[src.index("def publish_state("):src.index("\ndef ", src.index("def publish_state(") + 5)]
    assert src.count("records_mirror") == body.count("records_mirror"), "used outside publish_state"
    assert "import records_mirror" in body and body.count("records_mirror.publish(") == 1
    assert body.index("out.write_text(json.dumps(snap") < body.index("records_mirror.publish(")
    # ib_orders' place(): _record's failure branch is the only new path, and it returns
    o = io.open(str(HERE / "ib_orders.py"), encoding="utf-8").read()
    assert "except Exception as e:\n        _record_failed(row, e)" in o.replace("\r\n", "\n")
    # the VM runs publish_web under Python 3.9; temp files never reach a commit
    import ast
    ast.parse(io.open(str(HERE / "records_mirror.py"), encoding="utf-8").read(),
              feature_version=(3, 9))
    import fnmatch
    ign = io.open(str(ROOT / ".gitignore"), encoding="utf-8").read().splitlines()
    for p in rm.PATHS:
        tmp = "%s.tmp.%d" % (p, 4242)
        assert any(fnmatch.fnmatch(tmp, g.strip()) for g in ign if g.strip().startswith("data/")), tmp
    print("t6 nothing that places orders imports records_mirror; it imports no bot module; "
          "ib_bot calls it only from publish_state OK")


SEED_END = "2026-12-14"          # the seed's last row: 2026-12-14 23:35 UTC


def t7_the_committed_ledger_covers_bot_state():
    lp, bp = ROOT / "data" / "activity_ledger.jsonl", ROOT / "data" / "bot_state.json"
    lines = read_jsonl(lp)
    ids = [l["id"] for l in lines]
    assert len(ids) == len(set(ids)) and len(ids) >= 202, len(ids)
    assert all(re.fullmatch(r"a-[0-9a-f]{16}(-\d+)?", i) for i in ids)
    assert lines[0]["time"] == "2026-07-20 09:00 UTC", lines[0]
    # every id is the one its own fields give (a repeat carries its "-N")
    import hashlib
    for l in lines:
        h = "a-" + hashlib.sha256(rm.activity_key(l).encode("utf-8")).hexdigest()[:16]
        assert l["id"].split("-")[0] + "-" + l["id"].split("-")[1] == h, l
    assert_no_secrets(lp.read_text(encoding="utf-8"), "data/activity_ledger.jsonl")
    # every bot_state row of the seed's span is in it. Only that span: the VM
    # publishes bot_state.json on its own, and a row a publisher without this
    # file added after the seed (main before it is merged) reaches the ledger
    # with the first publish that has it - the test must not go red meanwhile.
    act = json.loads(bp.read_text(encoding="utf-8")).get("activity") or []
    seed_span = [l for l in rm.activity_rows(act) if str(l.get("time") or "")[:10] <= SEED_END]
    missing = [l for l in seed_span if l["id"] not in set(ids)]
    assert not missing, "bot_state rows not in the ledger: %s" % missing[:3]
    assert len([l for l in lines if str(l.get("time") or "")[:10] <= SEED_END]) >= 202
    # the seed rule: publishing each past list in turn gives the same ids
    v1, v2 = [act_row(1), act_row(2)], [act_row(2), act_row(3), act_row(3)]
    seed = rm.seed_activity([v1, v2, [dict(act_row(1), error="redacted later")]])
    assert [s["symbol"] for s in seed] == ["S001", "S002", "S003", "S003"], seed
    assert seed[0]["error"] == "redacted later", "the newest form of a row is kept"
    repo = make_repo()
    for v in (v1, v2):
        rm.update_activity(repo / rm.ACTIVITY_LEDGER, v)
    assert sorted(l["id"] for l in read_jsonl(repo / rm.ACTIVITY_LEDGER)) == \
        sorted(s["id"] for s in seed)
    print("t7 data/activity_ledger.jsonl: %d unique rows from 2026-07-20, ids from their own "
          "fields, no secrets, every bot_state row to %s in it (%d of %d checked); the seed "
          "rule matches publishing OK" % (len(ids), SEED_END, len(seed_span), len(act)))


# ---- a ticker that spells a secret's name -------------------------------------------
def t9_a_ticker_named_like_a_secret_stays_a_holding():
    """IP is International Paper. The key rule (a key named ip, host, mail...
    loses its value) must not wipe a holding out of the state copy."""
    held = {"entry": 41.2, "hw": 44.9, "stop": 38.1, "entry_date": "2026-12-02",
            "model": "V19", "v19_stop": 38.4}
    doc = state_doc()
    doc["map"]["IP"] = "IP"
    doc["pos"]["IP"] = dict(held, token=Q_TOKEN)        # a secret-named key INSIDE still goes
    doc["_phone_sold"] = {"IP": {"at": "2026-12-16 14:31 UTC", "book": "2026-12-15", "qty": 12}}
    doc["_v19_pending"]["IP"] = {"ib": "IP", "conid": 13467, "qty": 12, "at": "2026-12-16 23:35",
                                 "stop": 38.4}
    doc["_v19_whatif"]["IP"] = {"symbol": "IP", "day": "2026-12-16", "ok": True, "qty": 12}
    doc["_v19_book"] = {"schema": 3, "inputs": {"real_etfs": {"files": {"TBF": "TBF.csv",
                                                                          "IP": "IP.csv"}}}}
    # where the key rule still holds: a dict not keyed by symbol, and a key in a
    # symbol-keyed dict that is no ticker (lower case, underscore)
    doc["_oauth_cache"]["IP"] = IP4
    doc["pos"]["token"] = Q_TOKEN
    doc["map"]["session_id"] = Q_SESSION
    repo = make_repo()
    sp = repo / "execution" / "state.json"
    sp.write_text(json.dumps(doc), encoding="utf-8")
    assert rm.publish(repo, state_path=str(sp), orders_src=str(_TMP / "missing.jsonl")) \
        == [rm.STATE_MIRROR]
    text = (repo / rm.STATE_MIRROR).read_text(encoding="utf-8")
    assert_no_secrets(text, rm.STATE_MIRROR)
    st = json.loads(text)["state"]
    assert st["map"]["IP"] == "IP" and st["map"]["BAYN"] == "BAYN.DE", st["map"]
    assert st["pos"]["IP"] == dict(held, token=rm.REMOVED), st["pos"]
    assert st["pos"]["BAYN.DE"] == doc["pos"]["BAYN.DE"]
    assert st["_phone_sold"] == doc["_phone_sold"]
    assert st["_v19_pending"]["IP"] == doc["_v19_pending"]["IP"]
    assert st["_v19_whatif"]["IP"] == doc["_v19_whatif"]["IP"]
    assert st["_v19_book"]["inputs"]["real_etfs"]["files"] == {"TBF": "TBF.csv", "IP": "IP.csv"}
    assert st["_oauth_cache"]["IP"] == rm.REMOVED
    assert st["pos"]["token"] == rm.REMOVED and st["map"]["session_id"] == rm.REMOVED
    # an account id as a key of a symbol-keyed dict is still blanked
    assert rm.sanitize({"map": {ACCT: "x"}}) == {"map": {"U***": "x"}}
    # anywhere else, IP as a key is still an address
    assert rm.sanitize({"IP": "IP", "Host": "h", "net": {"IP": "IP"}}) == \
        {"IP": rm.REMOVED, "Host": rm.REMOVED, "net": {"IP": rm.REMOVED}}
    print("t9 the ticker IP stays a holding (map, pos, phone-sold, V19 pending/what-if, the "
          "book's files) in the state copy; a secret-named key inside it, or outside a "
          "symbol-keyed dict, still loses its value OK")


# ---- two publishers at once ---------------------------------------------------------
_APPENDER = r"""
import os, sys, time
import records_mirror as rm
path, k, n, go = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
if rm.fcntl is None:
    # Windows has no flock, and its appends are seek-then-write: lock through
    # the same calls with a byte-range lock far past the data (the OS drops it
    # when append_new closes the file), so append_new's own lock-read-append
    # runs here exactly as it does under flock on the VM
    import msvcrt

    class WinFlock:
        LOCK_EX, LOCK_NB = 2, 4

        @staticmethod
        def flock(fd, op):
            os.lseek(fd, 1 << 40, 0)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as e:
                raise BlockingIOError(*e.args)
    rm.fcntl = WinFlock
while not os.path.exists(go):
    time.sleep(0.002)
for i in range(n):
    # this publisher's own new lines, and lines every publisher holds (both
    # read the same activity rows from bot_state.json)
    rm.append_new(path, [{"id": "p%d-%d" % (k, i)}, {"id": "both-%d" % i}])
"""


class FakeFcntl:
    """fcntl for append_new's lock: records each flock, can refuse it, and can
    run `before` (the other publisher finishing its append) as the lock is granted."""
    LOCK_EX, LOCK_NB = 2, 4

    def __init__(self, exc=None, before=None):
        self.calls, self.exc, self.before = [], exc, before

    def flock(self, fd, op):
        self.calls.append(op)
        if self.before:
            self.before()
        if self.exc:
            raise self.exc


def t10_overlapping_publishers_never_drop_each_others_lines():
    race = _TMP / "race"
    race.mkdir(exist_ok=True)
    led = race / "ledger.jsonl"
    write_jsonl(led, [{"id": "seed-0", "time": "2026-07-20 09:00 UTC"}])
    before, ino = led.read_bytes(), os.stat(str(led)).st_ino
    # 1. the lock is taken BEFORE the file is read: a line the other publisher
    # appended while this one waited is seen, and not added a second time
    def other():
        with open(str(led), "a", encoding="utf-8", newline="\n") as g:
            g.write(json.dumps({"id": "theirs", "by": "the other publisher"}) + "\n")
    real = (rm.fcntl, rm.LOCK_WAIT_S)
    try:
        rm.fcntl = fake = FakeFcntl(before=other)
        assert rm.append_new(led, [{"id": "theirs", "by": "me"}, {"id": "mine"}]) == 1
        assert fake.calls == [fake.LOCK_EX | fake.LOCK_NB], fake.calls
        got = read_jsonl(led)
        assert [l["id"] for l in got] == ["seed-0", "theirs", "mine"], got
        assert got[1]["by"] == "the other publisher"
        # 2. a lock held past LOCK_WAIT_S, or a filesystem without locks: the
        # append goes ahead (a bookkeeping lock never hangs a publish)
        rm.fcntl, rm.LOCK_WAIT_S = FakeFcntl(exc=BlockingIOError(11, "busy")), 0.15
        assert rm.append_new(led, [{"id": "after-wait"}]) == 1 and len(rm.fcntl.calls) > 1
        rm.fcntl = FakeFcntl(exc=OSError(37, "No locks available"))
        assert rm.append_new(led, [{"id": "no-locks"}]) == 1 and len(rm.fcntl.calls) == 1
    finally:
        rm.fcntl, rm.LOCK_WAIT_S = real
    # 3. four publishers at once, 40 publishes each: every line of every one is
    # there, a line all of them hold exactly once; appended, never replaced
    # (same file, first bytes untouched). flock on the VM; on Windows the
    # appenders lock through a byte-range shim (see _APPENDER).
    go, k, n = race / "go", 4, 40
    procs = [subprocess.Popen([sys.executable, "-c", _APPENDER, str(led), str(i), str(n), str(go)],
                              cwd=str(HERE), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
             for i in range(k)]
    go.write_text("go", encoding="utf-8")
    for p in procs:
        out, err = p.communicate(timeout=300)
        assert p.returncode == 0, err.decode("utf-8", "replace")[-2000:]
    raw = led.read_bytes()
    assert raw.startswith(before) and os.stat(str(led)).st_ino == ino, "the ledger was replaced"
    ids = [l["id"] for l in read_jsonl(led)]
    lost = ["p%d-%d" % (a, b) for a in range(k) for b in range(n) if "p%d-%d" % (a, b) not in ids]
    assert not lost, "lines dropped by an overlapping publisher: %s" % lost[:5]
    assert all("both-%d" % b in ids for b in range(n))
    assert len(ids) == len(set(ids)) == 5 + k * n + n, (len(ids), len(set(ids)))
    assert not list(race.glob("*.tmp*")), "a temp file was left behind"
    print("t10 overlapping publishers: the lock comes before the read, a refused or slow lock "
          "never blocks the append, and %d publishers x %d publishes lose no line and add "
          "none twice (%s) OK" % (k, n, "flock" if rm.fcntl is not None else
                                  "no fcntl here: a byte-range lock through the same calls"))


# ---- the page ---------------------------------------------------------------------
_HARNESS = r"""
const fs=require('fs'), vm=require('vm');
const [pagePath, casesPath]=process.argv.slice(2);
const html=fs.readFileSync(pagePath,'utf8');
const src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
const els={}, store={};
const fake=()=>({innerHTML:'',textContent:'',style:{},dataset:{},
  classList:{add(){},remove(){},contains(){return false},toggle(){}},
  addEventListener(){},setAttribute(){},getAttribute(){return null},remove(){},
  appendChild(){},querySelector(){return null},querySelectorAll(){return []},
  closest(){return null},parentElement:null,getContext(){return null}});
const ctx={console:{log(){},warn(){},error(){},info(){}}, setTimeout, clearTimeout,
  setInterval(){}, clearInterval(){},
  document:{querySelector:s=>(els[s]=els[s]||fake()), querySelectorAll:()=>[],
    getElementById:id=>(els['#'+id]=els['#'+id]||fake()), createElement:()=>fake(),
    body:fake(), head:fake()},
  localStorage:{getItem:k=>(k in store?store[k]:null), setItem:(k,v)=>{store[k]=String(v)}},
  addEventListener(){}, location:{reload(){}}, scrollY:0, alert(){}, confirm:()=>false,
  prompt:()=>null, navigator:{}, open(){}};
ctx.window=ctx;
ctx.fetch=()=>Promise.resolve({ok:false,status:404,json:async()=>({}),text:async()=>''});
vm.createContext(ctx);
vm.runInContext(src, ctx);
ctx.CASES=JSON.parse(fs.readFileSync(casesPath,'utf8'));
const test=String.raw`(async()=>{
  const tick=async()=>{ for(let i=0;i<6;i++) await new Promise(r=>setTimeout(r,0)); };
  await tick();
  const R={}, C=CASES, H=()=>document.querySelector('#v-history').innerHTML;
  const rows=h=>(h.match(/🤖 AUTO/g)||[]).length;
  DATA={backtest_trades:[]}; HISTMODE='activity'; FILLS=C.fills;
  // 1. no ledger: bot_state's 100 rows, exactly as before
  BOT={activity:C.bot, positions:[], updated:'2026-12-16 23:40 UTC'};
  ACT_LEDGER=null; ACT_LEDGER_STAMP=BOT.updated; HIST_SHOW=40;
  renderHistory(); R.fallback={rows:rows(H()), n:historyRows().length, more:/Show older orders \((\d+) more\)/.exec(H())};
  // 2. the ledger loads from its raw URL once per publish, and the list redraws
  let calls=[];
  fetch=(u)=>{ calls.push(String(u)); return Promise.resolve(String(u).includes('activity_ledger.jsonl')
      ?{ok:true,status:200,text:async()=>C.ledger}:{ok:false,status:404,json:async()=>({}),text:async()=>''}); };
  BOT=Object.assign({}, BOT, {updated:'2026-12-16 23:45 UTC'});
  renderHistory(); await tick(); renderHistory(); await tick();
  R.fetches=calls.filter(u=>u.includes('activity_ledger.jsonl')).length;
  R.url=calls.find(u=>u.includes('activity_ledger.jsonl'))||'';
  R.loaded=Array.isArray(ACT_LEDGER)?ACT_LEDGER.length:null;
  R.n=historyRows().length;
  R.first={rows:rows(H()), more:(/Show older orders \((\d+) more\)/.exec(H())||[])[1]||null,
           tap:ACT_TAP.length, newest:H().indexOf('row L-new-2')>=0, oldest:H().indexOf('row 0<')>=0};
  histMore(); R.second={rows:rows(H()), more:(/Show older orders \((\d+) more\)/.exec(H())||[])[1]||null};
  histMore(); const all=H();
  R.all={rows:rows(all), more:/Show older orders/.test(all), tap:ACT_TAP.length,
         dup:C.reasons.filter(r=>all.split('· '+r+'<').length-1!==1),
         order:C.reasons.map(r=>all.indexOf('· '+r+'<')), filledOld:/S005<\/b>[\s\S]{0,400}✓ FILLED @/.test(all)};
  // 3. a failed fetch keeps what is in hand; the same publish is not fetched again
  fetch=(u)=>{ calls.push(String(u)); return Promise.resolve({ok:false,status:503,text:async()=>''}); };
  BOT=Object.assign({}, BOT, {updated:'2026-12-17 00:25 UTC'});
  renderHistory(); await tick(); renderHistory(); await tick();
  R.afterFail={n:ACT_LEDGER.length, fetches:calls.filter(u=>u.includes('activity_ledger.jsonl')).length};
  // 4. a garbled body is not a ledger
  R.parse=parseActLedger('{"id":"a-1","time":"t"}\r\n\r\nnot json\n{"id":"a-1","time":"dup"}\n[1]\n{"time":"no id"}\n').map(x=>x.time);
  // 5. the Tax tab and its CSV, with and without the ledger
  TAX=C.tax; TAXYEAR=null; HISTMODE='tax'; renderHistory(); const t1=H(), c1=JSON.stringify(taxCSV(C.tax, '2026/27', '20270401'));
  const keep=ACT_LEDGER; ACT_LEDGER=null; renderHistory(); const t0=H(), c0=JSON.stringify(taxCSV(C.tax, '2026/27', '20270401'));
  ACT_LEDGER=keep; R.tax={same:t1===t0&&c1===c0, len:t1.length};
  return R;
})()`;
vm.runInContext(test, ctx).then(R=>{ process.stdout.write('@@'+JSON.stringify(R)+'@@'); process.exit(0); },
  e=>{ console.error(e&&e.stack||e); process.exit(1); });
"""


def _node():
    return shutil.which("node") or shutil.which(os.environ.get("MPS_NODE") or "")


def page_case():
    # 150 rows in the ledger (the oldest 50 are no longer in bot_state), bot_state's
    # newest 100 of them plus 3 the ledger copy in hand does not hold yet
    rows = [act_row(i, reason="row %d" % i) for i in range(150)]
    new = [act_row(600 + i, time="2026-12-16 23:3%d UTC" % i, reason="row L-new-%d" % i)
           for i in range(3)]
    ledger = "".join(json.dumps(l) + "\n" for l in rm.activity_rows(rows))
    # an old row (S005, out of bot_state's window) that IB filled: History shows it filled
    r5 = rows[5]
    fills = [{"ts": r5["time"][:10] + " 14:30:00", "date": r5["time"][:10], "symbol": "S005",
              "side": "BOT" if r5["action"] == "BUY" else "SLD", "qty": r5["qty"], "price": 11.5,
              "sec_type": "STK", "order_ref": "mps-x"}]
    tax = json.loads((ROOT / "data" / "tax_report.json").read_text(encoding="utf-8"))
    return {"bot": rows[50:] + new, "ledger": ledger, "fills": fills, "tax": tax,
            "reasons": ["row %d" % i for i in range(150)] + ["row L-new-%d" % i for i in range(3)]}


def t8_history_page_reads_the_full_ledger():
    node = _node()
    if not node:
        print("t8 node not on PATH - the page's script was NOT run")
        return False
    tmp = tempfile.mkdtemp(prefix="mps-recpage-", dir=str(_TMP))
    js, cases = os.path.join(tmp, "h.js"), os.path.join(tmp, "cases.json")
    io.open(js, "w", encoding="utf-8").write(_HARNESS)
    io.open(cases, "w", encoding="utf-8").write(json.dumps(page_case()))
    p = subprocess.run([node, js, str(PAGE), cases], capture_output=True, timeout=180)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0 and "@@" in out, \
        "the page script failed under node:\n" + p.stderr.decode("utf-8", "replace")[-3000:]
    R = json.loads(out.split("@@")[1])
    assert R["fallback"]["rows"] == 40 and R["fallback"]["n"] == 103, R["fallback"]
    assert R["fallback"]["more"] and R["fallback"]["more"][1] == "63", R["fallback"]
    assert R["fetches"] == 1, R                      # once per publish, despite two renders
    assert R["url"].startswith("https://raw.githubusercontent.com/btctree/multi-product-signals/"
                               "main/data/activity_ledger.jsonl?t="), R["url"]
    assert R["loaded"] == 150 and R["n"] == 153, R
    assert R["first"] == {"rows": 40, "more": "113", "tap": 40, "newest": True, "oldest": False}, R
    assert R["second"] == {"rows": 140, "more": "13"}, R["second"]
    a = R["all"]
    assert a["rows"] == 153 and a["more"] is False and a["tap"] == 153, a
    assert a["dup"] == [], "rows shown twice or missing: %s" % a["dup"][:5]
    assert all(x >= 0 for x in a["order"]) and a["order"][-1] < a["order"][0], "not newest first"
    assert a["filledOld"], "an old ledger-only row was not matched to its fill"
    assert R["afterFail"] == {"n": 150, "fetches": 2}, R["afterFail"]
    assert R["parse"] == ["t", "no id"], R["parse"]
    assert R["tax"]["same"] and R["tax"]["len"] > 1000, R["tax"]
    print("t8 History: 153 rows from the ledger + the live rows it lacks, 40 then 100 more at a "
          "time, none twice, old rows matched to fills; bot_state's 100 without it; one fetch "
          "per publish, a failed one keeps the rows; Tax tab and CSV unchanged OK")
    return True


def t11_jwts_are_removed_bare_glued_and_unsigned():
    """Antigravity patch 04 and its review (17 Dec 2026): a JSON Web Token is three
    base64url parts, each shorter than the 40-character opaque-token rule, so only
    its own rule catches it - bare, glued after a word character ("_", "="), and
    unsigned (alg none: an empty third part). Look-alikes stay as they are."""
    # made up, assembled at run time like the secrets above
    head, none_head = "ey" + "JhbGciOiJIUzI1NiJ9", "ey" + "JhbGciOiJub25lIn0"
    body = "ey" + "JzdWIiOiJmYWtlLXVzZXIifQ"
    sig = "Zm" + "FrZXNpZ25hdHVyZS1ub3QtcmVhbA"
    jwt = ".".join((head, body, sig))
    unsigned = none_head + "." + body + "."
    assert all(len(p) < 40 for p in (head, body, sig)), "the opaque-token rule would catch it"
    cases = {
        "err payload %s end" % jwt: "err payload [removed] end",
        "token_%s" % jwt: "token_[removed]",                          # glued after "_"
        "GET /cb?jwt=%s&state=1" % jwt: "GET /cb?jwt=[removed]&state=1",
        "alg none %s then" % unsigned: "alg none [removed] then",       # unsigned
        "(%s)" % jwt: "([removed])",
    }
    for txt, want in cases.items():
        assert rm.clean_text(txt) == want, (txt, rm.clean_text(txt))
    doc = rm.sanitize({"error": "refused: %s" % jwt, "raw": [unsigned]})
    assert jwt not in json.dumps(doc) and unsigned not in json.dumps(doc), doc
    # look-alikes and ordinary bot lines come through unchanged
    for keep in ("keyJustification.reasonCode.x", "eyJunk.something.else",
                 "MoneyJar.balance.check", "eyJ.a.b",
                 "[v19] plan book 2026-12-16 settled close 2026-12-16: SELL 9 COP (exit), "
                 "BUY 274 USDU (add)",
                 "fills: BAYN.DE 33 @ 48.41 coid mps-123456789-B-20261215233512",
                 "[live-cache] cache-priced V19 ETFs' newest bars: GLD 2026-12-16, SHY 2026-12-16"):
        assert rm.clean_text(keep) == keep, (keep, rm.clean_text(keep))
    print("t11 JWTs: bare, glued and unsigned removed; look-alikes and bot lines unchanged OK")


if __name__ == "__main__":
    t1_sanitize_strips_secrets_and_keeps_rows()
    t2_publish_writes_sanitized_add_only_copies()
    t3_publish_never_raises()
    t4_both_publishers_write_and_commit_them()
    t5_orders_ledger_failure_is_alerted_once_a_day_and_the_order_is_unchanged()
    t6_nothing_that_places_orders_reaches_the_mirror()
    t7_the_committed_ledger_covers_bot_state()
    t9_a_ticker_named_like_a_secret_stays_a_holding()
    t10_overlapping_publishers_never_drop_each_others_lines()
    t11_jwts_are_removed_bare_glued_and_unsigned()
    ran = t8_history_page_reads_the_full_ledger()
    print("ALL RECORDS MIRROR TESTS PASS" if ran else
          "ALL RECORDS MIRROR TESTS EXCEPT THE PAGE SCRIPT (t8: no node) - PARTIAL PASS")
