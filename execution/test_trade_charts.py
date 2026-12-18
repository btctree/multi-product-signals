#!/usr/bin/env python3
"""Golden tests for the holding chart and tapping an Activity row (2026-10-24).

Run from this directory:  python test_trade_charts.py

Owner's request: the holding chart in Positions should carry the same lines as a
signal's chart - price, the 200-day and 50-day averages, where price crossed the
200-day, the cut-loss and the entry - from a little before the buy to the last
close, with the cut-loss as it moved; and tapping a trade in History > Activity
should open its chart: the holding while it is held, the whole trade once sold.
This runs the page's own script under node against made-up products and a
ledger, and checks the window, the marks and every route a tap can take.
"""
import io
import json
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(os.path.dirname(HERE), "docs", "index.html")

_HARNESS = r"""
const fs=require('fs'), vm=require('vm');
const [pagePath]=process.argv.slice(2);
process.on('unhandledRejection',e=>{ console.error('UNHANDLED', e&&e.stack||e); process.exit(3); });
const html=fs.readFileSync(pagePath,'utf8');
const src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
const els={};
const fake=()=>({innerHTML:'',textContent:'',style:{},dataset:{},
  classList:{add(){},remove(){},contains(){return false}},
  addEventListener(){},setAttribute(){},getAttribute(){return null},remove(){},
  appendChild(){},querySelector(){return null},querySelectorAll(){return []},
  closest(){return null},parentElement:null,getContext(){return null}});
const store={};
const ctx={console, setTimeout, clearTimeout, setInterval(){}, clearInterval(){},
  document:{querySelector:s=>(els[s]=els[s]||fake()), querySelectorAll:()=>[],
    getElementById:id=>(els['#'+id]=els['#'+id]||fake()), createElement:()=>fake(),
    body:fake(), head:fake()},
  localStorage:{getItem:k=>(k in store?store[k]:null), setItem:(k,v)=>{store[k]=String(v)}},
  addEventListener(){}, location:{reload(){}}, scrollY:0, alert(){}, confirm:()=>false,
  prompt:()=>null, navigator:{}, open(){}};
ctx.window=ctx;
// 300 weekdays of a stock that dips below its 200-day and back above it.
const days=[]; let t=Date.parse('2025-08-01T00:00:00Z');
while(days.length<300){ const d=new Date(t); if(d.getUTCDay()%6) days.push(d.toISOString().slice(0,10)); t+=864e5; }
const px=days.map((d,i)=> i<230 ? 100+i*0.2 : (i<245 ? 146-(i-230)*4 : 86+(i-245)*2));
const prod={prices:days.map((d,i)=>[d,+px[i].toFixed(2)]), sma200:[]};
ctx.fetch=(u)=>Promise.resolve(String(u).startsWith('products/')
  ? {ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(prod)),text:async()=>''}
  : {ok:false,status:404,json:async()=>({}),text:async()=>''});
vm.createContext(ctx);
vm.runInContext(src, ctx);
ctx.DAYS=days; ctx.PROD=prod;
vm.runInContext(String.raw`(async()=>{
  const tick=async()=>{ await new Promise(r=>setTimeout(r,0)); await new Promise(r=>setTimeout(r,0)); };
  await tick();
  loadChartLib=async()=>true;
  Chart=function(cv,cfg){ this.data=cfg.data; this.destroy=()=>{}; };
  const D=i=>DAYS[i];
  const R={};
  IDX=['AAA','BBB','CCC','DDD','EEE'].map(s=>({sym:s, market:'US', price:150}));
  DATA={positions:[], backtest_trades:[]};
  ADOPT=[]; ADOPT_OK=true; STOPS={AAA:[[D(260), 80],[D(280), 95]], BBB:[[D(150), 90]]}; STOPS_OK=true;
  const pos=(s,ac)=>({symbol:s, ib_symbol:s, qty:10, avg_cost:ac, ccy:'USD', entry:ac, stop:95});
  const fill=(s,i,side,q,pr,ref)=>({ts:D(i)+' 13:30:00', date:D(i), symbol:s, side, qty:q, price:pr, sec_type:'STK', order_ref:ref});
  const row=(i,a,s,q,st,extra)=>Object.assign({time:D(i)+' 23:35 UTC', action:a, symbol:s, qty:q, status:st, limit:'1', ccy:'USD', reason:'r'}, extra||{});
  BOT={updated:'2099-01-01 00:00 UTC', netliq:1, cash:{}, positions:[pos('AAA',111),pos('BBB',120),pos('CCC',150),pos('DDD',140)],
       activity:[
        row(149,'BUY','AAA',10,'sent'), row(199,'SELL','AAA',10,'sent'), row(259,'BUY','AAA',10,'sent'),
        Object.assign(row(262,'HALT','ENTRIES',0,'notice'),{ccy:'HKD'}),
        row(266,'BUY','ZZZ',5,'REJECTED'), row(267,'SELL','AAA',10,'REJECTED'),
        row(270,'BUY','ZZZ',5,'sent'),
        Object.assign(row(276,'ADOPT','EEE',10,'notice'),{reason:'your own IB buy, now managed by the bot: cut-loss 9, entry 10 ('+D(240)+')'}),
        Object.assign(row(277,'ADOPT','CCC',10,'notice'),{reason:'your own IB buy ... ('+D(295)+')'})]};
  FILLS=[fill('AAA',150,'BOT',10,130,'mps-1'), fill('AAA',201,'SLD',10,140,'mps-2'), fill('AAA',260,'BOT',10,110.5,'mps-3'),
         fill('BBB',150,'BOT',10,119,'mps-4'),
         fill('CCC',295,'BOT',10,149,null),
         fill('DDD',200,'BOT',10,130,'mps-5'),
         {ts:D(270)+' 13:30:00', date:D(270), symbol:'DDD', side:'SLD', qty:10, price:139, sec_type:'STK', order_ref:'mps-6'},
         {ts:D(270)+' 15:00:00', date:D(270), symbol:'DDD', side:'BOT', qty:10, price:141, sec_type:'STK', order_ref:'mps-7'},
         fill('EEE',240,'BOT',10,90,null), fill('EEE',280,'SLD',10,130,'mps-8')];
  renderPositions();
  async function sheet(sym){
    POS_SHEET=sym; POS_CHART=null;
    renderPosSheet(JSON.parse(JSON.stringify(PROD))); await tick();
    const ds=POS_CHART?POS_CHART.data.datasets:[];
    const pick=l=>{ const d=ds.find(x=>x.label===l); return d?d.data.map((v,i)=>v==null?null:[i,v]).filter(Boolean):null; };
    return {labels:ds.map(d=>d.label), first:POS_CHART.data.labels[0], n:POS_CHART.data.labels.length,
            cross:pick('Crossed the 200-day'), bought:pick('Bought'), sold:pick('Sold (part)'),
            entry0:(pick('Entry (you paid)')||[])[0]||null, cut:pick('Cut-loss (as it moved)'),
            html:document.querySelector('#pos-sheet').innerHTML};
  }
  R.AAA=await sheet('AAA'); R.BBB=await sheet('BBB'); R.CCC=await sheet('CCC'); R.DDD=await sheet('DDD');
  // the crossings sigFacts finds, to check the dots land exactly on them
  R.cross=sigFacts(JSON.parse(JSON.stringify(PROD))).cross.map(c=>c.i);
  // Activity rows and every tap route
  renderActivityMode('');
  R.actHtml=document.querySelector('#v-history').innerHTML;
  R.tap=ACT_TAP.map(t=>t?{side:t.side, d:t.d, sym:t.sym, rej:!!t.rejected}:null);
  const routes=[];
  for(let n=0;n<ACT_TAP.length;n++){
    POS_SHEET=null; TRADE_KEY=null;
    if(ACT_TAP[n]) actTap(n);
    await tick();
    routes.push({n, pos:POS_SHEET, trade:TRADE_KEY, note:(TRADE_KEY||'').startsWith('note|')
      ? document.querySelector('#trade-sheet').innerHTML : null});
  }
  R.routes=routes;
  // no ledger: says so instead of guessing
  const keep=FILLS; FILLS=[]; POS_SHEET=null; TRADE_KEY=null; refreshFills=()=>{};
  actTap(ACT_TAP.findIndex(t=>t&&t.side==='SELL'&&!t.rejected)); await tick();
  R.noLedger={pos:POS_SHEET, html:document.querySelector('#trade-sheet').innerHTML}; FILLS=keep;
  // the trade sheet still shows what the engine saw (shared rows)
  TRADE_KEY='AAA|'+D(201);
  renderTradeSheet(JSON.parse(JSON.stringify(PROD)), 'AAA', D(201), null, 'AAA');
  R.trade=document.querySelector('#trade-sheet').innerHTML;
  R.days={sell:D(201), d130:D(130), d240:D(240), d200:D(200)};
  // what became of each order, publish by publish (t3): TBF as it went on
  // 16-18 Dec 2026, then a Friday night, a part fill, a sale and the cases it must not claim.
  const O=(time,action,symbol,qty,ccy,status)=>({time,action,symbol,qty,ccy,status:status||'sent',limit:'25.6',reason:'r'});
  const F=(ts,symbol,side,qty,price,ccy)=>({ts,date:ts.slice(0,10),symbol,side,qty,price,ccy,sec_type:'STK',order_ref:'mps-9'});
  const P=(s,q,ac,ccy)=>({symbol:s,ib_symbol:s,qty:q,avg_cost:ac,ccy,entry:ac,stop:null});
  const see=(updated,positions,fills,activity,at)=>{
    BOT={updated,netliq:1,cash:{},positions,activity,v19:{at:at||'2026-12-18 10:00 UTC'}}; FILLS=fills; ACT_LEDGER=null;
    const act=historyRows().reverse(), rc=reconcileFills(act), oc=orderOutcomes(act,rc);
    renderActivityMode('');
    const rows=document.querySelector('#v-history').innerHTML.split('<div class="list-row').slice(1);
    return act.map((x,i)=>{ const o=oc.get(i), m=(rows[i]||'').match(/(✓ FILLED[^<]*|◐ PART[^<]*|✕ NOT FILLED|→ SENT|⚠️ REJECTED)/g);
      return [x.symbol, x.time.slice(5,10), o?o.k:null, o?o.day||null:null, m?m.join(' + '):null, (rows[i]||'').split('r<br>')[1]||'']; }); };
  const seed=[F('2026-07-23 13:30','OLD','BOT',1,1,'USD'),F('2026-07-24 13:30','OLD','SLD',1,1,'USD')];
  const two=[O('2026-12-16 23:36 UTC','BUY','TBF',263,'USD'), O('2026-12-17 23:35 UTC','BUY','TBF',259,'USD')];
  const ST=R.st={};
  ST.before=see('2026-12-18 13:25 UTC',[],seed,two);
  ST.held=see('2026-12-18 15:25 UTC',[P('TBF',259,25.845,'USD')],seed,two);
  POS_SHEET=null; TRADE_KEY=null; actTap(1); await tick();
  ST.tapNone=[POS_SHEET,TRADE_KEY,document.querySelector('#trade-sheet').innerHTML];
  ST.recorded=see('2026-12-18 23:36 UTC',[P('TBF',259,25.845,'USD')],seed.concat(F('2026-12-18 14:30','TBF','BOT',259,25.84,'USD')),two);
  ST.part=see('2026-12-18 15:25 UTC',[P('TBF',100,25.845,'USD')],seed,two);
  // Friday night: the order's market is Monday's. Japan's session ends 06:30 UTC, Paris' 16:30.
  const fri=[O('2026-12-11 23:35 UTC','BUY','9843',100,'JPY'),O('2026-12-11 23:35 UTC','SELL','WKL',22,'EUR'),O('2026-12-11 23:35 UTC','BUY','KO',5,'USD')];
  const wk=[F('2026-12-01 08:00','WKL','BOT',22,90,'EUR')], wp=P('WKL',22,90,'EUR');
  ST.sunday=see('2026-12-13 12:25 UTC',[wp],seed.concat(wk),fri,'2026-12-12 10:00 UTC');
  ST.monday=see('2026-12-14 07:25 UTC',[wp],seed.concat(wk),fri,'2026-12-12 10:00 UTC');
  ST.sold=see('2026-12-14 08:25 UTC',[],seed.concat(wk),fri,'2026-12-12 10:00 UTC');
  POS_SHEET=null; TRADE_KEY=null; actTap(ACT_TAP.findIndex(t=>t&&t.sym==='WKL')); await tick();
  ST.tapSold=document.querySelector('#trade-sheet').innerHTML;
  // shares the last run should have recorded already are not an old order's: nothing is claimed
  ST.hand=see('2026-12-18 22:25 UTC',[P('TBF',50,25,'USD')],seed,two.slice(0,1));
  // the ledger is newer than the holdings file: nothing is claimed for that symbol
  ST.race=see('2026-12-18 14:25 UTC',[],seed.concat(F('2026-12-18 14:30','TBF','BOT',259,25.84,'USD')),[O('2026-12-17 23:35 UTC','SELL','TBF',259,'USD')]);
  ST.old=see('2026-12-18 22:25 UTC',[],seed,[O('2026-07-22 23:35 UTC','SELL','WEN',100,'USD','ok'),O('2026-12-17 23:35 UTC','BUY','BAD',1,'USD','REJECTED')]);
  ST.noLedger=see('2026-12-18 22:25 UTC',[],[],two);
  // the cases two reviewers raised (18 Dec 2026). L: an order with its own limit
  const L=(o,limit)=>Object.assign(o,{limit}), B=(d,q,s,c)=>O(d+' 23:35 UTC','BUY',s||'TBF',q,c||'USD');
  const tf=(ts,q,side)=>F(ts,'TBF',side||'BOT',q,25.84,'USD');
  // sent on 24 Dec: the market is shut on the 25th, so it trades on the 28th
  const xm=[B('2026-12-24',20)];
  ST.xmas=[see('2026-12-25 21:25 UTC',[],seed,xm,'2026-12-25 12:00 UTC')[0], see('2026-12-28 15:25 UTC',[P('TBF',20,25.85,'USD')],seed,xm,'2026-12-28 12:00 UTC')[0]];
  // a top-up whose market has not opened, with a ledger copy one publish old
  ST.topup=see('2026-12-17 23:37 UTC',[P('TBF',200,25,'USD')],seed,[B('2026-12-16',200),B('2026-12-17',50)],'2026-12-17 23:35 UTC');
  // a 2:1 split: the holdings doubled and no order did it
  ST.split=see('2026-12-18 21:25 UTC',[P('TBF',200,12,'USD')],seed.concat(tf('2026-12-10 14:30',100)),[B('2026-12-17',30)]);
  ST.splitSell=see('2026-12-18 21:25 UTC',[P('TBF',150,12,'USD')],seed.concat(tf('2026-12-10 14:30',100)),[O('2026-12-17 23:35 UTC','SELL','TBF',50,'USD')]);
  // the limit buy missed and the owner bought the same number by hand, dearer than the limit
  ST.dear=see('2026-12-17 16:25 UTC',[P('TBF',263,25.905,'USD')],seed,[L(O('2026-12-16 23:36 UTC','BUY','TBF',263,'USD'),25.63)],'2026-12-17 10:00 UTC');
  // a waiting top-up and a phone sale of the same name: the holdings cannot separate them
  const both=[B('2026-12-17',50),O('2026-12-18 11:00 UTC','SELL','TBF',100,'USD')], h100=seed.concat(tf('2026-12-10 14:30',100));
  ST.both=[see('2026-12-18 13:25 UTC',[P('TBF',100,25,'USD')],h100,both), see('2026-12-18 15:25 UTC',[P('TBF',50,25,'USD')],h100,both), see('2026-12-18 21:25 UTC',[P('TBF',50,25,'USD')],h100,both)];
  // Golden Week: Tokyo is shut 3-5 May, so Friday's order trades the Thursday after
  ST.golden=see('2027-05-06 10:25 UTC',[P('9843',100,3470,'JPY')],seed.concat(F('2027-05-06 00:00','9843','BOT',100,3470,'JPY')),[B('2027-04-30',100,'9843','JPY')],'2027-05-06 10:00 UTC');
  // one ticker, two listings: Tokyo's traded, Hong Kong's did not
  ST.twins=see('2026-12-18 10:25 UTC',[P('2269',100,3470,'JPY')],seed.concat(F('2026-12-18 00:00','2269','BOT',100,3470,'JPY')),
    [B('2026-12-17',100,'2269','JPY'),O('2026-12-17 23:36 UTC','BUY','2269',500,'HKD')]);
  // prices and quantities
  ST.early=see('2026-12-17 21:10 UTC',[],seed,two.slice(0,1),'2026-12-17 12:00 UTC');
  ST.added=see('2026-12-18 15:25 UTC',[P('TBF',300,25,'USD')],seed.concat(tf('2026-12-10 14:30',41)),two.slice(1));
  ST.partSell=see('2026-12-18 15:25 UTC',[P('TBF',50,25,'USD')],h100,[O('2026-12-17 23:35 UTC','SELL','TBF',50,'USD')]);
  // 100 bought and 100 sold: the holdings did not move, and neither order reads NOT FILLED
  ST.wash=see('2026-12-18 21:25 UTC',[P('TBF',100,25,'USD')],h100,[B('2026-12-17',100),both[1]]);
  const some=seed.concat(tf('2026-12-18 14:30',100));
  ST.ledgerPart=[[100,21],[150,15],[259,15]].map(([q,h])=>see('2026-12-18 '+h+':25 UTC',[P('TBF',q,25.845,'USD')],some,two.slice(1))[0]);
  ST.pair=see('2026-12-18 15:25 UTC',[P('TBF',522,25,'USD')],seed,[O('2026-12-18 14:31 UTC','BUY','TBF',263,'USD'),two[1]]);
  ST.suffix=see('2026-12-18 07:25 UTC',[Object.assign(P('9843',100,3470,'JPY'),{symbol:'9843.T'})],seed,[L(B('2026-12-17',100,'9843','JPY'),3480)]);
  ST.future=see('2026-12-17 23:25 UTC',[P('TBF',259,25,'USD')],seed,two.slice(1));
  ST.noPos=see('2026-12-18 22:25 UTC',undefined,seed,two.slice(1));
  // an unfilled sale of a held name still opens the holding
  see('2026-12-18 22:25 UTC',[P('TBF',100,25,'USD')],h100,[O('2026-12-17 23:35 UTC','SELL','TBF',40,'USD')]);
  POS_SHEET=null; TRADE_KEY=null; actTap(0); await tick(); ST.tapHeldSell=[POS_SHEET,TRADE_KEY];
  // the ledger did not load: the page says so; and a ledger not asked for yet says nothing
  see('2026-12-18 22:25 UTC',[],[],two); ST.warn=document.querySelector('#v-history').innerHTML.includes('record of fills did not load');
  see('2026-12-18 22:25 UTC',[],seed,two); ST.noWarn=document.querySelector('#v-history').innerHTML.includes('record of fills did not load');
  const at=(d,c)=>{ const s=orderSession(Date.parse(d),c); return s&&[new Date(s.open).toISOString().slice(0,16),new Date(s.end).toISOString().slice(0,16),s.day]; };
  ST.ses={summer:at('2026-07-01T23:35:00Z','USD'), inday:at('2026-12-16T15:00:00Z','USD')};
  for(const c of ['USD','JPY','HKD','GBP','EUR']) ST.ses[c]=at('2026-12-17T23:35:00Z',c);
  // a browser without the Swedish date format must not hang the page
  const keepL=Date.prototype.toLocaleString; Date.prototype.toLocaleString=()=>'12/17/2026, 6:35:00 PM';
  ST.ses.odd=orderSession(Date.parse('2026-12-17T23:35:00Z'),'USD'); Date.prototype.toLocaleString=keepL;
  console.log('@@'+JSON.stringify(R)+'@@');
})()`, ctx);
"""


def run():
    node = shutil.which("node") or shutil.which(os.environ.get("MPS_NODE") or "")
    if not node:
        return None
    tmp = tempfile.mkdtemp(prefix="mps-tradecharts-")
    try:
        js = os.path.join(tmp, "h.js")
        io.open(js, "w", encoding="utf-8").write(_HARNESS)
        p = subprocess.run([node, js, PAGE], capture_output=True, timeout=120)
        out = p.stdout.decode("utf-8", "replace")
        assert p.returncode == 0 and "@@" in out, p.stderr.decode("utf-8", "replace")[-2500:]
        return json.loads(out.split("@@")[1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def t1_holding_chart(R):
    A, B, C, D_, d = R["AAA"], R["BBB"], R["CCC"], R["DDD"], R["days"]
    for want in ("Price", "200-day average", "50-day average", "Crossed the 200-day",
                 "Cut-loss (as it moved)", "Entry (you paid)", "Bought"):
        assert want in A["labels"], "holding chart lost %r: %r" % (want, A["labels"])
    # a long hold opens 20 sessions before the buy (bought at 150 -> from 130, 170 bars)
    assert B["first"] == d["d130"] and B["n"] == 170, (B["first"], B["n"])
    assert B["bought"] == [[20, 119.0]] and B["entry0"] == [20, 120.0], (B["bought"], B["entry0"])
    # a young one reaches back to 60 sessions (bought at 295 -> from 240)
    assert C["first"] == d["d240"] and C["n"] == 60 and C["bought"] == [[55, 149.0]], C["bought"]
    assert "only 5 daily closes" in C["html"], "young note missing"
    # AAA (bought at 260): the dots sit exactly on the crossings inside the window
    want = sorted(i - 240 for i in R["cross"] if i >= 240)
    assert [i for i, _ in (A["cross"] or [])] == want and want, (A["cross"], want)
    assert A["cut"][0][0] == 20, "the cut-loss line does not start on the buy day: %r" % A["cut"][:2]
    assert "What the engine saw when it bought" in A["html"] and "Oversold dip: RSI(3)" in A["html"]
    assert "Last crossed the 200-day" in A["html"] and "50-day vs 200-day" in A["html"]
    # bought by hand (no bot order ref): named for what it is
    assert "The signal close before your buy" in C["html"] and "What the engine saw" not in C["html"]
    # a same-day sell-out and re-buy: the old lot's exit is not drawn on the new holding
    assert D_["sold"] is None and D_["bought"] and len(D_["bought"]) == 1, (D_["sold"], D_["bought"])
    print("t1 the holding chart: every signal line, the window from 20 sessions before the buy "
          "(60 for a young one), crossings exactly, the lot's own fills only OK")


def t2_activity_taps(R):
    # newest first: CCC bought by hand, ADOPT CCC, ADOPT EEE, ZZZ buy (no fill), AAA sell
    # (refused), ZZZ buy (refused), HALT, AAA buy (held), EEE bought by hand (later sold),
    # AAA sell, AAA old buy (closed)
    sides = [t and (t["side"] + ("!" if t["rej"] else "")) for t in R["tap"]]
    assert sides == ["BUY", "ADOPT", "ADOPT", "BUY", "SELL!", "BUY!", None, "BUY", "BUY", "SELL", "BUY"], sides
    assert R["actHtml"].count('onclick="actTap(') == 10, "only trade rows are tappable"
    assert "order:1;flex:none" in R["actHtml"], "the Chart hint is not on the right edge"
    r = {x["n"]: x for x in R["routes"]}
    sell = "AAA|" + R["days"]["sell"]
    assert r[0]["pos"] == "CCC", "a hand buy still held does not open its holding"
    assert r[1]["pos"] == "CCC", "a held take-over does not open its holding"
    assert r[2]["trade"] and r[2]["trade"].startswith("EEE|"), "a sold take-over does not open its trade: %r" % r[2]
    assert r[3]["trade"] == "note|ZZZ" and "No fill is recorded" in r[3]["note"], r[3]
    assert r[4]["pos"] == "AAA", "a refused sell of a held stock should open the holding"
    assert r[5]["trade"] == "note|ZZZ" and "IB refused this order" in r[5]["note"], r[5]
    assert r[7]["pos"] == "AAA", "a buy still held does not open the holding"
    assert r[8]["trade"] == r[2]["trade"], "a hand buy later sold does not open its whole trade: %r" % r[8]
    assert r[9]["trade"] == sell, "a sell does not open its disposal: %r" % r[9]
    assert r[10]["trade"] == sell, "a closed buy does not open its whole trade: %r" % r[10]
    nl = R["noLedger"]
    assert nl["pos"] is None and "has not loaded yet" in nl["html"], "no ledger: should say so"
    assert "Oversold dip: RSI(3) under 25" in R["trade"] and "52-week high" in R["trade"], \
        "the trade sheet lost the engine-saw rows"
    print("t2 every Activity trade opens its holding or its whole trade; refused orders, a sold "
          "take-over, an unfilled order and a missing ledger each say so; notices stay untappable OK")


def t3_order_outcomes(R):
    S = R["st"]
    cols = lambda k: [tuple(r[:5]) for r in S[k]]
    # newest first. 17 Dec's order waits for its market; 16 Dec's ended on 17 Dec with no trade
    assert cols("before") == [("TBF", "12-17", "wait", "2026-12-18", "→ SENT"),
                              ("TBF", "12-16", "none", "2026-12-17", "✕ NOT FILLED")], S["before"]
    assert "Not filled yet; ends at the close on 18 Dec" in S["before"][0][5]
    assert "No trade by the close on 17 Dec" in S["before"][1][5]
    # the shares are in the holdings an hour later, hours before the ledger has the fill
    assert cols("held") == [("TBF", "12-17", "held", "2026-12-18", "✓ FILLED ≈ 25.85"),
                            ("TBF", "12-16", "none", "2026-12-17", "✕ NOT FILLED")], S["held"]
    assert "Read from your holdings, commission included" in S["held"][0][5]
    pos, key, html = S["tapNone"]
    assert pos is None and key == "note|TBF" and "No fill is recorded for this order by the close on 17 Dec" in html, \
        "an unfilled order opens the later order's holding: %r" % [pos, key]
    # then IB's own price takes over
    assert cols("recorded") == [("TBF", "12-17", None, None, "✓ FILLED @ 25.84"),
                                ("TBF", "12-16", "none", "2026-12-17", "✕ NOT FILLED")], S["recorded"]
    assert cols("part")[0][4] == "◐ PART-FILLED 100/259 ≈ 25.85", S["part"]
    # a Friday-night order belongs to Monday's session, each market by its own close
    assert [r[2:5] for r in S["sunday"]] == [["wait", "2026-12-14", "→ SENT"]] * 3, S["sunday"]
    by = {r[0]: r[2:5] for r in S["monday"]}
    assert by["9843"] == ["none", "2026-12-14", "✕ NOT FILLED"] and by["WKL"][0] == by["KO"][0] == "wait", by
    by = {r[0]: r for r in S["sold"]}
    assert by["WKL"][2] == "held" and by["WKL"][4] == "✓ FILLED", by       # a sale: no price to show yet
    assert "Read from your holdings; IB" in by["WKL"][5] and "This order has filled" in S["tapSold"]
    # never claimed: shares older than the last run's sweep, a ledger newer than the holdings,
    # rows from before 'sent' existed, a refused order, no ledger at all
    assert cols("hand") == [("TBF", "12-16", None, None, "→ SENT")], S["hand"]
    assert cols("race") == [("TBF", "12-17", None, None, "→ SENT")], S["race"]
    assert [r[2:5] for r in S["old"]] == [[None, None, "⚠️ REJECTED"], [None, None, "→ SENT"]], S["old"]
    assert [r[2:5] for r in S["noLedger"]] == [[None, None, "→ SENT"]] * 2, S["noLedger"]
    one = lambda r: tuple(r[2:5:2])                                        # (k, pill)
    # a market holiday: not filled, until it trades at the next open, after a run has passed it by
    assert [one(r) for r in S["xmas"]] == [("none", "✕ NOT FILLED"), ("held", "✓ FILLED ≈ 25.85")], S["xmas"]
    # never FILLED before its market has opened: last night's order takes the shares
    assert [one(r) for r in S["topup"]] == [("wait", "→ SENT"), ("held", "✓ FILLED ≈ 25")], S["topup"]
    # a gap the open orders cannot explain is nobody's, on either side
    assert one(S["split"][0]) == one(S["splitSell"][0]) == (None, "→ SENT"), (S["split"], S["splitSell"])
    assert one(S["dear"][0]) == (None, "→ SENT"), S["dear"]
    assert [[one(r) for r in x] for x in S["both"]] == [[("wait", "→ SENT")] * 2, [(None, "→ SENT")] * 2,
                                                        [(None, "→ SENT")] * 2], S["both"]
    assert [one(r) for r in S["wash"]] == [(None, "→ SENT")] * 2, S["wash"]
    assert S["golden"][0][4] == "✓ FILLED @ 3470", S["golden"]
    assert [r[4] for r in S["twins"]] == ["✕ NOT FILLED", "✓ FILLED @ 3470"], S["twins"]
    assert one(S["early"][0]) == ("wait", "→ SENT"), "claimed ten minutes after the close: %r" % S["early"]
    # the holding's average is this order's price only when the whole holding came from it
    assert S["added"][0][4] == S["partSell"][0][4] == "✓ FILLED", (S["added"], S["partSell"])
    assert [r[4] for r in S["ledgerPart"]] == ["◐ PART-FILLED 100/259 @ 25.84", "◐ PART-FILLED 150/259",
                                               "✓ FILLED"], S["ledgerPart"]
    assert [r[4] for r in S["pair"]] == ["✓ FILLED", "✓ FILLED"], S["pair"]
    assert S["suffix"][0][4] == "✓ FILLED ≈ 3470", S["suffix"]
    assert one(S["future"][0]) == one(S["noPos"][0]) == (None, "→ SENT"), (S["future"], S["noPos"])
    assert S["tapHeldSell"] == ["TBF", None], S["tapHeldSell"]
    assert S["warn"] is True and S["noWarn"] is False
    # each market's session, in UTC: summer time, an order placed while trading, and all five
    assert S["ses"] == {
        "summer": ["2026-07-02T13:30", "2026-07-02T20:00", "2026-07-02"],
        "inday": ["2026-12-16T14:30", "2026-12-16T21:00", "2026-12-16"],
        "USD": ["2026-12-18T14:30", "2026-12-18T21:00", "2026-12-18"],
        "JPY": ["2026-12-18T00:00", "2026-12-18T06:30", "2026-12-18"],
        "HKD": ["2026-12-18T01:30", "2026-12-18T08:10", "2026-12-18"],
        "GBP": ["2026-12-18T08:00", "2026-12-18T16:30", "2026-12-18"],
        "EUR": ["2026-12-18T08:00", "2026-12-18T16:30", "2026-12-18"], "odd": None}, S["ses"]
    print("t3 History says what became of each order: filled from the holdings before the ledger has "
          "it, not filled once its market has closed, waiting until then, and nothing it cannot know OK")


if __name__ == "__main__":
    R = run()
    if R is None:
        print("t1-t3 node not on PATH - the page's script was NOT run")
        print("ALL TRADE CHART TESTS EXCEPT THE PAGE SCRIPT (t1-t3: no node) - PARTIAL PASS")
    else:
        t1_holding_chart(R)
        t2_activity_taps(R)
        t3_order_outcomes(R)
        print("ALL TRADE CHART TESTS PASS")
