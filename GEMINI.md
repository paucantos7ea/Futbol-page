# GEMINI.md — Football Quant Local Platform

## 1. Non-Negotiable Architecture Rules
- **Exclusive Domain (100% Football):** This codebase is strictly for football (soccer) quantitative analysis, match modeling, player props, expected value ($\text{EV+}$) detection, and paper betting/backtesting. Zero references, tables, endpoints, or UI elements for any other sport.
- **100% Local & $0 Cost:** Everything runs locally using `SQLite` (WAL mode) + `FastAPI` + `React/Vite`. Zero paid services or cloud infrastructure.
- **Strict API ↔ Frontend Separation:** The React frontend **NEVER** calls external sports or odds APIs directly. It consumes only our local FastAPI backend (`/api/*`), which reads exclusively from SQLite. External APIs are only invoked in the background by the ingestion/bot service when `DATA_MODE=live`.
- **Float64 Precision First:** All mathematical calculations in `backend/core/` operate strictly in IEEE-754 `float64` without intermediate rounding. Rounding is applied solely for visual presentation in the frontend. Every mathematical function validates inputs (`ValueError` on invalid domains) and must pass unit tests with `1e-12` invariant tolerance.
- **Immediate Operation (`DATA_MODE=mock` default):** On first startup in `mock` mode, `seed_mock.py` deterministically (`seed=42`) populates LaLiga & Premier League (20 teams each, 15 finished matchdays, 2 upcoming matchdays, 4 bookmakers, player stats, and ~60 settled paper bets). Switching to `DATA_MODE=live` via `.env` requires zero code changes.

## 2. Repository Layout
- `backend/`: FastAPI application, SQLite WAL database (`backend/data/football_quant.db`), SQLAlchemy 2.0 models, Pydantic v2 schemas, `core/` quantitative engines, `services/` (API clients, `cache_guard.py`, `seed_mock.py`, `bot_engine.py`), `routers/`, and `tests/`.
- `frontend/`: React 18 + TypeScript + Vite + Tailwind CSS + Recharts + TanStack Query + TanStack Table dark quantitative terminal UI (`tabular-nums` everywhere).
- `.venv/`: Local Python virtual environment.
- `.tools/node/`: Portable Node.js 22 LTS runtime (auto-detected by `start_local.sh`).

## 3. Caching Policy & Free-Tier API Quotas (`cache_guard.py`)
External HTTP requests are strictly gated by `api_cache_log` TTL checks and hard safety caps:
- **TTLs:**
  - Leagues & squads: `7 days` (`604800s`)
  - Matches & player/team stats: `12 hours` (`43200s`)
  - Bookmaker odds snapshots: `6 hours` (`21600s`)
- **Hard Safety Limits:**
  - `api_football` (API-Football v3, header `x-apisports-key`): **95 requests / day**
  - `goal_api` (GOAL API alternative): **950 requests / day**
  - `the_odds_api` (The Odds API v4, `regions=eu`, `markets=h2h,totals`): **480 credits / month**
- When any quota is reached, outgoing HTTP calls are blocked, a warning is logged, and the system gracefully serves local SQLite data.

## 4. Coding Conventions
- **Python:** Python 3.11+, type hints everywhere, SQLAlchemy 2.0 `Mapped` / `mapped_column`, Pydantic v2 `model_config = ConfigDict(from_attributes=True)`, UTC timestamps (`datetime.now(timezone.utc)`).
- **Math Engine (`backend/core/`):** Pure, deterministic, side-effect free. `clamp_rho=False` by default in `football_poisson_model` (raises `ValueError` for out-of-range $\rho$); `bot_engine.py` passes `clamp_rho=True` to clamp extreme matches safely to 95% of valid bounds and records `rho_used`.
- **Player Props (`backend/core/player_props_engine.py`):** Discrete count distributions only (**Negative Binomial** when $\sigma^2 > 1.05 \cdot \mu$, **Poisson** otherwise). Never use Normal distribution.
- **FastAPI Routing:** Always declare static routes (`/api/players/compare`, `/api/paper-bets/metrics`) before parameterized routes (`/{player_id}`, `/{bet_id}`).
- **SQLite FKs:** `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`. `paper_bets.value_bet_id` uses `ondelete="SET NULL"` so bot `value_bets` refreshes never break FK integrity.

## 5. Local Commands
```bash
# Quick start (starts backend :8000 and frontend :5173)
./start_local.sh

# Backend unit & API tests
.venv/bin/pytest backend/tests/test_math_engine.py backend/tests/test_player_props.py backend/tests/test_api.py -v

# Backend server manually
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload

# Frontend typecheck & production build
cd frontend && PATH="../.tools/node/bin:$PATH" npx tsc --noEmit && PATH="../.tools/node/bin:$PATH" npm run build
```
