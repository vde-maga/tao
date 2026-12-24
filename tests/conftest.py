from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from top_anime_openings import settings
from top_anime_openings.animethemes import AnimeThemesClient
from top_anime_openings.musicbrainz import MusicBrainzClient
from top_anime_openings.resolve import Resolver


@pytest.fixture(autouse=True)
def private_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests away from the settings of whoever runs them."""
    monkeypatch.setattr(settings, "_settings_path", lambda: tmp_path / "config" / "settings.json")


_next_id = iter(range(1, 1_000_000))


def theme(
    song: str,
    anime: str,
    *,
    slug: str = "OP1",
    english: str | None = None,
    year: int = 2010,
    season: str = "SPRING",
    anime_slug: str | None = None,
    fmt: str = "TV",
    artists: tuple[str, ...] = (),
    videos: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A theme the way the AnimeThemes API describes it."""
    number = next(_next_id)
    video = {
        "id": number,
        "link": f"https://v.animethemes.moe/{number}.webm",
        "size": 1000,
        "resolution": 1080,
        "source": "BD",
        "nc": True,
        "subbed": False,
        "lyrics": False,
        "overlap": "NONE",
    }
    return {
        "id": number,
        "type": slug[:2],
        "sequence": None,
        "slug": slug,
        "anime": {
            "slug": anime_slug or anime.lower().replace(" ", "_"),
            "year": year,
            "season": season,
            "format": fmt,
            "title": {"romaji": anime, "english": english, "native": None},
            "synonyms": [],
            "studios": {"nodes": [{"name": "Studio"}]},
            "imagesV2": [],
        },
        "song": {
            "title": {"romaji": song, "native": None},
            "staff": [
                {
                    "role": "Performance",
                    "relevance": i,
                    "as": None,
                    "alias": None,
                    "artist": {"name": {"main": name}},
                }
                for i, name in enumerate(artists)
            ],
        },
        "entries": [
            {
                "version": 1,
                "nsfw": False,
                "spoiler": False,
                "videos": {"nodes": [{**video, **extra} for extra in (videos or [{}])]},
            }
        ],
    }


Catalog = Callable[..., Resolver]


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    """Build a resolver whose providers answer from the given data."""

    def build(
        themes: dict[str, list[dict[str, Any]]] | None = None,
        anime: dict[str, list[dict[str, Any]]] | None = None,
        aliases: dict[str, list[str]] | None = None,
        musicbrainz_status: int = 200,
        gone: tuple[int, ...] = (),
    ) -> Resolver:
        def animethemes(request: httpx.Request) -> httpx.Response:
            variables = json.loads(request.content)["variables"]
            data: dict[str, Any] = {}
            for name, text in variables.items():
                if name.startswith("t"):
                    data[name] = {"themes": {"data": (themes or {}).get(text, [])}}
                else:
                    found = (anime or {}).get(text, [])
                    data[name] = {"anime": {"data": [{"themes": found}] if found else []}}
            return httpx.Response(200, json={"data": data})

        def musicbrainz(request: httpx.Request) -> httpx.Response:
            query = request.url.params["query"]
            works = [
                {"title": names[0], "score": 100, "aliases": [{"name": n} for n in names[1:]]}
                for title, names in (aliases or {}).items()
                if f'"{title}"' in query
            ]
            return httpx.Response(musicbrainz_status, json={"works": works})

        def videos(request: httpx.Request) -> httpx.Response:
            number = int(request.url.path.strip("/").removesuffix(".webm"))
            return httpx.Response(404 if number in gone else 206, content=b"x")

        return Resolver(
            tmp_path,
            animethemes=AnimeThemesClient(
                tmp_path, httpx.Client(transport=httpx.MockTransport(animethemes))
            ),
            musicbrainz=MusicBrainzClient(
                tmp_path, httpx.Client(transport=httpx.MockTransport(musicbrainz))
            ),
            videos=httpx.Client(transport=httpx.MockTransport(videos)),
        )

    return build
