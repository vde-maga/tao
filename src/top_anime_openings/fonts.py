"""The fonts that can be written with: two come with tao, others the user adds."""

from __future__ import annotations

import hashlib
import io
import os
import re
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from fontTools.pens.basePen import NullPen
from fontTools.ttLib import TTFont

from top_anime_openings import settings
from top_anime_openings.cache import read_json, write_json
from top_anime_openings.errors import InputError
from top_anime_openings.style import USER_FONT

MAX_FONT_BYTES = 32 * 1024 * 1024
# Name records that say which family a font belongs to.
_FAMILY_NAMES = {1, 2, 4, 6, 16, 17, 21, 22}


@dataclass(frozen=True)
class Font:
    id: str
    name: str
    path: Path
    # How libass is asked for it.
    family: str
    bold: bool
    bundled: bool


def _bundled(font_id: str, filename: str, family: str, name: str, *, bold: bool) -> Font:
    path = Path(str(files("top_anime_openings") / "assets" / filename))
    return Font(font_id, name, path, family, bold, bundled=True)


BUNDLED = {
    font.id: font
    for font in (
        _bundled(
            "dela-gothic-one",
            "DelaGothicOne-Regular.ttf",
            "Dela Gothic One",
            "Dela Gothic One",
            bold=False,
        ),
        _bundled("m-plus-1p", "MPLUS1p-Bold.ttf", "M PLUS 1p", "M PLUS 1p Bold", bold=True),
    )
}


def find(font_id: str) -> Font:
    if font_id in BUNDLED:
        return BUNDLED[font_id]
    path = settings.fonts_dir() / font_id
    if not re.fullmatch(USER_FONT, font_id) or not path.is_file():
        raise InputError("A font of this style is not on this computer. Choose another font.")
    name = (read_json(path.with_suffix(".json")) or {}).get("name") or font_id
    return Font(font_id, str(name), path, f"tao-{path.stem}", bold=False, bundled=False)


def available() -> list[Font]:
    directory = settings.fonts_dir()
    added = sorted(
        (
            find(path.name)
            for path in directory.glob("font-*")
            if re.fullmatch(USER_FONT, path.name)
        ),
        key=lambda font: font.name.casefold(),
    )
    return [*BUNDLED.values(), *added]


def install(data: bytes) -> Font:
    """Keep a copy of a TrueType or OpenType font under a name of our own."""
    refused = InputError("This file is not a TrueType or OpenType font.")
    if len(data) > MAX_FONT_BYTES:
        raise refused
    stem = f"font-{hashlib.sha256(data).hexdigest()[:16]}"
    buffer = io.BytesIO()
    try:
        font = TTFont(io.BytesIO(data))
        outlines = "glyf" if "glyf" in font else "CFF "
        if font.flavor is not None or outlines not in font or not font["head"].unitsPerEm:
            raise refused
        characters = font.getBestCmap()
        if not characters:
            raise refused
        glyphs = font.getGlyphSet()
        for glyph in list(characters.values())[:200]:
            glyphs[glyph].draw(NullPen())
        names = font["name"]
        original = str(names.getBestFullName() or names.getBestFamilyName() or "")
        # A name of its own, so that libass cannot confuse it with another font.
        names.names = [record for record in names.names if record.nameID not in _FAMILY_NAMES]
        for name_id, value in ((1, f"tao-{stem}"), (2, "Regular"), (4, f"tao-{stem}"), (6, stem)):
            names.setName(value, name_id, 3, 1, 0x409)
        font.save(buffer)
    except InputError:
        raise
    except Exception as exc:
        # A damaged font can fail in any table, with any kind of error.
        raise refused from exc

    suffix = ".otf" if outlines == "CFF " else ".ttf"
    path = settings.fonts_dir() / f"{stem}{suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(buffer.getvalue())
    os.replace(temporary, path)
    write_json(path.with_suffix(".json"), {"name": " ".join(original.split())[:80]})
    return find(path.name)
