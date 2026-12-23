#!/usr/bin/env python3
import os, json, urllib.request, urllib.parse, time, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
CACHE={}
def raw(url, ttl=15, enc="utf-8", ref="https://finance.sina.com.cn/"):
    now=time.time()
    if url in CACHE and now-CACHE[url][0]<ttl: return CACHE[url][1]
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Referer":ref})
    data=urllib.request.urlopen(req,timeout=12).read().decode(enc,"ignore")
    CACHE[url]=(now,data); return data
def jget(url,ttl=15,ref="https://finance.sina.com.cn/"): return json.loads(raw(url,ttl,"utf-8",ref))
def sym(c): return ("sh" if c.startswith(("6","9","5")) else "sz")+c
def sina_quote(codes):
    txt=raw("https://hq.sinajs.cn/list="+",".join(codes),5,"gbk")
    out={}
    for m in re.finditer(r'hq_str_(\w+)="([^"]*)"',txt):
        p=m.group(2).split(",")
        if len(p)>10 and p[0]:
            prev=float(p[2] or 0); price=float(p[3] or 0)
            out[m.group(1)]={"name":p[0],"open":float(p[1] or 0),"prev":prev,"price":price,
              "pct":round((price-prev)/prev*100,2) if prev else 0,"high":float(p[4] or 0),"low":float(p[5] or 0),
              "volume":float(p[8] or 0),"amount":float(p[9] or 0),"date":p[30],"time":p[31]}
    return out
def klines_sina(c):
    d=jget(f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={sym(c)}&scale=240&ma=no&datalen=250",300)
    return [[x["day"],float(x["open"]),float(x["close"]),float(x["high"]),float(x["low"]),float(x["volume"])] for x in d]
def klines_yahoo(c):
    s=c+(".SS" if c.startswith(("6","9")) else ".SZ")
    d=jget(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?range=1y&interval=1d",300,"https://finance.yahoo.com/")
    r=d["chart"]["result"][0]; q=r["indicators"]["quote"][0]; out=[]
    for i,t in enumerate(r["timestamp"]):
        if q["close"][i] is None: continue
        out.append([time.strftime("%Y-%m-%d",time.gmtime(t+28800)),q["open"][i],q["close"][i],q["high"][i],q["low"][i],q["volume"][i] or 0])
    return out
HTML=r"""<!doctype html><html lang=zh><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>玑衡 · JIHENG Quant</title>
<style>body{margin:0;background:#050a12;color:#e8f4ff;font-family:"Yuanti SC","Microsoft YaHei",sans-serif}header{padding:16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}.logo{font-size:28px}h1{font-size:22px;margin:0;background:linear-gradient(90deg,#00f5a0,#00d9f5,#ff3860);-webkit-background-clip:text;color:transparent}.warn{background:#2a1d05;color:#ffd166;padding:10px 16px;font-size:14px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px;padding:14px}.card{background:#0b1626;border:1px solid #17365d;border-radius:18px;padding:16px;box-shadow:0 0 24px #00d9f522}button,input{background:#10243f;color:#fff;border:1px solid #00d9f5;border-radius:999px;padding:9px 16px}button{background:linear-gradient(90deg,#00b37a,#0077ff);border:0}.up{color:#ff3860}.down{color:#00e676}li{margin:8px 0;cursor:pointer}canvas{width:100%;height:280px}.idx{display:grid;grid-template-columns:1fr 1fr;gap:10px}.idx div{background:#081426;border-radius:12px;padding:10px}</style>
<header><div class=logo>📈</div><h1>玑衡 · 量化终端</h1><span id=clock></span><span id=status>数据加载中…</span></header>
<div class=warn>⚠ 股市有风险，投资需谨慎。本页免费公开查看，只适合学习参考，不构成投资建议，不荐股、不承诺收益。</div>
<div class=grid>
<section class=card><h2>大盘总览</h2><div id=indices class=idx>加载中…</div></section>
<section class=card><h2>行情K线 / 个股实时</h2><input id=code value=600126 maxlength=6 inputmode=numeric><button onclick=loadStock()>查询</button><div id=quote>加载中…</div><canvas id=k width=700 height=280></canvas></section>
<section class=card><h2>情绪周期</h2><div id=emotion>加载中…</div></section>
<section class=card><h2>选股池 · 实时异动</h2><ol id=pool><li>加载中…</li></ol><small>涨幅与成交额筛选，只读展示。</small></section>
<section class=card><h2>消息热点</h2><ul id=news><li>加载中…</li></ul></section>
</div>
<script>
setInterval(()=>clock.textContent='北京时间 '+new Date().toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai'}),1000);
async function j(u){let r=await fetch(u);let d=await r.json();if(d.error)throw new Error(d.error);return d}
const cls=v=>v>=0?'up':'down',sgn=v=>(v>=0?'+':'')+v;
async function loadStock(){try{let c=code.value.trim();let d=await j('/api/stock?code='+c);quote.innerHTML=`<h3>${d.name} ${d.code} <small>${d.date} ${d.time} · ${d.source}</small></h3><b class="${cls(d.pct)}" style="font-size:36px">${d.price}</b> <span class="${cls(d.pct)}">${sgn(d.pct)}%</span><p>高 ${d.high} 低 ${d.low} 成交额 ${(d.amount/1e8).toFixed(2)}亿</p>`;draw(d.klines)}catch(e){quote.innerHTML='行情加载失败，正在自动重试…';setTimeout(loadStock,5000)}}
function draw(ks){let x=k.getContext('2d');x.clearRect(0,0,700,280);if(!ks||!ks.length)return;let a=ks.slice(-90),hi=Math.max(...a.map(v=>v[3])),lo=Math.min(...a.map(v=>v[4]));a.forEach((v,i)=>{let px=10+i*7.5,y=p=>260-(p-lo)/((hi-lo)||1)*240;x.strokeStyle=x.fillStyle=v[2]>=v[1]?'#ff3860':'#00e676';x.beginPath();x.moveTo(px,y(v[3]));x.lineTo(px,y(v[4]));x.stroke();x.fillRect(px-2,Math.min(y(v[1]),y(v[2])),4,Math.max(2,Math.abs(y(v[1])-y(v[2]))))});
 // MA5
 x.strokeStyle='#ffd166';x.lineWidth=2;x.beginPath();a.forEach((v,i)=>{if(i<4)return;let ma=a.slice(i-4,i+1).reduce((s,z)=>s+z[2],0)/5;let px=10+i*7.5,y=260-(ma-lo)/((hi-lo)||1)*240;i==4?x.moveTo(px,y):x.lineTo(px,y)});x.stroke();x.fillStyle='#ffd166';x.fillText('5日线',12,16)}
async function loadAll(){try{let d=await j('/api/board');status.textContent='已更新 '+d.updated;
 indices.innerHTML=d.indices.map(i=>`<div>${i.name}<br><b class="${cls(i.pct)}" style="font-size:22px">${i.price}</b> <span class="${cls(i.pct)}">${sgn(i.pct)}%</span><br><small>成交额 ${(i.amount/1e8).toFixed(0)}亿</small></div>`).join('')||'暂无指数数据';
 emotion.innerHTML=`涨停样本 ${d.emotion.limitUp} · 强势股 ${d.pool.length}<br>情绪分 <b style="font-size:32px">${d.emotion.score}</b><br><small>${d.emotion.note}</small>`;
 pool.innerHTML=d.pool.map(s=>`<li onclick="code.value='${s.code}';loadStock();scrollTo(0,0)">${s.name} ${s.code} <span class=up>${sgn(s.pct)}%</span> ${s.price} 成交额 ${(s.amount/1e8).toFixed(1)}亿</li>`).join('')||'<li>暂无强势异动</li>';
 news.innerHTML=d.news.map(n=>`<li>${n.time} ${n.title}</li>`).join('')||'<li>暂无新闻</li>';
 }catch(e){status.textContent='数据加载失败，自动重试中';setTimeout(loadAll,5000)}}
loadStock();loadAll();setInterval(loadAll,30000);setInterval(loadStock,15000);
</script></html>"""
class H(BaseHTTPRequestHandler):
    def sendj(self,obj,code=200):
        b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(code);self.send_header("Content-Type","application/json;charset=utf-8");self.send_header("Cache-Control","public,max-age=10");self.end_headers();self.wfile.write(b)
    def do_GET(self):
        u=urllib.parse.urlparse(self.path);q=urllib.parse.parse_qs(u.query)
        try:
            if u.path=="/":
                b=HTML.encode();self.send_response(200);self.send_header("Content-Type","text/html;charset=utf-8");self.end_headers();self.wfile.write(b)
            elif u.path=="/health": self.sendj({"ok":True})
            elif u.path=="/api/stock":
                c=re.sub(r"\D","",(q.get("code",["600126"])[0]))[:6] or "600126"
                quote=sina_quote([sym(c)]).get(sym(c))
                if not quote: raise Exception("quote empty")
                try: kl=klines_sina(c); src="新浪行情"
                except Exception: kl=klines_yahoo(c); src="Yahoo行情"
                self.sendj({"code":c,"source":src,"klines":kl[-250:],**quote})
            elif u.path=="/api/board":
                idx=sina_quote(["sh000001","sz399001","sz399006","sh000688"])
                indices=[idx[k] for k in ["sh000001","sz399001","sz399006","sh000688"] if k in idx]
                pool=[];limit_up=0
                try:
                    rows=jget("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page=1&num=60&sort=changepercent&asc=0&node=hs_a&symbol=&_s_r_a=page",20)
                    for s in rows:
                        pct=float(s.get("changepercent") or 0); amt=float(s.get("amount") or 0)
                        if pct>=9.8: limit_up+=1
                        if pct>3 and amt>2e8 and "ST" not in s["name"] and len(pool)<15:
                            pool.append({"code":s["code"],"name":s["name"],"pct":round(pct,2),"price":float(s["trade"]),"amount":amt})
                except Exception: pass
                news=[]
                try:
                    d=jget("https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=15&page=1",60)
                    for x in d["result"]["data"]:
                        news.append({"time":time.strftime("%m-%d %H:%M",time.gmtime(int(x.get("ctime",0))+28800)),"title":x.get("title","")})
                except Exception: pass
                score=min(100,max(0,40+limit_up*2+len(pool)))
                self.sendj({"indices":indices,"pool":pool,"news":news,
                  "emotion":{"limitUp":limit_up,"score":score,"note":"按涨幅榜前60强势样本估算"},
                  "updated":time.strftime("%H:%M:%S",time.gmtime(time.time()+28800))})
            else: self.send_response(404);self.end_headers()
        except Exception as e: self.sendj({"error":str(e)},502)
    def log_message(self,*a): pass
if __name__=="__main__":
    port=int(os.environ.get("PORT","3000"));print("listening",port);ThreadingHTTPServer(("0.0.0.0",port),H).serve_forever()
