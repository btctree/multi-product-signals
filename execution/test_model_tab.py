#!/usr/bin/env python3
"""Golden tests: the dashboard's Model tab (tab 6) and the standalone docs/v19.html.

Run from this directory:  python test_model_tab.py

Review C of 2026-12-15 found the Model tab drawing a V19 line that never updated after
11 Dec (built by hand from a Windows-only file), a "Same window" table whose two sides used
different dates, the real account labelled "D3+E1" over months of the old model E, and V19
called "approved" with no owner approval on record. Step 1 replaced the chart with two nightly
curves (model_curve/1), V19 and the original model (D3+E1 with tie-break A), read raw like the
target book. Review R2 then found the Forward view rebasing tonight's full re-run, which can
rewrite its own past (V19 re-runs on re-adjusted prices); the fix round draws Forward from an
add-only log per model (forward_log/1) instead.

What must stay true:
  * a curve or log that is not JSON, of another schema, model or forward start, or with a bad
    row draws nothing and says so in red; "not built yet" (404), "rate-limited, try again"
    (429) and "could not be fetched" are told apart; one more than 3 weekdays behind its peer
    (or its own curve, or the book), or more than 6 whole days old, "stopped updating": drawn
    dashed, faded and named STALE, and left out of the comparison with the account;
  * both forward logs missing at launch is calm: "No forward data yet", no error card;
  * Backtest view: HK$ on a log scale, one point a week, labelled a backtest on today's list
    that neither model could have achieved; that warning stays wherever a backtest CAGR shows;
  * Forward view: 100 x product(1 + ret) from the logs only, a date one log lacks keeps its
    last value, and moving the curve's past changes nothing there; the newest
    history_moved_pct is shown in red above 1%;
  * the account comparison starts on 27 Oct 2026 and is split at FORWARD_START: before it the
    model rows are marked backtests on today's list, from it they are the frozen logs, each on
    the SAME dates as the account;
  * Year by year, at the foot of the tab: a total and every calendar year per model, switched
    between return, Sharpe and Calmar; worked out from the curves, so the newest year moves with
    each nightly build and a new year opens on its first trading day; a model that had not
    started says so, a ratio needs 20 daily returns, and the today's-list warning is always there;
  * V19's backtest line is data/v19_fixed_curve.json, written once, plus the logged days: no
    nightly re-run moves its past, here or in the table;
  * a throw anywhere while loading or drawing gives a red card with Retry and an unloaded tab;
  * nothing calls V19 approved; docs/v19.html's live line is named by what ran; the builder's
    fixes are safe to run twice, write nothing when they refuse, and hold no private path.
Like test_growth_card.py, the page's own script runs under node (stub DOM, stub fetch, a fake
Chart that records its config); an unhandled rejection during the tests fails them. Set
MPS_NODE when node is not on the PATH. Without node the script checks are skipped and say so;
the text and builder checks run everywhere.
"""
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import tempfile
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "docs", "index.html")
V19_PAGE = os.path.join(ROOT, "docs", "v19.html")
V19_MODELS = os.path.join(ROOT, "docs", "v19_models.json")
TEMPLATE = os.path.join(ROOT, "engine", "v19_dashboard_template.html")
BUILDER = os.path.join(ROOT, "engine", "build_v19_dashboard.py")

V19_NAME = "V19-Cap30-Live"
D3E1_NAME = "D3+E1 with tie-break A (original model)"
MF_NAME = "D3+E1 with tie-break A and the 100-day market filter (original model with market filter)"
FS = "2026-12-16"
V19_FIXED_SHA256 = "320e01ca3be95e0a8230751c2d9c5c7bf84771512dce5a4d53048472d09a0352"


# ------------------------------------------------------------------ fixtures --
def weekdays(a, b, skip=()):
    d, z, out = date.fromisoformat(a), date.fromisoformat(b), []
    while d <= z:
        s = d.isoformat()
        if d.weekday() < 5 and s not in skip:
            out.append(s)
        d += timedelta(days=1)
    return out


def curve(model, days, rate, wobble, scale_before=None):
    """A model_curve/1 file: HK$200,000 on the first day, a smooth, wavy climb after.
    scale_before=(day, k): every value before `day` times k (a re-run that moved its past)."""
    ser = [[d, round(200000.0 * math.exp(rate * i + wobble * math.sin(i / 9.0)), 2)]
           for i, d in enumerate(days)]
    ser[0][1] = 200000.0
    if scale_before:
        ser = [[d, round(v * scale_before[1], 2) if d < scale_before[0] else v] for d, v in ser]
    return {"schema": "model_curve/1", "model": model, "engine": "fixture <b>engine</b>",
            "stock_list": "today's list, 990 tickers", "start_date": days[0],
            "start_capital_hkd": 200000, "generated_utc": "2026-12-15T02:40:00Z",
            "as_of_bar": days[-1], "series": ser}


def flog(model, rows, start=FS):
    """A forward_log/1 file; rows are (date, ret, history_moved_pct)."""
    return {"schema": "forward_log/1", "model": model, "forward_start": start,
            "method": "fixture", "rows": [{"date": d, "ret": r, "nav_run": 1000000.0,
                                           "history_moved_pct": m, "logged_utc": d + "T02:40:00Z",
                                           "run": "local"} for d, r, m in rows]}


def real_history(until="2026-12-15"):
    """Daily NetLiq rows from 20 Oct (before D3+E1 with A), weekends included, no row on
    15 Nov, a deposit on 8 Nov and a withdrawal on 15 Nov (counts on the 16th)."""
    rows, d, i = [], date(2026, 10, 20), 0
    while d <= date.fromisoformat(until):
        s = d.isoformat()
        nl = 210000 + 180 * i + 2500 * math.sin(i / 4.0)
        if s >= "2026-11-08":
            nl += 10000
        if s >= "2026-11-16":
            nl -= 5000
        if s != "2026-11-15":
            rows.append({"d": s, "nl": round(nl), "exc": (3000 if s in ("2026-11-03", "2026-12-01") else 0)})
        d += timedelta(days=1)
        i += 1
    return {"series": rows, "flows": [{"d": "2026-11-08", "amt": 10000, "note": "deposit"},
                                      {"d": "2026-11-15", "amt": -5000, "note": "withdrawal"},
                                      {"d": "2026-10-22", "amt": 7000, "note": "before the window"}]}


def real_pct(h, a, z):
    """The page's realReturnPct rule: flows between two rows come off the later day's return."""
    s = [r for r in h["series"] if a <= r["d"] <= z]
    eq, prev = 1.0, s[0]["nl"] - s[0].get("exc", 0)
    for k in range(1, len(s)):
        cur = s[k]["nl"] - s[k].get("exc", 0)
        fl = sum(f["amt"] for f in h["flows"] if s[k - 1]["d"] < f["d"] <= s[k]["d"])
        eq *= (cur - fl) / prev
        prev = cur
    return (eq - 1) * 100


def week_key(d):
    return (date.fromisoformat(d).toordinal() - 1) // 7   # ordinal 1 is a Monday


V19_ROWS = [("2026-12-16", 0.004, 0.0), ("2026-12-17", -0.012, 0.3), ("2026-12-18", 0.021, 2.5)]
D3_ROWS = [("2026-12-16", -0.003, 0.0), ("2026-12-18", 0.008, -0.4)]      # no 17 Dec row


def yearly_curves():
    """Curves for the year-by-year table: V19 in cash until 16 Feb 2016 (as the real one was),
    the original model falling through 2022, and the same two run on into January 2027."""
    def go(model, until):
        days, v, ser = weekdays("2015-05-04", until), 200000.0, []
        for i, d in enumerate(days):
            if i and not (model == V19_NAME and d < "2016-02-16"):
                # 2022 falls for both originals, the filter's least; the best changes from year to
                # year and the filter's total passes +1,000%
                odd = int(d[:4]) % 2
                drift = {V19_NAME: 0.0007, D3E1_NAME: -0.0007 if d[:4] == "2022" else 0.0005 if odd else 0.0009,
                         MF_NAME: -0.0002 if d[:4] == "2022" else 0.0016 if odd else 0.0006}[model]
                v *= 1 + drift + 0.008 * math.sin(i * 1.7)
            ser.append([d, round(v, 2)])
        return dict(curve(model, days, 0.0, 0.0), series=ser, as_of_bar=days[-1])
    return {"v19": go(V19_NAME, "2026-12-17"), "d3": go(D3E1_NAME, "2026-12-17"),
            "v19n": go(V19_NAME, "2027-01-04"), "d3n": go(D3E1_NAME, "2026-12-31"),
            "v19feb": go(V19_NAME, "2027-02-12"), "d3feb": go(D3E1_NAME, "2027-02-12"),
            "d19": go(D3E1_NAME, "2027-01-27"), "d20": go(D3E1_NAME, "2027-01-28"),
            "mf": go(MF_NAME, "2026-12-17")}


def yearly_ref(series):
    """{year or 'Total': (return %, Sharpe or None, Calmar or None, CAGR % or None)}, written
    apart from the page: last value of the year before to last of the year; (mean - 3%/252) /
    sample sd x sqrt(252); return / worst fall; the total's Calmar on growth a year."""
    def one(v, cagr=None):
        r = [b / a - 1 for a, b in zip(v, v[1:])]
        pk, dd = v[0], 0.0
        for x in v:
            pk = max(pk, x)
            dd = min(dd, x / pk - 1)
        sd = statistics.stdev(r) if len(r) > 1 else 0.0
        ok = len(r) >= 20
        ret = v[-1] / v[0] - 1
        return (ret * 100, (statistics.mean(r) - 0.03 / 252) / sd * math.sqrt(252) if ok and sd > 1e-12 else None,
                (ret if cagr is None else cagr) / -dd if ok and dd < 0 else None,
                None if cagr is None else cagr * 100)
    out, prev = {}, None
    for y in sorted({d[:4] for d, _ in series}):
        v = [x for d, x in series if d[:4] == y]
        out[y] = one(([prev] if prev is not None else []) + v)
        prev = v[-1]
    v = [x for _, x in series]
    yrs = (date.fromisoformat(series[-1][0]) - date.fromisoformat(series[0][0])).days / 365.25
    out["Total"] = one(v, (v[-1] / v[0]) ** (1 / yrs) - 1)
    return out


def build_cases():
    full = weekdays("2015-05-04", "2026-12-11")
    v19 = curve(V19_NAME, full, 0.00095, 0.03)
    d3 = curve(D3E1_NAME, weekdays("2015-05-04", "2026-12-11", skip=("2026-11-26",)), 0.0006, 0.05)
    fwd_days = weekdays("2015-05-04", "2026-12-18")
    v19f = curve(V19_NAME, fwd_days, 0.00095, 0.03)
    v19moved = curve(V19_NAME, fwd_days, 0.00095, 0.03, scale_before=("2026-12-17", 0.8))
    d3f = curve(D3E1_NAME, fwd_days, 0.0006, 0.05)
    v19old = curve(V19_NAME, weekdays("2015-05-04", "2026-12-04"), 0.00095, 0.03)
    d3to22 = curve(D3E1_NAME, weekdays("2015-05-04", "2026-12-22"), 0.0006, 0.05)

    def short(model, a, b):
        return curve(model, weekdays(a, b), 0.001, 0.0)

    good = json.dumps(short(V19_NAME, "2026-11-02", "2026-11-20"))
    bad = lambda **kw: json.dumps(dict(short(V19_NAME, "2026-11-02", "2026-11-06"), **kw))
    s = short(V19_NAME, "2026-11-02", "2026-11-06")["series"]
    load = [
        ["ok", 200, good],
        ["http404", 404, ""],
        ["http429", 429, ""],
        ["http503", 503, ""],
        ["offline", 0, None],
        ["notjson", 200, "{not json"],
        ["nullbody", 200, "null"],
        ["schema", 200, bad(schema="model_curve/0")],
        ["othermodel", 200, bad(model=D3E1_NAME)],
        ["nocapital", 200, bad(start_capital_hkd=0)],
        ["onepoint", 200, bad(series=s[:1])],
        ["strvalue", 200, bad(series=[s[0], [s[1][0], "201000"]] + s[2:])],
        ["zerovalue", 200, bad(series=s[:2] + [[s[2][0], 0]] + s[3:])],
        ["nullvalue", 200, bad(series=s[:2] + [[s[2][0], None]] + s[3:])],
        ["baddate", 200, bad(series=s[:1] + [["2026/11/03", 1.0]] + s[2:])],
        ["unordered", 200, bad(series=[s[1], s[0]] + s[2:])],
        ["duplicate", 200, bad(series=[s[0], s[0]] + s[1:])],
    ]
    lg = lambda **kw: json.dumps(dict(flog(V19_NAME, V19_ROWS), **kw))
    r = flog(V19_NAME, V19_ROWS)["rows"]
    logload = [
        ["ok", 200, lg()],
        ["empty", 200, lg(rows=[])],
        ["http404", 404, ""],
        ["http429", 429, ""],
        ["notjson", 200, "[1,"],
        ["schema", 200, lg(schema="forward_log/0")],
        ["othermodel", 200, lg(model=D3E1_NAME)],
        ["otherstart", 200, lg(forward_start="2026-12-17")],
        ["norows", 200, lg(rows=None)],
        ["early", 200, lg(rows=[dict(r[0], date="2026-12-15")] + r)],
        ["unordered", 200, lg(rows=[r[1], r[0], r[2]])],
        ["duplicate", 200, lg(rows=[r[0], r[0], r[1]])],
        ["bigret", 200, lg(rows=r[:2] + [dict(r[2], ret=0.6)])],
        ["strret", 200, lg(rows=r[:2] + [dict(r[2], ret="0.01")])],
        ["nomoved", 200, lg(rows=r[:2] + [{k: v for k, v in r[2].items() if k != "history_moved_pct"}])],
    ]
    # [name, v19 file or None, d3e1 file or None, book as_of or None, now]
    judge = [
        ["lag4", short(V19_NAME, "2026-11-02", "2026-12-07"), short(D3E1_NAME, "2026-11-02", "2026-12-11"),
         None, "2026-12-11T12:00:00Z"],
        ["lag3", short(V19_NAME, "2026-11-02", "2026-12-08"), short(D3E1_NAME, "2026-11-02", "2026-12-11"),
         None, "2026-12-11T12:00:00Z"],
        ["book", short(V19_NAME, "2026-11-02", "2026-12-07"), None, "2026-12-11", "2026-12-11T12:00:00Z"],
        ["bookok", short(V19_NAME, "2026-11-02", "2026-12-08"), None, "2026-12-11", "2026-12-11T12:00:00Z"],
        ["old", short(V19_NAME, "2026-11-02", "2026-12-04"), short(D3E1_NAME, "2026-11-02", "2026-12-04"),
         "2026-12-04", "2026-12-11T12:00:00Z"],
        ["sixpointfive", short(V19_NAME, "2026-11-02", "2026-12-04"), short(D3E1_NAME, "2026-11-02", "2026-12-04"),
         "2026-12-04", "2026-12-10T12:00:00Z"],
        ["fresh", short(V19_NAME, "2026-11-02", "2026-12-11"), short(D3E1_NAME, "2026-11-02", "2026-12-10"),
         "2026-12-11", "2026-12-14T12:00:00Z"],
    ]
    book = json.load(io.open(os.path.join(ROOT, "data", "v19_target_book.json"), encoding="utf-8"))
    book["as_of_bar"] = "2026-12-11"
    return {"now": "2026-12-15T12:00:00Z", "load": load, "logload": logload, "judge": judge,
            "book": book, "v19": v19, "d3": d3, "v19f": v19f, "v19moved": v19moved, "d3f": d3f,
            "v19old": v19old, "d3to22": d3to22, "hist": real_history(),
            "hist18": real_history("2026-12-18"),
            "v19log": flog(V19_NAME, V19_ROWS), "d3log": flog(D3E1_NAME, D3_ROWS),
            "v19log1": flog(V19_NAME, V19_ROWS[:1]), "d3log1": flog(D3E1_NAME, D3_ROWS[:1]),
            "yr": yearly_curves(),
            "d3log22": flog(D3E1_NAME, D3_ROWS + [("2026-12-21", 0.001, 0.1), ("2026-12-22", 0.002, 0.1)])}


# ------------------------------------------------------- the page's own script --
_HARNESS = r"""
const fs=require('fs'), vm=require('vm');
const [pagePath, casesPath, v19Path]=process.argv.slice(2);
const REJ=[];
let MAIN=null;
// boot() runs against stubs and may reject; once the tests start, any rejection fails them
process.on('unhandledRejection',e=>{ if(MAIN&&MAIN.__testing) REJ.push(String(e&&e.stack||e)); });
function boot(path){
  const html=fs.readFileSync(path,'utf8');
  const src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const els={};
  const fake=()=>({innerHTML:'',textContent:'',style:{},dataset:{},
    classList:{add(){},remove(){},contains(){return false}},
    addEventListener(){},setAttribute(){},getAttribute(){return null},remove(){},
    appendChild(){},querySelector(){return null},querySelectorAll(){return []},
    closest(){return null},parentElement:null,getContext(){return null}});
  const ctx={console:{log(){},warn(){},error(){},info(){}}, setTimeout, clearTimeout,
    setInterval(){}, clearInterval(){},
    document:{querySelector:s=>(els[s]=els[s]||fake()), querySelectorAll:()=>[],
      getElementById:id=>(els['#'+id]=els['#'+id]||fake()), createElement:()=>fake(),
      body:fake(), head:fake()},
    localStorage:{getItem:()=>null, setItem(){}},
    addEventListener(){}, location:{reload(){}}, scrollY:0, alert(){}, confirm:()=>false,
    prompt:()=>null, navigator:{}, open(){}, CHARTS:[]};
  ctx.window=ctx;
  // a fake Chart.js: loadChartLib sees it, and every chart's config is kept
  ctx.Chart=class{ constructor(cv,cfg){ ctx.CHARTS.push(cfg); } destroy(){} };
  ctx.fetch=(u,o)=>ctx.ROUTE?ctx.ROUTE(String(u),o)
    :Promise.resolve({ok:false,status:404,json:async()=>({}),text:async()=>''});
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  return ctx;
}
const ctx=boot(pagePath); MAIN=ctx;
ctx.CASES=JSON.parse(fs.readFileSync(casesPath,'utf8'));
const test=String.raw`(async()=>{
  const R={};
  const resp=(st,body)=>({ok:st>=200&&st<300,status:st,
    json:async()=>JSON.parse(body),text:async()=>body});
  const tick=()=>new Promise(r=>setTimeout(r,0));
  const settle=async()=>{ for(let i=0;i<8;i++) await tick(); };
  await settle();                                   // boot() against the stubs
  globalThis.__testing=true;
  const NOW=Date.parse(CASES.now); Date.now=()=>NOW;
  R.consts={fs:FORWARD_START, real:REAL_D3E1A_FROM, lag:CURVE_LAG_WEEKDAYS, old:MODEL_OLD_DAYS,
            red:HISTORY_MOVED_RED, raw:V19_RAW, book:V19_BOOK_URL,
            files:MODEL_CURVES.map(m=>[m.file,m.logFile])};
  // 1. the loaders
  const serve=(st,body)=>{ globalThis.ROUTE=u=>body===null?Promise.reject(new Error('offline'))
    :Promise.resolve(resp(st,body)); };
  R.load={};
  for(const [name,st,body] of CASES.load){ serve(st,body);
    const c=await fetchModelCurve(MODEL_CURVES[0]);
    R.load[name]={state:c.state, kind:c.kind||null, why:c.why||'', end:c.end||null, n:c.s?c.s.length:0}; }
  R.logload={};
  for(const [name,st,body] of CASES.logload){ serve(st,body);
    const l=await fetchForwardLog(MODEL_CURVES[0]);
    R.logload[name]={state:l.state, why:l.why||'', n:l.rows.length, last:l.last||null}; }
  const seen=[]; globalThis.ROUTE=u=>{ seen.push(u); return Promise.resolve(resp(404,'')); };
  await fetchModelCurve(MODEL_CURVES[0]); await fetchModelCurve(MODEL_CURVES[1]);
  await fetchForwardLog(MODEL_CURVES[0]); await fetchForwardLog(MODEL_CURVES[1]); R.seen=seen;
  // 2. stale against the peer, the book and the clock
  const mk=(i,c)=>c?Object.assign({},MODEL_CURVES[i],{state:'ok',c,s:c.series,end:c.series[c.series.length-1][0]})
    :Object.assign({},MODEL_CURVES[i],{state:'missing',kind:'notbuilt',why:'not built yet (HTTP 404): the nightly job has not published it'});
  const ml=(i,j)=>j?Object.assign({},MODEL_CURVES[i],{state:'ok',j,rows:j.rows,last:j.rows.length?j.rows[j.rows.length-1].date:null})
    :Object.assign({},MODEL_CURVES[i],{state:'none',rows:[],why:'not built yet (HTTP 404)'});
  R.judge={};
  for(const [name,a,b,book,now] of CASES.judge){
    const cs=judgeCurves([mk(0,a),mk(1,b)],book?{as_of_bar:book}:null,Date.parse(now));
    R.judge[name]=cs.map(c=>({state:c.state,why:c.why||'',old:c.old||0}));
  }
  R.wd=[weekdaysAfter('2026-12-04','2026-12-07'),weekdaysAfter('2026-12-07','2026-12-04'),
        weekdaysAfter('2026-12-11','2026-12-11'),weekdaysAfter('2026-12-01','2026-12-15')];
  // 3. render: every state, both views
  const render=async(cs,ls,book,view,cal,bf)=>{ V19B=book; V19BF=bf||(book?{kind:'ok'}:{kind:'notbuilt',status:404});
    MCURVES=cs; MLOGS=ls; MODEL_VIEW=view; CAL=cal||null;
    CHARTS.length=0; renderModel(); await settle();
    const cfg=CHARTS[CHARTS.length-1]||null;
    const out={html:document.querySelector('#v-model').innerHTML, view:MODEL_VIEW, chart:null};
    if(cfg){ const y=cfg.options.scales.y, x=cfg.options.scales.x;
      out.chart={ylog:y.type==='logarithmic', labels:cfg.data.labels,
        sets:cfg.data.datasets.map(d=>({label:d.label,dash:d.borderDash,color:d.borderColor,data:d.data})),
        yt:y.type==='logarithmic'?[200000,300000,1e6,2e6,5e6,1.2e7].map(v=>y.ticks.callback(v)):null,
        ladder:y.type==='logarithmic'?(()=>{ const ax={min:200000,max:4.1e6}; y.afterBuildTicks(ax);
          return ax.ticks.map(t=>t.value); })():null,
        xt:[0,1].map(i=>x.ticks.callback(i))}; }
    return out; };
  const B=CASES.book, H=CASES.hist, J=(c,b,now)=>judgeCurves([mk(0,c),mk(1,b)],B,Date.parse(now||CASES.now));
  const L=(a,b,cs,now)=>judgeLogs([ml(0,a),ml(1,b)],cs,Date.parse(now||CASES.now));
  const none=cs=>L(null,null,cs);
  let cs=J(CASES.v19,CASES.d3);
  R.bt=await render(cs,none(cs),B,null,H);
  R.btFwd=await render(cs,none(cs),B,'fwd',H);
  const N18='2026-12-18T12:00:00Z';
  cs=J(CASES.v19f,CASES.d3f,N18);
  R.fwd=await render(cs,L(CASES.v19log,CASES.d3log,cs,N18),B,null,CASES.hist18);
  // the same logs, V19's past moved 0.8x by tonight's re-run: Forward must not move
  const csm=J(CASES.v19moved,CASES.d3f,N18);
  R.fwdMoved=await render(csm,L(CASES.v19log,CASES.d3log,csm,N18),B,'fwd',CASES.hist18);
  R.fwdBt=await render(cs,L(CASES.v19log,CASES.d3log,cs,N18),B,'bt',CASES.hist18);
  R.fwdNoAcct=await render(cs,L(CASES.v19log,CASES.d3log,cs,N18),B,'fwd',H);   // account ends 15 Dec
  R.one=await render(cs,L(CASES.v19log1,null,cs,N18),B,null,CASES.hist18);
  R.oneFwd=await render(cs,L(CASES.v19log1,null,cs,N18),B,'fwd',CASES.hist18);
  // a log 404 though its curve ran 5 days past the start: lost
  const cs22=J(CASES.v19f,CASES.d3to22,'2026-12-22T12:00:00Z');
  R.lost=await render(cs22,L(CASES.v19log,null,cs22,'2026-12-22T12:00:00Z'),B,'fwd',CASES.hist18);
  // V19's log stops at 16 Dec, the other runs to 22 Dec: stale
  R.logStale=await render(cs22,L(CASES.v19log1,CASES.d3log22,cs22,'2026-12-22T12:00:00Z'),B,'fwd',CASES.hist18);
  const N11=Date.parse('2026-12-11T12:00:00Z');
  const css=judgeCurves([mk(0,CASES.v19old),mk(1,CASES.d3)],B,N11);
  R.stale=await render(css,none(css),B,'bt',H);
  cs=J(null,CASES.d3);
  R.missing=await render(cs,none(cs),B,'bt',H);
  R.malformed=await render([Object.assign({},MODEL_CURVES[0],{state:'malformed',why:'not valid JSON'}),mk(1,null)],
                           none([]),null,'bt',H);
  R.rate=await render([Object.assign({},MODEL_CURVES[0],{state:'missing',kind:'rate',
      why:'GitHub is rate-limiting this phone (HTTP 429): try again in a minute'}),mk(1,CASES.d3)],
    [Object.assign({},MODEL_CURVES[0],{state:'error',kind:'rate',rows:[],why:'GitHub is rate-limiting this phone (HTTP 429): try again in a minute'}),ml(1,null)],
    null,'bt',H,{kind:'rate',status:429});
  cs=J(CASES.v19,CASES.d3);
  R.nobook=await render(cs,none(cs),null,'bt',null);
  R.noasof=await render(cs,none(cs),Object.assign({},B,{as_of_bar:undefined,backtest:{}}),'bt',H);
  // 4. the same-dates comparisons
  cs=J(CASES.v19,CASES.d3);
  const w=modelSameWindow(cs,H,REAL_D3E1A_FROM,FORWARD_START);
  R.win={from:w.from,to:w.to,n:w.n,real:w.real.pct,models:w.models.map(m=>[m.c.key,m.pct])};
  const ws=modelSameWindow(judgeCurves([mk(0,CASES.v19old),mk(1,CASES.d3)],B,N11),H,REAL_D3E1A_FROM,FORWARD_START);
  R.winStale={from:ws.from,to:ws.to,n:ws.n,models:ws.models.map(m=>m.c.key)};
  R.winNone=modelSameWindow(cs,{series:H.series.filter(r=>r.d<'2026-10-28'),flows:[]},REAL_D3E1A_FROM,FORWARD_START);
  const csf=J(CASES.v19f,CASES.d3f,N18);
  R.winCut=modelSameWindow(csf,CASES.hist18,REAL_D3E1A_FROM,FORWARD_START).to;
  const fw=modelForwardWindow(L(CASES.v19log,CASES.d3log,csf,N18),CASES.hist18);
  R.fwin={from:fw.from,to:fw.to,n:fw.n,real:fw.real.pct,models:fw.models.map(m=>[m.l.key,m.pct])};
  // 5. the whole path: loadModel against stub files (both logs 404, as at launch)
  const files={'v19_target_book.json':JSON.stringify(B),'v19_fixed_curve.json':JSON.stringify(CASES.v19),
               'd3e1_shadow_curve.json':'{"schema":"model_curve/1"','netliq_history.json':JSON.stringify(H)};
  const route=u=>{ const k=Object.keys(files).find(f=>u.split('?')[0].endsWith('/data/'+f));
    return Promise.resolve(k?resp(200,files[k]):resp(404,'')); };
  globalThis.ROUTE=route;
  V19LOADED=false; CAL=null; MODEL_VIEW=null; CHARTS.length=0;
  await loadModel(); await settle();
  R.e2e={html:document.querySelector('#v-model').innerHTML, loaded:V19LOADED,
         states:MCURVES.map(c=>c.state), logs:MLOGS.map(l=>l.state),
         sets:(CHARTS[CHARTS.length-1]||{data:{datasets:[]}}).data.datasets.map(d=>d.label)};
  globalThis.ROUTE=u=>Promise.reject(new Error('offline'));
  V19LOADED=false; CAL=null; await loadModel(); await settle();
  R.offline={loaded:V19LOADED, html:document.querySelector('#v-model').innerHTML};
  // 6. a throw while drawing: a red card with Retry, and the tab left to load again
  globalThis.ROUTE=route;
  const keep=modelChartHTML;
  modelChartHTML=()=>{ throw new Error('boom in the chart card'); };
  V19LOADED=false; CAL=null; await loadModel(); await settle();
  R.thrown={loaded:V19LOADED, html:document.querySelector('#v-model').innerHTML};
  V19LOADED=true; modelView('fwd'); await settle();
  R.thrownView={loaded:V19LOADED, html:document.querySelector('#v-model').innerHTML};
  modelChartHTML=keep;
  modelRetry(); await settle();
  R.retried={loaded:V19LOADED, html:document.querySelector('#v-model').innerHTML.slice(0,4000)};
  // 7. year by year: the figures, the three views, a new year, a stale and a missing curve
  const Y=CASES.yr, N17='2026-12-18T12:00:00Z', yr=k=>{ modelYearly(k); return document.getElementById('m-yearly').innerHTML; };
  const J3=(a,b,c,now)=>judgeCurves([mk(0,a),mk(1,b),mk(2,c)],B,Date.parse(now||N17));
  cs=J3(Y.v19,Y.d3,Y.mf);
  R.yr={start:MODEL_YEARLY, stats:[yearlyStats(Y.v19.series),yearlyStats(Y.d3.series),yearlyStats(Y.mf.series)]};
  R.yr.tab=(await render(cs,none(cs),B,'bt',H)).html;
  CHARTS.length=0;
  // press the buttons as the page wires them, found by their label
  yr('ret');
  for(const [k,lab] of [['sharpe','Sharpe'],['calmar','Calmar'],['ret','Return']]){
    const b=document.getElementById('m-yearly').innerHTML.match(new RegExp('onclick="([^"]+)">'+lab+'<'));
    (0,eval)(b[1]); R.yr[k]=document.getElementById('m-yearly').innerHTML; }
  yr('calmar'); R.yr.redrew=CHARTS.length;
  R.yr.kept=(await render(cs,none(cs),B,'fwd',H)).html;   // another view keeps the choice
  R.yr.bad=yr('nonsense'); R.yr.after=MODEL_YEARLY;
  MCURVES=J3(Y.v19n,Y.d3n,null,'2027-01-05T12:00:00Z'); R.yr.jan=yr('ret'); R.yr.janSharpe=yr('sharpe');
  MCURVES=J3(Y.v19feb,Y.d3feb,null,'2027-02-13T12:00:00Z'); R.yr.feb=yr('sharpe'); R.yr.febStats=yearlyStats(Y.v19feb.series);
  MCURVES=J3(null,Y.d19,null,'2027-01-29T12:00:00Z'); R.yr.d19=yr('sharpe');
  MCURVES=J3(null,Y.d20,null,'2027-01-29T12:00:00Z'); R.yr.d20=yr('sharpe');
  MCURVES=J3(CASES.v19old,Y.d3,null); R.yr.stale=yr('ret');
  MCURVES=J3(CASES.v19old,null,null); R.yr.allStale=yr('ret');
  MCURVES=J3(null,Y.d3,null); R.yr.missing=yr('ret');
  MCURVES=[]; R.yr.empty=yr('ret');
  // 8. V19's fixed line: the file plus each logged day, nothing else, and the file object untouched
  const fx=mk(0,CASES.v19), n0=fx.s.length, gl=ml(0,CASES.v19log), grown=growFixed(fx,gl);
  R.fix={spec:MODEL_CURVES.map(m=>!!m.fixed), s:grown.s.slice(n0-1), end:grown.end, built:grown.c.generated_utc, kept:fx.s.length===n0,
    twice:growFixed(grown,gl).s.length, noLog:growFixed(fx,ml(0,null))===fx, badLog:growFixed(fx,Object.assign({},gl,{state:'malformed',rows:[]}))===fx,
    other:growFixed(mk(1,CASES.d3),ml(1,CASES.d3log)).s.length===CASES.d3.series.length};
  files['v19_forward_log.json']=JSON.stringify(CASES.v19log); files['d3e1_shadow_curve.json']=JSON.stringify(CASES.d3f);
  files['v19_curve.json']=JSON.stringify(CASES.v19moved);   // the nightly re-run is there, and must not be read
  const asked=[]; globalThis.ROUTE=u=>{ asked.push(u); return route(u); };
  V19LOADED=false; CAL=null; MODEL_VIEW='bt'; await loadModel(); await settle();
  R.fix.e2e={end:MCURVES[0].end, last:MCURVES[0].s[MCURVES[0].s.length-1][1], state:MCURVES[0].state,
    reread:asked.some(u=>u.includes('/v19_curve.json'))};
  // CAL_STALE comes back to false once the live feed answers
  CAL_STALE=true; CAL=null; await loadCal(); R.calStale=CAL_STALE;
  return R;
})()`;
const v19test=String.raw`(async()=>{
  const tick=()=>new Promise(r=>setTimeout(r,0));
  for(let i=0;i<6;i++) await tick();
  Date.now=()=>Date.parse('2026-12-15T06:00:00Z');
  const R={};
  const days=[], live=[]; let d=new Date(Date.UTC(2026,6,20));
  while(d<=new Date(Date.UTC(2026,9,23))){ live.push(d.toISOString().slice(0,10)); d=new Date(d.getTime()+864e5); }
  live.forEach(x=>{ if(new Date(x+'T00:00:00Z').getUTCDay()===5) days.push(x); });
  const fridays=['2026-07-17'].concat(days).concat(['2026-10-30']);
  D={dates:fridays, order:['v19'], models:{v19:{label:'V19-Cap30-Live',kind:'sim',color:'#22d3ee',
       equity:fridays.map((x,i)=>100+i)}},
     live:{first:live[0], last:live[live.length-1], dates:live, equity:live.map((x,i)=>1+i/1000),
           days:live.length, ann_vol_pct:20}};
  R.old=liveLabel(); R.note=liveStaleNote();
  renderL4L(); R.table=document.getElementById('t-l4l').innerHTML; R.hint=document.getElementById('l4l-hint').textContent;
  D.live.last='2026-11-20'; R.mixed=liveLabel();
  D.live.label='Live account (D3+E1, tie-break A, from 27 Oct 2026)'; R.labelled=liveLabel();
  D.live.last='2026-12-14'; R.fresh=liveStaleNote();
  return R;
})()`;
Promise.all([vm.runInContext(test, ctx), vm.runInContext(v19test, boot(v19Path))]).then(async([R,V])=>{
  await new Promise(r=>setTimeout(r,50));          // let any late rejection be reported
  R.v19page=V; R.rejections=REJ;
  process.stdout.write('@@'+JSON.stringify(R)+'@@'); process.exit(0); },
  e=>{ console.error(e&&e.stack||e); process.exit(1); });
"""


def _run(cases):
    """The harness result, or None when node is not installed."""
    node = shutil.which("node") or (os.environ.get("MPS_NODE") or None)
    if node and not os.path.exists(node):
        node = shutil.which(node)
    if not node:
        return None
    tmp = tempfile.mkdtemp(prefix="mps-model-node-")
    try:
        js, cj = os.path.join(tmp, "h.js"), os.path.join(tmp, "cases.json")
        io.open(js, "w", encoding="utf-8").write(_HARNESS)
        io.open(cj, "w", encoding="utf-8").write(json.dumps(cases))
        p = subprocess.run([node, js, PAGE, cj, V19_PAGE], capture_output=True, timeout=180)
        out = p.stdout.decode("utf-8", "replace")
        assert p.returncode == 0 and "@@" in out, \
            "the page script failed under node:\n" + p.stderr.decode("utf-8", "replace")[-3000:]
        return json.loads(out.split("@@")[1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


RED = '<b style="color:var(--red)">'
AMBER = '<b style="color:var(--amber)">'


# --------------------------------------------------------------------- tests --
def t1_the_loaders(R):
    if R is None:
        print("t1 node not on PATH - the page's script was NOT run")
        return False
    assert R["rejections"] == [], "an unhandled rejection during the tests:\n" + "\n".join(R["rejections"])
    L = R["load"]
    assert L["ok"]["state"] == "ok" and L["ok"]["end"] == "2026-11-20" and L["ok"]["n"] == 15, L["ok"]
    assert L["http404"]["state"] == "missing" and L["http404"]["kind"] == "notbuilt" \
        and L["http404"]["why"].startswith("not built yet (HTTP 404)"), L["http404"]
    assert L["http429"]["kind"] == "rate" and "rate-limiting" in L["http429"]["why"] \
        and "try again" in L["http429"]["why"], L["http429"]
    assert L["http503"]["kind"] == "unreachable" and "HTTP 503" in L["http503"]["why"], L["http503"]
    assert L["offline"]["kind"] == "unreachable" and "offline" in L["offline"]["why"], L["offline"]
    want = {"notjson": "not valid JSON", "nullbody": "not a curve file", "schema": "unknown schema",
            "othermodel": "another model", "nocapital": "no start capital",
            "onepoint": "fewer than two points", "strvalue": "a bad value on 2026-11-03",
            "zerovalue": "a bad value on 2026-11-04", "nullvalue": "a bad value on 2026-11-04",
            "baddate": "a point without a date", "unordered": "dates out of order",
            "duplicate": "dates out of order"}
    for k, why in want.items():
        assert L[k]["state"] == "malformed" and why in L[k]["why"], (k, L[k])
        assert L[k]["n"] == 0, "a malformed file still carries points to draw: %s" % k
    G = R["logload"]
    assert G["ok"] == {"state": "ok", "why": "", "n": 3, "last": "2026-12-18"}, G["ok"]
    assert G["empty"]["state"] == "ok" and G["empty"]["n"] == 0
    assert G["http404"]["state"] == "none", "a log not built yet is not an error"
    assert G["http429"]["state"] == "error" and "rate-limiting" in G["http429"]["why"]
    lwant = {"notjson": "not valid JSON", "schema": "unknown schema", "othermodel": "another model",
             "otherstart": "it starts on 2026-12-17, the page on 2026-12-16", "norows": "no rows",
             "early": "a row before the forward start (2026-12-15)", "unordered": "dates out of order",
             "duplicate": "dates out of order", "bigret": "a bad return on 2026-12-18",
             "strret": "a bad return on 2026-12-18", "nomoved": "no history_moved_pct on 2026-12-18"}
    for k, why in lwant.items():
        assert G[k]["state"] == "malformed" and why in G[k]["why"] and G[k]["n"] == 0, (k, G[k])
    raw = "https://raw.githubusercontent.com/btctree/multi-product-signals/main/data/"
    c = R["consts"]
    assert c["raw"] == raw and c["book"] == raw + "v19_target_book.json"
    # the market-filter line joined on 16 Dec 2026 (owner: "multi-product with market cap")
    assert c["files"] == [["v19_fixed_curve.json", "v19_forward_log.json"],
                          ["d3e1_shadow_curve.json", "d3e1_forward_log.json"],
                          ["d3e1_mf_shadow_curve.json", "d3e1_mf_forward_log.json"]], c["files"]
    for u, f in zip(R["seen"], ("v19_fixed_curve.json", "d3e1_shadow_curve.json",
                                "v19_forward_log.json", "d3e1_forward_log.json")):
        assert u.startswith(raw + f + "?t="), "not read raw with a cache-buster like the book: %r" % u
    print("t1 loaders: raw + cache-buster like the book; 404 'not built yet', 429 'rate-limited, "
          "try again', 503/offline 'could not be fetched'; 12 bad curves and 11 bad logs refused; "
          "no unhandled rejection OK")
    return True


def t2_stale_and_the_cards(R):
    if R is None:
        print("t2 node not on PATH - skipped")
        return
    assert R["wd"] == [1, 0, 0, 10], R["wd"]
    J = R["judge"]
    assert J["lag4"][0]["state"] == "stale" and J["lag4"][1]["state"] == "ok", J["lag4"]
    assert "4 weekdays behind the Original model curve (2026-12-11)" in J["lag4"][0]["why"], J["lag4"]
    assert "days ago" not in J["lag4"][0]["why"], "a 4.5-day-old curve called old"
    assert [c["state"] for c in J["lag3"]] == ["ok", "ok"], "3 weekdays behind is still current"
    assert J["book"][0]["state"] == "stale" and "behind the target book (2026-12-11)" in J["book"][0]["why"]
    assert J["book"][1]["state"] == "missing"
    assert J["bookok"][0]["state"] == "ok"
    assert [c["state"] for c in J["old"]] == ["stale", "stale"] and J["old"][0]["old"] == 7, J["old"]
    assert "it ends 2026-12-04, 7 days ago" in J["old"][0]["why"]
    # 6.5 days is 6 whole days: not "7 days old", and not stale either
    assert [c["state"] for c in J["sixpointfive"]] == ["ok", "ok"], J["sixpointfive"]
    assert [c["state"] for c in J["fresh"]] == ["ok", "ok"], J["fresh"]
    s = R["stale"]
    assert RED + "V19 curve is 7 days old: it stopped updating.</b>" in s["html"], s["html"][:2000]
    assert "it is 5 weekdays behind the Original model curve (2026-12-11)" in s["html"]
    assert "Its line is drawn dashed and faded, and is left out of the comparison" in s["html"]
    sets = {x["label"]: x for x in s["chart"]["sets"]}
    st = sets["V19 — STALE, ends 2026-12-04"]
    assert st["dash"] == [5, 4] and st["color"] == "#338ced8c", st
    assert sets["Original model"]["dash"] == [] and sets["Original model"]["color"] == "#a3e635"
    assert "stale, not compared" in s["html"] and '<span class="pill" style="color:var(--red)">stale</span>' in s["html"]
    m = R["missing"]
    assert RED + "V19 curve is not built yet.</b>" in m["html"] and "No line is drawn for it until it is." in m["html"]
    assert "may have stopped" not in m["html"].split("V19 curve is not built yet.")[1].split("</div></div>")[0]
    assert [x["label"] for x in m["chart"]["sets"]] == ["Original model"], m["chart"]
    f = R["malformed"]
    assert "V19 curve is malformed.</b>" in f["html"] and "not valid JSON" in f["html"]
    assert "No backtest line to draw." in f["html"] and f["chart"] is None
    assert "The V19 target book is not built yet." in f["html"]
    assert f["html"].count(">Retry</button>") == 1, "one Retry when nothing loaded"
    r = R["rate"]
    assert AMBER + "The V19 target book could not be fetched.</b>" in r["html"]
    assert AMBER + "V19 curve could not be fetched.</b>" in r["html"] and "try again in a minute" in r["html"]
    assert AMBER + "V19 forward log could not be fetched.</b>" in r["html"]
    assert r["html"].count(">Retry</button>") == 3
    n = R["noasof"]
    assert RED + "The V19 target book has no as-of date.</b>" in n["html"]
    assert re.search(r"V19 backtest CAGR<b>\d+\.\d%</b>", n["html"]), "the strip reads the drawn V19 line"
    assert "nightly full re-run" not in n["html"], "a book with no cagr_pct has no re-run figure to show"
    assert "V19 backtest CAGR<b>—</b>" in R["missing"]["html"], "no V19 line: no figure, never the re-run's"
    # forward logs: lost after the curve ran on, stale behind the peer; none at launch is calm
    lo = R["lost"]["html"]
    assert RED + "Original model forward log is missing.</b>" in lo and "though its curve has 5 days from 2026-12-16" in lo
    ls = R["logStale"]
    assert RED + "V19 forward log stopped updating.</b>" in ls["html"]
    assert "it is 4 weekdays behind the Original model forward log (2026-12-22)" in ls["html"]
    lsets = {x["label"]: x for x in ls["chart"]["sets"]}
    assert lsets["V19 — STALE, ends 2026-12-16"]["dash"] == [5, 4]
    assert lsets["V19 — STALE, ends 2026-12-16"]["data"][2:] == [None] * 3, "a stale log carried on"
    for k in ("bt", "btFwd", "missing", "stale"):
        assert "forward log is" not in R[k]["html"] and "forward log could" not in R[k]["html"], k
    print("t2 cards: 'not built yet' red, 'rate-limited, try again' amber with Retry, malformed and "
          "'stopped updating' red; ages in whole days (6.5 is 6); a book with no as-of date or CAGR "
          "warned, not thrown; a log lost or stale red, none at launch calm OK")


def t3_backtest_view(R, C):
    if R is None:
        print("t3 node not on PATH - skipped")
        return
    b = R["bt"]
    assert b["view"] == "bt", "no forward data: the tab must open on the backtest"
    ch = b["chart"]
    assert ch["ylog"], "the backtest view must be log scale, like the old chart"
    assert ch["yt"] == ["HK$200k", "HK$300k", "HK$1M", "HK$2M", "HK$5M", "HK$12M"], ch["yt"]
    assert ch["ladder"] == [200000, 500000, 1000000, 2000000], ch["ladder"]
    assert ch["xt"][0] == "2015"
    union = sorted({p[0] for p in C["v19"]["series"]} | {p[0] for p in C["d3"]["series"]})
    weeks = {}
    for d in union:
        weeks[week_key(d)] = d
    labels = [union[0]] + [weeks[k] for k in sorted(weeks)]       # day one, then a week each
    assert ch["labels"] == labels, (len(ch["labels"]), len(labels))
    assert 600 <= len(labels) <= 610, len(labels)

    def per_week(c):
        m = {}
        for d, v in c["series"]:
            m[week_key(d)] = v
        return [c["series"][0][1]] + [m.get(k) for k in sorted(weeks)]
    sets = {x["label"]: x["data"] for x in ch["sets"]}
    assert sets["V19"] == per_week(C["v19"]) and sets["Original model"] == per_week(C["d3"])
    assert sets["V19"][0] == 200000 and sets["Original model"][0] == 200000
    h = b["html"]
    for want in ("Backtest — neither model could have achieved this.", "today’s stock list",
                 "part of any gap is engine, not rules", "Both lines start at HK$200,000",
                 "V19’s past is fixed at its audited run of 11 Dec 2026; each night only adds a day.",
                 "The nightly full re-run that picks V19’s holdings reads CAGR ",
                 ">Backtest since 2015</button>", ">Forward from 16 Dec</button>",
                 "Engine: fixture &lt;b&gt;engine&lt;/b&gt;", "List: today&#39;s list, 990 tickers",
                 'HK$200k on <span style="white-space:nowrap">2015-05-04</span> →',
                 '<span class="pill">backtest · today’s list</span>', "Forward: no forward data yet"):
        assert want in h, "backtest view lost %r" % want
    assert "<b>engine</b>" not in h, "file text reached the page unescaped"
    assert "do not start alike" not in h
    # M4: the today's-list warning wherever a backtest CAGR shows, in both views
    note = "Backtest on today’s stock list: inflated, and not something either model could have achieved."
    for k in ("bt", "fwd"):
        page = R[k]["html"]
        assert note in page, "the stats strip lost its today's-list line in %s" % k
        top, foot = page.split('<div id="m-yearly">')          # the table carries its own warning: t9
        assert top.count("% a year") == top.count("Backtest on today’s stock list: HK$"), \
            "a backtest CAGR without the today's-list words in %s" % k
        assert "Backtest on today’s stock list, so every figure is inflated." in foot, k
    print("t3 backtest view: HK$ log scale from HK$200k on a 1-2-5 ladder, one point a week, "
          "'neither model could have achieved this'; the today's-list warning beside every backtest "
          "CAGR in both views; file text escaped OK")


def t4_forward_view_from_the_logs(R, C):
    if R is None:
        print("t4 node not on PATH - skipped")
        return
    assert R["consts"]["fs"] == FS and R["consts"]["red"] == 1
    h = R["btFwd"]["html"]
    assert "<b>No forward data yet.</b> The forward record starts on 16 Dec 2026" in h, h[:3000]
    assert R["btFwd"]["chart"] is None
    assert "border-left:3px solid var(--red)" not in h, "no forward data at launch is not an error"
    f = R["fwd"]
    assert f["view"] == "fwd", "with two logged days the tab opens on Forward"
    ch = f["chart"]
    assert not ch["ylog"]
    assert ch["labels"] == ["start", "2026-12-16", "2026-12-17", "2026-12-18"], ch["labels"]
    assert ch["xt"] == ["start", "16 Dec"]

    def path(rows, dates):
        at, v, out, cur = {}, 100.0, [100.0], 100.0
        for d, r, _m in rows:
            v *= 1 + r
            at[d] = v
        for d in dates:
            cur = at.get(d, cur)
            out.append(cur)
        return out
    dates = ch["labels"][1:]
    sets = {x["label"]: x["data"] for x in ch["sets"]}
    for lab, rows in (("V19", V19_ROWS), ("Original model", D3_ROWS)):
        want = path(rows, dates)
        assert all(abs(a - b) < 1e-9 for a, b in zip(sets[lab], want)) and len(sets[lab]) == 4, (lab, sets[lab], want)
    assert sets["Original model"][2] == sets["Original model"][1], "17 Dec, no row: the last value is kept"
    # H1: tonight's re-run moved V19's past 0.8x - the Forward line does not move
    assert R["fwdMoved"]["chart"]["sets"] == ch["sets"], "the Forward line moved with the curve's past"
    for want in ("Since 16 Dec, from each night’s run, frozen once logged: both lines are 100 × "
                 "the product of each logged day’s return",
                 "<b>V19’s last run moved its own past by +2.5%</b>",
                 "The logged forward days stand; so does its backtest line, which is fixed.",
                 'last run moved its past <b style="color:var(--red)">+2.5%</b>',
                 "last run moved its past −0.4%", '<span class="pill">forward log</span>'):
        assert want in f["html"], "forward view lost %r" % want
    assert "Original model’s last run moved" not in f["html"], "0.4% is not above 1%"
    assert "neither model has seen the prices" not in f["html"]
    g = (1.004 * 0.988 * 1.021 - 1) * 100
    assert ("Forward since 16 Dec: +%.1f%% over 3 logged days, last" % g) in f["html"], f["html"][:4000]
    # one log, one day: the line is drawn, says "the line", and the tab still opens on Backtest
    assert R["one"]["view"] == "bt", "one logged day is not enough to open on Forward"
    o = R["oneFwd"]
    assert "the line is 100 × the product" in o["html"] and "both lines are" not in o["html"]
    assert [x["label"] for x in o["chart"]["sets"]] == ["V19"] and o["chart"]["labels"] == ["start", "2026-12-16"]
    assert "Forward: no forward data yet" in o["html"], "the model with no log must say so calmly"
    assert "The frozen record from 16 Dec is under Forward." in R["fwdBt"]["html"]
    assert R["fwdBt"]["chart"]["ylog"]
    print("t4 forward view: from the add-only logs only, 100 x product(1+ret), a missing date keeps "
          "its value, a moved past changes nothing, history moved >1% in red, 'frozen once logged', "
          "calm 'No forward data yet' at launch OK")


def t5_the_account_comparison(R, C):
    if R is None:
        print("t5 node not on PATH - skipped")
        return
    w, H = R["win"], C["hist"]
    on = {r["d"] for r in H["series"]}
    v = dict((p[0], p[1]) for p in C["v19"]["series"])
    d = dict((p[0], p[1]) for p in C["d3"]["series"])
    common = sorted(x for x in on if x >= "2026-10-27" and x in v and x in d)
    assert (w["from"], w["to"], w["n"]) == (common[0], common[-1], len(common)) \
        == ("2026-10-27", "2026-12-11", 33), w
    assert abs(w["real"] - real_pct(H, w["from"], w["to"])) < 1e-9
    pcts = dict(w["models"])
    assert abs(pcts["v19"] - (v["2026-12-11"] / v["2026-10-27"] - 1) * 100) < 1e-9
    assert abs(pcts["d3e1"] - (d["2026-12-11"] / d["2026-10-27"] - 1) * 100) < 1e-9
    assert R["winStale"]["models"] == ["d3e1"] and R["winStale"]["to"] == "2026-12-11", R["winStale"]
    assert R["winNone"] is None
    assert R["winCut"] == "2026-12-15", "the backtest part must stop before the forward start"
    # from the forward start: the account from the day-end before the first logged day
    fw, H18 = R["fwin"], C["hist18"]
    assert (fw["from"], fw["to"], fw["n"]) == ("2026-12-15", "2026-12-18", 3), fw
    assert abs(fw["real"] - real_pct(H18, "2026-12-15", "2026-12-18")) < 1e-9
    fp = dict(fw["models"])
    assert abs(fp["v19"] - (1.004 * 0.988 * 1.021 - 1) * 100) < 1e-9
    assert abs(fp["d3e1"] - (0.997 * 1.008 - 1) * 100) < 1e-9
    h = R["bt"]["html"]
    for want in ("Before 16 Dec · model lines are backtests on today’s list",
                 "Same dates for every line: <b>2026-10-27</b> → <b>2026-12-11</b> (33 days that every line has on record)",
                 "In sample: both stock lists were picked with these days already known",
                 "Your account · D3+E1, tie-break A", "the account ran the old model E until 26 Oct",
                 "From 16 Dec · model lines are the frozen forward logs", "No forward data yet."):
        assert want in h, "account table lost %r" % want
    # 3 rows in the chart list (V19, the original model, and since 16 Dec the market-filter line, not
    # built in this fixture) and the 2 drawn models in the account table
    assert h.count('<span class="pill">backtest · today’s list</span>') == 5, \
        "every model row, in the chart list and the account table, is marked a backtest on today's list"
    hf = R["fwd"]["html"]
    assert ("Same dates for every line: <b>2026-12-15</b> (the day-end before the first logged day) → "
            "<b>2026-12-18</b> (3 logged days).") in hf
    assert "Not yet: your account history has no day-end on or after 16 Dec on record." in R["fwdNoAcct"]["html"]
    assert "Judge execution" not in h and "Real account (D3+E1)" not in h and "Same window" not in h
    assert "Nothing to compare yet: your account history did not load." in R["nobook"]["html"]
    print("t5 account vs the models: from 27 Oct, split at 16 Dec - before it every model row a "
          "backtest on today's list (33 shared days here), from it the frozen logs from the day-end "
          "before the first logged day; flows off the day they land; 'Judge execution' gone OK")


def t6_load_model_and_errors(R):
    if R is None:
        print("t6 node not on PATH - skipped")
        return
    e = R["e2e"]
    # the market-filter files (16 Dec 2026) are 404 here: missing, and calm (its own check below)
    assert e["loaded"] and e["states"] == ["ok", "malformed", "missing"] \
        and e["logs"] == ["none", "none", "none"], e
    assert e["sets"] == ["V19"], e["sets"]
    assert "With market filter: building - first data after the nightly job.</b>" in e["html"]
    assert "With market filter curve is not built yet" not in e["html"]
    assert "Original model curve is malformed.</b>" in e["html"] and "not valid JSON" in e["html"]
    assert "Book as of<b>2026-12-11</b>" in e["html"] and "V19 target book" in e["html"]
    assert "forward log is" not in e["html"], "logs not built yet at launch must not raise a card"
    o = R["offline"]
    assert o["loaded"] is False, "nothing loaded must leave the tab to refetch"
    assert "The V19 target book could not be fetched." in o["html"] and "V19 curve could not be fetched." in o["html"]
    for k in ("thrown", "thrownView"):
        t = R[k]
        assert t["loaded"] is False, "%s: a throw must leave the tab unloaded so it tries again" % k
        assert RED + "The Model tab could not be drawn.</b>" in t["html"] and "boom in the chart card" in t["html"], t["html"]
        assert 'onclick="modelRetry()">Retry</button>' in t["html"]
    assert R["retried"]["loaded"] and "V19 vs the original model" in R["retried"]["html"], "Retry did not recover"
    assert R["calStale"] is False, "CAL_STALE stayed true after the live feed answered"
    print("t6 loadModel end to end at launch (logs 404: calm); offline; a throw in load or view gives "
          "a red card with Retry and an unloaded tab, and Retry recovers; CAL_STALE resets OK")


def t7_page_text():
    """Text checks that run without node."""
    page = io.open(PAGE, encoding="utf-8").read()
    i = page.index("// ================= Model view")
    block = page[i:page.index("</script>", i)]
    assert block.count("2026-12-16") == 1 and "const FORWARD_START='2026-12-16';" in block, \
        "FORWARD_START must be set in one place"
    assert "It MUST be the\n// first nightly build after this release" in block.replace("\r\n", "\n")
    assert "const REAL_D3E1A_FROM='2026-10-27';" in block
    assert "CURVE_LAG_WEEKDAYS=3;" in block and "MODEL_OLD_DAYS=6;" in block and "HISTORY_MOVED_RED=1;" in block
    assert "v19_models.json" not in block, "the tab reads the frozen hand-built file again"
    assert "Real account (D3+E1)" not in page and "Same window" not in page and "Judge execution" not in page
    low = block.lower()
    assert low.count("approved") == low.count("not approved to trade") >= 1, \
        "the Model tab calls V19 approved"
    assert "flex:1 1 0;min-width:0;padding:7px 4px" in block and "overflow-wrap:anywhere" in block
    flat = page.replace(" ", "")
    assert "V19LOADED=false;//themodelcurvesandbookrefetchtoo" in flat, \
        "Refresh now no longer refetches the Model tab"
    assert "CAL_STALE=!r.ok;" in flat
    print("t7 page text: FORWARD_START in one place with its rule, the 27 Oct start, thresholds, no "
          "frozen-file read, no old labels, no 'approved', phone-width wrap OK")


def _builder():
    spec = importlib.util.spec_from_file_location("build_v19_dashboard_t", BUILDER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def t8_v19_page_and_builder(R):
    b = _builder()
    src = io.open(BUILDER, encoding="utf-8").read()
    for private in ("Antigravity\\", "OneDrive", "C:\\\\Users", "C:\\Users", "/Users/"):
        assert private not in src, "a private path is back in the builder: %r" % private
    assert b.ag_report_path([], {}) is None
    assert str(b.ag_report_path(["--ag-report", "r.html"], {})) == "r.html"
    assert str(b.ag_report_path(["--ag-report=s.html"], {})) == "s.html"
    assert str(b.ag_report_path([], {"V19_AG_REPORT": "t.html"})) == "t.html"
    try:
        b.extract_antigravity(None)
        raise AssertionError("a full build with no report path was let through")
    except SystemExit as e:
        assert "--ag-report" in str(e) and "V19_AG_REPORT" in str(e)
    for _k, _l, _c, _d, _kind, note in b.KEEP:
        assert "approved" not in note.lower().replace("not approved", ""), note
    tpl = io.open(TEMPLATE, encoding="utf-8").read()
    fixed = b.apply_page_fixes(tpl)
    assert b.apply_page_fixes(fixed) == fixed, "the fixes are not safe to run twice"
    page = io.open(V19_PAGE, encoding="utf-8").read().replace("\r\n", "\n")
    assert b.apply_page_fixes(page) == page, "fixing the page itself changed it"
    for text in (fixed, page):
        for f in b.FORBIDDEN:
            assert f not in text, "docs/v19.html carries %r" % f
        for r in b.REQUIRED:
            assert text.count(r) == 1, "docs/v19.html has %r %d times" % (r, text.count(r))
    strip = lambda t: [l for l in t.split("\n") if "build <code>" not in l and "const HANDOVER=" not in l]
    assert strip(page) == strip(fixed), "docs/v19.html differs from the builder's fixed template"
    # the review's case: the live-label fix already in the template, by hand, slightly reworded
    hand = tpl.replace("const LIVE_COLOR = '#37d67a';", "const LIVE_COLOR = '#37d67a';\nconst D3E1A_FROM='2026-10-27';")
    for bad_tpl in ("<b>V19 is approved but not wired</b>", hand,
                    tpl.replace("const rows=[['live','Live account (D3+E1)']]",
                                "const rows=[['live','Live account (D3+E1)']]; const rows=[['live','Live account (D3+E1)']]")):
        try:
            b.apply_page_fixes(bad_tpl)
            raise AssertionError("a page the fixes cannot make right was let through")
        except SystemExit:
            pass
    m = json.load(io.open(V19_MODELS, encoding="utf-8"))
    assert "(approved" not in m["models"]["v19_cap30_live"]["note"]
    lv = m["live"]
    assert lv["first"] >= "2026-10-27" and "tie-break A" in lv["label"], (lv.get("first"), lv.get("label"))
    assert lv["source"] == "data/netliq_history.json"
    tmp = tempfile.mkdtemp(prefix="mps-v19live-")
    try:
        p = os.path.join(tmp, "h.json")
        h = real_history()
        io.open(p, "w", encoding="utf-8").write(json.dumps(h))
        out = b.live_shadow(p)
        assert out["first"] == "2026-10-27" and out["last"] == "2026-12-15", (out["first"], out["last"])
        assert abs(out["total_ret_pct"] - round(real_pct(h, "2026-10-27", "2026-12-15"), 2)) < 0.006
        assert [f["d"] for f in out["flows"]] == ["2026-11-08", "2026-11-15"], out["flows"]
        assert out["label"] == b.LIVE_LABEL
        # a refused page writes neither file (the json used to go first)
        from pathlib import Path
        docs = Path(tmp) / "docs"
        docs.mkdir()
        before = io.open(V19_MODELS, encoding="utf-8").read()
        io.open(docs / "v19_models.json", "w", encoding="utf-8").write(before)
        b.DOCS = docs

        def refuse(*_a):
            raise SystemExit("refused")
        b.build_page = refuse
        try:
            b.live_only()
            raise AssertionError("live_only went on past a refused page")
        except SystemExit:
            pass
        assert io.open(docs / "v19_models.json", encoding="utf-8").read() == before, \
            "v19_models.json was written although the page was refused"
        assert not (docs / "v19.html").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if R is not None:
        V = R["v19page"]
        assert V["old"] == "Live account (old model E)", V["old"]
        assert V["mixed"] == "Live account (old model E to 26 Oct, then D3+E1)"
        assert V["labelled"] == "Live account (D3+E1, tie-break A, from 27 Oct 2026)"
        assert "This live record is a copy that ends 2026-10-23 (53 days ago)" in V["note"], V["note"]
        assert V["fresh"] == ""
        assert "Return 2026-07-24 → 2026-10-23" in V["table"], V["table"][:300]
        assert "Live account (old model E)" in V["table"]
        assert V["hint"].startswith("Every line on the same dates, 2026-07-24 → 2026-10-23")
    print("t8 docs/v19.html and its builder: no private path (--ag-report / V19_AG_REPORT), fixes "
          "idempotent with each required string once, a refused page writes nothing, live block from "
          "27 Oct, no 'approved', live line named by what ran OK" + ("" if R is not None else
                                                                     " (page script part skipped: no node)"))


def _grid(html):
    """The table as rows of cell text: [[row head, V19, original, with filter], ...]."""
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html.split("<tbody>")[1].split("</tbody>")[0], re.S):
        out.append([re.sub(r"<[^>]+>", " ", c).split() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)])
    return [[" ".join(c) for c in r] for r in out]


def _bold(html):
    """Per body row: the column numbers (0-2) drawn in bold."""
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html.split("<tbody>")[1].split("</tbody>")[0], re.S)
    return [[i for i, c in enumerate(re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)) if "font-weight:800" in c] for r in rows]


def t9_year_by_year(R, C):
    if R is None:
        print("t9 node not on PATH - skipped")
        return
    y, yc = R["yr"], C["yr"]
    assert y["start"] == "ret", "the table must open on returns"
    # every figure against the reference above, unrounded, total included
    refs = [yearly_ref(yc[k]["series"]) for k in ("v19", "d3", "mf")]
    for got, ref in zip(y["stats"], refs):
        assert sorted(got["years"]) == [k for k in sorted(ref) if k != "Total"] and len(got["years"]) == 12
        for k, want in ref.items():
            g = got["total"] if k == "Total" else got["years"][k]
            for name, w in zip(("ret", "sharpe", "calmar"), want):
                assert (g[name] is None) == (w is None) and (w is None or abs(g[name] - w) < 1e-9), (k, name, g[name], w)
        assert abs(got["total"]["cagr"] - ref["Total"][3]) < 1e-9
        grown = 1.0
        for k in ref:
            grown *= 1 + (ref[k][0] / 100 if k != "Total" else 0)
        assert abs((grown - 1) * 100 - ref["Total"][0]) < 1e-6, "the years must compound to the total"
    assert refs[2]["Total"][0] > 1000 and refs[1]["2022"][0] < refs[2]["2022"][0] < 0, "the fixture lost its edge cases"
    # it is the last thing on the tab, and shows what the figures say
    assert y["tab"].endswith("</div></div></div>") and y["tab"].index('id="m-yearly"') > y["tab"].index("Guards on this book")
    sgn = lambda x: "+" if x >= 0 else "−"
    pct = lambda x: "%s%.1f%%" % (sgn(x), abs(x)) if abs(x) < 1000 else "%s%s%%" % (sgn(x), format(int(abs(x) + 0.5), ","))
    num = lambda x: "%s%.2f" % ("−" if x < 0 else "", abs(x))
    years = [str(k) for k in range(2026, 2014, -1)]
    for mode, i, f, ratio in (("ret", 0, pct, False), ("sharpe", 1, num, True), ("calmar", 2, num, True)):
        g, bold = _grid(y[mode]), _bold(y[mode])
        assert [r[0].split()[0] for r in g] == ["Total"] + years, g
        assert g[0][0] == "Total since 4 May 2015" and g[1][0] == "2026 to 17 Dec" and g[-1][0] == "2015 from 4 May", g
        assert g[5][0] == "2022", "a closed year needs no dates"
        cells = re.findall(r'<td class="yc"(?: style="background:rgba\((\d+),[^"]*")?>', y[mode])
        for n, r in enumerate(g):
            k = r[0].split()[0]
            for m, ref in enumerate(refs):
                idle = m == 0 and k == "2015"
                want = "not started" if idle else f(ref[k][i])
                if mode == "ret" and k == "Total":
                    want += " %s a year" % pct(ref[k][3])
                assert r[1 + m] == want, (mode, k, m, r[1 + m], want)
                assert cells[3 * n + m] == ("" if idle else "255" if ref[k][i] < 0 else "55"), (mode, k, m, "red/green")
            top = max(range(3), key=lambda m: -1e9 if ref_idle(m, k) else refs[m][k][i])
            none = k == "2015" or (ratio and refs[top][k][i] < 0)
            assert bold[n] == ([] if none else [top]), (mode, k, bold[n], top)
        assert y[mode].count('aria-pressed="true"') == 1
        for want in ("Backtest on today’s stock list, so every figure is inflated.", "run on different simulators",
                     "V19’s past is fixed at its audited run of 11 Dec 2026; each night only adds a day.",
                     "so a small lead means little", "V19 could not trade until 16 Feb 2016"):
            assert want in y[mode], "the table lost %r in %s" % (want, mode)
        assert ("Below zero the figures do not rank the models" in y[mode]) == ratio
        assert ("(a ratio needs 20 days)" in y[mode]) == ratio
    assert any(b == [2] for b in _bold(y["ret"])) and any(b != [2] and b for b in _bold(y["sharpe"])), "the fixture: one model always wins"
    assert y["redrew"] == 0, "the buttons must not redraw the chart"
    assert y["kept"].split('<div id="m-yearly">')[1].startswith(y["calmar"]), "switching view lost the chosen measure"
    assert y["bad"] == y["ret"] and y["after"] == "ret"
    # 4 Jan 2027: the year opens by itself for the model that has the day, 2026 closes at 31 Dec
    g = _grid(y["jan"])
    assert [r[0] for r in g[1:4]] == ["2027 to 4 Jan", "2026", "2025"], g[:4]
    rn = yearly_ref(yc["v19n"]["series"])
    assert g[1][1:3] == [pct(rn["2027"][0]), "—"] and g[2][1] == pct(rn["2026"][0]), g[:3]
    assert "to 31 Dec" in y["jan"].split("<tbody>")[0], "the model that ends earlier must say so"
    assert "2027 updates every night" in y["jan"]
    assert _grid(y["janSharpe"])[1][1:3] == ["too early", "—"], "two days are no Sharpe"
    rf = yearly_ref(yc["v19feb"]["series"])
    assert _grid(y["feb"])[1][:2] == ["2027 to 12 Feb", num(rf["2027"][1])]
    assert _bold(y["feb"])[1] == [] and _bold(y["feb"])[2], "31 days of a ratio name no best; a full year does"
    assert abs(y["febStats"]["years"]["2026"]["ret"] - rf["2026"][0]) < 1e-9
    # 19 daily returns: too early; 20: a figure
    assert _grid(y["d19"])[1][2] == "too early"
    assert _grid(y["d20"])[1][2] == num(yearly_ref(yc["d20"]["series"])["2027"][1])
    # stale: named with its last day and never the best; nothing current: no "updates every night"
    assert "stale, to 4 Dec" in y["stale"] and not any(_bold(y["stale"])), y["stale"][:900]
    assert "updates every night" in y["stale"] and "updates every night" not in y["allStale"]
    assert "not loaded" in y["missing"] and _grid(y["missing"])[0][1] == "—"
    assert "past is fixed" not in y["missing"], "no V19 line: no note about it"
    assert "Nothing to show: no backtest curve loaded." in y["empty"] and "<table" not in y["empty"]
    print("t9 year by year: 3 models x 12 years and the total, return, Sharpe and Calmar, equal a separate "
          "Python calculation; years compound to the total; each button by its label; bold is the best (none below "
          "zero, unstarted, stale or on a few weeks); red and green; 2027 opens on its first trading day; a ratio "
          "from 20 days; chart kept OK")


def ref_idle(m, k):
    return m == 0 and k == "2015"


def t10_v19_fixed_past(R, C):
    """V19's line is written once and grows by the logged days only."""
    c = json.load(io.open(os.path.join(ROOT, "data", "v19_fixed_curve.json"), encoding="utf-8"))
    head = json.load(io.open(os.path.join(ROOT, "data", "v19_headline.json"), encoding="utf-8"))
    s = c["series"]
    assert c["schema"] == "model_curve/1" and c["model"] == V19_NAME and c["start_capital_hkd"] == 200000
    assert s[0] == ["2015-05-04", 200000.0] and [p[0] for p in s[-3:]] == ["2026-12-11", "2026-12-14", "2026-12-15"]
    assert all(a[0] < b[0] for a, b in zip(s, s[1:])) and len(s) == 3025 and c["as_of_bar"] == s[-1][0]
    assert s[-1][0] < FS and weekdays(s[-1][0], FS) == [s[-1][0], FS], "the log must take over the very next day"
    # to 11 Dec it IS the audited run the page's header quotes
    ref = yearly_ref(s[:-2])
    assert s[-3][1] == head["end_hkd"] and round(ref["Total"][3], 2) == head["cagr_pct"] == 28.06
    pk = dd = 0.0
    for _, v in s[:-2]:
        pk = max(pk, v)
        dd = min(dd, v / pk - 1)
    assert round(dd * 100, 2) == head["max_dd_pct"] == -13.91
    # written once: any other bytes are a changed past
    text = io.open(os.path.join(ROOT, "data", "v19_fixed_curve.json"), encoding="utf-8", newline="").read()
    sha = hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    assert sha == V19_FIXED_SHA256, "data/v19_fixed_curve.json changed (%s): V19's past is written once" % sha
    if R is None:
        print("t10 the fixed file is the audited run OK (page part skipped: no node)")
        return
    f, v = R["fix"], C["v19"]["series"][-1][1]
    want = [[C["v19"]["series"][-1][0], v]]
    for d, r, _ in V19_ROWS:
        v *= 1 + r
        want.append([d, v])
    assert f["spec"] == [True, False, False]
    assert [p[0] for p in f["s"]] == [p[0] for p in want]
    assert all(abs(a[1] - b[1]) < 1e-6 for a, b in zip(f["s"], want)), (f["s"], want)
    assert f["end"] == "2026-12-18" and f["built"] == "2026-12-18T02:40:00Z" and f["kept"]
    assert f["twice"] == len(C["v19"]["series"]) + 3, "a day must never be added twice"
    assert f["noLog"] and f["badLog"] and f["other"]
    assert f["e2e"]["end"] == "2026-12-18" and abs(f["e2e"]["last"] - want[-1][1]) < 1e-6 and f["e2e"]["state"] == "ok"
    assert not f["e2e"]["reread"], "the page must not read the nightly re-run's curve"
    print("t10 V19's fixed past: the audited run to 11 Dec (28.06%, -13.91%) byte for byte, then each logged day "
          "once; no log, no growth; the nightly re-run's curve is never read OK")


if __name__ == "__main__":
    C = build_cases()
    R = _run(C)
    ran = t1_the_loaders(R)
    t2_stale_and_the_cards(R)
    t3_backtest_view(R, C)
    t4_forward_view_from_the_logs(R, C)
    t5_the_account_comparison(R, C)
    t6_load_model_and_errors(R)
    t7_page_text()
    t8_v19_page_and_builder(R)
    t9_year_by_year(R, C)
    t10_v19_fixed_past(R, C)
    print("ALL MODEL TAB TESTS PASS" if ran else
          "ALL MODEL TAB TESTS EXCEPT THE PAGE SCRIPT (t1-t6, t9, t10: no node) - PARTIAL PASS")
