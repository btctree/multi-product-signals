"""UK tax status of the funds (ETFs) this account holds or can hold.

Every ETF here is an "offshore fund" for UK tax (TIOPA 2010 s355-356; HMRC
IFM12282 - ETFs trade at or near net asset value). An offshore fund is a
NON-reporting fund unless HMRC has approved it as a reporting fund (Offshore
Funds (Tax) Regulations 2009, SI 2009/3001, reg 4(2)), and that changes the tax:

  reporting fund       a sale is a capital gain or loss (CGT, s104 pool as for
                       shares). Each year the fund also reports "excess reportable
                       income": income to every holder at the end of its
                       reporting period, even though nothing is paid, taxed on
                       the "fund distribution date" 6 months later (regs 94(3)-(4))
                       and added to the cost for CGT on that date (reg 99).
  non-reporting fund   a gain is an "offshore income gain": INCOME, charged under
                       ITTOIA 2005 Part 5 Ch 8 (regs 17-18) at income tax rates
                       (not savings income, ITA 2007 s18; no CGT annual exempt
                       amount, TCGA s1K; capital losses cannot reduce it, HMRC
                       IFM13550). A LOSS is nil for this purpose (reg 42) and
                       stays an allowable capital loss. The units are "relevant
                       securities" (TCGA s106A(10)(c)): no s104 pool; a sale is
                       matched with buys in the next 30 days, then with later
                       buys before earlier ones (s106A(5)-(6)). Reported on the
                       SA106 Foreign pages ("Gains on disposal of holdings in
                       offshore funds", box 56 of the 2025-26 form).
  status changed       a gain on a fund that is reporting at the sale but was not
                       when the units were bought is still an offshore income
                       gain, unless the holder elected a deemed disposal (reg
                       17(3), reg 48).

Payouts: a fund holding more than 60% of its assets in interest-bearing
investments at any time in the period (ITTOIA 2005 s378A, CTA 2009 s494) pays
INTEREST for UK tax (savings income), not a dividend. "payout" below records
that from each fund's holdings (research 21 Dec 2026, from the issuers'
reports): "interest", "dividend", "none" (pays nothing) or "unclear".

THE LIST. HMRC's "Approved offshore reporting funds" list (gov.uk, updated
monthly; file 20261204_Master-Weblist.ods, dated 4 Dec 2026) was searched for
every fund below by ISIN, CUSIP, issuer trust and name. Only GLD, QQQ, SMH,
SHY, GDX, IEF, KWEB, PPLT and PALL are on it, none ceased. To refresh: download the latest list
from gov.uk ("offshore funds: list of reporting funds"), search each ISIN, and
update `reporting` (from / to dates, HMRC share-class ref) and LIST_DATE. A fund
the bot can buy must have an entry here (test_uk_funds.py t8 checks V19's funds).

OPEN POINTS, shown on the Tax tab for the accountant: whether a US fund set up
as a trust pays dividends (reg 95) or miscellaneous income (reg 96(3)(b); HMRC
HS265); "transparent": "unclear" marks a trust holding bullion or coins (SLV,
3042, 3046), on which no offshore income gain arises if HMRC accepts it as a
transparent fund (reg 29) - treated here as a non-reporting fund, to be safe.

Not tax advice: an accountant should confirm the points the Tax tab marks.
"""
import re
from datetime import date

LIST_DATE = "2026-12-04"
LIST_SOURCE = ("HMRC, Approved offshore reporting funds (gov.uk), "
               "20261204_Master-Weblist.ods")

# Other ETFs the repo's lists name (data/company_names.json, the stock-list
# file) that are NOT in the table above: if one is ever bought it is taxed as a
# non-reporting fund and flagged "not in table" until it gets a full entry.
# test_uk_funds.py checks every fund-like name in company_names.json is covered.
OTHER_ETFS = frozenset("""
AGG ARKK BITX CPER DBA DBC EEM EFA EMB ETHA EWJ FAS FXI HYG IBIT IWM LQD NVDL QLD SOXL
SPXL SSO TECL TIP TMF TNA UDOW UGL UNG UPRO USO UUP VGK VOO VTI XLB XLF XLI XLP XLU XLV XLY
""".split())

# isin -> entry. symbols: (IB symbol, currency); con_ids: IB contract ids seen
# for it; reporting: [(from, to or None, HMRC share-class ref)], empty = not on
# HMRC's list; fye: the fund's financial year end ("MM-DD", "02-L" = last day of
# February), the end of its reporting period.
FUNDS = {
    "US74347X8496": {"name": "ProShares Short 20+ Year Treasury", "symbols": [("TBF", "USD")],
                     "con_ids": [67531165], "reporting": [], "payout": "interest", "fye": "05-31"},
    "US97717W4713": {"name": "WisdomTree Bloomberg U.S. Dollar Bullish Fund",
                     "symbols": [("USDU", "USD")], "con_ids": [140149911], "reporting": [],
                     "payout": "interest", "fye": "08-31"},
    "US78468R6633": {"name": "SPDR Bloomberg 1-3 Month T-Bill ETF", "symbols": [("BIL", "USD")],
                     "reporting": [], "payout": "interest", "fye": "06-30"},
    "US78463V1070": {"name": "SPDR Gold Shares", "symbols": [("GLD", "USD")],
                     "reporting": [("2011-10-01", None, "S0137-0001")], "payout": "none",
                     "fye": "09-30"},
    "US46428Q1094": {"name": "iShares Silver Trust", "symbols": [("SLV", "USD")], "reporting": [],
                     "payout": "none", "fye": "12-31", "transparent": "unclear"},
    "US46090F1003": {"name": "Invesco Optimum Yield Diversified Commodity Strategy No K-1 ETF",
                     "symbols": [("PDBC", "USD")], "reporting": [], "payout": "interest",
                     "fye": "10-31"},
    "US4642874329": {"name": "iShares 20+ Year Treasury Bond ETF", "symbols": [("TLT", "USD")],
                     "reporting": [], "payout": "interest", "fye": "02-L"},
    "US46090E1038": {"name": "Invesco QQQ Trust", "symbols": [("QQQ", "USD")],
                     "reporting": [("2024-10-01", None, "I0163-0001")], "payout": "dividend",
                     "fye": "09-30"},
    "US92189F6768": {"name": "VanEck Semiconductor ETF", "symbols": [("SMH", "USD")],
                     "reporting": [("2011-12-20", None, "V0046-0021")], "payout": "dividend",
                     "fye": "09-30"},
    "US81369Y8030": {"name": "Technology Select Sector SPDR Fund", "symbols": [("XLK", "USD")],
                     "reporting": [], "payout": "dividend", "fye": "09-30"},
    "US4642874576": {"name": "iShares 1-3 Year Treasury Bond ETF", "symbols": [("SHY", "USD")],
                     "reporting": [("2024-03-01", None, "I0134-0022")], "payout": "interest",
                     "fye": "02-L"},
    # in the engine's ETF list; on HMRC's list (4 Dec 2026), refs from it
    "US5007673065": {"name": "KraneShares CSI China Internet ETF", "symbols": [("KWEB", "USD")],
                     "reporting": [("2024-04-01", None, "K0058-0002")], "payout": "dividend",
                     "fye": "03-31"},
    "US0032601066": {"name": "abrdn Physical Platinum Shares ETF", "symbols": [("PPLT", "USD")],
                     "reporting": [("2016-01-01", None, "A0436-0001")], "payout": "none",
                     "fye": "12-31", "transparent": "unclear"},
    "US0032621023": {"name": "abrdn Physical Palladium Shares ETF", "symbols": [("PALL", "USD")],
                     "reporting": [("2016-01-01", None, "A0435-0001")], "payout": "none",
                     "fye": "12-31", "transparent": "unclear"},
    "HK0001009700": {"name": "ChinaAMC Bitcoin ETF", "symbols": [("3042", "HKD")], "reporting": [],
                     "payout": "none", "fye": "12-31", "transparent": "unclear"},
    "HK0001009734": {"name": "ChinaAMC Ether ETF", "symbols": [("3046", "HKD")], "reporting": [],
                     "payout": "none", "fye": "12-31", "transparent": "unclear"},
    "US46436E7186": {"name": "iShares 0-3 Month Treasury Bond ETF", "symbols": [("SGOV", "USD")],
                     "reporting": [], "payout": "interest", "fye": "02-L"},
    "US72201R8824": {"name": "PIMCO 25+ Year Zero Coupon U.S. Treasury Index ETF",
                     "symbols": [("ZROZ", "USD")], "con_ids": [69839360], "reporting": [],
                     "payout": "interest", "fye": "06-30"},
    # SQQQ: a reverse split on 20 Nov 2025 gave it a new ISIN and contract id; IB
    # books the old line's late adjustments under "SQQQ.OLD". One fund either way.
    "US74350P6759": {"name": "ProShares UltraPro Short QQQ", "symbols": [("SQQQ", "USD")],
                     "con_ids": [831082828, 739810416], "old_isins": ["US74347G1922"],
                     "reporting": [], "payout": "interest", "fye": "05-31"},
    "US92189F1066": {"name": "VanEck Gold Miners ETF", "symbols": [("GDX", "USD")],
                     "reporting": [("2011-01-01", None, "V0046-0009")], "payout": "dividend",
                     "fye": "12-31"},
    "US81369Y5069": {"name": "Energy Select Sector SPDR Fund", "symbols": [("XLE", "USD")],
                     "reporting": [], "payout": "dividend", "fye": "09-30"},
    "US74347X8314": {"name": "ProShares UltraPro QQQ", "symbols": [("TQQQ", "USD")],
                     "reporting": [], "payout": "unclear", "fye": "05-31"},
    "US78462F1030": {"name": "SPDR S&P 500 ETF Trust", "symbols": [("SPY", "USD")],
                     "reporting": [], "payout": "dividend", "fye": "09-30"},
    "US78467X1090": {"name": "SPDR Dow Jones Industrial Average ETF Trust",
                     "symbols": [("DIA", "USD")], "reporting": [], "payout": "dividend",
                     "fye": "10-31"},
    "US4642874402": {"name": "iShares 7-10 Year Treasury Bond ETF", "symbols": [("IEF", "USD")],
                     "reporting": [("2024-03-01", None, "I0134-0018")], "payout": "interest",
                     "fye": "02-L"},
}

_BY_SYM = {}
_BY_ISIN = {}
for _isin, _f in FUNDS.items():
    _f["isin"] = _isin
    _BY_ISIN[_isin] = _f
    for _o in _f.get("old_isins", []):
        _BY_ISIN[_o] = _f
    for _s, _c in _f["symbols"]:
        _BY_SYM[(_s, _c)] = _f

ISIN_IN_TEXT = re.compile(r"\(([A-Z]{2}[A-Z0-9]{9}[0-9])\)")


def norm_symbol(sym):
    """IB / V19 symbol -> the table's: '3042.HK' and '03042' -> '3042'; 'SQQQ.OLD' -> 'SQQQ'."""
    s = str(sym or "").upper().strip()
    for suf in (".OLD", ".HK"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    if s.isdigit():
        s = s.lstrip("0") or "0"
    return s


def lookup(symbol=None, ccy=None, isin=None, name=None):
    """The fund entry, a stub for an ETF not in the table, or None (a share).

    By ISIN first (dividend rows carry one in their description), then by symbol
    AND currency - an HK code is a number another market uses too. An ETF the
    table does not know (its recorded name says ETF) comes back as
    {"unknown": True}: it is treated as a non-reporting fund, the law's default
    (reg 4(2)), and the Tax tab asks for HMRC's list to be checked."""
    if isin and isin in _BY_ISIN:
        return _BY_ISIN[isin]
    f = _BY_SYM.get((norm_symbol(symbol), str(ccy or "").upper()))
    if f:
        return f
    if (re.search(r"\bETF\b", str(name or ""), re.I) or
            (norm_symbol(symbol) in OTHER_ETFS and str(ccy or "USD").upper() == "USD")):
        return {"unknown": True, "isin": isin, "name": name, "reporting": [],
                "payout": "unclear", "symbols": [(norm_symbol(symbol), str(ccy or "").upper())]}
    return None


def isin_from_text(text):
    m = ISIN_IN_TEXT.search(str(text or ""))
    return m.group(1) if m else None


def _d(x):
    return x if isinstance(x, date) else date.fromisoformat(str(x))


def reporting_on(fund, day):
    """The HMRC share-class ref if the fund is a reporting fund on `day`, else None."""
    if not fund:
        return None
    day = _d(day)
    for frm, to, ref in fund.get("reporting") or []:
        if _d(frm) <= day and (to is None or day <= _d(to)):
            return ref
    return None


def reporting_throughout(fund, start, end):
    """True if the fund was a reporting fund on every day from start to end:
    one listed period covers both (the list's periods do not touch)."""
    start, end = _d(start), _d(end)
    for frm, to, ref in (fund or {}).get("reporting") or []:
        if _d(frm) <= start and (to is None or end <= _d(to)):
            return True
    return False


def reporting_start(fund, day):
    """The first day of the listed reporting period that covers `day` (None if none)."""
    day = _d(day)
    for frm, to, ref in (fund or {}).get("reporting") or []:
        if _d(frm) <= day and (to is None or day <= _d(to)):
            return _d(frm)
    return None


def ceased_before(fund, day):
    """The last day of a listed reporting period that ended before `day`, when the fund
    is not a reporting fund on `day` (it stopped being one); else None."""
    day = _d(day)
    if reporting_on(fund, day):
        return None
    ends = [_d(to) for frm, to, ref in (fund or {}).get("reporting") or [] if to and _d(to) < day]
    return max(ends) if ends else None


def period_ends(fund, start, end):
    """The fund's reporting-period ends (its financial year ends) from start to end."""
    fye = (fund or {}).get("fye")
    if not fye:
        return []
    start, end = _d(start), _d(end)
    out = []
    for y in range(start.year, end.year + 1):
        m, d = fye.split("-")
        if d == "L":
            nxt = date(y, 3, 1)
            pe = date.fromordinal(nxt.toordinal() - 1)
        else:
            pe = date(y, int(m), int(d))
        if start <= pe <= end:
            out.append(pe)
    return out


def distribution_date(period_end):
    """The fund distribution date: six months after the period end (reg 94(4))."""
    pe = _d(period_end)
    m = pe.month + 6
    y = pe.year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    # the same day six months on; a month-end period end gives that month's end
    last = (date(y + (m // 12), m % 12 + 1, 1).toordinal() - 1)
    last_day = date.fromordinal(last).day
    nxt_pe = date.fromordinal(pe.toordinal() + 1)
    if nxt_pe.month != pe.month:                 # pe is a month end
        return date(y, m, last_day)
    return date(y, m, min(pe.day, last_day))
