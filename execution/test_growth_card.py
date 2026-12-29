#!/usr/bin/env python3
"""Golden test: the Positions tab's "Growth vs S&P 500" card and its three model lines.

Run from this directory:  python test_growth_card.py

On 2026-10-23 the card's table header called esc(), which exists only inside
renderActivityMode. Every other suite passed, because none of them renders the
card - the page's own preview was the only thing that showed it blank. This
runs the real page script under node and draws the card, so a ReferenceError
(or any throw) in renderBench fails here instead.

2026-12-21 (owner's request: "keep this account / v19-cap30-live / D3+E1 / D3+E1
with market filter, all sim model simulate from Jul till up-to-date everyday"):
the card keeps this account and the S&P 500, Dow Jones and Nasdaq-100 lines, and
gains three MODEL lines - V19-Cap30-Live, D3+E1, D3+E1 with market filter - each a
simulation that starts in cash with the account's own money (HK$208,327 on 20 Jul
2026) and is brought up to date every night (growth_sim/1 files, add-only, read
raw from data/ like the Model tab's). Both "Sim:" lines (sim_lines.json) and both
"Original model" lines (backtest + forward log) are off the card.
What must stay true:
  * the three rows and lines come from their files: a row each under the header
    "Models - simulated from 20 Jul ...", a visible one-line note built from the
    files' own start money and day, a solid line each in its own colour;
  * each file fails on its own: 404 is a calm "building" row, a malformed file
    (rule 1 of growth_log.problems, plus key/model/start/money) a quiet note and
    no line, a fetch error "could not be fetched ... try again";
  * a model's value on a chart day is the nav of its last row on or before that
    day: across a weekend and a US holiday the right row lands on the right day;
    nothing before its first row or after its last;
  * every window rebases it to 0% on the window's first day (1M checked); a
    model that starts later starts on the account's value;
  * "You vs it" is the account against the model on the model's own last drawn
    day, and a line that stops early says "to <day>";
  * keys stored by the old page (sim_filter, sim_ks, fwd_d3e1, ...) are ignored;
  * the account line, the S&P line and the profit do not move by one cent with
    the models added; the five-minute refresh keeps the model lines;
  * no "Sim:", "Original model" or "kill switch" text is left on the card;
  * the footnote gives each model's engine and data (escaped), the hindsight in
    today's stock list, the add-only rule with created_utc and history_moved_pct
    (when not 0), and a line more than 6 weekdays behind the account's last day.
The node parts are skipped (and say so) where node is not installed (set MPS_NODE
to its path to run them); the wiring checks in t7 run everywhere.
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
RAW = "https://raw.githubusercontent.com/btctree/multi-product-signals/main/data/"
START, CAP = "2026-07-20", 208327
GEN = "2026-09-12T00:00:00Z"            # SPY built after the 11 Sep close: settled to 11 Sep
SPECS = [("gs_v19", "v19", "growth_sim_v19.json", "V19-Cap30-Live", "#338ced"),
         ("gs_d3e1", "d3e1", "growth_sim_d3e1.json", "D3+E1", "#a3e635"),
         ("gs_d3e1_mf", "d3e1_mf", "growth_sim_d3e1_mf.json", "D3+E1 with market filter", "#f43f5e"),
         ("gs_e", "e", "growth_sim_e.json", "Model E (plain)", "#c084fc")]


def weekdays(a, b):
    d, z, out = date.fromisoformat(a), date.fromisoformat(b), []
    while d <= z:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def gsim(key, model, dates, rate, wob, **kw):
    """A growth_sim/1 file as growth_log.write makes it: rows[0] is the start day at the
    start money exactly, every nav rounded to 2 decimals."""
    rows = []
    for k, d in enumerate(dates):
        nav = CAP if k == 0 else round(CAP * (1 + rate * k + wob * math.sin(k / 4.0)), 2)
        rows.append({"date": d, "nav": nav, "logged_utc": "2026-12-22T02:40:00Z", "run": "local"})
    doc = {"schema": "growth_sim/1", "key": key, "model": model, "start_date": START,
           "start_capital_hkd": CAP, "method": "fixture engine on fixture prices",
           "created_utc": "2026-12-22T02:40:00Z", "rows": rows,
           "last_run": {"utc": "2026-12-22T02:40:00Z", "run": "local", "as_of_bar": dates[-1],
                        "added": len(rows), "history_moved_pct": 0.0, "note": ""}}
    doc.update(kw)
    return doc


def fixture():
    """Account days 20 Jul - 11 Sep 2026 (every weekday, 7 Sep included), a deposit on 10 Aug.
    SPY, DIA and QQQ have no bar on Mon 7 Sep (Labor Day), so the chart has no 7 Sep.
      V19      every weekday to Tue 1 Sep, then nothing (a line that stops early, and stale:
               8 weekdays before the account's 11 Sep);
      D3+E1    no row on Fri 14 Aug (it keeps 13 Aug there); a row on the US holiday 7 Sep and
               none on 8 Sep (7 Sep's value shows on 8 Sep);
      with MF  no row on Mon 3 Aug (Fri 31 Jul's value shows across the weekend), none on 7 Sep."""
    days = weekdays("2026-07-20", "2026-09-11")
    series, flows = [], [{"d": "2026-08-10", "amt": 6000, "note": "deposit"}]
    for i, d in enumerate(days):
        nl = CAP * (1 + 0.0009 * i + 0.006 * math.sin(i / 3.0)) + (6000 if d >= "2026-08-10" else 0)
        series.append({"d": d, "nl": round(nl), "exc": 0})
    series[0]["nl"] = CAP
    mkt = [d for d in days if d != "2026-09-07"]
    spy = [[d, round(600 + 0.4 * i + 3 * math.sin(i / 5.0), 2)] for i, d in enumerate(mkt)]
    others = [[[d, round(400 + 0.2 * i, 2)] for i, d in enumerate(mkt)],
              [[d, round(500 + 0.6 * i, 2)] for i, d in enumerate(mkt)]]
    v19 = gsim("v19", "V19-Cap30-Live", weekdays(START, "2026-09-01"), 0.0011, 0.012,
               method="V19's own engine on the nightly V19 job's price cache <b>x</b>",
               created_utc="2026-12-22T02:40:00Z",
               last_run={"utc": "2026-12-22T02:40:00Z", "run": "local", "as_of_bar": "2026-09-01",
                         "added": 0, "history_moved_pct": 0.0, "note": "the cache <i>stopped</i>"})
    d3 = gsim("d3e1", "D3+E1", [d for d in days if d not in ("2026-08-14", "2026-09-08")], 0.0007, 0.009,
              method="The D3+E1 shadow simulator on the nightly D3+E1 job's cache",
              created_utc="2026-12-23T02:41:00Z",
              last_run={"utc": "2026-12-23T02:41:00Z", "run": "local", "as_of_bar": "2026-09-11",
                        "added": 1, "history_moved_pct": 0.412, "note": ""})
    mf = gsim("d3e1_mf", "D3+E1 with market filter",
              [d for d in days if d not in ("2026-08-03", "2026-09-07")], 0.0005, 0.007,
              method="The same simulator with the 100-day market filter")
    me = gsim("e", "Model E (plain)", days, 0.0006, 0.008,
              method="The same frozen simulator running plain Model E dips only")
    return {"hist": {"series": series, "flows": flows}, "spy": spy, "others": others, "gen": GEN,
            "v19": v19, "d3": d3, "mf": mf, "me": me}


def account(g, win=0):
    """benchCompute's labels and account line, independently."""
    spy = dict(map(tuple, g["spy"]))
    pts = [r for r in g["hist"]["series"] if r["d"] in spy and r["d"] <= "2026-09-11"]
    if win:
        cut = (date.fromisoformat(pts[-1]["d"]) - timedelta(days=win)).isoformat()
        pts = [p for p in pts if p["d"] >= cut]
    labels, you, idx = [pts[0]["d"]], [0.0], 1.0
    for i in range(1, len(pts)):
        f = sum(x["amt"] for x in g["hist"]["flows"] if pts[i - 1]["d"] < x["d"] <= pts[i]["d"])
        idx *= pts[i]["nl"] / (pts[i - 1]["nl"] + f)
        labels.append(pts[i]["d"])
        you.append((idx - 1) * 100)
    return labels, you


def model_line(labels, you, doc):
    """The model on the chart's days: the nav of its last row on or before each day, nothing
    before its first row or after its last, rebased to the account's value on its first day."""
    rows = doc["rows"]
    data, a, v0, scale = [None] * len(labels), -1, None, 1.0
    for i, d in enumerate(labels):
        if d < rows[0]["date"] or d > rows[-1]["date"]:
            continue
        v = [r["nav"] for r in rows if r["date"] <= d][-1]
        if a < 0:
            a, v0, scale = i, v, 1 + you[i] / 100
        data[i] = (scale * v / v0 - 1) * 100
    return data


_HARNESS = r"""
const fs=require('fs'), vm=require('vm');
const [pagePath, casesPath]=process.argv.slice(2);
const REJ=[]; let TESTING=false;
process.on('unhandledRejection',e=>{ if(TESTING) REJ.push(String(e&&e.stack||e)); });
const html=fs.readFileSync(pagePath,'utf8');
const src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
const els={};
// a phone from before 21 Dec: the old page's keys (two Sim lines, two Original model lines,
// the two crypto lines taken off earlier) next to two that are still lines
const store={mps_bench_hide:'["sim_filter","sim_ks","fwd_d3e1","fwd_d3e1_mf","sim_crypto","sim_m1","spy","gs_d3e1"]'};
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
  const G=CASES.g, card=()=>document.querySelector('#bench-card').innerHTML;
  const draw=k=>{ try{ renderBench(); }catch(e){ R[k+'Err']=String(e&&e.stack||e); } return card(); };
  const dsOf=()=>CHARTS.length?CHARTS[CHARTS.length-1].data.datasets:[];
  const ok=j=>({kind:'ok', j}), none={kind:'notbuilt', status:404};
  const files=(a,b,c,d)=>BENCH_MODELS.map((m,i)=>benchModelFile(m,[a,b,c,d][i]||none));
  const comp=(win,models)=>benchCompute(G.hist.series, G.hist.flows, G.spy, win, G.gen,
    BENCH_OTHERS.map((o,i)=>({...o, prices:G.others[i]})), models);
  R.saved=[...BENCH_HIDE].sort();
  BENCH_HIDE=new Set(); BENCH_WIN=0; BOT=null;
  const all=files(ok(G.v19), ok(G.d3), ok(G.mf), ok(G.me));
  BENCH={hist:G.hist, bench:{prices:G.spy, generated_at:G.gen},
         others:BENCH_OTHERS.map((o,i)=>({...o, prices:G.others[i]})), models:all};
  CHARTS.length=0; R.all=draw('all'); await settle();
  R.ds=dsOf().map(d=>({k:d.benchKey, label:d.label, color:d.borderColor, w:d.borderWidth, dash:d.borderDash,
    spanGaps:d.spanGaps===true, hidden:!!d.hidden, data:d.data}));
  R.cAll=comp(0, all); R.cNone=comp(0, null); R.cEmpty=comp(0, []);
  R.c30=comp(30, all);
  BENCH_WIN=30; R.w30=draw('w30'); BENCH_WIN=0;
  BENCH_WIN=180; R.six=draw('six'); BENCH_WIN=0;   // 6M over a shorter history: the whole of it, and said
  // a model that starts after the window's first day: on the account's value there
  R.later=benchModels(['2026-07-17','2026-07-20','2026-07-21','2026-07-22'], [0, 1.5, 2.0, 2.5],
    [benchModelFile(BENCH_MODELS[1], ok(G.d3))])[0];
  // a window that starts after a model's last row: not drawn, and said
  R.after=benchModels(['2026-09-02','2026-09-03'], [0, 0.1], [benchModelFile(BENCH_MODELS[0], ok(G.v19))])[0];
  // each file on its own: V19 not built, D3+E1 malformed (the market-filter file at its
  // address), the market-filter file not fetched (HTTP 503) - the rest of the card stands
  BENCH.models=files(none, ok(G.mf), {kind:'unreachable', status:503});
  CHARTS.length=0; R.mixed=draw('mixed'); await settle(); R.mixedKeys=dsOf().map(d=>d.benchKey);
  BENCH.models=files({kind:'rate', status:429}, {kind:'badjson', status:200}, {kind:'unreachable', status:0});
  R.errs=draw('errs');
  BENCH.models=files(none, none, none); R.none3=draw('none3');
  // nothing loaded at all (an older card state): no Models block, nothing throws
  BENCH.models=undefined; R.undef=draw('undef');
  // a phone with a stored kill switch status: still nothing about it on the card
  BENCH.models=all; BOT={kill_switch_shadow:{mode:'shadow', status:'ok', fall_pct:8.4, would_block:true,
    block_end:'2026-12-02'}, netliq:200000}; R.bot=draw('bot'); BOT=null;
  // the rules a file must meet (growth_log.problems rule 1, and that it is this line's file)
  const P=(j,i)=>growthSimProblem(j, BENCH_MODELS[i===undefined?1:i]);
  const D=G.d3, rw=f=>({...D, rows:f(D.rows.map(r=>({...r})))});
  R.prob={good:P(D), goodV19:P(G.v19,0), goodMf:P(G.mf,2), goodE:P(G.me,3),
    notObj:P([]), schema:P({...D, schema:'growth_sim/2'}), swapKey:P(G.mf,1), swapBack:P(D,2),
    model:P({...D, model:'Original model (D3+E1)'}), start:P({...D, start_date:'2026-07-21'}),
    cap:P({...D, start_capital_hkd:208000}), capStr:P({...D, start_capital_hkd:'208327'}),
    noRows:P({...D, rows:[]}), rowsNotList:P({...D, rows:{}}),
    order:P(rw(r=>{ const t=r[3]; r[3]=r[4]; r[4]=t; return r; })),
    dup:P(rw(r=>{ r[4]={...r[4], date:r[3].date}; return r; })),
    zero:P(rw(r=>{ r[5].nav=0; return r; })), neg:P(rw(r=>{ r[5].nav=-5; return r; })),
    str:P(rw(r=>{ r[5].nav='208000'; return r; })), nan:P(rw(r=>{ r[5].nav=null; return r; })),
    dec3:P(rw(r=>{ r[5].nav=208000.123; return r; })), dec2:P(rw(r=>{ r[5].nav=208000.1; return r; })),
    noDate:P(rw(r=>{ r[5]={nav:1}; return r; })), badDate:P(rw(r=>{ r[5].date='2026-13-01'; return r; })),
    first:P(rw(r=>{ r[0].nav=208327.5; return r; })), firstDay:P(rw(r=>r.slice(1)))};
  // the switch: old keys ignored, a model key stored and kept by the rebuild and the chart
  BENCH.models=all; BENCH_HIDE=new Set();
  benchToggle('gs_v19'); R.store=localStorage.getItem('mps_bench_hide');
  CHARTS.length=0; R.hidden=draw('hidden'); await settle();
  R.hiddenDs=dsOf().filter(d=>d.hidden).map(d=>d.benchKey);
  benchToggle('sim_ks'); benchToggle('fwd_d3e1'); benchToggle('<img src=x>');
  R.store2=localStorage.getItem('mps_bench_hide');
  benchToggle('gs_v19'); R.store3=localStorage.getItem('mps_bench_hide');
  // the five-minute history refresh rebuilds BENCH: the model lines must come along
  globalThis.ROUTE=u=>Promise.resolve(u.includes('netliq_history')?resp(200,JSON.stringify(G.hist)):resp(404,''));
  await refreshBenchHist(); R.kept=(BENCH.models||[]).map(l=>l.state);
  // loadBench end to end: the three files read raw from data/, each on its own; no sim_lines.json,
  // no forward log or backtest curve
  const seen=[];
  globalThis.ROUTE=u=>{ seen.push(u);
    if(u.includes('netliq_history')) return Promise.resolve(resp(200,JSON.stringify(G.hist)));
    if(u.includes('products/SPY')) return Promise.resolve(resp(200,JSON.stringify({prices:G.spy,generated_at:G.gen})));
    if(u.includes('products/DIA')) return Promise.resolve(resp(200,JSON.stringify({prices:G.others[0]})));
    if(u.includes('products/QQQ')) return Promise.resolve(resp(200,JSON.stringify({prices:G.others[1]})));
    if(u.includes('/growth_sim_d3e1.json')) return Promise.resolve(resp(200,JSON.stringify(G.d3)));
    if(u.includes('/growth_sim_d3e1_mf.json')) return Promise.resolve(resp(429,''));
    return Promise.resolve(resp(404,'')); };
  BENCH=null; CAL=null; await loadBench(); await settle();
  R.loaded=(BENCH.models||[]).map(l=>[l.key, l.state, l.why]);
  R.loadedCard=card();
  R.urls=seen.map(u=>u.split('?')[0]);
  TESTING=false;
  return R;
})()`;
TESTING=true;
vm.runInContext(test, ctx).then(R=>{ R.rej=REJ; process.stdout.write('@@'+JSON.stringify(R)+'@@'); process.exit(0); },
  e=>{ console.error(e&&e.stack||e); process.exit(1); });
"""


def _node():
    return shutil.which("node") or shutil.which(os.environ.get("MPS_NODE") or "")


def _run():
    """The harness result, or None when node is not installed."""
    node = _node()
    if not node:
        return None
    tmp = tempfile.mkdtemp(prefix="mps-growth-node-")
    try:
        js, cases = os.path.join(tmp, "h.js"), os.path.join(tmp, "cases.json")
        io.open(js, "w", encoding="utf-8").write(_HARNESS)
        io.open(cases, "w", encoding="utf-8").write(json.dumps({"g": fixture()}))
        p = subprocess.run([node, js, PAGE, cases], capture_output=True, timeout=180)
        out = p.stdout.decode("utf-8", "replace")
        assert p.returncode == 0 and "@@" in out, \
            "the page script failed under node:\n" + p.stderr.decode("utf-8", "replace")[-3000:]
        # newer ICU writes September "Sept" in en-GB, older "Sep": the page uses whichever the
        # phone has, so the checks read both as "Sep"
        return json.loads(out.split("@@")[1].replace("Sept", "Sep"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _row(h, key):
    i = h.index('<tr data-bk="%s"' % key)
    return h[i:h.index("</tr>", i)]


def _close(a, b):
    return all((x is None) == (y is None) and (x is None or abs(x - y) < 1e-9) for x, y in zip(a, b)) \
        and len(a) == len(b)


def t1_the_card_and_its_three_model_rows(R):
    if R is None:
        print("t1 node not on PATH - the page's script was NOT run")
        return False
    errs = [k for k in R if k.endswith("Err")]
    assert not errs, "renderBench threw:\n" + "\n".join(R[k] for k in errs)
    assert R["rej"] == [], R["rej"]
    h = R["all"]
    assert "Growth vs Indices &amp; Models" in h, h[:300]
    for row in ("This account", "S&P 500", "Dow Jones", "Nasdaq-100", "Worst dip<br>to 11 Sep"):
        assert row in h, "the table lost %r" % row
    for lab, n in (("All", 0), ("6M", 180), ("3M", 90), ("2M", 60), ("1M", 30)):
        assert 'onclick="benchWin(%d)">%s</button>' % (n, lab) in h, "range button %s lost" % lab
    # the header and the visible note, from the files' own start money and day
    hdr = "Models — simulated from 20 Jul with your starting money, not real money, not traded"
    assert hdr in h, h
    i = h.index('<tr data-gs-note="1">')
    note = h[i:h.index("</tr>", i)]
    assert "bnote" not in note, "the models' one-line note must never fold away"
    assert ("Each starts in cash with HK$208,327, your account on 20 Jul, follows its own rules every day, "
            "and keeps every past day as first worked out; a new day is added each night.") in note, note
    # the four rows, in order, after the real lines, each its line's switch
    at = [h.index('<tr data-bk="%s" onclick="benchToggle(\'%s\')" style="cursor:pointer">' % (k, k))
          for k in ("acct", "spy", "DIA", "QQQ", "gs_v19", "gs_d3e1", "gs_d3e1_mf", "gs_e")]
    assert at == sorted(at) and h.index(hdr) < at[4], "the model rows must sit under their own header"
    for key, _id, _f, name, color in SPECS:
        r = _row(h, key)
        assert name in r and '<span class="bk-dot" style="color:%s">' % color in r, (key, r)
    assert '<span style="white-space:nowrap">V19-Cap30-Live</span>' in h, "a one-word name must not split"
    # no Sim, no Original model, no kill switch: anywhere on the card, in any state
    for k in ("all", "mixed", "errs", "none3", "undef", "bot", "w30", "hidden", "loadedCard"):
        low = R[k].lower()
        for gone in ("sim:", "original model", "kill switch", "sim_filter", "sim_ks", "fwd_d3e1",
                     "backtest (today", "forward log", "simulated —"):
            assert gone not in low, "%r is back on the card (%s)" % (gone, k)
    assert "Models —" not in R["undef"] and "Profit after money in/out" in R["undef"]
    print("t1 the card: account, S&P 500, Dow Jones, Nasdaq-100, five ranges, then a 'Models - simulated "
          "from 20 Jul' header, a visible HK$208,327 note from the files and the three model rows in "
          "their colours; no Sim, Original model or kill switch text in any state OK")
    return True


def t2_each_file_on_its_own(R):
    if R is None:
        print("t2 node not on PATH - skipped")
        return
    m = R["mixed"]
    # V19 404: building; D3+E1 is the market-filter file: malformed, no line; the filter file 503
    assert ('<span style="color:#338ced">○</span> V19-Cap30-Live — building - the first nightly run draws it.'
            in m), m
    assert ("D3+E1 — not drawn: its file is malformed (it is the file of another line (d3e1_mf))." in m), m
    assert "D3+E1 with market filter — could not be fetched (HTTP 503): try again." in m, m
    for key in ("gs_v19", "gs_d3e1", "gs_d3e1_mf", "gs_e"):
        assert 'data-bk="%s"' % key not in m and 'data-gs="%s"' % key in m, key
    assert R["mixedKeys"] == ["acct", "spy", "DIA", "QQQ"], "a line drawn from a file that failed"
    assert "Models — simulated from 20 Jul" in m and "HK$208,327" in m, "the start falls back to the page's own"
    e = R["errs"]
    assert "V19-Cap30-Live — could not be fetched (HTTP 429): try again." in e, e
    assert "D3+E1 — not drawn: its file is malformed (not valid JSON)." in e, e
    assert "D3+E1 with market filter — could not be fetched: try again." in e, e
    assert R["none3"].count("building - the first nightly run draws it.") == 4
    assert "color:var(--red)" not in R["none3"], "a file not built yet is calm, never red"
    # the money rows read the account alone, whatever the files
    for k in ("mixed", "errs", "none3"):
        assert "Profit after money in/out" in R[k] and "Your worst dip" in R[k], k
    # end to end: the three files raw from data/, each on its own
    assert R["loaded"][0][:2] == ["gs_v19", "none"] and R["loaded"][1][:2] == ["gs_d3e1", "ok"], R["loaded"]
    assert R["loaded"][2] == ["gs_d3e1_mf", "error", "could not be fetched (HTTP 429): try again"], R["loaded"]
    want = sorted(RAW + f for _k, _i, f, _n, _c in SPECS)
    assert sorted(u for u in R["urls"] if "growth_sim" in u) == want, R["urls"]
    for gone in ("sim_lines", "forward_log", "shadow_curve"):
        assert not any(gone in u for u in R["urls"]), "the card still fetches %s" % gone
    assert 'data-bk="gs_d3e1"' in R["loadedCard"]
    print("t2 each file on its own: 404 a calm 'building' row, a swapped or unreadable file a quiet "
          "'malformed' note and no line, 503/429/offline 'could not be fetched: try again'; the three "
          "files read raw from data/, no sim_lines.json, forward log or curve OK")


def t3_the_lines_on_the_charts_days(R):
    if R is None:
        print("t3 node not on PATH - skipped")
        return
    g = fixture()
    labels, you = account(g)
    c = R["cAll"]
    assert c["labels"] == labels and _close(c["you"], you), "the account line is not the account"
    assert "2026-09-07" not in labels and "2026-09-08" in labels
    docs = {"gs_v19": g["v19"], "gs_d3e1": g["d3"], "gs_d3e1_mf": g["mf"], "gs_e": g["me"]}
    got = {x["key"]: x for x in c["models"]}
    for key, doc in docs.items():
        line = got[key]
        assert line["drawn"] and line["from"] == START, (key, line.get("from"))
        assert _close(line["data"], model_line(labels, you, doc)), key
        assert line["data"][0] == 0, "every line starts at 0% with the account"
    nav = {k: {r["date"]: r["nav"] for r in d["rows"]} for k, d in docs.items()}
    pct = lambda k, d: (nav[k][d] / CAP - 1) * 100
    at = labels.index
    # across a weekend: no Monday 3 Aug row - Friday 31 Jul's value shows there
    assert abs(got["gs_d3e1_mf"]["data"][at("2026-08-03")] - pct("gs_d3e1_mf", "2026-07-31")) < 1e-9
    # a chart day the model lacks (14 Aug) keeps 13 Aug's value
    assert abs(got["gs_d3e1"]["data"][at("2026-08-14")] - pct("gs_d3e1", "2026-08-13")) < 1e-9
    # across a holiday: the model's row on the US holiday 7 Sep (no chart day) shows on 8 Sep
    assert abs(got["gs_d3e1"]["data"][at("2026-09-08")] - pct("gs_d3e1", "2026-09-07")) < 1e-9
    assert abs(got["gs_d3e1"]["data"][at("2026-09-04")] - pct("gs_d3e1", "2026-09-04")) < 1e-9
    # nothing after its last row: V19 ends 1 Sep, "to 1 Sep", compared on 1 Sep
    v = got["gs_v19"]
    i1 = at("2026-09-01")
    assert v["last"] == i1 and v["to"] == "2026-09-01" and v["cut"], v["to"]
    assert all(x is None for x in v["data"][i1 + 1:]) and v["data"][i1] is not None
    assert not got["gs_d3e1"]["cut"] and not got["gs_d3e1_mf"]["cut"]
    # worst dip: over the drawn path
    for key in docs:
        vals = [1 + x / 100 for x in got[key]["data"] if x is not None]
        pk, dd = 0, 0
        for x in vals:
            pk = max(pk, x)
            dd = min(dd, x / pk - 1)
        assert abs(got[key]["dd"] - dd) < 1e-12, key
    # "You vs it": the account against the model on the model's OWN last drawn day
    h = R["all"]
    for key in docs:
        line = got[key]
        gap = you[line["last"]] - line["data"][line["last"]]
        want = ("ahead " if gap >= 0 else "behind ") + "%.1f%%</span>" % abs(gap)
        assert want in _row(h, key), (key, want, _row(h, key))
    assert 'to 1 Sep</span>' in _row(h, "gs_v19") and "to " not in _row(h, "gs_d3e1").split("</td>")[0][-60:]
    # a model that starts later in the window starts on the account's value there
    L = R["later"]
    d3 = {r["date"]: r["nav"] for r in g["d3"]["rows"]}
    assert L["data"][0] is None and abs(L["data"][1] - 1.5) < 1e-12, L["data"]
    assert abs(L["data"][2] - (1.015 * d3["2026-07-21"] / d3["2026-07-20"] - 1) * 100) < 1e-9
    a = R["after"]
    assert a["drawn"] is False and a["before"] is True and a["lastRow"] == "2026-09-01", a
    # the chart: solid, width 1.5, its colour, no spanGaps, "(simulated)" in the tooltip
    ds = {d["k"]: d for d in R["ds"]}
    assert list(ds) == ["acct", "spy", "DIA", "QQQ", "gs_v19", "gs_d3e1", "gs_d3e1_mf", "gs_e"], list(ds)
    for key, _i, _f, name, color in SPECS:
        d = ds[key]
        assert d["color"] == color and d["w"] == 1.5 and d["dash"] == [] and not d["spanGaps"], d
        assert d["label"] == name + " (simulated)" and _close(d["data"], got[key]["data"]), key
    print("t3 the lines on the chart's days: the last row on or before each day (Fri 31 Jul across the "
          "weekend, the 7 Sep holiday row on 8 Sep, a missing day kept), nothing past the last row, worst "
          "dip on the drawn path, 'You vs it' on the model's own last day, a later start on the account's "
          "value; solid 1.5 lines in their colours OK")


def t4_a_window_rebases_and_the_account_does_not_move(R):
    if R is None:
        print("t4 node not on PATH - skipped")
        return
    g = fixture()
    labels, you = account(g, 30)
    c = R["c30"]
    assert c["labels"] == labels and labels[0] == "2026-08-12", labels[:2]
    for key, doc in (("gs_v19", g["v19"]), ("gs_d3e1", g["d3"]), ("gs_d3e1_mf", g["mf"])):
        line = next(x for x in c["models"] if x["key"] == key)
        assert line["from"] == "2026-08-12" and line["data"][0] == 0, key
        nav = {r["date"]: r["nav"] for r in doc["rows"]}
        base = [r["nav"] for r in doc["rows"] if r["date"] <= "2026-08-12"][-1]
        assert abs(line["data"][1] - ([nav[d] for d in sorted(nav) if d <= labels[1]][-1] / base - 1) * 100) < 1e-9
        assert _close(line["data"], model_line(labels, you, doc)), key
    assert "Worst dip<br>to 11 Sep" in R["w30"] and 'data-bk="gs_v19"' in R["w30"]
    # 6M over a history that starts 20 Jul shows all of it, and says so; the All window never claims to be a cut
    assert "The account’s history starts 20 Jul, so 6M shows all of it." in R["six"], R["six"][:400]
    assert "shows all of it" not in R["all"], "the All window claims to be a cut"
    # the account, the S&P and the profit: not one cent different with the models added
    a, n, e = R["cAll"], R["cNone"], R["cEmpty"]
    for k in ("you", "bench", "youDD", "benchDD", "profit", "labels", "flows"):
        assert a[k] == n[k] == e[k], k
    assert n["models"] == [] and e["models"] == []
    assert [o["data"] for o in a["others"]] == [o["data"] for o in n["others"]]
    print("t4 a 1M window starts every model line at 0% on its first day (12 Aug); the account line, "
          "the S&P line, the worst dips and the profit are the same to the cent with or without the "
          "models OK")


def t5_old_keys_toggles_and_the_refresh(R):
    if R is None:
        print("t5 node not on PATH - skipped")
        return
    assert R["saved"] == ["gs_d3e1", "spy"], "an old line's stored key is in use: %r" % R["saved"]
    assert R["store"] == '["gs_v19"]', R["store"]
    assert ('<tr data-bk="gs_v19" onclick="benchToggle(\'gs_v19\')" style="cursor:pointer;opacity:.45">'
            in R["hidden"]), "the rebuild lost the hidden row"
    assert '<tr data-bk="gs_d3e1" onclick="benchToggle(\'gs_d3e1\')" style="cursor:pointer">' in R["hidden"]
    assert R["hiddenDs"] == ["gs_v19"], R["hiddenDs"]
    assert R["store2"] == '["gs_v19"]', "a key that is not a line was stored: %r" % R["store2"]
    assert R["store3"] == "[]", R["store3"]
    assert R["kept"] == ["ok", "ok", "ok", "ok"], "the five-minute refresh dropped the model lines"
    print("t5 the old page's keys (sim_filter, sim_ks, fwd_d3e1, ...) ignored on load and on tap; a model "
          "row is its line's stored switch, kept by the rebuild and the chart; the refresh keeps the "
          "lines OK")


def t6_the_rules_and_the_footnote(R):
    if R is None:
        print("t6 node not on PATH - skipped")
        return
    p = R["prob"]
    for k in ("good", "goodV19", "goodMf", "goodE", "dec2"):
        assert p[k] == "", (k, p[k])
    want = {"notObj": "not a growth_sim file", "schema": "unknown schema growth_sim/2",
            "swapKey": "it is the file of another line (d3e1_mf)",
            "swapBack": "it is the file of another line (d3e1)",
            "model": "it names another model (Original model (D3+E1))",
            "start": "it starts on 2026-07-21, not 2026-07-20",
            "cap": "it starts with 208000 HKD, not 208327", "capStr": "it starts with 208327 HKD, not 208327",
            "noRows": "no rows", "rowsNotList": "no rows",
            "order": "dates out of order at 2026-07-23",
            "dup": "two rows for 2026-07-23",
            "zero": "a bad value on 2026-07-27", "neg": "a bad value on 2026-07-27",
            "str": "a bad value on 2026-07-27", "nan": "a bad value on 2026-07-27",
            "dec3": "a bad value on 2026-07-27", "noDate": "a row without a date",
            "badDate": "a row without a date",
            "first": "its first row is not 2026-07-20 at 208327 HKD",
            "firstDay": "its first row is not 2026-07-20 at 208327 HKD"}
    for k, w in want.items():
        assert p[k] == w, (k, p[k], w)
    h = R["all"]
    i = h.index('id="bench-notes"')
    n = h[i:]
    assert "bnote" in h[h.rindex("<div", 0, i):i + 40], "the footnote must fold behind + Show notes"
    assert ("The model lines</b> are simulations: none is real money, and none was traded. Each starts in "
            "cash with HK$208,327, your account at the close of 20 Jul 2026, makes its first trades after "
            "that close") in n, n[:900]
    assert ("Each picks from today’s stock list: a list chosen with hindsight flatters any backtest; over "
            "2 months the effect is small, but not nil.") in n
    assert "Add-only: a day once worked out is never recalculated." in n
    # per model: engine and data from "method", escaped; kept since created_utc
    assert ("V19-Cap30-Live</b>: V19&#39;s own engine on the nightly V19 job&#39;s price cache "
            "&lt;b&gt;x&lt;/b&gt;. Kept since 22 Dec 2026: 32 days, the last 1 Sep 2026.") in n, n
    assert "<b>x</b>" not in h and "<i>stopped</i>" not in h, "a value from a file reached the page unescaped"
    assert ("D3+E1</b>: The D3+E1 shadow simulator on the nightly D3+E1 job&#39;s cache. Kept since "
            "23 Dec 2026: 38 days, the last 11 Sep 2026.") in n, n
    assert "D3+E1 with market filter</b>: The same simulator with the 100-day market filter. Kept since" in n
    # history_moved_pct: said when not 0, only for that line
    assert ("Last night’s re-run differs from the kept line by +0.41% at its last kept day; the kept days "
            "do not change.") in n
    assert n.count("Last night’s re-run differs") == 1
    # stale: V19's last row 1 Sep is 8 weekdays before the account's 11 Sep
    assert ("Its last day is 8 weekdays before your account’s last day (11 Sep 2026). Pull down to reload "
            "the page; if it stays behind, its nightly run has not added a day since (the cache "
            "&lt;i&gt;stopped&lt;/i&gt;).") in n, n
    assert n.count("weekdays before your account’s last day") == 1, "only the stale line is called stale"
    assert "far too short to judge" in n
    print("t6 a file must meet rule 1 (ascending, no duplicate, finite nav > 0 to 2 decimals, the first row "
          "20 Jul at HK$208,327) and be this line's (key, model, start, money); the footnote names each "
          "engine (escaped), the hindsight in today's list, the add-only rule, created_utc, a moved "
          "history and a stale line OK")


def t7_the_wiring():
    """Text checks that run without node: the parts a refactor could quietly drop while every
    number above still came out right."""
    page = io.open(PAGE, encoding="utf-8").read()
    flat = page.replace(" ", "").replace("\n", "")
    assert "BENCH={hist:h,bench:BENCH.bench,others:BENCH.others,models:BENCH.models};" in flat, \
        "refreshBenchHist no longer carries the model lines through the five-minute refresh"
    assert "constBENCH_KEYS=['acct','spy'].concat(BENCH_OTHERS.map(o=>o.sym),BENCH_MODELS.map(m=>m.key));" in flat
    assert "constGROWTH_SIM_START='2026-07-20',GROWTH_SIM_CAPITAL=208327;" in flat
    assert page.count("const GROWTH_SIM_START=") == 1, "one start for the page"
    for key, i, f, name, color in SPECS:
        assert ("{key:'%s',id:'%s',file:'%s',name:'%s'," % (key, i, f, name)).replace(" ", "") in flat, key
    assert "fetchRaw(m.file).catch(()=>({kind:'unreachable',status:0})).then(f=>benchModelFile(m,f))" in flat
    assert "sim_lines.json'" not in page and "BENCH_SIM_URL" not in page and "BENCH_FWD" not in page
    assert "if(!BENCH_KEYS.includes(k))return;" in flat, "benchToggle takes keys that are not lines"
    assert "plugins:{legend:{display:false}," in page, "the Chart.js legend is back beside the table"
    assert "d.hidden=BENCH_HIDE.has(d.benchKey);" in page, "the rebuilt chart forgets hidden lines"
    for k in ("mps_bench_hide", "mps_bench_win"):
        assert page.count("'" + k + "'") == 2, "%s must be read and written once each" % k
        for line in page.split("\n"):
            if "'" + k + "'" in line:
                assert "try{" in line, "a %s storage access outside try: %r" % (k, line)
    assert "#bench-card:empty{min-height:720px}" in page
    # the removed card code is gone, not left behind
    for gone in ("function benchSims(", "function benchSimNote(", "function benchFilterNote(",
                 "function benchKsRow(", "function benchSwitchRow(", "function benchKsNote(",
                 "function benchFwd(", "function benchFwdLog(", "function benchCurveFile(",
                 "function benchFwdRow(", "function benchFwdFillRow(", "function benchFwdNote(",
                 "function ksShadowView(", "function ksStatusText(", "function v19SwitchState(",
                 "function v19SwitchDay(", "function switchBoundary(", "function dayLong("):
        assert gone not in page, "dead code left behind: %s" % gone
    print("t7 wiring: models carried through the refresh, fixed keys, one start, three raw files, no "
          "sim_lines.json, legend off, hidden lines replayed, storage in try, the old card code gone OK")


if __name__ == "__main__":
    R = _run()
    ran = t1_the_card_and_its_three_model_rows(R)
    t2_each_file_on_its_own(R)
    t3_the_lines_on_the_charts_days(R)
    t4_a_window_rebases_and_the_account_does_not_move(R)
    t5_old_keys_toggles_and_the_refresh(R)
    t6_the_rules_and_the_footnote(R)
    t7_the_wiring()
    print("ALL GROWTH CARD TESTS PASS" if ran else
          "ALL GROWTH CARD TESTS EXCEPT THE PAGE SCRIPT (t1-t6: no node) - PARTIAL PASS")
