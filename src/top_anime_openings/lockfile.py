"""The matched ranking: what will be downloaded and rendered, editable by hand."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from top_anime_openings.errors import InputError
from top_anime_openings.models import DEFAULT_TITLE, OutputConfig, ThemeType
from top_anime_openings.text import format_validation_error

MatchStatus = Literal["ok", "check", "missing"]
MatchNote = Literal[
    "ambiguous",
    "uncertain",
    "first_of_many",
    "counted_across_seasons",
    "not_an_opening",
    "not_found",
    "video_gone",
    "video_replaced",
]


class OtherVideo(BaseModel):
    """Another version of the same theme, used when the chosen one is gone."""

    video_id: int
    video_link: str
    video_size: int | None = None
    resolution: int | None = None


class Opening(BaseModel):
    """A theme on AnimeThemes and the video chosen for it."""

    theme_id: int
    theme_type: ThemeType
    sequence: int
    song: str
    song_native: str | None = None
    anime: str
    anime_romaji: str
    artists: list[str] = Field(default_factory=list)
    year: int | None = None
    season: str | None = None
    studios: list[str] = Field(default_factory=list)
    cover: str | None = None
    nsfw: bool = False
    spoiler: bool = False

    video_id: int
    video_link: str
    video_size: int | None = None
    resolution: int | None = None
    other_videos: list[OtherVideo] = Field(default_factory=list)


class ResolvedEntry(BaseModel):
    rank: int = Field(ge=1)
    title: str
    anime: str | None = None
    # A local video used instead of downloading.
    source: str | None = None
    status: MatchStatus = "missing"
    note: MatchNote | None = None
    opening: Opening | None = None
    alternatives: list[Opening] = Field(default_factory=list)
    # Second at which the excerpt starts. None finds the liveliest part.
    start: float | None = Field(default=None, ge=0)

    def use_another_video(self) -> bool:
        """Switch to another video of the same song: a version, or where it was used again."""
        if self.opening is None:
            return False
        if self.opening.other_videos:
            following, *rest = self.opening.other_videos
            changes = {**following.model_dump(), "other_videos": rest}
            self.opening = self.opening.model_copy(update=changes)
            return True
        gone = self.opening
        self.alternatives = [item for item in self.alternatives if item.theme_id != gone.theme_id]
        for item in self.alternatives:
            # Different songs can share a title, so the artist has to match too.
            if item.song.casefold() == gone.song.casefold() and set(item.artists) & set(
                gone.artists
            ):
                self.opening = item
                return True
        return False

    @property
    def usable(self) -> bool:
        return self.source is not None or self.opening is not None


class Lockfile(BaseModel):
    version: Literal[2] = 2
    title: str = DEFAULT_TITLE
    output: OutputConfig = Field(default_factory=OutputConfig)
    entries: list[ResolvedEntry] = Field(min_length=1)


def is_lockfile(path: Path) -> bool:
    return path.name.lower().endswith(".lock.json")


def write_lockfile(lockfile: Lockfile, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(lockfile.model_dump_json(indent=2), encoding="utf-8")


def read_lockfile(path: Path) -> Lockfile:
    try:
        return Lockfile.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise InputError(f"Cannot read {path}: {exc.strerror or exc}") from exc
    except (ValidationError, UnicodeDecodeError) as exc:
        detail = format_validation_error(exc) if isinstance(exc, ValidationError) else str(exc)
        raise InputError(f"{path.name}: {detail}. Run 'tao resolve' again.") from exc
