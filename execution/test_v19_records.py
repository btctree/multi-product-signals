#!/usr/bin/env python3
"""V19 trades in the records: History, Tax and the Calendar, from fixture fills.

Run from this directory:  python test_v19_records.py

V19 trades US-listed funds (TBF, USDU, BIL, PDBC), two HK ETFs (3042.HK, 3046.HK) and JP stocks
beside US stocks. The owner's UK year-end tax report is built from the History and Tax tabs, and
the Calendar must keep every real day's P&L (owner, 15 Dec 2026). None of the three knows
which model placed a trade: each reads IB's own fills (data/fills_ledger.jsonl, IB symbol and
the fill's currency), the bot's order rows (bot_state.json activity) and the publisher's day
snapshots (data/day_parts.json). This suite proves, with fills shaped exactly as fills_capture
writes them, that those instruments come through right:
  * Tax (execution/uk_cgt.py, then the page's Tax tab): every disposal in its own currency,
    proceeds and cost converted per leg at each fill's own GBP rate, fees in, the share-matching
    rule (same day, Section 104), two fills of one sale one disposal, a partial sale leaving the
    right open cost, the year's totals; the page prints those figures unchanged and marks only
    the funds "fund - check UK reporting-fund status";
  * Calendar (the page's dayBreakdown, renderCal): a day that sells a US stock and buys a US fund,
    an HK ETF (IB "3042", held as "3042.HK") and a JP stock (IB "7832", held as "7832.T") breaks
    down into each holding's move in HKD at that day's rates, with the fees in their own
    currencies, and nothing left unexplained;
  * History (the page's Activity list): each V19 order row shows FILLED at IB's price, in its
    currency.
  * an HK and a JP listing that share a number (1928.HK and 1928.T are both in the stock list)
    share one IB symbol, so uk_cgt must match per security (IB symbol + currency + contract id,
    since step 2), never one listing's sale against the other's purchase. Every fixture symbol
    carries ONE stable contract id per currency, as IB's real ledger rows do.
The page parts run under node (MPS_NODE when node is not on the PATH); without node they are
skipped and say so.
"""
import io
import json
import os
import shutil
import subprocess
import tempfile
from datetime import date

import uk_cgt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "docs", "index.html")
TODAY = date(2027, 4, 1)
# GBP per unit, by currency and day: every leg is converted at its OWN day's rate
RATE = {("USD", "2026-12-16"): 0.7800, ("USD", "2026-12-17"): 0.7810, ("USD", "2026-12-18"): 0.7790,
        ("USD", "2027-01-20"): 0.8000, ("USD", "2027-02-01"): 0.7950,
        ("HKD", "2026-12-16"): 0.1003, ("HKD", "2027-01-05"): 0.1021, ("HKD", "2027-01-06"): 0.1019,
        ("HKD", "2027-01-15"): 0.1020,
        ("JPY", "2026-12-16"): 0.00520, ("JPY", "2026-12-20"): 0.00515, ("JPY", "2027-01-08"): 0.00531,
        ("JPY", "2027-01-10"): 0.00530}
EXCH = {"USD": "ARCA", "HKD": "SEHK", "JPY": "TSEJ"}
_n = [0]
# One contract id per security, as IB's real ledger rows carry: the same (IB symbol, currency)
# is always the same conId, and 1928 in HKD (Sands China) is another conId from 1928 in JPY.
_CONID = {}


def conid_of(sym, ccy):
    return _CONID.setdefault((sym, ccy), 900001 + len(_CONID))


def fill(sym, side, qty, px, ccy, day, com, hhmm="14:30", conid=0):
    _n[0] += 1
    r = RATE[(ccy, day)]
    cid = conid or conid_of(sym, ccy)
    return {"execId": "v19fx.%04d" % _n[0], "date": day, "ts": "%s %s" % (day, hhmm), "symbol": sym,
            "con_id": cid, "sec_type": "STK", "side": side, "qty": float(qty),
            "price": px, "ccy": ccy, "commission": com, "commission_ccy": ccy, "gbp_rate": r,
            "gbp_rate_commission": r, "source": "api", "name": "", "exchange": EXCH[ccy], "flags": [],
            "order_ref": "mps-%d-%s-%s2335" % (cid, side[0], day.replace("-", "")),
            "order_id": 1000 + _n[0]}


def fills():
    return [
        fill("TBF", "BOT", 200, 25.00, "USD", "2026-12-16", 1.0),
        fill("TBF", "SLD", 200, 26.00, "USD", "2027-01-20", 1.0),
        fill("USDU", "BOT", 100, 28.00, "USD", "2026-12-16", 1.0, "14:31"),
        fill("USDU", "SLD", 100, 27.00, "USD", "2026-12-16", 1.0, "19:55"),      # same day
        fill("BIL", "BOT", 50, 91.50, "USD", "2026-12-17", 1.0),
        fill("BIL", "SLD", 20, 91.60, "USD", "2027-02-01", 1.0),                 # partial
        fill("PDBC", "BOT", 300, 13.20, "USD", "2026-12-17", 1.0),
        fill("PDBC", "SLD", 200, 13.80, "USD", "2026-12-18", 1.0),               # one sale,
        fill("PDBC", "SLD", 100, 13.80, "USD", "2026-12-18", 0.5, "14:31"),      # two fills
        fill("3042", "BOT", 500, 9.80, "HKD", "2026-12-16", 18.0, "01:35"),
        fill("3042", "SLD", 500, 10.40, "HKD", "2027-01-05", 18.0, "02:10"),
        fill("3046", "BOT", 1000, 5.10, "HKD", "2026-12-16", 18.0, "01:36"),
        fill("3046", "SLD", 1000, 4.90, "HKD", "2027-01-06", 18.0, "02:10"),
        fill("7832", "BOT", 100, 7000.0, "JPY", "2026-12-16", 80.0, "00:05"),
        fill("7832", "SLD", 100, 7300.0, "JPY", "2027-01-08", 80.0, "00:05"),
    ]


def want_disposals(rows):
    """Each sale's figures, worked out here from first principles (pool cost = shares x price x
    that buy's rate + its fee x that buy's rate, pro rata), for comparison with uk_cgt."""
    by = {}
    for r in rows:
        by.setdefault(r["symbol"], []).append(r)
    out = {}
    for sym, rs in by.items():
        buys = [r for r in rs if r["side"] == "BOT"]
        cost_all = sum(b["qty"] * b["price"] * b["gbp_rate"] + b["commission"] * b["gbp_rate"] for b in buys)
        qty_all = sum(b["qty"] for b in buys)
        sells = [r for r in rs if r["side"] == "SLD"]
        q = sum(s["qty"] for s in sells)
        proceeds = sum(s["qty"] * s["price"] * s["gbp_rate"] for s in sells)
        fee = sum(s["commission"] * s["gbp_rate"] for s in sells)
        cost = cost_all * q / qty_all
        out[sym] = {"ccy": rs[0]["ccy"], "qty": q, "proceeds": proceeds, "fee": fee, "cost": cost,
                    "gain": proceeds - fee - cost, "open_qty": qty_all - q,
                    "open_cost": cost_all * (qty_all - q) / qty_all,
                    "local": sum(s["qty"] * s["price"] for s in sells), "fills": len(sells)}
    return out


# Two payouts in the year: BIL's (a fund: its distribution may be interest for UK tax) and a
# share's (COP), in the shape of data/dividends_ledger.jsonl.
DIVS = [{"id": "d1", "date": "2026-12-31", "symbol": "BIL", "ccy": "USD", "amount": 4.20, "type": "dividend",
         "gbp_rate": 0.79, "description": "BIL cash distribution"},
        {"id": "w1", "date": "2026-12-31", "symbol": "BIL", "ccy": "USD", "amount": -1.26, "type": "wht",
         "gbp_rate": 0.79, "description": "BIL US tax"},
        {"id": "d2", "date": "2027-01-12", "symbol": "COP", "ccy": "USD", "amount": 2.00, "type": "dividend",
         "gbp_rate": 0.80, "description": "COP cash dividend"}]


def rep1928():
    """One ticker, two securities: 1928.T sold, 1928.HK bought and still held."""
    return uk_cgt.compute([fill("1928", "BOT", 100, 3300.0, "JPY", "2026-12-20", 80.0, "00:05"),
                           fill("1928", "SLD", 100, 3400.0, "JPY", "2027-01-10", 80.0, "00:05"),
                           fill("1928", "BOT", 400, 20.0, "HKD", "2027-01-15", 18.0, "01:35")],
                          today=TODAY, div_rows=[])


def t1_tax_figures():
    rows = fills()
    rep = uk_cgt.compute(rows, today=TODAY, div_rows=DIVS)
    want = want_disposals(rows)
    got = {d["symbol"]: d for d in rep["disposals"]}
    assert sorted(got) == sorted(want), sorted(got)
    # every fund here is a NON-reporting fund (uk_funds.py): no s104 pool, its sale is
    # matched last in, first out (TCGA s104(3), s106A(6)); one buy each, so the same cost
    rule = {"USDU": ["same_day"], "TBF": ["lifo"], "BIL": ["lifo"], "PDBC": ["lifo"],
            "3042": ["lifo"], "3046": ["lifo"]}
    for sym, w in want.items():
        d = got[sym]
        assert d["ccy"] == w["ccy"] and d["qty"] == w["qty"] and d["tax_year"] == "2026/27", (sym, d)
        assert abs(d["proceeds_local"] - round(w["local"], 2)) < 0.006, (sym, d["proceeds_local"])
        for k, x in (("proceeds_gbp", "proceeds"), ("sell_fee_gbp", "fee"), ("cost_gbp", "cost"),
                     ("gain_gbp", "gain")):
            assert abs(d[k] - w[x]) <= 0.011, (sym, k, d[k], w[x])
        assert d["rules"] == rule.get(sym, ["s104_pool"]), (sym, d["rules"])
        assert d["basis_quality"] == "captured" and not d["cost_unknown"] and not d["proceeds_unvalued"]
        assert d.get("fills", 1) == w["fills"], (sym, d.get("fills"))
    # the sale's own rate is the one on the row: TBF sold at 0.80, bought at 0.78
    assert got["TBF"]["gbp_rate"] == 0.80 and abs(got["TBF"]["gain_gbp"] - (4160 - 0.8 - 3900.78)) < 0.006
    assert got["PDBC"]["fills"] == 2 and got["PDBC"]["qty"] == 300 and got["PDBC"]["price_local"] == 13.8
    op = {o["symbol"]: o for o in rep["open_positions"]}
    assert list(op) == ["BIL"] and op["BIL"]["qty"] == 30 and \
        abs(op["BIL"]["cost_gbp"] - want["BIL"]["open_cost"]) < 0.006, op
    y = rep["years"]["2026/27"]
    # a non-reporting fund's GAIN is an offshore income gain (income, not CGT); its LOSS stays
    # a capital loss; the share (7832) is CGT as always
    funds = {"TBF", "USDU", "BIL", "PDBC", "3042", "3046"}
    gains = sum(w["gain"] for s_, w in want.items() if w["gain"] >= 0 and s_ not in funds)
    oig = sum(w["gain"] for s_, w in want.items() if w["gain"] > 0 and s_ in funds)
    losses = -sum(w["gain"] for w in want.values() if w["gain"] < 0)
    assert y["disposals"] == 7 and y["excluded_estimated"] == 0 and y["in_gains"] == 7
    assert abs(y["all_proceeds_gbp"] - sum(w["proceeds"] for w in want.values())) < 0.05
    assert abs(y["all_gains_gbp"] - gains) < 0.05 and abs(y["all_losses_gbp"] - losses) < 0.05
    assert y["fund_disposals"] == 6 and y["oig_disposals"] == 4 and abs(y["all_oig_gbp"] - oig) < 0.05
    assert y["oig_gbp"] == y["all_oig_gbp"] and oig > 0
    for s_ in funds:
        d, w = got[s_], want[s_]
        assert d["fund"]["hmrc"] == "non_reporting" and d["tax_treatment"] == (
            "offshore_income_gain" if w["gain"] > 0 else "capital_loss"), (s_, d)
        assert d["cgt_gain_gbp"] == (0.0 if w["gain"] > 0 else d["gain_gbp"]), (s_, d)
    assert "fund" not in got["7832"] and "tax_treatment" not in got["7832"]
    assert y["proceeds_gbp"] == y["all_proceeds_gbp"] and y["net_gain_gbp"] == y["all_net_gain_gbp"]
    print("t1 tax: TBF/USDU/BIL/PDBC in USD, 3042/3046 in HKD, 7832 in JPY - proceeds and cost per leg at "
          "each fill's own rate, fees in, same day and S104, two fills one disposal, BIL's open cost, "
          "the year's totals OK")
    return rep


def t2_hk_jp_same_number():
    """1928.HK (Sands China) and 1928.T (Sekisui House) are both in the stock list, and both
    reach the ledger as IB symbol "1928". Sell the JP one, buy the HK one inside 30 days."""
    jp_b = fill("1928", "BOT", 100, 3300.0, "JPY", "2026-12-20", 80.0, "00:05")
    jp_s = fill("1928", "SLD", 100, 3400.0, "JPY", "2027-01-10", 80.0, "00:05")
    hk_b = fill("1928", "BOT", 400, 20.0, "HKD", "2027-01-15", 18.0, "01:35")
    rep = uk_cgt.compute([jp_b, jp_s, hk_b], today=TODAY, div_rows=[])
    d = [x for x in rep["disposals"] if x["date"] == "2027-01-10"][0]
    right = 100 * 3300 * 0.00515 + 80 * 0.00515
    # uk_cgt matches per security since step 2 (IB symbol + currency + contract id): the HK
    # purchase must never be taken as the JP sale's 30-day match, nor join its pool
    assert d["rules"] == ["s104_pool"] and abs(d["cost_gbp"] - right) < 0.01, \
        ("1928.T's sale matched against 1928.HK's purchase", d["rules"], d["cost_gbp"], right)
    assert d["ccy"] == "JPY" and abs(d["gain_gbp"] - (100 * 3400 * 0.0053 - 80 * 0.0053 - right)) < 0.01, d
    op = [o for o in rep["open_positions"] if str(o["symbol"]).startswith("1928")]
    assert len(op) == 1 and op[0]["qty"] == 400 and \
        abs(op[0]["cost_gbp"] - (400 * 20 * 0.1020 + 18 * 0.1020)) < 0.01, op
    print("t2 an HK and a JP listing with one number (1928.HK, 1928.T) are kept apart: the JP sale "
          "is costed from its own pool, the HK lot stays open on its own OK")
    return None


# ------------------------------------------------------------------ the page --
def day_case():
    """15 Dec -> 16 Dec: sell COP, buy TBF, 3042 and 7832. The rates move overnight."""
    fa = {"USD": 7.78, "HKD": 1.0, "JPY": 0.0505}
    fb = {"USD": 7.79, "HKD": 1.0, "JPY": 0.0506}
    pa = {"COP": [173.0, round(173 * 128.37 * fa["USD"], 2), "USD"]}
    pb = {"TBF": [200.0, round(200 * 25.10 * fb["USD"], 2), "USD"],
          "3042.HK": [500.0, round(500 * 9.95 * fb["HKD"], 2), "HKD"],
          "7832.T": [100.0, round(100 * 7050 * fb["JPY"], 2), "JPY"]}
    ca = {"HKD": 100000, "USD": 20000, "JPY": 800000}
    cb = {"HKD": 100000 - 4900 - 18, "USD": 20000 + 173 * 128 - 1 - 200 * 25 - 1,
          "JPY": 800000 - 700000 - 80}
    nl = lambda p, c, f: round(sum(v[1] for v in p.values()) + sum(c[k] * f[k] for k in c))
    a = {"ts": "2026-12-15T23:25:00Z", "nl": nl(pa, ca, fa), "exc": 0, "fx": fa, "pos": pa, "ib": {},
         "cash": ca, "src": "live"}
    b = {"ts": "2026-12-16T23:25:00Z", "nl": nl(pb, cb, fb), "exc": 0, "fx": fb, "pos": pb,
         "ib": {"3042": "3042.HK", "7832": "7832.T"}, "cash": cb, "src": "live"}
    day_fills = [
        dict(fill("COP", "SLD", 173, 128.00, "USD", "2026-12-16", 1.0, "14:30"), exchange="NYSE"),
        fill("TBF", "BOT", 200, 25.00, "USD", "2026-12-16", 1.0, "14:31"),
        fill("3042", "BOT", 500, 9.80, "HKD", "2026-12-16", 18.0, "01:35"),
        fill("7832", "BOT", 100, 7000.0, "JPY", "2026-12-16", 80.0, "00:05"),
    ]
    hist = {"series": [{"d": "2026-12-14", "nl": a["nl"] - 500, "exc": 0},
                       {"d": "2026-12-15", "nl": a["nl"], "exc": 0},
                       {"d": "2026-12-16", "nl": b["nl"], "exc": 0}], "flows": []}
    act = [{"time": "2026-12-15 23:35 UTC", "action": "SELL", "qty": 173, "symbol": "COP", "limit": "MKT",
            "ccy": "USD", "reason": "V19: not in its book", "status": "sent", "error": ""},
           {"time": "2026-12-15 23:35 UTC", "action": "BUY", "qty": 200, "symbol": "TBF", "limit": 25.13,
            "ccy": "USD", "reason": "V19: entry", "status": "sent", "error": ""},
           {"time": "2026-12-15 23:36 UTC", "action": "BUY", "qty": 500, "symbol": "3042", "limit": 9.85,
            "ccy": "HKD", "reason": "V19: entry", "status": "sent", "error": ""},
           {"time": "2026-12-15 23:36 UTC", "action": "BUY", "qty": 100, "symbol": "7832", "limit": 7035,
            "ccy": "JPY", "reason": "V19: entry", "status": "sent", "error": ""}]
    want = {"COP": 173 * 128 * fb["USD"] - pa["COP"][1] * fb["USD"] / fa["USD"],
            "TBF": pb["TBF"][1] - 200 * 25 * fb["USD"],
            "3042.HK": pb["3042.HK"][1] - 500 * 9.80,
            "7832.T": pb["7832.T"][1] - 100 * 7000 * fb["JPY"]}
    fees = 1 * fb["USD"] + 1 * fb["USD"] + 18 + 80 * fb["JPY"]
    return {"parts": {"days": {"2026-12-15": a, "2026-12-16": b}}, "fills": day_fills, "hist": hist,
            "act": act, "want": want, "fees": fees, "total": b["nl"] - a["nl"]}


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
  for(let i=0;i<10;i++) await new Promise(r=>setTimeout(r,0));
  const R={}, C=CASES, D=C.day;
  // Tax tab, from uk_cgt's own report
  DATA={backtest_trades:[]}; BOT=null; TAX=C.tax; TAXYEAR=null; HISTMODE='tax'; renderHistory();
  R.tax=document.querySelector('#v-history').innerHTML;
  // the accountant's three files, as the export button writes them
  R.csv=taxCSV(C.tax, '2026/27', '20270401');
  // one ticker, two securities (1928 in JPY and in HKD): labelled on the tab and in the file
  TAX=C.tax1928; TAXYEAR=null; renderHistory(); R.tax1928=document.querySelector('#v-history').innerHTML;
  R.csv1928=taxCSV(C.tax1928, '2026/27', '20270401');
  // reporting funds' excess reportable income; the year the tab opens on (fixed "today")
  ukTaxYear=()=>'2026/27'; TAX=C.taxeri; TAXYEAR=null; renderHistory();
  R.eriYear=TAXYEAR; R.eriTab=document.querySelector('#v-history').innerHTML;
  R.eriCsv=taxCSV(C.taxeri, '2026/27', '20270401');
  TAXYEAR='2027/28'; renderHistory(); R.eriTab2=document.querySelector('#v-history').innerHTML;
  // a report built before the fund rules: its fund rows are not guessed
  R.oldCsv=taxCSV(C.taxold, '2026/27', '20270401');
  // open points: an excess-income entry not usable, a symbol in no list, unvalued excess income
  ukTaxYear=()=>'2025/26'; TAX=C.taxchk; TAXYEAR=null; renderHistory();
  R.chkTab=document.querySelector('#v-history').innerHTML; R.chkCsv=taxCSV(C.taxchk, '2025/26', '20260601');
  R.fund=[['TBF','USD'],['USDU','USD'],['BIL','USD'],['PDBC','USD'],['3042','HKD'],['3046','HKD'],
          ['3042.HK','HKD'],['03042','HKD'],['3042','JPY'],['7832','JPY'],['NTRS','USD','Northern Trust'],
          ['XYZ','USD','Some Index ETF'],['ZROZ','USD'],['TBF','EUR']].map(a=>isFund(a[0],a[1],a[2]));
  // Calendar: the day's breakdown and the month grid
  R.day=dayBreakdown('2026-12-16', D.hist, D.parts, D.fills, []);
  CAL=D.hist; CAL_YM='2026-12'; renderCal(); R.cal=document.querySelector('#v-calendar').innerHTML;
  // History: the bot's V19 order rows against IB's fills
  BOT={activity:D.act, positions:[], updated:'2026-12-16 23:40 UTC'}; FILLS=D.fills; HISTMODE='activity';
  renderHistory(); R.act=document.querySelector('#v-history').innerHTML;
  return R;
})()`;
vm.runInContext(test, ctx).then(R=>{ process.stdout.write('@@'+JSON.stringify(R)+'@@'); process.exit(0); },
  e=>{ console.error(e&&e.stack||e); process.exit(1); });
"""


def _node():
    return shutil.which("node") or shutil.which(os.environ.get("MPS_NODE") or "")


def _run(tax, day, tax1928, taxeri=None, taxold=None):
    node = _node()
    if not node:
        return None
    tmp = tempfile.mkdtemp(prefix="mps-v19rec-")
    try:
        js, cases = os.path.join(tmp, "h.js"), os.path.join(tmp, "cases.json")
        io.open(js, "w", encoding="utf-8").write(_HARNESS)
        io.open(cases, "w", encoding="utf-8").write(json.dumps({"tax": tax, "day": day, "tax1928": tax1928,
                                                                   "taxeri": taxeri or eri_case(),
                                                                   "taxold": taxold or old_case(tax),
                                                                   "taxchk": chk_case()}))
        p = subprocess.run([node, js, PAGE, cases], capture_output=True, timeout=180)
        out = p.stdout.decode("utf-8", "replace")
        assert p.returncode == 0 and "@@" in out, \
            "the page script failed under node:\n" + p.stderr.decode("utf-8", "replace")[-3000:]
        return json.loads(out.split("@@")[1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def gbp(v):
    return ("−£" if v < 0 else "£") + "{:,.2f}".format(abs(v))


def t3_tax_tab(R, rep):
    h = R["tax"]
    funds = {"TBF", "USDU", "BIL", "PDBC", "3042", "3046"}
    cards = h.split('<div class="card"><div class="row" onclick=')[1:]
    assert len(cards) == 7, len(cards)
    for d in rep["disposals"]:
        card = next(c for c in cards if "<b>%s · sold " % d["symbol"] in c)
        # the figures are uk_cgt's, unchanged
        assert gbp(d["gain_gbp"]) in card and gbp(d["proceeds_gbp"]) in card, d["symbol"]
        assert gbp(-d["cost_gbp"]) in card and gbp(-d["sell_fee_gbp"]) in card, d["symbol"]
        js = lambda v: str(int(v)) if float(v).is_integer() else repr(float(v))   # as JS prints it
        assert "%s %s</span><span>%s %s</span>" % (js(d["price_local"]), d["ccy"], js(d["proceeds_local"]),
                                                   d["ccy"]) in card, (d["symbol"], d["ccy"])
        # each fund sale shows its UK treatment (21 Dec 2026), a share's shows none
        assert ("NON-REPORTING FUND" in card) == (d["symbol"] in funds), d["symbol"]
        if d.get("tax_treatment") == "offshore_income_gain":
            assert "gain taxed as INCOME" in card and gbp(d["oig_gbp"]) in card, d["symbol"]
        elif d["symbol"] in funds:
            assert "loss stays a capital loss" in card, d["symbol"]
        assert "fund - check UK reporting-fund status" not in card, d["symbol"]
    y = rep["years"]["2026/27"]
    for k in ("all_proceeds_gbp", "all_gains_gbp", "all_net_gain_gbp", "all_oig_gbp"):
        assert gbp(y[k]) in h, k
    i = h.index("Offshore income gains · 2026/27")
    assert gbp(y["all_oig_gbp"]) in h[i:i + 600] and "4 of 6" in h[i:i + 900], h[i:i + 900]
    assert "6 disposals are\n    of a fund (an ETF), taxed by its status on HMRC" in h
    assert R["fund"] == [True, True, True, True, True, True, True, True, False, False, False, True, True, False], \
        R["fund"]
    print("t3 Tax tab: every disposal's proceeds, fee, cost and gain printed as uk_cgt made them, in its "
          "currency; only the six fund sales marked NON-REPORTING FUND with their UK treatment (by symbol "
          "AND currency: a JP '3042' is not a fund) OK")


FC = "fund - check UK reporting-fund status"
FUNDS = {"TBF", "USDU", "BIL", "PDBC", "3042", "3046"}


def _csv(text):
    """(comment lines, rows) of one exported file."""
    import csv
    lines = text.lstrip("﻿").split("\n")
    return [l for l in lines if l.startswith("#")], list(csv.reader([l for l in lines if not l.startswith("#")]))


def t3b_fund_marks_csv_and_labels(R, rep):
    h = R["tax"]
    # M1: one line by the year's totals - the SA108 figures include the funds
    i = h.index("UK Capital Gains summary")
    assert "6 of these disposals are\n        funds (ETFs)" in h[i:h.index("Export for accountant", i)]
    # a bond fund's payout is interest for UK tax (BIL), totalled apart; a share's is a dividend
    dv = h[h.index("Dividends and fund interest — income tax"):]
    bil = dv[dv.index("<b>BIL</b>"):dv.index("</div></div>", dv.index("<b>BIL</b>"))]
    cop = dv[dv.index("<b>COP</b>"):dv.index("</div></div>", dv.index("<b>COP</b>"))]
    assert "fund · INTEREST for UK tax" in bil and "fund ·" not in cop and FC not in bil, (bil[:300], cop[:300])
    pays = {p["symbol"]: p for p in rep["dividends"]["payments"]}
    dy = rep["dividends"]["years"]["2026/27"]
    assert pays["BIL"]["income_type"] == "interest" and "income_type" not in pays["COP"]
    assert dy["interest_payments"] == 1 and dy["interest_gross_gbp"] == pays["BIL"]["gross_gbp"]
    assert dy["payments"] == 1 and dy["gross_gbp"] == pays["COP"]["gross_gbp"], dy
    j = dv.index("Interest from bond funds · 2026/27")
    assert gbp(dy["interest_gross_gbp"]) in dv[j:j + 500], dv[j:j + 500]
    assert ("−£" if pays["BIL"]["net_gbp"] < 0 else "£") + "{:,.2f}".format(abs(pays["BIL"]["net_gbp"])) in bil
    # the files - schema 3: five more columns at the end, every earlier column as before
    c1, r1 = _csv(R["csv"]["f1"])
    assert c1[0] == "# schema_version=3" and any("fund_check" in c for c in c1), c1
    assert r1[0][16:] == ["security", "fund_check", "tax_treatment", "cgt_gain_loss_gbp",
                          "offshore_income_gain_gbp", "fund_isin", "hmrc_status", "note"] and r1[0][:16] == [
        "disposal_id", "tax_year", "ticker", "security_name", "ccy", "disposal_date", "qty", "matching_rules",
        "proceeds_local", "fx_rate_disposal", "proceeds_gbp", "sell_fees_gbp", "allowable_cost_gbp",
        "gain_loss_gbp", "basis_quality", "provisional_until"], r1[0]
    by = {d["symbol"]: d for d in rep["disposals"]}
    assert len(r1) == 1 + len(rep["disposals"])
    for row in r1[1:]:
        d = by[row[2]]
        assert row[4] == d["ccy"] and abs(float(row[10]) - d["proceeds_gbp"]) < 1e-9 \
            and abs(float(row[13]) - d["gain_gbp"]) < 1e-9, row
        assert row[16] == "" and row[17] == (FC if row[2] in FUNDS else ""), row
        assert row[18] == d.get("tax_treatment", "capital_gain" if d["gain_gbp"] >= 0 else "capital_loss"), row
        assert abs(float(row[19]) - d.get("cgt_gain_gbp", d["gain_gbp"])) < 1e-9, row
        assert row[20] == ("" if d.get("oig_gbp") is None else str(d["oig_gbp"]).rstrip("0").rstrip(".")
                           if "." in str(d["oig_gbp"]) else str(d["oig_gbp"])) or \
            abs(float(row[20] or 0) - (d.get("oig_gbp") or 0)) < 1e-9, row
        assert (row[21], row[22]) == ((d["fund"]["isin"], "non_reporting") if row[2] in FUNDS else ("", "")), row
    _, r2 = _csv(R["csv"]["f2"])
    assert r2[0][9:] == ["security", "fund_check", "fund_isin", "hmrc_status", "note"], r2[0]
    sells = [r for r in r2[1:] if r[2] == "SELL"]
    assert all(r[10] == (FC if r[1] in FUNDS else "") for r in sells), sells
    assert all(r[12] == ("non_reporting" if r[1] in FUNDS else "") for r in sells), sells
    # BIL's open 30: 30 x 91.50 x 0.781 + its share of the buy fee (the old expected 2141.57 was
    # wrong; the old check passed through its "or" branch)
    assert [r for r in r2[1:] if r[2] == "HOLD"] == [["(open)", "BIL", "HOLD", "30", "", "", "", "2144.31",
                                                     "captured", "", FC, "US78468R6633", "non_reporting", ""]], \
        [r for r in r2[1:] if r[2] == "HOLD"]
    c3, r3 = _csv(R["csv"]["f3"])
    assert r3[0][-4:] == ["fund_check", "income_type", "fund_isin", "note"] and \
        {r[2]: r[-4:] for r in r3[1:]} == {"BIL": [FC, "interest", "US78468R6633", ""],
                                           "COP": ["", "dividend", "", ""]}, r3
    # L1: one ticker, two securities - never two identical "1928" rows
    t = R["tax1928"]
    assert "1928 <span class=\"pill\" title=\"1928 JPY" in t and "JPY · JP</span> · sold 100" in t, \
        t[t.index("Disposals"):][:500]
    assert "HKD · HK</span> · 400" in t, "the open HK lot is not told apart"
    _, s1 = _csv(R["csv1928"]["f1"])
    assert s1[1][2] == "1928" and s1[1][16].startswith("1928 JPY"), s1[1]
    _, s2 = _csv(R["csv1928"]["f2"])  # noqa
    assert {r[2]: r[9].split(" conid")[0] for r in s2[1:]} == {"SELL": "1928 JPY", "HOLD": "1928 HKD"}, s2
    print("t3b funds: a line by the year's totals, BIL's payout as interest (COP's a dividend), the CSV at "
          "schema 3 with the tax columns at the end and every earlier column unchanged; one ticker "
          "two securities shown as 1928 JPY · JP and 1928 HKD · HK on the tab and in the files OK")


def eri_case():
    """MSFT sold; SMH (a reporting fund, year end 30 Sep) held at 30 Sep 2026, its excess
    income entered; GDX (year end 31 Dec) held at 31 Dec 2026, its report not due until 30 Jun
    2027 (taxed 2027/28); COP's dividend. Built on 15 Jan 2027."""
    rows = [fill("MSFT", "BOT", 10, 400.0, "USD", "2026-12-16", 1.0), fill("MSFT", "SLD", 10, 420.0, "USD", "2027-01-20", 1.0),
            fill("SMH", "BOT", 100, 300.0, "USD", "2026-12-17", 1.0), fill("GDX", "BOT", 50, 40.0, "USD", "2026-12-18", 1.0)]
    for r in rows[2:]:                    # bought before the period ends
        r["date"] = {"SMH": "2026-06-01", "GDX": "2026-06-01"}[r["symbol"]]
    eri = [{"isin": "US92189F6768", "period_end": "2026-09-30", "per_unit": 0.5, "ccy": "USD",
            "gbp_rate": 0.75, "source": "test"}]
    return uk_cgt.compute(rows, today=date(2027, 1, 25), div_rows=DIVS[2:], eri=eri)


def chk_case():
    """SMH held at 30 Sep 2025, its excess-income entry typed as '0,04' (not usable); ZQZZ, in
    neither the fund table nor the share lists, bought and sold; an MSFT dividend. 1 Jun 2026."""
    def r(sym, side, qty, px, day):
        _n[0] += 1
        return {"execId": "v19chk.%04d" % _n[0], "date": day, "ts": day + " 14:30", "symbol": sym,
                "con_id": 0, "sec_type": "STK", "side": side, "qty": float(qty), "price": px, "ccy": "USD",
                "commission": 1.0, "commission_ccy": "USD", "gbp_rate": 0.8, "gbp_rate_commission": 0.8,
                "source": "api", "name": "", "flags": []}
    rows = [r("SMH", "BOT", 100, 300.0, "2025-06-02"), r("ZQZZ", "BOT", 10, 50.0, "2025-07-01"),
            r("ZQZZ", "SLD", 10, 55.0, "2025-08-01"),
            # QQQ: a pre-listing lot at a loss and a later lot at a gain, sold together
            r("QQQ", "BOT", 10, 700.0, "2024-06-03"), r("QQQ", "BOT", 10, 300.0, "2025-01-06"),
            r("QQQ", "SLD", 20, 550.0, "2025-06-02"),
            # TLT: a sale with no GBP rate yet
            r("TLT", "BOT", 10, 90.0, "2025-05-01"), dict(r("TLT", "SLD", 10, 92.0, "2025-08-01"), gbp_rate=None)]
    divs = [{"id": "chk1", "date": "2025-12-01", "symbol": "MSFT", "ccy": "USD", "amount": 600.0,
             "type": "dividend", "gbp_rate": 0.8, "description": "MSFT CASH DIVIDEND"},
            {"id": "chk2", "date": "2025-07-15", "symbol": "ZQZZ", "ccy": "USD", "amount": 5.0,
             "type": "dividend", "gbp_rate": 0.8, "description": "ZQZZ CASH DIVIDEND"}]
    eri = [{"isin": "US92189F6768", "period_end": "2025-09-30", "per_unit": "0,04", "ccy": "USD",
            "gbp_rate": 0.79, "source": "test"}]
    return uk_cgt.compute(rows, today=date(2026, 6, 1), div_rows=divs, eri=eri)


def old_case(rep):
    """The same report as uk_cgt built it before the fund rules (21 Dec 2026)."""
    old = json.loads(json.dumps(rep))
    for d in old["disposals"] + old["open_positions"]:
        for k in ("fund", "tax_treatment", "cgt_gain_gbp", "oig_gbp", "fund_note", "held_since"):
            d.pop(k, None)
    for p in old["dividends"]["payments"]:
        for k in ("income_type", "fund_isin", "income_note"):
            p.pop(k, None)
    return old


def t3c_excess_income_and_old_reports(R):
    assert R["eriYear"] == "2026/27", "the tab opened on %s, not the year we are in" % R["eriYear"]
    t = R["eriTab"]
    i = t.index("Reporting funds — excess reportable income")
    assert "SMH · 100 held at 2026-09-30" in t[i:] and "£37.50" in t[i:i + 2000], t[i:i + 800]
    assert "+ excess reportable income (dividend), see above" in t, "not added to the dividend allowance figures"
    assert i < t.index("UK dividend income") and "dividend figures below" in t[i:i + 3000], "cross-references"
    assert "reg 96" in t[i:i + 3000], "the trust-form point is not in the excess income card"
    _, r3 = _csv(R["eriCsv"]["f3"])
    e = [r for r in r3[1:] if r[3] == "excess_reportable_income"]
    assert len(e) == 1 and e[0][2] == "SMH" and e[0][9] == "37.5" and e[0][12] == "captured" and \
        e[0][14] == "dividend", e
    t2 = R["eriTab2"]
    assert "GDX · 50 held at 2026-12-31" in t2 and "fund report due by 2027-06-30" in t2, t2[-2500:]
    assert "MISSING" not in t2 and "Export for accountant" in t2
    _, o1 = _csv(R["oldCsv"]["f1"])
    funds = [r for r in o1[1:] if r[2] in FUNDS]
    assert funds and all(r[18] == "unclassified" and r[19] == "" for r in funds), funds
    assert all(r[18] in ("capital_gain", "capital_loss") for r in o1[1:] if r[2] not in FUNDS)
    _, o3 = _csv(R["oldCsv"]["f3"])
    assert {r[2]: r[14] for r in o3[1:]} == {"BIL": "unclassified", "COP": "dividend"}, o3
    c = R["chkTab"]
    assert "To check:" in c and "not a number" in c, "the report's warnings are not shown"
    assert "entry not usable" in c and "MISSING" not in c, "a rejected entry reads as missing"
    assert "not valued yet and not included" in c, "the allowance verdict ignores unvalued excess income"
    assert "ZQZZ USD" in c
    h1, c1 = _csv(R["chkCsv"]["f1"])
    z = [x for x in c1[1:] if x[2] == "ZQZZ"]
    assert len(z) == 1 and "not yet classified" in z[0][-1], z
    assert "can be read two ways" in c and "still to be valued; on the other reading above" in c, \
        "the other reading is not shown"
    assert "from a symbol in neither" in c, "a payout from an unknown symbol is not marked"
    _, c3 = _csv(R["chkCsv"]["f3"])
    zd = [x for x in c3[1:] if x[2] == "ZQZZ"]
    assert len(zd) == 1 and "payout may be interest" in zd[0][-1], zd
    print("t3c excess reportable income: the tab opens on the year we are in, the income is listed, "
          "added to the allowance figures and exported; a report not yet due says so; an old report's "
          "fund rows export as unclassified; warnings, a rejected entry, unvalued income and an "
          "unknown symbol are shown and exported OK")


def t4_calendar(R, day):
    r = R["day"]
    assert r["total"] == day["total"], (r["total"], day["total"])
    rows = {x["sym"]: x for x in r["rows"]}
    assert sorted(rows) == ["3042.HK", "7832.T", "COP", "TBF"], sorted(rows)
    for sym, w in day["want"].items():
        x = rows[sym]
        assert abs(x["amt"] - w) < 0.01, (sym, x["amt"], w)
        assert not x["pending"] and not x["suspect"] and not x["unvalued"], (sym, x)
    assert rows["COP"]["closed"] and rows["TBF"]["opened"] and rows["3042.HK"]["opened"] and rows["7832.T"]["opened"]
    assert sorted((t["sym"], t["ccy"], t["fixed"]) for t in r["trades"]) == \
        [("3042", "HKD", False), ("7832", "JPY", False), ("COP", "USD", False), ("TBF", "USD", False)]
    assert abs(r["fees"] - day["fees"]) < 1e-9, (r["fees"], day["fees"])
    assert r["pend"] == [] and r["suspect"] == [] and r["unvalued"] == []
    assert abs(r["resid"]) < 1.0, "left unexplained: %r" % r["resid"]
    tot = day["total"]
    assert ("+" if tot > 0 else "−") + "{:,}".format(abs(round(tot))) in R["cal"], "calendar cell"
    print("t4 Calendar: COP sold, TBF, 3042.HK (IB 3042) and 7832.T (IB 7832) bought - each holding's "
          "move in HKD at the day's rates, fees in their own currencies, %.2f HKD left over, the day's "
          "cell is the NetLiq change OK" % r["resid"])


def t5_history(R):
    h = R["act"]
    for sym, px, ccy, lim in (("COP", "128", "USD", "market order"), ("TBF", "25", "USD", "limit 25.13"),
                              ("3042", "9.8", "HKD", "limit 9.85"), ("7832", "7000", "JPY", "limit 7035")):
        i = h.index("<b>%s</b>" % sym)
        row = h[i:h.index("</div></div>", i)]
        assert "✓ FILLED @ %s</span>" % px in row, (sym, row[:400])
        assert "%s %s" % (lim, ccy) in row, (sym, row[:400])
    assert "✋ YOU, IN IB</span>" not in h, "a bot fill was listed as a hand trade"
    print("t5 History: every V19 order row FILLED at IB's price, in its own currency; none taken for a "
          "hand trade OK")


if __name__ == "__main__":
    rep = t1_tax_figures()
    t2_hk_jp_same_number()
    day = day_case()
    R = _run(rep, day, rep1928())
    if R is None:
        print("t3-t5 node not on PATH - the page's script was NOT run")
    else:
        t3_tax_tab(R, rep)
        t3b_fund_marks_csv_and_labels(R, rep)
        t3c_excess_income_and_old_reports(R)
        t4_calendar(R, day)
        t5_history(R)
    print("ALL V19 RECORDS TESTS PASS" if R is not None else
          "ALL V19 RECORDS TESTS EXCEPT THE PAGE SCRIPT (t3-t5: no node) - PARTIAL PASS")
