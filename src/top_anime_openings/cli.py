from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, TaskProgressColumn, TextColumn, TimeElapsedColumn
from rich.progress import Progress as ProgressBar

from top_anime_openings import __version__, settings
from top_anime_openings.cache import cache_root
from top_anime_openings.errors import InputError, TaoError
from top_anime_openings.ffmpeg import ffmpeg_exe, run_ffmpeg
from top_anime_openings.lockfile import (
    Lockfile,
    MatchNote,
    ResolvedEntry,
    is_lockfile,
    read_lockfile,
    write_lockfile,
)
from top_anime_openings.make import Progress, make_video
from top_anime_openings.models import OutputConfig, StyleFile, TransitionMode
from top_anime_openings.overlay import font_files
from top_anime_openings.resolve import Resolver
from top_anime_openings.text import format_validation_error, load_ranking
from top_anime_openings.web.server import DEFAULT_PORT, serve

TERMS_URL = "https://animethemes.moe/about/terms-of-service"
EXIT_INPUT, EXIT_TERMS, EXIT_UNSURE = 2, 3, 4

NOTES: dict[MatchNote, str] = {
    "ambiguous": "several openings match equally well",
    "first_of_many": "the first of several openings of this anime",
    "uncertain": "the names are only similar",
    "counted_across_seasons": "counted across all seasons",
    "not_an_opening": "this is not an opening theme",
    "not_found": "not found on AnimeThemes",
    "video_gone": "AnimeThemes no longer has the video",
    "video_replaced": "the video asked for is gone; this is from the same anime",
}

SKIPPED = {
    "video_gone": NOTES["video_gone"],
    "download": "the download failed",
    "media": "the video is damaged",
}

app = typer.Typer(
    help="Make a video from a list of anime openings. Run without a command to open the app.",
    pretty_exceptions_show_locals=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
console = Console()

AcceptTerms = Annotated[
    bool,
    typer.Option(
        "--accept-animethemes-terms",
        help=f"Accept the AnimeThemes terms ({TERMS_URL}). Remembered afterwards.",
    ),
]
CacheDir = Annotated[
    Path | None, typer.Option("--cache-dir", help="Where downloaded videos are kept.")
]


def _fail(message: str, code: int = 1) -> typer.Exit:
    console.print(f"[red]Error:[/] {escape(message)}")
    return typer.Exit(code)


def _require_terms(accepted: bool) -> None:
    if accepted:
        settings.accept_terms()
    elif not settings.terms_accepted():
        raise _fail(
            f"Openings come from AnimeThemes. Read {TERMS_URL} and add "
            "--accept-animethemes-terms once.",
            EXIT_TERMS,
        )


def _resolve(path: Path, cache_dir: Path) -> Lockfile:
    ranking = load_ranking(path)
    resolver = Resolver(cache_dir)
    entries: list[ResolvedEntry] = []
    try:
        for entry in ranking.entries:
            with console.status(f"Searching: {escape(entry.title)}"):
                result = resolver.resolve(entry)
            entries.append(result)
            _print_match(result)
    finally:
        resolver.close()
    return Lockfile(title=ranking.title, output=ranking.output, entries=entries)


def _print_match(entry: ResolvedEntry) -> None:
    color = {"ok": "green", "check": "yellow", "missing": "red"}[entry.status]
    if entry.source:
        found = entry.source
    elif entry.opening:
        found = f"{entry.opening.song} — {entry.opening.anime}"
    else:
        found = "nothing"
    note = f" ({NOTES[entry.note]})" if entry.note else ""
    console.print(
        f"[{color}]{entry.status:>7}[/] #{entry.rank} {escape(entry.title)} → "
        f"{escape(found + note)}",
        highlight=False,
    )


@app.callback(invoke_without_command=True)
def main(
    context: typer.Context,
    version: Annotated[bool, typer.Option("--version", "-V", help="Show the version.")] = False,
) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if version:
        console.print(__version__, highlight=False)
        raise typer.Exit
    if context.invoked_subcommand is None:
        context.invoke(open_app)


@app.command("app")
def open_app(
    port: Annotated[int, typer.Option(help="Port of the local page.")] = DEFAULT_PORT,
    browser: Annotated[bool, typer.Option(help="Open the browser.")] = True,
    output_dir: Annotated[
        Path | None, typer.Option("--output-dir", help="Where finished videos are saved.")
    ] = None,
    cache_dir: CacheDir = None,
) -> None:
    """Open the app in the browser (the default)."""

    def announce(url: str) -> None:
        console.print(f"\n  tao: [bold]{url}[/]\n", highlight=False)
        console.print("  PT  Deixe esta janela aberta. Para sair, feche-a.")
        console.print("  EN  Keep this window open. Close it to quit.\n")

    serve(
        port=port,
        open_browser=browser,
        output_dir=output_dir,
        cache_dir=cache_dir,
        announce=announce,
    )


@app.command()
def resolve(
    path: Annotated[Path, typer.Argument(help="List of openings (.txt or .json).")],
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Default: <list>.lock.json")
    ] = None,
    accept_animethemes_terms: AcceptTerms = False,
    cache_dir: CacheDir = None,
) -> None:
    """Find the openings and save the matches to a file you can edit."""
    _require_terms(accept_animethemes_terms)
    target = output or path.with_suffix(".lock.json")
    try:
        lockfile = _resolve(path, cache_root(cache_dir))
    except TaoError as exc:
        raise _fail(str(exc), EXIT_INPUT) from exc
    write_lockfile(lockfile, target)
    console.print(f"Saved to {escape(str(target))}")
    if any(entry.status != "ok" for entry in lockfile.entries):
        raise typer.Exit(EXIT_UNSURE)


@app.command()
def make(
    path: Annotated[Path, typer.Argument(help="List (.txt, .json) or edited .lock.json.")],
    output: Annotated[Path, typer.Option("--output", "-o", help="The video to create.")] = Path(
        "tao.mp4"
    ),
    accept_animethemes_terms: AcceptTerms = False,
    best_guess: Annotated[
        bool, typer.Option("--best-guess", help="Accept matches that are not certain.")
    ] = False,
    skip_missing: Annotated[
        bool, typer.Option("--skip-missing", help="Leave out openings that were not found.")
    ] = False,
    seconds: Annotated[
        float | None, typer.Option(min=1, max=600, help="Length of each excerpt.")
    ] = None,
    full: Annotated[bool, typer.Option("--full", help="Use complete openings.")] = False,
    countdown: Annotated[
        bool | None,
        typer.Option("--countdown/--no-countdown", help="Leave number one for the end."),
    ] = None,
    height: Annotated[
        int | None, typer.Option(min=144, max=2160, help="Picture height, e.g. 720.")
    ] = None,
    transition: Annotated[
        TransitionMode | None, typer.Option(help="How openings follow each other.")
    ] = None,
    style: Annotated[
        Path | None, typer.Option("--style", help="A look exported from the app.")
    ] = None,
    cache_dir: CacheDir = None,
) -> None:
    """Make the video in one go."""
    cache = cache_root(cache_dir)
    try:
        # Read first, so that a mistake in it shows before anything is downloaded.
        look = _read_style(style) if style else None
        if is_lockfile(path):
            lockfile = read_lockfile(path)
            if any(entry.source is None for entry in lockfile.entries):
                _require_terms(accept_animethemes_terms)
        else:
            _require_terms(accept_animethemes_terms)
            lockfile = _resolve(path, cache)
            unsure = [entry for entry in lockfile.entries if entry.status == "check"]
            if unsure and not best_guess:
                raise _fail(
                    "Some matches are not certain. Use --best-guess to accept them, or "
                    "'tao resolve' to choose by hand.",
                    EXIT_UNSURE,
                )
        if skip_missing:
            lockfile.entries = [entry for entry in lockfile.entries if entry.usable]
            if not lockfile.entries:
                raise _fail("None of the openings was found.", EXIT_UNSURE)
        if look:
            lockfile.output = look.apply(lockfile.output)
        lockfile.output = _override(lockfile.output, seconds, full, countdown, height, transition)

        columns = (
            TextColumn("{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TimeElapsedColumn(),
        )
        with ProgressBar(*columns, console=console) as bar:
            task = bar.add_task("Starting", total=1.0)

            def on_progress(progress: Progress) -> None:
                stage = {"download": "Downloading", "render": "Rendering", "join": "Joining"}
                bar.update(
                    task,
                    completed=progress.fraction,
                    description=f"{stage[progress.stage]} {progress.current}/{progress.total}",
                )

            result = make_video(lockfile, output, cache_dir=cache, on_progress=on_progress)
    except TaoError as exc:
        raise _fail(str(exc), EXIT_INPUT if exc.code == "input" else 1) from exc
    for rank, reason in result.skipped.items():
        console.print(f"[yellow]Left out:[/] #{rank} ({SKIPPED[reason]})")
    minutes, rest = divmod(round(result.duration), 60)
    console.print(f"[green]Done:[/] {escape(str(result.output))} ({minutes}:{rest:02d})")


def _read_style(path: Path) -> StyleFile:
    try:
        look = StyleFile.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise InputError(f"Cannot read {path}: {exc.strerror or exc}") from exc
    except (ValidationError, UnicodeDecodeError) as exc:
        detail = format_validation_error(exc) if isinstance(exc, ValidationError) else str(exc)
        raise InputError(f"{path.name}: {detail}") from exc
    font_files(look.style)
    return look


def _override(
    output: OutputConfig,
    seconds: float | None,
    full: bool,
    countdown: bool | None,
    height: int | None,
    transition: TransitionMode | None,
) -> OutputConfig:
    changes: dict[str, object] = {}
    if full:
        changes["excerpt_seconds"] = None
    elif seconds is not None:
        changes["excerpt_seconds"] = seconds
    if countdown is not None:
        changes["countdown"] = countdown
    if height is not None:
        changes["height"] = height - height % 2
        changes["width"] = round(height * output.width / output.height / 2) * 2
    if transition is not None:
        changes["transition_mode"] = transition
    return output.model_copy(update=changes)


@app.command()
def doctor(cache_dir: CacheDir = None) -> None:
    """Check that this computer can make videos."""
    cache = cache_root(cache_dir)
    try:
        run_ffmpeg(
            ["-f", "lavfi", "-i", "color=s=64x64:d=0.1", "-c:v", "libx264", "-f", "null", "-"]
        )
        cache.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(cache).free
    except (TaoError, OSError) as exc:
        raise _fail(str(exc)) from exc
    console.print(f"[green]OK[/] ffmpeg: {escape(ffmpeg_exe())}")
    console.print(f"[green]OK[/] cache: {escape(str(cache))} ({free / 1e9:.0f} GB free)")
