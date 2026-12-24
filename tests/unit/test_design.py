from __future__ import annotations

import re

import pytest

from top_anime_openings import overlay
from top_anime_openings.color import NEUTRAL, pick_distinct, signature_colors
from top_anime_openings.highlight import choose_start


def seconds(value: str) -> float:
    hours, minutes, rest = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(rest)


def card_spans(document: str) -> list[tuple[float, float]]:
    return [
        (seconds(m[1]), seconds(m[2]))
        for m in re.finditer(r"^Dialogue: 20,([^,]+),([^,]+),.*iclip", document, re.MULTILINE)
    ]


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
@pytest.mark.parametrize(("rank", "roll"), [(3, None), (1, 5), (88, None)])
def test_card_covers_every_frame_until_it_is_gone(fps: int, rank: int, roll: int | None) -> None:
    document = overlay.clip_overlay(
        overlay.Caption(rank, "Song"),
        width=1920,
        height=1080,
        fps=fps,
        duration=15,
        color="FF0000",
        card=True,
        roll_from=roll,
    )
    spans = card_spans(document)
    end = max(span[1] for span in spans)
    for frame in range(int(end * fps)):
        moment = frame / fps
        shown = [span for span in spans if span[0] <= moment < span[1]]
        assert len(shown) == 1, f"frame {frame}"


def test_user_text_cannot_inject_styling() -> None:
    document = overlay.clip_overlay(
        overlay.Caption(1, "a{\\fs900}b\\Nc", "x\ny"),
        width=1280,
        height=720,
        fps=24,
        duration=5,
        color="FF0000",
        card=False,
    )
    assert "\\{" in document
    assert "{\\fs900}" not in document
    assert "\\Nc" not in document
    assert all(
        line.startswith("Dialogue:") for line in document.split("Effect, Text\n")[1].splitlines()
    )


def test_long_text_is_fitted_to_the_width() -> None:
    face = overlay.text_face()
    text, size = overlay.fit(face, "A very long title " * 10, 60, 700)
    assert text.endswith("…")
    assert face.width(text, size) <= 700


def test_color_stands_out_from_the_picture() -> None:
    blue, orange = bytes((20, 60, 200)), bytes((240, 140, 20))
    best = signature_colors(blue * 95 + orange * 5)[0]
    red, _, blueness = (int(best[i : i + 2], 16) for i in (0, 2, 4))
    assert red > blueness


def test_grey_video_gets_a_neutral_color() -> None:
    assert signature_colors(bytes((90, 90, 90)) * 50) == [NEUTRAL]


def test_neighbours_get_different_colors() -> None:
    assert pick_distinct([["FF0000"], ["FA0A0A", "00FF00"], ["00FF00"]]) == [
        "FF0000",
        "00FF00",
        "00FF00",
    ]


def test_highlight_starts_at_the_loud_part() -> None:
    levels = [0.2] * 160 + [1.0] * 80 + [0.2] * 120
    assert choose_start(levels, 90, 15) == pytest.approx(42.5, abs=2.5)
