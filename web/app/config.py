"""Runtime settings, read once from the environment.

Database credentials are NOT read here: psycopg/libpq picks up the standard
PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD variables (set by compose.yml from
.env), so the password never passes through application code.
"""
import os
import urllib.parse
from pathlib import Path

# Root of the music library inside the container (mounted read-only).
MUSIC_ROOT = Path(os.environ.get("MUSIC_ROOT", "/music")).resolve()

# Where generated cover thumbnails are cached (a docker volume).
CACHE_DIR = Path(os.environ.get("CACHE_DIR", "/cache"))

# Static frontend files baked into the image.
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Allow the Duplicates page to delete extra copies from disk. Needs the music
# folder mounted read-write into the web container (WEB_MUSIC_MODE=rw).
ALLOW_DELETE = os.environ.get("ALLOW_DELETE", "false").strip().lower() in ("1", "true", "yes", "on")

# Allow the Sort page to move albums out of download packs into <Artist>/<Album>/.
# Also needs WEB_MUSIC_MODE=rw.
ALLOW_SORT = os.environ.get("ALLOW_SORT", "false").strip().lower() in ("1", "true", "yes", "on")



def library_writable() -> bool:
    """Whether the app's user can write in the music folder right now.

    False for the default read-only mount (WEB_MUSIC_MODE unset) and for a
    folder the PUID/PGID user may not write to. Asked on every use, so a
    folder that was missing at start-up is not written off.
    """
    return os.access(MUSIC_ROOT, os.W_OK)


def may_delete() -> bool:
    """Deleting duplicates is switched on (ALLOW_DELETE) and the music folder is writable."""
    return ALLOW_DELETE and library_writable()


def may_sort() -> bool:
    """Sorting, importing and uploads are switched on (ALLOW_SORT) and the music folder is writable."""
    return ALLOW_SORT and library_writable()


def refusal(what: str, setting: str, on: bool) -> str:
    """The message for a refused change of the library.

    `what` is the action ("Sorting"), `setting` the switch that allows it and
    `on` whether that switch is set. Off: say which setting to set. On: the
    music folder itself is read-only, so say how to mount it read-write.
    """
    if not on:
        return f"{what} is turned off on this server (set {setting}=true)."
    return (f"{what} is not possible: the music folder is mounted read-only, or the app's user may not write to it. "
            "Set WEB_MUSIC_MODE=rw in .env (and a PUID/PGID that may write there), then run docker compose up -d.")


# Album folder name the organiser uses for loose singles.
MIX_DIR = "Mix"

# SQL console limits.
SQL_TIMEOUT_MS = int(os.environ.get("SQL_TIMEOUT_MS", "5000"))
SQL_MAX_ROWS = int(os.environ.get("SQL_MAX_ROWS", "1000"))

# Import sources (folders outside the library), mounted by compose.yml:
# downloads are linked (or copied) so torrents keep seeding; rips are moved.
IMPORT_ROOT = Path(os.environ.get("IMPORT_ROOT", "/import"))
RIPS_ROOT = Path(os.environ.get("RIPS_ROOT", "/rips"))
# Zips and files uploaded on the Import page (a named volume); moved into the library.
UPLOADS_ROOT = Path(os.environ.get("UPLOADS_ROOT", "/uploads"))

# Login. MD_ADMIN_PASSWORD seeds the 'admin' user's password on first start
# (read in auth.py at that moment, not here). Single sign-on through an OpenID
# Connect provider (PocketID, Authentik, Keycloak ...) is on when all three OIDC
# values are set; MD_OIDC_REDIRECT overrides the callback URL worked out from
# the request. MD_OIDC_NAME is what the login screen calls the provider
# ("Log in with <name>"); without it the issuer's host name is used.
OIDC_ISSUER = os.environ.get("MD_OIDC_ISSUER", "").strip().rstrip("/")
OIDC_CLIENT_ID = os.environ.get("MD_OIDC_CLIENT_ID", "").strip()
OIDC_CLIENT_SECRET = os.environ.get("MD_OIDC_CLIENT_SECRET", "").strip()
OIDC_REDIRECT = os.environ.get("MD_OIDC_REDIRECT", "").strip()
OIDC_ENABLED = bool(OIDC_ISSUER and OIDC_CLIENT_ID and OIDC_CLIENT_SECRET)
OIDC_PROVIDER = (os.environ.get("MD_OIDC_NAME", "").strip()
                 or urllib.parse.urlsplit(OIDC_ISSUER).hostname or "single sign-on")
OIDC_NAME = f"Log in with {OIDC_PROVIDER}"

# Secret that encrypts the generated app passwords for music apps (Substreamer
# and other Subsonic/OpenSubsonic clients; see web/app/subsonic/). Any string:
# a Fernet key is derived from it. When it is empty, generating an app password
# is turned off (name + the normal password still works in those apps). Keep it
# stable, or every stored app password stops decrypting; keep it secret.
SECRET_KEY = os.environ.get("MD_SECRET_KEY", "").strip()
