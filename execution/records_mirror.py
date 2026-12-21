#!/usr/bin/env python3
"""Public, sanitized copies of the VM-only records, and History's permanent rows.

WHY THIS EXISTS (owner approved, 16 Dec 2026)
Two of the bot's records lived on the VM alone: the orders ledger
(/root/orders_ledger.jsonl - every submit, accepted order and declined IB
question, ib_orders._record) and state.json (every stop, high-water mark,
entry date and run memo, ib_bot.save_state - gitignored). A lost VM took them
with it. And History read data/bot_state.json, whose "activity" list both
publishers cut to its LAST 100 rows, so every older order row fell off the
page for good.

So both VM publishers - ib_bot.publish_state (trading run, --publish-only,
phone commands) and publish_web.py (hourly at :25) - call publish() after they
write bot_state.json, and commit what it returns with their own commit:

  data/orders_ledger.jsonl      add-only mirror of the orders ledger, one id
                                per source line, deduplicated
  data/bot_internal_state.json  copy of execution/state.json, rewritten only
                                when it changes
  data/activity_ledger.jsonl    add-only: every activity row ever published,
                                one id per row, deduplicated. History reads it
                                (docs/index.html), bot_state's rows as fallback

THE CONTRACT
  * Record-keeping only. It READS the orders ledger and state.json and never
    writes either; it never imports ib_orders (publish_web must stay unable to
    place an order) and changes nothing a trading run decides.
  * Standard library only, Python 3.9: publish_web runs under the VM's
    /usr/bin/python3, which has no pandas.
  * publish() NEVER raises. Each of the three files is its own step: a failure
    is logged and the publish carries on without that file.
  * Add-only. A line already in a ledger is never changed or removed. A new
    line is written only when its id is not in the file yet, and it is
    APPENDED: the file is opened in append mode and never rewritten, and one
    publish's new lines go out in one write. Two publishers can overlap (the
    :25 publish and a phone command), so the check and the append run under an
    exclusive lock on the file (fcntl.flock, on the VM): they take turns, and
    neither can drop the other's lines or add an id the other has just added.
    After LOCK_WAIT_S, or on a filesystem that refuses locks, the append goes
    ahead unlocked: on Linux an O_APPEND write still loses nothing, at worst
    one id is written twice (every reader keeps an id's first line). Windows
    has no fcntl and its C runtime appends by seek-then-write, so there two
    overlapping writers CAN overwrite each other - the publishers run on the
    VM only; the tests lock through the same calls (test_records_mirror t10).
    A reader that takes no lock (a git add) can at worst catch the end of a
    line still being written; the page skips a line that does not parse, and
    the next commit carries it whole. (Before 2026-12-17 the whole file was
    read and then replaced, so two overlapping publishers could each drop the
    other's new lines.)
  * The repo is PUBLIC. Everything passes sanitize() first: IBKR account ids
    (U/DU/F + digits, also glued to other text as in U<digits>_main, and any id
    ib_web has learned this process), tokens (key=value secrets - the label
    quoted or not, as in Python's repr 'token': 'x' or JSON's "accessToken":
    "x", camelCase or hyphenated - Authorization headers (Basic, Bearer, ...),
    long opaque strings, JSON Web Tokens (bare, glued to text, unsigned),
    GitHub tokens, Telegram tokens also inside the API URL's /bot<token>/),
    session ids, e-mail addresses, IPv4 (also ending a
    sentence) and IPv6 addresses, this machine's hostname and cloud-internal
    hostnames are replaced; /root is written as ~; a value under a key named
    like a secret (token, password, session, cookie, account, host, ip, ...,
    camelCase too: sessionToken, x-api-key) is dropped to "[removed]" - except
    a ticker-shaped key of a dict keyed by symbol (SYMBOL_KEYED: state.json's
    map, pos, ...), so the ticker IP (International Paper) is a holding, not
    an IP address.

IDS
  orders ledger:  "o-" + sha256(ts|event|coid|order_id)[:16], from the
                  SANITIZED row, so an id can never be brute-forced back to a
                  secret. "-N" marks the Nth identical line.
  activity:       "a-" + sha256(time|action|symbol|qty|limit|ccy|status)[:16],
                  "-N" for the Nth identical row in the list. The fields are the
                  ones a row is never rewritten in: the bot never revises a
                  published row, and the hourly scrub only ever rewrites "error"
                  text. The page matches a bot_state row to a ledger row on the
                  same fields (actKey in docs/index.html).

THE SEED (16 Dec 2026): data/activity_ledger.jsonl started with every distinct
row of every one of the 4,910 versions of data/bot_state.json on main
(2026-07-20 08:15 UTC to 2026-12-16 20:25 UTC): 202 rows, 2026-07-20 09:00 UTC
to 2026-12-14 23:35 UTC, the 100 then in bot_state.json among them, each in its
newest published (scrubbed) form, oldest first. Not recovered, because no
published version ever held them: orders from before the first publish on
2026-07-20, and the rows of a run whose publish was lost (a refused push before
gitpush.py, 2026-09-21; an abort before _unpublished_activity existed). The
orders ledger and state.json have no history in git - their mirrors start with
the first publish that carries this file.
"""
import hashlib
import json
import os
import re
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl                    # the VM (Linux): overlapping publishers take turns
except ImportError:                 # Windows (development only): appends unlocked
    fcntl = None

ORDERS_MIRROR = "data/orders_ledger.jsonl"
STATE_MIRROR = "data/bot_internal_state.json"
ACTIVITY_LEDGER = "data/activity_ledger.jsonl"
# what each publisher commits, in this order, when the file exists
PATHS = (ORDERS_MIRROR, STATE_MIRROR, ACTIVITY_LEDGER)

REMOVED = "[removed]"
ACT_ID_FIELDS = ("time", "action", "symbol", "qty", "limit", "ccy", "status")
ORDER_ID_FIELDS = ("ts", "event", "coid", "order_id")


def orders_ledger_path():
    """Where ib_orders writes its ledger: its own ORDERS_LEDGER when it is
    loaded in this process (ib_bot), else the same variable and default it
    reads (publish_web, which must never import it). Read at call time, never
    held at module level (testenv: no module may keep a /root default)."""
    mod = sys.modules.get("ib_orders")
    p = getattr(mod, "ORDERS_LEDGER", None) if mod is not None else None
    return str(p) if p else os.environ.get("MPS_ORDERS_LEDGER", "/root/orders_ledger.jsonl")


# ------------------------------------------------------------- sanitize ----
# A key that names a secret or an identity: its value is dropped whatever it is.
_SECRET_KEY = re.compile(
    r"(?:^|_)(?:token|tokens|secret|secrets|password|passwd|passphrase|pwd|cookie|cookies|"
    r"session|sessionid|session_id|auth|authorization|credential|credentials|signature|"
    r"(?:api|consumer|private|secret|access|signing|encryption)_?key|acct|acctid|account|"
    r"accounts|accountid|account_id|host|hostname|ip|ipaddr|ip_address|email|mail)(?:$|_)",
    re.I)
# camelCase and hyphenated keys are split into words before _SECRET_KEY sees
# them: sessionToken -> session_Token, IPAddress -> IP_Address, x-api-key -> x_api_key
_CAMEL = (re.compile(r"(?<=[a-z0-9])(?=[A-Z])"), re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])"))


def _secret_key(k):
    """True when dict key `k` names a secret or an identity."""
    s = str(k)
    for rx in _CAMEL:
        s = rx.sub("_", s)
    return bool(_SECRET_KEY.search(s.replace("-", "_")))


# Dicts keyed by SYMBOL (state.json's map and pos, the phone-sold record, V19's
# pending orders and what-if answers, the book's real-ETF files). Their keys are
# tickers, and a ticker can spell a secret's name - IP is International Paper,
# not an IP address - so a ticker-shaped key there is kept, its value
# sanitized as any other (a secret-named key INSIDE it still loses its value).
# A key that is not ticker-shaped (lower case, underscore) gets the key rule.
SYMBOL_KEYED = frozenset(("map", "pos", "_phone_sold", "_v19_pending", "_v19_whatif",
                          "files", "stk", "funds", "intent", "splits", "retry", "retry_px",
                          "retry_left", "ib_refused", "frozen"))
_TICKER_KEY = re.compile(r"^[A-Z0-9^][A-Z0-9.^= -]{0,19}$")
# key=value secrets: the label may be quoted and camelCase ('session': 'x' in a
# Python repr - ib_orders' "raw" is str(resp); "accessToken": "x" in JSON;
# x-api-key: x in a header)
_LABELS = (r"oauth_[a-z_]+|(?:access|refresh|session|auth|id|bearer)_?token|token|"
           r"(?:client_?)?secret|password|passwd|session(?:_?id)?|cookie|"
           r"(?:x-)?api[_-]?key|consumer_key|signature")


def _auth_header(m):
    """Authorization: <scheme> <credentials> keeps its label and scheme."""
    return m.group(1) + (m.group(2) + " " if m.group(2) else "") + REMOVED


# Text rules, applied in this order to every string (keys included).
_TEXT_RULES = (
    # an Authorization header: Basic (base64 user:password), Bearer, Digest...
    (re.compile(r"(?i)\b((?:proxy-)?authorization['\"]?\s*[=:]\s*['\"]?)"
                r"(?:(basic|bearer|digest|negotiate|token|oauth)\s+)?[^\s,;&\"'}<>]+"),
     _auth_header),
    # key=value secrets keep their label (and quotes), lose their value
    (re.compile(r"(?i)(?<![a-z0-9])(" + _LABELS + r")(['\"]?\s*[=:]\s*['\"]?)[^\s,;&\"'}<>]+"),
     r"\1\2" + REMOVED),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer " + REMOVED),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}"),
     REMOVED),
    # Telegram bot token, also inside the API URL (.../bot<token>/sendMessage)
    (re.compile(r"(?<!\d)\d{6,}:[A-Za-z0-9_-]{30,}"), REMOVED),
    # IBKR account ids, also glued to other text (U<digits>_main)
    (re.compile(r"(?<![A-Za-z0-9])(?:DU|U|DF|F)\d{5,}(?!\d)"), "U***"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"), "[email]"),
    # IPv4, also at the end of a sentence ("from <address>.") or glued to text;
    # never a piece of a longer dotted number (five or more parts)
    (re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)"
                r"(?!\.?\d)"), "[ip]"),
    (re.compile(r"(?i)(?<![\w:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![\w:])"), "[ip]"),
    (re.compile(r"(?i)(?<![\w:])(?:[0-9a-f]{1,4}:){1,6}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,5})?"
                r"(?![\w:])"), "[ip]"),
    (re.compile(r"(?i)\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:oraclevcn\.com|oraclecloud\.com|"
                r"compute\.internal|cloudapp\.net|amazonaws\.com|googleusercontent\.com)\b"),
     "[host]"),
    # a JSON Web Token: base64url header.payload.signature, each part under the opaque-token
    # rule's 40; also glued after "_" or "=", and unsigned (alg none: empty signature)
    (re.compile(r"(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), REMOVED),
    (re.compile(r"\b[0-9a-fA-F]{32,}\b"), REMOVED),                         # hex secrets
    # long opaque tokens: 40+ base64/url-safe characters with a letter and a digit
    (re.compile(r"(?<![A-Za-z0-9_+=-])(?=[A-Za-z0-9_+=-]*\d)(?=[A-Za-z0-9_+=-]*[A-Za-z])"
                r"[A-Za-z0-9_+=-]{40,}"), REMOVED),
    (re.compile(r"(?<![\w.~-])/root(?=/|\b)"), "~"),                         # the VM's home
    (re.compile(r"(?<![\w.~-])/home/[A-Za-z0-9._-]+(?=/|\b)"), "~"),
)


def _own_hostnames():
    """This machine's names, to be blanked wherever they appear. Short or
    generic names are left alone: blanking "vm" or "bot" would mangle text.
    gethostname only: getfqdn is a DNS lookup, which can stall a publish; a
    cloud-internal FQDN is caught by the domain rule above anyway."""
    out = set()
    try:
        n = str(socket.gethostname() or "").strip()
    except Exception:
        n = ""
    for part in {n, n.split(".")[0]}:
        if len(part) >= 6 and part.lower() not in ("localhost", "localhost.localdomain"):
            out.add(part)
    return sorted(out, key=len, reverse=True)


_HOSTS = None


def _hosts():
    global _HOSTS
    if _HOSTS is None:
        try:
            _HOSTS = [re.compile(r"(?<![\w-])" + re.escape(h) + r"(?![\w-])", re.I)
                      for h in _own_hostnames()]
        except Exception:
            _HOSTS = []
    return _HOSTS


def clean_text(s):
    """`s` with every secret-shaped piece replaced. Never raises."""
    try:
        s = "" if s is None else str(s)
    except Exception:
        return ""
    try:
        ib_web = sys.modules.get("ib_web")
        if ib_web is not None:
            s = ib_web.redact(s)            # an id this process learned, any shape
    except Exception:
        pass
    try:
        for rx, rep in _TEXT_RULES:
            s = rx.sub(rep, s)
        for rx in _hosts():
            s = rx.sub("[host]", s)
    except Exception:
        return REMOVED                       # never publish what could not be checked
    return s


def sanitize(obj, _symbols=False):
    """A JSON-shaped copy of `obj` that is safe for a public repo: secret-named
    keys lose their values, every string (keys too) goes through clean_text.
    Numbers, booleans and null pass as they are. Never raises. `_symbols`: obj
    is a dict keyed by symbol (SYMBOL_KEYED) - a ticker-shaped key is a ticker
    there, never a secret's name."""
    try:
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                ks = clean_text(k)
                if _symbols and _TICKER_KEY.match(str(k)):
                    out[ks] = sanitize(v)
                elif _secret_key(k):
                    out[ks] = REMOVED
                else:
                    out[ks] = sanitize(v, _symbols=str(k) in SYMBOL_KEYED)
            return out
        if isinstance(obj, (list, tuple)):
            return [sanitize(v) for v in obj]
        if obj is None or isinstance(obj, (bool, int, float)):
            return obj
        return clean_text(obj)
    except Exception:
        return REMOVED


# ------------------------------------------------------------------ ids ----
def _norm(v):
    """One spelling per value, the page's String(v) for the usual ones: 200 and
    200.0 are both "200" (JSON gives the page a number either way)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else repr(v)
    return str(v)


def _with_ids(rows, fields, prefix):
    """[(id, row)] for dict rows; the Nth repeat of one identity gets "-N"."""
    seen, out = {}, []
    for r in rows:
        if not isinstance(r, dict):
            continue
        key = "|".join(_norm(r.get(f)) for f in fields)
        n = seen.get(key, 0)
        seen[key] = n + 1
        rid = prefix + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        out.append((rid + ("-%d" % n if n else ""), r))
    return out


def activity_key(row):
    """The identity string an activity row's id is made from (the page's actKey)."""
    return "|".join(_norm(row.get(f)) for f in ACT_ID_FIELDS)


def activity_rows(rows):
    """Ledger lines for `rows` (an activity list, oldest first): each row
    sanitized, with its id first. The id comes from the sanitized row."""
    clean = [sanitize(r) for r in (rows or []) if isinstance(r, dict)]
    return [dict([("id", rid)] + [(k, v) for k, v in r.items() if k != "id"])
            for rid, r in _with_ids(clean, ACT_ID_FIELDS, "a-")]


# ------------------------------------------------------------- writing ----
def _atomic_write(path, text):
    """Temp file, fsync, os.replace: a reader sees the old file or the new one.
    For the state copy, a snapshot rewritten whole (never for the add-only
    ledgers: see append_new). The temp name is per process - two publishers
    can overlap (the :25 publish and a phone command) - and matches
    .gitignore's data/*.json(l).tmp*."""
    path = Path(path)
    tmp = path.with_name("%s.tmp.%d" % (path.name, os.getpid()))
    try:
        with open(str(tmp), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp), str(path))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def _ids_in(text):
    """The ids of an add-only JSONL ledger's text. A line that does not parse
    is kept as it is and carries no id."""
    ids = set()
    for line in text.splitlines():
        try:
            o = json.loads(line)
        except Exception:
            continue
        if isinstance(o, dict) and o.get("id") is not None:
            ids.add(str(o["id"]))
    return ids


def _ledger_ids(path):
    """(text, ids) of an add-only JSONL ledger; ("", set()) when absent."""
    path = Path(path)
    if not path.exists():
        return "", set()
    text = path.read_text(encoding="utf-8", errors="replace")
    return text, _ids_in(text)


# How long a publisher waits for the other one's append before it appends
# unlocked (nothing lost; at worst one id twice). An append takes milliseconds.
LOCK_WAIT_S = 20.0


def _lock(f):
    """An exclusive flock on open file `f`, released when it is closed. True
    when held. False - carry on unlocked - where there is no fcntl (Windows),
    on a filesystem that refuses locks, or after LOCK_WAIT_S: a bookkeeping
    lock must never hang a trading run's publish."""
    if fcntl is None:
        return False
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        except OSError:
            return False


def append_new(path, lines):
    """Add every line (a dict with an "id") whose id the ledger does not hold
    yet, in order; nothing else changes. Returns how many were added. RAISES on
    an I/O failure (publish() catches it).

    The file is opened in append mode, locked (_lock), read, and the new lines
    are appended in one write: a line already there is never rewritten, and a
    publisher that overlaps this one waits its turn and then sees these ids -
    no line dropped, none added twice."""
    lines = [o for o in lines if isinstance(o, dict)]
    if not lines:
        return 0
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # unbuffered: every write is one system call, always at the end of the file
    with open(str(path), "a+b", buffering=0) as f:
        _lock(f)
        f.seek(0)
        old = f.readall()
        ids = _ids_in(old.decode("utf-8", errors="replace"))
        add = []
        for o in lines:
            rid = str(o.get("id"))
            if rid in ids:
                continue
            ids.add(rid)
            add.append(json.dumps(o))
        if not add:
            return 0
        data = (("\n" if old and not old.endswith(b"\n") else "")
                + "\n".join(add) + "\n").encode("utf-8")
        while data:
            n = f.write(data)
            data = data[n:]
        os.fsync(f.fileno())
    return len(add)


def update_activity(path, rows):
    """Add the activity rows the ledger does not hold yet. Returns the count."""
    return append_new(path, activity_rows(rows))


def seed_activity(versions):
    """Ledger lines from past activity lists (oldest version first), exactly as
    publishing each of them in turn would have added them - the same ids, the
    "-N" repeats counted per list as publish() counts them - but each row in
    its NEWEST form (the hourly scrub rewrote old "error" text), and the lines
    in time order, a tie kept in the order first seen. Pure: writes nothing."""
    latest, order = {}, []
    for act in versions:
        for line in activity_rows(act if isinstance(act, list) else []):
            if line["id"] not in latest:
                order.append(line["id"])
            latest[line["id"]] = line
    pos = {rid: n for n, rid in enumerate(order)}
    return sorted((latest[r] for r in order),
                  key=lambda l: (_norm(l.get("time")), pos[l["id"]]))


def mirror_orders(src, dst):
    """Add the orders-ledger lines the mirror does not hold yet, sanitized.
    Returns (added, unreadable source lines). A missing source adds nothing.
    The source is opened read-only and never written."""
    if not src or not os.path.isfile(str(src)):
        return 0, 0
    rows, bad = [], 0
    with open(str(src), "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                o = json.loads(line)
            except Exception:
                bad += 1                     # a line still being written: next publish
                continue
            if isinstance(o, dict):
                rows.append(o)
            else:
                bad += 1
    # ids from the sanitized id fields of every line; the whole line is
    # sanitized only when it is new (the source grows by a few lines a day)
    keyed = _with_ids([{f: sanitize(r.get(f)) for f in ORDER_ID_FIELDS} for r in rows],
                      ORDER_ID_FIELDS, "o-")
    _text, have = _ledger_ids(dst)
    lines = []
    for (rid, _k), raw in zip(keyed, rows):
        if rid in have:
            continue
        r = sanitize(raw)
        lines.append(dict([("id", rid)] + [(k, v) for k, v in r.items() if k != "id"]))
    return append_new(dst, lines), bad


STATE_NOTE = ("Sanitized copy of the bot's execution/state.json on the VM (stops, high-water "
              "marks, entry dates, run memos), written by execution/records_mirror.py when it "
              "changes. A record only: nothing reads it back.")


def mirror_state(src, dst):
    """Write the sanitized state to `dst` when it differs from the copy there.
    Returns True when written, False when unchanged or there is no source."""
    src = Path(src)
    if not src.is_file():
        return False
    clean = sanitize(json.loads(src.read_text(encoding="utf-8")))
    dst = Path(dst)
    if dst.exists():
        try:
            if json.loads(dst.read_text(encoding="utf-8")).get("state") == clean:
                return False
        except Exception:
            pass                             # unreadable copy: replace it
    doc = {"note": STATE_NOTE,
           "copied_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
           "state": clean}
    dst.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(dst, json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return True


def publish(repo, activity=None, state_path=None, orders_src=None, log=print):
    """Write the three files under `repo`/data and return the repo-relative
    paths of those that exist, for the caller's git add. NEVER raises.

    activity:   the publisher's full activity list (before the 100-row cut)
    state_path: state.json (default `repo`/execution/state.json)
    orders_src: the orders ledger (default orders_ledger_path())"""
    def say(msg):
        try:
            log(msg)
        except Exception:
            pass
    try:
        repo = Path(repo)
    except Exception as e:
        say("  note: records mirror skipped (%s)" % e)
        return []
    try:
        src = orders_src if orders_src is not None else orders_ledger_path()
        n, bad = mirror_orders(src, repo / ORDERS_MIRROR)
        if n:
            # a line still being written is picked up by the next publish
            say("  orders ledger mirror: %d new line(s)%s" % (
                n, ", %d unreadable line(s) skipped" % bad if bad else ""))
    except Exception as e:
        say("  note: orders ledger mirror skipped (%s)" % str(e)[:120])
    try:
        sp = Path(state_path) if state_path is not None else repo / "execution" / "state.json"
        if mirror_state(sp, repo / STATE_MIRROR):
            say("  state.json copy updated")
    except Exception as e:
        say("  note: state.json copy skipped (%s)" % str(e)[:120])
    try:
        if activity:
            n = update_activity(repo / ACTIVITY_LEDGER, activity)
            if n:
                say("  activity ledger: %d new row(s)" % n)
    except Exception as e:
        say("  note: activity ledger skipped (%s)" % str(e)[:120])
    try:
        return [p for p in PATHS if (repo / p).is_file()]
    except Exception:
        return []
