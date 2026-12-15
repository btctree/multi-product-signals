#!/usr/bin/env python3
"""Builds the combined V19 + live-shadow dashboard -> docs/v19.html + docs/v19_models.json.

    python engine/build_v19_dashboard.py --ag-report PATH   # full build from the report at PATH
    V19_AG_REPORT=PATH python engine/build_v19_dashboard.py  # the same, the path from the environment
    python engine/build_v19_dashboard.py --live-only         # refresh the live block and the page only

Nothing here trades. It reads Antigravity's recommended-models report, keeps only the lines we
want (V19-Cap30-Live and five market indices), adds this account's own flow-adjusted equity as
the live shadow line, and writes a static page. The report is a private file outside this repo,
so its path is never written here: give it with --ag-report or the V19_AG_REPORT environment
variable, and the full build stops with a message when neither is set. No workflow runs the full
build, so the model lines here are frozen at the last build on the owner's desktop. The
dashboard's Model tab does NOT read this file any more; it draws V19 and the original model from
the nightly curves and forward logs in data/.

--live-only needs no report: it rebuilds the live block of the existing docs/v19_models.json from
the committed data/netliq_history.json, re-applies the labels, and re-renders docs/v19.html.

What the page states, and what it must never blur:
  * V19-Cap30-Live is a BACKTEST over a frozen 2015-05-04 -> 2026-12-11 panel. It has never
    placed an order. Its 28.06% is a simulated figure on survivor-complete data.
  * V19 is a candidate. There is no owner approval of it on record, so nothing here calls it
    approved (review 2026-12-15).
  * The live shadow line is this account's REAL net liquidation, flow-adjusted, and it is the
    only line on the page that is a real brokerage record. It starts on LIVE_FROM: the account
    ran the old model E until the 26 Oct 2026 release, D3+E1 from it and tie-break A from the
    27 Oct run, so an earlier start would label model E's days as D3+E1.
  * Until execution/ib_bot.py actually emits V19 orders, D3+E1 is what trades. The page says so.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
# Antigravity's recommended-models report: --ag-report PATH, else $V19_AG_REPORT. No default:
# it is a private file outside the repo, and its path does not belong in a public one.
AG_REPORT_ENV = "V19_AG_REPORT"

# Antigravity's key -> how we present it. Order fixes the legend order.
KEEP = [
    ("v19_cap30_live",    "V19-Cap30-Live",     "#22d3ee", "solid",  "sim",   "Candidate model: a backtest, not approved to trade, not routing orders"),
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
# The account's published history: committed, refreshed hourly by the VM. The old source,
# docs/netliq_history.json, is a gitignored local-preview copy that froze at 2026-10-23.
NETLIQ = ROOT / "data" / "netliq_history.json"
LIVE_FROM = "2026-10-27"          # first day of D3+E1 with tie-break A in the real account
LIVE_LABEL = "Live account (D3+E1, tie-break A, from 27 Oct 2026)"

# Fixes to the page, applied to the template's output (engine/v19_dashboard_template.html is
# not edited here). A pair whose new text is already there is skipped, so the fixes are safe to
# run twice (on the page itself, or once the template carries them); otherwise its old text is
# replaced, and it must occur at most once. FORBIDDEN must never reach docs/v19.html, and each
# REQUIRED string must be there exactly once (two copies of `const D3E1A_FROM` would be a
# SyntaxError that blanks the whole page).
LIVE_JS = """const LIVE_COLOR = '#37d67a';
/* The account ran the old model E until the 26 Oct 2026 release, D3+E1 from it and D3+E1
   with tie-break A from the 27 Oct run. A live record that starts earlier is not D3+E1. */
const D3E1A_FROM='2026-10-27';
function liveLabel(){
  const L=(D&&D.live)||{};
  if(L.label) return L.label;
  if(L.first&&L.first<D3E1A_FROM) return (L.last&&L.last>=D3E1A_FROM)
    ? 'Live account (old model E to 26 Oct, then D3+E1)' : 'Live account (old model E)';
  return 'Live account (D3+E1)';
}
/* The live block is a copy taken when this page was built: say so once it is old. */
function liveStaleNote(){
  const L=(D&&D.live)||{}; if(!L.last) return '';
  const age=(Date.now()-Date.parse(L.last+'T00:00:00Z'))/864e5;
  return age>6 ? `<b style="color:var(--red)">This live record is a copy that ends ${L.last} `
    + `(${Math.round(age)} days ago) and is refreshed only when this page is rebuilt.</b> `
    + `The main dashboard's Calendar and Model tabs have the current record. ` : '';
}"""
PAGE_FIXES = [
    ("V19-Cap30-Live is <b>approved but not wired</b>: ",
     "V19-Cap30-Live is <b>a candidate, not approved to trade, and not wired</b>: "),
    ("if(key==='live') return {label:'Live account (D3+E1)', color:LIVE_COLOR,",
     "if(key==='live') return {label:liveLabel(), color:LIVE_COLOR,"),
    ("const rows=[['live','Live account (D3+E1)']]", "const rows=[['live',liveLabel()]]"),
    ("const LIVE_COLOR = '#37d67a';", LIVE_JS),
    # the like-for-like table: the same dates for every line, not the live record's own ends
    ("  const from=L.first, to=L.last;\n",
     "  /* the same dates for every line: model points are weekly, the live record daily, so the\n"
     "     window runs from the first to the last model date that the live record also has */\n"
     "  const onLive=new Set(L.dates), both=D.dates.filter(d=>d>=L.first&&d<=L.last&&onLive.has(d));\n"
     "  if(both.length<2){ document.getElementById('t-l4l').innerHTML="
     "'<tr><td>Too few dates shared by the live record and the model lines.</td></tr>'; return; }\n"
     "  const from=both[0], to=both[both.length-1];\n"),
    ("`All lines restricted to ${from} → ${to}, the window in which this account has a real published record `\n"
     "    + `(${L.days} trading days ≈ ${(L.days/21).toFixed(1)} months).`;",
     "`Every line on the same dates, ${from} → ${to}: the first and last model dates inside this `\n"
     "    + `account's published record (${L.first} → ${L.last}, ${L.days} days on file).`;"),
    ("document.getElementById('l4l-note').innerHTML =\n    `<b>Read this before drawing a conclusion.</b>",
     "document.getElementById('l4l-note').innerHTML = liveStaleNote() +\n"
     "    `<b>Read this before drawing a conclusion.</b>"),
]
FORBIDDEN = ("approved but not wired", "label:'Live account (D3+E1)'",
             "['live','Live account (D3+E1)']", "const from=L.first, to=L.last;")
REQUIRED = ("function liveLabel()", "function liveStaleNote()", "const D3E1A_FROM=",
            "liveStaleNote() +", "const from=both[0], to=both[both.length-1];",
            "not approved to trade")


def apply_page_fixes(html: str) -> str:
    """The template's text with PAGE_FIXES applied. Idempotent: fixing a fixed page changes
    nothing. Raises if a forbidden label survives or a required string is not there once."""
    html = html.replace("\r\n", "\n")
    for old, new in PAGE_FIXES:
        if new in html:
            continue                                  # already fixed (and new may contain old)
        n = html.count(old)
        if n > 1:
            raise SystemExit(f"docs/v19.html: {old[:50]!r} is in the template {n} times; "
                             "a fix must replace exactly one place.")
        if n:
            html = html.replace(old, new)
    bad = [f for f in FORBIDDEN if f in html]
    wrong = {r: html.count(r) for r in REQUIRED if html.count(r) != 1}
    if bad or wrong:
        raise SystemExit("docs/v19.html would carry a fixed label or lose a fix: "
                         f"still there {bad}, not exactly once {wrong}. Has the template changed?")
    return html


def render_page(tpl: str, build_id: str, built_utc: str, handover: str) -> str:
    return apply_page_fixes(tpl.replace("__HANDOVER__", handover)
                               .replace("__BUILD_ID__", build_id)
                               .replace("__BUILT_UTC__", built_utc))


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

def ag_report_path(argv=None, env=None):
    """The report's path from --ag-report PATH (or --ag-report=PATH), else $V19_AG_REPORT, else None."""
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    for i, a in enumerate(argv):
        if a == "--ag-report" and i + 1 < len(argv):
            return Path(argv[i + 1])
        if a.startswith("--ag-report="):
            return Path(a.split("=", 1)[1])
    v = (env.get(AG_REPORT_ENV) or "").strip()
    return Path(v) if v else None


def extract_antigravity(path) -> dict:
    if path is None:
        raise SystemExit("The full build needs Antigravity's recommended-models report: pass "
                         f"--ag-report PATH or set {AG_REPORT_ENV}. (--live-only needs neither.)")
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"Antigravity report not found at the path given: {path}")
    txt = path.read_text(encoding="utf-8", errors="replace")
    i = txt.index("let D =")
    raw = txt[i + len("let D ="):txt.index("\n", i)].strip().rstrip(";")
    return json.loads(raw)


def live_shadow(path: Path = NETLIQ, start: str = LIVE_FROM) -> dict:
    """This account's real equity, flow-adjusted, indexed to 1.0 on its first day from `start`.

    nl is net liquidation; exc is the owner's earmarked cash marker, which is not the bot's
    money, so it comes out first. flows (deposits / withdrawals) are removed from the return
    of the day they land, never from the level, so the line shows what the bot did and not
    what the owner paid in or took out. A flow dated between two recorded days counts on the
    later one, as the dashboard's own realReturnPct does.
    """
    p = Path(path)
    if not p.exists():
        return {}
    h = json.loads(p.read_text(encoding="utf-8"))
    ser = sorted((r for r in (h.get("series") or []) if str(r.get("d", "")) >= start),
                 key=lambda r: r["d"])
    all_flows = h.get("flows") or []
    if len(ser) < 2:
        return {}
    dates, idx, lvl = [], [], []
    eq = 1.0
    prev = float(ser[0]["nl"]) - float(ser[0].get("exc", 0) or 0)
    dates.append(ser[0]["d"]); idx.append(round(eq, 6)); lvl.append(round(prev, 2))
    for k, r in enumerate(ser[1:], 1):
        cur = float(r["nl"]) - float(r.get("exc", 0) or 0)
        fl = sum(float(f.get("amt", 0.0) or 0.0) for f in all_flows
                 if ser[k - 1]["d"] < str(f.get("d", "")) <= r["d"])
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
        "flows": [f for f in all_flows if dates[0] < str(f.get("d", "")) <= dates[-1]],
        "first": dates[0], "last": dates[-1],
        "label": LIVE_LABEL, "source": "data/netliq_history.json", "from": start,
    }


def build_page(build_id: str, built_utc: str):
    """docs/v19.html's text, checked, or None when there is no template. Built BEFORE anything
    is written, so a refusal leaves docs/v19_models.json and docs/v19.html as they were."""
    tpl = ROOT / "engine" / "v19_dashboard_template.html"
    if not tpl.exists():
        print("  (template engine/v19_dashboard_template.html not found - payload only)")
        return None
    return render_page(tpl.read_text(encoding="utf-8"), build_id, built_utc, handover_js())


def write_outputs(models: dict, html, build_id: str) -> None:
    """The pair, written only after both are ready: the payload, then the page."""
    (DOCS / "v19_models.json").write_text(json.dumps(models, separators=(",", ":")), encoding="utf-8")
    print(f"  docs/v19_models.json  {(DOCS / 'v19_models.json').stat().st_size:,} bytes")
    if html is not None:
        (DOCS / "v19.html").write_text(html, encoding="utf-8")
        print(f"  docs/v19.html         {(DOCS / 'v19.html').stat().st_size:,} bytes  (build {build_id})")


def live_only() -> None:
    """Refresh the live block (and the V19 note) of the existing docs/v19_models.json, without
    the Antigravity report, and re-render docs/v19.html. The model lines are left as they are."""
    p = DOCS / "v19_models.json"
    out = json.loads(p.read_text(encoding="utf-8"))
    notes = {k: n for k, _l, _c, _d, _kind, n in KEEP}
    for k, m in (out.get("models") or {}).items():
        if k in notes:
            m["note"] = notes[k]
    now = datetime.now(timezone.utc)
    out["live"] = live_shadow()
    out["live_built_utc"] = now.strftime("%Y-%m-%d %H:%M:%SZ")
    build_id = now.strftime("%Y%m%d-%H%M%S")
    html = build_page(build_id, now.strftime("%Y-%m-%d %H:%M:%SZ"))
    write_outputs(out, html, build_id)
    lv = out["live"]
    print(f"  live block {lv.get('first')} -> {lv.get('last')} ({lv.get('days', 0)} days); "
          f"model lines unchanged (built {out.get('built_utc')})")


def main() -> None:
    if "--live-only" in sys.argv[1:]:
        live_only()
        return
    D = extract_antigravity(ag_report_path())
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

    html = build_page(out["build_id"], out["built_utc"])
    write_outputs(out, html, out["build_id"])
    lv = out["live"]
    if lv:
        print(f"  live shadow: {lv['days']} days {lv['first']} -> {lv['last']}  "
              f"total {lv['total_ret_pct']:+.2f}%  vol {lv['ann_vol_pct']:.1f}%  DD {lv['dd_pct']:.2f}%")


if __name__ == "__main__":
    main()
