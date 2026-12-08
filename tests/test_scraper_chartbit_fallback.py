"""Empty trade-book payload (HTTP 200, all arrays empty) must fall back to chartbit candles (2026-12-08).

From 2026-12-03 Stockbit's /trade-book/chart answered 200 with empty arrays for most tickers; the scraper
read that as "did not trade", EOD finalisation was refused (12/917) and sessions stranded provisional.
"""
import pytest
from zoneinfo import ZoneInfo

from screener import idx_scraper

WIB = ZoneInfo("Asia/Jakarta")

EMPTY = {"buy": [], "sell": [], "prices": [], "date": ""}
BARS = [
    {"datetime": "2026-12-07 09:01:00", "open": 6100, "high": 6125, "low": 6075, "close": 6100, "volume": "5000"},
    {"datetime": "2026-12-07 08:58:00", "open": 6075, "high": 6075, "low": 6075, "close": 6075, "volume": "1000"},
    {"datetime": "2026-12-07 16:14:00", "open": 6050, "high": 6050, "low": 6050, "close": 6050, "volume": "200"},
]


class _Resp:
    def __init__(self, status, payload):
        self.status_code, self._p = status, payload

    def json(self):
        return self._p


def test_chartbit_ohlcv_aggregates_unsorted_candles(monkeypatch):
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.update(url=url, params=params)
        return _Resp(200, {"data": {"chartbit": BARS}})

    monkeypatch.setattr(idx_scraper.requests, "get", fake_get)
    out = idx_scraper._fetch_chartbit_ohlcv("BBCA", "tok", "2026-12-07")
    assert out == {"open": 6075, "high": 6125, "low": 6050, "close": 6050, "volume": 6200}
    assert seen["url"].endswith("/chartbit/BBCA/price/intraday")
    assert seen["params"]["from"] > seen["params"]["to"]            # API convention: from = newer bound


def test_chartbit_failure_returns_empty_never_raises(monkeypatch):
    monkeypatch.setattr(idx_scraper.requests, "get", lambda *a, **k: _Resp(400, {}))
    assert idx_scraper._fetch_chartbit_ohlcv("BBCA", "tok", "2026-12-07")["close"] is None

    def boom(*a, **k):
        raise TimeoutError("x")

    monkeypatch.setattr(idx_scraper.requests, "get", boom)
    assert idx_scraper._fetch_chartbit_ohlcv("BBCA", "tok", "2026-12-07")["close"] is None


def test_empty_tradebook_falls_back_but_real_ticks_do_not(monkeypatch):
    monkeypatch.setattr(idx_scraper.time, "sleep", lambda s: None)
    real = {"buy": [{"time": "09:01", "lot": {"raw": "100"}}], "sell": [{"lot": {"raw": "0"}}],
            "prices": [{"value": {"raw": "6100"}}]}
    monkeypatch.setattr(idx_scraper, "_fetch_tradebook_status",
                        lambda t, tok: (200, real if t == "TLKM" else EMPTY))
    calls = []
    monkeypatch.setattr(idx_scraper, "_fetch_chartbit_ohlcv",
                        lambda t, tok, d: calls.append(t) or {"open": 1, "high": 2, "low": 1, "close": 2, "volume": 9})
    ohlcv, ticks = idx_scraper.fetch_all_stockbit(["BBCA", "TLKM"], "tok", trade_date="2026-12-07")
    assert calls == ["BBCA"]                       # only the empty payload hit the fallback
    assert ohlcv["BBCA"]["close"] == 2 and ticks["BBCA"] == []   # OHLCV only, no invented ticks
    assert ohlcv["TLKM"]["close"] == 6100


def test_fallback_can_be_disabled(monkeypatch):
    monkeypatch.setattr(idx_scraper.time, "sleep", lambda s: None)
    monkeypatch.setattr(idx_scraper, "_fetch_tradebook_status", lambda t, tok: (200, EMPTY))
    monkeypatch.setattr(idx_scraper, "_fetch_chartbit_ohlcv",
                        lambda *a: (_ for _ in ()).throw(AssertionError("must not be called")))
    ohlcv, _ = idx_scraper.fetch_all_stockbit(["BBCA"], "tok", trade_date="2026-12-07", chartbit_fallback=False)
    assert ohlcv["BBCA"]["close"] is None


# ── optimisations (2026-12-08) ────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _clear_chartbit_cache():
    idx_scraper._CB_CACHE.clear()
    yield
    idx_scraper._CB_CACHE.clear()


def _run_empty_universe(monkeypatch, n):
    monkeypatch.setattr(idx_scraper.time, "sleep", lambda s: None)
    tb = []
    monkeypatch.setattr(idx_scraper, "_fetch_tradebook_status", lambda t, tok: tb.append(t) or (200, EMPTY))
    monkeypatch.setattr(idx_scraper, "_fetch_chartbit_ohlcv",
                        lambda t, tok, d: {"open": 1, "high": 1, "low": 1, "close": 1, "volume": 1})
    tickers = [f"T{i:03d}" for i in range(n)]
    idx_scraper.fetch_all_stockbit(tickers, "tok", trade_date="2026-12-07")
    return tb


def test_dead_tradebook_stops_costing_a_request_per_ticker(monkeypatch):
    tb = _run_empty_universe(monkeypatch, 120)
    # 20 empties trip the breaker; afterwards only every 50th index (50, 100) is re-probed
    assert len(tb) == 20 + 2, tb[-5:]


def test_tradebook_recovery_resets_the_breaker(monkeypatch):
    monkeypatch.setattr(idx_scraper.time, "sleep", lambda s: None)
    real = {"buy": [{"time": "09:01", "lot": {"raw": "100"}}], "sell": [{"lot": {"raw": "0"}}],
            "prices": [{"value": {"raw": "6100"}}]}
    calls = []

    def tb(t, tok):
        calls.append(t)
        return 200, (real if int(t[1:]) >= 50 else EMPTY)      # tradebook comes back at ticker 50

    monkeypatch.setattr(idx_scraper, "_fetch_tradebook_status", tb)
    monkeypatch.setattr(idx_scraper, "_fetch_chartbit_ohlcv", lambda *a: idx_scraper._empty_ohlcv())
    idx_scraper.fetch_all_stockbit([f"T{i:03d}" for i in range(80)], "tok", trade_date="2026-12-07")
    assert "T050" in calls and "T051" in calls and "T079" in calls      # probe hit, breaker reset, all fetched


def test_chartbit_applicability_guard():
    from datetime import datetime
    now = datetime(2026, 12, 8, 8, 0, tzinfo=WIB)
    assert not idx_scraper._chartbit_applicable("2026-12-05", now)       # Saturday
    assert not idx_scraper._chartbit_applicable("2026-12-09", now)       # future
    assert not idx_scraper._chartbit_applicable("2026-12-08", now)       # today, before the open
    assert idx_scraper._chartbit_applicable("2026-12-07", now)
    assert idx_scraper._chartbit_applicable("2026-12-08", now.replace(hour=11))


def test_post_close_chartbit_result_is_reused_but_a_midsession_one_is_not(monkeypatch):
    calls = []

    def fake_get(*a, **k):
        calls.append(1)
        return _Resp(200, {"data": {"chartbit": BARS}})

    monkeypatch.setattr(idx_scraper.requests, "get", fake_get)
    idx_scraper._fetch_chartbit_ohlcv("BBCA", "tok", "2026-12-07")
    idx_scraper._fetch_chartbit_ohlcv("BBCA", "tok", "2026-12-07")      # past session -> cached
    assert len(calls) == 1
    from datetime import datetime
    mid = datetime(2026, 12, 8, 11, 0, tzinfo=WIB)
    idx_scraper._CB_CACHE[("TLKM", "2026-12-08")] = (mid, {"close": 1})
    assert idx_scraper._chartbit_cache_get("TLKM", "2026-12-08", mid) is None
    idx_scraper._CB_CACHE[("TLKM", "2026-12-08")] = (mid.replace(hour=16, minute=20), {"close": 1})
    assert idx_scraper._chartbit_cache_get("TLKM", "2026-12-08", mid) == {"close": 1}
