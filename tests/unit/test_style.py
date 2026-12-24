from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any, get_args

import pytest

from top_anime_openings import ffmpeg, overlay
from top_anime_openings import style as styles
from top_anime_openings.models import OutputConfig
from top_anime_openings.presets import PRESETS
from top_anime_openings.style import Style

# rank, song, anime, artists, studios, season, theme
CAPTIONS: dict[str, tuple[Any, ...]] = {
    "plain": (3, "Gurenge", "Demon Slayer", ("LiSA",), ("ufotable",), "Spring 2019", "OP1"),
    "first": (
        1,
        "A Cruel Angel's Thesis",
        "Neon Genesis Evangelion",
        ("Yoko Takahashi",),
        ("Gainax", "Tatsunoko"),
        "Fall 1995",
        "OP1",
    ),
    "wrap": (
        100,
        "The Extremely Long Name Of A Song That Will Never Fit On One Line At All",
        "An Anime With A Name So Long That It Has To Be Shortened Somewhere Around Here",
        ("First Artist", "Second Artist", "Third"),
        ("A Studio With A Very Long Name Indeed",),
        "2001",
        "OP12",
    ),
    "bare": (12, "Tank!", None, (), (), None, None),
    "japanese": (2, "紅蓮華", "鬼滅の刃", ("LiSA",), ("ufotable",), "Spring 2019", "OP1"),
}
# Hashes of the documents made before there were styles:
# caption, width, height, fps, duration, colour, card, roll_from.
CLIPS: list[tuple[str, str, int, int, int, float, str, bool, int | None]] = [
    ("851f2cf924954f64", "plain", 1920, 1080, 30, 15.0, "FF8A3C", True, None),
    ("4dc245b5bb7b7d16", "first", 1920, 1080, 24, 15.0, "43EAD0", True, 5),
    ("a5a0007c65e0b3f1", "first", 1280, 720, 60, 15.0, "FFD21F", False, None),
    ("13a949380fc66ffe", "bare", 2520, 1080, 30, 3.0, "1646D8", True, None),
    ("0dd06844b4555706", "first", 1920, 1080, 30, 5.0, "FF0000", True, 5),
    ("dd4d86d45215f976", "japanese", 640, 360, 24, 4.0, "00FF00", True, None),
]
INTROS = [
    ("600c1a712c7a9e52", "Top Anime Openings", 1920, 1080, 30, 3.5),
    (
        "1292c69577a4d9bd",
        "As minhas openings favoritas de sempre, escolhidas pela avó",
        1280,
        720,
        24,
        2.0,
    ),
]


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def caption(name: str) -> overlay.Caption:
    return overlay.Caption(*CAPTIONS[name])


@pytest.mark.parametrize("case", CLIPS, ids=lambda case: f"{case[1]}-{case[4]}fps-{case[5]}s")
def test_default_style_draws_exactly_what_was_drawn_before(case: tuple[Any, ...]) -> None:
    expected, name, width, height, fps, duration, color, card, roll_from = case
    document = overlay.clip_overlay(
        caption(name),
        width=width,
        height=height,
        fps=fps,
        duration=duration,
        color=color,
        card=card,
        roll_from=roll_from,
        style=Style(),
    )
    assert digest(document) == expected


@pytest.mark.parametrize("case", INTROS)
def test_default_title_is_drawn_exactly_as_before(case: tuple[Any, ...]) -> None:
    expected, title, width, height, fps, duration = case
    document = overlay.intro_overlay(
        title, width=width, height=height, fps=fps, duration=duration, style=Style()
    )
    assert digest(document) == expected


def test_default_intro_pictures_are_cut_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(ffmpeg, "run_ffmpeg", lambda args, **_: calls.append(args))
    ffmpeg.render_intro(
        Path("intro.mov"),
        OutputConfig(),
        fps=30,
        duration=3.5,
        shots=[
            ffmpeg.Shot(Path("a.webm"), 10.0, "FF8A3C"),
            ffmpeg.Shot(Path("b.webm"), 20.5, "43EAD0"),
        ],
        music=(Path("a.webm"), 30.0),
        overlay="intro.ass",
        work_dir=Path("."),
        video_fade=(0.0, 0.5),
    )
    assert digest(json.dumps(calls[0])) == "ce8a730dab9f9e9a"


# --- every choice ---------------------------------------------------------


def variants() -> Iterator[tuple[str, dict[str, Any]]]:
    """One style for each value of each list of choices."""
    custom = {"type": "custom"}
    moves = get_args(styles.MotionType)
    for kind in moves:
        yield (
            f"motion-{kind}",
            {"entrance": {"type": kind}, "exit": {"type": kind}, "intro": {"motion": custom}},
        )
        yield f"title-{kind}", {"intro": {"motion": {"type": kind}}}
    for easing in get_args(styles.Easing):
        yield (
            f"easing-{easing}",
            {
                "entrance": {"easing": easing},
                "exit": {"easing": easing},
                "card": {"easing": easing},
            },
        )
    for easing in get_args(styles.KeyEasing):
        keys = [{"at": 0, "x": 90, "scale": 2, "rotation": 30, "opacity": 0, "blur": 5}]
        keys.append({"at": 1, "easing": easing})
        yield f"key-{easing}", {"entrance": {"type": "custom", "keys": keys, "mask": True}}
    for place in get_args(styles.NumberPlace):
        yield f"number-{place}", {"pieces": {"number": {"place": place}}}
    for place in get_args(styles.TextPlace):
        yield f"text-{place}", {"pieces": {"text": {"content": "by me", "place": place}}}
    for align in get_args(styles.Align):
        yield f"align-{align}", {"layout": {"align": align, "x": 0.5}, "intro": {"align": align}}
    for case in get_args(styles.Case):
        yield f"case-{case}", {"pieces": {"song": {"case": case}}, "intro": {"case": case}}
    for details in ("apart", "together"):
        yield f"details-{details}", {"layout": {"details": details, "y": 0, "x": 1}}
    for kind in ("none", "box", "bar"):
        yield f"background-{kind}", {"background": {"type": kind, "radius": 30}}
    for show in ("all", "start", "ends"):
        yield f"show-{show}", {"timing": {"show": show, "seconds": 3}}
    for look in ("window", "solid", "off"):
        for leave in ("zoom", "up", "left", "wipe", "fade", "custom"):
            yield f"card-{look}-{leave}", {"card": {"look": look, "exit": leave}}
    yield "card-custom-arrival", {"card": {"arrival": "custom", "look": "solid"}}
    for position in ("top", "middle", "bottom"):
        yield (
            f"intro-{position}",
            {"intro": {"position": position, "treatment": "flat"}, "progress": {"show": True}},
        )
    yield (
        "own-motion",
        {"pieces": {"song": {"entrance": {"type": "pop", "delay": 2}, "exit": {"type": "wipe"}}}},
    )
    yield (
        "huge",
        {
            "pieces": {
                "number": {"scale": 2, "prefix": "N.º "},
                "song": {"size": 260},
                "anime": {"size": 260},
                "studios": {"size": 260},
                "text": {"content": "x" * 80, "size": 260},
            },
            "layout": {"margin_x": 300, "margin_y": 240, "spacing": 1.8, "width": 0.3},
            "first": {"scale": 1.6, "color": "#123456"},
        },
    )
    yield (
        "bare",
        {"pieces": {name: {"show": False} for name in ("number", *styles.PIECE_ORDER)}},
    )
    for name, preset in PRESETS.items():
        yield f"preset-{name}", preset.model_dump()


def events(document: str) -> list[tuple[float, float, str]]:
    found = []
    for line in document.split("Effect, Text\n")[1].splitlines():
        assert line.startswith("Dialogue: "), line
        parts = line.split(",", 9)
        start, end = (
            sum(float(x) * unit for x, unit in zip(value.split(":"), (3600, 60, 1), strict=True))
            for value in parts[1:3]
        )
        found.append((start, end, parts[9]))
    return found


@pytest.mark.parametrize("data", [pytest.param(data, id=name) for name, data in variants()])
def test_every_choice_draws_inside_the_clip(data: dict[str, Any]) -> None:
    look = Style.model_validate(data)
    for name, duration in (("plain", 8.0), ("first", 8.0), ("wrap", 1.0)):
        document = overlay.clip_overlay(
            caption(name),
            width=640,
            height=360,
            fps=24,
            duration=duration,
            color="FF8A3C",
            card=True,
            roll_from=5,
            style=look,
        )
        for start, end, _ in events(document):
            assert 0 <= start < end <= duration
    title = overlay.intro_overlay(
        "As minhas openings", width=640, height=360, fps=24, duration=2.0, style=look
    )
    for start, end, _ in events(title):
        assert 0 <= start < end <= 2.0


# --- what a viewer would notice -------------------------------------------


@pytest.mark.parametrize("fps", [24, 60])
@pytest.mark.parametrize(
    "card",
    [{}, {"look": "solid", "exit": "up", "enter": 1.3, "hold": 1.0}, {"look": "off"}],
    ids=["default", "slow", "off"],
)
def test_card_seconds_is_when_the_picture_is_uncovered(card: dict[str, Any], fps: int) -> None:
    look = Style.model_validate({"card": card})
    document = overlay.clip_overlay(
        caption("first"),
        width=1920,
        height=1080,
        fps=fps,
        duration=12,
        color="FF0000",
        card=True,
        roll_from=5,
        style=look,
    )
    covered = max((end for _, end, text in events(document) if "\\p1" in text), default=0.0)
    seconds = overlay.card_seconds(look, fps=fps, duration=12, roll_from=5)
    # Events change half a frame early, and times are written in hundredths.
    assert seconds == pytest.approx(covered + 0.5 / fps if covered else 0.0, abs=0.011)


def test_flickering_keyframes_cannot_flash_the_screen() -> None:
    keys = [{"at": step / 10, "opacity": step % 2 == 0} for step in range(11)]
    look = Style.model_validate({"card": {"exit": "custom", "leave": 1, "leave_keys": keys}})
    document = overlay.clip_overlay(
        caption("plain"),
        width=1920,
        height=1080,
        fps=60,
        duration=12,
        color="FF0000",
        card=True,
        style=look,
    )
    seen = [
        (start, int(match[1], 16) if match else 0)
        for start, _, text in events(document)
        if "\\iclip" in text
        for match in [re.search(r"\\1a&H(\w\w)&", text)]
    ]
    turns: list[float] = []
    direction = 0
    for (_, before), (moment, after) in pairwise(seen):
        if after != before:
            step = 1 if after > before else -1
            if direction and step != direction:
                turns.append(moment)
            direction = step
    # Three flashes a second are six changes of direction.
    for first in turns:
        assert len([turn for turn in turns if first <= turn < first + 1]) <= 6
    assert overlay.calmed(look)


def test_a_line_with_its_own_movement_keeps_its_own_time() -> None:
    look = Style.model_validate({"pieces": {"anime": {"entrance": {"type": "fade", "delay": 3}}}})
    document = overlay.clip_overlay(
        caption("plain"),
        width=1920,
        height=1080,
        fps=24,
        duration=10,
        color="FF0000",
        card=False,
        style=look,
    )
    starts = {
        word: min(start for start, _, text in events(document) if word in text)
        for word in ("Gurenge", "Demon")
    }
    assert starts["Demon"] == pytest.approx(3, abs=0.05)
    assert starts["Gurenge"] < 0.5


def test_keyframes_move_the_words() -> None:
    keys = [{"at": 0, "x": 500, "rotation": 90, "scale": 2}, {"at": 1}]
    look = Style.model_validate({"entrance": {"type": "custom", "duration": 1, "keys": keys}})
    document = overlay.clip_overlay(
        caption("plain"),
        width=1920,
        height=1080,
        fps=10,
        duration=10,
        color="FF0000",
        card=False,
        style=look,
    )
    frames = [text for _, _, text in events(document) if "Demon" in text]
    first = frames[0]
    assert "\\frz-81.0" in first
    assert "\\fscx187" in first
    positions = [float(re.search(r"\\pos\(([\d.]+)", text)[1]) for text in frames[:10]]
    assert positions == sorted(positions, reverse=True)


def test_missing_letters_come_from_another_font() -> None:
    # Esperanto letters are not in the display font.
    document = overlay.clip_overlay(
        overlay.Caption(1, "Ĉiu tago"),
        width=1920,
        height=1080,
        fps=24,
        duration=5,
        color="FF0000",
        card=False,
    )
    assert re.search(r"\\fnM PLUS 1p\\b1\\fs[\d.]+\}Ĉ", document)


@pytest.mark.parametrize(
    "data",
    [
        {"colors": {"text": "red"}},
        {"pieces": {"song": {"size": 4000}}},
        {"pieces": {"song": {"font": "../../etc/passwd"}}},
        {"entrance": {"type": "custom", "keys": [{"at": 0}, {"at": 0.5}]}},
        {"entrance": {"keys": [{"at": 0}, {"at": 1, "x": 5}]}},
        {"card": {"leave_keys": [{"at": 0, "opacity": 0}, {"at": 1}]}},
        {"layout": {"order": ["song", "song"]}},
        {"surprise": True},
    ],
)
def test_invalid_styles_are_refused(data: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        Style.model_validate(data)


def test_styles_survive_being_saved() -> None:
    for preset in PRESETS.values():
        assert Style.model_validate_json(preset.model_dump_json()) == preset
    assert OutputConfig.model_validate({}).style == Style()
