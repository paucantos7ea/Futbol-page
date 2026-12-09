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
# Club rosters (shirt numbers, ages, injuries, transfers): once a day.
TTL_ROSTERS = 24 * 3600

QUOTA_LIMITS: dict[str, tuple[str, int]] = {
    "api_football": ("daily", 95),
    "goal_api": ("daily", 950),
    "the_odds_api": ("monthly", 480),
    # ESPN's public JSON API has no published quota; this soft cap just keeps us polite.
    "espn": ("daily", 2000),
}

# Monthly quotas are paced: by day d of an N-day month at most limit * d / N credits may be
# spent, so a busy first week cannot burn the whole month's free credits.
PACED_PROVIDERS: frozenset[str] = frozenset({"the_odds_api"})

# Last quota figure reported by each provider in its response headers (provider -> (remaining,
# reported_at)). A key shared with other tools can run out before our own counter says so.
_provider_reported_remaining: dict[str, tuple[int, datetime]] = {}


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


def _days_in_month(now: datetime) -> int:
    first_next = (now.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (first_next - timedelta(days=1)).day


def paced_allowance(limit: int, now: datetime) -> int:
    """Credits a paced monthly quota may have spent by the end of `now`'s day."""
    utc_now = _ensure_utc(now)
    return int(limit * utc_now.day / _days_in_month(utc_now))


def record_provider_remaining(provider: str, remaining: int) -> None:
    """Remember the remaining quota a provider reported in its response headers."""
    _provider_reported_remaining[provider] = (int(remaining), datetime.now(timezone.utc))


def provider_reported_remaining(provider: str) -> int | None:
    """Remaining quota last reported by the provider within the current quota window."""
    entry = _provider_reported_remaining.get(provider)
    quota_spec = QUOTA_LIMITS.get(provider)
    if entry is None or quota_spec is None:
        return None
    remaining, reported_at = entry
    window_start = _quota_window_start(quota_spec[0], datetime.now(timezone.utc))
    return remaining if reported_at >= window_start else None


def reset_provider_reports() -> None:
    """Forget provider-reported quotas (used by tests)."""
    _provider_reported_remaining.clear()


def can_spend_quota(db: Session, provider: str, credits: int = 1) -> bool:
    """Verify whether spending `credits` stays within the provider's hard safety cap.

    Monthly providers are also paced across the month, and a lower remaining figure
    reported by the provider itself always wins over our own counter.
    """
    if credits <= 0:
        return True
    quota_spec = QUOTA_LIMITS.get(provider)
    if quota_spec is None:
        return True

    period, limit = quota_spec
    now = datetime.now(timezone.utc)
    window_start = _quota_window_start(period, now)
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

    if period == "monthly" and provider in PACED_PROVIDERS:
        allowance = paced_allowance(limit, now)
        if used + credits > allowance:
            logger.info(
                "Pacing provider=%s: used=%d, requested=%d, allowance so far this month=%d. "
                "Skipping the call until more of the month has passed.",
                provider,
                used,
                credits,
                allowance,
            )
            return False

    reported = provider_reported_remaining(provider)
    if reported is not None and reported < credits:
        logger.warning(
            "Provider %s reports only %d credits left; blocking the call.", provider, reported
        )
        return False
    return True


def credits_used_this_month(db: Session, provider: str, endpoint_contains: str = "") -> int:
    """Credits spent this calendar month for a provider, optionally for matching endpoints."""
    window_start = _quota_window_start("monthly", datetime.now(timezone.utc))
    query = db.query(func.coalesce(func.sum(ApiCacheLog.credits_used), 0)).filter(
        ApiCacheLog.provider == provider,
        ApiCacheLog.fetched_at >= window_start,
    )
    if endpoint_contains:
        query = query.filter(ApiCacheLog.endpoint.contains(endpoint_contains))
    return int(query.scalar() or 0)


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


def expire_cached_call(
    db: Session,
    provider: str,
    endpoint: str,
    params: dict[str, Any] | None,
) -> int:
    """Make a cached answer stale so the next cycle requests it again (its data failed to
    ingest). Spent quota is unaffected. Returns how many cache entries were expired."""
    now = datetime.now(timezone.utc)
    entries = (
        db.query(ApiCacheLog)
        .filter(
            ApiCacheLog.provider == provider,
            ApiCacheLog.endpoint == endpoint,
            ApiCacheLog.params_hash == compute_params_hash(params),
            ApiCacheLog.expires_at > now,
        )
        .all()
    )
    for entry in entries:
        entry.expires_at = now
    db.commit()
    return len(entries)


def has_successful_call_since(
    db: Session,
    provider: str,
    endpoint: str,
    params: dict[str, Any] | None,
    since_dt: datetime,
) -> bool:
    """Return True if a 2xx response for this call was logged at or after ``since_dt``."""
    cutoff = _ensure_utc(since_dt)
    row = (
        db.query(ApiCacheLog.id)
        .filter(
            ApiCacheLog.provider == provider,
            ApiCacheLog.endpoint == endpoint,
            ApiCacheLog.params_hash == compute_params_hash(params),
            ApiCacheLog.response_status >= 200,
            ApiCacheLog.response_status < 300,
            ApiCacheLog.fetched_at >= cutoff,
        )
        .first()
    )
    return row is not None


def get_quota_usage(db: Session) -> list[dict[str, Any]]:
    """Return quota consumption summary for all configured external API providers."""
    now = datetime.now(timezone.utc)
    usage: list[dict[str, Any]] = []
    for provider, (period, limit) in QUOTA_LIMITS.items():
        window_start = _quota_window_start(period, now)
        used = _credits_used_in_window(db, provider, window_start)
        remaining = max(0, limit - used)
        reported = provider_reported_remaining(provider)
        if reported is not None:
            remaining = min(remaining, reported)
        usage.append(
            {
                "provider": provider,
                "used": used,
                "limit": limit,
                "period": period,
                "remaining": remaining,
                "blocked": used >= limit or remaining <= 0,
            }
        )
    return usage
