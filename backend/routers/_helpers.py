"""Shared ORM-to-schema serialization helpers for FastAPI routers."""

from __future__ import annotations

from typing import Iterable

from backend.models import League, Match, ModelPrediction, Player, Team, ValueBet
from backend.schemas import MatchSummaryOut, TeamBasicOut, ValueBetOut


def build_value_bet_out(
    vb: ValueBet,
    match: Match,
    league: League,
    home_team: Team,
    away_team: Team,
    player: Player | None,
) -> ValueBetOut:
    """Serialize a ValueBet row with match, league, team, and player labels."""
    return ValueBetOut(
        id=vb.id,
        match_id=vb.match_id,
        league_id=match.league_id,
        league_name=league.name,
        home_team_name=home_team.name,
        away_team_name=away_team.name,
        kickoff_utc=match.kickoff_utc,
        player_id=vb.player_id,
        player_name=player.name if player is not None else None,
        is_player_prop=vb.player_id is not None,
        market=vb.market,
        selection=vb.selection,
        line=vb.line,
        bookmaker=vb.bookmaker,
        bookie_odd=vb.bookie_odd,
        prob_bot=vb.prob_bot,
        fair_odd_bot=vb.fair_odd_bot,
        fair_prob_market_novig=vb.fair_prob_market_novig,
        ev=vb.ev,
        edge_vs_bookie=vb.edge_vs_bookie,
        edge_vs_market=vb.edge_vs_market,
        kelly_full=vb.kelly_full,
        suggested_virtual_stake=vb.suggested_virtual_stake,
        confidence_score=vb.confidence_score,
        created_at=vb.created_at,
    )


def build_match_summary_out(
    match: Match,
    league: League,
    home_team: Team,
    away_team: Team,
    pred: ModelPrediction | None,
    match_vbs: Iterable[ValueBet],
) -> MatchSummaryOut:
    """Serialize a Match row into MatchSummaryOut with prediction & EV stats."""
    vbs_list = list(match_vbs)
    return MatchSummaryOut(
        id=match.id,
        league_id=match.league_id,
        league_name=league.name,
        matchday=match.matchday,
        kickoff_utc=match.kickoff_utc,
        status=match.status,
        home_team=TeamBasicOut.model_validate(home_team),
        away_team=TeamBasicOut.model_validate(away_team),
        home_goals=match.home_goals,
        away_goals=match.away_goals,
        home_xg=match.home_xg,
        away_xg=match.away_xg,
        lambda_home=pred.lambda_home if pred is not None else None,
        lambda_away=pred.lambda_away if pred is not None else None,
        prob_home=pred.prob_home if pred is not None else None,
        prob_draw=pred.prob_draw if pred is not None else None,
        prob_away=pred.prob_away if pred is not None else None,
        value_bets_count=len(vbs_list),
        max_ev=max((vb.ev for vb in vbs_list), default=None),
    )
