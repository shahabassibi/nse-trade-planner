"""
NSE INTRADAY TRADE PLANNER — LIVE (runs on your computer)
=========================================================
THREE WAYS TO USE IT
  A) On this computer:  pip install -r requirements.txt  ->  python app.py
                        -> open http://localhost:5000
  B) On your phone (same WiFi): run as above; the terminal prints a
                        http://192.168.x.x:5000 address -> open it on the phone.
  C) On the internet (free): deploy to Render — full steps in README.md.
                        Note: cloud servers are often blocked by NSE's direct
                        feed, so hosted mode usually runs on the Yahoo
                        (delayed) feed. Zero-lag works best locally.

DATA FEEDS (automatic)
  1. NSE direct  — real-time last-traded price from NSE's public quote feed.
                   No signup, no API key. Unofficial endpoint: it can throttle
                   occasionally, in which case the app falls back to...
  2. Yahoo       — reliable fallback, may be delayed up to ~15 minutes.
  Previous-day OHLC (for pivot levels) comes from Yahoo daily candles and is
  cached once per day. The badge in the app shows which feed is live.

EDUCATIONAL TOOL — NOT INVESTMENT ADVICE. Not SEBI-registered.
This tool only READS prices. It places no orders.
"""

import os
import socket
import time
from datetime import date, datetime

import requests
import yfinance as yf
from flask import Flask, Response, jsonify, request

app = Flask(__name__)
PORT = int(os.environ.get("PORT", 5000))
HOST = os.environ.get("HOST", "0.0.0.0")  # 0.0.0.0 = reachable from your phone on the same WiFi

# ---------------------------------------------------------------------------
# Feed 1: NSE direct (real-time, unofficial public endpoint)
# ---------------------------------------------------------------------------
NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}
_nse = requests.Session()
_nse_warm = 0.0


def nse_ltp(symbol):
    """Real-time LTP from NSE's public quote endpoint. Raises on any failure."""
    global _nse_warm
    now = time.time()
    if now - _nse_warm > 240:  # refresh cookies every ~4 minutes
        _nse.get("https://www.nseindia.com", headers=NSE_HEADERS, timeout=6)
        _nse_warm = now
    r = _nse.get(
        "https://www.nseindia.com/api/quote-equity",
        params={"symbol": symbol},
        headers=NSE_HEADERS,
        timeout=6,
    )
    r.raise_for_status()
    j = r.json()
    price = float(j["priceInfo"]["lastPrice"])
    if price <= 0:
        raise ValueError("no price")
    stamp = (j.get("metadata") or {}).get("lastUpdateTime") or j.get("lastUpdateTime") or ""
    return price, str(stamp)


# ---------------------------------------------------------------------------
# Feed 2: Yahoo (fallback live price + previous-day OHLC, cached per day)
# ---------------------------------------------------------------------------
PREV_CACHE = {}   # symbol -> {"cached_on": date, ...prev-day fields}
LTP_CACHE = {}    # symbol -> (unix_ts, price, source, exch_stamp)


def get_prev_day(symbol):
    c = PREV_CACHE.get(symbol)
    if c and c["cached_on"] == date.today():
        return c
    t = yf.Ticker(symbol + ".NS")
    hist = t.history(period="7d", interval="1d")
    if hist is None or hist.empty:
        return None
    idx_tz = getattr(hist.index, "tz", None)
    now = datetime.now(idx_tz) if idx_tz is not None else datetime.now()
    if hist.index[-1].date() == now.date() and len(hist) >= 2:
        prev, prev_date = hist.iloc[-2], hist.index[-2].date()
    else:
        prev, prev_date = hist.iloc[-1], hist.index[-1].date()
    c = {
        "cached_on": date.today(),
        "prevHigh": round(float(prev["High"]), 2),
        "prevLow": round(float(prev["Low"]), 2),
        "prevClose": round(float(prev["Close"]), 2),
        "prevDate": str(prev_date),
    }
    PREV_CACHE[symbol] = c
    return c


def yahoo_ltp(symbol, prev_close):
    t = yf.Ticker(symbol + ".NS")
    try:
        p = float(t.fast_info["last_price"])
        if p > 0:
            return p
    except Exception:
        pass
    try:
        intra = t.history(period="1d", interval="1m")
        if intra is not None and not intra.empty:
            p = float(intra["Close"].iloc[-1])
            if p > 0:
                return p
    except Exception:
        pass
    return prev_close


def get_live(symbol, prev_close):
    """Return (price, source, exch_stamp) preferring NSE direct, cached 3s."""
    c = LTP_CACHE.get(symbol)
    if c and time.time() - c[0] < 3:
        return c[1], c[2], c[3]
    try:
        price, stamp = nse_ltp(symbol)
        source = "nse"
    except Exception:
        price, stamp, source = yahoo_ltp(symbol, prev_close), "", "yahoo"
    LTP_CACHE[symbol] = (time.time(), price, source, stamp)
    return price, source, stamp


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@app.route("/api/quote")
def quote():
    symbol = (request.args.get("symbol") or "").strip().upper()
    if not symbol:
        return jsonify(error="No symbol given."), 400
    try:
        prev = get_prev_day(symbol)
        if prev is None:
            return (
                jsonify(error=f"No NSE data found for '{symbol}'. Check the symbol (e.g. RELIANCE, TCS, HDFCBANK)."),
                404,
            )
        price, source, stamp = get_live(symbol, prev["prevClose"])
        return jsonify(
            symbol=symbol,
            prevHigh=prev["prevHigh"],
            prevLow=prev["prevLow"],
            prevClose=prev["prevClose"],
            prevDate=prev["prevDate"],
            price=round(price, 2),
            source=source,
            live=(source == "nse"),
            exchTime=stamp,
        )
    except Exception:
        return (
            jsonify(error="Could not reach NSE or Yahoo. Check your internet connection and try again."),
            502,
        )


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Trade Planner — NSE Intraday (Live)</title>
<style>
  :root{
    --bg:#f5f5f4; --card:#ffffff; --line:#d6d3d1; --soft:#f0efee;
    --ink:#1c1917; --mut:#78716c;
    --navy:#1e1b4b; --navysoft:#eef2ff; --navyink:#3730a3;
    --up:#047857; --upbg:#ecfdf5; --upline:#a7f3d0;
    --dn:#be123c; --dnbg:#fff1f2; --dnline:#fecdd3;
    --warn:#b45309; --warnbg:#fffbeb; --warnline:#fde68a;
    --gold:#fbbf24;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
       font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
  .mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
        font-variant-numeric:tabular-nums}
  header{background:var(--navy);color:#f5f5f4}
  .wrap{max-width:760px;margin:0 auto;padding:16px}
  .hrow{display:flex;justify-content:space-between;align-items:center}
  .brand{font-weight:700;letter-spacing:.2em}
  .sub{font-size:11px;color:#c7d2fe;letter-spacing:.18em;text-transform:uppercase;margin-top:2px}
  .edu{background:var(--gold);color:var(--navy);font-weight:700;font-size:11px;
       letter-spacing:.15em;padding:3px 10px;border-radius:999px}
  .card{background:var(--card);border:1px solid var(--line);border-radius:12px;
        padding:16px;margin-top:16px}
  .eyebrow{font-size:11px;letter-spacing:.18em;text-transform:uppercase;
           color:var(--mut);margin-bottom:8px}
  .row{display:flex;gap:8px}
  input[type=text]{width:100%;border:1px solid var(--line);border-radius:8px;
        padding:9px 12px;font-size:15px;background:#fff;color:var(--ink)}
  input[type=text]:focus{outline:2px solid var(--navyink);outline-offset:1px}
  #symbol{text-transform:uppercase}
  button{border:0;border-radius:8px;background:var(--navy);color:#f5f5f4;
         padding:9px 18px;font-size:14px;letter-spacing:.05em;cursor:pointer}
  button:disabled{opacity:.6;cursor:wait}
  button:focus{outline:2px solid var(--navyink);outline-offset:1px}
  .grid4{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:12px}
  .grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
  @media(max-width:560px){.grid4{grid-template-columns:1fr 1fr}}
  label span{display:block;font-size:10px;letter-spacing:.16em;text-transform:uppercase;
             color:var(--mut);margin-bottom:4px}
  .status{font-size:12px;color:var(--mut);margin-top:10px;line-height:1.7}
  .status b{color:var(--ink)}
  .feed{font-size:10px;letter-spacing:.14em;border-radius:999px;padding:2px 9px;
        font-weight:700;margin-right:6px;white-space:nowrap}
  .feed.live{background:var(--upbg);color:var(--up);border:1px solid var(--upline)}
  .feed.lag{background:var(--warnbg);color:var(--warn);border:1px solid var(--warnline)}
  .err{color:var(--dn);font-size:13px;margin-top:10px}
  .toggle{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--mut);
          margin-top:10px;user-select:none}
  .bias{border-radius:12px;padding:10px;text-align:center;font-weight:600;
        font-size:13px;letter-spacing:.06em;margin-top:16px}
  .bias.bull{background:var(--upbg);color:var(--up);border:1px solid var(--upline)}
  .bias.bear{background:var(--dnbg);color:var(--dn);border:1px solid var(--dnline)}
  .bias.flat{background:var(--soft);color:var(--mut);border:1px solid var(--line)}
  .ladder{padding:0;overflow:hidden}
  .ladder .eyebrow{padding:12px 16px 8px;margin:0;border-bottom:1px solid var(--soft)}
  .lrow{display:flex;justify-content:space-between;align-items:center;
        padding:8px 16px;border-bottom:1px solid var(--soft);font-size:14px}
  .lrow:last-child{border-bottom:0}
  .lrow.pivot{background:var(--navysoft)}
  .lk{font-size:11px;letter-spacing:.16em}
  .lk.r{color:var(--up)} .lk.s{color:var(--dn)}
  .lk.p{color:var(--navyink);font-weight:700}
  .ltp{background:var(--navy);color:#f5f5f4;font-size:11px;border-radius:999px;
       padding:2px 9px;margin-right:8px}
  .plans{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:16px}
  @media(max-width:640px){.plans{grid-template-columns:1fr}}
  .plan{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
  .plan.off{opacity:.55}
  .phead{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px}
  .pside{font-weight:700;font-size:13px;letter-spacing:.16em}
  .pside.long{color:var(--up)} .pside.short{color:var(--dn)}
  .chip{font-size:11px;border-radius:999px;padding:2px 9px;background:var(--soft);color:var(--mut)}
  .chip.skip{background:var(--warnbg);color:var(--warn)}
  .trio{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;text-align:center;margin-bottom:10px}
  .cell{border-radius:8px;padding:8px 4px;border:1px solid var(--soft);background:var(--soft)}
  .cell .t{font-size:10px;letter-spacing:.14em;text-transform:uppercase;color:var(--mut)}
  .cell .v{font-weight:600;margin-top:2px}
  .cell.stop{background:var(--dnbg);border-color:var(--dnline)}
  .cell.stop .t,.cell.stop .v{color:var(--dn)}
  .cell.tgt{background:var(--upbg);border-color:var(--upline)}
  .cell.tgt .t,.cell.tgt .v{color:var(--up)}
  .kv{display:flex;justify-content:space-between;font-size:13px;padding:2px 0}
  .kv .k{color:var(--mut)} .win{color:var(--up)} .loss{color:var(--dn)}
  .pnote{font-size:12px;color:var(--mut);margin-top:10px}
  .pnote.warn{color:var(--warn)}
  .warnbox{display:flex;gap:8px;background:var(--warnbg);border:1px solid var(--warnline);
           color:var(--warn);border-radius:12px;padding:12px;font-size:13px;margin-top:16px}
  .note{font-size:13px;line-height:1.55;color:#44403c}
  .foot{font-size:11px;color:var(--mut);line-height:1.6;padding:20px 0 40px}
</style>
</head>
<body>
<header><div class="wrap hrow">
  <div>
    <div class="brand mono">TRADE PLANNER</div>
    <div class="sub">NSE intraday &middot; live &middot; pivot method</div>
  </div>
  <span class="edu mono">EDU</span>
</div></header>

<div class="wrap">
  <div class="card">
    <div class="row">
      <input id="symbol" class="mono" type="text" placeholder="NSE symbol — RELIANCE, TCS, HDFCBANK…"
             onkeydown="if(event.key==='Enter')fetchQuote()" />
      <button id="fbtn" onclick="fetchQuote()">Fetch</button>
    </div>
    <div class="toggle">
      <input type="checkbox" id="auto" onchange="autoToggle()" />
      <label for="auto">Auto-refresh every 10 seconds</label>
    </div>
    <div id="status" class="status">No data yet — fetch a symbol, or type yesterday&rsquo;s numbers from your broker app.</div>
    <div id="err" class="err" style="display:none"></div>

    <div class="grid4">
      <label><span>Prev high</span><input class="mono" type="text" inputmode="decimal" id="H" oninput="render()"></label>
      <label><span>Prev low</span><input class="mono" type="text" inputmode="decimal" id="L" oninput="render()"></label>
      <label><span>Prev close</span><input class="mono" type="text" inputmode="decimal" id="C" oninput="render()"></label>
      <label><span>Live price</span><input class="mono" type="text" inputmode="decimal" id="LTP" oninput="render()"></label>
    </div>
    <div class="grid2">
      <label><span>Capital (&#8377;)</span><input class="mono" type="text" inputmode="decimal" id="cap" value="100000" oninput="render()"></label>
      <label><span>Risk per trade (%)</span><input class="mono" type="text" inputmode="decimal" id="rp" value="0.75" oninput="render()"></label>
    </div>
  </div>

  <div id="out"></div>

  <p class="foot">Educational tool only — not investment advice; not SEBI-registered. The NSE-direct feed is
  an unofficial public endpoint and may pause occasionally; the app then falls back to Yahoo (delayed up to
  ~15 min). The badge above shows which feed is active — <b>when it says DELAYED, verify the price on your
  broker app before trading.</b> Pivot levels are a planning framework, not a prediction; most intraday
  traders lose money. Charge estimates assume a &#8377;20/order discount broker. Trade only with money you
  can afford to lose.</p>
</div>

<script>
const $ = id => document.getElementById(id);
const N = id => parseFloat($(id).value);
const fmt = (n,d=2)=>Number(n).toLocaleString('en-IN',{minimumFractionDigits:d,maximumFractionDigits:d});
const inr = (n,d=0)=>'\u20B9'+fmt(n,d);
let timer = null;

function estCharges(buyVal, sellVal){
  const brokerage = 40;
  const stt = sellVal*0.00025;
  const txn = (buyVal+sellVal)*0.0000297;
  const sebi = (buyVal+sellVal)*0.000001;
  const stamp = buyVal*0.00003;
  const gst = 0.18*(brokerage+txn+sebi);
  return brokerage+stt+txn+sebi+stamp+gst;
}

async function fetchQuote(silent){
  const sym = $('symbol').value.trim().toUpperCase();
  if(!sym){ if(!silent) showErr('Enter an NSE symbol first, e.g. RELIANCE or TCS.'); return; }
  const btn = $('fbtn');
  if(!silent){ btn.disabled = true; btn.textContent = 'Fetching…'; }
  try{
    const r = await fetch('/api/quote?symbol='+encodeURIComponent(sym));
    const j = await r.json();
    if(!r.ok) throw new Error(j.error || 'Fetch failed.');
    $('H').value=j.prevHigh; $('L').value=j.prevLow; $('C').value=j.prevClose; $('LTP').value=j.price;
    const badge = j.live
      ? '<span class="feed live mono">LIVE &middot; NSE</span>'
      : '<span class="feed lag mono">DELAYED &middot; YAHOO</span>';
    const t = new Date().toLocaleTimeString('en-IN',{hour12:false});
    $('status').innerHTML = badge+'<b>'+j.symbol+'</b> &middot; prev day '+j.prevDate
      +' &middot; updated '+t
      +(j.exchTime ? ' <span class="mono">(exch: '+j.exchTime+')</span>' : '')
      +(j.live ? '' : ' &middot; <b>verify price on your broker before trading.</b>');
    showErr('');
    render();
  }catch(e){
    if(silent){ $('status').innerHTML += ' &middot; refresh failed, retrying&hellip;'; }
    else showErr(e.message);
  }
  finally{ btn.disabled=false; btn.textContent='Fetch'; }
}

function autoToggle(){
  if($('auto').checked){ timer = setInterval(()=>fetchQuote(true), 10000); }
  else { clearInterval(timer); timer = null; }
}

function showErr(msg){
  const e = $('err');
  e.style.display = msg ? 'block' : 'none';
  e.textContent = msg;
}

function planCard(p){
  const skip = p.rr < 1.5 || p.qty < 1;
  const chip = skip ? '<span class="chip skip mono">Skip</span>'
                    : '<span class="chip mono">RR 1:'+fmt(p.rr,1)+'</span>';
  let note = '';
  if(!p.active) note = '<div class="pnote">Inactive: price is on the other side of the pivot. Trade with the bias, not against it.</div>';
  else if(skip) note = '<div class="pnote warn">'+(p.qty<1
      ? 'Risk per share exceeds your risk budget — reduce risk or skip.'
      : 'Reward vs risk is below 1:1.5 today — skipping is a position too.')+'</div>';
  return '<div class="plan'+(p.active?'':' off')+'">'
    +'<div class="phead"><span class="pside mono '+p.cls+'">'+p.side+' PLAN</span>'+chip+'</div>'
    +'<div class="trio mono">'
      +'<div class="cell"><div class="t">Entry</div><div class="v">'+fmt(p.entry)+'</div></div>'
      +'<div class="cell stop"><div class="t">Stop</div><div class="v">'+fmt(p.sl)+'</div></div>'
      +'<div class="cell tgt"><div class="t">Target</div><div class="v">'+fmt(p.target)+'</div></div>'
    +'</div>'
    +'<div class="mono">'
      +'<div class="kv"><span class="k">Move to target</span><span>'+fmt(p.pct)+'%</span></div>'
      +'<div class="kv"><span class="k">Risk / share</span><span>'+inr(p.rps,2)+'</span></div>'
      +'<div class="kv"><span class="k">Qty (risk '+inr(p.riskAmt)+')</span><span>'+p.qty+'</span></div>'
      +'<div class="kv"><span class="k">Approx MIS margin</span><span>'+inr(p.margin)+'</span></div>'
      +'<div class="kv"><span class="k">If target hits (net)</span><span class="win">+'+inr(p.netWin)+'</span></div>'
      +'<div class="kv"><span class="k">If stop hits (net)</span><span class="loss">&minus;'+inr(Math.abs(p.netLoss))+'</span></div>'
    +'</div>'+note+'</div>';
}

function render(){
  const H=N('H'), L=N('L'), C=N('C'), LTP=N('LTP');
  const cap=N('cap')||0, rp=N('rp')||0;
  const ok=[H,L,C,LTP].every(v=>isFinite(v)&&v>0) && H>=L && cap>0 && rp>0;
  const out=$('out');
  if(!ok){ out.innerHTML=''; return; }

  const P=(H+L+C)/3, R1=2*P-L, S1=2*P-H, R2=P+(H-L), S2=P-(H-L), R3=H+2*(P-L), S3=L-2*(H-P);
  const bias = LTP>P ? 'bull' : LTP<P ? 'bear' : 'flat';
  const riskAmt = cap*rp/100;

  const lR=R1-P, lQ=lR>0?Math.floor(riskAmt/lR):0;
  const long={side:'LONG',cls:'long',active:bias==='bull',entry:R1,sl:P,target:R2,
    rr:lR>0?(R2-R1)/lR:0,qty:lQ,pct:(R2-R1)/R1*100,margin:R1*lQ/5,rps:lR,riskAmt,
    netWin:(R2-R1)*lQ-estCharges(R1*lQ,R2*lQ), netLoss:-(lR*lQ)-estCharges(R1*lQ,P*lQ)};

  const sR=P-S1, sQ=sR>0?Math.floor(riskAmt/sR):0;
  const short={side:'SHORT',cls:'short',active:bias==='bear',entry:S1,sl:P,target:S2,
    rr:sR>0?(S1-S2)/sR:0,qty:sQ,pct:(S1-S2)/S1*100,margin:S1*sQ/5,rps:sR,riskAmt,
    netWin:(S1-S2)*sQ-estCharges(S2*sQ,S1*sQ), netLoss:-(sR*sQ)-estCharges(P*sQ,S1*sQ)};

  const rows=[['R3',R3,'r'],['R2',R2,'r'],['R1',R1,'r'],['PIVOT',P,'p'],['S1',S1,'s'],['S2',S2,'s'],['S3',S3,'s']];
  let nearest=rows[0];
  for(const r of rows){ if(Math.abs(r[1]-LTP)<Math.abs(nearest[1]-LTP)) nearest=r; }
  const ladder=rows.map(r=>'<div class="lrow mono'+(r[2]==='p'?' pivot':'')+'">'
    +'<span class="lk '+r[2]+'">'+r[0]+'</span><span>'
    +(r[0]===nearest[0]?'<span class="ltp">LTP '+fmt(LTP)+'</span>':'')
    +'<span'+(r[2]==='p'?' style="font-weight:700;color:var(--navyink)"':'')+'>'+fmt(r[1])+'</span>'
    +'</span></div>').join('');

  const rangeWarn = (C>H||C<L)
    ? '<div class="warnbox">&#9888;&nbsp; Close is outside the high&ndash;low range. Double-check the numbers before trusting these levels.</div>' : '';
  const biasTxt = bias==='bull' ? 'BIAS: BULLISH — price above pivot'
                : bias==='bear' ? 'BIAS: BEARISH — price below pivot'
                : 'AT PIVOT — no edge, wait';
  const refQty = Math.max(long.qty,1);

  out.innerHTML = rangeWarn
    +'<div class="bias '+bias+' mono">'+biasTxt+'</div>'
    +'<div class="card ladder"><div class="eyebrow">Level ladder (classic pivots)</div>'+ladder+'</div>'
    +'<div class="plans">'+planCard(long)+planCard(short)+'</div>'
    +'<div class="card"><div class="eyebrow">Before you press buy</div>'
    +'<p class="note">Take the trade only in the direction of the bias, only between 9:30&ndash;11:00 or '
    +'1:30&ndash;3:00, and only if the entry level actually breaks with volume — these are planned levels, '
    +'not predictions. Stop for the day after two losses. Square off everything by 3:15 PM. Net figures '
    +'above already include roughly '+inr(estCharges(LTP*refQty,LTP*refQty))
    +' in estimated charges (&#8377;20/order broker, STT, GST, stamp).</p></div>';
}
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return Response(INDEX_HTML, mimetype="text/html")


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


if __name__ == "__main__":
    ip = lan_ip()
    print("\n  Trade Planner running:")
    print(f"    This computer:     http://localhost:{PORT}")
    if ip:
        print(f"    Phone (same WiFi): http://{ip}:{PORT}")
    print("  Press Ctrl+C to stop.\n")
    app.run(host=HOST, port=PORT, debug=False)
