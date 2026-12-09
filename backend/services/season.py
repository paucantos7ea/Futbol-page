"""Season bounds for live data.

A live database keeps every season it has seen under the same league rows, so league tables,
season totals and matchday numbers must only count the configured season. The demo is a single
season built around today, so it has no bounds.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from backend.config import settings
from backend.models import Match


def season_bounds() -> tuple[datetime, datetime] | None:
    """Kick-off window of the configured season in live mode: 1 July to 1 July (UTC)."""
    if not settings.is_live:
        return None
    year = settings.season_start_year
    return (
        datetime(year, 7, 1, tzinfo=timezone.utc),
        datetime(year + 1, 7, 1, tzinfo=timezone.utc),
    )


def in_season(kickoff_column: Any) -> list[Any]:
    """SQL conditions keeping a kick-off column inside the season (none in the demo)."""
    bounds = season_bounds()
    if bounds is None:
        return []
    start, end = bounds
    return [kickoff_column >= start, kickoff_column < end]


def season_team_ids() -> Any | None:
    """Subquery of the clubs with a fixture this season (None in the demo: every club).

    Relegated clubs keep their rows in a live database; they are left out of tables, squads
    and roster syncs.
    """
    conditions = in_season(Match.kickoff_utc)
    if not conditions:
        return None
    return select(Match.home_team_id).where(*conditions).union(
        select(Match.away_team_id).where(*conditions)
    )
