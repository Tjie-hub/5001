---
name: tick-scrape
description: Scrape Stockbit web data (running-trade ticks, trade book, broker summary, orderbook, news) through a saved logged-in Chrome session using patchright. Use when asked to scrape or pull ticks, tradebook, broker activity/summary, or symbol news from Stockbit web, or to log in to Stockbit web by hand/OTP.
---

# tick-scrape — Stockbit web scraper (patchright)

Pulls tick-level and flow data from Stockbit's web API using a persistent, logged-in
Chrome profile. Separate from the `.stockbit_token` / `auto_token.py` path (see `repo-ops`):
this one uses **browser cookies**, not the bearer token, so it works for web-only endpoints.

## What it fetches (per symbol -> `<SYMBOL>/*.json`)
| file | endpoint (`exodus.api.stockbit.com`) |
|---|---|
| `running_trade_ticks` | `/order-trade/running-trade?symbols=S&limit=80` — paginated back with `&trade_number=<last>` cursor (80/page, `MAX_TICK_PAGES=500`) |
| `running_trade_chart` | `/order-trade/running-trade/chart/S?period=RT_PERIOD_LAST_1_DAY...` |
| `trade_book_1m` | `/order-trade/trade-book/chart?symbol=S&time_interval=1m` |
| `broker_summary_today` / `_prev` | `/marketdetectors/S?from=D&to=D&...` (date range; `period=` enums return 400) |
| `news` | `/stream/v4/timeline/symbol/S?category=STREAM_CATEGORY_NEWS` |
| `orderbook`, `info`, `historical_summary`, `intraday_price` | price-feed / emitten / chartbit |
Market-wide in `_market/`: `broker_top`, `trending`, `running_trade_market`.

## One-time setup
```bash
python3 -m venv ~/.venvs/stockbit && ~/.venvs/stockbit/bin/pip install patchright keyring
~/.venvs/stockbit/bin/patchright install chrome     # only if google-chrome is missing
cd .claude/skills/tick-scrape/scripts
# Optional: store password in the OS keyring (gnome-keyring). RUN BY THE USER so the
# password never enters chat:   ! ~/.venvs/stockbit/bin/python stockbit_creds.py set
```
Needs a desktop session (DISPLAY set, gnome-keyring reachable) — Chrome runs headed.
(The existing `~/orca/projects/Ubuntu/.venv` already has both packages and works too.)

## Usage
```bash
cd .claude/skills/tick-scrape/scripts
PY=~/.venvs/stockbit/bin/python
$PY stockbit_login.py                 # reuse session; else autofill keyring creds; user taps OTP on phone
$PY scrape_stockbit.py BBCA BBRI      # default symbols: BBCA BBRI BMRI TLKM ASII
```
Output: `$STOCKBIT_OUT` (default `~/stockbit-scrape-data`)`/<timestamp>/`. Never written into the repo.
`stockbit_login.py` prints `ALREADY_LOGGED_IN`, `LOGIN_SUCCESS` or `FAILED:` — report that to the user.

## Rules
- **Never store or print the password or cookies.** Password lives only in the keyring; the session is the
  Chrome profile `~/.config/patchright-agent-profile` (chmod 700, keyring-encrypted). Chrome's own password manager is disabled.
- Login = user fills/approves OTP; the agent only reports success/failure. If the session expired, run `stockbit_login.py`.
- Auth is **cookie-based** (no Authorization header). Scrape via `page.context.request.get(...)` after loading a stockbit.com page.
- In patchright's sync API, response handlers only run during `page.wait_for_timeout(...)`, not `time.sleep` — use the former when capturing XHR.
- Broker summary for *today* is empty until after the close (~16:00 WIB); use `_prev` before then.
- The profile can be opened by one Chrome at a time (`RuntimeError: profile is already open`) — never run two scripts in parallel.
- Keep requests modest (sequential, one session); this is the user's own account — don't hammer endpoints.
- Run scrapes outside the live scheduler/engine hot path; this is research/backfill data, not an engine input.
