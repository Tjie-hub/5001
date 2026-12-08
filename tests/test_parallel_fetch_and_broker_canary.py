"""Bounded-parallel collectors + broker pre-flight (2026-12-08)."""
import threading
import time

import stockbit_fetcher as sf
from utils import parallel


def test_map_collect_keeps_input_order_isolates_errors_and_is_bounded():
    live, peak, lock = 0, 0, threading.Lock()

    def fn(x):
        nonlocal live, peak
        with lock:
            live += 1
            peak = max(peak, live)
        time.sleep(0.01)
        with lock:
            live -= 1
        if x == 3:
            raise RuntimeError("boom")
        return x * 2

    out = parallel.map_collect(fn, range(8), workers=3)
    assert [i for i, _, _ in out] == list(range(8))
    assert out[3][1] is None and isinstance(out[3][2], RuntimeError)
    assert [r for _, r, e in out if e is None] == [0, 2, 4, 8, 10, 12, 14]
    assert 1 < peak <= 3


def test_fetch_workers_env_is_clamped(monkeypatch):
    monkeypatch.setenv("STOCKBIT_FETCH_WORKERS", "99")
    assert parallel.fetch_workers() == 8
    monkeypatch.setenv("STOCKBIT_FETCH_WORKERS", "x")
    assert parallel.fetch_workers() == 3


class _R:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        return self._b


EMPTY = {"data": {"broker_summary": {"brokers_buy": [], "brokers_sell": [], "symbol": ""}}}
FULL = {"data": {"broker_summary": {"brokers_buy": [{"netbs_broker_code": "YP"}], "brokers_sell": []}}}


def test_broker_canary_dead_when_every_probe_is_empty(monkeypatch):
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    monkeypatch.setattr(sf.requests, "get", lambda *a, **k: _R(200, EMPTY))
    alive, why = sf.broker_summary_alive("tok")
    assert alive is False and "BBCA: empty" in why and "TLKM: empty" in why


def test_broker_canary_alive_on_first_good_probe_and_on_network_error(monkeypatch):
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(sf.requests, "get", lambda url, **k: calls.append(url) or _R(200, FULL))
    assert sf.broker_summary_alive("tok")[0] is True and len(calls) == 1

    def boom(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr(sf.requests, "get", boom)
    assert sf.broker_summary_alive("tok")[0] is True        # a blip must not suppress a healthy run
