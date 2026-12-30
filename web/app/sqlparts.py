"""Reusable SQL fragments so every endpoint describes a track the same way."""

# Four-digit year pulled from the free-form `date` tag ("2024-05-31", "2026", "").
YEAR = "NULLIF(substring(t.date from '^\\d{4}'), '')::int"

# Untagged rips name their files "[Album - ]NN - Artist - Title"; these pull the
# three parts out of the file name (without its extension). They match only that
# shape, so "01 - Title" and "Artist - Title" names are left to the plain fallbacks.
_STEM = "regexp_replace(t.filename, '\\.[^.]+$', '')"
_NAMED = "^(?:.+?\\s*-\\s*)?{nr}(?:\\s*[-.]\\s*|\\s+){artist}\\s*_?-\\s+{title}$"
_NR, _ARTIST, _TITLE = "\\d{1,3}", "\\S.*?", ".+"


def _from_name(pattern: str) -> str:
    """SQL expression for the part of the file name (extension dropped) that the
    pattern's capture group matches; NULL when the name does not match or the part is empty."""
    return "NULLIF(substring(" + _STEM + " from '" + pattern + "'), '')"


FILE_TRACKNO = _from_name(_NAMED.format(nr="(" + _NR + ")", artist=_ARTIST, title=_TITLE)) + "::int"
FILE_ARTIST = _from_name(_NAMED.format(nr=_NR, artist="(" + _ARTIST + ")", title=_TITLE))
FILE_TITLE = _from_name(_NAMED.format(nr=_NR, artist=_ARTIST, title="(" + _TITLE + ")"))

# Leading integer of "13/20" style track and disc numbers; else the number in a
# "[Album - ]NN - Artist - Title" file name.
TRACKNO = ("COALESCE(NULLIF(regexp_replace(split_part(t.tracknumber, '/', 1), '\\D', '', 'g'), '')::int, "
           + FILE_TRACKNO + ")")
# Without a disc tag, a "101-..." / "2-05 ..." file name gives the disc (multi-disc
# rips that never tagged it); plain "01. Title" names leave it empty.
DISCNO = """COALESCE(NULLIF(regexp_replace(split_part(t.discnumber, '/', 1), '\\D', '', 'g'), '')::int,
    NULLIF(substring(t.filename from '^(?:CD|Disc)?\\s*([1-9])(?:\\d\\d[-_. ]|[-_.]\\d\\d\\D)'), '')::int)"""

def by_name(expr: str, direction: str = "") -> str:
    """ORDER BY terms that sort `expr` as a name: case ignored, and names that start
    with a letter (A-Z and accented letters) before names that start with a digit
    or a sign, so "ABBA" comes before "10cc". `direction` ("DESC", "ASC NULLS
    LAST", ...) applies to both terms; DESC turns the whole order round."""
    d = f" {direction}" if direction else ""
    return f"({expr} !~ '^[[:alpha:]]'){d}, lower({expr}){d}"


# The text free-text search looks in (artist, title, album, artist folder, file
# name; lower case). Match it with `{SEARCH_TEXT} LIKE lower(pattern)`: written
# exactly like this it uses the trigram index tracks_search_trgm (db/sql/schema.sql).
SEARCH_TEXT = "md_search_text(t.artist, t.title, t.album, t.folder_artist, t.filename)"

# FLAC is lossless; m4a counts only when the bitrate says ALAC rather than AAC.
LOSSLESS = "(t.ext = 'flac' OR (t.ext = 'm4a' AND t.bitrate_kbps >= 500))"

# Hi-res: above CD sample rate or deeper than 16 bit (lossless sources only).
HIRES = f"({LOSSLESS} AND (t.sample_rate > 48000 OR t.bits_per_sample > 16))"

# Genre counts. `genres` holds the lower-cased genres of a file (multi-value tags
# such as "Rock | Pop" or "Rock; Pop" split, "Various" dropped; see db/sql/schema.sql).
# Each genre counts once per file; the label is its most common spelling.
# Callers add a WHERE on `t` (or TRUE) and a LIMIT.
GENRE_COUNTS = """
    SELECT mode() WITHIN GROUP (ORDER BY label) AS genre, count(DISTINCT t.path) AS tracks
    FROM tracks t, unnest(md_genre_labels(t.genre)) AS label
    WHERE {where}
    GROUP BY md_genre_key(label) ORDER BY 2 DESC, 1
"""

# The column list the UI expects for a track row.
TRACK_COLUMNS = f"""
    t.path, t.folder_artist, t.album_dir, t.filename, t.ext,
    COALESCE(NULLIF(t.title, ''), {FILE_TITLE}, {_STEM}) AS title,
    COALESCE(NULLIF(t.artist, ''), {FILE_ARTIST}, t.folder_artist) AS artist,
    t.album, t.genre, {YEAR} AS year, {TRACKNO} AS track, {DISCNO} AS disc,
    t.length_s, t.bitrate_kbps, t.sample_rate, t.bits_per_sample, t.channels,
    t.size_bytes, t.mtime, {LOSSLESS} AS lossless, {HIRES} AS hires
"""
