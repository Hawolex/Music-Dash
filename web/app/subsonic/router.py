"""The /rest/* Subsonic endpoint: authenticate, dispatch, answer.

Subsonic clients call /rest/<method> (or <method>.view) with their credentials
and parameters in the query string (or a POST form). This router lives outside
/api, so the session middleware does not touch it; it authenticates every call
itself (credentials.authenticate), looks the method up in the table below, and
wraps the handler's tree in the response format the client asked for. Blocking
handlers run in the thread pool, like the rest of the app's endpoints.

Wrong credentials count against the same per-name limit as the web login
(auth.locked_out): ten wrong passwords for one name lock that name for ten
minutes, here and on the login page, so /rest is no unthrottled way to guess a
password either. One of the user's own old app passwords is not a guess: it is
answered "use the new password", the app is noted for the profile page, and it
does not count (credentials.old_password_user).
"""
import asyncio

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from starlette.datastructures import QueryParams

from .. import auth, settings
from . import annotate, browse, info, lists, media, playlists, podcasts, resume, search, system
from .credentials import authenticate, note_stale_app, old_password_user
from .respond import ApiError, ERR_BAD_CREDENTIALS, ERR_NOT_AUTHORIZED, ERR_NOT_FOUND, error, ok

router = APIRouter()

# method name -> handler(params, user) -> tree. camelCase as the clients send it.
HANDLERS = {
    "ping": system.ping,
    "getLicense": system.get_license,
    "getOpenSubsonicExtensions": system.get_open_subsonic_extensions,
    "getUser": system.get_user,
    "getLyrics": system.get_lyrics,
    "getLyricsBySongId": system.get_lyrics_by_song_id,
    "getScanStatus": system.get_scan_status,
    "startScan": system.start_scan,
    "getInternetRadioStations": system.get_internet_radio_stations,
    "getShares": system.get_shares,
    "getMusicFolders": browse.get_music_folders,
    "getIndexes": browse.get_indexes,
    "getArtists": browse.get_artists,
    "getArtist": browse.get_artist,
    "getAlbum": browse.get_album,
    "getSong": browse.get_song,
    "getGenres": browse.get_genres,
    "getMusicDirectory": browse.get_music_directory,
    "getAlbumList": lists.get_album_list,
    "getAlbumList2": lists.get_album_list2,
    "getStarred": lists.get_starred,
    "getStarred2": lists.get_starred2,
    "getRandomSongs": lists.get_random_songs,
    "getSongsByGenre": lists.get_songs_by_genre,
    "getNowPlaying": lists.get_now_playing,
    "search2": search.search2,
    "search3": search.search3,
    "star": annotate.star,
    "unstar": annotate.unstar,
    "setRating": annotate.set_rating,
    "scrobble": annotate.scrobble,
    "getPlaylists": playlists.get_playlists,
    "getPlaylist": playlists.get_playlist,
    "createPlaylist": playlists.create_playlist,
    "updatePlaylist": playlists.update_playlist,
    "deletePlaylist": playlists.delete_playlist,
    # Artist and album info, top songs, radio (info.py)
    "getArtistInfo": info.get_artist_info,
    "getArtistInfo2": info.get_artist_info2,
    "getAlbumInfo": info.get_album_info,
    "getAlbumInfo2": info.get_album_info2,
    "getTopSongs": info.get_top_songs,
    "getSimilarSongs": info.get_similar_songs,
    "getSimilarSongs2": info.get_similar_songs2,
    # Podcasts (podcasts.py)
    "getPodcasts": podcasts.get_podcasts,
    "getNewestPodcasts": podcasts.get_newest_podcasts,
    "getPodcastEpisode": podcasts.get_podcast_episode,
    "refreshPodcasts": podcasts.refresh_podcasts,
    "createPodcastChannel": podcasts.create_podcast_channel,
    "deletePodcastChannel": podcasts.delete_podcast_channel,
    "deletePodcastEpisode": podcasts.delete_podcast_episode,
    "downloadPodcastEpisode": podcasts.download_podcast_episode,
    # Carry on where you stopped (resume.py)
    "getPlayQueue": resume.get_play_queue,
    "savePlayQueue": resume.save_play_queue,
    "getBookmarks": resume.get_bookmarks,
    "createBookmark": resume.create_bookmark,
    "deleteBookmark": resume.delete_bookmark,
}

# Handlers that return raw bytes (audio, images); they take the request too.
RAW = {
    "stream": media.stream,
    "download": media.download,
    "getCoverArt": media.get_cover_art,
}

# Methods a HEAD request may ask for: the files (some apps ask for the type and
# length before playing) and ping. Anything else could change something (a
# scrobble, a star) for a request that should only look, so it gets 405.
HEAD_OK = {*RAW, "ping"}

# Methods answerable without valid credentials, so a client can detect support first.
NO_AUTH = {"getOpenSubsonicExtensions"}


async def _params(request: Request) -> QueryParams:
    """The call's parameters: the query string, plus a POST form body when there is one."""
    items = list(request.query_params.multi_items())
    if request.method == "POST":
        try:
            form = await request.form()
            items += [(k, v) for k, v in form.multi_items() if isinstance(v, str)]
        except Exception:   # noqa: BLE001 - a body that is not a form is simply ignored
            pass
    return QueryParams(items)


# What _check_credentials returns for a name that is locked out (not checked at all).
LOCKED = object()
OLD_PASSWORD = object()


async def _check_credentials(params: QueryParams):
    """The user behind the call's credentials, None when they are missing or wrong,
    LOCKED when the name has had too many wrong passwords, or OLD_PASSWORD when
    they are one of the user's earlier app passwords (not counted as wrong).

    A wrong guess is counted for the name (`u`) and answered after the same
    delay as a failed web login. An API key without a name has no name to count
    against; it only gets the delay (a lock there would let anyone lock out
    every API-key user).
    """
    name = (params.get("u") or "").strip().lower()
    failed = await run_in_threadpool(auth.failures, name) if name else 0
    if failed >= auth.MAX_FAILS:
        return LOCKED
    user = await run_in_threadpool(authenticate, params)
    if user is not None:
        if failed:   # only then: a write on every app request would cost for nothing
            await run_in_threadpool(auth.clear_failures, name)
        return user
    if name:
        old = await run_in_threadpool(old_password_user, params)
        if old is not None:
            await run_in_threadpool(note_stale_app, old["id"], params.get("c") or "")
            return OLD_PASSWORD
    if name or params.get("apiKey"):
        if name:
            await run_in_threadpool(auth.note_failure, name)
        await asyncio.sleep(auth.FAIL_DELAY)
    return None


@router.api_route("/rest/{method}", methods=["GET", "HEAD", "POST"])
async def dispatch(method: str, request: Request):
    """Authenticate, run the named Subsonic method, and return its response."""
    method = method[:-5] if method.endswith(".view") else method
    if request.method == "HEAD" and method not in HEAD_OK:
        return Response(status_code=405, headers={"Allow": "GET, POST"})
    params = await _params(request)
    # Switched off in Server settings: no app gets in, before any password is even checked.
    if not settings.get("apps_api"):
        return error(ERR_NOT_AUTHORIZED, "Music apps are switched off on this server. "
                     "An admin can switch them on in Music Dash: Server settings.", params)
    user = await _check_credentials(params)
    if user is LOCKED:
        return error(ERR_BAD_CREDENTIALS,
                     "Too many failed logins for this name. Wait ten minutes and try again.", params)
    if user is OLD_PASSWORD:
        if method not in NO_AUTH:
            return error(ERR_BAD_CREDENTIALS,
                         "This app password was replaced. Enter the new one from Music Dash: Profile, Music apps.", params)
        user = None
    if user is None and method not in NO_AUTH:
        return error(ERR_BAD_CREDENTIALS, "Wrong username or password.", params)

    if method in RAW:
        return await run_in_threadpool(RAW[method], params, user, request)
    handler = HANDLERS.get(method)
    if handler is None:
        return error(ERR_NOT_FOUND, f"Unknown method {method}.", params)
    try:
        tree = await run_in_threadpool(handler, params, user)
    except ApiError as err:
        return error(err.code, err.message, params)
    return ok(tree, params)
