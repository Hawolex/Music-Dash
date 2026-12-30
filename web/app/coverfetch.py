"""Find covers online: for an album folder, for loose singles and for artists.

Album page "Find cover" (POST /api/cover/fetch) writes cover.jpg into the
album folder, so it needs the music folder mounted read-write. Tried in order:
1. the folder's own sleeve scan (localcover.py), no network needed;
2. for compilations, the MusicBrainz release with the same title whose
   tracklist matches ours (numbered series differ per country);
3. Deezer (album search), the iTunes catalogue and MusicBrainz + Cover Art
   Archive, accepting a hit only when the artist matches and the album title
   matches loosely (a folder with three or more artists needs the very same
   title).
The album page can also upload a picture as cover.jpg (POST /api/cover/upload).

Loose singles ("Find covers", and in the background after the Sort page splits
an album) and artist pictures (artist page "Find cover") do not touch the
music folder: what is found is stored in the cache by albumart.py.
"""
import io
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from PIL import Image
from pydantic import BaseModel, Field

from . import albumart, localcover, settings
from .auth import require_admin
from .db import fetch_all, fetch_one
from .names import is_va, norm
from .paths import safe_path

router = APIRouter()
log = logging.getLogger("musicweb.coverfetch")
UA = "MusicDash/1.0 (self-hosted library tool)"


def clean_title(s: str) -> str:
    """Drop "(2020)", "[Deluxe]" and " - Remastered" noise that hurts catalogue search."""
    s = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", s or "")
    return re.sub(r"\s+-\s+.*$", "", s).strip() or (s or "").strip()


_mb_lock = threading.Lock()
_mb_last = [0.0]


def _mb_wait() -> None:
    """MusicBrainz allows about one request per second per client: space them out."""
    with _mb_lock:
        gap = time.monotonic() - _mb_last[0]
        if gap < 1.5:
            time.sleep(1.5 - gap)
        _mb_last[0] = time.monotonic()


COVERS_OFF = "Fetching covers from the internet is switched off. An admin can switch it on in Server settings."


def require_online() -> None:
    """409 with COVERS_OFF unless an admin has switched on cover lookups (settings online.covers)."""
    if not settings.online("covers"):
        raise HTTPException(409, COVERS_OFF)


def _get(url: str, as_json: bool = True, tries: int = 5):
    """GET with a retry on 503/429 (MusicBrainz answers 503 when asked too often).
    Refuses (RuntimeError) while cover lookups are switched off: every lookup goes through here."""
    import urllib.error
    if not settings.online("covers"):
        raise RuntimeError(COVERS_OFF)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json" if as_json else "*/*"})
    for attempt in range(tries):
        if "musicbrainz.org" in url:
            _mb_wait()
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            return json.loads(data) if as_json else data
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or attempt == tries - 1:
                raise
            time.sleep(3 * (attempt + 1))


def _artist_ok(want: str, got: str | None) -> bool:
    """A hit's artist matches ours: one normalised name contains the other."""
    w, g = norm(want), norm(got)
    return bool(w and g) and (w in g or g in w)


def _title_ok(want: str, got: str | None) -> bool:
    """A hit's title matches ours loosely: the first 12 normalised characters of one
    occur in the other (our title with its "(2020)"/" - Remastered" noise dropped)."""
    w, g = norm(clean_title(want)), norm(got)
    return bool(w and g) and (w[:12] in g or g[:12] in w)


def deezer(artist: str, album: str) -> tuple[bytes, str] | None:
    """Album cover from Deezer's album search (a fielded query, then a plain one):
    (picture bytes, "Deezer: <title>") of the first hit whose artist and title match, or None."""
    for q in (f'artist:"{artist}" album:"{clean_title(album)}"', f"{artist} {clean_title(album)}"):
        res = _get("https://api.deezer.com/search/album?" + urllib.parse.urlencode({"q": q, "limit": 10}))
        for hit in res.get("data", []):
            if _artist_ok(artist, (hit.get("artist") or {}).get("name")) and _title_ok(album, hit.get("title")):
                url = hit.get("cover_xl") or hit.get("cover_big")
                if url:
                    return _get(url, as_json=False), f"Deezer: {hit.get('title')}"
    return None


def itunes(artist: str, album: str) -> tuple[bytes, str] | None:
    """Album cover from the iTunes catalogue, asked for at 1000 px:
    (picture bytes, "iTunes: <title>") of the first hit whose artist and title match, or None."""
    res = _get("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": f"{artist} {clean_title(album)}", "entity": "album", "limit": 15}))
    for hit in res.get("results", []):
        if _artist_ok(artist, hit.get("artistName")) and _title_ok(album, hit.get("collectionName")):
            url = (hit.get("artworkUrl100") or "").replace("100x100bb", "1000x1000bb")
            if url:
                return _get(url, as_json=False), f"iTunes: {hit.get('collectionName')}"
    return None


def musicbrainz(artist: str, album: str) -> tuple[bytes, str] | None:
    """Album cover via MusicBrainz: the front picture the Cover Art Archive has for the
    first release group that scores 85+ and has a matching artist credit. A group without
    a picture is skipped; (picture bytes, "MusicBrainz: <title>") or None."""
    q =f'releasegroup:"{clean_title(album)}" AND artist:"{artist}"'
    res = _get("https://musicbrainz.org/ws/2/release-group/?fmt=json&limit=5&query=" + urllib.parse.quote(q))
    for rg in res.get("release-groups", []):
        credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in rg.get("artist-credit", []))
        if rg.get("score", 0) >= 85 and _artist_ok(artist, credit):
            try:
                return _get(f"https://coverartarchive.org/release-group/{rg['id']}/front-1200", as_json=False), \
                    f"MusicBrainz: {rg.get('title')}"
            except Exception:
                continue
    return None


class FetchRequest(BaseModel):
    """Body of POST /api/cover/fetch: the album folder, relative to the library root."""
    dir: str = Field(min_length=1, max_length=4096)


@router.post("/api/cover/fetch", dependencies=[Depends(require_admin)])
def fetch_cover(req: FetchRequest, request: Request):
    """Find a cover for the album and write cover.jpg into its folder.

    The folder's own sleeve scan wins; else the album is looked up online (see the
    module docstring for the order). A compilation is not guessed: when MusicBrainz
    does not answer, or only has other editions of the title, nothing is saved and
    the answer carries an `error`.
    """
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")
    folder = safe_path(req.dir, want_dir=True)
    if not os.access(folder, os.W_OK):
        raise HTTPException(403, "The music folder is read-only on this server (WEB_MUSIC_MODE=rw).")
    artist_dir, _, album_dir = req.dir.partition("/")
    tags = fetch_one(
        """SELECT mode() WITHIN GROUP (ORDER BY NULLIF(albumartist, '')) AS albumartist,
                  mode() WITHIN GROUP (ORDER BY NULLIF(primary_artist, '')) AS artist,
                  mode() WITHIN GROUP (ORDER BY NULLIF(album, '')) AS album
           FROM tracks WHERE folder_artist = %(a)s AND album_dir = %(d)s""",
        {"a": artist_dir, "d": album_dir}) or {}
    artists = [a for a in (tags.get("albumartist"), tags.get("artist"), artist_dir) if a]
    albums = [a for a in (tags.get("album"), album_dir) if a]

    # The folder's own sleeve scan is the right edition by definition.
    scan = localcover.use_front_scan(folder)
    if scan:
        log.info("cover for %s from its own scan %s", req.dir, scan)
        return {"found": True, "source": f"the folder's own scan ({scan})"}
    require_online()

    def save(data: bytes, found: str) -> dict:
        """Write the downloaded picture as the folder's cover.jpg (atomically) and
        build the endpoint's answer naming the source. A JPEG is kept as received;
        anything else (Cover Art Archive also has PNGs) is converted first."""
        if not data.startswith(b"\xff\xd8"):
            try:
                data = localcover.to_jpeg(data)
            except ValueError:
                return {"found": False, "source": None, "error": f"{found} did not send a picture."}
        tmp = folder / ".cover.jpg.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, folder / "cover.jpg")
        log.info("cover for %s from %s", req.dir, found)
        return {"found": True, "source": found}

    # Compilations ("Absolute Music 29" exists in SE, NO and DK editions with
    # other songs and sleeves): pick the edition whose tracklist matches ours.
    n_artists = fetch_one("""SELECT count(DISTINCT norm_artist) AS n FROM tracks
                             WHERE folder_artist = %(a)s AND album_dir = %(d)s""",
                          {"a": artist_dir, "d": album_dir})["n"]
    if n_artists >= 3 or any(is_va(a) for a in artists):
        titles = [r["title"] for r in fetch_all(
            "SELECT title FROM tracks WHERE folder_artist = %(a)s AND album_dir = %(d)s",
            {"a": artist_dir, "d": album_dir})]
        for album in dict.fromkeys(albums):
            try:
                hit = musicbrainz_by_tracks(album, titles)
            except Exception as exc:
                # Do not guess an edition when MusicBrainz is unreachable: keep the current cover.
                log.info("tracklist lookup failed: %s", exc)
                return {"found": False, "source": None, "error": "MusicBrainz did not answer; try again later."}
            if hit == AMBIGUOUS:
                return {"found": False, "source": None,
                        "error": "Other editions with this title exist, but none has these songs."}
            if hit:
                return save(*hit)

    for source in (deezer, itunes, musicbrainz):
        for artist in dict.fromkeys(artists):
            for album in dict.fromkeys(albums):
                try:
                    hit = source(artist, album)
                except Exception as exc:  # network trouble with one source: try the next
                    log.info("cover lookup via %s failed: %s", source.__name__, exc)
                    hit = None
                # A compilation hit must carry the very same title ("Boombox" is not "Boombox 90s").
                if hit and (n_artists < 3 or _same_title(hit[1].split(": ", 1)[-1], album)):
                    return save(*hit)
    return {"found": False, "source": None}


# --------------------------------------------------------------------------- loose singles

def comp_title(s: str | None) -> str:
    """Compilation title without "(2004)"/"[CD]" noise. Unlike clean_title the
    " - subtitle" stays: "Topp Allstars - Norsk Hiphop 2004" is the whole name."""
    return re.sub(r"\s+", " ", re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", s or "")).strip() or (s or "").strip()


def _same_title(a: str | None, b: str | None) -> bool:
    """Two compilation titles are the same once bracketed noise, case and punctuation are ignored."""
    return bool(norm(comp_title(a))) and norm(comp_title(a)) == norm(comp_title(b))


AMBIGUOUS = "ambiguous"  # musicbrainz_by_tracks: same-title editions exist, none matches


def musicbrainz_by_tracks(album: str, titles: list[str], max_releases: int = 8) -> tuple[bytes, str] | str | None:
    """The MusicBrainz release with this exact title whose tracklist best matches ours.

    Numbered compilation series share titles across countries; the tracklist
    tells the editions apart. Needs at least half of our songs on the release.
    Returns (picture bytes, label); AMBIGUOUS when releases with this title exist
    but none has our songs; None when there is no such release or it has no picture.
    """
    want = {norm(clean_title(t)) for t in titles if norm(t)}
    if not want:
        return None
    res = _get("https://musicbrainz.org/ws/2/release/?fmt=json&limit=40&query="
               + urllib.parse.quote(f'release:"{comp_title(album)}"'))
    best, best_score = None, 0.0
    for rel in [r for r in res.get("releases", []) if _same_title(r.get("title"), album)][:max_releases]:
        detail = _get(f"https://musicbrainz.org/ws/2/release/{rel['id']}?fmt=json&inc=recordings")
        theirs = {norm(clean_title(t.get("title"))) for m in detail.get("media", []) for t in m.get("tracks", [])}
        score = len(want & theirs) / len(want)
        if score > best_score:
            best, best_score = rel, score
    if not best or best_score < 0.5:
        # Editions exist but none has our songs: another country's sleeve would be wrong.
        return AMBIGUOUS if best_score or res.get("releases") and any(
            _same_title(r.get("title"), album) for r in res.get("releases", [])) else None
    label = f"MusicBrainz: {best.get('title')} ({best.get('country') or '?'}, {round(best_score * 100)}% of the songs)"
    for url in (f"https://coverartarchive.org/release/{best['id']}/front-1200",
                f"https://coverartarchive.org/release-group/{(best.get('release-group') or {}).get('id')}/front-1200"):
        try:
            return _get(url, as_json=False), label
        except Exception:
            continue
    return None


def deezer_title(album: str) -> tuple[bytes, str] | None:
    """Compilations: search by title alone and accept only an exact title match."""
    if len(norm(comp_title(album))) < 6:
        return None
    res = _get("https://api.deezer.com/search/album?" + urllib.parse.urlencode({"q": comp_title(album), "limit": 25}))
    for hit in res.get("data", []):
        if _same_title(hit.get("title"), album):
            url = hit.get("cover_xl") or hit.get("cover_big")
            if url:
                return _get(url, as_json=False), f"Deezer: {hit.get('title')}"
    return None


def itunes_title(album: str) -> tuple[bytes, str] | None:
    """Compilations: search the iTunes catalogue by title alone and accept only an exact title match."""
    res = _get("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": comp_title(album), "entity": "album", "limit": 25}))
    for hit in res.get("results", []):
        if _same_title(hit.get("collectionName"), album):
            url = (hit.get("artworkUrl100") or "").replace("100x100bb", "1000x1000bb")
            if url:
                return _get(url, as_json=False), f"iTunes: {hit.get('collectionName')}"
    return None


def musicbrainz_title(album: str) -> tuple[bytes, str] | None:
    """Compilations: MusicBrainz release groups with exactly this title."""
    res = _get("https://musicbrainz.org/ws/2/release-group/?fmt=json&limit=10&query="
               + urllib.parse.quote(f'releasegroup:"{comp_title(album)}"'))
    for rg in res.get("release-groups", []):
        if _same_title(rg.get("title"), album):
            try:
                return _get(f"https://coverartarchive.org/release-group/{rg['id']}/front-1200", as_json=False), \
                    f"MusicBrainz: {rg.get('title')}"
            except Exception:
                continue
    return None


def deezer_track(artist: str, title: str) -> tuple[bytes, str] | None:
    """A single's own release: the cover of the album the song is on, found by artist + title."""
    t = clean_title(title)
    for q in (f'artist:"{artist}" track:"{t}"', f"{artist} {t}"):
        res = _get("https://api.deezer.com/search/track?" + urllib.parse.urlencode({"q": q, "limit": 10}))
        for hit in res.get("data", []):
            if _artist_ok(artist, (hit.get("artist") or {}).get("name")) and _title_ok(title, hit.get("title")):
                alb = hit.get("album") or {}
                url = alb.get("cover_xl") or alb.get("cover_big")
                if url:
                    return _get(url, as_json=False), f"Deezer: {alb.get('title')}"
    return None


def itunes_track(artist: str, title: str) -> tuple[bytes, str] | None:
    """A single's own release from the iTunes song search: the cover of the album the
    song is on, for the first hit whose artist and song title match, or None."""
    res = _get("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": f"{artist} {clean_title(title)}", "entity": "song", "limit": 15}))
    for hit in res.get("results", []):
        if _artist_ok(artist, hit.get("artistName")) and _title_ok(title, hit.get("trackName")):
            url = (hit.get("artworkUrl100") or "").replace("100x100bb", "1000x1000bb")
            if url:
                return _get(url, as_json=False), f"iTunes: {hit.get('collectionName')}"
    return None


def _first(sources, *args):
    """The first hit when each lookup function in `sources` is called with `args` in turn.
    A source that raises (network trouble) is logged and counts as no hit."""
    for source in sources:
        try:
            hit = source(*args)
        except Exception as exc:  # network trouble with one source: try the next
            log.info("cover lookup via %s failed: %s", source.__name__, exc)
            hit = None
        if hit:
            return hit
    return None


def find_online(artists: list[str], album: str, compilation: bool) -> tuple[bytes, str] | None:
    """Album art: by title alone for compilations, else by artist + album."""
    if compilation:
        return _first((deezer_title, itunes_title, musicbrainz_title), album)
    for artist in dict.fromkeys(a for a in artists if a):
        hit = _first((deezer, itunes, musicbrainz), artist, album)
        if hit:
            return hit
    return None


CREDIT_SPLIT = re.compile(r"\s+(?:&|og|and|x|vs\.?|feat\.?|ft\.?|featuring|med)\s+|\s*[,/]\s*", re.I)


def credit_names(artist: str) -> list[str]:
    """"Jaa9 & OnklP" -> ["Jaa9 & OnklP", "Jaa9", "OnklP"]: the full credit, then each name."""
    parts = [p.strip() for p in CREDIT_SPLIT.split(artist or "") if p and p.strip()]
    return list(dict.fromkeys([artist.strip()] + parts)) if norm(artist) else []


def find_track_online(artist: str, title: str) -> tuple[bytes, str] | None:
    """Cover of one song's own release (Deezer, then iTunes): tried with the full artist
    credit first, then with each name of an "A & B" credit. None without artist or title."""
    if not norm(artist) or not norm(title):
        return None
    for name in credit_names(artist):
        hit = _first((deezer_track, itunes_track), name, title)
        if hit:
            return hit
    return None


def is_placeholder(data: bytes) -> bool:
    """True for Deezer's stand-in for an artist without a photo: a grey person
    outline on a flat light grey (its URL no longer gives it away). Read at 48x48:
    no coloured pixel, the most common shade is that light grey, and the two most
    common shades cover nine tenths of it. A black-and-white logo on black is a
    real picture and passes. A picture that cannot be read counts as a stand-in."""
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB").resize((48, 48), Image.NEAREST)
    except Exception:  # noqa: BLE001 - not a picture we can use
        return True
    colors = im.getcolors(48 * 48) or []
    if any(max(c) - min(c) > 16 for _, c in colors):
        return False
    shades: dict[tuple, int] = {}
    for n, c in colors:
        key = tuple(v // 8 for v in c)
        shades[key] = shades.get(key, 0) + n
    ranked = sorted(shades.items(), key=lambda kv: kv[1], reverse=True)
    light = all(26 <= v <= 31 for v in ranked[0][0])   # 208..255 in every channel
    return light and sum(n for _, n in ranked[:2]) >= 0.9 * 48 * 48


def deezer_artist(artist: str) -> tuple[bytes, str] | None:
    """An artist's picture by name alone (exact name, else each name of a "A & B" credit).
    Deezer's stand-in silhouette is not a picture of the artist and is skipped."""
    for name in credit_names(artist):
        res = _get("https://api.deezer.com/search/artist?" + urllib.parse.urlencode({"q": name, "limit": 10}))
        for hit in res.get("data", []):
            url = hit.get("picture_xl") or hit.get("picture_big")
            if norm(hit.get("name")) == norm(name) and url and "/artist//" not in url:
                data = _get(url, as_json=False)
                if not is_placeholder(data):
                    return data, f"Deezer: {hit.get('name')}"
    return None


TRACK_ROWS = """SELECT path, album, albumartist, primary_artist, artist, title FROM tracks WHERE path = ANY(%(p)s)"""


def lookup_tracks(rows: list[dict], max_tracks: int = 120, max_albums: int = 40) -> dict:
    """Covers for loose singles: each song's own release first (artist + title),
    the album tag's cover only for songs that are not found on their own.

    A split means "this artist on their own", so a compilation's sleeve is only
    a fallback. An album group counts as a compilation when its album artist is
    Various Artists or the album has three or more artists in the library.
    """
    found, missing, skipped, rest = [], [], 0, []
    songs_found = 0
    for t in rows[:max_tracks]:
        who = t["primary_artist"] or t["artist"] or ""
        if albumart.find_track(who, t["title"]):
            skipped += 1
            continue
        hit = find_track_online(who, t["title"] or "")
        if hit:
            albumart.save_track(who, t["title"], hit[0])
            songs_found += 1
        else:
            rest.append(t)
    if songs_found:
        found.append(f"{songs_found} songs by their own release")
    groups: dict[str, list[dict]] = {}
    for r in rest:
        groups.setdefault(norm(r["album"]), []).append(r)
    for key, tracks in list(groups.items())[:max_albums]:
        album = tracks[0]["album"]
        names = [f"{t['primary_artist'] or t['artist']} – {t['title']}" for t in tracks]
        if not albumart.real_album(album):   # no album tag, or the placeholder "Mix"
            missing += names
            continue
        n = fetch_one("SELECT count(DISTINCT norm_artist) AS n FROM tracks WHERE lower(album) = lower(%(a)s)",
                      {"a": album})["n"]
        compilation = n >= 3 or any(is_va(t["albumartist"]) for t in tracks)
        owner = "" if compilation else (tracks[0]["albumartist"] if albumart.norm(tracks[0]["albumartist"])
                                        else tracks[0]["primary_artist"])
        if albumart.find(album, owner, owner):
            continue  # the album cover stays as the fallback
        hit = find_online(["Various Artists"] if compilation else [owner, tracks[0]["primary_artist"]],
                          album, compilation)
        if hit:
            albumart.save(album, owner, hit[0])
            found.append(f"{album} as fallback ({hit[1]})")
        else:
            missing += names
    return {"found": found, "missing": missing, "skipped": skipped, "tracks": len(rows)}


class TracksRequest(BaseModel):
    """Body of POST /api/cover/fetch-tracks: library paths of the songs to find covers for."""
    paths: list[str] = Field(min_length=1, max_length=2000)


@router.post("/api/cover/upload", dependencies=[Depends(require_admin)])
async def upload_cover(request: Request, dir: str):
    """Save the posted picture (raw bytes) as the album folder's cover.jpg."""
    # A custom header keeps plain cross-site form posts out (they cannot set it).
    if request.headers.get("x-md-upload") != "1":
        raise HTTPException(400, "Missing X-MD-Upload header.")
    folder = safe_path(dir, want_dir=True)
    if not os.access(folder, os.W_OK):
        raise HTTPException(403, "The music folder is read-only on this server (WEB_MUSIC_MODE=rw).")
    # Read with a cap: request.body() would take any size into memory first.
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > localcover.MAX_BYTES:
            raise HTTPException(413, "The picture is too large (30 MB at most).")
    try:
        localcover.save_cover(folder, bytes(data))
    except ValueError as e:
        raise HTTPException(400, str(e))
    log.info("cover for %s uploaded (%d bytes)", dir, len(data))
    return {"saved": True}


@router.post("/api/cover/fetch-tracks", dependencies=[Depends(require_admin)])
def fetch_track_covers(req: TracksRequest, request: Request):
    """Find art for loose singles (e.g. a compilation split into Mix folders)."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")
    require_online()
    return lookup_tracks(fetch_all(TRACK_ROWS, {"p": req.paths}))


def fetch_split_later(paths: list[str]) -> None:
    """After a split: look the covers up online in the background.

    The rows are read now, before the indexer sees the moved files. Nothing
    happens while cover lookups are switched off."""
    if not settings.online("covers"):
        return
    rows = fetch_all(TRACK_ROWS, {"p": paths})
    if not rows:
        return

    def work():
        """Thread body: run the lookup and log its result; a failure is only logged."""
        try:
            log.info("covers after split: %s", lookup_tracks(rows))
        except Exception as exc:
            log.warning("cover lookup after split failed: %s", exc)

    threading.Thread(target=work, name="cover-lookup", daemon=True).start()


class ArtistRequest(BaseModel):
    """Body of POST /api/cover/fetch-artist: the artist's name and, optionally, the
    library paths of their singles to find covers for in the same call."""
    name: str = Field(min_length=1, max_length=512)
    paths: list[str] = Field(default_factory=list, max_length=2000)


@router.post("/api/cover/fetch-artist", dependencies=[Depends(require_admin)])
def fetch_artist_cover(req: ArtistRequest, request: Request):
    """Artist page "Find cover": the artist's picture by name, plus covers for their singles."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send JSON.")
    require_online()
    out = {"artist": None}
    try:
        hit = deezer_artist(req.name)
    except Exception as exc:
        log.info("artist picture lookup failed: %s", exc)
        hit = None
    if hit:
        albumart.save_artist(req.name, hit[0])
        out["artist"] = hit[1]
    songs = lookup_tracks(fetch_all(TRACK_ROWS, {"p": req.paths})) if req.paths else \
        {"found": [], "missing": [], "skipped": 0, "tracks": 0}
    return out | songs
