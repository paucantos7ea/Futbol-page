"""Fixtures, Dixon-Coles match predictions, odds comparison & match player props router."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from backend.core.math_engine import remove_vig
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
    MatchMarketCardOut,
    MatchPlayerPropProjection,
    MatchSummaryOut,
    ModelPredictionOut,
    TeamBasicOut,
)
from backend.services.bot_engine import (
    MATCH_MARKET_EXPECTED_SELECTIONS,
    MODEL_HISTORY_MATCHES,
    NEAR_CERTAIN_PROB,
    PLAYER_PROP_MARKET_STAT,
    SHARP_BOOKMAKERS,
    UNAVAILABLE_STATUSES,
    best_price_by_selection,
    blended_probability,
    compute_player_prop_factors,
    current_snapshots,
    compute_team_strengths,
    expected_minutes_from_records,
    get_settings_dict,
    market_reference_novig,
    player_stat_record,
    prediction_prob_for_selection,
)
from backend.services.season import in_season

router = APIRouter(tags=["matches"])

# Match markets shown as cards on the match page (market, line).
MARKET_CARD_SPECS: tuple[tuple[str, float | None], ...] = (
    ("1X2", None),
    ("OU_1.5", 1.5),
    ("OU_2.5", 2.5),
    ("OU_3.5", 3.5),
    ("BTTS", None),
)


def _finite_or_none(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _as_utc(value: datetime) -> datetime:
    """A query datetime in UTC (naive values are read as UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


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
    # Kick-offs are stored in UTC and SQLite compares them as text: normalise any offset.
    if date_from is not None:
        query = query.filter(Match.kickoff_utc >= _as_utc(date_from))
    if date_to is not None:
        query = query.filter(Match.kickoff_utc <= _as_utc(date_to))
    if date_from is None and date_to is None:
        # Live databases keep earlier seasons: by default list this one (matchdays restart).
        query = query.filter(*in_season(Match.kickoff_utc))

    if status and status.upper() == "FINISHED":
        query = query.order_by(Match.kickoff_utc.desc())
    else:
        query = query.order_by(Match.kickoff_utc.asc())

    rows = query.all()
    if not rows:
        return []

    now = datetime.now(timezone.utc)
    match_ids = [m.id for m, _, _, _ in rows]
    preds = {
        p.match_id: p
        for p in db.query(ModelPrediction)
        .filter(ModelPrediction.match_id.in_(match_ids))
        .order_by(ModelPrediction.calculated_at.asc(), ModelPrediction.id.asc())
        .all()
    }
    vbs_by_match: dict[int, list[ValueBet]] = defaultdict(list)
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

    # Prices of the latest capture before kick-off, as the radar reads them (the closing line
    # once the match has started); oldest first so the latest price per key wins below.
    now = datetime.now(timezone.utc)
    kickoff_utc = _as_utc(match.kickoff_utc)
    started = match.status != "SCHEDULED" or kickoff_utc <= now
    snapshots = current_snapshots(
        [
            snap
            for snap in db.query(OddsSnapshot)
            .filter(OddsSnapshot.match_id == match.id)
            .order_by(OddsSnapshot.captured_at.asc(), OddsSnapshot.id.asc())
            .all()
            if _as_utc(snap.captured_at) <= kickoff_utc or not started
        ]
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

    cfg = get_settings_dict(db)

    # Match markets priced like the radar: model, market reference, Prob. Bot and best price
    # (latest price per bookmaker, i.e. the closing line once the match has kicked off).
    market_cards: list[MatchMarketCardOut] = []
    if pred is not None:
        latest_by_market: dict[str, list[OddsSnapshot]] = defaultdict(list)
        for (_bookie, market, _line), sel_map in match_snaps.items():
            latest_by_market[market].extend(sel_map.values())
        for market, line_val in MARKET_CARD_SPECS:
            selections = MATCH_MARKET_EXPECTED_SELECTIONS[market]
            market_snaps = [s for s in latest_by_market.get(market, []) if s.odd_decimal > 1.0]
            reference: dict[str, float] = {}
            if market_snaps:
                reference, _ = market_reference_novig(market_snaps, selections)
            best_prices = best_price_by_selection(market_snaps)
            for sel in selections:
                p_model = prediction_prob_for_selection(pred, market, sel)
                if p_model is None:
                    continue
                fair_market = reference.get(sel)
                near_certain = (
                    p_model <= NEAR_CERTAIN_PROB or p_model >= 1.0 - NEAR_CERTAIN_PROB
                )
                prob_bot = blended_probability(p_model, fair_market, cfg["model_weight"])
                best = None if near_certain else best_prices.get(sel)
                market_cards.append(
                    MatchMarketCardOut(
                        market=market,
                        selection=sel,
                        line=line_val,
                        prob_model=p_model,
                        fair_odd_model=(1.0 / p_model) if p_model > 0.0 else None,
                        fair_prob_market=fair_market,
                        prob_bot=prob_bot,
                        best_odd=best.odd_decimal if best is not None else None,
                        best_bookmaker=best.bookmaker if best is not None else None,
                        ev=(prob_bot * best.odd_decimal - 1.0) if best is not None else None,
                    )
                )
        # Nobody prices double chance here. Each option is the sum of two 1X2 outcomes, and the
        # blend is linear, so its Prob. Bot is the sum of their Prob. Bot (same for the market).
        one_x_two = {card.selection: card for card in market_cards if card.market == "1X2"}
        for sel, parts in (("1X", ("HOME", "DRAW")), ("X2", ("DRAW", "AWAY")), ("12", ("HOME", "AWAY"))):
            if not all(part in one_x_two for part in parts):
                continue
            p_model = sum(one_x_two[part].prob_model for part in parts)
            fair_parts = [one_x_two[part].fair_prob_market for part in parts]
            fair_market = (
                sum(f for f in fair_parts if f is not None)
                if all(f is not None for f in fair_parts)
                else None
            )
            market_cards.append(
                MatchMarketCardOut(
                    market="DOUBLE_CHANCE",
                    selection=sel,
                    prob_model=p_model,
                    fair_odd_model=(1.0 / p_model) if p_model > 0.0 else None,
                    fair_prob_market=fair_market,
                    prob_bot=sum(one_x_two[part].prob_bot for part in parts),
                )
            )

    # Same market reference as the radar: Pinnacle's no-vig line, else the consensus.
    market_novig_1x2: dict[str, float] | None = None
    snaps_1x2 = [
        s
        for (_bookie, market, _line), sel_map in match_snaps.items()
        if market == "1X2"
        for s in sel_map.values()
        if s.odd_decimal > 1.0
    ]
    if snaps_1x2:
        ref_1x2, _ = market_reference_novig(snaps_1x2, ("HOME", "DRAW", "AWAY"))
        if ref_1x2:
            market_novig_1x2 = ref_1x2

    # Match value bets (only while pre-match)
    vbs_rows = (
        (
            db.query(ValueBet, Player)
            .outerjoin(Player, ValueBet.player_id == Player.id)
            .filter(ValueBet.match_id == match.id)
            .order_by(ValueBet.ev.desc())
            .all()
        )
        if not started
        else []
    )
    value_bets_out = [
        build_value_bet_out(vb, match, league, home_team, away_team, player)
        for vb, player in vbs_rows
    ]

    # Pre-match player prop projections. For a match already played only data from before its
    # kickoff is used, so the projection is what the bot could have known at the time.
    cutoff = match.kickoff_utc if started else None
    strengths = compute_team_strengths(
        db, league.id, n0=cfg["bayesian_prior_n0"], before_dt=cutoff
    )
    player_props_out: list[MatchPlayerPropProjection] = []

    if prop_snaps:
        prop_player_ids = sorted({pid for pid, _, _ in prop_snaps.keys()})
    else:
        # No prop prices: project the 3 forwards/midfielders per side who shot the most. Before
        # kick-off only fit squad members count; for a match already played, only what was known
        # at its kick-off (the side he played for, shots from earlier matches).
        prop_player_ids = []
        for side_team_id in (home_team.id, away_team.id):
            total_shots = func.coalesce(func.sum(PlayerMatchStat.shots), 0)
            shots_query = (
                db.query(Player.id, total_shots)
                .join(PlayerMatchStat, PlayerMatchStat.player_id == Player.id)
                .join(Match, PlayerMatchStat.match_id == Match.id)
                .filter(
                    Player.position.in_(["FWD", "MID"]),
                    PlayerMatchStat.minutes_played > 0,
                    Match.status == "FINISHED",
                )
            )
            if cutoff is None:
                shots_query = shots_query.filter(
                    Player.team_id == side_team_id,
                    Player.in_squad.is_(True),
                    Player.availability.notin_(sorted(UNAVAILABLE_STATUSES)),
                    *in_season(Match.kickoff_utc),
                )
            else:
                shots_query = shots_query.filter(
                    Player.team_id == side_team_id,
                    PlayerMatchStat.team_id == side_team_id,
                    Match.kickoff_utc < cutoff,
                )
            shots_query = (
                shots_query.group_by(Player.id)
                .order_by(total_shots.desc(), Player.id.asc())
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
            PlayerMatchStat.minutes_played > 0,
            Match.status == "FINISHED",
        )
    )
    if cutoff is not None:
        stat_query = stat_query.filter(Match.kickoff_utc < cutoff)
    stat_rows = stat_query.order_by(Match.kickoff_utc.desc(), PlayerMatchStat.id.desc()).all()
    history_by_player: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for st, k_utc in stat_rows:
        if len(history_by_player[st.player_id]) < MODEL_HISTORY_MATCHES:
            history_by_player[st.player_id].append(player_stat_record(st, k_utc))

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
        # The radar's guards: a bookmaker line for a player of another club is a name-matching
        # accident, and before kick-off nobody out of the squad, injured or suspended is priced.
        if player.team_id not in team_name_map:
            continue
        if match.status == "SCHEDULED" and (
            not player.in_squad or player.availability in UNAVAILABLE_STATUSES
        ):
            continue
        stat_key = PLAYER_PROP_MARKET_STAT[mkt]
        opp_factor, venue_factor = compute_player_prop_factors(
            match, player, stat_key, strengths
        )
        expected_minutes = expected_minutes_from_records(records)
        proj = predict_player_prop(
            match_records=records,
            stat_key=stat_key,
            lines=[line_val],
            opponent_factor=opp_factor,
            venue_factor=venue_factor,
            prior_n0=cfg["bayesian_prior_n0"],
            expected_minutes=expected_minutes,
        )
        line_res = proj["lines"][str(float(line_val))]

        best_bookie: str | None = None
        best_odd: float | None = None
        best_ev: float | None = None
        prob_bot_over: float | None = None
        prob_source = "model"
        # Latest price per bookmaker and selection (the closing line once it kicked off).
        latest: dict[tuple[str, str], OddsSnapshot] = {}
        for snap in snaps_list:
            latest[(snap.bookmaker, snap.selection)] = snap
        current = list(latest.values())
        # Same best price (and tie-break) as the radar.
        top_snap = best_price_by_selection(current).get("OVER")
        if top_snap is not None:
            best_bookie = top_snap.bookmaker
            best_odd = top_snap.odd_decimal
            p_over = line_res["prob_over"]
            # Like the radar, a near-certain model output is not a priceable pick.
            if NEAR_CERTAIN_PROB < p_over < 1.0 - NEAR_CERTAIN_PROB:
                reference, _ = market_reference_novig(current, ("OVER", "UNDER"))
                fair_over = reference.get("OVER")
                prob_bot_over = blended_probability(p_over, fair_over, cfg["model_weight"])
                prob_source = "blend" if fair_over is not None else "model"
                best_ev = prob_bot_over * best_odd - 1.0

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
                fair_odd_over=_finite_or_none(line_res["fair_odd_over"]),
                prob_under=line_res["prob_under"],
                fair_odd_under=_finite_or_none(line_res["fair_odd_under"]),
                best_bookmaker=best_bookie,
                best_odd=best_odd,
                ev=best_ev,
                prob_bot_over=prob_bot_over,
                prob_source=prob_source,
                availability=player.availability,
                status_note=player.status_note,
                expected_minutes=expected_minutes,
                model_matches=len(records),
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
        market_cards=market_cards,
        odds_comparison=odds_comparison,
        value_bets=value_bets_out,
        player_props=player_props_out,
    )
