from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from conftest import Catalog
from top_anime_openings import fonts
from top_anime_openings.cli import app as cli
from top_anime_openings.make import MakeResult
from top_anime_openings.presets import PRESETS
from top_anime_openings.style import Style
from top_anime_openings.web import server
from top_anime_openings.web.server import TaoApp

FONT = fonts.BUNDLED["m-plus-1p"].path


@pytest.fixture
def client(tmp_path: Path, catalog: Catalog) -> Iterator[TestClient]:
    service = TaoApp(tmp_path / "cache", tmp_path / "videos", catalog()).build()
    with TestClient(service, base_url="http://127.0.0.1", headers={"X-Tao": "1"}) as test_client:
        yield test_client


def wanted(**changes: Any) -> dict[str, Any]:
    return {
        "moment": "caption",
        "kind": "still",
        "channel": "test",
        "title": "My openings",
        "output": {"width": 640, "height": 360},
        "entries": [
            {"rank": 1, "title": "One", "anime": "First"},
            {"rank": 2, "title": "Two", "anime": "Second"},
        ],
        **changes,
    }


def test_preview_shows_the_captions_where_the_style_puts_them(client: TestClient) -> None:
    low = client.post("/api/preview", json=wanted()).json()
    top = {"layout": {"y": 0}}
    high = client.post("/api/preview", json=wanted(output={"style": top})).json()
    assert high["box"][1] < 0.2 < low["box"][1]
    picture = client.get(high["url"])
    assert picture.status_code == 200
    assert picture.content.startswith(b"\x89PNG")


def test_preview_is_closed_to_other_websites(client: TestClient) -> None:
    assert client.post("/api/preview", json=wanted(), headers={"X-Tao": ""}).status_code == 403
    host = {"Host": "evil.example"}
    assert client.get("/api/preview/0.png", headers=host).status_code == 400


@pytest.mark.parametrize(
    "changes",
    [
        {"entries": [{"rank": 1, "title": "x", "source": "/etc/passwd"}]},
        {"entries": [{"rank": 1, "title": "x", "source": "../secret.mp4"}]},
        {"output": {"style": {"colors": {"accent": "#FF0000,drawbox"}}}},
        {"channel": "../up"},
        {"moment": "everything"},
    ],
)
def test_preview_refuses_what_it_should_not_be_given(
    client: TestClient, changes: dict[str, Any]
) -> None:
    assert client.post("/api/preview", json=wanted(**changes)).status_code == 400


@pytest.mark.parametrize(
    "name", ["..%2F..%2Fsettings.json", "fonts", "proxy-0123456789abcdef01234567.mp4"]
)
def test_only_finished_previews_can_be_read(client: TestClient, name: str) -> None:
    assert client.get(f"/api/preview/{name}").status_code == 404


def add(client: TestClient, name: str, data: bytes) -> Any:
    return client.put(f"/api/fonts?name={name}", content=data)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("notes.ttf", b"this is not a font"),
        ("cut.ttf", FONT.read_bytes()[:2000]),
        ("font.exe", FONT.read_bytes()),
        ("empty.otf", b""),
    ],
)
def test_what_is_not_a_font_is_refused(client: TestClient, name: str, data: bytes) -> None:
    assert add(client, name, data).status_code == 400
    assert [font["bundled"] for font in client.get("/api/fonts").json()] == [True, True]


def test_an_added_font_can_be_written_with(client: TestClient) -> None:
    added = add(client, "../../mine.ttf", FONT.read_bytes()).json()
    assert added["id"].startswith("font-") and added["name"] == "M PLUS 1p Bold"
    assert added in client.get("/api/fonts").json()
    look = {"fonts": {"display": added["id"]}}
    assert client.post("/api/style/check", json={"style": look}).status_code == 200
    drawn = client.post("/api/preview", json=wanted(output={"style": look}))
    assert client.get(drawn.json()["url"]).status_code == 200


def test_a_font_that_is_gone_is_reported_before_anything_is_made(client: TestClient) -> None:
    look = {"fonts": {"display": "font-0123456789abcdef.ttf"}}
    assert client.post("/api/style/check", json={"style": look}).status_code == 400
    project = {
        "output": {"style": look},
        "entries": [{"rank": 1, "title": "x", "source": "a.mp4"}],
    }
    reply = client.post("/api/make", json=project)
    assert reply.status_code == 400
    assert "font" in reply.json()["detail"]


def test_the_video_is_made_with_the_chosen_style(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[Style] = []

    def fake(lockfile: Any, destination: Path, **_: Any) -> MakeResult:
        made.append(lockfile.output.style)
        return MakeResult(destination, 1.0, 1)

    monkeypatch.setattr(server, "make_video", fake)
    uploads = tmp_path / "cache" / "uploads"
    uploads.mkdir(parents=True)
    (uploads / "own.mp4").write_bytes(b"x")
    look = PRESETS["typewriter"].model_dump()
    project = {
        "output": {"style": look},
        "entries": [{"rank": 1, "title": "x", "source": "own.mp4"}],
    }
    assert client.post("/api/make", json=project).status_code == 200
    for _ in range(200):
        if made:
            break
        time.sleep(0.01)
    assert made == [PRESETS["typewriter"]]


def test_command_line_explains_a_broken_style_file(tmp_path: Path) -> None:
    look = tmp_path / "look.json"
    look.write_text('{"style": {"colors": {"text": "white"}}}', encoding="utf-8")
    result = CliRunner().invoke(cli, ["make", "list.txt", "--style", str(look)])
    assert result.exit_code == 2
    assert "style.colors.text" in result.output.replace("\n", "")
