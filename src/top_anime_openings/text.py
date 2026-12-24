"""Turn whatever the user typed or pasted into a ranking."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from top_anime_openings.errors import InputError
from top_anime_openings.models import (
    DEFAULT_TITLE,
    MAX_ENTRIES,
    OutputConfig,
    Ranking,
    RankingEntry,
    ThemeType,
)

# "1. x", "1) x", "1: x", "#1 x". "2.5 Jigen no Ririsa" is a title, hence (?!\d).
_STRONG_RANK = re.compile(
    r"^(?:#\s*(\d{1,3})(?:\s*[.):\]]+|\s+-|(?=\s|$))|(\d{1,3})\s*[.):\]]+(?!\d))"
)
# "1 x", "1 - x", "1 | x" could also be a title such as "86 - Hands Up to the Sky".
_WEAK_RANK = re.compile(r"^(\d{1,3})(?:\s*[|;]|\s+-)?\s+(?=\S)")
_BULLET = re.compile(r"^[-*•·]\s+")
_SEPARATOR = re.compile(r"\s*[|;\t]\s*|\s+-\s+")
_QUOTED = re.compile(r'^["“”«»„](.+)["“”«»„]$')

_THEME = (
    r"(?P<type>OP|ED|OPENING|ENDING|INSERT|ABERTURA|ENCERRAMENTO)\s*(?:#?\s*(?P<sequence>\d{1,3}))?"
)
_THEME_ONLY = re.compile(rf"^{_THEME}$", re.IGNORECASE)
_THEME_TRAILING = re.compile(rf"^(?P<anime>.+?)[\s:,]+{_THEME}$", re.IGNORECASE)
_THEME_TYPES: dict[str, ThemeType] = {
    "OP": "OP",
    "OPENING": "OP",
    "ABERTURA": "OP",
    "ED": "ED",
    "ENDING": "ED",
    "ENCERRAMENTO": "ED",
    "INSERT": "IN",
}


@dataclass
class _Line:
    text: str
    strong_rank: int | None = None


def _normalize(raw: str) -> str:
    # Ordinals ("1º") would become letters under NFKC.
    line = re.sub(r"(?<=\d)\s*[ºª°]", ".", raw.replace("\t", " | "))
    line = unicodedata.normalize("NFKC", line)
    line = re.sub("\\s*\u2014\\s*|\\s+[\u2013\u2015]\\s*", " - ", line)
    return re.sub(r"\s+", " ", line).strip()


def _clean(value: str) -> str:
    value = value.strip()
    quoted = _QUOTED.match(value)
    return quoted.group(1).strip() if quoted else value


def _theme(match: re.Match[str]) -> tuple[ThemeType, int]:
    return _THEME_TYPES[match["type"].upper()], max(1, int(match["sequence"] or 1))


def _parse_entry(text: str, rank: int) -> RankingEntry:
    left, _, right = (_clean(part) for part in _partition(text))

    if right:
        only = _THEME_ONLY.match(right)
        if only:
            return _by_number(rank, left, *_theme(only))

        # "Naruto OP4 - Go!!!": the number is redundant once the song is known.
        trailing = _THEME_TRAILING.match(left)
        if trailing:
            return RankingEntry(rank=rank, title=right, anime=_clean(trailing["anime"]))
        return RankingEntry(rank=rank, title=left, anime=right)

    trailing = _THEME_TRAILING.match(left)
    if trailing:
        return _by_number(rank, _clean(trailing["anime"]), *_theme(trailing))
    return RankingEntry(rank=rank, title=left)


def _partition(text: str) -> tuple[str, str, str]:
    match = _SEPARATOR.search(text)
    if match is None:
        return text, "", ""
    return text[: match.start()], match.group(), text[match.end() :]


def _by_number(rank: int, anime: str, theme_type: ThemeType, sequence: int) -> RankingEntry:
    return RankingEntry(
        rank=rank,
        title=f"{anime} {theme_type}{sequence}",
        anime=anime,
        theme_type=theme_type,
        sequence=sequence,
    )


def _has_text(value: str) -> bool:
    return any(char.isalnum() for char in value)


def _strip_weak_ranks(lines: list[_Line]) -> list[int] | None:
    """Accept "1 Title" numbering only when the numbers are exactly 1..n."""
    matches = [_WEAK_RANK.match(line.text) for line in lines]
    ranks = [int(match[1]) for match in matches if match]
    if sorted(ranks) != list(range(1, len(lines) + 1)):
        return None
    for line, match in zip(lines, matches, strict=True):
        assert match is not None
        line.text = line.text[match.end() :]
    return ranks


def parse_ranking_text(text: str) -> Ranking:
    title = DEFAULT_TITLE
    lines: list[_Line] = []

    for raw in text.splitlines():
        line = _normalize(raw)
        strong = _STRONG_RANK.match(line)
        if strong:
            rest = line[strong.end() :].strip()
            if _has_text(rest):
                lines.append(_Line(rest, int(strong[1] or strong[2])))
            continue
        if line.startswith("#"):
            heading = line.lstrip("# ")
            if heading and title == DEFAULT_TITLE:
                title = heading
            continue
        line = _BULLET.sub("", line)
        if _has_text(line):
            lines.append(_Line(line))

    if not lines:
        raise InputError("The list is empty. Write one opening per line.")
    if len(lines) > MAX_ENTRIES:
        raise InputError(f"The list has {len(lines)} openings; the maximum is {MAX_ENTRIES}.")

    ranks: list[int] | None = [line.strong_rank for line in lines if line.strong_rank]
    if not ranks:
        ranks = _strip_weak_ranks(lines)
    # Partial or repeated numbering cannot be trusted: the order of the lines wins.
    if ranks is None or len(ranks) != len(lines) or len(set(ranks)) != len(ranks):
        ranks = list(range(1, len(lines) + 1))

    return Ranking(
        title=title,
        entries=[_parse_entry(line.text, rank) for line, rank in zip(lines, ranks, strict=True)],
        output=OutputConfig(),
    )


def _read_text(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InputError(f"Cannot read {path}: {exc.strerror or exc}") from exc
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Older Windows editors save in the system code page.
        return data.decode("cp1252", errors="replace")


def format_validation_error(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc']) or 'file'}: {error['msg']}"
        for error in exc.errors()
    )


def load_ranking(path: Path) -> Ranking:
    text = _read_text(path)
    if path.suffix.lower() != ".json":
        return parse_ranking_text(text)
    try:
        ranking = Ranking.model_validate_json(text)
    except ValidationError as exc:
        raise InputError(f"{path.name}: {format_validation_error(exc)}") from exc
    for entry in ranking.entries:
        if entry.source:
            entry.source = str((path.parent / Path(entry.source).expanduser()).resolve())
    return ranking
