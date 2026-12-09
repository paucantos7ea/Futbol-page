"""Quantitative football modeling engine, Value Bet scanner, Paper Bet settler & scheduler."""

from __future__ import annotations

import json
import logging
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.config import settings
from backend.core.math_engine import (
    bayesian_shrinkage,
    blend_with_market,
    elo_update,
    evaluate_value,
    expected_goals_lambdas,
    football_poisson_model,
    remove_vig,
    weighted_team_average,
)
from backend.core.player_props_engine import predict_player_prop
from backend.database import SessionLocal
from backend.models import (
    BotSetting,
    League,
    Match,
    ModelPrediction,
    OddsSnapshot,
    PaperBet,
    Player,
    PlayerMatchStat,
    Team,
    ValueBet,
)
from backend.services.api_clients.football_stats_client import build_stats_client
from backend.services.api_clients.ingest_utils import PLAYER_STATS_GRACE, SyncReport
from backend.services.api_clients.odds_api_client import OddsApiClient, OddsSyncReport
from backend.services.season import in_season, season_team_ids

logger = logging.getLogger(__name__)

# data_mode is not stored here: the .env file (DATA_MODE) is its only source of truth.
DEFAULT_SETTINGS: dict[str, str] = {
    "dixon_coles_rho": "-0.10",
    "bayesian_prior_n0": "10.0",
    "kelly_fraction": "0.25",
    "max_stake_pct": "0.05",
    "min_ev_threshold": "0.03",
    "max_ev_cap": "0.25",
    "model_weight": "0.35",
    "require_market_edge": "true",
    "virtual_bankroll_initial": "100.0",
    "auto_paper_bet_enabled": "false",
}

# Sharp bookmakers whose no-vig line is used as the market reference when available.
SHARP_BOOKMAKERS: tuple[str, ...] = ("Pinnacle",)

PLAYER_PROP_MARKET_STAT: dict[str, str] = {
    "PLAYER_SHOTS": "shots",
    "PLAYER_SOT": "shots_on_target",
    "PLAYER_CARDS": "yellow_cards",
}

MATCH_MARKET_EXPECTED_SELECTIONS: dict[str, tuple[str, ...]] = {
    "1X2": ("HOME", "DRAW", "AWAY"),
    "OU_1.5": ("OVER", "UNDER"),
    "OU_2.5": ("OVER", "UNDER"),
    "OU_3.5": ("OVER", "UNDER"),
    "BTTS": ("YES", "NO"),
}

# Minimum prior league matches per team before a finished match gets a backfilled prediction
# (same rule as the mock seed, which starts at matchday 6).
MIN_PRIOR_MATCHES_FOR_BACKFILL = 5

# Club Elo replayed from this season's league results (World Football Elo style).
ELO_START = 1500.0
ELO_K_FACTOR = 20.0
ELO_HOME_ADVANTAGE = 65.0

# Appearances used to estimate how long a player stays on the pitch when he plays.
EXPECTED_MINUTES_WINDOW = 10
# Matches played behind every prop projection (radar, match page and players lab).
MODEL_HISTORY_MATCHES = 20

# Players the radar does not price props for (ESPN injury / suspension status).
UNAVAILABLE_STATUSES: frozenset[str] = frozenset({"injured", "suspended"})

# Model probabilities this close to 0 or 1 are not priced (no pick, no Prob. Bot).
NEAR_CERTAIN_PROB = 0.005

# Snapshots captured this close to a match's latest capture come from the same odds request
# (requests for one match are hours apart: ODDS_REFRESH_HOURS >= 6).
CAPTURE_BATCH_WINDOW = timedelta(minutes=10)

# A player prop whose side never got a box score is voided after this long (the stats
# clients keep re-fetching a half-empty box score during the same window).
PROP_STATS_GRACE = PLAYER_STATS_GRACE

_scheduler_lock = threading.Lock()
# Serializes bot cycles and recalculations (scheduler thread vs. "Ejecutar Bot" vs. settings).
_cycle_lock = threading.RLock()
# Public handle for code that rewrites the whole database (the demo seed).
cycle_lock = _cycle_lock
_scheduler: BackgroundScheduler | None = None
_last_run_at: datetime | None = None
_last_live_sync: dict[str, Any] | None = None


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _clamp_prob(p: float) -> float:
    return min(max(float(p), 1e-9), 1.0 - 1e-9)


def expected_minutes_from_records(
    records: Sequence[Mapping[str, Any]],
    window: int = EXPECTED_MINUTES_WINDOW,
) -> float | None:
    """Average minutes over the player's last ``window`` appearances (records newest first).

    Player props are voided when the player does not play, so projections are conditional on
    him appearing: a regular starter projects ~85 minutes, an impact substitute ~20.
    Returns None when he has no appearance with minutes.
    """
    played = [
        float(rec.get("minutes_played") or 0)
        for rec in records
        if float(rec.get("minutes_played") or 0) > 0.0
    ][: max(1, int(window))]
    if not played:
        return None
    return sum(played) / len(played)


def player_stat_value(stat: PlayerMatchStat, stat_key: str) -> float:
    """Value used to settle a player prop. Cards markets count any card, red included."""
    if stat_key == "yellow_cards":
        return float(stat.yellow_cards or 0) + float(stat.red_cards or 0)
    return float(getattr(stat, stat_key) or 0)


PROP_RECORD_STATS: tuple[str, ...] = (
    "goals",
    "assists",
    "shots",
    "shots_on_target",
    "fouls_committed",
    "yellow_cards",
    "passes_completed",
    "tackles",
)


def player_stat_record(stat: PlayerMatchStat, kickoff_utc: datetime) -> dict[str, Any]:
    """History record behind every prop projection (radar, match page and players lab).

    Values are the ones a bet settles on (``player_stat_value``), so the model, the hit rates
    and the settlement always count the same thing.
    """
    record: dict[str, Any] = {
        "match_id": stat.match_id,
        "kickoff_utc": kickoff_utc,
        "is_home": stat.is_home,
        "minutes_played": stat.minutes_played,
    }
    for key in PROP_RECORD_STATS:
        record[key] = player_stat_value(stat, key)
    return record


def update_elo_ratings(db: Session) -> int:
    """Replay every finished league match in kick-off order and store each club's Elo.

    Deterministic and idempotent (every club starts the season at ELO_START), so the rating
    only depends on stored results, in mock and in live mode. Returns the clubs updated.
    """
    updated = 0
    for league in db.query(League).all():
        teams = db.query(Team).filter(Team.league_id == league.id).all()
        ratings = {team.id: ELO_START for team in teams}
        results = (
            db.query(Match)
            .filter(
                Match.league_id == league.id,
                Match.status == "FINISHED",
                Match.home_goals.isnot(None),
                Match.away_goals.isnot(None),
            )
            .order_by(Match.kickoff_utc.asc(), Match.id.asc())
            .all()
        )
        for match in results:
            r_home = ratings.get(match.home_team_id, ELO_START)
            r_away = ratings.get(match.away_team_id, ELO_START)
            ratings[match.home_team_id], ratings[match.away_team_id] = elo_update(
                r_home,
                r_away,
                int(match.home_goals or 0),
                int(match.away_goals or 0),
                k_factor=ELO_K_FACTOR,
                home_advantage=ELO_HOME_ADVANTAGE,
            )
        for team in teams:
            team.elo_rating = ratings[team.id]
            updated += 1
    return updated


def get_settings_dict(db: Session) -> dict[str, Any]:
    """Load persisted bot settings merged with defaults as typed Python values."""
    rows = {row.key: row.value for row in db.query(BotSetting).all()}
    merged = {**DEFAULT_SETTINGS, **rows}
    return {
        "data_mode": settings.data_mode,
        "dixon_coles_rho": float(merged["dixon_coles_rho"]),
        "bayesian_prior_n0": float(merged["bayesian_prior_n0"]),
        "kelly_fraction": float(merged["kelly_fraction"]),
        "max_stake_pct": float(merged["max_stake_pct"]),
        "min_ev_threshold": float(merged["min_ev_threshold"]),
        "max_ev_cap": float(merged["max_ev_cap"]),
        "model_weight": float(merged["model_weight"]),
        "require_market_edge": str(merged["require_market_edge"]).strip().lower()
        in {"1", "true", "yes", "on"},
        "virtual_bankroll_initial": float(merged["virtual_bankroll_initial"]),
        "auto_paper_bet_enabled": str(merged["auto_paper_bet_enabled"]).strip().lower()
        in {"1", "true", "yes", "on"},
    }


def update_settings_dict(db: Session, updates: dict[str, Any]) -> dict[str, Any]:
    """Persist partial BotSetting updates and synchronize league rho when updated."""
    now = datetime.now(timezone.utc)
    for key, val in updates.items():
        if val is None or key not in DEFAULT_SETTINGS:
            continue
        if isinstance(val, bool):
            serialized = "true" if val else "false"
        else:
            serialized = str(val)

        existing = db.query(BotSetting).filter(BotSetting.key == key).first()
        if existing is None:
            db.add(BotSetting(key=key, value=serialized, updated_at=now))
        else:
            existing.value = serialized
            existing.updated_at = now

    if updates.get("dixon_coles_rho") is not None:
        rho_val = float(updates["dixon_coles_rho"])
        for league in db.query(League).all():
            league.dixon_coles_rho = rho_val

    db.commit()
    return get_settings_dict(db)


def compute_team_strengths(
    db: Session,
    league_id: int,
    n0: float = 5.0,
    xi: float = 0.005,
    before_dt: datetime | None = None,
) -> dict[str, Any]:
    """Compute league goal averages and per-team Bayesian-shrunk Home/Away strengths."""
    league = db.query(League).filter(League.id == league_id).first()
    teams = db.query(Team).filter(Team.league_id == league_id).all()
    if league is None:
        return {"league_home_avg": 1.45, "league_away_avg": 1.15, "teams": {}}

    query = db.query(Match).filter(
        Match.league_id == league_id,
        Match.status == "FINISHED",
        Match.home_goals.isnot(None),
        Match.away_goals.isnot(None),
    )
    if before_dt is not None:
        query = query.filter(Match.kickoff_utc < before_dt)

    finished_matches = query.order_by(Match.kickoff_utc.asc()).all()
    if before_dt is not None:
        ref_time = _ensure_utc(before_dt)
    elif finished_matches:
        ref_time = max(_ensure_utc(m.kickoff_utc) for m in finished_matches)
    else:
        ref_time = datetime.now(timezone.utc)

    if finished_matches:
        league_home_avg = max(
            0.5,
            sum(float(m.home_goals or 0) for m in finished_matches) / len(finished_matches),
        )
        league_away_avg = max(
            0.5,
            sum(float(m.away_goals or 0) for m in finished_matches) / len(finished_matches),
        )
    else:
        league_home_avg = max(0.5, float(league.avg_home_goals))
        league_away_avg = max(0.5, float(league.avg_away_goals))

    home_gf: dict[int, list[float]] = defaultdict(list)
    home_ga: dict[int, list[float]] = defaultdict(list)
    home_days: dict[int, list[float]] = defaultdict(list)
    away_gf: dict[int, list[float]] = defaultdict(list)
    away_ga: dict[int, list[float]] = defaultdict(list)
    away_days: dict[int, list[float]] = defaultdict(list)
    all_gf_norm: dict[int, list[float]] = defaultdict(list)
    all_ga_norm: dict[int, list[float]] = defaultdict(list)
    all_days: dict[int, list[float]] = defaultdict(list)

    for m in finished_matches:
        dt_days = max(0.0, (ref_time - _ensure_utc(m.kickoff_utc)).total_seconds() / 86400.0)
        hg = float(m.home_goals or 0)
        ag = float(m.away_goals or 0)

        home_gf[m.home_team_id].append(hg)
        home_ga[m.home_team_id].append(ag)
        home_days[m.home_team_id].append(dt_days)

        away_gf[m.away_team_id].append(ag)
        away_ga[m.away_team_id].append(hg)
        away_days[m.away_team_id].append(dt_days)

        all_gf_norm[m.home_team_id].append(hg / league_home_avg)
        all_ga_norm[m.home_team_id].append(ag / league_away_avg)
        all_days[m.home_team_id].append(dt_days)

        all_gf_norm[m.away_team_id].append(ag / league_away_avg)
        all_ga_norm[m.away_team_id].append(hg / league_home_avg)
        all_days[m.away_team_id].append(dt_days)

    team_ratings: dict[int, dict[str, float | int]] = {}
    venue_n0 = 3.0 * n0
    for team in teams:
        tid = team.id
        g_gf_avg, g_n = weighted_team_average(all_gf_norm[tid], all_days[tid], xi=xi)
        g_ga_avg, _ = weighted_team_average(all_ga_norm[tid], all_days[tid], xi=xi)
        g_att = bayesian_shrinkage(g_gf_avg, g_n, 1.0, n0=n0)
        g_def = bayesian_shrinkage(g_ga_avg, g_n, 1.0, n0=n0)

        att_home_prior = g_att * league_home_avg
        def_home_prior = g_def * league_away_avg
        att_away_prior = g_att * league_away_avg
        def_away_prior = g_def * league_home_avg

        h_gf_avg, h_n = weighted_team_average(home_gf[tid], home_days[tid], xi=xi)
        h_ga_avg, _ = weighted_team_average(home_ga[tid], home_days[tid], xi=xi)
        a_gf_avg, a_n = weighted_team_average(away_gf[tid], away_days[tid], xi=xi)
        a_ga_avg, _ = weighted_team_average(away_ga[tid], away_days[tid], xi=xi)

        att_home = bayesian_shrinkage(h_gf_avg, h_n, att_home_prior, n0=venue_n0)
        def_home = bayesian_shrinkage(h_ga_avg, h_n, def_home_prior, n0=venue_n0)
        att_away = bayesian_shrinkage(a_gf_avg, a_n, att_away_prior, n0=venue_n0)
        def_away = bayesian_shrinkage(a_ga_avg, a_n, def_away_prior, n0=venue_n0)

        team_ratings[tid] = {
            "attack_home": att_home,
            "defense_home": def_home,
            "attack_away": att_away,
            "defense_away": def_away,
            "sample_size": len(home_gf[tid]) + len(away_gf[tid]),
        }

    return {
        "league_home_avg": league_home_avg,
        "league_away_avg": league_away_avg,
        "teams": team_ratings,
    }


def compute_player_prop_factors(
    match: Match,
    player: Player,
    stat_key: str,
    strengths: dict[str, Any],
) -> tuple[float, float]:
    """Compute opponent defensive adjustment factor and venue factor for a player prop."""
    is_home = player.team_id == match.home_team_id
    opp_id = match.away_team_id if is_home else match.home_team_id
    opp_info = strengths.get("teams", {}).get(opp_id)

    if stat_key == "yellow_cards":
        venue_factor = 0.96 if is_home else 1.04
        opp_factor = 1.0
        if opp_info is not None:
            opp_att = float(opp_info["attack_away"] if is_home else opp_info["attack_home"])
            lg_avg = float(
                strengths["league_away_avg"] if is_home else strengths["league_home_avg"]
            )
            if lg_avg > 0.0:
                opp_factor = min(max(opp_att / lg_avg, 0.85), 1.20)
        return opp_factor, venue_factor

    venue_factor = 1.06 if is_home else 0.94
    opp_factor = 1.0
    if opp_info is not None:
        # Opponent conceding more goals than league average permits higher shots/SOT
        opp_def = float(opp_info["defense_away"] if is_home else opp_info["defense_home"])
        lg_avg = float(
            strengths["league_home_avg"] if is_home else strengths["league_away_avg"]
        )
        if lg_avg > 0.0:
            raw_ratio = opp_def / lg_avg
            opp_factor = min(max(0.5 + 0.5 * raw_ratio, 0.78), 1.28)
    return opp_factor, venue_factor


def _prediction_prob_for_selection(
    pred: ModelPrediction,
    market: str,
    selection: str,
) -> float | None:
    if market == "1X2":
        return {"HOME": pred.prob_home, "DRAW": pred.prob_draw, "AWAY": pred.prob_away}.get(
            selection
        )
    if market == "OU_1.5":
        return {"OVER": pred.prob_over_15, "UNDER": 1.0 - pred.prob_over_15}.get(selection)
    if market == "OU_2.5":
        return {"OVER": pred.prob_over_25, "UNDER": pred.prob_under_25}.get(selection)
    if market == "OU_3.5":
        return {"OVER": pred.prob_over_35, "UNDER": 1.0 - pred.prob_over_35}.get(selection)
    if market == "BTTS":
        return {"YES": pred.prob_btts_yes, "NO": pred.prob_btts_no}.get(selection)
    return None


def _upsert_match_prediction(
    db: Session,
    match: Match,
    strengths: dict[str, Any],
    rho: float,
    now: datetime,
) -> ModelPrediction:
    teams_map = strengths["teams"]
    lh_avg = float(strengths["league_home_avg"])
    la_avg = float(strengths["league_away_avg"])

    h_stats = teams_map.get(match.home_team_id, {})
    a_stats = teams_map.get(match.away_team_id, {})

    lambda_home, lambda_away = expected_goals_lambdas(
        gf_home_hat=float(h_stats.get("attack_home", lh_avg)),
        ga_home_hat=float(h_stats.get("defense_home", la_avg)),
        gf_away_hat=float(a_stats.get("attack_away", la_avg)),
        ga_away_hat=float(a_stats.get("defense_away", lh_avg)),
        league_home_avg=lh_avg,
        league_away_avg=la_avg,
    )
    model_out = football_poisson_model(
        lambda_home=lambda_home,
        lambda_away=lambda_away,
        rho=rho,
        clamp_rho=True,
    )
    score_json = json.dumps(model_out["score_matrix"])

    existing = (
        db.query(ModelPrediction)
        .filter(ModelPrediction.match_id == match.id)
        .order_by(ModelPrediction.calculated_at.desc(), ModelPrediction.id.desc())
        .first()
    )
    if existing is None:
        pred = ModelPrediction(
            match_id=match.id,
            model_version="dc_poisson_v1",
            lambda_home=model_out["lambda_home"],
            lambda_away=model_out["lambda_away"],
            rho_used=model_out["rho_used"],
            prob_home=model_out["prob_home"],
            prob_draw=model_out["prob_draw"],
            prob_away=model_out["prob_away"],
            prob_over_15=model_out["prob_over_15"],
            prob_over_25=model_out["prob_over_25"],
            prob_under_25=model_out["prob_under_25"],
            prob_over_35=model_out["prob_over_35"],
            prob_btts_yes=model_out["prob_btts_yes"],
            prob_btts_no=model_out["prob_btts_no"],
            score_matrix_json=score_json,
            calculated_at=now,
        )
        db.add(pred)
        return pred

    existing.model_version = "dc_poisson_v1"
    existing.lambda_home = model_out["lambda_home"]
    existing.lambda_away = model_out["lambda_away"]
    existing.rho_used = model_out["rho_used"]
    existing.prob_home = model_out["prob_home"]
    existing.prob_draw = model_out["prob_draw"]
    existing.prob_away = model_out["prob_away"]
    existing.prob_over_15 = model_out["prob_over_15"]
    existing.prob_over_25 = model_out["prob_over_25"]
    existing.prob_under_25 = model_out["prob_under_25"]
    existing.prob_over_35 = model_out["prob_over_35"]
    existing.prob_btts_yes = model_out["prob_btts_yes"]
    existing.prob_btts_no = model_out["prob_btts_no"]
    existing.score_matrix_json = score_json
    existing.calculated_at = now
    return existing


def _backfill_finished_predictions(
    db: Session,
    matches: list[Match],
    league_id: int,
    n0: float,
    rho: float,
) -> int:
    """Predict finished matches without a stored prediction using only pre-kickoff data.

    Strengths are recomputed with before_dt = kickoff, so a match's own result (and every
    later one) never leaks into its prediction and Brier / Log-Loss stay honest. Matches where
    either team has fewer than MIN_PRIOR_MATCHES_FOR_BACKFILL earlier games are skipped.
    """
    created = 0
    cache: dict[datetime, dict[str, Any]] = {}
    for match in matches:
        kickoff = _ensure_utc(match.kickoff_utc)
        strengths = cache.get(kickoff)
        if strengths is None:
            strengths = compute_team_strengths(db, league_id, n0=n0, before_dt=kickoff)
            cache[kickoff] = strengths
        teams = strengths["teams"]
        h_n = int(teams.get(match.home_team_id, {}).get("sample_size", 0))
        a_n = int(teams.get(match.away_team_id, {}).get("sample_size", 0))
        if min(h_n, a_n) < MIN_PRIOR_MATCHES_FOR_BACKFILL:
            continue
        # Stamp the prediction just before kickoff, when it could have been made.
        _upsert_match_prediction(db, match, strengths, rho, kickoff - timedelta(hours=1))
        created += 1
    return created


def mark_closing_lines(db: Session) -> int:
    """Flag the last pre-kickoff snapshot of each price as its closing line (for CLV).

    Runs for matches that have kicked off and have no closing line yet. No API call needed:
    the closing line is the latest price we captured before kickoff.
    """
    now = datetime.now(timezone.utc)
    with_odds = db.query(OddsSnapshot.match_id).distinct()
    with_closing = (
        db.query(OddsSnapshot.match_id).filter(OddsSnapshot.is_closing_line.is_(True)).distinct()
    )
    started = (
        db.query(Match)
        .filter(
            Match.status.in_(("LIVE", "FINISHED")),
            Match.kickoff_utc <= now,
            Match.id.in_(with_odds),
            ~Match.id.in_(with_closing),
        )
        .all()
    )
    flagged = 0
    for match in started:
        kickoff = _ensure_utc(match.kickoff_utc)
        pre_match = [
            snap
            for snap in db.query(OddsSnapshot).filter(OddsSnapshot.match_id == match.id).all()
            if _ensure_utc(snap.captured_at) <= kickoff
        ]
        # The last capture before kick-off: a line or bookmaker missing from it had been
        # withdrawn, so its older price is not a closing line.
        for snap in current_snapshots(pre_match):
            snap.is_closing_line = True
            flagged += 1
    return flagged


def current_snapshots(snapshots: Sequence[OddsSnapshot]) -> list[OddsSnapshot]:
    """The prices still on offer: for each match, the snapshots of its latest capture.

    Each odds request answers with every bookmaker and line on offer at that moment, so a line
    or a bookmaker missing from the latest answer has been withdrawn and its older price is
    stale. Match markets and player props come from different requests, so each kind has its
    own latest capture; snapshots within ``CAPTURE_BATCH_WINDOW`` of it belong to it.
    """
    latest: dict[tuple[int, bool], datetime] = {}
    for snap in snapshots:
        key = (snap.match_id, snap.player_id is not None)
        captured = _ensure_utc(snap.captured_at)
        if key not in latest or captured > latest[key]:
            latest[key] = captured
    return [
        snap
        for snap in snapshots
        if _ensure_utc(snap.captured_at)
        >= latest[(snap.match_id, snap.player_id is not None)] - CAPTURE_BATCH_WINDOW
    ]


def _closing_odd_for_bet(db: Session, bet: PaperBet, match_id: int) -> float | None:
    """Closing price for a bet: same bookmaker first, then the sharp book, then any book.

    Only prices captured after the bet was placed count: a "closing line" from the same capture
    as the price taken says nothing about how the market moved (CLV stays empty, not 0 %).
    """
    query = db.query(OddsSnapshot).filter(
        OddsSnapshot.match_id == match_id,
        OddsSnapshot.market == bet.market,
        OddsSnapshot.selection == bet.selection,
        OddsSnapshot.is_closing_line.is_(True),
        OddsSnapshot.captured_at > _ensure_utc(bet.placed_at),
    )
    query = (
        query.filter(OddsSnapshot.player_id.is_(None))
        if bet.player_id is None
        else query.filter(OddsSnapshot.player_id == bet.player_id)
    )
    if bet.line is not None:
        query = query.filter(OddsSnapshot.line == bet.line)
    snaps = query.order_by(OddsSnapshot.captured_at.desc()).all()
    for preferred in ([bet.bookmaker], list(SHARP_BOOKMAKERS)):
        for snap in snaps:
            if snap.bookmaker in preferred:
                return snap.odd_decimal
    return snaps[0].odd_decimal if snaps else None


def _compute_consensus_novig(
    snapshots: list[OddsSnapshot],
    expected_selections: tuple[str, ...],
) -> tuple[dict[str, float], float]:
    """Compute average power-devigged fair probabilities and margin across bookmakers."""
    by_bookie: dict[str, dict[str, OddsSnapshot]] = defaultdict(dict)
    for snap in snapshots:
        existing = by_bookie[snap.bookmaker].get(snap.selection)
        if existing is None or _ensure_utc(snap.captured_at) >= _ensure_utc(existing.captured_at):
            by_bookie[snap.bookmaker][snap.selection] = snap

    prob_sums: dict[str, float] = {sel: 0.0 for sel in expected_selections}
    margins: list[float] = []
    valid_bookies = 0

    for sel_map in by_bookie.values():
        if not all(sel in sel_map for sel in expected_selections):
            continue
        odds_seq = [sel_map[sel].odd_decimal for sel in expected_selections]
        if any(o <= 1.0 for o in odds_seq):
            continue
        try:
            vig_res = remove_vig(odds_seq, method="power")
        except ValueError:
            continue
        for sel, fair_p in zip(expected_selections, vig_res["fair_probs"]):
            prob_sums[sel] += fair_p
        margins.append(float(vig_res["margin"]))
        valid_bookies += 1

    if valid_bookies == 0:
        return {}, 0.05
    return (
        {sel: prob_sums[sel] / valid_bookies for sel in expected_selections},
        sum(margins) / len(margins),
    )


def _market_reference_novig(
    snapshots: list[OddsSnapshot],
    expected_selections: tuple[str, ...],
) -> tuple[dict[str, float], float]:
    """Return the market reference no-vig probabilities and the average market margin.

    The reference is the sharp bookmaker's no-vig line (Pinnacle) when it prices the full
    market, and the consensus of all bookmakers otherwise. The margin is always the average
    across every bookmaker, so the confidence score reflects the whole market.
    """
    consensus, avg_margin = _compute_consensus_novig(snapshots, expected_selections)
    sharp_snaps = [s for s in snapshots if s.bookmaker in SHARP_BOOKMAKERS]
    if sharp_snaps:
        sharp, _ = _compute_consensus_novig(sharp_snaps, expected_selections)
        if sharp:
            return sharp, avg_margin
    return consensus, avg_margin


def market_reference_novig(
    snapshots: list[OddsSnapshot],
    expected_selections: tuple[str, ...],
) -> tuple[dict[str, float], float]:
    """Public entry point for the radar's market reference (used by the match page)."""
    return _market_reference_novig(snapshots, expected_selections)


def prediction_prob_for_selection(
    pred: ModelPrediction, market: str, selection: str
) -> float | None:
    """Model probability of a match-market selection (public, used by the match page)."""
    return _prediction_prob_for_selection(pred, market, selection)


def best_price_by_selection(snapshots: list[OddsSnapshot]) -> dict[str, OddsSnapshot]:
    """Best decimal odd per selection, same tie-break as the radar (public)."""
    return _best_price_by_selection(snapshots)


def blended_probability(
    model_prob: float, fair_market_prob: float | None, model_weight: float
) -> float:
    """Prob. Bot exactly as the radar computes it: model blended with the no-vig market."""
    p_model = _clamp_prob(model_prob)
    if fair_market_prob is None:
        return p_model
    return blend_with_market(p_model, _clamp_prob(fair_market_prob), model_weight)


def _best_price_by_selection(snapshots: list[OddsSnapshot]) -> dict[str, OddsSnapshot]:
    """Keep only the best available decimal odd per selection (ties broken by bookmaker name)."""
    best: dict[str, OddsSnapshot] = {}
    for snap in sorted(snapshots, key=lambda s: s.bookmaker):
        if snap.odd_decimal <= 1.0:
            continue
        prev = best.get(snap.selection)
        if prev is None or snap.odd_decimal > prev.odd_decimal:
            best[snap.selection] = snap
    return best


def _load_player_history(
    db: Session,
    player_ids: list[int],
    limit_per_player: int = MODEL_HISTORY_MATCHES,
) -> dict[int, list[dict[str, Any]]]:
    """Load recent finished match stat records for a set of players."""
    if not player_ids:
        return {}

    # Only matches he actually played (an unused substitute is not a 0), like the players lab.
    rows = (
        db.query(PlayerMatchStat, Match.kickoff_utc)
        .join(Match, PlayerMatchStat.match_id == Match.id)
        .filter(
            PlayerMatchStat.player_id.in_(player_ids),
            PlayerMatchStat.minutes_played > 0,
            Match.status == "FINISHED",
        )
        .order_by(Match.kickoff_utc.desc(), PlayerMatchStat.id.desc())
        .all()
    )

    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for stat, kickoff_utc in rows:
        bucket = grouped[stat.player_id]
        if len(bucket) >= limit_per_player:
            continue
        bucket.append(player_stat_record(stat, kickoff_utc))
    return grouped


def settle_pending_paper_bets(db: Session) -> int:
    """Settle any PENDING paper bets whose underlying match has finished."""
    pending = (
        db.query(PaperBet, Match)
        .join(Match, PaperBet.match_id == Match.id)
        .filter(PaperBet.status == "PENDING", Match.status == "FINISHED")
        .all()
    )
    if not pending:
        return 0

    now = datetime.now(timezone.utc)
    settled_count = 0
    for bet, match in pending:
        hg = match.home_goals
        ag = match.away_goals
        if hg is None or ag is None:
            continue

        # Populate closing odd if available on finished match
        if bet.closing_odd is None:
            bet.closing_odd = _closing_odd_for_bet(db, bet, match.id)

        outcome: str | None = None
        if bet.market == "1X2":
            if hg > ag:
                actual = "HOME"
            elif hg == ag:
                actual = "DRAW"
            else:
                actual = "AWAY"
            outcome = "WON" if bet.selection == actual else "LOST"
        elif bet.market.startswith("OU_"):
            line_val = bet.line
            if line_val is None:
                try:
                    line_val = float(bet.market.split("_", 1)[1])
                except ValueError:
                    line_val = 2.5
            total_goals = hg + ag
            if total_goals == line_val:
                outcome = "VOID"
            elif bet.selection == "OVER":
                outcome = "WON" if total_goals > line_val else "LOST"
            elif bet.selection == "UNDER":
                outcome = "WON" if total_goals < line_val else "LOST"
        elif bet.market == "BTTS":
            both_scored = hg > 0 and ag > 0
            if bet.selection == "YES":
                outcome = "WON" if both_scored else "LOST"
            elif bet.selection == "NO":
                outcome = "WON" if not both_scored else "LOST"
        elif bet.market in PLAYER_PROP_MARKET_STAT and bet.player_id is not None:
            stat_key = PLAYER_PROP_MARKET_STAT[bet.market]
            # Live mode downloads player stats after the final whistle: wait until the
            # player's side has its box score instead of voiding the bet.
            bet_player = db.get(Player, bet.player_id)
            stats_query = db.query(PlayerMatchStat.id).filter(
                PlayerMatchStat.match_id == match.id
            )
            if bet_player is not None and bet_player.team_id in (
                match.home_team_id,
                match.away_team_id,
            ):
                stats_query = stats_query.filter(PlayerMatchStat.team_id == bet_player.team_id)
            if stats_query.first() is None:
                if now - _ensure_utc(match.kickoff_utc) < PROP_STATS_GRACE:
                    continue
                outcome = "VOID"  # the box score never arrived: refund instead of waiting forever
            else:
                p_stat = (
                    db.query(PlayerMatchStat)
                    .filter(
                        PlayerMatchStat.match_id == match.id,
                        PlayerMatchStat.player_id == bet.player_id,
                    )
                    .first()
                )
                if p_stat is None or p_stat.minutes_played <= 0 or bet.line is None:
                    outcome = "VOID"
                else:
                    stat_val = player_stat_value(p_stat, stat_key)
                    if stat_val == bet.line:
                        outcome = "VOID"
                    elif bet.selection == "OVER":
                        outcome = "WON" if stat_val > bet.line else "LOST"
                    elif bet.selection == "UNDER":
                        outcome = "WON" if stat_val < bet.line else "LOST"

        if outcome is None:
            continue

        bet.status = outcome
        if outcome == "WON":
            bet.profit_units = bet.stake_units * (bet.odd_taken - 1.0)
        elif outcome == "LOST":
            bet.profit_units = -bet.stake_units
        else:
            bet.profit_units = 0.0
        bet.settled_at = now
        settled_count += 1

    return settled_count


def recalculate_models_and_value_bets(db: Session) -> dict[str, int]:
    """Recompute league strengths, Dixon-Coles predictions, ValueBets, auto-bets & settlement."""
    with _cycle_lock:
        return _recalculate_models_and_value_bets(db)


def _recalculate_models_and_value_bets(db: Session) -> dict[str, int]:
    cfg = get_settings_dict(db)
    rho = cfg["dixon_coles_rho"]
    n0 = cfg["bayesian_prior_n0"]
    kelly_fraction = cfg["kelly_fraction"]
    max_stake_pct = cfg["max_stake_pct"]
    min_ev = cfg["min_ev_threshold"]
    max_ev_cap = cfg["max_ev_cap"]
    model_weight = cfg["model_weight"]
    require_market_edge = cfg["require_market_edge"]
    bankroll_initial = cfg["virtual_bankroll_initial"]
    auto_bet = cfg["auto_paper_bet_enabled"]
    now = datetime.now(timezone.utc)

    leagues = db.query(League).all()
    strengths_by_league: dict[int, dict[str, Any]] = {}
    predictions_by_match: dict[int, ModelPrediction] = {}
    predictions_updated = 0

    for league in leagues:
        strengths = compute_team_strengths(db, league.id, n0=n0)
        strengths_by_league[league.id] = strengths
        league.avg_home_goals = strengths["league_home_avg"]
        league.avg_away_goals = strengths["league_away_avg"]
        league.dixon_coles_rho = rho

        scheduled = (
            db.query(Match)
            .filter(Match.league_id == league.id, Match.status == "SCHEDULED")
            .all()
        )
        for match in scheduled:
            # A match whose status lags behind its kick-off keeps its last pre-match prediction
            # (and gets no picks): nothing learnt after kick-off may enter it.
            if _ensure_utc(match.kickoff_utc) <= now:
                continue
            pred = _upsert_match_prediction(db, match, strengths, rho, now)
            predictions_by_match[match.id] = pred
            predictions_updated += 1

        missing_finished = (
            db.query(Match)
            .outerjoin(ModelPrediction, ModelPrediction.match_id == Match.id)
            .filter(
                Match.league_id == league.id,
                Match.status == "FINISHED",
                ModelPrediction.id.is_(None),
            )
            .order_by(Match.kickoff_utc.asc())
            .all()
        )
        predictions_updated += _backfill_finished_predictions(
            db, missing_finished, league.id, n0, rho
        )

    update_elo_ratings(db)
    db.flush()

    # Safely clear old ValueBet records without breaking PaperBet FK integrity
    db.query(PaperBet).filter(PaperBet.value_bet_id.isnot(None)).update(
        {PaperBet.value_bet_id: None},
        synchronize_session=False,
    )
    db.query(ValueBet).delete(synchronize_session=False)
    db.flush()

    # Only matches that have not kicked off yet: a stale "SCHEDULED" status (provider lag)
    # must never turn pre-match prices into picks once the ball is rolling.
    scheduled_matches = (
        db.query(Match)
        .filter(Match.status == "SCHEDULED", Match.kickoff_utc > now)
        .all()
    )
    scheduled_map = {m.id: m for m in scheduled_matches}
    if not scheduled_map:
        settled = settle_pending_paper_bets(db)
        db.commit()
        return {
            "predictions_updated": predictions_updated,
            "value_bets_created": 0,
            "paper_bets_settled": settled,
        }

    # Ensure predictions map is complete for scheduled matches
    for mid, pred in (
        db.query(ModelPrediction.match_id, ModelPrediction)
        .filter(ModelPrediction.match_id.in_(list(scheduled_map.keys())))
        .all()
    ):
        predictions_by_match.setdefault(mid, pred)

    snapshots = current_snapshots(
        db.query(OddsSnapshot)
        .filter(
            OddsSnapshot.match_id.in_(list(scheduled_map.keys())),
            OddsSnapshot.is_closing_line.is_(False),
        )
        .all()
    )

    # Keep latest snapshot per (match_id, bookmaker, market, selection, line, player_id)
    latest_snaps: dict[tuple[Any, ...], OddsSnapshot] = {}
    for snap in snapshots:
        key = (
            snap.match_id,
            snap.bookmaker,
            snap.market,
            snap.selection,
            snap.line,
            snap.player_id,
        )
        prev = latest_snaps.get(key)
        if prev is None or _ensure_utc(snap.captured_at) >= _ensure_utc(prev.captured_at):
            latest_snaps[key] = snap

    grouped_groups: dict[tuple[int, str, float | None, int | None], list[OddsSnapshot]] = defaultdict(
        list
    )
    player_ids_needed: set[int] = set()
    for snap in latest_snaps.values():
        grouped_groups[(snap.match_id, snap.market, snap.line, snap.player_id)].append(snap)
        if snap.player_id is not None:
            player_ids_needed.add(snap.player_id)

    players_map = (
        {p.id: p for p in db.query(Player).filter(Player.id.in_(list(player_ids_needed))).all()}
        if player_ids_needed
        else {}
    )
    player_history = _load_player_history(
        db, list(player_ids_needed), limit_per_player=MODEL_HISTORY_MATCHES
    )

    created_vbs: list[ValueBet] = []

    def _scan_selections(
        match_id: int,
        player_id: int | None,
        market: str,
        line_val: float | None,
        group_snaps: list[OddsSnapshot],
        expected_sels: tuple[str, ...],
        model_probs: dict[str, float],
        sample_size: int,
    ) -> None:
        """Blend model with the market reference and publish best-price picks inside the EV band."""
        reference_novig, avg_margin = _market_reference_novig(group_snaps, expected_sels)
        for selection, snap in _best_price_by_selection(group_snaps).items():
            raw_prob = model_probs.get(selection)
            if raw_prob is None:
                continue
            p_model = _clamp_prob(raw_prob)
            fair_mkt = reference_novig.get(selection)
            if fair_mkt is not None:
                fair_mkt = _clamp_prob(fair_mkt)
                p_bot = blend_with_market(p_model, fair_mkt, model_weight)
            else:
                p_bot = p_model

            ev_data = evaluate_value(
                prob_bot=p_bot,
                bookie_odd=snap.odd_decimal,
                fair_prob_market=fair_mkt,
                kelly_fraction=kelly_fraction,
                max_stake=max_stake_pct,
                sample_size=sample_size,
                market_margin=avg_margin,
                model_prob=p_model,
            )
            # Above max_ev_cap the "edge" is far more likely a model error or a stale line.
            if not (min_ev <= ev_data["ev"] <= max_ev_cap):
                continue
            # Market confirmation: the price must also beat the reference no-vig fair odd
            # (without a complete reference market there is nothing to confirm against).
            if require_market_edge and (fair_mkt is None or fair_mkt * snap.odd_decimal <= 1.0):
                continue
            vb = ValueBet(
                match_id=match_id,
                player_id=player_id,
                market=market,
                selection=selection,
                line=line_val,
                bookmaker=snap.bookmaker,
                bookie_odd=snap.odd_decimal,
                prob_bot=p_bot,
                fair_odd_bot=ev_data["fair_odd_bot"],
                fair_prob_market_novig=fair_mkt,
                ev=ev_data["ev"],
                edge_vs_bookie=ev_data["edge_vs_bookie"],
                edge_vs_market=ev_data["edge_vs_market"],
                kelly_full=ev_data["kelly_full"],
                suggested_virtual_stake=ev_data["suggested_virtual_stake"] * bankroll_initial,
                confidence_score=ev_data["confidence_score"],
                created_at=now,
            )
            db.add(vb)
            created_vbs.append(vb)

    for (match_id, market, line_val, player_id), group_snaps in grouped_groups.items():
        match = scheduled_map.get(match_id)
        if match is None:
            continue
        strengths = strengths_by_league.get(match.league_id, {"teams": {}, "league_home_avg": 1.45, "league_away_avg": 1.15})

        if player_id is None and market in MATCH_MARKET_EXPECTED_SELECTIONS:
            pred = predictions_by_match.get(match_id)
            if pred is None:
                continue
            expected_sels = MATCH_MARKET_EXPECTED_SELECTIONS[market]

            # A club without league games yet (matchday 1, promoted side) has no sample.
            h_sample = int(strengths.get("teams", {}).get(match.home_team_id, {}).get("sample_size", 0))
            a_sample = int(strengths.get("teams", {}).get(match.away_team_id, {}).get("sample_size", 0))
            sample_size = min(h_sample, a_sample)

            model_probs: dict[str, float] = {}
            for sel in expected_sels:
                raw_prob = _prediction_prob_for_selection(pred, market, sel)
                if raw_prob is not None and NEAR_CERTAIN_PROB < raw_prob < 1.0 - NEAR_CERTAIN_PROB:
                    model_probs[sel] = raw_prob

            _scan_selections(
                match_id, None, market, line_val, group_snaps, expected_sels, model_probs, sample_size
            )

        elif player_id is not None and market in PLAYER_PROP_MARKET_STAT and line_val is not None:
            player = players_map.get(player_id)
            # A player who left the club's roster (or now plays for a third club) can only be a
            # name-matching accident, and one listed as injured or suspended is not expected
            # to play.
            if (
                player is None
                or player.team_id not in (match.home_team_id, match.away_team_id)
                or not player.in_squad
                or player.availability in UNAVAILABLE_STATUSES
            ):
                continue
            stat_key = PLAYER_PROP_MARKET_STAT[market]
            records = player_history.get(player_id, [])
            if not records:
                continue

            opp_factor, venue_factor = compute_player_prop_factors(
                match, player, stat_key, strengths
            )
            prop_pred = predict_player_prop(
                match_records=records,
                stat_key=stat_key,
                lines=[line_val],
                opponent_factor=opp_factor,
                venue_factor=venue_factor,
                prior_n0=n0,
                expected_minutes=expected_minutes_from_records(records),
            )
            line_res = prop_pred["lines"].get(str(float(line_val)))
            if line_res is None:
                continue

            prop_probs: dict[str, float] = {}
            for sel, raw_prob in (("OVER", line_res["prob_over"]), ("UNDER", line_res["prob_under"])):
                # Near-certain model outputs are not priceable picks.
                if NEAR_CERTAIN_PROB < raw_prob < 1.0 - NEAR_CERTAIN_PROB:
                    prop_probs[sel] = raw_prob

            _scan_selections(
                match_id,
                player_id,
                market,
                line_val,
                group_snaps,
                ("OVER", "UNDER"),
                prop_probs,
                int(prop_pred["sample_size"]),
            )

    db.flush()

    if auto_bet and created_vbs:
        existing_keys = {
            (pb.match_id, pb.player_id, pb.market, pb.selection, pb.line)
            for pb in db.query(PaperBet).all()
        }
        for vb in sorted(created_vbs, key=lambda x: x.ev, reverse=True):
            sig = (vb.match_id, vb.player_id, vb.market, vb.selection, vb.line)
            if sig in existing_keys or vb.suggested_virtual_stake <= 0.0:
                continue
            db.add(
                PaperBet(
                    value_bet_id=vb.id,
                    match_id=vb.match_id,
                    player_id=vb.player_id,
                    market=vb.market,
                    selection=vb.selection,
                    line=vb.line,
                    bookmaker=vb.bookmaker,
                    odd_taken=vb.bookie_odd,
                    prob_bot=vb.prob_bot,
                    stake_units=vb.suggested_virtual_stake,
                    status="PENDING",
                    profit_units=0.0,
                    is_auto_bot=True,
                    placed_at=now,
                )
            )
            existing_keys.add(sig)

    settled = settle_pending_paper_bets(db)
    db.commit()
    return {
        "predictions_updated": predictions_updated,
        "value_bets_created": len(created_vbs),
        "paper_bets_settled": settled,
    }


def purge_mock_data(db: Session) -> int:
    """Delete every mock league (and, by cascade, its teams, matches, odds and bets).

    Live mode uses its own SQLite file, so this only matters when that file was pointed at a
    database that also holds the mock seed. Returns the number of mock leagues removed.
    """
    mock_leagues = db.query(League).filter(League.external_id.like("mock_%")).all()
    if not mock_leagues:
        return 0
    league_ids = [lg.id for lg in mock_leagues]
    db.query(League).filter(League.id.in_(league_ids)).delete(synchronize_session=False)
    # Defensive cleanup in case foreign keys were off when rows were written.
    db.query(Team).filter(Team.external_id.like("mock_%")).delete(synchronize_session=False)
    db.query(Match).filter(Match.external_id.like("mock_%")).delete(synchronize_session=False)
    db.query(Player).filter(Player.external_id.like("mock_%")).delete(synchronize_session=False)
    db.commit()
    logger.info("Removed %d mock leagues from the live database.", len(league_ids))
    return len(league_ids)


def run_live_ingestion(db: Session) -> dict[str, Any]:
    """Download fixtures/stats and odds for live mode and return a report for the UI."""
    started = datetime.now(timezone.utc)
    provider = settings.stats_provider
    stats_report = SyncReport(provider=provider)
    try:
        client = build_stats_client(provider)
        try:
            client.sync(db, stats_report)  # type: ignore[attr-defined]
        finally:
            client.close()
    except Exception as exc:
        db.rollback()
        logger.exception("Football stats sync error during bot cycle")
        stats_report.add_error(f"Error inesperado en la ingesta de partidos: {exc}")

    other_sources = (
        db.query(Match.id)
        .filter(
            Match.external_id.isnot(None),
            ~Match.external_id.like(f"{provider}:%"),
            ~Match.external_id.like("mock_%"),
        )
        .first()
    )
    if other_sources is not None:
        stats_report.notes.append(
            "La base live tiene partidos de otro proveedor. Si cambiaste "
            "FOOTBALL_STATS_PROVIDER, borra backend/data/football_quant_live.db para no duplicar."
        )

    odds_report = OddsSyncReport()
    try:
        with OddsApiClient() as odds_client:
            odds_client.sync(db, odds_report)
    except Exception as exc:
        db.rollback()
        logger.exception("Odds API sync error during bot cycle")
        odds_report.add_error(f"Error inesperado en la ingesta de cuotas: {exc}")

    return {
        "started_at": started,
        "finished_at": datetime.now(timezone.utc),
        "season": settings.season_label,
        "stats": stats_report.as_dict(),
        "odds": odds_report.as_dict(),
    }


def get_last_live_sync() -> dict[str, Any] | None:
    return _last_live_sync


def run_bot_cycle(db: Session) -> dict[str, Any]:
    """Execute one full bot cycle: live ingestion (if DATA_MODE=live) + modeling + EV scan."""
    global _last_run_at, _last_live_sync
    with _cycle_lock:
        if settings.is_live:
            _last_live_sync = run_live_ingestion(db)
            mark_closing_lines(db)
            db.commit()

        summary = recalculate_models_and_value_bets(db)
        _last_run_at = datetime.now(timezone.utc)
        return summary


def _scheduled_job() -> None:
    db = SessionLocal()
    try:
        if not settings.is_live:
            # Keep the demo calendar current: once its next round kicks off, rebuild it so no
            # "upcoming" match ever sits in the past. seed_mock imports this module.
            from backend.services.seed_mock import ensure_mock_dataset

            with _cycle_lock:
                reason = ensure_mock_dataset(db)
            if reason is not None:
                logger.info("Demo dataset rebuilt (%s).", reason)
                return
        run_bot_cycle(db)
    except Exception:
        logger.exception("Scheduled Football Quant bot cycle failed")
        db.rollback()
    finally:
        db.close()


def start_scheduler(run_immediately: bool = False) -> None:
    """Start the APScheduler background interval job if not already running.

    In live mode the first cycle runs a few seconds after start-up instead of waiting a
    full interval, so fresh data shows up right away.
    """
    global _scheduler
    with _scheduler_lock:
        if _scheduler is not None and _scheduler.running:
            return
        interval_minutes = max(1, int(settings.BOT_SCAN_INTERVAL_MINUTES))
        sched = BackgroundScheduler(timezone=timezone.utc)
        job_kwargs: dict[str, Any] = {}
        if run_immediately:
            job_kwargs["next_run_time"] = datetime.now(timezone.utc) + timedelta(seconds=5)
        sched.add_job(
            _scheduled_job,
            trigger="interval",
            minutes=interval_minutes,
            id="football_quant_bot_scan",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            **job_kwargs,
        )
        sched.start()
        _scheduler = sched


def stop_scheduler() -> None:
    """Gracefully shut down the APScheduler background job."""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is not None:
            if _scheduler.running:
                _scheduler.shutdown(wait=False)
            _scheduler = None


def get_scheduler_state() -> dict[str, Any]:
    """Return current scheduler running flag, interval, last_run_at, and next_run_at."""
    running = bool(_scheduler is not None and _scheduler.running)
    next_run_at: datetime | None = None
    if running and _scheduler is not None:
        job = _scheduler.get_job("football_quant_bot_scan")
        if job is not None and job.next_run_time is not None:
            next_run_at = _ensure_utc(job.next_run_time)
    return {
        "scheduler_running": running,
        "scan_interval_minutes": max(1, int(settings.BOT_SCAN_INTERVAL_MINUTES)),
        "last_run_at": _last_run_at,
        "next_run_at": next_run_at,
    }


def get_cycle_lock() -> threading.RLock:
    """Return the process-wide reentrant lock guarding bot cycles and settings updates."""
    return _cycle_lock


def get_db_counts(db: Session) -> dict[str, int]:
    """Return aggregate SQLite entity counts for BotStatusOut (season-scoped in live mode)."""
    now = datetime.now(timezone.utc)
    playing = season_team_ids()
    teams_query = db.query(func.count(Team.id))
    players_query = db.query(func.count(Player.id)).filter(Player.in_squad.is_(True))
    if playing is not None:
        teams_query = teams_query.filter(Team.id.in_(playing))
        players_query = players_query.filter(Player.team_id.in_(playing))

    return {
        "leagues_count": int(db.query(func.count(League.id)).scalar() or 0),
        "teams_count": int(teams_query.scalar() or 0),
        "players_count": int(players_query.scalar() or 0),
        "matches_finished": int(
            db.query(func.count(Match.id))
            .filter(Match.status == "FINISHED", *in_season(Match.kickoff_utc))
            .scalar()
            or 0
        ),
        "matches_scheduled": int(
            db.query(func.count(Match.id))
            .filter(
                Match.status == "SCHEDULED",
                Match.kickoff_utc > now,
                *in_season(Match.kickoff_utc),
            )
            .scalar()
            or 0
        ),
        # Same picks the radar lists: matches that have not kicked off yet.
        "active_value_bets": int(
            db.query(func.count(ValueBet.id))
            .join(Match, ValueBet.match_id == Match.id)
            .filter(Match.status == "SCHEDULED", Match.kickoff_utc > now)
            .scalar()
            or 0
        ),
    }
