"""Single sign-on with an OpenID Connect provider (PocketID, Authentik, Keycloak ...).

Authorization-code flow with PKCE (S256), standard library only. The provider
is read from MD_OIDC_ISSUER (its /.well-known/openid-configuration is fetched
once and cached), the client from MD_OIDC_CLIENT_ID / MD_OIDC_CLIENT_SECRET.
The PKCE verifier of a login in progress is kept in the `oidc_states` table so
whichever web worker gets the callback can finish it.

  GET /api/auth/oidc/start      302 to the provider
  GET /api/auth/oidc/callback   code + state -> session cookie, 302 to "/"
                                (errors: 302 to "/#/login?error=<code>")

An SSO login never creates a user: the claims must match one that an admin
made here, by oidc_sub, else by e-mail, else by preferred_username = name.
On the first match the user's oidc_sub (and e-mail, if empty) is stored.
"""
import base64
import hashlib
import json
import logging
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from . import auth
from .config import OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_ENABLED, OIDC_ISSUER, OIDC_REDIRECT
from .db import execute_write, fetch_all, fetch_one

log = logging.getLogger("musicweb.oidc")
router = APIRouter()

SCOPE = "openid profile email"
STATE_MINUTES = 10          # a started login must come back within this
STATE_COOKIE = "md_oidc_state"   # ties a started login to the browser that started it
TIMEOUT = 10                # seconds per HTTP call to the provider
LOGIN_PAGE = "/#/login"

_discovery: dict | None = None
_lock = threading.Lock()


class OidcError(Exception):
    """A failure with a short code for the login page's ?error=."""

    def __init__(self, code: str, detail: str = ""):
        """`code` goes to the login page; `detail` (the code when left out) is the message, for the log."""
        super().__init__(detail or code)
        self.code = code


# --------------------------------------------------------------------------- provider

# Cloudflare in front of the provider rejects Python's default User-Agent (error 1010).
USER_AGENT = "Mozilla/5.0 (compatible; MusicDash/1.0)"


def _get_json(url: str, data: bytes | None = None, headers: dict | None = None) -> dict:
    """Call the provider and return its JSON answer: a GET, or a POST when `data` is given.

    Any HTTP error, network failure, timeout or unparseable answer becomes
    OidcError("provider") with the URL and the cause as detail.
    """
    req = urllib.request.Request(url, data=data, headers={"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read()[:300].decode("utf-8", "replace")
        raise OidcError("provider", f"{url}: HTTP {e.code} {body}")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        raise OidcError("provider", f"{url}: {e}")


def discovery() -> dict:
    """The provider's metadata (authorization/token/userinfo endpoints), cached."""
    global _discovery
    with _lock:
        if _discovery is None:
            doc = _get_json(OIDC_ISSUER + "/.well-known/openid-configuration")
            for key in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint"):
                if not doc.get(key):
                    raise OidcError("provider", f"discovery lacks {key}")
            _discovery = doc
        return _discovery


def redirect_uri(request: Request) -> str:
    """Our callback URL as given to the provider: MD_OIDC_REDIRECT when set, else worked out from this request.

    Sent at the start of a login and again in the token exchange.
    """
    return OIDC_REDIRECT or auth.base_url(request) + "/api/auth/oidc/callback"


def _challenge(verifier: str) -> str:
    """The PKCE S256 code challenge of a verifier: its SHA-256 as base64url without padding."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def exchange_code(code: str, verifier: str, redirect: str) -> dict:
    """Code -> tokens. client_secret_basic when the provider lists it, else in the body."""
    doc = discovery()
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect,
            "client_id": OIDC_CLIENT_ID, "code_verifier": verifier}
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    methods = doc.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    if "client_secret_basic" in methods:
        cred = f"{urllib.parse.quote(OIDC_CLIENT_ID, safe='')}:{urllib.parse.quote(OIDC_CLIENT_SECRET, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(cred.encode("ascii")).decode("ascii")
    else:
        form["client_secret"] = OIDC_CLIENT_SECRET
    tokens = _get_json(doc["token_endpoint"], urllib.parse.urlencode(form).encode("ascii"), headers)
    if not tokens.get("access_token"):
        raise OidcError("token", "no access_token in the token response")
    return tokens


def userinfo(access_token: str) -> dict:
    """The user's claims from the provider's userinfo endpoint; OidcError("userinfo") when they lack `sub`.

    This call is where the identity comes from: the id_token in the token
    response is not read.
    """
    claims = _get_json(discovery()["userinfo_endpoint"], headers={"Authorization": f"Bearer {access_token}"})
    if not claims.get("sub"):
        raise OidcError("userinfo", "no sub in userinfo")
    return claims


# --------------------------------------------------------------------------- matching

def match_user(users: list[dict], claims: dict) -> dict | None:
    """The user the claims belong to: by oidc_sub, else e-mail, else preferred_username = name.

    Pure: `users` are rows with id, name, email, oidc_sub, is_admin and
    has_password. Case is ignored for e-mail and name. A user already tied to
    another sub is never matched by e-mail or name. The two fallbacks exist to
    link an account the first time, and are kept narrow:
    - e-mail counts when the provider says it is verified; when it says nothing,
      only for an account that is not an admin (an unverified address must not
      take over an admin); never when it says unverified;
    - the user name never links an admin or an account that has a password
      (somebody who can pick their own name at the provider must not be able
      to take over "admin").
    """
    sub = str(claims.get("sub") or "")
    email = str(claims.get("email") or "").strip().lower()
    username = str(claims.get("preferred_username") or "").strip().lower()
    for u in users:
        if sub and u.get("oidc_sub") == sub:
            return u
    free = [u for u in users if not u.get("oidc_sub")]
    verified = claims.get("email_verified")
    if email and verified is not False:
        for u in free:
            if u.get("is_admin") and verified is not True:
                continue
            if (u.get("email") or "").strip().lower() == email:
                return u
    if username:
        for u in free:
            if u.get("is_admin") or u.get("has_password"):
                continue
            if (u.get("name") or "").strip().lower() == username:
                return u
    return None


def find_user(claims: dict) -> dict | None:
    """match_user over the users that could possibly match, then remember the sub."""
    rows = fetch_all(
        """SELECT id, name, email, oidc_sub, is_admin, (password_hash IS NOT NULL) AS has_password FROM users
           WHERE oidc_sub = %(sub)s OR lower(email) = lower(%(email)s) OR lower(name) = lower(%(name)s)
           ORDER BY id""",
        {"sub": str(claims.get("sub") or ""), "email": str(claims.get("email") or "").strip(),
         "name": str(claims.get("preferred_username") or "").strip()})
    user = match_user(rows, claims)
    if user and (not user.get("oidc_sub") or (not user.get("email") and claims.get("email"))):
        execute_write("UPDATE users SET oidc_sub = %(sub)s, email = coalesce(email, %(email)s) WHERE id = %(id)s",
                      {"sub": str(claims["sub"]), "email": (claims.get("email") or "").strip() or None,
                       "id": user["id"]})
    return user


# --------------------------------------------------------------------------- endpoints

def _fail(code: str) -> RedirectResponse:
    """A redirect back to the login page with ?error=<code> (config, provider, token, userinfo, denied, state, no-account)."""
    return RedirectResponse(f"{LOGIN_PAGE}?error={urllib.parse.quote(code)}", status_code=302)


@router.get("/api/auth/oidc/start")
def start(request: Request):
    """Send the browser to the provider; the PKCE verifier waits in oidc_states."""
    if not OIDC_ENABLED:
        return _fail("config")
    try:
        doc = discovery()
    except OidcError as e:
        log.warning("oidc start: %s", e)
        return _fail(e.code)
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    execute_write(f"DELETE FROM oidc_states WHERE created_at < now() - interval '{STATE_MINUTES} minutes'")
    execute_write("INSERT INTO oidc_states (state, verifier) VALUES (%(s)s, %(v)s)", {"s": state, "v": verifier})
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": OIDC_CLIENT_ID, "redirect_uri": redirect_uri(request),
        "scope": SCOPE, "state": state, "code_challenge": _challenge(verifier), "code_challenge_method": "S256"})
    response = RedirectResponse(f"{doc['authorization_endpoint']}?{query}", status_code=302)
    # The state also goes into a cookie, so only the browser that started this
    # login can finish it (nobody can be sent a link that logs them in as another).
    response.set_cookie(STATE_COOKIE, state, max_age=STATE_MINUTES * 60, httponly=True, samesite="lax",
                        path="/api/auth/oidc", secure=auth.is_https(request))
    return response


@router.get("/api/auth/oidc/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Back from the provider: finish the login and send the browser to the app."""
    if not OIDC_ENABLED:
        return _fail("config")
    if error:
        log.info("oidc callback: provider said %s", error)
        return _fail("denied")
    row = fetch_one(
        f"""SELECT verifier FROM oidc_states
            WHERE state = %(s)s AND created_at > now() - interval '{STATE_MINUTES} minutes'""",
        {"s": state}) if state and len(state) < 200 else None
    if state:
        execute_write("DELETE FROM oidc_states WHERE state = %(s)s", {"s": state})
    cookie_state = request.cookies.get(STATE_COOKIE, "").encode("utf-8", "replace")
    if not row or not code or not secrets.compare_digest(cookie_state, state.encode("utf-8", "replace")):
        return _fail("state")
    try:
        tokens = exchange_code(code, row["verifier"], redirect_uri(request))
        claims = userinfo(tokens["access_token"])
    except OidcError as e:
        log.warning("oidc callback: %s", e)
        return _fail(e.code)
    user = find_user(claims)
    if not user:
        log.info("oidc callback: no account for sub %s", claims.get("sub"))
        return _fail("no-account")
    token = auth.new_session(user["id"], request.headers.get("user-agent"))
    response = RedirectResponse("/", status_code=302)
    auth.set_cookie(response, token, request)
    response.delete_cookie(STATE_COOKIE, path="/api/auth/oidc")
    return response
