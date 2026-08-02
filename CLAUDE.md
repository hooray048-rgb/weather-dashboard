# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

Flask web app that shows today's and tomorrow's weather forecast (selectable via tabs) and safety alerts (heat,
cold, rain, snow, black ice) for a company's logistics hubs (물류 거점), grouped by regional team. Backend
fetches forecasts from Korea's KMA (기상청) 단기예보 API, backend is deployed to Render.

## Common commands

Setup (Windows, venv already exists at `venv/`):
```
venv\Scripts\activate
pip install -r requirements.txt
```
Copy `.env.example` to `.env` and fill in `WEATHER_SERVICE_KEY` (required) and Gmail settings (optional, only
needed for the email report path).

Run the Flask dev server (port 5000):
```
python app.py
```

Run production-style with gunicorn (as used on Render):
```
gunicorn -c gunicorn.conf.py app:app
```

Run the core weather pipeline standalone (prints JSON for all locations to stdout, and sends an email report if
Gmail env vars are set):
```
python Test.py
```

There is no test suite, linter, or type checker configured in this repo yet.

## Architecture

- **`app.py`** — Flask app factory (`create_app`). Registers the `weather_bp` blueprint, serves `static/index.html`
  at `/`, and exposes `/health`.
- **`config.py`** — `Config` (Flask), `WeatherConfig` (KMA service key), `EmailConfig` (Gmail sender + Teams
  channel email) classes, all loaded from `.env` via `python-dotenv`.
- **`Test.py`** — despite the name, this is the core domain logic module, not a test suite. Contains:
  - `convert_to_grid` — lat/lon → KMA Lambert Conformal Conic grid (nx, ny) conversion.
  - `locations` — hardcoded list of 23 logistics hub names + coordinates.
  - `get_forecast_async` / `process_location` / `run_all_locations_async` — async httpx calls to the KMA
    `getVilageFcst` API, one location at a time, rate-limited via `asyncio.Semaphore(3)` + a 0.3s stagger delay per
    request (tuned for Render's request limits — see git history for prior rate-limit incidents). All three take a
    `days_ahead` (0=today, 1=tomorrow, default 1) and `day_label` (Korean word substituted into alert text, e.g.
    "오늘"/"내일") pair to pick which forecast day is fetched/analyzed.
  - `analyze_safety` — turns raw forecast items into temp range, perceived temperature (heat index in summer,
    wind chill in winter), precipitation/POP/humidity/wind aggregates, and Korean-language safety alerts
    (heatwave, cold snap, rain, snow, black ice); takes `day_label` for the alert wording.
  - `send_email_report` — formats results as plain text and sends via Gmail SMTP; only used by the `__main__` CLI
    path (tomorrow only), not by the web app.
- **`api/weather.py`** — Flask blueprint (`/api/weather/*`) that wraps `Test.py`'s async functions for HTTP use.
  Endpoints take a `?day=today|tomorrow` query param (default `tomorrow`), mapped via `DAY_CONFIG` to a
  `days_ahead`/`day_label` pair. Maintains one module-level in-memory cache per day (`_caches["today"]`,
  `_caches["tomorrow"]`, 5 min TTL each): if a cache is empty it blocks and refreshes synchronously; if stale it
  serves the stale data immediately and kicks off a background thread to refresh, so requests never block on the
  full 23-location fetch. This is why `gunicorn.conf.py` pins `workers = 1` — the cache is per-process and
  wouldn't be shared/consistent across multiple workers.
- **`static/`** — vanilla JS frontend, no build step. `app.js` tracks `currentDay` (`'today'` or `'tomorrow'`,
  defaults to `'today'`), toggled by the tab buttons in `index.html` (`switchDay()`), and fetches
  `/api/weather/all?day=<currentDay>`. Groups locations into 5 hardcoded regional teams (`TEAMS` constant — must
  be kept in sync with `Test.py`'s `locations` names), and renders team-sectioned cards with search/filter UI.

## Notes

- `WEATHER_SERVICE_KEY` must be a valid data.go.kr KMA service key or all forecast requests fail; the app returns
  a 500 with a Korean error message when it's unset.
- Location names are the join key between `Test.py` (`locations`), `api/weather.py` (matches cache results back to
  lat/lon), and `static/app.js` (`TEAMS`) — renaming a location must be updated in all three places.
