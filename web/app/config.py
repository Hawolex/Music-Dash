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

# Deleting duplicates and sorting/importing are switched on by an admin under
# Server settings (settings allow_delete and allow_sort; ALLOW_DELETE and
# ALLOW_SORT in .env still win). They also need the music folder writable, which
# it is by default (WEB_MUSIC_MODE=rw); WEB_MUSIC_MODE=ro locks it.


def allow_delete() -> bool:
    """The admin has switched on deleting duplicates (setting allow_delete)."""
    from . import settings   # here, not at the top: settings needs db, which is not ready at import
    return bool(settings.get("allow_delete"))


def allow_sort() -> bool:
    """The admin has switched on sorting and importing (setting allow_sort)."""
    from . import settings
    return bool(settings.get("allow_sort"))


def library_writable() -> bool:
    """Whether the app's user can write in the music folder right now.

    False for the default read-only mount (WEB_MUSIC_MODE unset) and for a
    folder the PUID/PGID user may not write to. Asked on every use, so a
    folder that was missing at start-up is not written off.
    """
    return os.access(MUSIC_ROOT, os.W_OK)


def may_delete() -> bool:
    """Deleting duplicates is switched on and the music folder is writable."""
    return allow_delete() and library_writable()


def may_sort() -> bool:
    """Sorting, importing and uploads are switched on and the music folder is writable."""
    return allow_sort() and library_writable()


def refusal(what: str, key: str) -> str:
    """The message for a refused change of the library.

    `what` is the action ("Sorting"), `key` the setting that allows it
    (allow_delete or allow_sort). Off: say where to switch it on. On: the music
    folder itself is read-only, so say how to make it writable.
    """
    from . import settings
    if not settings.get(key):
        if settings.locked(key):
            return f"{what} is switched off in the .env file ({settings.DEFS[key].env})."
        return f"{what} is switched off. An admin can switch it on in Server settings."
    return (f"{what} is not possible: the music folder is read-only (WEB_MUSIC_MODE=ro in .env), or the app's user "
            "may not write to it (PUID/PGID in .env).")


# Album folder name the organiser uses for loose singles.
MIX_DIR = "Mix"

# SQL console limits: settings sql_timeout_ms and sql_max_rows (web/app/settings.py).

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

# Optional secret that encrypts the generated app passwords for music apps
# (Substreamer and other Subsonic/OpenSubsonic clients; see web/app/subsonic/).
# Any string. When it is empty, the key is derived from the database password
# instead (subsonic/crypto.py). Keep it stable, or every stored app password
# stops decrypting; keep it secret.
SECRET_KEY = os.environ.get("MD_SECRET_KEY", "").strip()
