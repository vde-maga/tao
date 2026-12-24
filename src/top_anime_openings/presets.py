"""Ready-made looks, each built from the same settings the user has."""

from __future__ import annotations

from typing import Any

from top_anime_openings.style import Style

# The keys name the looks on the page, see strings.js.
_PRESETS: dict[str, dict[str, Any]] = {
    "classic": {},
    # A solid band of the video's colour along the bottom, like a music channel.
    "band": {
        "colors": {"text": "#000000", "outline": "#000000"},
        "pieces": {
            "number": {"color": "text", "outline": 0, "halo": 0},
            "song": {"size": 80, "outline": 0, "halo": 0},
            "anime": {"size": 46, "outline": 0, "halo": 0},
            "artists": {"size": 46, "outline": 0, "halo": 0},
            "studios": {"size": 34, "outline": 0, "halo": 0},
            "season": {"size": 34, "outline": 0, "halo": 0},
            "theme": {"size": 34, "outline": 0, "halo": 0},
        },
        "layout": {"margin_x": 72, "margin_y": 48, "gap": 48},
        "background": {"type": "bar", "color": "accent", "opacity": 1, "padding": 34},
        "entrance": {"type": "left", "duration": 0.6, "stagger": 0.08},
        "exit": {"type": "left", "duration": 0.35},
        "card": {"look": "solid", "color": "accent", "numeral": "text", "exit": "up"},
        "intro": {
            "color": "#FFFFFF",
            "position": "bottom",
            "size": 0.6,
            "treatment": "dimmed",
            "motion": {"type": "left"},
        },
        "first": {"scale": 1.15},
    },
    # A printed page: black on white paper, the position large in a corner.
    "magazine": {
        "colors": {"text": "#111111", "outline": "#FFFFFF"},
        "pieces": {
            "number": {"place": "top-right", "scale": 1.15, "outline": 2, "halo": 0},
            "song": {"size": 92, "case": "upper", "outline": 0, "halo": 0},
            "anime": {"size": 46, "outline": 0, "halo": 0},
            "artists": {"size": 36, "outline": 0, "halo": 0, "case": "upper"},
            "studios": {"size": 30, "outline": 0, "halo": 0},
            "season": {"size": 30, "outline": 0, "halo": 0},
            "theme": {"show": False},
        },
        "layout": {
            "margin_x": 96,
            "margin_y": 96,
            "details": "together",
            "width": 0.62,
            "order": ["anime", "song", "artists", "studios", "season"],
        },
        "background": {"type": "box", "color": "#FFFFFF", "opacity": 1, "padding": 34},
        "entrance": {"type": "wipe", "duration": 0.6, "stagger": 0.1},
        "exit": {"type": "wipe", "duration": 0.35},
        "card": {"color": "#FFFFFF", "exit": "wipe", "enter": 0.4, "easing": "in_out"},
        "intro": {
            "treatment": "flat",
            "brightness": 1,
            "color": "#111111",
            "case": "upper",
            "position": "top",
            "motion": {"type": "wipe", "duration": 0.6},
        },
        "first": {"scale": 1.2, "color": "same"},
    },
    # Film credits: centred, quiet, slow.
    "cinema": {
        "pieces": {
            "number": {
                "place": "above",
                "prefix": "N.º ",
                "scale": 0.5,
                "font": "text",
                "color": "accent",
                "outline": 0,
            },
            "song": {"font": "text", "size": 76, "outline": 0},
            "anime": {"size": 46, "outline": 0},
            "artists": {"size": 38, "outline": 0, "opacity": 0.8},
            "studios": {"show": False},
            "season": {"show": False},
            "theme": {"show": False},
        },
        "layout": {"x": 0.5, "align": "center", "margin_y": 100, "details": "together"},
        "entrance": {"type": "fade", "duration": 1.4, "easing": "gentle", "stagger": 0.35},
        "exit": {"type": "fade", "duration": 0.9, "easing": "gentle"},
        "card": {
            "look": "solid",
            "color": "#000000",
            "numeral": "text",
            "font": "text",
            "size": 0.4,
            "enter": 0.6,
            "hold": 0.8,
            "leave": 0.9,
            "exit": "fade",
            "easing": "gentle",
            "roll_seconds": 2.4,
        },
        "intro": {
            "font": "text",
            "treatment": "dimmed",
            "brightness": 0.6,
            "size": 0.55,
            "align": "center",
            "cuts": 4,
            "motion": {"type": "fade", "duration": 1.2, "easing": "gentle", "stagger": 0.4},
        },
        "first": {"scale": 1.25},
    },
    # Typed out letter by letter at the top, on a dark slip, with a progress line.
    "typewriter": {
        "colors": {"accent_from": "fixed", "accent": "#43EAD0"},
        "pieces": {
            "number": {"font": "text", "prefix": "#", "scale": 0.7, "outline": 0, "halo": 0},
            "song": {"font": "text", "size": 68, "color": "accent", "outline": 0, "halo": 0},
            "anime": {"size": 42, "outline": 0, "halo": 0},
            "artists": {"size": 42, "outline": 0, "halo": 0},
            "studios": {"size": 30, "outline": 0, "halo": 0},
            "season": {"size": 30, "outline": 0, "halo": 0},
            "theme": {"size": 30, "outline": 0, "halo": 0},
        },
        "layout": {"y": 0, "details": "together", "width": 0.75},
        "background": {"type": "box", "color": "#000000", "opacity": 0.82, "padding": 36},
        "entrance": {"type": "typewriter", "duration": 0.9, "easing": "linear", "stagger": 0.45},
        "exit": {"type": "typewriter", "duration": 0.5, "easing": "linear"},
        "card": {
            "color": "#000000",
            "font": "text",
            "size": 0.6,
            "exit": "left",
            "easing": "in_out",
        },
        "intro": {
            "font": "text",
            "color": "accent",
            "treatment": "dimmed",
            "brightness": 0.45,
            "size": 0.7,
            "motion": {"type": "typewriter", "duration": 0.9, "easing": "linear", "stagger": 0.5},
        },
        "progress": {"show": True, "place": "top", "thickness": 12},
    },
    # Loud: a new colour for each opening, thick outlines, everything jumps in.
    "party": {
        "colors": {
            "accent_from": "palette",
            "palette": ["#FF5C8A", "#FFD21F", "#43EAD0", "#FF8A3C"],
            "outline": "#1A0B2E",
        },
        "pieces": {
            "number": {"scale": 1.3, "outline": 3, "halo": 0},
            "song": {"size": 100, "case": "upper", "color": "accent", "outline": 2.6, "halo": 0},
            "anime": {"font": "display", "size": 54, "outline": 2.6, "halo": 0},
            "artists": {"size": 50, "outline": 2.6, "halo": 0},
            "studios": {"show": False},
            "season": {"size": 36, "outline": 2.4, "halo": 0},
            "theme": {"size": 36, "color": "accent", "outline": 2.4, "halo": 0},
        },
        "layout": {"x": 1, "align": "right", "spacing": 1.08, "gap": 44},
        "entrance": {"type": "pop", "duration": 0.55, "easing": "overshoot", "stagger": 0.1},
        "exit": {"type": "pop", "duration": 0.3, "stagger": 0.04},
        "card": {"enter": 0.45, "hold": 0.4, "easing": "overshoot", "size": 0.92},
        "intro": {
            "align": "center",
            "brightness": 1,
            "cuts": 24,
            "color": "#FFFFFF",
            "motion": {"type": "pop", "easing": "overshoot", "stagger": 0.15},
        },
        "first": {"scale": 1.25, "color": "#FFD21F"},
    },
}

PRESETS: dict[str, Style] = {name: Style.model_validate(data) for name, data in _PRESETS.items()}
