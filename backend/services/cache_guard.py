"""TTL cache and strict free-tier API quota guard backed by SQLite api_cache_log."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.models import ApiCacheLog

logger = logging.getLogger(__name__)

TTL_LEAGUES_SQUADS = 7 * 86400
TTL_MATCHES_STATS = 12 * 3600
TTL_ODDS = 6 * 3600

QUOTA_LIMITS: dict[str, tuple[str, int]] = {
    "api_football": ("daily", 95),
    "goal_api": ("daily", 950),
    "the_odds_api": ("monthly", 480),
}


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive or offset datetimes into timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_params_hash(params: dict[str, Any] | None) -> str:
    """Compute a deterministic SHA-256 hex digest for request parameters."""
    canonical = json.dumps(
        params or {},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _quota_window_start(period: str, now: datetime) -> datetime:
    """Return the UTC start timestamp for a daily or monthly quota window."""
    utc_now = _ensure_utc(now)
    if period == "daily":
        return utc_now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "monthly":
        return utc_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    raise ValueError(f"Unsupported quota period: {period!r}")


def _credits_used_in_window(db: Session, provider: str, window_start: datetime) -> int:
    """Sum credits_used in api_cache_log for a provider since window_start."""
    total = (
        db.query(func.coalesce(func.sum(ApiCacheLog.credits_used), 0))
        .filter(
            ApiCacheLog.provider == provider,
            ApiCacheLog.fetched_at >= window_start,
        )
        .scalar()
    )
    return int(total or 0)


def check_cache_valid(
    db: Session,
    provider: str,
    endpoint: str,
    params_hash: str,
) -> bool:
    """Return True if a successful cached API call exists and has not expired."""
    latest = (
        db.query(ApiCacheLog)
        .filter(
            ApiCacheLog.provider == provider,
            ApiCacheLog.endpoint == endpoint,
            ApiCacheLog.params_hash == params_hash,
            ApiCacheLog.response_status >= 200,
            ApiCacheLog.response_status < 300,
        )
        .order_by(ApiCacheLog.fetched_at.desc(), ApiCacheLog.id.desc())
        .first()
    )
    if latest is None:
        return False
    return _ensure_utc(latest.expires_at) > datetime.now(timezone.utc)


def can_spend_quota(db: Session, provider: str, credits: int = 1) -> bool:
    """Verify whether spending `credits` stays within the provider's hard safety cap."""
    if credits <= 0:
        return True
    quota_spec = QUOTA_LIMITS.get(provider)
    if quota_spec is None:
        return True

    period, limit = quota_spec
    window_start = _quota_window_start(period, datetime.now(timezone.utc))
    used = _credits_used_in_window(db, provider, window_start)
    if used + credits > limit:
        logger.warning(
            "API quota reached for provider=%s (%s): used=%d, requested=%d, limit=%d. "
            "Blocking outgoing HTTP request and serving local SQLite data.",
            provider,
            period,
            used,
            credits,
            limit,
        )
        return False
    return True


def log_api_call(
    db: Session,
    provider: str,
    endpoint: str,
    params_hash: str,
    credits_used: int,
    response_status: int,
    ttl_seconds: int,
) -> None:
    """Persist an external API call entry in api_cache_log."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=max(0, ttl_seconds))
    entry = ApiCacheLog(
        provider=provider,
        endpoint=endpoint,
        params_hash=params_hash,
        credits_used=max(0, int(credits_used)),
        response_status=int(response_status),
        fetched_at=now,
        expires_at=expires_at,
    )
    db.add(entry)
    db.commit()


def get_quota_usage(db: Session) -> list[dict[str, Any]]:
    """Return quota consumption summary for all configured external API providers."""
    now = datetime.now(timezone.utc)
    usage: list[dict[str, Any]] = []
    for provider, (period, limit) in QUOTA_LIMITS.items():
        window_start = _quota_window_start(period, now)
        used = _credits_used_in_window(db, provider, window_start)
        remaining = max(0, limit - used)
        usage.append(
            {
                "provider": provider,
                "used": used,
                "limit": limit,
                "period": period,
                "remaining": remaining,
                "blocked": used >= limit,
            }
        )
    return usage
