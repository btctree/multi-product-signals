"""Dividend capture via IB Flex Web Service (stdlib only — runs on the VM).

Trade executions never show dividends (they arrive as cash credits), so this
pulls IB's Activity Flex statement instead: CashTransaction rows of type
Dividends / Payment In Lieu Of Dividends / Withholding Tax.

Ledger: data/dividends_ledger.jsonl — append-only, keyed by IB transactionID
(or a content hash when absent). GBP value is stamped at the PAYMENT date via
the ECB reference-rate API (frankfurter.dev, keyless) — HMRC accepts a
consistent published daily rate; rows fall back to flag "rate_missing".

Config (never in the repo): /root/flex.conf with two lines
    FLEX_TOKEN=...      (Client Portal > Settings > FlexWeb Service)
    FLEX_QUERY_ID=...   (Performance & Reports > Flex Queries — an Activity
                         query with the Cash Transactions section ticked,
                         including its Ex Date field: without it rows carry
                         ex_date None and the dashboard falls back to the
                         pay date)
Env vars FLEX_TOKEN / FLEX_QUERY_ID override the file. If neither exists the
capture is a silent no-op, so the publish pipeline never breaks.
"""
import hashlib
import json
import os
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

import ib_web          # redact() only; stdlib at import, opens no IB session

REPO = Path(__file__).resolve().parent.parent
LEDGER = REPO / "data" / "dividends_ledger.jsonl"
ACCRUALS = REPO / "data" / "accruals.json"
# Overridable so tests never touch /root (board review 2026-09-17, test
# isolation). Same default.
CONF = Path(os.environ.get("MPS_FLEX_CONF", "/root/flex.conf"))
FLEX_BASE = ("https://gdcdyn.interactivebrokers.com/Universal/servlet/"
             "FlexStatementService")
DIV_TYPES = {"Dividends": "dividend",
             "Payment In Lieu Of Dividends": "pil",
             "Withholding Tax": "wht"}
INTEREST_TYPES = {"Broker Interest Received", "Broker Interest Paid", "BrokerInterest"}


def _config():
    cfg = {}
    if CONF.exists():
        for line in CONF.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    tok = os.environ.get("FLEX_TOKEN") or cfg.get("FLEX_TOKEN")
    qid = os.environ.get("FLEX_QUERY_ID") or cfg.get("FLEX_QUERY_ID")
    return (tok, qid) if tok and qid else None


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def fetch_statement(token, query_id):
    """SendRequest -> poll GetStatement until the XML is ready."""
    first = _get(f"{FLEX_BASE}.SendRequest?t={token}&q={query_id}&v=3")
    root = ET.fromstring(first)
    if (root.findtext("Status") or "").strip() != "Success":
        raise RuntimeError(f"Flex SendRequest: {root.findtext('ErrorMessage')}")
    code = (root.findtext("ReferenceCode") or "").strip()
    url = (root.findtext("Url") or f"{FLEX_BASE}.GetStatement").strip()
    for attempt in range(6):
        time.sleep(5 + 5 * attempt)
        body = _get(f"{url}?t={token}&q={code}&v=3")
        if "<FlexQueryResponse" in body:
            return body
        # "statement generation in progress" comes back as an error doc
    raise RuntimeError("Flex statement not ready after 6 polls")


_RATE_CACHE = {}


def gbp_rate_on(day, ccy):
    """GBP per 1 unit of ccy at a given ISO date (ECB reference rates)."""
    if ccy == "GBP":
        return 1.0
    key = (day, ccy)
    if key in _RATE_CACHE:
        return _RATE_CACHE[key]
    rate = None
    for host in ("https://api.frankfurter.dev/v1", "https://api.frankfurter.app"):
        try:
            data = json.loads(_get(f"{host}/{day}?base={ccy}&symbols=GBP"))
            rate = float(data["rates"]["GBP"])
            break
        except Exception:
            continue
    _RATE_CACHE[key] = rate
    return rate


def _iso_date(raw):
    """Normalize IB Flex dates: '2026-07-11', '2026/07/11', '20260711' and
    'yyyyMMdd;HHmmss' all appear depending on the query's date format."""
    if not raw:
        return None
    s = str(raw).split(";")[0].strip().replace("/", "-")
    if len(s) == 8 and s.isdigit():
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    s = s[:10]
    try:
        date.fromisoformat(s)
        return s
    except ValueError:
        return None


def parse_cash_transactions(xml_text):
    """Flex XML -> normalized dividend/withholding rows (no rates yet)."""
    rows, seen_ids = [], {}
    root = ET.fromstring(xml_text)
    for ct in root.iter("CashTransaction"):
        kind = DIV_TYPES.get((ct.get("type") or "").strip())
        if not kind:
            continue
        # statements configured with Summary+Detail repeat every row — keep
        # detail only (rows without the attribute are plain single-level)
        if (ct.get("levelOfDetail") or "").upper() == "SUMMARY":
            continue
        day = (_iso_date(ct.get("settleDate")) or _iso_date(ct.get("reportDate"))
               or _iso_date(ct.get("dateTime")))
        amt = float(ct.get("amount") or 0)
        tid = (ct.get("transactionID") or "").strip()
        if not tid:
            base = "h" + hashlib.sha1(
                f"{ct.get('symbol')}|{day}|{amt}|{kind}|{ct.get('conid')}"
                .encode()).hexdigest()[:16]
            # identical same-day rows (two equal partial credits) must not
            # collapse into one id
            n = seen_ids.get(base, 0) + 1
            seen_ids[base] = n
            tid = base if n == 1 else f"{base}-{n}"
        rows.append({
            "id": tid, "date": day,
            # The EX-date decides who is entitled; "date" above is the PAY
            # date, weeks later (about 3 months for a Japanese year-end
            # dividend). The dashboard credits a payment to the lot still held
            # only when that lot was bought BEFORE this date, so a dividend
            # earned by a lot sold and re-bought in between is not counted
            # twice (board review 2026-09-21). None when the query does not
            # carry the Ex Date column; readers then fall back to "date".
            "ex_date": _iso_date(ct.get("exDate")),
            "symbol": (ct.get("symbol") or "").strip(),
            "con_id": int(ct.get("conid") or 0), "type": kind,
            "amount": amt, "ccy": (ct.get("currency") or "USD").strip(),
            # IB's free text, into a ledger that is PUBLISHED (and on into
            # tax_report.json). The statement carries the account number, so
            # its free text is scrubbed like the activity rows are.
            "description": ib_web.redact((ct.get("description") or "").strip()[:120]),
            "source": "flex",
        })
    return rows


def _fnum(raw, default=0.0):
    try:
        v = float(raw)
        return v if v == v else default
    except (TypeError, ValueError):
        return default


def parse_open_dividend_accruals(xml_text):
    """Flex XML -> itemized pending dividend receivables (before & after tax).

    Reads <OpenDividendAccrual> elements (skipping SUMMARY rollups). Each row
    carries ex_date, pay_date, quantity, per-share gross_rate, gross_local
    (before tax), tax_local (withholding tax, positive), net_local (after tax),
    wht_pct, currency, and fx_to_base when supplied by IB.
    """
    rows = []
    root = ET.fromstring(xml_text)
    for el in root.iter("OpenDividendAccrual"):
        if (el.get("levelOfDetail") or "").upper() == "SUMMARY":
            continue
        sym = (el.get("symbol") or "").strip()
        if not sym:
            continue
        gross = _fnum(el.get("grossAmount"))
        tax_raw = _fnum(el.get("tax"))
        tax = abs(tax_raw)
        net = _fnum(el.get("netAmount"), default=gross - tax)
        if gross == 0 and net == 0:
            continue
        fx_base = _fnum(el.get("fxRateToBase"), default=0.0)
        ex_dt = _iso_date(el.get("exDate"))
        pay_dt = _iso_date(el.get("payDate"))
        rows.append({
            "symbol": sym,
            "con_id": int(_fnum(el.get("conid"), 0)),
            "ccy": (el.get("currency") or "USD").strip(),
            "ex_date": ex_dt,
            "pay_date": pay_dt,
            "qty": round(_fnum(el.get("quantity")), 6),
            "gross_rate": round(_fnum(el.get("grossRate")), 6),
            "gross_local": round(gross, 2),
            "tax_local": round(tax, 2),
            "net_local": round(net, 2),
            "wht_pct": round(100.0 * tax / gross, 1) if gross > 0 else 0.0,
            "fx_to_base": round(fx_base, 8) if fx_base > 0 else None,
            "gross_base": round(gross * fx_base, 2) if fx_base > 0 else None,
            "tax_base": round(tax * fx_base, 2) if fx_base > 0 else None,
            "net_base": round(net * fx_base, 2) if fx_base > 0 else None,
            "code": (el.get("code") or "").strip(),
            "description": ib_web.redact((el.get("description") or "").strip()[:120]),
        })
    rows.sort(key=lambda r: (r["pay_date"] or "9999-99-99", r["ex_date"] or "9999-99-99", r["symbol"]))
    return rows


def parse_interest_accruals(xml_text):
    """Flex XML -> pending cash interest accruals by currency (<InterestAccrualsCurrency>)."""
    rows = []
    root = ET.fromstring(xml_text)
    for el in root.iter("InterestAccrualsCurrency"):
        ccy = (el.get("currency") or "").strip()
        if not ccy or ccy.upper() == "BASE_SUMMARY":
            continue
        ending = _fnum(el.get("endingAccrualBalance"))
        accrued = _fnum(el.get("interestAccrued"))
        reversal = _fnum(el.get("accrualReversal"))
        if abs(ending) < 0.005 and abs(accrued) < 0.005:
            continue
        fx_base = _fnum(el.get("fxRateToBase"), default=0.0)
        rows.append({
            "ccy": ccy,
            "from_date": _iso_date(el.get("fromDate")),
            "to_date": _iso_date(el.get("toDate")),
            "starting_local": round(_fnum(el.get("startingAccrualBalance")), 2),
            "accrued_local": round(accrued, 2),
            "reversal_local": round(reversal, 2),
            "ending_local": round(ending, 2),
            "fx_to_base": round(fx_base, 8) if fx_base > 0 else None,
            "ending_base": round(ending * fx_base, 2) if fx_base > 0 else None,
        })
    rows.sort(key=lambda r: r["ccy"])
    return rows


def parse_broker_interest(xml_text):
    """Flex XML -> settled cash interest rows (<CashTransaction type=Broker Interest ...>)."""
    rows, seen_ids = [], {}
    root = ET.fromstring(xml_text)
    for ct in root.iter("CashTransaction"):
        ctype = (ct.get("type") or "").strip()
        if ctype not in INTEREST_TYPES:
            continue
        if (ct.get("levelOfDetail") or "").upper() == "SUMMARY":
            continue
        day = (_iso_date(ct.get("settleDate")) or _iso_date(ct.get("reportDate"))
               or _iso_date(ct.get("dateTime")))
        amt = _fnum(ct.get("amount"))
        if abs(amt) < 0.005:
            continue
        tid = (ct.get("transactionID") or "").strip()
        if not tid:
            base = "i" + hashlib.sha1(
                f"{day}|{amt}|{ctype}|{ct.get('currency')}".encode()).hexdigest()[:16]
            n = seen_ids.get(base, 0) + 1
            seen_ids[base] = n
            tid = base if n == 1 else f"{base}-{n}"
        rows.append({
            "id": tid,
            "date": day,
            "ccy": (ct.get("currency") or "USD").strip(),
            "type": "broker_interest",
            "amount": round(amt, 2),
            "description": ib_web.redact((ct.get("description") or "").strip()[:120]),
            "source": "flex",
        })
    rows.sort(key=lambda r: (r["date"] or "", r["id"]), reverse=True)
    return rows


def _read_accruals_doc(path=None):
    p = Path(path) if path else ACCRUALS
    if p.exists():
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                return doc
        except Exception:
            pass
    return {"schema": "accruals/1", "live_ledger": {}, "flex": {}}


def _write_accruals_doc(doc, path=None):
    p = Path(path) if path else ACCRUALS
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = ib_web.scrub(doc)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(clean, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)


def update_live_ledger_accruals(led, base_ccy="HKD", path=None):
    """Update the hourly live_ledger block of data/accruals.json from IB /ledger."""
    import day_parts
    accr = day_parts.accruals_from_ledger(led, base_ccy=base_ccy)
    if not accr:
        return None
    rates = day_parts.rates_from_ledger(led, base_ccy=base_ccy)
    doc = _read_accruals_doc(path)
    doc["schema"] = "accruals/1"
    doc["live_ledger"] = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "base_ccy": base_ccy,
        "div_base": accr["div"],
        "int_base": accr["int"],
        "div_ccy": accr["div_ccy"],
        "int_ccy": accr["int_ccy"],
        "fx": rates,
    }
    _write_accruals_doc(doc, path)
    return doc["live_ledger"]


def _record_flex_accruals(xml_text=None, error=None, path=None):
    """Persist Flex open dividend accruals, interest accruals, paid interest, and status."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    doc = _read_accruals_doc(path)
    doc["schema"] = "accruals/1"
    fx_block = dict(doc.get("flex") or {})
    if error is not None:
        msg = ib_web.redact(str(error))[:200]
        fx_block["checked"] = now
        fx_block["status"] = "token_expired" if "token has expired" in msg.lower() else "error"
        fx_block["error"] = msg
        doc["flex"] = fx_block
        _write_accruals_doc(doc, path)
        return fx_block
    open_divs = parse_open_dividend_accruals(xml_text)
    int_accr = parse_interest_accruals(xml_text)
    int_paid = parse_broker_interest(xml_text)
    today_iso = date.today().isoformat()
    for r in open_divs:
        rate = gbp_rate_on(today_iso, r["ccy"])
        r["gbp_rate"] = rate
        if rate:
            r["gross_gbp"] = round(r["gross_local"] * rate, 2)
            r["tax_gbp"] = round(r["tax_local"] * rate, 2)
            r["net_gbp"] = round(r["net_local"] * rate, 2)
    for r in int_paid:
        rate = gbp_rate_on(r["date"], r["ccy"]) if r.get("date") else None
        r["gbp_rate"] = rate
        if rate:
            r["amount_gbp"] = round(r["amount"] * rate, 2)
    root = ET.fromstring(xml_text)
    has_open_sec = next(root.iter("OpenDividendAccruals"), None) is not None
    has_int_sec = next(root.iter("InterestAccruals"), None) is not None
    fx_block = {
        "updated": now,
        "checked": now,
        "status": "ok",
        "error": "",
        "has_open_div_section": has_open_sec,
        "has_interest_section": has_int_sec,
        "open_dividends": open_divs,
        "interest_accruals": int_accr,
        "broker_interest_paid": int_paid,
    }
    doc["flex"] = fx_block
    _write_accruals_doc(doc, path)
    return fx_block


def _append(rows):
    if not rows:
        return 0
    LEDGER.parent.mkdir(exist_ok=True)
    seen, tail_ok = set(), True
    if LEDGER.exists():
        text = LEDGER.read_text(encoding="utf-8")
        tail_ok = (not text) or text.endswith("\n")
        for line in text.splitlines():
            try:
                seen.add(json.loads(line)["id"])
            except Exception:
                pass
    new = [r for r in rows if r["id"] not in seen]
    if new:
        with LEDGER.open("a", encoding="utf-8") as f:
            if not tail_ok:
                f.write("\n")      # never glue onto a truncated tail line
            for r in new:
                f.write(json.dumps(r) + "\n")
    return len(new)


SWEEP_MARK = LEDGER.parent / ".dividends_last_sweep"
# Written on every ATTEMPT, success or not. SWEEP_MARK above is only written
# after a SUCCESSFUL fetch, so a failing day retried on every call into
# capture_if_configured - and that call sits inside publish_state. While the
# ib_commands refresh bug had publish_state running ~144x/day, that meant ~144
# Flex SendRequests a day, far above what IB's Flex Web Service tolerates. It
# answered ErrorCode 1001 "Statement could not be generated at this time", then
# escalated to "Too many failed attempts. Please review your configuration":
# a self-reinforcing failure where each retry made the limit worse and the
# sweep could never recover on its own.
ATTEMPT_MARK = LEDGER.parent / ".dividends_last_attempt"
RETRY_AFTER_S = 3600          # one hour between attempts on a failing day


def _backfill_missing_rates():
    """Retry GBP rates for rows a transient lookup failure left unstamped.
    Appends corrected copies — the loader keeps the last row per id."""
    if not LEDGER.exists():
        return 0
    latest = {}
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            latest[r["id"]] = r
        except Exception:
            pass
    fixed = []
    for r in latest.values():
        if r.get("gbp_rate") or not r.get("date"):
            continue
        rate = gbp_rate_on(r["date"], r["ccy"])
        if rate:
            r2 = dict(r, gbp_rate=rate)
            r2.pop("flags", None)
            fixed.append(r2)
    n = _append_corrections(fixed)
    if n:
        print(f"[dividends] backfilled GBP rate on {n} row(s)")
    return n


def _append_corrections(rows):
    if not rows:
        return 0
    with LEDGER.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return len(rows)


def capture_if_configured(force=False):
    """Daily pull; silent no-op without config. Returns rows appended."""
    cfg = _config()
    if not cfg:
        return 0
    today = date.today().isoformat()
    if not force and SWEEP_MARK.exists() and \
            SWEEP_MARK.read_text().strip() == today:
        return 0                                 # already swept today
    # Back off between FAILED attempts. Without this a failing day retries on
    # every publish_state, which is what rate-limited us out of the service.
    # A transient failure still gets another go later the same day, so a day's
    # dividends are not lost - it just cannot hammer.
    if not force and ATTEMPT_MARK.exists():
        try:
            if time.time() - float(ATTEMPT_MARK.read_text().strip()) < RETRY_AFTER_S:
                return 0
        except (ValueError, OSError):
            pass                                 # unreadable mark: just proceed
    try:
        ATTEMPT_MARK.write_text(str(time.time()))
    except OSError:
        pass                                     # never block the sweep on this
    try:
        xml_text = fetch_statement(*cfg)
    except Exception as e:
        try:
            _record_flex_accruals(error=e)
        except Exception:
            pass
        raise
    rows = parse_cash_transactions(xml_text)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    for r in rows:
        rate = gbp_rate_on(r["date"], r["ccy"]) if r["date"] else None
        r["gbp_rate"] = rate
        r["captured"] = now
        if not rate:
            r["flags"] = ["rate_missing"]
    n = _append(rows)
    _backfill_missing_rates()
    try:
        _record_flex_accruals(xml_text=xml_text)
    except Exception as e:
        print(f"[dividends] accruals snapshot skipped ({ib_web.redact(str(e))[:120]})")
    SWEEP_MARK.write_text(today)
    if n:
        print(f"[dividends] captured {n} new cash transaction row(s)")
    return n


if __name__ == "__main__":
    print("appended:", capture_if_configured(force="--force" in __import__("sys").argv))
