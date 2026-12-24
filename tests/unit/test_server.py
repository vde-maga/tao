from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from conftest import Catalog, theme
from top_anime_openings.errors import CancelledError, DiskSpaceError
from top_anime_openings.make import MakeResult
from top_anime_openings.web import server
from top_anime_openings.web.server import TaoApp, free_path

LOCAL = {"X-Tao": "1"}


@pytest.fixture
def client(tmp_path: Path, catalog: Catalog) -> Iterator[TestClient]:
    resolver = catalog(themes={"Gurenge": [theme("Gurenge", "Kimetsu no Yaiba")]})
    app = TaoApp(tmp_path / "cache", tmp_path / "videos", resolver).build()
    with TestClient(app, base_url="http://127.0.0.1", headers=LOCAL) as test_client:
        yield test_client


def project(client: TestClient) -> dict[str, Any]:
    client.post("/api/terms")
    entry = client.post("/api/resolve", json={"rank": 1, "title": "Gurenge"}).json()
    return {"title": "Avó: as melhores?", "entries": [entry]}


def finished(client: TestClient) -> dict[str, Any]:
    for _ in range(200):
        job = client.get("/api/job").json()
        if job["state"] != "running":
            return job
        time.sleep(0.01)
    raise AssertionError("the job never ended")


def test_other_websites_cannot_give_orders(client: TestClient) -> None:
    assert client.post("/api/terms", headers={"X-Tao": ""}).status_code == 403
    assert client.get("/api/state", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/state").json()["terms_accepted"] is False


def test_nothing_is_searched_before_the_terms_are_accepted(client: TestClient) -> None:
    wanted = {"rank": 1, "title": "Gurenge"}
    assert client.post("/api/resolve", json=wanted).json()["error"] == "terms"
    client.post("/api/terms")
    assert client.post("/api/resolve", json=wanted).json()["opening"]["song"] == "Gurenge"


def test_finished_video_can_be_watched_and_saved(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(lockfile: Any, destination: Path, **_: Any) -> MakeResult:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"0123456789")
        return MakeResult(destination, 1.0, 1)

    monkeypatch.setattr(server, "make_video", fake)
    client.post("/api/make", json=project(client))
    assert finished(client)["file"] == "Avó as melhores.mp4"
    part = client.get("/api/video", headers={"Range": "bytes=2-4"})
    assert (part.status_code, part.content) == (206, b"234")
    saved = client.get("/api/video?download").headers["content-disposition"]
    assert saved.startswith("attachment")


def test_failure_is_reported_with_a_reason(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: Any, **__: Any) -> MakeResult:
        raise DiskSpaceError("full")

    monkeypatch.setattr(server, "make_video", full)
    client.post("/api/make", json=project(client))
    job = finished(client)
    assert (job["state"], job["error"]) == ("failed", "disk")


def test_one_video_at_a_time_and_cancel(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(*_: Any, cancel: threading.Event, **__: Any) -> MakeResult:
        assert cancel.wait(5)
        raise CancelledError("cancelled")

    monkeypatch.setattr(server, "make_video", slow)
    body = project(client)
    assert client.post("/api/make", json=body).status_code == 200
    assert client.post("/api/make", json=body).status_code == 409
    client.post("/api/job/cancel")
    assert finished(client)["state"] == "cancelled"


def test_page_cannot_read_files_it_did_not_upload(client: TestClient, tmp_path: Path) -> None:
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"x")
    body = {"entries": [{"rank": 1, "title": "x", "source": str(secret)}]}
    assert client.post("/api/make", json=body).json()["error"] == "input"


def test_uploads_must_be_videos(client: TestClient, tmp_path: Path) -> None:
    assert client.put("/api/upload?name=a.exe", content=b"x").status_code == 400
    assert client.put("/api/upload?name=a.mp4", content=b"not a video").json()["error"] == "media"
    assert list((tmp_path / "cache" / "uploads").iterdir()) == []


@pytest.mark.parametrize(
    ("title", "name"),
    [("../../etc/passwd", "etc passwd.mp4"), ("???", "tao.mp4"), ("CON", "CON video.mp4")],
)
def test_titles_become_safe_file_names(tmp_path: Path, title: str, name: str) -> None:
    path = free_path(tmp_path, title)
    assert path.parent == tmp_path
    assert path.name.lstrip(". ") == name


def test_older_videos_are_never_overwritten(tmp_path: Path) -> None:
    (tmp_path / "Top.mp4").touch()
    assert free_path(tmp_path, "Top").name == "Top (2).mp4"
