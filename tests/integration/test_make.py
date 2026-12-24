"""Make real videos from generated clips with the bundled ffmpeg."""

from __future__ import annotations

import errno
import re
import subprocess
import threading
from pathlib import Path

import pytest

from top_anime_openings import make as making
from top_anime_openings.errors import (
    CancelledError,
    DiskSpaceError,
    DownloadError,
    InputError,
    VideoGoneError,
)
from top_anime_openings.ffmpeg import ffmpeg_exe, probe, run_ffmpeg
from top_anime_openings.lockfile import Lockfile, Opening, OtherVideo, ResolvedEntry
from top_anime_openings.make import Progress, make_video
from top_anime_openings.models import OutputConfig, TransitionMode

FPS = 24


@pytest.fixture(scope="module")
def sources(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    """Clips that differ in everything downloaded openings differ in."""
    directory = tmp_path_factory.mktemp("sources")
    result = []
    for index, (size, rate, audio) in enumerate(
        [("640x360", "24000/1001", True), ("480x360", "30", True), ("320x180", "25", False)]
    ):
        path = directory / f"it's ção {index}.mp4"
        sound = ["-f", "lavfi", "-i", f"sine=f={300 + index * 100}:d=6"] if audio else []
        run_ffmpeg(
            ["-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d=6", *sound]
            + ["-preset", "ultrafast", str(path)]
        )
        result.append(path)
    return result


def lockfile(sources: list[Path], **output: object) -> Lockfile:
    settings = {
        "width": 320,
        "height": 180,
        "preset": "ultrafast",
        "excerpt_seconds": 5,
        "intro_seconds": 1,
        **output,
    }
    return Lockfile(
        title="It's a test: 100%",
        output=OutputConfig.model_validate(settings),
        entries=[
            ResolvedEntry(rank=i + 1, title=f"Song {i + 1}", source=str(path))
            for i, path in enumerate(sources)
        ],
    )


def stream_lengths(path: Path) -> tuple[int, float]:
    """Decode everything: the number of frames and the seconds of sound."""
    process = subprocess.run(
        [ffmpeg_exe(), "-v", "error", "-stats", "-xerror", "-i", str(path), "-map", "0:v"]
        + ["-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    frames = int(re.findall(r"frame=\s*(\d+)", process.stderr)[-1])
    sound = subprocess.run(
        [ffmpeg_exe(), "-v", "error", "-i", str(path), "-map", "0:a", "-ac", "1", "-ar", "8000"]
        + ["-f", "s16le", "-"],
        capture_output=True,
        check=True,
    )
    return frames, len(sound.stdout) / 2 / 8000


@pytest.mark.parametrize("mode", ["number", "fade", "crossfade", "none"])
@pytest.mark.parametrize("countdown", [False, True])
def test_sound_and_picture_have_the_expected_length(
    sources: list[Path], tmp_path: Path, mode: TransitionMode, countdown: bool
) -> None:
    project = lockfile(sources, transition_mode=mode, countdown=countdown, fps=FPS)
    result = make_video(project, tmp_path / "out.mp4", cache_dir=tmp_path / "cache")
    expected = 1 + 3 * 5 - (3 * 0.334 if mode == "crossfade" else 0)
    assert result.duration == pytest.approx(expected, abs=0.1)
    frames, sound = stream_lengths(result.output)
    assert frames == pytest.approx(result.duration * FPS, abs=1)
    assert sound == pytest.approx(result.duration, abs=0.06)
    # Working files must not stay next to the user's videos.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["cache", "out.mp4"]


def test_progress_only_moves_forward(sources: list[Path], tmp_path: Path) -> None:
    seen: list[Progress] = []
    make_video(lockfile(sources), tmp_path / "o.mp4", cache_dir=tmp_path, on_progress=seen.append)
    fractions = [progress.fraction for progress in seen]
    assert fractions == sorted(fractions)
    assert fractions[-1] == 1.0
    assert {progress.stage for progress in seen} == {"download", "render", "join"}


def test_complete_openings_and_start_beyond_the_end(sources: list[Path], tmp_path: Path) -> None:
    project = lockfile(sources[:2], excerpt_seconds=None, intro_seconds=0)
    project.entries[1].start = 500
    result = make_video(project, tmp_path / "o.mp4", cache_dir=tmp_path)
    assert result.duration == pytest.approx(6 + making.MIN_CLIP_SECONDS, abs=0.1)
    assert probe(result.output).duration == pytest.approx(result.duration, abs=0.1)


def test_cancelling_leaves_nothing_behind(sources: list[Path], tmp_path: Path) -> None:
    cancel = threading.Event()

    def stop(progress: Progress) -> None:
        if progress.stage == "render":
            cancel.set()

    with pytest.raises(CancelledError):
        make_video(
            lockfile(sources),
            tmp_path / "out" / "o.mp4",
            cache_dir=tmp_path / "cache",
            on_progress=stop,
            cancel=cancel,
        )
    assert list((tmp_path / "out").iterdir()) == []


def online(rank: int, video_id: int, *others: int) -> ResolvedEntry:
    link = "https://v.animethemes.moe/x"
    opening = Opening(
        theme_id=rank, theme_type="OP", sequence=1, song=f"S{rank}", anime="A",
        anime_romaji="A", video_id=video_id, video_link=link,
        other_videos=[OtherVideo(video_id=other, video_link=link) for other in others],
    )  # fmt: skip
    return ResolvedEntry(rank=rank, title="x", opening=opening)


@pytest.fixture
def fetched(sources: list[Path], monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Downloads by number: from 100 the video is gone, from 200 the server fails."""
    result: list[int] = []

    def fake(opening: Opening, *_: object, **__: object) -> Path:
        if opening.video_id >= 200:
            raise DownloadError("HTTP 503")
        if opening.video_id >= 100:
            raise VideoGoneError("HTTP 404")
        result.append(opening.video_id)
        return sources[0]

    monkeypatch.setattr(making.download, "download_video", fake)
    return result


def test_the_video_is_made_without_what_cannot_be_had(
    sources: list[Path], tmp_path: Path, fetched: list[int]
) -> None:
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"nothing")
    project = lockfile(sources, countdown=True)
    project.entries = [
        online(1, 100),
        online(2, 101, 102, 7),
        online(3, 200),
        online(4, 8),
        ResolvedEntry(rank=5, title="x", source=str(broken)),
    ]
    result = make_video(project, tmp_path / "o.mp4", cache_dir=tmp_path)
    assert result.skipped == {1: "video_gone", 3: "download", 5: "media"}
    assert sorted(fetched) == [7, 8]
    assert result.entries == 2
    assert probe(result.output).duration == pytest.approx(1 + 2 * 5, abs=0.1)


def test_busy_server_gets_a_second_chance_at_the_end(
    sources: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[int] = []

    def busy_once(opening: Opening, *_: object, **__: object) -> Path:
        order.append(opening.video_id)
        if order == [1]:
            raise DownloadError("HTTP 503")
        return sources[0]

    monkeypatch.setattr(making.download, "download_video", busy_once)
    project = lockfile(sources)
    project.entries = [online(1, 1), online(2, 2)]
    result = make_video(project, tmp_path / "o.mp4", cache_dir=tmp_path)
    assert (order, result.skipped, result.entries) == ([1, 2, 1], {}, 2)


def test_lost_connection_stops_instead_of_dropping_everything(
    sources: list[Path], tmp_path: Path, fetched: list[int]
) -> None:
    project = lockfile(sources)
    project.entries = [online(1, 7), *(online(n, 200) for n in (2, 3, 4)), online(5, 8)]
    with pytest.raises(DownloadError):
        make_video(project, tmp_path / "o.mp4", cache_dir=tmp_path)
    assert fetched == [7]


def test_nothing_usable_is_an_error(
    sources: list[Path], tmp_path: Path, fetched: list[int]
) -> None:
    project = lockfile(sources)
    project.entries = [online(1, 100), online(2, 101)]
    target = tmp_path / "o.mp4"
    target.write_bytes(b"previous")
    with pytest.raises(VideoGoneError) as caught:
        make_video(project, target, cache_dir=tmp_path)
    assert caught.value.ranks == [1, 2]
    assert target.read_bytes() == b"previous"


def test_problems_are_found_before_starting(
    sources: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = lockfile(sources)
    project.entries.append(ResolvedEntry(rank=9, title="Lost"))
    with pytest.raises(InputError, match="#9 Lost"):
        make_video(project, tmp_path / "o.mp4", cache_dir=tmp_path)

    monkeypatch.setattr(making, "_VIDEO_BYTES_PER_SECOND", 10**18)
    with pytest.raises(DiskSpaceError):
        make_video(lockfile(sources), tmp_path / "o.mp4", cache_dir=tmp_path)


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs /dev/full")
def test_full_disk_during_the_work_is_explained(
    sources: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(DiskSpaceError):
        run_ffmpeg(["-i", str(sources[0]), "-f", "rawvideo", "/dev/full"])

    def full(*_: object, **__: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(making, "_fetch", full)
    with pytest.raises(DiskSpaceError):
        make_video(lockfile(sources), tmp_path / "o.mp4", cache_dir=tmp_path)
