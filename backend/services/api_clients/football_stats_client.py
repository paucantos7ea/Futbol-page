"""Football fixtures & team stats adapter for API-Football v3 and GOAL API."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import League, Match, Team
from backend.services.api_clients.base import BaseFootballClient
from backend.services.cache_guard import TTL_LEAGUES_SQUADS, TTL_MATCHES_STATS

logger = logging.getLogger(__name__)

# API-Football v3 league IDs for LaLiga (140) and Premier League (39)
DEFAULT_API_FOOTBALL_LEAGUES: tuple[dict[str, Any], ...] = (
    {
        "external_id": "api_football:140",
        "api_id": 140,
        "name": "LaLiga",
        "country": "Spain",
        "season": 2025,
    },
    {
        "external_id": "api_football:39",
        "api_id": 39,
        "name": "Premier League",
        "country": "England",
        "season": 2025,
    },
)


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _map_status(short_status: str | None) -> str:
    code = (short_status or "").strip().upper()
    if code in {"FT", "AET", "PEN"}:
        return "FINISHED"
    if code in {"1H", "HT", "2H", "ET", "BT", "P", "LIVE"}:
        return "LIVE"
    if code in {"PST", "CANC", "ABD", "AWD", "WO"}:
        return "CANCELLED"
    return "SCHEDULED"


class FootballStatsClient(BaseFootballClient):
    """Adapter for API-Football v3 (primary) and GOAL API (configurable alternative)."""

    def __init__(self, provider: str | None = None) -> None:
        chosen = (provider or settings.FOOTBALL_STATS_PROVIDER or "api_football").strip().lower()
        if chosen == "goal_api":
            self.api_key = settings.GOAL_API_KEY.strip()
            super().__init__(
                provider="goal_api",
                base_url="https://api.goal-api.com/v1",
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
            )
        else:
            self.api_key = settings.API_FOOTBALL_KEY.strip()
            super().__init__(
                provider="api_football",
                base_url="https://v3.football.api-sports.io",
                headers={"x-apisports-key": self.api_key} if self.api_key else {},
            )

    def sync_leagues_and_matches(self, db: Session) -> dict[str, int]:
        """Synchronize football leagues, teams, and fixtures into SQLite safely."""
        counts = {"leagues": 0, "teams": 0, "matches": 0}
        if not self.api_key:
            logger.info(
                "No API key configured for provider=%s; skipping live football sync.",
                self.provider,
            )
            return counts

        if self.provider == "goal_api":
            return self._sync_goal_api(db, counts)
        return self._sync_api_football(db, counts)

    def _upsert_league(
        self,
        db: Session,
        external_id: str,
        name: str,
        country: str,
        season: str,
    ) -> League:
        league = (
            db.query(League)
            .filter((League.external_id == external_id) | (League.name == name))
            .first()
        )
        if league is None:
            league = League(
                external_id=external_id,
                name=name,
                country=country,
                season=season,
            )
            db.add(league)
            db.flush()
        else:
            league.external_id = external_id
            league.country = country
            league.season = season
        return league

    def _upsert_team(
        self,
        db: Session,
        league_id: int,
        external_id: str,
        name: str,
        crest_url: str | None = None,
    ) -> tuple[Team, bool]:
        team = (
            db.query(Team)
            .filter(
                (Team.external_id == external_id)
                | ((Team.league_id == league_id) & (Team.name == name))
            )
            .first()
        )
        created = False
        if team is None:
            short = "".join(ch for ch in name.upper() if ch.isalpha())[:3] or "CLB"
            team = Team(
                external_id=external_id,
                league_id=league_id,
                name=name,
                short_name=short,
                crest_url=crest_url,
            )
            db.add(team)
            db.flush()
            created = True
        else:
            team.external_id = external_id
            if crest_url:
                team.crest_url = crest_url
        return team, created

    def _sync_api_football(self, db: Session, counts: dict[str, int]) -> dict[str, int]:
        for spec in DEFAULT_API_FOOTBALL_LEAGUES:
            league_payload = self._guarded_get(
                db,
                "/leagues",
                params={"id": spec["api_id"], "season": spec["season"]},
                ttl_seconds=TTL_LEAGUES_SQUADS,
            )
            season_label = f"{spec['season']}/{spec['season'] + 1}"
            league = self._upsert_league(
                db=db,
                external_id=spec["external_id"],
                name=spec["name"],
                country=spec["country"],
                season=season_label,
            )
            if isinstance(league_payload, dict) and league_payload.get("response"):
                counts["leagues"] += 1

            fixtures_payload = self._guarded_get(
                db,
                "/fixtures",
                params={"league": spec["api_id"], "season": spec["season"]},
                ttl_seconds=TTL_MATCHES_STATS,
            )
            if not isinstance(fixtures_payload, dict):
                continue

            for item in fixtures_payload.get("response", []) or []:
                fixture = item.get("fixture") or {}
                teams_raw = item.get("teams") or {}
                goals_raw = item.get("goals") or {}
                league_raw = item.get("league") or {}

                fixture_id = fixture.get("id")
                home_raw = teams_raw.get("home") or {}
                away_raw = teams_raw.get("away") or {}
                if not fixture_id or not home_raw.get("id") or not away_raw.get("id"):
                    continue

                home_team, h_new = self._upsert_team(
                    db,
                    league.id,
                    f"api_football:{home_raw['id']}",
                    str(home_raw.get("name", "Home FC")),
                    home_raw.get("logo"),
                )
                away_team, a_new = self._upsert_team(
                    db,
                    league.id,
                    f"api_football:{away_raw['id']}",
                    str(away_raw.get("name", "Away FC")),
                    away_raw.get("logo"),
                )
                counts["teams"] += int(h_new) + int(a_new)

                ext_match_id = f"api_football:{fixture_id}"
                match = db.query(Match).filter(Match.external_id == ext_match_id).first()
                status_str = _map_status((fixture.get("status") or {}).get("short"))
                round_raw = str(league_raw.get("round") or "1")
                digits = "".join(ch for ch in round_raw if ch.isdigit())
                matchday = int(digits) if digits else 1
                kickoff_str = fixture.get("date")
                kickoff_dt = (
                    _parse_iso_utc(kickoff_str)
                    if isinstance(kickoff_str, str)
                    else datetime.now(timezone.utc)
                )

                if match is None:
                    match = Match(
                        external_id=ext_match_id,
                        league_id=league.id,
                        home_team_id=home_team.id,
                        away_team_id=away_team.id,
                        matchday=matchday,
                        kickoff_utc=kickoff_dt,
                        status=status_str,
                        home_goals=goals_raw.get("home"),
                        away_goals=goals_raw.get("away"),
                    )
                    db.add(match)
                    counts["matches"] += 1
                else:
                    match.kickoff_utc = kickoff_dt
                    match.status = status_str
                    match.home_goals = goals_raw.get("home")
                    match.away_goals = goals_raw.get("away")

        db.commit()
        return counts

    def _sync_goal_api(self, db: Session, counts: dict[str, int]) -> dict[str, int]:
        leagues_payload = self._guarded_get(
            db,
            "/leagues",
            ttl_seconds=TTL_LEAGUES_SQUADS,
        )
        if not isinstance(leagues_payload, dict):
            return counts

        for item in leagues_payload.get("leagues", []) or []:
            ext_id = f"goal_api:{item.get('id')}"
            name = str(item.get("name") or "")
            if not name:
                continue
            league = self._upsert_league(
                db=db,
                external_id=ext_id,
                name=name,
                country=str(item.get("country") or "International"),
                season=str(item.get("season") or "2025/2026"),
            )
            counts["leagues"] += 1

            matches_payload = self._guarded_get(
                db,
                f"/leagues/{item.get('id')}/matches",
                ttl_seconds=TTL_MATCHES_STATS,
            )
            if not isinstance(matches_payload, dict):
                continue

            for m in matches_payload.get("matches", []) or []:
                home_raw = m.get("home_team") or {}
                away_raw = m.get("away_team") or {}
                if not m.get("id") or not home_raw.get("id") or not away_raw.get("id"):
                    continue
                home_team, h_new = self._upsert_team(
                    db, league.id, f"goal_api:{home_raw['id']}", str(home_raw.get("name", "Home"))
                )
                away_team, a_new = self._upsert_team(
                    db, league.id, f"goal_api:{away_raw['id']}", str(away_raw.get("name", "Away"))
                )
                counts["teams"] += int(h_new) + int(a_new)
                ext_match_id = f"goal_api:{m['id']}"
                match = db.query(Match).filter(Match.external_id == ext_match_id).first()
                kickoff_raw = m.get("kickoff_utc")
                kickoff_dt = (
                    _parse_iso_utc(kickoff_raw)
                    if isinstance(kickoff_raw, str)
                    else datetime.now(timezone.utc)
                )
                if match is None:
                    match = Match(
                        external_id=ext_match_id,
                        league_id=league.id,
                        home_team_id=home_team.id,
                        away_team_id=away_team.id,
                        matchday=int(m.get("matchday") or 1),
                        kickoff_utc=kickoff_dt,
                        status=_map_status(m.get("status")),
                        home_goals=m.get("home_goals"),
                        away_goals=m.get("away_goals"),
                    )
                    db.add(match)
                    counts["matches"] += 1
        db.commit()
        return counts
