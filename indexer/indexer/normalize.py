"""Artist/title normalisation for the catalogue.

`SPLIT`, `primary` and `norm` fill the `primary_artist`, `norm_artist` and
`norm_title` columns that the duplicates view relies on. Changing a rule here
changes which songs count as the same, so re-index after a change.
"""
import re

# Separators that end the primary artist: ",", ";", fullwidth comma, feat/ft/featuring,
# " x " and vs. "&" is deliberately kept so duos such as "Above & Beyond" stay whole.
# ",(?!\d{3}\b)" keeps thousands separators ("10,000 Maniacs").
SPLIT = re.compile(r"\s*(?:,(?!\d{3}\b)|;|，|\bfeat\b\.?|\bft\b\.?|\bfeaturing\b|\s[xX]\s|\bvs\b\.?)\s*", re.I)


def norm(s: str | None) -> str:
    """Lower-case and drop everything that is not a letter or digit."""
    return re.sub(r"[\W_]", "", (s or "").lower())


def primary(artist: str | None) -> str:
    """The first credited artist: "A feat. B" -> "A", "A, B & C" -> "A"."""
    return SPLIT.split(artist or "")[0].strip() or (artist or "").strip()
