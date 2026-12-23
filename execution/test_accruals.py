#!/usr/bin/env python3
"""Golden tests for accrued dividends/interest receivables (live ledger + IB Flex + UI).

Run from this directory:  python test_accruals.py
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

os.environ.setdefault("IB_BACKEND", "web")
import testenv                                      # noqa: E402
testenv.isolate("mps-accruals-")

import day_parts                                    # noqa: E402
import flex_dividends                               # noqa: E402
testenv.assert_isolated()

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

FIXTURE_FLEX_ACCRUALS = """<FlexQueryResponse queryName="dividends" type="AF">
 <FlexStatements count="1">
  <FlexStatement accountId="U9876543" fromDate="20260101" toDate="20261223">
   <OpenDividendAccruals>
    <OpenDividendAccrual accountId="U9876543" symbol="TBF" conid="64207379"
      currency="USD" exDate="20261223" payDate="20261230" quantity="259"
      grossRate="0.35" grossAmount="90.65" tax="27.20" netAmount="63.45"
      fxRateToBase="7.83512" code="Po" levelOfDetail="DETAIL"
      description="TBF(US74347X5674) CASH DIVIDEND USD 0.35 PER SHARE U9876543" />
    <OpenDividendAccrual accountId="U9876543" symbol="TBF" conid="64207379"
      currency="USD" exDate="20261223" payDate="20261230" quantity="259"
      grossRate="0.35" grossAmount="90.65" tax="27.20" netAmount="63.45"
      fxRateToBase="7.83512" levelOfDetail="SUMMARY" description="summary skip" />
    <OpenDividendAccrual accountId="U9876543" symbol="BIL" conid="44652009"
      currency="USD" exDate="20261222" payDate="20261228" quantity="19"
      grossRate="0.30" grossAmount="5.70" tax="-1.71" netAmount="3.99"
      fxRateToBase="7.83512" levelOfDetail="DETAIL"
      description="BIL CASH DIVIDEND USD 0.30" />
   </OpenDividendAccruals>
   <InterestAccruals>
    <InterestAccrualsCurrency accountId="U9876543" currency="BASE_SUMMARY"
      fromDate="20261201" toDate="20261223" startingAccrualBalance="0"
      interestAccrued="18.20" accrualReversal="0" endingAccrualBalance="18.20"
      fxRateToBase="1" />
    <InterestAccrualsCurrency accountId="U9876543" currency="USD"
      fromDate="20261201" toDate="20261223" startingAccrualBalance="0"
      interestAccrued="2.32" accrualReversal="0" endingAccrualBalance="2.32"
      fxRateToBase="7.83512" />
    <InterestAccrualsCurrency accountId="U9876543" currency="HKD"
      fromDate="20261201" toDate="20261223" startingAccrualBalance="0"
      interestAccrued="0" accrualReversal="0" endingAccrualBalance="0"
      fxRateToBase="1" />
   </InterestAccruals>
   <CashTransactions>
    <CashTransaction accountId="U9876543" type="Broker Interest Received"
      symbol="" conid="0" currency="USD" amount="4.15" settleDate="20261203"
      transactionID="88001" levelOfDetail="DETAIL"
      description="USD CREDIT INT FOR NOV-2026 U9876543" />
    <CashTransaction accountId="U9876543" type="Broker Interest Received"
      symbol="" conid="0" currency="USD" amount="4.15" settleDate="20261203"
      transactionID="88001S" levelOfDetail="SUMMARY" description="summary skip" />
    <CashTransaction accountId="U9876543" type="Broker Interest Paid"
      symbol="" conid="0" currency="HKD" amount="-1.25" settleDate="20261204"
      transactionID="88002" levelOfDetail="DETAIL" description="HKD DEBIT INT" />
    <CashTransaction accountId="U9876543" type="Dividends" symbol="COP"
      conid="10885" currency="USD" amount="11.16" settleDate="20261201"
      transactionID="88003" levelOfDetail="DETAIL" description="COP DIV" />
   </CashTransactions>
  </FlexStatement>
 </FlexStatements>
</FlexQueryResponse>"""


def t1_ledger_accruals_extraction():
    led = {
        "BASE": {"exchangerate": 1, "netliquidationvalue": 200841.38, "dividends": 608.79, "interest": 0.0},
        "USD": {"exchangerate": 7.83512, "cashbalance": 2291.94, "dividends": 77.7, "interest": 0.0},
        "HKD": {"exchangerate": 1.0, "cashbalance": 2.45, "dividends": 0.0, "interest": 0.0},
    }
    accr = day_parts.accruals_from_ledger(led, base_ccy="HKD")
    assert accr == {"div": 608.79, "int": 0.0, "div_ccy": {"USD": 77.7}, "int_ccy": {}}, accr
    row = day_parts.build_row([], {"USD": 2292}, {"USD": 7.83512, "HKD": 1.0}, 200841, accruals=accr)
    assert row["accr"] == accr
    # Without accruals, shape stays byte-identical (no accr key)
    row_plain = day_parts.build_row([], {"USD": 2292}, {"USD": 7.83512, "HKD": 1.0}, 200841)
    assert "accr" not in row_plain
    assert day_parts.accruals_from_ledger({"BASE": {"exchangerate": 1}}) == {}
    print("t1 ledger accruals split & backward-compatible build_row OK")


def t2_parse_flex_accruals_and_broker_interest():
    divs = flex_dividends.parse_open_dividend_accruals(FIXTURE_FLEX_ACCRUALS)
    assert len(divs) == 2, divs                  # SUMMARY skipped
    assert divs[0]["symbol"] == "BIL" and divs[0]["pay_date"] == "2026-12-28"   # sorted by pay_date
    assert divs[0]["tax_local"] == 1.71 and divs[0]["net_local"] == 3.99        # negative tax normalized
    assert divs[1]["symbol"] == "TBF" and divs[1]["ex_date"] == "2026-12-23"
    assert divs[1]["gross_local"] == 90.65 and divs[1]["tax_local"] == 27.20
    assert divs[1]["net_local"] == 63.45 and divs[1]["wht_pct"] == 30.0
    assert abs(divs[1]["net_base"] - round(63.45 * 7.83512, 2)) < 0.01
    assert "U9876543" not in divs[1]["description"], "account id leaked in open dividend description"

    ints = flex_dividends.parse_interest_accruals(FIXTURE_FLEX_ACCRUALS)
    assert len(ints) == 1 and ints[0]["ccy"] == "USD" and ints[0]["ending_local"] == 2.32, ints

    paid = flex_dividends.parse_broker_interest(FIXTURE_FLEX_ACCRUALS)
    assert len(paid) == 2, paid                  # SUMMARY + Dividends skipped
    assert paid[0]["id"] == "88002" and paid[0]["amount"] == -1.25
    assert paid[1]["id"] == "88001" and paid[1]["amount"] == 4.15
    assert "U9876543" not in paid[1]["description"], "account id leaked in broker interest description"

    # Existing parse_cash_transactions contract untouched (only Dividends/PIL/WHT)
    cash_divs = flex_dividends.parse_cash_transactions(FIXTURE_FLEX_ACCRUALS)
    assert len(cash_divs) == 1 and cash_divs[0]["symbol"] == "COP"
    print("t2 Flex open dividend accruals, interest accruals & paid broker interest OK")


def t3_accruals_json_persistence_and_token_expiry():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "accruals.json"
        led = {
            "BASE": {"exchangerate": 1, "dividends": 608.79, "interest": 0.0},
            "USD": {"exchangerate": 7.83512, "dividends": 77.7, "interest": 0.0},
        }
        lv = flex_dividends.update_live_ledger_accruals(led, base_ccy="HKD", path=p)
        assert lv["div_base"] == 608.79 and lv["div_ccy"] == {"USD": 77.7}

        # Record expired Flex token: status becomes token_expired, live_ledger preserved
        fx = flex_dividends._record_flex_accruals(
            error=RuntimeError("Flex SendRequest: Token has expired. U9876543"), path=p)
        assert fx["status"] == "token_expired"
        assert "U9876543" not in fx["error"]
        doc = json.loads(p.read_text(encoding="utf-8"))
        assert doc["live_ledger"]["div_base"] == 608.79
        assert doc["flex"]["status"] == "token_expired"

        # Now succeed with mocked GBP rate lookup
        old_rate = flex_dividends.gbp_rate_on
        try:
            flex_dividends.gbp_rate_on = lambda day, ccy: 0.77 if ccy == "USD" else 0.10
            fx2 = flex_dividends._record_flex_accruals(xml_text=FIXTURE_FLEX_ACCRUALS, path=p)
        finally:
            flex_dividends.gbp_rate_on = old_rate
        assert fx2["status"] == "ok" and len(fx2["open_dividends"]) == 2
        assert fx2["open_dividends"][1]["gross_gbp"] == round(90.65 * 0.77, 2)
        assert fx2["open_dividends"][1]["tax_gbp"] == round(27.20 * 0.77, 2)
        assert fx2["open_dividends"][1]["net_gbp"] == round(63.45 * 0.77, 2)
        assert fx2["has_open_div_section"] is True and fx2["has_interest_section"] is True
        raw = p.read_text(encoding="utf-8")
        assert "U9876543" not in raw
    print("t3 accruals.json atomic write, redaction & token_expired state OK")


def t4_dashboard_js_day_breakdown_splits_accruals():
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "ACCR_URL" in html and "loadAccruals" in html
    assert "Accrued dividends (not yet paid)" in html
    assert "Accrued interest (not yet paid)" in html
    assert "Pending receivables — before &amp; after tax" in html
    assert "IB Flex token expired" in html
    # Execute the page's actual dayBreakdown + renderAccrualsBlock in Node if available
    node_bin = shutil.which("node")
    if not node_bin:
        print("t4 dashboard JS marker check OK (node unavailable on PATH)")
        return
    node = subprocess.run([node_bin, "-e", """
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const scripts = [...html.matchAll(/<script>([\\s\\S]*?)<\\/script>/g)].map(m => m[1]);
const js = scripts.sort((a,b) => b.length - a.length)[0];
const vm = require('vm');
// Syntax-check full script without running boot side effects
new vm.Script(js);
// Extract pure helpers via targeted slice
const idx = js.indexOf('function partsTs(');
const end = js.indexOf('function renderSheet(');
const accrIdx = js.indexOf('function pendingDivsFor(');
const accrEnd = js.indexOf('const escH=', accrIdx);
const box = {
  escH: t => String(t==null?'':t),
  fmtGBP: v => v==null?'—':'£'+Number(v).toFixed(2),
  ACCR: {
    live_ledger: {div_base: 608.79, int_base: 0, div_ccy: {USD: 77.7}, int_ccy: {}, fx: {USD: 7.83512, HKD: 1}},
    flex: {
      status: 'ok',
      open_dividends: [{symbol:'TBF', qty:259, gross_rate:0.35, ccy:'USD', ex_date:'2026-12-23', pay_date:'2026-12-30', gross_local:90.65, tax_local:27.20, net_local:63.45, wht_pct:30.0, gross_base:710.25, tax_base:213.12, net_base:497.14, net_gbp:48.86}],
      interest_accruals: [],
      broker_interest_paid: []
    }
  }
};
vm.runInNewContext(js.slice(idx, end) + '\\n' + js.slice(accrIdx, accrEnd), box);
const hist = {series: [{d:'2026-12-22', nl:200907, exc:0}, {d:'2026-12-23', nl:200932, exc:0}], flows: []};
const parts = {days: {
  '2026-12-22': {ts:'2026-12-22T23:25:16Z', nl:200907, exc:0, fx:{USD:7.835, HKD:1}, pos:{TBF:[259, 52716, 'USD']}, cash:{USD:18890.5}, accr:{div:111.7, int:0, div_ccy:{USD:14.25}, int_ccy:{}}, src:'live'},
  '2026-12-23': {ts:'2026-12-23T20:25:14Z', nl:200932, exc:0, fx:{USD:7.835, HKD:1}, pos:{TBF:[259, 52241, 'USD']}, cash:{USD:18890.5}, accr:{div:611.7, int:0, div_ccy:{USD:78.07}, int_ccy:{}}, src:'live'}
}};
const r = box.dayBreakdown('2026-12-23', hist, parts, [], []);
if (!r.accrSplit) throw new Error('accrSplit not true');
if (Math.abs(r.accrDiv - 500) > 0.01) throw new Error('bad accrDiv: ' + r.accrDiv);
if (Math.abs(r.accrInt) > 0.01) throw new Error('bad accrInt: ' + r.accrInt);
if (Math.abs(r.resid) > 0.5) throw new Error('nonzero resid: ' + r.resid);
const h = box.renderAccrualsBlock(true);
if (!h.includes('TBF') || !h.includes('2026-12-30') || !h.includes('90.65') || !h.includes('63.45')) throw new Error('missing TBF details');
console.log('NODE_JS_OK');
""", str(ROOT / "docs" / "index.html")], capture_output=True, text=True)
    if node.returncode == 0:
        assert "NODE_JS_OK" in node.stdout, node.stdout
        print("t4 dashboard JS syntax, dayBreakdown split & pending receivables render OK (Node)")
    else:
        # Fallback if node not on PATH
        if "not recognized" in node.stderr or "No such file" in node.stderr:
            print("t4 dashboard JS marker check OK (node unavailable on PATH)")
        else:
            raise AssertionError(f"Node JS test failed: {node.stderr}\n{node.stdout}")


if __name__ == "__main__":
    t1_ledger_accruals_extraction()
    t2_parse_flex_accruals_and_broker_interest()
    t3_accruals_json_persistence_and_token_expiry()
    t4_dashboard_js_day_breakdown_splits_accruals()
    print("ALL ACCRUALS TESTS PASS")
