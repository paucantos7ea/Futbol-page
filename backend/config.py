"""Application configuration loaded via Pydantic v2 BaseSettings."""

from datetime import date, datetime, timezone
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent


def current_season_start_year(today: date | None = None) -> int:
    """Return the starting year of the current European football season.

    Seasons run from July to June, so 2026-12-09 belongs to 2026/27 (2026) and
    2027-03-01 still belongs to 2026/27 (2026).
    """
    ref = today or datetime.now(timezone.utc).date()
    return ref.year if ref.month >= 7 else ref.year - 1


def _parse_bool(raw: str | bool) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


class Settings(BaseSettings):
    """Runtime settings for the 100% local Football Quant platform."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    # The .env file is the single source of truth for the data mode (mock | live).
    DATA_MODE: str = "mock"
    # espn (free, no key, current season) | api_football (key; free plan only covers past
    # seasons) | goal_api
    FOOTBALL_STATS_PROVIDER: str = "espn"
    API_FOOTBALL_KEY: str = ""
    GOAL_API_KEY: str = ""
    THE_ODDS_API_KEY: str = ""
    # Season start year (2026 = 2026/27). Empty = detected from today's date.
    FOOTBALL_SEASON: str = ""
    DATABASE_PATH: str = "backend/data/football_quant.db"
    # Live data lives in its own SQLite file so mock and live data never mix.
    LIVE_DATABASE_PATH: str = "backend/data/football_quant_live.db"
    BOT_SCAN_INTERVAL_MINUTES: int = 60
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ESPN public JSON API (no key). Its CDN rejects browser-like User-Agents.
    ESPN_USER_AGENT: str = "football-quant-local/1.0 (+https://github.com)"
    # Max match-detail downloads (ESPN summaries / API-Football id batches) per bot cycle.
    STATS_MAX_DETAIL_REQUESTS_PER_CYCLE: int = 60

    # The Odds API (free plan: 500 credits/month; this app caps itself at 480).
    ODDS_REGIONS: str = "eu"
    ODDS_REFRESH_HOURS: float = 12.0
    ODDS_PLAYER_PROPS: str = "true"
    # Soccer player props are only offered by US bookmakers on The Odds API.
    ODDS_PROPS_REGIONS: str = "us"
    ODDS_PROPS_MARKETS: str = "player_shots,player_shots_on_target"
    ODDS_PROPS_HOURS_AHEAD: int = 36
    ODDS_PROPS_MONTHLY_BUDGET: int = 200

    @property
    def data_mode(self) -> str:
        """Normalized data mode: 'live' or 'mock' (anything else falls back to mock)."""
        mode = (self.DATA_MODE or "").strip().lower()
        return mode if mode in {"mock", "live"} else "mock"

    @property
    def is_live(self) -> bool:
        return self.data_mode == "live"

    @property
    def stats_provider(self) -> str:
        provider = (self.FOOTBALL_STATS_PROVIDER or "espn").strip().lower()
        return provider if provider in {"espn", "api_football", "goal_api"} else "espn"

    @property
    def season_start_year(self) -> int:
        """Configured season start year, or the current season when FOOTBALL_SEASON is empty."""
        raw = (self.FOOTBALL_SEASON or "").strip()
        digits = "".join(ch for ch in raw[:4] if ch.isdigit())
        if len(digits) == 4:
            return int(digits)
        return current_season_start_year()

    @property
    def season_label(self) -> str:
        year = self.season_start_year
        return f"{year}/{year + 1}"

    @property
    def odds_player_props_enabled(self) -> bool:
        return _parse_bool(self.ODDS_PLAYER_PROPS)

    @property
    def resolved_db_path(self) -> Path:
        """Resolve the SQLite path for the active data mode and ensure its folder exists."""
        raw = Path(self.LIVE_DATABASE_PATH if self.is_live else self.DATABASE_PATH)
        db_path = raw if raw.is_absolute() else (REPO_ROOT / raw).resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return db_path

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


settings = Settings()
