# CLAUDE.md — Football Quant Local Platform

## 1. Non-Negotiable Architecture Rules
- **Exclusive Domain (100% Football):** strictly football (soccer) quantitative analysis, match modeling, player props, EV+ detection and paper betting/backtesting. No other sport anywhere.
- **100% Local & $0 Cost:** `SQLite` (WAL) + `FastAPI` + `React/Vite`. No paid services or cloud infrastructure.
- **Strict API ↔ Frontend Separation:** the React frontend **never** calls external sports or odds APIs. It only consumes the local FastAPI backend (`/api/*`), which reads SQLite. External APIs are only called by the background ingestion (bot) when `DATA_MODE=live`.
- **Float64 Precision First:** everything in `backend/core/` is pure IEEE-754 `float64` without intermediate rounding (rounding only in the UI). Every math function validates its inputs (`ValueError`) and passes invariant tests at `1e-12`.
- **Immediate Operation (`DATA_MODE=mock`, default):** `seed_mock.py` deterministically (`seed=42`) creates LaLiga & Premier League (20 teams each, 15 finished matchdays, 2 upcoming, 4 bookmakers, player stats, ~60 settled paper bets).

## 2. Data Modes (mock vs live)
- `DATA_MODE` in `.env` is the **only** source of truth (it is not stored in `bot_settings`; the API cannot change it). Restart the backend after changing it.
- Each mode has its own SQLite file, so data never mixes:
  - mock → `DATABASE_PATH` (default `backend/data/football_quant.db`)
  - live → `LIVE_DATABASE_PATH` (default `backend/data/football_quant_live.db`)
- On live start-up, any `mock_*` rows found in the live DB are purged, and the first bot cycle runs ~5 s after start (then every `BOT_SCAN_INTERVAL_MINUTES`).
- `POST /api/bot/reset-mock` returns 409 in live mode.
- Season: `FOOTBALL_SEASON` (start year, e.g. `2026` = 2026/27) or, if empty, detected from today's date (July–June seasons). Never hardcode a season.

## 3. Live Providers (verified Dec 2026)
- **ESPN public JSON API** (`FOOTBALL_STATS_PROVIDER=espn`, default, no key, unofficial): fixtures/results via `/{esp.1|eng.1}/scoreboard?dates=YYYYMMDD-YYYYMMDD`, team box score + player stats via `/summary?event=`. No team xG, no minutes field (derived from starter/substitution clocks), no matchday field (derived from fixture order). Its CDN rejects browser User-Agents (`ESPN_USER_AGENT`).
- **API-Football v3** (`FOOTBALL_STATS_PROVIDER=api_football`, `API_FOOTBALL_KEY`): the **free plan only covers seasons 2022–2024** (`errors.plan`), so the current season needs a paid plan. Uses `/fixtures?league&season` plus `/fixtures?ids=a-b-…` (max 20 ids, returns statistics incl. `expected_goals` and players) to save quota.
- **The Odds API v4** (`THE_ODDS_API_KEY`): `/odds` costs markets × regions (h2h,totals in eu = 2 credits per league). Soccer player props exist only for **US bookmakers** and only via `/events/{id}/odds` (cost = markets returned × regions; empty answers are free). Real cost is read from `x-requests-last`; `x-requests-remaining` is respected.
- Team names differ across providers: always match with `ingest_utils.team_name_similarity` / `canonical_team_key` (accents, aliases, kickoff ±36 h), never with exact strings.

## 4. Caching Policy & Free-Tier Quotas (`cache_guard.py`)
- Every external call goes through `BaseFootballClient._guarded_request`: TTL check in `api_cache_log`, quota check, logging. Error payloads (e.g. API-Football `errors`) are logged with TTL 0 so they are never treated as cached data.
- TTLs: leagues/squads and past months of fixtures 7 days; matches/stats 12 h (ESPN recent window 2 h); odds `max(6 h, ODDS_REFRESH_HOURS)` (default 12 h); player props 48 h (6 h if the book had no lines yet).
- Hard caps: `api_football` 95 req/day, `goal_api` 950 req/day, `the_odds_api` 480 credits/month **paced by day of month** (`limit × day / days_in_month`), `espn` 2000 req/day courtesy cap. Player props have their own monthly budget (`ODDS_PROPS_MONTHLY_BUDGET`, default 200).
- When a cap is hit, calls are skipped, the reason shows in Control del Bot ("Ingesta live") and local SQLite data keeps being served.

## 5. Modeling Rules
- Predictions for finished matches are backfilled **leak-free**: strengths with `before_dt = kickoff`, only when both teams have ≥ 5 prior league games (`MIN_PRIOR_MATCHES_FOR_BACKFILL`). Never compute a past match's prediction with data from after its kickoff (it inflates Brier / Log-Loss).
- Radar calibration (do not undo): `Prob. Bot = model_weight · model + (1 − model_weight) · Pinnacle no-vig` (consensus fallback), best price per selection, EV band `[min_ev_threshold, max_ev_cap]`, market confirmation (`require_market_edge`).
- Player props settle only once the match has player stats; a player without a row (did not play) is VOID. Closing lines = last snapshot captured before kickoff (`mark_closing_lines`), CLV prefers same bookmaker, then Pinnacle.

## 6. Coding Conventions
- **Python:** 3.11+, type hints, SQLAlchemy 2.0 `Mapped` / `mapped_column`, Pydantic v2 (`ConfigDict(from_attributes=True)`), UTC timestamps (`datetime.now(timezone.utc)`).
- **Math engine (`backend/core/`):** pure, deterministic, side-effect free. `clamp_rho=False` by default in `football_poisson_model`; `bot_engine.py` passes `clamp_rho=True` and records `rho_used`.
- **Player props:** discrete distributions only (Negative Binomial when σ² > 1.05·μ, else Poisson). Never Normal.
- **FastAPI routing:** declare static routes (`/api/players/compare`, `/api/paper-bets/metrics`) before parameterized ones.
- **SQLite:** `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`. `paper_bets.value_bet_id` uses `ondelete="SET NULL"`.
- **Tests never use the network:** provider tests use `httpx.MockTransport` (see `backend/tests/test_live_mode.py`); clients accept a `transport=` argument.
- **Frontend:** pages are lazy-loaded (`React.lazy`) and vendors split in `vite.config.ts`; keep new pages lazy.

## 7. Local Commands
```bash
# Quick start (backend :8000 and frontend :5173)
./start_local.sh

# Backend tests (math, props, API, live mode)
.venv/bin/pytest backend/tests -q

# Backend server manually
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload

# Frontend typecheck & production build
cd frontend && npx tsc --noEmit && npm run build
```
Run `pytest`, `tsc --noEmit` and `npm run build` before every push.
