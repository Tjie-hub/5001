"""
idx_scraper.py — Fetch IDX data via Stockbit tradebook

Data coverage:
  OHLCV daily       → derived from Stockbit 1m tradebook bars (O/H/L/C/V)
  Intraday 1m bars  → Stockbit tradebook (actual buy/sell lots per minute)
  Avg Vol 20D       → ohlcv DB table (populated from tradebook saves)
"""
import os
import time
import logging
import sqlite3
from data.db import connect as db_connect
from data import tradebook_cache
import requests
from datetime import date as dt_date, datetime as dt_datetime, time as dt_time, timedelta
from zoneinfo import ZoneInfo
from data.fetcher import load_all_tickers

logger = logging.getLogger(__name__)

DELAY = 0.3   # seconds between requests

STOCKBIT_BASE = "https://exodus.stockbit.com"
_SB_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Origin": "https://stockbit.com",
    "Referer": "https://stockbit.com/",
}

_DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'walkforward.db')


# ── Core tradebook fetch ──────────────────────────────────────────────────────

def _fetch_tradebook_status(ticker: str, token: str) -> tuple[int | None, dict | None]:
    """Fetch raw 1m tradebook data. Returns (HTTP status or None on a network error, data)."""
    try:
        r = requests.get(
            f"{STOCKBIT_BASE}/order-trade/trade-book/chart",
            params={"symbol": ticker, "time_interval": "1m"},
            headers={**_SB_HEADERS, "Authorization": f"Bearer {token}"},
            timeout=15,
        )
        if r.status_code != 200:
            logger.info(f"[scraper] {ticker}: HTTP {r.status_code}")
            return r.status_code, None
        data = r.json().get("data") or None
        tradebook_cache.put(ticker, data)
        return 200, data
    except Exception as e:
        logger.error(f"[scraper] tradebook error {ticker}: {e}")
        return None, None


def _fetch_tradebook_raw(ticker: str, token: str) -> dict | None:
    """Fetch raw 1m tradebook data from Stockbit. Returns data dict or None."""
    return _fetch_tradebook_status(ticker, token)[1]


_WIB = ZoneInfo("Asia/Jakarta")
_MARKET_CLOSE = dt_time(16, 15)        # same post-close bound as data.tradebook_cache
_CB_CACHE: dict = {}                   # (ticker, trade_date) -> (fetched_at, ohlcv); in-process only


def _chartbit_cache_get(ticker: str, trade_date: str, now: dt_datetime):
    """A post-close (or past-session) chartbit result is final for that day, so the 16:15 EOD
    pass, the 17:30 retry and any re-run share one download. A mid-session result is never
    reused — it is a moving snapshot."""
    hit = _CB_CACHE.get((ticker, trade_date))
    if not hit:
        return None
    fetched_at, ohlcv = hit
    if fetched_at.date() > dt_date.fromisoformat(trade_date) or fetched_at.time() >= _MARKET_CLOSE:
        return ohlcv
    return None


def _chartbit_applicable(trade_date: str, now: dt_datetime) -> bool:
    """No candles exist for a weekend, a future date, or today before the 09:00 open."""
    day = dt_date.fromisoformat(trade_date)
    if day.weekday() >= 5 or day > now.date():
        return False
    return not (day == now.date() and now.time() < dt_time(9, 0))


def _fetch_chartbit_ohlcv(ticker: str, token: str, trade_date: str) -> dict:
    """Daily OHLCV from Stockbit's 1-minute chartbit candles (fallback, 2026-12-08).

    WHY: from 2026-12-03 `/order-trade/trade-book/chart` answers HTTP 200 with every
    array empty for most tickers, which the tradebook path reads as "did not trade" —
    EOD finalisation was refused (12/917 tickers) and bars stranded provisional.
    `/chartbit/{sym}/price/intraday` still serves the full session on the same bearer
    token (volume is in shares, like the tradebook lots).

    API convention (same as the stockbit-fetch skill): from = NEWER bound, to = OLDER
    bound, epoch seconds. For today `from` is capped at now — a bound in the future
    is rejected with 400 "date is after today".
    Returns an empty OHLCV on any failure; never raises.
    """
    try:
        now = dt_datetime.now(_WIB)
        if not _chartbit_applicable(trade_date, now):
            return _empty_ohlcv()
        cached = _chartbit_cache_get(ticker, trade_date, now)
        if cached is not None:
            return cached
        day = dt_date.fromisoformat(trade_date)
        start = dt_datetime.combine(day, dt_time(0), _WIB)
        upper = min(start + timedelta(days=1), now)
        r = requests.get(
            f"{STOCKBIT_BASE}/chartbit/{ticker}/price/intraday",
            params={"from": int(upper.timestamp()), "to": int(start.timestamp()), "limit": 0},
            headers={**_SB_HEADERS, "Authorization": f"Bearer {token}"},
            timeout=15,
        )
        if r.status_code != 200:
            logger.info(f"[scraper] {ticker}: chartbit HTTP {r.status_code}")
            return _empty_ohlcv()
        bars = ((r.json().get("data") or {}).get("chartbit")) or []
        def _n(v):
            # the API mixes numeric and string-typed fields (volume arrives as "1000")
            try:
                return int(float(v))
            except (TypeError, ValueError):
                return 0

        bars = sorted((b for b in bars if _n(b.get("close")) and b.get("datetime")),
                      key=lambda b: b["datetime"])
        if not bars:
            return _empty_ohlcv()
        out = {
            "open":   _n(bars[0].get("open")),
            "high":   max(_n(b.get("high")) for b in bars),
            "low":    min(_n(b.get("low")) for b in bars if _n(b.get("low"))),
            "close":  _n(bars[-1].get("close")),
            "volume": sum(_n(b.get("volume")) for b in bars),
        }
        _CB_CACHE[(ticker, trade_date)] = (now, out)
        if len(_CB_CACHE) > 4000:                      # ~4 sessions of the 917-ticker universe
            for k in sorted(_CB_CACHE, key=lambda k: _CB_CACHE[k][0])[:1000]:
                _CB_CACHE.pop(k, None)
        return out
    except Exception as e:
        logger.error(f"[scraper] chartbit error {ticker}: {e}")
        return _empty_ohlcv()


_EMPTY_STREAK_LIMIT = 20
_REPROBE_EVERY = 50


def _tradebook_has_ticks(data) -> bool:
    return bool(data and data.get("buy") and data.get("prices"))


def _ticks_from_raw(ticker: str, data: dict, trade_date: str) -> list:
    """
    Parse tradebook response into tick records.
    tick_type: 'up' if buy_lot > sell_lot, 'down' if sell_lot > buy_lot.
    volume: (buy_lot + sell_lot) * 100 shares.
    """
    buys   = data.get("buy", [])
    sells  = data.get("sell", [])
    prices = data.get("prices", [])
    if not buys or not prices:
        return []

    ticks = []
    n = min(len(buys), len(sells), len(prices))
    for i in range(n):
        bl = int(buys[i]["lot"]["raw"])     if buys[i].get("lot")    and buys[i]["lot"].get("raw")    else 0
        sl = int(sells[i]["lot"]["raw"])    if sells[i].get("lot")   and sells[i]["lot"].get("raw")   else 0
        px = int(prices[i]["value"]["raw"]) if prices[i].get("value") and prices[i]["value"].get("raw") else 0
        t_str = buys[i].get("time", "")
        if not px or not t_str:
            continue
        total_lot = bl + sl
        if total_lot == 0:
            continue
        if bl > sl:
            tick_type = 'up'
        elif sl > bl:
            tick_type = 'down'
        else:
            tick_type = 'unchanged'
        ticks.append({
            'date':      trade_date,
            'ticker':    ticker,
            'time':      t_str + ':00',   # "HH:MM" → "HH:MM:00"
            'price':     px,
            'volume':    total_lot,       # lot.raw is already in shares
            'tick_type': tick_type,
        })
    return ticks


def _ohlcv_from_ticks(ticks: list) -> dict:
    """Derive OHLCV from a list of tick records."""
    if not ticks:
        return _empty_ohlcv()
    prices  = [t['price']  for t in ticks if t.get('price')]
    volumes = [t['volume'] for t in ticks if t.get('volume')]
    if not prices:
        return _empty_ohlcv()
    return {
        'open':   prices[0],
        'high':   max(prices),
        'low':    min(prices),
        'close':  prices[-1],
        'volume': sum(volumes),
    }


def _empty_ohlcv() -> dict:
    return {'close': None, 'open': None, 'high': None, 'low': None, 'volume': 0}


# ── Combined fetch (one API call per ticker) ──────────────────────────────────

def fetch_all_stockbit(
    tickers: list,
    token: str,
    trade_date: str = None,
    delay: float = DELAY,
    progress_cb=None,
    statuses: dict | None = None,
    reuse_after=None,
    chartbit_fallback: bool = True,
) -> tuple[dict, dict]:
    """
    Fetch tradebook for all tickers in one pass.
    Returns: (ohlcv_all, ticks_all)
      ohlcv_all: {ticker: {open, high, low, close, volume}}
      ticks_all: {ticker: [tick, ...]}
    If `statuses` is a dict it is filled with {ticker: HTTP status or None}, so the EOD pass
    can tell a mid-run token revocation (401/403) from tickers that simply did not trade.
    `reuse_after` (datetime): take a ticker's payload from data.tradebook_cache when it was fetched at or after
    this, instead of requesting it again (intraday only; the FINAL pass always fetches).
    """
    if trade_date is None:
        trade_date = dt_date.today().isoformat()

    ohlcv_all = {}
    ticks_all = {}
    total = len(tickers)
    fallback_n = 0
    empty_streak = 0                   # consecutive HTTP-200-but-empty tradebook payloads
    skipped_tradebook = 0

    for i, ticker in enumerate(tickers):
        logger.info(f"[scraper] {ticker} ({i+1}/{total})")
        cached = tradebook_cache.get(ticker, reuse_after) if reuse_after is not None else None
        # Tradebook is dead for the whole run (2026-12-03 outage: ~95% empty): after
        # _EMPTY_STREAK_LIMIT empties in a row stop paying one wasted request per ticker, but
        # re-probe every _REPROBE_EVERY tickers so a recovery is noticed mid-run.
        bypass = (chartbit_fallback and cached is None and empty_streak >= _EMPTY_STREAK_LIMIT
                  and (i % _REPROBE_EVERY) != 0)
        if cached is not None:
            status, data = 200, cached
        elif bypass:
            status, data = 200, None
            skipped_tradebook += 1
        else:
            status, data = _fetch_tradebook_status(ticker, token)
            if status == 200:
                empty_streak = 0 if _tradebook_has_ticks(data) else empty_streak + 1
        if statuses is not None:
            statuses[ticker] = status
        if data:
            ticks = _ticks_from_raw(ticker, data, trade_date)
        else:
            ticks = []
        ticks_all[ticker] = ticks
        ohlcv_all[ticker] = _ohlcv_from_ticks(ticks)
        if status == 200 and not ohlcv_all[ticker].get('close') and chartbit_fallback:
            # Empty tradebook payload (HTTP 200): no ticks, but the day's candles exist.
            # OHLCV only — flow/tick consumers keep seeing [] rather than invented ticks.
            if cached is None:
                time.sleep(delay)
            fb = _fetch_chartbit_ohlcv(ticker, token, trade_date)
            if fb.get('close'):
                ohlcv_all[ticker] = fb
                fallback_n += 1
        if progress_cb:
            progress_cb(ticker, i + 1, total)
        if i < total - 1 and cached is None and not bypass:
            time.sleep(delay)

    filled = sum(1 for v in ohlcv_all.values() if v.get('close'))
    logger.info(f"[scraper] Done: {filled}/{total} tickers with data"
                + (f" ({fallback_n} via chartbit fallback, {skipped_tradebook} tradebook calls skipped)"
                   if fallback_n else ""))
    return ohlcv_all, ticks_all


# ── OHLCV DB persistence ──────────────────────────────────────────────────────

def save_ohlcv_to_db(ohlcv_all: dict, trade_date: str, is_final: bool = False) -> int:
    """
    Save derived OHLCV to the ohlcv table so historical data stays current.

    Phase 2A finality: intraday runs write PROVISIONAL bars (is_final=0);
    the 16:15 EOD run writes the FINAL bar (is_final=1 — the scraper is the
    EOD authority) and upserts the date into trading_calendar.
    Returns number of rows saved.
    """
    rows = [
        (ticker, trade_date, v['open'], v['high'], v['low'], v['close'],
         v['volume'], 1 if is_final else 0)
        for ticker, v in ohlcv_all.items()
        if v.get('close')
    ]
    if not rows:
        return 0
    try:
        conn = db_connect(_DB_PATH)
        conn.executemany(
            """INSERT OR REPLACE INTO ohlcv (ticker, date, open, high, low, close, volume, is_final)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        if is_final:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO trading_calendar (date, source) VALUES (?, 'scraper_eod')",
                    (trade_date,),
                )
            except sqlite3.OperationalError:
                pass  # calendar table not migrated yet — fail-soft
        conn.commit()
        conn.close()
        logger.info(f"[scraper] Saved {len(rows)} OHLCV rows to DB ({trade_date}, final={is_final})")
        return len(rows)
    except Exception as e:
        logger.error(f"[scraper] save_ohlcv_to_db error: {e}")
        return 0


# ── Avg Vol 20D from DB ───────────────────────────────────────────────────────

def get_avg_vol_20d_from_db(ticker: str, before_date: str = None) -> int | None:
    """Compute 20-day avg volume from ohlcv table."""
    if before_date is None:
        before_date = dt_date.today().isoformat()
    try:
        conn = db_connect(_DB_PATH)
        row = conn.execute(
            """SELECT AVG(volume) FROM (
                 SELECT volume FROM ohlcv
                 WHERE ticker=? AND date < ? AND volume > 0
                 ORDER BY date DESC LIMIT 20
               )""",
            (ticker, before_date),
        ).fetchone()
        conn.close()
        return int(row[0]) if row and row[0] else None
    except Exception as e:
        logger.error(f"[scraper] avg_vol DB error {ticker}: {e}")
        return None


# ── Legacy: keep signature compatibility for any external callers ─────────────

def fetch_lq45_ohlcv(tickers: list = None, token: str = None) -> dict:
    """
    Compat wrapper. If token provided, derives OHLCV from Stockbit tradebook.
    Without token returns empty dict — callers should use fetch_all_stockbit().
    """
    if not token or not tickers:
        return {t: _empty_ohlcv() for t in (tickers or [])}
    ohlcv_all, _ = fetch_all_stockbit(tickers, token)
    return ohlcv_all


def fetch_avg_vol_20d(ticker: str, trade_date: str = None) -> int | None:
    """Query ohlcv DB table for 20D avg volume."""
    return get_avg_vol_20d_from_db(ticker, trade_date)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _safe_int(val) -> int | None:
    try:
        if val is None:
            return None
        return int(float(val))
    except (TypeError, ValueError):
        return None
