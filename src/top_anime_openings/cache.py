from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from platformdirs import user_cache_path

API_TTL_SECONDS = 7 * 24 * 3600
MEDIA_TTL_SECONDS = 30 * 24 * 3600


def cache_root(override: Path | None = None) -> Path:
    if override is not None:
        return override.expanduser().resolve()
    return user_cache_path("tao", appauthor=False)


def write_json(path: Path, data: Any) -> None:
    """Write atomically, so an interrupted run never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class ApiCache:
    """Filesystem cache for provider responses."""

    def __init__(self, root: Path, ttl: float = API_TTL_SECONDS) -> None:
        self.root = root
        self.ttl = ttl

    def _path(self, *key: object) -> Path:
        payload = json.dumps(key, sort_keys=True, ensure_ascii=False)
        return self.root / f"{hashlib.sha256(payload.encode()).hexdigest()}.json"

    def get(self, *key: object) -> dict[str, Any] | None:
        path = self._path(*key)
        try:
            if time.time() - path.stat().st_mtime > self.ttl:
                return None
        except OSError:
            return None
        return read_json(path)

    def set(self, payload: dict[str, Any], *key: object) -> None:
        write_json(self._path(*key), payload)


def prune(root: Path, *, media_ttl: float = MEDIA_TTL_SECONDS) -> None:
    """Delete videos not used for a while and leftover uploads."""
    now = time.time()
    for directory in (root / "media").glob("*"):
        try:
            newest = max((item.stat().st_mtime for item in directory.iterdir()), default=0)
        except OSError:
            continue
        if now - newest > media_ttl:
            shutil.rmtree(directory, ignore_errors=True)
    for upload in (root / "uploads").glob("*"):
        if now - upload.stat().st_mtime > 24 * 3600:
            upload.unlink(missing_ok=True)


def evict_media(root: Path, size: int, keep: set[str]) -> None:
    """Free ``size`` bytes by deleting downloaded videos, the longest unused first."""
    videos = []
    for video in (root / "media").glob("*/video.webm*"):
        if video.parent.name not in keep:
            details = video.stat()
            videos.append((details.st_mtime, details.st_size, video.parent))
    for _, freed, directory in sorted(videos):
        if size <= 0:
            return
        shutil.rmtree(directory, ignore_errors=True)
        size -= freed
