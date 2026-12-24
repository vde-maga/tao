"""The few choices remembered between runs."""

from __future__ import annotations

from pathlib import Path

from platformdirs import user_config_path, user_videos_path

from top_anime_openings.cache import read_json, write_json


def _settings_path() -> Path:
    return user_config_path("tao", appauthor=False) / "settings.json"


def terms_accepted() -> bool:
    return (read_json(_settings_path()) or {}).get("terms_accepted") is True


def accept_terms() -> None:
    write_json(_settings_path(), {"terms_accepted": True})


def fonts_dir() -> Path:
    """Where the fonts the user adds are kept."""
    return _settings_path().parent / "fonts"


def default_output_dir() -> Path:
    return user_videos_path() / "tao"
