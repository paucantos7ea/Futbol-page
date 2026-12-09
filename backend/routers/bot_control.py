"""Bot control, quantitative settings, scheduler status & quota monitoring router."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import get_db
from backend.schemas import (
    ApiQuotaOut,
    BotSettingsOut,
    BotSettingsUpdate,
    BotStatusOut,
    LiveSyncOut,
    MockDatasetOut,
)
from backend.services.bot_engine import (
    UNAVAILABLE_STATUSES,
    get_cycle_lock,
    get_db_counts,
    get_last_live_sync,
    get_scheduler_state,
    get_settings_dict,
    recalculate_models_and_value_bets,
    run_bot_cycle,
    update_settings_dict,
)
from backend.services.cache_guard import get_quota_usage
from backend.services.seed_mock import mock_dataset_info, seed_database

router = APIRouter(tags=["bot-control"])


def _build_status(db: Session) -> BotStatusOut:
    cfg = get_settings_dict(db)
    sched = get_scheduler_state()
    counts = get_db_counts(db)
    quotas = [ApiQuotaOut(**q) for q in get_quota_usage(db)]
    last_sync = get_last_live_sync()
    return BotStatusOut(
        data_mode=cfg["data_mode"],
        mock_dataset=None if settings.is_live else MockDatasetOut(**mock_dataset_info(db)),
        stats_provider=settings.stats_provider,
        season=settings.season_label,
        odds_api_key_configured=bool(settings.THE_ODDS_API_KEY.strip()),
        player_props_enabled=settings.odds_player_props_enabled,
        live_sync=LiveSyncOut(**last_sync) if (settings.is_live and last_sync) else None,
        scheduler_running=sched["scheduler_running"],
        scan_interval_minutes=sched["scan_interval_minutes"],
        last_run_at=sched["last_run_at"],
        next_run_at=sched["next_run_at"],
        leagues_count=counts["leagues_count"],
        teams_count=counts["teams_count"],
        players_count=counts["players_count"],
        matches_finished=counts["matches_finished"],
        matches_scheduled=counts["matches_scheduled"],
        active_value_bets=counts["active_value_bets"],
        unavailable_statuses=sorted(UNAVAILABLE_STATUSES),
        quotas=quotas,
    )


@router.get("/bot/status", response_model=BotStatusOut)
def get_bot_status(db: Session = Depends(get_db)) -> BotStatusOut:
    """Return scheduler health, DB entity counts, and API quota consumption."""
    return _build_status(db)


@router.post("/bot/run-now", response_model=BotStatusOut)
def trigger_bot_run_now(db: Session = Depends(get_db)) -> BotStatusOut:
    """Trigger an immediate modeling, EV scan, and settlement cycle."""
    run_bot_cycle(db)
    return _build_status(db)


@router.get("/bot/settings", response_model=BotSettingsOut)
def get_bot_settings(db: Session = Depends(get_db)) -> BotSettingsOut:
    """Return active quantitative bot and bankroll parameters."""
    return BotSettingsOut(**get_settings_dict(db))


@router.put("/bot/settings", response_model=BotSettingsOut)
def update_bot_settings(
    payload: BotSettingsUpdate,
    db: Session = Depends(get_db),
) -> BotSettingsOut:
    """Persist settings changes and immediately recalculate models and value bets."""
    updates = payload.model_dump(exclude_unset=True)
    with get_cycle_lock():
        updated = update_settings_dict(db, updates)
        recalculate_models_and_value_bets(db)
    return BotSettingsOut(**updated)


@router.post("/bot/reset-mock", response_model=BotStatusOut)
def reset_mock_data(db: Session = Depends(get_db)) -> BotStatusOut:
    """Rebuild the demo database (seed=42) from scratch, bot settings included."""
    if settings.is_live:
        raise HTTPException(
            status_code=409,
            detail="Regenerar la demo solo está disponible con DATA_MODE=mock.",
        )
    seed_database(db, force_reset=True)
    return _build_status(db)
