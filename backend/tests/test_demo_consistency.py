"""Demo dataset invariants and radar / match page / players lab consistency.

The demo uses the real 2026/27 squads, so every number shown for a player must come from
matches he actually played in the simulation (a player without minutes, like the injured
Rodrygo, has no stats), and the three screens that price player props must agree.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

import backend.main as main_module
import backend.services.seed_mock as seed_mock
from backend.database import Base, get_db, migrate_db
from backend.models import (
    BotSetting,
    League,
    Match,
    ModelPrediction,
    PaperBet,
    Player,
    PlayerMatchStat,
    Team,
    ValueBet,
)
from backend.services.api_clients.ingest_utils import (
    PLAYER_STATS_GRACE,
    needs_player_stats,
    sides_with_player_stats,
)
from backend.services.bot_engine import (
    PROP_STATS_GRACE,
    expected_minutes_from_records,
    player_stat_record,
    player_stat_value,
    recalculate_models_and_value_bets,
    stop_scheduler,
)
from backend.services.seed_mock import (
    HOME_GOAL_SHARE,
    MOCK_BACKUP_KEY,
    MOCK_DATASET_KEY,
    ensure_mock_dataset,
    load_reference,
    mock_dataset_info,
    seed_database,
)

TOL = 1e-12
# Player props are projected on request, and team strengths weight past games with a time decay
# referenced to "now". A projection made seconds after the radar's snapshot therefore differs by
# ~1e-10; anything a person could see on screen (0.1 %) would be 1e-3.
DRIFT_TOL = 1e-6


def _sqlite_engine(path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_conn: Any, _rec: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    return engine


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[TestClient, sessionmaker], None, None]:
    engine = _sqlite_engine(tmp_path_factory.mktemp("demo") / "demo.db")
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    with session_factory() as db:
        seed_database(db)

    def override_get_db() -> Generator[Any, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    orig_session_local = main_module.SessionLocal
    orig_init_db = main_module.init_db
    main_module.SessionLocal = session_factory
    main_module.init_db = lambda: Base.metadata.create_all(bind=engine)
    main_module.app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(main_module.app) as client:
            yield client, session_factory
    finally:
        stop_scheduler()
        main_module.app.dependency_overrides.clear()
        main_module.SessionLocal = orig_session_local
        main_module.init_db = orig_init_db
        engine.dispose()


# ---------------------------------------------------------------------------
# Players: no invented stats
# ---------------------------------------------------------------------------


def test_injured_player_without_minutes_has_no_stats(demo: tuple[TestClient, sessionmaker]) -> None:
    client, session_factory = demo
    found = client.get("/api/players", params={"search": "Rodrygo"}).json()
    assert len(found) == 1
    rodrygo = found[0]
    assert rodrygo["team_name"] == "Real Madrid"
    assert rodrygo["availability"] == "injured"
    assert rodrygo["status_note"]
    assert rodrygo["apps"] == 0 and rodrygo["minutes"] == 0

    detail = client.get(
        f"/api/players/{rodrygo['id']}", params={"metric": "goals", "line": 0.5}
    ).json()
    assert detail["season"]["apps"] == 0
    assert detail["season"]["goals"] == 0
    assert detail["match_logs"] == []
    assert detail["model"]["sample_size"] == 0
    assert detail["model"]["prob_over"] == 0.0
    assert detail["model"]["fair_odd_over"] is None
    assert detail["model"]["expected_minutes"] is None

    with session_factory() as db:
        rows = db.query(PlayerMatchStat).filter(PlayerMatchStat.player_id == rodrygo["id"]).count()
        picks = db.query(ValueBet).filter(ValueBet.player_id == rodrygo["id"]).count()
    assert rows == 0
    assert picks == 0


def test_player_lines_add_up_to_the_team_box_score(demo: tuple[TestClient, sessionmaker]) -> None:
    _, session_factory = demo
    with session_factory() as db:
        matches = db.query(Match).filter(Match.status == "FINISHED").all()
        stats = db.query(PlayerMatchStat).all()
        players = {p.id: p for p in db.query(Player).all()}
    by_side: dict[tuple[int, bool], list[PlayerMatchStat]] = defaultdict(list)
    for st in stats:
        by_side[(st.match_id, st.is_home)].append(st)

    assert len(matches) == 300
    for m in matches:
        for is_home in (True, False):
            rows = by_side[(m.id, is_home)]
            team_id = m.home_team_id if is_home else m.away_team_id
            assert all(players[r.player_id].team_id == team_id for r in rows)
            assert all(r.team_id == team_id for r in rows)
            assert all(1 <= r.minutes_played <= 90 for r in rows)
            # 11 starters plus at most 5 substitutes; a starter sent off is not replaced.
            assert 11 <= len(rows) <= 16
            assert sum(1 for r in rows if players[r.player_id].position == "GK") >= 1
            goals = m.home_goals if is_home else m.away_goals
            shots = m.home_shots if is_home else m.away_shots
            sot = m.home_shots_on_target if is_home else m.away_shots_on_target
            yellow = m.home_yellow_cards if is_home else m.away_yellow_cards
            assert sum(r.goals for r in rows) == goals
            assert sum(r.shots for r in rows) == shots
            assert sum(r.shots_on_target for r in rows) == sot
            assert sum(r.yellow_cards for r in rows) == yellow
            assert all(r.shots_on_target <= r.shots and r.goals <= r.shots_on_target for r in rows)


def test_demo_calendar_is_consistent(demo: tuple[TestClient, sessionmaker]) -> None:
    _, session_factory = demo
    with session_factory() as db:
        matches = db.query(Match).all()
        teams = db.query(Team).all()
    now = datetime.now(timezone.utc)

    def utc(dt: datetime) -> datetime:
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)

    finished = [m for m in matches if m.status == "FINISHED"]
    scheduled = [m for m in matches if m.status == "SCHEDULED"]
    assert len(finished) == 300 and len(scheduled) == 40
    assert max(utc(m.kickoff_utc) for m in finished) < now < min(utc(m.kickoff_utc) for m in scheduled)

    played: Counter[int] = Counter()
    home_games: Counter[int] = Counter()
    per_round: Counter[tuple[int, int, int]] = Counter()
    for m in matches:
        per_round[(m.league_id, m.matchday, m.home_team_id)] += 1
        per_round[(m.league_id, m.matchday, m.away_team_id)] += 1
        if m.status == "FINISHED":
            played[m.home_team_id] += 1
            played[m.away_team_id] += 1
            home_games[m.home_team_id] += 1
    assert all(played[t.id] == 15 for t in teams)
    assert all(home_games[t.id] in (7, 8) for t in teams)
    # Nobody plays twice in the same matchday.
    assert max(per_round.values()) == 1


def test_every_side_keeps_a_goalkeeper(demo: tuple[TestClient, sessionmaker]) -> None:
    """A keeper sent off is replaced by a bench keeper who has played this season."""
    _, session_factory = demo
    with session_factory() as db:
        rows = (
            db.query(PlayerMatchStat, Player)
            .join(Player, PlayerMatchStat.player_id == Player.id)
            .filter(Player.position == "GK")
            .all()
        )
        keeper_minutes: dict[tuple[int, int], int] = defaultdict(int)
        for stat, _player in rows:
            keeper_minutes[(stat.match_id, stat.team_id)] += stat.minutes_played
        assert len(keeper_minutes) == 600
        assert min(keeper_minutes.values()) >= 85
        sent_off = [(stat, player) for stat, player in rows if stat.red_cards > 0]
        for stat, _player in sent_off:
            assert keeper_minutes[(stat.match_id, stat.team_id)] >= 85


def test_demo_paper_bets_are_decided_before_the_close(demo: tuple[TestClient, sessionmaker]) -> None:
    """Demo bets take the price of their own time, so the closing line can go either way."""
    client, _ = demo
    bets = client.get("/api/paper-bets").json()
    settled = [b for b in bets if b["status"] in ("WON", "LOST", "VOID")]
    assert len(settled) >= 50
    clv = [b["clv"] for b in settled if b["clv"] is not None]
    assert len(clv) == len(settled)
    assert min(clv) < 0.0 < max(clv)
    assert all(b["placed_at"] < b["settled_at"] for b in settled)


def test_demo_goal_rates_follow_the_real_league(demo: tuple[TestClient, sessionmaker]) -> None:
    """Stratified draws: home/away scoring tracks the real 2026/27 rate, home sides win more."""
    _, session_factory = demo
    ref = {lg.name: lg for lg in load_reference().leagues}
    with session_factory() as db:
        for league in db.query(League).all():
            rows = (
                db.query(Match)
                .filter(Match.league_id == league.id, Match.status == "FINISHED")
                .all()
            )
            ref_league = ref[league.name]
            per_team_game = sum(t.gf for t in ref_league.teams) / sum(t.gp for t in ref_league.teams)
            expected_home = 2.0 * per_team_game * HOME_GOAL_SHARE
            expected_away = 2.0 * per_team_game * (1.0 - HOME_GOAL_SHARE)
            home_avg = sum(m.home_goals for m in rows) / len(rows)
            away_avg = sum(m.away_goals for m in rows) / len(rows)
            assert abs(home_avg - expected_home) < 0.15, league.name
            assert abs(away_avg - expected_away) < 0.15, league.name
            home_wins = sum(1 for m in rows if m.home_goals > m.away_goals)
            away_wins = sum(1 for m in rows if m.home_goals < m.away_goals)
            assert home_wins > away_wins, league.name


def test_elo_comes_from_results(demo: tuple[TestClient, sessionmaker]) -> None:
    client, _ = demo
    for league in client.get("/api/leagues").json():
        table = client.get("/api/teams", params={"league_id": league["id"]}).json()
        ratings = [t["elo_rating"] for t in table]
        # Zero-sum replay from 1500: the league average stays 1500 and clubs spread out.
        assert abs(sum(ratings) / len(ratings) - 1500.0) < 1e-9
        assert max(ratings) - min(ratings) > 50.0
        # The leader is rated above the bottom club.
        assert table[0]["elo_rating"] > table[-1]["elo_rating"]


# ---------------------------------------------------------------------------
# Same numbers on every screen
# ---------------------------------------------------------------------------


def test_match_page_prices_match_markets_like_the_radar(demo: tuple[TestClient, sessionmaker]) -> None:
    client, _ = demo
    picks = client.get("/api/value-bets", params={"market_category": "TEAM_MARKETS"}).json()["items"]
    assert picks
    details: dict[int, dict[str, Any]] = {}
    for vb in picks:
        detail = details.setdefault(vb["match_id"], client.get(f"/api/matches/{vb['match_id']}").json())
        card = next(
            c
            for c in detail["market_cards"]
            if c["market"] == vb["market"] and c["selection"] == vb["selection"]
        )
        assert abs(card["prob_bot"] - vb["prob_bot"]) < TOL
        assert card["best_odd"] == vb["bookie_odd"]
        assert card["best_bookmaker"] == vb["bookmaker"]
        assert abs(card["ev"] - vb["ev"]) < 1e-9
        assert card["fair_prob_market"] is not None
        assert abs(card["fair_prob_market"] - vb["fair_prob_market_novig"]) < TOL


def test_match_page_props_match_the_radar(demo: tuple[TestClient, sessionmaker]) -> None:
    client, _ = demo
    picks = client.get("/api/value-bets", params={"market_category": "PLAYER_PROPS"}).json()["items"]
    overs = [vb for vb in picks if vb["selection"] == "OVER"]
    assert overs
    for vb in overs:
        detail = client.get(f"/api/matches/{vb['match_id']}").json()
        prop = next(
            p
            for p in detail["player_props"]
            if p["player_id"] == vb["player_id"]
            and p["market"] == vb["market"]
            and p["line"] == vb["line"]
        )
        assert prop["best_odd"] == vb["bookie_odd"]
        assert prop["best_bookmaker"] == vb["bookmaker"]
        assert abs(prop["prob_bot_over"] - vb["prob_bot"]) < TOL
        assert abs(prop["ev"] - vb["ev"]) < TOL


def test_players_lab_projection_equals_match_page(demo: tuple[TestClient, sessionmaker]) -> None:
    """The lab's model for a player's next match is the match page's projection."""
    client, _ = demo
    picks = client.get("/api/value-bets", params={"market_category": "PLAYER_PROPS"}).json()["items"]
    metric_of = {"PLAYER_SHOTS": "shots", "PLAYER_SOT": "shots_on_target", "PLAYER_CARDS": "yellow_cards"}
    checked = 0
    for vb in picks[:6]:
        lab = client.get(
            f"/api/players/{vb['player_id']}",
            params={"metric": metric_of[vb["market"]], "line": vb["line"]},
        ).json()
        if lab["next_match"] is None or lab["next_match"]["match_id"] != vb["match_id"]:
            continue
        detail = client.get(f"/api/matches/{vb['match_id']}").json()
        prop = next(
            p
            for p in detail["player_props"]
            if p["player_id"] == vb["player_id"] and p["market"] == vb["market"] and p["line"] == vb["line"]
        )
        assert abs(lab["model"]["prob_over"] - prop["prob_over"]) < TOL
        assert abs(lab["model"]["mean_adj"] - prop["mean_adj"]) < TOL
        assert lab["model"]["model_matches"] == prop["model_matches"]
        checked += 1
    assert checked > 0


def test_card_values_count_red_cards_everywhere() -> None:
    stat = PlayerMatchStat(
        match_id=1,
        player_id=1,
        team_id=1,
        is_home=True,
        minutes_played=70,
        goals=0,
        assists=0,
        shots=2,
        shots_on_target=1,
        fouls_committed=3,
        yellow_cards=0,
        red_cards=1,
        passes_completed=20,
        tackles=2,
    )
    assert player_stat_value(stat, "yellow_cards") == 1.0
    assert player_stat_value(stat, "shots") == 2.0
    kickoff = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    record = player_stat_record(stat, kickoff)
    assert record["yellow_cards"] == 1.0
    assert record["minutes_played"] == 70
    assert record["kickoff_utc"] == kickoff


def test_expected_minutes_use_only_appearances() -> None:
    records = [
        {"minutes_played": 90},
        {"minutes_played": 0},
        {"minutes_played": 84},
        {"minutes_played": 21},
    ]
    assert abs(expected_minutes_from_records(records) - (90 + 84 + 21) / 3) < TOL
    assert abs(expected_minutes_from_records(records, window=2) - (90 + 84) / 2) < TOL
    assert expected_minutes_from_records([{"minutes_played": 0}]) is None
    assert expected_minutes_from_records([]) is None


# ---------------------------------------------------------------------------
# API rules
# ---------------------------------------------------------------------------


def test_timestamps_are_utc(demo: tuple[TestClient, sessionmaker]) -> None:
    client, _ = demo
    for m in client.get("/api/matches").json()[:20]:
        assert m["kickoff_utc"].endswith(("Z", "+00:00")), m["kickoff_utc"]
    radar = client.get("/api/value-bets").json()
    assert radar["last_run_at"] is not None
    for vb in radar["items"][:10]:
        assert vb["kickoff_utc"].endswith(("Z", "+00:00"))
        assert vb["created_at"].endswith(("Z", "+00:00"))


def test_value_bet_market_filters_use_backend_codes(demo: tuple[TestClient, sessionmaker]) -> None:
    client, _ = demo
    every = client.get("/api/value-bets").json()["items"]
    markets = Counter(vb["market"] for vb in every)
    for code in ("1X2", "OU_1.5", "OU_2.5", "OU_3.5", "BTTS", "PLAYER_SHOTS", "PLAYER_SOT", "PLAYER_CARDS"):
        items = client.get("/api/value-bets", params={"market": code}).json()["items"]
        assert len(items) == markets.get(code, 0)
        assert all(vb["market"] == code for vb in items)
    team = client.get("/api/value-bets", params={"market_category": "TEAM_MARKETS"}).json()["items"]
    props = client.get("/api/value-bets", params={"market_category": "PLAYER_PROPS"}).json()["items"]
    assert len(team) + len(props) == len(every)
    assert all(vb["player_id"] is None for vb in team)
    assert all(vb["player_id"] is not None for vb in props)
    bookmakers = client.get("/api/value-bets").json()["bookmakers"]
    assert set(bookmakers) == {vb["bookmaker"] for vb in every}


def test_paper_bets_only_before_kickoff(demo: tuple[TestClient, sessionmaker]) -> None:
    client, session_factory = demo
    finished = client.get("/api/matches", params={"status": "FINISHED"}).json()[0]
    res = client.post(
        "/api/paper-bets",
        json={
            "match_id": finished["id"],
            "market": "1X2",
            "selection": "HOME",
            "bookmaker": "Pinnacle",
            "odd_taken": 2.0,
            "prob_bot": 0.5,
        },
    )
    assert res.status_code == 409

    scheduled = client.get("/api/matches", params={"status": "SCHEDULED"}).json()[0]
    with session_factory() as db:
        outsider = (
            db.query(Player)
            .filter(Player.team_id.notin_([scheduled["home_team"]["id"], scheduled["away_team"]["id"]]))
            .first()
        )
        assert outsider is not None
        outsider_id = outsider.id
    res = client.post(
        "/api/paper-bets",
        json={
            "match_id": scheduled["id"],
            "player_id": outsider_id,
            "market": "PLAYER_SHOTS",
            "selection": "OVER",
            "line": 1.5,
            "bookmaker": "BetMGM",
            "odd_taken": 2.0,
            "prob_bot": 0.5,
        },
    )
    assert res.status_code == 400


def test_paper_bets_reject_incoherent_selections(demo: tuple[TestClient, sessionmaker]) -> None:
    """A bet the settlement cannot grade is refused with a reason instead of staying PENDING."""
    client, session_factory = demo
    scheduled = client.get("/api/matches", params={"status": "SCHEDULED"}).json()[0]
    with session_factory() as db:
        home_player = (
            db.query(Player).filter(Player.team_id == scheduled["home_team"]["id"]).first()
        )
        assert home_player is not None
        home_player_id = home_player.id
    base = {
        "match_id": scheduled["id"],
        "bookmaker": "Pinnacle",
        "odd_taken": 2.0,
        "prob_bot": 0.5,
    }
    refused = {
        "1X2 con OVER": {"market": "1X2", "selection": "OVER"},
        "1X2 con línea": {"market": "1X2", "selection": "HOME", "line": 2.5},
        "BTTS con HOME": {"market": "BTTS", "selection": "HOME"},
        "OU con HOME": {"market": "OU_2.5", "selection": "HOME"},
        "OU con otra línea": {"market": "OU_2.5", "selection": "OVER", "line": 3.5},
        "OU sin número": {"market": "OU_x", "selection": "OVER"},
        "mercado desconocido": {"market": "DOUBLE_CHANCE", "selection": "1X"},
        "prop sin jugador": {"market": "PLAYER_SHOTS", "selection": "OVER", "line": 1.5},
        "prop sin línea": {"market": "PLAYER_SHOTS", "selection": "OVER", "player_id": home_player_id},
        "prop con YES": {
            "market": "PLAYER_SHOTS", "selection": "YES", "line": 1.5, "player_id": home_player_id,
        },
        "prop con línea negativa": {
            "market": "PLAYER_SHOTS", "selection": "OVER", "line": -1.0, "player_id": home_player_id,
        },
        "jugador en mercado de equipo": {
            "market": "1X2", "selection": "HOME", "player_id": home_player_id,
        },
    }
    for label, fields in refused.items():
        res = client.post("/api/paper-bets", json={**base, **fields})
        assert res.status_code == 400, (label, res.status_code, res.text)
        assert res.json()["detail"], label
    wrong_line = client.post(
        "/api/paper-bets", json={**base, "market": "OU_2.5", "selection": "OVER", "line": 3.5}
    )
    assert "línea" in wrong_line.json()["detail"]

    accepted = [
        {"market": "1X2", "selection": "DRAW"},
        {"market": "BTTS", "selection": "NO"},
        {"market": "OU_2.5", "selection": "UNDER"},
        {"market": "OU_2.5", "selection": "OVER", "line": 2.5},
        {"market": "PLAYER_SHOTS", "selection": "UNDER", "line": 1.5, "player_id": home_player_id},
    ]
    created: list[int] = []
    try:
        for fields in accepted:
            res = client.post("/api/paper-bets", json={**base, **fields})
            assert res.status_code == 201, (fields, res.text)
            created.append(res.json()["id"])
    finally:
        with session_factory() as db:
            db.query(PaperBet).filter(PaperBet.id.in_(created)).delete(synchronize_session=False)
            db.commit()


def test_radar_hides_matches_that_already_started(demo: tuple[TestClient, sessionmaker]) -> None:
    client, session_factory = demo
    radar = client.get("/api/value-bets").json()["items"]
    target = radar[0]["match_id"]
    with session_factory() as db:
        match = db.get(Match, target)
        assert match is not None
        original = match.kickoff_utc
        match.kickoff_utc = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    try:
        after = client.get("/api/value-bets").json()["items"]
        assert all(vb["match_id"] != target for vb in after)
        assert len(after) == len(radar) - sum(1 for vb in radar if vb["match_id"] == target)
    finally:
        with session_factory() as db:
            match = db.get(Match, target)
            assert match is not None
            match.kickoff_utc = original
            db.commit()


def test_unavailable_players_are_not_priced_anywhere(demo: tuple[TestClient, sessionmaker]) -> None:
    """An injured player with bookmaker lines disappears from the radar and the match page."""
    client, session_factory = demo
    picks = client.get("/api/value-bets", params={"market_category": "PLAYER_PROPS"}).json()["items"]
    target = picks[0]
    with session_factory() as db:
        player = db.get(Player, target["player_id"])
        assert player is not None
        player.availability = "injured"
        db.commit()
        recalculate_models_and_value_bets(db)
    try:
        after = client.get("/api/value-bets", params={"market_category": "PLAYER_PROPS"}).json()["items"]
        assert all(vb["player_id"] != target["player_id"] for vb in after)
        detail = client.get(f"/api/matches/{target['match_id']}").json()
        assert all(p["player_id"] != target["player_id"] for p in detail["player_props"])
    finally:
        with session_factory() as db:
            player = db.get(Player, target["player_id"])
            assert player is not None
            player.availability = "available"
            db.commit()
            recalculate_models_and_value_bets(db)
    restored = client.get("/api/value-bets", params={"market_category": "PLAYER_PROPS"}).json()["items"]
    assert [vb["player_id"] for vb in restored] == [vb["player_id"] for vb in picks]


def test_paper_bet_links_only_a_matching_value_bet(demo: tuple[TestClient, sessionmaker]) -> None:
    """Value bet ids are rebuilt every cycle: a stale id must not link an unrelated pick."""
    client, session_factory = demo
    picks = client.get("/api/value-bets").json()["items"]
    vb, other = picks[0], next(p for p in picks if p["match_id"] != picks[0]["match_id"])
    body = {
        "match_id": vb["match_id"],
        "player_id": vb["player_id"],
        "market": vb["market"],
        "selection": vb["selection"],
        "line": vb["line"],
        "bookmaker": vb["bookmaker"],
        "odd_taken": vb["bookie_odd"],
        "prob_bot": vb["prob_bot"],
    }
    created: list[int] = []
    try:
        linked = client.post("/api/paper-bets", json={**body, "value_bet_id": vb["id"]})
        assert linked.status_code == 201, linked.text
        created.append(linked.json()["id"])
        assert linked.json()["value_bet_id"] == vb["id"]

        # The id of another pick (what a page loaded before the last cycle may send) and an id
        # that no longer exists are both stored as no link, never as a 500 or a wrong link.
        for stale_id in (other["id"], 10_000_000):
            res = client.post("/api/paper-bets", json={**body, "value_bet_id": stale_id})
            assert res.status_code == 201, res.text
            created.append(res.json()["id"])
            assert res.json()["value_bet_id"] is None
    finally:
        with session_factory() as db:
            db.query(PaperBet).filter(PaperBet.id.in_(created)).delete(synchronize_session=False)
            db.commit()


def test_half_box_scores_are_fetched_again_within_the_grace_window(
    demo: tuple[TestClient, sessionmaker],
) -> None:
    """A box score with only one club's players is re-requested so the other side's props settle."""
    _, session_factory = demo
    assert PROP_STATS_GRACE == PLAYER_STATS_GRACE
    with session_factory() as db:
        match = db.query(Match).filter(Match.status == "FINISHED").order_by(Match.id.asc()).first()
        assert match is not None
        sides = sides_with_player_stats(db, [match.id])
        assert sides == {match.id: 2}
        kickoff = match.kickoff_utc.replace(tzinfo=timezone.utc) if match.kickoff_utc.tzinfo is None else match.kickoff_utc

        assert needs_player_stats(match, 0, kickoff + timedelta(days=60)) is True
        assert needs_player_stats(match, 2, kickoff + timedelta(hours=3)) is False
        assert needs_player_stats(match, 1, kickoff + timedelta(hours=3)) is True
        assert needs_player_stats(match, 1, kickoff + PLAYER_STATS_GRACE + timedelta(hours=1)) is False
        # Naive kick-offs (SQLite) are UTC.
        naive = Match(kickoff_utc=kickoff.replace(tzinfo=None))
        assert needs_player_stats(naive, 1, kickoff + timedelta(hours=3)) is True
        assert sides_with_player_stats(db, []) == {}


# ---------------------------------------------------------------------------
# Demo lifecycle and database upgrades
# ---------------------------------------------------------------------------


def test_ensure_mock_dataset_decisions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _sqlite_engine(tmp_path / "lifecycle.db")
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with session_factory() as db:
        assert ensure_mock_dataset(db) == "empty"
        assert ensure_mock_dataset(db) is None

        # The user's own parameters survive a rebuild of the demo.
        kelly = db.query(BotSetting).filter(BotSetting.key == "kelly_fraction").one()
        kelly.value = "0.1"
        version = db.query(BotSetting).filter(BotSetting.key == MOCK_DATASET_KEY).one()
        version.value = "old-demo"
        db.commit()
        assert ensure_mock_dataset(db) == "outdated"
        assert db.query(BotSetting.value).filter(BotSetting.key == "kelly_fraction").scalar() == "0.1"
        assert db.query(Match).count() == 340

        # Once the first "upcoming" match kicks off, the demo calendar is rebuilt.
        calls: list[dict[str, Any]] = []
        monkeypatch.setattr(seed_mock, "seed_database", lambda _db, **kw: calls.append(kw))
        first_kickoff = db.query(func.min(Match.kickoff_utc)).filter(Match.status == "SCHEDULED").scalar()
        if first_kickoff.tzinfo is None:
            first_kickoff = first_kickoff.replace(tzinfo=timezone.utc)
        assert ensure_mock_dataset(db, now=first_kickoff - timedelta(minutes=1)) is None
        assert ensure_mock_dataset(db, now=first_kickoff + timedelta(minutes=1)) == "stale"
        # Naive datetimes are read as UTC.
        assert ensure_mock_dataset(db, now=(first_kickoff + timedelta(minutes=1)).replace(tzinfo=None)) == "stale"
        assert all(kw.get("force_reset") and kw.get("keep_settings") for kw in calls)
    engine.dispose()


def test_demo_rebuild_follows_the_users_parameters(tmp_path: Path) -> None:
    """Demo bets are staked with the user's bankroll after a rebuild, not with the defaults."""
    engine = _sqlite_engine(tmp_path / "params.db")
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with session_factory() as db:
        assert ensure_mock_dataset(db) == "empty"
        default_max = max(b.stake_units for b in db.query(PaperBet).all())
        assert default_max <= 5.0  # 5 % of the default 100-unit bankroll
        bankroll = db.query(BotSetting).filter(BotSetting.key == "virtual_bankroll_initial").one()
        bankroll.value = "1000.0"
        version = db.query(BotSetting).filter(BotSetting.key == MOCK_DATASET_KEY).one()
        version.value = "old-demo"
        db.commit()
        assert ensure_mock_dataset(db) == "outdated"
        assert max(b.stake_units for b in db.query(PaperBet).all()) > 5.0
    engine.dispose()


def test_rebuild_backs_up_data_that_is_not_the_demo(tmp_path: Path) -> None:
    """Older versions wrote live data into the demo file: a rebuild must copy it aside first."""
    db_path = tmp_path / "football_quant.db"
    engine = _sqlite_engine(db_path)
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with session_factory() as db:
        db.add(League(external_id="espn:esp.1", name="LaLiga", country="Spain", season="2026/2027"))
        db.commit()
        # No demo version stored: the demo is rebuilt, but only after a copy is saved.
        assert ensure_mock_dataset(db) == "outdated"
        backups = sorted(tmp_path.glob("football_quant.backup-*.db"))
        assert len(backups) == 1
        assert db.query(League).filter(League.external_id == "espn:esp.1").count() == 0
        stored = db.query(BotSetting.value).filter(BotSetting.key == MOCK_BACKUP_KEY).scalar()
        assert stored == str(backups[0])
        assert mock_dataset_info(db)["backup_path"] == str(backups[0])

        # A rebuild of pure demo data makes no new copy.
        version = db.query(BotSetting).filter(BotSetting.key == MOCK_DATASET_KEY).one()
        version.value = "old-demo"
        db.commit()
        assert ensure_mock_dataset(db) == "outdated"
        assert len(sorted(tmp_path.glob("football_quant.backup-*.db"))) == 1

    backup_engine = create_engine(f"sqlite:///{backups[0]}")
    with backup_engine.begin() as conn:
        rows = conn.exec_driver_sql("SELECT external_id FROM leagues").all()
    assert rows == [("espn:esp.1",)]
    backup_engine.dispose()
    engine.dispose()


def test_migrate_db_adds_columns_to_old_databases(tmp_path: Path) -> None:
    engine = _sqlite_engine(tmp_path / "old.db")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE players (id INTEGER PRIMARY KEY, external_id VARCHAR(64), team_id INTEGER NOT NULL,"
            " name VARCHAR(120) NOT NULL, position VARCHAR(10) NOT NULL, age INTEGER NOT NULL,"
            " photo_url VARCHAR(255))"
        )
        conn.exec_driver_sql(
            "INSERT INTO players (id, team_id, name, position, age) VALUES (1, 1, 'Old Player', 'FWD', 25)"
        )
    added = migrate_db(engine)
    assert set(added) == {
        "players.jersey",
        "players.nationality",
        "players.birth_date",
        "players.availability",
        "players.status_note",
        "players.in_squad",
        "players.roster_synced_at",
    }
    with engine.begin() as conn:
        row = conn.exec_driver_sql("SELECT availability, in_squad FROM players WHERE id = 1").one()
    assert row[0] == "available"
    assert row[1] == 1
    # Idempotent.
    assert migrate_db(engine) == []
    engine.dispose()


def test_near_certain_match_market_is_not_priced(demo: tuple[TestClient, sessionmaker]) -> None:
    client, session_factory = demo
    scheduled = client.get("/api/matches", params={"status": "SCHEDULED"}).json()
    match_id = scheduled[0]["id"]
    with session_factory() as db:
        pred = (
            db.query(ModelPrediction)
            .filter(ModelPrediction.match_id == match_id)
            .order_by(ModelPrediction.calculated_at.desc(), ModelPrediction.id.desc())
            .first()
        )
        assert pred is not None
        orig = (pred.prob_home, pred.prob_draw, pred.prob_away)
        pred.prob_home = 0.997
        pred.prob_draw = 0.002
        pred.prob_away = 0.001
        db.commit()
    try:
        detail = client.get(f"/api/matches/{match_id}").json()
        cards_1x2 = {c["selection"]: c for c in detail["market_cards"] if c["market"] == "1X2"}
        for sel in ("HOME", "DRAW", "AWAY"):
            assert cards_1x2[sel]["best_odd"] is None
            assert cards_1x2[sel]["best_bookmaker"] is None
            assert cards_1x2[sel]["ev"] is None
    finally:
        with session_factory() as db:
            pred = (
                db.query(ModelPrediction)
                .filter(ModelPrediction.match_id == match_id)
                .order_by(ModelPrediction.calculated_at.desc(), ModelPrediction.id.desc())
                .first()
            )
            assert pred is not None
            pred.prob_home, pred.prob_draw, pred.prob_away = orig
            db.commit()


def test_void_paper_bet_does_not_dilute_roi(demo: tuple[TestClient, sessionmaker]) -> None:
    client, session_factory = demo
    before = client.get("/api/paper-bets/metrics").json()
    finished = client.get("/api/matches", params={"status": "FINISHED"}).json()[0]
    with session_factory() as db:
        bet = PaperBet(
            match_id=finished["id"],
            market="PLAYER_SHOTS",
            selection="OVER",
            line=1.5,
            bookmaker="DraftKings",
            odd_taken=2.0,
            prob_bot=0.55,
            stake_units=10.0,
            status="VOID",
            profit_units=0.0,
            settled_at=datetime.now(timezone.utc),
        )
        db.add(bet)
        db.commit()
        void_id = bet.id
    try:
        after = client.get("/api/paper-bets/metrics").json()
        assert after["voids"] == before["voids"] + 1
        assert abs(after["total_staked"] - before["total_staked"]) < TOL
        assert abs(after["roi_yield_pct"] - before["roi_yield_pct"]) < TOL
    finally:
        with session_factory() as db:
            db.query(PaperBet).filter(PaperBet.id == void_id).delete()
            db.commit()


def test_backfill_1x2_brier_beats_uniform_baseline(demo: tuple[TestClient, sessionmaker]) -> None:
    """R-25 regression guard: leak-free hierarchical model beats uniform 1X2 (2/3 = 0.6667)."""
    client, _ = demo
    metrics = client.get("/api/paper-bets/metrics").json()
    brier = metrics["brier_score_1x2"]
    assert brier is not None
    assert brier < 2.0 / 3.0
    radar = client.get("/api/value-bets").json()["items"]
    assert 10 <= len(radar) <= 120


def test_non_finite_floats_rejected_with_422_and_not_500(demo: tuple[TestClient, sessionmaker]) -> None:
    client, _ = demo
    scheduled = client.get("/api/matches", params={"status": "SCHEDULED"}).json()[0]
    player = client.get("/api/players", params={"position": "FWD"}).json()[0]

    # Infinity / NaN raw JSON payloads must fail validation (422), never 500.
    raw_bet = (
        f'{{"match_id": {scheduled["id"]}, "market": "1X2", "selection": "HOME", '
        f'"bookmaker": "Pinnacle", "odd_taken": Infinity, "prob_bot": 0.52, "stake_units": 1.0}}'
    )
    r_bet = client.post("/api/paper-bets", content=raw_bet, headers={"Content-Type": "application/json"})
    assert r_bet.status_code == 422

    r_set = client.put(
        "/api/bot/settings",
        content='{"virtual_bankroll_initial": Infinity}',
        headers={"Content-Type": "application/json"},
    )
    assert r_set.status_code == 422

    r_player = client.get(f"/api/players/{player['id']}", params={"metric": "shots", "line": "inf"})
    assert r_player.status_code == 422


def test_is_priceable_and_unavailable_statuses_exposed(demo: tuple[TestClient, sessionmaker]) -> None:
    client, _ = demo
    status = client.get("/api/bot/status").json()
    assert set(status["unavailable_statuses"]) == {"injured", "suspended"}

    rodrygo = client.get("/api/players", params={"search": "Rodrygo"}).json()[0]
    assert rodrygo["is_priceable"] is False
    rod_detail = client.get(f"/api/players/{rodrygo['id']}").json()
    assert rod_detail["is_priceable"] is False

    active = next(p for p in client.get("/api/players").json() if p["availability"] == "available" and p["in_squad"])
    assert active["is_priceable"] is True


def test_started_match_value_bets_hidden_across_matches_and_bookmakers(
    demo: tuple[TestClient, sessionmaker],
) -> None:
    client, session_factory = demo
    picks = client.get("/api/value-bets").json()["items"]
    assert picks
    match_id = picks[0]["match_id"]

    with session_factory() as db:
        match = db.query(Match).filter(Match.id == match_id).one()
        orig_kickoff = match.kickoff_utc
        match.kickoff_utc = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    try:
        detail = client.get(f"/api/matches/{match_id}").json()
        assert detail["value_bets"] == []
        summary = next(m for m in client.get("/api/matches").json() if m["id"] == match_id)
        assert summary["value_bets_count"] == 0
        # No pick from that match can keep a bookmaker alive if it was the only match for that bookie.
        radar = client.get("/api/value-bets").json()
        assert set(radar["bookmakers"]) == {vb["bookmaker"] for vb in radar["items"]}
    finally:
        with session_factory() as db:
            match = db.query(Match).filter(Match.id == match_id).one()
            match.kickoff_utc = orig_kickoff
            db.commit()


def test_team_analytics_returns_none_when_boxscore_stats_are_missing(
    demo: tuple[TestClient, sessionmaker],
) -> None:
    client, session_factory = demo
    team = client.get("/api/teams").json()[0]
    with session_factory() as db:
        rows = (
            db.query(Match)
            .filter(
                Match.status == "FINISHED",
                (Match.home_team_id == team["id"]) | (Match.away_team_id == team["id"]),
            )
            .all()
        )
        saved = [(m.id, m.home_corners, m.away_corners, m.home_yellow_cards, m.away_yellow_cards) for m in rows]
        for m in rows:
            m.home_corners = None
            m.away_corners = None
            m.home_yellow_cards = None
            m.away_yellow_cards = None
        db.commit()
    try:
        detail = client.get(f"/api/teams/{team['id']}").json()
        assert detail["avg_corners"] is None
        assert detail["avg_yellow_cards"] is None
    finally:
        with session_factory() as db:
            by_id = {mid: vals for mid, *vals in saved}
            for m in db.query(Match).filter(Match.id.in_(list(by_id))).all():
                m.home_corners, m.away_corners, m.home_yellow_cards, m.away_yellow_cards = by_id[m.id]
            db.commit()
