"""Local HTTP server behind the web app. It only listens on this computer."""

from __future__ import annotations

import hashlib
import logging
import re
import socket
import subprocess
import sys
import threading
import uuid
import webbrowser
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

import httpx
import uvicorn
from pydantic import BaseModel, Field, ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from top_anime_openings import __version__, fonts, overlay, settings
from top_anime_openings.cache import cache_root, prune
from top_anime_openings.errors import CancelledError, InputError, TaoError, VideoGoneError
from top_anime_openings.ffmpeg import probe
from top_anime_openings.lockfile import Lockfile
from top_anime_openings.make import Progress, make_video
from top_anime_openings.models import RankingEntry, StyleFile
from top_anime_openings.presets import PRESETS
from top_anime_openings.preview import Previewer, PreviewRequest
from top_anime_openings.resolve import Resolver
from top_anime_openings.style import Style
from top_anime_openings.text import format_validation_error, parse_ranking_text

log = logging.getLogger(__name__)

DEFAULT_PORT = 8765
STATIC = Path(str(files("top_anime_openings") / "web" / "static"))
FONTS = Path(str(files("top_anime_openings") / "assets"))
VIDEO_SUFFIXES = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}

JobState = Literal["idle", "running", "done", "failed", "cancelled"]

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' https: data:; "
        "media-src 'self' https://v.animethemes.moe; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    # Otherwise browsers keep running the old page after an update.
    "Cache-Control": "no-cache",
}


class _Guard:
    """Reject changes requested by other websites, and set headers on every answer.

    A page on another origin cannot send a custom header without a CORS
    permission, which this server never grants.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        # Lets a page left open from before an update notice that it is outdated.
        pages = b"".join(path.read_bytes() for path in sorted(STATIC.iterdir()))
        self.build = hashlib.sha256(pages).hexdigest()[:12]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            if scope["method"] not in {"GET", "HEAD"} and headers.get(b"x-tao") != b"1":
                response = JSONResponse({"error": "forbidden"}, status_code=403)
                await response(scope, receive, send)
                return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
                headers["X-Tao-Build"] = self.build
            await send(message)

        await self.app(scope, receive, send_with_headers)


class _TextBody(BaseModel):
    text: str = Field(max_length=100_000)


@dataclass
class Job:
    """The video being made. One at a time is plenty for one person."""

    state: JobState = "idle"
    progress: Progress | None = None
    output: Path | None = None
    error: str | None = None
    detail: str | None = None
    ranks: list[int] = field(default_factory=list)
    skipped: dict[int, str] = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event)

    def as_dict(self) -> dict[str, Any]:
        progress = self.progress
        return {
            "state": self.state,
            "stage": progress.stage if progress else None,
            "current": progress.current if progress else 0,
            "total": progress.total if progress else 0,
            "label": progress.label if progress else "",
            "fraction": round(progress.fraction, 4) if progress else 0,
            "file": self.output.name if self.output else None,
            "folder": str(self.output.parent) if self.output else None,
            "error": self.error,
            "detail": self.detail,
            # The entries that caused the error, when they are known.
            "ranks": self.ranks,
            "skipped": self.skipped,
        }


def free_path(directory: Path, title: str) -> Path:
    """Name the video after its title without overwriting an older one."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")[:80].strip() or "tao"
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", name):
        name = f"{name} video"
    path = directory / f"{name}.mp4"
    number = 2
    while path.exists():
        path = directory / f"{name} ({number}).mp4"
        number += 1
    return path


def open_folder(path: Path) -> None:
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{path}"')
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(
            ["xdg-open", str(path.parent)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )


async def _limited_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise InputError("This file is too large.")
    return bytes(body)


def _font(font: fonts.Font) -> dict[str, Any]:
    return {"id": font.id, "name": font.name, "bundled": font.bundled}


class TaoApp:
    def __init__(self, cache_dir: Path, output_dir: Path, resolver: Resolver | None = None) -> None:
        self.cache_dir = cache_dir
        self.output_dir = output_dir
        self.uploads = cache_dir / "uploads"
        self.previewer = Previewer(cache_dir, self.uploads)
        self.resolver = resolver or Resolver(cache_dir)
        self.job = Job()
        self._lock = threading.Lock()

    # --- pages ------------------------------------------------------------

    async def index(self, request: Request) -> Response:
        return FileResponse(STATIC / "index.html")

    async def state(self, request: Request) -> Response:
        return JSONResponse(
            {"app": "tao", "version": __version__, "terms_accepted": settings.terms_accepted()}
        )

    async def accept_terms(self, request: Request) -> Response:
        settings.accept_terms()
        return JSONResponse({"terms_accepted": True})

    # --- finding openings -------------------------------------------------

    async def parse(self, request: Request) -> Response:
        body = _TextBody.model_validate_json(await request.body())
        ranking = parse_ranking_text(body.text)
        return JSONResponse(ranking.model_dump(include={"title", "entries"}))

    async def resolve(self, request: Request) -> Response:
        self._require_terms()
        entry = RankingEntry.model_validate_json(await request.body())
        if entry.source is not None:
            raise InputError("Local files are added with the upload button.")
        result = await run_in_threadpool(self.resolver.resolve, entry)
        return JSONResponse(result.model_dump())

    async def search(self, request: Request) -> Response:
        self._require_terms()
        body = _TextBody.model_validate_json(await request.body())
        if not body.text.strip():
            return JSONResponse([])
        found = await run_in_threadpool(self.resolver.search, body.text.strip()[:200])
        return JSONResponse([opening.model_dump() for opening in found])

    async def upload(self, request: Request) -> Response:
        """Receive a video from the user's disk, for openings nobody else has."""
        suffix = Path(request.query_params.get("name", "")).suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            raise InputError("This file is not a video.")
        self.uploads.mkdir(parents=True, exist_ok=True)
        path = self.uploads / f"{uuid.uuid4().hex}{suffix}"
        try:
            with path.open("wb") as file:
                async for chunk in request.stream():
                    file.write(chunk)
            await run_in_threadpool(probe, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return JSONResponse({"source": path.name})

    # --- the look ---------------------------------------------------------

    async def style_options(self, request: Request) -> Response:
        return JSONResponse(
            {
                "default": Style().model_dump(),
                "presets": {name: preset.model_dump() for name, preset in PRESETS.items()},
                "schema": Style.model_json_schema(),
            }
        )

    async def check_style(self, request: Request) -> Response:
        """Read a style file, so that the page only ever works with valid ones."""
        look = StyleFile.model_validate_json(await _limited_body(request, 100_000))
        overlay.font_files(look.style)
        return JSONResponse(look.model_dump())

    async def list_fonts(self, request: Request) -> Response:
        found = await run_in_threadpool(fonts.available)
        return JSONResponse([_font(font) for font in found])

    async def add_font(self, request: Request) -> Response:
        if Path(request.query_params.get("name", "")).suffix.lower() not in {".ttf", ".otf"}:
            raise InputError("This file is not a TrueType or OpenType font.")
        data = await _limited_body(request, fonts.MAX_FONT_BYTES)
        return JSONResponse(_font(await run_in_threadpool(fonts.install, data)))

    async def preview(self, request: Request) -> Response:
        wanted = PreviewRequest.model_validate_json(await _limited_body(request, 1_000_000))
        cancel = self.previewer.claim(wanted.channel)
        try:
            result = await run_in_threadpool(self.previewer.render, wanted, cancel)
        except CancelledError:
            return JSONResponse({"error": "superseded"}, status_code=409)
        return JSONResponse(result)

    async def preview_file(self, request: Request) -> Response:
        path = self.previewer.file(request.path_params["name"])
        if path is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return FileResponse(path)

    # --- making the video -------------------------------------------------

    async def make(self, request: Request) -> Response:
        lockfile = Lockfile.model_validate_json(await request.body())
        # A font that is gone is better reported now than after the downloads.
        overlay.font_files(lockfile.output.style)
        for entry in lockfile.entries:
            if entry.source is None:
                self._require_terms()
            else:
                # Only names handed out by upload() are valid here.
                path = self.uploads / Path(entry.source).name
                if not path.is_file():
                    raise InputError(f"The file for #{entry.rank} is gone. Choose it again.")
                entry.source = str(path)

        with self._lock:
            if self.job.state == "running":
                return JSONResponse({"error": "busy"}, status_code=409)
            job = self.job = Job(state="running")
        threading.Thread(target=self._run, args=(job, lockfile), daemon=True).start()
        return JSONResponse(job.as_dict())

    def _run(self, job: Job, lockfile: Lockfile) -> None:
        def on_progress(progress: Progress) -> None:
            job.progress = progress

        try:
            result = make_video(
                lockfile,
                free_path(self.output_dir, lockfile.title),
                cache_dir=self.cache_dir,
                on_progress=on_progress,
                cancel=job.cancel,
            )
        except CancelledError:
            job.state = "cancelled"
        except TaoError as exc:
            log.warning("The video could not be made: %s", exc)
            job.ranks = exc.ranks if isinstance(exc, VideoGoneError) else []
            job.error, job.detail, job.state = exc.code, str(exc), "failed"
        except Exception as exc:
            # Without this the page would wait forever.
            log.exception("The video could not be made")
            job.error, job.detail, job.state = "unknown", str(exc), "failed"
        else:
            job.output, job.skipped, job.state = result.output, result.skipped, "done"

    async def job_status(self, request: Request) -> Response:
        return JSONResponse(self.job.as_dict())

    async def cancel(self, request: Request) -> Response:
        self.job.cancel.set()
        return JSONResponse(self.job.as_dict())

    async def video(self, request: Request) -> Response:
        output = self.job.output
        if output is None or not output.is_file():
            return JSONResponse({"error": "not_found"}, status_code=404)
        disposition = "attachment" if "download" in request.query_params else "inline"
        return FileResponse(
            output,
            media_type="video/mp4",
            filename=output.name,
            content_disposition_type=disposition,
        )

    async def show_folder(self, request: Request) -> Response:
        if self.job.output is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        try:
            open_folder(self.job.output)
        except OSError as exc:
            raise InputError(f"Cannot open {self.job.output.parent}") from exc
        return JSONResponse({})

    # --- wiring -----------------------------------------------------------

    def _require_terms(self) -> None:
        if not settings.terms_accepted():
            raise _TermsNotAccepted("The AnimeThemes terms have not been accepted.")

    def build(self) -> Starlette:
        @asynccontextmanager
        async def lifespan(app: Starlette) -> AsyncIterator[None]:
            await run_in_threadpool(prune, self.cache_dir)
            await run_in_threadpool(self.previewer.clear)
            yield
            await run_in_threadpool(self.previewer.clear)
            self.job.cancel.set()
            self.resolver.close()

        def post(
            path: str, endpoint: Callable[[Request], Awaitable[Response]], method: str = "POST"
        ) -> Route:
            return Route(path, endpoint, methods=[method])

        return Starlette(
            lifespan=lifespan,
            middleware=[
                # Refusing unknown host names stops DNS rebinding.
                Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"]),
                Middleware(_Guard),
            ],
            exception_handlers={TaoError: _tao_error, ValidationError: _validation_error},
            routes=[
                Route("/", self.index),
                Mount("/static", StaticFiles(directory=STATIC)),
                Mount("/fonts", StaticFiles(directory=FONTS)),
                Route("/api/state", self.state),
                post("/api/terms", self.accept_terms),
                post("/api/parse", self.parse),
                post("/api/resolve", self.resolve),
                post("/api/search", self.search),
                post("/api/upload", self.upload, "PUT"),
                Route("/api/style", self.style_options),
                post("/api/style/check", self.check_style),
                Route("/api/fonts", self.list_fonts),
                post("/api/fonts", self.add_font, "PUT"),
                post("/api/preview", self.preview),
                Route("/api/preview/{name}", self.preview_file),
                post("/api/make", self.make),
                Route("/api/job", self.job_status),
                post("/api/job/cancel", self.cancel),
                Route("/api/video", self.video),
                post("/api/folder", self.show_folder),
            ],
        )


class _TermsNotAccepted(TaoError):
    code = "terms"


async def _tao_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, TaoError)
    return JSONResponse({"error": exc.code, "detail": str(exc)}, status_code=400)


async def _validation_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, ValidationError)
    return JSONResponse({"error": "input", "detail": format_validation_error(exc)}, status_code=400)


def _already_running(port: int) -> bool:
    try:
        state = httpx.get(f"http://127.0.0.1:{port}/api/state", timeout=2.0).json()
    except (httpx.HTTPError, ValueError):
        return False
    return isinstance(state, dict) and state.get("app") == "tao"


def serve(
    *,
    port: int = DEFAULT_PORT,
    open_browser: bool = True,
    cache_dir: Path | None = None,
    output_dir: Path | None = None,
    announce: Callable[[str], None] = print,
) -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform != "win32":
        # On Windows this option would let two servers share the port.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind(("127.0.0.1", port))
    except OSError:
        if _already_running(port):
            listener.close()
            announce(f"http://127.0.0.1:{port}/")
            if open_browser:
                webbrowser.open(f"http://127.0.0.1:{port}/")
            return
        listener.bind(("127.0.0.1", 0))

    app = TaoApp(cache_root(cache_dir), output_dir or settings.default_output_dir()).build()
    listener.listen()
    url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
    announce(url)
    if open_browser:
        # The socket already listens, so the page waits instead of failing.
        webbrowser.open(url)
    config = uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=2)
    uvicorn.Server(config).run(sockets=[listener])
