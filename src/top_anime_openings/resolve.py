"""Match a line of the user's list to an opening."""

from __future__ import annotations

import difflib
import logging
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx

from top_anime_openings import download
from top_anime_openings.animethemes import AnimeThemesClient, Candidate
from top_anime_openings.errors import ProviderError
from top_anime_openings.lockfile import MatchNote, MatchStatus, Opening, ResolvedEntry
from top_anime_openings.models import RankingEntry
from top_anime_openings.musicbrainz import MusicBrainzClient

log = logging.getLogger(__name__)

CONFIDENT = 0.80
# At least one name has to match this well for a line to count as found.
PLAUSIBLE = 0.70
AMBIGUITY_DELTA = 0.04
MAX_ALTERNATIVES = 12


@dataclass(frozen=True)
class Match:
    candidate: Candidate
    score: float
    song_score: float
    # The best similarity to any single name.
    evidence: float
    # The line is the name of the anime and says nothing about the song.
    anime_only: bool = False


@lru_cache(maxsize=4096)
def _normalize(value: str) -> str:
    # NFKD splits accents off, so "Tēze" and "Teze" compare equal.
    text = unicodedata.normalize("NFKD", value).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub("['\u2019`]", "", text)
    return re.sub(r"[\W_]+", " ", text).strip()


@lru_cache(maxsize=16384)
def similarity(left: str, right: str) -> float:
    a, b = _normalize(left), _normalize(right)
    if not a or not b:
        # Titles made only of symbols.
        return float(left.strip() == right.strip() and bool(left.strip()))
    if a == b:
        return 1.0

    ratio = max(
        difflib.SequenceMatcher(None, a, b).ratio(),
        difflib.SequenceMatcher(None, a.replace(" ", ""), b.replace(" ", "")).ratio(),
    )
    a_words, b_words = set(a.split()), set(b.split())
    overlap = len(a_words & b_words) / min(len(a_words), len(b_words))
    score = max(ratio, 0.65 * ratio + 0.35 * overlap)

    # "Season 2" and "Season 3" look almost identical but are different anime.
    a_numbers = {word for word in a_words if word.isdigit()}
    b_numbers = {word for word in b_words if word.isdigit()}
    return min(0.99, score) * (0.85 if a_numbers != b_numbers else 1.0)


def _best(text: str, names: Iterable[str]) -> float:
    return max((similarity(text, name) for name in names), default=0.0)


def _score(entry: RankingEntry, titles: Sequence[str], candidate: Candidate) -> Match:
    opening = candidate.opening
    context = (*candidate.anime_names, *opening.artists)

    if entry.anime is None:
        song = max(_best(title, candidate.song_names) for title in titles)
        both = [f"{name} {other}" for name in candidate.song_names for other in context]
        both += [f"{other} {name}" for name in candidate.song_names for other in context]
        combined = 0.95 * _best(entry.title, both)
        named = _best(entry.title, context)
        anime_only = named >= 0.95 > song
        # An anime name on its own points at its openings, but not at which one.
        score = 0.75 * named if anime_only else max(song, combined, 0.75 * named)
        evidence = max(song, combined, named)
    else:
        song = max(_best(title, candidate.song_names) for title in titles)
        swapped = _best(entry.anime, candidate.song_names)
        named = _best(entry.anime, context)
        swapped_named = _best(entry.title, context)
        score = max(0.6 * song + 0.4 * named, 0.6 * swapped + 0.4 * swapped_named)
        song = max(song, swapped)
        evidence = max(song, named, swapped_named)
        anime_only = False

    if opening.theme_type != "OP":
        # Some endings are named after their anime. Whoever writes that name
        # wants the opening.
        named_after_anime = _best(opening.song, candidate.anime_names) >= 0.9
        score -= 0.4 if named_after_anime else 0.15
    return Match(candidate, max(0.0, score), song, evidence, anime_only)


def _order(match: Match) -> tuple[object, ...]:
    candidate = match.candidate
    return (
        -round(match.score, 3),
        candidate.opening.theme_type != "OP",
        candidate.is_variant,
        not candidate.is_series,
        candidate.released,
        candidate.opening.sequence,
    )


def _result(
    entry: RankingEntry,
    status: MatchStatus,
    note: MatchNote | None,
    chosen: Candidate | None,
    ranked: Iterable[Candidate],
) -> ResolvedEntry:
    alternatives: dict[int, Opening] = {}
    for candidate in ranked:
        alternatives.setdefault(candidate.opening.theme_id, candidate.opening)
    return ResolvedEntry(
        rank=entry.rank,
        title=entry.title,
        anime=entry.anime,
        status=status,
        note=note,
        opening=chosen.opening if chosen else None,
        alternatives=list(alternatives.values())[:MAX_ALTERNATIVES],
    )


def _pick(entry: RankingEntry, matches: list[Match]) -> ResolvedEntry:
    matches.sort(key=_order)
    ranked = [match.candidate for match in matches]
    if not matches or matches[0].evidence < PLAUSIBLE:
        return _result(entry, "missing", "not_found", None, ranked)

    best = matches[0]
    note: MatchNote | None = None
    if best.candidate.opening.theme_type != "OP":
        note = "not_an_opening"
    elif best.anime_only:
        openings = {
            match.candidate.opening.sequence
            for match in matches
            if match.candidate.anime_slug == best.candidate.anime_slug
            and match.candidate.opening.theme_type == "OP"
        }
        note = "first_of_many" if len(openings) > 1 else None
    elif best.score < CONFIDENT:
        note = "uncertain"
    elif any(
        match.score >= best.score - AMBIGUITY_DELTA
        and match.candidate.opening.theme_type == "OP"
        and match.candidate.is_series
        and not match.candidate.is_variant
        for match in matches[1:]
    ):
        note = "ambiguous"
    return _result(entry, "check" if note else "ok", note, best.candidate, ranked)


def _resolve_by_number(entry: RankingEntry, client: AnimeThemesClient) -> ResolvedEntry:
    """Match "<anime> OP<n>"."""
    assert entry.anime is not None
    sequence = entry.sequence or 1
    found = [
        candidate
        for candidate in client.find(anime=[entry.anime])
        if candidate.opening.theme_type == (entry.theme_type or "OP")
    ]
    name = entry.anime
    found.sort(
        key=lambda item: (
            -round(_best(name, item.anime_names), 3),
            item.is_variant,
            item.released,
            item.opening.sequence,
        )
    )
    if not found:
        return _result(entry, "missing", "not_found", None, [])

    similar = _best(name, found[0].anime_names)
    exact = next(
        (
            item
            for item in found
            if item.anime_slug == found[0].anime_slug and item.opening.sequence == sequence
        ),
        None,
    )
    if exact is not None and similar >= PLAUSIBLE:
        return _result(entry, "ok", None, exact, [exact, *found])

    # Fans number openings across seasons: "Attack on Titan OP4" is season 3's first.
    # Seasons share the slug of the first one; spin-offs do not.
    franchise = sorted(
        (
            item
            for item in found
            if item.is_series
            and not item.is_variant
            and item.anime_slug.startswith(found[0].anime_slug)
        ),
        key=lambda item: (item.released, item.anime_slug, item.opening.sequence),
    )
    if similar >= PLAUSIBLE and len(franchise) >= sequence:
        chosen = franchise[sequence - 1]
        return _result(entry, "check", "counted_across_seasons", chosen, [chosen, *franchise])
    return _result(entry, "missing", "not_found", None, found)


class Resolver:
    """Finds openings on AnimeThemes, asking MusicBrainz for other titles when needed."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        animethemes: AnimeThemesClient | None = None,
        musicbrainz: MusicBrainzClient | None = None,
        videos: httpx.Client | None = None,
    ) -> None:
        self.animethemes = animethemes or AnimeThemesClient(cache_dir)
        self.musicbrainz = musicbrainz or MusicBrainzClient(cache_dir)
        self._videos = videos or download.new_client()

    def close(self) -> None:
        self.animethemes.close()
        self.musicbrainz.close()
        self._videos.close()

    def search(self, text: str) -> list[Opening]:
        """Free-text search for choosing an opening by hand."""
        entry = RankingEntry(rank=1, title=text)
        matches = [
            _score(entry, [text], item)
            for item in self.animethemes.find(themes=[text], anime=[text])
        ]
        matches.sort(key=_order)
        return [match.candidate.opening for match in matches[:30]]

    def resolve(self, entry: RankingEntry) -> ResolvedEntry:
        """Find the opening, and make sure that its video really exists."""
        result = self._match(entry)
        while result.opening and download.is_gone(self._videos, result.opening.video_link):
            anime = result.opening.anime_romaji
            if result.use_another_video():
                continue
            nearby = next(
                (
                    item
                    for item in result.alternatives
                    if item.anime_romaji == anime and item.theme_type == "OP"
                ),
                None,
            )
            result.opening = nearby
            result.status = "check" if nearby else "missing"
            result.note = "video_replaced" if nearby else "video_gone"
        return result

    def _match(self, entry: RankingEntry) -> ResolvedEntry:
        if entry.source is not None:
            return ResolvedEntry(
                rank=entry.rank,
                title=entry.title,
                anime=entry.anime,
                source=entry.source,
                status="ok",
            )
        if entry.theme_type is not None:
            return _resolve_by_number(entry, self.animethemes)

        if entry.anime is None:
            candidates = self.animethemes.find(themes=[entry.title], anime=[entry.title])
        else:
            candidates = self.animethemes.find(
                themes=[f"{entry.title} {entry.anime}", entry.title, entry.anime],
                anime=[entry.anime, entry.title],
            )
        matches = [_score(entry, [entry.title], item) for item in candidates]
        result = _pick(entry, matches)
        if result.status == "ok" or max((m.song_score for m in matches), default=0.0) >= 0.85:
            return result
        return self._resolve_by_alias(entry, candidates) or result

    def _resolve_by_alias(
        self, entry: RankingEntry, candidates: list[Candidate]
    ) -> ResolvedEntry | None:
        """Retry with the other titles of the song. Only a clear improvement is used."""
        texts = [entry.title] if entry.anime is None else [entry.title, entry.anime]
        for text in texts:
            try:
                aliases = self.musicbrainz.aliases(text)
            except ProviderError as exc:
                # Optional help: AnimeThemes alone still gives the user something to pick.
                log.warning("Could not look up other titles: %s", exc)
                return None
            if not aliases:
                continue
            known = {item.opening.theme_id: item for item in candidates}
            for item in self.animethemes.find(themes=aliases):
                known.setdefault(item.opening.theme_id, item)
            other = entry.anime if text == entry.title else entry.title
            renamed = RankingEntry(rank=entry.rank, title=text, anime=other)
            result = _pick(renamed, [_score(renamed, aliases, item) for item in known.values()])
            if result.status == "ok":
                return result.model_copy(update={"title": entry.title, "anime": entry.anime})
        return None
