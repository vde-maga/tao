"""Motion graphics drawn over the video, written as ASS subtitles.

The default design is made of the openings themselves. A flat colour taken from
the video fills the screen, the position is cut out of it, and the opening
already plays inside the number until the camera goes through it. Captions look
like the credits of an opening: type straight on the picture, no boxes. A
``Style`` changes any part of it.

Everything is laid out on a canvas 1080 units high, so the design is the same at
every resolution. ASS can only move things at constant speed, so eased motion is
written out one frame at a time.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import combinations, pairwise
from pathlib import Path
from typing import Any

from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont

from top_anime_openings import fonts
from top_anime_openings.color import NEUTRAL
from top_anime_openings.style import (
    BUNDLED_FONTS,
    CardKey,
    Exit,
    Key,
    KeyEasing,
    Motion,
    NumberPiece,
    Piece,
    PieceName,
    Pose,
    Style,
)

CANVAS_HEIGHT = 1080
# Margin of the title of the intro.
MARGIN = 84
# Shorter clips would be mostly card.
MIN_CARD_CLIP_SECONDS = 4.0
# The longest part of a clip the card may take.
CARD_SHARE = 0.6
# Height of a capital, as a part of the type size.
CAP = 0.74
SIDE_PIECES: tuple[PieceName, ...] = ("studios", "season", "theme")
HALO_ALPHA = 0x60
SLIDE = 200
# Shortest time between two changes of direction of anything that can flash. Six
# changes a second make three flashes, the most that is safe for photosensitive people.
CALM_SECONDS = 1 / 6

Point = tuple[float, float]
Outline = list[tuple[str, list[Point]]]


@dataclass(frozen=True)
class Caption:
    rank: int
    song: str
    anime: str | None = None
    artists: Sequence[str] = ()
    studios: Sequence[str] = ()
    season: str | None = None
    theme: str | None = None


# --- type -----------------------------------------------------------------


class _OutlinePen(BasePen):  # type: ignore[misc]
    """Collect a glyph as drawing commands. BasePen turns every curve into cubics."""

    def __init__(self, glyphs: Any) -> None:
        super().__init__(glyphs)
        self.commands: Outline = []

    def _moveTo(self, pt: Point) -> None:
        self.commands.append(("m", [pt]))

    def _lineTo(self, pt: Point) -> None:
        self.commands.append(("l", [pt]))

    def _curveToOne(self, pt1: Point, pt2: Point, pt3: Point) -> None:
        self.commands.append(("b", [pt1, pt2, pt3]))


class Typeface:
    """A font, measured so that text can be placed and fitted exactly.

    Characters it lacks are taken from the bundled fonts, and measured there.
    """

    def __init__(self, font: fonts.Font) -> None:
        self.path = font.path
        self.bundled = font.bundled
        self.style = f"\\fn{font.family}\\b{int(font.bold)}"
        tables = TTFont(self.path, lazy=True)
        self._glyphs = tables.getGlyphSet()
        self._names: dict[int, str] = tables.getBestCmap()
        self._em = tables["head"].unitsPerEm
        ascent = descent = 0
        if "OS/2" in tables:
            ascent, descent = tables["OS/2"].usWinAscent, tables["OS/2"].usWinDescent
        if not ascent + descent:
            ascent, descent = tables["hhea"].ascent, -tables["hhea"].descent
        self.ascent = ascent / self._em
        self.descent = descent / self._em
        # libass measures font size from ascent to descent, not by the em square.
        self.line = self.ascent + self.descent

    def has(self, text: str) -> bool:
        return all(ord(char) in self._names for char in text)

    def _source(self, char: str) -> Typeface:
        if ord(char) in self._names:
            return self
        return next((face for face in (text_face(), display()) if ord(char) in face._names), self)

    def runs(self, text: str) -> list[tuple[Typeface, str]]:
        """Split the text by the font that each part is drawn with."""
        if self.has(text):
            return [(self, text)]
        result: list[tuple[Typeface, str]] = []
        for char in text:
            face = self._source(char)
            if result and result[-1][0] is face:
                result[-1] = (face, result[-1][1] + char)
            else:
                result.append((face, char))
        return result

    def width(self, text: str, size: float) -> float:
        total = 0.0
        for char in text:
            face = self._source(char)
            name = face._names.get(ord(char))
            if name is None:
                total += self._em
            elif face is self:
                total += self._glyphs[name].width
            else:
                total += face._glyphs[name].width * self._em / face._em
        return total * size / self._em

    def outline(self, text: str) -> Outline:
        """Return the shape of the text for a size of 1, with y pointing down."""
        result: Outline = []
        cursor = 0.0
        for char in text:
            glyph = self._glyphs[self._names[ord(char)]]
            pen = _OutlinePen(self._glyphs)
            glyph.draw(pen)
            for command, points in pen.commands:
                moved = [((x + cursor) / self._em, -y / self._em) for x, y in points]
                result.append((command, moved))
            cursor += glyph.width
        return result


@lru_cache(maxsize=32)
def _typeface(font: fonts.Font) -> Typeface:
    return Typeface(font)


def typeface(font_id: str) -> Typeface:
    return _typeface(fonts.find(font_id))


def display() -> Typeface:
    return typeface("dela-gothic-one")


def text_face() -> Typeface:
    return typeface("m-plus-1p")


def font_files(style: Style | None = None) -> list[Path]:
    """The files libass needs to draw this style. The bundled ones fill any gap."""
    used = sorted(style.font_ids() - set(BUNDLED_FONTS)) if style else []
    return [fonts.find(font_id).path for font_id in (*BUNDLED_FONTS, *used)]


def fit(
    face: Typeface, text: str, size: float, max_width: float, *, smallest: float = 0.55
) -> tuple[str, float]:
    """Shrink the text until it fits, and shorten it if that is not enough."""
    width = face.width(text, size)
    if width <= max_width:
        return text, size
    size *= max(smallest, max_width / width)
    if face.width(text, size) <= max_width * 1.001:
        return text, size
    while len(text) > 1 and face.width(text + "…", size) > max_width:
        text = text[:-1]
    return text.rstrip() + "…", size


def wrap(face: Typeface, text: str, size: float, max_width: float) -> list[str]:
    """Break text that is too long into two lines of similar length."""
    words = text.split()
    if len(words) < 2 or face.width(text, size) <= max_width:
        return [text]
    pairs = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    return list(min(pairs, key=lambda pair: max(face.width(line, size) for line in pair)))


def _plain(text: str) -> str:
    return " ".join(text.split())


def _escape_characters(text: str) -> str:
    # ASS has no escape for a backslash, so its full-width twin stands in.
    text = text.replace("\\", "\uff3c")
    return text.replace("{", "\\{").replace("}", "\\}")


def escape(text: str) -> str:
    return _escape_characters(_plain(text))


def _write(face: Typeface, text: str, size: float, visible: int | None = None) -> str:
    """The text as ASS. Characters past ``visible`` take their place without being seen."""
    runs = face.runs(text)
    switch = len(runs) > 1 or runs[0][0] is not face
    parts = []
    done = 0
    for source, run in runs:
        if switch:
            parts.append(f"{{{source.style}\\fs{source.line * size:.1f}}}")
        cut = len(run) if visible is None else max(0, min(len(run), visible - done))
        parts.append(_escape_characters(run[:cut]))
        if visible is not None and cut < len(run) and done + cut == max(0, visible):
            parts.append("{\\alpha&HFF&}")
        parts.append(_escape_characters(run[cut:]))
        done += len(run)
    return "".join(parts)


# --- motion ---------------------------------------------------------------


Curve = Callable[[float], float]


def _bezier(x1: float, y1: float, x2: float, y2: float) -> Curve:
    """The easing curve CSS calls cubic-bezier()."""

    def ease(progress: float) -> float:
        if progress <= 0 or progress >= 1:
            return min(1.0, max(0.0, progress))
        low, high = 0.0, 1.0
        for _ in range(24):
            t = (low + high) / 2
            x = 3 * (1 - t) ** 2 * t * x1 + 3 * (1 - t) * t**2 * x2 + t**3
            low, high = (t, high) if x < progress else (low, t)
        return 3 * (1 - t) ** 2 * t * y1 + 3 * (1 - t) * t**2 * y2 + t**3

    return ease


def _bounce(progress: float) -> float:
    """Fall and bounce three times."""
    if progress >= 1:
        return 1.0
    for limit, offset, floor in ((1, 0, 0.0), (2, 1.5, 0.75), (2.5, 2.25, 0.9375)):
        if progress < limit / 2.75:
            return 7.5625 * (progress - offset / 2.75) ** 2 + floor
    return 7.5625 * (progress - 2.625 / 2.75) ** 2 + 0.984375


# One curve to arrive, one to leave, one for the roll that does both.
ease_out = _bezier(0.16, 1, 0.3, 1)
ease_in = _bezier(0.7, 0, 0.84, 0)
ease_in_out = _bezier(0.76, 0, 0.24, 1)

# For each easing, how something arrives and how it leaves.
EASINGS: dict[str, tuple[Curve, Curve]] = {
    "smooth": (ease_out, ease_in),
    "gentle": (_bezier(0.33, 1, 0.68, 1), _bezier(0.32, 0, 0.67, 0)),
    "in_out": (ease_in_out, ease_in_out),
    "linear": (lambda p: p, lambda p: p),
    "overshoot": (_bezier(0.34, 1.56, 0.64, 1), _bezier(0.36, 0, 0.66, -0.56)),
    "bounce": (_bounce, lambda p: 1 - _bounce(1 - p)),
}


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, value))


# --- keyframes ------------------------------------------------------------


KEY_CURVES: dict[KeyEasing, Curve] = {
    "linear": lambda p: p,
    "in": ease_in,
    "out": ease_out,
    "in_out": ease_in_out,
    "overshoot": _bezier(0.34, 1.56, 0.64, 1),
    "anticipate": _bezier(0.36, 0, 0.66, -0.56),
    "bounce": _bounce,
    "hold": lambda p: 1.0 if p >= 1 else 0.0,
}
# Curves that go back and forth would make what they fade or cover flicker.
_WOBBLY = ("overshoot", "anticipate", "bounce")


def _between[K: Pose](keys: Sequence[K], progress: float) -> dict[str, float]:
    """The pose at a moment of a keyframed movement."""
    later = next((i for i, key in enumerate(keys) if key.at >= progress), len(keys) - 1)
    start, end = keys[max(0, later - 1)], keys[max(1, later)]
    local = _clamp((progress - start.at) / (end.at - start.at))
    moved = KEY_CURVES[end.easing](local)
    steady = local if end.easing in _WOBBLY else moved
    pose = {}
    for name in type(end).model_fields:
        if name in ("at", "easing"):
            continue
        a, b = getattr(start, name), getattr(end, name)
        done = steady if name == "opacity" else moved
        if name == "scale" and min(a, b) > 0.05:
            # Growing by a constant factor is what steady forward movement looks like.
            if max(a, b) / min(a, b) > 1.5:
                done = steady
            pose[name] = a * (b / a) ** done
        else:
            pose[name] = a + (b - a) * done
    return pose


def _calm[K: Pose](keys: Sequence[K], seconds: float, names: Sequence[str]) -> list[K]:
    """Leave out the keyframes that would make something flash."""
    kept = list(keys)
    for name in names:
        while True:
            turns: list[int] = []
            direction = 0.0
            for index in range(1, len(kept)):
                change = getattr(kept[index], name) - getattr(kept[index - 1], name)
                if change and direction and (change > 0) != (direction > 0):
                    turns.append(index - 1)
                direction = change or direction
            close = next(
                (
                    b
                    for a, b in pairwise(turns)
                    if (kept[b].at - kept[a].at) * seconds < CALM_SECONDS - 1e-6
                ),
                None,
            )
            if close is None:
                break
            del kept[close]
    return kept


def _calm_words(motion: Motion, seconds: float) -> list[Key]:
    return _calm(motion.keys, seconds, ("opacity",))


def _calm_card(keys: Sequence[CardKey], seconds: float) -> list[CardKey]:
    return _calm(keys, seconds, ("opacity", "scale", "x", "y"))


def calmed(style: Style) -> bool:
    """Whether some keyframes are left out for the sake of the eyes."""
    pieces = [getattr(style.pieces, name) for name in type(style.pieces).model_fields]
    motions = [style.entrance, style.exit, style.intro.motion]
    motions += [m for piece in pieces for m in (piece.entrance, piece.exit) if m]
    # How many keyframes each track has, and how many of them are used.
    tracks = [(len(m.keys), len(_calm_words(m, m.duration))) for m in motions if m.type == "custom"]
    card = style.card
    if card.arrival == "custom":
        tracks.append((len(card.enter_keys), len(_calm_card(card.enter_keys, card.enter))))
    if card.exit == "custom":
        tracks.append((len(card.leave_keys), len(_calm_card(card.leave_keys, card.leave))))
    return any(used < given for given, used in tracks)


# --- document -------------------------------------------------------------


def _color(rgb: str, channel: int = 1) -> str:
    return f"\\{channel}c&H{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}&"


def _alpha(value: int) -> str:
    return f"\\1a&H{value:02X}&\\3a&H{value:02X}&" if value > 0 else ""


def _time(seconds: float) -> str:
    centiseconds = max(0, round(seconds * 100))
    minutes, rest = divmod(centiseconds, 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{rest // 100:02d}.{rest % 100:02d}"


@dataclass
class _Canvas:
    width: float
    fps: float
    lines: list[str] = field(default_factory=list)

    height: float = CANVAS_HEIGHT

    def frame(self, seconds: float) -> int:
        return round(seconds * self.fps)

    def add(self, layer: int, first: int, last: int, tags: str, body: str) -> None:
        """Show something from frame ``first`` up to, but not including, ``last``."""
        if last > first:
            # Changing half a frame early keeps rounding from skipping a frame.
            start, end = (first - 0.5) / self.fps, (last - 0.5) / self.fps
            self.lines.append(
                f"Dialogue: {layer},{_time(start)},{_time(end)},Base,,0,0,0,,{{{tags}}}{body}"
            )

    def progress(self, first: int, last: int) -> Iterator[tuple[int, float]]:
        """Yield each frame of a movement and how much of it is done, ending at 1."""
        for frame in range(first, last):
            yield frame, (frame - first + 1) / (last - first)

    def stagger(self, seconds: float) -> int:
        return max(1, self.frame(seconds)) if seconds > 0 else 0

    def document(self) -> str:
        return "\n".join(
            [
                "[Script Info]",
                "ScriptType: v4.00+",
                f"PlayResX: {self.width:.0f}",
                f"PlayResY: {self.height:.0f}",
                "WrapStyle: 2",
                "ScaledBorderAndShadow: yes",
                "YCbCr Matrix: TV.709",
                "",
                "[V4+ Styles]",
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
                "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
                "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
                "Style: Base,M PLUS 1p,48,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,"
                "0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1",
                "",
                "[Events]",
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
                *self.lines,
                "",
            ]
        )


def _canvas(width: int, height: int, fps: float) -> _Canvas:
    return _Canvas(width=CANVAS_HEIGHT * width / height, fps=fps)


# --- the number -----------------------------------------------------------


@dataclass(frozen=True)
class _Number:
    """A position as a shape, centred on the screen."""

    contours: Outline
    # The middle of its thickest stroke, where the camera goes through.
    focus: Point
    thickness: float

    def path(
        self, scale: float = 1.0, shift: float = 0.0, across: float = 0.0, turn: float = 0.0
    ) -> str:
        fx, fy = self.focus
        cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        parts = []
        for command, points in self.contours:
            if turn:
                # Clockwise on screen, around the point the camera goes through.
                points = [
                    (fx + (x - fx) * cos - (y - fy) * sin, fy + (x - fx) * sin + (y - fy) * cos)
                    for x, y in points
                ]
            moved = " ".join(
                f"{fx + (x - fx) * scale + across:.0f} {fy + (y - fy) * scale + shift:.0f}"
                for x, y in points
            )
            parts.append(f"{command} {moved}")
        return " ".join(parts)


def _flatten(contours: Outline, steps: int = 8) -> list[list[Point]]:
    polygons: list[list[Point]] = []
    for command, points in contours:
        if command == "m":
            polygons.append([points[0]])
        elif command == "l":
            polygons[-1].append(points[0])
        else:
            a, (b, c, d) = polygons[-1][-1], points
            for step in range(1, steps + 1):
                t = step / steps
                weights = ((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t**2, t**3)
                polygons[-1].append(
                    (
                        sum(w * p[0] for w, p in zip(weights, (a, b, c, d), strict=True)),
                        sum(w * p[1] for w, p in zip(weights, (a, b, c, d), strict=True)),
                    )
                )
    return polygons


def _inside(point: Point, polygons: Sequence[Sequence[Point]]) -> bool:
    x, y = point
    winding = 0
    for polygon in polygons:
        for (x1, y1), (x2, y2) in zip(polygon, [*polygon[1:], polygon[0]], strict=True):
            if (y1 <= y) != (y2 <= y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                winding += 1 if y2 > y1 else -1
    return winding != 0


def _edge_distance(point: Point, polygons: Sequence[Sequence[Point]]) -> float:
    x, y = point
    nearest = math.inf
    for polygon in polygons:
        for (x1, y1), (x2, y2) in zip(polygon, [*polygon[1:], polygon[0]], strict=True):
            dx, dy = x2 - x1, y2 - y1
            length = dx * dx + dy * dy
            t = min(1.0, max(0.0, ((x - x1) * dx + (y - y1) * dy) / length)) if length else 0.0
            nearest = min(nearest, math.hypot(x - x1 - t * dx, y - y1 - t * dy))
    return nearest


@lru_cache(maxsize=256)
def _number(rank: int, width: float, face: Typeface, height: float) -> _Number:
    outline = face.outline(str(rank))
    points = [point for _, group in outline for point in group]
    left, right = min(p[0] for p in points), max(p[0] for p in points)
    top, bottom = min(p[1] for p in points), max(p[1] for p in points)
    size = min(height * CANVAS_HEIGHT / (bottom - top), 0.86 * width / (right - left))
    offset_x = width / 2 - size * (left + right) / 2
    offset_y = CANVAS_HEIGHT / 2 - size * (top + bottom) / 2
    contours = [
        (command, [(x * size + offset_x, y * size + offset_y) for x, y in group])
        for command, group in outline
    ]

    polygons = _flatten(contours)
    columns, rows = 48, 40
    x0, x1 = left * size + offset_x, right * size + offset_x
    y0, y1 = top * size + offset_y, bottom * size + offset_y
    grid = [
        (x0 + (x1 - x0) * (i + 0.5) / columns, y0 + (y1 - y0) * (j + 0.5) / rows)
        for i in range(columns)
        for j in range(rows)
    ]
    # A hairline font may have no point of the grid inside it.
    thickness, focus = max(
        ((_edge_distance(point, polygons), point) for point in grid if _inside(point, polygons)),
        default=(0.0, contours[0][1][0]),
    )
    return _Number(contours, focus, max(thickness, 12.0))


@dataclass(frozen=True)
class _CardFrames:
    rolls: bool
    # Frames at which the number is in place, starts to leave and is gone.
    landed: int
    leave: int
    gone: int


def _card_frames(
    style: Style, fps: float, duration: float, roll_from: int | None
) -> _CardFrames | None:
    card = style.card
    if card.look == "off" or duration < MIN_CARD_CLIP_SECONDS:
        return None
    rolls = (
        roll_from is not None
        and card.roll
        and duration >= MIN_CARD_CLIP_SECONDS + card.roll_seconds
    )
    enter = card.roll_seconds if rolls else card.enter
    # A long card on a short clip is played faster.
    pace = min(1.0, duration * CARD_SHARE / (enter + card.hold + card.leave))
    landed = round(enter * pace * fps)
    leave = landed + round(card.hold * pace * fps)
    return _CardFrames(rolls, landed, leave, leave + round(card.leave * pace * fps))


def card_phases(
    style: Style, *, fps: float, duration: float, roll_from: int | None = None
) -> tuple[float, float, float] | None:
    """How long the card takes to arrive, stands and takes to leave, in seconds."""
    frames = _card_frames(style, fps, duration, roll_from)
    if frames is None:
        return None
    return (
        frames.landed / fps,
        (frames.leave - frames.landed) / fps,
        (frames.gone - frames.leave) / fps,
    )


def card_seconds(
    style: Style, *, fps: float, duration: float, roll_from: int | None = None
) -> float:
    """Seconds from the start of a clip until the picture is fully uncovered."""
    frames = _card_frames(style, fps, duration, roll_from)
    return frames.gone / fps if frames else 0.0


def _ink(style: Style, ink: str, accent: str) -> str:
    if ink == "text":
        return style.colors.text[1:].upper()
    return accent if ink == "accent" else ink[1:].upper()


def _light(rgb: str) -> float:
    """How bright a colour looks, from 0 to 1."""
    red, green, blue = (int(rgb[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.3 * red + 0.59 * green + 0.11 * blue


def _card(
    canvas: _Canvas,
    style: Style,
    frames: _CardFrames,
    rank: int,
    accent: str,
    roll_from: int | None,
) -> None:
    """Cover the picture with the position, then get out of its way."""
    card = style.card
    face = typeface(style.font_id(card.font))
    if not face.has("0123456789"):
        face = display()
    number = _number(rank, canvas.width, face, card.size)
    paint = _color(_ink(style, card.color, accent))
    numeral = _color(_ink(style, card.numeral, accent))
    arrive, depart = EASINGS[card.easing]

    def show(
        first: int,
        last: int,
        hole: str,
        *,
        dx: float = 0.0,
        dy: float = 0.0,
        cut: float = 0.0,
        alpha: int = 0,
        through: int | None = None,
    ) -> None:
        screen = (
            f"m {cut:.0f} 0 l {canvas.width:.0f} 0 {canvas.width:.0f} {canvas.height}"
            f" {cut:.0f} {canvas.height}"
        )
        place = f"\\an7\\pos({0 - dx:.0f},{0 - dy:.0f})"
        fade = f"\\1a&H{alpha:02X}&" if alpha else ""
        if card.look == "window":
            canvas.add(20, first, last, f"{place}{paint}{fade}\\iclip({hole})\\p1", screen)
            return
        # While the camera flies through a solid number, it opens like a window.
        window = f"\\iclip({hole})" if through is not None else ""
        canvas.add(20, first, last, f"{place}{paint}{fade}{window}\\p1", screen)
        inside = f"\\1a&H{max(alpha, through or 0):02X}&" if alpha or through else ""
        canvas.add(21, first, last, f"{place}{numeral}{inside}\\clip({hole})\\p1", screen)

    def posed(frame: int, pose: dict[str, float], *, leaving: bool) -> None:
        x, y = pose["x"], pose["y"]
        hole = number.path(pose["scale"], shift=y, across=x, turn=pose["rotation"])
        # A solid number that grows past the screen opens like a window.
        through = round(255 * _clamp((pose["scale"] - 1) / 1.5)) if leaving else 0
        alpha = round(255 * (1 - _clamp(pose["opacity"])))
        show(frame, frame + 1, hole, dx=-x, dy=-y, alpha=alpha, through=through or None)

    if frames.rolls:
        assert roll_from is not None
        # The countdown rolls past like the reels of a counter and lands on this one.
        spacing = canvas.height * 1.02
        ranks = list(range(roll_from, rank - 1, -1))
        for frame, done in canvas.progress(0, frames.landed):
            position = ease_in_out(done) * (len(ranks) - 1)
            shapes = [
                _number(value, canvas.width, face, card.size).path(
                    shift=(index - position) * spacing
                )
                for index, value in enumerate(ranks)
                if abs(index - position) < 1.0
            ]
            show(frame, frame + 1, " ".join(shapes))
    elif card.arrival == "custom":
        keys = _calm_card(card.enter_keys, frames.landed / canvas.fps)
        for frame, done in canvas.progress(0, frames.landed):
            posed(frame, _between(keys, done), leaving=False)
    else:
        for frame, done in canvas.progress(0, frames.landed):
            show(frame, frame + 1, number.path(1.14 - 0.14 * arrive(done)))

    show(frames.landed, frames.leave, number.path())

    if card.exit == "custom":
        keys = _calm_card(card.leave_keys, (frames.gone - frames.leave) / canvas.fps)
        for frame, done in canvas.progress(frames.leave, frames.gone):
            posed(frame, _between(keys, done), leaving=True)
        return

    corners = [(x, y) for x in (0.0, canvas.width) for y in (0.0, canvas.height)]
    reach = max(math.dist(number.focus, corner) for corner in corners)
    zoom = math.log(1.15 * reach / number.thickness)
    # Fading and flying through with a wobbly curve would flash the screen.
    if card.easing in _WOBBLY and card.exit in ("zoom", "fade"):
        depart = ease_in
    for frame, done in canvas.progress(frames.leave, frames.gone):
        moved = depart(done)
        if card.exit == "zoom":
            # Growing by a constant factor is what steady forward movement looks like.
            hole = number.path(math.exp(zoom * moved))
            show(frame, frame + 1, hole, through=round(255 * _clamp(done * 1.6)))
        elif card.exit == "up":
            dy = canvas.height * moved
            show(frame, frame + 1, number.path(shift=-dy), dy=dy)
        elif card.exit == "left":
            dx = canvas.width * moved
            show(frame, frame + 1, number.path(across=-dx), dx=dx)
        elif card.exit == "wipe":
            show(frame, frame + 1, number.path(), cut=canvas.width * _clamp(moved))
        else:
            show(frame, frame + 1, number.path(), alpha=round(255 * _clamp(moved)))


# --- captions -------------------------------------------------------------


@dataclass(frozen=True)
class _Text:
    """One line of type and where it rests."""

    face: Typeface
    text: str
    size: float
    x: float
    baseline: float
    color: str
    align: str = "left"
    outline: float = 1.0
    halo: float = 1.0
    opacity: float = 1.0
    # Which piece of information this is.
    name: str = ""
    # A movement of its own.
    enter: Motion | None = None
    leave: Exit | None = None


def _line(
    canvas: _Canvas,
    item: _Text,
    outline_color: str,
    first: int,
    last: int,
    enter: Motion | None,
    leave: Motion | None,
) -> None:
    """A line of type that arrives, rests until ``last`` and leaves."""
    face, text, size = item.face, item.text, item.size
    ascent = max(source.ascent for source, _ in face.runs(text))
    top = item.baseline - ascent * size
    anchor = {"left": "\\an7", "center": "\\an8", "right": "\\an9"}[item.align]
    font = f"{anchor}{face.style}\\fs{face.line * size:.1f}"
    look = _color(item.color)
    border = max(2.0, size * 0.04) * item.outline
    if item.outline > 0:
        look += f"{_color(outline_color, 3)}\\bord{border:.1f}"
    base = round(255 * (1 - item.opacity))
    body = _write(face, text, size)

    width = face.width(text, size)
    start = item.x - width * {"left": 0.0, "center": 0.5, "right": 1.0}[item.align]
    # Room for the outline and for descenders, but not for the hidden line.
    above, below = (1.05, 0.3) if face.bundled else (max(1.05, ascent), max(0.3, face.descent))
    window = (
        f"\\clip(0,{item.baseline - size * above:.0f},{canvas.width:.0f},"
        f"{item.baseline + size * below:.0f})"
    )
    travel = size * (1.3 if face.bundled else above + below)

    enter_keys: list[Key] = []
    leave_keys: list[Key] = []

    def posed(frame: int, pose: dict[str, float], motion: Motion) -> None:
        """A frame of a keyframed movement."""
        scale, turn = max(0.0, pose["scale"]), pose["rotation"]
        x, y, head, extra = item.x + pose["x"], top + pose["y"], font, ""
        if abs(scale - 1) > 0.005 or abs(turn) > 0.05:
            # Grow and turn around the middle of the line.
            head = "\\an5" + font.removeprefix(anchor)
            x, y = start + width / 2 + pose["x"], y + face.line * size / 2
            extra = f"\\fscx{scale * 100:.0f}\\fscy{scale * 100:.0f}\\frz{-turn:.1f}"
        if pose["blur"] > 0.05:
            # libass softens the outline only, so the letters go without one.
            extra += f"\\bord0\\blur{pose['blur']:.1f}"
        elif item.outline > 0 and abs(scale - 1) > 0.005:
            extra += f"\\bord{border * scale:.1f}"
        alpha = round(255 - (255 - base) * _clamp(pose["opacity"]))
        tags = f"{head}\\pos({x:.1f},{y:.1f}){look}{extra}{_alpha(alpha)}"
        canvas.add(6, frame, frame + 1, tags + (window if motion.mask else ""), body)

    def moving(frame: int, motion: Motion, done: float, *, entering: bool) -> None:
        kind = motion.type
        if kind == "custom":
            posed(frame, _between(enter_keys if entering else leave_keys, done), motion)
            return
        arrive, depart = EASINGS[motion.easing]
        hidden = 1 - arrive(done) if entering else depart(done)
        # Words that fade do not flicker, however they move.
        faded = hidden
        if motion.easing in _WOBBLY:
            faded = 1 - done if entering else done
        x, y, extra, clip, shown = item.x, top, "", "", None
        head = font
        alpha = base
        if kind in ("left", "right", "fade", "pop"):
            alpha = round(255 - (255 - base) * (1 - _clamp(faded)))
        if kind in ("rise", "drop"):
            y = top + (1 if (kind == "drop") != entering else -1) * travel * hidden
            clip = window
        elif kind in ("left", "right"):
            x += (1 if (kind == "left") == entering else -1) * SLIDE * hidden
        elif kind == "pop":
            scale = max(1.0, 100 * (1 - 0.6 * hidden))
            extra = f"\\fscx{scale:.0f}\\fscy{scale:.0f}"
            head = "\\an5" + font.removeprefix(anchor)
            x, y = start + width / 2, top + face.line * size / 2
        elif kind == "typewriter":
            shown = round(len(text) * (1 - _clamp(hidden)))
        elif kind == "wipe":
            pad = size * 0.2
            span = width + 2 * pad
            left, right = start - pad, start - pad + span
            if entering:
                right = left + span * (1 - _clamp(hidden))
            else:
                left += span * _clamp(hidden)
            clip = (
                f"\\clip({left:.0f},{item.baseline - size * 1.25:.0f},"
                f"{right:.0f},{item.baseline + size * 0.5:.0f})"
            )
        written = body if shown is None else _write(face, text, size, shown)
        canvas.add(
            6,
            frame,
            frame + 1,
            f"{head}\\pos({x:.0f},{y:.1f}){look}{extra}{_alpha(alpha)}{clip}",
            written,
        )

    enters = enter is not None and enter.type != "none"
    leaves = leave is not None and leave.type != "none"
    enter_frames = canvas.frame(enter.duration) if enter and enters else 0
    exit_frames = canvas.frame(leave.duration) if leave and leaves else 0
    if last - exit_frames <= first + enter_frames and enter_frames + exit_frames:
        # Too short a stay: move faster, but be seen.
        pace = max(0, last - first - 1) / (enter_frames + exit_frames)
        enter_frames, exit_frames = int(enter_frames * pace), int(exit_frames * pace)
    settled, leaving = first + enter_frames, last - exit_frames
    if enter and enter.type == "custom":
        enter_keys = _calm_words(enter, enter_frames / canvas.fps)
    if leave and leave.type == "custom":
        leave_keys = _calm_words(leave, exit_frames / canvas.fps)

    if enter:
        for frame, done in canvas.progress(first, settled):
            moving(frame, enter, done, entering=True)
    if item.halo > 0:
        # A soft dark halo that follows the letters keeps them readable on white.
        alpha = round(255 - (255 - HALO_ALPHA) * item.halo * item.opacity)
        halo = f"{_color(outline_color)}{_color(outline_color, 3)}{_alpha(alpha)}\\bord14\\blur16"
        fade_in = 200 if enters else 0
        fade_out = 150 if leave and leave.type not in ("none", "rise", "drop") else 0
        fade = f"\\fad({fade_in},{fade_out})" if fade_in or fade_out else ""
        canvas.add(5, settled, leaving, f"{font}\\pos({item.x:.0f},{top:.1f}){halo}{fade}", body)
    canvas.add(
        6, settled, leaving, f"{font}\\pos({item.x:.0f},{top:.1f}){look}{_alpha(base)}", body
    )
    if leave:
        for frame, done in canvas.progress(leaving, last):
            moving(frame, leave, done, entering=False)


Rect = tuple[float, float, float, float]


@dataclass
class _Composition:
    """Where every word of a caption rests."""

    # In the order in which they arrive.
    items: list[_Text]
    # The main block, and the other areas that have words in them.
    block: Rect | None
    others: list[Rect]
    # How far the block can move across and down.
    free: Point = (0.0, 0.0)


def _cased(piece: Piece | NumberPiece, text: str) -> str:
    text = _plain(text)
    if piece.case == "upper":
        return text.upper()
    return text.lower() if piece.case == "lower" else text


def _content(caption: Caption, style: Style, name: PieceName) -> list[str]:
    piece: Piece = getattr(style.pieces, name)
    if not piece.show:
        return []
    if name == "studios":
        values = list(caption.studios[:2])
        if style.layout.details == "together":
            values = [", ".join(values)]
    else:
        value = {
            "song": caption.song,
            "anime": caption.anime,
            "artists": ", ".join(caption.artists),
            "season": caption.season,
            "theme": caption.theme,
            "text": style.pieces.text.content,
        }[name]
        values = [value or ""]
    return [cased for value in values if (cased := _cased(piece, value))]


def _overlap(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _compose(
    caption: Caption, style: Style, width: float, accent: str, shrink: float = 1.0
) -> _Composition:
    layout, pieces, first = style.layout, style.pieces, style.first
    height = CANVAS_HEIGHT
    mx, my, spacing = layout.margin_x, layout.margin_y, layout.spacing
    special = first.enabled and caption.rank == 1
    # Number one is credited larger than the rest.
    unit = (first.scale if special else 1.0) * shrink

    def text_item(
        name: PieceName, face: Typeface, text: str, size: float, x: float, y: float, align: str
    ) -> _Text:
        piece: Piece = getattr(pieces, name)
        ink = piece.color
        if special and name == "song" and first.color != "same":
            ink = first.color
        color = _ink(style, ink, accent)
        return _Text(
            face,
            text,
            size,
            x,
            y,
            color,
            align,
            piece.outline,
            piece.halo,
            piece.opacity,
            name,
            piece.entrance,
            piece.exit,
        )

    def face_of(piece: Piece | NumberPiece) -> Typeface:
        return typeface(style.font_id(piece.font))

    apart = SIDE_PIECES if layout.details == "apart" else ()
    side: list[tuple[PieceName, Typeface, str, float]] = [
        (name, face_of(getattr(pieces, name)), text, getattr(pieces, name).size * shrink)
        for name in layout.order
        if name in apart
        for text in _content(caption, style, name)
    ]
    side_width = 0.0
    if side:
        widest = max(face.width(text, size) for _, face, text, size in side)
        side_width = min(widest, width * 0.22)
        factor = side_width / widest if widest else 1.0
        side = [(name, face, text, size * factor) for name, face, text, size in side]
    side_space = side_width + 60 if side else 0.0

    number = pieces.number
    number_face = face_of(number)
    label = _cased(number, f"{number.prefix}{caption.rank}{number.suffix}")
    beside = number.show and number.place == "beside"
    above = number.show and number.place == "above"
    song_size = pieces.song.size * unit
    # The number is as tall as the lines next to it, so its width depends on them.
    three_lines = song_size * CAP + (
        pieces.anime.size * unit * 1.28 * spacing + pieces.artists.size * unit * 1.28 * spacing
    )
    estimate = number_face.width(label, three_lines / CAP * number.scale) if beside else 0.0
    gap = layout.gap * unit if beside else 0.0
    room = width - 2 * mx - estimate - gap
    if side:
        room -= side_width + 60
    room = min(room, layout.width * width - estimate - gap)
    if room < width * 0.07 and shrink > 0.3:
        # Type so large that hardly a word would fit next to the number.
        return _compose(caption, style, width, accent, shrink * 0.85)
    room = max(room, width * 0.05)

    rows: list[tuple[PieceName, Typeface, str, float]] = []
    for name in layout.order:
        if name in apart or (name == "text" and pieces.text.place != "block"):
            continue
        piece: Piece = getattr(pieces, name)
        face, size = face_of(piece), piece.size * unit
        for text in _content(caption, style, name):
            lines = wrap(face, text, size, room) if name == "song" else [text]
            if len(lines) > 1:
                size *= 0.82
            rows += [(name, face, line, size) for line in lines]

    tight = display()
    gaps = [size * (1.02 if face is tight else 1.28) * spacing for _, face, _, size in rows[1:]]
    text_height = sum(gaps) + rows[0][3] * CAP if rows else 0.0

    number_size = 0.0
    if number.show:
        if beside:
            tall = min(three_lines, sum(gaps) + rows[0][3] * CAP) if rows else 0.0
            number_size = max(tall, song_size) / CAP * number.scale
        else:
            number_size = song_size * (1.4 if above else 2.0) / CAP * number.scale
        wide = number_face.width(label, number_size)
        number_size *= min(1.0, width * 0.6 / wide, (height - 2 * my) / (number_size * CAP))
    number_width = number_face.width(label, number_size) if number.show else 0.0
    number_height = number_size * CAP

    fitted = [(name, face, *fit(face, text, size, room)) for name, face, text, size in rows]
    text_width = max((face.width(text, size) for _, face, text, size in fitted), default=0.0)
    if not rows:
        gap = 0.0
    air = 26 * unit * spacing if above and rows else 0.0
    if beside:
        block_height = max(text_height, number_height)
        block_width = number_width + gap + text_width
    elif above:
        block_height = number_height + air + text_height
        block_width = max(number_width, text_width)
    else:
        block_height, block_width = text_height, text_width

    side_gaps = [size * 1.28 * spacing for _, _, _, size in side[1:]]
    side_height = sum(side_gaps) + side[0][3] * CAP if side else 0.0
    tallest = max(block_height, side_height)
    if tallest > height - 2 * my and shrink > 0.3:
        return _compose(caption, style, width, accent, shrink * (height - 2 * my) / tallest * 0.97)

    side_left = layout.x > 0.5
    low = mx + (side_space if side and side_left else 0.0)
    high = width - mx - block_width - (side_space if side and not side_left else 0.0)
    free_x = width - 2 * mx - block_width
    left = min(max(mx + layout.x * free_x, low), max(low, high))
    free_y = height - 2 * my - block_height
    bottom = (height - my) - (1 - layout.y) * free_y
    descent = 0.25 * (rows[-1][3] if rows else number_size * 0.3)

    # Words placed in a corner stay there; the captions make way for them.
    others: list[Rect] = []
    # Where the number stands when it has a corner of its own.
    corner: tuple[float, float, str] | None = None
    if number.show and not beside and not above:
        vertical, horizontal = number.place.split("-")
        x = width - mx if horizontal == "right" else mx
        y = height - my if vertical == "bottom" else my + number_height
        start = x - number_width if horizontal == "right" else x
        area = (start, y - number_height, start + number_width, y)
        others.append(area)
        corner = (x, y, horizontal)
        if block_height and _overlap(
            (left, bottom - block_height, left + block_width, bottom + descent), area
        ):
            if vertical == "bottom":
                bottom = max(my + block_height, area[1] - 24 - descent)
            else:
                bottom = min(height - my, area[3] + 24 + block_height)
    block: Rect | None = None
    if block_width and block_height:
        block = (left, bottom - block_height, left + block_width, bottom + descent)

    items: list[_Text] = []
    number_color = first.color if special and first.color != "same" else number.color

    def number_item(x: float, y: float, align: str) -> _Text:
        return _Text(
            number_face,
            label,
            number_size,
            x,
            y,
            _ink(style, number_color, accent),
            align,
            number.outline,
            number.halo,
            number.opacity,
            "number",
            number.entrance,
            number.exit,
        )

    align = layout.align
    if beside:
        if align == "right":
            items.append(number_item(left + block_width, bottom, "right"))
            area_left, area_right = left, left + text_width
        else:
            items.append(number_item(left, bottom, "left"))
            area_left = left + number_width + gap
            area_right = area_left + text_width
    else:
        area_left, area_right = left, left + block_width
        if above:
            across = {"left": left, "center": left + block_width / 2, "right": left + block_width}
            items.append(number_item(across[align], bottom - text_height - air, align))
        elif corner:
            items.append(number_item(*corner))

    x = {"left": area_left, "center": (area_left + area_right) / 2, "right": area_right}[align]
    y = bottom - sum(gaps)
    for index, (name, face, text, size) in enumerate(fitted):
        items.append(text_item(name, face, text, size, x, y, align))
        if index < len(gaps):
            y += gaps[index]

    if side:
        edge = mx if side_left else width - mx
        side_bottom = max(bottom, my + side_height)
        y = side_bottom - sum(side_gaps)
        for index, (name, face, text, size) in enumerate(side):
            items.append(
                text_item(name, face, text, size, edge, y, "left" if side_left else "right")
            )
            if index < len(side_gaps):
                y += side_gaps[index]
        span = (edge, edge + side_width) if side_left else (edge - side_width, edge)
        others.append((span[0], side_bottom - side_height, span[1], side_bottom + descent))

    signature = _content(caption, style, "text") if pieces.text.place != "block" else []
    if signature:
        place = pieces.text.place
        face = face_of(pieces.text)
        text, size = fit(face, signature[0], pieces.text.size, width * 0.45)
        wide = face.width(text, size)
        horizontal = place.rpartition("-")[2] if "-" in place else "center"
        x = {"left": mx, "center": width / 2, "right": width - mx}[horizontal]
        start = x - wide * {"left": 0.0, "center": 0.5, "right": 1.0}[horizontal]
        at_top = place.startswith("top")
        y = my + size * CAP if at_top else height - my
        obstacles = [*others, *([block] if block else [])]
        for _ in obstacles:
            area = (start, y - size * CAP, start + wide, y + size * 0.25)
            hit = next((other for other in obstacles if _overlap(area, other)), None)
            if hit is None:
                break
            y = hit[3] + size * CAP + 16 if at_top else hit[1] - size * 0.25 - 16
        y = _clamp(y, my + size * CAP, height - my)
        items.append(text_item("text", face, text, size, x, y, horizontal))
        others.append((start, y - size * CAP, start + wide, y + size * 0.25))

    # What one whole step of the position moves the block by.
    free = (max(0.0, free_x), max(0.0, free_y))
    return _Composition(items, block, others, free)


def _windows(canvas: _Canvas, style: Style, first: int, last: int) -> list[tuple[int, int]]:
    """When the captions are on screen."""
    timing = style.timing
    length = canvas.frame(timing.seconds)
    if timing.show == "start":
        return [(first, min(last, first + length))]
    if timing.show == "ends" and 2 * length < last - first:
        return [(first, first + length), (last - length, last)]
    return [(first, last)]


def _rounded(width: float, height: float, radius: float) -> str:
    w, h = round(width), round(height)
    r = round(min(radius, width / 2, height / 2))
    if r <= 0:
        return f"m 0 0 l {w} 0 {w} {h} 0 {h}"
    k = round(r * 0.45)
    return (
        f"m {r} 0 l {w - r} 0 b {w - k} 0 {w} {k} {w} {r} l {w} {h - r} "
        f"b {w} {h - k} {w - k} {h} {w - r} {h} l {r} {h} b {k} {h} 0 {h - k} 0 {h - r} "
        f"l 0 {r} b 0 {k} {k} 0 {r} 0"
    )


def _background(
    canvas: _Canvas,
    style: Style,
    composition: _Composition,
    accent: str,
    windows: list[tuple[int, int]],
) -> None:
    background = style.background
    areas = [*composition.others, *([composition.block] if composition.block else [])]
    if background.type == "none" or not areas:
        return
    pad = background.padding
    if background.type == "box":
        boxes = [(a[0] - pad, a[1] - pad, a[2] + pad, a[3] + pad) for a in areas]
    else:
        # A band across the whole screen, down or up to the nearest edge.
        main = composition.block or areas[0]
        if main[1] + main[3] >= canvas.height:
            top = min(a[1] for a in areas if (a[1] + a[3]) >= canvas.height) - pad
            boxes = [(0.0, top, canvas.width, canvas.height)]
        else:
            edge = max(a[3] for a in areas if (a[1] + a[3]) < canvas.height) + pad
            boxes = [(0.0, 0.0, canvas.width, edge)]
    color = _color(_ink(style, background.color, accent))
    alpha = round(255 * (1 - background.opacity))
    radius = background.radius if background.type == "box" else 0.0
    enter, leave = style.entrance, style.exit
    fade_in = round(1000 * enter.duration) if enter.type != "none" else 0
    fade_out = round(1000 * leave.duration) if leave.type != "none" else 0
    for first, last in windows:
        begin = first + canvas.frame(enter.delay)
        end = last - canvas.frame(leave.delay)
        for x0, y0, x1, y1 in boxes:
            x0, y0 = max(0.0, x0), max(0.0, y0)
            x1, y1 = min(canvas.width, x1), min(canvas.height, y1)
            tags = f"\\an7\\pos({x0:.0f},{y0:.0f}){color}\\1a&H{alpha:02X}&\\bord0"
            if fade_in or fade_out:
                tags += f"\\fad({fade_in},{fade_out})"
            canvas.add(4, begin, end, f"{tags}\\p1", _rounded(x1 - x0, y1 - y0, radius))


def _caption(
    canvas: _Canvas, style: Style, caption: Caption, accent: str, first: int, last: int
) -> None:
    composition = _compose(caption, style, canvas.width, accent)
    windows = _windows(canvas, style, first, last)
    _background(canvas, style, composition, accent, windows)
    outline = style.colors.outline[1:].upper()
    step_in = canvas.stagger(style.entrance.stagger)
    step_out = canvas.stagger(style.exit.stagger)
    count = len(composition.items)
    for start, end in windows:
        middle = start + (end - start) // 2
        for index, item in enumerate(composition.items):
            # A movement of its own also has its own time, apart from the others.
            enter, leave = item.enter or style.entrance, item.leave or style.exit
            begin = start + canvas.frame(enter.delay) + (0 if item.enter else index * step_in)
            later = 0 if item.leave else (count - 1 - index) * step_out
            over = end - canvas.frame(leave.delay) - later
            # However long the delays, every line is on screen for a while.
            begin = min(begin, max(start, middle))
            over = max(over, min(end, middle + 1))
            _line(canvas, item, outline, begin, over, enter, leave)


def _progress(canvas: _Canvas, style: Style, accent: str, first: int, last: int) -> None:
    line = style.progress
    if not line.show or last <= first:
        return
    y = canvas.height - line.thickness if line.place == "bottom" else 0
    milliseconds = round(1000 * (last - first) / canvas.fps)
    tags = (
        f"\\an7\\pos(0,{y:.0f}){_color(_ink(style, line.color, accent))}\\bord0"
        f"\\fscx0\\t(0,{milliseconds},\\fscx100)\\p1"
    )
    canvas.add(8, first, last, tags, _rounded(canvas.width, line.thickness, 0))


# --- documents ------------------------------------------------------------


def clip_overlay(
    caption: Caption,
    *,
    width: int,
    height: int,
    fps: float,
    duration: float,
    color: str,
    card: bool,
    roll_from: int | None = None,
    style: Style | None = None,
) -> str:
    """The number card, when wanted, and the credits of one opening.

    ``color`` is the accent of this clip, see ``Style.accent``.
    """
    style = style or Style()
    canvas = _canvas(width, height, fps)
    last = canvas.frame(duration)
    first = 0
    frames = _card_frames(style, fps, duration, roll_from) if card else None
    if frames:
        _card(canvas, style, frames, caption.rank, color, roll_from)
        first = frames.gone
    _caption(canvas, style, caption, color, first, last)
    _progress(canvas, style, color, first, last)
    return canvas.document()


@dataclass(frozen=True)
class CaptionLayout:
    # The area of the main captions and how far it can move, as parts of the screen.
    box: Rect | None
    free: Point
    # The piece each line shows, in the order in which they arrive.
    layers: list[str]


def caption_layout(caption: Caption, *, width: int, height: int, style: Style) -> CaptionLayout:
    canvas_width = CANVAS_HEIGHT * width / height
    composition = _compose(caption, style, canvas_width, NEUTRAL)
    layers = [item.name for item in composition.items]
    if composition.block is None:
        return CaptionLayout(None, (0.0, 0.0), layers)
    x0, y0, x1, y1 = composition.block
    box = (x0 / canvas_width, y0 / CANVAS_HEIGHT, x1 / canvas_width, y1 / CANVAS_HEIGHT)
    free = (composition.free[0] / canvas_width, composition.free[1] / CANVAS_HEIGHT)
    return CaptionLayout(box, free, layers)


def motion_span(style: Style, layers: Sequence[str], *, entering: bool) -> float:
    """Seconds from the first line that moves until the last one is done."""
    shared = style.entrance if entering else style.exit
    longest = 0.0
    for index, name in enumerate(layers):
        piece = getattr(style.pieces, name)
        own = piece.entrance if entering else piece.exit
        motion = own or shared
        turn = index if entering else len(layers) - 1 - index
        wait = 0.0 if own else turn * motion.stagger
        moving = 0.0 if motion.type == "none" else motion.duration
        longest = max(longest, motion.delay + wait + moving)
    return longest


def _poster_lines(
    face: Typeface, title: str, width: float, height: float
) -> list[tuple[str, float]]:
    """Break the title so that, with every line filling the width, it covers most."""
    words = title.split()[:14]
    best: tuple[float, list[tuple[str, float]]] = (-1.0, [])
    for count in range(1, min(4, len(words)) + 1):
        for cuts in combinations(range(1, len(words)), count - 1):
            edges = [0, *cuts, len(words)]
            lines = [" ".join(words[a:b]) for a, b in pairwise(edges)]
            sizes = [min(height * 0.62, width / face.width(line, 1.0)) for line in lines]
            shrink = min(1.0, height / (sum(sizes) * 0.98))
            sizes = [size * shrink for size in sizes]
            area = sum(
                size * face.width(line, size) for line, size in zip(lines, sizes, strict=True)
            )
            # One tiny line next to a giant one reads as a mistake.
            score = area * min(1.0, 0.55 + min(sizes) / max(sizes))
            if score > best[0]:
                best = (score, list(zip(lines, sizes, strict=True)))
    return best[1]


def intro_overlay(
    title: str,
    *,
    width: int,
    height: int,
    fps: float,
    duration: float,
    style: Style | None = None,
    color: str = NEUTRAL,
) -> str:
    """The title as a poster, set over the pictures of the openings."""
    style = style or Style()
    intro = style.intro
    canvas = _canvas(width, height, fps)
    last = canvas.frame(duration)
    face = typeface(style.font_id(intro.font))
    if intro.case != "as_is":
        title = title.upper() if intro.case == "upper" else title.lower()
    # Other fonts may reach further than the one the line height was chosen for.
    leading = 0.98 if face.bundled else 1.15
    lines = _poster_lines(face, title, canvas.width - 2 * MARGIN, canvas.height - 2 * MARGIN)
    fill = intro.size * min(1.0, 0.98 / leading)
    lines = [(text, size * fill) for text, size in lines]
    total = sum(size * leading for _, size in lines)
    y = {
        "top": MARGIN,
        "middle": (canvas.height - total) / 2,
        "bottom": canvas.height - MARGIN - total,
    }[intro.position]
    x = {"left": MARGIN, "center": canvas.width / 2, "right": canvas.width - MARGIN}[intro.align]
    title_color = _ink(style, intro.color, color)
    # Two-tone pictures are dark enough for any light type. Real ones need help,
    # and so does type too close to a flat colour.
    help_needed = intro.treatment == "dimmed"
    if intro.treatment == "flat":
        help_needed = abs(_light(title_color) - _light(color) * intro.brightness) < 0.3
    edge = 1.0 if help_needed else 0.0
    stagger = canvas.stagger(intro.motion.stagger)
    for index, (text, size) in enumerate(lines):
        begin = min(last - 1, 2 + canvas.frame(intro.motion.delay) + index * stagger)
        item = _Text(
            face,
            text,
            size,
            x,
            y + size * 0.86,
            title_color,
            intro.align,
            outline=edge,
            halo=edge,
        )
        _line(canvas, item, style.colors.outline[1:].upper(), begin, last, intro.motion, None)
        y += size * leading
    return canvas.document()
