"""Everything that runs ffmpeg. The binary ships with the imageio-ffmpeg package."""

from __future__ import annotations

import re
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg

from top_anime_openings.errors import CancelledError, DiskSpaceError, MediaError, RenderError
from top_anime_openings.models import OutputConfig

SAMPLE_RATE = 48000
FONTS_DIR = "fonts"
# One colour space for every clip, or the joins would show a change of colour.
TV_COLORS = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"

Seconds = Callable[[float], None]

# Keeps a console window from flashing up on Windows; the flag exists nowhere else.
_NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    has_audio: bool
    fps: float | None


@lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    try:
        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except RuntimeError as exc:
        raise RenderError("ffmpeg is not available for this computer") from exc


def run_ffmpeg(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    on_seconds: Seconds | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """Run ffmpeg, reporting how many seconds were written so far."""
    command = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    command += ["-nostats", "-progress", "pipe:1", *args]

    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors:
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            raise RenderError(f"ffmpeg could not start: {exc}") from exc

        with process:
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    if cancel is not None and cancel.is_set():
                        raise CancelledError("cancelled")
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_us" and value.isdigit() and on_seconds is not None:
                        on_seconds(int(value) / 1_000_000)
            except BaseException:
                process.kill()
                raise

        if process.returncode != 0:
            errors.seek(0)
            detail = errors.read().strip()[-2000:] or f"exit code {process.returncode}"
            if "No space left on device" in detail or "Disk quota exceeded" in detail:
                raise DiskSpaceError(f"The disk is full: {detail}")
            raise RenderError(f"ffmpeg failed: {detail}")


def parse_probe(text: str) -> MediaInfo | None:
    """Read the stream summary ffmpeg prints for an input file."""
    duration = re.search(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)", text)
    video = next(
        (
            line
            for line in re.findall(r"^\s*Stream #.*: Video: .*$", text, re.MULTILINE)
            if "attached pic" not in line
        ),
        None,
    )
    if duration is None or video is None:
        return None
    hours, minutes, seconds = duration.groups()
    fps = re.search(r"([\d.]+) fps", video)
    return MediaInfo(
        duration=int(hours) * 3600 + int(minutes) * 60 + float(seconds),
        has_audio=re.search(r"^\s*Stream #.*: Audio: ", text, re.MULTILINE) is not None,
        fps=float(fps[1]) if fps else None,
    )


def probe(path: Path) -> MediaInfo:
    if not path.is_file():
        raise MediaError(f"File not found: {path}")
    process = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=_NO_WINDOW,
    )
    info = parse_probe(process.stderr)
    if info is None or info.duration <= 0:
        raise MediaError(f"Not a playable video: {path.name}")
    return info


def _video_encoding(output: OutputConfig, fps: int) -> list[str]:
    return [
        *("-c:v", "libx264", "-preset", output.preset, "-crf", str(output.crf)),
        *("-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709"),
        *(
            "-colorspace",
            "bt709",
            "-color_range",
            "tv",
            "-r",
            str(fps),
            "-video_track_timescale",
            str(fps * 512),
        ),
    ]


def _audio_encoding(output: OutputConfig) -> list[str]:
    return ["-c:a", "aac", "-b:a", output.audio_bitrate, "-ar", str(SAMPLE_RATE), "-ac", "2"]


def frame_exact(seconds: float, fps: int) -> float:
    return max(1, round(seconds * fps)) / fps


def _fades(kind: str, duration: float, fade_in: float, fade_out: float) -> list[str]:
    filters = []
    if fade_in > 0:
        filters.append(f"{kind}=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0:
        filters.append(f"{kind}=t=out:st={duration - fade_out:.3f}:d={fade_out:.3f}")
    return filters


def picture_filters(output: OutputConfig, fps: int) -> list[str]:
    """Fit a source into the picture of the video, ready for drawing over."""
    size = f"{output.width}:{output.height}"
    return [
        "setpts=PTS-STARTPTS",
        f"scale={size}:force_original_aspect_ratio=decrease:flags=lanczos",
        f"pad={size}:(ow-iw)/2:(oh-ih)/2:black",
        "setsar=1",
        TV_COLORS,
        f"fps={fps}",
        "tpad=stop_mode=clone:stop_duration=2",
    ]


def fades(duration: float, fade_in: float, fade_out: float) -> list[str]:
    """The fades of the picture at both ends of a clip."""
    return _fades("fade", duration, fade_in, fade_out)


def render_clip(
    source: Path,
    destination: Path,
    output: OutputConfig,
    *,
    fps: int,
    start: float,
    duration: float,
    has_audio: bool,
    overlay: str,
    work_dir: Path,
    video_fade: tuple[float, float] = (0.0, 0.0),
    audio_fade: tuple[float, float] = (0.0, 0.0),
    on_seconds: Seconds | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """Cut, scale, caption and loudness-normalize one opening.

    Clips keep lossless audio and exactly equal audio and video lengths, so that
    joining them does not re-encode the picture or drift out of sync.
    """
    video = [
        *picture_filters(output, fps),
        f"trim=end_frame={round(duration * fps)}",
        # Relative names: Windows drive letters clash with ffmpeg's filter syntax.
        f"ass={overlay}:fontsdir={FONTS_DIR}",
        *fades(duration, *video_fade),
    ]
    audio = [
        *(["asetpts=PTS-STARTPTS", "loudnorm=I=-14:TP=-1.5:LRA=11"] if has_audio else []),
        f"aresample={SAMPLE_RATE}",
        "aformat=sample_fmts=s16:channel_layouts=stereo",
        "apad",
        f"atrim=end_sample={round(duration * SAMPLE_RATE)}",
        *_fades("afade", duration, *audio_fade),
    ]
    args = ["-ss", f"{start:.3f}", "-t", f"{duration + 1:.3f}", "-i", str(source)]
    if not has_audio:
        args += ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
    args += [
        "-filter_complex",
        f"[0:v:0]{','.join(video)}[v];[{0 if has_audio else 1}:a:0]{','.join(audio)}[a]",
        *("-map", "[v]", "-map", "[a]"),
        *_video_encoding(output, fps),
        *("-c:a", "pcm_s16le", str(destination)),
    ]
    run_ffmpeg(args, cwd=work_dir, on_seconds=on_seconds, cancel=cancel)


@dataclass(frozen=True)
class Shot:
    source: Path
    start: float
    color: str


def _treatment(treatment: str, color: str, brightness: float) -> str:
    """What is done to the pictures of the intro so that the title can be read."""
    if treatment == "dimmed":
        curves = ":".join(f"{name}='val*{brightness * 0.7:.3f}'" for name in "rgb")
        return f"format=rgb24,lutrgb={curves}"
    channels = zip("rgb", (int(color[i : i + 2], 16) for i in (0, 2, 4)), strict=True)
    if treatment == "flat":
        flat = "".join(f"{round(value * brightness):02X}" for _, value in channels)
        return f"format=rgb24,drawbox=color=0x{flat}:thickness=fill"
    # Print the picture in one colour, dark enough for white type on top.
    curves = ":".join(
        f"{name}='clip((val-24)*1.2,0,255)*{brightness * value / 255:.3f}'"
        for name, value in channels
    )
    return f"format=gray,format=rgb24,lutrgb={curves}"


# Moments of an opening worth cutting to, as parts of its length.
_MOMENTS = (0.3, 0.55, 0.8, 0.42, 0.68, 0.18, 0.74, 0.5)


def intro_cuts(frames: int, shots: int) -> list[int]:
    """The frames at which the shots of the intro start, and the one at which it ends."""
    return [round(frames * index / shots) for index in range(shots + 1)]


def intro_moments(
    sources: int, duration: float, cuts: int | None = None
) -> list[tuple[int, float]]:
    """For each shot of the intro, which source it shows and where from."""
    # Two cuts per second at most: faster full-screen changes can trigger seizures.
    count = max(1, min(int(duration * 2), cuts or 3 * sources))
    return [
        (index % sources, _MOMENTS[(index // sources) % len(_MOMENTS)]) for index in range(count)
    ]


def render_intro(
    destination: Path,
    output: OutputConfig,
    *,
    fps: int,
    duration: float,
    shots: Sequence[Shot],
    music: tuple[Path, float] | None,
    overlay: str,
    work_dir: Path,
    video_fade: tuple[float, float] = (0.0, 0.0),
    cancel: threading.Event | None = None,
    treatment: str = "two_tone",
    brightness: float = 0.8,
    picture_only: Sequence[str] | None = None,
    still: int | None = None,
) -> None:
    """Cut quickly between the openings while their title is on screen.

    ``music`` is the video whose sound leads into the first clip, and the second
    at which that clip starts. ``picture_only`` replaces the output settings and
    leaves the sound out, for previews, and ``still`` draws that one frame.
    """
    frames = round(duration * fps)
    cuts = intro_cuts(frames, len(shots))
    offset = []
    if still is not None:
        # Only the shot on screen at that frame is read.
        visible = next(i for i in range(len(shots)) if still < cuts[i + 1])
        shots, cuts = [shots[visible]], [0, 1]
        offset = [f"setpts=PTS+{still / fps:.6f}/TB"]
    size = f"{output.width}:{output.height}"
    # Closer than needed, which also cuts off the side bars of older 4:3 openings.
    zoomed = f"{round(output.width * 1.36 / 2) * 2}:{round(output.height * 1.36 / 2) * 2}"
    args: list[str] = []
    filters: list[str] = []
    for index, shot in enumerate(shots):
        length = cuts[index + 1] - cuts[index]
        args += [
            "-ss",
            f"{shot.start:.3f}",
            "-t",
            f"{length / fps + 1:.3f}",
            "-i",
            str(shot.source),
        ]
        filters.append(
            f"[{index}:v:0]setpts=PTS-STARTPTS,scale={zoomed}:force_original_aspect_ratio=increase,"
            f"crop={size},setsar=1,fps={fps},tpad=stop_mode=clone:stop_duration=2,"
            f"trim=end_frame={length},{_treatment(treatment, shot.color, brightness)}[s{index}]"
        )
    joined = "".join(f"[s{index}]" for index in range(len(shots)))
    video = [
        f"{joined}concat=n={len(shots)}:v=1:a=0",
        *offset,
        TV_COLORS,
        f"ass={overlay}:fontsdir={FONTS_DIR}",
        *fades(duration, *video_fade),
    ]
    filters.append(f"{','.join(video)}[v]")

    if picture_only is not None:
        output_args = ["-filter_complex", ";".join(filters), "-map", "[v]", *picture_only]
        run_ffmpeg([*args, *output_args, str(destination)], cwd=work_dir, cancel=cancel)
        return
    if music is None:
        args += ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
        audio = ["anull"]
    else:
        source, ends = music
        lead = min(ends, duration)
        args += ["-ss", f"{ends - lead:.3f}", "-t", f"{lead:.3f}", "-i", str(source)]
        audio = [
            "asetpts=PTS-STARTPTS",
            "loudnorm=I=-14:TP=-1.5:LRA=11",
            f"afade=t=in:st=0:d={max(0.03, lead * 0.8):.3f}",
            f"adelay={round((duration - lead) * 1000)}:all=1",
        ]
    audio += [
        f"aresample={SAMPLE_RATE}",
        "aformat=sample_fmts=s16:channel_layouts=stereo",
        "apad",
        f"atrim=end_sample={round(duration * SAMPLE_RATE)}",
    ]
    filters.append(f"[{len(shots)}:a:0]{','.join(audio)}[a]")
    run_ffmpeg(
        [
            *args,
            *("-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]"),
            *_video_encoding(output, fps),
            *("-c:a", "pcm_s16le", str(destination)),
        ],
        cwd=work_dir,
        cancel=cancel,
    )


def join_clips(
    clips: Sequence[Path],
    destination: Path,
    output: OutputConfig,
    *,
    title: str,
    work_dir: Path,
    on_seconds: Seconds | None = None,
    cancel: threading.Event | None = None,
) -> None:
    listing = work_dir / "clips.txt"
    listing.write_text("".join(f"file '{clip.name}'\n" for clip in clips), encoding="utf-8")
    run_ffmpeg(
        [
            *("-f", "concat", "-safe", "0", "-i", listing.name),
            *("-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy"),
            *_audio_encoding(output),
            *("-metadata", f"title={title}", "-movflags", "+faststart"),
            str(destination),
        ],
        cwd=work_dir,
        on_seconds=on_seconds,
        cancel=cancel,
    )


def join_clips_crossfade(
    clips: Sequence[Path],
    durations: Sequence[float],
    destination: Path,
    output: OutputConfig,
    *,
    fps: int,
    overlap: float,
    title: str,
    work_dir: Path,
    on_seconds: Seconds | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """Join clips that blend into each other. This re-encodes the whole picture."""
    filters: list[str] = []
    video, audio, length = "0:v", "0:a", durations[0]
    for index, duration in enumerate(durations[1:], start=1):
        filters.append(
            f"[{video}][{index}:v]xfade=transition=fade:duration={overlap:.6f}"
            f":offset={length - overlap:.6f}[v{index}]"
        )
        filters.append(f"[{audio}][{index}:a]acrossfade=d={overlap:.6f}:c1=tri:c2=tri[a{index}]")
        video, audio, length = f"v{index}", f"a{index}", length + duration - overlap
    run_ffmpeg(
        [
            *(item for clip in clips for item in ("-i", clip.name)),
            *("-filter_complex", ";".join(filters), "-map", f"[{video}]", "-map", f"[{audio}]"),
            *_video_encoding(output, fps),
            *_audio_encoding(output),
            *("-metadata", f"title={title}", "-movflags", "+faststart"),
            str(destination),
        ],
        cwd=work_dir,
        on_seconds=on_seconds,
        cancel=cancel,
    )
