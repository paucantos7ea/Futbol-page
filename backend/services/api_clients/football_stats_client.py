"""Football fixtures & stats adapters: API-Football v3, GOAL API and the ESPN factory."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Match, Player
from backend.services.api_clients.base import BaseFootballClient
from backend.services.api_clients.ingest_utils import (
    PLAYER_STATS_GRACE,
    SyncReport,
    map_position,
    needs_player_stats,
    parse_iso_utc,
    replace_player_match_stats,
    sides_with_player_stats,
    to_float,
    to_int,
    upsert_box_score_player,
    upsert_league,
    upsert_team,
)
from backend.services.cache_guard import TTL_LEAGUES_SQUADS, TTL_MATCHES_STATS, can_spend_quota
from backend.services.season import in_season

logger = logging.getLogger(__name__)

# API-Football v3 league IDs for LaLiga (140) and Premier League (39). The season is resolved at
# runtime (FOOTBALL_SEASON or the current season), never hardcoded.
DEFAULT_API_FOOTBALL_LEAGUES: tuple[dict[str, Any], ...] = (
    {"external_id": "api_football:140", "api_id": 140, "name": "LaLiga", "country": "Spain"},
    {"external_id": "api_football:39", "api_id": 39, "name": "Premier League", "country": "England"},
)

# fixtures?ids= accepts up to 20 ids and returns events, lineups, statistics and players.
API_FOOTBALL_IDS_PER_REQUEST = 20
# Daily requests kept in reserve for the fixture list refresh of both leagues.
API_FOOTBALL_DAILY_RESERVE = 6


def _parse_iso_utc(raw: str) -> datetime:
    parsed = parse_iso_utc(raw)
    return parsed if parsed is not None else datetime.now(timezone.utc)


def _map_status(short_status: str | None) -> str:
    code = (short_status or "").strip().upper()
    if code in {"FT", "AET", "PEN"}:
        return "FINISHED"
    if code in {"1H", "HT", "2H", "ET", "BT", "P", "LIVE", "SUSP", "INT"}:
        return "LIVE"
    if code in {"PST", "CANC", "ABD", "AWD", "WO"}:
        return "CANCELLED"
    return "SCHEDULED"


def _api_football_error_text(errors: Any) -> str | None:
    if not errors:
        return None
    if isinstance(errors, dict):
        parts = [f"{k}: {v}" for k, v in errors.items() if v]
    elif isinstance(errors, list):
        parts = []
        for item in errors:
            if isinstance(item, dict):
                parts.extend(f"{k}: {v}" for k, v in item.items() if v)
            elif item:
                parts.append(str(item))
    else:
        parts = [str(errors)]
    return "; ".join(parts) or None


class FootballStatsClient(BaseFootballClient):
    """Adapter for API-Football v3 (key required) and GOAL API (legacy alternative)."""

    remaining_header = "x-ratelimit-requests-remaining"

    def __init__(
        self,
        provider: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        chosen = (provider or settings.stats_provider or "api_football").strip().lower()
        if chosen == "goal_api":
            self.api_key = settings.GOAL_API_KEY.strip()
            super().__init__(
                provider="goal_api",
                base_url="https://api.goal-api.com/v1",
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                transport=transport,
            )
        else:
            self.api_key = settings.API_FOOTBALL_KEY.strip()
            super().__init__(
                provider="api_football",
                base_url="https://v3.football.api-sports.io",
                headers={"x-apisports-key": self.api_key} if self.api_key else {},
                transport=transport,
            )

    def _extract_api_error(self, payload: dict[str, Any] | list[Any]) -> str | None:
        if self.provider == "api_football" and isinstance(payload, dict):
            return _api_football_error_text(payload.get("errors"))
        return None

    def sync_leagues_and_matches(self, db: Session) -> dict[str, int]:
        """Backward-compatible entrypoint returning simple counts."""
        report = self.sync(db, SyncReport(provider=self.provider))
        return {
            "leagues": report.leagues,
            "teams": report.teams_created,
            "matches": report.matches_created,
        }

    def sync(self, db: Session, report: SyncReport) -> SyncReport:
        """Synchronize leagues, fixtures and (API-Football) match/player statistics."""
        if not self.api_key:
            key_name = "GOAL_API_KEY" if self.provider == "goal_api" else "API_FOOTBALL_KEY"
            report.add_error(f"Falta {key_name} en .env; no se descargan partidos.")
            return report
        if self.provider == "goal_api":
            self._sync_goal_api(db, report)
            return report
        self._sync_api_football(db, report)
        return report

    # ------------------------------------------------------------------ API-Football
    def _sync_api_football(self, db: Session, report: SyncReport) -> None:
        season = settings.season_start_year
        for spec in DEFAULT_API_FOOTBALL_LEAGUES:
            league = upsert_league(
                db=db,
                external_id=spec["external_id"],
                name=spec["name"],
                country=spec["country"],
                season=settings.season_label,
            )
            report.leagues += 1

            result = self._guarded_request(
                db,
                "/fixtures",
                params={"league": spec["api_id"], "season": season},
                ttl_seconds=TTL_MATCHES_STATS,
            )
            if result.status not in {"cached", "quota"}:
                report.requests += 1
            if result.status == "api_error":
                report.add_error(self._explain_error(result.error or "", season))
                db.commit()
                return  # plan or key problems affect every call: stop spending quota
            if result.status == "quota":
                report.add_error("API-Football: tope diario de 95 peticiones alcanzado.")
                break
            if result.status in {"http_error", "invalid_json"}:
                report.add_error(f"API-Football /fixtures: {result.error}")
                continue
            if result.ok and isinstance(result.payload, dict):
                for item in result.payload.get("response", []) or []:
                    self._ingest_fixture(db, league.id, item, report)
            db.commit()

        self._sync_api_football_details(db, report)
        db.commit()

    @staticmethod
    def _explain_error(error: str, season: int) -> str:
        lowered = error.lower()
        if "plan" in lowered and "season" in lowered:
            return (
                f"API-Football: tu plan no da acceso a la temporada {season}/{season + 1} "
                f"({error}). El plan gratis solo cubre temporadas pasadas: usa "
                "FOOTBALL_STATS_PROVIDER=espn o un plan de pago."
            )
        if "token" in lowered or "key" in lowered:
            return f"API-Football: clave no válida ({error})."
        if "ratelimit" in lowered or "too many" in lowered:
            return f"API-Football: límite de peticiones alcanzado ({error})."
        return f"API-Football: {error}"

    def _ingest_fixture(
        self,
        db: Session,
        league_id: int,
        item: dict[str, Any],
        report: SyncReport,
    ) -> Match | None:
        fixture = item.get("fixture") or {}
        teams_raw = item.get("teams") or {}
        goals_raw = item.get("goals") or {}
        league_raw = item.get("league") or {}

        fixture_id = fixture.get("id")
        home_raw = teams_raw.get("home") or {}
        away_raw = teams_raw.get("away") or {}
        if not fixture_id or not home_raw.get("id") or not away_raw.get("id"):
            return None

        home_team, h_new = upsert_team(
            db,
            league_id,
            f"api_football:{home_raw['id']}",
            str(home_raw.get("name", "Home FC")),
            crest_url=home_raw.get("logo"),
        )
        away_team, a_new = upsert_team(
            db,
            league_id,
            f"api_football:{away_raw['id']}",
            str(away_raw.get("name", "Away FC")),
            crest_url=away_raw.get("logo"),
        )
        report.teams_created += int(h_new) + int(a_new)

        ext_match_id = f"api_football:{fixture_id}"
        match = db.query(Match).filter(Match.external_id == ext_match_id).first()
        status_str = _map_status((fixture.get("status") or {}).get("short"))
        round_raw = str(league_raw.get("round") or "1")
        digits = "".join(ch for ch in round_raw.rsplit("-", 1)[-1] if ch.isdigit())
        matchday = int(digits) if digits else 1
        kickoff_str = fixture.get("date")
        kickoff_dt = (
            _parse_iso_utc(kickoff_str)
            if isinstance(kickoff_str, str)
            else datetime.now(timezone.utc)
        )
        home_goals = to_int(goals_raw.get("home"))
        away_goals = to_int(goals_raw.get("away"))

        if match is None:
            match = Match(
                external_id=ext_match_id,
                league_id=league_id,
                home_team_id=home_team.id,
                away_team_id=away_team.id,
                matchday=matchday,
                kickoff_utc=kickoff_dt,
                status=status_str,
                home_goals=home_goals,
                away_goals=away_goals,
            )
            db.add(match)
            db.flush()
            report.matches_created += 1
        else:
            changed = (
                match.status != status_str
                or match.home_goals != home_goals
                or match.away_goals != away_goals
            )
            match.matchday = matchday
            match.kickoff_utc = kickoff_dt
            match.status = status_str
            match.home_goals = home_goals
            match.away_goals = away_goals
            report.matches_updated += int(changed)

        if item.get("statistics") or item.get("players"):
            report.player_stats_rows += self._ingest_fixture_details(db, match, item)
        return match

    def _ingest_fixture_details(self, db: Session, match: Match, item: dict[str, Any]) -> int:
        """Store team statistics (incl. xG) and player statistics of a fixtures?ids= item."""
        home_ext = (match.home_team.external_id or "") if match.home_team else ""
        away_ext = (match.away_team.external_id or "") if match.away_team else ""

        def side_for(team_raw: dict[str, Any]) -> str | None:
            ext = f"api_football:{team_raw.get('id')}"
            if ext == home_ext:
                return "home"
            if ext == away_ext:
                return "away"
            return None

        for block in item.get("statistics") or []:
            side = side_for(block.get("team") or {})
            if side is None:
                continue
            stats = {
                str(s.get("type") or "").strip().lower(): s.get("value")
                for s in block.get("statistics") or []
                if isinstance(s, dict)
            }
            values: dict[str, Any] = {
                "shots": to_int(stats.get("total shots")),
                "shots_on_target": to_int(stats.get("shots on goal")),
                "corners": to_int(stats.get("corner kicks")),
                "yellow_cards": to_int(stats.get("yellow cards")),
                "xg": to_float(stats.get("expected_goals")),
            }
            # A team with no cards gets null from the API: store 0 once stats exist.
            if values["yellow_cards"] is None and stats:
                values["yellow_cards"] = 0
            for key, val in values.items():
                if val is not None:
                    setattr(match, f"{side}_{key}", val)

        rows: list[dict[str, Any]] = []
        for block in item.get("players") or []:
            side = side_for(block.get("team") or {})
            if side is None:
                continue
            team_id = match.home_team_id if side == "home" else match.away_team_id
            for entry in block.get("players") or []:
                player_raw = entry.get("player") or {}
                stat_list = entry.get("statistics") or [{}]
                st = stat_list[0] if isinstance(stat_list[0], dict) else {}
                games = st.get("games") or {}
                minutes = to_int(games.get("minutes")) or 0
                if not player_raw.get("id") or minutes <= 0:
                    continue
                position = map_position(games.get("position"))
                existing = (
                    db.query(Player)
                    .filter(Player.external_id == f"api_football:{player_raw['id']}")
                    .first()
                )
                if position is None:
                    position = existing.position if existing is not None else "MID"
                player = upsert_box_score_player(
                    db,
                    external_id=f"api_football:{player_raw['id']}",
                    team_id=team_id,
                    name=str(player_raw.get("name") or "Unknown"),
                    position=position,
                    kickoff=match.kickoff_utc,
                    photo_url=player_raw.get("photo"),
                )
                shots = st.get("shots") or {}
                goals = st.get("goals") or {}
                passes = st.get("passes") or {}
                cards = st.get("cards") or {}
                rows.append(
                    {
                        "player_id": player.id,
                        "team_id": team_id,
                        "is_home": side == "home",
                        "minutes_played": minutes,
                        "goals": to_int(goals.get("total")) or 0,
                        "assists": to_int(goals.get("assists")) or 0,
                        "shots": to_int(shots.get("total")) or 0,
                        "shots_on_target": to_int(shots.get("on")) or 0,
                        "fouls_committed": to_int((st.get("fouls") or {}).get("committed")) or 0,
                        "yellow_cards": to_int(cards.get("yellow")) or 0,
                        "red_cards": to_int(cards.get("red")) or 0,
                        "passes_completed": to_int(passes.get("accuracy")) or 0,
                        "tackles": to_int((st.get("tackles") or {}).get("total")) or 0,
                    }
                )
        if not rows:
            return 0
        return replace_player_match_stats(db, match, rows)

    def _sync_api_football_details(self, db: Session, report: SyncReport) -> None:
        finished = (
            db.query(Match)
            .filter(
                Match.status == "FINISHED",
                Match.external_id.like("api_football:%"),
                *in_season(Match.kickoff_utc),
            )
            .order_by(Match.kickoff_utc.desc())
            .all()
        )
        sides = sides_with_player_stats(db, [m.id for m in finished])
        now = datetime.now(timezone.utc)
        missing = []
        for m in finished:
            side_count = sides.get(m.id, 0)
            if m.home_shots is None or needs_player_stats(m, side_count, now):
                ko = m.kickoff_utc.replace(tzinfo=timezone.utc) if m.kickoff_utc.tzinfo is None else m.kickoff_utc.astimezone(timezone.utc)
                if m.home_shots is not None and side_count == 0 and now >= ko + PLAYER_STATS_GRACE:
                    continue
                missing.append(m)
        if not missing:
            return
        by_fixture = {int((m.external_id or "0").split(":", 1)[-1]): m for m in missing}
        fixture_ids = list(by_fixture.keys())
        budget = max(0, int(settings.STATS_MAX_DETAIL_REQUESTS_PER_CYCLE))
        done = 0
        for start in range(0, len(fixture_ids), API_FOOTBALL_IDS_PER_REQUEST):
            if done >= budget:
                break
            # Stats can wait a day; the fixture list (results, kick-off changes) cannot.
            if not can_spend_quota(db, self.provider, credits=1 + API_FOOTBALL_DAILY_RESERVE):
                report.notes.append(
                    f"API-Football: se guardan {API_FOOTBALL_DAILY_RESERVE} peticiones del día "
                    "para refrescar el calendario; las stats que faltan siguen mañana."
                )
                break
            chunk = fixture_ids[start : start + API_FOOTBALL_IDS_PER_REQUEST]
            result = self._guarded_request(
                db,
                "/fixtures",
                params={"ids": "-".join(str(i) for i in chunk)},
                ttl_seconds=TTL_MATCHES_STATS,
            )
            if result.status == "cached":
                continue
            if result.status == "quota":
                report.add_error("API-Football: cuota diaria agotada; las stats siguen mañana.")
                break
            report.requests += 1
            done += 1
            if result.status == "api_error":
                report.add_error(self._explain_error(result.error or "", settings.season_start_year))
                break
            if not result.ok or not isinstance(result.payload, dict):
                report.add_error(f"API-Football /fixtures?ids: {result.error}")
                continue
            for item in result.payload.get("response", []) or []:
                fixture_id = (item.get("fixture") or {}).get("id")
                match = by_fixture.get(int(fixture_id)) if fixture_id else None
                if match is None:
                    continue
                report.player_stats_rows += self._ingest_fixture_details(db, match, item)
                report.match_details_fetched += 1
            db.commit()
        report.pending_match_details = max(0, len(missing) - report.match_details_fetched)
        if report.pending_match_details:
            report.notes.append(
                f"Quedan {report.pending_match_details} partidos sin stats; con 95 peticiones/día "
                "se completan en los próximos ciclos (20 partidos por petición)."
            )

    # ------------------------------------------------------------------ GOAL API (legacy)
    def _sync_goal_api(self, db: Session, report: SyncReport) -> None:
        leagues_payload = self._guarded_get(
            db,
            "/leagues",
            ttl_seconds=TTL_LEAGUES_SQUADS,
        )
        if not isinstance(leagues_payload, dict):
            return

        for item in leagues_payload.get("leagues", []) or []:
            ext_id = f"goal_api:{item.get('id')}"
            name = str(item.get("name") or "")
            if not name:
                continue
            league = upsert_league(
                db=db,
                external_id=ext_id,
                name=name,
                country=str(item.get("country") or "International"),
                season=str(item.get("season") or settings.season_label),
            )
            report.leagues += 1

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
                home_team, h_new = upsert_team(
                    db, league.id, f"goal_api:{home_raw['id']}", str(home_raw.get("name", "Home"))
                )
                away_team, a_new = upsert_team(
                    db, league.id, f"goal_api:{away_raw['id']}", str(away_raw.get("name", "Away"))
                )
                report.teams_created += int(h_new) + int(a_new)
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
                    report.matches_created += 1
        db.commit()


def build_stats_client(
    provider: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> BaseFootballClient:
    """Return the configured stats adapter (ESPN by default)."""
    chosen = (provider or settings.stats_provider).strip().lower()
    if chosen == "espn":
        from backend.services.api_clients.espn_client import EspnClient

        return EspnClient(transport=transport)
    return FootballStatsClient(provider=chosen, transport=transport)
