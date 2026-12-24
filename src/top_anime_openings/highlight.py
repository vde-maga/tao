"""Find the liveliest part of an opening from its loudness."""

from __future__ import annotations

import sys
import tempfile
import threading
from array import array
from itertools import accumulate, pairwise
from operator import mul
from pathlib import Path

from top_anime_openings.cache import read_json, write_json
from top_anime_openings.errors import RenderError
from top_anime_openings.ffmpeg import run_ffmpeg

ALGORITHM = 2
SAMPLE_RATE = 8000
FRAME_SECONDS = 0.25


def _loudness(video: Path, cancel: threading.Event | None) -> list[float]:
    """Return the relative loudness (0 to 1) of each quarter second."""
    with tempfile.TemporaryDirectory(prefix="tao-audio-") as directory:
        pcm = Path(directory) / "audio.pcm"
        run_ffmpeg(
            ["-i", str(video), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", str(pcm)],
            cancel=cancel,
        )
        samples = array("h", pcm.read_bytes())
    if sys.byteorder != "little":
        samples.byteswap()

    size = int(SAMPLE_RATE * FRAME_SECONDS)
    frames = [samples[i : i + size] for i in range(0, len(samples), size)]
    levels = [(sum(map(mul, frame, frame)) / len(frame)) ** 0.5 for frame in frames]
    peak = max(levels, default=0.0)
    return [level / peak for level in levels] if peak > 0 else []


def choose_start(levels: list[float], duration: float, excerpt: float) -> float:
    """Pick the start of the loudest, busiest stretch, avoiding the edges."""
    latest = duration - excerpt
    fallback = max(0.0, min(duration * 0.3, latest))
    width = round(excerpt / FRAME_SECONDS)
    # Skip title cards at the start and the closing sponsor-style ending.
    first = round(min(8.0, latest / 3) / FRAME_SECONDS)
    last = min(len(levels) - width, int(max(latest - 3.0, latest / 2) / FRAME_SECONDS))
    if last < first:
        return round(fallback, 2)

    energy = [0.0, *accumulate(levels)]
    onsets = [0.0, 0.0, *accumulate(max(0.0, b - a) for a, b in pairwise(levels))]
    middle = duration * 0.45

    def score(frame: int) -> float:
        end = frame + width
        distance = abs(frame * FRAME_SECONDS - middle) / duration
        return (
            energy[end] - energy[frame] + 2 * (onsets[end] - onsets[frame])
        ) / width - 0.05 * distance

    return round(max(range(first, last + 1), key=score) * FRAME_SECONDS, 2)


def find_highlight(
    video: Path,
    duration: float,
    excerpt: float,
    *,
    cache_dir: Path | None = None,
    cancel: threading.Event | None = None,
) -> float:
    """Return the second at which the excerpt should start."""
    if excerpt >= duration:
        return 0.0
    cache = cache_dir / f"highlight-{ALGORITHM}-{excerpt:g}.json" if cache_dir else None
    cached = read_json(cache) if cache else None
    if cached is not None and isinstance(cached.get("start"), int | float):
        return float(cached["start"])

    try:
        levels = _loudness(video, cancel)
    except RenderError:
        # A video without usable sound can still be shown.
        levels = []
    start = choose_start(levels, duration, excerpt)
    if cache:
        write_json(cache, {"start": start})
    return start
