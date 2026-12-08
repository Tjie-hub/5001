"""backtest-cache parallelism must not change a single output value (2026-12-08)."""
import numpy as np
import pandas as pd

from research import jobs


def _frame(seed, n=140):
    rng = np.random.default_rng(seed)
    close = 1000 * np.cumprod(1 + rng.normal(0.0005, 0.02, n))
    dates = pd.bdate_range("2026-01-01", periods=n).strftime("%Y-%m-%d")
    # same shape data.loaders._load_ohlcv_bulk returns: a `date` column and a RangeIndex
    return pd.DataFrame({"id": range(n), "ticker": "T", "date": dates, "open": close * 0.998,
                         "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": rng.integers(1_000_000, 5_000_000, n), "is_final": 1})


def test_parallel_rows_equal_serial_rows_and_keep_order():
    m = {f"T{i}": _frame(i) for i in range(6)}
    m["SHORT"] = _frame(99, n=30)                      # < 60 bars -> skipped in both paths
    serial = list(jobs._backtest_rows(m, workers=1))
    parallel = list(jobs._backtest_rows(m, workers=2))
    assert serial == parallel
    assert [t for t, _ in serial] == [f"T{i}" for i in range(6)] and len(serial[0][1]) == 7


def test_workers_env_is_clamped(monkeypatch):
    monkeypatch.setenv("BACKTEST_CACHE_WORKERS", "64")
    assert jobs._backtest_workers() == 4
    monkeypatch.setenv("BACKTEST_CACHE_WORKERS", "junk")
    assert jobs._backtest_workers() == 2
    monkeypatch.setenv("BACKTEST_CACHE_WORKERS", "1")
    assert jobs._backtest_workers() == 1


def test_module_global_is_released_after_a_run():
    list(jobs._backtest_rows({"T0": _frame(0)}, workers=1))
    assert jobs._BT_OHLCV == {}
