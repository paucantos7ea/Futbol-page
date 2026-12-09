# CLAUDE.md — Football Quant Local Platform

## 1. Non-Negotiable Architecture Rules
- **Exclusive Domain (100% Football):** strictly football (soccer) quantitative analysis, match modeling, player props, EV+ detection and paper betting/backtesting. No other sport anywhere.
- **100% Local & $0 Cost:** `SQLite` (WAL) + `FastAPI` + `React/Vite`. No paid services or cloud infrastructure.
- **Strict API ↔ Frontend Separation:** the React frontend **never** calls external sports or odds APIs. It only consumes the local FastAPI backend (`/api/*`), which reads SQLite. External APIs are only called by the background ingestion (bot) when `DATA_MODE=live`.
- **Float64 Precision First:** everything in `backend/core/` is pure IEEE-754 `float64` without intermediate rounding (rounding only in the UI). Every math function validates its inputs (`ValueError`) and passes invariant tests at `1e-12`.
- **Immediate Operation (`DATA_MODE=mock`, default):** the demo mixes **real clubs and squads** with **simulated matches**. Real: the 40 LaLiga/Premier clubs of 2026/27, their tables and 1,264 players (name, shirt number, position, age, nationality, availability and league usage) from the ESPN snapshot `backend/services/mock_data/real_squads_2026_27.json`. Simulated (`seed=42`, deterministic): fixtures, results and per-match player lines (15 finished matchdays + 2 upcoming per league, 4 match bookmakers + 4 US prop bookmakers, ~60 settled paper bets), drawn from each player's real usage. **Never invent stats for a real player:** someone with no minutes in the real season (e.g. Rodrygo, injured) never plays in the demo, and the UI labels the mode "DEMO · datos simulados".

## 2. Data Modes (mock vs live)
- `DATA_MODE` in `.env` is the **only** source of truth (it is not stored in `bot_settings`; the API cannot change it). Restart the backend after changing it.
- Each mode has its own SQLite file, so data never mixes:
  - mock → `DATABASE_PATH` (default `backend/data/football_quant.db`)
  - live → `LIVE_DATABASE_PATH` (default `backend/data/football_quant_live.db`)
- On live start-up, any `mock_*` rows found in the live DB are purged, and the first bot cycle runs ~5 s after start (then every `BOT_SCAN_INTERVAL_MINUTES`).
- `POST /api/bot/reset-mock` returns 409 in live mode.
- The demo DB is versioned (`bot_settings.mock_dataset_version` = snapshot version + `SIMULATION_VERSION`). `ensure_mock_dataset` rebuilds it at start-up and in the scheduler when it is empty, outdated or stale (its first upcoming kickoff has passed), keeping the user's bot settings. **Bump `SIMULATION_VERSION` whenever the simulation changes.**
- The simulation reads the bot settings it keeps (rho, prior `n0`, `model_weight`, EV band, `require_market_edge`, Kelly, max stake, bankroll), so a rebuild never mixes defaults with the user's parameters; `POST /api/bot/reset-mock` restores the defaults. Before wiping a file that holds non-demo leagues (an old shared mock/live DB), the seed saves a SQLite copy `<name>.backup-YYYYmmdd-HHMMSS<ext>` next to it (`bot_settings.mock_backup_path`, warned in Control del Bot).
- Demo simulation invariants (tested in `test_demo_consistency.py`): player stats add up to the team's per match; a player with no real minutes never plays; every side always has a goalkeeper (a sent-off keeper is replaced by a reserve with real minutes, or the red card is not simulated); demo paper bets are priced at placement (opening price = closing no-vig moved by `LINE_MOVE_SD`/`PROP_LINE_MOVE_SD` in log-odds, per-book error and stale soft lines) and settle with `player_stat_value`, so their CLV is not trivially positive.
- Season: `FOOTBALL_SEASON` (start year, e.g. `2026` = 2026/27) or, if empty, detected from today's date (July–June seasons). Never hardcode a season.
- In live mode a DB keeps every season it has seen, so screens only count the configured season (kickoff from 1 July to 1 July UTC, `backend/services/season.py`): `in_season(...)` for match lists, tables, team analytics and player season totals, `season_team_ids()` for clubs, squads and roster syncs (relegated clubs drop out). The model itself (strengths, Elo, prop history) may use older matches. In the demo these helpers are no-ops.

## 3. Live Providers (verified Dec 2026)
- **ESPN public JSON API** (`FOOTBALL_STATS_PROVIDER=espn`, default, no key, unofficial): fixtures/results via `/{esp.1|eng.1}/scoreboard?dates=YYYYMMDD-YYYYMMDD`, team box score + player stats via `/summary?event=`, club squads via `/{slug}/teams/{id}/roster` (once a day: shirt numbers, ages, nationality, injuries/suspensions). No team xG, no minutes field (derived from starter/substitution clocks), no matchday field (derived from fixture order). Its CDN (Akamai) rejects browser User-Agents and may return HTTP 403 depending on host/IP (`ESPN_USER_AGENT`). The roster's injury fields were inferred from public examples, not verified against a live answer.
- **Squad membership:** the synced roster is the authority (`players.in_squad`, `availability`, `status_note`); a full roster (≥ `ROSTER_MIN_ATHLETES` = 11 athletes) marks missing players `in_squad=False`, a shorter answer marks nobody. Box scores are history: `upsert_box_score_player` only moves a player to another club when that match is newer than anything else known about him; a new player from a box score is `in_squad=False` only if a full roster of that club was synced after the match (`club_roster_synced_after`), and a player who plays for his club after the last full roster that left him out is put back in the squad.
- **ESPN ingestion is per event:** one bad event is rolled back and logged without losing the rest of the window, and that scoreboard batch's cache entry (range or daily fallback) is expired (`expire_cached_call`) so the next cycle retries it (same on failed rosters/summaries). A finished match with incomplete player stats keeps being re-fetched for `PLAYER_STATS_GRACE` (7 days) (`needs_player_stats`), and old stat-less matches are skipped once a post-grace `/summary` call already succeeded (`has_successful_call_since`).
- **API-Football v3** (`FOOTBALL_STATS_PROVIDER=api_football`, `API_FOOTBALL_KEY`): the **free plan only covers seasons 2022–2024** (`errors.plan`), so the current season needs a paid plan. Uses `/fixtures?league&season` plus `/fixtures?ids=a-b-…` (max 20 ids, returns statistics incl. `expected_goals` and players) to save quota. Stat batches stop while fewer than `API_FOOTBALL_DAILY_RESERVE` (6) requests of the day would remain, so the fixture list can always be refreshed.
- **The Odds API v4** (`THE_ODDS_API_KEY`): `/odds` costs markets × regions (h2h,totals in eu = 2 credits per league). Soccer player props exist only for **US bookmakers** and only via `/events/{id}/odds` (cost = markets returned × regions; empty answers are free). Real cost is read from `x-requests-last`; `x-requests-remaining` is respected.
- Team names differ across providers: always match with `ingest_utils.team_name_similarity` / `canonical_team_key` (accents, aliases, kickoff ±36 h), never with exact strings.
- Bookmaker player names (`odds_api_client.match_player_by_name`): rules from strictest to loosest (exact, one name contains the other, first initial + surname, one-word name, single-name player), each tried first on the two clubs' current squads and then on all their players (out of squad included). The same surname with another first name ("Pau Torres" vs "Ferran Torres") never matches, and if two players fit the same rule the line is skipped, never guessed.

## 4. Caching Policy & Free-Tier Quotas (`cache_guard.py`)
- Every external call goes through `BaseFootballClient._guarded_request`: TTL check in `api_cache_log`, quota check, logging. Error payloads (e.g. API-Football `errors`) are logged with TTL 0 so they are never treated as cached data.
- TTLs: leagues and past months of fixtures 7 days; club rosters 24 h (`TTL_ROSTERS`); matches/stats 12 h (ESPN recent window 2 h); odds `max(6 h, ODDS_REFRESH_HOURS)` (default 12 h); player props 48 h (6 h if the book had no lines yet).
- Hard caps: `api_football` 95 req/day, `goal_api` 950 req/day, `the_odds_api` 480 credits/month **paced by day of month** (`limit × day / days_in_month`), `espn` 2000 req/day courtesy cap. Player props have their own monthly budget (`ODDS_PROPS_MONTHLY_BUDGET`, default 200).
- When a cap is hit, calls are skipped, the reason shows in Control del Bot ("Ingesta live") and local SQLite data keeps being served.

## 5. Modeling Rules
- Predictions for finished matches are backfilled **leak-free**: hierarchical Empirical Bayes team strengths (overall venue-normalized strength shrunk with `bayesian_prior_n0`, default `10.0`, then venue-specific home/away shrunk toward that team prior with `3 * n0`) with `before_dt = kickoff`, only when both teams have ≥ 5 prior league games (`MIN_PRIOR_MATCHES_FOR_BACKFILL`). Never compute a past match's prediction with data from after its kickoff (it inflates Brier / Log-Loss).
- Radar calibration (do not undo): `Prob. Bot = model_weight · model + (1 − model_weight) · Pinnacle no-vig` (consensus fallback), best price per selection, EV band `[min_ev_threshold, max_ev_cap]`, market confirmation (`require_market_edge`). Model probabilities within `NEAR_CERTAIN_PROB` (0.5 %) of 0 or 1 are never priced (radar and match page, both match markets and player props).
- Odds history is kept, but only the latest capture per (match, match markets | props) is current (`current_snapshots`, captures within `CAPTURE_BATCH_WINDOW` = 10 min of the newest): a line a bookmaker withdrew is neither a radar pick, a price on the match page nor a closing line.
- Only matches that have not kicked off get new predictions and value bets, and the active value bet count only includes those.
- Player props settle only once the match has player stats; a player without a row (did not play) is VOID. Closing lines = last snapshot captured before kickoff (`mark_closing_lines`), CLV prefers same bookmaker, then Pinnacle, and only uses a snapshot captured **after** the bet was placed (otherwise CLV is empty, never 0). The API returns CLV already in percent.
- Paper bets: refused once the match has started (409); market, selection and line must be coherent (`1X2` HOME/DRAW/AWAY and `BTTS` YES/NO without a line, `OU_x.5` OVER/UNDER with no line or the market's own, props OVER/UNDER with a player and a finite line ≥ 0) and a prop player must belong to one of the two teams (400, with the reason in `detail`). `value_bet_id` is only linked when that value bet has the same match, player, market, selection and line.
- Double chance on the match page is derived from the 1X2 cards (model, fair market and Prob. Bot are sums of the two 1X2 probabilities), never priced separately.
- Prop history is the player's last `MODEL_HISTORY_MATCHES` (20) matches **played** (`minutes_played > 0`); expected minutes = average of his recent appearances; cameos under 10 minutes are not rescaled per 90. Card markets count yellow **or** red everywhere (`player_stat_value`, `player_stat_record`).
- Injured, suspended (`UNAVAILABLE_STATUSES`, exposed via `/api/bot/status` and `is_priceable` on players) or out-of-squad players are never priced. The radar only lists matches that have not kicked off, and paper bets are refused once a match has started (409) or for a player outside both teams (400). VOID bets are excluded from ROI/Yield staked denominators.
- One number, one formula: the match page (`market_cards`, player props), the radar and the players lab reuse the bot's helpers (`blended_probability`, `market_reference_novig`, `best_price_by_selection`, `prediction_prob_for_selection`, `player_stat_record`), with time-decay anchored deterministically to `before_dt` or the latest finished kickoff so projections match to `1e-12` across screens.
- Elo (`teams.elo_rating`) is replayed from finished results each cycle (`update_elo_ratings`: K=20, home advantage 65, World Football goal multiplier, zero-sum from 1500).

## 6. Coding Conventions
- **Python:** 3.11+, type hints, SQLAlchemy 2.0 `Mapped` / `mapped_column`, Pydantic v2 (`ConfigDict(from_attributes=True)`), UTC timestamps (`datetime.now(timezone.utc)`).
- **Math engine (`backend/core/`):** pure, deterministic, side-effect free. `clamp_rho=False` by default in `football_poisson_model`; `bot_engine.py` passes `clamp_rho=True` and records `rho_used`.
- **Player props:** discrete distributions only (Negative Binomial when σ² > 1.05·μ, else Poisson). Never Normal.
- **FastAPI routing:** declare static routes (`/api/players/compare`, `/api/paper-bets/metrics`) before parameterized ones.
- **SQLite:** `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=15000;`. `paper_bets.value_bet_id` uses `ondelete="SET NULL"`. `create_all` never alters an existing table: a new column also goes in `database._ADDED_COLUMNS` so `migrate_db` adds it to older databases.
- **Tests never use the network:** provider tests use `httpx.MockTransport` (see `backend/tests/test_live_mode.py`); clients accept a `transport=` argument.
- **Frontend:** pages are lazy-loaded (`React.lazy`) and vendors split in `vite.config.ts`; keep new pages lazy. UI text is Spanish; filters send the backend's own market codes (`1X2`, `OU_2.5`, `BTTS`, `PLAYER_SHOTS`…); API datetimes are UTC and go through `parseApiDate` / `formatKickoff` (local time). Only real radar picks carry the VALUE badge; "Simular" is offered only for priced selections and is checked against kickoff at click time; the mode label stays neutral until `/api/bot/status` answers (never assume DEMO); queries show an error state instead of an empty one when the backend fails.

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
