"""Small renders that show what a style will look like.

They go through the same overlay code and ffmpeg filters as the video itself,
from small copies of the openings so that each one takes a moment at most.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import threading
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from top_anime_openings import download, ffmpeg, overlay
from top_anime_openings.cache import read_json
from top_anime_openings.color import ALGORITHM, pick_distinct, video_colors
from top_anime_openings.errors import CancelledError, InputError, MediaError, TaoError
from top_anime_openings.lockfile import Opening, ResolvedEntry
from top_anime_openings.make import caption_of, transition
from top_anime_openings.models import OutputConfig
from top_anime_openings.style import Style

UPLOAD_NAME = r"[0-9a-f]{32}\.(mp4|mkv|webm|mov|avi|m4v)"
FILE_NAME = r"[0-9a-f]{24}\.(png|mp4)"
# Height of the small copies the previews are cut from.
PROXY_HEIGHT = 540
STILL_HEIGHT = 540
CLIP_HEIGHT = 360
MAX_RENDERS = 80
MAX_PROXY_BYTES = 300 * 1024 * 1024
# Colour of the stand-in picture, and its accent.
BACKDROPS = ("2E4A6B", "6B2E4A", "2E6B55", "6B552E")
NEUTRAL_ACCENT = "FF8A3C"
SAMPLE = ResolvedEntry(
    rank=3,
    title="Gurenge",
    opening=Opening(
        theme_id=0,
        theme_type="OP",
        sequence=1,
        song="Gurenge",
        anime="Demon Slayer",
        anime_romaji="Kimetsu no Yaiba",
        artists=["LiSA"],
        year=2019,
        season="Spring",
        studios=["ufotable"],
        video_id=0,
        video_link="",
    ),
)

Moment = Literal["intro", "card", "caption", "first", "end"]


class PreviewRequest(BaseModel):
    moment: Moment
    kind: Literal["still", "clip"]
    # A newer request on the same channel replaces the one still being made.
    channel: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    title: str = Field(max_length=200)
    # Seconds on the timeline of the moment, for a still. None picks a good one.
    at: float | None = Field(default=None, ge=-120, le=120)
    # The position whose opening is shown. None picks one.
    sample: int | None = Field(default=None, ge=1)
    output: OutputConfig
    entries: list[ResolvedEntry] = Field(default_factory=list, max_length=100)


@dataclass(frozen=True)
class _Source:
    """The pictures behind one opening: a video on disk, or a stand-in."""

    video: Path | None
    cache: Path | None
    duration: float
    fps: int
    variant: int = 0


@dataclass(frozen=True)
class _Segment:
    """A part of one clip, in the seconds of that clip."""

    entry: ResolvedEntry
    source: _Source
    color: str
    start: float
    first: float
    last: float
    duration: float
    fades: tuple[float, float]
    roll_from: int | None
    # The colour of the video is not known yet.
    waiting: bool


@dataclass(frozen=True)
class _Timeline:
    """The stretch of one clip in which a moment happens."""

    # The clip, in its own seconds, at which the timeline reads zero.
    origin: float
    # First and last second of the timeline.
    start: float
    end: float
    # The instant a still is taken from when none is asked for.
    rest: float
    # How long the card takes to arrive, stands and takes to leave.
    phases: tuple[float, float, float] | None = None
    layers: tuple[str, ...] = ()


@lru_cache(maxsize=256)
def _probe(path: Path, modified: float) -> tuple[float, int]:
    info = ffmpeg.probe(path)
    fps = info.fps or 24
    return info.duration, 24 if fps < 24.5 else 25 if fps < 27 else 30 if fps < 45 else 60


class Previewer:
    def __init__(self, cache_dir: Path, uploads: Path) -> None:
        self.cache_dir = cache_dir
        self.uploads = uploads
        self.directory = cache_dir / "preview"
        self._running: dict[str, threading.Event] = {}
        self._building: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(2)
        # The colours of videos, and those still being worked out, one at a time.
        self._colors: dict[Path, list[str] | None] = {}
        self._studying = threading.Lock()

    def claim(self, channel: str) -> threading.Event:
        """Give up on what was being made for this channel."""
        with self._lock:
            if previous := self._running.get(channel):
                previous.set()
            current = self._running[channel] = threading.Event()
        return current

    def clear(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def file(self, name: str) -> Path | None:
        path = self.directory / name
        return path if re.fullmatch(FILE_NAME, name) and path.is_file() else None

    def render(self, request: PreviewRequest, cancel: threading.Event) -> dict[str, Any]:
        # Fonts that are gone are reported before anything is made.
        fonts = overlay.font_files(request.output.style)
        while not self._slots.acquire(timeout=0.05):
            if cancel.is_set():
                raise CancelledError("superseded")
        try:
            if cancel.is_set():
                raise CancelledError("superseded")
            self._add_fonts(fonts)
            result = self._render(request, cancel)
            self._trim()
            return result
        finally:
            self._slots.release()

    # --- what to show -----------------------------------------------------

    def _video(self, entry: ResolvedEntry) -> tuple[Path, Path | None] | None:
        if entry.source is not None:
            # Only names handed out by the upload are accepted, never paths.
            if not re.fullmatch(UPLOAD_NAME, entry.source):
                raise InputError("Local files are added with the upload button.")
            path = self.uploads / entry.source
            return (path, None) if path.is_file() else None
        if entry.opening and (video := download.cached_video(self.cache_dir, entry.opening)):
            return video, download.media_dir(self.cache_dir, entry.opening)
        return None

    def _source(self, entry: ResolvedEntry, variant: int) -> _Source:
        if found := self._video(entry):
            video, cache = found
            with suppress(MediaError):
                duration, fps = _probe(video, video.stat().st_mtime)
                return _Source(video, cache, duration, fps)
        return _Source(None, None, 90.0, 24, variant % len(BACKDROPS))

    def _known_colors(self, source: _Source) -> list[str] | None:
        """The colours of a video, or None while they are still being worked out."""
        video = source.video
        if video is None:
            return [NEUTRAL_ACCENT]
        if source.cache:
            saved = read_json(source.cache / f"colors-{ALGORITHM}.json")
            if saved and saved.get("colors"):
                return [str(color) for color in saved["colors"]]

        def study() -> None:
            with self._studying, suppress(OSError, TaoError):
                self._colors[video] = video_colors(video, cache_dir=source.cache)

        with self._lock:
            if video not in self._colors:
                self._colors[video] = None
                # Reading a whole opening takes seconds, too long to keep the preview waiting.
                threading.Thread(target=study, daemon=True).start()
            return self._colors[video]

    def _color(
        self, style: Style, index: int, source: _Source, previous: _Source | None = None
    ) -> tuple[str, bool]:
        """The accent of a clip, and whether it is only a stand-in for now."""
        if style.colors.accent_from != "video":
            return style.accent(index, NEUTRAL_ACCENT), False
        found = [self._known_colors(item) for item in (previous, source) if item]
        options = [colors or [NEUTRAL_ACCENT] for colors in found]
        return pick_distinct(options)[-1], found[-1] is None

    # --- small copies -----------------------------------------------------

    def _size(self, output: OutputConfig, height: int) -> tuple[int, int]:
        return round(height * output.width / output.height / 2) * 2, height

    def _proxy(self, source: _Source, start: float, seconds: float, output: OutputConfig) -> Path:
        width, height = self._size(output, PROXY_HEIGHT)
        key = self._key(
            str(source.video or source.variant), round(start, 2), math.ceil(seconds), width, height
        )
        path = self.directory / f"proxy-{key}.mp4"
        with self._lock:
            building = self._building.setdefault(key, threading.Lock())
        with building:
            if path.is_file():
                return path
            if source.video:
                inputs = ["-ss", f"{start:.3f}", "-t", str(math.ceil(seconds))]
                inputs += ["-i", str(source.video)]
                filters = (
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=bicubic,"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,"
                    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
                )
            else:
                backdrop = BACKDROPS[source.variant]
                inputs = ["-f", "lavfi", "-t", str(math.ceil(seconds))]
                inputs += ["-i", f"color=c=0x{backdrop}:s={width}x{height}:r={source.fps}"]
                filters = (
                    "drawbox=x=iw*0.56:y=ih*0.12:w=iw*0.3:h=ih*0.56:color=white@0.85:t=fill,"
                    "drawbox=x=0:y=ih*0.7:w=iw:h=ih*0.3:color=black@0.35:t=fill,"
                    "drawbox=x=iw*0.1:y=ih*0.24:w=iw*0.34:h=ih*0.16:color=black@0.5:t=fill,"
                    "format=yuv420p"
                )
            temporary = self.directory / f"tmp-{uuid.uuid4().hex}.mp4"
            # Not cancelled: the next preview needs the same copy.
            ffmpeg.run_ffmpeg(
                [
                    *inputs,
                    *("-an", "-vf", filters),
                    *("-c:v", "libx264", "-preset", "ultrafast", "-crf", "17", "-g", "12"),
                    *("-color_primaries", "bt709", "-color_trc", "bt709"),
                    *("-colorspace", "bt709", "-color_range", "tv"),
                    str(temporary),
                ]
            )
            temporary.replace(path)
        return path

    # --- rendering --------------------------------------------------------

    def _render(self, request: PreviewRequest, cancel: threading.Event) -> dict[str, Any]:
        output = request.output
        still = request.kind == "still"
        entries = sorted(
            request.entries or [SAMPLE], key=lambda item: item.rank, reverse=output.countdown
        )
        height = STILL_HEIGHT if still else CLIP_HEIGHT
        width, height = self._size(output, height)
        small = output.model_copy(update={"width": width, "height": height})
        videos = [bool(self._video(entry)) for entry in entries]
        wanted = request.model_dump(mode="json", exclude={"channel"})
        suffix = ".png" if still else ".mp4"

        def answer(name: str, waiting: bool, **extra: Any) -> dict[str, Any]:
            url = f"/api/preview/{name}"
            return {"url": url, "video": any(videos), "waiting": waiting, **extra}

        if request.moment == "intro":
            if output.intro_seconds <= 0:
                return {"url": None, "empty": "intro"}
            return self._intro(request, small, entries, wanted, videos, answer, cancel)

        segments, timeline = self._segments(request, output, entries)
        colors = [segment.color for segment in segments]
        name = self._key(wanted, videos, colors) + suffix
        path = self.directory / name
        if not path.is_file():
            self._clips(path, small, segments, timeline, request, cancel)
        else:
            path.touch()
        layout = overlay.caption_layout(
            caption_of(segments[0].entry),
            width=output.width,
            height=output.height,
            style=output.style,
        )
        return answer(
            name,
            any(segment.waiting for segment in segments),
            box=list(layout.box) if layout.box else None,
            free=list(layout.free),
            layers=list(timeline.layers),
            fps=output.fps or segments[0].source.fps,
            range=[timeline.start, timeline.end],
            phases=timeline.phases,
            time=self._instant(request, timeline),
            begin=segments[0].first - timeline.origin,
            rank=segments[0].entry.rank,
            calmed=overlay.calmed(output.style),
        )

    def _instant(self, request: PreviewRequest, timeline: _Timeline) -> float:
        wanted = timeline.rest if request.at is None else request.at
        return min(timeline.end, max(timeline.start, wanted))

    def _segments(
        self, request: PreviewRequest, output: OutputConfig, entries: Sequence[ResolvedEntry]
    ) -> tuple[list[_Segment], _Timeline]:
        """The parts of clips that show this moment, and its timeline."""
        moment, style = request.moment, output.style
        ranks = [entry.rank for entry in entries]
        downloaded = [self._video(entry) is not None for entry in entries]
        if moment == "first":
            index = ranks.index(min(ranks))
        else:
            # Any opening but number one, with its pictures and, to leave, one to follow.
            candidates = [
                i
                for i, entry in enumerate(entries)
                if entry.rank != min(ranks) and (moment != "end" or i + 1 < len(entries))
            ]
            spare = candidates[0] if candidates else 0
            index = next((i for i in candidates if downloaded[i]), spare)
            if request.sample in ranks:
                index = ranks.index(request.sample)

        sources = {
            i: self._source(entries[i], i)
            for i in (index - 1, index, index + 1)
            if 0 <= i < len(entries)
        }
        source = sources[index]
        fps = output.fps or source.fps
        duration = ffmpeg.frame_exact(
            min(output.excerpt_seconds or source.duration, source.duration), fps
        )
        intro = output.intro_seconds
        mode, length = transition(output, [duration] * 2 + ([intro] if intro else []), fps)
        fade = length if mode == "fade" else 0.0
        ending = min(0.8, duration / 3)
        is_last = index == len(entries) - 1
        rolls = entries[index].rank == 1 and is_last and len(entries) > 2 and output.countdown
        roll_from = min(style.card.roll_length, entries[0].rank) if rolls else None

        def segment(i: int, first: float, last: float, roll: int | None) -> _Segment:
            item = entries[i]
            media = sources[i]
            length_of_clip = min(duration, media.duration)
            start = item.start
            if start is None:
                start = 0.35 * (media.duration - length_of_clip)
            start = max(0.0, min(start, media.duration - length_of_clip))
            color, waiting = self._color(style, i, media, sources.get(i - 1))
            return _Segment(
                item,
                media,
                color,
                start,
                max(0.0, round(first * fps) / fps),
                min(duration, round(last * fps) / fps),
                duration,
                (fade, ending if i == len(entries) - 1 else fade),
                roll,
                waiting,
            )

        phases = None
        if mode == "number":
            phases = overlay.card_phases(style, fps=fps, duration=duration, roll_from=roll_from)
        card = sum(phases) if phases else 0.0
        layers = tuple(
            overlay.caption_layout(
                caption_of(entries[index]),
                width=output.width,
                height=output.height,
                style=style,
            ).layers
        )
        if moment in ("card", "first"):
            # Holding the number, just before it goes.
            rest = phases[0] + phases[1] / 2 if phases else 0.0
            timeline = _Timeline(0.0, 0.0, card or 1.0, rest, phases, layers)
            return [segment(index, 0.0, card + 2.5 if card else 3.0, roll_from)], timeline
        visible = duration - card
        if style.timing.show != "all":
            visible = min(visible, style.timing.seconds)
        if moment == "caption":
            span = overlay.motion_span(style, layers, entering=True)
            timeline = _Timeline(
                card, 0.0, max(2.0, span + 0.5), min(span + 0.1, visible * 0.7), phases, layers
            )
            window = segment(index, card - 0.3, card + max(4.0, span + 1.0), roll_from)
            return [window], timeline
        span = overlay.motion_span(style, layers, entering=False)
        # The captions leave at the end of the clip, unless they are only shown at its start.
        gone = card + visible if style.timing.show == "start" else duration
        shared = style.exit
        timeline = _Timeline(
            gone,
            -max(1.5, span + 0.3),
            0.0,
            # Late enough in the exit for it to show.
            -shared.delay - shared.duration * 0.15,
            phases,
            layers,
        )
        early = gone - max(2.4, span + 0.8)
        if gone < duration:
            return [segment(index, early, gone + 0.8, roll_from)], timeline
        tail = segment(index, early, duration, roll_from)
        if is_last:
            return [tail], timeline
        return [tail, segment(index + 1, 0.0, 1.8, None)], timeline

    def _clips(
        self,
        path: Path,
        output: OutputConfig,
        segments: Sequence[_Segment],
        timeline: _Timeline,
        request: PreviewRequest,
        cancel: threading.Event,
    ) -> None:
        style = output.style
        fps = output.fps or segments[0].source.fps
        still = request.kind == "still"
        if still:
            segments = segments[:1]
        inputs: list[str] = []
        chains: list[str] = []
        overlays: list[Path] = []
        lengths: list[float] = []
        mode, blend = transition(output, [segments[0].duration] * 2, fps)
        try:
            for number, segment in enumerate(segments):
                first, last = segment.first, segment.last
                if still:
                    moment = timeline.origin + self._instant(request, timeline)
                    moment = max(0.0, min(moment, segment.duration - 1 / fps))
                    first = round(moment * fps) / fps
                    last = first + 1 / fps
                frames = max(1, round((last - first) * fps))
                lengths.append(frames / fps)
                # The head of a clip and its tail each have a copy that fits any style.
                tail = segment.last >= segment.duration
                base = max(0.0, segment.duration - 8) if tail else 0.0
                base = min(base, math.floor(first))
                copy = self._proxy(
                    segment.source,
                    segment.start + base,
                    min(segment.duration - base, max(8.0, 8 * math.ceil((last - base) / 8))) + 1,
                    output,
                )
                script = self.directory / f"tmp-{uuid.uuid4().hex}.ass"
                overlays.append(script)
                script.write_text(
                    overlay.clip_overlay(
                        caption_of(segment.entry),
                        width=output.width,
                        height=output.height,
                        fps=fps,
                        duration=segment.duration,
                        color=segment.color,
                        card=output.transition_mode == "number",
                        roll_from=segment.roll_from,
                        style=style,
                    ),
                    encoding="utf-8",
                )
                inputs += ["-ss", f"{first - base:.4f}", "-i", str(copy)]
                chain = [
                    *ffmpeg.picture_filters(output, fps),
                    f"trim=end_frame={frames}",
                    f"setpts=PTS+{first:.6f}/TB",
                    f"ass={script.name}:fontsdir={ffmpeg.FONTS_DIR}",
                    *ffmpeg.fades(segment.duration, *segment.fades),
                    "setpts=PTS-STARTPTS",
                    f"fps={fps}",
                ]
                chains.append(f"[{number}:v:0]{','.join(chain)}[s{number}]")
            if len(segments) == 1:
                chains.append("[s0]null[v]")
            elif mode == "crossfade":
                offset = max(0.0, lengths[0] - blend)
                chains.append(
                    f"[s0][s1]xfade=transition=fade:duration={blend:.6f}:offset={offset:.6f}[v]"
                )
            else:
                chains.append("[s0][s1]concat=n=2:v=1:a=0[v]")
            args = [*inputs, "-filter_complex", ";".join(chains), "-map", "[v]"]
            self._encode(path, args, still, cancel)
        finally:
            for script in overlays:
                script.unlink(missing_ok=True)

    def _encoding(self, still: bool) -> list[str]:
        if still:
            return ["-frames:v", "1", "-pix_fmt", "rgb24", "-compression_level", "3"]
        return [
            *("-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22"),
            *("-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709"),
            *("-colorspace", "bt709", "-color_range", "tv", "-movflags", "+faststart"),
        ]

    def _encode(self, path: Path, args: list[str], still: bool, cancel: threading.Event) -> None:
        temporary = self.directory / f"tmp-{uuid.uuid4().hex}{path.suffix}"
        try:
            ffmpeg.run_ffmpeg(
                ["-stats_period", "0.1", *args, *self._encoding(still), str(temporary)],
                cwd=self.directory,
                cancel=cancel,
            )
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def _intro(
        self,
        request: PreviewRequest,
        output: OutputConfig,
        entries: Sequence[ResolvedEntry],
        wanted: dict[str, Any],
        videos: list[bool],
        answer: Callable[..., dict[str, Any]],
        cancel: threading.Event,
    ) -> dict[str, Any]:
        """Draw the start of the video."""
        style = output.style
        still = request.kind == "still"
        hidden = min(entry.rank for entry in entries) if output.countdown else None
        shown = [(i, entry) for i, entry in enumerate(entries) if entry.rank != hidden]
        downloaded = [item for item in shown if self._video(item[1])]
        shown = downloaded or shown or list(enumerate(entries))
        duration = output.intro_seconds
        cuts = style.intro.cuts
        # Only as many openings are read as the intro has cuts.
        shown = shown[: len(ffmpeg.intro_moments(len(shown), duration, cuts))]
        sources = [self._source(entry, i) for i, entry in shown]
        fps = output.fps or sources[0].fps
        duration = ffmpeg.frame_exact(duration, fps)
        moments = ffmpeg.intro_moments(len(sources), duration, cuts)
        seconds = duration / len(moments) + 1
        shown_seconds = min(duration, 6.0)
        motion = style.intro.motion
        settled = motion.delay + motion.duration + 3 * motion.stagger + 0.2
        moment = min(settled, duration * 0.8) if request.at is None else request.at
        moment = min(shown_seconds, max(0.0, moment))
        frame = None
        read = list(range(len(moments)))
        if still:
            frame = min(round(moment * fps), round(duration * fps) - 1)
            ends = ffmpeg.intro_cuts(round(duration * fps), len(moments))[1:]
            read = [next(i for i, end in enumerate(ends) if frame < end)]

        found = [
            self._color(style, position, source)
            for (position, _), source in zip(shown, sources, strict=True)
        ]
        colors = [color for color, _ in found]
        waiting = any(pending for _, pending in found)
        name = self._key(wanted, videos, colors) + (".png" if still else ".mp4")
        path = self.directory / name
        result = answer(
            name,
            waiting,
            box=None,
            layers=["title"],
            fps=fps,
            range=[0.0, shown_seconds],
            phases=None,
            time=moment,
            begin=0.0,
            calmed=overlay.calmed(style),
        )
        if path.is_file():
            path.touch()
            return result

        def copy(shot: int) -> Path:
            index, moment = moments[shot]
            source = sources[index]
            return self._proxy(source, source.duration * moment, seconds, output)

        with ThreadPoolExecutor(max_workers=4) as pool:
            copies = dict(zip(read, pool.map(copy, read), strict=True))
        # A still reads only one of the shots; the others just keep their places.
        shots = [
            ffmpeg.Shot(copies.get(shot, next(iter(copies.values()))), 0.0, colors[index])
            for shot, (index, _) in enumerate(moments)
        ]
        mode, blend = transition(output, [duration, output.excerpt_seconds or 90], fps)
        script = self.directory / f"tmp-{uuid.uuid4().hex}.ass"
        temporary = self.directory / f"tmp-{uuid.uuid4().hex}{path.suffix}"
        try:
            script.write_text(
                overlay.intro_overlay(
                    request.title,
                    width=output.width,
                    height=output.height,
                    fps=fps,
                    duration=duration,
                    style=style,
                    color=colors[0],
                ),
                encoding="utf-8",
            )
            encoding = self._encoding(still)
            if not still:
                encoding = ["-t", f"{shown_seconds:.3f}", *encoding]
            ffmpeg.render_intro(
                temporary,
                output,
                fps=fps,
                duration=duration,
                shots=shots,
                music=None,
                overlay=script.name,
                work_dir=self.directory,
                video_fade=(0.0, blend if mode == "fade" else 0.0),
                cancel=cancel,
                treatment=style.intro.treatment,
                brightness=style.intro.brightness,
                picture_only=encoding,
                still=frame,
            )
            temporary.replace(path)
        finally:
            script.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)
        return result

    # --- files ------------------------------------------------------------

    def _key(self, *parts: object) -> str:
        payload = json.dumps(parts, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode()).hexdigest()[:24]

    def _add_fonts(self, fonts: Sequence[Path]) -> None:
        directory = self.directory / ffmpeg.FONTS_DIR
        directory.mkdir(parents=True, exist_ok=True)
        for font in fonts:
            if not (directory / font.name).is_file():
                temporary = self.directory / f"tmp-{uuid.uuid4().hex}"
                shutil.copy(font, temporary)
                temporary.replace(directory / font.name)

    def _trim(self) -> None:
        """Drop the oldest renders, so that trying many styles does not fill the disk."""
        renders: list[tuple[float, int, Path]] = []
        copies: list[tuple[float, int, Path]] = []
        for path in self.directory.glob("*.[mp][pn][4g]"):
            with suppress(OSError):
                if not path.name.startswith("tmp-"):
                    group = copies if path.name.startswith("proxy-") else renders
                    stat = path.stat()
                    group.append((stat.st_mtime, stat.st_size, path))
        for *_, path in sorted(renders, reverse=True)[MAX_RENDERS:]:
            path.unlink(missing_ok=True)
        used = 0
        for _, size, path in sorted(copies, reverse=True):
            used += size
            if used > MAX_PROXY_BYTES:
                path.unlink(missing_ok=True)
