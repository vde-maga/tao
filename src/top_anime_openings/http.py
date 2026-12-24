"""Shared polite JSON access to the metadata providers."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from top_anime_openings import __version__
from top_anime_openings.errors import ProviderError
from top_anime_openings.ratelimit import TokenBucketRateLimiter

USER_AGENT = f"tao/{__version__} (+https://github.com/ruiribeiro04/tao)"
MAX_ATTEMPTS = 4
BACKOFF_SECONDS = 1.0
MAX_RETRY_WAIT = 60.0


def retry_wait(response: httpx.Response | None, attempt: int) -> float:
    header = response.headers.get("retry-after", "") if response is not None else ""
    wait = float(header) if header.isdigit() else 0.0
    return min(MAX_RETRY_WAIT, max(wait, BACKOFF_SECONDS * 2**attempt))


def request_json(
    client: httpx.Client,
    limiter: TokenBucketRateLimiter,
    method: str,
    url: str,
    *,
    provider: str,
    sleeper: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> dict[str, Any]:
    """Request a JSON object, retrying when the server is busy or unreachable."""
    problem = "no response"
    for attempt in range(MAX_ATTEMPTS):
        limiter.acquire()
        response: httpx.Response | None = None
        try:
            response = client.request(method, url, headers={"User-Agent": USER_AGENT}, **kwargs)
        except httpx.TransportError as exc:
            problem = str(exc) or type(exc).__name__
        else:
            if response.status_code < 400:
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ProviderError(f"{provider} returned invalid JSON") from exc
                if not isinstance(payload, dict):
                    raise ProviderError(f"{provider} returned unexpected JSON")
                return payload
            problem = f"HTTP {response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                break
        if attempt + 1 < MAX_ATTEMPTS:
            sleeper(retry_wait(response, attempt))
    raise ProviderError(f"{provider} is unavailable: {problem}")
