from __future__ import annotations

from pathlib import Path

import pytest

from top_anime_openings.errors import InputError
from top_anime_openings.text import load_ranking, parse_ranking_text


def rows(text: str) -> list[tuple[int, str, str | None]]:
    return [(e.rank, e.title, e.anime) for e in parse_ranking_text(text).entries]


@pytest.mark.parametrize(
    "line",
    [
        "1. Gurenge - Demon Slayer",
        "1) Gurenge — Demon Slayer",
        "1º Gurenge – Demon Slayer",
        "#1 Gurenge | Demon Slayer",
        "1 - Gurenge - Demon Slayer",
        "- Gurenge ; Demon Slayer",
        '"Gurenge" - Demon Slayer',
        "Gurenge\tDemon Slayer",
    ],
)
def test_the_many_ways_people_write_a_line(line: str) -> None:
    assert rows(line) == [(1, "Gurenge", "Demon Slayer")]


def test_numbers_that_belong_to_the_title_are_kept() -> None:
    assert rows("86 - Hands Up to the Sky\n7 Seeds\n2.5 Jigen no Ririsa") == [
        (1, "86", "Hands Up to the Sky"),
        (2, "7 Seeds", None),
        (3, "2.5 Jigen no Ririsa", None),
    ]


def test_reversed_numbering_is_respected() -> None:
    assert rows("3. A\n2. B\n1. C") == [(1, "C", None), (2, "B", None), (3, "A", None)]


@pytest.mark.parametrize("text", ["1. A\n1. B\nC", "A\n2. B\nC", "5. A\nB\nC"])
def test_untrustworthy_numbering_falls_back_to_line_order(text: str) -> None:
    assert rows(text) == [(1, "A", None), (2, "B", None), (3, "C", None)]


def test_empty_numbered_lines_are_ignored() -> None:
    assert rows("1. A\n2.\n\n3. B\n---") == [(1, "A", None), (3, "B", None)]


def test_heading_names_the_video() -> None:
    ranking = parse_ranking_text("# As favoritas da avó\n1. A")
    assert ranking.title == "As favoritas da avó"


@pytest.mark.parametrize(
    ("line", "theme_type", "sequence"),
    [
        ("Naruto OP4", "OP", 4),
        ("Naruto - Opening 4", "OP", 4),
        ("Naruto: abertura 4", "OP", 4),
        ("Naruto ED", "ED", 1),
    ],
)
def test_anime_with_a_number(line: str, theme_type: str, sequence: int) -> None:
    entry = parse_ranking_text(line).entries[0]
    assert (entry.anime, entry.theme_type, entry.sequence) == ("Naruto", theme_type, sequence)


def test_song_name_wins_over_a_number() -> None:
    assert rows("Naruto OP4 - Go!!!") == [(1, "Go!!!", "Naruto")]


def test_titles_ending_in_common_words_are_not_themes() -> None:
    assert parse_ranking_text("Let Me In").entries[0].theme_type is None


@pytest.mark.parametrize("text", ["", "\n \n", "# only a heading", "1.\n2."])
def test_lists_without_openings_are_rejected(text: str) -> None:
    with pytest.raises(InputError):
        parse_ranking_text(text)


def test_too_many_openings_are_rejected() -> None:
    with pytest.raises(InputError, match="101"):
        parse_ranking_text("\n".join(f"Song {'x' * i}" for i in range(101)))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_files_from_any_editor(tmp_path: Path, encoding: str) -> None:
    path = tmp_path / "lista.txt"
    path.write_bytes("Canção - Avó".encode(encoding))
    entry = load_ranking(path).entries[0]
    assert (entry.title, entry.anime) == ("Canção", "Avó")


def test_json_sources_are_relative_to_the_list(tmp_path: Path) -> None:
    path = tmp_path / "list.json"
    path.write_text('{"entries": [{"rank": 1, "title": "Mine", "source": "clip.mp4"}]}')
    assert load_ranking(path).entries[0].source == str(tmp_path / "clip.mp4")


def test_broken_json_says_what_is_wrong(tmp_path: Path) -> None:
    path = tmp_path / "list.json"
    path.write_text('{"entries": [{"rank": 0, "title": "x"}]}')
    with pytest.raises(InputError, match="rank"):
        load_ranking(path)
