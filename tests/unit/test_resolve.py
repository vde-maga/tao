from __future__ import annotations

import pytest

from conftest import Catalog, theme
from top_anime_openings import http
from top_anime_openings.models import RankingEntry
from top_anime_openings.text import parse_ranking_text


def entry(text: str) -> RankingEntry:
    return parse_ranking_text(text).entries[0]


@pytest.mark.parametrize("text", ["Gurenge - Demon Slayer", "Demon Slayer - Gurenge"])
def test_song_and_anime_in_either_order(catalog: Catalog, text: str) -> None:
    right = theme("Gurenge", "Kimetsu no Yaiba", english="Demon Slayer", artists=("LiSA",))
    wrong = theme("Zankyou Sanka", "Kimetsu no Yaiba Yuukaku-hen", english="Demon Slayer Arc")
    found = catalog(themes={"Gurenge": [wrong, right]}).resolve(entry(text))
    assert found.status == "ok"
    assert found.opening is not None
    assert (found.opening.song, found.opening.anime, found.opening.artists) == (
        "Gurenge",
        "Demon Slayer",
        ["LiSA"],
    )


def test_same_song_name_in_two_anime_asks_the_user(catalog: Catalog) -> None:
    both = [theme("Blue Bird", "Bakuman"), theme("Blue Bird", "Naruto Shippuuden")]
    found = catalog(themes={"Blue Bird": both}).resolve(entry("Blue Bird"))
    assert (found.status, found.note) == ("check", "ambiguous")
    assert {item.anime for item in found.alternatives} == {"Bakuman", "Naruto Shippuuden"}


def test_anime_name_alone_picks_its_first_opening(catalog: Catalog) -> None:
    many = [
        theme("Sayonara Song", "Sayonara", slug="OP2"),
        theme("Long Unrelated Title", "Sayonara", slug="OP1"),
    ]
    found = catalog(anime={"Sayonara": many}).resolve(entry("Sayonara"))
    assert found.opening is not None
    assert (found.opening.sequence, found.note) == (1, "first_of_many")

    only = catalog(anime={"Cowboy Bebop": [theme("Tank!", "Cowboy Bebop")]})
    assert only.resolve(entry("Cowboy Bebop")).status == "ok"


def test_unrelated_results_are_not_presented_as_a_match(catalog: Catalog) -> None:
    found = catalog(themes={"Nada Disto": [theme("Nadja!!", "Ashita no Nadja")]}).resolve(
        entry("Isto Nao Existe - Nada Disto")
    )
    assert (found.status, found.opening) == ("missing", None)


@pytest.mark.parametrize("title", ["A Cruel Angel's Thesis", "残酷な天使のテーゼ"])
def test_other_titles_of_a_song_come_from_musicbrainz(catalog: Catalog, title: str) -> None:
    romaji = "Zankoku na tenshi no these"
    resolver = catalog(
        themes={romaji: [theme("Zankoku na Tenshi no Thesis", "Neon Genesis Evangelion")]},
        aliases={title: ["残酷な天使のテーゼ", romaji, "A Cruel Angel's Thesis"]},
    )
    found = resolver.resolve(entry(title))
    assert found.status == "ok"
    assert found.opening is not None
    assert found.opening.song == "Zankoku na Tenshi no Thesis"
    assert found.title == title


def test_musicbrainz_being_down_is_not_fatal(
    catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(http, "BACKOFF_SECONDS", 0)
    anime = "Neon Genesis Evangelion"
    resolver = catalog(anime={anime: [theme("Zankoku", anime)]}, musicbrainz_status=503)
    found = resolver.resolve(entry(f"A Cruel Angel's Thesis - {anime}"))
    assert (found.status, found.note) == ("check", "uncertain")


def test_openings_are_counted_across_seasons(catalog: Catalog) -> None:
    def season(song: str, suffix: str, year: int, slug: str = "OP1", **extra: str) -> dict:
        return theme(
            song,
            f"Shingeki no Kyojin{suffix}",
            slug=slug,
            english=f"Attack on Titan{suffix}",
            year=year,
            anime_slug=extra.get("anime_slug", f"shingeki_no_kyojin{suffix.replace(' ', '_')}"),
        )

    found = catalog(
        anime={
            "Attack on Titan": [
                season("Red Swan", " Season 3", 2018),
                season("Guren", "", 2013),
                season("Jiyuu", "", 2013, slug="OP2"),
                season("Seishun", ": Junior High", 2015, anime_slug="shingeki_chuugakkou"),
                season("Sasageyo", " Season 2", 2017),
            ]
        }
    ).resolve(entry("Attack on Titan OP4"))
    assert found.opening is not None
    assert (found.opening.song, found.note) == ("Red Swan", "counted_across_seasons")


def test_number_picks_that_opening(catalog: Catalog) -> None:
    many = [theme(f"Song {n}", "One Piece", slug=f"OP{n}") for n in range(1, 6)]
    found = catalog(anime={"One Piece": many}).resolve(entry("One Piece OP3"))
    assert found.status == "ok"
    assert found.opening is not None
    assert found.opening.song == "Song 3"


@pytest.mark.parametrize(
    "text", ["Sayonara Zetsubou Sensei", "Bureteiru - Sayonara Zetsubou Sensei"]
)
def test_ending_named_after_its_anime_does_not_win(catalog: Catalog, text: str) -> None:
    name = "Sayonara Zetsubou Sensei"
    themes = [
        theme("Sayonara! Zetsubou Sensei", f"Zan {name}", slug="ED4", year=2009),
        theme("Hito toshite Jiku ga Bureteiru", name, year=2007),
    ]
    found = catalog(themes={name: themes}, anime={name: themes}).resolve(entry(text))
    assert found.opening is not None
    assert found.opening.song == "Hito toshite Jiku ga Bureteiru"


def test_cleanest_video_is_chosen(catalog: Catalog) -> None:
    videos = [
        {"id": 1, "nc": False},
        {"id": 2, "resolution": 720},
        {"id": 3, "overlap": "OVER"},
        {"id": 4, "source": "DVD"},
        {"id": 5},
    ]
    found = catalog(themes={"X": [theme("X", "Y", videos=videos)]}).resolve(entry("X - Y"))
    assert found.opening is not None
    assert found.opening.video_id == 5


def test_missing_video_is_noticed_while_searching(catalog: Catalog) -> None:
    link = "https://v.animethemes.moe/{}.webm"
    videos = [{"id": n, "link": link.format(n)} for n in (901, 902)]
    themes = {"X": [theme("X", "Y", videos=videos), theme("Z", "Y", slug="OP2")]}
    found = catalog(themes=themes, gone=(901,)).resolve(entry("X - Y"))
    assert found.opening is not None
    assert (found.status, found.opening.video_id) == ("ok", 902)

    found = catalog(themes=themes, gone=(901, 902)).resolve(entry("X - Y"))
    assert found.opening is not None
    assert (found.status, found.note, found.opening.song) == ("check", "video_replaced", "Z")

    alone = {"W": [theme("W", "V", videos=videos)]}
    found = catalog(themes=alone, gone=(901, 902)).resolve(entry("W - V"))
    assert (found.status, found.note, found.opening) == ("missing", "video_gone", None)


def test_missing_video_is_replaced_by_the_same_song_elsewhere(catalog: Catalog) -> None:
    link = "https://v.animethemes.moe/911.webm"
    themes = [
        theme("Blue Bird", "Naruto", artists=("Ikimono",), videos=[{"id": 911, "link": link}]),
        theme("Blue Bird", "Bakuman", artists=("Kobukuro",)),
        theme("Blue Bird", "Naruto Special", artists=("Ikimono",), fmt="SPECIAL"),
    ]
    found = catalog(themes={"Blue Bird": themes}, gone=(911,)).resolve(entry("Blue Bird - Naruto"))
    assert found.opening is not None
    assert found.opening.anime == "Naruto Special"
