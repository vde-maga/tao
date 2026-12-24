"""Turn a matched ranking into the final video."""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
import threading
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx

from top_anime_openings import download, ffmpeg, overlay
from top_anime_openings.cache import evict_media
from top_anime_openings.color import NEUTRAL, pick_distinct, video_colors
from top_anime_openings.errors import (
    CancelledError,
    DiskSpaceError,
    DownloadError,
    InputError,
    MediaError,
    VideoGoneError,
)
from top_anime_openings.highlight import find_highlight
from top_anime_openings.lockfile import Lockfile, Opening, ResolvedEntry
from top_anime_openings.models import OutputConfig, TransitionMode

Stage = Literal["download", "render", "join"]
MIN_CLIP_SECONDS = 1.0
# Share of the progress bar each stage takes.
_SHARES: dict[Stage, tuple[float, float]] = {
    "download": (0.0, 0.40),
    "render": (0.40, 0.95),
    "join": (0.95, 1.0),
}
# Finished videos take about 0.7 MB per second in 1080p; busy ones take more.
_VIDEO_BYTES_PER_SECOND = 1_200_000
_SOUND_BYTES_PER_SECOND = 192_000
_UNKNOWN_VIDEO_BYTES = 80_000_000


@dataclass(frozen=True)
class Progress:
    stage: Stage
    # Position in the stage, for messages such as "2 of 10".
    current: int
    total: int
    label: str
    fraction: float


OnProgress = Callable[[Progress], None]


@dataclass(frozen=True)
class MakeResult:
    output: Path
    duration: float
    entries: int
    # Positions that had to be left out, and the code of the reason.
    skipped: dict[int, str] = field(default_factory=dict)


@dataclass
class _Clip:
    entry: ResolvedEntry
    source: Path
    has_audio: bool
    fps: float | None
    source_duration: float
    start: float
    duration: float
    colors: list[str]
    color: str = NEUTRAL


class _Reporter:
    def __init__(self, on_progress: OnProgress | None) -> None:
        self._on_progress = on_progress
        self._lock = threading.Lock()
        self._highest = 0.0

    def __call__(self, stage: Stage, current: int, total: int, label: str, done: float) -> None:
        if self._on_progress is None:
            return
        low, high = _SHARES[stage]
        with self._lock:
            self._highest = max(self._highest, low + (high - low) * min(1.0, done))
            self._on_progress(Progress(stage, current, total, label, self._highest))


def _check(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise CancelledError("cancelled")


def _label(entry: ResolvedEntry) -> str:
    return entry.opening.song if entry.opening else entry.title


def _check_disk(
    entries: list[ResolvedEntry], output: OutputConfig, cache_dir: Path, output_dir: Path
) -> None:
    """Make sure everything fits, removing older downloads if that is what it takes."""
    downloads = sum(
        entry.opening.video_size or _UNKNOWN_VIDEO_BYTES
        for entry in entries
        if entry.opening
        and not entry.source
        and not download.cached_video(cache_dir, entry.opening)
    )
    seconds = output.intro_seconds + len(entries) * (output.excerpt_seconds or 95)
    picture = _VIDEO_BYTES_PER_SECOND * output.width * output.height / (1920 * 1080)
    # The clips and the joined video exist at the same time.
    rendering = int(seconds * (2 * picture + _SOUND_BYTES_PER_SECOND))

    # Downloads and videos may be on different disks.
    if cache_dir.stat().st_dev == output_dir.stat().st_dev:
        needs = [(output_dir, downloads + rendering)]
    else:
        needs = [(cache_dir, downloads), (output_dir, rendering)]

    keep = {str(entry.opening.video_id) for entry in entries if entry.opening}
    for directory, needed in needs:
        missing = needed - shutil.disk_usage(directory).free
        if missing > 0 and directory.stat().st_dev == cache_dir.stat().st_dev:
            evict_media(cache_dir, missing, keep)
        free = shutil.disk_usage(directory).free
        if free < needed:
            raise DiskSpaceError(
                f"Not enough disk space in {directory}: about {needed / 1e9:.1f} GB needed, "
                f"{free / 1e9:.1f} GB free"
            )


def _fetch(
    entries: list[ResolvedEntry],
    cache_dir: Path,
    report: _Reporter,
    cancel: threading.Event | None,
) -> tuple[list[tuple[ResolvedEntry, Path]], dict[int, str]]:
    """Get every video. One that cannot be had is left out instead of ending the work."""
    sources: dict[int, Path] = {}
    skipped: dict[int, str] = {}
    total = len(entries)
    failures = 0
    queue = list(entries)
    retried: set[int] = set()
    with download.new_client() as client:
        while queue:
            _check(cancel)
            entry = queue.pop(0)
            done = total - len(queue) - 1
            report("download", done + 1, total, _label(entry), done / total)
            if entry.source is not None:
                sources[entry.rank] = Path(entry.source)
                continue

            def on_bytes(
                received: int, size: int | None, done: int = done, label: str = _label(entry)
            ) -> None:
                part = received / size if size else 0.0
                report("download", done + 1, total, label, (done + part) / total)

            try:
                sources[entry.rank] = _fetch_any(entry, cache_dir, client, on_bytes, cancel)
            except (VideoGoneError, MediaError) as exc:
                skipped[entry.rank] = exc.code
            except DownloadError as exc:
                failures += 1
                # Failing again and again is the connection, not the video. Trying
                # again later continues from here.
                if failures >= 3 or total == 1:
                    raise
                if entry.rank in retried:
                    skipped[entry.rank] = exc.code
                else:
                    # The server may have recovered once the others are done.
                    retried.add(entry.rank)
                    queue.append(entry)
                continue
            failures = 0
    return [(entry, sources[entry.rank]) for entry in entries if entry.rank in sources], skipped


def _fetch_any(
    entry: ResolvedEntry,
    cache_dir: Path,
    client: httpx.Client,
    on_bytes: download.ByteProgress,
    cancel: threading.Event | None,
) -> Path:
    while True:
        assert entry.opening is not None
        try:
            return download.download_video(
                entry.opening, cache_dir, client, on_bytes=on_bytes, cancel=cancel
            )
        except (VideoGoneError, MediaError):
            if not entry.use_another_video():
                raise


def _plan(
    entry: ResolvedEntry,
    source: Path,
    output: OutputConfig,
    cache_dir: Path,
    cancel: threading.Event | None,
) -> _Clip:
    info = ffmpeg.probe(source)
    length = min(output.excerpt_seconds or info.duration, info.duration)
    cached = (
        download.media_dir(cache_dir, entry.opening)
        if entry.opening and entry.source is None
        else None
    )
    if entry.start is not None:
        start = min(entry.start, max(0.0, info.duration - MIN_CLIP_SECONDS))
        length = min(length, info.duration - start)
    elif not info.has_audio:
        start = max(0.0, (info.duration - length) / 2)
    else:
        start = find_highlight(source, info.duration, length, cache_dir=cached, cancel=cancel)
    return _Clip(
        entry,
        source,
        info.has_audio,
        info.fps,
        info.duration,
        start,
        length,
        video_colors(source, cache_dir=cached, cancel=cancel),
    )


def _intro_shots(
    clips: list[_Clip], duration: float, countdown: bool, cuts: int | None = None
) -> list[ffmpeg.Shot]:
    """Pick moments of the openings, keeping number one a secret in a countdown."""
    shown = [clip for clip in clips if clip.entry.rank != 1 or not countdown] or clips
    return [
        ffmpeg.Shot(shown[index].source, shown[index].source_duration * moment, shown[index].color)
        for index, moment in ffmpeg.intro_moments(len(shown), duration, cuts)
    ]


def _common_fps(clips: list[_Clip]) -> int:
    """Use the frame rate of most sources, so that motion stays smooth."""
    votes = Counter(
        24 if clip.fps < 24.5 else 25 if clip.fps < 27 else 30 if clip.fps < 45 else 60
        for clip in clips
        if clip.fps
    )
    return votes.most_common(1)[0][0] if votes else 24


def _details(opening: Opening) -> tuple[list[str], str | None, str]:
    """The studios, the season and the type of an opening, as written on screen."""
    season = f"{opening.season.capitalize()} " if opening.season else ""
    return (
        opening.studios[:2],
        f"{season}{opening.year}" if opening.year else None,
        f"{opening.theme_type}{opening.sequence}",
    )


def caption_of(entry: ResolvedEntry) -> overlay.Caption:
    opening = entry.opening
    if opening is None:
        return overlay.Caption(entry.rank, entry.title, entry.anime)
    return overlay.Caption(
        entry.rank, opening.song, opening.anime, opening.artists, *_details(opening)
    )


def make_video(
    lockfile: Lockfile,
    destination: Path,
    *,
    cache_dir: Path,
    on_progress: OnProgress | None = None,
    cancel: threading.Event | None = None,
) -> MakeResult:
    """Download, cut, caption and join every entry. All entries must be usable."""
    try:
        return _make(lockfile, destination, cache_dir, on_progress, cancel)
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise DiskSpaceError(f"The disk is full: {exc}") from exc
        raise


def _make(
    lockfile: Lockfile,
    destination: Path,
    cache_dir: Path,
    on_progress: OnProgress | None,
    cancel: threading.Event | None,
) -> MakeResult:
    output = lockfile.output
    entries = sorted(lockfile.entries, key=lambda item: item.rank, reverse=output.countdown)
    missing = [entry for entry in entries if not entry.usable]
    if missing:
        names = ", ".join(f"#{entry.rank} {entry.title}" for entry in missing)
        raise InputError(f"No opening chosen for: {names}")

    destination = destination.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    _check_disk(entries, output, cache_dir, destination.parent)
    report = _Reporter(on_progress)

    sources, skipped = _fetch(entries, cache_dir, report, cancel)

    # Work next to the destination: the system's temporary folder may be small.
    with tempfile.TemporaryDirectory(prefix=".tao-", dir=destination.parent) as directory:
        work_dir = Path(directory)
        fonts = work_dir / ffmpeg.FONTS_DIR
        fonts.mkdir()
        for font in overlay.font_files(output.style):
            shutil.copy(font, fonts)

        clips: list[_Clip] = []
        for index, (entry, source) in enumerate(sources):
            _check(cancel)
            report("render", index + 1, len(sources), _label(entry), 0.05 * index / len(sources))
            try:
                clips.append(_plan(entry, source, output, cache_dir, cancel))
            except MediaError as exc:
                skipped[entry.rank] = exc.code
        if not clips:
            raise VideoGoneError("None of the videos can be used.", sorted(skipped))

        fps = output.fps or _common_fps(clips)
        colors = pick_distinct([clip.colors for clip in clips])
        for clip, color in zip(clips, colors, strict=True):
            clip.duration = ffmpeg.frame_exact(clip.duration, fps)
            clip.color = color

        joined = work_dir / "joined.mp4"
        duration = _render(lockfile.title, clips, output, fps, joined, work_dir, report, cancel)
        os.replace(joined, destination)

    return MakeResult(output=destination, duration=duration, entries=len(clips), skipped=skipped)


def transition(
    output: OutputConfig, durations: list[float], fps: int
) -> tuple[TransitionMode, float]:
    """How parts of these lengths follow each other, and for how long they blend."""
    mode = output.transition_mode
    length = min(output.transition_duration, min(durations) / 3)
    if mode == "crossfade":
        length = ffmpeg.frame_exact(length, fps)
    if length < 0.05 or (mode == "crossfade" and len(durations) == 1):
        length = 0.0
        mode = "number" if mode == "number" else "none"
    return mode, length


def _render(
    title: str,
    clips: list[_Clip],
    output: OutputConfig,
    fps: int,
    joined: Path,
    work_dir: Path,
    report: _Reporter,
    cancel: threading.Event | None,
) -> float:
    intro = ffmpeg.frame_exact(output.intro_seconds, fps) if output.intro_seconds > 0 else 0.0
    durations = ([intro] if intro else []) + [clip.duration for clip in clips]
    mode, length = transition(output, durations, fps)
    fade = length if mode == "fade" else 0.0
    # Even hard cuts get a few milliseconds, or the sound clicks.
    audio_fade = {"crossfade": 0.0, "fade": length, "none": 0.03}.get(mode, 0.08)
    ending = min(0.8, clips[-1].duration / 3)

    style = output.style
    for index, clip in enumerate(clips):
        clip.color = style.accent(index, clip.color)

    names: list[Path] = []
    if intro:
        (work_dir / "intro.ass").write_text(
            overlay.intro_overlay(
                title,
                width=output.width,
                height=output.height,
                fps=fps,
                duration=intro,
                style=style,
                color=clips[0].color,
            ),
            encoding="utf-8",
        )
        names.append(work_dir / "intro.mov")
        ffmpeg.render_intro(
            names[0],
            output,
            fps=fps,
            duration=intro,
            shots=_intro_shots(clips, intro, output.countdown, style.intro.cuts),
            music=(clips[0].source, clips[0].start) if clips[0].has_audio else None,
            overlay="intro.ass",
            work_dir=work_dir,
            video_fade=(0.0, fade),
            cancel=cancel,
            treatment=style.intro.treatment,
            brightness=style.intro.brightness,
        )

    # Before number one the last positions roll by, if this is a countdown.
    roll_from = min(style.card.roll_length, clips[0].entry.rank) if len(clips) > 2 else None
    seconds = [0.0] * len(clips)
    total_seconds = sum(clip.duration for clip in clips)

    def render(index: int) -> Path:
        clip = clips[index]
        last = index == len(clips) - 1
        path = work_dir / f"clip{index:03d}.mov"
        path.with_suffix(".ass").write_text(
            overlay.clip_overlay(
                caption_of(clip.entry),
                width=output.width,
                height=output.height,
                fps=fps,
                duration=clip.duration,
                color=clip.color,
                card=mode == "number",
                roll_from=roll_from if clip.entry.rank == 1 and last else None,
                style=style,
            ),
            encoding="utf-8",
        )

        def on_seconds(done: float) -> None:
            seconds[index] = min(done, clip.duration)
            finished = sum(
                value >= item.duration for value, item in zip(seconds, clips, strict=True)
            )
            report(
                "render",
                min(finished + 1, len(clips)),
                len(clips),
                _label(clip.entry),
                0.05 + 0.95 * sum(seconds) / total_seconds,
            )

        ffmpeg.render_clip(
            clip.source,
            path,
            output,
            fps=fps,
            start=clip.start,
            duration=clip.duration,
            has_audio=clip.has_audio,
            overlay=path.with_suffix(".ass").name,
            work_dir=work_dir,
            video_fade=(fade, ending if last else fade),
            audio_fade=(audio_fade, ending if last else audio_fade),
            on_seconds=on_seconds,
            cancel=stop,
        )
        on_seconds(clip.duration)
        return path

    # x264 uses several cores itself; a few clips at once fill the rest.
    workers = max(1, min(4, (os.cpu_count() or 1) // 4))
    stop = cancel or threading.Event()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = [pool.submit(render, index) for index in range(len(clips))]
        try:
            names += [job.result() for job in jobs]
        except BaseException:
            for job in jobs:
                job.cancel()
            stop.set()
            raise

    duration = sum(durations)
    if mode == "crossfade":
        duration -= length * (len(durations) - 1)

    def on_join(done: float) -> None:
        report("join", len(clips), len(clips), title, done / duration)

    on_join(0.0)
    if mode == "crossfade":
        ffmpeg.join_clips_crossfade(
            names,
            durations,
            joined,
            output,
            fps=fps,
            overlap=length,
            title=title,
            work_dir=work_dir,
            on_seconds=on_join,
            cancel=cancel,
        )
    else:
        ffmpeg.join_clips(
            names,
            joined,
            output,
            title=title,
            work_dir=work_dir,
            on_seconds=on_join,
            cancel=cancel,
        )
    on_join(duration)
    return duration
