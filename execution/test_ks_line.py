#!/usr/bin/env python3
"""Golden test: the kill switch is off the Positions tab's Growth vs S&P 500 card.

Run from this directory:  python test_ks_line.py

From 5 Nov 2026 the card drew "Sim: you + kill switch (log only)" (the account
with the bot buys the timed kill switch would have blocked taken out, from
docs/sim_lines.json "killswitch") and, under it, one sentence with the rule's
state from bot_state.json "kill_switch_shadow". On 21 Dec 2026 the owner asked
for the line to go. What must stay true:

  * the card has no kill switch line, row, caveat, status sentence or footnote -
    whatever the bot publishes and whatever an old-shape sims object holds;
  * the stored key "sim_ks" hides nothing, and the next tap on a row drops it;
  * the page no longer reads kill_switch_shadow (the bot still publishes it;
    nothing on the page shows it);
  * the History tab still labels a buy sent while the kill switch would have
    blocked it, in its cyan (#22d3ee), which no other part of the page uses.

The node parts are skipped (and say so) where node is not installed (set
MPS_NODE to its path to run them); the wiring checks in t2 run everywhere.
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
const store={mps_bench_hide:'["sim_ks","QQQ"]'};   // a phone that had hidden the old kill switch line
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
  const days=['2026-10-19','2026-10-20','2026-10-21','2026-10-22','2026-10-23'];
  const cl=days.map((d,i)=>[d,500+i]), g='2026-10-24T00:00:00Z';
  const card=()=>document.querySelector('#bench-card').innerHTML;
  const draw=k=>{ try{ renderBench(); }catch(e){ R[k+'Err']=String(e&&e.stack||e); } return card(); };
  BENCH={hist:{series:days.map(d=>({d, nl:200000, exc:0})), flows:[]},
         bench:{prices:cl, generated_at:g}, others:[],
         models:BENCH_MODELS.map(m=>benchModelFile(m,{kind:'notbuilt', status:404})),
         sims:{killswitch:{series:days.map(d=>[d,0]), trip:0.08, days:20, first_close:'2026-07-20',
           blocks:[{start:'2026-10-21', end:'2026-11-17', reset:false}], lots:[]}}};
  const KS={mode:'shadow', at:'2026-11-05 23:35 UTC', trip:0.08, days:20, status:'ok',
            netliq:211303, peak:230661, line:212208, fall_pct:8.39, would_block:true,
            block_start:'2026-11-05', block_end:'2026-12-02', block_day:1};
  BENCH_WIN=0;
  R.cards={};
  for(const [k,b] of [['block',{kill_switch_shadow:KS}],
                      ['calm',{kill_switch_shadow:{...KS, fall_pct:6.97, would_block:false}}],
                      ['unknown',{kill_switch_shadow:{mode:'shadow', status:'unknown', why:'x'}}],
                      ['nobot',null]]){ BOT=b; R.cards[k]=draw(k); }
  BOT=null;
  benchToggle('sim_ks'); R.store=localStorage.getItem('mps_bench_hide');
  benchToggle('QQQ'); R.store2=localStorage.getItem('mps_bench_hide');
  console.log('@@'+JSON.stringify(R)+'@@');
})()`, ctx);
"""


def _run():
    """The harness result, or None when node is not installed."""
    node = shutil.which("node") or shutil.which(os.environ.get("MPS_NODE") or "")
    if not node:
        return None
    tmp = tempfile.mkdtemp(prefix="mps-ksline-node-")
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


def t1_no_kill_switch_on_the_card(R):
    if R is None:
        print("t1 node not on PATH - the page's script was NOT run")
        return False
    errs = [k for k in R if k.endswith("Err")]
    assert not errs, "renderBench threw:\n" + "\n".join(R[k] for k in errs)
    for k, h in R["cards"].items():
        assert "Growth vs Indices &amp; Models" in h and "This account" in h, (k, h[:200])
        low = h.lower()
        for gone in ("kill switch", "sim_ks", "sim:", "#22d3ee", "would block", "log only", "replayed"):
            assert gone not in low, "the kill switch is back on the card (%s): %r" % (k, gone)
    assert R["saved"] == ["QQQ"], "the stored sim_ks key is in use: %r" % R["saved"]
    # a tap on the old key is a no-op; the next real tap rewrites the list without it
    assert R["store"] == '["sim_ks","QQQ"]', "a tap on the old key wrote storage: %r" % R["store"]
    assert R["store2"] == "[]", "sim_ks was stored again: %r" % R["store2"]
    print("t1 no kill switch line, row, status sentence or footnote on the card, whatever the bot "
          "publishes; the stored sim_ks key hides nothing and the next tap drops it OK")
    return True


def t2_the_wiring():
    """Text checks that run without node."""
    page = io.open(PAGE, encoding="utf-8").read()
    flat = page.replace(" ", "").replace("\n", "").replace("\r", "")
    assert "kill_switch_shadow" not in page, "the page still reads the bot's kill switch status"
    for gone in ("Sim: you + kill switch", "Kill switch line:", "Kill switch, log only",
                 "function ksShadowView(", "function ksStatusText(", "function benchKsRow(",
                 "function benchKsNote("):
        assert gone not in page, "left behind: %r" % gone
    # the History label: on the bot's own field, in its cyan - the only use of that colour now
    assert "${x.shadow_ks?`" in page and "kill switch would have blocked</span>" in page
    assert "<i>kill switch would have blocked</i> = a buy sent while the timed kill switch" in page
    assert page.count("#22d3ee") == 1, "the kill switch cyan is used somewhere else"
    assert "'sim_ks'" not in page and "sim_ks'" not in flat
    print("t2 wiring: the page reads no kill_switch_shadow, the card's kill switch code is gone, the "
          "History label 'kill switch would have blocked' kept in its own cyan OK")


if __name__ == "__main__":
    R = _run()
    ran = t1_no_kill_switch_on_the_card(R)
    t2_the_wiring()
    print("ALL KILL SWITCH LINE TESTS PASS" if ran else
          "ALL KILL SWITCH LINE TESTS EXCEPT THE PAGE SCRIPT (t1: no node) - PARTIAL PASS")
