"""Search themes on AnimeThemes, the provider of videos and metadata."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from top_anime_openings.cache import ApiCache
from top_anime_openings.errors import ProviderError
from top_anime_openings.http import request_json
from top_anime_openings.lockfile import Opening, OtherVideo
from top_anime_openings.ratelimit import TokenBucketRateLimiter

ENDPOINT = "https://rs.animethemes.moe/graphql"
THEMES_PER_SEARCH = 8
# Films take up places in the results; fewer would leave out seasons of long series.
ANIME_PER_SEARCH = 15

_THEME_FRAGMENT = """
fragment ThemeFields on Theme {
  id type sequence slug
  anime {
    slug year season format
    title { romaji english native }
    synonyms { text }
    studios { nodes { name } }
    imagesV2 { facet link }
  }
  song {
    title { romaji native }
    staff { role relevance as alias artist { name { main } } }
  }
  entries {
    version nsfw spoiler
    videos { nodes { id link size resolution source nc subbed lyrics overlap } }
  }
}
"""

_SOURCE_ORDER = {"BD": 0, "WEB": 1, "RAW": 2, "DVD": 3, "LD": 4, "VHS": 5}
_SEASON_ORDER = {"WINTER": 0, "SPRING": 1, "SUMMER": 2, "FALL": 3}


@dataclass(frozen=True)
class Candidate:
    """An opening plus every name it can be recognised by."""

    opening: Opening
    song_names: tuple[str, ...]
    anime_names: tuple[str, ...]
    anime_slug: str
    # Main series are preferred over recap films and specials with the same song.
    is_series: bool
    # Themes re-used for another broadcast ("OP1-TV") rank below the original.
    is_variant: bool

    @property
    def released(self) -> tuple[int, int]:
        return self.opening.year or 9999, _SEASON_ORDER.get(self.opening.season or "", 4)


def _build_query(themes: Sequence[str], anime: Sequence[str]) -> tuple[str, dict[str, str]]:
    """Batch every search into one request: the API counts requests, not searches."""
    variables: dict[str, str] = {}
    fields: list[str] = []
    for index, text in enumerate(themes):
        variables[f"t{index}"] = text
        fields.append(
            f"t{index}: search(search: $t{index}, first: {THEMES_PER_SEARCH}, page: 1)"
            " { themes { data { ...ThemeFields } } }"
        )
    for index, text in enumerate(anime):
        variables[f"a{index}"] = text
        fields.append(
            f"a{index}: search(search: $a{index}, first: {ANIME_PER_SEARCH}, page: 1)"
            " { anime { data { themes { ...ThemeFields } } } }"
        )
    declared = ", ".join(f"${name}: String!" for name in variables)
    return f"query Find({declared}) {{ {' '.join(fields)} }}{_THEME_FRAGMENT}", variables


def _artists(song: dict[str, Any]) -> list[str]:
    staff = sorted(song["staff"], key=lambda item: item["relevance"])
    performers = [item for item in staff if "perform" in item["role"].lower()] or staff
    names = [item["as"] or item["alias"] or item["artist"]["name"]["main"] for item in performers]
    return list(dict.fromkeys(names))


def _videos(theme: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """List the videos from the cleanest picture: no credits, no subtitles, best source."""
    options = [
        (entry, video)
        for entry in theme["entries"]
        for video in entry["videos"]["nodes"]
        if video["link"]
    ]
    return sorted(
        options,
        key=lambda option: (
            option[0]["nsfw"],
            option[0]["spoiler"],
            option[1]["overlap"] != "NONE",
            option[1]["subbed"],
            option[0]["version"],
            not option[1]["nc"],
            -(option[1]["resolution"] or 0),
            _SOURCE_ORDER.get(option[1]["source"] or "", 6),
            option[1]["lyrics"],
        ),
    )


def _candidate(theme: dict[str, Any]) -> Candidate | None:
    videos = _videos(theme)
    song = theme["song"]
    if not videos or song is None:
        return None
    entry, video = videos[0]
    anime = theme["anime"]
    title = anime["title"]
    song_title = song["title"]
    song_name = song_title["romaji"] or song_title["native"]
    if not song_name:
        return None

    slug_number = re.match(r"[A-Z]+(\d+)", theme["slug"])
    covers = {image["facet"]: image["link"] for image in anime["imagesV2"]}

    return Candidate(
        opening=Opening(
            theme_id=theme["id"],
            theme_type=theme["type"],
            sequence=theme["sequence"] or (int(slug_number[1]) if slug_number else 1),
            song=song_name,
            song_native=song_title["native"],
            anime=title["english"] or title["romaji"],
            anime_romaji=title["romaji"],
            artists=_artists(song),
            year=anime["year"],
            season=anime["season"],
            studios=[studio["name"] for studio in anime["studios"]["nodes"]],
            cover=covers.get("LARGE_COVER") or covers.get("SMALL_COVER"),
            nsfw=entry["nsfw"],
            spoiler=entry["spoiler"],
            video_id=video["id"],
            video_link=video["link"],
            video_size=video["size"],
            resolution=video["resolution"],
            other_videos=[
                OtherVideo(
                    video_id=other["id"],
                    video_link=other["link"],
                    video_size=other["size"],
                    resolution=other["resolution"],
                )
                for _, other in videos[1:4]
            ],
        ),
        song_names=tuple(name for name in (song_title["romaji"], song_title["native"]) if name),
        anime_names=tuple(
            name
            for name in (
                title["romaji"],
                title["english"],
                title["native"],
                *(synonym["text"] for synonym in anime["synonyms"]),
            )
            if name
        ),
        anime_slug=anime["slug"],
        is_series=anime["format"] in {"TV", "TV_SHORT", "ONA"},
        is_variant="-" in theme["slug"],
    )


class AnimeThemesClient:
    def __init__(self, cache_dir: Path, http_client: httpx.Client | None = None) -> None:
        self._cache = ApiCache(cache_dir / "api" / "animethemes")
        self._http = http_client or httpx.Client(timeout=30.0)
        # Documented limit: 90 requests per minute.
        self._limiter = TokenBucketRateLimiter(capacity=30, refill_rate=1.0)

    def close(self) -> None:
        self._http.close()

    def find(self, *, themes: Sequence[str] = (), anime: Sequence[str] = ()) -> list[Candidate]:
        """Search themes by song/anime text, and every theme of anime found by name."""
        query, variables = _build_query(themes, anime)
        payload = self._cache.get(query, variables)
        fresh = payload is None
        if payload is None:
            payload = request_json(
                self._http,
                self._limiter,
                "POST",
                ENDPOINT,
                provider="AnimeThemes",
                json={"query": query, "variables": variables},
            )
        if payload.get("errors"):
            raise ProviderError(f"AnimeThemes rejected the search: {payload['errors']}")

        found: dict[int, Candidate] = {}
        try:
            data = payload["data"]
            nodes = [node for i in range(len(themes)) for node in data[f"t{i}"]["themes"]["data"]]
            for i in range(len(anime)):
                for item in data[f"a{i}"]["anime"]["data"]:
                    nodes.extend(item["themes"])
            for node in nodes:
                candidate = None if node["id"] in found else _candidate(node)
                if candidate is not None:
                    found[node["id"]] = candidate
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ProviderError(f"AnimeThemes returned unexpected data: {exc!r}") from exc

        if fresh and found:
            self._cache.set(payload, query, variables)
        return list(found.values())
