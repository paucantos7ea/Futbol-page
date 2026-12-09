"""Value Bets Radar router (GET /api/value-bets)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from backend.database import get_db
from backend.models import League, Match, Player, Team, ValueBet
from backend.routers._helpers import build_value_bet_out
from backend.schemas import ValueBetListResponse, ValueBetOut
from backend.services.bot_engine import get_scheduler_state

router = APIRouter(tags=["value-bets"])


@router.get("/value-bets", response_model=ValueBetListResponse)
def list_value_bets(
    league_id: int | None = Query(default=None),
    market: str | None = Query(default=None),
    min_ev: float | None = Query(default=None),
    bookmaker: str | None = Query(default=None),
    only_player_props: bool = Query(default=False),
    market_category: Literal["TEAM_MARKETS", "PLAYER_PROPS"] | None = Query(default=None),
    sort_by: Literal["ev", "confidence", "kickoff", "kelly"] = Query(default="ev"),
    db: Session = Depends(get_db),
) -> ValueBetListResponse:
    """Return filtered EV+ opportunities sorted by EV, confidence, kickoff, or Kelly.

    Only fixtures that have not kicked off yet are listed: a pick on a match already under way
    (until the next bot cycle clears it) could not be paper-bet anyway.
    """
    home_team = aliased(Team)
    away_team = aliased(Team)
    now = datetime.now(timezone.utc)

    query = (
        db.query(ValueBet, Match, League, home_team, away_team, Player)
        .join(Match, ValueBet.match_id == Match.id)
        .join(League, Match.league_id == League.id)
        .join(home_team, Match.home_team_id == home_team.id)
        .join(away_team, Match.away_team_id == away_team.id)
        .outerjoin(Player, ValueBet.player_id == Player.id)
        .filter(Match.status == "SCHEDULED", Match.kickoff_utc > now)
    )

    if league_id is not None:
        query = query.filter(Match.league_id == league_id)
    if market:
        query = query.filter(ValueBet.market == market)
    if min_ev is not None:
        query = query.filter(ValueBet.ev >= min_ev)
    if bookmaker:
        query = query.filter(ValueBet.bookmaker == bookmaker)
    if only_player_props or market_category == "PLAYER_PROPS":
        query = query.filter(ValueBet.player_id.isnot(None))
    elif market_category == "TEAM_MARKETS":
        query = query.filter(ValueBet.player_id.is_(None))

    if sort_by == "confidence":
        query = query.order_by(ValueBet.confidence_score.desc(), ValueBet.ev.desc())
    elif sort_by == "kickoff":
        query = query.order_by(Match.kickoff_utc.asc(), ValueBet.ev.desc())
    elif sort_by == "kelly":
        query = query.order_by(ValueBet.kelly_full.desc(), ValueBet.ev.desc())
    else:
        query = query.order_by(ValueBet.ev.desc(), ValueBet.confidence_score.desc())

    rows = query.all()
    items: list[ValueBetOut] = [
        build_value_bet_out(vb, match, league, h_team, a_team, player)
        for vb, match, league, h_team, a_team, player in rows
    ]

    total = len(items)
    avg_ev = (sum(i.ev for i in items) / total) if total > 0 else 0.0
    max_edge = max((i.edge_vs_bookie for i in items), default=0.0)
    sched_state = get_scheduler_state()
    # After a restart the scheduler has not run yet: the stored picks still carry their time.
    last_run_at = sched_state["last_run_at"] or db.query(func.max(ValueBet.created_at)).scalar()

    bookmakers = sorted(
        {
            row[0]
            for row in db.query(ValueBet.bookmaker)
            .join(Match, ValueBet.match_id == Match.id)
            .filter(Match.status == "SCHEDULED", Match.kickoff_utc > now)
            .distinct()
            .all()
            if row[0]
        }
    )

    return ValueBetListResponse(
        items=items,
        total=total,
        avg_ev=avg_ev,
        max_edge=max_edge,
        last_run_at=last_run_at,
        bookmakers=bookmakers,
    )
