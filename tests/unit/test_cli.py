from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import Catalog, theme
from top_anime_openings import cli, settings
from top_anime_openings.lockfile import read_lockfile, write_lockfile
from top_anime_openings.make import MakeResult

runner = CliRunner()


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch, catalog: Catalog) -> list:
    """Replace the network and the rendering; collect what would be rendered."""
    themes = {
        "Gurenge": [theme("Gurenge", "Kimetsu no Yaiba")],
        "Blue Bird": [theme("Blue Bird", "Bakuman"), theme("Blue Bird", "Naruto")],
    }
    monkeypatch.setattr(cli, "Resolver", lambda cache: catalog(themes=themes))
    calls: list = []

    def fake(lockfile, output, **_):  # type: ignore[no-untyped-def]
        calls.append(lockfile)
        return MakeResult(output, 75, len(lockfile.entries))

    monkeypatch.setattr(cli, "make_video", fake)
    return calls


def write(tmp_path: Path, text: str) -> str:
    path = tmp_path / "list.txt"
    path.write_text(text)
    return str(path)


def test_terms_are_asked_once(made: list, tmp_path: Path) -> None:
    path = write(tmp_path, "Gurenge")
    assert runner.invoke(cli.app, ["make", path]).exit_code == cli.EXIT_TERMS
    assert runner.invoke(cli.app, ["make", path, "--accept-animethemes-terms"]).exit_code == 0
    assert runner.invoke(cli.app, ["make", path]).exit_code == 0
    assert len(made) == 2


def test_doubtful_matches_need_permission(made: list, tmp_path: Path) -> None:
    settings.accept_terms()
    path = write(tmp_path, "Blue Bird")
    assert runner.invoke(cli.app, ["make", path]).exit_code == cli.EXIT_UNSURE
    assert made == []
    assert runner.invoke(cli.app, ["make", path, "--best-guess"]).exit_code == 0


def test_choosing_by_hand_in_the_lockfile(made: list, tmp_path: Path) -> None:
    settings.accept_terms()
    path = write(tmp_path, "Blue Bird")
    assert runner.invoke(cli.app, ["resolve", path]).exit_code == cli.EXIT_UNSURE
    lock = tmp_path / "list.lock.json"
    chosen = read_lockfile(lock)
    chosen.entries[0].opening = chosen.entries[0].alternatives[1]
    write_lockfile(chosen, lock)
    options = ["--full", "--countdown", "--height", "720"]
    assert runner.invoke(cli.app, ["make", str(lock), *options]).exit_code == 0
    assert made[0].entries[0].opening == chosen.entries[0].alternatives[1]
    output = made[0].output
    assert (output.width, output.height) == (1280, 720)
    assert (output.excerpt_seconds, output.countdown) == (None, True)


def test_missing_file_is_explained(tmp_path: Path) -> None:
    settings.accept_terms()
    result = runner.invoke(cli.app, ["make", str(tmp_path / "nope.txt")])
    assert result.exit_code == cli.EXIT_INPUT
    assert "Cannot read" in result.output
