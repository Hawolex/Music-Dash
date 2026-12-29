"""How names are compared: one rule for the whole app.

Artists, albums and titles are spelled differently in tags, folder names and on
an iPod ("AC/DC", "ACDC", "Ac-Dc"). Everything that asks "is this the same
name?" goes through `norm`, and "is this the same song?" through `song_key`,
so sorting, cover lookup, iPod sync, playlists and ratings always agree. "Is
this a Various Artists credit?" goes through `is_va`.
"""
import difflib
import re

# A folder that is one disc of an album ("CD1", "Disc 2", "2 - Vinyl 1"): its
# tracks belong to the album folder above it.
# Spellings of a "Various Artists" credit, in comparison form.
VA_NAMES = {"variousartists", "various", "va", "vа", "diverse", "diverseartister", "variosartistas",
            "artistesdivers", "verschiedeneinterpreten", "разныеисполнители", "variousartist",
            "mixedartists", "assortedartists", "diverseartists", "variousartistes"}

DISC_DIR = re.compile(r"^\s*(\d+\S*\s*)?(cd|disc|disk|dvd|digital\s*media|vinyl|sacd|lp|cassette)\s*[-_.]?\s*\d+\b.*$", re.I)


def norm(s: str | None) -> str:
    """Comparison form of a name: lower-case, letters and digits only ("" for None)."""
    return re.sub(r"[\W_]", "", (s or "").lower())


def song_key(artist: str | None, title: str | None) -> str:
    """"artist|title" in comparison form: the same song has the same key in the
    library and on an iPod, whatever its file, album or spelling."""
    return f"{norm(artist)}|{norm(title)}"


def row_keys(r: dict) -> list[str]:
    """The song_keys of a library row (`path`, `artist`, `primary_artist`,
    `title`): under its artist and under its primary artist. A file without a
    title tag counts under its file name without the extension, which is the
    title its copy gets on an iPod."""
    title = r["title"] or r["path"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return list(dict.fromkeys(song_key(a, title) for a in (r["artist"], r["primary_artist"])))


def is_va(name: str | None) -> bool:
    """A "Various Artists" credit, including misspellings such as "Variuos Artists"
    and numbered ones ("01 Various Artists")."""
    n = norm(name)
    if n in VA_NAMES:
        return True
    # Typos of "Various Artists" (swapped or dropped letters); real names are not this close.
    return len(n) >= 12 and difflib.SequenceMatcher(None, n, "variousartists").ratio() >= 0.9
