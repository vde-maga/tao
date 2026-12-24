from __future__ import annotations

import os
import time
from pathlib import Path

from top_anime_openings.cache import ApiCache, prune


def age(path: Path, days: float) -> None:
    then = time.time() - days * 86400
    os.utime(path, (then, then))


def test_answers_expire(tmp_path: Path) -> None:
    cache = ApiCache(tmp_path)
    cache.set({"a": 1}, "query", {"x": 1})
    assert cache.get("query", {"x": 1}) == {"a": 1}
    assert cache.get("query", {"x": 2}) is None
    age(next(tmp_path.iterdir()), 8)
    assert cache.get("query", {"x": 1}) is None


def test_prune_keeps_recent_videos(tmp_path: Path) -> None:
    for name, days in (("old", 40), ("recent", 2)):
        video = tmp_path / "media" / name / "video.webm"
        video.parent.mkdir(parents=True)
        video.write_bytes(b"x")
        age(video, days)
    prune(tmp_path)
    assert [path.name for path in (tmp_path / "media").iterdir()] == ["recent"]
