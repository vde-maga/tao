"""Everything the user can change about how the video looks and moves.

The defaults are the design of the program: a style that changes nothing renders
exactly what was rendered before there were styles. Sizes and distances are in
units of a canvas 1080 high, durations in seconds, colours ``#RRGGBB``.
"""

from __future__ import annotations

from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

BEAT = 0.25
# Keyframes of one movement.
MAX_KEYS = 12

BUNDLED_FONTS = ("dela-gothic-one", "m-plus-1p")
USER_FONT = r"font-[0-9a-f]{16}\.(ttf|otf)"

Color = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
FontId = Annotated[str, StringConstraints(pattern=rf"^({'|'.join(BUNDLED_FONTS)}|{USER_FONT})$")]
# "display" and "text" follow the two faces of the style.
FontChoice = Literal["display", "text"] | FontId
# "text" and "accent" follow the colours of the style.
Ink = Literal["text", "accent"] | Color
Case = Literal["as_is", "upper", "lower"]
Align = Literal["left", "center", "right"]
Easing = Literal["smooth", "gentle", "in_out", "linear", "overshoot", "bounce"]
MotionType = Literal[
    "rise", "drop", "left", "right", "fade", "pop", "typewriter", "wipe", "custom", "none"
]  # fmt: skip
# How a keyframed movement goes from one point to the next.
KeyEasing = Literal[
    "linear", "in", "out", "in_out", "overshoot", "anticipate", "bounce", "hold"
]  # fmt: skip
PieceName = Literal["song", "anime", "artists", "studios", "season", "theme", "text"]
NumberPlace = Literal["beside", "above", "top-left", "top-right", "bottom-left", "bottom-right"]
TextPlace = Literal[
    "block", "top-left", "top", "top-right", "bottom-left", "bottom", "bottom-right"
]  # fmt: skip

PIECE_ORDER: tuple[PieceName, ...] = (
    "song",
    "anime",
    "artists",
    "studios",
    "season",
    "theme",
    "text",
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fonts(_Model):
    display: FontId = "dela-gothic-one"
    text: FontId = "m-plus-1p"


class Colors(_Model):
    accent_from: Literal["video", "fixed", "palette"] = "video"
    accent: Color = "#FF8A3C"
    palette: list[Color] = Field(
        default_factory=lambda: ["#FF8A3C", "#43EAD0", "#FFD21F", "#FF5C8A"],
        min_length=2,
        max_length=8,
    )
    text: Color = "#FFFFFF"
    outline: Color = "#000000"


class Pose(_Model):
    """One point of a keyframed movement: how far from rest, and how big and solid."""

    # From 0, where the movement starts, to 1, where it ends.
    at: float = Field(ge=0, le=1)
    x: float = Field(default=0, ge=-1920, le=1920)
    y: float = Field(default=0, ge=-1080, le=1080)
    scale: float = Field(default=1, ge=0, le=8)
    rotation: float = Field(default=0, ge=-720, le=720)
    opacity: float = Field(default=1, ge=0, le=1)
    # How the movement arrives here from the point before.
    easing: KeyEasing = "linear"

    def resting(self) -> bool:
        return (self.x, self.y, self.scale, self.rotation, self.opacity) == (0, 0, 1, 0, 1)


class Key(Pose):
    blur: float = Field(default=0, ge=0, le=30)

    def resting(self) -> bool:
        return super().resting() and not self.blur


class CardKey(Pose):
    """x and y move the whole card; the rest shapes its number."""

    # Large enough to fly through.
    scale: float = Field(default=1, ge=0, le=100)


def _whole[Point: Pose](keys: list[Point]) -> list[Point]:
    moments = [key.at for key in keys]
    if moments[0] != 0 or moments[-1] != 1 or any(a >= b for a, b in pairwise(moments)):
        raise ValueError("keyframes must go from 0 to 1, each later than the one before")
    return keys


class Motion(_Model):
    """How words arrive. ``keys`` are used when the type is "custom"."""

    type: MotionType = "rise"
    duration: float = Field(default=2 * BEAT, ge=0.1, le=3)
    easing: Easing = "smooth"
    # Between one line and the next.
    stagger: float = Field(default=BEAT / 4, ge=0, le=1)
    delay: float = Field(default=0, ge=0, le=5)
    keys: list[Key] = Field(
        default_factory=lambda: [Key(at=0, y=130, opacity=0), Key(at=1, easing="out")],
        min_length=2,
        max_length=MAX_KEYS,
    )
    # Keyframed words stay hidden outside their own line.
    mask: bool = False

    @field_validator("keys")
    @classmethod
    def _timeline(cls, keys: list[Key]) -> list[Key]:
        return _whole(keys)

    @model_validator(mode="after")
    def _rest(self) -> Self:
        if not self.keys[-1].resting():
            raise ValueError("an entrance ends at rest")
        return self


class Exit(Motion):
    """How words leave: from rest to the last keyframe."""

    type: MotionType = "drop"
    duration: float = Field(default=BEAT, ge=0.1, le=3)
    stagger: float = Field(default=0, ge=0, le=1)
    keys: list[Key] = Field(
        default_factory=lambda: [Key(at=0), Key(at=1, y=130, opacity=0, easing="in")],
        min_length=2,
        max_length=MAX_KEYS,
    )

    @model_validator(mode="after")
    def _rest(self) -> Self:
        if not self.keys[0].resting():
            raise ValueError("an exit starts at rest")
        return self


class TitleMotion(Motion):
    stagger: float = Field(default=BEAT / 3, ge=0, le=1)


class Piece(_Model):
    """One piece of information written on the picture."""

    show: bool = True
    font: FontChoice = "text"
    size: float = Field(default=60, ge=16, le=260)
    color: Ink = "text"
    case: Case = "as_is"
    # Times the usual width. 0 removes the outline.
    outline: float = Field(default=1, ge=0, le=3)
    halo: float = Field(default=1, ge=0, le=1)
    opacity: float = Field(default=1, ge=0.1, le=1)
    # A movement of its own, instead of the one all lines share.
    entrance: Motion | None = None
    exit: Exit | None = None


class SongPiece(Piece):
    font: FontChoice = "display"
    size: float = Field(default=104, ge=16, le=260)


class DetailPiece(Piece):
    size: float = Field(default=42, ge=16, le=260)


class TextPiece(DetailPiece):
    """Words of the user's own, such as a signature."""

    content: str = Field(default="", max_length=80)
    place: TextPlace = "top-right"


class NumberPiece(_Model):
    show: bool = True
    font: FontChoice = "display"
    # Times the size that matches the lines next to it.
    scale: float = Field(default=1, ge=0.4, le=2)
    color: Ink = "accent"
    case: Case = "as_is"
    outline: float = Field(default=1, ge=0, le=3)
    halo: float = Field(default=1, ge=0, le=1)
    opacity: float = Field(default=1, ge=0.1, le=1)
    prefix: str = Field(default="", max_length=12)
    suffix: str = Field(default="", max_length=12)
    place: NumberPlace = "beside"
    entrance: Motion | None = None
    exit: Exit | None = None


class Pieces(_Model):
    number: NumberPiece = Field(default_factory=NumberPiece)
    song: SongPiece = Field(default_factory=SongPiece)
    anime: Piece = Field(default_factory=Piece)
    artists: Piece = Field(default_factory=Piece)
    studios: DetailPiece = Field(default_factory=DetailPiece)
    season: DetailPiece = Field(default_factory=DetailPiece)
    theme: DetailPiece = Field(default_factory=DetailPiece)
    text: TextPiece = Field(default_factory=TextPiece)


class Layout(_Model):
    # Where the captions sit in the space left by the margins: 0 0 is top left.
    x: float = Field(default=0, ge=0, le=1)
    y: float = Field(default=1, ge=0, le=1)
    align: Align = "left"
    margin_x: float = Field(default=84, ge=24, le=300)
    margin_y: float = Field(default=84, ge=24, le=240)
    # Times the usual distance between lines.
    spacing: float = Field(default=1, ge=0.8, le=1.8)
    # Between the number and the words next to it.
    gap: float = Field(default=34, ge=0, le=120)
    # Widest the captions may be, as a part of the screen.
    width: float = Field(default=1, ge=0.3, le=1)
    # Whether studio, season and type stand in a column of their own.
    details: Literal["apart", "together"] = "apart"
    order: list[PieceName] = Field(default_factory=lambda: list(PIECE_ORDER))

    @field_validator("order")
    @classmethod
    def _every_piece_once(cls, value: list[PieceName]) -> list[PieceName]:
        if len(set(value)) != len(value):
            raise ValueError("a piece is listed twice")
        return [*value, *(name for name in PIECE_ORDER if name not in value)]


class Background(_Model):
    type: Literal["none", "box", "bar"] = "none"
    color: Ink = "#000000"
    opacity: float = Field(default=0.75, ge=0.1, le=1)
    radius: float = Field(default=0, ge=0, le=60)
    padding: float = Field(default=28, ge=0, le=80)


class Timing(_Model):
    show: Literal["all", "start", "ends"] = "all"
    seconds: float = Field(default=5, ge=1, le=30)


class Card(_Model):
    """The position between two openings."""

    look: Literal["window", "solid", "off"] = "window"
    color: Ink = "accent"
    # Colour of a solid number.
    numeral: Ink = "text"
    font: FontChoice = "display"
    # Height of the number as a part of the screen.
    size: float = Field(default=0.84, ge=0.3, le=0.95)
    enter: float = Field(default=BEAT, ge=0.1, le=2)
    hold: float = Field(default=2 * BEAT, ge=0, le=3)
    leave: float = Field(default=2 * BEAT, ge=0.15, le=2)
    arrival: Literal["settle", "custom"] = "settle"
    exit: Literal["zoom", "up", "left", "wipe", "fade", "custom"] = "zoom"
    # Keyframes of a "custom" arrival and exit.
    enter_keys: list[CardKey] = Field(
        default_factory=lambda: [CardKey(at=0, scale=1.14), CardKey(at=1, easing="out")],
        min_length=2,
        max_length=MAX_KEYS,
    )
    leave_keys: list[CardKey] = Field(
        default_factory=lambda: [CardKey(at=0), CardKey(at=1, scale=40, easing="in")],
        min_length=2,
        max_length=MAX_KEYS,
    )
    easing: Easing = "smooth"
    # The countdown that rolls to number one.
    roll: bool = True
    roll_length: int = Field(default=5, ge=2, le=10)
    roll_seconds: float = Field(default=6 * BEAT, ge=0.5, le=4)

    @field_validator("enter_keys", "leave_keys")
    @classmethod
    def _timeline(cls, keys: list[CardKey]) -> list[CardKey]:
        return _whole(keys)

    @model_validator(mode="after")
    def _rest(self) -> Self:
        if not (self.enter_keys[-1].resting() and self.leave_keys[0].resting()):
            raise ValueError("the card arrives at rest and leaves from rest")
        return self


class Intro(_Model):
    """The title at the start. Its length is in the output settings."""

    font: FontChoice = "display"
    color: Ink = "text"
    case: Case = "as_is"
    # Times the size that fills the screen.
    size: float = Field(default=1, ge=0.3, le=1)
    position: Literal["top", "middle", "bottom"] = "middle"
    align: Align = "left"
    motion: TitleMotion = Field(default_factory=TitleMotion)
    # None picks the number of cuts from the length. Never more than two a second.
    cuts: int | None = Field(default=None, ge=1, le=24)
    treatment: Literal["two_tone", "dimmed", "flat"] = "two_tone"
    brightness: float = Field(default=0.8, ge=0.2, le=1)


class Emphasis(_Model):
    """How number one stands out."""

    enabled: bool = True
    scale: float = Field(default=1.22, ge=1, le=1.6)
    color: Literal["same"] | Ink = "same"


class ProgressLine(_Model):
    show: bool = False
    place: Literal["bottom", "top"] = "bottom"
    thickness: float = Field(default=10, ge=3, le=40)
    color: Ink = "accent"


class Style(_Model):
    version: Literal[1] = 1
    fonts: Fonts = Field(default_factory=Fonts)
    colors: Colors = Field(default_factory=Colors)
    pieces: Pieces = Field(default_factory=Pieces)
    layout: Layout = Field(default_factory=Layout)
    background: Background = Field(default_factory=Background)
    timing: Timing = Field(default_factory=Timing)
    entrance: Motion = Field(default_factory=Motion)
    exit: Exit = Field(default_factory=Exit)
    card: Card = Field(default_factory=Card)
    intro: Intro = Field(default_factory=Intro)
    first: Emphasis = Field(default_factory=Emphasis)
    progress: ProgressLine = Field(default_factory=ProgressLine)

    def accent(self, index: int, video_color: str) -> str:
        """The accent, as RRGGBB, of the clip played in position ``index``."""
        colors = self.colors
        if colors.accent_from == "fixed":
            return colors.accent[1:].upper()
        if colors.accent_from == "palette":
            return colors.palette[index % len(colors.palette)][1:].upper()
        return video_color

    def font_id(self, choice: str) -> str:
        if choice == "display":
            return self.fonts.display
        return self.fonts.text if choice == "text" else choice

    def font_ids(self) -> set[str]:
        """Every font this style may draw with."""
        pieces = self.pieces
        choices = [getattr(pieces, name).font for name in ("number", *PIECE_ORDER)]
        choices += ["display", "text", self.card.font, self.intro.font]
        return {self.font_id(choice) for choice in choices}
