"""Leagues & Team Analytics router (/api/leagues, /api/teams, /api/teams/{team_id})."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import League, Match, ModelPrediction, Team, ValueBet
from backend.routers._helpers import build_match_summary_out
from backend.schemas import LeagueOut, MatchSummaryOut, TeamAnalyticsOut, TeamDetailOut
from backend.services.bot_engine import compute_team_strengths, get_settings_dict
from backend.services.season import in_season, season_team_ids

router = APIRouter(tags=["teams"])


def _compute_team_analytics_rows(
    db: Session,
    leagues: list[League],
    teams: list[Team],
    n0: float,
) -> list[TeamAnalyticsOut]:
    league_map = {lg.id: lg for lg in leagues}
    strengths_by_league: dict[int, dict[str, Any]] = {
        lg.id: compute_team_strengths(db, lg.id, n0=n0) for lg in leagues
    }

    team_ids = [t.id for t in teams]
    finished_matches = (
        db.query(Match)
        .filter(
            Match.status == "FINISHED",
            (Match.home_team_id.in_(team_ids)) | (Match.away_team_id.in_(team_ids)),
            *in_season(Match.kickoff_utc),
        )
        .all()
        if team_ids
        else []
    )

    stats: dict[int, dict[str, float | int]] = {
        t.id: {
            "played": 0,
            "wins": 0,
            "draws": 0,
            "losses": 0,
            "points": 0,
            "gf_home": 0,
            "ga_home": 0,
            "gf_away": 0,
            "ga_away": 0,
            "over25": 0,
            "btts": 0,
            "corners_sum": 0.0,
            "corners_cnt": 0,
            "yc_sum": 0.0,
            "yc_cnt": 0,
        }
        for t in teams
    }

    for m in finished_matches:
        hg = int(m.home_goals or 0)
        ag = int(m.away_goals or 0)
        is_over25 = 1 if (hg + ag) > 2 else 0
        is_btts = 1 if (hg > 0 and ag > 0) else 0

        if m.home_team_id in stats:
            s = stats[m.home_team_id]
            s["played"] += 1
            s["gf_home"] += hg
            s["ga_home"] += ag
            s["over25"] += is_over25
            s["btts"] += is_btts
            if m.home_corners is not None:
                s["corners_sum"] += float(m.home_corners)
                s["corners_cnt"] += 1
            if m.home_yellow_cards is not None:
                s["yc_sum"] += float(m.home_yellow_cards)
                s["yc_cnt"] += 1
            if hg > ag:
                s["wins"] += 1
                s["points"] += 3
            elif hg == ag:
                s["draws"] += 1
                s["points"] += 1
            else:
                s["losses"] += 1

        if m.away_team_id in stats:
            s = stats[m.away_team_id]
            s["played"] += 1
            s["gf_away"] += ag
            s["ga_away"] += hg
            s["over25"] += is_over25
            s["btts"] += is_btts
            if m.away_corners is not None:
                s["corners_sum"] += float(m.away_corners)
                s["corners_cnt"] += 1
            if m.away_yellow_cards is not None:
                s["yc_sum"] += float(m.away_yellow_cards)
                s["yc_cnt"] += 1
            if ag > hg:
                s["wins"] += 1
                s["points"] += 3
            elif ag == hg:
                s["draws"] += 1
                s["points"] += 1
            else:
                s["losses"] += 1

    rows: list[TeamAnalyticsOut] = []
    for team in teams:
        lg = league_map[team.league_id]
        st = stats[team.id]
        played = int(st["played"])
        t_rating = strengths_by_league[team.league_id]["teams"].get(team.id, {})
        rows.append(
            TeamAnalyticsOut(
                id=team.id,
                league_id=team.league_id,
                league_name=lg.name,
                name=team.name,
                short_name=team.short_name,
                crest_url=team.crest_url,
                elo_rating=team.elo_rating,
                played=played,
                wins=int(st["wins"]),
                draws=int(st["draws"]),
                losses=int(st["losses"]),
                points=int(st["points"]),
                gf_home=int(st["gf_home"]),
                ga_home=int(st["ga_home"]),
                gf_away=int(st["gf_away"]),
                ga_away=int(st["ga_away"]),
                smoothed_attack_home=float(t_rating.get("attack_home", lg.avg_home_goals)),
                smoothed_defense_home=float(t_rating.get("defense_home", lg.avg_away_goals)),
                smoothed_attack_away=float(t_rating.get("attack_away", lg.avg_away_goals)),
                smoothed_defense_away=float(t_rating.get("defense_away", lg.avg_home_goals)),
                over_25_pct=(float(st["over25"]) / played * 100.0) if played > 0 else 0.0,
                btts_pct=(float(st["btts"]) / played * 100.0) if played > 0 else 0.0,
                avg_corners=(
                    float(st["corners_sum"]) / int(st["corners_cnt"])
                    if int(st["corners_cnt"]) > 0
                    else None
                ),
                avg_yellow_cards=(
                    float(st["yc_sum"]) / int(st["yc_cnt"])
                    if int(st["yc_cnt"]) > 0
                    else None
                ),
            )
        )

    rows.sort(
        key=lambda r: (
            r.league_id,
            -r.points,
            -((r.gf_home + r.gf_away) - (r.ga_home + r.ga_away)),
            -(r.gf_home + r.gf_away),
            r.name,
        )
    )
    rank_in_league: dict[int, int] = defaultdict(int)
    for row in rows:
        rank_in_league[row.league_id] += 1
        row.rank = rank_in_league[row.league_id]
    return rows


@router.get("/leagues", response_model=list[LeagueOut])
def list_leagues(db: Session = Depends(get_db)) -> list[LeagueOut]:
    """Return all football competitions tracked in SQLite."""
    leagues = db.query(League).order_by(League.id.asc()).all()
    return [LeagueOut.model_validate(lg) for lg in leagues]


@router.get("/teams", response_model=list[TeamAnalyticsOut])
def list_teams(
    league_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[TeamAnalyticsOut]:
    """Return standings, Poisson Home/Away attack & defense ratings, and market tendencies."""
    cfg = get_settings_dict(db)
    lg_query = db.query(League)
    team_query = db.query(Team)
    if league_id is not None:
        lg_query = lg_query.filter(League.id == league_id)
        team_query = team_query.filter(Team.league_id == league_id)

    playing = season_team_ids()
    if playing is not None:
        team_query = team_query.filter(Team.id.in_(playing))
    leagues = lg_query.order_by(League.id.asc()).all()
    teams = team_query.order_by(Team.id.asc()).all()
    if not teams:
        return []
    return _compute_team_analytics_rows(db, leagues, teams, n0=cfg["bayesian_prior_n0"])


@router.get("/teams/{team_id}", response_model=TeamDetailOut)
def get_team_detail(
    team_id: int,
    db: Session = Depends(get_db),
) -> TeamDetailOut:
    """Return detailed team analytics plus recent and upcoming fixtures."""
    team = db.query(Team).filter(Team.id == team_id).first()
    if team is None:
        raise HTTPException(status_code=404, detail=f"Team {team_id} not found")
    league = db.query(League).filter(League.id == team.league_id).first()
    if league is None:
        raise HTTPException(status_code=404, detail="League not found")

    cfg = get_settings_dict(db)
    league_teams = db.query(Team).filter(Team.league_id == team.league_id).all()
    # The whole league (this season's clubs) is computed so the club's rank is its table
    # position; a club without fixtures this season is ranked among them all the same.
    playing = season_team_ids()
    table_teams = league_teams
    if playing is not None:
        playing_ids = set(db.scalars(playing).all())
        table_teams = [t for t in league_teams if t.id in playing_ids or t.id == team.id]
    analytics = next(
        row
        for row in _compute_team_analytics_rows(
            db, [league], table_teams, n0=cfg["bayesian_prior_n0"]
        )
        if row.id == team.id
    )

    involves_team = (Match.home_team_id == team_id) | (Match.away_team_id == team_id)
    finished_raw = (
        db.query(Match)
        .filter(involves_team, Match.status == "FINISHED", *in_season(Match.kickoff_utc))
        .order_by(Match.kickoff_utc.desc())
        .limit(10)
        .all()
    )
    upcoming_raw = (
        db.query(Match)
        .filter(
            involves_team,
            Match.status.in_(("SCHEDULED", "LIVE")),
            *in_season(Match.kickoff_utc),
        )
        .order_by(Match.kickoff_utc.asc())
        .limit(5)
        .all()
    )
    recent_raw = finished_raw + upcoming_raw

    now = datetime.now(timezone.utc)
    all_league_teams = {t.id: t for t in league_teams}
    match_ids = [m.id for m in recent_raw]
    # Oldest first so the latest prediction of each match wins.
    preds = {
        p.match_id: p
        for p in db.query(ModelPrediction)
        .filter(ModelPrediction.match_id.in_(match_ids))
        .order_by(ModelPrediction.calculated_at.asc(), ModelPrediction.id.asc())
        .all()
    } if match_ids else {}
    vbs_by_match: dict[int, list[ValueBet]] = defaultdict(list)
    if match_ids:
        for vb in (
            db.query(ValueBet)
            .join(Match, ValueBet.match_id == Match.id)
            .filter(
                ValueBet.match_id.in_(match_ids),
                Match.status == "SCHEDULED",
                Match.kickoff_utc > now,
            )
            .all()
        ):
            vbs_by_match[vb.match_id].append(vb)

    def summary(m: Match) -> MatchSummaryOut:
        return build_match_summary_out(
            match=m,
            league=league,
            home_team=all_league_teams[m.home_team_id],
            away_team=all_league_teams[m.away_team_id],
            pred=preds.get(m.id),
            match_vbs=vbs_by_match[m.id],
        )

    return TeamDetailOut(
        **analytics.model_dump(),
        recent_matches=[summary(m) for m in finished_raw],
        upcoming_matches=[summary(m) for m in upcoming_raw],
    )
