"""Download videos into the local cache, resuming interrupted transfers."""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from top_anime_openings.errors import CancelledError, DownloadError, MediaError, VideoGoneError
from top_anime_openings.ffmpeg import probe
from top_anime_openings.http import USER_AGENT, retry_wait
from top_anime_openings.lockfile import Opening

ALLOWED_HOST = "v.animethemes.moe"
CHUNK_SIZE = 256 * 1024
# The server turns clients away for a while when it is busy; about two minutes in all.
MAX_ATTEMPTS = 8

ByteProgress = Callable[[int, int | None], None]


class _Retry(Exception):
    def __init__(self, reason: str, response: httpx.Response | None = None) -> None:
        super().__init__(reason)
        self.response = response


def new_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30.0, connect=15.0), follow_redirects=False)


def _check_link(link: str) -> None:
    url = httpx.URL(link)
    if url.scheme != "https" or url.host != ALLOWED_HOST:
        raise DownloadError(f"Refusing to download from an unexpected address: {link}")


def is_gone(client: httpx.Client, link: str) -> bool:
    """Ask for a single byte. Only a clear "not found" counts, not a busy server."""
    headers = {"User-Agent": USER_AGENT, "Range": "bytes=0-0"}
    try:
        with client.stream("GET", link, headers=headers) as response:
            return response.status_code in (404, 410)
    except httpx.TransportError:
        return False


def media_dir(cache_dir: Path, opening: Opening) -> Path:
    return cache_dir / "media" / str(opening.video_id)


def cached_video(cache_dir: Path, opening: Opening) -> Path | None:
    path = media_dir(cache_dir, opening) / "video.webm"
    return path if path.is_file() else None


def _total_size(response: httpx.Response) -> int | None:
    match = re.search(r"/(\d+)$", response.headers.get("content-range", ""))
    if match:
        return int(match[1])
    length = response.headers.get("content-length", "")
    return int(length) if response.status_code == 200 and length.isdigit() else None


def _transfer(
    client: httpx.Client,
    link: str,
    part: Path,
    on_bytes: ByteProgress | None,
    cancel: threading.Event | None,
) -> None:
    offset = part.stat().st_size if part.exists() else 0
    # The CDN rejects requests that do not ask for a range.
    headers = {"User-Agent": USER_AGENT, "Range": f"bytes={offset}-"}
    try:
        with client.stream("GET", link, headers=headers) as response:
            if response.status_code == 416:
                part.unlink(missing_ok=True)
                raise _Retry("the partial file did not match")
            if response.status_code == 429 or response.status_code >= 500:
                raise _Retry(f"HTTP {response.status_code}", response)
            if response.status_code in (404, 410):
                raise VideoGoneError(f"{link}: HTTP {response.status_code}")
            if response.status_code not in (200, 206):
                raise DownloadError(f"{link}: HTTP {response.status_code}")

            resuming = response.status_code == 206 and offset > 0
            done = offset if resuming else 0
            total = _total_size(response)
            with part.open("ab" if resuming else "wb") as file:
                for chunk in response.iter_bytes(CHUNK_SIZE):
                    if cancel is not None and cancel.is_set():
                        raise CancelledError("cancelled")
                    file.write(chunk)
                    done += len(chunk)
                    if on_bytes is not None:
                        on_bytes(done, total)
    except httpx.TransportError as exc:
        raise _Retry(str(exc) or type(exc).__name__) from exc

    if total is not None and done != total:
        raise _Retry(f"received {done} of {total} bytes")


def download_video(
    opening: Opening,
    cache_dir: Path,
    client: httpx.Client,
    *,
    on_bytes: ByteProgress | None = None,
    cancel: threading.Event | None = None,
    sleeper: Callable[[float], object] | None = None,
) -> Path:
    # Waiting on the event ends at once when the user cancels.
    sleep = sleeper or (cancel.wait if cancel is not None else time.sleep)
    cached = cached_video(cache_dir, opening)
    if cached is not None:
        os.utime(cached)
        return cached

    _check_link(opening.video_link)
    directory = media_dir(cache_dir, opening)
    directory.mkdir(parents=True, exist_ok=True)
    part = directory / "video.webm.part"

    for attempt in range(MAX_ATTEMPTS):
        try:
            _transfer(client, opening.video_link, part, on_bytes, cancel)
            break
        except _Retry as exc:
            if attempt + 1 == MAX_ATTEMPTS:
                raise DownloadError(f"{opening.song}: {exc}") from exc
            sleep(retry_wait(exc.response, attempt))
            if cancel is not None and cancel.is_set():
                raise CancelledError("cancelled") from exc

    try:
        probe(part)
    except MediaError:
        part.unlink(missing_ok=True)
        raise
    final = directory / "video.webm"
    os.replace(part, final)
    return final
