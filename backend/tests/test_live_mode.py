"""Live-mode tests: providers (ESPN, API-Football, The Odds API) with mocked HTTP, quota pacing,
leak-free predictions, settlement of player props, closing lines and mock/live separation.

No test touches the network: every provider call goes through httpx.MockTransport with payloads
shaped like the real APIs.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

import backend.services.bot_engine as bot_engine
from backend.config import current_season_start_year, settings
from backend.database import Base
from backend.models import (
    ApiCacheLog,
    BotSetting,
    League,
    Match,
    ModelPrediction,
    OddsSnapshot,
    PaperBet,
    Player,
    PlayerMatchStat,
    Team,
)
from backend.routers import bot_control
from backend.services.api_clients.espn_client import (
    EspnClient,
    estimate_minutes_played,
    parse_availability,
)
from backend.services.api_clients.football_stats_client import FootballStatsClient
from backend.services.api_clients.ingest_utils import (
    SyncReport,
    normalize_name,
    team_name_similarity,
)
from backend.services.api_clients.odds_api_client import (
    OddsApiClient,
    OddsSyncReport,
    match_player_by_name,
)
from backend.services.cache_guard import (
    can_spend_quota,
    log_api_call,
    paced_allowance,
    reset_provider_reports,
)

NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)


@pytest.fixture(autouse=True)
def _isolate_provider_state(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    reset_provider_reports()
    EspnClient._range_unsupported.clear()
    monkeypatch.setattr(settings, "FOOTBALL_SEASON", "")
    monkeypatch.setattr(settings, "STATS_MAX_DETAIL_REQUESTS_PER_CYCLE", 60)
    yield
    reset_provider_reports()
    EspnClient._range_unsupported.clear()
    bot_engine._last_live_sync = None


@pytest.fixture()
def db(tmp_path: Path) -> Generator[Session, None, None]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'live_test.db'}", connect_args={"check_same_thread": False}
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn: Any, _rec: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(bind=engine)
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%MZ")


# ---------------------------------------------------------------------------------------------
# ESPN fake API
# ---------------------------------------------------------------------------------------------
def _espn_competitor(side: str, team_id: str, name: str, abbr: str, score: str, shots: int | None = None) -> dict[str, Any]:
    stats = []
    if shots is not None:
        stats = [
            {"name": "totalShots", "displayValue": str(shots)},
            {"name": "shotsOnTarget", "displayValue": str(shots // 2)},
            {"name": "wonCorners", "displayValue": "5"},
        ]
    return {
        "id": team_id,
        "homeAway": side,
        "score": score,
        "team": {"id": team_id, "displayName": name, "abbreviation": abbr, "logo": f"https://a.espncdn.com/{team_id}.png"},
        "statistics": stats,
    }


def _espn_event(
    eid: str,
    kickoff: datetime,
    home: tuple[str, str, str],
    away: tuple[str, str, str],
    finished: bool,
    score: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    status = (
        {"type": {"id": "28", "name": "STATUS_FULL_TIME", "state": "post", "completed": True}}
        if finished
        else {"type": {"id": "1", "name": "STATUS_SCHEDULED", "state": "pre", "completed": False}}
    )
    return {
        "id": eid,
        "date": _iso(kickoff),
        "status": status,
        "competitions": [
            {
                "id": eid,
                "date": _iso(kickoff),
                "competitors": [
                    _espn_competitor("home", *home, str(score[0]), shots=14 if finished else None),
                    _espn_competitor("away", *away, str(score[1]), shots=8 if finished else None),
                ],
            }
        ],
    }


def _stat(name: str, value: float) -> dict[str, Any]:
    return {"name": name, "value": float(value), "displayValue": str(int(value))}


def _roster_entry(
    athlete_id: str,
    name: str,
    pos: str,
    starter: bool,
    subbed_in: bool = False,
    subbed_out: bool = False,
    sub_clock: str | None = None,
    shots: int = 0,
    sot: int = 0,
    goals: int = 0,
    yellow: int = 0,
    played: bool = True,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "active": True,
        "starter": starter,
        "jersey": "9",
        "athlete": {"id": athlete_id, "displayName": name, "fullName": name},
        "position": {"abbreviation": pos, "name": pos},
        "subbedIn": subbed_in,
        "subbedOut": subbed_out,
        "stats": [
            _stat("appearances", 1 if played else 0),
            _stat("totalShots", shots),
            _stat("shotsOnTarget", sot),
            _stat("totalGoals", goals),
            _stat("goalAssists", 0),
            _stat("foulsCommitted", 1),
            _stat("yellowCards", yellow),
            _stat("redCards", 0),
        ],
    }
    if sub_clock:
        entry["plays"] = [{"clock": {"displayValue": sub_clock}, "substitution": True}]
    return entry


def _espn_summary(home_id: str, away_id: str, prefix: str) -> dict[str, Any]:
    return {
        "boxscore": {
            "teams": [
                {
                    "team": {"id": home_id},
                    "homeAway": "home",
                    "statistics": [
                        {"name": "yellowCards", "displayValue": "2"},
                        {"name": "wonCorners", "displayValue": "5"},
                        {"name": "totalShots", "displayValue": "14"},
                        {"name": "shotsOnTarget", "displayValue": "6"},
                    ],
                },
                {
                    "team": {"id": away_id},
                    "homeAway": "away",
                    "statistics": [
                        {"name": "yellowCards", "displayValue": "3"},
                        {"name": "wonCorners", "displayValue": "4"},
                        {"name": "totalShots", "displayValue": "8"},
                        {"name": "shotsOnTarget", "displayValue": "2"},
                    ],
                },
            ]
        },
        "rosters": [
            {
                "homeAway": "home",
                "team": {"id": home_id},
                "roster": [
                    _roster_entry(f"{prefix}1", f"Striker {prefix}", "F", True, subbed_out=True, sub_clock="75'", shots=4, sot=2, goals=1),
                    _roster_entry(f"{prefix}2", f"Sub {prefix}", "SUB", False, subbed_in=True, sub_clock="75'", shots=1),
                    _roster_entry(f"{prefix}3", f"Unused {prefix}", "SUB", False, played=False),
                ],
            },
            {
                "homeAway": "away",
                "team": {"id": away_id},
                "roster": [
                    _roster_entry(f"{prefix}4", f"Keeper {prefix}", "G", True),
                    _roster_entry(f"{prefix}5", f"Defender {prefix}", "CD-L", True, yellow=1),
                ],
            },
        ],
    }


ESPN_FIXTURES: dict[str, list[dict[str, Any]]] = {
    "esp.1": [
        _espn_event("9001", NOW - timedelta(days=3), ("97", "Osasuna", "OSA"), ("3751", "Elche", "ELC"), True, (2, 0)),
        _espn_event("9002", NOW - timedelta(days=3, hours=2), ("93", "Athletic Club", "ATH"), ("86", "Real Madrid", "RMA"), True, (1, 1)),
        _espn_event("9003", NOW + timedelta(hours=20), ("1068", "Atlético Madrid", "ATM"), ("244", "Real Betis", "BET"), False),
    ],
    "eng.1": [
        _espn_event("9101", NOW - timedelta(days=2), ("368", "Everton", "EVE"), ("370", "Fulham", "FUL"), True, (2, 1)),
        _espn_event("9102", NOW + timedelta(hours=30), ("331", "Brighton & Hove Albion", "BHA"), ("380", "Wolverhampton Wanderers", "WOL"), False),
    ],
}


def _in_range(event: dict[str, Any], dates: str) -> bool:
    if not dates:
        return True
    start_raw, _, end_raw = dates.partition("-")
    end_raw = end_raw or start_raw
    start = datetime.strptime(start_raw, "%Y%m%d").date()
    end = datetime.strptime(end_raw, "%Y%m%d").date()
    kickoff = datetime.strptime(event["date"], "%Y-%m-%dT%H:%MZ").date()
    return start <= kickoff <= end


def _roster_athlete(
    athlete_id: str,
    name: str,
    pos: str = "Forward",
    abbr: str = "F",
    jersey: str = "9",
    age: int = 25,
    injuries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Shape of an ESPN /teams/{id}/roster athlete (flat list, December 2026)."""
    return {
        "id": athlete_id,
        "fullName": name,
        "displayName": name,
        "age": age,
        "dateOfBirth": f"{2026 - age}-03-09T08:00Z",
        "citizenship": "Spain",
        "flag": {"alt": "Spain"},
        "jersey": jersey,
        "position": {"id": "19", "name": pos, "displayName": pos, "abbreviation": abbr, "leaf": False},
        "injuries": injuries or [],
        "status": {"id": "1", "name": "Active", "type": "active", "abbreviation": "Active"},
    }


def make_espn_transport(
    calls: list[str],
    status_code: int = 200,
    reject_ranges: bool = False,
    rosters: dict[str, list[dict[str, Any]]] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if status_code != 200:
            return httpx.Response(status_code, json={"message": "forbidden"})
        parts = request.url.path.split("/")
        if parts[-1] == "roster":
            athletes = (rosters or {}).get(parts[-2], [])
            return httpx.Response(200, json={"timestamp": _iso(NOW), "status": "success", "athletes": athletes})
        slug, kind = parts[-2], parts[-1]
        events = ESPN_FIXTURES.get(slug, [])
        if kind == "scoreboard":
            dates = request.url.params.get("dates", "")
            if reject_ranges and "-" in dates:
                return httpx.Response(400, json={"message": "invalid dates"})
            if reject_ranges and not dates:
                calendar = sorted({e["date"][:10] + "T07:00Z" for e in events})
                return httpx.Response(200, json={"leagues": [{"calendar": calendar}], "events": []})
            return httpx.Response(200, json={"events": [e for e in events if _in_range(e, dates)]})
        if kind == "summary":
            eid = request.url.params.get("event")
            ev = next(e for e in events if e["id"] == eid)
            comps = ev["competitions"][0]["competitors"]
            return httpx.Response(200, json=_espn_summary(comps[0]["id"], comps[1]["id"], f"p{eid}-"))
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


# ---------------------------------------------------------------------------------------------
# Season & config
# ---------------------------------------------------------------------------------------------
def test_season_is_resolved_from_date_or_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert current_season_start_year(date(2026, 12, 9)) == 2026
    assert current_season_start_year(date(2027, 3, 1)) == 2026
    assert current_season_start_year(date(2026, 7, 1)) == 2026
    assert current_season_start_year(date(2026, 6, 30)) == 2025

    monkeypatch.setattr(settings, "FOOTBALL_SEASON", "2025/26")
    assert settings.season_start_year == 2025
    assert settings.season_label == "2025/2026"


def test_live_mode_uses_its_own_database_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DATA_MODE", "live")
    assert settings.resolved_db_path.name == "football_quant_live.db"
    monkeypatch.setattr(settings, "DATA_MODE", "mock")
    assert settings.resolved_db_path.name == "football_quant.db"


def test_env_data_mode_wins_over_stored_setting(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    db.add(BotSetting(key="data_mode", value="mock"))
    db.commit()
    monkeypatch.setattr(settings, "DATA_MODE", "live")
    assert bot_engine.get_settings_dict(db)["data_mode"] == "live"
    # The UI cannot flip the mode: it is not a stored setting any more.
    bot_engine.update_settings_dict(db, {"data_mode": "mock"})
    assert bot_engine.get_settings_dict(db)["data_mode"] == "live"


def test_team_name_matching_across_providers() -> None:
    assert team_name_similarity("Deportivo de La Coruña", "Deportivo La Coruna") == 1.0
    assert team_name_similarity("Real Racing Club", "Racing Santander") == 1.0
    assert team_name_similarity("Málaga CF", "Malaga") == 1.0
    assert team_name_similarity("Hull City", "Hull") == 1.0
    assert team_name_similarity("Sunderland AFC", "Sunderland") == 1.0
    assert team_name_similarity("Athletic Club", "Athletic Bilbao") == 1.0
    assert team_name_similarity("Atlético Madrid", "Atletico Madrid") == 1.0
    assert team_name_similarity("Brighton & Hove Albion", "Brighton and Hove Albion") == 1.0
    assert team_name_similarity("Deportivo Alavés", "Alavés") == 1.0
    assert team_name_similarity("Real Betis", "Real Madrid") < 0.6
    assert team_name_similarity("Manchester City", "Manchester United") < 0.6


# ---------------------------------------------------------------------------------------------
# ESPN
# ---------------------------------------------------------------------------------------------
def test_espn_minutes_are_derived_from_substitutions() -> None:
    starter_off = _roster_entry("1", "A", "F", True, subbed_out=True, sub_clock="75'")
    sub_on = _roster_entry("2", "B", "SUB", False, subbed_in=True, sub_clock="90'+3'")
    unused = _roster_entry("3", "C", "SUB", False, played=False)
    full = _roster_entry("4", "D", "D", True)
    assert estimate_minutes_played(starter_off) == 75
    assert estimate_minutes_played(sub_on) == 1
    assert estimate_minutes_played(unused) == 0
    assert estimate_minutes_played(full) == 90


def test_espn_sync_ingests_fixtures_box_scores_and_player_stats(db: Session) -> None:
    calls: list[str] = []
    report = SyncReport(provider="espn")
    with EspnClient(transport=make_espn_transport(calls), request_delay_seconds=0) as client:
        client.sync(db, report)

    assert report.errors == []
    leagues = {lg.name: lg for lg in db.query(League).all()}
    assert set(leagues) == {"LaLiga", "Premier League"}
    assert leagues["LaLiga"].season == settings.season_label
    assert db.query(Match).count() == 5
    assert db.query(Match).filter(Match.status == "FINISHED").count() == 3
    assert db.query(Match).filter(Match.status == "SCHEDULED").count() == 2

    osasuna = db.query(Match).filter(Match.external_id == "espn:9001").one()
    assert (osasuna.home_goals, osasuna.away_goals) == (2, 0)
    assert (osasuna.home_shots, osasuna.away_shots) == (14, 8)
    assert (osasuna.home_corners, osasuna.away_corners) == (5, 4)
    assert (osasuna.home_yellow_cards, osasuna.away_yellow_cards) == (2, 3)

    rows = {
        p.name: st
        for st, p in db.query(PlayerMatchStat, Player)
        .join(Player, PlayerMatchStat.player_id == Player.id)
        .filter(PlayerMatchStat.match_id == osasuna.id)
        .all()
    }
    assert set(rows) == {"Striker p9001-", "Sub p9001-", "Keeper p9001-", "Defender p9001-"}
    assert rows["Striker p9001-"].minutes_played == 75
    assert rows["Striker p9001-"].shots == 4 and rows["Striker p9001-"].goals == 1
    assert rows["Sub p9001-"].minutes_played == 15
    assert rows["Defender p9001-"].yellow_cards == 1
    positions = {p.name: p.position for p in db.query(Player).all()}
    assert positions["Keeper p9001-"] == "GK"
    assert positions["Defender p9001-"] == "DEF"
    assert positions["Striker p9001-"] == "FWD"
    assert report.match_details_fetched == 3
    assert report.pending_match_details == 0

    # Second run: everything is cached or already ingested, so no HTTP call is made.
    calls.clear()
    second = SyncReport(provider="espn")
    with EspnClient(transport=make_espn_transport(calls), request_delay_seconds=0) as client:
        client.sync(db, second)
    assert calls == []
    assert db.query(Match).count() == 5


def _madrid_roster() -> list[dict[str, Any]]:
    squad = [_roster_athlete(f"rm{i}", f"Madrid Player {i}", jersey=str(i + 1)) for i in range(10)]
    squad.append(_roster_athlete("rm-keeper", "Madrid Keeper", "Goalkeeper", "G", jersey="1", age=34))
    squad.append(
        _roster_athlete(
            "rm-injured",
            "Rodrygo",
            jersey="11",
            injuries=[{"status": "Out", "date": "2026-03-03T00:00Z", "details": {"type": "Knee", "returnDate": "2027-01-20"}}],
        )
    )
    squad.append(
        _roster_athlete("rm-doubt", "Doubtful Player", jersey="5", injuries=[{"status": "Day-To-Day"}])
    )
    return squad


def test_espn_roster_sync_stores_squads_injuries_and_departures(db: Session) -> None:
    calls: list[str] = []
    first = SyncReport(provider="espn")
    with EspnClient(transport=make_espn_transport(calls, rosters={"86": _madrid_roster()}), request_delay_seconds=0) as client:
        client.sync(db, first)
    assert first.errors == []
    assert first.rosters_synced == 1  # the other clubs answered with an empty roster

    madrid = db.query(Team).filter(Team.external_id == "espn:86").one()
    rodrygo = db.query(Player).filter(Player.external_id == "espn:rm-injured").one()
    assert rodrygo.team_id == madrid.id
    assert rodrygo.availability == "injured"
    assert "Knee" in (rodrygo.status_note or "") and "2027-01-20" in (rodrygo.status_note or "")
    assert (rodrygo.jersey, rodrygo.age, rodrygo.nationality) == (11, 25, "Spain")
    assert rodrygo.birth_date == date(2001, 3, 9)
    keeper = db.query(Player).filter(Player.external_id == "espn:rm-keeper").one()
    assert keeper.position == "GK" and keeper.availability == "available"
    assert db.query(Player).filter(Player.external_id == "espn:rm-doubt").one().availability == "doubtful"

    # Madrid's box-score players are not in its synced roster: they are flagged as gone.
    box_player = db.query(Player).filter(Player.external_id == "espn:p9002-4").one()
    assert box_player.team_id == madrid.id and box_player.in_squad is False

    # A transfer: next day, a Madrid player shows up in Betis' roster and leaves Madrid's.
    db.query(ApiCacheLog).delete()
    db.commit()
    moved_roster = [a for a in _madrid_roster() if a["id"] != "rm3"]
    betis_roster = [_roster_athlete("rm3", "Madrid Player 3", jersey="22")]
    second = SyncReport(provider="espn")
    with EspnClient(
        transport=make_espn_transport([], rosters={"86": moved_roster, "244": betis_roster}),
        request_delay_seconds=0,
    ) as client:
        client.sync(db, second)
    betis = db.query(Team).filter(Team.external_id == "espn:244").one()
    moved = db.query(Player).filter(Player.external_id == "espn:rm3").one()
    assert moved.team_id == betis.id and moved.in_squad is True and moved.jersey == 22


def test_old_box_scores_never_move_a_player_back_to_his_former_club(db: Session) -> None:
    from backend.services.api_clients.ingest_utils import upsert_box_score_player

    league, matches = _league_with_history(db, rounds=2)
    old_match, new_match = matches[0], matches[-1]
    assert old_match.kickoff_utc < new_match.kickoff_utc
    player = upsert_box_score_player(db, "espn:mover", new_match.home_team_id, "Mover", "FWD", new_match.kickoff_utc)
    db.add(PlayerMatchStat(match_id=new_match.id, player_id=player.id, team_id=new_match.home_team_id,
                           is_home=True, minutes_played=90))
    db.commit()
    # Re-reading an older match where he played for another club keeps his current club.
    other_team = old_match.away_team_id if old_match.away_team_id != new_match.home_team_id else old_match.home_team_id
    upsert_box_score_player(db, "espn:mover", other_team, "Mover", "FWD", old_match.kickoff_utc)
    assert player.team_id == new_match.home_team_id
    # A newer match does move him.
    later = new_match.kickoff_utc + timedelta(days=7)
    upsert_box_score_player(db, "espn:mover", other_team, "Mover", "FWD", later)
    assert player.team_id == other_team


def test_espn_injury_status_mapping() -> None:
    assert parse_availability({"injuries": []}) == ("available", None)
    assert parse_availability({"injuries": [{"status": "Out"}]})[0] == "injured"
    assert parse_availability({"injuries": [{"type": {"description": "day-to-day"}}]})[0] == "doubtful"
    assert parse_availability({"injuries": [{"status": "Suspension"}]})[0] == "suspended"
    assert parse_availability({"status": {"type": "injured"}})[0] == "injured"


def test_espn_detail_budget_prioritises_recent_matches(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STATS_MAX_DETAIL_REQUESTS_PER_CYCLE", 1)
    report = SyncReport(provider="espn")
    with EspnClient(transport=make_espn_transport([]), request_delay_seconds=0) as client:
        client.sync(db, report)
    assert report.match_details_fetched == 1
    assert report.pending_match_details == 2
    newest = db.query(Match).filter(Match.external_id == "espn:9101").one()
    assert db.query(PlayerMatchStat).filter(PlayerMatchStat.match_id == newest.id).count() > 0


def test_espn_falls_back_to_match_days_when_ranges_are_rejected(db: Session) -> None:
    calls: list[str] = []
    report = SyncReport(provider="espn")
    with EspnClient(transport=make_espn_transport(calls, reject_ranges=True), request_delay_seconds=0) as client:
        client.sync(db, report)
    assert report.errors == []
    assert db.query(Match).count() == 5
    # One rejected range per league, then only calendar + single-day requests.
    assert sum(1 for c in calls if "dates=" in c and "-" in c.split("dates=")[1].split("&")[0]) == 2


def test_espn_forbidden_is_reported_not_raised(db: Session) -> None:
    calls: list[str] = []
    report = SyncReport(provider="espn")
    with EspnClient(transport=make_espn_transport(calls, status_code=403), request_delay_seconds=0) as client:
        client.sync(db, report)
    assert any("ESPN_USER_AGENT" in err for err in report.errors)
    assert len(calls) == 1  # stops after the first 403


# ---------------------------------------------------------------------------------------------
# API-Football
# ---------------------------------------------------------------------------------------------
def _af_fixture(fid: int, kickoff: datetime, home: tuple[int, str], away: tuple[int, str], short: str, goals: tuple[int | None, int | None]) -> dict[str, Any]:
    return {
        "fixture": {"id": fid, "date": kickoff.isoformat(), "status": {"short": short}},
        "league": {"id": 140, "season": 2026, "round": "Regular Season - 15"},
        "teams": {
            "home": {"id": home[0], "name": home[1], "logo": "x"},
            "away": {"id": away[0], "name": away[1], "logo": "y"},
        },
        "goals": {"home": goals[0], "away": goals[1]},
    }


def make_api_football_transport(calls: list[httpx.Request], plan_error: bool = False) -> httpx.MockTransport:
    finished = _af_fixture(1001, NOW - timedelta(days=2), (727, "Osasuna"), (797, "Elche"), "FT", (2, 0))
    scheduled = _af_fixture(1002, NOW + timedelta(days=2), (530, "Atletico Madrid"), (543, "Real Betis"), "NS", (None, None))

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        params = request.url.params
        headers = {"x-ratelimit-requests-remaining": "90"}
        if plan_error:
            return httpx.Response(
                200,
                json={
                    "errors": {"plan": "Free plans do not have access to this season, try from 2022 to 2024."},
                    "response": [],
                },
                headers=headers,
            )
        if "ids" in params:
            detail = dict(finished)
            detail["statistics"] = [
                {"team": {"id": 727}, "statistics": [
                    {"type": "Shots on Goal", "value": 6},
                    {"type": "Total Shots", "value": 14},
                    {"type": "Corner Kicks", "value": 5},
                    {"type": "Yellow Cards", "value": 2},
                    {"type": "expected_goals", "value": "1.84"},
                ]},
                {"team": {"id": 797}, "statistics": [
                    {"type": "Shots on Goal", "value": 2},
                    {"type": "Total Shots", "value": 8},
                    {"type": "Corner Kicks", "value": 4},
                    {"type": "Yellow Cards", "value": None},
                    {"type": "expected_goals", "value": "0.61"},
                ]},
            ]
            detail["players"] = [
                {"team": {"id": 727}, "players": [
                    {"player": {"id": 47380, "name": "A. Budimir", "photo": "p"}, "statistics": [{
                        "games": {"minutes": 75, "position": "F", "substitute": False},
                        "shots": {"total": 4, "on": 2},
                        "goals": {"total": 1, "assists": None},
                        "passes": {"total": 20, "accuracy": "14"},
                        "tackles": {"total": None},
                        "fouls": {"committed": 1},
                        "cards": {"yellow": 0, "red": 0},
                    }]},
                    {"player": {"id": 1, "name": "Bench Guy"}, "statistics": [{"games": {"minutes": None, "position": "M"}}]},
                ]},
            ]
            return httpx.Response(200, json={"errors": [], "response": [detail]}, headers=headers)
        return httpx.Response(200, json={"errors": [], "response": [finished, scheduled]}, headers=headers)

    return httpx.MockTransport(handler)


def test_api_football_uses_current_season_and_batches_details(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "API_FOOTBALL_KEY", "test-key")
    calls: list[httpx.Request] = []
    report = SyncReport(provider="api_football")
    with FootballStatsClient("api_football", transport=make_api_football_transport(calls)) as client:
        client.sync(db, report)

    assert report.errors == []
    season_calls = [c for c in calls if "season" in c.url.params]
    assert {c.url.params["season"] for c in season_calls} == {str(settings.season_start_year)}
    id_calls = [c for c in calls if "ids" in c.url.params]
    assert len(id_calls) == 1 and id_calls[0].url.params["ids"] == "1001"

    match = db.query(Match).filter(Match.external_id == "api_football:1001").one()
    assert match.matchday == 15
    assert (match.home_shots, match.home_corners, match.home_yellow_cards) == (14, 5, 2)
    assert match.away_yellow_cards == 0
    assert match.home_xg == pytest.approx(1.84)
    stats = db.query(PlayerMatchStat).filter(PlayerMatchStat.match_id == match.id).all()
    assert len(stats) == 1 and stats[0].shots == 4 and stats[0].minutes_played == 75


def test_api_football_keeps_a_daily_reserve_for_the_fixture_list(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services.api_clients.football_stats_client import API_FOOTBALL_DAILY_RESERVE
    from backend.services.cache_guard import QUOTA_LIMITS

    monkeypatch.setattr(settings, "API_FOOTBALL_KEY", "test-key")
    limit = QUOTA_LIMITS["api_football"][1]
    # Earlier today: everything but the two fixture-list calls and the reserve was spent.
    log_api_call(db, "api_football", "/earlier", "h", limit - API_FOOTBALL_DAILY_RESERVE - 2, 200, 0)
    calls: list[httpx.Request] = []
    report = SyncReport(provider="api_football")
    with FootballStatsClient("api_football", transport=make_api_football_transport(calls)) as client:
        client.sync(db, report)

    assert [c for c in calls if "season" in c.url.params]  # results still refreshed
    assert not [c for c in calls if "ids" in c.url.params]  # stats wait for tomorrow
    assert any("peticiones del día" in note for note in report.notes)


def test_api_football_free_plan_season_error_is_explained(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "API_FOOTBALL_KEY", "test-key")
    calls: list[httpx.Request] = []
    report = SyncReport(provider="api_football")
    with FootballStatsClient("api_football", transport=make_api_football_transport(calls, plan_error=True)) as client:
        client.sync(db, report)

    assert len(calls) == 1  # stops instead of burning the daily quota
    assert any("FOOTBALL_STATS_PROVIDER=espn" in err for err in report.errors)
    log = db.query(ApiCacheLog).one()
    assert log.credits_used == 1
    assert log.expires_at <= log.fetched_at  # the error answer is never cached as data


# ---------------------------------------------------------------------------------------------
# The Odds API
# ---------------------------------------------------------------------------------------------
def _seed_live_fixtures(db: Session) -> dict[str, Match]:
    report = SyncReport(provider="espn")
    with EspnClient(transport=make_espn_transport([]), request_delay_seconds=0) as client:
        client.sync(db, report)
    betis_match = db.query(Match).filter(Match.external_id == "espn:9003").one()
    db.add(Player(external_id="espn:griezmann", team_id=betis_match.home_team_id, name="Antoine Griezmann", position="FWD", age=0))
    db.commit()
    return {
        "laliga": betis_match,
        "epl": db.query(Match).filter(Match.external_id == "espn:9102").one(),
    }


def make_odds_transport(calls: list[httpx.Request]) -> httpx.MockTransport:
    def bookmakers(home: str, away: str) -> list[dict[str, Any]]:
        return [
            {
                "key": key,
                "title": title,
                "markets": [
                    {"key": "h2h", "outcomes": [
                        {"name": home, "price": h},
                        {"name": "Draw", "price": 3.4},
                        {"name": away, "price": a},
                    ]},
                    {"key": "totals", "outcomes": [
                        {"name": "Over", "price": 1.95, "point": 2.5},
                        {"name": "Under", "price": 1.9, "point": 2.5},
                        {"name": "Over", "price": 1.8, "point": 2.25},
                        {"name": "Under", "price": 2.05, "point": 2.25},
                    ]},
                ],
            }
            for key, title, h, a in (("pinnacle", "Pinnacle", 2.1, 3.6), ("bet365", "Bet365", 2.05, 3.5))
        ]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path.endswith("/soccer_spain_la_liga/odds"):
            body = [{
                "id": "evt-laliga",
                "home_team": "Atlético Madrid",
                "away_team": "Real Betis",
                "commence_time": _iso(NOW + timedelta(hours=20)),
                "bookmakers": bookmakers("Atlético Madrid", "Real Betis"),
            }, {
                "id": "evt-unknown",
                "home_team": "Girona",
                "away_team": "Getafe",
                "commence_time": _iso(NOW + timedelta(hours=26)),
                "bookmakers": [],
            }]
            return httpx.Response(200, json=body, headers={"x-requests-last": "2", "x-requests-remaining": "470"})
        if path.endswith("/soccer_epl/odds"):
            body = [{
                "id": "evt-epl",
                "home_team": "Brighton and Hove Albion",
                "away_team": "Wolverhampton Wanderers",
                "commence_time": _iso(NOW + timedelta(hours=30)),
                "bookmakers": bookmakers("Brighton and Hove Albion", "Wolverhampton Wanderers"),
            }]
            return httpx.Response(200, json=body, headers={"x-requests-last": "2", "x-requests-remaining": "468"})
        if "/events/evt-laliga/odds" in path:
            body = {
                "id": "evt-laliga",
                "bookmakers": [
                    {"key": "draftkings", "title": "DraftKings", "markets": [
                        {"key": "player_shots", "outcomes": [
                            {"name": "Over", "description": "Antoine Griezmann", "price": 1.9, "point": 1.5},
                            {"name": "Under", "description": "Antoine Griezmann", "price": 1.85, "point": 1.5},
                            {"name": "Over", "description": "Nobody Known", "price": 2.0, "point": 0.5},
                        ]},
                    ]},
                ],
            }
            return httpx.Response(200, json=body, headers={"x-requests-last": "1", "x-requests-remaining": "467"})
        if "/events/evt-epl/odds" in path:
            return httpx.Response(200, json={"id": "evt-epl", "bookmakers": []}, headers={"x-requests-last": "0", "x-requests-remaining": "467"})
        return httpx.Response(404, json={"message": "not found"})

    return httpx.MockTransport(handler)


def test_odds_sync_matches_teams_counts_real_credits_and_ingests_props(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    fixtures = _seed_live_fixtures(db)
    monkeypatch.setattr(settings, "THE_ODDS_API_KEY", "test-key")
    monkeypatch.setattr(settings, "ODDS_PLAYER_PROPS", "true")
    calls: list[httpx.Request] = []
    report = OddsSyncReport()
    with OddsApiClient(transport=make_odds_transport(calls)) as client:
        client.sync(db, report)

    assert report.errors == []
    assert report.events_matched == 2
    assert report.events_unmatched == ["Girona - Getafe"]
    laliga_snaps = db.query(OddsSnapshot).filter(OddsSnapshot.match_id == fixtures["laliga"].id, OddsSnapshot.player_id.is_(None)).all()
    assert {s.market for s in laliga_snaps} == {"1X2", "OU_2.5"}  # 2.25 Asian line skipped
    home_prices = {s.bookmaker: s.odd_decimal for s in laliga_snaps if s.market == "1X2" and s.selection == "HOME"}
    assert home_prices == {"Pinnacle": 2.1, "Bet365": 2.05}
    epl_snaps = db.query(OddsSnapshot).filter(OddsSnapshot.match_id == fixtures["epl"].id).count()
    assert epl_snaps > 0

    props = db.query(OddsSnapshot).filter(OddsSnapshot.player_id.isnot(None)).all()
    assert {(p.market, p.selection, p.line, p.bookmaker) for p in props} == {
        ("PLAYER_SHOTS", "OVER", 1.5, "DraftKings"),
        ("PLAYER_SHOTS", "UNDER", 1.5, "DraftKings"),
    }
    assert report.prop_events_fetched == 2
    assert report.remaining_reported == 467

    logs = db.query(ApiCacheLog).filter(ApiCacheLog.provider == "the_odds_api").all()
    assert sum(log.credits_used for log in logs) == 2 + 2 + 1 + 0  # real cost from x-requests-last
    assert all("apiKey" not in log.endpoint for log in logs)
    empty_props = next(log for log in logs if "evt-epl" in log.endpoint)
    assert (empty_props.expires_at - empty_props.fetched_at) <= timedelta(hours=6, seconds=1)

    # A second run inside the TTL window spends nothing.
    calls.clear()
    with OddsApiClient(transport=make_odds_transport(calls)) as client:
        client.sync(db, OddsSyncReport())
    assert calls == []


def test_player_name_matching() -> None:
    players = [
        Player(name="Antoine Griezmann", position="FWD", age=0, team_id=1),
        Player(name="Pedri", position="MID", age=0, team_id=1),
        Player(name="Vinícius Júnior", position="FWD", age=0, team_id=2),
        Player(name="Marcos Llorente", position="MID", age=0, team_id=1),
        Player(name="Diego Llorente", position="DEF", age=0, team_id=2),
    ]
    assert match_player_by_name("Antoine Griezmann", players).name == "Antoine Griezmann"
    assert match_player_by_name("Vinicius Junior", players).name == "Vinícius Júnior"
    assert match_player_by_name("Pedri Gonzalez", players).name == "Pedri"
    assert match_player_by_name("M. Llorente", players).name == "Marcos Llorente"
    assert match_player_by_name("Llorente", players) is None  # ambiguous


def test_player_name_matching_handles_suffixes_letters_and_compound_names() -> None:
    players = [
        Player(name="Vinícius Júnior", position="FWD", age=0, team_id=2, in_squad=True),
        Player(name="Martin Ødegaard", position="MID", age=0, team_id=3, in_squad=True),
        Player(name="Fermín López", position="MID", age=0, team_id=1, in_squad=True),
        Player(name="Rasmus Højlund", position="FWD", age=0, team_id=4, in_squad=True),
        Player(name="Old Striker", position="FWD", age=0, team_id=1, in_squad=False),
        Player(name="Old Striker", position="FWD", age=0, team_id=1, in_squad=True),
    ]
    assert normalize_name("Martin Ødegaard") == "martin odegaard"
    assert match_player_by_name("Vinicius Jr.", players).name == "Vinícius Júnior"
    assert match_player_by_name("Martin Odegaard", players).name == "Martin Ødegaard"
    assert match_player_by_name("Rasmus Hojlund", players).name == "Rasmus Højlund"
    assert match_player_by_name("Fermin Lopez Marin", players).name == "Fermín López"
    # Current squad member wins over a namesake who left the club.
    assert match_player_by_name("Old Striker", players).in_squad is True


def test_player_name_matching_never_decides_on_a_surname_alone() -> None:
    players = [
        Player(name="Ferran Torres", position="FWD", age=0, team_id=1, in_squad=True),
        Player(name="Reece James", position="DEF", age=0, team_id=2, in_squad=True),
        Player(name="Ángel Correa", position="FWD", age=0, team_id=3, in_squad=True),
        Player(name="Fran García", position="DEF", age=0, team_id=4, in_squad=True),
        Player(name="Eric García", position="DEF", age=0, team_id=4, in_squad=False),
        Player(name="Kylian Mbappé", position="FWD", age=0, team_id=4, in_squad=True),
        Player(name="Dani Carvajal", position="DEF", age=0, team_id=4, in_squad=True),
    ]
    # Another player with the same surname is not him.
    assert match_player_by_name("Pau Torres", players) is None
    assert match_player_by_name("Daniel James", players) is None
    assert match_player_by_name("Joaquin Correa", players) is None
    # An exact name beats a loose match with a current team-mate, even for a player who left.
    found = match_player_by_name("Eric Garcia", players)
    assert found is not None and found.name == "Eric García" and found.in_squad is False
    # One-word names and first initial + surname still work.
    assert match_player_by_name("Mbappe", players).name == "Kylian Mbappé"
    assert match_player_by_name("Daniel Carvajal", players).name == "Dani Carvajal"


def test_partial_rosters_never_exile_box_score_players(db: Session) -> None:
    from backend.services.api_clients.ingest_utils import (
        ROSTER_MIN_ATHLETES,
        upsert_box_score_player,
    )

    league, matches = _league_with_history(db, rounds=2)
    match = matches[-1]
    team_id = match.home_team_id
    synced_after = match.kickoff_utc + timedelta(days=1)

    # Only 3 players came back from the club's roster after the match: a partial answer.
    for i in range(3):
        db.add(Player(external_id=f"espn:partial{i}", team_id=team_id, name=f"Listed {i}",
                      position="MID", age=25, in_squad=True, roster_synced_at=synced_after))
    db.commit()
    newcomer = upsert_box_score_player(db, "espn:box1", team_id, "Box Player", "FWD", match.kickoff_utc)
    assert newcomer.in_squad is True

    # A full roster after the match without him: he has left the club.
    for i in range(ROSTER_MIN_ATHLETES):
        db.add(Player(external_id=f"espn:full{i}", team_id=team_id, name=f"Full {i}",
                      position="MID", age=25, in_squad=True, roster_synced_at=synced_after))
    db.commit()
    gone = upsert_box_score_player(db, "espn:box2", team_id, "Gone Player", "FWD", match.kickoff_utc)
    assert gone.in_squad is False
    # Re-reading the same box score does not bring him back...
    upsert_box_score_player(db, "espn:box2", team_id, "Gone Player", "FWD", match.kickoff_utc)
    assert gone.in_squad is False
    # ...but playing for the club after that roster does.
    upsert_box_score_player(db, "espn:box2", team_id, "Gone Player", "FWD", synced_after + timedelta(days=3))
    assert gone.in_squad is True


def test_monthly_odds_quota_is_paced(db: Session) -> None:
    assert paced_allowance(480, datetime(2026, 12, 1, tzinfo=timezone.utc)) == 15
    assert paced_allowance(480, datetime(2026, 12, 31, tzinfo=timezone.utc)) == 480
    allowance = paced_allowance(480, datetime.now(timezone.utc))
    if allowance < 2:
        pytest.skip("allowance too small on this day to exercise pacing")
    log_api_call(db, "the_odds_api", "/v4/sports/x/odds", "h", allowance - 1, 200, 0)
    assert can_spend_quota(db, "the_odds_api", credits=1) is True
    assert can_spend_quota(db, "the_odds_api", credits=2) is False


# ---------------------------------------------------------------------------------------------
# Modeling, settlement and closing lines
# ---------------------------------------------------------------------------------------------
def _league_with_history(db: Session, rounds: int = 12) -> tuple[League, list[Match]]:
    league = League(external_id="espn:test", name="Test League", country="X", season="2026/2027")
    db.add(league)
    db.flush()
    teams = [Team(external_id=f"espn:t{i}", league_id=league.id, name=f"Team {i}", short_name=f"T{i}") for i in range(4)]
    db.add_all(teams)
    db.flush()
    start = NOW - timedelta(days=7 * rounds + 7)
    pairings = [((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2)), ((1, 0), (3, 2)), ((2, 0), (3, 1)), ((3, 0), (2, 1))]
    scores = [(2, 0), (1, 1), (0, 1), (3, 2), (1, 0), (2, 2), (0, 0), (4, 1), (1, 2), (2, 1), (0, 3), (1, 1)]
    matches: list[Match] = []
    for r in range(rounds):
        for g, (h, a) in enumerate(pairings[r % len(pairings)]):
            hg, ag = scores[(r + g) % len(scores)]
            m = Match(
                external_id=f"espn:m{r}-{g}",
                league_id=league.id,
                home_team_id=teams[h].id,
                away_team_id=teams[a].id,
                matchday=r + 1,
                kickoff_utc=start + timedelta(days=7 * r, hours=g),
                status="FINISHED",
                home_goals=hg,
                away_goals=ag,
            )
            db.add(m)
            matches.append(m)
    db.commit()
    return league, matches


def test_finished_match_predictions_use_only_pre_kickoff_data(db: Session) -> None:
    league, matches = _league_with_history(db)
    bot_engine.recalculate_models_and_value_bets(db)

    preds = {p.match_id: p for p in db.query(ModelPrediction).all()}
    early = [m for m in matches if m.matchday <= 5]
    assert all(m.id not in preds for m in early)  # not enough prior games yet

    target = next(m for m in matches if m.matchday == 10)
    assert target.id in preds
    n0 = bot_engine.get_settings_dict(db)["bayesian_prior_n0"]
    leak_free = bot_engine.compute_team_strengths(db, league.id, n0=n0, before_dt=target.kickoff_utc)
    full_season = bot_engine.compute_team_strengths(db, league.id, n0=n0)

    def lam(strengths: dict[str, Any]) -> float:
        h = strengths["teams"][target.home_team_id]
        a = strengths["teams"][target.away_team_id]
        lh, _ = bot_engine.expected_goals_lambdas(
            h["attack_home"], h["defense_home"], a["attack_away"], a["defense_away"],
            strengths["league_home_avg"], strengths["league_away_avg"],
        )
        return lh

    assert preds[target.id].lambda_home == pytest.approx(lam(leak_free), rel=1e-12)
    assert preds[target.id].lambda_home != pytest.approx(lam(full_season), rel=1e-6)
    assert bot_engine._ensure_utc(preds[target.id].calculated_at) < bot_engine._ensure_utc(target.kickoff_utc)


def test_player_prop_bets_wait_for_stats_before_settling(db: Session) -> None:
    league, matches = _league_with_history(db, rounds=1)
    match = matches[0]
    match.kickoff_utc = NOW - timedelta(hours=3)  # final whistle just now
    player = Player(external_id="espn:pp", team_id=match.home_team_id, name="Shooter", position="FWD", age=0)
    other = Player(external_id="espn:po", team_id=match.away_team_id, name="Other", position="FWD", age=0)
    away_starter = Player(external_id="espn:pa", team_id=match.away_team_id, name="Starter", position="MID", age=0)
    db.add_all([player, other, away_starter])
    db.flush()
    bet = PaperBet(match_id=match.id, player_id=player.id, market="PLAYER_SHOTS", selection="OVER", line=1.5,
                   bookmaker="DraftKings", odd_taken=2.0, prob_bot=0.5, stake_units=1.0)
    absent = PaperBet(match_id=match.id, player_id=other.id, market="PLAYER_SOT", selection="OVER", line=0.5,
                      bookmaker="DraftKings", odd_taken=2.0, prob_bot=0.5, stake_units=1.0)
    db.add_all([bet, absent])
    db.commit()

    assert bot_engine.settle_pending_paper_bets(db) == 0
    db.commit()
    assert bet.status == "PENDING" and absent.status == "PENDING"

    db.add(PlayerMatchStat(match_id=match.id, player_id=player.id, team_id=match.home_team_id, is_home=True,
                           minutes_played=90, shots=3, shots_on_target=1))
    db.commit()
    # Only the home side's box score is in: the away player's bet keeps waiting.
    assert bot_engine.settle_pending_paper_bets(db) == 1
    db.commit()
    assert bet.status == "WON" and bet.profit_units == pytest.approx(1.0)
    assert absent.status == "PENDING"

    db.add(PlayerMatchStat(match_id=match.id, player_id=away_starter.id, team_id=match.away_team_id,
                           is_home=False, minutes_played=90))
    db.commit()
    assert bot_engine.settle_pending_paper_bets(db) == 1
    assert absent.status == "VOID"  # his side's stats are in, but he did not play


def test_player_prop_bets_void_when_box_score_never_arrives(db: Session) -> None:
    league, matches = _league_with_history(db, rounds=1)
    match = matches[0]
    match.kickoff_utc = NOW - bot_engine.PROP_STATS_GRACE - timedelta(hours=1)
    player = Player(external_id="espn:pg", team_id=match.home_team_id, name="Ghost", position="FWD", age=0)
    db.add(player)
    db.flush()
    bet = PaperBet(match_id=match.id, player_id=player.id, market="PLAYER_SHOTS", selection="OVER", line=0.5,
                   bookmaker="DraftKings", odd_taken=1.5, prob_bot=0.7, stake_units=1.0)
    db.add(bet)
    db.commit()
    assert bot_engine.settle_pending_paper_bets(db) == 1
    assert bet.status == "VOID" and bet.profit_units == 0.0


def test_card_props_count_red_cards(db: Session) -> None:
    league, matches = _league_with_history(db, rounds=1)
    match = matches[0]
    match.kickoff_utc = NOW - timedelta(hours=3)
    player = Player(external_id="espn:pr", team_id=match.home_team_id, name="Hothead", position="DEF", age=0)
    db.add(player)
    db.flush()
    bet = PaperBet(match_id=match.id, player_id=player.id, market="PLAYER_CARDS", selection="OVER", line=0.5,
                   bookmaker="DraftKings", odd_taken=4.0, prob_bot=0.3, stake_units=1.0)
    db.add(bet)
    db.add(PlayerMatchStat(match_id=match.id, player_id=player.id, team_id=match.home_team_id, is_home=True,
                           minutes_played=38, yellow_cards=0, red_cards=1))
    db.commit()
    assert bot_engine.settle_pending_paper_bets(db) == 1
    assert bet.status == "WON"  # a straight red is a card


def test_closing_lines_are_the_last_price_before_kickoff(db: Session) -> None:
    league, matches = _league_with_history(db, rounds=1)
    match = matches[0]
    match.kickoff_utc = NOW - timedelta(hours=2)
    kickoff = match.kickoff_utc
    for captured, price in ((kickoff - timedelta(hours=10), 2.0), (kickoff - timedelta(hours=1), 1.9), (kickoff + timedelta(minutes=30), 1.5)):
        db.add(OddsSnapshot(match_id=match.id, bookmaker="Pinnacle", market="1X2", selection="HOME",
                            odd_decimal=price, captured_at=captured))
    bet = PaperBet(match_id=match.id, market="1X2", selection="HOME", bookmaker="Bet365",
                   odd_taken=2.1, prob_bot=0.5, stake_units=1.0,
                   placed_at=kickoff - timedelta(hours=5))
    # Placed after the last capture before kick-off: no later price to compare with.
    late_bet = PaperBet(match_id=match.id, market="1X2", selection="HOME", bookmaker="Pinnacle",
                        odd_taken=1.9, prob_bot=0.55, stake_units=1.0,
                        placed_at=kickoff - timedelta(minutes=30))
    db.add_all([bet, late_bet])
    db.commit()

    assert bot_engine.mark_closing_lines(db) == 1
    db.commit()
    closing = db.query(OddsSnapshot).filter(OddsSnapshot.is_closing_line.is_(True)).one()
    assert closing.odd_decimal == 1.9
    bot_engine.settle_pending_paper_bets(db)
    assert bet.closing_odd == 1.9  # Bet365 has no closing line: the sharp book's is used
    assert late_bet.closing_odd is None  # same capture as the price taken: CLV stays empty
    assert bot_engine.mark_closing_lines(db) == 0  # idempotent


def test_withdrawn_lines_are_neither_current_nor_closing(db: Session) -> None:
    """A line or bookmaker missing from the latest capture has been withdrawn."""
    league, matches = _league_with_history(db, rounds=1)
    match = matches[0]
    match.kickoff_utc = NOW - timedelta(hours=1)
    kickoff = match.kickoff_utc
    early, late = kickoff - timedelta(hours=30), kickoff - timedelta(hours=2)
    rows = [
        # 30 h before: Pinnacle and Bet365 offer 2.5 goals.
        ("Pinnacle", "OU_2.5", "OVER", 2.5, 1.95, early),
        ("Pinnacle", "OU_2.5", "UNDER", 2.5, 1.95, early),
        ("Bet365", "OU_2.5", "UNDER", 2.5, 2.05, early),
        ("Bet365", "1X2", "HOME", None, 2.4, early),
        # 2 h before: only Pinnacle, and only the 3.5 line.
        ("Pinnacle", "OU_3.5", "OVER", 3.5, 3.1, late),
        ("Pinnacle", "OU_3.5", "UNDER", 3.5, 1.38, late),
    ]
    for book, market, sel, line, price, captured in rows:
        db.add(OddsSnapshot(match_id=match.id, bookmaker=book, market=market, selection=sel,
                            line=line, odd_decimal=price, captured_at=captured))
    # A player prop captured on its own request keeps its own latest capture.
    player = Player(external_id="espn:p-props", team_id=match.home_team_id, name="Prop Player",
                    position="FWD", age=25)
    db.add(player)
    db.flush()
    db.add(OddsSnapshot(match_id=match.id, player_id=player.id, bookmaker="DraftKings",
                        market="PLAYER_SHOTS", selection="OVER", line=1.5, odd_decimal=1.8,
                        captured_at=kickoff - timedelta(hours=20)))
    db.commit()

    snaps = db.query(OddsSnapshot).filter(OddsSnapshot.match_id == match.id).all()
    current = bot_engine.current_snapshots(snaps)
    assert {(s.bookmaker, s.market) for s in current} == {
        ("Pinnacle", "OU_3.5"),
        ("DraftKings", "PLAYER_SHOTS"),
    }

    assert bot_engine.mark_closing_lines(db) == 3
    db.commit()
    closing = db.query(OddsSnapshot).filter(OddsSnapshot.is_closing_line.is_(True)).all()
    assert {(s.bookmaker, s.market) for s in closing} == {
        ("Pinnacle", "OU_3.5"),
        ("DraftKings", "PLAYER_SHOTS"),
    }


# ---------------------------------------------------------------------------------------------
# Mock / live separation and the full live cycle
# ---------------------------------------------------------------------------------------------
def test_purge_mock_data_keeps_live_rows(db: Session) -> None:
    from backend.services.seed_mock import seed_database

    seed_database(db, force_reset=False)
    _league_with_history(db, rounds=1)
    assert db.query(League).filter(League.external_id.like("mock_%")).count() == 2

    assert bot_engine.purge_mock_data(db) == 2
    assert db.query(League).filter(League.external_id.like("mock_%")).count() == 0
    assert db.query(Team).filter(Team.external_id.like("mock_%")).count() == 0
    assert db.query(Player).filter(Player.external_id.like("mock_%")).count() == 0
    assert db.query(Match).filter(Match.external_id.like("mock_%")).count() == 0
    assert db.query(PaperBet).count() == 0  # the seed's bets lived on mock matches
    assert db.query(League).filter(League.external_id == "espn:test").count() == 1


def test_reset_mock_is_refused_in_live_mode(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DATA_MODE", "live")
    with pytest.raises(HTTPException) as exc:
        bot_control.reset_mock_data(db)
    assert exc.value.status_code == 409


def test_full_live_cycle_reports_and_scans(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DATA_MODE", "live")
    monkeypatch.setattr(settings, "FOOTBALL_STATS_PROVIDER", "espn")
    monkeypatch.setattr(settings, "THE_ODDS_API_KEY", "test-key")
    monkeypatch.setattr(settings, "ODDS_PLAYER_PROPS", "true")
    factory: Callable[..., EspnClient] = lambda *_a, **_k: EspnClient(  # noqa: E731
        transport=make_espn_transport([]), request_delay_seconds=0
    )
    monkeypatch.setattr(bot_engine, "build_stats_client", factory)
    monkeypatch.setattr(bot_engine, "OddsApiClient", lambda: OddsApiClient(transport=make_odds_transport([])))

    bot_engine.run_bot_cycle(db)

    status = bot_control.get_bot_status(db)
    assert status.data_mode == "live"
    assert status.stats_provider == "espn"
    assert status.live_sync is not None
    assert status.live_sync.stats.matches_created == 5
    assert status.live_sync.odds.events_matched == 2
    assert status.live_sync.stats.errors == []
    scheduled_ids = [m.id for m in db.query(Match).filter(Match.status == "SCHEDULED").all()]
    assert db.query(ModelPrediction).filter(ModelPrediction.match_id.in_(scheduled_ids)).count() == 2


# ---------------------------------------------------------------------------------------------
# Several seasons in one live database
# ---------------------------------------------------------------------------------------------
def test_live_tables_and_totals_count_only_the_configured_season(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.routers import matches as matches_router
    from backend.routers import players as players_router
    from backend.routers import teams as teams_router
    from backend.services.api_clients.ingest_utils import assign_matchdays_by_order

    monkeypatch.setattr(settings, "DATA_MODE", "live")
    monkeypatch.setattr(settings, "FOOTBALL_SEASON", "2026")
    league = League(external_id="espn:two-seasons", name="Two Seasons", country="X", season="2026/2027")
    db.add(league)
    db.flush()
    teams = [
        Team(external_id=f"espn:ts{i}", league_id=league.id, name=f"Club {i}", short_name=f"C{i}")
        for i in range(3)
    ]
    db.add_all(teams)
    db.flush()
    club_a, club_b, relegated = teams
    striker = Player(external_id="espn:ts-striker", team_id=club_a.id, name="Two Season Striker",
                     position="FWD", age=27)
    db.add(striker)
    db.flush()

    def play(n: int, home: Team, away: Team, kickoff: datetime, goals: tuple[int, int]) -> Match:
        match = Match(external_id=f"espn:ts-m{n}", league_id=league.id, matchday=0,
                      home_team_id=home.id, away_team_id=away.id, kickoff_utc=kickoff,
                      status="FINISHED", home_goals=goals[0], away_goals=goals[1])
        db.add(match)
        db.flush()
        if striker.team_id in (home.id, away.id):
            db.add(PlayerMatchStat(match_id=match.id, player_id=striker.id, team_id=striker.team_id,
                                   is_home=home.id == striker.team_id, minutes_played=90,
                                   goals=1, shots=3, shots_on_target=2))
        return match

    # 2025/26: three matches, one against the club relegated since.
    play(1, club_a, relegated, datetime(2026, 3, 1, 15, tzinfo=timezone.utc), (2, 0))
    play(2, relegated, club_b, datetime(2026, 3, 8, 15, tzinfo=timezone.utc), (1, 1))
    play(3, club_b, club_a, datetime(2026, 4, 1, 15, tzinfo=timezone.utc), (0, 3))
    # 2026/27: two matches between the clubs still in the league.
    this_season = {
        play(4, club_a, club_b, datetime(2026, 8, 20, 19, tzinfo=timezone.utc), (1, 0)).id,
        play(5, club_b, club_a, datetime(2026, 9, 10, 19, tzinfo=timezone.utc), (2, 2)).id,
    }
    db.commit()

    table = teams_router.list_teams(league_id=None, db=db)
    assert {row.id for row in table} == {club_a.id, club_b.id}  # the relegated club is gone
    a_row = next(row for row in table if row.id == club_a.id)
    assert (a_row.played, a_row.wins, a_row.draws, a_row.points) == (2, 1, 1, 4)

    listed = players_router.list_players(
        league_id=None, team_id=None, position=None, search="Two Season",
        include_inactive=False, db=db,
    )
    assert [(p.apps, p.minutes) for p in listed] == [(2, 180)]
    detail = players_router._build_player_detail(db, striker.id, "goals", 0.5, 10)
    assert (detail.season.apps, detail.season.goals, detail.season.team_matches) == (2, 2, 2)
    assert detail.model.model_matches == 4  # the form history reaches into last season

    listed_matches = matches_router.list_matches(
        league_id=None, status=None, date_from=None, date_to=None, db=db
    )
    assert {m.id for m in listed_matches} == this_season

    assign_matchdays_by_order(db, league.id, "espn:ts", since=datetime(2026, 7, 1, tzinfo=timezone.utc))
    db.commit()
    rounds = {m.external_id: m.matchday for m in db.query(Match).filter(Match.league_id == league.id)}
    assert (rounds["espn:ts-m4"], rounds["espn:ts-m5"]) == (1, 2)  # the count restarts


# ---------------------------------------------------------------------------------------------
# Error isolation (R-30 / V-45), post-grace detail guard (R-22), and availability (R-20)
# ---------------------------------------------------------------------------------------------
def test_espn_bad_event_rolls_back_isolated_and_expires_cache_in_range_and_daily_fallback(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services.api_clients.espn_client import EspnClient as _EspnClient

    good = _espn_event("9901", NOW - timedelta(days=2), ("97", "Osasuna", "OSA"), ("3751", "Elche", "ELC"), True, (2, 1))
    bad = _espn_event("9902", NOW - timedelta(days=2), ("93", "Athletic Club", "ATH"), ("86", "Real Madrid", "RMA"), True, (0, 0))
    calls: list[str] = []
    fail_bad = True

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        parts = request.url.path.split("/")
        slug, kind = parts[-2], parts[-1]
        if slug != "esp.1":
            return httpx.Response(200, json={"events": []} if kind == "scoreboard" else {"athletes": []})
        if kind == "scoreboard":
            dates = request.url.params.get("dates", "")
            if "-" in dates:
                return httpx.Response(400, json={"message": "range unsupported"})
            if not dates:
                return httpx.Response(200, json={"leagues": [{"calendar": [good["date"][:10] + "T07:00Z"]}], "events": []})
            if dates == (NOW - timedelta(days=2)).strftime("%Y%m%d"):
                return httpx.Response(200, json={"events": [good, bad]})
            return httpx.Response(200, json={"events": []})
        if kind == "summary":
            return httpx.Response(200, json=_espn_summary("97", "3751", "p9901-"))
        return httpx.Response(200, json={"athletes": []})

    orig_ingest = _EspnClient._ingest_event

    def flaky_ingest(self: _EspnClient, session: Session, league_id: int, event: dict[str, Any], rep: SyncReport) -> None:
        if fail_bad and event.get("id") == "9902":
            # Mutate session and report counters before failing to verify rollback + counter restore.
            rep.matches_created += 99
            raise RuntimeError("boom on event 9902")
        return orig_ingest(self, session, league_id, event, rep)

    monkeypatch.setattr(_EspnClient, "_ingest_event", flaky_ingest)
    _EspnClient._range_unsupported.clear()
    try:
        report1 = SyncReport(provider="espn")
        with _EspnClient(transport=httpx.MockTransport(handler), request_delay_seconds=0) as client:
            client.sync(db, report1)

        # Good event 9901 was committed, bad event 9902 rolled back without inflating counters.
        assert db.query(Match).filter(Match.external_id == "espn:9901").count() == 1
        assert db.query(Match).filter(Match.external_id == "espn:9902").count() == 0
        assert report1.matches_created == 1
        assert any("9902" in err for err in report1.errors)

        # Next cycle must re-fetch the expired daily-fallback batch and ingest 9902 cleanly.
        fail_bad = False
        calls.clear()
        report2 = SyncReport(provider="espn")
        with _EspnClient(transport=httpx.MockTransport(handler), request_delay_seconds=0) as client:
            client.sync(db, report2)
        assert db.query(Match).filter(Match.external_id == "espn:9902").count() == 1
        assert any("dates=" + (NOW - timedelta(days=2)).strftime("%Y%m%d") in c for c in calls)
    finally:
        _EspnClient._range_unsupported.clear()


def test_espn_failed_summary_and_roster_expire_cache(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services.api_clients.espn_client import EspnClient as _EspnClient

    ev = _espn_event("9910", NOW - timedelta(days=2), ("97", "Osasuna", "OSA"), ("3751", "Elche", "ELC"), True, (1, 0))
    calls: list[str] = []
    fail_summary = True
    fail_roster = True

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        parts = request.url.path.split("/")
        if parts[-1] == "roster":
            return httpx.Response(200, json={"athletes": [_roster_athlete("a1", "Player One")]})
        slug, kind = parts[-2], parts[-1]
        if slug != "esp.1":
            return httpx.Response(200, json={"events": []})
        if kind == "scoreboard":
            dates = request.url.params.get("dates", "")
            return httpx.Response(200, json={"events": [ev] if _in_range(ev, dates) else []})
        if kind == "summary":
            return httpx.Response(200, json=_espn_summary("97", "3751", "p9910-"))
        return httpx.Response(404, json={})

    orig_summary = _EspnClient._ingest_summary
    orig_roster = _EspnClient._apply_roster

    def flaky_summary(self: _EspnClient, session: Session, match: Match, payload: dict[str, Any]) -> int:
        if fail_summary:
            raise ValueError("corrupt summary")
        return orig_summary(self, session, match, payload)

    def flaky_roster(self: _EspnClient, session: Session, team: Team, athletes: list[dict[str, Any]], now: datetime) -> bool:
        if fail_roster and team.external_id == "espn:97":
            raise ValueError("corrupt roster")
        return orig_roster(self, session, team, athletes, now)

    monkeypatch.setattr(_EspnClient, "_ingest_summary", flaky_summary)
    monkeypatch.setattr(_EspnClient, "_apply_roster", flaky_roster)
    _EspnClient._range_unsupported.clear()
    try:
        r1 = SyncReport(provider="espn")
        with _EspnClient(transport=httpx.MockTransport(handler), request_delay_seconds=0) as client:
            client.sync(db, r1)
        assert r1.match_details_fetched == 0
        assert any("summary" in e for e in r1.errors)
        assert any("roster" in e for e in r1.errors)

        fail_summary = False
        fail_roster = False
        calls.clear()
        r2 = SyncReport(provider="espn")
        with _EspnClient(transport=httpx.MockTransport(handler), request_delay_seconds=0) as client:
            client.sync(db, r2)
        assert r2.match_details_fetched == 1
        assert any("/summary?event=9910" in c for c in calls)
        assert any("/teams/97/roster" in c for c in calls)
    finally:
        _EspnClient._range_unsupported.clear()


def test_espn_stops_refetching_old_statless_matches_after_grace_and_defaults_zero_yellows(
    db: Session,
) -> None:
    from backend.services.api_clients.espn_client import EspnClient as _EspnClient

    old_ko = NOW - timedelta(days=20)
    ev = _espn_event("9920", old_ko, ("97", "Osasuna", "OSA"), ("3751", "Elche", "ELC"), True, (0, 0))
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        parts = request.url.path.split("/")
        if parts[-1] == "roster":
            return httpx.Response(200, json={"athletes": []})
        slug, kind = parts[-2], parts[-1]
        if slug != "esp.1":
            return httpx.Response(200, json={"events": []})
        if kind == "scoreboard":
            dates = request.url.params.get("dates", "")
            return httpx.Response(200, json={"events": [ev] if _in_range(ev, dates) else []})
        if kind == "summary":
            # Team box score present without yellowCards, and empty rosters (no player stats).
            return httpx.Response(
                200,
                json={
                    "boxscore": {
                        "teams": [
                            {"team": {"id": "97"}, "homeAway": "home", "statistics": [{"name": "totalShots", "displayValue": "7"}]},
                            {"team": {"id": "3751"}, "homeAway": "away", "statistics": [{"name": "totalShots", "displayValue": "5"}]},
                        ]
                    },
                    "rosters": [],
                },
            )
        return httpx.Response(404, json={})

    _EspnClient._range_unsupported.clear()
    try:
        r1 = SyncReport(provider="espn")
        with _EspnClient(transport=httpx.MockTransport(handler), request_delay_seconds=0) as client:
            client.sync(db, r1)
        m = db.query(Match).filter(Match.external_id == "espn:9920").one()
        assert m.home_yellow_cards == 0
        assert m.away_yellow_cards == 0
        assert sum(1 for c in calls if "/summary" in c) == 1

        # Expire cache TTL manually to simulate >12h passing; R-22 guard must still skip re-fetching!
        for row in db.query(ApiCacheLog).all():
            row.expires_at = NOW - timedelta(hours=1)
        db.commit()

        calls.clear()
        r2 = SyncReport(provider="espn")
        with _EspnClient(transport=httpx.MockTransport(handler), request_delay_seconds=0) as client:
            client.sync(db, r2)
        assert sum(1 for c in calls if "/summary" in c) == 0
    finally:
        _EspnClient._range_unsupported.clear()


def test_espn_parse_availability_does_not_downgrade_out_from_short_comment() -> None:
    athlete = _roster_athlete(
        "99",
        "Injured Star",
        injuries=[
            {
                "status": "Out",
                "shortComment": "Not probable to return before the end of the season.",
                "details": {"type": "ACL", "detail": "Knee"},
            }
        ],
    )
    availability, note = parse_availability(athlete)
    assert availability == "injured"
    assert note is not None and "Out" in note
