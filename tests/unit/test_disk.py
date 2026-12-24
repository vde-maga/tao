from __future__ import annotations

import os
import shutil
from collections import namedtuple
from pathlib import Path

import pytest

from top_anime_openings import make
from top_anime_openings.errors import DiskSpaceError
from top_anime_openings.lockfile import Opening, ResolvedEntry
from top_anime_openings.models import OutputConfig

MB = 1_000_000
Usage = namedtuple("Usage", "free")
Stat = namedtuple("Stat", "st_dev")


class Disks:
    """Two folders with a chosen amount of free space, on one disk or on two."""

    def __init__(self, root: Path, cache: int, output: int, *, shared: bool) -> None:
        self.cache, self.output = root / "cache", root / "output"
        self.free = {self.cache: cache * MB, self.output: output * MB}
        self.shared = shared
        for path in self.free:
            path.mkdir()


@pytest.fixture
def disks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    def build(cache: int, output: int, *, shared: bool = False) -> Disks:
        result = Disks(tmp_path, cache, output, shared=shared)
        real_stat, real_rmtree = Path.stat, shutil.rmtree

        def stat(path: Path, **options: bool) -> object:
            if path in result.free:
                return Stat(0 if result.shared or path == result.cache else 1)
            return real_stat(path, **options)

        def rmtree(path: Path, **options: bool) -> None:
            size = sum(item.stat().st_size for item in path.iterdir())
            for disk in result.free if result.shared else [result.cache]:
                result.free[disk] += size
            real_rmtree(path, **options)

        monkeypatch.setattr(Path, "stat", stat)
        monkeypatch.setattr(shutil, "rmtree", rmtree)
        monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(result.free[path]))
        return result

    return build


def entries(count: int) -> list[ResolvedEntry]:
    return [
        ResolvedEntry(
            rank=n,
            title="x",
            opening=Opening(
                theme_id=n,
                theme_type="OP",
                sequence=1,
                song="x",
                anime="x",
                anime_romaji="x",
                video_id=n,
                video_link="https://v.animethemes.moe/x",
                video_size=45 * MB,
            ),
        )
        for n in range(1, count + 1)
    ]


def cache_video(disks: Disks, video_id: int, size: int, age: int) -> Path:
    video = disks.cache / "media" / str(video_id) / "video.webm"
    video.parent.mkdir(parents=True)
    with video.open("wb") as file:
        file.truncate(size * MB)
    os.utime(video, (10_000 - age, 10_000 - age))
    return video


def check(disks: Disks, count: int) -> None:
    make._check_disk(entries(count), OutputConfig(), disks.cache, disks.output)


def test_small_home_with_the_video_going_to_a_big_disk(disks) -> None:  # type: ignore[no-untyped-def]
    check(disks(cache=1300, output=84_000), 15)


def test_each_disk_is_checked(disks) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(DiskSpaceError, match="output"):
        check(disks(cache=84_000, output=100), 15)


def test_shared_disk_has_to_hold_everything(disks) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(DiskSpaceError):
        check(disks(cache=700, output=700, shared=True), 15)


def test_old_downloads_make_room_but_needed_ones_stay(disks) -> None:  # type: ignore[no-untyped-def]
    space = disks(cache=20, output=84_000)
    needed = cache_video(space, 1, 45, age=900)
    oldest = cache_video(space, 101, 60, age=800)
    recent = cache_video(space, 102, 60, age=100)
    check(space, 2)
    assert (needed.exists(), oldest.exists(), recent.exists()) == (True, False, True)
