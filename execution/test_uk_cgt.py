"""Golden tests for the UK share-matching engine (run: python test_uk_cgt.py)."""
from datetime import date
import uk_cgt


def row(execId, d, side, qty, price, rate=0.75, ccy="USD", src="api", com=1.0, sym="T"):
    return {"execId": execId, "date": d, "ts": d + " 10:00", "symbol": sym,
            "con_id": 1, "sec_type": "STK", "side": side, "qty": qty, "price": price,
            "ccy": ccy, "commission": com, "commission_ccy": ccy,
            "gbp_rate": rate, "gbp_rate_commission": rate, "source": src, "name": sym}


def run(rows, today=date(2026, 12, 1)):
    return uk_cgt.compute(rows, today=today)


def t1_same_day():
    r = run([row("a", "2026-07-01", "BOT", 100, 10.0),
             row("b", "2026-07-01", "SLD", 100, 12.0)])
    d = r["disposals"][0]
    assert d["rules"] == ["same_day"], d["rules"]
    # proceeds 100*12*.75=900; cost 100*10*.75+0.75=750.75; sell fee .75 -> gain 148.50
    assert abs(d["gain_gbp"] - 148.50) < 0.01, d["gain_gbp"]
    print("t1 same-day OK", d["gain_gbp"])


def t2_thirty_day():
    # sell from an old pool, re-buy 10 days later -> the RE-BUY matches the sale
    r = run([row("a", "2026-01-10", "BOT", 100, 10.0),
             row("b", "2026-07-01", "SLD", 100, 8.0),
             row("c", "2026-07-11", "BOT", 100, 7.0)])
    d = r["disposals"][0]
    assert d["rules"] == ["30_day"], d["rules"]
    # proceeds 600; cost = re-buy 100*7*.75 + fee .75 = 525.75; fee .75 -> gain 73.50
    assert abs(d["gain_gbp"] - 73.50) < 0.01, d["gain_gbp"]
    # the OLD lot must remain as the open pool
    assert r["open_positions"][0]["qty"] == 100
    print("t2 30-day re-match OK", d["gain_gbp"])


def t3_s104_average():
    r = run([row("a", "2026-01-10", "BOT", 100, 10.0),   # cost 750 + .75
             row("b", "2026-02-10", "BOT", 100, 20.0),   # cost 1500 + .75
             row("c", "2026-07-01", "SLD", 100, 18.0)])
    d = r["disposals"][0]
    assert d["rules"] == ["s104_pool"], d["rules"]
    # pool 200 sh cost 2251.50 -> avg 11.2575; sell 100: proceeds 1350 - fee .75 - 1125.75 = 223.50
    assert abs(d["gain_gbp"] - 223.50) < 0.01, d["gain_gbp"]
    assert abs(r["open_positions"][0]["cost_gbp"] - 1125.75) < 0.01
    print("t3 s104 average OK", d["gain_gbp"])


def t4_estimate_excluded():
    r = run([row("a", "2026-01-10", "BOT", 50, 10.0, src="estimate"),
             row("b", "2026-07-01", "SLD", 50, 12.0)])
    d = r["disposals"][0]
    assert d["basis_quality"] == "ESTIMATED"
    y = r["years"][d["tax_year"]]
    assert y["excluded_estimated"] == 1 and y["proceeds_gbp"] == 0.0
    print("t4 estimate exclusion OK")


def t5_reentry_and_provisional():
    r = run([row("a", "2026-07-01", "BOT", 10, 100.0),
             row("b", "2026-07-20", "SLD", 10, 110.0),
             row("c", "2026-09-01", "BOT", 10, 90.0)],
            today=date(2026, 7, 25))                       # 5 days after sale
    d = r["disposals"][0]
    assert d["provisional_until"] is not None
    assert d["rules"] == ["s104_pool"]
    print("t5 re-entry + provisional OK")


def t6_partial_multi_rule():
    r = run([row("a", "2026-01-10", "BOT", 60, 10.0),
             row("b", "2026-07-01", "SLD", 100, 12.0),
             row("c", "2026-07-01", "BOT", 30, 11.0),      # same-day 30
             row("d", "2026-07-15", "BOT", 10, 11.5)])     # 30-day 10, pool 60
    d = r["disposals"][0]
    assert set(d["rules"]) == {"same_day", "30_day", "s104_pool"}, d["rules"]
    assert sum(s["qty"] for s in d["slices"]) == 100
    print("t6 multi-rule split OK", d["rules"])


def t7_same_day_disposals_merge():
    # IB split one 8-share sell into 7 + 1. TCGA s105(1)(a) makes that ONE
    # disposal, and it must cost out exactly like the unsplit sale.
    base = [row("a", "2026-01-10", "BOT", 8, 200.0)]
    split = run(base + [row("b", "2026-07-01", "SLD", 7, 250.0, com=0.04),
                        row("c", "2026-07-01", "SLD", 1, 250.0, com=1.01)])
    whole = run(base + [row("b", "2026-07-01", "SLD", 8, 250.0, com=1.05)])
    assert len(split["disposals"]) == 1, len(split["disposals"])
    s, w = split["disposals"][0], whole["disposals"][0]
    assert s["qty"] == 8 and s["fills"] == 2, (s["qty"], s["fills"])
    for f in ("proceeds_gbp", "cost_gbp", "gain_gbp"):
        assert abs(s[f] - w[f]) < 0.02, (f, s[f], w[f])
    assert split["years"][s["tax_year"]]["disposals"] == 1
    # a different day must NOT merge
    two = run(base + [row("b", "2026-07-01", "SLD", 4, 250.0),
                      row("c", "2026-07-02", "SLD", 4, 250.0)])
    assert len(two["disposals"]) == 2
    print("t7 same-day merge OK", s["gain_gbp"], "=", w["gain_gbp"])


def t8_all_disposal_totals():
    # SA108's triggers count EVERY disposal. The captured-only totals keep
    # their old meaning; all_* must include the seed-basis disposal.
    r = run([row("a", "2026-01-10", "BOT", 50, 10.0, src="estimate"),
             row("b", "2026-07-01", "SLD", 50, 12.0),              # real sale, seeded cost
             row("c", "2026-02-10", "BOT", 10, 100.0, sym="U"),
             row("d", "2026-07-02", "SLD", 10, 90.0, sym="U")])     # captured loss
    y = r["years"]["2026/27"]
    assert y["disposals"] == 2
    assert y["proceeds_gbp"] == 675.0, y["proceeds_gbp"]          # U only
    assert y["all_proceeds_gbp"] == 1125.0, y["all_proceeds_gbp"]  # + T 450
    assert y["proceeds_estimated"] == 0                           # T's SALE is real
    assert y["in_gains"] == 2 and y["est_in_gains"] == 1, y      # T est. cost, U exact
    # U: 675 - .75 - 750.75 = -76.50 ; T: 450 - .75 - 375.75 = +73.50
    assert abs(y["net_gain_gbp"] - (-76.50)) < 0.01, y["net_gain_gbp"]
    assert abs(y["all_net_gain_gbp"] - (-3.00)) < 0.01, y["all_net_gain_gbp"]
    # a seeded SELL row marks its proceeds as estimated
    r2 = run([row("a", "2026-01-10", "BOT", 5, 10.0, src="estimate"),
              row("b", "2026-07-01", "SLD", 5, 12.0, src="estimate")])
    assert r2["disposals"][0]["proceeds_estimated"] is True
    assert r2["years"]["2026/27"]["proceeds_estimated"] == 1
    print("t8 all-disposal totals OK", y["all_proceeds_gbp"], y["all_net_gain_gbp"])


def t9_same_day_beats_earlier_30_day():
    # s106A(9): a later disposal's SAME-DAY acquisition is not available to an
    # earlier disposal's 30-day rule. Board repro; the old single pass had it
    # the wrong way round.
    r = run([row("a", "2026-05-01", "BOT", 10, 100.0),
             row("b", "2026-07-01", "SLD", 10, 120.0),
             row("c", "2026-07-05", "BOT", 10, 110.0),
             row("d", "2026-07-05", "SLD", 10, 115.0)])
    by = {d["date"]: d for d in r["disposals"]}
    assert by["2026-07-01"]["rules"] == ["s104_pool"], by["2026-07-01"]["rules"]
    assert by["2026-07-05"]["rules"] == ["same_day"], by["2026-07-05"]["rules"]
    # 07-01: 900 - .75 - (750 + .75) = 148.50 ; 07-05: 862.50 - .75 - 825.75 = 36.00
    assert abs(by["2026-07-01"]["gain_gbp"] - 148.50) < 0.01, by["2026-07-01"]["gain_gbp"]
    assert abs(by["2026-07-05"]["gain_gbp"] - 36.00) < 0.01, by["2026-07-05"]["gain_gbp"]
    # across 5 April the gain must land in the right YEAR, not just the right total
    x = run([row("a", "2027-02-01", "BOT", 10, 100.0),
             row("b", "2027-04-03", "SLD", 10, 120.0),
             row("c", "2027-04-07", "BOT", 10, 110.0),
             row("d", "2027-04-07", "SLD", 10, 115.0)], today=date(2027, 12, 1))
    assert abs(x["years"]["2026/27"]["all_net_gain_gbp"] - 148.50) < 0.01, x["years"]["2026/27"]
    assert abs(x["years"]["2027/28"]["all_net_gain_gbp"] - 36.00) < 0.01, x["years"]["2027/28"]
    print("t9 same-day before earlier 30-day OK")


def t10_unvalued_proceeds():
    # a sale with no GBP rate has UNKNOWN proceeds - flagged, never counted as
    # an estimate, never silently folded into the totals
    r = run([row("a", "2026-01-10", "BOT", 5, 10.0),
             row("b", "2026-07-01", "SLD", 5, 12.0, rate=None),
             row("c", "2026-02-10", "BOT", 5, 10.0, sym="U"),
             row("d", "2026-07-02", "SLD", 5, 12.0, sym="U")])
    by = {d["symbol"]: d for d in r["disposals"]}
    assert by["T"]["proceeds_unvalued"] is True and by["T"]["proceeds_estimated"] is False
    assert by["U"]["proceeds_unvalued"] is False
    y = r["years"]["2026/27"]
    assert y["proceeds_unvalued"] == 1 and y["proceeds_estimated"] == 0, y
    assert y["all_proceeds_gbp"] == 45.0, y["all_proceeds_gbp"]      # U only: 5*12*.75
    # the unvalued sale is in no gains figure, and is NOT an estimated-cost one
    assert y["in_gains"] == 1 and y["est_in_gains"] == 0, y
    print("t10 unvalued proceeds flagged OK")


def t11_unknown_cost_not_a_gain():
    # A purchase with no GBP rate costs £0, so the whole sale read as gain -
    # and all_gains feeds the SA108 £3,000 test. Its PROCEEDS are known and
    # still count towards £50,000; its gain must not count anywhere.
    r = run([row("a", "2026-01-10", "BOT", 5, 10.0, rate=None),
             row("b", "2026-07-01", "SLD", 5, 12.0)])
    d = r["disposals"][0]
    assert d["cost_unknown"] is True, d
    assert d["gain_gbp"] is None, d["gain_gbp"]          # unknown, not proceeds-as-gain
    y = r["years"]["2026/27"]
    assert y["cost_unknown"] == 1 and y["in_gains"] == 0, y
    assert y["all_gains_gbp"] == 0.0 and y["all_losses_gbp"] == 0.0, y
    assert y["all_proceeds_gbp"] == 45.0, y["all_proceeds_gbp"]
    # selling more than the ledger holds is the other unknown-cost route
    u = run([row("a", "2026-07-01", "SLD", 5, 12.0)])
    assert u["disposals"][0]["cost_unknown"] is True
    assert u["years"]["2026/27"]["all_gains_gbp"] == 0.0
    print("t11 unknown cost kept out of gains OK")


def t12_merged_unvalued_has_no_rate():
    # 7 valued + 1 unvalued fill on one day: one unvalued disposal with NO rate,
    # whichever order the fills arrived in
    base = [row("a", "2026-01-10", "BOT", 8, 200.0)]
    for rates in ((0.75, None), (None, 0.75)):
        r = run(base + [dict(row("b", "2026-07-01", "SLD", 7, 250.0, rate=rates[0]), ts="2026-07-01 10:00"),
                        dict(row("c", "2026-07-01", "SLD", 1, 250.0, rate=rates[1]), ts="2026-07-01 10:01")])
        d = r["disposals"][0]
        assert d["fills"] == 2 and d["proceeds_unvalued"] is True, d
        assert d["gbp_rate"] is None, (rates, d["gbp_rate"])
    print("t12 merged unvalued carries no rate OK")


def t13_missing_commission_rate_falls_back():
    # Guard, not a fix: a lot whose COMMISSION rate is missing must fall back to
    # its trade rate (_fee_gbp) and keep an exact, captured cost - never £0.
    a = row("a", "2026-01-10", "BOT", 10, 100.0)
    a["gbp_rate_commission"] = None
    b = row("b", "2026-02-10", "BOT", 10, 100.0)
    r = run([a, b, row("c", "2026-07-01", "SLD", 20, 110.0)])
    d = r["disposals"][0]
    # cost = 20*100*.75 + two fees at .75 = 1501.50
    assert abs(d["cost_gbp"] - 1501.50) < 0.01, d["cost_gbp"]
    assert d["cost_unknown"] is False and d["basis_quality"] == "captured", d
    print("t13 missing commission rate falls back OK", d["cost_gbp"])


def t14_pool_resets_after_full_exit():
    # A rate-less lot taints the pool only while its shares are IN it. Sold out
    # and re-bought, the new pool is clean and the later gain counts.
    r = run([row("a", "2026-01-10", "BOT", 5, 10.0, rate=None),
             row("b", "2026-03-01", "SLD", 5, 12.0),
             row("c", "2026-06-01", "BOT", 10, 100.0),
             row("d", "2026-09-01", "SLD", 10, 150.0)])
    by = {d["date"]: d for d in r["disposals"]}
    assert by["2026-03-01"]["cost_unknown"] is True
    late = by["2026-09-01"]
    assert late["cost_unknown"] is False and late["basis_quality"] == "captured", late
    # 1125 - .75 - (750 + .75) = 373.50
    assert abs(late["gain_gbp"] - 373.50) < 0.01, late["gain_gbp"]
    y = r["years"]["2026/27"]
    assert y["in_gains"] == 1 and abs(y["all_gains_gbp"] - 373.50) < 0.01, y
    # likewise a SEEDED lot is estimated only while it is in the pool
    sd = run([row("a", "2026-01-10", "BOT", 5, 10.0, src="estimate"),
              row("b", "2026-03-01", "SLD", 5, 12.0),
              row("c", "2026-06-01", "BOT", 10, 100.0),
              row("d", "2026-09-01", "SLD", 10, 150.0)])
    assert {d["date"]: d for d in sd["disposals"]}["2026-09-01"]["basis_quality"] == "captured"
    print("t14 pool resets after a full exit OK")


def t15_unvalued_and_unknown_cost():
    # No GBP rate on the day at all: a same-day round trip is BOTH unvalued and
    # unknown-cost. It is counted as unvalued only - the unknown-cost note says
    # "the proceeds still count", and here they cannot.
    r = run([row("a", "2026-07-01", "BOT", 5, 10.0, rate=None),
             row("b", "2026-07-01", "SLD", 5, 12.0, rate=None),
             row("c", "2026-01-10", "BOT", 5, 10.0, sym="U"),
             row("d", "2026-07-02", "SLD", 5, 12.0, sym="U")])
    both = {d["symbol"]: d for d in r["disposals"]}["T"]
    assert both["proceeds_unvalued"] and both["cost_unknown"], both
    y = r["years"]["2026/27"]
    assert y["proceeds_unvalued"] == 1 and y["cost_unknown"] == 0, y
    assert y["in_gains"] == 1 and y["all_proceeds_gbp"] == 45.0, y
    print("t15 unvalued + unknown cost counted once OK")


def sec_row(execId, d, side, qty, price, sym, ccy, cid, rate, src="api"):
    r = row(execId, d, side, qty, price, rate=rate, ccy=ccy, src=src, sym=sym)
    r["con_id"] = cid
    return r


def t16_one_ib_symbol_two_securities():
    # 1928 is Sands China on SEHK (HKD) AND Sekisui House on TSE (JPY), both in
    # the universe. Matched by IB symbol alone, the 1928.T purchase on the day of
    # the 1928.HK sale was taken as its same-day match and the TSE sale fell to
    # the pool. Per security: each sale matches its own purchases only.
    hk, jp = 70001928, 80001928
    rows = [sec_row("h1", "2026-03-02", "BOT", 400, 20.0, "1928", "HKD", hk, 0.10),
            sec_row("h2", "2026-08-03", "SLD", 400, 22.0, "1928", "HKD", hk, 0.10),
            sec_row("j1", "2026-08-03", "BOT", 100, 3000.0, "1928", "JPY", jp, 0.005),
            sec_row("j2", "2026-08-20", "SLD", 100, 3200.0, "1928", "JPY", jp, 0.005)]
    r = run(rows)
    ds = {(d["ccy"], d["date"]): d for d in r["disposals"]}
    assert len(r["disposals"]) == 2, r["disposals"]
    h = ds[("HKD", "2026-08-03")]
    assert h["rules"] == ["s104_pool"] and h["qty"] == 400, h          # its own March lot
    # proceeds 400*22*.1 = 880, cost 400*20*.1 + 0.1 = 800.10, sell fee 0.10
    assert abs(h["gain_gbp"] - 79.80) < 0.01, h["gain_gbp"]
    j = ds[("JPY", "2026-08-20")]
    assert j["rules"] == ["s104_pool"] and abs(j["gain_gbp"] - (1600 - 1500.005 - 0.005)) < 0.01, j
    assert h["security"] == "1928 HKD" and j["security"] == "1928 JPY", (h, j)
    assert "_sec" not in h and r["open_positions"] == [], r["open_positions"]
    # By symbol alone (the old key) the HK sale would have taken the TSE buy as
    # its same-day match - a different company's shares.
    one = [dict(x, ccy="HKD", con_id=hk) for x in rows]
    bad = {d["date"]: d for d in run(one)["disposals"]}
    assert "same_day" in bad["2026-08-03"]["rules"], "control: the clash must bite"
    # Same symbol and currency, two listings (SAN: Santander BM, Sanofi SBF):
    # the contract id keeps them apart; a seed row with con_id 0 joins the one
    # contract its symbol has in that currency.
    rows = [sec_row("s1", "2026-01-05", "BOT", 10, 5.0, "SAN", "EUR", 111, 0.85),
            sec_row("s2", "2026-02-05", "BOT", 2, 90.0, "SAN", "EUR", 222, 0.85),
            sec_row("s3", "2026-02-05", "SLD", 10, 6.0, "SAN", "EUR", 111, 0.85)]
    rep = run(rows)
    d = rep["disposals"][0]
    assert d["rules"] == ["s104_pool"] and d["qty"] == 10, d     # not Sanofi's same-day buy
    assert d["security"] == "SAN EUR conid 111", d
    assert any("SAN EUR: 2 IB contract ids (111, 222) - held at the same time" in w
               for w in rep["warnings"]), rep.get("warnings")
    rows = [sec_row("u1", "2026-01-05", "BOT", 5, 100.0, "URI", "USD", 0, 0.75, src="estimate"),
            sec_row("u2", "2026-02-05", "SLD", 5, 110.0, "URI", "USD", 3629755, 0.75)]
    rows[0]["ccy"] = ""                    # a venue with no currency mapping
    keys = uk_cgt.security_keys(rows)
    assert keys[id(rows[0])] == keys[id(rows[1])], keys
    rep = run(rows)
    d = rep["disposals"][0]
    assert d["rules"] == ["s104_pool"] and "security" not in d and "warnings" not in rep, rep
    print("t16 one IB symbol, two securities (1928 HKD/JPY, SAN EUR x2) matched apart; "
          "seed rows join their one security OK")


def j_row(e, d, side, q, px, ccy, cid, rate, flags=(), src="api"):
    """A 7832.T fill as fills_capture writes one."""
    r = sec_row(e, d, side, q, px, "7832", ccy, cid, rate, src=src)
    r["commission"], r["flags"] = 80.0, list(flags)
    r["commission_ccy"] = ccy if rate else ""
    return r


def _old_compute(rows, today):
    """The symbol-only matching of the pre-V19 uk_cgt (commit d5a8e301), or None
    without git - the reference these cases must reproduce."""
    import subprocess
    import types
    import os
    try:
        src = subprocess.run(["git", "-C", os.path.dirname(os.path.abspath(__file__)), "show",
                              "d5a8e301:execution/uk_cgt.py"], capture_output=True, timeout=60)
    except Exception:
        return None
    if src.returncode != 0:
        return None
    m = types.ModuleType("uk_cgt_old")
    m.__file__ = uk_cgt.__file__
    exec(compile(src.stdout.decode("utf-8"), "uk_cgt_old.py", "exec"), m.__dict__)
    return m.compute([dict(x) for x in rows], today=today, div_rows=[])


def _same_as_old(rows, today):
    import json
    new = run([dict(x) for x in rows], today=today)
    old = _old_compute(rows, today)
    new.pop("generated")
    warn = new.pop("warnings", None)
    if old is not None:
        old.pop("generated")
        new.pop("dividends"), old.pop("dividends")
        assert json.dumps(new, sort_keys=True) == json.dumps(old, sort_keys=True), (new, old)
    return new, warn


def t18_one_holding_is_never_split():
    # Review R4/M3: split a symbol only where the ledger PROVES two securities.
    # Each case below is one holding and must match exactly as the old
    # symbol-only code did.
    today = date(2027, 6, 1)
    # (a) IB changes the holding's contract id between the buy and the sale:
    # one holding - the sale is matched to the pool, no unmatched sale and no
    # phantom open lot - and the two ids are put in the warnings
    a = [j_row("1", "2027-01-05", "BOT", 100, 7000, "JPY", 555, 0.0052),
         j_row("2", "2027-03-10", "SLD", 100, 7300, "JPY", 556, 0.0053)]
    rep, warn = _same_as_old(a, today)
    d = rep["disposals"][0]
    assert d["rules"] == ["s104_pool"] and not d["cost_unknown"] and rep["open_positions"] == []
    assert abs(d["gain_gbp"] - (100 * 7300 * 0.0053 - 80 * 0.0053
                                - (100 * 7000 * 0.0052 + 80 * 0.0052))) < 0.01, d
    assert "security" not in d, d
    assert warn and "7832 JPY: 2 IB contract ids (555, 556) - never held at the same time" \
        in warn[0], warn
    # (b) a re-buy inside 30 days whose currency fills_capture GUESSED (USD,
    # no rate): no evidence of a second security - it stays the 30-day match
    # (cost unknown), not a confident pool gain beside a phantom "7832 USD" lot
    b = [j_row("1", "2027-01-05", "BOT", 100, 7000, "JPY", 555, 0.0052),
         j_row("2", "2027-01-10", "SLD", 100, 7300, "JPY", 555, 0.0053),
         j_row("3", "2027-01-20", "BOT", 100, 7100, "USD", 555, None,
               flags=("rate_missing", "ccy_guessed"))]
    rep, warn = _same_as_old(b, today)
    d = rep["disposals"][0]
    assert d["rules"] == ["30_day"] and d["cost_unknown"] and d["gain_gbp"] is None, d
    # one 7832 lot left (the January buy; the re-buy went to the 30-day match),
    # not a phantom "7832 USD" holding beside it
    assert [(o["symbol"], o["qty"], o.get("security")) for o in rep["open_positions"]] == \
        [("7832", 100.0, None)] and warn is None, (rep["open_positions"], warn)
    # (c) a seed row (con_id 0) when the symbol shows two contract ids in its
    # currency, never held together: one holding, the seed joins, the sale of
    # 200 is matched in full
    c = [j_row("s", "2026-01-05", "BOT", 100, 7000, "JPY", 0, 0.0052, src="estimate"),
         j_row("1", "2027-01-05", "BOT", 100, 7000, "JPY", 555, 0.0052),
         j_row("2", "2027-03-10", "SLD", 200, 7300, "JPY", 556, 0.0053)]
    rep, warn = _same_as_old(c, today)
    d = rep["disposals"][0]
    assert d["rules"] == ["s104_pool"] and "unmatched" not in d["rules"], d
    assert d["qty"] == 200 and rep["open_positions"] == [], (d, rep["open_positions"])
    assert warn and "(555, 556)" in warn[0], warn
    # ...while a real second currency still splits (t16), and a guessed
    # currency on a symbol that DOES trade in two joins by its contract id
    g = [sec_row("h1", "2026-03-02", "BOT", 400, 20.0, "1928", "HKD", 7001, 0.10),
         sec_row("j1", "2026-03-02", "BOT", 100, 3000.0, "1928", "JPY", 8001, 0.005),
         sec_row("h2", "2026-08-03", "SLD", 400, 22.0, "1928", "USD", 7001, None)]
    g[2]["flags"] = ["rate_missing", "ccy_guessed"]
    keys = uk_cgt.security_keys(g)
    assert keys[id(g[2])] == keys[id(g[0])] != keys[id(g[1])], keys
    print("t18 one holding is never split: a contract id change, a guessed currency, "
          "seed rows beside two ids - all matched as before, ids warned OK")


def t17_the_real_ledger_is_unchanged():
    # Every figure the old symbol-only key gave on the real ledger: the key
    # sees one security per symbol there, so the report is the same object.
    import json
    import os
    rows = uk_cgt._load_ledger()
    if not rows:
        print("t17 no ledger here - skipped")
        return
    stocks = [x for x in rows if x.get("sec_type") != "CASH"]
    keys = uk_cgt.security_keys(stocks)
    per_sym = {}
    for x in stocks:
        per_sym.setdefault(x.get("symbol"), set()).add(keys[id(x)])
    assert all(len(v) == 1 for v in per_sym.values()), {k: v for k, v in per_sym.items()
                                                       if len(v) > 1}
    rep = run(rows, today=date(2026, 12, 15))
    assert "security" not in json.dumps(rep), "a label on a ledger with no clash"
    assert "warnings" not in rep, rep.get("warnings")
    print("t17 real ledger: %d symbols, one security each - no figure can move OK"
          % len(per_sym))


if __name__ == "__main__":
    t1_same_day(); t2_thirty_day(); t3_s104_average()
    t4_estimate_excluded(); t5_reentry_and_provisional(); t6_partial_multi_rule()
    t7_same_day_disposals_merge(); t8_all_disposal_totals()
    t9_same_day_beats_earlier_30_day(); t10_unvalued_proceeds()
    t11_unknown_cost_not_a_gain(); t12_merged_unvalued_has_no_rate()
    t13_missing_commission_rate_falls_back()
    t14_pool_resets_after_full_exit(); t15_unvalued_and_unknown_cost()
    t16_one_ib_symbol_two_securities(); t17_the_real_ledger_is_unchanged()
    t18_one_holding_is_never_split()
    print("ALL GOLDEN TESTS PASS")
