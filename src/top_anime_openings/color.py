"""Take the colour of an opening from its own pictures."""

from __future__ import annotations

import colorsys
import tempfile
import threading
from collections.abc import Sequence
from pathlib import Path

from top_anime_openings.cache import read_json, write_json
from top_anime_openings.errors import RenderError
from top_anime_openings.ffmpeg import run_ffmpeg

ALGORITHM = 2
WIDTH, HEIGHT = 32, 18
HUES = 18
# For openings without colour: the white of paper.
NEUTRAL = "F1EFE9"


def _pixels(video: Path, cancel: threading.Event | None) -> bytes:
    with tempfile.TemporaryDirectory(prefix="tao-color-") as directory:
        raw = Path(directory) / "frames.rgb"
        # Key frames alone are plenty, and far quicker to decode.
        source = ["-skip_frame", "nokey", "-i", str(video), "-an", "-fps_mode", "passthrough"]
        scale = f"scale={WIDTH}:{HEIGHT}:flags=area,format=rgb24"
        run_ffmpeg([*source, "-vf", scale, "-f", "rawvideo", str(raw)], cancel=cancel)
        return raw.read_bytes()


def signature_colors(pixels: bytes) -> list[str]:
    """Return colours found in the pictures that stand out from them, best first.

    The dominant colour would vanish against its own video, so the best one is
    as far from it as possible while still belonging to the opening.
    """
    weights = [0.0] * HUES
    sums = [[0.0, 0.0, 0.0] for _ in range(HUES)]
    for index in range(0, len(pixels) - 2, 3):
        hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in pixels[index : index + 3]))
        if saturation < 0.35 or value < 0.25:
            continue
        slot = int(hue * HUES) % HUES
        weight = saturation * value
        weights[slot] += weight
        for channel, amount in enumerate((hue, saturation, value)):
            sums[slot][channel] += amount * weight

    total = len(pixels) / 3
    present = [slot for slot in range(HUES) if weights[slot] > 0.002 * total]
    if not present:
        return [NEUTRAL]
    main = max(present, key=lambda slot: weights[slot])

    def contrast(slot: int) -> float:
        apart = abs(slot - main) / HUES
        return min(apart, 1 - apart) * weights[slot] ** 0.25

    colors = []
    for slot in sorted(present, key=contrast, reverse=True):
        hue, saturation, _ = (amount / weights[slot] for amount in sums[slot])
        colors.append(_flat(hue, saturation))
    if contrast(present[0]) == 0 and len(present) == 1:
        # A video of a single colour gets the opposite one.
        colors = [_flat((main + 0.5) / HUES + 0.5, 0.8)]
    return colors


def _flat(hue: float, saturation: float) -> str:
    """Clean the colour up as poster ink: vivid, and never too dark to notice."""
    saturation = min(0.92, max(0.75, saturation))
    red, green, blue = colorsys.hsv_to_rgb(hue % 1, saturation, 0.97)
    luminance = 0.3 * red + 0.59 * green + 0.11 * blue
    if luminance < 0.42:
        # Pure blues and purples look black next to white type.
        lift = (0.42 - luminance) / (1 - luminance)
        red, green, blue = (channel + (1 - channel) * lift for channel in (red, green, blue))
    return f"{round(red * 255):02X}{round(green * 255):02X}{round(blue * 255):02X}"


def _hue_distance(left: str, right: str) -> float:
    hues = [
        colorsys.rgb_to_hsv(*(int(color[i : i + 2], 16) / 255 for i in (0, 2, 4)))[0]
        for color in (left, right)
    ]
    distance = abs(hues[0] - hues[1])
    return min(distance, 1 - distance)


def pick_distinct(options: Sequence[Sequence[str]]) -> list[str]:
    """Choose one colour each, so that neighbours do not look alike."""
    chosen: list[str] = []
    for colors in options:
        chosen.append(
            next(
                (c for c in colors if not chosen or _hue_distance(c, chosen[-1]) > 0.09), colors[0]
            )
        )
    return chosen


def video_colors(
    video: Path, *, cache_dir: Path | None = None, cancel: threading.Event | None = None
) -> list[str]:
    cache = cache_dir / f"colors-{ALGORITHM}.json" if cache_dir else None
    cached = read_json(cache) if cache else None
    if cached is not None and cached.get("colors"):
        return [str(color) for color in cached["colors"]]
    try:
        colors = signature_colors(_pixels(video, cancel))
    except RenderError:
        return [NEUTRAL]
    if cache:
        write_json(cache, {"colors": colors})
    return colors
