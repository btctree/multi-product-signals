#!/usr/bin/env python3
"""Golden test: the market filter on the Positions tab's Growth vs S&P 500 card.

Run from this directory:  python test_filter_line.py

From 27 Oct 2026 the card drew "Sim: you with market filter (shadow)": the
account with the bot buys the 100-day market filter would have skipped taken
out (docs/sim_lines.json "filter"). On 21 Dec 2026 the owner asked for it to go
and for "D3+E1 with market filter" to carry the filter instead, with data from
July: a model line simulated from 20 Jul 2026 with the account's own money
(data/growth_sim_d3e1_mf.json, growth_sim/1, add-only; the arithmetic of all
three model lines is in test_growth_card.py). What must stay true:

  * the filter line is "D3+E1 with market filter", drawn in rose-red (#f43f5e,
    its colour on the Model tab too) from its own file only: the plain D3+E1
    file at its address - or its file at the plain line's - is refused as
    malformed, so the two can never be drawn under each other's names;
  * the old Sim filter line is gone: an old-shape sims object on the card draws
    nothing, the stored key "sim_filter" hides nothing and the next tap on a
    row drops it, and its orange (#e07b39) is nowhere on the page;
  * the History tab still labels the buys the filter would have skipped, and
    the Model tab still has its own market-filter line.

The node parts are skipped (and say so) where node is not installed (set
MPS_NODE to its path to run them); the wiring checks in t3 run everywhere.
"""
import io
import json
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "docs", "index.html")

_HARNESS = r"""
const fs=require('fs'), vm=require('vm');
const [pagePath]=process.argv.slice(2);
process.on('unhandledRejection',()=>{});          // boot() and the chart loader, against stubs
const html=fs.readFileSync(pagePath,'utf8');
const src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
const els={};
const fake=()=>({innerHTML:'',textContent:'',style:{},dataset:{},
  classList:{add(){},remove(){},contains(){return false},toggle(){}},
  addEventListener(){},setAttribute(){},getAttribute(){return null},remove(){},
  appendChild(){},querySelector(){return null},querySelectorAll(){return []},
  closest(){return null},parentElement:null,getContext(){return null}});
const store={mps_bench_hide:'["sim_filter"]'};    // a phone that had hidden the old Sim filter line
const ctx={console, setTimeout, clearTimeout, setInterval(){}, clearInterval(){},
  document:{querySelector:s=>(els[s]=els[s]||fake()), querySelectorAll:()=>[],
    getElementById:id=>(els['#'+id]=els['#'+id]||fake()), createElement:()=>fake(),
    body:fake(), head:fake()},
  localStorage:{getItem:k=>(k in store?store[k]:null), setItem:(k,v)=>{store[k]=String(v)}},
  addEventListener(){}, location:{reload(){}}, scrollY:0, alert(){}, confirm:()=>false,
  prompt:()=>null, navigator:{}, open(){}};
ctx.window=ctx;
ctx.fetch=()=>Promise.resolve({ok:false,status:404,json:async()=>({}),text:async()=>''});
vm.createContext(ctx);
vm.runInContext(src, ctx);
vm.runInContext(String.raw`(async()=>{
  await new Promise(r=>setTimeout(r,0)); await new Promise(r=>setTimeout(r,0));
  const R={};
  R.saved=[...BENCH_HIDE];
  const days=['2026-07-20','2026-07-21','2026-07-22','2026-07-23','2026-07-24'];
  const cl=days.map((d,i)=>[d,500+i]), g='2026-07-25T00:00:00Z';
  const gs=(key,model,navs)=>({schema:'growth_sim/1', key, model, start_date:'2026-07-20',
    start_capital_hkd:208327, method:'fixture', created_utc:'2026-12-22T02:40:00Z',
    rows:days.map((d,i)=>({date:d, nav:navs[i], logged_utc:'2026-12-22T02:40:00Z', run:'local'})),
    last_run:{utc:'2026-12-22T02:40:00Z', run:'local', as_of_bar:'2026-07-24', added:5, history_moved_pct:0, note:''}});
  const MF=gs('d3e1_mf','D3+E1 with market filter',[208327,208327,207000.5,207000.5,209100.25]);
  const D3=gs('d3e1','D3+E1',[208327,209000,210000,211000,212000]);
  const ok=j=>({kind:'ok', j});
  const spec=k=>BENCH_MODELS.find(m=>m.key===k);
  R.mf=benchModelFile(spec('gs_d3e1_mf'), ok(MF)).state;
  R.plainAtMf=benchModelFile(spec('gs_d3e1_mf'), ok(D3));
  R.mfAtPlain=benchModelFile(spec('gs_d3e1'), ok(MF));
  R.nameOnly=benchModelFile(spec('gs_d3e1_mf'), ok({...MF, model:'D3+E1'}));
  R.keyOnly=benchModelFile(spec('gs_d3e1_mf'), ok({...MF, key:'d3e1'}));
  const flat=days.map(d=>({d, nl:208327, exc:0}));
  const models=[benchModelFile(spec('gs_d3e1_mf'), ok(MF))];
  const C=benchCompute(flat,[],cl,0,g,[],models);
  R.line=C.models[0];
  // the card: the old-shape Sim file object beside it draws nothing
  const card=()=>document.querySelector('#bench-card').innerHTML;
  BENCH={hist:{series:flat, flows:[]}, bench:{prices:cl, generated_at:g}, others:[], models,
         sims:{filter:{series:days.map(d=>[d,0]), lots:[], judged_through:'2026-07-21 23:40 UTC'}}};
  BOT=null; BENCH_WIN=0;
  try{ renderBench(); }catch(e){ R.err=String(e&&e.stack||e); }
  R.html=card();
  benchToggle('sim_filter'); R.store=localStorage.getItem('mps_bench_hide');
  benchToggle('gs_d3e1_mf'); R.store2=localStorage.getItem('mps_bench_hide');
  console.log('@@'+JSON.stringify(R)+'@@');
})()`, ctx);
"""


def _run():
    """The harness result, or None when node is not installed."""
    node = shutil.which("node") or shutil.which(os.environ.get("MPS_NODE") or "")
    if not node:
        return None
    tmp = tempfile.mkdtemp(prefix="mps-filterline-node-")
    try:
        js = os.path.join(tmp, "h.js")
        io.open(js, "w", encoding="utf-8").write(_HARNESS)
        p = subprocess.run([node, js, PAGE], capture_output=True, timeout=120)
        out = p.stdout.decode("utf-8", "replace")
        assert p.returncode == 0 and "@@" in out, \
            "the page script failed under node:\n" + p.stderr.decode("utf-8", "replace")[-3000:]
        return json.loads(out.split("@@")[1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def t1_the_filter_is_the_d3e1_with_market_filter_line(R):
    if R is None:
        print("t1 node not on PATH - the page's script was NOT run")
        return False
    assert "err" not in R, R.get("err")
    assert R["mf"] == "ok"
    # the two files can never swap names: by key, and by model name
    for k, why in (("plainAtMf", "it is the file of another line (d3e1)"),
                   ("mfAtPlain", "it is the file of another line (d3e1_mf)"),
                   ("nameOnly", "it names another model (D3+E1)"),
                   ("keyOnly", "it is the file of another line (d3e1)")):
        assert R[k]["state"] == "malformed" and R[k]["why"] == why, (k, R[k]["state"], R[k]["why"])
        assert R[k]["rows"] == [], "a refused file kept its rows"
    # the line: its own navs on the chart's days, from 0% on 20 Jul
    navs = [208327, 208327, 207000.5, 207000.5, 209100.25]
    want = [(v / 208327 - 1) * 100 for v in navs]
    line = R["line"]
    assert line["key"] == "gs_d3e1_mf" and line["color"] == "#f43f5e" and line["drawn"], line
    assert all(abs(a - b) < 1e-9 for a, b in zip(line["data"], want)), (line["data"], want)
    h = R["html"]
    assert ('<tr data-bk="gs_d3e1_mf" onclick="benchToggle(\'gs_d3e1_mf\')" style="cursor:pointer">'
            in h), "the filter row is not its line's switch"
    r = h[h.index('data-bk="gs_d3e1_mf"'):]
    r = r[:r.index("</tr>")]
    assert "D3+E1 with market filter" in r and '<span class="bk-dot" style="color:#f43f5e">' in r, r
    # the account is flat at 0%, the line ends +0.37%: "behind 0.4%"
    assert "+0.4%" in r and "behind 0.4%" in r, r
    print("t1 the market filter on the card is 'D3+E1 with market filter', rose-red, from its own "
          "growth_sim file only (a swapped key or name is refused); its row is its line's switch OK")
    return True


def t2_the_old_sim_filter_line_is_gone(R):
    if R is None:
        print("t2 node not on PATH - skipped")
        return
    h = R["html"]
    for gone in ("Sim: you with market filter", "sim_filter", "Filter\n            line", "Filter line",
                 "would have skipped", "#e07b39", "judged from the index history"):
        assert gone not in h, "the old Sim filter line (or its note) is back: %r" % gone
    assert R["saved"] == [], "the stored sim_filter key is in use: %r" % R["saved"]
    # a tap on the old key is a no-op; the next real tap rewrites the list without it
    assert R["store"] == '["sim_filter"]', "a tap on the old key wrote storage: %r" % R["store"]
    assert R["store2"] == '["gs_d3e1_mf"]', "the old key was stored again: %r" % R["store2"]
    print("t2 the old Sim filter line is gone: an old-shape sims object draws nothing, its stored key "
          "hides nothing and the next tap drops it OK")


def t3_the_wiring():
    """Text checks that run without node."""
    page = io.open(PAGE, encoding="utf-8").read()
    flat = page.replace(" ", "").replace("\n", "")
    assert "{key:'gs_d3e1_mf',id:'d3e1_mf',file:'growth_sim_d3e1_mf.json',name:'D3+E1withmarketfilter'," \
           "color:'#f43f5e'}" in flat, "the filter line's spec changed"
    assert "#e07b39" not in page, "the old Sim filter orange is still on the page"
    assert "Sim: you with market filter" not in page and "sim_lines.json'" not in page
    # History: the buys the bot tagged keep their label and its meaning
    assert "${x.shadow?` <span class=\"pill\" style=\"background:rgba(255,193,77,.16);color:var(--amber)\">" \
           "filter would have\n          skipped</span>`:''}" in page \
        or "filterwouldhaveskipped</span>`:''}" in flat, "the History tab lost its filter label"
    assert "<i>filter would have skipped</i> = a buy the market filter would have stopped" in page
    # the Model tab keeps its own market-filter line
    assert "{key:'d3e1mf',must:'marketfilter',label:'Originalmodelwithmarketfilter'" in flat
    print("t3 wiring: the filter line's spec, the old orange gone, History's 'filter would have "
          "skipped' label and the Model tab's market-filter line kept OK")


if __name__ == "__main__":
    R = _run()
    ran = t1_the_filter_is_the_d3e1_with_market_filter_line(R)
    t2_the_old_sim_filter_line_is_gone(R)
    t3_the_wiring()
    print("ALL FILTER LINE TESTS PASS" if ran else
          "ALL FILTER LINE TESTS EXCEPT THE PAGE SCRIPT (t1-t2: no node) - PARTIAL PASS")
