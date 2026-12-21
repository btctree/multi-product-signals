"""UK Capital Gains computation from the fills ledger.

Implements HMRC share identification for individuals (TCGA 1992 s105/s106A;
CG51550+; HS284): disposals match acquisitions in strict order
  1) same-day, 2) 30 days AFTER the disposal (earliest first, "bed & breakfast"),
  3) Section 104 pool at weighted-average cost — maintained in GBP, with each
acquisition entering at (cost + buy commission) converted at its OWN date's rate.
Gains are computed in GBP per-leg (never net-local-then-convert).

FX cash conversions (secType CASH) are outside CGT for individuals since
6 Apr 2012 (TCGA 1992 s252) — listed for reference only.

Ledger rows (data/fills_ledger.jsonl), one JSON object per line:
  {execId, ts:"YYYY-MM-DD HH:MM", date:"YYYY-MM-DD", symbol, con_id, sec_type,
   side:"BOT"|"SLD", qty, price, ccy, commission, commission_ccy,
   gbp_rate (GBP per 1 unit of ccy), gbp_rate_commission, source:"api"|"estimate",
   name, exchange, flags:[...]}
Rows with source=="estimate" or missing gbp_rate taint everything they touch:
those disposals are excluded from headline totals (basis_quality ESTIMATED).
"""
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    import uk_funds
except ImportError:                       # imported from outside execution/
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import uk_funds

REPO = Path(__file__).resolve().parent.parent
LEDGER = REPO / "data" / "fills_ledger.jsonl"
DIV_LEDGER = REPO / "data" / "dividends_ledger.jsonl"
REPORT = REPO / "data" / "tax_report.json"
# Excess reportable income of reporting funds, typed in from the funds' UK reports
ERI_FILE = Path(__file__).resolve().parent / "uk_fund_eri.json"
# the repo's share lists: a traded symbol in neither these nor the fund table is
# flagged (check_symbols) - live fills carry no name, so an ETF missing from
# uk_funds.py would otherwise be taxed as a share without a word
KNOWN_FILES = (("universe.json", "tickers"), ("company_names.json", None))
PROVISIONAL_DAYS = 31
# Dividend income is Income Tax, not CGT: £500 allowance; above it, 2026/27
# rates are 10.75% basic / 35.75% higher / 39.35% additional (ordinary+upper
# rose 2pp at 6 Apr 2026, Autumn Budget 2025). Foreign withholding is
# creditable via FTCR capped at the LOWER of the treaty rate (US 15% with
# W-8BEN) and the UK tax actually due on that dividend — dividends inside the
# £500 allowance bear 0% UK tax, so their withholding earns no credit.
DIVIDEND_ALLOWANCE_GBP = 500.0
WHT_MATCH_DAYS = 10          # withholding true-ups book days after the payment


def tax_year_of(d):
    y = d.year if (d.month, d.day) >= (4, 6) else d.year - 1
    return f"{y}/{str(y + 1)[2:]}"


def _load_ledger():
    rows = {}
    if LEDGER.exists():
        for line in LEDGER.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
                rows[r["execId"]] = r          # later lines win (corrections)
            except Exception:
                continue
    return list(rows.values())


def _gbp(row, field="price"):
    """GBP value of qty*price plus nothing else; None if no usable rate."""
    rate = row.get("gbp_rate")
    if not rate or rate <= 0:
        return None
    return row["qty"] * row[field] * rate


def _fee_gbp(row):
    rate = row.get("gbp_rate_commission") or row.get("gbp_rate") or 0
    com = row.get("commission") or 0
    return abs(com) * rate if rate > 0 else None


def _load_dividends():
    rows = {}
    if DIV_LEDGER.exists():
        for line in DIV_LEDGER.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
                rows[r["id"]] = r              # later lines win (corrections)
            except Exception:
                continue
    return list(rows.values())


def _div_fund(r):
    """(the symbol a cash row is grouped under, its fund entry or None). A fund's
    rows group under its table symbol, so SQQQ.OLD's late adjustments meet SQQQ's
    payments; every other row keeps its own symbol, exactly as before."""
    f = uk_funds.lookup(r.get("symbol"), r.get("ccy"),
                        isin=uk_funds.isin_from_text(r.get("description")))
    if f and not f.get("unknown"):
        return f["symbols"][0][0], f
    if f:                       # an ETF not in the table (uk_funds.OTHER_ETFS)
        return r.get("symbol"), f
    return r.get("symbol"), None


def dividends_section(div_rows, today=None):
    """Cash-transaction rows -> per-payment records + per-tax-year totals.

    UK treatment: the GROSS dividend is the taxable income (GBP at payment
    date); foreign withholding is shown for the FTCR claim, NEVER netted off
    the taxable amount. Rows missing a GBP rate are flagged estimated and
    excluded from headline totals (same policy as the CGT side).
    Robustness (from adversarial review): withholding matches its dividend
    within WHT_MATCH_DAYS, not exact-date; reversals (negative dividends) stay
    visible and net off the year; orphaned withholding still counts; PIL rows
    keep their type (substitute payments are NOT treaty dividends); undated
    rows are counted, never silently dropped.
    A fund (an ETF) that holds more than 60% in interest-bearing investments pays
    INTEREST for UK tax, not a dividend (ITTOIA 2005 s378A): such payments are
    marked income_type "interest" and totalled apart (interest_*), outside the
    dividend allowance; uk_funds.py records which funds."""
    undated = 0
    groups = {}                       # (symbol, date) -> dividend/pil bucket
    whts = []
    for r in div_rows:
        if not r.get("date"):
            undated += 1
            continue
        if r.get("type") == "wht":
            whts.append(r)
            continue
        if r.get("type") not in ("dividend", "pil"):
            continue
        sym, fund = _div_fund(r)
        key = (sym, r["date"])
        p = groups.setdefault(key, {"symbol": sym, "date": r["date"],
                                    "ccy": r.get("ccy"), "gross": 0.0, "wht": 0.0,
                                    "rate": None, "est": False, "types": set(),
                                    "desc": "", "fund": fund})
        p["gross"] += r.get("amount") or 0
        p["types"].add(r.get("type"))
        p["desc"] = p["desc"] or r.get("description", "")
        if not r.get("gbp_rate"):
            p["est"] = True
        elif not p["rate"]:
            p["rate"] = r["gbp_rate"]

    # attach each withholding row to the nearest same-symbol payment
    for w in whts:
        wd = date.fromisoformat(w["date"])
        wsym, wfund = _div_fund(w)
        cands = [(abs((date.fromisoformat(p["date"]) - wd).days), p)
                 for (s, _), p in groups.items() if s == wsym]
        cands = [(gap, p) for gap, p in cands if gap <= WHT_MATCH_DAYS]
        if cands:
            p = min(cands, key=lambda c: c[0])[1]
        else:                          # orphan true-up: keep it visible
            p = groups.setdefault((wsym, w["date"]),
                                  {"symbol": wsym, "date": w["date"],
                                   "ccy": w.get("ccy"), "gross": 0.0, "wht": 0.0,
                                   "rate": None, "est": False,
                                   "types": {"wht_adjustment"},
                                   "desc": w.get("description", ""), "fund": wfund})
        p["wht"] += -(w.get("amount") or 0)      # IB books WHT negative
        if not w.get("gbp_rate"):
            p["est"] = True
        elif not p["rate"]:
            p["rate"] = w["gbp_rate"]

    payments, years = [], {}
    for (_, d), p in sorted(groups.items(), key=lambda kv: kv[0][1]):
        if p["gross"] == 0 and p["wht"] == 0:
            continue
        dd = date.fromisoformat(d)
        ty = tax_year_of(dd)
        rate = p["rate"] or 0
        est = p["est"] or rate <= 0
        # estimated payments carry NO GBP figures at all — a half-stamped
        # payment must not look half-usable in the UI or CSV
        gross_gbp = round(p["gross"] * rate, 2) if not est else None
        wht_gbp = round(p["wht"] * rate, 2) if not est else None
        types = sorted(p["types"])
        ptype = types[0] if len(types) == 1 else "mixed"
        payments.append({
            "date": d, "tax_year": ty, "symbol": p["symbol"], "ccy": p["ccy"],
            "type": ptype,
            "gross_local": round(p["gross"], 2), "wht_local": round(p["wht"], 2),
            "net_local": round(p["gross"] - p["wht"], 2),
            "gbp_rate": (rate or None) if not est else None,
            "gross_gbp": gross_gbp, "wht_gbp": wht_gbp,
            "net_gbp": round(gross_gbp - wht_gbp, 2) if gross_gbp is not None else None,
            "wht_pct": round(100 * p["wht"] / p["gross"], 1) if p["gross"] else 0,
            "estimated": est, "description": p["desc"],
        })
        f = p.get("fund")
        interest = bool(f) and f.get("payout") == "interest"
        if f:
            payments[-1]["fund_isin"] = f["isin"]
            payments[-1]["income_type"] = "interest" if interest else "dividend"
            if f.get("unknown"):
                payments[-1]["income_note"] = ("a fund not in the fund table (uk_funds.py): "
                                               "interest if it held over 60% in interest-bearing "
                                               "assets - add it to the table")
            elif f.get("payout") == "unclear":
                payments[-1]["income_note"] = ("check with the fund's holdings: interest if it "
                                               "held over 60% in interest-bearing assets")
        y = years.setdefault(ty, {"payments": 0, "gross_gbp": 0.0, "wht_gbp": 0.0,
                                  "net_gbp": 0.0, "excluded_estimated": 0,
                                  "has_pil": False})
        if interest:
            # savings income, not a dividend: outside the dividend figures and allowance
            for k in ("interest_payments", "interest_excluded_estimated"):
                y.setdefault(k, 0)
            for k in ("interest_gross_gbp", "interest_wht_gbp", "interest_net_gbp"):
                y.setdefault(k, 0.0)
            y["interest_payments"] += 1
            if est:
                y["interest_excluded_estimated"] += 1
            else:
                y["interest_gross_gbp"] += gross_gbp
                y["interest_wht_gbp"] += wht_gbp or 0
                y["interest_net_gbp"] += gross_gbp - (wht_gbp or 0)
            continue
        y["payments"] += 1
        y["has_pil"] = y["has_pil"] or ptype in ("pil", "mixed")
        if est:
            y["excluded_estimated"] += 1
        else:
            y["gross_gbp"] += gross_gbp          # reversals net off (negative)
            y["wht_gbp"] += wht_gbp or 0
            y["net_gbp"] += gross_gbp - (wht_gbp or 0)
    for y in years.values():
        for k in ("gross_gbp", "wht_gbp", "net_gbp", "interest_gross_gbp",
                  "interest_wht_gbp", "interest_net_gbp"):
            if k in y:
                y[k] = round(y[k], 2)
        y["allowance_gbp"] = DIVIDEND_ALLOWANCE_GBP
        y["above_allowance_gbp"] = round(
            max(0.0, y["gross_gbp"] - DIVIDEND_ALLOWANCE_GBP), 2)
    return {"payments": payments[::-1], "years": years,
            "allowance_gbp": DIVIDEND_ALLOWANCE_GBP, "undated_rows": undated}


def _cid(row):
    """The fill's IB contract id as an int, 0 when unknown (seed rows carry 0)."""
    try:
        return int(row.get("con_id") or 0)
    except (TypeError, ValueError):
        return 0


def _ccy_known(row):
    """The fill's currency, or "" when it is not known: none recorded, or one
    fills_capture GUESSED (flag ccy_guessed - a venue with no currency mapping).
    A guessed currency is no evidence of a second security."""
    if "ccy_guessed" in (row.get("flags") or []):
        return ""
    return str(row.get("ccy") or "").upper()


def _held_together(rows):
    """True when two IB contract ids are held long AT THE SAME TIME in these
    fills - two securities, not one whose contract id changed. Fills in date and
    time order, a day's buys before its sales (one switched in a day counts as
    held together); a seed row (con_id 0) belongs to no contract id."""
    pos = {}
    order = sorted(rows, key=lambda r: (str(r.get("date") or ""), str(r.get("ts") or ""),
                                        0 if r.get("side") == "BOT" else 1))
    for r in order:
        c = _cid(r)
        if not c:
            continue
        try:
            q = float(r.get("qty") or 0)
        except (TypeError, ValueError):
            q = 0.0
        pos[c] = pos.get(c, 0.0) + (q if r.get("side") == "BOT" else -q)
        if sum(1 for v in pos.values() if v > 1e-9) > 1:
            return True
    return False


def security_keys(stocks, warnings=None):
    """{id(row): key} - which fills are ONE holding for HMRC's identification
    rules (same day, 30 days, the s104 pool: one class of shares in one company).

    The IB symbol is the holding, exactly as before, EXCEPT where the ledger
    proves a symbol is two securities:
      - it trades in two currencies (1928: Sands China on SEHK in HKD, Sekisui
        House on TSE in JPY). A fill with no known currency - none recorded,
        or one fills_capture guessed (ccy_guessed) - joins the currency its
        contract id is seen in, else stays apart and is warned about;
      - within one currency, two IB contract ids are held long at the same
        time (SAN: Santander and Sanofi, both EUR). A seed row (con_id 0) of
        such a symbol stays apart and is warned about.
    Anything else is one holding: a contract id that changes between buy and
    sale, seed rows beside a real contract id, a guessed currency on a re-buy -
    all are matched at symbol level, as the old code did. Every (symbol,
    currency) with more than one contract id is put in `warnings` either way,
    so a human checks it.

    The key is (symbol, currency or "", contract id or 0); a symbol that is
    one holding is keyed (symbol, "", 0) whatever its fills say. The real
    ledger at 2026-12-15 (57 symbols, one currency each, at most one contract
    id each) is one holding per symbol, so every figure is what it was."""
    warn = warnings if warnings is not None else []
    by_sym = {}
    for r in stocks:
        by_sym.setdefault(r.get("symbol"), []).append(r)
    out = {}
    for sym, rs in by_sym.items():
        known = sorted({_ccy_known(r) for r in rs} - {""})
        if len(known) <= 1:
            groups = {"": rs}                 # one currency: the symbol, as before
        else:
            cid_ccy = {}
            for r in rs:
                if _ccy_known(r) and _cid(r):
                    cid_ccy.setdefault(_cid(r), set()).add(_ccy_known(r))
            groups = {}
            for r in rs:
                c = _ccy_known(r)
                if not c and _cid(r) and len(cid_ccy.get(_cid(r), ())) == 1:
                    c = next(iter(cid_ccy[_cid(r)]))
                groups.setdefault(c, []).append(r)
            if "" in groups:
                warn.append("%s: %d fill(s) with no known currency, and the symbol trades "
                            "in %s - matched apart; check which security they are"
                            % (sym, len(groups[""]), " and ".join(known)))
        for c, g in groups.items():
            name = c or (known[0] if len(known) == 1 else "?")
            cids = sorted({_cid(r) for r in g if _cid(r)})
            split = len(cids) > 1 and _held_together(g)
            if len(cids) > 1:
                warn.append("%s %s: %d IB contract ids (%s) - %s"
                            % (sym, name, len(cids), ", ".join(str(x) for x in cids),
                               "held at the same time, so matched as separate securities"
                               if split else
                               "never held at the same time, so matched as ONE holding "
                               "(a contract id change, or two securities held one after "
                               "the other); check"))
            if not split:
                for r in g:
                    out[id(r)] = (sym, c, 0)
                continue
            seeds = [r for r in g if not _cid(r)]
            if seeds:
                warn.append("%s %s: %d fill(s) with no contract id cannot be told between "
                            "the securities held together - matched apart; check"
                            % (sym, name, len(seeds)))
            for r in g:
                out[id(r)] = (sym, c or (known[0] if len(known) == 1 else ""), _cid(r))
    return out


def _merge_same_day(disps):
    """One disposal per security per day - TCGA 1992 s105(1)(a), CG51560.

    All shares of one class disposed of by the same person on the same day are
    a single disposal. IB routinely splits one order into several fills - CRL's
    8-share sell on 2026-09-11 arrived as 7 + 1 - and reporting each fill as
    its own disposal overstated the SA108 disposal count.

    Merging the finished rows is exactly equivalent to matching the aggregate:
    same-day and 30-day matches consume acquisitions in the same order either
    way, and consecutive Section 104 draws on one date leave the pool's average
    cost unchanged, so the summed cost is the aggregate's cost.
    """
    merged, order = {}, []
    for d in disps:
        # the security (compute's "_sec"), not the bare IB symbol: two
        # securities sharing a symbol are two disposals on one day
        k = (d.get("_sec", d["symbol"]), d["date"])
        if k not in merged:
            merged[k] = dict(d, slices=list(d["slices"]), fills=1)
            order.append(k)
            continue
        m = merged[k]
        m["fills"] += 1
        m["qty"] += d["qty"]
        m["proceeds_local"] = round(m["proceeds_local"] + d["proceeds_local"], 2)
        for f in ("proceeds_gbp", "sell_fee_gbp", "gain_gbp"):
            m[f] = (round(m[f] + d[f], 2)
                    if m[f] is not None and d[f] is not None else None)
        m["cost_gbp"] = round(m["cost_gbp"] + d["cost_gbp"], 2)
        m["rules"] = sorted(set(m["rules"]) | set(d["rules"]))
        m["slices"] += d["slices"]
        if d["basis_quality"] == "ESTIMATED":
            m["basis_quality"] = "ESTIMATED"
        m["proceeds_estimated"] = m["proceeds_estimated"] or d["proceeds_estimated"]
        m["proceeds_unvalued"] = m["proceeds_unvalued"] or d["proceeds_unvalued"]
        m["cost_unknown"] = m["cost_unknown"] or d["cost_unknown"]
        for k_ in ("_mixed", "_fund"):
            if d.get(k_) and not m.get(k_):
                m[k_] = d[k_]
        pend = sorted(set(m.get("_eri_pending") or []) | set(d.get("_eri_pending") or []))
        if pend:
            m["_eri_pending"] = pend
        if d.get("gbp_rate") != m.get("gbp_rate"):
            m["_rate_mixed"] = True
    out = []
    for k in order:
        m = merged[k]
        m.pop("_sec", None)
        mixed = m.pop("_rate_mixed", False)
        # An unvalued disposal has no GBP rate. Leaving the first fill's rate on
        # it put 'GBP @ 0.75' beside 'NO GBP RATE', and which rate survived
        # depended on the order the fills arrived in.
        if m["proceeds_unvalued"]:
            m["gbp_rate"] = None
        if m["fills"] > 1:
            if m["qty"]:
                m["price_local"] = round(m["proceeds_local"] / m["qty"], 4)
            if mixed and m["proceeds_gbp"] and m["proceeds_local"]:
                m["gbp_rate"] = m["proceeds_gbp"] / m["proceeds_local"]
        out.append(m)
    return out


def _bare(sym):
    """A ticker as the ledger and the fund table write it: no exchange suffix."""
    return uk_funds.norm_symbol(re.sub(r"\.(T|HK|DE|PA|AS|MC|MI|SW|L|CO|ST|HE|OL|BR|LS|VI)$", "",
                                       str(sym or "").upper()))


def _known_symbols():
    out = set()
    for name, key in KNOWN_FILES:
        try:
            x = json.loads((REPO / "data" / name).read_text(encoding="utf-8"))
        except Exception:
            continue
        for t in ((x.get(key) if key else x) or []):
            out.add(_bare(t))
    return out


def _num(x):
    """A hand-typed number from uk_fund_eri.json, or None when it is not one."""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v >= 0 else None


def _load_eri(warnings=None):
    if not ERI_FILE.exists():
        return []
    try:
        return json.loads(ERI_FILE.read_text(encoding="utf-8-sig")).get("entries") or []
    except Exception as e:
        if warnings is not None:
            warnings.append("uk_fund_eri.json could not be read (%s): every excess reportable "
                            "income entry is treated as not entered" % str(e)[:120])
        return []


def _fund_of(sym, rs, warnings):
    """The fund entry (uk_funds) for one holding's fills, or None for a share."""
    ccys = [_ccy_known(r) for r in rs if _ccy_known(r)]
    ccy = max(set(ccys), key=ccys.count) if ccys else ""
    name = next((r.get("name") for r in rs if r.get("name")), None)
    f = uk_funds.lookup(sym, ccy, name=name)
    if f and f.get("con_ids"):
        odd = sorted({_cid(r) for r in rs if _cid(r) and _cid(r) not in f["con_ids"]})
        if odd:
            warnings.append("%s: IB contract id %s is not the one in uk_funds.py for %s - "
                            "check it is the same fund" % (sym, ", ".join(map(str, odd)), f["isin"]))
    return f


# What a fund disposal's gain is for UK tax (see uk_funds.py for the law).
NOTE_LOSS = ("a loss on a non-reporting fund is nil as income (reg 42) and stays an allowable "
             "capital loss; it cannot reduce offshore income gains")
NOTE_UNKNOWN = ("not in the fund table (uk_funds.py): treated as a non-reporting fund, the "
                "law's default - check HMRC's reporting-fund list")
NOTE_TRANSPARENT = ("treated as an offshore income gain to be safe: this trust holds only "
                    "bullion or coins, and if HMRC accepts it as a transparent fund no offshore "
                    "income gain arises and the gain is a capital gain (reg 29) - check with "
                    "your accountant")
NOTE_CEASED = ("the fund stopped being a reporting fund after %s: the whole gain on a later sale of "
               "units held then is an offshore income gain%s; if a reg 100 election is "
               "made in the return for the tax year containing that date, a sale and buy-back are "
               "deemed on that date, so the gain up to it is a capital gain (taxed in that year) and "
               "only the gain after it an offshore income gain; how those units are matched is not "
               "settled - check with your accountant")


def _net_words(g):
    """A sale's net result in words: never '£-0.00'."""
    if abs(g) < 0.005:
        return "a net result of nil"
    return ("a net gain of £%.2f" if g > 0 else "a net loss of £%.2f") % abs(g)


def _whole_reading(g):
    if abs(g) < 0.005:
        return ("on another reading the sale is taken as a whole: a net result of nil, so no "
                "offshore income gain")
    if g > 0:
        return ("on another reading the sale is taken as a whole: its net gain of £%.2f is the "
                "offshore income gain" % g)
    return ("on another reading the sale is taken as a whole: a net loss of £%.2f, so no offshore "
            "income gain (reg 42) and a capital loss of £%.2f" % (-g, -g))


def _slice_parts(d):
    """Each matched lot's own gain (proceeds shared by quantity), or None if a cost is unknown."""
    net = (d["proceeds_gbp"] or 0) - (d["sell_fee_gbp"] or 0)
    tot = sum(_uq(sl) for sl in d["slices"])
    if any(sl.get("cost_gbp") is None for sl in d["slices"]) or not tot:
        return None
    return [net * _uq(sl) / tot - sl["cost_gbp"] for sl in d["slices"]]


def _uq(sl):
    """A slice's unrounded quantity (the report rounds "qty" to 2 dp)."""
    return sl.get("_q", sl["qty"])


NOTE_MIXED = ("this holding also had units bought before the fund became a reporting fund; "
              "how a sale is matched against such a mixed holding is not settled - check with "
              "your accountant")


def _note_early(f, bought, day):
    """reg 17(3): units bought while the fund was not yet a reporting fund."""
    start = uk_funds.reporting_start(f, day)
    eve = date.fromordinal(start.toordinal() - 1).isoformat() if start else "the day before"
    return ("units bought %s, before the fund became a reporting fund on %s: their gain is an "
            "offshore income gain (reg 17(3)) unless they stood at a loss on %s - then no "
            "election was possible and it is a capital gain (reg 17(3)(d), reg 48(5)) - or a "
            "deemed-disposal election (reg 48) was made; check with your accountant"
            % (bought, start.isoformat() if start else "its listing date", eve))


def _fund_treatment(d):
    """Mark one (merged) fund disposal: CGT or offshore income gain."""
    f = d.pop("_fund")
    mixed = d.pop("_mixed", False)
    pending = d.pop("_eri_pending", None)
    ref = None if f.get("unknown") else uk_funds.reporting_on(f, d["date"])
    d["fund"] = {"isin": f.get("isin"), "name": f.get("name"),
                 "hmrc": ("reporting" if ref else
                          "not_in_table" if f.get("unknown") else "non_reporting"),
                 "list_date": uk_funds.LIST_DATE}
    notes = []
    early = []
    if ref:
        d["fund"]["hmrc_ref"] = ref
        # reg 17(3) Condition B: units bought while the fund was not yet a reporting
        # fund - their part of the sale only (units bought later are reporting-fund
        # units: capital gain or loss)
        for sl in d["slices"]:
            x = sl.get("acq_since") or sl.get("acq_date")
            if str(x)[:1].isdigit() and not uk_funds.reporting_throughout(f, x, d["date"]):
                early.append(sl)
    oig_type = (not ref) or bool(early)
    g = d["gain_gbp"]
    if g is None or d.get("cost_unknown"):
        d["tax_treatment"], cg, og = "unknown", None, None
        if f.get("unknown"):
            notes.append(NOTE_UNKNOWN)
    elif not ref:
        if f.get("unknown"):
            notes.append(NOTE_UNKNOWN)
        if g > 0:
            d["tax_treatment"], cg, og = "offshore_income_gain", 0.0, g
        else:
            d["tax_treatment"], cg, og = "capital_loss", g, 0.0
            notes.append(NOTE_LOSS)
        parts = _slice_parts(d)
        if parts and any(p > 0.005 for p in parts) and any(p < -0.005 for p in parts):
            up = round(sum(p for p in parts if p > 0), 2)
            down = round(-sum(p for p in parts if p < 0), 2)
            notes.append("the lots sold were at a gain and at a loss: here the sale is taken as a whole "
                         "(%s); on another reading each lot is a separate disposal: an offshore income "
                         "gain of £%.2f on the lots at a gain and a capital loss of £%.2f on those at a "
                         "loss - check with your accountant" %
                         (_net_words(g) + (", the offshore income gain" if g >= 0.005 else
                                           ", no offshore income gain" if abs(g) < 0.005 else
                                           ", a capital loss"), up, down))
            d["oig_other_reading_gbp"] = up
    elif early:
        # each lot bought before the listing taken on its own: a lot's gain is the offshore
        # income gain, a lot's loss is nil as income (reg 42) and stays a capital loss
        net = (d["proceeds_gbp"] or 0) - (d["sell_fee_gbp"] or 0)
        tot = sum(_uq(sl) for sl in d["slices"]) or 1.0
        ids = set(id(sl) for sl in early)
        eparts = [net * _uq(sl) / tot - (sl["cost_gbp"] or 0) for sl in early]
        later = any(id(sl) not in ids for sl in d["slices"])
        signs = any(p > 0.005 for p in eparts) and any(p < -0.005 for p in eparts)
        og = round(sum(p for p in eparts if p > 0), 2)
        if not later and not signs:
            og = round(max(0.0, g), 2)      # one kind of lot only: the whole gain, no penny left over
        cg = round(g - og, 2)
        d["tax_treatment"] = ("offshore_income_gain" if og > 0 else
                              "capital_gain" if cg >= 0 else "capital_loss")
        notes.append(_note_early(f, min(sl.get("acq_since") or sl.get("acq_date") for sl in early),
                                 d["date"]))
        if og > 0:
            d["oig_conditional"] = True
        if later or signs:
            notes.append("here each lot is taken on its own: only the part of the sale matched with a "
                         "lot bought before the listing can be an offshore income gain (a lot at a loss "
                         "gives none), the rest is a capital gain or loss; " + _whole_reading(g))
            if later:
                notes.append(NOTE_MIXED)
            if abs(max(g, 0.0) - og) >= 0.005:
                d["oig_other_reading_gbp"] = round(max(g, 0.0), 2)
    else:
        d["tax_treatment"], cg, og = ("capital_gain" if g >= 0 else "capital_loss"), g, None
        if mixed:
            notes.append(NOTE_MIXED)
    if not ref and f.get("transparent"):
        notes.append(NOTE_TRANSPARENT)
    gone = None if ref else uk_funds.ceased_before(f, d["date"])
    if gone and any(str(sl.get("acq_since") or sl.get("acq_date"))[:10] <= gone.isoformat()
                    for sl in d["slices"]):
        notes.append(NOTE_CEASED % (gone.isoformat(), " (the figure here)"
                                    if d["tax_treatment"] == "offshore_income_gain" else ""))
    if pending:
        d["eri_pending"] = pending
        notes.append("its cost leaves out the excess reportable income for the period ended %s, "
                     "not entered yet (uk_fund_eri.json): the gain will be lower once it is "
                     "(reg 99)" % ", ".join(pending))
    d["cgt_gain_gbp"] = round(cg, 2) if cg is not None else None
    if oig_type:
        d["oig_gbp"] = round(og, 2) if og is not None else None
    if notes:
        d["fund_note"] = "; ".join(notes)
    for sl in d["slices"]:
        sl.pop("_q", None)


def compute(rows=None, today=None, div_rows=None, eri=None):
    """Pure computation: ledger rows -> report dict."""
    rows = _load_ledger() if rows is None else rows
    div_rows = _load_dividends() if div_rows is None else div_rows
    load_warnings = []
    eri = _load_eri(load_warnings) if eri is None else eri
    eri_map = {(e.get("isin"), e.get("period_end")): e for e in eri if isinstance(e, dict)}
    eri_items = []
    today = today or date.today()
    stocks = [r for r in rows if r.get("sec_type") != "CASH"]
    fx = [r for r in rows if r.get("sec_type") == "CASH"]

    # Matched per SECURITY (security_keys), not per IB symbol: a symbol two
    # securities share is two holdings. Sorted by symbol first, so a ledger with
    # no such clash is processed in exactly the order it always was.
    warnings = list(load_warnings)
    known, check_syms = _known_symbols(), set()
    keys = security_keys(stocks, warnings)
    by_sec = {}
    for r in stocks:
        by_sec.setdefault(keys[id(r)], []).append(r)
    n_secs = {}
    for k in by_sec:
        n_secs[k[0]] = n_secs.get(k[0], 0) + 1

    disposals_out, open_out = [], []

    for sec, rs in sorted(by_sec.items(), key=lambda kv: (str(kv[0][0]), kv[0][1], kv[0][2])):
        sym = sec[0]
        # Only where a symbol is shared: a label telling the securities apart.
        # Absent otherwise, so the report is unchanged for every other symbol.
        label = None
        if n_secs[sym] > 1:
            label = "%s %s" % (sym, sec[1] or "?") + (" conid %s" % sec[2] if sec[2] else "")
        acqs = sorted([dict(r, remaining=r["qty"]) for r in rs if r["side"] == "BOT"],
                      key=lambda r: (r["date"], r.get("ts", "")))
        disps = sorted([dict(r, remaining=r["qty"]) for r in rs if r["side"] == "SLD"],
                       key=lambda r: (r["date"], r.get("ts", "")))
        matches = {id(d): [] for d in disps}

        # A fund (uk_funds.py). Its units are pooled like shares only while it is
        # an HMRC reporting fund for the whole holding; a non-reporting fund's
        # units are "relevant securities" (TCGA s106A(10)(c)): no s104 pool,
        # matched last in, first out after the 30-day rule (s104(3),
        # s106A(5)-(6); HMRC CG51565). Decided per holding in step 3.
        fund = _fund_of(sym, rs, warnings)
        if not fund and known and _bare(sym) not in known:
            check_syms.add("%s %s" % (sym, _ccy_known(rs[0]) or "?"))

        def take(d, a, rule):
            q = min(d["remaining"], a["remaining"])
            if q <= 0:
                return
            d["remaining"] -= q
            a["remaining"] -= q
            rate = a.get("gbp_rate") or 0
            fee = _fee_gbp(a)
            # uplift_pu: excess reportable income added to the cost (reg 99), per unit
            # (the uplift added on its own: a share's cost is exactly what it always was)
            cost = ((q * a["price"] * rate + q * a.get("uplift_pu", 0.0) + (fee or 0) * q / a["qty"])
                    if rate > 0 else None)
            est = a.get("source") == "estimate" or cost is None
            matches[id(d)].append({"rule": rule, "qty": q, "acq_date": a["date"],
                                   "cost_gbp": cost, "estimated": est, "cost_unknown": cost is None,
                                   "acq_price": a["price"], "acq_rate": rate or None})
            if fund:        # the unrounded quantity, for the lot split (dropped before output)
                matches[id(d)][-1]["_q"] = q

        # 1) same-day for EVERY disposal, then 2) 30-day after (earliest first).
        # Two passes, not one. s106A(9) makes the 30-day rule "subject to" the
        # same-day rule in s105(1), so an acquisition on the same day as a LATER
        # disposal belongs to that disposal first. The single pass let an earlier
        # disposal's 30-day search take it: sell on 07-01, buy + sell on 07-05
        # gave 07-01 the 30-day match and pushed 07-05 onto the pool - the right
        # year total within one tax year, but across 5 April it moves gain into
        # the wrong year. Board review 2026-09-11; pre-existing.
        for d in disps:
            for a in acqs:
                if a["date"] == d["date"]:
                    take(d, a, "same_day")
        for d in disps:
            dd = date.fromisoformat(d["date"])
            for a in acqs:
                ad = date.fromisoformat(a["date"])
                if dd < ad <= dd + timedelta(days=30):
                    take(d, a, "30_day")

        # 3) what the same-day and 30-day rules left: a share's units join the s104
        # pool; a NON-reporting fund's are matched with the latest earlier purchase
        # first, no pool. Decided per HOLDING - from when units are held until none
        # are - so a round trip closed long ago does not decide how a later holding
        # is taxed (review 21 Dec 2026).
        # (a fund drops a floating-point leftover; a share keeps exactly its old matching)
        thr = 1e-9 if fund else 0.0
        steps = ([("A", date.fromisoformat(a["date"]), a) for a in acqs if a["remaining"] > thr] +
                 [("D", date.fromisoformat(d["date"]), d) for d in disps if d["remaining"] > thr])
        steps.sort(key=lambda e: (e[1], 0 if e[0] == "A" else 2))
        # pass 1, quantities only (the same whichever way units are matched): the
        # holdings, and the units held at each reporting-period end - counted after
        # the 30-day rule, so a sale before a period end matched with a purchase
        # after it leaves those units held at the period end (reg 94(3A))
        pes = []
        if fund and not fund.get("unknown") and fund.get("reporting"):
            pes = [pe for pe in uk_funds.period_ends(fund, date.fromisoformat(min(r["date"] for r in rs)),
                                                     today)
                   if uk_funds.reporting_on(fund, pe)]
        holds, hold_of, held_at = [], {}, {}
        held, k = 0.0, 0
        for kind, dt_, r in steps:
            while k < len(pes) and pes[k] < dt_:
                held_at[pes[k]] = (held, len(holds) - 1 if held > 1e-9 else None)
                k += 1
            if kind == "A":
                if held < 1e-9:
                    holds.append([dt_, None])
                held += r["remaining"]
                hold_of[id(r)] = len(holds) - 1
            elif held > 1e-9:
                hold_of[id(r)] = len(holds) - 1
                held -= min(r["remaining"], held)
                if held < 1e-9:
                    held = 0.0
                    holds[-1][1] = dt_
        while k < len(pes):
            held_at[pes[k]] = (held, len(holds) - 1 if held > 1e-9 else None)
            k += 1
        # A holding begun while the fund was not a reporting fund is matched as
        # relevant securities (units bought before a listing taint it: reg 17(3));
        # one begun while it was reporting stays pooled, even if the fund later stops
        # reporting - so a sale already made is never re-matched (that later case is
        # marked for the accountant: reg 100)
        rel = [bool(fund) and bool(fund.get("unknown") or not uk_funds.reporting_on(fund, h[0]))
               for h in holds]
        eri_events, eri_pending = (_eri_for(sym, fund, rs, held_at, eri_map, today, eri_items, warnings)
                                   if pes else ([], []))
        # pass 2: match; an excess-income cost uplift counts before a sale on the
        # same day (reg 99(5))
        events = sorted(steps + eri_events, key=lambda e: (e[1], {"A": 0, "E": 1, "D": 2}[e[0]]))
        pool_qty, pool_cost, pool_est, pool_unknown = 0.0, 0.0, False, False
        pool_since = None
        lots = []                   # a non-reporting holding's purchases
        for kind, dt_, r in events:
            if kind == "E":
                if r["hold"] is not None and rel[r["hold"]]:
                    for a in lots:              # the units held at the period end
                        if a["remaining"] > 1e-9 and a["date"] <= r["pe"]:
                            a["uplift_pu"] = a.get("uplift_pu", 0.0) + r["cost_gbp"] / r["units"]
                elif pool_qty > 1e-9:
                    pool_cost += r["cost_gbp"]
                continue
            h = hold_of.get(id(r))
            if kind == "A" and rel[h]:
                lots.append(r)
                continue
            if kind == "D" and h is not None and rel[h]:
                for a in sorted((a for a in lots if a["remaining"] > 1e-9),
                                key=lambda a: (a["date"], a.get("ts", "")), reverse=True):
                    take(r, a, "lifo")
                if r["remaining"] > thr:
                    matches[id(r)].append({"rule": "unmatched", "qty": r["remaining"],
                                           "acq_date": "unknown", "cost_gbp": None,
                                           "cost_unknown": True, "estimated": True,
                                           "acq_price": None, "acq_rate": None})
                    r["remaining"] = 0
                continue
            if kind == "A" and r["remaining"] > 0:
                if pool_qty < 1e-9:
                    pool_since = r["date"]
                rate = r.get("gbp_rate") or 0
                fee = _fee_gbp(r)
                if rate > 0 and fee is not None:
                    add_cost = r["remaining"] * r["price"] * rate + fee * r["remaining"] / r["qty"]
                else:
                    add_cost = 0.0
                    pool_est = True
                    pool_unknown = True      # no GBP rate: this lot's cost is UNKNOWN, not estimated
                if r.get("source") == "estimate":
                    pool_est = True
                pool_qty += r["remaining"]
                pool_cost += add_cost
                r["remaining"] = 0
            elif kind == "D" and r["remaining"] > 0:
                q = min(r["remaining"], pool_qty)
                if q > 0:
                    avg = pool_cost / pool_qty if pool_qty else 0.0
                    matches[id(r)].append({"rule": "s104_pool", "qty": q,
                                           "acq_date": "S104 pool",
                                           "cost_gbp": q * avg,
                                           "estimated": pool_est, "cost_unknown": pool_unknown,
                                           "acq_price": None, "acq_rate": None})
                    if fund:
                        matches[id(r)][-1]["_q"] = q
                    if fund:                    # when the pooled units were first held
                        matches[id(r)][-1]["acq_since"] = pool_since
                    pool_qty -= q
                    pool_cost -= q * avg
                    if pool_qty < 1e-9:
                        # The pool is empty, so whatever tainted it has been sold. A later lot
                        # must start a clean pool: otherwise one rate-less or seeded purchase
                        # marks every future sale of the symbol, and fully valued gains fall
                        # out of the SA108 test. (pool_est never reset either - pre-existing.)
                        pool_qty, pool_cost, pool_est, pool_unknown = 0.0, 0.0, False, False
                        pool_since = None
                    r["remaining"] -= q
                if r["remaining"] > thr:        # nothing left to match against
                    matches[id(r)].append({"rule": "unmatched", "qty": r["remaining"],
                                           "acq_date": "unknown", "cost_gbp": None, "cost_unknown": True,
                                           "estimated": True,
                                           "acq_price": None, "acq_rate": None})
                    r["remaining"] = 0

        for d in disps:
            dd = date.fromisoformat(d["date"])
            slices = matches[id(d)]
            rate = d.get("gbp_rate") or 0
            proceeds = d["qty"] * d["price"] * rate if rate > 0 else None
            sell_fee = _fee_gbp(d)
            est = (d.get("source") == "estimate" or proceeds is None or sell_fee is None
                   or any(s["estimated"] for s in slices))
            cost = sum(s["cost_gbp"] or 0 for s in slices)
            cost_unknown = any(sl.get("cost_unknown") for sl in slices)
            # An unknown cost is not a zero cost. Proceeds minus a £0 cost printed the
            # whole sale as gain on the disposal's own row (SNOW with a rate-less buy:
            # '+£1,683.55') even while the year totals kept it out. The gain is unknown.
            gain = ((proceeds - (sell_fee or 0) - cost)
                    if (proceeds is not None and not cost_unknown) else None)
            disposals_out.append({
                "symbol": sym, "name": d.get("name", ""), "ccy": d.get("ccy"),
                "date": d["date"], "tax_year": tax_year_of(dd), "qty": d["qty"],
                "price_local": d["price"], "proceeds_local": round(d["qty"] * d["price"], 2),
                "gbp_rate": rate or None,
                "proceeds_gbp": round(proceeds, 2) if proceeds is not None else None,
                "sell_fee_gbp": round(sell_fee, 2) if sell_fee is not None else None,
                "cost_gbp": round(cost, 2),
                "gain_gbp": round(gain, 2) if gain is not None else None,
                "rules": sorted({s["rule"] for s in slices}),
                "slices": [{k: (round(v, 2) if isinstance(v, float) and k != "_q" else v)
                            for k, v in s.items()} for s in slices],
                "basis_quality": "ESTIMATED" if est else "captured",
                # Distinct from basis_quality: most estimated disposals are real sales
                # whose COST was seeded. Only a pre-coverage seed SELL row has estimated
                # proceeds too - 3 of the 11 estimated 2026/27 disposals.
                "proceeds_estimated": d.get("source") == "estimate",
                # No GBP rate at all: the sale's GBP value is UNKNOWN, not estimated,
                # and it cannot be in any GBP total. Kept separate so the page can say
                # the SA108 figures exclude it rather than imply it is in them.
                "proceeds_unvalued": proceeds is None,
                # Some slice's cost is UNKNOWN - a purchase with no GBP rate, or more
                # sold than the ledger holds. Its cost would otherwise sum as £0 and the
                # whole proceeds would read as gain, which must not reach the SA108 test.
                "cost_unknown": cost_unknown,
                "provisional_until": (dd + timedelta(days=PROVISIONAL_DAYS)).isoformat()
                    if (today - dd).days < PROVISIONAL_DAYS else None,
                "_sec": sec,
            })
            if label:
                disposals_out[-1]["security"] = label
            if fund:
                disposals_out[-1]["_fund"] = fund
                h = hold_of.get(id(d))
                if h is not None and rel[h] and uk_funds.reporting_on(fund, dd):
                    disposals_out[-1]["_mixed"] = True
                pend = [pe for pe, ph in eri_pending if ph is not None and ph == h and d["date"] > pe
                        and (not rel[h] or any(sl["rule"] == "lifo" and sl["acq_date"] <= pe
                                               for sl in matches[id(d)]))]
                if pend:
                    disposals_out[-1]["_eri_pending"] = pend

        left = [a for a in lots if a["remaining"] > 1e-9]
        open_qty, open_cost, open_est = pool_qty, pool_cost, pool_est
        for a in left:
            rate, fee = a.get("gbp_rate") or 0, _fee_gbp(a)
            if rate > 0 and fee is not None:
                open_cost += (a["remaining"] * a["price"] * rate + a["remaining"] * a.get("uplift_pu", 0.0) +
                              fee * a["remaining"] / a["qty"])
            else:
                open_est = True
            open_est = open_est or a.get("source") == "estimate"
            open_qty += a["remaining"]
        if open_qty > 0.0001:
            open_out.append({"symbol": sym, "qty": round(open_qty, 4),
                             "cost_gbp": round(open_cost, 2),
                             "estimated": open_est})
            if label:
                open_out[-1]["security"] = label
            if fund:
                st = (None if fund.get("unknown")
                      else uk_funds.reporting_on(fund, today))
                open_out[-1]["fund"] = {"isin": fund.get("isin"), "name": fund.get("name"),
                                        "hmrc": ("reporting" if st else "not_in_table"
                                                 if fund.get("unknown") else "non_reporting"),
                                        "list_date": uk_funds.LIST_DATE}
                open_out[-1]["held_since"] = min([x for x in [pool_since] + [a["date"] for a in left]
                                                  if x], default=None)
                notes = []
                early = sorted(a["date"] for a in left
                               if not uk_funds.reporting_throughout(fund, a["date"], today))
                if st and early:
                    notes.append(_note_early(fund, early[0], today))
                elif st and holds and rel[-1]:
                    notes.append(NOTE_MIXED)
                if not st and fund.get("unknown"):
                    notes.append(NOTE_UNKNOWN)
                if not st and fund.get("transparent"):
                    notes.append(NOTE_TRANSPARENT)
                gone = None if (st or fund.get("unknown")) else uk_funds.ceased_before(fund, today)
                hs = open_out[-1]["held_since"]
                if gone and hs and str(hs)[:10] <= gone.isoformat():
                    notes.append(NOTE_CEASED % (gone.isoformat(), ""))
                if notes:
                    open_out[-1]["fund_note"] = "; ".join(notes)

    disposals_out = _merge_same_day(disposals_out)
    for d in disposals_out:
        if "_fund" in d:
            _fund_treatment(d)

    # ---- per-tax-year summaries ----
    # Two sets of totals. The original fields stay captured-basis only,
    # exactly as before. The all_* fields count every disposal, because HMRC's
    # SA108 triggers do: disposals WORTH more than £50,000, or chargeable gains
    # BEFORE losses above the annual exempt amount (SA108 notes 2025-26). On
    # 2026/27 the captured-only figures showed proceeds £11,195 against a true
    # £26,116, and a net GAIN of £262 against a best-estimate net LOSS of
    # £1,048 - the seed-basis disposals carry the year's largest losses.
    years = {}
    for d in disposals_out:
        # A fund disposal's CGT figure: an offshore income gain is income, so its
        # CGT gain is nil (reg 45 takes it off the proceeds); its loss stays a
        # capital loss. A share's is its gain, as before.
        cg = d["cgt_gain_gbp"] if "tax_treatment" in d else d["gain_gbp"]
        y = years.setdefault(d["tax_year"], {"disposals": 0, "proceeds_gbp": 0.0,
                                             "gains_gbp": 0.0, "losses_gbp": 0.0,
                                             "excluded_estimated": 0,
                                             "excluded_est_net_gbp": 0.0,
                                             "all_proceeds_gbp": 0.0,
                                             "all_gains_gbp": 0.0,
                                             "all_losses_gbp": 0.0,
                                             "proceeds_estimated": 0,
                                             "proceeds_unvalued": 0,
                                             "cost_unknown": 0,
                                             "in_gains": 0,
                                             "est_in_gains": 0,
                                             "est_in_gains_net_gbp": 0.0})
        y["disposals"] += 1
        if d["proceeds_gbp"] is not None:
            y["all_proceeds_gbp"] += d["proceeds_gbp"]
        if d.get("proceeds_estimated"):
            y["proceeds_estimated"] += 1
        if d.get("proceeds_unvalued"):
            y["proceeds_unvalued"] += 1
        # Only sales whose proceeds ARE valued: the page's note says 'the proceeds
        # still count', which is false for a sale that also has no GBP rate - and
        # that one is already reported by the unvalued note.
        if d.get("cost_unknown") and not d.get("proceeds_unvalued"):
            y["cost_unknown"] += 1
        # the page must never derive these by subtraction: an unvalued or
        # unknown-cost sale is in NO gains figure, and saying so needs the
        # exact set that IS in them
        if cg is not None and not d.get("cost_unknown"):
            y["in_gains"] += 1
            if d["basis_quality"] == "ESTIMATED":
                y["est_in_gains"] += 1
                y["est_in_gains_net_gbp"] += cg
            if cg >= 0:
                y["all_gains_gbp"] += cg
            else:
                y["all_losses_gbp"] += -cg
        if d["basis_quality"] == "captured" and cg is not None:
            y["proceeds_gbp"] += d["proceeds_gbp"]
            if cg >= 0:
                y["gains_gbp"] += cg
            else:
                y["losses_gbp"] += -cg
        else:
            y["excluded_estimated"] += 1
            if cg is not None:
                y["excluded_est_net_gbp"] += cg
        if "tax_treatment" in d:
            # Offshore income gains: income tax, not CGT (SA106, not SA108).
            # Fields only in a year with a fund disposal: other years keep their shape.
            for k in ("fund_disposals", "oig_disposals", "oig_estimated", "oig_unvalued",
                      "oig_conditional", "eri_pending", "oig_other_reading"):
                y.setdefault(k, 0)
            for k in ("oig_gbp", "all_oig_gbp", "oig_other_reading_gbp", "oig_other_reading_this_gbp"):
                y.setdefault(k, 0.0)
            y["fund_disposals"] += 1
            if d.get("oig_other_reading_gbp") is not None:
                # a sale that can be read two ways (see its note): both figures
                y["oig_other_reading"] += 1
                y["oig_other_reading_gbp"] += d["oig_other_reading_gbp"]
                y["oig_other_reading_this_gbp"] += d.get("oig_gbp") or 0.0
            if d.get("oig_conditional"):
                y["oig_conditional"] += 1
            if d.get("eri_pending"):
                y["eri_pending"] += 1
            if d["tax_treatment"] == "offshore_income_gain":
                y["oig_disposals"] += 1
                y["all_oig_gbp"] += d["oig_gbp"]
                if d["basis_quality"] == "captured":
                    y["oig_gbp"] += d["oig_gbp"]
                else:
                    y["oig_estimated"] += 1
            elif d["tax_treatment"] == "unknown" and "oig_gbp" in d:
                y["oig_unvalued"] += 1
    for y in years.values():
        for k in ("proceeds_gbp", "gains_gbp", "losses_gbp", "excluded_est_net_gbp",
                  "all_proceeds_gbp", "all_gains_gbp", "all_losses_gbp",
                  "est_in_gains_net_gbp", "oig_gbp", "all_oig_gbp"):
            if k in y:
                y[k] = round(y[k], 2)
        y["net_gain_gbp"] = round(y["gains_gbp"] - y["losses_gbp"], 2)
        y["all_net_gain_gbp"] = round(y["all_gains_gbp"] - y["all_losses_gbp"], 2)

    fx_out = [{"date": r["date"], "symbol": r.get("symbol"), "qty": r["qty"],
               "price": r["price"], "ccy": r.get("ccy"),
               "gbp_value": round(_gbp(r), 2) if _gbp(r) else None,
               "side": r["side"]} for r in sorted(fx, key=lambda r: r["date"])]

    cov = min((r["date"] for r in rows if r.get("source") != "estimate"), default=None)
    rep = {"generated": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
           "coverage_start": cov, "years": years, "disposals": disposals_out,
           "open_positions": open_out, "fx_conversions": fx_out,
           "dividends": dividends_section(div_rows, today)}
    if check_syms:
        rep["check_symbols"] = sorted(check_syms)
    # Only when there is something to check (security_keys): a report with
    # none keeps exactly its old shape.
    if warnings:
        rep["warnings"] = warnings
    if eri_items:
        rep["eri"] = _eri_section(eri_items)
        # excess reportable income is income of its kind: a dividend uses the £500
        # dividend allowance too; a bond fund's is interest (savings income)
        for ty, ey in rep["eri"]["years"].items():
            y = rep["dividends"]["years"].get(ty)
            if y is not None and (ey["dividend_gbp"] or ey["interest_gbp"]):
                y["eri_dividend_gbp"], y["eri_interest_gbp"] = ey["dividend_gbp"], ey["interest_gbp"]
                y["above_allowance_gbp"] = round(max(0.0, y["gross_gbp"] + ey["dividend_gbp"]
                                                     - DIVIDEND_ALLOWANCE_GBP), 2)
    return rep


def _eri_for(sym, fund, rs, held_at, eri_map, today, items, warnings):
    """Excess reportable income of a reporting fund (regs 94, 99): one item per
    reporting-period end at which the account held units (held_at: units and
    holding, counted after the 30-day rule - reg 94(3A)), valued from
    uk_fund_eri.json, or marked missing. Returns the cost-uplift events - each on
    the fund distribution date, or just before an earlier sale after the period
    end (reg 99(4)-(5)) - and the (period end, holding) pairs still to be valued."""
    events, pending = [], []
    for pe in sorted(held_at):
        units, hold = held_at[pe]
        if units <= 1e-9:
            continue
        dd = uk_funds.distribution_date(pe)
        it = {"symbol": sym, "isin": fund["isin"], "period_end": pe.isoformat(),
              "distribution_date": dd.isoformat(), "tax_year": tax_year_of(dd),
              "units": round(units, 4),
              "income_type": "interest" if fund.get("payout") == "interest" else "dividend"}
        e = eri_map.get((fund["isin"], pe.isoformat()))
        if e is not None:
            per = _num(e.get("per_unit"))
            rate = _num(e.get("gbp_rate"))
            if per is None or (e.get("gbp_rate") is not None and rate is None):
                warnings.append("uk_fund_eri.json: %s period ended %s - per_unit or gbp_rate is "
                                "not a number; treated as not entered" % (sym, pe.isoformat()))
                e = None
                it["entry_rejected"] = True
        if e is None:
            it["missing"] = True
            if today < dd:              # the fund has 6 months to publish its report
                it["awaiting_report"] = True
            pending.append((pe.isoformat(), hold))
        else:
            it.update({"per_unit": per, "ccy": e.get("ccy"), "gbp_rate": rate,
                       "income_local": round(units * per, 2), "source": e.get("source")})
            gbp = 0.0 if per == 0 else (units * per * rate if rate else None)
            it["income_gbp"] = round(gbp, 2) if gbp is not None else None
            if gbp is None:
                pending.append((pe.isoformat(), hold))
            elif gbp:
                later = [date.fromisoformat(r["date"]) for r in rs
                         if r["side"] == "SLD" and r["date"] > pe.isoformat()]
                at = min([dd] + later)
                events.append(("E", at, {"cost_gbp": gbp, "units": units, "pe": pe.isoformat(),
                                         "hold": hold}))
        items.append(it)
    return events, pending


def _eri_section(items):
    years = {}
    for it in items:
        y = years.setdefault(it["tax_year"], {"items": 0, "missing": 0, "unvalued": 0,
                                              "dividend_gbp": 0.0, "interest_gbp": 0.0})
        y["items"] += 1
        if it.get("missing"):
            y["missing"] += 1
        elif it.get("income_gbp") is None:
            y["unvalued"] += 1
        else:
            y[it["income_type"] + "_gbp"] += it["income_gbp"]
    for y in years.values():
        y["dividend_gbp"], y["interest_gbp"] = round(y["dividend_gbp"], 2), round(y["interest_gbp"], 2)
    return {"items": items, "years": years}


def build_report():
    rep = compute()
    REPORT.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    return rep


if __name__ == "__main__":
    r = build_report()
    print("tax_report.json:", len(r["disposals"]), "disposals,",
          len(r["open_positions"]), "open,", len(r["fx_conversions"]), "fx rows")
