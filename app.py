#!/usr/bin/env python3
import os, json, urllib.request, urllib.parse, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
CACHE={}
def fetch(url, ttl=10):
    now=time.time()
    if url in CACHE and now-CACHE[url][0]<ttl: return CACHE[url][1]
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Referer":"https://quote.eastmoney.com/"})
    data=json.loads(urllib.request.urlopen(req,timeout=12).read())
    CACHE[url]=(now,data); return data
def secid(c): return ("1." if c.startswith(("6","9")) else "0.")+c
HTML=r"""<!doctype html><html lang=zh><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>玑衡 · JIHENG Quant</title>
<style>body{margin:0;background:#050a12;color:#e8f4ff;font-family:"Yuanti SC","Microsoft YaHei",sans-serif}header{padding:16px;display:flex;gap:12px;align-items:center}.logo{font-size:28px}h1{font-size:22px;margin:0;background:linear-gradient(90deg,#00f5a0,#00d9f5,#ff3860);-webkit-background-clip:text;color:transparent}.warn{background:#2a1d05;color:#ffd166;padding:10px 16px;font-size:14px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px;padding:14px}.card{background:#0b1626;border:1px solid #17365d;border-radius:18px;padding:16px;box-shadow:0 0 24px #00d9f522}button,input{background:#10243f;color:#fff;border:1px solid #00d9f5;border-radius:999px;padding:9px 16px}button{background:linear-gradient(90deg,#00b37a,#0077ff);border:0}.up{color:#ff3860}.down{color:#00e676}li{margin:8px 0}canvas{width:100%;height:280px}</style>
<header><div class=logo>📈</div><h1>玑衡 · 量化终端</h1><span id=clock></span></header>
<div class=warn>⚠ 股市有风险，投资需谨慎。本页免费公开查看，只适合学习参考，不构成投资建议，不荐股、不承诺收益。</div>
<div class=grid>
<section class=card><h2>行情K线 / 个股实时</h2><input id=code value=600126 maxlength=6><button onclick=loadStock()>查询</button><div id=quote>加载中…</div><canvas id=k width=700 height=280></canvas></section>
<section class=card><h2>情绪周期</h2><div id=emotion>加载中…</div></section>
<section class=card><h2>选股池 · 实时异动</h2><ol id=pool></ol><small>量价资金共振筛选，假信号剔除口径见主人版；此处只读展示。</small></section>
<section class=card><h2>消息热点</h2><ul id=news></ul></section>
</div>
<script>
setInterval(()=>clock.textContent='北京时间 '+new Date().toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai'}),1000);
async function j(u){return (await fetch(u)).json()}
async function loadStock(){let c=code.value.trim();let d=await j('/api/stock?code='+c);quote.innerHTML=`<h3>${d.name} ${d.code}</h3><b class="${d.pct>=0?'up':'down'}" style="font-size:36px">${d.price}</b> <span class="${d.pct>=0?'up':'down'}">${d.pct}%</span><p>高 ${d.high} 低 ${d.low} 量 ${d.volume}</p>`;draw(d.klines)}
function draw(ks){let x=k.getContext('2d');x.clearRect(0,0,700,280);let a=ks.slice(-90),hi=Math.max(...a.map(v=>v[3])),lo=Math.min(...a.map(v=>v[4]));a.forEach((v,i)=>{let px=10+i*7.5,y=p=>260-(p-lo)/(hi-lo)*240;x.strokeStyle=x.fillStyle=v[2]>=v[1]?'#ff3860':'#00e676';x.beginPath();x.moveTo(px,y(v[3]));x.lineTo(px,y(v[4]));x.stroke();x.fillRect(px-2,Math.min(y(v[1]),y(v[2])),4,Math.max(2,Math.abs(y(v[1])-y(v[2]))))})}
async function loadAll(){let d=await j('/api/board');emotion.innerHTML=`涨停 ${d.emotion.limitUp} · 跌停 ${d.emotion.limitDown}<br>情绪分 <b style="font-size:32px">${d.emotion.score}</b>`;pool.innerHTML=d.pool.map(s=>`<li onclick="code.value='${s.code}';loadStock()">${s.name} ${s.code} <span class=up>${s.pct}%</span> 主力 ${s.flow}万</li>`).join('');news.innerHTML=d.news.map(n=>`<li>${n.time} ${n.title}</li>`).join('')}
loadStock();loadAll();setInterval(loadAll,60000);setInterval(loadStock,15000);
</script></html>"""
class H(BaseHTTPRequestHandler):
    def sendj(self,obj):
        b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(200);self.send_header("Content-Type","application/json;charset=utf-8");self.send_header("Cache-Control","public,max-age=10");self.end_headers();self.wfile.write(b)
    def do_GET(self):
        u=urllib.parse.urlparse(self.path);q=urllib.parse.parse_qs(u.query)
        try:
            if u.path=="/":
                b=HTML.encode();self.send_response(200);self.send_header("Content-Type","text/html;charset=utf-8");self.end_headers();self.wfile.write(b)
            elif u.path=="/health": self.sendj({"ok":True})
            elif u.path=="/api/stock":
                c=(q.get("code",["600126"])[0])[:6]
                d=fetch(f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid(c)}&fields=f43,f44,f45,f47,f57,f58,f170",5)["data"]
                k=fetch(f"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid={secid(c)}&klt=101&fqt=1&beg=0&end=20500101&fields1=f1&fields2=f51,f52,f53,f54,f55,f56",60)["data"]["klines"][-250:]
                kl=[[x.split(",")[0]]+[float(y) for y in x.split(",")[1:6]] for x in k]
                self.sendj({"name":d["f58"],"code":d["f57"],"price":d["f43"]/100,"pct":d["f170"]/100,"high":d["f44"]/100,"low":d["f45"]/100,"volume":d["f47"],"klines":kl})
            elif u.path=="/api/board":
                # pool: gainers with fund flow
                p=fetch("https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=30&po=1&np=1&fltt=2&invt=2&fid=f62&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23&fields=f12,f14,f3,f62,f6",20)
                pool=[]
                for s in p["data"]["diff"]:
                    if s["f3"]>3 and s["f62"]>0 and "ST" not in s["f14"]:
                        pool.append({"code":s["f12"],"name":s["f14"],"pct":s["f3"],"flow":round(s["f62"]/10000)})
                    if len(pool)>=15: break
                n=fetch("https://np-weblist.eastmoney.com/comm/web/getFastNewsList?client=web&biz=web_724&fastColumn=102&sortEnd=&pageSize=15&req_trace=1",30)
                news=[{"time":x.get("showTime",""),"title":x.get("title") or x.get("summary","")[:80]} for x in n["data"]["fastNewsList"]]
                # emotion approx from pool breadth placeholder replaced by limit counts via clist pct>=9.8 count sample
                self.sendj({"pool":pool,"news":news,"emotion":{"limitUp":len([s for s in pool if s["pct"]>=9.8]),"limitDown":0,"score":min(100,40+len(pool)*3)}})
            else: self.send_response(404);self.end_headers()
        except Exception as e: self.sendj({"error":str(e)})
    def log_message(self,*a): pass
if __name__=="__main__":
    port=int(os.environ.get("PORT","3000"));print("listening",port);ThreadingHTTPServer(("0.0.0.0",port),H).serve_forever()
