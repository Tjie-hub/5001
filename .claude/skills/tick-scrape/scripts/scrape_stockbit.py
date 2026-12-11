"""Scrape Stockbit (own logged-in session): ticks, trade book, broker, orderbook, news.
usage: scrape_stockbit.py [SYMBOL ...]   -> $STOCKBIT_OUT (default ~/stockbit-scrape-data)/<timestamp>/<SYMBOL>/*.json + summary printed"""
import json, sys, pathlib, time
from datetime import datetime, timedelta
from browser_session import get_stealth_page

B = "https://exodus.api.stockbit.com"
SYMBOL_EP = {
 "info": "/emitten/{s}/info",
 "running_trade_ticks": "/order-trade/running-trade?symbols={s}&sort=DESC&limit=80&order_by=RUNNING_TRADE_ORDER_BY_TIME",
 "running_trade_chart": "/order-trade/running-trade/chart/{s}?period=RT_PERIOD_LAST_1_DAY&investor_type=INVESTOR_TYPE_ALL&market_board=BOARD_TYPE_REGULAR",
 "trade_book_1m": "/order-trade/trade-book/chart?symbol={s}&time_interval=1m",
 "broker_summary_today": "/marketdetectors/{s}?from={d0}&to={d0}&transaction_type=TRANSACTION_TYPE_NET&market_board=MARKET_BOARD_REGULER&investor_type=INVESTOR_TYPE_ALL&limit=50",
 "broker_summary_prev": "/marketdetectors/{s}?from={d1}&to={d1}&transaction_type=TRANSACTION_TYPE_NET&market_board=MARKET_BOARD_REGULER&investor_type=INVESTOR_TYPE_ALL&limit=50",
 "orderbook": "/company-price-feed/v2/orderbook/companies/{s}",
 "historical_summary": "/company-price-feed/historical/summary/{s}",
 "intraday_price": "/chartbit/{s}/price/intraday?from={now}&to={day_start}&limit=0",
 "news": "/stream/v4/timeline/symbol/{s}?category=STREAM_CATEGORY_NEWS&last_stream_id=0&limit=20",
}
MARKET_EP = {
 "broker_top": "/order-trade/broker/top?sort=TB_SORT_BY_TOTAL_VALUE&order=ORDER_BY_DESC&period=TB_PERIOD_LAST_1_DAY&market_type=MARKET_TYPE_ALL&eod_only=true",
 "trending": "/emitten/trending",
 "running_trade_market": "/order-trade/running-trade?sort=DESC&limit=200&order_by=RUNNING_TRADE_ORDER_BY_TIME",
}
_t = datetime.now().date(); d0 = _t.isoformat()
_p = _t - timedelta(days=1)
while _p.weekday() > 4: _p -= timedelta(days=1)
d1 = _p.isoformat()
MAX_TICK_PAGES = 500  # 80 ticks per page, paginated with trade_number cursor
symbols = [s.upper() for s in sys.argv[1:]] or ["BBCA", "BBRI", "BMRI", "TLKM", "ASII"]
import os
OUT_ROOT = pathlib.Path(os.environ.get("STOCKBIT_OUT", os.path.expanduser("~/stockbit-scrape-data")))  # outside the repo
out = OUT_ROOT / datetime.now().strftime("%Y%m%d_%H%M%S"); out.mkdir(parents=True, exist_ok=True)

with get_stealth_page() as page:
    page.goto("https://stockbit.com/symbol/BBCA", wait_until="domcontentloaded"); page.wait_for_timeout(5000)
    if page.evaluate("!localStorage.getItem('eipoToken')"): sys.exit("FAILED: not logged in (run stockbit_login.py)")
    headers = {"accept": "application/json", "origin": "https://stockbit.com", "referer": "https://stockbit.com/"}
    ok = fail = 0
    def fetch(dirpath, name, path):
        global ok, fail
        resp = page.context.request.get(B + path, headers=headers)
        if resp.ok:
            (dirpath / f"{name}.json").write_text(json.dumps(resp.json(), ensure_ascii=False)); ok += 1
            return resp.json()
        fail += 1; print(f"  FAIL {resp.status} {name}", flush=True)
    d = out / "_market"; d.mkdir()
    for n, p in MARKET_EP.items(): fetch(d, n, p)
    for s in symbols:
        d = out / s; d.mkdir()
        for n, p in SYMBOL_EP.items():
          if n == "running_trade_ticks":
            allt, cur = [], ""
            for _ in range(MAX_TICK_PAGES):
                r = page.context.request.get(B + p.format(s=s) + cur, headers=headers)
                if not r.ok: break
                batch = r.json()["data"]["running_trade"]
                if not batch: break
                allt += batch; cur = "&trade_number=" + batch[-1]["trade_number"]
                if len(batch) < 40: break
            (d/"running_trade_ticks.json").write_text(json.dumps({"data": {"running_trade": allt}}, ensure_ascii=False)); ok += 1
          else: fetch(d, n, p.format(s=s, now=int(time.time()), day_start=int(time.time())-5*86400, d0=d0, d1=d1))
        rt = json.loads((d/"running_trade_ticks.json").read_text()) if (d/"running_trade_ticks.json").exists() else {}
        ticks = rt.get("data", {}).get("running_trade", [])
        nw = json.loads((d/"news.json").read_text()) if (d/"news.json").exists() else {}
        print(f"{s}: ticks={len(ticks)} news={len(nw.get('data',{}).get('stream',[]))}", flush=True)
print(f"DONE ok={ok} fail={fail} -> {out}")
