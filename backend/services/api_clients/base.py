"""Base HTTP client enforcing CacheGuard TTL checks and free-tier API quotas."""

from __future__ import annotations

import logging
from typing import Any

import httpx
from sqlalchemy.orm import Session

from backend.services.cache_guard import (
    TTL_MATCHES_STATS,
    can_spend_quota,
    check_cache_valid,
    compute_params_hash,
    log_api_call,
)

logger = logging.getLogger(__name__)


class BaseFootballClient:
    """Shared HTTP client wrapper gated by cache_guard TTL and quota rules."""

    def __init__(
        self,
        provider: str,
        base_url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers or {},
            timeout=timeout,
        )

    def close(self) -> None:
        """Close the underlying httpx client."""
        self._client.close()

    def __enter__(self) -> "BaseFootballClient":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _guarded_get(
        self,
        db: Session,
        endpoint: str,
        params: dict[str, Any] | None = None,
        ttl_seconds: int = TTL_MATCHES_STATS,
        credits: int = 1,
    ) -> dict[str, Any] | list[Any] | None:
        """Perform a GET request only when cache is expired and quota allows."""
        params_hash = compute_params_hash(params)

        if check_cache_valid(db, self.provider, endpoint, params_hash):
            logger.debug(
                "Cache hit within TTL for provider=%s endpoint=%s; skipping HTTP call.",
                self.provider,
                endpoint,
            )
            return None

        if not can_spend_quota(db, self.provider, credits=credits):
            return None

        try:
            response = self._client.get(endpoint, params=params)
        except httpx.HTTPError as exc:
            logger.warning(
                "HTTP error calling provider=%s endpoint=%s: %s",
                self.provider,
                endpoint,
                exc,
            )
            log_api_call(
                db=db,
                provider=self.provider,
                endpoint=endpoint,
                params_hash=params_hash,
                credits_used=credits,
                response_status=0,
                ttl_seconds=0,
            )
            return None

        log_api_call(
            db=db,
            provider=self.provider,
            endpoint=endpoint,
            params_hash=params_hash,
            credits_used=credits,
            response_status=response.status_code,
            ttl_seconds=ttl_seconds if 200 <= response.status_code < 300 else 0,
        )

        if not (200 <= response.status_code < 300):
            logger.warning(
                "Non-2xx status %d from provider=%s endpoint=%s",
                response.status_code,
                self.provider,
                endpoint,
            )
            return None

        try:
            payload = response.json()
        except ValueError as exc:
            logger.warning(
                "Invalid JSON response from provider=%s endpoint=%s: %s",
                self.provider,
                endpoint,
                exc,
            )
            return None

        if isinstance(payload, (dict, list)):
            return payload
        return None
