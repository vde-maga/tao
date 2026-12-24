from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from top_anime_openings.style import Style

TransitionMode = Literal["number", "fade", "crossfade", "none"]
ThemeType = Literal["OP", "ED", "IN"]

MAX_ENTRIES = 100
DEFAULT_TITLE = "Top Anime Openings"

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class OutputConfig(BaseModel):
    width: int = Field(default=1920, ge=16, le=7680, multiple_of=2)
    height: int = Field(default=1080, ge=16, le=4320, multiple_of=2)
    # None picks the frame rate most of the sources already use.
    fps: int | None = Field(default=None, ge=1, le=120)
    crf: int = Field(default=20, ge=0, le=51)
    preset: Text = "veryfast"
    audio_bitrate: Text = "192k"
    intro_seconds: float = Field(default=3.5, ge=0, le=30)
    transition_mode: TransitionMode = "number"
    transition_duration: float = Field(default=0.5, ge=0, le=5)
    # None uses each opening from start to end.
    excerpt_seconds: float | None = Field(default=15.0, ge=1, le=600)
    # True plays the last position first and number one at the end.
    countdown: bool = False
    style: Style = Field(default_factory=Style)

    @model_validator(mode="after")
    def _landscape(self) -> Self:
        if self.width * 3 < self.height * 4:
            raise ValueError("the picture must be at least as wide as 4:3")
        return self


class StyleFile(BaseModel):
    """A look saved from the builder, with the settings of the output it goes with."""

    model_config = ConfigDict(extra="forbid")

    style: Style = Field(default_factory=Style)
    transition_mode: TransitionMode | None = None
    transition_duration: float | None = Field(default=None, ge=0, le=5)
    intro_seconds: float | None = Field(default=None, ge=0, le=30)

    def apply(self, output: OutputConfig) -> OutputConfig:
        changes = {name: value for name, value in self if value is not None}
        return output.model_copy(update=changes)


class RankingEntry(BaseModel):
    """One line of the user's list, before it is matched to a real opening."""

    rank: int = Field(ge=1)
    title: Text
    anime: str | None = None
    theme_type: ThemeType | None = None
    sequence: int | None = Field(default=None, ge=1)
    source: str | None = None

    @field_validator("anime", "source")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def _theme_needs_anime(self) -> Self:
        if (self.theme_type or self.sequence) and self.anime is None:
            raise ValueError("theme_type and sequence require anime")
        return self


class Ranking(BaseModel):
    title: Text = DEFAULT_TITLE
    output: OutputConfig = Field(default_factory=OutputConfig)
    entries: list[RankingEntry] = Field(min_length=1, max_length=MAX_ENTRIES)

    @model_validator(mode="after")
    def _unique_ranks(self) -> Self:
        ranks = [entry.rank for entry in self.entries]
        if len(set(ranks)) != len(ranks):
            raise ValueError("two entries have the same rank")
        self.entries.sort(key=lambda entry: entry.rank)
        return self
