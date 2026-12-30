"""Profile endpoints for the music-app (Subsonic) password.

A user with single sign-on has no web password a music app could use, so they
generate a dedicated app password here; a user who does have a password can use
that one instead (with their client's "plain/legacy" auth). These endpoints only
manage the generated app password; the Subsonic API itself lives under /rest.

  GET    /api/account/app-password   {available, set, stale, old_apps}
  POST   /api/account/app-password   -> {password}   (shown once)
  DELETE /api/account/app-password   -> {ok}
  DELETE /api/account/old-apps       -> {ok}   forget the list of apps that used an old password

`old_apps` [{client, first_at, last_at}]: music apps that signed in with one of
my earlier app passwords in the last 30 days (see subsonic/credentials.py).
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from . import settings
from .auth import require_user
from .guards import Nothing, json_only
from .subsonic import credentials

router = APIRouter()


@router.get("/api/account/app-password")
def status(user: dict = Depends(require_user)):
    """Whether app passwords can be made here, whether I have one, whether mine no longer
    works (stale), and whether music apps are switched on for this server (apps_on)."""
    return {**credentials.status(user["id"]), "apps_on": settings.get("apps_api")}


@router.post("/api/account/app-password")
def generate(request: Request, user: dict = Depends(require_user)):
    """Make a new app password for me and return it once (replacing any earlier one)."""
    json_only(request)
    try:
        password = credentials.set_app_password(user["id"])
    except RuntimeError as err:
        raise HTTPException(503, str(err))
    return {"password": password, "username": user["name"]}


@router.delete("/api/account/old-apps")
def forget_old_apps(request: Request, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Forget the list of apps that signed in with an old app password."""
    json_only(request)
    credentials.forget_stale_apps(user["id"])
    return {"ok": True}


@router.delete("/api/account/app-password")
def clear(request: Request, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Remove my app password (apps using it stop working)."""
    json_only(request)
    credentials.clear_app_password(user["id"])
    return {"ok": True}
