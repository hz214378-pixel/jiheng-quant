#!/usr/bin/env python3
# JIHENG Quant public read-only terminal. No personal data, no write APIs.
import os, json, urllib.request, urllib.parse, time, re, threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor

CACHE = {}
_CACHE_LOCK = threading.Lock()
BOOT_TS = time.time()
READY = {"ready": False, "warmed_at": None}
UPSTREAM_TIMEOUT = 3
def raw(url, ttl=5, enc="utf-8", ref="https://finance.sina.com.cn/"):
    now = time.time()
    with _CACHE_LOCK:
        hit = CACHE.get(url)
    if hit and now - hit[0] < ttl:
        return hit[1]
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": ref})
    try:
        data = urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT).read().decode(enc, "ignore")
    except Exception:
        if hit:
            return hit[1]  # stale-on-error: never hang the page on one upstream
        raise
    with _CACHE_LOCK:
        CACHE[url] = (now, data)
    return data

def jget(url, ttl=5, ref="https://finance.sina.com.cn/"):
    return json.loads(raw(url, ttl, "utf-8", ref))

def sym(c):
    return ("sh" if c.startswith(("6", "9", "5")) else "sz") + c

def bj(ts=None):
    return time.strftime("%H:%M:%S", time.gmtime((ts or time.time()) + 28800))
def bjdate(ts=None):
    return time.strftime("%Y-%m-%d", time.gmtime((ts or time.time()) + 28800))
def bjfull(ts=None):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime((ts or time.time()) + 28800))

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

def klines_sina(c, n=250):
    d = jget(f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={sym(c)}&scale=240&ma=no&datalen={n}", 60)
    return [[x["day"], float(x["open"]), float(x["close"]), float(x["high"]), float(x["low"]), float(x["volume"])] for x in d]

def append_today(kl, quote):
    # sina daily klines exclude today's intraday candle; append live one
    if kl and quote and quote.get("date") and kl[-1][0] < quote["date"] and quote.get("price"):
        kl = kl + [[quote["date"], quote["open"] or quote["price"], quote["price"],
                    quote["high"] or quote["price"], quote["low"] or quote["price"], quote["volume"] or 0]]
    elif kl and quote and quote.get("date") and kl[-1][0] == quote["date"] and quote.get("price"):
        kl[-1][2] = quote["price"]
    return kl

def yahoo_chart(symbol, rng="1y", interval="1d"):
    d = jget(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range={rng}&interval={interval}", 10, "https://finance.yahoo.com/")
    r = d["chart"]["result"][0]; q = r["indicators"]["quote"][0]; meta = r.get("meta", {})
    rows = []
    for i, t in enumerate(r.get("timestamp", [])):
        if q["close"][i] is None:
            continue
        rows.append([time.strftime("%Y-%m-%d", time.gmtime(t + 28800)), q["open"][i], q["close"][i], q["high"][i], q["low"][i], q["volume"][i] or 0])
    price = meta.get("regularMarketPrice") or (rows[-1][2] if rows else 0)
    prev = meta.get("chartPreviousClose") or meta.get("previousClose") or (rows[-2][2] if len(rows) > 1 else price)
    return {"data_time": bjfull(meta.get("regularMarketTime")) if meta.get("regularMarketTime") else bjfull(), "price": price, "pct": round((price - prev) / prev * 100, 2) if prev else 0, "klines": rows}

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
    return jget(f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page=1&num={num}&sort={sort}&asc={asc}&node=hs_a&symbol=&_s_r_a=page", 3)

def rank_node(node, num=100):
    return jget(f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page=1&num={num}&sort=changepercent&asc=0&node={node}&symbol=&_s_r_a=page", 3)
def _pool_and_limit_compute():
    # 选股池铁律：创业板300/301 + 主板强势股(600/601/603/605/000/001/002/003)，不要科创688/北交所，不要权重老登大盘蓝筹（市值>800亿剔除）
    def _item(s):
        return {"code": s["code"], "name": s["name"], "pct": round(float(s.get("changepercent") or 0), 2),
                "price": float(s["trade"] or 0), "amount": float(s.get("amount") or 0),
                "ticktime": s.get("ticktime",""), "data_date": bjdate(), "turnover": float(s.get("turnoverratio") or 0),
                "per": float(s.get("per") or 0), "pb": float(s.get("pb") or 0),
                "mktcap": float(s.get("mktcap") or 0), "volume": float(s.get("volume") or 0)}
    def _fetch(node):
        for _try in range(2):
            try:
                rows = rank_node(node, 150)
                if rows: return rows
            except Exception:
                pass
        return []
    with ThreadPoolExecutor(max_workers=4) as _ex:
        _f = {n: _ex.submit(_fetch, n) for n in ("cyb", "sh_a", "sz_a", "hs_a")}
        _rows = {n: _f[n].result() for n in _f}
    MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
    def _cands(rows, kind):
        out, seen = [], set()
        for s in rows:
            code = str(s.get("code", ""))
            if code in seen: continue
            if kind == "创业板":
                if not code.startswith(("300", "301")): continue
            else:
                if not code.startswith(MAIN): continue  # 科创688/北交所/创业板不进主板类
            if "ST" in s["name"] or s["name"][:1] in ("N", "C"): continue
            if float(s.get("mktcap") or 0) > 8000000: continue  # >800亿权重老登剔除
            seen.add(code)
            it = _item(s); it["board"] = kind; out.append(it)
        return out
    limit = [_item(x) for x in _rows["hs_a"] if 9.8 <= float(x.get("changepercent") or 0) <= 30 and "ST" not in x["name"]]
    cyb_c = _cands(_rows["cyb"], "创业板")
    main_c = _cands(_rows["sh_a"] + _rows["sz_a"], "主板")
    def _pick(cands, n):
        strong = [x for x in cands if x["pct"] > 3 and x["amount"] > 2e8]
        if len(strong) < n:
            seen = {x["code"] for x in strong}
            strong += [x for x in cands if x["code"] not in seen and x["pct"] > 1.5 and x["amount"] > 1e8]
        return strong[:n]
    pool = _pick(cyb_c, 10) + _pick(main_c, 10)  # 两类各10，保证都有
    if len(pool) < 20:
        seen = {x["code"] for x in pool}
        rest = [x for x in _pick(cyb_c, 20) + _pick(main_c, 20) if x["code"] not in seen]
        pool += rest[:20 - len(pool)]
    return pool, limit[:30]

def _themes_compute():
    txt = raw("https://money.finance.sina.com.cn/q/view/newFLJK.php?param=industry", 60, "gbk")
    rows = []
    for v in re.findall(r':"([^"]+)"', txt):
        p = v.split(",")
        if len(p) >= 13:
            rows.append({"name": p[1], "count": int(float(p[2] or 0)), "pct": round(float(p[5] or 0), 2),
                         "amount": float(p[7] or 0), "leader_code": p[8][-6:],
                         "leader_pct": round(float(p[9] or 0), 2), "leader_price": float(p[10] or 0),
                         "leader": p[12]})
    rows.sort(key=lambda x: x["pct"], reverse=True)
    rows = rows[:14]
    try:
        q = sina_quote([sym(r["leader_code"]) for r in rows])
        for r in rows:
            live = q.get(sym(r["leader_code"]))
            if live:
                r["leader_pct"] = live["pct"]; r["leader_price"] = live["price"]
                r["data_date"] = live["date"]; r["data_time"] = live["time"]
    except Exception:
        pass
    for r in rows:
        r.setdefault("data_date", bjdate()); r.setdefault("data_time", bj())
    return rows

def index_spark(symbol):
    d = jget(f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={symbol}&scale=5&ma=no&datalen=60", 15)
    return [float(x["close"]) for x in d]

FOREIGN_MARKERS = ["美联储","鲍威尔","特朗普","美股","纳斯达克","道琼斯","标普","纽约股市","纽约尾盘","华尔街","纳指","道指","美债","美国CPI","美国非农","非农数据","彭博","路透","CNBC","Bloomberg","Reuters","美国股市","美元指数","比特币","以太坊","欧洲央行","日本央行","英国央行","韩国股市","日经","恒生指数","港股","以色列","伊朗","乌克兰","俄罗斯","中东","美国总统","美国财政部","美国商务部","白宫","欧盟","英国首相","日本首相","美国","韩国","日本","德国","澳大利亚","英国","欧洲","印度","越南","泰国","新加坡","加拿大","法国","意大利","西班牙","巴西","墨西哥","土耳其","沙特","阿联酋","卡塔尔","菲律宾","马来西亚","印尼","巴基斯坦","朝鲜","波兰","荷兰","瑞士","瑞典","挪威","丹麦","芬兰","爱尔兰","奥地利","新西兰","南非","埃及","阿根廷","智利","秘鲁","哥伦比亚","委内瑞拉","古巴","冰岛","希腊","葡萄牙","比利时","捷克","匈牙利","罗马尼亚","保加利亚","克罗地亚","塞尔维亚","立陶宛","拉脱维亚","爱沙尼亚","哈萨克","蒙古","缅甸","柬埔寨","老挝","孟加拉","斯里兰卡","尼泊尔","尼日利亚","肯尼亚","巴拿马","卢森堡","美能源","美商务","美财政","美证监","美司法","美军","PJM","外籍航天员","国际空间站","NASA","SpaceX"]
def _clean_text(t):
    import re as _re, html as _html
    t = _re.sub(r"<[^>]+>", " ", t or "")
    t = _html.unescape(t)
    t = _re.sub(r"\s+", " ", t).strip()
    for junk in ["职业","作者：","编辑：","来源：","责任编辑"]:
        t = t.replace(junk, "")
    return t.strip(" ：:·-")
# 新闻分级：★★★重磅 / ★★重要 / ★一般，按重要性排序（同级新到旧）
_HEAVY = ["国务院","中央政治局","中央经济工作会议","中国人民银行","央行","证监会","银保监","金融监管总局","财政部","发改委","降息","加息","降准","LPR","逆回购","MLF","重要讲话","重大政策","重磅","停牌","重大重组","借壳","退市风险","立案调查","证监会调查","业绩暴增","业绩暴跌","净利润大增","净利润大降","扭亏","预亏","爆雷","违约","破产","制裁","关税战","贸易战",
"Federal Reserve","Fed ","rate cut","rate hike","interest rate","inflation","CPI","PCE","jobs report","unemployment","tariff","sanction","recession","OPEC","war ","missile","nuclear"]
_IMPORTANT = ["回购","分红","中标","订单","增持","减持","业绩","净利润","营收","半导体","人工智能","机器人","低空经济","创新药","房地产","消费","出口","进口","PMI","GDP","社融","信贷","ETF","北向资金","主力资金","成交额","IPO","上市","监管","处罚","收购","并购","股权转让","重大合同","投产","产能","涨价","降价","涨停","跌停","新高","新低","突破","获批","临床","芯片","算力","新能源","光伏","锂电","汽车销量","交付量",
"earnings","Nvidia","Apple","Tesla","Microsoft","Amazon","Alphabet","Meta","S&P","Nasdaq","Dow Jones","Treasury yield","oil price","gold price","China","Trump","Powell","ECB","Bank of Japan","stock market","shares surge","shares fall","beat estimates","misses estimates"]
_SRC_W = {"财联社":14,"第一财经":12,"证券时报":12,"上海证券报":12,"财新":12,"东方财富":8,"新浪财经":6,"allnet.hot":5,"彭博":14,"路透":14,"华尔街日报":13,"CNBC":10,"金融时报":11,"MarketWatch":9}
def _grade_news(out):
    import re as _re, datetime as _dt
    now = _dt.datetime.now()
    for n in out:
        text = (n.get("title","") + " " + n.get("content",""))
        score = _SRC_W.get(n.get("source",""), 4)
        score += min(50, 50 * sum(1 for k in _HEAVY if k.lower() in text.lower()))
        score += min(33, 11 * sum(1 for k in _IMPORTANT if k.lower() in text.lower()))
        for m in _re.findall(r"(\d+(?:\.\d+)?)\s*亿", text):
            v = float(m)
            score += 18 if v >= 1000 else 12 if v >= 100 else 6 if v >= 10 else 0
            break
        try:
            t = _dt.datetime.strptime(str(now.year) + "-" + n.get("time","")[:11], "%Y-%m-%d %H:%M")
            hrs = (now - t).total_seconds() / 3600
            score += 10 if hrs < 2 else 6 if hrs < 6 else 3 if hrs < 24 else 0
        except Exception:
            pass
        n["score"] = score
        if score >= 60:
            n["level"], n["grade"] = 3, "★★★ 重磅"
        elif score >= 30:
            n["level"], n["grade"] = 2, "★★ 重要"
        else:
            n["level"], n["grade"] = 1, "★ 一般"
    out.sort(key=lambda x: (-x.get("level",1), -x.get("score",0),))
    # 同级同分段内保持时间新到旧：先按时间排再稳定按等级/分数排
    return out
def _has_body(x):
    # 空壳过滤：无正文摘要且来源付费墙/抓不到的标题党不上列表
    c=(x.get("content") or "").strip(); t=(x.get("title") or "").strip()
    if len(c)>=40 and c!=t: return True
    if x.get("source") in ("彭博","金融时报","华尔街日报"): return False
    return bool(x.get("url")) and len(c)>=15
def _grade_sort(out):
    out=[x for x in out if _has_body(x)]
    # 星级只做标注；列表严格按时间降序，最新在最上。日期-only(allnet)排在当天有时刻条目之后
    _grade_news(out)
    def _k(x):
        t=str(x.get("time",""))
        return t if len(t)>5 else (t+" 00:00" if t else "00-00 00:00")
    out.sort(key=_k, reverse=True)
    return out
_TR_CACHE={}
_TR_FAIL={}
def _translate_zh(texts):
    """国外标题/摘要译中文：批量一次请求+缓存，失败保留原文不编造。"""
    import time as _tm
    todo=[t for t in texts if t and t not in _TR_CACHE and _tm.time()-_TR_FAIL.get(t,0)>900 and any("a"<=c.lower()<="z" for c in t)]
    if todo:
        import urllib.parse as _up, json as _json
        joined="\n".join(todo)
        try:
            u="https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-CN&dt=t&q="+_up.quote(joined)
            data=_json.loads(raw(u,4,"utf-8","https://translate.google.com/"))
            zh="".join(seg[0] for seg in data[0] if seg and seg[0])
            parts=zh.split("\n")
            if len(parts)==len(todo):
                for a,b in zip(todo,parts):
                    if b.strip(): _TR_CACHE[a]=b.strip()
        except Exception:
            pass
        _fails=0
        for t in todo[:8]:
            if t in _TR_CACHE: continue
            if _fails>=2: break
            try:
                u="https://api.mymemory.translated.net/get?q="+_up.quote(t[:450])+"&langpair=en|zh-CN"
                data=_json.loads(raw(u,3,"utf-8","https://mymemory.translated.net/"))
                zh=(data.get("responseData") or {}).get("translatedText","")
                if zh and "QUERY LENGTH" not in zh and "INVALID" not in zh: _TR_CACHE[t]=zh.strip()
                else: _fails+=1
            except Exception:
                _fails+=1
    for t in todo:
        if t not in _TR_CACHE: _TR_FAIL[t]=_tm.time()
    return [_TR_CACHE.get(t,t) for t in texts]
# allnet.hot：只挑财经/科技/政策进国内栏，娱乐游戏购物明星全过滤
_HOT_KEEP = ["股","财经","金融","银行","央行","证监会","政策","国务院","财政","税收","关税","贸易","经济","GDP","CPI","PMI","利率","汇率","人民币","基金","债券","期货","黄金","原油","新能源","半导体","芯片","人工智能","大模型","机器人","央企","个税","退市","股价","现金流","监管","A股","上市公司","汽车","电动车","华为","小米","比亚迪","宁德","算力","网络安全","医药","医保","房地产","楼市","就业","消费","出口","进口","制造业","工业","能源","电力","光伏","锂电","储能","低空","无人机","量子","5G","6G"]
_HOT_DROP = ["景区","销量","资料片","卡牌","冬促","直降","配置曝光","巴基斯坦","美元","新作","美国","高盛","Anthropic","OpenAI","华尔街","娱乐","游戏","购物","明星","综艺","电影","电视剧","偶像","粉丝","演唱会","直播带货","秒杀","优惠券","抽奖","美食","旅游","景点","网红","八卦","恋情","离婚","结婚","怀孕","选秀","电竞","手游","皮肤","主播","短剧","小说","漫画","动漫","体育","足球","篮球","比赛","冠军","球员","球队","时尚","美妆","穿搭","减肥","养生","星座","运势","宠物","搞笑","段子"]
def _allnet_hot():
    """allnet.hot 只收财经源卡片（同花顺/格隆汇/虎嗅/36氪/观察者等），娱乐购物论坛全过滤，来源标 allnet.hot·源名。"""
    _domains={"news.10jqka.com.cn":"同花顺","www.gelonghui.com":"格隆汇","www.huxiu.com":"虎嗅","36kr.com":"36氪","www.guancha.cn":"观察者网","www.iheima.com":"i黑马","finance.eastmoney.com":"东方财富","www.stcn.com":"证券时报","www.cs.com.cn":"中证网","www.yicai.com":"第一财经","www.caixin.com":"财新","wallstreetcn.com":"华尔街见闻"}
    # 华尔街见闻不进国内（用户要求国内无华尔街字样）
    _domains.pop("wallstreetcn.com")
    out=[];seen=set()
    try:
        html=raw("https://allnet.hot/",600,"utf-8","https://allnet.hot/")
        import re as _re
        cands=[]
        for m in _re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',html,_re.S):
            url=m.group(1).strip()
            title=_re.sub(r"^\d{1,3}[\s.、:：-]+","",_clean_text(m.group(2))).strip()
            host=urllib.parse.urlparse(url).hostname or ""
            src=_domains.get(host)
            if not src or not (8<=len(title)<=90) or title in seen:
                continue
            if any(k in title for k in _HOT_DROP): continue
            if any(k in title for k in FOREIGN_MARKERS): continue
            if host not in ("news.10jqka.com.cn","www.gelonghui.com") and not any(k in title for k in _HOT_KEEP): continue
            seen.add(title);cands.append((src,url,title))
        # 来源轮转取样，避免单一源占满
        by={}
        for src,url,title in cands: by.setdefault(src,[]).append((url,title))
        order=["同花顺","格隆汇","虎嗅","36氪","观察者网","第一财经","财新","证券时报","中证网","东方财富","i黑马"]
        while len(out)<10:
            progressed=False
            for src in order:
                if by.get(src) and len(out)<10:
                    url,title=by[src].pop(0);progressed=True
                    out.append({"source":"allnet.hot·"+src,"time":bjfull()[5:10],"title":title,
                                "content":title,"url":url})
            if not progressed: break
    except Exception:
        pass
    return out
def _domestic_news_compute():
    out = []
    rows = []
    for _pg in (1,2):
        try:
            d = jget(f"https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=50&page={_pg}", 15)
            rows += d["result"]["data"]
        except Exception:
            pass
    for x in rows:
        title = _clean_text(x.get("title", ""))
        content = _clean_text(x.get("intro") or x.get("summary") or x.get("content") or "")
        if not title or any(m in title for m in FOREIGN_MARKERS) or any(k in title for k in ("访韩","赴韩","访日","赴日","访美","赴美","访欧","赴欧")) or "-W" in title or "-B " in title or title.endswith("-B") or "/hkstock/" in str(x.get("url","")) or "/usstock/" in str(x.get("url","")):
            continue
        out.append({"source": "新浪财经", "time": time.strftime("%m-%d %H:%M", time.gmtime(int(x.get("ctime", 0)) + 28800)),
                    "title": title, "content": content or title, "url": x.get("url", "")})
        if len(out) >= 26:
            break
    seen = {x["title"] for x in out}
    hot = [x for x in _allnet_hot() if x["title"] not in seen][:10]
    return _grade_sort(_ensure_bodies(out + hot))[:30]

def _sina_foreign():
    """新浪滚动里含华尔街/美股/美联储等的条目归国外栏，不进国内栏。"""
    out = []
    try:
        d = jget("https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=50&page=1", 15)
        for x in d["result"]["data"]:
            title = _clean_text(x.get("title", ""))
            content = _clean_text(x.get("intro") or x.get("summary") or x.get("content") or "")
            if title and any(m in title for m in FOREIGN_MARKERS):
                out.append({"source": "新浪财经", "time": time.strftime("%m-%d %H:%M", time.gmtime(int(x.get("ctime", 0)) + 28800)),
                            "title": title, "content": content or title, "url": x.get("url", "")})
            if len(out) >= 10:
                break
    except Exception:
        pass
    return out
def _wscn_foreign():
    """华尔街见闻美股/外汇频道中文快讯作国外栏主力，剔A股频道串台。"""
    out=[]; seen=set()
    _ent=["OpenAI","英伟达","苹果","微软","特斯拉","亚马逊","谷歌","Meta","台积电","三星","SK海力士","本田","日产","丰田","ASML","阿斯麦","博通","AMD","英特尔","奈飞","迪士尼","波音","空客","辉瑞","礼来","诺和诺德","壳牌","埃克森","雪佛龙","摩根","高盛","花旗","汇丰","瑞银","德银","巴克莱","软银","任天堂","索尼","现代汽车","大众","宝马","奔驰","LVMH","雀巢","联合利华","可口可乐","百事","麦当劳","星巴克","沃尔玛","好市多","甲骨文","Salesforce","Adobe","Palantir","美光","高通","ARM","比特币","以太坊","美元","欧元","日元","英镑","韩元","卢布","卢比","原油","布伦特","WTI","现货黄金","现货白银","伦敦金","伦敦银","美债","欧债","日债","纳指","道指","标普","美股","欧股","日股","韩股","恒生","港股","海外","国际","全球市场","外资"]
    for ch in ("global-channel","us-stock-channel","forex-channel"):
        try:
            d=jget(f"https://api-one-wscn.awtmt.com/apiv1/content/lives?channel={ch}&client=pc&limit=30",8)
            items=d["data"]["items"]
        except Exception:
            continue
        for it in items:
            chans=it.get("channels") or []
            if "a-stock-channel" in chans or "xgb-channel" in chans:
                continue
            text=_clean_text(it.get("content_text") or it.get("content") or "")
            title=_clean_text(it.get("title") or "")
            if not title:
                title=text.split("。")[0][:90]
            if not title or title in seen or len(title)<8:
                continue
            if not (any(m in title for m in FOREIGN_MARKERS) or any(m in title for m in _ent)):
                continue
            seen.add(title)
            out.append({"source":"华尔街见闻","time":time.strftime("%m-%d %H:%M",time.gmtime(int(it.get("display_time",0))+28800)),
                        "title":title,"content":text or title,"url":it.get("uri","")})
    return out
RSS = [("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
       ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
       ("金融时报", "https://www.ft.com/rss/home")]
def _foreign_news_compute():
    out = []
    for name, url in RSS:
        try:
            root = ET.fromstring(raw(url, 30, "utf-8", "https://www.google.com/"))
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                _fin=("stock","market","fed","inflation","rate","tariff","trade","china","chip","oil","gold","bank","earnings","economy","gdp","jobs","treasury","bond","dollar","nasdaq","s&p","dow","nvidia","apple","tesla","microsoft","amazon","alphabet","meta","semiconductor","energy","opec","ecb","boj","yield","investor","shares","futures","crypto","bitcoin")
                if title and any(k in title.lower() for k in _fin):
                    _pd = (it.findtext("pubDate") or "")
                    try:
                        import email.utils as _eu
                        _ts = _eu.parsedate_to_datetime(_pd).timestamp()
                        _pd = bjfull(_ts)[5:16]
                    except Exception:
                        _pd = _pd[:25]
                    desc = _clean_text(it.findtext("description") or it.findtext("summary") or "")
                    out.append({"source": name, "time": _pd,
                                "title": _clean_text(title), "content": desc or _clean_text(title), "url": (it.findtext("link") or "").strip()})
                if len([x for x in out if x["source"] == name]) >= 10:
                    break
        except Exception:
            continue
    seen = {x["title"] for x in out}
    out += [x for x in _sina_foreign() if x["title"] not in seen]
    out = out[:24]
    _zh = _translate_zh([x["title"] for x in out] + [x["content"] for x in out])
    for i,x in enumerate(out):
        x["title"]=_zh[i]; x["content"]=_zh[len(out)+i]
    import re as _re2
    out=[x for x in out if _re2.search(r"[\u4e00-\u9fff]",x["title"])]
    seen={x["title"] for x in out}
    out += [x for x in _wscn_foreign() if x["title"] not in seen]
    return _grade_sort(_ensure_bodies(out))[:30]

_ARTICLE_CACHE={}
def fetch_article(url):
    """点新闻爬原文正文段落。抓不到/付费墙返回 summary_only，由前端用快讯全文或公开摘要并标明，不编造。"""
    import html as _html, socket, ipaddress
    url=(url or "").strip()
    u=urllib.parse.urlparse(url)
    if u.scheme not in ("http","https") or not u.hostname:
        return {"ok":False,"kind":"summary","body":"","note":"无原文链接"}
    host=u.hostname.lower()
    if host in ("localhost",) or host.endswith(".local"):
        return {"ok":False,"kind":"summary","body":"","note":"链接不可用"}
    try:
        for info in socket.getaddrinfo(host,None):
            ip=ipaddress.ip_address(info[4][0])
            # 198.18/15 是代理/基准段（部分环境 DNS 解析到此段），非局域网，放行
            if ip in ipaddress.ip_network("198.18.0.0/15"):
                continue
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return {"ok":False,"kind":"summary","body":"","note":"链接不可用"}
    except Exception:
        return {"ok":False,"kind":"summary","body":"","note":"原文站点无法解析"}
    if "wallstreetcn.com" in host:
        # 快讯页是信息流，通用抓取会串入其他条目；用接口里的快讯全文
        return {"ok":False,"kind":"flash","body":"","note":"快讯全文"}
    hit=_ARTICLE_CACHE.get(url)
    if hit and time.time()-hit[0]<3600:
        return hit[1]
    try:
        req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15","Accept-Language":"zh-CN,zh;q=0.9,en;q=0.8"})
        with urllib.request.urlopen(req,timeout=5) as r:
            rawb=r.read(2000000)
            ctype=r.headers.get_content_charset() or ""
        text=None
        for enc in [ctype,"utf-8","gb18030"]:
            if not enc: continue
            try:
                text=rawb.decode(enc);break
            except Exception:
                continue
        if text is None:
            text=rawb.decode("utf-8","ignore")
    except Exception as e:
        return {"ok":False,"kind":"summary","body":"","note":"原文抓取失败（"+type(e).__name__+"），以下为公开摘要"}
    paras=[]
    # JSON-LD articleBody 优先
    for m in re.finditer(r'"articleBody"\s*:\s*"((?:[^"\\]|\\.)*)"',text):
        try:
            body=json.loads('"'+m.group(1)+'"')
            paras=[_clean_text(x) for x in re.split(r"\n+",body) if len(_clean_text(x))>=25]
            if paras: break
        except Exception:
            pass
    if not paras:
        h=re.sub(r"(?is)<(script|style|nav|footer|header|aside|form|iframe|noscript)[^>]*>.*?</\1>"," ",text)
        # 优先 article/main 区块
        blocks=re.findall(r"(?is)<article[^>]*>(.*?)</article>",h) or re.findall(r"(?is)<main[^>]*>(.*?)</main>",h)
        scope=" ".join(blocks) if blocks else h
        seen=set()
        _junk=("版权所有","免责声明","关注我们","扫码","相关阅读","责任编辑","广告","Copyright","All rights reserved","cookie","订阅","登录后","付费","会员专享","点击查看","来源：","原标题","编辑：","记者：","本文来自","未经授权","转载请","风险提示：本","投资需谨慎","据此操作","不构成投资建议")
        for m in re.finditer(r"(?is)<p[^>]*>(.*?)</p>",scope):
            t=_clean_text(re.sub(r"(?is)<br\s*/?>"," ",m.group(1)))
            if len(t)<25 or t in seen: continue
            if any(j in t for j in _junk) and len(t)<160: continue
            if any(k.lower() in t.lower() for k in _INVALID_BODY): continue
            if t.count("http")>1: continue
            seen.add(t);paras.append(t)
            if len(paras)>=40 or sum(len(x) for x in paras)>12000: break
    # 正文不在 <p> 的站（财联社/东财详情页正文在 div 或内嵌 JSON）兜底扫长文本
    if sum(len(x) for x in paras)<300:
        h2=re.sub(r"(?is)<(script|style|nav|footer|header|aside|form|iframe|noscript)[^>]*>.*?</\1>"," ",text)
        seen2=set(paras)
        for m in re.finditer(r"(?is)<(?:div|section)[^>]*>([^<]{60,1200})</(?:div|section)>",h2):
            t=_clean_text(m.group(1))
            if len(t)>=60 and t not in seen2 and not any(j in t for j in ("版权所有","免责声明","扫码","相关阅读","责任编辑","机器人","robot","captcha","JavaScript")):
                seen2.add(t);paras.append(t)
            if sum(len(x) for x in paras)>6000 or len(paras)>=30: break
        if sum(len(x) for x in paras)<300:
            for m in re.finditer(r'"(?:content|articleBody|body)"\s*:\s*"((?:[^"\\]|\\.){80,4000})"',text):
                try: t=_clean_text(json.loads('"'+m.group(1)+'"'))
                except Exception: continue
                if len(t)>=80 and t not in seen2 and "<" not in t[:20]:
                    paras.append(t);break
    paras=[x for x in paras if not any(j in x for j in ("不是机器人","not a robot","enable JavaScript","JavaScript","cookie","Cookie","服务条款"))]
    total=sum(len(x) for x in paras)
    if total<120:
        # meta description 公开摘要
        m=re.search(r'(?is)<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]+content=["\']([^"\']+)',text)
        desc=_clean_text(_html.unescape(m.group(1))) if m else ""
        if not _valid_body(desc): desc=""
        out={"ok":bool(desc),"kind":"summary","body":desc,"note":"原文正文不可得（可能付费墙/动态页），以下为公开摘要","url":url}
        _ARTICLE_CACHE[url]=(time.time(),out);return out
    # 国外英文正文译中文要点
    sample=" ".join(paras[:3])
    zh_chars=len(re.findall(r"[\u4e00-\u9fff]",sample)); en_words=len(re.findall(r"[A-Za-z]{3,}",sample))
    note="原文正文"
    if en_words>30 and zh_chars<20:
        zh=_translate_zh(paras[:12])
        if any(a!=b for a,b in zip(paras[:12],zh)):
            paras=zh;note="中文要点（译自原文正文）"
        else:
            note="原文正文（翻译暂不可用）"
    _body="\n\n".join(paras)
    for _junk_phrase in ("下载客户端","登录 加载中...","加载中...","查看股票机会","深度切片 分享"):
        _body=_body.replace(_junk_phrase," ")
    out={"ok":True,"kind":"full","body":_body.strip(),"paragraphs":len(paras),"note":note,"url":url}
    _ARTICLE_CACHE[url]=(time.time(),out);return out


_INVALID_BODY=("请确保您的浏览器","JavaScript 和 cookie","javascript and cookies","enable javascript","are you a robot","verify you are human","请完成验证","滑动验证","人机验证","access denied","403 forbidden","just a moment","checking your browser","cloudflare","登录后查看","登录后阅读","订阅后阅读","付费后阅读","开通会员后","please enable cookies","browser supports javascript","您的浏览器不支持","请开启javascript","请启用javascript")
def _valid_body(t):
    t=(t or "").strip()
    if len(t)<50: return False
    low=t.lower()
    hits=sum(1 for k in _INVALID_BODY if k.lower() in low)
    if hits and len(t)<600: return False
    if hits>=2: return False
    return True
def _ensure_bodies(out):
    """铁律预检：列表每条必须点开有来源+正文。预抓原文附body，空壳（正文<50字或只有标题）直接过滤不上列表。"""
    def one(n):
        title=(n.get("title") or "").strip(); content=(n.get("content") or "").strip()
        if not title or not (n.get("source") or "").strip():
            return None
        if len(content)>=200 and content!=title and _valid_body(content):
            n["body"]=content[:4000];n["body_note"]="快讯全文";return n
        d=fetch_article(n.get("url","")) if n.get("url") else {"kind":"summary","body":"","note":"无原文链接"}
        body=(d.get("body") or "").strip()
        if d.get("kind")=="full" and len(body)>=200 and _valid_body(body):
            n["body"]=body[:4000];n["body_note"]=d.get("note") or "原文正文";return n
        if len(content)>=50 and content!=title and _valid_body(content) and len(content)>=len(body):
            n["body"]=content[:4000];n["body_note"]="快讯全文" if d.get("kind")=="flash" else "公开摘要";return n
        if len(body)>=50 and body!=title and _valid_body(body):
            n["body"]=body[:4000];n["body_note"]=d.get("note") or "公开摘要";return n
        return None
    with ThreadPoolExecutor(max_workers=12) as ex:
        return [x for x in ex.map(one,out) if x]


def _calendar_compute():
    root = ET.fromstring(raw("https://nfs.faireconomy.media/ff_calendar_thisweek.xml", 300, "utf-8", "https://www.forexfactory.com/"))
    out = []
    for e in root.iter("event"):
        impact = (e.findtext("impact") or "").strip()
        country = (e.findtext("country") or "").strip()
        if impact not in ("High", "Medium") or country not in ("USD", "CNY", "EUR", "JPY", "GBP"):
            continue
        _date = (e.findtext("date") or "").strip(); _time = (e.findtext("time") or "").strip()
        _bj_date, _bj_time = "", ""
        try:
            import datetime as _dt2
            from zoneinfo import ZoneInfo as _ZI2
            _t = _time.lower().replace(" ", "")
            _fmt = "%m-%d-%Y %I:%M%p" if ("am" in _t or "pm" in _t) else "%m-%d-%Y %H:%M"
            _et = _dt2.datetime.strptime(_date + " " + _t, _fmt).replace(tzinfo=_ZI2("America/New_York"))
            _bj = _et.astimezone(_ZI2("Asia/Shanghai"))
            _bj_date, _bj_time = _bj.strftime("%Y-%m-%d"), _bj.strftime("%H:%M")
        except Exception:
            pass
        out.append({"title": (e.findtext("title") or "").strip(), "country": country,
                    "date": _date, "time": _time, "bj_date": _bj_date, "bj_time": _bj_time,
                    "impact": "高" if impact == "High" else "中",
                    "forecast": (e.findtext("forecast") or "").strip(),
                    "previous": (e.findtext("previous") or "").strip(),
                    "actual": (e.findtext("actual") or "").strip()})
    # drop events before yesterday (source dates are US Eastern); keep today onwards first
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo as _ZI
        _today = _dt.datetime.now(_ZI("America/New_York")).date()
    except Exception:
        _today = _dt.date.today()
    def _d(e):
        try: return _dt.datetime.strptime(e["date"], "%m-%d-%Y").date()
        except Exception: return _today
    import datetime as _dt3
    out = [e for e in out if _d(e) >= _today - _dt3.timedelta(days=7)]
    out.sort(key=_d)
    return out[:80]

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
            return {"name": name, "data_time": "", "price": None, "pct": 0, "unit": "", "spark": []}
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(one, items))


# 缓存先显+后台更新：有缓存立即返回，过期后台刷新，单路慢不拖整页
_SWR = {}
_BOARD = {"ts": 0, "data": None, "refreshing": False}
_SWR_LOCK = threading.Lock()
def _swr(key, fn, ttl=60):
    now = time.time()
    with _SWR_LOCK:
        hit = _SWR.get(key)
    if hit:
        if now - hit[0] > ttl and not hit[2]:
            with _SWR_LOCK:
                _SWR[key] = (hit[0], hit[1], True)
            def _bg():
                try:
                    val = fn()
                    with _SWR_LOCK:
                        _SWR[key] = (time.time(), val, False)
                except Exception:
                    with _SWR_LOCK:
                        cur = _SWR.get(key)
                        if cur: _SWR[key] = (cur[0], cur[1], False)
            threading.Thread(target=_bg, daemon=True).start()
        return hit[1]
    val = fn()
    with _SWR_LOCK:
        _SWR[key] = (time.time(), val, False)
    return val
# ---- 资金风向 / 风险雷达 (东方财富数据中心公开接口) ----
def _dc(report, columns, sort, sort_type=-1, size=10, filt=None, ttl=300):
    import urllib.parse as _up
    q = {"reportName": report, "columns": columns, "pageNumber": 1, "pageSize": size,
         "sortColumns": sort, "sortTypes": sort_type}
    if filt: q["filter"] = filt
    u = "https://datacenter-web.eastmoney.com/api/data/v1/get?" + _up.urlencode(q)
    d = jget(u, ttl, "https://data.eastmoney.com/")
    return ((d.get("result") or {}).get("data") or [])
def _money_flow_bundle_compute():
    out = {"source": "东方财富数据中心/互联互通公开接口", "updated": bjfull(), "lhb": [], "margin": None, "south": None, "north_note": "北向/南向净买额盘中披露已停止，以盘后公布为准，暂无可靠实时数据不展示估算"}
    try:
        rows = _dc("RPTA_RZRQ_LSHJ", "DIM_DATE,RZYE,RZMRE,RZCHE,RZJME,RQYE", "DIM_DATE", -1, 1)
        if rows:
            r = rows[0]
            out["margin"] = {"date": str(r.get("DIM_DATE",""))[:10],
                             "rzye": round((r.get("RZYE") or 0)/1e8, 1),
                             "rzmre": round((r.get("RZMRE") or 0)/1e8, 1),
                             "rzche": round((r.get("RZCHE") or 0)/1e8, 1),
                             "rzjme": round((r.get("RZJME") or 0)/1e8, 1) if r.get("RZJME") is not None else None}
    except Exception:
        pass
    try:
        rows = _dc("RPT_DAILYBILLBOARD_DETAILSNEW",
                   "TRADE_DATE,SECURITY_CODE,SECURITY_NAME_ABBR,CLOSE_PRICE,CHANGE_RATE,BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT,EXPLANATION",
                   "TRADE_DATE", -1, 80)
        if rows:
            latest = str(rows[0].get("TRADE_DATE",""))[:10]
            rows = [r for r in rows if str(r.get("TRADE_DATE",""))[:10] == latest]
            for r in rows:
                r["_net"] = ((r.get("BILLBOARD_BUY_AMT") or 0) - (r.get("BILLBOARD_SELL_AMT") or 0)) / 1e8
            _best = {}
            for r in rows:
                c = r.get("SECURITY_CODE")
                if c not in _best or abs(r["_net"]) > abs(_best[c]["_net"]): _best[c] = r
            rows = sorted(_best.values(), key=lambda x: x["_net"], reverse=True)
            pick = rows[:6] + [r for r in rows[-4:] if r not in rows[:6]]
            out["lhb_date"] = latest
            out["lhb"] = [{"code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
                           "pct": round(r.get("CHANGE_RATE") or 0, 2), "net": round(r["_net"], 2),
                           "reason": (r.get("EXPLANATION") or "")[:40]} for r in pick]
    except Exception:
        pass
    try:
        out["seats"] = lhb_seats({x["code"]: x["name"] for x in out.get("lhb", [])})
    except Exception:
        out["seats"] = {"date": "", "rows": []}
    return out
# 龙虎榜席位榜：公开席位明细聚合，别名仅市场归纳/传闻，非官方确认
_SEAT_ALIAS = [
    ("拉萨金融城南环路", "市场归纳“拉萨天团”散户席位（非官方确认）"),
    ("拉萨东环路", "市场归纳“拉萨天团”散户席位（非官方确认）"),
    ("拉萨团结路", "市场归纳“拉萨天团”散户席位（非官方确认）"),
    ("深股通专用", "北向资金通道席位（官方通道名）"),
    ("沪股通专用", "北向资金通道席位（官方通道名）"),
    ("机构专用", "机构席位（官方通道名）"),
    ("中信证券股份有限公司上海溧阳路", "市场传闻关联“章盟主”席位（非官方确认）"),
    ("国泰君安证券股份有限公司上海江苏路", "市场传闻关联“炒股养家”席位（非官方确认）"),
    ("华鑫证券有限责任公司上海宛平南路", "市场传闻游资活跃席位（非官方确认）"),
    ("中国银河证券股份有限公司北京中关村大街", "市场传闻游资活跃席位（非官方确认）"),
    ("中信证券股份有限公司北京总部", "市场传闻机构/游资活跃席位（非官方确认）"),
]
def _seat_alias(name):
    for k, v in _SEAT_ALIAS:
        if k in (name or ""):
            return v
    return ""
def lhb_seats(name_map=None):
    rows = []
    for rep in ["RPT_BILLBOARD_DAILYDETAILSBUY", "RPT_BILLBOARD_DAILYDETAILSSELL"]:
        try:
            rows += _dc(rep, "TRADE_DATE,SECURITY_CODE,OPERATEDEPT_NAME,BUY,SELL,NET",
                        "TRADE_DATE", -1, 500, ttl=600)
        except Exception:
            pass
    if not rows:
        return {"date": "", "rows": []}
    latest = max(str(r.get("TRADE_DATE", ""))[:10] for r in rows)
    rows = [r for r in rows if str(r.get("TRADE_DATE", ""))[:10] == latest]
    # 同席位同股去重（买卖榜重复出现）保留净额绝对值最大一条
    best = {}
    for r in rows:
        k = (r.get("OPERATEDEPT_NAME"), r.get("SECURITY_CODE"))
        if k not in best or abs(r.get("NET") or 0) > abs(best[k].get("NET") or 0):
            best[k] = r
    agg = {}
    for r in best.values():
        dept = r.get("OPERATEDEPT_NAME") or "未知席位"
        a = agg.setdefault(dept, {"dept": dept, "alias": _seat_alias(dept), "buy": 0, "sell": 0, "net": 0, "stocks": []})
        a["buy"] += r.get("BUY") or 0
        a["sell"] += r.get("SELL") or 0
        a["net"] += r.get("NET") or ((r.get("BUY") or 0) - (r.get("SELL") or 0))
        a["stocks"].append({"code": r.get("SECURITY_CODE"),
                             "name": (name_map or {}).get(r.get("SECURITY_CODE"), r.get("SECURITY_CODE")),
                             "net": round((r.get("NET") or 0)/1e8, 2)})
    out = sorted(agg.values(), key=lambda x: x["net"], reverse=True)
    pick = out[:10] + [x for x in out[-5:] if x not in out[:10]]
    for a in pick:
        a["buy"] = round(a["buy"]/1e8, 2); a["sell"] = round(a["sell"]/1e8, 2); a["net"] = round(a["net"]/1e8, 2)
        a["stocks"] = sorted(a["stocks"], key=lambda x: abs(x["net"]), reverse=True)[:4]
    try:
        codes = sorted({x["code"] for a in pick for x in a["stocks"] if x["name"] == x["code"]})
        if codes:
            pfx = lambda c: ("bj" if c[:1] in "489" and not c.startswith("9") or c.startswith("920") else sym(c)[:2])
            q = sina_quote([pfx(c) + c for c in codes])
            for a in pick:
                for x in a["stocks"]:
                    if x["name"] == x["code"] and q.get(pfx(x["code"]) + x["code"]):
                        x["name"] = q[pfx(x["code"]) + x["code"]]["name"]
    except Exception:
        pass
    return {"date": latest, "rows": pick}
def _risk_bundle_compute():
    import datetime as _dt
    out = {"source": "东方财富数据中心公开接口", "updated": bjfull(), "lift": [], "predict": []}
    today = bjdate()
    end = (_dt.date.fromisoformat(today) + _dt.timedelta(days=14)).isoformat()
    try:
        rows = _dc("RPT_LIFT_STAGE",
                   "SECURITY_CODE,SECURITY_NAME_ABBR,FREE_DATE,LIFT_MARKET_CAP,FREE_RATIO,FREE_SHARES_TYPE",
                   "FREE_DATE", 1, 200, filt=f"(FREE_DATE>='{today}')(FREE_DATE<='{end}')")
        rows.sort(key=lambda r: r.get("LIFT_MARKET_CAP") or 0, reverse=True)
        out["lift"] = [{"code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
                        "date": str(r.get("FREE_DATE",""))[:10],
                        "cap": round((r.get("LIFT_MARKET_CAP") or 0)/10000, 2),
                        "ratio": round((r.get("FREE_RATIO") or 0)*100, 2),
                        "type": r.get("FREE_SHARES_TYPE") or "",
                        "level": "高" if (r.get("FREE_RATIO") or 0) > 0.2 else "中" if (r.get("FREE_RATIO") or 0) > 0.05 else "低"}
                       for r in rows[:10]]
    except Exception:
        pass
    try:
        rows = _dc("RPT_PUBLIC_OP_NEWPREDICT",
                   "SECURITY_CODE,SECURITY_NAME_ABBR,NOTICE_DATE,PREDICT_TYPE,ADD_AMP_LOWER,ADD_AMP_UPPER,PREDICT_CONTENT",
                   "NOTICE_DATE", -1, 200)
        bad = []
        for r in rows:
            t = r.get("PREDICT_TYPE") or ""
            if any(k in t for k in ["预亏","首亏","续亏","预减","略减"]) or (r.get("ADD_AMP_UPPER") is not None and r["ADD_AMP_UPPER"] < 0):
                bad.append(r)
        _seen = set(); bad = [r for r in bad if not (r.get("SECURITY_CODE") in _seen or _seen.add(r.get("SECURITY_CODE")))]
        out["predict"] = [{"code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
                           "date": str(r.get("NOTICE_DATE",""))[:10], "type": r.get("PREDICT_TYPE") or "业绩预警",
                           "amp": [r.get("ADD_AMP_LOWER"), r.get("ADD_AMP_UPPER")],
                           "level": "高" if any(k in (r.get("PREDICT_TYPE") or "") for k in ["预亏","首亏","续亏"]) else "中"}
                          for r in bad[:10]]
    except Exception:
        pass
    return out
def _ipo_bundle_compute():
    import datetime as _dt
    out = {"source": "东方财富数据中心新股申购公开接口", "updated": bjfull(), "rows": []}
    start = (_dt.date.fromisoformat(bjdate()) - _dt.timedelta(days=7)).isoformat()
    try:
        rows = _dc("RPTA_APP_IPOAPPLY",
                   "SECURITY_CODE,SECURITY_NAME_ABBR,APPLY_CODE,APPLY_DATE,LISTING_DATE,ISSUE_PRICE,AFTER_ISSUE_PE,INDUSTRY_PE_NEW,ONLINE_APPLY_UPPER,BALLOT_NUM_DATE,ONLINE_PAY_DATE,MARKET,MAIN_BUSINESS",
                   "APPLY_DATE", 1, 30, filt=f"(APPLY_DATE>='{start}')")
        out["rows"] = [{"code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
                        "apply_code": r.get("APPLY_CODE"), "apply_date": str(r.get("APPLY_DATE",""))[:10],
                        "listing_date": str(r.get("LISTING_DATE") or "")[:10] or "待定",
                        "price": r.get("ISSUE_PRICE"), "pe": r.get("AFTER_ISSUE_PE"),
                        "industry_pe": r.get("INDUSTRY_PE_NEW"), "upper": r.get("ONLINE_APPLY_UPPER"),
                        "ballot_date": str(r.get("BALLOT_NUM_DATE") or "")[:10],
                        "pay_date": str(r.get("ONLINE_PAY_DATE") or "")[:10],
                        "market": r.get("MARKET") or "", "business": (r.get("MAIN_BUSINESS") or "")[:60]}
                       for r in rows]
    except Exception:
        pass
    return out
NIGHT = [("标普500","^GSPC","点"),("纳斯达克","^IXIC","点"),("道琼斯","^DJI","点"),
         ("恒生指数","^HSI","点"),("A50联动ETF 2823.HK","2823.HK","港元"),
         ("中国A股ETF ASHR(美股时段)","ASHR","美元"),("中国大盘ETF FXI(美股时段)","FXI","美元"),
         ("美元指数","DX-Y.NYB","点"),("COMEX黄金","GC=F","美元/盎司"),("WTI原油","CL=F","美元/桶")]
def _night_bundle_compute():
    return {"source": "Yahoo公开行情", "updated": bjfull(), "rows": assets(NIGHT),
            "note": "A50期货无免费实时源，用安硕A50 ETF(2823.HK)与美股时段中国ETF联动参考，不预测开盘涨跌"}
def akshare_bundle(): return _swr("akshare", _akshare_bundle_compute, 60)
def openbb_bundle(): return _swr("openbb", _openbb_bundle_compute, 60)
def cockpit_bundle(): return _swr("cockpit", _cockpit_bundle_compute, 120)
def domestic_news(): return _swr("news_cn", _domestic_news_compute, 90)
def foreign_news(): return _swr("news_en", _foreign_news_compute, 120)
def pool_and_limit(): return _swr("pool", _pool_and_limit_compute, 15)
def calendar(): return _swr("calendar", _calendar_compute, 300)
def themes(): return _swr("themes", _themes_compute, 60)
def money_flow_bundle(): return _swr("money_flow", _money_flow_bundle_compute, 60)
def risk_bundle(): return _swr("risk", _risk_bundle_compute, 300)
def ipo_bundle(): return _swr("ipo", _ipo_bundle_compute, 600)
def night_bundle(): return _swr("night", _night_bundle_compute, 30)
# ---- AKShare 数据层 (akfamily/akshare, MIT) ----
# 审计结论: 上游为 MIT 开源财经数据接口库(~950接口,东财/新浪/同花顺等公开源聚合)。
# 完整库依赖 pandas/lxml/curl_cffi/mini-racer 等重型包, 装进 Render 免费档会显著
# 拉长构建与冷启动(此前已因启动慢出现502), 且东财 push2 在新加坡机房被拦。
# 故采用标准库轻量适配: 按 AKShare 接口命名/类目映射到已验证可用的公开源
# (新浪/Yahoo), 零新增依赖、免密钥、低频缓存, 数据为真实行情。
AK_CATALOG = [
    {"interface": "stock_zh_a_spot_sina", "category": "stock", "desc": "A股实时行情排行(新浪)", "status": "已接入"},
    {"interface": "stock_zh_a_hist_sina", "category": "stock", "desc": "A股日K历史(新浪)", "status": "已接入"},
    {"interface": "fund_etf_spot_sina", "category": "fund", "desc": "ETF实时行情排行(新浪)", "status": "已接入"},
    {"interface": "bond_cb_spot_sina", "category": "bond", "desc": "可转债实时行情排行(新浪)", "status": "已接入"},
    {"interface": "index_stock_cons_sina", "category": "index", "desc": "沪深300成分股实时排行(新浪)", "status": "已接入"},
    {"interface": "stock_board_area_sina", "category": "stock", "desc": "地域板块排行(新浪)", "status": "已接入"},
    {"interface": "stock_board_industry_sina", "category": "stock", "desc": "行业板块排行(新浪)", "status": "已接入"},
    {"interface": "futures_global_spot_yahoo", "category": "futures", "desc": "全球大宗期货(Yahoo)", "status": "已接入"},
    {"interface": "crypto_spot_yahoo", "category": "crypto", "desc": "虚拟资产现货(Yahoo)", "status": "已接入"},
    {"interface": "macro_treasury_yahoo", "category": "macro", "desc": "美债收益率(Yahoo)", "status": "已接入"},
    {"interface": "news_cctv_sina", "category": "news", "desc": "财经快讯(新浪滚动)", "status": "已接入"},
    {"interface": "stock_zh_a_spot_em / stock_fund_flow_em 等东财系", "category": "stock", "desc": "东方财富接口", "status": "新加坡机房被拦,待备用源"},
]
def _node_rank(node, num=10):
    rows = jget(f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page=1&num={num}&sort=changepercent&asc=0&node={node}&symbol=&_s_r_a=page", 8)
    out = []
    for x in rows:
        try:
            out.append({"code": x.get("code",""), "name": x.get("name",""),
                        "price": float(x.get("trade") or 0), "pct": round(float(x.get("changepercent") or 0),2),
                        "amount": float(x.get("amount") or 0), "turnover": float(x.get("turnoverratio") or 0),
                        "ticktime": x.get("ticktime",""), "data_date": bjdate()})
        except Exception:
            continue
    return out
def ak_fund_etf_spot():
    return _node_rank("etf_hq_fund", 10)
def ak_bond_cb_spot():
    return _node_rank("hskzz_z", 10)
def ak_index_cons():
    return _node_rank("hs300", 10)
def ak_board_area():
    txt = raw("https://money.finance.sina.com.cn/q/view/newFLJK.php?param=area", 15, "gbk")
    rows = []
    for v in re.findall(r':"([^"]+)"', txt):
        pp = v.split(",")
        if len(pp) >= 13:
            rows.append({"name": pp[1], "count": int(float(pp[2])), "pct": round(float(pp[5]),2),
                         "amount": float(pp[7]), "leader_code": pp[8][-6:], "leader": pp[12],
                         "data_date": bjdate(), "data_time": bj()})
    rows.sort(key=lambda x: x["pct"], reverse=True)
    return rows[:10]
def _akshare_bundle_compute():
    def safe(fn):
        try: return fn()
        except Exception: return []
    with ThreadPoolExecutor(max_workers=4) as ex:
        f1 = ex.submit(safe, ak_fund_etf_spot); f2 = ex.submit(safe, ak_bond_cb_spot)
        f3 = ex.submit(safe, ak_index_cons); f4 = ex.submit(safe, ak_board_area)
        return {"source": "AKShare数据层(标准库适配·新浪公开源)", "catalog": AK_CATALOG,
                "etf": f1.result(timeout=8), "cb": f2.result(timeout=8),
                "hs300": f3.result(timeout=8), "area": f4.result(timeout=8), "updated": bjfull()}

# ---- OpenBB 数据层 (openbq-org/OpenBB, Apache-2.0) ----
# 审计: Open Data Platform, pip install openbb 重型依赖(pandas/FastAPI等),
# 多数 provider(FMP/Polygon/Intrinio/Benzinga等)需自备API密钥/付费, Workspace为企业版。
# 免费免密钥可用的是 yfinance 等公开源。故标准库轻量适配: 按OpenBB类目
# (index/equity/currency/economy)映射Yahoo公开源, 零新增依赖。
OB_CATALOG=[
 {"interface":"obb.index.price.historical","category":"index","desc":"全球指数(标普/纳指/道指/恒生/日经)","status":"已接入(Yahoo免密钥)"},
 {"interface":"obb.equity.price.historical","category":"equity","desc":"美股大盘股行情","status":"已接入(Yahoo免密钥)"},
 {"interface":"obb.currency.price.historical","category":"currency","desc":"外汇(美元人民币/欧元美元/美元日元)","status":"已接入(Yahoo免密钥)"},
 {"interface":"obb.economy.fred_series / treasury rates","category":"economy","desc":"美债收益率","status":"已接入(Yahoo,见驾驶舱)"},
 {"interface":"obb.crypto.price.historical","category":"crypto","desc":"虚拟资产","status":"已接入(Yahoo,见虚拟资产页)"},
 {"interface":"obb.commodity.price.spot","category":"commodity","desc":"大宗商品","status":"已接入(Yahoo,见大宗页)"},
 {"interface":"FMP/Polygon/Intrinio/Benzinga等provider","category":"equity/news","desc":"基本面/期权/新闻深度数据","status":"需自备API密钥,未接入"},
]
OB_INDEX=[("标普500","^GSPC","点"),("纳斯达克","^IXIC","点"),("道琼斯","^DJI","点"),("恒生指数","^HSI","点"),("日经225","^N225","点"),("德国DAX","^GDAXI","点")]
OB_EQUITY=[("苹果 AAPL","AAPL","美元"),("微软 MSFT","MSFT","美元"),("英伟达 NVDA","NVDA","美元"),("亚马逊 AMZN","AMZN","美元"),("谷歌 GOOGL","GOOGL","美元"),("Meta META","META","美元"),("特斯拉 TSLA","TSLA","美元")]
OB_FX=[("美元/人民币","CNY=X",""),("欧元/美元","EURUSD=X",""),("美元/日元","JPY=X",""),("英镑/美元","GBPUSD=X","")]
def _openbb_bundle_compute():
    with ThreadPoolExecutor(max_workers=3) as ex:
        f1=ex.submit(assets,OB_INDEX); f2=ex.submit(assets,OB_EQUITY); f3=ex.submit(assets,OB_FX)
        def g(f):
            try: return f.result(timeout=9)
            except Exception: return []
        return {"source":"OpenBB数据层(标准库适配·Yahoo公开源,免密钥)","catalog":OB_CATALOG,
                "global_index":g(f1),"us_equity":g(f2),"forex":g(f3),"updated":bjfull()}

# ---- 10 equation fusion factors (concept models, real data) ----
import math
def clamp(v, lo=0, hi=100):
    return round(max(lo, min(hi, v)), 1)
def ma(vals, n):
    return sum(vals[-n:]) / min(n, len(vals)) if vals else 0
def ema_series(vals, n):
    k = 2 / (n + 1); out = []
    for v in vals:
        out.append(v if not out else v * k + out[-1] * (1 - k))
    return out
def indicators(kl):
    closes = [r[2] for r in kl]; vols = [r[5] for r in kl]
    if len(closes) < 5:
        return {}
    dif = [a - b for a, b in zip(ema_series(closes, 12), ema_series(closes, 26))]
    dea = ema_series(dif, 9)
    gains = [max(0, closes[i] - closes[i-1]) for i in range(1, len(closes))]
    losses = [max(0, closes[i-1] - closes[i]) for i in range(1, len(closes))]
    ag, al = ma(gains, 14), ma(losses, 14)
    rsi = 100 - 100 / (1 + ag / al) if al else 100
    lo9 = min(r[4] for r in kl[-9:]); hi9 = max(r[3] for r in kl[-9:])
    rsv = (closes[-1] - lo9) / (hi9 - lo9) * 100 if hi9 > lo9 else 50
    kdj_k = rsv * 0.34 + 50 * 0.66; kdj_d = kdj_k * 0.34 + 50 * 0.66
    # chip cost: decay-weighted vwap proxy
    wsum = csum = 0
    for i, r in enumerate(kl[-60:]):
        w = (r[5] or 1) * (0.97 ** (len(kl[-60:]) - i))
        wsum += w; csum += w * r[2]
    chip = csum / wsum if wsum else closes[-1]
    hi60 = max(r[3] for r in kl[-60:]); lo60 = min(r[4] for r in kl[-60:])
    return {
        "ma5": round(ma(closes, 5), 2), "ma10": round(ma(closes, 10), 2),
        "ma20": round(ma(closes, 20), 2), "ma60": round(ma(closes, 60), 2),
        "macd_dif": round(dif[-1], 3), "macd_dea": round(dea[-1], 3),
        "macd_hist": round((dif[-1] - dea[-1]) * 2, 3), "rsi": round(rsi, 1),
        "kdj_k": round(kdj_k, 1), "kdj_d": round(kdj_d, 1), "kdj_j": round(3*kdj_k - 2*kdj_d, 1),
        "vol_ratio": round(vols[-1] / ma(vols[:-1], 20), 2) if len(vols) > 20 and ma(vols[:-1], 20) else 1,
        "chip_cost": round(chip, 2),
        "profit_ratio": round((closes[-1] - chip) / chip * 100, 2) if chip else 0,
        "position60": round((closes[-1] - lo60) / (hi60 - lo60) * 100, 1) if hi60 > lo60 else 50,
        "support20": round(min(r[4] for r in kl[-20:]), 2),
        "resist20": round(max(r[3] for r in kl[-20:]), 2),
        "mom5": round((closes[-1] / closes[-6] - 1) * 100, 2) if len(closes) > 6 else 0,
        "mom20": round((closes[-1] / closes[-21] - 1) * 100, 2) if len(closes) > 21 else 0,
    }
EQ_NAMES = ["资金流连续性", "趋势破位强度", "盘口有效成交", "量价耦合波动", "筹码成本记忆",
            "股价压力振荡", "板块联动传染", "趋势边界分离", "题材热度衰减", "胜率演化动力"]
def equations(pct, turnover, amount, kl, quote=None, theme_pct=0):
    ind = indicators(kl) if kl else {}
    closes = [r[2] for r in kl] if kl else []
    price = closes[-1] if closes else 0
    vr = ind.get("vol_ratio", 1); rsi = ind.get("rsi", 50)
    bidv = askv = 0
    if quote:
        bidv = sum(b[1] for b in quote.get("bids", [])); askv = sum(a[1] for a in quote.get("asks", []))
    imb = (bidv - askv) / (bidv + askv) if bidv + askv else 0
    updays = sum(1 for i in range(1, min(21, len(closes))) if closes[-i] > closes[-i-1]) / 20 if len(closes) > 5 else 0.5
    f = [
        clamp(50 + pct * 4 + min(20, math.log10(amount + 1) - 7) * 3 + min(turnover, 15)),
        clamp(50 + (price / ind["ma20"] - 1) * 400 + ind.get("mom20", 0) * 1.2 + (vr - 1) * 10) if ind.get("ma20") else 50,
        clamp(55 + imb * 45 - max(0, turnover - 20)),
        clamp(50 + pct * 3 * min(vr, 3) / 1.5 + (vr - 1) * 8),
        clamp(50 + ind.get("profit_ratio", 0) * 1.5 - max(0, ind.get("position60", 50) - 85)),
        clamp(100 - abs(rsi - 55) * 1.6 + pct * 2),
        clamp(50 + theme_pct * 8 + pct * 2),
        clamp(70 - abs(price / ind["ma20"] - 1) * 500 + ind.get("mom5", 0)) if ind.get("ma20") else 50,
        clamp(50 + pct * 5 - max(0, ind.get("mom5", 0) - pct) * 1.5),
        clamp(updays * 80 + 10 + ind.get("mom20", 0) * 0.5),
    ]
    weights = [1.4, 1.3, 1.0, 1.1, 0.9, 0.8, 1.0, 0.8, 1.0, 0.9]
    fusion = round(sum(a * w for a, w in zip(f, weights)) / sum(weights), 1)
    return {"fusion": fusion, "factors": [{"name": n, "score": s} for n, s in zip(EQ_NAMES, f)],
            "indicators": ind}

TREASURY = [("美债10年收益率", "^TNX", "%"), ("美债5年收益率", "^FVX", "%"), ("美债13周收益率", "^IRX", "%"), ("美债30年收益率", "^TYX", "%")]
WATCH = ["sh600519","sz300750","sh601318","sz000858","sh600036","sz002594","sh688981","sz300059"]
def fund_curve():
    d = jget("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh000001&scale=5&ma=no&datalen=60", 15)
    out=[]; cum=0
    for x in d:
        cum += float(x["volume"])*(float(x["close"])-float(x["open"]))
        out.append(round(cum/1e8,2))
    return out
CHAIN = {"餐饮业":["上游 农产品/调味品","中游 餐饮门店","下游 外卖/团购平台"],
"渔业":["上游 饲料/种苗","中游 水产养殖","下游 冷链/食品加工"]}
def chain_for(name):
    return CHAIN.get(name, ["上游 原材料/设备","中游 制造/服务","下游 渠道/终端消费"])

# ---- 市场驾驶舱借鉴 (theBigGavin/marketingdashboard, MIT) ----
# 只借鉴一屏驾驶舱思路: 美债曲线/2s10s利差/VIX恐慌/产业链全景, 自行实现不搬代码文案。
YIELD=[("美债3月","^IRX","%"),("美债5年","^FVX","%"),("美债10年","^TNX","%"),("美债30年","^TYX","%"),("VIX恐慌指数","^VIX","点"),("美元指数","DX-Y.NYB","点")]
CHAINS={"半导体":[("上游 设备/材料",["002371","688012"]),("中游 制造/封测",["688981","600584"]),("下游 设计/应用",["603501","002049"])],
"AI算力":[("上游 芯片/服务器",["601138","000977"]),("中游 光模块/PCB",["300308","002463"]),("下游 大模型/应用",["002230","300033"])],
"新能源车":[("上游 锂电材料",["002460","300750"]),("中游 电池/电机",["300750","002594"]),("下游 整车",["002594","601633"])],
"机器人":[("上游 减速器/电机",["688017","002472"]),("中游 本体",["300124","002747"]),("下游 集成应用",["300024","002698"])],
"创新药":[("上游 CXO",["603259","300759"]),("中游 研发",["688235","688180"]),("下游 商业化",["600276","688331"])]}
def _cockpit_bundle_compute():
    y=assets(YIELD)
    ymap={r["name"]:r.get("price") for r in y}
    spread=None
    if ymap.get("美债10年") and ymap.get("美债5年"): spread=round(ymap["美债10年"]-ymap["美债5年"],3)
    codes=sorted({c for ch in CHAINS.values() for _,cs in ch for c in cs})
    q=sina_quote(codes)
    chains=[]
    for name,layers in CHAINS.items():
        ls=[]
        for layer,cs in layers:
            stocks=[{"code":c,"name":q.get(c,{}).get("name",c),"price":q.get(c,{}).get("price"),"pct":q.get(c,{}).get("pct",0)} for c in cs]
            ls.append({"layer":layer,"stocks":stocks,"avg_pct":round(sum(x["pct"] for x in stocks)/len(stocks),2) if stocks else 0})
        chains.append({"name":name,"layers":ls,"avg_pct":round(sum(l["avg_pct"] for l in ls)/len(ls),2)})
    chains.sort(key=lambda x:-x["avg_pct"])
    return {"source":"玑衡驾驶舱(借鉴一屏思路·Yahoo/新浪公开源)","yields":y,"spread_10y5y":spread,"chains":chains,"updated":bjfull()}

HTML = r"""<!doctype html><html lang=zh><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>玑衡 · 量化终端</title>
<meta name=description content="玑衡量化公开终端：A股市场概览、题材、选股池、K线、新闻、大宗与虚拟资产实时看盘">
<meta name=theme-color content="#01040a">
<link rel=manifest href="/manifest.webmanifest">
<link rel=icon type="image/png" sizes="192x192" href="/icon-192.png">
<link rel=apple-touch-icon sizes="180x180" href="/apple-touch-icon.png">
<meta name=mobile-web-app-capable content=yes>
<meta name=apple-mobile-web-app-capable content=yes>
<meta name=apple-mobile-web-app-status-bar-style content=black-translucent>
<meta name=apple-mobile-web-app-title content="玑衡量化">
<style>
*{box-sizing:border-box}body{margin:0;line-height:1.65;letter-spacing:.01em;background:#01040a;color:#e8f4ff;font-family:"Yuanti SC","YouYuan","幼圆","PingFang SC","Microsoft YaHei",sans-serif;background-image:radial-gradient(900px 500px at 20% -10%,#00f5a022,transparent),radial-gradient(900px 500px at 90% 0,#0077ff22,transparent)}
header{padding:10px 16px;display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:12px;align-items:center;position:sticky;top:0;background:#01040af2;z-index:9;border-bottom:1px solid #00d9f533}
.fontbtns{display:flex;gap:8px;flex:none}.fontbtns button{width:44px;height:44px;padding:0;border-radius:50%;background:#071426;border:1px solid #1e4d7a;color:#7ee7ff;font-weight:700}
.brand{text-align:center;min-width:0}.brand .sub{color:#7ee7ff;letter-spacing:2px;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.brand h1{font-size:34px;white-space:nowrap;line-height:1.15}.brand h1 span{color:#00f5a0;-webkit-text-fill-color:#00f5a0;font-size:22px;margin-left:10px}
.brand small{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.headright{display:flex;gap:8px;align-items:center;flex:none}
.clockbox{border:1px solid #00f5a066;border-radius:999px;padding:9px 16px;color:#00f5a0;white-space:nowrap}.clockbox b{color:#ffd166}
@media(max-width:640px){
 header{grid-template-columns:auto 1fr;grid-template-areas:"brand brand" "font right";gap:6px 8px;padding:8px 10px 10px;position:static}
 .brand{grid-area:brand}.fontbtns{grid-area:font}.headright{grid-area:right;justify-content:flex-end}
 .brand .sub{font-size:12px;letter-spacing:1px}.brand h1{font-size:30px}.brand h1 span{font-size:19px;margin-left:8px}
 .brand small{font-size:11px}
 .fontbtns{gap:6px}.fontbtns button{width:34px;height:34px;font-size:13px}
 .clockbox{padding:6px 10px;font-size:12px}
 #installBtn{padding:7px 12px!important;font-size:13px!important;white-space:nowrap}
 nav{top:0!important}
 .card{box-shadow:none}
}
h1{font-size:26px;margin:0;background:linear-gradient(90deg,#00f5a0,#00d9f5,#ff3860);-webkit-background-clip:text;color:transparent;letter-spacing:1px}
.live{color:#00f5a0;font-size:13px}.live i{display:inline-block;width:8px;height:8px;border-radius:50%;background:#00f5a0;box-shadow:0 0 10px #00f5a0;animation:pulse 1.2s infinite}
@keyframes pulse{50%{opacity:.3}}
#installBtn{display:none;background:linear-gradient(90deg,#00b37a,#0077ff);color:#fff;border:0;border-radius:999px;padding:9px 18px;font-size:15px;cursor:pointer;font-weight:700}
#installTip{display:none;background:#06281c;color:#a7f3d0;padding:10px 20px;font-size:14px;line-height:1.6}
#installTip button{float:right;padding:4px 14px}
.warn{background:#2a1d05;color:#ffd166;padding:7px 20px;font-size:13px}
nav{display:flex;gap:12px;overflow-x:auto;padding:14px 18px;scrollbar-width:none;position:sticky;top:76px;background:#01040acc;z-index:8}
button,input{background:#0a1c33;color:#fff;border:1px solid #00d9f5;border-radius:999px;padding:9px 16px;font-size:15px}
button{background:linear-gradient(90deg,#00b37a,#0077ff);border:0;cursor:pointer}
nav button{background:#071426;border:1px solid #1e4d7a;white-space:nowrap}nav button.on{background:linear-gradient(90deg,#00b37a,#0077ff)}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:22px;padding:22px 18px 34px;max-width:1600px;margin:auto}
.card{background:linear-gradient(165deg,#071a2e,#040d1d);border:1px solid #17507e;border-radius:18px;padding:22px;line-height:1.7;box-shadow:0 0 28px #00d9f51c;grid-column:span 6}
.wide{grid-column:span 12}.third{grid-column:span 4}
.card h2{margin:0 0 18px;letter-spacing:.02em;font-size:19px;color:#7ee7ff}.card h2 small{color:#8fb8d8;font-size:12px}
.up{color:#ff3860}.down{color:#00e676}small{color:#8fb8d8}.hide{display:none!important}
canvas{width:100%}#k{height:320px}.spark{height:48px}
.themes{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
.theme{background:#020a14;border:1px solid #0e7490;border-radius:16px;padding:14px;cursor:pointer}
.theme:hover{border-color:#00f5a0}.theme h3{margin:6px 0;font-size:20px}
.bar{height:9px;background:#0b2239;border-radius:99px;overflow:hidden;flex:1}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#0077ff,#00f5a0,#ffd166,#ff3860);transition:width .6s}
.eqrow{display:flex;align-items:center;gap:10px;margin:7px 0;font-size:14px}
.eqrow span{width:110px}.eqrow b{width:44px;text-align:right;color:#00f5a0}
.idx{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.idx div{background:#020a14;border:1px solid #123a5c;border-radius:14px;padding:12px}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{padding:12px 7px;line-height:1.55;border-bottom:1px solid #102a44;text-align:right}
td:first-child,th:first-child{text-align:left}tr.click{cursor:pointer}tr.click:hover{background:#00f5a011}
.eqbadge{display:inline-block;background:linear-gradient(90deg,#00b37a,#0077ff);border-radius:8px;padding:2px 9px;font-weight:700;color:#fff}
.scrollbox{height:380px;overflow-y:auto;overflow-x:hidden;scrollbar-width:none;-webkit-overflow-scrolling:touch;overscroll-behavior:contain;touch-action:pan-y}.scrollbox::-webkit-scrollbar{display:none}.scrollin{will-change:scroll-position}
.timeline{position:relative;margin-left:7px;padding-left:18px;border-left:1px solid #1e5f8a88}.newsitem{position:relative;padding:17px 2px 19px 0;border-bottom:1px solid #102a4433;line-height:1.68;cursor:pointer}.newsitem:before{content:'';position:absolute;left:-24px;top:24px;width:9px;height:9px;border-radius:50%;background:#00f5a0;box-shadow:0 0 8px #00f5a0}.newsitem small{display:block;margin-bottom:6px;color:#7ee7ff}.newsitem b{display:block;color:#fff;font-size:15.5px;font-weight:850;line-height:1.55;letter-spacing:.01em}.newsitem .src{display:inline-block;margin-top:3px;padding:2px 8px;border:1px solid #1e5f8a;border-radius:999px;background:#06223d;color:#8fe9ff;font-weight:800}#readerMeta{display:block;color:#8fe9ff;font-size:15px;font-weight:850;line-height:1.7;margin-bottom:8px}#readerTitle{color:#fff;line-height:1.5;font-size:18px;font-weight:650}.timeline{margin:0;padding:0;border-left:none}.newsitem{display:flex;gap:12px;padding:18px 2px;border-bottom:1px solid #1b3a5c}.newsitem:before{display:none}.newsitem .nnum{flex:none;width:24px;padding-top:2px;color:#5f7f9d;font-size:17px;font-weight:850;text-align:center}.newsitem .nnum.hot{color:#ff3860}.newsitem .nmain{flex:1;min-width:0}.newsitem b{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.newsitem .nmeta{margin-top:8px;color:#7d9db8;font-size:12px;line-height:1.5}.newsitem .src{display:inline;margin:0;padding:0;border:none;background:none;color:#8fe9ff;font-weight:700}@media(max-width:640px){.newsitem{gap:9px;padding:16px 0}.newsitem .nnum{width:20px;font-size:15px}.newsitem b{font-size:14.5px}}.newsitem p{margin:8px 0 0;color:#b9d6ee;font-size:12.5px;line-height:1.7;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}#reader{position:fixed;inset:0;background:#01060ee8;z-index:99;display:none;padding:18px;overflow:auto}#reader .box{max-width:760px;margin:40px auto;background:#04101f;border:1px solid #1e5f8a;border-radius:16px;padding:20px;line-height:1.8}#reader button{float:right}
.searchrow{display:flex;gap:8px}.searchrow input{flex:1;min-width:0}
#suggest div{padding:10px;border-bottom:1px solid #102a44;cursor:pointer}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;margin:12px 0}
.kpis div{background:#020a14;border:1px solid #123a5c;border-radius:12px;padding:10px;text-align:center}
.kpis b{display:block;font-size:19px;color:#7ee7ff}
.radarwrap{display:flex;gap:16px;align-items:center;flex-wrap:wrap}
#radar{width:210px;height:210px}
footer{padding:18px;text-align:center;color:#8fb8d8;font-size:13px}
@media(max-width:900px){.card,.third{grid-column:span 12}nav{top:70px}}
@media(max-width:520px){.grid{padding:16px 12px 28px;gap:18px}.card{padding:18px 16px}table{font-size:13px}.eqrow span{width:92px}}
.cockpit{display:grid;grid-template-columns:repeat(4,1fr);gap:18px}
.panel{background:#020a14;border:1px solid #17507e;border-radius:14px;padding:18px;line-height:1.7;min-height:180px;overflow:hidden}
.panel h3{margin:0 0 14px;letter-spacing:.02em;font-size:15px;color:#7ee7ff}
.panel.w2{grid-column:span 2}.heat{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.heat div{border-radius:8px;padding:8px;font-size:13px;cursor:pointer}
.chain{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.chain span{background:#0a2a1a;border:1px solid #00f5a066;border-radius:10px;padding:10px}
@media(max-width:1100px){.cockpit{grid-template-columns:1fr 1fr}}
@media(max-width:640px){.cockpit{grid-template-columns:1fr}.panel.w2{grid-column:span 1!important}}
.topticker{display:flex;align-items:center;gap:10px;padding:13px 16px;margin:0;border-bottom:1px solid #17507e66;background:#04101f99;cursor:pointer;font-size:13.5px}.topticker .ticklabel{flex:none;color:#ff3860;font-weight:800;letter-spacing:.05em}.topticker .ticker-mask{flex:1;min-width:0;overflow:hidden;white-space:nowrap}.topticker .ticker-in{animation-duration:70s}.topticker:active .ticker-in{animation-play-state:paused}.skel{height:14px;border-radius:7px;margin:10px 0;background:linear-gradient(90deg,#0a1c33 25%,#14365e 50%,#0a1c33 75%);background-size:200% 100%;animation:skel 1.4s infinite}.skel+.skel{width:72%}@keyframes skel{from{background-position:200% 0}to{background-position:-200% 0}}.ticker{overflow:hidden;white-space:nowrap;padding:12px 2px;margin-bottom:14px;border-bottom:1px solid #17507e66;font-size:14px}.ticker-in{display:inline-block;animation:tickmove 30s linear infinite}.ticker:active .ticker-in{animation-play-state:paused}@keyframes tickmove{from{transform:translateX(0)}to{transform:translateX(-50%)}}.news-sec{grid-column:span 12;background:none;border:none;border-radius:0;padding:8px 4px 0;box-shadow:none}.news-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:30px;width:100%;align-items:start}.news-col{min-width:0;background:none;border:none;border-radius:0;padding:0}.grade{font-weight:800;letter-spacing:.02em}.grade.g3{color:#ff3860}.grade.g2{color:#ffb020}.grade.g1{color:#7d9db8}.rank{color:#5f7f9d;font-weight:700}.news-col h3{margin:0 0 4px;font-size:17px;letter-spacing:.04em}.news-col .ntime{display:block;margin-bottom:8px;color:#7d9db8}.news-col .scrollbox{height:540px}#newsCn .newsitem,#newsEn .newsitem{font-size:13px;overflow-wrap:anywhere;word-break:break-word}@media(max-width:640px){.news-sec{padding:6px 0 0}.news-grid{gap:16px}.news-col h3{font-size:15px}.news-col .scrollbox{height:500px}#newsCn .newsitem,#newsEn .newsitem{font-size:12.5px}.timeline{padding-left:15px}.newsitem{padding:15px 0 17px}.newsitem:before{left:-20px}}

#boot{position:fixed;inset:0;z-index:200;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:28px 20px;overflow-y:auto;background:radial-gradient(700px 420px at 50% 18%,#00f5a026,transparent),radial-gradient(700px 420px at 85% 90%,#0077ff26,transparent),#01040a;transition:opacity .6s}
#boot.done{opacity:0;pointer-events:none}
.boot-sub{color:#7ee7ff;letter-spacing:3px;font-size:13px}
.boot-logo{font-size:clamp(44px,11vw,72px);font-weight:900;line-height:1.15;margin:10px 0 4px;background:linear-gradient(90deg,#00f5a0,#00d9f5,#ff3860);-webkit-background-clip:text;background-clip:text;color:transparent;filter:drop-shadow(0 0 18px #00d9f566);animation:bootglow 1.8s ease-in-out infinite}
@keyframes bootglow{50%{filter:drop-shadow(0 0 30px #00f5a099)}}
.boot-tag{color:#b9d6ee;font-size:15px;margin-bottom:22px}
.boot-bar{width:min(420px,82vw);height:6px;border-radius:99px;background:#0b2239;overflow:hidden}
.boot-bar i{display:block;height:100%;width:8%;border-radius:99px;background:linear-gradient(90deg,#00b37a,#00d9f5,#ff3860);animation:bootfill 18s ease-out forwards}
@keyframes bootfill{to{width:92%}}
#bootMsg{color:#7ee7ff;margin:14px 0 4px;font-size:15px;min-height:24px}
#bootTip{color:#7d9db8;font-size:13px;min-height:20px;margin-bottom:18px}
.boot-chips{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;max-width:660px}
.boot-chips span{border:1px solid #1e5f8a;background:#071426cc;color:#b9d6ee;border-radius:999px;padding:6px 13px;font-size:13px;animation:bootchip 2.4s ease-in-out infinite}
.boot-chips span:nth-child(3n){animation-delay:.4s}.boot-chips span:nth-child(3n+1){animation-delay:.8s}
@keyframes bootchip{50%{border-color:#00f5a0;color:#e8f4ff}}
#boot button{margin-top:22px;padding:10px 22px}
.hero{margin:14px 18px 2px;padding:16px 18px;border:1px solid #17507e;border-radius:18px;background:linear-gradient(165deg,#08203a,#040d1d);box-shadow:0 0 28px #00d9f51c;max-width:1564px}
@media(min-width:1600px){.hero{margin-left:auto;margin-right:auto}}
.hero-title{font-size:17px;font-weight:800;color:#ffd166;letter-spacing:.04em;margin-bottom:12px}
.hero-title small{color:#7d9db8;font-weight:400;font-size:12px;margin-left:8px}
.hero-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
.hero-cell{background:#020a14;border:1px solid #123a5c;border-radius:14px;padding:14px 16px;min-width:0}
.hero-cell span{display:block;color:#8fb8d8;font-size:13px;white-space:nowrap}
.hero-num{display:block;font-size:clamp(26px,4.5vw,40px);line-height:1.25;font-weight:900;white-space:nowrap}
.hero-num.flat{color:#7d9db8}.hero-num.emo{color:#7ee7ff}.hero-num.lim{color:#ff3860}
.hero-cell small{display:block;color:#7d9db8;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media(max-width:640px){.hero{margin:12px 12px 0;padding:14px}.hero-grid{grid-template-columns:1fr 1fr;gap:10px}.hero-cell{padding:12px}}
.navwrap{position:sticky;top:76px;z-index:8;background:#01040a}
.navwrap nav{position:static;background:#01040a}
@media(max-width:640px){.navwrap{top:0}}
.navfade{position:absolute;right:0;top:0;bottom:0;width:92px;pointer-events:none;display:flex;align-items:center;justify-content:flex-end;padding-right:10px;color:#7ee7ff;font-size:12px;font-weight:700;text-shadow:0 1px 6px #000;background:linear-gradient(90deg,transparent,#01040a 72%);transition:opacity .3s}
section{scroll-margin-top:150px}
.news-sec h2{margin:6px 0 12px;color:#7ee7ff;font-size:20px}
.news-col .ntime{display:inline-block;background:#04101f;border:1px solid #123a5c;border-radius:8px;padding:3px 9px;color:#a9cbe8;font-size:12.5px;position:relative;z-index:2;margin-bottom:10px}
.news-grid{margin-top:6px}
.news-single{max-width:880px;margin:0 auto;width:100%}
.news-tabs{display:flex;gap:14px;margin:14px 0 6px}
.news-tabs button{flex:1;padding:12px 10px;font-size:15px;font-weight:600;border-radius:14px;background:#071426;border:1px solid #1e4d7a;color:#a9cbe8;cursor:pointer}
.news-tabs button.on{background:linear-gradient(90deg,#00b37a,#0077ff);color:#fff;border-color:transparent}
.news-single .ntime{display:block;margin:8px 2px 2px;color:#7d9db8;font-size:12px}
.news-single .scrollbox{height:min(68vh,660px);padding:0 6px}
.news-single .newsitem{gap:12px;padding:16px 4px;border-bottom:1px solid #1b3a5c}
.news-single .newsitem .nnum{width:28px;font-size:16px;font-weight:600;padding-top:2px}
.news-single .newsitem b{font-size:15px;line-height:1.55;font-weight:600}
.news-single .newsitem .nmeta{margin-top:6px;font-size:12px;line-height:1.5}
.newbadge{display:inline-block;background:#ff3860;color:#fff;border-radius:6px;padding:1px 7px;font-size:12px;font-weight:850;margin-right:8px;vertical-align:2px}
.news-end{padding:34px 10px 44px;text-align:center;color:#7d9db8;font-size:14.5px;line-height:1.8}
@media(max-width:640px){.news-single .scrollbox{height:64vh;padding:0 2px}.news-single .newsitem{padding:15px 2px;gap:10px}.news-single .newsitem b{font-size:15px;line-height:1.55;font-weight:600}.news-single .newsitem .nnum{width:26px;font-size:15px}.news-tabs button{padding:11px 8px;font-size:15px}}
</style>
<div id=boot><div class=boot-sub>浩哥的量化看板 · JIHENG QUANT</div><div class=boot-logo>玑衡量化终端</div><div class=boot-tag>18个板块 · 实时行情 · 资金风向 · 龙虎榜游资 · 风险雷达</div><div class=boot-bar><i></i></div><div id=bootMsg>正在连接实时行情…</div><div id=bootTip>首次打开服务器唤醒稍慢，精彩马上就来</div><div class=boot-chips><span>大盘总览</span><span>行情K线·个股</span><span>选股池</span><span>情绪周期</span><span>题材涨停</span><span>资金风向</span><span>龙虎榜游资</span><span>风险雷达</span><span>板块轮动</span><span>每日复盘</span><span>夜盘联动</span><span>重要新闻</span><span>VIP消息</span><span>财经日历</span><span>大宗商品</span><span>虚拟资产</span><span>全栈数据</span><span>策略蒸馏</span></div><button onclick="document.getElementById('boot').classList.add('done')">先看看板块 ›</button></div>
<header><div class=fontbtns><button onclick="fontSize(-1)">A-</button><button onclick="fontSize(1)">A+</button></div><div class=brand><div class=sub>浩哥的量化看板 · JIHENG QUANT</div><h1>玑 衡<span>量化终端</span></h1><small id=status>北京时间 加载中…</small></div><div class=headright><span class=clockbox><i style="display:inline-block;width:8px;height:8px;border-radius:50%;background:#00f5a0"></i> <span id=tradeState>实时</span> <b id=clock></b></span><button id=installBtn>📲 安装APP</button></div></header>
<div id=newsTicker class=topticker style="display:flex" onclick="showSecByName('财经日历')" title="点击看财经日历"><span class=ticklabel>📢重要数据</span><div class=ticker-mask><div id=newsTickerIn class=ticker-in style="animation:none">今日暂无重要数据公布</div></div><span style="flex:none;color:#7d9db8">›</span></div>
<div id=hero class=hero data-sec="大盘总览"><div class=hero-title>🔥 今日看点<small id=heroTime>实时行情加载中…</small></div><div class=hero-grid><div class=hero-cell><span>上证指数</span><b id=heroSh class="hero-num flat">—</b><small id=heroShSub>加载中</small></div><div class=hero-cell><span>创业板指</span><b id=heroCy class="hero-num flat">—</b><small id=heroCySub>加载中</small></div><div class=hero-cell><span>市场情绪分</span><b id=heroEmo class="hero-num emo">—</b><small id=heroEmoSub>情绪温度</small></div><div class=hero-cell><span>涨停强势</span><b id=heroLimit class="hero-num lim">—</b><small id=heroLimitSub>加载中</small></div></div></div>
<div id=installTip></div>
<div class=warn>⚠ 股市有风险，投资需谨慎。公开只读版，方程式为概念模型融合因子，学习参考，不构成投资建议，不荐股、不承诺收益。</div>
<div class=navwrap><nav id=nav></nav><div id=navFade class=navfade>左右滑 ›</div></div>
<main class=grid>
<section class="card wide" data-sec="大盘总览"><h2>大盘总览 <small>题材 · 情绪 · 指数 · 方程式融合</small></h2><div id=cockpitTop style="margin-bottom:22px"><div class=skel></div><div class=skel></div></div>
<div class=radarwrap><canvas id=radar width=420 height=420></canvas>
<div style="flex:1;min-width:260px"><h2 style="font-size:17px">🧮 市场方程式融合 · 10模型因子</h2><div id=marketEq><div class=skel></div><div class=skel></div></div>
<small>资金流连续性/趋势破位/盘口有效成交/量价耦合/筹码记忆/压力振荡/板块传染/边界分离/热度衰减/胜率演化，真实行情算分。</small></div></div>
<h2 style="margin-top:16px">🔥 今日题材 TOP · 核心股</h2><div class=themes id=themes><div class=skel></div><div class=skel></div></div>
<h2 style="margin-top:16px">市场情绪</h2><div id=emotion><div class=skel></div><div class=skel></div></div>
<h2 style="margin-top:16px">主要指数 · 当日走势</h2><div id=indices class=idx><div class=skel></div><div class=skel></div></div></section>

<section class="card wide" data-sec="大盘总览"><h2>🖥 桌面驾驶舱 <small>多面板同屏 · 手机自动单列</small></h2>
<div class=cockpit>
<div class="panel w2"><h3>上证指数分时</h3><canvas id=idxBig width=700 height=220 style="height:180px"></canvas><div id=idxBigTxt></div></div>
<div class=panel><h3>板块热点</h3><div class=heat id=heat><div class=skel></div><div class=skel></div></div></div>
<div class="panel w2"><h3>资金流向曲线 <small>上证5分钟量价估算(亿)</small></h3><canvas id=fundC width=700 height=200 style="height:160px"></canvas></div>
<div class=panel><h3>主力净流入估算</h3><div id=mainInflow style="font-size:34px">—</div><small>选股池成交额方向估算，非官方主力数据</small><div id=emotionMini></div></div>
<div class=panel><h3>美债收益率</h3><div id=treasury><div class=skel></div><div class=skel></div></div></div>
<div class=panel><h3>个股榜 · 方程TOP</h3><div id=stockRank><div class=skel></div><div class=skel></div></div></div>
<div class=panel><h3>大宗商品</h3><div id=commMini><div class=skel></div><div class=skel></div></div></div>
<div class=panel><h3>自选观察 <small>公开默认池</small></h3><div id=watch><div class=skel></div><div class=skel></div></div></div>
<div class="panel w2"><h3>产业链上下游 <small id=chainName></small></h3><div class=chain id=chain><div class=skel></div><div class=skel></div></div></div>
</div></section>
<section class="card wide" data-sec="行情K线·个股"><h2>行情K线 · 个股终端 <small>MA5/10/20/60 · MACD · RSI · KDJ · 筹码成本</small></h2>
<div class=searchrow><input id=q placeholder="输入股票名称/拼音/代码，如 杭钢股份 / 600126"><button onclick=doSearch()>搜索</button></div>
<div id=suggest></div><div id=quote><div class=skel></div><div class=skel></div></div>
<div id=kTip style="min-height:24px;color:#7ee7ff;font-size:14px">触摸/移动十字线查K线 · 图表引擎 D3/ECharts/KLineChart轻量适配</div><canvas id=k width=1100 height=320 style="touch-action:pan-y"></canvas><canvas id=vol width=1100 height=90></canvas>
<div class=kpis id=indKpis></div>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px">
<div><h2 style="font-size:16px">🧮 个股方程式融合</h2><div id=stockEq></div></div>
<div><h2 style="font-size:16px">五档盘口</h2><div id=book></div></div></div></section>

<section class="card wide" data-sec="选股池"><h2>选股池 · 创业板+主板强势 <small>创业板300/301与主板强势股各半 · 不要科创688/北交/权重老登（市值≤800亿）· 方程式融合分排序</small></h2>
<div style="overflow-x:auto"><table id=poolTable><tr><td><div class=skel></div></td></tr></table></div>
<small>融合分由10模型因子加权，排名反映当前强度，不是买入信号。</small></section>

<section class=card data-sec="题材涨停"><h2>题材涨停 · 涨停强势股</h2><div id=limitup><div class=skel></div><div class=skel></div></div></section>
<section class=card data-sec="题材涨停"><h2>行业题材全景 <small>热度衰减R · 联动传染</small></h2><div id=themeAll><div class=skel></div><div class=skel></div></div></section>

<section class="card wide" data-sec="资金风向"><h2>💰 资金风向 <small id=moneyTime></small></h2><div id=moneyFlow><div class=skel></div><div class=skel></div></div></section>
<section class="card wide" data-sec="风险雷达"><h2>⚠ 风险雷达 <small id=riskTime></small></h2><div id=riskRadar><div class=skel></div><div class=skel></div></div></section>
<section class="card wide" data-sec="板块轮动"><h2>🔄 板块轮动 <small id=rotateTime></small></h2><div id=rotation><div class=skel></div><div class=skel></div></div></section>
<section class="card wide" data-sec="每日复盘"><h2>📋 每日复盘 · 明日看点 <small id=reviewTime></small></h2><div id=dailyReview><div class=skel></div><div class=skel></div></div></section>
<section class="card wide" data-sec="新股打新"><h2>🆕 新股打新 <small id=ipoTime></small></h2><div id=ipoList><div class=skel></div><div class=skel></div></div></section>
<section class="card wide" data-sec="夜盘联动"><h2>🌙 夜盘联动 <small id=nightTime></small></h2><div id=nightLink><div class=skel></div><div class=skel></div></div></section>
<section class="wide news-sec" data-sec="重要新闻"><h2>重要新闻 <small>最新在最上 · 今天叠加</small></h2><div class=news-single><div class=news-tabs><button id=tabCn class=on onclick="switchNews('cn')">国内新闻</button><button id=tabEn onclick="switchNews('en')">国外新闻</button></div><small class=ntime id=newsTime></small><div class="scrollbox news-scroll" id=newsBox><div class=scrollin id=newsList><div class=skel></div><div class=skel></div></div></div></div></section>

<section class="card third" data-sec="财经日历"><h2>财经日历 · 本周重要</h2><div id=cal><div class=skel></div><div class=skel></div></div></section>
<section class="card third" data-sec="大宗商品"><h2>大宗商品 <small id=commTime></small></h2><div id=comm><div class=skel></div><div class=skel></div></div></section>
<section class="card third" data-sec="虚拟资产"><h2>虚拟资产 <small id=cryptoTime></small></h2><div id=crypto><div class=skel></div><div class=skel></div></div><small>虚拟资产波动大，风险自担。</small></section>
<section class="card wide" data-sec="情绪周期"><h2>情绪周期 <small>涨停强势 · 情绪分 · 方程式融合</small></h2><div id=emotionCycle><div class=skel></div><div class=skel></div></div><div id=cycleEq style="margin-top:14px"></div></section>
<section class="card wide" data-sec="VIP消息"><h2>👑 VIP消息</h2><div style="line-height:1.9;font-size:16px"><p>重要消息档 <b style="color:#ffd166">168元/月</b> · 一般档 <b style="color:#7ee7ff">68元/月</b></p><p>VIP铁律：必须比普通重要新闻更重要才进——只收一手源头、重大政策、重磅数据、突发，普通新闻已有的不重复凑数，宁少勿滥；每条标等级、为什么比普通重要、影响什么。付费开通后档位内全文都能看，不再二次锁；免费只看标题和条数。公开版只显示说明，不显示VIP内容。开通请联系主人确认后发开通码；数据板块对所有人免费只读。</p><small>股市有风险，投资需谨慎。</small></div></section>
<section class="card wide" data-sec="全栈数据"><h2>全栈数据 · AKShare + OpenBB数据层 <small>接口类目 · 实时状态</small></h2><div id=fullstack><div class=skel></div><div class=skel></div></div><div id=akshare><div class=skel></div><div class=skel></div></div><div id=openbb><div class=skel></div><div class=skel></div></div></section>
<section class="card wide" data-sec="策略蒸馏"><h2>🧬 策略蒸馏 · 量化研究手册融合</h2><div style="line-height:1.9"><p>主人专属数据不公开。以下为方法框架（借鉴 QuantML 量化研究手册思路，自行整理）：</p><ol><li>认知与成本：T+1、涨跌停、印花税、冲击成本先算清</li><li>数据防泄漏：PIT时点对齐，财报只用当时可见版本，防未来函数</li><li>特征因子：量价/基本面/订单失衡，去极值标准化中性化</li><li>因子评估：IC/RankIC/ICIR、分层单调性、衰减半衰期</li><li>机器学习：Purged+Embargo交叉验证，防标签泄漏</li><li>风险组合：Barra风险、跟踪误差、换手约束</li><li>全真回测：涨跌停不可成交、停牌、成本摩擦</li><li>归因监控：Brinson/Barra归因、漂移预警、熔断</li></ol><p>检查清单：零未来函数 □ 成本齐全 □ 样本外盲测 □ 假因子排查 □</p><small>概念方法学习参考，不荐股不承诺收益。股市有风险，投资需谨慎。</small></div></section>
</main><div id=reader onclick="if(event.target==this)this.style.display='none'"><div class=box><button onclick="reader.style.display='none'">关闭 ✕</button><small id=readerMeta></small><h2 id=readerTitle></h2><div id=readerBody></div></div></div>
<footer>玑衡 JIHENG Quant 公开终端 · 数据源 AKShare数据层(新浪)/Yahoo/外媒RSS · 每15秒自动刷新 · 股市有风险，投资需谨慎</footer>
<script>
const secs=['大盘总览','行情K线·个股','选股池','情绪周期','题材涨停','资金风向','风险雷达','板块轮动','每日复盘','新股打新','夜盘联动','重要新闻','VIP消息','财经日历','大宗商品','虚拟资产','全栈数据','策略蒸馏'];
let _fs=+localStorage.getItem('jiheng-font')||16;document.documentElement.style.fontSize=_fs+'px';
function fontSize(d){_fs=Math.min(22,Math.max(13,_fs+d));document.documentElement.style.fontSize=_fs+'px';localStorage.setItem('jiheng-font',_fs)}
function showSecByName(s){let b=[...document.querySelectorAll('nav button')].find(x=>x.textContent==s);if(b)showSec(s,b)}
nav.innerHTML=secs.map((s,i)=>`<button class="${i==0?'on':''}" onclick="showSec('${s}',this)">${s}</button>`).join('');
nav.addEventListener('scroll',()=>{let f=document.getElementById('navFade');if(f)f.style.opacity=(nav.scrollLeft+nav.clientWidth>=nav.scrollWidth-8)?'0':'1'},{passive:true});
function showSec(s,btn){document.querySelectorAll('nav button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');
 document.querySelectorAll('[data-sec]').forEach(el=>el.classList.toggle('hide',el.dataset.sec!=s));window.scrollTo({top:0,behavior:'smooth'})}
document.querySelectorAll('[data-sec]').forEach(el=>el.classList.toggle('hide',el.dataset.sec!='大盘总览'));
function tickClock(){let n=new Date(),t=n.toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});clock.textContent=t;if(!window._dataTime)document.getElementById('status').textContent='北京时间 '+t;let bj=new Date(n.toLocaleString('en-US',{timeZone:'Asia/Shanghai'})),m=bj.getHours()*60+bj.getMinutes(),wd=bj.getDay();tradeState.textContent=(wd>0&&wd<6&&((m>=570&&m<=690)||(m>=780&&m<=900)))?'交易中':'休市'}tickClock();setInterval(tickClock,1000);
async function j(u){let r=await fetch(u+(u.includes('?')?'&':'?')+'_='+Date.now(),{cache:'no-store'});let d=await r.json();if(d.error)throw new Error(d.error);return d}
const cls=v=>v>=0?'up':'down',sgn=v=>(v>=0?'+':'')+v;
const pctHtml=v=>{if(v==null||isNaN(v))return '<span style="color:#7d9db8">—</span>';if(+v===0){let bj=new Date(new Date().toLocaleString('en-US',{timeZone:'Asia/Shanghai'})),m=bj.getHours()*60+bj.getMinutes(),wd=bj.getDay(),trading=wd>0&&wd<6&&m>=570&&m<=900;return '<span style="color:#7d9db8">'+(trading?'0.00%':'盘前')+'</span>'}return `<span class="${cls(v)}">${sgn(v)}%</span>`};
const eqHtml=list=>(list||[]).map(f=>`<div class=eqrow><span>${f.name}</span><div class=bar><i style="width:${f.score}%"></i></div><b>${f.score}</b></div>`).join('');
let curCode='600126',radarData=[];
function drawRadar(){let c=radar,x=c.getContext('2d');x.clearRect(0,0,420,420);
 let cx=210,cy=210,R=116;
 for(let ring=1;ring<=4;ring++){x.strokeStyle='#17507e';x.beginPath();
  for(let i=0;i<=10;i++){let a=-Math.PI/2+i/10*2*Math.PI,px=cx+Math.cos(a)*R*ring/4,py=cy+Math.sin(a)*R*ring/4;i?x.lineTo(px,py):x.moveTo(px,py)}x.stroke()}
 if(radarData.length){x.beginPath();radarData.forEach((f,i)=>{let a=-Math.PI/2+i/10*2*Math.PI,r=R*f.score/100,px=cx+Math.cos(a)*r,py=cy+Math.sin(a)*r;i?x.lineTo(px,py):x.moveTo(px,py)});
  x.closePath();x.fillStyle='#00f5a044';x.fill();x.strokeStyle='#00f5a0';x.lineWidth=2.5;x.stroke();
  x.fillStyle='#7ee7ff';x.font='17px sans-serif';x.textAlign='center';
  radarData.forEach((f,i)=>{let a=-Math.PI/2+i/10*2*Math.PI,lx=Math.max(42,Math.min(378,cx+Math.cos(a)*(R+38))),ly=Math.max(24,Math.min(404,cy+Math.sin(a)*(R+30)+6));x.fillText(f.name.slice(0,4),lx,ly)})}}
async function doSearch(){let v=q.value.trim();if(!v)return;
 if(/^\d{6}$/.test(v)){loadStock(v);return}
 suggest.innerHTML='<div class=skel></div>';
 try{let d=await j('/api/search?q='+encodeURIComponent(v));
  suggest.innerHTML=d.results.length?d.results.map(s=>`<div onclick="loadStock('${s.code}')">${s.name} <small>${s.code} · ${s.board||''}</small></div>`).join(''):'没搜到，换个名称或输6位代码';
 }catch(e){suggest.innerHTML='搜索失败，请重试'}}
q.addEventListener('keydown',e=>{if(e.key=='Enter')doSearch()});
async function loadStock(code){if(code){curCode=code;showSecByName('行情K线·个股')}suggest.innerHTML='';
 try{let d=await j('/api/stock?code='+curCode),ind=(d.eq&&d.eq.indicators)||{};
  quote.innerHTML=`<h3 style="margin:12px 0 4px">${d.name} ${d.code} <small>${d.date} ${d.time} · ${d.source}</small> <span class=eqbadge>方程融合 ${d.eq?d.eq.fusion:'—'}</span></h3><b class="${cls(d.pct)}" style="font-size:42px">${d.price}</b> <span class="${cls(d.pct)}" style="font-size:20px">${sgn(d.pct)}%</span><p>今开 ${d.open} · 最高 ${d.high} · 最低 ${d.low} · 昨收 ${d.prev} · 成交额 ${(d.amount/1e8).toFixed(2)}亿 · 成交量 ${(d.volume/10000).toFixed(0)}万手</p>`;
  indKpis.innerHTML=[['MA5',ind.ma5],['MA10',ind.ma10],['MA20',ind.ma20],['MA60',ind.ma60],
   ['MACD',ind.macd_hist],['DIF/DEA',(ind.macd_dif??'—')+'/'+(ind.macd_dea??'—')],
   ['RSI',ind.rsi],['KDJ-K',ind.kdj_k],['量比',ind.vol_ratio],['筹码成本',ind.chip_cost],
   ['获利盘%',ind.profit_ratio],['60日位置%',ind.position60],['支撑',ind.support20],['压力',ind.resist20],
   ['5日动量%',ind.mom5],['20日动量%',ind.mom20]].map(a=>`<div><b>${a[1]??'—'}</b>${a[0]}</div>`).join('');
  stockEq.innerHTML=eqHtml(d.eq&&d.eq.factors);
  book.innerHTML='<table><tr><th>档位</th><th>价</th><th>量(手)</th></tr>'+d.asks.slice().reverse().map((a,i)=>`<tr><td>卖${5-i}</td><td>${a[0]}</td><td>${(a[1]/100).toFixed(0)}</td></tr>`).join('')
   +d.bids.map((a,i)=>`<tr><td>买${i+1}</td><td>${a[0]}</td><td>${(a[1]/100).toFixed(0)}</td></tr>`).join('')+'</table>';
  draw(d.klines)}catch(e){/* keep last quote */setTimeout(()=>loadStock(),5000)}}
let _ks=[];function draw(ks){_ks=ks||[];let x=k.getContext('2d'),W=k.width,H=k.height;x.clearRect(0,0,W,H);if(!ks||!ks.length)return;
 let a=ks.slice(-120),hi=Math.max(...a.map(v=>v[3])),lo=Math.min(...a.map(v=>v[4])),step=(W-70)/a.length;
 let Y=p=>H-30-(p-lo)/((hi-lo)||1)*(H-60);
 x.strokeStyle='#102a44';for(let i=0;i<5;i++){let y=30+i*(H-60)/4;x.beginPath();x.moveTo(50,y);x.lineTo(W-10,y);x.stroke();
  x.fillStyle='#8fb8d8';x.font='15px sans-serif';x.fillText((hi-(hi-lo)*i/4).toFixed(2),2,y+5)}
 a.forEach((v,i)=>{let px=55+i*step;x.strokeStyle=x.fillStyle=v[2]>=v[1]?'#ff3860':'#00e676';
  x.beginPath();x.moveTo(px,Y(v[3]));x.lineTo(px,Y(v[4]));x.stroke();
  x.fillRect(px-step*0.32,Math.min(Y(v[1]),Y(v[2])),step*0.64,Math.max(2,Math.abs(Y(v[1])-Y(v[2]))))});
 [[5,'#ffd166',3],[10,'#00d9f5',1.6],[20,'#c084fc',1.6],[60,'#fb923c',1.6]].forEach(([n,col,w])=>{
  x.strokeStyle=col;x.lineWidth=w;x.beginPath();let started=false;
  a.forEach((v,i)=>{if(i<n-1)return;let ma=a.slice(i-n+1,i+1).reduce((s,z)=>s+z[2],0)/n;
   let px=55+i*step;started?x.lineTo(px,Y(ma)):x.moveTo(px,Y(ma));started=true});x.stroke()});
 x.font='bold 16px sans-serif';[['MA5','#ffd166'],['MA10','#00d9f5'],['MA20','#c084fc'],['MA60','#fb923c']].forEach((t,i)=>{x.fillStyle=t[1];x.fillText(t[0],60+i*70,20)});
 let vx=vol.getContext('2d');vx.clearRect(0,0,vol.width,vol.height);
 let vmax=Math.max(...a.map(v=>v[5]))||1;
 a.forEach((v,i)=>{let px=55+i*step,h=v[5]/vmax*70;vx.fillStyle=v[2]>=v[1]?'#ff386088':'#00e67688';vx.fillRect(px-step*0.32,85-h,step*0.64,h)});
 vx.fillStyle='#8fb8d8';vx.font='14px sans-serif';vx.fillText('成交量',55,14)}

k.addEventListener('pointermove',e=>{if(!_ks.length)return;let r=k.getBoundingClientRect(),a=_ks.slice(-120),i=Math.max(0,Math.min(a.length-1,Math.round(((e.clientX-r.left)/r.width*1100-55)/((1100-70)/a.length))));let v=a[i];kTip.innerHTML=`${v[0]} 开${v[1]} 收<b class="${v[2]>=v[1]?'up':'down'}">${v[2]}</b> 高${v[3]} 低${v[4]} 量${(v[5]/10000).toFixed(0)}万手`;draw(_ks);let x=k.getContext('2d'),px=55+i*(1030/a.length);x.strokeStyle='#7ee7ff';x.setLineDash([5,5]);x.beginPath();x.moveTo(px,25);x.lineTo(px,300);x.stroke();x.setLineDash([])});
let _newsStore={cn:[],en:[]},_newsSide='cn',_seenNews=new Set(),_newsFirst=true;
const esc=t=>String(t||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function openNews(side,i){let n=_newsStore[side][i];if(!n)return;const meta='来源：'+(n.source||'未知来源')+'　·　'+(n.time&&n.time.length>5?n.time:'今日')+(n.grade?'　·　'+n.grade:'');readerMeta.textContent=meta;readerTitle.textContent=n.title;reader.style.display='block';reader.scrollTop=0;
 const fallback=(n.content&&n.content.trim()&&n.content.trim()!==n.title.trim())?n.content.trim():'';
 if(n.body){readerMeta.textContent=meta+'　·　'+(n.body_note||'正文');readerBody.textContent=n.body;return}
 if(!n.url){readerBody.textContent=fallback?('【快讯全文】\n\n'+fallback):'暂无原文链接，来源：'+(n.source||'未知来源');return}
 readerBody.textContent='正在抓取原文正文…';
 try{let r=await fetch('/api/article?url='+encodeURIComponent(n.url));let d=await r.json();
  if(d.kind==='full'&&d.body){readerMeta.textContent=meta+'　·　'+(d.note||'原文正文');readerBody.textContent=d.body}
  else if(d.kind==='flash'&&fallback){readerMeta.textContent=meta+'　·　快讯全文';readerBody.textContent=fallback}
  else if(fallback&&fallback.length>=(d.body||'').length){readerMeta.textContent=meta+'　·　'+(d.note||'公开摘要');readerBody.textContent=fallback}
  else if(d.body){readerMeta.textContent=meta+'　·　'+(d.note||'公开摘要');readerBody.textContent=d.body}
  else{readerMeta.textContent=meta;readerBody.textContent=(d.note||'原文正文抓不到')+'。来源：'+(n.source||'未知来源')+'，不编造正文。'}
 }catch(e){readerBody.textContent=fallback?('【公开摘要】\n\n'+fallback):'原文抓取失败，来源：'+(n.source||'未知来源')}}

function newsHtml(list,side){
  let today=new Date(Date.now()+8*3600e3).toISOString().slice(5,10);
  let rows=list.map((n,i)=>{
    let isNew=!_newsFirst&&!_seenNews.has(side+'|'+n.title);
    let tm=n.time&&n.time.length>5?esc(n.time):'今日热榜（发布时间未知）';
    return `<div class=newsitem onclick="openNews('${side}',${i})"><span class="nnum${i<3?' hot':''}">${i+1}</span><div class=nmain><b>${isNew?'<span class=newbadge>新</span>':''}${esc(n.title)}</b><div class=nmeta><span class=src>${esc(n.source||'未知来源')}</span> · ${tm}　<span class="grade g${n.level||1}">${esc(n.grade||'')}</span></div></div></div>`}).join('');
  let todayCount=list.filter(n=>String(n.time||'').length>5&&String(n.time).startsWith(today)).length;
  return '<div class=timeline>'+rows+'</div><div class=news-end>— 已到底 · 今日共 '+todayCount+' 条（本栏共 '+list.length+' 条）—<br><small>最新消息在最上面，新到的会标「新」</small></div>';
}
function renderNews(keepScroll){
  const box=document.getElementById('newsBox'),el=document.getElementById('newsList');
  if(!box||!el)return;
  const top=keepScroll?box.scrollTop:0;
  el.innerHTML=newsHtml(_newsStore[_newsSide]||[],_newsSide);
  box.scrollTop=top;
  ['cn','en'].forEach(sd=>(_newsStore[sd]||[]).forEach(n=>_seenNews.add(sd+'|'+n.title)));
  _newsFirst=false;
}
function switchNews(side){
  _newsSide=side;
  document.getElementById('tabCn').classList.toggle('on',side==='cn');
  document.getElementById('tabEn').classList.toggle('on',side==='en');
  renderNews(false);
  const box=document.getElementById('newsBox');if(box)box.scrollTop=0;
}
(function(){
  const box=document.getElementById('newsBox');if(!box)return;
  let active=0,startY=0,startTop=0,moved=false,suppressUntil=0,resumeAt=Date.now()+4000,bottomPauseUntil=0,lastT=performance.now();
  const begin=y=>{active++;resumeAt=Infinity;startY=y;startTop=box.scrollTop;moved=false};
  const move=y=>{if(active&&Math.abs(y-startY)>8)moved=true};
  const end=()=>{active=Math.max(0,active-1);if(moved||Math.abs(box.scrollTop-startTop)>8)suppressUntil=Date.now()+500;if(!active)resumeAt=Date.now()+3000};
  box.addEventListener('pointerdown',e=>begin(e.clientY),{passive:true});
  box.addEventListener('pointermove',e=>move(e.clientY),{passive:true});
  ['pointerup','pointercancel'].forEach(ev=>box.addEventListener(ev,end,{passive:true}));
  box.addEventListener('touchstart',e=>{if(e.touches[0])begin(e.touches[0].clientY)},{passive:true});
  box.addEventListener('touchmove',e=>{if(e.touches[0])move(e.touches[0].clientY)},{passive:true});
  ['touchend','touchcancel'].forEach(ev=>box.addEventListener(ev,end,{passive:true}));
  box.addEventListener('wheel',()=>{resumeAt=Date.now()+3000},{passive:true});
  box.addEventListener('scroll',()=>{if(!active&&Date.now()<resumeAt)resumeAt=Date.now()+2500},{passive:true});
  box.addEventListener('click',e=>{if(Date.now()<suppressUntil){e.preventDefault();e.stopPropagation()}},true);
  (function tick(t){
    const dt=Math.min(50,t-lastT);lastT=t;
    if(!document.hidden&&box.offsetParent!==null&&!active&&Date.now()>=resumeAt){
      const max=box.scrollHeight-box.clientHeight;
      if(max>10){
        if(box.scrollTop>=max-2){
          if(!bottomPauseUntil)bottomPauseUntil=Date.now()+4000;
          else if(Date.now()>=bottomPauseUntil){box.scrollTop=0;bottomPauseUntil=0;resumeAt=Date.now()+4000}
        }else{bottomPauseUntil=0;box.scrollTop+=24*dt/1000}
      }
    }
    requestAnimationFrame(tick);
  })(performance.now());
})();
let _bootDone=false,_bootMsgs=['正在连接实时行情…','拉取指数与题材…','整理资金风向与龙虎榜…','加载风险雷达与重要新闻…'],_bootMi=0;
let _bootMsgTimer=setInterval(()=>{let e=document.getElementById('bootMsg');if(e&&!_bootDone)e.textContent=_bootMsgs[++_bootMi%_bootMsgs.length]},4000);
let _bootTimer=setTimeout(()=>{let t=document.getElementById('bootTip');if(t)t.textContent='行情还在路上，已先打开页面，可下拉或刷新重试';setTimeout(hideBoot,1800)},25000);
function hideBoot(){if(_bootDone)return;_bootDone=true;clearTimeout(_bootTimer);clearInterval(_bootMsgTimer);let b=document.getElementById('boot');if(b){b.classList.add('done');setTimeout(()=>b.remove(),700)}}
let _loading=false,_newsHash='';function renderBoard(d){try{
 status.textContent='北京时间 '+d.updated;
 window._dataTime=true;hideBoot();
 try{let _sh=(d.indices||[]).find(i=>/上证/.test(i.name||''))||(d.indices||[])[0],_cy=(d.indices||[]).find(i=>/创业板/.test(i.name||''))||(d.indices||[])[2];
  const setIdx=(id,subId,it)=>{let b=document.getElementById(id),s=document.getElementById(subId);if(!b)return;if(!it||it.pct==null){b.textContent='—';b.className='hero-num flat';if(s)s.textContent='暂无数据';return}if(+it.pct===0){b.textContent='盘前';b.className='hero-num flat'}else{b.textContent=sgn(it.pct)+'%';b.className='hero-num '+cls(it.pct)}if(s)s.textContent=(it.price??'—')+' 点'+(it.date?' · '+String(it.date).slice(5):'')+(it.time?' '+String(it.time).slice(0,5):'')};
  setIdx('heroSh','heroShSub',_sh);setIdx('heroCy','heroCySub',_cy);
  let _em=document.getElementById('heroEmo');if(_em)_em.textContent=(d.emotion&&d.emotion.score!=null)?d.emotion.score:'—';
  let _es=document.getElementById('heroEmoSub');if(_es)_es.textContent=(d.emotion&&d.emotion.note)?String(d.emotion.note).slice(0,18):'情绪温度';
  let _lm=document.getElementById('heroLimit');if(_lm)_lm.textContent=(d.emotion&&d.emotion.limitUp!=null)?d.emotion.limitUp+'只':'—';
  let _ls=document.getElementById('heroLimitSub');if(_ls)_ls.textContent='异动入池 '+((d.pool||[]).length)+'只';
  let _ht=document.getElementById('heroTime');if(_ht)_ht.textContent='数据 '+d.updated+' 北京时间';}catch(e){}

 [commTime,cryptoTime].forEach(e=>e.textContent='更新 '+d.updated);newsTime.textContent='更新 北京时间 '+d.updated+' · 最新在最上';
 radarData=d.market_eq||[];drawRadar();marketEq.innerHTML=eqHtml(radarData);
 themes.innerHTML=(d.themes||[]).slice(0,3).map((t,i)=>`<div class=theme onclick="loadStock('${t.leader_code}')"><span style="color:#ffd166;font-weight:700">TOP ${i+1}</span> <span class="${cls(t.pct)}">${sgn(t.pct)}%</span><h3>${t.name}</h3><small>${t.count}只成分 · 成交额 ${(t.amount/1e8).toFixed(1)}亿</small><p>核心股 <b>${t.leader}</b> ${t.leader_code} <span class="${cls(t.leader_pct)}">${sgn(t.leader_pct)}%</span></p><small>热度衰减R ${t.decay_r??'—'} · 联动传染 ${t.contagion??'—'}</small></div>`).join('')||'';
 themeAll.innerHTML='<small>数据 '+(d.freshness?d.freshness.themes:d.updated)+' 北京时间</small><table><tr><th>行业</th><th>涨幅</th><th>衰减R</th><th>传染</th><th>领涨</th></tr>'+(d.themes||[]).map(t=>`<tr class=click onclick="loadStock('${t.leader_code}')"><td>${t.name}</td><td class="${cls(t.pct)}">${sgn(t.pct)}%</td><td>${t.decay_r??'—'}</td><td>${t.contagion??'—'}</td><td>${t.leader}</td></tr>`).join('')+'</table>';
 emotion.innerHTML=`<div class=bar style="height:14px"><i style="width:${d.emotion.score}%"></i></div><p>情绪分 <b style="font-size:30px;color:#00f5a0">${d.emotion.score}</b> · 涨停强势 ${d.emotion.limitUp}只 · <small>${d.emotion.note}</small></p>`;
 emotionCycle.innerHTML=emotion.innerHTML+`<p>涨停强势 ${d.emotion.limitUp}只 · 异动入池 ${d.pool.length}只 · 最强题材 ${d.themes[0]?d.themes[0].name+' '+sgn(d.themes[0].pct)+'%':'—'} · 数据 ${d.updated} 北京时间</p>`;cycleEq.innerHTML=eqHtml(radarData);
 fullstack.innerHTML='<table><tr><th>数据</th><th>条数/状态</th><th>更新(北京)</th></tr>'+[['指数',d.indices.length],['题材行业',(d.themes||[]).length],['选股池',d.pool.length],['涨停强势',d.limitup.length],['国内新闻',d.news_cn.length],['国外新闻',d.news_en.length],['财经日历',d.calendar.length],['大宗商品',d.commodities.length],['虚拟资产',d.crypto.length],['AKShare ETF排行',(d.akshare?.etf||[]).length],['AKShare 可转债',(d.akshare?.cb||[]).length],['AKShare 沪深300成分',(d.akshare?.hs300||[]).length],['AKShare 地域板块',(d.akshare?.area||[]).length]].map(a=>`<tr><td>${a[0]}</td><td>${a[1]}</td><td>${d.updated}</td></tr>`).join('')+'</table><small>数据源：AKShare数据层(新浪公开源适配) + Yahoo K线/大宗/虚拟币 + 外媒RSS，公开免密钥，实时刷新。</small>';
 try{let ak=d.akshare||{};let akTbl=(t,rows)=>`<div class=panel><h3>${t}</h3><table>`+(rows||[]).slice(0,8).map(r=>`<tr><td><b>${r.name}</b> <small>${r.code||r.leader||''}</small></td><td class="${cls(r.pct)}">${sgn(r.pct)}%</td><td>${r.price??''}</td></tr>`).join('')+'</table></div>';
 akshare.innerHTML='<h2 style="font-size:17px;margin-top:16px">📚 AKShare 接口数据 <small>'+(ak.source||'')+' · '+(ak.updated||d.updated)+'</small></h2><div class=cockpit>'
 +akTbl('ETF实时排行 fund_etf_spot',ak.etf)+akTbl('可转债排行 bond_cb_spot',ak.cb)
 +akTbl('沪深300成分 index_stock_cons',ak.hs300)+akTbl('地域板块 stock_board_area',ak.area)+'</div>'
 +'<details style="margin-top:12px"><summary style="cursor:pointer;color:#7ee7ff">AKShare 接口目录(已接入/待备用源)</summary><table><tr><th>接口</th><th>类目</th><th>说明</th><th>状态</th></tr>'
 +(ak.catalog||[]).map(c=>`<tr><td>${c.interface}</td><td>${c.category}</td><td style="text-align:left">${c.desc}</td><td>${c.status}</td></tr>`).join('')+'</table></details>';}catch(e){}
 try{let ob=d.openbb||{};let obTbl=(t,rows)=>`<div class=panel><h3>${t}</h3><table>`+(rows||[]).map(r=>`<tr><td><b>${r.name}</b></td><td class="${cls(r.pct)}">${sgn(r.pct)}%</td><td>${r.price??'—'}</td></tr>`).join('')+'</table></div>';
 openbb.innerHTML='<h2 style="font-size:17px;margin-top:16px">🌐 OpenBB 全球数据 <small>'+(ob.source||'')+' · '+(ob.updated||d.updated)+'</small></h2><div class=cockpit>'
 +obTbl('全球指数 obb.index',ob.global_index)+obTbl('美股大盘股 obb.equity',ob.us_equity)+obTbl('外汇 obb.currency',ob.forex)+'</div>'
 +'<details style="margin-top:12px"><summary style="cursor:pointer;color:#7ee7ff">OpenBB 接口目录(已接入/需密钥)</summary><table><tr><th>接口</th><th>类目</th><th>说明</th><th>状态</th></tr>'
 +(ob.catalog||[]).map(c=>`<tr><td>${c.interface}</td><td>${c.category}</td><td style="text-align:left">${c.desc}</td><td>${c.status}</td></tr>`).join('')+'</table></details>';}catch(e){}
 try{let ck=d.cockpit||{};cockpitTop.innerHTML='<h2 style="font-size:17px;margin-top:16px">🧭 市场驾驶舱 · 美债曲线与产业链全景 <small>'+(ck.source||'')+' · '+(ck.updated||'')+'</small></h2>'
 +'<div class=cockpit><div class=panel><h3>美债收益率 / VIX / 美元</h3><table>'+(ck.yields||[]).map(r=>`<tr><td><b>${r.name}</b></td><td>${r.price??'—'}${r.unit||''}</td><td class="${cls(r.pct)}">${sgn(r.pct)}%</td></tr>`).join('')+`</table><small>10年-5年利差 ${ck.spread_10y5y??'—'}%（曲线陡峭度）</small></div>`
 +(ck.chains||[]).map(ch=>`<div class=panel><h3>⛓️ ${ch.name} ${pctHtml(ch.avg_pct)}</h3>`+ch.layers.map(l=>`<div><small>${l.layer}</small> `+l.stocks.map(x=>`<span class=click onclick="loadStock('${x.code}')"><b>${x.name}</b> ${pctHtml(x.pct)}</span>`).join(' · ')+'</div>').join('')+'</div>').join('')+'</div>';}catch(e){}
 indices.innerHTML=d.indices.map((i,n)=>`<div>${i.name}<br><b class="${cls(i.pct)}" style="font-size:24px">${i.price}</b> <span class="${cls(i.pct)}">${sgn(i.pct)}%</span><canvas class=spark id=sp${n} width=320 height=48></canvas><small>${i.date||''} ${i.time||''} · 成交额 ${(i.amount/1e8).toFixed(0)}亿</small></div>`).join('');
 d.indices.forEach((it,n)=>{let c=document.getElementById('sp'+n);if(!c||!it.spark||it.spark.length<2)return;let x=c.getContext('2d'),a=it.spark,hi=Math.max(...a),lo=Math.min(...a);x.strokeStyle=it.pct>=0?'#ff3860':'#00e676';x.lineWidth=2;x.beginPath();a.forEach((v,i)=>{let px=i/(a.length-1)*314+3,py=43-(v-lo)/((hi-lo)||1)*38;i?x.lineTo(px,py):x.moveTo(px,py)});x.stroke()});
 poolTable.innerHTML='<tr><th>股票</th><th>方程融合</th><th>涨幅</th><th>现价</th><th>成交额</th><th>换手</th><th>量比</th><th>RSI</th><th>市盈率</th><th>市值(亿)</th></tr>'
  +d.pool.map(s=>`<tr class=click onclick="loadStock('${s.code}')"><td><b>${s.name}</b><br><small>${s.code} · ${s.board||''}</small></td><td><span class=eqbadge>${s.eq??'—'}</span></td><td class=up>${sgn(s.pct)}%</td><td>${s.price}</td><td>${(s.amount/1e8).toFixed(1)}亿</td><td>${s.turnover}%</td><td>${s.ind?s.ind.vol_ratio:'—'}</td><td>${s.ind?s.ind.rsi:'—'}</td><td>${s.per?s.per.toFixed(1):'—'}</td><td>${s.mktcap?(s.mktcap/10000).toFixed(0):'—'}</td></tr>`).join('');
 limitup.innerHTML='<small>数据 '+(d.freshness?d.freshness.limitup:d.updated)+' 北京时间</small><table><tr><th>股票</th><th>涨幅</th><th>现价</th><th>换手</th><th>成交额</th></tr>'+d.limitup.map(s=>`<tr class=click onclick="loadStock('${s.code}')"><td><b>${s.name}</b> <small>${s.code}</small></td><td class=up>${sgn(s.pct)}%</td><td>${s.price}</td><td>${s.turnover}%</td><td>${(s.amount/1e8).toFixed(1)}亿</td></tr>`).join('')+'</table>';
 let _nh=(d.news_cn.length+'|'+(d.news_cn[0]?.title||'')+'|'+d.news_en.length+'|'+(d.news_en[0]?.title||''));if(_nh!=_newsHash){let _first=!_newsHash;_newsHash=_nh;_newsStore={cn:d.news_cn,en:d.news_en};renderNews(!_first)}
 cal.innerHTML='<table><tr><th>事件</th><th>公布时间(北京)</th><th>重要</th><th>公布/预期/前值</th></tr>'+[...d.calendar].slice(-24).reverse().map(e=>`<tr><td>${e.country} ${esc(e.title)}</td><td>${e.bj_date||e.date} ${e.bj_time||e.time}</td><td>${e.impact}</td><td>${e.actual?'<b style="color:#00f5a0">'+esc(e.actual)+'</b>':'待公布'} / ${esc(e.forecast||'—')} / ${esc(e.previous||'—')}</td></tr>`).join('')+'</table><small>含本周历史记录，公布值留档可查</small>';
 try{let _todayBj=new Date(Date.now()+8*3600e3).toISOString().slice(0,10);
  // 数据条常显：只滚动当天已公布；当天没有则静态显示今日暂无，不拿往日凑
  let ev=(d.calendar||[]).filter(e=>(e.impact=='高'||/CPI|Non-Farm|FOMC|Federal Funds|LPR|GDP|PCE|Unemployment|议息|非农|PMI|Retail Sales/i.test(e.title))&&e.bj_date==_todayBj&&e.actual&&String(e.actual).trim());
  let _nt=document.getElementById('newsTicker'),_nti=document.getElementById('newsTickerIn');_nt.style.display='flex';
  if(ev.length){_nti.style.animation='';_nti.innerHTML=(ev.map(e=>{let dir='';if(e.forecast){let x=parseFloat(e.actual),f=parseFloat(e.forecast);if(!isNaN(x)&&!isNaN(f))dir=x>f?' <span style="color:#ff3860">超预期</span>':x<f?' <span style="color:#00e676">不及预期</span>':' <span>符合预期</span>'}
    return `📢 今日已公布 <b>${esc(e.country)} ${esc(e.title)}</b> 北京时间 ${e.bj_time} · 公布值 <b style="color:#00f5a0">${esc(e.actual)}</b>${e.forecast?' · 预期 '+esc(e.forecast):''}${e.previous?' · 前值 '+esc(e.previous):''}${dir}`}).join('　　｜　　')+'　　｜　　').repeat(2)}
  else{_nti.style.animation='none';_nti.textContent='今日暂无重要数据公布'}}
 catch(e){let _nt=document.getElementById('newsTicker');if(_nt)_nt.style.display='flex'}
 comm.innerHTML=assetHtml(d.commodities);crypto.innerHTML=assetHtml(d.crypto);

 try{let mf=d.money_flow||{};moneyTime.textContent='更新 北京时间 '+d.updated;
  let etf=(d.akshare?.etf||[]).slice(0,6);
  moneyFlow.innerHTML='<div class=cockpit>'
  +'<div class=panel><h3>互联互通资金</h3>'+(mf.south?`<p>南向净买入 <b class="${cls(mf.south.total)}" style="font-size:24px">${sgn(mf.south.total)}亿</b><br><small>沪股通南向 ${sgn(mf.south.sh)}亿 · 深股通南向 ${sgn(mf.south.sz)}亿 · ${mf.south.date||''}</small></p>`:'<p>南向/北向净买额盘后公布</p>')
  +(mf.north?`<p>北向净买入 <b class="${cls(mf.north.total)}">${sgn(mf.north.total)}亿</b></p>`:`<p><small>${mf.north_note||'北向数据暂无'}</small></p>`)
  +`<p>主力净流入估算 <b class="${cls(d.main_inflow_est)}" style="font-size:22px">${sgn(d.main_inflow_est)}亿</b><br><small>选股池成交额方向估算，非官方主力数据</small></p></div>`
  +'<div class=panel><h3>融资融券</h3>'+(mf.margin?`<table><tr><td>融资余额</td><td><b>${mf.margin.rzye}亿</b></td></tr><tr><td>融资买入</td><td>${mf.margin.rzmre}亿</td></tr><tr><td>融资偿还</td><td>${mf.margin.rzche}亿</td></tr>${mf.margin.rzjme!=null?`<tr><td>融资净买入</td><td class="${cls(mf.margin.rzjme)}"><b>${sgn(mf.margin.rzjme)}亿</b></td></tr>`:''}</table><small>数据日 ${mf.margin.date}（盘后公布）</small>`:'<p>融资数据暂无</p>')+'</div>'
  +'<div class=panel><h3>ETF风向（涨幅前列）</h3>'+(etf.length?'<table>'+etf.map(r=>`<tr class=click onclick="loadStock('${r.code}')"><td><b>${r.name}</b> <small>${r.code||''}</small></td><td class="${cls(r.pct)}">${sgn(r.pct)}%</td></tr>`).join('')+'</table><small>ETF申赎份额待接入，先看价格风向</small>':'<p>ETF数据暂无</p>')+'</div>'
  +'<div class="panel w2"><h3>龙虎榜净买入/净卖出 '+(mf.lhb_date||'')+'</h3>'+((mf.lhb||[]).length?'<div style="overflow-x:auto"><table><tr><th>股票</th><th>涨幅</th><th>净买入(亿)</th><th>上榜原因</th></tr>'+mf.lhb.map(r=>`<tr class=click onclick="loadStock('${r.code}')"><td><b>${r.name}</b> <small>${r.code}</small></td><td class="${cls(r.pct)}">${sgn(r.pct)}%</td><td class="${cls(r.net)}"><b>${sgn(r.net)}</b></td><td style="text-align:left"><small>${esc(r.reason||'')}</small></td></tr>`).join('')+'</table></div>':'<p>龙虎榜暂无（盘后公布）</p>')+'</div>'
  +'<div class="panel w2" style="grid-column:span 4"><h3>🏆 龙虎榜名游资席位榜 '+((mf.seats||{}).date||'')+'</h3>'+(((mf.seats||{}).rows||[]).length?'<div style="overflow-x:auto"><table><tr><th>营业部席位</th><th>买入(亿)</th><th>卖出(亿)</th><th>净额(亿)</th><th>上榜股</th></tr>'+mf.seats.rows.map(r=>`<tr><td style="text-align:left"><b>${esc(r.dept)}</b>${r.alias?`<br><small style="color:#ffb020">${esc(r.alias)}</small>`:''}</td><td>${r.buy}</td><td>${r.sell}</td><td class="${cls(r.net)}"><b>${sgn(r.net)}</b></td><td style="text-align:left">${r.stocks.map(x=>`<span style="cursor:pointer" onclick="loadStock('${x.code}')">${esc(x.name)} <span class="${cls(x.net)}">${sgn(x.net)}亿</span></span>`).join('<br>')}</td></tr>`).join('')+'</table></div><small>席位别名为市场归纳/传闻，非官方确认，不代表本人操作；净额为当日龙虎榜公开席位明细聚合。</small>':'<p>席位数据暂无（盘后公布）</p>')+'</div>'
  +'</div><small>钱去哪：南向/融资看杠杆与跨境方向，龙虎榜看游资机构净买，ETF与主力估算看板块风向。来源 '+(mf.source||'')+'</small>';}catch(e){}
 try{let rk=d.risk||{};riskTime.textContent='更新 北京时间 '+d.updated;
  let lv=l=>l=='高'?'#ff3860':l=='中'?'#ffb020':'#7d9db8';
  let stPool=(d.pool||[]).concat(d.limitup||[]).filter(x=>/ST|退/.test(x.name||''));
  let warnNews=(d.news_cn||[]).filter(n=>/减持|问询函|立案|处罚|监管|退市|ST/.test(n.title)).slice(0,6);
  riskRadar.innerHTML='<div class=cockpit>'
  +'<div class="panel w2"><h3>限售解禁（未来14天·市值前列）</h3>'+((rk.lift||[]).length?'<div style="overflow-x:auto"><table><tr><th>股票</th><th>解禁日</th><th>解禁市值(亿)</th><th>占流通</th><th>风险</th></tr>'+rk.lift.map(r=>`<tr class=click onclick="loadStock('${r.code}')"><td><b>${r.name}</b> <small>${r.code}</small><br><small>${esc(r.type||'')}</small></td><td>${r.date}</td><td><b>${r.cap}</b></td><td>${r.ratio}%</td><td style="color:${lv(r.level)}"><b>${r.level}</b></td></tr>`).join('')+'</table></div>':'<p>解禁数据暂无</p>')+'</div>'
  +'<div class="panel w2"><h3>业绩预警（预亏/预减）</h3>'+((rk.predict||[]).length?'<div style="overflow-x:auto"><table><tr><th>股票</th><th>类型</th><th>净利变动</th><th>公告日</th><th>风险</th></tr>'+rk.predict.map(r=>`<tr class=click onclick="loadStock('${r.code}')"><td><b>${r.name}</b> <small>${r.code}</small></td><td>${esc(r.type)}</td><td>${r.amp&&r.amp[0]!=null?sgn(r.amp[0])+'% ~ '+sgn(r.amp[1])+'%':'—'}</td><td>${r.date}</td><td style="color:${lv(r.level)}"><b>${r.level}</b></td></tr>`).join('')+'</table></div>':'<p>近期无预亏/预减公告或数据暂无</p>')+'</div>'
  +'<div class=panel><h3>ST/退市异动</h3>'+(stPool.length?stPool.map(x=>`<div style="padding:6px 0;border-bottom:1px solid #102a4433;cursor:pointer" onclick="loadStock('${x.code}')"><b style="color:#ff3860">${x.name}</b> <small>${x.code}</small> <span class="${cls(x.pct)}">${sgn(x.pct)}%</span></div>`).join(''):'<p>异动池暂无ST股</p>')+'<small>ST全名单源待接入，此处只列异动样本</small></div>'
  +'<div class=panel><h3>减持/监管异动（新闻监测）</h3>'+(warnNews.length?warnNews.map(n=>`<div style="padding:6px 0;border-bottom:1px solid #102a4433"><small>${esc(n.time)} · ${esc(n.source)}</small><br>${esc(n.title)}</div>`).join(''):'<p>今日新闻未见减持/问询/立案类条目</p>')+'</div>'
  +'</div><small>避坑清单不构成投资建议，解禁/业绩以公司公告为准。来源 '+(rk.source||'')+'</small>';}catch(e){}

 try{rotateTime.textContent='更新 北京时间 '+d.updated;let th=[...(d.themes||[])];
  let strong=th.slice(0,8),weak=[...th].sort((a,b)=>a.pct-b.pct).slice(0,5);
  let tbl=(rows,t)=>`<div class="panel w2"><h3>${t}</h3><div style="overflow-x:auto"><table><tr><th>板块</th><th>涨幅</th><th>成交额</th><th>热度衰减R</th><th>联动传染</th><th>领涨核心股</th></tr>`+rows.map(x=>`<tr class=click onclick="loadStock('${x.leader_code}')"><td><b>${x.name}</b><br><small>${x.count}只成分</small></td><td class="${cls(x.pct)}"><b>${sgn(x.pct)}%</b></td><td>${(x.amount/1e8).toFixed(1)}亿</td><td>${x.decay_r??'—'}</td><td>${x.contagion??'—'}</td><td>${x.leader} <span class="${cls(x.leader_pct)}">${sgn(x.leader_pct)}%</span></td></tr>`).join('')+'</table></div></div>';
  rotation.innerHTML=th.length?'<div class=cockpit>'+tbl(strong,'🔥 强势轮动（资金在进）')+tbl(weak,'🧊 弱势回避（资金在出）')+'</div><small>衰减R越高热度越易退潮，传染分越高越易扩散到同题材；轮动只看数据不荐股。行业数据 '+(d.freshness?d.freshness.themes:'')+'</small>':'<p>板块数据暂无</p>';}catch(e){}
 try{reviewTime.textContent='更新 北京时间 '+d.updated;
  let idx=d.indices||[],sh=idx[0]||{},top=(d.themes||[])[0]||{},mf=d.money_flow||{},rk=d.risk||{};
  let heavy=(d.news_cn||[]).filter(n=>n.level>=3).slice(0,3);
  let tomorrow=(d.calendar||[]).slice(0,5);
  let liftTom=(rk.lift||[]).slice(0,3),ipoSoon=((d.ipo||{}).rows||[]).slice(0,3);
  dailyReview.innerHTML='<div class=cockpit>'
  +`<div class="panel w2"><h3>今日盘面</h3><p style="line-height:2">上证 <b class="${cls(sh.pct||0)}">${sh.price??'—'}（${sgn(sh.pct||0)}%）</b> · 情绪分 <b style="color:#00f5a0">${d.emotion.score}</b> · 涨停强势 <b>${d.emotion.limitUp}只</b> · 异动入池 ${d.pool.length}只<br>主线题材 <b>${top.name||'—'}</b> <span class="${cls(top.pct||0)}">${sgn(top.pct||0)}%</span>，核心股 ${top.leader||'—'}<br>主力净流入估算 <b class="${cls(d.main_inflow_est)}">${sgn(d.main_inflow_est)}亿</b>（成交额方向估算）${mf.margin?` · 融资余额 ${mf.margin.rzye}亿（${mf.margin.date}）`:''}${mf.lhb&&mf.lhb[0]?`<br>龙虎榜净买居首 ${mf.lhb[0].name} ${sgn(mf.lhb[0].net)}亿`:''}</p></div>`
  +'<div class="panel w2"><h3>明日看点</h3><div style="line-height:2">'
  +(tomorrow.length?tomorrow.map(e=>`📅 ${e.date} ${e.time} ${e.country} ${esc(e.title)}（重要性${e.impact}）`).join('<br>'):'📅 财经日历暂无临近事件')
  +(ipoSoon.length?'<br>'+ipoSoon.map(r=>`🆕 新股申购 ${r.apply_date} ${r.name}（${r.apply_code}）`).join('<br>'):'')
  +(liftTom.length?'<br>'+liftTom.map(r=>`⚠ 解禁 ${r.date} ${r.name} ${r.cap}亿`).join('<br>'):'')
  +(top.name?`<br>🔥 主线持续性：${top.name} 衰减R ${top.decay_r??'—'}，高位分歧时看核心股 ${top.leader} 承接`:'')
  +'</div></div>'
  +'<div class="panel w2"><h3>今日重磅（★★★）</h3>'+(heavy.length?heavy.map(n=>`<div style="padding:8px 0;border-bottom:1px solid #102a4433"><span class="grade g3">★★★ 重磅</span> ${esc(n.title)}<br><small>${esc(n.time)} · ${esc(n.source)}</small></div>`).join(''):'<p>今日暂无★★★重磅条目</p>')+'</div>'
  +'</div><small>自动复盘由当日真实数据生成，明日看点为日历/解禁/申购等公开信息，不构成投资建议。</small>';}catch(e){}
 try{let ip=d.ipo||{};ipoTime.textContent='更新 北京时间 '+d.updated;
  ipoList.innerHTML=(ip.rows||[]).length?'<div style="overflow-x:auto"><table><tr><th>新股</th><th>申购日</th><th>发行价</th><th>发行市盈率/行业</th><th>申购上限</th><th>中签公布/缴款</th><th>上市日</th></tr>'
  +ip.rows.map(r=>`<tr><td><b>${r.name}</b> <small>${r.code}</small><br><small>申购代码 ${r.apply_code} · ${esc(r.market)}</small><br><small>${esc(r.business||'')}</small></td><td><b>${r.apply_date}</b></td><td>${r.price??'待定'}</td><td>${r.pe??'待定'} / ${r.industry_pe??'—'}</td><td>${r.upper?r.upper+'股':'—'}</td><td>${r.ballot_date||'—'} / ${r.pay_date||'—'}</td><td>${r.listing_date}</td></tr>`).join('')
  +'</table></div><small>打新有破发风险，发行价未定标待定。来源 '+(ip.source||'')+'</small>':'<p>近期新股申购数据暂无</p>';}catch(e){}
 try{let nt=d.night||{};nightTime.textContent='更新 北京时间 '+d.updated;
  nightLink.innerHTML=(nt.rows||[]).length?'<div class=cockpit>'+nt.rows.map(r=>`<div class=panel style="min-height:120px"><h3>${r.name}</h3><b class="${cls(r.pct)}" style="font-size:26px">${r.price??'暂无'}</b> <span class="${cls(r.pct)}">${r.price!=null?sgn(r.pct)+'%':''}</span><br><small>${r.unit||''} · ${r.data_time||'数据暂无'}</small></div>`).join('')+'</div><small>'+esc(nt.note||'')+' 美股/港股走强走弱只作联动参考，A股开盘还看国内政策与资金面。来源 '+(nt.source||'')+'</small>':'<p>夜盘数据暂无</p>';}catch(e){}
 // cockpit render
 try{
  let sh=d.indices[0];
  if(sh&&sh.spark&&sh.spark.length>1){let c=idxBig,x=c.getContext('2d'),a=sh.spark,hi=Math.max(...a),lo=Math.min(...a);
   x.clearRect(0,0,700,220);x.strokeStyle=sh.pct>=0?'#ff3860':'#00e676';x.lineWidth=2.5;x.beginPath();
   a.forEach((v,i)=>{let px=i/(a.length-1)*680+10,py=200-(v-lo)/((hi-lo)||1)*180;i?x.lineTo(px,py):x.moveTo(px,py)});x.stroke();
   idxBigTxt.innerHTML=`<b class="${cls(sh.pct)}" style="font-size:26px">${sh.price} ${sgn(sh.pct)}%</b> <small>${sh.date} ${sh.time}</small>`}
  heat.innerHTML=(d.themes||[]).slice(0,8).map(t=>`<div onclick="loadStock('${t.leader_code}')" style="background:${t.pct>=0?'#ff386033':'#00e67622'};border:1px solid ${t.pct>=0?'#ff3860':'#00e676'}">${t.name}<br><b class="${cls(t.pct)}">${sgn(t.pct)}%</b></div>`).join('');
  if(d.fund_curve&&d.fund_curve.length>1){let c=fundC,x=c.getContext('2d'),a=d.fund_curve,hi=Math.max(...a,0),lo=Math.min(...a,0);
   x.clearRect(0,0,700,200);x.strokeStyle='#00d9f5';x.lineWidth=2.5;x.beginPath();
   a.forEach((v,i)=>{let px=i/(a.length-1)*680+10,py=180-(v-lo)/((hi-lo)||1)*160;i?x.lineTo(px,py):x.moveTo(px,py)});x.stroke();
   x.lineTo(690,190);x.lineTo(10,190);x.closePath();let g=x.createLinearGradient(0,0,0,200);g.addColorStop(0,'#00d9f555');g.addColorStop(1,'#00d9f500');x.fillStyle=g;x.fill();x.fillStyle='#7ee7ff';x.font='16px sans-serif';x.fillText('累计估算 '+a[a.length-1]+'亿',12,20)}
  mainInflow.innerHTML=`<span class="${cls(d.main_inflow_est)}">${sgn(d.main_inflow_est)}亿</span>`;
  emotionMini.innerHTML=`<p>情绪分 <b style="color:#00f5a0">${d.emotion.score}</b> · 方程融合 <b style="color:#00f5a0">${d.market_fusion}</b></p>`;
  treasury.innerHTML=assetHtml(d.treasury||[]);
  stockRank.innerHTML=d.pool.slice(0,7).map((s2,i)=>`<div style="padding:5px 0;border-bottom:1px solid #102a44;cursor:pointer" onclick="loadStock('${s2.code}')">${i+1}. ${s2.name} <span class=eqbadge>${s2.eq}</span> <span class=up>${sgn(s2.pct)}%</span></div>`).join('');
  commMini.innerHTML=assetHtml((d.commodities||[]).slice(0,4));
  watch.innerHTML=(d.watchlist||[]).map(w=>`<div style="padding:5px 0;border-bottom:1px solid #102a44">${w.name} <b class="${cls(w.pct)}">${w.price} ${sgn(w.pct)}%</b></div>`).join('');
  chainName.textContent=d.themes[0]?('· '+d.themes[0].name):'';
  chain.innerHTML=(d.chain||[]).map((c2,i)=>`<span>${c2}</span>${i<2?'<b style="color:#00f5a0">→</b>':''}`).join('');
 }catch(e){}

 }catch(e){console.warn('render',e)}}
async function loadAll(){if(_loading||document.hidden)return;_loading=true;
 try{let c=localStorage.getItem('jiheng_board_cache');if(c){let cd=JSON.parse(c);if(cd&&cd.updated)renderBoard(cd)}}catch(e){}
 try{let d=await j('/api/board');renderBoard(d);try{localStorage.setItem('jiheng_board_cache',JSON.stringify(d))}catch(e){}}
 catch(e){/* keep last cached data, retry silently */setTimeout(loadAll,5000)}finally{_loading=false}}
loadStock();loadAll();setInterval(loadAll,15000);setInterval(()=>{if(!document.hidden&&!document.querySelector('[data-sec="行情K线·个股"]').classList.contains('hide'))loadStock()},10000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden){loadAll();loadStock()}});
window.addEventListener('focus',()=>{loadAll();loadStock()});

// PWA install
let deferredPrompt=null;
const installBtn=document.getElementById('installBtn'),installTip=document.getElementById('installTip');
const isStandalone=window.matchMedia('(display-mode: standalone)').matches||window.navigator.standalone;
const isIOS=/iphone|ipad|ipod/i.test(navigator.userAgent);
function showTip(html){installTip.innerHTML=html+' <button onclick="installTip.style.display=\'none\';try{localStorage.setItem(\'jiheng-install-dismiss\',Date.now())}catch(e){}">知道了</button>';installTip.style.display='block'}
if(!isStandalone){
  let dismissed=0;try{dismissed=+localStorage.getItem('jiheng-install-dismiss')||0}catch(e){}
  if(isIOS&&Date.now()-dismissed>7*864e5){installBtn.style.display='inline-block';
    installBtn.onclick=()=>showTip('📲 iPhone/iPad 安装：点 Safari 底部「分享」按钮 →「添加到主屏幕」→「添加」，桌面就会出现「玑衡量化」APP图标。');}
  window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();deferredPrompt=e;installBtn.style.display='inline-block'});
  installBtn.addEventListener('click',async()=>{if(!deferredPrompt)return;
    deferredPrompt.prompt();const r=await deferredPrompt.userChoice;
    if(r.outcome==='accepted'){installBtn.style.display='none';showTip('✅ 已安装到桌面/主屏幕，下次点「玑衡量化」图标直接打开。')}
    deferredPrompt=null});
  window.addEventListener('appinstalled',()=>{installBtn.style.display='none';showTip('✅ 安装完成，点桌面「玑衡量化」图标即可打开。')});
}
if('serviceWorker' in navigator){window.addEventListener('load',()=>navigator.serviceWorker.register('/sw.js').catch(()=>{}))}
</script></html>
"""


# ---- PWA (APP版): manifest / 图标 / service worker ----
import struct, zlib
MANIFEST = {
    "name": "玑衡量化 · JIHENG Quant", "short_name": "玑衡量化",
    "description": "A股市场概览、题材、选股池、K线、新闻、大宗与虚拟资产实时看盘",
    "id": "/", "start_url": "/", "scope": "/", "display": "standalone",
    "orientation": "any", "background_color": "#01040a", "theme_color": "#01040a",
    "lang": "zh-CN", "categories": ["finance", "productivity"],
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
    "shortcuts": [
        {"name": "选股池", "url": "/#pool", "icons": [{"src": "/icon-192.png", "sizes": "192x192"}]},
        {"name": "行情K线", "url": "/#kline", "icons": [{"src": "/icon-192.png", "sizes": "192x192"}]},
    ],
}
SW_JS = """
const CACHE='jiheng-shell-v54-news-normalfont';
const SHELL=['/','/manifest.webmanifest','/icon-192.png','/icon-512.png','/apple-touch-icon.png'];
self.addEventListener('install',e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(SHELL)).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=='GET')return;
  if(u.pathname.startsWith('/api/')||u.pathname==='/health'){e.respondWith(fetch(e.request));return}
  if(e.request.mode==='navigate'){
    e.respondWith(fetch(e.request).then(r=>{const c=r.clone();caches.open(CACHE).then(x=>x.put('/',c));return r})
      .catch(()=>caches.match('/')));return}
  e.respondWith(caches.match(e.request).then(r=>r||fetch(e.request)));
});
"""
_icon_cache = {}
def icon_png(size, maskable=False):
    key = (size, maskable)
    if key in _icon_cache:
        return _icon_cache[key]
    # 深蓝黑底 + 三根霓虹K线(绿/青/红) + 上升箭头, 纯标准库生成PNG
    pad = size * 0.18 if maskable else size * 0.08
    bars = [(0.24, 0.52, 0.78, (0, 245, 160)), (0.46, 0.40, 0.72, (0, 217, 245)), (0.68, 0.24, 0.66, (255, 56, 96))]
    rows = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            r, g, b = 1, 10, 26
            # 径向光晕
            d = ((x - size/2)**2 + (y - size/2)**2) ** 0.5 / size
            glow = max(0, 1 - d * 1.6)
            g += int(28 * glow); b += int(38 * glow)
            fx, fy = (x - pad) / (size - 2*pad), (y - pad) / (size - 2*pad)
            for bx, top, bot, col in bars:
                if abs(fx - bx) < 0.055 and top < fy < bot:
                    r, g, b = col
                if abs(fx - bx) < 0.008 and top - 0.08 < fy < bot + 0.08:
                    r, g, b = col
            # 上升箭头线
            if 0.14 < fx < 0.86:
                ay = 0.78 - (fx - 0.14) * 0.72
                if abs(fy - ay) < 0.016:
                    r, g, b = 255, 209, 102
            row += bytes((r, g, b))
        rows.append(b"\x00" + bytes(row))
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
           + chunk(b"IEND", b""))
    _icon_cache[key] = png
    return png

class H(BaseHTTPRequestHandler):
    timeout = 20
    def sendj(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json;charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(b)

    def sendb(self, b, ctype, cache="public,max-age=86400"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/":
                b = HTML.encode(); self.send_response(200)
                self.send_header("Content-Type", "text/html;charset=utf-8"); self.send_header("Cache-Control", "no-store")
                self.end_headers(); self.wfile.write(b)
            elif u.path == "/health":
                self.sendj({"ok": True, "version": "full-public-54-news-normalfont", "pwa": True, "ready": READY["ready"], "warmed_at": READY["warmed_at"], "uptime_s": round(time.time()-BOOT_TS,1)})
            elif u.path == "/manifest.webmanifest":
                self.sendb(json.dumps(MANIFEST, ensure_ascii=False).encode(), "application/manifest+json;charset=utf-8", "public,max-age=3600")
            elif u.path == "/sw.js":
                self.sendb(SW_JS.encode(), "application/javascript;charset=utf-8", "no-cache")
            elif u.path in ("/icon-192.png", "/icon-512.png", "/icon-maskable-512.png", "/apple-touch-icon.png", "/favicon.ico"):
                size = {"192": 192, "512": 512}.get(re.search(r"(\d+)", u.path).group(1), 180) if re.search(r"\d+", u.path) else 180
                self.sendb(icon_png(size, "maskable" in u.path), "image/png")
            elif u.path == "/api/openbb":
                self.sendj(openbb_bundle())
            elif u.path == "/api/cockpit":
                self.sendj(cockpit_bundle())
            elif u.path == "/api/akshare":
                ds = q.get("dataset", ["all"])[0]
                if ds == "catalog":
                    self.sendj({"catalog": AK_CATALOG, "updated": bjfull()})
                elif ds in ("etf", "cb", "hs300", "area"):
                    fn = {"etf": ak_fund_etf_spot, "cb": ak_bond_cb_spot,
                          "hs300": ak_index_cons, "area": ak_board_area}[ds]
                    self.sendj({"dataset": ds, "rows": fn(), "updated": bjfull()})
                else:
                    self.sendj(akshare_bundle())
            elif u.path == "/api/article":
                self.sendj(fetch_article(q.get("url", [""])[0]))
            elif u.path == "/api/search":
                self.sendj({"results": search_stocks(q.get("q", [""])[0])})
            elif u.path == "/api/stock":
                c = re.sub(r"\D", "", q.get("code", ["600126"])[0])[:6] or "600126"
                quote = sina_quote([sym(c)]).get(sym(c))
                if not quote:
                    raise Exception("quote empty")
                try:
                    kl = append_today(klines_sina(c), quote); src = "新浪行情"
                except Exception:
                    kl = klines_yahoo(c); src = "Yahoo行情"
                eq = equations(quote["pct"], 0, quote["amount"], kl, quote)
                self.sendj({"code": c, "source": src, "klines": kl[-250:], "eq": eq, **quote})
            elif u.path == "/api/board":
                _force = "force=1" in (u.query or "")
                if not _force and _BOARD["data"] is not None:
                    self.sendj(_BOARD["data"])
                    if time.time() - _BOARD["ts"] > 15 and not _BOARD["refreshing"]:
                        _BOARD["refreshing"] = True
                        def _refresh_board():
                            try: urllib.request.urlopen(f"http://127.0.0.1:{self.server.server_address[1]}/api/board?force=1", timeout=40).read()
                            except Exception: pass
                            _BOARD["refreshing"] = False
                        threading.Thread(target=_refresh_board, daemon=True).start()
                else:
                    def _indices():
                        idx = sina_quote(["sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000016"])
                        _syms = ["sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000016"]
                        indices = [idx[k] for k in _syms if k in idx]
                        def _spark(s):
                            try: return index_spark(s)
                            except Exception: return []
                        with ThreadPoolExecutor(max_workers=6) as _ex:
                            for it, sp in zip(indices, _ex.map(_spark, _syms)):
                                it["spark"] = sp
                        return indices
                    def safe(fn, default):
                        try: return fn()
                        except Exception: return default
                    def _res(f, default, timeout=6):
                        try: return f.result(timeout=timeout)
                        except Exception: return default
                    with ThreadPoolExecutor(max_workers=12) as ex:
                        f_idx = ex.submit(safe, _indices, [])
                        f_pool = ex.submit(safe, pool_and_limit, ([], []))
                        f_cn = ex.submit(safe, domestic_news, [])
                        f_en = ex.submit(safe, foreign_news, [])
                        f_cal = ex.submit(safe, calendar, [])
                        f_comm = ex.submit(safe, lambda: assets(COMMODITIES), [])
                        f_crypto = ex.submit(safe, lambda: assets(CRYPTO), [])
                        f_themes = ex.submit(safe, themes, []); f_treas = ex.submit(safe, lambda: assets(TREASURY), []); f_fund = ex.submit(safe, fund_curve, []); f_watch = ex.submit(safe, lambda: list(sina_quote(WATCH).values()), []); f_ak = ex.submit(safe, akshare_bundle, {}); f_ob = ex.submit(safe, openbb_bundle, {}); f_ck = ex.submit(safe, cockpit_bundle, {}); f_mf = ex.submit(safe, money_flow_bundle, {}); f_rk = ex.submit(safe, risk_bundle, {}); f_ipo = ex.submit(safe, ipo_bundle, {}); f_night = ex.submit(safe, night_bundle, {})
                        indices = _res(f_idx, [], 8); pool, limit = _res(f_pool, ([], []), 15)
                        if not pool:
                            try: pool, limit = pool_and_limit()
                            except Exception: pass
                        news_cn = _res(f_cn, []); news_en = _res(f_en, [])
                        theme_list = _res(f_themes, [])
                        # equation fusion for pool (parallel klines, cached)
                        pool_quotes = {}
                        try: pool_quotes = sina_quote([sym(x["code"]) for x in pool])
                        except Exception: pass
                        def enrich(it):
                            try:
                                kl = append_today(klines_sina(it["code"], 120), pool_quotes.get(sym(it["code"])))
                                q = pool_quotes.get(sym(it["code"]))
                                eq = equations(it["pct"], it["turnover"], it["amount"], kl, q, theme_list[0]["pct"] if theme_list else 0)
                                it["eq"] = eq["fusion"]; it["factors"] = eq["factors"]; it["ind"] = eq["indicators"]
                            except Exception:
                                it["eq"] = 50; it["factors"] = []; it["ind"] = {}
                            return it
                        with ThreadPoolExecutor(max_workers=20) as ex2:
                            try:
                                pool = list(ex2.map(enrich, pool, timeout=2.5))
                            except Exception:
                                for _it in pool:
                                    _it.setdefault("eq", 50); _it.setdefault("factors", []); _it.setdefault("ind", {})
                        pool.sort(key=lambda x: x.get("eq", 0), reverse=True)
                        for t in theme_list:
                            t["decay_r"] = clamp(50 + t["pct"] * 9 - max(0, t["leader_pct"] - 9) * 4)
                            t["contagion"] = clamp(45 + t["pct"] * 8 + min(t["count"], 60) * 0.3)
                        market_eq = []
                        if pool and pool[0].get("factors"):
                            for i, name in enumerate(EQ_NAMES):
                                vals = [x["factors"][i]["score"] for x in pool if x.get("factors")]
                                market_eq.append({"name": name, "score": round(sum(vals)/len(vals),1) if vals else 50})
                        market_fusion = round(sum(x["score"] for x in market_eq)/len(market_eq),1) if market_eq else 50
                        cal = _res(f_cal, []); comm = _res(f_comm, []); crypto = _res(f_crypto, [])
                    score = min(100, max(0, 35 + len(limit) + len(pool)))
                    main_inflow = round(sum(x["amount"]*(1 if x["pct"]>0 else -1) for x in pool)/1e8,1)
                    _payload = {"akshare": _res(f_ak, {}, 4), "openbb": _res(f_ob, {}, 4), "cockpit": _res(f_ck, {}, 4), "money_flow": _res(f_mf, {}, 4), "risk": _res(f_rk, {}, 4), "ipo": _res(f_ipo, {}, 4), "night": _res(f_night, {}, 4), "treasury": _res(f_treas, []), "fund_curve": _res(f_fund, []), "watchlist": _res(f_watch, []), "main_inflow_est": main_inflow, "chain": chain_for(theme_list[0]["name"]) if theme_list else [], "indices": indices, "themes": theme_list, "pool": pool, "limitup": limit,
                                "news_cn": news_cn, "news_en": news_en, "calendar": cal,
                                "commodities": comm, "crypto": crypto,
                                "market_eq": market_eq, "market_fusion": market_fusion, "emotion": {"limitUp": len(limit), "score": score,
                                            "note": "按涨幅榜前100强势样本估算"},
                                "freshness": {"indices": (indices[0]["date"]+" "+indices[0]["time"]) if indices else "", "themes": (theme_list[0].get("data_date","")+" "+theme_list[0].get("data_time","")) if theme_list else "", "limitup": (limit[0].get("data_date","")+" "+limit[0].get("ticktime","")) if limit else "", "pool": (pool[0].get("data_date","")+" "+pool[0].get("ticktime","")) if pool else "", "news_cn": news_cn[0]["time"] if news_cn else "", "news_en": news_en[0]["time"] if news_en else "", "commodities": comm[0].get("data_time","") if comm else "", "crypto": crypto[0].get("data_time","") if crypto else ""},
                                "updated": bjfull()}
                    _BOARD["data"] = _payload; _BOARD["ts"] = time.time(); self.sendj(_payload)
            else:
                self.send_response(404); self.end_headers()
        except Exception as e:
            self.sendj({"error": str(e)}, 502)

    def log_message(self, *a):
        pass

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

def _warm():
    # Runs AFTER the port is bound and serving; failures never block startup.
    try:
        icon_png(192); icon_png(512); icon_png(180)
    except Exception:
        pass
    try:
        sina_quote(["sh000001"])
    except Exception:
        pass
    for _fn in (domestic_news, foreign_news, pool_and_limit, calendar, themes, money_flow_bundle, risk_bundle, ipo_bundle, night_bundle, akshare_bundle, openbb_bundle, cockpit_bundle):
        try: _fn()
        except Exception: pass
    try: urllib.request.urlopen(f"http://127.0.0.1:{os.environ.get('PORT','3000')}/api/board?force=1", timeout=40).read()
    except Exception: pass
    READY["ready"] = True
    READY["warmed_at"] = bjfull()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    server = Server(("0.0.0.0", port), H)  # bind first
    print("listening", port, flush=True)
    threading.Thread(target=_warm, daemon=True).start()  # then warm
    server.serve_forever()
