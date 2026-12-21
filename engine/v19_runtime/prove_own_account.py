"""Proof: the bot's own-account rules (execution/v19_own.py) trade exactly as V19's engine does.

For many past start dates the engine's account is emptied to cash at that bar and runs on (its
own code, with one hook to empty the account and one to read it). Beside it the bot's module
lives through the same nights as it would on the VM: each evening it gets only that evening's
facts (own_facts.FactsSource.at, through JSON), its stored state goes through JSON too, it
plans, and a pretend broker fills the orders at the engine's real opening prices and rates.
Every night the two accounts must hold the same shares, the same funds and the same cash.

    V19_CACHE_DIR=<cache> python prove_own_account.py [--every 63] [--nights 250] [--cash 200000]
                                                      [--part 0/1] [--close-only]

  --close-only  the bot's real situation: it plans on the last close and does not know the open.
                Differences are then expected; they are counted and the returns compared.

Needs the price cache (README), so it is run by hand, not by run_all_tests.py; the rules are
tested without prices in execution/test_v19_own.py."""
from __future__ import annotations

import argparse
import inspect
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent.parent / "execution"))
sys.dont_write_bytecode = True

import numpy as np  # noqa: E402

import own_facts as OF  # noqa: E402
import v19_live_engine as V19  # noqa: E402
import v19_own as OWN  # noqa: E402
import v19_run as R  # noqa: E402


def hooked_engine():
    """run_v19_live_engine with two hooks: empty the account at a bar, and read it each bar."""
    src = inspect.getsource(V19.run_v19_live_engine)

    def sub(a, b):
        nonlocal src
        if src.count(a) != 1:
            raise RuntimeError(f"the engine has changed ({src.count(a)} x {a[:60]!r})")
        src = src.replace(a, b)

    sub("    charge_fx: bool = True,\n",
        "    charge_fx: bool = True, reset=None, stop_i=10**9, rec=None,\n")
    sub('    for i in range(T):\n        for c in ("HKD", "USD", "JPY"):\n            if i in settle_q[c]:', """
    for i in range(T):
        if i > stop_i:
            eq[i:] = eq[i - 1]
            break
        if reset and i == reset["i"]:
            eq[:i] *= reset["hkd"] / eq[i - 1]
            stk_pos.clear(); ms_pos.clear(); pend_buy.clear()
            for _c in settle_q: settle_q[_c].clear()
            settled_ccy.update(HKD=reset["hkd"], USD=0.0, JPY=0.0)
            for _, j, a_s, sz_m, lab in reset["cands"][:slots]: pend_buy[j] = (a_s, sz_m, lab)
        for c in ("HKD", "USD", "JPY"):
            if i in settle_q[c]:""")
    sub("        # STEP 6: End-of-Day Close[i] Mark", """        if rec is not None:
            rec[i] = ({tickers[j]: p["sh"] for j, p in stk_pos.items()}, dict(ms_pos), dict(settled_ccy),
                      {c: dict(q) for c, q in settle_q.items()}, cur_vt_w, target_stk_cap,
                      {tickers[j]: p["stop"] for j, p in stk_pos.items()})
        # STEP 6: End-of-Day Close[i] Mark""")
    ns = dict(V19.__dict__)
    exec(compile(src, "v19_live_engine(hooked)", "exec"), ns)
    return ns["run_v19_live_engine"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=int, default=63)
    ap.add_argument("--first", type=int, default=300)
    ap.add_argument("--nights", type=int, default=250)
    ap.add_argument("--cash", type=float, default=200_000.0)
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--close-only", action="store_true")
    ap.add_argument("--etf-dir", default=None)
    a = ap.parse_args()
    part, parts = (int(x) for x in a.part.split("/"))

    R.point_engine_at(a.etf_dir or R.FROZEN_ETF_DIR)
    CAL, P, DATA, CI = R.load_market(None)
    full = R.run_canonical_full(CAL, P, DATA, CI)
    pan, real, IND, reg, mt = full["pan"], full["real_etfs"], full["IND"], full["v16_reg"], full["ctry_mt"]
    T = len(CAL)
    eng = hooked_engine()
    run = lambda **k: eng(pan, DATA, real, CAL, IND, reg, mt, start_hkd=V19.START_CAPITAL_HKD_V19,
                          max_single_etf_wt=R.MAX_SINGLE_ETF_WT, **k)
    F = OF.FactsSource(pan, DATA, real, CAL, IND, reg, mt)
    base = full["r"]["eq"].to_numpy(float)
    col = {t: j for j, t in enumerate(F.tickers)}
    O, V = pan["Open"], pan["VALID"]
    etf_o = {}
    for k in V19.ALL_ETFS_V19:
        df = real[k] if k in ("PDBC", "TBF", "USDU", "BIL") else DATA[k]
        etf_o[k] = df["Open"].reindex(CAL).ffill().to_numpy(float)

    starts = list(range(a.first, T - 30, a.every))[part::parts]
    bad, nights, orders, gaps, t0 = 0, 0, {}, [], time.time()
    for s in starts:
        rec, n = {}, min(a.nights, T - s)
        eq = run(reset={"i": s, "hkd": a.cash, "cands": [(sc, j, F.ATR[s - 1, j], sz, lab) for sc, j, sz, lab in F.cands(s - 1)]}, stop_i=s + n - 1,
                 rec=rec)["eq"].to_numpy(float)
        state, held, fills = None, {}, []
        settled, queue = {"HKD": a.cash, "USD": 0.0, "JPY": 0.0}, {}
        first_bad, vals, before = None, [], set()
        for i in range(s, s + n):
            for c, amt in queue.pop(i, []):
                settled[c] += amt
            names = {col[x] for x in set(held) | before if x in col}
            before = set(held)
            facts = F.at(i, sorted(names))
            if state is None:
                facts["seed"] = F.seed(base, i)
            else:
                facts["seed"] = {"vt_w": 1.0, "was_defensive": False, "returns": [0.0] * 20}
            facts = json.loads(json.dumps(facts))
            why = OWN.facts_problem(facts)
            if why:
                raise RuntimeError(f"bar {i}: {why}")
            own = OWN.new_state(facts) if state is None else json.loads(state)
            notes, frozen = OWN.catch_up(own, facts, {k: dict(v) for k, v in held.items()}, fills)
            if notes or frozen:
                raise RuntimeError(f"bar {i}: {notes} {frozen}")
            uns = {}
            for q in queue.values():
                for c, amt in q:
                    uns[c] = uns.get(c, 0.0) + amt
            shut = {x for x in list(held) + [c["tk"] for c in facts["cands"]] if x in col and not V[i, col[x]]}
            now = {"USD": F.usd[i], "JPY": F.jpy[i]}
            opens = {(t, "fund"): etf_o[t][i] for t in etf_o}
            opens.update({(x, "stock"): O[i, col[x]] for x in list(held) + [c["tk"] for c in facts["cands"]]
                          if x in col})
            kw = {} if a.close_only else {"opens": opens, "fx_open": now, "shut": shut}
            p = OWN.plan(own, facts, settled, uns, **kw)
            cash_all = {c: settled.get(c, 0.0) + uns.get(c, 0.0) for c in settled}
            res = [{"symbol": o["symbol"], "action": o["action"], "qty": o["qty"], "status": "Filled"}
                   for o in p["orders"]]
            if a.close_only:
                # fill the planned orders at the real open; a buy the cash cannot cover is cut
                box = OWN.Cash(settled, uns, {"HKD": 1.0, **now})
                steps = []
                for o in p["orders"]:
                    x, sg = o["symbol"], 1 if o["action"] == "BUY" else -1
                    if o["book"] == "stock" and not V[i, col[x]]:
                        res = [r for r in res if r["symbol"] != x]
                        continue
                    px, mk, q = opens[(x, o["book"])], {"USD": "US", "JPY": "JP", "HKD": "HK"}[o["ccy"]], o["qty"]
                    while q > 0:
                        g = q * px * box.fx[o["ccy"]]
                        fee = OWN.trade_cost(mk, g, q, x in OWN.HK_CRYPTO)
                        if sg < 0 or g + fee <= box.power(mk):
                            break
                        q -= o["lot"]
                    if q <= 0:
                        res = [r for r in res if r["symbol"] != x]
                        continue
                    next(r for r in res if r["symbol"] == x)["qty"] = q
                    if sg > 0:
                        box.spend(g + fee, mk)
                    else:
                        box.credit(g - fee, mk)
                    box.costs += fee
                    steps.append((x, o["book"], sg * q, px, fee))
                after = {"settled": box.settled, "sales": box.sales, "costs": box.costs}
            else:
                steps, after = p["steps"], p["after"]
            nav = p["trading_nav_hkd"]
            nav = sum(v * {"HKD": 1.0, "USD": facts["fx"]["USD"][-1], "JPY": facts["fx"]["JPY"][-1]}[c]
                      for c, v in cash_all.items()) + sum(
                x["sh"] * x["last_px"] * {"USD": facts["fx"]["USD"][-1], "JPY": facts["fx"]["JPY"][-1],
                                          "HKD": 1.0}[OWN.CCY[x.get("mk", "US")]]
                for x in list(own["stk"].values()) + list(own["funds"].values()))
            state = json.dumps(OWN.note_sent(p, facts, res, "t", nav, cash_all))
            vals.append(nav)
            settled = dict(after["settled"])
            for c, amt, lag in after["sales"]:
                queue.setdefault(i + lag, []).append((c, amt))
            extra = after["costs"] - sum(x[4] for x in steps)
            fills = []
            for x, book, q, px, fee in steps:
                ccy = "USD" if book == "fund" else OWN.CCY[F.mkts[col[x]]]
                fills.append({"sym": x, "side": "BUY" if q > 0 else "SELL", "qty": abs(q), "px": px, "book": book,
                              "ccy": ccy, "fee_hkd": fee + extra, "date": str(CAL[i].date())})
                extra = 0.0
                h = held.setdefault(x, {"qty": 0, "mk": "US" if book == "fund" else F.mkts[col[x]]})
                h["qty"] += q
                h["ib_qty"] = h["qty"]
                h["avg"] = px
                if h["qty"] <= 0:
                    del held[x]
            for o in p["orders"]:
                orders[o["kind"]] = orders.get(o["kind"], 0) + 1
            # ---- compare with the engine after its own open
            e_stk, e_etf, e_cash, e_q, e_vt, e_cap, _ = rec[i]
            want = {}
            for d in (e_stk, e_etf):
                for k, v in d.items():
                    want[k] = want.get(k, 0) + v
            have = {k: v["qty"] for k, v in held.items()}
            diff = {k: (have.get(k, 0), want.get(k, 0)) for k in set(have) | set(want) if have.get(k, 0) != want.get(k, 0)}
            cash_gap = max(abs(settled[c] - e_cash[c]) * {"HKD": 1.0, **now}[c] for c in settled)
            nights += 1
            if (diff or cash_gap > 0.5) and first_bad is None:
                first_bad = (i, str(CAL[i].date()), diff, round(cash_gap, 2),
                             round(e_cap, 4), p["market"]["stock_limit_pct"])
                if not a.close_only:
                    break
        gaps.append((str(CAL[s].date()), 100 * (vals[-1] / a.cash - 1), 100 * (eq[s + len(vals) - 2] / a.cash - 1)))
        if first_bad:
            bad += 1
        print(f"{CAL[s].date()} {len(vals):>4} nights  bot {gaps[-1][1]:+7.2f}%  engine {gaps[-1][2]:+7.2f}%  "
              + ("IDENTICAL" if not first_bad else f"first difference {first_bad}")
              + f"  [{time.time() - t0:.0f}s]", flush=True)
    g = np.array([[x[1], x[2]] for x in gaps])
    print(f"\n{len(starts)} starts, {nights} nights, {bad} start(s) with a difference; orders {orders}; "
          f"average return bot {g[:, 0].mean():+.2f}% engine {g[:, 1].mean():+.2f}%")
    return 1 if bad and not a.close_only else 0


if __name__ == "__main__":
    raise SystemExit(main())
