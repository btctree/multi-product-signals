#!/usr/bin/env python3
"""Golden tests: the dashboard in V19 trading mode (step 2) - header, Actions tab, Model tab.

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
  * Growth card: the same card in either mode. Since 21 Dec 2026 its model lines are three
    simulations from 20 Jul with the account's money (test_growth_card.py); the "Sim:" lines
    built from the bot's own D3+E1 buys, which ended at the switch to V19, and the "Original
    model" backtest + forward-log lines are gone, so nothing on it depends on the switch;
  * Model tab: its own V19, original-model and market-filter lines, back-filled forward-log
    rows drawn lighter and named.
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
    # the book's own field is target_cash_pct; the bad-sum book uses the contract's first name,
    # cash_pct, which the page still reads
    if bad_sum:
        b["cash_pct"] = 20.0
    else:
        b["target_cash_pct"] = 33.72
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
    or 1 Jan, so the chart has neither. The Model tab's curves (2 Nov - 29 Jan) and the
    market-filter forward log (16 Dec - 29 Jan), once as written and once with its first three
    days back-filled; and a growth_sim/1 file for the Growth card's D3+E1 line."""
    days = weekdays("2026-12-01", "2027-01-29")
    series, flows = [], [{"d": "2026-12-10", "amt": 5000, "note": "deposit"}]
    for i, d in enumerate(days):
        nl = 200000 * (1 + 0.001 * i + 0.004 * math.sin(i / 3.0)) + (5000 if d >= "2026-12-10" else 0)
        series.append({"d": d, "nl": round(nl), "exc": 0})
    spy = [[d, round(500 + 0.5 * i, 2)] for i, d in enumerate(days) if d not in ("2026-12-25", "2027-01-01")]
    mf = [(d, round(0.002 * math.cos(k), 6)) for k, d in enumerate(weekdays(FS, "2027-01-29"))
          if d not in ("2026-12-25", "2027-01-01")]

    def flog(model, rows):
        return {"schema": "forward_log/1", "model": model, "forward_start": FS, "method": "fixture",
                "rows": [{"date": d, "ret": r, "nav_run": 1e6, "history_moved_pct": 0.0,
                          "logged_utc": d + "T02:40:00Z", "run": "local"} for d, r in rows]}
    mfname = "D3+E1 with tie-break A and the 100-day market filter (original model with market filter)"
    mflog = flog(mfname, mf)
    # the market-filter log's first run, a few nights late: 16-18 Dec written in one go on 19 Dec
    bf = json.loads(json.dumps(mflog))
    for r in bf["rows"][:3]:
        r.update(backfilled=True, logged_utc="2026-12-19T02:40:00Z")

    def mcurve(model, rate, skip=()):
        """model_curve/1 from 2 Nov 2026 (before the account's first chart day) to 29 Jan 2027 -
        the nightly re-run goes on past the forward start; the page uses it only before it."""
        ds = [d for d in weekdays("2026-11-02", "2027-01-29") if d not in skip]
        return {"schema": "model_curve/1", "model": model, "engine": "fixture", "stock_list": "today's list",
                "start_date": ds[0], "start_capital_hkd": 200000, "generated_utc": "2027-01-30T02:40:00Z",
                "as_of_bar": ds[-1],
                "series": [[d, round(3.5e6 * math.exp(rate * i + 0.02 * math.sin(i / 5.0)), 2)]
                           for i, d in enumerate(ds)]}
    # the Growth card's D3+E1 line: a growth_sim/1 file from the account's first day here
    gs = {"schema": "growth_sim/1", "key": "d3e1", "model": "D3+E1", "start_date": "2026-07-20",
          "start_capital_hkd": 208327, "method": "fixture", "created_utc": "2026-12-22T02:40:00Z",
          "rows": [{"date": "2026-07-20", "nav": 208327}] + [{"date": d, "nav": round(208327 + 150.5 * i, 2)}
                                                             for i, d in enumerate(days, 1)],
          "last_run": {"history_moved_pct": 0.0, "note": ""}}
    return {"hist": {"series": series, "flows": flows}, "spy": spy, "gen": "2027-02-01T00:00:00Z",
            "mflog": mflog, "mflogBF": bf, "gs": gs,
            "curve": mcurve("D3+E1 with tie-break A (original model)", 0.0011, skip=("2026-12-09",)),
            "mfcurve": mcurve(mfname, 0.0007), "v19curve": mcurve("V19-Cap30-Live", 0.0009)}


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
            "hlfile": json.load(io.open(HEADLINE, encoding="utf-8")),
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
  // ---------------- Growth card: the same card whichever model the bot trades
  const G=CASES.growth, card=()=>document.querySelector('#bench-card').innerHTML;
  const ok=j=>({kind:'ok', j});
  const dsOf=()=>CHARTS.length?CHARTS[CHARTS.length-1].data.datasets:[];
  BENCH_WIN=0; BENCH_HIDE=new Set();
  BENCH={hist:G.hist, bench:{prices:G.spy, generated_at:G.gen}, others:[],
         models:BENCH_MODELS.map(m=>benchModelFile(m, m.id==='d3e1'?ok(G.gs):{kind:'notbuilt', status:404}))};
  BOT={config:{live_model:'D3E1', live_model_since:'2026-12-18'}}; LIVE_FILE=null; renderBench(); R.gD3=card();
  BOT={config:{live_model:'V19', live_model_since:'2026-12-18'}}; renderBench(); R.gV19=card();
  BOT={config:{live_model:'V19'}}; LIVE_FILE={live_model:'V19', switched_utc:'2026-12-16T02:26:00Z'};
  renderBench(); R.gV19file=card();
  BOT={config:{at:'2026-12-15 23:35 UTC'}}; renderBench(); R.gPend=card();
  BOT=null; LIVE_FILE=null;
  // the Model tab's words follow the mode too
  V19B=Object.assign({sim_nav_hkd:3529807.55, guards:{}, backtest:{cagr_pct:28.06, max_dd_pct:-13.91}}, CASES.book);
  MCURVES=[]; MLOGS=[]; CAL=null;
  BOT={config:{live_model:'D3E1'}, positions:[]}; renderModel(); R.mD3=document.querySelector('#v-model').innerHTML;
  BOT={config:{live_model:'V19'}, positions:[{symbol:'TBF', qty:200}]}; renderModel();
  R.mV19=document.querySelector('#v-model').innerHTML;
  BOT={config:{live_model:'V19'}, positions:[], v19:{mode:'live', method:'own account'}}; renderModel();
  R.mOwn=document.querySelector('#v-model').innerHTML;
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
  // ---------------- back-filled forward-log rows (the Model tab): accepted, drawn lighter, said
  BOT=null;
  R.bfBad=forwardLogProblem({...G.mflog, rows:[{...G.mflog.rows[0], backfilled:'yes'}].concat(G.mflog.rows.slice(1))}, 'D3+E1');
  R.bfFalse=forwardLogProblem({...G.mflog, rows:G.mflog.rows.map(r=>({...r, backfilled:false}))}, 'D3+E1');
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
  // ---------------- the switch file (16 Dec): V19 on the page before the bot's first V19 run
  const LF={live_model:'V19', switched_utc:'2026-12-16T02:26:00Z', first_trading_run_utc:'2026-12-16T23:35:00Z',
            rollback:'LIVE_MODEL = "D3E1" in execution/ib_bot.py'};
  DATA=CASES.data; ACT_BOOK={kind:'ok', j:CASES.book}; ACT_BOOK_AT=Date.now(); BOT_TRIED=true; LIVE_TRIED=true;
  const POS=[{symbol:'ACN',qty:6,stop:220.26},{symbol:'TMO',qty:2,stop:640.52},{symbol:'9843.T',qty:100,stop:3155.29}];
  BOT={config:{at:'2026-12-15 23:35 UTC'}, positions:POS, activity:[]}; LIVE_FILE=LF;   // today: no live_model yet
  renderHeader(); renderActions(); R.pNow={h:hdr(), a:act(), mode:liveModel(), pend:v19Pending()};
  // the bot's own word from a run AFTER the switch file: it wins
  BOT={config:{live_model:'D3E1', at:'2026-12-16 10:00 UTC'}, positions:[], activity:[], v19:CASES.plan};
  renderHeader(); renderActions(); R.pBotD3={h:hdr(), a:act(), mode:liveModel()};
  BOT={config:{at:'x'}, positions:[], activity:[], v19:CASES.plan}; renderActions(); R.pDry=act();
  BOT={config:{live_model:'V19'}, positions:[], activity:[], v19:Object.assign({},CASES.plan,{mode:'live',results:CASES.results})};
  renderActions(); R.pDone={a:act(), pend:v19Pending()};
  // the 10:00 UTC run in V19 mode: a stops-only pass, before V19's first evening run
  const XO={mode:'live', at:'2026-12-16 10:00 UTC', book_as_of:'2026-12-15', settled_close:'2026-12-16', stale:true,
    trading_nav_hkd:199317, skips:[], exits_only:'book stale; not the evening run - V19 orders go at 23:35 UTC only',
    stop_checks:[{symbol:'ACN',stop_from:'stored D3+E1 stop',stop:220.26,close:227.5,note:'above the stop'},
                 {symbol:'TMO',stop_from:'V19 book',stop:640.52,close:662.0,note:'above the stop'},
                 {symbol:'7832.T',stop_from:'V19 book',stop:6854.955,note:'market not settled - <TSE> bar not final'}],
    orders:[], results:[]};
  BOT={config:{live_model:'V19', at:'2026-12-16 10:00 UTC', live_model_since:'2026-12-16 10:00 UTC'},
       positions:POS, activity:[], v19:XO};
  renderHeader(); renderActions(); R.xo={a:act(), pend:v19Pending(), mode:liveModel(), h:hdr()};
  // a later day's 10:00 run, after the first evening: no switched-on line; a stop hit is sold
  BOT={config:{live_model:'V19', at:'2026-12-17 10:00 UTC', live_model_since:'2026-12-16 10:00 UTC'}, positions:POS,
    activity:[], v19:Object.assign({},XO,{at:'2026-12-17 10:00 UTC', settled_close:'2026-12-15', stale:false,
      exits_only:'not the evening run - V19 orders go at 23:35 UTC only',
      stop_checks:[{symbol:'TMO',stop_from:'V19 book',stop:640.52,close:630.1,note:'SELL'}],
      orders:[{symbol:'TMO',action:'SELL',qty:2,kind:'exit',px_local:630.1,ccy:'USD',
               reason:'stop 640.52 (V19 book): settled close 630.1 at or below it'}],
      results:[{symbol:'TMO',action:'SELL',qty:2,status:'sent',note:''}]})};
  renderActions(); R.xo2={a:act(), pend:v19Pending()};
  // the switch file committed after the bot's run wins; the bot's later run wins over it
  BOT={config:{live_model:'D3E1', at:'2026-12-15 23:35 UTC'}}; LIVE_FILE=LF; R.fileNewer=liveModel();
  BOT={config:{live_model:'D3E1', at:'2026-12-16 10:00 UTC'}}; R.botNewer=liveModel();
  BOT={config:{live_model:'V19', at:'2026-12-16 10:00 UTC'}};
  LIVE_FILE={...LF, live_model:'D3E1', switched_utc:'2026-12-17T09:00:00Z'}; R.rollback=liveModel();
  // holdings V19 runs, for the position cards: tagged V19, or carrying the V19 book's stop
  ACT_BOOK={kind:'ok', j:CASES.book}; LIVE_FILE=LF;
  BOT={config:{live_model:'V19', at:'2026-12-17 10:00 UTC'}, positions:[]};
  R.managed=[{symbol:'7832.T',stop:6854.955},{symbol:'ACN',stop:220.26},
             {symbol:'ACN',stop:220.26,model:'V19'}].map(v19Managed);
  // the bot's own stop checks say which stop each holding is on, and win over the book
  BOT={config:{live_model:'V19', at:'2026-12-17 10:00 UTC'}, positions:[], v19:{mode:'live', exits_only:'x',
    stop_checks:[{symbol:'7832.T', stop_from:'stored D3+E1 stop'}, {symbol:'ACN', stop_from:'V19 book'}]}};
  R.managedChk=[{symbol:'7832.T',stop:6854.955},{symbol:'ACN',stop:220.26}].map(v19Managed);
  BOT.v19.stop_checks=[{symbol:'7832.T', stop_from:'V19 book', stop:6854.955}, {symbol:'ACN', stop_from:'stored D3+E1 stop', stop:220.26}];
  R.stopOf=[{symbol:'ACN'},{symbol:'7832.T'}].map(v19StopOf);
  // a stop-check value that is not a list counts as none: no throw, the book decides
  R.badChecks=[{bad:1}, 'ACN', 7, null].map(v=>{ BOT.v19.stop_checks=v;
    try{ return [v19Managed({symbol:'7832.T',stop:1}), v19Managed({symbol:'ACN',stop:1}), v19StopOf({symbol:'7832.T'}),
                 v19StopChecksHTML(BOT.v19).includes('No bot-managed holding to check.')]; }
    catch(e){ return 'threw '+e.message; } });
  // the stops-only run that IS the 23:35 run: why, from the plan, and buys wait for a fresh book
  const EV={mode:'live', at:'2026-12-16 23:35 UTC', book_as_of:'2026-12-11', settled_close:'2026-12-15', stale:true,
    exits_only:'book stale', stop_checks:[], orders:[], results:[]};
  R.evStale=v19StopChecksHTML(EV);
  R.evRefused=v19StopChecksHTML({...EV, stale:false, refused:'the book names 3 tickers the bot cannot map',
    exits_only:'plan refused'});
  R.dayStale=v19StopChecksHTML({...EV, at:'2026-12-17 10:00 UTC', exits_only:'book stale; not the evening run - V19 orders go at 23:35 UTC only'});
  // switch file not loaded: the bot's own record of an evening V19 run ends the wait
  LIVE_FILE=null; ACT_BOOK={kind:'ok', j:CASES.book};
  const DAY={mode:'live', at:'2026-12-17 10:00 UTC', book_as_of:'2026-12-15', settled_close:'2026-12-16', stale:false,
    exits_only:'not the evening run - V19 orders go at 23:35 UTC only', stop_checks:[], orders:[], results:[]};
  const CFG={live_model:'V19', at:'2026-12-17 10:00 UTC', live_model_since:'2026-12-16 10:00 UTC'};
  const pendOf=(extra)=>{ BOT=Object.assign({config:CFG, positions:POS, activity:[], v19:DAY}, extra);
    renderActions(); const a=act(); return [v19Pending(), a.includes('V19 switched on'), a.includes('What the first')]; };
  R.noFile={
    nothing:pendOf({}),
    activity:pendOf({activity:[{time:'2026-12-16 23:36 UTC', action:'BUY', symbol:'TBF', reason:'V19 entry: book 26.3%'},
                               {time:'2026-12-17 10:01 UTC', action:'SELL', symbol:'TMO', reason:'V19 exit: stop'}]}),
    dayOnly:pendOf({activity:[{time:'2026-12-17 10:01 UTC', action:'SELL', symbol:'TMO', reason:'V19 exit: stop'}]}),
    tagged:pendOf({positions:POS.concat([{symbol:'TBF', qty:260, stop:0, model:'V19'}])}),
    since:pendOf({config:{...CFG, live_model_since:'2026-12-16 23:35 UTC'}}),
    eveningBlock:pendOf({v19:{...DAY, at:'2026-12-16 23:35 UTC', exits_only:'book stale', stale:true}})};
  // an original-model holding once the bot runs V19: no 60-day limit, V19's evening run sells it
  R.d3Meta=(()=>{ BOT={config:CFG, positions:POS, activity:[], v19:DAY};
    return [v19Managed({symbol:'ACN',stop:220.26}), liveModel(), botLiveModel()]; })();
  BOT={config:{live_model:'D3E1', at:'2026-12-17 10:00 UTC'}, positions:[]}; LIVE_FILE=null;
  R.managedD3=v19Managed({symbol:'7832.T',stop:6854.955});
  LIVE_FILE=null; LIVE_TRIED=false;
  globalThis.ROUTE=u=>Promise.resolve(u.includes('live_model.json')?resp(200,JSON.stringify(LF)):resp(404,''));
  BOT={config:{}, positions:[], activity:[]}; await loadLiveModel();
  R.pLoad={tried:LIVE_TRIED, mode:liveModel(), h:hdr(), file:!!LIVE_FILE};
  globalThis.ROUTE=u=>Promise.resolve(u.includes('live_model.json')?resp(200,'{"live_model":5}'):resp(404,''));
  LIVE_FILE=null; await loadLiveModel(); R.pBad={file:LIVE_FILE, mode:liveModel()};
  // V19's rules on the account's own money (20 Dec 2026): the 2015 model is the shadow
  const OWN={mode:'live', method:'own account', at:'2026-12-21 23:35 UTC', book_as_of:'2026-12-21',
    settled_close:'2026-12-21', stale:false, trading_nav_hkd:200250,
    orders:[{symbol:'AAA',action:'BUY',qty:12,kind:'entry',px_local:100,ccy:'USD',est_hkd:9336,reason:'entry signal D3-Brk'}],
    results:[{symbol:'AAA',action:'BUY',qty:12,status:'sent',note:''}],
    skips:[{symbol:'4502.T',reason:'signal E-Dip, but one lot (100) costs HK$32,924 and its slot is HK$9,932'}],
    own:{close:'2026-12-21', stocks:[{symbol:'NV<b>DA',qty:5,entry:180,stop:170.5,last:185,sessions:3,signal:'D3-Brk',selling:true}],
         funds:[{symbol:'TBF',qty:259},{symbol:'BIL',qty:19}],
         market:{stock_limit_pct:23.2,stocks_pct:4.5,defensive:true,rebalance:['the 15-session rebalance'],signals:1,slots_used:1}}};
  ACT_BOOK={kind:'ok', j:CASES.book}; LIVE_FILE=LF;
  BOT={config:{live_model:'V19', at:'2026-12-21 23:35 UTC', live_model_since:'2026-12-16 23:35 UTC'},
       positions:POS, activity:[], v19:OWN};
  renderActions();
  R.own={a:act(), pend:v19Pending(),
         managed:[{symbol:'NV<b>DA'},{symbol:'TBF',ccy:'USD'},{symbol:'COP',stop:128.085},{symbol:'7832.T',stop:6854.955}].map(v19Managed),
         chk:(()=>{ BOT.v19=Object.assign({},OWN,{stop_checks:[{symbol:'NV<b>DA',stop_from:'V19, this account',stop:170.5}]});
                    return v19StopOf({symbol:'NV<b>DA'}); })(),
         fund:(()=>{ BOT.v19=OWN; return [fundTargetHTML('TBF', true), fundTargetHTML('TBF', false)]; })()};
  BOT.v19={...OWN, own:null}; renderActions(); R.ownNone=act();
  // the headline when the build carries none: data/v19_headline.json read raw
  LIVE_FILE=LF; V19HL_RAW=null; V19HL_TRIED=false; DATA=Object.assign({},CASES.data,{headline_v19:null});
  globalThis.ROUTE=u=>Promise.resolve(u.includes('v19_headline.json')?resp(200,JSON.stringify(CASES.hlfile)):resp(404,''));
  renderHeader(); R.hRaw0=hdr(); await settle(); R.hRaw=hdr();
  DATA=CASES.data; LIVE_FILE=null; V19HL_RAW=null; V19HL_TRIED=false; BOT=null;
  // the Model tab draws the market-filter line as soon as its curve exists
  MODEL_VIEW='bt'; V19B=null; MLOGS=[];
  MCURVES=[G.v19curve, G.curve, G.mfcurve].map((c,i)=>Object.assign({}, MODEL_CURVES[i],
    {state:'ok', c:c, s:c.series, end:c.series[c.series.length-1][0]}));
  CHARTS.length=0; renderModel(); await settle();
  R.m3={labels:dsOf().map(d=>d.label), html:document.querySelector('#v-model').innerHTML};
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
    # after V19's first evening run (the bot's file says V19, no switch file): its own paper trades
    assert "V19's own next-open trades (its\n      backtest book)" in v and "close at or below its stop" in v
    assert "What the first\n    V19 run changes" not in v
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
    assert "Holdings at that close" in R["aLegacy"] and "carries no list of them" in R["aLegacy"]
    assert "not a target book file" in R["aNotBook"]
    assert "No V19 plan published yet" in R["aNoPlanV19"]
    print("t3 Actions in V19 mode: V19's orders and book first (queued trades, holdings by weight, "
          "cash), the D3+E1 cards after them as shadow with no BUY button; old, missing, odd books "
          "said so OK")


def t4_growth_card_in_either_mode(R):
    """The Growth card no longer has lines built from the bot's own D3+E1 buys, so nothing on it
    ends at the switch to V19: the card is the same, byte for byte, whichever model the bot
    trades, before its first V19 run and after."""
    d3 = R["gD3"]
    assert 'data-bk="gs_d3e1"' in d3 and "Models — simulated from 20 Jul" in d3, d3[:600]
    for k in ("gV19", "gV19file", "gPend"):
        assert R[k] == d3, "the Growth card changed with the live model (%s)" % k
    low = d3.lower()
    for gone in ("switch to v19", "original model", "sim:", "kill switch", "forward log", "backtest (today"):
        assert gone not in low, "%r is back on the Growth card" % gone
    assert R["rej"] == [], R["rej"]
    print("t4 the Growth card is the same in D3+E1 mode, in V19 mode, from the switch file and before "
          "the first V19 run: no switch rows, no Original model or Sim lines OK")


def t5b_model_tab_words(R):
    d, v = R["mD3"], R["mV19"]
    assert "Not live — nothing here has been traded." in d and "Before V19 can trade" in d
    assert "V19 dry run - not traded" in d and "sending nothing" in d and "V19 is the live model" not in d
    assert "Nothing below will be bought or sold." in d
    assert "V19 is the live model." in v and "Not live" not in v and "Before V19 can trade" not in v
    assert "Nothing below will be bought or sold." not in v and "orders for the next open are on the Actions tab" in v
    print("t5b the Model tab says which model is live: 'Not live' and the dry run in D3+E1 mode, "
          "'V19 is the live model' and no 'nothing will be bought' in V19 mode OK")


def t13_own_account_words(R):
    o = R["own"]
    a = o["a"]
    assert "on this account’s own money" in a and "sized from V19's target weights" not in a, a[:600]
    assert "V19 in this account" in a and "The 2015 model (shadow) - not copied" in a and "V19's book" not in a
    assert "the bot does not copy them" in a and "the bot\n    sizes each order from them" not in a
    assert "What the first" not in a and not o["pend"]
    assert "NV&lt;b&gt;DA" in a and "NV<b>DA" not in a, "a symbol from the file was not escaped"
    assert "cut-loss 170.50" in a or "cut-loss 170.5" in a, a[a.index("V19 in this account"):][:900]
    assert "SELLING" in a and "held 3 sessions" in a and "<b>TBF</b> 259" in a and "<b>BIL</b> 19" in a
    assert "up to\n      <b>23%</b>" in a or "<b>23%</b>" in a
    assert "fund rebalance: the 15-session rebalance" in a and "1 of 10 stock places used" in a
    assert "4502.T" in a and "HK$32,924" in a
    assert o["managed"] == [True, True, False, False], o["managed"]       # the 2015 book's names are not ours
    assert o["chk"] == 170.5, o["chk"]
    assert o["fund"][0].startswith("2015 model ") and "shadow, not copied" in o["fund"][1], o["fund"]
    assert "not published V19’s record for this account yet" in R["ownNone"]
    m = R["mOwn"]
    assert "on this account’s own money" in m and "<b>shadow</b>" in m and "no longer copies" in m
    print("t13 own-account mode: the orders, V19's record in this account, and the 2015 model "
          "named a shadow that is not copied - on Actions, the Model tab and the fund cards OK")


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
    assert R["bfBad"] == "a bad backfilled flag on 2026-12-16", R["bfBad"]
    assert R["bfFalse"] == ""
    m = R["mFwd"]
    assert ("Original model: 3 days (16 Dec to 18 Dec) filled in on 19 Dec 2026, in one go after a "
            "missed period; drawn lighter.") in m, m[m.find("Forward from"):][:600]
    assert R["mSeg"] == ["#a3e63559", None], R["mSeg"]
    assert R["mProb"] == "", "a log with back-filled rows was refused: %r" % R["mProb"]
    print("t9 forward-log rows marked backfilled: accepted (a non-boolean flag refused), drawn lighter and "
          "named - 'filled in on 19 Dec 2026' - on the Model tab's Forward view OK")


def t10_switched_before_the_bot_runs(R):
    """16 Dec 2026: V19 switched on at 02:26 UTC; the bot's file still had no live_model."""
    now = R["pNow"]
    assert now["mode"] == "V19" and now["pend"] is True, now
    for k, x in (("Win rate", "42.5%"), ("CAGR", "28.06%"), ("Max DD", "-13.91%"), ("Universe", "990 names")):
        assert '<div class="stat">%s<b>%s</b></div>' % (k, x) in now["h"]["stats"], now["h"]
    assert now["h"]["prod"] == "V19-Cap30-Live · 2026-12-16 · backtest on today's stock list"
    a = now["a"]
    line = ("V19 switched on 16 Dec 02:26 UTC - first V19 buys and sells at the 23:35 UTC run; until then "
            "the bot only checks stops.")
    assert a.count(line) == 1, a[:900]
    assert a.index("V19 signals") < a.index("V19 switched on") < a.index("V19's book") \
        < a.index("What the first\n    V19 run changes") < a.index("Holdings after the next open") \
        < a.index("Original model (shadow)") < a.index("sigSheet('NVDA')")
    # the switch in plain words, not V19's paper trades
    assert "V19 holds, you don't (the bot buys these): <b>TBF, USDU, 3042.HK, 7832.T</b>" in a
    assert "You hold, V19 doesn't (the bot sells these; anything you bought by hand\n    stays yours): <b>ACN, TMO, 9843.T</b>" in a
    assert "next-open trades" not in a and "Nothing queued" not in a
    assert "recordBuy" not in a and "Planned orders" not in a and "No V19 plan published yet" not in a
    # the bot's own word from a run after the switch file wins; the file wins when it is newer
    d = R["pBotD3"]
    assert d["mode"] == "D3E1" and d["h"]["prod"].startswith("D3+E1") and "V19 dry run - not traded" in d["a"]
    # a dry run published before the switch: shown as such, never as sent
    p = R["pDry"]
    assert "V19 switched on" in p and "Its last dry run" in p and "Orders it would send" in p
    assert "Planned orders" not in p and "→ SENT" not in p
    done = R["pDone"]
    assert done["pend"] is False and "V19 switched on" not in done["a"] and "Planned orders" in done["a"]
    L = R["pLoad"]
    assert L["tried"] and L["file"] and L["mode"] == "V19" and L["h"]["prod"].startswith("V19-Cap30-Live")
    assert R["pBad"]["file"] is None and R["pBad"]["mode"] == "D3E1", R["pBad"]
    # the headline straight from data/v19_headline.json when the build carries none
    assert R["hRaw0"]["stats"].count("<b>—</b>") == 4
    for x in ("42.5%", "28.06%", "-13.91%", "990 names"):
        assert x in R["hRaw"]["stats"], R["hRaw"]
    # the Model tab: V19, the original model and the market-filter line, as soon as their curves exist
    m = R["m3"]
    assert m["labels"] == ["V19", "Original model", "With market filter"], m["labels"]
    assert "Every line starts at HK$200,000" in m["html"] and "Original model with market filter" in m["html"]
    print("t10 switched before the bot's first V19 run: data/live_model.json makes the header V19's audited "
          "42.5% / 28.06% / -13.91% / 990 names and the Actions tab V19's book with one calm 'first trades "
          "at the 23:35 UTC run' line; the bot's own word wins once it has one; a dry run stays 'would "
          "send'; the headline falls back to the raw file; the Model tab draws the market-filter line OK")


def t12_stops_only_runs_and_the_newer_word(R):
    """16 Dec 10:00 UTC: the bot's catch-up run is a V19 run that only checks stops."""
    x = R["xo"]
    assert x["mode"] == "V19" and x["pend"] is True, "the switched-on line must stay until an evening run"
    a = x["a"]
    assert ("V19 switched on 16 Dec 02:26 UTC - first V19 buys and sells at the 23:35 UTC run; until then the bot "
            "only checks stops.") in a
    assert ("This run only\n    checked stops (2026-12-16 10:00 UTC): V19's buys and sells go at the 23:35 UTC run, "
            "once it has a fresh book.") in a
    assert "<b>ACN</b>: stop 220.26 (stored D3+E1 stop), settled close 227.5 — above the stop" in a
    assert "<b>TMO</b>: stop 640.52 (V19 book), settled close 662 — above the stop" in a
    assert "<b>7832.T</b>: stop 6854.96 (V19 book) — market not settled - &lt;TSE&gt; bar not final" in a
    assert "Stop sells this run\n    (0)" in a and "None: no stop was hit." in a and "Planned orders" not in a
    # the switch in plain words while V19 has not traded yet
    assert "What the first\n    V19 run changes" in a and "<b>ACN, TMO, 9843.T</b>" in a
    # the book is for the 15 Dec close and the bot counts 16 Dec settled: amber, now
    assert 'data-book-behind="1"' in a and "This book is for the 15 Dec close; the last settled\n    US close is 16 Dec." in a
    x2 = R["xo2"]
    assert x2["pend"] is False and "V19 switched on" not in x2["a"]
    b = x2["a"]
    assert "This run only\n    checked stops (2026-12-17 10:00 UTC)" in b and "at or below its stop: SELL" in b
    assert "Stop sells this run\n    (1)" in b and "1 sent." in b and "→ SENT</span>" in b
    assert "V19's own next-open trades" in b and "What the first" not in b and 'data-book-behind' not in b
    # the newer word: the switch file committed after the bot's run wins; a later run wins over it
    assert R["fileNewer"] == "V19" and R["botNewer"] == "D3E1" and R["rollback"] == "D3E1"
    # holdings V19 runs: tagged V19, or with a V19 stop (the bot's stop checks say so, else V19's
    # book carries a stop for it) - only while the bot itself runs V19
    assert R["managed"] == [True, False, True], R["managed"]
    assert R["managedChk"] == [False, True], R["managedChk"]
    assert R["managedD3"] is False
    page = io.open(PAGE, encoding="utf-8").read()
    flat = page.replace(" ", "").replace("\n", "")
    assert "constv19m=v19Managed(x._bp),v19s=v19m?v19StopOf(x._bp):null;" \
           "if(v19s!=null)x=Object.assign({},x,{stop:v19s});" \
           "conststop=(x.stop!=null&&isFinite(+x.stop)&&+x.stop>0)?+x.stop:null;" in flat
    # (review 2026-12-16: no 60-day limit, but V19's own 180-day exit is named)
    assert "if(v19m)meta.push('runbyV19:itscut-loss,no60-daylimit;V19sellsafter180tradingdays');" \
           "elseif(liveModel()==='V19'&&botLiveModel()==='V19')" \
           "meta.push('soldbyV19atitsnexteveningrunifV19doesnotholdit');" \
           "elseif(maxBars&&held!=null)meta.push(`held${held}ofmax${maxBars}tradingdays`);" in flat
    assert R["stopOf"] == [None, 6854.955], R["stopOf"]
    # a stop-check value that is not a list: treated as none (the book decides), never a throw
    assert R["badChecks"] == [[True, False, None, True]] * 4, R["badChecks"]
    # the 23:35 run itself only checked stops: the plan's reason, and buys wait for a fresh book
    assert "checked stops (2026-12-16 23:35 UTC): stale book for the 11 Dec close - V19’s buys wait for a fresh book." \
        in R["evStale"] and "go at the 23:35 UTC run" not in R["evStale"], R["evStale"]
    assert ("checked stops (2026-12-16 23:35 UTC): the plan was refused: the book names 3 tickers the bot cannot "
            "map - V19’s buys wait for a fresh book.") in R["evRefused"] and "23:35 UTC run" not in R["evRefused"]
    assert "checked stops (2026-12-17 10:00 UTC): V19's buys and sells go at the 23:35 UTC run, once it has a fresh " \
           "book." in R["dayStale"]
    # no switch file: only the bot's own record of an evening V19 run ends the wait - a later
    # 10:00 stops-only run never brings back the waiting line and the switch list
    nf = R["noFile"]
    assert nf["nothing"] == [True, True, True], nf
    assert nf["dayOnly"] == [True, True, True], "a 10:00 stop sell is not an evening run"
    for k in ("activity", "tagged", "since", "eveningBlock"):
        assert nf[k] == [False, False, False], (k, nf[k])
    # an original-model holding while the bot runs V19: no "max 60 trading days"
    assert R["d3Meta"] == [False, "V19", "V19"], R["d3Meta"]
    assert "elseif(liveModel()==='V19'&&botLiveModel()==='V19')" \
           "meta.push('soldbyV19atitsnexteveningrunifV19doesnotholdit');" \
           "elseif(maxBars&&held!=null)" in flat
    assert "Cut-loss${x.stopPending?'·handedtobot':v19m?'·V19':''}" in flat
    # the model colours: the same on the Growth card and the Model tab, and none of the card's
    # other lines (account green, S&P grey, Dow amber, Nasdaq blue)
    import re
    gs = dict(re.findall(r"\{key:'gs_[a-z0-9_]+', id:'([a-z0-9_]+)', file:'growth_sim_[a-z0-9_]+\.json', "
                         r"name:'[^']*',\s*color:'(#[0-9a-f]{6})'\}", page))
    mc = dict(re.findall(r"color:'(#[0-9a-f]{6})', file:'(d3e1[a-z_]*)_shadow_curve\.json'", page))
    assert gs == {"v19": "#338ced", "d3e1": "#a3e635", "d3e1_mf": "#f43f5e", "e": "#c084fc"}, gs
    assert mc == {"#a3e635": "d3e1", "#f43f5e": "d3e1_mf"}, mc
    assert "short:'V19', color:'#338ced'" in page
    others = {"#29d086", "#93a4c0", "#ffc14d", "#4d9bff"}
    for k in ("color:'#29d086'", "color:'#93a4c0'", "color:'#ffc14d'", "color:'#4d9bff'"):
        assert k in page, k
    assert not (set(gs.values()) & others) and len(set(gs.values())) == 4
    # narrow phones: the header's four boxes wrap to two rows instead of a sideways swipe
    assert "@media(max-width:380px){.stats{flex-wrap:wrap;overflow-x:visible}" in flat
    print("t12 the 10:00 UTC stops-only run: its checks with results, 'V19's buys and sells go at the 23:35 UTC "
          "run', the switched-on line kept until an evening run, the switch in plain words, an amber book "
          "behind the settled close; a stop hit sold; the newer of bot and file wins; V19-run holdings keep "
          "V19's stop and no 60-day limit; the header wraps at 320 px OK")


def t6_wiring():
    page = io.open(PAGE, encoding="utf-8").read()
    flat = page.replace(" ", "").replace("\n", "")
    # exactly "V19" is V19, from the bot's word and from the switch file alike
    assert "constw=fileNewer?f:b;returnw==='V19'?'V19':'D3E1';" in flat, "the mode is not exactly 'V19'"
    assert "if(f!==null)returnf==='V19'?'V19':'D3E1';" in flat, "the switch file's mode is not exactly 'V19'"
    assert "BENCH_MODELS.map(m=>m.key));" in flat and "'sim_filter'" not in page and "BENCH_FWD" not in page
    assert "{key:'gs_d3e1',id:'d3e1',file:'growth_sim_d3e1.json'" in flat
    assert "{key:'gs_d3e1_mf',id:'d3e1_mf',file:'growth_sim_d3e1_mf.json'" in flat
    assert page.count("const FORWARD_START=") == 1, "one forward start for the page"
    assert "if(DATA){renderHeader();renderActions();}" in flat, "a bot-state load does not redraw the mode"
    assert "V19 dry run - not traded" in page
    for bad in ("V19 is approved", "approved to trade V19"):
        assert bad not in page
    print("t6 wiring: exact mode test, fixed line keys, the Model tab's forward start, redrawn on "
          "every bot-state load OK")


def t11_switch_file_matches_the_bot():
    """data/live_model.json says what execution/ib_bot.py's LIVE_MODEL line says - so the page can
    never show one model while the bot trades the other. A switch or a rollback changes both."""
    import re
    from datetime import datetime
    f = json.load(io.open(os.path.join(ROOT, "data", "live_model.json"), encoding="utf-8"))
    src = io.open(os.path.join(HERE, "ib_bot.py"), encoding="utf-8").read()
    m = re.findall(r'^LIVE_MODEL\s*=\s*"([^"]*)"', src, re.M)
    assert len(m) == 1, "execution/ib_bot.py must set LIVE_MODEL once at the top level: %r" % m
    assert f["live_model"] == m[0], ("data/live_model.json says %r, execution/ib_bot.py LIVE_MODEL = %r"
                                     % (f["live_model"], m[0]))
    assert set(f) == {"live_model", "switched_utc", "first_trading_run_utc", "rollback"}, sorted(f)
    for k in ("switched_utc", "first_trading_run_utc"):
        datetime.strptime(f[k], "%Y-%m-%dT%H:%M:%SZ")
    assert f["switched_utc"] <= f["first_trading_run_utc"]
    assert "LIVE_MODEL" in f["rollback"] and "execution/ib_bot.py" in f["rollback"]
    page = io.open(PAGE, encoding="utf-8").read()
    assert "data/live_model.json'" in page and "loadLiveModel();" in page
    print("t11 data/live_model.json (%s, switched %s) matches execution/ib_bot.py LIVE_MODEL OK"
          % (f["live_model"], f["switched_utc"]))


if __name__ == "__main__":
    R = _run()
    if R is None:
        print("t1-t13 node not on PATH - the page's script was NOT run")
    else:
        t1_header(R)
        t2_actions_d3e1(R)
        t3_actions_v19(R)
        t4_growth_card_in_either_mode(R)
        t5b_model_tab_words(R)
        t7_planned_orders_with_results(R)
        t8_loading_state(R)
        t9_backfilled_rows(R)
        t10_switched_before_the_bot_runs(R)
        t12_stops_only_runs_and_the_newer_word(R)
        t13_own_account_words(R)
    t6_wiring()
    t11_switch_file_matches_the_bot()
    print("ALL V19 PAGE TESTS PASS" if R is not None else
          "ALL V19 PAGE TESTS EXCEPT THE PAGE SCRIPT (t1-t13: no node) - PARTIAL PASS")
