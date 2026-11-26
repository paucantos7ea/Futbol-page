"""Application configuration loaded via Pydantic v2 BaseSettings."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings for the 100% local Football Quant platform."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATA_MODE: str = "mock"
    FOOTBALL_STATS_PROVIDER: str = "api_football"
    API_FOOTBALL_KEY: str = ""
    GOAL_API_KEY: str = ""
    THE_ODDS_API_KEY: str = ""
    DATABASE_PATH: str = "backend/data/football_quant.db"
    BOT_SCAN_INTERVAL_MINUTES: int = 60
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def resolved_db_path(self) -> Path:
        """Resolve SQLite database path relative to repo root and ensure parent exists."""
        raw = Path(self.DATABASE_PATH)
        db_path = raw if raw.is_absolute() else (REPO_ROOT / raw).resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return db_path

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


settings = Settings()
