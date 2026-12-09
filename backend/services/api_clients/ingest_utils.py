"""Shared helpers for live ingestion: name normalization and idempotent SQLite upserts."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import distinct, func
from sqlalchemy.orm import Session

from backend.models import League, Match, Player, PlayerMatchStat, Team

_NAME_STOPWORDS = {
    "fc",
    "cf",
    "afc",
    "sc",
    "cd",
    "ud",
    "sd",
    "rcd",
    "rc",
    "ca",
    "club",
    "de",
    "del",
    "the",
    "and",
    "y",
    "football",
    "futbol",
}

# Spellings that differ between ESPN, API-Football and The Odds API, mapped to one canonical key.
TEAM_ALIASES: dict[str, str] = {
    "athletic bilbao": "athletic club",
    "athletic": "athletic club",
    "atletico": "atletico madrid",
    "atletico de madrid": "atletico madrid",
    "club atletico de madrid": "atletico madrid",
    "deportivo alaves": "alaves",
    "real oviedo": "oviedo",
    "rcd mallorca": "mallorca",
    "rcd espanyol": "espanyol",
    "espanyol barcelona": "espanyol",
    "ca osasuna": "osasuna",
    "elche cf": "elche",
    "celta": "celta vigo",
    "rc celta": "celta vigo",
    "rc celta de vigo": "celta vigo",
    "real betis balompie": "real betis",
    "betis": "real betis",
    "sevilla fc": "sevilla",
    "valencia cf": "valencia",
    "villarreal cf": "villarreal",
    "girona fc": "girona",
    "getafe cf": "getafe",
    "levante ud": "levante",
    "fc barcelona": "barcelona",
    "barca": "barcelona",
    "wolves": "wolverhampton wanderers",
    "wolverhampton": "wolverhampton wanderers",
    "spurs": "tottenham hotspur",
    "tottenham": "tottenham hotspur",
    "brighton": "brighton hove albion",
    "brighton and hove albion": "brighton hove albion",
    "man city": "manchester city",
    "man utd": "manchester united",
    "man united": "manchester united",
    "newcastle": "newcastle united",
    "west ham": "west ham united",
    "leeds": "leeds united",
    "nottm forest": "nottingham forest",
    "nott m forest": "nottingham forest",
    "bournemouth": "bournemouth",
    "afc bournemouth": "bournemouth",
    "sheffield utd": "sheffield united",
    "real valladolid": "valladolid",
    "racing de santander": "racing santander",
    "deportivo la coruna": "deportivo",
    "rc deportivo": "deportivo",
    "ipswich": "ipswich town",
    "leicester": "leicester city",
    "luton": "luton town",
    "norwich": "norwich city",
    "west brom": "west bromwich albion",
    "coventry": "coventry city",
    "hull": "hull city",
    "real racing club": "racing santander",
    "real racing club de santander": "racing santander",
    "racing club de santander": "racing santander",
    "deportivo coruna": "deportivo",
    "deportivo de la coruna": "deportivo",
    "malaga cf": "malaga",
}

# Letters that Unicode decomposition does not turn into ASCII (Ødegaard, Højlund, Šeško...).
_TRANSLITERATION = str.maketrans(
    {
        "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ß": "ss",
        "đ": "d", "Đ": "D", "ð": "d", "Ð": "D", "þ": "th", "Þ": "TH", "ł": "l", "Ł": "L",
        "ı": "i", "ħ": "h", "Ħ": "H",
    }
)


def strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text.translate(_TRANSLITERATION))
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def normalize_name(name: str) -> str:
    """Lowercase, accent-free, punctuation-free name with single spaces ('&' becomes 'and')."""
    text = strip_accents(name or "").lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def canonical_team_key(name: str) -> str:
    """Canonical comparison key for a club name across providers."""
    base = normalize_name(name)
    if base in TEAM_ALIASES:
        base = TEAM_ALIASES[base]
    tokens = [t for t in base.split() if t not in _NAME_STOPWORDS]
    key = " ".join(tokens) if tokens else base
    return TEAM_ALIASES.get(key, key)


def team_name_similarity(a: str, b: str) -> float:
    """Similarity in [0, 1] between two club names (1.0 = same canonical name)."""
    ka, kb = canonical_team_key(a), canonical_team_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    ta, tb = set(ka.split()), set(kb.split())
    overlap = len(ta & tb) / max(1, min(len(ta), len(tb)))
    if ka.replace(" ", "") in kb.replace(" ", "") or kb.replace(" ", "") in ka.replace(" ", ""):
        overlap = max(overlap, 0.9)
    return overlap


def parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().rstrip("%")
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().rstrip("%")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def map_position(abbreviation: str | None, name: str | None = None) -> str | None:
    """Map provider position codes (G, D, CD-L, DM, F, ...) to GK / DEF / MID / FWD."""
    abbr = (abbreviation or "").strip().upper()
    full = (name or "").strip().lower()
    if abbr in {"G", "GK", "POR"} or "goalkeeper" in full:
        return "GK"
    if abbr in {"SUB", "S", ""} and not full:
        return None
    if "midfield" in full or abbr in {"M", "DM", "CM", "AM", "LM", "RM", "MF"} or abbr.startswith(
        ("DM", "CM", "AM", "LM", "RM")
    ):
        return "MID"
    if (
        "defender" in full
        or "back" in full
        or abbr in {"D", "CB", "LB", "RB", "LWB", "RWB", "SW", "DF"}
        or abbr.startswith(("CD", "CB", "LB", "RB"))
    ):
        return "DEF"
    if (
        "forward" in full
        or "striker" in full
        or "wing" in full
        or abbr in {"F", "FW", "ST", "CF", "SS", "LW", "RW", "LF", "RF"}
        or abbr.startswith(("CF", "ST", "LW", "RW"))
    ):
        return "FWD"
    return None


def short_name_from(name: str, abbreviation: str | None = None) -> str:
    if abbreviation and abbreviation.strip():
        return abbreviation.strip()[:32]
    letters = "".join(ch for ch in strip_accents(name).upper() if ch.isalpha())
    return letters[:3] or "CLB"


@dataclass
class SyncReport:
    """Summary of one live ingestion run, shown in Control del Bot."""

    provider: str
    leagues: int = 0
    teams_created: int = 0
    matches_created: int = 0
    matches_updated: int = 0
    match_details_fetched: int = 0
    player_stats_rows: int = 0
    pending_match_details: int = 0
    rosters_synced: int = 0
    requests: int = 0
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def add_error(self, message: str) -> None:
        if message and message not in self.errors and len(self.errors) < 10:
            self.errors.append(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "leagues": self.leagues,
            "teams_created": self.teams_created,
            "matches_created": self.matches_created,
            "matches_updated": self.matches_updated,
            "match_details_fetched": self.match_details_fetched,
            "player_stats_rows": self.player_stats_rows,
            "pending_match_details": self.pending_match_details,
            "rosters_synced": self.rosters_synced,
            "requests": self.requests,
            "errors": list(self.errors),
            "notes": list(self.notes),
        }


def upsert_league(
    db: Session,
    external_id: str,
    name: str,
    country: str,
    season: str,
) -> League:
    league = db.query(League).filter(League.external_id == external_id).first()
    if league is None:
        league = (
            db.query(League)
            .filter(League.name == name, ~League.external_id.like("mock_%"))
            .first()
        )
    if league is None:
        league = League(external_id=external_id, name=name, country=country, season=season)
        db.add(league)
        db.flush()
    else:
        league.external_id = external_id
        league.country = country
        league.season = season
    return league


def upsert_team(
    db: Session,
    league_id: int,
    external_id: str,
    name: str,
    abbreviation: str | None = None,
    crest_url: str | None = None,
) -> tuple[Team, bool]:
    team = db.query(Team).filter(Team.external_id == external_id).first()
    if team is None:
        team = (
            db.query(Team)
            .filter(Team.league_id == league_id, Team.name == name)
            .first()
        )
    created = False
    if team is None:
        team = Team(
            external_id=external_id,
            league_id=league_id,
            name=name,
            short_name=short_name_from(name, abbreviation),
            crest_url=crest_url,
        )
        db.add(team)
        db.flush()
        created = True
    else:
        team.external_id = external_id
        team.league_id = league_id
        if crest_url:
            team.crest_url = crest_url
        if abbreviation:
            team.short_name = abbreviation.strip()[:32]
    return team, created


def box_score_is_newest(db: Session, player: Player, kickoff: datetime) -> bool:
    """True when a match is newer than everything known about the player's club.

    That is: newer than his last roster sync and than any other box score he appears in.
    """
    kickoff = ensure_utc(kickoff)
    if player.roster_synced_at is not None and ensure_utc(player.roster_synced_at) >= kickoff:
        return False
    later = (
        db.query(PlayerMatchStat.id)
        .join(Match, PlayerMatchStat.match_id == Match.id)
        .filter(PlayerMatchStat.player_id == player.id, Match.kickoff_utc > kickoff)
        .first()
    )
    return later is None


def club_roster_synced_after(db: Session, team_id: int, moment: datetime) -> bool:
    """True when a full squad list of the club was synced after ``moment``.

    A roster sync stamps every listed player; a partial answer (fewer than
    ``ROSTER_MIN_ATHLETES``) is not proof that someone missing from it has left.
    """
    synced = (
        db.query(func.count(Player.id))
        .filter(
            Player.team_id == team_id,
            Player.in_squad.is_(True),
            Player.roster_synced_at >= ensure_utc(moment),
        )
        .scalar()
    )
    return int(synced or 0) >= ROSTER_MIN_ATHLETES


def upsert_box_score_player(
    db: Session,
    external_id: str,
    team_id: int,
    name: str,
    position: str | None,
    kickoff: datetime,
    photo_url: str | None = None,
) -> Player:
    """Create or update a player seen in a match box score.

    Box scores are history, so they only move a player to another club when the match is
    newer than everything else we know about him: re-reading an old match never sends a
    transferred player back to his former club. Once the club roster has been synced, the
    roster is the authority on position and squad membership.
    """
    player = db.query(Player).filter(Player.external_id == external_id).first()
    if player is None:
        player = Player(
            external_id=external_id,
            team_id=team_id,
            name=(name or "Unknown")[:120],
            position=position or "MID",
            age=0,
            photo_url=photo_url,
            # Missing from a full roster of his club synced after this match: he has left it
            # since. Otherwise (no roster yet, an older or partial one) he may be a new signing.
            in_squad=not club_roster_synced_after(db, team_id, kickoff),
        )
        db.add(player)
        db.flush()
        return player
    if name:
        player.name = name[:120]
    if photo_url:
        player.photo_url = photo_url
    if player.team_id != team_id and box_score_is_newest(db, player, kickoff):
        player.team_id = team_id
        player.in_squad = True
    elif (
        player.team_id == team_id
        and not player.in_squad
        and not club_roster_synced_after(db, team_id, kickoff)
    ):
        # He played for the club after its last full roster that left him out (or it has none):
        # that list was partial or out of date.
        player.in_squad = True
    if position and player.roster_synced_at is None:
        player.position = position
    return player


def replace_player_match_stats(
    db: Session,
    match: Match,
    rows: list[dict[str, Any]],
) -> int:
    """Replace a match's player stat rows (idempotent re-ingestion)."""
    db.query(PlayerMatchStat).filter(PlayerMatchStat.match_id == match.id).delete(
        synchronize_session=False
    )
    count = 0
    seen: set[int] = set()
    for row in rows:
        player_id = int(row["player_id"])
        if player_id in seen:
            continue
        seen.add(player_id)
        db.add(
            PlayerMatchStat(
                match_id=match.id,
                player_id=player_id,
                team_id=int(row["team_id"]),
                is_home=bool(row["is_home"]),
                minutes_played=max(0, int(row.get("minutes_played") or 0)),
                goals=max(0, int(row.get("goals") or 0)),
                assists=max(0, int(row.get("assists") or 0)),
                shots=max(0, int(row.get("shots") or 0)),
                shots_on_target=max(0, int(row.get("shots_on_target") or 0)),
                fouls_committed=max(0, int(row.get("fouls_committed") or 0)),
                yellow_cards=max(0, int(row.get("yellow_cards") or 0)),
                red_cards=max(0, int(row.get("red_cards") or 0)),
                passes_completed=max(0, int(row.get("passes_completed") or 0)),
                tackles=max(0, int(row.get("tackles") or 0)),
            )
        )
        count += 1
    return count


# A roster with fewer athletes is treated as partial: nobody is marked as gone from the club.
ROSTER_MIN_ATHLETES = 11

# A finished match whose box score still lacks one side is fetched again for this long; after
# it, prop bets on that side are voided (bot_engine.PROP_STATS_GRACE uses the same window).
PLAYER_STATS_GRACE = timedelta(days=7)


def sides_with_player_stats(db: Session, match_ids: list[int]) -> dict[int, int]:
    """How many of the two clubs have player rows, per match (matches without rows are absent)."""
    if not match_ids:
        return {}
    rows = (
        db.query(PlayerMatchStat.match_id, func.count(distinct(PlayerMatchStat.team_id)))
        .filter(PlayerMatchStat.match_id.in_(match_ids))
        .group_by(PlayerMatchStat.match_id)
        .all()
    )
    return {int(match_id): int(sides) for match_id, sides in rows}


def needs_player_stats(match: Match, sides: int, now: datetime | None = None) -> bool:
    """True while a finished match should be (re)fetched for player stats.

    No rows at all: always. Only one club's rows (a partial box score): until
    ``PLAYER_STATS_GRACE`` after kick-off, so the other side's props can still settle.
    """
    if sides <= 0:
        return True
    if sides >= 2:
        return False
    now = now or datetime.now(timezone.utc)
    kickoff = match.kickoff_utc
    if kickoff.tzinfo is None:
        kickoff = kickoff.replace(tzinfo=timezone.utc)
    return now - kickoff < PLAYER_STATS_GRACE


def assign_matchdays_by_order(
    db: Session,
    league_id: int,
    external_prefix: str,
    since: datetime | None = None,
) -> None:
    """Number rounds for providers without a matchday field (ESPN).

    Each fixture gets max(games already played by either team) + 1, which equals the round in
    a regular calendar and stays close for rescheduled fixtures. ``since`` (the season's
    start) makes the count restart every season.
    """
    query = db.query(Match).filter(
        Match.league_id == league_id, Match.external_id.like(f"{external_prefix}%")
    )
    if since is not None:
        query = query.filter(Match.kickoff_utc >= ensure_utc(since))
    matches = query.order_by(Match.kickoff_utc.asc(), Match.id.asc()).all()
    games: dict[int, int] = defaultdict(int)
    for m in matches:
        if m.status == "CANCELLED":
            continue
        md = max(games[m.home_team_id], games[m.away_team_id]) + 1
        if m.matchday != md:
            m.matchday = md
        games[m.home_team_id] += 1
        games[m.away_team_id] += 1
