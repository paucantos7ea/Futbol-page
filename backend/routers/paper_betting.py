"""Paper Betting & Backtesting Metrics router."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, aliased

from backend.core.backtesting_metrics import (
    compute_avg_clv,
    compute_brier_score,
    compute_hit_rate,
    compute_log_loss,
    compute_max_drawdown,
    compute_roi_yield,
)
from backend.core.math_engine import evaluate_value
from backend.database import get_db
from backend.models import League, Match, ModelPrediction, PaperBet, Player, Team, ValueBet
from backend.schemas import (
    EquityPointOut,
    MarketPerformanceOut,
    PaperBetCreate,
    PaperBetMetricsOut,
    PaperBetOut,
)
from backend.services.bot_engine import PLAYER_PROP_MARKET_STAT, get_settings_dict

router = APIRouter(tags=["paper-betting"])


def _market_category(market: str) -> str:
    if market == "1X2":
        return "1X2"
    if market.startswith("OU_"):
        return "Totals"
    if market == "BTTS":
        return "BTTS"
    return "Player Props"


def _serialize_paper_bet(
    bet: PaperBet,
    match: Match,
    league: League,
    home_team: Team,
    away_team: Team,
    player: Player | None,
) -> PaperBetOut:
    clv_pct: float | None = None
    if bet.closing_odd is not None and bet.closing_odd > 1.0:
        clv_pct = ((bet.odd_taken / bet.closing_odd) - 1.0) * 100.0
    return PaperBetOut(
        id=bet.id,
        value_bet_id=bet.value_bet_id,
        match_id=bet.match_id,
        match_label=f"{home_team.short_name} vs {away_team.short_name}",
        league_name=league.name,
        player_id=bet.player_id,
        player_name=player.name if player is not None else None,
        market=bet.market,
        selection=bet.selection,
        line=bet.line,
        bookmaker=bet.bookmaker,
        odd_taken=bet.odd_taken,
        closing_odd=bet.closing_odd,
        clv=clv_pct,
        prob_bot=bet.prob_bot,
        stake_units=bet.stake_units,
        status=bet.status,
        profit_units=bet.profit_units,
        is_auto_bot=bet.is_auto_bot,
        placed_at=bet.placed_at,
        settled_at=bet.settled_at,
    )


# Static route MUST be registered before /{bet_id}
@router.get("/paper-bets/metrics", response_model=PaperBetMetricsOut)
def get_paper_bet_metrics(db: Session = Depends(get_db)) -> PaperBetMetricsOut:
    """Compute ROI, Hit Rate, Max Drawdown, Avg CLV, Brier Score, Log-Loss & Equity Curve."""
    cfg = get_settings_dict(db)
    initial_bankroll = float(cfg["virtual_bankroll_initial"])

    home_team = aliased(Team)
    away_team = aliased(Team)
    all_rows = (
        db.query(PaperBet, Match, home_team, away_team)
        .join(Match, PaperBet.match_id == Match.id)
        .join(home_team, Match.home_team_id == home_team.id)
        .join(away_team, Match.away_team_id == away_team.id)
        .order_by(PaperBet.settled_at.asc(), PaperBet.placed_at.asc(), PaperBet.id.asc())
        .all()
    )

    total_bets = len(all_rows)
    settled_rows = [
        (b, m, ht, at)
        for b, m, ht, at in all_rows
        if b.status in {"WON", "LOST", "VOID"}
    ]
    pending_bets = sum(1 for b, _, _, _ in all_rows if b.status == "PENDING")

    wins = sum(1 for b, _, _, _ in settled_rows if b.status == "WON")
    losses = sum(1 for b, _, _, _ in settled_rows if b.status == "LOST")
    voids = sum(1 for b, _, _, _ in settled_rows if b.status == "VOID")
    settled_bets = len(settled_rows)

    decided_rows = [
        (b, m, ht, at)
        for b, m, ht, at in settled_rows
        if b.status in {"WON", "LOST"}
    ]
    profits = [b.profit_units for b, _, _, _ in decided_rows]
    stakes = [b.stake_units for b, _, _, _ in decided_rows]
    statuses = [b.status for b, _, _, _ in settled_rows]

    total_staked = sum(stakes)
    net_profit_units = sum(b.profit_units for b, _, _, _ in settled_rows)
    current_bankroll = initial_bankroll + net_profit_units
    net_profit_pct = (net_profit_units / initial_bankroll * 100.0) if initial_bankroll > 0.0 else 0.0

    roi_yield_pct = compute_roi_yield(profits, stakes)
    hit_rate_pct = compute_hit_rate(statuses)

    winning_odds = [b.odd_taken for b, _, _, _ in settled_rows if b.status == "WON"]
    avg_winning_odd = (sum(winning_odds) / len(winning_odds)) if winning_odds else 0.0

    equity_curve: list[EquityPointOut] = []
    equity_series: list[float] = [initial_bankroll]
    running_bankroll = initial_bankroll
    for idx, (b, _m, ht, at) in enumerate(settled_rows, start=1):
        running_bankroll += b.profit_units
        equity_series.append(running_bankroll)
        equity_curve.append(
            EquityPointOut(
                index=idx,
                timestamp=b.settled_at or b.placed_at,
                bet_id=b.id,
                match_label=f"{ht.short_name} vs {at.short_name}",
                profit_units=b.profit_units,
                bankroll=running_bankroll,
            )
        )

    max_drawdown_pct = compute_max_drawdown(equity_series)

    clv_pairs = [
        (b.odd_taken, b.closing_odd)
        for b, _, _, _ in settled_rows
        if b.closing_odd is not None and b.closing_odd > 1.0 and b.odd_taken > 1.0
    ]
    avg_clv_pct = (
        compute_avg_clv([p[0] for p in clv_pairs], [p[1] for p in clv_pairs])
        if clv_pairs
        else None
    )

    binary_rows = [
        (b.prob_bot, 1 if b.status == "WON" else 0)
        for b, _, _, _ in settled_rows
        if b.status in {"WON", "LOST"} and 0.0 <= b.prob_bot <= 1.0
    ]
    brier_score_binary = (
        compute_brier_score([r[0] for r in binary_rows], [r[1] for r in binary_rows])
        if binary_rows
        else None
    )
    log_loss = (
        compute_log_loss([r[0] for r in binary_rows], [r[1] for r in binary_rows])
        if binary_rows
        else None
    )

    # Multiclass 1X2 Brier Score across finished matches with latest ModelPrediction
    pred_rows = (
        db.query(ModelPrediction, Match)
        .join(Match, ModelPrediction.match_id == Match.id)
        .filter(
            Match.status == "FINISHED",
            Match.home_goals.isnot(None),
            Match.away_goals.isnot(None),
        )
        .order_by(ModelPrediction.calculated_at.asc(), ModelPrediction.id.asc())
        .all()
    )
    latest_preds: dict[int, tuple[ModelPrediction, Match]] = {
        match.id: (pred, match) for pred, match in pred_rows
    }
    probs_1x2: list[list[float]] = []
    outcomes_1x2: list[int] = []
    for pred, match in latest_preds.values():
        s_p = pred.prob_home + pred.prob_draw + pred.prob_away
        if s_p <= 0.0:
            continue
        probs_1x2.append(
            [pred.prob_home / s_p, pred.prob_draw / s_p, pred.prob_away / s_p]
        )
        hg = int(match.home_goals or 0)
        ag = int(match.away_goals or 0)
        outcomes_1x2.append(0 if hg > ag else (1 if hg == ag else 2))

    brier_score_1x2 = (
        compute_brier_score(probs_1x2, outcomes_1x2) if probs_1x2 else None
    )

    # Market breakdown across standard categories
    cat_buckets: dict[str, list[PaperBet]] = defaultdict(list)
    for b, _, _, _ in settled_rows:
        cat_buckets[_market_category(b.market)].append(b)

    market_breakdown: list[MarketPerformanceOut] = []
    for cat in ("1X2", "Totals", "BTTS", "Player Props"):
        c_bets = cat_buckets.get(cat, [])
        c_decided = [b for b in c_bets if b.status in {"WON", "LOST"}]
        c_wins = sum(1 for b in c_bets if b.status == "WON")
        c_staked = sum(b.stake_units for b in c_decided)
        c_profit = sum(b.profit_units for b in c_decided)
        market_breakdown.append(
            MarketPerformanceOut(
                category=cat,
                bets_count=len(c_bets),
                wins=c_wins,
                staked=c_staked,
                profit=c_profit,
                roi_pct=compute_roi_yield([b.profit_units for b in c_decided], [b.stake_units for b in c_decided]),
                hit_rate_pct=compute_hit_rate([b.status for b in c_bets]),
            )
        )

    return PaperBetMetricsOut(
        initial_bankroll=initial_bankroll,
        current_bankroll=current_bankroll,
        net_profit_units=net_profit_units,
        net_profit_pct=net_profit_pct,
        total_bets=total_bets,
        settled_bets=settled_bets,
        pending_bets=pending_bets,
        wins=wins,
        losses=losses,
        voids=voids,
        total_staked=total_staked,
        roi_yield_pct=roi_yield_pct,
        hit_rate_pct=hit_rate_pct,
        avg_winning_odd=avg_winning_odd,
        max_drawdown_pct=max_drawdown_pct,
        avg_clv_pct=avg_clv_pct,
        brier_score_1x2=brier_score_1x2,
        brier_score_binary=brier_score_binary,
        log_loss=log_loss,
        equity_curve=equity_curve,
        market_breakdown=market_breakdown,
    )


@router.get("/paper-bets", response_model=list[PaperBetOut])
def list_paper_bets(
    status: str | None = Query(default=None),
    market: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[PaperBetOut]:
    """List paper bets ordered by most recently placed."""
    home_team = aliased(Team)
    away_team = aliased(Team)
    query = (
        db.query(PaperBet, Match, League, home_team, away_team, Player)
        .join(Match, PaperBet.match_id == Match.id)
        .join(League, Match.league_id == League.id)
        .join(home_team, Match.home_team_id == home_team.id)
        .join(away_team, Match.away_team_id == away_team.id)
        .outerjoin(Player, PaperBet.player_id == Player.id)
    )
    if status:
        query = query.filter(PaperBet.status == status.upper())
    if market:
        query = query.filter(PaperBet.market == market)

    rows = query.order_by(PaperBet.placed_at.desc(), PaperBet.id.desc()).all()
    return [
        _serialize_paper_bet(bet, match, league, h_team, a_team, player)
        for bet, match, league, h_team, a_team, player in rows
    ]


MATCH_MARKET_SELECTIONS: dict[str, frozenset[str]] = {
    "1X2": frozenset({"HOME", "DRAW", "AWAY"}),
    "BTTS": frozenset({"YES", "NO"}),
}
OVER_UNDER = frozenset({"OVER", "UNDER"})


def _validate_bet_selection(payload: PaperBetCreate) -> float | None:
    """Only accept bets the settlement knows how to grade and return normalized line."""
    market = payload.market
    line = payload.line
    if not payload.bookmaker.strip():
        raise HTTPException(status_code=400, detail="La casa de apuestas es obligatoria.")
    if line is not None and (not math.isfinite(line) or line < 0):
        raise HTTPException(status_code=400, detail=f"Línea no válida: {line}.")
    if market in PLAYER_PROP_MARKET_STAT:
        if payload.player_id is None or line is None or payload.selection not in OVER_UNDER:
            raise HTTPException(
                status_code=400,
                detail="Un player prop necesita jugador, línea y selección OVER o UNDER.",
            )
        return line
    if payload.player_id is not None:
        raise HTTPException(status_code=400, detail=f"El mercado {market} no es de jugador.")
    if market.startswith("OU_"):
        try:
            market_line = float(market.split("_", 1)[1])
        except ValueError:
            market_line = math.nan
        if not math.isfinite(market_line) or market_line < 0:
            raise HTTPException(status_code=400, detail=f"Mercado no soportado: {market}.")
        if payload.selection not in OVER_UNDER:
            raise HTTPException(
                status_code=400,
                detail=f"Selección {payload.selection} no válida para {market}.",
            )
        if line is not None and line != market_line:
            raise HTTPException(
                status_code=400,
                detail=f"La línea {line:g} no coincide con el mercado {market}.",
            )
        return market_line
    allowed = MATCH_MARKET_SELECTIONS.get(market)
    if allowed is None:
        raise HTTPException(status_code=400, detail=f"Mercado no soportado: {market}.")
    if payload.selection not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Selección {payload.selection} no válida para {market}.",
        )
    if line is not None:
        raise HTTPException(status_code=400, detail=f"El mercado {market} no lleva línea.")
    return None


@router.post("/paper-bets", response_model=PaperBetOut, status_code=201)
def create_paper_bet(
    payload: PaperBetCreate,
    db: Session = Depends(get_db),
) -> PaperBetOut:
    """Create a new PENDING simulated paper bet with optional fractional Kelly sizing."""
    match = db.query(Match).filter(Match.id == payload.match_id).first()
    if match is None:
        raise HTTPException(status_code=404, detail=f"Match {payload.match_id} not found")
    kickoff = match.kickoff_utc
    if kickoff.tzinfo is None:
        kickoff = kickoff.replace(tzinfo=timezone.utc)
    if match.status != "SCHEDULED" or kickoff <= datetime.now(timezone.utc):
        # A pre-match price can no longer be taken once the match has started.
        raise HTTPException(
            status_code=409,
            detail="El partido ya ha empezado o terminado: solo se apuesta antes del inicio.",
        )

    league = db.query(League).filter(League.id == match.league_id).first()
    home_team = db.query(Team).filter(Team.id == match.home_team_id).first()
    away_team = db.query(Team).filter(Team.id == match.away_team_id).first()
    if league is None or home_team is None or away_team is None:
        raise HTTPException(status_code=404, detail="Match relations not found")

    normalized_line = _validate_bet_selection(payload)

    player: Player | None = None
    if payload.player_id is not None:
        player = db.query(Player).filter(Player.id == payload.player_id).first()
        if player is None:
            raise HTTPException(status_code=404, detail=f"Player {payload.player_id} not found")
        if player.team_id not in (match.home_team_id, match.away_team_id):
            raise HTTPException(
                status_code=400,
                detail=f"{player.name} no juega en ninguno de los dos equipos de este partido.",
            )

    # Every bot cycle rebuilds the value bets (and SQLite reuses their ids), so a page loaded
    # before the last cycle may send an id that is gone or now names another pick: link the
    # bet only when the id still describes this very selection.
    value_bet_id: int | None = None
    if payload.value_bet_id is not None:
        vb = db.query(ValueBet).filter(ValueBet.id == payload.value_bet_id).first()
        if (
            vb is not None
            and vb.match_id == payload.match_id
            and vb.player_id == payload.player_id
            and vb.market == payload.market
            and vb.selection == payload.selection
            and vb.line == normalized_line
        ):
            value_bet_id = vb.id

    stake_units = payload.stake_units
    if stake_units is None:
        cfg = get_settings_dict(db)
        ev_res = evaluate_value(
            prob_bot=payload.prob_bot,
            bookie_odd=payload.odd_taken,
            kelly_fraction=cfg["kelly_fraction"],
            max_stake=cfg["max_stake_pct"],
        )
        raw_stake = ev_res["suggested_virtual_stake"] * cfg["virtual_bankroll_initial"]
        stake_units = raw_stake if raw_stake > 0.0 else 0.5

    bet = PaperBet(
        value_bet_id=value_bet_id,
        match_id=payload.match_id,
        player_id=payload.player_id,
        market=payload.market,
        selection=payload.selection,
        line=normalized_line,
        bookmaker=payload.bookmaker.strip(),
        odd_taken=payload.odd_taken,
        prob_bot=payload.prob_bot,
        stake_units=stake_units,
        status="PENDING",
        profit_units=0.0,
        is_auto_bot=False,
        placed_at=datetime.now(timezone.utc),
    )
    db.add(bet)
    db.commit()
    db.refresh(bet)

    return _serialize_paper_bet(bet, match, league, home_team, away_team, player)


@router.delete("/paper-bets/{bet_id}")
def delete_paper_bet(
    bet_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Delete a paper bet by ID."""
    bet = db.query(PaperBet).filter(PaperBet.id == bet_id).first()
    if bet is None:
        raise HTTPException(status_code=404, detail=f"PaperBet {bet_id} not found")
    db.delete(bet)
    db.commit()
    return {"deleted": True, "id": bet_id}
