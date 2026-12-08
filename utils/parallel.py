"""Small bounded-parallel map for the per-ticker Stockbit collectors (2026-12-08).

The corporate-action (3 min) and insider (7 min) passes are pure request latency —
917 sequential GETs. Three workers cut that ~3x while staying far below the pace
the same endpoints already tolerate from the intraday scraper. Each worker opens its
own `data.db.connect()` connection (busy_timeout + WAL), so concurrent writes serialise
in SQLite rather than racing.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable, TypeVar

T = TypeVar("T")
R = TypeVar("R")


def fetch_workers(default: int = 3) -> int:
    try:
        return max(1, min(8, int(os.getenv("STOCKBIT_FETCH_WORKERS", default))))
    except ValueError:
        return default


def map_collect(fn: Callable[[T], R], items: Iterable[T], workers: int | None = None):
    """Run fn over items on `workers` threads. Returns [(item, result, exception)] in INPUT
    order; an exception is captured per item and never aborts the rest."""
    items = list(items)
    workers = workers or fetch_workers()

    def one(item):
        try:
            return item, fn(item), None
        except Exception as e:  # noqa: BLE001 — per-ticker isolation is the contract
            return item, None, e

    if workers <= 1 or len(items) <= 1:
        return [one(i) for i in items]
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sbfetch") as ex:
        return list(ex.map(one, items))
