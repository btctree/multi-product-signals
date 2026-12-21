"""UK tax of funds (ETFs) in uk_cgt: HMRC reporting vs non-reporting funds (21 Dec 2026).

The law (uk_funds.py docstring): a gain on a NON-reporting fund is an offshore income gain -
income, not CGT; its loss stays a capital loss; its units are not pooled but matched same day,
30 days, then latest buy first. A reporting fund is pooled like a share; its excess reportable
income is taxed on the fund distribution date and added to the cost. A bond fund pays interest.
Run: python execution/test_uk_funds.py
"""
import os
import re
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uk_cgt     # noqa: E402
import uk_funds   # noqa: E402

_n = [0]


def row(sym, side, qty, px, day, rate=0.8, ccy="USD", com=1.0, name="", source="api", cid=0):
    _n[0] += 1
    return {"execId": "uf.%04d" % _n[0], "date": day, "ts": day + " 14:30", "symbol": sym,
            "con_id": cid, "sec_type": "STK", "side": side, "qty": float(qty), "price": px,
            "ccy": ccy, "commission": com, "commission_ccy": ccy, "gbp_rate": rate,
            "gbp_rate_commission": rate, "source": source, "name": name, "flags": []}


def run(rows, today=date(2027, 6, 1), divs=(), eri=()):
    return uk_cgt.compute([dict(r) for r in rows], today=today, div_rows=list(divs), eri=list(eri))


def disp(rep, sym, day=None):
    return next(d for d in rep["disposals"] if d["symbol"] == sym and (day is None or d["date"] == day))


def t1_non_reporting_last_in_first_out():
    """TBF bought at 20 then 30, half sold: matched with the LATER buy (s106A(6)), not the
    average a share's pool would give; a buy within 30 days after the sale still comes first."""
    rows = [row("TBF", "BOT", 100, 20.0, "2026-01-05"), row("TBF", "BOT", 100, 30.0, "2026-03-02"),
            row("TBF", "SLD", 100, 35.0, "2026-06-01")]
    d = disp(run(rows), "TBF")
    assert d["rules"] == ["lifo"] and d["slices"][0]["acq_date"] == "2026-03-02", d["slices"]
    want = 100 * 35 * 0.8 - 0.8 - (100 * 30 * 0.8 + 0.8)
    assert abs(d["gain_gbp"] - want) < 0.01, (d["gain_gbp"], want)
    # the same trades in a share: the pool's average cost (25)
    share = disp(run([dict(r, symbol="AAPL") for r in rows]), "AAPL")
    assert share["rules"] == ["s104_pool"] and abs(share["gain_gbp"] - (2800 - 0.8 - (2000 + 0.8))) < 0.01
    op = next(o for o in run(rows)["open_positions"] if o["symbol"] == "TBF")
    assert op["held_since"] == "2026-01-05" and abs(op["cost_gbp"] - (1600 + 0.8)) < 0.01, op
    # a buy 10 days after the sale is matched first (30-day rule), then the latest earlier buy
    rows2 = rows[:2] + [row("TBF", "SLD", 150, 35.0, "2026-06-01"), row("TBF", "BOT", 60, 33.0, "2026-06-11")]
    d2 = disp(run(rows2), "TBF")
    got = [(s["rule"], s["acq_date"], s["qty"]) for s in d2["slices"]]
    assert got == [("30_day", "2026-06-11", 60), ("lifo", "2026-03-02", 90)], got
    print("t1 non-reporting fund: 30-day rule, then the latest earlier buy (no s104 pool); a share pools OK")


def t2_gain_is_income_loss_is_capital():
    rows = [row("TBF", "BOT", 100, 20.0, "2026-05-01"), row("TBF", "SLD", 100, 25.0, "2026-07-01"),
            row("USDU", "BOT", 100, 30.0, "2026-05-01"), row("USDU", "SLD", 100, 26.0, "2026-07-01"),
            row("MSFT", "BOT", 10, 400.0, "2026-05-01"), row("MSFT", "SLD", 10, 420.0, "2026-07-01")]
    rep = run(rows)
    t, u, m = disp(rep, "TBF"), disp(rep, "USDU"), disp(rep, "MSFT")
    assert t["tax_treatment"] == "offshore_income_gain" and t["cgt_gain_gbp"] == 0.0 \
        and t["oig_gbp"] == t["gain_gbp"] > 0, t
    assert u["tax_treatment"] == "capital_loss" and u["cgt_gain_gbp"] == u["gain_gbp"] < 0 \
        and u["oig_gbp"] == 0.0 and "reg 42" in u["fund_note"], u
    assert "fund" not in m and "tax_treatment" not in m and "oig_gbp" not in m
    y = rep["years"]["2026/27"]
    # CGT: the share's gain only; the fund's loss is a capital loss; the fund's gain is income
    assert y["all_gains_gbp"] == m["gain_gbp"] and y["all_losses_gbp"] == -u["gain_gbp"], y
    assert y["all_oig_gbp"] == y["oig_gbp"] == t["gain_gbp"] and y["oig_disposals"] == 1, y
    assert y["fund_disposals"] == 2 and y["disposals"] == 3
    # every sale still counts towards the SA108 proceeds (worth over £50,000 test)
    assert abs(y["all_proceeds_gbp"] - (2000 + 2080 + 3360)) < 0.01, y["all_proceeds_gbp"]
    assert y["all_net_gain_gbp"] == round(m["gain_gbp"] + u["gain_gbp"], 2)   # the OIG is not netted
    print("t2 a non-reporting fund's gain is income (out of CGT), its loss a capital loss; a share "
          "unchanged; all sales in the SA108 proceeds OK")


def t3_reporting_fund_is_cgt():
    rows = [row("GLD", "BOT", 10, 300.0, "2026-01-05"), row("GLD", "BOT", 10, 340.0, "2026-02-02"),
            row("GLD", "SLD", 10, 360.0, "2026-06-01")]
    d = disp(run(rows), "GLD")
    assert d["fund"]["hmrc"] == "reporting" and d["fund"]["hmrc_ref"] == "S0137-0001", d["fund"]
    assert d["rules"] == ["s104_pool"] and d["tax_treatment"] == "capital_gain" and "oig_gbp" not in d
    assert abs(d["gain_gbp"] - (10 * 360 * 0.8 - 0.8 - (6400 * 0.8 + 1.6) / 2)) < 0.01, d["gain_gbp"]
    y = run(rows)["years"]["2026/27"]
    assert y["all_gains_gbp"] == d["gain_gbp"] and y["all_oig_gbp"] == 0.0 and y["oig_disposals"] == 0
    print("t3 an HMRC reporting fund (GLD) is pooled and its gain is a capital gain OK")


def t4_bought_before_the_fund_was_reporting():
    """QQQ became a reporting fund on 1 Oct 2024: units bought before that give an offshore
    income gain on the WHOLE gain (reg 17(3)) unless a reg 48 election was made."""
    rows = [row("QQQ", "BOT", 10, 400.0, "2024-06-03"), row("QQQ", "SLD", 10, 500.0, "2026-06-01")]
    d = disp(run(rows), "QQQ")
    assert d["fund"]["hmrc"] == "reporting" and d["tax_treatment"] == "offshore_income_gain", d
    assert d["rules"] == ["lifo"] and "reg 48" in d["fund_note"] and "2024-06-03" in d["fund_note"]
    rows2 = [row("QQQ", "BOT", 10, 400.0, "2024-10-01"), row("QQQ", "SLD", 10, 500.0, "2026-06-01")]
    d2 = disp(run(rows2), "QQQ")
    assert d2["tax_treatment"] == "capital_gain" and d2["rules"] == ["s104_pool"], d2
    print("t4 QQQ bought before its reporting date: offshore income gain (reg 17(3)); on the day: CGT OK")


def t5_unknown_etf_and_unvalued():
    rows = [row("ABCD", "BOT", 10, 50.0, "2026-05-01", name="Some Index ETF"),
            row("ABCD", "SLD", 10, 60.0, "2026-06-01", name="Some Index ETF"),
            row("BIL", "BOT", 10, 91.0, "2026-05-01", rate=0),
            row("BIL", "SLD", 10, 92.0, "2026-06-01")]
    rep = run(rows)
    a, b = disp(rep, "ABCD"), disp(rep, "BIL")
    assert a["fund"]["hmrc"] == "not_in_table" and a["tax_treatment"] == "offshore_income_gain" \
        and "HMRC's reporting-fund list" in a["fund_note"], a
    assert b["tax_treatment"] == "unknown" and b["oig_gbp"] is None and b["cgt_gain_gbp"] is None, b
    y = rep["years"]["2026/27"]
    assert y["oig_unvalued"] == 1 and y["oig_disposals"] == 1, y
    print("t5 an ETF not in the table is a non-reporting fund (flagged); an unvalued fund sale is "
          "in no figure OK")


def t6_excess_reportable_income():
    """SMH held at its 30 Sep 2026 period end: income on 31 Mar 2027 (2026/27), and the same
    amount added to the cost of the units; no entry yet -> listed as missing."""
    rows = [row("SMH", "BOT", 100, 300.0, "2026-06-01"), row("SMH", "SLD", 100, 320.0, "2027-05-03")]
    eri = [{"isin": "US92189F6768", "period_end": "2026-09-30", "per_unit": 0.5, "ccy": "USD",
            "gbp_rate": 0.75, "source": "test"}]
    rep = run(rows, eri=eri)
    it = rep["eri"]["items"][0]
    assert (it["period_end"], it["distribution_date"], it["tax_year"], it["units"]) == \
        ("2026-09-30", "2027-03-31", "2026/27", 100), it
    assert it["income_gbp"] == 37.5 and it["income_type"] == "dividend", it
    assert rep["eri"]["years"]["2026/27"]["dividend_gbp"] == 37.5
    with_eri = disp(rep, "SMH")["gain_gbp"]
    without = disp(run(rows, eri=[dict(eri[0], per_unit=0.0)]), "SMH")["gain_gbp"]
    assert abs((without - with_eri) - 37.5) < 0.01, (without, with_eri)
    missing = run(rows)["eri"]["items"][0]
    assert missing.get("missing") and "income_gbp" not in missing, missing
    # sold after the period end but before the distribution date: still taxed, and the cost is
    # raised just before that sale (reg 99(5))
    rows2 = [row("SMH", "BOT", 100, 300.0, "2026-06-01"), row("SMH", "SLD", 100, 320.0, "2026-11-02")]
    rep2 = run(rows2, eri=eri)
    assert rep2["eri"]["items"][0]["income_gbp"] == 37.5
    g0 = disp(run(rows2, eri=[dict(eri[0], per_unit=0.0)]), "SMH")["gain_gbp"]
    assert abs((g0 - disp(rep2, "SMH")["gain_gbp"]) - 37.5) < 0.01
    # not held at the period end: nothing
    rows3 = [row("SMH", "BOT", 100, 300.0, "2026-06-01"), row("SMH", "SLD", 100, 320.0, "2026-08-03")]
    assert "eri" not in run(rows3, eri=eri)
    # a bond reporting fund's excess is interest
    rows4 = [row("SHY", "BOT", 50, 82.0, "2026-01-05")]
    it4 = run(rows4)["eri"]["items"][0]
    assert it4["income_type"] == "interest" and it4["period_end"] == "2026-02-28" and it4["missing"]
    print("t6 excess reportable income: taxed on the distribution date, added to the cost (before an "
          "earlier sale too), missing entries listed, a bond fund's is interest OK")


def t7_fund_payouts_interest_or_dividend():
    divs = [  # SQQQ's old line books a withholding adjustment under "SQQQ.OLD" with the old ISIN
        {"id": "1", "date": "2025-09-30", "symbol": "SQQQ", "ccy": "USD", "amount": 4.85, "type": "dividend",
         "gbp_rate": 0.74, "description": "SQQQ(US74347G1922) CASH DIVIDEND USD 0.24 PER SHARE"},
        {"id": "2", "date": "2025-09-30", "symbol": "SQQQ.OLD", "ccy": "USD", "amount": -1.46, "type": "wht",
         "gbp_rate": 0.74, "description": "SQQQ.OLD(US74347G1922) CASH DIVIDEND - US TAX"},
        {"id": "3", "date": "2025-10-03", "symbol": "QQQ", "ccy": "USD", "amount": 10.0, "type": "dividend",
         "gbp_rate": 0.74, "description": "QQQ(US46090E1038) CASH DIVIDEND"},
        {"id": "4", "date": "2025-10-03", "symbol": "MSFT", "ccy": "USD", "amount": 8.0, "type": "dividend",
         "gbp_rate": 0.74, "description": "MSFT(US5949181045) CASH DIVIDEND"},
        {"id": "5", "date": "2025-11-03", "symbol": "TQQQ", "ccy": "USD", "amount": 2.0, "type": "dividend",
         "gbp_rate": 0.74, "description": "TQQQ CASH DIVIDEND"}]
    dv = uk_cgt.dividends_section(divs)
    pays = {p["symbol"]: p for p in dv["payments"]}
    assert "SQQQ.OLD" not in pays and pays["SQQQ"]["wht_local"] == 1.46, pays.get("SQQQ")
    assert pays["SQQQ"]["income_type"] == "interest" and pays["SQQQ"]["fund_isin"] == "US74350P6759"
    assert pays["QQQ"]["income_type"] == "dividend" and "income_type" not in pays["MSFT"]
    assert pays["TQQQ"]["income_type"] == "dividend" and "60%" in pays["TQQQ"]["income_note"]
    y = dv["years"]["2025/26"]
    assert y["interest_payments"] == 1 and y["interest_gross_gbp"] == round(4.85 * 0.74, 2), y
    assert y["payments"] == 3 and y["gross_gbp"] == round(10 * 0.74 + 8 * 0.74 + 2 * 0.74, 2), y
    assert y["above_allowance_gbp"] == 0.0
    print("t7 a bond fund's payout is interest (totalled apart), an equity fund's a dividend; "
          "SQQQ.OLD's adjustment meets SQQQ's payment OK")


def t8_table_covers_every_fund_the_bot_can_buy():
    import v19_own
    src = open(os.path.join(HERE, "ib_bot.py"), encoding="utf-8").read()
    park = re.search(r'^PARK_SYMBOL\s*=\s*"([^"]+)"', src, re.M).group(1)
    names = set(v19_own.FUNDS) | {park} | {uk_funds.norm_symbol(s) for s in getattr(v19_own, "HK_CRYPTO", ())}
    page = open(os.path.join(os.path.dirname(HERE), "docs", "index.html"), encoding="utf-8").read()
    m = re.search(r"const F=\{USD:\[(.*?)\],\s*HKD:\[(.*?)\]\}", page, re.S)
    usd = re.findall(r"'([A-Z0-9]+)'", m.group(1))
    hkd = re.findall(r"'([0-9]+)'", m.group(2))
    for s in names:
        ccy = "HKD" if uk_funds.norm_symbol(s).isdigit() else "USD"
        assert uk_funds.lookup(s, ccy), "no UK tax entry for %s" % s
    for s in usd:
        assert uk_funds.lookup(s, "USD"), "the page's fund list has %s; uk_funds.py does not" % s
    for s in hkd:
        assert uk_funds.lookup(s, "HKD"), s
    assert uk_funds.lookup("3042", "JPY") is None and uk_funds.lookup("NTRS", "USD", name="Northern Trust") is None
    assert uk_funds.lookup("3042.HK", "HKD")["isin"] == "HK0001009700"
    assert uk_funds.lookup(isin="US74347G1922")["symbols"][0][0] == "SQQQ"
    reporting = sorted(f["symbols"][0][0] for f in uk_funds.FUNDS.values() if f["reporting"])
    assert reporting == ["GDX", "GLD", "IEF", "KWEB", "PALL", "PPLT", "QQQ", "SHY", "SMH"], reporting
    for isin in uk_funds.FUNDS:                      # every ISIN passes its check digit
        digits = "".join(str(int(c, 36)) for c in isin[:-1])
        tot = 0
        for i, ch in enumerate(reversed(digits)):
            n = int(ch) * (2 if i % 2 == 0 else 1)
            tot += n // 10 + n % 10
        assert (10 - tot % 10) % 10 == int(isin[-1]), isin
    print("t8 every fund V19, the SGOV park and the page can hold has a UK tax entry; ISINs check OK")


def t9_dates():
    f = uk_funds.lookup("SHY", "USD")
    assert [d.isoformat() for d in uk_funds.period_ends(f, "2027-01-01", "2028-12-31")] == \
        ["2027-02-28", "2028-02-29"]
    assert uk_funds.distribution_date(date(2026, 9, 30)) == date(2027, 3, 31)
    assert uk_funds.distribution_date(date(2025, 12, 31)) == date(2026, 6, 30)
    assert uk_funds.distribution_date(date(2028, 2, 29)) == date(2028, 8, 31)
    assert uk_funds.distribution_date(date(2026, 5, 31)) == date(2026, 11, 30)
    q = uk_funds.lookup("QQQ", "USD")
    assert uk_funds.reporting_on(q, "2024-09-30") is None and uk_funds.reporting_on(q, "2024-10-01")
    assert not uk_funds.reporting_throughout(q, "2024-09-30", "2026-01-01")
    print("t9 period ends (last day of February), distribution dates, reporting dates OK")


def t10_contract_id_check_and_same_day_merge():
    rows = [row("TBF", "BOT", 100, 20.0, "2026-05-01", cid=67531165),
            row("TBF", "SLD", 60, 25.0, "2026-07-01", cid=67531165),
            row("TBF", "SLD", 40, 19.0, "2026-07-01", cid=67531165)]
    rep = run(rows)
    d = disp(rep, "TBF")
    assert d["fills"] == 2 and d["tax_treatment"] == "offshore_income_gain", d
    assert d["oig_gbp"] == d["gain_gbp"] and "warnings" not in rep     # one disposal, net gain
    rep2 = run([dict(r, con_id=555) for r in rows])
    assert any("555" in w and "uk_funds.py" in w for w in rep2["warnings"]), rep2.get("warnings")
    print("t10 one day's fund fills are one disposal, judged on its net gain; an unexpected IB "
          "contract id is warned OK")


def t11_a_closed_round_trip_does_not_decide_a_later_holding():
    """QQQ bought and sold in 2024 before its listing (1 Oct 2024), bought again in 2025: the
    later holding is a reporting-fund holding - pooled, with its excess reportable income."""
    later = [row("QQQ", "BOT", 10, 500.0, "2025-01-02"), row("QQQ", "BOT", 10, 400.0, "2025-03-03"),
             row("QQQ", "SLD", 10, 520.0, "2026-06-01")]
    early = [row("QQQ", "BOT", 5, 450.0, "2024-06-03"), row("QQQ", "SLD", 5, 460.0, "2024-08-01")]
    eri = [{"isin": "US46090E1038", "period_end": "2025-09-30", "per_unit": 1.0, "ccy": "USD",
            "gbp_rate": 0.75, "source": "test"}]
    a, b = run(early + later, eri=eri), run(later, eri=eri)
    da, db = disp(a, "QQQ", "2026-06-01"), disp(b, "QQQ", "2026-06-01")
    assert da["rules"] == db["rules"] == ["s104_pool"] and da["gain_gbp"] == db["gain_gbp"], (da, db)
    assert da["tax_treatment"] == "capital_gain" and "fund_note" not in da
    assert a["eri"]["items"] == b["eri"]["items"] and a["eri"]["items"][0]["income_gbp"] == 15.0
    oa = next(o for o in a["open_positions"] if o["symbol"] == "QQQ")
    assert "fund_note" not in oa and oa["held_since"] == "2025-01-02", oa
    e = disp(a, "QQQ", "2024-08-01")
    assert e["tax_treatment"] == "offshore_income_gain" and e["fund"]["hmrc"] == "non_reporting"
    print("t11 a round trip closed before a fund's listing leaves the later holding pooled, with its "
          "excess reportable income OK")


def t12_units_held_across_the_listing():
    """QQQ bought 2024-06-03 and held: excess reportable income is due for every period end
    it was a reporting fund (reg 94(3)) and raises the cost of those units; on a sale only
    the pre-listing units' gain is an offshore income gain, and only conditionally
    (reg 17(3)(d)); a later lot's loss stays a capital loss."""
    eri = [{"isin": "US46090E1038", "period_end": "2025-09-30", "per_unit": 1.0, "ccy": "USD",
            "gbp_rate": 0.75, "source": "test"}]
    held = [row("QQQ", "BOT", 10, 400.0, "2024-06-03")]
    r = run(held, today=date(2026, 12, 21), eri=eri)
    its = r["eri"]["items"]
    assert [(i["period_end"], i["units"]) for i in its] == [("2025-09-30", 10), ("2026-09-30", 10)], its
    assert its[0]["income_gbp"] == 7.5 and its[1]["missing"] and its[1]["awaiting_report"]
    o = r["open_positions"][0]
    assert abs(o["cost_gbp"] - (10 * 400 * 0.8 + 0.8 + 7.5)) < 0.01 and "reg 17(3)" in o["fund_note"], o
    rows = held + [row("QQQ", "BOT", 10, 600.0, "2025-01-06"), row("QQQ", "SLD", 20, 590.0, "2026-06-01")]
    d = disp(run(rows, eri=eri), "QQQ")
    assert d["rules"] == ["lifo"] and d["oig_conditional"] and d["tax_treatment"] == "offshore_income_gain"
    net = 20 * 590 * 0.8 - 0.8
    pre = net / 2 - (10 * 400 * 0.8 + 0.8 + 7.5)         # the 2024 units, cost raised by the income
    post = net / 2 - (10 * 600 * 0.8 + 0.8 + 7.5)        # a loss: stays a capital loss
    assert abs(d["oig_gbp"] - pre) < 0.02 and abs(d["cgt_gain_gbp"] - post) < 0.02 and post < 0, d
    assert "2024-06-03" in d["fund_note"] and "2024-09-30" in d["fund_note"] and "only the part" in d["fund_note"]
    # a sale that takes only the later lot: a capital gain, marked as a mixed holding
    rows2 = held + [row("QQQ", "BOT", 10, 500.0, "2025-06-03"), row("QQQ", "SLD", 10, 590.0, "2026-06-03")]
    d2 = disp(run(rows2), "QQQ")
    assert d2["tax_treatment"] == "capital_gain" and "mixed holding" in d2["fund_note"], d2
    print("t12 units held across a fund's listing: excess reportable income for each period end, "
          "added to their cost; only their part of a sale is an offshore income gain, conditional; "
          "a sale of later units is flagged as a mixed holding OK")


def t13_sold_before_a_period_end_and_bought_back_after():
    """reg 94(3A): SMH sold 25 Sep, bought back 5 Oct (the 30-day rule matches them): the
    holder counts as holding at the 30 Sep period end."""
    eri = [{"isin": "US92189F6768", "period_end": "2026-09-30", "per_unit": 0.5, "ccy": "USD",
            "gbp_rate": 0.75, "source": "test"}]
    rows = [row("SMH", "BOT", 100, 300.0, "2026-01-05"), row("SMH", "SLD", 100, 310.0, "2026-09-25"),
            row("SMH", "BOT", 100, 305.0, "2026-10-05"), row("SMH", "SLD", 100, 330.0, "2027-05-04")]
    r = run(rows, eri=eri)
    assert [(i["period_end"], i["units"], i["income_gbp"]) for i in r["eri"]["items"]] == \
        [("2026-09-30", 100, 37.5)], r["eri"]["items"]
    assert disp(r, "SMH", "2026-09-25")["rules"] == ["30_day"]
    g = disp(r, "SMH", "2027-05-04")["gain_gbp"]
    g0 = disp(run(rows, eri=[dict(eri[0], per_unit=0.0)]), "SMH", "2027-05-04")["gain_gbp"]
    assert abs((g0 - g) - 37.5) < 0.01, (g0, g)
    print("t13 sold before a period end and bought back within 30 days after it: still held at "
          "the period end (reg 94(3A)) OK")


def t14_missing_excess_income_marks_the_sale():
    rows = [row("SMH", "BOT", 100, 300.0, "2025-06-02"), row("SMH", "SLD", 100, 320.0, "2026-01-05")]
    r = run(rows, today=date(2026, 2, 1))
    it = r["eri"]["items"][0]
    assert it["missing"] and it["awaiting_report"] and it["distribution_date"] == "2026-03-31", it
    d = disp(r, "SMH")
    assert d["eri_pending"] == ["2025-09-30"] and "uk_fund_eri.json" in d["fund_note"], d
    assert r["years"]["2025/26"]["eri_pending"] == 1
    late = run(rows, today=date(2026, 6, 1))["eri"]["items"][0]
    assert late["missing"] and "awaiting_report" not in late
    unv = [{"isin": "US92189F6768", "period_end": "2025-09-30", "per_unit": 0.0405, "ccy": "USD",
            "gbp_rate": None, "source": "test"}]
    assert disp(run(rows, eri=unv), "SMH")["eri_pending"] == ["2025-09-30"]
    # a sale in a LATER holding is not marked
    rows2 = rows + [row("SMH", "BOT", 10, 300.0, "2026-03-02"), row("SMH", "SLD", 10, 310.0, "2026-04-01")]
    assert "eri_pending" not in disp(run(rows2), "SMH", "2026-04-01")
    print("t14 excess reportable income not entered: the item says the fund's report is due (or "
          "missing), and the sale after that period end is marked OK")


def t15_bad_entries_in_the_excess_income_file():
    rows = [row("SMH", "BOT", 1000, 300.0, "2025-06-02")]
    base = {"isin": "US92189F6768", "period_end": "2025-09-30", "ccy": "USD", "source": "test"}
    for bad in ({"per_unit": "0,0405", "gbp_rate": 0.79}, {"per_unit": 0.0405, "gbp_rate": "abc"},
                {"per_unit": None, "gbp_rate": 0.79}, {"per_unit": -1, "gbp_rate": 0.79}):
        r = run(rows, today=date(2026, 6, 1), eri=[dict(base, **bad)])
        it = r["eri"]["items"][0]
        assert it.get("missing") and "income_gbp" not in it, (bad, it)
        assert any("uk_fund_eri.json" in w for w in r["warnings"]), bad
    ok = run(rows, today=date(2026, 6, 1), eri=[dict(base, per_unit="0.0405", gbp_rate="0.79")])
    assert ok["eri"]["items"][0]["income_gbp"] == round(1000 * 0.0405 * 0.79, 2)
    print("t15 a value in the excess-income file that is not a number is reported and treated as "
          "not entered; the report is still built OK")


def t16_funds_the_ledger_cannot_name():
    """Live fills carry no name: an ETF in the repo's lists but not in the table is still a
    fund; a symbol in no list is flagged for a check."""
    rows = [row("VOO", "BOT", 10, 500.0, "2026-05-01"), row("VOO", "SLD", 10, 550.0, "2026-07-01"),
            row("ZZQX", "BOT", 10, 50.0, "2026-05-01"), row("ZZQX", "SLD", 10, 55.0, "2026-07-01"),
            row("MSFT", "BOT", 1, 400.0, "2026-05-01")]
    r = run(rows)
    v = disp(r, "VOO")
    assert v["fund"]["hmrc"] == "not_in_table" and v["tax_treatment"] == "offshore_income_gain", v
    assert r["check_symbols"] == ["ZZQX USD"], r.get("check_symbols")
    import json
    names = json.load(open(os.path.join(os.path.dirname(HERE), "data", "company_names.json"), encoding="utf-8"))
    fundish = re.compile(r"\bETF\b|\bETN\b|\bFund\b|iShares|SPDR|ProShares|Direxion|Vanguard|VanEck|"
                         r"Invesco (QQQ|DB)|(Silver|Bitcoin|Ethereum|Gold) Trust|Gold Shares", re.I)
    companies = {"IVZ"}
    miss = [k for k, n in names.items() if fundish.search(n) and k not in companies and
            not uk_funds.lookup(uk_cgt._bare(k), "USD")]
    assert not miss, "fund-like names with no entry in uk_funds.py (FUNDS or OTHER_ETFS): %s" % miss
    # every ETF the engines list (both copies): a name regex cannot be relied on
    root = os.path.dirname(HERE)
    for rel in (("engine", "universe.py"), ("engine", "v19_runtime", "engine", "universe.py")):
        src = open(os.path.join(root, *rel), encoding="utf-8").read()
        syms = set()
        for nm in ("MACRO_ETFS", "LEV_ETFS", "ETF_SET", "BONDS"):
            m = re.search(r"^%s\s*=\s*[\[{](.*?)[\]}]" % nm, src, re.M | re.S)
            assert m, (rel, nm)
            syms |= set(re.findall(r'"([A-Z0-9.\-]+)"', m.group(1)))
        assert len(syms) >= 55, (rel, len(syms))
        miss = sorted(x for x in syms if not uk_funds.lookup(x, "USD"))
        assert not miss, "ETFs in %s with no entry in uk_funds.py: %s" % ("/".join(rel), miss)
    for x in ("ARKK", "BITX", "NVDL", "CPER", "UUP"):
        d = disp(run([row(x, "BOT", 10, 50.0, "2026-05-01"), row(x, "SLD", 10, 60.0, "2026-07-01")]), x)
        assert d["fund"]["hmrc"] == "not_in_table" and d["tax_treatment"] == "offshore_income_gain", d
    for x in ("KWEB", "PPLT", "PALL"):
        d = disp(run([row(x, "BOT", 10, 50.0, "2026-05-01"), row(x, "SLD", 10, 60.0, "2026-07-01")]), x)
        assert d["fund"]["hmrc"] == "reporting" and d["tax_treatment"] == "capital_gain", d
    print("t16 an ETF the ledger cannot name is still a fund (OTHER_ETFS); a symbol in no list is "
          "flagged; every fund-like name in company_names.json and every ETF in the engines' "
          "lists is covered OK")


def t17_open_points_marked():
    rows = [row("SLV", "BOT", 100, 30.0, "2026-05-01"), row("SLV", "SLD", 100, 33.0, "2026-07-01"),
            row("3042", "BOT", 500, 10.0, "2026-05-04", ccy="HKD", rate=0.1)]
    r = run(rows)
    assert "reg 29" in disp(r, "SLV")["fund_note"]
    assert "reg 29" in next(o for o in r["open_positions"] if o["symbol"] == "3042")["fund_note"]
    divs = [{"id": "1", "date": "2026-06-01", "symbol": "MSFT", "ccy": "USD", "amount": 480.0 / 0.8,
             "type": "dividend", "gbp_rate": 0.8, "description": "MSFT CASH DIVIDEND"}]
    eri = [{"isin": "US92189F6768", "period_end": "2026-09-30", "per_unit": 1.0, "ccy": "USD",
            "gbp_rate": 0.75, "source": "test"}]
    r2 = run([row("SMH", "BOT", 100, 300.0, "2026-06-01")], today=date(2027, 4, 2), divs=divs, eri=eri)
    y = r2["dividends"]["years"]["2026/27"]
    assert y["eri_dividend_gbp"] == 75.0 and y["above_allowance_gbp"] == 55.0, y
    print("t17 open points marked: a bullion or coin trust's transparency (reg 29); excess "
          "reportable income counted against the dividend allowance OK")


def t18_second_review_fixes():
    """A share's cost is exactly as before; one day's fills keep the fund flags; a sale of only
    units bought after a period end is not marked; a sale of pre- and post-listing units together
    says the split is one reading; a fund that stops reporting does not re-match a sale already
    made; an excess-income file that cannot be read is warned about."""
    # a share's 30-day slice: q*price*rate as always (no extra 0.0 term in the product)
    sh = [row("MSFT", "BOT", 10, 400.0, "2025-01-06", rate=0.78), row("MSFT", "SLD", 5, 450.0, "2025-05-08", rate=0.78),
          row("MSFT", "BOT", 5, 400.25, "2025-05-18", rate=0.78)]
    assert disp(run(sh), "MSFT")["cost_gbp"] == round(5 * 400.25 * 0.78 + 0.78, 2) == 1561.76
    # SMH: a sale split into two fills, the first matched by the 30-day rule
    smh = [row("SMH", "BOT", 100, 300.0, "2026-06-01"),
           dict(row("SMH", "SLD", 10, 320.0, "2026-11-02"), ts="2026-11-02 14:31"),
           dict(row("SMH", "SLD", 10, 320.0, "2026-11-02"), ts="2026-11-02 14:32"),
           row("SMH", "BOT", 10, 310.0, "2026-11-20")]
    r = run(smh, today=date(2027, 2, 1))
    d = disp(r, "SMH")
    assert d.get("fills") == 2 and d["eri_pending"] == ["2026-09-30"] and r["years"]["2026/27"]["eri_pending"] == 1, d
    # QQQ: pre-listing units held; a sale of only a lot bought after the period end
    q = [row("QQQ", "BOT", 10, 400.0, "2024-06-03"), row("QQQ", "BOT", 5, 600.0, "2025-11-03"),
         row("QQQ", "SLD", 5, 620.0, "2025-12-01")]
    assert "eri_pending" not in disp(run(q, today=date(2026, 1, 1)), "QQQ")
    # QQQ: pre- and post-listing lots in one sale at a net loss
    q2 = [row("QQQ", "BOT", 10, 400.0, "2024-06-03"), row("QQQ", "BOT", 10, 700.0, "2025-01-06"),
          row("QQQ", "SLD", 20, 550.0, "2026-06-01")]
    d2 = disp(run(q2), "QQQ")
    assert d2["gain_gbp"] < 0 and d2["oig_gbp"] > 0 and d2["oig_conditional"], d2
    assert "another reading" in d2["fund_note"] and "mixed holding" in d2["fund_note"], d2["fund_note"]
    # GLD stops reporting on 2027-03-31: a sale made while it reported keeps its pool match
    isin = uk_funds.lookup("GLD", "USD")["isin"]
    old = uk_funds.FUNDS[isin]["reporting"]
    uk_funds.FUNDS[isin]["reporting"] = [(old[0][0], "2027-03-31", old[0][2])]
    try:
        g = [row("GLD", "BOT", 10, 300.0, "2026-06-01"), row("GLD", "BOT", 10, 320.0, "2026-10-01"),
             row("GLD", "SLD", 10, 350.0, "2026-12-01")]
        a = disp(run(g, today=date(2027, 2, 1)), "GLD")
        b = disp(run(g, today=date(2027, 7, 1)), "GLD")
        assert a["rules"] == b["rules"] == ["s104_pool"] and a["gain_gbp"] == b["gain_gbp"], (a, b)
        assert "fund_note" not in b or "before the fund became" not in b["fund_note"], b
        later = disp(run(g + [row("GLD", "SLD", 10, 360.0, "2027-06-01")], today=date(2027, 7, 1)),
                     "GLD", "2027-06-01")
        assert later["tax_treatment"] == "offshore_income_gain" and "reg 100" in later["fund_note"], later
    finally:
        uk_funds.FUNDS[isin]["reporting"] = old
    # an excess-income file that is not valid JSON: warned, every entry treated as not entered
    import tempfile
    from pathlib import Path
    keep = uk_cgt.ERI_FILE
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "uk_fund_eri.json"
        p.write_text('{"entries": [{"isin": "US92189F6768", "period_end": "2025-09-30",},]}', encoding="utf-8")
        uk_cgt.ERI_FILE = p
        try:
            r3 = uk_cgt.compute([dict(x) for x in [row("SMH", "BOT", 100, 300.0, "2025-06-02")]],
                                today=date(2026, 6, 1), div_rows=[], eri=None)
        finally:
            uk_cgt.ERI_FILE = keep
    assert any("could not be read" in w for w in r3["warnings"]) and r3["eri"]["items"][0]["missing"], r3
    bad = run([row("SMH", "BOT", 100, 300.0, "2025-06-02")], today=date(2026, 6, 1),
              eri=[{"isin": "US92189F6768", "period_end": "2025-09-30", "per_unit": "0,04", "ccy": "USD",
                    "gbp_rate": 0.79, "source": "test"}])
    assert bad["eri"]["items"][0].get("entry_rejected"), bad["eri"]
    print("t18 a share's cost is exactly as before; one day's fills keep the fund flags; a later lot "
          "is not marked pending; a mixed sale names the other reading; a fund that stops reporting "
          "does not re-match an earlier sale; an unreadable excess-income file is warned OK")


def t19_third_review_fixes():
    """Two readings of a sale shown with both figures; a net loss is never called an income gain;
    a holding kept past a fund's leaving the list is marked; a file saved with a byte-order mark
    is read; a share's floating-point leftover is matched exactly as before."""
    # pre- and post-listing QQQ lots, net loss: no income gain on the whole-sale reading
    q2 = [row("QQQ", "BOT", 10, 400.0, "2024-06-03"), row("QQQ", "BOT", 10, 700.0, "2025-01-06"),
          row("QQQ", "SLD", 20, 550.0, "2026-06-01")]
    d = disp(run(q2), "QQQ")
    assert d["oig_conditional"] and d["oig_other_reading_gbp"] == 0.0, d
    assert "no offshore income gain (reg 42)" in d["fund_note"] and "loss on this sale (-" not in d["fund_note"]
    # pre-listing lot at a loss, later lot at a gain: a capital gain here, an income gain on the other reading
    q3 = [row("QQQ", "BOT", 10, 700.0, "2024-06-03"), row("QQQ", "BOT", 10, 300.0, "2025-01-06"),
          row("QQQ", "SLD", 20, 550.0, "2026-06-01")]
    r = run(q3)
    d = disp(r, "QQQ")
    assert d["tax_treatment"] == "capital_gain" and not d.get("oig_conditional"), d
    assert d["oig_other_reading_gbp"] == d["gain_gbp"] > 0, d
    y = r["years"]["2026/27"]
    assert y["oig_conditional"] == 0 and y["oig_other_reading"] == 1 and y["oig_other_reading_this_gbp"] == 0.0
    # a non-reporting fund: lots at a gain and at a loss, netted here, the other reading given
    t = [row("TBF", "BOT", 10, 13.0, "2026-05-01"), row("TBF", "BOT", 10, 20.0, "2026-06-01"),
         row("TBF", "SLD", 20, 16.0, "2026-07-01")]
    d = disp(run(t), "TBF")
    assert d["tax_treatment"] == "capital_loss" and "at a gain and at a loss" in d["fund_note"], d
    assert abs(d["oig_other_reading_gbp"] - (10 * 16 * 0.8 - 0.4 - (10 * 13 * 0.8 + 0.8))) < 0.01, d
    one = [row("TBF", "BOT", 10, 13.0, "2026-05-01"), row("TBF", "SLD", 10, 16.0, "2026-07-01")]
    assert "oig_other_reading_gbp" not in disp(run(one), "TBF")
    # GLD leaves the list on 2027-03-31: a holding kept past it is marked (reg 100)
    isin = uk_funds.lookup("GLD", "USD")["isin"]
    old = uk_funds.FUNDS[isin]["reporting"]
    uk_funds.FUNDS[isin]["reporting"] = [(old[0][0], "2027-03-31", old[0][2])]
    try:
        o = run([row("GLD", "BOT", 10, 300.0, "2026-06-01")], today=date(2027, 7, 1))["open_positions"][0]
        assert o["fund"]["hmrc"] == "non_reporting" and "reg 100" in o["fund_note"], o
        o2 = run([row("GLD", "BOT", 10, 300.0, "2027-05-03")], today=date(2027, 7, 1))["open_positions"][0]
        assert "reg 100" not in (o2.get("fund_note") or ""), o2
    finally:
        uk_funds.FUNDS[isin]["reporting"] = old
    # uk_fund_eri.json saved with a byte-order mark (Windows tools add one)
    import tempfile
    from pathlib import Path
    keep = uk_cgt.ERI_FILE
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "uk_fund_eri.json"
        p.write_bytes(b"\xef\xbb\xbf" + b'{"entries": [{"isin": "US92189F6768", "period_end": "2025-09-30", '
                      b'"per_unit": 0.0405, "ccy": "USD", "gbp_rate": 0.75, "source": "test"}]}')
        uk_cgt.ERI_FILE = p
        try:
            r4 = uk_cgt.compute([row("SMH", "BOT", 100, 300.0, "2025-06-02")], today=date(2026, 6, 1),
                                div_rows=[], eri=None)
        finally:
            uk_cgt.ERI_FILE = keep
    assert r4["eri"]["items"][0]["income_gbp"] == round(100 * 0.0405 * 0.75, 2) and not r4.get("warnings"), r4
    # a share's leftover from fractional fills (0.1 + 0.2 against 0.3) is matched as it always was;
    # a fund's is dropped
    fr = [row("MSFT", "BOT", 0.3, 400.0, "2026-05-01"),
          dict(row("MSFT", "SLD", 0.1, 400.0, "2026-05-01"), ts="2026-05-01 15:00"),
          dict(row("MSFT", "SLD", 0.2, 400.0, "2026-05-01"), ts="2026-05-01 15:01")]
    assert disp(run(fr), "MSFT")["rules"] == ["same_day", "unmatched"]      # unchanged share behaviour
    assert disp(run([dict(x, symbol="TBF") for x in fr]), "TBF")["rules"] == ["same_day"]
    print("t19 a sale read two ways shows both figures; a net loss is never an income gain; a holding "
          "kept past a fund's leaving the list is marked; a byte-order mark is read; a share's "
          "fractional leftover is matched as before OK")


def t20_fourth_review_fixes():
    """Lots bought before a listing are taken one by one (never netted silently); fractional
    quantities do not turn a sale into a mixed one; a nil result never prints '£-0.00'; the
    reg 100 note says the whole later gain is income without the election."""
    pre = [row("QQQ", "BOT", 10, 400.0, "2024-03-01"), row("QQQ", "BOT", 10, 700.0, "2024-06-03"),
           row("QQQ", "SLD", 20, 550.0, "2026-06-01")]
    d = disp(run(pre), "QQQ")
    lot1 = 10 * 550 * 0.8 - 0.4 - (10 * 400 * 0.8 + 0.8)
    assert d["tax_treatment"] == "offshore_income_gain" and abs(d["oig_gbp"] - lot1) < 0.02, d
    assert d["oig_conditional"] and d["oig_other_reading_gbp"] == 0.0 and d["gain_gbp"] < 0, d
    assert "each lot is taken on its own" in d["fund_note"] and "mixed holding" not in d["fund_note"]
    # fractional units, all bought before the listing: wholly an offshore income gain, not "mixed"
    fr = [row("QQQ", "BOT", 10.125, 400.0, "2024-06-03"), row("QQQ", "SLD", 10.125, 550.0, "2026-06-01")]
    d = disp(run(fr), "QQQ")
    assert d["tax_treatment"] == "offshore_income_gain" and abs(d["oig_gbp"] - d["gain_gbp"]) < 0.02, d
    assert "oig_other_reading_gbp" not in d and "mixed holding" not in d["fund_note"], d
    tb = [row("TBF", "BOT", 10.125, 600.0, "2026-05-01", com=0.0), row("TBF", "BOT", 10.125, 700.12, "2026-06-01", com=0.0),
          row("TBF", "SLD", 20.25, 700.0, "2026-07-01", com=0.0)]
    d = disp(run(tb), "TBF")
    assert abs(d["oig_other_reading_gbp"] - 10.125 * 100 * 0.8) < 0.05 and d["oig_other_reading_gbp"] >= d["oig_gbp"], d
    # a nil net result
    nil = [row("TBF", "BOT", 10, 10.0, "2026-05-01", com=0.0), row("TBF", "BOT", 10, 20.0, "2026-06-01", com=0.0),
           row("TBF", "SLD", 20, 15.0, "2026-07-01", com=0.0)]
    d = disp(run(nil), "TBF")
    assert "£-" not in d["fund_note"] and "a net result of nil" in d["fund_note"], d["fund_note"]
    assert "£-" not in uk_cgt._whole_reading(-0.0) and "nil" in uk_cgt._whole_reading(round(-0.001, 2))
    assert "whole gain on a later sale" in uk_cgt.NOTE_CEASED and "only the gain after it" in uk_cgt.NOTE_CEASED
    # fractional lots split by their unrounded quantities (the report shows them to 2 dp)
    r4 = [row("TBF", "BOT", 10.125, 600.0, "2026-05-01", com=0.0), row("TBF", "BOT", 0.415, 699.0, "2026-06-01", com=0.0),
          row("TBF", "SLD", 10.54, 700.0, "2026-07-01", com=0.0)]
    d = disp(run(r4), "TBF")
    assert "oig_other_reading_gbp" not in d and "at a gain and at a loss" not in (d.get("fund_note") or ""), d
    assert all("_q" not in sl for sl in d["slices"]), d["slices"]
    r3 = [row("QQQ", "BOT", 10, 400.0, "2024-06-03", com=0.0), row("QQQ", "BOT", 0.004, 400.0, "2024-07-01", com=0.0),
          row("QQQ", "SLD", 10.004, 550.0, "2026-06-01", com=0.0)]
    d = disp(run(r3), "QQQ")
    assert abs(d["oig_gbp"] - d["gain_gbp"]) < 0.011 and abs(d["cgt_gain_gbp"]) < 0.011, d
    tiny = [row("QQQ", "BOT", 0.004, 400.0, "2024-06-03", com=0.0), row("QQQ", "SLD", 0.004, 900.0, "2026-06-01", com=0.0)]
    d = disp(run(tiny), "QQQ")
    assert d["tax_treatment"] == "offshore_income_gain" and d["oig_gbp"] == d["gain_gbp"] > 0, d
    # fractional units sold in pieces: a floating-point hair left over is not an "unmatched" part
    for sym, want in (("TBF", "offshore_income_gain"), ("QQQ", "capital_gain")):
        h = [row(sym, "BOT", 0.3, 400.0, "2025-01-06", com=0.0), row(sym, "SLD", 0.1, 450.0, "2025-03-03", com=0.0),
             row(sym, "SLD", 0.2, 450.0, "2025-06-02", com=0.0)]
        rr = run(h)
        d = disp(rr, sym, "2025-06-02")
        assert d["tax_treatment"] == want and d["gain_gbp"] == 8.0 and d["rules"] != ["lifo", "unmatched"], d
        assert not [o for o in rr["open_positions"] if o["symbol"] == sym and o["qty"] > 1e-6], rr["open_positions"]
    # "the figure here" only beside a sale whose figure is that income gain
    isin = uk_funds.lookup("GLD", "USD")["isin"]
    old = uk_funds.FUNDS[isin]["reporting"]
    uk_funds.FUNDS[isin]["reporting"] = [(old[0][0], "2027-03-31", old[0][2])]
    try:
        g = [row("GLD", "BOT", 10, 300.0, "2026-06-01"), row("GLD", "SLD", 5, 350.0, "2027-06-01")]
        r = run(g, today=date(2027, 7, 1))
        assert "(the figure here)" in disp(r, "GLD")["fund_note"]
        assert "reg 100" in r["open_positions"][0]["fund_note"] and "(the figure here)" not in r["open_positions"][0]["fund_note"]
        lo = disp(run([g[0], row("GLD", "SLD", 5, 250.0, "2027-06-01")], today=date(2027, 7, 1)), "GLD")
        assert lo["tax_treatment"] == "capital_loss" and "(the figure here)" not in lo["fund_note"], lo
    finally:
        uk_funds.FUNDS[isin]["reporting"] = old
    print("t20 lots bought before a listing are taken one by one; fractional units stay one lot; a nil "
          "result reads as nil; the reg 100 note says what the election does and does not do OK")


if __name__ == "__main__":
    t1_non_reporting_last_in_first_out()
    t2_gain_is_income_loss_is_capital()
    t3_reporting_fund_is_cgt()
    t4_bought_before_the_fund_was_reporting()
    t5_unknown_etf_and_unvalued()
    t6_excess_reportable_income()
    t7_fund_payouts_interest_or_dividend()
    t8_table_covers_every_fund_the_bot_can_buy()
    t9_dates()
    t10_contract_id_check_and_same_day_merge()
    t11_a_closed_round_trip_does_not_decide_a_later_holding()
    t12_units_held_across_the_listing()
    t13_sold_before_a_period_end_and_bought_back_after()
    t14_missing_excess_income_marks_the_sale()
    t15_bad_entries_in_the_excess_income_file()
    t16_funds_the_ledger_cannot_name()
    t17_open_points_marked()
    t18_second_review_fixes()
    t19_third_review_fixes()
    t20_fourth_review_fixes()
    print("ALL UK FUND TAX TESTS PASS")
