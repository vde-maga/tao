# Changelog

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- A builder for the look of the video, opened with "Customise the look": what is written and how, place and background, the card between openings, the title at the start, number one and a progress line. Its tabs follow the moments of the video, and a preview shows exactly what will be rendered.
- A timeline that edits movements with keyframes: place, size, rotation, visibility and blur, for all lines together or one at a time.
- Six ready-made looks, undo and redo, looks saved by name or to a file, and fonts of your own.
- `tao make --style` uses a look exported from the app.

### Fixed

- The card shown between steps of the page was black instead of coloured.

## [1.0.0] - 2026-12-23

First complete version.

### Added

- An app in the browser, in Portuguese and English: write the list, check the matches, watch the finished video. It opens with `tao` or by double-clicking an `Iniciar` file.
- Choosing another opening by hand, using a video from the computer, and picking the moment an excerpt starts.
- Videos designed around the openings: a title over their own pictures, positions cut out of a colour taken from each one, and a countdown that rolls to number one.
- Artist, studio, season and opening number on screen.
- Complete openings, countdown order and 720p.
- English and Japanese song titles are recognised with the help of MusicBrainz.
- `Anime OP4` counts openings across seasons when needed.
- ffmpeg is included.
- Standalone programs for Windows, Mac and Linux.

### Changed

- Captions use the official names instead of what was typed.
- The video keeps the frame rate of most of its openings and is encoded once instead of twice.
- `tao make` takes over from `download`, `highlight`, `render`, `validate` and `summary`; `tao resolve` still writes a file that can be edited. Lockfiles of earlier versions have to be created again.
- The AnimeThemes terms are accepted once.
- `--include-audio` is gone: the separate audio was never used.

### Fixed

- Most openings were not found, because only the names of video files were searched.
- The title of the ranking was ignored in the video.
- Lines starting with `#1` were dropped as comments, and titles such as `86` were read as positions.
- Long videos failed after 30 minutes of rendering.
