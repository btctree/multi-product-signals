#!/usr/bin/env python3
"""Golden tests: the dashboard in V19 trading mode (step 2) - header, Actions tab, Growth card.

Run from this directory:  python test_v19_page.py

The owner approved V19 trading on 15 Dec 2026 in steps: this build has the mode but leaves it
OFF (ib_bot LIVE_MODEL "D3E1"); the switch is a separate one-line commit. The page follows the
bot's own published word, bot_state.json config.live_model, with no rebuild in between.
What must stay true:
  * header: exactly "V19" is V19 (anything else - missing, "v19", "V19 ", a number - is
    D3+E1 and the header is byte for byte what it was). V19 shows the AUDITED figures from the
    build's headline_v19 (data/v19_headline.json): win rate 42.5%, CAGR 28.06%, max DD -13.91%,
    990 names, called a backtest on today's stock list; a build without them shows dashes;
  * Actions, D3+E1 mode: today's cards first and unchanged (the BUY record button included),
    then a "V19 dry run - not traded" panel with the published plan - orders in the bot's own
    order, skips, IB's what-if answers, a refusal, a stale book, the dry run switched off -
    every file value escaped; no bot state yet: no panel; and the V19 book is NOT fetched;
  * Actions, V19 mode: V19's signals first (the orders the bot sent, then the book's queued
    trades and its holdings after the next open), the D3+E1 cards after them under "Original
    model (shadow)" with no BUY record button; an old, missing or odd book is said so;
  * Growth card: the account line and the index lines do not move by one cent; "Original model
    (shadow)" and "Original model with market filter (shadow)" come from their forward logs,
    start at the account's value on the last chart day before their first logged day (16 Dec
    2026) and move by the logged returns on the chart's own days, never past the last logged
    day; no log yet is a calm "no data yet"; the two files can never swap names; their rows are
    stored switches and the five-minute refresh keeps them; after the switch to V19 the market
    filter and kill switch lines end on the day before it ("ended at the switch to V19"), and
    are not drawn at all when the bot has not published the day.
Like the other page suites, the page's own script runs under node (stub DOM, stub fetch, a
fake Chart that records its config). Set MPS_NODE when node is not on the PATH; without node
the page checks are skipped and say so, and the text checks run everywhere.
"""
import io
import json
import math
import os
import shutil
import subprocess
import tempfile
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "docs", "index.html")
HEADLINE = os.path.join(ROOT, "data", "v19_headline.json")
NOW = "2026-12-16T12:00:00Z"
FS = "2026-12-16"


def weekdays(a, b):
    d, z, out = date.fromisoformat(a), date.fromisoformat(b), []
    while d <= z:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def headline_v19():
    """What engine/build_dashboard.v19_headline makes of the committed file (that function
    has its own suite, engine/test_v19_headline.py; this copy keeps the page suite free of
    the build's imports)."""
    h = json.load(io.open(HEADLINE, encoding="utf-8"))
    return {"model": h["model"], "win": "%.1f%%" % h["win_pct"], "cagr": "%.2f%%" % h["cagr_pct"],
            "maxdd": "%.2f%%" % h["max_dd_pct"], "universe": "%d names" % h["universe_names"],
            "trades": h["trades"], "wins": h["wins"], "window": h["window"], "basis": h["basis"],
            "win_definition": h["win_definition"], "source": h["source"]}


def book(as_of, legacy=False, bad_sum=False):
    b = {"schema": "v19_target_book/1", "model": "V19-Cap30-Live", "as_of_bar": as_of,
         "decided_on_close": as_of, "generated_utc": as_of + "T22:41:00Z",
         "stocks": [{"ticker": "7832.T", "market": "JP", "weight_pct": 3.89, "stop": 6854.955},
                    {"ticker": "COP", "market": "US", "weight_pct": 4.93, "stop": 128.085}],
         "etfs": [{"ticker": "TBF", "weight_pct": 26.3}, {"ticker": "USDU", "weight_pct": 31.09}],
         "split_pct": {"stocks": 8.82, "etfs": 57.39, "cash": 33.79}}
    if legacy:
        return b
    b["next_open"] = [{"ticker": "COP", "action": "SELL", "reason": "close at or below its stop"},
                      {"ticker": "3042.HK", "action": "BUY", "reason": "crypto sleeve <b>on</b>"},
                      {"ticker": "<img src=x onerror=alert(1)>", "action": "TRIM", "reason": "x"}]
    b["target_after_next_open"] = [
        {"ticker": "TBF", "market": "US", "kind": "etf", "weight_pct": 26.3, "stop": None,
         "last": 25.46, "ccy": "USD"},
        {"ticker": "USDU", "market": "US", "kind": "etf", "weight_pct": 31.09, "stop": None,
         "last": 28.13, "ccy": "USD"},
        {"ticker": "3042.HK", "market": "HK", "kind": "etf", "weight_pct": 5.0, "stop": None,
         "last": 9.87, "ccy": "HKD"},
        {"ticker": "7832.T", "market": "JP", "kind": "stock", "weight_pct": 3.89,
         "stop": 6854.955, "last": 7088.0, "ccy": "JPY"}]
    b["cash_pct"] = 33.72 if not bad_sum else 20.0
    return b


PLAN = {"mode": "plan", "at": "2026-12-15 23:35 UTC", "book_as_of": "2026-12-15",
        "book_generated_utc": "2026-12-15T22:41:00Z", "settled_close": "2026-12-15",
        "stale": False, "trading_nav_hkd": 199000.4,
        "orders": [{"symbol": "ACN", "action": "SELL", "qty": 6, "ccy": "USD", "px_local": 245.13,
                    "est_hkd": 11458, "lot": 1, "kind": "exit", "reason": "not in V19's book"},
                   {"symbol": "3042.HK", "action": "BUY", "qty": 1000, "ccy": "HKD",
                    "px_local": 9.87, "est_hkd": 9870, "lot": 100, "kind": "entry",
                    "reason": "V19 book 5.0%"},
                   {"symbol": "TBF", "action": "BUY", "qty": 260, "ccy": "USD", "px_local": 25.46,
                    "est_hkd": 51566, "lot": 1, "kind": "entry",
                    "reason": "V19 book 26.3% <script>alert(1)</script>"}],
        "skips": [{"symbol": "6857.T", "reason": "one board lot costs more than its weight"},
                  "bot guard: <i>BBY</i> already working"],
        "refused": None,
        "whatif": [{"symbol": "3042.HK", "qty": 1000, "limit": 9.92, "ok": True,
                    "amount": "9,920 HKD", "commission": "18.00 HKD", "total": "9,938 HKD"},
                   {"symbol": "TBF", "qty": 260, "limit": 25.59, "ok": False,
                    "error": "no trading permission for <ETF>"}]}


def growth():
    """Account days 1 Dec 2026 - 29 Jan 2027 with a deposit on 10 Dec; SPY has no bar on 25 Dec
    or 1 Jan, so the chart has neither. The plain log skips 18 Dec (it keeps its value) and has
    25 Dec (JP traded: it lands on the next chart day); the filter log runs to 29 Jan."""
    days = weekdays("2026-12-01", "2027-01-29")
    series, flows = [], [{"d": "2026-12-10", "amt": 5000, "note": "deposit"}]
    for i, d in enumerate(days):
        nl = 200000 * (1 + 0.001 * i + 0.004 * math.sin(i / 3.0)) + (5000 if d >= "2026-12-10" else 0)
        series.append({"d": d, "nl": round(nl), "exc": 0})
    spy = [[d, round(500 + 0.5 * i, 2)] for i, d in enumerate(days) if d not in ("2026-12-25", "2027-01-01")]
    plain = [(d, round(0.003 * math.sin(k) + 0.0005, 6)) for k, d in enumerate(weekdays(FS, "2027-01-15"))
             if d != "2026-12-18"]
    plain = [r for r in plain if r[0] != "2026-12-25"]
    plain.append(("2026-12-25", 0.01))
    plain.sort()
    mf = [(d, round(0.002 * math.cos(k), 6)) for k, d in enumerate(weekdays(FS, "2027-01-29"))
          if d not in ("2026-12-25", "2027-01-01")]

    def flog(model, rows):
        return {"schema": "forward_log/1", "model": model, "forward_start": FS, "method": "fixture",
                "rows": [{"date": d, "ret": r, "nav_run": 1e6, "history_moved_pct": 0.0,
                          "logged_utc": d + "T02:40:00Z", "run": "local"} for d, r in rows]}
    sims = {"complete_through": "2027-01-29", "weights": {"trend": 0.3, "m1": 0.2},
            "filter": {"series": [[d, 0] for d in days], "lots": []},
            "killswitch": {"series": [[d, 0] for d in days], "lots": [], "blocks": [], "trip": 0.08,
                           "days": 20}}
    mfname = "D3+E1 with tie-break A and the 100-day market filter (original model with market filter)"
    mflog = flog(mfname, mf)
    # the market-filter log's first run, a few nights late: 16-18 Dec written in one go on 19 Dec
    bf = json.loads(json.dumps(mflog))
    for r in bf["rows"][:3]:
        r.update(backfilled=True, logged_utc="2026-12-19T02:40:00Z")
    return {"hist": {"series": series, "flows": flows}, "spy": spy, "gen": "2027-02-01T00:00:00Z",
            "log": flog("D3+E1 with tie-break A (original model)", plain), "mflog": mflog,
            "mflogBF": bf, "sims": sims}


def expect_line(g, rows, win=0):
    """benchCompute + benchFwd, independently: (labels, you, data)."""
    spy = dict(g["spy"])
    pts = [r for r in g["hist"]["series"] if r["d"] in spy]
    if win:
        cut = (date.fromisoformat(pts[-1]["d"]) - timedelta(days=win)).isoformat()
        pts = [p for p in pts if p["d"] >= cut]
    labels, you, idx = [pts[0]["d"]], [0.0], 1.0
    for i in range(1, len(pts)):
        f = sum(x["amt"] for x in g["hist"]["flows"] if pts[i - 1]["d"] < x["d"] <= pts[i]["d"])
        idx *= pts[i]["nl"] / (pts[i - 1]["nl"] + f)
        labels.append(pts[i]["d"])
        you.append((idx - 1) * 100)
    first, last_log = rows[0]["date"], rows[-1]["date"]
    a = max([i for i, d in enumerate(labels) if d < first] or [0])
    data = [None] * len(labels)
    v = 1 + you[a] / 100
    data[a] = (v - 1) * 100
    for i in range(a + 1, len(labels)):
        if labels[i] > last_log:
            break
        for r in rows:
            if labels[i - 1] < r["date"] <= labels[i] and r["date"] > labels[a]:
                v *= 1 + r["ret"]
        data[i] = (v - 1) * 100
    return labels, you, data


def build_cases():
    data = {"product": "D3+E1: score>60 dips (US: EPS growing) + 0.618 holds · 15 positions",
            "generated": "2026-12-16",
            "headline": {"win": "51.6%", "cagr": "31.8%", "maxdd": "-28.7%", "years": "11.5",
                         "basis": "research engine: 70% stocks + 30% crypto (crypto on hold) · 15 slots · HK$50k cap"},
            "headline_v19": headline_v19(), "model": {"name": "D3+E1"},
            "actions": [{"symbol": "NVDA", "market": "US", "name": "NVIDIA", "action": "BUY", "score": 88,
                         "signal": "E", "tier": 0, "regime": "up", "price": 180, "confidence": "high",
                         "entry": 180, "stop": 160, "reasons": ["dip"]},
                        {"symbol": "MSFT", "market": "US", "name": "Microsoft", "action": "BUY", "score": 70,
                         "signal": "D3", "tier": 1, "regime": "up", "price": 480, "confidence": "mid",
                         "entry": 480, "stop": 440, "reasons": ["hold"]}],
            "index": [{"sym": "NVDA", "market": "US"}, {"sym": "MSFT", "market": "US"}],
            "universe_count": 988}
    # the bot's own per-order results (ib_bot _v19_execute): {symbol, action, qty, status, note}
    results = [{"symbol": "TBF", "action": "BUY", "qty": 200, "status": "sent", "note": ""},
               {"symbol": "ACN", "action": "SELL", "qty": 6, "status": "filled", "note": ""},
               {"symbol": "3042.HK", "action": "BUY", "qty": 1000, "status": "skipped",
                "note": "market not settled - HK bar for 2026-12-16 not final"}]
    results2 = [{"symbol": "ACN", "action": "SELL", "qty": 6, "status": "skipped",
                 "note": "an order is already working"},
                {"symbol": "3042.HK", "action": "BUY", "qty": 1000, "status": "skipped",
                 "note": "HKD funding did not complete"},
                {"symbol": "TBF", "action": "BUY", "qty": 260, "status": "REJECTED",
                 "note": "<b>no trading permission</b>"},
                {"symbol": "TBF", "action": "SELL", "qty": 5, "status": "sent", "note": "not this order"}]
    return {"now": NOW, "data": data, "plan": PLAN, "results": results, "results2": results2,
            "book": book("2026-12-15"),
            "bookOld": book("2026-12-01"), "bookLegacy": book("2026-12-15", legacy=True),
            "bookBadSum": book("2026-12-15", bad_sum=True), "growth": growth()}


_HARNESS = r"""
const fs=require('fs'), vm=require('vm');
const [pagePath, casesPath]=process.argv.slice(2);
const REJ=[]; let TESTING=false;
process.on('unhandledRejection',e=>{ if(TESTING) REJ.push(String(e&&e.stack||e)); });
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
  prompt:()=>null, navigator:{}, open(){}, CHARTS:[]};
ctx.window=ctx;
ctx.Chart=class{ constructor(cv,cfg){ this.data=cfg.data; ctx.CHARTS.push(cfg); }
  destroy(){} setDatasetVisibility(){} update(){} };
ctx.fetch=(u,o)=>ctx.ROUTE?ctx.ROUTE(String(u),o)
  :Promise.resolve({ok:false,status:404,json:async()=>({}),text:async()=>''});
vm.createContext(ctx);
vm.runInContext(src, ctx);
ctx.CASES=JSON.parse(fs.readFileSync(casesPath,'utf8'));
const test=String.raw`(async()=>{
  const R={};
  const resp=(st,body)=>({ok:st>=200&&st<300,status:st,json:async()=>JSON.parse(body),text:async()=>body});
  const settle=async()=>{ for(let i=0;i<10;i++) await new Promise(r=>setTimeout(r,0)); };
  await settle();
  const NOW=Date.parse(CASES.now); Date.now=()=>NOW;
  const fetched=[]; let BOOKSRC=null;
  globalThis.ROUTE=u=>{ fetched.push(u);
    if(u.includes('v19_target_book.json')) return Promise.resolve(BOOKSRC?resp(200,JSON.stringify(BOOKSRC)):resp(404,''));
    return Promise.resolve(resp(404,'')); };
  // ---------------- header
  const hdr=()=>({prod:document.querySelector('#prod').textContent, stats:document.querySelector('#stats').innerHTML});
  DATA=CASES.data; BOT=null; renderHeader(); R.hNull=hdr();
  BOT={config:{live_model:'D3E1'}}; renderHeader(); R.hD3=hdr();
  R.hOdd=[];
  for(const v of ['v19','V19 ','V20',null,1,['V19']]){ BOT={config:{live_model:v}}; renderHeader(); R.hOdd.push(hdr()); }
  BOT={config:['V19']}; renderHeader(); R.hOdd.push(hdr());
  BOT={config:{live_model:'V19'}}; renderHeader(); R.hV19=hdr();
  DATA=Object.assign({},CASES.data,{headline_v19:null}); renderHeader(); R.hV19none=hdr(); DATA=CASES.data;
  // ---------------- Actions, D3+E1 mode
  const act=()=>document.querySelector('#v-actions').innerHTML;
  BOT=null; renderActions(); R.aNull=act();
  BOT={config:{live_model:'D3E1'}}; renderActions(); R.aNoPlan=act();
  BOT={config:{live_model:'D3E1'}, v19:CASES.plan}; renderActions(); R.aPlan=act();
  BOT={config:{live_model:'D3E1'}, v19:Object.assign({},CASES.plan,{refused:'book <b>missing</b>', orders:[]})};
  renderActions(); R.aRef=act();
  BOT={config:{live_model:'D3E1'}, v19:Object.assign({},CASES.plan,{stale:true})}; renderActions(); R.aStale=act();
  BOT={config:{live_model:'D3E1'}, v19:{mode:'off', at:'2026-12-15 23:35 UTC'}}; renderActions(); R.aOff=act();
  await settle();
  R.fetchD3=fetched.filter(u=>u.includes('v19_target_book')).length;
  // ---------------- Actions, V19 mode
  BOOKSRC=CASES.book; ACT_BOOK=null;
  BOT={config:{live_model:'V19'}, v19:Object.assign({},CASES.plan,{mode:'live'})};
  renderActions(); R.aV19loading=act(); await settle(); R.aV19=act();
  R.fetchV19=fetched.filter(u=>u.includes('v19_target_book')).length;
  renderActions(); await settle(); R.fetchAgain=fetched.filter(u=>u.includes('v19_target_book')).length;
  BOT={config:{live_model:'V19'}, v19:CASES.plan}; renderActions(); R.aModeOdd=act();
  ACT_BOOK=null; BOOKSRC=CASES.bookOld;
  BOT={config:{live_model:'V19'}, v19:Object.assign({},CASES.plan,{mode:'live'})};
  renderActions(); await settle(); R.aOld=act();
  ACT_BOOK=null; BOOKSRC=null; renderActions(); await settle(); R.a404=act();
  ACT_BOOK={kind:'ok', j:CASES.bookBadSum}; ACT_BOOK_AT=Date.now(); renderActions(); R.aSum=act();
  ACT_BOOK={kind:'ok', j:CASES.bookLegacy}; renderActions(); R.aLegacy=act();
  ACT_BOOK={kind:'ok', j:{schema:'model_curve/1'}}; renderActions(); R.aNotBook=act();
  BOT={config:{live_model:'V19'}}; ACT_BOOK={kind:'ok', j:CASES.book}; renderActions(); R.aNoPlanV19=act();
  // ---------------- Growth card
  const G=CASES.growth, card=()=>document.querySelector('#bench-card').innerHTML;
  const ok=j=>({kind:'ok', j}), none={kind:'notbuilt', status:404};
  const fwdOf=(a,b)=>BENCH_FWD.map((m,i)=>benchFwdLog(m,[a,b][i]));
  const comp=(win,fwd,sims,sw)=>benchCompute(G.hist.series, G.hist.flows, G.spy, win, G.gen, [], sims, fwd, sw);
  BENCH_WIN=0; BENCH_HIDE=new Set(); BOT=null;
  BENCH={hist:G.hist, bench:{prices:G.spy, generated_at:G.gen}, others:[], sims:null, fwd:fwdOf(none,none)};
  renderBench(); R.gNone=card();
  BENCH.fwd=fwdOf(ok({...G.log, rows:[]}), none); renderBench(); R.gEmpty=card();
  BENCH.fwd=fwdOf(ok(G.log), ok(G.mflog)); CHARTS.length=0; renderBench(); R.gLogs=card(); await settle();
  R.ds=CHARTS.length?CHARTS[CHARTS.length-1].data.datasets.map(d=>({k:d.benchKey, dash:d.borderDash,
    first:d.data.findIndex(v=>v!=null), n:d.data.length, label:d.label})):null;
  R.cLogs=comp(0, BENCH.fwd, null, null);
  R.cNoFwd=comp(0, null, null, null);
  R.c30=comp(30, BENCH.fwd, null, null);
  R.swap=fwdOf(ok(G.mflog), ok(G.log)).map(l=>[l.state,l.why]);
  R.errs=fwdOf({kind:'rate',status:429}, ok({...G.log, forward_start:'2026-12-17'})).map(l=>[l.state,l.why]);
  BENCH.fwd=fwdOf({kind:'rate',status:429}, {kind:'badjson'}); renderBench(); R.gErr=card();
  BENCH.fwd=fwdOf(ok({...G.log, rows:G.log.rows.filter(r=>r.date>'2027-01-29')}), none);
  // a log whose only day is past the chart's last settled day: listed, not drawn
  BENCH.fwd=fwdOf(ok({...G.log, rows:[{...G.log.rows[0], date:'2027-02-01'}]}), none);
  renderBench(); R.gWait=card();
  BENCH.fwd=fwdOf(ok(G.log), ok(G.mflog));
  benchToggle('fwd_d3e1'); R.store=localStorage.getItem('mps_bench_hide'); renderBench(); R.gHidden=card();
  benchToggle('fwd_d3e1'); R.store2=localStorage.getItem('mps_bench_hide');
  globalThis.ROUTE=u=>Promise.resolve(u.includes('netliq_history')?resp(200,JSON.stringify(G.hist)):resp(404,''));
  await refreshBenchHist(); R.kept=(BENCH.fwd||[]).map(l=>l.state);
  // loadBench end to end: both logs read raw, and a 404 on either is "none"
  const seen=[];
  globalThis.ROUTE=u=>{ seen.push(u);
    if(u.includes('netliq_history')) return Promise.resolve(resp(200,JSON.stringify(G.hist)));
    if(u.includes('products/SPY')) return Promise.resolve(resp(200,JSON.stringify({prices:G.spy,generated_at:G.gen})));
    if(u.includes('d3e1_forward_log.json')) return Promise.resolve(resp(200,JSON.stringify(G.log)));
    return Promise.resolve(resp(404,'')); };
  BENCH=null; CAL=null; await loadBench(); R.loaded=(BENCH.fwd||[]).map(l=>l.state);
  R.loadedUrls=seen.filter(u=>u.includes('forward_log')).map(u=>u.split('?')[0]);
  // the switch to V19
  BENCH={hist:G.hist, bench:{prices:G.spy, generated_at:G.gen}, others:[], sims:G.sims, fwd:fwdOf(ok(G.log), ok(G.mflog))};
  BOT={config:{live_model:'D3E1', live_model_since:'2026-12-18'}}; renderBench(); R.swD3=card();
  R.swD3c=comp(0, BENCH.fwd, G.sims, v19SwitchDay()).sims;
  BOT={config:{live_model:'V19', live_model_since:'2026-12-18'}}; renderBench(); R.swOn=card();
  R.swOnc=comp(0, BENCH.fwd, G.sims, v19SwitchDay());
  BOT={config:{live_model:'V19', live_model_since:'2026-12-18T00:10:00Z'}}; R.swStamp=v19SwitchDay();
  BOT={config:{live_model:'V19'}}; renderBench(); R.swUnk=card();
  R.swUnkc=comp(0, BENCH.fwd, G.sims, v19SwitchDay()).sims;
  BOT={config:{live_model:'V19', live_model_since:'2026-11-01'}}; BENCH_WIN=30; renderBench(); R.swBefore=card();
  BENCH_WIN=0;
  // the Model tab's words follow the mode too
  V19B=Object.assign({sim_nav_hkd:3529807.55, guards:{}, backtest:{cagr_pct:28.06, max_dd_pct:-13.91}}, CASES.book);
  MCURVES=[]; MLOGS=[]; CAL=null;
  BOT={config:{live_model:'D3E1'}, positions:[]}; renderModel(); R.mD3=document.querySelector('#v-model').innerHTML;
  BOT={config:{live_model:'V19'}, positions:[{symbol:'TBF', qty:200}]}; renderModel();
  R.mV19=document.querySelector('#v-model').innerHTML;
  await settle();
  // ---------------- H1: V19 mode, each planned order with the bot's own result
  ACT_BOOK={kind:'ok', j:CASES.book}; ACT_BOOK_AT=Date.now(); DATA=CASES.data;
  BOT={config:{live_model:'V19'}, v19:Object.assign({},CASES.plan,{mode:'live', results:CASES.results})};
  renderActions(); R.aRes=act();
  BOT={config:{live_model:'V19'}, v19:Object.assign({},CASES.plan,{mode:'live', results:CASES.results2})};
  renderActions(); R.aRes2=act();
  BOT={config:{live_model:'V19'}, v19:Object.assign({},CASES.plan,{mode:'live'})};       // no results at all
  renderActions(); R.aNoRes=act();
  // ---------------- L2: the build's copy says V19 and the live file is not read yet
  BOT=null; BOT_TRIED=false; DATA=Object.assign({},CASES.data,{live_model:'V19'});
  renderHeader(); renderActions(); R.lLoad={h:hdr(), a:act()};
  BOT_TRIED=true; renderHeader(); renderActions(); R.lFail={h:hdr(), a:act()};
  BOT_TRIED=false; DATA=Object.assign({},CASES.data,{live_model:'D3E1'});
  renderHeader(); renderActions(); R.lD3={h:hdr(), a:act()};
  BOT=null; BOT_TRIED=false; DATA=Object.assign({},CASES.data,{live_model:'V19'});
  globalThis.ROUTE=u=>Promise.resolve(resp(503,'')); await loadBot(); R.lAfter={tried:BOT_TRIED, h:hdr()};
  BOT=null; BOT_TRIED=false;
  globalThis.ROUTE=u=>Promise.resolve(u.includes('bot_state')
    ?resp(200,JSON.stringify({config:{live_model:'D3E1'}, positions:[], activity:[]})):resp(404,''));
  await loadBot(); await settle(); R.lLive={tried:BOT_TRIED, h:hdr()};
  DATA=CASES.data; BOT=null; BOT_TRIED=true;
  // ---------------- back-filled forward-log rows: accepted, same figures, drawn lighter, said
  BENCH_WIN=0; BENCH_HIDE=new Set(); BOT=null;
  BENCH={hist:G.hist, bench:{prices:G.spy, generated_at:G.gen}, others:[], sims:null,
         fwd:fwdOf(ok(G.log), ok(G.mflogBF))};
  CHARTS.length=0; renderBench(); R.bfCard=card(); await settle();
  R.bfC=comp(0, BENCH.fwd, null, null);
  const dsBF=CHARTS[CHARTS.length-1].data.datasets.find(d=>d.benchKey==='fwd_d3e1_mf');
  const i17=R.bfC.labels.indexOf('2026-12-17'), i21=R.bfC.labels.indexOf('2026-12-21');
  R.bfSeg=[dsBF.segment.borderColor({p1DataIndex:i17}), dsBF.segment.borderColor({p1DataIndex:i21})||null];
  R.bfBad=fwdOf(ok(G.log), ok({...G.mflog, rows:[{...G.mflog.rows[0], backfilled:'yes'}].concat(G.mflog.rows.slice(1))}))
    .map(l=>[l.state, l.why]);
  R.bfFalse=fwdOf(ok(G.log), ok({...G.mflog, rows:G.mflog.rows.map(r=>({...r, backfilled:false}))})).map(l=>l.state);
  // the Model tab's Forward view: the same rows from the original model's log
  MODEL_VIEW='fwd'; V19B=null; MCURVES=[];
  MLOGS=[Object.assign({}, MODEL_CURVES[1], {state:'ok', rows:G.mflogBF.rows.map(r=>({...r})),
                                               last:G.mflogBF.rows[G.mflogBF.rows.length-1].date})];
  CHARTS.length=0; renderModel(); await settle();
  R.mFwd=document.querySelector('#v-model').innerHTML;
  const mds=CHARTS.length?CHARTS[CHARTS.length-1].data.datasets[0]:null;
  R.mSeg=mds&&mds.segment?[mds.segment.borderColor({p1DataIndex:2}), mds.segment.borderColor({p1DataIndex:6})||null]:null;
  R.mProb=forwardLogProblem({...G.mflogBF, model:'D3+E1 x'}, 'D3+E1');
  MODEL_VIEW=null;
  await settle();
  return R;
})()`;
TESTING=true;
vm.runInContext(test, ctx).then(R=>{ R.rej=REJ; process.stdout.write('@@'+JSON.stringify(R)+'@@'); process.exit(0); },
  e=>{ console.error(e&&e.stack||e); process.exit(1); });
"""


def _node():
    return shutil.which("node") or shutil.which(os.environ.get("MPS_NODE") or "")


def _run():
    node = _node()
    if not node:
        return None
    tmp = tempfile.mkdtemp(prefix="mps-v19page-")
    try:
        js, cases = os.path.join(tmp, "h.js"), os.path.join(tmp, "cases.json")
        io.open(js, "w", encoding="utf-8").write(_HARNESS)
        io.open(cases, "w", encoding="utf-8").write(json.dumps(build_cases()))
        p = subprocess.run([node, js, PAGE, cases], capture_output=True, timeout=180)
        out = p.stdout.decode("utf-8", "replace")
        assert p.returncode == 0 and "@@" in out, \
            "the page script failed under node:\n" + p.stderr.decode("utf-8", "replace")[-3000:]
        return json.loads(out.split("@@")[1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def t1_header(R):
    want_d3 = {"prod": "D3+E1: score>60 dips (US: EPS growing) + 0.618 holds · 15 positions · 2026-12-16 · "
                       "backtest on research engine: 70% stocks + 30% crypto (crypto on hold) · 15 slots · HK$50k cap",
               "stats": '<div class="stat">Win rate<b>51.6%</b></div><div class="stat">CAGR<b>31.8%</b></div>'
                        '<div class="stat">Max DD<b>-28.7%</b></div><div class="stat">Universe<b>988 products</b></div>'}
    assert R["hNull"] == want_d3, ("D3+E1 header changed", R["hNull"])
    assert R["hD3"] == want_d3
    for i, h in enumerate(R["hOdd"]):
        assert h == want_d3, ("only exactly 'V19' is V19", i, h)
    v = R["hV19"]
    for k, x in (("Win rate", "42.5%"), ("CAGR", "28.06%"), ("Max DD", "-13.91%"), ("Universe", "990 names")):
        assert '<div class="stat">%s<b>%s</b></div>' % (k, x) in v["stats"], (k, v["stats"])
    assert v["prod"] == "V19-Cap30-Live · 2026-12-16 · backtest on today's stock list", v["prod"]
    n = R["hV19none"]
    assert n["stats"].count("<b>—</b>") == 4 and "not in this build" in n["prod"], n
    print("t1 header: D3+E1 byte for byte unless config.live_model is exactly 'V19'; V19 shows the "
          "audited 42.5% / 28.06% / -13.91% / 990 names as a backtest on today's stock list OK")


def t2_actions_d3e1(R):
    a = R["aPlan"]
    assert R["aNull"].count("V19 dry run") == 0, "a dry-run panel before the bot state loaded"
    for h in (R["aNull"], R["aNoPlan"], a):
        # today's cards come first, unchanged: the BUY record buttons, E before D3
        assert h.index("Today's best actions") < h.index("sigSheet('NVDA')") < h.index("sigSheet('MSFT')")
        assert h.count('onclick="recordBuy(this.dataset.sym)">BUY</button>') == 2
        assert "Original model (shadow)" not in h and "V19 signals" not in h
    assert "No V19 plan published yet" in R["aNoPlan"]
    assert a.index("How signals are ranked") < a.index("V19 dry run - not traded") < a.index("Monitoring coverage")
    assert "Nothing here was sent" in a and "Orders it would send" in a and "(3)" in a
    assert a.index("<b>ACN</b>") < a.index("<b>3042.HK</b>") < a.index("<b>TBF</b>"), "not the bot's order"
    assert "qty 1,000" in a and "@ 9.87 HKD" in a and "≈ HK$9,870" in a and "lot 100" in a
    assert "trading money HK$199,000" in a and "book of the 2026-12-15 close" in a
    # every file value escaped
    for raw in ("<script>", "<i>BBY</i>", "<ETF>", "<b>missing</b>"):
        assert raw not in a and raw not in R["aRef"], raw
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in a and "&lt;i&gt;BBY&lt;/i&gt;" in a
    assert "Skipped (2)" in a and "6857.T — one board lot costs more than its weight" in a
    assert "what-if, nothing placed" in a and "3042.HK: <span style=\"color:var(--green)\">accepted</span>" in a
    assert "TBF: <span style=\"color:var(--red)\">refused</span> — no trading permission for &lt;ETF&gt;" in a
    assert "amount 9,920 HKD, commission 18.00 HKD" in a
    r = R["aRef"]
    assert "Refused:" in r and "book &lt;b&gt;missing&lt;/b&gt;" in r and "it would have sent nothing" in r
    assert "Orders it would send\n    (0)" in r or "(0)" in r
    assert "Stale book" in R["aStale"] and "no buys" in R["aStale"]
    assert "switched off" in R["aOff"] and "Orders it would send" not in R["aOff"]
    assert R["fetchD3"] == 0, "D3+E1 mode fetched the V19 book"
    print("t2 Actions in D3+E1 mode: cards first and unchanged, then the 'V19 dry run - not traded' "
          "panel - orders in the bot's order, skips, what-if, refusal, stale, off - all escaped; no book "
          "fetch OK")


def t3_actions_v19(R):
    assert "Loading V19’s book" in R["aV19loading"]
    v = R["aV19"]
    assert R["fetchV19"] == 1 and R["fetchAgain"] == 1, "the book is read once, then kept 30 minutes"
    assert v.index("V19 signals") < v.index("Planned orders") < v.index("V19's book") \
        < v.index("Original model (shadow)") < v.index("sigSheet('NVDA')") < v.index("Monitoring coverage")
    assert "recordBuy" not in v and "tap = bought" not in v, "a shadow card invites a manual buy"
    assert v.count('<span class="badge b-BUY">BUY</span><div class="nm">shadow</div>') == 2
    assert "nothing here is bought" in v and "V19 dry run" not in v
    # the book: queued trades, holdings after the next open by weight, cash, escaped
    assert "Queued for the next open" in v and "close at or below its stop" in v
    assert "crypto sleeve &lt;b&gt;on&lt;/b&gt;" in v and "&lt;img src=x onerror=alert(1)&gt;" in v
    assert "<img" not in v
    i = [v.index("<b>%s</b>" % t, v.index("Holdings after the next open")) for t in ("USDU", "TBF", "3042.HK", "7832.T")]
    assert i == sorted(i), "holdings not by weight"
    assert "31.1%" in v and "6854.96 JPY" in v and "33.7%" in v and "add up to" not in v
    # V19's audited figures in words, under the original model's cards
    assert "win rate\n    42.5% (246 of 579 closed stock trades" in v or "42.5% (246 of 579" in v
    assert "28.06% a year" in v and "-13.91%" in v and "inflated by hindsight" in v
    assert "Planned orders" in v and "Orders sent" not in v and "The bot\n    published" not in v
    assert "published this plan in “plan” mode, not “live”" in R["aModeOdd"]
    assert "This book is 15 days old" in R["aOld"]
    assert "could not be shown" in R["a404"] and "not built yet" in R["a404"]
    assert "add up to 86.3%, not 100%" in R["aSum"].replace("\n", " ").replace("    ", " ")
    assert "Holdings at that close" in R["aLegacy"] and "carries no list of queued trades" in R["aLegacy"]
    assert "not a target book file" in R["aNotBook"]
    assert "No V19 plan published yet" in R["aNoPlanV19"]
    print("t3 Actions in V19 mode: V19's orders and book first (queued trades, holdings by weight, "
          "cash), the D3+E1 cards after them as shadow with no BUY button; old, missing, odd books "
          "said so OK")


def t4_growth_lines(R):
    g = build_cases()["growth"]
    for h in (R["gNone"], R["gEmpty"]):
        assert "Shadow — the original model, not traded" in h
        assert h.count("no data yet: its line starts on 16 Dec 2026") == (2 if h is R["gNone"] else 2)
        assert 'data-bk="fwd_d3e1"' not in h and "color:var(--red)" not in h
    c, n = R["cLogs"], R["cNoFwd"]
    assert c["you"] == n["you"] and c["bench"] == n["bench"] and c["profit"] == n["profit"], \
        "the account or the S&P line moved with the shadow lines"
    for key, log in (("fwd_d3e1", g["log"]), ("fwd_d3e1_mf", g["mflog"])):
        line = next(x for x in c["fwd"] if x["key"] == key)
        labels, you, want = expect_line(g, log["rows"])
        assert c["labels"] == labels and all(abs(x - y) < 1e-9 for x, y in zip(c["you"], you))
        a = labels.index("2026-12-15")
        assert line["drawn"] and line["from"] == "2026-12-15" and line["data"][:a] == [None] * a
        assert abs(line["data"][a] - you[a]) < 1e-12, "it does not start on the account's value"
        for x, y in zip(line["data"], want):
            assert (x is None) == (y is None) and (x is None or abs(x - y) < 1e-9), (key, x, y)
    p = next(x for x in c["fwd"] if x["key"] == "fwd_d3e1")
    assert p["to"] == "2027-01-15" and p["cut"], "the plain line must stop at its last logged day"
    i17, i18 = c["labels"].index("2026-12-17"), c["labels"].index("2026-12-18")
    assert p["data"][i18] == p["data"][i17], "a day the log lacks must keep its value"
    i24, i28 = c["labels"].index("2026-12-24"), c["labels"].index("2026-12-28")
    r28 = next(r["ret"] for r in g["log"]["rows"] if r["date"] == "2026-12-28")
    want28 = (1 + p["data"][i24] / 100) * 1.01 * (1 + r28)
    assert abs(p["data"][i28] - (want28 - 1) * 100) < 1e-9, "25 Dec's return must land on 28 Dec"
    # a 1M window that starts after the forward start: every line starts at 0% together
    w = R["c30"]
    pw = next(x for x in w["fwd"] if x["key"] == "fwd_d3e1")
    labels, you, want = expect_line(g, g["log"]["rows"], win=30)
    assert w["labels"] == labels and pw["from"] == labels[0] and pw["data"][0] == 0
    assert all((x is None) == (y is None) and (x is None or abs(x - y) < 1e-9) for x, y in zip(pw["data"], want))
    # rows, legend keys, chart
    h = R["gLogs"]
    for key, name in (("fwd_d3e1", "Original model (shadow)"),
                      ("fwd_d3e1_mf", "Original model with market filter (shadow)")):
        assert ('<tr data-bk="%s" onclick="benchToggle(\'%s\')" style="cursor:pointer">' % (key, key)) in h
        assert name in h
    assert h.count("from 15 Dec</span>") == 2 and "to 15 Jan</span>" in h and "no data yet" not in h
    assert h.index("Nasdaq") < h.index("Shadow — the original model") if "Nasdaq" in h else True
    assert "Shadow lines</b> (long dashes)" in h and "the rules the bot trades now" in h
    ds = {d["k"]: d for d in R["ds"]}
    assert ds["fwd_d3e1"]["dash"] == [9, 4] and ds["fwd_d3e1_mf"]["dash"] == [9, 4]
    assert ds["fwd_d3e1"]["first"] == c["labels"].index("2026-12-15") and ds["acct"]["first"] == 0
    # the filter log read as the plain line, and the plain log as the filter line
    assert R["swap"][0] == ["malformed", "it names the market filter"], R["swap"]
    assert R["swap"][1] == ["malformed", "it does not name the market filter"], R["swap"]
    assert R["errs"][0][0] == "error" and R["errs"][1][0] == "malformed" and "2026-12-17" in R["errs"][1][1]
    e = R["gErr"]
    assert "could not be fetched just now" in e and "not drawn: its forward log is malformed (not valid JSON)" in e
    assert "its first logged day is not on the chart yet" in R["gWait"]
    assert R["store"] == '["fwd_d3e1"]' and R["store2"] == "[]"
    assert ('<tr data-bk="fwd_d3e1" onclick="benchToggle(\'fwd_d3e1\')" style="cursor:pointer;opacity:.45">'
            in R["gHidden"])
    assert R["kept"] == ["ok", "ok"], "the five-minute refresh dropped the shadow lines"
    assert R["loaded"] == ["ok", "none"], R["loaded"]
    base = "https://raw.githubusercontent.com/btctree/multi-product-signals/main/data/"
    assert R["loadedUrls"] == [base + "d3e1_forward_log.json", base + "d3e1_mf_forward_log.json"]
    print("t4 Growth card: account and S&P untouched; both shadow lines branch off the account on 15 Dec "
          "and compound their logs on the chart's days (a missing day kept, 25 Dec on 28 Dec, stop at "
          "the last log); a later window starts at 0%; calm 'no data yet'; names cannot swap; switches "
          "stored and kept OK")


def t5_switch(R):
    d3 = {s["key"]: s for s in R["swD3c"]}
    assert not d3["sim_filter"]["switched"] and not d3["sim_filter"]["cut"], "D3+E1 mode cut a line"
    assert "ended at the switch" not in R["swD3"]
    on = R["swOnc"]
    s = {x["key"]: x for x in on["sims"]}
    for k in ("sim_filter", "sim_ks"):
        assert s[k]["switched"] and s[k]["to"] == "2026-12-17", (k, s[k]["to"])
        last = on["labels"].index("2026-12-17")
        assert all(v is None for v in s[k]["data"][last + 1:]) and s[k]["data"][last] is not None
    # the account and the shadow lines do not end at the switch
    assert on["you"] == R["cLogs"]["you"]
    assert next(x for x in on["fwd"] if x["key"] == "fwd_d3e1_mf")["to"] == "2027-01-29"
    h = R["swOn"]
    assert h.count("ended at the switch to V19, 17 Dec</span>") == 2
    assert "ended at the switch to V19 on 18 Dec 2026" in h and "the rules the bot traded until its switch" in h
    assert R["swStamp"] == "2026-12-18"
    assert R["swUnkc"] == [] and "has not published the day it switched" in R["swUnk"]
    assert 'data-bk="sim_filter"' not in R["swUnk"]
    assert 'data-bk="sim_filter"' not in R["swBefore"] and "ended at the switch to V19 on 1 Nov 2026" in R["swBefore"]
    assert R["rej"] == [], R["rej"]
    print("t5 after the switch the market filter and kill switch lines end on the day before it, "
          "say so, and are not drawn when the day is unknown or before the window OK")


def t5b_model_tab_words(R):
    d, v = R["mD3"], R["mV19"]
    assert "Not live — nothing here has been traded." in d and "Before V19 can trade" in d
    assert "V19 dry run - not traded" in d and "sending nothing" in d and "V19 is the live model" not in d
    assert "Nothing below will be bought or sold." in d
    assert "V19 is the live model." in v and "Not live" not in v and "Before V19 can trade" not in v
    assert "Nothing below will be bought or sold." not in v and "orders for the next open are on the Actions tab" in v
    print("t5b the Model tab says which model is live: 'Not live' and the dry run in D3+E1 mode, "
          "'V19 is the live model' and no 'nothing will be bought' in V19 mode OK")


def _row(h, sym, act):
    i = h.index('<b class="%s">%s</b> <b>%s</b>' % ("pnl-pos" if act == "BUY" else "pnl-neg", act, sym))
    return h[i:h.index("</div></div></div>", i)]


def t7_planned_orders_with_results(R):
    h = R["aRes"]
    assert "Planned orders\n    (3)" in h or "Planned orders" in h and "Orders sent" not in h
    assert "1 sent · 1 filled · 1 not sent." in h, h[h.index("Planned orders"):][:400]
    t = _row(h, "TBF", "BUY")
    assert "→ SENT</span>" in t and "sent 200 of 260" in t, t
    a = _row(h, "ACN", "SELL")
    assert "✓ FILLED</span>" in a and "→ SENT" not in a, a
    k = _row(h, "3042.HK", "BUY")
    assert "NOT SENT</span>" in k and "market not settled - HK bar for 2026-12-16 not final" in k, k
    assert "→ SENT" not in k, "a deferred HK buy reads as sent"
    h2 = R["aRes2"]
    assert "2 not sent · 1 refused by IB." in h2
    assert "NOT SENT</span>" in _row(h2, "ACN", "SELL") and "an order is already working" in _row(h2, "ACN", "SELL")
    assert "HKD funding did not complete" in _row(h2, "3042.HK", "BUY")
    r = _row(h2, "TBF", "BUY")
    assert "⚠️ REJECTED</span>" in r and "&lt;b&gt;no trading permission&lt;/b&gt;" in r and "<b>no" not in r
    assert "not this order" not in h2, "a result for another order (TBF SELL) was joined to the TBF BUY"
    n = R["aNoRes"]
    assert "published no result for each order" in n and n.count("no result recorded") == 3
    assert "→ SENT" not in n
    print("t7 V19 mode: 'Planned orders', each with the bot's own result joined by symbol and action - "
          "sent (and how many), filled, NOT SENT with its note (market not settled, already working, "
          "funding did not complete), REJECTED; none called sent without a result OK")


def t8_loading_state(R):
    L = R["lLoad"]
    assert L["h"]["prod"] == "Loading the live model…" and "Win rate" not in L["h"]["stats"], L
    assert "Loading the bot’s live model…" in L["a"] and "sigSheet(" not in L["a"], "D3+E1 flashed"
    F = R["lFail"]
    assert F["h"]["prod"].startswith("V19-Cap30-Live") and "42.5%" in F["h"]["stats"]
    assert "could not be loaded, so its orders are not shown" in F["a"] and "V19 signals" in F["a"]
    D = R["lD3"]
    assert D["h"]["prod"].startswith("D3+E1") and "Today's best actions" in D["a"], \
        "a build that says D3E1 must draw D3+E1 at once"
    assert R["lAfter"]["tried"] and R["lAfter"]["h"]["prod"].startswith("V19-Cap30-Live"), R["lAfter"]
    assert R["lLive"]["tried"] and R["lLive"]["h"]["prod"].startswith("D3+E1"), \
        ("the live file decides over the build's copy", R["lLive"])
    print("t8 the build's copy says V19: a neutral 'Loading the live model…' header and Actions until "
          "the live file is read, then the live file decides (the build's copy if it never came); a "
          "D3E1 build draws D3+E1 at once OK")


def t9_backfilled_rows(R):
    c = R["bfC"]
    plain = next(x for x in R["cLogs"]["fwd"] if x["key"] == "fwd_d3e1_mf")
    mf = next(x for x in c["fwd"] if x["key"] == "fwd_d3e1_mf")
    assert mf["drawn"] and mf["data"] == plain["data"], "a back-filled row must not change a figure"
    i16, i18, i21 = (c["labels"].index(d) for d in ("2026-12-16", "2026-12-18", "2026-12-21"))
    assert all(mf["bf"][i16:i18 + 1]) and not any(mf["bf"][i18 + 1:]) and not any(mf["bf"][:i16])
    assert mf["filled"] == {"n": 3, "from": "2026-12-16", "to": "2026-12-18", "logged": ["2026-12-19"]}
    h = R["bfCard"]
    assert 'data-fill="fwd_d3e1_mf"' in h and 'data-fill="fwd_d3e1"' not in h
    assert ("Original model with market filter (shadow): 3 days (16 Dec to 18 Dec) filled in on "
            "19 Dec 2026, in one go after a missed period; drawn lighter.") in h
    assert R["bfSeg"] == ["#f1f5f959", None], R["bfSeg"]
    assert R["bfBad"][1] == ["malformed", "a bad backfilled flag on 2026-12-16"], R["bfBad"]
    assert R["bfFalse"] == ["ok", "ok"]
    m = R["mFwd"]
    assert ("Original model: 3 days (16 Dec to 18 Dec) filled in on 19 Dec 2026, in one go after a "
            "missed period; drawn lighter.") in m, m[m.find("Forward from"):][:600]
    assert R["mSeg"] == ["#e7662459", None], R["mSeg"]
    assert R["mProb"] == "", "a log with back-filled rows was refused: %r" % R["mProb"]
    print("t9 forward-log rows marked backfilled: accepted (a non-boolean flag refused), figures unchanged, "
          "drawn lighter and named - 'filled in on 19 Dec 2026' - on the Growth card and the Model tab's "
          "Forward view OK")


def t6_wiring():
    page = io.open(PAGE, encoding="utf-8").read()
    flat = page.replace(" ", "").replace("\n", "")
    assert "c.live_model==='V19')?'V19':'D3E1'" in flat, "the mode is not exactly 'V19'"
    assert "BENCH_FWD.map(m=>m.key));" in flat and "['sim_crypto','sim_m1','sim_filter','sim_ks']" in page
    assert "{key:'fwd_d3e1',file:'d3e1_forward_log.json'" in flat
    assert "{key:'fwd_d3e1_mf',file:'d3e1_mf_forward_log.json'" in flat
    assert page.count("const FORWARD_START=") == 1, "one forward start for the page"
    assert "if(DATA){renderHeader();renderActions();}" in flat, "a bot-state load does not redraw the mode"
    assert "V19 dry run - not traded" in page
    for bad in ("V19 is approved", "approved to trade V19"):
        assert bad not in page
    print("t6 wiring: exact mode test, fixed line keys, the Model tab's forward start, redrawn on "
          "every bot-state load OK")


if __name__ == "__main__":
    R = _run()
    if R is None:
        print("t1-t5 node not on PATH - the page's script was NOT run")
    else:
        t1_header(R)
        t2_actions_d3e1(R)
        t3_actions_v19(R)
        t4_growth_lines(R)
        t5_switch(R)
        t5b_model_tab_words(R)
        t7_planned_orders_with_results(R)
        t8_loading_state(R)
        t9_backfilled_rows(R)
    t6_wiring()
    print("ALL V19 PAGE TESTS PASS" if R is not None else
          "ALL V19 PAGE TESTS EXCEPT THE PAGE SCRIPT (t1-t5: no node) - PARTIAL PASS")
