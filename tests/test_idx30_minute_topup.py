"""IDX30 minute top-up uses the repo token and never logs in (2026-12-08)."""
import importlib.util
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

spec = importlib.util.spec_from_file_location(
    "idx30_topup", Path(__file__).resolve().parents[1] / "scripts" / "ops" / "idx30_minute_topup.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

WIB = ZoneInfo("Asia/Jakarta")
BAR = lambda ts: {"datetime": ts, "open": 1, "high": 2, "low": 1, "close": 2, "volume": "10", "value": 1,
                  "lot": 1, "frequency": "1", "foreign_buy": 0, "foreign_sell": 0}


def test_today_is_skipped_until_after_close_and_weekends_dropped():
    early = datetime(2026, 12, 8, 10, 0, tzinfo=WIB)
    late = datetime(2026, 12, 8, 17, 0, tzinfo=WIB)
    assert m.wanted_days(date(2026, 12, 4), date(2026, 12, 8), early) == [date(2026, 12, 4), date(2026, 12, 7)]
    assert m.wanted_days(date(2026, 12, 4), date(2026, 12, 8), late)[-1] == date(2026, 12, 8)


def test_topup_appends_only_missing_sessions_and_remembers_holidays(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    csv_path = tmp_path / "BBCA_minute_3y.csv"
    csv_path.write_text("datetime,open,high,low,close,volume,value,lot,frequency,foreign_buy,foreign_sell\n"
                        "2026-12-04 09:00:00,1,2,1,2,10,1,1,1,0,0\n")
    calls = []

    def fake_fetch(sym, day, token, now=None):
        calls.append(day.isoformat())
        return [] if day == date(2026, 12, 7) else [BAR("2026-12-08 09:00:00"), BAR("2026-12-08 09:01:00")]

    monkeypatch.setattr(m, "fetch_day", fake_fetch)
    days = [date(2026, 12, 4), date(2026, 12, 7), date(2026, 12, 8)]
    assert m.topup("BBCA", days, "tok", tmp_path) == (2, 1)
    assert calls == ["2026-12-07", "2026-12-08"]                       # 12-04 already on disk
    assert json.loads((tmp_path / "BBCA_minute_3y.csv.empty.json").read_text()) == ["2026-12-07"]
    calls.clear()
    assert m.topup("BBCA", days, "tok", tmp_path) == (0, 0) and calls == []   # fully resumable


def test_auth_failure_raises_and_never_retries_a_login(monkeypatch):
    class R:
        status_code = 401
        text = ""
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: R())
    with pytest.raises(m.AuthError):
        m.fetch_day("BBCA", date(2026, 12, 7), "tok")
