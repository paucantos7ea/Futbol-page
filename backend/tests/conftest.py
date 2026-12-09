"""Test isolation: the suite never reads the developer's .env nor calls external APIs.

This runs before any test module imports backend.database, so the SQLAlchemy engine is built
for mock mode even when the local .env says DATA_MODE=live.
"""

from backend.config import Settings, settings

_defaults = Settings(_env_file=None)
for _name in Settings.model_fields:
    setattr(settings, _name, getattr(_defaults, _name))
settings.DATA_MODE = "mock"
settings.API_FOOTBALL_KEY = ""
settings.GOAL_API_KEY = ""
settings.THE_ODDS_API_KEY = ""
