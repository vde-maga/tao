from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from top_anime_openings import download
from top_anime_openings.errors import CancelledError, DownloadError
from top_anime_openings.lockfile import Opening

DATA = bytes(range(256)) * 4000


def opening(link: str = "https://v.animethemes.moe/a.webm") -> Opening:
    return Opening(
        theme_id=1,
        theme_type="OP",
        sequence=1,
        song="S",
        anime="A",
        anime_romaji="A",
        video_id=7,
        video_link=link,
    )


@pytest.fixture(autouse=True)
def any_file_is_a_video(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(download, "probe", lambda path: None)


def client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def serve(request: httpx.Request) -> httpx.Response:
    start = int(request.headers["range"].removeprefix("bytes=").rstrip("-"))
    headers = {"content-range": f"bytes {start}-{len(DATA) - 1}/{len(DATA)}"}
    return httpx.Response(206, content=DATA[start:], headers=headers)


def test_interrupted_download_continues_where_it_stopped(tmp_path: Path) -> None:
    ranges = []

    def flaky(request: httpx.Request) -> httpx.Response:
        ranges.append(request.headers["range"])
        if len(ranges) == 1:
            half = DATA[: len(DATA) // 2]
            total = {"content-range": f"bytes 0-{len(DATA) - 1}/{len(DATA)}"}
            return httpx.Response(206, content=half, headers=total)
        return serve(request)

    path = download.download_video(opening(), tmp_path, client(flaky), sleeper=lambda _: None)
    assert path.read_bytes() == DATA
    assert ranges == ["bytes=0-", f"bytes={len(DATA) // 2}-"]


def test_finished_downloads_are_not_repeated(tmp_path: Path) -> None:
    first = download.download_video(opening(), tmp_path, client(serve))

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise AssertionError("downloaded twice")

    assert download.download_video(opening(), tmp_path, client(unreachable)) == first


def test_busy_server_is_given_time(tmp_path: Path) -> None:
    waits: list[float] = []

    def busy(request: httpx.Request) -> httpx.Response:
        return serve(request) if len(waits) == 6 else httpx.Response(503)

    download.download_video(opening(), tmp_path, client(busy), sleeper=waits.append)
    assert 60 <= sum(waits) <= 180


def test_missing_video_fails_at_once(tmp_path: Path) -> None:
    calls = []

    def missing(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(404)

    with pytest.raises(DownloadError, match="404"):
        download.download_video(opening(), tmp_path, client(missing), sleeper=lambda _: None)
    assert len(calls) == 1


@pytest.mark.parametrize("link", ["http://v.animethemes.moe/a", "https://evil.example/a"])
def test_other_addresses_are_refused(tmp_path: Path, link: str) -> None:
    with pytest.raises(DownloadError, match="unexpected address"):
        download.download_video(opening(link), tmp_path, client(serve))


def test_cancel_keeps_the_part_for_later(tmp_path: Path) -> None:
    cancel = threading.Event()

    def stop(done: int, total: int | None) -> None:
        cancel.set()

    with pytest.raises(CancelledError):
        download.download_video(opening(), tmp_path, client(serve), on_bytes=stop, cancel=cancel)
    assert download.cached_video(tmp_path, opening()) is None
    assert next(tmp_path.rglob("*.part")).stat().st_size > 0
