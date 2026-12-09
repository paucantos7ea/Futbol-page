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
from backend.services.api_clients.espn_client import EspnClient, estimate_minutes_played
from backend.services.api_clients.football_stats_client import FootballStatsClient
from backend.services.api_clients.ingest_utils import SyncReport, team_name_similarity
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


def make_espn_transport(
    calls: list[str], status_code: int = 200, reject_ranges: bool = False
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if status_code != 200:
            return httpx.Response(status_code, json={"message": "forbidden"})
        parts = request.url.path.split("/")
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
    leak_free = bot_engine.compute_team_strengths(db, league.id, n0=5.0, before_dt=target.kickoff_utc)
    full_season = bot_engine.compute_team_strengths(db, league.id, n0=5.0)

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
    player = Player(external_id="espn:pp", team_id=match.home_team_id, name="Shooter", position="FWD", age=0)
    other = Player(external_id="espn:po", team_id=match.away_team_id, name="Other", position="FWD", age=0)
    db.add_all([player, other])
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
    assert bot_engine.settle_pending_paper_bets(db) == 2
    db.commit()
    assert bet.status == "WON" and bet.profit_units == pytest.approx(1.0)
    assert absent.status == "VOID"  # stats are in, but this player did not play


def test_closing_lines_are_the_last_price_before_kickoff(db: Session) -> None:
    league, matches = _league_with_history(db, rounds=1)
    match = matches[0]
    match.kickoff_utc = NOW - timedelta(hours=2)
    kickoff = match.kickoff_utc
    for captured, price in ((kickoff - timedelta(hours=10), 2.0), (kickoff - timedelta(hours=1), 1.9), (kickoff + timedelta(minutes=30), 1.5)):
        db.add(OddsSnapshot(match_id=match.id, bookmaker="Pinnacle", market="1X2", selection="HOME",
                            odd_decimal=price, captured_at=captured))
    bet = PaperBet(match_id=match.id, market="1X2", selection="HOME", bookmaker="Bet365",
                   odd_taken=2.1, prob_bot=0.5, stake_units=1.0)
    db.add(bet)
    db.commit()

    assert bot_engine.mark_closing_lines(db) == 1
    db.commit()
    closing = db.query(OddsSnapshot).filter(OddsSnapshot.is_closing_line.is_(True)).one()
    assert closing.odd_decimal == 1.9
    bot_engine.settle_pending_paper_bets(db)
    assert bet.closing_odd == 1.9  # Bet365 has no closing line: the sharp book's is used
    assert bot_engine.mark_closing_lines(db) == 0  # idempotent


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
