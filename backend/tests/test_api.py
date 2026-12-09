"""Comprehensive API, CacheGuard, Seeding, Modeling & Paper Betting integration tests."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

import backend.main as main_module
from backend.database import Base, get_db
from backend.models import ApiCacheLog
from backend.services.bot_engine import stop_scheduler
from backend.services.cache_guard import (
    TTL_ODDS,
    can_spend_quota,
    check_cache_valid,
    compute_params_hash,
    get_quota_usage,
    log_api_call,
)
from backend.services.seed_mock import seed_database


@pytest.fixture(scope="module")
def api_client(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[TestClient, sessionmaker], None, None]:
    """Create an isolated temporary SQLite WAL DB, seed it once, and yield FastAPI TestClient."""
    db_file: Path = tmp_path_factory.mktemp("db") / "test_football_quant.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(test_engine, "connect")
    def _set_pragmas(dbapi_conn: Any, _rec: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.close()

    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    with TestingSessionLocal() as db:
        seed_database(db, force_reset=False)

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    # Point main lifespan SessionLocal/init_db safely to the isolated test DB
    orig_session_local = main_module.SessionLocal
    orig_init_db = main_module.init_db
    main_module.SessionLocal = TestingSessionLocal
    main_module.init_db = lambda: Base.metadata.create_all(bind=test_engine)
    main_module.app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(main_module.app) as client:
            yield client, TestingSessionLocal
    finally:
        stop_scheduler()
        main_module.app.dependency_overrides.clear()
        main_module.SessionLocal = orig_session_local
        main_module.init_db = orig_init_db
        test_engine.dispose()


def test_health_and_leagues(api_client: tuple[TestClient, sessionmaker]) -> None:
    client, _ = api_client
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    res = client.get("/api/leagues")
    assert res.status_code == 200
    leagues = res.json()
    assert len(leagues) == 2
    names = {lg["name"] for lg in leagues}
    assert names == {"LaLiga", "Premier League"}


def test_value_bets_endpoint_and_filters(api_client: tuple[TestClient, sessionmaker]) -> None:
    client, _ = api_client
    res = client.get("/api/value-bets")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] > 0
    assert len(data["items"]) == data["total"]
    assert data["avg_ev"] > 0.0
    assert data["max_edge"] > 0.0

    # Verify both match markets and player props exist
    props_res = client.get("/api/value-bets", params={"only_player_props": True})
    assert props_res.status_code == 200
    props_data = props_res.json()
    assert props_data["total"] > 0
    assert all(item["is_player_prop"] for item in props_data["items"])

    # Verify sorting by confidence
    conf_res = client.get("/api/value-bets", params={"sort_by": "confidence"})
    assert conf_res.status_code == 200
    items = conf_res.json()["items"]
    assert items[0]["confidence_score"] >= items[-1]["confidence_score"]


def test_value_bets_are_calibrated(api_client: tuple[TestClient, sessionmaker]) -> None:
    """Regression guard: the radar must publish a short list of credible picks, not noise."""
    client, _ = api_client
    settings = client.get("/api/bot/settings").json()
    items = client.get("/api/value-bets").json()["items"]

    # 40 scheduled mock matches with deliberate soft-bookmaker mispricings: tens of picks, not thousands.
    assert 10 <= len(items) <= 120

    # One pick per selection (best available price only).
    keys = [
        (it["match_id"], it["player_id"], it["market"], it["line"], it["selection"]) for it in items
    ]
    assert len(keys) == len(set(keys))

    for it in items:
        assert settings["min_ev_threshold"] - 1e-12 <= it["ev"] <= settings["max_ev_cap"] + 1e-12
        # Market confirmation: every price beats the reference no-vig fair odd.
        assert it["fair_prob_market_novig"] is not None
        assert it["fair_prob_market_novig"] * it["bookie_odd"] > 1.0


def test_matches_list_and_detail(api_client: tuple[TestClient, sessionmaker]) -> None:
    client, _ = api_client
    res = client.get("/api/matches")
    assert res.status_code == 200
    all_matches = res.json()
    assert len(all_matches) == 340

    sched_res = client.get("/api/matches", params={"status": "SCHEDULED"})
    assert sched_res.status_code == 200
    scheduled = sched_res.json()
    assert len(scheduled) == 40
    assert scheduled[0]["lambda_home"] is not None
    assert scheduled[0]["prob_home"] is not None

    match_id = scheduled[0]["id"]
    detail_res = client.get(f"/api/matches/{match_id}")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["id"] == match_id
    assert detail["prediction"] is not None
    assert len(detail["prediction"]["score_matrix"]) == 6
    assert len(detail["prediction"]["score_matrix"][0]) == 6
    assert detail["market_novig_1x2"] is not None
    assert len(detail["odds_comparison"]) > 0
    assert "prob_1x" in detail["derived_markets"]
    assert len(detail["player_props"]) > 0


def test_teams_list_and_detail(api_client: tuple[TestClient, sessionmaker]) -> None:
    client, _ = api_client
    res = client.get("/api/teams")
    assert res.status_code == 200
    teams = res.json()
    assert len(teams) == 40

    laliga_teams = client.get("/api/teams", params={"league_id": teams[0]["league_id"]}).json()
    assert len(laliga_teams) == 20
    assert all(t["played"] == 15 for t in laliga_teams)
    assert laliga_teams[0]["points"] >= laliga_teams[-1]["points"]

    # Table positions follow points, goal difference and goals scored, per league.
    assert [t["rank"] for t in laliga_teams] == list(range(1, 21))

    detail_res = client.get(f"/api/teams/{teams[0]['id']}")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["id"] == teams[0]["id"]
    assert detail["rank"] == 1
    # Last results and next fixtures are separate lists.
    assert len(detail["recent_matches"]) == 10
    assert all(m["status"] == "FINISHED" for m in detail["recent_matches"])
    assert len(detail["upcoming_matches"]) == 2
    assert all(m["status"] == "SCHEDULED" for m in detail["upcoming_matches"])


def test_players_list_compare_and_detail(api_client: tuple[TestClient, sessionmaker]) -> None:
    client, _ = api_client
    res = client.get("/api/players")
    assert res.status_code == 200
    players = res.json()
    # Real 2026/27 squads of the 40 clubs (ESPN snapshot bundled with the demo).
    assert len(players) == 1264
    assert all(p["team_name"] and p["team_short_name"] for p in players)

    fwds = client.get("/api/players", params={"position": "FWD"}).json()
    assert len(fwds) == 330
    # Regular forwards with at least 12 league appearances in the demo season.
    regulars = [f for f in fwds if f["apps"] >= 12]
    assert len(regulars) >= 20

    p1_id = regulars[0]["id"]
    p2_id = regulars[1]["id"]

    # Static /compare route must resolve cleanly before /{player_id}
    comp_res = client.get(
        "/api/players/compare",
        params={"p1": p1_id, "p2": p2_id, "metric": "shots", "line": 1.5, "window": 10},
    )
    assert comp_res.status_code == 200
    comp = comp_res.json()
    assert comp["player1"]["id"] == p1_id
    assert comp["player2"]["id"] == p2_id

    detail_res = client.get(
        f"/api/players/{p1_id}",
        params={"metric": "shots", "line": 1.5, "window": 12},
    )
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["id"] == p1_id
    assert len(detail["match_logs"]) == 12
    assert detail["model"]["distribution_used"] in {"negative_binomial", "poisson"}
    assert 0.0 <= detail["model"]["prob_over"] <= 1.0
    assert detail["model"]["hit_rates"]["l10_all"]["total"] == 10

    assert detail["model"]["model_matches"] == min(20, detail["season"]["apps"])
    assert detail["model"]["expected_minutes"] is not None
    assert detail["season"]["apps"] == regulars[0]["apps"]
    assert detail["season"]["minutes"] == regulars[0]["minutes"]
    assert detail["next_match"] is not None
    assert all(log["minutes_played"] > 0 for log in detail["match_logs"])

    # Verify at least one attacker triggers Negative Binomial overdispersion
    dists = {
        client.get(f"/api/players/{f['id']}", params={"metric": "shots", "line": 1.5}).json()["model"]["distribution_used"]
        for f in regulars[:10]
    }
    assert "negative_binomial" in dists


def test_paper_bets_metrics_and_crud(api_client: tuple[TestClient, sessionmaker]) -> None:
    client, _ = api_client

    metrics_res = client.get("/api/paper-bets/metrics")
    assert metrics_res.status_code == 200
    metrics = metrics_res.json()
    assert metrics["settled_bets"] >= 55
    assert metrics["initial_bankroll"] == 100.0
    assert metrics["avg_clv_pct"] is not None
    assert metrics["brier_score_1x2"] is not None
    assert metrics["brier_score_binary"] is not None
    assert metrics["log_loss"] is not None
    assert len(metrics["equity_curve"]) == metrics["settled_bets"]
    assert len(metrics["market_breakdown"]) == 4

    list_res = client.get("/api/paper-bets")
    assert list_res.status_code == 200
    assert len(list_res.json()) >= 55

    sched_match = client.get("/api/matches", params={"status": "SCHEDULED"}).json()[0]
    create_payload = {
        "match_id": sched_match["id"],
        "market": "1X2",
        "selection": "HOME",
        "bookmaker": "Bet365",
        "odd_taken": 2.35,
        "prob_bot": 0.52,
    }
    post_res = client.post("/api/paper-bets", json=create_payload)
    assert post_res.status_code == 201
    created = post_res.json()
    assert created["status"] == "PENDING"
    assert created["stake_units"] > 0.0

    del_res = client.delete(f"/api/paper-bets/{created['id']}")
    assert del_res.status_code == 200
    assert del_res.json() == {"deleted": True, "id": created["id"]}

    missing_del = client.delete(f"/api/paper-bets/{created['id']}")
    assert missing_del.status_code == 404


def test_bot_control_settings_and_run_now(api_client: tuple[TestClient, sessionmaker]) -> None:
    client, _ = api_client

    status_res = client.get("/api/bot/status")
    assert status_res.status_code == 200
    status = status_res.json()
    assert status["data_mode"] == "mock"
    assert status["leagues_count"] == 2
    assert status["teams_count"] == 40
    assert status["players_count"] == 1264
    assert status["mock_dataset"] is not None
    assert status["mock_dataset"]["season"] == "2026/2027"
    assert status["matches_finished"] == 300
    assert status["matches_scheduled"] == 40
    assert status["active_value_bets"] > 0

    quotas = {q["provider"]: q for q in status["quotas"]}
    assert quotas["api_football"]["limit"] == 95
    assert quotas["goal_api"]["limit"] == 950
    assert quotas["the_odds_api"]["limit"] == 480

    settings_res = client.get("/api/bot/settings")
    assert settings_res.status_code == 200
    orig_settings = settings_res.json()
    assert orig_settings["dixon_coles_rho"] == pytest.approx(-0.10)
    assert orig_settings["model_weight"] == pytest.approx(0.35)
    assert orig_settings["max_ev_cap"] == pytest.approx(0.25)
    assert orig_settings["require_market_edge"] is True

    # Raising min_ev_threshold should coherently reduce active_value_bets
    initial_vb_count = client.get("/api/value-bets").json()["total"]
    put_res = client.put(
        "/api/bot/settings",
        json={"dixon_coles_rho": -0.05, "min_ev_threshold": 0.08},
    )
    assert put_res.status_code == 200
    updated_settings = put_res.json()
    assert updated_settings["dixon_coles_rho"] == pytest.approx(-0.05)
    assert updated_settings["min_ev_threshold"] == pytest.approx(0.08)

    filtered_vb_count = client.get("/api/value-bets").json()["total"]
    assert filtered_vb_count <= initial_vb_count

    # Check predictions updated with new rho
    sched_match_id = client.get("/api/matches", params={"status": "SCHEDULED"}).json()[0]["id"]
    detail = client.get(f"/api/matches/{sched_match_id}").json()
    assert abs(detail["prediction"]["rho_used"]) <= 0.5

    # Restore original settings
    restore_res = client.put(
        "/api/bot/settings",
        json={"dixon_coles_rho": -0.10, "min_ev_threshold": 0.03},
    )
    assert restore_res.status_code == 200

    # Pure-market mode (model_weight=0) still works and invalid weights are rejected
    pure_market = client.put("/api/bot/settings", json={"model_weight": 0.0})
    assert pure_market.status_code == 200
    assert pure_market.json()["model_weight"] == pytest.approx(0.0)
    assert client.put("/api/bot/settings", json={"model_weight": 1.5}).status_code == 422
    assert client.put("/api/bot/settings", json={"model_weight": 0.35}).status_code == 200

    run_res = client.post("/api/bot/run-now")
    assert run_res.status_code == 200
    assert run_res.json()["active_value_bets"] > 0


def test_cache_guard_ttl_and_quota_caps(api_client: tuple[TestClient, sessionmaker]) -> None:
    _, SessionMaker = api_client
    with SessionMaker() as db:
        p_hash = compute_params_hash({"league": 140, "season": 2025})
        assert check_cache_valid(db, "api_football", "/fixtures", p_hash) is False

        log_api_call(
            db=db,
            provider="api_football",
            endpoint="/fixtures",
            params_hash=p_hash,
            credits_used=94,
            response_status=200,
            ttl_seconds=TTL_ODDS,
        )
        assert check_cache_valid(db, "api_football", "/fixtures", p_hash) is True
        assert can_spend_quota(db, "api_football", credits=1) is True
        # 94 + 2 > 95 cap -> blocked
        assert can_spend_quota(db, "api_football", credits=2) is False

        usage = {u["provider"]: u for u in get_quota_usage(db)}
        assert usage["api_football"]["used"] == 94
        assert usage["api_football"]["remaining"] == 1
        assert usage["api_football"]["blocked"] is False

        # Clean up test cache log rows so other tests remain clean
        db.query(ApiCacheLog).delete(synchronize_session=False)
        db.commit()
