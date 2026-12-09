"""ESPN public JSON adapter (no API key): fixtures, results, team box scores and player stats.

ESPN's site API is public but unofficial and undocumented, so every field is read defensively
and any change in its shape shows up as an error in the live sync report instead of a crash.
"""

from __future__ import annotations

import logging
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Match, Player, Team
from backend.services.api_clients.base import ApiResult, BaseFootballClient
from backend.services.api_clients.ingest_utils import (
    PLAYER_STATS_GRACE,
    ROSTER_MIN_ATHLETES,
    SyncReport,
    assign_matchdays_by_order,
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
from backend.services.cache_guard import (
    TTL_LEAGUES_SQUADS,
    TTL_MATCHES_STATS,
    TTL_ROSTERS,
    expire_cached_call,
    has_successful_call_since,
)
from backend.services.season import in_season, season_bounds, season_team_ids

logger = logging.getLogger(__name__)

ESPN_BASE_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer"

ESPN_LEAGUES: tuple[dict[str, str], ...] = (
    {"slug": "esp.1", "external_id": "espn:esp.1", "name": "LaLiga", "country": "Spain"},
    {"slug": "eng.1", "external_id": "espn:eng.1", "name": "Premier League", "country": "England"},
)

# Fixtures in the window [today - 3d, today + 10d] are refreshed every 2 hours so results and
# kick-off changes land quickly; the rest of the season is refreshed every 12 hours.
TTL_RECENT_WINDOW = 2 * 3600
FINISHED_STATUS_NAMES = {
    "STATUS_FULL_TIME",
    "STATUS_FINAL",
    "STATUS_FINAL_AET",
    "STATUS_FINAL_PEN",
    "STATUS_END_OF_EXTRATIME",
}
CANCELLED_STATUS_NAMES = {
    "STATUS_POSTPONED",
    "STATUS_CANCELED",
    "STATUS_CANCELLED",
    "STATUS_ABANDONED",
    "STATUS_SUSPENDED",
    "STATUS_FORFEIT",
}

_CLOCK_RE = re.compile(r"(\d+)(?:'\s*)?(?:\+\s*(\d+))?")

_DOUBTFUL_WORDS = ("day-to-day", "day to day", "questionable", "doubtful", "probable", "game time")


def map_espn_status(status: dict[str, Any] | None) -> str:
    stype = (status or {}).get("type") or {}
    name = str(stype.get("name") or "").upper()
    state = str(stype.get("state") or "").lower()
    completed = bool(stype.get("completed"))
    if name in CANCELLED_STATUS_NAMES:
        return "CANCELLED"
    if completed or name in FINISHED_STATUS_NAMES:
        return "FINISHED"
    if state == "in":
        return "LIVE"
    if state == "post":
        # Finished state without "completed" (abandoned or awarded without a result).
        return "CANCELLED"
    return "SCHEDULED"


def _stats_by_name(items: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        value = item.get("value")
        if value is None:
            value = item.get("displayValue")
        out[str(item["name"])] = value
    return out


def parse_clock_minute(clock: dict[str, Any] | None) -> int | None:
    """Minute of a play: ESPN gives clock.value in seconds and displayValue like 86' or 90'+3'."""
    if not isinstance(clock, dict):
        return None
    value = to_float(clock.get("value"))
    if value is not None and value > 0:
        return int(math.ceil(value / 60.0))
    display = str(clock.get("displayValue") or "")
    found = _CLOCK_RE.search(display)
    if found:
        return int(found.group(1))
    return None


def estimate_minutes_played(entry: dict[str, Any]) -> int:
    """ESPN has no minutes field: derive it from starter / substitution flags and play clocks."""
    stats = _stats_by_name(entry.get("stats"))
    starter = bool(entry.get("starter"))
    subbed_in = bool(entry.get("subbedIn"))
    subbed_out = bool(entry.get("subbedOut"))
    appearances = to_int(stats.get("appearances"))

    if not starter and not subbed_in:
        return 0 if not appearances else 1

    sub_minutes: list[int] = []
    red_minute: int | None = None
    for play in entry.get("plays") or []:
        if not isinstance(play, dict):
            continue
        minute = parse_clock_minute(play.get("clock"))
        if minute is None:
            continue
        if play.get("substitution"):
            sub_minutes.append(minute)
        if play.get("redCard"):
            red_minute = minute
    sub_minutes.sort()

    on_minute = 0
    off_minute = 90
    if not starter and subbed_in:
        on_minute = sub_minutes[0] if sub_minutes else 70
    if subbed_out:
        if starter:
            off_minute = sub_minutes[-1] if sub_minutes else 70
        elif len(sub_minutes) >= 2:
            off_minute = sub_minutes[-1]
    if red_minute is not None:
        off_minute = min(off_minute, red_minute)
    on_minute = min(max(on_minute, 0), 90)
    off_minute = min(max(off_minute, 0), 90)
    return max(1, off_minute - on_minute)


def parse_availability(athlete: dict[str, Any]) -> tuple[str, str | None]:
    """Map an ESPN roster athlete's injuries / status to (availability, short note)."""
    raw_injuries = athlete.get("injuries")
    injuries = [i for i in raw_injuries if isinstance(i, dict)] if isinstance(raw_injuries, list) else []
    explicit_words: list[str] = []
    comment_words: list[str] = []
    note_parts: list[str] = []

    def add(value: Any, *, to_note: bool = False, is_comment: bool = False) -> None:
        if isinstance(value, str) and value.strip():
            target = comment_words if is_comment else explicit_words
            target.append(value.strip().lower())
            if to_note and value.strip() not in note_parts:
                note_parts.append(value.strip())

    for injury in injuries:
        add(injury.get("status"), to_note=True)
        add(injury.get("description"))
        kind = injury.get("type")
        if isinstance(kind, dict):
            add(kind.get("description"))
            add(kind.get("name"))
            add(kind.get("abbreviation"))
        else:
            add(kind)
        details = injury.get("details")
        if isinstance(details, dict):
            add(details.get("type"), to_note=True)
            add(details.get("detail"), to_note=True)
            return_date = details.get("returnDate")
            if isinstance(return_date, str) and return_date[:10]:
                note_parts.append(f"vuelta prevista {return_date[:10]}")
        add(injury.get("shortComment"), to_note=not note_parts, is_comment=True)

    status = athlete.get("status")
    status_type = str(status.get("type") or "").lower() if isinstance(status, dict) else ""
    explicit_text = " ".join(explicit_words)
    comment_text = " ".join(comment_words)
    all_text = f"{explicit_text} {comment_text}".strip()
    note = " · ".join(note_parts)[:255] or None
    if "suspen" in all_text or status_type == "suspended":
        return "suspended", note
    if injuries:
        if any(word in explicit_text for word in _DOUBTFUL_WORDS):
            return "doubtful", note
        if not any(word in explicit_text for word in ("out", "injur")) and any(
            word in comment_text for word in _DOUBTFUL_WORDS
        ):
            return "doubtful", note
        return "injured", note
    if status_type in {"injured", "injury", "out"}:
        return "injured", note
    return "available", None


def _roster_athletes(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Athletes of a team roster (flat list for soccer; grouped lists are flattened too)."""
    raw = payload.get("athletes")
    if not isinstance(raw, list):
        return []
    athletes: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("items"), list):
            athletes.extend(a for a in item["items"] if isinstance(a, dict))
        else:
            athletes.append(item)
    return athletes


class EspnClient(BaseFootballClient):
    """Free current-season source for LaLiga and Premier League (no key, no published quota)."""

    # Leagues whose scoreboard rejected date ranges in this process: go straight to per-day.
    _range_unsupported: set[str] = set()

    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        request_delay_seconds: float = 0.25,
    ) -> None:
        super().__init__(
            provider="espn",
            base_url=ESPN_BASE_URL,
            headers={
                "User-Agent": settings.ESPN_USER_AGENT,
                "Accept": "application/json",
            },
            transport=transport,
        )
        self.request_delay_seconds = request_delay_seconds
        self._blocked = False
        self._calendars: dict[str, list[date]] = {}

    def _request(
        self,
        db: Session,
        endpoint: str,
        params: dict[str, Any],
        ttl: int,
        report: SyncReport,
        quiet: bool = False,
    ) -> ApiResult:
        if self._blocked:
            return ApiResult(status="http_error", error="blocked")
        result = self._guarded_request(db, endpoint, params=params, ttl_seconds=ttl, credits=1)
        if result.status not in {"cached", "quota"}:
            report.requests += 1
            if self.request_delay_seconds > 0:
                time.sleep(self.request_delay_seconds)
        if result.http_status == 403:
            self._blocked = True
            report.add_error(
                "ESPN respondió 403 (bloqueo por User-Agent). Prueba otro valor de "
                "ESPN_USER_AGENT en .env (no uses uno de navegador)."
            )
        elif result.status in {"http_error", "invalid_json", "api_error"} and not quiet:
            report.add_error(f"ESPN {endpoint}: {result.error}")
        elif result.status == "quota":
            report.add_error("ESPN: tope diario de peticiones de cortesía alcanzado.")
        return result

    # ------------------------------------------------------------------ fixtures
    def _season_windows(self, today: date) -> list[tuple[date, date, int]]:
        """Monthly windows from July to June, plus a short 'recent' window refreshed often."""
        start_year = settings.season_start_year
        season_start = date(start_year, 7, 1)
        season_end = date(start_year + 1, 6, 30)
        horizon = min(season_end, today + timedelta(days=31))
        windows: list[tuple[date, date, int]] = []
        cursor = season_start
        while cursor <= horizon:
            next_month = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
            end = min(next_month - timedelta(days=1), season_end)
            ttl = TTL_LEAGUES_SQUADS if end < today - timedelta(days=3) else TTL_MATCHES_STATS
            windows.append((cursor, end, ttl))
            cursor = next_month
        recent_start = max(season_start, today - timedelta(days=3))
        recent_end = min(season_end, today + timedelta(days=10))
        if recent_start <= recent_end:
            windows.append((recent_start, recent_end, TTL_RECENT_WINDOW))
        return windows

    def _fetch_event_batches(
        self,
        db: Session,
        slug: str,
        start: date,
        end: date,
        ttl: int,
        report: SyncReport,
    ) -> list[tuple[dict[str, Any], list[dict[str, Any]]]] | None:
        if slug in self._range_unsupported:
            return self._fetch_events_by_day(db, slug, start, end, ttl, report)
        params = self._window_params(start, end)
        result = self._request(db, f"/{slug}/scoreboard", params, ttl, report, quiet=True)
        if result.status == "cached":
            return []
        if result.ok and isinstance(result.payload, dict):
            return [(params, self._events_of(result.payload))]
        if self._blocked or result.status == "quota":
            return None  # already reported by _request
        if result.http_status in {400, 404, 422}:
            # Date ranges rejected: fall back to one request per match day of the calendar.
            self._range_unsupported.add(slug)
            return self._fetch_events_by_day(db, slug, start, end, ttl, report)
        report.add_error(f"ESPN /{slug}/scoreboard: {result.error}")
        return None

    @staticmethod
    def _window_params(start: date, end: date) -> dict[str, Any]:
        return {"dates": f"{start:%Y%m%d}-{end:%Y%m%d}", "limit": 500}

    @staticmethod
    def _events_of(payload: dict[str, Any]) -> list[dict[str, Any]]:
        events = payload.get("events")
        return [e for e in events if isinstance(e, dict)] if isinstance(events, list) else []

    def _calendar_days(self, db: Session, slug: str, report: SyncReport) -> list[date]:
        if slug in self._calendars:
            return self._calendars[slug]
        days: list[date] = []
        result = self._request(db, f"/{slug}/scoreboard", {}, 0, report)
        if result.ok and isinstance(result.payload, dict):
            for league_raw in result.payload.get("leagues") or []:
                for raw in (league_raw or {}).get("calendar") or []:
                    value = raw if isinstance(raw, str) else (raw or {}).get("startDate")
                    parsed = parse_iso_utc(value) if isinstance(value, str) else None
                    if parsed is not None:
                        days.append(parsed.date())
        self._calendars[slug] = sorted(set(days))
        return self._calendars[slug]

    def _fetch_events_by_day(
        self,
        db: Session,
        slug: str,
        start: date,
        end: date,
        ttl: int,
        report: SyncReport,
    ) -> list[tuple[dict[str, Any], list[dict[str, Any]]]] | None:
        days = [d for d in self._calendar_days(db, slug, report) if start <= d <= end]
        if not days:
            return None
        batches: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        for day in days:
            day_params = {"dates": f"{day:%Y%m%d}"}
            result = self._request(
                db, f"/{slug}/scoreboard", day_params, ttl, report
            )
            if result.ok and isinstance(result.payload, dict):
                batches.append((day_params, self._events_of(result.payload)))
            if self._blocked:
                break
        return batches

    def _ingest_event(self, db: Session, league_id: int, event: dict[str, Any], report: SyncReport) -> None:
        event_id = event.get("id")
        competitions = event.get("competitions") or []
        comp = competitions[0] if competitions and isinstance(competitions[0], dict) else {}
        competitors = comp.get("competitors") or []
        home_raw = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_raw = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not event_id or home_raw is None or away_raw is None:
            return
        kickoff = parse_iso_utc(event.get("date") or comp.get("date"))
        if kickoff is None:
            return

        teams = []
        for raw in (home_raw, away_raw):
            team_info = raw.get("team") or {}
            team_id = team_info.get("id")
            name = str(team_info.get("displayName") or team_info.get("name") or "")
            if not team_id or not name:
                return
            team, created = upsert_team(
                db,
                league_id,
                f"espn:{team_id}",
                name,
                abbreviation=team_info.get("abbreviation"),
                crest_url=team_info.get("logo"),
            )
            report.teams_created += int(created)
            teams.append(team)
        home_team, away_team = teams

        status = map_espn_status(event.get("status") or comp.get("status"))
        played = status in {"FINISHED", "LIVE"}
        home_goals = to_int(home_raw.get("score")) if played else None
        away_goals = to_int(away_raw.get("score")) if played else None

        ext_id = f"espn:{event_id}"
        match = db.query(Match).filter(Match.external_id == ext_id).first()
        if match is None:
            match = Match(
                external_id=ext_id,
                league_id=league_id,
                home_team_id=home_team.id,
                away_team_id=away_team.id,
                matchday=1,
                kickoff_utc=kickoff,
                status=status,
                home_goals=home_goals,
                away_goals=away_goals,
            )
            db.add(match)
            report.matches_created += 1
        else:
            changed = (
                match.status != status
                or match.home_goals != home_goals
                or match.away_goals != away_goals
            )
            match.home_team_id = home_team.id
            match.away_team_id = away_team.id
            match.kickoff_utc = kickoff
            match.status = status
            match.home_goals = home_goals
            match.away_goals = away_goals
            report.matches_updated += int(changed)

        if status == "FINISHED":
            # The scoreboard already carries shots, shots on target and corners per team.
            home_stats = _stats_by_name(home_raw.get("statistics"))
            away_stats = _stats_by_name(away_raw.get("statistics"))
            if match.home_shots is None and "totalShots" in home_stats:
                match.home_shots = to_int(home_stats.get("totalShots"))
                match.away_shots = to_int(away_stats.get("totalShots"))
            if match.home_shots_on_target is None and "shotsOnTarget" in home_stats:
                match.home_shots_on_target = to_int(home_stats.get("shotsOnTarget"))
                match.away_shots_on_target = to_int(away_stats.get("shotsOnTarget"))
            if match.home_corners is None and "wonCorners" in home_stats:
                match.home_corners = to_int(home_stats.get("wonCorners"))
                match.away_corners = to_int(away_stats.get("wonCorners"))

    # ------------------------------------------------------------------ rosters
    def _apply_roster(
        self, db: Session, team: Team, athletes: list[dict[str, Any]], now: datetime
    ) -> int:
        """Store a club's current squad: the roster is the authority on who is in it."""
        seen: set[int] = set()
        for athlete in athletes:
            athlete_id = athlete.get("id")
            name = str(athlete.get("displayName") or athlete.get("fullName") or "").strip()
            if not athlete_id or not name:
                continue
            ext_id = f"espn:{athlete_id}"
            player = db.query(Player).filter(Player.external_id == ext_id).first()
            position_raw = athlete.get("position")
            position = (
                map_position(position_raw.get("abbreviation"), position_raw.get("name"))
                if isinstance(position_raw, dict)
                else None
            )
            if player is None:
                player = Player(
                    external_id=ext_id,
                    team_id=team.id,
                    name=name[:120],
                    position=position or "MID",
                    age=0,
                )
                db.add(player)
            player.team_id = team.id
            player.name = name[:120]
            if position:
                player.position = position
            age = to_int(athlete.get("age"))
            if age is not None and 14 <= age <= 50:
                player.age = age
            birth = parse_iso_utc(athlete.get("dateOfBirth"))
            if birth is not None:
                player.birth_date = birth.date()
            jersey = to_int(athlete.get("jersey"))
            player.jersey = jersey if jersey is not None and 0 <= jersey <= 99 else None
            flag = athlete.get("flag")
            nationality = athlete.get("citizenship") or (
                flag.get("alt") if isinstance(flag, dict) else None
            )
            if isinstance(nationality, str) and nationality.strip():
                player.nationality = nationality.strip()[:60]
            player.availability, player.status_note = parse_availability(athlete)
            player.in_squad = True
            player.roster_synced_at = now
            db.flush()
            seen.add(player.id)
        if len(seen) >= ROSTER_MIN_ATHLETES:
            gone = (
                db.query(Player)
                .filter(
                    Player.team_id == team.id,
                    Player.external_id.like("espn:%"),
                    ~Player.id.in_(seen),
                    Player.in_squad.is_(True),
                )
                .all()
            )
            for player in gone:
                player.in_squad = False
                player.roster_synced_at = now
        return len(seen)

    def _sync_rosters(self, db: Session, league_id: int, slug: str, report: SyncReport) -> None:
        """Refresh every club's squad once a day (shirt numbers, ages, injuries, transfers)."""
        now = datetime.now(timezone.utc)
        team_query = db.query(Team).filter(
            Team.league_id == league_id, Team.external_id.like("espn:%")
        )
        playing = season_team_ids()
        if playing is not None:
            team_query = team_query.filter(Team.id.in_(playing))  # relegated clubs: no roster
        teams = team_query.order_by(Team.id.asc()).all()
        for team in teams:
            if self._blocked:
                return
            team_ext = (team.external_id or "").split(":", 1)[-1]
            result = self._request(
                db, f"/{slug}/teams/{team_ext}/roster", {}, TTL_ROSTERS, report, quiet=True
            )
            if result.status == "cached":
                continue
            if not result.ok or not isinstance(result.payload, dict):
                if result.status not in {"quota"} and not self._blocked:
                    report.notes.append(f"Plantilla de {team.name} no disponible en ESPN.")
                continue
            try:
                if self._apply_roster(db, team, _roster_athletes(result.payload), now):
                    report.rosters_synced += 1
                db.commit()
            except Exception as exc:  # unexpected payload shape: keep the cycle alive
                db.rollback()
                expire_cached_call(db, self.provider, f"/{slug}/teams/{team_ext}/roster", {})
                logger.warning("ESPN roster %s could not be ingested: %s", team_ext, exc)
                report.add_error(f"ESPN roster {team.name}: {exc.__class__.__name__}")

    # ------------------------------------------------------------------ match details
    def _ingest_summary(self, db: Session, match: Match, payload: dict[str, Any]) -> int:
        """Store team box score and player stats from an ESPN summary. Returns player rows."""
        home_ext = (match.home_team.external_id or "").split(":", 1)[-1] if match.home_team else ""
        away_ext = (match.away_team.external_id or "").split(":", 1)[-1] if match.away_team else ""

        def side_of(raw: dict[str, Any]) -> str | None:
            home_away = str(raw.get("homeAway") or "").lower()
            if home_away in {"home", "away"}:
                return home_away
            team_id = str((raw.get("team") or {}).get("id") or "")
            if team_id and team_id == home_ext:
                return "home"
            if team_id and team_id == away_ext:
                return "away"
            return None

        boxscore = payload.get("boxscore") or {}
        for team_box in boxscore.get("teams") or []:
            if not isinstance(team_box, dict):
                continue
            side = side_of(team_box)
            if side is None:
                continue
            stats = _stats_by_name(team_box.get("statistics"))
            values = {
                "shots": to_int(stats.get("totalShots")),
                "shots_on_target": to_int(stats.get("shotsOnTarget")),
                "corners": to_int(stats.get("wonCorners")),
                "yellow_cards": to_int(stats.get("yellowCards")),
            }
            if values["yellow_cards"] is None and stats:
                values["yellow_cards"] = 0
            for key, val in values.items():
                if val is not None:
                    setattr(match, f"{side}_{key}", val)

        rows: list[dict[str, Any]] = []
        for roster in payload.get("rosters") or []:
            if not isinstance(roster, dict):
                continue
            side = side_of(roster)
            if side is None:
                continue
            team_id = match.home_team_id if side == "home" else match.away_team_id
            for entry in roster.get("roster") or []:
                if not isinstance(entry, dict):
                    continue
                athlete = entry.get("athlete") or {}
                athlete_id = athlete.get("id")
                name = str(athlete.get("displayName") or athlete.get("fullName") or "")
                if not athlete_id or not name:
                    continue
                minutes = estimate_minutes_played(entry)
                stats = _stats_by_name(entry.get("stats"))
                appearances = to_int(stats.get("appearances")) or 0
                if minutes <= 0 and appearances <= 0:
                    continue  # unused substitute
                position_raw = entry.get("position") or {}
                position = map_position(position_raw.get("abbreviation"), position_raw.get("name"))
                player = upsert_box_score_player(
                    db,
                    external_id=f"espn:{athlete_id}",
                    team_id=team_id,
                    name=name,
                    position=position,
                    kickoff=match.kickoff_utc,
                )
                rows.append(
                    {
                        "player_id": player.id,
                        "team_id": team_id,
                        "is_home": side == "home",
                        "minutes_played": minutes,
                        "goals": to_int(stats.get("totalGoals")) or 0,
                        "assists": to_int(stats.get("goalAssists")) or 0,
                        "shots": to_int(stats.get("totalShots")) or 0,
                        "shots_on_target": to_int(stats.get("shotsOnTarget")) or 0,
                        "fouls_committed": to_int(stats.get("foulsCommitted")) or 0,
                        "yellow_cards": to_int(stats.get("yellowCards")) or 0,
                        "red_cards": to_int(stats.get("redCards")) or 0,
                    }
                )
        if not rows:
            return 0
        return replace_player_match_stats(db, match, rows)

    def _matches_missing_details(self, db: Session, league_id: int, slug: str) -> list[Match]:
        finished = (
            db.query(Match)
            .filter(
                Match.league_id == league_id,
                Match.status == "FINISHED",
                Match.external_id.like("espn:%"),
                *in_season(Match.kickoff_utc),
            )
            .order_by(Match.kickoff_utc.desc())
            .all()
        )
        sides = sides_with_player_stats(db, [m.id for m in finished])
        now = datetime.now(timezone.utc)
        pending: list[Match] = []
        for m in finished:
            side_count = sides.get(m.id, 0)
            if m.home_yellow_cards is not None and not needs_player_stats(m, side_count, now):
                continue
            kickoff = m.kickoff_utc.replace(tzinfo=timezone.utc) if m.kickoff_utc.tzinfo is None else m.kickoff_utc.astimezone(timezone.utc)
            grace_end = kickoff + PLAYER_STATS_GRACE
            if now >= grace_end and side_count == 0:
                event_id = (m.external_id or "").split(":", 1)[-1]
                if has_successful_call_since(
                    db, self.provider, f"/{slug}/summary", {"event": event_id}, grace_end
                ):
                    continue
            pending.append(m)
        return pending

    # ------------------------------------------------------------------ entrypoint
    def sync(self, db: Session, report: SyncReport) -> SyncReport:
        today = datetime.now(timezone.utc).date()
        league_ids: list[tuple[int, str]] = []
        for spec in ESPN_LEAGUES:
            league = upsert_league(
                db,
                external_id=spec["external_id"],
                name=spec["name"],
                country=spec["country"],
                season=settings.season_label,
            )
            report.leagues += 1
            league_ids.append((league.id, spec["slug"]))
            for start, end, ttl in self._season_windows(today):
                batches = self._fetch_event_batches(db, spec["slug"], start, end, ttl, report)
                if batches is None:
                    if self._blocked:
                        break
                    continue
                for batch_params, events in batches:
                    failed = False
                    for event in events:
                        snap_counts = (report.teams_created, report.matches_created, report.matches_updated)
                        try:
                            self._ingest_event(db, league.id, event, report)
                            db.commit()
                        except Exception as exc:  # one odd event must not drop the whole window
                            db.rollback()
                            report.teams_created, report.matches_created, report.matches_updated = snap_counts
                            failed = True
                            logger.warning("ESPN event %s could not be ingested: %s", event.get("id"), exc)
                            report.add_error(f"ESPN partido {event.get('id')}: {exc.__class__.__name__}")
                    if failed:
                        # Ask for this batch again next cycle instead of trusting the cache for days.
                        expire_cached_call(
                            db, self.provider, f"/{spec['slug']}/scoreboard", batch_params
                        )
            db.flush()
            season_bounds_now = season_bounds()
            assign_matchdays_by_order(
                db, league.id, "espn:", since=season_bounds_now[0] if season_bounds_now else None
            )
            db.commit()
            if self._blocked:
                break
            self._sync_rosters(db, league.id, spec["slug"], report)

        budget = max(0, int(settings.STATS_MAX_DETAIL_REQUESTS_PER_CYCLE))
        missing: list[tuple[Match, str]] = []
        for league_id, slug in league_ids:
            missing.extend((m, slug) for m in self._matches_missing_details(db, league_id, slug))
        # Most recent first: recent form matters most and pending paper bets settle sooner.
        missing.sort(key=lambda item: item[0].kickoff_utc, reverse=True)
        fetched = 0
        for match, slug in missing:
            if fetched >= budget or self._blocked:
                break
            event_id = (match.external_id or "").split(":", 1)[-1]
            summary_params = {"event": event_id}
            result = self._request(
                db, f"/{slug}/summary", summary_params, TTL_MATCHES_STATS, report
            )
            if result.status == "cached":
                continue
            fetched += 1
            if not result.ok or not isinstance(result.payload, dict):
                continue
            try:
                rows_added = self._ingest_summary(db, match, result.payload)
                db.commit()
                report.player_stats_rows += rows_added
                report.match_details_fetched += 1
            except Exception as exc:  # unexpected payload shape: keep the cycle alive
                db.rollback()
                expire_cached_call(db, self.provider, f"/{slug}/summary", summary_params)
                logger.warning("ESPN summary %s could not be ingested: %s", event_id, exc)
                report.add_error(f"ESPN summary {event_id}: {exc.__class__.__name__}")
        report.pending_match_details = max(0, len(missing) - report.match_details_fetched)
        if report.pending_match_details:
            report.notes.append(
                f"Quedan {report.pending_match_details} partidos sin stats de jugadores; "
                "se descargan en los próximos ciclos (los más recientes primero)."
            )
        db.commit()
        return report
