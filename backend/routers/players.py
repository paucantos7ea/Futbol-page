"""Players & Discrete Count Player Props Workbench router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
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
    PlayerPropMatchLog,
)
from backend.services.bot_engine import compute_player_prop_factors, compute_team_strengths, get_settings_dict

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

    rows = (
        db.query(PlayerMatchStat, Match)
        .join(Match, PlayerMatchStat.match_id == Match.id)
        .filter(
            PlayerMatchStat.player_id == player.id,
            Match.status == "FINISHED",
        )
        .order_by(Match.kickoff_utc.desc(), PlayerMatchStat.id.desc())
        .limit(max(20, window))
        .all()
    )

    opp_ids = {
        (m.away_team_id if st.is_home else m.home_team_id)
        for st, m in rows
    }
    opp_names = (
        {t.id: t.name for t in db.query(Team).filter(Team.id.in_(list(opp_ids))).all()}
        if opp_ids
        else {}
    )

    records: list[dict[str, Any]] = []
    match_logs: list[PlayerPropMatchLog] = []
    for idx, (st, m) in enumerate(rows):
        opp_id = m.away_team_id if st.is_home else m.home_team_id
        stat_val = int(getattr(st, metric))
        records.append(
            {
                "match_id": m.id,
                "kickoff_utc": m.kickoff_utc,
                "is_home": st.is_home,
                "minutes_played": st.minutes_played,
                metric: stat_val,
            }
        )
        if idx < window:
            match_logs.append(
                PlayerPropMatchLog(
                    match_id=m.id,
                    kickoff_utc=m.kickoff_utc,
                    opponent_name=opp_names.get(opp_id, "Opponent"),
                    is_home=st.is_home,
                    minutes_played=st.minutes_played,
                    value=stat_val,
                )
            )

    cfg = get_settings_dict(db)
    next_match = (
        db.query(Match)
        .filter(
            Match.status == "SCHEDULED",
            (Match.home_team_id == team.id) | (Match.away_team_id == team.id),
        )
        .order_by(Match.kickoff_utc.asc())
        .first()
    )
    opp_factor = 1.0
    venue_factor = 1.0
    if next_match is not None:
        strengths = compute_team_strengths(db, league.id, n0=cfg["bayesian_prior_n0"])
        opp_factor, venue_factor = compute_player_prop_factors(
            next_match, player, metric, strengths
        )

    # Use up to `window` records for model projection (minimum 20 if window > 20)
    model_records = records[: max(1, window)]
    prop_out = predict_player_prop(
        match_records=model_records,
        stat_key=metric,
        lines=[line],
        opponent_factor=opp_factor,
        venue_factor=venue_factor,
        prior_n0=cfg["bayesian_prior_n0"],
    )
    line_res = prop_out["lines"][str(float(line))]

    hit_raw = compute_empirical_hit_rates(
        match_records=records[:20],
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
        fair_odd_over=line_res["fair_odd_over"],
        prob_under=line_res["prob_under"],
        fair_odd_under=line_res["fair_odd_under"],
        hit_rates=hit_rates,
    )

    return PlayerDetailOut(
        id=player.id,
        name=player.name,
        position=player.position,
        age=player.age,
        photo_url=player.photo_url,
        team_id=team.id,
        team_name=team.name,
        league_id=league.id,
        league_name=league.name,
        metric=metric,
        line=line,
        window=window,
        match_logs=match_logs,
        model=model_out,
    )


@router.get("/players", response_model=list[PlayerBasicOut])
def list_players(
    league_id: int | None = Query(default=None),
    team_id: int | None = Query(default=None),
    position: str | None = Query(default=None),
    search: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[PlayerBasicOut]:
    """List football squad players filtered by league, team, position, or name search."""
    query = db.query(Player).join(Team, Player.team_id == Team.id)
    if league_id is not None:
        query = query.filter(Team.league_id == league_id)
    if team_id is not None:
        query = query.filter(Player.team_id == team_id)
    if position:
        query = query.filter(Player.position == position.upper())
    if search:
        query = query.filter(Player.name.ilike(f"%{search.strip()}%"))

    players = query.order_by(Player.team_id.asc(), Player.id.asc()).all()
    return [PlayerBasicOut.model_validate(p) for p in players]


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
    return _build_player_detail(db, player_id, metric=metric, line=line, window=window)
