#!/usr/bin/env python3
"""Builds the combined V19 + live-shadow dashboard -> docs/v19.html + docs/v19_models.json.

    python engine/build_v19_dashboard.py

Nothing here trades. It reads Antigravity's recommended-models report, keeps only the lines we
want (V19-Cap30-Live, V19-Cap20-Live, V17-Apex10-Strict and the five market indices), adds this
account's own flow-adjusted equity as the live shadow line, and writes a static page.

What the page states, and what it must never blur:
  * V19-Cap30-Live is a BACKTEST over a frozen 2015-05-04 -> 2026-12-11 panel. It has never
    placed an order. Its 28.06% is a simulated figure on survivor-complete data.
  * The live shadow line is this account's REAL net liquidation, flow-adjusted, and it is the
    only line on the page that is a real brokerage record.
  * Until execution/ib_bot.py actually emits V19 orders, D3+E1 is what trades. The page says so.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
AG_REPORT = Path(r"C:\Users\user\OneDrive\Desktop\Antigravity\Multi Product"
                 r"\multi_product_recommended_models_report.html")

# Antigravity's key -> how we present it. Order fixes the legend order.
KEEP = [
    ("v19_cap30_live",    "V19-Cap30-Live",     "#22d3ee", "solid",  "sim",   "Incoming live model (approved, not yet routing orders)"),
    ("bm_us",             "S&P 500",            "#e2e8f0", "solid",  "bm",    "US"),
    ("bm_hk",             "Hang Seng",          "#f472b6", "solid",  "bm",    "HK"),
    ("bm_jp",             "Nikkei 225",         "#fbbf24", "solid",  "bm",    "JP"),
    ("bm_gold",           "Gold",               "#facc15", "solid",  "bm",    "Gold"),
    ("bm_usdfx",          "USD index",          "#94a3b8", "solid",  "bm",    "USD FX"),
]
METRICS = ("cagr cagr_is cagr_oos dd sh sh252 sh_is sh_oos calmar ulcer r2 yr_wins yr_tot worst_yr "
           "yearly yearly_sh win360 worst360 med360 win180 worst180 trade_n trade_win trade_avg_win "
           "base_start_hkd end_hkd acct cap_rule crypto hedge").split()



TARGET_BOOK = ROOT / "data" / "v19_target_book.json"


def handover_js() -> str:
    """The target book for the dashboard.

    Prefers data/v19_target_book.json, which the v19-target-book workflow refreshes
    nightly, so the page tracks the model instead of freezing at the audited day one.
    Falls back to the audited book if CI has not run yet.
    """
    if TARGET_BOOK.exists():
        b = json.loads(TARGET_BOOK.read_text(encoding="utf-8"))
        d = {
            "etfs": [{"s": e["ticker"], "sh": e["shares"], "px": e["px_usd"],
                      "hkd": e["hkd"], "w": e["weight_pct"]} for e in b["etfs"]],
            "stocks": [[s["ticker"], s["market"], s["shares"], s["weight_pct"]]
                       for s in b["stocks"]],
            "cash": dict(b["cash_by_ccy"], hkd=b["cash_hkd_equiv"]),
            "nav": b["sim_nav_hkd"], "asOf": b["as_of_bar"], "live": True,
        }
        print(f"  target book: {b['as_of_bar']}  {len(b['stocks'])} stocks + "
              f"{len(b['etfs'])} ETFs  (from CI)")
    else:
        d = {"etfs": [{"s": "USDU", "sh": 4980, "px": 28.13, "hkd": 1097305, "w": 31.09},
                      {"s": "TBF", "sh": 4655, "px": 25.46, "hkd": 928338, "w": 26.30}],
             "stocks": [["COP", "US", 173, 4.93], ["BDX", "US", 103, 4.79],
                        ["7832.T", "JP", 400, 3.89], ["TMO", "US", 15, 2.23],
                        ["BBY", "US", 93, 2.01], ["PANW", "US", 14, 1.37],
                        ["CRWD", "US", 1, 0.05]],
             "cash": {"HKD": 0, "USD": 84333.68, "JPY": 19470.37, "hkd": 823561},
             "nav": 3529808, "asOf": "2026-12-11", "live": False}
        print("  target book: audited day-one copy (CI has not run yet)")
    return json.dumps(d, separators=(",", ":"))

def extract_antigravity() -> dict:
    if not AG_REPORT.exists():
        raise SystemExit(f"Antigravity report not found: {AG_REPORT}")
    txt = AG_REPORT.read_text(encoding="utf-8", errors="replace")
    i = txt.index("let D =")
    raw = txt[i + len("let D ="):txt.index("\n", i)].strip().rstrip(";")
    return json.loads(raw)


def live_shadow() -> dict:
    """This account's real equity, flow-adjusted, indexed to 1.0 on its first published day.

    nl is net liquidation; exc is the owner's earmarked cash marker, which is not the bot's
    money, so it comes out first. flows (deposits / withdrawals) are removed from the return
    of the day they land, never from the level, so the line shows what the bot did and not
    what the owner paid in or took out.
    """
    p = DOCS / "netliq_history.json"
    if not p.exists():
        return {}
    h = json.loads(p.read_text(encoding="utf-8"))
    ser = h.get("series") or []
    flows = {f["d"]: float(f.get("amt", 0.0)) for f in (h.get("flows") or [])}
    if len(ser) < 2:
        return {}
    dates, idx, lvl = [], [], []
    eq = 1.0
    prev = float(ser[0]["nl"]) - float(ser[0].get("exc", 0) or 0)
    dates.append(ser[0]["d"]); idx.append(round(eq, 6)); lvl.append(round(prev, 2))
    for r in ser[1:]:
        cur = float(r["nl"]) - float(r.get("exc", 0) or 0)
        fl = flows.get(r["d"], 0.0)
        if prev > 0:
            eq *= (cur - fl) / prev
        dates.append(r["d"]); idx.append(round(eq, 6)); lvl.append(round(cur, 2))
        prev = cur
    rets = [idx[k] / idx[k - 1] - 1.0 for k in range(1, len(idx))]
    import statistics
    sd = statistics.pstdev(rets) if len(rets) > 2 else 0.0
    yrs = max(1e-9, len(idx) / 252.0)
    peak, dd = idx[0], 0.0
    for v in idx:
        peak = max(peak, v)
        dd = min(dd, v / peak - 1.0)
    return {
        "dates": dates, "equity": idx, "netliq": lvl,
        "total_ret_pct": round((idx[-1] - 1.0) * 100.0, 2),
        "ann_vol_pct": round(sd * (252 ** 0.5) * 100.0, 2),
        "dd_pct": round(dd * 100.0, 2),
        "days": len(idx), "years": round(yrs, 3),
        "flows": h.get("flows") or [],
        "first": dates[0], "last": dates[-1],
    }


def main() -> None:
    D = extract_antigravity()
    sd, sr360 = D["_sd"], D["_sr360"]
    out = {
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"),
        "build_id": datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"),
        "ag_meta": D.get("meta", {}),
        "dates": sd, "r360_dates": sr360, "years": D.get("years", []),
        "models": {}, "order": [], "live": live_shadow(),
    }
    for key, label, color, dash, kind, note in KEEP:
        m = D["models"].get(key)
        if not m:
            print(f"  WARNING: {key} missing from the Antigravity payload")
            continue
        rec = {f: m.get(f) for f in METRICS if f in m}
        rec.update({"id": key, "label": label, "color": color, "dash": dash, "kind": kind,
                    "note": note, "equity": m.get("equity"), "dd_curve": m.get("dd_curve"),
                    "r360_vals": m.get("r360_vals"), "ag_short": m.get("short")})
        out["models"][key] = rec
        out["order"].append(key)
        print(f"  {label:20s} CAGR {m.get('cagr')!s:>6}  DD {m.get('dd')!s:>7}  Sh {m.get('sh')}")

    (DOCS / "v19_models.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"\n  docs/v19_models.json  {(DOCS / 'v19_models.json').stat().st_size:,} bytes")
    lv = out["live"]
    if lv:
        print(f"  live shadow: {lv['days']} days {lv['first']} -> {lv['last']}  "
              f"total {lv['total_ret_pct']:+.2f}%  vol {lv['ann_vol_pct']:.1f}%  DD {lv['dd_pct']:.2f}%")

    tpl = ROOT / "engine" / "v19_dashboard_template.html"
    if tpl.exists():
        html = (tpl.read_text(encoding="utf-8")
                .replace("__HANDOVER__", handover_js())
                .replace("__BUILD_ID__", out["build_id"])
                .replace("__BUILT_UTC__", out["built_utc"]))
        (DOCS / "v19.html").write_text(html, encoding="utf-8")
        print(f"  docs/v19.html         {(DOCS / 'v19.html').stat().st_size:,} bytes  (build {out['build_id']})")
    else:
        print("  (template engine/v19_dashboard_template.html not found - payload only)")


if __name__ == "__main__":
    main()
