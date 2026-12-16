#!/usr/bin/env python3
"""Golden tests: V19's fund cards and the position cards of holdings the bot runs under V19.

Run from this directory:  python test_v19_fund_cards.py

The owner, 16 Dec 2026: "can the position cards build?" What must stay true:
  * Search tab: each of V19's funds (data.json "v19_funds", engine/v19_funds.py) is listed with a
    "V19 fund" pill, never a D3+E1 badge, and opens a fund card - what it is, its issuer, its
    role and cap in V19, its weight in V19's book (target_after_next_open, else stocks + etfs;
    "not in V19's book" with 0%; said so while the book loads or when it cannot be read) - from
    funds/<sym>.json, never products/. A fund card shows no D3+E1 signal, score or cut-loss;
    every file value is escaped, and only an https source becomes a link. No price file: the
    card without a chart.
  * Positions, V19 mode: a fund held under V19 has a fund line (group, issuer, V19 role, cap,
    target), "Cut-loss · V19" with none for a fund and no time limit; a V19 stock keeps V19's
    stop, no 60-day limit and V19's own 180-day exit. EVERY bot card (data-v19) - the owner's
    hand-bought MSFT handed to the bot included (review 2026-12-16: ib_bot runs no D3+E1 exit
    in V19 mode, and V19 counts a handed-over holding as its own) - gets no 200-day or
    trailing-stop warning, only its cut-loss, checked without fetching a product card. An
    original-model holding still says V19's evening run sells it.
  * The owner's own phone-recorded holdings (not bot cards), and every holding while the bot
    runs D3+E1, keep their card and exitAlert's warnings exactly as before. With D3+E1 live,
    Search is as before too: a universe fund keeps its badge and products/ card, V19's other
    funds are not listed or counted, and no position card has a fund line.
  * A V19 fund's trade sheet: the line comes from who opened the lot (its opening fill's order
    ref and the bot's activity row), never the symbol alone - a sleeve buy says so and drops
    the original model's checks; a stock-book buy names its signal and keeps them; a buy by
    hand or by the original model is the sheet as before.
  * A build with no "v19_funds" leaves every card as it was; nothing here throws.
  * Phone width (320-400 px) and dark mode: the fund blocks wrap, set no width, and use the
    theme's colours.
Like the other page suites, the page's own script runs under node (stub DOM, stub fetch). Set
MPS_NODE when node is not on the PATH; without node the page checks are skipped and say so,
and the text checks run everywhere.
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "docs", "index.html")
sys.path.insert(0, os.path.join(ROOT, "engine"))

import v19_funds as VF                                   # noqa: E402

FUNDS_FILE = os.path.join(ROOT, "data", "v19_funds.json")


def funds_payload():
    """data.json "v19_funds" as the build writes it (engine/v19_funds.build_fund_cards)."""
    out = {}
    for sym, f in VF.load_funds(FUNDS_FILE).items():
        out[sym] = dict(f, last_close="2026-12-17", chart=True)
    assert len(out) == 13
    # one hostile entry, as a broken or tampered build could publish it
    out["XSS"] = dict(out["TBF"], name="<img src=x onerror=alert(1)>", issuer="<b>Evil</b> & co",
                      what="<script>alert(2)</script>", role="<i>r</i>", cap="<u>c</u>",
                      role_short="<s>s</s>", source="javascript:alert(3)", group="<em>G</em>")
    return out


def price_file(sym, n=320, px=25.0):
    from datetime import date, timedelta
    d, days = date(2026, 12, 17), []
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d -= timedelta(days=1)
    days.reverse()
    prices = [[x, round(px * (1 + 0.001 * i), 4)] for i, x in enumerate(days)]
    s200 = [[x, round(px * (1 + 0.001 * (i - 100)), 4)] for i, x in enumerate(days) if i >= 199]
    return {"sym": sym, "name": "n", "market": "BOND", "kind": "v19_fund",
            "generated_at": "2026-12-17T21:00:00Z", "prices": prices, "sma200": s200, "fund": None}


BOOK = {"schema": "v19_target_book/1", "model": "V19-Cap30-Live", "as_of_bar": "2026-12-15",
        "decided_on_close": "2026-12-15", "generated_utc": "2026-12-15T22:41:00Z",
        "stocks": [{"ticker": "7832.T", "market": "JP", "weight_pct": 3.89, "stop": 6854.955}],
        "etfs": [{"ticker": "TBF", "weight_pct": 29.54}, {"ticker": "USDU", "weight_pct": 24.65},
                 {"ticker": "BIL", "weight_pct": 2.84}],
        "target_after_next_open": [
            {"ticker": "TBF", "market": "US", "kind": "etf", "weight_pct": 29.54, "stop": None},
            {"ticker": "USDU", "market": "US", "kind": "etf", "weight_pct": 24.65, "stop": None},
            {"ticker": "BIL", "market": "US", "kind": "etf", "weight_pct": 2.84, "stop": None},
            {"ticker": "3042.HK", "market": "HK", "kind": "stock", "weight_pct": 4.1, "stop": 9.12},
            {"ticker": "7832.T", "market": "JP", "kind": "stock", "weight_pct": 3.89, "stop": 6854.955}],
        "target_cash_pct": 23.23}

# The bot's holdings: a V19 fund, a V19 stock, an original-model stock the bot now runs under
# V19, the owner's own MSFT (bought by hand in IB) and a fund the book no longer holds.
POS = [{"symbol": "TBF", "ib_symbol": "TBF", "qty": 260, "avg_cost": 25.1, "ccy": "USD",
        "entry": 25.1, "stop": None, "model": "V19"},
       {"symbol": "7832.T", "ib_symbol": "7832", "qty": 100, "avg_cost": 7000, "ccy": "JPY",
        "entry": 7000, "stop": 6854.955, "model": "V19"},
       {"symbol": "ACN", "ib_symbol": "ACN", "qty": 6, "avg_cost": 250.0, "ccy": "USD",
        "entry": 250.0, "stop": 220.26},
       {"symbol": "MSFT", "ib_symbol": "MSFT", "qty": 2, "avg_cost": 517.94, "ccy": "USD",
        "entry": 521.08, "stop": 481.29},
       {"symbol": "SLV", "ib_symbol": "SLV", "qty": 50, "avg_cost": 30.0, "ccy": "USD",
        "entry": 30.0, "stop": None}]


def _fill(day, sym, qty, price, ccy, ref):
    return {"execId": sym + day, "date": day, "ts": day + " 14:30", "symbol": sym, "sec_type": "STK",
            "side": "BOT", "qty": qty, "price": price, "ccy": ccy, "commission": 1.0,
            "commission_ccy": ccy, "source": "api", "flags": [], "order_ref": ref}


FILLS = [_fill("2026-12-17", "TBF", 260, 25.1, "USD", "mps-1-B-20261216233546"),
         _fill("2026-12-17", "7832", 100, 7000, "JPY", "mps-2-B-20261216233546"),
         _fill("2026-11-20", "ACN", 6, 250.0, "USD", "mps-3-B-20261119233546"),
         _fill("2026-10-23", "MSFT", 2, 517.44, "USD", None),          # by hand in IB
         _fill("2026-12-10", "SLV", 50, 30.0, "USD", "mps-4-B-20261209233546")]

IDX = [{"sym": "ACN", "name": "Accenture", "market": "US", "action": "WAIT", "regime": "down", "price": 240.0},
       {"sym": "MSFT", "name": "Microsoft", "market": "US", "action": "BUY", "regime": "up", "price": 500.0},
       {"sym": "7832.T", "name": "BANDAI NAMCO", "market": "JP", "action": "WAIT", "regime": "up", "price": 7100.0},
       {"sym": "SLV", "name": "iShares Silver Trust", "market": "ETF", "action": "WATCH", "regime": "up",
        "price": 31.0, "fund": True, "universe": True},
       {"sym": "GLD", "name": "SPDR Gold Trust", "market": "ETF", "action": "HOLD", "regime": "up",
        "price": 300.0, "fund": True, "universe": True},
       {"sym": "QQQ", "name": "Invesco QQQ", "market": "ETF", "action": "WATCH", "regime": "up",
        "price": 500.0, "fund": True, "universe": True},
       {"sym": "XLK", "name": "Technology Select Sector SPDR", "market": "ETF", "action": "HOLD",
        "regime": "up", "price": 250.0, "fund": True, "universe": True},
       {"sym": "SMH", "name": "VanEck Semiconductor", "market": "ETF", "action": "HOLD", "regime": "up",
        "price": 280.0, "fund": True, "universe": True},
       {"sym": "USDU", "name": "WisdomTree Bloomberg U.S. Dollar Bullish Fund", "market": "MACRO",
        "action": "", "regime": None, "price": 28.0, "fund": True},
       {"sym": "TBF", "name": "ProShares Short 20+ Year Treasury", "market": "BOND", "action": "",
        "regime": None, "price": 25.4, "fund": True},
       {"sym": "AAPL", "name": "Apple", "market": "US", "action": "BUY", "regime": "up", "price": 200.0}]

# a product card that makes exitAlert warn: below its 200-day average, and a trail above the stop
PRODUCT = {"card": {"sma200": 260.0, "atr": 2.0, "action": "WAIT", "regime": "down"}}
PRODUCT_TRAIL = {"card": {"sma200": 100.0, "atr": 2.0}}

def _sold(day, sym, qty, price, ref):
    return dict(_fill(day, sym, qty, price, "USD", ref), side="SLD", execId=sym + day + "S")


# Sales of V19's funds for the trade sheet, each lot opened differently: a sleeve buy (USDU) and
# a stock-book buy (GLD) by V19 - placed after V19 took over (16 Dec 10:00 UTC) with the bot's
# activity row naming the rule; a V19 buy with no activity row left (SMH); QQQ bought by hand;
# XLK bought by the original model on 7 Dec.
TRADE_FILLS = [_fill("2026-12-17", "USDU", 100, 28.0, "USD", "mps-USDU-B-20261216233546"),
               _sold("2026-12-17", "USDU", 100, 28.2, "mps-USDU-S-20261217233546"),
               _fill("2026-12-17", "GLD", 3, 300.0, "USD", "mps-GLD-B-20261216233547"),
               _sold("2026-12-17", "GLD", 3, 302.0, "mps-GLD-S-20261217233546"),
               _fill("2026-12-17", "SMH", 3, 280.0, "USD", "mps-SMH-B-20261216233548"),
               _sold("2026-12-17", "SMH", 3, 281.0, "mps-SMH-S-20261217233546"),
               _fill("2026-12-10", "QQQ", 1, 500.0, "USD", "hand-1"),
               _sold("2026-12-17", "QQQ", 1, 505.0, "hand-2"),
               _fill("2026-12-08", "XLK", 2, 250.0, "USD", "mps-XLK-B-20261207233546"),
               _sold("2026-12-17", "XLK", 2, 251.0, "mps-XLK-S-20261216233546")]
ACTIVITY = [{"time": "2026-12-07 23:35 UTC", "action": "BUY", "qty": 2, "symbol": "XLK", "limit": "251",
             "ccy": "USD", "reason": "entry signal E, score 70", "status": "sent", "error": ""},
            {"time": "2026-12-16 23:35 UTC", "action": "BUY", "qty": 100, "symbol": "USDU", "limit": "28.1",
             "ccy": "USD", "reason": "V19 entry: V19 entry at the next open (ETF sleeve rebalance)",
             "status": "sent", "error": ""},
            {"time": "2026-12-16 23:35 UTC", "action": "BUY", "qty": 3, "symbol": "GLD", "limit": "301",
             "ccy": "USD", "reason": "V19 entry: V19 entry at the next open (entry signal D3-Brk)",
             "status": "sent", "error": ""},
            # another day's V19 row for QQQ: never read as the hand buy's origin
            {"time": "2026-12-16 23:35 UTC", "action": "BUY", "qty": 1, "symbol": "QQQ", "limit": "501",
             "ccy": "USD", "reason": "V19 entry: V19 entry at the next open (ETF sleeve rebalance)",
             "status": "sent", "error": ""}]

# the owner's own holding, recorded on the phone (not a bot card)
LOCAL = [{"sym": "AAPL", "name": "Apple", "entry": 180.0, "qty": 1, "entry_date": "2026-12-01",
          "target": None, "stop": 170.0, "sleeve": "DIP"}]

V19_BLOCK = {"mode": "live", "at": "2026-12-17 23:35 UTC", "book_as_of": "2026-12-15",
             "settled_close": "2026-12-16", "stale": False, "orders": [], "results": [],
             "stop_checks": [{"symbol": "7832.T", "stop_from": "V19 book", "stop": 6854.955},
                             {"symbol": "ACN", "stop_from": "stored D3+E1 stop", "stop": 220.26},
                             {"symbol": "TBF", "stop_from": "stored D3+E1 stop", "stop": None}]}

_HARNESS = r"""
const fs=require('fs'), vm=require('vm');
const [pagePath, fixPath]=process.argv.slice(2);
const REJ=[]; let TESTING=false;
process.on('unhandledRejection',e=>{ if(TESTING) REJ.push(String(e&&e.stack||e)); });
const html=fs.readFileSync(pagePath,'utf8');
const src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
const els={}, store={};
const fake=()=>({innerHTML:'',textContent:'',style:{},dataset:{},value:'',
  classList:{add(){},remove(){},contains(){return false},toggle(){}},
  addEventListener(){},setAttribute(){},getAttribute(){return null},remove(){},
  appendChild(){},querySelector(){return null},querySelectorAll(){return []},
  closest(){return null},parentElement:null,getContext(){return null}});
const NOW=Date.parse('2026-12-18T12:00:00Z');
class FD extends Date{ constructor(...a){ if(a.length) super(...a); else super(NOW); }
  static now(){ return NOW; } }
const ctx={console:{log(){},warn(){},error(){},info(){}}, setTimeout, clearTimeout,
  setInterval(){}, clearInterval(){}, Date:FD,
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
ctx.F=JSON.parse(fs.readFileSync(fixPath,'utf8'));
ctx.ELS=els;
const test=String.raw`(async()=>{
  const R={}, J=o=>JSON.parse(JSON.stringify(o));
  const resp=(st,body)=>({ok:st>=200&&st<300,status:st,json:async()=>JSON.parse(body),text:async()=>body});
  const settle=async()=>{ for(let i=0;i<12;i++) await new Promise(r=>setTimeout(r,0)); };
  await settle();
  loadBench=async()=>{};
  const fetched=[]; let PRICE=null, PROD=F.product;
  globalThis.ROUTE=u=>{ fetched.push(u);
    if(u.includes('v19_target_book.json')) return Promise.resolve(resp(200,JSON.stringify(F.book)));
    if(u.startsWith('funds/')) return Promise.resolve(PRICE?resp(200,JSON.stringify(PRICE)):resp(404,''));
    if(u.startsWith('products/')) return Promise.resolve(resp(200,JSON.stringify(PROD)));
    return Promise.resolve(resp(404,'')); };
  const page=()=>document.querySelector('#v-positions').innerHTML;
  const setAll=(mode, funds)=>{
    DATA={positions:[], index:J(F.idx), universe_count:4, live_model:mode};
    if(funds!==false) DATA.v19_funds=J(F.funds);
    IDX=DATA.index;
    BOT={updated:'2026-12-18 10:00 UTC', netliq:200000, base_ccy:'HKD', cash:{}, excluded_cash:0,
         activity:[], config:{live_model:mode, at:'2026-12-18 10:00 UTC', max_hold_bars:60,
                              live_model_since:mode==='V19'?'2026-12-16 10:00 UTC':'2026-09-01 23:35 UTC'},
         positions:J(F.pos), v19:J(F.v19)};
    LIVE_FILE=null; PARTS=null; CAL=null; FILLS=J(F.fills); DIVS=[]; DIVS_OK=true; _divsRequested=true;
    ADOPT=[]; ADOPT_OK=true; BENCH={err:true}; PARTS_TRIED=BOT.updated;
    localStorage.setItem('mps_positions', '[]');
  };
  // ---------------- pure helpers
  setAll('V19');
  ACT_BOOK={kind:'ok', j:J(F.book)}; ACT_BOOK_AT=Date.now();
  R.keys=[fundKey('TBF'), fundKey('3042','HKD'), fundKey('3042','USD'), fundKey('AAPL'), fundKey('XSS'),
          fundKey('__proto__'), fundKey('constructor'), fundKey(null)];
  R.urls=[priceURL('TBF'), priceURL('3042.HK'), priceURL('AAPL'), priceURL('GLD')];
  R.w=['TBF','USDU','GLD','3042.HK','7832.T'].map(s=>fundBookWeight(s));
  R.t=['TBF','GLD','3042.HK'].map(s=>[fundTargetHTML(s,false), fundTargetHTML(s,true)]);
  R.bookFund=['TBF','3042.HK','GLD'].map(v19BookFund);
  R.lines=['GLD','TBF','3042.HK','BIL'].map(s=>fundLineHTML(s, F.funds[s]));
  R.notes=['GLD','TBF','3042.HK','BIL'].map(s=>fundSignalNote(F.funds[s]));
  R.oldLine=fundLineHTML('GLD', Object.assign({}, F.funds.GLD, {cap_short:undefined}));
  R.managed=[{symbol:'TBF'},{symbol:'USDU'},{symbol:'SLV'},{symbol:'3042',ccy:'HKD'}].map(v19Managed);
  // book not loaded / unreadable
  ACT_BOOK=null; R.tNone=[fundTargetHTML('TBF',false), fundTargetHTML('TBF',true)];
  ACT_BOOK={kind:'notbuilt', status:404}; ACT_BOOK_AT=Date.now();
  R.tErr=[fundTargetHTML('TBF',false), fundTargetHTML('TBF',true)];
  ACT_BOOK={kind:'ok', j:J(F.book)}; ACT_BOOK_AT=Date.now();
  // ---------------- Search tab: fund card
  R.card=fundCardHTML('TBF', F.price);
  R.cardNoPrice=fundCardHTML('TBF', null);
  R.cardXss=fundCardHTML('XSS', null);
  R.card3042=fundCardHTML('3042.HK', null);
  R.cardBil=fundCardHTML('BIL', null);
  R.cardGld=fundCardHTML('GLD', null);
  fM='All'; fA='All'; renderAllProducts(); R.list=document.querySelector('#detail').innerHTML;
  R.chips=document.querySelector('#chips-a').innerHTML;
  document.querySelector('#q').value='tb'; runSearch(); R.hits=document.querySelector('#hits').innerHTML;
  fetched.length=0; PRICE=F.price; CHARTS.length=0;
  await pick('TBF'); await settle();
  R.pick=document.querySelector('#detail').innerHTML; R.pickFetched=fetched.slice(); R.pickCharts=CHARTS.length;
  fetched.length=0; PRICE=null; CHARTS.length=0;
  await pick('USDU'); await settle();
  R.pickNo=document.querySelector('#detail').innerHTML; R.pickNoFetched=fetched.slice(); R.pickNoCharts=CHARTS.length;
  // a stock still opens its products/ card
  fetched.length=0; PROD={card:{action:'BUY', regime:'up', price:200, confidence:'high', reasons:[]},
    prices:J(F.price.prices), sma200:J(F.price.sma200)};
  await pick('AAPL'); await settle(); R.pickStock=fetched.slice(); PROD=F.product;
  // ---------------- Positions, V19 mode (with one holding recorded on the phone)
  setAll('V19'); ACT_BOOK={kind:'ok', j:J(F.book)}; ACT_BOOK_AT=Date.now();
  localStorage.setItem('mps_positions', JSON.stringify(F.local));
  renderPositions(); R.v19=page();
  localStorage.setItem('mps_positions', '[]');
  R.flags=POSROWS.filter(x=>x.src==='bot').map(x=>[x.sym, x._byHand, x._v19run, x._fund]);
  // alerts, from each card's data-* values: V19-run rows never fetch a product card
  const ds=(sym,last,v19)=>{ const p=F.pos.find(x=>x.symbol===sym);
    return {src:'bot', sym, last:String(last), entry:String(p.entry), sigEntry:'',
            stop:p.stop==null?'':String(p.stop), pending:'', v19:v19?'1':undefined}; };
  fetched.length=0;
  R.al={stockOk:await posAlertOf(ds('7832.T',7100,true)), stockHit:await posAlertOf(ds('7832.T',6800,true)),
        oldOk:await posAlertOf(ds('ACN',240,true)), oldHit:await posAlertOf(ds('ACN',219,true)),
        fund:await posAlertOf(ds('TBF',20,true))};
  R.alFetched=fetched.filter(u=>u.startsWith('products/')).length;
  // MSFT, bought by hand and handed to the bot: in V19 mode its card is V19-run - its cut-loss
  // only, no trail or 200-day warning (review 2026-12-16)
  R.alMsft={hit:await posAlertOf(ds('MSFT',480,true)), below200:await posAlertOf(ds('MSFT',490,true))};
  PROD=F.productTrail; R.alMsft.trail=await posAlertOf(ds('MSFT',520,true)); PROD=F.product;
  R.alMsftFetched=fetched.filter(u=>u.startsWith('products/')).length;
  // a bot card that is not V19-run (the bot on D3+E1): exitAlert as before (fetches its card)
  R.alOwner=await posAlertOf(ds('MSFT',250,false));
  PROD=F.productTrail; R.alOwnerTrail=await posAlertOf(ds('MSFT',520,false)); PROD=F.product;
  R.alOwnerFetched=fetched.filter(u=>u.startsWith('products/')).length;
  // the owner's phone-recorded AAPL: its card's own data-* values (no data-src, no data-v19)
  fetched.length=0;
  R.alLocal=await posAlertOf({sym:'AAPL', last:'150', entry:'180', sigEntry:'', stop:'170', pending:''});
  R.alLocalFetched=fetched.filter(u=>u.startsWith('products/')).length;
  R.pure=[v19StopAlert({stop:10},9), v19StopAlert({stop:10},10), v19StopAlert({stop:10},11),
          v19StopAlert({stop:null},1), v19StopAlert({stop:10},null), v19StopAlert(null,1)];
  // the chart sheet: a fund's prices from funds/, the 200-day not an exit under V19, no D3+E1 checks
  fetched.length=0; PRICE=F.price;
  posSheet('TBF'); await settle();
  R.sheetFetched=fetched.slice(); R.sheet=ELS['#pos-sheet']?ELS['#pos-sheet'].innerHTML:'';
  fetched.length=0; PRICE=F.price;
  PROD=Object.assign({}, F.price, {card:{}}); posSheet('MSFT'); await settle();
  R.sheetOwner=ELS['#pos-sheet']?ELS['#pos-sheet'].innerHTML:''; R.sheetOwnerFetched=fetched.slice();
  PROD=F.product; closePosSheet();
  // ---------------- the trade sheet of a V19 fund's sale: who opened the lot decides its line
  setAll('V19'); ACT_BOOK={kind:'ok', j:J(F.book)}; ACT_BOOK_AT=Date.now();
  FILLS=J(F.fills).concat(J(F.tradeFills)); BOT.activity=J(F.activity); PRICE=F.price;
  R.origin={};
  for(const s of ['USDU','GLD','SMH','QQQ','XLK']){
    R.origin[s]=fundTradeOrigin(lotEntryBefore(s,'2026-12-17').fill);
    fetched.length=0;
    tradeSheet(s,'2026-12-17',10,'USD'); await settle();
    R['trade_'+s]=ELS['#trade-sheet']?ELS['#trade-sheet'].innerHTML:'';
    R['tradeFetched_'+s]=fetched.slice();
    closeTradeSheet();
  }
  // no V19 start known (neither source says V19): no line, the sheet as before
  BOT.config.live_model='D3E1'; LIVE_FILE=null;
  R.originNoStart=fundTradeOrigin(lotEntryBefore('USDU','2026-12-17').fill);
  R.originBad=[fundTradeOrigin(null), fundTradeOrigin({}), fundTradeOrigin({order_ref:'mps-x-B-2026'}),
               fundTradeOrigin({order_ref:null})];
  // ---------------- Positions, D3+E1 mode: no V19-run card except V19's own buys
  setAll('D3E1'); renderPositions(); R.d3=page();
  R.d3flags=POSROWS.filter(x=>x.src==='bot').map(x=>[x.sym, x._v19run]);
  fetched.length=0; PROD=Object.assign({}, F.price, {card:{}});
  posSheet('MSFT'); await settle(); R.d3sheetMsft=ELS['#pos-sheet']?ELS['#pos-sheet'].innerHTML:'';
  PROD=F.product; closePosSheet();
  // Search with D3+E1 live: as before - universe funds keep their badge and products/ card,
  // V19's other funds are not listed
  fM='All'; fA='All'; renderAllProducts(); R.d3list=document.querySelector('#detail').innerHTML;
  R.d3chips=document.querySelector('#chips-a').innerHTML;
  document.querySelector('#q').value='u'; runSearch(); R.d3hits=document.querySelector('#hits').innerHTML;
  fetched.length=0; PROD=Object.assign({card:{action:'WATCH', regime:'up', price:31, confidence:'high', reasons:[]}},
    {prices:J(F.price.prices), sma200:J(F.price.sma200)});
  await pick('SLV'); await settle(); R.d3pickSlv=fetched.slice(); R.d3pickSlvHtml=document.querySelector('#detail').innerHTML;
  fetched.length=0; PRICE=null;
  await pick('TBF'); await settle(); R.d3pickTbf=fetched.slice(); PROD=F.product;
  // ---------------- a build with no v19_funds: cards as before, nothing throws
  setAll('V19', false);
  try{ renderPositions(); R.noFunds=page(); }catch(e){ R.noFundsErr=String(e&&e.stack||e); }
  R.noFundsKeys=[fundKey('TBF'), priceURL('TBF'), fundCardHTML('TBF', null)];
  DATA=null; R.nullData=[fundKey('TBF'), priceURL('TBF')];
  await settle();
  return R;
})()`;
TESTING=true;
vm.runInContext(test, ctx).then(R=>{ R.rej=REJ; process.stdout.write('@@'+JSON.stringify(R)+'@@'); process.exit(0); },
  e=>{ console.error(e&&e.stack||e); process.exit(1); });
"""


def node_path():
    n = os.environ.get("MPS_NODE") or shutil.which("node")
    return n if n and os.path.exists(n) else (shutil.which(n) if n else None)


def run_page():
    node = node_path()
    if not node:
        return None
    fx = {"funds": funds_payload(), "book": BOOK, "pos": POS, "fills": FILLS, "idx": IDX,
          "product": PRODUCT, "productTrail": PRODUCT_TRAIL, "v19": V19_BLOCK,
          "price": price_file("TBF"), "tradeFills": TRADE_FILLS, "activity": ACTIVITY,
          "local": LOCAL}
    d = tempfile.mkdtemp(prefix="mps-fundcards-")
    try:
        h, f = os.path.join(d, "h.js"), os.path.join(d, "f.json")
        io.open(h, "w", encoding="utf-8").write(_HARNESS)
        io.open(f, "w", encoding="utf-8").write(json.dumps(fx))
        p = subprocess.run([node, h, PAGE, f], capture_output=True, timeout=180)
        out = p.stdout.decode("utf-8", "replace")
        assert p.returncode == 0 and "@@" in out, \
            "the page script failed under node:\n" + p.stderr.decode("utf-8", "replace")[-3000:]
        return json.loads(out.split("@@")[1])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def cards(html):
    """{sym: that holding's card} from the Positions tab's HTML."""
    out = {}
    for part in html.split('<div class="card tap-card" data-sym="')[1:]:
        out[part.split('"', 1)[0]] = part
    return out


def t1_helpers(R):
    assert R["keys"] == ["TBF", "3042.HK", None, None, "XSS", None, None, None], R["keys"]
    assert R["urls"] == ["funds/TBF.json", "funds/3042_HK.json", "products/AAPL.json", "funds/GLD.json"], R["urls"]
    tbf, usdu, gld, c3042, s7832 = R["w"]
    assert abs(tbf["pct"] - 29.54) < 1e-9 and tbf["after"] and tbf["day"] == "2026-12-15" and not tbf["stock"]
    assert abs(usdu["pct"] - 24.65) < 1e-9
    assert gld["none"] is True and c3042["stock"] is True and c3042["stop"] == 9.12
    assert s7832["stock"] and s7832["stop"] == 6854.955
    (tl, ts), (gl, gs), (cl, cs) = R["t"]
    assert tl.startswith("29.5% of the trading money after the next open (book of the ") and "close)" in tl, tl
    assert ts == "V19 target 29.5%", ts
    assert gl.startswith("0%: not in V19’s book after the next open") and gs == "not in V19’s book", (gl, gs)
    assert "held in V19’s stock book, cut-loss 9.12" in cl, cl
    assert R["bookFund"] == [True, False, False]
    # the stock book named on a short target (its cap is 20%, not the sleeve's 30%)
    assert R["t"][2][1] == "V19 target 4.1% (stock book)", R["t"][2][1]
    gl, tl, cl, bl = R["lines"]
    assert gl.startswith("ETF · World Gold Trust Services (sponsor), marketed by State Street · V19 defensive "
                         "sleeve + idle sleeve + stock book · cap 30%, 20% in the stock book · <span "), gl
    assert " · cap 30% · " in tl and " · cap 20% · " in cl and " · cap " not in bl, (tl, cl, bl)
    assert " · cap 30% · " in R["oldLine"], R["oldLine"]          # a build before cap_short
    ng, nt, nc, nb = R["notes"]
    assert ng.startswith("In V19’s stock book it is bought on the original model’s breakout (D3) or dip (E) signal") \
        and "; as a sleeve fund, on V19’s fund rules above, with no cut-loss" in ng, ng
    assert nc.startswith("In V19’s stock book it is bought on the original model’s breakout (D3) or dip (E) signal") \
        and "sleeve" not in nc, nc
    assert nt.startswith("A fund, not a stock: V19 holds it only by the rules above, never on the original model’s") \
        and nb == nt, (nt, nb)
    # a fund V19's book holds as an ETF is V19's in V19 mode; SLV (held, not in the book) is not
    assert R["managed"] == [True, True, False, False], R["managed"]
    assert R["tNone"] == ["Loading V19’s book…", "V19 target …"], R["tNone"]
    assert R["tErr"][0].startswith("V19’s book could not be read (not built yet (HTTP 404)") and \
        R["tErr"][1] == "V19 target not known", R["tErr"]
    print("t1 helpers: fund keys (3042 in HKD = 3042.HK; prototype names refused), funds/ URLs, V19's "
          "weight from the book after the next open, 0% when it does not hold it, said so while loading "
          "or unreadable OK")


def t2_search_fund_card(R):
    c = R["card"]
    for s in ("ProShares Short 20+ Year Treasury · ProShares", "V19 fund", "Its role in V19",
              "Defensive sleeve:", "Inflation hedge:", "V19 cap",
              "Bought up to 30% of V19&#39;s money; a rise can carry it past that, and V19 trims it back once it is above 32%.",
              "V19 target weight", "29.5% of the trading money after the next open",
              "-1x", "A fund, not a stock: V19 holds it only by the rules above, never on the original",
              "and gives it no cut-loss.",
              'href="https://www.proshares.com/our-etfs/leveraged-and-inverse/tbf"',
              'rel="noopener noreferrer"', ">www.proshares.com</a>", "close 17 Dec", "USD"):
        assert s in c, (s, c)
    assert "<b>32.98</b>" in c, c                        # the last published close
    for w in ("badge", "Regime:", "Confidence", "Oversold", "RSI(3)", "Cut-loss</span>"):
        assert w not in c, w
    assert "<b>—</b>" in R["cardNoPrice"] and "· close " not in R["cardNoPrice"]
    x = R["cardXss"]
    assert "<img" not in x and "<script" not in x and "<b>Evil" not in x and "<i>r" not in x and "<u>c" not in x
    assert "&lt;img src=x onerror=alert(1)&gt;" in x and "&lt;b&gt;Evil&lt;/b&gt; &amp; co" in x
    assert "javascript:" not in x and "<a " not in x and "Fund facts" not in x
    assert "<em>G" not in x and "&lt;em&gt;G&lt;/em&gt;" in x
    assert "At most" not in c and "drifts above" not in c and "gives it no signal" not in c
    g = R["cardGld"]
    assert "on the original model&#39;s breakout (D3) or dip (E) signal, when its 90-day momentum is at least +12%" in g, g
    assert "In V19’s stock book it is bought on the original model’s breakout (D3) or dip (E) signal" in g
    assert "after 180 trading days" in g and "trims it back once it is above 32%" in g
    assert "ChinaAMC Bitcoin ETF" in R["card3042"] and "Stock book:" in R["card3042"] and \
        "held in V19’s stock book, cut-loss 9.12" in R["card3042"] and "HKD" in R["card3042"]
    assert "No cap: it is where V19 keeps its cash." in R["cardBil"] and "2.8% of the trading money" in R["cardBil"]
    # the list and the search hits: a pill for a fund, the D3+E1 badge for a stock
    lst = R["list"]
    seg = lambda s: lst.split('data-sym="%s"' % s, 1)[1].split('class="list-row"', 1)[0]
    assert "V19 fund" in seg("TBF") and "V19 fund" in seg("SLV") and 'class="badge' not in seg("TBF")
    assert "V19 fund" not in seg("AAPL") and 'class="badge b-BUY"' in seg("AAPL")
    assert '<div class="nm">—</div>' not in seg("TBF") and "25.4" in seg("TBF")
    assert "TBF" in R["hits"] and "V19 fund" in R["hits"]
    # V19 live: a fund has no D3+E1 action on Search, so the action chips do not count it
    assert ">WATCH 0</div>" in R["chips"] and ">BUY 2</div>" in R["chips"], R["chips"]
    # pick: funds/TBF.json, the chart drawn, the fund card under it
    assert any(u.startswith("funds/TBF.json") for u in R["pickFetched"]), R["pickFetched"]
    assert not any(u.startswith("products/") for u in R["pickFetched"]), R["pickFetched"]
    assert any("v19_target_book.json" in u for u in R["pickFetched"]) or "29.5%" in R["pick"]
    assert '<canvas id="cv">' in R["pick"] and 'data-fund="TBF"' in R["pick"] and R["pickCharts"] == 1
    assert "No published price history for this fund yet." in R["pickNo"] and R["pickNoCharts"] == 0
    assert "WisdomTree Bloomberg U.S. Dollar Bullish Fund" in R["pickNo"] and "24.6% of the trading money" in R["pickNo"], R["pickNo"]
    assert any(u.startswith("funds/USDU.json") for u in R["pickNoFetched"])
    assert any(u.startswith("products/AAPL.json") for u in R["pickStock"]) and \
        not any(u.startswith("funds/") for u in R["pickStock"]), R["pickStock"]
    print("t2 Search: a fund opens its own card from funds/ - name, issuer, what it is, its V19 role, "
          "cap and book weight, an https source link - with no D3+E1 badge, signal or cut-loss; every "
          "value escaped; no price file = the card without a chart; a stock still opens products/ OK")


def t3_v19_position_cards(R):
    cs = cards(R["v19"])
    assert set(cs) == {"TBF", "7832.T", "ACN", "MSFT", "SLV"}, set(cs)
    flags = {s: (h, v, f) for s, h, v, f in R["flags"]}
    # MSFT, bought by hand and handed to the bot, is V19-run too (review 2026-12-16)
    assert flags == {"TBF": (False, True, "TBF"), "7832.T": (False, True, None),
                     "ACN": (False, True, None), "MSFT": (True, True, None),
                     "SLV": (False, True, "SLV")}, flags
    tbf = cs["TBF"]
    assert "ProShares Short 20+ Year Treasury" in tbf and 'class="nm fund-line"' in tbf
    assert "BOND · ProShares · V19 defensive sleeve + inflation hedge · cap 30% · " in tbf, tbf
    assert 'data-fund-target="TBF" data-fund-short="1">V19 target 29.5%</span>' in tbf, tbf
    assert "Cut-loss · V19" in tbf and "<em>none: a fund</em>" in tbf
    assert "run by V19: a fund, no cut-loss, no time limit" in tbf and "max 60" not in tbf
    assert 'data-v19="1"' in tbf
    s = cs["7832.T"]
    assert "Cut-loss · V19" in s and 'data-v19="1"' in s
    assert "run by V19: its cut-loss, no 60-day limit; V19 sells after 180 trading days" in s, s
    assert "no time limit" not in s
    assert "fund-line" not in s and "max 60" not in s and "<em>none: a fund</em>" not in s
    a = cs["ACN"]
    assert 'data-v19="1"' in a and "sold by V19 at its next evening run if V19 does not hold it" in a
    assert "Cut-loss · V19" not in a and "max 60" not in a
    m = cs["MSFT"]                                   # bought by hand, handed to the bot
    assert 'data-v19="1"' in m and "Bought by you" in m and "Cut-loss · V19" not in m
    assert "sold by V19 at its next evening run if V19 does not hold it" in m
    # the owner's own phone-recorded holding: not a bot card, exitAlert as before
    loc = R["v19"].split('<div class="pos-alert" data-sym="AAPL"', 1)
    assert len(loc) == 2, "the phone-recorded AAPL card is missing"
    tag = loc[1].split(">", 1)[0]
    assert "data-v19" not in tag and "data-src" not in tag, tag
    sl = cs["SLV"]                                   # a fund V19's book does not hold
    assert "fund-line" in sl and "not in V19’s book" in sl and "Cut-loss · V19" not in sl
    assert 'data-v19="1"' in sl and "sold by V19 at its next evening run" in sl
    al = R["al"]
    assert al["stockOk"] is None and al["oldOk"] is None and al["fund"] is None, al
    assert al["stockHit"] == {"level": "sell", "msg": "At or under its cut-loss: the bot sells this at its next run."}
    assert al["oldHit"] == al["stockHit"], al["oldHit"]
    assert R["alFetched"] == 0, "a V19-run card fetched a product card"
    am = R["alMsft"]
    assert am["hit"] == al["stockHit"] and am["below200"] is None and am["trail"] is None, am
    assert R["alMsftFetched"] == 0, "the handed-over MSFT card fetched a product card"
    assert R["alLocal"] == {"level": "sell", "msg": "⚠ SELL — closed below its 200-day average (260). "
                                                   "The engine exits here."}, R["alLocal"]
    assert R["alLocalFetched"] == 1
    assert R["alOwner"] == {"level": "sell", "msg": "Below its 200-day average: the bot sells this at its next run if it "
                                                   "is still below then."}, R["alOwner"]
    assert R["alOwnerTrail"]["level"] == "trail" and "lift this cut-loss" in R["alOwnerTrail"]["msg"], R["alOwnerTrail"]
    assert R["alOwnerFetched"] == 2
    p = R["pure"]
    assert p[0]["level"] == "sell" and p[1]["level"] == "sell" and p[2:] == [None, None, None, None], p
    # the chart sheet
    assert any(u.startswith("funds/TBF.json") for u in R["sheetFetched"]) and \
        not any(u.startswith("products/TBF") for u in R["sheetFetched"]), R["sheetFetched"]
    sh = R["sheet"]
    assert "Run under V19, which does not sell on the 200-day average" in sh, sh[-1500:]
    assert "What the engine saw when it bought" not in sh and "Oversold dip" not in sh
    assert "the trend the strategy requires" not in sh
    so = R["sheetOwner"]                          # MSFT, handed to the bot, V19 mode
    assert any(u.startswith("products/MSFT.json") for u in R["sheetOwnerFetched"])
    assert "Run under V19, which does not sell on the 200-day average" in so, so[-1500:]
    assert "The signal close before your buy" in so
    print("t3 V19 mode: a V19 fund card has its fund line, 'Cut-loss · V19' with none for a fund and "
          "no time limit; a V19 stock keeps V19's stop, no 60-day limit and the 180-day exit; every "
          "bot card, the handed-over MSFT included, gets only a cut-loss check (no 200-day or trail "
          "warning, no product fetch); the owner's phone-recorded AAPL keeps exitAlert; the sheet "
          "reads funds/ and calls the 200-day reference only OK")


def t3b_trade_sheets(R):
    o = R["origin"]
    assert o == {"USDU": {"how": "sleeve"}, "GLD": {"how": "stock", "sig": "D3"}, "SMH": {"how": None},
                 "QQQ": None, "XLK": None}, o
    assert R["originNoStart"] is None and R["originBad"] == [None, None, None, None], \
        (R["originNoStart"], R["originBad"])
    u = R["trade_USDU"]
    assert "Bought by V19’s fund sleeve (its ETF sleeve rebalance), on V19’s own fund rules — not on the " \
           "original model’s breakout (D3) or dip (E) signal, so those checks are not shown." in u, u[-2500:]
    assert "What the engine saw when it bought" not in u and "Oversold dip" not in u
    g = R["trade_GLD"]
    assert "Bought by V19’s stock book on the original model’s breakout signal (D3)" in g, g[-2500:]
    assert "What the engine saw when it bought" in g and "Oversold dip" in g
    m = R["trade_SMH"]
    assert "Bought by V19: either in its stock book, on the original model’s breakout (D3) or dip (E) signal, " \
           "or by a fund sleeve" in m and "What the engine saw when it bought" in m, m[-2500:]
    for s in ("QQQ", "XLK"):                     # by hand; by the original model: as before
        t = R["trade_" + s]
        assert "What the engine saw when it bought" in t and "Bought by V19" not in t, (s, t[-2500:])
        assert "fund sleeve" not in t and "V19’s funds" not in t
    for s in ("USDU", "GLD", "SMH", "QQQ", "XLK"):
        assert any(x.startswith("funds/%s.json" % s) for x in R["tradeFetched_" + s]), (s, R["tradeFetched_" + s])
    print("t3b trade sheet of a V19 fund: a sleeve buy says so and drops the original model's checks, a "
          "stock-book buy names its signal and keeps them, a V19 buy with no activity row names both; "
          "a buy by hand or by the original model is the sheet as before OK")


def t4_d3e1_and_no_funds(R):
    assert dict(R["d3flags"]) == {"TBF": True, "7832.T": True, "ACN": False, "MSFT": False,
                                  "SLV": False}, R["d3flags"]
    cs = cards(R["d3"])
    assert 'data-v19' not in cs["ACN"] and 'data-v19' not in cs["MSFT"] and 'data-v19' not in cs["SLV"]
    assert "held " in cs["ACN"] and "of max 60 trading days" in cs["ACN"], cs["ACN"]
    assert "The 200-day average is the trend the strategy requires" in R["d3sheetMsft"], R["d3sheetMsft"][-1500:]
    # D3+E1 live: no fund line on any card, as before the fund cards
    assert "fund-line" not in R["d3"] and "none: a fund" not in R["d3"], R["d3"]
    assert "run by V19: a fund, no cut-loss, no time limit" in cs["TBF"]
    # Search with D3+E1 live: as before
    lst = R["d3list"]
    seg = lambda s: lst.split('data-sym="%s"' % s, 1)[1].split('class="list-row"', 1)[0]
    assert "V19 fund" not in lst, lst
    assert '<span class="badge b-WATCH">WATCH</span>' in seg("SLV"), seg("SLV")
    for s in ("TBF", "USDU"):
        assert 'data-sym="%s"' % s not in lst, s
    assert ">9 of 9 monitored products" in lst, lst[:300]
    assert ">WATCH 2</div>" in R["d3chips"], R["d3chips"]
    assert "USDU" not in R["d3hits"] and "V19 fund" not in R["d3hits"], R["d3hits"]
    assert any(u.startswith("products/SLV.json") for u in R["d3pickSlv"]) and \
        not any(u.startswith("funds/") for u in R["d3pickSlv"]), R["d3pickSlv"]
    assert 'data-fund="SLV"' not in R["d3pickSlvHtml"]
    assert any(u.startswith("funds/TBF.json") for u in R["d3pickTbf"]), R["d3pickTbf"]
    assert "noFundsErr" not in R, R.get("noFundsErr")
    nf = cards(R["noFunds"])
    assert "fund-line" not in R["noFunds"] and "none: a fund" not in R["noFunds"]
    assert "Cut-loss · V19" in nf["7832.T"]
    assert R["noFundsKeys"][:2] == [None, "products/TBF.json"]
    assert "No data for this product." in R["noFundsKeys"][2]
    assert R["nullData"] == [None, "products/TBF.json"]
    assert R["rej"] == [], R["rej"]
    print("t4 D3+E1 mode: only V19's own buys are V19-run, the rest keep the 60-day line and "
          "exitAlert; no fund line; Search lists the universe only, a universe fund with its badge "
          "and products/ card; no v19_funds in the build: products/ as before; no throw, no "
          "unhandled rejection OK")


def t5_text():
    page = io.open(PAGE, encoding="utf-8").read()
    css = page[page.index("/* V19's funds (2026-12-16)"):]
    css = css[:css.index("</style>")]
    assert ".fund-rows{display:grid;grid-template-columns:minmax(0,1fr)" in css
    assert "min-width:0" in css and css.count("overflow-wrap:anywhere") >= 3
    assert not re.search(r"#fff\b|white|#ffffff", css, re.I) and "var(--card2)" in css and "var(--dim)" in css
    assert not re.search(r"(?<![-\w])width:\s*\d", css), "a fixed width in the fund CSS"
    js = page[page.index("// ---------- V19's funds (owner, 16 Dec 2026"):]
    js = js[:js.index("// ---------- \"vs S&P 500\"")]
    assert not re.search(r"(?<!min-)width:\s*\d+px", js), "a fixed px width in the fund card"
    assert "white-space:nowrap" not in js
    # every value from a file through escH in the fund card and line
    for k in ("f.name", "f.issuer", "f.what", "f.role", "f.cap", "f.group", "f.ccy", "f.role_short"):
        for m in re.finditer(re.escape("${" + k) + r"(?!\w)", js):
            raise AssertionError("unescaped " + k)
    # the alert loop: V19-run rows only check the cut-loss; nothing else changed in exitAlert
    flat = page.replace(" ", "").replace("\r", "").replace("\n", "")
    assert "consta=ds.v19?v19StopAlert(x,last):awaitexitAlert(x,last);" in flat
    assert "try{b=awaitposAlertOf(d.dataset);}catch(e){b=null;}" in flat
    assert "${x._v19run?'data-v19=\"1\"':''}" in flat
    assert "functionposV19Run(bp){if(v19Managed(bp))returntrue;returnliveModel()==='V19'&&botLiveModel()==='V19';}" in flat
    assert "if(c.sma200!=null&&last!=null&&last<c.sma200)" in flat
    # the bot's products/ files are untouched by a fund: price files of funds are in funds/
    assert "fetch(priceURL(sym)+'?t='+Date.now())" in page and "fetch(priceURL(chartSym)+'?t='+Date.now())" in page
    print("t5 phone and dark mode: the fund blocks wrap (one minmax(0,1fr) column, overflow-wrap), "
          "no fixed width, theme colours only; every fund value escaped; the alert loop's V19 rule "
          "and exitAlert's own rules in place OK")


if __name__ == "__main__":
    R = run_page()
    if R is None:
        print("node not on PATH - the page's script was NOT run (text checks only)")
    else:
        t1_helpers(R)
        t2_search_fund_card(R)
        t3_v19_position_cards(R)
        t3b_trade_sheets(R)
        t4_d3e1_and_no_funds(R)
    t5_text()
    print("ALL V19 FUND CARD PAGE TESTS PASS")
