"""Alternative song titles from MusicBrainz.

AnimeThemes mostly knows songs by their romanized title. MusicBrainz links that
title to the English and Japanese ones. Its core data is CC0 and the API allows
one request per second to clients that identify themselves.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx

from top_anime_openings.cache import ApiCache
from top_anime_openings.errors import ProviderError
from top_anime_openings.http import request_json
from top_anime_openings.ratelimit import TokenBucketRateLimiter

ENDPOINT = "https://musicbrainz.org/ws/2/work"
MAX_ALIASES = 6
MIN_SCORE = 90


class MusicBrainzClient:
    def __init__(self, cache_dir: Path, http_client: httpx.Client | None = None) -> None:
        self._cache = ApiCache(cache_dir / "api" / "musicbrainz")
        self._http = http_client or httpx.Client(timeout=20.0)
        self._limiter = TokenBucketRateLimiter(capacity=1, refill_rate=0.9)

    def close(self) -> None:
        self._http.close()

    def aliases(self, title: str) -> list[str]:
        """Return other Latin-script titles of the song, or nothing if it is unknown."""
        phrase = re.sub(r'(["\\])', r"\\\1", title)
        params = {
            "query": f'work:"{phrase}" OR alias:"{phrase}"',
            "fmt": "json",
            "limit": "5",
        }
        payload = self._cache.get(params)
        if payload is None:
            payload = request_json(
                self._http, self._limiter, "GET", ENDPOINT, provider="MusicBrainz", params=params
            )
            if payload.get("works"):
                self._cache.set(payload, params)

        try:
            names = [
                name
                for work in payload.get("works", [])
                if int(work["score"]) >= MIN_SCORE
                for name in [work["title"], *(alias["name"] for alias in work.get("aliases", []))]
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("MusicBrainz returned unexpected data") from exc

        unique = {
            name.casefold(): name
            for name in names
            if name.isascii() and name.casefold() != title.casefold()
        }
        return list(unique.values())[:MAX_ALIASES]
