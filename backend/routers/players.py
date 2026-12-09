"""Players & Discrete Count Player Props Workbench router."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.player_props_engine import (
    compute_empirical_hit_rates,
    predict_player_prop,
)
from backend.database import get_db
from backend.models import League, Match, Player, PlayerMatchStat, Team
from backend.schemas import (
    HitRateBucketOut,
    PlayerBasicOut,
    PlayerCompareOut,
    PlayerDetailOut,
    PlayerHitRatesOut,
    PlayerModelOut,
    PlayerNextMatchOut,
    PlayerPropMatchLog,
    PlayerSeasonTotalsOut,
)
from backend.services.bot_engine import (
    MODEL_HISTORY_MATCHES,
    UNAVAILABLE_STATUSES,
    compute_player_prop_factors,
    compute_team_strengths,
    expected_minutes_from_records,
    get_settings_dict,
    player_stat_record,
    player_stat_value,
)
from backend.services.season import in_season, season_bounds, season_team_ids

router = APIRouter(tags=["players"])

ALLOWED_PROP_METRICS: set[str] = {
    "shots",
    "shots_on_target",
    "goals",
    "assists",
    "fouls_committed",
    "yellow_cards",
    "passes_completed",
    "tackles",
}

POSITION_ORDER = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _finite_or_none(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _build_player_detail(
    db: Session,
    player_id: int,
    metric: str,
    line: float,
    window: int,
) -> PlayerDetailOut:
    if metric not in ALLOWED_PROP_METRICS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported metric {metric!r}. Allowed: {sorted(ALLOWED_PROP_METRICS)}",
        )
    if line < 0.0:
        raise HTTPException(status_code=400, detail="line must be >= 0.0")

    player = db.query(Player).filter(Player.id == player_id).first()
    if player is None:
        raise HTTPException(status_code=404, detail=f"Player {player_id} not found")

    team = db.query(Team).filter(Team.id == player.team_id).first()
    if team is None:
        raise HTTPException(status_code=404, detail="Player team not found")
    league = db.query(League).filter(League.id == team.league_id).first()
    if league is None:
        raise HTTPException(status_code=404, detail="League not found")

    # Only matches he actually played: an unused substitute is not a "miss" (props are void).
    rows = (
        db.query(PlayerMatchStat, Match)
        .join(Match, PlayerMatchStat.match_id == Match.id)
        .filter(
            PlayerMatchStat.player_id == player.id,
            PlayerMatchStat.minutes_played > 0,
            Match.status == "FINISHED",
        )
        .order_by(Match.kickoff_utc.desc(), PlayerMatchStat.id.desc())
        .all()
    )

    opp_ids = {(m.away_team_id if st.is_home else m.home_team_id) for st, m in rows}
    opponents = (
        {t.id: t for t in db.query(Team).filter(Team.id.in_(list(opp_ids))).all()}
        if opp_ids
        else {}
    )

    records: list[dict[str, Any]] = []
    match_logs: list[PlayerPropMatchLog] = []
    season = PlayerSeasonTotalsOut()
    bounds = season_bounds()
    for idx, (st, m) in enumerate(rows):
        opp_id = m.away_team_id if st.is_home else m.home_team_id
        # Same value a bet settles on (cards count yellow + red).
        stat_val = player_stat_value(st, metric)
        # Season totals count this season only; the form history may reach back further.
        if bounds is None or bounds[0] <= _as_utc(m.kickoff_utc) < bounds[1]:
            season.apps += 1
            season.minutes += int(st.minutes_played)
            season.goals += int(st.goals)
            season.assists += int(st.assists)
            season.shots += int(st.shots)
            season.shots_on_target += int(st.shots_on_target)
            season.yellow_cards += int(st.yellow_cards)
            season.red_cards += int(st.red_cards)
        records.append(player_stat_record(st, m.kickoff_utc))
        if idx < window:
            opponent = opponents.get(opp_id)
            match_logs.append(
                PlayerPropMatchLog(
                    match_id=m.id,
                    kickoff_utc=m.kickoff_utc,
                    opponent_name=opponent.name if opponent else "Rival",
                    opponent_short_name=opponent.short_name if opponent else "",
                    is_home=st.is_home,
                    minutes_played=st.minutes_played,
                    value=stat_val,
                    team_goals=m.home_goals if st.is_home else m.away_goals,
                    opponent_goals=m.away_goals if st.is_home else m.home_goals,
                )
            )
    season.team_matches = int(
        db.query(func.count(Match.id))
        .filter(
            Match.status == "FINISHED",
            (Match.home_team_id == team.id) | (Match.away_team_id == team.id),
            *in_season(Match.kickoff_utc),
        )
        .scalar()
        or 0
    )

    cfg = get_settings_dict(db)
    now = datetime.now(timezone.utc)
    next_match = (
        db.query(Match)
        .filter(
            Match.status == "SCHEDULED",
            Match.kickoff_utc > now,
            (Match.home_team_id == team.id) | (Match.away_team_id == team.id),
        )
        .order_by(Match.kickoff_utc.asc())
        .first()
    )
    opp_factor = 1.0
    venue_factor = 1.0
    next_match_out: PlayerNextMatchOut | None = None
    if next_match is not None:
        strengths = compute_team_strengths(db, league.id, n0=cfg["bayesian_prior_n0"])
        opp_factor, venue_factor = compute_player_prop_factors(
            next_match, player, metric, strengths
        )
        is_home = next_match.home_team_id == team.id
        opponent = db.get(Team, next_match.away_team_id if is_home else next_match.home_team_id)
        next_match_out = PlayerNextMatchOut(
            match_id=next_match.id,
            kickoff_utc=next_match.kickoff_utc,
            opponent_name=opponent.name if opponent else "Rival",
            opponent_short_name=opponent.short_name if opponent else "",
            is_home=is_home,
        )

    # Same projection as the radar: last 20 matches played, scaled to the minutes he usually
    # plays. The window only changes the chart and the match log.
    model_records = records[:MODEL_HISTORY_MATCHES]
    expected_minutes = expected_minutes_from_records(model_records)
    prop_out = predict_player_prop(
        match_records=model_records,
        stat_key=metric,
        lines=[line],
        opponent_factor=opp_factor,
        venue_factor=venue_factor,
        prior_n0=cfg["bayesian_prior_n0"],
        expected_minutes=expected_minutes,
    )
    line_res = prop_out["lines"][str(float(line))]

    # Every match played, so "L20 local" really covers his last 20 home games.
    hit_raw = compute_empirical_hit_rates(
        match_records=records,
        stat_key=metric,
        line=line,
    )
    hit_rates = PlayerHitRatesOut(
        l5_all=HitRateBucketOut(**hit_raw["all"]["l5"]),
        l10_all=HitRateBucketOut(**hit_raw["all"]["l10"]),
        l20_all=HitRateBucketOut(**hit_raw["all"]["l20"]),
        l5_home=HitRateBucketOut(**hit_raw["home"]["l5"]),
        l10_home=HitRateBucketOut(**hit_raw["home"]["l10"]),
        l20_home=HitRateBucketOut(**hit_raw["home"]["l20"]),
        l5_away=HitRateBucketOut(**hit_raw["away"]["l5"]),
        l10_away=HitRateBucketOut(**hit_raw["away"]["l10"]),
        l20_away=HitRateBucketOut(**hit_raw["away"]["l20"]),
        current_streak=hit_raw["current_streak"],
    )

    model_out = PlayerModelOut(
        stat_key=metric,
        line=line,
        sample_size=prop_out["sample_size"],
        sample_mean=prop_out["sample_mean"],
        sample_variance=prop_out["sample_variance"],
        mean_adj=prop_out["mean_adj"],
        variance_adj=prop_out["variance_adj"],
        distribution_used=prop_out["distribution_used"],
        prob_over=line_res["prob_over"],
        fair_odd_over=_finite_or_none(line_res["fair_odd_over"]),
        prob_under=line_res["prob_under"],
        fair_odd_under=_finite_or_none(line_res["fair_odd_under"]),
        hit_rates=hit_rates,
        model_matches=len(model_records),
        expected_minutes=expected_minutes,
    )

    return PlayerDetailOut(
        id=player.id,
        name=player.name,
        position=player.position,
        age=player.age,
        photo_url=player.photo_url,
        jersey=player.jersey,
        nationality=player.nationality,
        availability=player.availability,
        status_note=player.status_note,
        in_squad=player.in_squad,
        is_priceable=bool(player.in_squad and player.availability not in UNAVAILABLE_STATUSES),
        team_id=team.id,
        team_name=team.name,
        team_short_name=team.short_name,
        league_id=league.id,
        league_name=league.name,
        metric=metric,
        line=line,
        window=window,
        match_logs=match_logs,
        model=model_out,
        season=season,
        next_match=next_match_out,
    )


@router.get("/players", response_model=list[PlayerBasicOut])
def list_players(
    league_id: int | None = Query(default=None),
    team_id: int | None = Query(default=None),
    position: str | None = Query(default=None),
    search: str | None = Query(default=None),
    include_inactive: bool = Query(
        default=False, description="Include players no longer in their club's squad."
    ),
    db: Session = Depends(get_db),
) -> list[PlayerBasicOut]:
    """List squad players (club, shirt number, availability, league apps and minutes)."""
    query = db.query(Player, Team).join(Team, Player.team_id == Team.id)
    if league_id is not None:
        query = query.filter(Team.league_id == league_id)
    if team_id is not None:
        query = query.filter(Player.team_id == team_id)
    if position:
        query = query.filter(Player.position == position.upper())
    if search:
        query = query.filter(Player.name.ilike(f"%{search.strip()}%"))
    if not include_inactive:
        query = query.filter(Player.in_squad.is_(True))
    playing = season_team_ids()
    if playing is not None:
        query = query.filter(Player.team_id.in_(playing))
    rows = query.all()

    usage: dict[int, tuple[int, int]] = {}
    player_ids = [p.id for p, _ in rows]
    for chunk_start in range(0, len(player_ids), 900):
        chunk = player_ids[chunk_start : chunk_start + 900]
        for pid, apps, minutes in (
            db.query(
                PlayerMatchStat.player_id,
                func.count(PlayerMatchStat.id),
                func.coalesce(func.sum(PlayerMatchStat.minutes_played), 0),
            )
            .join(Match, PlayerMatchStat.match_id == Match.id)
            .filter(
                PlayerMatchStat.player_id.in_(chunk),
                PlayerMatchStat.minutes_played > 0,
                Match.status == "FINISHED",
                *in_season(Match.kickoff_utc),
            )
            .group_by(PlayerMatchStat.player_id)
            .all()
        ):
            usage[int(pid)] = (int(apps), int(minutes))

    rows.sort(
        key=lambda pt: (
            pt[1].name,
            POSITION_ORDER.get(pt[0].position, 9),
            pt[0].jersey if pt[0].jersey is not None else 999,
            pt[0].name,
        )
    )
    out: list[PlayerBasicOut] = []
    for p, t in rows:
        apps, minutes = usage.get(p.id, (0, 0))
        out.append(
            PlayerBasicOut.model_validate(p).model_copy(
                update={
                    "team_name": t.name,
                    "team_short_name": t.short_name,
                    "apps": apps,
                    "minutes": minutes,
                    "is_priceable": bool(
                        p.in_squad and p.availability not in UNAVAILABLE_STATUSES
                    ),
                }
            )
        )
    return out


# Static route MUST be registered before /{player_id}
@router.get("/players/compare", response_model=PlayerCompareOut)
def compare_players(
    p1: int = Query(...),
    p2: int = Query(...),
    metric: str = Query(default="shots"),
    line: float = Query(default=0.5, ge=0.0),
    window: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
) -> PlayerCompareOut:
    """Compare two players head-to-head on a discrete prop metric and line."""
    if not math.isfinite(line):
        raise HTTPException(status_code=422, detail="line must be finite")
    return PlayerCompareOut(
        player1=_build_player_detail(db, p1, metric=metric, line=line, window=window),
        player2=_build_player_detail(db, p2, metric=metric, line=line, window=window),
    )


@router.get("/players/{player_id}", response_model=PlayerDetailOut)
def get_player_detail(
    player_id: int,
    metric: str = Query(default="shots"),
    line: float = Query(default=0.5, ge=0.0),
    window: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
) -> PlayerDetailOut:
    """Return player match logs, empirical hit rates, and Negative Binomial / Poisson model."""
    if not math.isfinite(line):
        raise HTTPException(status_code=422, detail="line must be finite")
    return _build_player_detail(db, player_id, metric=metric, line=line, window=window)
