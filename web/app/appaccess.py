"""Profile endpoints for the music-app (Subsonic) password.

A user with single sign-on has no web password a music app could use, so they
generate a dedicated app password here; a user who does have a password can use
that one instead (with their client's "plain/legacy" auth). These endpoints only
manage the generated app password; the Subsonic API itself lives under /rest.

  GET    /api/account/app-password   {available, set}
  POST   /api/account/app-password   -> {password}   (shown once)
  DELETE /api/account/app-password   -> {ok}
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from .auth import require_user
from .guards import Nothing, json_only
from .subsonic import credentials

router = APIRouter()


@router.get("/api/account/app-password")
def status(user: dict = Depends(require_user)):
    """Whether app passwords can be made here (MD_SECRET_KEY set) and whether I have one."""
    return credentials.status(user["id"])


@router.post("/api/account/app-password")
def generate(request: Request, user: dict = Depends(require_user)):
    """Make a new app password for me and return it once (replacing any earlier one)."""
    json_only(request)
    try:
        password = credentials.set_app_password(user["id"])
    except RuntimeError as err:
        raise HTTPException(503, str(err))
    return {"password": password, "username": user["name"]}


@router.delete("/api/account/app-password")
def clear(request: Request, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Remove my app password (apps using it stop working)."""
    json_only(request)
    credentials.clear_app_password(user["id"])
    return {"ok": True}
