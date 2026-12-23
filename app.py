#!/usr/bin/env python3
# JIHENG Quant public read-only terminal. No personal data, no write APIs.
import os, json, urllib.request, urllib.parse, time, re
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor

CACHE = {}
def raw(url, ttl=5, enc="utf-8", ref="https://finance.sina.com.cn/"):
    now = time.time()
    if url in CACHE and now - CACHE[url][0] < ttl:
        return CACHE[url][1]
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": ref})
    data = urllib.request.urlopen(req, timeout=12).read().decode(enc, "ignore")
    CACHE[url] = (now, data)
    return data

def jget(url, ttl=5, ref="https://finance.sina.com.cn/"):
    return json.loads(raw(url, ttl, "utf-8", ref))

def sym(c):
    return ("sh" if c.startswith(("6", "9", "5")) else "sz") + c

def bj(ts=None):
    return time.strftime("%H:%M:%S", time.gmtime((ts or time.time()) + 28800))

def sina_quote(codes):
    txt = raw("https://hq.sinajs.cn/list=" + ",".join(codes), 3, "gbk")
    out = {}
    for m in re.finditer(r'hq_str_(\w+)="([^"]*)"', txt):
        p = m.group(2).split(",")
        if len(p) > 10 and p[0]:
            prev = float(p[2] or 0); price = float(p[3] or 0)
            out[m.group(1)] = {
                "name": p[0], "open": float(p[1] or 0), "prev": prev, "price": price,
                "pct": round((price - prev) / prev * 100, 2) if prev else 0,
                "high": float(p[4] or 0), "low": float(p[5] or 0),
                "volume": float(p[8] or 0), "amount": float(p[9] or 0),
                "date": p[30] if len(p) > 30 else "", "time": p[31] if len(p) > 31 else "",
                "bids": [[float(p[11 + i * 2] or 0), float(p[10 + i * 2] or 0)] for i in range(5)] if len(p) > 20 else [],
                "asks": [[float(p[21 + i * 2] or 0), float(p[20 + i * 2] or 0)] for i in range(5)] if len(p) > 30 else [],
            }
    return out

def klines_sina(c):
    d = jget(f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={sym(c)}&scale=240&ma=no&datalen=250", 60)
    return [[x["day"], float(x["open"]), float(x["close"]), float(x["high"]), float(x["low"]), float(x["volume"])] for x in d]

def yahoo_chart(symbol, rng="1y", interval="1d"):
    d = jget(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range={rng}&interval={interval}", 15, "https://finance.yahoo.com/")
    r = d["chart"]["result"][0]; q = r["indicators"]["quote"][0]; meta = r.get("meta", {})
    rows = []
    for i, t in enumerate(r.get("timestamp", [])):
        if q["close"][i] is None:
            continue
        rows.append([time.strftime("%Y-%m-%d", time.gmtime(t + 28800)), q["open"][i], q["close"][i], q["high"][i], q["low"][i], q["volume"][i] or 0])
    price = meta.get("regularMarketPrice") or (rows[-1][2] if rows else 0)
    prev = meta.get("chartPreviousClose") or meta.get("previousClose") or (rows[-2][2] if len(rows) > 1 else price)
    return {"data_time": bj(meta.get("regularMarketTime")) if meta.get("regularMarketTime") else bj(), "price": price, "pct": round((price - prev) / prev * 100, 2) if prev else 0, "klines": rows}

def klines_yahoo(c):
    return yahoo_chart(c + (".SS" if c.startswith(("6", "9")) else ".SZ"))["klines"]

def search_stocks(q):
    q = q.strip()[:20]
    if not q:
        return []
    if re.fullmatch(r"\d{6}", q):
        quote = sina_quote([sym(q)]).get(sym(q), {})
        return [{"code": q, "name": quote.get("name", q)}]
    txt = raw("https://suggest3.sinajs.cn/suggest/type=11,12&key=" + urllib.parse.quote(q), 30, "gbk")
    m = re.search(r'suggestvalue="([^"]*)"', txt)
    out, seen = [], set()
    if m:
        for item in m.group(1).split(";"):
            p = item.split(",")
            if len(p) >= 4 and re.fullmatch(r"\d{6}", p[2]) and p[2] not in seen:
                seen.add(p[2]); out.append({"code": p[2], "name": p[0]})
    return out[:12]

def rank(asc=0, num=80, sort="changepercent"):
    return jget(f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page=1&num={num}&sort={sort}&asc={asc}&node=hs_a&symbol=&_s_r_a=page", 8)

def pool_and_limit():
    rows = rank(0, 100)
    pool, limit = [], []
    for s in rows:
        pct = float(s.get("changepercent") or 0); amt = float(s.get("amount") or 0)
        item = {"code": s["code"], "name": s["name"], "pct": round(pct, 2),
                "price": float(s["trade"] or 0), "amount": amt,
                "turnover": float(s.get("turnoverratio") or 0)}
        if 9.8 <= pct <= 30 and "ST" not in s["name"]:
            limit.append(item)
        if pct > 3 and amt > 2e8 and "ST" not in s["name"] and len(pool) < 20:
            pool.append(item)
    return pool, limit[:30]

def themes():
    txt = raw("https://money.finance.sina.com.cn/q/view/newFLJK.php?param=industry", 10, "gbk")
    rows = []
    for v in re.findall(r':"([^"]+)"', txt):
        p = v.split(",")
        if len(p) >= 13:
            rows.append({"name": p[1], "count": int(float(p[2])), "pct": round(float(p[5]), 2),
                         "amount": float(p[7]), "leader_code": p[8][-6:],
                         "leader_pct": round(float(p[9]), 2), "leader_price": float(p[10]),
                         "leader": p[12]})
    rows.sort(key=lambda x: x["pct"], reverse=True)
    return rows[:6]

def index_spark(symbol):
    d = jget(f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={symbol}&scale=5&ma=no&datalen=60", 30)
    return [float(x["close"]) for x in d]

def domestic_news():
    d = jget("https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=30&page=1", 20)
    out = []
    for x in d["result"]["data"]:
        out.append({"source": "新浪财经", "time": time.strftime("%m-%d %H:%M", time.gmtime(int(x.get("ctime", 0)) + 28800)),
                    "title": x.get("title", ""), "url": x.get("url", "")})
    return out

RSS = [("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
       ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
       ("金融时报", "https://www.ft.com/rss/home")]
def foreign_news():
    out = []
    for name, url in RSS:
        try:
            root = ET.fromstring(raw(url, 60, "utf-8", "https://www.google.com/"))
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                if title:
                    out.append({"source": name, "time": (it.findtext("pubDate") or "")[:25],
                                "title": title, "url": (it.findtext("link") or "").strip()})
                if len([x for x in out if x["source"] == name]) >= 10:
                    break
        except Exception:
            continue
    return out[:30]

def calendar():
    root = ET.fromstring(raw("https://nfs.faireconomy.media/ff_calendar_thisweek.xml", 600, "utf-8", "https://www.forexfactory.com/"))
    out = []
    for e in root.iter("event"):
        impact = (e.findtext("impact") or "").strip()
        country = (e.findtext("country") or "").strip()
        if impact not in ("High", "Medium") or country not in ("USD", "CNY", "EUR", "JPY", "GBP"):
            continue
        out.append({"title": (e.findtext("title") or "").strip(), "country": country,
                    "date": (e.findtext("date") or "").strip(), "time": (e.findtext("time") or "").strip(),
                    "impact": "高" if impact == "High" else "中",
                    "forecast": (e.findtext("forecast") or "").strip(),
                    "previous": (e.findtext("previous") or "").strip()})
    return out[:40]

COMMODITIES = [("COMEX黄金", "GC=F", "美元/盎司"), ("COMEX白银", "SI=F", "美元/盎司"),
               ("WTI原油", "CL=F", "美元/桶"), ("布伦特原油", "BZ=F", "美元/桶"),
               ("COMEX铜", "HG=F", "美元/磅"), ("美元指数", "DX-Y.NYB", "")]
CRYPTO = [("比特币 BTC", "BTC-USD"), ("以太坊 ETH", "ETH-USD"), ("Solana SOL", "SOL-USD"),
          ("瑞波币 XRP", "XRP-USD"), ("狗狗币 DOGE", "DOGE-USD"), ("币安币 BNB", "BNB-USD")]
def assets(items):
    def one(it):
        name, symbol = it[0], it[1]
        try:
            d = yahoo_chart(symbol, "1d", "5m")
            return {"name": name, "data_time": d.get("data_time",""), "price": round(d["price"], 4), "pct": d["pct"],
                    "unit": it[2] if len(it) > 2 else "美元",
                    "spark": [round(r[2], 4) for r in d["klines"][-30:]]}
        except Exception:
            return {"name": name, "data_time": d.get("data_time",""), "price": None, "pct": 0, "unit": "", "spark": []}
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(one, items))

HTML = r"""<!doctype html><html lang=zh><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>玑衡 · JIHENG Quant 公开版</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#030712;color:#e8f4ff;font-family:"Yuanti SC","PingFang SC","Microsoft YaHei",sans-serif}
header{padding:14px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;position:sticky;top:0;background:#030712ee;z-index:9;border-bottom:1px solid #123}
h1{font-size:22px;margin:0;background:linear-gradient(90deg,#00f5a0,#00d9f5,#ff3860);-webkit-background-clip:text;color:transparent}
.warn{background:#2a1d05;color:#ffd166;padding:8px 16px;font-size:13px}
nav{display:flex;gap:8px;overflow-x:auto;padding:10px 14px}nav button{white-space:nowrap}
button,input{background:#10243f;color:#fff;border:1px solid #00d9f5;border-radius:999px;padding:9px 16px;font-size:15px}
button{background:linear-gradient(90deg,#00b37a,#0077ff);border:0;cursor:pointer}
nav button{background:#0b1626;border:1px solid #1e4d7a}nav button.on{background:linear-gradient(90deg,#00b37a,#0077ff)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:14px;padding:14px}
.card{background:#071426;border:1px solid #17365d;border-radius:18px;padding:16px;box-shadow:0 0 24px #00d9f522}
.card h2{margin:0 0 12px;font-size:18px;color:#7ee7ff}
.up{color:#ff3860}.down{color:#00e676}li{margin:9px 0;cursor:pointer;line-height:1.45}
canvas{width:100%;height:280px}.idx{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.idx div{background:#040d1d;border:1px solid #123;border-radius:12px;padding:10px}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{padding:7px 4px;border-bottom:1px solid #123;text-align:right}
td:first-child,th:first-child{text-align:left}
.scrollbox{height:360px;overflow:hidden;position:relative}
.scrollin{animation:up 60s linear infinite}.scrollbox:hover .scrollin,.scrollbox:active .scrollin{animation-play-state:paused}
@keyframes up{from{transform:translateY(0)}to{transform:translateY(-50%)}}
.newsitem{padding:10px 0;border-bottom:1px solid #123;line-height:1.5}.newsitem small{color:#8fb8d8}
#suggest div{padding:10px;border-bottom:1px solid #123;cursor:pointer}
.searchrow{display:flex;gap:8px}.searchrow input{flex:1;min-width:0}
small{color:#8fb8d8}.hide{display:none}
.hero{grid-column:1/-1;background:linear-gradient(160deg,#04140f,#071426 55%,#0a1030);border:1px solid #00f5a055}
.hero h2{font-size:24px;color:#00f5a0}.sub{color:#9fd8ff;margin:-6px 0 14px}
.strip{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}
.strip div{background:#020a14;border:1px solid #14532d;border-radius:14px;padding:10px;text-align:center}
.strip b{font-size:24px;color:#00f5a0;display:block}
.themes{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}
.theme{background:#020a14;border:1px solid #0e7490;border-radius:16px;padding:14px;cursor:pointer}
.theme .rank{color:#ffd166;font-weight:700}.theme h3{margin:6px 0;font-size:20px;color:#e8f4ff}
.bar{height:10px;background:#122;border-radius:99px;overflow:hidden;margin:8px 0}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#00f5a0,#00d9f5,#ff3860)}
.spark{width:100%;height:44px}
@media(max-width:640px){.grid{grid-template-columns:1fr;padding:10px}.strip{grid-template-columns:repeat(2,1fr)}h1{font-size:19px}}
</style>
<header><h1>玑衡 · 量化终端</h1><span id=clock></span><span id=status>数据加载中…</span></header>
<div class=warn>⚠ 股市有风险，投资需谨慎。公开只读版，学习参考，不构成投资建议，不荐股、不承诺收益。</div>
<nav id=nav></nav>
<main id=main class=grid>
<section class="card hero" data-sec="市场概览"><h2>市场概览</h2><p class=sub>先看今日题材，再结合盘中情绪与主要指数确认市场状态</p>
<div class=strip id=strip><div>加载中…</div></div>
<h2 style="font-size:19px">🔥 今日题材 TOP · 核心股</h2><div class=themes id=themes>加载中…</div>
<small>按行业平均涨幅排序，核心股为该行业领涨股；排名反映当前强度，不是买入信号。</small>
<h2 style="font-size:19px;margin-top:18px">市场情绪</h2><div id=emotion>加载中…</div>
<h2 style="font-size:19px;margin-top:18px">主要指数 · 当日走势</h2><div id=indices class=idx>加载中…</div></section>
<section class=card data-sec="行情K线"><h2>行情K线 · 个股搜索</h2>
<div class=searchrow><input id=q placeholder="输入股票名称或代码，如 杭钢股份 / 600126"><button onclick=doSearch()>搜索</button></div>
<div id=suggest></div><div id=quote>加载中…</div><canvas id=k width=700 height=280></canvas><div id=book></div></section>
<section class=card data-sec="选股池"><h2>选股池 · 实时异动</h2><ol id=pool><li>加载中…</li></ol><small>涨幅与成交额筛选，只读展示，点股票看K线。</small></section>
<section class=card data-sec="题材涨停"><h2>题材涨停 · 涨停强势股</h2><ol id=limitup><li>加载中…</li></ol></section>
<section class=card data-sec="重要新闻"><h2>重要新闻 · 国内 <small id=newsCnTime></small></h2><div class=scrollbox><div class=scrollin id=newsCn>加载中…</div></div></section>
<section class=card data-sec="重要新闻"><h2>重要新闻 · 国外 <small id=newsEnTime></small></h2><div class=scrollbox><div class=scrollin id=newsEn style="animation-duration:75s">加载中…</div></div><small>国外为外媒原文标题，点开看原文。</small></section>
<section class=card data-sec="财经日历"><h2>财经日历 · 本周重要事件</h2><div id=cal>加载中…</div></section>
<section class=card data-sec="大宗商品"><h2>大宗商品 <small id=commTime></small></h2><div id=comm>加载中…</div></section>
<section class=card data-sec="虚拟资产"><h2>虚拟资产 <small id=cryptoTime></small></h2><div id=crypto>加载中…</div><small>虚拟资产波动大，风险自担。</small></section>
</main>
<script>
const secs=['全部','市场概览','行情K线','选股池','题材涨停','重要新闻','财经日历','大宗商品','虚拟资产'];
nav.innerHTML=secs.map((s,i)=>`<button class="${i==0?'on':''}" onclick="showSec('${s}',this)">${s}</button>`).join('');
function showSec(s,btn){document.querySelectorAll('nav button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');
 document.querySelectorAll('[data-sec]').forEach(el=>el.classList.toggle('hide',s!='全部'&&el.dataset.sec!=s))}
setInterval(()=>clock.textContent='北京时间 '+new Date().toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai'}),1000);
async function j(u){let r=await fetch(u+(u.includes('?')?'&':'?')+'_='+Date.now(),{cache:'no-store'});let d=await r.json();if(d.error)throw new Error(d.error);return d}
const cls=v=>v>=0?'up':'down',sgn=v=>(v>=0?'+':'')+v;
let curCode='600126';
async function doSearch(){let v=q.value.trim();if(!v)return;
 if(/^\d{6}$/.test(v)){loadStock(v);return}
 suggest.innerHTML='搜索中…';
 try{let d=await j('/api/search?q='+encodeURIComponent(v));
  suggest.innerHTML=d.results.length?d.results.map(s=>`<div onclick="loadStock('${s.code}')">${s.name} <small>${s.code}</small></div>`).join(''):'没搜到，换个名称或输6位代码';
 }catch(e){suggest.innerHTML='搜索失败，请重试'}}
q.addEventListener('keydown',e=>{if(e.key=='Enter')doSearch()});
async function loadStock(code){if(code)curCode=code;suggest.innerHTML='';
 try{let d=await j('/api/stock?code='+curCode);
  quote.innerHTML=`<h3>${d.name} ${d.code} <small>${d.date} ${d.time} · ${d.source}</small></h3><b class="${cls(d.pct)}" style="font-size:36px">${d.price}</b> <span class="${cls(d.pct)}">${sgn(d.pct)}%</span><p>今开 ${d.open} 高 ${d.high} 低 ${d.low} 昨收 ${d.prev}<br>成交额 ${(d.amount/1e8).toFixed(2)}亿</p>`;
  book.innerHTML='<table><tr><th>卖五档</th><th>价</th><th>量(手)</th></tr>'+d.asks.slice().reverse().map((a,i)=>`<tr><td>卖${5-i}</td><td>${a[0]}</td><td>${(a[1]/100).toFixed(0)}</td></tr>`).join('')
   +d.bids.map((a,i)=>`<tr><td>买${i+1}</td><td>${a[0]}</td><td>${(a[1]/100).toFixed(0)}</td></tr>`).join('')+'</table>';
  draw(d.klines)}catch(e){quote.innerHTML='行情加载失败，正在自动重试…';setTimeout(()=>loadStock(),5000)}}
function draw(ks){let x=k.getContext('2d');x.clearRect(0,0,700,280);if(!ks||!ks.length)return;
 let a=ks.slice(-90),hi=Math.max(...a.map(v=>v[3])),lo=Math.min(...a.map(v=>v[4]));
 a.forEach((v,i)=>{let px=10+i*7.5,y=p=>260-(p-lo)/((hi-lo)||1)*240;
  x.strokeStyle=x.fillStyle=v[2]>=v[1]?'#ff3860':'#00e676';
  x.beginPath();x.moveTo(px,y(v[3]));x.lineTo(px,y(v[4]));x.stroke();
  x.fillRect(px-2,Math.min(y(v[1]),y(v[2])),4,Math.max(2,Math.abs(y(v[1])-y(v[2]))))});
 x.strokeStyle='#ffd166';x.lineWidth=2.5;x.beginPath();
 a.forEach((v,i)=>{if(i<4)return;let ma=a.slice(i-4,i+1).reduce((s,z)=>s+z[2],0)/5;
  let px=10+i*7.5,y=260-(ma-lo)/((hi-lo)||1)*240;i==4?x.moveTo(px,y):x.lineTo(px,y)});
 x.stroke();x.fillStyle='#ffd166';x.font='14px sans-serif';x.fillText('5日线',12,16)}
const newsHtml=list=>{let h=list.map(n=>`<div class=newsitem onclick="window.open('${n.url||'#'}')"><small>${n.source} · ${n.time}</small><br>${n.title}</div>`).join('');return h+h};
const assetHtml=list=>'<table><tr><th>品种</th><th>价格</th><th>涨跌</th></tr>'+list.map(a=>`<tr><td>${a.name}</td><td>${a.price??'—'} <small>${a.unit} ${a.data_time||''}</small></td><td class="${cls(a.pct)}">${sgn(a.pct)}%</td></tr>`).join('')+'</table>';
async function loadAll(){try{let d=await j('/api/board');status.textContent='已更新 '+d.updated+' 北京时间 · 每15秒自动刷新';commTime.textContent='更新 '+d.updated;cryptoTime.textContent='更新 '+d.updated;newsCnTime.textContent='更新 '+d.updated;newsEnTime.textContent='更新 '+d.updated;
 strip.innerHTML=`<div><b>${d.emotion.score}</b>情绪分</div><div><b>${d.emotion.limitUp}</b>涨停强势</div><div><b>${d.pool.length}</b>异动入池</div><div><b>${d.updated}</b>更新(北京)</div>`;
 themes.innerHTML=(d.themes||[]).slice(0,3).map((t,i)=>`<div class=theme onclick="loadStock('${t.leader_code}')"><span class=rank>TOP ${i+1}</span> <span class="${cls(t.pct)}">${sgn(t.pct)}%</span><h3>${t.name}</h3><small>${t.count}只成分 · 成交额 ${(t.amount/1e8).toFixed(1)}亿</small><p>核心股 <b>${t.leader}</b> ${t.leader_code} <span class="${cls(t.leader_pct)}">${sgn(t.leader_pct)}%</span> ${t.leader_price}</p></div>`).join('')||'题材数据加载中…';
 emotion.innerHTML=`<div class=bar><i style="width:${d.emotion.score}%"></i></div>情绪分 <b style="font-size:28px;color:#00f5a0">${d.emotion.score}</b> · 涨停强势 ${d.emotion.limitUp}只<br><small>${d.emotion.note}</small>`;
 indices.innerHTML=d.indices.map((i,n)=>`<div>${i.name}<br><b class="${cls(i.pct)}" style="font-size:22px">${i.price}</b> <span class="${cls(i.pct)}">${sgn(i.pct)}%</span><canvas class=spark id=sp${n} width=300 height=44></canvas><small>${i.date||''} ${i.time||''} · 成交额 ${(i.amount/1e8).toFixed(0)}亿</small></div>`).join('')||'暂无指数数据';
 d.indices.forEach((it,n)=>{let c=document.getElementById('sp'+n);if(!c||!it.spark||it.spark.length<2)return;let x=c.getContext('2d'),a=it.spark,hi=Math.max(...a),lo=Math.min(...a);x.strokeStyle=it.pct>=0?'#ff3860':'#00e676';x.lineWidth=2;x.beginPath();a.forEach((v,i)=>{let px=i/(a.length-1)*296+2,py=40-(v-lo)/((hi-lo)||1)*36;i?x.lineTo(px,py):x.moveTo(px,py)});x.stroke()});
 pool.innerHTML=d.pool.map(s=>`<li onclick="loadStock('${s.code}')">${s.name} ${s.code} <span class=up>${sgn(s.pct)}%</span> ${s.price} 成交额 ${(s.amount/1e8).toFixed(1)}亿</li>`).join('')||'<li>暂无强势异动</li>';
 limitup.innerHTML=d.limitup.map(s=>`<li onclick="loadStock('${s.code}')">${s.name} ${s.code} <span class=up>${sgn(s.pct)}%</span> ${s.price} 换手 ${s.turnover}%</li>`).join('')||'<li>暂无涨停强势股</li>';
 newsCn.innerHTML=newsHtml(d.news_cn);newsEn.innerHTML=newsHtml(d.news_en);
 cal.innerHTML='<table><tr><th>事件</th><th>日期</th><th>重要</th><th>预期/前值</th></tr>'+d.calendar.map(e=>`<tr><td>${e.country} ${e.title}</td><td>${e.date} ${e.time}</td><td>${e.impact}</td><td>${e.forecast||'—'}/${e.previous||'—'}</td></tr>`).join('')+'</table>';
 comm.innerHTML=assetHtml(d.commodities);crypto.innerHTML=assetHtml(d.crypto);
 }catch(e){status.textContent='数据加载失败，自动重试中';setTimeout(loadAll,5000)}}
loadStock();loadAll();setInterval(loadAll,15000);setInterval(()=>loadStock(),10000);document.addEventListener('visibilitychange',()=>{if(!document.hidden){loadAll();loadStock()}});window.addEventListener('focus',()=>{loadAll();loadStock()});
</script></html>"""

class H(BaseHTTPRequestHandler):
    def sendj(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json;charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/":
                b = HTML.encode(); self.send_response(200)
                self.send_header("Content-Type", "text/html;charset=utf-8"); self.send_header("Cache-Control", "no-store")
                self.end_headers(); self.wfile.write(b)
            elif u.path == "/health":
                self.sendj({"ok": True, "version": "full-public-4-realtime"})
            elif u.path == "/api/search":
                self.sendj({"results": search_stocks(q.get("q", [""])[0])})
            elif u.path == "/api/stock":
                c = re.sub(r"\D", "", q.get("code", ["600126"])[0])[:6] or "600126"
                quote = sina_quote([sym(c)]).get(sym(c))
                if not quote:
                    raise Exception("quote empty")
                try:
                    kl = klines_sina(c); src = "新浪行情"
                except Exception:
                    kl = klines_yahoo(c); src = "Yahoo行情"
                self.sendj({"code": c, "source": src, "klines": kl[-250:], **quote})
            elif u.path == "/api/board":
                idx = sina_quote(["sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000016"])
                indices = [idx[k] for k in ["sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000016"] if k in idx]
                for it, s in zip(indices, ["sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000016"]):
                    try: it["spark"] = index_spark(s)
                    except Exception: it["spark"] = []
                def safe(fn, default):
                    try: return fn()
                    except Exception: return default
                with ThreadPoolExecutor(max_workers=6) as ex:
                    f_pool = ex.submit(safe, pool_and_limit, ([], []))
                    f_cn = ex.submit(safe, domestic_news, [])
                    f_en = ex.submit(safe, foreign_news, [])
                    f_cal = ex.submit(safe, calendar, [])
                    f_comm = ex.submit(safe, lambda: assets(COMMODITIES), [])
                    f_crypto = ex.submit(safe, lambda: assets(CRYPTO), [])
                    f_themes = ex.submit(safe, themes, [])
                    pool, limit = f_pool.result(); news_cn = f_cn.result(); news_en = f_en.result()
                    cal = f_cal.result(); comm = f_comm.result(); crypto = f_crypto.result()
                    theme_list = f_themes.result()
                score = min(100, max(0, 35 + len(limit) + len(pool)))
                self.sendj({"indices": indices, "themes": theme_list, "pool": pool, "limitup": limit,
                            "news_cn": news_cn, "news_en": news_en, "calendar": cal,
                            "commodities": comm, "crypto": crypto,
                            "emotion": {"limitUp": len(limit), "score": score,
                                        "note": "按涨幅榜前100强势样本估算"},
                            "updated": bj()})
            else:
                self.send_response(404); self.end_headers()
        except Exception as e:
            self.sendj({"error": str(e)}, 502)

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    print("listening", port)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
