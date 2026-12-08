#!/usr/bin/env python3
"""IDX30 1-minute candle top-up on the repo's own Stockbit token (2026-12-08).

WHY THIS REPLACES update_idx30.sh + the stockbit-fetch skill's 18:30 `autologin`:
a Stockbit credential login revokes the account's OTHER sessions. The skill's
daily autologin therefore killed `.stockbit_token` ~1h45m before the 20:15
broker-flow / 20:20 corporate-actions / 20:25 insider / 20:30 broker-period jobs,
which then failed every evening ("Token Stockbit expired") from 2026-11-27.
`/chartbit/{sym}/price/intraday` accepts the repo bearer token, so this job needs
no second login. It never logs in: a 401/403 exits 1 (cron_wrap alerts) and
leaves token renewal to auto_token.py, the single owner of the session.

Resumable: sessions already in a ticker's CSV are skipped; weekdays that return
no candles (market holidays) are remembered in <csv>.empty.json. Today is only
fetched after the 16:30 WIB close — earlier it would be a partial session.
"""
from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.getenv("IDX30_DATA_DIR", "/home/tjiesar/orca/projects/IDX/data"))
BASE = "https://exodus.stockbit.com"
WIB = ZoneInfo("Asia/Jakarta")
FIELDS = ["datetime", "open", "high", "low", "close", "volume", "value", "lot",
          "frequency", "foreign_buy", "foreign_sell"]
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
           "Origin": "https://stockbit.com", "Referer": "https://stockbit.com/"}
PAUSE = 0.3


class AuthError(RuntimeError):
    pass


def tickers(path: Path) -> list[str]:
    return [ln.strip() for ln in path.read_text().splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def fetch_day(sym: str, day: date, token: str, now: datetime | None = None) -> list[dict]:
    """One session of 1-min candles. API convention: from = NEWER bound, to = OLDER bound."""
    now = now or datetime.now(WIB)
    start = datetime.combine(day, dtime(0), WIB)
    upper = min(start + timedelta(days=1), now)
    for attempt in (1, 2):
        r = requests.get(f"{BASE}/chartbit/{sym}/price/intraday",
                         params={"from": int(upper.timestamp()), "to": int(start.timestamp()), "limit": 0},
                         headers={**HEADERS, "Authorization": f"Bearer {token}"}, timeout=30)
        if r.status_code in (401, 403):
            raise AuthError(f"HTTP {r.status_code} for {sym}")
        if r.status_code in (429, 500, 502, 503) and attempt == 1:
            time.sleep(3)
            continue
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code} for {sym} {day}: {r.text[:120]}")
        return ((r.json().get("data") or {}).get("chartbit")) or []
    return []


def wanted_days(start: date, end: date, now: datetime) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5 and not (d == now.date() and now.time() < dtime(16, 30)):
            out.append(d)
        d += timedelta(days=1)
    return out


def have_days(csv_path: Path) -> set[str]:
    if not csv_path.exists():
        return set()
    with csv_path.open() as f:
        return {row[0][:10] for row in csv.reader(f) if row and row[0] != "datetime"}


def topup(sym: str, days: list[date], token: str, data_dir: Path = DATA) -> tuple[int, int]:
    """Append missing sessions for one ticker. Returns (bars added, sessions added)."""
    path = data_dir / f"{sym}_minute_3y.csv"
    side = Path(str(path) + ".empty.json")
    empty = set(json.loads(side.read_text())) if side.exists() else set()
    have = have_days(path)
    added = sessions = 0
    for d in days:
        iso = d.isoformat()
        if iso in have or iso in empty:
            continue
        bars = sorted(fetch_day(sym, d, token), key=lambda b: b["datetime"])
        time.sleep(PAUSE)
        if not bars:
            empty.add(iso)
            continue
        new_file = not path.exists()
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            if new_file:
                w.writeheader()
            w.writerows(bars)
        added += len(bars)
        sessions += 1
    side.write_text(json.dumps(sorted(empty)))
    return added, sessions


def main() -> int:
    token = (ROOT / ".stockbit_token").read_text().strip()
    now = datetime.now(WIB)
    window = int(os.getenv("IDX30_WINDOW_DAYS", "10"))
    days = wanted_days(now.date() - timedelta(days=window), now.date(), now)
    failed = []
    for sym in tickers(DATA / "idx30_tickers.txt"):
        try:
            bars, sess = topup(sym, days, token)
            print(f"{sym}: +{bars} bars / {sess} session(s)", flush=True)
        except AuthError as e:
            print(f"AUTH FAILED ({e}) - token revoked; auto_token.py owns renewal", file=sys.stderr)
            return 1
        except Exception as e:  # one ticker must not abort the other 29
            failed.append(sym)
            print(f"{sym}: FAILED {type(e).__name__}: {e}", file=sys.stderr)
    if failed:
        print(f"failed tickers: {failed}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
