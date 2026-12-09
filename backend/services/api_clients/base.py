"""Base HTTP client enforcing CacheGuard TTL checks and free-tier API quotas."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.orm import Session

from backend.services.cache_guard import (
    TTL_MATCHES_STATS,
    can_spend_quota,
    check_cache_valid,
    compute_params_hash,
    log_api_call,
    record_provider_remaining,
)

logger = logging.getLogger(__name__)


@dataclass
class ApiResult:
    """Outcome of a guarded API call.

    status is one of: ok, cached (a fresh copy is already ingested), quota (blocked locally to
    protect the free quota), http_error, api_error (2xx with an error payload), invalid_json.
    """

    status: str
    payload: dict[str, Any] | list[Any] | None = None
    error: str | None = None
    http_status: int | None = None
    credits_used: int = 0
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "ok" and self.payload is not None


class BaseFootballClient:
    """Shared HTTP client wrapper gated by cache_guard TTL and quota rules."""

    # Response header carrying the real cost of the last call (The Odds API: x-requests-last).
    cost_header: str | None = None
    # Response header carrying the provider's own remaining-quota figure.
    remaining_header: str | None = None

    def __init__(
        self,
        provider: str,
        base_url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers or {},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        """Close the underlying httpx client."""
        self._client.close()

    def __enter__(self) -> "BaseFootballClient":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _extract_api_error(self, payload: dict[str, Any] | list[Any]) -> str | None:
        """Return an error message when a 2xx payload actually reports an error."""
        return None

    def _guarded_request(
        self,
        db: Session,
        endpoint: str,
        params: dict[str, Any] | None = None,
        ttl_seconds: int = TTL_MATCHES_STATS,
        credits: int = 1,
        cache_params: dict[str, Any] | None = None,
        ttl_for_payload: Callable[[dict[str, Any] | list[Any]], int] | None = None,
    ) -> ApiResult:
        """Perform a GET request only when the cache has expired and the quota allows it.

        `cache_params` (defaults to `params`) is what identifies the request in the cache log,
        so secrets or volatile values can be left out of the hash. `ttl_for_payload` lets a
        caller cache an empty answer for less time than a full one.
        """
        params_hash = compute_params_hash(cache_params if cache_params is not None else params)

        if check_cache_valid(db, self.provider, endpoint, params_hash):
            logger.debug(
                "Cache hit within TTL for provider=%s endpoint=%s; skipping HTTP call.",
                self.provider,
                endpoint,
            )
            return ApiResult(status="cached")

        if not can_spend_quota(db, self.provider, credits=credits):
            return ApiResult(status="quota", error="Cuota local alcanzada o en pausa (cache_guard)")

        try:
            response = self._client.get(endpoint, params=params)
        except httpx.HTTPError as exc:
            logger.warning(
                "HTTP error calling provider=%s endpoint=%s: %s",
                self.provider,
                endpoint,
                exc,
            )
            # No answer reached us, so no credit was spent (the attempt is still logged).
            log_api_call(
                db=db,
                provider=self.provider,
                endpoint=endpoint,
                params_hash=params_hash,
                credits_used=0,
                response_status=0,
                ttl_seconds=0,
            )
            return ApiResult(status="http_error", error=f"Sin conexión: {exc.__class__.__name__}")

        headers = {k.lower(): v for k, v in response.headers.items()}
        # Providers bill successful calls; rejected ones (401, 429, 5xx...) cost nothing unless
        # the provider's own cost header says otherwise.
        spent = credits if 200 <= response.status_code < 300 else 0
        if self.cost_header:
            raw_cost = headers.get(self.cost_header, "").strip()
            if raw_cost:
                try:
                    spent = max(0, int(float(raw_cost)))
                except ValueError:
                    pass
        if self.remaining_header:
            raw_remaining = headers.get(self.remaining_header, "").strip()
            try:
                record_provider_remaining(self.provider, int(float(raw_remaining)))
            except ValueError:
                pass

        payload: dict[str, Any] | list[Any] | None = None
        json_error: str | None = None
        try:
            parsed = response.json()
            payload = parsed if isinstance(parsed, (dict, list)) else None
        except ValueError as exc:
            json_error = str(exc)

        ok_status = 200 <= response.status_code < 300
        api_error = self._extract_api_error(payload) if (ok_status and payload is not None) else None
        success = ok_status and payload is not None and api_error is None
        if success and ttl_for_payload is not None and payload is not None:
            ttl_seconds = max(0, int(ttl_for_payload(payload)))

        log_api_call(
            db=db,
            provider=self.provider,
            endpoint=endpoint,
            params_hash=params_hash,
            credits_used=spent,
            response_status=response.status_code,
            ttl_seconds=ttl_seconds if success else 0,
        )

        if not ok_status:
            detail = ""
            if isinstance(payload, dict):
                detail = str(payload.get("message") or payload.get("error") or "")[:200]
            logger.warning(
                "Non-2xx status %d from provider=%s endpoint=%s %s",
                response.status_code,
                self.provider,
                endpoint,
                detail,
            )
            return ApiResult(
                status="http_error",
                error=f"HTTP {response.status_code}{': ' + detail if detail else ''}",
                http_status=response.status_code,
                credits_used=spent,
                headers=headers,
            )

        if payload is None:
            logger.warning(
                "Invalid JSON response from provider=%s endpoint=%s: %s",
                self.provider,
                endpoint,
                json_error,
            )
            return ApiResult(
                status="invalid_json",
                error="Respuesta no es JSON válido",
                http_status=response.status_code,
                credits_used=spent,
                headers=headers,
            )

        if api_error is not None:
            logger.warning(
                "Provider=%s endpoint=%s returned an error payload: %s",
                self.provider,
                endpoint,
                api_error,
            )
            return ApiResult(
                status="api_error",
                payload=payload,
                error=api_error,
                http_status=response.status_code,
                credits_used=spent,
                headers=headers,
            )

        return ApiResult(
            status="ok",
            payload=payload,
            http_status=response.status_code,
            credits_used=spent,
            headers=headers,
        )

    def _guarded_get(
        self,
        db: Session,
        endpoint: str,
        params: dict[str, Any] | None = None,
        ttl_seconds: int = TTL_MATCHES_STATS,
        credits: int = 1,
    ) -> dict[str, Any] | list[Any] | None:
        """Backward-compatible wrapper returning only the JSON payload of a successful call."""
        result = self._guarded_request(db, endpoint, params, ttl_seconds, credits)
        return result.payload if result.ok else None
