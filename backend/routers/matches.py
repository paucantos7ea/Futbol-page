"""Fixtures, Dixon-Coles match predictions, odds comparison & match player props router."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from backend.core.math_engine import evaluate_value, remove_vig
from backend.core.player_props_engine import predict_player_prop
from backend.database import get_db
from backend.models import (
    League,
    Match,
    ModelPrediction,
    OddsSnapshot,
    Player,
    PlayerMatchStat,
    Team,
    ValueBet,
)
from backend.routers._helpers import build_match_summary_out, build_value_bet_out
from backend.schemas import (
    BookmakerOddsComparison,
    LeagueOut,
    MatchDetailOut,
    MatchPlayerPropProjection,
    MatchSummaryOut,
    ModelPredictionOut,
    TeamBasicOut,
)
from backend.services.bot_engine import (
    MATCH_MARKET_EXPECTED_SELECTIONS,
    PLAYER_PROP_MARKET_STAT,
    compute_player_prop_factors,
    compute_team_strengths,
    get_settings_dict,
)

router = APIRouter(tags=["matches"])


@router.get("/matches", response_model=list[MatchSummaryOut])
def list_matches(
    league_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[MatchSummaryOut]:
    """List football matches filtered by league, status, and kickoff date window."""
    home_team = aliased(Team)
    away_team = aliased(Team)

    query = (
        db.query(Match, League, home_team, away_team)
        .join(League, Match.league_id == League.id)
        .join(home_team, Match.home_team_id == home_team.id)
        .join(away_team, Match.away_team_id == away_team.id)
    )
    if league_id is not None:
        query = query.filter(Match.league_id == league_id)
    if status:
        query = query.filter(Match.status == status.upper())
    if date_from is not None:
        query = query.filter(Match.kickoff_utc >= date_from)
    if date_to is not None:
        query = query.filter(Match.kickoff_utc <= date_to)

    if status and status.upper() == "FINISHED":
        query = query.order_by(Match.kickoff_utc.desc())
    else:
        query = query.order_by(Match.kickoff_utc.asc())

    rows = query.all()
    if not rows:
        return []

    match_ids = [m.id for m, _, _, _ in rows]
    preds = {
        p.match_id: p
        for p in db.query(ModelPrediction)
        .filter(ModelPrediction.match_id.in_(match_ids))
        .order_by(ModelPrediction.calculated_at.asc())
        .all()
    }
    vbs_by_match: dict[int, list[ValueBet]] = defaultdict(list)
    for vb in db.query(ValueBet).filter(ValueBet.match_id.in_(match_ids)).all():
        vbs_by_match[vb.match_id].append(vb)

    return [
        build_match_summary_out(
            match=m,
            league=lg,
            home_team=ht,
            away_team=at,
            pred=preds.get(m.id),
            match_vbs=vbs_by_match[m.id],
        )
        for m, lg, ht, at in rows
    ]


@router.get("/matches/{match_id}", response_model=MatchDetailOut)
def get_match_detail(
    match_id: int,
    db: Session = Depends(get_db),
) -> MatchDetailOut:
    """Return full match intelligence: Dixon-Coles matrix, odds comparison, and player props."""
    match = db.query(Match).filter(Match.id == match_id).first()
    if match is None:
        raise HTTPException(status_code=404, detail=f"Match {match_id} not found")

    league = db.query(League).filter(League.id == match.league_id).first()
    home_team = db.query(Team).filter(Team.id == match.home_team_id).first()
    away_team = db.query(Team).filter(Team.id == match.away_team_id).first()
    if league is None or home_team is None or away_team is None:
        raise HTTPException(status_code=404, detail="Match relations missing")

    pred = (
        db.query(ModelPrediction)
        .filter(ModelPrediction.match_id == match.id)
        .order_by(ModelPrediction.calculated_at.desc(), ModelPrediction.id.desc())
        .first()
    )

    pred_out = ModelPredictionOut.model_validate(pred) if pred is not None else None
    derived_markets: dict[str, Any] = {}
    if pred is not None:
        derived_markets = {
            "prob_1x": pred.prob_home + pred.prob_draw,
            "prob_x2": pred.prob_draw + pred.prob_away,
            "prob_12": pred.prob_home + pred.prob_away,
            "prob_over_15": pred.prob_over_15,
            "prob_over_25": pred.prob_over_25,
            "prob_under_25": pred.prob_under_25,
            "prob_over_35": pred.prob_over_35,
            "prob_btts_yes": pred.prob_btts_yes,
            "prob_btts_no": pred.prob_btts_no,
            "expected_total_goals": pred.lambda_home + pred.lambda_away,
        }

    # Oldest first so the latest capture (the closing line once the match has started) wins.
    snapshots = (
        db.query(OddsSnapshot)
        .filter(OddsSnapshot.match_id == match.id)
        .order_by(OddsSnapshot.captured_at.asc(), OddsSnapshot.id.asc())
        .all()
    )

    # Deduplicate latest snapshot per (bookmaker, market, line, player_id, selection)
    match_snaps: dict[tuple[str, str, float | None], dict[str, OddsSnapshot]] = defaultdict(dict)
    prop_snaps: dict[tuple[int, str, float], list[OddsSnapshot]] = defaultdict(list)

    for snap in snapshots:
        if snap.player_id is None:
            match_snaps[(snap.bookmaker, snap.market, snap.line)][snap.selection] = snap
        elif snap.line is not None:
            prop_snaps[(snap.player_id, snap.market, snap.line)].append(snap)

    odds_comparison: list[BookmakerOddsComparison] = []
    novig_1x2_acc: dict[str, list[float]] = defaultdict(list)

    for (bookie, market, line_val), sel_map in sorted(
        match_snaps.items(), key=lambda x: (x[0][1], str(x[0][2]), x[0][0])
    ):
        expected = MATCH_MARKET_EXPECTED_SELECTIONS.get(market)
        odds_dict = {sel: s.odd_decimal for sel, s in sel_map.items()}
        fair_dict: dict[str, float] = {}
        vig_pct = 0.0
        if expected and all(sel in sel_map for sel in expected):
            ordered_odds = [sel_map[sel].odd_decimal for sel in expected]
            if all(o > 1.0 for o in ordered_odds):
                vig_res = remove_vig(ordered_odds, method="power")
                vig_pct = float(vig_res["margin"]) * 100.0
                for sel, fp in zip(expected, vig_res["fair_probs"]):
                    fair_dict[sel] = fp
                    if market == "1X2":
                        novig_1x2_acc[sel].append(fp)

        odds_comparison.append(
            BookmakerOddsComparison(
                bookmaker=bookie,
                market=market,
                line=line_val,
                odds=odds_dict,
                fair_probs_novig=fair_dict,
                vig_pct=vig_pct,
            )
        )

    market_novig_1x2: dict[str, float] | None = None
    if all(sel in novig_1x2_acc for sel in ("HOME", "DRAW", "AWAY")):
        market_novig_1x2 = {
            sel: sum(novig_1x2_acc[sel]) / len(novig_1x2_acc[sel])
            for sel in ("HOME", "DRAW", "AWAY")
        }

    # Match value bets
    vbs_rows = (
        db.query(ValueBet, Player)
        .outerjoin(Player, ValueBet.player_id == Player.id)
        .filter(ValueBet.match_id == match.id)
        .order_by(ValueBet.ev.desc())
        .all()
    )
    value_bets_out = [
        build_value_bet_out(vb, match, league, home_team, away_team, player)
        for vb, player in vbs_rows
    ]

    # Pre-match player prop projections. For a match already played only data from before its
    # kickoff is used, so the projection is what the bot could have known at the time.
    cfg = get_settings_dict(db)
    cutoff = match.kickoff_utc if match.status != "SCHEDULED" else None
    strengths = compute_team_strengths(
        db, league.id, n0=cfg["bayesian_prior_n0"], before_dt=cutoff
    )
    player_props_out: list[MatchPlayerPropProjection] = []

    if prop_snaps:
        prop_player_ids = sorted({pid for pid, _, _ in prop_snaps.keys()})
    else:
        # Fallback: the 3 attacking/midfield players per side with most recent shots
        prop_player_ids = []
        for side_team_id in (home_team.id, away_team.id):
            shots_query = (
                db.query(Player.id, func.coalesce(func.sum(PlayerMatchStat.shots), 0))
                .outerjoin(PlayerMatchStat, PlayerMatchStat.player_id == Player.id)
                .filter(Player.team_id == side_team_id, Player.position.in_(["FWD", "MID"]))
                .group_by(Player.id)
                .order_by(func.coalesce(func.sum(PlayerMatchStat.shots), 0).desc(), Player.id.asc())
                .limit(3)
            )
            prop_player_ids.extend(pid for pid, _ in shots_query.all())

    players_map = {
        p.id: p for p in db.query(Player).filter(Player.id.in_(prop_player_ids)).all()
    }
    team_name_map = {home_team.id: home_team.name, away_team.id: away_team.name}

    stat_query = (
        db.query(PlayerMatchStat, Match.kickoff_utc)
        .join(Match, PlayerMatchStat.match_id == Match.id)
        .filter(
            PlayerMatchStat.player_id.in_(prop_player_ids),
            Match.status == "FINISHED",
        )
    )
    if cutoff is not None:
        stat_query = stat_query.filter(Match.kickoff_utc < cutoff)
    stat_rows = stat_query.order_by(Match.kickoff_utc.desc()).all()
    history_by_player: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for st, k_utc in stat_rows:
        if len(history_by_player[st.player_id]) < 20:
            history_by_player[st.player_id].append(
                {
                    "kickoff_utc": k_utc,
                    "is_home": st.is_home,
                    "minutes_played": st.minutes_played,
                    "shots": st.shots,
                    "shots_on_target": st.shots_on_target,
                    "yellow_cards": st.yellow_cards,
                }
            )

    prop_targets: list[tuple[int, str, float, list[OddsSnapshot]]] = []
    if prop_snaps:
        for (pid, mkt, line_val), snaps_list in sorted(prop_snaps.items()):
            if mkt in PLAYER_PROP_MARKET_STAT:
                prop_targets.append((pid, mkt, line_val, snaps_list))
    else:
        for pid in prop_player_ids:
            prop_targets.append((pid, "PLAYER_SHOTS", 1.5, []))

    for pid, mkt, line_val, snaps_list in prop_targets:
        player = players_map.get(pid)
        records = history_by_player.get(pid, [])
        if player is None or not records:
            continue
        stat_key = PLAYER_PROP_MARKET_STAT[mkt]
        opp_factor, venue_factor = compute_player_prop_factors(
            match, player, stat_key, strengths
        )
        proj = predict_player_prop(
            match_records=records,
            stat_key=stat_key,
            lines=[line_val],
            opponent_factor=opp_factor,
            venue_factor=venue_factor,
            prior_n0=cfg["bayesian_prior_n0"],
        )
        line_res = proj["lines"][str(float(line_val))]

        best_bookie: str | None = None
        best_odd: float | None = None
        best_ev: float | None = None
        over_snaps = [s for s in snaps_list if s.selection == "OVER" and s.odd_decimal > 1.0]
        if over_snaps:
            top_snap = max(over_snaps, key=lambda s: s.odd_decimal)
            best_bookie = top_snap.bookmaker
            best_odd = top_snap.odd_decimal
            p_over = line_res["prob_over"]
            if 0.0 < p_over < 1.0:
                best_ev = evaluate_value(
                    prob_bot=p_over,
                    bookie_odd=best_odd,
                    kelly_fraction=cfg["kelly_fraction"],
                    max_stake=cfg["max_stake_pct"],
                    sample_size=int(proj["sample_size"]),
                )["ev"]

        player_props_out.append(
            MatchPlayerPropProjection(
                player_id=player.id,
                player_name=player.name,
                team_id=player.team_id,
                team_name=team_name_map.get(player.team_id, ""),
                position=player.position,
                stat_key=stat_key,
                market=mkt,
                line=line_val,
                distribution_used=proj["distribution_used"],
                mean_adj=proj["mean_adj"],
                variance_adj=proj["variance_adj"],
                prob_over=line_res["prob_over"],
                fair_odd_over=line_res["fair_odd_over"],
                prob_under=line_res["prob_under"],
                fair_odd_under=line_res["fair_odd_under"],
                best_bookmaker=best_bookie,
                best_odd=best_odd,
                ev=best_ev,
            )
        )

    return MatchDetailOut(
        id=match.id,
        external_id=match.external_id,
        league_id=match.league_id,
        matchday=match.matchday,
        kickoff_utc=match.kickoff_utc,
        status=match.status,
        home_goals=match.home_goals,
        away_goals=match.away_goals,
        home_xg=match.home_xg,
        away_xg=match.away_xg,
        home_shots=match.home_shots,
        away_shots=match.away_shots,
        home_shots_on_target=match.home_shots_on_target,
        away_shots_on_target=match.away_shots_on_target,
        home_corners=match.home_corners,
        away_corners=match.away_corners,
        home_yellow_cards=match.home_yellow_cards,
        away_yellow_cards=match.away_yellow_cards,
        league=LeagueOut.model_validate(league),
        home_team=TeamBasicOut.model_validate(home_team),
        away_team=TeamBasicOut.model_validate(away_team),
        prediction=pred_out,
        market_novig_1x2=market_novig_1x2,
        derived_markets=derived_markets,
        odds_comparison=odds_comparison,
        value_bets=value_bets_out,
        player_props=player_props_out,
    )
